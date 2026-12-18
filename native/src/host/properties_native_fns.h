// native/src/host/properties_native_fns.h -- the property method table's C
// functions (C runtime phase 2 Task 7; properties_native.h has the rules).
//
// The member accessors are templates over a pointer to the typed member
// (dauntless/combat/property_members.h), defined here so method_table.cc's
// expansion of methods/property.def instantiates them; everything they
// share is out of line in properties_native.cc. Each body is the deleted
// Python method's, step for step: the conversion first (float(v), int(v),
// str(v)), then the store; a getter builds a fresh object.
#pragma once

#include <Python.h>

#include <cstdint>
#include <string>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::properties {

namespace cbp = dauntless::combat;
using Members = cbp::PropertyMembers;

// ── Shared (properties_native.cc) ───────────────────────────────────────────

// `self`'s typed members for a read / a write, its record made first when it
// has none (a subclass __init__ that skipped ours); nullptr with an error.
const Members* members_r(PyObject* self);
Members* members_w(PyObject* self);

// float(v) / int(v) / str(v) as Python's builtins: 0, or -1 with the error.
// to_int: an int64 into *out (*big nullptr), or a wide int as a new
// reference in *big.
int to_double(PyObject* v, double* out);
int to_int(PyObject* v, std::int64_t* out, PyObject** big);
int to_utf8(PyObject* v, std::string* out);

// A fresh TGPoint3(x, y, z) / tuple of `n` floats; nullptr with an error.
PyObject* make_point(double x, double y, double z);
PyObject* float_tuple(const double* v, int n);
// isinstance(v, TGPoint3): 1 / 0, -1 with an error.
int is_point(PyObject* v);
// TGPoint3(p.x, p.y, p.z)'s floats (the three reads, then float() of each,
// as the constructor converts): 0, or -1.
int point_attrs(PyObject* p, double xyz[3]);
// PhaserProperty._coerce_color(c): 0, or -1.
int coerce_color(PyObject* c, double out[4]);

// The wide-int members (property_members.h `wide`): a bit each, its value
// held exact in the mapping under (name, ()).
enum Wide : int {
    kWideEmittedType, kWideTargetable, kWideIconNum, kWideIconAboveShip,
    kWideIndicatorIconNum, kWideNumSides, kWideMaxReady, kWideSkinShielding,
    kWideNumAmmoTypes, kWideEngineType, kWideGroups,
    kWideCount
};
// The mapping's held value of `bit` (new reference), or nullptr.
PyObject* wide_value(PyObject* self, int bit);
// Hold `big` (a new reference, stolen) for `bit`, or drop it (nullptr):
// 0, or -1.
int wide_hold(PyObject* self, int bit, PyObject* big);

// Several arguments: no keyword, exactly `n` (TypeError as the deleted
// method's call would raise). 0, or -1.
int check_args(const char* name, Py_ssize_t nargs, PyObject* kwnames, Py_ssize_t n);

// The BC bag names (property.def's NAMED entries): real C methods over the
// catch-all's mapping and key, so their exact value is the answer. A
// kernel-read one refreshes the record. Order = kNamedFields.
enum Named : int {
    kMaxCondition, kDisabledPercentage, kRadius, kRepairComplexity, kCritical,
    kPrimary, kAIString, kAffiliation, kDamageResolution, kDeathExplosionSound,
    kGenus, kMass, kModelFilename, kRotationalInertia, kShipName, kSpecies,
    kStationary, kPowerOutput, kMainBatteryLimit, kBackupBatteryLimit,
    kMainConduitCapacity, kBackupConduitCapacity, kNormalPowerPerSecond,
    kWeaponID, kDumbfire, kMaxAccel, kMaxAngularAccel, kMaxAngularVelocity,
    kMaxSpeed, kMaxRepairPoints, kNumRepairTeams, kBaseSensorRange, kMaxProbes,
    kWeaponSystemType, kSingleFire, kPhaserTextureEnd, kPhaserTextureStart,
    kArcHeightAngleMax, kArcHeightAngleMin, kArcWidthAngleMax,
    kArcWidthAngleMin, kTextureEnd, kTextureStart, kTractorBeamWidth, kNameW,
    kRefCount,
    kNamedCount
};
PyObject* named_store(PyObject* self, int named, PyObject* const* args, Py_ssize_t nargs);
PyObject* named_lookup(PyObject* self, int named, PyObject* const* args, Py_ssize_t nargs);

