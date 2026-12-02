"""Rigid poses for articulated ship parts (spec 2026-09-25 §3, §4.1, §6).

A pose is (R, t): R a 3x3 rotation as a tuple of ROW tuples, t a 3-tuple. It
draws a body-frame point x of the part at R·x + t. R = Rz(rz)·Ry(ry)·Rx(rx)
with angles in degrees -- rotate about body X first, then Y, then Z --
right-handed and column-vector (CLAUDE.md). R and t are about the body
ORIGIN, never the anchor: that is what lets an author move the anchor without
moving any pose (spec §2.3, option A). The anchor only shapes the SWING
between poses (`interpolate`).

All values are SHIP units, body frame. `matrix4_model` is the one converter
to the renderer's MODEL units.

THE MATH IS C (C runtime phase 2 Task 16; native/src/host/articulation_native.h
THE POSE MATH): each name below is bound to its C function, which is the
deleted Python body operand for operand (no contraction, Python's min /
max, libm's sin and cos called alone, every sum a left-to-right loop from
0.0 -- what the native articulation step, articulation_step.cc, does). The
deleted bodies' answers are recorded vectors
(tests/fixtures/part_pose_vectors.json.gz).
"""

import _dauntless_host as _h

IDENTITY = (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            (0.0, 0.0, 0.0))

#: R = Rz(rz).Ry(ry).Rx(rx), degrees.
euler_to_matrix = _h.part_pose_euler_to_matrix
#: (Its inverse, degrees, has no Python name:
#: _dauntless_host.part_pose_matrix_to_euler. At gimbal lock (|ry| = 90) rx
#: is set to 0 and rz absorbs the remaining rotation.)
pose_from6 = _h.part_pose_from6
pose_to6 = _h.part_pose_to6
apply = _h.part_pose_apply
apply_vector = _h.part_pose_apply_vector
inverse_apply = _h.part_pose_inverse_apply
is_identity = _h.part_pose_is_identity
#: The legacy hinge (spec §6): rotation about the line through `pivot`
#: along `axis`. R = rot(axis, degrees), t = pivot - R.pivot.
hinge_pose = _h.part_pose_hinge_pose
#: Spec §4.1: the part swings about `anchor` while the anchor travels
#: straight. R(u) = slerp(R0, R1, u); anchor(u) = lerp(R0.a+t0, R1.a+t1, u);
#: x(u) = R(u).(x - a) + anchor(u). Exact end poses for ANY anchor.
interpolate = _h.part_pose_interpolate
#: Column-major 4x4 for the native node transform: rotation R, and the
#: translation converted SHIP -> MODEL units (divided by `model_to_ship`).
matrix4_model = _h.part_pose_matrix4_model
