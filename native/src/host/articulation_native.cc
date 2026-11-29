// native/src/host/articulation_native.cc -- see articulation_native.h.
//
// Every body is the deleted Python it replaces (engine/appc/part_pose.py,
// articulated_part.py, articulation.py, physical_parents.py and
// part_severance.py's attribution), operand for operand: this file is on
// DAUNTLESS_HOST_EXACT_FP_SOURCES (no contraction), Python's min / max are
// py_min / py_max, libm's sin and cos are called alone (py_math.h), and
// every Python `_sum` is a left-to-right loop from 0.0.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#define PY_SSIZE_T_CLEAN
#include "articulation_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "death_native.h"
#include "dev_log.h"
#include "method_table.h"

#include "mesh_queries.h"
#include "native_base.h"
#include "objects_native.h"
#include "part_slots.h"
#include "properties_native_fns.h"
#include "store_offmain.h"  // THE main-thread test
#include "instance_id_type.h"

#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/py_math.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <new>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::host::articulation {
namespace {

namespace cb = dauntless::combat;
namespace ca = dauntless::combat::articulation;
using cb::py_max;
using cb::py_min;

constexpr int kStates = cb::kArtStates;
const char* const kStateNames[kStates] = {"cruise", "yellow", "red", "warp"};
constexpr double kDegToRad = 3.14159265358979323846 / 180.0;  // math.radians
constexpr double kRadToDeg = 180.0 / 3.14159265358979323846;  // math.degrees
constexpr double kAttributionMargin = 5.0;  // part_severance.ATTRIBUTION_MARGIN

using M3 = std::array<std::array<double, 3>, 3>;
using V3 = std::array<double, 3>;
struct Pose {
    M3 R{{{1.0, 0.0, 0.0}, {0.0, 1.0, 0.0}, {0.0, 0.0, 1.0}}};
    V3 t{0.0, 0.0, 0.0};
};
const Pose kIdentity{};

// What the deleted Python raised mid-math (its exception, our message).
enum class Raise { none, domain, zerodiv, overflow };

void set_raise(Raise r) {
    switch (r) {
        case Raise::domain: PyErr_SetString(PyExc_ValueError, "math domain error"); break;
        case Raise::zerodiv: PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero"); break;
        case Raise::overflow: PyErr_SetString(PyExc_OverflowError, "(34, 'Result too large')"); break;
        case Raise::none: break;
    }
}

// ── Conversions ─────────────────────────────────────────────────────────────

cb::RigPose to_rig(const Pose& p) {
    cb::RigPose r;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) r.r[3 * i + j] = p.R[i][j];
    for (int i = 0; i < 3; ++i) r.t[i] = p.t[i];
    return r;
}

Pose from_rig(const cb::RigPose& r) {
    Pose p;
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) p.R[i][j] = r.r[3 * i + j];
    for (int i = 0; i < 3; ++i) p.t[i] = r.t[i];
    return p;
}

// float(v): Python's builtin (a string is parsed). 0, or -1.
int to_float(PyObject* v, double* out) {
    PyObject* f = PyNumber_Float(v);
    if (f == nullptr) return -1;
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return 0;
}

// An element a Python arithmetic reads (`x[i]`): its float value. 0, -1.
int item_float(PyObject* seq, Py_ssize_t i, double* out) {
    PyObject* item = PySequence_GetItem(seq, i);
    if (item == nullptr) return -1;
    const double v = PyFloat_AsDouble(item);
    Py_DECREF(item);
    if (v == -1.0 && PyErr_Occurred()) return -1;
    *out = v;
    return 0;
}

int read_v3(PyObject* o, V3* out) {
    for (int i = 0; i < 3; ++i)
        if (item_float(o, i, &(*out)[i]) < 0) return -1;
    return 0;
}

// `R, t = pose`, R[i][j], t[i]: 0, or -1 (TypeError / ValueError /
// IndexError as the unpack and the indexing raise).
int read_pose(PyObject* pose, Pose* out) {
    PyObject* fast = PySequence_Fast(pose, "cannot unpack non-iterable pose");
    if (fast == nullptr) return -1;
    if (PySequence_Fast_GET_SIZE(fast) != 2) {
        PyErr_Format(PyExc_ValueError, "a pose is (R, t), not %zd values",
                     PySequence_Fast_GET_SIZE(fast));
        Py_DECREF(fast);
        return -1;
    }
    PyObject* R = PySequence_Fast_GET_ITEM(fast, 0);
    PyObject* t = PySequence_Fast_GET_ITEM(fast, 1);
    int rc = 0;
    for (int i = 0; i < 3 && rc == 0; ++i) {
        PyObject* row = PySequence_GetItem(R, i);
        if (row == nullptr) {
            rc = -1;
            break;
        }
        for (int j = 0; j < 3 && rc == 0; ++j) rc = item_float(row, j, &out->R[i][j]);
        Py_DECREF(row);
    }
    if (rc == 0) rc = read_v3(t, &out->t);
    Py_DECREF(fast);
    return rc;
}

PyObject* make_v3(const V3& v) { return Py_BuildValue("(ddd)", v[0], v[1], v[2]); }

PyObject* make_m3(const M3& R) {
    return Py_BuildValue("((ddd)(ddd)(ddd))", R[0][0], R[0][1], R[0][2], R[1][0], R[1][1], R[1][2],
                         R[2][0], R[2][1], R[2][2]);
}

PyObject* make_pose(const Pose& p) {
    return Py_BuildValue("((ddd)(ddd)(ddd))(ddd)", p.R[0][0], p.R[0][1], p.R[0][2], p.R[1][0],
                         p.R[1][1], p.R[1][2], p.R[2][0], p.R[2][1], p.R[2][2], p.t[0], p.t[1],
                         p.t[2]);
}

// UTF-8 of a str; nullopt (no error) for anything else.
std::optional<std::string> utf8_of(PyObject* o) {
    if (o == nullptr || !PyUnicode_Check(o)) return std::nullopt;
    Py_ssize_t n = 0;
    const char* s = PyUnicode_AsUTF8AndSize(o, &n);
    if (s == nullptr) {
        PyErr_Clear();
        return std::nullopt;
    }
    return std::string(s, static_cast<size_t>(n));
}

PyObject* str_of(const std::string& s) {
    return PyUnicode_FromStringAndSize(s.data(), static_cast<Py_ssize_t>(s.size()));
}

// str(o).lower(): Python's, as the deleted bodies keyed every leaf.
// 0, or -1.
int lower_of(PyObject* o, std::string* out) {
    PyObject* s = PyObject_Str(o);
    if (s == nullptr) return -1;
    PyObject* l = PyObject_CallMethod(s, "lower", nullptr);
    Py_DECREF(s);
    if (l == nullptr) return -1;
    const auto u = utf8_of(l);
    Py_DECREF(l);
    if (!u) {
        PyErr_SetString(PyExc_TypeError, "str.lower() gave no str");
        return -1;
    }
    *out = *u;
    return 0;
}

// The articulation state index of `state` (one of STATES), else -1. No
// error set.
int state_index(PyObject* state) {
    const auto s = utf8_of(state);
    if (!s) return -1;
    for (int i = 0; i < kStates; ++i)
        if (*s == kStateNames[i]) return i;
    return -1;
}

PyObject* states_tuple() {
    return Py_BuildValue("(ssss)", kStateNames[0], kStateNames[1], kStateNames[2],
                         kStateNames[3]);
}

// `if state not in STATES: raise ValueError(...)`: the index, or -1 with
// the ValueError (a non-str compares unequal to every name).
int require_state(PyObject* state) {
    const int i = state_index(state);
    if (i >= 0) return i;
    PyObject* st = states_tuple();
    if (st == nullptr) return -1;
    PyErr_Format(PyExc_ValueError, "unknown articulation state %R; expected one of %R", state, st);
    Py_DECREF(st);
    return -1;
}

// A module attribute, called: a NEW reference, or nullptr.
PyObject* call_module(const char* module, const char* fn, PyObject* const* args, size_t n) {
    PyObject* m = PyImport_ImportModule(module);
    if (m == nullptr) return nullptr;
    PyObject* f = PyObject_GetAttrString(m, fn);
    Py_DECREF(m);
    if (f == nullptr) return nullptr;
    PyObject* r = PyObject_Vectorcall(f, args, n, nullptr);
    Py_DECREF(f);
    return r;
}


// The part state's bump and leaf bookkeeping are C (part_slots.h; T20
// slice 20-I3a): no longer native_combat.bump_part_gen / _art_leaf_written
// by name.
int bump_part_gen() { return part_slots::bump_c(); }

// THE MAIN-THREAD RULE for a write that is no object's (the store, the dev
// override, the attribution table): RuntimeError "<door>: ..." off it.
int main_only_door(const char* door) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main == 1) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: articulation's state is written on the main thread only "
                 "(the main thread); nothing was written",
                 door);
    return -1;
}

// ── THE POSE MATH (part_pose.py) ────────────────────────────────────────────

// part_pose._mat_mul: each entry _sum(a[i][k] * b[k][j] for k).
M3 mat_mul(const M3& a, const M3& b) {
    M3 out{};
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) {
            double total = 0.0;
            for (int k = 0; k < 3; ++k) total = total + a[i][k] * b[k][j];
            out[i][j] = total;
        }
    return out;
}

// part_pose._mat_vec
V3 mat_vec(const M3& m, const V3& v) {
    V3 out{};
    for (int i = 0; i < 3; ++i) out[i] = m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2];
    return out;
}

M3 transpose(const M3& m) {
    M3 out{};
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j) out[i][j] = m[j][i];
    return out;
}

// math.cos / math.sin: ValueError for an infinity (a NaN result from a
// non-NaN argument).
double m_cos(double x, Raise* r) {
    const double v = cb::py_cos(x);
    if (std::isnan(v) && !std::isnan(x)) *r = Raise::domain;
    return v;
}
double m_sin(double x, Raise* r) {
    const double v = cb::py_sin(x);
    if (std::isnan(v) && !std::isnan(x)) *r = Raise::domain;
    return v;
}
// math.sqrt: ValueError below zero.
double m_sqrt(double x, Raise* r) {
    if (x < 0.0) *r = Raise::domain;
    return std::sqrt(x);
}
// Python float division.
double m_div(double a, double b, Raise* r) {
    if (b == 0.0) {
        *r = Raise::zerodiv;
        return 0.0;
    }
    return a / b;
}

// part_pose.euler_to_matrix: R = Rz(rz) . Ry(ry) . Rx(rx), degrees.
M3 euler_to_matrix(double rx, double ry, double rz, Raise* r) {
    const double x = rx * kDegToRad, y = ry * kDegToRad, z = rz * kDegToRad;
    const double cx = m_cos(x, r), sx = m_sin(x, r), cy = m_cos(y, r), sy = m_sin(y, r),
                 cz = m_cos(z, r), sz = m_sin(z, r);
    const M3 Rx{{{1.0, 0.0, 0.0}, {0.0, cx, -sx}, {0.0, sx, cx}}};
    const M3 Ry{{{cy, 0.0, sy}, {0.0, 1.0, 0.0}, {-sy, 0.0, cy}}};
    const M3 Rz{{{cz, -sz, 0.0}, {sz, cz, 0.0}, {0.0, 0.0, 1.0}}};
    return mat_mul(Rz, mat_mul(Ry, Rx));
}

// part_pose.matrix_to_euler (degrees).
V3 matrix_to_euler(const M3& R) {
    double sy = -R[2][0];
    sy = py_max(-1.0, py_min(1.0, sy));
    const double ry = std::asin(sy);
    double rx, rz;
    if (std::fabs(sy) < 1.0 - 1e-12) {
        rx = std::atan2(R[2][1], R[2][2]);
        rz = std::atan2(R[1][0], R[0][0]);
    } else {
        rx = 0.0;
        rz = std::atan2(-R[0][1], R[1][1]);
    }
    return V3{rx * kRadToDeg, ry * kRadToDeg, rz * kRadToDeg};
}

Pose pose_from6(const double p6[6], Raise* r) {
    Pose p;
    p.R = euler_to_matrix(p6[3], p6[4], p6[5], r);
    p.t = V3{p6[0], p6[1], p6[2]};
    return p;
}

void pose_to6(const Pose& p, double out[6]) {
    const V3 e = matrix_to_euler(p.R);
    out[0] = p.t[0];
    out[1] = p.t[1];
    out[2] = p.t[2];
    out[3] = e[0];
    out[4] = e[1];
    out[5] = e[2];
}

V3 pose_apply(const Pose& p, const V3& x) {
    const V3 rv = mat_vec(p.R, x);
    return V3{rv[0] + p.t[0], rv[1] + p.t[1], rv[2] + p.t[2]};
}

V3 inverse_apply(const Pose& p, const V3& x) {
    return mat_vec(transpose(p.R), V3{x[0] - p.t[0], x[1] - p.t[1], x[2] - p.t[2]});
}

bool is_identity(const Pose& p, double eps) {
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            if (!(std::fabs(p.R[i][j] - kIdentity.R[i][j]) <= eps)) return false;
    for (int i = 0; i < 3; ++i)
        if (!(std::fabs(p.t[i]) <= eps)) return false;
    return true;
}

// part_pose._axis_angle_matrix
M3 axis_angle_matrix(const V3& axis, double degrees, Raise* r) {
    double ss = 0.0;
    for (int i = 0; i < 3; ++i) ss = ss + axis[i] * axis[i];
    const double n = m_sqrt(ss, r);
    if (n <= 0.0) return kIdentity.R;
    const double x = m_div(axis[0], n, r), y = m_div(axis[1], n, r), z = m_div(axis[2], n, r);
    const double th = degrees * kDegToRad;
    const double c = m_cos(th, r), s = m_sin(th, r), C = 1.0 - m_cos(th, r);
    return M3{{{c + x * x * C, x * y * C - z * s, x * z * C + y * s},
               {y * x * C + z * s, c + y * y * C, y * z * C - x * s},
               {z * x * C - y * s, z * y * C + x * s, c + z * z * C}}};
}

// part_pose.hinge_pose: rotation about the line through `pivot` along
// `axis`. R = rot(axis, degrees), t = pivot - R.pivot.
Pose hinge_pose(const V3& pivot, const V3& axis, double degrees, Raise* r) {
    Pose p;
    p.R = axis_angle_matrix(axis, degrees, r);
    const V3 rp = mat_vec(p.R, pivot);
    p.t = V3{pivot[0] - rp[0], pivot[1] - rp[1], pivot[2] - rp[2]};
    return p;
}

// ── THE TEMPLATE (articulated_part.ArticulatedPartProperty) ─────────────────

struct PartRecord {
    std::string name;
    V3 pivot{0.0, 0.0, 0.0};
    V3 axis{0.0, 1.0, 0.0};  // ship-forward
    bool angle_set[kStates] = {};
    double angle[kStates] = {};
    bool detach_set = false;
    double detach = 0.0;
    bool anchor_set = false;
    V3 anchor{0.0, 0.0, 0.0};
    double transition = 2.0;
    bool pose_set[kStates] = {};
    double pose6[kStates][6] = {};
};

struct PartObject {
    PyObject_HEAD
    PartRecord* rec;
};

PyTypeObject g_part_type{PyVarObject_HEAD_INIT(nullptr, 0)};

bool is_part(PyObject* o) { return o != nullptr && PyObject_TypeCheck(o, &g_part_type); }

PartRecord* rec_of(PyObject* self) {
    if (!is_part(self)) {
        PyErr_Format(PyExc_TypeError, "an ArticulatedPartProperty method of a %.200s",
                     Py_TYPE(self)->tp_name);
        return nullptr;
    }
    return reinterpret_cast<PartObject*>(self)->rec;
}

