// native/src/host/condition_edges.cc -- see condition_edges.h.
#include "condition_edges.h"

#include <exception>

#include "focus_edges.h"

#include "combat_write_apply.h"  // rowobj: a row's object
#include "dauntless/combat/mirror.h"
#include "getters_internal.h"    // FieldRef, owned_scalar
#include "instance_dict.h"       // k1_built_dict

namespace dauntless::host::condition_edges {
namespace {

namespace cb = dauntless::combat;

// The stock hooks, as engine.appc.ai defined them (aitree_set_stock_hooks,
// native_combat.freeze_stock_hooks; strong, for the process): per verdict
// kind (0 the node's `_on_activated` / `_on_deactivated`, 1 the condition's
// SetActive / SetInactive), per hook value (0 the base class's, 1 the stock
// subclass's), the two methods.
PyObject* g_stock[2][2][2] = {};
PyObject* g_object_getattribute = nullptr;  // object.__dict__["__getattribute__"]
// TGCondition and ConditionScript as defined (strong): ConditionScript's
// super() target is the next definer after it in an instance's MRO.
PyObject* g_tg_type = nullptr;
PyObject* g_cs_type = nullptr;

struct Names {
    PyObject* on_activated;
    PyObject* on_deactivated;
    PyObject* set_active;
    PyObject* set_inactive;
    PyObject* activate;
    PyObject* deactivate;
    PyObject* getattribute;
    PyObject* getattr;
    PyObject* bool_;
    PyObject* len;
    PyObject* instance;
    PyObject* instance_keep;
};
Names* g_names = nullptr;

Names* names() {
    if (g_names != nullptr) return g_names;
    auto* n = new Names{
        PyUnicode_InternFromString("_on_activated"),
        PyUnicode_InternFromString("_on_deactivated"),
        PyUnicode_InternFromString("SetActive"),
        PyUnicode_InternFromString("SetInactive"),
        PyUnicode_InternFromString("Activate"),
        PyUnicode_InternFromString("Deactivate"),
        PyUnicode_InternFromString("__getattribute__"),
        PyUnicode_InternFromString("__getattr__"),
        PyUnicode_InternFromString("__bool__"),
        PyUnicode_InternFromString("__len__"),
        PyUnicode_InternFromString("_instance"),
        PyUnicode_InternFromString("_instance_keep"),
    };
    PyObject* const* all = &n->on_activated;
    for (std::size_t i = 0; i < sizeof(Names) / sizeof(PyObject*); ++i) {
        if (all[i] == nullptr) {
            PyErr_Clear();
            return nullptr;  // leaked: interning failed (out of memory)
        }
    }
    g_names = n;
    return n;
}

}  // namespace

// `_class_attr(t, name)` (native_combat): the MRO lookup, borrowed, or
// nullptr. _PyType_Lookup runs no Python code and sets no error.
PyObject* class_attr(PyTypeObject* t, PyObject* name) { return _PyType_Lookup(t, name); }

// Row `h`'s object, borrowed, or nullptr (no error set): a stale handle, a
// row the table was never told of, or a dead referent.
PyObject* row_object(std::int64_t h) {
    const rowobj::Entry* e = rowobj::entry(h);
    if (e == nullptr) return nullptr;
    // Platform: CPython 3.11 has no PyWeakref_GetRef (3.13+).
    PyObject* o = PyWeakref_GetObject(e->ref);  // borrowed
    if (o == nullptr) {
        PyErr_Clear();
        return nullptr;
    }
    return o == Py_None ? nullptr : o;
}

namespace {

// The next class after ConditionScript in `t`'s MRO that defines `name` (in
// its own dict) is TGCondition, and what it defines is `want` (the frozen
// TGCondition method): ConditionScript's `super().<name>()` would run
// TGCondition's own body (B1 review I-1). No Python code runs (dict reads
// with a str key).
bool super_is_stock(PyTypeObject* t, PyObject* name, PyObject* want) {
    PyObject* mro = t->tp_mro;
    if (mro == nullptr || !PyTuple_Check(mro) || g_cs_type == nullptr || want == nullptr)
        return false;
    const Py_ssize_t len = PyTuple_GET_SIZE(mro);
    Py_ssize_t i = 0;
    while (i < len && PyTuple_GET_ITEM(mro, i) != g_cs_type) ++i;
    for (++i; i < len; ++i) {
        PyObject* klass = PyTuple_GET_ITEM(mro, i);
        // a static type's dict is not tp_dict on 3.12+: none of them
        // defines these names
        PyObject* d = reinterpret_cast<PyTypeObject*>(klass)->tp_dict;
        if (d == nullptr) continue;
        PyObject* v = PyDict_GetItemWithError(d, name);
        if (v == nullptr) {
            if (PyErr_Occurred()) {
                PyErr_Clear();
                return false;
            }
            continue;
        }
        return klass == g_tg_type && v == want;
    }
    return false;
}

// native_combat._hook_kind's verdict `hook` (0 / 1) still holds for `t`:
// `__getattribute__` is object's, both hook methods are exactly the frozen
// stock ones of that verdict, and for ConditionScript's (kind 1, hook 1)
// its super() target is TGCondition's own for both.
bool hook_holds(PyTypeObject* t, int kind, std::int64_t hook, const Names* n) {
    if (hook != 0 && hook != 1) return false;
    PyObject* const* want = g_stock[kind][hook];
    if (want[0] == nullptr || g_object_getattribute == nullptr) return false;
    if (class_attr(t, n->getattribute) != g_object_getattribute) return false;
    PyObject* first = kind == 0 ? n->on_activated : n->set_active;
    PyObject* second = kind == 0 ? n->on_deactivated : n->set_inactive;
    if (class_attr(t, first) != want[0] || class_attr(t, second) != want[1]) return false;
    if (kind == 1 && hook == 1)
        return super_is_stock(t, first, g_stock[1][0][0]) &&
               super_is_stock(t, second, g_stock[1][0][1]);
    return true;
}

}  // namespace

// `o`'s own instance dict has `name` (B1 review M-1: an instance-level hook
// wins over the class's, as Python's attribute lookup lets it). For an AI
// node or a condition: its dict is built at registration (the mirror
// fields), so it is read, never built. No Python code runs.
bool own_dict_has(PyObject* o, PyObject* name) {
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return false;
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == nullptr) PyErr_Clear();
    return v != nullptr;
}

