// The native collision step -- see collision_step.h. Each block ports the
// Python named in its comment (engine/appc/collisions.py's loop, deleted by
// T20 slice 20-J: the names are the deleted bodies'), statement by
// statement: double everywhere, the same operand order, every NaN branch as
// Python's comparison takes it. Pinned bitwise by the collision vectors,
// tests/unit/test_collision_vectors.py (R2; recorded while the retired
// frozen oracle agreed with this step).
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/collision_step.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

#include "dauntless/combat/py_math.h"
#include "dauntless/transform_store.h"
#include "geometry_internal.h"

namespace dauntless::combat {

namespace {

// TEST ONLY: set_snapshot_probe's (null in play).
SnapshotProbe g_snapshot_probe = nullptr;

bool has_xform(const ObjectRow& o) {
    return o.xform_index >= 0 && o.xform_gen >= 0 &&
           o.xform_index <= std::numeric_limits<uint32_t>::max() &&
           o.xform_gen <= std::numeric_limits<uint32_t>::max();
}

// collisions._contact_point_velocity: v_cm + omega x r (v_cm alone for a
// body with no angular velocity).
Vec3 contact_point_velocity(const CollBody& b, double cx, double cy,
                            double cz) {
    const Vec3& w = b.angular;
    const Vec3& v = b.velocity;
    if (!(w[0] != 0.0 || w[1] != 0.0 || w[2] != 0.0)) return v;
    const double rx = cx - b.center[0], ry = cy - b.center[1],
                 rz = cz - b.center[2];
    return {v[0] + w[1] * rz - w[2] * ry, v[1] + w[2] * rx - w[0] * rz,
            v[2] + w[0] * ry - w[1] * rx};
}

bool all_finite(const Vec3& v) {
    return std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]);
}

// A rock and a non-rock that CANNOT touch, whatever their shields: their
// centres (B shifted into A's frame) are `dist2` apart, at least the plain
// contact sum AND the ship's bubble bound plus the rock's contact radius.
// Then the deleted _respond_pair returned None with no effect in every branch -- no
// shields: the hull sphere test fails; shields up, no box or the rock inside
// the bubble: the same test; outside the bubble: |y| >= |d| - |c| >=
// max(e) + r, a miss -- so skipping it keeps the contacts and their order,
// and spares the far pair shields_block (and its fallback, a refusal). The
// bound gets a 1e-6 relative margin over the rounding of the Python's own
// sums.
//
// That argument holds only for FINITE quantities, so the cull is taken only
// when every term it relies on is finite: the distance, the contact sum,
// the bound, and for a ShipClass the inputs of its bubble -- the raw scale,
// the cached hull box (centre and half extents) and the world rotation. A
// NaN scale or box is not caught by the bound alone: _hull_box_for keeps a
// NaN box ("NaN passes"), bubble_bound_radius's max(radius, NaN) returns the
// finite radius, and Python's _bubble_contact then answers a NaN HIT for a
// rock anywhere. A row or a transform the mirror cannot read: no cull.
bool cull_rock_pair(const CollCtx& c, const CollBody& ship,
                    const CollBody& rock, double sum_r, double dist2) {
    if (!std::isfinite(dist2) || !std::isfinite(sum_r)) return false;
    double reach = sum_r;
    if (ship.kind == kCollObject) {
        const ObjectRow* o = c.m.object(ship.key);
        if (!o) return false;
        if (o->is_ship_class) {
            if (!std::isfinite(o->_scale)) return false;
            if (o->hull_box_set && (!all_finite(o->_shield_hull_box_center) ||
                                    !all_finite(o->_shield_hull_box_half)))
                return false;
            double bound;
            try {
                const double* R = detail::xform(c.m, *o).rot;
                for (int i = 0; i < 9; ++i)
                    if (!std::isfinite(R[i])) return false;
                bound = coll_bubble_bound_radius(c, ship.key) + rock.contact();
            } catch (const std::invalid_argument&) {
                return false;
            }
            if (!std::isfinite(bound)) return false;
            if (bound > reach) reach = bound;
        }
    }
    reach = reach * (1.0 + 1e-6);
    return dist2 >= reach * reach;
}

}  // namespace

