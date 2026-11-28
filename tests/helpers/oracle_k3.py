"""THE FROZEN ORACLE of the native torpedo kernel K3 (native App layer
Stage 3b, Task 5; spec docs/superpowers/specs/
2026-11-13-native-app-stage3b-weapons-design.md §5).

Verbatim copies, as they stood when Stage 3b retired the in-engine Python
step, of ``engine.appc.projectiles.update_all``'s Python body (everything
after its native branch) and its helpers ``_broadphase``, ``_steer_point``,
``_guide`` and ``_target_visible``. It returns the tick's hits, as the
Python step did, for the caller to apply (host_loop's `cb.projectiles`
routes them through combat.apply_hit).

What they call stays live in the engine (our design): the in-flight
registry and its bookkeeping (``projectiles._active``, ``expire``), the
frames (``engine.systems.frames``), the hit tests and hit point
(``combat``), the sweep (``TransformStore.sweep_candidates``), the sensor
gate (``can_detect``); the mount transform is the frozen copy
(``oracle_subsystem_mount.target_offset_world``, moved out of engine/ in
hygiene slice 2.0).

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the K3 differentials compare the native kernel against.
⚠️ A change to K3's behaviour changes this oracle IN THE SAME COMMIT, or the
differential no longer proves anything.
"""
from tests.helpers import sub_members as _sm
import math

from engine.appc import projectiles
from engine.appc.math import TGPoint3
from tests.helpers.oracle_target_dead import target_reads_dead
from engine.systems.frames import shifted as _shifted
from tests.helpers import state_probe

_ZERO_OFFSET = (0.0, 0.0, 0.0)


def _broadphase(moving, ship_cache, offsets) -> list:
    """Per entry of `moving` (update_all's step 1), the ship_cache indices
    its tick segment could hit, ascending -- the only pairs the narrow tests
    see. `offsets` is update_all's (ship set, torpedo set) -> offset memo,
    filled here for every pair the narrow tests will read.

    Both narrow tests (shield bubble, hull sphere) lie inside
    sphere(ship_pos, bubble_bound_radius), and the whole segment lies within
    seg_len of its start, so a pair whose centres are further apart than
    bound + seg_len cannot hit. Conservative by construction: only pairs that
    would have missed are dropped, so the hits are exactly those of testing
    every pair.

    Testing every torpedo against every ship here in Python was ~45% of
    torpedo flight at 64 ships (~100 x 64 pairs a tick, nearly all far
    apart), so ships whose offset to the torpedo's set is zero -- the same
    set, nearly every pair -- go to TransformStore.sweep_candidates in one
    call per torpedo set, with the same arithmetic. A ship in another region
    of the system (non-zero offset) is tested here, on the shifted start, as
    it always was; a ship in another frame (offset None) never interacts.
    """
    from array import array
    from engine.appc.transform_store import get_store
    from engine.systems import frames

    out = [[] for _ in moving]
    by_set: dict = {}
    for i, m in enumerate(moving):
        by_set.setdefault(m[5], []).append(i)
    for torp_set, members in by_set.items():
        same, other = [], []
        for j, entry in enumerate(ship_cache):
            key = (entry[5], torp_set)
            if key in offsets:
                off = offsets[key]
            else:
                off = offsets[key] = frames.offset_between(entry[5], torp_set)
            if off is None:
                continue
            if off == _ZERO_OFFSET:
                same.append(j)
            else:
                other.append((j, off))
        if same:
            at = {id(ship_cache[j][0]): k for k, j in enumerate(same)}
            starts, lens, skips = array("d"), array("d"), array("i")
            for i in members:
                t, prev_pos = moving[i][0], moving[i][1]
                starts.extend((prev_pos.x, prev_pos.y, prev_pos.z))
                lens.append(moving[i][3])
                skips.append(at.get(id(state_probe.read(t, "_source_ship")),
                                    -1))
            centres, bounds = array("d"), array("d")
            for j in same:
                entry = ship_cache[j]
                centres.extend((entry[1], entry[2], entry[3]))
                bounds.append(entry[4])
            pairs = get_store().sweep_candidates(starts, lens, skips,
                                                 centres, bounds)
            for k in range(0, len(pairs), 2):
                out[members[pairs[k]]].append(same[pairs[k + 1]])
        for j, off in other:
            ship, sx, sy, sz, bound, _ship_set = ship_cache[j]
            for i in members:
                t, prev_pos, _cur, seg_len = moving[i][:4]
                if ship is state_probe.read(t, "_source_ship"):
                    continue
                seg_prev = _shifted(prev_pos, off)
                ddx = sx - seg_prev.x
                ddy = sy - seg_prev.y
                ddz = sz - seg_prev.z
                reach = bound + seg_len
                if (ddx * ddx + ddy * ddy + ddz * ddz) > reach * reach:
                    continue
                out[i].append(j)
        if other:
            for i in members:
                out[i].sort()
    return out



