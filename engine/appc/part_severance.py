"""Appendage severance — a named part shears off once it has absorbed its share.

Phase 2a of `docs/superpowers/specs/2026-09-23-ship-part-articulation-design.md`.

WHY THIS EXISTS, rather than leaving severance to voxel connectivity. Measured
live: a Bird of Prey's wing cannot be shot off. Connectivity runs on the UNION
of body and wing, and the wing root is EMBEDDED in the hull — at the wing's
narrowest slab (|x| 0.225) the body itself still reaches |x| 0.228. The first
genuinely wing-only cross-section is 39x32 model units, which needs two
maximum-size carves (30 units across) placed precisely side by side, and they
would not even merge — the merge radius is ~9 units. So the weak point is both
invisible and, in practice, unhittable.

That made the mechanic unusable: a player shoots the wing, and the wing is the
one place that can never detach it. So severance of APPENDAGES is attributed
and threshold-based here, while the HULL keeps voxel connectivity
(`hull_breakup`) for emergent chunks. Neither replaces the other.

WHAT A PART TOTAL IS. Damage attributed to a part is an ATTRIBUTION, not a
second HP pool: the hit does its normal hull damage as well. The total only
decides when the part gives way. It is cumulative and never decays — chip at a
wing across a whole battle and it still comes off.
"""

from __future__ import annotations

import _dauntless_host as _h


# A point inside exactly one part box resolves to that part. Otherwise the
# nearest box must be 5x closer than the runner-up (the attribution margin,
# articulation_native.cc kAttributionMargin), or the hit is unattributed (the
# body). Same rule and same constant the hardpoint->part assignment uses, so
# the two never disagree about what "on the wing" means.

# ⚠️ TWO UNIT SYSTEMS MEET IN THIS MODULE. Getting them confused is not a
# hypothetical: it shipped, and attribution never fired once.
#
#   * `articulation.part_boxes_for`'s derived boxes and subsystem
#     `GetPosition()` are in SHIP units (what hardpoint files author: a BoP
#     wingtip is x = 1.008).
#   * `host_io.world_to_body` returns the body frame in MODEL units -- it
#     inverts the instance world matrix, which carries BC_MODEL_SCALE, so the
#     SAME wingtip comes back as x = 100.8.
#
# One is 100x the other. A model-units point tested against a ship-units box
# lands nowhere near it and silently attributes to nothing, which is
# indistinguishable from "the player missed".
#
# So: `part_for_point` and its posed twin `part_for_live_point` are the
# SHIP-units primitives, and `record_hit` converts on the way in. Anything
# else calling either must already hold ship units --
# `_destroy_subsystems_on_part` does, which is exactly why the subsystem half
# worked while the damage half never did.
# MODEL_TO_SHIP (= BC_MODEL_SCALE, host_loop: a MODEL-units value x this is
# SHIP units -- record_hit does exactly that) is C's, named below.


# ── Attribution: which part a point is on (C runtime phase 2 Task 16) ──────
# THE RULES ARE C (native/src/host/articulation_native.h THE ATTRIBUTION
# TABLE), each the deleted Python body operand for operand; the per-leaf
# part boxes, the model handle and the model's authored-point answers are
# the table's, learned at realize (articulation.part_boxes_for).
#
# part_for_point(leaf, point, iid=None): which part a body-frame point in
#   SHIP UNITS belongs to, or None (unattributed: the safe answer). Inside
#   exactly one box wins outright; inside SEVERAL is ambiguous (None) -- the
#   norm near the hull, because a BoP's wing boxes overlap the body box by
#   design; outside every box, the nearest wins only by a decisive margin
#   (kAttributionMargin, 5.0). `iid` matters only the first time a leaf's boxes
#   are derived.
#
# part_for_mount(leaf, point, iid=None): which part an AUTHORED point is on
#   -- a hardpoint mount, an emitter light, a running light -- or None. THE
#   one rule for that question: `articulation.part_transform_point`,
#   `_destroy_subsystems_on_part` and `host_loop._part_pose_at` all call it,
#   so a weapon, its glowing light and its fate when the part is shot off
#   can never disagree. It asks the model's geometry (the part whose
#   rest-pose triangles are nearest: renderer::nearest_model_part), cached
#   per (leaf, point rounded to 6 places) for the process; the box rule
#   until a model is known for the leaf or when the model gives no answer
#   (fallbacks are not cached). Weapon HITS keep the box rule: a hit point
#   is arbitrary, not authored. ⚠️ KNOWN LIMITATION (articulation spec
#   OQ-13): reliable for points on a part's skin, a guess for INTERIOR
#   points; the fix is explicit membership, physical_parents.
#
# part_for_live_point(ship, point, iid=None): the posed-space twin of
#   part_for_point. The boxes are REST pose but a point from the running game
#   is POSED, so THE QUERY MOVES, NOT THE BOXES: the rest test first, then
#   per posable part (articulation.posed_part_names) the point pulled back
#   through THAT part's inverse current pose, claimed only when it lands on
#   its OWN box. ⚠️ DETACHED PARTS ARE NOT SKIPPED (unlike
#   part_transform_point): `sever` marks the part detached BEFORE it
#   silences emitters, and record_hit asks about the part that just came off.
part_for_point = _h.art_part_for_point
part_for_mount = _h.art_part_for_mount
part_for_live_point = _h.art_part_for_live_point


