// native/src/host/timer_bindings.cc -- see timer_bindings.h.
//
// The frozen Python bodies these replace (TGTimer, TGTimerManager; the
// oracle, retired at Stage 8.end) live on as
// tests/fixtures/timer_vectors.json.gz, which
// tests/unit/test_timer_differential.py replays. Each attribute read the body made per fire (`_event`,
// `_event_manager`, `AddEvent`) is made where it made it; the numbers are
// the record's doubles, stepped by timer_table.cc's advance() (bit for bit).
//
// On the exact-FP list (CMakeLists DAUNTLESS_HOST_EXACT_FP_SOURCES): the
// clock's `time += delta` is Python's float add (no multiply to contract,
// listed all the same, our design).
#include "timer_bindings.h"
#include "objects_native.h"  // objects::main_only (THE MAIN-THREAD RULE)
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"
#include "object_ids.h"

#include "native_context.h"
#include "timer_table.h"
#include "gil_guard.h"  // THE DEBUG GIL GUARD (Stage 11+12 Task A1)

#include <cmath>
#include <cstdint>
#include <new>
#include <optional>
#include <vector>

namespace dauntless::host::timers {
namespace {

// ── Interned names (made by install(), held for the process) ───────────────
PyObject* n_trec = nullptr;           // TGTimer.__dict__'s record
PyObject* n_event = nullptr;          // TGTimer._event
PyObject* n_timer_table = nullptr;    // TGTimerManager.__dict__'s table
PyObject* n_event_manager = nullptr;  // TGTimerManager._event_manager

int intern_names() {
    struct {
        PyObject** slot;
        const char* text;
    } names[] = {
        {&n_trec, "_trec"},
        {&n_event, "_event"},
        {&n_timer_table, "_timer_table"},
        {&n_event_manager, "_event_manager"},
    };
    for (auto& n : names) {
        if (*n.slot != nullptr) continue;
        *n.slot = PyUnicode_InternFromString(n.text);
        if (*n.slot == nullptr) return -1;
    }
    return 0;
}

// getattr's lookup: 1 found (*r owned), 0 an AttributeError (cleared), -1
// any other error (event_bus.cc's helper).
int lookup_attr(PyObject* o, PyObject* name, PyObject** r) {
#if PY_VERSION_HEX >= 0x030D0000
    return PyObject_GetOptionalAttr(o, name, r);
#else
    return _PyObject_LookupAttr(o, name, r);
#endif
}

// Every number a timer or a manager takes (the setters, `_time`, tick's
// delta), one rule: a real number, i.e. PyFloat_AsDouble (__float__, else
// __index__); anything else, a str or bytes included, raises TypeError (8a.3
// review M2; timer_bindings.h). 0 with *out set, or -1 with the error.
int as_number(PyObject* value, double* out) {
    const double d = PyFloat_AsDouble(value);
    if (d == -1.0 && PyErr_Occurred()) return -1;
    *out = d;
    return 0;
}

// ── TimerRecord ─────────────────────────────────────────────────────────────

struct Record {
    PyObject_HEAD
    TimerState s;
};

PyObject* record_get_start(PyObject* o, void*) {
    return PyFloat_FromDouble(reinterpret_cast<Record*>(o)->s.start);
}
PyObject* record_get_delay(PyObject* o, void*) {
    return PyFloat_FromDouble(reinterpret_cast<Record*>(o)->s.delay);
}
PyObject* record_get_duration(PyObject* o, void*) {
    return PyFloat_FromDouble(reinterpret_cast<Record*>(o)->s.duration);
}
PyObject* record_get_next_fire(PyObject* o, void*) {
    return PyFloat_FromDouble(reinterpret_cast<Record*>(o)->s.next_fire);
}
PyObject* record_get_done(PyObject* o, void*) {
    return PyBool_FromLong(reinterpret_cast<Record*>(o)->s.done ? 1 : 0);
}

PyGetSetDef record_getset[] = {
    {"start", cxx_errors::guarded<&record_get_start>, nullptr, "SetTimerStart's value.", nullptr},
    {"delay", cxx_errors::guarded<&record_get_delay>, nullptr, "SetDelay's value (<= 0: a one-shot).", nullptr},
    {"duration", cxx_errors::guarded<&record_get_duration>, nullptr,
     "SetDuration's value: the ABSOLUTE time it stops at (<= 0: never).", nullptr},
    {"next_fire", cxx_errors::guarded<&record_get_next_fire>, nullptr, "When it next fires.", nullptr},
    {"done", cxx_errors::guarded<&record_get_done>, nullptr, "Finished (sticky: nothing resets it).", nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

PyObject* record_repr(PyObject* o) {
    const TimerState& s = reinterpret_cast<Record*>(o)->s;
    PyObject* nums = Py_BuildValue("(dddd)", s.start, s.delay, s.duration, s.next_fire);
    if (nums == nullptr) return nullptr;
    PyObject* r = PyUnicode_FromFormat("<TimerRecord start, delay, duration, next_fire=%R%s>",
                                       nums, s.done ? " done" : "");
    Py_DECREF(nums);
    return r;
}

PyTypeObject* record_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        t.tp_name = "_dauntless_host.TimerRecord";
        t.tp_basicsize = sizeof(Record);
        t.tp_flags = Py_TPFLAGS_DEFAULT;  // NOT HAVE_GC: it holds no Python object
        t.tp_doc = "A TGTimer's numbers (start, delay, duration, next fire, done), "
                   "in its __dict__ as _trec (timer_bindings.h). Not picklable.";
        t.tp_repr = cxx_errors::guarded<&record_repr>;
        t.tp_getset = record_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

PyObject* make_record(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("timers make_record");
    PyTypeObject* type = record_type();
    if (type == nullptr) return nullptr;
    Record* r = PyObject_New(Record, type);
    if (r == nullptr) return nullptr;
    new (&r->s) TimerState();  // TGTimer.__init__'s defaults
    return reinterpret_cast<PyObject*>(r);
}

bool is_record(PyObject* o) { return Py_IS_TYPE(o, record_type()); }

// `timer._trec`, a new reference, checked to be a TimerRecord; nullptr with
// a Python error (AttributeError when it has none, as the Python body's
// field read raised).
PyObject* record_of(PyObject* timer) {
    PyObject* r = PyObject_GetAttr(timer, n_trec);
    if (r == nullptr) return nullptr;
    if (!is_record(r)) {
        PyErr_Format(PyExc_TypeError, "%.100s._trec is a %.100s, not a TimerRecord",
                     Py_TYPE(timer)->tp_name, Py_TYPE(r)->tp_name);
        Py_DECREF(r);
        return nullptr;
    }
    return r;
}

// ── TimerTable (and the `_timers` view) ─────────────────────────────────────

using Ids = OrderedIds<PyObject*>;  // values: strong TGTimer references

struct Table {
    PyObject_HEAD
    double time;
    Ids ids;
};

Table* as_table(PyObject* o) { return reinterpret_cast<Table*>(o); }

// The live values, in order, each with a NEW reference (the snapshot's are
// borrowed: timer_table.h OWNERSHIP). No Python object is made, so nothing
// can run between the copy and the INCREFs.
std::vector<Ids::Entry> strong_snapshot(Table* t) {
    std::vector<Ids::Entry> snap = t->ids.snapshot();
    for (const Ids::Entry& e : snap) Py_INCREF(e.value);
    return snap;
}

void drop_all(std::vector<Ids::Entry>& snap) {
    for (Ids::Entry& e : snap) Py_DECREF(e.value);
    snap.clear();
}

// A walk's snapshot released in the order the frozen walk's locals go when
// it returned (the retired oracle's TGTimerManager.tick): its
// snapshot list last entry to first, except the last timer stepped, whose
// loop variable outlives the list and goes last. `stepped` is the walk's
// count (the aborting entry included). SDK-visible: a timer that dies here
// runs its event's destination chain's finalisers, weakref callbacks and
// __del__ (8a.3 review M1; pinned by test_timer_differential.py's
// release-order tests, unsorted). A release may run Python; `snap` is this
// walk's own.
void release_walk_snapshot(std::vector<Ids::Entry>& snap, std::size_t stepped) {
    const std::size_t last = stepped > 0 ? stepped - 1 : snap.size();
    for (std::size_t i = snap.size(); i-- > 0;) {
        if (i != last) Py_DECREF(snap[i].value);
    }
    if (last < snap.size()) Py_DECREF(snap[last].value);
    snap.clear();
}

// Empty the table, then release the values in order (a release may re-enter
// the table: __del__ -> DeleteTimer / AddTimer).
void clear_table(Table* t) {
    std::vector<PyObject*> values = t->ids.take_all();
    for (PyObject* v : values) Py_DECREF(v);
}

int table_traverse(PyObject* o, visitproc visit, void* arg) noexcept {
    // No allocation (timer_table.h for_each_live): a GC pass may visit it.
    return as_table(o)->ids.for_each_live([&](PyObject* const& v) -> int {
        Py_VISIT(v);
        return 0;
    });
}

int table_clear(PyObject* o) {
    clear_table(as_table(o));
    return 0;
}

void table_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    // The container convention: a long chain of deallocs (a table whose
    // timers' last references free other tables...) is deferred, not
    // recursed into. It names the guarded trampoline the tp_dealloc slot
    // holds: CPython's _PyTrash_cond compares the two by identity
    // (tests/unit/test_raw_entry_guard.py checks every trashcan).
    Py_TRASHCAN_BEGIN(o, cxx_errors::guarded<&table_dealloc>)
    Table* t = as_table(o);
    // No allocation and no throw between BEGIN and END (a throw would skip
    // _PyTrash_end): the values released in place, in clear_table's order
    // (timer_table.h release_all_in_place; checkpoint A sweep A9a item 11).
    t->ids.release_all_in_place([](PyObject* v) noexcept { Py_DECREF(v); });
    t->ids.~Ids();
    Py_TYPE(o)->tp_free(o);
    Py_TRASHCAN_END
}

// The dict-key rule against int ids (timer_bindings.h): 1 with *id to
// look up, 0 when the key matches no id (a no-op), -1 with an error (an
// unhashable key: TypeError, as dict.pop raises).
int key_of(PyObject* key, std::int64_t* id) {
    if (PyLong_Check(key)) {  // bool included, as isinstance(key, int)
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(key, &overflow);
        if (v == -1 && PyErr_Occurred()) return -1;
        if (overflow != 0) return 0;  // no id is that large
        *id = v;
        return 1;
    }
    if (PyFloat_Check(key)) {
        const double d = PyFloat_AS_DOUBLE(key);
        // Equal to an int (5.0 == 5): the int's key. [-2^63, 2^63) exactly.
        if (std::isfinite(d) && d == std::floor(d) && d >= -9223372036854775808.0 &&
            d < 9223372036854775808.0) {
            *id = static_cast<std::int64_t>(d);
            return 1;
        }
        return 0;
    }
    if (PyObject_Hash(key) == -1) return -1;
    return 0;
}

// `timers.pop(key, None)`, the value released after the table's mutation.
int pop_key(Table* t, PyObject* key) {
    std::int64_t id = 0;
    const int k = key_of(key, &id);
    if (k <= 0) return k;
    std::optional<PyObject*> v = t->ids.erase(id);
    if (v) Py_DECREF(*v);
    return 0;
}

// The value for `key`, borrowed, or nullptr: *err set (-1) for an error.
PyObject* find_key(Table* t, PyObject* key, int* err) {
    *err = 0;
    std::int64_t id = 0;
    const int k = key_of(key, &id);
    if (k < 0) {
        *err = -1;
        return nullptr;
    }
    if (k == 0) return nullptr;
    PyObject** v = t->ids.find(id);
    return v != nullptr ? *v : nullptr;
}

Py_ssize_t view_len(PyObject* o) { return static_cast<Py_ssize_t>(as_table(o)->ids.size()); }

PyObject* view_subscript(PyObject* o, PyObject* key) {
    int err = 0;
    PyObject* v = find_key(as_table(o), key, &err);
    if (err < 0) return nullptr;
    if (v == nullptr) {
        PyErr_SetObject(PyExc_KeyError, key);
        return nullptr;
    }
    return Py_NewRef(v);
}

int read_only(const char* what) {
    PyErr_Format(PyExc_TypeError,
                 "the manager's _timers is a read view of its timer table: %s is not "
                 "allowed (AddTimer / RemoveTimer / DeleteTimer change it; clear() empties it)",
                 what);
    return -1;
}

int view_ass_subscript(PyObject*, PyObject*, PyObject* value) {
    return read_only(value == nullptr ? "del _timers[key]" : "_timers[key] = value");
}

int view_contains(PyObject* o, PyObject* key) {
    int err = 0;
    PyObject* v = find_key(as_table(o), key, &err);
    if (err < 0) return -1;
    return v != nullptr ? 1 : 0;
}

// [ids], in order. Only the ids are read: the snapshot's values (borrowed)
// are never touched, so none is held. The ids are copied out before any
// Python object is made (a collection may then change the table).
PyObject* id_list(Table* t) {
    const std::vector<Ids::Entry> ids = t->ids.snapshot();
    PyObject* list = PyList_New(static_cast<Py_ssize_t>(ids.size()));
    if (list == nullptr) return nullptr;
    for (std::size_t i = 0; i < ids.size(); ++i) {
        PyObject* key = PyLong_FromLongLong(ids[i].id);
        if (key == nullptr) {
            Py_DECREF(list);
            return nullptr;
        }
        PyList_SET_ITEM(list, static_cast<Py_ssize_t>(i), key);
    }
    return list;
}

// [values] or [(id, value)], in order. The values are held (strong_snapshot)
// while the list is built: an allocation may collect, and a collection may
// run Python that changes the table.
enum class ListKind { kValues, kItems };

PyObject* make_list(Table* t, ListKind kind) {
    std::vector<Ids::Entry> snap = strong_snapshot(t);
    PyObject* list = PyList_New(static_cast<Py_ssize_t>(snap.size()));
    if (list == nullptr) {
        drop_all(snap);
        return nullptr;
    }
    for (std::size_t i = 0; i < snap.size(); ++i) {
        PyObject* item = nullptr;
        if (kind == ListKind::kValues) {
            item = snap[i].value;
            snap[i].value = nullptr;  // stolen by the list
        } else {
            PyObject* key = PyLong_FromLongLong(snap[i].id);
            if (key != nullptr) {
                item = PyTuple_Pack(2, key, snap[i].value);
                Py_DECREF(key);
            }
        }
        if (item == nullptr) {
            Py_DECREF(list);
            for (Ids::Entry& e : snap) Py_XDECREF(e.value);
            return nullptr;
        }
        PyList_SET_ITEM(list, static_cast<Py_ssize_t>(i), item);
    }
    for (Ids::Entry& e : snap) Py_XDECREF(e.value);
    return list;
}

PyObject* view_keys(PyObject* o, PyObject*) { return id_list(as_table(o)); }
PyObject* view_values(PyObject* o, PyObject*) {
    return make_list(as_table(o), ListKind::kValues);
}
PyObject* view_items(PyObject* o, PyObject*) { return make_list(as_table(o), ListKind::kItems); }

// iter(_timers): over the ids as they are now (a dict would raise if it
// changed size meanwhile; this iterates the ids it copied: our design, spec
// §2.2).
PyObject* view_iter(PyObject* o) {
    PyObject* keys = id_list(as_table(o));
    if (keys == nullptr) return nullptr;
    PyObject* it = PyObject_GetIter(keys);
    Py_DECREF(keys);
    return it;
}

PyObject* view_get(PyObject* o, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs < 1 || nargs > 2) {
        PyErr_Format(PyExc_TypeError, "get expected 1 or 2 arguments, got %zd", nargs);
        return nullptr;
    }
    int err = 0;
    PyObject* v = find_key(as_table(o), args[0], &err);
    if (err < 0) return nullptr;
    if (v != nullptr) return Py_NewRef(v);
    return Py_NewRef(nargs == 2 ? args[1] : Py_None);
}

PyObject* view_clear(PyObject* o, PyObject*) {
    clear_table(as_table(o));
    Py_RETURN_NONE;
}

PyObject* view_refuse(PyObject*, PyObject* const*, Py_ssize_t) {
    read_only("this mutation");
    return nullptr;
}

// `==` / `!=`: as the dict {id: timer} it views. The dict is built straight
// from a held snapshot (a value's __eq__, run by the compare, then cannot
// change what is being read).
PyObject* view_richcompare(PyObject* o, PyObject* other, int op) {
    if (op != Py_EQ && op != Py_NE) Py_RETURN_NOTIMPLEMENTED;
    std::vector<Ids::Entry> snap = strong_snapshot(as_table(o));
    PyObject* d = PyDict_New();
    for (std::size_t i = 0; d != nullptr && i < snap.size(); ++i) {
        PyObject* key = PyLong_FromLongLong(snap[i].id);
        if (key == nullptr || PyDict_SetItem(d, key, snap[i].value) < 0) Py_CLEAR(d);
        Py_XDECREF(key);
    }
    drop_all(snap);
    if (d == nullptr) return nullptr;
    PyObject* r = PyObject_RichCompare(d, other, op);
    Py_DECREF(d);
    return r;
}

PyObject* view_repr(PyObject* o) {
    Table* t = as_table(o);
    PyObject* time = PyFloat_FromDouble(t->time);
    if (time == nullptr) return nullptr;
    PyObject* r = PyUnicode_FromFormat("<TimerTable: %zd timers, time %R>",
                                       static_cast<Py_ssize_t>(t->ids.size()), time);
    Py_DECREF(time);
    return r;
}

PyObject* table_get_time(PyObject* o, void*) { return PyFloat_FromDouble(as_table(o)->time); }

int table_set_time(PyObject* o, PyObject* v, void*) {
    if (v == nullptr) {
        PyErr_SetString(PyExc_TypeError, "TimerTable.time cannot be deleted");
        return -1;
    }
    double d = 0.0;
    if (as_number(v, &d) < 0) return -1;
    as_table(o)->time = d;
    return 0;
}

PyGetSetDef table_getset[] = {
    {"time", cxx_errors::guarded<&table_get_time>, cxx_errors::guarded<&table_set_time>,
     "The manager's clock, in seconds (TGTimerManager._time; get_time() reads it).", nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr},
};

PyMethodDef table_methods[] = {
    {"get", cxx_errors::meth<&view_get>(), METH_FASTCALL,
     "get(id[, default]): the timer for `id`, or `default` (None)."},
    {"keys", cxx_errors::meth<&view_keys>(), METH_NOARGS, "A new list of the timer ids, in walk order."},
    {"values", cxx_errors::meth<&view_values>(), METH_NOARGS, "A new list of the timers, in walk order."},
    {"items", cxx_errors::meth<&view_items>(), METH_NOARGS, "A new list of (id, timer), in walk order."},
    {"clear", cxx_errors::meth<&view_clear>(), METH_NOARGS, "Drop every timer from the table."},
    {"pop", cxx_errors::meth<&view_refuse>(),
     METH_FASTCALL, "Refused: DeleteTimer(id) removes a timer."},
    {"popitem", cxx_errors::meth<&view_refuse>(),
     METH_FASTCALL, "Refused (a read view)."},
    {"setdefault", cxx_errors::meth<&view_refuse>(),
     METH_FASTCALL, "Refused: AddTimer(timer) adds one."},
    {"update", cxx_errors::meth<&view_refuse>(),
     METH_FASTCALL, "Refused: AddTimer(timer) adds one."},
    {nullptr, nullptr, 0, nullptr},
};

PyMappingMethods table_mapping = {cxx_errors::guarded<&view_len>, cxx_errors::guarded<&view_subscript>, cxx_errors::guarded<&view_ass_subscript>};
PySequenceMethods table_sequence = {};

PyTypeObject* table_type() {
    static PyTypeObject t{PyVarObject_HEAD_INIT(nullptr, 0)};
    static bool ready = false;
    if (!ready) {
        table_sequence.sq_contains = cxx_errors::guarded<&view_contains>;
        t.tp_name = "_dauntless_host.TimerTable";
        t.tp_basicsize = sizeof(Table);
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
        t.tp_doc = "A timer manager's timers {obj_id: TGTimer} in insertion order, and its "
                   "clock (timer_bindings.h). The manager's _timers: a live read view.";
        t.tp_traverse = cxx_errors::nothrow<&table_traverse>;
        t.tp_clear = cxx_errors::guarded<&table_clear>;
        t.tp_dealloc = cxx_errors::guarded<&table_dealloc>;
        t.tp_repr = cxx_errors::guarded<&view_repr>;
        t.tp_as_mapping = &table_mapping;
        t.tp_as_sequence = &table_sequence;
        t.tp_iter = cxx_errors::guarded<&view_iter>;
        t.tp_richcompare = cxx_errors::guarded<&view_richcompare>;
        t.tp_hash = PyObject_HashNotImplemented;  // unhashable, as a dict
        t.tp_methods = table_methods;
        t.tp_getset = table_getset;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

PyObject* make_table(PyObject*, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("timers make_table");
    PyTypeObject* type = table_type();
    if (type == nullptr) return nullptr;
    Table* t = PyObject_GC_New(Table, type);
    if (t == nullptr) return nullptr;
    t->time = 0.0;
    new (&t->ids) Ids();
    PyObject_GC_Track(t);
    return reinterpret_cast<PyObject*>(t);
}

// `mgr._timer_table`, a new reference, checked; nullptr with an error.
Table* table_of(PyObject* mgr) {
    PyObject* t = PyObject_GetAttr(mgr, n_timer_table);
    if (t == nullptr) return nullptr;
    if (!Py_IS_TYPE(t, table_type())) {
        PyErr_Format(PyExc_TypeError, "%.100s._timer_table is a %.100s, not a TimerTable",
                     Py_TYPE(mgr)->tp_name, Py_TYPE(t)->tp_name);
        Py_DECREF(t);
        return nullptr;
    }
    return as_table(t);
}

// ── the TGTimer methods' shared shape ───────────────────────────────────────

using Field = double TimerState::*;

template <Field F, bool kAlsoNextFire = false>
PyObject* set_field(PyObject* self, PyObject* value) {
    DAUNTLESS_REQUIRE_GIL("timers set_field");
    PyObject* rec = record_of(self);
    if (rec == nullptr) return nullptr;
    double d = 0.0;
    // A coercion may run Python (__float__); the record is held meanwhile.
    if (as_number(value, &d) < 0) {
        Py_DECREF(rec);
        return nullptr;
    }
    TimerState& s = reinterpret_cast<Record*>(rec)->s;
    s.*F = d;
    if constexpr (kAlsoNextFire) s.next_fire = s.*F;
    Py_DECREF(rec);
    Py_RETURN_NONE;
}

template <Field F>
PyObject* get_field(PyObject* self) {
    DAUNTLESS_REQUIRE_GIL("timers get_field");
    PyObject* rec = record_of(self);
    if (rec == nullptr) return nullptr;
    PyObject* r = PyFloat_FromDouble(reinterpret_cast<Record*>(rec)->s.*F);
    Py_DECREF(rec);
    return r;
}

PyMethodDef module_defs[] = {
    {"timer_record", cxx_errors::meth<&make_record>(), METH_NOARGS,
     "timer_record(): a new TimerRecord (TGTimer.__init__'s numbers) for a TGTimer's "
     "__dict__ (timer_bindings.h)."},
    {"timer_table", cxx_errors::meth<&make_table>(), METH_NOARGS,
     "timer_table(): a new, empty TimerTable (clock 0.0) for a TGTimerManager's "
     "__dict__ (timer_bindings.h)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int install(PyObject* module) {
    if (intern_names() < 0) return -1;
    PyTypeObject* rt = record_type();
    PyTypeObject* tt = table_type();
    if (rt == nullptr || tt == nullptr) return -1;
    if (PyModule_AddObjectRef(module, "TimerRecord", reinterpret_cast<PyObject*>(rt)) < 0 ||
        PyModule_AddObjectRef(module, "TimerTable", reinterpret_cast<PyObject*>(tt)) < 0)
        return -1;
    PyObject* name = PyModule_GetNameObject(module);
    if (name == nullptr) return -1;
    for (PyMethodDef* def = module_defs; def->ml_name != nullptr; ++def) {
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

// ── TGTimer ─────────────────────────────────────────────────────────────────

PyObject* set_timer_start(PyObject* self, PyObject* value) {
    return set_field<&TimerState::start, true>(self, value);
}
PyObject* get_timer_start(PyObject* self, PyObject*) { return get_field<&TimerState::start>(self); }
PyObject* set_delay(PyObject* self, PyObject* value) {
    return set_field<&TimerState::delay>(self, value);
}
PyObject* get_delay(PyObject* self, PyObject*) { return get_field<&TimerState::delay>(self); }
PyObject* set_duration(PyObject* self, PyObject* value) {
    return set_field<&TimerState::duration>(self, value);
}
PyObject* get_duration(PyObject* self, PyObject*) {
    return get_field<&TimerState::duration>(self);
}

// ── TGTimerManager ──────────────────────────────────────────────────────────

PyObject* add_timer(PyObject* self, PyObject* timer) {
    DAUNTLESS_REQUIRE_GIL("timers add_timer");
    Table* t = table_of(self);
    if (t == nullptr) return nullptr;
    PyObject* rec = nullptr;
    const int has = lookup_attr(timer, n_trec, &rec);
    if (has <= 0 || !is_record(rec)) {
        if (has >= 0)
            PyErr_Format(PyExc_TypeError,
                         "AddTimer needs a TGTimer (an object with a TimerRecord as _trec), "
                         "not %.100s", Py_TYPE(timer)->tp_name);
        Py_XDECREF(rec);
        Py_DECREF(t);
        return nullptr;
    }
    Py_DECREF(rec);
    PyObject* oid = dauntless::host::object_ids::obj_id(timer);  // the C function (Ruling OVR-1)
    if (oid == nullptr) {
        Py_DECREF(t);
        return nullptr;
    }
    if (!PyLong_Check(oid)) {
        PyErr_Format(PyExc_TypeError, "AddTimer: GetObjID() returned %.100s, not an int",
                     Py_TYPE(oid)->tp_name);
        Py_DECREF(oid);
        Py_DECREF(t);
        return nullptr;
    }
    const long long id = PyLong_AsLongLong(oid);
    if (id == -1 && PyErr_Occurred()) {
        Py_DECREF(oid);
        Py_DECREF(t);
        return nullptr;
    }
    // `timers[id] = timer`: an overwrite keeps its slot (T3). The new
    // reference is taken before the displaced one is dropped (the same
    // object re-added: ConditionTimer.Activate), and dropped only after the
    // table holds the new one (a release may re-enter it).
    const std::size_t slot = t->ids.insert_or_keep(id);
    Py_INCREF(timer);
    PyObject* old = t->ids.at(slot);
    t->ids.at(slot) = timer;
    Py_XDECREF(old);
    Py_DECREF(t);
    return oid;
}

PyObject* remove_timer(PyObject* self, PyObject* timer) {
    DAUNTLESS_REQUIRE_GIL("timers remove_timer");
    Table* t = table_of(self);
    if (t == nullptr) return nullptr;
    // `timer if isinstance(timer, int) else timer.GetObjID()`.
    PyObject* key = PyLong_Check(timer) ? Py_NewRef(timer)
                                        : dauntless::host::object_ids::obj_id(timer);
    const int rc = key != nullptr ? pop_key(t, key) : -1;
    Py_XDECREF(key);
    Py_DECREF(t);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* delete_timer(PyObject* self, PyObject* key) {
    DAUNTLESS_REQUIRE_GIL("timers delete_timer");
    Table* t = table_of(self);
    if (t == nullptr) return nullptr;
    const int rc = pop_key(t, key);
    Py_DECREF(t);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_time(PyObject* self, PyObject*) {
    DAUNTLESS_REQUIRE_GIL("timers get_time");
    Table* t = table_of(self);
    if (t == nullptr) return nullptr;
    PyObject* r = PyFloat_FromDouble(t->time);
    Py_DECREF(t);
    return r;
}

PyObject* tick(PyObject* self, PyObject* delta) {
    DAUNTLESS_REQUIRE_GIL("timers tick");
    // THE MAIN-THREAD RULE first (hygiene Task 1b follow-up, Mark 2026-12-03):
    // it runs SDK handlers, whose writes refuse off the main thread one by one.
    if (objects::main_only(self, "tick") < 0) return nullptr;
    Table* t = table_of(self);  // held for the walk: its clock is read per turn
    if (t == nullptr) return nullptr;
    double d = 0.0;
    if (as_number(delta, &d) < 0) {
        Py_DECREF(t);
        return nullptr;
    }
    t->time += d;
    // The snapshot (T4), every entry held until the walk ends (T11). It
    // makes no Python object, so no collection can run while it is taken
    // (the deleted gc.disable() guard's job; platform).
    std::vector<Ids::Entry> snap = strong_snapshot(t);
    PyObject* held = nullptr;  // the record of the timer being stepped
    const WalkResult r = step_timers(
        t->ids, snap, t->time,
        // The record, looked up at the timer's turn (T5). nullptr always
        // with the Python error set (timer_table.h).
        [&](const Ids::Entry& e) -> TimerState* {
            PyObject* rec = record_of(e.value);
            if (rec == nullptr) return nullptr;
            Py_XSETREF(held, rec);  // a record's dealloc runs no Python
            return &reinterpret_cast<Record*>(rec)->s;
        },
        // `if timer._event is not None: self._event_manager.AddEvent(timer._event)`,
        // each looked up now (T10), under the "delivery" label.
        [&](const Ids::Entry& e) -> Step {
            PyObject* ev = PyObject_GetAttr(e.value, n_event);
            if (ev == nullptr) return Step::kAbort;
            if (ev == Py_None) {
                Py_DECREF(ev);
                return Step::kContinue;
            }
            PyObject* res = nullptr;
            {
                nativectx::Scope scope(nativectx::kDelivery);
                PyObject* em = PyObject_GetAttr(self, n_event_manager);
                if (em != nullptr) {
                    res = event_bus::post(em, ev);
                    Py_DECREF(em);
                }
            }
            Py_DECREF(ev);
            if (res == nullptr) return Step::kAbort;
            Py_DECREF(res);
            return Step::kContinue;
        },
        // A finished timer, popped by id (T4): the table's reference.
        [](PyObject* v) { Py_DECREF(v); });
    Py_XDECREF(held);
    // T11, in the oracle's order; on an abort too, at once (spec §3.1,
    // platform: the oracle's go with the traceback, in the same order).
    release_walk_snapshot(snap, r.stepped);
    Py_DECREF(t);
    if (r.aborted) return nullptr;
    Py_RETURN_NONE;
}

}  // namespace dauntless::host::timers
