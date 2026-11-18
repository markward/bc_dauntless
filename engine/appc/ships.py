from engine.appc import c_getters as _c_getters
from engine.appc.objects import DamageableObject
from engine.appc.math import TGPoint3
from engine.appc.subsystems import PoweredSubsystem, impulse_output_fraction
from engine.appc import native_combat
import engine.dev_mode as dev_mode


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
        # (a FedOutpost ship) is hailable without any explicit call.
        self._hailable = True
        self._ai = None
        self._net_type: int = 0
        # Multiplayer player id (SDK Get/SetNetPlayerID). -1 = not networked;
        # MP menus assign it from pNetwork.GetLocalID(). Real int, not a truthy
        # _Stub (Mission3 compares it against hitter ids with IsSameTeam).
        self._net_player_id: int = -1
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
        # ObjectEmitter mount markers (shuttle bay, probe launcher, etc.) — not
        # subsystems: no condition, not targetable.  Populated by SetupProperties
        # Pass 6; starts empty.
        self._object_emitters = []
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
        # IsDocked drives cutscene + game-over branching in MissionLib and
        # per-mission scripts. Freshly-spawned ships are undocked. (_dying /
        # _dead are initialised by DamageableObject, which owns IsDying/IsDead.)
        self._docked = False
        # DestroyBrokenSystems: when a ship's hull dies, BC cascades and
        # zeroes every subsystem ("destroy broken systems"). Default ON — the
        # SDK only ever opts OUT (E3M2's derelict Warbird calls
        # SetDestroyBrokenSystems(0) so breaking it doesn't blow it up). Must
        # be a real bool, not left to the truthy _Stub fallback: subsystem_
        # cascade._destroy_broken_systems() gates on this, and a stubbed query
        # made every opt-out silently ignored.
        self._destroy_broken_systems = True
        # Immunity flags (SDK App.py:5482-5485). Invincible is a permanent
        # "never take damage" mark (E7M2 boss ships); Hurtable is the toggled
        # form (E3M1 flips it around scripted player-invulnerability windows).
        # A ship is immune to gameplay damage when invincible OR not hurtable.
        # Real bools, not the truthy _Stub — combat.apply_hit gates on them.
        self._invincible = False
        self._hurtable = True
        # Ship-level identity populated by SetupProperties from ShipProperty.
        self._genus: int = 0
        self._species: int = 0
        self._affiliation: int = 0
        self._ship_name: str = ""
        self._ai_string: str = ""
        self._damage_resolution: float = 0.0
        self._model_filename: str = ""
        self._stationary: int = 0
        self._death_explosion_sound: str = ""
        # Fresnel-rim intensity, from the hardpoint stats' optional
        # 'SpecularCoef' key (loadspacehelper calls SetSpecularKs when the
        # ship's GetShipStats() defines it). None = not authored; the
        # renderer-side default applies (see host_loop rim registration).
        self._specular_ks = None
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

    def SetAI(self, ai, *_extra) -> None:
        # SDK QuickBattle.StartSimulation2 calls SetAI(ai, 0, 0). BC's two
        # flags spare no old tree (decompile, unreviewed: the first only lets
        # it run until the new one is built, the second calls an empty
        # function), so ours are ignored and the old tree is deleted at once.
        # Except what the new tree reaches: a graft without ClearAI(0, old)
        # first (DauntlessWings.WrapTree(pShip, pShip.GetAI()), a mod's
        # AddAI of the installed tree) keeps that part whole and running,
        # and only the rest is released (ai_teardown.release_tree's
        # `spare`; our design). The SDK's own graft (HelmMenuHandlers
        # OverrideAIInternal) detaches with ClearAI(0) and never gets here.
        # A change of orders aborts any in-flight in-system warp — the transit
        # belongs to the AI that requested it (SDK Intercept owns the warp and
        # cancels via StopInSystemWarp on LostFocus) — and announces the old
        # tree's end via ET_AI_DONE (ConditionPlayerOrbitting's leave-orbit
        # trigger; HelmCharacterHandlers.AIDone).
        old = self._ai
        self._ai = ai
        # Through _end_in_system_warp, never a bare None: a player dash ended
        # here must still post ET_IN_SYSTEM_WARP False and record why, so
        # engine/appc/dash.py runs its drop-out (ruling R10).
        self._end_in_system_warp("aborted")
        if old is not None and old is not ai:
            self._retire_ai_tree(old, release=True, spare=ai)

    def ClearAI(self, *args) -> None:
        # ClearAI(bDelete=1, pAI=None). SDK callers: pPlayer.ClearAI()
        # (MissionLib.SetPlayerAI(ctrl, None)) and pShip.ClearAI(0, pOldAI)
        # (HelmMenuHandlers fleet override). bDelete=0 "tells the game not to
        # delete the old AI" (HelmMenuHandlers.py:2323-2325, SDK-forced): the
        # override grafts it into a new tree, so it is only detached. pAI is
        # ignored: the installed tree is the one cleared.
        # Must be overridden here: the ObjectClass.ClearAI stub is a no-op and
        # would leave the installed AI driving the ship forever. Announces the
        # ended tree via ET_AI_DONE, like SetAI above.
        old = self._ai
        self._ai = None
        self._end_in_system_warp("aborted")     # see SetAI
        if old is not None:
            self._retire_ai_tree(old, release=bool(args[0]) if args else True)

    def _retire_ai_tree(self, old, release: bool, spare=None) -> None:
        """`old` stopped being this ship's AI: deactivate it (its LostFocus
        scripts still attached), announce ET_AI_DONE, then, if `release`,
        delete it as BC does (ai_teardown.release_tree), so its SDK condition
        scripts' __del__ teardown runs now rather than at a cyclic-GC pass
        (or never, for ConditionIncomingTorps' module-global Internal).
        Whatever `spare` (the new tree) reaches is not released."""
        self._deactivate_ai_tree(old)
        from engine.appc.ai_driver import fire_ai_done
        fire_ai_done(self, old)
        if release:
            from engine.appc import ai_teardown
            ai_teardown.release_tree(old, spare=spare)

    @staticmethod
    def _deactivate_ai_tree(ai) -> None:
        """Clear tree-activation AND focus state across `ai`'s whole subtree.

        The native AI walk's active-node reconcile (aitree.cc) tracks the
        active-node set PER ROOT
        (``root_ai._active_nodes``), so a node's ``_is_active_in_tree`` flag
        can only be cleared by the same root that set it. That breaks the
        SDK's real re-parenting idiom (HelmMenuHandlers.OverrideAIInternal):
        ``pOverrideAI.AddAI(pOldAI, 2)`` grafts the SAME old AI object onto a
        new root at lower priority, THEN ``pShip.ClearAI(0, pOldAI)`` detaches
        it from the ship (bDelete=0 — reuse, not destroy), THEN
        ``pShip.SetAI(pOverrideAI)`` installs the new root. Without this,
        every node under the detached root stays latched
        ``_is_active_in_tree = True`` from when the OLD root was ticking it
        directly — so when the new root's dispatch reaches those same nodes
        again, ``SetActive()``'s edge guard swallows the transition
        entirely: a ``ConditionalAI`` never re-registers its condition list
        (a re-armed ``ConditionTimer`` never re-fires; a polling condition's
        ``Activate()``-started timer never restarts).

        The FOCUS lifecycle has exactly the same per-root latching design
        (``root_ai._focused_preprocessors``, ``node._has_focus``,
        ``node._got_focus_called`` — see the native walk's focus reconcile in
        aitree.cc) and so needs exactly the same teardown, for three reasons:

        * ``AI/PlainAI/Warp.LostFocus`` (:217) RE-ENABLES THE COLLISIONS IT
          DISABLED. Detach a warping ship's AI without dispatching it and the
          ship is permanently non-collidable.
        * In the fleet-override idiom above, ``SetActive()`` re-fires on the
          old subtree when the priority list falls back to it — but
          ``GotFocus()`` could not, because ``_got_focus_called`` was still
          latched from the old root. Re-activated but never re-focused is a
          self-contradictory state (``StarbaseAttack.GotFocus`` starts firing;
          it would never run again).
        * ``HasFocus()`` stayed 1 on detached nodes, so
          ``ArtificialIntelligence.GetFocusAIs()`` reported nodes that are on
          no focus path at all.

        Called from both detach points (``ClearAI`` and the old-AI branch of
        ``SetAI``) so a tree is always deactivated the moment it stops being
        *this* ship's installed AI, whether or not it goes on to live as a
        child of something else.
        """
        get_tree = getattr(ai, "GetAllAIsInTree", None)
        if not callable(get_tree):
            return
        # Local import: ai_driver imports engine.appc.ai, and ships is imported
        # from the driver's dispatch path — keep the module-level graph acyclic
        # (this file already uses local imports for fire_ai_done above).
        from engine.appc.ai_driver import _dispatch_lost_focus
        for node in get_tree():
            # Focus teardown first: the script's LostFocus() cleanup may want to
            # touch a node that is still nominally active (Warp's StopTowing).
            # _dispatch_lost_focus calls the script's LostFocus() and clears BOTH
            # _has_focus and the _got_focus_called latch.
            if node.HasFocus():
                _dispatch_lost_focus(node)
            set_inactive = getattr(node, "SetInactive", None)
            if callable(set_inactive):
                set_inactive()
        # The root's own bookkeeping lists: a detached root is not ticking, so
        # nothing would ever reconcile these again. Leaving them populated keeps
        # strong references to a torn-down tree and, if the root is re-installed
        # later, would make the next reconciliation diff against a stale snapshot.
        ai._focused_preprocessors = []
        ai._active_nodes = []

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

    def SetNetType(self, net_type: int) -> None:
        self._net_type = net_type

    def GetNetType(self) -> int:
        return self._net_type

    # Multiplayer player id (SDK App.py:5514-5515). Real int accessors.
    def GetNetPlayerID(self) -> int:
        return self._net_player_id

    def SetNetPlayerID(self, v) -> None:
        self._net_player_id = int(v)

    def IsPlayerShip(self) -> int:
        """1 iff this ship is the current game's player (SDK App.py). Was a
        truthy _Stub — so DockWithStarbase.py's `if pShip.IsPlayerShip()` read
        EVERY ship as the player. Resolves the player the same way combat.py
        does, defaulting to 0 when there is no current game / player."""
        import App
        try:
            game = (App.Game_GetCurrentGame()
                    if hasattr(App, "Game_GetCurrentGame") else None)
            player = (game.GetPlayer()
                      if game is not None and hasattr(game, "GetPlayer") else None)
        except Exception:
            player = None
        return 1 if player is self else 0

    # ── Ship-level identity ──────────────────────────────────────────────────
    def GetGenus(self) -> int:                          return self._genus
    def SetGenus(self, v) -> None:                      self._genus = int(v)
    def GetSpecies(self) -> int:                        return self._species
    def SetSpecies(self, v) -> None:                    self._species = int(v)
    def GetAffiliation(self) -> int:                    return self._affiliation
    def SetAffiliation(self, v) -> None:                self._affiliation = int(v)
    def GetShipName(self) -> str:                       return self._ship_name
    def SetShipName(self, v) -> None:                   self._ship_name = str(v)
    def GetAIString(self) -> str:                       return self._ai_string
    def SetAIString(self, v) -> None:                   self._ai_string = str(v)
    def GetDamageResolution(self) -> float:             return self._damage_resolution
    def SetDamageResolution(self, v) -> None:           self._damage_resolution = float(v)
    def GetModelFilename(self) -> str:                  return self._model_filename
    def SetModelFilename(self, v) -> None:              self._model_filename = str(v)
    def IsStationary(self) -> int:                      return self._stationary
    def SetStationary(self, v) -> None:                 self._stationary = int(v)

    def IsImmobile(self) -> bool:
        """True when this ship must be treated as a fixed anchor: either the
        mission flagged it per-instance (SetStatic) or the hardpoint flagged
        the class stationary (SetStationary). Honoured by the motion
        integrator, collision response, and collision avoidance so stations /
        drydocks neither drift nor rotate. Both backing flags are set in
        __init__, so these are safe direct calls (no _Stub hazard)."""
        return bool(self.IsStatic()) or bool(self.IsStationary())

    def GetDeathExplosionSound(self) -> str:            return self._death_explosion_sound
    def SetDeathExplosionSound(self, v) -> None:        self._death_explosion_sound = str(v)
    # SWIG surface: loadspacehelper.py:85 forwards the hardpoint stats'
    # optional 'SpecularCoef'. Was a silent _Stub no-op before this existed.
    def GetSpecularKs(self):                            return self._specular_ks
    def SetSpecularKs(self, v) -> None:                 self._specular_ks = float(v)

    def GetShipProperty(self):
        """Return this ship's ShipProperty from its property set, or None.

        SWIG surface App.py:5418. Absent here, ``GetShipProperty()`` fell
        through to the explicit BC stub (a truthy _Stub), so
        Effects.GetDeathExplosionSound() -> getattr(mod, _Stub) raised
        ``TypeError: attribute name must be string, not '_Stub'`` inside the
        AsteroidExploding death script (swallowed by RunDeathScript). Mirrors
        the ShipProperty selection in the SetupProperties copy loop below.
        """
        from engine.appc.properties import ShipProperty
        ps = self.GetPropertySet()
        if ps is None:
            return None
        for prop in ps.GetPropertyList():
            if isinstance(prop, ShipProperty):
                return prop
        return None

    # ── Alert level ──────────────────────────────────────────────────────────
    # SDK callers: MissionLib.py:605 (reset to GREEN at mission start),
    # BridgeHandlers.py:1442 (bridge crew behavior keys off this).
    def GetAlertLevel(self) -> int:                     return self._alert_level

    def ProcessEvent(self, event) -> None:
        """Script handlers first, then the ship's own ET_SET_ALERT_LEVEL step.

        In BC the ship's native handler applied ET_SET_ALERT_LEVEL, which the
        SDK posts here from the XO's alert buttons (Bridge/XOMenuHandlers),
        MissionLib.RedAlert, QuickBattle and missions. Without this step the
        event was dropped: the XO spoke her line and the alert never changed.

        The step runs as the OLDEST handler -- only when the instance chain
        passes, so a script handler that returns without CallNextHandler
        cancels it, like every BC default. The level is QUEUED, not applied
        here: our AddEvent dispatches synchronously, BC's queued
        (docs/gap_analysis.md OQ-4.2), and MissionLib.RedAlert posts the
        event and THEN reads pShields.IsOn() to pick the XO's line.
        apply_pending_alert_levels applies it on the next GameLoop tick. No
        sound here: the SDK scripts play the klaxon themselves.
        """
        import App
        if event.GetEventType() != App.ET_SET_ALERT_LEVEL:
            super().ProcessEvent(event)
            return
        event._chain_passed = True          # no handlers = passes
        super().ProcessEvent(event)
        if event._chain_passed is True:
            _pending_alert_levels.append((self, int(event.GetInt())))

    def SetAlertLevel(self, v) -> None:
        """Apply the alert-level → power policy for weapons and shields.

        Red alert powers phasers / torpedoes / pulse weapons on; any other
        level powers them off.  Tractor stays under manual control (mirrors
        BC: tractor is toggled by its own UI, not by alert).

        Shields raise at YELLOW or RED and drop at GREEN.  Neither
        transition touches the stored face charge: TurnOff preserves it (the
        percentage queries read 0 while off) and it keeps regenerating at
        green — stbc-oracle bible §5.3 S5 measured the same 9.2–9.5/s at
        red, yellow and green.

        The XO's buttons, MissionLib.RedAlert and QuickBattle do not call
        this: they post ET_SET_ALERT_LEVEL to the ship, which ProcessEvent
        (above) queues for this call on the next tick.
        """
        self._alert_level = int(v)
        weapons_on = (self._alert_level == ShipClass.RED_ALERT)
        for slot in (self._phaser_system, self._torpedo_system,
                     self._pulse_weapon_system):
            if slot is None:
                continue
            if weapons_on:
                slot.TurnOn()
                slot.SetPowerPercentageWanted(1.0)
            else:
                slot.TurnOff()
                slot.SetPowerPercentageWanted(0.0)

        shields = self._shield_subsystem
        if shields is not None:
            shields_on = (self._alert_level in
                          (ShipClass.YELLOW_ALERT, ShipClass.RED_ALERT))
            if shields_on:
                shields.TurnOn()          # charge as stored; regen refills it
                shields.SetPowerPercentageWanted(1.0)
            else:
                shields.TurnOff()         # charge preserved; queries read 0
                shields.SetPowerPercentageWanted(0.0)

    # ── Subsystem accessors ──────────────────────────────────────────────────
    # Mirror sdk/.../App.py:5394-5455.  Loaders that need to populate these
    # call the matching Set*Subsystem method (Phase 2 hardpoint integration).

    def _attach_subsystem(self, s):
        """Wire a freshly-attached subsystem back to this ship so emitters
        can climb the parent chain to reach the ShipClass at fire-time.

        Powered subsystems are also registered as power consumers in attach
        order (the draw priority after the sensor array, which the pump
        serves first) so PowerSubsystem's per-interval pump can walk them.  PowerSubsystem itself inherits ShipSubsystem (it generates
        power, not consumes it) so it is never registered here."""
        if s is not None and hasattr(s, "SetParentShip"):
            s.SetParentShip(self)
        if isinstance(s, PoweredSubsystem) and s not in self._powered_consumers:
            # Attach order = draw priority, except that the pump serves the
            # sensor array first (subsystem_step.cc power_flow).
            self._powered_consumers = list(self._powered_consumers) + [s]
        return s

    def AddPoweredConsumer(self, subsystem) -> None:
        """Register a PoweredSubsystem as a power consumer (public alias of the
        attach-order registration in _attach_subsystem).  Wires the parent ship
        back-ref too so a consumer added this way can climb to the ship.  Used
        by tests and any call site that attaches a consumer outside the typed
        Set*Subsystem slots."""
        self._attach_subsystem(subsystem)

    def GetSensorSubsystem(self):                 return self._sensor_subsystem
    def SetSensorSubsystem(self, s) -> None:      self._sensor_subsystem = self._attach_subsystem(s)
    def GetImpulseEngineSubsystem(self):          return self._impulse_engine_subsystem
    def SetImpulseEngineSubsystem(self, s) -> None: self._impulse_engine_subsystem = self._attach_subsystem(s)
    def GetWarpEngineSubsystem(self):             return self._warp_engine_subsystem
    def SetWarpEngineSubsystem(self, s) -> None:  self._warp_engine_subsystem = self._attach_subsystem(s)
    def GetTorpedoSystem(self):                   return self._torpedo_system
    def SetTorpedoSystem(self, s) -> None:        self._torpedo_system = self._attach_subsystem(s)
    def GetPhaserSystem(self):                    return self._phaser_system
    def SetPhaserSystem(self, s) -> None:         self._phaser_system = self._attach_subsystem(s)
    def GetPulseWeaponSystem(self):               return self._pulse_weapon_system
    def SetPulseWeaponSystem(self, s) -> None:    self._pulse_weapon_system = self._attach_subsystem(s)
    def GetTractorBeamSystem(self):               return self._tractor_beam_system
    def SetTractorBeamSystem(self, s) -> None:
        self._tractor_beam_system = self._attach_subsystem(s)
        # The tractor is a manual toggle available at ALL alert levels — unlike
        # the phaser/torpedo/pulse weapons, which SetAlertLevel powers on only at
        # red alert. Power it on when equipped so the player can engage it any
        # time; StartFiring/StopFiring is the actual on/off (a powered but
        # unfired tractor has no effect — advance_tractors only acts on firing
        # beams). A default-empty system with no emitters stays a harmless no-op.
        if self._tractor_beam_system is not None and hasattr(
                self._tractor_beam_system, "TurnOn"):
            self._tractor_beam_system.TurnOn()

    # ── Weapon-group lookup by WG_* enum ─────────────────────────────────────
    # Matches sdk/.../TacticalInterfaceHandlers.py:387-405 dispatch.  PR 2's
    # FireWeapons event handler calls this; included now so the surface is
    # ready when that wiring lands.
    def GetWeaponSystemGroup(self, eGroup: int):
        if eGroup == ShipClass.WG_PRIMARY:
            # Primary fire is phasers. When the ship has no phaser banks
            # (e.g. the Klingon Bird of Prey, whose main energy weapon is
            # its disruptors) fall back to the pulse-weapon system so
            # primary fire — left mouse / F — drives the disruptors. Every
            # ship is handed a default-empty PhaserSystem by the ships
            # factory, so the test is "no banks" (GetNumWeapons() == 0),
            # not "is None". Only callers are the SDK FireWeapons handlers,
            # so this affects firing only. A ship that has both (e.g.
            # vorcha: disruptor beams + cannons) keeps phasers on primary.
            phasers = self._phaser_system
            if phasers is None or phasers.GetNumWeapons() == 0:
                pulse = self._pulse_weapon_system
                if pulse is not None and pulse.GetNumWeapons() > 0:
                    return pulse
            return phasers
        if eGroup == ShipClass.WG_SECONDARY:
            return self._torpedo_system
        if eGroup == ShipClass.WG_TERTIARY:
            return self._pulse_weapon_system
        if eGroup == ShipClass.WG_TRACTOR:
            return self._tractor_beam_system
        return None

    def StopFiringWeapons(self) -> None:
        """Cease fire on every weapon system (SDK ShipClass.StopFiringWeapons —
        cutscene / death / disengage). Was a silent _Stub no-op, so a scripted
        cease-fire left weapons firing. Each system's StopFiring is a real
        method; raise-safe so one system can't abort the rest."""
        for sysm in (self._phaser_system, self._torpedo_system,
                     self._pulse_weapon_system, self._tractor_beam_system):
            if sysm is None:
                continue
            stop = getattr(sysm, "StopFiring", None)
            if callable(stop):
                try:
                    stop()
                except Exception as _e:
                    dev_mode.log_swallowed("StopFiringWeapons", _e)

    def GetShieldSubsystem(self):                 return self._shield_subsystem
    def SetShieldSubsystem(self, s) -> None:      self._shield_subsystem = self._attach_subsystem(s)
    # GetShields (the SDK-facing alias) is a C method descriptor:
    # engine/appc/c_getters.py.
    def GetPowerSubsystem(self):                  return self._power_subsystem
    def SetPowerSubsystem(self, s) -> None:       self._power_subsystem = self._attach_subsystem(s)
    def GetRepairSubsystem(self):                 return self._repair_subsystem
    def SetRepairSubsystem(self, s) -> None:      self._repair_subsystem = self._attach_subsystem(s)
    # GetCloakingSubsystem is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    # IsCloaked is a C method descriptor (its docstring is there):
    # engine/appc/c_getters.py.

    def IsTryingToCloak(self) -> int:
        """1 while the ship's cloak is mid-transition (cloaking), else 0.
        SDK ShipClass.IsTryingToCloak."""
        cloak = self._cloaking_subsystem
        return 1 if (cloak is not None and cloak.IsTryingToCloak()) else 0
    def SetCloakingSubsystem(self, s) -> None: self._cloaking_subsystem = self._attach_subsystem(s)
    # GetHull is a C method descriptor: engine/appc/c_getters.py.
    def SetHull(self, h) -> None:                 self._hull = self._attach_subsystem(h)

    def GetSubsystems(self) -> list:
        """Return every populated top-level subsystem on this ship.

        SDK Preprocessors.py:865 — `for pSubsystem in pShipTarget.GetSubsystems():`
        is how AI walks a ship's subsystems when rating which one to target.
        Order matches GetSubsystemByProperty's slot inventory; callers that
        rely on a specific traversal order pass through GetTargetableSubsystems
        anyway, which flattens out non-targetable shells into children."""
        return [s for s in (
            self._sensor_subsystem,
            self._impulse_engine_subsystem,
            self._warp_engine_subsystem,
            self._torpedo_system,
            self._phaser_system,
            self._pulse_weapon_system,
            self._tractor_beam_system,
            self._shield_subsystem,
            self._power_subsystem,
            self._repair_subsystem,
            self._cloaking_subsystem,
            self._hull,
        ) if s is not None]

    def GetObjectEmitters(self) -> list:
        """Return the ship's ObjectEmitter mount markers (shuttle/probe/decoy
        launch points). Not subsystems — viewer-only, never targetable."""
        return list(self._object_emitters)

    def GetSubsystemByProperty(self, prop):
        """Find the live subsystem whose source property is `prop`.

        Mirrors sdk/.../App.py:5438 — the SDK calls this from
        loadspacehelper.AdjustShipForDifficulty to map each
        SubsystemProperty in the ship's property set to its live
        subsystem instance.  Returns None if no slot matches.
        """
        for sub in (
            self._sensor_subsystem,
            self._impulse_engine_subsystem,
            self._warp_engine_subsystem,
            self._torpedo_system,
            self._phaser_system,
            self._pulse_weapon_system,
            self._tractor_beam_system,
            self._shield_subsystem,
            self._power_subsystem,
            self._repair_subsystem,
            self._cloaking_subsystem,
            self._hull,
        ):
            if sub is not None and sub.GetProperty() is prop:
                return sub
        return None

    # ── Property -> subsystem dispatch ───────────────────────────────────────
    # Walks self.GetPropertySet() and copies template values onto the live
    # ship + subsystems.  Mirrors SDK loadspacehelper.py:94 — called once,
    # right after the hardpoint module's LoadPropertySet() populates the set.
    #
    # Scope: Ship (mass, inertia), Impulse, Warp, Hull.  Other subsystems
    # (phasers, shields, sensors, torpedoes, repair, cloak, power) keep their
    # constructor defaults until a caller proves they need plumbing.

    def SetupProperties(self) -> None:
        from engine.appc.properties import (
            ShipProperty, ImpulseEngineProperty, WarpEngineProperty,
            HullProperty, SensorProperty, ShieldProperty,
            WeaponSystemProperty, TorpedoTubeProperty,
            PowerProperty, RepairSubsystemProperty,
            CloakingSubsystemProperty,
        )
        from engine.appc.subsystems import HullSubsystem, CloakingSubsystem
        from engine.appc.subsystems import CLOAK_TRANSITION_DURATION
        import App

        def _copy_name(prop, receiver):
            if receiver is None: return
            n = prop.GetName()
            if n: receiver.SetName(n)

        for prop in self.GetPropertySet().GetPropertyList():
            if isinstance(prop, ShipProperty):
                for src, setter in (
                    (prop.GetMass,                 self.SetMass),
                    (prop.GetRotationalInertia,    self.SetRotationalInertia),
                    (prop.GetGenus,                self.SetGenus),
                    (prop.GetSpecies,              self.SetSpecies),
                    (prop.GetAffiliation,          self.SetAffiliation),
                    (prop.GetShipName,             self.SetShipName),
                    (prop.GetAIString,             self.SetAIString),
                    (prop.GetDamageResolution,     self.SetDamageResolution),
                    (prop.GetModelFilename,        self.SetModelFilename),
                    (prop.GetStationary,           self.SetStationary),
                    (prop.GetDeathExplosionSound,  self.SetDeathExplosionSound),
                ):
                    v = src()
                    if v is not None: setter(v)
            elif isinstance(prop, ImpulseEngineProperty):
                self._copy_powered_subsystem_fields(prop, self._impulse_engine_subsystem)
                ies = self._impulse_engine_subsystem
                if ies is not None:
                    _copy_name(prop, ies)
                    ies.SetProperty(prop)
                    for src, setter in (
                        (prop.GetMaxSpeed,           ies.SetMaxSpeed),
                        (prop.GetMaxAccel,           ies.SetMaxAccel),
                        (prop.GetMaxAngularVelocity, ies.SetMaxAngularVelocity),
                        (prop.GetMaxAngularAccel,    ies.SetMaxAngularAccel),
                    ):
                        v = src()
                        if v is not None: setter(v)
            elif isinstance(prop, WarpEngineProperty):
                self._copy_powered_subsystem_fields(prop, self._warp_engine_subsystem)
                if self._warp_engine_subsystem is not None:
                    _copy_name(prop, self._warp_engine_subsystem)
                    self._warp_engine_subsystem.SetProperty(prop)
            elif isinstance(prop, HullProperty):
                # The FIRST HullProperty is the primary hull; GetHull() must
                # return it (SDK App.py:5382). Additional HullProperties (e.g.
                # galaxy.py's non-primary "Bridge") attach as children of the
                # primary hull so they are damageable + viewer-visible. Plain
                # children of a targetable parent stay out of the AI loop.
                if self._hull is not None and self._hull.GetProperty() is prop:
                    pass  # re-run: primary already bound to this property
                else:
                    receiver = None
                    if self._hull is None:
                        # Attached, so its damage finds the ship's repair
                        # queue; children reach the ship through it.
                        self.SetHull(HullSubsystem(prop.GetName() or "Hull"))
                        self._hull.SetProperty(prop)
                        receiver = self._hull
                    elif self._hull.GetChildSubsystem(prop.GetName()) is None:
                        receiver = HullSubsystem(prop.GetName() or "Bridge")
                        receiver.SetProperty(prop)
                        self._hull.AddChildSubsystem(receiver)
                    if receiver is not None:
                        for src, setter in (
                            (prop.GetMaxCondition,        receiver.SetMaxCondition),
                            (prop.GetCritical,            receiver.SetCritical),
                            (prop.GetTargetable,          receiver.SetTargetable),
                            (prop.GetPrimary,             receiver.SetPrimary),
                            (prop.GetRadius,              receiver.SetRadius),
                            (prop.GetDisabledPercentage,  receiver.SetDisabledPercentage),
                            (prop.GetRepairComplexity,    receiver.SetRepairComplexity),
                        ):
                            v = src()
                            if v is not None: setter(v)
            elif isinstance(prop, SensorProperty):
                self._copy_powered_subsystem_fields(prop, self._sensor_subsystem)
                sens = self._sensor_subsystem
                if sens is not None:
                    _copy_name(prop, sens)
                    sens.SetProperty(prop)
                    for src, setter in (
                        (prop.GetBaseSensorRange, sens.SetBaseSensorRange),
                        (prop.GetMaxProbes,       sens.SetMaxProbes),
                    ):
                        v = src()
                        if v is not None: setter(v)
                    # BC SetProperty seeds NumProbes from MaxProbes.
                    sens.SetNumProbes(sens.GetMaxProbes())
            elif isinstance(prop, ShieldProperty):
                self._copy_powered_subsystem_fields(prop, self._shield_subsystem)
                ss = self._shield_subsystem
                if ss is not None:
                    _copy_name(prop, ss)
                    ss.SetProperty(prop)
                    for face in range(ShieldProperty.NUM_SHIELDS):
                        mx = prop.GetMaxShields(face)
                        if mx is not None: ss.SetMaxShields(face, mx)
                        cr = prop.GetShieldChargePerSecond(face)
                        if cr is not None: ss.SetShieldChargePerSecond(face, cr)
            elif isinstance(prop, WeaponSystemProperty):
                wst = prop.GetWeaponSystemType()
                receiver = {
                    WeaponSystemProperty.WST_PHASER:  self._phaser_system,
                    WeaponSystemProperty.WST_TORPEDO: self._torpedo_system,
                    WeaponSystemProperty.WST_PULSE:   self._pulse_weapon_system,
                    WeaponSystemProperty.WST_TRACTOR: self._tractor_beam_system,
                }.get(wst)
                if receiver is not None:
                    _copy_name(prop, receiver)
                    self._copy_powered_subsystem_fields(prop, receiver)
                    receiver.SetProperty(prop)
                    if wst is not None: receiver.SetWeaponSystemType(wst)
                    # SingleFire flows to any system that models it. Phasers
                    # and pulse cannons both honour SetSingleFire (phasers
                    # round-robin one bank, pulse cannons one cannon when set;
                    # both fire all eligible when clear). Hardpoints call
                    # SetSingleFire on the WeaponSystemProperty (e.g.
                    # birdofprey.py DisruptorCannons.SetSingleFire(0),
                    # warbird.py DisruptorCannons.SetSingleFire(1)).
                    if hasattr(receiver, "SetSingleFire"):
                        sf = prop.GetSingleFire()
                        if sf is not None: receiver.SetSingleFire(sf)
                    # AimedWeapon is phaser-only.
                    if wst == WeaponSystemProperty.WST_PHASER:
                        aw = prop.GetAimedWeapon()
                        if aw is not None: receiver.SetAimedWeapon(aw)
            elif isinstance(prop, PowerProperty):
                ps = self._power_subsystem
                if ps is not None:
                    _copy_name(prop, ps)
                    ps.SetProperty(prop)
                    mc = prop.GetMaxCondition()
                    if mc is not None: ps.SetMaxCondition(mc)
                    tg = prop.GetTargetable()
                    if tg is not None: ps.SetTargetable(tg)
                    # Seed battery pools to full so a fresh ship can fire
                    # before the first per-tick refill (matches the SDK
                    # WarpCore which the C++ side initialises at full
                    # charge during ship construction).
                    mbl = prop.GetMainBatteryLimit()
                    if mbl is not None: ps.SetMainBatteryPower(float(mbl))
                    bbl = prop.GetBackupBatteryLimit()
                    if bbl is not None: ps.SetBackupBatteryPower(float(bbl))
            elif isinstance(prop, RepairSubsystemProperty):
                rs = self._repair_subsystem
                if rs is not None:
                    _copy_name(prop, rs)
                    self._copy_powered_subsystem_fields(prop, rs)
                    rs.SetProperty(prop)
            elif isinstance(prop, CloakingSubsystemProperty):
                # Cloak is create-on-demand: most ships have no cloak so the
                # factory does NOT pre-allocate one (unlike shields/power/etc.).
                # A CloakingSubsystemProperty in the set means this hull is
                # cloak-capable — build the subsystem and attach it. Idempotent
                # on re-run: reuse the existing instance bound to this property.
                cl = self._cloaking_subsystem
                if cl is None or cl.GetProperty() is not prop:
                    cl = CloakingSubsystem(prop.GetName() or "Cloaking Device")
                    self.SetCloakingSubsystem(cl)
                _copy_name(prop, cl)
                self._copy_powered_subsystem_fields(prop, cl)
                cl.SetProperty(prop)
                # CloakStrength -> transition duration: strength 100 = canonical
                # CLOAK_TRANSITION_DURATION; duration scales inversely with
                # strength (a weaker device cloaks proportionally slower).
                strength = prop.GetCloakStrength()
                if strength is not None and float(strength) > 0.0:
                    cl._transition_duration = (
                        CLOAK_TRANSITION_DURATION * 100.0 / float(strength)
                    )

        # Pass 2 — seed one torpedo ammo type per DECLARED ammo slot (idempotent).
        ts = self._torpedo_system
        if ts is not None and ts.GetNumAmmoTypes() == 0:
            tube_count = sum(
                1
                for prop in self.GetPropertySet().GetPropertyList()
                if isinstance(prop, TorpedoTubeProperty)
            )
            # BC declares a ship's selectable ammo as SLOTS on the
            # TorpedoSystemProperty (sovereign.py:609+ — per slot SetTorpedoScript
            # + SetMaxTorpedoes, then SetNumAmmoTypes(N)), NOT one type per tube.
            # Seed range(N), naming each by the projectile module's GetName()
            # (Photon/Quantum/Phased) and carrying its declared max as the reserve.
            # The SDK then curates this list at runtime with ZERO UI-side
            # filtering: QuickBattle.RemoveAmmoType prunes PhasedPlasma; missions
            # LoadAmmoType top up. Tubes are launchers, gating the authored
            # FiringChainString's chain selection — ammo TYPES are an
            # independent declaration.
            #
            # Legacy/undeclared hulls (no SetNumAmmoTypes, or a plain
            # WeaponSystemProperty) fall back to a single unlimited Photon type
            # when they have tubes — preserving the non-zero launch speed the
            # ZeroDivisionError guard in FireScript.PredictTargetLocation needs.
            ts_prop = ts.GetProperty()
            declared = ts_prop.GetNumAmmoTypes() if ts_prop is not None else None
            if not declared or declared <= 0:
                declared = 1 if tube_count > 0 else 0
            for slot in range(declared):
                ts.AddAmmoType(_resolve_torpedo_ammo(ts_prop, slot))

        # Pass 3 — drop slots the hardpoint never claimed.  ShipClass_Create
        # pre-allocates every subsystem so SDK callers can chain
        # `pShip.GetTorpedoSystem().SetAmmoType(...)` without null-guarding;
        # SetProperty above wired up the slots whose template was actually in
        # the property set.  A None back-reference here means the hardpoint
        # never registered the matching SubsystemProperty — that slot is a
        # default-construction leak and should not appear in target panels,
        # difficulty scaling, or any "what does this ship have" query.
        for attr in (
            "_sensor_subsystem", "_impulse_engine_subsystem",
            "_warp_engine_subsystem", "_torpedo_system",
            "_phaser_system", "_pulse_weapon_system",
            "_tractor_beam_system", "_shield_subsystem",
            "_power_subsystem", "_repair_subsystem",
        ):
            sub = getattr(self, attr)
            if sub is not None and sub.GetProperty() is None:
                setattr(self, attr, None)

        # Pass 4 — child weapons.  For each child WeaponProperty in the set,
        # instantiate the matching live subsystem and attach it under the
        # parent WeaponSystem slot via AddChildSubsystem.  Skip when the
        # parent slot was scrubbed in Pass 3 (orphan hardpoint).
        #
        # Idempotent — if the parent already has children, this pass is a
        # no-op for the corresponding property type.
        from engine.appc.properties import (
            PhaserProperty, PulseWeaponProperty,
            TractorBeamProperty as _TBP, TorpedoTubeProperty as _TTP,
        )
        from engine.appc.subsystems import (
            PhaserBank, PulseWeapon, TractorBeam, TorpedoTube,
        )

        def _copy_energy_weapon_fields(child, prop):
            """Copy MaxCharge/MinFiringCharge/Normal-Discharge/Recharge from
            property to runtime emitter.  Seeds charge to full on init."""
            v = prop.GetMaxCharge()
            if v is not None: child._max_charge = float(v)
            v = prop.GetMinFiringCharge()
            if v is not None: child._min_firing_charge = float(v)
            v = prop.GetNormalDischargeRate()
            if v is not None: child._normal_discharge_rate = float(v)
            v = prop.GetRechargeRate()
            if v is not None: child._recharge_rate = float(v)
            # Fresh ships spawn with phasers/pulse/tractors fully charged.
            child._charge_level = child._max_charge

        def _copy_pulse_weapon_fields(child, prop):
            v = prop.GetCooldownTime()
            if v is not None: child._cooldown_time = float(v)

        def _copy_torpedo_tube_fields(tube, prop):
            """Copy reload constants, then preload tubes to MaxReady."""
            v = prop.GetImmediateDelay()
            if v is not None: tube._immediate_delay = float(v)
            v = prop.GetReloadDelay()
            if v is not None: tube._reload_delay = float(v)
            v = prop.GetMaxReady()
            if v is not None: tube._max_ready = int(v)
            tube._num_ready = tube._max_ready
            tube._resize_slots()     # one reload slot per MaxReady, all loaded

        _CHILD_DISPATCH = (
            (PhaserProperty,      "_phaser_system",        PhaserBank),
            (PulseWeaponProperty, "_pulse_weapon_system",  PulseWeapon),
            (_TBP,                "_tractor_beam_system",  TractorBeam),
            (_TTP,                "_torpedo_system",       TorpedoTube),
        )
        # Build a "parent already populated" guard so re-runs are no-ops.
        _parents_with_children = set()
        for _, attr, _ in _CHILD_DISPATCH:
            p = getattr(self, attr)
            if p is not None and p.GetNumChildSubsystems() > 0:
                _parents_with_children.add(attr)

        for prop in self.GetPropertySet().GetPropertyList():
            # Use type(prop) not isinstance — we want the leaf classes only.
            for prop_cls, parent_attr, child_cls in _CHILD_DISPATCH:
                if type(prop) is not prop_cls:
                    continue
                if parent_attr in _parents_with_children:
                    break
                parent = getattr(self, parent_attr)
                if parent is None:
                    break  # parent scrubbed; orphan property
                child = child_cls(prop.GetName() or "")
                child.SetProperty(prop)
                mc = prop.GetMaxCondition()
                if mc is not None: child.SetMaxCondition(mc)
                tg = prop.GetTargetable()
                if tg is not None: child.SetTargetable(tg)

                if isinstance(child, PhaserBank):
                    _copy_energy_weapon_fields(child, prop)
                elif isinstance(child, PulseWeapon):
                    _copy_energy_weapon_fields(child, prop)
                    _copy_pulse_weapon_fields(child, prop)
                elif isinstance(child, TractorBeam):
                    _copy_energy_weapon_fields(child, prop)
                elif isinstance(child, TorpedoTube):
                    _copy_torpedo_tube_fields(child, prop)

                parent.AddChildSubsystem(child)
                break

        # Pass 5 — engine pods.  EngineProperty leaves attach to the matching
        # powered aggregator by EngineType (EP_IMPULSE -> impulse, EP_WARP ->
        # warp).  BC uses no dedicated engine-leaf class — pods are plain
        # ShipSubsystems (sdk/.../App.py declares EngineProperty but no
        # EngineSubsystem).  Idempotent: skip a parent already seeded with
        # children on a prior run.  A scrubbed (None) aggregator means the
        # hardpoint registered no powered aggregator property; pods are then
        # dropped rather than fabricating a zero-speed engine.
        from engine.appc.properties import EngineProperty
        from engine.appc.subsystems import ShipSubsystem as _ShipSubsystem
        _engine_parent_for = {
            EngineProperty.EP_IMPULSE: self._impulse_engine_subsystem,
            EngineProperty.EP_WARP:    self._warp_engine_subsystem,
        }
        _engine_parents_seeded = {
            id(p) for p in _engine_parent_for.values()
            if p is not None and p.GetNumChildSubsystems() > 0
        }
        for prop in self.GetPropertySet().GetPropertyList():
            if type(prop) is not EngineProperty:
                continue
            parent = _engine_parent_for.get(prop.GetEngineType())
            if parent is None or id(parent) in _engine_parents_seeded:
                continue
            pod = _ShipSubsystem(prop.GetName() or "")
            pod.SetProperty(prop)
            for src, setter in (
                (prop.GetMaxCondition,       pod.SetMaxCondition),
                (prop.GetCritical,           pod.SetCritical),
                (prop.GetTargetable,         pod.SetTargetable),
                (prop.GetPrimary,            pod.SetPrimary),
                (prop.GetRadius,             pod.SetRadius),
                (prop.GetDisabledPercentage, pod.SetDisabledPercentage),
                (prop.GetRepairComplexity,   pod.SetRepairComplexity),
            ):
                v = src()
                if v is not None:
                    setter(v)
            parent.AddChildSubsystem(pod)

        # Pass 6 — object emitters.  ObjectEmitterProperty templates become
        # ObjectEmitter mount markers (shuttle bay, probe launcher). Not
        # subsystems: no condition, not targetable. Idempotent by name.
        from engine.appc.properties import ObjectEmitterProperty
        from engine.appc.object_emitter import ObjectEmitter
        _existing_emitters = {e.GetName() for e in self._object_emitters}
        for prop in self.GetPropertySet().GetPropertyList():
            if not isinstance(prop, ObjectEmitterProperty):
                continue
            if (prop.GetName() or "") in _existing_emitters:
                continue
            emitter = ObjectEmitter(prop)
            emitter.SetParentShip(self)
            self._object_emitters.append(emitter)
            _existing_emitters.add(prop.GetName() or "")

        # The alert level a ship spawns with (RED unless a script changed it
        # before setup) must reach the subsystems that now exist: weapons
        # powered, shields raised — the state every non-player object shows
        # at t = 0 in the mission-scene captures (bible §13 N2).
        self.SetAlertLevel(self._alert_level)

        # Genus GENUS_ASTEROID -> RockClass: a lean body, not a full ship.
        # ShipClass_Create only ever sees a name, so this is where a rock's
        # genus becomes knowable. See docs/superpowers/specs/
        # 2026-09-30-rock-class-design.md.
        from engine.rocks.rock import maybe_become_rock
        maybe_become_rock(self)
        # The script is set by now: tell the native mirror whether this hull
        # has posed parts (native_combat.push_posed_parts; no-op when off).
        native_combat.push_posed_parts(self)

    @staticmethod
    def _copy_powered_subsystem_fields(prop, subsystem) -> None:
        if subsystem is None:
            return
        mc = prop.GetMaxCondition()
        if mc is not None: subsystem.SetMaxCondition(mc)
        # Targetable drives target-menu visibility (RebuildShipMenu) + AI
        # subsystem rating; must come from the hardpoint (e.g. an asteroid's
        # Shield Generator sets SetTargetable(0)), not the engine default.
        tg = prop.GetTargetable()
        if tg is not None: subsystem.SetTargetable(tg)
        np = prop.GetNormalPowerPerSecond()
        if np is not None: subsystem.SetNormalPowerPerSecond(np)
        # DisabledPercentage drives IsDisabled() — must come from the hardpoint
        # (e.g. Galaxy sensor 0.50), not the engine default 0.25, so every
        # powered subsystem's "disabled" gate matches the game and the UI.
        dp = prop.GetDisabledPercentage()
        if dp is not None: subsystem.SetDisabledPercentage(dp)
        rc = prop.GetRepairComplexity()
        if rc is not None: subsystem.SetRepairComplexity(rc)
        # Radius (the subsystem's damage sphere) is set on the hardpoint for
        # sensors/shields/etc. too, not just impulse pods — copy it so
        # GetRadius() isn't left at the 0.0 default (the SPV volume sphere and
        # any radius-based logic need the real value). 0.0 = "not set": don't
        # clobber a subsystem that has no authored radius.
        rad = prop.GetRadius()
        if rad:
            subsystem.SetRadius(rad)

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
    def SetTarget(self, target) -> None:
        """Accepts a string name OR an object reference.

        SDK pattern (AI/Preprocessors.py:1260 — SelectTarget.Update):
        ``pOurShip.SetTarget(self.sCurrentTarget)`` where sCurrentTarget is
        always a string. The Appc C++ side resolves the name to the
        matching object within the ship's containing set; Python callers
        that already have an object reference pass it directly.

        String inputs resolve via the containing set's name table; None or
        unresolvable strings null the target out.

        Fallback: when no containing set is available (common in headless
        tests and headless Phase-1 missions that build ships outside a
        SetClass), resolve against the active STTargetMenu's ship entries.
        This mirrors CycleTarget's SetTarget(name) usage in
        sdk/.../TacticalInterfaceHandlers.py:709,733 which resolves against
        whatever object pool the target-menu rows were built from.
        """
        old_target = self._target
        if isinstance(target, str):
            pSet = self.GetContainingSet()
            if pSet is not None:
                resolved = pSet.GetObject(target)
            else:
                # No containing set — fall back to the target menu's ship rows.
                resolved = None
                try:
                    from engine.appc.target_menu import STTargetMenu_GetTargetMenu
                    menu = STTargetMenu_GetTargetMenu()
                    if menu is not None:
                        child = menu.GetFirstChild()
                        while child is not None:
                            if hasattr(child, "GetShip"):
                                candidate = child.GetShip()
                                if candidate is not None and candidate.GetName() == target:
                                    resolved = candidate
                                    break
                            child = menu.GetNextChild(child)
                except Exception as _e:
                    dev_mode.log_swallowed("resolve target via target menu", _e)
        else:
            resolved = target
        # ONE write (Stage 7c Task 2): the row's ship_target and has_target
        # (native_combat.OwnedTargetRef).
        self._target = resolved
        # Fire ET_TARGET_WAS_CHANGED only on an actual change of the
        # RESOLVED object (not the raw name/object passed in — SelectTarget
        # calls this every tick with a string, and re-resolving the same
        # name must not spam the event). Set the new target BEFORE firing
        # (above) so a re-entrant handler that calls SetTarget again sees
        # the new state, per AddEvent's synchronous dispatch.
        #
        # Deliberately UNguarded (no try/except around AddEvent), matching
        # sets.py's ET_ENTERED_SET/ET_EXITED_SET — the closest analog (a
        # real gameplay event with the ship as destination, consumed by the
        # same bridge modules). events.py:AddEvent documents destination
        # dispatch as intentionally unguarded so a crashing handler surfaces
        # rather than vanishing; several of this event's consumers
        # (Camera, HelmMenuHandlers, ScienceMenuHandlers) have never once
        # run in this engine, so swallowing here would hide the first real
        # signal of a bug in code that has never executed.
        if self._target is not old_target:
            # The set index counts targeters per set; tell it BEFORE the event
            # so a handler sees the new count.
            from engine.appc import set_index
            set_index.on_target_changed(self)
            # The manual aim offset is expressed in the OLD target's frame.
            self._manual_target_offset = None
            self._use_target_offset = False
            import App
            evt = App.TGEvent_Create()
            evt.SetEventType(App.ET_TARGET_WAS_CHANGED)
            evt.SetSource(self)
            evt.SetDestination(self)
            App.g_kEventManager.AddEvent(evt)
    def GetTargetSubsystem(self):                 return self._target_subsystem
    def SetTargetSubsystem(self, s) -> None:      self._target_subsystem = s

    def GetTargetOffsetTG(self) -> TGPoint3:
        """Target-local aim offset the player's fire path hands to
        StartFiring (TacticalInterfaceHandlers.py:362, alongside GetTarget()).
        SDK-inferred semantics: the locked subsystem's local position, zero
        without a lock -- the same offset the AI builds from
        pSubsystem.GetPositionTG() (AI/Preprocessors.py:462) and MissionLib
        stamps via Torpedo.SetTargetOffset(pSubsystem.GetPosition()).  Was a
        silent _Stub (heatmap rank 21), so every player shot aimed at the
        hull centre regardless of the lock.

        While Manual Aim has a hull pick live (is_using_target_offset()),
        the cursor-picked target-local point wins over the subsystem lock."""
        if self._use_target_offset:
            # Read once (Stage 7c: an owned offset reads a fresh point; a
            # row-less ship's is its stored one, so copied all the same).
            m = self._manual_target_offset
            if m is not None:
                return TGPoint3(m.x, m.y, m.z)
        sub = self._target_subsystem
        pos = sub.GetPositionTG() if (sub is not None and hasattr(sub, "GetPositionTG")) else None
        if isinstance(pos, TGPoint3):
            return TGPoint3(pos.x, pos.y, pos.z)
        return TGPoint3(0.0, 0.0, 0.0)

    # ── Manual Aim (mouse pick fire) ─────────────────────────────────────
    def UseTargetOffsetTG(self, v) -> None:
        """SWIG ShipClass.UseTargetOffsetTG (App.py:5519). Only SDK caller is
        E3M1.FixTargeting(…, 0). 0 drops the manual offset so the next
        GetTargetOffsetTG reads the subsystem lock again; 1 merely re-arms
        an offset that is already stored (no offset => nothing in use)."""
        self._use_target_offset = bool(int(v))
        if not self._use_target_offset:
            self._manual_target_offset = None

    def set_manual_target_offset(self, offset: TGPoint3) -> None:
        """Engine-internal (not Appc surface): store the cursor pick as a
        target-local, unscaled point and put it in use."""
        self._manual_target_offset = TGPoint3(offset.x, offset.y, offset.z)
        self._use_target_offset = True

    def is_using_target_offset(self) -> bool:
        return bool(self._use_target_offset and self._manual_target_offset is not None)

    # ── Lifecycle state ──────────────────────────────────────────────────────
    def IsDocked(self) -> int:    return 1 if self._docked else 0
    def SetDocked(self, v) -> None:
        self._docked = bool(v)

    # DestroyBrokenSystems (SDK App.py:5486-5487). Real int getter so
    # subsystem_cascade's gate reads a genuine 0/1 instead of a truthy _Stub.
    def IsDestroyBrokenSystems(self) -> int:
        return 1 if self._destroy_broken_systems else 0

    def SetDestroyBrokenSystems(self, v) -> None:
        self._destroy_broken_systems = bool(v)

    # Immunity (SDK App.py:5482-5485). Real 0/1 getters so combat.apply_hit
    # reads a genuine flag, never a truthy _Stub. The two flags mean
    # different things (spec 2026-11-02-native-damage-design.md, ruling M1 --
    # the scripts' reading: E3M5 "Set ship invincible so it won't actually
    # blow up", E3M1's drill, E8M2's Matan disable):
    #   SetHurtable(0)   -> the ship takes no damage (IsImmuneToDamage);
    #   SetInvincible(1) -> damage lands, the ship never begins dying
    #                       (engine/appc/death_check.py).
    def IsInvincible(self) -> int:
        return 1 if self._invincible else 0

    def SetInvincible(self, v) -> None:
        self._invincible = bool(v)

    def IsHurtable(self) -> int:
        return 1 if self._hurtable else 0

    def SetHurtable(self, v) -> None:
        self._hurtable = bool(v)

    def IsImmuneToDamage(self) -> bool:
        """True when this ship must take no gameplay damage: SetHurtable(0).
        Invincibility does NOT make a ship immune -- it only stops its death
        (ruling M1). Not an SDK method; combat.apply_hit's and radiation's
        gate."""
        return not self._hurtable
    # IsDying / SetDying / IsDead / SetDead live on DamageableObject, where BC
    # declares them (App.py:5363-5365).

    # ── Subsystem iteration ───────────────────────────────────────────────────
    # Phase 1 ships have no subsystems registered for matching; these stubs
    # terminate while-loops that follow the SDK pattern:
    #   kIter = pShip.StartGetSubsystemMatch(type)
    #   pSub  = pShip.GetNextSubsystemMatch(kIter)
    #   while (pSub != None): ...

    def StartGetSubsystemMatch(self, match_type=None):
        """Return an iterator over subsystems matching `match_type`.

        `match_type` is one of BC's CT_* int type tags from App.py
        (`CT_WEAPON_SYSTEM == 32797`; the class it is registered against in
        engine.appc.object_types is `WeaponSystemProperty`, a design-time
        template, NOT a subsystem class). Match is by isinstance check
        against the subsystem's class hierarchy — WeaponSystem and its
        subclasses (PhaserSystem, TorpedoSystem, PulseWeaponSystem,
        TractorBeamSystem) match CT_WEAPON_SYSTEM.

        The CT_* tag -> subsystem-class table lives in
        engine.appc.subsystem_types (shared with GetObjType/IsTypeOf — see
        that module for why a shared table exists at all). A Property class
        passed directly in the tag slot is still accepted; see
        object_types.resolve_class for why that path cannot be deleted.

        Returns an opaque iterator handle. `None` filter terminates
        immediately (SDK pattern: callers expect either matches or a
        clean exit; mid-walk None is undefined)."""
        # Function-local import — App imports ships at module level, so a
        # top-level import here would loop.
        from engine.appc.subsystem_types import subsystem_class_for_ct
        if match_type is None:
            return iter(())
        candidates = [
            self._sensor_subsystem, self._impulse_engine_subsystem,
            self._warp_engine_subsystem, self._torpedo_system,
            self._phaser_system, self._pulse_weapon_system,
            self._tractor_beam_system, self._shield_subsystem,
            self._power_subsystem, self._repair_subsystem,
            self._cloaking_subsystem, self._hull,
        ]
        # SDK CT_* int type tag → subsystem class. SDK callers commonly pass
        # one of CT_WEAPON_SYSTEM (FireScript), CT_SENSOR_SUBSYSTEM
        # (NoSensorsEvasive's ConditionSystemDisabled),
        # CT_WARP_ENGINE_SUBSYSTEM (WarpBeforeDeath), CT_HULL_SUBSYSTEM /
        # CT_SHIELD_SUBSYSTEM / CT_IMPULSE_ENGINE_SUBSYSTEM
        # (SelectTarget.RateSubsystemForTargeting), CT_PHASER_SYSTEM /
        # CT_TORPEDO_SYSTEM / etc. (Conditions/ConditionCriticalSystemBelow
        # via pSubsystem.GetObjType()). CT_SHIP_SUBSYSTEM is the base class —
        # every subsystem matches. Unknown/stub match_type -> subsystem_class_
        # for_ct returns None -> empty iter, so SDK while-loops terminate
        # cleanly.
        target_class = subsystem_class_for_ct(match_type)
        if target_class is None:
            return iter(())
        return iter([s for s in candidates if s is not None and isinstance(s, target_class)])

    def GetNextSubsystemMatch(self, iterator=None):
        """Pull the next subsystem from an iterator returned by
        StartGetSubsystemMatch. Returns None when exhausted (SDK
        while-loop termination contract)."""
        if iterator is None:
            return None
        try:
            return next(iterator)
        except StopIteration:
            return None

    def EndGetSubsystemMatch(self, iterator=None):
        """No-op cleanup hook. Python iterators are GC'd; SDK callers
        invoke this for symmetry with the native Appc iterator API."""
        pass

    # --- Death script (SDK App.py:5476-5478) --------------------------------
    # Missions attach a per-object death callback:
    #   pObject.SetDeathScript(__name__ + ".AsteroidExploding")
    # BC's engine runs it (single arg = the dying object) when the object
    # begins dying — our ship_death.begin() calls RunDeathScript there.
    def SetDeathScript(self, qualified_name) -> None:
        """Store a "module.func" death callback, invoked once when the ship
        begins its death throes."""
        self._death_script = qualified_name

    def GetDeathScript(self):
        """Return the stored death-script name, or None if none set. Read via
        __dict__ so a never-set name is None, not an attribute error
        (the shim idiom; TGObject has no catch-all since Stage 4d)."""
        return self.__dict__.get("_death_script")

    def RunDeathScript(self) -> None:
        """Resolve and call the stored death script with this ship as the sole
        argument (SDK signature: def Func(TGObject)). Raise-safe: a stubbed VFX
        helper inside the script must never abort the death sequence."""
        name = self.__dict__.get("_death_script")
        if not name or not isinstance(name, str):
            return
        from engine.appc.events import _resolve_handler
        fn = _resolve_handler(name)
        if fn is None:
            return
        try:
            fn(self)
        except Exception as _e:
            dev_mode.log_swallowed("run death script " + name, _e)