// The template's record for a write: THE MAIN-THREAD RULE first.
PartRecord* wrec_of(PyObject* self, const char* method) {
    PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    if (objects::main_only(self, method) < 0) return nullptr;
    return r;
}

bool any_angle(const PartRecord& r) {
    for (bool b : r.angle_set)
        if (b) return true;
    return false;
}

// ArticulatedPartProperty.anchor: the swing centre, or none (a legacy hinge
// with no explicit anchor anchors at its pivot).
std::optional<V3> anchor_of(const PartRecord& r) {
    if (r.anchor_set) return r.anchor;
    if (any_angle(r)) return r.pivot;
    return std::nullopt;
}

// ArticulatedPartProperty.pose_for(state index): the NIF pose (identity)
// when unset.
Pose pose_for_state(const PartRecord& r, int s, Raise* raise) {
    if (s < 0) return kIdentity;
    if (r.pose_set[s]) return pose_from6(r.pose6[s], raise);
    if (r.angle_set[s]) return hinge_pose(r.pivot, r.axis, r.angle[s], raise);
    return kIdentity;
}

// articulation._swing_spreads: (largest pairwise rotation angle, largest
// pairwise ANCHOR travel) among IDENTITY and the authored poses.
std::pair<double, double> swing_spreads(const PartRecord& r, Raise* raise) {
    const V3 a = anchor_of(r).value_or(V3{0.0, 0.0, 0.0});
    std::vector<Pose> poses{kIdentity};
    for (int s = 0; s < kStates; ++s)
        if (r.pose_set[s] || r.angle_set[s]) poses.push_back(pose_for_state(r, s, raise));
    std::vector<cb::RigPose> rp;
    std::vector<cb::Vec3> ends;
    for (const Pose& p : poses) {
        rp.push_back(to_rig(p));
        const V3 e = pose_apply(p, a);
        ends.push_back(cb::Vec3{e[0], e[1], e[2]});
    }
    double rot = 0.0, trans = 0.0;
    bool raised = false;
    for (size_t i = 0; i < poses.size(); ++i)
        for (size_t j = i + 1; j < poses.size(); ++j) {
            rot = py_max(rot, ca::rot_angle(rp[i], rp[j]));
            trans = py_max(trans, ca::dist(ends[i], ends[j], raised));
        }
    if (raised && *raise == Raise::none) *raise = Raise::overflow;
    return {rot, trans};
}

// One part of a rig by value (the deleted native_combat._rig_entry).
bool rig_part(const PartRecord& r, cb::RigPart* out) {
    Raise raise = Raise::none;
    out->name = r.name;
    const auto a = anchor_of(r);
    out->has_anchor = a.has_value();
    if (a) out->anchor = cb::Vec3{(*a)[0], (*a)[1], (*a)[2]};
    out->transition_seconds = r.transition;
    for (int s = 0; s < kStates; ++s) out->poses[s] = to_rig(pose_for_state(r, s, &raise));
    const auto sp = swing_spreads(r, &raise);
    out->rot_spread = sp.first;
    out->trans_spread = sp.second;
    return raise == Raise::none;
}

// ── THE RIG STORE ───────────────────────────────────────────────────────────

struct StoreEntry {
    std::string leaf;
    std::vector<PyObject*> parts;  // strong
};
std::vector<StoreEntry>* g_store = new std::vector<StoreEntry>();  // never destroyed
std::uint64_t g_generation = 0;

StoreEntry* store_find(const std::string& leaf) {
    for (StoreEntry& e : *g_store)
        if (e.leaf == leaf) return &e;
    return nullptr;
}

const std::vector<PyObject*>* parts_of(const std::string& leaf) {
    const StoreEntry* e = store_find(leaf);
    return e ? &e->parts : nullptr;
}

// The leaf's rig, as the store holds it now (none: a removed leaf), to the
// mirror. A rig whose math raises is logged once and marked
// unrepresentable (the step refuses its ships). 0, or -1.
int push_leaf(const std::string& leaf) {
    cb::Rig rig;
    const auto* parts = parts_of(leaf);
    bool ok = true;
    if (parts != nullptr)
        for (PyObject* p : *parts) {
            cb::RigPart part;
            if (!rig_part(*reinterpret_cast<PartObject*>(p)->rec, &part)) {
                ok = false;
                break;
            }
            rig.push_back(std::move(part));
        }
    if (!ok) {
        PyObject* key = Py_BuildValue("(ss)", "rig", leaf.c_str());
        PyObject* msg = PyUnicode_FromFormat(
            "articulation: the rig of leaf '%s' cannot be pushed (its pose math "
            "raises); its ships are refused (they hold their pose)",
            leaf.c_str());
        int rc = -1;
        if (key != nullptr && msg != nullptr) {
            rc = dauntless::host::dev_log::log_once(key, msg);
        }
        Py_XDECREF(key);
        Py_XDECREF(msg);
        cb::mirror().set_rig_unrepresentable(leaf);
        return rc;
    }
    cb::mirror().set_rig(leaf, std::move(rig));
    return 0;
}

void store_set(const std::string& leaf, std::vector<PyObject*> parts) {
    StoreEntry* e = store_find(leaf);
    if (e == nullptr) {
        g_store->push_back(StoreEntry{leaf, std::move(parts)});
        return;
    }
    for (PyObject* p : e->parts) Py_DECREF(p);
    e->parts = std::move(parts);
}

// Every leaf out of the store; each pushed as none. 0, or -1.
int store_clear() {
    std::vector<StoreEntry> old;
    old.swap(*g_store);
    int rc = 0;
    for (StoreEntry& e : old) {
        if (rc == 0) rc = push_leaf(e.leaf);
        for (PyObject* p : e.parts) Py_DECREF(p);
    }
    return rc;
}

// `parts` (any iterable of templates) as a vector of new references; the
// non-templates refused (TypeError). 0, or -1.
int parts_vector(PyObject* parts, std::vector<PyObject*>* out) {
    PyObject* fast = PySequence_Fast(parts, "a rig is an iterable of ArticulatedPartProperty");
    if (fast == nullptr) return -1;
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(fast);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* p = PySequence_Fast_GET_ITEM(fast, i);
        if (!is_part(p)) {
            for (PyObject* q : *out) Py_DECREF(q);
            out->clear();
            PyErr_Format(PyExc_TypeError, "a rig part must be an ArticulatedPartProperty, not %.200s",
                         Py_TYPE(p)->tp_name);
            Py_DECREF(fast);
            return -1;
        }
        Py_INCREF(p);
        out->push_back(p);
    }
    Py_DECREF(fast);
    return 0;
}

// A pose-shaping setter ran on `part`: re-push every leaf whose snapshot
// holds it (the deleted _repush_holding).
int repush_holding(PyObject* part) {
    std::vector<std::string> leaves;
    for (const StoreEntry& e : *g_store)
        for (PyObject* p : e.parts)
            if (p == part) {
                leaves.push_back(e.leaf);
                break;
            }
    for (const std::string& leaf : leaves)
        if (push_leaf(leaf) < 0) return -1;
    return 0;
}

PyObject* parts_tuple(const std::vector<PyObject*>* parts) {
    const Py_ssize_t n = parts ? static_cast<Py_ssize_t>(parts->size()) : 0;
    PyObject* t = PyTuple_New(n);
    if (t == nullptr) return nullptr;
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* p = (*parts)[static_cast<size_t>(i)];
        Py_INCREF(p);
        PyTuple_SET_ITEM(t, i, p);
    }
    return t;
}

// ── THE DEV OVERRIDE ────────────────────────────────────────────────────────

int g_dev_override = -1;  // a state index, -1: follow the state rule

void push_dev_override() {
    cb::mirror().set_global_i(cb::Global::art_dev_override, g_dev_override);
}

// ── THE SHIP'S RECORD ───────────────────────────────────────────────────────

// Routed by TYPE (Ruling CPA-17 OD-A1; objects::is_object_class, the real
// type): an ObjectClass's leaf and pose state are its record's members,
// whether it has a row, a parked record or no record yet (a subclass whose
// __init__ never reached ObjectClass's: a read answers the defaults, leaf
// None and no poses; a write makes the parked record). No attribute holds
// them and none is asked.
//
// An object that is no ObjectClass (a test double, a prop) has no record
// and no Python path (rulings T14-1, CPA-17 OD-A2): RuntimeError "<entry>:
// no native record (<type>)". A write checks the thread first.
int no_record(PyObject* o, const char* entry) {
    PyErr_Format(PyExc_RuntimeError, "%s: no native record (%.200s)", entry, Py_TYPE(o)->tp_name);
    return -1;
}

// A WRITE's door for its ship argument, whatever it is: THE MAIN-THREAD
// RULE first (the thread's refusal off the main thread, for an ObjectClass
// too, before its type is looked at, an argument validated or the ship
// script asked), then 0 for an ObjectClass, else -1 "no native record".
int ship_for_write(PyObject* ship, const char* entry) {
    if (main_only_door(entry) < 0) return -1;
    if (objects::is_object_class(ship)) return 0;
    return no_record(ship, entry);
}

// `ship`'s record for a read: 0 with *out (nullptr: no record yet, the
// defaults), or -1 with the error (no ObjectClass). No Python is run. The
// record is a row of a vector that moves when a row is added: never held
// across a call that can run Python.
int srec(PyObject* ship, const char* entry, const cb::ObjectRow** out) {
    *out = nullptr;
    if (!objects::is_object_class(ship)) return no_record(ship, entry);
    *out = objects::record_of(ship);
    return 0;
}

// Write the ship's leaf (None: not resolved), then the bridge's
// bookkeeping, for the entry `entry` (its refusals' name). 0, or -1. The
// thread is checked first (the leaf write is a write), then an object that
// is no ObjectClass refused, then the leaf's type.
int write_leaf(PyObject* ship, PyObject* leaf, const char* entry) {
    if (ship_for_write(ship, entry) < 0) return -1;
    std::string as_written, lower;
    const bool set = leaf != Py_None;
    if (set) {
        const auto u = utf8_of(leaf);
        if (!u) {
            PyErr_Format(PyExc_TypeError, "a hardpoint leaf is a str or None, not %.200s",
                         Py_TYPE(leaf)->tp_name);
            return -1;
        }
        as_written = *u;
        if (lower_of(leaf, &lower) < 0) return -1;
    }
    bool row = false;
    cb::ObjectRow* r = objects::record_for_write(ship, entry, &row);
    if (r == nullptr) return PyErr_Occurred() ? -1 : 0;
    r->members.art_leaf_set = set;
    r->members.art_leaf = as_written;
    r->members.art_leaf_lower = lower;
    if (row) cb::mirror().set_art_leaf(native_base::handle_of(ship), set ? &lower : nullptr);
    return part_slots::leaf_written_c(ship);
}

// The leaf as written, a NEW reference (None: not resolved), or nullptr
// (no ObjectClass: refused under the entry's own name).
PyObject* cached_leaf(PyObject* ship, const char* entry) {
    const cb::ObjectRow* r;
    if (srec(ship, entry, &r) < 0) return nullptr;
    if (r == nullptr || !r->members.art_leaf_set) Py_RETURN_NONE;
    return str_of(r->members.art_leaf);
}

// articulation.leaf_for: the ship's leaf, resolved once and kept ("" for a
// ship whose script cannot be resolved: that keeps too). A NEW reference.
// `entry` is the entry asking (its refusals' name). A leaf not resolved yet
// is resolved and WRITTEN, so THE MAIN-THREAD RULE is checked before the
// ship script is asked; a leaf already kept is a read and answers anywhere.
PyObject* leaf_for(PyObject* ship, const char* entry) {
    PyObject* cached = cached_leaf(ship, entry);
    if (cached == nullptr) return nullptr;
    if (cached != Py_None) return cached;
    Py_DECREF(cached);
    if (main_only_door(entry) < 0) return nullptr;
    // The ship script's GetShipStats (SDK script code), any error "": the
    // script name is ObjectClass's C GetScript (method_table.h THE RULE;
    // Ruling OVR-1: a patch or override of it is seen by Python callers
    // only), handed to override_routing.hardpoint_leaf_for_script; an
    // object no App class of whose declares GetScript (a test double) goes
    // through override_routing.hardpoint_leaf_for_ship, which asks it.
    PyObject* got = nullptr;
    if (const method_table::Entry* e = method_table::resolve_fixed(ship, "GetScript")) {
        PyObject* script = method_table::call_fixed0(*e, ship);
        if (script != nullptr) {
            got = call_module("engine.appc.override_routing", "hardpoint_leaf_for_script",
                              &script, 1);
            Py_DECREF(script);
        }
    } else {
        got = call_module("engine.appc.override_routing", "hardpoint_leaf_for_ship", &ship, 1);
    }
    PyObject* leaf = nullptr;
    if (got == nullptr) {
        PyErr_Clear();
    } else {
        const int truth = PyObject_IsTrue(got);
        if (truth < 0) PyErr_Clear();
        if (truth > 0) {
            leaf = PyObject_Str(got);
            if (leaf == nullptr) PyErr_Clear();
        }
        Py_DECREF(got);
    }
    if (leaf == nullptr) leaf = PyUnicode_FromString("");
    if (leaf == nullptr) return nullptr;
    PyObject* low = PyObject_CallMethod(leaf, "lower", nullptr);
    Py_DECREF(leaf);
    if (low == nullptr) return nullptr;
    if (write_leaf(ship, low, entry) < 0) {
        Py_DECREF(low);
        return nullptr;
    }
    return low;
}

// leaf_for as a lowercased string: 0, or -1.
int leaf_for_str(PyObject* ship, std::string* out, const char* entry) {
    PyObject* l = leaf_for(ship, entry);
    if (l == nullptr) return -1;
    const int rc = lower_of(l, out);
    Py_DECREF(l);
    return rc;
}

int read_pose_map(PyObject* mapping, std::vector<std::pair<std::string, Pose>>* out);
int read_transition_map(PyObject* mapping, std::vector<cb::ArtTransition>* out);

// A ship's pose state for a read: its record's, or the defaults (`own`,
// nothing set) for an ObjectClass with no record yet. `s` points into the
// record: read it before anything that can run Python, and view again
// after.
struct StateView {
    cb::ArtShipState own;
    const cb::ArtShipState* s = nullptr;
};

int view_state(PyObject* ship, StateView* v, const char* entry) {
    const cb::ObjectRow* r;
    if (srec(ship, entry, &r) < 0) return -1;
    v->s = r != nullptr ? &r->art : &v->own;
    return 0;
}

const cb::RigPose* find_pose(const cb::ArtShipState& s, const std::string& name) {
    for (const cb::ArtPoseEntry& e : s.poses)
        if (e.name == name) return &e.pose;
    return nullptr;
}

// The rig's part names for `leaf` (the store's, in rig order).
std::vector<std::string> rig_names(const std::string& leaf) {
    std::vector<std::string> out;
    if (const auto* parts = parts_of(leaf))
        for (PyObject* p : *parts) out.push_back(reinterpret_cast<PartObject*>(p)->rec->name);
    return out;
}

// articulation.posed_part_names: the rig's parts in rig order, then every
// other posed name, sorted, for the entry `entry`. 0, or -1.
int posed_names(PyObject* ship, std::vector<std::string>* out, const char* entry) {
    std::string leaf;
    if (leaf_for_str(ship, &leaf, entry) < 0) return -1;
    *out = rig_names(leaf);
    StateView v;
    if (view_state(ship, &v, entry) < 0) return -1;
    const cb::ArtShipState* s = v.s;
    if (s == nullptr || !s->poses_set || s->poses.empty()) return 0;
    std::vector<std::string> extra;
    for (const cb::ArtPoseEntry& e : s->poses)
        if (std::find(out->begin(), out->end(), e.name) == out->end()) extra.push_back(e.name);
    std::sort(extra.begin(), extra.end());
    for (std::string& n : extra) out->push_back(std::move(n));
    return 0;
}

