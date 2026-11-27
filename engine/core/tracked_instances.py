"""A dict that counts its own mutations -- and, built with ``owns_rows=True``,
the one writer of the Object rows' ``obj_iid``.

`session.ship_instances` (ship -> render InstanceId) is read by the native
beam kernel as a table it is handed once and re-sent only when it changed;
`version` is that "changed" signal. It is a real ``dict`` in every other way
(``isinstance(x, dict)``, ``dict(x)``, ``json``-style readers all work), so
every existing reader of the map is unaffected.

The version moves on every path that can change the mapping -- including an
overwrite with an equal value. Within one renderer World an equal
InstanceId (same index and generation) IS the same instance, but a new
World (``init`` / ``shutdown``) restarts generations, so an equal value is
not proof across a re-init and the bump stays conservative. A call that provably changes
nothing (``pop`` of a missing key with a default, ``setdefault`` of a present
key, ``clear`` of an empty dict) does not bump it.

THE ROW IID DOOR (native App layer Stage 9+10 Task A1; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A1,
§15 item 3; our design). A map built with ``owns_rows=True`` is the OWNER:
every mutating door (``__setitem__``, ``__delitem__``, ``pop``, ``popitem``,
``clear``, ``update``, ``setdefault``, ``|=``) writes ``obj_iid`` on the
Object row of each key it touches that has one (``_h.object_set_iid``, the
object family's setter: T20 slice 20-G5a; ``_object_handle``; a
row-less key is kept in the map and written nowhere). At most one owner is
live: constructing a new one clears every iid the previous owner wrote
(whether or not that map is still alive), then writes its own items. So the
rows equal the owner's map. ``host_loop``'s ``MissionSession.ship_instances``
is the owner in the engine (its pops at the teardown and removal-sweep sites
and its clear go through these doors); ``render_instances`` is not the
source. A test that needs instances builds one through
``tests/helpers/fake_instances``.

The row value (our design, K2's iids rule in ``combat_k2_begin``): -1 for
no entry or a None value; an ``InstanceId`` as ``(index << 32) |
generation``; -2 for any other value (a test's int: "present, not an
InstanceId"; a subclass of InstanceId IS one, as in K2). Ownership is
identity: a copy or an unpickled clone of the owner (filled through
``__setitem__`` before its ``__dict__`` is restored) is not the owner and
writes nothing.

THE RENDER ROSTER (native App layer Stage 11+12 Task D1; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2 D1,
ruling 10; our design). The same doors keep the native render roster
(native/src/host/render_roster.h) in the owner's order: a set appends a new
key or overwrites a present one in place, a drop erases one, a clear
empties it, a takeover rebuilds it from the new owner. Each set hands the
roster the key, the value, the key's Object row handle (-1 for none: a
row-less key stays an entry, counted ``render_roster_unrowed``) and the
code above. A value leaving the owner (a drop, a clear, an overwrite with
another value) is handed to the owner's DROP HOOK (``set_drop_hook``: the
session prunes its per-instance dicts there). THREADS (ruling AB-2): the
native render feeds read the roster; the session map has no real off-main
writer, so the owner refuses a mutation off the main thread, before the
map changes (RuntimeError). Non-owners are unchanged. The map changes BEFORE the roster (the door order above): a native door that
raises (only a test, or a released compute, can make one) leaves the two
desynced (P-3); no production path reaches it. An owner that dies
without a clear leaves the roster as it leaves the rows' iids: the next
owner's takeover (or a reset) empties it.
"""
import weakref

_MISSING = object()

#: The live owner (a weak reference), or None.
_owner_ref = None
#: Object row handles the owner has written a value other than -1 to: what a
#: new owner clears. A handle whose row was freed since (only a test's
#: forget_rows / combat_clear can free a row whose object a map still holds)
#: raises ValueError at the clear and is skipped.
_written: set = set()


def owner():
    """The live owning map, or None."""
    ref = _owner_ref
    return None if ref is None else ref()


def _nc():
    from engine.appc import native_combat
    return native_combat


def _code(value) -> int:
    """The row value for a map value (module docstring)."""
    if value is None:
        return -1
    nc = _nc()
    if isinstance(value, nc._h.InstanceId):     # K2's rule (py::isinstance)
        return (value.index << 32) | value.generation
    return -2


def _object_handle(nc, key):
    """`key`'s Object row handle, or None (no row, or a row of another
    kind): the deleted native_combat.slot's rule (T20 slice 20-Z)."""
    h = nc._h.handle_of(key)
    if h is None or (h >> nc._KIND_SHIFT) != nc._kind("Object"):
        return None
    return h


def _write(key, value=_MISSING) -> None:
    """`key`'s door: its row iid := the code of `value` (-1 when `key`
    left the map: `value` missing), when `key` has an Object row; and the
    render roster's set (or drop) of `key`."""
    nc = _nc()
    h = _object_handle(nc, key)
    code = -1 if value is _MISSING else _code(value)
    if h is not None:
        nc._h.object_set_iid(h, code)
        if code == -1:
            _written.discard(h)
        else:
            _written.add(h)
    if value is _MISSING:
        nc._h.render_roster_drop(key)
    else:
        nc._h.render_roster_set(key, value, -1 if h is None else h, code)


