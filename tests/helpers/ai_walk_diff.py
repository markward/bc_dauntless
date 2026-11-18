"""The tree-walk differential harness (phase 6 AI part 4, Task 1).

``run_walk_diff(scene, ticks)`` runs one seeded scene twice in this process,
once with the frozen Python walker installed over ai_driver (the test oracle,
``tests/helpers/ai_walker_oracle.py``: the verbatim Python walker as of commit
1a9aa97af, bound to ai_driver's own module globals) and once with the engine
as it ships (the native walker: the roster, the walk and the condition
evaluation in aitree.cc; two Python runs agreeing is the harness's own proof
of determinism). It raises ``AssertionError`` naming the tick and the first
difference unless, for every tick,

* the CALL LOG is identical: every call the driver makes into Python, in
  order, with its arguments and its result (or the exception it raised); and
* the STATE of every node reachable from every ship's AI root is identical
  after the tick, plus the roster-level state the walk writes.

How the call log is recorded. Nothing in the driver is edited. Before each
tick the recorder walks every ship's tree and wraps, at INSTANCE level (so the
class, and every other tree, is untouched), the entry points the driver
reaches:

* PlainAI: ``GetScriptInstance``, logged only for a call made while the
  node's ``_script_instance`` is None (since Stage 5a Task 2 the native walk
  reads ``_script_instance`` and calls the method only then; the oracle
  calls it every step, and its other calls are compared by their effect,
  the instance the step then drives); the script instance's ``Update`` /
  ``GetNextUpdateTime`` / ``GotFocus`` / ``LostFocus`` / ``Reset``;
* PreprocessingAI: the preprocessor method named by ``_preprocessing_method``
  and the same hooks on its instance (``functools.wraps`` keeps
  ``inspect.signature``, which the driver's arity probe reads, unchanged).
  Not ``Update`` / ``GetNextUpdateTime`` on one of our kinds the native walk
  runs itself (Stage 5a Task 5): an instance wrapper would shadow them and
  send the native side back to our Python wrappers. A ``ManagePower``'s two
  are compared by effect (``_last_preprocess_status``,
  ``_next_update_time``); for phased avoidance the SDK base class's
  ``Update`` is wrapped at CLASS level once per run, logged as
  ``"sdk.<class>.Update"`` with `who` = the instance's ``pCodeAI``, since
  both walkers call it (the oracle through our wrappers, the native walk
  directly), and its phased ``GetNextUpdateTime`` is compared by effect;
* ConditionalAI: the EvalFunc (a wrapper that still exposes ``__code__`` and
  ``__globals__``, so the driver's memoisable-function test gives the same
  verdict) and each condition's ``SetActive`` / ``SetInactive`` (called by
  the node's ``_on_activated`` / ``_on_deactivated``, Python, on both
  sides), and ``Activate`` / ``Deactivate`` of a ConditionScript's
  instance. A condition's ``GetStatus`` is never wrapped: since Stage 5a
  Task 6c the native walk reads a TGCondition's ``_status`` and never calls
  its ``GetStatus`` (the oracle still calls it), so the reads are compared
  through the EvalFunc arguments and the node states. Since Stage 5c Task 7
  every condition a scene walks is a TGCondition (one with no Condition row
  raises natively, plan P7);
* every node: ``ForceUpdate`` / ``Reset``. ``IsInterruptable`` is not
  wrapped: since Stage 5a Task 2 the native walk reads ``_interruptable``
  instead of calling it (the oracle still calls the method, now the C getter
  with the same answer); the two are compared through ``_interruptable`` in
  the node state and which nodes ran. ``SetActive`` / ``SetInactive`` are not
  wrapped either: since Stage 5a Task 6c the native walk runs an
  ArtificialIntelligence's edge itself (the edge test, the store,
  ``_on_activated`` / ``_on_deactivated`` on an edge) and never calls the
  methods (the oracle still calls them); compared through
  ``_is_active_in_tree``, the conditions' own ``SetActive`` /
  ``SetInactive`` and the node states;
* BuilderAI: each ``BuilderCreateN`` in its module.

Module-level glue is wrapped for the run with a ``MonkeyPatch``:
``ai_driver._ensure_select_target_initialized``,
``ai_driver._sync_fire_script_target_subsystem``, ``ai_driver.fire_ai_done``
and ``random.choice``. ``ClearAI`` / ``SetAI`` are wrapped on each ship. The "this ship's tree was
walked" marker (:func:`walked_ticks`) is ``("mark", "root.walk", <ship>)``
(Stage 5c plan P6): the oracle calls ``ai.GetShip()`` at every dispatch, so
``GetShip`` on each ship's current root is wrapped to log it (and call
through, unlogged); the native walk calls no GetShip (it reads the node's
``_ship`` row), so the native side installs the TEST-ONLY walk observer
(``aitree_set_walk_observer``), which the walk calls where ``_dispatch_ai``
calls ``GetShip``, and logs the same mark for a node carrying that wrapper.
``ship_death._out_of_action`` is not wrapped: the native walk decides it in C
(Stage 5a Task 1) and the oracle still calls it, unlogged; the two are
compared by the effect (which nodes ran, the node states).
The roster's own glue is not: since native App layer Stage 3c Task 10 the
native roster reads the set index and decides the defensive-cloak, no-AI and
sleep skips in C++, calling neither ``iter_non_rock_ships`` nor
``defensive_cloak.is_defensive`` (the oracle still calls both, unrecorded),
so the roster ORDER and its skips are compared through what each walked ship
then calls, in order, and the per-ship state.
Entries are ``("call", name, who, args, kwargs)``, then ``("ret", name, who,
value)`` or ``("raise", name, who, exception type)``: nesting is visible.

Values enter the log normalised (:func:`_norm`) and never as the object
itself, so the log keeps nothing alive that a scene's finaliser probe watches.

What is compared after each tick (:meth:`_Recorder.snapshot`; since Stage 7c
Task 1 in the canonical form of ``tests/helpers/ai_walk_vectors.py``: ids as
offsets from the side's bases, one tag for lists and tuples, the truth fields
as ``bool``, every Stage 7c field read through the attribute, plus each
ship's Stage 7c control fields and each condition's status): per node (by AI
ID, never ``id()``) ``_status``, ``_has_focus``, ``_got_focus_called``,
``_next_update_time``, ``_last_preprocess_status``, ``_is_active_in_tree``,
``_interruptable``, ``_paused``, ``_current_index``, ``_loops_remaining``,
``_current_child``, ``_untried``, ``_evalfn_cache``, the builder fields,
``_last_script_error``, and the child lists; on each root
``_focused_preprocessors`` / ``_active_nodes`` and ``_done_event_fired``; per
ship the installed AI, ``_ai_next_walk_due``; and the driver's
reported-error set. Floats compare by ``float.hex``; node references by ID.

The walk state. Only what something OUTSIDE the walker can observe is
compared: the depth (every tick, so an escaping exception or a nested walk
that fails to restore it shows): ``ai_driver._focus_depth`` on the Python
side (the oracle's global, set fresh by ``oracle.install``),
``aitree_focus_depth()`` on the native side, whose walk state is one C record
since Stage 5a Task 6b (aitree.h). The rest (the reached / reached-all /
reached-ids / pending lists, the out-of-action slot, and the walk-min-due
slot, native since Task 2: ``_note_due`` writes it, reset per side) is
walker-internal, and its effects are compared through the root lists
(``_focused_preprocessors`` / ``_active_nodes``), the GotFocus / LostFocus /
condition SetActive / SetInactive call order, ``_ai_next_walk_due``, the
``root.walk`` marks, which nodes ran, and its LIFETIME: the scenes'
finaliser marks. Its release is the same on both sides (5a spec §2 item 6):
each root walk's start rebinds it, and the roster's return drops it (natively inside
``aitree_tick_all``; on the Python side ``run_side`` calls the oracle's
frozen ``release_root_scratch`` after the oracle roster returns).
:func:`release_walk_state` is that drop, for a scene, on the side running.

Nodes created mid-tick (SetAI / AddAI / SetContainedAI / BuilderCreateN) are
instrumented the moment they are attached, so their calls are logged in that
tick. Heavy scenes may run Python, native, Python (``aba``) so an asymmetric
warm-up cannot hide a difference.

Fresh state per side: the AI and object id counters restart at the same base,
the reported-error log and the dispatch cache are replaced, and every RNG is
seeded with ``k1_fight._seed_every_rng``. IN-PROCESS rather than the
subprocess pair of ``native_ai_ab``: that harness compares whole-fight byte
records, so a stray module global only costs a rerun; this one compares the
call order and ALL node state, and has to see the Python objects (a
subprocess could only compare serialised output, and could not hold the
negative test's mutation or return the log). Everything that differs between
two loads in one process is reset here, and two Python runs are asserted
identical (the harness tests), which is the proof.

Since native App layer Stage 7c Task 1 the native-side recorder lives in
``tests/helpers/ai_walk_vectors.py`` (re-exported here for this harness's
users); this module keeps the oracle arm, :func:`run_walk_diff` and
:func:`first_difference`.
"""
from tests.helpers import ai_walk_vectors as _awv
from tests.helpers import ai_walker_oracle as oracle
from tests.helpers.ai_walk_vectors import (  # noqa: F401 -- re-exported
    _ABSENT, ai_id, _EvalWrap, _HOOKS, _NODE_METHODS, _Recorder, _Ticks, _bases,
    _focus_depth, _fresh_state, _native_conditional_counts,
    _native_reconcile_counts, _native_roster_count, _native_walk_counts,
    _norm, _pack, _unpack, Record, Scene, current, glue_gate, is_native,
    is_walk_of, mark, node_key, recorder_for, release_walk_state,
    synthetic_scene, walked_ticks)


