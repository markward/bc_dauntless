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

// The collision roster's radius filter (Stage 4c Task 3) and THE BLOCKER's
// planet rows (Task 4) read an ObjectClass through its C functions on its
// NATIVE RECORD (C runtime phase 2 Task 8, objects_native.h): a patch, a
// subclass override or an instance attribute of GetRadius /
// GetWorldLocation / GetContainingSet / IsHidden changes Python callers only
// (programme spec §3.2; Ruling OVR-1 retired the planet rows' override arms
// and re-recorded k2_planets_vectors). An object that is no ObjectClass (a
// debris chunk, a test double) has no such C function and is asked by
// attribute. Float maths here, under this file's -ffp-contract=off.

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
// ObjectClass answers from its record (GetContainingSet's C function); any
// other object is None unless ids.implements(obj, "GetContainingSet") (the
// name in some class dict of the MRO), then the call.
int planet_contained(PyObject* obj, PyObject* pset) {
    PyObject* s;
    const int object = dauntless::host::objects::is_object_class(obj);
    if (object < 0) return -1;
    if (object) {
        s = dauntless::host::objects::get_containing_set(obj, nullptr);
    } else {
        PyObject* name = get_containing_set_name();
        if (name == nullptr) return -1;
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
    const int object = dauntless::host::objects::is_object_class(obj);
    if (object < 0) return -1;
    if (object) {
        // The C function: its doubles where no point need be built
        // (world_location_doubles, R-t8-5), else its point.
        double v[3];
        PyObject* point;
        const int got = world_location_doubles(obj, v, &point);
        if (got < 0) return -1;
        if (got == 1) {
            for (int k = 0; k < 3; ++k) {
                xyz[k] = PyFloat_FromDouble(v[k]);
                if (xyz[k] == nullptr) {
                    for (int j = 0; j < k; ++j) Py_CLEAR(xyz[j]);
                    return -1;
                }
            }
            return 0;
        }
        c.reset(point);
    } else {
        PyObject* name = get_world_location_name();
        if (name == nullptr) return -1;
        c.reset(PyObject_CallMethodNoArgs(obj, name));
    }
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

// `float(obj.GetRadius())`: a new reference, or nullptr with the error. An
// ObjectClass: GetRadius's C function (its record).
PyObject* planet_world_radius(PyObject* obj) {
    const int object = dauntless::host::objects::is_object_class(obj);
    if (object < 0) return nullptr;
    if (object) return get_radius(obj, nullptr);
    double d;
    PyObject* v;
    const int got = radius_value(obj, &d, &v);
    if (got < 0) return nullptr;
    if (got == 1) return PyFloat_FromDouble(d);
    PyObject* f = PyNumber_Float(v);
    Py_DECREF(v);
    return f;
}

// `bool(obj.IsHidden())`: 1, 0, or -1 with the error. An ObjectClass:
// IsHidden's C function (its record).
int planet_hidden(PyObject* obj) {
    const int object = dauntless::host::objects::is_object_class(obj);
    if (object < 0) return -1;
    PyObject* v;
    if (object) {
        v = dauntless::host::objects::is_hidden(obj, nullptr);
    } else {
        PyObject* name = is_hidden_name();
        if (name == nullptr) return -1;
        v = PyObject_CallMethodNoArgs(obj, name);
    }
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
