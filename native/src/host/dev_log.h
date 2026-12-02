// native/src/host/dev_log.h
//
// THE SWALLOW LOG IS C (Ruling OVR-1 slice 4c; decision D1 of the slice 4
// lookahead). The deleted engine/dev_mode.py log_swallowed and its state
// (`_swallowed_counts`, `_swallowed_atexit_registered`) are the
// specification, statement for statement:
//
//   log_swallowed(context, exc): nothing unless `_dauntless_host.
//     developer_mode` is truthy, read AT EACH CALL as an attribute of the
//     module (tests write it; a missing attribute reads False); else the
//     count of key `(context, type(exc).__name__)` (the type's `__name__`
//     attribute, never tp_name, which carries a module prefix for a C type)
//     goes up by one, written before anything else; on its first
//     occurrence the at-exit summary printer is registered (once per
//     process: `atexit.register` of a function that print()s each
//     swallowed_summary_lines() line), then `logging.getLogger(
//     "engine.dev_mode").warning("swallowed exception [%s]: %r", context,
//     exc, exc_info=exc)` (the same Logger instance dev_mode._logger is, so
//     a patch of its `warning` is the one called). Repeats are counted, not
//     logged. Callable from any thread holding the GIL (no main-thread
//     rule): the table is touched only under the GIL.
//   reset_swallowed(): the table cleared (the at-exit registration stays).
//   swallowed_counts(): a fresh dict {(context, type name): count}, in
//     first-occurrence order.
//   swallowed_summary_lines(): [] when empty, else the header
//     "=== swallowed exceptions (dev mode) ===" and one
//     `"  %7d  [%s] %s" % (count, context, type name)` line per key, ranked
//     by (-count, key).
//
// Bound into _dauntless_host as dev_log_swallowed, dev_reset_swallowed,
// dev_swallowed_counts and dev_swallowed_summary_lines; engine.dev_mode keeps
// one Python name, log_swallowed (235 engine Python callers); the three
// readers have none (hygiene Task 5). Native code calls log_swallowed() below
// directly, never the Python name (Ruling OVR-1 slices 4c, 4f): the walks'
// swallow (walk_support.h swallow_logged / swallow_cxx), the C death bodies,
// the subsystem / weapon / rock / ship / object / AI / articulation / breakup
// bodies, the sensor concealment step and HIT_PRESENT's swallow. A patch of
// dev_mode.log_swallowed is seen by Python callers only; a test that
// watches every swallow sets THE OBSERVER (tests/helpers/
// swallow_observer.py).
//
// THE OBSERVER (TEST ONLY): `dev_set_swallow_observer(fn)` (None or no
// argument clears it): while set, EVERY call -- the binding's and native
// code's -- is `fn(context, exc, body)` in place of the body, and the
// observer calls `body(context, exc)` to log (an observer that does not
// suppresses it). One null check on the production path. The recorders
// that replaced the module attribute (tests/helpers/death_schedule_diff.py)
// observe here.
//
// THE ONCE TABLE (T20 slice 20-Z, decision Z-2; Ruling T20-27): the
// deleted native_combat._log_once and its `_logged_once` set, statement for
// statement:
//
//   log_once(key, message): nothing when `key` is in the table (a key that
//     cannot be hashed raises TypeError, as `key in set` did); else the key
//     is added FIRST, then `message` -- the line, or a callable making it,
//     called only now -- is written as `sys.stderr.write("[native-combat]
//     %s\n" % str(message))` (sys.stderr read at the call: a test's capture
//     sees it). The keys are the callers' own, unchanged (("k2_refusal",
//     name), ("boundary_session",), ...). Native code calls log_once()
//     below directly (every C caller that read `native_combat._log_once` by
//     name); native_combat._log_once is the binding, for the engine's
//     Python callers.
//   once_clear(): the table emptied, THE MAIN-THREAD RULE first (reset()).
//
// Bindings: combat_log_once(key, message); combat_logged_once() -> a
// frozenset of the keys (the table copied first: building the answer
// allocates, and a collection's callback may log; CPA-66);
// combat_log_once_clear() (RuntimeError off the main thread, the table
// unchanged); log_once_set_observer(fn=None), TEST ONLY: while set,
// every log_once call -- the binding's and native code's -- first calls
// `fn(key, message)` (the message as given, uncalled), then runs the body
// (None or no argument clears it; returns the previous observer, None for
// none; tests/helpers/in_flight.py TEST_SEAMS).
//
// Main thread or not, the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::dev_log {

// Adds the module functions and keeps `module` (the _dauntless_host module
// whose `developer_mode` is read). 0, or -1 with a Python error.
int install(PyObject* module);

// log_swallowed(context, exc) as above (through the observer when set): 0,
// or -1 with a Python error (the logger's, the observer's).
int log_swallowed(PyObject* context, PyObject* exc);

// `except Exception as e: dev_mode.log_swallowed(what, e)` for the PENDING
// error: an Exception is taken (fetched, normalised, its traceback set on
// it) and logged by log_swallowed above, 0, or -1 with the log's own error;
// anything else (KeyboardInterrupt, SystemExit) is left pending, -1. The
// families' one copy (C runtime phase 2 hygiene, Task 5 slice 5G).
int log_swallowed_pending(const char* what);

// The --developer flag as the log reads it: `bool(getattr(_dauntless_host,
// "developer_mode", False))` at each call, 1 / 0 / -1 (a raising __bool__).
// dev_mode.is_enabled reads the same attribute; native code that asked
// `dev_mode.is_enabled()` by name (the cloak / defensive traces, the
// severance progress) reads this instead (Ruling OVR-1 slice 4f: a patch of
// is_enabled is not consulted; a test sets the flag).
int developer_mode();

// THE ONCE TABLE's log_once(key, message) (through the observer when set):
// 0, or -1 with a Python error (an unhashable key, the message's callable,
// the stderr write, the observer's).
int log_once(PyObject* key, PyObject* message);

// 1 when `key` is in THE ONCE TABLE, 0 when not, -1 with an error.
int logged(PyObject* key);

}  // namespace dauntless::host::dev_log
