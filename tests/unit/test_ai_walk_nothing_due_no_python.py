"""Stage 5c's exit pin, without a launch (native App layer Stage 5c Task 9,
spec 2026-11-16-native-app-stage5c-node-table-design.md; plan Task 9).

Stage 5c moved the AI walk into the Python-free core
(native/src/combat/src/ai_walk.cc) and its node state into C++ rows. Its
exit criterion: a walk in which nothing is due and no focus or activation
edge happens makes NO CPython call. This file pins that on the stock SDK AI
scripts, with no mission launch (our design):

* THE SCENE. Every case of ``sdk_ai_world.CASES`` in turn, in sorted order
  (the 33 SDK AI scripts with a smoke test): ``sdk_ai_world.world(n_ships=n)``
  with that case's tree built on every ship (one tree per ship), walked by
  the native roster
  (``ai_driver.tick_all_ai`` -> ``aitree_tick_all``) with
  ``AI_MAX_SLEEP_TICKS`` 0, so every ship holding a tree is walked every
  tick: :data:`WARM` warm-up ticks, then :data:`MEASURED` measured ones. The
  scene is static (no motion step, no AI time-slice manager): the pin is the
  walk's, not the scripts'.
* THE TEST-ONLY WALK OBSERVER IS NOT INSTALLED (Task 5 review l4): with it
  every dispatch is an op, so the walk differential never sees a bridge-free
  walk. This scene is the one that does.
* A TICK QUALIFIES when every ship holds its tree (a tree that finished is
  not a walk) and
  (A) before it, every node in each root's ``_active_nodes`` (its row's
  ``ain_active``) that has a due gate has ``_next_update_time >
  game_time``. The gated nodes are a PlainAI, and a PreprocessingAI or
  BuilderAI (whose step ends in the preprocessing step) that holds a
  preprocessing instance and a true method: one with none only ticks its
  contained AI, and its ``_next_update_time`` stays 0.0 (FedAttack's and
  CallDamageAI's BuilderAI). A container's stays 0.0 for good too, and no
  statement reads it (ai_walk.cc); and
  (B) after it, the full-tree row snapshot is unchanged: every AiNode and
  Condition row of every tree (each owned and mirrored node field, the memo
  and arity rows, the root lists ``ain_focused`` / ``ain_active``), read
  through ``combat_dump``, and each ship's ``ai_root``.
  A qualifying tick therefore had nothing due and no edge (an edge writes a
  row: ``ain_has_focus``, ``ain_is_active_in_tree``, a root list).
* On a qualifying tick: one root walk per ship (the focus reconcile's
  count); ``aitree_bridge_counts()`` moved only by the walks -- every
  tick_ai of the core, the nested ones included, so one per node each root
  reached (its ``ain_active``) -- every one bridge-free, with no op of any kind (``unpin`` included: Task 7
  review o1), no held ship and ``python_calls`` 0 -- the C-side count of
  every call ``aitree.cc`` (and the roster's registry lookup) makes into a
  Python callable, in an op or not (plan PF10); and ``sys.setprofile`` sees
  no Python frame between ``aitree_tick_all``'s ``c_call`` and its
  ``c_return``.

A tree is left out (:data:`EXCLUDED`, each with its reason) only when, after
the warm-up, it holds a ConditionalAI whose memo verdict (its row's
``ain_memo_verdict``, Stage 9+10 Task B3) is False (its EvalFunc is called
on every poll: SDK-forced Python) or a NotStock node (its handler is Python by definition). The test checks both
directions: an excluded tree meets its reason, a kept tree meets neither.
None does today, so :data:`EXCLUDED` is empty.

THE EDGE-ONLY PIN (Stage 9+10 Task B7, spec §11; the second scene below):
a walk whose only work is activation and focus edges on the stock trees
calls Python only for an SDK hook, and none at all for a tree whose SDK
scripts have no hook.

Which cases qualify is pinned exactly (:data:`QUALIFYING_CASES`, 28 of the
33). The other five give no qualifying tick, and are walked and asserted
nothing about: plain/RunAction, plain/RunScript and plain/TriggerEvent
finish (a finished tree is not a walk); parts/EvadeTorps and
parts/WarpBeforeDeath have a step or an edge on every tick.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import collections
import re
import sys
from pathlib import Path

import pytest

import App
import _dauntless_host as _h

from tests.helpers import sdk_ai_world
from tests.helpers import ai_fields

WARM = 120
MEASURED = 120

#: The row's ain_kind (ai_walk.h NodeKind).
_NOT_STOCK, _PLAIN, _CONDITIONAL, _PREPROCESSING, _BUILDER = 0, 1, 5, 6, 7
#: The kinds whose step is gated on `_next_update_time` (ai_walk.cc; a
#: BuilderAI's `builder` step ends in `preprocessing`'s gate). The two
#: preprocessing kinds only while they hold a preprocessing instance and a
#: true method (:func:`_gated`).
_GATED = (_PLAIN, _PREPROCESSING, _BUILDER)

#: The cases that give a qualifying tick, at 8 and at 16 ships: every case
#: but the five the module doc names.
QUALIFYING_CASES = frozenset(sdk_ai_world.CASES) - {
    "plain/RunAction", "plain/RunScript", "plain/TriggerEvent",
    "parts/EvadeTorps", "parts/WarpBeforeDeath"}

#: case -> why its tree is left out of the scene (see the module doc).
EXCLUDED = {}

#: The counts a bridge-free walk moves.
_WALK_KEYS = ("walks", "bridge_free_walks")
#: ``aitree_bridge_counts()``'s gauges (Stage 11+12 Task B4, THE OPS PER
#: TICK): not counts, so out of every delta; a qualifying tick's own
#: ``ops_last_tick`` is its ``ops``.
_GAUGE_KEYS = ("ops_last_tick", "ops_max_tick")

Qualifying = collections.namedtuple(
    "Qualifying",
    "script tick ships_walked root_walks nodes_walked delta events ops")
Event = collections.namedtuple("Event", "kind name")


@pytest.fixture(autouse=True)
def _game_and_sets():
    from engine.core.game import Game, Episode, Mission, _set_current_game
    mission = Mission()
    mission.SetScript("tests.unit.test_ai_walk_nothing_due_no_python")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)
    sdk_ai_world.retire_previous_side()
    yield
    sdk_ai_world.retire_previous_side()
    _set_current_game(None)
    App.g_kSetManager._sets.clear()


def _root_of(ship):
    """The ship's row's ai_root: -1 none, else the root's AiNode handle."""
    return _h.combat_dump(handle_of(ship))["ai_root"]


