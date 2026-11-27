"""TorpedoTube.Fire — the dumb-fire path (target=None) must clear any
stale _target lock left by a previous targeted shot.

Reachable in-game: player fires targeted (stamps tube._target), deselects
the target, then taps fire again (target=None). Without clearing, the new
torpedo's homing lookup in _spawn_projectile (``getattr(emitter, "_target",
None)``) would read the STALE lock and home on a target the player no
longer has selected.
"""
from tests.helpers import sub_members as _sm
from unittest.mock import patch

from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import TorpedoSystem, TorpedoTube
from engine.appc.properties import WeaponSystemProperty
from engine.appc.projectiles import _active
from tests.helpers import ship_members


def _Target():
    """A live target ahead (a real ship: the mirror names it)."""
    target = ShipClass_Create("Target")
    target.SetTranslateXYZ(0.0, 100.0, 0.0)
    return target


def _galaxy_tube_with_photon_script(num_ready=2, max_ready=2):
    ship = ShipClass_Create("Test")
    parent = TorpedoSystem("Torpedoes")
    parent.TurnOn()
    parent_prop = WeaponSystemProperty("Torpedoes")
    parent_prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    parent.SetProperty(parent_prop)
    ship_members.put(ship, _torpedo_system=parent)
    _sm.put(parent, _parent_ship=ship)
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    tube = TorpedoTube("Forward Torpedo 1")
    _sm.put(tube, _max_ready=max_ready)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=num_ready)
    _sm.put(tube, _reload_delay=40.0)
    _sm.put(tube, _immediate_delay=0.0)
    parent.AddChildSubsystem(tube)
    return tube, parent, ship


def _clear_gates(tube, parent):
    """Bypass the ship-wide stagger + per-tube ImmediateDelay gates so a
    second Fire() call in the same test tick succeeds deterministically,
    without depending on real game-clock advancement."""
    _sm.put(tube, _last_fire_time=-1000.0)
    _sm.put(parent, _last_system_fire_time=-1000.0)


def test_dumb_fire_after_targeted_fire_clears_stale_lock():
    _active.clear()
    tube, parent, ship = _galaxy_tube_with_photon_script()
    target = _Target()

    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        assert tube.Fire(target=target, offset=None) is True
    first = _active[-1]
    assert _sm.get(first, '_target_ship') is target
    assert _sm.get(tube, '_target') is target

    _clear_gates(tube, parent)

    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        assert tube.Fire(target=None, offset=None) is True
    second = _active[-1]
    assert second is not first
    assert _sm.get(second, '_target_ship') is None
    assert _sm.get(tube, '_target') is None
    _active.clear()