void set_snapshot_probe(SnapshotProbe probe) { g_snapshot_probe = probe; }

// ── collisions.py tick_collisions: _apply_overlay_all, then the snapshot ───

std::vector<SnapshotFailure> CollisionStep::begin(
    std::vector<RosterEntry> roster,
    std::unordered_map<int64_t, SetFrame> frames, CollConstants k, double dt,
    bool resolve_pairs, bool npc_shields_off, int64_t player) {
    end();
    frames_ = std::move(frames);
    k_ = k;
    dt_ = dt;
    npc_shields_off_ = npc_shields_off;
    player_ = player;

    // _apply_overlay_all(objects, dt): EVERY collidable.
    const double decay = std::exp(-dt / k.decay_tau);
    for (const RosterEntry& e : roster) {
        const CollisionState* s = cs_.find(e.kind, e.key);
        if (!s || !s->overlay_set) continue;               // cv is None
        const std::array<double, 3> cv = s->overlay;
        if (!(cv[0] != 0.0 || cv[1] != 0.0 || cv[2] != 0.0)) continue;
        const Vec3 p = position(e.kind, e.key);            // GetTranslate
        set_position(e.kind, e.key,
                     {p[0] + cv[0] * dt, p[1] + cv[1] * dt,
                      p[2] + cv[2] * dt});
        CollisionState& w = cs_.state(e.kind, e.key);
        w.overlay = {cv[0] * decay, cv[1] * decay, cv[2] * decay};
    }

    std::vector<SnapshotFailure> failed;
    if (!resolve_pairs) return failed;   // disable_collisions_active()

    // The bodies of the entries whose collisions-on flag holds and that
    // are not warping (tests/helpers/collision_twins.py). A
    // body the snapshot cannot take is left out of the frame (decision
    // J-6): the frame goes on without it.
    const CollCtx c{m_, cs_, k_, npc_shields_off_, player_};
    for (size_t i = 0; i < roster.size(); ++i) {
        const RosterEntry& e = roster[i];
        const CollisionState* s = cs_.find(e.kind, e.key);
        if (s && !s->on) continue;
        if (e.kind == kCollObject && coll_is_warping(m_, e.key)) continue;
        Snap sn;
        sn.index = static_cast<int64_t>(i);
        sn.set = e.set;
        try {
            if (g_snapshot_probe != nullptr) g_snapshot_probe();
            sn.body = coll_snapshot(c, e.kind, e.key);
        } catch (const std::invalid_argument& ex) {
            failed.push_back({sn.index, ex.what()});
            continue;
        }
        if (e.kind == kCollChunk) {
            sn.rock = false;
            sn.obj_id = cs_.chunk(e.key)->obj_id;
        } else {
            const ObjectRow& o = *m_.object(e.key);   // the snapshot read it
            sn.rock = o.is_rock != 0;
            sn.obj_id = o.obj_id;
        }
        snap_.push_back(std::move(sn));
    }
    if (!failed.empty()) ++refusals_.snapshot_frames;
    live_ = true;
    return failed;
}

void CollisionStep::end() {
    live_ = false;
    snap_.clear();
    offsets_.clear();
    p_ = 0;
    q_ = 1;
}

// ── Live reads and writes ───────────────────────────────────────────────────

std::optional<Vec3> CollisionStep::offset(int64_t set_a, int64_t set_b) {
    // coll_offset_between's own first answer, without the cache lookup:
    // the commonest pair by far (frames.offset_between's `set_a is set_b`).
    if (set_a >= 0 && set_a == set_b) return Vec3{0.0, 0.0, 0.0};
    const auto key = std::make_pair(set_a, set_b);
    auto it = offsets_.find(key);
    if (it != offsets_.end()) return it->second;
    const auto off = coll_offset_between(set_a, set_b, frames_);
    offsets_.emplace(key, off);
    return off;
}

