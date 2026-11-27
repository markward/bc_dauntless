"""The sensor kernel's TEST-ONLY seams (C runtime phase 2 Task 20, slice
20k-a; Ruling T20k-1 K-1):

* ``_h.sensor_test_set_local_concealment(obj, value_or_None)``: the local
  MetaNebula density the kernel reads at one real object, replaced. Every
  rule downstream of the sample still runs: the profile combine
  ``max(local, min(term, cap))``, the lock-break latch and its hysteresis,
  the range scaling. Keyed by the object's row HANDLE, so it is set after
  any ``forget_row`` and dropped with the row; cleared by
  ``_h.sensor_test_clear()`` (tests/helpers/in_flight.py TEST_SEAMS) and by
  ``combat_clear``.
* ``_h.sensor_query_counts()``: per query, the kernel's answers (a query
  asked from inside another, e.g. can_detect's own concealment sample, is
  counted too).
* ``_h.sensor_occ_state()``: how many sets hold an occlusion pair cache / a
  major-rock list, and the tick time (None until begin_tick).

Both writers are main thread only, the thread checked first.
"""
from tests.helpers import main_thread
import contextlib
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import sensor_detection as sd
from engine.appc import sensor_occlusion as occ
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from tests.helpers import sub_members as _sm
from tests.helpers.art_ship import RowlessObject
from tests.helpers.rocks import make_major_rock
from tests.helpers.rowless import forget_row
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: E402,F401

# Every sensor query here is answered by the native kernel
# (tests/helpers/sensor_refusals.py); a test whose subject is a query it
# does not answer is marked expects_sensor_refusal.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

QUERIES = ("blocked", "can_detect", "concealment_at",
           "effective_sensor_range", "in_reach", "is_hidden_by_cloak",
           "jammed")


def _ship(pSet, name, x, base_range=2000.0):
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(base_range)
    ship.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(ship, name)
    return ship


def _pair(distance=100.0):
    s = App.SetClass_Create()
    return s, _ship(s, "A", 0.0), _ship(s, "B", distance)


def _latched(a, b):
    return _h.sensor_kernel_latched(nc._h.handle_of(a), nc._h.handle_of(b))


@contextlib.contextmanager
def _off_main(monkeypatch):
    with monkeypatch.context() as mp:
        main_thread.name_main(mp, threading.get_ident() + 1)
        yield


# ── the local-concealment override ──────────────────────────────────────────

def test_the_override_is_the_local_density_of_one_object():
    _s, a, b = _pair()
    assert sd.concealment_at(b) == 0.0
    _h.sensor_test_set_local_concealment(b, 0.5)
    assert sd.concealment_at(b).hex() == (0.5).hex()
    assert sd.concealment_at(a) == 0.0            # per object
    _h.sensor_test_set_local_concealment(b, None)
    assert sd.concealment_at(b) == 0.0
    assert sd.counts()["python_rowless"] == 0     # the kernel answered


def test_the_latch_and_its_hysteresis_run_on_the_overridden_sample():
    _s, a, b = _pair()
    assert sd.can_detect(a, b) is True
    _h.sensor_test_set_local_concealment(b, sd.LOCK_BREAK_T + 0.05)
    assert sd.can_detect(a, b) is False
    assert _latched(a, b) is True
    # Inside the band [T - HYSTERESIS, T): a latched pair stays broken ...
    _h.sensor_test_set_local_concealment(b, sd.LOCK_BREAK_T - 0.03)
    assert sd.can_detect(a, b) is False
    assert _latched(a, b) is True
    # ... and re-acquires only below it.
    _h.sensor_test_set_local_concealment(
        b, sd.LOCK_BREAK_T - sd.HYSTERESIS - 0.01)
    assert sd.can_detect(a, b) is True
    assert _latched(a, b) is False
    # The same in-band value on an UNLATCHED pair detects.
    _h.sensor_test_set_local_concealment(b, sd.LOCK_BREAK_T - 0.03)
    assert sd.can_detect(a, b) is True


