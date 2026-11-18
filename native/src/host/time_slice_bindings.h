// native/src/host/time_slice_bindings.h
//
// The TimeSlice scheduler's Python surface over the Python-free core
// (time_slice_table.h): native App layer Stage 8, Task 8b.3 (spec
// docs/superpowers/specs/
// 2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md §3.2).
// The frozen Python bodies these replace (the oracle, retired at Stage
// 8.end) live on as tests/fixtures/time_slice_vectors.json.gz, which
// tests/unit/test_time_slice_vectors.py replays.
//
// TWO OBJECTS (our design):
//   ProcessRecord  one process's ProcState (priority, delay, clock flag, next
//                  fire, the dedupe mark), in the process's __dict__ as
//                  `_process_record` (TimeSliceProcess.__init__ puts it
//                  there, then Adds the process). NOT GC-tracked: it holds no
//                  Python object. No tp_new: only time_slice_record() makes
//                  one, so it cannot be pickled or deep-copied (a process
//                  never could be: PythonMethodProcess holds a weakref).
//   ProcessTable   one manager's ProcessTable, the manager's
//                  `_process_table`. GC-tracked: each entry owns one weakref
//                  (PyWeakref_NewRef, no callback), visited by tp_traverse.
//
// THE RECORD CONTRACT (the 8b.2 review). A tick's due list keeps a raw
// ProcState* into the record. The record must therefore outlive the entry:
//   * the tick HOLDS every record it read (one INCREF per collected live
//     process, given back after the tick), so an Update that replaces or
//     deletes `_process_record` in __dict__ leaves the pointer valid: the
//     tick restamps the record it collected;
//   * the class's `_process_record` is a read-only property, so the record
//     cannot be assigned or deleted through the attribute (only through
//     __dict__, which the hold covers);
//   * a live process with no record fails the tick with AttributeError (the
//     Python body's `proc._delay_uses_game_time` read), never SystemError.
//
// NOTHING IN A WALK RUNS PYTHON OR ALLOCATES A GC OBJECT (time_slice_table.h,
// "ALLOCATION"): acquire is a weakref read plus an INCREF; drop a DECREF of a
// process someone else still holds (no Python ran since the acquire); state a
// lookup in an instance dict that already exists (never built: instance_dict.h
// k0_dict_of) plus a C++ push; release a DECREF of a weakref with no
// callback, whose dealloc runs no Python and allocates nothing. The end of a
// walk releases its pending weakrefs while they are invisible to tp_traverse
// (time_slice_table.h, note 6 of the 8b.2 report): safe because nothing
// there can start a collection.
//
// NO C++ EXCEPTION REACHES CPYTHON. The core's vectors can throw
// std::bad_alloc (time_slice_table.h, "OUT OF MEMORY"); every manager method
// (Add, Remove, clear, _live, count, tick) turns it into MemoryError, and
// tp_clear swallows it (the entries stay owned and go with the table).
// Platform: this binary links ThorVG, whose global operator new returns null
// instead of throwing, so the catches are for a build without it.
//
// ACCEPTED DIFFERENCES from the oracle (none reachable from the SDK; spec
// 3.2 lists them with their reasons): a failed tick gives its due processes
// back at return, not with the traceback; PythonMethodProcess.Update reads
// `_instance` and `_method_name` once each and never calls an overridden
// `_resolve_instance`; Remove of an object with no record only prunes.
//
// Each method below is installed on its class as a C method descriptor
// through method_getters.cc's fixed table (kFixed); the install table is
// engine/appc/c_getters.py's _time_slice(). An ordinary class attribute (the
// Appc contract): a subclass's own Update is called, as any override is.
#pragma once

#include <Python.h>

namespace dauntless::host::timeslice {

// _dauntless_host.time_slice_record() / time_slice_table(); 0, or -1 with an
// error. Called once from the module init (host_bindings.cc).
int install(PyObject* module);

// TimeSliceProcess's methods (self: a process).
PyObject* set_priority(PyObject* self, PyObject* p);
PyObject* get_priority(PyObject* self, PyObject*);
PyObject* set_delay(PyObject* self, PyObject* d);
PyObject* get_delay(PyObject* self, PyObject*);
PyObject* set_delay_uses_game_time(PyObject* self, PyObject* v);
PyObject* get_delay_uses_game_time(PyObject* self, PyObject*);
PyObject* process_update(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames);

// PythonMethodProcess.Update.
PyObject* pmp_update(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames);

// TimeSliceProcessManager's methods (self: a manager).
PyObject* manager_add(PyObject* self, PyObject* proc);
PyObject* manager_remove(PyObject* self, PyObject* proc);
PyObject* manager_clear(PyObject* self, PyObject*);
PyObject* manager_live(PyObject* self, PyObject*);
PyObject* manager_count(PyObject* self, PyObject*);
PyObject* manager_tick(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames);

}  // namespace dauntless::host::timeslice