def update_all(dt: float, all_ships, *, ship_instances=None) -> list[tuple]:
    """Advance every active torpedo by dt.  Returns list of
    (torpedo, hit_ship, hit_point, hit_normal) tuples that connected this tick.
    Expired torpedoes (TTL or impact) are removed from _active.

    `ship_instances` is forwarded to combat._resolve_hit_point (the mesh
    trace routes through host_io); when omitted (headless tests, no renderer),
    hit_point degrades to the torpedo's post-advance position and hit_normal
    is None — matching the pre-project behaviour. `hit_normal` is the mesh
    surface normal (a TGPoint3) when the trace succeeds, else None; callers
    forward it to apply_hit so the persistent damage decal can render (a None
    normal suppresses the decal).
    """
    # All resolved ONCE per call. shield_bubble_entry/shields_block used to be
    # imported inside the ship loop, i.e. re-resolved for every (torpedo, ship)
    # pair -- a sys.modules lookup and two attribute fetches ~1,900 times a
    # tick in a 17-ship fight.
    from engine.appc.combat import (sphere_hit, _resolve_hit_point,
                                    shield_bubble_entry, shields_block,
                                    bubble_bound_radius as _bubble_bound_radius)
    from engine.appc.math import TGPoint3
    from engine.systems import frames
    from engine.appc.collisions import world_radius

    hits: list = []
    expired: list = []
    _bubble_entries.clear()

    # Nothing in flight => the per-ship cache below has no reader. Building it
    # anyway costs N x (IsDead + GetWorldLocation + bubble_bound_radius, which
    # itself reaches GetScale + GetRadius) -- roughly 500 calls a tick at 100
    # ships, every tick of an idle scene, for a list nothing reads. Bail before
    # the walk, not after it.
    if not projectiles._active:
        return hits

    # Per-ship values resolved ONCE per call, not once per (torpedo, ship)
    # pair. Position, the broadphase bound and liveness depend only on the
    # ship, and nothing inside this function moves a ship or kills one --
    # torpedoes move, and hits are returned for the CALLER to apply, so the
    # world is static for the duration of the walk.
    #
    # This is the difference between O(ships) and O(torpedoes x ships) calls
    # into the subsystem layer. At 100 ships a profile showed bubble_bound_radius
    # at 1,057,500 calls and GetWorldLocation at 1,426,880 over 200 ticks --
    # roughly 5,300 and 7,100 PER TICK, for ~101 distinct answers.
    #
    # Each ship's containing set rides along: the hit test runs in the SHIP's
    # set-local coordinates, so a torpedo's segment is shifted by
    # offset_between(ship_set, torp_set) -- resolved once per distinct
    # (ship set, torpedo set) pair per call, not once per (torpedo, ship).
    ship_cache = []
    for ship in all_ships:
        if ship.IsDead():
            continue
        pos = ship.GetWorldLocation()
        ship_cache.append((ship, pos.x, pos.y, pos.z,
                           _bubble_bound_radius(ship),
                           frames.containing_set(ship)))
    offsets: dict = {}

    # 1. Steer and advance every torpedo. Nothing here reads another
    #    torpedo, and hits are only RETURNED (applied by the caller), so
    #    moving them all before any collides is the per-torpedo order's result.
    moving = []
    for t in list(projectiles._active):
        # Steer if homing within guidance window.
        if (state_probe.read(t, "_target_ship") is not None
                and state_probe.read(t, "_age")
                < state_probe.read(t, "_guidance_lifetime")):
            _guide(t, dt)
        # Advance position + age.
        #
        # Position is read from and written to the TransformStore exactly
        # ONCE each per torpedo per tick (prev_pos here, the SetTranslateXYZ
        # at the end of step 3) -- `cur_pos` is the local, in-progress
        # authoritative position until then, so the store is never
        # round-tripped mid-collision-check the way a naive per-access
        # conversion of the old `t._position` reads/writes would have done.
        # Nothing else observes a torpedo's position mid-call (single-threaded,
        # and no step reads another torpedo), so deferring the write is safe.
        prev_pos = t.GetTranslate()
        cur_pos = prev_pos + state_probe.read(t, "_velocity") * dt
        _sm.put(t, _age=_sm.get(t, '_age') + (dt))
        if state_probe.read(t, "_age") >= state_probe.read(t, "_ttl"):
            t.SetTranslateXYZ(cur_pos.x, cur_pos.y, cur_pos.z)
            expired.append(t)
            continue
        # The segment, its length and the aim direction depend only on the
        # TORPEDO, so they are computed once here rather than once per ship.
        # They used to sit inside the ship loop, which rebuilt three vectors
        # per (torpedo, ship) pair -- 1,900 rebuilds a tick in a 17-ship
        # fight, for values that never varied across the loop.
        seg = cur_pos - prev_pos
        seg_len = seg.Length()
        # seg_len ~= 0 only if dt or velocity was zero this tick;
        # _resolve_hit_point treats `ray_direction=None` as "degrade
        # to fallback", which is what we want for a stationary tick.
        aim_unit = (TGPoint3(seg.x / seg_len, seg.y / seg_len, seg.z / seg_len)
                    if seg_len > 1e-9 else None)

        # The torpedo's frame is its OWN set (joined at launch), never its
        # source's current one -- the shooter may have warped away since.
        moving.append((t, prev_pos, cur_pos, seg_len, aim_unit,
                       frames.containing_set(t)))

    # 2. Broadphase: the ship_cache indices each torpedo could hit, in order.
    candidates = _broadphase(moving, ship_cache, offsets)

    # 3. Collide: the narrow tests on those ships only, first hit wins.
    for (t, prev_pos, cur_pos, seg_len, aim_unit, torp_set), near in zip(
            moving, candidates):
        source = state_probe.read(t, "_source_ship")
        for j in near:
            ship, sx, sy, sz, bound, ship_set = ship_cache[j]
            if ship is source:
                continue
            # The segment in the SHIP's set-local coordinates. Everything the
            # narrow tests and the hit consumers see is in the ship's frame.
            off = offsets[(ship_set, torp_set)]
            seg_prev = _shifted(prev_pos, off)
            seg_cur = _shifted(cur_pos, off)

            # The SHIELD BUBBLE is tested first, exactly as BC's projectile
            # loop does: TestHit intersects the ellipsoid and only falls
            # through to the hull when no live facing stops the shot
            # (stbc_reference spec/ShieldFacingDamage.md §3.1, §2.3).
            #
            # It is its own NARROW test, not a refinement of the sphere test,
            # because the two disagree in BOTH directions. On a Galaxy
            # the bounding sphere is 4.03 GU while the bubble semi-axes are
            # 4.02 / 5.58 / 1.22: a bow shot crossed the bubble 1.55 GU before
            # the sphere test noticed (so its whole segment was already inside
            # and there was no entry point left to find), and a dorsal shot
            # detonated 2.81 GU short of the shield, never reaching it at all.
            bubble_entry = (
                shield_bubble_entry(ship, seg_prev, aim_unit, seg_len)
                if (aim_unit is not None and shields_block(ship)) else None)

            # The hull sphere as DRAWN (world_radius = GetRadius(), base x
            # scale): E1M2's rocks are scaled 3-8.5x, and the unscaled base
            # radius let a torpedo fly deep into one before it hit.
            if bubble_entry is None and not sphere_hit(
                    seg_cur, ship.GetWorldLocation(), world_radius(ship)):
                continue

            if bubble_entry is not None:
                # Detonate ON the bubble — BC shortens the shot to the point
                # TestHit returned. The hull point below is still resolved from
                # the same ray, because damage that overdraws the facing has to
                # land on real geometry for subsystem attribution.
                # bubble_entry is in the ship's frame; the torpedo's own
                # position is written back in ITS frame.
                seg_cur = bubble_entry
                cur_pos = _shifted(bubble_entry, off, -1.0)

            # Cast from OUTSIDE the hull along the travel direction, long
            # enough to cross it. A one-tick segment (prev_pos, seg_len) is
            # too short and, once the torpedo has penetrated, starts inside
            # the mesh — so ray_trace_mesh finds no entry surface and the
            # normal comes back None (suppressing the scorch decal). Backing
            # the origin up by the ship radius and spanning ~2x the radius
            # mirrors how the phaser trace (firing-ship -> target) succeeds.
            if aim_unit is not None:
                radius = world_radius(ship) if hasattr(ship, "GetRadius") else 0.0
                backoff = radius + seg_len
                ray_origin = TGPoint3(
                    seg_cur.x - aim_unit.x * backoff,
                    seg_cur.y - aim_unit.y * backoff,
                    seg_cur.z - aim_unit.z * backoff,
                )
                ray_max = 2.0 * radius + seg_len
            else:
                ray_origin = seg_prev
                ray_max = seg_len
            # hit_point is in the SHIP's frame -- what every hit consumer
            # (damage, decals, VFX, events) expects, since they act on it.
            hit_point, hit_normal = _resolve_hit_point(
                ship_instances=ship_instances, ship=ship,
                ray_origin=ray_origin,
                ray_direction=aim_unit,
                max_dist=ray_max,
                fallback_point=seg_cur,
            )
            hits.append((t, ship, hit_point, hit_normal))
            # Where the segment crossed the bubble (None: the bubble did not
            # stop it), the hit's shield point: kept here for apply_hits,
            # not on the torpedo (native App layer Stage 3c: Torpedo has no
            # `_bubble_entry`).
            _bubble_entries[id(t)] = bubble_entry
            expired.append(t)
            break

        t.SetTranslateXYZ(cur_pos.x, cur_pos.y, cur_pos.z)

    for t in expired:
        projectiles.expire(t)

    return hits


