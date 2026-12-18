"""EnergyWeapon.Fire/CanFire/StopFiring — gates on (IsOn AND charge >=
MinFiringCharge).  Records target/offset, flips _firing, calls SFX.
Accepts target=None per spec (PR 2b's projectile fires forward).
"""
from tests.helpers import sub_members as _sm
from unittest.mock import patch

from engine.appc.subsystems import PhaserBank, PulseWeapon, TractorBeam, PhaserSystem
from engine.appc.properties import PhaserProperty


def _charged_bank():
    bank = PhaserBank("Test")
    # Parent group provides IsOn(); attach to a turned-on system.
    parent = PhaserSystem("Phasers")
    parent.TurnOn()
    parent.AddChildSubsystem(bank)
    _sm.put(bank, _max_charge=5.0)
    _sm.put(bank, _min_firing_charge=3.0)
    _sm.put(bank, _charge_level=5.0)
    return bank


def test_can_fire_true_when_charged_and_on():
    bank = _charged_bank()
    assert bank.CanFire() == 1


def test_an_idle_bank_needs_min_firing_charge_and_a_lit_one_fires_to_empty():
    """A phaser bank lights only at MinFiringCharge; once lit it fires down to
    0 (stbc-oracle results_win_charge: Galaxy and Sovereign banks preset to
    0.1-2.9 never fire, and light on reaching 3.0)."""
    bank = _charged_bank()
    _sm.put(bank, _charge_level=2.0)  # below min_firing_charge, idle: cannot start
    assert bank.CanFire() == 0
    _sm.put(bank, _charge_level=3.0)
    assert bank.CanFire() == 1
    _sm.put(bank, _firing=1)          # lit: sustains below MinFiringCharge
    _sm.put(bank, _charge_level=2.0)
    assert bank.CanFire() == 1
    _sm.put(bank, _charge_level=0.0)
    assert bank.CanFire() == 0


def test_can_fire_false_when_parent_off():
    bank = _charged_bank()
    bank.GetParentSubsystem().TurnOff()
    assert bank.CanFire() == 0


def test_fire_sets_firing_flag():
    bank = _charged_bank()
    assert bank.IsFiring() == 0
    bank.Fire(target=None, offset=None)
    assert bank.IsFiring() == 1


def test_fire_records_target_and_offset():
    """The beam's stamps: the target, and the offset. The offset is owned by
    C++ (Task 8): a TGPoint3 reads back as a point, anything else (a bare
    string) encodes as unset and reads None. A real target: the kernel fires
    only at objects the mirror names (fire control native only, M3)."""
    from engine.appc.ships import ShipClass_Create
    bank = _charged_bank()
    enemy = ShipClass_Create("enemy_ship")
    ship = bank._climb_to_ship()
    p = ship.GetWorldLocation() if ship is not None else None
    if p is not None:
        d = bank.GetDirection()
        enemy.SetTranslateXYZ(p.x + d.x * 100.0, p.y + d.y * 100.0,
                              p.z + d.z * 100.0)
    bank.Fire(target=enemy, offset="hit_point")
    assert _sm.get(bank, '_target') is enemy
    assert _sm.get(bank, '_target_offset') is None


def test_fire_records_tgpoint3_offset():
    """A TGPoint3 offset round-trips through the owned stamp."""
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass_Create
    bank = _charged_bank()
    enemy = ShipClass_Create("enemy_ship")
    ship = bank._climb_to_ship()
    p = ship.GetWorldLocation() if ship is not None else None
    if p is not None:
        d = bank.GetDirection()
        enemy.SetTranslateXYZ(p.x + d.x * 100.0, p.y + d.y * 100.0,
                              p.z + d.z * 100.0)
    off = TGPoint3()
    off.x, off.y, off.z = 1.0, 2.0, 3.0
    bank.Fire(target=enemy, offset=off)
    got = _sm.get(bank, '_target_offset')
    assert (got.x, got.y, got.z) == (1.0, 2.0, 3.0)


def test_fire_with_none_target_succeeds():
    """Spec: target=None is allowed; projectile fires along emitter +Y."""
    bank = _charged_bank()
    bank.Fire(target=None, offset=None)
    assert bank.IsFiring() == 1
    assert _sm.get(bank, '_target') is None


def test_fire_no_ops_when_empty():
    bank = _charged_bank()
    _sm.put(bank, _charge_level=0.0)
    bank.Fire(target=None, offset=None)
    assert bank.IsFiring() == 0


def test_fire_no_ops_when_off():
    bank = _charged_bank()
    bank.GetParentSubsystem().TurnOff()
    bank.Fire(target=None, offset=None)
    assert bank.IsFiring() == 0


def test_stop_firing_clears_flag():
    bank = _charged_bank()
    bank.Fire(target=None, offset=None)
    bank.StopFiring()
    assert bank.IsFiring() == 0


