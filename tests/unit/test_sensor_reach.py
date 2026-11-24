"""Sensor-model sub-project 3: BC's out-of-range ways in -- sensor memory and
over-boost -- and the nebula jam that cancels both
(2026-10-06-sensor-overboost-memory-design.md). Nebulae are real MetaNebulae
(tests/helpers/sensor_scene.py jam_nebula): a sphere around each ship meant to
be inside, with that ship's local density pinned to 0.0 through the kernel's
test seam, so the dense-core gate cannot answer instead of the jam and hide
what these tests pin. Every query here is answered by the native kernel
(no_sensor_refusals), except in the tests marked expects_sensor_refusal,
whose subject is a rule only the Python has."""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc import contact_index, sensor_dials
from engine.appc import sensor_detection as sd
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import SensorSubsystem, CloakingSubsystem
from tests.helpers.rocks import occlusion_enabled  # noqa: F401  (fixture)
from tests.helpers.native_push import setitem_pushed
from tests.helpers.rowless import forget_row
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.helpers.sensor_scene import jam_nebula, set_local_density

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")


def _observer_in_set(base_range=2000.0):
    s = SetClass()
    obs = ShipClass_Create("Galaxy")
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(base_range)
    obs.SetSensorSubsystem(sensors)
    s.AddObjectToSet(obs, "observer")
    return s, obs, sensors


def _ship_at(s, name, x):
    ship = ShipClass_Create("BirdOfPrey")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    s.AddObjectToSet(ship, name)
    return ship


# ── jammed ──────────────────────────────────────────────────────────────────

def test_jammed_when_the_target_is_in_a_nebula():
    s, obs, _ = _observer_in_set()
    tgt = _ship_at(s, "t", 5000.0)
    assert sd.jammed(obs, tgt) is False
    jam_nebula(s, tgt)
    assert sd.jammed(obs, tgt) is True


def test_jammed_when_the_observer_is_in_a_nebula():
    s, obs, _ = _observer_in_set()
    tgt = _ship_at(s, "t", 5000.0)
    assert sd.jammed(obs, tgt) is False
    jam_nebula(s, obs)
    assert sd.jammed(obs, tgt) is True


def test_not_jammed_when_neither_is_in_any_nebula():
    s, obs, _ = _observer_in_set()
    tgt = _ship_at(s, "t", 5000.0)
    other = _ship_at(s, "o", 9000.0)
    jam_nebula(s, other)
    assert sd.jammed(obs, other) is True          # the nebula is really there
    assert sd.jammed(obs, tgt) is False


def test_not_jammed_with_no_nebulae_even_inside_profile_concealment():
    # Density is not membership: a ship at the profile cap's density, in no
    # MetaNebula, is not jammed.
    s, obs, _ = _observer_in_set()
    tgt = _ship_at(s, "t", 5000.0)
    set_local_density(tgt, 0.19)
    set_local_density(obs, 0.19)
    assert sd.concealment_at(tgt) == 0.19
    assert sd.jammed(obs, tgt) is False


def test_jammed_asks_no_nebula_python(monkeypatch):
    """`jammed` is the kernel's, answered from the mirror's copy of each
    MetaNebula's spheres: a nebula whose own IsObjectInNebula would raise is
    never asked, and the answer is the real one. (This replaces
    test_jammed_never_raises_on_a_broken_nebula, RETIRED with its subject --
    the deleted Python rule's try/except around a fake nebula -- in T20 slice
    20k-c: there is no Python nebula call left to guard.)"""
    s, obs, _ = _observer_in_set()
    tgt = _ship_at(s, "t", 5000.0)
    assert sd.jammed(obs, tgt) is False             # the twin: no nebula yet
    neb = jam_nebula(s, tgt)
    asked = []

    def boom(obj):
        asked.append(obj)
        raise RuntimeError("boom")
    monkeypatch.setattr(neb, "IsObjectInNebula", boom, raising=False)
    assert sd.jammed(obs, tgt) is True
    assert asked == []


def test_jammed_is_false_for_an_observer_in_no_set():
    obs = ShipClass_Create("Galaxy")
    tgt = ShipClass_Create("BirdOfPrey")
    assert sd.jammed(obs, tgt) is False


# ── memory ──────────────────────────────────────────────────────────────────

def test_known_contact_beyond_range_is_detected():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    assert sd.can_detect(obs, far) is False
    sensors.AddKnownObject(far)
    assert sd.can_detect(obs, far) is True


def test_unknown_contact_beyond_range_is_not_detected():
    s, obs, _ = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    assert sd.can_detect(obs, far) is False