namespace {

// The same for a script instance whose class was just proven to define no
// `name`, no `__getattr__` and object's `__getattribute__` (none_holds): the
// generic lookup then reads only the instance's own attributes (its dict,
// or on 3.11+ its inline values, which this does not build into a dict),
// running no Python code and making no AttributeError (suppressed).
bool own_attr_has(PyObject* o, PyObject* name) {
    PyObject* v = nullptr;
#if PY_VERSION_HEX >= 0x030D0000
    const int r = PyObject_GetOptionalAttr(o, name, &v);
#else
    const int r = _PyObject_LookupAttr(o, name, &v);
#endif
    if (r < 0) PyErr_Clear();
    Py_XDECREF(v);
    return r > 0;
}

// TWINS (change all three together; A+B review M-3): native_combat's
// `_method_flag` / `_class_method_flag` and ai_mutators.cc `method_flag`;
// test_stage910_method_flags.py cross-checks them (`_test_method_flags`).
// native_combat._method_flag(value, name) is METHOD_NONE for an instance of
// `t`, proven the narrow way: no `__bool__` / `__len__`, `__getattribute__`
// object's, no `__getattr__`, and no `name` anywhere in the MRO. (A class
// whose flag is NONE for another reason -- a non-callable `name` -- is not
// proven here, so Python is asked; exact, slower.)
bool none_holds(PyTypeObject* t, PyObject* name, const Names* n) {
    return class_attr(t, n->bool_) == nullptr && class_attr(t, n->len) == nullptr &&
           g_object_getattribute != nullptr &&
           class_attr(t, n->getattribute) == g_object_getattribute &&
           class_attr(t, n->getattr) == nullptr && class_attr(t, name) == nullptr;
}

}  // namespace

bool getattribute_is_objects(PyTypeObject* t) {
    const Names* n = names();
    return n != nullptr && g_object_getattribute != nullptr &&
           class_attr(t, n->getattribute) == g_object_getattribute;
}

int instance_method_state(PyObject* inst, PyObject* name) {
    const Names* n = names();
    if (n == nullptr || !none_holds(Py_TYPE(inst), name, n)) return kStale;
    return own_attr_has(inst, name) ? kOverride : kCurrent;
}

int verdict_state(std::int64_t h, int which, bool on) {
    if (which == kFocus) return focus_edges::verdict_state(h, on);
    const Names* n = names();
    if (n == nullptr) return kStale;
    const cb::Mirror& m = cb::mirror();
    if (which == kNodeHook) {
        const cb::AiNodeRow* r = m.ai_node(h);
        PyObject* o = r != nullptr ? row_object(h) : nullptr;
        if (o == nullptr) return kStale;
        if (own_dict_has(o, on ? n->on_activated : n->on_deactivated)) return kOverride;
        return hook_holds(Py_TYPE(o), 0, r->ain_hook, n) ? kCurrent : kStale;
    }
    const cb::ConditionRow* r = m.condition(h);
    PyObject* o = r != nullptr ? row_object(h) : nullptr;
    if (o == nullptr) return kStale;
    if (which == kCondHook) {
        if (own_dict_has(o, on ? n->set_active : n->set_inactive)) return kOverride;
        return hook_holds(Py_TYPE(o), 1, r->cond_hook, n) ? kCurrent : kStale;
    }
    if (which == kCondSuper)
        return super_is_stock(Py_TYPE(o), on ? n->set_active : n->set_inactive,
                              g_stock[1][0][on ? 0 : 1])
                   ? kCurrent
                   : kStale;
    // kCondInstance: the kept instance (the row says one is set) still has
    // no such method, in its class or its own dict.
    if (r->cond_inst_set != 1) return kStale;
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return kStale;
    PyObject* inst = PyDict_GetItemWithError(d, n->instance_keep);  // str key: no Python
    if (inst == nullptr) {
        PyErr_Clear();
        return kStale;
    }
    return instance_method_state(inst, on ? n->activate : n->deactivate);
}

