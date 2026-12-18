// native/src/host/subsystem_match.h
//
// THE RATING'S APP CALLBACKS AS C METHODS (native App layer Stage 11+12
// Task E3; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
// §8.1 E3, §12; our design). methods/subsystem.def and ship.def name them;
// engine/appc/c_getters.py installs them (METH_FASTCALL | METH_KEYWORDS,
// the deleted bodies' signatures):
//
//   ShipSubsystem.GetCombinedConditionPercentage(self)
//       `return self.GetConditionPercentage()`: asked by attribute, so a
//       class or an instance with its own GetConditionPercentage is called.
//   ShipClass.StartGetSubsystemMatch(self, match_type=None)
//       None: an empty iterator. Else the twelve slots read IN ORDER by
//       attribute (_sensor_subsystem ... _hull), then the filter's class:
//       an exact int is looked up in the held CT -> class table
//       (subsystem_match_register, pushed by engine.appc.subsystem_types
//       at import: its _ct_table(), in order); any other filter (a
//       Property class, a bool, a stub) goes to the held
//       subsystem_types.subsystem_class_for_ct; no class: an empty
//       iterator. The result is a SNAPSHOT: the slots that are not None
//       and isinstance of the class (PyObject_IsInstance), in slot order.
//   ShipClass.GetNextSubsystemMatch(self, iterator=None)
//       None: None. One of this TU's iterators: its next item, or None
//       when spent. Any other iterator: next(iterator), None for
//       StopIteration; a non-iterator raises TypeError (as next() does).
//   ShipClass.EndGetSubsystemMatch(self, iterator=None)
//       No-op; None.
//
// The iterator, `_dauntless_host.subsystem_match_iterator`, is a small C
// object (a counted array of the snapshot's subsystems) and an iterator
// (`iter(it) is it`, `next(it)`).
//
// Holds, for good, the table's classes and the class function (replaced by
// a second register call, a reload): classes and a module function, never a
// ship or a mission's object, so nothing for the mission swap to reset.
// This TU is on DAUNTLESS_HOST_EXACT_FP_SOURCES (our design, built alike
// though it has no float arithmetic of its own). GIL held; each function
// returns a new reference, or nullptr with a Python error.
//
// Bindings (install):
//   subsystem_match_register(table, class_for_ct)
//       table: a sequence of (tag: int, class or tuple of classes);
//       class_for_ct: callable.
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

namespace dauntless::host::subsystem_match {

PyObject* get_combined_condition_percentage(PyObject* self, PyObject* unused);
PyObject* start(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);
PyObject* next_match(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames);
PyObject* end(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames);

void install(pybind11::module_& m);

}  // namespace dauntless::host::subsystem_match
