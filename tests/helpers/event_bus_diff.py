"""The event-bus differential harness (native App layer Stage 4d, Task 1).

``run(seed, impl)`` drives one seeded, re-entrant op sequence through the bus
and returns its TRACE; ``run_case(name, impl)`` does the same for a named,
deterministic case (:data:`CASES`). ``impl`` names an entry of :data:`IMPLS`
(a context manager factory): ``"live"`` is whatever engine/appc/events.py
runs (Python today, the C bus from Task 2 on) and ``"oracle"`` installs the
frozen Python bus (tests/helpers/event_bus_oracle.py) over it. Two traces are
compared with :func:`first_difference`.

The trace (spec §2.1), as plain values, never the objects themselves:

* ``("call", handler, receiver, event, type, destination)`` for every handler
  the bus calls (destination as it stands at the call), then
  ``("raise", handler, exception type)`` if it raised;
* ``("spy", "gd"|"gt", event)`` for each ``GetDestination`` /
  ``GetEventType`` call on a :class:`_SpyEvent` (an event class with Python
  getters). The bus itself never calls them (T20 slice 20-L, Ruling T20-25
  L-3 (a): it reads TGEvent's C getters, a subclass's never consulted), so
  a spy row is a Python caller's read and none comes from the bus;
* ``("eq", name, other)`` for each ``==`` a remove makes against a
  :class:`_EqSpy` name;
* ``("op", ...)`` / ``("act", ...)`` for what the fuzzer did, and
  ``("result", label, "ok"|"raise", value-or-exception type)`` per bus call;
* after every ``AddEvent`` / ``ProcessEvent`` / ``dispatch_passes``:
  ``("state", tables, chain_passed, freed_types, freed_carry)`` and, when the
  bus logged a failure, ``("stderr", text)`` (traceback frames inside the bus
  itself and memory addresses normalised away: a C bus has no Python frame
  there).

Objects are named by creation order (``O0`` handler objects, ``W0`` wrappers,
``P0`` owners, ``X0`` filter targets, ``E0`` events ...), never ``id()``.

Determinism (our design, so a difference is never harness noise): automatic
gc is off for a run (``gc.collect`` happens only where the sequence says),
handler actions draw from the seed's one RNG in call order, and the only
objects ever used as a registration filter are the pool built at the start of
a run and the objects of the ``id_reuse`` op, which allocates until it gets
the freed filter's address back. So a stale dedupe-index hit (a freed
filter's id reused) happens exactly where the sequence asks for it.

TABLE ACCESS: the handler tables are read ONLY by :func:`tables_view`, cleared
only by :func:`reset_tables`, saved/restored by :func:`_save_tables` /
:func:`_restore_tables`, and mutated from outside the bus only by the
``outside_*`` functions (the shapes engine code uses: mission_change /
ai_teardown filters, warp_button's engine-step insert). Mark's ruling
(2026-11-15, spec R1): the tables are C++'s (Task 5). Each of these functions
works in BOTH modes: under the oracle (``event_bus_oracle.active()``) it reads
and mutates the oracle's own private Python tables exactly as engine code
mutated the old ones in place; live, it goes through the public calls
(GetBroadcastHandlers, RemoveBroadcastHandlersIf,
AddOldestPythonFuncHandlerForInstance ...), so the fuzz proves each call
against the in-place shape it replaced.

Every run leaves nothing behind: tables, ``_freed_*``, the sweep/prune
constants, the undefined-event-type records, stub telemetry, gc state, the
recursion limit, sys.stderr and the handler modules are restored.
"""
from __future__ import annotations

import contextlib
import copy
import gc
import io
import random
import re
import sys
import types
import weakref

from tests.helpers import event_bus_oracle as _oracle

_MISSING = object()

#: Implementations a trace can be taken under: name -> context manager factory.
#: Later tasks may add more (e.g. a forced-native mode); the comparison is
#: always against "oracle".
IMPLS = {
    "live": contextlib.nullcontext,
    "oracle": _oracle.installed,
}

#: The handler modules (late-bound: resolved at every dispatch, spec R4).
MOD1 = "_fz_bus_h"
MOD2 = "_fz_bus_h2"
_MODULES = (MOD1, MOD2)

#: Handler names a registration may use: resolvable, a missing attribute, a
#: module that can vanish, a module that never exists, and no dot at all.
NAMES = tuple("%s.f%d" % (MOD1, i) for i in range(5)) + (
    MOD1 + ".gone", MOD2 + ".f0", MOD2 + ".f1", "_fz_nomod.f0", "nodot")
#: Mostly resolvable, so most dispatches reach a handler.
_NAME_WEIGHTS = (6, 6, 6, 6, 6, 1, 3, 3, 1, 1)
_UNRESOLVABLE = ("nodot", "_fz_nomod.f0", MOD1 + ".gone")

#: Owner method names: real methods, a property raising AttributeError
#: (getattr's default applies), a property raising KeyError (propagates), and
#: a name the owner lacks.
METHODS = ("m0", "m1", "m2", "m3", "attr_prop", "key_prop", "missing")
_METHOD_WEIGHTS = (6, 6, 6, 6, 1, 0.5, 1)

_INT_TYPES = (1001, 1002, 1003)

OPS = (
    "post", "repost", "process", "dispatch_passes", "reg_func", "reg_method",
    "reg_inst_func", "reg_inst_method", "remove", "remove_inst",
    "remove_all_inst", "call_next_outside", "free_owner", "free_filter",
    "id_reuse", "new_owner", "rebind", "outside_drop", "outside_insert_first",
    "gc_collect", "set_destination", "toggle_gone",
)
_OP_WEIGHTS = (
    9, 1.5, 2, 1, 3, 5,
    3, 2, 1.5, 1,
    0.3, 0.5, 1.2, 1,
    1, 0.7, 0.7, 0.8, 0.4,
    0.5, 0.5, 0.4,
)

ACTIONS = (
    "none", "call_next", "call_next_twice", "call_next_other",
    "call_next_wrapper", "set_destination", "register", "remove",
    "nested_post", "repost_current", "nested_passes", "process_other",
    "raise", "raise_base", "free_owner", "free_filter", "rebind",
    "append_live_name", "outside_drop", "outside_insert_first",
)
_ACTION_WEIGHTS = (
    8, 5, 1, 1,
    0.5, 2, 2, 2,
    1.5, 0.7, 0.5, 1,
    1, 0.2, 1, 1, 0.5,
    0.5, 0.5, 0.4,
)
_NESTING = {"nested_post", "repost_current", "nested_passes", "process_other"}
_MAX_DEPTH = 3
_ACTION_BUDGET = 250
_DEFAULT_OPS = 60
_HUNT_CAP = 200_000

#: The world a run is building; module global so owners and handler
#: functions never hold a reference to it (that would keep owners alive).
_W = None


# -- objects the fuzzer uses --------------------------------------------------

def _events():
    from engine.appc import events
    return events


def _mgr():
    import App
    return App.g_kEventManager


class _Abort(BaseException):
    """Not an Exception: propagates through the broadcasts' log-and-continue."""


class Owner:
    """A wrapper's Python instance. Method labels are ``Owner.<name>``, as
    the bus's failure line names them (``type(py).__name__``)."""

    def m0(self, ev):
        return _W.handler("Owner.m0", self, ev)

    def m1(self, ev):
        return _W.handler("Owner.m1", self, ev)

    def m2(self, ev):
        return _W.handler("Owner.m2", self, ev)

    def m3(self, ev):
        return _W.handler("Owner.m3", self, ev)

    @property
    def attr_prop(self):
        raise AttributeError("attr_prop")

    @property
    def key_prop(self):
        raise KeyError("key_prop")


class NoWeakOwner:
    """An owner with a __dict__ but no weakref slot: SetPyWrapper's idiom
    test passes, weakref.ref raises, so it is held strongly."""
    __slots__ = ("__dict__",)

    def m0(self, ev):
        return _W.handler("NoWeakOwner.m0", self, ev)

    def m1(self, ev):
        return _W.handler("NoWeakOwner.m1", self, ev)

    def m2(self, ev):
        return _W.handler("NoWeakOwner.m2", self, ev)

    def m3(self, ev):
        return _W.handler("NoWeakOwner.m3", self, ev)


class _Target:
    """A weakly referenceable filter target / destination."""


class _SlotTarget:
    """Not weakly referenceable: stored as a STRONG filter."""
    __slots__ = ("label",)


class _NotAHandler:
    """Duck-typed like _TopWindow (engine/appc/top_window.py): has a
    ProcessEvent but is not a TGEventHandlerObject, so AddEvent's
    destination step skips it."""

    def ProcessEvent(self, ev):
        return _W.handler("NotAHandler.ProcessEvent", self, ev)


class _DuckEvent:
    """An event no App class is on the MRO of (fix round 1, Ruling T20-33):
    the bus asks its own GetEventType / GetDestination by attribute, each
    read logged as ("duck", "gt"|"gd", event). Its `_event_type` /
    `_destination` (what the harness records, and what TGEvent's C getters
    would read) deliberately differ from what its getters answer, so a duck
    read as an App event goes elsewhere."""

    def __init__(self, et, dest, own_et, own_dest):
        self._event_type, self._destination = own_et, own_dest
        self._et, self._dest = et, dest
        self._obj_id = None

    def GetEventType(self):
        if _W is not None and not _W.quiet:
            _W.trace.append(("duck", "gt", _W.tok(self)))
        return self._et

    def GetDestination(self):
        if _W is not None and not _W.quiet:
            _W.trace.append(("duck", "gd", _W.tok(self)))
        return self._dest


class _DuckWrapper:
    """A method-handler 'wrapper' that is not a TGPythonInstanceWrapper (a
    test double's shape): GetPyWrapper only, never treated as dead."""

    def __init__(self, owner):
        self._owner = owner

    def GetPyWrapper(self):
        return self._owner


class _EqSpy(str):
    """A handler name that logs every == the bus makes against it."""

    def __eq__(self, other):
        if _W is not None and not _W.quiet:
            _W.trace.append(("eq", str.__str__(self), _W.tok(other)))
        return str.__eq__(self, other)

    def __ne__(self, other):
        return not self.__eq__(other)

    __hash__ = str.__hash__


class _EqBoom(str):
    """A name whose == (the bus asks it: a subclass's reflected __eq__ wins)
    raises (mode "raise") or, once, removes another registration while the
    scan is under way (mode "mutate": a remove walks the LIVE list). Task 4
    review probe."""
    mode = None

    def __eq__(self, other):
        mode = _EqBoom.mode
        if mode == "raise":
            raise ValueError("eq")
        if mode == "mutate":
            _EqBoom.mode = None
            _mgr().RemoveBroadcastHandler(1001, _W.W[0], "m0")
        return str.__eq__(self, other)

    __hash__ = str.__hash__


class _HashBoom(str):
    """A method name whose __hash__ raises on its `fail_at`-th call (counted
    from `n`), so a registration fails part way: before the index lookup,
    after the append and before the index write, and so on. Task 4 review
    probe."""
    n = 0
    fail_at = 0

    def __hash__(self):
        _HashBoom.n += 1
        if _HashBoom.n == _HashBoom.fail_at:
            raise KeyError("hash")
        return str.__hash__(self)

    __eq__ = str.__eq__


class _Flip:
    """Truthy on its first truth test, falsy on every later one."""

    def __init__(self):
        self.n = 0

    def __bool__(self):
        self.n += 1
        return self.n == 1


def _handle(x, tok):
    """How the harness remembers a registration argument without keeping
    it alive (a strong record would make every freed filter immortal),
    with its token (to find what was registered on a freed object)."""
    if x is None or type(x) in (int, str):
        return ("v", x, tok)
    try:
        return ("w", weakref.ref(x), tok)
    except TypeError:
        return ("v", x, tok)


def _resolve(h):
    return h[1]() if h[0] == "w" else h[1]


