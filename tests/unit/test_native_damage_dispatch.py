"""Which caller the native hit and condition chain stand in for, and when
they hand back to the Python reference (native damage Task 3; spec
2026-11-02-native-damage §3 goal 4).

With the switch on, combat.apply_hit, DamageableObject.DamageSystem and
ShipSubsystem._set_condition run the native chain (damage.h) unless the
hit's object is no ShipClass (is_ship_class 0) or an input cannot be named
natively; then the reference runs, and a fallback
leaves nothing changed. An instance attribute shadowing a method the chain
stands in for is not obeyed, on a hit or (Stage 3d §4.3, the Appc
contract; it used to hand back) a condition write or DamageSystem. Before
configure() every entry raises and nothing native runs (Stage 7a; there is
no switch). The bit-exact comparison is
tests/integration/test_native_damage_differential.py.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import combat
from engine.appc import effect_queue as eq
from engine.appc import native_combat as nc
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (HullSubsystem, SensorSubsystem,
                                    ShieldSubsystem, ShipSubsystem)
from tests.helpers.rowless import forget_row
from tests.helpers import obj_members  # noqa: E402

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_apply_hit"),
    reason="native damage bindings not built")



@pytest.fixture(autouse=True)
def _clean():
    nc.reset()
    eq.reset()
    yield
    nc.reset()
    eq.reset()


def _ship():
    ship = ShipClass_Create("Dispatch")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    sensor.SetRadius(0.5)
    sensor._position = TGPoint3(0.0, 1.0, 0.0)
    ship.SetSensorSubsystem(sensor)
    shields = ShieldSubsystem("Shield Generator")
    shields.SetMaxCondition(100.0)
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        shields.SetMaxShields(f, 100.0)
    ship.SetShieldSubsystem(shields)
    obj_members.put(ship, _radius=3.0)
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    return ship


def _hit(ship, damage=50.0):
    combat.apply_hit(ship, damage, TGPoint3(0.0, 1.0, 0.0), None,
                     bypass_shields=True)


def test_unconfigured_nothing_native_runs():
    """Before configure() (here the test-only _unconfigure) every entry
    raises and nothing native runs: there is no switch-off Python body
    (Stage 7a §2.4), and reset() keeps the mirror live (§2.3)."""
    ship = _ship()
    nc._unconfigure()
    for call in (lambda: _hit(ship),
                 lambda: ship.GetSensorSubsystem().SetCondition(10.0),
                 lambda: ship.DamageSystem(ship.GetHull(), 5.0)):
        with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
            call()
    assert nc.damage_counts() == dict.fromkeys(nc.damage_counts(), 0)
    assert ship.GetHull().GetCondition() == 500.0
    assert ship.GetSensorSubsystem().GetCondition() == 100.0


def test_on_every_entry_point_runs_native():
    ship = _ship()
    nc.configure({})
    _hit(ship)
    ship.GetSensorSubsystem().SetCondition(10.0)
    ship.DamageSystem(ship.GetHull(), 5.0)
    ship.GetSensorSubsystem().SetConditionPercentage(0.5)
    assert nc.damage_counts() == {"hits": 1, "conditions": 2,
                                  "damage_systems": 1, "fallbacks": 0}
    assert ship.GetHull().GetCondition() == 445.0
    assert ship.GetSensorSubsystem().GetCondition() == 50.0


def test_a_patched_function_is_not_honoured(monkeypatch):
    """A module function the native hit stands in for, patched: the hit
    stays native (spec Part A, phase 6 A3) and the patch is not called."""
    ship = _ship()
    nc.configure({})
    seen = []
    weight = combat._splash_weight

    def spy(*a):
        seen.append(a)
        return weight(*a)
    monkeypatch.setattr(combat, "_splash_weight", spy)
    _hit(ship)
    assert not seen and nc.damage_counts()["hits"] == 1
    assert nc.damage_counts()["fallbacks"] == 0


def test_a_patched_stock_method_is_not_honoured(monkeypatch):
    """A stock-class method the condition chain stands in for, patched: the
    write stays native (Part A, phase 6 A3)."""
    sensor = _ship().GetSensorSubsystem()
    nc.configure({})
    calls = []
    orig = ShipSubsystem.GetMaxCondition

    def spy(self):
        calls.append(self)
        return orig(self)
    monkeypatch.setattr(ShipSubsystem, "GetMaxCondition", spy)
    sensor.SetCondition(20.0)
    assert nc.damage_counts()["conditions"] == 1
    assert sensor.GetCondition() == 20.0


def test_an_instance_patch_on_the_ship_is_not_honoured():
    """Spec Part A (phase 6 follow-up 3): an instance attribute shadowing a
    ShipClass method the hit stands in for is not obeyed -- the hit stays
    native and the patch is never called."""
    ship = _ship()
    nc.configure({})
    got = []
    ship.DamageSystem = lambda sub, amt, src=None: got.append(amt)
    _hit(ship, 40.0)
    assert got == []
    assert nc.damage_counts()["hits"] == 1
    assert nc.damage_counts()["fallbacks"] == 0
    assert ship.GetHull().GetCondition() == 460.0


@pytest.mark.parametrize("where", ("sensors", "hull", "shields"))
def test_an_instance_patch_on_a_reachable_subsystem_is_not_honoured(where):
    """Spec Part A (phase 6 follow-up 3; it used to be obeyed, override-
    guard gap 1): an instance attribute shadowing a method the hit stands
    in for, on a subsystem the hit can reach -- an overlapped one, the
    hull, the shield generator -- is not looked for: the hit stays native
    and never calls it."""
    ship = _ship()
    nc.configure({})
    sub = {"sensors": ship.GetSensorSubsystem(), "hull": ship.GetHull(),
           "shields": ship.GetShields()}[where]
    got = []
    stock = type(sub).IsDestroyed

    def patched(_s=sub):
        got.append(_s.GetName())
        return stock(_s)
    sub.IsDestroyed = patched
    # Through the shields for their generator; past them for the others.
    bypass = where != "shields"
    combat.apply_hit(ship, 50.0, TGPoint3(0.0, 1.0, 0.0), None,
                     bypass_shields=bypass)
    assert nc.damage_counts()["hits"] == 1
    assert nc.damage_counts()["fallbacks"] == 0
    assert got == [], where


def test_apply_hit_hands_back_an_unrepresentable_target():
    """Representability, kept and now answered by the binding from the
    mirror (damage.h dmg_target_representable): a ship one of whose
    subsystems the mirror cannot name (the sensors have no row: row-less
    via forget_rows (3e Task 6)) is handed back, counted as a fallback,
    and the reference does the hit. The shields absorb it all, so the
    native hit itself would never walk the mount order: only the
    representability check hands it back."""
    ship = _ship()
    nc.configure({})
    sensor = ship.GetSensorSubsystem()
    forget_row(sensor)
    assert handle_of(sensor) is None
    faces = _shield_faces(ship)
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    assert nc.damage_counts()["hits"] == 0
    assert nc.damage_counts()["fallbacks"] == 1
    assert _shield_faces(ship) != faces             # the reference did it
    assert ship.GetHull().GetCondition() == 500.0   # all absorbed


def test_a_foreign_subsystem_class_is_not_honoured():
    """Stage 3b §4.2 (the Appc contract): a subclass's own
    GetConditionPercentage is not obeyed; the native chain writes the
    condition and the watcher reads the stock percentage."""
    class Odd(ShipSubsystem):
        def GetConditionPercentage(self):
            return 0.25
    odd = Odd("odd")
    odd.SetMaxCondition(100.0)
    nc.configure({})
    odd.GetConditionWatcher()
    odd.SetCondition(80.0)
    assert odd.GetConditionWatcher()._value == 0.8      # the stock reading
    assert nc.damage_counts()["conditions"] == 1
    assert nc.damage_counts()["fallbacks"] == 0


def test_a_foreign_watcher_raises_and_the_condition_write_stays_native():
    """Stage 3e spec §2.7: before it, a foreign watcher made the condition
    write run the reference; now its assignment raises (nothing changed)."""
    class Loud(FloatRangeWatcher):
        pass
    sensor = _ship().GetSensorSubsystem()
    nc.configure({})
    with pytest.raises(TypeError):
        sensor._condition_watcher = Loud(1.0)
    w = sensor.GetConditionWatcher()
    sensor.SetCondition(30.0)
    assert w._value == 0.3
    assert nc.damage_counts()["conditions"] == 1


def test_a_fallback_changes_nothing_natively(monkeypatch):
    """A native call that hands back part-way (here the hull is written,
    then the walk meets a subsystem the mirror cannot name) leaves the
    mirror and the queue as they were: the reference then does the hit
    once, and the audit agrees."""
    ship = _ship()
    nc.configure({})
    _h.combat_set_mount_order(handle_of(ship),
                              [nc.REF_UNREPRESENTABLE])
    _hit(ship, 30.0)
    # The reference's own DamageSystem calls (hull, sensors) run natively.
    assert nc.damage_counts() == {"hits": 0, "conditions": 0,
                                  "damage_systems": 2, "fallbacks": 1}
    assert ship.GetHull().GetCondition() == 470.0       # once, by Python
    eq.boundary()
    nc.push_mount_order(ship)
    nc.audit_mirror()
    assert nc.audit_failures() == []


def test_no_hit_point_runs_the_reference():
    ship = _ship()
    nc.configure({})
    with pytest.raises(AttributeError):     # the reference's own error
        combat.apply_hit(ship, 10.0, None, None, bypass_shields=True)
    assert nc.damage_counts()["hits"] == 0


def test_the_native_hit_presents_with_the_ship_rows_instance(monkeypatch):
    """Ruling R13, since Stage 9+10 Task D5: no map is handed over; the
    native hit's HIT_PRESENT carries whether its caller gave a map, and its
    body reads the ship row's obj_iid (the session map's door)."""
    from engine.appc import hit_feedback
    from tests.helpers.hit_present_spy import observe
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)
    ship = _ship()
    nc.configure({})
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None,
                     ship_instances={ship: 7}, bypass_shields=True)
    eq.boundary()
    assert nc.damage_counts()["hits"] == 1
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None,
                     ship_instances=None, bypass_shields=True)
    eq.boundary()
    assert [kw["ship_instances"] for kw in calls.hits] == [True, False]
    assert not hasattr(hit_feedback, "use_instances")


# ── A class patched after its rows were flagged (final review I-1) ─────────
#
# A row carries its class's rules (dmg_class / is_ship_class), computed once
# per class. The guard watches every class that has been flagged, and the cloak
# class whose IsCloaking / IsDecloaking cloak_shields_suspended calls: a
# class whose rules no longer match its cached verdict hands back.

def _shield_faces(ship):
    shields = ship.GetShields()
    return [shields.GetCurrentShields(f)
            for f in range(ShieldSubsystem.NUM_SHIELDS)]


def test_a_subclass_predicate_patched_after_its_rows_is_not_honoured(
        monkeypatch):
    """SensorSubsystem's rows were flagged with the leaf rules; IsDisabled
    replaced on the class afterwards. The class flags are first-sight (the
    mirror's), so the hit stays native and never calls the patch (spec Part
    A, phase 6 A3; the final review's probe asked for the opposite while a
    guard existed)."""
    ship = _ship()
    nc.configure({})
    _hit(ship, 1.0)
    assert nc.damage_counts()["hits"] == 1
    calls = []

    def disabled(self):
        calls.append(self)
        return 1
    monkeypatch.setattr(SensorSubsystem, "IsDisabled", disabled)
    _hit(ship, 1.0)
    assert nc.damage_counts()["hits"] == 2         # native
    assert nc.damage_counts()["fallbacks"] == 0
    assert not calls


def test_a_condition_write_ignores_a_subclass_patched_after_its_rows(
        monkeypatch):
    sensor = _ship().GetSensorSubsystem()
    nc.configure({})
    sensor.SetCondition(90.0)
    assert nc.damage_counts()["conditions"] == 1
    monkeypatch.setattr(SensorSubsystem, "IsDisabled", lambda self: 1)
    sensor.SetCondition(80.0)
    assert nc.damage_counts()["conditions"] == 2   # native (Part A)
    assert sensor.GetCondition() == 80.0


def _cloaked_ship(cloak):
    ship = _ship()
    ship.SetCloakingSubsystem(cloak)
    return ship


def test_the_cloak_class_patched_after_the_first_hit_is_not_honoured(
        monkeypatch):
    """cloak_shields_suspended reads IsCloaking / IsDecloaking: replaced on
    CloakingSubsystem after the first hit, the hit stays native and reads
    the mirrored cloak state (Part A, phase 6 A3): the shields still bite."""
    from engine.appc.subsystems import CloakingSubsystem
    ship = _cloaked_ship(CloakingSubsystem("Cloak"))
    nc.configure({})
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    assert nc.damage_counts()["hits"] == 1
    faces = _shield_faces(ship)
    monkeypatch.setattr(CloakingSubsystem, "IsCloaking", lambda self: 1)
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    assert nc.damage_counts()["hits"] == 2


def test_a_cloak_subclass_with_its_own_predicate_is_not_honoured():
    """Stage 3b §4.2 (the Appc contract): a cloak class whose IsCloaking is
    its own (a mod's) is walked as the stock cloak: the hit stays native and
    reads the mirrored cloak state, so the shields still bite."""
    from engine.appc.subsystems import CloakingSubsystem

    class Fading(CloakingSubsystem):
        def IsCloaking(self):
            return 1
    ship = _cloaked_ship(Fading("Cloak"))
    nc.configure({})
    faces = _shield_faces(ship)
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    assert nc.damage_counts()["hits"] == 1
    assert _shield_faces(ship) != faces


def test_an_instance_patch_on_the_cloak_is_not_honoured():
    """cloak_shields_suspended reads IsCloaking / IsDecloaking; an instance
    attribute shadowing one on the cloak is not obeyed (spec Part A, phase 6
    follow-up 3): the hit stays native and reads the mirrored cloak state,
    so the shields still bite."""
    from engine.appc.subsystems import CloakingSubsystem
    cloak = CloakingSubsystem("Cloak")
    ship = _cloaked_ship(cloak)
    nc.configure({})
    got = []
    cloak.IsDecloaking = lambda: got.append(1) or 1
    faces = _shield_faces(ship)
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    assert nc.damage_counts()["hits"] == 1
    assert got == []
    assert _shield_faces(ship) != faces


def _faces_after_one_hit(box):
    nc.reset()
    eq.reset()
    ship = _ship()
    ship._shield_hull_box = box
    nc.configure({})
    combat.apply_hit(ship, 10.0, TGPoint3(0.0, 1.0, 0.0), None)
    return _shield_faces(ship)


def test_a_nan_hull_box_half_extent_picks_the_references_face(monkeypatch):
    """_hull_box_for rejects only a half-extent <= 0, so a NaN one keeps
    the box (its deltas NaN: the last face); the native face choice reads
    it the same way (final review M-1). The reference: the Python damage
    path, every native entry refusing (k1_fight.refuse_native_damage)."""
    from tests.helpers.k1_fight import refuse_native_damage
    box = ((0.0, 0.0, 0.0), (float("nan"), 1.0, 1.0))
    with monkeypatch.context() as mp:
        refuse_native_damage(mp)
        off = _faces_after_one_hit(box)
    on = _faces_after_one_hit(box)
    assert nc.damage_counts()["hits"] == 1
    assert on == off


@pytest.mark.parametrize("python", (True, False), ids=("off", "on"))
def test_a_subsystem_whose_position_raises_raises_out_of_the_hit(
        monkeypatch, python):
    """_apply_hit calls each subsystem's GetPosition() unguarded, so one
    that raises raises out of the hit; the mount order the native hit walks
    (part_severance._mounted_subsystems) used to skip it, and the native hit
    went on without it (final review M-2). It now names it
    REF_UNREPRESENTABLE, and the hit is the reference's. (Only a value
    that bypassed the setter can be one; since Stage 3e resync raises on it
    instead of dropping the row, so the sensor's row is forgotten BEFORE
    the bad value would be pushed: forget_row.)"""
    ship = _ship()
    sensor = ship.GetSensorSubsystem()
    nc.configure({})
    forget_row(sensor)
    # Row-less (forget_row): the dict is the store, and only a value that
    # bypassed the setter can be one.
    sensor.__dict__["_position"] = "not a point"   # owned-guard: row-less; GetPosition() raises
    if python:          # the reference: the Python damage path
        from tests.helpers.k1_fight import refuse_native_damage
        refuse_native_damage(monkeypatch)
    with pytest.raises(AttributeError):
        _hit(ship)
    assert nc.damage_counts()["hits"] == 0
