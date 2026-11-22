// native/src/host/ship_motion_native.cc -- see ship_motion_native.h.
//
// The deleted Python (engine/appc/ships.py's motion methods, engine/appc/
// ship_motion.py's law and host_loop._PlayerControl.apply's flight), each
// step naming the line it stands for, every float computed as CPython
// computed it (this source is in DAUNTLESS_HOST_EXACT_FP_SOURCES:
// -ffp-contract=off). The turn math and the law are kernel M's own
// (motion_step.h motion_law), not a copy.
#include "ship_motion_native.h"

#include "app_rows.h"          // make_point_nothrow
#include "getters_internal.h"  // read_xform, exact_handle, store_failed, store_*_x
#include "native_base.h"
#include "objects_native.h"
#include "travel_native.h"

#include "dauntless/combat/impulse.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstdint>
#include <exception>
#include <stdexcept>
#include <vector>

namespace dauntless::host::ship_motion {
namespace {

namespace cb = dauntless::combat;
namespace ml = dauntless::combat::motion_law;
namespace mg = dauntless::host::method_getters::detail;
using cb::Vec3;
using ml::Mat3;

// _begin_turn_goal's one steer: `self._steer_turn_goal(1.0 / 60.0, max_aa)`.
constexpr double kSteerDt = 1.0 / 60.0;
// _PlayerControl's legacy fallbacks (a ship with no authored limits):
// TURN_RATE_RAD_PER_S, IMPULSE_UNIT, and REVERSE_FRACTION (the reverse key
// is impulse level 2 of 9 backwards, measured on stbc.exe).
constexpr double kTurnRate = 1.5;
constexpr double kImpulseUnit = 50.0;
constexpr double kReverseFraction = 2.0 / 9.0;
constexpr Vec3 kZero{0.0, 0.0, 0.0};

// ── Names ───────────────────────────────────────────────────────────────────

struct Names {
    PyObject *speed_setpoint, *av_setpoint, *av_fraction, *turn_goal, *owns,
        *current_speed, *cav, *drift, *motion_vel, *acceleration, *ies, *x, *y,
        *z, *as_tuple;
};

Names* names() {
    static Names n{};
    static bool ready = false;
    if (ready) return &n;
    const char* const s[] = {"_speed_setpoint",
                             "_target_angular_velocity_setpoint",
                             "_target_angular_velocity_fraction",
                             "_turn_goal",
                             "_turn_goal_owns_setpoint",
                             "_current_speed",
                             "_current_angular_velocity",
                             "_drift_velocity",
                             "_motion_vel",
                             "_acceleration",
                             "_impulse_engine_subsystem",
                             "x",
                             "y",
                             "z",
                             "as_tuple"};
    PyObject** slots[] = {&n.speed_setpoint, &n.av_setpoint, &n.av_fraction,
                          &n.turn_goal,      &n.owns,        &n.current_speed,
                          &n.cav,            &n.drift,       &n.motion_vel,
                          &n.acceleration,   &n.ies,         &n.x,
                          &n.y,              &n.z,           &n.as_tuple};
    for (size_t k = 0; k < sizeof(s) / sizeof(s[0]); ++k) {
        *slots[k] = PyUnicode_InternFromString(s[k]);
        if (*slots[k] == nullptr) return nullptr;
    }
    ready = true;
    return &n;
}

// ── Errors ──────────────────────────────────────────────────────────────────

// The law's PyError as the exception CPython raised there. nullptr.
PyObject* raise_law(const ml::PyError& e) {
    switch (e.raised) {
        case ml::Raise::ZeroDivision:
            PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
            break;
        case ml::Raise::Overflow: {
            PyObject* v = Py_BuildValue("(is)", 34, "Result too large");
            if (v != nullptr) {
                PyErr_SetObject(PyExc_OverflowError, v);
                Py_DECREF(v);
            }
            break;
        }
        case ml::Raise::Domain:
            PyErr_SetString(PyExc_ValueError, "math domain error");
            break;
    }
    return nullptr;
}

// A combat-library throw (a ref the mirror cannot name) as RuntimeError.
// -1.
int raise_cpp(const char* what, const std::exception& e) {
    PyErr_Format(PyExc_RuntimeError, "%s: %s", what, e.what());
    return -1;
}

// THE MAIN-THREAD RULE, then THE COMPUTE TRIPWIRE: 0, or -1 with the error.
int may_write(PyObject* self, const char* method) {
    if (objects::main_only(self, method) < 0) return -1;
    try {
        cb::refuse_during_compute(method);
    } catch (const std::logic_error& e) {
        PyErr_SetString(PyExc_RuntimeError, e.what());
        return -1;
    }
    return 0;
}

// ── Python values ───────────────────────────────────────────────────────────

PyObject* point(const Vec3& v) { return make_point_nothrow(v[0], v[1], v[2]); }

// `TGPoint3(v.x, v.y, v.z)`: the three attributes read, then float() each
// (TGPoint3.__init__). 0, or -1.
int tg_point(PyObject* v, Vec3* out) {
    Names* n = names();
    if (n == nullptr) return -1;
    PyObject* a[3] = {PyObject_GetAttr(v, n->x), nullptr, nullptr};
    if (a[0] != nullptr) a[1] = PyObject_GetAttr(v, n->y);
    if (a[1] != nullptr) a[2] = PyObject_GetAttr(v, n->z);
    int rc = a[2] != nullptr ? 0 : -1;
    for (int k = 0; k < 3 && rc == 0; ++k) {
        PyObject* f = PyNumber_Float(a[k]);
        if (f == nullptr) {
            rc = -1;
        } else {
            (*out)[k] = PyFloat_AS_DOUBLE(f);
            Py_DECREF(f);
        }
    }
    for (PyObject* o : a) Py_XDECREF(o);
    return rc;
}

// `v.x`, `v.y`, `v.z` as the float arithmetic reads them (an int or a
// float; a str raises TypeError). 0, or -1.
int raw_point(PyObject* v, Vec3* out) {
    Names* n = names();
    if (n == nullptr) return -1;
    PyObject* const nm[3] = {n->x, n->y, n->z};
    for (int k = 0; k < 3; ++k) {
        PyObject* a = PyObject_GetAttr(v, nm[k]);
        if (a == nullptr) return -1;
        (*out)[k] = PyFloat_AsDouble(a);
        Py_DECREF(a);
        if ((*out)[k] == -1.0 && PyErr_Occurred()) return -1;
    }
    return 0;
}

// TGPoint3.Length (math.py): math.sqrt(x * x + y * y + z * z).
double length(const Vec3& v) { return std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]); }

