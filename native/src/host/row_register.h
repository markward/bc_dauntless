// native/src/host/row_register.h
//
// ROW REGISTRATION (C runtime programme phase 2, Task 20 slice 20-E; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §10 "Native base type"; our design): an App object's combat-mirror row is
// made HERE, by `_dauntless_host.native_register(obj, kind)`, called at the
// statement of its constructor where `native_combat.register` -- now an
// alias of it -- always ran:
//
//   ObjectClass.__init__      after object_init              "Object"
//   ShipSubsystem.__init__    right after super().__init__() "Subsystem"
//   SetClass.__init__         its last statement             "Set"
//   TorpedoAmmoType.__init__  its first statement            "Ammo"
//
// (a template's "Property" row is lazy: whoever needs it registers it; an
// AI node's and a condition's record is made by its own C __init__,
// ai_native_objects.cc). The statement decides the handle: per kind the
// mirror hands out the last freed index first, and the row object table
// stamps its entries in registration order, so WHERE the call sits is
// behaviour (tests/unit/test_row_handle_order.py holds the values).
//
// THE ORDER of native_register(obj, kind), each step before the next:
//   1. off the main thread: RuntimeError, nothing made (mirror objects are
//      built on the main thread; store_offmain.h THE MAIN THREAD'S IDENT);
//   2. `obj` has a row already: nothing;
//   3. a Torpedo (or subclass): nothing, row-less by design (its K3 table
//      row mirrors it, torpedoes_native.h);
//   4. kind "Subsystem" for an object that is no ShipSubsystem: TypeError;
//   5. THE LIVE FLAG down (below): the object is PENDING, below, and gets
//      no row;
//   6. the row: an Object's with its transform slot (`obj.__dict__
//      ["_xform"]`), its id (object_ids::obj_id) and `id(obj)`;
//   7. the row bound to `obj` (its native base's handle and THE ROW OBJECT
//      TABLE's entry, together). A raise here records the row's free
//      (`native_combat.defer_free`: freed at the drain, never at once -- the
//      free list's order decides later handles) and is re-raised;
//   8. the set index's handle for `obj` (a no-op unless a set holds it);
//   9. an Object: the render roster's handle (a no-op unless it is a key),
//      then the part state's registration (part_slots.h registered_c: the
//      deleted native_combat._part_registered; T20 slice 20-I3a);
//  10. `native_combat._push_all(obj, h)`.
// The three native_combat names left are read BY NAME AT THE CALL
// (callout.h; a test's patch of one is obeyed) until the slice that ports
// each.
//
// THE PENDING LIST. An object registered while the mirror is not live
// (`import App` builds two; a test's `_unconfigure`) is recorded weakly
// with its kind, in registration order: it has no row until configure()
// makes every pending row (register_pending) and then pushes them
// (push_pending). An entry leaves when its object dies (the weak
// reference's callback, a C function, removes the entry only if it is
// still that reference's), when configure() succeeds and on forget_rows
// (pending_clear). An object that takes a dead entry's id is appended, the
// dead entry removed: it is last, never in the dead one's place. The list
// is guarded by the GIL; no kernel reads it.
//
// Bindings (install):
//   native_register(obj, kind)        above
//   combat_register_pending() -> [(handle, obj)]
//       a row for every pending object that is alive and row-less, in
//       pending order, nothing pushed (every handle exists before any
//       push). The list is kept: a go-live that fails later takes the rows
//       back and the next one starts again.
//   combat_push_pending(rows)
//       push the rows register_pending made: the Sets first (their frames'
//       profile rows exist before an object names its set; a stable
//       partition, so each group keeps its order), THE PUSH (step 10) for
//       each row still bound to its object; then
//       for each ShipClass row `native_combat.push_mount_order(obj)` and
//       its `arriving` flag (travel_native.h push_arriving), each only
//       while the handle is still the object's.
//   combat_pending_clear()            every pending entry dropped
//   test_pending_rows() -> [(obj, kind)]
//       TEST ONLY: the live pending entries in order.
//
// Fault points (cxx_errors.h THE FAULT SEAM): "register.after_row", between
// the row and its bind (a raise there is step 7's: the row's free is
// recorded); "register.push", THE PUSH's first statement (T20 slice 20-Z:
// the tests that patched native_combat._push_all raise here).
// THE PUSH's TEST-ONLY observer: register_set_push_observer(fn=None)
// -> the previous one; while set, fn(obj, h) runs at every push, before
// the fault point (tests/helpers/in_flight.py TEST_SEAMS).
//
// THE LIVE FLAG (T20 slice 20-Z, decision Z-3; Ruling T20-27): the
// mirror is live, the deleted `native_combat._enabled` (and the Python
// `available()` / `_require_live` the C entries read by name). One C bool,
// false at import: configure()'s go-live sets it before it makes the
// pending rows (a Property one of them references registers and pushes at
// once) and clears it again when the go-live raises; the test-only
// `_unconfigure()` clears it. Every native entry's "configure() has not
// run" check reads it (require_live below), and so do registration (step
// 5), the globals / player pushes, the part state, the launch cache's
// window, the drain's session test, repush_set_frames and the torpedo
// table: no Python runs and no stand-in can be read as live.
//   combat_live() -> bool                   the flag
//   combat_live_write(flag: bool)             THE MAIN-THREAD RULE FIRST
//       (RuntimeError off it, the flag unchanged), then a TypeError for
//       anything but a bool, then the write
//   combat_require_live()                   RuntimeError naming
//       configure() when the flag is down (native_combat._require_live is
//       this binding)
//
// Main thread, GIL held, for every binding (each checks first; the two
// reads check nothing).
#pragma once

#include <pybind11/pybind11.h>

namespace dauntless::host::row_register {

// THE LIVE FLAG's read (no Python runs).
bool live();

// 0 when live, else -1 with the RuntimeError naming configure() (the text
// every native entry raises before configure()).
int require_live();

void install(pybind11::module_& m);

}  // namespace dauntless::host::row_register