# The last update_all's hits' shield points, by id() of the hit torpedo
# (each still referenced by that call's hits list).
_bubble_entries: dict = {}

_LEAD_ACCEL_K = 0.5   # BC _DAT_008887A8 ≈ 0.5 — second-order lead term


def _target_visible(torpedo, target) -> bool:
    """Cloak/visibility check for the last-seen cache (BC 0x005AC450 via
    Guide). Observer is the FIRING ship; headless fixtures without a source
    ship count as visible.

    Major-rock occlusion (inside can_detect) is therefore evaluated from the
    FIRING ship too, not from the torpedo: a torpedo that has already flown
    past a rock still loses guidance while the launcher's own line to the
    target is blocked. That is the same observer choice the cloak check
    makes, deliberately -- the launcher's sensors guide the shot.

    can_detect measures raw set-local numbers. For a source and target in two
    regions of one star system those numbers are in different coordinates, so
    the distance is handed in, measured in the SOURCE's frame. Same set,
    different frames, or no set: the call is exactly today's."""
    src = state_probe.read(torpedo, "_source_ship")
    if src is None:
        return True
    try:
        from engine.appc.sensor_detection import can_detect
        from engine.systems import frames
        off = frames.offset_between(frames.containing_set(src),
                                    frames.containing_set(target))
        if off is None or off == _ZERO_OFFSET:
            return bool(can_detect(src, target))
        o = src.GetWorldLocation()
        p = _shifted(target.GetWorldLocation(), off)
        dx, dy, dz = p.x - o.x, p.y - o.y, p.z - o.z
        return bool(can_detect(src, target,
                               dist_sq_gu=dx * dx + dy * dy + dz * dz))
    except Exception:
        return True