// GetWorldRotation and GetWorldLocation: the transform store under
// `self._xform` (getters_store.cc's reads). 0, or -1.
int pose(PyObject* self, Mat3* R, Vec3* pos) {
    PyObject* x = mg::read_xform(self);
    if (x == nullptr) return -1;
    std::uint32_t i, g;
    if (mg::exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        try {
            *R = dauntless::transform_store().rotation(i, g);
            const std::array<double, 3> p = dauntless::transform_store().position(i, g);
            *pos = {p[0], p[1], p[2]};
        } catch (const std::exception& e) {
            mg::store_failed(e);
            return -1;
        }
        return 0;
    }
    // Not a plain handle: the getters' own generic route.
    Py_INCREF(x);
    PyObject* m = mg::store_rotation_x(x);  // steals one reference
    if (m == nullptr) {
        Py_DECREF(x);
        return -1;
    }
    PyObject* p = mg::store_position_x(x);  // steals the other
    Names* n = names();
    PyObject* t = (p != nullptr && n != nullptr) ? PyObject_CallMethodNoArgs(m, n->as_tuple) : nullptr;
    Py_DECREF(m);
    int rc = -1;
    if (t != nullptr) {
        PyObject* seq = PySequence_Fast(t, "the rotation is not a sequence");
        if (seq != nullptr && PySequence_Fast_GET_SIZE(seq) == 9) {
            rc = 0;
            for (int k = 0; k < 9 && rc == 0; ++k) {
                (*R)[k] = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(seq, k));
                if ((*R)[k] == -1.0 && PyErr_Occurred()) rc = -1;
            }
        } else if (seq != nullptr) {
            PyErr_SetString(PyExc_ValueError, "the rotation is not nine values");
        }
        Py_XDECREF(seq);
        Py_DECREF(t);
    }
    if (rc == 0 && raw_point(p, pos) < 0) rc = -1;
    Py_XDECREF(p);
    return rc;
}

Vec3 col(const Mat3& R, int i) { return {R[i], R[3 + i], R[6 + i]}; }

// ── The motion state: the Object row, or the attributes ─────────────────────

struct Ship {
    PyObject* self = nullptr;
    std::int64_t h = -1;
    cb::ObjectRow* row = nullptr;  // nullptr: the attributes (no row)
};

// `self`'s motion state: its live Object row, else (none, or a stale
// handle) its attributes. Runs no Python.
Ship ship_of(PyObject* self) {
    Ship s;
    s.self = self;
    const std::int64_t h = native_base::handle_of(self, cb::Kind::Object);
    if (h >= 0) {
        if (cb::ObjectRow* r = cb::mirror().object_mut(h)) {
            s.h = h;
            s.row = r;
        }
    }
    return s;
}

// A row write's throw (a stale handle) as RuntimeError. -1.
template <class F>
int row_write(const char* what, F&& f) {
    try {
        f(cb::mirror());
    } catch (const std::exception& e) {
        return raise_cpp(what, e);
    }
    return 0;
}

// `setattr(self, name, v)`, `v` stolen. 0, or -1.
int set_attr(PyObject* self, PyObject* name, PyObject* v) {
    if (v == nullptr) return -1;
    const int rc = PyObject_SetAttr(self, name, v);
    Py_DECREF(v);
    return rc;
}

// `getattr(self, name, None)`: a new reference (Py_None for an
// AttributeError), or nullptr.
PyObject* get_opt(PyObject* self, PyObject* name) {
    PyObject* v = PyObject_GetAttr(self, name);
    if (v == nullptr && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        Py_RETURN_NONE;
    }
    return v;
}

int read_speed(const Ship& s, double* out) {
    if (s.row) {
        *out = s.row->_current_speed;
        return 0;
    }
    PyObject* v = PyObject_GetAttr(s.self, names()->current_speed);
    if (v == nullptr) return -1;
    *out = PyFloat_AsDouble(v);
    Py_DECREF(v);
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

// A point-or-None field's row state as its descriptor reads it: 0 None, 1
// the point; 2 (unrepresentable) raises TypeError.
int row_point(std::int64_t state, const Vec3& v, const char* name, int* have, Vec3* out) {
    if (state == 2) {
        PyErr_Format(PyExc_TypeError, "%s is unrepresentable in its row", name);
        return -1;
    }
    *have = state == 1 ? 1 : 0;
    if (*have) *out = v;
    return 0;
}

// An attribute read as a point-or-None: `getattr(self, name, None)`.
int attr_point(PyObject* self, PyObject* name, int* have, Vec3* out) {
    PyObject* v = get_opt(self, name);
    if (v == nullptr) return -1;
    *have = v != Py_None ? 1 : 0;
    const int rc = *have ? raw_point(v, out) : 0;
    Py_DECREF(v);
    return rc;
}

// `getattr(self, "_current_angular_velocity", None)`: *have 0 when it
// reads None (unset). 0, or -1.
int read_cav(const Ship& s, int* have, Vec3* out) {
    if (s.row)
        return row_point(s.row->_current_angular_velocity_state, s.row->_current_angular_velocity,
                         "_current_angular_velocity", have, out);
    return attr_point(s.self, names()->cav, have, out);
}

int read_drift(const Ship& s, int* have, Vec3* out) {
    if (s.row)
        return row_point(s.row->_drift_velocity_state, s.row->_drift_velocity, "_drift_velocity",
                         have, out);
    return attr_point(s.self, names()->drift, have, out);
}

// `self._motion_vel`: [] for None, else its four floats.
int read_mv(const Ship& s, std::vector<double>* out) {
    if (s.row) {
        *out = s.row->_motion_vel;
        return 0;
    }
    PyObject* v = get_opt(s.self, names()->motion_vel);
    if (v == nullptr) return -1;
    out->clear();
    int rc = 0;
    if (v != Py_None) {
        PyObject* seq = PySequence_Fast(v, "_motion_vel is not a sequence");
        if (seq == nullptr) {
            rc = -1;
        } else {
            for (Py_ssize_t k = 0; k < PySequence_Fast_GET_SIZE(seq) && rc == 0; ++k) {
                const double d = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(seq, k));
                if (d == -1.0 && PyErr_Occurred())
                    rc = -1;
                else
                    out->push_back(d);
            }
            Py_DECREF(seq);
        }
    }
    Py_DECREF(v);
    return rc;
}

