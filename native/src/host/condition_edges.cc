// native/src/host/condition_edges.cc -- see condition_edges.h.
#include "condition_edges.h"

#include "focus_edges.h"

#include "combat_write_apply.h"  // rowobj: a row's object
#include "dauntless/combat/mirror.h"
#include "instance_dict.h"       // k1_built_dict

namespace dauntless::host::condition_edges {
namespace {

namespace cb = dauntless::combat;

struct Names {
    PyObject* activate;
    PyObject* deactivate;
    PyObject* getattribute;
    PyObject* getattr;
    PyObject* bool_;
    PyObject* len;
    PyObject* instance;
};
Names* g_names = nullptr;
PyObject* g_object_getattribute = nullptr;  // object's __getattribute__, borrowed

Names* names() {
    if (g_names != nullptr) return g_names;
    auto* n = new Names{
        PyUnicode_InternFromString("Activate"),
        PyUnicode_InternFromString("Deactivate"),
        PyUnicode_InternFromString("__getattribute__"),
        PyUnicode_InternFromString("__getattr__"),
        PyUnicode_InternFromString("__bool__"),
        PyUnicode_InternFromString("__len__"),
        PyUnicode_InternFromString("_instance"),
    };
    PyObject* const* all = &n->activate;
    for (std::size_t i = 0; i < sizeof(Names) / sizeof(PyObject*); ++i) {
        if (all[i] == nullptr) {
            PyErr_Clear();
            return nullptr;  // leaked: interning failed (out of memory)
        }
    }
    // borrowed: object's type dict holds it for the process (the static
    // type's dict is not tp_dict on 3.12+; _PyType_Lookup reads it)
    g_object_getattribute = _PyType_Lookup(&PyBaseObject_Type, n->getattribute);
    g_names = n;
    return n;
}

}  // namespace

// The oracle's `_class_attr(t, name)` (tests/helpers/method_flag_oracle.py)
// read from the type's own MRO: the lookup, borrowed, or nullptr. _PyType_Lookup runs no Python code and sets no error.
PyObject* class_attr(PyTypeObject* t, PyObject* name) { return _PyType_Lookup(t, name); }

// Row `h`'s object, borrowed, or nullptr (no error set): a stale handle, a
// row the table was never told of, or a dead referent.
PyObject* row_object(std::int64_t h) {
    const rowobj::Entry* e = rowobj::entry(h);
    if (e == nullptr) return nullptr;
    return rowobj::referent(e);  // borrowed
}

// `o`'s own instance dict has `name`. For an AI node or a condition: its
// dict is built at registration (the mirror fields), so it is read, never
// built. No Python code runs.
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

// TWINS (change all three together; A+B review M-3): the frozen oracle's
// `_method_flag` / `_class_method_flag` (tests/helpers/
// method_flag_oracle.py) and ai_mutators.cc `method_flag`;
// test_stage910_method_flags.py cross-checks them (`_test_method_flags`).
// `_method_flag(value, name)` is METHOD_NONE for an instance of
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

int instance_method_state(PyObject* inst, PyObject* name) {
    const Names* n = names();
    if (n == nullptr || !none_holds(Py_TYPE(inst), name, n)) return kStale;
    return own_attr_has(inst, name) ? kOverride : kCurrent;
}

int verdict_state(std::int64_t h, int which, bool on) {
    if (which == kFocus) return focus_edges::verdict_state(h, on);
    const Names* n = names();
    if (n == nullptr || which != kCondInstance) return kStale;
    const cb::ConditionRow* r = cb::mirror().condition(h);
    PyObject* o = r != nullptr ? row_object(h) : nullptr;
    if (o == nullptr) return kStale;
    // kCondInstance: the kept instance (the row says one is set) still has
    // no such method, in its class or its own dict.
    if (r->cond_inst_set != 1) return kStale;
    PyObject* d = k1_built_dict(o);
    if (d == nullptr) return kStale;
    PyObject* inst = PyDict_GetItemWithError(d, n->instance);  // str key: no Python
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
            PyObject* v = PyDict_GetItemWithError(d, n->instance);
            if (v != nullptr) return Py_NewRef(v);
            if (PyErr_Occurred()) return nullptr;
        }
    }
    return PyObject_GetAttr(cond, n->instance);
}

}  // namespace dauntless::host::condition_edges