// ── The member accessors ────────────────────────────────────────────────────

// `float` member: GetX() / SetX(v) (`self._x = float(v)`).
template <double Members::*M>
PyObject* get_f(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    return m == nullptr ? nullptr : PyFloat_FromDouble(m->*M);
}
template <double Members::*M>
PyObject* set_f(PyObject* self, PyObject* v) {
    double d;
    if (to_double(v, &d) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->*M = d;
    Py_RETURN_NONE;
}

// `int` member: GetX() / SetX(v) (`self._x = int(v)`), a wide value held.
template <std::int64_t Members::*M, int W>
PyObject* get_i(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    if (m->wide & (1u << W)) return wide_value(self, W);
    return PyLong_FromLongLong(m->*M);
}
template <std::int64_t Members::*M, int W>
PyObject* set_i(PyObject* self, PyObject* v) {
    std::int64_t x = 0;
    PyObject* big = nullptr;
    if (to_int(v, &x, &big) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) {
        Py_XDECREF(big);
        return nullptr;
    }
    if (wide_hold(self, W, big) < 0) return nullptr;  // took `big`
    m = members_w(self);  // the mapping write ran no Python, but re-read
    if (m == nullptr) return nullptr;
    if (big != nullptr) {
        m->*M = 0;
        m->wide |= 1u << W;
    } else {
        m->*M = x;
        m->wide &= ~(1u << W);
    }
    Py_RETURN_NONE;
}

// `str` member: GetX() / SetX(v) (`self._x = str(v)`).
template <std::string Members::*M>
PyObject* get_s(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    const std::string& s = m->*M;
    return PyUnicode_FromStringAndSize(s.data(), static_cast<Py_ssize_t>(s.size()));
}
template <std::string Members::*M>
PyObject* set_s(PyObject* self, PyObject* v) {
    std::string s;
    if (to_utf8(v, &s) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    m->*M = std::move(s);
    Py_RETURN_NONE;
}

// A point member always set: a fresh TGPoint3 copy; SetX(v) copies v only
// when it is a TGPoint3 (WeaponProperty.SetDirection / SetRight / SetUp).
template <cbp::Point3 Members::*M>
PyObject* get_p(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    const cbp::Point3& p = m->*M;
    return make_point(p.x, p.y, p.z);
}
template <cbp::Point3 Members::*M>
PyObject* set_p(PyObject* self, PyObject* v) {
    const int ok = is_point(v);
    if (ok < 0) return nullptr;
    if (ok) {
        double xyz[3];
        if (point_attrs(v, xyz) < 0) return nullptr;
        Members* m = members_w(self);
        if (m == nullptr) return nullptr;
        m->*M = cbp::Point3{xyz[0], xyz[1], xyz[2]};
    }
    Py_RETURN_NONE;
}

// A point member None until set: None or a fresh TGPoint3.
template <cbp::OptPoint Members::*M>
PyObject* get_op(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    if (m == nullptr) return nullptr;
    const cbp::OptPoint& p = m->*M;
    if (!p.set) Py_RETURN_NONE;
    return make_point(p.x, p.y, p.z);
}

// A float pair: GetX() -> (a, b); SetX(a, b). `kTogether`: both converted
// before the store (`self._x = (float(a), float(b))`), else each stored as
// it converts (`self._lo = float(lo); self._hi = float(hi)`).
template <double (Members::*M)[2], bool kTogether>
PyObject* get_pair(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    return m == nullptr ? nullptr : float_tuple(m->*M, 2);
}
template <double (Members::*M)[2], bool kTogether>
PyObject* set_pair(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                   PyObject* kwnames) {
    if (check_args("setter", nargs, kwnames, 2) < 0) return nullptr;
    double a, b;
    if (to_double(args[0], &a) < 0) return nullptr;
    if (!kTogether) {
        Members* m = members_w(self);
        if (m == nullptr) return nullptr;
        (m->*M)[0] = a;
    }
    if (to_double(args[1], &b) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    (m->*M)[0] = a;
    (m->*M)[1] = b;
    Py_RETURN_NONE;
}

// An RGBA colour as a tuple of four floats (PhaserProperty's layers):
// SetX(c) coerces (_coerce_color), GetX() returns the tuple.
template <double (Members::*M)[4]>
PyObject* get_rgba(PyObject* self, PyObject*) {
    const Members* m = members_r(self);
    return m == nullptr ? nullptr : float_tuple(m->*M, 4);
}
template <double (Members::*M)[4]>
PyObject* set_rgba(PyObject* self, PyObject* c) {
    double v[4];
    if (coerce_color(c, v) < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    for (int i = 0; i < 4; ++i) (m->*M)[i] = v[i];
    Py_RETURN_NONE;
}

// A per-face float (ShieldProperty): GetX(face) is `self._x[int(face)]`,
// SetX(face, value) `f = int(face); v = float(value); self._x[f] = v` --
// a Python list of six: a negative face counts from the end, any other
// out-of-range one raises IndexError.
int face_index(PyObject* face, bool assign, Py_ssize_t* out);
template <double (Members::*M)[6]>
PyObject* get_face(PyObject* self, PyObject* face) {
    Py_ssize_t i;
    if (face_index(face, false, &i) < 0) return nullptr;
    const Members* m = members_r(self);
    return m == nullptr ? nullptr : PyFloat_FromDouble((m->*M)[i]);
}
template <double (Members::*M)[6]>
PyObject* set_face(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                   PyObject* kwnames) {
    if (check_args("setter", nargs, kwnames, 2) < 0) return nullptr;
    // f = int(face); v = float(value); self._x[f] = v
    PyObject* f = PyNumber_Long(args[0]);
    if (f == nullptr) return nullptr;
    double v;
    if (to_double(args[1], &v) < 0) {
        Py_DECREF(f);
        return nullptr;
    }
    Py_ssize_t i;
    const int rc = face_index(f, true, &i);
    Py_DECREF(f);
    if (rc < 0) return nullptr;
    Members* m = members_w(self);
    if (m == nullptr) return nullptr;
    (m->*M)[i] = v;
    Py_RETURN_NONE;
}

// A BC bag name: SetX(*args) / GetX(*args) over the catch-all's mapping.
template <int N>
PyObject* named_set(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0) {
        PyErr_SetString(PyExc_TypeError, "setter() got an unexpected keyword argument");
        return nullptr;
    }
    return named_store(self, N, args, nargs);
}
template <int N>
PyObject* named_get(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                    PyObject* kwnames) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) != 0) {
        PyErr_SetString(PyExc_TypeError, "getter() got an unexpected keyword argument");
        return nullptr;
    }
    return named_lookup(self, N, args, nargs);
}

