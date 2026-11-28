// native/src/host/tick_queues.cc -- see tick_queues.h.
//
// Statement for statement the Python bodies it replaced (their frozen copy
// retired at Stage 8.end; its traces, tests/fixtures/tick_queue_vectors.json,
// are replayed by tests/unit/test_tick_queue_vectors.py):
//   ships.apply_pending_alert_levels    -> drain_alerts
//   ObjectGroup.deliver_changes         -> drain_groups (its per-group body
//                                          is objects_native's C
//                                          group_post_changed, called
//                                          directly: A8c-3, H15)
//   ai.deliver_condition_events         -> drain_conditions
// Each attribute read and call is made where the body made it, through the
// generic C API, so a stub or a patched manager behaves as it did (an
// ordinary attribute call is not a gate: the Appc contract) -- except the
// alert drain's `ship.SetAlertLevel(level)`, an App method native code calls
// as its C function (method_table.h THE RULE; Ruling OVR-1): a subclass's
// override or a patch is seen by Python callers only.
// Released batches are freed last to first, as the Python lists were
// (list_dealloc and list clear walk backwards).
#include "tick_queues.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"
#include "method_table.h"
#include "objects_native.h"  // group_post_changed (the group drain body)
#include "walk_support.h"  // while_handling
#include "gil_guard.h"  // THE DEBUG GIL GUARD (Stage 11+12 Task A1)
#include "store_offmain.h"  // the main-thread test (CPA-53)

#include <deque>
#include <utility>
#include <vector>

