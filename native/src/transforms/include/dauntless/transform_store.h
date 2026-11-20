#pragma once

#include <array>
#include <cstdint>
#include <stdexcept>
#include <utility>
#include <vector>

#include <glm/glm.hpp>

namespace dauntless {

// Thrown when a handle's generation no longer matches its slot.
class StaleHandle : public std::runtime_error {
public:
    StaleHandle(std::uint32_t index, std::uint32_t generation);
};

// Contiguous, index-addressed storage for every object's world transform.
//
// Position and rotation live here rather than on the Python object so that
// the renderer and the motion integrator can read them without crossing the
// language boundary. Rotation is row-major nine doubles, matching TGMatrix3's
// mIJ = row I, column J. Column-vector convention: column 1 is forward.
//
// Storage is double, not float: Python's `float` IS a C double, and this store
// is the sole owner of every object's transform (Task 4). Truncating to float
// on every write would make the native backend diverge from the pure-Python
// one over an integration run, breaking the "byte-identical from the SDK's
// point of view" goal. The renderer downconverts to float at the GL boundary
// (Task 6), not here.
//
// Slots are generation-counted: a handle to a freed slot fails loudly rather
// than silently reading whatever object recycled its index. Indices stay
// valid across growth, which is why callers receive an index and never a
// pointer — the backing vector reallocates.
//
// NOT internally synchronised. The threaded integrator (spec phase 5) works
// on disjoint slots inside a window where the GIL is released and no other
// code runs, so no locking is required or wanted here.
class TransformStore {
public:
    struct Transform {
        double pos[3];
        double rot[9];
    };

    // Returns (index, generation). New slots are identity at the origin.
    std::pair<std::uint32_t, std::uint32_t> alloc();
    void free(std::uint32_t index, std::uint32_t generation);

    bool valid(std::uint32_t index, std::uint32_t generation) const;

    std::array<double, 3> position(std::uint32_t index,
                                   std::uint32_t generation) const;
    void set_position(std::uint32_t index, std::uint32_t generation,
                      double x, double y, double z);

    std::array<double, 9> rotation(std::uint32_t index,
                                   std::uint32_t generation) const;
    void set_rotation(std::uint32_t index, std::uint32_t generation,
                      const std::array<double, 9>& r);

    std::array<double, 3> rotation_col(std::uint32_t index,
                                       std::uint32_t generation,
                                       int col) const;

    // Bulk read for per-frame sweeps: one boundary crossing instead of N.
    std::vector<std::array<double, 3>> positions(
        const std::vector<std::pair<std::uint32_t, std::uint32_t>>& handles) const;

    // Sphere membership for `n` handles packed as (index, generation) pairs:
    // out[k] = 1 when handle k's position lies within or on the sphere,
    // tested as `dx*dx + dy*dy + dz*dz <= r2` rounded exactly as CPython
    // rounds it (proximity_query.cc is compiled without fused multiply-add).
    // Backs ProximityManager.GetNearObjects. Throws on a stale handle.
    void within_radius(const std::uint32_t* handles, std::size_t n,
                       const double point[3], double r2,
                       std::uint8_t* out) const;

    // The positions k (ascending) of the handles within or on the sphere --
    // the within_radius compare, in the same translation unit -- appended to
    // `out`. Throws on a stale handle. Backs the AI's nearby-object query.
    void near_indices(const std::uint32_t* handles, std::size_t n,
                      const double point[3], double r2,
                      std::vector<std::uint32_t>& out) const;

    // BC's size rule (ProximityManager.GetNearObjects, ruling 4): the
    // positions k (ascending) of the handles whose SURFACE is within or on
    // the sphere of radius `r` -- `dx*dx + dy*dy + dz*dz <= reach*reach`,
    // reach = r + max(radii[k], 0) (a radius that is not > 0, NaN included,
    // counts as 0), unfused like within_radius. `radii` has `n` entries.
    // Appended to `out`. Throws on a stale handle.
    void near_indices_sized(const std::uint32_t* handles, std::size_t n,
                            const double* radii, const double point[3],
                            double r, std::vector<std::uint32_t>& out) const;

