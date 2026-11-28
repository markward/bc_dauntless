"""Hold-fire on a target ahead routes phaser damage through apply_hit
each tick (so shield/hull condition decreases)."""
from tests.helpers import sub_members as _sm
from unittest.mock import patch

import pytest

from engine.appc.math import TGPoint3
from engine.host_loop import _advance_combat
from tests.helpers.beams import prime_lit_banks
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members


def _target_with_shields(at_y=50.0, hull_max=10000.0, shields_strength=5000.0):
    """Stand-in target ship with hull + full shields at ship_pos+Y*at_y.

    Raises shields by going to YELLOW alert — combat.apply_hit gates
    shield absorption on the generator being powered (IsOn)."""
    from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
    from engine.appc.properties import ShieldProperty
    from engine.appc.ships import ShipClass, ShipClass_Create
    tgt = ShipClass_Create("Target")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(hull_max)
    ship_members.put(tgt, _hull=hull)
    shields = ShieldSubsystem("Shields")
    for f in range(ShieldProperty.NUM_SHIELDS):
        shields.SetMaxShields(f, shields_strength)
    ship_members.put(tgt, _shield_subsystem=shields)
    obj_members.put(tgt, _radius=20.0)
    tgt.SetAlertLevel(ShipClass.YELLOW_ALERT)
    return tgt


def test_held_fire_decreases_target_shield(galaxy_red):
    ship = galaxy_red
    sys_ = ship.GetPhaserSystem()
    for i in range(sys_.GetNumWeapons()):
        bank = sys_.GetWeapon(i)
        _sm.put(bank, _charge_level=_sm.get(bank, '_max_charge'))

    target = _target_with_shields()
    obj_members.set_containing_set(target, ship.GetContainingSet())  # same set: Ruling 5 weapon guard
    p = ship.GetWorldLocation()
    target.SetWorldLocation(TGPoint3(p.x, p.y + 50.0, p.z))
    ship.SetTarget(target)

    front_before = target.GetShields().GetCurrentShields(0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        sys_.StartFiring(target)
        prime_lit_banks(sys_)
        _advance_combat([ship, target], dt=0.1, ship_instances=None)
    front_after = target.GetShields().GetCurrentShields(0)
    assert front_after < front_before, (
        f"Held-fire should decrement front shield; before={front_before}, after={front_after}"
    )


def test_target_drifts_out_of_arc_bank_auto_stops(galaxy_red):
    ship = galaxy_red
    sys_ = ship.GetPhaserSystem()
    for i in range(sys_.GetNumWeapons()):
        bank = sys_.GetWeapon(i)
        _sm.put(bank, _charge_level=_sm.get(bank, '_max_charge'))

    target = _target_with_shields()
    obj_members.set_containing_set(target, ship.GetContainingSet())  # same set: Ruling 5 weapon guard
    p = ship.GetWorldLocation()
    target.SetWorldLocation(TGPoint3(p.x, p.y + 50.0, p.z))
    ship.SetTarget(target)

    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        sys_.StartFiring(target)
    firing_before = sum(sys_.GetWeapon(i).IsFiring() for i in range(sys_.GetNumWeapons()))
    # Galaxy SingleFire(1) → exactly one bank fires.
    assert firing_before == 1

    # Move target directly astern of the player.
    target.SetWorldLocation(TGPoint3(p.x, p.y - 50.0, p.z))

    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        _advance_combat([ship, target], dt=0.1, ship_instances=None)
    firing_after = sum(sys_.GetWeapon(i).IsFiring() for i in range(sys_.GetNumWeapons()))
    assert firing_after == 0, (
        f"Out-of-arc auto-stop; before={firing_before}, after={firing_after}"
    )


def _count_impacts(ship, target, ticks, dt=1.0 / 60):
    """Count the hull flashes and shield splashes a resting beam presents.

    Since Stage 9+10 Task E1 the K2 drain presents a resting contact
    natively (it appends to the native hit-VFX table and calls the shield
    splash itself), so the count comes from the native presentation
    observer (tests/helpers/presentation_observer.py), not from Python
    spies on hit_vfx.spawn / host_io.shield_hit. The target gets a real
    headless instance through an owning session map, as the host's is."""
    import pytest
    import _dauntless_host as _h
    from engine.core.tracked_instances import TrackedInstances
    from tests.helpers import presentation_observer
    spawns, splashes = [], []

    def seen(kind, *args):
        if kind == "hit_vfx":
            spawns.append(1)
        elif kind == "shield_hit":
            splashes.append(1)

    iid = _h.create_instance(0)
    try:
        with pytest.MonkeyPatch.context() as mp, \
             patch("engine.audio.tg_sound.TGSoundManager.instance"):
            presentation_observer.add(mp, seen)
            instances = TrackedInstances({target: iid}, owns_rows=True)
            for _ in range(ticks):
                _advance_combat([ship, target], dt=dt,
                                ship_instances=instances)
    finally:
        _h.destroy_instance(iid)
    return len(spawns), len(splashes)


def test_a_beam_resting_on_a_bare_hull_flashes_every_frame(galaxy_red):
    ship = galaxy_red
    sys_ = ship.GetPhaserSystem()
    for i in range(sys_.GetNumWeapons()):
        _sm.put(sys_.GetWeapon(i), _charge_level=_sm.get(sys_.GetWeapon(i), '_max_charge'))
    target = _target_with_shields(shields_strength=0.0)   # bare hull
    obj_members.set_containing_set(target, ship.GetContainingSet())  # same set: Ruling 5 weapon guard
    p = ship.GetWorldLocation()
    target.SetWorldLocation(TGPoint3(p.x, p.y + 50.0, p.z))
    ship.SetTarget(target)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        sys_.StartFiring(target)
        prime_lit_banks(sys_)
    spawns, _ = _count_impacts(ship, target, ticks=60)
    assert spawns >= 55, (
        "the hull flash and its sparks must fire every frame the beam is in "
        "contact, not once per damage pulse — got %d in 60 ticks" % spawns)


def test_a_beam_resting_on_a_raised_shield_splashes_every_frame(galaxy_red):
    ship = galaxy_red
    sys_ = ship.GetPhaserSystem()
    for i in range(sys_.GetNumWeapons()):
        _sm.put(sys_.GetWeapon(i), _charge_level=_sm.get(sys_.GetWeapon(i), '_max_charge'))
    target = _target_with_shields()                       # shields up
    obj_members.set_containing_set(target, ship.GetContainingSet())  # same set: Ruling 5 weapon guard
    p = ship.GetWorldLocation()
    target.SetWorldLocation(TGPoint3(p.x, p.y + 50.0, p.z))
    ship.SetTarget(target)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        sys_.StartFiring(target)
        prime_lit_banks(sys_)
    _, splashes = _count_impacts(ship, target, ticks=60)
    assert splashes >= 55, (
        "the shield splash must fire every frame the beam is in contact — "
        "got %d in 60 ticks" % splashes)
