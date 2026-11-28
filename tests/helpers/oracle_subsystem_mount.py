"""FROZEN ORACLE: the deleted Python subsystem mount (C runtime phase 2 T20
slice 20-Xb, X-1b).

subsystems.subsystem_world_position / _mounts / _subsystem_world_position /
subsystem_position_at_pose / _mount_at_pose, copied verbatim from
engine/appc/subsystems.py at the commit that deleted them; and the target
offset transform (_RESOLVE / target_offset_world / _is_own_mount /
body_point_world), moved verbatim from there in C runtime phase 2 hygiene
slice 2.0 (base f0759a835; final review triage, with minors row A41): its
C is weapon_geometry.cc target_offset_world / body_point_world
(_dauntless_host.combat_test_target_offset_world); the frozen K1, K2 and K3
references that called this copy are recorded and deleted (hygiene slices
2.5, 2.6). The mount is C:
THE MOUNT (native/src/host/weapons_native.h: the kernels' twin
weapon_geometry.cc subsystem_world_position where it answers, else THE
PORT, this body statement for statement), the production bindings
_dauntless_host.subsystem_world_position / subsystem_world_position_at.
This copy is the REFERENCE the differentials and the harnesses
(posed_fight, golden_fight) compare the C with or build their expectations
from (the frozen oracles oracle_apply_hit and oracle_k2 read it too until
hygiene slices 2.7 and 2.5 retired them). Never edit it to
match the C; the C changes to match this.
"""
from engine.appc.math import TGPoint3, TGMatrix3
from engine.core import step_memo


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
    return _mount_at_pose(sub, ship, ship.GetWorldLocation(),
                          ship.GetWorldRotation)


def subsystem_position_at_pose(sub, ship, loc, rot):
    """``sub``'s mount on the REAL ``ship`` (its part's articulation read
    through C), placed with the pose (``loc``, ``rot``) instead of the
    ship's live one: what a camera asks with the render-interpolated pose.
    With the live pose this is subsystem_world_position's answer exactly
    (one formula, ``_mount_at_pose``)."""
    return _mount_at_pose(sub, ship, loc, lambda: rot)


def _mount_at_pose(sub, ship, ship_pos, rotation):
    """``ship_pos + rotation() · (the mount carried by its part)``.
    ``rotation`` is called only when there is a mount to rotate."""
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
    # The ship is an ObjectClass here (part_transform_point refuses anything
    # else), so it has a GetWorldRotation.
    rot = rotation()
    if isinstance(rot, TGMatrix3):
        offset.MultMatrixLeft(rot)   # R · offset (column-vector)
    return TGPoint3(ship_pos.x + offset.x,
                    ship_pos.y + offset.y,
                    ship_pos.z + offset.z)


# ── the target-offset transform (moved verbatim, hygiene slice 2.0) ─────────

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

    The Python copy of this transform (the frozen K2 and K3 oracles'
    `_phaser_aim_point` and `_steer_point` called it until hygiene slices
    2.5 and 2.6 recorded and deleted them) -- the engine's own steering and
    aim are native since Stage 3b, as a tube's aim was. Its native twin is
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
