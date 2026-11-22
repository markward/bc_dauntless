// native/src/host/death_walk.cc -- the ship death walk's bindings
// (death_walk.h): the one table, the callouts, _mark_dead's sequence and the
// lock scan. Built with -ffp-contract=off (DAUNTLESS_HOST_EXACT_FP_SOURCES):
// death_walk_core.h's sums and compares compile here.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "death_walk.h"
#include "method_table.h"
#include "ships_native.h"

#include <Python.h>

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "aitree.h"
#include "app_rows.h"
#include "dauntless/combat/mirror.h"
#include "death_walk_core.h"
#include "native_roster.h"
#include "travel_native.h"
#include "walk_support.h"

namespace py = pybind11;
namespace dw = dauntless::host::deathwalk;
namespace ws = dauntless::host::walk_support;

namespace dauntless::host::death_walk {

namespace {

using Obj = py::object;
using Table = dw::Table<Obj>;
using Entry = dw::Entry<Obj>;
using ws::as_float;
using ws::getattr_or_null;
using ws::present;

// The ONE table (never destroyed: no teardown order; see death_walk.h GC).
Table& table() {
    static Table* t = new Table();
    return *t;
}

enum Callout : int {
    kFireBlast = 0,
    kFireFinal,
    kReleaseTree,
    kBroadcastDestroyed,
    kRemove,
    kLogSwallowed,
    kCallouts,
};

const char* const kCalloutNames[kCallouts] = {
    "fire_blast", "fire_final", "release_tree", "broadcast_destroyed", "remove",
    "log_swallowed"};

ws::Callout* callouts() {
    static ws::Callout* c = new ws::Callout[kCallouts];
    return c;
}

// The callout `k` as its holder answers NOW: a new reference, or nullptr
// with the error set.
PyObject* callout(int k) {
    return ws::lookup(callouts()[k], "death walk", kCalloutNames[k], "death_install");
}

// callout(k)(args...): 0, or -1 with the error set.
template <class... A>
int call(int k, A... args) {
    return ws::call_owned(callout(k), args...);
}

// Interned names, made at install (never freed).
struct Names {
    PyObject* set_dead;
    PyObject* ai;
    PyObject* set_target;
    PyObject* set_target_subsystem;
    PyObject* target;
};
Names g_names{};

PyObject* intern(const char* s) {
    PyObject* o = PyUnicode_InternFromString(s);
    if (o == nullptr) throw py::error_already_set();
    return o;
}

// The pending error under `except Exception as _e: dev_mode.log_swallowed(
// context, _e)` (walk_support.h THE SWALLOW), logged through the
// log_swallowed callout: 0; -1 with the error set (not an Exception, or the
// log raised).
int swallow(const char* context) {
    return ws::swallow_pending(context, [] { return callout(kLogSwallowed); });
}

// A ShipClass's AI root as its C getter answers it (ships_native.h; C
// runtime phase 2 Task 13 fix round 1: never the bridge's owned `_ai`), for
// `present(ship, "_ai")`; an object no App class of whose has GetAI keeps
// the attribute read. 1 / 0 / -1, as present().
int ai_present(PyObject* ship, PyObject* name, PyObject** out) {
    if (dauntless::host::method_table::resolve_fixed(ship, "GetAI") == nullptr)
        return present(ship, name, out);
    PyObject* v = dauntless::host::ships::get_ai(ship, nullptr);
    if (v == nullptr) return -1;
    if (v == Py_None) {
        Py_DECREF(v);
        return 0;
    }
    *out = v;
    return 1;
}

// `ship._ai = None`: a ShipClass's detach (no retirement, no ET_AI_DONE).
int clear_ai_slot(PyObject* ship, PyObject* name) {
    if (dauntless::host::method_table::resolve_fixed(ship, "GetAI") == nullptr)
        return PyObject_SetAttr(ship, name, Py_None);
    return dauntless::host::ships::detach_ai(ship);
}

// `o.<name>(arg)` (an attribute call): 0, or -1 with the error.
int call_method(PyObject* o, PyObject* name, PyObject* arg) {
    PyObject* r = PyObject_CallMethodOneArg(o, name, arg);
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// _mark_dead (death_walk.h): 0, or -1 with the error set.
int mark_dead(PyObject* ship_in) {
    const Obj ship = py::reinterpret_borrow<Obj>(ship_in);  // pinned throughout
    const Names& n = g_names;
    // 1. if hasattr(ship, "SetDead"): ship.SetDead()
    {
        bool missing = false;
        PyObject* fn = getattr_or_null(ship.ptr(), n.set_dead, &missing);
        if (fn == nullptr && !missing) return -1;
        if (fn != nullptr) {
            PyObject* r = PyObject_CallNoArgs(fn);
            Py_DECREF(fn);
            if (r == nullptr) return -1;
            Py_DECREF(r);
        }
    }
    // 2. the AI teardown, when the ship has a tree. `ai` is the deleted
    // body's frame local: held to the end of the sequence (C1 review M1),
    // so a tree whose last reference it is is freed after the warp abort
    // and ET_OBJECT_DESTROYED's handlers, as before.
    PyObject* ai_raw = nullptr;
    const int has_ai = ai_present(ship.ptr(), n.ai, &ai_raw);
    if (has_ai < 0) return -1;
    const Obj ai = has_ai == 1 ? py::reinterpret_steal<Obj>(ai_raw) : Obj();
    if (has_ai == 1) {
        if (dauntless::host::aitree::deactivate_tree(ai.ptr()) < 0 &&
            swallow("deactivate AI tree on death") < 0)
            return -1;
        // ai_teardown.tear_down(ship): the slot read again; its `root`
        // local released when it returned, after its `ship._ai = None`.
        PyObject* root_raw = nullptr;
        const int has_root = ai_present(ship.ptr(), n.ai, &root_raw);
        if (has_root < 0) return -1;
        const Obj root = has_root == 1 ? py::reinterpret_steal<Obj>(root_raw) : Obj();
        if (has_root == 1 && call(kReleaseTree, root.ptr()) < 0) return -1;
        if (clear_ai_slot(ship.ptr(), n.ai) < 0) return -1;
    }
    // 3. any in-system warp dies with the ship (outside the AI branch):
    // travel's C function (C runtime phase 2 Task 15), nothing without a
    // flight.
    try {
        dauntless::host::travel::end_in_system_warp(ship.ptr(), "aborted");
    } catch (py::error_already_set& e) {
        e.restore();
        return -1;
    }
    // 4. ET_OBJECT_DESTROYED.
    return call(kBroadcastDestroyed, ship.ptr());
}  // `ai` released here, as the frame local was at the return

// Whether `other` (handle `h`, -1 row-less) is locked on `dying` (handle
// `dh`, -1 row-less): the Object row's ship_target, or `other._target` (a C
// read of the owned field) when the row cannot name the referent. 1 / 0 /
// -1 with the error.
int locked_on(PyObject* other, std::int64_t h, PyObject* dying, std::int64_t dh) {
    if (h >= 0 && dh >= 0) {
        const dauntless::combat::ObjectRow* row = dauntless::combat::mirror().object(h);
        if (row != nullptr && row->ship_target != -2) return row->ship_target == dh ? 1 : 0;
    }
    // GetTarget's C function for a ShipClass (Task 13 fix round 1), else the
    // attribute.
    PyObject* t = dauntless::host::method_table::resolve_fixed(other, "GetTarget") != nullptr
                      ? dauntless::host::ships::get_target(other, nullptr)
                      : PyObject_GetAttr(other, g_names.target);
    if (t == nullptr) return -1;
    const int is = t == dying ? 1 : 0;
    Py_DECREF(t);
    return is;
}

// The scan's body: 0, or -1 with the error (the caller swallows).
int scan_locks(PyObject* dying) {
    std::int64_t dh = -1;
    if (dmg_fast_handle(dying, dauntless::combat::Kind::Object, &dh) != 1) dh = -1;
    native_roster::Ships roster;
    for (;;) {
        std::int64_t h = -1;
        PyObject* o = roster.next(&h);
        if (o == nullptr) return PyErr_Occurred() ? -1 : 0;
        const Obj other = py::reinterpret_steal<Obj>(o);
        if (o == dying) continue;
        const int m = locked_on(o, h, dying, dh);
        if (m < 0) return -1;
        if (m == 0) continue;
        if (call_method(o, g_names.set_target, Py_None) < 0) return -1;
        if (call_method(o, g_names.set_target_subsystem, Py_None) < 0) return -1;
    }
}

int clear_locks(PyObject* dying_in) {
    const Obj dying = py::reinterpret_borrow<Obj>(dying_in);
    if (scan_locks(dying.ptr()) == 0) return 0;
    return swallow("clear target locks on dying ship");
}

struct Hooks {
    int fire_blast(const Entry& e, bool sound_ok, const Obj& rand) {
        return call(kFireBlast, e.ship.ptr(), sound_ok ? Py_True : Py_False,
                    rand ? rand.ptr() : Py_None);
    }
    int fire_final(const Entry& e) { return call(kFireFinal, e.ship.ptr()); }
    int mark_dead(const Obj& ship) { return death_walk::mark_dead(ship.ptr()); }
    int clear_locks(const Obj& ship) { return death_walk::clear_locks(ship.ptr()); }
    int remove(const Obj& ship) { return call(kRemove, ship.ptr()); }
    int ship_equal(const Obj& a, const Obj& b) {
        return PyObject_RichCompareBool(a.ptr(), b.ptr(), Py_EQ);
    }
    int not_in_list() {
        PyErr_SetString(PyExc_ValueError, "list.remove(x): x not in list");
        return -1;
    }
};

const char* phase_name(dw::Phase p) { return p == dw::Phase::Hulk ? "hulk" : "throes"; }

py::dict cascade_dict(const dw::Cascade<Obj>& c) {
    py::list blasts;
    for (double t : c.blasts) blasts.append(py::float_(t));
    py::dict d;
    d["duration"] = py::float_(c.duration);
    d["elapsed"] = py::float_(c.elapsed);
    d["blasts"] = blasts;
    d["next_index"] = py::int_(static_cast<py::ssize_t>(c.next_index));
    d["last_sound_at"] = c.sound_set ? Obj(py::float_(c.last_sound_at)) : Obj(py::none());
    d["final_fired"] = py::bool_(c.final_fired);
    d["rand"] = c.rand ? c.rand : Obj(py::none());
    return d;
}

}  // namespace

int begin_entry(PyObject* ship, double duration, std::vector<double> blasts, PyObject* rand) {
    dw::begin(table(), py::reinterpret_borrow<Obj>(ship), duration, std::move(blasts),
              py::reinterpret_borrow<Obj>(rand));
    return 0;
}

int mark_dead_ship(PyObject* ship) { return mark_dead(ship); }
int clear_ship_locks(PyObject* ship) { return clear_locks(ship); }

void install(py::module_& m) {
    g_names = Names{intern("SetDead"),
                    intern("_ai"),
                    intern("SetTarget"),
                    intern("SetTargetSubsystem"),
                    intern("_target")};
    m.attr("DEATH_MAX_HULKS") = py::int_(dw::kMaxHulks);
    m.attr("DEATH_SOUND_MIN_GAP") = py::float_(dw::kSoundMinGap);
    m.attr("DEATH_FINAL_BARRAGE_LEAD") = py::float_(dw::kFinalBarrageLead);

    m.def(
        "death_install",
        [](py::tuple fire_blast, py::tuple fire_final, py::tuple release_tree,
           py::tuple broadcast_destroyed, py::tuple remove, py::tuple log_swallowed) {
            const py::tuple in[kCallouts] = {fire_blast,          fire_final, release_tree,
                                             broadcast_destroyed, remove,     log_swallowed};
            ws::Callout next[kCallouts];
            for (int k = 0; k < kCallouts; ++k)
                next[k] = ws::parse_callout(in[k], std::string("death_install: ") +
                                                       kCalloutNames[k] +
                                                       " must be a (holder, name) pair");
            // All six in place before any old pair is released (`next`
            // holds them to the end of the call).
            for (int k = 0; k < kCallouts; ++k) std::swap(callouts()[k], next[k]);
        },
        "Install the death walk's callouts: six (holder, name) pairs, each "
        "looked up at every call (death_walk.h).");
    m.def(
        "death_begin",
        [](py::object ship, py::object duration, py::iterable blasts, py::object rand) {
            const double d = as_float(duration);
            std::vector<double> times;
            for (py::handle t : blasts) times.push_back(as_float(t));
            dw::begin(table(), std::move(ship), d, std::move(times), std::move(rand));
        },
        py::arg("ship"), py::arg("duration"), py::arg("blasts"), py::arg("rand"),
        "A ship's death begins: throes for `duration` s with the cascade's "
        "plan `blasts` (ship_death.begin's entry).");
    m.def(
        "death_advance",
        [](py::object dt) {
            const double step = as_float(dt);
            Hooks h;
            if (dw::advance(table(), step, h) < 0) throw py::error_already_set();
        },
        py::arg("dt"), "ship_death.advance(dt): the death walk (death_walk_core.h).");
    m.def(
        "death_forget",
        [](py::object ship) {
            dw::forget(table(), ship, [](const Obj& a, const Obj& b) { return a.is(b); });
        },
        py::arg("ship"), "ship_death.forget(ship): drop every entry of `ship`.");
    m.def(
        "death_reset", [] { dw::reset(table()); }, "Empty the death table.");
    m.def(
        "death_entries",
        [] {
            py::list out;
            // A copy of the entry list: building a float cannot run Python,
            // but the walk's rule (no reference into the table across
            // anything) is kept here too.
            const std::vector<dw::EntryPtr<Obj>> live = table().live;
            for (const auto& e : live) {
                // The entry's fields and its cascade pointer copied before
                // any Python allocation (C1 review N1): a finaliser an
                // allocation runs may advance the table, and no raw
                // reference into an entry is held across one.
                const Obj ship = e->ship;
                const dw::Phase phase = e->phase;
                const double time_left = e->time_left;
                const std::shared_ptr<dw::Cascade<Obj>> c = e->cascade;
                py::dict d;
                d["ship"] = ship;
                d["phase"] = py::str(phase_name(phase));
                d["time_left"] = py::float_(time_left);
                d["cascade"] = c ? Obj(cascade_dict(*c)) : Obj(py::none());
                out.append(d);
            }
            return out;
        },
        "The death table, read back: a list of fresh dicts (death_walk.h).");
    m.def(
        "death_is_targetable_wreck",
        [](py::handle obj) {
            for (const auto& e : table().live)
                if (e->ship.is(obj) && e->phase != dw::Phase::Hulk) return true;
            return false;
        },
        py::arg("obj"), "True while `obj` is dying (an entry not yet a hulk).");
    m.def(
        "death_mark_dead",
        [](py::object ship) {
            if (mark_dead(ship.ptr()) < 0) throw py::error_already_set();
        },
        py::arg("ship"), "ship_death._mark_dead(ship): _mark_dead's sequence.");
    m.def(
        "death_clear_locks",
        [](py::object ship) {
            if (clear_locks(ship.ptr()) < 0) throw py::error_already_set();
        },
        py::arg("ship"), "ship_death._clear_target_locks(ship): the lock scan.");
    m.def(
        "_test_death_clear_last_sound",
        [] {
            for (const auto& e : table().live)
                if (e->cascade) e->cascade->sound_set = false;
        },
        "TEST-ONLY: every cascade's last_sound_at back to None.");
}

}  // namespace dauntless::host::death_walk