bool CollisionStep::row_alive(int kind, int64_t key) const {
    if (kind == kCollChunk) return cs_.chunk(key) != nullptr;
    return key >= 0 && m_.object(key) != nullptr;
}

// `peer_id in _collision_disabled_ids(obj)`.
bool CollisionStep::disabled(int kind, int64_t key, int64_t peer_id) const {
    const CollisionState* s = cs_.find(kind, key);
    if (!s) return false;
    return std::binary_search(s->disabled.begin(), s->disabled.end(),
                              peer_id);
}

// Whether GetTranslate / SetTranslateXYZ will succeed on this body.
bool CollisionStep::can_move(int kind, int64_t key) const {
    if (kind == kCollChunk) return cs_.chunk(key) != nullptr;
    const ObjectRow* o = m_.object(key);
    if (!o || !has_xform(*o)) return false;
    return store_.valid(static_cast<uint32_t>(o->xform_index),
                        static_cast<uint32_t>(o->xform_gen));
}

// GetTranslate(): the transform store slot (ObjectClass), the chunk's _loc.
Vec3 CollisionStep::position(int kind, int64_t key) const {
    if (kind == kCollChunk) {
        const ChunkRow* r = cs_.chunk(key);
        if (!r) throw std::runtime_error("collision step: chunk has no row");
        return r->loc;
    }
    const ObjectRow* o = m_.object(key);
    if (!o || !has_xform(*o))
        throw std::runtime_error("collision step: object has no transform");
    const auto p = store_.position(static_cast<uint32_t>(o->xform_index),
                                   static_cast<uint32_t>(o->xform_gen));
    return {p[0], p[1], p[2]};
}

// SetTranslateXYZ(x, y, z).
void CollisionStep::set_position(int kind, int64_t key, const Vec3& p) {
    if (kind == kCollChunk) {
        ChunkRow* r = cs_.chunk_mut(key);
        if (!r) throw std::runtime_error("collision step: chunk has no row");
        r->loc = p;   // the chunk's own record (Stage 11+12 Task C2)
        return;
    }
    const ObjectRow* o = m_.object(key);
    if (!o || !has_xform(*o))
        throw std::runtime_error("collision step: object has no transform");
    store_.set_position(static_cast<uint32_t>(o->xform_index),
                        static_cast<uint32_t>(o->xform_gen), p[0], p[1], p[2]);
}

// collision_state.add_overlay: overlay += d, from a zero overlay if unset.
void CollisionStep::add_overlay(int kind, int64_t key, double dx, double dy,
                                double dz) {
    CollisionState& s = cs_.state(kind, key);
    if (!s.overlay_set) {
        s.overlay_set = true;
        s.overlay = {0.0, 0.0, 0.0};
    }
    s.overlay[0] = s.overlay[0] + dx;
    s.overlay[1] = s.overlay[1] + dy;
    s.overlay[2] = s.overlay[2] + dz;
}

// A pair the step cannot decide (T20 slice 20-J, spec §10 ruling 23): counted
// by reason; the caller `continue`s, nothing written.
void CollisionStep::refuse(const char* why) { ++refusals_.pairs[why]; }

// ── resolve_collisions' pair loop + _respond_pair ───────────────────────────

