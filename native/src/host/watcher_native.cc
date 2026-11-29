// native/src/host/watcher_native.cc -- see watcher_native.h.
#include "watcher_native.h"

#include "callout.h"
#include "combat_effect_queue.h"
#include "cxx_errors.h"
#include "effect_drain.h"
#include "method_table.h"
#include "refusals.h"
#include "store_offmain.h"
#include "subsystems_native.h"

#include <cmath>
#include <cstring>
#include <new>
#include <utility>
#include <vector>

namespace dauntless::host::watcher {
int guard(PyObject* w, const char* what);  // below (outside the unnamed namespace)
namespace {

namespace sh = subsystems::shared;

struct Check {
    std::int64_t id;
    double threshold;
    std::int64_t direction;
    PyObject* event;  // strong
};

struct Watcher {
    PyObject_HEAD
    double value;
    bool has_value;
    std::vector<Check>* checks;  // owned; never nullptr after tp_new
    std::int64_t next_id;
    PyObject* event_manager;  // strong, or nullptr (None)
    PyObject* owner;          // the constructor's / weapon_init's, strong or nullptr
    PyObject* cond_owner;     // kind 1's adopter, strong or nullptr
    long cond_which;
    PyObject* watch_owner;    // kind 2's adopter, strong or nullptr
    long watch_index;
    bool inited;              // an __init__ ran (a re-init is a write)
};

PyTypeObject g_type = {PyVarObject_HEAD_INIT(nullptr, 0)};
PyObject* g_fire_observer = nullptr;  // TEST ONLY (strong)
PyObject* g_class = nullptr;          // FloatRangeWatcher (strong, at first use)

Watcher* W(PyObject* o) { return reinterpret_cast<Watcher*>(o); }

// A strong reference released at scope end.
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p); }
    PyObject* get() const { return p; }
    explicit operator bool() const { return p != nullptr; }
    void reset(PyObject* o) {
        PyObject* old = p;
        p = o;
        Py_XDECREF(old);
    }
};

// A copy of the checks, each event held, released at scope end (CPA-66:
// what a walk or a read uses across Python, never the live vector).
struct Snapshot {
    std::vector<Check> checks;
    Snapshot() = default;
    Snapshot(const Snapshot&) = delete;
    Snapshot& operator=(const Snapshot&) = delete;
    ~Snapshot() {
        for (Check& c : checks) Py_XDECREF(c.event);
    }
    // 0, or -1 (MemoryError) with nothing held.
    int take(PyObject* w) {
        try {
            checks = *W(w)->checks;
        } catch (const std::bad_alloc&) {
            checks.clear();
            PyErr_NoMemory();
            return -1;
        }
        for (Check& c : checks) Py_XINCREF(c.event);
        return 0;
    }
};

// Drop every check (its events released after the vector is empty: a
// finaliser that writes this watcher sees no half-cleared vector).
void clear_checks(Watcher* s) {
    if (s->checks == nullptr) return;
    std::vector<Check> gone;
    gone.swap(*s->checks);
    for (Check& c : gone) Py_XDECREF(c.event);
}

// `*slot = v` (a new reference, or nullptr for None), the old one released
// last.
void set_ref(PyObject** slot, PyObject* v) {
    PyObject* old = *slot;
    *slot = v == nullptr || v == Py_None ? nullptr : Py_NewRef(v);
    Py_XDECREF(old);
}

PyObject* none_or(PyObject* o) { return Py_NewRef(o != nullptr ? o : Py_None); }

int not_main(const char* what) {
    PyErr_Format(PyExc_RuntimeError,
                 "FloatRangeWatcher.%s: a watcher is written on the main thread only "
                 "(the main thread); nothing was written",
                 what);
    return -1;
}

// THE MAIN-THREAD RULE for a door that takes no watcher first (the raw
// writes): 0, or -1 with not_main's error (or the test's).
int only_main(const char* what) {
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    return on == 1 ? 0 : not_main(what);
}

