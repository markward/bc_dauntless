"""Per-ship PART ARTICULATION — named NIF part nodes moved through authored poses.

SPIKE (2026-09-23), visual-only. BC never did this: `BirdOfPrey.py` is a plain
LOD load, its hardpoint file is stock subsystems, and the wing nodes carry
`Controller: None` — there is no keyframe data anywhere in the asset. Every
number here is a DESIGN CHOICE, not a recovered BC value.

What the NIF does give us is a clean part split. BC ship models are three
levels deep and uniform across the fleet::

    Scene Root                (NiNode)
    +-- left wing             (NiNode)   <-- a PART: the only thing we rotate
    |   +-- __NDL_MultiMtl_Node (NiNode) <-- 3ds Max exporter marker
    |       +-- left wing:3   (NiTriShape)  <-- geometry, NOT a Model::Node
    |       +-- left wing:4   (NiTriShape)

Only `NiNode` blocks become `assets::Model::Node` (model_build.cc `walk()`
early-returns on anything else), so the `:N` geometry leaves never appear in
the node array at all. A part is therefore "a named child of Scene Root that
is not `__NDL_MultiMtl_Node`" — which is what makes addressing one by name
safe.

WHY THE POSE AND ANCHOR MUST BE AUTHORED. Every part node in BirdOfPrey.nif carries the
IDENTICAL local translation (0, -56.3314, -6.3288) — the shared 3ds Max scene
origin, not a hinge. Rotating a wing node in place would swing it about a
point common to the whole ship. The NIF cannot tell us where the hinge is, and
it cannot tell us that `left wing01` is the STARBOARD wing (that name is a Max
clone suffix, not anatomy — its geometry spans X +12.4..+102.6). Both facts
have to be AUTHORED, which is what the SPV's Model Parts pane is for.

WHERE THE DATA LIVES — IN THE HARDPOINT FILE, NOT HERE. This module owns no
rig data at all. A ship's parts are `ArticulatedPartProperty` templates
registered by its own hardpoint file — for stock hulls, a `__parts__` block in
the machine-owned `engine/appc/hardpoint_overrides.py`, which the SPV
regenerates on save — and snapshotted per hardpoint leaf by
`articulated_part.parts_for_leaf`. `rig_for` below is a thin case-insensitive,
None-safe wrapper over that lookup. (The hand-authored `_RIGS` dict this
module used to carry, and the docstring that explained why it lived here
rather than in `hardpoint_overrides.py`, are both gone — the arrangement is
now exactly the inverse.)

FOUR STATES, EACH A FULL POSE. Each part authors one rigid POSE per state --
"cruise", "yellow", "red", "warp" (`articulated_part.STATES`) -- a rotation R
and a translation t (`part_pose`, spec 2026-09-25). There is no 0..1
deflection scalar anywhere. Per sim tick the native articulation step (the
subsystem stage's last piece, articulation_step.cc; the Python `tick_ship`
it ported was deleted in native App layer Stage 3e Task 11; its
recorded fights are tests/fixtures/fight_articulation_vectors.json.gz)
advances each part's TRANSITION
toward `art_target_pose(part, <the ship's state>)` and stores the result in the
ship's pose state ({part name: (R, t)}, its native record's) -- the single
source every reader of a live pose consults, via `pose_for_part`.

The state rule (see "THE STATE RULE" below) is deliberately ASYMMETRIC: the
player keys off alert level, an NPC off whether it has a target. BC never
takes an NPC off Red Alert (measured on the real exe), so its alert level
carries no signal. Warp outranks both.

FRAME AND MATH. A pose is in the part node's PARENT space. Scene Root is
identity in every BC ship NIF, so that is just model space. Poses and the
part's `anchor` are AUTHORED and STORED in SHIP units (model / 100), matching
the derived per-part boxes (`part_boxes_for`) and subsystem mounts; the
translation is converted to the raw-model frame at exactly one place, the C++
call site `host_loop._sync_ship_articulation`, via
`part_pose.matrix4_model(pose, MODEL_TO_SHIP)`. A rotation is unit-agnostic.
The override replaces the node's own local transform::

    local' = M(pose) . local

where M draws a body point x at R.x + t. The identity pose is the pose the
NIF ships in; its matrix is identity, so the native override map stays EMPTY
and the render is byte-identical to an unarticulated ship. For the Bird of
Prey "red" is unset (identity), which is why combat rendering is unchanged.
That is BoP-specific authoring, NOT a rule of this module: another hull may
author a non-identity red.

A TRANSITION (spec §4.1) runs over the part's `transition_seconds`: the part
rotates (slerp) about its `anchor` while the anchor travels straight between
its start and end positions (`part_pose.interpolate`) -- a swing, not a
slide. A state change mid-transition starts a new transition from the
CURRENT pose, so a part never snaps back. For a legacy hinge (anchor on the
axis) this is exactly the old linear angle ease.

THE SAME POSE, IN THREE PLACES, and they must agree or the ship lies:

  * the DRAWN mesh -- `host_loop._sync_ship_articulation` pushes the pose's
    matrix to `set_instance_node_transform`;
  * a MOUNT that must follow its part (beam origins, SPV pins, lights) --
    `part_transform_point` / `part_transform_vector`, the same R.x + t;
  * a QUERY against a REST-baked structure (the derived per-part boxes) --
    `part_severance.part_for_live_point` applies the INVERSE pose to the
    QUERY instead, because the boxes cannot move.

THE QUERIES ARE C (C runtime phase 2 Task 16; native/src/host/
articulation_native.h THE QUERIES, THE SHIP'S LEAF): every name below is
bound to its C function, the deleted Python body operand for operand. The
ship's leaf and pose state are its native record's members (no attribute
holds them); the dev override is the native step's global; the per-leaf
part boxes and model, learned at realize, are the attribution table's
(part_boxes_for).
"""