// articulation._part_name: a str as is, else part.GetName() (a template's
// record; another object asked by attribute). 0, or -1.
int part_name(PyObject* part, std::string* out) {
    if (const auto u = utf8_of(part)) {
        *out = *u;
        return 0;
    }
    if (is_part(part)) {
        *out = reinterpret_cast<PartObject*>(part)->rec->name;
        return 0;
    }
    PyObject* n = PyObject_CallMethod(part, "GetName", nullptr);
    if (n == nullptr) return -1;
    const auto u = utf8_of(n);
    if (!u) {
        // A non-str name (a double's): never a posed key.
        Py_DECREF(n);
        out->clear();
        out->push_back('\0');
        return 0;
    }
    Py_DECREF(n);
    *out = *u;
    return 0;
}

// pose_for_part's read, by name: identity when absent. 0, or -1.
int pose_for_name(PyObject* ship, const std::string& name, Pose* out) {
    StateView v;
    if (view_state(ship, &v, "pose_for_part") < 0) return -1;
    const cb::ArtShipState* s = v.s;
    *out = kIdentity;
    if (s == nullptr || !s->poses_set || s->poses.empty()) return 0;
    const cb::RigPose* p = find_pose(*s, name);
    if (p) *out = from_rig(*p);
    return 0;
}

// CPA-66: the entries are COPIED before the first allocation (a
// collection's callback may write the same ship's state, reallocating the
// record's vector, while the keys and poses are built).
PyObject* poses_dict(const cb::ArtShipState& s) {
    const std::vector<cb::ArtPoseEntry> poses = s.poses;
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const cb::ArtPoseEntry& e : poses) {
        PyObject* k = str_of(e.name);
        PyObject* v = make_pose(from_rig(e.pose));
        if (k == nullptr || v == nullptr || PyDict_SetItem(d, k, v) < 0) {
            Py_XDECREF(k);
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(k);
        Py_DECREF(v);
    }
    return d;
}

// CPA-66: copied first, as poses_dict.
PyObject* transitions_dict(const cb::ArtShipState& s) {
    const std::vector<cb::ArtTransition> transitions = s.transitions;
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const cb::ArtTransition& t : transitions) {
        PyObject* k = str_of(t.name);
        PyObject* p0 = make_pose(from_rig(t.pose0));
        PyObject* v = p0 ? Py_BuildValue("(Osdd)", p0, cb::art_state_name(t.state), t.u, t.duration)
                         : nullptr;
        Py_XDECREF(p0);
        if (k == nullptr || v == nullptr || PyDict_SetItem(d, k, v) < 0) {
            Py_XDECREF(k);
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(k);
        Py_DECREF(v);
    }
    return d;
}

// A {name: pose} mapping, validated as the deleted OwnedPoseMap's setter
// validated it: str names, poses of 3x3 + 3 numbers. 0, or -1 (TypeError).
int read_pose_map(PyObject* mapping, std::vector<std::pair<std::string, Pose>>* out) {
    PyObject* items = PyMapping_Items(mapping);
    if (items == nullptr) {
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "articulation poses: needs a mapping, not %.200s",
                     Py_TYPE(mapping)->tp_name);
        return -1;
    }
    const Py_ssize_t n = PyList_GET_SIZE(items);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        PyObject* k = PyTuple_GET_ITEM(kv, 0);
        const auto name = utf8_of(k);
        if (!name) {
            PyErr_Format(PyExc_TypeError, "articulation poses: a part name that is not a str: %R", k);
            Py_DECREF(items);
            return -1;
        }
        Pose p;
        if (read_pose(PyTuple_GET_ITEM(kv, 1), &p) < 0) {
            PyObject *t, *v, *tb;
            PyErr_Fetch(&t, &v, &tb);
            PyErr_Format(PyExc_TypeError, "articulation poses: %R is not a pose (%S)",
                         PyTuple_GET_ITEM(kv, 1), v ? v : Py_None);
            Py_XDECREF(t);
            Py_XDECREF(v);
            Py_XDECREF(tb);
            Py_DECREF(items);
            return -1;
        }
        bool replaced = false;
        for (auto& e : *out)
            if (e.first == *name) {
                e.second = p;
                replaced = true;
            }
        if (!replaced) out->emplace_back(*name, p);
    }
    Py_DECREF(items);
    return 0;
}

// A {name: (pose0, state, u, duration)} mapping, validated as the deleted
// OwnedPoseMap's transitions setter validated it. 0, or -1 (TypeError).
int read_transition_map(PyObject* mapping, std::vector<cb::ArtTransition>* out) {
    PyObject* items = PyMapping_Items(mapping);
    if (items == nullptr) {
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "articulation transitions: needs a mapping, not %.200s",
                     Py_TYPE(mapping)->tp_name);
        return -1;
    }
    const Py_ssize_t n = PyList_GET_SIZE(items);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        const auto name = utf8_of(PyTuple_GET_ITEM(kv, 0));
        PyObject* fast = name ? PySequence_Fast(PyTuple_GET_ITEM(kv, 1), "a transition") : nullptr;
        cb::ArtTransition t;
        Pose p0;
        bool ok = fast != nullptr && PySequence_Fast_GET_SIZE(fast) == 4;
        if (ok) {
            t.state = state_index(PySequence_Fast_GET_ITEM(fast, 1));
            ok = t.state >= 0 && read_pose(PySequence_Fast_GET_ITEM(fast, 0), &p0) == 0 &&
                 to_float(PySequence_Fast_GET_ITEM(fast, 2), &t.u) == 0 &&
                 to_float(PySequence_Fast_GET_ITEM(fast, 3), &t.duration) == 0;
        }
        Py_XDECREF(fast);
        if (!ok) {
            PyErr_Clear();
            PyErr_Format(PyExc_TypeError,
                         "articulation transitions: %R is not (pose0, state, u, duration)",
                         PyTuple_GET_ITEM(kv, 1));
            Py_DECREF(items);
            return -1;
        }
        t.name = *name;
        t.pose0 = to_rig(p0);
        bool replaced = false;
        for (auto& e : *out)
            if (e.name == t.name) {
                e = t;
                replaced = true;
            }
        if (!replaced) out->push_back(std::move(t));
    }
    Py_DECREF(items);
    return 0;
}

// engine.dev_mode.log_swallowed(label, the pending exception), the
// exception cleared: what the deleted _store_forced did with a value the
// state could not hold. The C log (dev_log.h; Ruling OVR-1 slice 4f: no
// lookup). 0, or -1.
int log_swallowed(const char* label) {
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    PyObject* lab = PyUnicode_FromString(label);
    int rc = -1;
    if (lab != nullptr && v != nullptr) rc = dauntless::host::dev_log::log_swallowed(lab, v);
    Py_XDECREF(lab);
    Py_XDECREF(t);
    Py_XDECREF(v);
    Py_XDECREF(tb);
    return rc;
}

// The forced poses, written WHOLE, every in-flight transition dropped (the
// deleted _store_forced). True when stored. -1 on an error: an object that
// is no ObjectClass is refused, the thread checked first.
int store_forced(PyObject* ship, const std::vector<std::pair<std::string, Pose>>& poses) {
    if (ship_for_write(ship, "art_force") < 0) return -1;
    bool row = false;
    cb::ObjectRow* r = objects::record_for_write(ship, "art_force", &row);
    if (r == nullptr) return PyErr_Occurred() ? -1 : 0;
    std::vector<cb::ArtPoseEntry> entries;
    entries.reserve(poses.size());
    for (const auto& [name, p] : poses) entries.push_back(cb::ArtPoseEntry{name, to_rig(p)});
    if (row) {
        try {
            cb::refuse_during_compute("art_force");
        } catch (const std::logic_error& e) {
            PyErr_SetString(PyExc_RuntimeError, e.what());
            return -1;
        }
        const std::int64_t h = native_base::handle_of(ship);
        cb::mirror().set_art_poses(h, true, std::move(entries));
        cb::mirror().set_art_transitions(h, true, {});
    } else {
        r->art.poses_set = true;
        r->art.poses = std::move(entries);
        r->art.transitions_set = true;
        r->art.transitions.clear();
        r->art.unrepresentable = false;
    }
    return 1;
}

// The rig's identity entries for `ship` (force_part_pose / _state_poses'
// base): every rigged part at the NIF pose, for the entry `entry`. 0, or -1.
int rig_identities(PyObject* ship, std::vector<std::pair<std::string, Pose>>* out,
                   const char* entry) {
    std::string leaf;
    if (leaf_for_str(ship, &leaf, entry) < 0) return -1;
    for (const std::string& n : rig_names(leaf)) {
        bool dup = false;
        for (auto& e : *out)
            if (e.first == n) {
                e.second = kIdentity;
                dup = true;
            }
        if (!dup) out->emplace_back(n, kIdentity);
    }
    return 0;
}

void put_entry(std::vector<std::pair<std::string, Pose>>* poses, const std::string& name,
               const Pose& p) {
    for (auto& e : *poses)
        if (e.first == name) {
            e.second = p;
            return;
        }
    poses->emplace_back(name, p);
}

// ── THE ATTRIBUTION TABLE ───────────────────────────────────────────────────

struct Box {
    std::string name;
    V3 lo{}, hi{};
};
struct LeafGeom {
    bool boxes_set = false;
    std::vector<Box> boxes;  // dict order (the model's part order)
    bool model_set = false;
    std::uint64_t model = 0;
    // (rounded point) -> the part the model gave (part_for_mount's cache).
    std::map<std::array<double, 3>, std::string> mounts;
    // The SPV's preview: property name -> part name (nullopt: Auto).
    bool preview_set = false;
    std::vector<std::pair<std::string, std::optional<std::string>>> preview;
};
std::map<std::string, LeafGeom>* g_geom = new std::map<std::string, LeafGeom>();  // never destroyed
std::set<std::pair<std::string, std::string>>* g_warned =
    new std::set<std::pair<std::string, std::string>>();

LeafGeom* geom_find(const std::string& leaf) {
    auto it = g_geom->find(leaf);
    return it == g_geom->end() ? nullptr : &it->second;
}

// `iid` as an InstanceId value; false (no error) for anything else.
bool iid_of(PyObject* iid, scenegraph::InstanceId* out) {
    std::int64_t code = 0;
    if (iid == nullptr || iid == Py_None || !instance_id::code_of(iid, code)) return false;
    out->index = static_cast<std::uint32_t>(static_cast<std::uint64_t>(code) >> 32);
    out->generation = static_cast<std::uint32_t>(static_cast<std::uint64_t>(code) & 0xffffffffu);
    return true;
}

// articulation.part_boxes_for: the leaf's boxes (ship units), learning the
// leaf's model and boxes from render instance `iid` the first time. A
// pointer into the table, or nullptr for none (no error); -1 sets *err.
const std::vector<Box>* part_boxes(const std::string& leaf, PyObject* iid, int* err) {
    *err = 0;
    if (leaf.empty()) return nullptr;
    scenegraph::InstanceId id{};
    const bool have_iid = iid != nullptr && iid != Py_None;
    const bool real_iid = have_iid && iid_of(iid, &id);
    LeafGeom* g = geom_find(leaf);
    if (have_iid && (g == nullptr || !g->model_set)) {
        // _remember_leaf_model: host_io.instance_model(iid) (None for a
        // foreign id), kept when nonzero.
        const std::uint64_t handle = real_iid ? mesh_queries::instance_model(id) : 0;
        if (handle != 0) {
            // A learned leaf is a write (the table, the part generation):
            // the main thread's, the check FIRST (T20 slice 20-F1).
            if (main_only_door("part_boxes") < 0) {
                *err = -1;
                return nullptr;
            }
            LeafGeom& w = (*g_geom)[leaf];
            w.model_set = true;
            w.model = handle;
            g = &w;
            if (bump_part_gen() < 0) {
                *err = -1;
                return nullptr;
            }
        }
    }
    if (g != nullptr && g->boxes_set) return &g->boxes;
    if (!have_iid || !real_iid) return nullptr;   // a foreign id degrades
    std::vector<Box> boxes;
    for (const auto& b : mesh_queries::instance_parts(id)) {
        if (!b.candidate) continue;   // e.g. __NDL_MultiMtl_Node
        bool dup = false;
        for (Box& e : boxes)
            if (e.name == b.name) {
                e.lo = V3{b.lo[0], b.lo[1], b.lo[2]};
                e.hi = V3{b.hi[0], b.hi[1], b.hi[2]};
                dup = true;
            }
        if (!dup) boxes.push_back(Box{b.name, V3{b.lo[0], b.lo[1], b.lo[2]}, V3{b.hi[0], b.hi[1], b.hi[2]}});
    }
    if (boxes.empty()) return nullptr;   // do not cache an empty derivation
    if (main_only_door("part_boxes") < 0) {
        *err = -1;
        return nullptr;
    }
    LeafGeom& w = (*g_geom)[leaf];
    w.boxes_set = true;
    w.boxes = std::move(boxes);
    if (bump_part_gen() < 0) {
        *err = -1;
        return nullptr;
    }
    return &w.boxes;
}

// part_severance._distance_to_box
double distance_to_box(const V3& p, const Box& b) {
    double total = 0.0;
    for (int i = 0; i < 3; ++i) {
        double d;
        if (p[i] < b.lo[i])
            d = b.lo[i] - p[i];
        else if (p[i] > b.hi[i])
            d = p[i] - b.hi[i];
        else
            continue;
        total += d * d;
    }
    return cb::py_pow(total, 0.5);
}

// part_severance.part_for_point (the box rule): the part, or nullopt.
// -1 in *err on an error.
std::optional<std::string> part_for_point(const std::string& leaf, const V3& point, PyObject* iid,
                                          int* err) {
    const std::vector<Box>* boxes = part_boxes(leaf, iid, err);
    if (*err < 0 || boxes == nullptr || boxes->empty()) return std::nullopt;
    std::vector<std::pair<double, std::string>> dists;
    for (const Box& b : *boxes) dists.emplace_back(distance_to_box(point, b), b.name);
    // sorted((d, n)): by distance, then name (Python's tuple order).
    std::stable_sort(dists.begin(), dists.end(), [](const auto& a, const auto& b) {
        if (a.first < b.first) return true;
        if (b.first < a.first) return false;
        return a.second < b.second;
    });
    std::vector<std::string> inside;
    for (const auto& [d, n] : dists)
        if (d == 0.0) inside.push_back(n);
    if (inside.size() == 1) return inside[0];
    if (inside.size() > 1) return std::nullopt;  // ambiguous: overlapping boxes
    if (dists.size() == 1) return dists[0].second;
    const double best_d = dists[0].first, next_d = dists[1].first;
    if (best_d <= 0.0 || next_d >= best_d * kAttributionMargin) return dists[0].second;
    return std::nullopt;
}

// round(v, 6), Python's (correctly rounded through the decimal string).
double round6(double v) {
    // An integral double (|v| >= 2**52) has no fraction to round, and its
    // "%.6f" would not fit the buffer.
    if (!std::isfinite(v) || std::fabs(v) >= 4503599627370496.0) return v;
    char buf[64];
    std::snprintf(buf, sizeof buf, "%.6f", v);
    return std::strtod(buf, nullptr);
}

