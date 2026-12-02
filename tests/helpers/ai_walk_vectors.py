"""The AI walk's recorded vectors (native App layer Stage 7c, Task 1).

The tree-walk recorder, and the vectors a native walk is checked against.
Spec docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10. The vectors were recorded while the frozen Python walker (the walker
oracle) agreed with the native walk; the oracle was retired at Stage 7c's
close (Task 4), and the vectors are now the walk's contract: a change that
moves one is BLOCKED unless Mark rules it a behaviour change, as with the
goldens.

What a run records, per tick (:class:`_Recorder`):

* the CALL LOG: every call the walk makes into Python, in order, with its
  arguments and its result (or the exception it raised); and
* the STATE of every node reachable from every ship's AI root after the
  tick, plus the ship's AI control fields and the roster-level state the
  walk writes (:meth:`_Recorder.snapshot`).

How the call log is recorded. Nothing in the driver is edited. Before each
tick the recorder walks every ship's tree and wraps, at INSTANCE level (so the
class, and every other tree, is untouched), the entry points the walk
reaches:

* PlainAI: ``GetScriptInstance``, logged only for a call made while the
  node's ``_script_instance`` is None (the native walk reads
  ``_script_instance`` and calls the method only then: its C function, so
  the walk's call is logged by the App-call observer, the wrapper's Python
  callers'); the script
  instance's ``Update`` / ``GetNextUpdateTime`` / ``GotFocus`` /
  ``LostFocus`` / ``Reset``;
* PreprocessingAI: the preprocessor method named by ``_preprocessing_method``
  and the same hooks on its instance (``functools.wraps`` keeps
  ``inspect.signature``, which the driver's arity probe reads, unchanged).
  Not ``Update`` / ``GetNextUpdateTime`` on one of our kinds the native walk
  runs itself (Stage 5a Task 5): an instance wrapper would shadow them. A
  ``ManagePower``'s two are compared by effect (``_last_preprocess_status``,
  ``_next_update_time``); for phased avoidance the SDK base class's
  ``Update`` is wrapped at CLASS level once per run, logged as
  ``"sdk.<class>.Update"`` with `who` = the instance's ``pCodeAI``;
* ConditionalAI: the EvalFunc (a wrapper that still exposes ``__code__`` and
  ``__globals__``, so the driver's memoisable-function test gives the same
  verdict) and ``Activate`` / ``Deactivate`` of a ConditionScript's
  instance (each condition's ``SetActive`` / ``SetInactive`` were wrapped
  until Stage 9+10 Task B1 made the edge native; their recorded lines are
  filtered, :data:`FILTERED_NAMES`). A
  condition's ``GetStatus`` is never wrapped: the native walk reads a
  TGCondition's ``_status``; the statuses are compared through the EvalFunc
  arguments and the snapshot;
* every node: ``ForceUpdate`` / ``Reset`` (``IsInterruptable``,
  ``SetActive`` and ``SetInactive`` are decided natively and compared
  through the node state);
* BuilderAI: each ``BuilderCreateN`` in its module.

Module-level glue is wrapped for the run with a ``MonkeyPatch``:
``ai_driver._report_script_error``. ``fire_ai_done``,
``_ensure_select_target_initialized`` and
``_sync_fire_script_target_subsystem`` are logged through their TEST-ONLY C
observers (``ai_set_fire_ai_done_observer``, Ruling OVR-5;
``ai_set_ensure_select_observer``, Ruling OVR-1 slice 3;
``fire_sync_set_observer``, slice 3e): the native
callers call their C bodies directly, never the module attribute, and the
observer sees every call, native or Python, at the point the retired
module wrapper did (RandomAI's pick is no longer
``random.choice``: C runtime phase 2 Task 4 draws it natively from the C
game stream, so it has no Python call to log). ``ClearAI`` /
``SetAI`` are wrapped on each ship (Python callers); the roster's root
end calls ShipClass's C ClearAI (Ruling OVR-1 slice 4g), logged under the
same name through the TEST-ONLY App-call observer
(``method_table_set_call_observer``; a scene's stand-in:
:func:`clear_ai_stand_in`). The "this ship's tree was walked" marker
(:func:`walked_ticks`) is ``("mark", "root.walk", <ship>)``: ``GetShip`` on
each ship's current root is wrapped to carry it, and the TEST-ONLY walk
observer (``aitree_set_walk_observer``), which the walk calls where it
dispatches a node, logs the mark for a node carrying that wrapper; so does
the TEST-ONLY observer of the SDK's ``self.pCodeAI.GetShip()`` as native
code makes it (``ai_set_get_ship_observer``, OVR-1 slice 3e: the target
rating and TestCourseOverride call the node's C GetShip, never the
wrapper).
Entries are ``("call", name, who, args, kwargs)``, then ``("ret", name, who,
value)`` or ``("raise", name, who, exception type)``: nesting is visible.

Values enter the log normalised (:func:`_norm`) and never as the object
itself, so the log keeps nothing alive that a scene's finaliser probe watches.

The walk state. Only what something OUTSIDE the walker can observe is
compared: the depth (``aitree_focus_depth()``), and the walk's effects
through the root lists, the hook order, ``_ai_next_walk_due``, the
``root.walk`` marks and the scenes' finaliser marks.
:func:`release_walk_state` drops it, for a scene.

Nodes created mid-tick (SetAI / AddAI / SetContainedAI / BuilderCreateN) are
instrumented the moment they are attached, so their calls are logged in that
tick.

Fresh state per run (:func:`run_scene`): the AI and object id counters
restart at the run's bases, the reported-error log and the dispatch cache
are replaced, and every RNG is seeded with ``k1_fight._seed_every_rng``.

A test walks a scene through :func:`walk_case` (and holds a plain value
through :func:`value_case`): checked against the case's vector, or, in a
recording run (``tools/record_ai_walk_vectors.py``), recorded as it.
"""
from tests.helpers import obj_ids  # noqa: E402
import functools
import itertools
import pickle
import weakref
import zlib
from collections import Counter
from collections.abc import Sequence

import pytest

from tests.helpers import ai_fields
from tests.helpers import ship_members
from tests.helpers import vector_outcome

#: A field that does not exist (no attribute, no dict key). Not a str, so
#: no real field value can collide with it; a one-item tuple, which no
#: :func:`_norm`'d value is (every normalised sequence starts with its tag).
_ABSENT = ("<absent>",)

#: The (AI id, object id) bases of the run in progress: ids are recorded
#: as offsets from them (Stage 7c, spec §10.2), so a record does not depend
#: on how many ids the process allocated before the run started. (0, 0)
#: outside a run.
_BASES = [0, 0]


def node_key(node):
    """The key `node` has in a snapshot's ``nodes``, and the int a call-log
    `who` carries for it: its AI id as an offset from the run's base."""
    return node.GetID() - _BASES[0]


def ai_id(offset):
    """An AI id a scene fixes for a node it builds itself, as an `offset`
    from the run's AI base, so the node's key (:func:`node_key`) is the
    same in every process."""
    return _BASES[0] + offset


def _cond_key(cond):
    return cond.GetObjID() - _BASES[1]


class _Identities:
    """The current run's identity table: each unnamed object gets its
    first-seen index, so a vector sees an object swapped for another of the
    same type (Stage 7c's kept fields must keep identity, spec §4.4). Held
    by weak reference with a callback that drops the entry, so the table
    keeps nothing alive and a reused ``id()`` gets a new index."""

    def __init__(self):
        self.by_id = {}
        self.n = 0

    def token(self, v):
        key = id(v)
        held = self.by_id.get(key)
        if held is not None:
            return held[0]
        by_id = self.by_id

        def drop(ref, key=key):
            if by_id.get(key, (None, None))[1] is ref:
                del by_id[key]
        try:
            ref = weakref.ref(v, drop)
        except TypeError:
            return None                 # not weakly referenceable: type only
        k = self.n
        self.n += 1
        by_id[key] = (k, ref)
        return k


#: The identity table in use (a one-slot stack: a run, or
#: :func:`identities`, puts a fresh one in).
_IDENT = [_Identities()]


class identities:
    """``with identities():`` a fresh identity table for the block (each
    run uses its own)."""

    def __enter__(self):
        self._outer = _IDENT[0]
        _IDENT[0] = _Identities()
        return _IDENT[0]

    def __exit__(self, *exc):
        _IDENT[0] = self._outer
        return False


def _kind_name(v) -> str:
    """An object's kind as the vectors name it: its class name, except a
    rock's, which is "RockClass" -- the recorded name of the deleted shadow
    class (rock-ness is the record's flag since C runtime phase 2 Task 12;
    rocks_native.h), so the vectors keep their text."""
    import _dauntless_host as h
    return "RockClass" if h.object_is_rock(v) else type(v).__name__


