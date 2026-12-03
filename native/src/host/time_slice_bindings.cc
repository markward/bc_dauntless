// native/src/host/time_slice_bindings.cc -- see time_slice_bindings.h.
//
// On DAUNTLESS_HOST_EXACT_FP_SOURCES: the clocks and the delay pass through
// here as doubles exactly as Python's floats (the arithmetic itself is the
// core's, time_slice_table.cc).
#include "time_slice_bindings.h"
#include "objects_native.h"  // objects::main_only (THE MAIN-THREAD RULE)
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include "instance_dict.h"
#include "native_context.h"
#include "time_slice_table.h"
#include "gil_guard.h"  // THE DEBUG GIL GUARD (Stage 11+12 Task A1)

#include <cmath>
#include <cstdint>
#include <new>
#include <vector>

namespace dauntless::host::timeslice {

namespace {

// ── Interned names ──────────────────────────────────────────────────────────
// Filled at install (module init), so no lookup inside a walk allocates.
PyObject* g_name_record = nullptr;   // "_process_record"
PyObject* g_name_table = nullptr;    // "_process_table"
PyObject* g_name_update = nullptr;   // "Update"
PyObject* g_name_instance = nullptr; // "_instance"
PyObject* g_name_method = nullptr;   // "_method_name"

// ── ProcessRecord ───────────────────────────────────────────────────────────
struct Record {
    PyObject_HEAD
    ProcState st;
};

PyObject* next_fire_object(double next) {
    if (std::isnan(next)) Py_RETURN_NONE;   // time_slice.py's None
    return PyFloat_FromDouble(next);
}

PyObject* rec_priority(PyObject* o, void*) {
    return PyLong_FromLongLong(reinterpret_cast<Record*>(o)->st.priority);
}
PyObject* rec_delay(PyObject* o, void*) {
    return PyFloat_FromDouble(reinterpret_cast<Record*>(o)->st.delay);
}
PyObject* rec_uses(PyObject* o, void*) {
    return PyLong_FromLong(reinterpret_cast<Record*>(o)->st.game ? 1 : 0);
}
PyObject* rec_next_fire(PyObject* o, void*) {
    return next_fire_object(reinterpret_cast<Record*>(o)->st.next);
}
PyObject* rec_mark(PyObject* o, void*) {
    const ProcState& st = reinterpret_cast<Record*>(o)->st;
    if (st.mgr_serial == 0) Py_RETURN_NONE;
    return Py_BuildValue("(KK)", static_cast<unsigned long long>(st.mgr_serial),
                         static_cast<unsigned long long>(st.epoch));
}

PyGetSetDef g_record_getset[] = {
    {"priority", cxx_errors::guarded<&rec_priority>, nullptr, "The priority band (lower runs first).", nullptr},
    {"delay", cxx_errors::guarded<&rec_delay>, nullptr, "The delay, in seconds.", nullptr},
    {"uses_game_time", cxx_errors::guarded<&rec_uses>, nullptr, "1: game clock; 0: real clock.", nullptr},
    {"next_fire", cxx_errors::guarded<&rec_next_fire>, nullptr,
     "The next due time: None until first seen, inf once a one-shot is spent.", nullptr},
    {"mark", cxx_errors::guarded<&rec_mark>, nullptr,
     "The dedupe mark: (table serial, epoch) of the manager that added it, or None.",
     nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

PyTypeObject* record_type() {
    static PyTypeObject t{};
    static bool ready = false;
    if (!ready) {
        Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);  // PyVarObject_HEAD_INIT's
        t.tp_name = "_dauntless_host.ProcessRecord";
        t.tp_basicsize = sizeof(Record);
        t.tp_flags = Py_TPFLAGS_DEFAULT;  // NOT HAVE_GC: holds no Python object
        t.tp_doc = "A TimeSlice process's scheduling data (time_slice_bindings.h).";
        t.tp_getset = g_record_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

PyObject* new_record(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice new_record");
    PyTypeObject* type = record_type();
    if (type == nullptr) return nullptr;
    Record* r = PyObject_New(Record, type);
    if (r == nullptr) return nullptr;
    new (&r->st) ProcState();   // priority 2, delay 0.0, game clock, next NaN, no mark
    return reinterpret_cast<PyObject*>(r);
}

// `o.__dict__["_process_record"]` when it is a ProcessRecord, borrowed; else
// nullptr, with an error set only if the dict lookup itself raised. Never
// builds the instance dict (TimeSliceProcess.__init__ built it), never
// allocates.
Record* record_of(PyObject* o) {
    PyObject* d = k0_dict_of(o);
    if (d == nullptr) return nullptr;
    PyObject* r = PyDict_GetItemWithError(d, g_name_record);
    if (r == nullptr || !Py_IS_TYPE(r, record_type())) return nullptr;
    return reinterpret_cast<Record*>(r);
}

// The record a process method reads, or nullptr with AttributeError naming
// the attribute the Python body read (`attr`).
Record* need_record(PyObject* self, const char* attr) {
    Record* r = record_of(self);
    if (r == nullptr && !PyErr_Occurred()) {
        PyErr_Format(PyExc_AttributeError, "'%.100s' object has no attribute '%s'",
                     Py_TYPE(self)->tp_name, attr);
    }
    return r;
}

// ── The hooks the core calls (time_slice_table.h ProcessHooks) ─────────────
class PyHooks final : public ProcessHooks {
public:
    // The records the running tick has read (state), given back after it.
    std::vector<PyObject*>* held = nullptr;

    void* acquire(void* ref) override {
        // The weakref's own test, the referent being deallocated included.
#if PY_VERSION_HEX >= 0x030D0000
        PyObject* o = nullptr;
        if (PyWeakref_GetRef(static_cast<PyObject*>(ref), &o) < 0) {
            PyErr_Clear();   // only a non-weakref fails; entries are weakrefs
            return nullptr;
        }
        return o;
#else
        // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
        PyObject* o = PyWeakref_GET_OBJECT(static_cast<PyObject*>(ref));
        if (o == Py_None) return nullptr;
        Py_INCREF(o);
        return o;
#endif
    }

    void drop(void* proc) override { Py_DECREF(static_cast<PyObject*>(proc)); }

    ProcState* state(void* proc) override {
        auto* o = static_cast<PyObject*>(proc);
        Record* r = record_of(o);
        if (r == nullptr) {
            if (!PyErr_Occurred()) {
                PyErr_Format(PyExc_AttributeError,
                             "'%.100s' object has no attribute '_delay_uses_game_time'",
                             Py_TYPE(o)->tp_name);
            }
            return nullptr;
        }
        if (held != nullptr) {
            try {
                held->push_back(reinterpret_cast<PyObject*>(r));
            } catch (...) {
                PyErr_NoMemory();
                return nullptr;
            }
            Py_INCREF(r);
        }
        return &r->st;
    }

    void release(void* ref) override { Py_DECREF(static_cast<PyObject*>(ref)); }

    // `proc.Update(proc._delay)`, in that order: Update looked up on the
    // process (an instance or subclass override wins), then the delay read
    // from its record (S3), then the call; under "delivery" (spec 3.0). The
    // core's `delay` (read just before this hook) is not used: reading after
    // the lookup is the Python body's order.
    bool update(void* p, double) override {
        auto* proc = static_cast<PyObject*>(p);
        const nativectx::Scope scope(nativectx::kDelivery);
        PyObject* fn = PyObject_GetAttr(proc, g_name_update);
        if (fn == nullptr) return false;
        Record* r = need_record(proc, "_delay");
        if (r == nullptr) {
            Py_DECREF(fn);
            return false;
        }
        PyObject* arg = PyFloat_FromDouble(r->st.delay);
        if (arg == nullptr) {
            Py_DECREF(fn);
            return false;
        }
        PyObject* res = PyObject_CallOneArg(fn, arg);
        Py_DECREF(arg);
        Py_DECREF(fn);
        if (res == nullptr) return false;
        Py_DECREF(res);
        return true;
    }
};

// One for every table; never destroyed (a table freed at interpreter
// teardown still calls it).
PyHooks& hooks() {
    static PyHooks* h = new PyHooks();
    return *h;
}

// ── ProcessTable ────────────────────────────────────────────────────────────
struct TableObj {
    PyObject_HEAD
    ProcessTable* table;
};

int table_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    ProcessTable* t = reinterpret_cast<TableObj*>(o)->table;
    if (t == nullptr) return 0;
    return t->visit_refs([&](void* ref) -> int {
        Py_VISIT(static_cast<PyObject*>(ref));
        return 0;
    });
}

// Breaks nothing a weakref could close (an entry holds no strong reference),
// but a collection may clear a garbage table: its entries go, as clear()'s.
// Never during a walk: every method holds the table while it runs.
int table_clear(PyObject* o) {
    ProcessTable* t = reinterpret_cast<TableObj*>(o)->table;
    if (t == nullptr || t->walking()) return 0;
    try {
        t->clear();
    } catch (const std::bad_alloc&) {
        // Out of memory: the entries stay owned (time_slice_table.h) and
        // go with the table; a collection may not fail.
    }
    return 0;
}

void table_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    auto* t = reinterpret_cast<TableObj*>(o);
    delete t->table;   // releases every weakref it still owns
    t->table = nullptr;
    PyObject_GC_Del(o);
}

PyObject* table_serial(PyObject* o, void*) {
    return PyLong_FromUnsignedLongLong(reinterpret_cast<TableObj*>(o)->table->serial());
}
PyObject* table_epoch(PyObject* o, void*) {
    return PyLong_FromUnsignedLongLong(reinterpret_cast<TableObj*>(o)->table->epoch());
}
PyObject* table_size(PyObject* o, void*) {
    return PyLong_FromSize_t(reinterpret_cast<TableObj*>(o)->table->size());
}

PyGetSetDef g_table_getset[] = {
    {"serial", cxx_errors::guarded<&table_serial>, nullptr, "The table's serial (never 0, never reused).", nullptr},
    {"epoch", cxx_errors::guarded<&table_epoch>, nullptr, "How many times clear() has run.", nullptr},
    {"size", cxx_errors::guarded<&table_size>, nullptr,
     "The entry count, dead entries not yet compacted included (tests).", nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

PyTypeObject* table_type() {
    static PyTypeObject t{};
    static bool ready = false;
    if (!ready) {
        Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);
        t.tp_name = "_dauntless_host.ProcessTable";
        t.tp_basicsize = sizeof(TableObj);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "A TimeSlice manager's process table (time_slice_bindings.h).";
        t.tp_traverse = cxx_errors::nothrow<&table_traverse>;
        t.tp_clear = cxx_errors::guarded<&table_clear>;
        t.tp_dealloc = cxx_errors::guarded<&table_dealloc>;
        t.tp_getset = g_table_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

PyObject* new_table(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice new_table");
    PyTypeObject* type = table_type();
    if (type == nullptr) return nullptr;
    TableObj* o = PyObject_GC_New(TableObj, type);
    if (o == nullptr) return nullptr;
    o->table = new (std::nothrow) ProcessTable(hooks());
    if (o->table == nullptr) {
        PyObject_GC_Del(o);
        return PyErr_NoMemory();
    }
    PyObject_GC_Track(o);
    return reinterpret_cast<PyObject*>(o);
}

// `self._process_table`, a new reference held for the call (an Update may
// drop the attribute), or nullptr with an error.
TableObj* table_of(PyObject* self) {
    PyObject* t = PyObject_GetAttr(self, g_name_table);
    if (t == nullptr) return nullptr;
    if (!Py_IS_TYPE(t, table_type())) {
        PyErr_Format(PyExc_TypeError, "%.100s._process_table is not a ProcessTable",
                     Py_TYPE(self)->tp_name);
        Py_DECREF(t);
        return nullptr;
    }
    return reinterpret_cast<TableObj*>(t);
}

// A METH_FASTCALL | METH_KEYWORDS call bound to `n` positional-or-keyword
// parameters, the first `required` without a default. Borrowed references in
// out[] (nullptr: not given). False with a TypeError.
bool bind(const char* qual, const char* const* names, int n, int required,
          PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames, PyObject** out) {
    if (nargs > n) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most %d positional arguments (%zd given)",
                     qual, n, nargs);
        return false;
    }
    for (int i = 0; i < n; ++i) out[i] = i < nargs ? args[i] : nullptr;
    const Py_ssize_t nkw = kwnames != nullptr ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        int j = -1;
        for (int i = 0; j < 0 && i < n; ++i)
            if (PyUnicode_CompareWithASCIIString(kw, names[i]) == 0) j = i;
        if (j < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%S'", qual,
                         kw);
            return false;
        }
        if (out[j] != nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%s'", qual,
                         names[j]);
            return false;
        }
        out[j] = args[nargs + k];
    }
    for (int i = 0; i < required; ++i) {
        if (out[i] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", qual,
                         names[i]);
            return false;
        }
    }
    return true;
}

