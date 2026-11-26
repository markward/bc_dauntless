"""The frozen Python event bus: a TEST ORACLE, not engine code.

Native App layer Stage 4d (spec docs/superpowers/specs/2026-11-15-native-app-
stage4d-event-bus-design.md §2.1). The bodies below are engine/appc/events.py's
event-bus bodies, VERBATIM as of b07115d3b (the range ``_resolve_handler`` ..
``dispatch_passes``): the module helpers, the instance chain
(``TGEventHandlerObject.ProcessEvent`` / ``_invoke_next_handler`` /
``CallNextHandler`` and the instance registrations), the wrapper
(``TGPythonInstanceWrapper.SetPyWrapper`` / ``GetPyWrapper`` / ``_owner_gone``
/ ``AddPythonMethodHandlerForInstance`` / ``ProcessEvent``) and the manager
(``TGEventManager`` registrations, ``RemoveBroadcastHandler``, ``AddEvent``,
``_dispatch``, the freed-owner sweep and drop, ``_log_broadcast_failure``).
Later Stage 4d tasks move these loops (and then the tables) into C++
(native/src/host/event_bus.cc) and delete the Python bodies; this file keeps
them, and the differential (tests/helpers/event_bus_diff.py) proves the C bus
against them.

Left out of the range, deliberately (our design): ``undefined_event_type_
summary_lines`` / ``_register_undefined_atexit`` (at-exit telemetry, not the
bus), ``TGEventHandlerObject_Cast`` (a cast), and ``_HandlerList`` (a data
type: the tables hold the real one; a copy below is installed only if events
no longer defines it).

EVOLUTION RULE (as the AI walker oracle's was, until Stage 7c retired it for
recorded vectors): a change to the bus's
BEHAVIOUR changes this oracle in the same commit. A PORT never edits an oracle
body: when a Stage 4d task replaces a body with C, or turns it into a thin
call into C, it adds the body's ``"Owner.attr"`` to :data:`PORTED` (so
``compare_with_events`` stops comparing it) and leaves the text here as it
is. While a body still exists in Python in events.py and is not PORTED,
``compare_with_events`` (run by the differential's test file) fails on any
drift between the two.

BEHAVIOUR CHANGES SINCE (each made here in the commit that made it in C):
T20 slice 20-L (Ruling T20-25, Mark's L-3 (a)) retired three honours -- the
bus reads an event's GetEventType / GetDestination through the getter the
App class declaring it installed (``_app_event_call``: the attribute the SLOT
reads) and runs a TGPythonInstanceWrapper's GetPyWrapper / ``_owner_gone`` as
the stock bodies (``_stock_get_py_wrapper`` / ``_stock_owner_gone``), a
subclass's override, a patch of the App class's own method and an instance
attribute never called (the patch half: fix round 1, Ruling T20-33); a duck
event or wrapper is still asked by attribute, and a destination's ProcessEvent
is still called by attribute (engine classes implement it in Python).

It cannot run as a standalone module: the bodies read events' module globals
(``_freed_types``, ``_SWEEP_SMALL``, ``_HandlerList``, ``TGEventHandlerObject``
...) exactly as they did when they lived there. :func:`installed` rebinds each
one (``types.FunctionType`` with ``events.__dict__`` as globals) onto the real
classes and module for the length of a ``with`` block, then puts back exactly
what was there (deleting what was absent). The holder classes below
(``class TGEventManager:`` ...) only carry the methods; they are never
instantiated, and name lookups inside the bodies resolve to events' real
classes.

THE ORACLE'S OWN TABLES (Task 5): the real classes keep their handler tables
in C++ now (native/src/host/event_bus.h), so the oracle cannot use them. The
bodies read ``self._handlers`` / ``self._dispatch_stack`` (handler objects),
``self._method_handlers`` (wrappers' own; the manager's broadcast list) and
``self._broadcast_handlers`` as they always did: :func:`installed` puts a
descriptor for each on the real classes that makes an object's private Python
table (empty) on its first read and stores it in the object's ``__dict__``, so
later reads see that dict entry directly. On exit the descriptors go and every
private table made is removed again. :func:`active` tells the differential's
table helpers which tables to read.
"""
# ruff: noqa
# flake8: noqa
from __future__ import annotations

import ast
import contextlib
import inspect
import textwrap
import types
import weakref

_MISSING = object()