// part_severance.part_for_mount: which part an AUTHORED point is on -- the
// model's answer (cached per rounded point), else the box rule.
std::optional<std::string> part_for_mount(const std::string& leaf, const V3& point, PyObject* iid,
                                          int* err) {
    *err = 0;
    if (leaf.empty()) return std::nullopt;
    const std::array<double, 3> key{round6(point[0]), round6(point[1]), round6(point[2])};
    if (LeafGeom* g = geom_find(leaf)) {
        auto it = g->mounts.find(key);
        if (it != g->mounts.end()) return it->second;
    }
    if (iid != nullptr && iid != Py_None) {
        part_boxes(leaf, iid, err);   // records the leaf's model
        if (*err < 0) return std::nullopt;
    }
    LeafGeom* g = geom_find(leaf);
    if (g != nullptr && g->model_set && g->model != 0) {
        const float p[3] = {static_cast<float>(point[0]), static_cast<float>(point[1]),
                            static_cast<float>(point[2])};
        std::string name = mesh_queries::nearest_part(g->model, p);
        if (!name.empty()) {
            // THE MAIN-THREAD RULE before the cache write (20-F1 review X
            // M-6; T20 slice 20-Xb fix round 1, Ruling T20-36: THE MOUNT's
            // port reaches this read on every stale-slot mount). Off the
            // main thread the answer is given and NOT cached: a read stays
            // a read anywhere, and the attribution table is written on the
            // main thread only.
            const int main = store_offmain::on_main_thread();
            if (main < 0) {
                *err = -1;
                return std::nullopt;
            }
            if (main == 1) g->mounts[key] = name;
            return name;
        }
    }
    return part_for_point(leaf, point, iid, err);
}

// physical_parents.explicit_parent: the preview's choice for the
// property's name, else its own physical parent. A NEW reference (None:
// Auto), or nullptr.
PyObject* explicit_parent(const std::string& leaf, PyObject* prop) {
    const std::int64_t ph = native_base::handle_of(prop, cb::Kind::Property);
    const cb::PropertyRecord* rec = ph >= 0 ? cb::mirror().property(ph) : nullptr;
    LeafGeom* g = geom_find(leaf);
    if (g != nullptr && g->preview_set) {
        std::optional<std::string> name;
        if (rec != nullptr) {
            if (rec->members.name_set) name = rec->members.name;
        } else {
            PyObject* n = PyObject_CallMethod(prop, "GetName", nullptr);
            if (n == nullptr) return nullptr;
            name = utf8_of(n);
            Py_DECREF(n);
        }
        if (name)
            for (const auto& [k, v] : g->preview)
                if (k == *name) {
                    if (!v) Py_RETURN_NONE;
                    return str_of(*v);
                }
    }
    if (rec != nullptr) {
        if (!rec->members.physical_parent_set) Py_RETURN_NONE;
        return str_of(rec->members.physical_parent);
    }
    return PyObject_CallMethod(prop, "GetPhysicalParent", nullptr);
}

// physical_parents.is_missing: the leaf has boxes and `name` is none of
// them.
bool is_missing(const std::string& leaf, PyObject* name, int* err) {
    const std::vector<Box>* boxes = part_boxes(leaf, nullptr, err);
    if (*err < 0 || boxes == nullptr || boxes->empty()) return false;
    const auto n = utf8_of(name);
    if (!n) return true;
    for (const Box& b : *boxes)
        if (b.name == *n) return false;
    return true;
}

// physical_parents.part_for_property: a SET physical parent the model has
// wins; else (warned once per (leaf, name) when missing) the geometric
// rule. -1 in *err.
std::optional<std::string> part_for_property(const std::string& leaf, PyObject* prop, const V3& point,
                                             PyObject* iid, int* err) {
    *err = 0;
    if (prop == nullptr || prop == Py_None) return part_for_mount(leaf, point, iid, err);
    PyObject* name = explicit_parent(leaf, prop);
    if (name == nullptr) {
        *err = -1;
        return std::nullopt;
    }
    if (name != Py_None) {
        const bool missing = is_missing(leaf, name, err);
        if (*err < 0) {
            Py_DECREF(name);
            return std::nullopt;
        }
        if (!missing) {
            const auto u = utf8_of(name);
            Py_DECREF(name);
            return u ? u : std::optional<std::string>(std::string(1, '\0'));
        }
        const std::string key = utf8_of(name).value_or(std::string(1, '\0'));
        if (g_warned->insert({leaf, key}).second) {
            PyObject* pname = nullptr;
            const std::int64_t ph = native_base::handle_of(prop, cb::Kind::Property);
            if (ph >= 0) {
                pname = properties::get_name(prop, nullptr);   // the C GetName
            } else {
                pname = PyObject_CallMethod(prop, "GetName", nullptr);
            }
            if (pname == nullptr) {
                Py_DECREF(name);
                *err = -1;
                return std::nullopt;
            }
            PyObject* line = PyUnicode_FromFormat(
                "[physical-parents] %s: property %R names missing part %R; using Auto\n",
                leaf.c_str(), pname, name);
            Py_DECREF(pname);
            if (line == nullptr) {
                Py_DECREF(name);
                *err = -1;
                return std::nullopt;
            }
            PyObject* sys_stderr = PySys_GetObject("stderr");  // borrowed
            if (sys_stderr != nullptr && sys_stderr != Py_None) {
                PyObject* r = PyObject_CallMethod(sys_stderr, "write", "O", line);
                if (r == nullptr) {
                    Py_DECREF(line);
                    Py_DECREF(name);
                    *err = -1;
                    return std::nullopt;
                }
                Py_DECREF(r);
            }
            Py_DECREF(line);
        }
    }
    Py_DECREF(name);
    return part_for_mount(leaf, point, iid, err);
}

// part_severance.is_detached(ship, name): the C function (death_native.h
// THE DETACHED PARTS; C runtime phase 2 Task 12 slice 3, carry T16: no
// lookup by name per hit). 1, 0, -1.
int is_detached(PyObject* ship, const std::string& name) {
    PyObject* n = str_of(name);
    if (n == nullptr) return -1;
    const int t = death::is_detached(ship, n);
    Py_DECREF(n);
    return t;
}

int point_arg(PyObject* p, V3* out);

// articulation._live_part: the NAME of the ship's posable, not-detached
// part `name` (attributed from `point` when `name` is None), or nullopt.
// `point` (None / nullptr: none) is read only when attributed. -1 in *err.
// `entry` is the entry asking (its refusals' name).
std::optional<std::string> live_part(PyObject* ship, PyObject* name, PyObject* point, bool authored,
                                     PyObject* prop, int* err, const char* entry) {
    *err = 0;
    std::vector<std::string> names;
    if (posed_names(ship, &names, entry) < 0) {
        *err = -1;
        return std::nullopt;
    }
    if (names.empty()) return std::nullopt;
    std::optional<std::string> found;
    if (name == nullptr || name == Py_None) {
        if (point == nullptr || point == Py_None) return std::nullopt;
        std::string leaf;
        if (leaf_for_str(ship, &leaf, entry) < 0) {
            *err = -1;
            return std::nullopt;
        }
        V3 p{};
        if (authored && prop != nullptr && prop != Py_None) {
            if (point_arg(point, &p) < 0) {
                *err = -1;
                return std::nullopt;
            }
            found = part_for_property(leaf, prop, p, nullptr, err);
        } else if (authored) {
            if (point_arg(point, &p) < 0) {
                *err = -1;
                return std::nullopt;
            }
            found = part_for_mount(leaf, p, nullptr, err);
        } else {
            if (leaf.empty()) return std::nullopt;
            if (read_v3(point, &p) < 0) {
                *err = -1;
                return std::nullopt;
            }
            found = part_for_point(leaf, p, nullptr, err);
        }
        if (*err < 0) return std::nullopt;
    } else {
        const auto u = utf8_of(name);
        if (!u) return std::nullopt;   // never a posed name
        found = *u;
    }
    if (!found) return std::nullopt;
    const int det = is_detached(ship, *found);
    if (det < 0) {
        *err = -1;
        return std::nullopt;
    }
    if (det) return std::nullopt;
    if (std::find(names.begin(), names.end(), *found) == names.end()) return std::nullopt;
    return found;
}

// ── Argument parsing ────────────────────────────────────────────────────────

// Positional-or-keyword arguments `names` (nullptr-terminated) into
// `out`, the first `required` of them required. 0, or -1 (TypeError).
int parse(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          const char* const* names, int required, PyObject** out) {
    int n = 0;
    while (names[n] != nullptr) ++n;
    for (int i = 0; i < n; ++i) out[i] = nullptr;
    if (nargs > n) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most %d arguments (%zd given)", fn, n, nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) out[i] = args[i];
    if (kwnames != nullptr) {
        const Py_ssize_t nk = PyTuple_GET_SIZE(kwnames);
        for (Py_ssize_t k = 0; k < nk; ++k) {
            const auto key = utf8_of(PyTuple_GET_ITEM(kwnames, k));
            int at = -1;
            for (int i = 0; i < n && key; ++i)
                if (*key == names[i]) at = i;
            if (at < 0) {
                PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument %R", fn,
                             PyTuple_GET_ITEM(kwnames, k));
                return -1;
            }
            if (out[at] != nullptr) {
                PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%s'", fn,
                             names[at]);
                return -1;
            }
            out[at] = args[nargs + k];
        }
    }
    for (int i = 0; i < required; ++i)
        if (out[i] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", fn, names[i]);
            return -1;
        }
    return 0;
}

// Exactly `n` positional arguments, no keyword: 0, or -1.
int exact(const char* fn, Py_ssize_t nargs, PyObject* kwnames, Py_ssize_t n) {
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) {
        PyErr_Format(PyExc_TypeError, "%s() takes no keyword arguments", fn);
        return -1;
    }
    if (nargs != n) {
        PyErr_Format(PyExc_TypeError, "%s() takes exactly %zd arguments (%zd given)", fn, n, nargs);
        return -1;
    }
    return 0;
}

// ── part_pose_* (part_pose.py's surface) ────────────────────────────────────

PyObject* py_euler_to_matrix(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("euler_to_matrix", nargs, kw, 3) < 0) return nullptr;
    double a[3];
    for (int i = 0; i < 3; ++i)
        if (to_float(args[i], &a[i]) < 0) return nullptr;
    Raise r = Raise::none;
    const M3 R = euler_to_matrix(a[0], a[1], a[2], &r);
    if (r != Raise::none) {
        set_raise(r);
        return nullptr;
    }
    return make_m3(R);
}

PyObject* py_matrix_to_euler(PyObject*, PyObject* R) {
    Pose p;
    for (int i = 0; i < 3; ++i) {
        PyObject* row = PySequence_GetItem(R, i);
        if (row == nullptr) return nullptr;
        for (int j = 0; j < 3; ++j)
            if (item_float(row, j, &p.R[i][j]) < 0) {
                Py_DECREF(row);
                return nullptr;
            }
        Py_DECREF(row);
    }
    return make_v3(matrix_to_euler(p.R));
}

int read6(PyObject* p6, double out[6]) {
    PyObject* fast = PySequence_Fast(p6, "a pose6 is iterable");
    if (fast == nullptr) return -1;
    if (PySequence_Fast_GET_SIZE(fast) != 6) {
        PyErr_Format(PyExc_ValueError, "a pose6 is 6 values, not %zd", PySequence_Fast_GET_SIZE(fast));
        Py_DECREF(fast);
        return -1;
    }
    for (int i = 0; i < 6; ++i)
        if (to_float(PySequence_Fast_GET_ITEM(fast, i), &out[i]) < 0) {
            Py_DECREF(fast);
            return -1;
        }
    Py_DECREF(fast);
    return 0;
}

PyObject* py_pose_from6(PyObject*, PyObject* p6) {
    double v[6];
    if (read6(p6, v) < 0) return nullptr;
    Raise r = Raise::none;
    const Pose p = pose_from6(v, &r);
    if (r != Raise::none) {
        set_raise(r);
        return nullptr;
    }
    return make_pose(p);
}

PyObject* py_pose_to6(PyObject*, PyObject* pose) {
    Pose p;
    if (read_pose(pose, &p) < 0) return nullptr;
    double v[6];
    pose_to6(p, v);
    return Py_BuildValue("(dddddd)", v[0], v[1], v[2], v[3], v[4], v[5]);
}

PyObject* py_apply(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("apply", nargs, kw, 2) < 0) return nullptr;
    Pose p;
    V3 x;
    if (read_pose(args[0], &p) < 0 || read_v3(args[1], &x) < 0) return nullptr;
    return make_v3(pose_apply(p, x));
}

PyObject* py_apply_vector(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("apply_vector", nargs, kw, 2) < 0) return nullptr;
    Pose p;
    V3 v;
    if (read_pose(args[0], &p) < 0 || read_v3(args[1], &v) < 0) return nullptr;
    return make_v3(mat_vec(p.R, v));
}

PyObject* py_inverse_apply(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("inverse_apply", nargs, kw, 2) < 0) return nullptr;
    Pose p;
    V3 x;
    if (read_pose(args[0], &p) < 0 || read_v3(args[1], &x) < 0) return nullptr;
    return make_v3(inverse_apply(p, x));
}

PyObject* py_is_identity(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"pose", "eps", nullptr};
    PyObject* a[2];
    if (parse("is_identity", args, nargs, kw, names, 1, a) < 0) return nullptr;
    double eps = 1e-9;
    if (a[1] != nullptr) {
        eps = PyFloat_AsDouble(a[1]);
        if (eps == -1.0 && PyErr_Occurred()) return nullptr;
    }
    Pose p;
    if (read_pose(a[0], &p) < 0) return nullptr;
    return PyBool_FromLong(is_identity(p, eps));
}

PyObject* py_hinge_pose(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("hinge_pose", nargs, kw, 3) < 0) return nullptr;
    V3 pivot, axis;
    double deg;
    if (read_v3(args[0], &pivot) < 0) return nullptr;
    for (int i = 0; i < 3; ++i) {
        PyObject* item = PySequence_GetItem(args[1], i);
        if (item == nullptr) return nullptr;
        const int rc = to_float(item, &axis[i]);
        Py_DECREF(item);
        if (rc < 0) return nullptr;
    }
    if (to_float(args[2], &deg) < 0) return nullptr;
    Raise r = Raise::none;
    const Pose p = hinge_pose(pivot, axis, deg, &r);
    if (r != Raise::none) {
        set_raise(r);
        return nullptr;
    }
    return make_pose(p);
}

PyObject* py_interpolate(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("interpolate", nargs, kw, 4) < 0) return nullptr;
    Pose p0, p1;
    V3 anchor;
    double u;
    if (read_pose(args[0], &p0) < 0 || read_pose(args[1], &p1) < 0 || read_v3(args[2], &anchor) < 0 ||
        to_float(args[3], &u) < 0)
        return nullptr;
    bool raised = false;
    const cb::RigPose out = ca::interpolate(to_rig(p0), to_rig(p1),
                                            cb::Vec3{anchor[0], anchor[1], anchor[2]}, u, raised);
    if (raised) {
        set_raise(Raise::domain);
        return nullptr;
    }
    return make_pose(from_rig(out));
}

PyObject* py_matrix4_model(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("matrix4_model", nargs, kw, 2) < 0) return nullptr;
    Pose p;
    double m2s;
    if (read_pose(args[0], &p) < 0 || to_float(args[1], &m2s) < 0) return nullptr;
    Raise r = Raise::none;
    const double k = m_div(1.0, m2s, &r);
    if (r != Raise::none) {
        set_raise(r);
        return nullptr;
    }
    const M3& R = p.R;
    return Py_BuildValue("(dddddddddddddddd)", R[0][0], R[1][0], R[2][0], 0.0, R[0][1], R[1][1],
                         R[2][1], 0.0, R[0][2], R[1][2], R[2][2], 0.0, p.t[0] * k, p.t[1] * k,
                         p.t[2] * k, 1.0);
}

