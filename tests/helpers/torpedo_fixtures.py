"""Shared torpedo-system test fixtures.

Extracted from tests/unit/test_torpedo_spread_volley.py when the Dual/Quad
spread fan was removed (Task 5 of the BC-faithful weapon dispatch branch —
the file's feature died with it, but Task 6/7's launch-fidelity tests reuse
exactly this ship+tube construction).

Task 7 adds the fire-gate helpers (``make_ship_with_two_tubes``,
``LiveTarget``-position helpers, and the game-clock drivers) used by
tests/unit/test_torpedo_fire_gates.py.
"""
from tests.helpers import sub_members as _sm
import math as _math

from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.properties import WeaponSystemProperty
from engine.appc.subsystems import TorpedoSystem, TorpedoTube
from tests.helpers import ship_members


def LiveTarget(x, y, z):
    """A live target at a fixed world location: a real ship (fire control
    is native only, M3: the kernel aims only at objects the mirror names --
    a duck-typed stand-in would be a counted no-fire, unnamed_target)."""
    from engine.appc.ships import ShipClass_Create
    target = ShipClass_Create("Target")
    target.SetTranslateXYZ(float(x), float(y), float(z))
    return target


def identity_rotation():
    R = TGMatrix3(); R.MakeIdentity()
    return R


def system_with_tubes(num_tubes, *, target=None, rot=None):
    """Build a TorpedoSystem with `num_tubes` ready PhotonTorpedo tubes on a
    ship at the origin with an (optional) axis-aligned rotation and target
    lock.  Returns (system, ship)."""
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create("Test")
    ship.SetWorldLocation(TGPoint3(0, 0, 0))
    if rot is not None:
        ship.SetMatrixRotation(rot)
    _sm.put(ship, _target=target)
    ship_members.put(ship, _target_subsystem=None)

    parent = TorpedoSystem("Torpedoes")
    parent.TurnOn()
    prop = WeaponSystemProperty("Torpedoes")
    prop.SetTorpedoScript(0, "Tactical.Projectiles.PhotonTorpedo")
    parent.SetProperty(prop)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=parent)

    for i in range(num_tubes):
        tube = TorpedoTube("Torpedo %d" % i)
        _sm.put(tube, _max_ready=1)
        tube._resize_slots()    # as ships.py sizes a hardpoint tube's
        _sm.put(tube, _num_ready=1)
        _sm.put(tube, _reload_delay=40.0)
        parent.AddChildSubsystem(tube)
    return parent, ship


def make_ship_with_two_tubes():
    """A ship with a 2-tube TorpedoSystem (both tubes facing +Y — the
    default Direction — with an identity ship rotation), for Task 7's
    fire-gate tests.  Returns (ship, system, (tube1, tube2))."""
    system, ship = system_with_tubes(2, rot=identity_rotation())
    t1 = system.GetChildSubsystem(0)
    t2 = system.GetChildSubsystem(1)
    return ship, system, (t1, t2)


def make_ship_with_torpedo_chains(firing_chain_string: str, *, num_tubes=4):
    """A ship whose TorpedoSystem authors ``firing_chain_string`` on its
    WeaponSystemProperty (Galaxy/Sovereign-style — Task 3's
    ``SetFiringChainString``).  BC's tactical "torpedo spread" toggle IS the
    firing-chain selector (``SetFiringChainMode``); this fixture builds a
    loadout for Task 8's chain-selection tests.  Returns the ship."""
    system, ship = system_with_tubes(num_tubes)
    system.GetProperty().SetFiringChainString(firing_chain_string)
    return ship


def make_target_at(pos: TGPoint3) -> LiveTarget:
    """A live target at the given world position."""
    return LiveTarget(pos.x, pos.y, pos.z)


def pos_at_bearing_deg(bearing_deg: float, distance: float = 500.0) -> TGPoint3:
    """A world position `distance` GU out, `bearing_deg` degrees off the
    tube's forward (+Y) axis, swept toward +X (tube Right).  bearing 0.0 is
    dead ahead; 30.0 sits exactly on the cone boundary."""
    a = _math.radians(bearing_deg)
    return TGPoint3(distance * _math.sin(a), distance * _math.cos(a), 0.0)


def advance_game_clock_to(t: float) -> float:
    """Set the GAME clock (the one _game_time() in weapon_subsystems.py
    reads) to an absolute value.  Returns the value set."""
    import App
    App.g_kTimerManager._time = float(t)
    return float(t)


def advance_game_clock_by(dt: float) -> float:
    """Advance the GAME clock by a relative delta.  Returns the new value."""
    import App
    now = float(getattr(App.g_kTimerManager, "_time", 0.0)) + float(dt)
    App.g_kTimerManager._time = now
    return now


def arm(system, ship=None, script="Tactical.Projectiles.PhotonTorpedo"):
    """Give a bare TorpedoSystem what a hardpoint system has before its
    tubes can launch (fire control native only, M3: the kernel makes no
    launch with no firing ship or no module -- a counted no-fire): a parent
    ship, and a torpedo property with a slot-0 script when it has none.
    Returns the ship."""
    from engine.appc.ships import ShipClass_Create
    if ship is None:
        ship = ShipClass_Create("Test")
    if system.GetProperty() is None:
        prop = WeaponSystemProperty(system.GetName())
        prop.SetTorpedoScript(0, script)
        system.SetProperty(prop)
    _sm.put(system, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=system)
    return ship


def reload_step(tube, dt: float = 0.0) -> None:
    """One reload step of `tube`: the C K0 step of its ship
    (native_combat.k0_weapons, host_loop._advance_weapons' own call; the
    Python UpdateReload it ports was K0's frozen oracle, recorded in
    tests/fixtures/k0_kernel_vectors.json.gz). It steps every weapon of
    that ship. The tube must be one the walk reaches (a weapon of its
    ship's torpedo system), K0 must refuse nothing and must step at least
    one weapon: a tube K0 skipped or refused would make a "no reload"
    assertion pass for the wrong reason."""
    from engine.appc import native_combat as nc
    parent = tube.GetParentSubsystem()
    assert parent is not None, (
        "reload_step: %s has no parent system, so no ship's K0 walk reaches "
        "it" % tube.GetName())
    ship = parent.GetParentShip()
    torps = ship.GetTorpedoSystem() if ship is not None else None
    assert torps is not None and any(
        torps.GetWeapon(i) is tube for i in range(torps.GetNumWeapons())), (
        "reload_step: %s is not a weapon of its ship's torpedo system, so "
        "K0's walk never reaches it" % tube.GetName())
    before = nc.counts()
    refusals = dict(before["k0_refusals"])
    nc.k0_weapons([ship], dt)
    after = nc.counts()
    assert after["k0_refusals"] == refusals, (
        "K0 refused the tube's ship", refusals, after["k0_refusals"])
    assert after["k0_steps"] > before["k0_steps"], (
        "K0 stepped no weapon", before["k0_steps"], after["k0_steps"])