def _tree_rows(root):
    """{handle: combat_dump row} for every AiNode and Condition row reached
    from `root` through the rows' references (contained, current child,
    children, conditions, the root lists)."""
    rows = {}
    stack = [root]
    while stack:
        h = stack.pop()
        if h < 0 or h in rows:
            continue
        row = _h.combat_dump(h)
        rows[h] = row
        if "ain_kind" not in row:
            continue                    # a Condition row
        stack.append(row["ain_contained"])
        stack.append(row["ain_current_child"])
        stack.extend(row["ain_ais"])
        stack.extend(row["ain_conditions"])
        stack.extend(row["ain_focused"])
        stack.extend(row["ain_active"])
    return rows


def _snapshot(roots):
    return [(root, _tree_rows(root) if root >= 0 else None)
            for root in roots]


def _gated(row):
    """Whether the node's step reads its `_next_update_time` (ai_walk.cc
    `plain`, and `preprocessing_body` past its `inst is None or not method`
    pass-through)."""
    if row["ain_kind"] == _PLAIN:
        return True
    return (row["ain_kind"] in _GATED and row["ain_pre_inst_set"] != 0
            and row["ain_pre_method_truth"] != 0)


def _nothing_due(snapshot, game_time):
    """(A): every gated node in each root's ain_active is not due."""
    for root, rows in snapshot:
        for h in rows[root]["ain_active"]:
            row = rows[h]
            if _gated(row) and not row["ain_next_update_time"] > game_time:
                return False
    return True


def _exclusion_reasons(roots):
    """Why this scene's trees would be left out, after the warm-up: a
    NotStock node, or a ConditionalAI whose memoisable verdict is False."""
    reasons = set()
    for root in roots:
        if root < 0:
            continue
        for h, row in _tree_rows(root).items():
            kind = row.get("ain_kind")
            if kind == _NOT_STOCK:
                reasons.add("NotStock node")
            elif kind == _CONDITIONAL:
                # The verdict is the row's (Stage 9+10 Task B3).
                if row.get("ain_memo_verdict_fn_addr") and \
                        not row.get("ain_memo_verdict"):
                    reasons.add("ConditionalAI EvalFunc not memoisable")
    return reasons