#: detached_parts(ship): names of parts already shed by `ship` (its
#: `_parts_detached` set, made on first use). is_detached(ship, part_name).
#: C (death_native.h THE DETACHED PARTS; C runtime phase 2 Task 12 slice 3,
#: carry T16: articulation_native asks the C function, never this name).
detached_parts = _h.death_detached_parts
is_detached = _h.death_is_detached


# ── The severance (C runtime phase 2 Task 12 slice 3d) ─────────────────────
# THE RULES ARE C (native/src/host/breakup_native.h THE SEVERANCE), each the
# deleted Python body statement for statement, in its order. Python callers
# keep these names; native callers call the C functions.
#
# record_hit(ship, iid, body_point_model, absorbed_hull): attribute
#   `absorbed_hull` to the part the hit landed on and return the part name
#   that just SHEARED OFF, or None. `body_point_model` is a
#   `host_io.world_to_body` result (body frame, MODEL units), converted to
#   ship units by MODEL_TO_SHIP; attribution through part_for_live_point
#   (the hit arrives where a deflected wing is DRAWN). The total is an
#   ATTRIBUTION, not a second HP pool, cumulative, never decaying (the
#   ship's `_part_damage` dict); the part shears at its threshold x max
#   hull. Under --developer each quarter of the way is printed once
#   ("[severance] ..."): attribution is invisible from outside. A hull with
#   no authored detachable parts returns before any geometry is touched.
# damage_on(ship, part_name): the damage attributed to the part so far.
# sever(ship, iid, part_name): detach the part; the part name, or None if
#   it was already gone. In order: marked detached FIRST (a re-entrant hit
#   cannot sever it twice), the native pose table / articulation row /
#   collision pieces pushed, its subsystems destroyed (SetCondition(0.0)
#   for every mount physical_parents puts on the part), the particle
#   controllers on it silenced (identity on `_emit_from`, or the ship at an
#   `_emit_pos` attributing to the part: every real hull emitter is attached
#   to the SHIP), then part_detach_render.detach, best-effort (headless has
#   no renderer).
# _mounted_subsystems(ship, keep_raising=False): (subsystem, body-frame
#   mount) for every subsystem with an authored position (the hull
#   excluded); keep_raising keeps one whose GetPosition raises as
#   (sub, None) (native_combat._mount_order hands such a hit back).
# authored_mount_subsystem(ship, point, eps=1e-5) / is_authored_mount: the
#   subsystem whose authored mount is `point` bit for bit within eps
#   (weapon_geometry.cc target_offset_world: a LOCK's offset vs a plain
#   point).
# _destroy_subsystems_on_part(ship, part_name, iid=None): the killed list.
# reset_ship(ship): forget a ship's part damage and detachments.
MODEL_TO_SHIP = _h.SEVERANCE_MODEL_TO_SHIP
record_hit = _h.severance_record_hit
damage_on = _h.severance_damage_on
sever = _h.severance_sever
_mounted_subsystems = _h.severance_mounted_subsystems
authored_mount_subsystem = _h.severance_authored_mount_subsystem
is_authored_mount = _h.severance_is_authored_mount
_destroy_subsystems_on_part = _h.severance_destroy_subsystems_on_part
reset_ship = _h.severance_reset_ship