@pytest.mark.parametrize("who", ["target", "observer"])
def test_jam_cancels_memory(who):
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    sensors.AddKnownObject(far)
    assert sd.can_detect(obs, far) is True         # by memory
    jam_nebula(s, far if who == "target" else obs)
    assert sd.can_detect(obs, far) is False


def test_known_target_in_another_set_is_not_reached():
    s, obs, sensors = _observer_in_set(2000.0)
    other = SetClass()
    ship = ShipClass_Create("BirdOfPrey")
    ship.SetTranslateXYZ(5000.0, 0.0, 0.0)
    other.AddObjectToSet(ship, "elsewhere")
    sensors.AddKnownObject(ship)
    _sm.put(sensors, _power_factor=1.25)
    assert sd.can_detect(obs, ship) is False


def test_cross_set_dist_sq_path_is_range_only():
    # projectiles.py hands a cross-set offset in via dist_sq_gu; that path must
    # keep answering by range alone.
    s, obs, sensors = _observer_in_set(2000.0)
    other = SetClass()
    ship = ShipClass_Create("BirdOfPrey")
    other.AddObjectToSet(ship, "elsewhere")
    sensors.AddKnownObject(ship)
    assert sd.can_detect(obs, ship, dist_sq_gu=1000.0 ** 2) is True
    assert sd.can_detect(obs, ship, dist_sq_gu=5000.0 ** 2) is False


def test_memory_never_reveals_a_fully_cloaked_target():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    far.SetCloakingSubsystem(CloakingSubsystem("Cloaking Device"))
    far.GetCloakingSubsystem().InstantCloak()
    sensors.AddKnownObject(far)
    assert sd.can_detect(obs, far) is False


def test_memory_drops_with_dead_sensors_and_returns_on_repair():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    sensors.AddKnownObject(far)
    _sm.put(sensors, _condition=10.0)             # below the 25% disabled threshold
    assert sd.can_detect(obs, far) is False
    _sm.put(sensors, _condition=100.0)
    assert sd.can_detect(obs, far) is True   # memory itself was never wiped


def test_memory_respects_occlusion(occlusion_enabled):
    from tests.helpers.rocks import make_major_rock
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    sensors.AddKnownObject(far)
    make_major_rock(s, "Rock", at=(2500.0, 0.0, 0.0), radius_gu=3.0)
    assert sd.can_detect(obs, far) is False


def test_ai_observer_never_reaches_by_memory():
    # AI has no identification tier: a fresh AI ship's sensors know nothing.
    s, ai, _ = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    assert sd.can_detect(ai, far) is False


# ── over-boost ──────────────────────────────────────────────────────────────

def test_boost_above_threshold_sees_the_whole_set():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _power_factor=1.2 + 1e-6)
    assert sd.can_detect(obs, far) is True


def test_boost_exactly_at_threshold_does_not():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _power_factor=1.2)
    assert sd.can_detect(obs, far) is False


def test_boost_threshold_is_the_dial(monkeypatch):
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _power_factor=1.1)
    assert sd.can_detect(obs, far) is False
    setitem_pushed(monkeypatch, sensor_dials._dials, "overboost_threshold", 1.05)
    assert sd.can_detect(obs, far) is True


@pytest.mark.parametrize("who", ["target", "observer"])
def test_jam_cancels_boost(who):
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _power_factor=1.25)
    assert sd.can_detect(obs, far) is True         # by over-boost
    jam_nebula(s, far if who == "target" else obs)
    assert sd.can_detect(obs, far) is False


def test_boost_never_reveals_a_fully_cloaked_target():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    far.SetCloakingSubsystem(CloakingSubsystem("Cloaking Device"))
    far.GetCloakingSubsystem().InstantCloak()
    _sm.put(sensors, _power_factor=1.25)
    assert sd.can_detect(obs, far) is False


def test_boost_does_not_identify():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _power_factor=1.25)
    assert sd.can_detect(obs, far) is True
    assert sensors.IsObjectKnown(far) == 0