// `int(v)` as an int64 (spec 3.2: past int64 raises OverflowError).
bool as_int64(PyObject* v, std::int64_t* out) {
    PyObject* i = PyNumber_Long(v);
    if (i == nullptr) return false;
    const long long x = PyLong_AsLongLong(i);
    Py_DECREF(i);
    if (x == -1 && PyErr_Occurred()) return false;
    *out = x;
    return true;
}

}  // namespace

// ── TimeSliceProcess ────────────────────────────────────────────────────────

PyObject* set_priority(PyObject* self, PyObject* p) {
    DAUNTLESS_REQUIRE_GIL("time_slice set_priority");
    std::int64_t v = 0;
    if (!as_int64(p, &v)) return nullptr;
    Record* r = need_record(self, "_priority");
    if (r == nullptr) return nullptr;
    r->st.priority = v;
    Py_RETURN_NONE;
}

PyObject* get_priority(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice get_priority");
    Record* r = need_record(self, "_priority");
    return r != nullptr ? PyLong_FromLongLong(r->st.priority) : nullptr;
}

PyObject* set_delay(PyObject* self, PyObject* d) {
    DAUNTLESS_REQUIRE_GIL("time_slice set_delay");
    PyObject* f = PyNumber_Float(d);   // float(d)
    if (f == nullptr) return nullptr;
    const double v = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    Record* r = need_record(self, "_delay");
    if (r == nullptr) return nullptr;
    r->st.delay = v;   // S9: next is never touched (a spent one-shot stays spent)
    Py_RETURN_NONE;
}