def _norm(v, depth=0):
    """A value as a comparable, repr-stable tuple/scalar: floats by hex, AI
    nodes and conditions by id offset (:data:`_BASES`), ships by name, points
    by component, lists and tuples alike (one ``"tuple"`` tag), containers
    element-wise, anything else by type name and first-seen identity
    (:class:`_Identities`)."""
    if v is _ABSENT:
        return v
    # Never the value object itself: a log entry holding it would keep it
    # alive, and a scene's finaliser probes (mark) watch exactly that. A
    # subclass of int / str is named and copied (by the C slot, no Python).
    if v is None or type(v) in (bool, str):
        return v
    if type(v) is int:
        return ("int", v)
    if isinstance(v, int):
        return ("int", type(v).__name__, int.__int__(v))
    if isinstance(v, str):
        return ("str", type(v).__name__, str.__str__(v))
    if isinstance(v, float):
        return ("f", v.hex())
    if depth > 4:
        return ("deep", type(v).__name__)
    if type(v) in (list, tuple):
        # One tag for both (spec §10.2): Stage 7c reads `_ais` and
        # `_conditions` as tuples where they were lists.
        return ("tuple",) + tuple(_norm(x, depth + 1) for x in v)
    if isinstance(v, (list, tuple)):
        return (type(v).__name__,) + tuple(_norm(x, depth + 1) for x in v)
    if isinstance(v, (set, frozenset)):
        return ("set",) + tuple(sorted((_norm(x, depth + 1) for x in v),
                                       key=repr))
    if isinstance(v, dict):
        return ("dict",) + tuple(sorted(
            (repr(k), _norm(x, depth + 1)) for k, x in v.items()))
    from engine.appc.ai import ArtificialIntelligence, TGCondition
    from engine.appc.math import TGPoint3
    if isinstance(v, ArtificialIntelligence):
        return ("ai", node_key(v))
    if isinstance(v, TGCondition):
        return ("cond", _cond_key(v))
    if isinstance(v, TGPoint3):
        return ("pt", float(v.x).hex(), float(v.y).hex(), float(v.z).hex())
    get_name = getattr(type(v), "GetName", None)
    if get_name is not None:
        try:
            return ("obj", _kind_name(v), v.GetName())
        except Exception:                                   # noqa: BLE001
            pass
    k = _IDENT[0].token(v)
    return ("type", type(v).__name__) if k is None else (
        "type", type(v).__name__, k)


class _EvalWrap:
    """A recording EvalFunc. Exposes the wrapped function's ``__code__`` and
    ``__globals__`` so ``ai_driver._memoisable_evalfunc`` decides exactly as it
    would for the function itself."""

    def __init__(self, fn, record, who):
        self._fn = fn
        self._record = record
        self._who = who
        self._diff_wrapped = True

    @property
    def __code__(self):
        return self._fn.__code__

    @property
    def __globals__(self):
        return self._fn.__globals__

    def __call__(self, *args):
        return self._record("eval", self._who, self._fn, args, {})


#: Node-level entry points the driver or a re-entrant script reaches.
_NODE_METHODS = ("ForceUpdate", "Reset")
#: Script-instance hooks.
_HOOKS = ("Update", "GetNextUpdateTime", "GotFocus", "LostFocus", "Reset")


#: A scene's stand-ins for C glue the walk calls directly (Ruling OVR-1
#: slice 3): name -> fn(inst, body), run in place of the body by the
#: recorder's observer (it holds the one C observer slot), logged as the
#: retired module wrapper logged the scene's patch of the name.
_STAND_INS = {}


def select_stand_in(mp, fn):
    """A scene's ``fn(inst, body)`` in place of
    ``_ensure_select_target_initialized``'s C body during a recording run
    (``body(inst)`` runs the body); removed with `mp`. Outside a run, use
    ``tests.helpers.glue_observers.observe_select``."""
    mp.setitem(_STAND_INS, "_ensure_select_target_initialized", fn)


def clear_ai_stand_in(mp, ship, fn):
    """A scene's ``fn(body, *args)`` in place of `ship`'s C ClearAI as the
    roster's root end calls it (Ruling OVR-1 slice 4g: ShipClass's C
    function, never an instance attribute) during a recording run
    (``body(*args)`` runs the C body); logged as ``ship.ClearAI`` as the
    instance wrapper logged the scene's patch; removed with `mp`."""
    mp.setitem(_STAND_INS, ("ClearAI", id(ship)), (ship, fn))


def sync_stand_in(mp, fn):
    """A scene's ``fn(inst, body)`` in place of the FireScript target-
    subsystem sync's C body (``_sync_fire_script_target_subsystem``)
    during a recording run, as :func:`select_stand_in`; removed with `mp`.
    Outside a run, use ``tests.helpers.glue_observers.observe_sync``."""
    mp.setitem(_STAND_INS, "_sync_fire_script_target_subsystem", fn)


def glue_gate(name, args):
    """Would the native walk call the glue function `name` with `args`?
    Mirrors the C gate (aitree.cc select_target_impl / preprocess_step_impl): the callee's own
    early-out statements. Any other name: always."""
    if name == "_ensure_select_target_initialized":
        return not getattr(args[0], "_dauntless_codeaiset_done", False)
    if name == "_sync_fire_script_target_subsystem":
        inst = args[0]
        return bool(hasattr(inst, "lWeapons")
                    and "idTargetedSubsystem" in getattr(inst, "__dict__", {}))
    return True