#: "Owner.attr" entries of INSTALL_PLAN whose events.py body a port has
#: replaced (by C, or by a thin Python call into C). compare_with_events
#: skips them; their oracle text stays exactly as frozen.
PORTED = frozenset({
    # Task 2: the instance chain (native/src/host/event_bus.cc).
    "TGEventHandlerObject.ProcessEvent",
    "TGEventHandlerObject._invoke_next_handler",
    "TGEventHandlerObject.CallNextHandler",
    "TGPythonInstanceWrapper.ProcessEvent",
    "TGPythonInstanceWrapper.CallNextHandler",
    # Task 3: AddEvent and its dispatch (the sweep and the drop are C
    # helpers of it).
    "TGEventManager.AddEvent",
    "TGEventManager._dispatch",
    "TGEventManager._sweep_freed_owners",
    "TGEventManager._drop_dead_method_handlers",
    # Task 4: registration and removal, and the module helpers only they
    # called (inlined into the C bodies).
    "TGEventManager.AddBroadcastPythonFuncHandler",
    "TGEventManager.AddBroadcastPythonMethodHandler",
    "TGEventManager.RemoveBroadcastHandler",
    "events._owner_gone",
    "events._weak_filter",
    "events._filter_dead",
    "events._handler_dead",
    "events._dedupe_of",
    # Task 5: the tables are C++'s (spec R1). The instance registrations
    # are C over them; the dedupe-index helpers are inlined into the C
    # registration and dispatch (deleted from events).
    "TGEventHandlerObject.AddPythonFuncHandlerForInstance",
    "TGEventHandlerObject.RemoveHandlerForInstance",
    "TGEventHandlerObject.RemoveAllInstanceHandlers",
    "TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
    "events._reindex",
    "events._handler_key",
    "events._filter_target",
    # T20 slice 20-L (Ruling T20-25, L-3 (a)): the C bus's own rule for an
    # event's getters, no events.py body ever (see _app_event_call).
    "events._app_event_call",
    # Fix round 1 (Ruling T20-33): the stock wrapper bodies the C runs
    # inline, never the class attribute.
    "events._stock_get_py_wrapper",
    "events._stock_owner_gone",
})

#: What :func:`installed` binds, in order: (owner, attribute, oracle source).
#: owner "events" is the module; anything else is a class in events. The
#: wrapper's CallNextHandler is the base class's body (the wrapper inherits it
#: today; installed explicitly so a C descriptor on the wrapper is replaced).
INSTALL_PLAN = (
    ("events", "_resolve_handler", "_resolve_handler"),
    ("events", "_validate_event_type", "_validate_event_type"),
    ("events", "_owner_gone", "_owner_gone"),
    ("events", "_owner_freed_callback", "_owner_freed_callback"),
    ("events", "_weak_filter", "_weak_filter"),
    ("events", "_filter_target", "_filter_target"),
    ("events", "_filter_dead", "_filter_dead"),
    ("events", "_handler_dead", "_handler_dead"),
    ("events", "_reindex", "_reindex"),
    ("events", "_dedupe_of", "_dedupe_of"),
    ("events", "_handler_key", "_handler_key"),
    ("events", "_app_event_call", "_app_event_call"),
    ("events", "_stock_get_py_wrapper", "_stock_get_py_wrapper"),
    ("events", "_stock_owner_gone", "_stock_owner_gone"),
    ("events", "dispatch_passes", "dispatch_passes"),
    ("TGEventHandlerObject", "AddPythonFuncHandlerForInstance",
     "TGEventHandlerObject.AddPythonFuncHandlerForInstance"),
    ("TGEventHandlerObject", "RemoveHandlerForInstance",
     "TGEventHandlerObject.RemoveHandlerForInstance"),
    ("TGEventHandlerObject", "RemoveAllInstanceHandlers",
     "TGEventHandlerObject.RemoveAllInstanceHandlers"),
    ("TGEventHandlerObject", "ProcessEvent", "TGEventHandlerObject.ProcessEvent"),
    ("TGEventHandlerObject", "_invoke_next_handler",
     "TGEventHandlerObject._invoke_next_handler"),
    ("TGEventHandlerObject", "CallNextHandler",
     "TGEventHandlerObject.CallNextHandler"),
    ("TGPythonInstanceWrapper", "SetPyWrapper",
     "TGPythonInstanceWrapper.SetPyWrapper"),
    ("TGPythonInstanceWrapper", "GetPyWrapper",
     "TGPythonInstanceWrapper.GetPyWrapper"),
    ("TGPythonInstanceWrapper", "_owner_gone",
     "TGPythonInstanceWrapper._owner_gone"),
    ("TGPythonInstanceWrapper", "AddPythonMethodHandlerForInstance",
     "TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance"),
    ("TGPythonInstanceWrapper", "ProcessEvent",
     "TGPythonInstanceWrapper.ProcessEvent"),
    ("TGPythonInstanceWrapper", "CallNextHandler",
     "TGEventHandlerObject.CallNextHandler"),
    ("TGEventManager", "AddBroadcastPythonFuncHandler",
     "TGEventManager.AddBroadcastPythonFuncHandler"),
    ("TGEventManager", "AddBroadcastPythonMethodHandler",
     "TGEventManager.AddBroadcastPythonMethodHandler"),
    ("TGEventManager", "RemoveBroadcastHandler",
     "TGEventManager.RemoveBroadcastHandler"),
    ("TGEventManager", "AddEvent", "TGEventManager.AddEvent"),
    ("TGEventManager", "_dispatch", "TGEventManager._dispatch"),
    ("TGEventManager", "_sweep_freed_owners",
     "TGEventManager._sweep_freed_owners"),
    ("TGEventManager", "_drop_dead_method_handlers",
     "TGEventManager._drop_dead_method_handlers"),
    ("TGEventManager", "_log_broadcast_failure",
     "TGEventManager._log_broadcast_failure"),
)


def _events():
    from engine.appc import events
    return events


def _source_object(key):
    """The oracle's own (unbound) object for `key`: a function, or the
    staticmethod for ``_log_broadcast_failure``."""
    if "." not in key:
        return globals()[key]
    cls, name = key.split(".")
    return globals()[cls].__dict__[name]