// ── The bodies of their own ─────────────────────────────────────────────────
// TGModelProperty
PyObject* get_name(PyObject* self, PyObject*);
PyObject* set_name(PyObject* self, PyObject* v);
PyObject* set_position(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw);
PyObject* get_position(PyObject* self, PyObject*);
PyObject* set_physical_parent(PyObject* self, PyObject* v);
PyObject* get_physical_parent(PyObject* self, PyObject*);
// PositionOrientationProperty
PyObject* po_set_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kw);
// BlinkingLightProperty
PyObject* bl_set_color(PyObject* self, PyObject* c);
PyObject* bl_get_color(PyObject* self, PyObject*);
PyObject* bl_set_texture_name(PyObject* self, PyObject* v);
PyObject* bl_get_texture_name(PyObject* self, PyObject*);
// WeaponProperty
PyObject* w_set_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kw);
PyObject* w_set_groups(PyObject* self, PyObject* v);
PyObject* w_get_groups(PyObject* self, PyObject*);
// ShieldProperty
PyObject* sh_set_glow_color(PyObject* self, PyObject* c);
PyObject* sh_get_glow_color(PyObject* self, PyObject*);
// WeaponSystemProperty / TorpedoSystemProperty
PyObject* ws_set_aimed_weapon(PyObject* self, PyObject* v);
PyObject* ws_get_aimed_weapon(PyObject* self, PyObject*);
PyObject* ws_set_torpedo_script(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                PyObject* kw);
PyObject* ws_get_torpedo_script(PyObject* self, PyObject* slot);
PyObject* ws_set_firing_chain_string(PyObject* self, PyObject* v);
PyObject* ws_get_firing_chain_string(PyObject* self, PyObject*);
PyObject* ws_get_firing_chains(PyObject* self, PyObject*);
PyObject* ts_set_max_torpedoes(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kw);
PyObject* ts_get_max_torpedoes(PyObject* self, PyObject* slot);
// ImpulseEngineProperty
PyObject* ie_set_engine_sound(PyObject* self, PyObject* v);
PyObject* ie_get_engine_sound(PyObject* self, PyObject*);

}  // namespace dauntless::host::properties
