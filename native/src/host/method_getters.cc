// native/src/host/method_getters.cc -- see method_getters.h.
#include "method_getters.h"

#include "instance_dict.h"

#include <array>
#include <cstddef>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace dauntless::host::method_getters {
namespace {

// ── The trampoline pool ────────────────────────────────────────────────────
// A METH_NOARGS C function receives only `self`: it cannot be told which
// attribute to read. So each installed getter gets its own C function, one
// of kPool template instances, and that instance's index names its Slot.
// Our design (the descriptor must be a real method_descriptor, which carries
// no data of its own). Re-installing the same (class, method name) reuses
// its trampoline; a slot holds its class strongly, so it is never freed and
// its identity never aliases a new class at the same address. Stage 4a
// installs about fifteen; a full pool raises RuntimeError.
constexpr std::size_t kPool = 256;

// One verdict per type version: may a call on an instance of that type read
// the instance dict directly? Direct-mapped on the version tag, which
// CPython assigns from a global counter and never reuses, and clears (3.11:
// the VALID flag) when the type or any base changes.
struct Verdict {
    unsigned int tag = 0;  // 0: empty
    bool dict_ok = false;
};
constexpr std::size_t kVerdicts = 8;

struct Slot {
    PyObject* owner = nullptr;   // the class it was installed on (strong)
    PyObject* method = nullptr;  // the method name, str (strong)
    PyObject* attr = nullptr;    // the attribute it reads, interned str (strong)
    std::array<Verdict, kVerdicts> verdicts{};
};

Slot g_slots[kPool];
std::size_t g_used = 0;

// A descriptor keeps a pointer to its PyMethodDef and the names in it, so
// they live as long as the process (a few bytes per install; never freed).
struct Def {
    std::string name;
    std::string doc;
    PyMethodDef def{};
};
std::vector<std::unique_ptr<Def>>& defs() {
    static std::vector<std::unique_ptr<Def>> v;
    return v;
}

PyObject* getattribute_name() {
    static PyObject* n = PyUnicode_InternFromString("__getattribute__");
    return n;
}

// object.__getattribute__ (borrowed; object's dict keeps it alive).
PyObject* object_getattribute() {
    static PyObject* f = _PyType_Lookup(&PyBaseObject_Type, getattribute_name());
    return f;
}

unsigned int valid_tag(PyTypeObject* t) {
    return (t->tp_flags & Py_TPFLAGS_VALID_VERSION_TAG) != 0 ? t->tp_version_tag
                                                              : 0u;
}

// Is a direct read of the instance dict the same answer as
// PyObject_GetAttr(obj, attr) for every instance of `t`? Generic attribute
// lookup (object.__getattribute__) consults, in order: a DATA descriptor on
// the type's MRO, then the instance dict, then a non-data descriptor or
// plain class attribute, then __getattr__ (slot_tp_getattr_hook, only after
// a miss). So with object's __getattribute__ and no data descriptor of that
// name, an instance-dict hit is exactly what Python returns. Anything else
// (a property, a __slots__ member, an overridden __getattribute__) answers
// no. _PyType_Lookup sets no error and runs no Python code.
bool decide(PyTypeObject* t, PyObject* attr) {
    if (_PyType_Lookup(t, getattribute_name()) != object_getattribute())
        return false;
    PyObject* d = _PyType_Lookup(t, attr);
    return d == nullptr || Py_TYPE(d)->tp_descr_set == nullptr;
}

bool dict_ok(Slot& s, PyTypeObject* t) {
    unsigned int tag = valid_tag(t);
    if (tag != 0) {
        const Verdict& v = s.verdicts[tag % kVerdicts];
        if (v.tag == tag) return v.dict_ok;
    }
    const bool ok = decide(t, s.attr);
    tag = valid_tag(t);  // decide's lookups assign a tag if the type had none
    if (tag != 0) s.verdicts[tag % kVerdicts] = Verdict{tag, ok};
    return ok;
}

// The instance-dict value when the shortcut answers (borrowed), else
// nullptr; `*err` when the dict lookup raised (a key's __eq__ can).
PyObject* from_dict(Slot& s, PyObject* self, bool* err) {
    *err = false;
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked; free-threaded builds always
    // take PyObject_GetAttr (and the dict helper cannot read their managed
    // dicts anyway).
    (void)s;
    (void)self;
    return nullptr;
#else
    if (!dict_ok(s, Py_TYPE(self))) return nullptr;
    PyObject* d = k1_built_dict(self);
    if (d == nullptr) return nullptr;
    PyObject* v = PyDict_GetItemWithError(d, s.attr);
    if (v == nullptr && PyErr_Occurred()) *err = true;
    return v;
#endif
}

// The getter: PyObject_GetAttr(self, attr), the dict read first where
// decide() proved it the same.
PyObject* get(Slot& s, PyObject* self) {
    bool err;
    if (PyObject* v = from_dict(s, self, &err)) return Py_NewRef(v);
    if (err) return nullptr;
    return PyObject_GetAttr(self, s.attr);
}

template <std::size_t N>
PyObject* trampoline(PyObject* self, PyObject* /*unused*/) {
    return get(g_slots[N], self);
}

template <std::size_t... I>
constexpr std::array<PyCFunction, sizeof...(I)> make_trampolines(
    std::index_sequence<I...>) {
    return {&trampoline<I>...};
}
constexpr auto kTrampolines = make_trampolines(std::make_index_sequence<kPool>{});

// The slot installed for (cls, method), or -1. No error set.
Py_ssize_t find_slot(PyObject* cls, PyObject* method) {
    for (std::size_t i = 0; i < g_used; ++i) {
        if (g_slots[i].owner != cls) continue;
        const int eq = PyUnicode_Compare(g_slots[i].method, method);
        if (eq == 0) return static_cast<Py_ssize_t>(i);
        if (eq == -1 && PyErr_Occurred()) PyErr_Clear();
    }
    return -1;
}

bool want_str(PyObject* o, const char* what) {
    if (PyUnicode_Check(o)) return true;
    PyErr_Format(PyExc_TypeError, "install_slot_getter: %s must be str, not %.100s",
                 what, Py_TYPE(o)->tp_name);
    return false;
}

// install_slot_getter(cls, method_name, attr_name, doc) -> None
PyObject* install_slot_getter(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "install_slot_getter(cls, method_name, attr_name, doc) "
                     "takes 4 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_slot_getter: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    if (!want_str(args[1], "method_name") || !want_str(args[2], "attr_name") ||
        !want_str(args[3], "doc"))
        return nullptr;
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[3]);
    if (name_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;

    // The attribute name as an exact, interned str (a str subclass is
    // copied): what _PyType_Lookup and the dict read expect.
    PyObject* attr = PyUnicode_FromObject(args[2]);
    if (attr == nullptr) return nullptr;
    PyUnicode_InternInPlace(&attr);
    PyObject* method = PyUnicode_FromObject(args[1]);
    if (method == nullptr) {
        Py_DECREF(attr);
        return nullptr;
    }

    Py_ssize_t idx = find_slot(cls, method);
    const bool fresh = idx < 0;
    if (fresh) {
        if (g_used == kPool) {
            Py_DECREF(attr);
            Py_DECREF(method);
            PyErr_Format(PyExc_RuntimeError,
                         "install_slot_getter: all %zu trampolines are in use "
                         "(raise kPool in method_getters.cc)", kPool);
            return nullptr;
        }
        idx = static_cast<Py_ssize_t>(g_used);
    }

    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(), kTrampolines[static_cast<std::size_t>(idx)],
                         METH_NOARGS, d->doc.c_str()};
    PyObject* descr =
        PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) {
        Py_DECREF(attr);
        Py_DECREF(method);
        return nullptr;
    }
    defs().push_back(std::move(d));

    // Point the slot at the new attribute BEFORE the class attribute is
    // set: setting it may free the old value and run Python code, which
    // must already see the slot it will call.
    Slot& s = g_slots[idx];
    PyObject* old_owner = s.owner;
    PyObject* old_method = s.method;
    PyObject* old_attr = s.attr;
    const auto old_verdicts = s.verdicts;
    Py_INCREF(cls);
    s.owner = cls;
    s.method = method;  // our reference
    s.attr = attr;      // our reference
    s.verdicts = {};
    if (fresh) ++g_used;

    const int rc = PyObject_SetAttr(cls, s.method, descr);
    Py_DECREF(descr);
    if (rc < 0) {
        // Put the slot back as it was (a fresh one is released).
        Py_DECREF(s.owner);
        Py_DECREF(s.method);
        Py_DECREF(s.attr);
        s.owner = old_owner;
        s.method = old_method;
        s.attr = old_attr;
        s.verdicts = old_verdicts;
        if (fresh) --g_used;
        return nullptr;
    }
    Py_XDECREF(old_owner);
    Py_XDECREF(old_method);
    Py_XDECREF(old_attr);
    // The owner's verdict, decided now (a subclass's on its first call).
    (void)dict_ok(s, reinterpret_cast<PyTypeObject*>(cls));
    Py_RETURN_NONE;
}

