// native/src/host/set_members.cc -- see set_members.h.
#include "set_members.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

namespace dauntless::host::set_members {

namespace {

constexpr const char* kReadOnly =
    "a set's members are read-only: only SetClass's membership doors "
    "(AddObjectToSet, RemoveObjectFromSet, DeleteObjectFromSet) write them";

PyObject* refuse(PyObject* /*self*/, PyObject* /*args*/, PyObject* /*kwargs*/) {
    PyErr_SetString(PyExc_TypeError, kReadOnly);
    return nullptr;
}

int refuse_ass(PyObject* /*self*/, PyObject* /*key*/, PyObject* /*value*/) {
    PyErr_SetString(PyExc_TypeError, kReadOnly);
    return -1;
}

PyObject* refuse_ior(PyObject* /*self*/, PyObject* /*other*/) {
    PyErr_SetString(PyExc_TypeError, kReadOnly);
    return nullptr;
}

// dict.__init__ merges its argument in C, around __setitem__: no argument
// is accepted (an empty call is the construction SetClass.__init__ makes).
int init(PyObject* /*self*/, PyObject* args, PyObject* kwargs) {
    if (PyTuple_GET_SIZE(args) != 0 || (kwargs != nullptr && PyDict_GET_SIZE(kwargs) != 0)) {
        PyErr_SetString(PyExc_TypeError, "SetMembers() takes no arguments");
        return -1;
    }
    return 0;
}

#define DAUNTLESS_REFUSE(name)                                    \
    {name, cxx_errors::meth<&refuse>(), METH_VARARGS | METH_KEYWORDS, \
     "Refused: SetMembers is read-only."}

PyMethodDef g_methods[] = {
    DAUNTLESS_REFUSE("pop"),
    DAUNTLESS_REFUSE("popitem"),
    DAUNTLESS_REFUSE("clear"),
    DAUNTLESS_REFUSE("update"),
    DAUNTLESS_REFUSE("setdefault"),
    DAUNTLESS_REFUSE("__reduce__"),
    DAUNTLESS_REFUSE("__reduce_ex__"),
    {nullptr, nullptr, 0, nullptr},
};

#undef DAUNTLESS_REFUSE

PyMappingMethods g_mapping = {
    nullptr,     // mp_length: dict's (inherited)
    nullptr,     // mp_subscript: dict's (inherited)
    cxx_errors::guarded<&refuse_ass>,  // mp_ass_subscript: __setitem__ / __delitem__
};

PyNumberMethods g_number = [] {
    PyNumberMethods n{};
    n.nb_inplace_or = cxx_errors::guarded<&refuse_ior>;  // nb_or (m | x, a plain dict) inherited
    return n;
}();

// _set_members_copy(members, cls): a new `cls` (SetMembers or a subtype)
// holding `members`' items in order. Test-only (tests rebind `_objects` to
// a counting subclass); the engine never calls it.
PyObject* copy_fn(PyObject* /*module*/, PyObject* args) {
    PyObject* members = nullptr;
    PyObject* cls = nullptr;
    if (!PyArg_ParseTuple(args, "OO:_set_members_copy", &members, &cls)) return nullptr;
    PyTypeObject* t = type();
    if (t == nullptr) return nullptr;
    if (!PyType_Check(cls) ||
        !PyType_IsSubtype(reinterpret_cast<PyTypeObject*>(cls), t)) {
        PyErr_SetString(PyExc_TypeError,
                        "_set_members_copy: cls must be SetMembers or a subclass");
        return nullptr;
    }
    PyObject* out = PyObject_CallNoArgs(cls);
    if (out == nullptr) return nullptr;
    if (!check(out)) {
        Py_DECREF(out);
        PyErr_SetString(PyExc_TypeError, "_set_members_copy: cls() is not a SetMembers");
        return nullptr;
    }
    if (PyDict_Merge(out, members, 1) < 0) {  // PyDict_*: past the refusal
        Py_DECREF(out);
        return nullptr;
    }
    return out;
}

PyMethodDef g_copy_def = {
    "_set_members_copy", cxx_errors::meth<&copy_fn>(), METH_VARARGS,
    "_set_members_copy(members, cls): a new cls (SetMembers or a subclass) "
    "holding members' items in order. Test-only."};

}  // namespace

PyTypeObject* type() {
    // Value-initialised (every slot null), then PyVarObject_HEAD_INIT's one
    // field set by hand: a brace list naming only the header leaves the
    // other members to -Wmissing-field-initializers (host_bindings.cc's
    // token_type does the same).
    static PyTypeObject t{};
    static bool ready = false;
    if (!ready) {
        Py_SET_REFCNT(reinterpret_cast<PyObject*>(&t), 1);
        t.tp_name = "_dauntless_host.SetMembers";
        t.tp_basicsize = sizeof(PyDictObject);  // no extra field
        t.tp_base = &PyDict_Type;
        t.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC;
        t.tp_doc =
            "A set's members (SetClass._objects / _non_torpedo): a read-only "
            "dict, written only by the native membership doors.";
        t.tp_traverse = PyDict_Type.tp_traverse;
        t.tp_clear = PyDict_Type.tp_clear;
        t.tp_methods = g_methods;
        t.tp_as_mapping = &g_mapping;
        t.tp_as_number = &g_number;
        t.tp_init = cxx_errors::guarded<&init>;
        if (PyType_Ready(&t) < 0) return nullptr;
        ready = true;
    }
    return &t;
}

bool check(PyObject* o) {
    PyTypeObject* t = type();
    return t != nullptr && PyObject_TypeCheck(o, t);
}

int add_to_module(PyObject* module) {
    PyTypeObject* t = type();
    if (t == nullptr) return -1;
    Py_INCREF(t);
    if (PyModule_AddObject(module, "SetMembers", reinterpret_cast<PyObject*>(t)) < 0) {
        Py_DECREF(t);
        return -1;
    }
    PyObject* fn = PyCFunction_NewEx(&g_copy_def, nullptr, nullptr);
    if (fn == nullptr) return -1;
    if (PyModule_AddObject(module, g_copy_def.ml_name, fn) < 0) {
        Py_DECREF(fn);
        return -1;
    }
    return 0;
}

}  // namespace dauntless::host::set_members