// ── The template type ───────────────────────────────────────────────────────

PyObject* part_new(PyTypeObject* type, PyObject*, PyObject*) {
    PyObject* self = type->tp_alloc(type, 0);
    if (self == nullptr) return nullptr;
    try {
        reinterpret_cast<PartObject*>(self)->rec = new PartRecord();
    } catch (const std::bad_alloc&) {
        Py_DECREF(self);
        return PyErr_NoMemory();
    }
    return self;
}

int part_init(PyObject* self, PyObject* args, PyObject* kwds) {
    static const char* kw[] = {"name", nullptr};
    PyObject* name = nullptr;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O:ArticulatedPartProperty",
                                     const_cast<char**>(kw), &name))
        return -1;
    if (objects::main_only(self, "__init__") < 0) return -1;
    PyObject* s = PyObject_Str(name);
    if (s == nullptr) return -1;
    const auto u = utf8_of(s);
    Py_DECREF(s);
    if (!u) return -1;
    PartRecord* r = reinterpret_cast<PartObject*>(self)->rec;
    *r = PartRecord();
    r->name = *u;
    return 0;
}

void part_dealloc(PyObject* self) {
    delete reinterpret_cast<PartObject*>(self)->rec;
    reinterpret_cast<PartObject*>(self)->rec = nullptr;
    Py_TYPE(self)->tp_free(self);
}

PyObject* get_anchor(PyObject* self, void*) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    const auto a = anchor_of(*r);
    if (!a) Py_RETURN_NONE;
    return make_v3(*a);
}

PyObject* get_transition_seconds(PyObject* self, void*) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    return PyFloat_FromDouble(r->transition);
}

PyObject* get_break_fraction(PyObject* self, void*) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    if (!r->detach_set) Py_RETURN_NONE;
    return PyFloat_FromDouble(r->detach);
}

PyGetSetDef kPartGetSet[] = {
    {"anchor", cxx_errors::guarded<&get_anchor>, nullptr,
     "Swing centre (ship units, body frame), or None. A legacy hinge with no "
     "explicit anchor anchors at its pivot.",
     nullptr},
    {"transition_seconds", cxx_errors::guarded<&get_transition_seconds>, nullptr,
     "The seconds a FULL swing takes (SetTransitionSeconds; 2.0 by default).", nullptr},
    {"break_fraction", cxx_errors::guarded<&get_break_fraction>, nullptr,
     "Fraction of the ship's MAX hull accumulated ON this part that shears it, "
     "or None (never breaks).",
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

int ready_part_type() {
    g_part_type.tp_name = "_dauntless_host.ArticulatedPartBase";
    g_part_type.tp_basicsize = sizeof(PartObject);
    g_part_type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
    g_part_type.tp_doc =
        "The native base of ArticulatedPartProperty (articulation_native.h): "
        "its struct owns the template's record.";
    g_part_type.tp_new = cxx_errors::guarded<&part_new>;
    g_part_type.tp_init = cxx_errors::guarded<&part_init>;
    g_part_type.tp_dealloc = cxx_errors::guarded<&part_dealloc>;
    g_part_type.tp_getset = kPartGetSet;
    return PyType_Ready(&g_part_type);
}

// ── articulated_part_* (the rig store) ──────────────────────────────────────

// art_rig_snapshot(leaf, values): snapshot_for_leaf -- every template among
// `values` (the manager's local templates, in order) into the leaf's
// snapshot.
PyObject* py_rig_snapshot(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "art_rig_snapshot(leaf, values)");
        return nullptr;
    }
    if (main_only_door("art_rig_snapshot") < 0) return nullptr;
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    ++g_generation;
    if (bump_part_gen() < 0) return nullptr;
    PyObject* it = PyObject_GetIter(args[1]);
    if (it == nullptr) return nullptr;
    std::vector<PyObject*> parts;
    while (PyObject* p = PyIter_Next(it)) {
        if (is_part(p))
            parts.push_back(p);
        else
            Py_DECREF(p);
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) {
        for (PyObject* p : parts) Py_DECREF(p);
        return nullptr;
    }
    store_set(leaf, std::move(parts));
    if (push_leaf(leaf) < 0) return nullptr;
    Py_RETURN_NONE;
}

// art_rig_set(leaf, parts): a raw store write and its push (no generation:
// the deleted _BY_LEAF[leaf] = parts). TEST seam, and restore's body.
PyObject* py_rig_set(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "art_rig_set(leaf, parts)");
        return nullptr;
    }
    if (main_only_door("art_rig_set") < 0) return nullptr;
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    std::vector<PyObject*> parts;
    if (parts_vector(args[1], &parts) < 0) return nullptr;
    store_set(leaf, std::move(parts));
    if (push_leaf(leaf) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_rig_parts(PyObject*, PyObject* leaf) {
    if (leaf == Py_None) return PyTuple_New(0);
    const int truth = PyObject_IsTrue(leaf);
    if (truth < 0) return nullptr;
    if (!truth) return PyTuple_New(0);
    std::string key;
    if (lower_of(leaf, &key) < 0) return nullptr;
    return parts_tuple(parts_of(key));
}

PyObject* py_rig_store(PyObject*, PyObject*) {
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const StoreEntry& e : *g_store) {
        PyObject* k = str_of(e.leaf);
        PyObject* v = parts_tuple(&e.parts);
        if (k == nullptr || v == nullptr || PyDict_SetItem(d, k, v) < 0) {
            Py_XDECREF(k);
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(k);
        Py_DECREF(v);
    }
    return d;
}

// art_rig_restore(snapshot): the store put back to `snapshot` (a dict an
// art_rig_store() took), the generation counted.
PyObject* py_rig_restore(PyObject*, PyObject* snapshot) {
    if (main_only_door("art_rig_restore") < 0) return nullptr;
    PyObject* items = PyMapping_Items(snapshot);
    if (items == nullptr) return nullptr;
    std::vector<std::pair<std::string, std::vector<PyObject*>>> want;
    const Py_ssize_t n = PyList_GET_SIZE(items);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        std::string leaf;
        std::vector<PyObject*> parts;
        if (lower_of(PyTuple_GET_ITEM(kv, 0), &leaf) < 0 ||
            parts_vector(PyTuple_GET_ITEM(kv, 1), &parts) < 0) {
            for (auto& w : want)
                for (PyObject* p : w.second) Py_DECREF(p);
            Py_DECREF(items);
            return nullptr;
        }
        want.emplace_back(leaf, std::move(parts));
    }
    Py_DECREF(items);
    ++g_generation;
    int rc = bump_part_gen();
    if (rc == 0) rc = store_clear();
    for (auto& [leaf, parts] : want) {
        if (rc == 0) {
            store_set(leaf, std::move(parts));
            rc = push_leaf(leaf);
        } else {
            for (PyObject* p : parts) Py_DECREF(p);
        }
    }
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_rig_reset(PyObject*, PyObject*) {
    if (main_only_door("art_rig_reset") < 0) return nullptr;
    ++g_generation;
    if (bump_part_gen() < 0 || store_clear() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_rig_generation(PyObject*, PyObject*) {
    return PyLong_FromUnsignedLongLong(g_generation);
}

// art_rig_push_all(): every rig and the dev override into the mirror (it
// just went live: native_combat.configure).
PyObject* py_rig_push_all(PyObject*, PyObject*) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the mirror's
    // rigs and dev override are what the articulation step reads.
    if (main_only_door("art_rig_push_all") < 0) return nullptr;
    std::vector<std::string> leaves;
    for (const StoreEntry& e : *g_store) leaves.push_back(e.leaf);
    for (const std::string& leaf : leaves)
        if (push_leaf(leaf) < 0) return nullptr;
    push_dev_override();
    Py_RETURN_NONE;
}

// ── art_* (the queries) ─────────────────────────────────────────────────────

PyObject* py_set_dev_override(PyObject*, PyObject* state) {
    int idx = -1;
    if (state != Py_None) {
        idx = require_state(state);
        if (idx < 0) return nullptr;
    }
    if (main_only_door("set_dev_override") < 0) return nullptr;
    g_dev_override = idx;
    push_dev_override();
    Py_RETURN_NONE;
}

PyObject* py_dev_override(PyObject*, PyObject*) {
    if (g_dev_override < 0) Py_RETURN_NONE;
    return PyUnicode_FromString(kStateNames[g_dev_override]);
}

PyObject* py_dev_override_code(PyObject*, PyObject*) { return PyLong_FromLong(g_dev_override); }

PyObject* py_leaf(PyObject*, PyObject* ship) {
    const cb::ObjectRow* r;
    if (srec(ship, "art_leaf", &r) < 0) return nullptr;
    if (r == nullptr || !r->members.art_leaf_set) Py_RETURN_NONE;
    return str_of(r->members.art_leaf);
}

PyObject* py_set_leaf(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "art_set_leaf(ship, leaf)");
        return nullptr;
    }
    if (write_leaf(args[0], args[1], "art_set_leaf") < 0) return nullptr;
    Py_RETURN_NONE;
}

// THE MAIN-THREAD RULE first (m15): leaf_for asks the ship script and fills
// the leaf cache (a record write), so it refuses off the main thread before
// anything is asked or converted, even for a leaf already cached.
PyObject* py_leaf_for(PyObject*, PyObject* ship) {
    if (objects::main_only(ship, "art_leaf_for") < 0) return nullptr;
    return leaf_for(ship, "leaf_for");
}

PyObject* names_tuple(const std::vector<std::string>& names) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(names.size()));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < names.size(); ++i) {
        PyObject* s = str_of(names[i]);
        if (s == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), s);
    }
    return t;
}

PyObject* py_posed_part_names(PyObject*, PyObject* ship) {
    std::vector<std::string> names;
    if (posed_names(ship, &names, "posed_part_names") < 0) return nullptr;
    return names_tuple(names);
}

PyObject* py_pose_for_part(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "pose_for_part(ship, part)");
        return nullptr;
    }
    {
        StateView v;
        if (view_state(args[0], &v, "pose_for_part") < 0) return nullptr;
        if (!v.s->poses_set || v.s->poses.empty()) return make_pose(kIdentity);
    }
    // part_name asks a part that is no template for its GetName (Python):
    // the rows may move under it, so the state is viewed again after
    // (pose_for_name), never held across the call.
    std::string name;
    if (part_name(args[1], &name) < 0) return nullptr;
    Pose p;
    if (pose_for_name(args[0], name, &p) < 0) return nullptr;
    return make_pose(p);
}

PyObject* py_poses(PyObject*, PyObject* ship) {
    StateView v;
    if (view_state(ship, &v, "art_poses") < 0) return nullptr;
    const cb::ArtShipState* s = v.s;
    if (s == nullptr || !s->poses_set) Py_RETURN_NONE;
    return poses_dict(*s);
}

PyObject* py_transitions(PyObject*, PyObject* ship) {
    StateView v;
    if (view_state(ship, &v, "art_transitions") < 0) return nullptr;
    const cb::ArtShipState* s = v.s;
    if (s == nullptr || !s->transitions_set) Py_RETURN_NONE;
    return transitions_dict(*s);
}

PyObject* py_transitions_of(PyObject*, PyObject* ship) {
    StateView v;
    if (view_state(ship, &v, "transitions_of") < 0) return nullptr;
    const cb::ArtShipState* s = v.s;
    if (s == nullptr || !s->transitions_set) return PyDict_New();
    return transitions_dict(*s);
}

// articulation.time_to_reach: seconds until every part has settled at its
// pose for `state` (the slowest part), by the step's own rule; 0.0 under
// the dev override or for an unrigged ship. The travel calls it directly
// (articulation_native.h time_to_reach); its fault point is the top of the
// body, past the binding's arity check.
PyObject* py_time_to_reach(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "time_to_reach(ship, state)");
        return nullptr;
    }
    cxx_errors::fault_point("articulation.time_to_reach");
    if (g_dev_override >= 0) return PyFloat_FromDouble(0.0);
    PyObject* ship = args[0];
    std::string leaf;
    if (leaf_for_str(ship, &leaf, "time_to_reach") < 0) return nullptr;
    const auto* parts = parts_of(leaf);
    if (parts == nullptr || parts->empty()) return PyFloat_FromDouble(0.0);
    const int target_state = state_index(args[1]);
    StateView v;
    if (view_state(ship, &v, "time_to_reach") < 0) return nullptr;
    const cb::ArtShipState* st = v.s;
    double longest = 0.0;
    for (PyObject* po : *parts) {
        const PartRecord& rec = *reinterpret_cast<PartObject*>(po)->rec;
        cb::RigPart part;
        if (!rig_part(rec, &part)) {
            set_raise(Raise::domain);
            return nullptr;
        }
        const cb::RigPose target = target_state >= 0 ? part.poses[target_state] : cb::RigPose{};
        const cb::ArtTransition* tr = nullptr;
        if (st != nullptr && st->transitions_set)
            for (const cb::ArtTransition& t : st->transitions)
                if (t.name == part.name) tr = &t;
        double left;
        if (tr != nullptr && ca::poses_equal(part.poses[tr->state], target)) {
            left = (1.0 - tr->u) * tr->duration;
        } else {
            const cb::RigPose* have =
                (st != nullptr && st->poses_set) ? find_pose(*st, part.name) : nullptr;
            const cb::RigPose current = have ? *have : cb::RigPose{};
            if (ca::poses_equal(current, target)) continue;
            bool raised = false;
            left = ca::transition_duration(part, current, target, raised);
            if (raised) {
                set_raise(Raise::overflow);
                return nullptr;
            }
        }
        longest = py_max(longest, left);
    }
    return PyFloat_FromDouble(longest);
}

PyObject* py_target_pose(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "target_pose(part, state)");
        return nullptr;
    }
    return pose_for(args[0], args[1]);
}

