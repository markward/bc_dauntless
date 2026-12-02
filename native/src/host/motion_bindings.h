// native/src/host/motion_bindings.h
//
// THE MOTION STAGE'S BINDINGS (motion_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): kernel M (motion_step.h), the published
// poses (published_poses.h) and the tractor force (tractor_force.h).
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// combat_motion_step's modes (native_motion._START, _NEXT, _RESUME_AT, _END).
// (Task 15 flies the motion walk's warp rows natively: no resume modes; the
// subsystem stage keeps Next.) Owned here (Ruling H-30): the subsystem
// stage's roster walk (subsystem_stage_bindings.cc) reads them too. A
// constexpr int: internal linkage, as in host_bindings.cc's anonymous
// namespace before.
constexpr int kMotionWalkStart = 0, kMotionWalkNext = 1, kMotionWalkEnd = 3;

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace motion_bindings {
// combat_impulse_fractions, combat_motion_constants, combat_motion_trace,
// combat_motion_step, combat_rock_drift_step, combat_motion_step_rows.
void install_step(pybind11::module_& m);
// combat_motion_publish, combat_motion_published,
// combat_motion_published_clear, combat_motion_published_close,
// combat_motion_published_open, combat_pose_read.
void install_publish(pybind11::module_& m);
// combat_tractor_force_step.
void install_tractor(pybind11::module_& m);
}  // namespace motion_bindings