// `direction == <the class's constant>`: 1 / 0 / -1 (int == int exactly;
// any other constant compared as Python compares it).
int direction_is(std::int64_t direction, PyObject* constant) {
    if (PyLong_CheckExact(constant)) {
        int overflow = 0;
        const long long c = PyLong_AsLongLongAndOverflow(constant, &overflow);
        if (c == -1 && PyErr_Occurred()) return -1;
        return overflow == 0 && c == direction ? 1 : 0;
    }
    Ref d(PyLong_FromLongLong(direction));
    return d ? PyObject_RichCompareBool(d.get(), constant, Py_EQ) : -1;
}

// The class's constant `name` (FRW_BELOW / FRW_ABOVE), NEW, read now.
PyObject* class_constant(const char* name) {
    PyObject* cls = python_class();
    return cls != nullptr ? PyObject_GetAttrString(cls, name) : nullptr;
}

// `self._value = v` (the deleted descriptor's __set__): an adopted
// watcher's record when it takes it (its own copy dropped), else its own.
int write_value(PyObject* w, double v) {
    const int took = subsystems::watcher_record_write(w, v);
    if (took < 0) return -1;
    if (took == 0) {
        W(w)->value = v;
        W(w)->has_value = true;
    }
    return 0;
}

// `self._value` (the deleted descriptor's __get__): its own value, else an
// adopted watcher's record's; AttributeError "_value" for neither. 0, -1.
int read_value(PyObject* w, double* out) {
    if (W(w)->has_value) {
        *out = W(w)->value;
        return 0;
    }
    const int got = subsystems::watcher_record_value(w, out);
    if (got < 0) return -1;
    if (got == 0) {
        PyErr_SetString(PyExc_AttributeError, "_value");
        return -1;
    }
    return 0;
}

// `_fire(pEvent, value)`: stamp, then post through the manager.
int fire(PyObject* w, PyObject* event, double value) {
    {
        // pEvent.SetFloat(value): an attribute call (TGFloatEvent's SetFloat
        // is Python; a test double's is its own).
        Ref v(PyFloat_FromDouble(value));
        if (!v) return -1;
        Ref r(PyObject_CallMethod(event, "SetFloat", "O", v.get()));
        if (!r) return -1;
    }
    // mgr = self._resolve_manager(): read after the stamp (the struct's
    // member, re-read: the stamp ran Python).
    Ref mgr(Py_XNewRef(W(w)->event_manager));
    if (!mgr) {
        PyObject* g = callout::mod_attr("App", "g_kEventManager");
        if (g == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
            PyErr_Clear();  // `except Exception: return None`
        }
        mgr.reset(g);
    }
    if (!mgr || mgr.get() == Py_None) return 0;
    // mgr.AddEvent(pEvent) as native code posts: the C AddEvent of the App
    // class declaring it. CPA-80 (T20 slice 20-Z2): no stand-in arm, a
    // manager no App class declares it on is refused, never asked.
    const method_table::Entry* e = method_table::resolve_fixed(mgr.get(), "AddEvent");
    if (e == nullptr) {
        PyErr_Format(PyExc_TypeError,
                     "FloatRangeWatcher: %.100s is no App event manager (no App class on its "
                     "MRO declares AddEvent); nothing was posted",
                     Py_TYPE(mgr.get())->tp_name);
        return -1;
    }
    Ref r(method_table::call_fixed(*e, mgr.get(), &event, 1));
    return r ? 0 : -1;
}

// The walk (the deleted _fire_crossed / _crossed / _fire).
int fire_body(PyObject* w, double old_v, double new_v) {
    Snapshot snap;
    if (snap.take(w) < 0) return -1;
    for (const Check& c : snap.checks) {
        const double t = c.threshold;
        const bool downward = old_v >= t && t > new_v;
        const bool upward = old_v < t && t <= new_v;
        Ref below(class_constant("FRW_BELOW"));
        if (!below) return -1;
        const int b = direction_is(c.direction, below.get());
        if (b < 0) return -1;
        bool hit;
        if (b == 1) {
            hit = downward;
        } else {
            Ref above(class_constant("FRW_ABOVE"));
            if (!above) return -1;
            const int a = direction_is(c.direction, above.get());
            if (a < 0) return -1;
            hit = a == 1 ? upward : (downward || upward);
        }
        if (hit && fire(w, c.event, new_v) < 0) return -1;
    }
    return 0;
}

