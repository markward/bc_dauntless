// native/src/host/combat_geometry_bindings.h
//
// THE COMBAT GEOMETRY'S TEST BINDINGS (combat_geometry_bindings.cc;
// C runtime phase 2 hygiene, Task 3 slice 3.12): weapon_geometry.h,
// beam_geometry.h, projectile_geometry.h, beam_trace.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

#include "dauntless/combat/mirror.h"   // Vec3

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace combat_geometry_bindings {
// An xyz 3-tuple of doubles (the scope-local lambda `vec` until Task 3
// slice 3.12). Owned here; k2_beam_bindings.cc's combat_k2_rests uses it
// too (Ruling H-30).
pybind11::tuple vec(const dauntless::combat::Vec3& v);
// combat_test_subsystem_world_position, combat_test_shield_face,
// combat_test_mount_memo_size, combat_test_resolve_aim_world,
// combat_test_resolve_bank_aim_world, combat_test_emitter_in_arc,
// combat_test_emitter_forward_world, combat_test_target_offset_world,
// combat_test_authored_mount, combat_test_mount_position,
// combat_test_resolve_torpedo_aim_point, combat_test_in_torpedo_cone,
// combat_test_solve_pulse_launch_direction,
// combat_test_target_within_range_gu, combat_test_can_fire,
// combat_test_weapon_system_offline, combat_test_resolve_bank_aim_world_at,
// combat_test_phaser_aim_point, combat_test_strip_emit_position,
// combat_test_accumulate_dwell, combat_test_take_dwell,
// combat_test_ray_sphere_entry, combat_test_world_radius,
// combat_test_shields_block, combat_test_shield_bubble_entry,
// combat_test_bubble_bound_radius, combat_test_sphere_hit,
// combat_test_advance_torpedo, combat_test_steer_point,
// combat_test_guide_torpedo, combat_test_guide_torpedo_resume.
void install(pybind11::module_& m);
// combat_test_resolve_hit_point, combat_test_narrow,
// combat_test_pybind_narrow.
void install_trace(pybind11::module_& m);
}  // namespace combat_geometry_bindings
