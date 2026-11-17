"""The AI sleep scheduler's invariants, bound to the REAL handlers.

tests/unit/test_ai_due_time_walking.py proves the scheduling CONTRACT, but it
proves it against a test double (`_handler`) installed into _DISPATCH_BY_TYPE
that makes its own _note_due calls. So the load-bearing invariant --

    every site that gates on `game_time >= ai._next_update_time` must call
    _note_due with that time, or its node oversleeps

-- was asserted only of the double, never of _tick_plain / _tick_preprocessing /
_tick_priority_list. The failure mode is SOFT: a missing _note_due costs at most
AI_MAX_SLEEP_TICKS of timeliness (~66 ms), so nothing goes red, no exception is
raised, and the only symptom is an AI that reacts slightly late. This project
has been bitten repeatedly by doubles that reimplemented the surface they were
standing in for (see the memory note "test doubles must mirror real surface"),
and this is exactly that shape.

So these tests drive the real handlers and count executions per simulated
second, with the sleep on and off. If sleeping delays anything, the counts
diverge.
"""
import ast
import pathlib
import re

import pytest

from engine.appc import ai_driver
from tests.helpers import ai_walk_spy
from tests.helpers import ai_walker_oracle as oracle
from tests.helpers.ai_rows import roster_sets
from engine.appc.ai import (ArtificialIntelligence, PlainAI, PreprocessingAI,
                            PriorityListAI)
from engine.appc.ai_driver import tick_all_ai, US_ACTIVE, US_DORMANT
from engine.core import ids as core_ids


TICK = 1.0 / 60.0


