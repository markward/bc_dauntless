// native/src/host/getters_owned.cc -- the one class-attribute fact the C
// getters still resolve by name: a `__dict__` getset (getters_rows.cc
// g_ship_dict). See method_getters.h.
//
// Until C runtime phase 2 Task 20 slice 20-G1 this file replicated, in C,
// the read of every owned / mirrored Python descriptor kind (a scalar, a
// point, an optional tuple, a ref, a ref list, a kept presence, a
// NativeField's dict value) for the C getters. No such descriptor is left
// -- every member is its object's native record's, read by its own C
// method -- so the replicas, and the native_combat lookups that resolved
// them (the descriptor classes, `_fid`), are deleted with the classes.
#include "getters_internal.h"

namespace dauntless::host::method_getters::detail {

// A new reference to `obj.<attr>` (attr a C string), or nullptr.
PyObject* attr_of(PyObject* obj, const char* attr) { return PyObject_GetAttrString(obj, attr); }

// Resolve `f` once: its name, what the owner's MRO resolves it to, and
// whether that is a getset descriptor (else state 2: every read is
// generic). 0 ok, -1 with an error (an import or lookup failed; tried again
// next time).
int resolve_field(FieldRef& f) {
    if (f.state != 0) return 0;
    PyObject* name = PyUnicode_InternFromString(f.name);
    if (name == nullptr) return -1;
    PyObject* mod = PyImport_ImportModule(f.module);
    PyObject* owner = mod ? attr_of(mod, f.owner) : nullptr;
    Py_XDECREF(mod);
    if (owner == nullptr) {
        Py_DECREF(name);
        return -1;
    }
    PyObject* descr = nullptr;
    if (!PyType_Check(owner)) {
        PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s is not a class", f.module, f.owner);
    } else {
        // The owner's MRO (no Python runs; no error set).
        descr = _PyType_Lookup(reinterpret_cast<PyTypeObject*>(owner), name);
        if (descr == nullptr)
            PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s has no %s", f.module, f.owner,
                         f.name);
    }
    Py_XINCREF(descr);
    Py_DECREF(owner);
    if (descr == nullptr) {
        Py_DECREF(name);
        return -1;
    }
    // The import ran Python, which may have resolved `f` already: keep that
    // and let this one go.
    if (f.state != 0) {
        Py_DECREF(descr);
        Py_DECREF(name);
        return 0;
    }
    f.name_str = name;
    f.descr = descr;
    f.state = Py_IS_TYPE(descr, &PyGetSetDescr_Type) ? 1 : 2;
    return 0;
}

// Does type `t` read `f` through the resolved descriptor? Object's
// __getattribute__ and the name resolving to f.descr (identity), per type
// version (f.verdicts; _PyType_Lookup runs no Python).
bool field_type_fast(FieldRef& f, PyTypeObject* t) {
    return f.verdicts.get(t, [&f](PyTypeObject* x) {
        return _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
               _PyType_Lookup(x, f.name_str) == f.descr;
    });
}

}  // namespace dauntless::host::method_getters::detail