def test_the_range_scaling_runs_on_the_overridden_sample():
    """r * (1 - CONCEAL_K * c): 2000 GU of range at c = 0.2 is 1640."""
    _s, a, b = _pair(distance=1700.0)
    assert sd.can_detect(a, b) is True
    _h.sensor_test_set_local_concealment(b, 0.2)
    assert 2000.0 * (1.0 - sd.CONCEAL_K * 0.2) < 1700.0
    assert sd.can_detect(a, b) is False
    assert _latched(a, b) is False                # range, not a broken lock


def test_sensor_test_clear_drops_every_override():
    _s, a, b = _pair()
    _h.sensor_test_set_local_concealment(a, 0.4)
    _h.sensor_test_set_local_concealment(b, 0.5)
    _h.sensor_test_clear()
    assert sd.concealment_at(a) == 0.0
    assert sd.concealment_at(b) == 0.0


def test_the_override_does_not_follow_an_object_to_a_new_row():
    """Keyed by the row HANDLE, not the object: after a wipe (forget_row's)
    the same object's NEW row reads the real density, and the value must be
    set again. (That the wipe also ERASES the old entry cannot be seen from
    Python -- the old handle is unreachable either way; it is pinned by the
    kernel's gtest, SensorDetect.ConcealmentCombinesTheTestLocalValueWith
    TheProfileTerm.)"""
    s, a, b = _pair()
    c = _ship(s, "C", 50.0)
    _h.sensor_test_set_local_concealment(b, 0.5)
    assert sd.concealment_at(b) == 0.5              # the twin: it was set
    forget_row(c)
    assert nc._h.handle_of(b) is not None
    assert sd.concealment_at(b) == 0.0
    _h.sensor_test_set_local_concealment(b, 0.25)
    assert sd.concealment_at(b) == 0.25


@pytest.mark.parametrize("make", (object, lambda: None, RowlessObject,
                                  App.SetClass_Create))
def test_the_override_refuses_what_has_no_object_row(make):
    obj = make()
    with pytest.raises(ValueError) as e:
        _h.sensor_test_set_local_concealment(obj, 0.5)
    assert "no Object row" in str(e.value)


def test_the_override_refuses_a_ship_whose_row_is_forgotten():
    _s, a, b = _pair()
    forget_row(b)
    with pytest.raises(ValueError):
        _h.sensor_test_set_local_concealment(b, 0.5)


@pytest.mark.parametrize("name", ("sensor_test_set_local_concealment",
                                  "sensor_test_clear"))
def test_the_writers_are_main_thread_only_the_thread_first(monkeypatch, name):
    _s, a, b = _pair()
    _h.sensor_test_set_local_concealment(b, 0.5)
    # Arguments no conversion accepts: the thread check comes before them.
    bad = {"sensor_test_set_local_concealment": (object(), "x"),
           "sensor_test_clear": ()}[name]
    good = {"sensor_test_set_local_concealment": (b, 0.25),
            "sensor_test_clear": ()}[name]
    with _off_main(monkeypatch):
        for args in (bad, good):
            with pytest.raises(RuntimeError) as e:
                getattr(_h, name)(*args)
            assert str(e.value).startswith(name + ":"), e.value
    assert sd.concealment_at(b).hex() == (0.5).hex()      # nothing written
    getattr(_h, name)(*good)                              # main again: works
    assert sd.concealment_at(b) != 0.5


# ── the answer counts ───────────────────────────────────────────────────────

def _delta(before):
    now = _h.sensor_query_counts()
    return {k: now[k] - before[k] for k in now if now[k] != before[k]}


def test_query_counts_names_every_query():
    assert sorted(_h.sensor_query_counts()) == sorted(QUERIES)


