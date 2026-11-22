"""ShipSubsystem hierarchy.

Mirrors sdk/Build/scripts/App.py:5578-7000 — runtime instances of the
property templates defined in engine/appc/properties.py.  Properties hold
the design-time data (mass, max condition, position); subsystems hold
the per-ship per-instance state (current condition, firing state, target).

Phase 1 ships rarely create subsystems explicitly — they live behind
``ShipClass.GetTorpedoSystem()`` etc., which return None by default until
``loadspacehelper`` populates them in Phase 2.  These classes exist so
that the few SDK call sites that DO obtain a subsystem (Bridge handlers,
mission scripts wiring weapon-fire events) get a real object with the
expected method surface rather than a NamedStub.
"""

import math as _math

from engine.appc.events import TGEventHandlerObject
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.math import TGPoint3, TGMatrix3
from engine.core import step_memo
from engine.core.ids import implements
import engine.dev_mode as dev_mode
from engine.appc import ship_death as _ship_death
from engine.appc import c_getters as _c_getters
from engine.appc import native_combat
from engine.appc import death_check as _death_check
from engine.appc import effect_queue as _effect_queue


def subsystem_world_position(sub, ship=None):
    """World mount point of a subsystem: ship_loc + R · local_mount.

    Column-vector rotation convention (R · v); NO scale — BC stores mounts
    in world units relative to the ship centre. Returns the ship location if
    the subsystem has no 3D mount, and the origin if no ship is resolvable.

    ``ship`` may be passed explicitly (``SetHull`` attaches the Hull, so its
    ``_climb_to_ship()`` reaches its ship; an unattached root returns None).

    Inside an engine.core.step_memo block (the combat step) each mount is
    computed once: a firing phaser bank asks ~4 times a tick (strip emit
    point, arc test, aim, beam) and the held-weapon pump again, ~100 rebuilds
    of ship pose and articulation a tick at 64 ships. Every call still gets a
    fresh TGPoint3; whatever moves a ship or a part in the step forgets.
    """
    if step_memo.active():
        key = (id(sub), id(ship))
        found = _mounts.get(key)
        if found is None:
            p = _subsystem_world_position(sub, ship)
            found = _mounts[key] = (p.x, p.y, p.z)
        return TGPoint3(found[0], found[1], found[2])
    return _subsystem_world_position(sub, ship)


# (id(sub), id(ship arg)) -> mount (x, y, z), while a step_memo block is open.
_mounts = step_memo.table()


def _subsystem_world_position(sub, ship):
    """The computation itself; see subsystem_world_position."""
    if ship is None:
        ship = sub._climb_to_ship() if hasattr(sub, "_climb_to_ship") else None
    if ship is None or not hasattr(ship, "GetWorldLocation"):
        return TGPoint3(0.0, 0.0, 0.0)
    ship_pos = ship.GetWorldLocation()
    local = sub.GetPosition() if hasattr(sub, "GetPosition") else None
    if not isinstance(local, TGPoint3):
        return TGPoint3(ship_pos.x, ship_pos.y, ship_pos.z)
    # Follow the part this mount sits on, BEFORE rotating into world space:
    # articulation is a body-frame motion, so it composes inside R.
    # Identity for unrigged hulls, body mounts and deflection 0 — so the
    # overwhelming majority of calls are unchanged.
    from engine.appc.articulation import part_transform_point
    from engine.appc import physical_parents
    px, py, pz = part_transform_point(
        ship, (local.x, local.y, local.z),
        prop=physical_parents.property_of(sub))
    offset = TGPoint3(px, py, pz)
    if hasattr(ship, "GetWorldRotation"):
        rot = ship.GetWorldRotation()
        if isinstance(rot, TGMatrix3):
            offset.MultMatrixLeft(rot)   # R · offset (column-vector)
    return TGPoint3(ship_pos.x + offset.x,
                    ship_pos.y + offset.y,
                    ship_pos.z + offset.z)


_RESOLVE = object()


def target_offset_world(target, offset, mount_sub=_RESOLVE):
    """World point for a target-local aim `offset` on `target` -- 0x005852A0:
    target world pos + R·(offset·scale), a subsystem mount's offset first
    carried by the articulated part the mount sits on.

    `offset` is target-local and unscaled: what a subsystem lock hands over
    (`GetPositionTG()`, and the SDK's own
    `SetTargetOffset(pSubsystem.GetPosition())`), or a Manual Aim pick (the
    body point the ray hit on the posed hull, stored as it is).

    Aim points do not follow articulated parts (fire control native only,
    M5; Mark: "we dont need torpedoes to track articulated parts moving mid
    flight"). Only an offset that IS a subsystem's authored mount -- bit for
    bit its `GetPosition()` -- is posed, so a torpedo locked on a raised
    Bird of Prey wingtip flies at where the tip is drawn. Anything else (a
    pick, a stale pick, an NPC offset kept across a re-target, an offset
    within `authored_mount_subsystem`'s 1e-5 of a mount but not on it: M8.5)
    is a plain body-frame xyz, `body_point_world(target, offset)`.

    The Python copy of this transform: the frozen K2 and K3 oracles'
    `_phaser_aim_point` and `_steer_point` (tests/helpers/oracle_k2.py,
    oracle_k3.py) call it -- the engine's own steering and aim are native
    since Stage 3b, as a tube's aim was. Its native twin is
    `weapon_geometry.cc` target_offset_world: CHANGE BOTH.

    `mount_sub`: the caller's own `authored_mount_subsystem(target, offset)`
    answer, when it has one (None: no mount) -- in-flight steering asks
    every tick for an offset that never changes, and the attribution scans
    every subsystem.
    """
    from engine.appc.part_severance import authored_mount_subsystem
    point = (offset.x, offset.y, offset.z)
    if mount_sub is _RESOLVE:
        mount_sub = authored_mount_subsystem(target, point)
    if mount_sub is None or not _is_own_mount(mount_sub, point):
        return body_point_world(target, point)
    from engine.appc.articulation import part_transform_point
    from engine.appc import physical_parents
    return body_point_world(target, part_transform_point(
        target, point, prop=physical_parents.property_of(mount_sub)))


def _is_own_mount(sub, point) -> bool:
    """Is `point` `sub`'s own authored mount, `==` per axis (-0.0 matches
    0.0, a NaN never matches)? M8.5: a point merely within 1e-5 of it is a
    plain point."""
    mount = sub.GetPosition()
    return (mount.GetX() == point[0] and mount.GetY() == point[1]
            and mount.GetZ() == point[2])


def body_point_world(target, point):
    """World point for a body-frame `point` (x, y, z) already carried by its
    part: target world pos + R·(point·scale), 0x005852A0's tail. No part
    pose is applied here -- `target_offset_world` posed a mount first; any
    other offset is this point as it is."""
    pos = target.GetWorldLocation()
    px, py, pz = point
    scale = float(target.GetScale()) if hasattr(target, "GetScale") else 1.0
    o = TGPoint3(px * scale, py * scale, pz * scale)
    rot = target.GetWorldRotation() if hasattr(target, "GetWorldRotation") else None
    if isinstance(rot, TGMatrix3):
        o.MultMatrixLeft(rot)
    return TGPoint3(pos.x + o.x, pos.y + o.y, pos.z + o.z)


def _is_offline(sub) -> bool:
    """True when a subsystem is disabled OR destroyed, OR its parent ship is
    out of action (dying/dead — inert coast), OR a radiation outage is live on
    the subsystem itself or the system it belongs to. Single source of truth
    for the capability gates (weapons, engines, sensors, shield generator,
    repair).
    Reads predicates at use-time so repair lifting condition releases the gate
    automatically on the next call."""
    if sub is None:
        return False
    if bool(sub.IsDisabled()) or bool(sub.IsDestroyed()):
        return True
    # Radiation outage (engine/appc/radiation.py): this subsystem, or the
    # system it belongs to. `is True`, never truthiness -- a stubbed fake
    # would answer a truthy _Stub.
    if getattr(sub, "_radiation_out", False) is True:
        return True
    parent = (sub.GetParentSubsystem() if implements(sub, "GetParentSubsystem")
              else getattr(sub, "_parent_subsystem", None))
    if parent is not None and getattr(parent, "_radiation_out", False) is True:
        return True
    # implements, NOT hasattr. Before Stage 4d TGObject's catch-all vended a
    # truthy _Stub for any unknown name, so hasattr was vacuously True on
    # every subsystem and
    # the guard never guarded anything -- every call fell through to
    # GetParentShip() and a full _out_of_action (two more MRO walks), including
    # for subsystems that do not define the method at all.
    #
    # The `from engine.appc import ship_death` that used to live here ran on
    # every call: 115,279 importlib lookups over 150 ticks at 100 ships. It is
    # at module scope now -- ship_death imports nothing from this module, so
    # there was never a cycle to break.
    if implements(sub, "GetParentShip"):
        if _ship_death._out_of_action(sub.GetParentShip()):
            return True
    return False


def impulse_online_fraction(ies) -> float:
    """Fraction in [0, 1] of a ship's impulse engine pods that are online.

    `ies` is the master ImpulseEngineSubsystem (or None). A pod is offline
    iff _is_offline(pod) (disabled OR destroyed). Returns:
      - 1.0 when ies is None or has no child pods (fallback ships);
      - 0.0 when the master itself is offline;
      - online_pods / total_pods otherwise.
    """
    if ies is None:
        return 1.0
    if _is_offline(ies):
        return 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        return 1.0
    # Plain loop, not sum(genexpr): this walks every pod of every ship every
    # tick, and at that volume the generator frame is not free -- the same
    # change was worth 3x on ids.implements.
    online = 0
    for i in range(n):
        if not _is_offline(ies.GetChildSubsystem(i)):
            online += 1
    return online / float(n)


# BC's shield charge cadence: the tick accumulates elapsed time and only does
# the per-facing charge work once the accumulator reaches this, then resets it.
# Threshold constant at 0x008E529C; see stbc-reference
# spec/ShieldFacingDamage.md section 6.1.
#
# NOTE the spec is graded reviewed-not-tested -- every routine on that path was
# read from the binary, never executed -- so this is a faithful reading, not a
# verified observation. It is adopted because it also matches the 0.5 s beam
# damage pulse the same document describes.
SHIELD_CHARGE_PERIOD_S = 0.5


def impulse_output_fraction(ies) -> float:
    """The scalar BC multiplies an impulse engine's authored limits by.

    Decompiled from stbc.exe's ImpulseEngineSubsystem::GetMaxSpeed
    (FUN_00561230), clean-room 2026-07-13:

        if IsDisabled() or not on: return 0
        cur = base                                 # property maxSpeed, prop+0x4C
        for each child pod:
            share = base / childCount
            if pod not disabled: share *= (1 - pod->conditionRatio)   # pod+0x34
            cur -= share               # a disabled pod costs its ENTIRE share
        if tractorBeam: cur *= (1 - dragFraction)
        clamp cur to [0, base]
        return cur * powerSetting                  # +0x90 — the SLIDER

    Expressed as a fraction of base. Two things to hold on to, both of which
    contradict the binary-pod model this supersedes (see
    docs/superpowers/specs/2026-06-10-impulse-engine-degradation-design.md §3):

      * pods are condition-WEIGHTED — a pod at 50% health costs half its share,
        so partial damage bleeds speed continuously rather than at a cliff;
      * the power term is the requested SLIDER fraction
        (GetPowerPercentageWanted), NOT received/normal power. A ship whose
        reactor is starving it still makes its requested speed. The slider's
        1.25 ceiling is applied AFTER the [0, base] clamp, so overdriving the
        engines really does buy 125% of the authored maximum.

    The tractor-drag term is not modelled: we have no IES->tractor link and no
    drag-fraction field (our tractor drag is positional — engine/appc/tractor.py).

    Returns 1.0 for a None subsystem (bare test ships), 0.0 when the master is
    offline or switched off.
    """
    if ies is None:
        return 1.0
    if _is_offline(ies) or not ies.IsOn():
        return 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        cur = 1.0
    else:
        # BC subtracts each pod's share of the base: share = 1/n, scaled by
        # (1 - conditionRatio) unless the pod is disabled (which costs the whole
        # share). Summing what each pod CONTRIBUTES is the same algebra —
        # cur = (1/n) * sum(disabled ? 0 : conditionRatio) — and lands exactly on
        # 0.0 with every pod out, where the subtraction form leaves float residue.
        contrib = 0.0
        for i in range(n):
            pod = ies.GetChildSubsystem(i)
            if not pod.IsDisabled():
                contrib += pod.GetConditionPercentage()
        cur = contrib / n
    cur = max(0.0, min(1.0, cur))
    return cur * ies.GetPowerPercentageWanted()