// The observer's body(): the walk of the (watcher, old, new) it is bound
// to.
PyObject* observed_body(PyObject* bound, PyObject*) {
    PyObject* w = PyTuple_GET_ITEM(bound, 0);
    const double o = PyFloat_AS_DOUBLE(PyTuple_GET_ITEM(bound, 1));
    const double n = PyFloat_AS_DOUBLE(PyTuple_GET_ITEM(bound, 2));
    if (fire_body(w, o, n) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_body_def = {"fire_crossed_body", cxx_errors::meth<&observed_body>(),
                          METH_NOARGS,
                          "The watcher's crossing walk (the fire observer's fourth argument)."};

// The index of the check whose id is `key` as dict.pop(key) finds it
// (hash first: an unhashable key raises TypeError; then int equality), or
// -1 for none; -2 with an error.
Py_ssize_t find_check(PyObject* w, PyObject* key) {
    std::vector<Check>& v = *W(w)->checks;
    if (PyLong_CheckExact(key)) {
        int overflow = 0;
        const long long k = PyLong_AsLongLongAndOverflow(key, &overflow);
        if (k == -1 && PyErr_Occurred()) return -2;
        if (overflow != 0) return -1;
        for (std::size_t i = 0; i < v.size(); ++i)
            if (v[i].id == k) return static_cast<Py_ssize_t>(i);
        return -1;
    }
    const Py_hash_t h = PyObject_Hash(key);
    if (h == -1 && PyErr_Occurred()) return -2;
    // The ids first: an equality test may run Python that changes them.
    std::vector<std::int64_t> ids;
    try {
        ids.reserve(v.size());
        for (const Check& c : v) ids.push_back(c.id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -2;
    }
    std::int64_t found = 0;
    bool any = false;
    for (std::int64_t id : ids) {
        Ref k(PyLong_FromLongLong(id));
        if (!k) return -2;
        const Py_hash_t kh = PyObject_Hash(k.get());
        if (kh == -1 && PyErr_Occurred()) return -2;
        if (kh != h) continue;
        const int eq = PyObject_RichCompareBool(k.get(), key, Py_EQ);
        if (eq < 0) return -2;
        if (eq == 1) {
            found = id;
            any = true;
            break;
        }
    }
    if (!any) return -1;
    std::vector<Check>& now = *W(w)->checks;
    for (std::size_t i = 0; i < now.size(); ++i)
        if (now[i].id == found) return static_cast<Py_ssize_t>(i);
    return -1;
}

// ── The type ────────────────────────────────────────────────────────────────

PyObject* frw_new(PyTypeObject* t, PyObject*, PyObject*) {
    // object.__new__ with no arguments, as NativeBase's (native_base.cc
    // nb_new): it initialises a managed-dict subclass's inline values.
    static PyObject* no_args = PyTuple_New(0);
    if (no_args == nullptr) return nullptr;
    PyObject* o = PyBaseObject_Type.tp_new(t, no_args, nullptr);
    if (o == nullptr) return nullptr;
    Watcher* s = W(o);
    s->value = 0.0;
    s->has_value = false;
    s->next_id = 1;
    s->event_manager = s->owner = s->cond_owner = s->watch_owner = nullptr;
    s->cond_which = 0;
    s->watch_index = -1;
    s->inited = false;
    s->checks = new (std::nothrow) std::vector<Check>();
    if (s->checks == nullptr) {
        Py_DECREF(o);
        return PyErr_NoMemory();
    }
    return o;
}

// __init__(initial_value=0.0, event_manager=None, owner=None), the deleted
// body in order: the owner, the value (float(); through the value write),
// the checks emptied, the id counter, the manager.
int frw_init(PyObject* self, PyObject* args, PyObject* kwargs) {
    // A RE-init rewrites a live watcher: THE MAIN-THREAD RULE first,
    // nothing written (T20 slice 20-Xa; 20-W review X m1). A first init
    // writes only the new object, on any thread.
    if (W(self)->inited && guard(self, "__init__") < 0) return -1;
    static const char* kw[] = {"initial_value", "event_manager", "owner", nullptr};
    PyObject* initial = nullptr;
    PyObject* manager = Py_None;
    PyObject* owner = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|OOO:FloatRangeWatcher",
                                     const_cast<char**>(kw), &initial, &manager, &owner))
        return -1;
    Watcher* s = W(self);
    if (owner != Py_None) set_ref(&s->owner, owner);
    double v = 0.0;
    if (initial != nullptr) {
        Ref f(PyNumber_Float(initial));
        if (!f) return -1;
        v = PyFloat_AS_DOUBLE(f.get());
    }
    if (write_value(self, v) < 0) return -1;
    clear_checks(s);
    s->next_id = 1;
    set_ref(&s->event_manager, manager);
    s->inited = true;
    return 0;
}

int frw_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    Watcher* s = W(o);
    Py_VISIT(s->event_manager);
    Py_VISIT(s->owner);
    Py_VISIT(s->cond_owner);
    Py_VISIT(s->watch_owner);
    if (s->checks != nullptr)
        for (const Check& c : *s->checks) Py_VISIT(c.event);
    return 0;
}