def _make_handler(label):
    def handler(pObject, pEvent):
        return _W.handler(label, pObject, pEvent)
    handler.__name__ = label.rsplit(".", 1)[-1].replace("#", "_")
    return handler


_classes = {}


def _spy_event_class():
    """TGEvent with Python getters (so each read is logged); built lazily
    because events is imported lazily. The bus never calls them (T20 slice
    20-L): a spy row from inside a bus call is the retired honour back."""
    cls = _classes.get("spy")
    if cls is None:
        TGEvent = _events().TGEvent

        class _SpyEvent(TGEvent):
            def GetDestination(self):
                if _W is not None and not _W.quiet:
                    _W.trace.append(("spy", "gd", _W.tok(self)))
                return self._destination

            def GetEventType(self):
                if _W is not None and not _W.quiet:
                    _W.trace.append(("spy", "gt", _W.tok(self)))
                return self._event_type

        cls = _classes["spy"] = _SpyEvent
    return cls


def _override_handler_class():
    """A TGEventHandlerObject subclass overriding ProcessEvent (the nine
    engine overrides' shape): the bus must call it, never inline the base."""
    cls = _classes.get("override")
    if cls is None:
        events = _events()

        class _OverrideHandler(events.TGEventHandlerObject):
            def ProcessEvent(self, event):
                if not _W.quiet:
                    _W.trace.append(("override", _W.tok(self), _W.tok(event)))
                return events.TGEventHandlerObject.ProcessEvent(self, event)

        cls = _classes["override"] = _OverrideHandler
    return cls


def _wrapper_subclasses():
    """TGPythonInstanceWrapper subclasses overriding GetPyWrapper (answers
    a different owner) and _owner_gone (answers a flag). The bus runs the
    stock methods inline for every TGPythonInstanceWrapper and never calls
    an override (T20 slice 20-L, Ruling T20-25 L-3 (a); it called them
    before, spec §2.3): a GetPyWrapper / _owner_gone row from inside a bus
    call is the retired honour back."""
    cls = _classes.get("wrappers")
    if cls is None:
        events = _events()

        class _GetterWrapper(events.TGPythonInstanceWrapper):
            def GetPyWrapper(self):
                if _W is not None and not _W.quiet:
                    _W.trace.append(("GetPyWrapper", _W.tok(self)))
                return vars(self)["_alt"]

        class _GoneWrapper(events.TGPythonInstanceWrapper):
            def _owner_gone(self):
                if _W is not None and not _W.quiet:
                    _W.trace.append(("_owner_gone", _W.tok(self)))
                return vars(self)["_gone"]

        cls = _classes["wrappers"] = (_GetterWrapper, _GoneWrapper)
    return cls


def _flip_wrapper_class():
    """A duck wrapper whose class's _owner_gone answers a _Flip: the bus's
    dead test of a found dedupe entry must use the SECOND truth test of that
    answer, as the bytecode's `not _handler_dead(found)` did (Task 3 review
    Minor 6). A duck (no TGPythonInstanceWrapper) since T20 slice 20-L: a
    wrapper's _owner_gone is the stock method inline, an override never
    called; a duck's class is still asked."""
    cls = _classes.get("flip")
    if cls is None:

        class _FlipWrapper(_DuckWrapper):
            def _owner_gone(self):
                return _Flip()

        cls = _classes["flip"] = _FlipWrapper
    return cls


# -- the only code that touches the handler tables ---------------------------

def _filter_view(stored, tok):
    if stored is None:
        return None
    if type(stored) is weakref.ref:
        target = stored()
        return ("w", "dead" if target is None else tok(target))
    return ("s", tok(stored))


def _dedupe_view(d, tok, tok_id):
    """A method list's dedupe index, `[length, {key: entry}, length at last
    prune]` (or None), as plain values in the index's own order."""
    if d is None:
        return None
    keys = []
    for key, entry in d[1].items():
        kv = (tok_id(key[0]), tok(key[1]),
              None if key[2] is None else tok_id(key[2]))
        keys.append((kv, (tok(entry[0]), tok(entry[1]),
                          _filter_view(entry[2], tok))))
    return (d[0], keys, d[2])


def _raw_tables(objects):
    """(func table, method table, {type: dedupe index}, [(obj, instance
    table, dispatch depth, wrapper method table or None)]): the oracle's
    private tables as they are, or copies through the live public calls."""
    events = _events()
    mgr = _mgr()
    wrapper_cls = events.TGPythonInstanceWrapper
    if _oracle.active():
        func, method = mgr._broadcast_handlers, mgr._method_handlers
        index = {t: getattr(lst, "_dedupe", None) for t, lst in method.items()}
        inst = [(o, o._handlers, len(o._dispatch_stack),
                 o._method_handlers if isinstance(o, wrapper_cls) else None)
                for o in objects]
        return func, method, index, inst
    method = mgr.GetBroadcastMethodHandlers()
    index = {t: mgr.GetBroadcastMethodIndex(t) for t in method}
    inst = [(o, o.GetAllInstanceHandlers(), o.GetDispatchDepth(),
             o.GetAllInstanceMethodHandlers() if isinstance(o, wrapper_cls)
             else None)
            for o in objects]
    return mgr.GetBroadcastHandlers(), method, index, inst


def tables_view(tok, tok_id, objects):
    """Every handler table as plain values: the manager's func and method
    broadcast tables (with the dedupe index) and, per object of `objects`,
    its instance handlers, wrapper method handlers, broadcast types and
    dispatch depth. THE one reader of the tables (see the module doc)."""
    func_t, method_t, index, inst_t = _raw_tables(objects)
    func = [(tok(t), [(tok(d), tok(n), _filter_view(f, tok)) for d, n, f in lst])
            for t, lst in func_t.items()]
    method = []
    for t, lst in method_t.items():
        method.append((tok(t), {
            "entries": [(tok(w), tok(m), _filter_view(f, tok)) for w, m, f in lst],
            "dedupe": _dedupe_view(index[t], tok, tok_id),
        }))
    inst = []
    for o, handlers, depth, methods in inst_t:
        row = {
            "handlers": [(tok(t), [tok(n) for n in names])
                         for t, names in handlers.items()],
            "frames": depth,
        }
        if methods is not None:
            row["methods"] = [(tok(t), [tok(n) for n in names])
                              for t, names in methods.items()]
            row["btypes"] = sorted(str(tok(t))
                                   for t in vars(o)["_broadcast_types"])
        inst.append((tok(o), row))
    return {"func": func, "method": method, "inst": inst}


def table_objects():
    """The live manager's table object (its opaque C++ handle, or None), for
    an identity check that a run put back what it found."""
    return (vars(_mgr()).get("_event_tables"),)


def reset_tables():
    """Empty the manager's handler tables: the oracle's private ones made
    fresh; live, the manager's C++ handle dropped (the class default None:
    no tables), so a saved handle can be put back whole."""
    mgr = _mgr()
    if _oracle.active():
        mgr._broadcast_handlers = {}
        mgr._method_handlers = {}
    else:
        vars(mgr).pop("_event_tables", None)


def _save_tables():
    return table_objects()


def _restore_tables(saved):
    mgr = _mgr()
    (handle,) = saved
    if handle is None:
        vars(mgr).pop("_event_tables", None)
    else:
        vars(mgr)["_event_tables"] = handle


def outside_drop(obj):
    """mission_change._drop_event_handlers / ai_teardown's shape: drop every
    broadcast entry naming `obj`, filtering each list in place (live:
    RemoveBroadcastHandlersIf, which does exactly that)."""
    mgr = _mgr()
    if not _oracle.active():
        mgr.RemoveBroadcastHandlersIf(funcs=lambda d, _n: d is obj,
                                      methods=lambda w, _m: w is obj)
        return
    for handlers in mgr._broadcast_handlers.values():
        handlers[:] = [h for h in handlers if h[0] is not obj]
    for handlers in list(mgr._method_handlers.values()):
        handlers[:] = [h for h in handlers if h[0] is not obj]


def outside_insert_first(obj, et, name):
    """warp_button.ensure_engine_step's shape: make `name` the OLDEST
    instance handler of `et` on `obj` (live:
    AddOldestPythonFuncHandlerForInstance)."""
    if not _oracle.active():
        obj.AddOldestPythonFuncHandlerForInstance(et, name)
        return
    chain = obj._handlers.setdefault(et, [])
    if name in chain:
        chain.remove(name)
    chain.insert(0, name)


# -- isolation ----------------------------------------------------------------

#: The recursion limit each open _isolated() found (cases restore to it).
_limit_before = []

_DATA = ("_freed_types", "_freed_carry", "_SWEEP_SMALL", "_PRUNE_FLOOR",
         "_undefined_atexit_registered")


def shadowed_manager_methods():
    """Names of the manager's bus methods that its INSTANCE dict shadows.

    An instance attribute wins over the class's method, so it would hide
    whatever ``oracle.installed()`` puts on the class: the "oracle" run
    would then run the live bus and the differential would compare it with
    itself. ``monkeypatch.setattr(App.g_kEventManager, "AddEvent", f)``
    leaves exactly that behind (its undo sets the saved BOUND method back
    on the instance); tests/conftest.py's per-test reset drops it."""
    mgr = _mgr()
    return sorted(n for n in vars(mgr)
                  if any(n == a for o, a, _k in _oracle.INSTALL_PLAN
                         if o == "TGEventManager"))


@contextlib.contextmanager
def _isolated():
    events = _events()
    from engine.core import stub_telemetry
    shadowed = shadowed_manager_methods()
    assert not shadowed, (
        "the event manager instance shadows its class's %s (a test's "
        "instance-level patch left behind): the oracle cannot be installed"
        % shadowed)
    gc_was = gc.isenabled()
    limit = sys.getrecursionlimit()
    _limit_before.append(limit)
    err = sys.stderr
    data = {n: getattr(events, n, _MISSING) for n in _DATA}
    warned = set(events._warned_event_types)
    undefined = copy.deepcopy(events._undefined_event_types)
    counters = (stub_telemetry._attr_hits, stub_telemetry._bool_sites,
                stub_telemetry._coercion_sites)
    saved_counters = [dict(c) for c in counters]
    telemetry_on = stub_telemetry.ENABLED
    mods = {n: sys.modules.get(n, _MISSING) for n in _MODULES}
    tables = _save_tables()
    gc.collect()
    gc.disable()
    # Everything older than the run is frozen, so the run's gc.collect calls
    # scan only the run's own objects (a full heap walk per call was most of
    # a run's cost). Not when someone else froze objects already: unfreeze
    # would release theirs too.
    freeze = gc.get_freeze_count() == 0
    if freeze:
        gc.freeze()
    buf = io.StringIO()
    try:
        events._freed_types = {}
        events._freed_carry = {}
        events._SWEEP_SMALL = 64
        events._PRUNE_FLOOR = 32
        events._undefined_atexit_registered = True   # no atexit hook from a test
        # The run's own validation records (compared: validation_view).
        events._warned_event_types.clear()
        events._undefined_event_types.clear()
        for c in counters:
            c.clear()
        stub_telemetry.ENABLED = True
        reset_tables()
        sys.stderr = buf
        yield buf
    finally:
        sys.stderr = err
        reset_tables()
        _restore_tables(tables)
        for n, v in data.items():
            if v is _MISSING:
                if n in vars(events):
                    delattr(events, n)
            else:
                setattr(events, n, v)
        events._warned_event_types.clear()
        events._warned_event_types.update(warned)
        events._undefined_event_types.clear()
        events._undefined_event_types.update(undefined)
        stub_telemetry.ENABLED = telemetry_on
        for c, saved in zip(counters, saved_counters):
            c.clear()
            c.update(saved)
        for n, v in mods.items():
            if v is _MISSING:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = v
        if freeze:
            gc.unfreeze()
        sys.setrecursionlimit(limit)
        _limit_before.pop()
        if gc_was:
            gc.enable()


def _impl_context(impl):
    if callable(impl):
        return impl()
    return IMPLS[impl]()


