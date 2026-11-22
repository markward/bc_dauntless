from engine.appc import c_getters as _c_getters
from engine.appc.objects import DamageableObject
from engine.appc.math import TGPoint3
from engine.appc.subsystems import PoweredSubsystem
from engine.appc import native_combat
import engine.dev_mode as dev_mode

# A plain import: c_getters (imported above) already requires the host
# extension. The tick queues (Stage 8d) hold the queued alert levels.
import _dauntless_host as _h


class ShipClass(DamageableObject):
    WG_INVALID = 0
    WG_PRIMARY = 1
    WG_SECONDARY = 2
    WG_TERTIARY = 3
    WG_TRACTOR = 4
    GREEN_ALERT = 0
    YELLOW_ALERT = 1
    RED_ALERT = 2

    # The subsystem slots, OWNED by the C++ mirror row (native App layer
    # Stage 7b Task 3, spec 2026-11-18 §4; our design): the row is the only
    # copy, a read resolves its handle. An OwnedMountRef also re-pushes the
    # ship's mount order (native_combat.push_mount_order) when a slot's
    # identity changes, and the warp slot the ship's `arriving` flag on
    # every write (Weapon.FireDumb's warp-in hold reads the slot's slide).
    # _hull is the reference rocks.rock.effective_radius reads via GetHull().
    _sensor_subsystem = native_combat.OwnedMountRef("Subsystem")
    _cloaking_subsystem = native_combat.OwnedMountRef("Subsystem")
    _hull = native_combat.OwnedMountRef("Subsystem")
    # The weapon systems K1 reads (set by SetupProperties / Set*System).
    _phaser_system = native_combat.OwnedMountRef("Subsystem")
    _pulse_weapon_system = native_combat.OwnedMountRef("Subsystem")
    _tractor_beam_system = native_combat.OwnedMountRef("Subsystem")
    _torpedo_system = native_combat.OwnedMountRef("Subsystem")
    # What the motion kernel reads.
    _impulse_engine_subsystem = native_combat.OwnedMountRef("Subsystem")
    _warp_engine_subsystem = native_combat.OwnedMountRef("Subsystem",
                                                         arriving=True)
    # The native power piece's plant and its pump's consumers, in attach
    # order (subsystem_step.h THE POWER PIECE). _powered_consumers reads a
    # tuple: _attach_subsystem writes it whole.
    _power_subsystem = native_combat.OwnedMountRef("Subsystem")
    _powered_consumers = native_combat.OwnedRefList("Subsystem")
    # The native repair piece's bay (subsystem_step.h THE REPAIR PIECE).
    _repair_subsystem = native_combat.OwnedMountRef("Subsystem")
    # What the K2 beam kernel reads: the lock, the Manual Aim offset, the
    # shield generator and the cached hull box (all rebound, never mutated).
    # The lock and the Manual Aim pair are OWNED by the row (native App
    # layer Stage 7c Task 2, spec 2026-11-18 §2; our design): the offset
    # reads a fresh TGPoint3 (or None), the flag a bool.
    _target_subsystem = native_combat.OwnedRef("Subsystem")
    _use_target_offset = native_combat.OwnedScalar(bool)
    _manual_target_offset = native_combat.OwnedOffset()
    _shield_subsystem = native_combat.OwnedMountRef("Subsystem")
    # None, or ((cx, cy, cz), (hx, hy, hz)): reads None when unset, `del`
    # writes None (OwnedHullBox; spec 2026-11-18 §8.4).
    _shield_hull_box = native_combat.OwnedHullBox()
    # SetHurtable(0) makes the ship immune (IsImmuneToDamage): the native
    # hit reads it (native damage Task 3).
    _hurtable = native_combat.OwnedScalar(bool)
    # SetInvincible(1): the ship cannot die (ruling M1). Mirrored with the
    # hit's other inputs (native damage Task 4); the death check reads it at
    # delivery, in Python. A Subsystem field has the name, so the key is
    # qualified.
    _invincible = native_combat.OwnedScalar(bool, key="Object._invincible")
    # The articulation state (poses and in-flight transitions) and the
    # hardpoint leaf are the ship's native record's members, written by the
    # native articulation step and articulation's C queries
    # (native/src/host/articulation_native.h; C runtime phase 2 Task 16):
    # no attribute.
    # The motion fields kernel M writes, OWNED by the C++ mirror row (native
    # App layer Stage 3c, spec 2026-11-14 section 4.1; our design): the row
    # is the only copy while the ship has one, a read is the row's value (a
    # point is a FRESH TGPoint3: edit a copy and nothing changes, so every
    # writer writes a whole value) and a write of a value the row cannot
    # hold raises TypeError at the setter. With no row they are plain
    # attributes (native_combat.OwnedScalar, OwnedPoint, OwnedOptTuple).
    # `_current_speed` is a float;
    # `_current_angular_velocity` (the body rate) a TGPoint3; the inertial
    # drift snapshot, the angular setpoint and the keyboard turn fraction
    # TGPoint3 or None; the motion law's velocity vector `(vx, vy, vz,
    # speed)` and commanded acceleration `(ax, ay, az)` (GetAccelerationTG)
    # tuples or None.
    _current_speed = native_combat.OwnedScalar(float)
    _current_angular_velocity = native_combat.OwnedPoint()
    _drift_velocity = native_combat.OwnedPoint(optional=True)
    _target_angular_velocity_setpoint = native_combat.TurnGoalSetpoint(
        optional=True)
    _motion_vel = native_combat.OwnedOptTuple(4)
    _acceleration = native_combat.OwnedOptTuple(3)
    _target_angular_velocity_fraction = native_combat.OwnedPoint(
        optional=True)
    # The stored turn goal still owns the angular setpoint (it steers it):
    # Python's former `_turn_goal[1] is _target_angular_velocity_setpoint`,
    # which fresh-copy reads cannot keep. Set by the goal's steering
    # (_steer_turn_goal; kernel M's steer in C++), cleared by any other
    # setpoint write and by a new goal (native_combat.TurnGoalSetpoint,
    # OwnedTurnGoal).
    _turn_goal_owns_setpoint = native_combat.OwnedScalar(
        bool, key="turn_goal_owns_setpoint")
    # Kernel M's inputs, OWNED by the row (native App layer Stage 7c Task 2,
    # spec 2026-11-18 §4.2-4.3; our design): SetSpeed's command, read as a
    # fresh (float, TGPoint3, int) or None, and the stored turn goal, read
    # as a fresh [spec, None] or None (kernel M steers it). A value the row
    # cannot hold raises TypeError at the setter, counted
    # (native_combat.OwnedSpeedSetpoint, OwnedTurnGoal). `_stationary` is an
    # int (IsStationary returns it; the kernels test its truth).
    _speed_setpoint = native_combat.OwnedSpeedSetpoint()
    _turn_goal = native_combat.OwnedTurnGoal()
    _stationary = native_combat.OwnedScalar(int)
    # The AI roster's due stamp (an absolute game time), OWNED by the row
    # (native App layer Stage 3c Task 9, spec 5.1; our design): aitree.cc
    # reads and writes it, the row is the only copy while the ship has one.
    # An unstamped ship with a row reads NaN (the walk's "no stamp"). With
    # no row it is a plain attribute the native roster never reads, which
    # reads AttributeError until it is set: a row-less ship is walked every
    # tick (counted, ai_driver.roster_refusals). A value the row cannot hold
    # raises TypeError at the setter (native_combat.OwnedScalar).
    _ai_next_walk_due = native_combat.OwnedScalar(
        float, key="ai_next_walk_due")
    # The sensor range a nebula scaled is the ship's native record member
    # (ObjectRow nebula_sensor_saved / nebula_sensor_base), written only by
    # the C deliveries (native/src/host/nebula_sensor.h; C runtime phase 2
    # Task 16): no attribute.
    # The in-system warp flight is native (C runtime phase 2 Task 15;
    # native/src/host/travel_native.h): a _dauntless_host.WarpFlight in the
    # instance dict, its presence on the row for kernel M; InSystemWarp,
    # StopInSystemWarp and IsDoingInSystemWarp are C methods, the flight's
    # end is _dauntless_host.warp_end_in_system_warp. No attribute.
    # The AI slot, mirrored as the row's has_ai (native App layer Stage 3c
    # Task 10, spec 5.2; our design): every write of `_ai` pushes whether it
    # holds an AI, so the native AI roster skips a ship without one (the
    # player, stations, derelicts) with no Python GetAI. Since Stage 5c Task
    # 3 (spec R11, plan P10) the same write also pushes the root's AiNode
    # handle as ai_root (-1 None, -2 an AI with no row). Since Stage 7c
    # Task 3 the row OWNS it (native_combat.OwnedAiRoot: nothing in
    # __dict__ while the row lives, a -2 root kept in `_ai_keep`): read and
    # write the attribute (ai_teardown, ship_death, SetAI, ClearAI, rocks
    # do), never __dict__.
    _ai = native_combat.OwnedAiRoot()
    # What the articulation state rule reads (articulation_step.cc; native
    # App layer Stage 3c Task 11, spec 6.2; our design): the NPC rule's "has
    # a target" as the row's has_target (`_target`'s truthiness, GetTarget()
    # as the rule tests it) and the player rule's alert level as its
    # alert_level. Both OWNED by the row since Stage 7c Task 2 (spec
    # 2026-11-18 §6): `_target` is the Object row's `ship_target` ref, and
    # every write of it also writes has_target
    # (native_combat.OwnedTargetRef; a referent the mirror cannot name is
    # kept and reads back as itself); `_alert_level` an int.
    _target = native_combat.OwnedTargetRef()
    _alert_level = native_combat.OwnedScalar(int, key="alert_level")

    def __init__(self):
        super().__init__()
        # Ships default to HAILABLE in native Appc — missions call
        # SetHailable(FALSE) to REMOVE specific ships from the bridge Hail menu
        # (E1M2 debris/asteroids; E3/E6 hulks, probes, transports, Keldon,
        # Warbird — 21 such calls across the SDK vs only planets/stations that
        # opt IN via SetHailable(TRUE)). Overrides ObjectClass's default of
        # non-hailable set by super().__init__(). This is why E1M2's "Facility"
        # (a FedOutpost ship) is hailable without any explicit call. A
        # member of the native record (objects_native.h), set with no event.
        # The identity (genus, species, affiliation, damage resolution, the
        # specular coefficient, the net player id, docked, destroy broken
        # systems) is native too, and the strings, the net type and the
        # object emitters are Python-object slots, all written there (C
        # runtime phase 2 Task 13, ships_native.h). The row-backed fields
        # below are the bridge's owned descriptors' (Task 20 deletes them);
        # their App methods are C over the same row.
        _h.object_init(self, "ship")
        self._ai = None
        # Subsystem slots — None until populated by hardpoint loader.
        # SDK callers commonly chain `pShip.GetTorpedoSystem().GetNumAmmoTypes()`
        # but typically guard with `if pSystem:` first.  See sdk/.../App.py:5394+.
        self._sensor_subsystem = None
        self._impulse_engine_subsystem = None
        self._warp_engine_subsystem = None
        self._torpedo_system = None
        self._phaser_system = None
        self._pulse_weapon_system = None
        self._tractor_beam_system = None
        self._shield_subsystem = None
        self._power_subsystem = None
        self._repair_subsystem = None
        # Powered consumers in attach order.  The power plant's pump
        # (subsystem_step.cc power_flow) serves the sensor array first, then
        # walks this list in order so earlier-attached systems get first
        # claim on the conduit budget.  Populated by _attach_subsystem.
        self._powered_consumers: list = []
        # Cloaking device — None on most ships (only birdofprey, warbird,
        # vorcha, sunbuster, kessok*, matankeldon declare one). Created on
        # demand by SetupProperties when a CloakingSubsystemProperty is found.
        self._cloaking_subsystem = None
        # Hull is created lazily by SetupProperties() when a HullProperty is
        # found in the property set (SDK App.py:5382-5383).  Stays None for
        # ships with no hardpoint applied.
        self._hull = None
        # Targeting state
        self._target = None
        self._target_subsystem = None
        # Manual Aim (BC "mouse pick fire", H key): a target-LOCAL, unscaled
        # aim point picked off the target's hull under the cursor each tick
        # by engine.manual_aim.update. While _use_target_offset is set,
        # GetTargetOffsetTG() hands this back instead of the locked
        # subsystem's position -- E3M1.FixTargeting's UseTargetOffsetTG(0) is
        # the documented way back ("fix the targeted location to match the
        # targeted subsystem"). Spec: docs/superpowers/specs/
        # 2026-09-15-manual-aim-pick-fire-design.md
        self._manual_target_offset = None
        self._use_target_offset = False
        # Immunity flags (SDK App.py:5482-5485). Invincible is a permanent
        # "never take damage" mark (E7M2 boss ships); Hurtable is the toggled
        # form (E3M1 flips it around scripted player-invulnerability windows).
        # A ship is immune to gameplay damage when invincible OR not hurtable.
        # Real bools, not the truthy _Stub — combat.apply_hit gates on them.
        self._invincible = False
        self._hurtable = True
        self._stationary: int = 0
        # Alert level — RED at spawn. Measured on the original exe across
        # eleven campaign missions (stbc-oracle bible §13 N2): every
        # non-player ship, station and asteroid reads alert 2 from the first
        # snapshot, and the player is the only object at green — because
        # MissionLib.CreatePlayerShip (MissionLib.py:605) explicitly sets the
        # player GREEN, an instruction that only makes sense against a red
        # default. (This used to be GREEN, reasoning from that same line the
        # other way round.) SetupProperties applies the alert → power policy
        # once the subsystems exist, so a spawned NPC has its weapons hot and
        # its shields up, as the scene captures show.
        self._alert_level: int = ShipClass.RED_ALERT
        # Setpoints are AI-written; _current_* are integrator-owned and
        # ramp toward those setpoints each tick.
        # Setpoints default to None (no AI input yet) — explicitly stored
        # as real instance attrs so getattr() returns None (written when
        # TGObject's catch-all answered a _Stub instead). The integrator's
        # no-setpoint early-out depends on this.
        self._speed_setpoint = None
        self._target_angular_velocity_setpoint = None
        # The motion law's state (kernel M's): the velocity vector and the
        # speed it was last stepped to, the acceleration it last commanded,
        # the keyboard turn fraction, and a stored turn goal (TurnToward* /
        # TurnDirectionsToDirections).
        self._motion_vel = None
        self._acceleration = None
        self._target_angular_velocity_fraction = None
        self._turn_goal = None
        self._turn_goal_owns_setpoint = False
        self._current_speed: float = 0.0
        self._current_angular_velocity: TGPoint3 = TGPoint3(0.0, 0.0, 0.0)


    # GetAI is a C method descriptor: engine/appc/c_getters.py.

    # ── The motion API (C runtime phase 2 Task 14) ─────────────────────────
    # SetSpeed, SetImpulse, GetSpeedSetpoint, SetTargetAngularVelocityDirect
    # / Fraction, GetTargetAngularVelocitySetpoint, GetImpulse, IsReverse,
    # SetVelocity, CompleteStop, TurnDirectionsToDirections and
    # TurnTowardOrientation / Direction / Location / Difference are C method
    # descriptors (methods/ship.def; native/src/host/ship_motion_native.h):
    # the turns steer on kernel M's own law. Their Python is frozen in the
    # p2_ship_motion_api contract and, for the steer, in
    # tests/helpers/oracle_motion.py.

    def GetAngularVelocityTG(self) -> TGPoint3:
        """The ship's actual angular velocity, world space (rad/s). Ships turn
        through _current_angular_velocity (body frame, the motion law); the base
        ObjectClass field this used to return is never written for a ship, so
        it read (0, 0, 0) mid-turn. The original reports the live rate
        (stbc-oracle telemetry xm `w`); the drop-and-watch camera predicts the
        target's rotation from it."""
        cav = self._current_angular_velocity
        if not (cav.x or cav.y or cav.z):
            # Not turning under its own controller: a drifter or rock spins by
            # SetAngularVelocity (kernel M's drift step) -- that field.
            return super().GetAngularVelocityTG()
        v = TGPoint3(cav.x, cav.y, cav.z)
        v.MultMatrixLeft(self.GetWorldRotation())          # R . w_body
        return v

    def GetAngularVelocity(self, space: int = None) -> TGPoint3:
        cav = self._current_angular_velocity
        if not (cav.x or cav.y or cav.z):
            return super().GetAngularVelocity() if space is None else super().GetAngularVelocity(space)
        import App
        if space == getattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE", 1):
            return TGPoint3(cav.x, cav.y, cav.z)
        return self.GetAngularVelocityTG()

    # ── Pure-math kinematic helpers ──────────────────────────────────────────
    # No state read/written beyond the explicit arg list (GetPredictedPosition)
    # or the ship's world transform (GetRelativePositionInfo).  SDK signatures
    # live on PhysicsObjectClass; canonical callers are AI.PlainAI.TurnToOrientation
    # and the Intercept family.
    def GetPredictedPosition(self, p, v, a, t):
        """Kinematic forecast: p + v*t + 0.5*a*t²."""
        t2_half = 0.5 * t * t
        return TGPoint3(
            p.x + v.x * t + a.x * t2_half,
            p.y + v.y * t + a.y * t2_half,
            p.z + v.z * t + a.z * t2_half,
        )

    # GetRelativePositionInfo is a C method descriptor (Stage 4b):
    # engine/appc/c_getters.py; its old body is frozen in
    # tests/helpers/oracle_app_getters.py.

    # InSystemWarp / StopInSystemWarp / IsDoingInSystemWarp are C method
    # descriptors (C runtime phase 2 Task 15; methods/ship.def, their
    # docstrings there): native/src/host/travel_native.h. The AI warp speed
    # (400 GU/s, every ship: _dauntless_host.WARP_AI_SPEED_GUPS) and the
    # facing gate (cos 0.985: WARP_FACING_COS) are its constants.


    # Multiplayer player id (SDK App.py:5514-5515). Real int accessors.


    # ── Ship-level identity ──────────────────────────────────────────────────


    # SWIG surface: loadspacehelper.py:85 forwards the hardpoint stats'
    # optional 'SpecularCoef'. Was a silent _Stub no-op before this existed.


    # ── Alert level ──────────────────────────────────────────────────────────
    # SDK callers: MissionLib.py:605 (reset to GREEN at mission start),
    # BridgeHandlers.py:1442 (bridge crew behavior keys off this).


    # ── Subsystem accessors ──────────────────────────────────────────────────
    # Mirror sdk/.../App.py:5394-5455.  Loaders that need to populate these
    # call the matching Set*Subsystem method (Phase 2 hardpoint integration).


    # ── Weapon-group lookup by WG_* enum ─────────────────────────────────────
    # Matches sdk/.../TacticalInterfaceHandlers.py:387-405 dispatch.  PR 2's
    # FireWeapons event handler calls this; included now so the surface is
    # ready when that wiring lands.


    # GetShields (the SDK-facing alias) is a C method descriptor:
    # engine/appc/c_getters.py.
    # GetCloakingSubsystem is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    # IsCloaked is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    # GetHull is a C method descriptor: engine/appc/c_getters.py.


    # ── Property -> subsystem dispatch ───────────────────────────────────────
    # Walks self.GetPropertySet() and copies template values onto the live
    # ship + subsystems.  Mirrors SDK loadspacehelper.py:94 — called once,
    # right after the hardpoint module's LoadPropertySet() populates the set.
    #
    # Scope: Ship (mass, inertia), Impulse, Warp, Hull.  Other subsystems
    # (phasers, shields, sensors, torpedoes, repair, cloak, power) keep their
    # constructor defaults until a caller proves they need plumbing.


    # ── Script ───────────────────────────────────────────────────────────────
    def SetScript(self, script: str) -> None:
        """ObjectClass.SetScript, then resolve the hardpoint leaf: the edge
        where the ship's script becomes known (native App layer Stage 3c
        Task 11, spec 6.2; our design). SDK loadspacehelper.CreateShip and
        Multiplayer.SpeciesToShip.CreateShip both call SetScript before the
        hardpoint reload, SetupProperties and AddObjectToSet (SDK-forced
        order), so a ship has its leaf before its first subsystem stage and
        the native articulation step never has to call SDK script code
        (GetShipStats) per tick.

        Resolved once per ship, as articulation.leaf_for always was: a ship
        whose leaf is already resolved keeps it, so the leaf is resolved
        from the FIRST non-empty script (a second SetScript before the
        first tick keeps the first leaf, where before Stage 3c the leaf was
        resolved lazily at the first tick; the SDK calls SetScript once per
        ship). An empty script resolves nothing -- leaf_for on a ship with
        no script would cache "" for good (MAP R5)."""
        super().SetScript(script)
        if script and _h.art_leaf(self) is None:
            from engine.appc import articulation
            articulation.leaf_for(self)

    # ── Targeting ────────────────────────────────────────────────────────────
    # GetTarget is a C method descriptor: engine/appc/c_getters.py.


    # ── Manual Aim (mouse pick fire) ─────────────────────────────────────


    # ── Lifecycle state ──────────────────────────────────────────────────────

    # DestroyBrokenSystems (SDK App.py:5486-5487). Real int getter so
    # subsystem_cascade's gate reads a genuine 0/1 instead of a truthy _Stub.


    # Immunity (SDK App.py:5482-5485). Real 0/1 getters so combat.apply_hit
    # reads a genuine flag, never a truthy _Stub. The two flags mean
    # different things (spec 2026-11-02-native-damage-design.md, ruling M1 --
    # the scripts' reading: E3M5 "Set ship invincible so it won't actually
    # blow up", E3M1's drill, E8M2's Matan disable):
    #   SetHurtable(0)   -> the ship takes no damage (IsImmuneToDamage);
    #   SetInvincible(1) -> damage lands, the ship never begins dying
    #                       (engine/appc/death_check.py).


    # IsDying / SetDying / IsDead / SetDead live on DamageableObject, where BC
    # declares them (App.py:5363-5365).

    # ── Subsystem iteration ───────────────────────────────────────────────────
    # Phase 1 ships have no subsystems registered for matching; these stubs
    # terminate while-loops that follow the SDK pattern:
    #   kIter = pShip.StartGetSubsystemMatch(type)
    #   pSub  = pShip.GetNextSubsystemMatch(kIter)
    #   while (pSub != None): ...

    # StartGetSubsystemMatch / GetNextSubsystemMatch / EndGetSubsystemMatch
    # are C methods (native/src/host/methods/ship.def; native/src/host/
    # subsystem_match.h), installed right after this class body. The CT_*
    # tag -> subsystem-class table is engine.appc.subsystem_types' (shared
    # with GetObjType / IsTypeOf), pushed to C at that module's import; a
    # Property class in the tag slot (a pre-flip save) and any other
    # non-int filter go to its subsystem_class_for_ct, and a None or unknown
    # filter is an empty iterator, so SDK while-loops terminate cleanly.

    # --- Death script (SDK App.py:5476-5478) --------------------------------
    # Missions attach a per-object death callback:
    #   pObject.SetDeathScript(__name__ + ".AsteroidExploding")
    # BC's engine runs it (single arg = the dying object) when the object
    # begins dying — our ship_death.begin() calls RunDeathScript there.


