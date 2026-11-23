// native/src/host/timer_bindings.h
//
// The timers' CPython side (native App layer Stage 8, Task 8a.3; spec
// docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
// proximity-design.md §3.1). The rules are timer_table.h's (Python-free,
// gtested); this is what holds them to Python:
//
//   TimerRecord  a TGTimer's numbers (TimerState), NOT GC-tracked: it holds
//                no Python object. Made by _dauntless_host.timer_record(),
//                held in TGTimer.__dict__['_trec'] (engine/appc/timers.py).
//                No tp_new, not picklable (the Stage 7e row token's pattern;
//                the save system is the follow-up, spec §2 rulings). The
//                event is NOT in it: TGTimer.__dict__['_event'] stays a
//                plain attribute, so the collector sees the cycle TGTimer ->
//                event -> destination wrapper -> SDK condition -> pTimer.
//   TimerTable   a manager's timers {obj_id: TGTimer (strong)} in insertion
//                order (OrderedIds<PyObject*>) and its clock, GC-tracked
//                (traverse and clear over the live entries). Made by
//                _dauntless_host.timer_table(), held in
//                TGTimerManager.__dict__['_timer_table']. It is also the
//                manager's `_timers`: a LIVE read view (len, iter, [], get,
//                keys / values / items as lists, in, ==) whose clear()
//                clears the table; every other mutation raises TypeError.
//
// The methods below are installed on TGTimer / TGTimerManager as C method
// descriptors through the generated method table (methods/timer.def;
// method_table.h). Ordinary class
// attributes (the Appc contract, our design): no switch, no gate.
//
// Keys (RemoveTimer's int and DeleteTimer's argument) follow dict-key
// semantics against int ids: an int (bool included) or a float equal to an
// int matches; None and every other hashable match nothing (a no-op); an
// unhashable key raises TypeError (our design, spec §3.1: numbers other
// than int and float are SDK-unused and match nothing).
#pragma once

#include <Python.h>

namespace dauntless::host::timers {

// Intern the names, ready both types and add timer_record / timer_table
// (and the TimerRecord / TimerTable types) to `module`: 0, or -1 with a
// Python error. host_bindings.cc calls it at module init.
int install(PyObject* module);

// ── TGTimer (the record in self._trec) ──────────────────────────────────────
// SetTimerStart(start) sets start and next_fire. The getters return floats.
//
// NUMBERS. Every number in -- these setters, the `_time` setter
// (TimerTable.time) and tick(delta) -- takes a REAL number, one rule
// (PyFloat_AsDouble): an object with __float__ (float, Decimal, Fraction),
// else __index__ (int, bool). Anything else raises TypeError at once -- a
// str or bytes too, numeric or not: nothing is parsed. The Python bodies
// stored any object and the walk raised later (our design, spec §3.1; the
// SDK passes numbers only; 8a.3 review M2 made the three agree).
PyObject* set_timer_start(PyObject* self, PyObject* value);  // METH_O
PyObject* get_timer_start(PyObject* self, PyObject*);        // METH_NOARGS
PyObject* set_delay(PyObject* self, PyObject* value);
PyObject* get_delay(PyObject* self, PyObject*);
PyObject* set_duration(PyObject* self, PyObject* value);
PyObject* get_duration(PyObject* self, PyObject*);

// ── TGTimerManager (the table in self._timer_table) ────────────────────────
// AddTimer(timer): needs a TimerRecord in timer._trec (TypeError
// otherwise); stores the timer under timer.GetObjID() (an overwrite keeps
// its slot: T3) and returns that id (SDK ConditionAttacked keys on it).
PyObject* add_timer(PyObject* self, PyObject* timer);     // METH_O
// RemoveTimer(timer | int): an int is the key, anything else is asked
// GetObjID(); then as DeleteTimer.
PyObject* remove_timer(PyObject* self, PyObject* timer);  // METH_O
// DeleteTimer(key): `timers.pop(key, None)` (the key rules above).
PyObject* delete_timer(PyObject* self, PyObject* key);    // METH_O
// tick(delta): time += delta (NUMBERS above), then the walk over a snapshot taken at its
// start (timer_table.h step_timers; T3-T9, T11): each due timer whose
// `_event` is not None is delivered as
// `self._event_manager.AddEvent(event)`: the manager read per fire (T10),
// the post the C AddEvent (event_bus.h post, Ruling OVR-1; a stand-in
// manager's attribute),
// under the "delivery" native context (native_context.h). An exception
// from a delivery aborts the walk and propagates.
PyObject* tick(PyObject* self, PyObject* delta);          // METH_O
// get_time(): the clock, a float. A FIXED getter (spec §3.1): behind the
// 239 SDK GetGameTime sites, so no Python `_time` property is called.
PyObject* get_time(PyObject* self, PyObject*);            // METH_NOARGS

}  // namespace dauntless::host::timers
