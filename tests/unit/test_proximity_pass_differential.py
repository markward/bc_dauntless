"""The proximity pass differential (native App layer Stage 8, Tasks 8c.1-8c.3).

`tests/helpers/proximity_pass_oracle.py` is the frozen proximity pass
(engine/appc/proximity_table.py:30-236 and test_proximity_table.py's
`_reference_pass`, verbatim); `tests/helpers/proximity_pass_diff.py` drives
seeded, re-entrant op sequences and named door cases through any
implementation in ``proximity_pass_diff.IMPLS`` and returns a comparable
trace. Here the oracle is compared with ``live`` (whatever
engine/appc/proximity_table.py runs today), and the SDK-visible part of
live with ``reference`` (the old pass, set by set); later 8c tasks move the
epoch and the loop into C, and this file stays the authority (spec section
4).

From 8c.2 every set door touches (``proximity_table.touch_sets``) and the
manager swap is checked at a pass's start, where the frozen pass keyed its
table instead. A set door mid-pass therefore makes live finish the old way
where the frozen pass carried on from its table, so live's mechanics and
lifetime rows can differ from the frozen oracle's by design (controller
ruling for 8c.2). Live is compared row for row with ``touching``, the frozen
oracle whose set doors touch (8c.1 review M2), and on the SDK-visible rows
with the frozen oracle itself; ``touching`` and the frozen oracle must agree
on those rows too (touching changes no fire).

From 8c.3 live's pass loop is C (``_h.proximity_pass``); the harness logs
its mechanics through the callables it registers (``proximity_table.
install_pass``) and asserts that the audit really checked the C-held table.

From 8c.4 the oracle side is also RECORDED (tests/fixtures/
proximity_pass_vectors.json.gz; tests/unit/test_proximity_pass_vectors.py
replays live against it). At 8.end the oracle is retired and the vectors
are the contract (spec section 4).

Seed count: ``DAUNTLESS_PROXIMITY_PASS_SEEDS`` (default 600), first seed
``DAUNTLESS_PROXIMITY_PASS_SEED0`` (default 0), ops per seed
``DAUNTLESS_PROXIMITY_PASS_OPS`` (default 200); the reference mode runs
``DAUNTLESS_PROXIMITY_PASS_REF_SEEDS`` (default 250) seeds and the gc mode
``DAUNTLESS_PROXIMITY_PASS_GC_SEEDS`` (default 100), from the same first
seed.
"""
from __future__ import annotations

import ast
import gc
import os
from pathlib import Path

import pytest

from tests.helpers import proximity_pass_diff as diff
from tests.helpers import proximity_pass_oracle as oracle

_ROOT = Path(__file__).resolve().parents[2]

_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_SEEDS", "600"))
_SEED0 = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_SEED0", "0"))
_OPS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_OPS", "200"))
_REF_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_REF_SEEDS", "250"))
_GC_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_GC_SEEDS", "100"))


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- the oracle is today's pass, verbatim ----------------------------------

def _defs(src):
    out = {}
    for node in ast.parse(src).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
            out[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target])
            for t in targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node
    return out


def test_oracle_bodies_match_the_python_still_in_proximity_table():
    """Every FROZEN name still Python in proximity_table.py (not PORTED) is
    the same AST, docstrings included; `_reference_pass` is the same AST as
    test_proximity_table.py's."""
    live = _defs((_ROOT / "engine/appc/proximity_table.py").read_text())
    ref = _defs((_ROOT / "tests/unit/test_proximity_table.py").read_text())
    frozen = _defs(Path(oracle.__file__).read_text())
    mismatched, checked = [], 0
    for name in oracle.FROZEN:
        if name in oracle.PORTED:
            continue
        checked += 1
        if name not in live or ast.dump(live[name]) != ast.dump(frozen[name]):
            mismatched.append(name)
    assert not mismatched, mismatched
    assert checked == len(oracle.FROZEN) - len(oracle.PORTED)
    assert ast.dump(ref["_reference_pass"]) == ast.dump(frozen["_reference_pass"])


