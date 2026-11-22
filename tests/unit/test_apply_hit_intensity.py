"""LIGHT (PP_LOW) phaser intensity: "disable, don't destroy".

Verified against the real BC engine via dev-console probe q05/q07: a LIGHT
phaser hit on an unshielded target deals 0% hull / 100% subsystem damage.
We model that with apply_hit(damage_hull=False):

- the hull takes NO condition damage (can never destroy via hull),
- subsystems still take their weighted splash share,
- the hull still reads as struck cosmetically — a scorch decal still fires —
  but the structural plating wear is suppressed (per user: scorching is
  fine, a breach hole is not).
"""
from tests.helpers import sub_members as _sm
import pytest

# Their targets are duck-typed fakes with no mirror row (native App layer
# Stage 3e Task 6: combat.apply_hit refuses those, damage_refusals no_row),
# so these pin the Python reference itself: the deleted combat._apply_hit,
# frozen as tests/helpers/oracle_apply_hit.py (C runtime phase 2 Task 12).
# tests/integration/test_native_damage_differential.py holds the native
# entry to that reference, step for step.
from tests.helpers.oracle_apply_hit import apply_hit  # the frozen reference (Task 12)
from engine.appc import hit_feedback
from engine.appc import damage_eligibility as de
from engine.appc.math import TGMatrix3, TGPoint3
import App


# --- apply_hit-level: hull condition suppression -------------------------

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
    def GetShields(self):       return None  # unshielded for these tests

    def DamageSystem(self, sub, amount, source=None):
        self.damage_log.append((sub.name, amount))
        _sm.put(sub, _condition=max(0.0, _sm.get(sub, '_condition') - amount))


@pytest.fixture
def restore_event_manager():
    orig = App.g_kEventManager.AddEvent
    yield
    App.g_kEventManager.AddEvent = orig


def _ship_with_sensor():
    hull = _FakeSub("Hull", TGPoint3(0, 0, 0), radius=1.0)
    sensor = _FakeSub("Sensors", TGPoint3(0.3, 0, 0), radius=0.28)
    return _FakeShip(hull=hull, subsystems=[hull, sensor]), hull, sensor


def test_light_intensity_spares_hull_but_damages_subsystem(restore_event_manager):
    ship, hull, sensor = _ship_with_sensor()
    apply_hit(ship, damage=100.0, hit_point=TGPoint3(0.3, 0.0, 0.0),
              source=None, normal=None, damage_hull=False)
    names = [n for n, _ in ship.damage_log]
    assert "Hull" not in names          # hull HP untouched on LIGHT
    assert hull.GetCondition() == 1000.0
    assert "Sensors" in names           # subsystem still disabled-damaged
    assert sensor.GetCondition() < 1000.0


def test_full_intensity_damages_hull_and_subsystem(restore_event_manager):
    ship, hull, sensor = _ship_with_sensor()
    apply_hit(ship, damage=100.0, hit_point=TGPoint3(0.3, 0.0, 0.0),
              source=None, normal=None, damage_hull=True)
    names = [n for n, _ in ship.damage_log]
    assert "Hull" in names
    assert hull.GetCondition() == 900.0
    assert "Sensors" in names


# --- dispatch-level: scorch decal fires, plating wear suppressed ----------

class _Pt:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


@pytest.fixture
def host(monkeypatch):
    """HIT_PRESENT's native body (Stage 9+10 Task D5), observed: the scorch
    decal and the structural phaser wear (its accumulated tick, flushed on
    the decal's emit), by instance."""
    from tests.helpers.hit_present_spy import observe
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)

    class _View:
        @property
        def decal_calls(self):
            return [a[0] for a, _k in calls.decals]

        @property
        def wear_calls(self):
            return [a[0] for a, _k in calls.body_wear + calls.wear]
    return _View()


@pytest.fixture
def wear_env(monkeypatch):
    from engine.appc import hull_wear
    from tests.helpers import game_clock
    game_clock.pin(monkeypatch, 100.0)
    hit_feedback.reset_decal_throttle()
    hull_wear.reset()
    de.reset()
    import _dauntless_host as _h
    iid = _h.create_instance(0)
    yield iid
    hit_feedback.reset_decal_throttle()
    hull_wear.reset()
    de.reset()
    _h.destroy_instance(iid)


def _dispatch(ship, iid, *, allow_structural_wear):
    from tests.helpers.hit_present_spy import present
    present(
        ship=ship, source=None, point=_Pt(1, 2, 3), normal=_Pt(0, 0, 1),
        damage=10.0, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=60.0, sub_transition=None,
        ship_instances={ship: iid},
        weapon_type="phaser", radius=0.2, persist_decal=True,
        allow_structural_wear=allow_structural_wear,
    )


def _ids(iids):
    return [(i.index, i.generation) for i in iids]


def test_light_hit_scorches_but_leaves_no_wear(wear_env, host):
    from tests.helpers.hit_present_spy import mark_eligible, ship as make_ship
    ship = make_ship("Light")
    mark_eligible(ship)
    _dispatch(ship, wear_env, allow_structural_wear=False)
    me = (wear_env.index, wear_env.generation)
    assert _ids(host.decal_calls) == [me]   # scorch decal still fires
    assert host.wear_calls == []           # but no structural wear


def test_full_hit_scorches_and_wears(wear_env, host):
    from tests.helpers.hit_present_spy import mark_eligible, ship as make_ship
    ship = make_ship("Full")
    mark_eligible(ship)
    _dispatch(ship, wear_env, allow_structural_wear=True)
    me = (wear_env.index, wear_env.generation)
    assert _ids(host.decal_calls) == [me]
    assert _ids(host.wear_calls) == [me]