def run_side(scene, ticks, native, bases=None):
    """One side of the comparison: returns its :class:`Record`. The Python
    side runs the frozen oracle walker; the oracle's entry counts are read
    around either side."""
    return _awv.run_side(scene, ticks, native, bases=bases, arm=oracle)


def first_difference(py, nat):
    """None, or a message naming the tick and the first difference."""
    if len(py.packed) != len(nat.packed):
        return "tick counts differ: %d vs %d" % (len(py.packed),
                                                 len(nat.packed))
    for t, ((plog, psnap), (nlog, nsnap)) in enumerate(
            zip(py.packed, nat.packed)):
        if plog != nlog:
            for k, (a, b) in enumerate(zip(plog, nlog)):
                if a != b:
                    return ("tick %d: call log differs at entry %d:\n"
                            "  python: %r\n  native: %r" % (t, k, a, b))
            return ("tick %d: call log lengths differ (%d vs %d); extra %r"
                    % (t, len(plog), len(nlog),
                       (plog if len(plog) > len(nlog) else nlog)[
                           min(len(plog), len(nlog))]))
        if psnap == nsnap:
            continue                # same bytes: same snapshot
        # Different bytes may still be equal snapshots (a dict built in a
        # different order pickles differently): compare the values.
        psnap, nsnap = _unpack(psnap), _unpack(nsnap)
        if psnap != nsnap:
            if psnap["focus_depth"] != nsnap["focus_depth"]:
                return ("tick %d: _focus_depth differs: python %r native %r"
                        % (t, psnap["focus_depth"], nsnap["focus_depth"]))
            if psnap["errors"] != nsnap["errors"]:
                return ("tick %d: reported-error set differs:\n  python: %r\n"
                        "  native: %r" % (t, psnap["errors"], nsnap["errors"]))
            for ship, prow in psnap["ships"].items():
                nrow = nsnap["ships"].get(ship)
                if nrow is None:
                    return "tick %d: ship %s missing natively" % (t, ship)
                for key in ("ai", "walk_due"):
                    if prow[key] != nrow[key]:
                        return ("tick %d: %s %s differs: python %r native %r"
                                % (t, ship, key, prow[key], nrow[key]))
                for nid, pst in prow["nodes"].items():
                    nst = nrow["nodes"].get(nid)
                    if nst is None:
                        return ("tick %d: %s node %s missing natively"
                                % (t, ship, nid))
                    for f, pv in pst.items():
                        if pv != nst[f]:
                            return ("tick %d: %s node %s (%s) field %s differs:"
                                    "\n  python: %r\n  native: %r"
                                    % (t, ship, nid, pst["type"], f, pv,
                                       nst[f]))
                if set(nrow["nodes"]) - set(prow["nodes"]):
                    return ("tick %d: %s natively has extra nodes %r"
                            % (t, ship, sorted(set(nrow["nodes"])
                                               - set(prow["nodes"]))))
            return "tick %d: snapshots differ (unlocated)" % t
    return None


