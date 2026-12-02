// native/src/host/combat_drain.h
//
// THE DRAIN (C runtime phase 2, T20 slice 20-F2 commit C3; Rulings T20-3
// F-2, F-8, CPA-82; t20-deep-I-F.md "F order of operations"): what the
// deleted native_combat.drain / defer_free / pending_frees /
// _discard_pending_rows / _apply_batch / _apply_free / _free_entry /
// _warn_pending_frees did, in C. native_combat keeps the public names bound
// to these bindings (CC-1): drain = combat_drain, defer_free =
// combat_defer_free, pending_frees = combat_pending_frees, pending_pushes =
// offmain_pending, unregister_handle = combat_unregister_handle. The K1
// entry (kernel_session.h), the K2 and K0 drivers (kernel_drivers.h) and the
// K3 driver (step_drivers.h) call drain() directly, each at its own site
// (no longer native_combat.drain by name).
//
// THE DRAIN, drain(site, boundary), statement for statement with the
// deleted Python (CC-5):
//   0. the call counted at its site (TEST-ONLY test_drain_sites());
//   1. off the main thread (store_offmain.h THE MAIN THREAD): return,
//      nothing run (no raise);
//   2. the transform store's off-main records (store_offmain.h), the Set
//      rows' membership an off-main set order left (frames_rows.h) and an
//      off-main proximity retrigger (proximity_pass.h) -- UNCONDITIONALLY,
//      before any early out (store writes the main thread may make while a
//      kernel session is open);
//   3. nothing pending (THE OFF-MAIN QUEUE empty, no recorded free):
//      return;
//   4. a kernel session open (THE LIVE FLAG, row_register.h, and K0 open,
//      K1's depth, K2 open or K3 open): at a tick boundary THE ONCE
//      TABLE's line "boundary_session" (dev_log.h) with the four values,
//      then return;
//      the TEST-ONLY driver hook "drain.applied" (kernel_drivers.h), fn();
//   5. THE FREES: the list taken whole, batch after batch until empty; a
//      batch longer than THE BOUND logged once ("pending_frees", the
//      batch's length) BEFORE it is applied; each entry in recorded order:
//      its transform slot freed (transform_free's main-thread body; any
//      error swallowed), its part state forgotten (part_slots.h forget, C)
//      and its row unregistered (combat_unregister's body; an Exception
//      swallowed), then counted (combat_row_free_counts' "applied_main" /
//      "applied_off_main"). An entry that raises is consumed; the batch's
//      later entries go back IN FRONT of the list, in order, and the raise
//      propagates (the queue is not drained);
//   6. THE OFF-MAIN QUEUE (offmain_queue.h), in recorded order, each record
//      applied before it leaves, a record's Exception reported through
//      queued_push_raised(site, label, exc) (C since T20 slice 20-Z,
//      combat_drain.cc: once per site, THE ONCE TABLE, with the traceback).
// What the Python a drain runs records (a free, a record) waits for the
// next drain, unless that Python drains itself (a nested drain applies
// what is pending then). No table entry is held across a Python call: the
// batch is the drain's own copy (CPA-66).
//
// THE BOUND (F-8): kPendingFreesWarn (10,000), the module constant
// PENDING_FREES_WARN; TEST-ONLY test_set_pending_frees_warn(n | None) moves
// it (None restores; main thread first). Logged by defer_free (the list
// longer than it after a record) and by the drain (a batch longer than it):
// THE ONCE TABLE's line "pending_frees" ("<n> mirror frees pending, more
// than <bound>: nothing has drained them (no tick ran?)"; dev_log.h), an
// Exception swallowed.
//
// Bindings (install):
//   combat_drain(boundary=False)            THE DRAIN (site "binding")
//   combat_defer_free(h=None, xform=None)   record a free: row `h`, transform
//                                           slot `xform` = (index,
//                                           generation); then the bound
//   combat_unregister_handle(h)             defer_free(h): a replaced
//                                           Profile row (set_frames.h calls
//                                           the C directly)
//   combat_pending_frees()                  [(row or None, (store, (index,
//                                           generation)) or None)], in
//                                           recorded order; `store` is
//                                           engine.appc.transform_store.
//                                           get_store(), by name
//   combat_discard_pending_rows()           forget_rows: the queue dropped
//                                           unapplied, every recorded
//                                           free's transform slot freed and
//                                           its row free dropped (main
//                                           thread first)
//   PENDING_FREES_WARN                      THE BOUND's constant
//   test_set_pending_frees_warn(n | None)   TEST ONLY
//   test_drain_sites()                      TEST ONLY: {"binding",
//                                           "k1_entry", "k2", "k0", "k3"}:
//                                           drains entered at each site
// The GIL held for every call.
#pragma once

#include <Python.h>

#include <cstdint>

#include <pybind11/pybind11.h>

namespace dauntless::host::combat_drain {

// The drain's callers (test_drain_sites' keys, in this order).
enum class Site : int { Binding, K1Entry, K2, K0, K3, kCount };

// THE DRAIN. A Python error as pybind11::error_already_set.
void drain(Site site, bool boundary);

// defer_free(h, (xi, xg)): a free recorded (each -1 for none), then THE
// BOUND's check. 0, or -1 with a Python error (a BaseException the
// warning's log raised). Any thread (the pending-free list's rule:
// native_base.h).
int defer_free(std::int64_t h, std::int64_t xi, std::int64_t xg);

// combat_unregister's body (mirror_store_bindings.cc): row `h` freed now. Throws as
// the binding raised.
void unregister_row(std::int64_t h);

void install(pybind11::module_& m);

}  // namespace dauntless::host::combat_drain
