// native/src/renderer/include/renderer/ray_trace.h
#pragma once

#include <array>
#include <optional>
#include <unordered_map>
#include <vector>
#include <glm/glm.hpp>

namespace assets { struct Model; }

namespace renderer {

struct RayHit {
    glm::vec3 point{0.0f};   // World-space surface point.
    glm::vec3 normal{0.0f};  // Unit, outward-facing relative to incoming ray.
    float     t = 0.0f;      // World-space distance from origin along direction.
    int       mesh_index = -1;  // Index into Model::meshes of the hit triangle; -1 unknown.
    int       triangle = -1;    // Triangle index WITHIN that mesh (index/3); -1 unknown.
};

/// Möller–Trumbore ray-vs-triangle, double-sided (no backface culling).
/// Returns the t-value along `direction` at which the ray intersects the
/// triangle (v0, v1, v2), or std::nullopt if it misses or the intersection
/// is behind the origin / past max_dist. Intersections within ~1e-5 of the
/// origin are also rejected (self-hit guard). `direction` does not need to
/// be unit length — the returned t is in the same units as |direction|.
std::optional<float> intersect_triangle(
    glm::vec3 origin, glm::vec3 direction, float max_dist,
    glm::vec3 v0, glm::vec3 v1, glm::vec3 v2);

/// Walk every CPU-data mesh in `model`, transformed by
/// `instance_world * node_world`, and return the closest hit along the ray
/// (origin, unit direction, max_dist) — or std::nullopt for no hit.
///
/// Performs a world-space bounding-sphere coarse reject first; models whose
/// bounding sphere the ray segment misses return std::nullopt immediately.
/// The returned normal is flipped so dot(normal, direction) <= 0.
/// `node_overrides` (nullptr or empty = none) is the instance's articulation /
/// severance map — the SAME map every draw pass composes through, so what you
/// can hit matches what you can see. A triangle belonging to an overridden node
/// is tested through that node's override instead of its baked rest position; a
/// SEVERED part (the zero matrix) drops out entirely and cannot be hit at all.
///
/// This matters beyond cosmetics: `combat.py`'s `_resolve_impact_point` runs
/// this trace for every weapon hit, and part-severance attributes damage from
/// the point it returns. A raised wing that traced to the rest pose would
/// accumulate no damage and never come off.
///
/// Costs nothing when absent, which is the normal case: a Bird of Prey's rest
/// pose IS its combat pose (wings down = armed), so combat traces with an empty
/// map.
/// `exclude_meshes` (nullptr or empty = none): triangles of these mesh
/// indices are never hit — the bridge editor's "pick the surface behind"
/// (spec 2026-10-08-bridge-emitters §4).
std::optional<RayHit> ray_trace_instance(
    const assets::Model& model,
    const glm::mat4& instance_world,
    glm::vec3 origin,
    glm::vec3 direction,
    float max_dist,
    const std::unordered_map<int, glm::mat4>* node_overrides = nullptr,
    const std::vector<int>* exclude_meshes = nullptr);

/// The floating-render-origin form every mesh-query binding uses: the ray is
/// RELATIVE TO THE INSTANCE'S TRANSLATION (world origin minus the instance's
/// translation, formed in double by the caller) and only the float
/// rotation·scale `linear` (Instance::world_linear) is inverted, so a ship
/// 1e6 GU out traces with the precision of one at the origin. The returned
/// hit point is instance-relative too — add the translation back in double.
/// Otherwise identical to ray_trace_instance (which remains the general form;
/// this is it with a zero translation).
/// `exclude_meshes` (nullptr or empty = none): triangles of these mesh
/// indices are never hit — the bridge editor's "pick the surface behind"
/// (spec 2026-10-08-bridge-emitters §4).
std::optional<RayHit> ray_trace_instance_linear(
    const assets::Model& model,
    const glm::mat3& linear,
    glm::vec3 origin_rel,
    glm::vec3 direction,
    float max_dist,
    const std::unordered_map<int, glm::mat4>* node_overrides = nullptr,
    const std::vector<int>* exclude_meshes = nullptr);

/// Build `model`'s trace acceleration structure now, if no trace has yet.
/// The traces build it lazily on first use, which charged the frame of a
/// hull's first trace -- a station's first surface-normal probe at death
/// paid 7.7 ms (perf-register P-4). It is valid for the model's whole life
/// (Model::trace_accel), so the prewarm_trace_accel binding builds it at
/// spawn and in the warp preload. Main thread only, like every trace (see the threading
/// note on Model::trace_accel).
void prewarm_trace_accel(const assets::Model& model);

/// Where a hit on an articulated instance belongs: the node whose REST frame
/// it is recorded in, and the map into that frame.
struct RestAttribution {
    int       node = -1;            ///< the overridden node it is on; -1 the body
    glm::mat4 to_rest{1.0f};        ///< posed body frame -> that node's rest frame
    float     distance = 0.0f;      ///< to the nearest rest triangle, model units
    /// The winning triangle's OWN node (-1 when none was found). For a hit
    /// whose chain carries no override (`node` -1) this is the part it lies
    /// on at rest == posed: a rigged ship files it there (Ruling 7), so the
    /// hit stays on the part when the part is posed later.
    int       own_node = -1;
};

/// Which posed part a POSED body-frame point (model units) lies on, by
/// geometry (layered damage phase 4 §2.1). Every node's rest correction C
/// (node_anim.h rest_corrections) is applied to the point, and the nearest
/// REST triangle among the meshes sharing that correction wins. The answer is
/// that mesh's posed owner -- its nearest overridden ancestor, or -1 when its
/// chain carries no override -- with that C, and the triangle's own node in
/// `own_node`. Severed (zero-matrix) subtrees
/// are never chosen. Empty `overrides`: {-1, identity} without any work.
/// Box tests cannot answer this: the LC Intrepid's hull box encloses its
/// nacelles. Main thread only (the trace accel).
RestAttribution attribute_to_rest_frame(
    const assets::Model& model,
    const std::unordered_map<int, glm::mat4>& overrides,
    const glm::vec3& posed_point);

/// The REST-frame twin of attribute_to_rest_frame, for a point the writer
/// already holds in the rest frame (authored DamageTool volumes): the nearest
/// rest triangle across every mesh, with NO posed correction, answers. The
/// node is that triangle's OWN node (not its owner), so the record keeps its
/// part whatever is posed later: the frame filter compares rest corrections,
/// and a node's equals its owner's. `to_rest` is identity (no conversion).
/// Severed subtrees are never chosen. Runs with or without overrides.
RestAttribution attribute_rest_point(
    const assets::Model& model,
    const std::unordered_map<int, glm::mat4>& overrides,
    const glm::vec3& rest_point);

/// One mesh's rest-pose triangles (the trace accel's, so node transforms are
/// applied and the winding is the mesh's own) through `linear`
/// (Instance::world_linear): instance-relative, like the hits above. Empty
/// for an unknown mesh. The bridge editor's light shapes measure objects
/// with it (spec 2026-10-08-bridge-emitters §16.2).
std::vector<std::array<glm::vec3, 3>> mesh_triangles_linear(
    const assets::Model& model, const glm::mat3& linear, int mesh);

/// For a projecting bridge spot (spec
/// 2026-12-14-bridge-spot-texture-projection): one mesh's UV bounding box
/// and the area-weighted directions of increasing U and V across its
/// rest-pose triangles, through `linear` (instance-relative directions; zero
/// when the mesh has no usable UVs). A box with no area in U or V (a mesh
/// authored without UVs) is given as the whole texture, 0..1. `valid` false
/// for an unknown mesh or one with no CPU data.
struct MeshUvFrame {
    bool      valid = false;
    glm::vec2 uv_min{0.0f};
    glm::vec2 uv_max{1.0f};
    glm::vec3 u_dir{0.0f};
    glm::vec3 v_dir{0.0f};
};
MeshUvFrame mesh_uv_frame(const assets::Model& model, const glm::mat3& linear, int mesh);

}  // namespace renderer
