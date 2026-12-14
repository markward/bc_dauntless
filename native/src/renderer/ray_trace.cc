// native/src/renderer/ray_trace.cc
#include "renderer/ray_trace.h"
#include <renderer/node_anim.h>
#include <cmath>

#include <algorithm>
#include <cassert>
#include <limits>
#include <memory>
#include <vector>

#include <assets/mesh.h>
#include <assets/model.h>
#include <glm/gtc/matrix_inverse.hpp>

#include "renderer/aabb.h"

namespace renderer {

std::optional<float> intersect_triangle(
    glm::vec3 origin, glm::vec3 direction, float max_dist,
    glm::vec3 v0, glm::vec3 v1, glm::vec3 v2)
{
    constexpr float kDetEps = 1e-7f;  // |det| reject for parallel / degenerate triangles.
    constexpr float kTMin   = 1e-5f;  // t reject for self-hits at the origin.
    const glm::vec3 e1 = v1 - v0;
    const glm::vec3 e2 = v2 - v0;
    const glm::vec3 p  = glm::cross(direction, e2);
    const float det = glm::dot(e1, p);
    if (std::abs(det) < kDetEps) return std::nullopt;
    const float inv_det = 1.0f / det;
    const glm::vec3 s = origin - v0;
    const float u = glm::dot(s, p) * inv_det;
    if (u < 0.0f || u > 1.0f) return std::nullopt;
    const glm::vec3 q = glm::cross(s, e1);
    const float v = glm::dot(direction, q) * inv_det;
    if (v < 0.0f || u + v > 1.0f) return std::nullopt;
    const float t = glm::dot(e2, q) * inv_det;
    if (t < kTMin || t > max_dist) return std::nullopt;
    return t;
}

namespace {

struct WorldSphere { glm::vec3 center; float radius; };

/// One triangle, already baked out of node-local space into MODEL space.
///
/// The pre-bake is what lets a single BVH span the whole model. The old loop
/// transformed the RAY into each mesh's local space instead -- one matrix
/// inverse per mesh per ray -- and could not share an acceleration structure
/// across meshes, because every mesh sat in a different space.
struct TraceTri {
    glm::vec3 v0, v1, v2;
    /// Model node this triangle was baked from. Needed only when an instance
    /// carries node overrides: the triangle is then in the WRONG place (it was
    /// baked at the rest pose) and must be re-tested through that node's
    /// override instead. -1 means unknown, which is treated as never overridden.
    int node = -1;
    /// Source mesh and its triangle index, for picking.
    int mesh = -1;
    int tri = -1;
};

/// Binary BVH node over TraceAccel::tris, in a flat array.
/// Internal: count == 0, left child at index + 1, right child at `right`.
/// Leaf:     count  > 0, triangles are tris[first .. first + count).
struct BvhNode {
    glm::vec3 lo{0.0f};
    glm::vec3 hi{0.0f};
    int first = 0;
    int count = 0;
    int right = 0;
};

struct TraceAccel {
    std::vector<TraceTri> tris;    // model space
    std::vector<BvhNode>  nodes;
    glm::vec3 aabb_center{0.0f};
    glm::vec3 aabb_half{0.0f};
};

constexpr int kLeafTriangles = 8;   // below this a linear test beats another split
constexpr int kMaxBvhDepth   = 40;  // hard stop; degenerate geometry must not recurse forever

/// Traversal stack depth. The bound is NOT `2 * kMaxBvhDepth` (that was the
/// old comment here, and it was arithmetically false: 2 * 40 = 80 > 64 -- the
/// array was safe, but not for the stated reason, and anyone raising the depth
/// while trusting that line would have smashed the stack with no bounds check
/// in sight).
///
/// The real bound comes from the push-2/pop-1 shape of the loop below. Let
/// `s` be the stack size immediately AFTER popping a node at depth `d`.
/// Induction: the root is popped at s = 0 = d. Processing an internal node
/// pushes 2 (s+2) and immediately pops its LEFT child, at depth d+1 with
/// s+1 <= (d+1); its RIGHT child is popped later, once everything deeper has
/// drained, at exactly s <= d <= d+1. So s <= d always, and peak occupancy is
/// s + 2 <= d + 2. build_bvh only creates internal nodes at depth
/// <= kMaxBvhDepth - 1 (it makes a leaf at kMaxBvhDepth), so the peak is
/// kMaxBvhDepth + 1.
///
/// Static-asserted rather than merely written down, so raising kMaxBvhDepth
/// past this array fails the build instead of corrupting the stack. (Real
/// depth with the median split is ~12; the headroom is for pathological
/// geometry.)
constexpr int kTraversalStack = 64;
static_assert(kTraversalStack >= kMaxBvhDepth + 1,
              "traversal stack must hold peak occupancy kMaxBvhDepth + 1 "
              "(push-2/pop-1 gives net +1 per level)");

// Mirrors aabb.cc's node-world walk; keep in sync.
std::vector<glm::mat4> build_node_world(const assets::Model& model) {
    std::vector<glm::mat4> nw(model.nodes.size(), glm::mat4(1.0f));
    if (model.nodes.empty()) return nw;
    nw[model.root_node] = model.nodes[model.root_node].local_transform;
    for (std::size_t i = 0; i < model.nodes.size(); ++i) {
        const auto& node = model.nodes[i];
        if (node.parent_index >= 0) {
            nw[i] = nw[node.parent_index] * node.local_transform;
        }
    }
    return nw;
}

void tri_bounds(const std::vector<TraceTri>& tris, int first, int count,
                glm::vec3& lo, glm::vec3& hi) {
    lo = glm::vec3(std::numeric_limits<float>::max());
    hi = glm::vec3(std::numeric_limits<float>::lowest());
    for (int i = first; i < first + count; ++i) {
        const TraceTri& t = tris[i];
        lo = glm::min(lo, glm::min(t.v0, glm::min(t.v1, t.v2)));
        hi = glm::max(hi, glm::max(t.v0, glm::max(t.v1, t.v2)));
    }
}

/// Median-split build. Returns the index of the node it wrote.
///
/// Splits on the CENTROID spread rather than the vertex bounds, which keeps
/// the halves balanced when a few long triangles straddle the model. Same
/// choice compute_model_bounds makes, for the same reason: a BC mesh is a
/// material group, not a spatial one, so single shapes routinely span a whole
/// hull.
int build_bvh(std::vector<TraceTri>& tris, std::vector<BvhNode>& nodes,
              int first, int count, int depth) {
    const int self = static_cast<int>(nodes.size());
    nodes.emplace_back();
    glm::vec3 lo, hi;
    tri_bounds(tris, first, count, lo, hi);

    const auto make_leaf = [&]() {
        BvhNode& n = nodes[self];
        n.lo = lo; n.hi = hi; n.first = first; n.count = count; n.right = 0;
        return self;
    };

    if (count <= kLeafTriangles || depth >= kMaxBvhDepth) return make_leaf();

    glm::vec3 clo(std::numeric_limits<float>::max());
    glm::vec3 chi(std::numeric_limits<float>::lowest());
    for (int i = first; i < first + count; ++i) {
        const TraceTri& t = tris[i];
        const glm::vec3 c = (t.v0 + t.v1 + t.v2) / 3.0f;
        clo = glm::min(clo, c);
        chi = glm::max(chi, c);
    }
    const glm::vec3 extent = chi - clo;
    int axis = 0;
    if (extent.y > extent[axis]) axis = 1;
    if (extent.z > extent[axis]) axis = 2;
    if (extent[axis] <= 0.0f) return make_leaf();  // coincident centroids

    const int mid = count / 2;
    std::nth_element(
        tris.begin() + first, tris.begin() + first + mid,
        tris.begin() + first + count,
        [axis](const TraceTri& a, const TraceTri& b) {
            return (a.v0[axis] + a.v1[axis] + a.v2[axis])
                 < (b.v0[axis] + b.v1[axis] + b.v2[axis]);
        });

    build_bvh(tris, nodes, first, mid, depth + 1);   // left lands at self + 1
    const int right = build_bvh(tris, nodes, first + mid, count - mid, depth + 1);
    BvhNode& n = nodes[self];
    n.lo = lo; n.hi = hi; n.first = 0; n.count = 0; n.right = right;
    return self;
}

/// Build the model's acceleration structure on first use.
///
/// Valid for the model's whole lifetime with no invalidation path. Node
/// animation is NOT the risk: node_anim.cc only reads node.local_transform and
/// publishes its results through a separate override map, so an animated node
/// cannot stale this. The two in-place mutators of the real inputs are
/// tessellate_model_in_place and Mesh::set_cpu_data, and both run only during
/// model construction, before the Model is published to anything that could
/// trace it. See assets/model.h (Model::trace_accel) for the full argument
/// and the threading caveat.
const TraceAccel& ensure_trace_accel(const assets::Model& model) {
    if (model.trace_accel) {
        return *static_cast<const TraceAccel*>(model.trace_accel.get());
    }
    auto accel = std::make_shared<TraceAccel>();

    const std::vector<glm::mat4> node_world = build_node_world(model);
    glm::vec3 lo(std::numeric_limits<float>::max());
    glm::vec3 hi(std::numeric_limits<float>::lowest());

    for (std::size_t ni = 0; ni < model.nodes.size(); ++ni) {
        const auto& node = model.nodes[ni];
        for (int mesh_idx : node.meshes) {
            if (mesh_idx < 0 ||
                mesh_idx >= static_cast<int>(model.meshes.size())) continue;
            const auto& cpu_opt = model.meshes[mesh_idx].cpu_data();
            if (!cpu_opt) continue;
            const auto& cpu = *cpu_opt;
            const auto& idx = cpu.indices;
            const auto& verts = cpu.vertices;
            const glm::mat4& nw = node_world[ni];
            for (std::size_t k = 0; k + 2 < idx.size(); k += 3) {
                if (idx[k] >= verts.size() || idx[k + 1] >= verts.size() ||
                    idx[k + 2] >= verts.size()) continue;
                TraceTri t;
                t.node = static_cast<int>(ni);
                t.mesh = mesh_idx;
                t.tri = static_cast<int>(k / 3);
                t.v0 = glm::vec3(nw * glm::vec4(verts[idx[k + 0]].position, 1.0f));
                t.v1 = glm::vec3(nw * glm::vec4(verts[idx[k + 1]].position, 1.0f));
                t.v2 = glm::vec3(nw * glm::vec4(verts[idx[k + 2]].position, 1.0f));
                lo = glm::min(lo, glm::min(t.v0, glm::min(t.v1, t.v2)));
                hi = glm::max(hi, glm::max(t.v0, glm::max(t.v1, t.v2)));
                accel->tris.push_back(t);
            }
        }
    }

    if (!accel->tris.empty()) {
        accel->aabb_center = 0.5f * (lo + hi);
        accel->aabb_half = 0.5f * (hi - lo);
        accel->nodes.reserve(accel->tris.size() / 4 + 8);
        build_bvh(accel->tris, accel->nodes, 0,
                  static_cast<int>(accel->tris.size()), 0);
    }

    model.trace_accel = accel;
    return *accel;
}

WorldSphere compute_world_sphere(const glm::vec3& center,
                                 const glm::vec3& half_extents,
                                 const glm::mat4& instance_world) {
    glm::vec3 c_world = glm::vec3(instance_world * glm::vec4(center, 1.0f));
    glm::mat3 m3 = glm::mat3(instance_world);
    const glm::vec3& he = half_extents;
    glm::vec3 he_world(
        std::abs(m3[0][0]) * he.x + std::abs(m3[1][0]) * he.y + std::abs(m3[2][0]) * he.z,
        std::abs(m3[0][1]) * he.x + std::abs(m3[1][1]) * he.y + std::abs(m3[2][1]) * he.z,
        std::abs(m3[0][2]) * he.x + std::abs(m3[1][2]) * he.y + std::abs(m3[2][2]) * he.z);
    return {c_world, glm::length(he_world)};
}

bool segment_hits_sphere(glm::vec3 origin, glm::vec3 direction, float max_dist,
                         glm::vec3 center, float radius) {
    if (radius <= 0.0f) return false;
    const glm::vec3 oc = origin - center;
    const float b = glm::dot(oc, direction);
    const float c = glm::dot(oc, oc) - radius * radius;
    if (c <= 0.0f) return true;
    if (b >= 0.0f) return false;
    const float disc = b * b - c;
    if (disc < 0.0f) return false;
    const float t_enter = -b - std::sqrt(disc);
    return t_enter <= max_dist;
}

/// Ray-vs-AABB slab test.
///
/// inv_dir may hold infinities for an axis-aligned ray; the min/max ordering
/// handles those. A 0*inf NaN arises only when the direction is EXACTLY
/// axis-parallel on some axis `a` (inv_dir[a] = +/-inf) AND o[a] equals that
/// box's lo[a] or hi[a] bit-for-bit, making one of t0[a] / t1[a] NaN.
///
/// What happens then is operand-order dependent, not "NaN propagates":
/// glm::min(x, y) is `(y < x) ? y : x` and std::max(a, b) is `(a < b) ? b : a`,
/// and every comparison against NaN is false.
///   * a == y or a == z: the NaN lands in the DROPPED slot of the outer
///     std::max / std::min, so that slab is simply ignored. Conservative --
///     a false HIT, costing one extra subtree walk.
///   * a == x: tsmall.x / tbig.x are the FIRST operands, so tmin and tmax both
///     come back NaN and `tmin <= tmax` is false. That is a false MISS.
///
/// A false miss here is NOT covered by the whole-model sphere test above --
/// that test gates the trace as a whole and says nothing about any individual
/// box. If the NaN lands on an INTERIOR node, the node's entire subtree is
/// skipped and its leaves are never handed to intersect_triangle at all. The
/// real hit is genuinely dropped.
///
/// It is still acceptable, but on the input side rather than the algorithmic
/// one: it needs an exactly axis-parallel local direction together with an
/// origin whose x coordinate is bit-identical to a BVH box plane. Ship
/// positions and aim directions are float quantities off a physics
/// integrator, so neither condition holds in practice, and both must hold at
/// once. If a future caller traces along a synthetic, exactly axis-aligned
/// ray from a lattice origin (a test fixture, a grid probe), this is where to
/// look -- the cure is an explicit isnan guard on tsmall.x / tbig.x, paid for
/// in the hot loop.
bool slab_hit(const BvhNode& n, const glm::vec3& o, const glm::vec3& inv_dir,
              float t_max) {
    const glm::vec3 t0 = (n.lo - o) * inv_dir;
    const glm::vec3 t1 = (n.hi - o) * inv_dir;
    const glm::vec3 tsmall = glm::min(t0, t1);
    const glm::vec3 tbig = glm::max(t0, t1);
    const float tmin = std::max(std::max(tsmall.x, tsmall.y),
                                std::max(tsmall.z, 0.0f));
    const float tmax = std::min(std::min(tbig.x, tbig.y),
                                std::min(tbig.z, t_max));
    return tmin <= tmax;
}

}  // namespace

std::optional<RayHit> ray_trace_instance(
    const assets::Model& model,
    const glm::mat4& instance_world,
    glm::vec3 origin,
    glm::vec3 direction,
    float max_dist,
    const std::unordered_map<int, glm::mat4>* node_overrides,
    const std::vector<int>* exclude_meshes)
{
    if (model.nodes.empty() || model.meshes.empty()) return std::nullopt;

    const bool has_ex = (exclude_meshes != nullptr && !exclude_meshes->empty());
    const auto excluded = [&](int mesh) -> bool {
        if (!has_ex) return false;
        for (int e : *exclude_meshes) if (e == mesh) return true;
        return false;
    };

    // Overridden nodes (articulation / severance). The accel's triangles were
    // baked at the REST pose, so any triangle belonging to one of these is in
    // the wrong place: it is skipped in the BVH walk below and re-tested
    // through its node's override afterwards.
    //
    // A BoP's rest pose IS its combat pose (wings down = armed), so this map
    // is empty for essentially all of combat and the whole feature costs one
    // null check on the hot path.
    const bool has_ov = (node_overrides != nullptr && !node_overrides->empty());

    // ⚠️ An override NAMES a part node, but a mesh hangs off that node's
    // CHILD: model_build's find_parent_node_index attaches geometry to its
    // immediate NiNode parent, and BC ships put a "__NDL_MultiMtl_Node"
    // between the part and its NiTriShapes (spec §2.1). So a wing's triangles
    // carry the MULTIMTL node's index, never the part's.
    //
    // compose_node_worlds propagates an override down the chain, which is why
    // the renderer draws the wing correctly. Testing a triangle's OWN node
    // against the map does not — it never matches, the triangles stay at rest,
    // and a raised wing is drawn in one place and hit in another. That shipped.
    //
    // So: mark a node moved if it OR ANY ANCESTOR is overridden. Parents
    // precede children in Model::nodes, so one forward pass suffices.
    std::vector<char> moved;
    if (has_ov) {
        moved.assign(model.nodes.size(), 0);
        for (std::size_t n = 0; n < model.nodes.size(); ++n) {
            const int parent = model.nodes[n].parent_index;
            const bool from_parent =
                parent >= 0 && parent < static_cast<int>(n) && moved[parent];
            moved[n] = (from_parent ||
                        node_overrides->count(static_cast<int>(n)) > 0) ? 1 : 0;
        }
    }
    const auto is_moved = [&](int n) -> bool {
        return has_ov && n >= 0 && n < static_cast<int>(moved.size()) && moved[n];
    };

    const TraceAccel& accel = ensure_trace_accel(model);
    if (accel.tris.empty() || accel.nodes.empty()) return std::nullopt;

    // Coarse reject, SKIPPED when the instance has node overrides: the
    // accel's AABB was measured from REST-pose triangles, so a part that has
    // moved outside it would be rejected before any triangle was tested. That
    // is not hypothetical -- it is precisely a raised Bird of Prey wing, whose
    // tip travels ~0.85 ship units from where the rest AABB expects it.
    // Dropping the optimisation costs a full BVH walk on a hull that is both
    // rigged and away from rest, i.e. one ship class, out of combat.
    if (!has_ov) {
        const WorldSphere sphere =
            compute_world_sphere(accel.aabb_center, accel.aabb_half,
                                 instance_world);
        if (sphere.radius > 0.0f &&
            !segment_hits_sphere(origin, direction, max_dist,
                                 sphere.center, sphere.radius)) {
            return std::nullopt;
        }
    }

    // ONE inverse for the whole model, not one per mesh: the triangles were
    // baked into model space at build time, so model space is the only local
    // space left.
    const glm::mat4 world_inv = glm::inverse(instance_world);
    const glm::vec3 o_local = glm::vec3(world_inv * glm::vec4(origin, 1.0f));
    const glm::vec3 d_local = glm::vec3(world_inv * glm::vec4(direction, 0.0f));
    const float d_local_len = glm::length(d_local);
    if (d_local_len < 1e-12f) return std::nullopt;
    const glm::vec3 d_unit = d_local / d_local_len;
    const float max_dist_local = max_dist * d_local_len;

    const glm::vec3 inv_dir(1.0f / d_unit.x, 1.0f / d_unit.y, 1.0f / d_unit.z);

    float best_t = std::numeric_limits<float>::infinity();
    int best_tri = -1;

    int stack[kTraversalStack];
    int sp = 0;
    stack[sp++] = 0;
    while (sp > 0) {
        const int ni = stack[--sp];
        const BvhNode& n = accel.nodes[ni];
        // Shrink the ray as hits are found, so later boxes reject sooner.
        const float limit = (best_tri >= 0) ? best_t : max_dist_local;
        if (!slab_hit(n, o_local, inv_dir, limit)) continue;
        if (n.count > 0) {
            for (int i = n.first; i < n.first + n.count; ++i) {
                const TraceTri& t = accel.tris[i];
                if (is_moved(t.node)) continue;   // moved: re-tested below
                if (excluded(t.mesh)) continue;
                const auto t_local = intersect_triangle(
                    o_local, d_unit, max_dist_local, t.v0, t.v1, t.v2);
                if (!t_local || *t_local >= best_t) continue;
                best_t = *t_local;
                best_tri = i;
            }
        } else {
            // Net stack growth is +1 per level (push 2, pop 1), so peak
            // occupancy is kMaxBvhDepth + 1 -- see kTraversalStack for the
            // induction. `stack` is a raw array with no bounds check, so the
            // invariant is asserted at the two places that can violate it
            // rather than only argued for in a comment.
            assert(sp + 2 <= kTraversalStack && "BVH traversal stack overflow");
            stack[sp++] = n.right;
            assert(sp < kTraversalStack && "BVH traversal stack overflow");
            stack[sp++] = ni + 1;
        }
    }

    // ── Moved parts ─────────────────────────────────────────────────────
    // Triangles of an overridden node were skipped above. Re-test them here,
    // TRANSFORMING THE RAY rather than the geometry: for node n,
    //
    //     M = posed_world[n] * inverse(rest_world[n])
    //
    // maps a baked (rest) triangle to where that node is now, so the ray goes
    // the other way through inverse(M) and the baked triangles are tested
    // untouched. No geometry is rebuilt and the shared per-MODEL accel is
    // never re-baked, which is what keeps a squadron of Birds of Prey costing
    // one acceleration structure.
    //
    // A linear sweep, not a second BVH: the BVH build reorders `tris`, so a
    // node's triangles are not contiguous and cannot be indexed as a range.
    // This path runs only for a hull that HAS overrides and is not at rest —
    // out of combat, on one ship class — so the sweep is microseconds and a
    // per-part acceleration structure would be machinery for nothing.
    glm::vec3 moved_normal_local(0.0f);
    bool moved_hit = false;
    int moved_mesh = -1, moved_tri = -1;
    if (has_ov) {
        const std::vector<glm::mat4> rest = build_node_world(model);
        const std::vector<glm::mat4> posed =
            compose_node_worlds(model, glm::mat4(1.0f), *node_overrides);
        // Keyed by the node the TRIANGLES belong to (the MultiMtl child),
        // not the node the override names — `posed` already carries the
        // inherited transform, so the child's own entry is the right one.
        std::unordered_map<int, glm::mat4> to_rest;   // inverse(M) per node
        for (std::size_t n = 0; n < model.nodes.size(); ++n) {
            if (!is_moved(static_cast<int>(n))) continue;
            // A SEVERED part is the zero matrix: posed collapses to a point and
            // is singular. It is drawn as nothing, so it must trace as nothing —
            // leaving it out of `to_rest` drops its triangles entirely.
            if (std::fabs(glm::determinant(posed[n])) < 1e-12f) continue;
            to_rest[static_cast<int>(n)] = rest[n] * glm::inverse(posed[n]);
        }
        for (const TraceTri& mt : accel.tris) {
            if (mt.node < 0) continue;
            if (excluded(mt.mesh)) continue;
            auto it = to_rest.find(mt.node);
            if (it == to_rest.end()) continue;
            const glm::mat4& inv_m = it->second;
            const glm::vec3 o_n = glm::vec3(inv_m * glm::vec4(o_local, 1.0f));
            const glm::vec3 d_n = glm::vec3(inv_m * glm::vec4(d_unit, 0.0f));
            const float d_n_len = glm::length(d_n);
            if (d_n_len < 1e-12f) continue;
            const glm::vec3 d_n_unit = d_n / d_n_len;
            const float limit = (best_tri >= 0 || moved_hit)
                                    ? best_t * d_n_len : max_dist_local * d_n_len;
            const auto t_n = intersect_triangle(o_n, d_n_unit, limit,
                                                mt.v0, mt.v1, mt.v2);
            if (!t_n) continue;
            // Back to model units: the ray was scaled by d_n_len going in.
            const float t_model = *t_n / d_n_len;
            if (t_model >= best_t) continue;
            best_t = t_model;
            best_tri = -1;                 // the winner is a MOVED triangle
            moved_hit = true;
            moved_mesh = mt.mesh;
            moved_tri = mt.tri;
            // Normal in the node's own frame, carried back out through M.
            const glm::mat3 nm = glm::transpose(glm::mat3(inv_m));
            moved_normal_local = glm::normalize(
                nm * glm::normalize(glm::cross(mt.v1 - mt.v0, mt.v2 - mt.v0)));
        }
    }

    if (best_tri < 0 && !moved_hit) return std::nullopt;

    const glm::vec3 hit_local = o_local + d_unit * best_t;
    if (moved_hit) {
        const glm::mat3 normal_matrix_m = glm::transpose(glm::mat3(world_inv));
        glm::vec3 n_world = glm::normalize(normal_matrix_m * moved_normal_local);
        if (glm::dot(n_world, direction) > 0.0f) n_world = -n_world;
        RayHit out{glm::vec3(instance_world * glm::vec4(hit_local, 1.0f)),
                   n_world, best_t / d_local_len};
        out.mesh_index = moved_mesh;
        out.triangle = moved_tri;
        return out;
    }

    const TraceTri& t = accel.tris[best_tri];
    const glm::mat3 normal_matrix = glm::transpose(glm::mat3(world_inv));
    glm::vec3 best_normal = glm::normalize(
        normal_matrix * glm::normalize(glm::cross(t.v1 - t.v0, t.v2 - t.v0)));
    if (glm::dot(best_normal, direction) > 0.0f) best_normal = -best_normal;
    RayHit out{glm::vec3(instance_world * glm::vec4(hit_local, 1.0f)),
               best_normal, best_t / d_local_len};
    out.mesh_index = t.mesh;
    out.triangle = t.tri;
    return out;
}

std::optional<RayHit> ray_trace_instance_linear(
    const assets::Model& model,
    const glm::mat3& linear,
    glm::vec3 origin_rel,
    glm::vec3 direction,
    float max_dist,
    const std::unordered_map<int, glm::mat4>* node_overrides,
    const std::vector<int>* exclude_meshes)
{
    return ray_trace_instance(model, glm::mat4(linear), origin_rel, direction,
                              max_dist, node_overrides, exclude_meshes);
}

namespace {

// Squared distance from `p` to the box [lo, hi]; 0 inside.
float box_dist2(const glm::vec3& p, const glm::vec3& lo, const glm::vec3& hi) {
    const glm::vec3 d = glm::max(glm::max(lo - p, p - hi), glm::vec3(0.0f));
    return glm::dot(d, d);
}

// Squared distance from `p` to the triangle (a, b, c) (Ericson, RTCD 5.1.5).
float tri_dist2(const glm::vec3& p, const glm::vec3& a, const glm::vec3& b,
                const glm::vec3& c) {
    const glm::vec3 ab = b - a, ac = c - a, ap = p - a;
    const float d1 = glm::dot(ab, ap), d2 = glm::dot(ac, ap);
    glm::vec3 q;
    if (d1 <= 0.0f && d2 <= 0.0f) {
        q = a;
    } else {
        const glm::vec3 bp = p - b;
        const float d3 = glm::dot(ab, bp), d4 = glm::dot(ac, bp);
        const glm::vec3 cp = p - c;
        const float d5 = glm::dot(ab, cp), d6 = glm::dot(ac, cp);
        const float vc = d1 * d4 - d3 * d2, vb = d5 * d2 - d1 * d6, va = d3 * d6 - d5 * d4;
        if (d3 >= 0.0f && d4 <= d3) {
            q = b;
        } else if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
            q = a + ab * (d1 / (d1 - d3));
        } else if (d6 >= 0.0f && d5 <= d6) {
            q = c;
        } else if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
            q = a + ac * (d2 / (d2 - d6));
        } else if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
            q = b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)));
        } else {
            const float denom = 1.0f / (va + vb + vc);
            q = a + ab * (vb * denom) + ac * (vc * denom);
        }
    }
    const glm::vec3 d = p - q;
    return glm::dot(d, d);
}