def active_impulse_emitters(player) -> list:
    """Active impulse-engine pods as wake emitters.

    Returns ``[{"key": int, "pos": (x, y, z), "size": float}]`` — one entry per
    ONLINE pod (not ``_is_offline``), positioned at its world mount and sized by
    its radius. Empty when there is no player, no impulse subsystem, or the
    master impulse subsystem is offline. When the master is online but exposes
    no child pods, falls back to a single emitter at the master's own mount so
    such ships still trail a wake. Read-only; safe to call every frame.
    """
    if player is None or not hasattr(player, "GetImpulseEngineSubsystem"):
        return []
    ies = player.GetImpulseEngineSubsystem()
    if ies is None or _is_offline(ies):
        return []

    emitters = []
    n = ies.GetNumChildSubsystems() if hasattr(ies, "GetNumChildSubsystems") else 0
    for i in range(n):
        pod = ies.GetChildSubsystem(i)
        if pod is None or _is_offline(pod):
            continue
        wp = subsystem_world_position(pod, player)
        radius = float(pod.GetRadius()) if hasattr(pod, "GetRadius") else 0.0
        # key = id(pod): safe as a per-emitter handle — pods are long-lived
        # per-mission objects, the tracker drops an emitter once its trail
        # empties (a reused id just starts a fresh trail), and reset_sdk_globals
        # clears the tracker on mission swap. Never used to compare across runs.
        emitters.append({"key": id(pod), "pos": (wp.x, wp.y, wp.z), "size": radius})

    if not emitters:
        # No discoverable online pods — fall back to the master mount so the
        # ship still trails a single wake while impulse is online.
        wp = subsystem_world_position(ies, player)
        radius = float(ies.GetRadius()) if hasattr(ies, "GetRadius") else 0.0
        emitters.append({"key": id(ies), "pos": (wp.x, wp.y, wp.z), "size": radius})
    return emitters


# subsystem_init's kinds: each class's __init__ writes its own level of the
# record's defaults (native/src/host/subsystems_native.cc, init_base /
# init_kind).
_INIT_BASE, _INIT_HULL, _INIT_POWERED, _INIT_SENSOR, _INIT_IMPULSE = 0, 1, 2, 3, 4
_INIT_WARP, _INIT_SHIELD, _INIT_POWER, _INIT_REPAIR, _INIT_CLOAK = 5, 6, 7, 8, 9


# Threshold states for the disabled/destroyed/operational event machine.
_THRESHOLD_OPERATIONAL = 0
_THRESHOLD_DISABLED    = 1
_THRESHOLD_DESTROYED   = 2


# The host extension is required (engine.core.ids imports c_getters, which
# imports it), so the type test is always the native one (host_bindings.cc
# istype::).
import _dauntless_host as _host_mod




class ShipSubsystem(TGEventHandlerObject):
    """A ship subsystem: a shadow over its NATIVE RECORD (C runtime phase 2
    Task 9; native/src/host/subsystems_native.h). The condition family, the
    mount and arcs, the beam visuals, the flags and the icon descriptor are
    the record's (its combat-mirror Subsystem row: what a kernel reads, at
    once); every App method is a C method descriptor (methods/subsystem.def,
    installed after the class body), so a native reader never calls a
    patched or overridden Python method. What stays Python here: the
    construction glue, the watchers' adopting fields, Task 10's delivery
    bodies and Task 11's strip geometry."""

    # Read with `is True` by _is_offline, so the row holds identity with
    # True: a truthy non-True write (1) still reads as not out (IS_TRUE).
    # Radiation's outage flag (engine/appc/radiation.py writes it): Task 19.
    _radiation_out = native_combat.OwnedScalar(native_combat.IS_TRUE)
    # In its bay's repair queue (RepairSubsystem._queue keeps it, ruling I3):
    # a write below max emits REPAIR_ADD only when this is False. The repair
    # queue's (Task 10).
    _in_repair_queue = native_combat.OwnedScalar(bool)
    # Each condition watcher (adopted by CondWatcherField: its check count
    # and committed value), a Python-object slot handed to SDK handlers.
    _combined_watcher = native_combat.CondWatcherField(
        _effect_queue.WATCH_COMBINED)
    _condition_watcher = native_combat.CondWatcherField(
        _effect_queue.WATCH_CONDITION)

    def __init__(self, name: str = ""):
        super().__init__()
        # Registered first, so the defaults land in the row (or, before
        # configure(), the parked record).
        native_combat.register(self, "Subsystem")
        _host_mod.subsystem_init(self, _INIT_BASE, name)
        self._radiation_out = False
        self._in_repair_queue = False
        # Lazily-created FloatRangeWatchers (GetConditionWatcher /
        # GetCombinedPercentageWatcher): SEPARATE, each consumer registers
        # and removes range checks BY INDEX.
        self._combined_watcher = None
        self._condition_watcher = None

    def _auto_enqueue_for_repair(self) -> None:
        ship = self._owning_ship()
        if ship is None:
            return
        try:
            bay = ship.GetRepairSubsystem()
            if bay is not None and hasattr(bay, "AddToRepairList"):
                bay.AddToRepairList(self)
        except Exception as _e:
            dev_mode.log_swallowed("repair auto-enqueue", _e)

    def _deliver_threshold_event(self, which) -> None:
        """SUBSYS_EVENT's delivery: post the threshold event; a destroyed
        subsystem's also queues its internal blast."""
        from engine.appc import effect_queue as eq
        if which == eq.SUBSYS_DESTROYED:
            self._fire_threshold_event("ET_SUBSYSTEM_DESTROYED")
            # SPIKE (damage redesign): the blast, drawn only where it
            # reaches the hull (engine/appc/internal_blast.py).
            try:
                from engine.appc import internal_blast
                internal_blast.queue(self)
            except Exception as _e:
                import engine.dev_mode as _dm
                _dm.log_swallowed("internal blast queue", _e)
        elif which == eq.SUBSYS_DISABLED:
            self._fire_threshold_event("ET_SUBSYSTEM_DISABLED")
        else:
            self._fire_threshold_event("ET_SUBSYSTEM_OPERATIONAL")


    def _emitter_world_position(self) -> TGPoint3:
        """World position of this emitter mount: ship_loc + R · local.
        Delegates to the module-level subsystem_world_position helper."""
        return subsystem_world_position(self)

    def _strip_emit_position(self, target_world) -> TGPoint3:
        """Closest point on a phaser-strip arc to ``target_world``.

        Galaxy / Sovereign / etc. phaser banks describe a curved strip,
        not a straight line: the rim lies on a sphere of radius
        ``Length`` around ``Position``, swept across ``ArcWidthAngles``
        around the ``Up`` axis. The beam emerges from whichever point on
        the arc is closest (in angular yaw) to the target.

        Algorithm (see research doc § "Strip emit point algorithm"):

        1. Rotate Position + Forward + Up into world space via the
           ship's body→world rotation.
        2. world_right = world_up × world_forward (right-handed; closes
           the basis used by the arc gate).
        3. Project (target - world_position) onto (forward, right).
        4. yaw = atan2(right_proj, fwd_proj).
        5. Clamp yaw to ``ArcWidthAngles``.
        6. Rodrigues-rotate ``world_forward`` around ``world_up`` by the
           clamped yaw to get the emit direction.
        7. emit = world_position + Length × emit_direction.

        Point emitters (``Length == 0``) collapse to
        ``_emitter_world_position()``.
        """
        center = self._emitter_world_position()
        length = self.GetLength() if hasattr(self, "GetLength") else 0.0
        if length <= 0.0:
            return center
        ship = self._climb_to_ship()
        if ship is None:
            return center
        rot = ship.GetWorldRotation() if hasattr(ship, "GetWorldRotation") else None
        if not isinstance(rot, TGMatrix3):
            return center

        # Body-frame basis rotated into world space.
        # Each owned point read once (Stage 7b): the read is a fresh copy.
        fwd_body, up_body = self.GetDirection(), self.GetUp()
        world_forward = TGPoint3(fwd_body.x, fwd_body.y, fwd_body.z)
        world_forward.MultMatrixLeft(rot)
        world_up = TGPoint3(up_body.x, up_body.y, up_body.z)
        world_up.MultMatrixLeft(rot)
        # Right = forward × up. Under the right-handed convention (post
        # 2026-06-18 un-mirror) this is R·(forward×up) = R·GetCol(0) = true
        # starboard, matching the arc gate (_emitter_in_arc) so the beam
        # emerges on the same side the gate admits. See docs/superpowers/plans/
        # 2026-06-18-render-handedness-unmirror.md.
        world_right = TGPoint3(
            world_forward.y * world_up.z - world_forward.z * world_up.y,
            world_forward.z * world_up.x - world_forward.x * world_up.z,
            world_forward.x * world_up.y - world_forward.y * world_up.x,
        )

        # Project target offset onto the (forward, right) plane.
        dx = target_world.x - center.x
        dy = target_world.y - center.y
        dz = target_world.z - center.z
        fwd_proj   = dx * world_forward.x + dy * world_forward.y + dz * world_forward.z
        right_proj = dx * world_right.x   + dy * world_right.y   + dz * world_right.z

        # Yaw, clamped to the bank's horizontal arc.
        if fwd_proj == 0.0 and right_proj == 0.0:
            yaw = 0.0
        else:
            yaw = _math.atan2(right_proj, fwd_proj)
        yaw_lo, yaw_hi = self.GetArcWidthAngles()
        yaw = max(yaw_lo, min(yaw_hi, yaw))

        # Rotate world_forward toward world_right by yaw, in their (orthonormal)
        # plane: emit = cos(yaw)·forward + sin(yaw)·right. Because yaw was
        # measured as atan2(right_proj, fwd_proj) against the SAME world_right,
        # a +yaw target gives an emit on the +right (target) side — the beam
        # faces the target. (Replaces the old up×forward Rodrigues, whose sin
        # term pointed along -world_right under the right-handed convention.)
        c, s = _math.cos(yaw), _math.sin(yaw)
        emit_dir = TGPoint3(
            world_forward.x * c + world_right.x * s,
            world_forward.y * c + world_right.y * s,
            world_forward.z * c + world_right.z * s,
        )

        return TGPoint3(
            center.x + emit_dir.x * length,
            center.y + emit_dir.y * length,
            center.z + emit_dir.z * length,
        )


    def _fire_threshold_event(self, event_attr: str) -> None:
        """Broadcast a threshold event: source=this subsystem, destination=
        owning ship (EngineerCharacterHandlers filters destination against the
        player; AI Conditions match the ship). Raise-safe, same pattern as
        CloakingSubsystem._fire — a missing event manager never breaks
        condition mutation (unit fixtures mutate subsystems with no App)."""
        try:
            import App
            ship = self._owning_ship()
            evt = App.TGEvent_Create()
            evt.SetEventType(getattr(App, event_attr))
            evt.SetSource(self)
            evt.SetDestination(ship if ship is not None else self)
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            dev_mode.log_swallowed("subsystem threshold event", _e)


_c_getters.install(ShipSubsystem)


# BC draw modes (ship-subsystems.md:164-189).  Per-class assignment below.
#
# The spec's "tractor = mode 0" decision (docs/superpowers/specs/
# 2026-07-05-power-management-system-design.md §Decisions 2) is SUPERSEDED by
# measured ground truth (q10 — tools/probes/results/q10_battery_drain.txt): the
# manual/UI were right that the tractor pulls from the MAIN battery, but neither
# the RE doc's mode-1 (backup-first) row NOR the mode-0 conduit path describes
# the gameplay draw correctly. The tractor does a DIRECT main-battery steal that
# bypasses the conduit budget entirely and is unscaled by the slider — see
# PSM_DIRECT_MAIN / TractorBeamSystem.DRAWS_DIRECT_FROM_MAIN below.
PSM_MAIN_FIRST = 0
PSM_BACKUP_FIRST = 1
PSM_BACKUP_ONLY = 2
# q10: a dedicated-source consumer that siphons the main battery directly,
# bypassing the per-interval conduit budget and UNSCALED by the power-slider
# percentage (measured 600 flat with sliders 1.25, not 600*1.25). Used by
# TractorBeamSystem via the DRAWS_DIRECT_FROM_MAIN class flag, which is what
# the native pump actually branches on (subsystem_step.h THE POWER PIECE).
PSM_DIRECT_MAIN = 3


