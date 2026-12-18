#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "dauntless/combat/collision_frames.h"
#include "dauntless/combat/collision_geometry.h"
#include "dauntless/combat/collision_store.h"
#include "dauntless/combat/mirror.h"

// The native collision step (native App layer, Stage 1, Task 5; design
// docs/superpowers/specs/2026-11-12-native-app-stage1-collisions-design.md
// section 3). The C++ twin of engine/appc/collisions.py's LOOP --
// tick_collisions, _apply_overlay_all, resolve_collisions -- as a resumable
// session that STOPS at every contact so its events and damage run between
// segments (native/src/host/collision_stops.h, the stop loop, since native
// App layer Stage 11+12 Task C4; engine/appc/native_collisions.py the
// setup). Its frozen Python oracle was retired with C4 (ruling 24): the
// contract is the recorded vectors, tests/unit/test_collision_vectors.py
// (R2); a change here that moves one is a behaviour change. The Python
// names in this file and collision_step.cc name the DELETED Python each block
// was ported from (T20 slice 20-J deleted the loop, spec §10 ruling 23); its
// pair geometry's answers are recorded test vectors, tests/fixtures/
// collision_geometry_vectors.json.gz.
//
// THE SESSION.
//   coll_begin: _apply_overlay_all over EVERY roster entry (position +=
//     overlay * dt, overlay *= exp(-dt / tau); a chunk's into its pose row),
//     then, unless !resolve_pairs (the dev Disable Collisions toggle: the
//     overlays still decay), the snapshot: collisions._resolve_body of each
//     entry whose collisions_enabled twin (tests/helpers/collision_twins.py)
//     holds (the collisions-on flag and
//     !coll_is_warping), in roster order. A body the snapshot cannot take (a
//     twin's std::invalid_argument) is LEFT OUT OF THE FRAME (T20 slice
//     20-J, spec §10 ruling 23, decision J-6): it meets nothing this frame,
//     the rest of the snapshot is walked. Returns those entries (the driver
//     logs each reason once); a frame that left one out is counted
//     (refusals().snapshot_frames). Inside the snapshot's try, before each
//     body, the probe set_snapshot_probe() installed runs (TEST ONLY: the
//     host's "coll.snapshot" fault point; null in play).
//   coll_next: walks every pair (i, k), i < k, of the snapshot in index
//     order (design section 6 call 10: Python's broadphase grid is
//     conservative, so the contacts and their order are the same). Per
//     pair, as the deleted resolve_collisions + _respond_pair did it (T20
//     slice 20-J; their geometry's answers recorded test vectors):
//       - frames.offset_between (cached per set pair; nullopt skips);
//       - for a pair that is not one rock and one non-rock, _hull_contact's
//         first test (the snapshot spheres) -- the Python's own first
//         observable test for such a pair, done before the mask only
//         because neither reads anything the other writes;
//       - the EnableCollisionsWith mask, read LIVE from the store;
//       - _shield_contact, then _hull_contact (the geometry twins; live
//         reads: piece culls, shields, rotation, as the Python reads them);
//       - the impulse into both overlays, then the de-penetration, written
//         to the transform store or the chunk row (positions read live);
//     then returns an IMPACT record. A receding pair whose grind damage
//     passes kGrindMinDamageRate returns a GRIND record (nothing applied
//     here: a grind's only effects are the stop's). A pair the step cannot
//     decide -- a twin's fallback (std::invalid_argument), a row dropped
//     mid-step, a NaN inverse-mass sum, a zero shield-splash reach, a mover
//     with no valid transform -- is a COUNTED REFUSAL (T20 slice 20-J, spec
//     §10 ruling 23: the Python fallback and the ASK path are deleted): the
//     pair is skipped with NOTHING applied (every refusal precedes the
//     pair's first write), counted by reason (refusals().pairs), and the
//     walk goes on to the next pair -- it took the same step of the walk as
//     a skipped pair, so the remaining pairs are met in the same order.
//     nullopt: the walk is done.
//   Everything the walk reads after a stop is read again, never cached
//   across it: rows, the store, the disabled ids. What Python snapshots at
//   the start (bodies, sets, rock flags, ObjIDs) is snapshotted at begin.
//   A chunk's moves land in its record (ChunkRow, the chunk itself since
//   native App layer Stage 11+12 Task C2): nothing is written back.
//
// A raise inside the step (not a stop) leaves the pairs before it applied and
// none after: no pair is ever resolved twice (kernel M's rule). The next
// coll_begin starts a new session.