def _steer_point(torpedo, target, off=None):
    """The world point the torpedo is steering AT.

    The hull centre, unless the shot carries a target-local aim offset — the
    aimed subsystem's local position, stamped on the torpedo at launch
    (`Torpedo.SetTargetOffset`, App.py:5931; MissionLib.py:3245 passes
    `pSubsystem.GetPosition()`). An offset carried by a guided projectile is
    a steering target: the firing tube's own copy is only a fire-cone gate,
    so this is where it has to be read while the shot is in flight.

    The tube's gate's transform, `oracle_subsystem_mount.target_offset_world`, read
    every tick: a subsystem lock (an offset that IS a mount) is carried with
    its articulated part, so a shot locked on a wing keeps tracking it while
    it moves; any other offset (a picked spot) is a plain body-frame point
    -- the target's position, rotation and scale, never a part pose
    (fire control native only, M5) -- for the whole flight.

    `off` is frames.offset_between(torpedo set, target set): the point is
    returned in the TORPEDO's set-local coordinates. None/zero (same set)
    leaves today's arithmetic untouched.

    The mount the offset belongs to (`authored_mount_subsystem`, a scan of
    every subsystem of the target) is attributed once per (target, offset)
    and kept on the torpedo: re-scanning it per guided tick per torpedo was
    the largest single cost of torpedo flight at 64 ships.
    """
    offset = state_probe.read(torpedo, "_target_offset", None)
    if not isinstance(offset, TGPoint3):
        pos = target.GetWorldLocation()
        return _shifted(TGPoint3(pos.x, pos.y, pos.z), off)
    from tests.helpers.oracle_subsystem_mount import target_offset_world
    key = state_probe.read(torpedo, "_mount_key", None)
    if (key is None or key[0] is not target or key[1] != offset.x
            or key[2] != offset.y or key[3] != offset.z):
        from engine.appc.part_severance import authored_mount_subsystem
        key = (
            target, offset.x, offset.y, offset.z,
            authored_mount_subsystem(target, (offset.x, offset.y, offset.z)))
        _sm.put(torpedo, _mount_key=key)
    return _shifted(target_offset_world(target, offset, key[4]), off)


