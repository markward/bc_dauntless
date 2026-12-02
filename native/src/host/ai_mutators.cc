// native/src/host/ai_mutators.cc -- see ai_mutators.h.
#include "ai_mutators.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <algorithm>
#include <cstdint>
#include <exception>
#include <new>
#include <stdexcept>
#include <utility>
#include <vector>

#include "combat_write_apply.h"  // rowobj::borrowed
#include "condition_edges.h"     // instance_method_state (the third twin)
#include "dauntless/combat/mirror.h"
#include "ai_native_objects.h"  // the node members
#include "callout.h"              // gc_freeze.note_growth (by name)
#include "instance_dict.h"       // k1_built_dict
#include "native_base.h"
#include "store_offmain.h"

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

// The method flag's three values (the deleted Python's METHOD_* /
// DAMAGE_EVENT_*: the same numbers).
constexpr std::int64_t kMethodNone = 0, kMethodClass = 1, kMethodAsk = 2;

// ── Module state (made at the extension's import; strong references) ──────
PyObject* g_driver = nullptr;   // ai_driver's module dict (its install)
// ai_driver's US_DONE, read ONCE (the capture's first use, from the globals
// it was handed, as the old body's LOAD_GLOBAL found it) and held; a new
// install drops it. ai_driver binds the name once, at its import, and
// nothing rebinds it (hygiene Task 5 slice 5J census): the held int is the
// one every later lookup would have found.
PyObject* g_us_done = nullptr;
PyObject* g_object_getattribute = nullptr;  // object.__dict__["__getattribute__"]
PyObject* g_unpack[2] = {nullptr, nullptr};  // the 2- / 3-unpack helpers

// THE METHOD-NAME TABLE (Task 20 slice 20-B1; the deleted oracle's
// `_method_ids` / `_method_names`): an exact str -> its id, and the names by id. Process
// lifetime, append-only (never cleared: an id a record holds stays valid for
// the process); an id is the table's size when its name is first seen, so
// the same first-seen order gives the same ids. Written by `method_id` only,
// whose every caller refuses off the main thread first (ai_native_objects.cc
// `main_only`: member_set, SetPreprocessingMethod, the node's __init__).
PyObject* g_method_ids = nullptr;         // dict: exact str -> int
std::vector<PyObject*> g_method_names;    // strong references, by id

struct Names {
    PyObject *ais, *ais_keep, *ais_unnamed, *contained, *conditions, *conditions_keep,
        *conditions_unnamed, *script_instance, *script_instance_keep, *pre_instance,
        *pre_instance_keep, *pre_method, *pre_method_keep, *activated, *activation_failed,
        *activation_error, *status, *edit, *store, *keys, *get, *sort, *key, *name_,
        *ship, *blocks, *dependencies, *dep_objects, *module_name, *us_done, *import_, *builtins_, *modules, *sys, *got_focus, *lost_focus,
        *damage_event, *getattribute, *getattr, *bool_, *len, *get_dunder, *dict_, *mro;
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
                 {&n->us_done, "US_DONE"},
                 {&n->import_, "__import__"},
                 {&n->builtins_, "__builtins__"},
                 {&n->modules, "modules"},
                 {&n->sys, "sys"},
                 {&n->got_focus, "GotFocus"},
                 {&n->lost_focus, "LostFocus"},
                 {&n->damage_event, "DamageEvent"},
                 {&n->getattribute, "__getattribute__"},
                 {&n->getattr, "__getattr__"},
                 {&n->bool_, "__bool__"},
                 {&n->len, "__len__"},
                 {&n->get_dunder, "__get__"},
                 {&n->dict_, "__dict__"},
                 {&n->mro, "__mro__"}};
    for (auto& t : table) {
        *t.slot = PyUnicode_InternFromString(t.text);
        if (*t.slot == nullptr) return nullptr;  // leaked: interpreter init only
    }
    g_n = n;
    return g_n;
}

bool std_meta(PyTypeObject* t) {
    return Py_IS_TYPE(reinterpret_cast<PyObject*>(t), &PyType_Type);
}