// GetImpulseEngineSubsystem as kernel M reads it: the row's ref (-1 None),
// or for a row-less ship its attribute's handle (-2: an engine with no
// row).
int ies_ref(const Ship& s, std::int64_t* out) {
    if (s.row) {
        *out = s.row->_impulse_engine_subsystem;
        return 0;
    }
    PyObject* v = get_opt(s.self, names()->ies);
    if (v == nullptr) return -1;
    if (v == Py_None) {
        *out = -1;
    } else {
        const std::int64_t h = native_base::handle_of(v, cb::Kind::Subsystem);
        *out = h >= 0 ? h : cb::kRefUnrepresentable;
    }
    Py_DECREF(v);
    return 0;
}

// The impulse engine's row for `ref` (nullptr with no error: none), or
// nullptr with RuntimeError: an engine with no row (only a test's).
const cb::SubsystemRow* ies_row(std::int64_t ref, const char* what, bool* err) {
    *err = false;
    if (ref == -1) return nullptr;
    const cb::SubsystemRow* r = ref == cb::kRefUnrepresentable ? nullptr : cb::mirror().subsystem(ref);
    if (r == nullptr) {
        PyErr_Format(PyExc_RuntimeError, "%s: the impulse engine has no native record", what);
        *err = true;
    }
    return r;
}

// impulse_output_fraction(ies): impulse_fractions' output. 0, or -1.
int output_fraction(std::int64_t ref, const char* what, double* out) {
    try {
        *out = cb::impulse_fractions(cb::mirror(), ref).output;
    } catch (const std::exception& e) {
        return raise_cpp(what, e);
    }
    return 0;
}

// The writes, each as its descriptor wrote it: a setpoint or a goal clears
// turn_goal_owns_setpoint (TurnGoalSetpoint, OwnedTurnGoal).

int write_speed_setpoint(Ship& s, double speed, const Vec3& d, PyObject* frame_int,
                         const char* what) {
    if (!s.row) {
        PyObject* p = point(d);
        PyObject* t = p ? Py_BuildValue("(dNO)", speed, p, frame_int) : nullptr;
        return set_attr(s.self, names()->speed_setpoint, t);
    }
    // The row holds the frame as a double: an int it cannot hold exactly is
    // refused, as OwnedSpeedSetpoint refuses it (TypeError).
    const double f = PyLong_AsDouble(frame_int);
    if (f == -1.0 && PyErr_Occurred()) {
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "%s: the frame is not exact as a double", what);
        return -1;
    }
    PyObject* back = PyLong_FromDouble(f);
    if (back == nullptr) return -1;
    const int same = PyObject_RichCompareBool(back, frame_int, Py_EQ);
    Py_DECREF(back);
    if (same < 0) return -1;
    if (!same) {
        PyErr_Format(PyExc_TypeError, "%s: the frame is not exact as a double", what);
        return -1;
    }
    return row_write(what, [&](cb::Mirror& m) {
        m.set_floats(s.h, cb::Field::_speed_setpoint, {speed, d[0], d[1], d[2], f});
    });
}

int write_av(Ship& s, const Vec3* v, const char* what) {
    if (!s.row) {
        PyObject* p = v ? point(*v) : Py_NewRef(Py_None);
        return set_attr(s.self, names()->av_setpoint, p);
    }
    return row_write(what, [&](cb::Mirror& m) {
        m.set_fv(s.h, cb::Field::_target_angular_velocity_setpoint,
                 v ? std::vector<double>{(*v)[0], (*v)[1], (*v)[2]} : std::vector<double>{});
        m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, 0);
    });
}

int write_fraction(Ship& s, const Vec3* v, const char* what) {
    if (!s.row) {
        PyObject* p = v ? point(*v) : Py_NewRef(Py_None);
        return set_attr(s.self, names()->av_fraction, p);
    }
    return row_write(what, [&](cb::Mirror& m) {
        m.set_fv(s.h, cb::Field::_target_angular_velocity_fraction,
                 v ? std::vector<double>{(*v)[0], (*v)[1], (*v)[2]} : std::vector<double>{});
    });
}

// The goal row's Python value (OwnedTurnGoal's `_goal_of`): None, [("loc",
// p), None], [("dirs", pf, pt, None, None), None] or with both
// secondaries. A new reference, or nullptr.
PyObject* goal_value(const std::vector<double>& g) {
    if (g.empty()) Py_RETURN_NONE;
    PyObject* spec;
    if (g[0] == 1.0) {
        spec = Py_BuildValue("(sN)", "loc", point({g[1], g[2], g[3]}));
    } else if (g[7] == 0.0) {
        spec = Py_BuildValue("(sNNOO)", "dirs", point({g[1], g[2], g[3]}),
                             point({g[4], g[5], g[6]}), Py_None, Py_None);
    } else {
        spec = Py_BuildValue("(sNNNN)", "dirs", point({g[1], g[2], g[3]}),
                             point({g[4], g[5], g[6]}), point({g[8], g[9], g[10]}),
                             point({g[11], g[12], g[13]}));
    }
    return spec ? Py_BuildValue("[NO]", spec, Py_None) : nullptr;
}

int write_goal(Ship& s, const std::vector<double>& g, const char* what) {
    if (!s.row) return set_attr(s.self, names()->turn_goal, goal_value(g));
    return row_write(what, [&](cb::Mirror& m) {
        m.set_floats(s.h, cb::Field::_turn_goal, g);
        m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, 0);
    });
}

int write_owns(Ship& s, bool v, const char* what) {
    if (!s.row) return set_attr(s.self, names()->owns, PyBool_FromLong(v ? 1 : 0));
    return row_write(what,
                     [&](cb::Mirror& m) { m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, v); });
}

int write_speed(Ship& s, double v, const char* what) {
    if (!s.row) return set_attr(s.self, names()->current_speed, PyFloat_FromDouble(v));
    return row_write(what, [&](cb::Mirror& m) { m.set_f(s.h, cb::Field::_current_speed, v); });
}