_ADDR = re.compile(r"0x[0-9a-fA-F]+")


def _exc(e):
    """(type name, message) of an exception, for the trace. RecursionError's
    message names where the limit tripped (a Python call or a C
    Py_EnterRecursiveCall), which a C bus legitimately changes: type only."""
    if isinstance(e, RecursionError):
        return (type(e).__name__, None)
    return (type(e).__name__, _ADDR.sub("0x?", str(e)))


def validation_view():
    """_validate_event_type's side effects for the run: the names recorded,
    the handler descriptions per name, and the stub-telemetry hits."""
    events = _events()
    from engine.core import stub_telemetry
    return (sorted(events._warned_event_types),
            sorted((k, list(v)) for k, v in events._undefined_event_types.items()),
            sorted((k, v) for k, v in stub_telemetry._attr_hits.items()
                   if k[0] == "EventType"))


def normalise_stderr(text):
    """Bus failure output with the bus's own traceback frames (events.py,
    the oracle, an oracle mutant) and memory addresses taken out."""
    bus_files = {_events().__file__, _oracle.__file__}
    out = []
    skip = False
    for line in text.splitlines():
        if line.startswith('  File "'):
            path = line[len('  File "'):].split('"', 1)[0]
            skip = path in bus_files or path.startswith("<event-bus-oracle")
            if not skip:
                out.append(_ADDR.sub("0x?", line))
            continue
        if skip and line.startswith("    "):
            continue
        skip = False
        out.append(_ADDR.sub("0x?", line))
    return "\n".join(out)


# -- the world ------------------------------------------------------------

