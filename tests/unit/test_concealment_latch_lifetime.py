"""Lifetime of the per-(observer, target) lock-break latch.

`can_detect` writes a module-global latch so a broken lock needs a margin
(HYSTERESIS) to re-acquire. Two things about that global are properties of the
ENGINE, not of any one caller, and both are pinned here:

  * it must be cleared centrally between tests (tests/conftest.py's autouse
    `_reset_leakable_engine_globals`), not by whichever test remembers to; and
  * it must not outlive the ships it is about. Keyed on `id()`, a dead ship's
    entry could be inherited by an unrelated later object that CPython happens
    to allocate at the same address — silently granting it the easier
    `LOCK_BREAK_T - HYSTERESIS` re-acquisition threshold. That is HARDENING,
    not a live-bug fix: a real `ShipClass` is strongly pinned for the process
    lifetime by `engine/core/ids.py`'s `_registry`, so its `id()` is never
    recycled while the game runs. It is reachable for the plain non-TGObject
    observers/targets used below, and the point of the weak keying is that the
    latch no longer depends on that registry pin for its correctness.

The geometry below is chosen so the latch is BEHAVIOURALLY OBSERVABLE: at
x=180 in test_nebula_concealment's dense sphere the concealment sits inside the
hysteresis band (>= LOCK_BREAK_T - HYSTERESIS, < LOCK_BREAK_T), so the same
position answers True for a fresh pair and False for a latched one. Without a
band position every assertion here would pass for the wrong reason.
"""
import sys

import pytest

import App
from engine.appc import sensor_detection as sd
from tests.helpers.sensor_refusals import no_python_sensor_rules  # noqa: F401

import test_nebula_concealment as _tnc

# The subject is the PYTHON latch (`sd._broken`, the one a row-less pair
# uses): every test here asks about plain non-TGObject ships on purpose, so
# every query is a row-less one. (C runtime phase 2 Task 20: slice 20k-c
# deletes that latch and re-anchors this file on the native one.)
pytestmark = [pytest.mark.usefixtures("no_python_sensor_rules"),
              pytest.mark.expects_sensor_refusal]


class _Ship:
    """A plain (row-less) ship: a position and a set."""

    def __init__(self, name, x, y, z, set_):
        self._n, self._x, self._y, self._z, self._s = name, x, y, z, set_

    def GetName(self):
        return self._n

    def GetWorldLocation(self):
        return App.TGPoint3(self._x, self._y, self._z)

    def GetContainingSet(self):
        return self._s

# Inside the dense sphere, but far enough out that concealment lands between
# LOCK_BREAK_T - HYSTERESIS and LOCK_BREAK_T. Verified by
# test_the_band_position_really_is_in_the_hysteresis_band below.
_BAND_X = 180.0


def _latched_pairs() -> int:
    """How many (observer, target) pairs are currently latched.

    Counts PAIRS, not dictionary keys: an observer whose targets have all died
    keeps an entry holding an empty WeakSet until the observer itself dies, and
    that entry latches nothing.
    """
    return sum(len(targets) for targets in sd._broken.values())


def _scene():
    """Observer in clear space, one target at the nebula core. Neither models a
    sensor subsystem, so the `sensorless_range_gu` dial applies, and the
    observer sits close enough that range is never the reason a detection
    fails here -- both asserted below, not assumed."""
    sd.reset_concealment_state()
    pSet, _neb = _tnc._set_with_dense_nebula()
    observer = _Ship("E", 0.0, 0.0, 1000.0, pSet)
    target = _Ship("P", 0.0, 0.0, 0.0, pSet)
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
    id-recycling assertion below has something real to observe."""
    _pSet, observer, target = _scene()

    assert sd.can_detect(observer, target) is False   # core -> lock breaks
    target._x = _BAND_X                                # drift out to the band
    assert sd.can_detect(observer, target) is False    # still latched


# ── Central reset ────────────────────────────────────────────────────────────

def test_the_autouse_conftest_reset_clears_the_latch():
    """The latch must be cleared by tests/conftest.py's autouse
    `_reset_leakable_engine_globals`, alongside contact_index.reset().

    Before this, `reset_concealment_state()` was called only from
    host_loop.py's mission swap, so every test that broke a lock leaked it —
    and tests/unit/test_nebula_hides_contacts_from_ui.py worked around that
    locally with five hand-written calls instead. One mechanism, centrally.
    """
    _pSet, observer, target = _scene()
    assert sd.can_detect(observer, target) is False
    assert _latched_pairs() == 1                       # not vacuous

    sys.modules["tests.conftest"]._reset_leakable_engine_globals()

    assert _latched_pairs() == 0


# ── GC safety: no id() inheritance ───────────────────────────────────────────

def test_a_dead_target_drops_out_of_the_latch():
    """The latch holds no strong reference and does not outlive its target."""
    _pSet, observer, target = _scene()
    assert sd.can_detect(observer, target) is False
    assert _latched_pairs() == 1                       # not vacuous

    del target

    assert _latched_pairs() == 0


def test_a_dead_observer_drops_out_of_the_latch():
    _pSet, observer, target = _scene()
    assert sd.can_detect(observer, target) is False
    assert _latched_pairs() == 1                       # not vacuous

    del observer

    assert _latched_pairs() == 0
    assert len(sd._broken) == 0                        # the key goes too


def test_a_recycled_id_cannot_inherit_a_stale_latch():
    """A NEW object allocated at a dead contact's address must start unlatched.

    See the module docstring: this is hardening, and the recycle it drives is
    reachable for the plain non-TGObject fakes here, not for a real ShipClass
    (which `engine/core/ids.py`'s `_registry` pins for the process lifetime).

    CPython reuses the freed slot for the very next same-sized allocation, so
    this is constructible without waiting on chance: drop the last reference to
    the latched target and immediately build its replacement. If the address is
    not reused on this interpreter the test skips rather than passing vacuously.

    The replacement sits at the BAND position, where a fresh pair is detected
    and a latched one is not — so an inherited latch shows up as a False.
    """
    pSet, observer, target = _scene()
    assert sd.can_detect(observer, target) is False    # latch the pair
    dead_id = id(target)

    del target
    replacement = _Ship("Recycled", _BAND_X, 0.0, 0.0, pSet)
    if id(replacement) != dead_id:
        pytest.skip("CPython did not reuse the freed address on this run")

    assert sd.can_detect(observer, replacement) is True
