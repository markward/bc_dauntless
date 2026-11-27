"""Lifetime of the per-(observer, target) lock-break latch.

`can_detect` writes a latch so a broken lock needs a margin (HYSTERESIS) to
re-acquire. The latch is the native kernel's (sensor_state.h; the Python
weak dict it replaced is deleted, C runtime phase 2 Task 20 slice 20k-c).
Two things about it are properties of the ENGINE, not of any one caller,
and both are pinned here on real ships:

  * it must be cleared centrally between tests (tests/conftest.py's autouse
    `_reset_leakable_engine_globals`), not by whichever test remembers to; and
  * it must not outlive the ships it is about. It is keyed by mirror row
    handles, which carry a generation: a dead ship's row is freed, its
    pairs go with it (SensorState::drop_object), and a new ship -- even one
    given the freed slot -- has a different handle, so it can never inherit
    the easier `LOCK_BREAK_T - HYSTERESIS` re-acquisition threshold.

The geometry below is chosen so the latch is BEHAVIOURALLY OBSERVABLE: at
x=180 in test_nebula_concealment's dense sphere the concealment sits inside the
hysteresis band (>= LOCK_BREAK_T - HYSTERESIS, < LOCK_BREAK_T), so the same
position answers True for a fresh pair and False for a latched one. Without a
band position every assertion here would pass for the wrong reason.
"""
import sys

import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc
from engine.appc import sensor_detection as sd
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401

import test_nebula_concealment as _tnc

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

#: A real sensor-less ShipClass at a position in a set (name, x, y, z, set).
_Ship = _tnc._Ship

# Inside the dense sphere, but far enough out that concealment lands between
# LOCK_BREAK_T - HYSTERESIS and LOCK_BREAK_T. Verified by
# test_the_band_position_really_is_in_the_hysteresis_band below.
_BAND_X = 180.0


def _latched_pairs(*ships) -> int:
    """How many latched (observer, target) pairs the kernel holds that any of
    `ships` is in."""
    pairs = set()
    for ship in ships:
        pairs.update(map(tuple, _h.sensor_kernel_latch_pairs(nc._h.handle_of(ship))))
    return len(pairs)


def _scene_ships():
    pSet, _neb = _tnc._set_with_dense_nebula()
    observer = _Ship("E", 0.0, 0.0, 1000.0, pSet)
    target = _Ship("P", 0.0, 0.0, 0.0, pSet)
    return pSet, observer, target


def _scene():
    """Observer in clear space, one target at the nebula core. Neither models a
    sensor subsystem, so the `sensorless_range_gu` dial applies, and the
    observer sits close enough that range is never the reason a detection
    fails here -- both asserted below, not assumed."""
    sd.reset_concealment_state()
    pSet, observer, target = _scene_ships()
    assert sd.concealment_at(observer) == 0.0           # clear space
    # Worst-case range in the band: concealment just under LOCK_BREAK_T shrinks
    # the observer's range by (1 - CONCEAL_K * conceal). The band point must
    # still be inside it, or range -- not the latch -- decides the band tests.
    worst = sd.effective_sensor_range(observer) * (
        1.0 - sd.CONCEAL_K * sd.LOCK_BREAK_T)
    assert (_BAND_X ** 2 + 1000.0 ** 2) ** 0.5 < worst
    return pSet, observer, target


def test_the_band_position_really_is_in_the_hysteresis_band():
    """Anti-vacuity guard for the whole file."""
    pSet, _observer, target = _scene()
    band = _Ship("B", _BAND_X, 0.0, 0.0, pSet)

    conceal = sd.concealment_at(band)

    assert sd.LOCK_BREAK_T - sd.HYSTERESIS <= conceal < sd.LOCK_BREAK_T


def test_a_fresh_pair_in_the_band_is_detected():
    pSet, observer, _target = _scene()
    band = _Ship("B", _BAND_X, 0.0, 0.0, pSet)

    assert sd.can_detect(observer, band) is True


def test_a_latched_pair_in_the_band_is_not_detected():
    """The latch is what makes the band position answer differently, so every
    lifetime assertion below has something real to observe."""
    _pSet, observer, target = _scene()

    assert sd.can_detect(observer, target) is False   # core -> lock breaks
    target.SetTranslateXYZ(_BAND_X, 0.0, 0.0)          # drift out to the band
    assert sd.can_detect(observer, target) is False    # still latched


# ── Central reset ────────────────────────────────────────────────────────────

def test_reset_concealment_state_clears_the_latch():
    """The clear itself, on the same pair: latched at the core, moved to the
    band (where a latched pair is NOT detected, the test above), cleared,
    detected."""
    _pSet, observer, target = _scene()
    assert sd.can_detect(observer, target) is False
    assert _latched_pairs(observer, target) == 1       # not vacuous
    target.SetTranslateXYZ(_BAND_X, 0.0, 0.0)

    sd.reset_concealment_state()

    assert _latched_pairs(observer, target) == 0
    assert sd.can_detect(observer, target) is True


def test_the_autouse_conftest_reset_clears_the_latch(monkeypatch):
    """The latch must be cleared by tests/conftest.py's autouse
    `_reset_leakable_engine_globals`, alongside contact_index.reset().

    Before this, `reset_concealment_state()` was called only from
    host_loop.py's mission swap, so every test that broke a lock leaked it —
    and tests/unit/test_nebula_hides_contacts_from_ui.py worked around that
    locally with five hand-written calls instead. One mechanism, centrally.

    The central reset also takes the mirror down (every ship loses its row,
    and with it any latch), so "no latch afterwards" would say nothing here:
    what is pinned is that the reset CALLS the clear, which the test above
    shows clearing.
    """
    calls = []
    real = sd.reset_concealment_state
    monkeypatch.setattr(sd, "reset_concealment_state",
                        lambda: calls.append(1) or real())

    sys.modules["tests.conftest"]._reset_leakable_engine_globals()

    assert calls == [1]


# ── A dead ship's pairs go with its row ──────────────────────────────────────
#
# RETIRED with the Python weak dict they pinned (T20 slice 20k-c):
# test_a_dead_target_drops_out_of_the_latch,
# test_a_dead_observer_drops_out_of_the_latch and
# test_a_recycled_id_cannot_inherit_a_stale_latch asked plain non-TGObject
# fakes, whose `id()` CPython recycles; such an object has no latch at all now
# (tests/unit/test_sensor_rowless_counter.py::test_a_rowless_pair_has_no_latch).
# The property itself is the kernel's and is pinned there:
#   * a freed row's pairs and memo entries go with it, whether the row was
#     the pair's TARGET or its OBSERVER: native/tests/combat/
#     sensor_detect_test.cc SensorDetect.UnregisterDropsLatchAndMemo
#     (SensorState::drop_object; the dead-target and dead-observer tests);
#   * a handle is never issued twice, so a reissued slot cannot read an old
#     pair's latch: native/tests/combat/mirror_test.cc
#     Mirror.StaleHandleRejected (the recycled-id test).