// ── The method flags (the R14 rule) ────────────────────────────────────────
// TWINS (change both together; A+B review M-3): this rule (written from
// the deleted Python `_method_flag` / `_class_method_flag`, whose answers
// are recorded test vectors, tests/fixtures/class_fact_vectors.json.gz) and
// condition_edges.cc `instance_method_state` (the edges' narrow NONE
// proof); test_stage910_method_flags.py cross-checks them
// (`_test_method_flags`).
//
// Two C paths: `class_method_flag_c`, for a class (and an attribute's class)
// whose metatype is exactly `type`, reads the MRO with _PyType_Lookup (no
// Python code runs); anything else takes the deleted oracle's statements one
// by one (`class_attr`, `class_method_flag_py`, `method_flag_py`), so a
// metaclass's attribute hooks run as they did in Python and their errors
// propagate.

// The fast path: `_class_method_flag(cls, name)`, or -1 "take the statement
// path" (a metatype other than `type` anywhere it reads).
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

// `_class_attr(cls, name)`: `for klass in cls.__mro__: d = klass.__dict__;
// if name in d: return d[name]`, statement for statement (the attribute
// reads, the iteration, `in` and the item read are the interpreter's own, so
// a metaclass's hooks run and an error propagates). 1 with `*out` a new
// reference, 0 absent (the deleted oracle's _NO_CLASS_ATTR), -1 an error.
//
// A class attribute read by name, but through `__dict__`, `in` and the item
// read, none of which the native-lookup guard counts as a lookup primitive
// (tests/helpers/cpp_lookups.py PRIMS), so neither this function nor the
// statement path that calls it (class_has, class_method_flag_py,
// method_flag_py) is a HELPERS row. A computed `name` reaches it only from
// method_flag -> method_flag_py -> class_method_flag_py; method_flag's
// H(obj, name) row in tests/unit/test_native_lookup_guard.py carries the
// trace. Every other name is a Names literal (`__mro__`, `__getattribute__`,
// `__getattr__`, `__get__`, `__bool__`, `__len__`, damage_event_flag's
// `DamageEvent`). A new caller passing a computed name is invisible to the
// guard: trace it through a function the guard sees, or extend the guard.
int class_attr(PyObject* cls, PyObject* name, const Names* n, PyObject** out) {
    *out = nullptr;
    Ref mro(PyObject_GetAttr(cls, n->mro));
    if (!mro) return -1;
    Ref it(PyObject_GetIter(mro.get()));
    if (!it) return -1;
    for (;;) {
        Ref klass(PyIter_Next(it.get()));
        if (!klass) return PyErr_Occurred() ? -1 : 0;
        Ref d(PyObject_GetAttr(klass.get(), n->dict_));
        if (!d) return -1;
        const int has = PySequence_Contains(d.get(), name);
        if (has < 0) return -1;
        if (has) {
            *out = PyObject_GetItem(d.get(), name);
            return *out != nullptr ? 1 : -1;
        }
    }
}

// `_class_attr(cls, name) is not _NO_CLASS_ATTR`: 1 / 0, -1 an error.
int class_has(PyObject* cls, PyObject* name, const Names* n) {
    PyObject* v = nullptr;
    const int r = class_attr(cls, name, n, &v);
    Py_XDECREF(v);
    return r;
}

// `_class_method_flag(cls, name)`, the statement path: 0 / -1.
int class_method_flag_py(PyObject* cls, PyObject* name, const Names* n, std::int64_t* out) {
    // if (_class_attr(cls, "__getattribute__") is not _OBJECT_GETATTRIBUTE
    //         or _class_attr(cls, "__getattr__") is not _NO_CLASS_ATTR):
    PyObject* ga = nullptr;
    const int r = class_attr(cls, n->getattribute, n, &ga);
    if (r < 0) return -1;
    const bool own = r == 1 && ga == g_object_getattribute;
    Py_XDECREF(ga);
    int ask = own ? class_has(cls, n->getattr, n) : 1;
    if (ask < 0) return -1;
    if (ask) {
        *out = kMethodAsk;
        return 0;
    }
    // attr = _class_attr(cls, name)
    PyObject* a = nullptr;
    const int found = class_attr(cls, name, n, &a);
    if (found < 0) return -1;
    if (found == 0) {
        *out = kMethodNone;
        return 0;
    }
    Ref attr(a);
    if (Py_IS_TYPE(attr.get(), &PyFunction_Type)) {  // type(attr) is _FUNCTION_TYPE
        *out = kMethodClass;
        return 0;
    }
    // if _class_attr(type(attr), "__get__") is not _NO_CLASS_ATTR:
    ask = class_has(reinterpret_cast<PyObject*>(Py_TYPE(attr.get())), n->get_dunder, n);
    if (ask < 0) return -1;
    if (ask) {
        *out = kMethodAsk;
        return 0;
    }
    *out = PyCallable_Check(attr.get()) ? kMethodClass : kMethodNone;
    return 0;
}

