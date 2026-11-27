"""FROZEN ORACLE: the deleted Python subsystem mount (C runtime phase 2 T20
slice 20-Xb, X-1b).

subsystems.subsystem_world_position / _mounts / _subsystem_world_position /
subsystem_position_at_pose / _mount_at_pose, copied verbatim from
engine/appc/subsystems.py at the commit that deleted them. The mount is C:
THE MOUNT (native/src/host/weapons_native.h: the kernels' twin
weapon_geometry.cc subsystem_world_position where it answers, else THE
PORT, this body statement for statement), the production bindings
_dauntless_host.subsystem_world_position / subsystem_world_position_at.
This copy is the REFERENCE the differentials, the frozen oracles
(oracle_apply_hit, oracle_k2) and the harnesses (posed_fight, golden_fight)
compare the C with or build their expectations from. Never edit it to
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
