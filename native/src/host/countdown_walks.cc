// native/src/host/countdown_walks.cc -- the countdown walks' bindings
// (countdown_walks.h): the three tables, the lifetime step, the rock skip
// and the C calls they make (the expiry, the cascade's fire, the retire).
// Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES):
// countdown_walks_core.h's `-= dt` and compares, and the lifetime's
// `life -= dt`, compile here.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "objects_native.h"
#include "store_offmain.h"  // THE main-thread test (CPA-53)
#include "countdown_walks.h"
#include "rocks_native.h"
#include "cxx_errors.h"
#include "death_native.h"
#include "subsystem_deliveries.h"

#include <Python.h>

#include <utility>

#include "countdown_walks_core.h"
#include "dauntless/combat/mirror.h"
#include "getters_internal.h"
#include "instance_dict.h"
#include "native_base.h"
#include "walk_support.h"

namespace py = pybind11;
namespace cw = dauntless::host::countdown;
namespace mg = dauntless::host::method_getters::detail;
namespace ws = dauntless::host::walk_support;

namespace dauntless::host::countdown_walks {

namespace {

using Obj = py::object;
using ws::as_float;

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

// ── the record (C runtime phase 2 Task 8: objects_native.h) ───────────────

// `obj._life_time = value` (value owned by the caller), for an object that is
// no DamageableObject (an attribute of its own): 0, or -1.
int store_life(PyObject* obj, PyObject* value) {
    return PyObject_SetAttrString(obj, "_life_time", value);
}

// `life > 0.0` for a non-float: 1 / 0 / -1.
int positive(PyObject* life) {
    PyObject* zero = PyFloat_FromDouble(0.0);
    if (zero == nullptr) return -1;
    const int r = PyObject_RichCompareBool(life, zero, Py_GT);
    Py_DECREF(zero);
    return r;
}

// ── the hooks ───────────────────────────────────────────────────────────────

struct LifetimeHooks {
    double dt;
    PyObject* dt_obj;  // `dt` as the float the body subtracted (owned)