def test_each_query_counts_its_own_answer():
    _s, a, b = _pair()
    occ.set_enabled(True)
    for query, ask in (
            ("concealment_at", lambda: sd.concealment_at(b)),
            ("effective_sensor_range", lambda: sd.effective_sensor_range(a)),
            ("is_hidden_by_cloak", lambda: sd.is_hidden_by_cloak(b)),
            ("jammed", lambda: sd.jammed(a, b)),
            ("blocked", lambda: occ.blocked(a, b))):
        before = _h.sensor_query_counts()
        ask()
        assert _delta(before) == {query: 1}, query


def test_a_query_asked_inside_another_is_counted_too():
    """In range, nothing hiding: can_detect asks the range, the occlusion
    and ONE concealment sample."""
    _s, a, b = _pair()
    occ.set_enabled(True)
    before = _h.sensor_query_counts()
    assert sd.can_detect(a, b) is True
    assert _delta(before) == {"can_detect": 1, "effective_sensor_range": 1,
                              "blocked": 1, "concealment_at": 1}
    before = _h.sensor_query_counts()
    assert sd.in_reach(a, b) is True
    assert _delta(before) == {"in_reach": 1, "effective_sensor_range": 1}


def test_a_handed_in_sample_is_not_taken_again():
    _s, a, b = _pair()
    before = _h.sensor_query_counts()
    assert sd.can_detect(a, b, concealment=0.0) is True
    assert "concealment_at" not in _delta(before)


def test_a_query_the_kernel_cannot_answer_is_not_counted():
    _s, a, b = _pair()
    stale = nc._h.handle_of(b)
    forget_row(b)
    before = _h.sensor_query_counts()
    with pytest.raises(ValueError):
        _h.sensor_kernel_concealment_at(stale, 0.0)
    with pytest.raises(ValueError):
        _h.sensor_kernel_can_detect(nc._h.handle_of(a), stale, 0.0, False)
    # can_detect asked the observer's range before it met the stale target.
    assert _delta(before) in ({}, {"effective_sensor_range": 1})
    assert "can_detect" not in _delta(before)


def test_sensor_test_clear_zeroes_the_counts():
    _s, a, b = _pair()
    sd.can_detect(a, b)
    assert _h.sensor_query_counts()["can_detect"] >= 1
    _h.sensor_test_clear()
    assert set(_h.sensor_query_counts().values()) == {0}


# ── the occlusion caches' state ─────────────────────────────────────────────

def test_occ_state_reads_the_caches_and_the_tick_time():
    occ.reset()
    assert _h.sensor_occ_state() == {"pair_sets": 0, "rock_sets": 0,
                                     "tick_time": None}
    occ.set_enabled(True)
    s, a, b = _pair()
    make_major_rock(s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
    occ.begin_tick(3.5)
    assert _h.sensor_occ_state()["tick_time"] == 3.5
    assert occ.blocked(a, b) is True
    assert _h.sensor_occ_state() == {"pair_sets": 1, "rock_sets": 1,
                                     "tick_time": 3.5}
    # A second set with no major rock: its (empty) rock list is cached, no
    # pair cache is made for it.
    _s2, c, d = _pair()
    assert occ.blocked(c, d) is False
    assert _h.sensor_occ_state() == {"pair_sets": 1, "rock_sets": 2,
                                     "tick_time": 3.5}
    occ.reset()
    assert _h.sensor_occ_state() == {"pair_sets": 0, "rock_sets": 0,
                                     "tick_time": None}


def test_the_value_is_converted_before_the_row_is_read():
    """A value whose __float__ runs Python that takes the object's row away
    (row-less via forget_rows, 3e Task 6): the setter converts FIRST and
    reads the handle after, so it refuses the now row-less object instead of
    writing under a handle the wipe invalidated."""
    _s, a, b = _pair()

    class _Wipes:
        def __float__(self):
            forget_row(b)
            return 0.5

    with pytest.raises(ValueError) as e:
        _h.sensor_test_set_local_concealment(b, _Wipes())
    assert "no Object row" in str(e.value)
    assert nc._h.handle_of(b) is None
    assert sd.concealment_at(a) == 0.0