def _Ship(ai):
    """A real ShipClass named "S" carrying `ai` (the native roster reads the
    set index, whose ship flag is isinstance ShipClass)."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName("S")
    ship._ai = ai
    return ship


class _Script:
    """A leaf script with an explicit cadence, counting its own Updates."""

    def __init__(self, interval):
        self._interval = interval
        self.runs = 0

    def Update(self):
        self.runs += 1
        return US_ACTIVE

    def GetNextUpdateTime(self):
        return self._interval


class _Preprocessor:
    """A preprocessor with an explicit cadence, counting its own Updates."""

    def __init__(self, interval, result=None):
        self._interval = interval
        self._result = result
        self.runs = 0

    def PreUpdate(self):
        self.runs += 1
        return self._result

    def GetNextUpdateTime(self):
        return self._interval


@pytest.fixture(params=["python", "native"])
def drive(monkeypatch, request):
    """Run one ship's real AI tree through the real tick_all_ai, under each
    roster (phase 6 AI part 4: the native roster keeps every invariant)."""
    if request.param == "python":
        oracle.install(monkeypatch)

    def run(ai, ticks, max_sleep, start=0.0, on_walk=None):
        """`on_walk(game_time)`: called at each roster walk of the tree
        (tests/helpers/ai_walk_spy.py, either roster)."""
        ship = _Ship(ai)
        ai._ship = ship
        monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", max_sleep)
        # The roster is the real sets (both rosters read them: the oracle
        # through iter_non_rock_ships, the native one through the set index).
        roster_sets(monkeypatch, [("S", [ship])])
        now = [start]
        if on_walk is not None:
            ai_walk_spy.watch_roster_walks(
                monkeypatch, [ship], lambda _ship: on_walk(now[0]))
        for _ in range(ticks):
            now[0] += TICK
            tick_all_ai(game_time=now[0])
        return ship

    return run


# ── the invariant, against the real handlers ────────────────────────────────

@pytest.mark.parametrize("interval", [0.0, 0.05, 0.1, 0.2, 0.5])
def test_a_real_PlainAI_runs_as_often_asleep_as_awake(drive, interval):
    """_tick_plain's own gate, not a double's.

    Sleeping is only allowed to skip walks that would have executed NOTHING, so
    the number of script Updates in one simulated second must be identical with
    the scheduler on and off. Drop either _note_due in _tick_plain and the tree
    oversleeps past its own cadence, and these counts diverge.
    """
    awake = _Script(interval)
    asleep = _Script(interval)
    for script, max_sleep in ((awake, 0), (asleep, 4)):
        ai = PlainAI()
        ai._script_instance = script
        drive(ai, ticks=60, max_sleep=max_sleep)

    assert asleep.runs == awake.runs, (
        "a %.2f s-cadence PlainAI ran %d times asleep vs %d awake -- the sleep "
        "scheduler DELAYED it, which is the regression the per-site _note_due "
        "exists to prevent" % (interval, asleep.runs, awake.runs))


@pytest.mark.parametrize("interval", [0.0, 0.05, 0.1, 0.2, 0.5])
def test_a_real_PreprocessingAI_runs_as_often_asleep_as_awake(drive, interval):
    """Same invariant for _tick_preprocessing's cadence gate. FireScript is
    0.2 s and SelectTarget ~3.5 s, so this is the site that actually gates in
    a live battle."""
    awake = _Preprocessor(interval)
    asleep = _Preprocessor(interval)
    for pre, max_sleep in ((awake, 0), (asleep, 4)):
        ai = PreprocessingAI()
        ai.SetPreprocessingMethod(pre, "PreUpdate")
        drive(ai, ticks=60, max_sleep=max_sleep)

    assert asleep.runs == awake.runs, (
        "a %.2f s-cadence preprocessor ran %d times asleep vs %d awake"
        % (interval, asleep.runs, awake.runs))


def test_a_dormant_preprocessing_child_is_re_probed_as_promptly_asleep(drive):
    """_tick_priority_list's dormant re-probe gate (the _note_due_ret site).

    A PS_SKIP_DORMANT preprocessor under a PriorityListAI is re-probed once its
    own cadence is due -- that is what lets a ship whose target died re-engage.
    Nothing else in the tree knows that due time, so if the gate stops recording
    it the whole tree sleeps through the revival window.
    """
    counts = []
    for max_sleep in (0, 4):
        pre = _Preprocessor(0.1, result=PreprocessingAI.PS_SKIP_DORMANT)
        child = PreprocessingAI()
        child.SetPreprocessingMethod(pre, "PreUpdate")
        root = PriorityListAI()
        root.AddAI(child, 1)
        drive(root, ticks=60, max_sleep=max_sleep)
        assert child._status == US_DORMANT
        counts.append(pre.runs)

    assert counts[1] == counts[0], (
        "a dormant preprocessor was re-probed %d times asleep vs %d awake"
        % (counts[1], counts[0]))


def test_every_due_time_gate_in_the_driver_records_its_due_time():
    """Structural backstop for the invariant _note_due's comment claims.

    The behavioural tests above cover the three gates that exist today. This one
    covers the gate somebody adds next year: any comparison of `game_time`
    against a `_next_update_time` must sit in a function that also records that
    time, or its node can oversleep by up to AI_MAX_SLEEP_TICKS -- silently,
    because oversleeping raises nothing and fails no assertion.
    """
    # The walker lives in C++ now (the differential harness holds it equal to
    # the frozen Python reference), so the gates are looked for in the
    # REFERENCE (tests/helpers/ai_walker_oracle.py), and ai_driver itself must
    # hold none: a gate re-added there in Python would be a second walker.
    oracle_src = pathlib.Path(oracle.__file__).read_text(encoding="utf-8")
    driver_src = pathlib.Path(ai_driver.__file__).read_text(encoding="utf-8")
    tree = ast.parse(oracle_src)

    def _mentions(node, names):
        return any(isinstance(n, ast.Name) and n.id in names
                   for n in ast.walk(node))

    def _gates(node):
        for cmp_node in ast.walk(node):
            if not isinstance(cmp_node, ast.Compare):
                continue
            attrs = {n.attr for n in ast.walk(cmp_node)
                     if isinstance(n, ast.Attribute)}
            if "_next_update_time" in attrs and _mentions(cmp_node, {"game_time"}):
                return True
        return False

    gated = [fn.name for fn in ast.walk(tree)
             if isinstance(fn, ast.FunctionDef) and _gates(fn)]
    assert {"_tick_plain", "_tick_preprocessing"} <= set(gated), gated
    assert not [fn.name for fn in ast.walk(ast.parse(driver_src))
                if isinstance(fn, ast.FunctionDef) and _gates(fn)], (
        "ai_driver gates on game_time again: the walk is native")
    offenders = [fn.name for fn in ast.walk(tree)
                 if isinstance(fn, ast.FunctionDef) and _gates(fn)
                 and not _mentions(fn, {"_note_due", "_note_due_ret"})]
    assert not offenders, (
        "these functions gate on game_time vs _next_update_time without ever "
        "calling _note_due, so their nodes can oversleep: %r" % (offenders,))


_AITREE_CC = (pathlib.Path(__file__).resolve().parents[2]
              / "native" / "src" / "host" / "aitree.cc")
# The host's note-due helpers. The core's gates (native/src/combat/src/
# ai_walk.cc since Stage 5c Tasks 6-7) compare C doubles, which this
# Py_LT/LE/GT/GE scan does not look at: _unrecorded_core_gates below scans
# them.
_NOTE_DUE_CALLS = ("note_due_attr_stmt(", "note_due_value(")
_COMPARE_OPS = ("Py_LT", "Py_LE", "Py_GT", "Py_GE")


def _cc_functions(text):
    """(name, raw body, body with // comments removed) for every top-level
    function in aitree.cc. A function starts at the last column-0 line that
    opens a signature (an identifier, a `(`, not a `;`-ended declaration)
    before the column-0 `}` that closes it, so a signature continued over
    several lines is scanned too.

    Limitation: the due-time name and the comparison must sit in the same
    function. A gate that reads `next_update_time` in a helper and compares
    in its caller is not seen; keep gates in one function or exempt them."""
    out, start = [], None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if (line[:1].isalpha() and "(" in line
                and not line.rstrip().endswith(";")
                and not line.startswith(
                    ("namespace", "struct", "class", "enum", "extern"))):
            start = i
        elif line.startswith("}"):
            if start is not None:
                raw = "\n".join(lines[start:i + 1])
                code = "\n".join(l.split("//")[0] for l in lines[start:i + 1])
                out.append((lines[start].split("(")[0].split()[-1], raw, code))
            start = None
    return out


def _unrecorded_due_gates(text):
    """Functions that compare against `next_update_time` (the attribute name
    and a Py_LT/LE/GT/GE comparison in the same function) and neither call a
    note-due helper nor carry a `// due-gate-exempt: <reason>` comment."""
    bad = []
    for name, raw, code in _cc_functions(text):
        if "next_update_time" not in code:
            continue
        if not any(op in code for op in _COMPARE_OPS):
            continue
        if any(call in code for call in _NOTE_DUE_CALLS):
            continue
        if "// due-gate-exempt:" in raw:
            continue
        bad.append(name)
    return bad


def test_every_due_time_gate_in_aitree_cc_records_its_due_time():
    """The native twin of the structural backstop above. The walk is C++, so
    a gate added there is invisible to a scan of the frozen oracle: every
    function in native/src/host/aitree.cc that compares against
    `next_update_time` must also call one of the note-due helpers, or carry
    `// due-gate-exempt: <reason>`. (The leaf kinds' gates moved into the
    walk core in Stage 5c Task 6 and the priority list's in Task 7, so
    aitree.cc holds none today: the next test scans the core; this one
    keeps any new aitree.cc gate honest.)"""
    text = _AITREE_CC.read_text(encoding="utf-8")
    assert not _unrecorded_due_gates(text), (
        "these aitree.cc functions gate on _next_update_time without a "
        "note-due call, so their nodes can oversleep: %r"
        % (_unrecorded_due_gates(text),))


_AI_WALK_CC = (pathlib.Path(__file__).resolve().parents[2]
               / "native" / "src" / "combat" / "src" / "ai_walk.cc")
#: A gate in the walk core: the game time (`gt`) compared with a row's
#: `ain_next_update_time` by a C operator.
_CORE_GATE = re.compile(
    r"\bgt\s*(<=?|>=?)\s*[\w.>-]*ain_next_update_time"
    r"|ain_next_update_time\s*(<=?|>=?)\s*gt\b")


def _unrecorded_core_gates(text):
    """Walk-core functions that gate the game time on a row's due time more
    often than they call `note_due(` (each gate records its own due time:
    a second gate added beside a recorded one is caught too; Stage 5c Task
    9, the T8 review's parked follow-up) and carry no `// due-gate-exempt:
    <reason>`. Limitation: a gate on a local copy of the due time (`const
    double due = r->ain_next_update_time; ... gt < due`) is not seen."""
    return [name for name, raw, code in _cc_functions(text)
            if len(_CORE_GATE.findall(code)) > code.count("note_due(")
            and "// due-gate-exempt:" not in raw]


def test_every_due_time_gate_in_the_walk_core_records_its_due_time():
    """Stage 5c Tasks 6-7: `_tick_plain`'s and `_tick_preprocessing`'s
    gates, and `_tick_priority_list`'s dormant-child probe gate
    (`_note_due_ret(child._next_update_time) and game_time >= ...`), run in
    native/src/combat/src/ai_walk.cc. Each function there that compares the
    game time with a row's `ain_next_update_time` must call `note_due(`, or
    carry `// due-gate-exempt: <reason>`."""
    text = _AI_WALK_CC.read_text(encoding="utf-8")
    gated = [name for name, _raw, code in _cc_functions(text)
             if _CORE_GATE.search(code)]
    assert {"plain", "preprocessing_body", "priority_list_body"} <= set(gated), gated
    assert not _unrecorded_core_gates(text), _unrecorded_core_gates(text)
    # The scan bites: the notes removed, each gate is an offender.
    stripped = text.replace("note_due(r->ain_next_update_time);", "").replace(
        "note_due(c->ain_next_update_time);", "")
    assert {"plain", "preprocessing_body", "priority_list_body"} <= set(
        _unrecorded_core_gates(stripped))
    # ... and per gate: a second gate in a function whose first is recorded.
    two = ("int gate(Mirror& m, double gt) {\n"
           "    if (gt < r->ain_next_update_time) {\n"
           "        note_due(r->ain_next_update_time);\n    }\n"
           "    if (c->ain_next_update_time <= gt) return 1;\n}\n")
    assert _unrecorded_core_gates(two) == ["gate"]
    assert not _unrecorded_core_gates(two.replace(
        "return 1;", "{ note_due(c->ain_next_update_time); return 1; }"))
    assert not _unrecorded_core_gates(
        two.replace("{\n    if", "{\n    // due-gate-exempt: why\n    if", 1))


def test_the_aitree_cc_gate_scan_bites():
    text = _AITREE_CC.read_text(encoding="utf-8")
    fake = ("int gate(PyObject* ai) {\n%s\n"
            "    auto t = PyObject_GetAttr(ai, n->next_update_time);\n"
            "    return compare_owned(t, t, Py_GE);\n}\n")
    assert _unrecorded_due_gates(fake % "") == ["gate"]
    assert not _unrecorded_due_gates(fake % "    // due-gate-exempt: why")
    assert not _unrecorded_due_gates(fake % "    note_due_value(t);")
    multi = ("static int gate2(PyObject* ai,\n"
             "                 double now) {\n"
             "    auto t = PyObject_GetAttr(ai, n->next_update_time);\n"
             "    return compare_owned(t, t, Py_LT);\n}\n")
    assert _unrecorded_due_gates(multi) == ["gate2"]
    names = {name for name, _r, _c in _cc_functions(text)}
    assert {"eval_impl", "eval_entry", "write_memo"} <= names, (
        "multi-line signatures are not scanned")


# ── the measured waste the pre-gate note used to cause ──────────────────────

def test_a_node_that_just_ran_does_not_force_a_walk_on_the_very_next_tick(
        drive, monkeypatch):
    """The pre-gate _note_due used to record an ALREADY-PAST due time on the
    tick a node executes, pinning _walk_min_due to the past so the tree was
    walked again on the very next tick to discover nothing was due. Measured:
    287 walks for 96 runs at cap 4, where ~192 would do.

    Driven through the REAL _tick_plain -- a double reproducing the gate would
    only be testing itself. The roster's walks are counted where the roster
    makes them (tests/helpers/ai_walk_spy.py), not through a patched handler:
    a stock node type's handler is not looked up since Stage 5a Task 6a.
    """
    walks = []
    ai = PlainAI()
    ai._script_instance = _Script(0.5)      # 30 ticks: far past the 4-tick cap
    drive(ai, ticks=12, max_sleep=4,
          on_walk=lambda t: walks.append((t, ai._script_instance.runs)))

    ran_at = next(i for i, (_t, runs_before) in enumerate(walks)
                  if walks[i + 1][1] > runs_before) if len(walks) > 1 else None
    assert ran_at is not None and ran_at + 1 < len(walks), (
        "the node never executed, or never woke again: %r" % (walks,))
    gap = walks[ran_at + 1][0] - walks[ran_at][0]
    assert gap > 3.5 * TICK, (
        "the tree was walked again %.1f ticks after executing; a node that "
        "just rescheduled 0.5 s out should sleep the full 4-tick cap"
        % (gap / TICK))


# ── the dispatch cache ──────────────────────────────────────────────────────

def test_a_node_type_matching_no_handler_is_resolved_only_once(monkeypatch):
    """_resolve_dispatch legitimately answers None for a node type that matches
    nothing, and the cache read used to be a plain .get() -- so None-for-stored
    was indistinguishable from None-for-absent and such a type re-ran the whole
    ordered issubclass chain on EVERY visit. That is precisely the case the
    cache exists to kill, and it is invisible: the node still dispatches
    correctly, just slowly."""
    resolved = []
    real = ai_driver._resolve_dispatch

    def counting(node_type):
        resolved.append(node_type)
        return real(node_type)

    monkeypatch.setattr(ai_driver, "_resolve_dispatch", counting)

    class _Foreign(ArtificialIntelligence):
        """An ArtificialIntelligence subclass of no stock kind (NotStock;
        Stage 5c P7: every node the walk reaches has a row) -- matches no
        arm, so `_resolve_dispatch` answers None for it."""

        def __init__(self):
            super().__init__()
            self._contained_ai = None

    node = _Foreign()
    for _ in range(10):
        ai_driver.tick_ai(node, 0.0)
    ai_driver._DISPATCH_BY_TYPE.pop(_Foreign, None)

    assert resolved.count(_Foreign) == 1, (
        "the isinstance chain ran %d times for one unmatched node type"
        % resolved.count(_Foreign))


# ── constants that must not drift ───────────────────────────────────────────

def test_the_local_tick_seconds_matches_the_game_loop():
    """ai_driver keeps its own copy of the tick length because importing
    engine.core.loop here would cycle. Nothing pinned the two together, so a
    change to the game loop's rate would silently leave the AI scheduler
    computing sleeps against the old one."""
    from engine.core.loop import TICK_DELTA
    assert ai_driver._TICK_SECONDS == TICK_DELTA


# ── environment parsing ─────────────────────────────────────────────────────

def test_a_typo_in_the_sleep_env_var_falls_back_instead_of_killing_the_engine(
        monkeypatch):
    """DAUNTLESS_AI_MAX_SLEEP is parsed at import time. A bare int() there means
    `DAUNTLESS_AI_MAX_SLEEP=4x` takes the whole engine down with a ValueError
    during `import engine.appc.ai_driver` -- before any log, from a developer
    convenience knob."""
    monkeypatch.setenv("DAUNTLESS_AI_MAX_SLEEP", "4x")
    assert ai_driver._env_int("DAUNTLESS_AI_MAX_SLEEP", 4) == 4
    monkeypatch.setenv("DAUNTLESS_AI_MAX_SLEEP", "")
    assert ai_driver._env_int("DAUNTLESS_AI_MAX_SLEEP", 4) == 4
    monkeypatch.setenv("DAUNTLESS_AI_MAX_SLEEP", "0")
    assert ai_driver._env_int("DAUNTLESS_AI_MAX_SLEEP", 4) == 0
    monkeypatch.setenv("DAUNTLESS_AI_MAX_SLEEP", "7")
    assert ai_driver._env_int("DAUNTLESS_AI_MAX_SLEEP", 4) == 7
    monkeypatch.delenv("DAUNTLESS_AI_MAX_SLEEP")
    assert ai_driver._env_int("DAUNTLESS_AI_MAX_SLEEP", 4) == 4


# ── cross-test isolation of the two new process-lifetime caches ─────────────

def test_the_autouse_reset_clears_the_implements_and_dispatch_caches():
    """Both caches are keyed on a CLASS and live for the whole process.

    implements() answers from _IMPLEMENTS_CACHE and the walk's foreign-type
    lookup (_resolve_dispatch) from _DISPATCH_BY_TYPE, so a test that monkeypatches a class method -- or installs
    a stand-in handler, as two AI test modules do -- poisons every LATER test in
    the same process. Order-dependent, silent, and exactly the class of leak
    tests/conftest.py's autouse reset exists to close.
    """
    from tests import conftest

    class _Poison:
        pass

    core_ids._IMPLEMENTS_CACHE[_Poison] = {"GetShip": True}
    ai_driver._DISPATCH_BY_TYPE[_Poison] = lambda ai, t: US_ACTIVE

    conftest._reset_leakable_engine_globals()

    assert _Poison not in core_ids._IMPLEMENTS_CACHE, (
        "implements() would keep answering from a monkeypatched class")
    assert _Poison not in ai_driver._DISPATCH_BY_TYPE, (
        "a stand-in AI handler survives into unrelated later tests")


def test_the_autouse_reset_releases_the_node_types_the_walk_saw():
    """The native walk's per-type handler-kind cache (Stage 5a Task 6a, spec
    R9) holds a strong reference to every node type it has seen (5a spec R9):
    the reset drops them, so a test's own node class, walked once, is
    collectable after it. (A kind never changes for a type, so the clear is
    observable only through this release.)"""
    import gc
    import weakref
    from tests import conftest

    def make():
        class _Probe(PlainAI):
            pass
        node = _Probe()
        ai_driver.tick_ai(node, 0.0)
        return weakref.ref(_Probe)
    gone = make()
    conftest._reset_leakable_engine_globals()
    gc.collect()
    assert gone() is None, "the walk's kind cache still holds a test's class"