// slot_getter_path(obj, cls, method_name) -> "dict" | "getattr": the path a
// call of the getter installed as cls.method_name takes on `obj` now (the
// same decision as the call; reads nothing it would not). Tests only.
PyObject* slot_getter_path(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3 || !PyType_Check(args[1]) || !PyUnicode_Check(args[2])) {
        PyErr_SetString(PyExc_TypeError,
                        "slot_getter_path(obj, cls, method_name: str)");
        return nullptr;
    }
    const Py_ssize_t idx = find_slot(args[1], args[2]);
    if (idx < 0) {
        PyErr_Format(PyExc_KeyError, "no slot getter %R.%U", args[1], args[2]);
        return nullptr;
    }
    bool err;
    PyObject* v = from_dict(g_slots[idx], args[0], &err);
    if (err) return nullptr;
    return PyUnicode_FromString(v != nullptr ? "dict" : "getattr");
}

// slot_getter_pool() -> (used, capacity). Tests only.
PyObject* slot_getter_pool(PyObject*, PyObject* const*, Py_ssize_t nargs) {
    if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "slot_getter_pool() takes no arguments");
        return nullptr;
    }
    return Py_BuildValue("(nn)", static_cast<Py_ssize_t>(g_used),
                         static_cast<Py_ssize_t>(kPool));
}

template <auto F>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(F));
}

PyMethodDef kDefs[] = {
    {"install_slot_getter", fast<install_slot_getter>(), METH_FASTCALL,
     "install_slot_getter(cls, method_name, attr_name, doc): put on `cls` a "
     "C method descriptor `method_name` whose call is exactly "
     "getattr(self, attr_name) (method_getters.h)."},
    {"slot_getter_path", fast<slot_getter_path>(), METH_FASTCALL,
     "slot_getter_path(obj, cls, method_name) -> 'dict' | 'getattr': the "
     "path the installed getter takes on `obj` (tests)."},
    {"slot_getter_pool", fast<slot_getter_pool>(), METH_FASTCALL,
     "slot_getter_pool() -> (trampolines used, capacity) (tests)."},
};

}  // namespace

std::span<PyMethodDef> method_defs() { return kDefs; }

}  // namespace dauntless::host::method_getters
