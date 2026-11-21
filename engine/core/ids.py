import itertools
import weakref

# A plain import: c_getters (below) already requires the host extension.
import _dauntless_host as _h

from engine.appc import c_getters as _c_getters
from engine.core import stub_telemetry

_counter = itertools.count(1)
_registry: dict[int, "TGObject"] = {}
_weak_registry: dict[int, "weakref.ref"] = {}
# Called as (obj, findable) when a strongly registered object leaves the
# registry (unregister) or rejoins it (register): engine/appc/native_combat
# keeps its mirror row's obj_id lookup in step, so native can_detect's probe
# walk skips the ids Python's skips.
_findable_hook = None


def get_object_by_id(obj_id: int) -> "TGObject | None":
    obj = _registry.get(obj_id)
    if obj is not None:
        return obj
    ref = _weak_registry.get(obj_id)
    if ref is None:
        # A condition (TGCondition: not a TGObject, E2M0.py:156): the
        # native id map's answer, None once it is dead (Stage 9+10 Task B6,
        # native/src/host/ai_ids.h; it replaced register_weak's entries).
        return _h.condition_by_obj_id(obj_id)
    obj = ref()
    if obj is None:
        # Referent already collected -- drop the dead entry rather than
        # leaving it to be found (and re-derefed) again.
        _weak_registry.pop(obj_id, None)
    return obj


def unregister(obj_id: int) -> None:
    """Drop an object from the id registry so get_object_by_id() (and thus
    App.TGObject_GetTGObjectPtr) returns None for it.

    Mirrors the original engine destroying a finished TGObject: some SDK code
    (notably MissionLib.QueueActionToPlay) stores a TGSequence's id and relies
    on that id becoming invalid once the sequence completes, so the next lookup
    returns null and a fresh master sequence is started. See
    engine/appc/actions.py TGSequence. engine/appc/events.py dispatch_passes
    also releases each event it dispatches once that dispatch has ended.
    """
    obj = _registry.pop(obj_id, None)
    if _weak_registry.pop(obj_id, None) is None and obj is None:
        # Neither table held it: a condition's entry goes from the native
        # id map (Stage 9+10 Task B6).
        _h.condition_obj_id_forget(obj_id)
    if obj is not None and _findable_hook is not None:
        _findable_hook(obj, False)


def register(obj: "TGObject") -> None:
    """Re-add an object to the id registry (e.g. a completed sequence that is
    replayed). Idempotent."""
    _registry[obj.GetObjID()] = obj
    if _findable_hook is not None:
        _findable_hook(obj, True)


def clear_weak() -> None:
    """Every weakly held entry gone: the weak table and the conditions'
    entries in the native id map (TGCondition's constructor makes them,
    Stage 9+10 Task B6; before it, register_weak's in the weak table)."""
    _weak_registry.clear()
    _h.condition_obj_ids_clear()


def hold_weakly(obj) -> None:
    """Move a TGObject's own entry from the strong registry to the weak one:
    still found by id while something holds it, freed with its last
    reference. For TGObjects the SDK creates and drops freely (ObjectGroup:
    ConditionInRange.SetObjects builds one per retarget; every TGEvent)."""
    obj_id = obj.GetObjID()
    if _registry.pop(obj_id, None) is not None:
        _weak_registry[obj_id] = _weak_entry(obj, obj_id)


def hold_tree_weakly(roots) -> None:
    """A UI subtree was deleted (DeleteChild / KillChildren): hold each
    widget in it, and its descendants, weakly from now on.

    BC deletes the children here. Held strongly, every menu row the SDK
    rebuilt or removed stayed alive -- Helm's hail and Science's scan
    buttons hold an event naming their ship, so each removed button kept a
    destroyed ship alive. Weak rather than gone, because our own code may
    detach a widget and add it back: while anything holds it, it is still
    found by id. `roots` may hold the (child, x, y) tuples TGPane keeps."""
    stack = list(roots)
    seen = set()
    while stack:
        w = stack.pop()
        if type(w) is tuple:
            w = w[0] if w else None
        d = getattr(w, "__dict__", None)
        if d is None or id(w) in seen:
            continue
        seen.add(id(w))
        obj_id = d.get("_obj_id")
        if obj_id is not None and _registry.get(obj_id) is w:
            del _registry[obj_id]
            _weak_registry[obj_id] = _weak_entry(w, obj_id)
        children = d.get("_children")
        if children:
            stack.extend(children)


