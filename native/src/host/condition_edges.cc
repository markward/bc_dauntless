// native/src/host/condition_edges.cc -- see condition_edges.h.
#include "condition_edges.h"

#include <exception>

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

// native_combat._hook_kind's verdict `hook` (0 / 1) still holds for `t`:
// `__getattribute__` is object's, and both hook methods are exactly the
// frozen stock ones of that verdict.
bool hook_holds(PyTypeObject* t, int kind, std::int64_t hook, const Names* n) {
    if (hook != 0 && hook != 1) return false;
    PyObject* const* want = g_stock[kind][hook];
    if (want[0] == nullptr || g_object_getattribute == nullptr) return false;
    if (class_attr(t, n->getattribute) != g_object_getattribute) return false;
    PyObject* first = kind == 0 ? n->on_activated : n->set_active;
    PyObject* second = kind == 0 ? n->on_deactivated : n->set_inactive;
    return class_attr(t, first) == want[0] && class_attr(t, second) == want[1];
}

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

bool verdict_current(std::int64_t h, int which, bool on) {
    const Names* n = names();
    if (n == nullptr) return false;
    const cb::Mirror& m = cb::mirror();
    if (which == kNodeHook) {
        const cb::AiNodeRow* r = m.ai_node(h);
        PyObject* o = r != nullptr ? row_object(h) : nullptr;
        return o != nullptr && hook_holds(Py_TYPE(o), 0, r->ain_hook, n);
    }
    const cb::ConditionRow* r = m.condition(h);
    PyObject* o = r != nullptr ? row_object(h) : nullptr;
    if (o == nullptr) return false;
    if (which == kCondHook) return hook_holds(Py_TYPE(o), 1, r->cond_hook, n);
    // kCondInstance: the kept instance (the row says one is set) still has
    // no such method.
    if (r->cond_inst_set != 1) return false;
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return false;
    PyObject* inst = PyDict_GetItemWithError(d, n->instance_keep);  // str key: no Python
    if (inst == nullptr) {
        PyErr_Clear();
        return false;
    }
    return none_holds(Py_TYPE(inst), on ? n->activate : n->deactivate, n);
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
// cs_on, cs_off): native_combat.freeze_stock_hooks's objects, kept.
PyObject* set_stock_hooks(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 8) {
        PyErr_SetString(PyExc_TypeError,
                        "aitree_set_stock_hooks(ai_on, ai_off, cai_on, cai_off, "
                        "tg_on, tg_off, cs_on, cs_off)");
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
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"aitree_set_stock_hooks", reinterpret_cast<PyCFunction>(
         reinterpret_cast<void (*)(void)>(&set_stock_hooks)), METH_FASTCALL,
     "aitree_set_stock_hooks(ai_on, ai_off, cai_on, cai_off, tg_on, tg_off, cs_on, "
     "cs_off): the stock hook methods the edges' native verdict check compares "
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
