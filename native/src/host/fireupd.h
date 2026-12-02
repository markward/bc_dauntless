// native/src/host/fireupd.h
//
// FIRESCRIPT'S UPDATE AS A C CALLABLE: ITS NAMES AND HELPERS (`fireupd`,
// fire_script_bindings.cc "FireScript's Update as a C callable"; C runtime
// phase 2 hygiene, Task 3 slices 3.7 and 3.6; Ruling H-30: the fire script
// family owns them). What another file's family calls is declared here: the
// GetTargetRating / TestCourseOverride C callables (`ppentry`,
// preprocessor_entry_bindings.cc). Names is defined here whole: ppentry
// reads its members. File-private in host_bindings.cc until the Task 3
// split; external since, on purpose: another file uses each name declared
// here (Task 5 slice 5O made the family's other names file-private).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

namespace fireupd {

struct Names {
    PyObject *Update, *self, *dEndTime, *FireScript, *qualname, *App, *PreprocessingAI;
    PyObject *PS_DONE, *PS_NORMAL, *force_python, *counts, *fire, *native;
    PyObject *python, *reasons, *not_stock, *no_mirror, *one;
    PyObject *ao, *an;      // the modules ai_optimized, ai_native
    PyObject* miss;         // surfacememo's miss sentinel
    // Taken once (B3): ai_native.preprocessor_is_stock, ai_native.note,
    // ai_optimized._fire_surface_globals and ai_optimized._FIRE_METHODS.
    PyObject *is_stock_fn, *note_fn, *surface_fn, *fire_methods;

    // Every member, released (a partly built Names included: unset ones
    // are null).
    void release() {
        for (PyObject** p : {&Update, &self, &dEndTime, &FireScript, &qualname, &App,
                             &PreprocessingAI, &PS_DONE, &PS_NORMAL, &force_python, &counts,
                             &fire, &native, &python, &reasons, &not_stock, &no_mirror, &one,
                             &ao, &an, &miss, &is_stock_fn, &note_fn, &surface_fn,
                             &fire_methods})
            Py_CLEAR(*p);
    }
};

// The names, interned and taken once (B3), built at the first call.
Names& names();

// `module.<name>`, a new reference; throws py::error_already_set.
PyObject* attr_of(PyObject* module, const char* name);

// A module attribute, as `module.name` reads it (a new reference).
pybind11::object mod_attr(PyObject* module, PyObject* name);

// A global of ai_optimized, as its code's LOAD_GLOBAL reads it (the module
// dict, then the builtins; a new reference).
pybind11::object ao_global(const Names& n, PyObject* name);

// `getattr(o, name)` (a new reference); throws py::error_already_set.
pybind11::object getattr(PyObject* o, PyObject* name);

// ai_native.note(kind, path[, reason]): in place while ai_native._counts
// is exact, otherwise the Python note.
void note(const Names& n, PyObject* kind, PyObject* path, PyObject* reason);

}  // namespace fireupd
