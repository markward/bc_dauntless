"""TorpedoTube.Fire — discrete shot. Decrements _num_ready, stamps
_last_fire_time, auto-stops _firing.  Gated on (parent on AND _num_ready > 0).
"""
from tests.helpers import sub_members as _sm
from engine.appc.math import TGPoint3
from engine.appc.subsystems import TorpedoTube, TorpedoSystem
from tests.helpers import ship_members


def _loaded_tube(num_ready=1, max_ready=1):
    from tests.helpers.torpedo_fixtures import arm
    tube = TorpedoTube("Forward Torpedo 1")
    parent = TorpedoSystem("Torpedoes")
    arm(parent)     # a ship and a slot-0 script: the tube launches
    parent.TurnOn()
    parent.AddChildSubsystem(tube)
    _sm.put(tube, _max_ready=max_ready)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=num_ready)
    _sm.put(tube, _reload_delay=40.0)
    return tube


def _AheadTarget():
    """A live target dead ahead of a default-oriented tube (Direction (0,1,0)),
    so Task 7's aim-resolve + +/-30 degree cone gate both pass -- used by
    tests that only care about Fire's bookkeeping, not the gates themselves.
    A real ship: the kernel aims only at objects the mirror names."""
    from engine.appc.ships import ShipClass_Create
    target = ShipClass_Create("Ahead")
    target.SetTranslateXYZ(0.0, 100.0, 0.0)
    return target


def test_can_fire_true_when_loaded_and_on():
    tube = _loaded_tube()
    assert tube.CanFire() == 1


def test_can_fire_false_when_empty():
    tube = _loaded_tube(num_ready=0)
    assert tube.CanFire() == 0


def test_can_fire_false_when_parent_off():
    tube = _loaded_tube()
    tube.GetParentSubsystem().TurnOff()
    assert tube.CanFire() == 0


def test_fire_decrements_num_ready():
    tube = _loaded_tube(num_ready=1)
    tube.Fire(target=None, offset=None)
    assert tube.GetNumReady() == 0


def test_fire_records_target():
    """Task 7: a targeted Fire only stamps _target/_target_offset once the
    aim-point resolve + cone both pass (a bare string has no world position
    to resolve, so it can no longer stand in for the target here). The
    offset is owned by C++ (Task 8): a non-TGPoint3 reads back None."""
    tube = _loaded_tube()
    target = _AheadTarget()
    tube.Fire(target=target, offset="hit_point")
    assert _sm.get(tube, '_target') is target
    assert _sm.get(tube, '_target_offset') is None


def test_fire_records_tgpoint3_offset():
    """A TGPoint3 offset round-trips through the owned stamp."""
    from engine.appc.math import TGPoint3
    tube = _loaded_tube()
    off = TGPoint3()
    off.x, off.y, off.z = 1.0, 2.0, 3.0
    tube.Fire(target=_AheadTarget(), offset=off)
    got = _sm.get(tube, '_target_offset')
    assert (got.x, got.y, got.z) == (1.0, 2.0, 3.0)


def test_fire_with_none_target_succeeds():
    tube = _loaded_tube()
    tube.Fire(target=None, offset=None)
    assert tube.GetNumReady() == 0


def test_fire_auto_stops_firing():
    """Torpedoes are discrete-shot — _firing flips False immediately after
    the launch.  The parent WeaponSystem.IsFiring() unifies child firing
    state with the held trigger."""
    tube = _loaded_tube()
    tube.Fire(target=None, offset=None)
    assert tube.IsFiring() == 0


def test_fire_stamps_last_fire_time():
    """BC inits _last_fire_time to -1000.0, GAME time, not -inf
    (combat-and-damage.md:757) — see test_torpedo_tube_reload.py."""
    tube = _loaded_tube()
    assert tube.GetLastFireTime() == -1000.0
    tube.Fire(target=None, offset=None)
    assert tube.GetLastFireTime() > -1000.0


def test_fire_no_ops_when_empty():
    tube = _loaded_tube(num_ready=0)
    tube.Fire(target=None, offset=None)
    assert tube.GetNumReady() == 0  # no underflow
    assert tube.GetLastFireTime() == -1000.0  # no fire-time update


# ── PR 2b: spawn-path tests ────────────────────────────────────────────────
from unittest.mock import patch  # noqa: E402

import App  # noqa: E402
from engine.appc.projectiles import _active  # noqa: E402
from engine.appc.properties import WeaponSystemProperty  # noqa: E402