def _weak_entry(obj, obj_id):
    """A weak registry entry that removes itself when `obj` is freed. Events
    are registered weakly, thousands a second in a fight: dead entries left
    for a lookup to find would grow the dict for the whole session."""
    def _gone(ref, obj_id=obj_id, entries=_weak_registry):
        if entries.get(obj_id) is ref:
            del entries[obj_id]
    return weakref.ref(obj, _gone)


def allocate_id() -> int:
    """Hand out the next object id without creating a TGObject. TGCondition
    (findable via TGObject_GetTGObjectPtr but deliberately NOT a TGObject:
    its explicit BC stubs, and before Stage 4d TGObject's catch-all, would
    have hidden condition-script bugs) takes the same next(_counter) in C
    (Stage 9+10 Task B6, native/src/host/ai_ids.h)."""
    return next(_counter)


class _Stub:
    """Recursive stub: attribute access and calls return another _Stub.

    Returned by the explicit stub of a BC method we have not implemented
    (engine/core/app_surface.py) so SDK scripts can chain calls like
    pMission.GetFriendlyGroup().AddName(...).

    Carries its own (name, owner) identity purely so stub_telemetry can report
    *what* was accessed; this does not change any behavior when telemetry is
    disabled.
    """

    def __init__(self, name: str = "?", owner: str = "?") -> None:
        self._stub_name = name
        self._stub_owner = owner

    def __getattr__(self, name: str) -> "_Stub":
        if name in ("_stub_name", "_stub_owner"):
            # Break the recursion if these are accessed before __init__ ran
            # (e.g. during unpickling) — never build a stub for them.
            raise AttributeError(name)
        if stub_telemetry.ENABLED and not (name.startswith("__") and name.endswith("__")):
            stub_telemetry.record_attr(self._stub_owner, self._stub_name + "." + name)
        return _Stub(name, self._stub_owner)

    def __call__(self, *args, **kwargs) -> "_Stub":
        return _Stub(self._stub_name, self._stub_owner)

    def __bool__(self) -> bool:
        if stub_telemetry.ENABLED:
            stub_telemetry.record_bool(self._stub_owner)
        return True

    def __hash__(self) -> int:
        return id(self)

    def __len__(self) -> int:
        return 0

    def __iter__(self):
        return iter([])

    def __getitem__(self, key) -> "_Stub":
        return _Stub()

    def __setitem__(self, key, value) -> None:
        pass

    def __delitem__(self, key) -> None:
        pass

    def __int__(self) -> int: return 0
    def __float__(self) -> float: return 0.0
    def __index__(self) -> int: return 0
    def __add__(self, o): return o if isinstance(o, str) else 0
    def __radd__(self, o): return o if isinstance(o, str) else 0
    def __sub__(self, o): return 0
    def __rsub__(self, o): return 0
    def __mul__(self, o): return 0
    def __rmul__(self, o): return 0
    def __truediv__(self, o): return 0.0
    def __rtruediv__(self, o): return 0.0
    def __floordiv__(self, o): return 0
    def __rfloordiv__(self, o): return 0
    def __mod__(self, o): return 0
    def __rmod__(self, o): return 0
    def __neg__(self): return 0
    def __pos__(self): return 0
    def __abs__(self): return 0
    def __or__(self, o): return 0
    def __ror__(self, o): return 0
    def __and__(self, o): return 0
    def __rand__(self, o): return 0
    def __xor__(self, o): return 0
    def __rxor__(self, o): return 0
    def __lshift__(self, o): return 0
    def __rshift__(self, o): return 0
    def __invert__(self): return 0
    def __lt__(self, o): return False
    def __le__(self, o): return False
    def __gt__(self, o): return False
    def __ge__(self, o): return False
    def __eq__(self, o): return isinstance(o, type(self))
    def __ne__(self, o): return not isinstance(o, type(self))