class PoweredSubsystem(ShipSubsystem):
    """Powered subsystem — consumes power, has a target power level."""

    # Class constants an instance may override, owned by the row for the
    # native power piece (subsystem_step.h THE POWER PIECE; Stage 7b:
    # OwnedClassDefault, the class read is the constant; a subclass with its
    # own value declares its own, never a plain attribute).
    POWER_MODE = native_combat.OwnedClassDefault(int, PSM_MAIN_FIRST)
    # q10 (tools/probes/results/q10_battery_drain.txt): a subsystem whose draw
    # is a DIRECT main-battery steal — bypasses the conduit budget and is NOT
    # scaled by _power_percentage_wanted. Only TractorBeamSystem sets this True;
    # every conduit-routed consumer leaves it False and draws by POWER_MODE.
    DRAWS_DIRECT_FROM_MAIN = native_combat.OwnedClassDefault(bool, False)

    def __init__(self, name: str = ""):
        super().__init__(name)
        # The consumer's record (subsystems_native.cc, init_kind): normal
        # power 0, the slider at 100%, demand / receipt 0, efficiency and
        # power factor 1, the power source None, and OFF.
        #
        # ⚠️ OFF does NOT match BC: the original PoweredSubsystem constructor
        # sets m_isOn = 1 (stbc_reference spec/PoweredSubsystem.md). We
        # default OFF because cold phasers/torpedoes at spawn is the
        # live-verified behaviour here (see the NeedPower work), and BC
        # reaches that through the power grid rather than this flag.
        # Subclasses whose BC-faithful state is "on" override it: Sensor,
        # ImpulseEngine, WarpEngine, Repair, and Shield. Do NOT flip this to
        # on to fix a "system X is dead at spawn" bug — that powers weapons
        # up at spawn. Override in the subclass instead.
        _host_mod.subsystem_init(self, _INIT_POWERED)

    def _wants_power(self) -> bool:
        return bool(self.IsOn())

    # The per-tick draw (the pump's rules for this consumer: not wanting
    # power zeroes it, a free consumer is full function, DRAWS_DIRECT_FROM_
    # MAIN steals, every other draws by its POWER_MODE) is NATIVE ONLY:
    # subsystem_step.h THE POWER PIECE (phase 6 Task 8).


    # ── Subsystem event emission (Task 10's delivery bodies) ────────────────

    def _fire(self, event_attr: str) -> None:
        """Broadcast a subsystem event with the owning ship as both source AND
        destination — mirrors ship_death._broadcast_destroyed.  Raise-safe so
        a missing event manager never breaks the state machine.

        The destination MUST be the ship: target-scoped method handlers
        (Preprocessors.py) only fire when ``event.GetDestination() is pTarget``.
        Falls back to ``self`` for a parentless subsystem (unit fixtures)."""
        try:
            import App
            ship = self.GetParentShip() if hasattr(self, "GetParentShip") else None
            owner = ship if ship is not None else self
            evt = App.TGEvent_Create()
            evt.SetEventType(getattr(App, event_attr))
            evt.SetSource(owner)
            evt.SetDestination(owner)
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            dev_mode.log_swallowed("subsystem event broadcast", _e)


_c_getters.install(PoweredSubsystem)


class HullSubsystem(ShipSubsystem):
    """Live hull state.  Hull isn't a powered subsystem — it just tracks
    condition (max + current) so damage logic can read GetMaxCondition().

    The hull is critical by nature: every ship hardpoint sets
    ``Hull.SetCritical(1)``, and a ship whose hull reaches zero is
    destroyed.  Default ``_critical = 1`` so even a hull built without the
    hardpoint property flow (tests, minimally-constructed ships) still
    triggers the death sequence on hull-zero.  The property flow may
    re-assert this via SetCritical, but never clears it (no hardpoint
    flags the hull non-critical)."""

    def __init__(self, name: str = ""):
        super().__init__(name)
        _host_mod.subsystem_init(self, _INIT_HULL)     # critical


class SensorSubsystem(PoweredSubsystem):
    # Owned by the row (Stage 7b). The two id containers read a tuple and a
    # frozenset: every writer assigns the whole value (AddProbe, probes()'s
    # prune, Add/RemoveKnownObject, sensor_contacts.on_exited_set's clear).
    # The sensor contacts' (Task 19), with the methods over them below.
    _probe_ids = native_combat.OwnedIds(list)
    _known_objects = native_combat.OwnedIds(set)

    def __init__(self, name: str = ""):
        super().__init__(name)
        # The sensor's record: ON (a functioning sensor array is always
        # running; BC only reports IsOn()==0 when the subsystem is
        # destroyed/disabled -- SDK gates that check pSensors.IsOn(), E1M2's
        # ScanHandler, would short-circuit), a base range and a probe budget
        # and count of 0 (BC +0xC8 NumProbes, seeded from MaxProbes).
        _host_mod.subsystem_init(self, _INIT_SENSOR)
        # The +0xAC..+0xBC probe list holds OBJECT IDS, not pointers
        # (sensor-subsystem.md; 2026-10-07-sensor-probes-design.md).
        self._probe_ids = ()
        # Objects whose existence is known to the sensor system.
        # Populated by the game loop / radar sweep logic.  Default is
        # empty (nothing known), matching the initial unscanned state.
        self._known_objects = frozenset()


    def AddProbe(self, obj_id) -> None:
        """BC AddProbe (@0x00567010): remember a launched probe by object ID."""
        self._probe_ids = tuple(self._probe_ids) + (int(obj_id),)

    def probes(self) -> list:
        """The live probes, in launch order. An ID that no longer resolves
        (the object was deleted) is dropped, as BC garbage-collects dead
        probes while walking the list. Fast-exits on an empty list -- this is
        now a per-frame hot path (sensor_detection._live_probes) and the
        common case is zero probes."""
        ids = self._probe_ids
        if not ids:
            return []
        from engine.core.ids import get_object_by_id
        live, keep = [], []
        for oid in ids:
            obj = get_object_by_id(oid)
            if obj is not None:
                live.append(obj)
                keep.append(oid)
        # A write only when a probe died: this runs every frame.
        if len(keep) != len(ids):
            self._probe_ids = keep
        return live

    def GetIdentificationTime(self) -> float:
        """BC's identification dwell (RE'd: a hard-coded 4.0 s, no setter);
        here the live `identification_time_s` dial."""
        from engine.appc import sensor_dials
        return sensor_dials.get("identification_time_s")

    def IsObjectKnown(self, obj) -> int:
        """Returns 1 if *obj* is in the known-contacts set, 0 otherwise.

        The SDK ShieldsDisplay.SetShipIcon gate (line 329-338) checks this
        before showing a target panel — unknown contacts render no data.
        """
        try:
            oid = obj.GetObjID()
        except Exception:
            return 0
        try:
            return 1 if SensorSubsystem._known_objects.contains(self, oid) \
                else 0
        except Exception:
            return 0

    def AddKnownObject(self, obj) -> None:
        """Register *obj* as a known sensor contact."""
        try:
            oid = obj.GetObjID()
        except Exception as _e:
            dev_mode.log_swallowed("AddKnownObject", _e)
            return
        # The write outside the swallow: a refused id raises (spec §6.4).
        if not SensorSubsystem._known_objects.contains(self, oid):
            self._known_objects = self._known_objects | {oid}

    def RemoveKnownObject(self, obj) -> None:
        """Remove *obj* from known contacts."""
        try:
            oid = obj.GetObjID()
        except Exception as _e:
            dev_mode.log_swallowed("RemoveKnownObject", _e)
            return
        if SensorSubsystem._known_objects.contains(self, oid):
            self._known_objects = self._known_objects - {oid}

    def ScanAllObjects(self):
        """Active area scan (Science menu "Scan Area").

        The SDK's ``ScienceMenuHandlers.Scan`` and ``E1M2.ScanComplete`` do
        ``pSeq = pSensors.ScanAllObjects(); pSeq.Play()`` — E1M2 with no None
        guard — so this must ALWAYS return a real, playable ``TGSequence``.

        The sequence carries a single script action that, when played, arms a
        scan identification for every unknown contact in the scanning ship's
        set, one identification time apart (see
        ``sensor_identification.schedule_area_scan``). Deferring the work into
        the played action matches the SDK contract that playing the sequence *is*
        the scan; it also de-dupes against the passive per-tick sweep."""
        import App
        seq = App.TGSequence_Create()
        ship = self.GetParentShip()
        if ship is None and hasattr(self, "_climb_to_ship"):
            ship = self._climb_to_ship()
        if ship is not None:
            try:
                action = App.TGScriptAction_Create(
                    "engine.appc.sensor_identification",
                    "ScanAllObjectsAction", ship.GetObjID())
                seq.AddAction(action)
            except Exception as _e:
                dev_mode.log_swallowed("ScanAllObjects build", _e)
        return seq

    def IdentifyObject(self, pTarget) -> None:
        """Single-target scan (Science "Scan Object" via
        ``Actions.ShipScriptActions.ScanObject``). BC (RE'd) schedules a
        DEFERRED identification on its player-only contact manager, so this
        arms one identification-time later rather than identifying at once.
        Player-only, like BC's; a no-op on any other ship's sensors, and
        when there is no player."""
        from engine.appc import sensor_contacts
        owner = self._owner_ship()
        if owner is None or owner is not sensor_contacts.current_player():
            return
        sensor_contacts.schedule_scan(pTarget, self.GetIdentificationTime())

    def ForceObjectIdentified(self, pTarget) -> None:
        """Immediate identification (BC @0x005678B0), bypassing the dwell.
        SDK ``HelmMenuHandlers.SetupOrbitMenuFromSet`` uses it so orbitable
        planets are targetable; MissionLib.IdentifyObjects, E3M4 and E4M4 use
        it on mission ships. Player-only, like BC's contact manager (every
        entry point gated on GetParentShip() == GetPlayerShip()): a no-op on
        any other ship's sensors, and when there is no player. All four SDK
        callers pass the player's sensors. None-safe and de-duped (a no-op if
        *pTarget* is None or already known)."""
        from engine.appc import sensor_contacts, sensor_identification
        owner = self._owner_ship()
        if owner is None or owner is not sensor_contacts.current_player():
            return
        sensor_identification._identify_one(self, pTarget)

    # ── Range bands + visibility (BC RE'd: sensor-subsystem.md) ───────────
    def _owner_ship(self):
        ship = self.GetParentShip()
        if ship is None and hasattr(self, "_climb_to_ship"):
            ship = self._climb_to_ship()
        return ship

    def GetSensorRange(self) -> float:
        """BC's GetSensorRange: base x normal-power% x condition%, 0 when
        offline. Delegates to the one rule, sensor_detection.effective_sensor_range."""
        ship = self._owner_ship()
        if ship is None:
            return 0.0
        from engine.appc.sensor_detection import effective_sensor_range
        return float(effective_sensor_range(ship))

    def _band_distance(self, obj):
        """Centre distance owner->obj in GU, or None when not in the same set."""
        ship = self._owner_ship()
        if ship is None or obj is None:
            return None
        pset = ship.GetContainingSet()
        if pset is None or obj.GetContainingSet() is not pset:
            return None
        ox, oy, oz = _get_xyz(ship)
        tx, ty, tz = _get_xyz(obj)
        return ((tx - ox) ** 2 + (ty - oy) ** 2 + (tz - oz) ** 2) ** 0.5

    def _own_band(self, obj, fraction) -> bool:
        """Owner-only band test: centre distance within *fraction* of this
        subsystem's own effective range, same set."""
        d = self._band_distance(obj)
        r = self.GetSensorRange()
        return d is not None and r > 0.0 and d <= r * fraction

    def _probe_band(self, obj, fraction) -> bool:
        """Any live probe, in the owner's set, whose own band covers obj
        (BC: IsObjectNear/IsObjectFar fall back to walking the probe list)."""
        ship = self._owner_ship()
        pset = ship.GetContainingSet() if ship is not None else None
        if pset is None or obj is None or obj.GetContainingSet() is not pset:
            return False
        for probe in self.probes():
            ps = probe.GetSensorSubsystem() if implements(probe, "GetSensorSubsystem") else None
            if (ps is not None and probe.GetContainingSet() is pset
                    and ps._own_band(obj, fraction)):
                return True
        return False

    def IsObjectNear(self, obj) -> int:
        """Within near_fraction (BC: half) of sensor range -- the owner's or
        a live probe's own (sub-project 4). Pure distance."""
        from engine.appc import sensor_dials
        nf = sensor_dials.get("near_fraction")
        return 1 if (self._own_band(obj, nf) or self._probe_band(obj, nf)) else 0

    def IsObjectFar(self, obj) -> int:
        """Within full sensor range -- the owner's or a live probe's own."""
        return 1 if (self._own_band(obj, 1.0) or self._probe_band(obj, 1.0)) else 0

    def IsObjectVisible(self, obj) -> int:
        """BC's IsObjectVisible (@0x005671D0): BC's same-set gate, then the
        one rule, sensor_detection.can_detect -- which carries BC's power,
        cloak, nebula-jam, over-boost, range and memory steps (probes:
        sensor-model sub-project 4) plus our occlusion, nebula-core and
        cloak-contest extensions. BC's target list and radar call this same
        function (RE xrefs 0x00538D86, 0x005443D7), so the SDK's direct
        callers and our list agree by construction
        (2026-10-06-sensor-overboost-memory-design.md). The set gate stays
        here because can_detect's range branch has none: cross-set torpedo
        guidance hands it an offset distance."""
        ship = self._owner_ship()
        if ship is None or obj is None:
            return 0
        pset = ship.GetContainingSet()
        if pset is None or obj.GetContainingSet() is not pset:
            return 0
        from engine.appc.sensor_detection import can_detect
        return 1 if can_detect(ship, obj) else 0


