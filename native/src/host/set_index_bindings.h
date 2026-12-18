// native/src/host/set_index_bindings.h
//
// THE SET INDEX FAMILY (set_index_bindings.cc; C runtime phase 2 hygiene,
// Task 3 slice 3.4; Ruling H-30: this family owns what is declared here):
// the native set index (`si`) and its membership doors, the native rosters
// (`roster`), the AI roster's ship list (native_roster.h), the rock flag's
// index copy (rocks_native.h), SDK set iteration (set_iteration.h), the set
// index's C API (set_index.h) and an object's containing set (`cset`).
// What other files' families use is declared here: the AI memo family
// (ai_memo_bindings.cc), the kernel bindings' bodies (kernel_bindings.cc),
// PYBIND11_MODULE's off-main SetContacts apply (host_bindings.cc), the
// combat mirror scope's per-system files (Task 3 slice 3.12) and the
// field strength family (field_strength_bindings.cc). The types they need
// are defined here whole. File-private in host_bindings.cc until the Task 3
// split; external since, on purpose: another file uses each name declared
// here (Task 5 slice 5O made the family's other names file-private).
//
// It carries inline bodies (roster::Cursor, roster::Lazy): never include it
// from a DAUNTLESS_HOST_EXACT_FP_SOURCES file (one COMDAT under two flag
// sets).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "aitree.h"      // sets_manager_sync (the rosters' begin)
#include "gil_guard.h"   // DAUNTLESS_REQUIRE_GIL
#include "dauntless/combat/set_index.h"

// THE NATIVE SET INDEX (set_index_bindings.cc "The native set index").
namespace si {
namespace py = pybind11;   // Host's and the declarations' own (no header-scope alias)
using Key = std::uintptr_t;

struct Host {
    dauntless::combat::SetIndex ix;
    std::unordered_map<Key, std::pair<PyObject*, std::int64_t>> classes;
    std::unordered_map<Key, py::object> watch;  // set -> weakref (callback forgets)
    PyObject* ship_cls = nullptr;                // set_index_configure; held for good
    PyObject* nebula_cls = nullptr;
    // g_kSetManager._sets' values in order (set_index_set_order); owned.
    std::vector<py::object> order;
};

// The index's one instance: heap-allocated and never destroyed.
Host& host();

// An object's key: its address (never dereferenced by the core).
Key key_of(py::handle o);
// A key as the member it names, BORROWED.
PyObject* member(Key k);

// Builds the bucket of `cls` in `set`: created empty, then the members owned
// and the isinstance tests run (they may run Python and collect); a raising
// test erases the half-built bucket.
void create_bucket(Host& h, Key set, PyObject* cls);

// The Set row's `ships` / `nebulae` ids from the index (nothing for a set
// with no Set row; a stale one raises the mirror's ValueError). May run
// Python (a contact bucket rebuilt) before the core is read; none after.
void write_contacts(Host& h, py::handle set);

}  // namespace si

// THE NATIVE ROSTERS (set_index_bindings.cc "The native rosters": the rules
// a roster reads the index by).
namespace roster {
namespace py = pybind11;   // the cursors' own (no header-scope alias)

enum class Kind : int {
    Ships = 0,
    NonRockShips = 1,
    Rocks = 2,
    Planets = 3,       // Stage 4c: a Sun included
    PlanetsNoSun = 4,
    Collidables = 5,   // a ship (rocks included) or a planet
    DeleteMe = 6,      // flagged SetDeleteMe
    WarpActive = 7,    // Stage 4c Task 5: a ship whose warp engine has a
                       // slide or a transition pending (warp_pending)
};

// "ships", "non_rock_ships", ...: the Kind; std::invalid_argument otherwise.
Kind parse_kind(const std::string& kind);

struct Member {
    si::Key key = 0;           // borrowed; never dereferenced here
    std::int64_t handle = -1;  // the mirror row, or -1
    std::uint64_t serial = 0;  // the index record's, as the snapshot saw it
    bool ship = false;
    bool rock = false;
    bool planet = false;
    bool sun = false;
    bool delete_me = false;
};

// Read `mb`'s flags and handle from the index now, when its record is the
// one the snapshot saw; true then. Otherwise the snapshot's copy stays.
bool refresh(Member& mb);

// Does `kind` admit the member, by its flags (WarpActive: and its mirror)?
bool admits_flags(Kind kind, const Member& mb);

// Replace `members` with set `s`'s snapshot (plain data; no Python runs).
void snapshot(si::Key s, std::vector<Member>& members);

struct Cursor {
    Kind kind = Kind::NonRockShips;
    std::vector<py::object> sets;       // the set order as the walk began
    std::size_t next = 0;               // the next set to reach
    std::vector<Member> members;        // the reached set's snapshot
    std::vector<std::size_t> pos;       // each row's member index
    std::vector<std::int64_t> handles;  // each row's handle
    std::int64_t at = -1;               // the row a Python stop returned

