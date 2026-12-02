// native/src/host/ship_motion_native.cc -- see ship_motion_native.h.
//
// The deleted Python (engine/appc/ships.py's motion methods, engine/appc/
// ship_motion.py's law and host_loop._PlayerControl.apply's flight), each
// step naming the line it stands for, every float computed as CPython
// computed it (this source is in DAUNTLESS_HOST_EXACT_FP_SOURCES:
// -ffp-contract=off). The turn math and the law are kernel M's own
// (motion_step.h motion_law), not a copy.
#include "ship_motion_native.h"
#include "store_offmain.h"  // THE main-thread test (CPA-53)

#include "app_rows.h"          // make_point_nothrow
#include "callout.h"
#include "cxx_errors.h"
#include "getters_internal.h"  // read_xform, exact_handle, store_failed, store_*_x
#include "native_base.h"
#include "objects_native.h"
#include "refusals.h"
#include "ships_native.h"      // slot_of (a parked ship's impulse engine)
#include "travel_native.h"

#include "dauntless/combat/impulse.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/motion_step.h"
#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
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
// TURN_RATE_RAD_PER_S (kTurnRate, ship_motion_native.h), IMPULSE_UNIT, and
// REVERSE_FRACTION (the reverse key is impulse level 2 of 9 backwards,
// measured on stbc.exe).
constexpr double kImpulseUnit = 50.0;
constexpr double kReverseFraction = 2.0 / 9.0;
constexpr Vec3 kZero{0.0, 0.0, 0.0};

// ── Names ───────────────────────────────────────────────────────────────────

struct Names {
    PyObject *x, *y, *z, *as_tuple;
};

Names* names() {
    static Names n{};
    static bool ready = false;
    if (ready) return &n;
    const char* const s[] = {"x", "y", "z", "as_tuple"};
    PyObject** slots[] = {&n.x, &n.y, &n.z, &n.as_tuple};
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

// ── The motion state: the ship's Object row ─────────────────────────────────

struct Ship {
    PyObject* self = nullptr;
    std::int64_t h = -1;
    cb::ObjectRow* row = nullptr;
};

// `self`'s motion state: its native record (ruling T14-1: nothing else),
// the live Object row, else -- for an ObjectClass with no row: only a
// test's forget_rows, or an object made before configure(), makes one --
// THE PARKED RECORD (objects_native.h; Ruling T13-2, T20 slice 20-M2: it
// answers as ships_native.cc's row-backed state does; `s->h` is then -1).
// What is no ObjectClass (the real type decides), or holds a stale handle,
// raises RuntimeError "<Class>.<method>: the ship has no native record".
// Runs no Python. 0, or -1 with the error.
int ship_of(PyObject* self, const char* method, Ship* s) {
    s->self = self;
    const std::int64_t h = native_base::handle_of(self, cb::Kind::Object);
    cb::ObjectRow* r = h >= 0 ? cb::mirror().object_mut(h) : nullptr;
    if (r == nullptr && h < 0 && native_base::handle_of(self) < 0 &&
        objects::is_object_class(self) == 1) {
        r = objects::member_record_read(self);
        if (r == nullptr) return -1;
        s->h = -1;
        s->row = r;
        return 0;
    }
    if (r == nullptr) {
        if (const char* dot = std::strrchr(method, '.')) method = dot + 1;
        PyObject* cls = PyType_GetName(Py_TYPE(self));
        if (cls == nullptr) return -1;
        PyErr_Format(PyExc_RuntimeError, "%U.%s: the ship has no native record", cls, method);
        Py_DECREF(cls);
        return -1;
    }
    s->h = h;
    s->row = r;
    return 0;
}

// `s.row` fetched again (ship_of's check and error). The row lives in the
// object table's std::vector, which moves every row when it grows, so a
// read of `s.row` after anything that may run Python (a point's attribute,
// float(), int(), a truth test, an App call) fetches it again first
// (OD-R7). 0, or -1 with the error.
int refetch(Ship& s, const char* what) { return ship_of(s.self, what, &s); }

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

// A motion write: `row` through the mirror's setters on the ship's live row
// (`s.h`), or -- a ship answering from its parked record (Ruling T13-2: no
// kernel reads it, no epoch) -- `parked` on that record, fetched now (a
// ship that gained its row since ship_of is written through the row).
template <class F, class G>
int rec_write(Ship& s, const char* what, F&& row, G&& parked) {
    if (s.h < 0) {
        const std::int64_t h = native_base::handle_of(s.self, cb::Kind::Object);
        if (h < 0) {
            cb::ObjectRow* r = objects::member_record_read(s.self);
            if (r == nullptr) return -1;
            parked(*r);
            return 0;
        }
        s.h = h;
    }
    return row_write(what, row);
}

// A point-or-None member of a parked record, as Mirror::set_fv writes a
// row's (the vector zero when unset).
void park_point(Vec3& field, std::int64_t& state, const Vec3* v) {
    field = v ? *v : Vec3{0.0, 0.0, 0.0};
    state = v ? 1 : 0;
}

double read_speed(const Ship& s) { return s.row->_current_speed; }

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

// `_current_angular_velocity`: *have 0 when it is unset. 0, or -1.
int read_cav(const Ship& s, int* have, Vec3* out) {
    return row_point(s.row->_current_angular_velocity_state, s.row->_current_angular_velocity,
                     "_current_angular_velocity", have, out);
}

int read_drift(const Ship& s, int* have, Vec3* out) {
    return row_point(s.row->_drift_velocity_state, s.row->_drift_velocity, "_drift_velocity",
                     have, out);
}

// GetImpulseEngineSubsystem as kernel M reads it: the row's ref (-1 None).
// A parked record holds a set slot as kRefUnrepresentable (its keep
// answers, ships_native.h): the kept engine's row is named again here (an
// exact dict read, no Python), kRefUnrepresentable when it has none.
std::int64_t ies_ref(const Ship& s) {
    const std::int64_t ref = s.row->_impulse_engine_subsystem;
    if (s.h >= 0 || ref != cb::kRefUnrepresentable) return ref;
    PyObject* sub = ships::slot_of(s.self, ships::kSlotImpulse);
    if (sub == nullptr) {
        PyErr_Clear();
        return ref;
    }
    const std::int64_t h =
        sub == Py_None ? -1 : native_base::handle_of(sub, cb::Kind::Subsystem);
    const bool none = sub == Py_None;
    Py_DECREF(sub);
    return none ? -1 : (h >= 0 ? h : cb::kRefUnrepresentable);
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
// A refusal of the impulse engine's live-limit walk (impulse_fractions /
// impulse_online_fraction follow the engine's `_parent_ship` to the ship's
// ROW; their fall_back's own text names the sensor kernel they share, not
// this operation): RuntimeError in the operation's words (T20 slice 20-Xb,
// 20-M2 review X m2); any other C++ error as raise_cpp. -1.
int raise_live_limits(const char* what, const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) == nullptr) return raise_cpp(what, e);
    PyErr_Format(PyExc_RuntimeError,
                 "%s: the impulse engine's live limits are read through its ship's "
                 "native row, and the ship has none",
                 what);
    return -1;
}

