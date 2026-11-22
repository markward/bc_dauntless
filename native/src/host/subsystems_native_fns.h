// native/src/host/subsystems_native_fns.h -- the subsystem method table's
// member accessors (C runtime phase 2 Task 9; subsystems_native.h has the
// rules).
//
// Templates over a pointer to the record's field (dauntless/combat/mirror.h
// SubsystemRow) or a per-kind member (subsystem_members.h), defined here so
// method_table.cc's expansion of methods/subsystem.def instantiates them;
// everything they share is out of line in subsystems_native.cc. Each body is
// the deleted Python method's, step for step: the conversion first
// (float(v), int(v), bool(v)), then the record write (refused off the main
// thread first, naming the method `N`); a getter builds a fresh object.
#pragma once

#include <Python.h>

#include <cstddef>
#include <cstdint>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::subsystems {

using Row = dauntless::combat::SubsystemRow;
using Base = dauntless::combat::SubsystemBase;
using Powered = dauntless::combat::PoweredMembers;
using Sensor = dauntless::combat::SensorMembers;

// A method's name as a template argument (C++20 class-type NTTP).
template <std::size_t K>
struct Name {
    char s[K];
    constexpr Name(const char (&a)[K]) {
        for (std::size_t i = 0; i < K; ++i) s[i] = a[i];
    }
};

// ── Shared (subsystems_native.cc) ──────────────────────────────────────────

// `self`'s record for a read: its row, else its parked record, else the
// defaults (a subclass whose __init__ never reached ShipSubsystem's: nothing
// is allocated by a read); nullptr with ValueError for a stale handle.
const Row* rrec(PyObject* self);

// `self`'s record for a write of method `method`: nullptr with an error
// (RuntimeError off the main thread -- checked FIRST, nothing written --,
// THE COMPUTE TRIPWIRE for a row, ValueError for a stale handle,
// MemoryError). `*row`: the record is a row (bump the epoch after).
Row* wrec(PyObject* self, const char* method, bool* row);
void wrote(bool row);

// float(v) / int(v) (int64; OverflowError past it) / bool(v): 0, or -1.
int to_double(PyObject* v, double* out);
int to_int64(PyObject* v, std::int64_t* out);
int to_truth(PyObject* v, std::int64_t* out);

// A bool from a 0/1 field, a 1/0 int from a truth.
inline PyObject* py_bool(std::int64_t v) { return PyBool_FromLong(v != 0); }
inline PyObject* py_one_if(std::int64_t v) { return PyLong_FromLong(v != 0 ? 1 : 0); }

// ── Record fields ──────────────────────────────────────────────────────────

// GetX(): the float field.
template <double Row::*M>
PyObject* get_f(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyFloat_FromDouble(r->*M);
}
// SetX(v): `self._x = float(v)`.
template <double Row::*M, Name N>
PyObject* set_f(PyObject* self, PyObject* v) {
    double d;
    if (to_double(v, &d) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->*M = d;
    wrote(row);
    Py_RETURN_NONE;
}
// IsX(): `1 if self._x else 0` (a bool or int field).
template <std::int64_t Row::*M>
PyObject* get_one_if(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : py_one_if(r->*M);
}
// GetX(): the int field.
template <std::int64_t Row::*M>
PyObject* get_i(PyObject* self, PyObject*) {
    const Row* r = rrec(self);
    return r == nullptr ? nullptr : PyLong_FromLongLong(r->*M);
}
// SetX(v): `self._x = bool(v)` (an owned bool field).
template <std::int64_t Row::*M, Name N>
PyObject* set_b(PyObject* self, PyObject* v) {
    std::int64_t t;
    if (to_truth(v, &t) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->*M = t;
    wrote(row);
    Py_RETURN_NONE;
}
// A fixed bool store: TurnOn / TurnOff (`self._x = True / False`).
template <std::int64_t Row::*M, std::int64_t V, Name N>
PyObject* store_b(PyObject* self, PyObject*) {
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->*M = V;
    wrote(row);
    Py_RETURN_NONE;
}

// ── Per-kind members ───────────────────────────────────────────────────────

const Base* base_r(PyObject* self);
const Powered* powered_r(PyObject* self);
const Sensor* sensor_r(PyObject* self);

template <double Base::*M>
PyObject* base_get_f(PyObject* self, PyObject*) {
    const Base* m = base_r(self);
    return m == nullptr ? nullptr : PyFloat_FromDouble(m->*M);
}
template <std::int64_t Base::*M>
PyObject* base_get_i(PyObject* self, PyObject*) {
    const Base* m = base_r(self);
    return m == nullptr ? nullptr : PyLong_FromLongLong(m->*M);
}
template <std::int64_t Base::*M>
PyObject* base_get_one_if(PyObject* self, PyObject*) {
    const Base* m = base_r(self);
    return m == nullptr ? nullptr : py_one_if(m->*M);
}
// SetX(v): `self._x = int(v)`.
template <std::int64_t Base::*M, Name N>
PyObject* base_set_i(PyObject* self, PyObject* v) {
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->members.base.*M = x;
    Py_RETURN_NONE;
}
// SetX(v): `self._x = bool(v)`.
template <std::int64_t Base::*M, Name N>
PyObject* base_set_b(PyObject* self, PyObject* v) {
    std::int64_t t;
    if (to_truth(v, &t) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->members.base.*M = t;
    Py_RETURN_NONE;
}
template <double Powered::*M>
PyObject* powered_get_f(PyObject* self, PyObject*) {
    const Powered* m = powered_r(self);
    return m == nullptr ? nullptr : PyFloat_FromDouble(m->*M);
}
template <double Powered::*M, Name N>
PyObject* powered_set_f(PyObject* self, PyObject* v) {
    double d;
    if (to_double(v, &d) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->members.powered.*M = d;
    Py_RETURN_NONE;
}
template <std::int64_t Sensor::*M>
PyObject* sensor_get_i(PyObject* self, PyObject*) {
    const Sensor* m = sensor_r(self);
    return m == nullptr ? nullptr : PyLong_FromLongLong(m->*M);
}
template <std::int64_t Sensor::*M, Name N>
PyObject* sensor_set_i(PyObject* self, PyObject* v) {
    std::int64_t x;
    if (to_int64(v, &x) < 0) return nullptr;
    bool row;
    Row* r = wrec(self, N.s, &row);
    if (r == nullptr) return nullptr;
    r->members.sensor.*M = x;
    Py_RETURN_NONE;
}

// A constant answer: `return K`.
template <long K>
PyObject* const_i(PyObject*, PyObject*) {
    return PyLong_FromLong(K);
}
inline PyObject* const_one_f(PyObject*, PyObject*) { return PyFloat_FromDouble(1.0); }

}  // namespace dauntless::host::subsystems
