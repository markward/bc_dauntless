"""PulseWeapon.Fire — discrete projectile bolt (NOT a held beam).

BC pulse weapons (disruptors/cannons) fire discrete projectile shots, unlike
phasers/tractors which hold a beam.  Fire spawns one bolt via the bound
PulseDisruptor module, subtracts a flat per-shot cost (NormalDischargeRate ×
the PowerSetting scale — RE'd, see test_energy_weapon_discharge_source.py),
and starts a per-shot cooldown timer.  No looping SFX; the launch sound
comes from the module.

Charge model from sdk/Build/scripts/ships/Hardpoints/birdofprey.py PortCannon:
MaxCharge 3.8, MinFiringCharge 3.6, RechargeRate 0.4/s, NormalDischargeRate
1.0/s, SetCooldownTime(0.2), MaxDamage 200, ModuleName
"Tactical.Projectiles.PulseDisruptor".  The module: PowerCost=10, Damage=220,
Lifetime=8.0, LaunchSpeed=55, LaunchSound="Klingon Disruptor".

Task 4b: no per-shot battery debit.  Firing always succeeds when CanFire is
true (charge >= MinFiringCharge and no cooldown active), regardless of battery
level.  The main battery is NOT touched by Fire().
"""
from tests.helpers import sub_members as _sm
from unittest.mock import patch

import pytest

import App  # noqa: F401  (installs the SDK import finder via conftest)
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import PulseWeapon, PulseWeaponSystem
from engine.appc.properties import (
    PulseWeaponProperty, WeaponSystemProperty, PowerProperty,
)
from engine.appc.projectiles import _active
from tests.helpers import ship_members

_MODULE = "Tactical.Projectiles.PulseDisruptor"


def _pulse_weapon(*, module_name=_MODULE, with_power_property=False,
                  available=0.0, main_battery=0.0):
    """Build a PulseWeapon under a powered PulseWeaponSystem on a ship.

    Seeds the cannon's charge fields to the BoP PortCannon values and fills
    charge to MaxCharge so CanFire is true.  Optionally binds a PowerProperty.
    Returns the PulseWeapon.
    """
    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))

    parent = PulseWeaponSystem("Pulse")
    parent.TurnOn()
    parent_prop = WeaponSystemProperty("Pulse")
    parent.SetProperty(parent_prop)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _pulse_weapon_system=parent)

    cannon = PulseWeapon("Port Cannon")
    prop = PulseWeaponProperty("Port Cannon")
    prop.SetMaxCharge(3.8)
    prop.SetMinFiringCharge(3.6)
    prop.SetRechargeRate(0.4)
    prop.SetNormalDischargeRate(1.0)
    prop.SetCooldownTime(0.2)
    prop.SetMaxDamage(200.0)
    prop.SetModuleName(module_name)
    cannon.SetProperty(prop)
    # Pass-4 copies property values onto runtime fields; do it explicitly here.
    _sm.put(cannon, _max_charge=3.8)
    _sm.put(cannon, _min_firing_charge=3.6)
    _sm.put(cannon, _recharge_rate=0.4)
    _sm.put(cannon, _normal_discharge_rate=1.0)
    _sm.put(cannon, _cooldown_time=0.2)
    _sm.put(cannon, _charge_level=3.8)  # MaxCharge -> CanFire true
    parent.AddChildSubsystem(cannon)

    if with_power_property:
        ps = ship.GetPowerSubsystem()
        pwr = PowerProperty("WarpCore")
        pwr.SetPowerOutput(1000.0)
        pwr.SetMainBatteryLimit(250000.0)
        ps.SetProperty(pwr)
        ps.SetAvailablePower(available)
        ps.SetMainBatteryPower(main_battery)

    return cannon


def _enemy():
    """A real target 100 GU dead ahead: the targeted fire path now resolves
    an aim point on it and refuses anything it cannot resolve (BC slot
    +0x7C), so a bare string no longer stands in for a target."""
    enemy = ShipClass_Create("Enemy")
    enemy.SetWorldLocation(TGPoint3(0, 100, 0))
    return enemy


# ── Spawn / charge / cooldown ───────────────────────────────────────────────

def test_fire_spawns_one_bolt_with_module_payload():
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    assert len(_active) == 1
    bolt = _active[-1]
    assert _sm.get(bolt, '_damage') == 110.0      # script 220 × GetDamageScale 0.5 at the default setting
    assert _sm.get(bolt, '_guidance_lifetime') == 0.0
    assert _sm.get(bolt, '_ttl') == 8.0
    _active.clear()


def test_fire_charges_one_shot_and_starts_cooldown():
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    # 3.8 - (1.0 × MED 1.0): one bolt's cost, not the whole tank.
    assert _sm.get(cannon, '_charge_level') == pytest.approx(2.8)
    assert _sm.get(cannon, '_cooldown_remaining') == 0.2
    assert cannon.CanFire() == 0
    _active.clear()


def test_second_immediate_fire_is_no_op():
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
        assert len(_active) == 1
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    # Cooldown active -> CanFire 0 -> no new bolt.
    assert len(_active) == 1
    _active.clear()


def test_fire_does_not_set_firing_or_loop_handle():
    """Pulse weapons are discrete; Fire must not hold a beam."""
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    assert _sm.get(cannon, '_firing') is False
    assert cannon._loop_handle is None
    _active.clear()


# ── UpdateCharge: cooldown decay + recharge (never discharge) ────────────────

