#pragma once

#include <cstdint>
#include <optional>

#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"

// The native contact geometry of the collision walk (native App layer,
// Stage 1, Task 4; design docs/superpowers/specs/
// 2026-11-12-native-app-stage1-collisions-design.md sections 2-3). Each
// function is the C++ twin of the engine/appc/collisions.py helper named in
// its comment (the pair geometry the deleted Python loop used -- the piece
// narrow phase, the hull and shield contacts -- deleted by T20 slice 20-J;
// its frozen copy's answers are recorded test vectors, tests/fixtures/
// collision_geometry_vectors.json.gz), ported
// statement by statement: double everywhere, the same
// operand order, py_pow / py_min / py_max for `**` / min / max, every NaN
// branch as Python's comparison takes it. Pinned bitwise by
// tests/unit/test_native_collision_geometry.py.
//
// A roster entry is (kind, key): kCollObject with a mirror Object handle, or
// kCollChunk with a debris chunk's key (its pose row, CollisionStore::chunk).
// Live reads (the piece culls' GetWorldLocation, as the Python) go to the
// transform store through the Mirror, or to the chunk row.
//
// FALLBACK. A twin throws std::invalid_argument (Python ValueError) when it
// cannot answer as the Python would: a stale or unnamed handle, an invalid
// transform, a chunk with no pose row, a value the mirror marks
// unrepresentable (a `_velocity` or `_current_angular_velocity` that is not a
// TGPoint3), a piece's stale part slot, a division the Python would raise on,
// or beam_geometry::shields_block's own fallbacks. The walk (Task 5) turns
// the throw into a counted refusal (T20 slice 20-J: the ASK path is
// deleted).

namespace dauntless::combat {

// The module constants, pushed by Python by name (native_collisions.
// constants()); none is typed in C++.
struct CollConstants {
    double restitution = 0.0;             // COLLISION_RESTITUTION
    double damage_coeff = 0.0;            // COLLISION_DAMAGE_COEFF
    double decay_tau = 0.0;               // COLLISION_DECAY_TAU
    double fallback_mass = 0.0;           // COLLISION_FALLBACK_MASS
    double grind_coeff = 0.0;             // COLLISION_GRIND_COEFF
    double grind_min_damage_rate = 0.0;   // kGrindMinDamageRate
    double radius_scale = 0.0;            // COLLISION_RADIUS_SCALE
    double scuff_min = 0.0;               // SCUFF_RADIUS_MIN_GU
    double scuff_max = 0.0;               // SCUFF_RADIUS_MAX_GU
    double shield_axis_scale = 0.0;       // SHIELD_ELLIPSOID_AXIS_SCALE
    double shield_splash_reach = 0.0;     // SHIELD_SPLASH_REACH_PER_RADIUS
};

// What every twin reads besides its arguments. `npc_shields_off` is the dev
// cheat (dev_combat_cheats.disable_npc_shields_active()) and `player` the
// current player's Object handle (-1 none), as beam_geometry::shields_block
// takes them.
struct CollCtx {
    const Mirror& m;
    const CollisionStore& store;
    CollConstants k;
    bool npc_shields_off = false;
    int64_t player = -1;
};

// collisions._Body. `center` is in the pair's (A's) frame once the caller
// has shifted B (the deleted `_respond_pair`'s `replace(b, center=...)`).
struct CollBody {
    int kind = kCollObject;
    int64_t key = -1;
    Vec3 center{0.0, 0.0, 0.0};
    double radius = 0.0, inv_mass = 0.0;
    bool movable = false;
    Vec3 velocity{0.0, 0.0, 0.0}, angular{0.0, 0.0, 0.0};
    double shrink = 0.0;
    double contact() const { return radius * shrink; }
};

// collisions._resolve_body(obj): the centre is GetWorldLocation (the
// transform store, or the chunk's loc).
CollBody coll_snapshot(const CollCtx& c, int kind, int64_t key);

// collisions.world_radius.
double coll_world_radius(const CollCtx& c, int kind, int64_t key);

// collisions._deepest_piece_overlap: None (a side has no pieces), a miss
// (pieces, none overlapping), or the deepest pair, every centre in A's frame.
struct PieceOverlap {
    enum class Kind { None, Miss, Hit } kind = Kind::None;
    Vec3 ca{0.0, 0.0, 0.0};
    double ra = 0.0;
    Vec3 cb{0.0, 0.0, 0.0};
    double rb = 0.0;
};
PieceOverlap coll_deepest_piece_overlap(const CollCtx& c, int kind_a,
                                        int64_t key_a, int kind_b,
                                        int64_t key_b, const Vec3& b_offset);

// collisions._closest_on_ellipsoid (64 bisection steps).
Vec3 coll_closest_on_ellipsoid(const Vec3& e, const Vec3& y);

// collisions._bubble_contact(ship, rock): use the hull contact (Python
// None), a miss (_BUBBLE_MISS), or a hit (point, normal, pen).
struct BubbleResult {
    enum class Kind { UseHull, Miss, Hit } kind = Kind::UseHull;
    Vec3 point{0.0, 0.0, 0.0}, normal{0.0, 0.0, 0.0};
    double pen = 0.0;
};
BubbleResult coll_bubble_contact(const CollCtx& c, const CollBody& ship,
                                 const CollBody& rock);

// collisions._hull_contact's tuple.
struct HullContact {
    Vec3 normal{0.0, 0.0, 0.0};
    double pen = 0.0, r_small = 0.0;
    Vec3 boundary_a{0.0, 0.0, 0.0}, boundary_b{0.0, 0.0, 0.0};
    double reach = 0.0;
};
std::optional<HullContact> coll_hull_contact(const CollCtx& c,
                                             const CollBody& a,
                                             const CollBody& b,
                                             const Vec3& b_offset);

// collisions._shield_contact: None (not a rock meeting raised shields), a
// miss, Flag (Python returns the bool ship_is_a: shields up, no bubble to
// meet), or the bubble contact (_hull_contact's fields plus the bubble point
// and ship_is_a).
struct ShieldContact {
    enum class Kind { None, Miss, Flag, Hit } kind = Kind::None;
    bool ship_is_a = false;
    HullContact hull;   // Hit only
    Vec3 point{0.0, 0.0, 0.0};
};
ShieldContact coll_shield_contact(const CollCtx& c, const CollBody& a,
                                  const CollBody& b);

// bubble_bound_radius(ship) (Python reference:
// tests/helpers/combat_geometry_twins.py): a radius about the ship's centre
// that bounds its shield bubble (and its own sphere). `ship` is a mirror
// Object handle; throws (fall back) for a stale one.
double coll_bubble_bound_radius(const CollCtx& c, int64_t ship);

// collisions.scuff_radius_gu.
double coll_scuff_radius(const CollConstants& k, double r_small, double pen);

}  // namespace dauntless::combat
