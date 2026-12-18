// native/src/host/render_roster.h
//
// THE RENDER ROSTER (native App layer Stage 11+12 Task D1; spec
// docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2
// D1, ruling 10; our design).
//
// An ordered native table of the session map's entries (host_loop's
// `session.ship_instances`, the TrackedInstances OWNER): per entry the ship
// (the map's key), its render instance (the map's value, the caller's own
// object: an InstanceId, or a test's int), the Object row handle the door
// read (`native_combat.slot`), the value's code (tracked_instances._code:
// -1 None, -2 not an InstanceId, else (index << 32) | generation), and per
// render item a PATH byte and a log-once mark (note_path, below, which
// lived in Python keyed by id(ship)).
//
// ORDER: the owner map's, kept by its doors (engine/core/tracked_
// instances.py, the one writer): render_roster_set appends a new key and
// overwrites a present one IN PLACE (dict order); render_roster_drop
// erases one (a re-insert is then at the end); render_roster_clear empties
// it; a new owner's takeover is a clear and a set per item. Keys compare by
// identity (ships do: no __eq__ / __hash__ on the engine's objects). OUR
// design (ruling 10), not BC's or the SDK's: a key type that defines
// __eq__ / __hash__ would be a different key here than in the dict, so the
// roster and the map would disagree on membership; the cost if the engine
// ever gives ships a value hash is a desynced roster (the P-17 audit,
// tests/unit/test_render_roster.py, would show it).
//
// ROWS: an entry keeps the handle its door read; a key whose row is freed
// (a test's forget_rows) reads row-less (`live_handle` -1: the generation
// in the handle no longer names a live Object row, so a row reused by
// another object never answers for this one); a key that registers later
// (registration, row_register.cc: rehandle below) is found in place.
// A row-less entry is counted (`render_roster_unrowed`) and every feed item
// refuses it (no_row), as the deleted per-item splits did.
//
// DROP: an entry leaving the roster (a drop, a clear, an overwrite with
// another value) forgets its instance in the native render caches (item
// A's "last pushed", item B's glow state, item E's emitter store). Its
// paths go with it, so an object that later joins is a first sighting.
// (The session's Python dicts and the interpolation buffer's track are
// dropped by the map's drop hook: engine/core/tracked_instances.py.)
// KNOWN EDGE (P-9): a Python callout made inside a feed item that drops an
// entry mid-item (no production callout does; a test's can) leaves the glow
// state and emitter store the item then writes for that instance until the
// next reset: the drop's forget ran BEFORE the item's write, and the entry
// is gone, so no later drop forgets it.
//
// THREADS (ruling AB-2): the feeds read the roster on the main thread; the
// session map has no real off-main writer, so every door refuses off the
// main thread (store_offmain::require_main) and during a released compute
// (TrackedInstances checks first, so the map never changes alone).
//
// THE HIDE MASK (Stage 11+12 Task D2, hide_mask.h): each entry also carries
// its hull's hide reason bits, the visibility last pushed for it, the last
// live sync's warp decision and the cloak item's fraction this frame. They
// belong to the VALUE (the instance): an overwrite with another instance
// starts them afresh, a drop forgets them (the flush never pushes an
// instance that left). A value lookup (find_by_value: an InstanceId by its
// code, any other value by ==) reaches the entries holding an instance.
//
// OWNS PYTHON OBJECTS (the key and the value, strongly: the map holds them
// too). Emptied by render_roster_reset: engine.host_loop.reset_mission_state
// and tests/helpers/in_flight.py IN_FLIGHT_RESETS (with the hide mask's
// readbacks, hide_mask::reset_records). Never destroyed (no teardown order
// at exit).
//
// Bindings (install):
//   render_roster_set(key, value, handle, code)  the owner's set door
//   render_roster_drop(key)                      its drop door
//   render_roster_clear()                        its clear door
//   render_roster_rehandle(key, handle)          a key's row registered
//   render_roster_reset()                        the resets: entries, the
//                                                force set, counts
//   render_roster_entries() -> [(handle, value)] in order; the live Object
//                                                row, -1 for none
//   render_roster_unrowed() -> int               entries with no live row
//   render_roster_force_python(iids)             the frame's force-python
//       -> [(ship, iid)]                         set (items A and B), and
//                                                the entries it forces
//   render_roster_note_path(key, item, native, quiet=False, reason="")
//       -> bool                                  note_path (True: changed)
//   render_roster_path(key, item) -> int         0 unseen, 1 native,
//                                                2 Python, 3 awaiting
//   render_roster_counts() / _refusals()         per item, as dicts
//   render_roster_reset_counts(keep_paths)
#pragma once