int write_cav(Ship& s, const Vec3& v, const char* what) {
    if (!s.row) return set_attr(s.self, names()->cav, point(v));
    return row_write(what, [&](cb::Mirror& m) {
        m.set_fv(s.h, cb::Field::_current_angular_velocity, {v[0], v[1], v[2]});
    });
}

int write_drift(Ship& s, const Vec3* v, const char* what) {
    if (!s.row) {
        PyObject* p = v ? point(*v) : Py_NewRef(Py_None);
        return set_attr(s.self, names()->drift, p);
    }
    return row_write(what, [&](cb::Mirror& m) {
        m.set_fv(s.h, cb::Field::_drift_velocity,
                 v ? std::vector<double>{(*v)[0], (*v)[1], (*v)[2]} : std::vector<double>{});
    });
}

int write_mv(Ship& s, const std::vector<double>& mv, const char* what) {
    if (!s.row) {
        PyObject* v = mv.empty() ? Py_NewRef(Py_None)
                                 : Py_BuildValue("(dddd)", mv[0], mv[1], mv[2], mv[3]);
        return set_attr(s.self, names()->motion_vel, v);
    }
    return row_write(what, [&](cb::Mirror& m) { m.set_floats(s.h, cb::Field::_motion_vel, mv); });
}

int write_accel(Ship& s, const Vec3& a, const char* what) {
    if (!s.row)
        return set_attr(s.self, names()->acceleration, Py_BuildValue("(ddd)", a[0], a[1], a[2]));
    return row_write(what,
                     [&](cb::Mirror& m) { m.set_floats(s.h, cb::Field::_acceleration, {a[0], a[1], a[2]}); });
}

// ── Arguments ───────────────────────────────────────────────────────────────

// CPython's binding of a METH_FASTCALL | METH_KEYWORDS call to the
// positional-or-keyword parameters `params` (the first `required` without
// a default): out[k] borrowed, nullptr where a default applies. 0, or -1
// with TypeError in CPython's words.
int bind_args(const char* qual, const char* const* params, int n, int required,
              PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames, PyObject** out) {
    for (int k = 0; k < n; ++k) out[k] = k < nargs ? args[k] : nullptr;
    if (nargs > n) {
        PyErr_Format(PyExc_TypeError, "%s() takes %d positional arguments but %zd were given",
                     qual, n + 1, nargs + 1);
        return -1;
    }
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t j = 0; j < nkw; ++j) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, j);
        int at = -1;
        for (int k = 0; k < n; ++k)
            if (PyUnicode_CompareWithASCIIString(kw, params[k]) == 0) at = k;
        if (at < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", qual, kw);
            return -1;
        }
        if (out[at] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", qual, kw);
            return -1;
        }
        out[at] = args[nargs + j];
    }
    for (int k = 0; k < required; ++k)
        if (out[k] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing 1 required positional argument: '%s'",
                         qual, params[k]);
            return -1;
        }
    return 0;
}

// ── The motion API's cores ─────────────────────────────────────────────────

// SetSpeed's body after its thread check: `self._speed_setpoint =
// (float(speed), TGPoint3(direction.x, ...), int(frame))`, converted in
// that order.
PyObject* set_speed_core(PyObject* self, PyObject* speed, PyObject* direction, PyObject* frame,
                         const char* what) {
    PyObject* f = PyNumber_Float(speed);
    if (f == nullptr) return nullptr;
    const double sp = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    Vec3 d;
    if (tg_point(direction, &d) < 0) return nullptr;
    PyObject* fi = PyNumber_Long(frame);
    if (fi == nullptr) return nullptr;
    Ship s = ship_of(self);
    const int rc = write_speed_setpoint(s, sp, d, fi, what);
    Py_DECREF(fi);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// _begin_turn_goal(spec) over the goal row `goal`: store it, then ONE
// derating walk for both live limits, ONE steer at 1/60 s, and the ETA
// (|primary| + |roll|) / max_av (0.0 with no live rate). `R` and `here` are
// the pose the steer reads. A new float, or nullptr.
PyObject* begin_turn_goal(Ship& s, const std::vector<double>& goal, const Mat3& R,
                          const Vec3& here, const char* what) {
    if (write_goal(s, goal, what) < 0) return nullptr;
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, what, &err);
    if (err) return nullptr;
    double max_aa = 0.0, max_av = 0.0;
    if (ies) {
        double imp_f;
        if (output_fraction(ref, what, &imp_f) < 0) return nullptr;
        max_aa = ies->_max_angular_accel * imp_f;
        max_av = ies->_max_angular_velocity * imp_f;
    }
    int have;
    Vec3 cav;
    if (read_cav(s, &have, &cav) < 0) return nullptr;
    ml::TurnSteer st;
    try {
        st = ml::steer_turn_goal(goal, here, R, have ? cav : kZero, kSteerDt, max_aa);
    } catch (const ml::PyError& e) {
        return raise_law(e);
    }
    if (st.wrote) {
        // `cav = self._current_angular_velocity` raised: an unset rate.
        if (!have) {
            PyErr_SetString(PyExc_AttributeError, "_current_angular_velocity");
            return nullptr;
        }
        // Written directly: the goal owns this setpoint (set after the
        // write, which clears it).
        if (write_av(s, &st.setpoint, what) < 0 || write_fraction(s, nullptr, what) < 0 ||
            write_owns(s, true, what) < 0)
            return nullptr;
    }
    if (max_av != 0.0 && max_av > 1e-9)
        return PyFloat_FromDouble((std::fabs(st.primary_angle) + std::fabs(st.roll_angle)) / max_av);
    return PyFloat_FromDouble(0.0);
}