namespace dauntless::host::tickq {
namespace {

struct Store {
    std::vector<std::pair<PyObject*, PyObject*>> alerts;  // (ship, level)
    std::vector<PyObject*> groups;                         // first-mark order
    std::deque<PyObject*> conditions;                      // oldest first
    PyObject* log_condition_failure = nullptr;  // ai._log_condition_event_failure
};

// Never destroyed: the references it holds must not be released after the
// interpreter has ended (our design).
Store& store() {
    static Store* s = new Store();
    return *s;
}

PyObject* g_set_alert_level = nullptr;
PyObject* g_event_manager = nullptr;
PyObject* g_app = nullptr;

// Release owned references, last to first, with any raised error kept
// aside meanwhile (a finaliser the release runs must not see it).
template <class Vec, class F>
void release(Vec& batch, F&& each) {
    if (batch.empty()) return;
    PyObject *et = nullptr, *ev = nullptr, *etb = nullptr;
    const bool failed = PyErr_Occurred() != nullptr;
    if (failed) PyErr_Fetch(&et, &ev, &etb);
    for (auto it = batch.rbegin(); it != batch.rend(); ++it) each(*it);
    batch.clear();
    if (failed) PyErr_Restore(et, ev, etb);
}

void release_alerts(std::vector<std::pair<PyObject*, PyObject*>>& batch) {
    // A (ship, level) tuple's dealloc releases level, then ship.
    release(batch, [](std::pair<PyObject*, PyObject*>& e) {
        Py_DECREF(e.second);
        Py_DECREF(e.first);
    });
}

void release_objects(std::vector<PyObject*>& batch) {
    release(batch, [](PyObject* o) { Py_DECREF(o); });
}

void release_one(PyObject* o) {
    PyObject *et = nullptr, *ev = nullptr, *etb = nullptr;
    const bool failed = PyErr_Occurred() != nullptr;
    if (failed) PyErr_Fetch(&et, &ev, &etb);
    Py_DECREF(o);
    if (failed) PyErr_Restore(et, ev, etb);
}

// The raised exception, normalised, its traceback on it (what an `except`
// clause holds). Takes it off the thread.
PyObject* take_exception() {
#if PY_VERSION_HEX >= 0x030C0000
    return PyErr_GetRaisedException();
#else
    PyObject *et, *ev, *etb;
    PyErr_Fetch(&et, &ev, &etb);
    PyErr_NormalizeException(&et, &ev, &etb);
    if (etb != nullptr && ev != nullptr) PyException_SetTraceback(ev, etb);
    Py_XDECREF(et);
    Py_XDECREF(etb);
    return ev;
#endif
}

// while_handling: walk_support.h (the ONE copy of its 3.11-3.14 gate).
using dauntless::host::walk_support::while_handling;

// Q1: `pending = list(_pending_alert_levels); del _pending_alert_levels[:];
// for ship, level in pending: ship.SetAlertLevel(level)`, SetAlertLevel
// being ShipClass's C function (method_table::call_native; an object no App
// class of whose declares it, by attribute). No try: a raise drops the rest
// of the batch and propagates. A level queued while these run waits for the
// next drain. 0, or -1 with the error set.
int drain_alerts() {
    Store& s = store();
    if (s.alerts.empty()) return 0;
    std::vector<std::pair<PyObject*, PyObject*>> batch;
    batch.swap(s.alerts);
    int rc = 0;
    for (auto& [ship, level] : batch) {
        PyObject* r = method_table::call_native(ship, "SetAlertLevel", g_set_alert_level,
                                                &level, 1);
        if (r == nullptr) {
            rc = -1;
            break;
        }
        Py_DECREF(r);
    }
    release_alerts(batch);
    return rc;
}

// Q2: `if not cls._changed: return; groups, cls._changed = cls._changed, [];
// for group in groups: <the per-group body>`, the body being the C
// objects::group_post_changed (objects_native.h; it catches and logs an
// Exception itself), called directly (checkpoint A sweep A8c-3, H15; Ruling
// OVR-1 option A: no installed or patched Python object is called).
// Anything escaping it drops the rest of the batch and propagates; a C++
// exception inside it is the binding's error (cxx_errors.h call_direct).
int drain_groups() {
    Store& s = store();
    if (s.groups.empty()) return 0;
    std::vector<PyObject*> batch;
    batch.swap(s.groups);
    int rc = 0;
    for (PyObject* group : batch) {
        if (cxx_errors::call_direct([&] { return objects::group_post_changed(group); }) < 0) {
            rc = -1;
            break;
        }
    }
    release_objects(batch);
    return rc;
}

// Q3: `import App; while _pending_condition_events: evt =
// _pending_condition_events.pop(0); try: App.g_kEventManager.AddEvent(evt)
// except Exception as _e: <log>(_e)`. Popped one at a time, so an event
// queued meanwhile goes out in this same drain, and a clear stops it.
// Anything not an Exception (or a failing log) propagates; the rest stay
// queued.
int drain_conditions() {
    Store& s = store();
    if (s.conditions.empty()) return 0;
    if (s.log_condition_failure == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "tickq: conditions queued before tickq_install");
        return -1;
    }
    PyObject* app = PyImport_Import(g_app);
    if (app == nullptr) return -1;
    PyObject* log = Py_NewRef(s.log_condition_failure);
    int rc = 0;
    while (!s.conditions.empty()) {
        PyObject* evt = s.conditions.front();  // the queue's reference, now ours
        s.conditions.pop_front();
        PyObject* mgr = PyObject_GetAttr(app, g_event_manager);
        PyObject* r = mgr == nullptr
                          ? nullptr
                          : event_bus::post(mgr, evt);
        Py_XDECREF(mgr);
        if (r == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) {
                release_one(evt);
                rc = -1;
                break;
            }
            PyObject* exc = take_exception();
            PyObject* lr = while_handling(
                exc, [&]() -> PyObject* { return PyObject_CallOneArg(log, exc); });
            release_one(exc);
            if (lr == nullptr) {
                release_one(evt);
                rc = -1;
                break;
            }
            Py_DECREF(lr);
        } else {
            Py_DECREF(r);
        }
        release_one(evt);
    }
    release_one(log);
    release_one(app);
    return rc;
}

enum class Kind { kAlerts, kGroups, kConditions };

int parse_kind(PyObject* arg, Kind* out) {
    if (!PyUnicode_Check(arg)) {
        PyErr_Format(PyExc_TypeError, "tickq kind must be a str, not %.100s",
                     Py_TYPE(arg)->tp_name);
        return -1;
    }
    if (PyUnicode_CompareWithASCIIString(arg, "alerts") == 0) {
        *out = Kind::kAlerts;
    } else if (PyUnicode_CompareWithASCIIString(arg, "groups") == 0) {
        *out = Kind::kGroups;
    } else if (PyUnicode_CompareWithASCIIString(arg, "conditions") == 0) {
        *out = Kind::kConditions;
    } else {
        PyErr_Format(PyExc_ValueError,
                     "tickq kind must be 'alerts', 'groups' or 'conditions', "
                     "not %R", arg);
        return -1;
    }
    return 0;
}