std::optional<CollRecord> CollisionStep::next() {
    if (!live_) return std::nullopt;
    const size_t n = snap_.size();
    while (p_ < n) {
        if (q_ >= n) {
            ++p_;
            q_ = p_ + 1;
            continue;
        }
        const Snap& A = snap_[p_];
        const Snap& B = snap_[q_];
        ++q_;

        const std::optional<Vec3> off_opt = offset(A.set, B.set);
        if (!off_opt) continue;   // different frames never interact
        const Vec3 off = *off_opt;

        // _respond_pair: B, seen from A.
        CollBody a = A.body;
        CollBody b = B.body;
        b.center = detail::shifted(b.center, off);

        const CollCtx c{m_, cs_, k_, npc_shields_off_, player_};
        {
            const double dx = b.center[0] - a.center[0];
            const double dy = b.center[1] - a.center[1];
            const double dz = b.center[2] - a.center[2];
            const double dist2 = dx * dx + dy * dy + dz * dz;
            const double sum_r = a.contact() + b.contact();
            if (A.rock == B.rock) {
                // Not exactly one rock: _shield_pair is None, so
                // _hull_contact's sphere test is the pair's first answer.
                if (dist2 >= sum_r * sum_r) continue;
            } else if (cull_rock_pair(c, A.rock ? b : a, A.rock ? a : b,
                                      sum_r, dist2)) {
                continue;
            }
        }

        // The EnableCollisionsWith mask, live. A row gone since the
        // snapshot: refused (nothing of it can be read or written).
        if (!row_alive(A.body.kind, A.body.key) ||
            !row_alive(B.body.kind, B.body.key)) {
            refuse("a row was dropped mid-step");
            continue;
        }
        if (disabled(A.body.kind, A.body.key, B.obj_id) ||
            disabled(B.body.kind, B.body.key, A.obj_id))
            continue;

        CollRecord r;
        r.i = A.index;
        r.k = B.index;
        r.b_offset = off;
        r.movable_a = a.movable;
        r.movable_b = b.movable;
        HullContact h;
        try {
            const ShieldContact sh = coll_shield_contact(c, a, b);
            if (sh.kind == ShieldContact::Kind::Miss) continue;
            if (sh.kind == ShieldContact::Kind::Hit) {
                h = sh.hull;
                r.contact = sh.point;
                r.bubble = true;
                r.ship_is_a = sh.ship_is_a;
                r.shielded_a = sh.ship_is_a;
                r.shielded_b = !sh.ship_is_a;
            } else {
                const auto hc = coll_hull_contact(c, a, b, off);
                if (!hc) continue;
                h = *hc;
                r.contact = h.boundary_a;
                const bool flag = sh.kind == ShieldContact::Kind::Flag;
                r.shielded_a = flag && sh.ship_is_a;    // shielded is True
                r.shielded_b = flag && !sh.ship_is_a;   // shielded is False
            }
        } catch (const std::invalid_argument& ex) {
            refuse(ex.what());
            continue;
        }
        const double nx = h.normal[0], ny = h.normal[1], nz = h.normal[2];
        const double pen = h.pen;
        r.normal = h.normal;
        r.pen = pen;
        r.r_small = h.r_small;
        r.boundary_a = h.boundary_a;
        r.boundary_b = h.boundary_b;
        r.reach = h.reach;
        const double cx = h.boundary_a[0], cy = h.boundary_a[1],
                     cz = h.boundary_a[2];
        r.scuff_r = coll_scuff_radius(k_, h.r_small, pen);

        // Closing speed along the normal: centre-of-mass velocity only.
        const double rvx = b.velocity[0] - a.velocity[0];
        const double rvy = b.velocity[1] - a.velocity[1];
        const double rvz = b.velocity[2] - a.velocity[2];
        const double v_rel = rvx * nx + rvy * ny + rvz * nz;
        r.v_rel = v_rel;

        const double inv_sum = a.inv_mass + b.inv_mass;
        if (inv_sum <= 0.0) continue;   // two immovables

        if (v_rel >= 0.0) {
            // _grind_contact.
            if (!(dt_ > 0.0)) continue;
            const Vec3 va = contact_point_velocity(a, cx, cy, cz);
            const Vec3 vb = contact_point_velocity(b, cx, cy, cz);
            const double gx = vb[0] - va[0], gy = vb[1] - va[1],
                         gz = vb[2] - va[2];
            const double v_n = gx * nx + gy * ny + gz * nz;
            const double tx = gx - v_n * nx, ty = gy - v_n * ny,
                         tz = gz - v_n * nz;
            const double approach = v_n < 0.0 ? -v_n : 0.0;
            const double slip = std::sqrt(tx * tx + ty * ty + tz * tz +
                                          approach * approach);
            if (slip <= 0.0) continue;
            const double mu = 1.0 / inv_sum;
            const double damage = k_.grind_coeff * mu * slip * dt_;
            if (damage <= 0.0 || damage / dt_ < k_.grind_min_damage_rate)
                continue;
            const double tlen = std::sqrt(tx * tx + ty * ty + tz * tz);
            if (tlen > 1e-6) {
                r.has_tan = true;
                r.tan_a = {tx / tlen, ty / tlen, tz / tlen};
                r.tan_b = {-tx / tlen, -ty / tlen, -tz / tlen};
            }
            r.kind = kCollGrind;
            r.damage = damage;
            return r;
        }

        // The impact. Everything the step cannot decide is checked before
        // the first write, so a refusal leaves the pair untouched.
        if (!(inv_sum > 0.0)) {   // _ke_damage's assert (a NaN inv_sum)
            refuse("inv_sum is NaN (_ke_damage asserts)");
            continue;
        }
        if (k_.shield_splash_reach == 0.0) {
            refuse("SHIELD_SPLASH_REACH_PER_RADIUS is 0");
            continue;
        }
        if ((a.movable && !can_move(a.kind, a.key)) ||
            (b.movable && !can_move(b.kind, b.key))) {
            refuse("a mover has no valid transform");
            continue;
        }

        // Slip direction for the scuff.
        const double tvx = rvx - v_rel * nx, tvy = rvy - v_rel * ny,
                     tvz = rvz - v_rel * nz;
        const double tlen = std::sqrt(tvx * tvx + tvy * tvy + tvz * tvz);
        if (tlen > 1e-6) {
            r.has_tan = true;
            r.tan_a = {tvx / tlen, tvy / tlen, tvz / tlen};
            r.tan_b = {-tvx / tlen, -tvy / tlen, -tvz / tlen};
        }

        // Mass-weighted impulse magnitude.
        const double j = -(1.0 + k_.restitution) * v_rel / inv_sum;
        r.j = j;
        if (a.movable)
            add_overlay(a.kind, a.key, -(j * a.inv_mass * nx),
                        -(j * a.inv_mass * ny), -(j * a.inv_mass * nz));
        if (b.movable)
            add_overlay(b.kind, b.key, j * b.inv_mass * nx,
                        j * b.inv_mass * ny, j * b.inv_mass * nz);

        // Positional de-penetration, split by inverse mass (B in its own
        // set's coordinates: the push is a displacement).
        if (a.movable) {
            const double s = pen * a.inv_mass / inv_sum;
            const Vec3 p = position(a.kind, a.key);
            set_position(a.kind, a.key,
                         {p[0] - nx * s, p[1] - ny * s, p[2] - nz * s});
        }
        if (b.movable) {
            const double s = pen * b.inv_mass / inv_sum;
            const Vec3 p = position(b.kind, b.key);
            set_position(b.kind, b.key,
                         {p[0] + nx * s, p[1] + ny * s, p[2] + nz * s});
        }

        // _ke_damage and the shield flash's reach.
        const double mu = 1.0 / inv_sum;
        r.damage = k_.damage_coeff * 0.5 * mu * v_rel * v_rel;
        r.flash_r = h.r_small / k_.shield_splash_reach;
        r.kind = kCollImpact;
        return r;
    }
    end();
    return std::nullopt;
}

CollisionStep& collision_step() {
    static CollisionStep s(mirror(), transform_store(), collision_store());
    return s;
}

}  // namespace dauntless::combat
