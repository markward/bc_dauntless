// native/src/host/sensor_queries.h
//
// THE SENSOR QUERIES' ENTRY POINTS IN C (C runtime phase 2 Task 20, slice
// 20k-c; Rulings T20k-1 and CPA-48).
//
// engine/appc/sensor_detection.py's and sensor_occlusion.py's public names
// (`can_detect`, `in_reach`, `jammed`, `concealment_at`,
// `effective_sensor_range`, `is_hidden_by_cloak`, `blocked`, `begin_tick`,
// `reset`, `reset_concealment_state`, `counts`, `reset_counts`, `_latched`,
// `_set_latched`) are bound to the functions installed here. There is ONE
// rule, the kernel's (native/src/combat sensor_detect.h); the Python copies
// are deleted (frozen for the differentials in tests/helpers/
// oracle_sensor_detection.py and oracle_sensor_occlusion.py).
//
// Each entry resolves its objects itself, by REAL TYPE: the Object row
// handle a NativeBase carries (native_base::handle_of(obj, Kind::Object)).
// Never an attribute probe, never an isinstance.
//
// THREE OUTCOMES, counted (`counts()`; the profiler's `sensor queries:`
// line):
//   native          the kernel answered;
//   python_rowless  an object has no Object row (None, a plain object, a
//                   test double, a Torpedo, a row a test forgot): REFUSED,
//                   answer False / 0.0. No stock query is row-less (20k-a's
//                   measurement). The key keeps its old name: plan Task 20's
//                   exit test and the profiler read it;
//   refused         the kernel could not answer (sensor_detect.h FALLBACK:
//                   an unnamed or stale ref, an invalid transform, a plain
//                   Nebula, a non-ShipClass parent, a MetaNebula without
//                   _fbm): answer False / 0.0, and the reason goes to the
//                   swallow log (dev_log: logged once per query and reason).
// One case is neither: a non-finite value reaching the nebula noise RAISES,
// as the Python's math.floor did (ValueError for a NaN, OverflowError for
// an infinity; counted `refused`).
//
// CLOCKS, read here and nowhere else, `App` looked up at each call
// (callout.h), before the kernel runs:
//   drift_now  getattr(App.g_kTimerManager, "GetGameTime", None)(), 0.0
//              without one (the shim's TGTimerManager has none today: a
//              documented latent bug the rule keeps) and on any Exception;
//   occ_now    float(App.g_kUtopiaModule.GetGameTime()), 0.0 on any
//              Exception.
// A BaseException that is not an Exception (KeyboardInterrupt) propagates.
//
// THREADS: every Python-facing entry is main thread only, checked FIRST
// (RuntimeError; nothing counted, nothing written): the kernel writes its
// latch, memo, probe guard and occlusion caches, which a released compute
// reads (Ruling CPA-48 N-3).
//
// Of the C bodies below, can_detect_rows (the one that writes kernel state)
// makes the same check; concealment_at_row and is_hidden_by_cloak_row read
// the mirror and only count, and are not checked: the AI's subsystem sync
// reaches them before its own writer refuses an off-main caller
// (tests/unit/test_fire_sync_native.py), and that refusal stays the one seen.
//
// The C bodies below are what native callers use (StartFiring's detect
// gate, the AI's TargetVisible gate, subsystems_hidden, K1's session
// clock): a Python name bound to one of these entries is never looked up
// from C.
//
// Every function: the GIL held; no C++ exception leaves it (the kernel's
// are caught here and translated as a binding's boundary would); a -1
// return has the Python error set.
#pragma once

#include <Python.h>

#include <cstdint>
#include <optional>

namespace dauntless::host::sensor_queries {

// Adds the sensor_* functions to `module`: 0, or -1 with a Python error.
int install(PyObject* module);

struct Counts {
    std::int64_t native = 0;
    std::int64_t python_rowless = 0;
    std::int64_t refused = 0;
};
// Since the last reset (sensor_reset_counts; native_combat.reset()).
Counts& counts();
// Refusals since the process started: never reset (the test guard's
// tally, tests/helpers/sensor_refusals.py).
Counts& totals();

// The clocks. 0, or -1.
int drift_now(double* out);
int occ_now(double* out);
// step_memo.active(): 1, 0, or -1.
int memo_active();

// can_detect(observer, target) with no optional argument, for a pair of
// Object row handles: memo_active, drift_now, occ_now (in that order), then
// the kernel. 1 / 0 (a refusal is 0, counted), or -1.
int can_detect_rows(std::int64_t observer, std::int64_t target);

// concealment_at for an Object row handle: drift_now, then the kernel. 0
// with *out (a refusal: 0.0, counted), or -1.
int concealment_at_row(std::int64_t h, double* out);

// is_hidden_by_cloak for an Object row handle. 1 / 0 (a refusal is 0,
// counted), or -1.
int is_hidden_by_cloak_row(std::int64_t h);

// THE OBJECT-LEVEL BODIES (T19b part B slice S1): what the Python-facing
// entries answer for objects, for a native caller that holds the objects
// and not their rows (SensorSubsystem's GetSensorRange and IsObjectVisible,
// subsystems_native.cc). The same order and the same counts as the entry:
// the thread FIRST (RuntimeError, nothing counted), then the rows by real
// type (a row-less object: counted python_rowless, the refusal value).

// effective_sensor_range(ship): 0 with *out (0.0 for a row-less ship or a
// kernel refusal, counted), or -1. sensor_effective_sensor_range is this.
int effective_sensor_range_of(PyObject* ship, double* out);

// can_detect(observer, target) with no optional argument: 1 / 0 (a
// row-less object or a kernel refusal is 0, counted), or -1.
int can_detect_objects(PyObject* observer, PyObject* target);

}  // namespace dauntless::host::sensor_queries