class _Recorder:
    def __init__(self, mp, scene):
        self.mp = mp
        self.scene = scene
        self.log = []
        self.ticks = []                 # [(log_slice, snapshot)]
        self._seen_modules = set()

    # ── the call log ─────────────────────────────────────────────────────────
    def _record(self, name, who, fn, args, kwargs):
        return self._record_normed(name, _norm(who), fn, args, kwargs)

    def _record_normed(self, name, nwho, fn, args, kwargs):
        """:meth:`_record` with `who` already normalised (:func:`_norm`)."""
        self.log.append(("call", name, nwho, _norm(args), _norm(kwargs)))
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:                         # noqa: BLE001
            self.log.append(("raise", name, nwho, type(exc).__name__))
            raise
        self.log.append(("ret", name, nwho, _norm(result)))
        return result

    def _wrapper(self, name, who, fn, after=None, gate=None):
        """`fn` wrapped to log its call as `name`. With a `gate`, a call for
        which ``gate(args)`` is false at entry calls through unlogged (a
        call only one walker makes; Stage 5a)."""
        record = self._record

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            if gate is not None and not gate(args):
                result = fn(*args, **kwargs)
                if after is not None:
                    after(args)
                return result
            result = record(name, who, fn, args, kwargs)
            if after is not None:
                after(args)
            return result
        wrapped._diff_wrapped = True
        return wrapped

    def _instrument_new(self, args):
        """After SetAI / AddAI / SetContainedAI: instrument the subtree that
        was just attached, so its calls are logged in the tick it appears."""
        from engine.appc.ai import ArtificialIntelligence
        if args and isinstance(args[0], ArtificialIntelligence):
            for n in self.nodes(args[0]):
                self._instrument_node(n)
        for ship, root in self.roots():
            self._wrap_root(ship, root)

    def _wrap_root(self, ship, root):
        """The walk marker (Stage 5a Task 1; Stage 5c plan P6): wrap
        ``GetShip`` on `ship`'s current root to carry ``("mark",
        "root.walk", <ship>)``: the walk observer (:meth:`_observe`) logs
        that mark for a node carrying this wrapper, once per root walk of
        the ship's tree (a call of the wrapper itself logs it too, as the
        retired oracle's call did). The ship is held weakly, so
        the wrapper adds no reference to it (a lifetime scene watches when
        objects are released)."""
        own = getattr(root, "__dict__", None)
        if own is None or getattr(own.get("GetShip"), "_diff_wrapped", False):
            return
        fn = getattr(root, "GetShip", None)
        if fn is None or not callable(fn):
            return
        ship_ref = weakref.ref(ship)
        log = self.log

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            log.append(("mark", "root.walk", _norm(ship_ref())))
            return fn(*args, **kwargs)
        wrapped._diff_wrapped = True
        wrapped._diff_ship = ship_ref
        root.GetShip = wrapped

    def _observe(self, node):
        """The walk observer (``aitree_set_walk_observer``, Stage 5c plan
        P6): called at each node dispatch; logs the walk mark for a node
        whose GetShip carries :meth:`_wrap_root`'s wrapper."""
        wrapped = getattr(node, "__dict__", {}).get("GetShip")
        if getattr(wrapped, "_diff_wrapped", False):
            self.log.append(("mark", "root.walk", _norm(wrapped._diff_ship())))

    def _wrap_attr(self, obj, attr, name, who, after=None, gate=None):
        """Wrap ``obj.attr`` at instance level if the object really has it
        (statically: a data-bag's ``__getattr__`` lambdas are not wrapped)."""
        import inspect
        try:
            current = inspect.getattr_static(obj, attr)
        except AttributeError:
            return
        own = getattr(obj, "__dict__", None)
        if own is not None and getattr(own.get(attr), "_diff_wrapped", False):
            return
        try:
            fn = getattr(obj, attr)
            if not callable(fn):
                return
            setattr(obj, attr, self._wrapper(name, who, fn, after, gate))
        except (AttributeError, TypeError):
            return

    # ── instrumenting the trees ──────────────────────────────────────────────
    @staticmethod
    def children(node):
        """`node`'s children, read through the attributes (a Stage 7c owned
        field has no ``__dict__`` entry): only AI nodes."""
        from engine.appc.ai import ArtificialIntelligence
        out = []
        ais = _attr(node, "_ais")
        if ais is not _ABSENT and ais is not None:
            for c in ais:
                out.append(c[1] if isinstance(c, tuple) else c)
        c = _attr(node, "_contained_ai")
        if c is not _ABSENT:
            out.append(c)
        return [c for c in out if isinstance(c, ArtificialIntelligence)]

    def nodes(self, root):
        seen, order, stack = set(), [], [root]
        while stack:
            n = stack.pop()
            if id(n) in seen:
                continue
            seen.add(id(n))
            order.append(n)
            stack.extend(reversed(self.children(n)))
        return order

    def roots(self):
        out = []
        for ship in self.scene.ships() + self.scene.extra_ships:
            ai = ship.GetAI() if hasattr(ship, "GetAI") else None
            if ai is not None:
                out.append((ship, ai))
        return out

    def instrument(self):
        for ship, root in self.roots():
            for attr in ("ClearAI", "SetAI"):
                self._wrap_attr(ship, attr, "ship." + attr,
                                ("ship", ship.GetName()),
                                self._instrument_new if attr == "SetAI" else None)
            self._wrap_root(ship, root)
            for node in self.nodes(root):
                self._instrument_node(node)

    def _instrument_node(self, node):
        who = node_key(node)
        for m in _NODE_METHODS:
            self._wrap_attr(node, m, "node." + m, who)
        for m in ("AddAI", "SetContainedAI"):
            self._wrap_attr(node, m, "node." + m, who, self._instrument_new)
        d = node.__dict__
        from engine.appc.ai import PlainAI
        if isinstance(node, PlainAI):
            # Logged only while `_script_instance` is None: the one case the
            # native walk still calls it (Stage 5a Task 2). The node is held
            # weakly (a lifetime scene watches when objects are released).
            node_ref = weakref.ref(node)

            def no_instance(_args, node_ref=node_ref):
                n = node_ref()
                return n is not None and n._script_instance is None
            self._wrap_attr(node, "GetScriptInstance", "GetScriptInstance",
                            who, gate=no_instance)
        pre_method = _attr(node, "_preprocessing_method")
        if pre_method is _ABSENT or not pre_method:
            pre_method = ""
        for inst, extra in ((_attr(node, "_script_instance"), ()),
                            (_attr(node, "_preprocessing_instance"),
                             (pre_method,))):
            if inst is None or inst is _ABSENT:
                continue
            skip = self._walk_kind_methods(inst)
            for h in _HOOKS + tuple(m for m in extra if m):
                if h in skip:
                    continue
                self._wrap_attr(inst, h, "script." + h, who)
        fn = _attr(node, "_evaluation_function")
        if fn is not None and fn is not _ABSENT and not getattr(
                fn, "_diff_wrapped", False):
            ai_fields.put(node, "_evaluation_function",
                          _EvalWrap(fn, self._record, who))
        conds = _attr(node, "_conditions")
        for cond in (() if conds is _ABSENT else conds or ()):
            cwho = ("cond", _cond_key(cond))
            # A condition's SetActive / SetInactive are not wrapped (Stage
            # 9+10 Task B1): the native edge runs their stock bodies itself,
            # and the stored vectors' lines for them are filtered
            # (FILTERED_NAMES).
            ci = _attr(cond, "_instance")
            if ci is not None and ci is not _ABSENT:
                for m in ("Activate", "Deactivate"):
                    self._wrap_attr(ci, m, "cond." + m, cwho)
        mod_name = d.get("_module_name")
        if mod_name and "_blocks" in d:
            self._instrument_builder_module(node, mod_name)

    def _walk_kind_methods(self, inst):
        """The methods not to wrap on a preprocessing instance of one of our
        kinds the native walk runs itself (Stage 5a Task 5): an instance
        wrapper would SHADOW them and send the native walk back to calling
        our Python wrappers. ``Update`` and ``GetNextUpdateTime`` on a
        ``ManagePower`` (compared by effect: the node's
        ``_last_preprocess_status`` and ``_next_update_time``) or on a phased
        avoidance instance, whose SDK ``Update`` is wrapped at CLASS level
        instead (:meth:`_wrap_avoid_base`), so the SDK call is logged."""
        tp = type(inst)
        if getattr(tp, "_dauntless_walk_kind", None) == "manage_power":
            return ("Update", "GetNextUpdateTime")
        base = getattr(tp, "_dauntless_avoid_base", None)
        if base is not None:
            self._wrap_avoid_base(base)
            return ("Update", "GetNextUpdateTime")
        return ()

    def _wrap_avoid_base(self, base):
        """Wrap the SDK class's ``Update`` once per run, logged as
        ``"sdk.<class>.Update"`` with `who` = the instance's ``pCodeAI``
        (the native walk looks it up on the base at call time)."""
        if getattr(base.__dict__.get("Update"), "_diff_wrapped", False):
            return
        fn = base.Update
        name = "sdk.%s.Update" % base.__name__
        record = self._record_normed

        @functools.wraps(fn)
        def wrapped(self_, *args, **kwargs):
            own = getattr(self_, "__dict__", {})
            return record(name, _norm(own.get("pCodeAI")), fn,
                          (self_,) + args, kwargs)
        wrapped._diff_wrapped = True
        self.mp.setattr(base, "Update", wrapped)

    def _instrument_builder_module(self, node, mod_name):
        import sys
        mod = sys.modules.get(mod_name)
        if mod is None:
            return
        for func_name in node._blocks.values():
            if not isinstance(func_name, str):
                continue
            fn = getattr(mod, func_name, None)
            if fn is None or getattr(fn, "_diff_wrapped", False):
                continue
            self.mp.setattr(mod, func_name, self._builder_wrapper(
                "builder." + func_name, node_key(node), fn))

    def _builder_wrapper(self, name, who, fn):
        """A BuilderCreateN wrapper that also instruments the subtree it
        returns, so the nodes built on a tick are recorded on that same tick
        (they are walked in it)."""
        from engine.appc.ai import ArtificialIntelligence
        inner = self._wrapper(name, who, fn)

        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            result = inner(*args, **kwargs)
            if isinstance(result, ArtificialIntelligence):
                for n in self.nodes(result):
                    self._instrument_node(n)
            return result
        wrapped._diff_wrapped = True
        return wrapped

    def install_glue(self):
        """Wrap the module-level callables the driver reaches. Done once,
        before the first tick, so a native walker that resolves them through
        the module sees the wrappers."""
        from engine.appc import ai_driver
        mp = self.mp

        # ship_death._out_of_action is not wrapped: since Stage 5a Task 1 the
        # native walk decides the fact in C and never calls it, so it is
        # held by its effect: which nodes ran (their calls and states), and
        # `root.walk`, the walk marker (_wrap_root).
        import _dauntless_host
        record = self._record

        # _sync_fire_script_target_subsystem: the C observer (OVR-1 slice
        # 3e), called in place of the body by the walk and every Python
        # caller; logged as the gated module wrapper did (a call the C gate
        # would have refused calls through unlogged).
        def observe_sync(inst, body):
            stand = _STAND_INS.get("_sync_fire_script_target_subsystem")
            run = body if stand is None else (lambda i: stand(i, body))
            if not glue_gate("_sync_fire_script_target_subsystem", (inst,)):
                return run(inst)
            return record("_sync_fire_script_target_subsystem", None, run,
                          (inst,), {})
        _dauntless_host.fire_sync_set_observer(observe_sync)
        # fire_ai_done: the C observer (Ruling OVR-5), called in place of
        # the body by every caller; logged as the module wrapper did. Run
        # clears it (run_scene's finally).

        def observe_ai_done(ship, ai, body):
            return record("fire_ai_done", ai, body, (ship, ai), {})
        _dauntless_host.ai_set_fire_ai_done_observer(observe_ai_done)

        # _ensure_select_target_initialized: the C observer (OVR-1 slice 3),
        # called in place of the body by the walk's gate and every Python
        # caller; logged as the gated module wrapper did (a call the C gate
        # would have refused calls through unlogged).
        def observe_select(inst, body):
            stand = _STAND_INS.get("_ensure_select_target_initialized")
            run = body if stand is None else (lambda i: stand(i, body))
            if not glue_gate("_ensure_select_target_initialized", (inst,)):
                return run(inst)
            return record("_ensure_select_target_initialized", None, run,
                          (inst,), {})
        _dauntless_host.ai_set_ensure_select_observer(observe_select)

        # The SDK's `self.pCodeAI.GetShip()` as native code makes it (OVR-1
        # slice 3e): the C observer, called in place of the C GetShip; a
        # root carrying the walk marker (_wrap_root) logs the mark, as the
        # wrapper did when native code called it by attribute.
        def observe_get_ship(node, body):
            self._observe(node)
            return body(node)
        _dauntless_host.ai_set_get_ship_observer(observe_get_ship)

        # A ship's ClearAI as native code calls it (the roster's root end
        # calls ShipClass's C ClearAI, Ruling OVR-1 slice 4g): the TEST-ONLY
        # App-call observer (method_table.h) logs it as the instance wrapper
        # (instrument) logs a Python caller's, a scene's stand-in
        # (clear_ai_stand_in) in place of the body. So is a PlainAI's
        # GetScriptInstance as the walk calls it (its C function,
        # checkpoint A sweep A8c-4 M13): on an instrumented node, while its
        # `_script_instance` is None (the wrapper's gate), under the
        # wrapper's name and key. Every other native App call runs its body
        # unlogged. Run clears it (run_scene's finally).
        def observe_call(obj, name, args, body):
            if name == "GetScriptInstance":
                own = getattr(obj, "__dict__", None)
                wrapped = own is not None and getattr(
                    own.get("GetScriptInstance"), "_diff_wrapped", False)
                if wrapped and obj._script_instance is None:
                    return record("GetScriptInstance", node_key(obj),
                                  lambda *a: body(obj, *a), tuple(args), {})
                return body(obj, *args)
            if name != "ClearAI":
                return body(obj, *args)

            def run(*a):
                return body(obj, *a)
            got = _STAND_INS.get(("ClearAI", id(obj)))
            if got is not None and got[0] is obj:
                stand, inner = got[1], run

                def run(*a):
                    return stand(inner, *a)
            return record("ship.ClearAI", ("ship", obj.GetName()), run,
                          tuple(args), {})
        _dauntless_host.method_table_set_call_observer(observe_call)

        # Stage 5a Task 4: the walk reports a script step's Exception
        # through this module global. Logged as (type name, message), never
        # the traceback (a script raised from C, a wrong-arity call, has
        # none).
        report = ai_driver._report_script_error

        def report_wrapped(ai, exc_type, exc, tb):
            return self._record_normed(
                "_report_script_error", _norm(ai),
                lambda *_a: report(ai, exc_type, exc, tb),
                (exc_type.__name__, str(exc)), {})
        report_wrapped._diff_wrapped = True
        mp.setattr(ai_driver, "_report_script_error", report_wrapped)

    # ── the state ────────────────────────────────────────────────────────────
    _NODE_FIELDS = (
        "_status", "_has_focus", "_got_focus_called", "_next_update_time",
        "_last_preprocess_status", "_is_active_in_tree", "_interruptable",
        "_paused", "_current_index", "_loops_remaining", "_current_child",
        "_untried", "_last_script_error", "_activated", "_activation_failed",
        "_activation_error", "_contained_ai", "_ais", "_focused_preprocessors",
        "_active_nodes", "_done_event_fired", "_ship", "_skip_dormant",
        "_preprocessing_instance", "_preprocessing_method",
        "_evaluation_function", "_conditions")
    # Stage 7c's AI node fields (spec §2, rows 10-26): read through the
    # attribute since Task 1, BEFORE 7c made them owned (spec §9 trap 3), so
    # the vectors recorded then see them now (owned since Task 3). A
    # class's descriptor object itself reads `_ABSENT` (_attr).
    STAGE7C_NODE_FIELDS = frozenset((
        "_ship", "_interruptable", "_ais", "_skip_dormant", "_current_child",
        "_contained_ai", "_preprocessing_instance", "_preprocessing_method",
        "_evaluation_function", "_conditions", "_activated",
        "_activation_failed"))
    # The fields a node's mirror row OWNS (Stage 5c Task 2; a root's lists
    # since Task 8, R10; Stage 7c's since 7c Task 3): read through the
    # attribute (an unset list raises AttributeError: `_ABSENT`).
    # `_done_event_fired` since Stage 9+10 Task B4 (absent until set: an
    # unset one reads `_ABSENT`, as its missing __dict__ key did).
    _OWNED_NODE_FIELDS = frozenset((
        "_status", "_has_focus", "_got_focus_called", "_next_update_time",
        "_last_preprocess_status", "_is_active_in_tree", "_current_index",
        "_loops_remaining", "_focused_preprocessors",
        "_active_nodes", "_done_event_fired")) | STAGE7C_NODE_FIELDS
    #: Read through the attribute; every other node field is read from the
    #: __dict__, which is its truth, so a missing key reads `_ABSENT` rather
    #: than a class attribute.
    _ATTR_NODE_FIELDS = _OWNED_NODE_FIELDS
    #: Fields the vectors read from the instance dict that are record
    #: members since C runtime phase 2 Task 17 (their recorded values are
    #: the dict's; `_attr` reads the member).
    _MEMBER_DICT_FIELDS = frozenset(("_paused", "_untried"))
    #: Stage 7c's ship control inputs (spec §2, rows 1-9), read through the
    #: attribute into each ship row's ``fields``.
    STAGE7C_SHIP_FIELDS = (
        "_target", "_target_subsystem", "_use_target_offset",
        "_manual_target_offset", "_speed_setpoint", "_turn_goal",
        "_stationary", "_insystem_warp_transit", "_alert_level")
    #: The five truth fields (spec §4.5): stored as ``bool`` (spec §10.2).
    #: `_stationary` and `_alert_level` are NOT coerced: _norm'd, so an int
    #: read turning into a bool shows (spec §2 row 6).
    TRUTH_FIELDS = frozenset((
        "_use_target_offset", "_interruptable", "_skip_dormant",
        "_activated", "_activation_failed"))

    def snapshot(self):
        from engine.appc import ai_driver

        def _walk_due_of(ship):
            # The owned attribute (Stage 3c Task 9); NaN is the row's unset.
            due = ship_members.get(ship, "_ai_next_walk_due", _ABSENT)
            return _ABSENT if due != due else due
        ships = {}
        for ship in self.scene.ships() + self.scene.extra_ships:
            ai = ship.GetAI() if hasattr(ship, "GetAI") else None
            row = {"ai": _norm(ai),
                   "walk_due": _norm(_walk_due_of(ship)),
                   "fields": {f: self._field(ship, f)
                              for f in self.STAGE7C_SHIP_FIELDS}}
            nodes = {}
            if ai is not None:
                for node in self.nodes(ai):
                    d = node.__dict__
                    # An owned field through the attribute, not the dict:
                    # since Stage 5c the walk's scheduling scalars live in
                    # the node's mirror row (owned descriptors), so a dict
                    # read would see `_ABSENT` and agree with the vector
                    # vacuously (spec risk 1;
                    # tests/unit/test_ai_node_owned_fields.py pins it), and
                    # Stage 7c's fields join them (_ATTR_NODE_FIELDS).
                    attr = self._ATTR_NODE_FIELDS
                    # `_paused` and `_untried` are record members since C
                    # runtime phase 2 Task 17 (read as `_attr` reads them:
                    # the same values the dict held).
                    state = {f: (self._field(node, f) if f in attr
                                 else _norm(_attr(node, f)) if f in
                                 self._MEMBER_DICT_FIELDS
                                 else _norm(d.get(f, _ABSENT)))
                             for f in self._NODE_FIELDS}
                    conds = _attr(node, "_conditions")
                    if conds is not _ABSENT and conds is not None:
                        # Each condition's TGCondition `_status`, by
                        # attribute, as an int (spec §10.2).
                        state["_condition_status"] = tuple(
                            _status_value(_attr(c, "_status"))
                            for c in conds)
                    # The memo is a view of the node's row (Stage 5c Task
                    # 4, spec R8): read through the attribute, as the
                    # owned fields are (a dict read sees nothing).
                    cache = _attr(node, "_evalfn_cache")
                    if cache is _ABSENT:
                        cache = None
                    state["_evalfn_cache"] = _ABSENT if cache is None else (
                        cache[0] is _attr(node, "_evaluation_function"),
                        _norm(cache[1]), _norm(cache[2]))
                    state["type"] = type(node).__name__
                    nodes[node_key(node)] = state
            row["nodes"] = nodes
            ships[repr(_norm(ship))] = row
        return {"ships": ships,
                "focus_depth": _focus_depth(),
                "errors": sorted((k[0] - _BASES[0],) + tuple(k[1:])
                                 for k in ai_driver._reported_script_errors)}

    def _field(self, obj, name):
        """`obj.<name>` in the canonical form (spec §10.2): a truth field as
        ``bool``, anything else :func:`_norm`'d. A ship's in-system warp
        flight is native since C runtime phase 2 Task 15 (no attribute): the
        state probe's read, the live flight or None, as the deleted
        descriptor read."""
        if name == "_insystem_warp_transit":
            from tests.helpers import state_probe
            v = state_probe.read(obj, name, _ABSENT)
        else:
            v = _attr(obj, name)
        if v is _ABSENT:
            return v
        if name in self.TRUTH_FIELDS:
            return bool(v)
        return _norm(v)