_c_getters.install(SensorSubsystem)


class ImpulseEngineSubsystem(PoweredSubsystem):
    """Live impulse-engine state.  Speed/accel limits come from the
    matching ImpulseEngineProperty template via ShipClass.SetupProperties().

    Its record (C methods, methods/subsystem.def): the AUTHORED limits (the
    hardpoint's, BC prop+0x4C..; GetAuthoredMax* is engine-internal, for the
    "does this ship have populated limits at all" guards and nominal
    readouts) and the LIVE ones -- counter-intuitively, BC's GetMaxSpeed
    (FUN_00561230) is the damage-and-power-adjusted figure, the authored one
    x impulse_output_fraction: the AI's Intercept / Ram / MoveToObjectSide /
    FollowWaypoints command GetMaxSpeed(), so a damaged NPC asks only for
    the speed it can actually make. GetCurMax* (BC's cached +0xAC..+0xB8,
    SSDiag.py:114; GetCurMaxSpeed weights the NPC torpedo preprocessor,
    AI/Preprocessors.py:523) is modelled exact: whether the cache lags (a
    spool-up) is not established."""

    def __init__(self, name: str = ""):
        super().__init__(name)
        # Engines run from spawn (ON, the slider at 100%), unlike the
        # PoweredSubsystem default that is right for weapons: SDK gates read
        # that state -- HelmCharacterHandlers.OrbitPlanet and
        # {Helm,}MenuHandlers.SetCourse divert to the XO "need power to
        # engines" warning when GetPowerPercentageWanted() == 0.0. The
        # authored limits start at 0.
        _host_mod.subsystem_init(self, _INIT_IMPULSE)


_c_getters.install(ImpulseEngineSubsystem)


class _DewarpDrive:
    """One warp-in slide: exit point -> placement, held at `rotation`, and
    the game time it has run (`elapsed`). A VALUE (native App layer Stage
    4d Task 5; our design): WarpEngineSubsystem._dewarp_drive's row holds
    its 16 doubles (start, end, the rotation's nine entries row-major,
    elapsed) and every read is a fresh, read-only _DewarpDrive of them
    (fresh TGPoint3 / TGMatrix3 inside: editing one changes nothing). The
    native warp-state step advances `elapsed` in the row."""
    __slots__ = ("start", "end", "rotation", "elapsed")

    def __init__(self, start, end, rotation, elapsed=0.0):
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        object.__setattr__(self, "rotation", rotation)
        object.__setattr__(self, "elapsed", elapsed)

    def __setattr__(self, name, value):
        raise AttributeError("a _DewarpDrive is read-only: write the "
                             "subsystem's _dewarp_drive whole")

    @staticmethod
    def encode(drive) -> tuple:
        """Its 16 numbers, the row's layout (OwnedOptView's encode)."""
        a, b = drive.start, drive.end
        return ((a.x, a.y, a.z, b.x, b.y, b.z)
                + tuple(drive.rotation.as_tuple()) + (drive.elapsed,))

    @classmethod
    def view(cls, t) -> "_DewarpDrive":
        """A fresh read-only slide of the row's 16 floats."""
        rot = TGMatrix3()
        rot.set_from_tuple(t[6:15])
        return cls(TGPoint3(t[0], t[1], t[2]), TGPoint3(t[3], t[4], t[5]),
                   rot, t[15])


class WarpEngineSubsystem(PoweredSubsystem):
    # Warp-state constants from sdk/.../App.py:6700-6707.
    # SDK consumers: WarpSequence.py, mission scripts checking warp transitions.
    # The collision step's twin of warp_state.is_ship_warping reads it.
    # OWNED by the row with the transition, the slide and the placement
    # (native App layer Stage 4d Task 5, spec 2026-11-16 section 2.5; our
    # design): the native warp-state step (warp_in_step.h) writes them, no
    # write-back. `_warp_state` an int; `_transition_remaining` None, a
    # float or absent (OwnedOptFloat); `_dewarp_drive` None or a fresh
    # read-only _DewarpDrive per read (OwnedOptView); `_placement` the
    # PlacementObject (an Object ref; unset reads None). The warp_active
    # roster admits a ship whose warp engine has a slide or a transition.
    _warp_state = native_combat.OwnedScalar(int)
    _transition_remaining = native_combat.OwnedOptFloat()
    _dewarp_drive = native_combat.OwnedOptView(16, _DewarpDrive.encode,
                                               _DewarpDrive.view)
    # An OwnedRef keeps the PlacementObject a Python write gave it alive in
    # `_placement_keep` (liveness only, never read). The native warp-state
    # step's end clears the row (-1) but not that copy: the placement lives
    # on until the next Python write of _placement or the subsystem's end
    # (bounded; native_combat.OwnedRef).
    _placement = native_combat.OwnedRef("Object")

    WES_NOT_WARPING       = 0
    WES_WARP_INITIATED    = 1
    WES_WARP_BEGINNING    = 2
    WES_WARP_ENDING       = 3
    WES_WARPING           = 4
    WES_DEWARP_INITIATED  = 5
    WES_DEWARP_BEGINNING  = 6
    WES_DEWARP_ENDING     = 7

    # The inbound half of the FSM. Only these states carry a completion
    # deadline: the SDK fires TransitionToState(WES_DEWARP_*) and expects the
    # engine to run the dewarp out (Actions/EffectScriptActions.py:226) — with
    # no completion the ship is stranded mid-warp forever.
    DEWARP_STATES = frozenset(
        (WES_DEWARP_INITIATED, WES_DEWARP_BEGINNING, WES_DEWARP_ENDING))

    # Used when a script transitions to a dewarp state without ever setting a
    # warp effect time (GetWarpEffectTime() == 0.0).
    DEFAULT_DEWARP_SECONDS = 2.0

    # Warp-in slide length (warp-in spec 6.1, "Timing"): 2.0 s from
    # TransitionToState(WES_DEWARP_INITIATED) -- BC's fixed stage length,
    # independent of any warp effect time set on the engine.
    DEWARP_DRIVE_SECONDS = DEFAULT_DEWARP_SECONDS

    # 120 ticks of 1/60 sum to 2.0 - 2e-15: without this slack a 2.0 s span
    # would land one tick late. Shared by the drive and the state transition
    # so a ship stops warping on the same tick it lands.
    _LAND_EPSILON = 1e-9

    def __init__(self, name: str = ""):
        super().__init__(name)
        # Powered from spawn (ON, the slider at 100%), like
        # ImpulseEngineSubsystem -- see the comment there (SDK engines-off
        # gates false-positive on the weapons default). The rest of the warp
        # engine's state is travel's (Task 15).
        _host_mod.subsystem_init(self, _INIT_WARP)
        self._warp_sequence = None
        self._warp_effect_time = 0.0
        self._warp_state = self.WES_NOT_WARPING
        # Seconds left on an engine-driven dewarp transition; None when no
        # transition is pending. See TransitionToState / tick_transition.
        self._transition_remaining = None
        # Active warp-in slide, or None. See _begin_dewarp_drive.
        self._dewarp_drive = None

    def SetPlacement(self, placement) -> None:
        """The PlacementObject this ship arrives at (warp-in spec 6.1)."""
        self._placement = placement

    def GetPlacement(self):
        # Unset reads None (the row's -1; with no row the attribute is
        # absent until SetPlacement).
        return getattr(self, "_placement", None)

    def GetWarpExitLocation(self):
        """Where an arriving ship starts its slide: the placement's location,
        pulled back along the placement's forward (GetCol(1)) by
        slide_radii x the ship's radius. With no placement, the ship itself."""
        from engine.appc import warp_in_dials, warp_state
        ship = self.GetParentShip()
        placement = self.GetPlacement()
        if placement is None:
            return ship.GetWorldLocation()
        loc = placement.GetWorldLocation()
        fwd = placement.GetWorldRotation().GetCol(1)
        d = warp_in_dials.get("slide_radii") * warp_state.warp_in_radius(ship)
        from engine.appc.math import TGPoint3
        return TGPoint3(loc.x - fwd.x * d, loc.y - fwd.y * d, loc.z - fwd.z * d)

    def GetWarpExitRotation(self):
        placement = self.GetPlacement()
        if placement is None:
            return self.GetParentShip().GetWorldRotation()
        return placement.GetWorldRotation()

    def GetWarpSequence(self):
        return self._warp_sequence

    def SetWarpSequence(self, seq) -> None:
        self._warp_sequence = seq
        # Conditions/ConditionWarpingToSet.py:69 (SequenceSet) casts
        # GetDestination() to WarpEngineSubsystem and re-reads
        # GetWarpSequence() off it — the event carries no payload, it is a
        # "something changed, go re-check" ping, so it is posted unguarded.
        # Without this the condition only ever evaluated at construction:
        # correct, but never timely.  See docs/reference/engine/event-emitter-gaps.md #12.
        import App
        evt = App.TGEvent_Create()
        evt.SetEventType(App.ET_SET_WARP_SEQUENCE)
        evt.SetSource(self)
        evt.SetDestination(self)
        App.g_kEventManager.AddEvent(evt)

    def GetWarpEffectTime(self) -> float:
        return self._warp_effect_time

    def SetWarpEffectTime(self, t: float) -> None:
        self._warp_effect_time = float(t)

    def GetWarpState(self) -> int:
        return self._warp_state

    def SetWarpState(self, state) -> None:
        """SDK setter — sets the state outright, with no transition. Clearing
        to WES_NOT_WARPING cancels any pending dewarp completion."""
        self._warp_state = int(state)
        if self._warp_state == self.WES_NOT_WARPING:
            self._transition_remaining = None

    def TransitionToState(self, state) -> None:
        """SDK `WarpEngineSubsystem_TransitionToState` (App.py:6747): enter a
        state that the ENGINE then runs to completion. The SDK's NPC warp-in
        (Actions/EffectScriptActions.py:225-226) sets WES_WARPING and then
        transitions to WES_DEWARP_INITIATED, and never touches the state
        again — so a dewarp transition must land back on WES_NOT_WARPING by
        itself, or the ship stays 'warping' for the rest of the mission."""
        self._warp_state = int(state)
        if self._warp_state in self.DEWARP_STATES:
            t = self.GetWarpEffectTime()
            self._transition_remaining = t if t > 0.0 else self.DEFAULT_DEWARP_SECONDS
        else:
            self._transition_remaining = None
        # Warp-in slide (spec 6.1): only DEWARP_INITIATED starts it, and only
        # with a placement. The SDK sequence's later SetWarpStage calls
        # (DEWARP_ENDING at +1.5 s, NOT_WARPING at +3.0 s) leave it alone.
        if (self._warp_state == self.WES_DEWARP_INITIATED
                and self._dewarp_drive is None
                and self.GetPlacement() is not None):
            self._begin_dewarp_drive()

    # -- Warp-in dewarp drive (warp-in spec 6.1) ----------------------------
    #
    # While driving, the ship's position is lerped (smoothstep) from its warp
    # exit point onto the placement over DEWARP_DRIVE_SECONDS of game time,
    # velocity and spin held at zero and heading held at the placement's. Its
    # motion integrator skips it (warp_state.is_arriving) and its weapons are
    # held silent (weapon_subsystems._dewarp_blocks_fire). Our rule, not
    # recovered BC behaviour: the reference is silent on the slide.

    def is_dewarp_driving(self) -> bool:
        return self._dewarp_drive is not None

    def _begin_dewarp_drive(self) -> None:
        ship = self.GetParentShip()
        if ship is None:
            return
        placement = self.GetPlacement()
        self._dewarp_drive = _DewarpDrive(
            self.GetWarpExitLocation(), placement.GetWorldLocation(),
            placement.GetWorldRotation())
        # K1 reads the slide (FireDumb's hold) from the ship's row.
        native_combat.push_arriving(ship)
        self._hold_ship(ship, self._dewarp_drive.start)
        self._stop_ship_weapons(ship)

    def _hold_ship(self, ship, pos) -> None:
        ship.SetTranslate(pos)
        ship.SetMatrixRotation(self._dewarp_drive.rotation)
        zero = TGPoint3(0.0, 0.0, 0.0)
        ship._publish_velocity(zero)
        ship.SetAngularVelocity(zero)
        ship._current_speed = 0.0
        ship._current_angular_velocity = TGPoint3(0.0, 0.0, 0.0)

    @staticmethod
    def _stop_ship_weapons(ship) -> None:
        """Stop every weapon system already firing when the slide starts --
        the fire gate only blocks NEW fire, and the fire control walk keeps
        firing a latched target (same reasoning as CloakingSubsystem._stop_weapons).
        StopFiring on the system clears the latch and stops each bank."""
        for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                       "GetTorpedoSystem", "GetTractorBeamSystem"):
            try:
                fn = getattr(ship, getter, None)
                system = fn() if callable(fn) else None
                if system is not None and implements(system, "StopFiring"):
                    system.StopFiring()
            except Exception as _e:
                dev_mode.log_swallowed("dewarp weapons stop", _e)

    def _end_dewarp_drive(self) -> None:
        self._dewarp_drive = None
        self._placement = None
        native_combat.push_arriving(self.GetParentShip())

    def step_dewarp_drive(self, dt: float) -> None:
        """Advance the warp-in slide by `dt` seconds of game time; on landing
        snap exactly onto the placement and clear it. A dead / dying / setless
        ship is released without being moved. The body is native
        (warp_in_step.h dewarp_drive_step; native App layer Stage 4d Task 5,
        frozen Python copy tests/helpers/cloak_warp_oracle.py); the stage,
        engine.appc.warp_state.tick_warp_states, runs it with the
        transition for every candidate ship."""
        from engine.appc import native_motion
        native_motion.warp_sub_step(self, dt, 0)

    def tick_transition(self, dt: float) -> None:
        """Advance a pending dewarp transition; land on WES_NOT_WARPING when it
        expires. Native, as step_dewarp_drive (warp_in_step.h
        transition_step)."""
        from engine.appc import native_motion
        native_motion.warp_sub_step(self, dt, 1)

    def IsWarping(self) -> bool:
        """True for every state other than WES_NOT_WARPING — the same test BC's
        own scripts make (WarpSequence.py:638, HelmMenuHandlers.py:2465)."""
        return self._warp_state != self.WES_NOT_WARPING


