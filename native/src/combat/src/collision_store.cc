// Collision-owned state -- see collision_store.h.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/collision_store.h"

#include <algorithm>
#include <stdexcept>
#include <utility>

namespace dauntless::combat {

namespace {
std::unordered_map<int64_t, CollisionState>& table_of(
    std::unordered_map<int64_t, CollisionState>& o,
    std::unordered_map<int64_t, CollisionState>& c, int kind) {
    if (kind == kCollObject) return o;
    if (kind == kCollChunk) return c;
    throw std::invalid_argument("collision store: unknown kind");
}
}  // namespace

CollisionState& CollisionStore::state(int kind, int64_t key) {
    return table_of(objects_, chunks_, kind)[key];
}

const CollisionState* CollisionStore::find(int kind, int64_t key) const {
    auto& self = const_cast<CollisionStore&>(*this);
    auto& t = table_of(self.objects_, self.chunks_, kind);
    auto it = t.find(key);
    return it == t.end() ? nullptr : &it->second;
}

void CollisionStore::forget(int kind, int64_t key) {
    table_of(objects_, chunks_, kind).erase(key);
    if (kind == kCollObject) pieces_.erase(key);
    if (kind == kCollChunk && chunk_rows_.erase(key) != 0)
        chunk_order_.erase(
            std::find(chunk_order_.begin(), chunk_order_.end(), key));
}

void CollisionStore::set_pieces(int64_t handle, std::vector<HullPiece> pieces,
                                bool has_bounds) {
    if (!has_bounds) {
        pieces_.erase(handle);
        return;
    }
    pieces_[handle] = std::move(pieces);
}

const std::vector<HullPiece>* CollisionStore::pieces(int64_t handle) const {
    auto it = pieces_.find(handle);
    return it == pieces_.end() ? nullptr : &it->second;
}

void CollisionStore::set_chunk(int64_t key, const ChunkRow& row) {
    if (chunk_rows_.insert_or_assign(key, row).second)
        chunk_order_.push_back(key);
}

const ChunkRow* CollisionStore::chunk(int64_t key) const {
    auto it = chunk_rows_.find(key);
    return it == chunk_rows_.end() ? nullptr : &it->second;
}

ChunkRow* CollisionStore::chunk_mut(int64_t key) {
    auto it = chunk_rows_.find(key);
    return it == chunk_rows_.end() ? nullptr : &it->second;
}

int64_t CollisionStore::add_chunk() { return next_chunk_++; }

void CollisionStore::clear() {
    objects_.clear();
    chunks_.clear();
    pieces_.clear();
}

void CollisionStore::clear_chunks() {
    chunks_.clear();
    chunk_rows_.clear();
    chunk_order_.clear();
}

CollisionStore& collision_store() {
    static CollisionStore s;
    return s;
}

}  // namespace dauntless::combat