def _attr(obj, name):
    """``obj.<name>`` in the form the vectors recorded: an AI node's or
    condition's MEMBER through the native field read (C runtime phase 2
    Task 17: a native object's member has no Python attribute;
    `_dauntless_host.ai_node_field`, TEST ONLY), an unset member (a root
    list never written, `_done_event_fired` absent) `_ABSENT`; any other
    name the attribute, or `_ABSENT` when it raises AttributeError or reads
    the class's own descriptor object (a mirrored descriptor defines no
    ``__get__``: with no ``__dict__`` entry the lookup returns the
    descriptor itself)."""
    try:
        return ai_fields.get(obj, name)
    except ai_fields.NotAMember:
        pass
    except AttributeError:
        return _ABSENT
    v = ship_members.get(obj, name, _ABSENT)
    if v is not _ABSENT and v is getattr(type(obj), name, _ABSENT) and (
            hasattr(type(v), "__set__")):
        return _ABSENT
    return v


def _status_value(v):
    """A TGCondition's status in the canonical form (spec §10.2; Stage 7c
    stores ``int(value)``, so a bool reads 1): an int (a bool or an integral
    float included) as an exact int; anything else _norm'd."""
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer()):
        return int(v)
    return _norm(v)


def recorder_for(scene):
    """A :class:`_Recorder` over a built `scene` (a :class:`Scene`), outside
    any run: for a test of the harness itself (its snapshot reads, Stage 5c
    risk 1). Nothing is instrumented."""
    return _Recorder(None, scene)


