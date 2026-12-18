// native/src/host/sys_module.h
//
// A module looked up at its call from sys.modules (native App layer Stage
// 11+12, Track C fix round 1, finding C-m4; our design): the callouts of
// the per-tick native walks (collision_stops.cc, rock_ghosts.cc,
// debris_chunks.cc) find their module the way hit_present.cc's lookup()
// does -- PyImport_GetModule, no builtins.__import__ call per lookup, so no
// import machinery runs on a hot path. A module not in sys.modules yet is
// imported (PyImport_Import), exactly what py::module_::import (the
// replaced call) did then, so the outcome is unchanged in both cases: the
// module object, or the import's error raised. A test's patch of an
// attribute is still the one read (the attribute is looked up afterwards,
// at each call). GIL held.
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

#include "callout.h"

namespace dauntless::host {

// sys.modules[name] (the entry as found, a None entry included), imported
// when absent. Throws pybind11::error_already_set on a failed import. The
// lookup is callout.h's (checkpoint A sweep A5b: the name interned once,
// no str built per call), with its NoneEntry::kKeep: this header's rule.
inline pybind11::object sys_module(const char* name) {
    PyObject* m = callout::module(name, callout::NoneEntry::kKeep);
    if (m == nullptr) throw pybind11::error_already_set();
    return pybind11::reinterpret_steal<pybind11::object>(m);
}

}  // namespace dauntless::host