def test_fire_plays_start_sound():
    """_play_fire_sfx calls mgr.GetSound(name + ' Start') and plays it."""
    bank = _charged_bank()
    prop = PhaserProperty("Galaxy Phaser Hardpoint")
    prop.SetFireSound("Galaxy Phaser")
    bank.SetProperty(prop)

    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        bank.Fire(target=None, offset=None)
        # _play_fire_sfx: GetSound("Galaxy Phaser Start") is called first.
        # (GetSound("Galaxy Phaser Loop") may also be called for the sustain.)
        get_sound_calls = [c.args[0] for c in mock_mgr.return_value.GetSound.call_args_list]
        assert "Galaxy Phaser Start" in get_sound_calls
        # The sound returned for the start variant should have been played.
        start_sound = mock_mgr.return_value.GetSound.return_value
        assert start_sound.Play.call_count >= 1


def test_fire_falls_back_to_bare_name_when_no_start_variant():
    """Tractor uses SetFireSound("Tractor Beam") — LoadTacticalSounds
    registers it without the " Start" suffix.  Spec: GetSound tries Start
    first (returns None), then falls back to bare name."""
    beam = TractorBeam("Aft Tractor 1")
    parent = PhaserSystem("TractorParent")  # any WeaponSystem will do for IsOn()
    parent.TurnOn()
    parent.AddChildSubsystem(beam)
    _sm.put(beam, _max_charge=1.0)
    _sm.put(beam, _min_firing_charge=0.5)
    _sm.put(beam, _charge_level=1.0)
    prop = PhaserProperty("Tractor Hardpoint")
    prop.SetFireSound("Tractor Beam")
    beam.SetProperty(prop)

    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        # GetSound("Tractor Beam Start") → None (not registered).
        # GetSound("Tractor Beam")       → a real sound object (registered).
        from unittest.mock import MagicMock
        bare_sound = MagicMock()
        def get_sound(name):
            return None if "Start" in name else bare_sound
        mock_mgr.return_value.GetSound.side_effect = get_sound

        beam.Fire(target=None, offset=None)

        get_sound_calls = [c.args[0] for c in mock_mgr.return_value.GetSound.call_args_list]
        assert "Tractor Beam Start" in get_sound_calls
        assert "Tractor Beam" in get_sound_calls
        # The bare-name sound's Play should have been called (Start was None so skipped).
        assert bare_sound.Play.call_count >= 1


def test_fire_with_empty_fire_sound_no_sfx():
    """Empty FireSound (no hardpoint setter called): no SFX call attempts."""
    bank = _charged_bank()
    prop = PhaserProperty("No-Sound Hardpoint")
    # SetFireSound never called — default empty.
    bank.SetProperty(prop)

    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        bank.Fire(target=None, offset=None)
        mock_mgr.return_value.GetSound.assert_not_called()


def test_pulse_weapon_shares_canfire_gating():
    """PulseWeapon shares the charge-based CanFire gating with PhaserBank.

    Unlike phasers, PulseWeapon.Fire spawns a discrete projectile bolt rather
    than holding a beam (does NOT flip _firing) — that contract is covered in
    tests/unit/test_pulse_weapon_fire.py.  Here we only assert the shared
    CanFire gate: parent IsOn AND the charge can afford one bolt (its
    NormalDischargeRate × the power-setting scale) — MinFiringCharge is not
    consulted (stbc-oracle `pulse_*_front_40`)."""
    pulse = PulseWeapon("Forward Pulse")
    parent = PhaserSystem("PulseSystem")
    parent.TurnOn()
    parent.AddChildSubsystem(pulse)
    _sm.put(pulse, _max_charge=2.0)
    _sm.put(pulse, _min_firing_charge=1.0)
    _sm.put(pulse, _normal_discharge_rate=1.0)        # cost 1.0 at MED
    _sm.put(pulse, _charge_level=2.0)
    assert pulse.CanFire() == 1
    # Below the per-shot cost gates CanFire off.
    _sm.put(pulse, _charge_level=0.5)
    assert pulse.CanFire() == 0


def test_pulse_weapon_fire_no_module_is_no_op():
    """With no bound PulseWeaponProperty/module name, discrete Fire is a
    silent no-op — no _firing flip, no crash."""
    pulse = PulseWeapon("Forward Pulse")
    parent = PhaserSystem("PulseSystem")
    parent.TurnOn()
    parent.AddChildSubsystem(pulse)
    _sm.put(pulse, _max_charge=2.0)
    _sm.put(pulse, _min_firing_charge=1.0)
    _sm.put(pulse, _charge_level=2.0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        pulse.Fire(None, None)  # must not raise
    assert pulse.IsFiring() == 0