from __future__ import annotations

import _dauntless_host as _h


# Multiply a MODEL (raw NIF) unit by this to reach a SHIP (hardpoint-authored)
# unit -- = BC_MODEL_SCALE. The one call site that needs the OPPOSITE
# direction, host_loop._sync_ship_articulation, therefore DIVIDES a ship-units
# pose translation by this constant (inside `part_pose.matrix4_model`) to reach
# model units for the C++ node-transform call.
MODEL_TO_SHIP = 0.01


# ── The rig ──────────────────────────────────────────────────────────────────
# Keyed by HARDPOINT LEAF (the `HardpointFile` value in the ship's
# GetShipStats), matching `hardpoint_overrides.apply(leaf)`. See
# `articulated_part`'s docstring for why the per-leaf result is a SNAPSHOT
# rather than a live query.

#: The articulation parts for a hardpoint leaf, or () if none.
rig_for = _h.art_rig_parts
# Same lookup under the name Task 3/4 already call it by
# (`articulated_part.parts_for_leaf`).
parts_for_leaf = rig_for


def parts_for_ship(ship) -> tuple:
    """Articulation parts for `ship` (ArticulatedPartProperty instances), or
    () when it has no rig."""
    return rig_for(leaf_for(ship))


# ── Four-state model ─────────────────────────────────────────────────────────
#
# A CURRENT POSE per part, carried toward the authored pose of one of
# `articulated_part.STATES` ("cruise", "yellow", "red", "warp") by a
# transition (spec 2026-09-25 §4.1). An interrupted transition starts a new
# one from wherever the part already is.
#
# THE STATE RULE (the native step's state_for, articulation_step.cc; our
# design, BC has no articulation): the dev override if set; else "warp"
# while the ship's warp engine is warping (warp outranks alert level: wing
# position is a FLIGHT configuration, so a ship running under fire is still
# in its travel shape); else the player by its alert level (red, yellow,
# else cruise); else an NPC by whether it has a target ("red" with one, else
# "cruise"). NPCs never show "yellow": BC never takes an NPC off Red Alert,
# so its alert level carries no signal. Measured, not assumed (stbc-oracle
# bible s13 N2).

#: Every part name `ship` may be drawn posed by: its rig's parts, in rig
#: order, then any other posed name, sorted. The second group exists for
#: the Ship Property Viewer, which forces a pose by NAME (`force_part_pose`)
#: on a part no hardpoint file has rigged yet.
posed_part_names = _h.art_posed_part_names

#: The pose `part` should reach at `state` -- `part.pose_for(state)`, the
#: NIF pose (identity) for a state its author left unset: the transition
#: target (`time_to_reach`) and the SPV's FORCED pose (`force_pose`). No
#: Python name: _dauntless_host.art_target_pose(part, state).

#: `ship`'s current pose (R, t) for `part` (a part or a part NAME), SHIP
#: units: identity (the NIF pose) for a part it holds no pose for.
pose_for_part = _h.art_pose_for_part

#: `ship`'s in-flight transitions, {name: (pose0, target state, u,
#: duration)}: a FRESH dict ({} for none).
transitions_of = _h.art_transitions_of

#: Seconds until every part of `ship` has settled at its pose for `state`
#: -- the slowest part's remaining transition, by the native step's rule.
#: 0.0 for an unrigged ship, or while the dev override pins the parts. The
#: warp sequence holds its pre-burst boost on this so a ship never jumps
#: while its parts are still swinging into the warp pose. The travel's C
#: callers (a flight's or dash's parts hold, warp._parts_warp_time) call the
#: C body directly: a patch of this attribute reaches Python callers only.
time_to_reach = _h.art_time_to_reach

