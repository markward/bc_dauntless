"""A small world for walking stock SDK AI trees with no mission launch.

Moved from ``tests/unit/test_ai_sdk_scripts_differential.py`` (native App
layer Stage 5a Task 7), so the Stage 5a glue pin
(``tests/unit/test_stage5a_glue_pin.py``) walks the same scene for N ships.
Our design: a test scene, not SDK behaviour.

* :func:`world` builds set "S": fully equipped attackers around one
  ``Target``, a waypoint ``WP1`` and, if asked, one hostile torpedo.
* :func:`retire_previous_side` drops what a previous world left behind, in
  the order that lets it finalise cleanly.
* :func:`launch_torpedo` adds one hostile torpedo inbound on the origin.
"""
import gc
import itertools
import math
import sys

import App


def retire_previous_side():
    """Drop everything the previous side's world left behind, in the order
    that lets it finalise cleanly.

    * its sets, event handlers and condition groups (the per-test reset clears
      the same tables): handlers and groups would hear this side's events,
      and posting them allocates ids;
    * its garbage, collected on a THROWAWAY id counter: a condition's teardown
      allocates ids and would otherwise run inside this side at a
      collector-timing-dependent point and shift every id after it;
    * only then the SDK condition scripts' shared "internal instances" (one
      per ship name in a module global, which a new condition would reuse with
      the old verdict). Clearing them BEFORE the collection would make the old
      conditions' finalisers raise KeyError on removing their own entry."""
    from engine.appc import projectiles
    from engine.appc.objects import ObjectGroup
    from engine.core import ids
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers()
    ObjectGroup._live.clear()
    ObjectGroup._by_name.clear()
    projectiles._active.clear()
    projectiles._groups.clear()
    projectiles._scan_mark_dirty()
    import _dauntless_host
    # The native walk state holds the last walk's nodes, and the
    # out-of-action slot the last ship (the oracle's globals went with its
    # install's undo).
    _dauntless_host.aitree_release_walk_state()
    # The id registry holds every TGObject strongly (the condition scripts'
    # event wrappers among them, and through them the conditions); the
    # per-test reset clears it too.
    ids._registry.clear()
    ids._weak_registry.clear()
    side_counter = ids._counter
    ids._counter = itertools.count(10 ** 9)
    try:
        for _ in range(3):
            gc.collect()
    finally:
        ids._counter = side_counter
    # Conditions that outlive the collection (the harness's instance-level
    # wrappers keep a few reachable) give their reference back NOW, while the
    # shared entry exists, and are told their finaliser has nothing to do.
    mod = sys.modules.get("Conditions.ConditionIncomingTorps")
    if mod is not None:
        class _Retired:
            def RemoveReference(self, *args):
                pass
        for obj in gc.get_objects():
            if type(obj) is mod.ConditionIncomingTorps and not isinstance(
                    obj.pInternal, _Retired):
                obj.pInternal.RemoveReference(obj, obj.pCodeCondition)
                obj.pInternal = _Retired()
    for name, mod in list(sys.modules.items()):
        if name.startswith("Conditions.") and isinstance(
                getattr(mod, "g_dInternalInstances", None), dict):
            mod.g_dInternalInstances.clear()


def launch_torpedo(pSet, announce=False):
    """One hostile torpedo 100 GU ahead of the origin (+Y), closing at
    50 GU/s."""
    from engine.appc import projectiles
    from engine.appc.math import TGPoint3
    torp = projectiles.Torpedo()
    torp.SetTranslateXYZ(0, 100, 0)
    torp._velocity = TGPoint3(0, -50, 0)
    projectiles.register(torp)
    pSet.AddObjectToSet(torp, "Torp")
    if announce:
        projectiles._post_set_transition(torp, entered=True)


def _equipped_ship(x, y):
    """A ship at (`x`, `y`, 0) with the subsystems the SDK AI smoke tests
    give it: hull, impulse engine, sensors, shields, phasers, torpedoes, warp
    engine."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import (
        HullSubsystem, ShieldSubsystem, PhaserSystem, TorpedoSystem,
        TorpedoAmmoType, ImpulseEngineSubsystem, SensorSubsystem,
        WarpEngineSubsystem)
    ship = ShipClass()
    ship.SetTranslateXYZ(x, y, 0)
    ship._hull = HullSubsystem("H")
    ship._hull.SetMaxCondition(1000.0)
    ship._hull.SetCritical(1)
    ies = ImpulseEngineSubsystem("IES")
    ies.SetMaxSpeed(120.0)
    ies.SetMaxAccel(50.0)
    ies.SetMaxAngularVelocity(0.5)
    ies.SetMaxAngularAccel(0.3)
    ship._impulse_engine_subsystem = ies
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(100.0)
    sensors.SetCondition(100.0)
    ship.SetSensorSubsystem(sensors)
    shields = ShieldSubsystem("Sh")
    for face in range(ShieldSubsystem.NUM_SHIELDS):
        shields.SetMaxShields(face, 100.0)
    # A whole write: the row owns the faces (Stage 3a), a read is a tuple.
    shields._current_shields = [80.0] * ShieldSubsystem.NUM_SHIELDS
    ship.SetShieldSubsystem(shields)
    ship._phaser = PhaserSystem("P")
    ship._phaser._parent_ship = ship
    ship._torpedo_system = TorpedoSystem("T")
    ship._torpedo_system._parent_ship = ship
    ship._torpedo_system._ammo_by_slot = {
        0: TorpedoAmmoType("Photon", launch_speed=19.0)}
    ship._warp_engine_subsystem = WarpEngineSubsystem("WES")
    return ship


def world(target_y=400.0, torpedo=False, n_ships=1):
    """Set "S" with `n_ships` fully equipped ships, ``Target`` (hull only),
    a waypoint ``WP1`` and, if asked, one hostile torpedo inbound on the
    origin. Returns ``(ships, target)``.

    One ship is ``Ours`` at the origin with ``Target`` `target_y` GU ahead
    (+Y). More are ``Ours0``, ``Ours1``, ... evenly on the circle of radius
    `target_y` around ``Target`` in the XY plane, ``Ours0`` at the origin;
    every ship faces +Y."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import HullSubsystem
    pSet = App.SetClass_Create()
    pSet.SetName("S")
    App.g_kSetManager._sets["S"] = pSet
    ships = []
    for i in range(n_ships):
        angle = 2.0 * math.pi * i / n_ships
        ship = _equipped_ship(target_y * math.sin(angle),
                              target_y - target_y * math.cos(angle))
        name = "Ours" if n_ships == 1 else "Ours%d" % i
        pSet.AddObjectToSet(ship, name)
        ships.append(ship)
    target = ShipClass()
    target.SetTranslateXYZ(0, target_y, 0)
    target._hull = HullSubsystem("H")
    target._hull.SetMaxCondition(1000.0)
    pSet.AddObjectToSet(target, "Target")
    wp = App.Waypoint_Create("WP1", "S", None)
    wp.SetTranslateXYZ(1500.0, 300.0, 0.0)
    if torpedo:
        from engine.appc import projectiles
        projectiles._active.clear()
        projectiles._groups.clear()
        projectiles._scan_mark_dirty()
        launch_torpedo(pSet)
    return ships, target