namespace dauntless::combat {

// One collision-roster entry (tests/helpers/collision_diff.iter_collidables): kCollObject + a mirror Object handle, or
// kCollChunk + a chunk key. `set`: its containing set's mirror handle (-1
// none) -- the binding fills it from the row (ObjectRow::_containing_set, a
// NativeRefField, what GetContainingSet returns; ChunkRow::set).
struct RosterEntry {
    int kind = kCollObject;
    int64_t key = -1;
    int64_t set = -1;
};

struct SnapshotFailure {
    int64_t index = -1;   // roster index
    std::string why;
};

enum CollRecordKind : int { kCollImpact = 1, kCollGrind = 2 };

// One stop. Every number is the deleted _respond_pair's / _grind_contact's own.
// Positions are in A's set-local frame; `b_offset` hands B's back.
struct CollRecord {
    int kind = 0;
    int64_t i = -1, k = -1;   // roster indices of A and B
    Vec3 contact{0, 0, 0};    // the bubble point, else boundary_a
    Vec3 normal{0, 0, 0};     // A -> B
    double pen = 0.0, r_small = 0.0;
    Vec3 boundary_a{0, 0, 0}, boundary_b{0, 0, 0};
    double reach = 0.0;
    double j = 0.0, v_rel = 0.0;   // IMPACT
    double damage = 0.0, scuff_r = 0.0;
    double flash_r = 0.0;          // IMPACT
    bool has_tan = false;
    Vec3 tan_a{0, 0, 0}, tan_b{0, 0, 0};
    bool shielded_a = false, shielded_b = false;
    // A bubble contact (_shield_contact's tuple): the ship's boundary is the
    // bubble point; its shield point is that point (B's: shifted back).
    bool bubble = false, ship_is_a = false;
    Vec3 b_offset{0, 0, 0};
    bool movable_a = false, movable_b = false;
};

// The step's refusals since the last reset_refusals() (T20 slice 20-J):
// the frames that left a body out of their snapshot, and the pairs refused,
// by reason. native_collisions.counts() reports them as python_frames,
// asks and ask_reasons (Ruling T20-23, decision J-4 (a): the recorded key
// set is kept).
struct CollRefusals {
    std::uint64_t snapshot_frames = 0;
    std::map<std::string, std::uint64_t> pairs;
};

// TEST ONLY: called inside the snapshot's try before each body is taken
// (the host's "coll.snapshot" fault point, which throws there when a test
// armed it). Null in play; set once at install.
using SnapshotProbe = void (*)();
void set_snapshot_probe(SnapshotProbe probe);

class CollisionStep {
public:
    CollisionStep(Mirror& m, TransformStore& store, CollisionStore& cs)
        : m_(m), store_(store), cs_(cs) {}

    std::vector<SnapshotFailure> begin(
        std::vector<RosterEntry> roster,
        std::unordered_map<int64_t, SetFrame> frames, CollConstants k,
        double dt, bool resolve_pairs, bool npc_shields_off, int64_t player);
    std::optional<CollRecord> next();
    void end();

    // A copy of the refusal counters (refusal_counts) and their reset.
    // Main thread, the GIL held, no compute released (the walk writes them).
    CollRefusals refusals() const { return refusals_; }
    void reset_refusals() { refusals_ = CollRefusals{}; }

private:
    struct Snap {
        int64_t index = -1;   // roster index
        CollBody body;
        int64_t set = -1;
        bool rock = false;
        int64_t obj_id = -1;
    };

    std::optional<Vec3> offset(int64_t set_a, int64_t set_b);
    bool row_alive(int kind, int64_t key) const;
    bool disabled(int kind, int64_t key, int64_t peer_id) const;
    bool can_move(int kind, int64_t key) const;
    Vec3 position(int kind, int64_t key) const;
    void set_position(int kind, int64_t key, const Vec3& p);
    void add_overlay(int kind, int64_t key, double dx, double dy, double dz);
    void refuse(const char* why);

    Mirror& m_;
    TransformStore& store_;
    CollisionStore& cs_;

    bool live_ = false;
    std::unordered_map<int64_t, SetFrame> frames_;
    CollConstants k_;
    double dt_ = 0.0;
    bool npc_shields_off_ = false;
    int64_t player_ = -1;
    std::vector<Snap> snap_;
    size_t p_ = 0, q_ = 1;
    std::map<std::pair<int64_t, int64_t>, std::optional<Vec3>> offsets_;
    CollRefusals refusals_;
};

// The process-wide step over mirror(), transform_store() and
// collision_store().
CollisionStep& collision_step();

}  // namespace dauntless::combat