# R5's stock identity for the native radiation driver (native App layer
# Stage 4d Task 2; our design): WarpEngineSubsystem's own IsWarping, captured
# at import; native_combat._warp_stock.
_STOCK_IS_WARPING = WarpEngineSubsystem.__dict__["IsWarping"]

# R5's stock identities for the native warp-state step (native App layer
# Stage 4d Task 5; our design): the members its port stands in for, as
# WarpEngineSubsystem resolves them at import (GetParentShip and
# _climb_to_ship are ShipSubsystem's), and the class constants it reads,
# by type and value; native_combat._warp_in_kind compares a class's
# against them, so an override, or a patch made before the class's first
# mirror row registers, is refused. The verdict is cached per type at that
# registration (until native_combat.reset): a patch made AFTER it is
# ignored, the stock body keeps running natively (our design; the nebula,
# radiation and cloak stages share the limit).
_STOCK_WARP_IN = tuple(
    (name, getattr(WarpEngineSubsystem, name))
    for name in ("step_dewarp_drive", "tick_transition", "_hold_ship",
                 "_end_dewarp_drive", "GetParentShip", "_climb_to_ship"))
_STOCK_WARP_IN_CONSTANTS = tuple(
    (name, getattr(WarpEngineSubsystem, name))
    for name in ("DEWARP_DRIVE_SECONDS", "_LAND_EPSILON", "WES_NOT_WARPING"))


class ShieldSubsystem(PoweredSubsystem):
    """Six-face shield generator.

    Faces indexed by ShieldProperty.FRONT_SHIELDS..RIGHT_SHIELDS (0..5).
    SetMaxShields seeds current to that max when current was 0 — mirrors
    HullSubsystem.SetMaxCondition so freshly-loaded ships start fully shielded.
    """
    FRONT_SHIELDS  = 0
    REAR_SHIELDS   = 1
    TOP_SHIELDS    = 2
    BOTTOM_SHIELDS = 3
    LEFT_SHIELDS   = 4
    RIGHT_SHIELDS  = 5
    NUM_SHIELDS    = 6

    # The record (C methods, methods/subsystem.def): the face limits, the
    # face charges, the regen rates, the ramp and the cadence carry, which
    # the native shield piece (subsystem_step.h THE SHIELD PIECE) and the
    # native hit write; the record re-derives has_shields (HasShields'
    # expression) on every write of a face limit. The seven watchers are
    # adopted (so each value and check they take reaches the row; their
    # values live in the row), Python-object slots handed to SDK consumers.
    _shield_watchers = native_combat.ShieldWatchersField()

    def __init__(self, name: str = ""):
        super().__init__(name)
        # The generator's record: ON (BC's PoweredSubsystem constructor sets
        # m_isOn = 1, and its damage path never reads the flag: ShipClass::
        # TestHit gates on the facing's charge fraction (> 0.1); defaulting
        # off meant every ship spawned at GREEN absorbed nothing until
        # something called SetAlertLevel), six faces of limit, charge and
        # regen 0, the ramp unset (None: no charge tick yet -- BC refreshes
        # the fraction the absorption ramp reads on the charge tick,
        # ShieldFacingDamage.md §7.2) and the 0.5 s cadence's carry 0.
        _host_mod.subsystem_init(self, _INIT_SHIELD)
        # FloatRangeWatchers handed to SDK consumers. Indices 0..5 are the
        # per-face watchers (Conditions/ConditionSingleShieldBelow.py:110,
        # GetShieldWatcher(side)), each watching its face FRACTION
        # (current / max). Index 6 (NUM_SHIELDS) is BC's COMBINED/overall
        # shields watcher (Bridge/Characters/Brex.py:107 GetShieldWatcher(6)),
        # watching GetShieldPercentage(). All driven from SetCurrentShields
        # and the native shield piece.
        self._shield_watchers: list = [
            FloatRangeWatcher() for _ in range(self.NUM_SHIELDS + 1)
        ]

    # ── TurnOff / TurnOn (PoweredSubsystem's C methods) ─────────────────────
    # Powering the generator down and back up PRESERVES every face's charge.
    #
    # These two overrides used to drain every face to zero on TurnOff and snap
    # every face to max on TurnOn, both claiming to "mirror BC". Since
    # ShipClass.SetAlertLevel calls them on every transition, that made
    # green -> yellow a free, instant, unlimited shield recharge. Confirmed in
    # play 2026-08-19.
    #
    # BC does the opposite: SaveToStream (0x56AB60) persists m_curShields[i]
    # per facing through a power-down, so the charge survives. The off-state is
    # expressed by short-circuiting the QUERIES — see GetSingleShieldPercentage
    # — rather than by destroying the state.
    #
    # Regen is NOT gated on IsOn (stbc-oracle bible §5.3 S5; the native
    # shield piece, subsystem_step.h THE SHIELD PIECE): a powered-down
    # generator keeps regenerating the charge it is preserving.


    # ── The per-tick regen is NATIVE ONLY (phase 6 Task 8) ──────────────
    # native/src/combat/include/dauntless/combat/subsystem_step.h THE SHIELD
    # PIECE is the one implementation (the Python Update was deleted). What
    # it does, and the evidence for it:
    # * BC's 0.5 s charge cadence: ShieldClass's tick (0x0056A230, vtable
    #   slot 25) accumulates elapsed time into +0x154 and does the per-face
    #   charge work once the accumulator reaches 0.5 (0x008E529C), resetting
    #   it unconditionally (stbc-reference spec/ShieldFacingDamage.md §6.1);
    #   the rate is per second against the accumulated dt.
    # * The charge tick refreshes `_ramp_fraction` (ApplyDamage's fraction).
    # * Disabled or destroyed (_is_offline): every face drops to zero and
    #   stays there until repaired (stbc-oracle bible §5.3 S6).
    # * No alert-level, IsOn or power-setting gate on regen (bible §5.3 S5:
    #   9.2-9.5/s at red, yellow and green alike, and at 50 % power).
    # * Each face watcher is fed its fraction, then the combined watcher
    #   (Conditions/ConditionSingleShieldBelow.py's crossings).


_c_getters.install(ShieldSubsystem)


