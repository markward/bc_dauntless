#include "dauntless/combat/set_index.h"

#include <algorithm>

namespace dauntless::combat {

namespace {
void erase_value(std::vector<uint64_t>& v, uint64_t x) {
    v.erase(std::remove(v.begin(), v.end(), x), v.end());
}
}  // namespace

void SetIndex::bump(SetData& sd, int64_t target, int64_t delta) {
    if (target == kNoTarget) return;
    auto it = sd.counts.find(target);
    if (it == sd.counts.end()) {
        if (delta > 0) sd.counts[target] = delta;
        return;
    }
    it->second += delta;
    if (it->second <= 0) sd.counts.erase(it);
}

// An object's record lives exactly as long as some set holds it: the last
// release erases it, so set_target / set_is_ship on an unheld object do
// nothing (add receives the current values when it joins again).
void SetIndex::hold(IndexKey obj, IndexKey set, int64_t delta) {
    auto oi = objs_.find(obj);
    if (oi == objs_.end()) {
        if (delta > 0) {
            ObjInfo& fresh = objs_[obj];
            fresh.serial = next_serial_++;
            fresh.held.emplace_back(set, delta);
        }
        return;
    }
    auto& held = oi->second.held;
    for (auto it = held.begin(); it != held.end(); ++it) {
        if (it->first != set) continue;
        it->second += delta;
        if (it->second <= 0) held.erase(it);
        if (held.empty()) {
            if (oi->second.delete_me) --delete_me_records_;
            objs_.erase(oi);
        }
        return;
    }
    if (delta > 0) held.emplace_back(set, delta);
}

void SetIndex::add_entry_contrib(SetData& sd, IndexKey set, IndexKey obj) {
    hold(obj, set, 1);
    const ObjInfo& oi = objs_[obj];
    if (oi.is_ship) bump(sd, oi.target, 1);
}

void SetIndex::drop_entry_contrib(SetData& sd, IndexKey set, IndexKey obj) {
    auto oi = objs_.find(obj);
    if (oi != objs_.end() && oi->second.is_ship) bump(sd, oi->second.target, -1);
    hold(obj, set, -1);
}

void SetIndex::link_entry(SetData& sd, IndexKey obj, uint64_t seq) {
    auto& v = sd.by_obj[obj];
    v.push_back(seq);
    if (v.size() == 2) ++sd.dup_objs;
}

void SetIndex::unlink_entry(SetData& sd, IndexKey obj, uint64_t seq) {
    auto& v = sd.by_obj[obj];
    if (v.size() == 2) --sd.dup_objs;
    erase_value(v, seq);
    if (v.empty()) sd.by_obj.erase(obj);
}

void SetIndex::link_id(SetData& sd, int64_t id, uint64_t seq) {
    if (id != kNoId) sd.by_id[id].insert(seq);
}

void SetIndex::unlink_id(SetData& sd, int64_t id, uint64_t seq) {
    if (id == kNoId) return;
    auto it = sd.by_id.find(id);
    if (it == sd.by_id.end()) return;
    it->second.erase(seq);
    if (it->second.empty()) sd.by_id.erase(it);
}

// The object's recorded id changed (an add recording another one): every
// entry of it, in every set holding it, moves to the new id, and the record
// takes it.
void SetIndex::rekey_id(IndexKey obj, int64_t from, int64_t to) {
    auto oi = objs_.find(obj);
    if (oi == objs_.end() || from == to) return;
    oi->second.id = to;
    for (auto& [set, mult] : oi->second.held) {
        SetData& sd = sets_.at(set);
        auto bo = sd.by_obj.find(obj);
        if (bo == sd.by_obj.end()) continue;
        for (uint64_t seq : bo->second) {
            unlink_id(sd, from, seq);
            link_id(sd, to, seq);
        }
    }
}

bool SetIndex::has_duplicates(IndexKey set) const {
    auto si = sets_.find(set);
    return si != sets_.end() && si->second.dup_objs != 0;
}

std::optional<IndexKey> SetIndex::add(IndexKey set, std::string_view ident, IndexKey obj,
                                      bool is_ship, int64_t target_id, int64_t obj_id,
                                      bool is_rock, int64_t handle, bool is_planet,
                                      bool is_sun, bool delete_me, bool is_torpedo) {
    // An object some set holds keeps its record's serial even when this add
    // overwrites its own only entry (the record is dropped and made again
    // below): it was held throughout.
    std::optional<uint64_t> held_serial;
    if (auto found = objs_.find(obj); found != objs_.end()) {
        held_serial = found->second.serial;
        // Held elsewhere: equal to the stored values whenever the facade's
        // contract holds; applied through the re-counting path regardless.
        set_target(obj, target_id);
        set_is_ship(obj, is_ship);
        rekey_id(obj, found->second.id, obj_id);
    }
    if (!sets_.count(set)) set_order_.push_back(set);
    SetData& sd = sets_[set];
    std::optional<IndexKey> replaced;
    std::string key(ident);
    auto bi = sd.by_ident.find(key);
    uint64_t seq;
    if (bi != sd.by_ident.end()) {
        seq = bi->second;
        Entry& e = sd.entries[seq];
        replaced = e.obj;
        unlink_id(sd, objs_.at(e.obj).id, seq);  // before its record may go
        drop_entry_contrib(sd, set, e.obj);
        unlink_entry(sd, e.obj, seq);
        for (auto& [cls, seqs] : sd.buckets) seqs.erase(seq);
        e.obj = obj;
        e.leaving = false;
    } else {
        seq = sd.next_seq++;
        sd.entries[seq] = Entry{key, obj, false};
        sd.by_ident[key] = seq;
    }
    link_entry(sd, obj, seq);
    link_id(sd, obj_id, seq);
    if (!objs_.count(obj)) {
        ObjInfo& fresh = objs_[obj];
        fresh.serial = held_serial ? *held_serial : next_serial_++;
    }
    ObjInfo& oi = objs_[obj];
    oi.is_ship = is_ship;
    oi.is_rock = is_rock;
    oi.is_planet = is_planet;
    oi.is_sun = is_sun;
    oi.is_torpedo = is_torpedo;
    put_delete_me(oi, delete_me);
    oi.target = target_id;
    oi.id = obj_id;
    oi.handle = handle;
    add_entry_contrib(sd, set, obj);
    return replaced;
}

void SetIndex::mark_leaving(IndexKey set, std::string_view ident) {
    auto si = sets_.find(set);
    if (si == sets_.end()) return;
    auto bi = si->second.by_ident.find(std::string(ident));
    if (bi == si->second.by_ident.end()) return;
    si->second.entries[bi->second].leaving = true;
}

void SetIndex::hide_contacts(IndexKey set) {
    auto si = sets_.find(set);
    if (si == sets_.end()) return;
    for (auto& [seq, e] : si->second.entries) e.leaving = true;
}

bool SetIndex::visible(IndexKey set, IndexKey obj) const {
    auto si = sets_.find(set);
    if (si == sets_.end()) return false;
    auto bo = si->second.by_obj.find(obj);
    if (bo == si->second.by_obj.end()) return false;
    for (uint64_t seq : bo->second)
        if (!si->second.entries.at(seq).leaving) return true;
    return false;
}

bool SetIndex::holds(IndexKey set, IndexKey obj) const {
    auto si = sets_.find(set);
    return si != sets_.end() && si->second.by_obj.count(obj) != 0;
}

std::optional<IndexKey> SetIndex::object_at(IndexKey set, std::string_view ident) const {
    auto si = sets_.find(set);
    if (si == sets_.end()) return std::nullopt;
    auto bi = si->second.by_ident.find(std::string(ident));
    if (bi == si->second.by_ident.end()) return std::nullopt;
    return si->second.entries.at(bi->second).obj;
}

std::optional<IndexKey> SetIndex::next_after_id(IndexKey set, int64_t id) const {
    if (id == kNoId) return std::nullopt;
    auto si = sets_.find(set);
    if (si == sets_.end()) return std::nullopt;
    const SetData& sd = si->second;
    auto bi = sd.by_id.find(id);
    if (bi == sd.by_id.end() || bi->second.empty()) return std::nullopt;
    auto it = sd.entries.find(*bi->second.begin());  // the first match
    ++it;
    if (it == sd.entries.end()) it = sd.entries.begin();  // wrap
    return it->second.obj;
}

bool SetIndex::bucket_holds(IndexKey set, IndexKey cls, IndexKey obj) const {
    auto si = sets_.find(set);
    if (si == sets_.end()) return false;
    auto bi = si->second.buckets.find(cls);
    auto bo = si->second.by_obj.find(obj);
    if (bi == si->second.buckets.end() || bo == si->second.by_obj.end()) return false;
    for (uint64_t seq : bo->second)
        if (bi->second.count(seq) != 0) return true;
    return false;
}

std::optional<IndexKey> SetIndex::remove(IndexKey set, std::string_view ident) {
    auto si = sets_.find(set);
    if (si == sets_.end()) return std::nullopt;
    SetData& sd = si->second;
    auto bi = sd.by_ident.find(std::string(ident));
    if (bi == sd.by_ident.end()) return std::nullopt;
    uint64_t seq = bi->second;
    IndexKey obj = sd.entries[seq].obj;
    unlink_id(sd, objs_.at(obj).id, seq);  // before its record may go
    drop_entry_contrib(sd, set, obj);
    unlink_entry(sd, obj, seq);
    for (auto& [cls, seqs] : sd.buckets) seqs.erase(seq);
    sd.entries.erase(seq);
    sd.by_ident.erase(bi);
    return obj;
}

void SetIndex::set_target(IndexKey ship, int64_t target_id) {
    auto found = objs_.find(ship);
    if (found == objs_.end()) return;  // held by no set: add brings it
    ObjInfo& oi = found->second;
    if (oi.target == target_id) return;
    if (oi.is_ship) {
        for (auto& [set, mult] : oi.held) {
            SetData& sd = sets_[set];
            bump(sd, oi.target, -mult);
            bump(sd, target_id, mult);
        }
    }
    oi.target = target_id;
}

void SetIndex::set_is_ship(IndexKey obj, bool is_ship) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    ObjInfo& oi = found->second;
    if (oi.is_ship == is_ship) return;
    for (auto& [set, mult] : oi.held)
        bump(sets_[set], oi.target, is_ship ? mult : -mult);
    oi.is_ship = is_ship;
}