def test_oracle_imports_nothing_it_replaces():
    """Only the store's native pair test, ObjectClass (location_is_stored's
    identity), App (the set manager) and array: never proximity_table or
    planet (spec section 4, "importing nothing it replaces")."""
    tree = ast.parse(Path(oracle.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"array", "engine.appc.transform_store",
                        "engine.appc.objects", "App"}, imported


def test_each_side_runs_only_its_own_table(monkeypatch):
    """The oracle run never builds the live table, and the live run never
    the oracle's: the two traces come from two passes."""
    from engine.appc import proximity_table

    def boom(*_a):
        raise AssertionError("the other side's table was built")
    with monkeypatch.context() as mp:
        mp.setattr(proximity_table, "_build", boom)
        diff.run(1, "oracle", n_ops=60)
    with monkeypatch.context() as mp:
        mp.setattr(proximity_table, "_build", boom)
        diff.run(1, "touching", n_ops=60)
    with monkeypatch.context() as mp:
        mp.setattr(oracle, "_build", boom)
        diff.run(1, "live", n_ops=60)


def test_the_oracle_has_its_own_epoch_and_table():
    from engine.appc import proximity_table
    assert oracle.touch is not proximity_table.touch
    assert oracle._Table is not proximity_table._Table
    assert oracle._WHOLE_CHECK is not proximity_table._WHOLE_CHECK
    was = proximity_table.epoch()
    oracle.touch()
    assert proximity_table.epoch() == was


# -- named cases: the doors, P1-P5 ------------------------------------------

def _check_case_rows(name, trace, must, must_not, who):
    missing = diff.missing_in_order(trace, must)
    assert missing is None, "%s (%s): missing (in order) %r" % (
        name, who, missing)
    bad = diff.violated(trace, must_not)
    assert bad is None, "%s (%s): unexpected %r" % (name, who, bad)
    assert trace[-1] == diff.EMPTY_END, (who, trace[-1])


@pytest.mark.parametrize("name", sorted(diff.CASES))
def test_named_case_matches_the_oracle(name):
    """The frozen oracle meets its own expectations (unchanged since 8c.1);
    live meets its own, matches ``touching`` row for row and the frozen
    oracle on the SDK-visible rows. A planted case (a write behind every
    door) is the audit's control: only its frozen expectations are pinned
    here."""
    case = diff.CASES[name]
    frozen = diff.run_case(name, "oracle")
    _check_case_rows(name, frozen, case["must"], case["must_not"], "frozen")
    if case["planted"]:
        return
    live = diff.run_case(name, "live")
    _check_case_rows(name, live, case["must_live"],
                     () if case["frozen_stale"] else case["must_not"], "live")
    _assert_same(live, diff.run_case(name, "touching"), name + " vs touching")
    if not case["frozen_stale"]:
        _assert_same(diff.sdk_view(live), diff.sdk_view(frozen),
                     name + " (SDK rows) vs frozen")


def test_a_frozen_stale_case_really_differs_from_the_frozen_pass():
    """The raw manager write mid-pass: the frozen pass misses C1's fire on
    that pass (its table holds S1's old list), the old pass and live do
    not."""
    name = "pm_raw_swap_with_check_mid_pass"
    live = diff.sdk_view(diff.run_case(name, "live"))
    assert diff.first_difference(
        live, diff.sdk_view(diff.run_case(name, "oracle")))
    _assert_same(live, diff.sdk_view(diff.run_case(name, "reference")), name)


@pytest.mark.parametrize("name", sorted(n for n, c in diff.CASES.items()
                                         if c["ref"] and not c["planted"]))
def test_named_case_fires_what_the_old_pass_fired(name):
    a = diff.sdk_view(diff.run_case(name, "live"))
    b = diff.sdk_view(diff.run_case(name, "reference"))
    _assert_same(a, b, name)


@pytest.mark.parametrize("name", sorted(n for n, c in diff.CASES.items()
                                         if c["ref"] and not c["frozen_stale"]))
def test_named_case_frozen_fires_what_the_old_pass_fired(name):
    """The frozen pass against the old one (planted cases included: an
    append that skipped touch is caught by the frozen key)."""
    a = diff.sdk_view(diff.run_case(name, "oracle"))
    b = diff.sdk_view(diff.run_case(name, "reference"))
    _assert_same(a, b, name)


# -- the seeded fuzz ----------------------------------------------------------

def _finishes(trace):
    return sum(1 for r in trace if r[0] == "finish")


def test_seeded_fuzz_matches_the_oracle():
    """Live against ``touching``: every row (the fires, the handlers'
    actions, the table's builds, reports, runs and finishes, the state after
    every op, lifetime). Live, ``touching`` and the frozen oracle on the
    SDK-visible rows. Over these seeds a set door mid-pass really does make
    live's mechanics part from the frozen pass's (the seeds the SDK-row
    comparison is about), and the audit, which now covers the set doors
    ("ids"), flags nothing."""
    stats = diff.Stats()
    parted = 0
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS, stats=stats)
        t = diff.run(seed, "touching", n_ops=_OPS)
        f = diff.run(seed, "oracle", n_ops=_OPS)
        _assert_same(a, t, "seed %d vs touching" % seed)
        sa, sf = diff.sdk_view(a), diff.sdk_view(f)
        _assert_same(sa, sf, "seed %d (SDK rows) vs frozen" % seed)
        _assert_same(diff.sdk_view(t), sf, "seed %d touching vs frozen" % seed)
        # A seed where a set door mid-pass made live finish the old way
        # where the frozen pass went on from its table.
        parted += _finishes(a) > _finishes(f)
        assert a[-1] == diff.EMPTY_END, (seed, a[-1])
        assert f[-1] == diff.EMPTY_END, (seed, f[-1])
    assert stats.audit_failures == [], stats.audit_failures[:5]
    # The audit really checked live's C-held table, before passes and from
    # inside the C loop's run callable (8c.1 review M1): never a silent
    # no-op.
    assert stats.counts["audit:checked"] > 0
    assert stats.counts["audit:checked_mid_pass"] > 0
    assert stats.counts["audit:rows_checked"] > 0
    assert parted >= max(1, _SEEDS // 6), parted   # 255 of the 600


def test_seeded_fuzz_fires_what_the_old_pass_fired():
    """P1 / P2 against the old pass itself (_reference_pass), in the mode
    it can run (no handler writes the current set dict in place): the
    SDK-visible rows of the table pass and of the old pass agree."""
    for seed in range(_SEED0, _SEED0 + _REF_SEEDS):
        a = diff.sdk_view(diff.run(seed, "live", n_ops=_OPS, ref_safe=True))
        b = diff.sdk_view(diff.run(seed, "reference", n_ops=_OPS,
                                   ref_safe=True))
        _assert_same(a, b, "ref seed %d" % seed)


def test_seeded_fuzz_covers_every_op_and_rule():
    """Over the default seeds the fuzz reaches every op, top level and in a
    handler, every set-dict write, and each rule's interesting case (a
    rerun report, a finish, mid-check too, _ALWAYS rows, nested fires, a
    condition dying mid-pass, a raise) at least a few times."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_SEEDS, 100)):
        diff.run(seed, "oracle", n_ops=_OPS, stats=stats)
    missing = [k for k in diff.COVERAGE_KEYS if stats.counts.get(k, 0) < 3]
    assert not missing, (missing, dict(stats.counts))


def test_ref_safe_mode_still_writes_set_dicts_in_handlers():
    """ref_safe forbids only in-place writes to the CURRENT dict while a
    pass runs: handlers still add, delete and assign sets elsewhere."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + min(_REF_SEEDS, 100)):
        diff.run(seed, "live", n_ops=_OPS, ref_safe=True, stats=stats)
    for k in ("act:new_set", "act:del_set", "act:dict_write",
              "act:assign_sets", "act:swap_mgr", "fire"):
        assert stats.counts.get(k, 0) >= 3, (k, dict(stats.counts))


# -- the gc mode ------------------------------------------------------------------

def test_gc_mode_fuzz_matches_the_oracle():
    """Automatic gc on at a low threshold: cyclic bodies the run dropped die
    wherever a collection lands, mid-pass included; live's traces and
    lifetime still agree with ``touching``, and its SDK rows with the frozen
    oracle's."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + _GC_SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS, gc_mode=True, stats=stats)
        t = diff.run(seed, "touching", n_ops=_OPS, gc_mode=True)
        f = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True)
        _assert_same(a, t, "gc seed %d vs touching" % seed)
        _assert_same(diff.sdk_view(a), diff.sdk_view(f),
                     "gc seed %d (SDK rows) vs frozen" % seed)
        assert a[-1] == diff.EMPTY_END, (seed, a[-1])
    missing = [k for k in diff.GC_COVERAGE_KEYS
               if stats.counts.get(k, 0) < 3]
    assert not missing, missing
    assert stats.audit_failures == [], stats.audit_failures[:5]
    assert stats.counts["audit:checked"] > 0
    assert stats.counts["audit:checked_mid_pass"] > 0


def test_gc_mode_trace_does_not_depend_on_when_collections_run():
    """The control that makes the gc mode fit for a port that allocates
    differently: one seed, automatic gc off and at three thresholds, gives
    one trace."""
    for seed in range(_SEED0, _SEED0 + min(_GC_SEEDS, 25)):
        ref = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True,
                       gc_threshold=None)
        for threshold in (diff.GC_THRESHOLD, (1, 1, 1), (50, 3, 3)):
            got = diff.run(seed, "oracle", n_ops=_OPS, gc_mode=True,
                           gc_threshold=threshold)
            _assert_same(ref, got, "seed %d at %r" % (seed, threshold))


def test_a_run_leaves_nothing_behind():
    import App
    from engine.appc import proximity_table
    mgr = App.g_kSetManager
    was = (gc.isenabled(), gc.get_threshold(), list(gc.callbacks),
           gc.get_freeze_count())
    em_had = "AddEvent" in App.g_kEventManager.__dict__
    for impl in ("live", "oracle", "touching", "reference"):
        diff.run(5, impl, n_ops=_OPS)
        diff.run(6, impl, n_ops=_OPS, gc_mode=True)
    assert App.g_kSetManager is mgr
    assert (gc.isenabled(), gc.get_threshold(), list(gc.callbacks),
            gc.get_freeze_count()) == was
    assert ("AddEvent" in App.g_kEventManager.__dict__) == em_had
    assert proximity_table._table is None and oracle._table is None
    assert proximity_table.touch.__module__ == "engine.appc.proximity_table"
    assert proximity_table.touch_sets.__module__ == "engine.appc.proximity_table"
    assert oracle.touch.__module__ == oracle.__name__
    assert oracle._build.__module__ == oracle.__name__
    assert proximity_table._run.__module__ == "engine.appc.proximity_table"
    # 8c.3: the C pass calls the module's own callables again, and no
    # report observer (live's run re-registers wrapped ones).
    import _dauntless_host as _h
    assert _h.proximity_installed() == (
        proximity_table._build_pass, proximity_table._run,
        proximity_table._finish_old_way, None)


# -- the key audit ----------------------------------------------------------------

def test_the_audit_runs_before_passes_and_mid_pass():
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + 20):
        diff.run(seed, "live", n_ops=_OPS, stats=stats)
    assert stats.counts["audit:checked"] > 1000
    assert stats.counts["audit:checked_mid_pass"] > 200
    assert stats.counts["audit:rows_checked"] > 1000


def test_the_audit_flags_a_check_list_append_that_skipped_touch():
    """Today's own guard, the len part of _key, as the audit sees it: a
    registration appended behind the epoch's back is flagged "len" (the
    planted path a deleted door touch would take)."""
    for name, first in (("append_skips_touch", ("pre", "len")),
                        ("append_skips_touch_mid_pass", ("run", "len"))):
        stats = diff.Stats()
        diff.run_case(name, "live", stats=stats)
        got = [(w, k) for w, k, _op in stats.audit_failures]
        assert got and got[0] == first, (name, got)
        assert {k for _w, k in got} == {"len"}, (name, got)


def test_the_content_audit_flags_a_stale_row():
    """A reused table must equal the frozen _build's table now: a radius
    written without SetRadius (no touch) is flagged "rows" before the next
    pass, and the stale table really misses the fire the old pass makes."""
    stats = diff.Stats()
    live = diff.run_case("radius_skips_touch", "live", stats=stats)
    assert [(w, k) for w, k, _op in stats.audit_failures] == [("pre", "rows")]
    ref = diff.run_case("radius_skips_touch", "reference")
    assert diff.first_difference(diff.sdk_view(live), diff.sdk_view(ref))


@pytest.mark.parametrize("door", sorted(diff.DOORS))
def test_full_audit_flags_no_set_door_now_that_each_touches(door):
    """8c.2 flipped this (8c.1's control): every set door, between passes
    and mid-pass, moves the epoch (or, the swap, is seen by the set-dict
    check), so live's audit, which now covers "ids", flags none of them.
    The frozen pass, which has no set doors, is the planted mutation "a
    sets-dict write that doesn't bump the epoch": with "ids" covered the
    audit flags every one of its door cases."""
    for name, where in (("door_%s" % door, "pre"),
                        ("door_%s_mid_pass" % door, "run")):
        stats = diff.Stats()
        diff.run_case(name, "live", stats=stats)
        assert stats.audit_failures == [], (name, stats.audit_failures)
        stats = diff.Stats()
        diff.run_case(name, "oracle", audit_covers=("len", "ids"),
                      stats=stats)
        kinds = {(w, k) for w, k, _op in stats.audit_failures}
        assert (where, "ids") in kinds or ("pre", "ids") in kinds, \
            (name, stats.audit_failures)


@pytest.mark.parametrize("door", sorted(set(diff.DOORS) - {"swap", "assign"}))
def test_the_audit_flags_a_set_door_whose_touch_is_deleted(door, monkeypatch):
    """The planted mutation on live itself: with ``touch_sets`` a no-op,
    every set door that writes in place is flagged "ids". (The swap and the
    ``_sets`` setter put a new dict in place, which the pass's set-dict
    check sees with or without a touch.)"""
    from engine.appc import proximity_table
    monkeypatch.setattr(proximity_table, "touch_sets", lambda: None)
    for name in ("door_%s" % door, "door_%s_mid_pass" % door):
        stats = diff.Stats()
        diff.run_case(name, "live", stats=stats)
        assert "ids" in {k for _w, k, _op in stats.audit_failures}, \
            (name, stats.audit_failures)


def test_the_audit_flags_a_raw_manager_write_behind_the_property():
    """L2: were a set's manager written behind the property (straight into
    its __dict__), live would miss it; the audit flags it "ids"."""
    def script(w):
        diff._scene(w)
        diff._check(w, w.sets[0], w.bodies[0], [w.bodies[1]], 150.0)
        diff._pass(w)
        s1 = w.sets[1]
        s1.__dict__["_proximity_manager"] = diff.planet.ProximityManager(s1)
        diff._pass(w)
    stats = diff.Stats()
    diff._run("live", script, stats)
    got = [(w, k) for w, k, _op in stats.audit_failures]
    assert got and got[0] == ("pre", "ids"), got
    assert {k for _w, k in got} == {"ids"}, got