// After a forced store: the bridge's pose-table push and the pose sink
// (the deleted OwnedPoseMap setter's push_posed_parts, _store_forced's
// pose_sink.notify). -1 on an error.
int after_forced(PyObject* ship) {
    if (part_slots::push_posed_c(ship) < 0) return -1;
    PyObject* r = call_module("engine.appc.pose_sink", "notify", &ship, 1);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

PyObject* py_force_pose(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "force_pose(ship, state)");
        return nullptr;
    }
    PyObject* ship = args[0];
    PyObject* state = args[1];
    if (ship_for_write(ship, "force_pose") < 0) return nullptr;
    std::string leaf;
    if (leaf_for_str(ship, &leaf, "force_pose") < 0) return nullptr;
    const auto* parts = parts_of(leaf);
    std::vector<std::pair<std::string, Pose>> poses;
    if (parts == nullptr || parts->empty()) {
        // No rig -- a part the SPV posed by name may still be in the
        // dict; the NIF pose means dropping it.
        StateView v;
        if (view_state(ship, &v, "force_pose") < 0) return nullptr;
        const cb::ArtShipState* s = v.s;
        if (s == nullptr || !s->poses_set || s->poses.empty()) Py_RETURN_NONE;
    } else {
        const int si = state == Py_None ? -1 : state_index(state);
        for (PyObject* po : *parts) {
            const PartRecord& rec = *reinterpret_cast<PartObject*>(po)->rec;
            Raise r = Raise::none;
            const Pose p = state == Py_None ? kIdentity : pose_for_state(rec, si, &r);
            if (r != Raise::none) {
                set_raise(r);
                return nullptr;
            }
            put_entry(&poses, rec.name, p);
        }
    }
    const int stored = store_forced(ship, poses);
    if (stored < 0) return nullptr;
    if (stored && after_forced(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_force_part_pose(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "force_part_pose(ship, part_name, pose)");
        return nullptr;
    }
    if (ship_for_write(args[0], "force_part_pose") < 0) return nullptr;
    std::vector<std::pair<std::string, Pose>> poses;
    if (rig_identities(args[0], &poses, "force_part_pose") < 0) return nullptr;
    PyObject* s = PyObject_Str(args[1]);
    if (s == nullptr) return nullptr;
    const auto name = utf8_of(s);
    Py_DECREF(s);
    if (!name) return nullptr;
    Pose p;
    if (read_pose(args[2], &p) < 0) {
        // A pose the state cannot hold: the deleted setter's TypeError,
        // logged by _store_forced and nothing stored.
        if (log_swallowed("articulation forced pose store") < 0) return nullptr;
        Py_RETURN_NONE;
    }
    put_entry(&poses, *name, p);
    const int stored = store_forced(args[0], poses);
    if (stored < 0) return nullptr;
    if (stored && after_forced(args[0]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_force_state_poses(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "force_state_poses(ship, poses_by_name)");
        return nullptr;
    }
    if (ship_for_write(args[0], "force_state_poses") < 0) return nullptr;
    std::vector<std::pair<std::string, Pose>> poses;
    if (rig_identities(args[0], &poses, "force_state_poses") < 0) return nullptr;
    PyObject* items = PyMapping_Items(args[1]);
    if (items == nullptr) return nullptr;
    const Py_ssize_t n = PyList_GET_SIZE(items);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        PyObject* s = PyObject_Str(PyTuple_GET_ITEM(kv, 0));
        if (s == nullptr) {
            Py_DECREF(items);
            return nullptr;
        }
        const auto name = utf8_of(s);
        Py_DECREF(s);
        Pose p;
        if (!name) {
            Py_DECREF(items);
            return nullptr;
        }
        if (read_pose(PyTuple_GET_ITEM(kv, 1), &p) < 0) {
            Py_DECREF(items);
            if (log_swallowed("articulation forced pose store") < 0) return nullptr;
            Py_RETURN_NONE;
        }
        put_entry(&poses, *name, p);
    }
    Py_DECREF(items);
    const int stored = store_forced(args[0], poses);
    if (stored < 0) return nullptr;
    if (stored && after_forced(args[0]) < 0) return nullptr;
    Py_RETURN_NONE;
}

// art_state_put(ship, poses=..., transitions=...): TEST ONLY, the deleted
// OwnedPoseMap's whole-value writes (None: absent), validated alike, with
// no side effect (the caller pushes, as the setter did).
PyObject* py_state_put(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"ship", "poses", "transitions", nullptr};
    PyObject* a[3];
    if (parse("art_state_put", args, nargs, kw, names, 1, a) < 0) return nullptr;
    bool row = false;
    cb::ObjectRow* r = objects::record_for_write(a[0], "art_state_put", &row);
    if (r == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_TypeError, "art_state_put: not an ObjectClass");
        return nullptr;
    }
    const std::int64_t h = row ? native_base::handle_of(a[0]) : -1;
    if (a[1] != nullptr) {
        std::vector<std::pair<std::string, Pose>> poses;
        if (a[1] != Py_None && read_pose_map(a[1], &poses) < 0) return nullptr;
        std::vector<cb::ArtPoseEntry> entries;
        for (const auto& [n, p] : poses) entries.push_back(cb::ArtPoseEntry{n, to_rig(p)});
        if (row)
            cb::mirror().set_art_poses(h, a[1] != Py_None, std::move(entries));
        else {
            r->art.poses_set = a[1] != Py_None;
            r->art.poses = std::move(entries);
            r->art.unrepresentable = false;
        }
    }
    if (a[2] != nullptr) {
        std::vector<cb::ArtTransition> trs;
        if (a[2] != Py_None && read_transition_map(a[2], &trs) < 0) return nullptr;
        if (row)
            cb::mirror().set_art_transitions(h, a[2] != Py_None, std::move(trs));
        else {
            r->art.transitions_set = a[2] != Py_None;
            r->art.transitions = std::move(trs);
            r->art.unrepresentable = false;
        }
    }
    Py_RETURN_NONE;
}

PyObject* py_detachable_for(PyObject*, PyObject* leaf) {
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    if (leaf == Py_None) return d;
    const int truth = PyObject_IsTrue(leaf);
    if (truth <= 0) {
        if (truth < 0) Py_CLEAR(d);
        return d;
    }
    std::string key;
    if (lower_of(leaf, &key) < 0) {
        Py_DECREF(d);
        return nullptr;
    }
    if (const auto* parts = parts_of(key))
        for (PyObject* po : *parts) {
            const PartRecord& r = *reinterpret_cast<PartObject*>(po)->rec;
            if (!r.detach_set) continue;
            PyObject* k = str_of(r.name);
            PyObject* v = PyFloat_FromDouble(r.detach);
            if (k == nullptr || v == nullptr || PyDict_SetItem(d, k, v) < 0) {
                Py_XDECREF(k);
                Py_XDECREF(v);
                Py_DECREF(d);
                return nullptr;
            }
            Py_DECREF(k);
            Py_DECREF(v);
        }
    return d;
}

PyObject* py_part_transform_point(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kw) {
    static const char* const names[] = {"ship", "point", "part", "authored", "prop", nullptr};
    PyObject* a[5];
    if (parse("part_transform_point", args, nargs, kw, names, 2, a) < 0) return nullptr;
    int authored = 1;
    if (a[3] != nullptr) {
        authored = PyObject_IsTrue(a[3]);
        if (authored < 0) return nullptr;
    }
    int err = 0;
    const auto found =
        live_part(a[0], a[2], a[1], authored != 0, a[4], &err, "part_transform_point");
    if (err < 0) return nullptr;
    if (!found) {
        Py_INCREF(a[1]);
        return a[1];
    }
    Pose pose;
    if (pose_for_name(a[0], *found, &pose) < 0) return nullptr;
    if (is_identity(pose, 1e-9)) {
        Py_INCREF(a[1]);
        return a[1];
    }
    V3 point;
    if (read_v3(a[1], &point) < 0) return nullptr;
    return make_v3(pose_apply(pose, point));
}

PyObject* opt_str(const std::optional<std::string>& s) {
    if (!s) Py_RETURN_NONE;
    return str_of(*s);
}

// art_live_part(ship, name, point, authored=True, prop=None): the deleted
// articulation._live_part, for a test's part pick.
PyObject* py_live_part(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"ship", "name", "point", "authored", "prop", nullptr};
    PyObject* a[5];
    if (parse("art_live_part", args, nargs, kw, names, 3, a) < 0) return nullptr;
    int authored = 1;
    if (a[3] != nullptr) {
        authored = PyObject_IsTrue(a[3]);
        if (authored < 0) return nullptr;
    }
    int err = 0;
    const auto found = live_part(a[0], a[1], a[2], authored != 0, a[4], &err, "art_live_part");
    if (err < 0) return nullptr;
    return opt_str(found);
}

PyObject* py_part_transform_vector(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "part_transform_vector(ship, vec, part_name)");
        return nullptr;
    }
    int err = 0;
    const auto found =
        live_part(args[0], args[2], nullptr, true, nullptr, &err, "part_transform_vector");
    if (err < 0) return nullptr;
    if (!found) {
        Py_INCREF(args[1]);
        return args[1];
    }
    Pose pose;
    if (pose_for_name(args[0], *found, &pose) < 0) return nullptr;
    if (is_identity(pose, 1e-9)) {
        Py_INCREF(args[1]);
        return args[1];
    }
    V3 v;
    if (read_v3(args[1], &v) < 0) return nullptr;
    return make_v3(mat_vec(pose.R, v));
}

// ── Attribution (articulation / part_severance / physical_parents) ─────────

PyObject* boxes_dict(const std::vector<Box>* boxes) {
    PyObject* d = PyDict_New();
    if (d == nullptr || boxes == nullptr) return d;
    for (const Box& b : *boxes) {
        PyObject* k = str_of(b.name);
        PyObject* v = Py_BuildValue("((ddd)(ddd))", b.lo[0], b.lo[1], b.lo[2], b.hi[0], b.hi[1], b.hi[2]);
        if (k == nullptr || v == nullptr || PyDict_SetItem(d, k, v) < 0) {
            Py_XDECREF(k);
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(k);
        Py_DECREF(v);
    }
    return d;
}

// leaf arguments: Python's `if not leaf` then str(leaf).lower(). *empty
// for a falsy leaf. 0, or -1.
int leaf_arg(PyObject* leaf, std::string* out, bool* empty) {
    *empty = false;
    if (leaf == nullptr || leaf == Py_None) {
        *empty = true;
        return 0;
    }
    const int truth = PyObject_IsTrue(leaf);
    if (truth < 0) return -1;
    if (!truth) {
        *empty = true;
        return 0;
    }
    return lower_of(leaf, out);
}

PyObject* py_part_boxes_for(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"leaf", "iid", nullptr};
    PyObject* a[2];
    if (parse("part_boxes_for", args, nargs, kw, names, 1, a) < 0) return nullptr;
    std::string leaf;
    bool empty = false;
    if (leaf_arg(a[0], &leaf, &empty) < 0) return nullptr;
    if (empty) return PyDict_New();
    if (a[1] != nullptr && a[1] != Py_None && main_only_door("part_boxes_for") < 0) return nullptr;
    int err = 0;
    const std::vector<Box>* boxes = part_boxes(leaf, a[1], &err);
    if (err < 0) return nullptr;
    return boxes_dict(boxes);
}

PyObject* py_leaf_model(PyObject*, PyObject* leaf) {
    std::string key;
    bool empty = false;
    if (leaf_arg(leaf, &key, &empty) < 0) return nullptr;
    if (empty) Py_RETURN_NONE;
    const LeafGeom* g = geom_find(key);
    if (g == nullptr || !g->model_set) Py_RETURN_NONE;
    return PyLong_FromUnsignedLongLong(g->model);
}

int point_arg(PyObject* p, V3* out) {
    for (int i = 0; i < 3; ++i) {
        PyObject* item = PySequence_GetItem(p, i);
        if (item == nullptr) return -1;
        const int rc = to_float(item, &(*out)[i]);
        Py_DECREF(item);
        if (rc < 0) return -1;
    }
    return 0;
}

PyObject* py_part_for_point(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"leaf", "point", "iid", nullptr};
    PyObject* a[3];
    if (parse("part_for_point", args, nargs, kw, names, 2, a) < 0) return nullptr;
    std::string leaf;
    bool empty = false;
    if (leaf_arg(a[0], &leaf, &empty) < 0) return nullptr;
    if (empty) Py_RETURN_NONE;
    V3 p;
    if (read_v3(a[1], &p) < 0) return nullptr;
    int err = 0;
    const auto r = part_for_point(leaf, p, a[2], &err);
    if (err < 0) return nullptr;
    return opt_str(r);
}

PyObject* py_part_for_mount(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"leaf", "point", "iid", nullptr};
    PyObject* a[3];
    if (parse("part_for_mount", args, nargs, kw, names, 2, a) < 0) return nullptr;
    std::string leaf;
    bool empty = false;
    if (leaf_arg(a[0], &leaf, &empty) < 0) return nullptr;
    if (empty) Py_RETURN_NONE;
    V3 p;
    if (point_arg(a[1], &p) < 0) return nullptr;
    int err = 0;
    const auto r = part_for_mount(leaf, p, a[2], &err);
    if (err < 0) return nullptr;
    return opt_str(r);
}

PyObject* py_part_for_live_point(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kw) {
    static const char* const names[] = {"ship", "point", "iid", nullptr};
    PyObject* a[3];
    if (parse("part_for_live_point", args, nargs, kw, names, 2, a) < 0) return nullptr;
    std::string leaf;
    if (leaf_for_str(a[0], &leaf, "part_for_live_point") < 0) return nullptr;
    V3 p;
    if (read_v3(a[1], &p) < 0) return nullptr;
    int err = 0;
    const auto plain = leaf.empty() ? std::nullopt : part_for_point(leaf, p, a[2], &err);
    if (err < 0) return nullptr;
    if (plain) return str_of(*plain);
    std::vector<std::string> names_now;
    if (posed_names(a[0], &names_now, "part_for_live_point") < 0) return nullptr;
    for (const std::string& name : names_now) {
        Pose pose;
        if (pose_for_name(a[0], name, &pose) < 0) return nullptr;
        if (is_identity(pose, 1e-9)) continue;  // identity: `plain` answered
        const V3 rest = inverse_apply(pose, p);
        const auto r = leaf.empty() ? std::nullopt : part_for_point(leaf, rest, a[2], &err);
        if (err < 0) return nullptr;
        if (r && *r == name) return str_of(name);
    }
    Py_RETURN_NONE;
}

PyObject* py_explicit_parent(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "explicit_parent(leaf, prop)");
        return nullptr;
    }
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    return explicit_parent(leaf, args[1]);
}

PyObject* py_is_missing(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "is_missing(leaf, name)");
        return nullptr;
    }
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    int err = 0;
    const bool m = is_missing(leaf, args[1], &err);
    if (err < 0) return nullptr;
    return PyBool_FromLong(m);
}

PyObject* py_part_for_property(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"leaf", "prop", "point", "iid", nullptr};
    PyObject* a[4];
    if (parse("part_for_property", args, nargs, kw, names, 3, a) < 0) return nullptr;
    std::string leaf;
    if (lower_of(a[0], &leaf) < 0) return nullptr;
    V3 p;
    if (point_arg(a[2], &p) < 0) return nullptr;
    int err = 0;
    std::optional<std::string> r;
    if (a[1] == Py_None) {
        if (!leaf.empty()) r = part_for_mount(leaf, p, a[3], &err);
    } else {
        r = part_for_property(leaf, a[1], p, a[3], &err);
    }
    if (err < 0) return nullptr;
    return opt_str(r);
}

PyObject* py_source_for(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "source_for(leaf, prop)");
        return nullptr;
    }
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    PyObject* name = explicit_parent(leaf, args[1]);
    if (name == nullptr) return nullptr;
    if (name == Py_None) {
        Py_DECREF(name);
        return PyUnicode_FromString("auto");
    }
    int err = 0;
    const bool missing = is_missing(leaf, name, &err);
    Py_DECREF(name);
    if (err < 0) return nullptr;
    return PyUnicode_FromString(missing ? "missing" : "set");
}

PyObject* py_set_preview(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "set_preview(leaf, overrides)");
        return nullptr;
    }
    if (main_only_door("set_preview") < 0) return nullptr;
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    PyObject* d = PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyDict_Type), args[1]);
    if (d == nullptr) return nullptr;
    std::vector<std::pair<std::string, std::optional<std::string>>> overlay;
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    while (PyDict_Next(d, &pos, &k, &v)) {
        const auto ks = utf8_of(k);
        const auto vs = utf8_of(v);
        if (!ks || (v != Py_None && !vs)) {
            Py_DECREF(d);
            PyErr_SetString(PyExc_TypeError,
                            "set_preview: {property name: part name or None}");
            return nullptr;
        }
        overlay.emplace_back(*ks, v == Py_None ? std::nullopt : vs);
    }
    Py_DECREF(d);
    LeafGeom& g = (*g_geom)[leaf];
    g.preview_set = true;
    g.preview = std::move(overlay);
    if (bump_part_gen() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_clear_preview(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "clear_preview(leaf=None)");
        return nullptr;
    }
    if (main_only_door("clear_preview") < 0) return nullptr;
    if (nargs == 0 || args[0] == Py_None) {
        for (auto& [leaf, g] : *g_geom) {
            g.preview_set = false;
            g.preview.clear();
        }
    } else {
        std::string leaf;
        if (lower_of(args[0], &leaf) < 0) return nullptr;
        if (LeafGeom* g = geom_find(leaf)) {
            g->preview_set = false;
            g->preview.clear();
        }
    }
    if (bump_part_gen() < 0) return nullptr;
    Py_RETURN_NONE;
}