int frw_clear(PyObject* o) {
    Watcher* s = W(o);
    clear_checks(s);
    Py_CLEAR(s->event_manager);
    Py_CLEAR(s->owner);
    Py_CLEAR(s->cond_owner);
    Py_CLEAR(s->watch_owner);
    return 0;
}

void frw_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    frw_clear(o);
    Watcher* s = W(o);
    delete s->checks;
    s->checks = nullptr;
    Py_TYPE(o)->tp_free(o);
}

bool ready_type() {
    static bool ready = false;
    if (ready) return true;
    g_type.tp_name = "_dauntless_host.FloatRangeWatcherBase";
    g_type.tp_basicsize = sizeof(Watcher);
    g_type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC;
    g_type.tp_doc =
        "FloatRangeWatcher's native part (watcher_native.h): its value, its "
        "checks, its event manager, its owner and its adoption.";
    g_type.tp_new = cxx_errors::guarded<&frw_new>;
    g_type.tp_init = cxx_errors::guarded<&frw_init>;
    g_type.tp_dealloc = cxx_errors::guarded<&frw_dealloc>;
    g_type.tp_traverse = cxx_errors::nothrow<&frw_traverse>;
    g_type.tp_clear = cxx_errors::guarded<&frw_clear>;
    if (PyType_Ready(&g_type) < 0) return false;
    ready = true;
    return true;
}

// ── The TEST-ONLY functions ────────────────────────────────────────────────

int need_watcher(PyObject* o, const char* what) {
    if (is_watcher(o)) return 0;
    PyErr_Format(PyExc_TypeError, "%s: %.200s is no FloatRangeWatcher", what, Py_TYPE(o)->tp_name);
    return -1;
}

// watcher_members(w): the struct, copied before the first allocation.
PyObject* py_members(PyObject*, PyObject* w) {
    if (need_watcher(w, "watcher_members") < 0) return nullptr;
    const Watcher* s = W(w);
    const double value = s->value;
    const bool has_value = s->has_value;
    const std::int64_t next_id = s->next_id;
    const long which = s->cond_which, index = s->watch_index;
    Ref manager(Py_XNewRef(s->event_manager)), owner(Py_XNewRef(s->owner)),
        cond(Py_XNewRef(s->cond_owner)), watch(Py_XNewRef(s->watch_owner));
    Snapshot snap;
    if (snap.take(w) < 0) return nullptr;
    // Nothing below reads the struct.
    Ref checks(PyDict_New());
    if (!checks) return nullptr;
    for (const Check& c : snap.checks) {
        Ref k(PyLong_FromLongLong(c.id));
        Ref t(k ? Py_BuildValue("(dLO)", c.threshold, static_cast<long long>(c.direction),
                                c.event != nullptr ? c.event : Py_None)
                : nullptr);
        if (!t || PyDict_SetItem(checks.get(), k.get(), t.get()) < 0) return nullptr;
    }
    Ref out(PyDict_New());
    if (!out) return nullptr;
    auto put = [&](const char* key, PyObject* v) -> bool {
        Ref held(v);
        return held && PyDict_SetItemString(out.get(), key, held.get()) == 0;
    };
    if (!put("value", has_value ? PyFloat_FromDouble(value) : Py_NewRef(Py_None)) ||
        !put("has_value", PyBool_FromLong(has_value)) ||
        !put("checks", Py_NewRef(checks.get())) ||
        !put("next_id", PyLong_FromLongLong(next_id)) ||
        !put("event_manager", none_or(manager.get())) || !put("owner", none_or(owner.get())) ||
        !put("cond_owner", none_or(cond.get())) ||
        !put("cond_which", cond ? PyLong_FromLong(which) : Py_NewRef(Py_None)) ||
        !put("watch_owner", none_or(watch.get())) ||
        !put("watch_index", watch ? PyLong_FromLong(index) : Py_NewRef(Py_None)))
        return nullptr;
    return Py_NewRef(out.get());
}