PyObject* condition_instance(PyObject* cond, std::int64_t h) {
    const Names* n = names();
    if (n == nullptr) return PyErr_NoMemory();
    const cb::ConditionRow* r = cb::mirror().condition(h);
    PyObject* d = k1_built_dict(cond);
    if (r != nullptr && d != nullptr) {
        if (r->cond_inst_set == 0) return Py_NewRef(Py_None);
        if (r->cond_inst_set == 1) {
            PyObject* v = PyDict_GetItemWithError(d, n->instance_keep);
            if (v != nullptr) return Py_NewRef(v);
            if (PyErr_Occurred()) return nullptr;
        }
    }
    return PyObject_GetAttr(cond, n->instance);
}

namespace {

// aitree_set_stock_hooks(ai_on, ai_off, cai_on, cai_off, tg_on, tg_off,
// cs_on, cs_off, TGCondition, ConditionScript): native_combat.
// freeze_stock_hooks's objects, kept.
PyObject* set_stock_hooks(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 10 || !PyType_Check(args[8]) || !PyType_Check(args[9])) {
        PyErr_SetString(PyExc_TypeError,
                        "aitree_set_stock_hooks(ai_on, ai_off, cai_on, cai_off, "
                        "tg_on, tg_off, cs_on, cs_off, TGCondition, ConditionScript)");
        return nullptr;
    }
    if (g_object_getattribute == nullptr) {
        const Names* n = names();
        if (n == nullptr) return PyErr_NoMemory();
        // borrowed; the static type's dict is not tp_dict on 3.12+
        PyObject* ga = _PyType_Lookup(&PyBaseObject_Type, n->getattribute);
        if (ga == nullptr) {
            PyErr_SetString(PyExc_SystemError, "object.__getattribute__ is missing");
            return nullptr;
        }
        g_object_getattribute = Py_NewRef(ga);
    }
    PyObject** flat = &g_stock[0][0][0];
    for (Py_ssize_t i = 0; i < 8; ++i) Py_XSETREF(flat[i], Py_NewRef(args[i]));
    Py_XSETREF(g_tg_type, Py_NewRef(args[8]));
    Py_XSETREF(g_cs_type, Py_NewRef(args[9]));
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"aitree_set_stock_hooks", reinterpret_cast<PyCFunction>(
         reinterpret_cast<void (*)(void)>(&set_stock_hooks)), METH_FASTCALL,
     "aitree_set_stock_hooks(ai_on, ai_off, cai_on, cai_off, tg_on, tg_off, cs_on, "
     "cs_off, TGCondition, ConditionScript): the stock hook methods the edges' native verdict check compares "
     "against (native_combat.freeze_stock_hooks; Stage 9+10 Task B1)."},
};

}  // namespace

int install(PyObject* module) {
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

PyObject* condition_script_type() { return g_cs_type; }

}  // namespace dauntless::host::condition_edges

namespace dauntless::host::method_getters::detail {

namespace {
FieldRef g_cond_active{"engine.appc.ai", "TGCondition", "_active", FieldKind::kScalar};
}  // namespace

// TGCondition.IsActive (Stage 9+10 Task B1): its deleted body `return 1 if
// self._active else 0`, the owned scalar read as is_dead reads `_dead` (the
// row with no Python run where that is the descriptor's answer, else the
// attribute), its truth tested once. No override is looked for (the Appc
// contract).
PyObject* cond_is_active(PyObject* self, PyObject*) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(g_cond_active, self, &row, &obj);
    if (r < 0) return nullptr;
    int t;
    if (r == 1) {
        t = row.type == ScalarType::kFloat ? row.f != 0.0 : row.i != 0;
    } else {
        t = PyObject_IsTrue(obj);
        Py_DECREF(obj);
        if (t < 0) return nullptr;
    }
    return PyLong_FromLong(t);
}

}  // namespace dauntless::host::method_getters::detail