# The table's getters for ShipClass, from the moment the class exists (Stage 4a).
_c_getters.install(ShipClass)


def _resolve_torpedo_ammo(ts_prop, slot: int):
    """Build the TorpedoAmmoType for declared ammo ``slot`` from the hardpoint's
    TorpedoSystemProperty.

    Per slot the property stores the projectile script
    (``SetTorpedoScript(slot, "Tactical.Projectiles.<X>")``, sovereign.py:609+)
    and a capacity (``SetMaxTorpedoes(slot, n)``).  Each projectile module
    exposes ``GetName()`` — the canonical ammo name MissionLib matches on
    (PhotonTorpedo2→"Photon", QuantumTorpedo→"Quantum", PhasedPlasma→"Phased") —
    plus ``GetLaunchSpeed()`` and ``GetPowerCost()``.  We import lazily and read
    all three.

    The name comes from ``GetName()``, NOT the module leaf: the leaf
    "PhotonTorpedo2" doesn't end in "Torpedo" and "PhasedPlasma" isn't a torpedo
    at all, so a leaf-strip heuristic leaks those raw into the Type selector —
    the bug this fixes.  ``declared_max`` is the property's SetMaxTorpedoes(slot):
    an int (incl. 0) when declared, or ``None`` (undeclared → unlimited reserve).

    Falls back to ``("Photon", 19.0)`` if the slot has no script or the import
    fails — Photon's 19 GU/s avoids the divide-by-zero in
    FireScript.PredictTargetLocation that a launch_speed of 0 would cause. An
    import failure also names the stock photon module as the type's script, the
    same module the launch substitutes, so FireScript.ChooseTorpType can import
    it. A slot with no script names the property's slot-0 script (the type
    launches that; with none it never launches).
    """
    from engine.appc.subsystems import TorpedoAmmoType
    # Photon defaults — used for the unbound-slot path and any import failure.
    # PowerCost 20.0 matches PhotonTorpedo.py:65.
    PHOTON_LAUNCH_SPEED = 19.0
    PHOTON_POWER_COST = 20.0
    script_name = None
    declared_max = None
    if ts_prop is not None:
        if hasattr(ts_prop, "GetTorpedoScript"):
            script_name = ts_prop.GetTorpedoScript(slot)
        if hasattr(ts_prop, "GetMaxTorpedoes"):
            # None on a plain WeaponSystemProperty (magic getter) or an
            # undeclared slot → unlimited reserve.
            declared_max = ts_prop.GetMaxTorpedoes(slot)
    if not script_name:
        # A slot with no script launches the property's slot-0 script, as
        # the deleted Python launch fell back to it (fire control native
        # only: an ammo type with no script never launches, M6). Named like
        # the unimportable path's fallback; no slot-0 script, no launch.
        fallback = None
        if ts_prop is not None and hasattr(ts_prop, "GetTorpedoScript"):
            fallback = ts_prop.GetTorpedoScript(0)
        return TorpedoAmmoType("Photon",
                               launch_speed=PHOTON_LAUNCH_SPEED,
                               power_cost=PHOTON_POWER_COST,
                               max_torpedoes=declared_max,
                               script=fallback if isinstance(fallback, str)
                               and fallback else None)
    try:
        leaf = script_name.split(".")[-1]
        mod = __import__(script_name, None, None, [leaf])
        if hasattr(mod, "GetName"):
            name = mod.GetName()
        else:
            # Fallback only if the module has no GetName(): strip the projectile
            # class's "Torpedo" suffix so "PhotonTorpedo" reads as "Photon".
            name = leaf[:-len("Torpedo")] if leaf.endswith("Torpedo") else leaf
        launch_speed = float(mod.GetLaunchSpeed()) if hasattr(mod, "GetLaunchSpeed") else PHOTON_LAUNCH_SPEED
        power_cost = float(mod.GetPowerCost()) if hasattr(mod, "GetPowerCost") else 0.0
        return TorpedoAmmoType(name, launch_speed=launch_speed, power_cost=power_cost,
                               max_torpedoes=declared_max, script=script_name)
    except Exception as _e:
        # Unimportable module -- typically from a dependency pack the player
        # never installed (DCMPv2's Tactical.Projectiles.blackelm* torpedoes
        # need Elminster's Common Weapons Pack), or 1.5 bytecode engine/py15
        # refuses. The launch already substitutes the stock photon
        # (weapon_subsystems._resolve_projectile_module), so the ammo type
        # names that same module. With no script, the SDK's
        # FireScript.ChooseTorpType imported None and raised before its weapon
        # cycle advanced, so the ship's fire script never reached its phasers.
        from engine import dev_mode
        from engine.appc.weapon_subsystems import _FALLBACK_PROJECTILE
        dev_mode.log_swallowed(
            "torpedo ammo script %r unimportable; ammo type uses %s"
            % (script_name, _FALLBACK_PROJECTILE), _e)
        return TorpedoAmmoType("Photon",
                               launch_speed=PHOTON_LAUNCH_SPEED,
                               power_cost=PHOTON_POWER_COST,
                               max_torpedoes=declared_max,
                               script=_FALLBACK_PROJECTILE)


# (ship, level) from ET_SET_ALERT_LEVEL events whose chain passed, in posting
# order. See ShipClass.ProcessEvent.
_pending_alert_levels: list = []


def apply_pending_alert_levels() -> None:
    """Apply the queued ET_SET_ALERT_LEVEL levels. GameLoop.tick calls this
    once per tick, after the AI window, where BC drained its event queue."""
    pending = list(_pending_alert_levels)
    del _pending_alert_levels[:]
    for ship, level in pending:
        ship.SetAlertLevel(level)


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