int output_fraction(std::int64_t ref, const char* what, double* out) {
    // A turn entry has stored its goal before this read, as the deleted
    // _begin_turn_goal did (CC-5: the order kept).
    try {
        *out = cb::impulse_fractions(cb::mirror(), ref).output;
    } catch (const std::exception& e) {
        return raise_live_limits(what, e);
    }
    return 0;
}

// The writes, each as its deleted descriptor wrote it: a setpoint or a goal
// clears turn_goal_owns_setpoint (TurnGoalSetpoint, OwnedTurnGoal; T20
// slice 20-M1 deleted them).

int write_speed_setpoint(Ship& s, double speed, const Vec3& d, PyObject* frame_int,
                         const char* what) {
    // The row holds the frame as a double: an int it cannot hold exactly is
    // refused, as the deleted OwnedSpeedSetpoint refused it (TypeError), and
    // counted in setter_refusals() under `_speed_setpoint` as its
    // _cannot_hold counted it (checkpoint A sweep R-t14-4).
    const double f = PyLong_AsDouble(frame_int);
    if (f == -1.0 && PyErr_Occurred()) {
        PyErr_Clear();
        refusals::count("_speed_setpoint");
        PyErr_Format(PyExc_TypeError, "%s: the frame is not exact as a double", what);
        return -1;
    }
    PyObject* back = PyLong_FromDouble(f);
    if (back == nullptr) return -1;
    const int same = PyObject_RichCompareBool(back, frame_int, Py_EQ);
    Py_DECREF(back);
    if (same < 0) return -1;
    if (!same) {
        refusals::count("_speed_setpoint");
        PyErr_Format(PyExc_TypeError, "%s: the frame is not exact as a double", what);
        return -1;
    }
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_floats(s.h, cb::Field::_speed_setpoint, {speed, d[0], d[1], d[2], f});
        },
        [&](cb::ObjectRow& r) { r._speed_setpoint = {speed, d[0], d[1], d[2], f}; });
}

std::vector<double> opt3(const Vec3* v) {
    return v ? std::vector<double>{(*v)[0], (*v)[1], (*v)[2]} : std::vector<double>{};
}

int write_av(Ship& s, const Vec3* v, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_fv(s.h, cb::Field::_target_angular_velocity_setpoint, opt3(v));
            m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, 0);
        },
        [&](cb::ObjectRow& r) {
            park_point(r._target_angular_velocity_setpoint,
                       r._target_angular_velocity_setpoint_state, v);
            r.turn_goal_owns_setpoint = 0;
        });
}

int write_fraction(Ship& s, const Vec3* v, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_fv(s.h, cb::Field::_target_angular_velocity_fraction, opt3(v));
        },
        [&](cb::ObjectRow& r) {
            park_point(r._target_angular_velocity_fraction,
                       r._target_angular_velocity_fraction_state, v);
        });
}

int write_goal(Ship& s, const std::vector<double>& g, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_floats(s.h, cb::Field::_turn_goal, g);
            m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, 0);
        },
        [&](cb::ObjectRow& r) {
            r._turn_goal = g;
            r.turn_goal_owns_setpoint = 0;
        });
}

int write_owns(Ship& s, bool v, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) { m.set_i(s.h, cb::Field::turn_goal_owns_setpoint, v); },
        [&](cb::ObjectRow& r) { r.turn_goal_owns_setpoint = v ? 1 : 0; });
}

int write_speed(Ship& s, double v, const char* what) {
    return rec_write(
        s, what, [&](cb::Mirror& m) { m.set_f(s.h, cb::Field::_current_speed, v); },
        [&](cb::ObjectRow& r) { r._current_speed = v; });
}

int write_cav(Ship& s, const Vec3& v, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_fv(s.h, cb::Field::_current_angular_velocity, {v[0], v[1], v[2]});
        },
        [&](cb::ObjectRow& r) {
            park_point(r._current_angular_velocity, r._current_angular_velocity_state, &v);
        });
}

int write_drift(Ship& s, const Vec3* v, const char* what) {
    return rec_write(
        s, what, [&](cb::Mirror& m) { m.set_fv(s.h, cb::Field::_drift_velocity, opt3(v)); },
        [&](cb::ObjectRow& r) { park_point(r._drift_velocity, r._drift_velocity_state, v); });
}

int write_mv(Ship& s, const std::vector<double>& mv, const char* what) {
    return rec_write(
        s, what, [&](cb::Mirror& m) { m.set_floats(s.h, cb::Field::_motion_vel, mv); },
        [&](cb::ObjectRow& r) { r._motion_vel = mv; });
}