// A number the struct's double holds (float() of a real number; never a
// str or bytes): 0, or -1 (the counted refusal).
int member_double(const char* name, PyObject* v, double* out) {
    if (PyUnicode_Check(v) || PyBytes_Check(v) || PyByteArray_Check(v) ||
        !(PyFloat_Check(v) || PyLong_Check(v) || PyNumber_Check(v)))
        return refusals::cannot_hold(name, v, "needs a number");
    Ref f(PyNumber_Float(v));
    if (!f) {
        if (!PyErr_ExceptionMatches(PyExc_TypeError) &&
            !PyErr_ExceptionMatches(PyExc_ValueError))
            return -1;
        PyErr_Clear();
        return refusals::cannot_hold(name, v, "needs a number");
    }
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// An int the int64 counter holds (an int or a bool): 0, or -1 (counted).
int member_int64(const char* name, PyObject* v, std::int64_t* out) {
    if (!PyLong_Check(v)) return refusals::cannot_hold(name, v, "needs an int");
    int overflow = 0;
    const long long x = PyLong_AsLongLongAndOverflow(v, &overflow);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (overflow != 0) return refusals::cannot_hold(name, v, "does not fit the int64 counter");
    *out = x;
    return 0;
}

// watcher_set_members(w, **members): the raw writes, THE MAIN-THREAD RULE
// first, each validated (a refusal counted), no side effect.
PyObject* py_set_members(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    // First: before the arity check and the watcher's type test (slice 1.3).
    if (only_main("watcher_set_members") < 0) return nullptr;
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "watcher_set_members(w, **members)");
        return nullptr;
    }
    PyObject* w = args[0];
    if (need_watcher(w, "watcher_set_members") < 0) return nullptr;
    const Py_ssize_t nk = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nk; ++k) {
        const char* name = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        if (name == nullptr) return nullptr;
        PyObject* v = args[nargs + k];
        Watcher* s = W(w);
        if (std::strcmp(name, "value") == 0) {
            double d;
            if (member_double(name, v, &d) < 0) return nullptr;
            s = W(w);
            s->value = d;
            s->has_value = true;
        } else if (std::strcmp(name, "has_value") == 0) {
            const int t = PyObject_IsTrue(v);
            if (t < 0) return nullptr;
            W(w)->has_value = t == 1;
        } else if (std::strcmp(name, "next_id") == 0) {
            std::int64_t i;
            if (member_int64(name, v, &i) < 0) return nullptr;
            W(w)->next_id = i;
        } else if (std::strcmp(name, "event_manager") == 0) {
            set_ref(&s->event_manager, v);
        } else if (std::strcmp(name, "owner") == 0) {
            set_ref(&s->owner, v);
        } else if (std::strcmp(name, "checks") == 0) {
            PyErr_SetString(PyExc_TypeError,
                            "watcher_set_members: checks are written by AddRangeCheck / "
                            "RemoveRangeCheck only");
            return nullptr;
        } else if (std::strcmp(name, "cond_owner") == 0 || std::strcmp(name, "cond_which") == 0 ||
                   std::strcmp(name, "watch_owner") == 0 ||
                   std::strcmp(name, "watch_index") == 0) {
            PyErr_Format(PyExc_TypeError,
                         "watcher_set_members: %s: a watcher is adopted by C only", name);
            return nullptr;
        } else {
            PyErr_Format(PyExc_TypeError, "watcher_set_members: no member %s", name);
            return nullptr;
        }
    }
    Py_RETURN_NONE;
}