    // The registered set manager first (sets.current_manager_sync, made
    // natively: a Python call only when App.g_kSetManager was replaced;
    // review M-9), then the set order it pushed.
    void begin(Kind k) {
        DAUNTLESS_REQUIRE_GIL("roster::Cursor::begin");
        clear();
        if (dauntless::host::aitree::sets_manager_sync() < 0)
            throw py::error_already_set();
        kind = k;
        sets = si::host().order;  // owned copies: Py_INCREF only
    }

    // A released set can run its finaliser: the set order is moved out
    // first, so a finaliser re-entering finds the cursor empty.
    void clear() {
        DAUNTLESS_REQUIRE_GIL("roster::Cursor::clear");
        std::vector<py::object> s = std::move(sets);
        sets.clear();
        members.clear();
        pos.clear();
        handles.clear();
        next = 0;
        at = -1;
    }

    void rows_from(std::size_t first) {
        for (std::size_t i = first; i < members.size(); ++i) {
            refresh(members[i]);
            if (admits_flags(kind, members[i])) {
                pos.push_back(i);
                handles.push_back(members[i].handle);
            }
        }
    }

    // Reach the next set with at least one row (sets with none are passed);
    // false when no set is left (the cursor then holds no member).
    bool next_set() {
        while (next < sets.size()) {
            const si::Key s = si::key_of(sets[next++]);
            pos.clear();
            handles.clear();
            snapshot(s, members);
            rows_from(0);
            if (!pos.empty()) return true;
        }
        members.clear();
        return false;
    }

    // After a Python stop at row `stop`: rows [0, stop] stay, the rest of
    // the set is scanned again from its snapshot (flags and handles read
    // now), and with `reread_stop` (the walk resumes AT the row) the
    // stopped row's handle too.
    void rescan_after(std::size_t stop, bool reread_stop) {
        const std::size_t from = pos[stop] + 1;
        pos.resize(stop + 1);
        handles.resize(stop + 1);
        if (reread_stop) {
            Member& mb = members[pos[stop]];
            refresh(mb);
            handles[stop] = mb.handle;
        }
        rows_from(from);
    }
};

// The motion walk's, the rock drift stage's and the subsystem stage's
// cursors (never destroyed).
Cursor& motion_walk();
Cursor& drift_walk();
Cursor& subsys_walk();

struct Handles {
    std::vector<std::int64_t> rows;
    std::int64_t row_less = 0;  // object_rows_only: members with no Object row
};

// A whole roster's handles at once, for a stage that runs no Python between
// its sets; `object_rows_only` keeps Object handles alone and counts the
// rest.
Handles handles_of(Kind kind, bool object_rows_only);

// The object under `handle` in THE ROW OBJECT TABLE as a NEW reference, or
// nullptr with no error set.
PyObject* registered(std::int64_t handle);

// A roster for a walk that runs Python between two members (the AI roster,
// native_roster.h, and, Stage 4c, combat_roster_iter): the rules of
// native_roster.h's NonRockShips for any kind. The set order is copied at
// begin(); each set is snapshotted when the walk reaches it; each member's
// flags are read when the walk reaches the member; a yielded member is
// OWNED (a new reference); a member that left every set since its set was
// reached is found through the row object table by its handle, and
// passed over when collected (R2) or row-less (counted).
struct Lazy {
    Lazy() = default;
    Lazy(Lazy&&) = default;
    Lazy& operator=(Lazy&&) = default;
    // The set order released through release_all, as NonRockShips' own
    // destructor does (a set's finaliser finds the cursor consistent).
    ~Lazy() { release_all(); }

    Kind kind = Kind::NonRockShips;
    std::vector<py::object> sets;           // the set order as the walk began
    std::size_t next_set = 0;               // the next set to reach
    std::vector<Member> members;            // the reached set's snapshot (plain)
    std::size_t at = 0;                     // the next member to test
    std::uint64_t row_less_passed = 0;      // passed_row_less()
    Member last;                            // what next_handle last yielded
    bool last_valid = false;

    // The registered set manager first, as Cursor::begin (final review
    // M-3: every roster entry point syncs, so no caller can forget it),
    // then owned copies of the set order: Py_INCREF only. 0, or -1 with
    // the error set (the walk then holds nothing).
    int begin(Kind k) {
        DAUNTLESS_REQUIRE_GIL("roster::Lazy::begin");
        release_all();
        if (dauntless::host::aitree::sets_manager_sync() < 0) return -1;
        kind = k;
        sets = si::host().order;
        return 0;
    }

    // A released set can run its finaliser: the set order is moved out
    // before it is released, so a finaliser finds the cursor consistent.
    void release_all() {
        DAUNTLESS_REQUIRE_GIL("roster::Lazy::release_all");
        members.clear();
        at = 0;
        last_valid = false;
        std::vector<py::object> s = std::move(sets);
        sets.clear();
        next_set = 0;
    }

