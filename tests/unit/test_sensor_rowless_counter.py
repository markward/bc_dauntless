"""Sensor queries count which rule answered (C runtime phase 1 clean-up, C1).

A registered pair is answered by the native kernel; a row-less object (a
torpedo is row-less by design), an int/bool optional argument and a probe
walk run the Python `_py_*` rule, which stays. Each branch is counted so
"0 / not 0" is measurable (`sensor queries:` profiler line). The answers
never change: every counted call is compared with the `_py_*` rule.
"""
from tests.helpers import sub_members as _sm
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_can_detect"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import sensor_detection as sd  # noqa: E402
from engine.appc import sensor_occlusion as occ  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import SensorSubsystem  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh():
    nc.reset()
    sd.reset_concealment_state()
    occ.reset()
    nc.configure({})
    sd.reset_counts()
    yield
    nc.reset()
    sd.reset_counts()


def _ship(pSet, name, x):
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    ship.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(ship, name)
    return ship


def _pair():
    s = App.SetClass_Create()
    return s, _ship(s, "a", 0.0), _ship(s, "b", 100.0)


def test_counts_shape_and_reset():
    c = sd.counts()
    assert set(c) == {"native", "python_rowless", "python_args",
                      "python_probe_walk", "fallbacks_valueerror"}
    assert all(v == 0 for v in c.values())


def test_registered_pair_counts_native():
    _s, a, b = _pair()
    got = sd.can_detect(a, b)
    c = sd.counts()
    assert got == sd._py_can_detect(a, b)
    assert c["native"] == 1
    assert c["python_rowless"] == c["python_args"] == 0
    sd.reset_counts()
    assert sd.counts()["native"] == 0


def test_rowless_ship_observer_has_no_native_record():
    """A ship observer with no row is counted Python, and that path reads
    its sensors through ShipClass's C getter, which refuses a ship with no
    native record (C runtime phase 2 Task 13, ruling T14-1; the row-less
    rule itself goes with Task 20's python_rowless == 0)."""
    _s, a, b = _pair()
    forget_row(a)
    sd.reset_counts()
    with pytest.raises(RuntimeError, match="the ship has no native record"):
        sd.can_detect(a, b)
    c = sd.counts()
    assert c["python_rowless"] >= 1
    assert c["python_args"] == 0


def test_int_optional_arg_counts_python_args():
    _s, a, b = _pair()
    got = sd.can_detect(a, b, dist_sq_gu=int(100 * 100))
    assert got == sd._py_can_detect(a, b, dist_sq_gu=int(100 * 100))
    c = sd.counts()
    assert c["python_args"] == 1
    assert c["python_rowless"] == 0


def test_probe_walk_counts_python_probe_walk(monkeypatch):
    _s, a, b = _pair()
    monkeypatch.setattr(sd, "_walking_probes", True)
    assert sd.can_detect(a, b) == sd._py_can_detect(a, b)
    assert sd.counts()["python_probe_walk"] == 1


def test_valueerror_fallback_counts(monkeypatch):
    _s, a, b = _pair()

    def boom(*args):
        raise ValueError("stale")
    monkeypatch.setattr(nc._h, "combat_can_detect", boom)
    assert sd.can_detect(a, b) == sd._py_can_detect(a, b)
    assert sd.counts()["fallbacks_valueerror"] == 1


def test_blocked_counts_on_the_same_dict():
    _s, a, b = _pair()
    assert occ.blocked(a, b) == occ._py_blocked(a, b)
    assert sd.counts()["native"] == 1
    forget_row(a)
    sd.reset_counts()
    assert occ.blocked(a, b) == occ._py_blocked(a, b)
    assert sd.counts()["python_rowless"] == 1


def test_reset_mission_state_resets_counts():
    _s, a, b = _pair()
    sd.can_detect(a, b)
    from engine import host_loop
    host_loop.reset_mission_state()
    assert sd.counts()["native"] == 0


def test_profiler_line():
    from engine.core import frame_profiler
    sd.reset_counts()
    sd._COUNTS["python_rowless"] += 1
    assert frame_profiler._sensor_queries_lines() == [
        "  sensor queries: native 0, python rowless 1, args 0, probe 0, "
        "valueerror 0"]


def _raising(monkeypatch, name):
    def boom(*args):
        raise ValueError("stale")
    monkeypatch.setattr(nc._h, name, boom)


def test_valueerror_fallback_on_jammed_is_not_also_rowless(monkeypatch):
    _s, a, b = _pair()
    want = sd._py_jammed(a, b)
    _raising(monkeypatch, "combat_jammed")
    sd.reset_counts()
    assert sd.jammed(a, b) == want
    c = sd.counts()
    assert c["fallbacks_valueerror"] == 1
    assert c["python_rowless"] == 0


def test_valueerror_fallback_on_effective_range_is_not_also_rowless(
        monkeypatch):
    _s, a, _b = _pair()
    want = sd._py_effective_sensor_range(a)
    _raising(monkeypatch, "combat_effective_sensor_range")
    sd.reset_counts()
    assert sd.effective_sensor_range(a) == want
    c = sd.counts()
    assert c["fallbacks_valueerror"] == 1
    assert c["python_rowless"] == 0