def _galaxy_tube_with_photon_script():
    """Set up a TorpedoTube parented to a TorpedoSystem with a PhotonTorpedo
    script bound at slot 0.  Returns (tube, parent_system, parent_ship)."""
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import TorpedoSystem, TorpedoTube as _TT
    from engine.appc.math import TGPoint3
    ship = ShipClass_Create("Test")
    parent = TorpedoSystem("Torpedoes")
    parent.TurnOn()
    parent_prop = WeaponSystemProperty("Torpedoes")
    parent_prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    parent.SetProperty(parent_prop)
    ship_members.put(ship, _torpedo_system=parent)
    # Wire parent_ship back-reference so _climb_to_ship works.
    _sm.put(parent, _parent_ship=ship)
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    tube = _TT("Forward Torpedo 1")
    _sm.put(tube, _max_ready=1)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=1)
    _sm.put(tube, _reload_delay=40.0)
    parent.AddChildSubsystem(tube)
    return tube, parent, ship


def _sovereign_tube_photon_and_quantum():
    """A TorpedoTube parented to a system carrying TWO ammo types — Photon at
    slot 0, Quantum at slot 1 — each with its real projectile script, mirroring
    sovereign.py:627-630.  Returns (tube, parent_system, ship)."""
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import TorpedoSystem, TorpedoTube as _TT
    from engine.appc.math import TGPoint3
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    ship = ShipClass_Create("Test")
    parent = TorpedoSystem("Torpedoes")
    parent.TurnOn()
    parent_prop = WeaponSystemProperty("Torpedoes")
    parent_prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo2")
    parent_prop.SetTorpedoScript(1, "Tactical.Projectiles.QuantumTorpedo")
    parent.SetProperty(parent_prop)
    parent.AddAmmoType(TorpedoAmmoType(
        "Photon", launch_speed=19.0, power_cost=20.0, max_torpedoes=200,
        script="Tactical.Projectiles.PhotonTorpedo2"))
    parent.AddAmmoType(TorpedoAmmoType(
        "Quantum", launch_speed=22.0, power_cost=30.0, max_torpedoes=60,
        script="Tactical.Projectiles.QuantumTorpedo"))
    ship_members.put(ship, _torpedo_system=parent)
    _sm.put(parent, _parent_ship=ship)
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    tube = _TT("Forward Torpedo 1")
    _sm.put(tube, _max_ready=1)
    tube._resize_slots()    # as ships.py sizes a hardpoint tube
    _sm.put(tube, _num_ready=1)
    _sm.put(tube, _reload_delay=40.0)
    parent.AddChildSubsystem(tube)
    return tube, parent, ship


def test_fire_spawns_the_selected_ammo_types_projectile_not_slot_zero():
    """Switching to Quantum must fire a QUANTUM (damage 900), not the slot-0
    Photon (damage 550).  BC reads the fired script from the SELECTED ammo
    type's descriptor (weapon-firing-mechanics.md +0x104), not a fixed slot.
    Regression: _spawn_torpedo hardcoded GetTorpedoScript(0), so the magazine
    debit tracked the selection while the projectile stayed Photon."""
    _active.clear()
    tube, parent, _ = _sovereign_tube_photon_and_quantum()
    parent.SetCurrentAmmoSlot(1)                 # select Quantum
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        tube.Fire(target=None, offset=None)
    assert len(_active) == 1
    assert _sm.get(_active[-1], '_damage') == 900.0          # Quantum, not Photon's 550
    _active.clear()


def test_fire_default_selection_still_spawns_slot_zero_photon():
    """No explicit selection → lowest slot (Photon) — unchanged."""
    _active.clear()
    tube, _, _ = _sovereign_tube_photon_and_quantum()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        tube.Fire(target=None, offset=None)
    assert _sm.get(_active[-1], '_damage') == 550.0          # Photon
    _active.clear()


def test_fire_plays_the_selected_ammo_types_launch_sound():
    """The launch SFX must track the selection too (Quantum Torpedo, not the
    slot-0 Photon Torpedo sound)."""
    _active.clear()
    tube, parent, _ = _sovereign_tube_photon_and_quantum()
    parent.SetCurrentAmmoSlot(1)
    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        tube.Fire(target=None, offset=None)
        mock_mgr.return_value.GetSound.assert_called_with("Quantum Torpedo")
    _active.clear()