// TurnDirectionsToDirections' body after its conversions: the 'from'
// vectors in the BODY frame, the 'to' in the world frame, then
// _begin_turn_goal. A new float, or nullptr.
PyObject* turn_directions(PyObject* self, const Mat3& R, const Vec3& here, Vec3 pf, Vec3 pt,
                          bool has_secondary, const Vec3& secondary_from,
                          const Vec3& secondary_to, const char* what) {
    ml::unitize(pf);
    ml::unitize(pt);
    const Vec3 body_pf = ml::to_body(R, pf);
    std::vector<double> goal{2.0, body_pf[0], body_pf[1], body_pf[2], pt[0], pt[1], pt[2]};
    if (has_secondary) {
        const Vec3 body_sf = ml::to_body(R, secondary_from);
        goal.insert(goal.end(), {1.0, body_sf[0], body_sf[1], body_sf[2], secondary_to[0],
                                 secondary_to[1], secondary_to[2]});
    } else {
        goal.push_back(0.0);
    }
    Ship s = ship_of(self);
    return begin_turn_goal(s, goal, R, here, what);
}

// ── The helm law ────────────────────────────────────────────────────────────

// _PlayerControl.GetTargetSpeed(player): the throttle as a fraction of the
// engine's LIVE max speed (GetMaxSpeed), the legacy IMPULSE_UNIT per level
// with no authored limits.
double target_speed(const cb::SubsystemRow* ies, double out_f, long long level) {
    const double authored = ies ? ies->_max_speed : 0.0;
    const double effective = ies ? ies->_max_speed * out_f : 0.0;
    if (authored > 0.0) {
        if (level >= 0) return (static_cast<double>(level) / 9.0) * effective;
        return -kReverseFraction * effective;
    }
    return static_cast<double>(level) * kImpulseUnit;
}

// _apply_body_rotation(player, pitch, yaw, roll, dt): the body rate the
// collision model reads (pitch, -roll, -yaw), written whenever the ship has
// one, then R . (R_pitch . R_yaw . R_roll) with yaw and roll negated (the
// law's rotation step over that rate). *R becomes the new rotation. 0, or
// -1.
int body_rotation(Ship& s, double pitch, double yaw, double roll, double dt, Mat3* R,
                  const char* what) {
    const Vec3 cav{pitch, -roll, -yaw};
    int have;
    Vec3 old;
    if (read_cav(s, &have, &old) < 0) return -1;
    if (have && write_cav(s, cav, what) < 0) return -1;
    Mat3 out;
    try {
        if (!ml::integrate_rotation(cav, dt, *R, out)) return 0;
    } catch (const ml::PyError& e) {
        raise_law(e);
        return -1;
    }
    PyObject* r = objects::write_rotation(s.self, out);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    *R = out;
    return 0;
}

