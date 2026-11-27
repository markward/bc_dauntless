"""A small world for walking stock SDK AI trees with no mission launch.

Moved from ``tests/unit/test_ai_sdk_scripts_differential.py`` (native App
layer Stage 5a Task 7; the file is ``test_ai_sdk_scripts_vectors.py`` since
Stage 7c Task 4), so the Stage 5a glue pin
(``tests/unit/test_stage5a_glue_pin.py``) walks the same scene for N ships.
Our design: a test scene, not SDK behaviour.

* :func:`world` builds set "S": fully equipped attackers around one
  ``Target``, a waypoint ``WP1`` and, if asked, one hostile torpedo.
* :func:`retire_previous_side` drops what a previous world left behind, in
  the order that lets it finalise cleanly.
* :func:`launch_torpedo` adds one hostile torpedo inbound on the origin.
* :data:`CASES` builds the tree of each SDK AI script that has a smoke test
  (moved here from the SDK differential for the Stage 5c exit pin,
  ``tests/unit/test_ai_walk_nothing_due_no_python.py``).
"""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_ids  # noqa: E402
import gc
import math
import sys

import App
from tests.helpers import ship_members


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
    from engine.core import ids
    import _dauntless_host as _hg
    App.g_kSetManager._sets.clear()
    App.g_kEventManager.RemoveAllBroadcastHandlers()
    _hg.object_groups_unlist()          # THE GROUP REGISTRY (objects_native.h)
    _hg.object_groups_clear_index()
    projectiles._active.clear()
    projectiles._scan_mark_dirty()       # its groups go with the mark
    import _dauntless_host
    # The native walk state holds the last walk's nodes, and the
    # out-of-action slot the last ship (the oracle's globals went with its
    # install's undo).
    _dauntless_host.aitree_release_walk_state()
    # The id registry holds every TGObject strongly (the condition scripts'
    # event wrappers among them, and through them the conditions); the
    # per-test reset clears it too.
    obj_ids.strong_clear()
    ids.clear_weak()        # the conditions' native id entries too (B6)
    side_counter = obj_ids.COUNTER.next
    obj_ids.COUNTER.next = 10 ** 9
    try:
        for _ in range(3):
            gc.collect()
    finally:
        obj_ids.COUNTER.next = side_counter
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
    _sm.put(torp, _velocity=TGPoint3(0, -50, 0))
    projectiles.register(torp)
    pSet.AddObjectToSet(torp, "Torp")
    if announce:
        # ET_TORPEDO_ENTERED_SET as the launch's set join posts it (the C
        # registration, torpedoes_native.cc post_set_transition: source and
        # destination the torpedo).
        import App
        evt = App.TGEvent_Create()
        evt.SetEventType(App.ET_TORPEDO_ENTERED_SET)
        evt.SetSource(torp)
        evt.SetDestination(torp)
        App.g_kEventManager.AddEvent(evt)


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
    ship_members.put(ship, _hull=HullSubsystem("H"))
    ship.GetHull().SetMaxCondition(1000.0)
    ship.GetHull().SetCritical(1)
    ies = ImpulseEngineSubsystem("IES")
    ies.SetMaxSpeed(120.0)
    ies.SetMaxAccel(50.0)
    ies.SetMaxAngularVelocity(0.5)
    ies.SetMaxAngularAccel(0.3)
    ship_members.put(ship, _impulse_engine_subsystem=ies)
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(100.0)
    sensors.SetCondition(100.0)
    ship.SetSensorSubsystem(sensors)
    shields = ShieldSubsystem("Sh")
    for face in range(ShieldSubsystem.NUM_SHIELDS):
        shields.SetMaxShields(face, 100.0)
    # A whole write: the row owns the faces (Stage 3a), a read is a tuple.
    _sm.put(shields, _current_shields=[80.0] * ShieldSubsystem.NUM_SHIELDS)
    ship.SetShieldSubsystem(shields)
    ship._phaser = PhaserSystem("P")
    _sm.put(ship._phaser, _parent_ship=ship)
    ship_members.put(ship, _torpedo_system=TorpedoSystem("T"))
    _sm.put(ship.GetTorpedoSystem(), _parent_ship=ship)
    _sm.put(ship.GetTorpedoSystem(), _ammo_by_slot={
        0: TorpedoAmmoType("Photon", launch_speed=19.0)})
    ship_members.put(ship, _warp_engine_subsystem=WarpEngineSubsystem("WES"))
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
    ship_members.put(target, _hull=HullSubsystem("H"))
    target.GetHull().SetMaxCondition(1000.0)
    pSet.AddObjectToSet(target, "Target")
    wp = App.Waypoint_Create("WP1", "S", None)
    wp.SetTranslateXYZ(1500.0, 300.0, 0.0)
    if torpedo:
        from engine.appc import projectiles
        projectiles._active.clear()
        projectiles._scan_mark_dirty()   # its groups go with the mark
        launch_torpedo(pSet)
    return ships, target


# -- the SDK AI script cases ----------------------------------------------

