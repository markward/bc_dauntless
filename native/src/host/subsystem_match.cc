// native/src/host/subsystem_match.cc -- see subsystem_match.h.
#include "subsystem_match.h"
#include "subsystems_native.h"

#include <cstddef>
#include <vector>

namespace dauntless::host::subsystem_match {

namespace {

// ── Held state ──────────────────────────────────────────────────────────────

struct Row {
    long long tag;
    PyObject* cls;  // owned: a class or a tuple of classes
};
std::vector<Row> g_table;
PyObject* g_class_for_ct = nullptr;  // owned
bool g_registered = false;

// StartGetSubsystemMatch's candidate slots, in the deleted body's order.
constexpr const char* kSlotNames[] = {
    "_sensor_subsystem", "_impulse_engine_subsystem", "_warp_engine_subsystem",
    "_torpedo_system",   "_phaser_system",            "_pulse_weapon_system",
    "_tractor_beam_system", "_shield_subsystem",      "_power_subsystem",
    "_repair_subsystem", "_cloaking_subsystem",       "_hull",
};
constexpr std::size_t kSlots = sizeof(kSlotNames) / sizeof(kSlotNames[0]);
PyObject* g_slot_names[kSlots] = {};
PyObject* g_condition_percentage = nullptr;

bool init_names() {
    if (g_condition_percentage != nullptr) return true;
    for (std::size_t i = 0; i < kSlots; ++i) {
        g_slot_names[i] = PyUnicode_InternFromString(kSlotNames[i]);
        if (g_slot_names[i] == nullptr) return false;
    }
    g_condition_percentage = PyUnicode_InternFromString("GetConditionPercentage");
    return g_condition_percentage != nullptr;
}

// The deleted body imported subsystem_types at call time; the same here, so
// a call before that module's import still finds the table.
bool ensure_registered() {
    if (g_registered) return true;
    PyObject* mod = PyImport_ImportModule("engine.appc.subsystem_types");
    if (mod == nullptr) return false;
    Py_DECREF(mod);
    if (!g_registered) {
        PyErr_SetString(PyExc_RuntimeError,
                        "StartGetSubsystemMatch: engine.appc.subsystem_types did not "
                        "register its CT table at import");
        return false;
    }
    return true;
}

// ── The iterator ────────────────────────────────────────────────────────────

struct MatchIter {
    PyObject_HEAD
    PyObject** items;  // owned references
    Py_ssize_t n;
    Py_ssize_t i;
};

PyTypeObject* g_iter_type = nullptr;

// GC support (the list_iterator it replaces was GC-tracked): the items are
// strong references, so a cycle through an iterator kept on its ship must be
// visible to the collector.
int iter_traverse(PyObject* o, visitproc visit, void* arg) {
    auto* it = reinterpret_cast<MatchIter*>(o);
    Py_VISIT(Py_TYPE(o));
    for (Py_ssize_t k = it->i; k < it->n; ++k) Py_VISIT(it->items[k]);
    return 0;
}

int iter_clear(PyObject* o) {
    auto* it = reinterpret_cast<MatchIter*>(o);
    for (Py_ssize_t k = 0; k < it->n; ++k) Py_CLEAR(it->items[k]);
    it->i = it->n;
    return 0;
}

void iter_dealloc(PyObject* o) {
    PyObject_GC_UnTrack(o);
    auto* it = reinterpret_cast<MatchIter*>(o);
    for (Py_ssize_t k = 0; k < it->n; ++k) Py_XDECREF(it->items[k]);
    PyMem_Free(it->items);
    PyTypeObject* tp = Py_TYPE(o);
    tp->tp_free(o);
    Py_DECREF(tp);
}

PyObject* iter_self(PyObject* o) { return Py_NewRef(o); }

// The next item, a new reference; nullptr WITHOUT an error when spent.
PyObject* iter_step(PyObject* o) {
    auto* it = reinterpret_cast<MatchIter*>(o);
    if (it->i >= it->n) return nullptr;
    PyObject* s = it->items[it->i];
    it->items[it->i] = nullptr;  // a spent iterator holds nothing
    ++it->i;
    return s;
}

PyObject* iter_next(PyObject* o) { return iter_step(o); }

// A new iterator owning `items` (stolen: on failure they are released).
PyObject* make_iter(std::vector<PyObject*>& items) {
    auto* it = PyObject_GC_New(MatchIter, g_iter_type);
    if (it == nullptr) {
        for (PyObject* s : items) Py_DECREF(s);
        return nullptr;
    }
    it->n = static_cast<Py_ssize_t>(items.size());
    it->i = 0;
    it->items = static_cast<PyObject**>(
        PyMem_Malloc((items.empty() ? 1 : items.size()) * sizeof(PyObject*)));
    if (it->items == nullptr) {
        for (PyObject* s : items) Py_DECREF(s);
        it->n = 0;
        Py_DECREF(reinterpret_cast<PyObject*>(it));
        return PyErr_NoMemory();
    }
    for (std::size_t k = 0; k < items.size(); ++k) it->items[k] = items[k];
    PyObject_GC_Track(reinterpret_cast<PyObject*>(it));
    return reinterpret_cast<PyObject*>(it);
}

PyObject* empty_iter() {
    std::vector<PyObject*> none;
    return make_iter(none);
}

// ── Arguments ───────────────────────────────────────────────────────────────

// One optional parameter `pname`, positional or keyword: *out is borrowed or
// nullptr (not given). False with TypeError on any other shape.
bool one_optional(const char* fname, const char* pname, PyObject* const* args,
                  Py_ssize_t nargs, PyObject* kwnames, PyObject** out) {
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    *out = nullptr;
    if (nargs + nkw > 1) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 2 positional arguments but %zd were given", fname,
                     nargs + nkw + 1);
        return false;
    }
    if (nargs == 1) {
        *out = args[0];
        return true;
    }
    if (nkw == 1) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, 0);
        if (PyUnicode_CompareWithASCIIString(k, pname) != 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", fname,
                         k);
            return false;
        }
        *out = args[0];
    }
    return true;
}