def test_boost_through_the_real_power_path():
    """The boost as the (native) power pump feeds it: the observer's plant
    has no output and a main conduit of `cap` per second, so the sensors --
    the one consumer drawing anything -- get min(wanted, cap) each interval."""
    from engine.appc.properties import PowerProperty
    from tests.helpers.subsystem_stage import tick_subsystems
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 500000.0)
    _sm.put(sensors, _normal_power=1.0)
    plant = obs.GetPowerSubsystem()
    _sm.put(plant, _max_condition=100.0)
    _sm.put(plant, _condition=100.0)
    prop = PowerProperty("Warp Core")
    prop.SetPowerOutput(0.0)
    prop.SetMainBatteryLimit(1.0e6)
    prop.SetMainConduitCapacity(10.0)
    plant.SetProperty(prop)
    plant.SetMainBatteryPower(1.0e6)
    plant.SetBackupBatteryPower(0.0)

    sensors.SetPowerPercentageWanted(1.25)
    tick_subsystems([obs], 1.0)                           # fully fed: 1.25
    assert sensors.GetNormalPowerPercentage() == pytest.approx(1.25)
    assert sd.can_detect(obs, far) is True
    prop.SetMainConduitCapacity(1.2)
    tick_subsystems([obs], 1.0)                           # under-fed: exactly 1.2
    assert sensors.GetNormalPowerPercentage() == pytest.approx(1.2)
    assert sd.can_detect(obs, far) is False


# ── in_reach (for the continuity clock) ────────────────────────────────────

def test_in_reach_ignores_occlusion(occlusion_enabled):
    from tests.helpers.rocks import make_major_rock
    s, obs, sensors = _observer_in_set(2000.0)
    near = _ship_at(s, "near", 500.0)
    make_major_rock(s, "Rock", at=(250.0, 0.0, 0.0), radius_gu=3.0)
    assert sd.can_detect(obs, near) is False
    assert sd.in_reach(obs, near) is True


def test_in_reach_uses_the_unshrunk_range():
    # A ship in the dense nebula core is hidden, but still in reach.
    s, obs, _ = _observer_in_set(2000.0)
    tgt = _ship_at(s, "t", 1500.0)
    assert sd.can_detect(obs, tgt) is True
    set_local_density(tgt, 0.9)
    assert sd.can_detect(obs, tgt) is False
    assert sd.in_reach(obs, tgt) is True


def test_in_reach_includes_memory_and_respects_the_jam():
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    assert sd.in_reach(obs, far) is False
    sensors.AddKnownObject(far)
    assert sd.in_reach(obs, far) is True
    jam_nebula(s, far)
    assert sd.in_reach(obs, far) is False


def test_in_reach_is_false_with_dead_sensors():
    s, obs, sensors = _observer_in_set(2000.0)
    near = _ship_at(s, "near", 10.0)
    _sm.put(sensors, _condition=10.0)
    assert sd.in_reach(obs, near) is False


# ── Scan Area + memory (ruled 2026-10-06: BC-faithful, see spec audit) ──────

def test_scan_area_then_memory_lists_far_ships_by_name():
    """schedule_area_scan identifies every ship in the set ignoring range
    (RE'd ScanAllObjects @0x00567960: no IsObjectNear/IsObjectFar call). Once
    the scan commits, memory keeps the far ship detected and named -- a
    single Scan Area press now lists the whole set by name, which is BC's
    own behaviour, not a bug (spec Audit findings, Task 1)."""
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 5000.0)
    assert sensors.IsObjectKnown(far) == 0
    assert sd.can_detect(obs, far) is False

    sensors.ScanAllObjects().Play()
    import engine.appc.sensor_contacts as sensor_contacts
    sensor_contacts.tick(obs, sensors.GetIdentificationTime())

    assert sensors.IsObjectKnown(far) == 1
    assert sd.can_detect(obs, far) is True


# ── unguarded power read (fix 4) ────────────────────────────────────────────

@pytest.mark.expects_sensor_refusal
def test_a_sensors_object_that_is_no_sensor_subsystem_is_refused():
    """A minimal stand-in for the sensors (no SensorSubsystem, so no row the
    kernel can name) makes the observer's question one the kernel REFUSES:
    not detected, counted, never raised. The same far contact IS reached by
    memory through real sensors (the twin).

    (This replaces test_beyond_range_reach_memory_without_normal_power_
    percentage, whose subject was the deleted Python rule's `implements`
    guard around such a stand-in's missing GetNormalPowerPercentage; T20
    slice 20k-c.)"""
    s, obs, sensors = _observer_in_set(2000.0)
    far = _ship_at(s, "far", 50000.0)
    sensors.AddKnownObject(far)
    assert sd.can_detect(obs, far) is True          # memory, real sensors

    class _NoBoostSensors:
        def IsDisabled(self): return False
        def IsDestroyed(self): return False
        def GetBaseSensorRange(self): return 0.0
        def IsObjectKnown(self, obj): return 1 if obj is far else 0

    obs.SetSensorSubsystem(_NoBoostSensors())
    before = sd.counts()["refused"]
    assert sd.can_detect(obs, far) is False
    assert sd.counts()["refused"] == before + 1