def _pack(snap):
    """A tick's snapshot as compressed pickle bytes. Kept as live dicts, a
    600-tick fight's snapshots (every ship's whole AI tree, per tick) cost
    ~0.5 GB per run. A snapshot holds only _norm values (tuples and
    scalars), so it pickles."""
    return zlib.compress(pickle.dumps(snap, pickle.HIGHEST_PROTOCOL), 1)


def _unpack(blob):
    return pickle.loads(zlib.decompress(blob))


class _Ticks(Sequence):
    """``Record.ticks``: ``(log, snapshot)`` per tick, the snapshot unpacked
    only when that tick is read (see _pack), so a reader holds one at a time.
    Every access unpacks a fresh copy."""

    def __init__(self, packed):
        self._packed = packed

    def __len__(self):
        return len(self._packed)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [(log, _unpack(blob)) for log, blob in self._packed[i]]
        log, blob = self._packed[i]
        return log, _unpack(blob)


class Record:
    """What one run saw: per tick, the call-log slice and the state, and
    how often each native walker entry point ran (``entries``, see
    :func:`run_scene`).
    ``ticks`` reads as ``[(log, snapshot), ...]``; the snapshots are held
    packed (``packed``: ``[(log, bytes), ...]``, see _pack)."""

    def __init__(self, packed, entries=None):
        self.packed = packed
        self.ticks = _Ticks(packed)
        self.entries = entries or {"native": 0}

    def calls(self):
        """Counter of ``("call", name)`` entries over the whole run."""
        c = Counter()
        for log, _blob in self.packed:
            for e in log:
                if e[0] == "call":
                    c[e[1]] += 1
        return c

    def log(self):
        return [e for log, _blob in self.packed for e in log]


def is_walk_of(entry, ship_name):
    """Whether log `entry` is the walk marker of ship `ship_name`: the
    ``("mark", "root.walk", ("obj", <type>, ship_name))`` entry each root
    walk of its tree logs (:meth:`_Recorder._wrap_root`, natively
    :meth:`_Recorder._observe`; Stage 5c plan P6)."""
    who = entry[2] if len(entry) > 2 else None
    return (entry[:2] == ("mark", "root.walk") and isinstance(who, tuple)
            and len(who) == 3 and who[0] == "obj" and who[2] == ship_name)


def walked_ticks(rec, ship_name):
    """Ticks in which ship `ship_name`'s tree was walked: its log has the
    ship's ``root.walk`` mark (:func:`is_walk_of`)."""
    return [t for t, (log, _blob) in enumerate(rec.packed)
            if any(is_walk_of(e, ship_name) for e in log)]


class Scene:
    """What a scene factory returns (see the tests for the synthetic ones).

    ``ships()`` the current roster; ``step(i)`` runs tick ``i`` (default:
    ``tick_all_ai`` at game time ``(i + 1) / 60``)."""

    def __init__(self, ships, step=None, extra_ships=()):
        self._ships = ships
        self._step = step
        #: Ships outside the walked roster whose trees the scene ticks itself
        #: (a nested walk); instrumented and snapshotted like the roster.
        self.extra_ships = list(extra_ships)

    def ships(self):
        s = self._ships
        return list(s() if callable(s) else s)

    def step(self, i):
        if self._step is not None:
            return self._step(i)
        from engine.appc import ai_driver
        ai_driver.tick_all_ai((i + 1) / 60.0)


def synthetic_scene(mp, ships, step=None, extra_ships=()):
    """A :class:`Scene` over hand-built `ships`. The roster reads the real
    sets (through the set index, Stage 3c Task 10), so: when no ship is in
    a set yet, one set holding exactly `ships`, in order, becomes the whole
    of ``App.g_kSetManager._sets`` (for the run); when
    each is already in a registered set (a scene that built its own world),
    the sets are left as they are and the roster is everything they hold."""
    import App
    from tests.helpers.ai_rows import roster_sets
    roster = list(ships)
    registered = list(App.g_kSetManager._sets.values())
    held = [any(s is ship for p in registered
                for s in getattr(p, "_objects", {}).values())
            for ship in roster]
    if not any(held):
        roster_sets(mp, [("AIWalkDiff", roster)])
    elif not all(held):
        raise ValueError("synthetic_scene: some ships are in a set, some not")
    return Scene(roster, step, extra_ships=extra_ships)


def _bases():
    from engine.appc.ai import ArtificialIntelligence
    from engine.core import ids
    return ArtificialIntelligence._next_id, obj_ids.take()


def _fresh_state(mp, base_ai, base_obj):
    import _dauntless_host
    from engine.appc import ai_driver
    from engine.appc.ai import ArtificialIntelligence
    from engine.core import ids
    ArtificialIntelligence._next_id = base_ai
    mp.setattr(obj_ids.COUNTER, "next", base_obj)
    ai_driver.reset_script_error_log()
    mp.setattr(ai_driver, "_DISPATCH_BY_TYPE", {})
    _dauntless_host.aitree_walk_min_due_reset()
    from tests.helpers import k1_fight
    k1_fight._seed_every_rng(0)


#: The recorder of the run in progress (a one-slot stack; empty between
#: runs).
_ACTIVE = []


def current():
    """The current run's recorder (an opaque owner token), or None."""
    return _ACTIVE[-1] if _ACTIVE else None


def mark(owner, *entry):
    """Append ``("mark", *entry)`` to the call log of `owner` (a token from
    :func:`current`, taken when the scene built the object) while that run
    is still the one in progress. For a scene's own probes, such as a
    ``__del__``: an object of one run finalised later (by the cyclic
    collector, during another run) is dropped, not misfiled."""
    if _ACTIVE and _ACTIVE[-1] is owner:
        owner.log.append(("mark",) + entry)


def _focus_depth():
    """The walk depth: the native walk state's counter."""
    import _dauntless_host
    return _dauntless_host.aitree_focus_depth()


def release_walk_state():
    """Drop the walk state as the roster's return does (5a spec §2 item 6):
    ``aitree_release_walk_state()``. False, dropping nothing, inside a
    walk; else whether it dropped something."""
    import _dauntless_host
    return _dauntless_host.aitree_release_walk_state()


def _native_roster_count():
    """How many times the native roster (``aitree_tick_all``) has started, in
    this process. Read around a run to prove the native roster ran."""
    import _dauntless_host
    return _dauntless_host.aitree_roster_count()


def _native_conditional_counts():
    """(native condition-evaluation entries, TGCondition ``_status`` reads)
    in this process (``aitree_conditional_counts``). Read around a run to
    prove the native condition evaluation ran."""
    import _dauntless_host
    return tuple(_dauntless_host.aitree_conditional_counts())


def _native_walk_counts():
    """(native walks started, (native runs of each stock handler kind, in
    aitree_walk_counts' order: plain, priority list, sequence, random,
    conditional, preprocessing, builder)) in this process
    (``aitree_walk_counts``). Read around a run to prove the native walk
    ran."""
    import _dauntless_host
    ticks, *kinds = _dauntless_host.aitree_walk_counts()
    return ticks, tuple(kinds)