    // The next admitted member, a NEW reference, its handle in `*handle`;
    // nullptr once no set is left (no error set; the set order released)
    // or when the registry raised (the error set).
    PyObject* next(std::int64_t* handle) {
        for (;;) {
            while (at < members.size()) {
                Member& mb = members[at++];
                const bool held = refresh(mb);
                if (!admits_flags(kind, mb)) continue;
                if (held) {
                    // The record the snapshot saw: the same object, held by
                    // a set throughout, so the key is alive. Owned now, with
                    // no Python since the record was read.
                    *handle = mb.handle;
                    return Py_NewRef(si::member(mb.key));
                }
                // It left every set since its set was reached: the key may
                // be freed (or reused). The row object table finds it while
                // it is alive; a collected member (or a row-less one, which
                // the table never had) is passed over (the ruling). The
                // row-less one is counted (passed_row_less).
                if (mb.handle < 0) {
                    ++row_less_passed;
                    continue;
                }
                PyObject* o = registered(mb.handle);
                if (o == nullptr) {
                    if (PyErr_Occurred()) return nullptr;
                    continue;
                }
                *handle = mb.handle;
                return o;
            }
            if (next_set >= sets.size()) {
                release_all();
                return nullptr;
            }
            at = 0;
            snapshot(si::key_of(sets[next_set++]), members);
        }
    }

    // next() by handle (NonRockShips::next_handle, Stage 5c Task 8): 1 a
    // member yielded (`last` records it), 0 the end (the set order
    // released), -1 the registry raised (the error set). A member a set
    // holds is yielded with no reference taken (*owned nullptr). One that
    // left every set is looked up in the row object table, as next() does,
    // and the NEW reference found is handed back in *owned: nothing but a
    // cycle may hold it any more, and the walk's Python can run a
    // collection before its walk would fetch it (fix round 1).
    int next_handle(std::int64_t* handle, PyObject** owned) {
        *owned = nullptr;
        for (;;) {
            while (at < members.size()) {
                Member& mb = members[at++];
                const bool held = refresh(mb);
                if (!admits_flags(kind, mb)) continue;
                if (!held) {
                    if (mb.handle < 0) {
                        ++row_less_passed;
                        continue;
                    }
                    PyObject* o = registered(mb.handle);
                    if (o == nullptr) {
                        if (PyErr_Occurred()) return -1;
                        continue;
                    }
                    *owned = o;
                }
                last = mb;
                last_valid = true;
                *handle = mb.handle;
                return 1;
            }
            if (next_set >= sets.size()) {
                release_all();
                return 0;
            }
            at = 0;
            snapshot(si::key_of(sets[next_set++]), members);
        }
    }

    // The member next_handle last yielded, a NEW reference (see
    // NonRockShips::object).
    PyObject* object() {
        if (!last_valid) return nullptr;
        if (refresh(last)) return Py_NewRef(si::member(last.key));
        if (last.handle < 0) return nullptr;
        return registered(last.handle);
    }
};

}  // namespace roster

// AN OBJECT'S CONTAINING SET, FROM ITS OBJECT ROW (set_index_bindings.cc
// "An object's containing set, from its Object row").
namespace cset {

// 1: *out is what GetContainingSet answers, BORROWED (Py_None, or the set
// the record names), and *row the record's handle (-1 for None,
// kRefUnrepresentable at -2, else a Set row). 0: not answered here (an
// object with no Object row). Never leaves an error set.
int read(PyObject* obj, PyObject** out, std::int64_t* row);

}  // namespace cset

// The family's three module-body blocks, each called at its old place in
// PYBIND11_MODULE (host_bindings.cc): the set_members and proximity epoch
// registrations sit between the first two. A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace set_index_bindings {
// set_index_configure.
void install_configure(pybind11::module_& m);
// set_door_add, set_door_leaving, set_door_pop, set_index_holds,
// set_index_set_delete_me, set_index_set_handle, set_index_clear_handles,
// set_index_handles, set_index_set_order, set_index_offmain_drain,
// set_index_member_push, set_index_set_order_now, set_index_class_objects,
// set_index_ships, set_index_ship_positions, set_index_nebulae,
// set_index_sets_holding, set_index_held_sets, set_index_delete_me_pending,
// set_index_flagged_identifiers, set_index_set_target,
// set_index_targeted_by, set_index_popularity.
void install_doors(pybind11::module_& m);
// set_index_obj_id, set_index_popularity_by_key, set_index_targeting,
// set_index_hide, set_index_hide_all, set_index_write_contacts,
// set_index_forget_set, set_index_reset, set_index_entry_count,
// set_index_key_state, set_index_tracked.
void install_upkeep(pybind11::module_& m);
}  // namespace set_index_bindings