// ── The module functions ─────────────────────────────────────────────────

bool two_args(const char* fn, Py_ssize_t nargs) {
    if (nargs == 2) return true;
    PyErr_Format(PyExc_TypeError, "%s() takes exactly 2 arguments (%zd given)",
                 fn, nargs);
    return false;
}

PyObject* post_alert(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    DAUNTLESS_REQUIRE_GIL("tick_queues post_alert");
    if (!two_args("tickq_post_alert", nargs)) return nullptr;
    store().alerts.emplace_back(Py_NewRef(args[0]), Py_NewRef(args[1]));
    Py_RETURN_NONE;
}

}  // namespace

int post_alert_level(PyObject* ship, PyObject* level) {
    DAUNTLESS_REQUIRE_GIL("tick_queues post_alert_level");
    store().alerts.emplace_back(Py_NewRef(ship), Py_NewRef(level));
    return 0;
}

namespace {

PyObject* post_group_fn(PyObject*, PyObject* group) {
    if (post_group(group) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* post_condition(PyObject*, PyObject* evt) {
    if (post_condition_event(evt) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* drain(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("tick_queues drain");
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the drain takes
    // the queues and runs their deliveries (SDK Python) on the calling
    // thread, so off the main thread it REFUSES (not combat_drain's quiet
    // return: GameLoop.tick, its one caller, is the main thread's).
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "tickq_drain: off the main thread (the main thread)");
        return nullptr;
    }
    if (drain_alerts() < 0 || drain_groups() < 0 || drain_conditions() < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* drain_conditions_fn(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("tick_queues drain_conditions_fn");
    // THE MAIN-THREAD RULE first (slice 1.3): tickq_drain's own rule.
    if (dauntless::host::store_offmain::check_main("tickq_drain_conditions") < 0) return nullptr;
    if (drain_conditions() < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* clear(PyObject*, PyObject* arg) {
    DAUNTLESS_REQUIRE_GIL("tick_queues clear");
    if (dauntless::host::store_offmain::check_main("tickq_clear") < 0) return nullptr;
    Kind kind;
    if (parse_kind(arg, &kind) < 0) return nullptr;
    Store& s = store();
    switch (kind) {
        case Kind::kAlerts: {
            std::vector<std::pair<PyObject*, PyObject*>> old;
            old.swap(s.alerts);
            release_alerts(old);
            break;
        }
        case Kind::kGroups: {
            std::vector<PyObject*> old;
            old.swap(s.groups);
            release_objects(old);
            break;
        }
        case Kind::kConditions: {
            std::vector<PyObject*> old(s.conditions.begin(), s.conditions.end());
            s.conditions.clear();
            release_objects(old);
            break;
        }
    }
    Py_RETURN_NONE;
}

// A new list of `copy`'s objects, `copy` taken from a queue BEFORE any
// Python allocation (the list's own included): a collection that runs a
// finaliser that posts cannot then move what is being walked.
PyObject* list_of(std::vector<PyObject*> copy) {
    for (PyObject* o : copy) Py_INCREF(o);
    PyObject* out = PyList_New(static_cast<Py_ssize_t>(copy.size()));
    if (out == nullptr) {
        release_objects(copy);
        return nullptr;
    }
    Py_ssize_t i = 0;
    for (PyObject* o : copy) PyList_SET_ITEM(out, i++, o);  // reference moves
    return out;
}

PyObject* snapshot(PyObject*, PyObject* arg) {
    DAUNTLESS_REQUIRE_GIL("tick_queues snapshot");
    Kind kind;
    if (parse_kind(arg, &kind) < 0) return nullptr;
    Store& s = store();
    PyObject* out = nullptr;
    switch (kind) {
        case Kind::kAlerts: {
            // The pairs copied (with references) before any Python
            // allocation, as list_of does.
            std::vector<std::pair<PyObject*, PyObject*>> copy(s.alerts);
            for (auto& [ship, level] : copy) {
                Py_INCREF(ship);
                Py_INCREF(level);
            }
            out = PyList_New(static_cast<Py_ssize_t>(copy.size()));
            Py_ssize_t i = 0;
            for (auto& [ship, level] : copy) {
                if (out == nullptr) break;
                PyObject* t = PyTuple_Pack(2, ship, level);
                if (t == nullptr) {
                    Py_CLEAR(out);
                    break;
                }
                PyList_SET_ITEM(out, i++, t);
            }
            release_alerts(copy);
            break;
        }
        case Kind::kGroups:
            out = list_of(std::vector<PyObject*>(s.groups));
            break;
        case Kind::kConditions:
            out = list_of(std::vector<PyObject*>(s.conditions.begin(),
                                                 s.conditions.end()));
            break;
    }
    return out;
}

PyObject* install_fn(PyObject*, PyObject* log) {
    DAUNTLESS_REQUIRE_GIL("tick_queues install_fn");
    if (!PyCallable_Check(log)) {
        PyErr_SetString(PyExc_TypeError, "tickq_install: argument 1 must be callable");
        return nullptr;
    }
    Store& s = store();
    PyObject* old_log = s.log_condition_failure;
    s.log_condition_failure = Py_NewRef(log);
    Py_XDECREF(old_log);
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"tickq_post_alert", cxx_errors::meth<&post_alert>(), METH_FASTCALL,
     "tickq_post_alert(ship, level): queue ship.SetAlertLevel(level) for "
     "the next drain (ShipClass.ProcessEvent, a passed ET_SET_ALERT_LEVEL)."},
    {"tickq_post_group", cxx_errors::meth<&post_group_fn>(), METH_O,
     "tickq_post_group(group): queue the group's ET_OBJECT_GROUP_CHANGED for "
     "the next drain, once per group (identity), in first-mark order."},
    {"tickq_post_condition", cxx_errors::meth<&post_condition>(), METH_O,
     "tickq_post_condition(evt): queue a ConditionEventCreator's event for "
     "the next condition drain (no dedupe)."},
    {"tickq_drain", cxx_errors::meth<&drain>(), METH_NOARGS,
     "tickq_drain(): GameLoop.tick's drain: the alert levels, then the group "
     "changes, then the condition events (spec 8d Q1-Q4). Runs no Python "
     "when all three are empty."},
    {"tickq_drain_conditions", cxx_errors::meth<&drain_conditions_fn>(), METH_NOARGS,
     "tickq_drain_conditions(): the condition events alone "
     "(effect_queue.boundary, Q4)."},
    {"tickq_clear", cxx_errors::meth<&clear>(), METH_O,
     "tickq_clear(kind): drop the queued 'alerts', 'groups' or 'conditions' "
     "(the mission-swap reset sites, Q5)."},
    {"tickq_snapshot", cxx_errors::meth<&snapshot>(), METH_O,
     "tickq_snapshot(kind): a copy of the queued 'alerts' ([(ship, level)]), "
     "'groups' or 'conditions', oldest first (tests)."},
    {"tickq_install", cxx_errors::meth<&install_fn>(), METH_O,
     "tickq_install(log_condition_failure): the Python callout the "
     "condition drain calls (ai._log_condition_event_failure)."},
};

}  // namespace

int drain_condition_events() { return drain_conditions(); }

int post_group(PyObject* group) {
    DAUNTLESS_REQUIRE_GIL("tick_queues post_group");
    std::vector<PyObject*>& groups = store().groups;
    for (PyObject* g : groups)
        if (g == group) return 0;
    groups.push_back(Py_NewRef(group));
    return 0;
}

int install(PyObject* module) {
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {{&g_set_alert_level, "SetAlertLevel"},
                 {&g_event_manager, "g_kEventManager"},
                 {&g_app, "App"}};
    for (auto& n : names) {
        if (*n.slot != nullptr) continue;
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    PyObject* modname = PyModule_GetNameObject(module);
    if (modname == nullptr) return -1;
    for (PyMethodDef& def : kDefs) {
        PyObject* fn = PyCFunction_NewEx(&def, nullptr, modname);
        if (fn == nullptr || PyModule_AddObject(module, def.ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(modname);
            return -1;
        }
    }
    Py_DECREF(modname);
    return 0;
}

}  // namespace dauntless::host::tickq

namespace dauntless::host::tickq {
int post_condition_event(PyObject* evt) {
    DAUNTLESS_REQUIRE_GIL("tick_queues post_condition");
    store().conditions.push_back(Py_NewRef(evt));
    return 0;
}
}  // namespace dauntless::host::tickq