    // The proximity pairs Python must look at, appended to `out` in order from
    // `start`. Pair k is anchor handle anchors[2k..2k+1], object handle
    // objects[2k..2k+1], radius squared r2[k] and want[k]: 0 reports when the
    // object is inside (the within_radius compare, unfused), 1 when outside,
    // 2 always (its handles are never read), 3 never. A stale handle on any
    // other pair is reported rather than thrown, so Python re-runs it and
    // fails as it always did. Returns the number of rows appended. Backs
    // the proximity pass (native/src/host/proximity_pass.cc; Stage 11+12
    // Task B3 calls it with the GIL released).
    std::size_t proximity_report(const std::uint32_t* anchors,
                          const std::uint32_t* objects, const double* r2,
                          const std::uint8_t* want, std::size_t n,
                          std::size_t start,
                          std::vector<std::uint32_t>& out) const;

    std::uint32_t live_count() const { return live_; }
    std::uint32_t capacity() const {
        return static_cast<std::uint32_t>(generations_.size());
    }

    // Unchecked access for the render and integrate paths, which have already
    // validated the handle. Callers must not retain the reference across an
    // alloc().
    const Transform& at(std::uint32_t index) const { return slots_[index]; }
    Transform& at(std::uint32_t index) { return slots_[index]; }

private:
    void check(std::uint32_t index, std::uint32_t generation) const;

    std::vector<Transform> slots_;
    std::vector<std::uint32_t> generations_;
    std::vector<std::uint32_t> free_;
    std::uint32_t live_ = 0;
};

// Compose a row-major 4x4 TRS world matrix from a store transform and a
// uniform scale, downconverting to the 32-bit floats GL wants. The store keeps
// doubles (it is the sole owner of every object's transform); this is the one
// place the precision drops, at the GL boundary.
//
// `scale` is double, not float: rotation * scale is computed entirely in
// double precision and rounded to float exactly once, in the final
// assignment, matching engine/host_loop.py:_world_matrix_from (`rot.m00*s`,
// Python floats are doubles). Accepting scale as a float here would round it
// to 32 bits BEFORE the multiply, giving a different (and wrong-by-~1e-7-
// relative) result than the Python path for the same inputs.
//
// Reproduces engine/host_loop.py:_world_matrix_from element for element:
// row-major rotation times the scale, translation in the fourth column,
// bottom row 0,0,0,1. NO transpose and NO reflection — the renderer is
// right-handed (2026-06-18 un-mirror) and NIF winding is handled by
// glFrontFace(GL_CCW) in pipeline.cc. Re-introducing an X-column flip here
// draws every hull mirror-imaged.
void compose_world_matrix(const TransformStore::Transform& t, double scale,
                          float out[16]);

// The floating-render-origin composer: the SAME rotation·scale as
// compose_world_matrix (multiplied in double, rounded to float once — `linear`
// equals compose_world_matrix's upper-left 3x3 element for element, stored
// column-major as glm is), but the translation is handed back in DOUBLE and
// never narrowed here. It is narrowed once per frame, AFTER the render origin
// has been subtracted (scenegraph::World::resolve_render_space), so an object
// 1e6 GU from the system origin keeps its sub-1/16-GU position.
void compose_world_linear_translation(const TransformStore::Transform& t,
                                      double scale, glm::mat3& linear,
                                      glm::dvec3& translation);

// The (torpedo, ship) pairs close enough for projectiles.update_all's narrow
// hit tests, appended to `out` flat as t, s ordered by torpedo then ship.
// Torpedo t's tick segment starts at starts[3t..3t+2] and is seg_lens[t]
// long; ship s is a sphere of radius bounds[s] at centres[3s..3s+2]. A pair
// is dropped only when d.d > reach*reach (d = centre - start, reach = bound +
// seg_len), unfused as CPython computes it -- so a NaN stays a candidate.
// skips[t] is the ship index torpedo t never meets (its shooter), or -1.
// Pure arithmetic; touches no store.
void sweep_candidates(const double* starts, const double* seg_lens,
                      const std::int32_t* skips, std::size_t n_torps,
                      const double* centres, const double* bounds,
                      std::size_t n_ships, std::vector<std::uint32_t>& out);

// The process-wide store.
TransformStore& transform_store();

}  // namespace dauntless