# The table's getters for ShipClass, from the moment the class exists (Stage 4a).
_c_getters.install(ShipClass)


# SetupProperties' pass-2 ammo resolver is C (C runtime phase 2 Task 13;
# native/src/host/ships_native.cc resolve_torpedo_ammo): its callers and
# tests import it from here.
_resolve_torpedo_ammo = _h.ship_resolve_torpedo_ammo


# R5's stock identity for the native radiation driver (native App layer
# Stage 4d Task 2; our design): ShipClass's own GetWarpEngineSubsystem as
# defined, captured at import.
# native_combat._warp_stock compares a class's against it, so an override, or
# a patch of ShipClass's own method made before the class's first mirror row
# registers, is refused. Cached per type at that registration (until
# native_combat.reset): a patch made after it is ignored (our design).
_STOCK_GET_WARP_ENGINE_SUBSYSTEM = ShipClass.__dict__["GetWarpEngineSubsystem"]

# R5's stock identities for the native defensive-cloak controller (native App
# layer Stage 4d Task 3; our design): the ShipClass getters the step reads
# as row fields (GetAI `_ai` has_ai, GetTarget `_target` has_target, GetHull,
# GetCloakingSubsystem, GetPowerSubsystem), as installed (four are C
# descriptors, c_getters), captured at import; native_combat._defensive_roles.
_STOCK_DEFENSIVE_SHIP = tuple(
    (name, ShipClass.__dict__[name])
    for name in ("GetAI", "GetTarget", "GetHull", "GetCloakingSubsystem",
                 "GetPowerSubsystem"))

