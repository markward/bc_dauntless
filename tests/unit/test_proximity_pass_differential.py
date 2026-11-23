"""The proximity pass differential (native App layer Stage 8, Tasks 8c.1-8c.3
and 8.end).

`tests/helpers/proximity_pass_diff.py` drives seeded, re-entrant op
sequences and named door cases through the live pass (engine/appc/
proximity_table.py and the C pass, ``_h.proximity_pass``, since 8c.3; its
build too since Stage 11+12 B3) and
returns a comparable trace. The frozen Python pass it was compared with
(the oracle, and ``touching``, the oracle whose set doors touched) retired
at Stage 8.end: their traces are the recorded vectors, which
tests/unit/test_proximity_pass_vectors.py replays against live (spec
section 4). What stays here needs no oracle: live's SDK-visible rows against
``reference`` (the old pass, set by set, tests/unit/test_proximity_table.py
``_reference_pass``), each named case's own expectations, the fuzz's
coverage and lifetime, and the test-only audit (spec section 3.3, risk 2)
with its planted controls.

Seed count: ``DAUNTLESS_PROXIMITY_PASS_SEEDS`` (default 600), first seed
``DAUNTLESS_PROXIMITY_PASS_SEED0`` (default 0), ops per seed
``DAUNTLESS_PROXIMITY_PASS_OPS`` (default 200); the reference mode runs
``DAUNTLESS_PROXIMITY_PASS_REF_SEEDS`` (default 250) seeds and the gc mode
``DAUNTLESS_PROXIMITY_PASS_GC_SEEDS`` (default 100), from the same first
seed.
"""
from __future__ import annotations

import gc
import os

import pytest

from tests.helpers import proximity_pass_diff as diff

_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_SEEDS", "600"))
_SEED0 = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_SEED0", "0"))
_OPS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_OPS", "200"))
_REF_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_REF_SEEDS", "250"))
_GC_SEEDS = int(os.environ.get("DAUNTLESS_PROXIMITY_PASS_GC_SEEDS", "100"))


def _assert_same(a, b, what):
    where = diff.first_difference(a, b)
    assert where is None, "%s: %s" % (what, where)


# -- named cases: the doors, P1-P5 ------------------------------------------

def _check_case_rows(name, trace, must, must_not, who):
    missing = diff.missing_in_order(trace, must)
    assert missing is None, "%s (%s): missing (in order) %r" % (
        name, who, missing)
    bad = diff.violated(trace, must_not)
    assert bad is None, "%s (%s): unexpected %r" % (name, who, bad)
    assert trace[-1] == diff.EMPTY_END, (who, trace[-1])


@pytest.mark.parametrize("name", sorted(n for n, c in diff.CASES.items()
                                         if not c["planted"]))
def test_named_case_meets_its_live_expectations(name):
    """Live meets its own expectations (``must_live``, and ``must_not``
    unless the case is frozen-stale). Row for row against the retired
    oracle's side, the case replays in test_proximity_pass_vectors.py. A
    planted case (a write behind every door) is the audit's control: the
    audit tests below pin it."""
    case = diff.CASES[name]
    live = diff.run_case(name, "live")
    _check_case_rows(name, live, case["must_live"],
                     () if case["frozen_stale"] else case["must_not"], "live")


def test_a_frozen_stale_case_fires_as_the_old_pass_did():
    """The raw manager write mid-pass: the frozen pass missed C1's fire on
    that pass (its table held S1's old list); the old pass and live do
    not."""
    name = "pm_raw_swap_with_check_mid_pass"
    live = diff.sdk_view(diff.run_case(name, "live"))
    _assert_same(live, diff.sdk_view(diff.run_case(name, "reference")), name)


@pytest.mark.parametrize("name", sorted(n for n, c in diff.CASES.items()
                                         if c["ref"] and not c["planted"]))