void SetIndex::set_is_rock(IndexKey obj, bool is_rock) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    found->second.is_rock = is_rock;
}

void SetIndex::set_is_planet(IndexKey obj, bool is_planet) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    found->second.is_planet = is_planet;
}

void SetIndex::set_is_sun(IndexKey obj, bool is_sun) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    found->second.is_sun = is_sun;
}

void SetIndex::set_delete_me(IndexKey obj, bool delete_me) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    put_delete_me(found->second, delete_me);
}

void SetIndex::set_is_torpedo(IndexKey obj, bool is_torpedo) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    found->second.is_torpedo = is_torpedo;
}

bool SetIndex::torpedo(IndexKey obj) const {
    auto found = objs_.find(obj);
    return found != objs_.end() && found->second.is_torpedo;
}

void SetIndex::put_delete_me(ObjInfo& oi, bool delete_me) {
    if (oi.delete_me == delete_me) return;
    oi.delete_me = delete_me;
    if (delete_me) ++delete_me_records_;
    else --delete_me_records_;
}

std::vector<std::string> SetIndex::flagged_idents(IndexKey set) const {
    std::vector<std::string> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    for (auto& [seq, e] : si->second.entries) {
        auto oi = objs_.find(e.obj);
        if (oi != objs_.end() && oi->second.delete_me) out.push_back(e.ident);
    }
    return out;
}