# R5's stock identities for the native warp-state step (native App layer
# Stage 4d Task 5; our design): the methods its slide's guards and hold
# stand in for, as ShipClass resolves them at import (IsDead, IsDying and
# GetContainingSet are C descriptors, c_getters), and PhysicsObjectClass's
# SetAngularVelocity (RockClass's own is rock._STOCK_ROCK_SET_ANGULAR_
# VELOCITY); native_combat._warp_hold_stock.
_STOCK_WARP_HOLD = tuple(
    (name, getattr(ShipClass, name))
    for name in ("IsDead", "IsDying", "GetContainingSet", "SetTranslate",
                 "SetMatrixRotation", "_publish_velocity"))
_STOCK_SET_ANGULAR_VELOCITY = getattr(ShipClass, "SetAngularVelocity")


def ShipClass_Create(class_name: str = "") -> ShipClass:
    """Construct a ShipClass with default empty subsystem instances.

    Mirrors Appc's ShipClass constructor which allocates default subsystem
    objects so that `pShip.GetTorpedoSystem().SetAmmoType(...)` works on a
    freshly-created ship before SetupProperties is called.  Mission scripts
    rely on this pattern (E2M0:720, E2M2:467, E5M2:307, E3M5:243) without
    null-guarding — so the ships factory must hand back a fully-furnished
    ship instance.
    """
    from engine.appc.subsystems import (
        TorpedoSystem, PhaserSystem, PulseWeaponSystem, TractorBeamSystem,
        SensorSubsystem, ImpulseEngineSubsystem, WarpEngineSubsystem,
        ShieldSubsystem, PowerSubsystem, RepairSubsystem,
    )
    ship = ShipClass()
    ship.SetName(class_name)
    ship.SetTorpedoSystem(TorpedoSystem("Torpedo System"))
    ship.SetPhaserSystem(PhaserSystem("Phaser System"))
    ship.SetPulseWeaponSystem(PulseWeaponSystem("Pulse Weapon System"))
    ship.SetTractorBeamSystem(TractorBeamSystem("Tractor Beam System"))
    ship.SetSensorSubsystem(SensorSubsystem("Sensor Subsystem"))
    ship.SetImpulseEngineSubsystem(ImpulseEngineSubsystem("Impulse Engines"))
    ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Engines"))
    ship.SetShieldSubsystem(ShieldSubsystem("Shield Generator"))
    ship.SetPowerSubsystem(PowerSubsystem("Power Plant"))
    ship.SetRepairSubsystem(RepairSubsystem("Engineering"))
    return ship