// `p = player.GetTranslate(); player.SetTranslateXYZ(p + v * dt)`. 0, or -1.
int translate(PyObject* self, const Vec3& v, double dt) {
    Mat3 R;
    Vec3 p;
    if (pose(self, &R, &p) < 0) return -1;
    PyObject* r = objects::write_position(self, p[0] + v[0] * dt, p[1] + v[1] * dt, p[2] + v[2] * dt);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

int publish(PyObject* self, const Vec3& v) {
    PyObject* r = objects::write_velocity(self, v[0], v[1], v[2], "_publish_velocity");
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// helm_fly(player, dt, impulse_level, speed, pitch, yaw, roll, drift, keys)
// -> (speed, pitch, yaw, roll, drift): _PlayerControl.apply's flight, past
// its key reading. `drift` the helm's frozen drift velocity (a TGPoint3 or
// None); `keys` the held turn keys, bits 0..5 = pitch_down, pitch_up,
// yaw_left, yaw_right, roll_left, roll_right.
PyObject* py_helm_fly(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    static const char* const kWhat = "helm_fly";
    if (nargs != 9) {
        PyErr_SetString(PyExc_TypeError,
                        "helm_fly(player, dt, impulse_level, speed, pitch, yaw, roll, drift, keys)");
        return nullptr;
    }
    PyObject* player = args[0];
    if (may_write(player, kWhat) < 0) return nullptr;
    double in[5];  // dt, speed, pitch, yaw, roll
    const int at[5] = {1, 3, 4, 5, 6};
    for (int k = 0; k < 5; ++k) {
        in[k] = PyFloat_AsDouble(args[at[k]]);
        if (in[k] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    const long long level = PyLong_AsLongLong(args[2]);
    if (level == -1 && PyErr_Occurred()) return nullptr;
    const long keys = PyLong_AsLong(args[8]);
    if (keys == -1 && PyErr_Occurred()) return nullptr;
    const double dt = in[0];
    double speed = in[1], pitch = in[2], yaw = in[3], roll = in[4];
    bool has_drift = args[7] != Py_None;
    Vec3 drift{0.0, 0.0, 0.0};
    if (has_drift && raw_point(args[7], &drift) < 0) return nullptr;

    Ship s = ship_of(player);
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return nullptr;
    // f = impulse_online_fraction(ies)
    double f;
    try {
        f = cb::impulse_online_fraction(cb::mirror(), ref);
    } catch (const std::exception& e) {
        raise_cpp(kWhat, e);
        return nullptr;
    }
    Mat3 R;
    Vec3 here;
    if (pose(player, &R, &here) < 0) return nullptr;

    // ── Total loss -> inertial drift ──
    if (f <= 0.0) {
        if (!has_drift) {
            const Vec3 fwd = col(R, 1);
            drift = {fwd[0] * speed, fwd[1] * speed, fwd[2] * speed};
            has_drift = true;
        }
        // residual rotation: held rates, no thrust, no decay
        if (body_rotation(s, pitch, yaw, roll, dt, &R, kWhat) < 0) return nullptr;
        if (translate(player, drift, dt) < 0 || publish(player, drift) < 0) return nullptr;
        // `player._current_speed = self._current_speed`, then _no_thrust.
        if (write_speed(s, speed, kWhat) < 0 || write_accel(s, kZero, kWhat) < 0) return nullptr;
        return Py_BuildValue("(ddddN)", speed, pitch, yaw, roll, point(drift));
    }

    // ── Powered flight: clear drift, re-seed speed ──
    if (has_drift) {
        speed = length(drift);
        has_drift = false;
    }
    double out_f = 1.0;
    if (ies && output_fraction(ref, kWhat, &out_f) < 0) return nullptr;
    const ml::Limits em = ml::effective_motion(ies, out_f);

    // Linear target (capped); integrated below on the velocity vector.
    const double commanded = target_speed(ies, out_f, level);
    double target, accel;
    if (em.has_linear) {
        target = ml::cap_keep(commanded, speed, em.max_speed);
        accel = em.max_accel > 0.0 ? em.max_accel : cb::kFallbackMaxAccel;
    } else {
        target = commanded;
        accel = cb::kFallbackMaxAccel;
    }

    // Angular: held keys -> per-axis target rate, capped + ramped.
    double ang_rate, aa;
    if (em.has_angular) {
        ang_rate = em.max_ang_vel;
        aa = em.max_ang_accel > 0.0 ? em.max_ang_accel : cb::kFallbackMaxAccel;
    } else {
        ang_rate = kTurnRate;
        aa = cb::kFallbackMaxAccel;
    }
    double pt = 0.0, yt = 0.0, rt = 0.0;
    if (keys & 1) pt -= ang_rate;   // pitch_down
    if (keys & 2) pt += ang_rate;   // pitch_up
    if (keys & 4) yt -= ang_rate;   // yaw_left
    if (keys & 8) yt += ang_rate;   // yaw_right
    if (keys & 16) rt += ang_rate;  // roll_left
    if (keys & 32) rt -= ang_rate;  // roll_right
    // TurnShip unitizes the held keys' sum: a diagonal turns at 1/sqrt(2)
    // of the rate on each axis.
    const double mag = std::sqrt(pt * pt + yt * yt + rt * rt);
    if (mag > ang_rate && ang_rate > 0.0) {
        const double k = ang_rate / mag;
        pt *= k;
        yt *= k;
        rt *= k;
    }
    if (em.has_angular) {
        pt = ml::cap_keep(pt, pitch, em.max_ang_vel);
        yt = ml::cap_keep(yt, yaw, em.max_ang_vel);
        rt = ml::cap_keep(rt, roll, em.max_ang_vel);
    }
    const Vec3 rates = ml::law_step_vector({pitch, yaw, roll}, {pt, yt, rt},
                                           em.has_angular ? aa : cb::kFallbackMaxAccel, dt);
    pitch = rates[0];
    yaw = rates[1];
    roll = rates[2];
    // Rotation integration (R . D body-frame delta).
    if (body_rotation(s, pitch, yaw, roll, dt, &R, kWhat) < 0) return nullptr;

    // Position: BC's impulse law on the velocity VECTOR along the new nose.
    std::vector<double> mv;
    if (read_mv(s, &mv) < 0) return nullptr;
    ml::VectorStep vs;
    try {
        vs = ml::step_vector_velocity(mv, col(R, 1), speed, target, accel, dt, !em.has_linear);
    } catch (const std::exception& e) {
        raise_cpp(kWhat, e);
        return nullptr;
    }
    if (write_mv(s, {vs.vel[0], vs.vel[1], vs.vel[2], vs.speed}, kWhat) < 0 ||
        write_accel(s, vs.accel, kWhat) < 0)
        return nullptr;
    if (publish(player, vs.vel) < 0) return nullptr;
    // The ship's speed record is the law's vector speed.
    if (write_speed(s, vs.speed, kWhat) < 0) return nullptr;
    if ((vs.vel[0] != 0.0 || vs.vel[1] != 0.0 || vs.vel[2] != 0.0) &&
        translate(player, vs.vel, dt) < 0)
        return nullptr;
    return Py_BuildValue("(ddddO)", vs.speed, pitch, yaw, roll, Py_None);
}

// helm_target_speed(player, impulse_level): GetTargetSpeed.
PyObject* py_helm_target_speed(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    static const char* const kWhat = "helm_target_speed";
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "helm_target_speed(player, impulse_level)");
        return nullptr;
    }
    const long long level = PyLong_AsLongLong(args[1]);
    if (level == -1 && PyErr_Occurred()) return nullptr;
    Ship s = ship_of(args[0]);
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return nullptr;
    double out_f = 1.0;
    if (ies && output_fraction(ref, kWhat, &out_f) < 0) return nullptr;
    return PyFloat_FromDouble(target_speed(ies, out_f, level));
}

// motion_limits(ship) -> (has_linear, max_speed, max_accel, has_angular,
// max_ang_vel, max_ang_accel): _effective_motion's.
PyObject* py_motion_limits(PyObject*, PyObject* ship) {
    static const char* const kWhat = "motion_limits";
    Ship s = ship_of(ship);
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return nullptr;
    double out_f = 1.0;
    if (ies && output_fraction(ref, kWhat, &out_f) < 0) return nullptr;
    const ml::Limits l = ml::effective_motion(ies, out_f);
    return Py_BuildValue("(OddOdd)", l.has_linear ? Py_True : Py_False, l.max_speed, l.max_accel,
                         l.has_angular ? Py_True : Py_False, l.max_ang_vel, l.max_ang_accel);
}

// motion_no_thrust(ship, drop_vector): _no_thrust (no commanded
// acceleration), and with `drop_vector` _drop_motion_vel (the law's vector
// dropped, when one stands).
PyObject* py_motion_no_thrust(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    static const char* const kWhat = "motion_no_thrust";
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "motion_no_thrust(ship, drop_vector)");
        return nullptr;
    }
    if (may_write(args[0], kWhat) < 0) return nullptr;
    const int drop = PyObject_IsTrue(args[1]);
    if (drop < 0) return nullptr;
    Ship s = ship_of(args[0]);
    if (write_accel(s, kZero, kWhat) < 0) return nullptr;
    if (drop) {
        std::vector<double> mv;
        if (read_mv(s, &mv) < 0) return nullptr;
        if (!mv.empty() && write_mv(s, {}, kWhat) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyMethodDef kMethods[] = {
    {"helm_fly", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_helm_fly)),
     METH_FASTCALL,
     "helm_fly(player, dt, impulse_level, speed, pitch, yaw, roll, drift, keys) -> (speed, "
     "pitch, yaw, roll, drift): the helm's flight by the motion law (ship_motion_native.h)."},
    {"helm_target_speed",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_helm_target_speed)),
     METH_FASTCALL, "helm_target_speed(player, impulse_level): the throttle's commanded speed."},
    {"motion_limits", &py_motion_limits, METH_O,
     "motion_limits(ship) -> (has_linear, max_speed, max_accel, has_angular, max_ang_vel, "
     "max_ang_accel): the impulse engine's live limits."},
    {"motion_no_thrust",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_motion_no_thrust)),
     METH_FASTCALL,
     "motion_no_thrust(ship, drop_vector): no commanded acceleration (and the law's vector "
     "dropped)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ── The method table's C functions ─────────────────────────────────────────

