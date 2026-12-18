// native/src/host/mesh_queries.h
//
// The mesh-query binding bodies of host_bindings.cc, for another unit
// (native App layer Stage 9+10 Task C3: damage_queues.cc lays the damage
// queues' records through them; spec docs/superpowers/specs/2026-11-19-
// native-app-stage9-10-design.md §6.2 C3). ONE body each: the pybind
// bindings of the same name (ray_trace_mesh, hull_damage_add,
// damage_decal_add, breach_burst, world_to_body) call these, so a record
// laid from C is laid exactly as one laid from Python. Every point is
// INSTANCE-RELATIVE (a world point minus instance_translation, formed in
// double by the caller); the narrowing to float is the caller's, as
// pybind's float caster narrows a Python float (a C cast of the double).
//
// Defined in host_bindings.cc (they read g_world and the loaded models).
// Main thread, the GIL held.
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include <utility>

#include "scenegraph/instance.h"

namespace dauntless::host::mesh_queries {

// ── The model's parts (C runtime phase 2 Task 16: articulation_native.cc's
// attribution table, and the model_nodes / instance_model bindings: one
// body each). ────────────────────────────────────────────────────────────────

// instance_model(id): the model handle behind the instance, 0 when absent.
scenegraph::ModelHandle instance_model(scenegraph::InstanceId id);

// model_nodes(id)'s entries: every named node with geometry, bounds in SHIP
// units (each a float product x * 0.01f, widened). Empty for a stale id or
// an unloaded model.
struct PartBounds {
    std::string name;
    std::string parent;
    bool candidate = false;
    double lo[3] = {0.0, 0.0, 0.0};
    double hi[3] = {0.0, 0.0, 0.0};
};
std::vector<PartBounds> instance_parts(scenegraph::InstanceId id);

// The candidate part (renderer::model_parts) whose rest-pose
// triangles lie nearest `point` (SHIP units: each narrowed to float, then
// * 100.0f), or "" when the model is not loaded or has no part geometry.
std::string nearest_part(scenegraph::ModelHandle model, const float point[3]);


using V3d = std::array<double, 3>;

// instance_translation(id): the instance's double VIEW-space hit-pose
// translation (the sim pose), or nullopt for a stale id.
std::optional<V3d> translation(scenegraph::InstanceId id);

// ray_trace_mesh(id, origin, direction, max_dist, rest_pose): the hit's
// INSTANCE-RELATIVE point and normal (floats, widened) and t, or nullopt on
// a miss. Throws combat::StaleInstance (a std::runtime_error; the binding's
// RuntimeError) for a stale id, std::runtime_error for no model handle.
struct Hit {
    V3d point{};
    V3d normal{};
    double t = 0.0;
};
std::optional<Hit> ray_trace(scenegraph::InstanceId id, const float origin[3],
                             const float direction[3], float max_dist,
                             bool rest_pose);

// hull_damage_add(id, point, normal, radius, wear, kind, rest_frame): a
// stale id or a kind other than 1 / 3 is dropped silently.
void hull_damage_add(scenegraph::InstanceId id, const float point[3],
                     const float normal[3], float radius, float wear,
                     std::uint32_t kind, bool rest_frame);

// hull_damage_add_body(id, body_point, body_normal, radius, wear, kind,
// rest_frame): the point and normal already in the (posed) body frame, the
// radius game units (Stage 9+10 Task D5: the binding's body, for
// hit_present.cc's pending wear). Dropped as hull_damage_add drops.
void hull_damage_add_body(scenegraph::InstanceId id, const float point[3],
                          const float normal[3], float radius, float wear,
                          std::uint32_t kind, bool rest_frame);

// The instance's sim source VIEW offset (set_instance_sim_source's: the
// frames.view_offset host_loop pushed with its translation, zero for None),
// or nullopt for a stale id (Stage 9+10 Task D5: HIT_PRESENT's _mesh_xyz).
std::optional<V3d> view_offset(scenegraph::InstanceId id);

// damage_decal_add(id, point, normal, radius, intensity, weapon_class, time,
// world_tangent, dent): a stale id or a class above 2 is dropped silently.
void damage_decal_add(scenegraph::InstanceId id, const float point[3],
                      const float normal[3], float radius, float intensity,
                      std::uint32_t weapon_class, float time,
                      const float tangent[3], float dent);

// breach_burst(id, body_point_gu, radius_gu): a stale id is dropped.
void breach_burst(scenegraph::InstanceId id, const float body_point_gu[3],
                  float radius_gu);

// shield_hit(id, point, (0, 0, 0, 0), intensity, radius): the shield splash
// push (the shield_hit binding's body, push_shield_hit), rgba the ship's
// default ShieldGlowColor; for the K2 drain's presentation (Stage 9+10 Task
// E1, k2_present.h). Headless (no shield pass) or a stale id: dropped.
void shield_hit(scenegraph::InstanceId id, const float point[3],
                float intensity, float radius);

// world_to_body(id, point, normal, drawn): the body-frame point and normal
// (floats, widened) on the sim pose (the drawn pose with `drawn`, pick tools
// only), or nullopt for a stale id.
std::optional<std::pair<V3d, V3d>> world_to_body(scenegraph::InstanceId id,
                                                 const float point[3],
                                                 const float normal[3],
                                                 bool drawn = false);

}  // namespace dauntless::host::mesh_queries