class PowerSubsystem(ShipSubsystem):
    """Power plant — drives the ship's energy budget.

    Inherits ShipSubsystem (not PoweredSubsystem) to match SDK
    App.py:5710 where PowerSubsystem inherits ShipSubsystem directly.
    It generates power rather than consuming it.

    Three pools mirror Appc (App.py:5739-5754):

    * **available** — per-interval conduit-budget sum (budget-at-interval-start),
      refilled each tick.  Consumers draw against conduit counters.
    * **main battery** — capped reserve (PowerProperty.MainBatteryLimit)
      that absorbs surplus and surrenders it when available runs out.
    * **backup battery** — emergency reserve drained only via
      StealPowerFromReserve (backup-only path).

    StealPower / StealPowerFromReserve are SDK API surface for direct
    reservoir drains (main-only / backup-only, return amount taken, float
    0.0 falsy).  Engine has no callers — SDK scripts and tests only.
    """
    # The pools, the conduit currents, the interval clock, the dispensed and
    # wanted totals and the breach guard are the plant's record (C methods,
    # methods/subsystem.def), which the native power piece (subsystem_step.h
    # THE POWER PIECE) writes. The two watchers are adopted, pushing the
    # plant's watcher state (native_combat); their values live in the row.
    _main_battery_watcher = native_combat.PowerWatcherField(0)
    _backup_battery_watcher = native_combat.PowerWatcherField(1)

    def __init__(self, name: str = ""):
        super().__init__(name)
        # Every pool and current 0, the breach guard (it fires exactly once
        # when the reactor is destroyed) clear. TODO(save): persist the
        # breach guard -- reload mid-breach re-arms on a dying ship.
        _host_mod.subsystem_init(self, _INIT_POWER)
        # FloatRangeWatchers handed to Conditions/ConditionPowerBelow.py:44-46;
        # each watches its battery FRACTION (power / limit), driven from Update.
        self._main_battery_watcher = FloatRangeWatcher()
        self._backup_battery_watcher = FloatRangeWatcher()


    # Two views of conduit capacity (q10; the C methods):
    #   * The RATED view is the physical throughput the EPS conduit
    #     can carry per second: authored capacity, main health-scaled. The
    #     per-interval budget tick uses THIS so the seeded budget is
    #     min(battery, rated*condPct*elapsed) — the battery clamp lives in the
    #     tick's min, not double-applied here.
    #   * The SDK-facing getters (GetMainConduitCapacity /
    #     GetBackupConduitCapacity) additionally clamp by the remaining battery
    #     charge so SDK AdjustPower / IsPowerDraining / PowerDisplay.Update see
    #     the deliverable capacity shrink as a battery runs dry — this is what
    #     drove the original's observed impulse/warp/sensor throttle at ~1% main
    #     (q10 s38->s39).


    # ── Per-tick flow (native: THE POWER PIECE, below) ───────────────────
    # The interval the native piece reads (pushed as the POWER_INTERVAL
    # global). Between intervals the conduit budgets are unchanged; the
    # watcher fractions are updated every tick so the FloatRangeWatcher fires
    # promptly on StealPower drains between ticks.

    POWER_INTERVAL: float = 1.0   # seconds of game time; BC constant 0x892E20


    def _trigger_breach(self) -> None:
        """Called once when the reactor is destroyed (Task 5 — manual p.16:
        "Reaching 0% causes a warp-core breach and destroys the ship").

        Gate parity with objects.py:_route_zero_crossing: only a TARGETABLE
        power plant may breach.  Inert objects (asteroids) carry a hidden,
        non-targetable Power Plant (SetTargetable(0)); when the death cascade
        zeroes it, it must NOT throw a warp-core explosion with its unique VFX
        (shockwave + wound).  ``_breach_fired`` is still set so we do not
        re-evaluate every tick — the plant is marked "handled" even though
        no breach is emitted.

        Targetable path only: the plant's crossing goes to the one death
        path (controller ruling R9), a ZERO_CROSS checked at the tick
        boundary (engine/appc/death_check.py). There, unless the ship is
        invincible by then:

        * warp_core_breach.arm(ship) — queues the breach VFX (shockwave ring +
          hull wound records), spawned on the next warp_core_breach.advance() (driven
          by the game loop). It deals no damage; the source ship's collateral
          comes from its faithful splash (splash_damage, via ship_death.begin).
        * ship_death.begin(ship) — starts the source ship's own death sequence
          (which also queues its splash damage), unless the ship is already
          dying or dead (e.g. the hull-zero cascade already began it).

        Raise-safe: a missing parent ship or import error must never crash
        the power tick."""
        try:
            from engine.appc.objects import _is_targetable
            if not _is_targetable(self):
                return
            ship = self.GetParentShip()
            if ship is None:
                return
            # The one death path (R9): the plant's crossing, checked at the
            # tick boundary like a write's (death_check.note_breach), which
            # re-reads invincibility there (rulings M1, M5, R5). The plant
            # stays handled (_breach_fired): making the ship vulnerable later
            # kills nothing retroactively (R4).
            from engine.appc import death_check
            death_check.note_breach(ship, self)
        except Exception as _e:
            import engine.dev_mode as dev_mode
            dev_mode.log_swallowed("warp core breach trigger", _e)

    # ── The plant's tick is NATIVE ONLY (phase 6 Task 8) ────────────────
    # subsystem_step.h THE POWER PIECE is the one implementation of the
    # plant's Update and its consumer pump (the Python Update, _update_flow,
    # _pump_consumers, _draw and each consumer's _update_power were
    # deleted). BC's 1 s interval (FUN_005636D0 / 0x892E20): elapsed time
    # accumulates; at POWER_INTERVAL the clock RESETS to 0, the reactor (if
    # not offline) fills main, spills to backup, discards the rest, and the
    # conduit budgets are recomputed UNCONDITIONALLY from the RATED
    # capacities (docs/reference/gameplay/ship-subsystems.md:122-127). The
    # pump runs every tick in attach order (BC draw priority); the battery
    # watchers are fed each tick (Conditions/ConditionPowerBelow.py). A
    # destroyed plant latches _breach_fired and runs _trigger_breach once.


_c_getters.install(PowerSubsystem)


class _RepairQueueField(native_combat.OwnedRefList):
    """A repair bay's queue (``RepairSubsystem._queue``), owned by the row
    (Stage 7b Task 4; our design): an ordered list of subsystems that reads
    a TUPLE, so every writer assigns the whole queue -- the bay's own (add,
    completion, the priority toggle) and a caller's (``repair_ship_fully``'s
    clear, a test's). Each write also keeps every subsystem's
    ``_in_repair_queue`` true exactly while it is a member (ruling I3; the
    list subclass that did this before 7b went with the in-place edits):
    the members that left are unmarked, the ones that arrived marked. A
    member that is not a subsystem is carried unmarked. Off the main thread
    the old queue is read through the read-your-writes overlay and the
    marks are queued with the write. Registration's push and forget_rows'
    hand back mark nothing (the marks already agree)."""

    def __set__(self, obj, value) -> None:
        new = list(self._validate(value))
        try:
            old = self.__get__(obj)
        except AttributeError:
            old = ()                    # construction: never written yet
        self._store(obj, new)
        for sub in old:
            if not any(s is sub for s in new):
                _mark_queued(sub, False)
        for sub in new:
            if not any(s is sub for s in old):
                _mark_queued(sub, True)


def _mark_queued(sub, queued: bool) -> None:
    if isinstance(sub, ShipSubsystem):
        sub._in_repair_queue = queued


def _notify_key(sub):
    """A queued subsystem's key in its bay's ``_cannot_complete_notified``:
    its mirror handle (``handle_of``), which the native repair piece keys the
    set by too (subsystem_step.h THE REPAIR PIECE), else -- an object the
    mirror has no row for -- its id(). A member whose row is dropped (or
    forgotten) changes key to its id(), so it can be told
    ET_REPAIR_CANNOT_BE_COMPLETED once more (accepted: rare, and both
    stages do the same)."""
    h = _host_mod.handle_of(sub)
    return id(sub) if h is None else h


class RepairSubsystem(PoweredSubsystem):
    """Engineering / damage-control subsystem — the per-ship repair queue.

    SDK surface (App.py:6639-6662): AddSubsystem, AddToRepairList,
    IsBeingRepaired, plus the inherited ShipSubsystem/PoweredSubsystem
    methods. Queue semantics + tick formula are RE-verified
    (docs/reference/gameplay/ship-subsystems.md §Repair):
    duplicates rejected, destroyed (condition<=0) rejected, undamaged
    rejected; the first NumRepairTeams entries that are not destroyed are
    "being repaired".
    """

    # Owned by the row for the native repair piece (subsystem_step.h THE
    # REPAIR PIECE): the queue's order and membership (Stage 7b; every
    # writer assigns the whole queue, _RepairQueueField). The notified set
    # is owned by the C++ row (native App layer Stage 3a; our design): the
    # native piece writes it, Python reads a frozenset of handles back.
    _queue = _RepairQueueField("Subsystem")
    _cannot_complete_notified = native_combat.OwnedNotifiedSet()

    def __init__(self, name: str = ""):
        super().__init__(name)
        # RE layout: +0x9C (isOn) inits to 1 — the bay ticks and draws
        # power without ever being switched on.
        _host_mod.subsystem_init(self, _INIT_REPAIR)
        # Ordered repair queue (head = active): subsystem refs, read as a
        # tuple; each write keeps every member's _in_repair_queue
        # (_RepairQueueField); identity comparisons throughout (TGObject
        # __eq__ is not trusted).
        self._queue = ()
        # _notify_key(sub) of each member already notified
        # ET_REPAIR_CANNOT_BE_COMPLETED (destroyed-while-queued fires once,
        # not per tick): its mirror handle.
        self._cannot_complete_notified: set = set()
        # ET_REPAIR_INCREASE_PRIORITY posted with destination=this bay
        # (EngRepairPane click) routes to the toggle via the instance-
        # handler chain. Lazy-guarded: during App's own import the constant
        # isn't there yet; runtime construction always has App loaded.
        try:
            import App
            self.AddPythonFuncHandlerForInstance(
                App.ET_REPAIR_INCREASE_PRIORITY,
                "engine.appc.subsystems.HandleRepairPriorityEvent")
        except Exception as _e:
            dev_mode.log_swallowed("repair priority handler registration", _e)

    # GetMaxRepairPoints / GetNumRepairTeams (the RepairSubsystemProperty's
    # values) are C methods (methods/subsystem.def). The queue below is the
    # repair queue's (Task 10).

    # ── Queue ───────────────────────────────────────────────────────────────
    def AddToRepairList(self, sub) -> int:
        """Queue a damaged subsystem for repair. Returns 1 on add, 0 on
        reject (None / duplicate / destroyed / undamaged) — mirrors stock
        AddSubsystem which walks the list before insertion and explicitly
        checks condition > 0."""
        if sub is None or sub is True or sub is False:
            return 0
        if not hasattr(sub, "GetCondition"):
            return 0
        queue = tuple(self._queue)    # a list row-less
        if any(s is sub for s in queue):
            return 0
        cond = sub.GetCondition()
        if cond <= 0.0:
            return 0
        if cond >= sub.GetMaxCondition():
            return 0
        self._queue = queue + (sub,)
        self._fire_repair_event("ET_ADD_TO_REPAIR_LIST", sub, dest=self)
        return 1

    # SDK exposes both spellings for the same insert (App.py:6660-6661).
    AddSubsystem = AddToRepairList

    def _worked(self) -> list:
        """The items holding a team: the first NumRepairTeams queued items
        that are not destroyed. A destroyed item holds no team and does not
        slow the others (Mark, 2026-10-23); it stays queued, skipped. The
        repair pane draws its REPAIR list the same way."""
        live = [s for s in self._queue if s.GetCondition() > 0.0]
        return live[:self.GetNumRepairTeams()]

    def IsBeingRepaired(self, sub) -> int:
        """True iff sub holds a repair team (see _worked)."""
        return 1 if any(s is sub for s in self._worked()) else 0

    # ── The repair tick is NATIVE ONLY (phase 6 Task 8) ─────────────────
    # subsystem_step.h THE REPAIR PIECE is the one implementation
    # (ship-subsystems.md §Repair; stbc-oracle bible §16, R1-R5 within 3 %):
    #     raw     = MaxRepairPoints * bayConditionPct * dt
    #     perItem = raw / min(liveQueueCount, NumRepairTeams)
    #     gain_i  = perItem / target_i.RepairComplexity
    # Destroyed entries stay queued, fire ET_REPAIR_CANNOT_BE_COMPLETED
    # once, hold no team and are left out of the divisor; completion
    # removes the entry and fires ET_REPAIR_COMPLETED. No power-efficiency
    # term (Mark, 2026-10-23; a starved reactor is unmeasured, bible R6).


    # ── Event emission ──────────────────────────────────────────────────────
    def _fire_repair_event(self, event_attr: str, sub, dest=None) -> None:
        """TGObjPtrEvent with source=sub AND objptr=sub: the SDK
        RepairCompleted handler dereferences BOTH GetSource() and
        GetObjPtr() (EngineerCharacterHandlers.py:294-336). dest defaults
        to the owning ship (player filtering)."""
        try:
            import App
            if dest is None:
                ship = self._owning_ship()
                dest = ship if ship is not None else self
            evt = App.TGObjPtrEvent_Create()
            evt.SetEventType(getattr(App, event_attr))
            evt.SetSource(sub)
            evt.SetObjPtr(sub)
            evt.SetDestination(dest)
            App.g_kEventManager.AddEvent(evt)
        except Exception as _e:
            dev_mode.log_swallowed("repair event broadcast", _e)

    def HandleIncreasePriority(self, sub) -> None:
        """Stock's binary toggle (FUN_00565B50), NOT move-up-one: an entry
        within the first NumRepairTeams nodes (actively repaired) demotes
        to tail; a waiting entry promotes to head; unqueued is a no-op."""
        queue = tuple(self._queue)    # a list row-less
        idx = next((i for i, s in enumerate(queue) if s is sub), None)
        if idx is None:
            return
        active = self.IsBeingRepaired(sub)
        rest = queue[:idx] + queue[idx + 1:]
        self._queue = rest + (sub,) if active else (sub,) + rest

    def _discard(self, sub) -> None:
        """Remove `sub` from the queue by identity, if queued (the native
        piece's REPAIR_DONE delivery)."""
        queue = tuple(self._queue)    # a list row-less
        for i, s in enumerate(queue):
            if s is sub:
                self._queue = queue[:i] + queue[i + 1:]
                return


