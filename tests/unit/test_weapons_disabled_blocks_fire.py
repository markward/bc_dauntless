"""Disabled weapon system → StartFiring is a no-op. Parent-aggregator
predicate from Project 2: all children disabled => parent disabled.
A half-crippled system (one healthy bank) still fires the healthy bank
via the existing per-emitter retry."""
from tests.helpers import sub_members as _sm
from engine.appc.subsystems import (
    PhaserSystem, PhaserBank, WeaponSystem,
    TorpedoSystem, TorpedoTube, PulseWeaponSystem, PulseWeapon,
)
import App
import pytest
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members

# One set for shooter and target: the interim cross-set weapon guard
# (system-frames Plan 2 Ruling 5) puts a setless target out of phaser range.
_SHARED_SET = None


@pytest.fixture(autouse=True)
def _fresh_set():
    """One set per test, made after the per-test mirror reset (a set made
    at import would name a row the reset forgot: the kernel cannot read it,
    and the systems in it would not fire -- a counted no-fire)."""
    global _SHARED_SET
    _SHARED_SET = App.SetClass_Create()
    yield


def _bank(name, max_charge=5.0, charge=5.0, min_firing=3.0,
          max_damage=1.0, max_damage_distance=1000.0,
          max_condition=100.0, condition=100.0,
          disabled_percentage=0.25):
    b = PhaserBank(name)
    _sm.put(b, _max_charge=max_charge)
    _sm.put(b, _charge_level=charge)
    _sm.put(b, _min_firing_charge=min_firing)
    _sm.put(b, _max_damage=max_damage)
    _sm.put(b, _max_damage_distance=max_damage_distance)
    _sm.put(b, _max_condition=max_condition)
    _sm.put(b, _condition=condition)
    _sm.put(b, _disabled_percentage=disabled_percentage)
    return b


def _target(world_x=0.0, world_y=100.0, world_z=0.0):
    """Minimal target stub straight ahead of the ship (model-Y forward).

    Positioned on +Y so PhaserBank's default emitter direction (model-Y
    via the property pipeline, or the open-arc fallback when GetDirection
    is absent) doesn't reject the aim during arc-gate checks."""
    from engine.appc.ships import ShipClass
    target = ShipClass()        # a real ship: the mirror names it
    target.SetTranslateXYZ(world_x, world_y, world_z)
    obj_members.set_containing_set(target, _SHARED_SET)
    return target


def _firing_phaser_system():
    """A PhaserSystem turned on with four child banks; parent ship set."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)
    obj_members.set_containing_set(ship, _SHARED_SET)
    sys_ = PhaserSystem("Phasers")
    _sm.put(sys_, _max_condition=100.0)
    _sm.put(sys_, _condition=100.0)
    _sm.put(sys_, _disabled_percentage=0.75)
    sys_.TurnOn()
    for i in range(4):
        sys_.AddChildSubsystem(_bank(f"Bank{i}"))
    ship.SetPhaserSystem(sys_)
    return ship, sys_


def test_phaser_system_all_children_disabled_blocks_startfiring():
    ship, sys_ = _firing_phaser_system()
    target = _target()
    # Disable every child.
    for i in range(4):
        _sm.put(sys_.GetWeapon(i), _condition=10.0)  # 10 <= 0.25 * 100 = 25
    assert sys_.IsDisabled() == 1

    sys_.StartFiring(target=target)
    # No bank should have transitioned to firing.
    for i in range(4):
        assert sys_.GetWeapon(i).IsFiring() == 0
    assert _sm.get(sys_, '_fire_held') is False


def test_phaser_system_one_healthy_child_still_fires():
    """Aggregator semantics: at least one healthy child => parent NOT
    disabled, so StartFiring works and the healthy bank fires."""
    ship, sys_ = _firing_phaser_system()
    target = _target()
    for i in range(3):
        _sm.put(sys_.GetWeapon(i), _condition=10.0)  # disabled
    # Bank3 stays at condition 100
    assert sys_.IsDisabled() == 0  # parent still enabled
    sys_.StartFiring(target=target)
    # SingleFire defaults to 0 on PhaserSystem unless set; check that
    # at least one bank flipped to firing.
    firing_idxs = [i for i in range(4) if sys_.GetWeapon(i).IsFiring() == 1]
    assert len(firing_idxs) >= 1


def test_phaser_system_repair_restores_firing():
    ship, sys_ = _firing_phaser_system()
    target = _target()
    for i in range(4):
        _sm.put(sys_.GetWeapon(i), _condition=10.0)
    sys_.StartFiring(target=target)
    assert all(sys_.GetWeapon(i).IsFiring() == 0 for i in range(4))

    # Repair one child; parent re-enabled.
    _sm.put(sys_.GetWeapon(0), _condition=100.0)
    assert sys_.IsDisabled() == 0
    sys_.StartFiring(target=target)
    assert any(sys_.GetWeapon(i).IsFiring() == 1 for i in range(4))


def test_weapon_system_base_startfiring_gates_on_offline():
    """Cover the base WeaponSystem.StartFiring used by TorpedoSystem,
    PulseWeaponSystem, TractorBeamSystem. PhaserSystem overrides the
    method, so we exercise a non-phaser parent here."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    sys_ = PulseWeaponSystem("Pulse")
    _sm.put(sys_, _max_condition=100.0)
    _sm.put(sys_, _condition=100.0)
    _sm.put(sys_, _disabled_percentage=0.75)
    sys_.TurnOn()
    # Build one disabled pulse-weapon child.
    child = PulseWeapon("PW0")
    _sm.put(child, _max_condition=100.0)
    _sm.put(child, _condition=10.0)
    _sm.put(child, _disabled_percentage=0.25)
    sys_.AddChildSubsystem(child)
    ship.SetPulseWeaponSystem(sys_) if hasattr(ship, "SetPulseWeaponSystem") else ship_members.put(ship, _pulse_weapon_system=sys_)

    assert sys_.IsDisabled() == 1
    # StartFiring should be a no-op.
    sys_.StartFiring()
    assert _sm.get(sys_, '_fire_held') is False
    assert child.IsFiring() == 0