def test_named_case_fires_what_the_old_pass_fired(name):
    a = diff.sdk_view(diff.run_case(name, "live"))
    b = diff.sdk_view(diff.run_case(name, "reference"))
    _assert_same(a, b, name)


# -- the seeded fuzz ----------------------------------------------------------

def test_seeded_fuzz_audit_flags_nothing():
    """Over the seeds the audit, which covers the set doors ("ids"), flags
    nothing, and every run lets go of everything (row for row against the
    retired oracle's side, the fuzz replays in
    test_proximity_pass_vectors.py)."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + _SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS, stats=stats)
        assert a[-1] == diff.EMPTY_END, (seed, a[-1])
    assert stats.audit_failures == [], stats.audit_failures[:5]
    # The audit really checked live's C-held table, before passes and from
    # inside the C loop's run callable (8c.1 review M1): never a silent
    # no-op.
    assert stats.counts["audit:checked"] > 0
    assert stats.counts["audit:checked_mid_pass"] > 0
    assert stats.counts["audit:rows_checked"] > 0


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
        diff.run(seed, "live", n_ops=_OPS, stats=stats)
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

def test_gc_mode_fuzz_lets_go_and_audits_clean():
    """Automatic gc on at a low threshold: cyclic bodies the run dropped die
    wherever a collection lands, mid-pass included; every run still lets go
    of everything and the audit flags nothing (row for row against the
    retired oracle's side: the gc-mode vectors)."""
    stats = diff.Stats()
    for seed in range(_SEED0, _SEED0 + _GC_SEEDS):
        a = diff.run(seed, "live", n_ops=_OPS, gc_mode=True, stats=stats)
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
        ref = diff.run(seed, "live", n_ops=_OPS, gc_mode=True,
                       gc_threshold=None)
        for threshold in (diff.GC_THRESHOLD, (1, 1, 1), (50, 3, 3)):
            got = diff.run(seed, "live", n_ops=_OPS, gc_mode=True,
                           gc_threshold=threshold)
            _assert_same(ref, got, "seed %d at %r" % (seed, threshold))


def test_a_run_leaves_nothing_behind():
    import App
    from engine.appc import proximity_table
    mgr = App.g_kSetManager
    was = (gc.isenabled(), gc.get_threshold(), list(gc.callbacks),
           gc.get_freeze_count())
    em_had = "AddEvent" in App.g_kEventManager.__dict__
    for impl in ("live", "reference"):
        diff.run(5, impl, n_ops=_OPS)
        diff.run(6, impl, n_ops=_OPS, gc_mode=True)
    assert App.g_kSetManager is mgr
    assert (gc.isenabled(), gc.get_threshold(), list(gc.callbacks),
            gc.get_freeze_count()) == was
    assert ("AddEvent" in App.g_kEventManager.__dict__) == em_had
    from tests.helpers import event_posts
    assert event_posts._SPIES == ()            # its post spy went with it
    import _dauntless_host as _h
    assert _h.proximity_table_rows() is None
    assert proximity_table.touch.__module__ == "engine.appc.proximity_table"
    assert proximity_table.touch_sets.__module__ == "engine.appc.proximity_table"
    assert proximity_table._run.__module__ == "engine.appc.proximity_table"
    # 8c.3: the C pass calls the module's own callables again, and no
    # report observer (live's run re-registers wrapped ones). Stage 11+12
    # B3: the build is C's, so there is no build callable.
    assert _h.proximity_installed() == (
        proximity_table._run, proximity_table._finish_old_way, None)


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
    """A reused table must equal the table _build makes now: a radius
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
    (The control that the audit flags a door that does not touch is
    test_the_audit_flags_a_set_door_whose_touch_is_deleted, on live.)"""
    for name in ("door_%s" % door, "door_%s_mid_pass" % door):
        stats = diff.Stats()
        diff.run_case(name, "live", stats=stats)
        assert stats.audit_failures == [], (name, stats.audit_failures)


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
