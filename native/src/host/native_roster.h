// native/src/host/native_roster.h
//
// The AI roster's ship list (native App layer Stage 3c Task 10, spec
// 2026-11-14 section 5.2), read from the native set index that
// host_bindings.cc holds, for aitree.cc's roster. Defined in
// host_bindings.cc, beside the motion walk's cursor (roster::Cursor), whose
// rules it shares (our design: the order the AI roster ran in when Python
// built the list, engine/appc/ship_iter.iter_non_rock_ships, exactly):
//  - the sets in g_kSetManager._sets order as the roster begins (pushed by
//    every write of that dict; copied, owned);
//  - each set's _objects entries in dict slot order, with multiplicity (a
//    ship under two identifiers, or in two sets, is ticked twice),
//    snapshotted when the roster REACHES that set (plain data: keys,
//    handles, flags, no reference held; Stage 3e Task 7): a ship an earlier
//    ship's AI tick adds to a set not yet reached is ticked this tick, one
//    it removes is not;
//  - a member is yielded when its class flags in the index (pushed at add
//    and by native_combat.reclassify, never an isinstance here) say it is a
//    ship and not a rock, read when the member is reached, one at a time, as
//    the generator's isinstance tests were (the motion cursor reads a set's
//    rows when it reaches the set; the AI walk runs Python between every two
//    ships, so this one does not).
//  - a ship yielded by next() is OWNED (a new reference); no other member
//    is (Stage 3e Task 7, spec 2026-11-14-native-app-stage3e-close section
//    5.4; our design). Since Stage 5c Task 8 (spec R11, plan PF6) the AI
//    roster walks by HANDLE: next_handle() yields a ship a set holds with
//    no reference taken, and object() fetches the ship it last yielded,
//    only when that ship's walk enters the bridge (the roster's held slots,
//    aitree.cc). A member that left every set since its set was reached is
//    found through the row object table (combat_write_apply.h) by its handle and yielded OWNED
//    (nothing but a cycle may hold it: Task 8 fix round 1); one collected
//    meanwhile is passed over (its AI needs Python; the ruling), as is a
//    row-less one (the table never had it; counted: passed_row_less).
// The AI walk runs arbitrary SDK Python between two next() calls; no key is
// trusted across one without the index record's serial.
#pragma once

#include <Python.h>

#include <cstdint>
#include <memory>
#include <vector>

namespace dauntless::host::native_roster {

class NonRockShips {
public:
    NonRockShips();
    ~NonRockShips();
    NonRockShips(const NonRockShips&) = delete;
    NonRockShips& operator=(const NonRockShips&) = delete;

    // The next ship, a NEW reference, with its mirror handle (the index's:
    // -1 for a row-less ship) in `*handle`; nullptr once no set is left (no
    // error set; the set order is released by then) or when the first
    // call's set-manager sync, or finding a member that left every set,
    // raised (the error set). Throws std::bad_alloc only.
    PyObject* next(std::int64_t* handle);

    // As next(), by handle (Stage 5c Task 8, R11): true with the ship's
    // handle in `*handle` (-1 for a row-less ship); false once no set is
    // left (no error set) or on an error (set). `*owned`: nullptr for a
    // member a set holds (no reference taken); for one that left every set
    // since its set was reached, found in the registry (a Python call), the
    // NEW reference found, which the caller keeps (fix round 1).
    bool next_handle(std::int64_t* handle, PyObject** owned);

    // The ship next_handle() last yielded, a NEW reference: the set index's
    // member while its record is the one the snapshot saw (no Python call),
    // else the registry's by handle. nullptr with no error when it is gone
    // (collected, or row-less and out of every set), or with the error set.
    PyObject* object();

    // Members passed over because they left every set since their set was
    // reached and had no handle (a row-less ship: the registry never had
    // it), since this roster began. The AI roster counts them as it counts
    // a yielded row-less ship (roster_refusals no_row; final fix wave).
    std::uint64_t passed_row_less() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// engine/appc/ship_iter.iter_ships()'s order (rocks INCLUDED), with
// NonRockShips::next()'s rules for a walk that runs Python between two
// members (Stage 9+10 Task C1: the death walk's lock scan, spec 2026-11-19
// §6.2; our design, the roster rules above). next() yields a NEW reference
// and its handle (-1 row-less); nullptr at the end (no error) or with the
// error set (the first call's set-manager sync, the registry).
class Ships {
public:
    Ships();
    ~Ships();
    Ships(const Ships&) = delete;
    Ships& operator=(const Ships&) = delete;
    PyObject* next(std::int64_t* handle);

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// The handle the set index holds for `obj` now (an owned, live object), or
// `fallback` when no set holds it.
std::int64_t current_handle(PyObject* obj, std::int64_t fallback);

// The scene reconcile's reads (Stage 11+12 Task D3, render_reconcile.h):
//   set_order: the set order the rosters walk (g_kSetManager._sets' values,
//   pushed at every write of that dict), after sets.current_manager_sync
//   (as roster::Cursor::begin): NEW references in `out`; 0, or -1 with the
//   sync's error set.
//   set_ships: host_loop._iter_ships_in_set(set) -- list(set._objects.
//   values()) filtered by isinstance(obj, ShipClass) -- from the index:
//   every entry in dict slot order, WITH multiplicity and LEAVING entries
//   included (as `_objects` still holds them), whose record says ship
//   (roster::Kind::Ships, iter_ships' rule: the add door's isinstance
//   ShipClass, re-pushed by native_combat.reclassify; rocks included).
//   NEW references in `out`; an unknown set (never held a member) has none.
int set_order(std::vector<PyObject*>& out);
void set_ships(PyObject* set, std::vector<PyObject*>& out);

// The contact view's ships (Stage 11+12 Task E2, contacts_refresh.h):
// contact_index.ships_in(set) -- the DISTINCT live ShipClass members not
// leaving, first-entry order -- from the index, NEW references in `out`
// (nothing for an unknown set). A set's contact bucket is rebuilt when a
// raising class test erased it, as the view's own read does (Python may
// run there: isinstance); throws pybind11::error_already_set then.
void contact_ships(PyObject* set, std::vector<PyObject*>& out);

}  // namespace dauntless::host::native_roster