// `_method_flag(value, name)`, the statement path: 0 / -1.
int method_flag_py(PyObject* value, PyObject* name, const Names* n, std::int64_t* out) {
    if (value == Py_None) {
        *out = kMethodNone;
        return 0;
    }
    PyObject* cls = reinterpret_cast<PyObject*>(Py_TYPE(value));
    Ref keep(Py_NewRef(cls));
    int ask = class_has(cls, n->bool_, n);
    if (ask == 0) ask = class_has(cls, n->len, n);
    if (ask < 0) return -1;
    if (ask) {
        *out = kMethodAsk;
        return 0;
    }
    return class_method_flag_py(cls, name, n, out);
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
    return method_flag_py(value, name, n, out);
}

// `_damage_event_flag(value)` (value not None): 0 / -1.
int damage_event_flag(PyObject* value, const Names* n, std::int64_t* out) {
    PyObject* cls = reinterpret_cast<PyObject*>(Py_TYPE(value));
    Ref keep(Py_NewRef(cls));
    const std::int64_t f = class_method_flag_c(Py_TYPE(value), n->damage_event, n);
    if (f >= 0) {
        *out = f;
        return 0;
    }
    return class_method_flag_py(cls, n->damage_event, n, out);
}

// `value`'s id in the method-name table: -1 (no error) for a value that is
// not an exact str; else its id, the name appended first when `insert` (the
// deleted oracle's `_method_id`), or KeyError for a name the table has not seen when
// not (the test-only lookup). 0 / -1.
int method_id(PyObject* value, bool insert, std::int64_t* out) {
    *out = -1;
    if (!PyUnicode_CheckExact(value)) return 0;
    // g_method_ids is made by install(), at the extension's import: a lookup
    // writes nothing.
    PyObject* i = PyDict_GetItemWithError(g_method_ids, value);  // exact str key: no Python
    if (i != nullptr) {
        const long long v = PyLong_AsLongLong(i);
        if (v == -1 && PyErr_Occurred()) return -1;
        *out = v;
        return 0;
    }
    if (PyErr_Occurred()) return -1;
    if (!insert) {
        PyErr_SetObject(PyExc_KeyError, value);
        return -1;
    }
    const Py_ssize_t id = PyDict_GET_SIZE(g_method_ids);  // len(_method_ids)
    // Room for the name first, so the dict and the names never disagree.
    try {
        g_method_names.reserve(g_method_names.size() + 1);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return -1;
    }
    Ref fresh(PyLong_FromSsize_t(id));
    if (!fresh) return -1;
    if (PyDict_SetItem(g_method_ids, value, fresh.get()) < 0) return -1;
    g_method_names.push_back(Py_NewRef(value));  // reserved: does not throw
    *out = id;
    return 0;
}

// A node member's read / write (ai_native_objects.h), a name its class
// does not hold as a member through the attribute.
PyObject* member_or_attr(PyObject* ai, PyObject* name) {
    PyObject* v = nullptr;
    const int m = ai_objects::member_get(ai, name, &v);
    if (m < 0) return nullptr;
    if (m > 0) return v;
    return PyObject_GetAttr(ai, name);
}