// watcher_set_fire_observer(fn_or_None).
PyObject* py_set_fire_observer(PyObject*, PyObject* fn) {
    if (fn != Py_None && !PyCallable_Check(fn)) {
        PyErr_SetString(PyExc_TypeError, "watcher_set_fire_observer(fn_or_None)");
        return nullptr;
    }
    PyObject* old = g_fire_observer;
    g_fire_observer = fn == Py_None ? nullptr : Py_NewRef(fn);
    Py_XDECREF(old);
    Py_RETURN_NONE;
}

PyMethodDef g_defs[] = {
    {"watcher_members", cxx_errors::meth<&py_members>(), METH_O,
     "TEST ONLY (tests/helpers/watcher_members.py): a FloatRangeWatcher's struct as a fresh "
     "dict: value (None: none of its own), has_value, checks {id: (threshold, direction, "
     "event)}, next_id, event_manager, owner, cond_owner, cond_which, watch_owner, "
     "watch_index."},
    {"watcher_set_members", cxx_errors::meth<&py_set_members>(),
     METH_FASTCALL | METH_KEYWORDS,
     "TEST ONLY: watcher_set_members(w, **members): raw writes of value, has_value, next_id, "
     "event_manager, owner (main thread first; a value the struct cannot hold refused and "
     "counted; no side effect). checks and the adoption are refused."},
    {"watcher_set_fire_observer", cxx_errors::meth<&py_set_fire_observer>(), METH_O,
     "TEST ONLY: watcher_set_fire_observer(fn_or_None): every crossing walk handed to "
     "fn(watcher, old, new, body) in place of its body (fn may call body())."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

// ── The API ─────────────────────────────────────────────────────────────────

bool is_watcher(PyObject* o) { return PyObject_TypeCheck(o, &g_type); }

PyObject* python_class() {
    if (g_class == nullptr)
        g_class = callout::mod_attr("engine.appc.float_range_watcher", "FloatRangeWatcher");
    return g_class;
}

PyObject* make(double initial) {
    PyObject* cls = python_class();
    if (cls == nullptr) return nullptr;
    Ref v(PyFloat_FromDouble(initial));
    return v ? PyObject_CallOneArg(cls, v.get()) : nullptr;
}

int adopted_of(PyObject* w, PyObject** owner, long* slot) {
    const Watcher* s = W(w);
    if (s->cond_owner != nullptr) {
        *owner = s->cond_owner;
        *slot = s->cond_which;
        return 1;
    }
    if (s->watch_owner != nullptr) {
        *owner = s->watch_owner;
        *slot = s->watch_index;
        return 2;
    }
    if (s->owner != nullptr) {
        PyObject* nm = callout::name("_charge_watcher");
        if (nm == nullptr) return -1;
        PyObject* held = sh::slot_get(s->owner, nm);
        if (held == nullptr && PyErr_Occurred()) return -1;
        if (held == w) {
            *owner = s->owner;
            *slot = 0;
            return 3;
        }
    }
    return 0;
}

int adopt(PyObject* w, PyObject* owner, int kind, long slot) {
    Watcher* s = W(w);
    if (kind == 1) {
        set_ref(&s->cond_owner, owner);
        s->cond_which = slot;
    } else {
        set_ref(&s->watch_owner, owner);
        s->watch_index = slot;
    }
    return 0;
}

int set_owner(PyObject* w, PyObject* owner) {
    set_ref(&W(w)->owner, owner);
    return 0;
}

void owned_fields(PyObject* w, PyObject** kind2_owner, long* index, bool* other) {
    const Watcher* s = W(w);
    *kind2_owner = s->watch_owner;
    *index = s->watch_index;
    *other = s->cond_owner != nullptr || s->owner != nullptr;
}

int own_value(PyObject* w, double* out) {
    if (!W(w)->has_value) return 0;
    *out = W(w)->value;
    return 1;
}

void drop_own_value(PyObject* w) { W(w)->has_value = false; }

std::int64_t check_count(PyObject* w) {
    return static_cast<std::int64_t>(W(w)->checks->size());
}

int encode_checks(PyObject* w, double* count, std::vector<double>* out) {
    std::vector<std::pair<double, std::int64_t>> snap;
    try {
        for (const Check& c : *W(w)->checks) snap.emplace_back(c.threshold, c.direction);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
    *count = static_cast<double>(snap.size());
    if (out == nullptr) return 0;
    Ref below(class_constant("FRW_BELOW"));
    Ref above(below ? class_constant("FRW_ABOVE") : nullptr);
    if (!above) return -1;
    try {
        out->push_back(*count);
        for (const auto& [t, d] : snap) {
            const int b = direction_is(d, below.get());
            const int a = b == 1 ? 0 : direction_is(d, above.get());
            if (b < 0 || a < 0) return -1;
            out->push_back(t);
            out->push_back(b == 1 ? 2.0 : a == 1 ? 1.0 : 3.0);
        }
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
    return 0;
}

int guard(PyObject* w, const char* what) {
    PyObject* owner = nullptr;
    long slot = 0;
    const int k = adopted_of(w, &owner, &slot);
    if (k < 0) return -1;
    if (k > 0) {
        Ref held(Py_NewRef(owner));  // the thread check may run Python
        return sh::main_only(held.get(), "FloatRangeWatcher (a subsystem's watcher)");
    }
    const int on = store_offmain::on_main_thread();
    if (on < 0) return -1;
    return on == 1 ? 0 : not_main(what);
}

int update(PyObject* w, double new_value) {
    Ref owner(Py_XNewRef(W(w)->owner));  // `owner = self._owner`
    if (W(w)->checks->empty()) return write_value(w, new_value);
    double old_value;
    if (read_value(w, &old_value) < 0) return -1;
    if (owner && effect_drain::deferring()) {
        if (write_value(w, new_value) < 0) return -1;
        // effect_queue.post(WATCH, self, old_value, new_value)
        PyObject* o = PyFloat_FromDouble(old_value);
        PyObject* n = o != nullptr ? PyFloat_FromDouble(new_value) : nullptr;
        if (n == nullptr) {
            Py_XDECREF(o);
            return -1;
        }
        void* ops[3] = {Py_NewRef(w), o, n};
        try {
            effect_queue().append_objects(EffectKind::WATCH, std::span<void* const>(ops, 3));
        } catch (...) {
            // Not appended: the references are still ours.
            for (void* p : ops) Py_DECREF(static_cast<PyObject*>(p));
            cxx_errors::set_from_current();
            return -1;
        }
        return 0;
    }
    if (fire_crossed(w, old_value, new_value) < 0) return -1;
    return write_value(w, new_value);
}

int native_update(PyObject* w, double v, const char* what) {
    if (!is_watcher(w)) {
        PyErr_Format(PyExc_TypeError, "%s: %.200s is no FloatRangeWatcher", what,
                     Py_TYPE(w)->tp_name);
        return -1;
    }
    Ref held(Py_NewRef(w));
    if (guard(w, "_update") < 0) return -1;
    return update(w, v);
}

int fire_crossed(PyObject* w, double old_value, double new_value) {
    if (g_fire_observer == nullptr) return fire_body(w, old_value, new_value);
    Ref o(PyFloat_FromDouble(old_value));
    Ref n(o ? PyFloat_FromDouble(new_value) : nullptr);
    Ref bound(n ? PyTuple_Pack(3, w, o.get(), n.get()) : nullptr);
    Ref body(bound ? PyCFunction_New(&g_body_def, bound.get()) : nullptr);
    if (!body) return -1;
    Ref fn(Py_NewRef(g_fire_observer));  // the call may clear the seam
    PyObject* a[4] = {w, o.get(), n.get(), body.get()};
    Ref r(PyObject_Vectorcall(fn.get(), a, 4, nullptr));
    return r ? 0 : -1;
}

int deliver_crossed(PyObject* w, PyObject* old_v, PyObject* new_v, const char* kind) {
    if (!is_watcher(w)) {
        PyErr_Format(PyExc_TypeError, "%s delivery: %.200s is no FloatRangeWatcher", kind,
                     Py_TYPE(w)->tp_name);
        return -1;
    }
    const double o = PyFloat_AsDouble(old_v);
    if (o == -1.0 && PyErr_Occurred()) return -1;
    const double n = PyFloat_AsDouble(new_v);
    if (n == -1.0 && PyErr_Occurred()) return -1;
    Ref held(Py_NewRef(w));
    return fire_crossed(w, o, n);
}

// ── The method table's entries ─────────────────────────────────────────────

// AddRangeCheck(threshold, direction, pEvent) -> its id.
PyObject* add_range_check(PyObject* self, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_Format(PyExc_TypeError,
                     "AddRangeCheck(threshold, direction, pEvent) takes 3 arguments (%zd given)",
                     nargs);
        return nullptr;
    }
    if (guard(self, "AddRangeCheck") < 0) return nullptr;
    // check_id = self._next_id; self._next_id += 1
    const std::int64_t id = W(self)->next_id;
    W(self)->next_id = id + 1;
    Ref t(PyNumber_Float(args[0]));
    if (!t) return nullptr;
    Ref d(t ? PyNumber_Long(args[1]) : nullptr);
    if (!d) return nullptr;
    int overflow = 0;
    const long long dir = PyLong_AsLongLongAndOverflow(d.get(), &overflow);
    if (dir == -1 && PyErr_Occurred()) return nullptr;
    if (overflow != 0) {
        PyErr_SetString(PyExc_OverflowError, "AddRangeCheck: a direction past 64 bits");
        return nullptr;
    }
    // self._checks[check_id] = (...): a key already there keeps its place.
    std::vector<Check>& v = *W(self)->checks;
    PyObject* replaced = nullptr;
    bool done = false;
    for (Check& c : v) {
        if (c.id != id) continue;
        replaced = c.event;
        c = Check{id, PyFloat_AS_DOUBLE(t.get()), dir, Py_NewRef(args[2])};
        done = true;
        break;
    }
    if (!done) {
        try {
            v.push_back(Check{id, PyFloat_AS_DOUBLE(t.get()), dir, nullptr});
        } catch (const std::bad_alloc&) {
            return PyErr_NoMemory();
        }
        v.back().event = Py_NewRef(args[2]);
    }
    Py_XDECREF(replaced);
    if (subsystems::watcher_changed(self) < 0) return nullptr;
    return PyLong_FromLongLong(id);
}

// RemoveRangeCheck(check_id): `self._checks.pop(check_id, None)`.
PyObject* remove_range_check(PyObject* self, PyObject* check_id) {
    if (guard(self, "RemoveRangeCheck") < 0) return nullptr;
    const Py_ssize_t at = find_check(self, check_id);
    if (at == -2) return nullptr;
    if (at >= 0) {
        std::vector<Check>& v = *W(self)->checks;
        PyObject* gone = v[static_cast<std::size_t>(at)].event;
        v.erase(v.begin() + at);
        Py_XDECREF(gone);
    }
    if (subsystems::watcher_changed(self) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_watched_variable(PyObject* self, PyObject*) {
    double v;
    if (read_value(self, &v) < 0) return nullptr;
    return PyFloat_FromDouble(v);
}

// `_update(new_value)`: the guard, float(), the body.
PyObject* py_update(PyObject* self, PyObject* new_value) {
    if (guard(self, "_update") < 0) return nullptr;
    Ref f(PyNumber_Float(new_value));
    if (!f) return nullptr;
    if (update(self, PyFloat_AS_DOUBLE(f.get())) < 0) return nullptr;
    Py_RETURN_NONE;
}

int install(PyObject* module) {
    if (!ready_type()) return -1;
    Py_INCREF(&g_type);
    if (PyModule_AddObject(module, "FloatRangeWatcherBase",
                           reinterpret_cast<PyObject*>(&g_type)) < 0) {
        Py_DECREF(&g_type);
        return -1;
    }
    return PyModule_AddFunctions(module, g_defs);
}

}  // namespace dauntless::host::watcher