class World:
    """One run's objects, trace and RNG."""

    def __init__(self, seed, err, fuzzing):
        events = _events()
        from engine.core.ids import _Stub
        self.rng = random.Random(seed)
        self.err = err
        self._err_pos = 0
        self.trace = []
        self.fuzzing = fuzzing
        self.quiet = False
        self.depth = 0
        self.budget = _ACTION_BUDGET
        self.scripts = {}
        self._id_tok = {}
        self._slot_tok = {}
        self._versions = {}
        self.registered = []        # harness-owned record of registrations
        self._owners_extra = []
        self.events_held = []

        self.mod1 = types.ModuleType(MOD1)
        self.mod2 = types.ModuleType(MOD2)
        for i in range(5):
            setattr(self.mod1, "f%d" % i, _make_handler("%s.f%d" % (MOD1, i)))
        for i in range(2):
            setattr(self.mod2, "f%d" % i, _make_handler("%s.f%d" % (MOD2, i)))
        sys.modules[MOD1] = self.mod1
        sys.modules[MOD2] = self.mod2

        self.stub_type = self.stamp(_Stub("ET_FZ_STUB", "fuzz"), "ETSTUB")
        self.types = _INT_TYPES + (self.stub_type,)

        H = events.TGEventHandlerObject
        self.O = [self.stamp(H(), "O%d" % i, keyed=True) for i in range(4)]
        self.O.append(self.stamp(_override_handler_class()(), "O4", keyed=True))
        self.W = [self.stamp(events.TGPythonInstanceWrapper(), "W%d" % i,
                             keyed=True) for i in range(5)]
        # P0, P1 (with a self-cycle: freed only by gc.collect), P2: the SDK
        # idiom (owner keeps its wrapper), held weakly. P3: held strongly.
        self.P = [self.stamp(Owner(), "P%d" % i, keyed=True) for i in range(4)]
        self.P[1].me = self.P[1]
        for i in range(3):
            self.P[i].pEventHandler = self.W[i]
            self.W[i].SetPyWrapper(self.P[i])
        self.W[3].SetPyWrapper(self.P[3])
        self.W[4].SetPyWrapper(None)
        # W5 overrides GetPyWrapper to answer PA and W6 overrides _owner_gone
        # to answer its flag (toggle_gone): the bus calls neither (T20 slice
        # 20-L), so to it W5 and W6 are owner-less stock wrappers; W7's
        # owner PN keeps it but cannot be weakly referenced.
        getter_cls, gone_cls = _wrapper_subclasses()
        w5 = self.stamp(getter_cls(), "W5", keyed=True)
        w5._alt = self.stamp(Owner(), "PA")
        w6 = self.stamp(gone_cls(), "W6", keyed=True)
        w6._gone = False
        w7 = self.stamp(events.TGPythonInstanceWrapper(), "W7", keyed=True)
        pn = self.stamp(NoWeakOwner(), "PN")
        self._slot_tok[id(pn)] = "PN"
        self._id_tok[id(pn)] = "PN"
        pn.pEventHandler = w7
        w7.SetPyWrapper(pn)
        self.W += [w5, w6, w7]
        self._owners_pool = list(self.P) + [pn]
        duck_owner = self.stamp(Owner(), "P4")
        self.D = self.stamp(_DuckWrapper(duck_owner), "D0", keyed=True)
        self.X = [self.stamp(_Target(), "X%d" % i, keyed=True) for i in range(4)]
        self.S = _SlotTarget()
        self._slot_tok[id(self.S)] = "S0"
        self._id_tok[id(self.S)] = "S0"
        self.NH = self.stamp(_NotAHandler(), "NH")
        self.SO = self.stamp(_Stub("fz_obj", "fuzz"), "SO", keyed=True)
        self._next = {"X": 4, "P": 5, "E": 0}
        global _W
        _W = self

    # -- naming

    def stamp(self, obj, name, keyed=False):
        vars(obj)["_fz"] = name
        if keyed:
            self._id_tok[id(obj)] = name
        return obj

    def tok(self, x):
        if x is None or type(x) in (int, str, bool, float):
            return x
        if isinstance(x, str):
            return ("str", str.__str__(x))
        try:
            d = object.__getattribute__(x, "__dict__")
        except (AttributeError, TypeError):
            d = None
        if d is not None:
            t = d.get("_fz")
            if t is not None:
                return t
        t = self._slot_tok.get(id(x))
        if t is not None:
            return t
        return "?" + type(x).__name__

    def tok_id(self, i):
        return self._id_tok.get(i, "?")

    def fresh(self, kind):
        n = self._next[kind]
        self._next[kind] = n + 1
        return "%s%d" % (kind, n)

    # -- candidates

    def handler_objects(self):
        return self.O + self.W

    def alive_owners(self):
        return [p for p in self._owners_pool if p is not None]

    def targets(self):
        """Objects a registration may filter on (see the module doc)."""
        return ([x for x in self.X if x is not None] + [self.S, self.SO]
                + self.O + self.W + self.alive_owners())

    def destinations(self):
        return self.targets() + [None, self.NH]

    def pick(self, seq):
        return seq[self.rng.randrange(len(seq))]

    def pick_target(self):
        """A filter: half the time a freeable target (X), so filters die."""
        xs = [x for x in self.X if x is not None]
        if xs and self.rng.random() < 0.5:
            return self.pick(xs)
        return self.pick(self.targets())

    def pick_name(self):
        return self.rng.choices(NAMES, _NAME_WEIGHTS)[0]

    def pick_method(self):
        return self.rng.choices(METHODS, _METHOD_WEIGHTS)[0]

    def unhold(self, obj):
        """Drop held events naming `obj` as destination (a holder letting
        go), so freeing `obj` frees it."""
        self.events_held = [e for e in self.events_held
                            if vars(e)["_destination"] is not obj]

    # -- events

    def event(self, et, dest, spy=False):
        cls = _spy_event_class() if spy else _events().TGEvent
        ev = cls()
        ev.SetEventType(et)
        ev.SetDestination(dest)
        self.stamp(ev, self.fresh("E"))
        self.events_held.append(ev)
        if len(self.events_held) > 6:
            self.events_held.pop(0)
        return ev

    def new_random_event(self):
        """Mostly an event some registration will see: its type, and its
        filter (broadcasts) or object (instance handlers) as destination."""
        rng = self.rng
        spy = rng.random() < 0.3
        if self.registered and rng.random() < 0.8:
            kind, handles = self.pick(self.registered)
            args = [_resolve(h) for h in handles]
            if kind in ("func", "method"):
                anchor = args[3] if len(args) > 3 else None
            else:
                anchor = args[1]
            dest = anchor if (anchor is not None and rng.random() < 0.8) \
                else self.pick(self.destinations())
            et = args[0] if args[0] is not None else self.pick(self.types)
            return self.event(et, dest, spy)
        return self.event(self.pick(self.types), self.pick(self.destinations()),
                          spy=spy)

    # -- the record

    def handler(self, label, recv, ev):
        d = vars(ev)
        if not self.quiet:
            self.trace.append(("call", label, self.tok(recv), self.tok(ev),
                               self.tok(d["_event_type"]),
                               self.tok(d["_destination"])))
        try:
            script = self.scripts.get(label)
            if script is not None:
                script(self, recv, ev)
            elif self.fuzzing:
                self._act(label, recv, ev)
        except BaseException as e:
            if not self.quiet:
                self.trace.append(("raise", label) + _exc(e))
            raise

    def state(self, ev):
        from engine.core.ids import get_object_by_id
        events = _events()
        self.trace.append((
            "state",
            tables_view(self.tok, self.tok_id, self.handler_objects()),
            # Absent until a dispatch_passes or a chain sets it.
            self.tok(vars(ev).get("_chain_passed", "<unset>")),
            sorted((str(self.tok(k)), v) for k, v in events._freed_types.items()),
            sorted((str(self.tok(k)), v) for k, v in events._freed_carry.items()),
            # Released from the id registry (AddEvent's finally, dispatch_passes).
            get_object_by_id(vars(ev)["_obj_id"]) is None,
            validation_view(),
        ))
        self.flush_stderr()

    def final(self):
        """The run's last row: tables and validation records after the last
        op (registrations after the last dispatch are compared here)."""
        self.trace.append(("final",
                           tables_view(self.tok, self.tok_id,
                                       self.handler_objects()),
                           validation_view()))

    def flush_stderr(self):
        text = self.err.getvalue()[self._err_pos:]
        if text:
            self._err_pos += len(text)
            self.trace.append(("stderr", normalise_stderr(text)))

    def bus(self, label, fn, ev, propagate=False):
        """Call `fn` (an AddEvent / ProcessEvent / dispatch_passes), record
        its result and the state after it."""
        self.depth += 1
        try:
            value = fn()
        except BaseException as e:
            self.depth -= 1
            self.trace.append(("result", label, "raise") + _exc(e))
            self.state(ev)
            if propagate:
                raise
            return None
        self.depth -= 1
        self.trace.append(("result", label, "ok", value))
        self.state(ev)
        return value

    def post(self, ev, label="AddEvent", propagate=False):
        mgr = _mgr()
        return self.bus(label, lambda: mgr.AddEvent(ev), ev, propagate)

    def process(self, obj, ev, label="ProcessEvent", propagate=False):
        return self.bus(label, lambda: obj.ProcessEvent(ev), ev, propagate)

    def passes(self, ev, label="dispatch_passes", propagate=False):
        events = _events()
        return self.bus(label, lambda: events.dispatch_passes(ev), ev,
                        propagate)

    def released(self, ev):
        from engine.core.ids import get_object_by_id
        self.trace.append(("released",
                           get_object_by_id(vars(ev)["_obj_id"]) is None))

    def attempt(self, label, fn):
        """Call `fn` (a registration or removal made by a named case),
        record its result and the tables after it."""
        try:
            value = fn()
        except Exception as e:
            self.trace.append(("result", label, "raise") + _exc(e))
        else:
            self.trace.append(("result", label, "ok", value))
        self.trace.append(("tables", label,
                           tables_view(self.tok, self.tok_id,
                                       self.handler_objects())))

    def outside_drop_any(self):
        named = [_resolve(h[1]) for k, h in self.registered
                 if k in ("func", "method")]
        named = [o for o in named if o is not None]
        obj = (self.pick(named) if named and self.rng.random() < 0.7
               else self.pick(self.W + self.O + [self.D]))
        self.trace.append(("outside_drop", self.tok(obj)))
        outside_drop(obj)

    def outside_insert_any(self):
        obj = self.pick(self.O)
        t = self.pick(self.types)
        name = self.pick_name()
        self.trace.append(("outside_insert_first", self.tok(obj), self.tok(t),
                           name))
        outside_insert_first(obj, t, name)

    # -- shared op bodies (top-level ops and handler actions)

    def register(self, kind=None):
        rng = self.rng
        kind = kind or self.pick(("func", "method", "inst_func", "inst_method"))
        t = self.pick(self.types)
        if kind == "func":
            dest = self.pick(self.destinations())
            name = self.pick_name()
            args = (t, dest, name)
            if rng.random() < 0.5:
                args += (self.pick_target(),)
            self.trace.append(("reg", "func") + tuple(self.tok(a) for a in args))
            _mgr().AddBroadcastPythonFuncHandler(*args)
        elif kind == "method":
            wrapper = self.pick(self.W + [self.D])
            method = self.pick_method()
            target = self.pick_target() if rng.random() < 0.5 else None
            args = (t, wrapper, method, target)
            self.trace.append(("reg", "method") + tuple(self.tok(a) for a in args))
            _mgr().AddBroadcastPythonMethodHandler(*args)
        elif kind == "inst_func":
            obj = self.pick(self.handler_objects())
            name = self.pick_name()
            args = (t, obj, name)
            self.trace.append(("reg", "inst_func") + tuple(self.tok(a) for a in args))
            obj.AddPythonFuncHandlerForInstance(t, name)
        else:
            wrapper = self.pick(self.W)
            method = self.pick_method()
            args = (t, wrapper, method)
            self.trace.append(("reg", "inst_method") + tuple(self.tok(a) for a in args))
            wrapper.AddPythonMethodHandlerForInstance(t, method)
        self.registered.append(
            (kind, tuple(_handle(a, self.tok(a)) for a in args)))

    def remove(self):
        rng = self.rng
        broadcast = [r for r in self.registered if r[0] in ("func", "method")]
        if broadcast and rng.random() < 0.75:
            kind, args = self.pick(broadcast)
            args = [_resolve(a) for a in args]
            if kind == "method" and rng.random() < 0.3:
                args = args[:3] if rng.random() < 0.5 else args[:3] + [self.pick(self.targets())]
            if kind == "func" and len(args) == 4:
                args = args[:3]
        else:
            args = [self.pick(self.types), self.pick(self.W + self.O + [self.D, None]),
                    self.pick(NAMES + METHODS)]
        if rng.random() < 0.3:
            args[2] = _EqSpy(args[2])
        # The draw that once chose the RemoveBroadcastHandlerForInstance
        # alias (deleted: T20 slice 20-L, decision L-5) is kept, so every
        # seed's stream is unchanged.
        rng.random()
        method = "RemoveBroadcastHandler"
        self.trace.append(("remove", method) + tuple(self.tok(a) for a in args))
        getattr(_mgr(), method)(*args)

    def remove_inst(self):
        inst = [r for r in self.registered if r[0] == "inst_func"]
        if inst and self.rng.random() < 0.8:
            _k, handles = self.pick(inst)
            t, obj, name = [_resolve(a) for a in handles]
        else:
            t, obj, name = (self.pick(self.types), self.pick(self.handler_objects()),
                            self.pick_name())
        if self.rng.random() < 0.3:
            name = _EqSpy(name)
        self.trace.append(("remove_inst", self.tok(t), self.tok(obj), self.tok(name)))
        obj.RemoveHandlerForInstance(t, name)

    def free_owner(self):
        alive = [i for i, p in enumerate(self._owners_pool) if p is not None]
        if not alive:
            self.trace.append(("free_owner", None))
            return
        wrappers = {h[1][2] for k, h in self.registered if k == "method"}
        busy = [i for i in alive
                if self.tok(vars(self._owners_pool[i]).get("pEventHandler"))
                in wrappers]
        i = self.pick(busy if busy and self.rng.random() < 0.8 else alive)
        self.trace.append(("free_owner", self.tok(self._owners_pool[i])))
        self.unhold(self._owners_pool[i])
        self._owners_pool[i] = None
        if self.rng.random() < 0.5:
            gc.collect()

    def free_filter(self):
        alive = [i for i, x in enumerate(self.X) if x is not None]
        if not alive:
            self.trace.append(("free_filter", None))
            return
        i = self.pick(alive)
        self.trace.append(("free_filter", self.tok(self.X[i])))
        self.unhold(self.X[i])
        self.X[i] = None
        if self.rng.random() < 0.5:
            gc.collect()

    def id_reuse(self):
        """Free a filter target and allocate until a new target sits at the
        freed address: a later registration on it hits the dedupe index's
        stale entry (deliberately, and only here).

        Platform: CPython hands a freed block back to the next allocation of
        its size class, so nothing of that class may be allocated between
        the free and the hunt (a ``range`` iterator is one: 48 bytes, like a
        ``_Target``). Everything the hunt needs is allocated first."""
        alive = [i for i, x in enumerate(self.X) if x is not None]
        if not alive:
            self.trace.append(("id_reuse", None))
            return
        on = {h[3][2] for k, h in self.registered
              if k == "method" and h[3][1] is not None}
        keyed = [i for i in alive if self.tok(self.X[i]) in on]
        i = self.pick(keyed if keyed and self.rng.random() < 0.8 else alive)
        self.unhold(self.X[i])
        old_tok = self.tok(self.X[i])
        old = id(self.X[i])
        ref = weakref.ref(self.X[i])
        hold = [None] * _HUNT_CAP
        n = 0
        found = None
        self.X[i] = None
        if ref() is not None:          # something else still holds it
            self.trace.append(("id_reuse", old_tok, "alive"))
            return
        while n < _HUNT_CAP:
            y = _Target()
            if id(y) == old:
                found = y
                break
            hold[n] = y
            n += 1
        y = None
        del hold
        if found is None:
            raise RuntimeError("id_reuse: the freed address never came back")
        name = self.fresh("X")
        self.stamp(found, name, keyed=True)
        self.X.append(found)
        self.trace.append(("id_reuse", old_tok, name))
        # Register again what was filtered on the freed object, now on the
        # object at its address: the dedupe index's stale-entry path.
        mgr = _mgr()
        for kind, h in list(self.registered):
            if kind == "method" and h[3][2] == old_tok:
                t, wrapper, method = (_resolve(x) for x in h[:3])
                args = (t, wrapper, method, found)
                self.trace.append(("reg", "method")
                                  + tuple(self.tok(a) for a in args))
                mgr.AddBroadcastPythonMethodHandler(*args)
                self.registered.append(
                    (kind, tuple(_handle(a, self.tok(a)) for a in args)))

    def new_owner(self):
        i = self.rng.randrange(3)
        p = self.stamp(Owner(), self.fresh("P"))
        idiom = self.rng.random() < 0.7
        if idiom:
            p.pEventHandler = self.W[i]
        self.trace.append(("new_owner", self.tok(self.W[i]), self.tok(p), idiom))
        self.W[i].SetPyWrapper(p)
        if self.rng.random() < 0.5:
            self._owners_extra.append(p)      # else only its wrapper knows it

    def rebind(self):
        rng = self.rng
        r = rng.random()
        if r < 0.15:
            if MOD2 in sys.modules:
                del sys.modules[MOD2]
                self.trace.append(("rebind", MOD2, "unloaded"))
            else:
                sys.modules[MOD2] = self.mod2
                self.trace.append(("rebind", MOD2, "loaded"))
            return
        fname = "f%d" % rng.randrange(5)
        if r < 0.35 and hasattr(self.mod1, fname):
            delattr(self.mod1, fname)
            self.trace.append(("rebind", fname, "deleted"))
            return
        v = self._versions.get(fname, 1) + 1
        self._versions[fname] = v
        label = "%s.%s#v%d" % (MOD1, fname, v)
        setattr(self.mod1, fname, _make_handler(label))
        self.trace.append(("rebind", fname, label))

    def call_next(self, obj, ev):
        events = _events()
        if isinstance(obj, events.TGEventHandlerObject):
            obj.CallNextHandler(ev)
        elif isinstance(obj, Owner) and "pEventHandler" in vars(obj):
            obj.pEventHandler.CallNextHandler(ev)

    # -- handler actions (fuzzing)

    def _act(self, label, recv, ev):
        if self.budget <= 0:
            return
        self.budget -= 1
        rng = self.rng
        act = rng.choices(ACTIONS, _ACTION_WEIGHTS)[0]
        if act in _NESTING and self.depth >= _MAX_DEPTH:
            act = "none"
        self.trace.append(("act", act, label))
        if act == "none":
            return
        if act == "call_next":
            self.call_next(recv, ev)
        elif act == "call_next_twice":
            self.call_next(recv, ev)
            self.call_next(recv, ev)
        elif act == "call_next_other":
            self.pick(self.handler_objects()).CallNextHandler(ev)
        elif act == "call_next_wrapper":
            self.pick(self.W).CallNextHandler(ev)
        elif act == "set_destination":
            d = self.pick(self.destinations())
            self.trace.append(("setdest", self.tok(ev), self.tok(d)))
            ev.SetDestination(d)
        elif act == "register":
            self.register()
        elif act == "remove":
            self.remove()
        elif act == "nested_post":
            self.post(self.new_random_event(), "AddEvent:nested",
                      propagate=rng.random() < 0.5)
        elif act == "repost_current":
            self.post(ev, "AddEvent:again", propagate=rng.random() < 0.5)
        elif act == "nested_passes":
            self.passes(self.new_random_event(), "dispatch_passes:nested",
                        propagate=rng.random() < 0.5)
        elif act == "process_other":
            self.process(self.pick(self.handler_objects()), ev,
                         "ProcessEvent:other", propagate=rng.random() < 0.5)
        elif act == "raise":
            raise ValueError(label)
        elif act == "raise_base":
            raise _Abort(label)
        elif act == "free_owner":
            self.free_owner()
        elif act == "free_filter":
            self.free_filter()
        elif act == "rebind":
            self.rebind()
        elif act == "outside_drop":
            self.outside_drop_any()
        elif act == "outside_insert_first":
            self.outside_insert_any()
        elif act == "append_live_name":
            w = self.pick(self.W)
            t = vars(ev)["_event_type"]
            m = self.pick_method()
            self.trace.append(("append", self.tok(w), self.tok(t), m))
            w.AddPythonMethodHandlerForInstance(t, m)

    # -- top-level ops

    def fuzz(self, n_ops):
        events = _events()
        events._SWEEP_SMALL = self.pick((64, 1, 0, 0))
        events._PRUNE_FLOOR = self.pick((32, 4, 1))
        self.trace.append(("params", events._SWEEP_SMALL, events._PRUNE_FLOOR))
        for _ in range(n_ops):
            op = self.rng.choices(OPS, _OP_WEIGHTS)[0]
            self.trace.append(("op", op))
            getattr(self, "_op_" + op)()
        self.flush_stderr()

    def _held_event(self):
        if self.events_held and self.rng.random() < 0.5:
            return self.pick(self.events_held)
        return self.new_random_event()

    def _op_post(self):
        self.post(self.new_random_event())

    def _op_repost(self):
        self.post(self._held_event(), "AddEvent:repost")

    def _op_process(self):
        self.process(self.pick(self.handler_objects()), self._held_event())

    def _op_dispatch_passes(self):
        self.passes(self._held_event())

    def _op_reg_func(self):
        self.register("func")

    def _op_reg_method(self):
        self.register("method")

    def _op_reg_inst_func(self):
        self.register("inst_func")

    def _op_reg_inst_method(self):
        self.register("inst_method")

    def _op_remove(self):
        self.remove()

    def _op_remove_inst(self):
        self.remove_inst()

    def _op_remove_all_inst(self):
        obj = self.pick(self.handler_objects())
        self.trace.append(("remove_all", self.tok(obj)))
        obj.RemoveAllInstanceHandlers()

    def _op_call_next_outside(self):
        obj = self.pick(self.handler_objects())
        ev = self._held_event() if self.rng.random() < 0.7 else None
        self.trace.append(("call_next", self.tok(obj), self.tok(ev)))
        obj.CallNextHandler(ev)

    def _op_free_owner(self):
        self.free_owner()

    def _op_free_filter(self):
        self.free_filter()

    def _op_id_reuse(self):
        self.id_reuse()

    def _op_new_owner(self):
        self.new_owner()

    def _op_rebind(self):
        self.rebind()

    def _op_outside_drop(self):
        self.outside_drop_any()

    def _op_outside_insert_first(self):
        self.outside_insert_any()

    def _op_toggle_gone(self):
        # INERT since T20 slice 20-L: the bus never calls W6's _owner_gone
        # override (a wrapper's stock body is inline), so the flag is read
        # by nothing; the truthy-flag path is the named cases' (the flip
        # duck) and the constant-time test's. Kept, op and trace, so every
        # seed's op stream (its RNG draws) is unchanged (T20 slice 20-Xa;
        # 20-L review Y M-4).
        w6 = self.W[6]
        w6._gone = not vars(w6)["_gone"]
        self.trace.append(("toggle_gone", vars(w6)["_gone"]))

    def _op_gc_collect(self):
        gc.collect()

    def _op_set_destination(self):
        if not self.events_held:
            return
        ev = self.pick(self.events_held)
        d = self.pick(self.destinations())
        self.trace.append(("setdest", self.tok(ev), self.tok(d)))
        ev.SetDestination(d)

    # -- teardown

    def close(self):
        global _W
        from engine.core.ids import unregister
        self.flush_stderr()
        self.final()
        objs = self.O + self.W + [self.SO]
        reset_tables()
        self.scripts.clear()
        self.registered.clear()
        self.events_held.clear()
        self.O = self.W = self.P = self.X = []
        self.D = None
        self._owners_pool = []
        self._owners_extra = []
        self.D = self.S = self.NH = self.SO = None
        for o in objs:
            oid = vars(o).get("_obj_id")
            if oid is not None:
                unregister(oid)
        del objs
        gc.collect()
        _W = None