int member_write(PyObject* ai, PyObject* name, PyObject* value) {
    const int m = ai_objects::member_set(ai, name, value);
    if (m != 0) return m < 0 ? -1 : 0;
    return PyObject_SetAttr(ai, name, value);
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
            Ref ship(member_or_attr(ai, n->ship));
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
    if (member_write(ai, n->contained, last_result.get()) < 0) return -1;
    if (member_write(ai, n->activated, Py_True) < 0) return -1;
    // gc_freeze.note_growth(): our own Python, no C entry; a named callout
    // (callout.h: the module sys.modules holds now, the function read now).
    Ref grown(callout::call_mod("engine.core.gc_freeze", "note_growth", {}));
    return grown ? 0 : -1;
}

// `except Exception as e:` (the header): 0 captured, -1 an error.
int builder_capture(PyObject* ai, PyObject* g, PyObject* e, const Names* n) {
    if (member_write(ai, n->activation_failed, Py_True) < 0) return -1;
    Ref tname(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(e)), n->name_));
    if (!tname) return -1;
    Ref text(PyObject_Str(e));
    if (!text) return -1;
    Ref pair(PyTuple_Pack(2, tname.get(), text.get()));
    if (!pair) return -1;
    if (PyObject_SetAttr(ai, n->activation_error, pair.get()) < 0) return -1;
    if (g_us_done == nullptr) {
        g_us_done = load_global(g, n->us_done, n);
        if (g_us_done == nullptr) return -1;
    }
    Ref done(Py_NewRef(g_us_done));  // a write's Python may re-install
    return member_write(ai, n->status, done.get());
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
    // AB-2 (checkpoint A sweep A10; tracks56 M-5): the thread FIRST, before
    // any block, dependency or builder is read or called.
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (main == 0) {
        PyErr_SetString(PyExc_RuntimeError,
                        "aitree_activate_builder: off the main thread "
                        "(the main thread); nothing was run");
        return nullptr;
    }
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

// THE MAIN-THREAD RULE for the installs (AB-2; A10 fix round 1 m2): 0 on
// the main thread; off it -1 with RuntimeError naming
// `entry`, before the arguments are read and the held globals replaced.
int install_first(const char* entry) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (the main thread); nothing was written",
                 entry);
    return -1;
}

PyObject* py_builder_install(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (install_first("aitree_builder_install") < 0) return nullptr;
    if (nargs != 1 || !PyDict_Check(args[0])) {
        PyErr_SetString(PyExc_TypeError, "aitree_builder_install(driver_globals)");
        return nullptr;
    }
    Py_XSETREF(g_driver, Py_NewRef(args[0]));
    Py_CLEAR(g_us_done);  // read again from the new globals at its first use
    Py_RETURN_NONE;
}

// TEST-ONLY (A+B review M-3; our design): `_test_method_flags(value,
// name)` -> (this file's `method_flag`, condition_edges'
// `instance_method_state`), the two C copies of the deleted oracle's
// `_method_flag` rule, for test_stage910_method_flags.py's cross-check of
// the two against the rule's recorded answers
// (tests/fixtures/class_fact_vectors.json.gz). Runs no Python code unless `method_flag` takes its statement
// path (a non-`type` metatype, whose hooks run, as on its real path).
// Stateless.
PyObject* py_test_method_flags(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError, "_test_method_flags(value, name: str)");
        return nullptr;
    }
    const Names* n = names();
    if (n == nullptr) return nullptr;
    std::int64_t flag = 0;
    if (method_flag(args[0], args[1], n, &flag) < 0) return nullptr;
    const int state = condition_edges::instance_method_state(args[0], args[1]);
    return Py_BuildValue("(Li)", static_cast<long long>(flag), state);
}

// TEST-ONLY (Task 20 slice 20-B1; our design): `_test_method_id(value)` ->
// `value`'s id in the method-name table, -1 for a value that is not an
// exact str, KeyError for a name the table has not seen. A lookup: it never
// inserts (stateless, so it needs no thread check).
PyObject* py_test_method_id(PyObject*, PyObject* value) {
    std::int64_t id = -1;
    if (method_id(value, /*insert=*/false, &id) < 0) return nullptr;
    return PyLong_FromLongLong(id);
}