PyObject* get_delay(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice get_delay");
    Record* r = need_record(self, "_delay");
    return r != nullptr ? PyFloat_FromDouble(r->st.delay) : nullptr;
}

PyObject* set_delay_uses_game_time(PyObject* self, PyObject* v) {
    DAUNTLESS_REQUIRE_GIL("time_slice set_delay_uses_game_time");
    PyObject* i = PyNumber_Long(v);   // `1 if int(v) else 0`
    if (i == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(i);
    Py_DECREF(i);
    if (truth < 0) return nullptr;
    Record* r = need_record(self, "_delay_uses_game_time");
    if (r == nullptr) return nullptr;
    r->st.game = truth != 0;
    Py_RETURN_NONE;
}

PyObject* get_delay_uses_game_time(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice get_delay_uses_game_time");
    Record* r = need_record(self, "_delay_uses_game_time");
    return r != nullptr ? PyLong_FromLong(r->st.game ? 1 : 0) : nullptr;
}

PyObject* process_update(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                         PyObject* kwnames) {
    DAUNTLESS_REQUIRE_GIL("time_slice process_update");
    static const char* const names[] = {"dTimeAvailable"};
    PyObject* dt[1];
    if (!bind("Update", names, 1, 0, args, nargs, kwnames, dt)) return nullptr;
    Py_RETURN_NONE;
}

// ── PythonMethodProcess.Update ──────────────────────────────────────────────
// instance = self._resolve_instance()  (a weakref.ref is called, anything
// else is used as is); if instance is None or not self._method_name: return;
// getattr(instance, self._method_name)(dTimeAvailable). Both fields are
// read as `self.<attr>` (the instance dict first, as Python's lookup).

PyObject* pmp_update(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                     PyObject* kwnames) {
    DAUNTLESS_REQUIRE_GIL("time_slice pmp_update");
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "Update") < 0) return nullptr;
    static const char* const names[] = {"dTimeAvailable"};
    PyObject* dt[1];
    if (!bind("Update", names, 1, 0, args, nargs, kwnames, dt)) return nullptr;
    PyObject* inst = PyObject_GetAttr(self, g_name_instance);
    if (inst == nullptr) return nullptr;
    if (PyWeakref_CheckRef(inst)) {
        PyObject* ref = inst;
        if (PyWeakref_CheckRefExact(ref)) {
#if PY_VERSION_HEX >= 0x030D0000
            if (PyWeakref_GetRef(ref, &inst) < 0) inst = nullptr;
            else if (inst == nullptr) inst = Py_NewRef(Py_None);
#else
            inst = Py_NewRef(PyWeakref_GET_OBJECT(ref));
#endif
        } else {
            inst = PyObject_CallNoArgs(ref);   // a subclass's own __call__
        }
        Py_DECREF(ref);
        if (inst == nullptr) return nullptr;
    }
    if (inst == Py_None) {
        Py_DECREF(inst);
        Py_RETURN_NONE;
    }
    PyObject* name = PyObject_GetAttr(self, g_name_method);
    if (name == nullptr) {
        Py_DECREF(inst);
        return nullptr;
    }
    const int truth = PyObject_IsTrue(name);
    if (truth <= 0) {
        Py_DECREF(name);
        Py_DECREF(inst);
        if (truth < 0) return nullptr;
        Py_RETURN_NONE;
    }
    // `inst` is held until the method returns, as the Python body's
    // `instance` local: a callable not bound to the owner (a function in its
    // instance dict, a staticmethod, a __getattr__ result) does not keep it
    // alive itself (8b.3 review Minor 2).
    PyObject* fn = PyObject_GetAttr(inst, name);
    Py_DECREF(name);
    if (fn == nullptr) {
        Py_DECREF(inst);
        return nullptr;
    }
    PyObject* res;
    if (dt[0] != nullptr) {
        res = PyObject_CallOneArg(fn, dt[0]);
    } else {
        PyObject* zero = PyFloat_FromDouble(0.0);
        res = zero != nullptr ? PyObject_CallOneArg(fn, zero) : nullptr;
        Py_XDECREF(zero);
    }
    Py_DECREF(fn);
    Py_DECREF(inst);
    if (res == nullptr) return nullptr;
    Py_DECREF(res);
    Py_RETURN_NONE;
}