def _scene(case, n):
    """Walk case `case`'s tree on `n` ships. Returns ([Qualifying], the
    exclusion reasons after the warm-up, python_calls over the measured
    ticks)."""
    from engine.appc import ai_driver, native_combat
    from engine.appc.time_slice import g_kAIManager
    sdk_ai_world.retire_previous_side()
    # The last scene's rows, freed by its collection, are let go here (no
    # combat tick runs in this file to drain them).
    native_combat.drain()
    g_kAIManager.clear()
    ships, target = sdk_ai_world.world(n_ships=n)
    for ship in ships:
        ship.SetAI(sdk_ai_world.CASES[case](ship, target))
    for i in range(WARM):
        ai_driver.tick_all_ai((i + 1) / 60.0)
    reasons = _exclusion_reasons([_root_of(s) for s in ships])

    # The roster's entry as ai_driver calls it; the profiler records every
    # event between its c_call and its c_return (the markers included).
    entry = ai_driver._aitree_tick_all
    events = []
    inside = [False]

    def prof(frame, event, arg):
        if event in ("c_call", "c_return", "c_exception") and arg is entry:
            inside[0] = event == "c_call"
            events.append(Event(event, "aitree_tick_all"))
            return
        if inside[0]:
            events.append(Event(event, frame.f_code.co_qualname))

    qualifying = []
    calls0 = _h.aitree_bridge_counts()["python_calls"]
    for i in range(WARM, WARM + MEASURED):
        game_time = (i + 1) / 60.0
        roots = [_root_of(s) for s in ships]
        walked = sum(1 for r in roots if r >= 0)
        before = _snapshot(roots) if walked == n else None
        qualifies = before is not None and _nothing_due(before, game_time)
        del events[:]
        r0 = _h.aitree_reconcile_counts()[0]
        c0 = _h.aitree_bridge_counts()
        sys.setprofile(prof)
        try:
            ai_driver.tick_all_ai(game_time)
        finally:
            sys.setprofile(None)
        c1 = _h.aitree_bridge_counts()
        r1 = _h.aitree_reconcile_counts()[0]
        if not qualifies:
            continue
        after = _snapshot([_root_of(s) for s in ships])
        if after != before:
            continue
        delta = {k: c1[k] - c0[k] for k in c1 if k not in _GAUGE_KEYS}
        nodes = sum(len(rows[root]["ain_active"]) for root, rows in before)
        qualifying.append(Qualifying(case, i, walked, r1 - r0, nodes, delta,
                                     list(events), c1["ops_last_tick"]))
    calls = _h.aitree_bridge_counts()["python_calls"] - calls0
    return qualifying, reasons, calls


#: n -> (every kept case's qualifying ticks, python_calls over every measured
#: tick of every kept case).
_RUNS = {}


def run_scene(n):
    """Every kept case's qualifying ticks on `n` ships, each with the
    profiler's events inside ``aitree_tick_all``, and the run's
    python_calls (cached per `n`: a run is plain data)."""
    if n not in _RUNS:
        from engine.appc import ai_driver
        mp = pytest.MonkeyPatch()
        try:
            mp.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)
            out, total = [], 0
            for case in sorted(sdk_ai_world.CASES):
                qualifying, reasons, calls = _scene(case, n)
                if case in EXCLUDED:
                    assert reasons, (case, "excluded, but meets no reason")
                    continue
                assert not reasons, (case, reasons, "add it to EXCLUDED")
                out += qualifying
                total += calls
        finally:
            mp.undo()
        _RUNS[n] = (out, total)
    return _RUNS[n][0]


def profile_qualifying_ticks(n):
    """The profiler's events inside ``aitree_tick_all`` on every qualifying
    tick, the entry and exit markers left out once each tick is shown to
    have both (not vacuous: the profiler saw the roster)."""
    events = []
    for q in run_scene(n):
        assert q.events[0] == Event("c_call", "aitree_tick_all"), q
        assert q.events[-1] == Event("c_return", "aitree_tick_all"), q
        events += q.events[1:-1]
    return events


def free_walks_per_qualifying_tick(n):
    """case -> the bridge-free walks of each of its qualifying ticks (one
    value per case: the scene is static)."""
    per_case = collections.defaultdict(set)
    for q in run_scene(n):
        per_case[q.script].add(q.delta["bridge_free_walks"])
    for case, values in per_case.items():
        assert len(values) == 1, (case, values)
    return {case: values.pop() for case, values in per_case.items()}