def _rebind(obj, g, code=None):
    """`obj` (a function or staticmethod) with globals `g`."""
    if isinstance(obj, staticmethod):
        return staticmethod(_rebind(obj.__func__, g, code))
    fn = types.FunctionType(code or obj.__code__, g, obj.__name__,
                            obj.__defaults__, obj.__closure__)
    fn.__kwdefaults__ = obj.__kwdefaults__
    fn.__annotations__ = dict(obj.__annotations__)
    fn.__doc__ = obj.__doc__
    fn.__qualname__ = obj.__qualname__
    return fn


def _mutated(key, edits, g):
    """The oracle object for `key` with textual `edits` [(old, new)] applied,
    compiled and bound to `g`. For the differential's teeth tests only."""
    src = inspect.getsource(_source_object(key))
    for old, new in edits:
        assert old in src, "mutation %r: %r not in the body" % (key, old)
        src = src.replace(old, new)
    src = textwrap.dedent(src)
    ns = {"__builtins__": __builtins__}
    exec(compile("from __future__ import annotations\n" + src,
                 "<event-bus-oracle mutant %s>" % key, "exec"), ns)
    name = key.split(".")[-1]
    return _rebind(ns[name], g)


def _owner(events, owner):
    return events if owner == "events" else getattr(events, owner)


def _current(events, owner, attr):
    target = _owner(events, owner)
    d = vars(target)
    return d.get(attr, _MISSING)


def snapshot_bindings():
    """{"Owner.attr": what that owner's own namespace binds now} for every
    entry of :data:`INSTALL_PLAN` (``_MISSING`` when it binds nothing)."""
    events = _events()
    return {"%s.%s" % (o, a): _current(events, o, a)
            for o, a, _k in INSTALL_PLAN}


#: Module data the bodies read, installed only when events lacks them (a
#: later task may move them into C++): the oracle then keeps its own.
def _fallback_globals():
    import sys
    import traceback
    import weakref
    from engine.core import stub_telemetry
    from engine.core.ids import unregister
    return {
        "_HandlerList": _HandlerList,
        "_WeakRef": weakref.ref,
        "_freed_types": {},
        "_freed_carry": {},
        "_SWEEP_SMALL": 64,
        "_PRUNE_FLOOR": 32,
        "sys": sys,
        "traceback": traceback,
        "weakref": weakref,
        "_release_id": unregister,
        "stub_telemetry": stub_telemetry,
        "_warned_event_types": set(),
        "_undefined_event_types": {},
        "_register_undefined_atexit": lambda: None,
    }


#: (owner class, attribute, factory) for each private table the oracle's
#: bodies read (see the module doc).
_PRIVATE_TABLES = (
    ("TGEventHandlerObject", "_handlers", dict),
    ("TGEventHandlerObject", "_dispatch_stack", list),
    ("TGPythonInstanceWrapper", "_method_handlers", dict),
    ("TGEventManager", "_broadcast_handlers", dict),
    ("TGEventManager", "_method_handlers", dict),
)

#: How many installed() blocks are open (the oracle is the bus while > 0).
_active = [0]


def active():
    """True while :func:`installed` runs the oracle (its private tables are
    the tables)."""
    return _active[0] > 0


class _PrivateTable:
    """A non-data descriptor: the first read of `name` on an object makes its
    private table and stores it in the object's ``__dict__`` (which every
    later read finds first). Every object given one is recorded."""

    def __init__(self, name, factory, made):
        self.name, self.factory, self.made = name, factory, made

    def __get__(self, obj, cls=None):
        if obj is None:
            return self
        value = self.factory()
        vars(obj)[self.name] = value
        self.made.append((weakref.ref(obj), self.name))
        return value


@contextlib.contextmanager
def installed(mutations=None):
    """Run the bus as the oracle for the length of the block.

    `mutations` ({key: [(old, new), ...]}, key as in INSTALL_PLAN's third
    column) installs a textually edited body instead: used only to prove the
    differential catches a wrong implementation."""
    events = _events()
    g = events.__dict__
    mutations = mutations or {}
    unknown = set(mutations) - {k for _o, _a, k in INSTALL_PLAN}
    assert not unknown, unknown
    saved = []
    made = []
    _active[0] += 1
    try:
        for owner, attr, factory in _PRIVATE_TABLES:
            target = _owner(events, owner)
            assert attr not in vars(target), (owner, attr)
            saved.append((target, attr, _MISSING))
            setattr(target, attr, _PrivateTable(attr, factory, made))
        for name, value in _fallback_globals().items():
            if name not in g:
                saved.append((events, name, _MISSING))
                setattr(events, name, value)
        built = {}
        for owner, attr, key in INSTALL_PLAN:
            if key not in built:
                built[key] = (_mutated(key, mutations[key], g)
                              if key in mutations
                              else _rebind(_source_object(key), g))
            target = _owner(events, owner)
            saved.append((target, attr, vars(target).get(attr, _MISSING)))
            setattr(target, attr, built[key])
        yield
    finally:
        _active[0] -= 1
        for target, attr, old in reversed(saved):
            if old is _MISSING:
                if attr in vars(target):
                    delattr(target, attr)
            else:
                setattr(target, attr, old)
        for ref, attr in made:
            obj = ref()
            if obj is not None:
                vars(obj).pop(attr, None)


def _ast_of(obj):
    if isinstance(obj, staticmethod):
        obj = obj.__func__
    return ast.dump(ast.parse(textwrap.dedent(inspect.getsource(obj))))