def test_pump_stops_on_offline_mid_burst():
    """LBUTTON held, system fires, then all children flip disabled
    mid-burst: the host_loop weapon pump calls StopFiring (clears
    _fire_held) instead of ticking the system."""
    from engine.host_loop import _pump_held_weapons
    ship, sys_ = _firing_phaser_system()
    target = _target()
    sys_.StartFiring(target=target)
    assert _sm.get(sys_, '_fire_held') is True

    # All children flip disabled mid-burst.
    for i in range(4):
        _sm.put(sys_.GetWeapon(i), _condition=10.0)
    assert sys_.IsDisabled() == 1

    _pump_held_weapons([ship], 1.0 / 60)
    # Held state cleared, no banks firing.
    assert _sm.get(sys_, '_fire_held') is False
    for i in range(4):
        assert sys_.GetWeapon(i).IsFiring() == 0


@pytest.mark.parametrize("disabled", [True, False],
                         ids=["disabled", "enabled-twin"])
def test_advance_combat_stops_disabled_system_mid_tick(disabled):
    """_advance_combat called against a ship whose PhaserSystem flipped
    disabled mid-frame — must call StopFiring on any active banks and
    skip the damage loop: no apply_hit and no native K2 pulse. The
    enabled twin (the same primed scene, not disabled) lands damage, so
    the damage count is live (checkpoint A sweep A4, CPA-11: K2 lands
    its pulses natively, with no combat.apply_hit call)."""
    from engine.appc.ships import ShipClass_Create
    from tests.helpers.beams import prime_lit_banks
    ship, sys_, _ = _firing_ship_with_sensor(condition=100.0)
    target = ShipClass_Create("Galaxy")
    obj_members.set_containing_set(target, _SHARED_SET)
    target.SetTranslateXYZ(0.0, 100.0, 0.0)  # straight ahead (model-Y forward)
    sys_.StartFiring(target=target)
    # At least one bank firing, primed to land a pulse this tick.
    assert any(sys_.GetWeapon(i).IsFiring() == 1 for i in range(4))
    assert prime_lit_banks(sys_) > 0

    if disabled:
        # Disable mid-burst.
        for i in range(4):
            _sm.put(sys_.GetWeapon(i), _condition=10.0)
        assert sys_.IsDisabled() == 1

    calls = _run_advance_combat(ship, target)
    if not disabled:
        assert calls != []   # the twin: damage lands
        return
    assert calls == []
    # All banks stopped.
    for i in range(4):
        assert sys_.GetWeapon(i).IsFiring() == 0


def _firing_ship_with_sensor(condition):
    """A firing PhaserSystem ship that also carries a sensor subsystem
    (BaseSensorRange 2000, disabled at <=50%) at the given condition."""
    from engine.appc.subsystems import SensorSubsystem
    ship, sys_ = _firing_phaser_system()
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=condition)
    _sm.put(sensors, _disabled_percentage=0.5)
    sensors.SetBaseSensorRange(2000.0)
    ship.SetSensorSubsystem(sensors)
    return ship, sys_, sensors