@pytest.mark.parametrize("n", [8, 16])
def test_a_nothing_due_tick_makes_no_bridge_or_python_call(n):
    qualifying = run_scene(n)
    scripts = {q.script for q in qualifying}
    # Exactly these cases qualify (28 of 33; the module doc names the five
    # that never do). The compound trees settle too (FedAttack's tree holds
    # every stock kind: priority lists, conditionals over memoised
    # EvalFuncs, sequences, a RandomAI, preprocessors, a builder): their
    # nothing-due walks make no CPython call either.
    assert len(QUALIFYING_CASES) == 28
    assert scripts == QUALIFYING_CASES, (
        sorted(scripts - QUALIFYING_CASES), sorted(QUALIFYING_CASES - scripts))
    for q in qualifying:
        # One root walk per ship (the focus reconcile runs once per root
        # walk). `walks` counts every tick_ai of the core, the nested ones
        # included (ai_walk.h Counts), so a settled walk makes one per node
        # it reached: the root's ain_active, deduplicated.
        assert q.root_walks == q.ships_walked == n, q
        assert q.delta["walks"] == q.delta["bridge_free_walks"] == (
            q.nodes_walked), q
        assert q.delta["python_calls"] == 0, q
        assert q.delta["unpin"] == 0, q        # Task 7 review o1
        assert all(v == 0 for k, v in q.delta.items()
                   if k not in _WALK_KEYS), q
        assert q.ops == 0, q        # the tick's own count (Stage 11+12 B4)
    # The count is live: the measured ticks that did not qualify (a due
    # step, an edge) called Python, and it counted them.
    assert _RUNS[n][1] > 0


@pytest.mark.parametrize("n", [8, 16])
def test_a_nothing_due_tick_enters_no_python_frame(n):
    events = profile_qualifying_ticks(n)
    # Nothing between aitree_tick_all's c_call and its c_return.
    assert [e for e in events if e.kind == "call"] == []


def test_bridge_free_walks_scale_with_ships():
    # Compared over the cases that qualify at both sizes, at least 5 of
    # them: the trees' phase keys come from process-global ObjIDs, so the
    # tests run before this file can move which ticks qualify (the exact
    # set is pinned on its own, above).
    eight = free_walks_per_qualifying_tick(8)
    sixteen = free_walks_per_qualifying_tick(16)
    common = sorted(set(eight) & set(sixteen))
    assert len(common) >= 5, common
    assert {case: sixteen[case] for case in common} == {
        case: 2 * eight[case] for case in common}


# -- edge-only walks (Stage 9+10 Task B7; spec §11 "Quiet pins") -------------
#
# Since Tasks B1 / B2 the activation and focus edges are the core's: a stock
# node's SetActive / SetInactive edge and its arrival / departure call
# Python only for a hook the rows say exists (SDK-forced: an SDK script's own
# GotFocus / LostFocus, a condition instance's Activate / Deactivate). THE
# SCENE: every qualifying case's tree under a test gate (a ConditionalAI with
# no EvalFunc over one TGCondition), the condition flipped before every
# measured tick, so each tick detaches or re-attaches the whole SDK subtree.
# A TICK IS EDGE-ONLY when, before it, no gated node of any tree is due (its
# `ain_next_update_time` > game time, every row of the tree, not just the
# active ones), and the rows it changed are edge fields only (and at least
# one). On such a tick: the walk enters no engine Python; every Python call
# it makes (python_calls) is a hook op (`focus_hook`, `condition_hook`), each
# one SDK hook frame entered directly; the only other ops are the root
# lists' keeps (`store_root_keep`, R10) and `unpin`; and a tree whose SDK
# scripts have no hook makes no CPython call at all.

#: The row fields an edge writes (and the gate's own status).
_EDGE_FIELDS = frozenset({
    "ain_is_active_in_tree", "ain_has_focus", "ain_got_focus_called",
    "ain_active", "ain_focused", "cond_active", "ain_status"})
#: The ops an edge-only walk may run: the hook ops (each one SDK call) and
#: the root lists' bookkeeping (no Python call).
_HOOK_OPS = ("focus_hook", "condition_hook")
_EDGE_OPS = frozenset(_HOOK_OPS + ("store_root_keep", "unpin"))
#: The SDK hooks an edge may call.
_HOOK_NAMES = ("GotFocus", "LostFocus", "Activate", "Deactivate")

EdgeTick = collections.namedtuple("EdgeTick", "script tick delta frames")