def _native_reconcile_counts():
    """(native runs of _reconcile_focus, _flush_pending_got_focus and
    _reconcile_active, then native SetActive / SetInactive edge tests on an
    ArtificialIntelligence that found no edge) in this process
    (``aitree_reconcile_counts``). Read around a run to prove the native
    reconciliation ran."""
    import _dauntless_host
    return tuple(_dauntless_host.aitree_reconcile_counts())


def run_scene(scene, ticks, bases=None):
    """Run `scene` (a factory ``scene(mp)`` taking the run's MonkeyPatch and
    returning a :class:`Scene`; called once, after the fresh state is set)
    for `ticks` ticks under the native walk, recording it: returns its
    :class:`Record`. `bases` is the (AI id, object id) pair the run starts
    its counters from (default: where the process is now).

    ``entries`` on the record: ``native`` (entries into
    ``ai_driver.tick_all_ai``), ``native_roster`` (native rosters started),
    ``native_s2`` (native condition evaluations), ``native_walk`` (native
    walks started), ``native_handlers`` (per stock handler kind, in
    ``aitree_walk_counts``' order), ``native_reconcile`` (native runs of
    _reconcile_focus, _flush_pending_got_focus, _reconcile_active) and
    ``activation_skips`` (native SetActive / SetInactive edge tests on an
    ArtificialIntelligence that found no edge)."""
    from engine.appc import ai_driver
    from engine.appc.ai import ArtificialIntelligence
    from engine.core import ids
    import _dauntless_host
    outer_bases = list(_BASES)
    outer_ident = _IDENT[0]
    _IDENT[0] = _Identities()
    with pytest.MonkeyPatch.context() as mp:
        base_ai, base_obj = bases or _bases()
        _BASES[:] = [base_ai, base_obj]
        _fresh_state(mp, base_ai, base_obj)
        entries = {"native": 0, "native_roster": 0, "native_s2": 0,
                   "native_walk": 0, "native_handlers": (0,) * 7,
                   "native_reconcile": (0, 0, 0), "activation_skips": 0}
        roster_before = _native_roster_count()
        s2_before = _native_conditional_counts()
        s4_before = _native_walk_counts()
        s3_before = _native_reconcile_counts()

        # "native" counts entries into the roster through tick_all_ai (the
        # forwarder to aitree_tick_all); the native roster itself is
        # counted natively, so a stand-in for it shows as an entry that
        # never started one.
        def counted_entry(game_time, _orig=ai_driver.tick_all_ai):
            entries["native"] += 1
            return _orig(game_time)
        mp.setattr(ai_driver, "tick_all_ai", counted_entry)
        rec = _Recorder(mp, None)
        out = []
        _ACTIVE.append(rec)
        _dauntless_host.aitree_set_walk_observer(rec._observe)
        try:
            built = scene(mp)
            # A scene's build may clear every TEST-ONLY seam between arms
            # (headless_mission.clear_in_flight: k1_fight's _Scene; Ruling
            # CPA-3 D4), the walk observer among them: armed again for the
            # ticks, which are all that is recorded.
            _dauntless_host.aitree_set_walk_observer(rec._observe)
            rec.scene = built
            rec.install_glue()
            for i in range(ticks):
                rec.instrument()
                start = len(rec.log)
                try:
                    built.step(i)
                except Exception as exc:                     # noqa: BLE001
                    rec.log.append(("escaped", type(exc).__name__, str(exc)))
                out.append((rec.log[start:], _pack(rec.snapshot())))
        finally:
            _ACTIVE.remove(rec)
            _dauntless_host.aitree_set_walk_observer(None)
            _dauntless_host.ai_set_fire_ai_done_observer(None)
            _dauntless_host.ai_set_ensure_select_observer(None)
            _dauntless_host.ai_set_get_ship_observer(None)
            _dauntless_host.fire_sync_set_observer(None)
            _dauntless_host.method_table_set_call_observer(None)
            entries["native_roster"] = _native_roster_count() - roster_before
            s2_after = _native_conditional_counts()
            entries["native_s2"] = s2_after[0] - s2_before[0]
            s4_after = _native_walk_counts()
            entries["native_walk"] = s4_after[0] - s4_before[0]
            entries["native_handlers"] = tuple(
                a - b for a, b in zip(s4_after[1], s4_before[1]))
            s3 = tuple(a - b for a, b in zip(_native_reconcile_counts(),
                                             s3_before))
            entries["native_reconcile"] = s3[:3]
            entries["activation_skips"] = s3[3]
            top_obj = obj_ids.take()
            top_ai = ArtificialIntelligence._next_id
            mp.undo()
            # The walk state a scene's own direct root walk left does not
            # outlive its run.
            _dauntless_host.aitree_release_walk_state()
            ArtificialIntelligence._next_id = top_ai
            obj_ids.COUNTER.next = top_obj + 1
            _BASES[:] = outer_bases
            _IDENT[0] = outer_ident
        return Record(out, entries)



# ── the vectors (Stage 7c Task 1, spec §10.2) ───────────────────────────────
#
# One file per case, ``tests/fixtures/ai_walk_vectors/<group>/<name>.json.gz``:
# per tick the normalised call log and the snapshot, plus the native-entry
# invariants. Op counts are not stored: Stage 7c removes bridge ops.

FORMAT = 1

#: The launch cases' module (they boot the k1 fight): their group.
LAUNCH_GROUP = "test_ai_walk_vectors_launch"

#: The environment variable naming the directory a recording run writes
#: into (``tools/record_ai_walk_vectors.py``); unset, nothing is written.
RECORD_ENV = "DAUNTLESS_AI_WALK_VECTORS_RECORD"


def vector_root():
    """``tests/fixtures/ai_walk_vectors`` in this checkout."""
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / "fixtures" / "ai_walk_vectors"


def case_base(nodeid=None):
    """The case a pytest test's vector is named by: ``<group>/<test name>``,
    the group being the test module's stem (the name URL-quoted, so a
    parameter's ``/`` stays one file). `nodeid` defaults to the running
    test (``PYTEST_CURRENT_TEST``)."""
    import os
    from urllib.parse import quote
    if nodeid is None:
        nodeid = os.environ["PYTEST_CURRENT_TEST"]
    if nodeid.endswith(")") and " (" in nodeid:
        nodeid = nodeid.rsplit(" (", 1)[0]
    path, name = nodeid.split("::", 1)
    stem = path.rsplit("/", 1)[-1]
    if stem.endswith(".py"):
        stem = stem[:-3]
    return stem + "/" + quote(name, safe="[]-_.,=+")


#: The running test's node id and how many cases it has named so far.
_CASE_COUNTER = {"nodeid": None, "n": 0}


def next_case():
    """The running test's next case name: its :func:`case_base`, then
    ``#1``, ``#2``, ... for a second, third, ... walk in the same test."""
    import os
    nodeid = os.environ["PYTEST_CURRENT_TEST"]
    if _CASE_COUNTER["nodeid"] != nodeid:
        _CASE_COUNTER.update(nodeid=nodeid, n=0)
    n = _CASE_COUNTER["n"]
    _CASE_COUNTER["n"] = n + 1
    base = case_base(nodeid)
    return base if n == 0 else "%s#%d" % (base, n)


def case_path(case, root=None):
    group, name = case.split("/", 1)
    return (root or vector_root()) / group / (name + ".json.gz")


def canon(value):
    """`value` as it reads back from a vector: through JSON (tuples become
    lists, int keys strings)."""
    import json
    return json.loads(json.dumps(value))


def _ticks_of(rec):
    return canon([[log, snap] for log, snap in rec.ticks])


def _entry_invariants(rec):
    e = rec.entries
    return {"native": e["native"], "walked": e["native_walk"] > 0,
            "conditional": e["native_s2"] > 0}


def vector_of(rec):
    """A native :class:`Record` as a vector: its ticks, canonical, and the
    entry invariants ``check`` holds a run to."""
    return {"format": FORMAT, "ticks": _ticks_of(rec),
            "entries": _entry_invariants(rec)}


# ── digest vectors (Mark 2026-11-18) ────────────────────────────────────────
#
# The two launch cases would be 8.2 MB and 4.4 MB as full vectors, so they
# are stored as one sha256 per tick of the SAME canonical record a full
# vector holds (``[log, snapshot]`` through :func:`canon`, then sorted-key
# compact JSON), plus the same entry invariants. Every other case stays
# full. A digest says only WHICH tick first differs; the check then shows
# the run's own record of that tick in full.

#: The groups whose cases are stored as digests: the launch cases.
DIGEST_GROUPS = frozenset((LAUNCH_GROUP,))


def is_digest_case(case):
    """Whether `case` (``<group>/<name>``) is stored as per-tick digests."""
    return case.split("/", 1)[0] in DIGEST_GROUPS