def test_update_charge_decrements_cooldown():
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    cannon.UpdateCharge(0.1)
    assert abs(_sm.get(cannon, '_cooldown_remaining') - 0.1) < 1e-9
    cannon.UpdateCharge(0.2)  # past the 0.2 cooldown total
    assert _sm.get(cannon, '_cooldown_remaining') == 0.0
    _active.clear()


def test_update_charge_recharges_never_discharges():
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    # One shot's cost taken (3.8 -> 2.8); recharge refills it (firing stays
    # False, so UpdateCharge never takes the drain branch).
    cannon.UpdateCharge(1.0)
    assert _sm.get(cannon, '_charge_level') == pytest.approx(3.2)  # 2.8 + 0.4/s * 1.0s
    _active.clear()


# ── Module-name guards ──────────────────────────────────────────────────────

def test_fire_empty_module_name_silent_no_op():
    _active.clear()
    cannon = _pulse_weapon(module_name="")
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))  # must not raise
    assert len(_active) == 0
    # Charge not dumped, no cooldown started.
    assert _sm.get(cannon, '_charge_level') == 3.8
    assert _sm.get(cannon, '_cooldown_remaining') == 0.0
    _active.clear()


# ── Power gate (Task 4b: no per-shot debit) ──────────────────────────────────

def test_fire_succeeds_regardless_of_battery():
    """Battery at zero → fire still succeeds (no per-shot debit)."""
    _active.clear()
    cannon = _pulse_weapon(with_power_property=True, available=0.0, main_battery=0.0)
    ship = cannon._climb_to_ship()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    assert len(_active) == 1
    # Battery NOT changed by Fire
    assert ship.GetPowerSubsystem().GetMainBatteryPower() == 0.0
    _active.clear()


def test_fire_does_not_drain_battery():
    """Main battery with plenty of power — still not drained per shot."""
    _active.clear()
    cannon = _pulse_weapon(with_power_property=True, available=0.0, main_battery=100.0)
    ship = cannon._climb_to_ship()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    assert len(_active) == 1
    assert ship.GetPowerSubsystem().GetMainBatteryPower() == 100.0
    _active.clear()


def test_fire_without_power_property_bypasses_gate():
    _active.clear()
    cannon = _pulse_weapon(with_power_property=False)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
    assert len(_active) == 1
    _active.clear()


# ── Launch sound ────────────────────────────────────────────────────────────

def test_fire_plays_launch_sound():
    """PlaySound(name) is BC-unfaithful (see
    tests/audio/test_torpedo_launch_positional.py) -- _spawn_projectile
    (shared by torpedo tubes and pulse cannons) mirrors MissionLib.py's
    GetSound -> AttachToNode(bolt.GetNode()) -> Play() sequence instead, so
    a disruptor bolt dopplers past the listener the same way a torpedo does."""
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        mock_snd = mock_mgr.return_value.GetSound.return_value
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
        mock_mgr.return_value.GetSound.assert_called_with("Klingon Disruptor")
        mock_mgr.return_value.PlaySound.assert_not_called()
        bolt = _active[-1]
        mock_snd.AttachToNode.assert_called_once()
        (attached_node,), _kw = mock_snd.AttachToNode.call_args
        assert attached_node.GetWorldLocation() == bolt.GetWorldLocation()
        mock_snd.Play.assert_called_once_with()
    _active.clear()


# ── GetLaunchSpeed (AI/Preprocessors.py:778 FireScript.GetWeaponInfo) ───────

def test_get_launch_speed_reads_from_the_bound_projectile_module():
    """FireScript.GetWeaponInfo leads its aim point with
    ``pWeapon.GetLaunchSpeed()``; it must resolve the authored value from the
    projectile module bound via PulseWeaponProperty.GetModuleName() (same
    resolution Fire()/_spawn_projectile use), not a hardcoded/default number.
    Tactical.Projectiles.PulseDisruptor.GetLaunchSpeed() -> 55.0."""
    cannon = _pulse_weapon()
    assert cannon.GetLaunchSpeed() == 55.0


def test_get_launch_speed_empty_module_name_returns_zero():
    cannon = _pulse_weapon(module_name="")
    assert cannon.GetLaunchSpeed() == 0.0


def test_stock_values_re_arm_and_refire_after_recharge():
    """Regression: with the STOCK BoP charge margin (MaxCharge 3.8,
    MinFiringCharge 3.6) a cannon must re-arm and fire again after it
    recharges. The per-shot cooldown (0.2s) provides anti-flutter after fire,
    allowing re-arm at exactly MinFiringCharge when recharge completes."""
    _active.clear()
    cannon = _pulse_weapon()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
        assert len(_active) == 1                      # first shot
        assert _sm.get(cannon, '_charge_level') == pytest.approx(2.8)
        assert cannon.CanFire() == 0                  # on cooldown + below min

        # Recharge 2.8 -> 3.6: 0.8 / 0.4 per-sec = 2.0s. Step in 0.5s ticks
        # well past that; cooldown (0.2s) clears in the first tick.
        for _ in range(8):
            cannon.UpdateCharge(0.5)

        assert _sm.get(cannon, '_charge_level') >= _sm.get(cannon, '_min_firing_charge')
        assert cannon.CanFire() == 1                  # re-armed at MinFiringCharge
        cannon.Fire(target=_enemy(), offset=TGPoint3(0, 0, 0))
        assert len(_active) == 2                      # second shot fired
    _active.clear()
