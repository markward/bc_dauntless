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
// dev_swallowed_counts and dev_swallowed_summary_lines; engine.dev_mode
// keeps the four Python names as those bindings (235 engine Python
// callers). Native code calls log_swallowed() below directly, never the
// Python name (Ruling OVR-1 slices 4c, 4f): the walks' swallow
// (walk_support.h swallow_logged / swallow_cxx), the C death bodies, the
// subsystem / weapon / rock / ship / object / AI / articulation / breakup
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

// The --developer flag as the log reads it: `bool(getattr(_dauntless_host,
// "developer_mode", False))` at each call, 1 / 0 / -1 (a raising __bool__).
// dev_mode.is_enabled reads the same attribute; native code that asked
// `dev_mode.is_enabled()` by name (the cloak / defensive traces, the
// severance progress) reads this instead (Ruling OVR-1 slice 4f: a patch of
// is_enabled is not consulted; a test sets the flag).
int developer_mode();

}  // namespace dauntless::host::dev_log