// The class (or tuple of classes) `ct` selects: a new reference, Py_None for
// none, nullptr with an error.
PyObject* class_for(PyObject* ct) {
    if (PyLong_CheckExact(ct)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(ct, &overflow);
        if (v == -1 && PyErr_Occurred()) return nullptr;
        if (overflow == 0) {
            for (const Row& r : g_table)
                if (r.tag == v) return Py_NewRef(r.cls);
        }
        return Py_NewRef(Py_None);
    }
    return PyObject_CallOneArg(g_class_for_ct, ct);
}

}  // namespace

// ── GetCombinedConditionPercentage ──────────────────────────────────────────

PyObject* get_combined_condition_percentage(PyObject* self, PyObject*) {
    // GetConditionPercentage's C function (C runtime phase 2 Task 9: native
    // code never calls a patch or a subclass override; the descriptor's
    // receiver is always a ShipSubsystem).
    return subsystems::get_condition_percentage(self, nullptr);
}

// ── The match ───────────────────────────────────────────────────────────────

PyObject* start(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* ct;
    if (!one_optional("StartGetSubsystemMatch", "match_type", args, nargs, kwnames, &ct))
        return nullptr;
    if (ct == nullptr || ct == Py_None) return empty_iter();
    if (!init_names() || !ensure_registered()) return nullptr;
    std::vector<PyObject*> slots;
    slots.reserve(kSlots);
    auto drop = [&slots]() {
        for (PyObject* s : slots) Py_DECREF(s);
    };
    for (std::size_t i = 0; i < kSlots; ++i) {
        PyObject* s = PyObject_GetAttr(self, g_slot_names[i]);
        if (s == nullptr) {
            drop();
            return nullptr;
        }
        slots.push_back(s);
    }
    PyObject* cls = class_for(ct);
    if (cls == nullptr) {
        drop();
        return nullptr;
    }
    std::vector<PyObject*> keep;
    if (cls != Py_None) {
        for (PyObject* s : slots) {
            if (s == Py_None) continue;
            const int r = PyObject_IsInstance(s, cls);
            if (r < 0) {
                for (PyObject* k : keep) Py_DECREF(k);
                Py_DECREF(cls);
                drop();
                return nullptr;
            }
            if (r) keep.push_back(Py_NewRef(s));
        }
    }
    Py_DECREF(cls);
    drop();
    return make_iter(keep);
}

