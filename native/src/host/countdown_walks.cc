// native/src/host/countdown_walks.cc -- the countdown walks' bindings
// (countdown_walks.h): the three tables, their callouts, the lifetime step
// and the rock skip. Built with -ffp-contract=off
// (DAUNTLESS_HOST_EXACT_FP_SOURCES): countdown_walks_core.h's `-= dt` and
// compares, and the lifetime's `life -= dt`, compile here.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "countdown_walks.h"

#include <Python.h>

#include <stdexcept>
#include <string>
#include <utility>

#include "countdown_walks_core.h"
#include "dauntless/combat/mirror.h"
#include "getters_internal.h"
#include "instance_dict.h"
#include "owned_descr.h"

namespace py = pybind11;
namespace cw = dauntless::host::countdown;
namespace mg = dauntless::host::method_getters::detail;

namespace dauntless::host::countdown_walks {

namespace {

using Obj = py::object;

// The ONE table of each (never destroyed: no teardown order; see
// countdown_walks.h GC).
cw::LifetimeTable<Obj>& lifetimes() {
    static auto* t = new cw::LifetimeTable<Obj>();
    return *t;
}
cw::CascadeTable<Obj>& cascades() {
    static auto* t = new cw::CascadeTable<Obj>();
    return *t;
}
cw::RockTable<Obj>& rocks() {
    static auto* t = new cw::RockTable<Obj>();
    return *t;
}

bool same(const Obj& a, const Obj& b) { return a.is(b); }

// ── the callouts ────────────────────────────────────────────────────────────

enum Callout : int { kExpire = 0, kFire, kRetire, kCallouts };

const char* const kCalloutNames[kCallouts] = {"lifetime expire", "subsystem cascade fire",
                                              "rock death retire"};

struct Pair {
    Obj holder;
    Obj name;
};

Pair* callouts() {
    static Pair* c = new Pair[kCallouts];
    return c;
}

// callout(k)(arg), the callout looked up NOW: 0, or -1 with the error set.
int call(int k, PyObject* arg) {
    const Pair& p = callouts()[k];
    if (!p.holder) {
        PyErr_Format(PyExc_RuntimeError, "countdown walks: %s called before its install",
                     kCalloutNames[k]);
        return -1;
    }
    PyObject* fn = PyObject_GetAttr(p.holder.ptr(), p.name.ptr());
    if (fn == nullptr) return -1;
    PyObject* r = PyObject_CallOneArg(fn, arg);
    Py_DECREF(fn);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

void install_pair(int k, py::tuple pair) {
    if (pair.size() != 2 || !PyUnicode_Check(pair[1].ptr()))
        throw py::type_error(std::string(kCalloutNames[k]) +
                             ": the callout must be a (holder, name) pair");
    Pair next{py::object(pair[0]), py::object(pair[1])};
    std::swap(callouts()[k], next);
}  // the old pair released here, after the new one is in place

// float(o) (PyFloat_AsDouble's rules).
double as_float(py::handle o) {
    const double v = PyFloat_AsDouble(o.ptr());
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// ── the owned fields ────────────────────────────────────────────────────────

mg::FieldRef g_life_time{"engine.appc.objects", "DamageableObject", "_life_time",
                         mg::FieldKind::kScalar};
mg::FieldRef g_containing_set{"engine.appc.objects", "ObjectClass", "_containing_set",
                              mg::FieldKind::kRef};
mg::FieldRef g_dead{"engine.appc.objects", "DamageableObject", "_dead",
                    mg::FieldKind::kScalar};

PyObject* nslot_name() {
    static PyObject* n = nullptr;
    if (n == nullptr) n = PyUnicode_InternFromString("_nslot");
    return n;
}

// The descriptor's own main-thread test (OwnedField._store: `_get_ident()
// != _MAIN_IDENT` queues): `threading.get_ident` is
// PyThread_get_thread_ident(), compared with native_combat's `_MAIN_IDENT`
// read at each call, as the descriptor reads it (aitree.cc's
// on_descriptor_main_thread). 1 on it, 0 off it, -1 with an error.
int on_main_thread() {
    static PyObject* mod = nullptr;
    static PyObject* name = nullptr;
    if (mod == nullptr) {
        mod = PyImport_ImportModule("engine.appc.native_combat");
        if (mod == nullptr) return -1;
    }
    if (name == nullptr) {
        name = PyUnicode_InternFromString("_MAIN_IDENT");
        if (name == nullptr) return -1;
    }
    PyObject* v = PyDict_GetItemWithError(PyModule_GetDict(mod), name);
    if (v == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "countdown walks: engine.appc.native_combat has no _MAIN_IDENT");
        return -1;
    }
    if (!PyLong_CheckExact(v)) return 0;  // the descriptor's != then queues
    const unsigned long ident = PyLong_AsUnsignedLong(v);
    if (ident == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
        PyErr_Clear();  // out of range: never this thread
        return 0;
    }
    return PyThread_get_thread_ident() == ident ? 1 : 0;
}

// `obj._life_time = value` (value an exact float), the stock
// OwnedScalar(float)'s store in C when its conditions hold: the descriptor
// is the stock one for obj's type (the read replica's verdict), the instance
// dict has str keys only, and either `_nslot` is absent (the dict store) or
// an exact int on the main thread (the row; a stale handle is left to the
// descriptor). 1 stored, 0 the descriptor decides, -1 with an error.
// OwnedScalar.__set__ of a float validates nothing and stores it as given.
int store_float_fast(PyObject* obj, PyObject* value) {
#if defined(Py_GIL_DISABLED)
    (void)obj;
    (void)value;
    return 0;  // platform: the verdict cache is unlocked (as the getters')
#else
    namespace cb = dauntless::combat;
    if (mg::resolve_field(g_life_time) < 0) return -1;
    if (g_life_time.state != 1 || g_life_time.scalar != mg::ScalarType::kFloat) return 0;
    if (owned_descr::pending_off_main()) return 0;
    const int main = on_main_thread();  // may import: before the dict is borrowed
    if (main < 0) return -1;
    if (nslot_name() == nullptr) return -1;
    PyObject* d = k1_built_dict(obj);
    if (d == nullptr || !mg::str_keys_only(d)) return 0;
    if (!mg::field_type_fast(g_life_time, Py_TYPE(obj))) return 0;
    PyObject* h = PyDict_GetItemWithError(d, nslot_name());  // str keys: no Python runs
    if (h == nullptr) {
        if (PyErr_Occurred()) return -1;
        // `d.get("_nslot")` is None: `d[self._name] = value`.
        return PyDict_SetItem(d, g_life_time.name_str, value) < 0 ? -1 : 1;
    }
    if (!PyLong_CheckExact(h) || !main) return 0;
    int overflow = 0;
    const long long row = PyLong_AsLongLongAndOverflow(h, &overflow);
    if (overflow != 0 || (row == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return 0;
    }
    try {
        cb::mirror().set_f(row, g_life_time.fid, PyFloat_AS_DOUBLE(value));
        return 1;
    } catch (const std::exception&) {
        return 0;  // a stale handle: the descriptor raises its own error
    }
#endif
}

// `obj._life_time = value` (value owned by the caller): 0, or -1.
int store_life(PyObject* obj, PyObject* value) {
    if (PyFloat_CheckExact(value)) {
        const int r = store_float_fast(obj, value);
        if (r != 0) return r < 0 ? -1 : 0;
    }
    return PyObject_SetAttr(obj, g_life_time.name_str, value);
}

// `life > 0.0` for a non-float: 1 / 0 / -1.
int positive(PyObject* life) {
    PyObject* zero = PyFloat_FromDouble(0.0);
    if (zero == nullptr) return -1;
    const int r = PyObject_RichCompareBool(life, zero, Py_GT);
    Py_DECREF(zero);
    return r;
}

// The truth of an owned scalar read: 1 / 0 / -1 (getters_rows.cc's
// owned_truth: a row value's truth without building it).
int owned_truth(mg::FieldRef& f, PyObject* self) {
    mg::RowScalar row;
    PyObject* obj = nullptr;
    const int r = mg::owned_scalar(f, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1) return row.type == mg::ScalarType::kFloat ? row.f != 0.0 : row.i != 0;
    const int t = PyObject_IsTrue(obj);
    Py_DECREF(obj);
    return t;
}

// ── the hooks ───────────────────────────────────────────────────────────────

struct LifetimeHooks {
    double dt;
    PyObject* dt_obj;  // `dt` as the float the body subtracted (owned)

    // The step (countdown_walks.h): cw::kLife* or -1.
    int step(const Obj& o) {
        PyObject* obj = o.ptr();
        if (resolve_or_none() < 0) return -1;
        mg::RowScalar row;
        PyObject* life = nullptr;
        const int r = mg::owned_scalar(g_life_time, obj, &row, &life);
        if (r < 0) {
            // getattr(obj, "_life_time", None)
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();
            return cw::kLifeDrop;
        }
        if (r == 1) {
            if (row.type == mg::ScalarType::kFloat) return step_float(obj, row.f);
            life = mg::scalar_object(row);
            if (life == nullptr) return -1;
        }
        if (life == Py_None) {
            Py_DECREF(life);
            return cw::kLifeDrop;
        }
        if (PyFloat_CheckExact(life)) {
            const double v = PyFloat_AS_DOUBLE(life);
            Py_DECREF(life);
            return step_float(obj, v);
        }
        PyObject* next = PyNumber_InPlaceSubtract(life, dt_obj);  // life -= dt
        Py_DECREF(life);
        if (next == nullptr) return -1;
        const Obj held = py::reinterpret_steal<Obj>(next);
        if (store_life(obj, next) < 0) return -1;
        const int keep = positive(next);
        if (keep < 0) return -1;
        return keep ? cw::kLifeKeep : cw::kLifeExpire;
    }

    int step_float(PyObject* obj, double life) {
        life -= dt;
        PyObject* v = PyFloat_FromDouble(life);
        if (v == nullptr) return -1;
        const int r = store_life(obj, v);
        Py_DECREF(v);
        if (r < 0) return -1;
        return life > 0.0 ? cw::kLifeKeep : cw::kLifeExpire;
    }

    // The field's name (interned by its resolve) before any read.
    static int resolve_or_none() { return mg::resolve_field(g_life_time); }

    int expire(const Obj& o) { return call(kExpire, o.ptr()); }
};

struct CascadeHooks {
    int fire(const Obj& ship) { return call(kFire, ship.ptr()); }
};

struct RockHooks {
    // `rock.GetContainingSet() is None or rock.IsDead()`: 1 / 0 / -1.
    int skip(const Obj& rock) {
        PyObject* s = mg::owned_ref_object(g_containing_set, rock.ptr());
        if (s == nullptr) return -1;
        const bool setless = s == Py_None;
        Py_DECREF(s);
        if (setless) return 1;
        return owned_truth(g_dead, rock.ptr());
    }
    int retire(const Obj& rock) { return call(kRetire, rock.ptr()); }
};

}  // namespace

void install(py::module_& m) {
    m.attr("SUBSYS_CASCADE_DELAY") = py::float_(cw::kCascadeDelay);

    // object_lifetime
    m.def(
        "lifetime_install", [](py::tuple expire) { install_pair(kExpire, expire); },
        py::arg("expire"),
        "Install object_lifetime's expiry callout: a (holder, name) pair "
        "looked up at every call (countdown_walks.h).");
    m.def(
        "lifetime_register",
        [](py::object obj) {
            if (obj.is_none()) return;
            cw::lifetime_register(lifetimes(), std::move(obj), same);
        },
        py::arg("obj"), "object_lifetime.register(obj): identity dedupe, then append.");
    m.def(
        "lifetime_advance",
        [](py::object dt) {
            const double step = as_float(dt);
            PyObject* dt_obj = PyFloat_FromDouble(step);
            if (dt_obj == nullptr) throw py::error_already_set();
            const Obj held = py::reinterpret_steal<Obj>(dt_obj);
            LifetimeHooks h{step, dt_obj};
            if (cw::lifetime_advance(lifetimes(), h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "object_lifetime.advance(dt): the lifetime walk (countdown_walks.h).");
    m.def(
        "lifetime_reset", [] { cw::lifetime_reset(lifetimes()); },
        "Empty the lifetime table.");
    m.def(
        "lifetime_entries",
        [] {
            py::list out;
            const std::vector<Obj> live = lifetimes().live;
            for (const Obj& o : live) out.append(o);
            return out;
        },
        "The lifetime table, read back: its objects in order.");

    // subsystem_cascade
    m.def(
        "subsys_cascade_install", [](py::tuple fire) { install_pair(kFire, fire); },
        py::arg("fire"),
        "Install subsystem_cascade's callout: a (holder, name) pair looked up "
        "at every call (countdown_walks.h).");
    m.def(
        "subsys_cascade_schedule",
        [](py::object ship) {
            cw::cascade_schedule(cascades(), std::move(ship), cw::kCascadeDelay, same);
        },
        py::arg("ship"),
        "subsystem_cascade.schedule's table step (after its gate): identity "
        "dedupe, then append with SUBSYS_CASCADE_DELAY.");
    m.def(
        "subsys_cascade_advance",
        [](py::object dt) {
            const double step = as_float(dt);
            CascadeHooks h;
            if (cw::cascade_advance(cascades(), step, h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "subsystem_cascade.advance(dt): the cascade walk.");
    m.def(
        "subsys_cascade_reset", [] { cw::cascade_reset(cascades()); },
        "Empty the subsystem cascade table.");
    m.def(
        "subsys_cascade_entries",
        [] {
            py::list out;
            const auto live = cascades().live;
            for (const auto& e : live) {
                py::dict d;
                d["ship"] = e->ship;
                d["time_left"] = py::float_(e->time_left);
                out.append(d);
            }
            return out;
        },
        "The subsystem cascade table, read back: fresh {ship, time_left} dicts.");

    // rocks.death
    m.def(
        "rock_death_install", [](py::tuple retire) { install_pair(kRetire, retire); },
        py::arg("retire"),
        "Install rocks.death's retire callout: a (holder, name) pair looked up "
        "at every call (countdown_walks.h).");
    m.def(
        "rock_death_begin",
        [](py::object rock, py::object life) {
            const double t = as_float(life);
            cw::rock_begin(rocks(), std::move(rock), t);
        },
        py::arg("rock"), py::arg("life"),
        "rocks.death.begin's `_dying.append({\"rock\", \"time_left\": life})`.");
    m.def(
        "rock_death_is_dying",
        [](py::object rock) { return cw::rock_is_dying(rocks(), rock, same); },
        py::arg("rock"), "rocks.death.is_dying_rock(rock).");
    m.def(
        "rock_death_advance",
        [](py::object dt) {
            const double step = as_float(dt);
            RockHooks h;
            if (cw::rock_advance(rocks(), step, h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "rocks.death.advance's countdown (after the ghosts).");
    m.def(
        "rock_death_reset", [] { cw::rock_reset(rocks()); }, "Empty the rock death table.");
    m.def(
        "rock_death_entries",
        [] {
            py::list out;
            const auto live = rocks().live;
            for (const auto& e : live) {
                py::dict d;
                d["rock"] = e->rock;
                d["time_left"] = py::float_(e->time_left);
                out.append(d);
            }
            return out;
        },
        "The rock death table, read back: fresh {rock, time_left} dicts.");
}

}  // namespace dauntless::host::countdown_walks
