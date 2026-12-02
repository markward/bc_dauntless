// native/src/host/proximity_pass.h
//
// The proximity pass in C (native App layer Stage 8c; spec
// docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
// proximity-design.md section 3.3; our design): the EPOCH (Task 8c.2), the
// pass itself (Task 8c.3) and, since Stage 11+12 Task B3 (spec
// 2026-11-20-native-app-stage11-12-design.md §5.2 B3), the BUILD of its pair
// table, the table itself and its released REPORT.
//
// The epoch says "the pair table may be stale". Every door that can change
// which sets or which check lists the pass walks moves it:
//   (i)   every `_SetDict` write, on any owner, and the `SetManager._sets`
//         setter (engine/appc/sets.py);
//   (ii)  any write of a set's `_proximity_manager`, GetProximityManager's
//         lazy creation included (a property on SetClass);
//   (iii) the check-list, radius, anchor and registration writes
//         (engine/appc/planet.py, ai.py; through proximity_table.touch()).
// A touch also drops the table C holds (so what it held dies at the door).
//
// THE PASS, `proximity_pass()` (bound as planet.evaluate_proximity_checks;
// engine/core/loop.py's proximity stage calls it):
//   1. reads App.g_kSetManager.__dict__["_set_dict"] (TypeError when there
//      is none: not a SetManager);
//   2. if C holds no table, or it was built at another epoch or from
//      another set dict (a manager swap is not a write), BUILDS one (below)
//      and holds it;
//   3. runs proximity_pass_core.h's loop: the transform store reports the
//      rows that could fire (THE REPORT), and each reported row k goes to
//      the installed RUN(check, obj, anchor) (Python `_run`, unchanged in
//      meaning); an epoch move after a handler goes to FINISH(check, obj,
//      anchor, rest, checks, ci, later_sets) (Python `_finish_old_way`).
//   RUN and FINISH are called with NO native context pushed (controller
//   ruling, 8c.3): the old Python pass was not a Stage 4 exit DRIVER, so
//   the frames a reported row enters stay "plain" in
//   tests/unit/test_stage4_exit_no_python_ship_pass.py, as before.
//   "delivery" (native_context.h) is the timers' and TimeSlice's (8a / 8b).
//
// THE BUILD (Stage 11+12 B3; it was Python, engine/appc/proximity_table.py's
// `_levels` / `_build`): for every set of `list(set_dict.values())`, its
// manager (`GetProximityManager()`, which creates a missing one: a door)
// and that manager's `_proximity_checks`; the epoch read only then; then,
// for every (check, anchor) registration in order, one whole-check row for
// an explicit anchor, else one row per `_check_objects` entry, store-tested
// when the centre (`check._anchor`, else the check) and the object are
// `location_is_stored`, `_ALWAYS` otherwise, its want the object's FIRST
// trigger type. The same C-API attribute reads in the same order as the
// deleted Python (SDK-visible: a property or an `__eq__` runs where it ran);
// GIL-bound (it reads Python objects). The table is a GC-tracked C object
// (sets, check lists, checks, objects and explicit anchors, by strong
// reference; plain arrays for the store), never handed to Python: tests
// read it back (`proximity_table_rows`, `proximity_table_levels`).
//
// THE REPORT: TransformStore::proximity_report over the table's arrays,
// one released compute per report (ComputeSite::ProxReport, timer 13,
// prox.compute; proximity_query_bindings.cc `report_released`). The pass holds a
// reference to the table for its length, so a touch made by a handler (or
// another thread) cannot free the arrays under it. The one write to the
// table's arrays, `proximity_retrigger`'s want-byte patch, is made only on
// the main thread: off it (a mod thread's
// SetTriggerType) nothing is patched and the table is dropped at the main
// thread's next native_combat.drain() (`proximity_offmain_drain`; Track
// A+B fix round 1, ruling AB-2), so a released report never reads a want
// byte another thread is writing.
//
// A quiet pass is one C call with no Python frame. `proximity_install`
// registers RUN and FINISH (engine/appc/proximity_table.py's install_pass,
// at import), and an optional OBSERVE(start, rows) after each report: a
// test seam (tests/helpers/proximity_pass_diff.py logs the mechanics
// through it), None in the engine.
//
// THE PYTHON CALLOUTS, CLASSIFIED (Ruling OVR-12; checkpoint A sweep). What
// the pass calls that is Python, and why it stays for now:
//   RUN      proximity_table._run -> ProximityCheck.Evaluate(anchor) or
//            ._evaluate_one(obj) (engine/appc/ai.py). OUR OWN engine Python,
//            NOT SDK-forced: an evaluation is a distance test, then a
//            ProximityEvent handed to App.g_kEventManager.AddEvent. KEPT
//            because ProximityCheck is a Python App class whose evaluation
//            synchronously fires the mission's handlers (the SDK script
//            code runs inside AddEvent, not in these callees). Retirable
//            only by porting ProximityCheck to C (a Task 20-era candidate).
//            `_run` itself is our own small glue around those two calls and
//            goes with them.
//   FINISH   proximity_table._finish_old_way -> the same two calls over the
//            rest of the pass, and each later set's GetProximityManager
//            (a handler may edit the check list mid-pass, which is why the
//            rest is finished the old way). KEPT, and retirable, on the
//            same terms as RUN.
//   OBSERVE  a test seam: nothing in the engine installs one.
// The build's reads (GetProximityManager, `_proximity_checks`,
// `_check_objects`, `_anchor`) are attribute reads of SDK-visible objects,
// not callbacks (THE BUILD above).
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>
#include <vector>

namespace dauntless::host::proxpass {

// The current epoch.
std::uint64_t epoch();

// Move the epoch, and drop the table C holds: it is stale.
void touch();

// proximity_offmain_drain()'s body (the drain's step 2, combat_drain.h; T20
// slice 20-F2): an off-main retrigger settled (the table dropped). Main
// thread only (RuntimeError off it). 0, or -1 with a Python error.
int offmain_drain();

// The store's report over a table's arrays from `start`, appended to `out`,
// with the GIL released (ComputeSite::ProxReport). Defined in
// proximity_query_bindings.cc (released_compute: host_bindings_shared.h). False with a Python error set
// (RuntimeError, or MemoryError) when the compute threw.
bool report_released(const std::uint32_t* anchors, const std::uint32_t* objects,
                     const double* r2, const std::uint8_t* want, std::size_t n,
                     std::size_t start, std::vector<std::uint32_t>& out);

// Adds `proximity_touch`, `proximity_epoch`, `proximity_install`,
// `proximity_installed`, `proximity_reusable_table`, `proximity_table_rows`,
// `proximity_table_levels`, `proximity_table_clear`, `proximity_builds`,
// `proximity_build_rows` (a test seam), `proximity_retrigger`,
// `proximity_offmain_drain`,
// `proximity_location_is_stored`, `proximity_pass` and
// `proximity_always_rows` to the module, and registers an atexit hook that
// releases the held table and the installed callables while the interpreter
// is still alive: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::proxpass