def _guide(torpedo, dt: float) -> None:
    """Torpedo::Guide (0x00578CB0), audited §5.5.
    Order: dead-target ballistic → cloak cache → second-order lead →
    linearly-decaying turn budget → clamped rotation, speed preserved."""
    target = state_probe.read(torpedo, "_target_ship")
    if target is None:
        return
    # A target in another FRAME (or either side in no set) cannot be steered
    # at: its numbers mean nothing in ours. Fly ballistic, as for a dead
    # target. A target in another region of the same system is steered at in
    # the TORPEDO's set-local coordinates (its own set, joined at launch).
    from engine.systems import frames
    off = frames.offset_between(frames.containing_set(torpedo),
                                frames.containing_set(target))
    if off is None:
        return
    if target_reads_dead(target):
        return                       # ballistic; NOT the cloak cache
    speed = state_probe.read(torpedo, "_velocity").Length()
    if speed < 1e-6:
        return
    # Read the store once and reuse it for both branches below (it is used
    # up to twice per call: `to_t` in the visible branch, `to_aim` always).
    torp_pos = torpedo.GetTranslate()
    if _target_visible(torpedo, target):
        # In the torpedo's frame, so the cached last-seen point below is too.
        pos = _steer_point(torpedo, target, off)
        _sm.put(torpedo, _last_seen_target_pos=TGPoint3(pos.x, pos.y, pos.z))
        vel = (target.GetVelocityTG()
               if hasattr(target, "GetVelocityTG") else TGPoint3(0, 0, 0))
        if not isinstance(vel, TGPoint3):
            vel = TGPoint3(0.0, 0.0, 0.0)
        to_t = pos - torp_pos
        t_go = to_t.Length() / speed
        prev_vel = state_probe.read(torpedo, "_last_target_vel")
        if isinstance(prev_vel, TGPoint3) and dt > 1e-9:
            acc = TGPoint3((vel.x - prev_vel.x) / dt,
                           (vel.y - prev_vel.y) / dt,
                           (vel.z - prev_vel.z) / dt)
        else:
            acc = TGPoint3(0.0, 0.0, 0.0)
        _sm.put(torpedo, _last_target_vel=TGPoint3(vel.x, vel.y, vel.z))
        aim = TGPoint3(
            pos.x + vel.x * t_go + _LEAD_ACCEL_K * acc.x * t_go * t_go,
            pos.y + vel.y * t_go + _LEAD_ACCEL_K * acc.y * t_go * t_go,
            pos.z + vel.z * t_go + _LEAD_ACCEL_K * acc.z * t_go * t_go,
        )
    else:
        aim = state_probe.read(torpedo, "_last_seen_target_pos")
        if aim is None:
            return
    to_aim = aim - torp_pos
    dist = to_aim.Length()
    if dist < 1e-6:
        return
    desired = TGPoint3(to_aim.x / dist, to_aim.y / dist, to_aim.z / dist)
    velocity = state_probe.read(torpedo, "_velocity")
    current = TGPoint3(velocity.x / speed,
                       velocity.y / speed,
                       velocity.z / speed)
    remaining = max(0.0, state_probe.read(torpedo, "_guidance_lifetime")
                    - state_probe.read(torpedo, "_age"))
    initial = state_probe.read(torpedo, "_guidance_initial")
    if not initial > 1e-9:
        initial = 1.0
    max_step = ((remaining / initial)
                * state_probe.read(torpedo, "_max_angular_accel") * dt)
    cos_theta = max(-1.0, min(1.0, current.Dot(desired)))
    theta = math.acos(cos_theta)
    if theta <= max_step or theta < 1e-6:
        new_dir = desired
    else:
        sin_theta = math.sin(theta)
        a = math.sin(theta - max_step) / sin_theta
        b = math.sin(max_step) / sin_theta
        new_dir = TGPoint3(current.x * a + desired.x * b,
                           current.y * a + desired.y * b,
                           current.z * a + desired.z * b)
    _sm.put(torpedo, _velocity=new_dir * speed)


