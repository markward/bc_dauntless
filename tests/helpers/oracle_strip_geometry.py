"""FROZEN ORACLE: ShipSubsystem's strip geometry, the Python T20 slice
20-Z2 A6 ports to C (native/src/host/weapons_native.h THE STRIP; the
methods `_emitter_world_position` and `_strip_emit_position` are the method
table's C functions since).

`_strip_emit_position` is copied VERBATIM from engine/appc/subsystems.py at
bbfe9eb9d as a module function of `self` (its globals bound here, CC-2:
`_math`, TGPoint3, TGMatrix3). ONE line is not verbatim: the body called
`self._emitter_world_position()`, whose body was
`_dauntless_host.subsystem_world_position(self)` -- THE MOUNT in C, the
code this oracle checks. An oracle must not share the mount with the code
it checks (T20 slice 20-Xb fix round 1, Ruling T20-36 item 2), so the copy
takes its mount from the frozen Python mount
(tests/helpers/oracle_subsystem_mount.py), what that body answered when
this was copied. The k2 oracle (tests/helpers/oracle_k2.py) reads its
strip here, and tests/unit/test_strip_geometry_native.py pins the C
against it. Never edit it to match the C; the C changes to match this.
"""
import math as _math

from engine.appc.math import TGMatrix3, TGPoint3


def _emitter_world_position(self):
    """The frozen mount: ``subsystem_world_position(self)`` (ship None)."""
    from tests.helpers import oracle_subsystem_mount as osm
    return osm.subsystem_world_position(self)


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
    center = _emitter_world_position(self)   # the frozen mount (module docstring)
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