def run(seed, impl, n_ops=_DEFAULT_OPS):
    """The trace of fuzz sequence `seed` under `impl`."""
    with _isolated() as err:
        with _impl_context(impl):
            w = World(seed, err, fuzzing=True)
            try:
                w.fuzz(n_ops)
            finally:
                w.close()
    return w.trace


# -- named cases ---------------------------------------------------------

CASES = {}


def _case(fn):
    CASES[fn.__name__[len("case_"):]] = fn
    return fn


def run_case(name, impl):
    """The trace of named case `name` under `impl`."""
    with _isolated() as err:
        with _impl_context(impl):
            w = World(0, err, fuzzing=False)
            try:
                CASES[name](w)
            finally:
                w.close()
    return w.trace


def _f(i, mod=MOD1):
    return "%s.f%d" % (mod, i)


def _once(fn):
    done = []

    def script(w, recv, ev):
        if not done:
            done.append(1)
            fn(w, recv, ev)
    return script


T = 1001


@_case
def case_rf1_set_destination_mid_dispatch(w):
    mgr = _mgr()
    X, Y = w.X[0], w.X[1]
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(1), X)
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(2), Y)
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", Y)
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m1", X)
    w.scripts[_f(0)] = lambda w, r, ev: ev.SetDestination(Y)
    w.post(w.event(T, X))
    w.post(w.event(T, X, spy=True), "AddEvent:spy")


@_case
def case_rf1_bridge_handlers_shape(w):
    """SDK BridgeHandlers.py:194-211: the destination's handler retargets
    the event and hands it to another object's ProcessEvent."""
    mgr = _mgr()
    O0, O1 = w.O[0], w.O[1]
    O0.AddPythonFuncHandlerForInstance(T, _f(0))
    O1.AddPythonFuncHandlerForInstance(T, _f(1))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(2), O0)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(3), O1)

    def retarget(w, recv, ev):
        ev.SetDestination(O1)
        O1.ProcessEvent(ev)
    w.scripts[_f(0)] = retarget
    w.post(w.event(T, O0))


@_case
def case_rf2_remove_mid_dispatch(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, w.O[1], _f(1))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m2")

    def remove_funcs(w, recv, ev):
        # f1 is in the func walk's snapshot and still runs; m2 is removed
        # before the method list is snapshotted (after the func walk), so
        # it does not.
        mgr.RemoveBroadcastHandler(T, w.O[1], _f(1))
        mgr.RemoveBroadcastHandler(T, w.W[0], "m2")

    def remove_method(w, recv, ev):
        mgr.RemoveBroadcastHandler(T, w.W[3], "m1")
    w.scripts[_f(0)] = _once(remove_funcs)
    w.scripts["Owner.m0"] = _once(remove_method)
    w.post(w.event(T, None))
    w.post(w.event(T, None), "AddEvent:after")


@_case
def case_rf2_removed_and_owner_died(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m1")

    def kill(w, recv, ev):
        mgr.RemoveBroadcastHandler(T, w.W[1], "m1")
        w._owners_pool[1] = None
        w.P = []
        gc.collect()
    w.scripts["Owner.m0"] = _once(kill)
    w.post(w.event(T, None))


@_case
def case_added_mid_dispatch(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(0))

    def add(w, recv, ev):
        mgr.AddBroadcastPythonFuncHandler(T, w.O[1], _f(1))
        mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    w.scripts[_f(0)] = _once(add)
    w.post(w.event(T, None))
    w.post(w.event(T, None), "AddEvent:second")


@_case
def case_rf3_destination_raises(w):
    mgr = _mgr()
    w.O[0].AddPythonFuncHandlerForInstance(T, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))

    def boom(w, recv, ev):
        raise ValueError("dest")
    w.scripts[_f(0)] = boom
    ev = w.event(T, w.O[0])
    w.post(ev)
    w.released(ev)


@_case
def case_rf3_broadcast_raises(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")

    def value_error(w, recv, ev):
        raise ValueError("f0")

    def key_error(w, recv, ev):
        raise KeyError("m0")
    w.scripts[_f(0)] = value_error
    w.scripts["Owner.m0"] = key_error
    w.post(w.event(T, None))


@_case
def case_base_exception_from_broadcast_propagates(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))

    def abort(w, recv, ev):
        raise _Abort("f0")
    w.scripts[_f(0)] = abort
    ev = w.event(T, None)
    w.post(ev)
    w.released(ev)


@_case
def case_walk_locals_live_with_a_propagating_exception(w):
    """An exception leaving AddEvent keeps the walk's locals alive with its
    traceback, as the Python frame did: here the filter target whose last
    outside reference the handler dropped (after retargeting the event away
    from it) is still alive when the caller's `except` records the state,
    and freed with the exception."""
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])

    def retarget_drop_abort(w, recv, ev):
        ev.SetDestination(None)
        w.X[0] = None
        raise _Abort("m0")
    w.scripts["Owner.m0"] = _once(retarget_drop_abort)
    w.post(w.event(T, w.X[0]))
    w.post(w.event(1002, None), "AddEvent:after")


@_case
def case_rf4_owner_freed_mid_walk(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m1")

    def kill(w, recv, ev):
        w._owners_pool[1] = None
        w.P = []
        gc.collect()
    w.scripts["Owner.m0"] = _once(kill)
    w.post(w.event(T, None))
    w.post(w.event(1002, None), "AddEvent:sweep")


@_case
def case_rf4_owner_dropped_by_its_own_handler(w):
    """The bus's own references keep an owner alive until it moves on: the
    owner's second entry still runs after its first dropped the last
    outside reference."""
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[2], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[2], "m1")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m2")

    def drop(w, recv, ev):
        w._owners_pool[2] = None
        w.P = []
    w.scripts["Owner.m0"] = _once(drop)
    w.post(w.event(T, None))
    w.post(w.event(T, None), "AddEvent:after")


@_case
def case_rf4_filter_freed_mid_walk(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1), w.X[0])
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(2), w.X[0])
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(3))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m2")

    def free(w, recv, ev):
        w.X[0] = None
        gc.collect()
    w.scripts[_f(0)] = _once(free)
    w.post(w.event(T, None))


@_case
def case_rf5_deep_call_next_chain(w):
    O = w.O[0]
    w.scripts[_f(4)] = lambda w, r, ev: r.CallNextHandler(ev)
    for _ in range(10):
        O.AddPythonFuncHandlerForInstance(T, _f(4))
    w.process(O, w.event(T, O), "ProcessEvent:short")
    O.RemoveAllInstanceHandlers()
    _fill_chain(w, O, 1002, 3000, unresolvable=False)
    sys.setrecursionlimit(_depth() + 200)
    w.quiet = True
    try:
        w.process(O, w.event(1002, O), "ProcessEvent:deep")
    finally:
        w.quiet = False
        sys.setrecursionlimit(_limit_before[-1])


@_case
def case_rf5_deep_unresolvable_chain(w):
    """3000 names the chain skips: the oracle recurses once per skip, so this
    raises RecursionError; a C skip must neither overflow the C stack nor
    loop past the limit."""
    O = w.O[0]
    _fill_chain(w, O, T, 5, unresolvable=True)
    w.process(O, w.event(T, O), "ProcessEvent:short")
    O.RemoveAllInstanceHandlers()
    _fill_chain(w, O, 1002, 3000, unresolvable=True)
    sys.setrecursionlimit(_depth() + 200)
    w.quiet = True
    try:
        w.process(O, w.event(1002, O), "ProcessEvent:deep")
    finally:
        w.quiet = False
        sys.setrecursionlimit(_limit_before[-1])
    w.post(w.event(1002, O), "AddEvent:deep-unlimited")


@_case
def case_handler_key_dead_filter_reindex(w):
    """A dead-filtered entry is left out of a rebuilt dedupe index
    (_handler_key -> None), so the same wrapper and method registered
    unfiltered is appended, not matched against it."""
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")
    w.X[0] = None
    gc.collect()
    outside_drop(w.W[3])               # the index falls out of step
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")      # deduped
    w.post(w.event(T, None))


@_case
def case_sweep_type_without_list(w):
    """A freed owner's type whose list is gone or empty: the sweep moves on."""
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m0")
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[1], "m1")
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[0], "m2")
    outside_drop(w.W[1])                     # T's list is now empty
    w._owners_pool[1] = None
    w.P = []
    gc.collect()
    w.post(w.event(1003, None))


@_case
def case_freed_callback_after_wrapper_gone(w):
    """The owner's weakref outlives its wrapper: the callback finds the
    wrapper gone and records nothing."""
    events = _events()
    mgr = _mgr()
    owner = w.stamp(Owner(), "PX")
    wrapper = w.stamp(events.TGPythonInstanceWrapper(), "WX")
    owner.pEventHandler = wrapper
    wrapper.SetPyWrapper(owner)
    mgr.AddBroadcastPythonMethodHandler(T, wrapper, "m0")
    mgr.RemoveBroadcastHandler(T, wrapper, "m0")
    keep = vars(wrapper)["_py_ref"]
    owner.pEventHandler = None
    del wrapper
    gc.collect()
    del owner
    gc.collect()
    w.post(w.event(T, None))
    del keep


@_case
def case_outside_drop_mid_dispatch(w):
    """ai_teardown's in-place drop from inside a dispatch: the func walk's
    snapshot is unaffected; the method list, snapshotted after the func
    walk, is; inside the method walk the snapshot holds again."""
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, w.O[1], _f(1))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")

    def drop(w, recv, ev):
        outside_drop(w.O[1])
        outside_drop(w.W[3])
    w.scripts[_f(0)] = _once(drop)
    w.post(w.event(T, None))
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[0], "m2")
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[3], "m3")
    w.scripts["Owner.m2"] = _once(lambda w, r, ev: outside_drop(w.W[3]))
    w.post(w.event(1002, None), "AddEvent:method-walk")
    w.O[2].AddPythonFuncHandlerForInstance(1003, _f(2))
    w.O[2].AddPythonFuncHandlerForInstance(1003, _f(3))

    def insert(w, recv, ev):
        outside_insert_first(w.O[2], 1003, _f(4))
        recv.CallNextHandler(ev)
    w.scripts[_f(3)] = _once(insert)
    w.process(w.O[2], w.event(1003, w.O[2]), "ProcessEvent:insert-mid")
    w.process(w.O[2], w.event(1003, w.O[2]), "ProcessEvent:after-insert")


