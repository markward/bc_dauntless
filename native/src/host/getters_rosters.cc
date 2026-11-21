// native/src/host/getters_rosters.cc -- the reads Stage 4c's rosters make:
// the collision roster's radius filter (Task 3) and THE BLOCKER's planet rows
// (Task 4); see method_getters.h. Split out of method_getters.cc (Stage 4d
// Task 6). Since C runtime phase 2 Task 8 an ObjectClass is read through its
// C functions and record, never by attribute.
#include "getters_internal.h"
#include "objects_native.h"

#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstdint>
#include <exception>

namespace dauntless::host::method_getters::detail {
namespace {

// The collision roster's radius filter (Stage 4c Task 3) reads an
// ObjectClass's NATIVE RECORD (C runtime phase 2 Task 8, objects_native.h):
// a patch or subclass override of GetRadius changes Python callers only
// (programme spec §3.2). THE BLOCKER's planet rows (Task 4) still honour a
// planet class's own GetRadius / GetWorldLocation / GetContainingSet /
// IsHidden (objects::is_stock_method, else the call): the recorded
// k2_planets_vectors pin overriding classes' answers, so removing it moves
// a fixture and waits for Mark's ruling (the Task 8 report; method_table.h
// lists it). A stock class reads the record. An object that is no
// ObjectClass (a debris chunk, a test double) is asked by attribute.
// Float maths here, under this file's -ffp-contract=off.

// "GetRadius" / "GetWorldLocation" / "GetContainingSet" / "IsHidden",
// interned, or nullptr with MemoryError (tried again next time).
PyObject* get_radius_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetRadius");
}

PyObject* get_world_location_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetWorldLocation");
}

PyObject* get_containing_set_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetContainingSet");
}

PyObject* is_hidden_name() {
    static PyObject* n = nullptr;
    return interned(n, "IsHidden");
}

// `obj.GetRadius()`: 1 with *d (an ObjectClass: its record), else 0 with *v
// the method call's result; -1 with the error.
int radius_value(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    if (const cb::ObjectRow* r = dauntless::host::objects::record_of(self)) {
        const double s = r->_scale;
        *d = (s > 0.0 && std::isfinite(s)) ? r->_radius * s : r->_radius;
        return 1;
    }
    PyObject* name = get_radius_name();
    if (name == nullptr) return -1;
    *v = PyObject_CallMethodNoArgs(self, name);
    return *v == nullptr ? -1 : 0;
}

// `obj.GetRadius()` for THE BLOCKER's planet rows: the record when the
// class's GetRadius is ObjectClass's own, else the call (the override).
int planet_radius_value(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    PyObject* name = get_radius_name();
    if (name == nullptr) return -1;
    const int stock = dauntless::host::objects::is_stock_method(self, name);
    if (stock < 0) return -1;
    if (stock) return radius_value(self, d, v);
    *v = PyObject_CallMethodNoArgs(self, name);
    return *v == nullptr ? -1 : 0;
}

int radius_positive_of(PyObject* self) {
    double d;
    PyObject* v;
    const int got = radius_value(self, &d, &v);
    if (got < 0) return -1;
    if (got == 1) return d > 0.0 ? 1 : 0;
    int out;
    if (PyFloat_CheckExact(v)) {
        out = PyFloat_AS_DOUBLE(v) > 0.0 ? 1 : 0;
    } else {
        const RowCallees* c = row_callees();
        out = c ? PyObject_RichCompareBool(v, c->zero, Py_GT) : -1;
    }
    Py_DECREF(v);
    return out;
}

// `frames.containing_set(obj) is pset`: 1, 0, or -1 with the error. An
// ObjectClass answers from its record; any other object is None unless
// ids.implements(obj, "GetContainingSet") (the name in some class dict of
// the MRO), then the call.
int planet_contained(PyObject* obj, PyObject* pset) {
    PyObject* s;
    PyObject* name = get_containing_set_name();
    if (name == nullptr) return -1;
    const int stock = dauntless::host::objects::is_stock_method(obj, name);
    if (stock < 0) return -1;
    if (stock) {
        s = dauntless::host::objects::containing_set_of(obj);
    } else {
        if (_PyType_Lookup(Py_TYPE(obj), name) == nullptr) return 0;  // None is not pset
        s = PyObject_CallMethodNoArgs(obj, name);
    }
    if (s == nullptr) return -1;
    const int out = s == pset ? 1 : 0;
    Py_DECREF(s);
    return out;
}

// `c = obj.GetWorldLocation()`, then `c.x`, `c.y`, `c.z`: new references in
// xyz[] (all three, or none), 0; or -1 with the error.
int planet_location(PyObject* obj, PyObject* xyz[3]) {
    xyz[0] = xyz[1] = xyz[2] = nullptr;
    Own c;
    PyObject* name = get_world_location_name();
    if (name == nullptr) return -1;
    const int stock = dauntless::host::objects::is_stock_method(obj, name);
    if (stock < 0) return -1;
    if (stock) c.reset(get_world_location(obj, nullptr));
    else c.reset(PyObject_CallMethodNoArgs(obj, name));
    if (!c) return -1;
    double v[3];
    const bool have = point_doubles(c.p, v);
    static PyObject* names[3] = {nullptr, nullptr, nullptr};
    static const char* const kXyz[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        if (have) {
            xyz[k] = PyFloat_FromDouble(v[k]);
        } else {
            PyObject* n = interned(names[k], kXyz[k]);
            xyz[k] = n ? PyObject_GetAttr(c.p, n) : nullptr;  // `c.x`, `c.y`, `c.z`
        }
        if (xyz[k] == nullptr) {
            for (int j = 0; j < k; ++j) Py_CLEAR(xyz[j]);
            return -1;
        }
    }
    return 0;
}

// `float(obj.GetRadius())`: a new reference, or nullptr with the error.
PyObject* planet_world_radius(PyObject* obj) {
    double d;
    PyObject* v;
    const int got = planet_radius_value(obj, &d, &v);
    if (got < 0) return nullptr;
    if (got == 1) return PyFloat_FromDouble(d);
    PyObject* f = PyNumber_Float(v);
    Py_DECREF(v);
    return f;
}

// `bool(obj.IsHidden())`: 1, 0, or -1 with the error.
int planet_hidden(PyObject* obj) {
    PyObject* name = is_hidden_name();
    if (name == nullptr) return -1;
    const int stock = dauntless::host::objects::is_stock_method(obj, name);
    if (stock < 0) return -1;
    if (stock) {
        if (const cb::ObjectRow* r = dauntless::host::objects::record_of(obj))
            return r->_hidden != 0 ? 1 : 0;
    }
    PyObject* v = PyObject_CallMethodNoArgs(obj, name);
    if (v == nullptr) return -1;
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    return t;
}

}  // namespace
}  // namespace dauntless::host::method_getters::detail

namespace dauntless::host::method_getters {

using namespace detail;

int radius_positive(PyObject* obj) { return radius_positive_of(obj); }

int k2_planet_contained(PyObject* obj, PyObject* pset) { return planet_contained(obj, pset); }

int k2_planet_location(PyObject* obj, PyObject* xyz[3]) { return planet_location(obj, xyz); }

PyObject* k2_planet_world_radius(PyObject* obj) { return planet_world_radius(obj); }

int k2_planet_hidden(PyObject* obj) { return planet_hidden(obj); }

}  // namespace dauntless::host::method_getters
