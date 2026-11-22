from engine.appc import c_getters as _c_getters
from engine.appc.objects import DamageableObject
from engine.appc.math import TGPoint3
from engine.appc.subsystems import PoweredSubsystem, impulse_output_fraction
from engine.appc import native_combat
import engine.dev_mode as dev_mode

# A plain import: c_getters (imported above) already requires the host
# extension. The tick queues (Stage 8d) hold the queued alert levels.
import _dauntless_host as _h


def _frame_rotation(f0, u0, f1, u1):
    """World rotation vector (axis * angle) taking the orthonormal frame
    (f0, u0) onto (f1, u1); both pairs unit and perpendicular."""
    import math as _math
    r0, r1 = f0.Cross(u0), f1.Cross(u1)
    a0, a1 = (r0, f0, u0), (r1, f1, u1)
    # M = T C^T, with C, T the matrices whose columns are the frame axes.
    # Bit-exactness with kernel M (motion_step.cc) relies on Python 3.11's
    # sum() adding floats plainly left to right; 3.12+ sums floats with
    # compensated (Neumaier) summation, which can differ in the last bit --
    # the native motion differential (test_native_motion_differential.py)
    # would catch it.
    m = [[sum((a1[k].x, a1[k].y, a1[k].z)[i] * (a0[k].x, a0[k].y, a0[k].z)[j] for k in range(3))
          for j in range(3)] for i in range(3)]
    c = (m[0][0] + m[1][1] + m[2][2] - 1.0) * 0.5
    c = 1.0 if c > 1.0 else (-1.0 if c < -1.0 else c)
    angle = _math.acos(c)
    if angle < 1e-9:
        return 0.0, 0.0, 0.0
    x, y, z = m[2][1] - m[1][2], m[0][2] - m[2][0], m[1][0] - m[0][1]
    n = _math.sqrt(x * x + y * y + z * z)
    if n < 1e-6:
        # angle ~ pi: the axis from the symmetric part, signs from the largest.
        d = [max(0.0, (m[i][i] + 1.0) * 0.5) for i in range(3)]
        i = d.index(max(d))
        ax = [0.0, 0.0, 0.0]
        ax[i] = _math.sqrt(d[i])
        for j in range(3):
            if j != i:
                ax[j] = (m[i][j] + m[j][i]) * 0.25 / ax[i]
        x, y, z = ax
        n = _math.sqrt(x * x + y * y + z * z)
    k = angle / n
    return x * k, y * k, z * k