@_case
def case_wrapper_overrides(w):
    """GetPyWrapper and _owner_gone overridden on wrapper subclasses: the
    bus runs the stock bodies (T20 slice 20-L), so W5's events go to the
    owner it was given (P3), never to its override's PA, and W6 is never
    dead whatever its override's flag says."""
    mgr = _mgr()
    W5, W6 = w.W[5], w.W[6]
    W5.SetPyWrapper(w.P[3])
    mgr.AddBroadcastPythonMethodHandler(T, W5, "m0")
    mgr.AddBroadcastPythonMethodHandler(T, W6, "m1")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[7], "m2")
    W5.AddPythonMethodHandlerForInstance(1002, "m3")
    w.post(w.event(T, None))
    w.process(W5, w.event(1002, W5))
    W6._gone = True
    w.post(w.event(T, None), "AddEvent:gone")
    mgr.AddBroadcastPythonMethodHandler(T, W6, "m1")
    mgr.AddBroadcastPythonMethodHandler(T, W6, "m2")


@_case
def case_nested_add_event_depth_first(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))
    mgr.AddBroadcastPythonFuncHandler(1002, None, _f(2))
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[0], "m0")
    w.scripts[_f(0)] = lambda w, r, ev: w.post(w.event(1002, None),
                                               "AddEvent:nested")
    w.post(w.event(T, None))


@_case
def case_call_next_advances_this_object_only(w):
    O0, O1 = w.O[0], w.O[1]
    O0.AddPythonFuncHandlerForInstance(T, _f(2))
    O0.AddPythonFuncHandlerForInstance(T, _f(0))
    O1.AddPythonFuncHandlerForInstance(T, _f(3))
    O1.AddPythonFuncHandlerForInstance(T, _f(1))
    w.scripts[_f(0)] = lambda w, r, ev: O1.ProcessEvent(ev)
    # O1's newest handler advances O0's chain (O0's f2 runs), never O1's.
    w.scripts[_f(1)] = lambda w, r, ev: O0.CallNextHandler(ev)
    w.process(O0, w.event(T, O0))


@_case
def case_unresolvable_skipped_in_chain(w):
    O = w.O[0]
    for name in (_f(0), "nodot", "_fz_nomod.f0", MOD1 + ".gone", _f(1)):
        O.AddPythonFuncHandlerForInstance(T, name)
    w.scripts[_f(1)] = lambda w, r, ev: r.CallNextHandler(ev)
    w.process(O, w.event(T, O))
    del sys.modules[MOD2]
    w.O[1].AddPythonFuncHandlerForInstance(T, _f(0))
    w.O[1].AddPythonFuncHandlerForInstance(T, _f(0, MOD2))
    w.process(w.O[1], w.event(T, w.O[1]), "ProcessEvent:no-module")


@_case
def case_chain_passed_values(w):
    O0, O1, O2 = w.O[0], w.O[1], w.O[2]
    w.passes(w.event(T, O0), "passes:empty")
    w.process(O0, w.event(T, O0), "ProcessEvent:empty")
    O1.AddPythonFuncHandlerForInstance(T, _f(0))
    w.passes(w.event(T, O1), "passes:stops")
    O2.AddPythonFuncHandlerForInstance(T, _f(1))
    w.scripts[_f(1)] = lambda w, r, ev: r.CallNextHandler(ev)
    w.passes(w.event(T, O2), "passes:runs")
    w.W[0].AddPythonMethodHandlerForInstance(T, "m0")
    w.passes(w.event(T, w.W[0]), "passes:wrapper")
    w.passes(w.event(T, w.NH), "passes:not-a-handler")


@_case
def case_late_binding_rebind(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    w.O[0].AddPythonFuncHandlerForInstance(T, _f(0))
    w.post(w.event(T, w.O[0]))
    w.mod1.f0 = _make_handler(_f(0) + "#v2")
    w.post(w.event(T, w.O[0]), "AddEvent:rebound")
    del w.mod1.f0
    w.post(w.event(T, w.O[0]), "AddEvent:deleted")
    w.mod1.f0 = _make_handler(_f(0) + "#v3")

    def rebind_mid(w, recv, ev):
        w.mod1.f1 = _make_handler(_f(1) + "#v2")
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))
    w.scripts[_f(1)] = _once(rebind_mid)
    w.post(w.event(T, None), "AddEvent:rebind-mid")


@_case
def case_non_int_stub_key(w):
    from engine.core.ids import _Stub
    mgr = _mgr()
    S = w.stub_type
    mgr.AddBroadcastPythonFuncHandler(S, None, _f(0))
    mgr.AddBroadcastPythonMethodHandler(S, w.W[0], "m0")
    w.O[0].AddPythonFuncHandlerForInstance(S, _f(1))
    other = w.stamp(_Stub("ET_FZ_STUB", "fuzz"), "ETSTUB2")
    w.post(w.event(S, w.O[0]))
    w.post(w.event(other, w.O[0]), "AddEvent:other-stub")

    def boom(w, recv, ev):
        raise ValueError("stub-key")
    w.scripts[_f(0)] = boom
    w.post(w.event(S, None), "AddEvent:logged")


@_case
def case_id_reuse_stale_dedupe(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")
    w.post(w.event(T, w.X[0]))
    w.events_held.clear()          # nothing but the filters names X0 now
    w.X = [w.X[0]]                 # id_reuse picks X0
    w.id_reuse()
    reborn = w.X[-1]
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", reborn)
    w.post(w.event(T, reborn), "AddEvent:reborn")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", reborn)
    w.post(w.event(T, reborn), "AddEvent:deduped")


@_case
def case_prune_on_doubled_length(w):
    events = _events()
    events._PRUNE_FLOOR = 2
    mgr = _mgr()
    for i in range(4):
        mgr.AddBroadcastPythonMethodHandler(T, w.W[i % 4], "m%d" % i, w.X[i])
    w.X[1] = w.X[2] = None
    w._owners_pool[1] = None
    w.P = []
    gc.collect()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m3")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m3")
    w.post(w.event(T, w.X[0]))


@_case
def case_sweep_small_and_carry(w):
    events = _events()
    events._SWEEP_SMALL = 1
    mgr = _mgr()
    for i in range(3):
        mgr.AddBroadcastPythonMethodHandler(T, w.W[i], "m%d" % i)
        mgr.AddBroadcastPythonMethodHandler(1002, w.W[i], "m%d" % i)
    for i in range(4):
        mgr.AddBroadcastPythonMethodHandler(1003, w.W[3], "m%d" % (i % 4),
                                            w.X[i])
    mgr.AddBroadcastPythonMethodHandler(1003, w.W[0], "m0")
    w._owners_pool[0] = None
    w.P = []
    gc.collect()
    w.post(w.event(1003, None), "AddEvent:carry")
    w._owners_pool[1] = None
    gc.collect()
    w.post(w.event(1003, None), "AddEvent:swept")


@_case
def case_outside_inplace_filter_reindex(w):
    mgr = _mgr()
    for i in range(3):
        mgr.AddBroadcastPythonMethodHandler(T, w.W[i], "m0")
    mgr.AddBroadcastPythonFuncHandler(T, w.O[0], _f(0))
    outside_drop(w.W[1])
    outside_drop(w.O[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")      # dedupe rebuilt
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m0")
    outside_drop(w.W[2])
    mgr.RemoveBroadcastHandler(T, w.W[1], "m0")              # out of step
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")
    w.post(w.event(T, None))
    outside_insert_first(w.O[1], T, _f(2))
    w.O[1].AddPythonFuncHandlerForInstance(T, _f(3))
    outside_insert_first(w.O[1], T, _f(3))
    w.scripts[_f(2)] = lambda w, r, ev: r.CallNextHandler(ev)
    w.post(w.event(T, w.O[1]), "AddEvent:insert-first")


@_case
def case_remove_name_eq_semantics(w):
    from engine.core.ids import _Stub
    mgr = _mgr()
    SA = w.stamp(_Stub("a", "fuzz"), "SA")
    SB = w.stamp(_Stub("b", "fuzz"), "SB")
    mgr.AddBroadcastPythonFuncHandler(T, SA, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, SB, _f(0))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.RemoveBroadcastHandler(T, SB, _EqSpy(_f(0)))
    mgr.RemoveBroadcastHandler(T, w.W[0], _EqSpy("m0"))
    mgr.RemoveBroadcastHandler(T, w.W[0], _EqSpy("m0"), w.X[1])
    w.O[0].AddPythonFuncHandlerForInstance(T, _f(1))
    w.O[0].RemoveHandlerForInstance(T, _EqSpy(_f(1)))
    w.O[0].RemoveHandlerForInstance(T, _EqSpy(_f(1)))
    w.post(w.event(T, w.X[0]))


@_case
def case_getattr_only_attribute_error(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "attr_prop")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "missing")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    w.post(w.event(T, None), "AddEvent:attr")
    mgr.AddBroadcastPythonFuncHandler(1002, None, _f(0))
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[0], "key_prop")
    mgr.AddBroadcastPythonMethodHandler(1002, w.W[0], "m1")
    ev = w.event(1002, None)
    w.post(ev, "AddEvent:key")
    w.released(ev)
    w.W[1].AddPythonMethodHandlerForInstance(1003, "attr_prop")
    w.W[1].AddPythonMethodHandlerForInstance(1003, "m0")
    w.W[1].AddPythonMethodHandlerForInstance(1003, "key_prop")
    w.W[1].AddPythonMethodHandlerForInstance(1003, "m1")
    w.process(w.W[1], w.event(1003, w.W[1]), "ProcessEvent:key")


@_case
def case_top_window_skip(w):
    _mgr().AddBroadcastPythonFuncHandler(T, None, _f(0))
    w.post(w.event(T, w.NH))


@_case
def case_wrapper_live_list_walk(w):
    W = w.W[0]
    W.AddPythonMethodHandlerForInstance(T, "m0")
    w.scripts["Owner.m0"] = _once(
        lambda w, r, ev: W.AddPythonMethodHandlerForInstance(T, "m1"))
    w.process(W, w.event(T, W))


@_case
def case_wrapper_without_owner_and_call_next_noop(w):
    w.W[4].AddPythonMethodHandlerForInstance(T, "m0")
    w.process(w.W[4], w.event(T, w.W[4]), "ProcessEvent:no-owner")
    w.W[0].AddPythonMethodHandlerForInstance(T, "m0")
    w.W[0].AddPythonMethodHandlerForInstance(T, "m1")
    w.scripts["Owner.m0"] = lambda w, r, ev: r.pEventHandler.CallNextHandler(ev)
    w.post(w.event(T, w.W[0]))


@_case
def case_override_process_event_called(w):
    O4 = w.O[4]
    O4.AddPythonFuncHandlerForInstance(T, _f(0))
    _mgr().AddBroadcastPythonFuncHandler(T, None, _f(1), O4)
    w.post(w.event(T, O4))
    w.passes(w.event(T, O4))


