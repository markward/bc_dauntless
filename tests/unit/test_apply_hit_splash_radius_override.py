"""apply_hit(splash_radius=...) overrides the resolved R_hit.

A subsystem placed beyond the default phaser radius (0.15 GU) but inside an
explicit 1.3 GU override must be damaged only when the override is supplied.
"""
from tests.helpers import sub_members as _sm
# Their targets are duck-typed fakes with no mirror row (native App layer
# Stage 3e Task 6: combat.apply_hit refuses those, damage_refusals no_row),
# so these pin the Python reference itself: the deleted combat._apply_hit,
# frozen as tests/helpers/oracle_apply_hit.py (C runtime phase 2 Task 12).
# tests/integration/test_native_damage_differential.py holds the native
# entry to that reference, step for step.
from tests.helpers.oracle_apply_hit import apply_hit  # the frozen reference (Task 12)
from engine.appc.math import TGMatrix3, TGPoint3
import App


class _FakeSub:
    def __init__(self, name, pos, radius, max_condition=1000.0):
        self.name = name
        self._pos = pos
        _sm.put(self, _radius=radius)
        self._max = max_condition
        _sm.put(self, _condition=max_condition)

    def GetPosition(self):     return self._pos
    def GetRadius(self):       return _sm.get(self, '_radius')
    def GetCondition(self):    return _sm.get(self, '_condition')
    def GetMaxCondition(self): return self._max
    def IsDamaged(self):       return _sm.get(self, '_condition') < self._max
    def IsDisabled(self):      return False
    def IsDestroyed(self):     return False


class _FakeHull(_FakeSub):
    pass


class _FakeShip(App.TGEventHandlerObject):
    def __init__(self, hull, subsystems):
        super().__init__()
        self._hull = hull
        self._subs = list(subsystems)
        self._loc = TGPoint3(0.0, 0.0, 0.0)
        self._rot = TGMatrix3()
        self.damage_log = []

    def GetHull(self):          return self._hull
    def GetSubsystems(self):    return list(self._subs)
    def GetWorldLocation(self): return self._loc
    def GetWorldRotation(self): return self._rot
    def GetShields(self):       return None

    def DamageSystem(self, sub, amount, source=None):
        self.damage_log.append((sub.name, amount))
        _sm.put(sub, _condition=max(0.0, _sm.get(sub, '_condition') - amount))


def _names(ship):
    return [n for n, _ in ship.damage_log]


def test_default_radius_does_not_reach_distant_subsystem():
    hull = _FakeHull("Hull", TGPoint3(0, 0, 0), radius=1.0)
    far = _FakeSub("Far", TGPoint3(0.5, 0, 0), radius=0.1)
    ship = _FakeShip(hull=hull, subsystems=[hull, far])
    apply_hit(ship, 100.0, TGPoint3(0, 0, 0), source=None, normal=None)
    assert "Far" not in _names(ship)


def test_override_radius_reaches_distant_subsystem():
    hull = _FakeHull("Hull", TGPoint3(0, 0, 0), radius=1.0)
    far = _FakeSub("Far", TGPoint3(0.5, 0, 0), radius=0.1)
    ship = _FakeShip(hull=hull, subsystems=[hull, far])
    apply_hit(ship, 100.0, TGPoint3(0, 0, 0), source=None, normal=None,
              splash_radius=1.3)
    # The point of this test is REACH: the override radius pulls a subsystem
    # into the splash that the weapon's own radius would not have touched.
    assert "Far" in _names(ship)
    # Once inside, it takes the FULL damage. This used to assert the weighted
    # share, 100 * (0.9/1.3) ≈ 69.2 — BC offers every overlapping subsystem the
    # full damage and sums the residuals. See test_subsystem_takes_full_residual.
    far_amount = next(a for n, a in ship.damage_log if n == "Far")
    assert abs(far_amount - 100.0) < 1e-6