PyObject* set_speed(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kQual = "ShipClass.SetSpeed";
    static const char* const kParams[] = {"speed", "direction", "frame"};
    if (may_write(self, kQual) < 0) return nullptr;
    PyObject* a[3];
    if (bind_args(kQual, kParams, 3, 3, args, nargs, kwnames, a) < 0) return nullptr;
    return set_speed_core(self, a[0], a[1], a[2], kQual);
}

PyObject* set_impulse(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                      PyObject* kwnames) {
    static const char* const kQual = "ShipClass.SetImpulse";
    static const char* const kParams[] = {"speed", "direction", "frame"};
    if (may_write(self, kQual) < 0) return nullptr;
    PyObject* a[3];
    if (bind_args(kQual, kParams, 3, 3, args, nargs, kwnames, a) < 0) return nullptr;
    Ship s = ship_of(self);
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kQual, &err);
    if (err) return nullptr;
    const double max_speed = ies ? ies->_max_speed : 0.0;
    if (!(max_speed > 0.0)) return set_speed_core(self, a[0], a[1], a[2], kQual);
    // The fraction is of the LIVE rated output (damaged pods x the Engines
    // slider), the authored max while that is 0.
    double out_f;
    if (output_fraction(ref, kQual, &out_f) < 0) return nullptr;
    const double rated = max_speed * out_f;
    PyObject* f = PyNumber_Float(a[0]);
    if (f == nullptr) return nullptr;
    const double scaled = PyFloat_AS_DOUBLE(f) * (rated > 0.0 ? rated : max_speed);
    Py_DECREF(f);
    PyObject* sp = PyFloat_FromDouble(scaled);
    if (sp == nullptr) return nullptr;
    PyObject* r = set_speed_core(self, sp, a[1], a[2], kQual);
    Py_DECREF(sp);
    return r;
}

PyObject* get_speed_setpoint(PyObject* self, PyObject*) {
    Ship s = ship_of(self);
    if (!s.row) {
        Names* n = names();
        return n ? get_opt(self, n->speed_setpoint) : nullptr;
    }
    const std::vector<double>& v = s.row->_speed_setpoint;
    if (v.empty()) Py_RETURN_NONE;
    PyObject* frame = PyLong_FromDouble(v[4]);
    PyObject* p = frame ? point({v[1], v[2], v[3]}) : nullptr;
    if (p == nullptr) {
        Py_XDECREF(frame);
        return nullptr;
    }
    return Py_BuildValue("(dNN)", v[0], p, frame);
}