PyObject* next_match(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* it;
    if (!one_optional("GetNextSubsystemMatch", "iterator", args, nargs, kwnames, &it))
        return nullptr;
    if (it == nullptr || it == Py_None) Py_RETURN_NONE;
    PyObject* got;
    if (Py_IS_TYPE(it, g_iter_type)) {
        got = iter_step(it);
    } else {
        if (!PyIter_Check(it)) {
            PyErr_Format(PyExc_TypeError, "'%.200s' object is not an iterator",
                         Py_TYPE(it)->tp_name);
            return nullptr;
        }
        got = PyIter_Next(it);  // StopIteration is cleared: None
    }
    if (got == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        Py_RETURN_NONE;
    }
    return got;
}

PyObject* end(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* it;
    if (!one_optional("EndGetSubsystemMatch", "iterator", args, nargs, kwnames, &it))
        return nullptr;
    Py_RETURN_NONE;
}

// ── Registration ────────────────────────────────────────────────────────────

namespace {

PyObject* register_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "subsystem_match_register(table, class_for_ct)");
        return nullptr;
    }
    if (!PyCallable_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "subsystem_match_register: class_for_ct is not callable");
        return nullptr;
    }
    PyObject* seq = PySequence_Fast(args[0], "subsystem_match_register: table is not a sequence");
    if (seq == nullptr) return nullptr;
    std::vector<Row> rows;
    auto release = [&rows]() {
        for (const Row& r : rows) Py_DECREF(r.cls);
    };
    const Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    for (Py_ssize_t k = 0; k < n; ++k) {
        PyObject* pair = PySequence_Fast_GET_ITEM(seq, k);
        if (!PyTuple_Check(pair) || PyTuple_GET_SIZE(pair) != 2 ||
            !PyLong_CheckExact(PyTuple_GET_ITEM(pair, 0))) {
            PyErr_SetString(PyExc_TypeError,
                            "subsystem_match_register: rows are (int tag, class) pairs");
            release();
            Py_DECREF(seq);
            return nullptr;
        }
        const long long tag = PyLong_AsLongLong(PyTuple_GET_ITEM(pair, 0));
        if (tag == -1 && PyErr_Occurred()) {
            release();
            Py_DECREF(seq);
            return nullptr;
        }
        rows.push_back(Row{tag, Py_NewRef(PyTuple_GET_ITEM(pair, 1))});
    }
    Py_DECREF(seq);
    for (const Row& r : g_table) Py_DECREF(r.cls);
    g_table = std::move(rows);
    Py_XSETREF(g_class_for_ct, Py_NewRef(args[1]));
    g_registered = true;
    Py_RETURN_NONE;
}

PyMethodDef register_def = {
    "subsystem_match_register",
    reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&register_fn)), METH_FASTCALL,
    "subsystem_match_register(table, class_for_ct): hold subsystem_types' CT -> class table "
    "and its subsystem_class_for_ct for StartGetSubsystemMatch (registered at that module's "
    "import)."};

PyType_Slot iter_slots[] = {
    {Py_tp_dealloc, reinterpret_cast<void*>(&iter_dealloc)},
    {Py_tp_traverse, reinterpret_cast<void*>(&iter_traverse)},
    {Py_tp_clear, reinterpret_cast<void*>(&iter_clear)},
    {Py_tp_iter, reinterpret_cast<void*>(&iter_self)},
    {Py_tp_iternext, reinterpret_cast<void*>(&iter_next)},
    {0, nullptr},
};
PyType_Spec iter_spec = {"_dauntless_host.subsystem_match_iterator",
                         static_cast<int>(sizeof(MatchIter)), 0,
                         Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
                         iter_slots};

}  // namespace

void install(pybind11::module_& m) {
    g_iter_type = reinterpret_cast<PyTypeObject*>(PyType_FromSpec(&iter_spec));
    if (g_iter_type == nullptr) throw pybind11::error_already_set();
    if (PyModule_AddObjectRef(m.ptr(), "subsystem_match_iterator",
                              reinterpret_cast<PyObject*>(g_iter_type)) < 0)
        throw pybind11::error_already_set();
    PyObject* f = PyCFunction_New(&register_def, nullptr);
    if (f == nullptr) throw pybind11::error_already_set();
    if (PyModule_AddObject(m.ptr(), "subsystem_match_register", f) < 0) {
        Py_DECREF(f);
        throw pybind11::error_already_set();
    }
}

}  // namespace dauntless::host::subsystem_match
