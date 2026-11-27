#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <unordered_map>
#include <vector>

// Collision-owned state, held in C++ instead of in Python instance
// __dict__s (native App layer, Stage 1, design section 2.1): the knockback
// overlay (engine/appc/collisions.py's decaying _collision_velocity), the
// SDK's per-object SetCollisionsOn flag, and the EnableCollisionsWith
// disabled-id set. Read and written from Python through
// engine/appc/collision_state.py; the SDK doors SetCollisionsOn /
// EnableCollisionsWith are C (native/src/host/collision_doors.h).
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
    // THE SUPERSEDE COUNTS (native/src/host/collision_doors.h; T20 slice
    // 20-J, Ruling CPA-83): the main thread's SetCollisionsOn writes, and its
    // EnableCollisionsWith writes per peer ObjID. A queued off-main write
    // lands only if its key's count is unchanged. The step never reads them.
    uint64_t on_writes = 0;
    std::map<int64_t, uint64_t> with_writes;
};

// One hull piece sphere, as hull_bounds caches it (design section 2.2).
// centre: body frame, GU at scale 1. part_slot: an index into the ship's
// mirror pose table, or -1 for an untagged piece.
struct HullPiece {
    std::array<double, 3> centre{0.0, 0.0, 0.0};
    double radius = 0.0;
    int64_t part_slot = -1;
};

// A debris chunk's RECORD (native App layer Stage 11+12 Task C2: the record
// IS the chunk; engine/appc/debris_chunk.py's DebrisChunk is a thin class
// whose getters read it, native/src/host/debris_chunks.h ticks it). The
// pose: GetWorldLocation (`loc`, the PIECE's centre), GetWorldRotation
// (`rot`, row-major m00..m22 as TGMatrix3 stores it), GetVelocity (`vel`),
// the body-frame tumble (`ang`, `ang_set` false for None), GetMass,
// GetRadius, GetScale, GetObjID and its containing set's mirror Set handle
// (-1 none; generation-checked, so a freed set's recycled row is never
// read as it). The rest is the tick's: `centroid` (body frame of the
// parent, GU; `centroid_set` false for None), `render_scale`
// (BC_MODEL_SCALE * scale, the pushed matrix's uniform scale), the render
// instance (`iid_index` / `iid_gen`; `has_iid` false for an iid that is no
// InstanceId: a test double, which draws nothing), `cells`
// (component_cells) and `frame_hidden` (the tick hid the instance: its set
// is outside the viewed frame).
struct ChunkRow {
    std::array<double, 3> loc{0.0, 0.0, 0.0};
    double rot[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    std::array<double, 3> vel{0.0, 0.0, 0.0};
    std::array<double, 3> ang{0.0, 0.0, 0.0};
    bool ang_set = false;
    double mass = 0.0, radius = 0.0, scale = 1.0;
    int64_t obj_id = -1;
    int64_t set = -1;
    std::array<double, 3> centroid{0.0, 0.0, 0.0};
    bool centroid_set = false;
    double render_scale = 0.0;
    bool has_iid = false;
    uint32_t iid_index = 0, iid_gen = 0;
    int64_t cells = 0;
    bool frame_hidden = false;
};

class CollisionStore {
public:
    // The state under (kind, key), created default if absent.
    CollisionState& state(int kind, int64_t key);
    const CollisionState* find(int kind, int64_t key) const;
    // How many states the table of `kind` holds (tests: the released
    // collision walk never inserts, combat_coll_begin pre-creates).
    std::size_t state_count(int kind) const;
    void forget(int kind, int64_t key);
    // A new chunk key (never reissued in this process).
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
    // Debris chunk records, by chunk key, and THE LIVE ORDER (spawn order,
    // the oldest first: debris_chunk.live(), the cap's eviction order and the
    // collision roster's chunk tail). set_chunk appends a new key to the
    // order; forget(kCollChunk) drops the record, its state and its place.
    void set_chunk(int64_t key, const ChunkRow& row);
    // nullptr when the chunk has no row.
    const ChunkRow* chunk(int64_t key) const;
    ChunkRow* chunk_mut(int64_t key);
    const std::vector<int64_t>& chunk_order() const { return chunk_order_; }
    // The collision state (overlays, flags, disabled ids) and the pieces;
    // NOT the chunk records, which are the chunk table's
    // (debris_chunks.h: chunks_clear drops them with their instances).
    void clear();
    // Every chunk record and its place (chunks_clear).
    void clear_chunks();

private:
    std::unordered_map<int64_t, CollisionState> objects_;
    std::unordered_map<int64_t, CollisionState> chunks_;
    std::unordered_map<int64_t, std::vector<HullPiece>> pieces_;
    std::unordered_map<int64_t, ChunkRow> chunk_rows_;
    std::vector<int64_t> chunk_order_;
    int64_t next_chunk_ = 1;
};

CollisionStore& collision_store();

}  // namespace dauntless::combat