// ── TimeSliceProcessManager ─────────────────────────────────────────────────

// Add: return at once on this table's mark at this epoch (S12); else set the
// mark (BEFORE the weakref, as the Python body set `_manager` before
// `weakref.ref(proc)`: a weakref that cannot be made leaves the mark set)
// and append. A process with no record is a TypeError (our design: the
// Python body would register any object and fail at the next tick).
PyObject* manager_add(PyObject* self, PyObject* proc) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_add");
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    Record* r = record_of(proc);
    if (r == nullptr) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_TypeError,
                         "TimeSliceProcessManager.Add: a '%.100s' has no process record "
                         "(not a TimeSliceProcess)",
                         Py_TYPE(proc)->tp_name);
        }
        Py_DECREF(t);
        return nullptr;
    }
    ProcessTable& table = *t->table;
    if (table.marked(r->st)) {
        Py_DECREF(t);
        Py_RETURN_NONE;
    }
    Py_INCREF(r);   // the weakref allocates: a collection may run there
    r->st.mgr_serial = table.serial();
    r->st.epoch = table.epoch();
    PyObject* ref = PyWeakref_NewRef(proc, nullptr);
    if (ref == nullptr) {
        Py_DECREF(r);
        Py_DECREF(t);
        return nullptr;
    }
    try {
        table.append(r->st, ref);
    } catch (...) {
        Py_DECREF(ref);
        Py_DECREF(r);
        Py_DECREF(t);
        return PyErr_NoMemory();
    }
    Py_DECREF(r);
    Py_DECREF(t);
    Py_RETURN_NONE;
}

