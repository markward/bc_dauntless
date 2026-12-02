// SetIndex: the native mirror of SetClass._objects for class lists and
// (set, target) counts. Semantics: one entry per identifier, dict slot order
// (an overwrite keeps the slot's sequence number, a pop-and-re-add goes to the
// end), multiplicity (an object under two identifiers is two entries), and a
// LEAVING flag that hides an entry from the contact view only.
//
// Native-reader contract. Keys are BORROWED `PyObject*` addresses: the set's
// `_objects` dict keeps each member alive and a weakref callback forgets a
// set as it dies (native/src/host/set_index_bindings.cc, namespace si). So
// a key is valid only for as long as no Python can run:
//  - read the index only under the GIL, on the main thread;
//  - never hold a key (or a vector of keys) across a call that can run
//    Python or allocate a Python object: any allocation can run a cyclic
//    collection whose weakref callbacks forget and free sets, and any
//    isinstance can run arbitrary Python. Turn keys into owned references
//    (or finish with them) first.
// The index never dereferences a key itself.
#pragma once

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace dauntless::combat {

using IndexKey = std::uintptr_t;  // object identity; 0 = none
constexpr int64_t kNoTarget = -1;
constexpr int64_t kNoId = -1;  // an object with no GetObjID()
constexpr int64_t kNoHandle = -1;  // an object with no mirror row

class SetIndex {
public:
    // Returns the object an overwrite replaced (the caller drops that
    // reference). An overwrite clears LEAVING and removes the slot from every
    // bucket (the caller re-asserts membership of the new object).
    //
    // `is_ship` / `target_id` must equal what was last pushed through
    // set_is_ship / set_target for an object some set already holds. The
    // facade (engine/appc/set_index.py) guarantees it: a target changes only
    // through ShipClass.SetTarget, which calls set_target, and a class never
    // (no class change exists in the engine: T20 slice 20-Xb X-6). Should they
    // ever differ, add applies them through set_target / set_is_ship first,
    // so every other set holding the object is re-counted, never drifted.
    //
    // Per-object records (class flag, target, own id) exist only while some
    // set holds the object: the last remove / forget_set erases it, and
    // set_target / set_is_ship on an object held by no set do nothing.
    //
    // `obj_id` is the object's own GetObjID() (kNoId for none): the id other
    // ships' targets are counted under, so a native reader holding only the
    // candidate's key can ask popularity_by_key.
    //
    // `is_rock` is the object record's rock flag, kept like `is_ship`: pushed
    // at add and by the flag's writer (set_is_rock). It counts nothing;
    // the native rosters read it (flags) to leave rocks out (native App
    // layer Stage 3c, spec 2026-11-14 section 4.5).
    //
    // `handle` is the object's mirror row handle (the handle its native base carries,
    // kNoHandle for none), read once by the facade at the door: ONE per
    // object, shared by every entry of it (native App layer Stage 3e Task 7,
    // spec 2026-11-14-native-app-stage3e-close section 5; our design). The
    // native rosters read it instead of the object's dict.
    //
    // `is_planet` / `is_sun` are isinstance(obj, Planet) / isinstance(obj,
    // Sun), kept like `is_rock` (pushed at add and on reclassification:
    // set_is_planet / set_is_sun); `delete_me` is the object's SetDeleteMe
    // flag (`__dict__["_delete_me"]`), pushed at add and by SetDeleteMe
    // (set_delete_me). They count nothing; the native rosters read them
    // (native App layer Stage 4c, spec 2026-11-15-native-app-stage4c-rosters
    // section 2.1; our design). Like the other flags, the last add's values
    // are the object's, shared by every entry of it.
    //
    // `is_torpedo` is isinstance(obj, Torpedo), kept like `is_planet`
    // (pushed at add and on reclassification: set_is_torpedo). The membership
    // door's `_non_torpedo` rebuild reads it (native App layer Stage 7d, spec
    // 2026-11-18-native-app-stage7d-set-membership section 2.2; our design).
    std::optional<IndexKey> add(IndexKey set, std::string_view ident, IndexKey obj,
                                bool is_ship = false, int64_t target_id = kNoTarget,
                                int64_t obj_id = kNoId, bool is_rock = false,
                                int64_t handle = kNoHandle, bool is_planet = false,
                                bool is_sun = false, bool delete_me = false,
                                bool is_torpedo = false);
    void mark_leaving(IndexKey set, std::string_view ident);
    std::optional<IndexKey> remove(IndexKey set, std::string_view ident);
    // Marks every current entry of `set` LEAVING (the contact view empties;
    // class lists and counts are untouched). A later add shows its member, an
    // overwrite of a hidden entry clears the mark, removing one changes no
    // contact view. No-op for an unknown set.
    void hide_contacts(IndexKey set);
    // True if `obj` has an entry in `set` that is not LEAVING.
    bool visible(IndexKey set, IndexKey obj) const;
    // True if `obj` has any entry in `set`, LEAVING included: `any(o is obj
    // for o in set._objects.values())` (Stage 7d).
    bool holds(IndexKey set, IndexKey obj) const;
    // The object `set`'s entry `ident` holds; nullopt for none (Stage 7d).
    std::optional<IndexKey> object_at(IndexKey set, std::string_view ident) const;
    // SetClass.GetNextObject(id) for an exact int `id` (Stage 7d Task 4,
    // spec 2026-11-18-native-app-stage7d-set-membership section 2.4): the
    // object of the entry after the FIRST entry, in slot order, whose
    // object's own id (as `add` recorded it) is `id`, wrapping to the first
    // entry; LEAVING entries included. nullopt for no such entry (kNoId never
    // matches: an id-less member is never recorded) or an unknown set.
    // O(log n): each set keeps `by_id`, own id -> its entries' seqs.
    std::optional<IndexKey> next_after_id(IndexKey set, int64_t id) const;
    // True if bucket `cls` of `set` lists `obj` (every entry of an object is
    // in the same buckets); false for no such set or bucket (Stage 7d: the
    // doors' contact test of a replaced, leaving or removed object).
    bool bucket_holds(IndexKey set, IndexKey cls, IndexKey obj) const;

    void set_target(IndexKey ship, int64_t target_id);
    void set_is_ship(IndexKey obj, bool is_ship);
    void set_is_rock(IndexKey obj, bool is_rock);
    // Stage 4c: the planet / sun class flags and the delete-me flag, each a
    // no-op for an object no set holds (add brings it).
    void set_is_planet(IndexKey obj, bool is_planet);
    void set_is_sun(IndexKey obj, bool is_sun);
    void set_delete_me(IndexKey obj, bool delete_me);
    // Stage 7d: the torpedo class flag (a no-op for an object no set holds),
    // and its value: false for an object no set holds.
    void set_is_torpedo(IndexKey obj, bool is_torpedo);
    bool torpedo(IndexKey obj) const;
    // The object's handle changed (native_combat.register gave it a row
    // after it joined a set); a no-op for an object no set holds (add brings
    // it).
    void set_handle(IndexKey obj, int64_t handle);
    // Every object's handle back to kNoHandle (native_combat.forget_rows:
    // every row is gone).
    void clear_handles();

    // An object's class flags as last pushed, while some set holds it;
    // nullopt for an object no set holds (its record is gone).
    struct ClassFlags {
        bool is_ship = false;
        bool is_rock = false;
        bool is_planet = false;
        bool is_sun = false;
    };
    std::optional<ClassFlags> flags(IndexKey obj) const;
    // What the native rosters read of an object, while some set holds it;
    // nullopt for an object no set holds. `serial` names the record: a
    // record is made when the first set takes the object and erased when the
    // last lets it go, and each new one gets a serial never used before. So
    // a reader holding a borrowed key and the serial it saw knows the key is
    // still the SAME object, held throughout, exactly when the serial is
    // unchanged: an object that left every set may be freed, and a new one
    // may reuse its address (it would get a new serial).
    struct Record {
        bool is_ship = false;
        bool is_rock = false;
        int64_t handle = kNoHandle;
        uint64_t serial = 0;
        bool is_planet = false;
        bool is_sun = false;
        bool delete_me = false;
    };
    std::optional<Record> record(IndexKey obj) const;
    // Every entry's object handle, in members() order (the audit compares
    // them with the handle). Empty for an unknown set.
    std::vector<int64_t> handles(IndexKey set) const;
    // Every entry of `set` in dict slot order, with multiplicity, LEAVING
    // entries included: `list(set._objects.values())`. Empty for an unknown
    // set.
    std::vector<IndexKey> members(IndexKey set) const;

    bool has_set(IndexKey set) const { return sets_.count(set) != 0; }
    bool has_bucket(IndexKey set, IndexKey cls) const;
    // Creates the set if unknown (check has_set first to count its reference).
    void create_bucket(IndexKey set, IndexKey cls, const std::function<bool(IndexKey)>& member_of);
    // Forgets one bucket (a class test that raised left it half-built); the
    // next read creates it again. False if there was none.
    bool drop_bucket(IndexKey set, IndexKey cls);
    std::vector<IndexKey> bucket_classes(IndexKey set) const;
    void set_bucket_membership(IndexKey set, IndexKey cls, IndexKey obj, bool member);
    std::vector<IndexKey> bucket(IndexKey set, IndexKey cls) const;
    // True if some object has more than one entry in `set` (any state): when
    // false, no bucket of the set can list an object twice, so a reader can
    // skip de-duplicating. False for an unknown set.
    bool has_duplicates(IndexKey set) const;
    std::vector<IndexKey> distinct_live(IndexKey set, IndexKey cls) const;

    int64_t targeted_by(IndexKey set, int64_t target_id) const;
    int64_t multiplicity(IndexKey set, IndexKey obj) const;
    // 0 for kNoTarget (never negative).
    int64_t popularity(IndexKey set, IndexKey rater, int64_t target_id) const;
    // The object's own id as `add` recorded it; kNoId for an object no set
    // holds.
    int64_t obj_id(IndexKey obj) const;
    // popularity(set, rater, obj_id(candidate)).
    int64_t popularity_by_key(IndexKey set, IndexKey rater, IndexKey candidate) const;
    std::vector<IndexKey> targeting(IndexKey set, int64_t target_id) const;

    // Sets holding `obj` under a non-LEAVING entry (the contact view).
    std::vector<IndexKey> sets_holding(IndexKey obj) const;
    // Every set holding `obj`, LEAVING entries included (reclassification;
    // the host's active set, Stage 4c Task 6).
    std::vector<IndexKey> held_sets(IndexKey obj) const;
    // Stage 4c Task 6 (the host's deletion pass; our design): how many held
    // objects are flagged delete-me (one per object, whatever its entries),
    // kept as the flags change, so a frame with nothing flagged is one read;
    // and the identifiers of `set`'s entries whose object is flagged, in
    // slot order, LEAVING entries included (`[k for k, o in
    // set._objects.items() if o's flag]`). Empty for an unknown set.
    std::size_t delete_me_records() const { return delete_me_records_; }
    std::vector<std::string> flagged_idents(IndexKey set) const;
    std::size_t object_records() const { return objs_.size(); }
    std::size_t entry_count() const;  // entries across every set
    std::size_t entry_count(IndexKey set) const;  // 0 for an unknown set
    // Every key whose reference is dropped, with multiplicity (one per entry's
    // object, plus the set key once per set).
    std::vector<IndexKey> forget_set(IndexKey set);
    std::vector<IndexKey> reset();
    std::vector<IndexKey> sets() const;

private:
    struct Entry {
        std::string ident;
        IndexKey obj = 0;
        bool leaving = false;
    };
    struct SetData {
        uint64_t next_seq = 0;
        std::map<uint64_t, Entry> entries;                    // sequence order
        std::unordered_map<std::string, uint64_t> by_ident;
        std::unordered_map<IndexKey, std::vector<uint64_t>> by_obj;
        std::unordered_map<IndexKey, std::set<uint64_t>> buckets;
        // Own id -> the seqs of the entries whose object `add` recorded it
        // for (LEAVING included; kNoId never a key): next_after_id.
        std::unordered_map<int64_t, std::set<uint64_t>> by_id;
        std::unordered_map<int64_t, int64_t> counts;
        std::size_t dup_objs = 0;  // objects held by more than one entry
    };
    struct ObjInfo {
        bool is_ship = false;
        bool is_rock = false;
        bool is_planet = false;
        bool is_sun = false;
        bool delete_me = false;
        bool is_torpedo = false;
        int64_t target = kNoTarget;
        int64_t id = kNoId;
        int64_t handle = kNoHandle;
        uint64_t serial = 0;  // record(): unique per record, never reused
        std::vector<std::pair<IndexKey, int64_t>> held;  // (set, multiplicity), first-entry order
    };

    static void link_entry(SetData& sd, IndexKey obj, uint64_t seq);
    static void unlink_entry(SetData& sd, IndexKey obj, uint64_t seq);
    static void link_id(SetData& sd, int64_t id, uint64_t seq);
    static void unlink_id(SetData& sd, int64_t id, uint64_t seq);
    void rekey_id(IndexKey obj, int64_t from, int64_t to);
    void bump(SetData& sd, int64_t target, int64_t delta);
    void hold(IndexKey obj, IndexKey set, int64_t delta);
    void drop_entry_contrib(SetData& sd, IndexKey set, IndexKey obj);
    void add_entry_contrib(SetData& sd, IndexKey set, IndexKey obj);

    std::unordered_map<IndexKey, SetData> sets_;
    std::vector<IndexKey> set_order_;
    std::unordered_map<IndexKey, ObjInfo> objs_;
    uint64_t next_serial_ = 1;
    std::size_t delete_me_records_ = 0;  // objs_ records with delete_me
    void put_delete_me(ObjInfo& oi, bool delete_me);
};

}  // namespace dauntless::combat