def ShipClass_GetObject(pSet, name: str) -> "ShipClass | None":
    if pSet is None:
        from engine.appc.sets import SetClass_GetNull
        pSet = SetClass_GetNull()
    obj = pSet.GetObject(name)
    if isinstance(obj, ShipClass):
        return obj
    return None


def ShipClass_Cast(obj) -> "ShipClass | None":
    if isinstance(obj, ShipClass):
        return obj
    return None


_UNSET = object()  # sentinel for ShipClass_GetObjectByID dispatch


def ShipClass_GetObjectByID(pSet_or_id, obj_id=_UNSET) -> "ShipClass | None":
    """Accept both 1-arg (obj_id) and 2-arg (pSet, obj_id) SDK calling conventions.

    The real Appc signature is GetObjectByID(pSet, id); many SDK scripts pass a
    null set as the first argument.  Our headless version ignores the set.

    Dispatch is sentinel-based so that a caller passing None as the explicit id
    (2-arg SDK form: ShipClass_GetObjectByID(SetClass_GetNull(), None)) is
    correctly treated as the 2-arg form rather than collapsing to 1-arg."""
    if obj_id is _UNSET:
        # 1-arg engine form: ShipClass_GetObjectByID(id)
        real_id = pSet_or_id
    else:
        # 2-arg SDK form: ShipClass_GetObjectByID(pSet, id)
        real_id = obj_id
    try:
        from engine.core.ids import get_object_by_id
    except ImportError:
        # Interpreter shutdown: sys.meta_path is None. Reachable from
        # ConditionPulseReady.__del__ -> GetWeapons -> this lookup (same
        # class of failure App.PulseWeapon_Cast guards).
        return None
    obj = get_object_by_id(real_id)
    if isinstance(obj, ShipClass):
        return obj
    return None