def _plain(module, setup=None):
    from engine.appc.ai import PlainAI_Create

    def build(ours, target):
        plain = PlainAI_Create(ours, "Test" + module)
        plain.SetScriptModule(module)
        if setup is not None:
            setup(plain.GetScriptInstance())
        return plain
    return build


def compound(module, *args):
    def build(ours, target):
        import importlib
        mod = importlib.import_module(module)
        return mod.CreateAI(ours, *args)
    return build


def _group(name):
    from engine.appc.objects import ObjectGroup
    g = ObjectGroup()
    g.AddName(name)
    return g


def _vec(x, y, z):
    v = App.TGPoint3()
    v.SetXYZ(x, y, z)
    return v


def _trigger_event(inst):
    from engine.appc.events import TGEvent
    evt = TGEvent()
    evt.SetEventType(App.ET_MISSION_START)
    inst.SetEvent(evt)


def _run_script(inst):
    inst.SetScriptModule("MissionLib")
    inst.SetFunction("GetPlayer")


def _maneuver(inst):
    inst.SetLoopFraction(0.25)
    inst.SetTurnAxis(App.TGPoint3_GetModelLeft())
    inst.SetSpeeds(0.0, 0.0)


def _intercept(inst):
    inst.SetTargetObjectName("Target")
    inst.SetMaximumSpeed(120.0)


#: name -> tree builder `build(ours, target)`; one per AI module with a
#: smoke file (tests/unit/test_ai_sdk_scripts_vectors.py's guard parses
#: the smoke files and requires each module here or in its
#: EXCLUDED_MODULES). Moved here from that file (Stage 5c Task 9).
CASES = {
    "plain/GoForward": _plain("GoForward", lambda i: i.SetImpulse(50.0)),
    "plain/Stay": _plain("Stay"),
    "plain/Intercept": _plain("Intercept", _intercept),
    "plain/TurnToOrientation": _plain(
        "TurnToOrientation", lambda i: i.SetObjectName("Target")),
    "plain/CircleObject": _plain(
        "CircleObject", lambda i: (i.SetFollowObjectName("Target"),
                                   i.SetNearFacingVector(_vec(1, 0, 0)))),
    "plain/Defensive": _plain("Defensive", lambda i: i.SetEnemyName("Target")),
    "plain/EvadeTorps": _plain("EvadeTorps"),
    "plain/EvilShuttleDocking": _plain(
        "EvilShuttleDocking", lambda i: i.SetObjectToDockWith("Target")),
    "plain/Flee": _plain(
        "Flee", lambda i: i.SetFleeFromGroup(_group("Target"))),
    "plain/FollowObject": _plain(
        "FollowObject", lambda i: i.SetFollowObjectName("Target")),
    "plain/FollowThroughWarp": _plain(
        "FollowThroughWarp", lambda i: i.SetFollowObjectName("Target")),
    "plain/FollowWaypoints": _plain(
        "FollowWaypoints", lambda i: i.SetTargetWaypointName("WP1")),
    "plain/IntelligentCircleObject": _plain(
        "IntelligentCircleObject",
        lambda i: i.SetFollowObjectName("Target")),
    "plain/ManeuverLoop": _plain("ManeuverLoop", _maneuver),
    "plain/MoveToObjectSide": _plain(
        "MoveToObjectSide", lambda i: (i.SetObjectSide(_vec(1, 0, 0)),
                                       i.SetObjectName("Target"))),
    "plain/Ram": _plain("Ram", lambda i: i.SetTargetObjectName("Target")),
    "plain/RunAction": _plain(
        "RunAction", lambda i: i.SetAction(App.TGAction_CreateNull())),
    "plain/RunScript": _plain("RunScript", _run_script),
    "plain/SelfDestruct": _plain("SelfDestruct"),
    "plain/StarbaseAttack": _plain(
        "StarbaseAttack", lambda i: i.SetTargets(_group("Target"))),
    "plain/StationaryAttack": _plain(
        "StationaryAttack", lambda i: i.SetTargetObjectName("Target")),
    "plain/TorpedoRun": _plain(
        "TorpedoRun", lambda i: i.SetTargetObjectName("Target")),
    "plain/TriggerEvent": _plain("TriggerEvent", _trigger_event),
    "plain/Warp": _plain("Warp"),
    "compound/FedAttack": compound("AI.Compound.FedAttack", "Target"),
    "compound/NonFedAttack": compound("AI.Compound.NonFedAttack", "Target"),
    "compound/CallDamageAI": compound("AI.Compound.CallDamageAI"),
    "compound/FollowThroughWarp": compound(
        "AI.Compound.FollowThroughWarp", "Target"),
    "parts/EvadeTorps": compound("AI.Compound.Parts.EvadeTorps"),
    "parts/ICOMove": compound("AI.Compound.Parts.ICOMove", "Target", {}),
    "parts/NoSensorsEvasive": compound("AI.Compound.Parts.NoSensorsEvasive"),
    "parts/SweepPhasers": compound(
        "AI.Compound.Parts.SweepPhasers", "Target", 0.75, {}),
    "parts/WarpBeforeDeath": compound(
        "AI.Compound.Parts.WarpBeforeDeath", {}),
}