def implements(obj, name: str) -> bool:
    """True iff `obj`'s class really defines `name` somewhere in its MRO.

    The way to ask "does this object really support this call?". hasattr()
    cannot answer it for a BC name: the class carries an explicit stub for
    every BC method it has and we have not implemented
    (engine/core/app_surface.py), so hasattr() is True for it. Before Stage
    4d a catch-all __getattr__ made hasattr() vacuously True for EVERY name
    (that is how TorpedoTube.UpdateCharge reached 4.9M no-op stub hits --
    see docs/stub_heatmap.md); a name the class's BC class never had now
    raises AttributeError, as in BC.
    """
    # A plain loop, not any(... for ...). This is one of the hottest
    # primitives in the engine -- 254,400 calls in a 600-tick AI profile at 17
    # ships, plus 48,600 more from the motion path -- and at that volume the
    # generator expression is not free: it allocated a generator frame per
    # call and drove it through any(), which cProfile attributed as 763,200
    # <genexpr> calls and 254,400 any() calls, together roughly two thirds of
    # this function's total cost. The loop is identical in meaning, including
    # the short-circuit on the first match.
    #
    # ...and the loop itself is now cached per (class, name), because the
    # answer is a property of the CLASS and classes do not gain or lose methods
    # while the game runs. Measured at 100 ships: 2,400 calls/tick, ~36,000 per
    # frame, at only 2.2 MRO steps each -- a lot of calls through a very short
    # loop, which is why the win was worth benchmarking rather than assuming.
    # Micro-benchmarked before wiring it in: 315-430 ns walking vs ~127 ns
    # cached, so ~230 ns x 36,000 = ~8 ms/frame.
    #
    # Two-level (class -> {name: bool}) rather than a single dict keyed on the
    # tuple (class, name): building and hashing that tuple costs real time at
    # this volume, and the two-level form measured ~30 ns/call faster.
    #
    # STALENESS: the only way to invalidate this is to add or remove a method
    # on a class that has already been asked about. Nothing in the engine does
    # that -- ai_optimized builds NEW classes with type(), which get their own
    # entries -- but a test that monkey-patches a class would need
    # clear_implements_cache(). It is exported for exactly that.
    cls = type(obj)
    names = _IMPLEMENTS_CACHE.get(cls)
    if names is None:
        names = _IMPLEMENTS_CACHE[cls] = {}
    else:
        hit = names.get(name)
        if hit is not None:
            return hit
    hit = False
    for klass in cls.__mro__:
        attr = klass.__dict__.get(name, _MISSING)
        # A marked stub (engine/core/app_surface.py) is BC surface we have
        # NOT implemented: never an answer of yes.
        if attr is not _MISSING and not _app_surface.is_stub(attr):
            hit = True
            break
    names[name] = hit
    return hit


_MISSING = object()


# class -> {method name -> bool}. See implements() for the staleness argument.
_IMPLEMENTS_CACHE: dict = {}


def clear_implements_cache() -> None:
    """Drop the implements() cache.

    Needed only if a class gains or loses a method after something has already
    asked implements() about it -- i.e. monkey-patching in a test. Production
    code never mutates a class in place, so this is not on any hot path.
    """
    _IMPLEMENTS_CACHE.clear()


class TGObject(_h.NativeBase):
    """The root of every App class. Its C base, ``_dauntless_host.NativeBase``
    (native/src/host/native_base.h; C runtime phase 2 Task 5), carries the
    object's native records -- its combat-mirror row handle and, for an
    ObjectClass, its transform slot -- and frees them, deferred to the next
    drain point, when the object dies. Read the handle with
    ``_dauntless_host.handle_of(obj)`` (None: no row). The instance
    ``__dict__``, ``__weakref__``, ``isinstance`` and class-attribute
    assignment are a plain class's."""

    def __init_subclass__(cls, **kwargs):
        # BC's surface for the class, as explicit marked stubs
        # (engine/core/app_surface.py; Stage 4d). TGAction's own hook calls
        # this first, then wraps its Play/Start. Not for the property
        # classes (`_app_surface_bag`: engine/appc/properties.py), whose
        # data-bag catch-all is their surface.
        super().__init_subclass__(**kwargs)
        if getattr(cls, "_app_surface_bag", False):
            return
        _app_surface.install(cls)

    def __init__(self):
        self._obj_id = next(_counter)
        _registry[self._obj_id] = self

    # GetObjID is a C method descriptor: engine/appc/c_getters.py.
    #
    # No __getattr__ (Stage 4d): BC's TGObject-derived classes had none, so
    # a name a class's BC class never had raises AttributeError (SDK-forced),
    # BC names we have not implemented are explicit stubs
    # (engine/core/app_surface.py), and CPython can specialise every method
    # load on an App object (platform: a class with __getattr__ cannot be).


# The table's getters for TGObject, from the moment the class exists (Stage 4a).
_c_getters.install(TGObject)

# BC's TGObject surface as stubs (Stage 4d): imported here, after TGObject,
# because app_surface reads TGObject and _Stub from this module.
from engine.core import app_surface as _app_surface  # noqa: E402
_app_surface.install(TGObject)