def _tick_json(tick):
    import json
    return json.dumps(tick, sort_keys=True, separators=(",", ":"))


def _filtered_tick(tick):
    """`tick` (``[log, snapshot]``) with its log filtered by the fixed R1
    filter (:data:`FILTERED_NAMES`, :func:`filter_log`)."""
    return [filter_log(tick[0]), tick[1]]


def tick_digest(tick):
    """The sha256 (hex) of one canonical tick, ``[log, snapshot]``, its log
    FILTERED first (:func:`filter_log`; Stage 9+10 controller ruling on
    R1, 2026-11-19): the launch cases' digests are recorded and checked
    through this one function, so the fixed filter applies to them as
    :func:`check` applies it to the full vectors."""
    import hashlib
    return hashlib.sha256(
        _tick_json(_filtered_tick(tick)).encode()).hexdigest()


def _run_ticks(rec):
    """A run's ticks, canonical, ONE at a time (a launch fight's whole
    canonical record would be hundreds of MB of Python objects)."""
    for log, snap in rec.ticks:
        yield canon([log, snap])


def digest_vector(vector):
    """The digest form of a full walk `vector`."""
    return {"format": FORMAT, "entries": dict(vector["entries"]),
            "digests": [tick_digest(t) for t in vector["ticks"]]}


def digest_vector_of(rec):
    """A native :class:`Record` as a digest vector."""
    return {"format": FORMAT, "entries": _entry_invariants(rec),
            "digests": [tick_digest(t) for t in _run_ticks(rec)]}


def value_vector(value):
    """A vector of a plain value (a walker-vs-walker comparison that pinned
    no concrete value: tests/unit/test_ai_node_memos.py)."""
    return {"format": FORMAT, "value": canon(value)}


