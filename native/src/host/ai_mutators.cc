// native/src/host/ai_mutators.cc -- see ai_mutators.h.
#include "ai_mutators.h"

#include <algorithm>
#include <cstdint>
#include <exception>
#include <stdexcept>
#include <utility>
#include <vector>

#include "combat_write_apply.h"  // rowobj::borrowed
#include "condition_edges.h"     // instance_method_state (the third twin)
#include "dauntless/combat/mirror.h"
#include "host_bindings.h"       // owned::try_ref_store
#include "instance_dict.h"       // k1_built_dict

namespace dauntless::host::ai_mutators {
namespace {

namespace cb = dauntless::combat;

// A new reference, released at scope exit.
class Ref {
public:
    explicit Ref(PyObject* p = nullptr) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p_(o.p_) { o.p_ = nullptr; }
    Ref& operator=(Ref&& o) noexcept {
        if (this != &o) {
            Py_XDECREF(p_);
            p_ = o.p_;
            o.p_ = nullptr;
        }
        return *this;
    }
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* steal() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_;
};

// native_combat.METHOD_* / DAMAGE_EVENT_* (the same numbers).
constexpr std::int64_t kMethodNone = 0, kMethodClass = 1, kMethodAsk = 2;

// ── Installed state (module lifetime; strong references) ────────────────────
struct Stock {
    PyObject* pl_ais = nullptr;           // PriorityListAI._ais
    PyObject* seq_ais = nullptr;          // SequenceAI._ais
    PyObject* rnd_ais = nullptr;          // RandomAI._ais
    PyObject* pre_contained = nullptr;    // PreprocessingAI._contained_ai
    PyObject* cnd_contained = nullptr;    // ConditionalAI._contained_ai
    PyObject* conditions = nullptr;       // ConditionalAI._conditions
    PyObject* script_instance = nullptr;  // PlainAI._script_instance
    PyObject* pre_instance = nullptr;     // PreprocessingAI._preprocessing_instance
    PyObject* pre_method = nullptr;       // PreprocessingAI._preprocessing_method
    PyObject* activated = nullptr;        // BuilderAI._activated
    PyObject* bag = nullptr;              // engine.appc.ai._AIScriptInstance
};
Stock g_stock;
PyObject* g_nc = nullptr;       // native_combat's module dict
PyObject* g_driver = nullptr;   // ai_driver's module dict
PyObject* g_object_getattribute = nullptr;
PyObject* g_itemgetter0 = nullptr;  // operator.itemgetter(0): the sort key
PyObject* g_unpack[2] = {nullptr, nullptr};  // the 2- / 3-unpack helpers

struct Names {
    PyObject *ais, *ais_keep, *ais_unnamed, *contained, *conditions, *conditions_keep,
        *conditions_unnamed, *script_instance, *script_instance_keep, *pre_instance,
        *pre_instance_keep, *pre_method, *pre_method_keep, *activated, *activation_failed,
        *activation_error, *status, *nslot, *edit, *store, *keys, *get, *sort, *key, *name_,
        *ship, *blocks, *dependencies, *dep_objects, *module_name, *gc_freeze, *note_growth,
        *us_done, *import_, *builtins_, *modules, *sys, *main_ident, *method_flag,
        *damage_event_flag, *method_ids, *method_names, *got_focus, *lost_focus,
        *damage_event, *getattribute, *getattr, *bool_, *len, *get_dunder, *dict_;
};
Names* g_n = nullptr;

const Names* names() {
    if (g_n != nullptr) return g_n;
    auto* n = new Names();
    struct {
        PyObject** slot;
        const char* text;
    } table[] = {{&n->ais, "_ais"},
                 {&n->ais_keep, "_ais_keep"},
                 {&n->ais_unnamed, "_ais_unnamed"},
                 {&n->contained, "_contained_ai"},
                 {&n->conditions, "_conditions"},
                 {&n->conditions_keep, "_conditions_keep"},
                 {&n->conditions_unnamed, "_conditions_unnamed"},
                 {&n->script_instance, "_script_instance"},
                 {&n->script_instance_keep, "_script_instance_keep"},
                 {&n->pre_instance, "_preprocessing_instance"},
                 {&n->pre_instance_keep, "_preprocessing_instance_keep"},
                 {&n->pre_method, "_preprocessing_method"},
                 {&n->pre_method_keep, "_preprocessing_method_keep"},
                 {&n->activated, "_activated"},
                 {&n->activation_failed, "_activation_failed"},
                 {&n->activation_error, "_activation_error"},
                 {&n->status, "_status"},
                 {&n->nslot, "_nslot"},
                 {&n->edit, "edit"},
                 {&n->store, "_store"},
                 {&n->keys, "keys"},
                 {&n->get, "get"},
                 {&n->sort, "sort"},
                 {&n->key, "key"},
                 {&n->name_, "__name__"},
                 {&n->ship, "_ship"},
                 {&n->blocks, "_blocks"},
                 {&n->dependencies, "_dependencies"},
                 {&n->dep_objects, "_dep_objects"},
                 {&n->module_name, "_module_name"},
                 {&n->gc_freeze, "gc_freeze"},
                 {&n->note_growth, "note_growth"},
                 {&n->us_done, "US_DONE"},
                 {&n->import_, "__import__"},
                 {&n->builtins_, "__builtins__"},
                 {&n->modules, "modules"},
                 {&n->sys, "sys"},
                 {&n->main_ident, "_MAIN_IDENT"},
                 {&n->method_flag, "_method_flag"},
                 {&n->damage_event_flag, "_damage_event_flag"},
                 {&n->method_ids, "_method_ids"},
                 {&n->method_names, "_method_names"},
                 {&n->got_focus, "GotFocus"},
                 {&n->lost_focus, "LostFocus"},
                 {&n->damage_event, "DamageEvent"},
                 {&n->getattribute, "__getattribute__"},
                 {&n->getattr, "__getattr__"},
                 {&n->bool_, "__bool__"},
                 {&n->len, "__len__"},
                 {&n->get_dunder, "__get__"},
                 {&n->dict_, "__dict__"}};
    for (auto& t : table) {
        *t.slot = PyUnicode_InternFromString(t.text);
        if (*t.slot == nullptr) return nullptr;  // leaked: interpreter init only
    }
    g_n = n;
    return g_n;
}

// A mirror store's exception as the bindings raise it.
void set_store_error(const std::exception& e) {
    if (dynamic_cast<const std::invalid_argument*>(&e) != nullptr)
        PyErr_SetString(PyExc_ValueError, e.what());
    else
        PyErr_SetString(PyExc_RuntimeError, e.what());
}

int require_installed() {
    if (g_nc != nullptr && g_stock.pl_ais != nullptr) return 0;
    PyErr_SetString(PyExc_RuntimeError,
                    "ai_mutators_install has not run (engine.appc.ai does it)");
    return -1;
}

// native_combat's global `name`, borrowed (nullptr with an error).
PyObject* nc_global(PyObject* name) {
    PyObject* v = PyDict_GetItemWithError(g_nc, name);
    if (v == nullptr && !PyErr_Occurred())
        PyErr_Format(PyExc_RuntimeError, "native_combat.%U is missing", name);
    return v;
}

// This is native_combat's `_MAIN_IDENT` thread: 1 / 0, -1 with an error.
int on_main(const Names* n) {
    PyObject* main = PyDict_GetItemWithError(g_nc, n->main_ident);  // borrowed
    if (main == nullptr) return PyErr_Occurred() ? -1 : 0;
    if (!PyLong_CheckExact(main)) return 0;
    const unsigned long v = PyLong_AsUnsignedLong(main);
    if (v == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
        PyErr_Clear();
        return 0;
    }
    return v == PyThread_get_thread_ident() ? 1 : 0;
}

bool std_meta(PyTypeObject* t) {
    return Py_IS_TYPE(reinterpret_cast<PyObject*>(t), &PyType_Type);
}

// The type checks of a C store (the header): the node's metatype is `type`,
// `name` resolves to `stock`, and it sets (`assign`) / gets (`read`)
// attributes generically. No Python runs.
bool type_proves(PyObject* node, PyObject* name, PyObject* stock, bool assign, bool read) {
    PyTypeObject* t = Py_TYPE(node);
    if (!std_meta(t)) return false;
    if (assign && t->tp_setattro != PyObject_GenericSetAttr) return false;
    if (read && t->tp_getattro != PyObject_GenericGetAttr) return false;
    return stock != nullptr && _PyType_Lookup(t, name) == stock;
}

// The node's live AiNode row and its built instance dict (borrowed), on the
// main thread: 1, 0 (not provable: the descriptors' path), -1 an error.
int node_row(PyObject* node, const Names* n, std::int64_t* h, PyObject** d) {
    PyObject* dict = k1_built_dict(node);
    if (dict == nullptr) return 0;
    PyObject* slot = PyDict_GetItemWithError(dict, n->nslot);  // str key: no Python
    if (slot == nullptr) return PyErr_Occurred() ? -1 : 0;
    if (!PyLong_CheckExact(slot)) return 0;
    int overflow = 0;
    const long long v = PyLong_AsLongLongAndOverflow(slot, &overflow);
    if (overflow != 0 || (v == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return 0;
    }
    if (v < 0 || ((v >> 60) & 7) != static_cast<long long>(cb::Kind::AiNode)) return 0;
    if (cb::mirror().ai_node(v) == nullptr) return 0;  // stale
    const int m = on_main(n);
    if (m <= 0) return m;
    *h = v;
    *d = dict;
    return 1;
}

// native_combat._handle_of(value, <kind>): 1 answered into *out (the
// handle, or -2), 0 not answerable here (a `__dict__` that is not a dict,
// an `_nslot` that is not an exact int64), -1 an error.
int handle_of(PyObject* value, cb::Kind kind, const Names* n, std::int64_t* out) {
    *out = cb::kRefUnrepresentable;
    if (value == Py_None) return 1;  // None has no __dict__
    Ref owned;
    PyObject* d = k1_built_dict(value);
    if (d == nullptr) {
        PyObject* r = nullptr;
#if PY_VERSION_HEX >= 0x030D0000
        const int found = PyObject_GetOptionalAttr(value, n->dict_, &r);
#else
        const int found = _PyObject_LookupAttr(value, n->dict_, &r);
#endif
        if (found < 0) return -1;
        if (found == 0) return 1;  // `getattr(value, "__dict__", None)` is None
        owned = Ref(r);
        if (!PyDict_CheckExact(r)) return 0;
        d = r;
    }
    PyObject* s = PyDict_GetItemWithError(d, n->nslot);
    if (s == nullptr) return PyErr_Occurred() ? -1 : 1;
    if (s == Py_None) return 1;
    if (!PyLong_CheckExact(s)) return 0;
    int overflow = 0;
    const long long v = PyLong_AsLongLongAndOverflow(s, &overflow);
    if (overflow != 0 || (v == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return 0;
    }
    // C++20: >> on a negative is arithmetic, as Python's.
    *out = (v >> 60) == static_cast<long long>(kind) ? v : cb::kRefUnrepresentable;
    return 1;
}

// d.pop(key, None), the popped value released here.
int dict_pop(PyObject* d, PyObject* key) {
    PyObject* v = PyDict_GetItemWithError(d, key);
    if (v == nullptr) return PyErr_Occurred() ? -1 : 0;
    return PyDict_DelItem(d, key);
}

// ── The method flags (native_combat._method_flag's R14 rule) ────────────────
// TWINS (change all three together; A+B review M-3): native_combat's
// `_method_flag` / `_class_method_flag` (the reference) and
// condition_edges.cc `instance_method_state` (the edges' narrow NONE proof);
// test_stage910_method_flags.py cross-checks them (`_test_method_flags`).

// `_class_method_flag(cls, name)`, or -1 "ask Python" (a metatype other
// than `type` anywhere it reads).
std::int64_t class_method_flag_c(PyTypeObject* cls, PyObject* name, const Names* n) {
    if (!std_meta(cls)) return -1;
    if (_PyType_Lookup(cls, n->getattribute) != g_object_getattribute ||
        _PyType_Lookup(cls, n->getattr) != nullptr)
        return kMethodAsk;
    PyObject* attr = _PyType_Lookup(cls, name);
    if (attr == nullptr) return kMethodNone;
    if (Py_IS_TYPE(attr, &PyFunction_Type)) return kMethodClass;
    PyTypeObject* at = Py_TYPE(attr);
    if (!std_meta(at)) return -1;
    if (_PyType_Lookup(at, n->get_dunder) != nullptr) return kMethodAsk;
    return PyCallable_Check(attr) ? kMethodClass : kMethodNone;
}

// Python's flag for `value` (native_combat.<fn>(value[, name])): 0 / -1.
int python_flag(PyObject* fn_name, PyObject* value, PyObject* name, std::int64_t* out) {
    PyObject* fn = nc_global(fn_name);
    if (fn == nullptr) return -1;
    Ref r(name != nullptr ? PyObject_CallFunctionObjArgs(fn, value, name, nullptr)
                          : PyObject_CallOneArg(fn, value));
    if (!r) return -1;
    const long long v = PyLong_AsLongLong(r.get());
    if (v == -1 && PyErr_Occurred()) return -1;
    *out = v;
    return 0;
}

// `_method_flag(value, name)`: 0 / -1.
int method_flag(PyObject* value, PyObject* name, const Names* n, std::int64_t* out) {
    if (value == Py_None) {
        *out = kMethodNone;
        return 0;
    }
    PyTypeObject* cls = Py_TYPE(value);
    if (std_meta(cls)) {
        if (_PyType_Lookup(cls, n->bool_) != nullptr || _PyType_Lookup(cls, n->len) != nullptr) {
            *out = kMethodAsk;
            return 0;
        }
        const std::int64_t f = class_method_flag_c(cls, name, n);
        if (f >= 0) {
            *out = f;
            return 0;
        }
    }
    return python_flag(n->method_flag, value, name, out);
}

// `_damage_event_flag(value)` (value not None): 0 / -1.
int damage_event_flag(PyObject* value, const Names* n, std::int64_t* out) {
    const std::int64_t f = class_method_flag_c(Py_TYPE(value), n->damage_event, n);
    if (f >= 0) {
        *out = f;
        return 0;
    }
    return python_flag(n->damage_event_flag, value, nullptr, out);
}

// `_method_id(value)`: the method-name table's id, appended as Python's.
int method_id(PyObject* value, const Names* n, std::int64_t* out) {
    *out = -1;
    if (!PyUnicode_CheckExact(value)) return 0;
    PyObject* ids = nc_global(n->method_ids);
    if (ids == nullptr) return -1;
    PyObject* names_list = nc_global(n->method_names);
    if (names_list == nullptr) return -1;
    if (!PyDict_CheckExact(ids) || !PyList_CheckExact(names_list)) {
        PyErr_SetString(PyExc_TypeError, "native_combat's method-name table is not a dict / list");
        return -1;
    }
    PyObject* i = PyDict_GetItemWithError(ids, value);  // exact str key
    if (i == nullptr) {
        if (PyErr_Occurred()) return -1;
        Ref fresh(PyLong_FromSsize_t(PyDict_GET_SIZE(ids)));
        if (!fresh) return -1;
        if (PyDict_SetItem(ids, value, fresh.get()) < 0) return -1;
        if (PyList_Append(names_list, value) < 0) return -1;
        i = fresh.get();
        const long long v = PyLong_AsLongLong(i);
        if (v == -1 && PyErr_Occurred()) return -1;
        *out = v;
        return 0;
    }
    const long long v = PyLong_AsLongLong(i);
    if (v == -1 && PyErr_Occurred()) return -1;
    *out = v;
    return 0;
}

int set_i(std::int64_t h, cb::Field f, std::int64_t v) {
    try {
        cb::mirror().set_i(h, f, v);
    } catch (const std::exception& e) {
        set_store_error(e);
        return -1;
    }
    return 0;
}

// ── The child list (`_ais`) ────────────────────────────────────────────────

struct Entry {
    std::int64_t prio = 0;
    Ref prio_obj;  // the int object the entry carries (Python's identity)
    Ref member;
};

// The old statement through the attributes (the descriptors' path).
// Priority: `entries = list(self._ais); entries.append((int(priority),
// child)); entries.sort(key=...); type(self)._ais.edit(self, entries)`.
// Plain: `type(self)._ais.edit(self, tuple(self._ais) + (child,))`.
PyObject* add_child_by_attributes(PyObject* node, PyObject* child, PyObject* priority,
                                  const Names* n) {
    PyObject* type = reinterpret_cast<PyObject*>(Py_TYPE(node));
    if (priority != nullptr) {
        Ref cur(PyObject_GetAttr(node, n->ais));
        if (!cur) return nullptr;
        Ref entries(PySequence_List(cur.get()));
        if (!entries) return nullptr;
        Ref p(PyNumber_Long(priority));
        if (!p) return nullptr;
        Ref pair(PyTuple_Pack(2, p.get(), child));
        if (!pair || PyList_Append(entries.get(), pair.get()) < 0) return nullptr;
        Ref sort(PyObject_GetAttr(entries.get(), n->sort));
        if (!sort) return nullptr;
        Ref kw(Py_BuildValue("{OO}", n->key, g_itemgetter0));
        if (!kw) return nullptr;
        Ref empty(PyTuple_New(0));
        if (!empty) return nullptr;
        Ref sorted(PyObject_Call(sort.get(), empty.get(), kw.get()));
        if (!sorted) return nullptr;
        Ref descr(PyObject_GetAttr(type, n->ais));
        if (!descr) return nullptr;
        return PyObject_CallMethodObjArgs(descr.get(), n->edit, node, entries.get(), nullptr);
    }
    Ref descr(PyObject_GetAttr(type, n->ais));
    if (!descr) return nullptr;
    Ref edit(PyObject_GetAttr(descr.get(), n->edit));
    if (!edit) return nullptr;
    Ref cur(PyObject_GetAttr(node, n->ais));
    if (!cur) return nullptr;
    Ref tup(PySequence_Tuple(cur.get()));
    if (!tup) return nullptr;
    Ref one(PyTuple_Pack(1, child));
    if (!one) return nullptr;
    Ref grown(PySequence_Concat(tup.get(), one.get()));
    if (!grown) return nullptr;
    return PyObject_CallFunctionObjArgs(edit.get(), node, grown.get(), nullptr);
}

// The stock descriptor's own edit of `entries` (C read them; it decides
// what C could not: a refusal, an unanswerable handle). Priority entries are
// sorted by Python's sort first.
PyObject* add_child_tail(PyObject* node, PyObject* descr, std::vector<Entry>& entries,
                         bool priority, const Names* n) {
    Ref list(PyList_New(0));
    if (!list) return nullptr;
    for (Entry& e : entries) {
        Ref item(priority ? PyTuple_Pack(2, e.prio_obj.get(), e.member.get())
                          : Py_NewRef(e.member.get()));
        if (!item || PyList_Append(list.get(), item.get()) < 0) return nullptr;
    }
    Ref value;
    if (priority) {
        Ref sort(PyObject_GetAttr(list.get(), n->sort));
        if (!sort) return nullptr;
        Ref kw(Py_BuildValue("{OO}", n->key, g_itemgetter0));
        if (!kw) return nullptr;
        Ref empty(PyTuple_New(0));
        if (!empty) return nullptr;
        Ref sorted(PyObject_Call(sort.get(), empty.get(), kw.get()));
        if (!sorted) return nullptr;
        value = Ref(Py_NewRef(list.get()));
    } else {
        value = Ref(PyList_AsTuple(list.get()));
        if (!value) return nullptr;
    }
    Ref held(Py_NewRef(descr));
    return PyObject_CallMethodObjArgs(held.get(), n->edit, node, value.get(), nullptr);
}

PyObject* add_child(PyObject* node, PyObject* child, PyObject* priority) {
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return nullptr;
    const bool prio_mode = priority != nullptr;
    PyTypeObject* t = Py_TYPE(node);
    PyObject* descr = std_meta(t) ? _PyType_Lookup(t, n->ais) : nullptr;  // borrowed
    const bool stock = descr != nullptr && (prio_mode ? descr == g_stock.pl_ais
                                                      : (descr == g_stock.seq_ais ||
                                                         descr == g_stock.rnd_ais));
    std::int64_t h = -1;
    PyObject* d = nullptr;
    int row = 0;
    if (stock && t->tp_getattro == PyObject_GenericGetAttr) {
        row = node_row(node, n, &h, &d);
        if (row < 0) return nullptr;
    }
    if (row == 0) return add_child_by_attributes(node, child, priority, n);
    Ref held_descr(Py_NewRef(descr));
    Ref dict(Py_NewRef(d));
    // The read, `self._ais` (OwnedChildList._row_value): the row's handles,
    // each its row object (None when gone), a -2 the next of the side list.
    std::vector<std::int64_t> ids, prios;
    {
        const cb::AiNodeRow* r = cb::mirror().ai_node(h);
        ids = r->ain_ais;
        prios = r->ain_ais_priority;
    }
    std::vector<Entry> entries;
    if (!ids.empty()) {
        PyObject* side = PyDict_GetItemWithError(dict.get(), n->ais_unnamed);
        if (side == nullptr && PyErr_Occurred()) return nullptr;
        // `iter(d.get(side, ()))`
        Ref side_ref(side != nullptr ? Py_NewRef(side) : PyTuple_New(0));
        if (!side_ref) return nullptr;
        Ref it(PyObject_GetIter(side_ref.get()));
        if (!it) return nullptr;
        std::vector<Ref> members;
        for (std::int64_t id : ids) {
            if (id == cb::kRefUnrepresentable) {
                PyObject* m = PyIter_Next(it.get());
                if (m == nullptr) {
                    if (PyErr_Occurred()) return nullptr;
                    m = Py_NewRef(Py_None);
                }
                members.emplace_back(m);
            } else {
                PyObject* o = rowobj::borrowed(id);
                members.emplace_back(Py_NewRef(o != nullptr ? o : Py_None));
            }
        }
        const std::size_t count = prio_mode ? std::min(members.size(), prios.size())
                                            : members.size();
        for (std::size_t i = 0; i < count; ++i) {
            Entry e;
            if (prio_mode) {
                e.prio = prios[i];
                e.prio_obj = Ref(PyLong_FromLongLong(prios[i]));
                if (!e.prio_obj) return nullptr;
            }
            e.member = std::move(members[i]);
            entries.push_back(std::move(e));
        }
    }
    // The new entry: `(int(priority), child)`.
    bool fits = true;
    {
        Entry e;
        e.member = Ref(Py_NewRef(child));
        if (prio_mode) {
            e.prio_obj = Ref(PyNumber_Long(priority));
            if (!e.prio_obj) return nullptr;
            int overflow = 0;
            e.prio = PyLong_AsLongLongAndOverflow(e.prio_obj.get(), &overflow);
            if (e.prio == -1 && PyErr_Occurred()) return nullptr;
            fits = overflow == 0;
        }
        entries.push_back(std::move(e));
    }
    // Everything after int() is proven again: it may have run Python.
    if (!fits) return add_child_tail(node, held_descr.get(), entries, prio_mode, n);
    {
        const int again = node_row(node, n, &h, &d);
        if (again < 0) return nullptr;
        if (again == 0 || d != dict.get())
            return add_child_tail(node, held_descr.get(), entries, prio_mode, n);
    }
    if (prio_mode)
        std::stable_sort(entries.begin(), entries.end(),
                         [](const Entry& a, const Entry& b) { return a.prio < b.prio; });
    std::vector<std::int64_t> new_ids, new_prios;
    new_ids.reserve(entries.size());
    for (const Entry& e : entries) {
        std::int64_t id = -1;
        const int a = handle_of(e.member.get(), cb::Kind::AiNode, n, &id);
        if (a < 0) return nullptr;
        if (a == 0) return add_child_tail(node, held_descr.get(), entries, prio_mode, n);
        new_ids.push_back(id);
        if (prio_mode) new_prios.push_back(e.prio);
    }
    {
        // A member's `__dict__` lookup may have run Python: proven again.
        const int again = node_row(node, n, &h, &d);
        if (again < 0) return nullptr;
        if (again == 0 || d != dict.get())
            return add_child_tail(node, held_descr.get(), entries, prio_mode, n);
    }
    try {
        cb::mirror().set_ai_children(h, new_ids, new_prios, false);  // an EDIT
    } catch (const std::exception&) {
        // Refused (a member's stale handle): nothing written; the
        // descriptor raises its own error.
        return add_child_tail(node, held_descr.get(), entries, prio_mode, n);
    }
    // OwnedChildList._set's dict writes: the name popped, the side list,
    // then the keep (replaced last).
    if (dict_pop(dict.get(), n->ais) < 0) return nullptr;
    Ref unnamed(PyList_New(0));
    if (!unnamed) return nullptr;
    for (std::size_t i = 0; i < entries.size(); ++i)
        if (new_ids[i] == cb::kRefUnrepresentable &&
            PyList_Append(unnamed.get(), entries[i].member.get()) < 0)
            return nullptr;
    if (PyList_GET_SIZE(unnamed.get()) != 0) {
        if (PyDict_SetItem(dict.get(), n->ais_unnamed, unnamed.get()) < 0) return nullptr;
    } else if (dict_pop(dict.get(), n->ais_unnamed) < 0) {
        return nullptr;
    }
    Ref keep(PyTuple_New(static_cast<Py_ssize_t>(entries.size())));
    if (!keep) return nullptr;
    for (std::size_t i = 0; i < entries.size(); ++i) {
        PyObject* item = prio_mode
                             ? PyTuple_Pack(2, entries[i].prio_obj.get(), entries[i].member.get())
                             : Py_NewRef(entries[i].member.get());
        if (item == nullptr) return nullptr;
        PyTuple_SET_ITEM(keep.get(), static_cast<Py_ssize_t>(i), item);
    }
    if (PyDict_SetItem(dict.get(), n->ais_keep, keep.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── `_contained_ai` ─────────────────────────────────────────────────────────

int set_contained_impl(PyObject* node, PyObject* child, const Names* n) {
    PyTypeObject* t = Py_TYPE(node);
    PyObject* descr = std_meta(t) ? _PyType_Lookup(t, n->contained) : nullptr;
    if (descr != nullptr && (descr == g_stock.pre_contained || descr == g_stock.cnd_contained)) {
        Ref held(Py_NewRef(descr));  // the store may run a finaliser
        const int stored = owned::try_ref_store(node, descr, cb::Field::ain_contained,
                                                cb::Kind::AiNode, child);
        if (stored != 0) return stored > 0 ? 0 : -1;
    }
    return PyObject_SetAttr(node, n->contained, child);
}

// ── `_conditions` ───────────────────────────────────────────────────────────

int add_condition_impl(PyObject* node, PyObject* cond, const Names* n) {
    Ref cur(PyObject_GetAttr(node, n->conditions));
    if (!cur) return -1;
    Ref tup(PySequence_Tuple(cur.get()));
    if (!tup) return -1;
    Ref one(PyTuple_Pack(1, cond));
    if (!one) return -1;
    Ref value(PySequence_Concat(tup.get(), one.get()));
    if (!value) return -1;
    std::int64_t h = -1;
    PyObject* d = nullptr;
    int row = 0;
    if (type_proves(node, n->conditions, g_stock.conditions, true, false)) {
        row = node_row(node, n, &h, &d);
        if (row < 0) return -1;
    }
    if (row == 1 && PyTuple_CheckExact(value.get())) {
        Ref dict(Py_NewRef(d));
        const Py_ssize_t count = PyTuple_GET_SIZE(value.get());
        std::vector<std::int64_t> ids;
        ids.reserve(static_cast<std::size_t>(count));
        bool answered = true;
        for (Py_ssize_t i = 0; i < count && answered; ++i) {
            std::int64_t id = -1;
            const int a = handle_of(PyTuple_GET_ITEM(value.get(), i), cb::Kind::Condition, n, &id);
            if (a < 0) return -1;
            answered = a == 1;
            ids.push_back(id);
        }
        const int again = answered ? node_row(node, n, &h, &d) : 0;
        if (again < 0) return -1;
        if (again == 1 && d == dict.get()) {
            bool stored = true;
            try {
                cb::mirror().set_ids(h, cb::Field::ain_conditions, ids);
            } catch (const std::exception&) {
                stored = false;  // nothing written: the descriptor raises
            }
            if (stored) {
                // OwnedRefList._write's dict writes: the name, the side
                // list, the keep (`tuple(values)`).
                if (dict_pop(dict.get(), n->conditions) < 0) return -1;
                Ref unnamed(PyList_New(0));
                if (!unnamed) return -1;
                for (Py_ssize_t i = 0; i < count; ++i)
                    if (ids[static_cast<std::size_t>(i)] == cb::kRefUnrepresentable &&
                        PyList_Append(unnamed.get(), PyTuple_GET_ITEM(value.get(), i)) < 0)
                        return -1;
                if (PyList_GET_SIZE(unnamed.get()) != 0) {
                    if (PyDict_SetItem(dict.get(), n->conditions_unnamed, unnamed.get()) < 0)
                        return -1;
                } else if (dict_pop(dict.get(), n->conditions_unnamed) < 0) {
                    return -1;
                }
                if (count != 0)
                    return PyDict_SetItem(dict.get(), n->conditions_keep, value.get());
                return dict_pop(dict.get(), n->conditions_keep);
            }
        }
        if (PyErr_Occurred()) return -1;
    }
    return PyObject_SetAttr(node, n->conditions, value.get());
}

// ── The kept instances (`_script_instance`, `_preprocessing_instance`) ─────

// OwnedKeptInstance's write of a FOCUS field: the row (presence, address,
// for the preprocessing instance the SelectTarget gate and its latch), the
// name popped and the keep, then the node's focus flags from `value`.
int kept_instance_impl(PyObject* node, bool pre, PyObject* value, const Names* n) {
    PyObject* name = pre ? n->pre_instance : n->script_instance;
    PyObject* other = pre ? n->script_instance : n->pre_instance;
    PyObject* stock = pre ? g_stock.pre_instance : g_stock.script_instance;
    std::int64_t h = -1;
    PyObject* d = nullptr;
    int row = 0;
    // A node declaring both focus fields reads the other one for its flags:
    // the descriptors' path.
    if (type_proves(node, name, stock, true, false) &&
        _PyType_Lookup(Py_TYPE(node), other) == nullptr) {
        row = node_row(node, n, &h, &d);
        if (row < 0) return -1;
    }
    if (row == 0) return PyObject_SetAttr(node, name, value);
    Ref dict(Py_NewRef(d));
    Ref held(Py_NewRef(value));
    std::int64_t gate = kMethodNone;
    if (pre && value != Py_None && damage_event_flag(value, n, &gate) < 0) return -1;
    const bool none = value == Py_None;
    const std::int64_t addr = none ? 0 : static_cast<std::int64_t>(reinterpret_cast<std::uintptr_t>(value));
    if (set_i(h, pre ? cb::Field::ain_pre_inst_set : cb::Field::ain_script_inst_set, none ? 0 : 1) < 0 ||
        set_i(h, pre ? cb::Field::ain_pre_inst_addr : cb::Field::ain_script_inst_addr, addr) < 0)
        return -1;
    if (pre && (set_i(h, cb::Field::ain_pre_inst_damage_event, gate) < 0 ||
                set_i(h, cb::Field::ain_select_latched, 0) < 0))
        return -1;
    if (dict_pop(dict.get(), name) < 0) return -1;
    PyObject* keep_key = pre ? n->pre_instance_keep : n->script_instance_keep;
    if (none) {
        if (dict_pop(dict.get(), keep_key) < 0) return -1;
    } else if (PyDict_SetItem(dict.get(), keep_key, value) < 0) {
        return -1;
    }
    std::int64_t flag = 0;
    if (method_flag(value, n->got_focus, n, &flag) < 0 ||
        set_i(h, cb::Field::ain_focus_got, flag) < 0)
        return -1;
    if (method_flag(value, n->lost_focus, n, &flag) < 0 ||
        set_i(h, cb::Field::ain_focus_lost, flag) < 0)
        return -1;
    return 0;
}

// OwnedKeptMethod.__set__ past its truth test, for a node C did not prove
// (B5 review L2): `d = obj.__dict__; h = d.get("_nslot")`; on the main
// thread with an `_nslot` (stale, of another kind, not an exact int) the
// descriptor's `_row_write(h, value, truth)` with the truth already taken,
// so the method's truth test runs once, then the name popped and the keep;
// else (no `_nslot`, off the main thread) the descriptor's `_store`.
PyObject* dict_get(PyObject* d, PyObject* key, const Names* n);

int method_unproven(PyObject* node, PyObject* value, int truth, const Names* n) {
    static PyObject* const row_write = PyUnicode_InternFromString("_row_write");
    if (row_write == nullptr) return -1;
    Ref dict(PyObject_GetAttr(node, n->dict_));
    if (!dict) return -1;
    Ref slot(dict_get(dict.get(), n->nslot, n));
    if (!slot) return -1;
    if (slot.get() != Py_None) {
        const int m = on_main(n);
        if (m < 0) return -1;
        if (m == 1) {
            Ref t(PyLong_FromLong(truth));
            if (!t) return -1;
            Ref r(PyObject_CallMethodObjArgs(g_stock.pre_method, row_write, slot.get(), value,
                                             t.get(), nullptr));
            if (!r) return -1;
            if (dict_pop(dict.get(), n->pre_method) < 0) return -1;
            if (value == Py_None) return dict_pop(dict.get(), n->pre_method_keep);
            return PyObject_SetItem(dict.get(), n->pre_method_keep, value);
        }
    }
    Ref r(PyObject_CallMethodObjArgs(g_stock.pre_method, n->store, node, value, nullptr));
    return r ? 0 : -1;
}

// OwnedKeptMethod.__set__: the truth test first (a raise writes nothing),
// then the row (presence, truth, the name's id), the name popped and the
// keep; with no row or off the main thread, the descriptor's `_store`.
int method_impl(PyObject* node, PyObject* value, const Names* n) {
    if (!type_proves(node, n->pre_method, g_stock.pre_method, true, false))
        return PyObject_SetAttr(node, n->pre_method, value);
    Ref held(Py_NewRef(value));
    const int truth = PyObject_IsTrue(value);
    if (truth < 0) return -1;
    std::int64_t h = -1;
    PyObject* d = nullptr;
    const int row = node_row(node, n, &h, &d);
    if (row < 0) return -1;
    if (row == 0) return method_unproven(node, value, truth, n);
    Ref dict(Py_NewRef(d));
    std::int64_t id = -1;
    if (set_i(h, cb::Field::ain_pre_method_set, value == Py_None ? 0 : 1) < 0 ||
        set_i(h, cb::Field::ain_pre_method_truth, truth) < 0 || method_id(value, n, &id) < 0 ||
        set_i(h, cb::Field::ain_pre_method_id, id) < 0)
        return -1;
    if (dict_pop(dict.get(), n->pre_method) < 0) return -1;
    if (value == Py_None) return dict_pop(dict.get(), n->pre_method_keep);
    return PyDict_SetItem(dict.get(), n->pre_method_keep, value);
}

// `ai._activated = True` (OwnedScalar(bool): the row's 1).
int set_activated(PyObject* node, const Names* n) {
    std::int64_t h = -1;
    PyObject* d = nullptr;
    int row = 0;
    if (type_proves(node, n->activated, g_stock.activated, true, false)) {
        row = node_row(node, n, &h, &d);
        if (row < 0) return -1;
    }
    if (row == 0) return PyObject_SetAttr(node, n->activated, Py_True);
    return set_i(h, cb::Field::ain_activated, 1);
}

// ── The bindings ────────────────────────────────────────────────────────────

PyObject* py_add_child(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 && nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "ai_add_child(node, child[, priority])");
        return nullptr;
    }
    return add_child(args[0], args[1], nargs == 3 ? args[2] : nullptr);
}

PyObject* py_set_contained(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ai_set_contained(node, child)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return nullptr;
    if (set_contained_impl(args[0], args[1], n) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_add_condition(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ai_add_condition(node, cond)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return nullptr;
    if (add_condition_impl(args[0], args[1], n) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_script_instance(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "ai_set_script_instance(node, inst)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return nullptr;
    if (kept_instance_impl(args[0], false, args[1], n) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_preprocessing(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 && nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "ai_set_preprocessing(node, method[, instance])");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr || require_installed() < 0) return nullptr;
    PyObject* node = args[0];
    if (nargs == 3) {
        if (kept_instance_impl(node, true, args[2], n) < 0) return nullptr;
        if (method_impl(node, args[1], n) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (method_impl(node, args[1], n) < 0) return nullptr;
    Ref bag(PyObject_CallOneArg(g_stock.bag, node));
    if (!bag) return nullptr;
    if (kept_instance_impl(node, true, bag.get(), n) < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── The builder ─────────────────────────────────────────────────────────────

// The body's builtins: its globals' `__builtins__` (a module or a dict),
// borrowed; else the interpreter's.
PyObject* builtins_of(PyObject* g, const Names* n) {
    PyObject* b = PyDict_GetItemWithError(g, n->builtins_);
    if (b == nullptr) {
        if (PyErr_Occurred()) return nullptr;
        return PyEval_GetBuiltins();
    }
    if (PyModule_Check(b)) return PyModule_GetDict(b);
    if (PyDict_Check(b)) return b;
    return PyEval_GetBuiltins();
}

// LOAD_GLOBAL `name` in the body: its globals, then its builtins. New.
PyObject* load_global(PyObject* g, PyObject* name, const Names* n) {
    PyObject* v = PyDict_GetItemWithError(g, name);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    PyObject* b = builtins_of(g, n);
    if (b == nullptr) return nullptr;
    v = PyDict_GetItemWithError(b, name);
    if (v != nullptr) return Py_NewRef(v);
    if (!PyErr_Occurred()) PyErr_Format(PyExc_NameError, "name '%U' is not defined", name);
    return nullptr;
}

// `a, b = v` / `a, b, c = v` into `out` (new references): an exact tuple or
// list of that size here, anything else through the compiled helper (this
// interpreter's own unpack and messages). 0 / -1.
int unpack(PyObject* v, int count, Ref* out) {
    if ((PyTuple_CheckExact(v) && PyTuple_GET_SIZE(v) == count) ||
        (PyList_CheckExact(v) && PyList_GET_SIZE(v) == count)) {
        for (int i = 0; i < count; ++i)
            out[i] = Ref(Py_NewRef(PySequence_Fast_GET_ITEM(v, i)));
        return 0;
    }
    Ref r(PyObject_CallOneArg(g_unpack[count - 2], v));
    if (!r) return -1;
    for (int i = 0; i < count; ++i) out[i] = Ref(Py_NewRef(PyTuple_GET_ITEM(r.get(), i)));
    return 0;
}

// `d.get(key)` on a dict, a new reference (None when absent).
PyObject* dict_get(PyObject* d, PyObject* key, const Names* n) {
    if (PyDict_CheckExact(d)) {
        PyObject* v = PyDict_GetItemWithError(d, key);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
        return Py_NewRef(Py_None);
    }
    return PyObject_CallMethodObjArgs(d, n->get, key, nullptr);
}

// The old body's first statement, `import sys`, outside its `try:` (B5
// review L1): the IMPORT_NAME, the builtins' `__import__` called as a
// function frame calls it. A new reference, or nullptr with the error.
PyObject* import_sys(PyObject* g, const Names* n) {
    PyObject* b = builtins_of(g, n);
    if (b == nullptr) return nullptr;
    PyObject* imp = PyDict_GetItemWithError(b, n->import_);
    if (imp == nullptr) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ImportError, "__import__ not found");
        return nullptr;
    }
    Ref imp_held(Py_NewRef(imp));
    Ref zero(PyLong_FromLong(0));
    if (!zero) return nullptr;
    return PyObject_CallFunctionObjArgs(imp_held.get(), n->sys, g, Py_None, Py_None,
                                        zero.get(), nullptr);
}

// The old body inside its `try:` (the header), `sys` the module its first
// statement imported. 0, or -1 with the error.
int builder_body(PyObject* ai, PyObject* sys, PyObject* g, const Names* n) {
    Ref block_names;
    {
        Ref blocks(PyObject_GetAttr(ai, n->blocks));
        if (!blocks) return -1;
        Ref keys(PyObject_CallMethodNoArgs(blocks.get(), n->keys));
        if (!keys) return -1;
        block_names = Ref(PySequence_List(keys.get()));
        if (!block_names) return -1;
    }
    Ref builder_funcs;
    {
        Ref blocks(PyObject_GetAttr(ai, n->blocks));
        if (!blocks) return -1;
        builder_funcs = Ref(PyObject_CallOneArg(reinterpret_cast<PyObject*>(&PyDict_Type),
                                                blocks.get()));
        if (!builder_funcs) return -1;
    }
    const Py_ssize_t nb = PyList_GET_SIZE(block_names.get());
    auto name_at = [&](Py_ssize_t i) { return PyList_GET_ITEM(block_names.get(), i); };
    // deps_by_block = {n: [] for n in block_names}
    Ref deps(PyDict_New());
    if (!deps) return -1;
    for (Py_ssize_t i = 0; i < nb; ++i) {
        Ref fresh(PyList_New(0));
        if (!fresh || PyDict_SetItem(deps.get(), name_at(i), fresh.get()) < 0) return -1;
    }
    {
        Ref seq(PyObject_GetAttr(ai, n->dependencies));
        if (!seq) return -1;
        Ref it(PyObject_GetIter(seq.get()));
        if (!it) return -1;
        while (PyObject* item = PyIter_Next(it.get())) {
            Ref held(item);
            Ref parts[2];
            if (unpack(item, 2, parts) < 0) return -1;
            Ref fresh(PyList_New(0));
            if (!fresh) return -1;
            PyObject* list = PyDict_SetDefault(deps.get(), parts[0].get(), fresh.get());
            if (list == nullptr) return -1;
            Ref keep(Py_NewRef(list));
            if (PyList_Append(keep.get(), parts[1].get()) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    // dep_objects_by_block = {n: {} for n in block_names}
    Ref objs(PyDict_New());
    if (!objs) return -1;
    for (Py_ssize_t i = 0; i < nb; ++i) {
        Ref fresh(PyDict_New());
        if (!fresh || PyDict_SetItem(objs.get(), name_at(i), fresh.get()) < 0) return -1;
    }
    {
        Ref seq(PyObject_GetAttr(ai, n->dep_objects));
        if (!seq) return -1;
        Ref it(PyObject_GetIter(seq.get()));
        if (!it) return -1;
        while (PyObject* item = PyIter_Next(it.get())) {
            Ref held(item);
            Ref parts[3];
            if (unpack(item, 3, parts) < 0) return -1;
            Ref fresh(PyDict_New());
            if (!fresh) return -1;
            PyObject* d = PyDict_SetDefault(objs.get(), parts[0].get(), fresh.get());
            if (d == nullptr) return -1;
            Ref keep(Py_NewRef(d));
            if (PyObject_SetItem(keep.get(), parts[1].get(), parts[2].get()) < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
    }
    // Each block's dependency list (deps_by_block[n] / .get(child, ())).
    std::vector<Ref> dep_lists;
    std::vector<Py_ssize_t> in_degree;
    for (Py_ssize_t i = 0; i < nb; ++i) {
        PyObject* list = PyObject_GetItem(deps.get(), name_at(i));
        if (list == nullptr) return -1;
        dep_lists.emplace_back(list);
        const Py_ssize_t len = PyObject_Length(list);
        if (len < 0) return -1;
        in_degree.push_back(len);
    }
    // The Kahn sort: a FIFO queue in block_names order.
    std::vector<Py_ssize_t> queue;
    for (Py_ssize_t i = 0; i < nb; ++i)
        if (in_degree[static_cast<std::size_t>(i)] == 0) queue.push_back(i);
    Ref sorted_names(PyList_New(0));
    if (!sorted_names) return -1;
    std::vector<Py_ssize_t> order;
    for (std::size_t head = 0; head < queue.size(); ++head) {
        const Py_ssize_t at = queue[head];
        PyObject* name = name_at(at);
        Ref held(Py_NewRef(name));
        order.push_back(at);
        if (PyList_Append(sorted_names.get(), name) < 0) return -1;
        for (Py_ssize_t c = 0; c < nb; ++c) {
            const int in = PySequence_Contains(dep_lists[static_cast<std::size_t>(c)].get(), name);
            if (in < 0) return -1;
            if (in == 1 && --in_degree[static_cast<std::size_t>(c)] == 0) queue.push_back(c);
        }
    }
    if (PyList_GET_SIZE(sorted_names.get()) != nb) {
        Ref unresolved(PyList_New(0));
        if (!unresolved) return -1;
        for (Py_ssize_t i = 0; i < nb; ++i) {
            const int in = PySequence_Contains(sorted_names.get(), name_at(i));
            if (in < 0) return -1;
            if (in == 0 && PyList_Append(unresolved.get(), name_at(i)) < 0) return -1;
        }
        Ref msg(PyUnicode_FromFormat("cyclic dependency in BuilderAI: %S", unresolved.get()));
        if (msg) PyErr_SetObject(PyExc_RuntimeError, msg.get());
        return -1;
    }
    // mod = sys.modules.get(ai._module_name); else __import__(...)
    Ref mod;
    {
        Ref modules(PyObject_GetAttr(sys, n->modules));
        if (!modules) return -1;
        Ref mname(PyObject_GetAttr(ai, n->module_name));
        if (!mname) return -1;
        mod = Ref(dict_get(modules.get(), mname.get(), n));
        if (!mod) return -1;
        if (mod.get() == Py_None) {
            Ref import_fn(load_global(g, n->import_, n));
            if (!import_fn) return -1;
            Ref again(PyObject_GetAttr(ai, n->module_name));
            if (!again) return -1;
            mod = Ref(PyObject_CallOneArg(import_fn.get(), again.get()));
            if (!mod) return -1;
        }
    }
    Ref results(PyDict_New());
    if (!results) return -1;
    for (Py_ssize_t at : order) {
        PyObject* name = name_at(at);
        Ref held_name(Py_NewRef(name));
        Ref func_name(PyObject_GetItem(builder_funcs.get(), name));
        if (!func_name) return -1;
        PyObject* fn_raw = nullptr;
#if PY_VERSION_HEX >= 0x030D0000
        const int found = PyObject_GetOptionalAttr(mod.get(), func_name.get(), &fn_raw);
#else
        const int found = _PyObject_LookupAttr(mod.get(), func_name.get(), &fn_raw);
#endif
        if (found < 0) return -1;
        Ref fn(found ? fn_raw : Py_NewRef(Py_None));
        if (fn.get() == Py_None) {
            Ref mname(PyObject_GetAttr(ai, n->module_name));
            if (!mname) return -1;
            Ref msg(PyUnicode_FromFormat("module %R has no function %R", mname.get(),
                                         func_name.get()));
            if (msg) PyErr_SetObject(PyExc_AttributeError, msg.get());
            return -1;
        }
        // dep_args = [results[d] for d in deps_by_block[name]]
        Ref dep_list(PyObject_GetItem(deps.get(), name));
        if (!dep_list) return -1;
        Ref args(PyList_New(0));
        if (!args) return -1;
        {
            Ref it(PyObject_GetIter(dep_list.get()));
            if (!it) return -1;
            std::vector<Ref> dep_args;
            while (PyObject* dname = PyIter_Next(it.get())) {
                Ref hd(dname);
                PyObject* r = PyObject_GetItem(results.get(), dname);
                if (r == nullptr) return -1;
                dep_args.emplace_back(r);
            }
            if (PyErr_Occurred()) return -1;
            // fn(ai._ship, *dep_args, **kwargs): the ship read after the
            // dependency list is built (the comprehension is its own
            // statement), the kwargs a fresh dict (DICT_MERGE).
            Ref kwargs_src(dict_get(objs.get(), name, n));
            if (!kwargs_src) return -1;
            if (kwargs_src.get() == Py_None) kwargs_src = Ref(PyDict_New());
            if (!kwargs_src) return -1;
            Ref ship(PyObject_GetAttr(ai, n->ship));
            if (!ship) return -1;
            if (PyList_Append(args.get(), ship.get()) < 0) return -1;
            for (Ref& a : dep_args)
                if (PyList_Append(args.get(), a.get()) < 0) return -1;
            Ref call_args(PyList_AsTuple(args.get()));
            if (!call_args) return -1;
            Ref kwargs(PyDict_New());
            if (!kwargs) return -1;
            if (PyDict_Merge(kwargs.get(), kwargs_src.get(), 1) < 0) return -1;
            Ref result(PyObject_Call(fn.get(), call_args.get(), kwargs.get()));
            if (!result) return -1;
            if (PyDict_SetItem(results.get(), name, result.get()) < 0) return -1;
        }
    }
    // last = sorted_names[-1] if sorted_names else None
    Ref last(nb != 0 ? Py_NewRef(PyList_GET_ITEM(sorted_names.get(), nb - 1)) : Py_NewRef(Py_None));
    Ref last_result(Py_NewRef(Py_None));
    if (last.get() != Py_None) {
        const int truth = PyObject_IsTrue(last.get());
        if (truth < 0) return -1;
        if (truth) {
            last_result = Ref(dict_get(results.get(), last.get(), n));
            if (!last_result) return -1;
        }
    }
    if (last_result.get() == Py_None) {
        Ref msg(PyUnicode_FromFormat("BuilderAI root block %R returned None", last.get()));
        if (msg) PyErr_SetObject(PyExc_RuntimeError, msg.get());
        return -1;
    }
    if (set_contained_impl(ai, last_result.get(), n) < 0) return -1;
    if (set_activated(ai, n) < 0) return -1;
    Ref gcf(load_global(g, n->gc_freeze, n));
    if (!gcf) return -1;
    Ref grown(PyObject_CallMethodNoArgs(gcf.get(), n->note_growth));
    return grown ? 0 : -1;
}

// `except Exception as e:` (the header): 0 captured, -1 an error.
int builder_capture(PyObject* ai, PyObject* g, PyObject* e, const Names* n) {
    if (PyObject_SetAttr(ai, n->activation_failed, Py_True) < 0) return -1;
    Ref tname(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(e)), n->name_));
    if (!tname) return -1;
    Ref text(PyObject_Str(e));
    if (!text) return -1;
    Ref pair(PyTuple_Pack(2, tname.get(), text.get()));
    if (!pair) return -1;
    if (PyObject_SetAttr(ai, n->activation_error, pair.get()) < 0) return -1;
    Ref done(load_global(g, n->us_done, n));
    if (!done) return -1;
    return PyObject_SetAttr(ai, n->status, done.get());
}

PyObject* compile_unpacker(const char* src, const char* fn) {
    Ref globals(PyDict_New());
    if (!globals) return nullptr;
    Ref modname(PyUnicode_FromString("_dauntless_host"));
    if (!modname ||
        PyDict_SetItemString(globals.get(), "__builtins__", PyEval_GetBuiltins()) < 0 ||
        PyDict_SetItemString(globals.get(), "__name__", modname.get()) < 0)
        return nullptr;
    Ref r(PyRun_String(src, Py_file_input, globals.get(), globals.get()));
    if (!r) return nullptr;
    PyObject* f = PyDict_GetItemString(globals.get(), fn);
    if (f == nullptr) {
        PyErr_SetString(PyExc_SystemError, "ai_mutators: the unpack helper did not compile");
        return nullptr;
    }
    return Py_NewRef(f);
}

PyObject* py_activate_builder(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "aitree_activate_builder(ai)");
        return nullptr;
    }
    if (g_driver == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "aitree_builder_install has not run (engine.appc.ai_driver does it)");
        return nullptr;
    }
    Ref g(Py_NewRef(g_driver));
    if (activate_builder(args[0], g.get()) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_mutators_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyDict_Check(args[0]) || !PyDict_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "ai_mutators_install(stock, native_combat_globals)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr) return nullptr;
    struct {
        PyObject** slot;
        const char* key;
    } table[] = {{&g_stock.pl_ais, "pl_ais"},
                 {&g_stock.seq_ais, "seq_ais"},
                 {&g_stock.rnd_ais, "rnd_ais"},
                 {&g_stock.pre_contained, "pre_contained"},
                 {&g_stock.cnd_contained, "cnd_contained"},
                 {&g_stock.conditions, "conditions"},
                 {&g_stock.script_instance, "script_instance"},
                 {&g_stock.pre_instance, "pre_instance"},
                 {&g_stock.pre_method, "pre_method"},
                 {&g_stock.activated, "activated"},
                 {&g_stock.bag, "bag"}};
    for (auto& t : table) {
        PyObject* v = PyDict_GetItemString(args[0], t.key);  // borrowed
        if (v == nullptr) {
            PyErr_Format(PyExc_KeyError, "ai_mutators_install: no %s", t.key);
            return nullptr;
        }
        Py_XSETREF(*t.slot, Py_NewRef(v));
    }
    Py_XSETREF(g_nc, Py_NewRef(args[1]));
    if (g_object_getattribute == nullptr) {
        PyObject* ga = _PyType_Lookup(&PyBaseObject_Type, n->getattribute);  // borrowed
        if (ga == nullptr) {
            PyErr_SetString(PyExc_SystemError, "object.__getattribute__ is missing");
            return nullptr;
        }
        g_object_getattribute = Py_NewRef(ga);
    }
    if (g_itemgetter0 == nullptr) {
        Ref op(PyImport_ImportModule("operator"));
        if (!op) return nullptr;
        Ref ig(PyObject_GetAttrString(op.get(), "itemgetter"));
        if (!ig) return nullptr;
        Ref zero(PyLong_FromLong(0));
        if (!zero) return nullptr;
        g_itemgetter0 = PyObject_CallOneArg(ig.get(), zero.get());
        if (g_itemgetter0 == nullptr) return nullptr;
    }
    if (g_unpack[0] == nullptr) {
        g_unpack[0] = compile_unpacker("def u2(v):\n    a, b = v\n    return a, b\n", "u2");
        if (g_unpack[0] == nullptr) return nullptr;
        g_unpack[1] = compile_unpacker("def u3(v):\n    a, b, c = v\n    return a, b, c\n", "u3");
        if (g_unpack[1] == nullptr) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_builder_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1 || !PyDict_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "aitree_builder_install(driver_globals)");
        return nullptr;
    }
    Py_XSETREF(g_driver, Py_NewRef(args[0]));
    Py_RETURN_NONE;
}

// TEST-ONLY (A+B review M-3; our design): `_test_method_flags(value,
// name)` -> (this file's `method_flag`, condition_edges'
// `instance_method_state`), the two C copies of native_combat's
// `_method_flag` rule, for test_stage910_method_flags.py's cross-check of
// all three. Runs no Python code unless `method_flag` hands a non-`type`
// metatype to Python (as on its real path).
PyObject* py_test_method_flags(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "_test_method_flags(value, name: str)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr) return nullptr;
    if (require_installed() < 0) return nullptr;
    std::int64_t flag = 0;
    if (method_flag(args[0], args[1], n, &flag) < 0) return nullptr;
    const int state = condition_edges::instance_method_state(args[0], args[1]);
    return Py_BuildValue("(Li)", static_cast<long long>(flag), state);
}

template <PyObject* (*F)(PyObject*, PyObject* const*, Py_ssize_t)>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(F));
}

PyMethodDef kDefs[] = {
    {"ai_add_child", fast<py_add_child>(), METH_FASTCALL,
     "ai_add_child(node, child[, priority]): AddAI's edit of the owned `_ais` "
     "(ai_mutators.h)."},
    {"ai_set_contained", fast<py_set_contained>(), METH_FASTCALL,
     "ai_set_contained(node, child): `node._contained_ai = child` (ai_mutators.h)."},
    {"ai_add_condition", fast<py_add_condition>(), METH_FASTCALL,
     "ai_add_condition(node, cond): AddCondition's write of the owned `_conditions` "
     "(ai_mutators.h)."},
    {"ai_set_script_instance", fast<py_set_script_instance>(), METH_FASTCALL,
     "ai_set_script_instance(node, inst): `node._script_instance = inst` "
     "(ai_mutators.h)."},
    {"ai_set_preprocessing", fast<py_set_preprocessing>(), METH_FASTCALL,
     "ai_set_preprocessing(node, method[, instance]): SetPreprocessingMethod's field "
     "writes (ai_mutators.h)."},
    {"aitree_activate_builder", fast<py_activate_builder>(), METH_FASTCALL,
     "aitree_activate_builder(ai): the BuilderAI activation (ai_mutators.h)."},
    {"ai_mutators_install", fast<py_mutators_install>(), METH_FASTCALL,
     "ai_mutators_install(stock, native_combat_globals): the stock descriptors the "
     "mutators prove against (engine.appc.ai at import)."},
    {"_test_method_flags", fast<py_test_method_flags>(), METH_FASTCALL,
     "_test_method_flags(value, name) -> (method_flag, instance_method_state): "
     "TEST-ONLY, the C twins of native_combat._method_flag (ai_mutators.cc)."},
    {"aitree_builder_install", fast<py_builder_install>(), METH_FASTCALL,
     "aitree_builder_install(driver_globals): ai_driver's module dict "
     "(engine.appc.ai_driver at import)."},
};

}  // namespace

int activate_builder(PyObject* ai, PyObject* driver_globals) {
    const Names* n = names();
    if (n == nullptr) return -1;
    if (require_installed() < 0) return -1;
    Ref held(Py_NewRef(ai));
    // import sys   (first, outside the try: its error propagates)
    Ref sys(import_sys(driver_globals, n));
    if (!sys) return -1;
    if (builder_body(ai, sys.get(), driver_globals, n) == 0) return 0;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;  // a BaseException
    PyObject *type = nullptr, *value = nullptr, *tb = nullptr;
    PyErr_Fetch(&type, &value, &tb);
    PyErr_NormalizeException(&type, &value, &tb);
    Ref t(type), e(value), trace(tb);
    if (trace && PyException_SetTraceback(e.get(), trace.get()) < 0) return -1;
    // The capture runs as an except block: `e` is the handled exception.
    PyObject* prev = PyErr_GetHandledException();  // new reference or nullptr
    PyErr_SetHandledException(e.get());
    const int rc = builder_capture(ai, driver_globals, e.get(), n);
    PyErr_SetHandledException(prev);
    Py_XDECREF(prev);
    return rc;
}

int install(PyObject* module) {
    if (names() == nullptr) return -1;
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

}  // namespace dauntless::host::ai_mutators