int write_accel(Ship& s, const Vec3& a, const char* what) {
    return rec_write(
        s, what,
        [&](cb::Mirror& m) {
            m.set_floats(s.h, cb::Field::_acceleration, {a[0], a[1], a[2]});
        },
        [&](cb::ObjectRow& r) { r._acceleration = {a[0], a[1], a[2]}; });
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
PyObject* set_speed_core(Ship& s, PyObject* speed, PyObject* direction, PyObject* frame,
                         const char* what) {
    PyObject* f = PyNumber_Float(speed);
    if (f == nullptr) return nullptr;
    const double sp = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    Vec3 d;
    if (tg_point(direction, &d) < 0) return nullptr;
    PyObject* fi = PyNumber_Long(frame);
    if (fi == nullptr) return nullptr;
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
    if (refetch(s, what) < 0) return nullptr;  // the callers' conversions ran Python
    if (write_goal(s, goal, what) < 0) return nullptr;
    const std::int64_t ref = ies_ref(s);
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, what, &err);
    if (err) return nullptr;
    double max_aa = 0.0, max_av = 0.0;
    if (ies) {
        double imp_f;
        if (output_fraction(ref, what, &imp_f) < 0) return nullptr;
        max_aa = ies->impulse()._max_angular_accel * imp_f;
        max_av = ies->impulse()._max_angular_velocity * imp_f;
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
PyObject* turn_directions(Ship& s, const Mat3& R, const Vec3& here, Vec3 pf, Vec3 pt,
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
    return begin_turn_goal(s, goal, R, here, what);
}

// ── The helm law ────────────────────────────────────────────────────────────

// _PlayerControl.GetTargetSpeed(player): the throttle as a fraction of the
// engine's LIVE max speed (GetMaxSpeed), the legacy IMPULSE_UNIT per level
// with no authored limits.
double target_speed(const cb::SubsystemRow* ies, double out_f, long long level) {
    const double authored = ies ? ies->impulse()._max_speed : 0.0;
    const double effective = ies ? ies->impulse()._max_speed * out_f : 0.0;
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
    // THE MAIN-THREAD RULE before the arity check and every conversion (the
    // hygiene phase, slice 1.3; may_write's own check stays).
    if (objects::main_only(nargs > 0 ? args[0] : Py_None, kWhat) < 0) return nullptr;
    if (nargs != 9) {
        PyErr_SetString(PyExc_TypeError,
                        "helm_fly(player, dt, impulse_level, speed, pitch, yaw, roll, drift, keys)");
        return nullptr;
    }
    PyObject* player = args[0];
    if (may_write(player, kWhat) < 0) return nullptr;
    Ship s;
    if (ship_of(player, kWhat, &s) < 0) return nullptr;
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
    // pose() reads `_xform` (a GetAttr when the dict shortcut misses) and
    // may take the store's generic route: Python, like the conversions
    // above. So it runs first, and the ship's row and the impulse engine's
    // are taken after it (checkpoint A sweep A6-1 fix round 1, I1).
    Mat3 R;
    Vec3 here;
    if (pose(player, &R, &here) < 0) return nullptr;
    if (refetch(s, kWhat) < 0) return nullptr;

    const std::int64_t ref = ies_ref(s);
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return nullptr;
    // f = impulse_online_fraction(ies)
    double f;
    try {
        f = cb::impulse_online_fraction(cb::mirror(), ref);
    } catch (const std::exception& e) {
        raise_live_limits(kWhat, e);
        return nullptr;
    }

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
    if (refetch(s, kWhat) < 0) return nullptr;  // the rotation's write ran App code
    const std::vector<double> mv = s.row->_motion_vel;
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
    Ship s;
    if (ship_of(args[0], kWhat, &s) < 0) return nullptr;
    const long long level = PyLong_AsLongLong(args[1]);
    if (level == -1 && PyErr_Occurred()) return nullptr;
    if (refetch(s, kWhat) < 0) return nullptr;  // int() may run Python
    const std::int64_t ref = ies_ref(s);
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return nullptr;
    double out_f = 1.0;
    if (ies && output_fraction(ref, kWhat, &out_f) < 0) return nullptr;
    return PyFloat_FromDouble(target_speed(ies, out_f, level));
}

// motion_limits(ship)'s core: _effective_motion's limits. 0, or -1 with the
// error.
int live_limits(PyObject* ship, ml::Limits* out) {
    static const char* const kWhat = "motion_limits";
    Ship s;
    if (ship_of(ship, kWhat, &s) < 0) return -1;
    const std::int64_t ref = ies_ref(s);
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kWhat, &err);
    if (err) return -1;
    double out_f = 1.0;
    if (ies && output_fraction(ref, kWhat, &out_f) < 0) return -1;
    *out = ml::effective_motion(ies, out_f);
    return 0;
}

// motion_limits(ship) -> (has_linear, max_speed, max_accel, has_angular,
// max_ang_vel, max_ang_accel): _effective_motion's.
PyObject* py_motion_limits(PyObject*, PyObject* ship) {
    ml::Limits l;
    if (live_limits(ship, &l) < 0) return nullptr;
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
    Ship s;
    if (ship_of(args[0], kWhat, &s) < 0) return nullptr;
    const int drop = PyObject_IsTrue(args[1]);
    if (drop < 0) return nullptr;
    if (refetch(s, kWhat) < 0) return nullptr;  // bool() may run Python
    if (write_accel(s, kZero, kWhat) < 0) return nullptr;
    if (drop && !s.row->_motion_vel.empty() && write_mv(s, {}, kWhat) < 0) return nullptr;
    Py_RETURN_NONE;
}

// helm_seed_ship(player, speed, pitch, yaw, roll):
// _PlayerControl._sync_ship_integrator_from_control's two ship writes, the
// manual -> AI hand-off (T20 slice 20-M1): `player._current_speed =
// speed`, then, when the body rate is set, `player._current_angular_velocity
// = TGPoint3(pitch, -roll, -yaw)` (the deleted
// `getattr(player, "_current_angular_velocity", None) is not None`: an
// unset rate is skipped, an unrepresentable one raises TypeError).
PyObject* py_helm_seed_ship(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    static const char* const kWhat = "helm_seed_ship";
    if (objects::main_only(nargs > 0 ? args[0] : Py_None, kWhat) < 0) return nullptr;
    if (nargs != 5) {
        PyErr_SetString(PyExc_TypeError, "helm_seed_ship(player, speed, pitch, yaw, roll)");
        return nullptr;
    }
    PyObject* player = args[0];
    if (may_write(player, kWhat) < 0) return nullptr;
    Ship s;
    if (ship_of(player, kWhat, &s) < 0) return nullptr;
    double in[4];  // speed, pitch, yaw, roll
    for (int k = 0; k < 4; ++k) {
        in[k] = PyFloat_AsDouble(args[1 + k]);
        if (in[k] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    if (refetch(s, kWhat) < 0) return nullptr;  // float() may run Python
    if (write_speed(s, in[0], kWhat) < 0) return nullptr;
    int have;
    Vec3 cav;
    if (read_cav(s, &have, &cav) < 0) return nullptr;
    if (have && write_cav(s, {in[1], -in[3], -in[2]}, kWhat) < 0) return nullptr;
    Py_RETURN_NONE;
}

// helm_sync_from_ship(player) -> (speed, rates): _PlayerControl.
// _sync_control_from_ship's ship side, the AI -> manual hand-off (T20 slice
// 20-M1). `speed` is the law's vector speed `_motion_vel[3]` while the
// vector stands, else the velocity on the nose (`v . GetWorldRotation().
// GetCol(1)`, GetVelocity's and GetWorldRotation's C functions); `rates`
// the helm's (pitch, yaw, roll) = (cav.x, -cav.z, -cav.y) from the body
// rate, or None when it is unset. Then the two setpoint clears
// (clear_setpoints). The helm assigns its own state from the result; the
// in-system warp's abort stays the helm's next call.
PyObject* py_helm_sync_from_ship(PyObject*, PyObject* player) {
    static const char* const kWhat = "helm_sync_from_ship";
    if (may_write(player, kWhat) < 0) return nullptr;
    Ship s;
    if (ship_of(player, kWhat, &s) < 0) return nullptr;
    double speed;
    if (s.row->_motion_vel.size() == 4) {
        speed = s.row->_motion_vel[3];
    } else {
        // pose() may run Python (the store's generic route): the row is
        // fetched again after it.
        Mat3 R;
        Vec3 here;
        if (pose(player, &R, &here) < 0) return nullptr;
        const Vec3 fwd = col(R, 1);
        PyObject* noargs[1] = {nullptr};
        PyObject* v = mg::get_velocity(player, noargs, 0, nullptr);
        if (v == nullptr) return nullptr;
        Vec3 vv;
        const int rc = raw_point(v, &vv);
        Py_DECREF(v);
        if (rc < 0) return nullptr;
        speed = vv[0] * fwd[0] + vv[1] * fwd[1] + vv[2] * fwd[2];
        if (refetch(s, kWhat) < 0) return nullptr;
    }
    int have;
    Vec3 cav;
    if (read_cav(s, &have, &cav) < 0) return nullptr;
    if (clear_setpoints(player, kWhat) < 0) return nullptr;
    if (!have) return Py_BuildValue("(dO)", speed, Py_None);
    return Py_BuildValue("(d(ddd))", speed, cav[0], -cav[2], -cav[1]);
}

// motion_hold(ship): WarpEngineSubsystem._hold_ship's two motion writes
// (T20 slice 20-M1), `ship._current_speed = 0.0` then
// `ship._current_angular_velocity = TGPoint3(0.0, 0.0, 0.0)`.
PyObject* py_motion_hold(PyObject*, PyObject* ship) {
    static const char* const kWhat = "motion_hold";
    if (may_write(ship, kWhat) < 0) return nullptr;
    Ship s;
    if (ship_of(ship, kWhat, &s) < 0) return nullptr;
    if (write_speed(s, 0.0, kWhat) < 0 || write_cav(s, kZero, kWhat) < 0) return nullptr;
    Py_RETURN_NONE;
}

// motion_body_rate(ship) -> (x, y, z) or None: the ship's body rate as
// collisions._resolve_body's deleted `getattr(obj,
// "_current_angular_velocity", None)` read it (T20 slice 20-M2): the
// record's rate, BODY frame; None when it is unset; TypeError for one the
// record holds as unrepresentable. A read: no thread check.
PyObject* py_motion_body_rate(PyObject*, PyObject* ship) {
    Ship s;
    if (ship_of(ship, "motion_body_rate", &s) < 0) return nullptr;
    int have;
    Vec3 cav;
    if (read_cav(s, &have, &cav) < 0) return nullptr;
    if (!have) Py_RETURN_NONE;
    return Py_BuildValue("(ddd)", cav[0], cav[1], cav[2]);
}

PyMethodDef kMethods[] = {
    {"motion_body_rate", cxx_errors::meth<&py_motion_body_rate>(), METH_O,
     "motion_body_rate(obj) -> (x, y, z) or None: its record's body rate (body frame); None "
     "when unset, as for every object but a ship (a ship's is set from creation and "
     "cannot be unset)."},
    {"helm_seed_ship", cxx_errors::meth<&py_helm_seed_ship>(), METH_FASTCALL,
     "helm_seed_ship(player, speed, pitch, yaw, roll): the manual -> AI hand-off's ship "
     "writes (its speed record and, when set, its body rate)."},
    {"helm_sync_from_ship", cxx_errors::meth<&py_helm_sync_from_ship>(), METH_O,
     "helm_sync_from_ship(player) -> (speed, (pitch, yaw, roll) or None): the AI -> manual "
     "hand-off's ship reads, then its two setpoint clears. The rates are None only for an "
     "object whose body rate is unset, never for a ship."},
    {"motion_hold", cxx_errors::meth<&py_motion_hold>(), METH_O,
     "motion_hold(ship): its speed record and body rate zeroed (the warp-in slide's hold)."},
    {"helm_fly", cxx_errors::meth<&py_helm_fly>(),
     METH_FASTCALL,
     "helm_fly(player, dt, impulse_level, speed, pitch, yaw, roll, drift, keys) -> (speed, "
     "pitch, yaw, roll, drift): the helm's flight by the motion law (ship_motion_native.h)."},
    {"helm_target_speed",
     cxx_errors::meth<&py_helm_target_speed>(),
     METH_FASTCALL, "helm_target_speed(player, impulse_level): the throttle's commanded speed."},
    {"motion_limits", cxx_errors::meth<&py_motion_limits>(), METH_O,
     "motion_limits(ship) -> (has_linear, max_speed, max_accel, has_angular, max_ang_vel, "
     "max_ang_accel): the impulse engine's live limits."},
    {"motion_no_thrust",
     cxx_errors::meth<&py_motion_no_thrust>(),
     METH_FASTCALL,
     "motion_no_thrust(ship, drop_vector): no commanded acceleration (and the law's vector "
     "dropped)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int angular_limit(PyObject* ship, bool* has_angular, double* max_ang_vel) {
    ml::Limits l;
    if (live_limits(ship, &l) < 0) return -1;
    *has_angular = l.has_angular;
    *max_ang_vel = l.max_ang_vel;
    return 0;
}

// ── The method table's C functions ─────────────────────────────────────────

PyObject* set_speed(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    static const char* const kQual = "ShipClass.SetSpeed";
    static const char* const kParams[] = {"speed", "direction", "frame"};
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    PyObject* a[3];
    if (bind_args(kQual, kParams, 3, 3, args, nargs, kwnames, a) < 0) return nullptr;
    return set_speed_core(s, a[0], a[1], a[2], kQual);
}

PyObject* set_impulse(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                      PyObject* kwnames) {
    static const char* const kQual = "ShipClass.SetImpulse";
    static const char* const kParams[] = {"speed", "direction", "frame"};
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    PyObject* a[3];
    if (bind_args(kQual, kParams, 3, 3, args, nargs, kwnames, a) < 0) return nullptr;
    const std::int64_t ref = ies_ref(s);
    bool err;
    const cb::SubsystemRow* ies = ies_row(ref, kQual, &err);
    if (err) return nullptr;
    const double max_speed = ies ? ies->impulse()._max_speed : 0.0;
    if (!(max_speed > 0.0)) return set_speed_core(s, a[0], a[1], a[2], kQual);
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
    PyObject* r = set_speed_core(s, sp, a[1], a[2], kQual);
    Py_DECREF(sp);
    return r;
}

PyObject* get_speed_setpoint(PyObject* self, PyObject*) {
    Ship s;
    if (ship_of(self, "GetSpeedSetpoint", &s) < 0) return nullptr;
    // A copy: point() makes a TGPoint3 (App code) before v[0] is read.
    const std::vector<double> v = s.row->_speed_setpoint;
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
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    Vec3 v;
    if (tg_point(vec, &v) < 0) return nullptr;
    // Any other angular command ends a stored turn goal.
    if (write_av(s, &v, kQual) < 0 || write_fraction(s, nullptr, kQual) < 0 ||
        write_goal(s, {}, kQual) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* set_target_av_fraction(PyObject* self, PyObject* vec) {
    static const char* const kQual = "ShipClass.SetTargetAngularVelocityFraction";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    Vec3 frac;
    if (tg_point(vec, &frac) < 0) return nullptr;
    if (write_fraction(s, &frac, kQual) < 0 || write_av(s, &kZero, kQual) < 0 ||
        write_goal(s, {}, kQual) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_target_av_setpoint(PyObject* self, PyObject*) {
    Ship s;
    if (ship_of(self, "GetTargetAngularVelocitySetpoint", &s) < 0) return nullptr;
    int have;
    Vec3 v;
    if (row_point(s.row->_target_angular_velocity_setpoint_state,
                  s.row->_target_angular_velocity_setpoint, "_target_angular_velocity_setpoint",
                  &have, &v) < 0)
        return nullptr;
    if (!have) Py_RETURN_NONE;
    return point(v);
}

namespace {

// `cav = self._current_angular_velocity` as the deleted descriptor read it:
// the record's body rate; AttributeError when it is unset, TypeError for an
// unrepresentable one. 0 with *out, or -1.
int body_rate(PyObject* self, const char* what, Vec3* out) {
    Ship s;
    if (ship_of(self, what, &s) < 0) return -1;
    int have;
    if (read_cav(s, &have, out) < 0) return -1;
    if (!have) {
        PyErr_SetString(PyExc_AttributeError, "_current_angular_velocity");
        return -1;
    }
    return 0;
}

// `not (cav.x or cav.y or cav.z)`: a NaN is true, -0.0 false.
bool at_rest(const Vec3& cav) { return !(cav[0] != 0.0 || cav[1] != 0.0 || cav[2] != 0.0); }

}  // namespace

// ShipClass.GetAngularVelocityTG (T20 slice 20-M2; the deleted ships.py
// body): the ship's actual angular velocity, world space. Not turning
// under its own controller (a zero body rate): the PhysicsObjectClass
// field a drifter spins by, its C function. Else `v = TGPoint3(cav.x,
// cav.y, cav.z); v.MultMatrixLeft(self.GetWorldRotation())`: R . w_body,
// each row's sum left to right (math.py TGPoint3.MultMatrixLeft).
PyObject* get_angular_velocity_tg(PyObject* self, PyObject*) {
    Vec3 cav;
    if (body_rate(self, "GetAngularVelocityTG", &cav) < 0) return nullptr;
    if (at_rest(cav)) return objects::get_angular_velocity_tg(self, nullptr);
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    return point({R[0] * cav[0] + R[1] * cav[1] + R[2] * cav[2],
                  R[3] * cav[0] + R[4] * cav[1] + R[5] * cav[2],
                  R[6] * cav[0] + R[7] * cav[1] + R[8] * cav[2]});
}

// ShipClass.GetAngularVelocity(space=None) (the deleted ships.py body). At
// rest: the base's C function, with `space` when one was given. Else
// `space == getattr(App.PhysicsObjectClass, "DIRECTION_MODEL_SPACE", 1)`
// (the class and its constant read by name now, as the body's `import App`
// did; the comparison is `space`'s own): the body rate itself, a fresh
// point; any other space GetAngularVelocityTG's answer, which reads the
// record again (the comparison may have run Python).
PyObject* get_angular_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    static const char* const kQual = "ShipClass.GetAngularVelocity";
    static const char* const kParams[] = {"space"};
    PyObject* a[1];
    if (bind_args(kQual, kParams, 1, 0, args, nargs, kwnames, a) < 0) return nullptr;
    PyObject* space = a[0] != nullptr ? a[0] : Py_None;
    Vec3 cav;
    if (body_rate(self, "GetAngularVelocity", &cav) < 0) return nullptr;
    if (at_rest(cav)) {
        if (space == Py_None) return objects::get_angular_velocity(self, nullptr, 0, nullptr);
        PyObject* one[1] = {space};
        return objects::get_angular_velocity(self, one, 1, nullptr);
    }
    PyObject* cls = callout::mod_attr("App", "PhysicsObjectClass");
    if (cls == nullptr) return nullptr;
    PyObject* key = callout::name("DIRECTION_MODEL_SPACE");
    PyObject* model = key != nullptr ? PyObject_GetAttr(cls, key) : nullptr;
    Py_DECREF(cls);
    if (model == nullptr) {
        if (key == nullptr || !PyErr_ExceptionMatches(PyExc_AttributeError)) return nullptr;
        PyErr_Clear();
        model = PyLong_FromLong(1);
        if (model == nullptr) return nullptr;
    }
    PyObject* eq = PyObject_RichCompare(space, model, Py_EQ);
    Py_DECREF(model);
    if (eq == nullptr) return nullptr;
    const int same = PyObject_IsTrue(eq);
    Py_DECREF(eq);
    if (same < 0) return nullptr;
    if (same) return point(cav);
    return get_angular_velocity_tg(self, nullptr);
}

PyObject* get_impulse(PyObject* self, PyObject*) {
    static const char* const kQual = "ShipClass.GetImpulse";
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    bool err;
    const cb::SubsystemRow* ies = ies_row(ies_ref(s), kQual, &err);
    if (err) return nullptr;
    const double max_speed = ies ? ies->impulse()._max_speed : 0.0;
    // `if not max_speed or max_speed <= 0.0: return 0.0`
    if (max_speed == 0.0 || max_speed <= 0.0) return PyFloat_FromDouble(0.0);
    const double frac = std::fabs(read_speed(s)) / max_speed;
    return PyFloat_FromDouble(frac > 1.0 ? 1.0 : frac);
}

PyObject* is_reverse(PyObject* self, PyObject*) {
    Ship s;
    if (ship_of(self, "IsReverse", &s) < 0) return nullptr;
    return PyLong_FromLong(read_speed(s) < 0.0 ? 1 : 0);
}

PyObject* set_velocity(PyObject* self, PyObject* v) {
    static const char* const kQual = "ShipClass.SetVelocity";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    // super().SetVelocity(v): the record's _velocity.
    PyObject* r = objects::set_velocity(self, v);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    Vec3 xyz;
    if (tg_point(v, &xyz) < 0) return nullptr;
    if (refetch(s, kQual) < 0) return nullptr;  // the reads of `v` may run Python
    // Every impulse pod out: a standing drift snapshot takes the vector.
    int have;
    Vec3 drift;
    if (read_drift(s, &have, &drift) < 0) return nullptr;
    if (have && write_drift(s, &xyz, kQual) < 0) return nullptr;
    const std::vector<double> mv = s.row->_motion_vel;
    const double cs = read_speed(s);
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
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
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
    // Task 15), not the attribute. CompleteStop is a raw CPython method, so
    // EVERY C++ exception the travel body throws (a cast_error for a flight
    // slot holding no Flight, a type_error, bad_alloc) becomes the Python
    // error pybind's dispatcher made of it, never std::terminate
    // (cxx_errors.h; checkpoint A sweep A7-X1, the SetAI / ClearAI sibling).
    try {
        dauntless::host::travel::end_in_system_warp(self, "stopped");
    } catch (...) {
        cxx_errors::set_from_current();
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
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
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
    return turn_directions(s, R, here, pf, pt, has_secondary, sf, st, kQual);
}

PyObject* turn_toward_orientation(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                  PyObject* kwnames) {
    static const char* const kQual = "ShipClass.TurnTowardOrientation";
    static const char* const kParams[] = {"vForward", "vUp"};
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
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
    PyObject* eta = turn_directions(s, R, here, col(R, 1), pt, has_secondary, col(R, 2), st,
                                    kQual);
    if (eta == nullptr) return nullptr;
    Py_DECREF(eta);
    Py_RETURN_NONE;  // TurnTowardOrientation returns None
}

PyObject* turn_toward_direction(PyObject* self, PyObject* direction) {
    static const char* const kQual = "ShipClass.TurnTowardDirection";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    Vec3 d;
    if (tg_point(direction, &d) < 0) return nullptr;
    // Zero-length: a no-op, any prior setpoint preserved.
    if (length(d) < 1e-9) return PyFloat_FromDouble(0.0);
    ml::unitize(d);
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    return turn_directions(s, R, here, col(R, 1), d, true, kZero, kZero, kQual);
}

PyObject* turn_toward_location(PyObject* self, PyObject* target) {
    static const char* const kQual = "ShipClass.TurnTowardLocation";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
    Mat3 R;
    Vec3 here;
    if (pose(self, &R, &here) < 0) return nullptr;
    Vec3 t;
    if (raw_point(target, &t) < 0) return nullptr;
    const Vec3 diff{t[0] - here[0], t[1] - here[1], t[2] - here[2]};
    // At the target: a no-op, any prior setpoint preserved.
    if (length(diff) < 1e-9) Py_RETURN_NONE;
    // The POINT is the goal: the direction to it is re-taken every tick.
    PyObject* eta = begin_turn_goal(s, {1.0, t[0], t[1], t[2]}, R, here, kQual);
    if (eta == nullptr) return nullptr;
    Py_DECREF(eta);
    Py_RETURN_NONE;  // TurnTowardLocation returns None, not the ETA
}

PyObject* turn_toward_difference(PyObject* self, PyObject* difference) {
    static const char* const kQual = "ShipClass.TurnTowardDifference";
    if (may_write(self, kQual) < 0) return nullptr;
    Ship s;
    if (ship_of(self, kQual, &s) < 0) return nullptr;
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
    return turn_directions(s, R, here, col(R, 1), td.target_forward, true, col(R, 2),
                           td.target_up, kQual);
}

int clear_setpoints(PyObject* ship, const char* what) {
    if (may_write(ship, what) < 0) return -1;
    Ship s;
    if (ship_of(ship, what, &s) < 0) return -1;
    if (rec_write(
            s, what,
            [&](cb::Mirror& m) { m.set_floats(s.h, cb::Field::_speed_setpoint, {}); },
            [&](cb::ObjectRow& r) { r._speed_setpoint.clear(); }) < 0)
        return -1;
    return write_av(s, nullptr, what);
}

int no_thrust(PyObject* ship, bool drop_vector) {
    PyObject* args[2] = {ship, drop_vector ? Py_True : Py_False};
    PyObject* out = py_motion_no_thrust(nullptr, args, 2);
    if (out == nullptr) return -1;
    Py_DECREF(out);
    return 0;
}

// ── The test-only motion members (T20 slice 20-M1) ─────────────────────────
// ship_members / ship_set_members' five motion names: the record's value as
// the deleted descriptor read it, and its write with the descriptor's side
// effect (a setpoint or goal write clears turn_goal_owns_setpoint) and its
// rule for a value the record cannot hold (TypeError, nothing written).

namespace {

// A strong reference (ships_native.cc's shape).
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    ~Ref() { Py_XDECREF(p); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            Py_XDECREF(p);
            p = o.p;
            o.p = nullptr;
        }
        return *this;
    }
    explicit operator bool() const { return p != nullptr; }
    PyObject* get() const { return p; }
};

struct MemberNames {
    PyObject *speed, *speed_setpoint, *av_setpoint, *goal, *owns;
    // T20 slice 20-M2: the body rate, the drift snapshot, the keyboard turn
    // fraction, the law's velocity vector and its commanded acceleration.
    PyObject *cav, *drift, *fraction, *motion_vel, *accel;

    bool has(PyObject* name) const {
        return name == speed || name == speed_setpoint || name == av_setpoint ||
               name == goal || name == owns || name == cav || name == drift ||
               name == fraction || name == motion_vel || name == accel;
    }
    // A TGPoint3 member (None too unless it is the body rate).
    bool is_point(PyObject* name) const {
        return name == av_setpoint || name == cav || name == drift || name == fraction;
    }
};

MemberNames* member_names() {
    static MemberNames n{};
    static bool ready = false;
    if (ready) return &n;
    const char* const s[] = {"_current_speed", "_speed_setpoint",
                             "_target_angular_velocity_setpoint", "_turn_goal",
                             "_turn_goal_owns_setpoint", "_current_angular_velocity",
                             "_drift_velocity", "_target_angular_velocity_fraction",
                             "_motion_vel", "_acceleration"};
    PyObject** slots[] = {&n.speed, &n.speed_setpoint, &n.av_setpoint, &n.goal, &n.owns,
                          &n.cav,   &n.drift,          &n.fraction,    &n.motion_vel,
                          &n.accel};
    for (size_t k = 0; k < sizeof(s) / sizeof(s[0]); ++k) {
        *slots[k] = PyUnicode_InternFromString(s[k]);
        if (*slots[k] == nullptr) return nullptr;
    }
    ready = true;
    return &n;
}

// The record: the live row, else the parked one (objects::member_record_read).
// nullptr with TypeError for what is no ObjectClass (the real type decides:
// another native kind's parked record is no Object row).
cb::ObjectRow* member_rec(PyObject* ship) {
    if (objects::is_object_class(ship) != 1) {
        PyErr_Format(PyExc_TypeError, "%s has no native record", Py_TYPE(ship)->tp_name);
        return nullptr;
    }
    return objects::member_record_read(ship);
}

int cannot_hold(PyObject* name, const char* why) {
    PyErr_Format(PyExc_TypeError, "%U cannot hold the value: %s", name, why);
    return -1;
}

// The pending conversion error as the descriptor's refusal: a TypeError,
// ValueError or OverflowError (and, with `attr`, an AttributeError) becomes
// cannot_hold's TypeError; anything else (KeyboardInterrupt) propagates.
// -1.
int refuse_pending(PyObject* name, const char* why, bool attr = false) {
    if (PyErr_ExceptionMatches(PyExc_TypeError) || PyErr_ExceptionMatches(PyExc_ValueError) ||
        PyErr_ExceptionMatches(PyExc_OverflowError) ||
        (attr && PyErr_ExceptionMatches(PyExc_AttributeError))) {
        PyErr_Clear();
        return cannot_hold(name, why);
    }
    return -1;
}

// `p` is a TGPoint3 whose three components are exactly floats (the deleted
// native_combat._goal_point): 1 with *out, 0 not.
int goal_point(PyObject* p, Vec3* out) {
    PyTypeObject* pt = registered_point_type();
    if (pt == nullptr || !Py_IS_TYPE(p, pt)) return 0;
    Names* n = names();
    if (n == nullptr) return -1;
    PyObject* const nm[3] = {n->x, n->y, n->z};
    for (int k = 0; k < 3; ++k) {
        PyObject* c = PyObject_GetAttr(p, nm[k]);
        if (c == nullptr) return -1;
        const bool ok = PyFloat_CheckExact(c);
        if (ok) (*out)[k] = PyFloat_AS_DOUBLE(c);
        Py_DECREF(c);
        if (!ok) return 0;
    }
    return 1;
}

// The deleted native_combat._goal_row: [] for None; [1, p] for
// `[("loc", p), None]`; [2, pf, pt, 0] / [2, pf, pt, 1, sf, st] for
// `[("dirs", pf, pt, sf, st), None]`. 0, or -1 with TypeError.
int goal_row(PyObject* name, PyObject* v, std::vector<double>* out) {
    out->clear();
    if (v == Py_None) return 0;
    if (!PyList_CheckExact(v) || PyList_GET_SIZE(v) != 2 || PyList_GET_ITEM(v, 1) != Py_None)
        return cannot_hold(name, "a turn goal is [spec, None]");
    PyObject* spec = PyList_GET_ITEM(v, 0);
    if (!PyTuple_CheckExact(spec) || PyTuple_GET_SIZE(spec) == 0 ||
        !PyUnicode_CheckExact(PyTuple_GET_ITEM(spec, 0)))
        return cannot_hold(name, "the spec is not a (kind, ...) tuple");
    Ref keep(Py_NewRef(spec));  // a component's attribute read may run Python
    PyObject* kind = PyTuple_GET_ITEM(spec, 0);
    const Py_ssize_t len = PyTuple_GET_SIZE(spec);
    Vec3 a{}, b{}, c{}, d{};
    if (PyUnicode_CompareWithASCIIString(kind, "loc") == 0 && len == 2) {
        const int ok = goal_point(PyTuple_GET_ITEM(spec, 1), &a);
        if (ok < 0) return -1;
        if (ok) {
            *out = {1.0, a[0], a[1], a[2]};
            return 0;
        }
    }
    if (PyUnicode_CompareWithASCIIString(kind, "dirs") != 0 || len != 5)
        return cannot_hold(name, "the spec is neither a loc nor a dirs goal");
    int ok = goal_point(PyTuple_GET_ITEM(spec, 1), &a);
    if (ok > 0) ok = goal_point(PyTuple_GET_ITEM(spec, 2), &b);
    if (ok < 0) return -1;
    if (!ok) return cannot_hold(name, "a primary is not a TGPoint3 of floats");
    *out = {2.0, a[0], a[1], a[2], b[0], b[1], b[2]};
    PyObject* sf = PyTuple_GET_ITEM(spec, 3);
    PyObject* st = PyTuple_GET_ITEM(spec, 4);
    if (sf == Py_None && st == Py_None) {
        out->push_back(0.0);
        return 0;
    }
    ok = goal_point(sf, &c);
    if (ok > 0) ok = goal_point(st, &d);
    if (ok < 0) return -1;
    if (!ok) return cannot_hold(name, "the secondaries are not both TGPoint3s of floats");
    out->insert(out->end(), {1.0, c[0], c[1], c[2], d[0], d[1], d[2]});
    return 0;
}

// The deleted native_combat._goal_of: a fresh `[spec, None]`, or None.
PyObject* goal_of(const std::vector<double>& v) {
    if (v.empty()) Py_RETURN_NONE;
    Ref spec;
    if (v[0] == 1.0) {
        spec = Ref(Py_BuildValue("(sN)", "loc", point({v[1], v[2], v[3]})));
    } else if (v[7] == 0.0) {
        spec = Ref(Py_BuildValue("(sNNOO)", "dirs", point({v[1], v[2], v[3]}),
                                 point({v[4], v[5], v[6]}), Py_None, Py_None));
    } else {
        spec = Ref(Py_BuildValue("(sNNNN)", "dirs", point({v[1], v[2], v[3]}),
                                 point({v[4], v[5], v[6]}), point({v[8], v[9], v[10]}),
                                 point({v[11], v[12], v[13]})));
    }
    if (!spec) return nullptr;
    return Py_BuildValue("[OO]", spec.get(), Py_None);
}

// The deleted native_combat._speed_row: [] for None, else [speed, dx, dy,
// dz, frame] of `(speed, direction, frame)`. 0, or -1 with TypeError.
int speed_row(PyObject* name, PyObject* v, std::vector<double>* out) {
    out->clear();
    if (v == Py_None) return 0;
    Ref seq(PySequence_Fast(v, "not a sequence"));
    if (!seq) return refuse_pending(name, "not a (speed, direction, frame)");
    if (PySequence_Fast_GET_SIZE(seq.get()) != 3)
        return cannot_hold(name, "not a (speed, direction, frame)");
    PyObject* speed = PySequence_Fast_GET_ITEM(seq.get(), 0);
    PyObject* direction = PySequence_Fast_GET_ITEM(seq.get(), 1);
    PyObject* frame = PySequence_Fast_GET_ITEM(seq.get(), 2);
    if (!PyFloat_CheckExact(speed)) return cannot_hold(name, "the speed is not a float");
    const double sp = PyFloat_AS_DOUBLE(speed);
    Vec3 d;
    if (tg_point(direction, &d) < 0)
        return refuse_pending(name, "the direction is not a point", true);
    double f;
    if (PyLong_CheckExact(frame) || PyBool_Check(frame)) {
        f = PyLong_AsDouble(frame);
        if (f == -1.0 && PyErr_Occurred())
            return refuse_pending(name, "the frame is not exact as a double");
        Ref back(PyFloat_FromDouble(f));
        const int same = back ? PyObject_RichCompareBool(back.get(), frame, Py_EQ) : -1;
        if (same < 0) return -1;
        if (!same) return cannot_hold(name, "the frame is not exact as a double");
    } else if (PyFloat_CheckExact(frame)) {
        f = PyFloat_AS_DOUBLE(frame);
        if (!std::isfinite(f) || f != std::trunc(f))
            return cannot_hold(name, "the frame is not integral");
    } else {
        return cannot_hold(name, "the frame is not a number");
    }
    *out = {sp, d[0], d[1], d[2], f};
    return 0;
}

// A point-or-None member's vector and state in `r`, and its name for the
// unrepresentable read's message.
struct PointMember {
    Vec3* vec;
    std::int64_t* state;
    const char* label;
};

PointMember point_member(const MemberNames& n, cb::ObjectRow& r, PyObject* name) {
    if (name == n.cav)
        return {&r._current_angular_velocity, &r._current_angular_velocity_state,
                "_current_angular_velocity"};
    if (name == n.drift) return {&r._drift_velocity, &r._drift_velocity_state, "_drift_velocity"};
    if (name == n.fraction)
        return {&r._target_angular_velocity_fraction, &r._target_angular_velocity_fraction_state,
                "_target_angular_velocity_fraction"};
    return {&r._target_angular_velocity_setpoint, &r._target_angular_velocity_setpoint_state,
            "_target_angular_velocity_setpoint"};
}

// The deleted OwnedOptTuple(n)'s write: None, or exactly a list or tuple of
// `n` ints and floats (never a str or bytes), as floats. 0 with *out ([]
// for None), or -1 with the refusal.
int float_row(PyObject* name, PyObject* v, Py_ssize_t n, std::vector<double>* out) {
    out->clear();
    if (v == Py_None) return 0;
    if (!(PyList_CheckExact(v) || PyTuple_CheckExact(v)) || PySequence_Fast_GET_SIZE(v) != n)
        return cannot_hold(name, n == 4 ? "needs None or 4 numbers" : "needs None or 3 numbers");
    Ref keep(Py_NewRef(v));  // a float() below may run Python
    for (Py_ssize_t k = 0; k < n; ++k) {
        // (Read again each turn: a list may have been cut short meanwhile.)
        if (PySequence_Fast_GET_SIZE(v) != n)
            return cannot_hold(name, "the value changed while it was read");
        PyObject* x = PySequence_Fast_GET_ITEM(v, k);
        if (!PyLong_Check(x) && !PyFloat_Check(x)) return cannot_hold(name, "not a number");
        Ref item(Py_NewRef(x));
        const double d = PyFloat_AsDouble(item.get());
        if (d == -1.0 && PyErr_Occurred()) return refuse_pending(name, "not a number");
        out->push_back(d);
    }
    return 0;
}

}  // namespace

int member_get(PyObject* ship, PyObject* name, PyObject** out) {
    MemberNames* n = member_names();
    if (n == nullptr) return -1;
    if (!n->has(name)) return 0;
    const cb::ObjectRow* r = member_rec(ship);
    if (r == nullptr) return -1;
    if (name == n->speed) {
        *out = PyFloat_FromDouble(r->_current_speed);
    } else if (name == n->owns) {
        *out = PyBool_FromLong(r->turn_goal_owns_setpoint != 0);
    } else if (n->is_point(name)) {
        // A fresh TGPoint3, or None when unset; the body rate is not
        // optional (the deleted OwnedPoint: unset reads AttributeError).
        const PointMember pm = point_member(*n, const_cast<cb::ObjectRow&>(*r), name);
        int have;
        Vec3 v;
        if (row_point(*pm.state, *pm.vec, pm.label, &have, &v) < 0) return -1;
        if (!have && name == n->cav) {
            PyErr_SetObject(PyExc_AttributeError, name);
            return -1;
        }
        *out = have ? point(v) : Py_NewRef(Py_None);
    } else if (name == n->motion_vel || name == n->accel) {
        // None, or a tuple of the record's floats (the deleted OwnedOptTuple).
        // A copy: the tuple's allocation may collect, running Python that
        // moves or rewrites the row (CPA-66).
        const std::vector<double> v = name == n->motion_vel ? r->_motion_vel : r->_acceleration;
        if (v.empty()) {
            *out = Py_NewRef(Py_None);
        } else {
            *out = PyTuple_New(static_cast<Py_ssize_t>(v.size()));
            for (size_t k = 0; *out != nullptr && k < v.size(); ++k) {
                PyObject* f = PyFloat_FromDouble(v[k]);
                if (f == nullptr) {
                    Py_CLEAR(*out);
                } else {
                    PyTuple_SET_ITEM(*out, static_cast<Py_ssize_t>(k), f);
                }
            }
        }
    } else if (name == n->goal) {
        *out = goal_of(std::vector<double>(r->_turn_goal));  // a copy: points run App code
    } else {
        const std::vector<double> v = r->_speed_setpoint;  // a copy, as above
        if (v.empty()) {
            *out = Py_NewRef(Py_None);
        } else {
            PyObject* frame = PyLong_FromDouble(v[4]);
            PyObject* p = frame ? point({v[1], v[2], v[3]}) : nullptr;
            if (p == nullptr) {
                Py_XDECREF(frame);
                return -1;
            }
            *out = Py_BuildValue("(dNN)", v[0], p, frame);
        }
    }
    return *out != nullptr ? 1 : -1;
}

int member_set(PyObject* ship, PyObject* name, PyObject* v) {
    MemberNames* n = member_names();
    if (n == nullptr) return -1;
    if (!n->has(name)) return 0;
    if (objects::is_object_class(ship) != 1) {
        PyErr_Format(PyExc_TypeError, "%s has no native record", Py_TYPE(ship)->tp_name);
        return -1;
    }
    // Every conversion first (each may run Python); the record after.
    double sp = 0.0;
    int truth = 0, have = 0;
    Vec3 p{};
    std::vector<double> fl;
    if (name == n->speed) {
        if (PyUnicode_Check(v) || PyBytes_Check(v)) return cannot_hold(name, "not a number");
        sp = PyFloat_AsDouble(v);
        if (sp == -1.0 && PyErr_Occurred()) return refuse_pending(name, "not a number");
    } else if (name == n->owns) {
        truth = PyObject_IsTrue(v);
        if (truth < 0) return refuse_pending(name, "no truth value");
    } else if (n->is_point(name)) {
        if (v == Py_None) {
            if (name == n->cav) return cannot_hold(name, "not optional");
        } else {
            PyTypeObject* pt = registered_point_type();
            if (pt == nullptr || !PyObject_TypeCheck(v, pt))
                return cannot_hold(name, "not a TGPoint3");
            Names* nm = names();
            if (nm == nullptr) return -1;
            PyObject* const xyz[3] = {nm->x, nm->y, nm->z};
            for (int k = 0; k < 3; ++k) {
                Ref c(PyObject_GetAttr(v, xyz[k]));
                if (!c) return -1;
                if (!PyLong_Check(c.get()) && !PyFloat_Check(c.get()))
                    return cannot_hold(name, "a component is not a number");
                p[k] = PyFloat_AsDouble(c.get());
                if (p[k] == -1.0 && PyErr_Occurred()) return -1;
            }
            have = 1;
        }
    } else if (name == n->goal) {
        if (goal_row(name, v, &fl) < 0) return -1;
    } else if (name == n->motion_vel || name == n->accel) {
        if (float_row(name, v, name == n->motion_vel ? 4 : 3, &fl) < 0) return -1;
    } else if (speed_row(name, v, &fl) < 0) {
        return -1;
    }
    cb::ObjectRow* r = objects::member_record(ship, "ship_set_members");  // thread first
    if (r == nullptr) return -1;
    if (native_base::handle_of(ship, cb::Kind::Object) >= 0) {
        try {
            cb::refuse_during_compute("ship_set_members");
        } catch (const std::logic_error& e) {
            PyErr_SetString(PyExc_RuntimeError, e.what());
            return -1;
        }
    }
    if (name == n->speed) {
        r->_current_speed = sp;
    } else if (name == n->owns) {
        r->turn_goal_owns_setpoint = truth;
    } else if (n->is_point(name)) {
        const PointMember pm = point_member(*n, *r, name);
        *pm.state = have;
        *pm.vec = have ? p : kZero;
        // A setpoint write clears the goal's ownership of it; the body
        // rate, the drift and the fraction carry no side effect.
        if (name == n->av_setpoint) r->turn_goal_owns_setpoint = 0;
    } else if (name == n->goal) {
        r->_turn_goal = fl;
        r->turn_goal_owns_setpoint = 0;
    } else if (name == n->motion_vel) {
        r->_motion_vel = fl;
    } else if (name == n->accel) {
        r->_acceleration = fl;
    } else {
        r->_speed_setpoint = fl;
    }
    cb::mirror().bump_epoch();
    return 1;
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

int hold(PyObject* ship) {
    PyObject* r = py_motion_hold(nullptr, ship);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

}  // namespace dauntless::host::ship_motion