// Remove: drop the dead entries and every entry for `proc`, then clear its
// mark whichever manager set it (S12/S13). An object with no record has no
// mark to clear.
PyObject* manager_remove(PyObject* self, PyObject* proc) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_remove");
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    Record* r = record_of(proc);
    if (r == nullptr && PyErr_Occurred()) {
        Py_DECREF(t);
        return nullptr;
    }
    ProcState none;
    Py_XINCREF(r);
    bool ok = true;
    try {
        t->table->remove(r != nullptr ? r->st : none, proc);
    } catch (const std::bad_alloc&) {
        ok = false;
    }
    Py_XDECREF(r);
    Py_DECREF(t);
    if (!ok) return PyErr_NoMemory();
    Py_RETURN_NONE;
}

PyObject* manager_clear(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_clear");
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    bool ok = true;
    try {
        t->table->clear();
    } catch (const std::bad_alloc&) {
        ok = false;
    }
    Py_DECREF(t);
    if (!ok) return PyErr_NoMemory();
    Py_RETURN_NONE;
}

// _live(): compact, then a new list of the live processes in order.
PyObject* manager_live(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_live");
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    PyObject* list = PyList_New(0);   // before the walk: the walk allocates no GC object
    if (list == nullptr) {
        Py_DECREF(t);
        return nullptr;
    }
    bool ok = false;
    try {
        ok = t->table->visit_live(
            [list](void* p) { return PyList_Append(list, static_cast<PyObject*>(p)) == 0; });
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
    }
    Py_DECREF(t);
    if (!ok) {
        Py_DECREF(list);
        return nullptr;
    }
    return list;
}