// art_preview(leaf): the SPV's overlay for `leaf` as a dict, or None (TEST
// read: the deleted physical_parents._preview.get(leaf)).
PyObject* py_preview(PyObject*, PyObject* leaf) {
    std::string key;
    if (lower_of(leaf, &key) < 0) return nullptr;
    const LeafGeom* g = geom_find(key);
    if (g == nullptr || !g->preview_set) Py_RETURN_NONE;
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const auto& [k, v] : g->preview) {
        PyObject* ko = str_of(k);
        PyObject* vo = opt_str(v);
        if (ko == nullptr || vo == nullptr || PyDict_SetItem(d, ko, vo) < 0) {
            Py_XDECREF(ko);
            Py_XDECREF(vo);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(ko);
        Py_DECREF(vo);
    }
    return d;
}

// physical_parents.reset: the preview and the warned set gone.
PyObject* py_parents_reset(PyObject*, PyObject*) {
    if (main_only_door("physical_parents.reset") < 0) return nullptr;
    for (auto& [leaf, g] : *g_geom) {
        g.preview_set = false;
        g.preview.clear();
    }
    g_warned->clear();
    if (bump_part_gen() < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── TEST seams over the attribution table (the deleted dicts' writes) ──────

// art_set_leaf_boxes(leaf, boxes): a leaf's derived boxes as a dict
// {name: (lo, hi)} (None: forgotten); no generation bump.
PyObject* py_set_leaf_boxes(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1).
    if (main_only_door("art_set_leaf_boxes") < 0) return nullptr;
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "art_set_leaf_boxes(leaf, boxes)");
        return nullptr;
    }
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    if (args[1] == Py_None) {
        if (LeafGeom* g = geom_find(leaf)) {
            g->boxes_set = false;
            g->boxes.clear();
        }
        Py_RETURN_NONE;
    }
    PyObject* items = PyMapping_Items(args[1]);
    if (items == nullptr) return nullptr;
    std::vector<Box> boxes;
    const Py_ssize_t n = PyList_GET_SIZE(items);
    for (Py_ssize_t i = 0; i < n; ++i) {
        PyObject* kv = PyList_GET_ITEM(items, i);
        const auto name = utf8_of(PyTuple_GET_ITEM(kv, 0));
        Box b;
        PyObject* lo = name ? PySequence_GetItem(PyTuple_GET_ITEM(kv, 1), 0) : nullptr;
        PyObject* hi = name ? PySequence_GetItem(PyTuple_GET_ITEM(kv, 1), 1) : nullptr;
        const bool ok = lo && hi && read_v3(lo, &b.lo) == 0 && read_v3(hi, &b.hi) == 0;
        Py_XDECREF(lo);
        Py_XDECREF(hi);
        if (!ok) {
            Py_DECREF(items);
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_TypeError, "art_set_leaf_boxes: {name: (lo, hi)}");
            return nullptr;
        }
        b.name = *name;
        boxes.push_back(std::move(b));
    }
    Py_DECREF(items);
    LeafGeom& g = (*g_geom)[leaf];
    g.boxes_set = true;
    g.boxes = std::move(boxes);
    Py_RETURN_NONE;
}

// art_learn_leaf(leaf, model=None, boxes=None): what a realize learns
// (part_boxes_for(leaf, iid)'s two steps), from values: a model handle kept
// when the leaf has none yet and it is nonzero, boxes {name: (lo, hi)}
// kept when the leaf has none yet and they are not empty, each bumping the
// part-slot generation. TEST seam: headless there is no render instance.
PyObject* py_learn_leaf(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    static const char* const names[] = {"leaf", "model", "boxes", nullptr};
    PyObject* a[3];
    if (parse("art_learn_leaf", args, nargs, kw, names, 1, a) < 0) return nullptr;
    if (main_only_door("art_learn_leaf") < 0) return nullptr;
    std::string leaf;
    if (lower_of(a[0], &leaf) < 0) return nullptr;
    if (a[1] != nullptr && a[1] != Py_None) {
        const unsigned long long h = PyLong_AsUnsignedLongLong(a[1]);
        if (h == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
        LeafGeom* g = geom_find(leaf);
        if (h != 0 && (g == nullptr || !g->model_set)) {
            LeafGeom& w = (*g_geom)[leaf];
            w.model_set = true;
            w.model = h;
            if (bump_part_gen() < 0) return nullptr;
        }
    }
    if (a[2] != nullptr && a[2] != Py_None) {
        LeafGeom* g = geom_find(leaf);
        if (g == nullptr || !g->boxes_set) {
            PyObject* items = PyMapping_Items(a[2]);
            if (items == nullptr) return nullptr;
            std::vector<Box> boxes;
            const Py_ssize_t n = PyList_GET_SIZE(items);
            for (Py_ssize_t i = 0; i < n; ++i) {
                PyObject* kv = PyList_GET_ITEM(items, i);
                const auto name = utf8_of(PyTuple_GET_ITEM(kv, 0));
                Box b;
                PyObject* lo = name ? PySequence_GetItem(PyTuple_GET_ITEM(kv, 1), 0) : nullptr;
                PyObject* hi = name ? PySequence_GetItem(PyTuple_GET_ITEM(kv, 1), 1) : nullptr;
                const bool ok = lo && hi && read_v3(lo, &b.lo) == 0 && read_v3(hi, &b.hi) == 0;
                Py_XDECREF(lo);
                Py_XDECREF(hi);
                if (!ok) {
                    Py_DECREF(items);
                    if (!PyErr_Occurred())
                        PyErr_SetString(PyExc_TypeError, "art_learn_leaf: boxes {name: (lo, hi)}");
                    return nullptr;
                }
                b.name = *name;
                boxes.push_back(std::move(b));
            }
            Py_DECREF(items);
            if (!boxes.empty()) {
                LeafGeom& w = (*g_geom)[leaf];
                w.boxes_set = true;
                w.boxes = std::move(boxes);
                if (bump_part_gen() < 0) return nullptr;
            }
        }
    }
    Py_RETURN_NONE;
}

// art_set_leaf_model(leaf, handle): the leaf's model handle (None:
// forgotten); no generation bump.
PyObject* py_set_leaf_model(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1).
    if (main_only_door("art_set_leaf_model") < 0) return nullptr;
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "art_set_leaf_model(leaf, handle)");
        return nullptr;
    }
    std::string leaf;
    if (lower_of(args[0], &leaf) < 0) return nullptr;
    if (args[1] == Py_None) {
        if (LeafGeom* g = geom_find(leaf)) {
            g->model_set = false;
            g->model = 0;
        }
        Py_RETURN_NONE;
    }
    const unsigned long long h = PyLong_AsUnsignedLongLong(args[1]);
    if (h == static_cast<unsigned long long>(-1) && PyErr_Occurred()) return nullptr;
    LeafGeom& g = (*g_geom)[leaf];
    g.model_set = true;
    g.model = h;
    Py_RETURN_NONE;
}

// art_set_mount_part(leaf, point, name): an authored point's answer, as
// the model would have given it (the table pushed by hand).
PyObject* py_set_mount_part(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (main_only_door("art_set_mount_part") < 0) return nullptr;  // first (slice 1.3)
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "art_set_mount_part(leaf, point, name)");
        return nullptr;
    }
    std::string leaf;
    V3 p;
    if (lower_of(args[0], &leaf) < 0 || point_arg(args[1], &p) < 0) return nullptr;
    const auto name = utf8_of(args[2]);
    if (!name) {
        PyErr_SetString(PyExc_TypeError, "art_set_mount_part: the part name is a str");
        return nullptr;
    }
    (*g_geom)[leaf].mounts[{round6(p[0]), round6(p[1]), round6(p[2])}] = *name;
    Py_RETURN_NONE;
}

// art_mount_parts(): {(leaf, rounded point): name}, the table's answers.
PyObject* py_mount_parts(PyObject*, PyObject*) {
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (const auto& [leaf, g] : *g_geom)
        for (const auto& [k, name] : g.mounts) {
            PyObject* key = Py_BuildValue("(s(ddd))", leaf.c_str(), k[0], k[1], k[2]);
            PyObject* v = str_of(name);
            if (key == nullptr || v == nullptr || PyDict_SetItem(d, key, v) < 0) {
                Py_XDECREF(key);
                Py_XDECREF(v);
                Py_DECREF(d);
                return nullptr;
            }
            Py_DECREF(key);
            Py_DECREF(v);
        }
    return d;
}

// art_attribution_forget(models=True, mounts=True, boxes=False): the
// conftest's per-test reset of the process-lifetime caches.
PyObject* py_attribution_forget(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (main_only_door("art_attribution_forget") < 0) return nullptr;  // first (slice 1.3)
    static const char* const names[] = {"models", "mounts", "boxes", "leaf", nullptr};
    PyObject* a[4];
    if (parse("art_attribution_forget", args, nargs, kw, names, 0, a) < 0) return nullptr;
    const auto flag = [](PyObject* o, bool d) { return o == nullptr ? d : PyObject_IsTrue(o) > 0; };
    const bool models = flag(a[0], true), mounts = flag(a[1], true), boxes = flag(a[2], false);
    std::optional<std::string> only;
    if (a[3] != nullptr && a[3] != Py_None) {
        std::string l;
        if (lower_of(a[3], &l) < 0) return nullptr;
        only = l;
    }
    for (auto& [leaf, g] : *g_geom) {
        if (only && leaf != *only) continue;
        if (models) {
            g.model_set = false;
            g.model = 0;
        }
        if (mounts) g.mounts.clear();
        if (boxes) {
            g.boxes_set = false;
            g.boxes.clear();
        }
    }
    Py_RETURN_NONE;
}

// art_part_members(part): TEST ONLY, the template's record as a dict
// (the deleted `_poses`, `_angles`, `_pivot`, `_axis`, ...).
PyObject* py_part_members(PyObject*, PyObject* part) {
    const PartRecord* r = rec_of(part);
    if (r == nullptr) return nullptr;
    PyObject* poses = PyDict_New();
    PyObject* angles = PyDict_New();
    if (poses == nullptr || angles == nullptr) {
        Py_XDECREF(poses);
        Py_XDECREF(angles);
        return nullptr;
    }
    for (int s = 0; s < kStates; ++s) {
        if (r->pose_set[s]) {
            const double* p = r->pose6[s];
            PyObject* v = Py_BuildValue("(dddddd)", p[0], p[1], p[2], p[3], p[4], p[5]);
            if (v == nullptr || PyDict_SetItemString(poses, kStateNames[s], v) < 0) {
                Py_XDECREF(v);
                Py_DECREF(poses);
                Py_DECREF(angles);
                return nullptr;
            }
            Py_DECREF(v);
        }
        if (r->angle_set[s]) {
            PyObject* v = PyFloat_FromDouble(r->angle[s]);
            if (v == nullptr || PyDict_SetItemString(angles, kStateNames[s], v) < 0) {
                Py_XDECREF(v);
                Py_DECREF(poses);
                Py_DECREF(angles);
                return nullptr;
            }
            Py_DECREF(v);
        }
    }
    PyObject* anchor = Py_None;
    Py_INCREF(anchor);
    if (r->anchor_set) {
        Py_DECREF(anchor);
        anchor = make_v3(r->anchor);
    }
    PyObject* detach = Py_None;
    Py_INCREF(detach);
    if (r->detach_set) {
        Py_DECREF(detach);
        detach = PyFloat_FromDouble(r->detach);
    }
    PyObject* out = Py_BuildValue("{s:s#,s:(ddd),s:(ddd),s:N,s:N,s:N,s:N,s:d}", "name",
                                  r->name.data(), static_cast<Py_ssize_t>(r->name.size()), "pivot",
                                  r->pivot[0], r->pivot[1], r->pivot[2], "axis", r->axis[0],
                                  r->axis[1], r->axis[2], "poses", poses, "angles", angles,
                                  "anchor", anchor, "detach", detach, "transition", r->transition);
    return out;
}