    // The step (countdown_walks.h): cw::kLife* or -1.
    int step(const Obj& o) {
        PyObject* obj = o.ptr();
        // A DamageableObject's life time is its record's (objects_native.h).
        bool row = false;
        if (dauntless::combat::ObjectRow* r = objects::damageable_record(obj, &row)) {
            // THE MAIN-THREAD RULE (Task 8 fix round 1): the walk writes the
            // record, so off the main thread it raises before the first
            // write, as SetLifeTime does.
            if (objects::main_only(obj, "SetLifeTime") < 0) return -1;
            r->_life_time -= dt;
            if (row) objects::wrote();
            return r->_life_time > 0.0 ? cw::kLifeKeep : cw::kLifeExpire;
        }
        if (PyErr_Occurred()) return -1;  // a stale handle: nothing written
        // getattr(obj, "_life_time", None): any other object's own attribute.
        PyObject* life = PyObject_GetAttrString(obj, "_life_time");
        if (life == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();
            return cw::kLifeDrop;
        }
        if (life == Py_None) {
            Py_DECREF(life);
            return cw::kLifeDrop;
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

    // THE EXPIRY is C (death_native.h expire; Ruling OVR-1 slice 4b).
    int expire(const Obj& o) { return death::expire(o.ptr()); }
};

// The cascade's fire is C (C runtime phase 2 Task 10:
// subsystem_deliveries.h), no callout.
struct CascadeHooks {
    int fire(const Obj& ship) { return subsystem_deliveries::cascade_fire(ship.ptr()); }
};

struct RockHooks {
    // `rock.GetContainingSet() is None or rock.IsDead()`: 1 / 0 / -1.
    int skip(const Obj& rock) {
        PyObject* s = objects::containing_set_of(rock.ptr());
        if (s == nullptr) return -1;
        const bool setless = s == Py_None;
        Py_DECREF(s);
        if (setless) return 1;
        const dauntless::combat::ObjectRow* r = objects::record_of(rock.ptr());
        if (r == nullptr) {
            PyErr_SetString(PyExc_ValueError, "countdown walks: the rock's record is gone");
            return -1;
        }
        return r->_dead != 0 ? 1 : 0;
    }
    // ship_death.retire is C (death_native.h retire; Ruling OVR-1 slice 4b).
    int retire(const Obj& rock) { return death::retire(rock.ptr()); }
};

}  // namespace

int cascade_schedule(PyObject* ship) {
    // The gate (subsystem_deliveries.h): None and an opted-out ship
    // (SetDestroyBrokenSystems(0)) are ignored.
    const int want = subsystem_deliveries::cascade_wanted(ship);
    if (want <= 0) return want;
    cw::cascade_schedule(cascades(), py::reinterpret_borrow<Obj>(ship), cw::kCascadeDelay, same);
    return 0;
}

void rock_begin(PyObject* rock, double life) {
    cw::rock_begin(rocks(), py::reinterpret_borrow<Obj>(rock), life);
}

bool rock_is_dying(PyObject* rock) {
    return cw::rock_is_dying(rocks(), py::reinterpret_borrow<Obj>(rock), same);
}

int lifetime_register(PyObject* obj) {
    if (obj == Py_None) return 0;
    try {
        cw::lifetime_register(lifetimes(), py::reinterpret_borrow<Obj>(obj), same);
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
    return 0;
}

void install(py::module_& m) {
    m.attr("SUBSYS_CASCADE_DELAY") = py::float_(cw::kCascadeDelay);

    // object_lifetime
    m.def(
        "lifetime_register",
        [](py::object obj) {
            dauntless::host::store_offmain::require_main("lifetime_register");
            if (obj.is_none()) return;
            cw::lifetime_register(lifetimes(), std::move(obj), same);
        },
        py::arg("obj"), "object_lifetime.register(obj): identity dedupe, then append.");
    m.def(
        "lifetime_advance",
        [](py::object dt) {
            dauntless::host::store_offmain::require_main("lifetime_advance");
            const double step = as_float(dt);
            PyObject* dt_obj = PyFloat_FromDouble(step);
            if (dt_obj == nullptr) throw py::error_already_set();
            const Obj held = py::reinterpret_steal<Obj>(dt_obj);
            LifetimeHooks h{step, dt_obj};
            if (cw::lifetime_advance(lifetimes(), h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "object_lifetime.advance(dt): the lifetime walk (countdown_walks.h).");
    m.def(
        "lifetime_reset",
        [] {
            dauntless::host::store_offmain::require_main("lifetime_reset");
            cw::lifetime_reset(lifetimes());
        },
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
        "subsys_cascade_schedule",
        [](py::object ship) {
            dauntless::host::store_offmain::require_main("subsys_cascade_schedule");
            // The gate (subsystem_deliveries.h): None and an opted-out ship
            // (SetDestroyBrokenSystems(0)) are ignored.
            if (cascade_schedule(ship.ptr()) < 0) throw py::error_already_set();
        },
        py::arg("ship"),
        "subsystem_cascade.schedule(ship): the gate (None, IsDestroyBrokenSystems), then "
        "identity dedupe and append with SUBSYS_CASCADE_DELAY.");
    m.def(
        "subsys_cascade_advance",
        [](py::object dt) {
            dauntless::host::store_offmain::require_main("subsys_cascade_advance");
            const double step = as_float(dt);
            CascadeHooks h;
            if (cw::cascade_advance(cascades(), step, h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "subsystem_cascade.advance(dt): the cascade walk.");
    m.def(
        "subsys_cascade_reset",
        [] {
            dauntless::host::store_offmain::require_main("subsys_cascade_reset");
            cw::cascade_reset(cascades());
        },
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
        "rock_death_begin",
        [](py::object rock, py::object life) {
            dauntless::host::store_offmain::require_main("rock_death_begin");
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
            dauntless::host::store_offmain::require_main("rock_death_advance");
            const double step = as_float(dt);
            RockHooks h;
            if (cw::rock_advance(rocks(), step, h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "rocks.death.advance's countdown (after the ghosts).");
    m.def(
        "rock_death_reset",
        [] {
            // The thread first (the VFX ring is a std container): nothing
            // is emptied off the main thread.
            if (rocks::refuse_off_main("rock_death_reset") < 0) throw py::error_already_set();
            cw::rock_reset(rocks());
            rocks::reset_setless_warning();
            rocks::clear_death_vfx();
        },
        "Empty the rock death table, re-arm the C rock death's set-less warning (rocks_native.h "
        "THE ROCK DEATH) and empty THE DEATH VFX RING. Main thread only, checked first.");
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