#include <Python.h>

#include <array>
#include <cstdint>
#include <list>
#include <memory>
#include <string>
#include <vector>

#include <pybind11/pybind11.h>

namespace dauntless::host::render_roster {

// The render feed's items (kItemNames, render_roster.cc), in order.
enum Item : int { kCloak = 0, kRunning, kShips, kGlow, kEmitters, kItems };
// A path byte: never seen, last native, last Python, or "reset, awaiting
// native" (native_render_feed.AWAITING).
enum Path : std::uint8_t { kUnseen = 0, kNative = 1, kPython = 2,
                           kAwaiting = 3 };
// native_render_feed's refusal reasons, in _REFUSAL_KEYS order.
enum Why : int { kNoRow = 0, kDroppedRef = 1 };

struct Entry {
    pybind11::object key, value;
    std::int64_t handle = -1;  // the Object row the door read; -1 none
    std::int64_t code = -1;
    std::array<std::uint8_t, kItems> path{};
    std::uint8_t logged = 0;   // a bit per item: "Python path" said once
    // The hide mask (hide_mask.h), the value's: the reason bits, the
    // visibility last pushed (-1 never: the next flush pushes), the last
    // live sync's warp decision (a frozen frame puts it back), and whether
    // the cloak item found the cloak engaged this frame, at which fraction.
    std::uint8_t hide = 0;
    std::int8_t shown = -1;
    bool warp_held = false;
    bool cloak_engaged = false;
    double cloak_frac = 0.0;
};
using EntryRef = std::shared_ptr<Entry>;

// The entries in map order. A snapshot: a Python callout made while a feed
// walks it may change the roster; an entry dropped meanwhile stays valid
// (its bookkeeping lands nowhere).
std::vector<EntryRef> snapshot();
bool empty();
// The entries in map order, for a walk that makes no Python callout (one
// that may would use snapshot()).
const std::list<EntryRef>& entries();
// The entry of key `key` (identity, as the map's), null for none (the
// scene reconcile's `session.ship_instances.get(ship)`, Task D3).
EntryRef find_key(PyObject* key);
// `key` was given an Object row (registration, row_register.cc; the
// render_roster_rehandle door's body): its entry's handle, a no-op unless
// `key` is in the roster. 0, or -1 with the door's error (off the main
// thread, or during a released compute).
int rehandle(PyObject* key, std::int64_t handle);
// The entries whose value is `v` (map order not kept): an InstanceId by its
// code, any other value by Python == (a raised comparison is cleared and
// reads unequal). Empty for none.
void find_by_value(PyObject* v, std::vector<Entry*>& out);

// The entry's live Object row handle, -1 for none (never set, freed, or
// a row of another kind).
std::int64_t live_handle(const Entry& e);
// `obj`'s Object row handle as native_combat.slot reads it (the handle its
// native base carries, native_base.h; kind Object), -1 for none. A stale
// handle is returned as is.
std::int64_t slot_of(PyObject* obj);

// The frame's force-python set (render_roster_force_python) holds `e`'s
// value.
bool forced(const Entry& e);

// note_path: true on a change from the last frame's path (the caller resets
// that item's state); the first sighting is not a change. Counts the change;
// logs once per entry and item on the Python path, unless `quiet` (our
// design): a routine, transient Python frame (a rig whose pose table is not
// in its order yet, a part severed or detached, stale part slots) is no path
// change in either direction and never logs, so a later real native ->
// Python change still counts. Real changes (a binding fallback, the forced
// preview) stay loud (spec §6 call 8); `reason` is logged with the first.
bool note_path(Entry& e, Item item, bool native, bool quiet = false,
               const std::string& reason = std::string());
// Mark the transition's reset (items A and B): AWAITING, counted once.
void mark_awaiting(Entry& e, Item item);
// Count one refused entry for `item` and say so once (THE ONCE TABLE,
// dev_log.h).
void refuse(const Entry& e, Item item, Why why);

void install(pybind11::module_& m);

}  // namespace dauntless::host::render_roster