#: Hardpoint leaf for `ship`, resolved once (its ship script's GetShipStats)
#: and kept on the ship ("" for a ship whose script cannot be resolved:
#: that keeps too).
leaf_for = _h.art_leaf_for


# ── Dev override ─────────────────────────────────────────────────────────────
# A forced STATE that outranks the alert/target-driven target, so the poses
# can be judged at a frozen state instead of only in passing. None = follow
# the state rule. Dev-only by construction: the only caller is a dev
# keybinding, which `dev_mode` never registers outside --developer.

#: Force every rigged ship to `state` (one of `articulated_part.STATES`),
#: or None to release back to the state rule (ValueError for another).
set_dev_override = _h.art_set_dev_override
dev_override = _h.art_dev_override


def reset() -> None:
    """Drop dev state. Currently called only from the test fixture
    (tests/conftest.py) -- there is no mission-swap call site yet, so a dev
    override left set by a --developer session would otherwise survive a
    mission swap in a live run."""
    set_dev_override(None)


# ── Forced poses (the SPV's event edges) ─────────────────────────────────────
# WHY THESE EXIST, AND WHY THEY ARE EVENT-EDGE CALLS. The ship's pose state
# is the ONE source every reader of a live pose consults -- the render sweep
# (`host_loop._sync_ship_articulation`), every mount (THE MOUNT,
# `_dauntless_host.subsystem_world_position`, through the C
# `part_transform_point`), the
# derived-box queries (`part_severance.part_for_live_point`) and the SPV
# overlays. The native articulation step normally owns it. But the Ship
# Property Viewer FREEZES THE SIM, so the step never runs while it is open.
# Shipping a forced pose down the RENDER path instead is what produced the
# live bug these replace: the hull drew its wings down at the forced anchor
# pose while every disruptor-cannon pin floated at its stale raised
# position. So the forced pose is applied to the shared state, at the SPV's
# own event edges -- an explicit, named, dev-only mutation on the sim side.
# NOT for the per-frame render path. Harmless when the sim is NOT frozen:
# the next step transitions on from wherever the parts are. Each drops
# every in-flight transition, then re-pushes the pose table and notifies
# the pose sink. A ship that is no ObjectClass (a prop, a test double)
# keeps its own attributes.

#: SNAP every rigged part of `ship` to `state` NOW (None: the NIF pose,
#: every part at IDENTITY; a name the SPV posed outside the rig drops back).
force_pose = _h.art_force_pose
#: SNAP ONE part (by name; it need NOT be in the rig) to `pose` and every
#: rigged part to IDENTITY.
force_part_pose = _h.art_force_part_pose
#: SNAP every part named in `poses_by_name` ({name: pose}) to its pose and
#: every OTHER rigged part to IDENTITY (the dict is REBUILT, not merged).
force_state_poses = _h.art_force_state_poses


# ── Part geometry and detachability (phase 2a) ───────────────────────────────
# Per-part AABBs in SHIP/BODY units (model NIF units / 100 -- BC_MODEL_SCALE is
# 0.01, so hardpoint positions and these boxes share one frame), DERIVED
# from the model, not authored: learned PER LEAF from the first real render
# instance any caller hands `part_boxes_for` (ship realize does:
# `host_loop._cache_ship_hull_pieces`), with the leaf's model handle, which
# `part_severance.part_for_mount` asks. {} headless or before any instance
# of the leaf has realized: attribution degrades to "unattributed".

#: Per-part AABBs (ship units) for a hardpoint leaf ({} when there is
#: nothing to derive them from yet); `iid` a render instance of that leaf.
part_boxes_for = _h.art_part_boxes_for
#: The loaded model handle for `leaf`, or None: no Python name,
#: _dauntless_host.art_leaf_model(leaf).
#: {part name: hull fraction that shears it} for a leaf, or {}.
detachable_for = _h.art_detachable_for

#: Where a body-frame point (SHIP units) ends up once its part has
#: articulated: (ship, point, part=None, *, authored=True, prop=None).
#: Identity for a ship with no rig, a point on no articulated part, a
#: detached part and the identity pose (the point itself is returned).
#: `part` names the part when the caller knows it; `authored` (default
#: True) attributes an authored mount by `part_severance.part_for_mount`,
#: False keeps the box rule (`part_for_point`); `prop`'s SET physical
#: parent decides the part instead (`physical_parents.part_for_property`).
part_transform_point = _h.art_part_transform_point
#: Where a body-frame DIRECTION points once part `part_name` has
#: articulated: the pose's rotation, no translation (vec itself when
#: unchanged).
part_transform_vector = _h.art_part_transform_vector