def _run_advance_combat(ship, target):
    """Run _advance_combat; return the damage it applied: every Python
    apply_hit call (spied) plus every damage pulse the native K2 walk
    landed (k2_native_pulses: the kernel applies its pulses with no
    combat.apply_hit call since Stage 3b, spec 2026-11-13 §4.2)."""
    from engine.host_loop import _advance_combat
    from engine.appc import native_combat as nc
    import engine.appc.combat as combat_mod
    calls = []
    original = combat_mod.apply_hit
    combat_mod.apply_hit = lambda *a, **kw: calls.append((a, kw))
    pulses = nc.counts()["k2_native_pulses"]
    try:
        _advance_combat([ship, target], dt=1.0 / 60,
                        ship_instances=None)
    finally:
        combat_mod.apply_hit = original
    calls += [("k2_native_pulse",)] * (nc.counts()["k2_native_pulses"]
                                         - pulses)
    return calls


def test_advance_combat_fires_when_sensors_healthy():
    """Positive control: with healthy sensors and the target in range, the
    continuous-fire tick applies damage (apply_hit called)."""
    from engine.appc.ships import ShipClass_Create
    ship, sys_, _ = _firing_ship_with_sensor(condition=100.0)
    target = ShipClass_Create("Galaxy")
    obj_members.set_containing_set(target, _SHARED_SET)
    target.SetTranslateXYZ(0.0, 100.0, 0.0)  # 100 GU ahead, within 2000 range
    sys_.StartFiring(target=target)
    assert any(sys_.GetWeapon(i).IsFiring() == 1 for i in range(4))

    from tests.helpers.beams import prime_lit_banks
    prime_lit_banks(sys_)
    calls = _run_advance_combat(ship, target)
    assert calls != []  # damage applied


def test_advance_combat_stops_firing_when_sensors_offline():
    """The bug: banks left IsFiring by an AI that stopped updating keep
    dealing damage via _advance_combat with no sensor check. A ship whose
    sensors are offline must not keep firing — banks stop, no apply_hit."""
    from engine.appc.ships import ShipClass_Create
    ship, sys_, sensors = _firing_ship_with_sensor(condition=100.0)
    target = ShipClass_Create("Galaxy")
    obj_members.set_containing_set(target, _SHARED_SET)
    target.SetTranslateXYZ(0.0, 100.0, 0.0)
    sys_.StartFiring(target=target)
    assert any(sys_.GetWeapon(i).IsFiring() == 1 for i in range(4))

    # Knock the firing ship's sensors offline (10 <= 0.5 * 100).
    sensors.SetCondition(10.0)

    calls = _run_advance_combat(ship, target)
    assert calls == []  # no damage applied
    for i in range(4):
        assert sys_.GetWeapon(i).IsFiring() == 0


def test_advance_combat_stops_firing_when_weapons_powered_off():
    """Power slider to 0% calls TurnOff().  Already-firing phaser banks must
    be stopped by the _advance_combat loop (not just prevented from starting).

    Root cause: the existing gate is ``_is_offline`` (disabled OR destroyed),
    which does NOT check ``IsOn()``.  A powered-down but otherwise healthy
    system kept dealing damage until charge ran out naturally.
    """
    from engine.appc.ships import ShipClass_Create
    ship, sys_ = _firing_phaser_system()
    target = ShipClass_Create("Galaxy")
    obj_members.set_containing_set(target, _SHARED_SET)
    target.SetTranslateXYZ(0.0, 100.0, 0.0)  # straight ahead

    # System is ON and healthy — start firing.
    assert sys_.IsOn() == 1
    sys_.StartFiring(target=target)
    assert any(sys_.GetWeapon(i).IsFiring() == 1 for i in range(4)), \
        "pre-condition: at least one bank must be firing before power-off"

    # Power slider to 0% → TurnOff.  System is healthy (not disabled).
    sys_.TurnOff()
    assert sys_.IsOn() == 0
    assert sys_.IsDisabled() == 0  # confirm: _is_offline would NOT catch this

    calls = _run_advance_combat(ship, target)
    # No damage must have been applied and all banks must be stopped.
    assert calls == [], "apply_hit must not be called while weapons are powered off"
    for i in range(4):
        assert sys_.GetWeapon(i).IsFiring() == 0, \
            f"bank {i} still firing after weapons powered off"