// TEST-ONLY (Task 20 slice 20-B1; our design): `_test_method_name(id)` ->
// the name the table holds at `id` (`method_name_of`). Stateless.
PyObject* py_test_method_name(PyObject*, PyObject* arg) {
    const long long id = PyLong_AsLongLong(arg);
    if (id == -1 && PyErr_Occurred()) return nullptr;
    return method_name_of(id);
}

PyMethodDef kDefs[] = {
    {"aitree_activate_builder", cxx_errors::meth<&py_activate_builder>(), METH_FASTCALL,
     "aitree_activate_builder(ai): the BuilderAI activation (ai_mutators.h)."},
    {"_test_method_flags", cxx_errors::meth<&py_test_method_flags>(), METH_FASTCALL,
     "_test_method_flags(value, name) -> (method_flag, instance_method_state): "
     "TEST-ONLY, the C twins of the method flag rule (ai_mutators.cc)."},
    {"_test_method_id", cxx_errors::meth<&py_test_method_id>(), METH_O,
     "_test_method_id(value) -> int: TEST-ONLY, value's id in the method-name "
     "table (a lookup; KeyError for an unseen name, -1 for a non-str)."},
    {"_test_method_name", cxx_errors::meth<&py_test_method_name>(), METH_O,
     "_test_method_name(id) -> str: TEST-ONLY, the method-name table's name "
     "at id (ai_mutators.cc)."},
    {"aitree_builder_install", cxx_errors::meth<&py_builder_install>(), METH_FASTCALL,
     "aitree_builder_install(driver_globals): ai_driver's module dict "
     "(engine.appc.ai_driver at import)."},
};

}  // namespace

int activate_builder(PyObject* ai, PyObject* driver_globals) {
    const Names* n = names();
    if (n == nullptr) return -1;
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

int method_flag_of(PyObject* value, const char* name, std::int64_t* out) {
    const Names* n = names();
    if (n == nullptr) return -1;
    Ref nm(PyUnicode_InternFromString(name));
    if (!nm) return -1;
    return method_flag(value, nm.get(), n, out);
}

int damage_event_flag_of(PyObject* value, std::int64_t* out) {
    const Names* n = names();
    if (n == nullptr) return -1;
    return damage_event_flag(value, n, out);
}

int method_id_of(PyObject* value, std::int64_t* out) { return method_id(value, true, out); }

PyObject* method_name_of(std::int64_t id) {
    // `_method_names[id]` (PySequence_GetItem on the list): a negative id
    // counts from the end; out of range is the list's IndexError.
    const auto size = static_cast<std::int64_t>(g_method_names.size());
    const std::int64_t i = id < 0 ? id + size : id;
    if (i < 0 || i >= size) {
        PyErr_SetString(PyExc_IndexError, "list index out of range");
        return nullptr;
    }
    return Py_NewRef(g_method_names[static_cast<std::size_t>(i)]);
}

int install(PyObject* module) {
    const Names* n = names();
    if (n == nullptr) return -1;
    // The module state the install binding used to make (object's
    // `__getattribute__`, the flag's identity test; the unpack helpers).
    if (g_object_getattribute == nullptr) {
        PyObject* ga = _PyType_Lookup(&PyBaseObject_Type, n->getattribute);  // borrowed
        if (ga == nullptr) {
            PyErr_SetString(PyExc_SystemError, "object.__getattribute__ is missing");
            return -1;
        }
        g_object_getattribute = Py_NewRef(ga);
    }
    if (g_method_ids == nullptr) {  // the method-name table (method_id)
        g_method_ids = PyDict_New();
        if (g_method_ids == nullptr) return -1;
    }
    if (g_unpack[0] == nullptr) {
        g_unpack[0] = compile_unpacker("def u2(v):\n    a, b = v\n    return a, b\n", "u2");
        if (g_unpack[0] == nullptr) return -1;
        g_unpack[1] = compile_unpacker("def u3(v):\n    a, b, c = v\n    return a, b, c\n", "u3");
        if (g_unpack[1] == nullptr) return -1;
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

}  // namespace dauntless::host::ai_mutators
