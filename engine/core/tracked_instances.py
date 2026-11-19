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
Object row of each key it touches that has one (``native_combat.slot``; a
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


def _write(key, code: int) -> None:
    """`key`'s row iid := `code`, when `key` has an Object row."""
    nc = _nc()
    h = nc.slot(key)
    if h is None:
        return
    nc._h.combat_set_i(h, nc._fid("obj_iid"), code)
    if code == -1:
        _written.discard(h)
    else:
        _written.add(h)


def _take_over(new) -> None:
    """`new` becomes the owner: the previous owner's iids cleared first."""
    global _owner_ref
    if _written:
        nc = _nc()
        fid = nc._fid("obj_iid")
        for h in list(_written):
            try:
                nc._h.combat_set_i(h, fid, -1)
            except ValueError:
                pass            # the row was freed since (a test's clear)
        _written.clear()
    _owner_ref = weakref.ref(new)
    for key, value in dict.items(new):
        _write(key, _code(value))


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
        super().__setitem__(key, value)
        self.version += 1
        if self._owns():
            _write(key, _code(value))

    def __delitem__(self, key) -> None:
        super().__delitem__(key)
        self.version += 1
        if self._owns():
            _write(key, -1)

    def pop(self, key, default=_MISSING):
        if key in self:
            self.version += 1
            value = super().pop(key)
            if self._owns():
                _write(key, -1)
            return value
        if default is _MISSING:
            raise KeyError(key)
        return default

    def popitem(self):
        item = super().popitem()
        self.version += 1
        if self._owns():
            _write(item[0], -1)
        return item

    def clear(self) -> None:
        if self:
            self.version += 1
            if self._owns():
                for key in list(dict.keys(self)):
                    _write(key, -1)
        super().clear()

    def update(self, *args, **kwargs) -> None:
        if not self._owns():
            super().update(*args, **kwargs)
            self.version += 1
            return
        items = dict(*args, **kwargs)
        super().update(items)
        self.version += 1
        for key, value in items.items():
            _write(key, _code(value))

    def setdefault(self, key, default=None):
        if key in self:
            return self[key]
        super().__setitem__(key, default)
        self.version += 1
        if self._owns():
            _write(key, _code(default))
        return default

    def __ior__(self, other):
        if not self._owns():
            super().update(other)
            self.version += 1
            return self
        items = dict(other)
        super().update(items)
        self.version += 1
        for key, value in items.items():
            _write(key, _code(value))
        return self