def run_walk_diff(scene, ticks, warm_ticks=0, aba=False):
    """Run `scene` (a factory ``scene(mp)`` taking the side's MonkeyPatch and
    returning a :class:`Scene`; it is called once per side, after the fresh
    state and the walker flag are set) under the Python and the native walker;
    raise AssertionError naming the tick and the first difference. Returns the
    Python side's :class:`Record` so a test can assert the scene reached what
    it claims.

    Also asserts each side ran the walker it claims: the Python side ran the
    oracle's roster (``_tick_all_ai_python``, counted by the oracle) and never
    started the native roster; the native side entered ``tick_all_ai`` at
    least once, the native roster (``_dauntless_host.aitree_tick_all``,
    counted natively) started on every entry, and none of the oracle's entry
    points ever ran. Likewise for the condition
    evaluation (S2): the Python side never ran it natively
    (``aitree_conditional_counts``), the native side never ran its Python
    bodies (``_PYTHON_S2``), and ran it natively whenever the Python side ran
    them. Likewise for the walk (S4): the Python side never ran the native
    walk (``aitree_walk_counts``), the native side never ran the Python body
    ``_tick_ai_python``, and ran the native walk whenever the Python side ran
    that body. Likewise for the root-end reconciliation (S3): the Python side
    never ran it natively (``aitree_reconcile_counts``), and the native side
    ran at least one of the three reconcilers natively whenever it ran the
    native walk. The native side's counts are on the returned record as
    ``native_entries`` (``native_s2``,
    ``native_walk``, ``native_handlers``: per stock handler kind, in
    ``aitree_walk_counts``' order; ``native_reconcile``: native runs of
    _reconcile_focus, _flush_pending_got_focus, _reconcile_active;
    ``activation_skips``: native SetActive / SetInactive edge tests on an
    ArtificialIntelligence that found no edge).

    Both records are returned: the Python side's, with the native side's on
    it as ``native_record`` (Stage 7c Task 1: the vector of a case is the
    native record of a run the oracle agreed with).

    `aba`: run Python, native, Python and require the second Python run to
    match the native one too (an asymmetric warm-up would otherwise bias the
    first Python run). Costs a third run, so only the heavy scenes use it."""
    if warm_ticks:
        # A discarded Python-side run first: the first load of a heavy scene
        # touches process-lifetime caches (as the golden fights' warm-up arm
        # does), and the id allocations of that first load differ.
        run_side(scene, warm_ticks, native=False)
    bases = _bases()
    py = run_side(scene, ticks, native=False, bases=bases)
    nat = run_side(scene, ticks, native=True, bases=bases)
    assert py.entries["python"] >= 1, py.entries
    assert py.entries["native_roster"] == 0, (
        "the Python side started the native roster: %r" % py.entries)
    assert nat.entries["native"] >= 1, (
        "the native side never entered the native walker: %r" % nat.entries)
    assert nat.entries["python"] == 0, (
        "the native side ran the Python walker: %r" % nat.entries)
    assert nat.entries["native"] >= 1 and (
        nat.entries["native_roster"] == nat.entries["native"]), (
        "the native roster never ran on the native side (or not on every "
        "native entry): %r" % nat.entries)
    assert py.entries["native_s2"] == 0, (
        "the Python side ran the native condition evaluation: %r" % py.entries)
    assert nat.entries["python_s2"] == 0, (
        "the native side ran the Python condition evaluation: %r"
        % nat.entries)
    assert not py.entries["python_s2"] or nat.entries["native_s2"], (
        "the native side never ran the native condition evaluation: %r"
        % nat.entries)
    assert py.entries["native_walk"] == 0, (
        "the Python side ran the native walk: %r" % py.entries)
    assert nat.entries["python_s4"] == 0, (
        "the native side ran the Python walk: %r" % nat.entries)
    assert not py.entries["python_s4"] or nat.entries["native_walk"], (
        "the native side never ran the native walk: %r" % nat.entries)
    assert not any(py.entries["native_reconcile"]) and not (
        py.entries["activation_skips"]), (
        "the Python side ran the native reconciliation: %r" % py.entries)
    assert not nat.entries["native_walk"] or any(
        nat.entries["native_reconcile"]), (
        "the native side never ran the native reconciliation: %r"
        % nat.entries)
    py.native_entries = nat.entries
    py.native_record = nat
    diff = first_difference(py, nat)
    assert diff is None, diff
    if aba:
        py2 = run_side(scene, ticks, native=False, bases=bases)
        diff = first_difference(py2, nat)
        assert diff is None, "second Python run vs native: " + diff
    # A recording run (tools/record_ai_walk_vectors.py) writes the native
    # record of the walk the oracle just agreed with as the case's vector.
    _awv.recorded(nat)
    return py