def write(case, vector, root=None):
    """Write `vector` as the case's file: sorted-key compact JSON, gzipped
    deterministically (mtime 0, no file name in the header), so the same
    walk re-recorded is the same bytes."""
    import gzip
    import json
    path = case_path(case, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(vector, sort_keys=True, separators=(",", ":"))
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as raw, gzip.GzipFile(
            filename="", mode="wb", fileobj=raw, mtime=0) as f:
        f.write(data.encode())
    tmp.replace(path)


def load(case, root=None):
    import gzip
    import json
    path = case_path(case, root)
    if not path.is_file():
        raise AssertionError(
            "no vector for case %s (%s); record it with "
            "tools/record_ai_walk_vectors.py" % (case, path))
    with gzip.open(path, "rb") as f:
        return json.loads(f.read().decode())


def all_vectors(root=None):
    """``[(case, vector), ...]`` of every vector on disk, sorted."""
    root = root or vector_root()
    out = []
    for path in sorted(root.glob("*/*.json.gz")):
        case = path.parent.name + "/" + path.name[:-len(".json.gz")]
        out.append((case, load(case, root)))
    return out


def entries_for(vector):
    """The entry counts of a run that matches `vector`'s invariants
    exactly (the perturbation tests' stand-in for a run)."""
    e = vector["entries"]
    n = e["native"]
    return {"native": n, "native_roster": n,
            "native_walk": 1 if e["walked"] else 0,
            "native_s2": 1 if e["conditional"] else 0,
            "native_reconcile": (1, 0, 0) if e["walked"] else (0, 0, 0)}


def _first_path(a, b, path=""):
    """The first place two canonical values differ, as ``(path, a, b)``,
    or None."""
    if type(a) is not type(b):
        return path, a, b
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return "%s/%s" % (path, k), a.get(k, "<missing>"), b.get(
                    k, "<missing>")
            d = _first_path(a[k], b[k], "%s/%s" % (path, k))
            if d is not None:
                return d
        return None
    if isinstance(a, list):
        for k, (x, y) in enumerate(zip(a, b)):
            d = _first_path(x, y, "%s[%d]" % (path, k))
            if d is not None:
                return d
        if len(a) != len(b):
            return "%s (length)" % path, len(a), len(b)
        return None
    return None if a == b else (path, a, b)


def _verify_entries(vector, entries):
    """None, or the entry invariant a run (its `entries`) broke."""
    if entries["native"] < 1:
        return "the run never entered the native walker: %r" % (entries,)
    if entries["native_roster"] != entries["native"]:
        return ("the native roster never ran (or not on every native "
                "entry): %r" % (entries,))
    want = vector["entries"]
    if entries["native"] != want["native"]:
        return ("the run entered the native walker %d times, the vector %d"
                % (entries["native"], want["native"]))
    if want["walked"] and not entries["native_walk"]:
        return "the run never ran the native walk: %r" % (entries,)
    if want["conditional"] and not entries["native_s2"]:
        return ("the run never ran the native condition evaluation: %r"
                % (entries,))
    if entries["native_walk"] and not any(entries["native_reconcile"]):
        return ("the run never ran the native reconciliation: %r"
                % (entries,))
    return None


def verify(vector, ticks, entries):
    """None, or a message naming the tick and the first difference between
    `vector` and a run (its canonical `ticks` and its `entries`), or the
    entry invariant the run broke."""
    msg = _verify_entries(vector, entries)
    if msg is not None:
        return msg
    expect = vector["ticks"]
    if len(expect) != len(ticks):
        return "tick counts differ: vector %d, run %d" % (len(expect),
                                                          len(ticks))
    for t, ((vlog, vsnap), (rlog, rsnap)) in enumerate(zip(expect, ticks)):
        if [vlog, vsnap] != [rlog, rsnap]:
            # A stored error compares by its type and door
            # (tests/helpers/vector_outcome.py): only a tick that differs as
            # stored is reduced (the walk vectors are large).
            (vlog, vsnap), (rlog, rsnap) = (
                vector_outcome.comparable_doc([vlog, vsnap]),
                vector_outcome.comparable_doc([rlog, rsnap]))
        if vlog != rlog:
            for k, (a, b) in enumerate(zip(vlog, rlog)):
                if a != b:
                    return ("tick %d: call log differs at entry %d:\n"
                            "  vector: %r\n  run:    %r" % (t, k, a, b))
            longer = vlog if len(vlog) > len(rlog) else rlog
            return ("tick %d: call log lengths differ (vector %d, run %d); "
                    "extra %r" % (t, len(vlog), len(rlog),
                                  longer[min(len(vlog), len(rlog))]))
        if vsnap != rsnap:
            where, a, b = _first_path(vsnap, rsnap) or ("?", vsnap, rsnap)
            return ("tick %d: snapshot differs at %s:\n  vector: %r\n"
                    "  run:    %r" % (t, where, a, b))
    return None


#: How much of the run's tick a digest mismatch shows.
_SHOW_CHARS = 6000


def verify_digests(vector, digests, entries, ticks):
    """:func:`verify` for a digest `vector`: None, or a message naming the
    entry invariant the run broke or the first tick whose digest differs.
    `digests` are the run's per-tick digests; `ticks` its canonical ticks
    (a sequence or an iterable read once, up to the differing tick), whose
    differing one the message shows in full (truncated past
    :data:`_SHOW_CHARS`): the digest cannot say what the vector held."""
    msg = _verify_entries(vector, entries)
    if msg is not None:
        return msg
    expect = vector["digests"]
    first = next((t for t, (a, b) in enumerate(zip(expect, digests))
                  if a != b), None)
    if first is None:
        if len(expect) != len(digests):
            return "tick counts differ: vector %d, run %d" % (
                len(expect), len(digests))
        return None
    tick = next(itertools.islice(iter(ticks), first, None))
    shown = _tick_json(_filtered_tick(tick))
    if len(shown) > _SHOW_CHARS:
        shown = shown[:_SHOW_CHARS] + "... (%d more chars)" % (
            len(shown) - _SHOW_CHARS)
    return ("tick %d: digest differs (vector %s, run %s); ticks 0-%d agree. "
            "The run's tick %d in full:\n  %s"
            % (first, expect[first][:16], digests[first][:16], first - 1,
               first, shown))


#: The call-log names the FIXED filter drops (Stage 9+10 ruling 5, spec
#: docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §0 item 5
#: and §9 R1): ``call`` / ``ret`` / ``raise`` entries of a condition's
#: ``SetActive`` / ``SetInactive`` METHOD. Track B (B-E1/E3) makes the
#: activation edge native: it writes the condition's active bit and calls
#: only the condition instance's own hook (``cond.Activate`` /
#: ``cond.Deactivate``, still logged), never the method the recorder wraps.
#: Applied by :func:`check` to BOTH the stored vector and the live log, and
#: by :func:`tick_digest` to each tick before hashing (the launch cases'
#: digests, recorder and checker alike).
FILTERED_NAMES = frozenset(("cond.SetActive", "cond.SetInactive"))
_FILTERED_KINDS = ("call", "ret", "raise")


def filter_log(log):
    """`log` (a canonical tick's call log) without the entries the fixed
    filter drops (:data:`FILTERED_NAMES`)."""
    return [e for e in log
            if not (e[0] in _FILTERED_KINDS and len(e) > 1
                    and e[1] in FILTERED_NAMES)]


def filter_ticks(ticks):
    """Canonical `ticks` (``[[log, snapshot], ...]``) with every log
    filtered (:func:`filter_log`)."""
    return [[filter_log(log), snap] for log, snap in ticks]


def check(case, scene, ticks, warm_ticks=0, root=None):
    """Run `scene` natively and hold it to the vector of `case` (full or
    digest): raise AssertionError naming the case, the tick and the first
    difference.
    Returns the run's :class:`Record`, so a test's own assertions on the
    scene still run."""
    vector = load(case, root)
    if warm_ticks:
        # A discarded first run: the first load of a heavy scene touches
        # process-lifetime caches.
        run_scene(scene, warm_ticks)
    rec = run_scene(scene, ticks)
    if "digests" in vector:
        msg = verify_digests(vector, [tick_digest(t) for t in _run_ticks(rec)],
                             rec.entries, _run_ticks(rec))
    else:
        msg = verify(dict(vector, ticks=filter_ticks(vector["ticks"])),
                     filter_ticks(_ticks_of(rec)), rec.entries)
    assert msg is None, "case %s: %s" % (case, msg)
    return rec


def check_value(case, value, root=None):
    """Hold a plain `value` to the value vector of `case`."""
    want = load(case, root)["value"]
    got = canon(value)
    if got != want:
        where, a, b = _first_path(want, got) or ("?", want, got)
        raise AssertionError("case %s: value differs at %s: vector %r, run "
                             "%r" % (case, where, a, b))


def record(case, scene, ticks, warm_ticks=0, root=None, digest=None):
    """Record `scene`'s native run as the vector of `case` (the tool only;
    a re-record moves a vector, BLOCKED without a ruling naming the case).
    `digest`: store per-tick digests; default :func:`is_digest_case`.
    Returns the vector."""
    if warm_ticks:
        run_scene(scene, warm_ticks)
    rec = run_scene(scene, ticks)
    if digest is None:
        digest = is_digest_case(case)
    vector = digest_vector_of(rec) if digest else vector_of(rec)
    write(case, vector, root)
    return vector


def recording_root():
    """The directory a recording run writes into, or None (not recording)."""
    import os
    from pathlib import Path
    where = os.environ.get(RECORD_ENV)
    return Path(where) if where else None


#: The recording plugin (``-p tests.helpers.ai_walk_vectors``, which
#: tools/record_ai_walk_vectors.py passes): it writes a test's vectors only
#: once that test's call has PASSED, its own assertions included.
RECORD_PLUGIN = "tests.helpers.ai_walk_vectors"
_PLUGIN = {"active": False}
#: node id -> [(case, vector)] held until the test's call reports.
_PENDING = {}


def _hold(make):
    """Hold ``make(case)``, the vector of the running test's next case,
    until the test's call reports."""
    import os
    if not _PLUGIN["active"]:
        raise RuntimeError(
            "%s is set but the recording plugin is not loaded: record "
            "through tools/record_ai_walk_vectors.py" % RECORD_ENV)
    nodeid = os.environ["PYTEST_CURRENT_TEST"].rsplit(" (", 1)[0]
    case = next_case()
    _PENDING.setdefault(nodeid, []).append((case, make(case)))


def recorded(rec):
    """In a recording run, hold `rec` as the running test's next case
    (written if the test passes; a digest case as its digests). Else
    nothing."""
    if recording_root() is not None:
        _hold(lambda case: digest_vector_of(rec) if is_digest_case(case)
              else vector_of(rec))


def recorded_value(value):
    """In a recording run, hold `value` as the running test's next case
    (written if the test passes). Else nothing."""
    if recording_root() is not None:
        _hold(lambda case: value_vector(value))


def pytest_configure(config):
    """Plugin hook: recording is possible."""
    _PLUGIN["active"] = True


def pytest_runtest_logreport(report):
    """Plugin hook: a test's held vectors are written when its call passed,
    and dropped otherwise."""
    if report.when != "call":
        return
    held = _PENDING.pop(report.nodeid, [])
    root = recording_root()
    if report.passed and root is not None:
        for case, vector in held:
            write(case, vector, root)


def walk_case(scene, ticks, warm_ticks=0):
    """A test's walk of `scene` for `ticks` ticks (after a discarded
    `warm_ticks` run): held to the running test's next case's vector
    (:func:`check`), or, in a recording run, recorded as it (the tool
    only; a re-record moves a vector, BLOCKED without a ruling naming the
    case). Returns the run's :class:`Record`."""
    if recording_root() is None:
        return check(next_case(), scene, ticks, warm_ticks)
    if warm_ticks:
        run_scene(scene, warm_ticks)
    rec = run_scene(scene, ticks)
    recorded(rec)
    return rec


def value_case(value):
    """A test's plain `value`: held to the running test's next case's value
    vector (:func:`check_value`), or, in a recording run, recorded as it."""
    if recording_root() is None:
        check_value(next_case(), value)
    else:
        recorded_value(value)


# ── perturbations (spec §10.3 step 4a) ──────────────────────────────────────

PERTURBATIONS = ("drop_call", "swap_calls", "node_status", "float_ulp",
                 "drop_tick", "walk_due")


class NotApplicable(Exception):
    """The vector has no place for this perturbation."""


def _nodes(snap):
    for sname in sorted(snap["ships"]):
        row = snap["ships"][sname]
        for nid in sorted(row["nodes"], key=int):
            yield row["nodes"][nid]


def _is_hex_float(v):
    return isinstance(v, list) and len(v) == 2 and v[0] == "f"


def _find_float(value):
    """The first ``["f", hex]`` inside `value`, as the list to edit."""
    if _is_hex_float(value):
        return value
    if isinstance(value, dict):
        for k in sorted(value):
            found = _find_float(value[k])
            if found is not None:
                return found
    elif isinstance(value, list):
        for x in value:
            found = _find_float(x)
            if found is not None:
                return found
    return None


def perturb(vector, how):
    """A copy of a walk `vector` changed in one place (`how`, one of
    :data:`PERTURBATIONS`); only the changed tick is copied. Raises
    :class:`NotApplicable` when the vector has no such place."""
    import copy
    import math
    ticks = vector["ticks"]

    def changed(t):
        out = dict(vector)
        out["ticks"] = list(ticks)
        out["ticks"][t] = copy.deepcopy(ticks[t])
        return out, out["ticks"][t]

    if how == "drop_call":
        for t, (log, _snap) in enumerate(ticks):
            for k, e in enumerate(log):
                if e[0] == "call":
                    out, (log2, _s) = changed(t)
                    del log2[k]
                    return out
    elif how == "swap_calls":
        for t, (log, _snap) in enumerate(ticks):
            for k in range(len(log) - 1):
                if log[k] != log[k + 1]:
                    out, (log2, _s) = changed(t)
                    log2[k], log2[k + 1] = log2[k + 1], log2[k]
                    return out
    elif how == "node_status":
        for t, (_log, snap) in enumerate(ticks):
            for st in _nodes(snap):
                s = st.get("_status")
                if isinstance(s, list) and s[0] == "int":
                    out, (_l, snap2) = changed(t)
                    for st2 in _nodes(snap2):
                        if st2.get("_status") == s:
                            st2["_status"] = ["int", s[1] + 1]
                            return out
    elif how == "float_ulp":
        for t, (_log, snap) in enumerate(ticks):
            if _find_float(snap) is not None:
                out, (_l, snap2) = changed(t)
                f = _find_float(snap2)
                f[1] = math.nextafter(float.fromhex(f[1]), math.inf).hex()
                return out
    elif how == "drop_tick":
        if ticks:
            out = dict(vector)
            out["ticks"] = list(ticks)
            del out["ticks"][len(ticks) // 2]
            return out
    elif how == "walk_due":
        for t, (_log, snap) in enumerate(ticks):
            for sname in sorted(snap["ships"]):
                if _is_hex_float(snap["ships"][sname]["walk_due"]):
                    out, (_l, snap2) = changed(t)
                    due = snap2["ships"][sname]["walk_due"]
                    due[1] = (float.fromhex(due[1]) + 1 / 120.0).hex()
                    return out
    else:
        raise ValueError("unknown perturbation %r" % (how,))
    raise NotApplicable(how)


def perturb_value(vector):
    """A copy of a value `vector` with its first scalar leaf changed."""
    import copy
    out = copy.deepcopy(vector)

    def bump(v):
        if isinstance(v, list):
            for k, x in enumerate(v):
                if isinstance(x, (list, dict)):
                    if bump(x):
                        return True
                else:
                    v[k] = ["changed", x]
                    return True
        elif isinstance(v, dict):
            for k in sorted(v):
                if bump(v[k]):
                    return True
        return False
    if not bump(out["value"]):
        out["value"] = ["changed", out["value"]]
    return out