def compare_with_events():
    """(number checked, [mismatched keys]) for every INSTALL_PLAN entry whose
    events binding is still a Python function defined in events.py. Entries
    that are absent or not Python (a C descriptor) are skipped: the Python
    body has been replaced, and the oracle is now the only copy."""
    events = _events()
    checked, mismatched = 0, []
    for owner, attr, key in INSTALL_PLAN:
        if "%s.%s" % (owner, attr) in PORTED:
            continue
        cur = _current(events, owner, attr)
        fn = cur.__func__ if isinstance(cur, staticmethod) else cur
        if not isinstance(fn, types.FunctionType):
            continue
        if fn.__code__.co_filename != events.__file__:
            continue
        checked += 1
        if _ast_of(cur) != _ast_of(_source_object(key)):
            mismatched.append("%s.%s" % (owner, attr))
    return checked, mismatched


class _HandlerList(list):
    """events._HandlerList as of b07115d3b; installed only if events no longer
    defines one (see _fallback_globals)."""
    __slots__ = ("_dedupe",)

    def __init__(self, *args):
        super().__init__(*args)
        self._dedupe = None


# -- the bus, verbatim from b07115d3b:engine/appc/events.py ----------------


def _resolve_handler(qualified_name: str):
    """Resolve 'module.func' to the callable, or None if not found."""
    dot = qualified_name.rfind(".")
    if dot == -1:
        return None
    mod_name, func_name = qualified_name[:dot], qualified_name[dot + 1:]
    mod = sys.modules.get(mod_name)
    if mod is None:
        return None
    return getattr(mod, func_name, None)


def _validate_event_type(event_type, where: str) -> bool:
    """False if `event_type` is not a usable dict key.

    An ET_* constant absent from our App.py resolves through App's module
    __getattr__ (App.py:1935) to a _NamedStub. We key handlers on the raw
    object; _Stub.__hash__ is id(self) and __getattr__ does NOT memoize ET_*
    names, so every access mints a FRESH key -- the handler becomes unreachable
    forever. 120 stub ET_ names across ~270 SDK sites are dead this way.

    We RECORD (surfacing it in docs/stub_heatmap.md) and report once per name in
    an at-exit summary -- see undefined_event_type_summary_lines(). We do NOT
    warn at registration: that fired before the first frame of every run and
    duplicated names the stub-telemetry table already prints. We also do NOT
    refuse: Tactical/Interface/CinematicInterfaceHandlers.py:15 keeps a
    module-level stub as a LIVE same-object dispatch key (registered :229, fired
    :275 through that same global), so refusing would break it.

    Test `not isinstance(x, int)` -- NOT isinstance(x, App._NamedStub). There are
    two unrelated _Stub hierarchies (App._Stub and engine.core.ids._Stub) and a
    class check would miss one.
    """
    if isinstance(event_type, int):
        return True
    # Read the INSTANCE __dict__ directly -- never `getattr(event_type, ...)`
    # for a stub-carried name. Both stub hierarchies vend a fresh truthy stub
    # from __getattr__ for ANY missing attribute (including a wrong guess at
    # the name field), so a `getattr(...) or repr(...)` fallback never reaches
    # `repr`: App._NamedStub stores the name at `_name`; engine.core.ids._Stub
    # stores it at `_stub_name` (no `_name` at all) -- guessing `_name` on the
    # latter silently vends another stub, whose default object.__repr__ embeds
    # the object id, so the "once per name" guard below keys on id() and never
    # collapses (unbounded warnings + telemetry rows keyed on garbage ids).
    d = getattr(event_type, "__dict__", {})
    name = d.get("_name") or d.get("_stub_name") or repr(event_type)
    stub_telemetry.record_attr("EventType", name)
    if name not in _warned_event_types:
        _warned_event_types.add(name)
        _register_undefined_atexit()
    # Distinct handlers only: one handler re-registering every mission swap is
    # still ONE dead handler, and the summary should not grow with swap count.
    handlers = _undefined_event_types.setdefault(name, [])
    if where not in handlers:
        handlers.append(where)
    return False


def _owner_gone(wrapper) -> bool:
    """True for a wrapper whose weakly held owner is gone. Anything without
    the method (a stub, a test double) is never treated as dead.

    T20 slice 20-L (Ruling T20-25, L-3 (a); an oracle BEHAVIOUR change, the
    evolution rule): a TGPythonInstanceWrapper's is the stock method, a
    subclass's override never called; only a duck wrapper's class is asked."""
    if issubclass(type(wrapper), TGPythonInstanceWrapper):
        return _stock_owner_gone(wrapper)
    gone = getattr(type(wrapper), "_owner_gone", None)
    return gone is not None and gone(wrapper)


def _stock_get_py_wrapper(wrapper):
    """TGPythonInstanceWrapper.GetPyWrapper's stock body, as the C bus runs
    it inline for every wrapper (T20 slice 20-L fix round 1, Ruling T20-33):
    never the class attribute, so a patch of the App class's own method is
    ignored as a subclass's override is. Not a body events.py ever had."""
    ref = wrapper._py_ref
    if ref is not None:
        return ref()
    return wrapper._py_wrapper


def _stock_owner_gone(wrapper):
    """TGPythonInstanceWrapper._owner_gone's stock body, inline (as
    _stock_get_py_wrapper)."""
    ref = wrapper._py_ref
    return ref is not None and ref() is None