@_case
def case_repost_same_event(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    w.O[0].AddPythonFuncHandlerForInstance(T, _f(1))
    ev = w.event(T, w.O[0])
    w.post(ev)
    w.post(ev, "AddEvent:again")
    w.passes(ev)
    w.scripts[_f(0)] = _once(lambda w, r, e: w.post(e, "AddEvent:inside"))
    w.post(ev, "AddEvent:reentrant")


@_case
def case_duck_wrapper_and_strong_filter(w):
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.D, "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.D, "m1", w.S)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0), w.S)
    mgr.AddBroadcastPythonMethodHandler(T, w.D, "m1", w.S)        # deduped
    w.post(w.event(T, w.S))
    w.post(w.event(T, None), "AddEvent:unfiltered")
    mgr.RemoveBroadcastHandler(T, w.D, "m1", w.S)
    w.post(w.event(T, w.S), "AddEvent:removed")


@_case
def case_spy_reads(w):
    mgr = _mgr()
    w.O[0].AddPythonFuncHandlerForInstance(T, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(2), w.O[0])
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(3), w.X[3])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.O[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")

    def boom(w, recv, ev):
        raise ValueError("spy")
    w.scripts[_f(1)] = boom
    w.post(w.event(T, w.O[0], spy=True))
    w.passes(w.event(T, w.O[0], spy=True))
    w.process(w.W[0], w.event(T, w.W[0], spy=True))


@_case
def case_duck_event_routes(w):
    """A duck event (fix round 1, Ruling T20-33): dispatched under the type
    its own GetEventType answers (1001, not its `_event_type` 1002), routed
    by its own GetDestination (X1, not its `_destination` X0), both asked
    by attribute."""
    mgr = _mgr()
    X0, X1 = w.X[0], w.X[1]
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1), X1)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(2), X0)
    mgr.AddBroadcastPythonFuncHandler(1002, None, _f(3))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", X1)
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m1", X0)
    ev = w.stamp(_DuckEvent(T, X1, 1002, X0), w.fresh("E"))
    w.post(ev)


@_case
def case_instance_attribute_getters_ignored(w):
    """A TGEvent carrying instance-level GetEventType / GetDestination (X
    Minor 2, fix round 1): the bus reads TGEvent's C getters, so neither is
    asked and the event goes by its `_event_type` / `_destination`."""
    mgr = _mgr()
    X0, X1 = w.X[0], w.X[1]
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0), X0)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1), X1)
    mgr.AddBroadcastPythonFuncHandler(1002, None, _f(2))
    ev = w.event(T, X0)

    def et():
        w.trace.append(("instance", "gt"))
        return 1002

    def dest():
        w.trace.append(("instance", "gd"))
        return X1
    vars(ev)["GetEventType"] = et
    vars(ev)["GetDestination"] = dest
    w.post(ev)


@_case
def case_app_class_patches_ignored(w):
    """Patches of the App classes' OWN methods (fix round 1, Ruling T20-33,
    Y I-2): TGEvent.GetEventType answering 1002, TGEvent.GetDestination
    answering X1, TGPythonInstanceWrapper.GetPyWrapper answering PA and
    ._owner_gone answering True. The bus calls none of them: the events go
    by type 1001 and destination X0, W0's events reach its owner P0, and
    no entry is pruned as dead (W4's, owner-less, stays; W1's duplicate is
    deduped, not re-appended). Each patch is undone before the case ends
    (both arms)."""
    events = _events()
    mgr = _mgr()
    X0, X1 = w.X[0], w.X[1]
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0), X0)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(1), X1)
    mgr.AddBroadcastPythonFuncHandler(1002, None, _f(2))
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m1", X0)
    w.W[0].AddPythonMethodHandlerForInstance(T, "m2")
    pa = w.stamp(Owner(), "PA2")
    ev_cls, wr_cls = events.TGEvent, events.TGPythonInstanceWrapper
    saved = [(ev_cls, n, vars(ev_cls)[n]) for n in ("GetEventType",
                                                    "GetDestination")]
    saved += [(wr_cls, n, vars(wr_cls)[n]) for n in ("GetPyWrapper",
                                                     "_owner_gone")]

    def patched(name, value):
        def fn(self):
            if not w.quiet:
                w.trace.append(("patched", name, w.tok(self)))
            return value
        return fn
    try:
        ev_cls.GetEventType = patched("GetEventType", 1002)
        ev_cls.GetDestination = patched("GetDestination", X1)
        wr_cls.GetPyWrapper = patched("GetPyWrapper", pa)
        wr_cls._owner_gone = patched("_owner_gone", True)
        # An owner-less wrapper (W4: GetPyWrapper None, so its owner-gone
        # test runs) and a duplicate registration (the dedupe's dead test of
        # the found entry): a dead verdict would prune or re-append.
        mgr.AddBroadcastPythonMethodHandler(T, w.W[4], "m3")
        w.attempt("add:duplicate", lambda: mgr.AddBroadcastPythonMethodHandler(
            T, w.W[1], "m1", X0))
        w.post(w.event(T, X0))
        w.process(w.W[0], w.event(T, w.W[0]))
        w.post(w.event(T, X0), "AddEvent:again")
    finally:
        for cls, name, value in saved:
            setattr(cls, name, value)


@_case
def case_spy_event_prunes_dead_entries(w):
    """The method walk's two prunes (a dead filter; an owner gone) on a spy
    event (Y M-3, fix round 1): `_drop_dead_method_handlers(event.
    GetEventType())` reads the type through TGEvent's C getter, the spy's
    getter never asked."""
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m0", w.X[0])
    mgr.AddBroadcastPythonMethodHandler(T, w.W[3], "m1")
    w.X[0] = None
    gc.collect()
    w.post(w.event(T, None, spy=True), "AddEvent:dead-filter")
    # Freed mid-walk (by m1's handler), so the walk itself finds W1's owner
    # gone and prunes, not the pre-dispatch sweep.
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m2")

    def kill(w, recv, ev):
        w._owners_pool[1] = None
        w.P = []
        gc.collect()
    w.scripts["Owner.m1"] = _once(kill)
    w.post(w.event(T, None, spy=True), "AddEvent:owner-gone")


@_case
def case_remove_eq_raises_or_mutates(w):
    """A name's == raising mid-scan propagates (nothing removed); one that
    removes another entry mid-scan shifts the live list under the walk, and
    the dedupe index follows both removals (Task 4 review probe)."""
    mgr = _mgr()
    for i in range(4):
        mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m%d" % i,
                                            w.X[0] if i % 2 else None)
    mgr.AddBroadcastPythonFuncHandler(T, None, _f(0), w.X[0])
    try:
        _EqBoom.mode = "raise"
        w.attempt("remove:eq-raises", lambda: mgr.RemoveBroadcastHandler(
            T, w.W[0], _EqBoom("m1"), w.X[0]))
        _EqBoom.mode = "mutate"
        w.attempt("remove:eq-mutates", lambda: mgr.RemoveBroadcastHandler(
            T, w.W[0], _EqBoom("m3"), w.X[0]))
    finally:
        _EqBoom.mode = None
    w.attempt("add:after", lambda: mgr.AddBroadcastPythonMethodHandler(
        T, w.W[0], "m1", w.X[0]))
    w.post(w.event(T, w.X[0]))


@_case
def case_hash_raises_mid_add(w):
    """A method name whose hash raises at the 1st, 2nd and 3rd hash of a
    registration (the index lookup; the index write after the append; a
    rebuild), then a re-add over whatever index that left (Task 4 review
    probe)."""
    mgr = _mgr()
    for i in range(3):
        mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m%d" % i,
                                            w.X[0] if i % 2 else None)
    try:
        for fail_at in (1, 2, 3):
            _HashBoom.n = 0
            _HashBoom.fail_at = fail_at
            name = _HashBoom("h%d" % fail_at)
            w.attempt("add:hash-%d" % fail_at,
                      lambda: mgr.AddBroadcastPythonMethodHandler(
                          T, w.W[0], name, w.X[1]))
    finally:
        _HashBoom.fail_at = 0
    w.attempt("add:again", lambda: mgr.AddBroadcastPythonMethodHandler(
        T, w.W[0], "m0"))
    w.post(w.event(T, w.X[1]))


@_case
def case_owner_gone_truthy_then_falsy(w):
    """A found dedupe entry whose wrapper's _owner_gone answer is truthy
    once, then falsy: its second truth test decides (Task 3 review Minor
    6), so the second registration is kept once, not appended."""
    mgr = _mgr()
    fw = w.stamp(_flip_wrapper_class()(w.P[3]), "WF")
    w.attempt("add:first", lambda: mgr.AddBroadcastPythonMethodHandler(
        1002, fw, "m0"))
    w.attempt("add:again", lambda: mgr.AddBroadcastPythonMethodHandler(
        1002, fw, "m0"))
    w.post(w.event(1002, None))


@_case
def case_index_fooled_by_equal_length(w):
    """The index is trusted while the list keeps its recorded length: a
    failed registration (appended, index never written) then an outside
    drop of one entry brings the length back, so the stale index is
    trusted, misses the unindexed entry and lets a DUPLICATE in. A rebuild
    keeps the FIRST occurrence of a key (the one that runs), which the
    remove of that first entry then drops from the index."""
    events = _events()
    mgr = _mgr()
    mgr.AddBroadcastPythonMethodHandler(T, w.W[1], "m0")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m1")
    mgr.AddBroadcastPythonMethodHandler(T, w.W[0], "m2")
    try:
        _HashBoom.n = 0
        _HashBoom.fail_at = 2           # after the append, at the index write
        w.attempt("add:half", lambda: mgr.AddBroadcastPythonMethodHandler(
            T, w.W[0], _HashBoom("h"), w.X[1]))
    finally:
        _HashBoom.fail_at = 0
    outside_drop(w.W[1])                # the length is back to the index's
    w.attempt("add:duplicate", lambda: mgr.AddBroadcastPythonMethodHandler(
        T, w.W[0], "h", w.X[1]))
    w.attempt("remove:m1", lambda: mgr.RemoveBroadcastHandler(
        T, w.W[0], "m1"))
    events._PRUNE_FLOOR = 1             # the next add prunes and rebuilds
    w.attempt("add:rebuild", lambda: mgr.AddBroadcastPythonMethodHandler(
        T, w.W[0], "m3"))
    w.attempt("remove:h", lambda: mgr.RemoveBroadcastHandler(
        T, w.W[0], "h", w.X[1]))
    w.post(w.event(T, w.X[1]))


# -- recursion depth -------------------------------------------------------


def _depth():
    f, n = sys._getframe(), 0
    while f is not None:
        n += 1
        f = f.f_back
    return n


def _fill_chain(w, O, et, n, unresolvable):
    """`n` hops on O's chain for `et`: handlers that each call
    CallNextHandler, or (`unresolvable`) names the chain skips (the hop
    that runs no Python frame of its own) ending at one plain handler."""
    if unresolvable:
        O.AddPythonFuncHandlerForInstance(et, _f(3))
        for i in range(n):
            O.AddPythonFuncHandlerForInstance(
                et, _UNRESOLVABLE[i % len(_UNRESOLVABLE)])
    else:
        w.scripts[_f(4)] = lambda w, r, ev: r.CallNextHandler(ev)
        for _ in range(n):
            O.AddPythonFuncHandlerForInstance(et, _f(4))


def _chain_completes(impl, n, headroom, unresolvable=False):
    def body(w):
        O = w.O[0]
        w.quiet = True
        _fill_chain(w, O, T, n, unresolvable)
        ev = w.event(T, O)
        sys.setrecursionlimit(_depth() + headroom)
        try:
            O.ProcessEvent(ev)
            return True
        except RecursionError:
            return False
        finally:
            sys.setrecursionlimit(_limit_before[-1])
    out = []
    with _isolated() as err:
        with _impl_context(impl):
            w = World(0, err, fuzzing=False)
            try:
                out.append(body(w))
            finally:
                w.close()
    return out[0]


def max_chain_depth(impl, headroom=300, unresolvable=False):
    """The longest instance chain that completes with `headroom` frames of
    recursion limit above the caller: every handler calls CallNextHandler,
    or (`unresolvable`) every hop is a skipped name. ``inf`` if even
    4 x headroom hops complete (no recursion limit at all: never the oracle)."""
    lo, hi = 1, 4 * headroom
    assert _chain_completes(impl, lo, headroom, unresolvable)
    if _chain_completes(impl, hi, headroom, unresolvable):
        return float("inf")
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _chain_completes(impl, mid, headroom, unresolvable):
            lo = mid
        else:
            hi = mid
    return lo