def test_fire_spawns_torpedo_with_script_visuals():
    _active.clear()
    tube, _, _ = _galaxy_tube_with_photon_script()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        tube.Fire(target=None, offset=None)
    assert len(_active) == 1
    torp = _active[-1]
    assert torp._core_texture.endswith("TorpedoCore.tga")
    assert torp._core_size_a == 0.2
    assert _sm.get(torp, '_damage') == 500.0
    assert _sm.get(torp, '_guidance_lifetime') == 6.0
    _active.clear()


def test_fire_dumbfires_when_no_target_lock():
    _active.clear()
    tube, _, ship = _galaxy_tube_with_photon_script()
    _sm.put(ship, _target=None)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        tube.Fire(target=None, offset=None)
    torp = _active[-1]
    assert _sm.get(torp, '_target_ship') is None
    assert _sm.get(torp, '_velocity').Length() > 0.0
    _active.clear()


def test_fire_stamps_target_lock_but_launch_ignores_its_position():
    """BC-faithful launch (Task 6, audited §2.4.1): the target lock is still
    stamped onto the torpedo for guidance, but it never steers the launch
    velocity — that stays straight out the tube's authored (default,
    ship-forward) Direction, even though the target sits off to the side.

    Task 7: only a TARGETED Fire (target passed explicitly, and only once it
    clears the aim-resolve + +/-30 degree cone gates) stamps the homing
    state — mirrors the real dispatch path, where update_weapons passes the
    ship's locked target straight into Fire().  The target sits at bearing
    ~14 degrees (off-axis, inside the cone) so the gate passes but the
    launch-ignores-aim assertion below still has something to prove."""
    _active.clear()
    tube, _, ship = _galaxy_tube_with_photon_script()
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass_Create
    tgt = ShipClass_Create("Tgt")       # a real ship: the mirror names it
    tgt.SetTranslateXYZ(50.0, 200.0, 0.0)
    _sm.put(ship, _target=tgt)
    ship_members.put(ship, _target_subsystem=None)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        assert tube.Fire(target=_sm.get(ship, '_target'), offset=None) is True
    torp = _active[-1]
    assert _sm.get(torp, '_target_ship') is _sm.get(ship, '_target')
    assert _sm.get(torp, '_velocity').x == 0.0
    assert _sm.get(torp, '_velocity').y > 0.0
    _active.clear()


def test_fire_no_script_bound_silent_no_op():
    """No script anywhere (no ammo type, no slot-0 script): the launch
    cannot be made, so the tube does not fire -- a counted no-fire (fire
    control native only, M6), its round NOT spent (the deleted Python spent
    it and launched nothing), nothing spawned, nothing raised."""
    from engine.appc import native_combat as nc
    _active.clear()
    tube, parent, _ = _galaxy_tube_with_photon_script()
    parent.GetProperty().SetTorpedoScript(0, "")
    _sm.put(parent, _ammo_by_slot={})       # owned (Stage 7b): a whole write
    initial_ready = tube.GetNumReady()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        assert tube.Fire(target=None, offset=None) is False
    assert tube.GetNumReady() == initial_ready
    assert len(_active) == 0
    assert nc.counts()["k1_no_fire"]["launch"] == 1
    _active.clear()


def test_fire_plays_launch_sound():
    """PlaySound(name) is BC-unfaithful and was the confirmed root cause of
    torpedo launch sounds pinning to the world origin (no node, no position
    -- see tests/audio/test_torpedo_launch_positional.py for the live-play
    regression test). Fire must instead mirror MissionLib.py's
    GetSound -> AttachToNode(torp.GetNode()) -> Play() sequence."""
    _active.clear()
    tube, _, _ = _galaxy_tube_with_photon_script()
    with patch("engine.audio.tg_sound.TGSoundManager.instance") as mock_mgr:
        mock_snd = mock_mgr.return_value.GetSound.return_value
        tube.Fire(target=None, offset=None)
        mock_mgr.return_value.GetSound.assert_called_with("Photon Torpedo")
        mock_mgr.return_value.PlaySound.assert_not_called()
        torp = _active[-1]
        mock_snd.AttachToNode.assert_called_once()
        (attached_node,), _kw = mock_snd.AttachToNode.call_args
        # The node isn't the SAME object as a fresh torp.GetNode() call (each
        # call mints a new weak _ObjectNodeRef) -- what matters is it
        # resolves to the torpedo's actual position, not the world origin.
        assert attached_node.GetWorldLocation() == torp.GetWorldLocation()
        mock_snd.Play.assert_called_once_with()
    _active.clear()