PyMethodDef kMethods[] = {
    // part_pose
    {"part_pose_euler_to_matrix", cxx_errors::meth<&py_euler_to_matrix>(), METH_FASTCALL | METH_KEYWORDS,
     "euler_to_matrix(rx, ry, rz): R = Rz . Ry . Rx, degrees (part_pose.py)."},
    {"part_pose_matrix_to_euler", cxx_errors::meth<&py_matrix_to_euler>(), METH_O,
     "matrix_to_euler(R): its inverse, degrees (part_pose.py)."},
    {"part_pose_from6", cxx_errors::meth<&py_pose_from6>(), METH_O, "pose_from6(p6) (part_pose.py)."},
    {"part_pose_to6", cxx_errors::meth<&py_pose_to6>(), METH_O, "pose_to6(pose) (part_pose.py)."},
    {"part_pose_apply", cxx_errors::meth<&py_apply>(), METH_FASTCALL | METH_KEYWORDS,
     "apply(pose, x): R.x + t (part_pose.py)."},
    {"part_pose_apply_vector", cxx_errors::meth<&py_apply_vector>(), METH_FASTCALL | METH_KEYWORDS,
     "apply_vector(pose, v): R.v (part_pose.py)."},
    {"part_pose_inverse_apply", cxx_errors::meth<&py_inverse_apply>(), METH_FASTCALL | METH_KEYWORDS,
     "inverse_apply(pose, x): R^T.(x - t) (part_pose.py)."},
    {"part_pose_is_identity", cxx_errors::meth<&py_is_identity>(), METH_FASTCALL | METH_KEYWORDS,
     "is_identity(pose, eps=1e-9) (part_pose.py)."},
    {"part_pose_hinge_pose", cxx_errors::meth<&py_hinge_pose>(), METH_FASTCALL | METH_KEYWORDS,
     "hinge_pose(pivot, axis, degrees): the legacy hinge (part_pose.py)."},
    {"part_pose_interpolate", cxx_errors::meth<&py_interpolate>(), METH_FASTCALL | METH_KEYWORDS,
     "interpolate(pose0, pose1, anchor, u): the swing (part_pose.py)."},
    {"part_pose_matrix4_model", cxx_errors::meth<&py_matrix4_model>(), METH_FASTCALL | METH_KEYWORDS,
     "matrix4_model(pose, model_to_ship): column-major 4x4, MODEL units (part_pose.py)."},
    // the rig store
    {"art_rig_snapshot", cxx_errors::meth<&py_rig_snapshot>(), METH_FASTCALL,
     "art_rig_snapshot(leaf, values): snapshot_for_leaf (articulated_part.py)."},
    {"art_rig_set", cxx_errors::meth<&py_rig_set>(), METH_FASTCALL,
     "art_rig_set(leaf, parts): a raw store write and its push (TEST seam, restore)."},
    {"art_rig_parts", cxx_errors::meth<&py_rig_parts>(), METH_O, "art_rig_parts(leaf): parts_for_leaf."},
    {"art_rig_store", cxx_errors::meth<&py_rig_store>(), METH_NOARGS, "art_rig_store(): {leaf: parts}, a copy."},
    {"art_rig_restore", cxx_errors::meth<&py_rig_restore>(), METH_O, "art_rig_restore(snapshot): restore."},
    {"art_rig_reset", cxx_errors::meth<&py_rig_reset>(), METH_NOARGS, "art_rig_reset(): reset."},
    {"art_rig_generation", cxx_errors::meth<&py_rig_generation>(), METH_NOARGS, "art_rig_generation(): generation()."},
    {"art_rig_push_all", cxx_errors::meth<&py_rig_push_all>(), METH_NOARGS,
     "art_rig_push_all(): every rig and the dev override into the mirror (configure)."},
    // the dev override, the leaf, the state
    {"art_set_dev_override", cxx_errors::meth<&py_set_dev_override>(), METH_O, "set_dev_override(state)."},
    {"art_dev_override", cxx_errors::meth<&py_dev_override>(), METH_NOARGS, "dev_override()."},
    {"art_dev_override_code", cxx_errors::meth<&py_dev_override_code>(), METH_NOARGS,
     "The dev override as the mirror's global holds it (-1: none)."},
    {"art_leaf", cxx_errors::meth<&py_leaf>(), METH_O, "art_leaf(ship): the ship's leaf as written, or None."},
    {"art_set_leaf", cxx_errors::meth<&py_set_leaf>(), METH_FASTCALL,
     "art_set_leaf(ship, leaf): the ship's leaf (None: not resolved)."},
    {"art_leaf_for", cxx_errors::meth<&py_leaf_for>(), METH_O, "leaf_for(ship)."},
    {"art_posed_part_names", cxx_errors::meth<&py_posed_part_names>(), METH_O, "posed_part_names(ship)."},
    {"art_pose_for_part", cxx_errors::meth<&py_pose_for_part>(), METH_FASTCALL, "pose_for_part(ship, part)."},
    {"art_poses", cxx_errors::meth<&py_poses>(), METH_O, "art_poses(ship): {name: pose}, or None (absent)."},
    {"art_transitions", cxx_errors::meth<&py_transitions>(), METH_O,
     "art_transitions(ship): {name: (pose0, state, u, duration)}, or None."},
    {"art_transitions_of", cxx_errors::meth<&py_transitions_of>(), METH_O, "transitions_of(ship): a fresh dict."},
    {"art_time_to_reach", cxx_errors::meth<&py_time_to_reach>(), METH_FASTCALL, "time_to_reach(ship, state)."},
    {"art_target_pose", cxx_errors::meth<&py_target_pose>(), METH_FASTCALL, "target_pose(part, state)."},
    {"art_force_pose", cxx_errors::meth<&py_force_pose>(), METH_FASTCALL, "force_pose(ship, state)."},
    {"art_force_part_pose", cxx_errors::meth<&py_force_part_pose>(), METH_FASTCALL,
     "force_part_pose(ship, part_name, pose)."},
    {"art_force_state_poses", cxx_errors::meth<&py_force_state_poses>(), METH_FASTCALL,
     "force_state_poses(ship, poses_by_name)."},
    {"art_state_put", cxx_errors::meth<&py_state_put>(), METH_FASTCALL | METH_KEYWORDS,
     "art_state_put(ship, poses=..., transitions=...): raw whole-value writes (TEST ONLY)."},
    {"art_detachable_for", cxx_errors::meth<&py_detachable_for>(), METH_O, "detachable_for(leaf)."},
    {"art_part_transform_point", cxx_errors::meth<&py_part_transform_point>(), METH_FASTCALL | METH_KEYWORDS,
     "part_transform_point(ship, point, part=None, authored=True, prop=None)."},
    {"art_live_part", cxx_errors::meth<&py_live_part>(), METH_FASTCALL | METH_KEYWORDS,
     "art_live_part(ship, name, point, authored=True, prop=None): the posable, not-detached "
     "part `name` or the point's (TEST seam: the deleted articulation._live_part)."},
    {"art_part_transform_vector", cxx_errors::meth<&py_part_transform_vector>(), METH_FASTCALL,
     "part_transform_vector(ship, vec, part_name)."},
    // attribution
    {"art_part_boxes_for", cxx_errors::meth<&py_part_boxes_for>(), METH_FASTCALL | METH_KEYWORDS,
     "part_boxes_for(leaf, iid=None)."},
    {"art_leaf_model", cxx_errors::meth<&py_leaf_model>(), METH_O, "leaf_model(leaf)."},
    {"art_part_for_point", cxx_errors::meth<&py_part_for_point>(), METH_FASTCALL | METH_KEYWORDS,
     "part_for_point(leaf, point, iid=None): the box rule."},
    {"art_part_for_mount", cxx_errors::meth<&py_part_for_mount>(), METH_FASTCALL | METH_KEYWORDS,
     "part_for_mount(leaf, point, iid=None)."},
    {"art_part_for_live_point", cxx_errors::meth<&py_part_for_live_point>(), METH_FASTCALL | METH_KEYWORDS,
     "part_for_live_point(ship, point, iid=None)."},
    {"art_explicit_parent", cxx_errors::meth<&py_explicit_parent>(), METH_FASTCALL,
     "explicit_parent(leaf, prop)."},
    {"art_is_missing", cxx_errors::meth<&py_is_missing>(), METH_FASTCALL, "is_missing(leaf, name)."},
    {"art_part_for_property", cxx_errors::meth<&py_part_for_property>(), METH_FASTCALL | METH_KEYWORDS,
     "part_for_property(leaf, prop, point, iid=None)."},
    {"art_source_for", cxx_errors::meth<&py_source_for>(), METH_FASTCALL, "source_for(leaf, prop)."},
    {"art_set_preview", cxx_errors::meth<&py_set_preview>(), METH_FASTCALL, "set_preview(leaf, overrides)."},
    {"art_clear_preview", cxx_errors::meth<&py_clear_preview>(), METH_FASTCALL, "clear_preview(leaf=None)."},
    {"art_parents_reset", cxx_errors::meth<&py_parents_reset>(), METH_NOARGS, "physical_parents.reset()."},
    {"art_preview", cxx_errors::meth<&py_preview>(), METH_O,
     "art_preview(leaf): the SPV's overlay for the leaf, or None (TEST read)."},
    // TEST seams
    {"art_set_leaf_boxes", cxx_errors::meth<&py_set_leaf_boxes>(), METH_FASTCALL,
     "art_set_leaf_boxes(leaf, boxes): a leaf's boxes (TEST seam)."},
    {"art_learn_leaf", cxx_errors::meth<&py_learn_leaf>(), METH_FASTCALL | METH_KEYWORDS,
     "art_learn_leaf(leaf, model=None, boxes=None): what a realize learns, from values "
     "(TEST seam)."},
    {"art_set_leaf_model", cxx_errors::meth<&py_set_leaf_model>(), METH_FASTCALL,
     "art_set_leaf_model(leaf, handle): a leaf's model handle (TEST seam)."},
    {"art_set_mount_part", cxx_errors::meth<&py_set_mount_part>(), METH_FASTCALL,
     "art_set_mount_part(leaf, point, name): an authored point's answer (TEST seam)."},
    {"art_mount_parts", cxx_errors::meth<&py_mount_parts>(), METH_NOARGS, "art_mount_parts(): the cached answers."},
    {"art_attribution_forget", cxx_errors::meth<&py_attribution_forget>(), METH_FASTCALL | METH_KEYWORDS,
     "art_attribution_forget(models=True, mounts=True, boxes=False, leaf=None) (TEST seam)."},
    {"art_part_members", cxx_errors::meth<&py_part_members>(), METH_O,
     "art_part_members(part): the template's record (TEST ONLY)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ── The method table's C functions ─────────────────────────────────────────

namespace {

int setter_v3(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw,
              const char* fn, V3 PartRecord::* field, bool* flag) {
    if (exact(fn, nargs, kw, 3) < 0) return -1;
    PartRecord* r = wrec_of(self, fn);
    if (r == nullptr) return -1;
    V3 v;
    for (int i = 0; i < 3; ++i)
        if (to_float(args[i], &v[i]) < 0) return -1;
    r->*field = v;
    if (flag != nullptr) *flag = true;
    return repush_holding(self);
}

}  // namespace

PyObject* set_pivot(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (setter_v3(self, args, nargs, kw, "SetPivot", &PartRecord::pivot, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_axis(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (setter_v3(self, args, nargs, kw, "SetAxis", &PartRecord::axis, nullptr) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_anchor(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    bool set = r->anchor_set;
    if (setter_v3(self, args, nargs, kw, "SetAnchor", &PartRecord::anchor, &set) < 0) {
        return nullptr;
    }
    r->anchor_set = set;
    Py_RETURN_NONE;
}

PyObject* set_state_angle(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("SetStateAngle", nargs, kw, 2) < 0) return nullptr;
    const int s = require_state(args[0]);
    if (s < 0) return nullptr;
    PartRecord* r = wrec_of(self, "SetStateAngle");
    if (r == nullptr) return nullptr;
    double deg;
    if (to_float(args[1], &deg) < 0) return nullptr;
    r->angle[s] = deg;
    r->angle_set[s] = true;
    if (repush_holding(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_detach_fraction(PyObject* self, PyObject* v) {
    PartRecord* r = wrec_of(self, "SetDetachFraction");
    if (r == nullptr) return nullptr;
    double f;
    if (to_float(v, &f) < 0) return nullptr;
    r->detach = f;
    r->detach_set = true;
    Py_RETURN_NONE;
}

PyObject* set_break_fraction(PyObject* self, PyObject* v) {
    PartRecord* r = wrec_of(self, "SetBreakFraction");
    if (r == nullptr) return nullptr;
    double f;
    if (to_float(v, &f) < 0) return nullptr;
    r->detach = f;
    r->detach_set = true;
    Py_RETURN_NONE;
}

PyObject* get_name(PyObject* self, PyObject*) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    return str_of(r->name);
}

PyObject* set_transition_seconds(PyObject* self, PyObject* v) {
    PartRecord* r = wrec_of(self, "SetTransitionSeconds");
    if (r == nullptr) return nullptr;
    double f;
    if (to_float(v, &f) < 0) return nullptr;
    r->transition = f;
    if (repush_holding(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_state_pose(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kw) {
    if (exact("SetStatePose", nargs, kw, 7) < 0) return nullptr;
    const int s = require_state(args[0]);
    if (s < 0) return nullptr;
    PartRecord* r = wrec_of(self, "SetStatePose");
    if (r == nullptr) return nullptr;
    double v[6];
    for (int i = 0; i < 6; ++i)
        if (to_float(args[1 + i], &v[i]) < 0) return nullptr;
    for (int i = 0; i < 6; ++i) r->pose6[s][i] = v[i];
    r->pose_set[s] = true;
    if (repush_holding(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

// `state in self._poses` for a dict: a non-str hashes (TypeError for an
// unhashable one) and matches nothing.
int state_lookup(PyObject* state) {
    const int s = state_index(state);
    if (s >= 0) return s;
    if (PyObject_Hash(state) == -1 && PyErr_Occurred()) return -2;
    return -1;
}

PyObject* pose6_for(PyObject* self, PyObject* state) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    const int s = state_lookup(state);
    if (s == -2) return nullptr;
    if (s < 0) Py_RETURN_NONE;
    if (r->pose_set[s]) {
        const double* p = r->pose6[s];
        return Py_BuildValue("(dddddd)", p[0], p[1], p[2], p[3], p[4], p[5]);
    }
    if (r->angle_set[s]) {
        Raise raise = Raise::none;
        const Pose p = hinge_pose(r->pivot, r->axis, r->angle[s], &raise);
        if (raise != Raise::none) {
            set_raise(raise);
            return nullptr;
        }
        double v[6];
        pose_to6(p, v);
        return Py_BuildValue("(dddddd)", v[0], v[1], v[2], v[3], v[4], v[5]);
    }
    Py_RETURN_NONE;
}

PyObject* pose_for(PyObject* self, PyObject* state) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    const int s = state_lookup(state);
    if (s == -2) return nullptr;
    Raise raise = Raise::none;
    const Pose p = pose_for_state(*r, s, &raise);
    if (raise != Raise::none) {
        set_raise(raise);
        return nullptr;
    }
    return make_pose(p);
}

PyObject* authored_states(PyObject* self, PyObject*) {
    const PartRecord* r = rec_of(self);
    if (r == nullptr) return nullptr;
    std::vector<int> states;
    for (int s = 0; s < kStates; ++s)
        if (r->pose_set[s] || r->angle_set[s]) states.push_back(s);
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(states.size()));
    if (t == nullptr) return nullptr;
    for (size_t i = 0; i < states.size(); ++i) {
        PyObject* s = PyUnicode_FromString(kStateNames[states[i]]);
        if (s == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(i), s);
    }
    return t;
}

int install(PyObject* module) {
    if (ready_part_type() < 0) return -1;
    Py_INCREF(&g_part_type);
    if (PyModule_AddObject(module, "ArticulatedPartBase", reinterpret_cast<PyObject*>(&g_part_type)) < 0) {
        Py_DECREF(&g_part_type);
        return -1;
    }
    PyObject* name = PyModule_GetNameObject(module);
    if (name == nullptr) return -1;
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d) {
        PyObject* fn = PyCFunction_NewEx(d, nullptr, name);
        if (fn == nullptr || PyModule_AddObject(module, d->ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(name);
            return -1;
        }
    }
    Py_DECREF(name);
    return 0;
}

PyObject* leaf_of(PyObject* ship) { return py_leaf_for(nullptr, ship); }
PyObject* detachable_of(PyObject* leaf) { return py_detachable_for(nullptr, leaf); }
PyObject* rig_parts_of(PyObject* leaf) { return py_rig_parts(nullptr, leaf); }
PyObject* time_to_reach(PyObject* ship, PyObject* state) {
    PyObject* const a[2] = {ship, state};
    return py_time_to_reach(nullptr, a, 2);
}
PyMethodDef* time_to_reach_def() {
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d)
        if (std::strcmp(d->ml_name, "art_time_to_reach") == 0) return d;
    return nullptr;
}
PyObject* live_point_part(PyObject* ship, PyObject* point, PyObject* iid) {
    PyObject* const a[3] = {ship, point, iid};
    return py_part_for_live_point(nullptr, a, 3, nullptr);
}
PyObject* property_part(PyObject* leaf, PyObject* prop, PyObject* point, PyObject* iid) {
    PyObject* const a[4] = {leaf, prop, point, iid};
    return py_part_for_property(nullptr, a, 4, nullptr);
}
PyObject* transform_point_of(PyObject* ship, PyObject* point, PyObject* prop) {
    PyObject* kw = Py_BuildValue("(s)", "prop");
    if (kw == nullptr) return nullptr;
    PyObject* args[3] = {ship, point, prop};
    PyObject* r = py_part_transform_point(nullptr, args, 2, kw);
    Py_DECREF(kw);
    return r;
}

PyObject* leaf_as_written(PyObject* ship) { return py_leaf(nullptr, ship); }
PyObject* poses_of(PyObject* ship) { return py_poses(nullptr, ship); }
PyObject* posed_part_names_of(PyObject* ship) { return py_posed_part_names(nullptr, ship); }
int pose_is_identity(PyObject* pose) {
    PyObject* r = py_is_identity(nullptr, &pose, 1, nullptr);
    if (r == nullptr) return -1;
    const int v = r == Py_True ? 1 : 0;
    Py_DECREF(r);
    return v;
}
PyObject* mount_part(PyObject* leaf, PyObject* point) {
    PyObject* const a[2] = {leaf, point};
    return py_part_for_mount(nullptr, a, 2, nullptr);
}
long dev_override_code() { return g_dev_override; }

}  // namespace dauntless::host::articulation