void SetIndex::set_handle(IndexKey obj, int64_t handle) {
    auto found = objs_.find(obj);
    if (found == objs_.end()) return;  // held by no set: add brings it
    found->second.handle = handle;
}

void SetIndex::clear_handles() {
    for (auto& [obj, oi] : objs_) oi.handle = kNoHandle;
}

std::optional<SetIndex::Record> SetIndex::record(IndexKey obj) const {
    auto oi = objs_.find(obj);
    if (oi == objs_.end()) return std::nullopt;
    const ObjInfo& o = oi->second;
    return Record{o.is_ship, o.is_rock,   o.handle,   o.serial,
                  o.is_planet, o.is_sun, o.delete_me};
}

std::vector<int64_t> SetIndex::handles(IndexKey set) const {
    std::vector<int64_t> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    out.reserve(si->second.entries.size());
    for (auto& [seq, e] : si->second.entries) {
        auto oi = objs_.find(e.obj);
        out.push_back(oi == objs_.end() ? kNoHandle : oi->second.handle);
    }
    return out;
}

std::optional<SetIndex::ClassFlags> SetIndex::flags(IndexKey obj) const {
    auto oi = objs_.find(obj);
    if (oi == objs_.end()) return std::nullopt;
    const ObjInfo& o = oi->second;
    return ClassFlags{o.is_ship, o.is_rock, o.is_planet, o.is_sun};
}