// Nearest triangle of `accel` to `q` among those `take` accepts, by branch
// and bound over the rest-space BVH; only improves on `best` (squared
// distance, updated). Returns the index into accel.tris of the improvement,
// or -1.
template <typename Take>
int nearest_rest_triangle(const TraceAccel& accel, const glm::vec3& q, Take take,
                          float& best) {
    int found = -1;
    int stack[kTraversalStack];
    int sp = 0;
    stack[sp++] = 0;
    while (sp > 0) {
        const int self = stack[--sp];
        const BvhNode& bn = accel.nodes[static_cast<std::size_t>(self)];
        if (box_dist2(q, bn.lo, bn.hi) >= best) continue;
        if (bn.count > 0) {
            for (int k = bn.first; k < bn.first + bn.count; ++k) {
                const TraceTri& t = accel.tris[static_cast<std::size_t>(k)];
                if (!take(t)) continue;
                const float d2 = tri_dist2(q, t.v0, t.v1, t.v2);
                if (d2 < best) { best = d2; found = k; }
            }
            continue;
        }
        // Left child at (self + 1): pushed last, so it pops first.
        stack[sp++] = bn.right;
        stack[sp++] = self + 1;
    }
    return found;
}

// Per node: its posed owner (nearest overridden ancestor, itself included;
// -1 when the chain carries none) and whether its subtree is severed (a
// singular posed world: set_instance_node_hidden's zero matrix). Parents
// precede children (the asset pipeline's order).
struct PoseOwners {
    std::vector<int>  owner;
    std::vector<char> severed;
};
PoseOwners pose_owners(const assets::Model& model,
                       const std::unordered_map<int, glm::mat4>& overrides) {
    const std::size_t n = model.nodes.size();
    PoseOwners po{posed_owners(model, overrides), std::vector<char>(n, 0)};
    if (overrides.empty()) return po;
    const std::vector<glm::mat4> posed = compose_node_worlds(model, glm::mat4(1.0f), overrides);
    for (std::size_t i = 0; i < n; ++i)
        po.severed[i] = std::fabs(glm::determinant(posed[i])) < 1e-12f ? 1 : 0;
    return po;
}

}  // namespace