def _app_event_call(event, name):
    """`event.<name>()` (GetEventType, GetDestination) as the C bus calls it
    (T20 slice 20-L, Ruling T20-25, L-3 (a); native/src/host/event_bus.cc
    event_getters, method_table.h resolve_slot): the SLOT getter the App
    class declaring `name` installed, on the first App class of the event's
    MRO (TGEvent, App's _TGTypedEvent) -- the attribute it reads
    (``_event_type`` / ``_destination``), never the class attribute, so a
    subclass's getter, a patch of the App class's own and an instance
    attribute are all ignored (fix round 1, Ruling T20-33: a patch of the
    App class itself too); an object no App class declares it on (a duck)
    by attribute. Not a body events.py ever had: the C bus's own rule."""
    import _dauntless_host as _h
    from engine.appc import c_getters
    for klass in type(event).__mro__:
        try:
            app = c_getters.class_of(klass.__qualname__) is klass
        except KeyError:
            app = False
        mid = dict(_h.method_table(klass.__qualname__)).get(name) if app else None
        if mid is not None:
            info = _h.method_table_info(mid)
            assert info["kind"] == "slot", info
            return getattr(event, info["reads"])
    return getattr(event, name)()


def _owner_freed_callback(wrapper):
    """The weakref callback for `wrapper`'s owner: record the event types
    the wrapper's broadcast handlers are under. Records only. It runs
    wherever a collection happens, including inside code that walks a
    handler list by index (RemoveBroadcastHandler), so the pruning waits
    for TGEventManager.AddEvent."""
    wrapper_ref = weakref.ref(wrapper)

    def freed(_ref):
        w = wrapper_ref()
        if w is None:
            return              # gone too: no entry can hold it
        types = w.__dict__.get("_broadcast_types")
        if not types:
            return
        pending = _freed_types
        for et in types:
            pending[et] = pending.get(et, 0) + 1
    return freed


def _weak_filter(target):
    """A method handler's destination filter, held weakly where possible.

    The filter matches by identity, so once nothing else holds the object no
    event can name it and the handler can never run again. BC drops such
    handlers with the destination object; SDK ConditionInRange.SetObjects
    relies on that (a fresh ObjectGroup per retarget, the old one dropped,
    its handlers never removed)."""
    if target is None:
        return None
    try:
        return weakref.ref(target)
    except TypeError:
        return target                   # not weakly referenceable: as before


def _filter_target(stored):
    return stored() if type(stored) is _WeakRef else stored


def _filter_dead(stored) -> bool:
    return type(stored) is _WeakRef and stored() is None


def _handler_dead(entry) -> bool:
    """A (wrapper, method, filter) entry that can never run again: its owner
    was freed, or the one object it was filtered on was."""
    return _owner_gone(entry[0]) or _filter_dead(entry[2])


def _reindex(handlers: "_HandlerList") -> list:
    keys = {}
    for h in handlers:
        key = _handler_key(h)
        if key is not None and key not in keys:
            keys[key] = h           # the first occurrence: the one that runs
    dedupe = [len(handlers), keys, len(handlers)]
    handlers._dedupe = dedupe
    return dedupe


def _dedupe_of(handlers: "_HandlerList") -> list:
    dedupe = handlers._dedupe
    if dedupe is None or dedupe[0] != len(handlers):
        dedupe = _reindex(handlers)
    return dedupe


def _handler_key(entry):
    """The dedupe-index key of a stored (wrapper, method, filter) entry:
    (id(wrapper), method, id(filter target) or None). None for an entry
    whose filter is already freed: it can never match a registration."""
    target = _filter_target(entry[2])
    if target is None:
        if entry[2] is not None:
            return None
        return (id(entry[0]), entry[1], None)
    return (id(entry[0]), entry[1], id(target))


def dispatch_passes(event) -> bool:
    """Post `event` and report whether its destination's instance-handler
    chain ran to the end. A handler that returns without CallNextHandler
    stops the chain -- BC's way of cancelling an event's default effect
    (E3M2 CoreDamage; MissionLib.IgnoreEvent). No handlers = passes.
    TGPythonInstanceWrapper destinations have no chain-stop concept, so they always report passed.

    The event is released from the id registry once its synchronous dispatch
    ends: it is dead afterwards, and radiation fires ~270 of these a second
    near Vesuvi, each otherwise strongly held forever (final review #4)."""
    import App
    from engine.core.ids import unregister
    event._chain_passed = True
    try:
        App.g_kEventManager.AddEvent(event)
    finally:
        unregister(event.GetObjID())
    return event._chain_passed is True


