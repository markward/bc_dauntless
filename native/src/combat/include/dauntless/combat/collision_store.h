#pragma once

#include <array>
#include <cstdint>
#include <unordered_map>
#include <vector>

// Collision-owned state, held in C++ instead of in Python instance
// __dict__s (native App layer, Stage 1, design section 2.1): the knockback
// overlay (engine/appc/collisions.py's decaying _collision_velocity), the
// SDK's per-object SetCollisionsOn flag, and the EnableCollisionsWith
// disabled-id set. Read and written from Python through
// engine/appc/collision_state.py.
//
// KEYS. kCollObject: the mirror Object handle (the state is forgotten when
// that row is unregistered, so a freed handle never carries state).
// kCollChunk: a key from add_chunk(), for debris chunks, which have no
// mirror row.
namespace dauntless::combat {

enum CollisionKind : int { kCollObject = 0, kCollChunk = 1 };

struct CollisionState {
    bool overlay_set = false;
    std::array<double, 3> overlay{0.0, 0.0, 0.0};
    bool on = true;
    std::vector<int64_t> disabled;  // sorted, unique
};

// One hull piece sphere, as hull_bounds caches it (design section 2.2).
// centre: body frame, GU at scale 1. part_slot: an index into the ship's
// mirror pose table, or -1 for an untagged piece.
struct HullPiece {
    std::array<double, 3> centre{0.0, 0.0, 0.0};
    double radius = 0.0;
    int64_t part_slot = -1;
};

// A debris chunk's pose row (DebrisChunk, engine/appc/debris_chunk.py),
// pushed by collision_state.push_chunk: GetWorldLocation (`_loc`),
// GetWorldRotation (`_rot`, row-major m00..m22 as TGMatrix3 stores it),
// GetVelocity (`_vel`), the body-frame `_current_angular_velocity`
// (`ang_set` false for None), GetMass, GetRadius, GetScale, GetObjID and
// its `_containing_set`'s mirror Set handle (-1 none).
struct ChunkRow {
    std::array<double, 3> loc{0.0, 0.0, 0.0};
    double rot[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    std::array<double, 3> vel{0.0, 0.0, 0.0};
    std::array<double, 3> ang{0.0, 0.0, 0.0};
    bool ang_set = false;
    double mass = 0.0, radius = 0.0, scale = 1.0;
    int64_t obj_id = -1;
    int64_t set = -1;
};

class CollisionStore {
public:
    // The state under (kind, key), created default if absent.
    CollisionState& state(int kind, int64_t key);
    const CollisionState* find(int kind, int64_t key) const;
    void forget(int kind, int64_t key);
    int64_t add_chunk();
    // Hull pieces per mirror Object handle. `has_bounds` is
    // hull_bounds.has_hull_bounds (the cache is non-empty): false erases;
    // true keeps the entry even when `pieces` is empty (every cached piece
    // is on a severed part, so none is pushed -- a narrow-phase miss, not
    // "no pieces").
    void set_pieces(int64_t handle, std::vector<HullPiece> pieces,
                    bool has_bounds);
    // nullptr when the object has no hull bounds (has_hull_bounds false);
    // possibly empty when it has bounds but every piece is severed.
    const std::vector<HullPiece>* pieces(int64_t handle) const;
    // Debris chunk pose rows, by chunk key; forget(kCollChunk) drops one.
    void set_chunk(int64_t key, const ChunkRow& row);
    // nullptr when the chunk has no row.
    const ChunkRow* chunk(int64_t key) const;
    ChunkRow* chunk_mut(int64_t key);
    void clear();

private:
    std::unordered_map<int64_t, CollisionState> objects_;
    std::unordered_map<int64_t, CollisionState> chunks_;
    std::unordered_map<int64_t, std::vector<HullPiece>> pieces_;
    std::unordered_map<int64_t, ChunkRow> chunk_rows_;
    int64_t next_chunk_ = 1;
};

CollisionStore& collision_store();

}  // namespace dauntless::combat
