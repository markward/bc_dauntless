// native/src/host/row_fields.cc -- see row_fields.h.
#include "row_fields.h"

#include <cstdint>
#include <exception>
#include <stdexcept>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::row_fields {
namespace {

namespace cb = dauntless::combat;

PyObject* get_i(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError,
                     "combat_get_i() takes 2 arguments (%zd given)", nargs);
        return nullptr;
    }
    long long a[2];
    for (Py_ssize_t i = 0; i < 2; ++i) {
        if (!PyLong_Check(args[i])) {
            PyErr_Format(PyExc_TypeError,
                         "combat_get_i(): argument %zd must be an int", i + 1);
            return nullptr;
        }
        a[i] = PyLong_AsLongLong(args[i]);
        if (a[i] == -1 && PyErr_Occurred()) return nullptr;
    }
    if (a[1] < 0 || a[1] >= static_cast<long long>(cb::Field::kCount)) {
        PyErr_SetString(PyExc_ValueError, "combat mirror: unknown field");
        return nullptr;
    }
    try {
        return PyLong_FromLongLong(
            cb::mirror().get_i(a[0], static_cast<cb::Field>(a[1])));
    } catch (const std::invalid_argument& e) {
        PyErr_SetString(PyExc_ValueError, e.what());
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
    }
    return nullptr;
}

PyMethodDef kDefs[] = {
    {"combat_get_i",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&get_i)),
     METH_FASTCALL,
     "combat_get_i(handle, field_id) -> int: an int field of row `handle` "
     "(the read twin of combat_set_i)."},
};

}  // namespace

int install(PyObject* module) {
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::host::row_fields