class TGEventHandlerObject:
    """Holder: TGEventHandlerObject's replaced methods (installed onto the real class)."""


    def AddPythonFuncHandlerForInstance(self, event_type: int, qualified_name: str) -> None:
        _validate_event_type(event_type, "AddPythonFuncHandlerForInstance(%s)" % qualified_name)
        self._handlers.setdefault(event_type, []).append(qualified_name)


    def RemoveHandlerForInstance(self, event_type: int, qualified_name: str) -> None:
        handlers = self._handlers.get(event_type, [])
        if qualified_name in handlers:
            handlers.remove(qualified_name)


    def RemoveAllInstanceHandlers(self) -> None:
        self._handlers.clear()


    def ProcessEvent(self, event: TGEvent) -> None:
        """Dispatch through this object's instance-handler chain, BC-faithfully.

        BC's handler chain is LIFO: the MOST-RECENTLY-registered handler runs
        first, and control passes to the next (older) handler ONLY when a
        handler calls ``pObject.CallNextHandler(pEvent)``. A handler that
        returns without calling it STOPS the chain. This is load-bearing: on
        the Helm menu both HelmMenuHandlers.Hail (registered first, at bridge
        load) and E1M2.HailHandler (registered later, at mission init) handle
        ET_HAIL. HailHandler runs first, handles "Haven"/"Facility", and
        returns without CallNextHandler — so the generic Hail "no response"
        never fires and the mission's Soams sequence runs cleanly. Running all
        handlers forward (the old behaviour) let both fire, so hailing the
        colony played "no response" and stepped on the mission dialogue."""
        names = self._handlers.get(_app_event_call(event, "GetEventType"), [])
        if not names:
            return
        frame = [list(reversed(names)), 0, event, False]   # [chain, next_index, event, passed]
        self._dispatch_stack.append(frame)
        try:
            self._invoke_next_handler(frame)
        finally:
            self._dispatch_stack.pop()
            event._chain_passed = frame[3]


    def _invoke_next_handler(self, frame) -> None:
        chain, index, event = frame[0], frame[1], frame[2]
        if index >= len(chain):
            frame[3] = True
            return
        frame[1] = index + 1
        fn = _resolve_handler(chain[index])
        if fn is None:
            # Unresolvable handler (module/func gone) — skip to the next rather
            # than silently stalling the chain (which would drop the default).
            self._invoke_next_handler(frame)
            return
        # Exceptions propagate: the gameloop harness relies on a crashing
        # handler surfacing as a loop failure (test_loop_fail_bad_timer), and
        # button-click dispatch swallows+logs at SendActivationEvent.
        fn(self, event)


    def CallNextHandler(self, event=None) -> None:
        """Pass control to the next (older) handler in the chain currently
        dispatching on this object. No-op outside a dispatch — SDK handlers
        call it defensively, and it's the chain terminator when the current
        handler is the oldest."""
        if self._dispatch_stack:
            self._invoke_next_handler(self._dispatch_stack[-1])


class TGPythonInstanceWrapper:
    """Holder: TGPythonInstanceWrapper's replaced methods (installed onto the real class)."""


    def SetPyWrapper(self, instance) -> None:
        """Point the wrapper at `instance`.

        An instance that keeps this wrapper on itself (the SDK idiom above:
        `self.pEventHandler = wrapper` and then `SetPyWrapper(self)`) is held
        WEAKLY. BC's wrapper cannot own its instance: Python 1.5 has no
        cyclic collector, and SDK classes rely on being freed when their last
        outside reference goes (Conditions/ConditionIncomingTorps.py swaps
        its internal object on a retarget and never unregisters the old
        one). Held strongly, every discarded condition stayed on the event
        bus for the rest of the mission. Any other instance is held strongly,
        as before: engine and test code hand over objects nobody else keeps."""
        self._py_wrapper = None
        self._py_ref = None
        if instance is None:
            return
        held = getattr(instance, "__dict__", None)
        if isinstance(held, dict) and any(v is self for v in held.values()):
            try:
                self._py_ref = weakref.ref(
                    instance, _owner_freed_callback(self))
                return
            except TypeError:
                pass                    # not weakly referenceable
        self._py_wrapper = instance


    def GetPyWrapper(self):
        ref = self._py_ref
        if ref is not None:
            return ref()
        return self._py_wrapper


    def _owner_gone(self) -> bool:
        """True once a weakly held owner has been freed: this wrapper's
        broadcast handlers are dead and the event manager drops them."""
        ref = self._py_ref
        return ref is not None and ref() is None


    def AddPythonMethodHandlerForInstance(self, event_type: int, method_name: str) -> None:
        """Register a self-targeted method handler. Used by SDK conditions
        that listen for events sent directly to the wrapper (e.g. timer
        events) rather than broadcast across the bus."""
        _validate_event_type(event_type, "AddPythonMethodHandlerForInstance(%s)" % method_name)
        self._method_handlers.setdefault(event_type, []).append(method_name)


    def ProcessEvent(self, event):
        """Dispatch a direct-to-wrapper event to the registered method on
        the wrapped Python instance. Overrides the parent's qualified-
        function dispatch since this wrapper uses instance methods."""
        names = self._method_handlers.get(
            _app_event_call(event, "GetEventType"), [])
        py = _stock_get_py_wrapper(self)
        if py is None:
            return
        for name in names:
            fn = getattr(py, name, None)
            if fn is not None:
                fn(event)