def _to_body(R, v):
    """Rᵀ·v: a world vector in the body frame (R's columns are the body axes)."""
    c0, c1, c2 = R.GetCol(0), R.GetCol(1), R.GetCol(2)
    return TGPoint3(c0.x * v.x + c0.y * v.y + c0.z * v.z,
                    c1.x * v.x + c1.y * v.y + c1.z * v.z,
                    c2.x * v.x + c2.y * v.y + c2.z * v.z)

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
    # The articulation state, OWNED by the C++ mirror row (native App layer
    # Stage 3c Task 13, spec 2026-11-14 section 6.3; our design): the native
    # articulation step writes it, a read is a fresh read-only mapping, a
    # write is whole-value (the SPV's force_*). A poses write re-derives
    # has_posed_parts and the pose table (native_combat.OwnedPoseMap).
    _articulation_poses = native_combat.OwnedPoseMap()
    _articulation_transitions = native_combat.OwnedPoseMap(transitions=True)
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
    # The sensor range a nebula scaled (nebula_runtime: the tracker's former
    # `_sensor_saved` dict), OWNED by the row (native App layer Stage 4d
    # Task 1; our design): saved flag and the base range to restore. The
    # native nebula step reads the flag to restore a ship in a set with no
    # nebula; the tracker's reset clears it on every row.
    _nebula_sensor_saved = native_combat.OwnedScalar(
        bool, key="nebula_sensor_saved")
    _nebula_sensor_base = native_combat.OwnedScalar(
        float, key="nebula_sensor_base")
    # The in-system warp flight, KEPT (Stage 7c, spec §4.4): the row holds
    # its presence (kernel M, IsDoingInSystemWarp), the WarpFlight sits in
    # `_insystem_warp_transit_keep` and reads back as itself
    # (native_combat.OwnedKeptPresence).
    _insystem_warp_transit = native_combat.OwnedKeptPresence()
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
        # Hardpoint leaf, resolved lazily once per ship and cached: the lookup
        # imports the ship's script module, which is far too costly per tick.
        # None = not yet resolved; "" = resolved and has no rig.
        self._articulation_leaf: "str | None" = None
        # Setpoints are AI-written; _current_* are integrator-owned and
        # ramp toward those setpoints each tick.
        # Setpoints default to None (no AI input yet) — explicitly stored
        # as real instance attrs so getattr() returns None (written when
        # TGObject's catch-all answered a _Stub instead). The integrator's
        # no-setpoint early-out depends on this.
        self._speed_setpoint = None
        self._target_angular_velocity_setpoint = None
        # The motion law's state (ship_motion): the velocity vector and the
        # speed it was last stepped to, the acceleration it last commanded,
        # the keyboard turn fraction, and a stored turn goal (TurnToward* /
        # TurnDirectionsToDirections).
        self._motion_vel = None
        self._acceleration = None
        self._target_angular_velocity_fraction = None
        self._turn_goal = None
        self._turn_goal_owns_setpoint = False
        self._nebula_sensor_saved = False
        self._nebula_sensor_base = 0.0
        self._current_speed: float = 0.0
        self._current_angular_velocity: TGPoint3 = TGPoint3(0.0, 0.0, 0.0)
        # Active in-system warp: a warp_flight.WarpFlight while the ship is
        # warping, else None. Written by begin_warp_flight (InSystemWarp and
        # the player's dashes), advanced per tick by warp_flight.step,
        # aborted by StopInSystemWarp / SetAI / ClearAI. Eager-init (a real
        # attr) — the integrator
        # branches on it every tick.
        self._insystem_warp_transit = None





    # GetAI is a C method descriptor: engine/appc/c_getters.py.

    # ── Motion setpoints (AI-driven, no physics yet) ─────────────────────────
    # Stay, GoForward, Intercept, et al. call SetSpeed/SetTargetAngularVelocityDirect
    # each AI tick. The Phase-1 slice records the most-recent setpoint so tests
    # can assert "Stay drove speed to 0 and angular velocity to zero." The full
    # PD-solver + Bullet integration lives in the deferred Step 4 of the AI
    # runtime plan.

    def SetSpeed(self, speed, direction, frame) -> None:
        # Defensively copy the direction vec — many SDK call sites pass
        # App.TGPoint3_GetModelForward() (a fresh constant per call,
        # safe) but others reuse a stack-local TGPoint3 and mutate it
        # after the call. Copying here makes SetSpeed's contract
        # independent of caller hygiene. Mirrors the existing copy in
        # SetTargetAngularVelocityDirect.
        self._speed_setpoint = (
            float(speed),
            TGPoint3(direction.x, direction.y, direction.z),
            int(frame),
        )

    def SetImpulse(self, speed, direction, frame) -> None:
        """SDK semantic: ``speed`` is a *fraction* of the ship's
        ImpulseEngine max speed (0.0..1.0, or negative for reverse).

        Evidence in sdk/.../AI/PlainAI/: Flee.py:38 names the argument
        ``fSpeedFraction``; PhaserSweep.py:92 is ``SetSpeedFraction``;
        FollowObject.py:67 defaults ``fGoFastSpeed = 1.0`` and
        multiplies by fuzzy weights in [0, 1] before passing through
        SetImpulse. By contrast SetSpeed takes an absolute GU/s value
        (Intercept.py:243 passes ``fSpeed = fMaxSpeed``). BC's internal
        unit is "game units per second"; the helm tooltip displays via
        ConvertGameUnitsToKilometers (see engine.units).

        We multiply by MaxSpeed here so the integrator can keep
        treating ``_speed_setpoint`` as absolute GU/s — that keeps the
        single integration path simple and matches the way the
        player-control code on the live path already produces
        absolute GU/s.

        Fallback for ships without an IES (or with MaxSpeed == 0):
        store as-is. Many headless tests construct bare ShipClass
        instances and rely on the literal-pass-through behaviour;
        this guard avoids breaking them and matches the
        MaxSpeed-populated guard in ship_motion._effective_motion /
        _PlayerControl.GetTargetSpeed.

        The fraction is of the LIVE max speed (GetMaxSpeed: damaged pods x
        the Engines power slider), as on the player's throttle
        (_PlayerControl.GetTargetSpeed): measured on stbc.exe, an AI/scripted
        Galaxy at Engines 125% reaches 7.875 = 1.25 x 6.3 (stbc-oracle
        `impulse_matrix`). With the engines out (live max 0) the authored max
        is used, so a one-shot order still holds once they are repaired; the
        motion cap keeps the ship at the live limit meanwhile.
        """
        ies = self.GetImpulseEngineSubsystem()
        max_speed = ies.GetAuthoredMaxSpeed() if ies is not None else 0.0
        if max_speed > 0.0:
            # The live rated output: damaged pods x the Engines slider
            # (impulse_output_fraction, the GetMaxSpeed derating).
            rated = max_speed * impulse_output_fraction(ies)
            speed = float(speed) * (rated if rated > 0.0 else max_speed)
        self.SetSpeed(speed, direction, frame)

    def GetSpeedSetpoint(self):
        return getattr(self, "_speed_setpoint", None)

    def SetTargetAngularVelocityDirect(self, vec) -> None:
        # Defensive copy — vec is a TGPoint3 the caller may mutate.
        from engine.appc.math import TGPoint3
        self._target_angular_velocity_setpoint = TGPoint3(vec.x, vec.y, vec.z)
        self._target_angular_velocity_fraction = None
        # Any other angular command ends a stored turn goal (it steered only
        # while it owned the setpoint).
        self._turn_goal = None

    def GetAngularVelocityTG(self) -> TGPoint3:
        """The ship's actual angular velocity, world space (rad/s). Ships turn
        through _current_angular_velocity (body frame, ship_motion); the base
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

    def SetTargetAngularVelocityFraction(self, vec) -> None:
        """BC's player keyboard turn (TacticalInterfaceHandlers.TurnShip): a
        model-space axis whose length is the fraction of the ship's LIVE max
        turn rate (damage x Engines power). TurnShip unitizes the sum of the
        held keys, so a diagonal (yaw + pitch) turns at 0.707 of the rate on
        each axis, not the full rate on both. Resolved against the live max
        every tick in ship_motion, as the max changes with power and damage."""
        from engine.appc.math import TGPoint3
        frac = TGPoint3(vec.x, vec.y, vec.z)
        self._target_angular_velocity_fraction = frac
        self._target_angular_velocity_setpoint = TGPoint3(0.0, 0.0, 0.0)
        self._turn_goal = None

    def GetTargetAngularVelocitySetpoint(self):
        return getattr(self, "_target_angular_velocity_setpoint", None)

    def GetImpulse(self):
        """Current impulse as a FRACTION of authored max speed (0.0..1.0),
        magnitude only — SDK callers negate via IsReverse() (FlyForward.py:9-10)
        and compare against 1.0 for full impulse (E3M1.py:3076). Was a truthy
        _Stub; BridgeHandlers.py:1390 (`GetImpulse() * 9 + 0.1`) and the helm/
        tactical readouts silently degraded. 0.0 when there is no IES or its
        max speed is 0 (no divide-by-zero)."""
        ies = self.GetImpulseEngineSubsystem()
        max_speed = ies.GetAuthoredMaxSpeed() if ies is not None else 0.0
        if not max_speed or max_speed <= 0.0:
            return 0.0
        frac = abs(self._current_speed) / max_speed
        return 1.0 if frac > 1.0 else frac

    def IsReverse(self) -> int:
        """1 iff the ship is moving in reverse (SDK ShipClass.IsReverse). Pairs
        with GetImpulse (which is magnitude-only) to recover signed throttle."""
        return 1 if self._current_speed < 0.0 else 0

    def SetVelocity(self, v: TGPoint3) -> None:
        """Set the velocity (SDK PhysicsObjectClass.SetVelocity): a hard set
        of the vector the motion law flies.

        SDK-forced: BC's impulse law acts on the velocity vector itself, so
        the SDK's hard stops (``StopShip`` "so the ship doesn't drift",
        ``DockWithStarbase.SetupDockPositions``'s ``SetVelocity(0)`` before
        it places the ship facing the bay) are what the law's next step
        starts from. Ours keeps that vector in ``_motion_vel`` and trusts it
        while ``_current_speed == _motion_vel[3]`` (the re-seed contract,
        ship_motion.step_vector_velocity); writing only ``_velocity`` left
        the law flying its old vector, and a ship docked at speed slid
        sideways along its old course (E1M1's first dock).

        So the written vector becomes the law's: ``_motion_vel = (vx, vy,
        vz, _current_speed)``, through its owned-field descriptor (kernel
        M's row sees it). Our design: ``_current_speed`` is left as it is,
        and ``[3]`` copies it so the vector is trusted; the speed stays what
        the law last returned until its next step, which re-derives it from
        the written vector (a setpoint-less drifter, which the law never
        flies, keeps its speed record as before). Nothing is written when
        the write already is the law's own start: the trusted
        ``_motion_vel[:3]``, or zero for a ship with no trusted vector and
        speed 0 (the law would re-seed it at rest anyway), so the no-op is
        bit exact. The engine's own publishes never come here
        (PhysicsObjectClass._publish_velocity)."""
        super().SetVelocity(v)
        x, y, z = float(v.x), float(v.y), float(v.z)
        # Every impulse pod out: the ship flies its frozen drift snapshot,
        # not the law (kernel M and the oracle's engines-out branch), so a
        # standing snapshot takes the written vector (SDK-forced: E2M1's
        # tractor push on the disabled-engines Karoon). None stays None: a
        # powered ship's next step reads a snapshot as "engines back" and
        # re-seeds its speed from it.
        if self._drift_velocity is not None:
            self._drift_velocity = TGPoint3(x, y, z)
        mv = self._motion_vel
        cs = self._current_speed
        if mv is not None and cs == mv[3]:
            if (x, y, z) == (mv[0], mv[1], mv[2]):
                return
        elif cs == 0.0 and x == 0.0 and y == 0.0 and z == 0.0:
            return
        self._motion_vel = (x, y, z, float(cs))

    def CompleteStop(self) -> None:
        """Halt the ship immediately (SDK ShipClass.CompleteStop): zero the
        current linear + angular velocity AND their setpoints so the integrator
        holds at rest instead of ramping back toward a stale command. Also
        cancels any in-flight in-system warp. Was a silent _Stub no-op — an
        AI-ordered all-stop never actually stopped the ship."""
        self._current_speed = 0.0
        self._current_angular_velocity = TGPoint3(0.0, 0.0, 0.0)
        # Zero-speed setpoint (model-forward dir) so the integrator holds at 0.
        self._speed_setpoint = (0.0, TGPoint3(0.0, 1.0, 0.0), 0)
        self._target_angular_velocity_setpoint = TGPoint3(0.0, 0.0, 0.0)
        # The fresh setpoint is no goal's (its write cleared
        # _turn_goal_owns_setpoint): the stored goal ends here, as every other
        # angular command ends it.
        self._turn_goal = None
        self._end_in_system_warp("stopped")     # see SetAI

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

    def TurnDirectionsToDirections(self, primary_from, primary_to,
                                   secondary_from=None, secondary_to=None) -> float:
        """Turn so primary_from lands on primary_to (and, given both, secondary_from
        on secondary_to about it); return an ETA in seconds.

        Called by AI.PlainAI.TurnToOrientation, Defensive and TorpedoRun, and by
        the TurnToward* family below. The 'from' vectors are body axes as they
        point now, so they are stored in the BODY frame, the 'to' vectors in the
        world frame: the ship keeps steering to that goal every physics tick
        (ship_motion -> _steer_turn_goal) until another angular command replaces
        it, as the original does -- one TurnTowardLocation call turns the ship
        exactly as one per frame does (stbc-oracle turnto, *_turnloc*o runs).
        """
        R = self.GetWorldRotation()
        pf = TGPoint3(primary_from.x, primary_from.y, primary_from.z); pf.Unitize()
        pt = TGPoint3(primary_to.x, primary_to.y, primary_to.z); pt.Unitize()
        body_pf = _to_body(R, pf)
        body_sf = st = None
        if secondary_from is not None and secondary_to is not None:
            body_sf = _to_body(R, secondary_from)
            st = TGPoint3(secondary_to.x, secondary_to.y, secondary_to.z)
        return self._begin_turn_goal(("dirs", body_pf, pt, body_sf, st))

    def _begin_turn_goal(self, spec) -> float:
        self._turn_goal = [spec, None]
        # Both live limits from ONE derating walk: impulse_output_fraction walks
        # every engine pod (IsDisabled / GetConditionPercentage), and this runs
        # for every turning ship on every AI update.
        ies = self.GetImpulseEngineSubsystem()
        if ies is not None:
            imp_f = impulse_output_fraction(ies)
            max_aa = ies.GetAuthoredMaxAngularAccel() * imp_f
            max_av = ies.GetAuthoredMaxAngularVelocity() * imp_f
        else:
            max_aa = max_av = 0.0
        primary_angle, roll_angle = self._steer_turn_goal(1.0 / 60.0, max_aa)
        if max_av and max_av > 1e-9:
            return float((abs(primary_angle) + abs(roll_angle)) / max_av)
        return 0.0

    def _turn_goal_vectors(self, spec):
        """(primary_from, primary_to, secondary_from, secondary_to) in world
        space for a stored goal, as the ship stands now (None: no goal left)."""
        R = self.GetWorldRotation()
        if spec[0] == "loc":
            p, loc = spec[1], self.GetWorldLocation()
            d = TGPoint3(p.x - loc.x, p.y - loc.y, p.z - loc.z)
            if d.Length() < 1e-9:
                return None
            d.Unitize()
            return R.GetCol(1), d, None, None
        _, body_pf, pt, body_sf, st = spec
        pf = TGPoint3(body_pf.x, body_pf.y, body_pf.z); pf.MultMatrixLeft(R)
        sf = None
        if body_sf is not None:
            sf = TGPoint3(body_sf.x, body_sf.y, body_sf.z); sf.MultMatrixLeft(R)
        return pf, pt, sf, st

    def _turn_rotation(self, primary_from, primary_to, secondary_from, secondary_to):
        """World axis-angle vector from the 'from' frame to the 'to' frame:
        (av_x, av_y, av_z, primary_angle, roll_angle).

          1. Primary alignment: axis = pf x pt, angle = acos(pf . pt); collinear
             and opposite turns about the ship's own up.
          2. Secondary constraint (skipped when either secondary vector is
             missing or zero): the signed roll between sf and st projected off
             primary_to, added as roll * primary_to.
        """
        import math as _math

        # Normalised copies — avoid mutating caller vecs.
        pf = TGPoint3(primary_from.x, primary_from.y, primary_from.z); pf.Unitize()
        pt = TGPoint3(primary_to.x, primary_to.y, primary_to.z); pt.Unitize()

        # 1. Primary alignment.
        cos_a = pf.Dot(pt)
        if cos_a > 1.0: cos_a = 1.0
        elif cos_a < -1.0: cos_a = -1.0
        primary_angle = _math.acos(cos_a)

        axis = pf.Cross(pt)
        axis_len = axis.Length()
        if axis_len < 1e-9:
            # Collinear: either aligned (angle 0, return zero AV) or
            # opposite (angle π, need a perpendicular axis).
            if primary_angle < 1e-6:
                axis = TGPoint3(0.0, 0.0, 0.0)
            else:
                # Turn about the ship's own up axis: the original yaws an about-face
                # (stbc-oracle turnto, Galaxy turnloc180_0: w = (0, 0, +0.37) world,
                # up stays up). Up projected off pf, so any 'from' axis works; the
                # world axes only if that degenerates too.
                cu = self.GetWorldRotation().GetCol(2)
                k = cu.Dot(pf)
                candidate = TGPoint3(cu.x - pf.x * k, cu.y - pf.y * k, cu.z - pf.z * k)
                if candidate.Length() < 1e-6:
                    candidate = pf.Cross(TGPoint3(0.0, 0.0, 1.0))
                if candidate.Length() < 1e-6:
                    candidate = pf.Cross(TGPoint3(1.0, 0.0, 0.0))
                candidate.Unitize()
                axis = candidate
        else:
            axis.Scale(1.0 / axis_len)  # unit primary rotation axis

        # Angular velocity contribution from primary: magnitude = angle.
        av_x = axis.x * primary_angle
        av_y = axis.y * primary_angle
        av_z = axis.z * primary_angle

        # 2. Secondary constraint.
        # SDK callers (AI/PlainAI/Defensive.py:125, AI/PlainAI/TorpedoRun.py:207)
        # invoke the 2-arg form — no secondary alignment.  Treat that as the
        # zero-magnitude case the algorithm already handles.
        if secondary_from is None or secondary_to is None:
            sf_len = 0.0
            st_len = 0.0
        else:
            sf_len = (secondary_from.x ** 2 + secondary_from.y ** 2 + secondary_from.z ** 2) ** 0.5
            st_len = (secondary_to.x ** 2 + secondary_to.y ** 2 + secondary_to.z ** 2) ** 0.5
        roll_angle = 0.0
        if sf_len > 1e-9 and st_len > 1e-9:
            # Project sf and st onto the plane perpendicular to pt.
            sf = TGPoint3(secondary_from.x, secondary_from.y, secondary_from.z)
            st = TGPoint3(secondary_to.x, secondary_to.y, secondary_to.z)
            sf_proj = TGPoint3(
                sf.x - pt.x * sf.Dot(pt),
                sf.y - pt.y * sf.Dot(pt),
                sf.z - pt.z * sf.Dot(pt),
            )
            st_proj = TGPoint3(
                st.x - pt.x * st.Dot(pt),
                st.y - pt.y * st.Dot(pt),
                st.z - pt.z * st.Dot(pt),
            )
            # Either projection collapses to the zero vector when its source is
            # collinear with primary_to — a secondary vector parallel to the
            # target primary direction carries no roll information at all. That
            # is not an exotic case: any commanded turn of ~90° puts the ship's
            # current up (anti)parallel to the commanded forward, so
            # TurnTowardOrientation and TurnTowardDifference both reach it, and
            # ManeuverLoop hits it on every single loop maneuver.
            #
            # Unitize() leaves a zero vector unchanged (math.py:98-108), so the
            # dot product below would be 0.0 and acos(0) would inject a spurious
            # π/2 roll about primary_to. The sign check cannot catch it either
            # (a zero cross product dots to 0.0, which is not < 0). Live symptom:
            # a loop maneuver commanded as pure pitch got a first setpoint of
            # (-0.280, 0.000, -0.280) — pitch AND yaw — and swung out of its own
            # turn plane; the phantom roll also doubled the returned ETA, which
            # halved the caller's update cadence on top of that.
            #
            # The lengths are Unitize()'s return value (pre-normalisation), so
            # this costs no extra maths. Degenerate ⇒ leave roll_angle at 0.0.
            sf_proj_len = sf_proj.Unitize()
            st_proj_len = st_proj.Unitize()
            if sf_proj_len > 1e-9 and st_proj_len > 1e-9:
                cos_roll = sf_proj.Dot(st_proj)
                if cos_roll > 1.0: cos_roll = 1.0
                elif cos_roll < -1.0: cos_roll = -1.0
                roll_angle = _math.acos(cos_roll)
                # Sign: positive if (sf_proj × st_proj) is along +pt.
                sign_axis = sf_proj.Cross(st_proj)
                if sign_axis.Dot(pt) < 0.0:
                    roll_angle = -roll_angle
                # The turn still to go is the single rotation taking the current
                # (forward, up) frame onto the goal frame: never more than pi.
                # Adding the nose turn and the roll as two vectors (the old
                # form) overstates it up to 2x, and with a planned turn that
                # means a slower, wandering path.
                k0 = sf.Dot(pf)
                u0 = TGPoint3(sf.x - pf.x * k0, sf.y - pf.y * k0, sf.z - pf.z * k0)
                if u0.Unitize() > 1e-9:
                    av_x, av_y, av_z = _frame_rotation(pf, u0, pt, st_proj)
                else:
                    av_x += pt.x * roll_angle
                    av_y += pt.y * roll_angle
                    av_z += pt.z * roll_angle

        return av_x, av_y, av_z, primary_angle, roll_angle

    def _steer_turn_goal(self, dt: float, max_aa: float):
        """Write the angular setpoint for one tick of the stored turn goal.

        The original plans a cubic: from the angle theta still to turn and the
        rate w already along it, the time to go tau solves
        A tau^2 + 2 w tau = 6 theta (A = live MaxAngularAccel), and the ship
        accelerates at 6 theta / tau^2 - 4 w / tau. From rest that is +A falling
        linearly to -A over tau = sqrt(6 theta / A): a Galaxy (A = 0.12) turns
        45 / 90 / 180 deg in 6.3 / 8.9 / 12.5 s, peaking at A tau / 4 =
        0.19 / 0.27 / 0.37 rad/s -- past its 0.28 MaxAngularVelocity, which this
        does not cap (stbc-oracle turnto, Galaxy turnloc*: within 1% on every
        run; the jerk 2A/tau scales as 1/sqrt(theta)).

        The setpoint is w + a * BC_IMPULSE_TAU, from which ship_motion's law
        steps exactly a * dt. max_aa is the live MaxAngularAccel, passed in by
        the caller that already has it (ship_motion's _effective_motion).
        Returns (primary_angle, roll_angle).
        """
        import math as _math
        goal = self._turn_goal
        vecs = self._turn_goal_vectors(goal[0]) if goal is not None else None
        if vecs is None:
            return 0.0, 0.0
        av_x, av_y, av_z, primary_angle, roll_angle = self._turn_rotation(*vecs)
        R = self.GetWorldRotation()
        # A copy: a row-less ship's read is its own stored point.
        cav = self._current_angular_velocity
        w = TGPoint3(cav.x, cav.y, cav.z)
        w.MultMatrixLeft(R)                                  # world
        theta = (av_x * av_x + av_y * av_y + av_z * av_z) ** 0.5
        if not max_aa or max_aa <= 0.0:
            # No authored accel (props, test rigs): turn at the remaining angle per second.
            ax, ay, az = av_x - w.x, av_y - w.y, av_z - w.z
        else:
            ux, uy, uz = (av_x / theta, av_y / theta, av_z / theta) if theta > 1e-9 else (0.0, 0.0, 0.0)
            w_along = w.x * ux + w.y * uy + w.z * uz
            tau = (_math.sqrt(max(0.0, w_along * w_along + 6.0 * max_aa * theta)) - w_along) / max_aa
            if theta < 1e-6 or tau <= dt:
                ax, ay, az = -w.x / dt, -w.y / dt, -w.z / dt          # land: shed what is left
            else:
                k = 6.0 * theta / (tau * tau)
                ax = k * ux - 4.0 * w.x / tau
                ay = k * uy - 4.0 * w.y / tau
                az = k * uz - 4.0 * w.z / tau
            a = (ax * ax + ay * ay + az * az) ** 0.5
            if a > max_aa:
                ax, ay, az = ax * max_aa / a, ay * max_aa / a, az * max_aa / a
        from engine.appc.ship_motion import BC_IMPULSE_TAU
        target = _to_body(R, TGPoint3(w.x + ax * BC_IMPULSE_TAU, w.y + ay * BC_IMPULSE_TAU,
                                      w.z + az * BC_IMPULSE_TAU))
        # Written directly, not through SetTargetAngularVelocityDirect: the goal
        # owns this setpoint, and any other angular command replaces it (the
        # step re-steers only while _turn_goal_owns_setpoint holds: the
        # setpoint write clears it, so it is set after).
        self._target_angular_velocity_setpoint = target
        self._target_angular_velocity_fraction = None
        self._turn_goal_owns_setpoint = True
        return primary_angle, roll_angle

    def TurnTowardOrientation(self, vForward, vUp):
        """Steer world-forward onto vForward and world-up onto vUp.

        The 2-arg orientation form AI.PlainAI.FollowWaypoints.TurnToward
        (sdk/.../FollowWaypoints.py:276) commands. BC's PhysicsObjectClass
        exposes this; we service it on ShipClass by supplying the ship's
        CURRENT forward/up as the 'from' vectors and delegating to the shared
        turn-rate-limited controller (TurnDirectionsToDirections), which writes
        the body-frame angular-velocity setpoint that ship_motion integrates.
        Non-ship physics props keep the PhysicsObjectClass no-op (no IES / no
        turn controller; they never follow waypoints)."""
        R = self.GetWorldRotation()
        primary_from = R.GetCol(1)    # current world forward (model-Y)
        secondary_from = R.GetCol(2)  # current world up
        self.TurnDirectionsToDirections(primary_from, vForward,
                                        secondary_from, vUp)

    def TurnTowardDirection(self, direction_vec) -> float:
        """Set the angular-velocity setpoint to rotate world-forward
        onto a world-space direction vector.

        Distinct from TurnTowardLocation: this entry point takes a
        direction (the caller has already done the
        target − ship_location subtraction, or is passing an
        arbitrary world-space heading). SDK callers:
        AI/PlainAI/FollowObject.py:148, EvadeTorps.py:137,
        Flee.py:142, MoveToObjectSide.py, Warp.py:388,
        AI/Preprocessors.py:1705 (Defensive override direction).

        Returns the ETA estimate from TurnDirectionsToDirections (a
        non-negative float in seconds); Flee/Warp capture it to
        schedule their next AI update. Zero-length direction is a
        no-op — any prior setpoint is preserved.
        """
        d = TGPoint3(direction_vec.x, direction_vec.y, direction_vec.z)
        if d.Length() < 1e-9:
            return 0.0
        d.Unitize()
        forward = self.GetWorldRotation().GetCol(1)
        zero = TGPoint3(0.0, 0.0, 0.0)
        return self.TurnDirectionsToDirections(forward, d, zero, zero)

    def TurnTowardLocation(self, target_vec) -> None:
        """Set the angular velocity setpoint to rotate this ship to face
        a world-space point.

        Thin wrapper on TurnDirectionsToDirections: compute the unit
        direction from ship to target, read current world-forward from
        column 1 of the world rotation (see CLAUDE.md ↦ "Rotation matrix
        convention"), call the solver with (forward, target_dir,
        zero, zero) so primary alignment runs but no secondary roll
        constraint applies. If the ship is already at the target (zero
        distance) this is a no-op so any prior setpoint is preserved
        and the solver doesn't see a NaN direction.

        Called by AI.PlainAI.Intercept.Update each tick to face the
        predicted intercept point.
        """
        loc = self.GetWorldLocation()
        diff = TGPoint3(
            target_vec.x - loc.x,
            target_vec.y - loc.y,
            target_vec.z - loc.z,
        )
        if diff.Length() < 1e-9:
            return
        # The POINT is the goal: the direction to it is re-taken every tick as
        # the ship moves (the original tracks it at full impulse too --
        # stbc-oracle turnto, Galaxy turnloc90_0s / turnloc180_0s).
        self._begin_turn_goal(("loc", TGPoint3(target_vec.x, target_vec.y, target_vec.z)))

    def TurnTowardDifference(self, difference_vec) -> float:
        """Steer through a world-space rotation *delta* and return its ETA.

        The odd one out of the TurnToward* family: the argument is neither a
        point nor a heading but an axis·angle (rotation) vector — the turn axis
        scaled by the radians still to turn. Sole SDK caller
        AI/PlainAI/ManeuverLoop.py:121-126 builds it as
        ``vTurnAxis`` (model space) → ``MultMatrixLeft(GetWorldRotation())``
        → ``Scale(fTurnLeft)``, so it arrives already in WORLD frame: do not
        re-apply the ship rotation to it.

        Both the nose and the roll reference are rotated by the delta and handed
        to TurnDirectionsToDirections, because the delta is a whole-frame
        rotation. Steering only the nose would silently ignore any component
        about the ship's own forward axis — a pure roll leaves forward
        unchanged, and ManeuverLoop reaches exactly that case whenever its turn
        axis is model-forward.

        Returns the ETA in seconds from the shared controller. ManeuverLoop
        halves it to schedule its next update, so a zero return means it
        re-polls every tick; a zero-length delta is a no-op that preserves any
        prior setpoint (TurnTowardDirection's convention).
        """
        from engine.appc.math import TGMatrix3

        angle = (difference_vec.x ** 2 + difference_vec.y ** 2
                 + difference_vec.z ** 2) ** 0.5
        if angle < 1e-9:
            return 0.0
        axis = TGPoint3(difference_vec.x / angle,
                        difference_vec.y / angle,
                        difference_vec.z / angle)
        delta = TGMatrix3().MakeRotation(angle, axis)

        R = self.GetWorldRotation()
        forward, up = R.GetCol(1), R.GetCol(2)
        target_forward = TGPoint3(forward.x, forward.y, forward.z)
        target_forward.MultMatrixLeft(delta)
        target_up = TGPoint3(up.x, up.y, up.z)
        target_up.MultMatrixLeft(delta)
        return self.TurnDirectionsToDirections(forward, target_forward,
                                              up, target_up)

    # AI in-system warp speed (warp_flight._ai_speed): ONE fixed speed for
    # every ship, as BC -- measured 74.95 GU/s on a Galaxy (MaxSpeed 6.3) and
    # 74.92 on a Kessok Heavy (3.7), stbc-oracle warp_* captures (bible 7.3).
    # Ours is 400, not 75 (Mark, 2026-09-28): our regions put bodies several
    # times farther out than BC's sets (E1M2's Haven ~3,300 GU from the start
    # vs BC's ~440), so BC's speed would make a trip to a planet ~20x longer
    # than BC's; 400 keeps the trips near BC's feel. No flash: an intercept
    # is not a warp.
    IN_SYSTEM_WARP_SPEED_GUPS = 400.0
    # The ship must be pointing at the target (within ~10°) before the warp
    # engages — BC ships visibly turn onto the warp vector first, and the
    # caller (SDK Intercept.Update) keeps steering via TurnTowardLocation
    # until we accept.
    IN_SYSTEM_WARP_FACING_COS = 0.985

    def InSystemWarp(self, target, distance) -> int:
        """Begin (or report) a sub-light warp toward `target`.

        Multi-frame transit model: when the ship is beyond `distance` of the
        target's surface (its GetRadius() + `distance` from its centre, as
        BC) AND its nose is on the target (IN_SYSTEM_WARP_FACING_COS),
        begin a WarpFlight (engine/appc/warp_flight.py) toward it and return
        1. Each tick warp_flight.step cruises the ship at
        IN_SYSTEM_WARP_SPEED_GUPS -- straight while the
        line keeps every body's clearance, routed around bodies otherwise
        (BC's contract: AI/Preprocessors.py:1690 skips AvoidObstacles during
        the warp "because the in-system warp check already does that") --
        until it is `distance` from the target's surface, where the flight ends and
        `_warp_consumed` latches. Positions are compared through the frames
        (a target in another region of the system is reachable). While a transit is active this returns
        1 without re-engaging (SDK bWarping semantics — Intercept skips its
        normal speed control during the warp).

        Not facing yet → return 0 and do nothing: the SDK caller keeps
        turning the ship (TurnTowardLocation runs every Intercept update)
        and re-calls until we accept.

        ``_current_speed`` is left untouched throughout. Intercept.Update
        calls this every AI tick when ``fMaximumSpeed == 1e20``
        (BasicAttack's default), and once a ship is rotating it routinely
        drifts a few cm across the warp threshold from one tick to the
        next. Resetting speed on each crossing would clobber the
        integrator's acceleration ramp — the "ships barely move, no firing"
        symptom from Slice I.

        The `_warp_consumed` latch keeps the historical convergence
        contract: one warp per StopInSystemWarp cycle, so boundary drifts
        or target switches don't re-warp the ship (see
        tests/unit/test_in_system_warp_preserves_speed.py).
        """
        if target is None:
            return 0
        if self._insystem_warp_transit is not None:
            return 1
        if self.__dict__.get("_warp_consumed", False):
            # Already warped since the last StopInSystemWarp — the AI body
            # drives normal motion now.
            return 0
        from engine.appc import warp_flight
        target_loc = warp_flight.target_local(self, target)
        if target_loc is None:
            return 0                    # another frame: never interacts
        # BC measures the standoff from the target's SURFACE: it warps while
        # distance > target radius + standoff (RE ShipClass::InSystemWarp,
        # STBC-Reverse-Engineering-1 ship-navigation.md 5.1; the stbc-oracle
        # warp_* captures, asked 50 GU at a 4.37 GU Galaxy, drop out 52-54 GU
        # from its centre). From the centre, Intercept's 295 GU put the ship
        # deep inside our map-rescaled planets (E1M2's Haven: 90 GU in BC's
        # script, 1800 on the map).
        stop = float(distance) + max(0.0, float(target.GetRadius()))
        ship_loc = self.GetWorldLocation()
        diff = TGPoint3(
            target_loc[0] - ship_loc.x,
            target_loc[1] - ship_loc.y,
            target_loc[2] - ship_loc.z,
        )
        d = diff.Length()
        if d <= stop:
            # Already inside the threshold — record convergence so future
            # boundary drifts don't bounce the ship back to the surface.
            self._warp_consumed = True
            return 0
        # Facing gate: nose must be on the target before the jump.
        fwd = self.GetWorldRotation().GetCol(1)
        cos_face = (fwd.x * diff.x + fwd.y * diff.y + fwd.z * diff.z) / d
        if cos_face < self.IN_SYSTEM_WARP_FACING_COS:
            return 0
        flight = warp_flight.WarpFlight(
            target=target, speed_policy="ai", exit_policy="keep_pre_warp",
            drop_distance=stop)
        # Warp state first (WES_WARP_INITIATED + a parts hold for a rigged
        # ship, else WES_WARPING), then the ET_IN_SYSTEM_WARP announcement.
        warp_flight.begin_ai_warp(self, flight)
        self.begin_warp_flight(flight)
        return 1

    def begin_warp_flight(self, flight) -> None:
        """Engine-only: start ``flight`` (a warp_flight.WarpFlight) and
        announce it. ship_motion advances it every tick."""
        self._insystem_warp_transit = flight
        self._post_in_system_warp(True)

    def _post_in_system_warp(self, active: bool) -> None:
        """Announce an in-system-warp transition.

        Bridge/ScienceMenuHandlers.py:515 (InSystemWarp) reads GetBool() and
        disables/enables the Launch Probe button for the duration of the
        transit; it casts GetDestination() to ShipClass.
        See docs/reference/engine/event-emitter-gaps.md #11.
        """
        import App
        evt = App.TGBoolEvent_Create()
        evt.SetEventType(App.ET_IN_SYSTEM_WARP)
        evt.SetSource(self)
        evt.SetDestination(self)
        evt.SetBool(1 if active else 0)
        App.g_kEventManager.AddEvent(evt)

    def _end_in_system_warp(self, reason: str = "aborted") -> None:
        """Clear an in-flight transit and announce the stop — at most once.

        Guarded on a transit actually being active, because there are several
        ways in and an unguarded post would lie: AI LostFocus calls
        StopInSystemWarp unconditionally (usually cancelling nothing), and
        warp_flight.step has several exits. `reason` becomes the flight's
        `ended_reason` unless the flight already recorded one.

        Callers own `_warp_consumed`: StopInSystemWarp drops it so a fresh
        warp can fire, arrival sets it so boundary drift cannot re-warp.

        Zeroes `_velocity` for EVERY ending reason (abort, stop, arrival):
        warp_flight.step published the flight's cruise velocity
        (`_publish_velocity`, never the SDK's SetVelocity, which would
        re-seed the motion law) purely for telemetry (camera smear, speed
        readouts), and
        a setpoint-less ship (no AI) has nothing else to overwrite it next
        tick — kernel M's drift step would otherwise keep flying it at warp
        speed forever once the transit that was driving it stops. A caller
        that wants a specific exit speed (warp_flight._finish's exit_policy;
        dash.py's "body" drop-out keeping engaged impulse speed) re-seeds
        `_velocity` itself immediately AFTER calling this — never before.

        Also drops the motion law's velocity vector (`_motion_vel`, through
        its descriptor so kernel M's mirror drops it too): the flight owned
        the motion, so the vector still holds the PRE-warp course at an
        unchanged speed, and the re-seed contract
        (ship_motion.step_vector_velocity) would otherwise resume it while
        the nose points along the drop-out path. With it gone the law
        re-seeds along the nose.
        """
        flight = self._insystem_warp_transit
        if flight is None:
            return
        if getattr(flight, "ended_reason", "") is None:
            flight.ended_reason = reason
        self._insystem_warp_transit = None
        self._publish_velocity(TGPoint3(0.0, 0.0, 0.0))
        self._motion_vel = None
        from engine.appc import warp_flight
        warp_flight.end_ai_warp(self, flight)   # "ai" flights only
        self._post_in_system_warp(False)

    # IsDoingInSystemWarp is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    def StopInSystemWarp(self) -> None:
        """Abort any active transit and clear the consumed-warp latch so a
        fresh warp can fire.

        SDK Intercept.LostFocus calls this; in stock Appc it cancels the
        multi-tick warp animation. Ours drops both the in-flight transit
        and the lock, letting the next InSystemWarp call retrigger.
        """
        self._end_in_system_warp()
        self.__dict__.pop("_warp_consumed", None)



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
        if script and self.__dict__.get("_articulation_leaf") is None:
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