RestAttribution attribute_to_rest_frame(
    const assets::Model& model,
    const std::unordered_map<int, glm::mat4>& overrides,
    const glm::vec3& posed_point)
{
    RestAttribution out;
    if (overrides.empty() || model.nodes.empty()) return out;
    const TraceAccel& accel = ensure_trace_accel(model);
    if (accel.nodes.empty()) return out;
    const std::size_t n = model.nodes.size();
    const PoseOwners po = pose_owners(model, overrides);
    const std::vector<glm::mat4> fix = rest_corrections(model, overrides);
    // The distinct owners, the body (-1) first so an exact tie stays on it.
    std::vector<int> groups{-1};
    for (std::size_t i = 0; i < n; ++i)
        if (po.owner[i] >= 0 &&
            std::find(groups.begin(), groups.end(), po.owner[i]) == groups.end())
            groups.push_back(po.owner[i]);

    float best = std::numeric_limits<float>::max();
    for (const int g : groups) {
        const glm::mat4 to_rest =
            g >= 0 ? fix[static_cast<std::size_t>(g)] : glm::mat4(1.0f);
        const glm::vec3 q = glm::vec3(to_rest * glm::vec4(posed_point, 1.0f));
        const auto take = [&](const TraceTri& t) {
            if (t.node < 0 || static_cast<std::size_t>(t.node) >= n) return false;
            const auto tn = static_cast<std::size_t>(t.node);
            return po.owner[tn] == g && !po.severed[tn];
        };
        const int k = nearest_rest_triangle(accel, q, take, best);
        if (k >= 0) {
            out.node = g;
            out.to_rest = to_rest;
            out.own_node = accel.tris[static_cast<std::size_t>(k)].node;
        }
    }
    out.distance = best < std::numeric_limits<float>::max() ? std::sqrt(best) : 0.0f;
    return out;
}