def _not_due_anywhere(snapshot, game_time):
    for _root, rows in snapshot:
        for row in rows.values():
            if ("ain_kind" in row and _gated(row)
                    and not row["ain_next_update_time"] > game_time):
                return False
    return True


def _changed_fields(before, after):
    out = set()
    for (_r0, rows0), (_r1, rows1) in zip(before, after):
        if rows0.keys() != rows1.keys():
            out.add("<rows>")
            continue
        for h, a in rows0.items():
            b = rows1[h]
            if a != b:
                out.update(k for k in a.keys() | b.keys()
                           if a.get(k) != b.get(k))
    return out


def _edge_scene(case, n):
    from engine.appc import ai_driver, native_combat
    from engine.appc.ai import ConditionalAI_Create, TGCondition
    from engine.appc.time_slice import g_kAIManager
    sdk_ai_world.retire_previous_side()
    native_combat.drain()
    g_kAIManager.clear()
    ships, target = sdk_ai_world.world(n_ships=n)
    conds = []
    for ship in ships:
        gate = ConditionalAI_Create(ship, "EdgeGate")
        cond = TGCondition()
        ai_fields.set(cond, "_status", 1)
        gate.AddCondition(cond)
        gate.SetContainedAI(sdk_ai_world.CASES[case](ship, target))
        ship.SetAI(gate)
        conds.append(cond)
    for i in range(WARM):
        ai_driver.tick_all_ai((i + 1) / 60.0)
    forwarder = ai_driver.tick_all_ai.__code__
    frames = []

    def prof(frame, event, arg):
        if (event == "call" and frame.f_back is not None
                and frame.f_back.f_code is forwarder):
            frames.append((frame.f_globals.get("__name__", ""),
                           frame.f_code.co_qualname))

    out = []
    for i in range(WARM, WARM + MEASURED):
        game_time = (i + 1) / 60.0
        for cond in conds:
            ai_fields.set(cond, "_status", 1 - ai_fields.attr(cond, "_status"))
        before = _snapshot([_root_of(s) for s in ships])
        due = not _not_due_anywhere(before, game_time)
        del frames[:]
        c0 = _h.aitree_bridge_counts()
        sys.setprofile(prof)
        try:
            ai_driver.tick_all_ai(game_time)
        finally:
            sys.setprofile(None)
        c1 = _h.aitree_bridge_counts()
        if due:
            continue
        changed = _changed_fields(
            before, _snapshot([_root_of(s) for s in ships]))
        if not changed or not changed <= _EDGE_FIELDS or \
                changed <= {"ain_status"}:
            continue
        out.append(EdgeTick(case, i, {k: c1[k] - c0[k] for k in c1
                                      if k not in _GAUGE_KEYS},
                            list(frames)))
    return out


_EDGE_RUNS = {}


def run_edge_scene(n):
    if n not in _EDGE_RUNS:
        from engine.appc import ai_driver
        mp = pytest.MonkeyPatch()
        try:
            mp.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", 0)
            ticks = []
            for case in sorted(QUALIFYING_CASES):
                ticks += _edge_scene(case, n)
        finally:
            mp.undo()
        _EDGE_RUNS[n] = ticks
    return _EDGE_RUNS[n]


def test_an_edge_only_walk_calls_python_only_for_an_sdk_hook():
    ticks = run_edge_scene(8)
    scripts = {t.script for t in ticks}
    # Not vacuous: the scene gives edge-only ticks on many trees, some with
    # an SDK hook on the edge and some with none.
    assert len(scripts) >= 5, sorted(scripts)
    hooked = {t.script for t in ticks
              if sum(t.delta[k] for k in _HOOK_OPS)}
    assert hooked and scripts - hooked, (sorted(hooked), sorted(scripts))
    for t in ticks:
        ops = {k for k, v in t.delta.items()
               if v and k not in _WALK_KEYS + ("held_ships", "python_calls")}
        assert ops <= _EDGE_OPS, t
        hooks = sum(t.delta[k] for k in _HOOK_OPS)
        # every Python call is one SDK hook, entered directly by the walk
        assert t.delta["python_calls"] == hooks == len(t.frames), t
        for module, qualname in t.frames:
            assert not (module.startswith("engine.") or module == "App"), t
            assert qualname.rsplit(".", 1)[-1] in _HOOK_NAMES, t


