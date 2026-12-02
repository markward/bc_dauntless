// The native contact geometry -- see collision_geometry.h. Each function
// ports the Python function named in its comment (engine/appc/...:line;
// for the pair geometry T20 slice 20-J deleted, its frozen copy, deleted by
// hygiene slice 2.12, whose answers are recorded test vectors,
// tests/fixtures/collision_geometry_vectors.json.gz), statement by
// statement. Inline literals are Python's.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/collision_geometry.h"

#include <cmath>
#include <cstdint>
#include <utility>
#include <vector>

#include "dauntless/combat/beam_geometry.h"
#include "dauntless/combat/part_pose.h"
#include "dauntless/combat/py_math.h"
#include "geometry_internal.h"

namespace dauntless::combat {

namespace {

using detail::fall_back;
using detail::mult_matrix_left;
using detail::obj;
using detail::world_location;
using detail::xform;

// Python's float division: ZeroDivisionError on a zero divisor (NaN / 0.0
// included), which the walk must hand back to Python.
double py_div(double a, double b) {
    if (b == 0.0) fall_back("float division by zero (Python raises)");
    return a / b;
}

const ChunkRow& chunk_row(const CollCtx& c, int64_t key) {
    const ChunkRow* r = c.store.chunk(key);
    if (!r) fall_back("debris chunk has no pose row");
    return *r;
}

void check_kind(int kind) {
    if (kind != kCollObject && kind != kCollChunk)
        fall_back("unknown collision kind");
}

// GetWorldLocation(), read live (the transform store, or the chunk's _loc).
Vec3 live_location(const CollCtx& c, int kind, int64_t key) {
    check_kind(kind);
    if (kind == kCollChunk) return chunk_row(c, key).loc;
    return world_location(c.m, obj(c.m, key));
}

// rocks.rock.is_rock: the object record's rock flag (rocks_native.h; the
// deleted RockClass's isinstance). A chunk is never one.
bool is_rock(const CollCtx& c, int kind, int64_t key) {
    check_kind(kind);
    if (kind == kCollChunk) return false;
    return obj(c.m, key).is_rock != 0;
}

// combat.py _hull_box_for: the cached box at the ship's current scale.
struct Box {
    Vec3 c, h;
};
std::optional<Box> hull_box_for(const ObjectRow& o) {
    if (!o.hull_box_set) return std::nullopt;
    const Vec3& hc = o._shield_hull_box_center;
    const Vec3& hh = o._shield_hull_box_half;
    if (hh[0] <= 0.0 || hh[1] <= 0.0 || hh[2] <= 0.0) return std::nullopt;
    double scale = o._scale;               // float(ship.GetScale())
    if (scale <= 0.0) scale = 1.0;         // NaN passes
    return Box{{hc[0] * scale, hc[1] * scale, hc[2] * scale},
               {hh[0] * scale, hh[1] * scale, hh[2] * scale}};
}

// bubble_bound_radius (its Python reference:
// tests/helpers/combat_geometry_twins.py).
double bubble_bound_radius(const CollCtx& c, int64_t ship) {
    const double radius = world_radius(c.m, ship);
    const auto box = hull_box_for(obj(c.m, ship));
    const double K = c.k.shield_axis_scale;
    if (!box) return radius * (1.0 + K);
    const Vec3& bc = box->c;
    const Vec3& bh = box->h;
    const double centre_len =
        py_pow(bc[0] * bc[0] + bc[1] * bc[1] + bc[2] * bc[2], 0.5);
    const double max_semi =
        py_max(py_max(std::fabs(bh[0]), std::fabs(bh[1])), std::fabs(bh[2])) *
        K;
    return py_max(radius, centre_len + max_semi);
}

// The deleted _shielded_against_rocks.
bool shielded_against_rocks(const CollCtx& c, int kind, int64_t key) {
    if (kind != kCollObject) return false;          // not a ShipClass
    const ObjectRow& o = obj(c.m, key);
    if (!o.is_ship_class) return false;
    if (o.is_rock) return false;
    return shields_block(c.m, key, c.npc_shields_off, c.player);
}

// hull_spheres_near(ship, center, radius) (its Python reference:
// tests/helpers/hull_bounds_twins.py): the ship's
// pieces reaching within `radius` of world point `center`, in world space.
using Piece = std::pair<Vec3, double>;
std::vector<Piece> hull_spheres_near(const CollCtx& c, int64_t ship,
                                     const std::vector<HullPiece>& cached,
                                     const Vec3& center, double radius) {
    std::vector<Piece> out;
    if (cached.empty()) return out;
    const ObjectRow& o = obj(c.m, ship);
    const auto& tr = xform(c.m, o);
    const Vec3 loc{tr.pos[0], tr.pos[1], tr.pos[2]};
    const double* R = tr.rot;
    const double scale = o._scale;   // float(ship.GetScale()), unguarded
    const double dx = center[0] - loc[0], dy = center[1] - loc[1],
                 dz = center[2] - loc[2];
    const double qx = R[0] * dx + R[3] * dy + R[6] * dz;
    const double qy = R[1] * dx + R[4] * dy + R[7] * dz;
    const double qz = R[2] * dx + R[5] * dy + R[8] * dz;
    for (const HullPiece& p : cached) {
        Vec3 cc = p.centre;
        if (p.part_slot >= 0) {
            // articulation.part_transform_point: the part's live pose.
            const auto i = static_cast<size_t>(p.part_slot);
            if (i >= o.part_poses.size())
                fall_back("hull piece part slot past the pose table");
            cc = apply_part_pose(o.part_poses[i], cc);
        }
        const double sx = cc[0] * scale, sy = cc[1] * scale,
                     sz = cc[2] * scale;
        const double ex = sx - qx, ey = sy - qy, ez = sz - qz;
        const double reach = radius + p.radius * scale;
        if (ex * ex + ey * ey + ez * ez > reach * reach) continue;
        const Vec3 v = mult_matrix_left(R, {sx, sy, sz});
        out.push_back({{loc[0] + v[0], loc[1] + v[1], loc[2] + v[2]},
                       p.radius * scale});
    }
    return out;
}

const std::vector<HullPiece>* pieces_of(const CollCtx& c, int kind,
                                        int64_t key) {
    check_kind(kind);
    if (kind == kCollChunk) return nullptr;   // a DebrisChunk caches none
    // A stale handle falls back here: the store forgets a dropped row's
    // pieces, so its "none" would not be the Python's answer.
    obj(c.m, key);
    return c.store.pieces(key);
}

}  // namespace

// ── collisions.py world_radius ──────────────────────────────────────────────

double coll_world_radius(const CollCtx& c, int kind, int64_t key) {
    check_kind(kind);
    if (kind == kCollChunk) return chunk_row(c, key).radius;
    return world_radius(c.m, key);
}

// ── collisions.py _resolve_body ─────────────────────────────────────────────

CollBody coll_snapshot(const CollCtx& c, int kind, int64_t key) {
    check_kind(kind);
    CollBody b;
    b.kind = kind;
    b.key = key;
    b.center = live_location(c, kind, key);
    b.radius = coll_world_radius(c, kind, key);
    Vec3 v{0.0, 0.0, 0.0};
    Vec3 w{0.0, 0.0, 0.0};
    if (kind == kCollChunk) {
        // A DebrisChunk: IsImmobile() is False.
        const ChunkRow& r = chunk_row(c, key);
        double mass = r.mass;
        if (mass <= 0.0) mass = c.k.fallback_mass;
        b.inv_mass = py_div(1.0, mass);
        b.movable = true;
        v = r.vel;
        if (r.ang_set && (r.ang[0] != 0.0 || r.ang[1] != 0.0 ||
                          r.ang[2] != 0.0))
            w = mult_matrix_left(r.rot, r.ang);
    } else {
        const ObjectRow& o = obj(c.m, key);
        // ShipClass.IsImmobile: bool(IsStatic()) or bool(IsStationary()).
        if (o.is_ship_class && !(o._static != 0 || o._stationary != 0)) {
            double mass = o._mass;
            if (mass <= 0.0) mass = c.k.fallback_mass;
            b.inv_mass = py_div(1.0, mass);
            b.movable = true;
            // GetVelocity: a copy of _velocity, which must be a TGPoint3.
            if (o._velocity_state != 1) fall_back("_velocity is not a TGPoint3");
            v = o._velocity;
            // getattr(obj, "_current_angular_velocity", None): body frame
            // (owned by this row since Stage 3c: state 2 only from a
            // direct native write).
            const int64_t st = o._current_angular_velocity_state;
            if (st == 1) {
                const Vec3& cav = o._current_angular_velocity;
                if (cav[0] != 0.0 || cav[1] != 0.0 || cav[2] != 0.0)
                    w = mult_matrix_left(xform(c.m, o).rot, cav);
            } else if (st != 0) {
                fall_back("_current_angular_velocity is not a TGPoint3");
            }
        } else {
            b.inv_mass = 0.0;
            b.movable = false;
        }
    }
    const CollisionState* s = c.store.find(kind, key);
    if (s && s->overlay_set) {
        const auto& cv = s->overlay;
        v = {v[0] + cv[0], v[1] + cv[1], v[2] + cv[2]};
    }
    b.velocity = v;
    b.angular = w;
    // collisions.py _boundary_shrink.
    b.shrink = is_rock(c, kind, key) ? 1.0 : c.k.radius_scale;
    return b;
}

// ── the deleted _deepest_piece_overlap ──────────────────────────────────────

PieceOverlap coll_deepest_piece_overlap(const CollCtx& c, int kind_a,
                                        int64_t key_a, int kind_b,
                                        int64_t key_b, const Vec3& b_offset) {
    PieceOverlap out;
    const std::vector<HullPiece>* cached_a = pieces_of(c, kind_a, key_a);
    if (!cached_a) return out;
    const std::vector<HullPiece>* cached_b = pieces_of(c, kind_b, key_b);
    if (!cached_b) return out;
    out.kind = PieceOverlap::Kind::Miss;
    const std::vector<Piece> pieces_a = hull_spheres_near(
        c, key_a, *cached_a,
        detail::shifted(live_location(c, kind_b, key_b), b_offset),
        coll_world_radius(c, kind_b, key_b));
    if (pieces_a.empty()) return out;
    std::vector<Piece> pieces_b = hull_spheres_near(
        c, key_b, *cached_b,
        detail::shifted(live_location(c, kind_a, key_a), b_offset, -1.0),
        coll_world_radius(c, kind_a, key_a));
    if (pieces_b.empty()) return out;
    if (!detail::is_zero_offset(b_offset))
        for (Piece& p : pieces_b) p.first = detail::shifted(p.first, b_offset);

    bool have = false;
    double best_pen = 0.0;
    for (const Piece& pa : pieces_a) {
        const Vec3& ca = pa.first;
        const double ra = pa.second;
        for (const Piece& pb : pieces_b) {
            const Vec3& cb = pb.first;
            const double rb = pb.second;
            const double ddx = cb[0] - ca[0];
            const double ddy = cb[1] - ca[1];
            const double ddz = cb[2] - ca[2];
            const double d2 = ddx * ddx + ddy * ddy + ddz * ddz;
            const double reach = (ra + rb) * c.k.radius_scale;
            if (d2 >= reach * reach) continue;
            const double pen = reach - std::sqrt(d2);
            if (!have || pen > best_pen) {
                best_pen = pen;
                have = true;
                out.ca = ca;
                out.ra = ra;
                out.cb = cb;
                out.rb = rb;
            }
        }
    }
    if (have) out.kind = PieceOverlap::Kind::Hit;
    return out;
}

// ── collisions.py _closest_on_ellipsoid ─────────────────────────────────────

Vec3 coll_closest_on_ellipsoid(const Vec3& e, const Vec3& y) {
    double hi = py_max(py_max(e[0], e[1]), e[2]) *
                std::sqrt(y[0] * y[0] + y[1] * y[1] + y[2] * y[2]);
    double lo = 0.0;
    for (int n = 0; n < 64; ++n) {
        const double t = 0.5 * (lo + hi);
        // sum(...): 0 + the first term (exact), then left to right.
        double f = 0.0;
        for (int i = 0; i < 3; ++i)
            f = f + py_pow(py_div(e[i] * y[i], e[i] * e[i] + t), 2.0);
        if (f > 1.0)
            lo = t;
        else
            hi = t;
    }
    const double t = 0.5 * (lo + hi);
    Vec3 x;
    for (int i = 0; i < 3; ++i)
        x[i] = py_div(e[i] * e[i] * y[i], e[i] * e[i] + t);
    return x;
}

// ── collisions.py _bubble_contact ───────────────────────────────────────────

BubbleResult coll_bubble_contact(const CollCtx& c, const CollBody& ship,
                                 const CollBody& rock) {
    BubbleResult out;   // UseHull
    if (ship.kind != kCollObject)
        fall_back("bubble contact on a body that is not a ship");
    const ObjectRow& o = obj(c.m, ship.key);
    const auto box = hull_box_for(o);
    if (!box) return out;
    const double cx = box->c[0], cy = box->c[1], cz = box->c[2];
    const double K = c.k.shield_axis_scale;
    const Vec3 e{box->h[0] * K, box->h[1] * K, box->h[2] * K};
    const double* R = xform(c.m, o).rot;
    // cols[i] = R.GetCol(i) = (R[i], R[3 + i], R[6 + i]).
    const double dx = rock.center[0] - ship.center[0];
    const double dy = rock.center[1] - ship.center[1];
    const double dz = rock.center[2] - ship.center[2];
    Vec3 y;
    for (int i = 0; i < 3; ++i)
        y[i] = dx * R[i] + dy * R[3 + i] + dz * R[6 + i];
    y = {y[0] - cx, y[1] - cy, y[2] - cz};
    if (py_pow(py_div(y[0], e[0]), 2.0) + py_pow(py_div(y[1], e[1]), 2.0) +
            py_pow(py_div(y[2], e[2]), 2.0) <=
        1.0)
        return out;
    const double r = rock.contact();
    if (std::sqrt(y[0] * y[0] + y[1] * y[1] + y[2] * y[2]) >=
        py_max(py_max(e[0], e[1]), e[2]) + r) {
        out.kind = BubbleResult::Kind::Miss;
        return out;
    }
    const Vec3 x = coll_closest_on_ellipsoid(e, y);
    const Vec3 v{y[0] - x[0], y[1] - x[1], y[2] - x[2]};
    const double d = std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    if (d >= r) {
        out.kind = BubbleResult::Kind::Miss;
        return out;
    }
    Vec3 n;
    if (d > 1e-12) {
        n = {py_div(v[0], d), py_div(v[1], d), py_div(v[2], d)};
    } else {   // centre on the surface: gradient
        const Vec3 g{py_div(x[0], py_pow(e[0], 2.0)),
                     py_div(x[1], py_pow(e[1], 2.0)),
                     py_div(x[2], py_pow(e[2], 2.0))};
        const double gl = std::sqrt(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);
        n = {py_div(g[0], gl), py_div(g[1], gl), py_div(g[2], gl)};
    }
    // Body -> world: v_world = R . v_body (to_world).
    const Vec3 pw = mult_matrix_left(R, {x[0] + cx, x[1] + cy, x[2] + cz});
    const Vec3 nw = mult_matrix_left(R, n);
    out.kind = BubbleResult::Kind::Hit;
    out.point = {ship.center[0] + pw[0], ship.center[1] + pw[1],
                 ship.center[2] + pw[2]};
    out.normal = nw;
    out.pen = r - d;
    return out;
}

// ── the deleted _hull_contact ───────────────────────────────────────────────

std::optional<HullContact> coll_hull_contact(const CollCtx& c,
                                             const CollBody& a,
                                             const CollBody& b,
                                             const Vec3& b_offset) {
    const double dx = b.center[0] - a.center[0];
    const double dy = b.center[1] - a.center[1];
    const double dz = b.center[2] - a.center[2];
    const double dist2 = dx * dx + dy * dy + dz * dz;
    double sum_r = a.contact() + b.contact();
    if (dist2 >= sum_r * sum_r) return std::nullopt;
    double dist = std::sqrt(dist2);
    if (dist < 1e-9) return std::nullopt;   // concentric

    const PieceOverlap narrowed =
        coll_deepest_piece_overlap(c, a.kind, a.key, b.kind, b.key, b_offset);
    double nx, ny, nz, cx, cy, cz;
    if (narrowed.kind != PieceOverlap::Kind::None) {
        if (narrowed.kind == PieceOverlap::Kind::Miss) return std::nullopt;
        const Vec3& pa = narrowed.ca;
        const Vec3& pb = narrowed.cb;
        const double ra = narrowed.ra, rb = narrowed.rb;
        const double ndx = pb[0] - pa[0], ndy = pb[1] - pa[1],
                     ndz = pb[2] - pa[2];
        const double ndist = std::sqrt(ndx * ndx + ndy * ndy + ndz * ndz);
        if (ndist < 1e-9) return std::nullopt;
        dist = ndist;
        sum_r = ra + rb;
        nx = py_div(ndx, ndist);
        ny = py_div(ndy, ndist);
        nz = py_div(ndz, ndist);
        cx = pa[0] + nx * ra;
        cy = pa[1] + ny * ra;
        cz = pa[2] + nz * ra;
    } else {
        nx = py_div(dx, dist);
        ny = py_div(dy, dist);
        nz = py_div(dz, dist);
        const double eff_ra = a.contact();
        cx = a.center[0] + nx * eff_ra;
        cy = a.center[1] + ny * eff_ra;
        cz = a.center[2] + nz * eff_ra;
    }

    HullContact h;
    if (narrowed.kind == PieceOverlap::Kind::Hit)
        h.r_small = py_min(narrowed.ra, narrowed.rb);
    else
        h.r_small = py_min(a.contact(), b.contact());
    const double pen = sum_r - dist;
    h.normal = {nx, ny, nz};
    h.pen = pen;
    h.boundary_a = {cx, cy, cz};
    h.boundary_b = {cx - nx * pen, cy - ny * pen, cz - nz * pen};
    h.reach = 2.0 * sum_r;
    return h;
}

// ── the deleted _shield_contact (with _shield_pair) ─────────────────────────

ShieldContact coll_shield_contact(const CollCtx& c, const CollBody& a,
                                  const CollBody& b) {
    ShieldContact out;   // None
    const bool rock_a = is_rock(c, a.kind, a.key);
    const bool rock_b = is_rock(c, b.kind, b.key);
    if (rock_a == rock_b) return out;
    const bool ship_is_a = !rock_a;
    const CollBody& ship = rock_a ? b : a;
    const CollBody& rock = rock_a ? a : b;
    if (!shielded_against_rocks(c, ship.kind, ship.key)) return out;
    out.ship_is_a = ship_is_a;
    const BubbleResult hit = coll_bubble_contact(c, ship, rock);
    if (hit.kind == BubbleResult::Kind::Miss) {
        out.kind = ShieldContact::Kind::Miss;
        return out;
    }
    if (hit.kind == BubbleResult::Kind::UseHull) {
        out.kind = ShieldContact::Kind::Flag;
        return out;
    }
    const Vec3& point = hit.point;
    const double snx = hit.normal[0], sny = hit.normal[1],
                 snz = hit.normal[2];
    const double pen = hit.pen;
    const double s = ship_is_a ? 1.0 : -1.0;
    const Vec3 n{s * snx, s * sny, s * snz};   // A -> B
    const Vec3 rock_pt{point[0] - snx * pen, point[1] - sny * pen,
                       point[2] - snz * pen};
    out.kind = ShieldContact::Kind::Hit;
    out.hull.normal = n;
    out.hull.pen = pen;
    out.hull.r_small = rock.contact();
    out.hull.boundary_a = ship_is_a ? point : rock_pt;
    out.hull.boundary_b = ship_is_a ? rock_pt : point;
    out.hull.reach = 2.0 * (bubble_bound_radius(c, ship.key) + rock.contact());
    out.point = point;
    return out;
}

double coll_bubble_bound_radius(const CollCtx& c, int64_t ship) {
    return bubble_bound_radius(c, ship);
}

// ── collisions.py scuff_radius_gu ───────────────────────────────────────────

double coll_scuff_radius(const CollConstants& k, double r_small, double pen) {
    const double chord = std::sqrt(py_max(0.0, 2.0 * r_small * pen));
    return py_min(k.scuff_max, py_max(k.scuff_min, chord));
}

}  // namespace dauntless::combat