RestAttribution attribute_rest_point(
    const assets::Model& model,
    const std::unordered_map<int, glm::mat4>& overrides,
    const glm::vec3& rest_point)
{
    RestAttribution out;
    if (model.nodes.empty()) return out;
    const TraceAccel& accel = ensure_trace_accel(model);
    if (accel.nodes.empty()) return out;
    const std::size_t n = model.nodes.size();
    const PoseOwners po = pose_owners(model, overrides);
    float best = std::numeric_limits<float>::max();
    const auto take = [&](const TraceTri& t) {
        return t.node >= 0 && static_cast<std::size_t>(t.node) < n &&
               !po.severed[static_cast<std::size_t>(t.node)];
    };
    const int k = nearest_rest_triangle(accel, rest_point, take, best);
    if (k >= 0) {
        out.node = accel.tris[static_cast<std::size_t>(k)].node;
        out.own_node = out.node;
        out.distance = std::sqrt(best);
    }
    return out;
}

void prewarm_trace_accel(const assets::Model& model) {
    ensure_trace_accel(model);
}

std::vector<std::array<glm::vec3, 3>> mesh_triangles_linear(
    const assets::Model& model, const glm::mat3& linear, int mesh)
{
    std::vector<std::array<glm::vec3, 3>> out;
    if (mesh < 0 || model.nodes.empty() || model.meshes.empty()) return out;
    const TraceAccel& accel = ensure_trace_accel(model);
    for (const TraceTri& t : accel.tris)
        if (t.mesh == mesh) out.push_back({linear * t.v0, linear * t.v1, linear * t.v2});
    return out;
}