def test_an_edge_only_walk_with_no_sdk_hook_makes_no_python_call():
    ticks = run_edge_scene(8)
    quiet = [t for t in ticks if not sum(t.delta[k] for k in _HOOK_OPS)]
    assert quiet
    for t in quiet:
        assert t.delta["python_calls"] == 0, t
        assert t.frames == [], t


# -- the count sees every call: a source guard (our design) -------------------

_ROOT = Path(__file__).resolve().parents[2]
_AITREE_CC = _ROOT / "native" / "src" / "host" / "aitree.cc"
_HOST_BINDINGS_CC = _ROOT / "native" / "src" / "host" / "host_bindings.cc"
_WRITE_APPLY_H = _ROOT / "native" / "src" / "host" / "combat_write_apply.h"
#: The CPython C API's call entries (abstract.h / ceval.h / methodobject.h).
_CALL = re.compile(
    r"(py_call\()?\b(_?PyObject_(?:Call|Vectorcall)\w*|PyVectorcall_Call"
    r"|PyEval_Call\w*|PyCFunction_Call\w*)\s*\(")


def _code(text):
    """`text` with its comments and string literals blanked."""
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', '""', text,
                  flags=re.S)


def _uncounted_calls(text):
    """The call sites in `text` not wrapped in py_call() (THE PYTHON CALL
    COUNT, aitree.cc), and how many sites there are."""
    sites = _CALL.findall(_code(text))
    return [name for wrapped, name in sites if not wrapped], len(sites)


def test_every_call_into_python_in_the_host_walk_is_counted():
    """Every call aitree.cc makes into a Python callable is counted, so the
    pin's ``python_calls == 0`` covers every one (plan PF10): each
    PyObject_Call* / PyObject_Vectorcall* site is wrapped in py_call()."""
    bare, total = _uncounted_calls(_AITREE_CC.read_text(encoding="utf-8"))
    # the scan found the call sites (43 until Ruling OVR-1 slice 3 deleted
    # five: the activation_hook, condition_activate and condition_super ops'
    # calls and the by-name call of _ensure_select_target_initialized; and
    # one more, phase_key's GetObjID: the ONE C read, Ruling OVR-2; and the
    # root end's by-name call of fire_ai_done; and, slice 3e, the
    # preprocess step's by-name call of _sync_fire_script_target_subsystem,
    # now its C function, still counted by hand; and, slice 4f, the
    # condition hook's by-name call of dev_mode.log_swallowed, now the C log,
    # still counted by hand; and, checkpoint A sweep A8c-4b (95b334ed5),
    # two more retired to C: plain_step's by-attribute GetScriptInstance and
    # detach_by_attributes' by-attribute HasFocus are now the node's C
    # functions through method_table::call_native, which this scan does not
    # match -- both still sit inside py_call(), so a double's attribute call
    # there is counted; and, 20-Z Z-C1a (bc67fbd63), count_no_row's by-name
    # call of native_combat._log_once, now THE ONCE TABLE's C
    # dev_log::log_once, which makes no Python call)
    assert total >= 31, total
    assert bare == [], bare
    # The roster's lookup of a ship that left every set (host_bindings.cc
    # `registered`) makes NO call since Stage 7e Task 3: it reads the row
    # object table in C (combat_write_apply.h `rowobj`), whose lookups make
    # none either. (Until then it was `_registry.get`, counted.)
    hb = _code(_HOST_BINDINGS_CC.read_text(encoding="utf-8"))
    body = hb[hb.index("PyObject* registered(std::int64_t handle)"):]
    body = body[:body.index("\n}\n")]
    assert "rowobj::get(" in body
    assert _uncounted_calls(body) == ([], 0)
    header = _code(_WRITE_APPLY_H.read_text(encoding="utf-8"))
    table = header[header.index("namespace rowobj {"):]
    assert _uncounted_calls(table) == ([], 0)


def test_the_call_site_scan_bites():
    assert _uncounted_calls("Ref r(PyObject_CallNoArgs(f));") == (
        ["PyObject_CallNoArgs"], 1)
    assert _uncounted_calls("Ref r(py_call(PyObject_Vectorcall(f, a, 2, 0)));"
                            ) == ([], 1)
    assert _uncounted_calls("x = PyObject_VectorcallMethod(n, a, 1, 0);")[0]
    assert _uncounted_calls("// PyObject_CallNoArgs(f) in a comment") == (
        [], 0)
    assert _uncounted_calls('PyErr_SetString(e, "PyObject_Call(x)");') == (
        [], 0)