_c_getters.install(RepairSubsystem)


# Default cloak/decloak transition length in seconds.  W5.T2 will overwrite
# the per-instance ``_transition_duration`` from the CloakingSubsystemProperty
# (CloakStrength); this module constant is the fallback for tests and ships
# built without the hardpoint property flow.
CLOAK_TRANSITION_DURATION: float = 4.5


class CloakingSubsystem(PoweredSubsystem):
    """Cloaking device — the four-state cloak/decloak transition machine.

    Driven entirely through the method surface the SDK CloakShip preprocessor
    relies on (sdk/Build/scripts/AI/Preprocessors.py:2068, CheckCloak; also the
    FedAttack / NonFedAttack / CloakAttack doctrines and the CloakShip
    preprocessor):

        pCloak = pOurShip.GetCloakingSubsystem()
        if self.bCloakOn:
            if (not pCloak.IsCloaked()) and (not pCloak.IsCloaking()):
                pCloak.StartCloaking()
        else:
            if pCloak.IsCloaked():
                pCloak.StopCloaking()

    States:

    * ``CLOAK_DECLOAKED``  — fully visible (initial state).
    * ``CLOAK_CLOAKING``   — fading out; transition in progress.
    * ``CLOAK_CLOAKED``    — fully invisible.
    * ``CLOAK_DECLOAKING`` — fading back in; transition in progress.

    The transition timer (``_transition_elapsed``) is advanced by the native
    subsystem stage (subsystem_step.h THE CLOAK PIECE, walked from the game
    loop's subsystem update pass, after the shield and power pieces).  On
    crossing
    ``_transition_duration`` the machine snaps to CLOAKED / DECLOAKED and
    broadcasts the matching completion event (ET_CLOAK_COMPLETED /
    ET_DECLOAK_COMPLETED) via ``App.g_kEventManager`` — the same emission path
    used by ship_death._broadcast_destroyed.

    A disabled / destroyed cloaking device (PoweredSubsystem.IsDisabled() /
    IsDestroyed()) cannot hold or finish a cloak: while disabled it is forced
    back toward DECLOAKED rather than completing a pending cloak.  Logic only —
    the renderer hologram/fade VFX is out of scope for this task.
    """

    CLOAK_DECLOAKED  = 0
    CLOAK_CLOAKING   = 1
    CLOAK_CLOAKED    = 2
    CLOAK_DECLOAKING = 3

    # The state, its transition clock and length and the power pump's
    # reserve snapshot are the cloak's record (C methods, methods/
    # subsystem.def), which the native cloak piece (subsystem_step.h THE
    # CLOAK PIECE) writes.

    # Cloak runs off the backup grid only — it is locked off the main conduit
    # so cloaking never starves the ship's other systems of main-battery power
    # (docs/reference/gameplay/ship-subsystems.md:185).
    POWER_MODE = native_combat.OwnedClassDefault(int, PSM_BACKUP_ONLY)

    # Power starvation: the cloak runs off the BACKUP battery; when that reserve
    # is exhausted the device can no longer hold the cloak (ship-subsystems.md:
    # 187-189). Gate on the reserve LEVEL, not instantaneous conduit efficiency:
    # efficiency (received/wanted) legitimately dips to 0 whenever the per-second
    # backup-conduit budget is momentarily spent — and for the whole first-second
    # warm-up — which would spuriously force-decloak a ship whose reserve is
    # nearly full (the 2026-07-07 "cloak then immediately decloak" bug). Threshold
    # 0.0 = strictly dry; tune from live play.
    MIN_RESERVE_TO_HOLD_CLOAK = 0.0

    # Reserve drain while cloaked (pw/s), drawn DIRECTLY from the backup battery
    # via StealPowerFromReserve — bypassing the backup-conduit throttle so a
    # sustained cloak genuinely depletes the reserve. Tunable here (no hardpoint
    # edit). Biased to the crossover: a healthy reactor out-refills this and
    # sustains cloak; a damaged one falls behind and the reserve empties, tripping
    # the MIN_RESERVE_TO_HOLD_CLOAK guard. Mark tunes by eye.
    CLOAK_RESERVE_DRAIN_PER_SECOND = native_combat.OwnedClassDefault(
        float, 1000.0)
    def __init__(self, name: str = ""):
        super().__init__(name)
        # DECLOAKED, the clock 0, the transition length the module's
        # CLOAK_TRANSITION_DURATION (per instance: SetupProperties scales it
        # by CloakStrength), and the backup-battery level the native pump
        # (THE POWER PIECE) snapshots each frame inf until the first pump,
        # so a cold-started cloak is never decloaked before its reserve has
        # been sampled (the starvation guard keys on true reserve depletion,
        # not per-frame conduit efficiency).
        _host_mod.subsystem_init(self, _INIT_CLOAK)

    # ── Intent (StartCloaking / StopCloaking / InstantCloak /
    # InstantDecloak are C methods; their side effects stay here, Task 10's
    # deliveries) ───────────────────────────────────────────────────────────


    def _cloak_begin_effects(self) -> None:
        """StartCloaking's side effects, after its state change: the dev log,
        ET_CLOAK_BEGINNING, the SFX and the weapon stop. Also the delivery of
        the native defensive-cloak step's CLOAK_BEGIN (effect_queue; native
        App layer Stage 4d Task 3), whose state change the step made."""
        self._cloak_dev_log("cloaking")
        self._fire("ET_CLOAK_BEGINNING")
        self._play_cloak_sfx("Cloak")
        # NOTE: cloaking no longer zeroes the shields. BC drops shields on cloak,
        # but a cloaked ship is untargetable so the drop had no combat effect —
        # and it left ships DEFENCELESS on decloak (shields back at zero). Shields
        # now keep their charge and recharge while hidden (see ShieldSubsystem.
        # Update's cloak-regen branch); a decloaking ship comes back protected.
        self._stop_weapons()


    def _decloak_begin_effects(self) -> None:
        """StopCloaking's side effects, after its state change: the dev log,
        ET_DECLOAK_BEGINNING and the SFX. Also the delivery of the native
        defensive-cloak step's DECLOAK_BEGIN (as _cloak_begin_effects)."""
        self._cloak_dev_log("decloaking")
        self._fire("ET_DECLOAK_BEGINNING")
        self._play_cloak_sfx("Uncloak")


    # ── State predicates (read by CloakShip.CheckCloak + doctrines): the
    # C methods IsCloaked / IsCloaking / IsDecloaking / IsTryingToCloak /
    # GetTransitionFraction ────────────────────────────────────────────────

    def _wants_power(self) -> bool:
        """The cloak draws power only while the ship is trying to stay hidden
        (CLOAKING or CLOAKED) — NOT on the PoweredSubsystem on/off flag.  BC
        drains the cloak for the whole duration the device is engaged (warbird
        authors 1000 power/sec).  This replaces the old PowerSubsystem.
        _compute_idle_drain cloak special-case."""
        return bool(self.IsTryingToCloak())


    # ── Forced decloak: _force_decloak is a C method (an EXTENSION) ─────────

    def _fire(self, event_attr: str) -> None:
        """Every cloak event (BEGINNING / COMPLETED, both ways, from Python
        or from the native piece's queued CLOAK_DONE / DECLOAK) posts through
        here, including the two that flip IsCloaked (CLOAK_COMPLETED,
        DECLOAK_BEGINNING), so the player's contact list is re-derived on the
        next frame (engine.appc.contact_refresh)."""
        from engine.appc import contact_refresh
        contact_refresh.mark_dirty("cloak")
        super()._fire(event_attr)

    def _cloak_dev_log(self, verb: str) -> None:
        """Dev-mode-only transition trace. print(), not logging — the host
        configures no logging handler, so logging.* is swallowed. Matches the
        [viewscreen]/[ai] convention; off in production."""
        if not dev_mode.is_enabled():
            return
        ship = self.GetParentShip() if hasattr(self, "GetParentShip") else None
        name = ship.GetName() if (ship is not None and hasattr(ship, "GetName")) else "<ship>"
        print(f"[cloak] {name} -> {verb}")

    # ── Per-tick transition advance (game-loop subsystem update pass) ────────

    # ── The transition tick is NATIVE ONLY (phase 6 Task 8) ─────────────
    # subsystem_step.h THE CLOAK PIECE is the one implementation: a disabled
    # or destroyed device (IsDisabled / IsDestroyed) cannot hold a cloak and
    # is forced off; a dry backup reserve (the pump's _backup_reserve
    # snapshot, keyed on CLOAK_RESERVE_DRAIN_PER_SECOND > 0) forces it off
    # too (MIN_RESERVE_TO_HOLD_CLOAK); otherwise the transition completes at
    # _transition_duration and its event is queued. The native forced
    # decloak makes _force_decloak's two writes itself and queues the rest
    # (effect_queue._decloak, Stage 3a); _force_decloak (C) is the Python
    # callers' and the delivery's.

    # ── Weapon coupling ───────────────────────────────────────────────────────

    def _stop_weapons(self) -> None:
        """Force the owning ship's weapons offline the instant the cloak engages.

        ``_cloak_blocks_fire`` (weapon_subsystems) already blocks *new* fire
        while IsTryingToCloak, but an already-firing beam keeps going until
        something calls StopFiring — so a ship that cloaks mid-volley would keep
        shooting.  BC drops weapons offline on cloak, so actively stop every
        weapon system here (same trigger path as the shield collapse — player
        toggle, AI doctrine, and mission scripts all funnel through
        StartCloaking).  Raise-safe: a bare cloak with no parent ship simply
        does nothing."""
        try:
            ship = self._climb_to_ship() if hasattr(self, "_climb_to_ship") else None
            if ship is None:
                return
            for getter in ("GetPhaserSystem", "GetPulseWeaponSystem",
                           "GetTorpedoSystem"):
                fn = getattr(ship, getter, None)
                system = fn() if callable(fn) else None
                if system is not None and hasattr(system, "StopFiring"):
                    system.StopFiring()
        except Exception as _e:
            dev_mode.log_swallowed("cloak weapons stop", _e)

    # ── Cloak transition SFX ─────────────────────────────────────────────────

    def _play_cloak_sfx(self, name: str) -> None:
        """Play the cloak/decloak transition sound as a 3D one-shot at the owning
        ship.  ``name`` is the sound-manager key — "Cloak" (sfx/cloak on.wav) or
        "Uncloak" (sfx/cloak off.wav), both loaded by LoadTacticalSounds.  Fires
        for every transition path (player toggle, AI doctrine, mission script)
        because they all funnel through StartCloaking / StopCloaking; the
        no-transition InstantCloak / InstantDecloak jumps stay silent (BC plays
        the sweep only on an actual transition).  Raise-safe: no sound manager
        (headless / tests) or a parentless cloak simply does nothing."""
        try:
            import App
            mgr = getattr(App, "g_kSoundManager", None)
            if mgr is None:
                return
            snd = mgr.GetSound(name)
            if snd is None:
                return
            ship = self._climb_to_ship() if hasattr(self, "_climb_to_ship") else None
            if ship is not None and hasattr(ship, "GetWorldLocation"):
                loc = ship.GetWorldLocation()
                snd.Play(position=(loc.x, loc.y, loc.z))
            else:
                snd.Play()
        except Exception as _e:
            dev_mode.log_swallowed("cloak sfx", _e)

    # _fire is inherited from PoweredSubsystem — cloak events use the same
    # ship-as-destination broadcast seam as ET_SUBSYSTEM_POWER_CHANGED.


# The table's getters for CloakingSubsystem (Stage 4b), from the moment the
# class exists.
_c_getters.install(CloakingSubsystem)
_host_mod.subsystem_install(ShipSubsystem, CloakingSubsystem)