std::vector<IndexKey> SetIndex::members(IndexKey set) const {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    out.reserve(si->second.entries.size());
    for (auto& [seq, e] : si->second.entries) out.push_back(e.obj);
    return out;
}

bool SetIndex::has_bucket(IndexKey set, IndexKey cls) const {
    auto si = sets_.find(set);
    return si != sets_.end() && si->second.buckets.count(cls) != 0;
}

void SetIndex::create_bucket(IndexKey set, IndexKey cls,
                             const std::function<bool(IndexKey)>& member_of) {
    if (!sets_.count(set)) set_order_.push_back(set);
    SetData& sd = sets_[set];
    auto& seqs = sd.buckets[cls];
    seqs.clear();
    for (auto& [seq, e] : sd.entries)
        if (member_of(e.obj)) seqs.insert(seq);
}

bool SetIndex::drop_bucket(IndexKey set, IndexKey cls) {
    auto si = sets_.find(set);
    return si != sets_.end() && si->second.buckets.erase(cls) != 0;
}

std::vector<IndexKey> SetIndex::bucket_classes(IndexKey set) const {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    for (auto& [cls, seqs] : si->second.buckets) out.push_back(cls);
    return out;
}

void SetIndex::set_bucket_membership(IndexKey set, IndexKey cls, IndexKey obj, bool member) {
    auto si = sets_.find(set);
    if (si == sets_.end()) return;
    SetData& sd = si->second;
    auto bi = sd.buckets.find(cls);
    if (bi == sd.buckets.end()) return;
    auto oi = sd.by_obj.find(obj);
    if (oi == sd.by_obj.end()) return;
    for (uint64_t seq : oi->second) {
        if (member) bi->second.insert(seq);
        else bi->second.erase(seq);
    }
}

std::vector<IndexKey> SetIndex::bucket(IndexKey set, IndexKey cls) const {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    auto bi = si->second.buckets.find(cls);
    if (bi == si->second.buckets.end()) return out;
    for (uint64_t seq : bi->second) out.push_back(si->second.entries.at(seq).obj);
    return out;
}

std::vector<IndexKey> SetIndex::distinct_live(IndexKey set, IndexKey cls) const {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    auto bi = si->second.buckets.find(cls);
    if (bi == si->second.buckets.end()) return out;
    if (si->second.dup_objs == 0) {  // no object twice: nothing to de-duplicate
        out.reserve(bi->second.size());
        for (uint64_t seq : bi->second) {
            const Entry& e = si->second.entries.at(seq);
            if (!e.leaving) out.push_back(e.obj);
        }
        return out;
    }
    std::set<IndexKey> seen;
    for (uint64_t seq : bi->second) {
        const Entry& e = si->second.entries.at(seq);
        if (e.leaving) continue;
        if (seen.insert(e.obj).second) out.push_back(e.obj);
    }
    return out;
}