PyObject* set_target_av_direct(PyObject* self, PyObject* vec) {
    static const char* const kQual = "ShipClass.SetTargetAngularVelocityDirect";
    if (may_write(self, kQual) < 0) return nullptr;
    Vec3 v;
    if (tg_point(vec, &v) < 0) return nullptr;
    Ship s = ship_of(self);
    // Any other angular command ends a stored turn goal.
    if (write_av(s, &v, kQual) < 0 || write_fraction(s, nullptr, kQual) < 0 ||
        write_goal(s, {}, kQual) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_target_av_fraction(PyObject* self, PyObject* vec) {
    static const char* const kQual = "ShipClass.SetTargetAngularVelocityFraction";
    if (may_write(self, kQual) < 0) return nullptr;
    Vec3 frac;
    if (tg_point(vec, &frac) < 0) return nullptr;
    Ship s = ship_of(self);
    if (write_fraction(s, &frac, kQual) < 0 || write_av(s, &kZero, kQual) < 0 ||
        write_goal(s, {}, kQual) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_target_av_setpoint(PyObject* self, PyObject*) {
    Ship s = ship_of(self);
    if (!s.row) {
        Names* n = names();
        return n ? get_opt(self, n->av_setpoint) : nullptr;
    }
    int have;
    Vec3 v;
    if (row_point(s.row->_target_angular_velocity_setpoint_state,
                  s.row->_target_angular_velocity_setpoint, "_target_angular_velocity_setpoint",
                  &have, &v) < 0)
        return nullptr;
    if (!have) Py_RETURN_NONE;
    return point(v);
}

PyObject* get_impulse(PyObject* self, PyObject*) {
    static const char* const kQual = "ShipClass.GetImpulse";
    Ship s = ship_of(self);
    std::int64_t ref;
    if (ies_ref(s, &ref) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kQual, &err);
    if (err) return nullptr;
    const double max_speed = ies ? ies->_max_speed : 0.0;
    // `if not max_speed or max_speed <= 0.0: return 0.0`
    if (max_speed == 0.0 || max_speed <= 0.0) return PyFloat_FromDouble(0.0);
    double speed;
    if (read_speed(s, &speed) < 0) return nullptr;
    const double frac = std::fabs(speed) / max_speed;
    return PyFloat_FromDouble(frac > 1.0 ? 1.0 : frac);
}

PyObject* is_reverse(PyObject* self, PyObject*) {
    Ship s = ship_of(self);
    double speed;
    if (read_speed(s, &speed) < 0) return nullptr;
    return PyLong_FromLong(speed < 0.0 ? 1 : 0);
}

PyObject* set_velocity(PyObject* self, PyObject* v) {
    static const char* const kQual = "ShipClass.SetVelocity";
    if (may_write(self, kQual) < 0) return nullptr;
    // super().SetVelocity(v): the record's _velocity.
    PyObject* r = objects::set_velocity(self, v);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    Vec3 xyz;
    if (tg_point(v, &xyz) < 0) return nullptr;
    Ship s = ship_of(self);
    // Every impulse pod out: a standing drift snapshot takes the vector.
    int have;
    Vec3 drift;
    if (read_drift(s, &have, &drift) < 0) return nullptr;
    if (have && write_drift(s, &xyz, kQual) < 0) return nullptr;
    std::vector<double> mv;
    double cs;
    if (read_mv(s, &mv) < 0 || read_speed(s, &cs) < 0) return nullptr;
    if (mv.size() == 4 && cs == mv[3]) {
        if (xyz[0] == mv[0] && xyz[1] == mv[1] && xyz[2] == mv[2]) Py_RETURN_NONE;
    } else if (cs == 0.0 && xyz[0] == 0.0 && xyz[1] == 0.0 && xyz[2] == 0.0) {
        Py_RETURN_NONE;
    }
    if (write_mv(s, {xyz[0], xyz[1], xyz[2], cs}, kQual) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* complete_stop(PyObject* self, PyObject*) {
    static const char* const kQual = "ShipClass.CompleteStop";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s = ship_of(self);
    PyObject* zero = PyLong_FromLong(0);
    if (zero == nullptr) return nullptr;
    const Vec3 fwd{0.0, 1.0, 0.0};
    const int rc = (write_speed(s, 0.0, kQual) < 0 || write_cav(s, kZero, kQual) < 0 ||
                    write_speed_setpoint(s, 0.0, fwd, zero, kQual) < 0 ||
                    write_av(s, &kZero, kQual) < 0 || write_goal(s, {}, kQual) < 0)
                       ? -1
                       : 0;
    Py_DECREF(zero);
    if (rc < 0) return nullptr;
    // The in-system warp's end: travel's C function (C runtime phase 2
    // Task 15), not the attribute.
    try {
        dauntless::host::travel::end_in_system_warp(self, "stopped");
    } catch (pybind11::error_already_set& e) {
        e.restore();
        return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* turn_directions_to_directions(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                        PyObject* kwnames) {
    static const char* const kQual = "ShipClass.TurnDirectionsToDirections";
    static const char* const kParams[] = {"primary_from", "primary_to", "secondary_from",
                                          "secondary_to"};
    if (may_write(self, kQual) < 0) return nullptr;
    PyObject* a[4];
    if (bind_args(kQual, kParams, 4, 2, args, nargs, kwnames, a) < 0) return nullptr;
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    Vec3 pf, pt, sf{0.0, 0.0, 0.0}, st{0.0, 0.0, 0.0};
    if (tg_point(a[0], &pf) < 0 || tg_point(a[1], &pt) < 0) return nullptr;
    const bool has_secondary = a[2] != nullptr && a[2] != Py_None && a[3] != nullptr &&
                               a[3] != Py_None;
    if (has_secondary && (raw_point(a[2], &sf) < 0 || tg_point(a[3], &st) < 0)) return nullptr;
    return turn_directions(self, R, here, pf, pt, has_secondary, sf, st, kQual);
}

PyObject* turn_toward_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    static const char* const kQual = "ShipClass.TurnTowardOrientation";
    static const char* const kParams[] = {"vForward", "vUp"};
    if (may_write(self, kQual) < 0) return nullptr;
    PyObject* a[2];
    if (bind_args(kQual, kParams, 2, 2, args, nargs, kwnames, a) < 0) return nullptr;
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    // The current world forward and up are the 'from' vectors.
    Vec3 pt, st{0.0, 0.0, 0.0};
    if (tg_point(a[0], &pt) < 0) return nullptr;
    const bool has_secondary = a[1] != Py_None;
    if (has_secondary && tg_point(a[1], &st) < 0) return nullptr;
    PyObject* eta = turn_directions(self, R, here, col(R, 1), pt, has_secondary, col(R, 2), st,
                                    kQual);
    if (eta == nullptr) return nullptr;
    Py_DECREF(eta);
    Py_RETURN_NONE;  // TurnTowardOrientation returns None
}

PyObject* turn_toward_direction(PyObject* self, PyObject* direction) {
    static const char* const kQual = "ShipClass.TurnTowardDirection";
    if (may_write(self, kQual) < 0) return nullptr;
    Vec3 d;
    if (tg_point(direction, &d) < 0) return nullptr;
    // Zero-length: a no-op, any prior setpoint preserved.
    if (length(d) < 1e-9) return PyFloat_FromDouble(0.0);
    ml::unitize(d);
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    return turn_directions(self, R, here, col(R, 1), d, true, kZero, kZero, kQual);
}

PyObject* turn_toward_location(PyObject* self, PyObject* target) {
    static const char* const kQual = "ShipClass.TurnTowardLocation";
    if (may_write(self, kQual) < 0) return nullptr;
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    Vec3 t;
    if (raw_point(target, &t) < 0) return nullptr;
    const Vec3 diff{t[0] - here[0], t[1] - here[1], t[2] - here[2]};
    // At the target: a no-op, any prior setpoint preserved.
    if (length(diff) < 1e-9) Py_RETURN_NONE;
    // The POINT is the goal: the direction to it is re-taken every tick.
    Ship s = ship_of(self);
    PyObject* eta = begin_turn_goal(s, {1.0, t[0], t[1], t[2]}, R, here, kQual);
    if (eta == nullptr) return nullptr;
    Py_DECREF(eta);
    Py_RETURN_NONE;  // TurnTowardLocation returns None, not the ETA
}

PyObject* turn_toward_difference(PyObject* self, PyObject* difference) {
    static const char* const kQual = "ShipClass.TurnTowardDifference";
    if (may_write(self, kQual) < 0) return nullptr;
    Vec3 d;
    if (raw_point(difference, &d) < 0) return nullptr;
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    ml::TurnDifference td;
    try {
        td = ml::turn_difference(d, R);
    } catch (const ml::PyError& e) {
        return raise_law(e);
    }
    if (td.zero) return PyFloat_FromDouble(0.0);
    return turn_directions(self, R, here, col(R, 1), td.target_forward, true, col(R, 2),
                           td.target_up, kQual);
}

int clear_setpoints(PyObject* ship, const char* what) {
    if (may_write(ship, what) < 0) return -1;
    Ship s = ship_of(ship);
    if (!s.row) {
        if (set_attr(ship, names()->speed_setpoint, Py_NewRef(Py_None)) < 0) return -1;
    } else if (row_write(what, [&](cb::Mirror& m) {
                   m.set_floats(s.h, cb::Field::_speed_setpoint, {});
               }) < 0) {
        return -1;
    }
    return write_av(s, nullptr, what);
}

int no_thrust(PyObject* ship, bool drop_vector) {
    PyObject* args[2] = {ship, drop_vector ? Py_True : Py_False};
    PyObject* out = py_motion_no_thrust(nullptr, args, 2);
    if (out == nullptr) return -1;
    Py_DECREF(out);
    return 0;
}

int install(PyObject* module) {
    if (names() == nullptr) return -1;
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

}  // namespace dauntless::host::ship_motion