# R5's stock identities for the native defensive-cloak controller (native
# App layer Stage 4d Task 3; our design), per role the step reads a class
# in, as installed, captured at import; native_combat._defensive_roles
# compares a class's against them (def_sub_roles), so an override, or a
# patch of the stock method made before the class's first mirror row
# registers, is refused. Cached per type at that registration (until
# native_combat.reset): a patch made after it is ignored (our design).
_STOCK_DEFENSIVE_CLOAK = tuple(
    (name, getattr(CloakingSubsystem, name))
    for name in ("IsDisabled", "IsDestroyed", "IsTryingToCloak",
                 "StartCloaking", "StopCloaking"))
_STOCK_DEFENSIVE_HULL = tuple(
    (name, getattr(ShipSubsystem, name))
    for name in ("GetConditionPercentage", "GetMaxCondition"))
_STOCK_DEFENSIVE_POWER = tuple(
    (name, getattr(PowerSubsystem, name))
    for name in ("GetBackupBatteryLimit", "GetBackupBatteryPower",
                 "GetProperty"))


# ── Module-level WarpEngineSubsystem helpers ─────────────────────────────────
# SDK callers (WarpSequence.py:95-282) reach for a class-level / engine-default
# warp effect time when sequencing the warp begin / end / flash actions:
#
#     pWS.AddAction(pWarpEndAction, pWarpBeginAction,
#                   App.WarpEngineSubsystem_GetWarpEffectTime() / 2.0)
#
# This is the default warp-transition duration in seconds, independent of any
# specific ship's warp engine.  Default 3.0s matches BC's warp animation length.

_warp_effect_time_default: float = 3.0


def WarpEngineSubsystem_GetWarpEffectTime() -> float:
    return _warp_effect_time_default


def WarpEngineSubsystem_SetWarpEffectTime(seconds: float) -> None:
    """Override the engine-default warp effect time (used by tests)."""
    global _warp_effect_time_default
    _warp_effect_time_default = float(seconds)


def _get_xyz(ship) -> tuple:
    """Read a ship's world-space position as a tuple of floats. Adapts
    to whichever accessor the shim exposes. Falls back to (0, 0, 0) so
    the helper is safe to call against a ship that hasn't been
    positioned yet (e.g. just spawned).

    ⚠️ The accessor probe is `implements()`, NOT `hasattr()`. hasattr was
    vacuously true for all five names on every TGObject before Stage 4d — the
    catch-all `__getattr__` vended a truthy `_Stub` — so the loop always "found" GetTranslate first, called the
    stub, and read `.x/.y/.z` off it as 0.0. Any TGObject whose class does not
    really define GetTranslate but does define a later accessor therefore
    resolved to the ORIGIN instead of its position. Measured, not reasoned:
    AT THE TIME this was found, Torpedo (projectiles.py) was a bare TGObject
    with a real GetWorldLocation and no GetTranslate, so it read (0,0,0)
    under hasattr and (0,500,0) under implements.

    That was latent, not live. `ObjectClass` really defines GetTranslate, so
    every ObjectClass descendant — ShipClass, Planet, PhysicsObjectClass,
    DamageableObject — resolved through the first accessor either way, and a
    census of the three call sites (perception.perceived_by,
    perception.measure_surface_gu_to, sensor_detection.can_detect) found only
    ObjectClass arguments. The full class scan puts exactly two families in the
    changed set, neither of which reaches any of them: Torpedo, and the
    ShipSubsystem/Weapon hierarchy. Running both implementations side by side
    over the whole test suite produced zero divergences.

    STALE AS OF the TransformStore migration
    (docs/superpowers/plans/2026-09-05-native-transform-ownership.md):
    Torpedo now extends `ObjectClass` (emitter gaps #6/#7) and no longer
    overrides GetWorldLocation or GetTranslate at all — both are inherited,
    unmodified, and store-backed. So a Torpedo DOES define a real
    GetTranslate today, and this loop resolves it through the FIRST
    accessor, same as any other ObjectClass. The two-paragraphs above are
    kept as the historical record of why `implements()` and not `hasattr()`
    was the fix; do not read them as describing Torpedo's current class.
    """
    # GetTranslate() returns a TGPoint3 with .x, .y, .z attributes.
    for name in ("GetTranslate", "GetWorldLocation", "GetTranslation", "GetPosition",
                 "GetTranslateXYZ"):
        if implements(ship, name):
            try:
                t = getattr(ship, name)()
                # TGPoint3 / any object with .x .y .z
                if hasattr(t, "x") and hasattr(t, "y") and hasattr(t, "z"):
                    return (float(t.x), float(t.y), float(t.z))
                # plain tuple or list
                if isinstance(t, (tuple, list)) and len(t) == 3:
                    return (float(t[0]), float(t[1]), float(t[2]))
            except Exception as _e:
                dev_mode.log_swallowed(f"ship position via {name}", _e)
    # Last resort — direct attribute access for the simplest possible shim.
    # Dead for every ObjectClass since the TransformStore migration: it no
    # longer has a `_position` attribute at all, and a missing
    # single-underscore name raises AttributeError (not a truthy _Stub), so
    # hasattr() here is a real, honest False for it. Kept for non-ObjectClass duck-typed inputs (bare fakes/test
    # doubles that set `_position` directly without implementing any of the
    # accessors above) — do not delete.
    if hasattr(ship, "_position"):
        try:
            p = ship._position
            if hasattr(p, "x") and hasattr(p, "y") and hasattr(p, "z"):
                return (float(p.x), float(p.y), float(p.z))
            if isinstance(p, (tuple, list)) and len(p) == 3:
                return (float(p[0]), float(p[1]), float(p[2]))
        except Exception as _e:
            dev_mode.log_swallowed("ship position via _position attr", _e)
    return (0.0, 0.0, 0.0)


def HandleRepairPriorityEvent(pObject, pEvent):
    """Instance handler for ET_REPAIR_INCREASE_PRIORITY on a RepairSubsystem.
    Signature matches TGEventHandlerObject dispatch: fn(dest_object, event)."""
    sub = pEvent.GetObjPtr() if hasattr(pEvent, "GetObjPtr") else None
    if isinstance(pObject, RepairSubsystem) and sub is not None:
        pObject.HandleIncreasePriority(sub)
    pObject.CallNextHandler(pEvent)


_SUBSYSTEM_GETTERS = (
    "GetHull", "GetShieldSubsystem", "GetSensorSubsystem",
    "GetImpulseEngineSubsystem", "GetWarpEngineSubsystem",
    "GetPowerSubsystem", "GetRepairSubsystem", "GetTorpedoSystem",
    "GetPhaserSystem", "GetPulseWeaponSystem", "GetTractorBeamSystem",
    "GetCloakingSubsystem",
)


def iter_subsystems(ship):
    """The hull, then every top-level subsystem, each followed by its
    children, in a fixed order. Safe on None/partial ships: a getter that
    raises is skipped (and logged)."""
    if ship is None:
        return
    for name in _SUBSYSTEM_GETTERS:
        try:
            sub = getattr(ship, name, lambda: None)()
            if sub is None:
                continue
            children = [sub.GetChildSubsystem(i)
                        for i in range(sub.GetNumChildSubsystems())]
        except Exception as _e:
            dev_mode.log_swallowed("iter_subsystems", _e)
            continue
        yield sub
        for child in children:
            if child is not None:
                yield child


def repair_ship_fully(ship) -> None:
    """Dev/debug full repair — mirrors sdk Actions/ShipScriptActions.py
    RepairShipFully: every subsystem back to max condition. Also clears
    the repair queue (nothing left to fix). Safe on None/partial ships."""
    if ship is None:
        return
    for sub in iter_subsystems(ship):
        try:
            sub.SetCondition(sub.GetMaxCondition())
        except Exception as _e:
            dev_mode.log_swallowed("repair_ship_fully", _e)
    bay = getattr(ship, "GetRepairSubsystem", lambda: None)()
    if bay is not None and hasattr(bay, "_queue"):
        bay._queue = ()


# ── Weapon subsystem hierarchy (split out into engine.appc.weapon_subsystems) ──
# The weapon classes are part of this module's public surface; they were moved to
# engine.appc.weapon_subsystems purely to shrink this file. ~30 call sites do
# ``from engine.appc.subsystems import PhaserSystem`` (etc.), so we re-export the
# weapon names here. weapon_subsystems imports the base classes
# (ShipSubsystem / PoweredSubsystem) and shared predicates UP from this module;
# resolving the weapon names lazily via module __getattr__ (PEP 562) keeps that a
# one-way dependency with NO import cycle, regardless of which module is imported
# first. The first access to any weapon name triggers the import, by which point
# both modules are fully loaded.
_WEAPON_EXPORTS = frozenset({
    "Weapon",
    "WeaponSystem",
    "TorpedoAmmoType",
    "TorpedoSystem",
    "PHASER_MAX_RANGE_GU",
    "PhaserSystem",
    "PulseWeaponSystem",
    "TractorBeamSystem",
    "PhaserBank",
    "PulseWeapon",
    "TractorBeam",
    "TorpedoTube",
    "_EnergyWeaponFireMixin",
    "_resolve_aim_world",
    "_resolve_bank_aim_world",
    "_emitter_in_arc",
    "_init_energy_weapon_state",
    "_resolve_fire_sound",
})


def __getattr__(name):
    """Lazily forward the weapon-subsystem names to engine.appc.weapon_subsystems
    (PEP 562). Keeps the weapon classes importable as ``engine.appc.subsystems.X``
    without an eager import that would create a cycle."""
    if name in _WEAPON_EXPORTS:
        from engine.appc import weapon_subsystems
        return getattr(weapon_subsystems, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def __dir__():
    return sorted(list(globals().keys()) + list(_WEAPON_EXPORTS))


def impulse_fractions(ies):
    """``(online_fraction, output_fraction)`` from ONE walk over the pods.

    ``impulse_online_fraction`` and ``impulse_output_fraction`` are both called
    once per ship per tick from the motion path, and each iterates the same
    child-pod list -- two walks, two sets of GetChildSubsystem calls, for facts
    about the same objects. Together they were 0.81 s of ship motion's 1.57 s
    over 150 ticks at 100 ships.

    The two predicates genuinely differ and both are preserved verbatim:
    ``online`` counts pods that are not ``_is_offline`` (disabled OR destroyed
    OR parent out of action), while ``output`` weights by condition and treats
    only ``IsDisabled`` as forfeiting the pod's whole share. So this fuses the
    ITERATION, not the semantics.

    Equivalent to calling both, with one ordering difference that cannot change
    a result: ``impulse_output_fraction`` short-circuits on ``not IsOn()``
    before touching the pods, whereas this walks them first because the online
    fraction needs the walk regardless. Same values, in the switched-off case a
    walk that the separate call would have skipped.
    """
    if ies is None:
        return 1.0, 1.0
    if _is_offline(ies):
        return 0.0, 0.0
    n = ies.GetNumChildSubsystems()
    if n == 0:
        online, cur = 1.0, 1.0
    else:
        # _is_offline(pod) is three predicates: IsDisabled, IsDestroyed, and
        # "parent ship out of action" -- and that third one costs an
        # implements() MRO WALK plus GetParentShip plus a full _out_of_action,
        # per pod, for an answer that is identical across every pod on the
        # engine (they share one ship).
        #
        # It is not merely identical, it is already KNOWN: _is_offline(ies)
        # above returned False, and that call tested this same ship. So past
        # that early return the ship is established to be in action, and the
        # per-pod ship check cannot fire. Only valid when `ies` itself carries
        # GetParentShip -- otherwise _is_offline(ies) skipped the ship clause
        # and never established anything, so that case keeps the full call.
        #
        # Also fuses the double IsDisabled(): the loop asked each pod twice,
        # once inside _is_offline and once for the condition weighting.
        _ship_known_good = implements(ies, "GetParentShip")
        online_n = 0
        contrib = 0.0
        for i in range(n):
            pod = ies.GetChildSubsystem(i)
            disabled = bool(pod.IsDisabled())
            if _ship_known_good:
                offline = disabled or bool(pod.IsDestroyed())
            else:
                offline = _is_offline(pod)
            if not offline:
                online_n += 1
            if not disabled:
                contrib += pod.GetConditionPercentage()
        online = online_n / float(n)
        cur = contrib / n
    if not ies.IsOn():
        return online, 0.0
    cur = max(0.0, min(1.0, cur))
    return online, cur * ies.GetPowerPercentageWanted()