PyObject* manager_count(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_count");
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    std::size_t n = 0;
    bool ok = true;
    try {
        n = t->table->compact();
    } catch (const std::bad_alloc&) {
        ok = false;
    }
    Py_DECREF(t);
    if (!ok) return PyErr_NoMemory();
    return PyLong_FromSize_t(n);
}

// tick(game_time, real_time): the clocks are the call's arguments, read once
// (the Python body's locals); the core picks one per process (S7).
PyObject* manager_tick(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames) {
    DAUNTLESS_REQUIRE_GIL("time_slice manager_tick");
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "tick") < 0) return nullptr;
    static const char* const names[] = {"game_time", "real_time"};
    PyObject* a[2];
    if (!bind("tick", names, 2, 2, args, nargs, kwnames, a)) return nullptr;
    const double game_time = PyFloat_AsDouble(a[0]);
    if (game_time == -1.0 && PyErr_Occurred()) return nullptr;
    const double real_time = PyFloat_AsDouble(a[1]);
    if (real_time == -1.0 && PyErr_Occurred()) return nullptr;
    TableObj* t = table_of(self);
    if (t == nullptr) return nullptr;
    std::vector<PyObject*> held;
    PyHooks& h = hooks();
    std::vector<PyObject*>* const outer = h.held;
    h.held = &held;
    bool ok = false;
    bool oom = false;
    try {
        ok = t->table->tick(game_time, real_time);
    } catch (const std::bad_alloc&) {
        oom = true;   // the walk and the due list unwound (time_slice_table.h)
    }
    h.held = outer;
    for (PyObject* r : held) Py_DECREF(r);   // records: no Python runs
    Py_DECREF(t);
    if (oom) return PyErr_NoMemory();   // thrown while collecting: no Update ran
    if (!ok) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_RuntimeError, "TimeSliceProcessManager.tick failed");
        return nullptr;
    }
    Py_RETURN_NONE;
}

// ── Module install ──────────────────────────────────────────────────────────

namespace {

PyMethodDef g_record_def = {
    "time_slice_record", cxx_errors::meth<&new_record>(), METH_NOARGS,
    "time_slice_record(): a new ProcessRecord (priority 2, delay 0.0, game "
    "clock, unscheduled, no mark); TimeSliceProcess.__init__ stores it as "
    "`_process_record` (time_slice_bindings.h)."};

PyMethodDef g_table_def = {
    "time_slice_table", cxx_errors::meth<&new_table>(), METH_NOARGS,
    "time_slice_table(): a new, empty ProcessTable; "
    "TimeSliceProcessManager.__init__ stores it as `_process_table` "
    "(time_slice_bindings.h)."};

int intern(PyObject*& slot, const char* s) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot != nullptr ? 0 : -1;
}

}  // namespace

int install(PyObject* module) {
    if (intern(g_name_record, "_process_record") < 0 ||
        intern(g_name_table, "_process_table") < 0 || intern(g_name_update, "Update") < 0 ||
        intern(g_name_instance, "_instance") < 0 || intern(g_name_method, "_method_name") < 0)
        return -1;
    if (record_type() == nullptr || table_type() == nullptr) return -1;
    PyObject* name = PyModule_GetNameObject(module);
    if (name == nullptr) return -1;
    for (PyMethodDef* def : {&g_record_def, &g_table_def}) {
        PyObject* fn = PyCFunction_NewEx(def, nullptr, name);
        if (fn == nullptr || PyModule_AddObject(module, def->ml_name, fn) < 0) {
            Py_XDECREF(fn);
            Py_DECREF(name);
            return -1;
        }
    }
    Py_DECREF(name);
    return 0;
}

}  // namespace dauntless::host::timeslice