MeshUvFrame mesh_uv_frame(const assets::Model& model, const glm::mat3& linear, int mesh)
{
    MeshUvFrame out;
    if (mesh < 0 || mesh >= static_cast<int>(model.meshes.size()) || model.nodes.empty())
        return out;
    const auto& cpu_opt = model.meshes[static_cast<std::size_t>(mesh)].cpu_data();
    if (!cpu_opt) return out;
    const auto& idx = cpu_opt->indices;
    const auto& verts = cpu_opt->vertices;
    const TraceAccel& accel = ensure_trace_accel(model);
    glm::vec2 lo(std::numeric_limits<float>::max());
    glm::vec2 hi(std::numeric_limits<float>::lowest());
    glm::vec3 usum(0.0f), vsum(0.0f);
    for (const TraceTri& t : accel.tris) {
        if (t.mesh != mesh || t.tri < 0) continue;
        const std::size_t k = static_cast<std::size_t>(t.tri) * 3;
        if (k + 2 >= idx.size() || idx[k] >= verts.size() || idx[k + 1] >= verts.size() ||
            idx[k + 2] >= verts.size()) continue;
        const glm::vec2 a = verts[idx[k]].uv, b = verts[idx[k + 1]].uv, c = verts[idx[k + 2]].uv;
        if (!std::isfinite(a.x + a.y + b.x + b.y + c.x + c.y)) continue;
        lo = glm::min(lo, glm::min(a, glm::min(b, c)));
        hi = glm::max(hi, glm::max(a, glm::max(b, c)));
        const glm::vec3 e1 = linear * (t.v1 - t.v0), e2 = linear * (t.v2 - t.v0);
        const glm::vec2 d1 = b - a, d2 = c - a;
        const float det = d1.x * d2.y - d2.x * d1.y;
        const float area = 0.5f * glm::length(glm::cross(e1, e2));
        if (std::abs(det) < 1e-12f || area <= 0.0f) continue;
        const glm::vec3 du = (e1 * d2.y - e2 * d1.y) / det;
        const glm::vec3 dv = (e2 * d1.x - e1 * d2.x) / det;
        const float lu = glm::length(du), lv = glm::length(dv);
        if (std::isfinite(lu) && lu > 1e-12f) usum += du / lu * area;
        if (std::isfinite(lv) && lv > 1e-12f) vsum += dv / lv * area;
    }
    if (lo.x > hi.x) return out;
    out.valid = true;
    // A UV-less mesh (every uv equal): the whole texture.
    if (hi.x - lo.x < 1e-6f || hi.y - lo.y < 1e-6f) {
        out.uv_min = glm::vec2(0.0f);
        out.uv_max = glm::vec2(1.0f);
    } else {
        out.uv_min = lo;
        out.uv_max = hi;
    }
    if (glm::length(usum) > 1e-6f) out.u_dir = glm::normalize(usum);
    if (glm::length(vsum) > 1e-6f) out.v_dir = glm::normalize(vsum);
    return out;
}

}  // namespace renderer