class TGEventManager:
    """Holder: TGEventManager's replaced methods (installed onto the real class)."""


    def AddBroadcastPythonFuncHandler(
        self, event_type: int, dest: "TGEventHandlerObject", qualified_name: str, *extra
    ) -> None:
        """Register a module-qualified broadcast handler.

        `extra[0]`, when present, is BC's destination FILTER: dispatch is
        restricted to events whose destination IS that object (identity, not
        equality -- `_Stub.__eq__` is type-based, so == would match unrelated
        stubs). 10 SDK sites pass one, including
        Bridge/PowerDisplay.py:337-341, whose tractor and cloak HUD handlers
        re-read state off `pEvent.GetDestination()` and therefore repaint the
        PLAYER's indicator from whatever ship the event names. Dropping the
        filter made every NPC's cloak/tractor repaint the player's HUD.
        Mirrors AddBroadcastPythonMethodHandler, which has always filtered.

        The filter is held weakly (_weak_filter), as the method handlers'
        is: a handler filtered on an object can never run once that object
        is gone, and BC drops it with the object. PowerDisplay registers
        its HUD handlers filtered on the player's subsystems, and Quick
        Battle recreates the player every battle, so each battle's old
        player stayed alive in these lists."""
        _validate_event_type(event_type, "AddBroadcastPythonFuncHandler(%s)" % qualified_name)
        self._broadcast_handlers.setdefault(event_type, []).append(
            (dest, qualified_name, _weak_filter(extra[0]) if extra else None))


    def AddBroadcastPythonMethodHandler(
        self, event_type: int, wrapper: "TGPythonInstanceWrapper",
        method_name: str, target=None,
    ) -> None:
        """Method-based broadcast handler. Mirrors AddBroadcastPythonFuncHandler
        but dispatches `getattr(wrapper.GetPyWrapper(), method_name)(evt)`
        instead of a module-qualified function. `target` (if given) restricts
        dispatch to events whose destination matches `target` by identity;
        None matches all events of `event_type`.

        An identical registration (same wrapper and target by identity, same
        method) is kept ONCE. SDK Conditions/ConditionInRange.SetObjects
        re-registers its handlers on every run -- from SetTarget and from its
        own GroupChanged handler, which re-registers GroupChanged itself -- so
        appending blindly doubled that handler per ET_OBJECT_GROUP_CHANGED.
        Identity, not ==: `_Stub.__eq__` is type-based.

        Constant time: the duplicate check reads an index, never the list.
        SDK ConditionInRange.SetTarget registers a handler set per AI
        retarget, and walking every handler of the type per registration
        (thousands in a large Quick Battle) made each retarget cost
        milliseconds -- several on one tick were the 25-30 ms gl.ai hitch.
        Dead entries (owner or filter freed) never run; they are dropped at
        dispatch, as before, and here whenever the list has doubled since
        its last prune, so the list stays within twice its live size."""
        _validate_event_type(event_type, "AddBroadcastPythonMethodHandler(%s)" % method_name)
        handlers = self._method_handlers.get(event_type)
        if type(handlers) is not _HandlerList:
            handlers = _HandlerList(handlers or ())
            self._method_handlers[event_type] = handlers
        dedupe = _dedupe_of(handlers)
        key = (id(wrapper), method_name,
               None if target is None else id(target))
        found = dedupe[1].get(key)
        stale = False
        if found is not None:
            if (found[0] is wrapper and not _handler_dead(found)
                    and _filter_target(found[2]) is target):
                return
            # The indexed entry is dead: its filter was freed (and the id
            # possibly reused by `target`) or its owner was.
            stale = True
        if stale or len(handlers) >= max(2 * dedupe[2], _PRUNE_FLOOR):
            # In place: a dispatch in progress iterates a snapshot.
            handlers[:] = [h for h in handlers if not _handler_dead(h)]
            dedupe = _reindex(handlers)
        entry = (wrapper, method_name, _weak_filter(target))
        handlers.append(entry)
        types = getattr(wrapper, "__dict__", {}).get("_broadcast_types")
        if types is not None:
            types.add(event_type)
        dedupe[1][key] = entry
        dedupe[0] = len(handlers)


    def RemoveBroadcastHandler(
        self, event_type: int, dest_or_wrapper, qualified_name_or_method: str,
        target=None,
    ) -> None:
        """Remove a previously-added broadcast handler.

        Supports both `(eType, dest, qualified_name)` (func handler, legacy)
        and `(eType, wrapper, method_name[, target])` (method handler, new).
        Falls through to the func-handler list first; if not found there,
        tries the method-handler list."""
        # Func handlers: (dest, qualified_name).  Identity-compare the object.
        # `entry in list` / list.remove() compare with ==, and _Stub.__eq__ is
        # TYPE-based -- any all-stub tuple equals any other, so == would delete
        # the WRONG handler. Only the first element needs to be a stub.
        func_handlers = self._broadcast_handlers.get(event_type, [])
        for i, (d, q, _t) in enumerate(func_handlers):
            if d is dest_or_wrapper and q == qualified_name_or_method:
                del func_handlers[i]
                return
        # Method handlers: (wrapper, method_name, target).
        method_handlers = self._method_handlers.get(event_type, [])
        for i, (w, m, t) in enumerate(method_handlers):
            if (w is dest_or_wrapper and m == qualified_name_or_method
                    and not _filter_dead(t) and _filter_target(t) is target):
                entry = method_handlers[i]
                del method_handlers[i]
                # Keep the dedupe index in step (it is rebuilt instead when
                # it was already out of step with this list).
                dedupe = getattr(method_handlers, "_dedupe", None)
                if dedupe is not None and dedupe[0] == len(method_handlers) + 1:
                    key = _handler_key(entry)
                    if dedupe[1].get(key) is entry:
                        del dedupe[1][key]
                    dedupe[0] = len(method_handlers)
                return


    def AddEvent(self, event: TGEvent) -> None:
        """Dispatch `event` now, then release it from the id registry.

        BC deletes an event once it has been processed; nothing looks one up
        by id afterwards (no SDK script does, and the engine's id lookups
        are all for objects). Held in the registry, every event ever posted
        stayed alive with the objects it names as source and destination:
        a 36-ship Quick Battle left ~7,000 events behind per battle, and
        they kept its ships and ObjectGroups (with their handlers) alive.
        A holder that keeps the event (a TGTimer, a button) still has it and
        can post it again; only the id lookup goes, as in dispatch_passes."""
        if _freed_types:
            self._sweep_freed_owners()
        try:
            self._dispatch(event)
        finally:
            obj_id = getattr(event, "_obj_id", None)
            if obj_id is not None:
                _release_id(obj_id)


    def _dispatch(self, event: TGEvent) -> None:
        # Destination dispatch is deliberately UNguarded: engine-internal
        # actions rely on ProcessEvent exceptions propagating (see
        # test_loop_fail_bad_timer). Broadcast dispatch below is
        # log-and-continue, matching original BC: embedded CPython printed
        # the traceback and the engine kept ticking, so one broken SDK
        # handler never killed the loop.
        dest = _app_event_call(event, "GetDestination")
        if dest is not None and isinstance(dest, TGEventHandlerObject):
            dest.ProcessEvent(event)
        # Func-broadcast handlers (existing). Iterate a SNAPSHOT of the list:
        # SDK handlers re-register themselves mid-dispatch (PowerDisplay.
        # HandleSetPlayer -> Init -> RemoveEventHandlers/AddEventHandlers);
        # mutating the live list shifts later entries left, so the iterator
        # skips the next sibling (bridge_officers.OnSetPlayer — the QB
        # helm-wiring regression) and revisits the re-appended self instead.
        func_pruned = False
        for bd, name, target in list(
            self._broadcast_handlers.get(_app_event_call(event, "GetEventType"), [])
        ):
            if type(target) is _WeakRef:
                target = target()
                if target is None:      # the filtered-on object was freed
                    if not func_pruned:
                        func_pruned = True
                        funcs = self._broadcast_handlers.get(
                            _app_event_call(event, "GetEventType"))
                        if funcs:
                            funcs[:] = [h for h in funcs if not _filter_dead(h[2])]
                    continue
            if (target is not None
                    and _app_event_call(event, "GetDestination") is not target):
                continue
            fn = _resolve_handler(name)
            if fn is not None:
                try:
                    fn(bd, event)
                except Exception:
                    self._log_broadcast_failure(name, event)
        # Method-broadcast handlers (new). Snapshot for the same reason.
        pruned = False
        for entry in list(
            self._method_handlers.get(_app_event_call(event, "GetEventType"), [])
        ):
            wrapper, method_name, target = entry
            # Inline _handler_dead: this loop is hot (every hit event).
            if type(target) is _WeakRef:
                target = target()
                if target is None:      # the filtered-on object was freed
                    if not pruned:
                        pruned = True
                        self._drop_dead_method_handlers(_app_event_call(event, "GetEventType"))
                    continue
            if (target is not None
                    and _app_event_call(event, "GetDestination") is not target):
                continue
            py = (_stock_get_py_wrapper(wrapper)
                  if issubclass(type(wrapper), TGPythonInstanceWrapper)
                  else wrapper.GetPyWrapper())
            if py is None:
                if not pruned and _owner_gone(wrapper):
                    pruned = True
                    self._drop_dead_method_handlers(_app_event_call(event, "GetEventType"))
                continue
            if py is not None:
                method = getattr(py, method_name, None)
                if method is not None:
                    try:
                        method(event)
                    except Exception:
                        self._log_broadcast_failure(
                            "%s.%s" % (type(py).__name__, method_name), event
                        )


    def _sweep_freed_owners(self) -> None:
        """Prune the handler lists of owners freed since the last event.

        Without it a dead wrapper waited for its event type to be posted
        again, and types that rarely fire (StartedOrbit, Entered/ExitedSet,
        Entered/ExitedNebula, GroupChanged, ObjectDeleted) kept every
        earlier Quick Battle's music and helm-orbit condition wrappers. OUR
        design: BC drops a handler with its destination object, in C++."""
        global _freed_types
        pending, _freed_types = _freed_types, {}
        for et, deaths in pending.items():
            deaths += _freed_carry.pop(et, 0)
            handlers = self._method_handlers.get(et)
            if not handlers:
                continue
            if len(handlers) <= _SWEEP_SMALL or 2 * deaths >= len(handlers):
                self._drop_dead_method_handlers(et)
            else:
                _freed_carry[et] = deaths


    def _drop_dead_method_handlers(self, event_type: int) -> None:
        """Drop every handler of `event_type` whose owner has been freed."""
        handlers = self._method_handlers.get(event_type)
        if handlers:
            handlers[:] = [h for h in handlers if not _handler_dead(h)]
            if type(handlers) is _HandlerList:
                _reindex(handlers)


    @staticmethod
    def _log_broadcast_failure(handler_desc: str, event: TGEvent) -> None:
        """Print the active exception's full traceback to stderr, prefixed
        with a line pinpointing the failing handler + event type. Always on
        (never dev-mode-gated): a silently-swallowed handler crash is worse
        than a noisy log."""
        print(
            "[events] broadcast handler %r raised for event type %s "
            "— continuing" % (handler_desc, event.GetEventType()),
            file=sys.stderr,
        )
        traceback.print_exc(file=sys.stderr)
