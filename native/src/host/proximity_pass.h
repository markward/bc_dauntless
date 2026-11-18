// native/src/host/proximity_pass.h
//
// The proximity pass in C (native App layer Stage 8c; spec
// docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
// proximity-design.md section 3.3; our design): the EPOCH (Task 8c.2) and
// the pass itself (Task 8c.3).
//
// The epoch says "the pair table may be stale". Every door that can change
// which sets or which check lists the pass walks moves it:
//   (i)   every `_SetDict` write, on any owner, and the `SetManager._sets`
//         setter (engine/appc/sets.py);
//   (ii)  any write of a set's `_proximity_manager`, GetProximityManager's
//         lazy creation included (a property on SetClass);
//   (iii) the check-list, radius, anchor and registration writes
//         (engine/appc/planet.py, ai.py; through proximity_table.touch()).
// A touch also drops the table C holds (so what it held dies at the door,
// as the Python `_table` did).
//
// THE PASS, `proximity_pass()` (bound as planet.evaluate_proximity_checks,
// so engine/core/loop.py's call line is unchanged):
//   1. reads App.g_kSetManager.__dict__["_set_dict"] (TypeError when there
//      is none: not a SetManager);
//   2. if C holds no table, or it was built at another epoch or from
//      another set dict (a manager swap is not a write), calls the
//      installed BUILD with that dict. The build (Python, rare:
//      proximity_table._build_pass) creates any missing manager, reads the
//      epoch only then, and hands C the table with
//      `proximity_set_table(table, set_dict, epoch, anchors, objects, r2,
//      want, n)`;
//   3. runs proximity_pass_core.h's loop: the transform store reports the
//      rows that could fire (TransformStore::proximity_report, through the
//      buffer protocol, taken per report and released before any Python
//      runs, so retrigger's in-place want patch is seen and nothing is
//      locked), and each reported row k goes to the installed RUN(table, k)
//      (Python `_run`, unchanged); an epoch move after a handler goes to
//      FINISH(table, k) (Python `_finish_old_way`, unchanged).
//   RUN and FINISH (and BUILD) are called with NO native context pushed
//   (controller ruling, 8c.3): the old Python pass was not a Stage 4 exit
//   DRIVER, so the frames a reported row enters stay "plain" in
//   tests/unit/test_stage4_exit_no_python_ship_pass.py, as before.
//   "delivery" (native_context.h) is the timers' and TimeSlice's (8a / 8b).
//
// A quiet pass is one C call with no Python frame. `proximity_install`
// registers the three callables (engine/appc/proximity_table.py's
// install_pass, at import), and an optional OBSERVE(start, rows) after each
// report: a test seam (tests/helpers/proximity_pass_diff.py logs the
// mechanics through it), None in the engine.
#pragma once

#include <Python.h>

#include <cstdint>

namespace dauntless::host::proxpass {

// The current epoch.
std::uint64_t epoch();

// Move the epoch, and drop the table C holds: it is stale.
void touch();

// Adds `proximity_touch`, `proximity_epoch`, `proximity_install`,
// `proximity_installed`, `proximity_set_table`, `proximity_reusable_table`,
// `proximity_pass` and `proximity_always_rows` to the module, and registers
// an atexit hook that releases the held table and the installed callables
// while the interpreter is still alive: 0, or -1 with a Python error.
int install(PyObject* module);

}  // namespace dauntless::host::proxpass