def _nested_posts_complete(impl, n):
    """True when `n` AddEvents nested in each other (a broadcast handler
    posting the next event) all run, under the interpreter's OWN recursion
    limit (not lowered: the default limit's depth is the one pinned). A
    RecursionError deep down is a handler failure the enclosing walk logs,
    so success is counted by the posts made, not by an exception."""
    def body(w):
        mgr = _mgr()
        events = _events()
        w.quiet = True
        left = [n]

        def nest(w, recv, ev):
            if left[0] > 0:
                left[0] -= 1
                e = events.TGEvent()
                e.SetEventType(T)
                mgr.AddEvent(e)
        w.scripts[_f(0)] = nest
        mgr.AddBroadcastPythonFuncHandler(T, None, _f(0))
        e = events.TGEvent()
        e.SetEventType(T)
        try:
            mgr.AddEvent(e)
        except RecursionError:
            return False
        return left[0] == 0
    out = []
    with _isolated() as err:
        with _impl_context(impl):
            w = World(0, err, fuzzing=False)
            try:
                out.append(body(w))
            finally:
                w.close()
    return out[0]


def max_nested_post_depth(impl, cap=4000):
    """The most AddEvents that nest (each posted by a broadcast handler of
    the one before) under the interpreter's own recursion limit; ``inf``
    if `cap` nest (no limit reached: never the oracle). Run it in a child
    interpreter: a C bus that overflowed its stack would kill the caller."""
    lo, hi = 1, cap
    assert _nested_posts_complete(impl, lo)
    if _nested_posts_complete(impl, hi):
        return float("inf")
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _nested_posts_complete(impl, mid):
            lo = mid
        else:
            hi = mid
    return lo


# -- comparison and teeth -------------------------------------------------

def first_difference(a, b):
    """None when the traces agree, else where and how they first differ."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            ctx = a[max(0, i - 4):i]
            return ("row %d differs\n  first:  %r\n  second: %r\n  after: %r"
                    % (i, x, y, ctx))
    if len(a) != len(b):
        n = min(len(a), len(b))
        return ("lengths %d vs %d; first extra row: %r"
                % (len(a), len(b), (a[n:] or b[n:])[0]))
    return None


#: One-line wrong implementations of the bus (oracle text edits): the
#: differential must catch each, or it proves nothing.
MUTANTS = {
    "dispatch_iterates_live_func_list": {"TGEventManager._dispatch": [(
        "for bd, name, target in list(\n"
        "            self._broadcast_handlers.get(_app_event_call(event, "
        "\"GetEventType\"), [])",
        "for bd, name, target in (\n"
        "            self._broadcast_handlers.get(_app_event_call(event, "
        "\"GetEventType\"), [])")]},
    "destination_read_once": {"TGEventManager._dispatch": [(
        "and _app_event_call(event, \"GetDestination\") is not target):",
        "and dest is not target):")]},
    "destination_step_skipped": {"TGEventManager._dispatch": [(
        "if dest is not None and isinstance(dest, TGEventHandlerObject):",
        "if dest is not None and isinstance(dest, TGEventHandlerObject) "
        "and False:")]},
    "chain_runs_oldest_first": {"TGEventHandlerObject.ProcessEvent": [(
        "frame = [list(reversed(names)), 0, event, False]",
        "frame = [list(names), 0, event, False]")]},
    "wrapper_walks_a_snapshot": {"TGPythonInstanceWrapper.ProcessEvent": [(
        "for name in names:", "for name in list(names):")]},
    "remove_compares_dest_by_equality": {
        "TGEventManager.RemoveBroadcastHandler": [(
            "if d is dest_or_wrapper and q == qualified_name_or_method:",
            "if d == dest_or_wrapper and q == qualified_name_or_method:")]},
    "unresolvable_stops_the_chain": {"TGEventHandlerObject._invoke_next_handler": [(
        "            self._invoke_next_handler(frame)\n            return",
        "            return")]},
    "failure_logged_without_traceback": {
        "TGEventManager._log_broadcast_failure": [(
            "traceback.print_exc(file=sys.stderr)", "pass")]},
    "no_prune_on_registration": {
        "TGEventManager.AddBroadcastPythonMethodHandler": [(
            "if stale or len(handlers) >= max(2 * dedupe[2], _PRUNE_FLOOR):",
            "if False:")]},
    "sweep_never_carries": {"TGEventManager._sweep_freed_owners": [(
        "if len(handlers) <= _SWEEP_SMALL or 2 * deaths >= len(handlers):",
        "if True:")]},
    "release_only_when_raised": {"TGEventManager.AddEvent": [(
        "            if obj_id is not None:\n",
        "            if obj_id is not None and sys.exc_info()[0] is not None:\n")]},
    "validation_where_misspelled": {
        "TGEventManager.AddBroadcastPythonFuncHandler": [(
            '"AddBroadcastPythonFuncHandler(%s)"',
            '"AddBroadcastPythonFuncHandlr(%s)"')]},
    # The honours T20 slice 20-L retired (Ruling T20-25, L-3 (a)), each put
    # back: a subclass's getter or wrapper method called again.
    "event_getters_override_called": {"_app_event_call": [(
        "        if mid is not None:\n",
        "        if False:\n")]},
    "get_py_wrapper_override_called": {"TGEventManager._dispatch": [(
        "py = (_stock_get_py_wrapper(wrapper)\n"
        "                  if issubclass(type(wrapper), TGPythonInstanceWrapper)\n"
        "                  else wrapper.GetPyWrapper())",
        "py = wrapper.GetPyWrapper()")]},
    "wrapper_get_py_wrapper_override_called": {
        "TGPythonInstanceWrapper.ProcessEvent": [(
            "py = _stock_get_py_wrapper(self)",
            "py = self.GetPyWrapper()")]},
    "owner_gone_override_called": {"_owner_gone": [(
        "    if issubclass(type(wrapper), TGPythonInstanceWrapper):\n"
        "        return _stock_owner_gone(wrapper)\n",
        "")]},
    # Fix round 1 (Ruling T20-33): a patch of the App class's OWN method
    # honoured (the class attribute called) -- caught by case
    # app_class_patches_ignored.
    "event_getters_class_patch_called": {"_app_event_call": [(
        "            return getattr(event, info[\"reads\"])",
        "            return vars(klass)[name](event)")]},
    "get_py_wrapper_class_patch_called": {"TGEventManager._dispatch": [(
        "py = (_stock_get_py_wrapper(wrapper)",
        "py = (TGPythonInstanceWrapper.GetPyWrapper(wrapper)")]},
    "owner_gone_class_patch_called": {"_owner_gone": [(
        "        return _stock_owner_gone(wrapper)",
        "        return TGPythonInstanceWrapper._owner_gone(wrapper)")]},
    # A duck event read as an App event (its _event_type / _destination,
    # not its own getters) -- caught by case duck_event_routes.
    "duck_event_read_as_app_event": {"_app_event_call": [(
        "    return getattr(event, name)()",
        "    return getattr(event, {\"GetEventType\": \"_event_type\",\n"
        "                           \"GetDestination\": \"_destination\"}[name])")]},
    "unresolvable_skipped_iteratively": {
        "TGEventHandlerObject._invoke_next_handler": [(
            "        fn = _resolve_handler(chain[index])\n        if fn is None:",
            "        fn = _resolve_handler(chain[index])\n"
            "        while fn is None and frame[1] < len(chain):\n"
            "            fn = _resolve_handler(chain[frame[1]])\n"
            "            frame[1] += 1\n"
            "        if fn is None:")]},
}


def mutant_is_caught(name, seeds):
    """True if a trace under mutant `name` differs from the oracle's in a
    named case or one of `seeds`. Only a trace difference counts: a run
    the mutant makes raise out of the harness is skipped."""
    def mutant():
        return _oracle.installed(MUTANTS[name])
    for case in sorted(CASES):
        try:
            got = run_case(case, mutant)
        except Exception:
            continue                # a harness failure is not a catch
        if first_difference(run_case(case, "oracle"), got) is not None:
            return True
    for seed in seeds:
        try:
            got = run(seed, mutant)
        except Exception:
            continue
        if first_difference(run(seed, "oracle"), got) is not None:
            return True
    return False


# -- reach: which oracle branches a set of runs executes ---------------------

#: Branches of the bus the fuzz must reach, as (oracle body, a substring of
#: the line). Counted by tracing the ORACLE (frozen), so the count means the
#: same before and after the C ports.
ORACLE_MARKERS = {
    "chain_skip_unresolvable": ("TGEventHandlerObject._invoke_next_handler",
                                "self._invoke_next_handler(frame)"),
    "chain_ran_to_end": ("TGEventHandlerObject._invoke_next_handler",
                         "frame[3] = True"),
    "func_prune_dead_filter": ("TGEventManager._dispatch",
                               "funcs[:] = [h for h in funcs"),
    "method_prune": ("TGEventManager._dispatch",
                     "self._drop_dead_method_handlers("),
    "func_failure_logged": ("TGEventManager._dispatch",
                            "self._log_broadcast_failure(name, event)"),
    "method_failure_logged": ("TGEventManager._dispatch",
                              '"%s.%s" % (type(py).__name__'),
    "registration_prune": ("TGEventManager.AddBroadcastPythonMethodHandler",
                           "handlers[:] = [h for h in handlers"),
    "stale_dedupe": ("TGEventManager.AddBroadcastPythonMethodHandler",
                     "stale = True"),
    "remove_keeps_index": ("TGEventManager.RemoveBroadcastHandler",
                           "del dedupe[1][key]"),
    "sweep_drop": ("TGEventManager._sweep_freed_owners",
                   "self._drop_dead_method_handlers(et)"),
    "sweep_carry": ("TGEventManager._sweep_freed_owners",
                    "_freed_carry[et] = deaths"),
    "sweep_no_list": ("TGEventManager._sweep_freed_owners", "continue"),
    "freed_recorded": ("_owner_freed_callback",
                       "pending[et] = pending.get(et, 0) + 1"),
    "freed_wrapper_gone": ("_owner_freed_callback", "# gone too"),
    "handler_key_dead_filter": ("_handler_key", "return None"),
    "weak_filter_strong": ("_weak_filter", "not weakly referenceable"),
    "owner_not_weakrefable": ("TGPythonInstanceWrapper.SetPyWrapper",
                              "# not weakly referenceable"),
}


def _marker_lines():
    import inspect
    lines = {}
    for name, (key, text) in ORACLE_MARKERS.items():
        obj = _oracle._source_object(key)
        fn = obj.__func__ if isinstance(obj, staticmethod) else obj
        src, start = inspect.getsourcelines(fn)
        hits = [start + i for i, ln in enumerate(src) if text in ln]
        assert hits, "marker %r: %r not in %s" % (name, text, key)
        for ln in hits:
            lines[ln] = name
    return lines


def oracle_reach(seeds=(), cases=()):
    """{marker: times executed} over fuzz `seeds` and named `cases`, run
    under the oracle with a line tracer on the oracle file only."""
    lines = _marker_lines()
    counts = dict.fromkeys(ORACLE_MARKERS, 0)
    fname = _oracle.__file__

    def local(frame, event, arg):
        if event == "line":
            name = lines.get(frame.f_lineno)
            if name is not None:
                counts[name] += 1
        return local

    def tracer(frame, event, arg):
        return local if frame.f_code.co_filename == fname else None

    # Armed per run: a RecursionError inside the tracer (the rf5 cases)
    # makes CPython switch tracing off.
    old = sys.gettrace()
    try:
        for seed in seeds:
            sys.settrace(tracer)
            run(seed, "oracle")
        for case in cases:
            sys.settrace(tracer)
            run_case(case, "oracle")
    finally:
        sys.settrace(old)
    return counts