def apply_hits(hits, ship_instances) -> None:
    """host_loop's `cb.projectiles` hit loop for the Python step's returned
    hits, copied as it stood: each through combat.apply_hit, in order."""
    from engine.appc import combat
    for torpedo, ship, hit_point, hit_normal in hits:
        combat.apply_hit(ship, state_probe.read(torpedo, "_damage"),
                         hit_point,
                         source=state_probe.read(torpedo, "_source_ship"),
                         normal=hit_normal, ship_instances=ship_instances,
                         weapon_type="torpedo",
                         hardpoint_weapon=torpedo,
                         # Where the torpedo's own segment crossed the
                         # bubble, for the shield flash; None when the
                         # bubble did not stop it.
                         shield_point=_bubble_entries.get(id(torpedo)))


def install(mp) -> None:
    """Run this oracle where the engine runs K3 (`mp` a pytest
    monkeypatch): projectiles.update_all's native_combat.run_k3 steps every
    torpedo here instead and applies the hits itself (apply_hits, read at
    call time so a spy can wrap it), returning none, as the native run_k3
    does: the oracle arm never depends on host_loop's loop for a Python
    step's returned hits (our design: that loop goes with the Python
    step)."""
    from engine.appc import native_combat

    def run_k3(dt, all_ships, ship_instances):
        hits = update_all(dt, all_ships, ship_instances=ship_instances)
        if hits:
            apply_hits(hits, ship_instances)
        return []
    mp.setattr(native_combat, "run_k3", run_k3)