#: The owner's drop hook: (a weak reference to the owner, a WeakMethod or a
#: weak reference to the callable), or None (set_drop_hook).
_drop_hook = None


def set_drop_hook(owner_map, fn) -> None:
    """`fn(key, value)` is called for every value leaving `owner_map` (the
    live owner) -- a drop, a clear, an overwrite with another value -- after
    the doors ran. Held weakly (a bound method through WeakMethod): the
    session that owns the map and its hook die together. A takeover drops
    it."""
    global _drop_hook
    if owner() is not owner_map:
        raise ValueError("set_drop_hook: not the owning map")
    ref = (weakref.WeakMethod(fn) if hasattr(fn, "__self__")
           else weakref.ref(fn))
    _drop_hook = (weakref.ref(owner_map), ref)


def _dropped(owner_map, key, value) -> None:
    hook = _drop_hook
    if hook is None or hook[0]() is not owner_map:
        return
    fn = hook[1]()
    if fn is not None:
        fn(key, value)


def _replaced(old, new) -> bool:
    """An overwrite whose value is another instance (InstanceId compares
    by value: an equal one is the same instance)."""
    return not (old is new or old == new)


def _require_main(door: str) -> None:
    """THREADS (module docstring): the owner's doors on the main thread
    only, checked before the map changes."""
    nc = _nc()
    if not nc._h.is_main_thread():
        raise RuntimeError(
            "TrackedInstances.%s: off the main thread "
            "(the main thread): the render roster is the native "
            "render feeds' input" % door)


def _take_over(new) -> None:
    """`new` becomes the owner: the previous owner's iids cleared first,
    and the render roster rebuilt from `new`."""
    global _owner_ref, _drop_hook
    _require_main("__init__")
    if _written:
        nc = _nc()
        for h in list(_written):
            try:
                nc._h.object_set_iid(h, -1)
            except ValueError:
                pass            # the row was freed since (a test's clear)
        _written.clear()
    _owner_ref = weakref.ref(new)
    _drop_hook = None
    _nc()._h.render_roster_clear()
    for key, value in dict.items(new):
        _write(key, value)


class TrackedInstances(dict):
    # Unpickling (and copy / deepcopy) fills the dict through __setitem__
    # BEFORE it restores the instance __dict__: the bumps start from this,
    # then the pickled version replaces them. Either way an int.
    version = 0
    owns_rows = False

    def __init__(self, *args, owns_rows: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.version = 0
        self.owns_rows = owns_rows
        if owns_rows:
            _take_over(self)

    def _owns(self) -> bool:
        ref = _owner_ref
        return ref is not None and ref() is self

    def __setitem__(self, key, value) -> None:
        if not self._owns():
            super().__setitem__(key, value)
            self.version += 1
            return
        _require_main("__setitem__")
        old = dict.get(self, key, _MISSING)
        super().__setitem__(key, value)
        self.version += 1
        _write(key, value)
        if old is not _MISSING and _replaced(old, value):
            _dropped(self, key, old)

    def __delitem__(self, key) -> None:
        if not self._owns():
            super().__delitem__(key)
            self.version += 1
            return
        _require_main("__delitem__")
        old = dict.__getitem__(self, key)
        super().__delitem__(key)
        self.version += 1
        _write(key)
        _dropped(self, key, old)

    def pop(self, key, default=_MISSING):
        if key in self:
            owns = self._owns()
            if owns:
                _require_main("pop")
            self.version += 1
            value = super().pop(key)
            if owns:
                _write(key)
                _dropped(self, key, value)
            return value
        if default is _MISSING:
            raise KeyError(key)
        return default

    def popitem(self):
        owns = self._owns()
        if owns:
            _require_main("popitem")
        item = super().popitem()
        self.version += 1
        if owns:
            _write(item[0])
            _dropped(self, item[0], item[1])
        return item

    def clear(self) -> None:
        if not self:
            return
        if not self._owns():
            self.version += 1
            super().clear()
            return
        _require_main("clear")
        self.version += 1
        items = list(dict.items(self))
        nc = _nc()
        for key, _value in items:
            h = _object_handle(nc, key)
            if h is not None:
                nc._h.object_set_iid(h, -1)
                _written.discard(h)
        super().clear()
        nc._h.render_roster_clear()
        for key, value in items:
            _dropped(self, key, value)

    def _set_items(self, items) -> None:
        """The owner's update / |=: each item through the set door."""
        _require_main("update")
        olds = [(k, dict.get(self, k, _MISSING)) for k in items]
        super().update(items)
        self.version += 1
        for key, value in items.items():
            _write(key, value)
        for (key, old), value in zip(olds, items.values()):
            if old is not _MISSING and _replaced(old, value):
                _dropped(self, key, old)

    def update(self, *args, **kwargs) -> None:
        if not self._owns():
            super().update(*args, **kwargs)
            self.version += 1
            return
        self._set_items(dict(*args, **kwargs))

    def setdefault(self, key, default=None):
        if key in self:
            return self[key]
        owns = self._owns()
        if owns:
            _require_main("setdefault")
        super().__setitem__(key, default)
        self.version += 1
        if owns:
            _write(key, default)
        return default

    def __ior__(self, other):
        if not self._owns():
            super().update(other)
            self.version += 1
            return self
        self._set_items(dict(other))
        return self
