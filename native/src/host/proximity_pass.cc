// native/src/host/proximity_pass.cc -- see proximity_pass.h.
#include "proximity_pass.h"

namespace dauntless::host::proxpass {

namespace {

// Moved only under the GIL (every caller is a Python call or a C path
// called from one), so a plain counter.
std::uint64_t g_epoch = 0;

PyObject* touch_fn(PyObject*, PyObject*) {
    touch();
    Py_RETURN_NONE;
}

PyObject* epoch_fn(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_epoch);
}

PyMethodDef kDefs[] = {
    {"proximity_touch", &touch_fn, METH_NOARGS,
     "proximity_touch(): move the proximity epoch (a door: a set dict, a "
     "set's manager, a check list, radius, anchor or registration "
     "changed), so the pass's pair table is stale."},
    {"proximity_epoch", &epoch_fn, METH_NOARGS,
     "proximity_epoch() -> int: the proximity epoch. A table built at this "
     "epoch is reusable while it stays the same."},
};

}  // namespace

std::uint64_t epoch() { return g_epoch; }

void touch() { ++g_epoch; }

int install(PyObject* module) {
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, nullptr);
        if (fn == nullptr) return -1;
        if (PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_DECREF(fn);
            return -1;
        }
    }
    return 0;
}

}  // namespace dauntless::host::proxpass
