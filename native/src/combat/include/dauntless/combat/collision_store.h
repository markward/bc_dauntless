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

class CollisionStore {
public:
    // The state under (kind, key), created default if absent.
    CollisionState& state(int kind, int64_t key);
    const CollisionState* find(int kind, int64_t key) const;
    void forget(int kind, int64_t key);
    int64_t add_chunk();
    // Hull pieces per mirror Object handle; an empty vector erases.
    void set_pieces(int64_t handle, std::vector<HullPiece> pieces);
    // nullptr when the object has none (has_hull_bounds false).
    const std::vector<HullPiece>* pieces(int64_t handle) const;
    void clear();

private:
    std::unordered_map<int64_t, CollisionState> objects_;
    std::unordered_map<int64_t, CollisionState> chunks_;
    std::unordered_map<int64_t, std::vector<HullPiece>> pieces_;
    int64_t next_chunk_ = 1;
};

CollisionStore& collision_store();

}  // namespace dauntless::combat