int64_t SetIndex::targeted_by(IndexKey set, int64_t target_id) const {
    auto si = sets_.find(set);
    if (si == sets_.end()) return 0;
    auto it = si->second.counts.find(target_id);
    return it == si->second.counts.end() ? 0 : it->second;
}

int64_t SetIndex::multiplicity(IndexKey set, IndexKey obj) const {
    auto si = sets_.find(set);
    if (si == sets_.end()) return 0;
    auto it = si->second.by_obj.find(obj);
    return it == si->second.by_obj.end() ? 0 : static_cast<int64_t>(it->second.size());
}

int64_t SetIndex::popularity(IndexKey set, IndexKey rater, int64_t target_id) const {
    if (target_id == kNoTarget) return 0;
    int64_t n = targeted_by(set, target_id);
    auto oi = objs_.find(rater);
    if (oi != objs_.end() && oi->second.is_ship && oi->second.target == target_id)
        n -= multiplicity(set, rater);
    return n;
}

int64_t SetIndex::obj_id(IndexKey obj) const {
    auto oi = objs_.find(obj);
    return oi == objs_.end() ? kNoId : oi->second.id;
}

int64_t SetIndex::popularity_by_key(IndexKey set, IndexKey rater, IndexKey candidate) const {
    return popularity(set, rater, obj_id(candidate));
}

std::vector<IndexKey> SetIndex::targeting(IndexKey set, int64_t target_id) const {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end() || target_id == kNoTarget) return out;
    for (auto& [seq, e] : si->second.entries) {
        auto oi = objs_.find(e.obj);
        if (oi != objs_.end() && oi->second.is_ship && oi->second.target == target_id)
            out.push_back(e.obj);
    }
    return out;
}

std::vector<IndexKey> SetIndex::sets_holding(IndexKey obj) const {
    std::vector<IndexKey> out;
    auto oi = objs_.find(obj);
    if (oi == objs_.end()) return out;
    for (auto& [set, mult] : oi->second.held) {
        const SetData& sd = sets_.at(set);
        auto bo = sd.by_obj.find(obj);
        if (bo == sd.by_obj.end()) continue;
        for (uint64_t seq : bo->second)
            if (!sd.entries.at(seq).leaving) { out.push_back(set); break; }
    }
    return out;
}

std::vector<IndexKey> SetIndex::held_sets(IndexKey obj) const {
    std::vector<IndexKey> out;
    auto oi = objs_.find(obj);
    if (oi == objs_.end()) return out;
    for (auto& [set, mult] : oi->second.held) out.push_back(set);
    return out;
}

std::vector<IndexKey> SetIndex::forget_set(IndexKey set) {
    std::vector<IndexKey> out;
    auto si = sets_.find(set);
    if (si == sets_.end()) return out;
    SetData& sd = si->second;
    for (auto& [seq, e] : sd.entries) {
        out.push_back(e.obj);
        hold(e.obj, set, -1);
    }
    out.push_back(set);
    sets_.erase(si);
    set_order_.erase(std::remove(set_order_.begin(), set_order_.end(), set), set_order_.end());
    return out;
}

std::vector<IndexKey> SetIndex::reset() {
    std::vector<IndexKey> out;
    for (auto& [set, sd] : sets_) {
        for (auto& [seq, e] : sd.entries) out.push_back(e.obj);
        out.push_back(set);
    }
    sets_.clear();
    set_order_.clear();
    objs_.clear();
    delete_me_records_ = 0;
    return out;
}

std::vector<IndexKey> SetIndex::sets() const { return set_order_; }

std::size_t SetIndex::entry_count(IndexKey set) const {
    auto si = sets_.find(set);
    return si == sets_.end() ? 0 : si->second.entries.size();
}

std::size_t SetIndex::entry_count() const {
    std::size_t n = 0;
    for (auto& [set, sd] : sets_) n += sd.entries.size();
    return n;
}

}  // namespace dauntless::combat
