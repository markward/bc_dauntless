#pragma once

#include <array>
#include <cstdint>

#include "dauntless/combat/mirror.h"

// The native articulation step (native App layer Stage 3c, Task 12; spec
// docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md
// §6.1, §6.5). Implementation: native/src/combat/src/articulation_step.cc.
//
// A port of the Python articulation.tick_ship (with its state_for), bit for
// bit: the engine copy is gone (native App layer Stage 3e Task 11), the
// differential tests/integration/test_native_articulation_differential.py
// holds it to the frozen oracle's recorded fight
// (tests/fixtures/fight_articulation_vectors.json.gz). Run by the
// subsystem stage as the last piece of each ship, in roster order
// (subsystem_step.h THE ARTICULATION PIECE), where Python ran tick_ship
// before: no other piece reads a part pose.
//
// THE FEATURE IS OUR DESIGN (BC has no articulation surface); its inputs are
// SDK-driven (SetTarget, SetAlertLevel, SetPlayer, the warp state) and
// pushed by value (Task 11). Per ship:
//
//   * the rig is the ship's leaf's (Mirror::rig(art_leaf)). A ship whose
//     leaf is not resolved (art_leaf -1: no script, ShipClass_Create without
//     SetScript) or whose leaf has no rig does nothing (rigless; counted
//     nowhere);
//   * the state: the dev override (Global art_dev_override) if set; else
//     "warp" while the ship's warp engine is not WES_NOT_WARPING
//     (coll_is_warping); else, for the player (Mirror::player()), "red" /
//     "yellow" for those alert levels and "cruise" otherwise; else "red"
//     with a target (has_target), "cruise" without. The fields are read, not
//     the methods (GetTarget, GetAlertLevel, IsWarping, GetPlayer): an
//     override of those no longer steers articulation (spec §8.4, the Appc
//     contract);
//   * per rig part, tick_ship's transition machine: an in-flight transition
//     whose target POSE equals the new target only takes the new state
//     (relabel); else, if the current pose already equals the target (1e-9)
//     the transition is dropped; else a new one starts from the current pose
//     (u 0, duration transition_duration()). Then u += dt / max(duration,
//     1e-6); at u >= 1 the pose snaps to the target and the transition is
//     dropped, else the pose is interpolate(pose0, target, anchor, u);
//   * a ship whose pose moved gets its has_posed_parts flag and pose table
//     (ObjectRow::part_poses) re-derived as part_slots.h derives them (the
//     deleted native_combat._posed_flag / _push_pose_table did): the flag is
//     1 iff some pose is off
//     is_identity; the table, empty at 0, is one entry per rig part (rig
//     order) and then every other posed name (sorted), each with its
//     identity and detached (art_detached) bits.
//
// Severed parts are stepped like the rest (tick_ship never skipped them);
// only the table's detached bit, and the render push, honour them.
//
// THE REFUSALS (counted per ship and step, logged once by Python; the ship
// does nothing that step, its state untouched; spec §1 refusal rule):
//   RIG    its leaf's rig could not be encoded by Python (push_rig);
//   STATE  its state is marked unrepresentable (unreachable since T20 slice
//          20-G5b deleted the mark's only writer, the TEST-ONLY
//          combat_set_art_state_unrepresentable): a counted guard, since
//          the C pose-table writers (articulation_native.cc) raise TypeError
//          for a value they cannot encode, as the deleted OwnedPoseMap setter
//          did (Stage 3c Task 13);
//   MATH   the step would raise in Python: in practice `_dist`'s square
//          overflowing (a pose ~1e154 GU away); the square roots and
//          divisions are checked too, though _to_quat's branches keep them
//          safe for finite values and a NaN never raises.
// None of them occurs in stock play.

namespace dauntless::combat::articulation {

enum class ArtRefusal : int32_t { RIG = 0, STATE, MATH, kCount };
const char* art_refusal_name(ArtRefusal r);

// What one ship's step did.
struct ArtStepResult {
    bool stepped = false;       // the ship has a rig: the machine ran
    bool moved = false;         // a part's pose changed (tick_ship `moved`)
    bool flag_flipped = false;  // has_posed_parts changed
    bool written = false;       // the state changed at all (moved, a
                                // transition dropped, the dicts created):
                                // TEST-ONLY, no caller reads it (the
                                // gtests pin the state write it gates)
    int32_t refusal = -1;       // an ArtRefusal, or -1
};

// One ship's step (`ship` an Object handle; a stale one does nothing).
ArtStepResult step(Mirror& m, int64_t ship, double dt);

// ── The math (part_pose / articulation, Python-exact; exposed for the
// gtests). `raised` is set when the Python would raise (the MATH refusal);
// the value returned is then meaningless. ─────────────────────────────────
using Quat = std::array<double, 4>;  // (w, x, y, z)
Quat to_quat(const RigPose& pose, bool& raised);
RigPose from_quat(const Quat& q);
Quat slerp(const Quat& q0, Quat q1, double u, bool& raised);
RigPose interpolate(const RigPose& pose0, const RigPose& pose1,
                    const Vec3& anchor, double u, bool& raised);
Vec3 apply(const RigPose& pose, const Vec3& x);
bool poses_equal(const RigPose& a, const RigPose& b);
bool is_identity(const RigPose& pose);
double rot_angle(const RigPose& a, const RigPose& b);
double dist(const Vec3& a, const Vec3& b, bool& raised);
double transition_duration(const RigPart& part, const RigPose& current,
                           const RigPose& target, bool& raised);

}  // namespace dauntless::combat::articulation
