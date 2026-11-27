"""DamageSystem/DestroySystem route warp-core / hull zero-crossings to the
breach + cascade at the tick boundary (C runtime phase 2 Task 12 slice 3:
native/src/host/death_native.h THE CHECK, ruling M5): each write is followed by
effect_queue.boundary(), the boundary a test stands in for."""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc.objects import DamageableObject
from engine.appc import effect_queue, warp_core_breach, subsystem_cascade


class _Sub:
    def __init__(self, name, cond=100.0, critical=False, targetable=True):
        self.name = name
        self._c = cond
        self._max = cond
        self._crit = critical
        _sm.put(self, _targetable=targetable)
        _sm.put(self, _destroyed=False)

    def GetCondition(self):    return self._c
    def SetCondition(self, v): self._c = v
    def GetMaxCondition(self): return self._max
    def IsCritical(self):      return 1 if self._crit else 0
    def IsTargetable(self):    return 1 if _sm.get(self, '_targetable') else 0
    def SetDestroyed(self, v): _sm.put(self, _destroyed=bool(v))
    def IsDestroyed(self):     return _sm.get(self, '_destroyed')


class _Ship(DamageableObject):
    def __init__(self, hull, power):
        super().__init__()
        self._hull = hull
        self._power = power

    def GetHull(self):           return self._hull
    def GetPowerSubsystem(self): return self._power
    def IsDying(self):           return 0
    def IsDead(self):            return 0
    def SetDying(self, v):       pass


@pytest.fixture(autouse=True)
def _clean():
    effect_queue.reset()
    warp_core_breach.reset()
    subsystem_cascade.reset()
    yield
    effect_queue.reset()
    warp_core_breach.reset()
    subsystem_cascade.reset()


class _Live:
    """A queue read back at each use: the death check arms the breach and
    schedules the cascade through their C functions (C runtime phase 2
    Task 12 slice 3, death_native.h), so a module attribute is never
    called; the native tables are."""

    def __init__(self, read):
        self._read = read

    def __getitem__(self, i):
        return self._read()[i]

    def __eq__(self, other):
        return self._read() == other


def _spy(monkeypatch):
    armed = _Live(warp_core_breach.armed)
    scheduled = _Live(lambda: [e["ship"] for e in subsystem_cascade.entries()])
    return armed, scheduled


def test_warp_core_to_zero_arms_breach(monkeypatch):
    armed, scheduled = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("WarpCore", cond=50.0, critical=False)
    ship = _Ship(hull, power)
    ship.DamageSystem(power, 50.0)   # 50 -> 0, crosses
    effect_queue.boundary()
    assert ship is armed[0]
    assert scheduled == []


def test_warp_core_already_zero_does_not_rearm(monkeypatch):
    armed, _ = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("WarpCore", cond=0.0)
    ship = _Ship(hull, power)
    ship.DamageSystem(power, 10.0)   # 0 -> 0, no crossing
    effect_queue.boundary()
    assert armed == []


def test_hull_to_zero_schedules_cascade(monkeypatch):
    armed, scheduled = _spy(monkeypatch)
    hull = _Sub("Hull", cond=30.0)
    power = _Sub("WarpCore", cond=100.0)
    ship = _Ship(hull, power)
    ship.DamageSystem(hull, 30.0)    # 30 -> 0, crosses
    effect_queue.boundary()
    assert ship is scheduled[0]
    assert armed == []


def test_non_core_non_hull_subsystem_routes_nothing(monkeypatch):
    armed, scheduled = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("WarpCore", cond=100.0)
    sensors = _Sub("Sensors", cond=40.0)
    ship = _Ship(hull, power)
    ship.DamageSystem(sensors, 40.0)  # sensors -> 0, but neither core nor hull
    effect_queue.boundary()
    assert armed == [] and scheduled == []


def test_destroy_system_on_warp_core_arms_breach(monkeypatch):
    armed, _ = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("WarpCore", cond=100.0)
    ship = _Ship(hull, power)
    ship.DestroySystem(power)         # forced 100 -> 0, crosses
    effect_queue.boundary()
    assert ship is armed[0]


def test_non_targetable_power_plant_does_not_breach(monkeypatch):
    """An asteroid's hidden Power Plant (SetTargetable(0)) must not throw a
    warp-core explosion when the death cascade zeroes it."""
    armed, scheduled = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("Power Plant", cond=50.0, targetable=False)
    ship = _Ship(hull, power)
    ship.DamageSystem(power, 50.0)    # 50 -> 0, crosses, but not targetable
    effect_queue.boundary()
    assert armed == []
    assert scheduled == []


def test_non_targetable_power_plant_via_destroy_does_not_breach(monkeypatch):
    armed, _ = _spy(monkeypatch)
    hull = _Sub("Hull", cond=100.0)
    power = _Sub("Power Plant", cond=100.0, targetable=False)
    ship = _Ship(hull, power)
    ship.DestroySystem(power)         # forced kill (cascade path), still no breach
    effect_queue.boundary()
    assert armed == []


# ── Cloned-model warp radius (ConditionInRange consumer) ────────────────────

def test_has_cloned_model_returns_zero():
    """ConditionInRange's warp branch gates GetClonedModelRadius behind
    HasClonedModel(); Dauntless has no cloned-model override yet, so it
    returns 0 and callers fall back to GetRadius()."""
    obj = DamageableObject()
    assert obj.HasClonedModel() == 0


def test_get_cloned_model_radius_equals_get_radius():
    """The placeholder GetClonedModelRadius mirrors GetRadius so a direct
    caller (ConditionInRange) gets a sane radius rather than an error."""
    obj = DamageableObject()
    obj.SetRadius(42.5)
    assert obj.GetClonedModelRadius() == obj.GetRadius() == 42.5
