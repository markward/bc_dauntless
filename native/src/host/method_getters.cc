// native/src/host/method_getters.cc -- see method_getters.h.
#include "method_getters.h"

#include "app_rows.h"  // the row helpers and make_matrix (Stage 4b getters)
#include "event_bus.h"  // the instance handler chain (Stage 4d)
#include "instance_dict.h"

#include <structmember.h>  // PyMemberDef (the slot offsets, Task 6)

#include "dauntless/transform_store.h"

#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <new>
#include <stdexcept>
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
// CPython assigns from a global counter and never reuses, and invalidates
// when the type or any base changes (instance_dict.h's type_tag).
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
    std::uint64_t generation = 0;  // bumped by every install into this slot
};

Slot g_slots[kPool];
std::size_t g_used = 0;

// A descriptor keeps a pointer to its PyMethodDef and the names in it, so
// they live as long as the process (a few bytes per install; never freed).
struct Def {
    std::string name;
    std::string doc;
    PyMethodDef def{};
    // A fixed getter's id (kFixed's static string), else nullptr. The
    // descriptor's d_method is &def, so a fixed getter is identified by its
    // own PyMethodDef, never by its function address: an identical-code-
    // folding linker (MSVC Release /OPT:ICF) may give two getters with alike
    // bodies one address (platform).
    const char* fixed_id = nullptr;
};
std::vector<std::unique_ptr<Def>>& defs() {
    static std::vector<std::unique_ptr<Def>> v;
    return v;
}

// ── Interned names ─────────────────────────────────────────────────────────
// Every static interned name in this file is retry-safe: `slot` is filled
// on first use and stays nullptr (MemoryError set) if that fails, so the next
// call tries again; a caller that can report an error checks it. The names
// read inside a type verdict (which cannot report one) are interned at
// module init by init_names(), which fails the import instead (our design;
// final review M-4).
PyObject* interned(PyObject*& slot, const char* s) {
    if (slot == nullptr) slot = PyUnicode_InternFromString(s);
    return slot;
}

PyObject* g_getattribute_name = nullptr;

// "__getattribute__": never nullptr once init_names() has run (module init).
PyObject* getattribute_name() { return interned(g_getattribute_name, "__getattribute__"); }

// object.__getattribute__ (borrowed; object's dict keeps it alive), set by
// init_names() at module init.
PyObject* g_object_getattribute = nullptr;

PyObject* object_getattribute() { return g_object_getattribute; }

// The type's version tag, assigned if it has none; 0 when it has no valid
// one: instance_dict.h's type_tag, the one version-aware reader (Stage 4c).
unsigned int valid_tag(PyTypeObject* t) { return type_tag(t); }

// Is a direct read of the instance dict the same answer as
// PyObject_GetAttr(obj, attr) for every instance of `t`? Generic attribute
// lookup (object.__getattribute__) consults, in order: a DATA descriptor on
// the type's MRO, then the instance dict, then a non-data descriptor or
// plain class attribute, then __getattr__ (slot_tp_getattr_hook, only after
// a miss). So with object's __getattribute__ and NOTHING of that name on the
// MRO, an instance-dict hit is exactly what Python returns. Nothing at all,
// not merely no data descriptor: a class attribute can turn into a data
// descriptor without `t`'s version changing (its type gains __set__, or its
// __class__ is swapped), so a found name answers no -- CPython's own rule
// for LOAD_ATTR_INSTANCE_VALUE. A property, a __slots__ member and an
// overridden __getattribute__ answer no as well. _PyType_Lookup sets no
// error and runs no Python code.
bool decide(PyTypeObject* t, PyObject* attr) {
    if (_PyType_Lookup(t, getattribute_name()) != object_getattribute())
        return false;
    return _PyType_Lookup(t, attr) == nullptr;
}

bool dict_ok(std::array<Verdict, kVerdicts>& verdicts, PyObject* attr,
             PyTypeObject* t) {
    unsigned int tag = valid_tag(t);
    if (tag != 0) {
        const Verdict& v = verdicts[tag % kVerdicts];
        if (v.tag == tag) return v.dict_ok;
    }
    const bool ok = decide(t, attr);
    tag = valid_tag(t);  // re-read after the lookups (they run no Python)
    if (tag != 0) verdicts[tag % kVerdicts] = Verdict{tag, ok};
    return ok;
}

bool dict_ok(Slot& s, PyTypeObject* t) { return dict_ok(s.verdicts, s.attr, t); }

// Can a lookup of an exact str in `d` run no Python code? Yes when every
// key is an exact str: the dict's keys object is then of the unicode or
// split kind (a non-exact-str insert converts it to DICT_KEYS_GENERAL, 0),
// whose lookups compare by identity, then hash and unicode_eq, in C. Any
// other key (an int, a str subclass) can run a key's __eq__, which may
// replace the instance dict or the class mid-lookup; such a dict is left to
// PyObject_GetAttr, so a miss here never runs a second, observable lookup.
// A dict that ever held such a key keeps the GENERAL kind for its life (and
// so does a dict() copy of it), even once the key is deleted: that instance
// takes PyObject_GetAttr from then on. Exact; perf only (CPython never
// converts a keys object back; our design accepts it, as no engine code puts
// a non-str key in an instance dict that we know of).
// Platform: dk_kind is read from CPython's keys object, after dk_refcnt and
// two uint8_t fields on GIL builds of 3.11-3.14 (pycore_dict.h struct
// _dictkeysobject, checked against the 3.11 and 3.14 headers); any other
// build answers no.
bool str_keys_only(PyObject* d) {
#if PY_VERSION_HEX >= 0x030B0000 && PY_VERSION_HEX < 0x030F0000 && \
    !defined(Py_GIL_DISABLED)
    const auto* keys = reinterpret_cast<const unsigned char*>(
        reinterpret_cast<PyDictObject*>(d)->ma_keys);
    return keys[sizeof(Py_ssize_t) + 2] != 0;  // dk_kind != DICT_KEYS_GENERAL
#else
    (void)d;
    return false;
#endif
}

// A NEW reference to the instance-dict value when the shortcut answers,
// else nullptr; `*err` when the dict lookup raised.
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
    // The dict first (our design, perf only): an instance whose managed
    // dict was never built (an event, a timer, a fresh AI node) skips the
    // verdict lookup.
    PyObject* d = k1_built_dict(self);
    if (d == nullptr) return nullptr;
    if (!dict_ok(s, Py_TYPE(self)) || !str_keys_only(d)) return nullptr;
    // Held across the lookup, and the value taken before it is let go, as
    // _PyObject_GenericGetAttrWithDict does (str_keys_only means no Python
    // runs here; this keeps the read safe without relying on it).
    Py_INCREF(d);
    PyObject* v = PyDict_GetItemWithError(d, s.attr);
    Py_XINCREF(v);
    if (v == nullptr && PyErr_Occurred()) *err = true;
    Py_DECREF(d);
    return v;
#endif
}

// The getter: PyObject_GetAttr(self, attr), the dict read first where
// decide() and str_keys_only() prove it the same. A miss there ran no
// Python code, so PyObject_GetAttr then sees what it would have seen.
PyObject* get(Slot& s, PyObject* self) {
    bool err;
    if (PyObject* v = from_dict(s, self, &err)) return v;
    if (err) return nullptr;
    // The name is held for the call: the Python it can run (__getattribute__,
    // a property, __getattr__) may re-install this slot, which drops the
    // slot's reference, while CPython still uses the name (platform:
    // slot_tp_getattr_hook passes it on to __getattr__ after
    // __getattribute__ fails, holding no reference of its own).
    PyObject* attr = Py_NewRef(s.attr);
    PyObject* v = PyObject_GetAttr(self, attr);
    Py_DECREF(attr);
    return v;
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
    // set: setting it may free the old value or run a metaclass __setattr__
    // (Python code), which must already see the slot it will call.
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
    const std::uint64_t generation = ++s.generation;
    if (fresh) ++g_used;

    // `method` is held for the call: a re-entrant install may replace the
    // slot's reference to it.
    Py_INCREF(method);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    if (rc < 0) {
        // Our design. A FRESH slot stays reserved, pointed at what was
        // asked: the __setattr__ that failed may have kept the descriptor,
        // or installed other getters into the slots after it, so handing the
        // index back could retarget one of them. A re-install puts the
        // previous target back, unless that Python code re-installed this
        // slot meanwhile (its generation moved): then the newer one stands.
        if (fresh) {
            Py_XDECREF(old_owner);
            Py_XDECREF(old_method);
            Py_XDECREF(old_attr);
            return nullptr;
        }
        if (s.generation == generation) {
            Py_DECREF(s.owner);
            Py_DECREF(s.method);
            Py_DECREF(s.attr);
            s.owner = old_owner;
            s.method = old_method;
            s.attr = old_attr;
            s.verdicts = old_verdicts;
        } else {
            Py_XDECREF(old_owner);
            Py_XDECREF(old_method);
            Py_XDECREF(old_attr);
        }
        return nullptr;
    }
    Py_XDECREF(old_owner);
    Py_XDECREF(old_method);
    Py_XDECREF(old_attr);
    // The owner's verdict, decided now (a subclass's on its first call).
    (void)dict_ok(s, reinterpret_cast<PyTypeObject*>(cls));
    Py_RETURN_NONE;
}

// ── Global-call getters (UtopiaModule.GetGameTime) ─────────────────────────
// install_global_call(cls, method_name, globals, global_name, call_name, doc)
// puts on `cls` a method_descriptor whose call is exactly the Python body
// `return <global_name>.<call_name>()` of a function whose globals are
// `globals`: the global is looked up at CALL time, LOAD_GLOBAL's way (that
// dict, then the builtins the function would have had), and the method is
// called LOAD_METHOD's way (PyObject_VectorcallMethod). `self` is not read,
// as the body did not read it. Our design: its own small pool of
// trampolines, so the slot getters' call path is untouched.
constexpr std::size_t kCallPool = 16;

struct CallSlot {
    PyObject* owner = nullptr;     // the class it was installed on (strong)
    PyObject* method = nullptr;    // the method name (strong)
    PyObject* globals = nullptr;   // the function's globals, a dict (strong)
    PyObject* builtins = nullptr;  // the function's builtins (strong)
    PyObject* global = nullptr;    // the global's name, interned str (strong)
    PyObject* call = nullptr;      // the method called on it, interned (strong)
};

CallSlot g_calls[kCallPool];
std::size_t g_calls_used = 0;

// NameError for `name`, as CPython's own (its `name` attribute set).
// Returns nullptr.
PyObject* raise_name_error(PyObject* name) {
    PyObject* exc = PyObject_CallFunction(PyExc_NameError, "N",
                                          PyUnicode_FromFormat("name '%U' is not defined",
                                                               name));
    if (exc == nullptr) return nullptr;
    if (PyObject_SetAttrString(exc, "name", name) < 0) {
        Py_DECREF(exc);
        return nullptr;
    }
    PyErr_SetObject(PyExc_NameError, exc);
    Py_DECREF(exc);
    return nullptr;
}

// A NEW reference to `global`, LOAD_GLOBAL's way (`globals`, then
// `builtins`), or nullptr with NameError or the lookup's error. The three
// are the caller's own references: the lookups can run Python (a colliding
// key's __eq__, a non-dict builtins' __getitem__) that re-installs the slot
// they came from (Stage 4b carry 7a).
PyObject* load_global(PyObject* globals, PyObject* builtins, PyObject* global) {
    PyObject* v = PyDict_GetItemWithError(globals, global);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    if (PyDict_CheckExact(builtins)) {
        v = PyDict_GetItemWithError(builtins, global);
        if (v != nullptr) return Py_NewRef(v);
        if (PyErr_Occurred()) return nullptr;
    } else {
        v = PyObject_GetItem(builtins, global);
        if (v != nullptr) return v;
        if (!PyErr_ExceptionMatches(PyExc_KeyError)) return nullptr;
        PyErr_Clear();
    }
    return raise_name_error(global);
}

PyObject* global_call(const CallSlot& s) {
    // Everything the call uses is taken from the slot ONCE, at entry, and
    // held to the end (Stage 4b carry 7a): the global lookup and the call
    // run Python that may re-install this slot, dropping the slot's
    // references, and a call must look up and call what it was installed
    // with, never the old target paired with a new method name. (Platform:
    // _PyObject_GetMethod and slot_tp_getattr_hook hold no reference to the
    // name, as get() notes.)
    PyObject* globals = Py_NewRef(s.globals);
    PyObject* builtins = Py_NewRef(s.builtins);
    PyObject* global = Py_NewRef(s.global);
    PyObject* call = Py_NewRef(s.call);
    PyObject* target = load_global(globals, builtins, global);
    PyObject* r = target != nullptr ? PyObject_CallMethodNoArgs(target, call) : nullptr;
    Py_XDECREF(target);
    Py_DECREF(call);
    Py_DECREF(global);
    Py_DECREF(builtins);
    Py_DECREF(globals);
    return r;
}

template <std::size_t N>
PyObject* call_trampoline(PyObject* /*self*/, PyObject* /*unused*/) {
    return global_call(g_calls[N]);
}

template <std::size_t... I>
constexpr std::array<PyCFunction, sizeof...(I)> make_call_trampolines(
    std::index_sequence<I...>) {
    return {&call_trampoline<I>...};
}
constexpr auto kCallTrampolines =
    make_call_trampolines(std::make_index_sequence<kCallPool>{});

// The builtins a function defined with `globals` gets (3.11
// _PyEval_BuiltinsFromGlobals): globals["__builtins__"], a module's dict if
// it is a module, else the running frame's. A NEW reference.
PyObject* builtins_for(PyObject* globals) {
    PyObject* b = PyDict_GetItemString(globals, "__builtins__");
    if (b == nullptr) return Py_NewRef(PyEval_GetBuiltins());
    if (PyModule_Check(b)) return Py_NewRef(PyModule_GetDict(b));
    return Py_NewRef(b);
}

PyObject* interned(PyObject* o) {
    PyObject* s = PyUnicode_FromObject(o);
    if (s != nullptr) PyUnicode_InternInPlace(&s);
    return s;
}

// install_global_call(cls, method_name, globals, global_name, call_name, doc)
PyObject* install_global_call(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 6) {
        PyErr_Format(PyExc_TypeError,
                     "install_global_call(cls, method_name, globals, global_name, "
                     "call_name, doc) takes 6 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_global_call: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    if (!PyDict_CheckExact(args[2])) {
        PyErr_Format(PyExc_TypeError, "install_global_call: globals must be a dict, not %.100s",
                     Py_TYPE(args[2])->tp_name);
        return nullptr;
    }
    for (int i : {1, 3, 4, 5}) {
        if (!PyUnicode_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "install_global_call: argument %d must be str, "
                         "not %.100s", i + 1, Py_TYPE(args[i])->tp_name);
            return nullptr;
        }
    }
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[5]);
    if (name_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;

    Py_ssize_t idx = -1;
    for (std::size_t i = 0; i < g_calls_used; ++i) {
        if (g_calls[i].owner != cls) continue;
        const int eq = PyUnicode_Compare(g_calls[i].method, args[1]);
        if (eq == 0) {
            idx = static_cast<Py_ssize_t>(i);
            break;
        }
        if (eq == -1 && PyErr_Occurred()) PyErr_Clear();
    }
    if (idx < 0) {
        if (g_calls_used == kCallPool) {
            PyErr_Format(PyExc_RuntimeError,
                         "install_global_call: all %zu trampolines are in use "
                         "(raise kCallPool in method_getters.cc)", kCallPool);
            return nullptr;
        }
        idx = static_cast<Py_ssize_t>(g_calls_used);
    }

    CallSlot fresh;
    fresh.owner = Py_NewRef(cls);
    fresh.method = interned(args[1]);
    fresh.globals = Py_NewRef(args[2]);
    fresh.builtins = builtins_for(args[2]);
    fresh.global = interned(args[3]);
    fresh.call = interned(args[4]);
    auto drop = [](CallSlot& c) {
        Py_CLEAR(c.owner);
        Py_CLEAR(c.method);
        Py_CLEAR(c.globals);
        Py_CLEAR(c.builtins);
        Py_CLEAR(c.global);
        Py_CLEAR(c.call);
    };
    if (fresh.method == nullptr || fresh.global == nullptr || fresh.call == nullptr) {
        drop(fresh);
        return nullptr;
    }

    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(),
                         kCallTrampolines[static_cast<std::size_t>(idx)],
                         METH_NOARGS, d->doc.c_str()};
    PyObject* descr = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) {
        drop(fresh);
        return nullptr;
    }
    defs().push_back(std::move(d));

    // The slot is pointed at the new target BEFORE the class attribute is
    // set (a metaclass __setattr__ may call it), as install_slot_getter
    // does, and stays so whatever happens next: a fresh slot stays
    // reserved, and a failed re-install leaves the old descriptor calling
    // what was asked. The old target's references go once the set is done.
    CallSlot old = g_calls[idx];
    g_calls[idx] = fresh;
    if (static_cast<std::size_t>(idx) == g_calls_used) ++g_calls_used;
    PyObject* method = Py_NewRef(g_calls[idx].method);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    drop(old);
    if (rc < 0) return nullptr;
    Py_RETURN_NONE;
}

// ── Fixed-function getters (Stage 4b) ─────────────────────────────────────
// install_fixed_getter(cls, method_name, getter_id, doc) puts on `cls` a
// method_descriptor bound to ONE C function from kFixed, chosen by
// `getter_id`: a getter whose body is C code of its own (a store read, a
// row read, a computation) rather than an attribute read. The function is
// the same for every class it is installed on (no per-install state), so a
// subclass that inherits the descriptor calls exactly it. Ordinary class
// attribute, as the slot getters (no gate, no per-call check). Our design.

// The test entries (prove the mechanism; tests/unit/test_c_getters.py).
PyObject* test_combat_enabled(PyObject* /*self*/, PyObject* /*unused*/) {
    const int on = combat_enabled();
    return on < 0 ? nullptr : PyBool_FromLong(on);
}

PyObject* test_echo_arg(PyObject* self, PyObject* arg) {
    return PyTuple_Pack(2, self, arg);
}

// One function behind two ids ("_test_shared_a", "_test_shared_b"): what an
// identical-code-folding linker (MSVC Release /OPT:ICF) makes of two getters
// whose bodies compile alike (GetWorldLocation / GetTranslate). Each id must
// still be told apart (method_getter_target reads the descriptor's own
// PyMethodDef, never the function address).
PyObject* test_shared(PyObject* self, PyObject* /*unused*/) { return Py_NewRef(self); }

// ── The store getters (Stage 4b Task 2) ───────────────────────────────────
// ObjectClass.GetWorldLocation / GetTranslate, the six GetWorld*TG,
// GetWorldRotation and GetRotation: the object's transform-store slot, named
// by `self._xform` (an (index, generation) tuple in the instance dict), read
// from dauntless::transform_store() and returned as a fresh TGPoint3 /
// TGMatrix3. Always the native store: the Python bodies' PythonTransformStore
// branch is deleted (spec 4b §2.3 ruling, our design; PythonTransformStore
// stays as the conformance reference), so a patched objects.get_store no
// longer steers them. The deleted bodies are frozen in
// tests/helpers/oracle_app_getters.py, and every outcome below is theirs:
//
// * `_xform` is read as `self._xform` reads it (PyObject_GetAttr), or from
//   the instance dict directly where that is provably the same answer (the
//   4a rule: object's __getattribute__, nothing named `_xform` on the MRO,
//   decided per type version; str-only dict keys).
// * The fast path: `_xform` an exact 2-tuple of exact ints in [0, 2^32) --
//   every live object's. The store is read directly; a stale handle raises
//   StaleHandleError(what) from RuntimeError(what), the body's chain.
// * Anything else (a malformed or out-of-range handle) takes the body's own
//   route, so its error is the body's, message included: GetWorldLocation /
//   GetTranslate call `_dauntless_host.transform_point(*tuple(_xform))` and
//   turn a RuntimeError / TypeError into StaleHandleError; the rotation
//   getters call NativeTransformStore's get_rotation / get_rotation_col
//   (the class's own functions, taken on the first such call and held:
//   a patch is not followed, the Appc contract) with the star-argument
//   errors CPython 3.11 raises for `f(*x)` / `f(*x, c)` (platform: the
//   wording is the interpreter's; a malformed `_xform` is a bug, never a
//   game state, so only the type matters in practice).

PyObject* g_xform_name = nullptr;

PyObject* xform_name() { return interned(g_xform_name, "_xform"); }

std::array<Verdict, kVerdicts> g_xform_verdicts{};

// `self._xform`, a new reference, or nullptr with its error.
PyObject* read_xform(PyObject* self) {
    PyObject* name = xform_name();
    if (name == nullptr) return nullptr;
#if !defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as from_dict).
    PyObject* d = k1_built_dict(self);
    if (d != nullptr && dict_ok(g_xform_verdicts, name, Py_TYPE(self)) &&
        str_keys_only(d)) {
        Py_INCREF(d);
        PyObject* v = PyDict_GetItemWithError(d, name);
        Py_XINCREF(v);
        Py_DECREF(d);
        if (v != nullptr || PyErr_Occurred()) return v;
        // A miss ran no Python: PyObject_GetAttr sees the same object.
    }
#endif
    return PyObject_GetAttr(self, name);
}

// `x` an exact tuple of two exact ints in [0, 2^32): the handle in *i, *g.
// Runs no Python, sets no error.
bool exact_handle(PyObject* x, std::uint32_t* i, std::uint32_t* g) {
    if (!PyTuple_CheckExact(x) || PyTuple_GET_SIZE(x) != 2) return false;
    long long v[2];
    for (int k = 0; k < 2; ++k) {
        PyObject* e = PyTuple_GET_ITEM(x, k);
        if (!PyLong_CheckExact(e)) return false;
        int overflow = 0;
        v[k] = PyLong_AsLongLongAndOverflow(e, &overflow);
        if (overflow != 0 || v[k] < 0 || v[k] > 0xFFFFFFFFLL) return false;
    }
    *i = static_cast<std::uint32_t>(v[0]);
    *g = static_cast<std::uint32_t>(v[1]);
    return true;
}

// The store read failed: StaleHandleError for a stale handle (the body's
// chain), SystemError for anything else (transform_point's own rule).
// Always nullptr with an error set.
PyObject* store_failed(const std::exception& e) {
    if (dynamic_cast<const dauntless::StaleHandle*>(&e) != nullptr)
        return raise_stale(e.what());
    if (dynamic_cast<const std::bad_alloc*>(&e) != nullptr) return PyErr_NoMemory();
    PyErr_SetString(PyExc_SystemError, e.what());
    return nullptr;
}

// What the generic paths call: the body's own callees, taken once (a
// later patch of NativeTransformStore is not followed: the Appc contract).
// A make_point_nothrow failure is not wrapped: before point_register it is
// a RuntimeError where transform_point raised SystemError, which cannot
// happen once engine.appc.math (imported by objects.py) has registered.
struct StoreCallees {
    PyObject* transform_point = nullptr;    // _dauntless_host.transform_point
    PyObject* store = nullptr;              // a NativeTransformStore(_dauntless_host)
    PyObject* get_rotation = nullptr;       // NativeTransformStore.get_rotation
    PyObject* get_rotation_col = nullptr;   // NativeTransformStore.get_rotation_col
};

// The callees (held for good), or nullptr with the import's error (tried
// again next time).
const StoreCallees* store_callees() {
    static StoreCallees c;
    if (c.get_rotation_col != nullptr) return &c;
    StoreCallees n;
    PyObject* host = PyImport_ImportModule("_dauntless_host");
    PyObject* ts = host ? PyImport_ImportModule("engine.appc.transform_store") : nullptr;
    PyObject* cls = ts ? PyObject_GetAttrString(ts, "NativeTransformStore") : nullptr;
    // The class's own functions, not a bound method or an instance lookup.
    PyObject* own = cls ? PyObject_GetAttrString(cls, "__dict__") : nullptr;
    if (own != nullptr) {
        n.transform_point = PyObject_GetAttrString(host, "transform_point");
        n.store = n.transform_point ? PyObject_CallOneArg(cls, host) : nullptr;
        n.get_rotation = n.store ? PyMapping_GetItemString(own, "get_rotation") : nullptr;
        n.get_rotation_col =
            n.get_rotation ? PyMapping_GetItemString(own, "get_rotation_col") : nullptr;
    }
    Py_XDECREF(own);
    Py_XDECREF(cls);
    Py_XDECREF(ts);
    Py_XDECREF(host);
    auto drop = [](StoreCallees& x) {
        Py_CLEAR(x.transform_point);
        Py_CLEAR(x.store);
        Py_CLEAR(x.get_rotation);
        Py_CLEAR(x.get_rotation_col);
    };
    if (n.get_rotation_col == nullptr) {
        drop(n);
        return nullptr;
    }
    // The imports run Python, which may have reached here again and filled
    // `c` already: keep that set and let this one go (no leak, no swap).
    if (c.get_rotation_col != nullptr) {
        drop(n);
        return &c;
    }
    c = n;
    return &c;
}

// `f(*x)`'s argument tuple, as CALL_FUNCTION_EX builds it (3.11
// check_args_iterable): `x` itself if an exact tuple, else tuple(x), and a
// non-iterable named in CPython's words with `func`. A new reference.
PyObject* star_args(PyObject* func, PyObject* x) {
    if (PyTuple_CheckExact(x)) return Py_NewRef(x);
    if (Py_TYPE(x)->tp_iter == nullptr && !PySequence_Check(x)) {
        PyObject* fs = _PyObject_FunctionStr(func);
        if (fs == nullptr) return nullptr;
        PyErr_Format(PyExc_TypeError, "%U argument after * must be an iterable, not %.200s",
                     fs, Py_TYPE(x)->tp_name);
        Py_DECREF(fs);
        return nullptr;
    }
    return PySequence_Tuple(x);
}

// `[*x]`'s items as a tuple, as LIST_EXTEND gathers them for `f(*x, c)`
// (3.11: a TypeError from a non-iterable is re-worded). A new reference.
PyObject* star_items(PyObject* x) {
    PyObject* t = PySequence_Tuple(x);
    if (t == nullptr && PyErr_ExceptionMatches(PyExc_TypeError) &&
        Py_TYPE(x)->tp_iter == nullptr && !PySequence_Check(x)) {
        PyErr_Clear();
        PyErr_Format(PyExc_TypeError, "Value after * must be an iterable, not %.200s",
                     Py_TYPE(x)->tp_name);
    }
    return t;
}

// `func(store, *items, *extra)`: a new reference, or nullptr.
PyObject* call_store_fn(const StoreCallees& c, PyObject* func, PyObject* items,
                        PyObject* extra) {
    const Py_ssize_t n = PyTuple_GET_SIZE(items);
    PyObject* args = PyTuple_New(1 + n + (extra ? 1 : 0));
    if (args == nullptr) return nullptr;
    PyTuple_SET_ITEM(args, 0, Py_NewRef(c.store));
    for (Py_ssize_t k = 0; k < n; ++k)
        PyTuple_SET_ITEM(args, 1 + k, Py_NewRef(PyTuple_GET_ITEM(items, k)));
    if (extra) PyTuple_SET_ITEM(args, 1 + n, Py_NewRef(extra));
    PyObject* r = PyObject_Call(func, args, nullptr);
    Py_DECREF(args);
    return r;
}

// `n` floats from `seq` (the store wrapper's tuple) into out[]: the
// UNPACK_SEQUENCE / t[k] the body did, then float() as TGPoint3 /
// set_from_tuple do. False with an error set.
bool floats_of(PyObject* seq, Py_ssize_t n, double* out) {
    PyObject* t = PySequence_Fast(seq, "cannot unpack non-iterable object");
    if (t == nullptr) return false;
    if (PySequence_Fast_GET_SIZE(t) != n) {
        PyErr_Format(PyExc_ValueError, "store result has %zd values, expected %zd",
                     PySequence_Fast_GET_SIZE(t), n);
        Py_DECREF(t);
        return false;
    }
    for (Py_ssize_t k = 0; k < n; ++k) {
        out[k] = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(t, k));
        if (out[k] == -1.0 && PyErr_Occurred()) {
            Py_DECREF(t);
            return false;
        }
    }
    Py_DECREF(t);
    return true;
}

// GetWorldLocation / GetTranslate: the stored position, `x` being
// `self._xform` as read (stolen).
PyObject* store_position_x(PyObject* x) {
    std::uint32_t i, g;
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        std::array<double, 3> p;
        try {
            p = dauntless::transform_store().position(i, g);
        } catch (const std::exception& e) {
            return store_failed(e);
        }
        return make_point_nothrow(p[0], p[1], p[2]);
    }
    // The body's way: xform = tuple(self._xform) (outside its try), then
    // transform_point(*xform), its RuntimeError / TypeError re-raised as
    // StaleHandleError.
    PyObject* t = PySequence_Tuple(x);
    Py_DECREF(x);
    if (t == nullptr) return nullptr;
    const StoreCallees* c = store_callees();
    if (c == nullptr) {
        Py_DECREF(t);
        return nullptr;
    }
    PyObject* r = PyObject_Call(c->transform_point, t, nullptr);
    Py_DECREF(t);
    if (r == nullptr && (PyErr_ExceptionMatches(PyExc_RuntimeError) ||
                         PyErr_ExceptionMatches(PyExc_TypeError)))
        set_stale_from_pending();
    return r;
}

PyObject* store_position(PyObject* self) {
    PyObject* x = read_xform(self);
    return x == nullptr ? nullptr : store_position_x(x);
}

// Two names for one body; method_getter_target tells them apart by their
// descriptors' PyMethodDef (Def::fixed_id), even if a linker folds them.
PyObject* get_world_location(PyObject* self, PyObject*) { return store_position(self); }
PyObject* get_translate(PyObject* self, PyObject*) { return store_position(self); }

// GetWorldRotation / GetRotation: the stored rotation, row-major, `x`
// being `self._xform` as read (stolen).
PyObject* store_rotation_x(PyObject* x) {
    std::uint32_t i, g;
    double m[9];
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        try {
            const std::array<double, 9> r = dauntless::transform_store().rotation(i, g);
            std::memcpy(m, r.data(), sizeof m);
        } catch (const std::exception& e) {
            return store_failed(e);
        }
        return make_matrix(m);
    }
    // The body's way: get_store().get_rotation(*self._xform).
    const StoreCallees* c = store_callees();
    PyObject* t = c ? star_args(c->get_rotation, x) : nullptr;
    Py_DECREF(x);
    if (t == nullptr) return nullptr;
    PyObject* r = call_store_fn(*c, c->get_rotation, t, nullptr);
    Py_DECREF(t);
    if (r == nullptr) return nullptr;
    const bool ok = floats_of(r, 9, m);
    Py_DECREF(r);
    return ok ? make_matrix(m) : nullptr;
}

PyObject* store_rotation(PyObject* self) {
    PyObject* x = read_xform(self);
    return x == nullptr ? nullptr : store_rotation_x(x);
}

PyObject* get_world_rotation(PyObject* self, PyObject*) { return store_rotation(self); }
PyObject* get_rotation(PyObject* self, PyObject*) { return store_rotation(self); }

// GetWorld<Dir>TG: column `Col` of the stored rotation, negated for
// Backward / Down / Left as the body's `TGPoint3(-x, -y, -z)` (IEEE
// negation: the sign bit flips, -0.0 and a NaN's sign included). File-local
// float maths (-ffp-contract=off; app_rows.h's note).
template <int Col, bool Neg>
PyObject* store_column(PyObject* self, PyObject*) {
    PyObject* x = read_xform(self);
    if (x == nullptr) return nullptr;
    std::uint32_t i, g;
    double v[3];
    if (exact_handle(x, &i, &g)) {
        Py_DECREF(x);
        try {
            const std::array<double, 3> r = dauntless::transform_store().rotation_col(i, g, Col);
            v[0] = r[0];
            v[1] = r[1];
            v[2] = r[2];
        } catch (const std::exception& e) {
            return store_failed(e);
        }
    } else {
        // The body's way: get_store().get_rotation_col(*self._xform, Col).
        const StoreCallees* c = store_callees();
        PyObject* t = c ? star_items(x) : nullptr;
        Py_DECREF(x);
        if (t == nullptr) return nullptr;
        PyObject* col = PyLong_FromLong(Col);
        PyObject* r = col ? call_store_fn(*c, c->get_rotation_col, t, col) : nullptr;
        Py_XDECREF(col);
        Py_DECREF(t);
        if (r == nullptr) return nullptr;
        const bool ok = floats_of(r, 3, v);
        Py_DECREF(r);
        if (!ok) return nullptr;
    }
    if (Neg) return make_point_nothrow(-v[0], -v[1], -v[2]);
    return make_point_nothrow(v[0], v[1], v[2]);
}


// ── native_combat._enabled, shared (Stage 4b) ─────────────────────────────

PyObject* g_enabled_name = nullptr;

PyObject* enabled_name() { return interned(g_enabled_name, "_enabled"); }

// native_combat's module dict, borrowed (an owned reference held for good,
// taken by import on the first call), or nullptr with the import's error. A
// monkeypatch or a module-level assignment writes this same dict, so a read
// of it is always current (spec 4b §2.1: no C copy of the flag).
PyObject* combat_module_dict() {
    static PyObject* dict = nullptr;
    if (dict == nullptr) {
        PyObject* m = PyImport_ImportModule("engine.appc.native_combat");
        if (m == nullptr) return nullptr;
        if (dict == nullptr) dict = Py_NewRef(PyModule_GetDict(m));
        Py_DECREF(m);
    }
    return dict;
}

// `_enabled` when it is exactly True or False: 1 / 0, with no Python run.
// 2 for any other value, or none: the caller leaves the whole read to
// Python, which tests its truth as `if _enabled:` does (so a value whose
// __bool__ runs code is never evaluated twice). -1 with an error (the first
// call's import failed). Our design: the fast owned-field replica below
// runs no Python code at all, so the order of its reads is unobservable.
int enabled_exact() {
    PyObject* d = combat_module_dict();
    if (d == nullptr) return -1;
    PyObject* name = enabled_name();
    if (name == nullptr) return -1;
    // An interned exact str in a module dict: no Python runs.
    PyObject* v = PyDict_GetItemWithError(d, name);
    if (v == Py_True) return 1;
    if (v == Py_False) return 0;
    if (v == nullptr && PyErr_Occurred()) return -1;
    return 2;
}

// ── Owned and dict field reads (Stage 4b Task 3; Tasks 4-5 reuse) ─────────
// `self.<field>` for the engine's mirrored fields, read in C exactly as the
// field's descriptor reads it (spec 4b §2.2; recon §0):
//
// * kDict: a NativeField-family field (NativeField, NativeRefField,
//   NativeMountRefField, PresenceField, ...): no __get__, the instance dict
//   is the truth; a dict miss is the descriptor object itself (generic
//   attribute lookup).
// * kScalar / kPoint / kOptTuple: OwnedScalar, OwnedPoint, OwnedOptTuple,
//   whose __get__ (native_combat.OwnedField.__get__ / _off_row,
//   _OwnedAggregate.__get__, OwnedPoint._off_row / _read,
//   OwnedOptTuple._read) is replicated in order: `_enabled` and `_nslot` in
//   the dict -> the row (a stale handle, the mirror's ValueError, falls
//   through) -> the dict -> `_off_row` (a live row with the mirror off is
//   read) -> AttributeError(name), or None for an optional point never set.
// * kGetSet: a getset descriptor (an object's `__dict__`); only the class
//   fact is used.
//
// THE FAST PATH (our design) is taken only where it is provably the same
// answer and runs no Python code at all: the receiver's type resolves
// __getattribute__ to object's and the field's name to EXACTLY the
// descriptor resolved from its owner class (identity; decided per type
// version, the 4a mechanism, never per call), the descriptor is of the kind
// replicated (checked once, at resolve), the instance dict is built and
// holds only exact-str keys, `_enabled` is exactly True or False, and
// `_nslot` is absent or an exact int within int64. Anything else is
// PyObject_GetAttr(self, name), which runs the descriptor itself. A type
// whose MRO puts another object under the name (Torpedo's `_radius`
// property, a test's shadowing class) therefore takes the generic read; an
// override of a METHOD is never checked here (the getter is the method).
//
// Every outcome of the fast replica that is not a value -- the
// descriptor's AttributeError (a field never set, an unset row point), its
// TypeError for a state-2 point, a mirror failure -- is handed to
// PyObject_GetAttr instead, which runs the descriptor itself: the fast
// replica ran no Python, so the re-read is unobservable, and the error is
// then exactly Python's (its __context__, and what follows it: a class with
// a __getattr__ of its own, TGModelProperty's, runs it; an engine object has
// none since Stage 4d, so its AttributeError stands).
//
// Each read returns what the descriptor returned, in the form that avoids an
// allocation on the row path: 1 = the row's value (in *row / xyz / *vals);
// 0 = a Python object (*obj, a new reference); -1 = an error is set.

namespace cb = dauntless::combat;

enum class FieldKind { kDict, kScalar, kPoint, kOptTuple, kGetSet };
enum class ScalarType { kFloat, kInt, kBool };  // combat_get_scalar's result type

struct FieldRef {
    const char* module;  // where the owner class is defined
    const char* owner;   // its qualname (a top-level class)
    const char* name;    // the attribute
    FieldKind kind;
    // Resolved on first use (resolve_field):
    int state = 0;                  // 0 unresolved, 1 fast-capable, 2 always generic
    PyObject* name_str = nullptr;   // interned (strong)
    PyObject* descr = nullptr;      // what the owner's MRO resolves the name to (strong)
    cb::Field fid{};                // kScalar / kPoint / kOptTuple
    ScalarType scalar = ScalarType::kFloat;  // kScalar
    bool optional = false;          // kPoint
    std::array<Verdict, kVerdicts> verdicts{};
};

struct RowScalar {
    ScalarType type = ScalarType::kFloat;
    double f = 0.0;
    std::int64_t i = 0;
};

// A new reference to `obj.<attr>` (attr a C string), or nullptr.
PyObject* attr_of(PyObject* obj, const char* attr) { return PyObject_GetAttrString(obj, attr); }

// Resolve `f` once: its name, the owner's descriptor, and whether the kind
// matches what the replica copies (else state 2: every read is generic).
// 0 ok, -1 with an error (an import or lookup failed; tried again next time).
int resolve_field(FieldRef& f) {
    if (f.state != 0) return 0;
    PyObject* name = PyUnicode_InternFromString(f.name);
    if (name == nullptr) return -1;
    PyObject* mod = PyImport_ImportModule(f.module);
    PyObject* owner = mod ? attr_of(mod, f.owner) : nullptr;
    Py_XDECREF(mod);
    PyObject* nc = owner ? PyImport_ImportModule("engine.appc.native_combat") : nullptr;
    if (nc == nullptr) {
        Py_XDECREF(owner);
        Py_DECREF(name);
        return -1;
    }
    int ok = -1;
    int usable = 0;
    PyObject* descr = nullptr;
    cb::Field fid{};
    ScalarType scalar = ScalarType::kFloat;
    bool optional = false;
    do {
        if (!PyType_Check(owner)) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s is not a class", f.module,
                         f.owner);
            break;
        }
        // The owner's MRO (no Python runs; no error set).
        descr = _PyType_Lookup(reinterpret_cast<PyTypeObject*>(owner), name);
        if (descr == nullptr) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s.%s has no %s", f.module,
                         f.owner, f.name);
            break;
        }
        Py_INCREF(descr);
        if (f.kind == FieldKind::kGetSet) {
            usable = Py_IS_TYPE(descr, &PyGetSetDescr_Type);
            ok = 0;
            break;
        }
        if (f.kind == FieldKind::kDict) {
            PyObject* base = attr_of(nc, "NativeField");
            if (base == nullptr) break;
            const int is = PyObject_IsInstance(descr, base);
            Py_DECREF(base);
            if (is < 0) break;
            usable = is && Py_TYPE(descr)->tp_descr_get == nullptr;
            ok = 0;
            break;
        }
        const char* cls_name = f.kind == FieldKind::kScalar  ? "OwnedScalar"
                               : f.kind == FieldKind::kPoint ? "OwnedPoint"
                                                             : "OwnedOptTuple";
        PyObject* cls = attr_of(nc, cls_name);
        if (cls == nullptr) break;
        // Exactly that class: a subclass (TurnGoalSetpoint) may read
        // differently, so it is read by Python.
        usable = Py_TYPE(descr) == reinterpret_cast<PyTypeObject*>(cls);
        Py_DECREF(cls);
        if (!usable) {
            ok = 0;
            break;
        }
        // The field id, as the descriptor's own read takes it:
        // native_combat._fid(descr._key).
        PyObject* key = attr_of(descr, "_key");
        PyObject* fid_fn = key ? attr_of(nc, "_fid") : nullptr;
        PyObject* id = fid_fn ? PyObject_CallOneArg(fid_fn, key) : nullptr;
        Py_XDECREF(fid_fn);
        Py_XDECREF(key);
        if (id == nullptr) break;
        const long v = PyLong_AsLong(id);
        Py_DECREF(id);
        if (v == -1 && PyErr_Occurred()) break;
        if (v < 0 || v >= static_cast<long>(cb::Field::kCount)) {
            PyErr_Format(PyExc_SystemError, "resolve_field: %s: field id %ld", f.name, v);
            break;
        }
        fid = static_cast<cb::Field>(v);
        if (f.kind == FieldKind::kScalar) {
            // The push code names the type combat_get_scalar returns.
            PyObject* code = attr_of(descr, "_scalar");
            if (code == nullptr) break;
            const char* c = PyUnicode_Check(code) ? PyUnicode_AsUTF8(code) : nullptr;
            if (c == nullptr) {
                Py_DECREF(code);
                if (!PyErr_Occurred())
                    PyErr_Format(PyExc_SystemError, "resolve_field: %s: no push code", f.name);
                break;
            }
            if (std::strcmp(c, "PUSH_FLOAT") == 0) scalar = ScalarType::kFloat;
            else if (std::strcmp(c, "PUSH_INT") == 0 || std::strcmp(c, "PUSH_OPT_INT") == 0)
                scalar = ScalarType::kInt;
            else if (std::strcmp(c, "PUSH_BOOL") == 0 || std::strcmp(c, "PUSH_IS_TRUE") == 0)
                scalar = ScalarType::kBool;
            else usable = 0;
            Py_DECREF(code);
        } else if (f.kind == FieldKind::kPoint) {
            PyObject* opt = attr_of(descr, "_optional");
            if (opt == nullptr) break;
            const int t = PyObject_IsTrue(opt);
            Py_DECREF(opt);
            if (t < 0) break;
            optional = t != 0;
        }
        ok = 0;
    } while (false);
    Py_DECREF(nc);
    Py_DECREF(owner);
    if (ok < 0) {
        Py_XDECREF(descr);
        Py_DECREF(name);
        return -1;
    }
    // The imports ran Python, which may have resolved `f` already: keep
    // that and let this one go.
    if (f.state != 0) {
        Py_DECREF(descr);
        Py_DECREF(name);
        return 0;
    }
    f.name_str = name;
    f.descr = descr;
    f.fid = fid;
    f.scalar = scalar;
    f.optional = optional;
    f.state = usable ? 1 : 2;
    return 0;
}

// Does type `t` read `f` with the replicated descriptor? Object's
// __getattribute__ and the name resolving to f.descr (identity), per type
// version (dict_ok's cache; _PyType_Lookup runs no Python).
bool field_type_fast(FieldRef& f, PyTypeObject* t) {
    unsigned int tag = valid_tag(t);
    if (tag != 0) {
        const Verdict& v = f.verdicts[tag % kVerdicts];
        if (v.tag == tag) return v.dict_ok;
    }
    const bool ok = _PyType_Lookup(t, getattribute_name()) == object_getattribute() &&
                    _PyType_Lookup(t, f.name_str) == f.descr;
    tag = valid_tag(t);
    if (tag != 0) f.verdicts[tag % kVerdicts] = Verdict{tag, ok};
    return ok;
}

// The instance dict (borrowed) when the fast replica applies to `self`,
// else nullptr. `f` resolved.
PyObject* fast_dict(FieldRef& f, PyObject* self) {
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as from_dict).
    (void)f;
    (void)self;
    return nullptr;
#else
    if (f.state != 1) return nullptr;
    PyObject* d = k1_built_dict(self);
    if (d == nullptr || !str_keys_only(d)) return nullptr;
    return field_type_fast(f, Py_TYPE(self)) ? d : nullptr;
#endif
}

// `d.get("_nslot")` for the fast path: 1 with *h (an exact int within
// int64), 0 absent; -1 anything else (None, an int subclass, a big int, a
// str: the descriptor's own read decides what that does). No Python runs
// (str keys only).
int peek_nslot(PyObject* d, long long* h) {
    PyObject* v = PyDict_GetItemWithError(d, nslot_name());
    if (v == nullptr) {
        if (PyErr_Occurred()) {
            PyErr_Clear();
            return -1;
        }
        return 0;
    }
    if (!PyLong_CheckExact(v)) return -1;
    int overflow = 0;
    *h = PyLong_AsLongLongAndOverflow(v, &overflow);
    if (overflow != 0 || (*h == -1 && PyErr_Occurred())) {
        PyErr_Clear();
        return -1;
    }
    return 1;
}

// The instance's fast-path state for an owned read: the dict, `_enabled`
// and `_nslot`. 1 fast (all set), 0 generic, -1 error. `_enabled` is
// decided FIRST: its very first read imports native_combat, which runs
// Python, and the instance dict is borrowed, so it is taken only after the
// last point where Python can run (Stage 4b Task 4, a Task 3 review carry).
int owned_fast(FieldRef& f, PyObject* self, PyObject** d, int* on, int* has, long long* h) {
    if (resolve_field(f) < 0) return -1;
    *on = enabled_exact();
    if (*on < 0) return -1;
    if (*on == 2) return 0;
    *d = fast_dict(f, self);
    if (*d == nullptr) return 0;
    *has = peek_nslot(*d, h);
    return *has < 0 ? 0 : 1;
}

// The row readers' results: kRowOk the value; kRowNone the field unset and
// read as None (an optional point, an empty float list); kRowStale the
// mirror's invalid_argument, which the descriptor catches as ValueError (a
// stale handle, a field of the other storage type, "not a point field") and
// falls through; kRowAsk anything else (the descriptor raises: a
// non-optional point unset, a state-2 point, another mirror failure), which
// the caller leaves to PyObject_GetAttr.
enum RowRead { kRowOk, kRowNone, kRowStale, kRowAsk };

// combat_get_scalar(h, fid, code) in C.
RowRead row_scalar(const FieldRef& f, long long h, RowScalar* out) {
    try {
        out->type = f.scalar;
        if (f.scalar == ScalarType::kFloat) out->f = cb::mirror().get_f(h, f.fid);
        else out->i = cb::mirror().get_i(h, f.fid);
        return kRowOk;
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
}

// OwnedPoint._read(h) without building the point (combat_get_point's
// cases, in its order).
RowRead row_point(const FieldRef& f, long long h, double xyz[3]) {
    std::vector<double> v;
    try {
        v = cb::mirror().get_fv(h, f.fid);
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
    if (v.empty()) return f.optional ? kRowNone : kRowAsk;  // AttributeError
    if (v.size() == 4) return kRowAsk;                       // state 2: TypeError
    if (v.size() != 3) return kRowStale;                     // "not a point field"
    xyz[0] = v[0];
    xyz[1] = v[1];
    xyz[2] = v[2];
    return kRowOk;
}

// combat_get_floats(h, fid) in C (OwnedOptTuple._read: an empty list is
// None).
RowRead row_floats(const FieldRef& f, long long h, std::vector<double>* out) {
    try {
        *out = cb::mirror().get_floats(h, f.fid);
    } catch (const std::invalid_argument&) {
        return kRowStale;
    } catch (const std::exception&) {
        return kRowAsk;
    }
    return out->empty() ? kRowNone : kRowOk;
}

// The dict's value for the field (a new reference in *obj) -> 0; a miss ->
// 1, the caller's `_off_row`. No Python runs (str keys only).
int dict_value(const FieldRef& f, PyObject* d, PyObject** obj) {
    PyObject* v = PyDict_GetItemWithError(d, f.name_str);
    if (v == nullptr) return 1;
    *obj = Py_NewRef(v);
    return 0;
}

// The generic read: PyObject_GetAttr(self, name) -> 0 with *obj, or -1.
int ask_python(const FieldRef& f, PyObject* self, PyObject** obj) {
    *obj = PyObject_GetAttr(self, f.name_str);
    return *obj ? 0 : -1;
}

// A row read's result as the owned read's: 1 the value; 0 None in *obj;
// -1 ask Python (the caller's ask_python); 2 fall through.
int row_result(RowRead r, PyObject** obj) {
    switch (r) {
        case kRowOk: return 1;
        case kRowNone: *obj = Py_NewRef(Py_None); return 0;
        case kRowStale: return 2;
        case kRowAsk: break;
    }
    return -1;
}

// `self.<f>` for an OwnedScalar (OwnedField.__get__ / _off_row): 1 the
// row's value in *row, 0 *obj, -1 error.
int owned_scalar(FieldRef& f, PyObject* self, RowScalar* row, PyObject** obj) {
    PyObject* d;
    int on = 0, has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &on, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (on && has) {
        const RowRead r = row_scalar(f, h, row);
        if (r == kRowOk) return 1;
        if (r == kRowAsk) return ask_python(f, self, obj);
    }
    if (dict_value(f, d, obj) == 0) return 0;
    // _off_row: a live row with the mirror off still holds the value.
    if (has && !on) {
        const RowRead r = row_scalar(f, h, row);
        if (r == kRowOk) return 1;
    }
    return ask_python(f, self, obj);  // AttributeError, then __getattr__
}

// `self.<f>` for an OwnedPoint (_OwnedAggregate.__get__, OwnedPoint._off_row
// / _read): 1 the row's point in xyz, 0 *obj (the dict's value, or None),
// -1 error.
int owned_point(FieldRef& f, PyObject* self, double xyz[3], PyObject** obj) {
    PyObject* d;
    int on = 0, has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &on, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (on && has) {
        const int r = row_result(row_point(f, h, xyz), obj);
        if (r == -1) return ask_python(f, self, obj);
        if (r != 2) return r;
    }
    if (dict_value(f, d, obj) == 0) return 0;
    if (f.optional && !has) {  // never set, no row: unset reads None
        *obj = Py_NewRef(Py_None);
        return 0;
    }
    if (has && !on) {
        const int r = row_result(row_point(f, h, xyz), obj);
        if (r == 0 || r == 1) return r;
    }
    return ask_python(f, self, obj);
}

// `self.<f>` for an OwnedOptTuple (_OwnedAggregate.__get__,
// OwnedOptTuple._read): 1 the row's floats in *vals (non-empty: the
// tuple's items), 0 *obj (None, or the dict's value), -1 error.
int owned_opt_tuple(FieldRef& f, PyObject* self, std::vector<double>* vals, PyObject** obj) {
    PyObject* d;
    int on = 0, has = 0;
    long long h = 0;
    const int fast = owned_fast(f, self, &d, &on, &has, &h);
    if (fast < 0) return -1;
    if (fast == 0) return ask_python(f, self, obj);
    if (on && has) {
        const int r = row_result(row_floats(f, h, vals), obj);
        if (r == -1) return ask_python(f, self, obj);
        if (r != 2) return r;
    }
    if (dict_value(f, d, obj) == 0) return 0;
    if (has && !on) {
        const int r = row_result(row_floats(f, h, vals), obj);
        if (r == 0 || r == 1) return r;
    }
    return ask_python(f, self, obj);
}

// `self.<f>` for a NativeField-family field: the dict's value, else the
// descriptor itself (it has no __get__). A new reference, or nullptr.
PyObject* dict_field(FieldRef& f, PyObject* self) {
    if (resolve_field(f) < 0) return nullptr;
    PyObject* d = fast_dict(f, self);
    // The descriptor's class has no __get__ (checked at resolve; and here,
    // as proxnear's fast_radius does, since a class gaining one does not
    // move the receiver type's version).
    if (d == nullptr || Py_TYPE(f.descr)->tp_descr_get != nullptr)
        return PyObject_GetAttr(self, f.name_str);
    PyObject* v = PyDict_GetItemWithError(d, f.name_str);
    if (v != nullptr) return Py_NewRef(v);
    if (PyErr_Occurred()) return nullptr;
    return Py_NewRef(f.descr);
}

// The Python value combat_get_scalar returns for a row value.
PyObject* scalar_object(const RowScalar& r) {
    switch (r.type) {
        case ScalarType::kFloat: return PyFloat_FromDouble(r.f);
        case ScalarType::kBool: return PyBool_FromLong(r.i != 0);
        case ScalarType::kInt: break;
    }
    return PyLong_FromLongLong(r.i);
}

// What the owned reads return, as the descriptor's object (the test
// entries; Tasks 4-5 build their results from the row values directly).
PyObject* owned_scalar_object(FieldRef& f, PyObject* self) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? scalar_object(row) : obj;
}

PyObject* owned_point_object(FieldRef& f, PyObject* self) {
    double xyz[3];
    PyObject* obj = nullptr;
    const int r = owned_point(f, self, xyz, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? make_point_nothrow(xyz[0], xyz[1], xyz[2]) : obj;
}

// tuple(vals) as combat_get_floats builds it.
PyObject* float_tuple(const std::vector<double>& vals) {
    PyObject* t = PyTuple_New(static_cast<Py_ssize_t>(vals.size()));
    if (t == nullptr) return nullptr;
    for (std::size_t k = 0; k < vals.size(); ++k) {
        PyObject* x = PyFloat_FromDouble(vals[k]);
        if (x == nullptr) {
            Py_DECREF(t);
            return nullptr;
        }
        PyTuple_SET_ITEM(t, static_cast<Py_ssize_t>(k), x);
    }
    return t;
}

PyObject* owned_opt_tuple_object(FieldRef& f, PyObject* self) {
    std::vector<double> vals;
    PyObject* obj = nullptr;
    const int r = owned_opt_tuple(f, self, &vals, &obj);
    if (r < 0) return nullptr;
    return r == 1 ? float_tuple(vals) : obj;
}

// ── The row and dict getters (Stage 4b Task 3) ────────────────────────────
// ObjectClass.GetRadius, PhysicsObjectClass.GetVelocityTG / GetVelocity /
// GetAccelerationTG, ShipClass.IsDoingInSystemWarp / IsCloaked and
// CloakingSubsystem.IsCloaked, each exactly its deleted body (frozen in
// tests/helpers/oracle_app_getters.py) over the reads above: the same
// operations in the same order, the same exceptions. The callees a body
// named as module globals (`_point_copy`, `TGPoint3`, `math.isfinite`) are
// taken once and held: a later patch of them is not followed (the Appc
// contract). Float maths stays in this file (-ffp-contract=off).

FieldRef g_radius{"engine.appc.objects", "ObjectClass", "_radius", FieldKind::kDict};
FieldRef g_scale{"engine.appc.objects", "ObjectClass", "_scale", FieldKind::kDict};
FieldRef g_velocity{"engine.appc.objects", "PhysicsObjectClass", "_velocity",
                    FieldKind::kPoint};
FieldRef g_acceleration{"engine.appc.ships", "ShipClass", "_acceleration",
                        FieldKind::kOptTuple};
FieldRef g_transit{"engine.appc.ships", "ShipClass", "_insystem_warp_transit",
                   FieldKind::kDict};
FieldRef g_ship_dict{"engine.appc.ships", "ShipClass", "__dict__", FieldKind::kGetSet};
FieldRef g_cloaking_subsystem{"engine.appc.ships", "ShipClass", "_cloaking_subsystem",
                              FieldKind::kDict};
FieldRef g_cloak_state{"engine.appc.subsystems", "CloakingSubsystem", "_cloak_state",
                       FieldKind::kScalar};

struct RowCallees {
    PyObject* point_copy = nullptr;  // _dauntless_host.point_copy (objects._point_copy)
    PyObject* tgpoint3 = nullptr;    // engine.appc.math.TGPoint3
    PyObject* isfinite = nullptr;    // math.isfinite
    PyObject* zero = nullptr;        // 0.0, the body's constant
    PyObject* index[3] = {nullptr, nullptr, nullptr};  // 0, 1, 2
};

// The callees (held for good), or nullptr with the import's error (tried
// again next time).
const RowCallees* row_callees() {
    static RowCallees c;
    if (c.zero != nullptr) return &c;
    RowCallees n;
    PyObject* host = PyImport_ImportModule("_dauntless_host");
    PyObject* m = host ? PyImport_ImportModule("engine.appc.math") : nullptr;
    PyObject* math = m ? PyImport_ImportModule("math") : nullptr;
    if (math != nullptr) {
        n.point_copy = attr_of(host, "point_copy");
        n.tgpoint3 = n.point_copy ? attr_of(m, "TGPoint3") : nullptr;
        n.isfinite = n.tgpoint3 ? attr_of(math, "isfinite") : nullptr;
        bool ok = n.isfinite != nullptr;
        for (int k = 0; ok && k < 3; ++k) ok = (n.index[k] = PyLong_FromLong(k)) != nullptr;
        n.zero = ok ? PyFloat_FromDouble(0.0) : nullptr;
    }
    Py_XDECREF(math);
    Py_XDECREF(m);
    Py_XDECREF(host);
    auto drop = [](RowCallees& x) {
        Py_CLEAR(x.point_copy);
        Py_CLEAR(x.tgpoint3);
        Py_CLEAR(x.isfinite);
        Py_CLEAR(x.zero);
        for (PyObject*& i : x.index) Py_CLEAR(i);
    };
    if (n.zero == nullptr) {
        drop(n);
        return nullptr;
    }
    // The imports may have run Python that reached here and filled `c`.
    if (c.zero != nullptr) {
        drop(n);
        return &c;
    }
    c = n;
    return &c;
}

// ObjectClass.GetRadius's body after its two reads, on the values read: `if
// s > 0.0 and math.isfinite(s): return r * s; return r` -- `r` returned as
// the dict holds it (an int stays that int). Steals both references; a new
// reference, or nullptr with the error.
PyObject* radius_of(PyObject* r, PyObject* s) {
    int applies;
    if (PyFloat_CheckExact(s)) {
        // float.__gt__ and math.isfinite on an exact float, in C.
        const double v = PyFloat_AS_DOUBLE(s);
        applies = v > 0.0 && std::isfinite(v);
    } else {
        const RowCallees* c = row_callees();
        PyObject* gt = c ? PyObject_RichCompare(s, c->zero, Py_GT) : nullptr;
        applies = gt ? PyObject_IsTrue(gt) : -1;
        Py_XDECREF(gt);
        if (applies > 0) {
            PyObject* fin = PyObject_CallOneArg(c->isfinite, s);
            applies = fin ? PyObject_IsTrue(fin) : -1;
            Py_XDECREF(fin);
        }
    }
    PyObject* out = nullptr;
    if (applies > 0) {
        if (PyFloat_CheckExact(r) && PyFloat_CheckExact(s))
            out = PyFloat_FromDouble(PyFloat_AS_DOUBLE(r) * PyFloat_AS_DOUBLE(s));
        else out = PyNumber_Multiply(r, s);
    } else if (applies == 0) {
        out = Py_NewRef(r);
    }
    Py_DECREF(s);
    Py_DECREF(r);
    return out;
}

// ObjectClass.GetRadius: `r = self._radius; s = self._scale; ...` (radius_of).
PyObject* get_radius(PyObject* self, PyObject*) {
    PyObject* r = dict_field(g_radius, self);
    if (r == nullptr) return nullptr;
    PyObject* s = dict_field(g_scale, self);
    if (s == nullptr) {
        Py_DECREF(r);
        return nullptr;
    }
    return radius_of(r, s);
}

// PhysicsObjectClass.GetVelocityTG / GetVelocity: `_point_copy(self._velocity)`.
// The row's point is built once (the old body built the descriptor's point,
// then copied it); any other value goes through point_copy itself.
PyObject* velocity(PyObject* self) {
    double xyz[3];
    PyObject* v = nullptr;
    const int r = owned_point(g_velocity, self, xyz, &v);
    if (r < 0) return nullptr;
    if (r == 1) return make_point_nothrow(xyz[0], xyz[1], xyz[2]);
    const RowCallees* c = row_callees();
    PyObject* out = c ? PyObject_CallOneArg(c->point_copy, v) : nullptr;
    Py_DECREF(v);
    return out;
}

PyObject* get_velocity_tg(PyObject* self, PyObject*) { return velocity(self); }

// GetVelocity(self, space=DIRECTION_WORLD_SPACE): `space` is accepted and
// not read, as the body. The argument errors are CPython 3.11's for that
// signature (platform: the interpreter's wording), checked in its order
// (keywords, then the positional count).
PyObject* get_velocity(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                       PyObject* kwnames) {
    static const char* const kQual = "PhysicsObjectClass.GetVelocity";
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    bool space_set = nargs >= 1;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        PyObject* kw = PyTuple_GET_ITEM(kwnames, k);
        const bool is_space = PyUnicode_Check(kw) && PyUnicode_CompareWithASCIIString(kw, "space") == 0;
        const bool is_self = PyUnicode_Check(kw) && PyUnicode_CompareWithASCIIString(kw, "self") == 0;
        if (is_self || (is_space && space_set)) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", kQual, kw);
            return nullptr;
        }
        if (!is_space) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", kQual,
                         kw);
            return nullptr;
        }
        space_set = true;
    }
    if (nargs > 1) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 2 positional arguments but %zd were given", kQual,
                     nargs + 1);
        return nullptr;
    }
    return velocity(self);
}

// PhysicsObjectClass.GetAccelerationTG: `a = self._acceleration; if a is
// None: return TGPoint3(0.0, 0.0, 0.0); return TGPoint3(a[0], a[1], a[2])`.
// The row's three floats build the point directly; any other value takes
// the body's subscripts and TGPoint3 call.
PyObject* get_acceleration_tg(PyObject* self, PyObject*) {
    std::vector<double> vals;
    PyObject* a = nullptr;
    const int r = owned_opt_tuple(g_acceleration, self, &vals, &a);
    if (r < 0) return nullptr;
    if (r == 1) {
        if (vals.size() == 3) return make_point_nothrow(vals[0], vals[1], vals[2]);
        a = float_tuple(vals);
        if (a == nullptr) return nullptr;
    }
    if (a == Py_None) {
        Py_DECREF(a);
        return make_point_nothrow(0.0, 0.0, 0.0);
    }
    const RowCallees* c = row_callees();
    PyObject* item[3] = {nullptr, nullptr, nullptr};
    bool ok = c != nullptr;
    for (int k = 0; ok && k < 3; ++k) ok = (item[k] = PyObject_GetItem(a, c->index[k])) != nullptr;
    Py_DECREF(a);
    PyObject* out = ok ? PyObject_Vectorcall(c->tgpoint3, item, 3, nullptr) : nullptr;
    for (PyObject* i : item) Py_XDECREF(i);
    return out;
}

// `self.__dict__`, a new reference: the instance dict itself where the
// type resolves `__dict__` to ShipClass's own getset (and __getattribute__
// to object's) and the dict is built, else PyObject_GetAttr.
PyObject* instance_dict_of(PyObject* self) {
    if (resolve_field(g_ship_dict) < 0) return nullptr;
#if !defined(Py_GIL_DISABLED)
    if (g_ship_dict.state == 1 && field_type_fast(g_ship_dict, Py_TYPE(self))) {
        PyObject* d = k1_built_dict(self);
        if (d != nullptr) return Py_NewRef(d);
    }
#endif
    return PyObject_GetAttr(self, g_ship_dict.name_str);
}

// ShipClass.IsDoingInSystemWarp: `if self._insystem_warp_transit is not
// None: return 1; return 1 if self.__dict__.get("_doing_in_system_warp",
// False) else 0`.
PyObject* is_doing_in_system_warp(PyObject* self, PyObject*) {
    PyObject* t = dict_field(g_transit, self);
    if (t == nullptr) return nullptr;
    const bool transit = t != Py_None;
    Py_DECREF(t);
    if (transit) return PyLong_FromLong(1);
    static PyObject* key_slot = nullptr;
    static PyObject* get_slot = nullptr;
    PyObject* key = interned(key_slot, "_doing_in_system_warp");
    PyObject* get = key ? interned(get_slot, "get") : nullptr;
    if (get == nullptr) return nullptr;
    PyObject* d = instance_dict_of(self);
    if (d == nullptr) return nullptr;
    PyObject* v;
    if (PyDict_CheckExact(d)) {
        // dict.get (an exact dict's method cannot be replaced).
        v = PyDict_GetItemWithError(d, key);
        if (v == nullptr && PyErr_Occurred()) {
            Py_DECREF(d);
            return nullptr;
        }
        v = Py_NewRef(v ? v : Py_False);
    } else {
        PyObject* argv[3] = {d, key, Py_False};
        v = PyObject_VectorcallMethod(get, argv, 3 | PY_VECTORCALL_ARGUMENTS_OFFSET, nullptr);
    }
    Py_DECREF(d);
    if (v == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(v);
    Py_DECREF(v);
    return truth < 0 ? nullptr : PyLong_FromLong(truth);
}

// ShipClass.IsCloaked: `cloak = self._cloaking_subsystem; return 1 if
// (cloak is not None and cloak.IsCloaked()) else 0` -- the cloak asked
// through its own method (a subclass may override it).
PyObject* ship_is_cloaked(PyObject* self, PyObject*) {
    static PyObject* method_slot = nullptr;
    PyObject* method = interned(method_slot, "IsCloaked");
    if (method == nullptr) return nullptr;
    PyObject* cloak = dict_field(g_cloaking_subsystem, self);
    if (cloak == nullptr) return nullptr;
    if (cloak == Py_None) {
        Py_DECREF(cloak);
        return PyLong_FromLong(0);
    }
    PyObject* r = PyObject_CallMethodNoArgs(cloak, method);
    Py_DECREF(cloak);
    if (r == nullptr) return nullptr;
    const int truth = PyObject_IsTrue(r);
    Py_DECREF(r);
    return truth < 0 ? nullptr : PyLong_FromLong(truth);
}

// CloakingSubsystem.IsCloaked: `1 if self._cloak_state == self.CLOAK_CLOAKED
// else 0` (the constant read through the instance, as the body).
PyObject* cloak_is_cloaked(PyObject* self, PyObject*) {
    static PyObject* constant_slot = nullptr;
    PyObject* constant = interned(constant_slot, "CLOAK_CLOAKED");
    if (constant == nullptr) return nullptr;
    RowScalar row;
    PyObject* x = nullptr;
    const int r = owned_scalar(g_cloak_state, self, &row, &x);
    if (r < 0) return nullptr;
    PyObject* y = PyObject_GetAttr(self, constant);
    if (y == nullptr) {
        Py_XDECREF(x);
        return nullptr;
    }
    int eq = -1;
    if (r == 1 && row.type == ScalarType::kInt && PyLong_CheckExact(y)) {
        // int.__eq__ of two exact ints, in C.
        int overflow = 0;
        const long long yv = PyLong_AsLongLongAndOverflow(y, &overflow);
        eq = overflow == 0 && yv == row.i;
    } else {
        if (r == 1) x = scalar_object(row);
        PyObject* c = x ? PyObject_RichCompare(x, y, Py_EQ) : nullptr;
        eq = c ? PyObject_IsTrue(c) : -1;
        Py_XDECREF(c);
    }
    Py_XDECREF(x);
    Py_DECREF(y);
    return eq < 0 ? nullptr : PyLong_FromLong(eq);
}

// ── The death family (Stage 4b Task 4) ─────────────────────────────────────
// DamageableObject.IsDead / IsDying / GetLifeTime over the C++-owned `_dead`,
// `_dying`, `_life_time` (OwnedScalar bool, bool, float), each exactly its
// deleted body (oracle_app_getters.py DEATH_GETTERS): the same reads in the
// same order, each truth tested once, as the bytecode does
// (POP_JUMP_IF_TRUE / _FALSE), and `_life_time` not read when `_dying` is
// true.

FieldRef g_dead{"engine.appc.objects", "DamageableObject", "_dead", FieldKind::kScalar};
FieldRef g_dying{"engine.appc.objects", "DamageableObject", "_dying", FieldKind::kScalar};
FieldRef g_life_time{"engine.appc.objects", "DamageableObject", "_life_time",
                     FieldKind::kScalar};

// The truth of an owned scalar read, once: 1 / 0, -1 with an error. A row
// value is its Python object's truth without building it (a float is true
// unless == 0.0, NaN included; a bool or int unless 0).
int owned_truth(FieldRef& f, PyObject* self) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1) return row.type == ScalarType::kFloat ? row.f != 0.0 : row.i != 0;
    const int t = PyObject_IsTrue(obj);
    Py_DECREF(obj);
    return t;
}

// objects' globals and the builtins its functions get, held for good, for
// IsDying's LOAD_GLOBAL of DYING_THRESHOLD; nullptr with the import's error
// (tried again next time). Our design: read at call time, as the body did,
// not a C constant (a test or a mod may rebind it).
struct ObjectsGlobals {
    PyObject* globals = nullptr;
    PyObject* builtins = nullptr;
    PyObject* threshold = nullptr;  // "DYING_THRESHOLD", interned
};

const ObjectsGlobals* objects_globals() {
    static ObjectsGlobals g;
    if (g.threshold != nullptr) return &g;
    PyObject* m = PyImport_ImportModule("engine.appc.objects");
    if (m == nullptr) return nullptr;
    PyObject* globals = Py_NewRef(PyModule_GetDict(m));
    Py_DECREF(m);
    PyObject* builtins = builtins_for(globals);
    PyObject* name = PyUnicode_InternFromString("DYING_THRESHOLD");
    if (name == nullptr) {
        Py_DECREF(builtins);
        Py_DECREF(globals);
        return nullptr;
    }
    // The import may have run Python that reached here and filled `g`.
    if (g.threshold != nullptr) {
        Py_DECREF(name);
        Py_DECREF(builtins);
        Py_DECREF(globals);
        return &g;
    }
    g.globals = globals;
    g.builtins = builtins;
    g.threshold = name;
    return &g;
}

PyObject* is_dead(PyObject* self, PyObject*) {
    const int t = owned_truth(g_dead, self);
    return t < 0 ? nullptr : PyLong_FromLong(t);
}

// `1 if (self._dying or self._life_time < DYING_THRESHOLD) else 0`.
PyObject* is_dying(PyObject* self, PyObject*) {
    const int dying = owned_truth(g_dying, self);
    if (dying < 0) return nullptr;
    if (dying) return PyLong_FromLong(1);
    RowScalar row;
    PyObject* life = nullptr;
    const int r = owned_scalar(g_life_time, self, &row, &life);
    if (r < 0) return nullptr;
    const ObjectsGlobals* g = objects_globals();
    PyObject* thr = g ? load_global(g->globals, g->builtins, g->threshold) : nullptr;
    if (thr == nullptr) {
        Py_XDECREF(life);
        return nullptr;
    }
    int lt;
    if (PyFloat_CheckExact(thr) && r == 1 && row.type == ScalarType::kFloat) {
        // float.__lt__ of two floats, in C (NaN is never less).
        lt = row.f < PyFloat_AS_DOUBLE(thr);
    } else if (PyFloat_CheckExact(thr) && r == 0 && PyFloat_CheckExact(life)) {
        lt = PyFloat_AS_DOUBLE(life) < PyFloat_AS_DOUBLE(thr);
    } else {
        if (r == 1) life = scalar_object(row);
        PyObject* c = life ? PyObject_RichCompare(life, thr, Py_LT) : nullptr;
        lt = c ? PyObject_IsTrue(c) : -1;
        Py_XDECREF(c);
    }
    Py_XDECREF(life);
    Py_DECREF(thr);
    return lt < 0 ? nullptr : PyLong_FromLong(lt);
}

PyObject* get_life_time(PyObject* self, PyObject*) {
    return owned_scalar_object(g_life_time, self);
}

// ── The condition getters (Stage 4b Task 5) ───────────────────────────────
// ShipSubsystem.GetMaxCondition / GetConditionPercentage / IsDisabled, each
// exactly its deleted body (oracle_app_getters.py CONDITION_GETTERS): the
// same reads in the same order (IsDisabled reads `_max_condition` twice, as
// the body does), each comparison and arithmetic step Python's (an IEEE
// double op where both operands are floats, else the object protocol), and
// min / max as the builtins fold them. `_condition`, `_max_condition` and
// `_disabled_percentage` are OwnedScalar(float) (the owned-read family
// above); `_property` is a PartKeyRefField (the dict is the truth).
//
// The property's max. The body calls `prop.GetMaxCondition()`; for a stock
// property that is TGModelProperty.__getattr__'s generated getter, whose
// whole effect is `prop._data.get(("MaxCondition", ()), None)`. The C getter
// does that dict read itself only where it is the same answer (our design,
// the brief's ruling, decided per type version and never per call): the
// property's type resolves GetMaxCondition through TGModelProperty's own
// __getattr__ and _field_value (no class defines GetMaxCondition or `_data`;
// object's __getattribute__), and the instance names neither method and
// holds `_data` as an exact dict. Anything else is the Python call. The
// mirror's Property row (MaxCondition / _set / _ok) is NOT read: it is
// pushed only while the mirror is on (push_property), so a max written with
// the mirror off leaves it stale once the mirror is back on, and the body
// read the bag (test_stage4b_condition_getters.py pins that case).
// `_hashable_key(())` is `()` (`hash(())` succeeds): the helper is the held
// module global's behaviour, not looked up per call (the Appc contract, as
// Task 3's held callees).

FieldRef g_property{"engine.appc.subsystems", "ShipSubsystem", "_property", FieldKind::kDict};
FieldRef g_max_condition{"engine.appc.subsystems", "ShipSubsystem", "_max_condition",
                         FieldKind::kScalar};
FieldRef g_condition{"engine.appc.subsystems", "ShipSubsystem", "_condition",
                     FieldKind::kScalar};
FieldRef g_disabled_percentage{"engine.appc.subsystems", "ShipSubsystem",
                               "_disabled_percentage", FieldKind::kScalar};

// A larger direct-mapped verdict cache than kVerdicts: about fifteen
// property classes and twenty subsystem classes reach these getters.
constexpr std::size_t kTypeVerdicts = 64;
using TypeVerdicts = std::array<Verdict, kTypeVerdicts>;

// `decide(t)` for type `t`, cached per valid version tag (dict_ok's rule).
template <class Decide>
bool type_verdict(TypeVerdicts& cache, PyTypeObject* t, Decide&& decide) {
    unsigned int tag = valid_tag(t);
    if (tag != 0) {
        const Verdict& v = cache[tag % kTypeVerdicts];
        if (v.tag == tag) return v.dict_ok;
    }
    const bool ok = decide(t);
    tag = valid_tag(t);
    if (tag != 0) cache[tag % kTypeVerdicts] = Verdict{tag, ok};
    return ok;
}

// What the stock property read needs, resolved once (held for good), or
// nullptr with the import's error (tried again next time).
struct PropertyFacts {
    PyObject* getattr_fn = nullptr;      // TGModelProperty.__dict__["__getattr__"]
    PyObject* field_value_fn = nullptr;  // TGModelProperty.__dict__["_field_value"]
    getattrofunc getattro = nullptr;     // TGModelProperty's tp_getattro
    PyObject* key = nullptr;             // ("MaxCondition", ())
    PyObject* get_max = nullptr;         // "GetMaxCondition", interned
    PyObject* getattr_name = nullptr;    // "__getattr__"
    PyObject* field_value = nullptr;     // "_field_value"
    PyObject* data = nullptr;            // "_data"
    TypeVerdicts verdicts{};
};

// "GetMaxCondition", interned, or nullptr with MemoryError (tried again
// next time).
PyObject* get_max_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetMaxCondition");
}

// The class's own function `name`, checked to be the engine's (defined in
// its module's namespace `module_dict` under that qualname), or nullptr (a
// SystemError "<who>: <qualname> is not the engine's").
PyObject* own_function(PyObject* cls, PyObject* module_dict, const char* name,
                       const char* qualname, const char* who) {
    PyObject* f = PyDict_GetItemString(reinterpret_cast<PyTypeObject*>(cls)->tp_dict, name);
    PyObject* q = f && PyFunction_Check(f)
                      ? reinterpret_cast<PyFunctionObject*>(f)->func_qualname
                      : nullptr;
    if (q == nullptr || PyFunction_GET_GLOBALS(f) != module_dict ||
        PyUnicode_CompareWithASCIIString(q, qualname) != 0) {
        PyErr_Format(PyExc_SystemError, "%s: %s is not the engine's", who, qualname);
        return nullptr;
    }
    return Py_NewRef(f);
}

void drop_facts(PropertyFacts& x) {
    Py_CLEAR(x.getattr_fn);
    Py_CLEAR(x.field_value_fn);
    Py_CLEAR(x.key);
    Py_CLEAR(x.get_max);
    Py_CLEAR(x.getattr_name);
    Py_CLEAR(x.field_value);
    Py_CLEAR(x.data);
}

// The facts of TGModelProperty `cls` (its module's namespace `md`) into
// *out: 0, or -1 with an error (*out left empty).
int resolve_property_facts(PyObject* cls, PyObject* md, PropertyFacts* out) {
    PropertyFacts n;
    bool ok = PyType_Check(cls);
    if (!ok) PyErr_SetString(PyExc_TypeError, "condition getters: TGModelProperty is not a class");
    if (ok) ok = (n.getattr_fn = own_function(cls, md, "__getattr__",
                                              "TGModelProperty.__getattr__",
                                              "condition getters")) != nullptr;
    if (ok) ok = (n.field_value_fn = own_function(cls, md, "_field_value",
                                                  "TGModelProperty._field_value",
                                                  "condition getters")) != nullptr;
    if (ok) n.getattro = reinterpret_cast<PyTypeObject*>(cls)->tp_getattro;
    if (ok) ok = (n.get_max = Py_XNewRef(get_max_name())) != nullptr;
    if (ok) ok = (n.getattr_name = PyUnicode_InternFromString("__getattr__")) != nullptr;
    if (ok) ok = (n.field_value = PyUnicode_InternFromString("_field_value")) != nullptr;
    if (ok) ok = (n.data = PyUnicode_InternFromString("_data")) != nullptr;
    if (ok) {
        PyObject* empty = PyTuple_New(0);
        PyObject* field = empty ? PyUnicode_FromString("MaxCondition") : nullptr;
        n.key = field ? PyTuple_Pack(2, field, empty) : nullptr;
        Py_XDECREF(field);
        Py_XDECREF(empty);
        ok = n.key != nullptr;
    }
    if (!ok) {
        drop_facts(n);
        return -1;
    }
    *out = n;
    return 0;
}

// The facts, held for good. Taken EAGERLY (our design): properties.py
// registers TGModelProperty right after its class body
// (c_getters.register_property_template -> condition_register_property),
// so the held __getattr__ / _field_value are the pristine ones, and a later
// patch is only ever seen as a per-type mismatch (the Python call).
PropertyFacts g_property_facts;

// The facts, or nullptr when they cannot be had: then the bag is never
// read in C and every property is asked through Python. NEVER raises: the
// resolve is not part of the body, so a failure of it (no registration
// and a lazy resolve that finds the functions already replaced, an import
// failure) clears the error it made itself and the caller makes the
// body's own call (Task 5 review fix 1). No error is pending on entry.
PropertyFacts* property_facts() {
    if (g_property_facts.key != nullptr) return &g_property_facts;
    PyObject* m = PyImport_ImportModule("engine.appc.properties");
    PyObject* cls = m ? attr_of(m, "TGModelProperty") : nullptr;
    PropertyFacts n;
    const int rc = cls ? resolve_property_facts(cls, PyModule_GetDict(m), &n) : -1;
    Py_XDECREF(cls);
    Py_XDECREF(m);
    if (rc < 0) {
        PyErr_Clear();  // this resolve's own error, never the body's
        return nullptr;
    }
    // The import may have run Python that registered the facts meanwhile.
    if (g_property_facts.key != nullptr) {
        drop_facts(n);
        return &g_property_facts;
    }
    g_property_facts = n;
    return &g_property_facts;
}

// condition_register_property(cls) -> None: hold TGModelProperty's facts
// (properties.py, right after the class body). A second registration (a
// reload) replaces them and forgets every per-type verdict. Raises
// TypeError / SystemError when `cls` is not the engine's class.
PyObject* condition_register_property(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError,
                     "condition_register_property: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    PyObject* modname = PyObject_GetAttrString(cls, "__module__");
    PyObject* m = modname ? PyImport_GetModule(modname) : nullptr;
    Py_XDECREF(modname);
    if (m == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "condition_register_property: the class's module is not loaded");
        return nullptr;
    }
    PropertyFacts n;
    const int rc = resolve_property_facts(cls, PyModule_GetDict(m), &n);
    Py_DECREF(m);
    if (rc < 0) return nullptr;
    drop_facts(g_property_facts);
    g_property_facts = n;
    Py_RETURN_NONE;
}

// `prop.GetMaxCondition()` answered by the bag read: 1 with *pm (a new
// reference; nullptr with the dict lookup's error, which the body's try
// sees), 0 when the read is not provably the same, or the facts cannot be
// had (the caller makes the Python call; nothing observable ran).
int bag_max_condition(PyObject* prop, PyObject** pm) {
#if defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked (as from_dict).
    (void)prop;
    (void)pm;
    return 0;
#else
    PropertyFacts* f = property_facts();
    if (f == nullptr) return 0;
    PyTypeObject* t = Py_TYPE(prop);
    const bool stock = type_verdict(f->verdicts, t, [f](PyTypeObject* x) {
        return x->tp_getattro == f->getattro &&
               _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
               _PyType_Lookup(x, f->get_max) == nullptr &&
               _PyType_Lookup(x, f->getattr_name) == f->getattr_fn &&
               _PyType_Lookup(x, f->field_value) == f->field_value_fn &&
               _PyType_Lookup(x, f->data) == nullptr;
    });
    if (!stock) return 0;
    // The instance dict, after the last point Python could run (the
    // resolve's import): str keys only, so these lookups run none.
    PyObject* d = k1_built_dict(prop);
    if (d == nullptr || !str_keys_only(d)) return 0;
    if (PyDict_GetItemWithError(d, f->get_max) != nullptr ||
        PyDict_GetItemWithError(d, f->field_value) != nullptr)
        return 0;
    PyObject* data = PyDict_GetItemWithError(d, f->data);
    if (data == nullptr || !PyDict_CheckExact(data)) return 0;
    // dict.get(key, None): the lookup a key's __eq__ may run is the body's
    // own (an exact dict's get cannot be replaced). Held across it.
    Py_INCREF(data);
    PyObject* v = PyDict_GetItemWithError(data, f->key);
    Py_XINCREF(v);
    const bool err = v == nullptr && PyErr_Occurred();
    Py_DECREF(data);
    *pm = err ? nullptr : (v ? v : Py_NewRef(Py_None));
    return 1;
#endif
}

// A value read for the body's arithmetic: a double where it is a float (a
// float row, or an exact float object), else the object (a new reference).
// Non-copyable owner of `obj`.
struct Num {
    PyObject* obj = nullptr;
    double d = 0.0;
    Num() = default;
    Num(const Num&) = delete;
    Num& operator=(const Num&) = delete;
    ~Num() { Py_XDECREF(obj); }
    bool is_double() const { return obj == nullptr; }
    // Takes `o` (a new reference): an exact float becomes its double.
    void take(PyObject* o) {
        if (PyFloat_CheckExact(o)) {
            d = PyFloat_AS_DOUBLE(o);
            Py_DECREF(o);
        } else {
            obj = o;
        }
    }
    // An exact float held as an object becomes its double (the result of
    // a call, kept as an object where its identity is the answer).
    void normalize() {
        if (obj != nullptr && PyFloat_CheckExact(obj)) {
            d = PyFloat_AS_DOUBLE(obj);
            Py_CLEAR(obj);
        }
    }
    // The value as a Python object, a new reference (nullptr: an error).
    PyObject* object() const { return obj ? Py_NewRef(obj) : PyFloat_FromDouble(d); }
};

// `self.<f>` (an OwnedScalar) into *out. 0, or -1 with an error.
int read_num(FieldRef& f, PyObject* self, Num* out) {
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(f, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1) {
        if (row.type == ScalarType::kFloat) {
            out->d = row.f;
            return 0;
        }
        obj = scalar_object(row);
        if (obj == nullptr) return -1;
    }
    out->take(obj);
    return 0;
}

// The body's constants, held: 0.0, 1.0 and the int 0.
struct CondConsts {
    PyObject* fzero = nullptr;
    PyObject* fone = nullptr;
    PyObject* izero = nullptr;
};

const CondConsts* cond_consts() {
    static CondConsts c;
    if (c.izero != nullptr) return &c;
    PyObject* a = PyFloat_FromDouble(0.0);
    PyObject* b = a ? PyFloat_FromDouble(1.0) : nullptr;
    PyObject* z = b ? PyLong_FromLong(0) : nullptr;
    if (z == nullptr) {
        Py_XDECREF(a);
        Py_XDECREF(b);
        return nullptr;
    }
    c.fzero = a;
    c.fone = b;
    c.izero = z;
    return &c;
}

// The truth of `a <op> b`, once: 1 / 0, -1 with an error. Two doubles
// compare in C (float.__richcmp__ of two floats; NaN compares false; a
// float against the int 0 is the same exact comparison); else Python's
// comparison and its truth.
int num_compare(const Num& a, const Num& b, int op) {
    if (a.is_double() && b.is_double()) {
        switch (op) {
            case Py_LE: return a.d <= b.d;
            case Py_LT: return a.d < b.d;
            case Py_GT: return a.d > b.d;
            default: break;
        }
    }
    PyObject* x = a.object();
    PyObject* y = x ? b.object() : nullptr;
    PyObject* c = y ? PyObject_RichCompare(x, y, op) : nullptr;
    Py_XDECREF(x);
    Py_XDECREF(y);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `a <op> k` for a held constant `k` (its double `kd`, its object `ko`):
// as num_compare, `ko` used as is for the object comparison.
int num_compare_const(const Num& a, double kd, PyObject* ko, int op) {
    if (a.is_double() && PyFloat_CheckExact(ko)) {
        Num k;
        k.d = kd;
        return num_compare(a, k, op);
    }
    if (a.is_double() && PyLong_CheckExact(ko) && op == Py_LE && kd == 0.0)
        return a.d <= 0.0;  // float <= int 0: exact (NaN false)
    PyObject* x = a.object();
    PyObject* c = x ? PyObject_RichCompare(x, ko, op) : nullptr;
    Py_XDECREF(x);
    if (c == nullptr) return -1;
    const int t = PyObject_IsTrue(c);
    Py_DECREF(c);
    return t;
}

// `a * b` / `a / b` into *out (Python's operator unless both are doubles;
// float division by zero raises as float.__truediv__). 0, or -1.
int num_binop(const Num& a, const Num& b, bool divide, Num* out) {
    if (a.is_double() && b.is_double()) {
        if (!divide) {
            out->d = a.d * b.d;
            return 0;
        }
        if (b.d == 0.0) {
            PyErr_SetString(PyExc_ZeroDivisionError, "float division by zero");
            return -1;
        }
        out->d = a.d / b.d;
        return 0;
    }
    PyObject* x = a.object();
    PyObject* y = x ? b.object() : nullptr;
    PyObject* r = y ? (divide ? PyNumber_TrueDivide(x, y) : PyNumber_Multiply(x, y)) : nullptr;
    Py_XDECREF(x);
    Py_XDECREF(y);
    if (r == nullptr) return -1;
    out->take(r);
    return 0;
}

// The body of GetMaxCondition, its result in *out: an object (pm itself
// for an exact float pm, as `float(pm)` returns it; the dict's
// `_max_condition` as held) or the row's double. 0, or -1 with an error.
int max_condition(PyObject* self, Num* out) {
    PyObject* prop = dict_field(g_property, self);
    if (prop == nullptr) return -1;
    if (prop != Py_None) {
        // try: pm = prop.GetMaxCondition() / except Exception: pm = None
        PyObject* pm = nullptr;
        if (bag_max_condition(prop, &pm) == 0) {
            PyObject* name = get_max_name();
            if (name == nullptr) {
                Py_DECREF(prop);
                return -1;
            }
            pm = PyObject_CallMethodNoArgs(prop, name);
        }
        Py_DECREF(prop);
        if (pm == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
            PyErr_Clear();
            pm = Py_NewRef(Py_None);
        }
        // if pm is not None and float(pm) > 0.0: return float(pm)
        if (pm != Py_None) {
            if (PyFloat_CheckExact(pm)) {
                // float(pm) is pm itself.
                if (PyFloat_AS_DOUBLE(pm) > 0.0) {
                    out->obj = pm;
                    return 0;
                }
            } else {
                // float(x) is PyNumber_Float(x) (float_new_impl; an exact
                // str goes to PyFloat_FromString either way), whose result
                // is an exact float (platform: 3.11+). Called twice, as the
                // body calls it twice.
                PyObject* f1 = PyNumber_Float(pm);
                if (f1 == nullptr) {
                    Py_DECREF(pm);
                    return -1;
                }
                const bool gt = PyFloat_AS_DOUBLE(f1) > 0.0;
                Py_DECREF(f1);
                if (gt) {
                    out->obj = PyNumber_Float(pm);
                    Py_DECREF(pm);
                    return out->obj ? 0 : -1;
                }
            }
        }
        Py_DECREF(pm);
    } else {
        Py_DECREF(prop);
    }
    // return self._max_condition
    RowScalar row;
    PyObject* obj = nullptr;
    const int r = owned_scalar(g_max_condition, self, &row, &obj);
    if (r < 0) return -1;
    if (r == 1 && row.type == ScalarType::kFloat) {
        out->d = row.f;
        return 0;
    }
    out->obj = r == 1 ? scalar_object(row) : obj;
    return out->obj ? 0 : -1;
}

PyObject* get_max_condition(PyObject* self, PyObject*) {
    Num mx;
    if (max_condition(self, &mx) < 0) return nullptr;
    return mx.object();
}

// Does type `t` call the fixed getter `id` for `self.<name>()`? Its MRO
// resolves the name to a fixed descriptor bound to `id` (found by its
// PyMethodDef) whose class `t` is a subclass of, under object's
// __getattribute__. Per type version, in `cache` (one per (name, id)).
bool calls_own_fixed(TypeVerdicts& cache, PyTypeObject* t, PyObject* name, const char* id) {
    return type_verdict(cache, t, [name, id](PyTypeObject* x) {
        if (_PyType_Lookup(x, getattribute_name()) != object_getattribute()) return false;
        PyObject* found = _PyType_Lookup(x, name);
        if (found == nullptr || !Py_IS_TYPE(found, &PyMethodDescr_Type)) return false;
        const PyMethodDef* md = reinterpret_cast<PyMethodDescrObject*>(found)->d_method;
        for (const auto& d : defs()) {
            if (&d->def != md) continue;
            return d->fixed_id != nullptr && std::strcmp(d->fixed_id, id) == 0 &&
                   PyType_IsSubtype(x, reinterpret_cast<PyDescrObject*>(found)->d_type);
        }
        return false;
    });
}

// Does type `t` call this very getter for `self.GetMaxCondition()`?
TypeVerdicts g_own_max_verdicts{};

bool calls_own_max_condition(PyTypeObject* t, PyObject* name) {
    return calls_own_fixed(g_own_max_verdicts, t, name, "ShipSubsystem.GetMaxCondition");
}

// `self.GetMaxCondition()` into *out: this getter's body directly where the
// call would reach it (no instance attribute of that name: the dict is
// built, str-keyed, and lacks it), else the method call. 0, or -1.
int call_max_condition(PyObject* self, Num* out) {
    PyObject* name = get_max_name();
    if (name == nullptr) return -1;
#if !defined(Py_GIL_DISABLED)
    if (calls_own_max_condition(Py_TYPE(self), name)) {
        PyObject* d = k1_built_dict(self);
        if (d != nullptr && str_keys_only(d) && PyDict_GetItemWithError(d, name) == nullptr) {
            if (max_condition(self, out) < 0) return -1;
            out->normalize();
            return 0;
        }
    }
#endif
    PyObject* r = PyObject_CallMethodNoArgs(self, name);
    if (r == nullptr) return -1;
    out->take(r);
    return 0;
}

// `mx = self.GetMaxCondition(); if mx <= 0: return 0.0; return max(0.0,
// min(1.0, self._condition / mx))`. min / max are the builtins' left fold
// over two items: min(a, b) is b when `b < a`, else a; max(a, b) is b when
// `b > a`, else a (PyObject_RichCompareBool(item, best, op)), so a NaN
// quotient reads 1.0.
PyObject* get_condition_percentage(PyObject* self, PyObject*) {
    const CondConsts* k = cond_consts();
    if (k == nullptr) return nullptr;
    Num mx;
    if (call_max_condition(self, &mx) < 0) return nullptr;
    const int le = num_compare_const(mx, 0.0, k->izero, Py_LE);
    if (le < 0) return nullptr;
    if (le) return PyFloat_FromDouble(0.0);
    Num cond;
    if (read_num(g_condition, self, &cond) < 0) return nullptr;
    Num q;
    if (num_binop(cond, mx, true, &q) < 0) return nullptr;
    if (q.is_double()) {
        const double lo = q.d < 1.0 ? q.d : 1.0;
        return PyFloat_FromDouble(lo > 0.0 ? lo : 0.0);
    }
    // min(1.0, q), then max(0.0, that), on objects.
    int lt = PyObject_RichCompareBool(q.obj, k->fone, Py_LT);
    if (lt < 0) return nullptr;
    PyObject* lo = lt ? q.obj : k->fone;
    const int gt = PyObject_RichCompareBool(lo, k->fzero, Py_GT);
    if (gt < 0) return nullptr;
    return Py_NewRef(gt ? lo : k->fzero);
}

// `if self._max_condition <= 0.0: return 0; threshold =
// self._disabled_percentage * self._max_condition; return 1 if
// self._condition <= threshold else 0`.
PyObject* is_disabled(PyObject* self, PyObject*) {
    const CondConsts* k = cond_consts();
    if (k == nullptr) return nullptr;
    Num m1;
    if (read_num(g_max_condition, self, &m1) < 0) return nullptr;
    const int le = num_compare_const(m1, 0.0, k->fzero, Py_LE);
    if (le < 0) return nullptr;
    if (le) return PyLong_FromLong(0);
    Num dp, m2, threshold, cond;
    if (read_num(g_disabled_percentage, self, &dp) < 0) return nullptr;
    if (read_num(g_max_condition, self, &m2) < 0) return nullptr;
    if (num_binop(dp, m2, false, &threshold) < 0) return nullptr;
    if (read_num(g_condition, self, &cond) < 0) return nullptr;
    const int dis = num_compare(cond, threshold, Py_LE);
    return dis < 0 ? nullptr : PyLong_FromLong(dis);
}

// ── GetRelativePositionInfo (Stage 4b Task 6) ─────────────────────────────
// ShipClass.GetRelativePositionInfo(target_vec), METH_O, exactly its deleted
// body (oracle_app_getters.py ShipClass_GetRelativePositionInfo):
//
//     loc = self.GetWorldLocation()
//     diff = TGPoint3(target_vec.x - loc.x, target_vec.y - loc.y,
//                     target_vec.z - loc.z)
//     distance = diff.Length()
//     if distance < 1e-9: return diff, 0.0, TGPoint3(0.0, 0.0, 0.0), 0.0
//     unit = TGPoint3(diff.x / distance, diff.y / distance, diff.z / distance)
//     forward = self.GetWorldRotation().GetCol(1)
//     cos_a = unit.x * forward.x + unit.y * forward.y + unit.z * forward.z
//     if cos_a > 1.0: cos_a = 1.0
//     elif cos_a < -1.0: cos_a = -1.0
//     return diff, distance, unit, math.acos(cos_a)
//
// Every step is the body's Python-level operation, in its order (the
// generic path: the method calls through LOAD_METHOD's lookup, the
// attribute reads, PyNumber_* arithmetic, rich comparisons and their truth,
// `TGPoint3` looked up in ships' globals at each use, LOAD_GLOBAL's way).
// Where C can prove a step's answer it computes it in doubles instead, with
// the same IEEE operations in the same order (file-local, -ffp-contract=off):
//
// * `self.GetWorldLocation()` / `self.GetWorldRotation()` reach the Task 2
//   store getters (the type resolves the name to that fixed descriptor,
//   found by its PyMethodDef, under object's __getattribute__, per type
//   version; the instance dict does not shadow it): the store is read
//   directly, no TGPoint3 / TGMatrix3 built. Else the method call.
// * A point's coordinates are its slots' doubles where it is an exact
//   TGPoint3 whose class is stock (below) and whose three slots hold exact
//   floats: `p.x` is then the slot's float. Same for TGMatrix3's m01 / m11
//   / m21, which `GetCol(1)` returns as a TGPoint3's x / y / z.
// * `TGPoint3(a, b, c)` with exact floats, the global being the registered
//   class and the class stock, is make_point (float() of an exact float is
//   that float); `diff.Length()` is sqrt((x*x + y*y) + z*z).
// * `math.acos` of a double in [-1, 1] or a NaN (the only values the clamp
//   lets through) is libm's acos, as math.acos's math_1 calls it (no error
//   possible). Elsewhere the held `math.acos` itself is called.
//
// "Stock" (our design, the brief's ruling) is a class fact decided per type
// version, never per call: TGPoint3's metatype is `type`, its tp_new is
// object's, its tp_init the one registered, its tp_getattro / tp_setattro
// the generic ones, and `__init__`, `Length`, `x`, `y`, `z` resolve to the
// members held at registration (math.py, right after both class bodies:
// c_getters.register_vector_templates -> relpos_register_vectors); for
// TGMatrix3, the generic tp_getattro and `GetCol`, `m01`, `m11`, `m21` held
// the same way. A later patch of any of them makes the type's verdict
// false: the generic path, which calls the patch. Without a registration
// there is no fast path (never an error). Held, not followed (the Appc
// contract, as Task 5's held helpers): the module globals INSIDE those
// engine methods (math.py's `_math`, `TGPoint3`, `float`), and the body's
// own `import math` / `_math.acos` lookup (the brief: libm's acos, as
// math.acos; the held `math.acos` in the generic path).

// An owned reference, released at scope exit. Non-copyable.
struct Own {
    PyObject* p = nullptr;
    Own() = default;
    explicit Own(PyObject* o) : p(o) {}
    Own(const Own&) = delete;
    Own& operator=(const Own&) = delete;
    ~Own() { Py_XDECREF(p); }
    void reset(PyObject* o) {
        Py_XDECREF(p);
        p = o;
    }
    explicit operator bool() const { return p != nullptr; }
};

// What registration holds (strong references; intentionally leaked).
struct VecFacts {
    PyTypeObject* point = nullptr;   // TGPoint3
    PyTypeObject* matrix = nullptr;  // TGMatrix3
    initproc point_init = nullptr;   // TGPoint3's tp_init at registration
    PyObject* init = nullptr;        // TGPoint3.__init__
    PyObject* length = nullptr;      // TGPoint3.Length
    PyObject* xyz[3] = {};           // TGPoint3.x / .y / .z (member descriptors)
    Py_ssize_t xyz_off[3] = {};
    PyObject* get_col = nullptr;     // TGMatrix3.GetCol
    PyObject* col1[3] = {};          // TGMatrix3.m01 / .m11 / .m21
    Py_ssize_t col1_off[3] = {};
    // Interned names for the per-type checks.
    PyObject* n_init = nullptr;
    PyObject* n_length = nullptr;
    PyObject* n_xyz[3] = {};
    PyObject* n_get_col = nullptr;
    PyObject* n_col1[3] = {};
};
VecFacts g_vec;
TypeVerdicts g_point_verdicts{};
TypeVerdicts g_matrix_verdicts{};

void drop_vec(VecFacts& v) {
    Py_CLEAR(v.point);
    Py_CLEAR(v.matrix);
    Py_CLEAR(v.init);
    Py_CLEAR(v.length);
    Py_CLEAR(v.get_col);
    Py_CLEAR(v.n_init);
    Py_CLEAR(v.n_length);
    Py_CLEAR(v.n_get_col);
    for (int k = 0; k < 3; ++k) {
        Py_CLEAR(v.xyz[k]);
        Py_CLEAR(v.col1[k]);
        Py_CLEAR(v.n_xyz[k]);
        Py_CLEAR(v.n_col1[k]);
    }
}

// Is TGPoint3 (`x`) still as registered? Per type version.
bool point_type_stock(PyTypeObject* x) {
    if (!Py_IS_TYPE(x, &PyType_Type) || x->tp_new != PyBaseObject_Type.tp_new ||
        x->tp_init != g_vec.point_init || x->tp_getattro != PyObject_GenericGetAttr ||
        x->tp_setattro != PyObject_GenericSetAttr)
        return false;
    if (_PyType_Lookup(x, g_vec.n_init) != g_vec.init ||
        _PyType_Lookup(x, g_vec.n_length) != g_vec.length)
        return false;
    for (int k = 0; k < 3; ++k)
        if (_PyType_Lookup(x, g_vec.n_xyz[k]) != g_vec.xyz[k]) return false;
    return true;
}

// Is TGMatrix3 (`x`) still as registered? Per type version.
bool matrix_type_stock(PyTypeObject* x) {
    if (x->tp_getattro != PyObject_GenericGetAttr ||
        _PyType_Lookup(x, g_vec.n_get_col) != g_vec.get_col)
        return false;
    for (int k = 0; k < 3; ++k)
        if (_PyType_Lookup(x, g_vec.n_col1[k]) != g_vec.col1[k]) return false;
    return true;
}

bool point_stock() {
#if defined(Py_GIL_DISABLED)
    return false;  // platform: the verdict cache is unlocked (as from_dict)
#else
    return g_vec.point != nullptr && type_verdict(g_point_verdicts, g_vec.point, point_type_stock);
#endif
}

// GetCol(1)'s answer is provable: TGMatrix3 stock, and the TGPoint3 it
// builds stock too.
bool col1_stock() {
    return g_vec.matrix != nullptr && point_stock() &&
           type_verdict(g_matrix_verdicts, g_vec.matrix, matrix_type_stock);
}

// The three object slots at `off` of `o` as doubles, when all hold exact
// floats. Reads no Python, sets no error.
bool slot_doubles(PyObject* o, const Py_ssize_t off[3], double v[3]) {
    char* base = reinterpret_cast<char*>(o);
    for (int k = 0; k < 3; ++k) {
        PyObject* f = *reinterpret_cast<PyObject**>(base + off[k]);
        if (f == nullptr || !PyFloat_CheckExact(f)) return false;
        v[k] = PyFloat_AS_DOUBLE(f);
    }
    return true;
}

// `o.x`, `o.y`, `o.z` as doubles, where provably the slots' floats.
bool point_doubles(PyObject* o, double v[3]) {
    return g_vec.point != nullptr && Py_IS_TYPE(o, g_vec.point) && point_stock() &&
           slot_doubles(o, g_vec.xyz_off, v);
}

// `m.GetCol(1)`'s x, y, z as doubles, where provably m01, m11, m21.
bool col1_doubles(PyObject* m, double v[3]) {
    return g_vec.matrix != nullptr && Py_IS_TYPE(m, g_vec.matrix) && col1_stock() &&
           slot_doubles(m, g_vec.col1_off, v);
}

// The member descriptor `name` in `t`'s own dict (a strong reference) and
// its offset, or nullptr with SystemError.
PyObject* own_member(PyTypeObject* t, const char* name, Py_ssize_t* off) {
    PyObject* d = PyDict_GetItemString(t->tp_dict, name);
    if (d == nullptr || !Py_IS_TYPE(d, &PyMemberDescr_Type)) {
        PyErr_Format(PyExc_SystemError, "relpos_register_vectors: %s.%s is not a slot",
                     t->tp_name, name);
        return nullptr;
    }
    *off = reinterpret_cast<PyMemberDescrObject*>(d)->d_member->offset;
    return Py_NewRef(d);
}

// relpos_register_vectors(point_cls, matrix_cls) -> None: hold the members
// GetRelativePositionInfo's body reaches on TGPoint3 / TGMatrix3, which must
// be the classes point_register / matrix_register registered, pristine.
// A second registration (a reload) replaces them and forgets every verdict.
// Raises TypeError / SystemError otherwise (an import-time bug: loud).
PyObject* relpos_register_vectors(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2 || !PyType_Check(args[0]) || !PyType_Check(args[1])) {
        PyErr_SetString(PyExc_TypeError,
                        "relpos_register_vectors(point_cls, matrix_cls) takes two classes");
        return nullptr;
    }
    auto* pt = reinterpret_cast<PyTypeObject*>(args[0]);
    auto* mt = reinterpret_cast<PyTypeObject*>(args[1]);
    if (pt != registered_point_type() || mt != registered_matrix_type()) {
        PyErr_SetString(PyExc_SystemError,
                        "relpos_register_vectors: not the registered TGPoint3 / TGMatrix3");
        return nullptr;
    }
    PyObject* modname = PyObject_GetAttrString(args[0], "__module__");
    PyObject* m = modname ? PyImport_GetModule(modname) : nullptr;
    Py_XDECREF(modname);
    if (m == nullptr) {
        if (!PyErr_Occurred())
            PyErr_SetString(PyExc_SystemError,
                            "relpos_register_vectors: the classes' module is not loaded");
        return nullptr;
    }
    PyObject* md = PyModule_GetDict(m);
    static const char* const kXyz[3] = {"x", "y", "z"};
    static const char* const kCol1[3] = {"m01", "m11", "m21"};
    const char* who = "relpos_register_vectors";
    VecFacts n;
    n.point = reinterpret_cast<PyTypeObject*>(Py_NewRef(args[0]));
    n.matrix = reinterpret_cast<PyTypeObject*>(Py_NewRef(args[1]));
    n.point_init = pt->tp_init;
    bool ok = (n.init = own_function(args[0], md, "__init__", "TGPoint3.__init__", who));
    if (ok) ok = (n.length = own_function(args[0], md, "Length", "TGPoint3.Length", who));
    if (ok) ok = (n.get_col = own_function(args[1], md, "GetCol", "TGMatrix3.GetCol", who));
    for (int k = 0; ok && k < 3; ++k) {
        ok = (n.xyz[k] = own_member(pt, kXyz[k], &n.xyz_off[k])) &&
             (n.col1[k] = own_member(mt, kCol1[k], &n.col1_off[k])) &&
             (n.n_xyz[k] = PyUnicode_InternFromString(kXyz[k])) &&
             (n.n_col1[k] = PyUnicode_InternFromString(kCol1[k]));
    }
    if (ok) ok = (n.n_init = PyUnicode_InternFromString("__init__")) &&
                 (n.n_length = PyUnicode_InternFromString("Length")) &&
                 (n.n_get_col = PyUnicode_InternFromString("GetCol"));
    Py_DECREF(m);
    if (!ok) {
        drop_vec(n);
        return nullptr;
    }
    drop_vec(g_vec);
    g_vec = n;
    g_point_verdicts = {};
    g_matrix_verdicts = {};
    // The pristine classes must pass their own checks, or the fast path
    // would never run: a layout or slot-function surprise is a bug.
    if (!point_type_stock(pt) || !matrix_type_stock(mt)) {
        drop_vec(g_vec);
        PyErr_SetString(PyExc_SystemError,
                        "relpos_register_vectors: TGPoint3 / TGMatrix3 are not plain classes");
        return nullptr;
    }
    Py_RETURN_NONE;
}

// The getter's constants and ships' globals, held for good; nullptr with
// the import's error (tried again next time).
struct RelposConsts {
    PyObject* globals = nullptr;    // ships' namespace (the body's __globals__)
    PyObject* builtins = nullptr;   // the builtins its functions get
    PyObject* tgpoint3 = nullptr;   // "TGPoint3"
    PyObject* get_world_location = nullptr;
    PyObject* get_world_rotation = nullptr;
    PyObject* length = nullptr;     // "Length"
    PyObject* get_col = nullptr;    // "GetCol"
    PyObject* xyz[3] = {};          // "x", "y", "z"
    PyObject* tiny = nullptr;       // 1e-9
    PyObject* zero = nullptr;       // 0.0
    PyObject* one = nullptr;        // 1.0
    PyObject* minus_one = nullptr;  // -1.0
    PyObject* int_one = nullptr;    // 1 (GetCol's argument)
    PyObject* acos = nullptr;       // math.acos
};

const RelposConsts* relpos_consts() {
    static RelposConsts c;
    if (c.acos != nullptr) return &c;
    RelposConsts n;
    PyObject* ships = PyImport_ImportModule("engine.appc.ships");
    PyObject* math = ships ? PyImport_ImportModule("math") : nullptr;
    bool ok = math != nullptr;
    if (ok) {
        n.globals = Py_NewRef(PyModule_GetDict(ships));
        n.builtins = builtins_for(n.globals);
        static const char* const kXyz[3] = {"x", "y", "z"};
        ok = (n.tgpoint3 = PyUnicode_InternFromString("TGPoint3")) &&
             (n.get_world_location = PyUnicode_InternFromString("GetWorldLocation")) &&
             (n.get_world_rotation = PyUnicode_InternFromString("GetWorldRotation")) &&
             (n.length = PyUnicode_InternFromString("Length")) &&
             (n.get_col = PyUnicode_InternFromString("GetCol")) &&
             (n.xyz[0] = PyUnicode_InternFromString(kXyz[0])) &&
             (n.xyz[1] = PyUnicode_InternFromString(kXyz[1])) &&
             (n.xyz[2] = PyUnicode_InternFromString(kXyz[2])) &&
             (n.tiny = PyFloat_FromDouble(1e-9)) && (n.zero = PyFloat_FromDouble(0.0)) &&
             (n.one = PyFloat_FromDouble(1.0)) && (n.minus_one = PyFloat_FromDouble(-1.0)) &&
             (n.int_one = PyLong_FromLong(1)) &&
             (n.acos = PyObject_GetAttrString(math, "acos"));
    }
    Py_XDECREF(math);
    Py_XDECREF(ships);
    auto drop = [](RelposConsts& x) {
        Py_CLEAR(x.globals);
        Py_CLEAR(x.builtins);
        Py_CLEAR(x.tgpoint3);
        Py_CLEAR(x.get_world_location);
        Py_CLEAR(x.get_world_rotation);
        Py_CLEAR(x.length);
        Py_CLEAR(x.get_col);
        for (PyObject*& o : x.xyz) Py_CLEAR(o);
        Py_CLEAR(x.tiny);
        Py_CLEAR(x.zero);
        Py_CLEAR(x.one);
        Py_CLEAR(x.minus_one);
        Py_CLEAR(x.int_one);
        Py_CLEAR(x.acos);
    };
    if (!ok) {
        drop(n);
        return nullptr;
    }
    // The imports run Python, which may have reached here and filled `c`.
    if (c.acos != nullptr) {
        drop(n);
        return &c;
    }
    c = n;
    return &c;
}

// Does `self.<name>()` reach the fixed getter `id`: the type resolves it so
// (per type version) and the instance dict (built, str-keyed) lacks the
// name? Runs no Python.
bool reaches_fixed(TypeVerdicts& cache, PyObject* self, PyObject* name, const char* id) {
#if defined(Py_GIL_DISABLED)
    (void)cache, (void)self, (void)name, (void)id;
    return false;  // platform: the verdict cache is unlocked (as from_dict)
#else
    if (!calls_own_fixed(cache, Py_TYPE(self), name, id)) return false;
    PyObject* d = k1_built_dict(self);
    return d != nullptr && str_keys_only(d) && PyDict_GetItemWithError(d, name) == nullptr &&
           !PyErr_Occurred();
#endif
}

TypeVerdicts g_loc_verdicts{};
TypeVerdicts g_rot_verdicts{};

// ── `obj.GetRadius() > 0.0` (Stage 4c Task 3) ──────────────────────────────
// The collision roster's radius filter (spec 2026-11-15-native-app-stage4c-
// rosters-design.md section 2.3, R6): exactly the frozen walk's
// `obj.GetRadius() > 0.0`. Where the call would reach this file's
// ObjectClass.GetRadius (reaches_fixed: per type version, plus the instance
// dict lacking the name), its body runs here on the values its reads give,
// in doubles when both are exact floats (no allocation); anything else -- a
// class with its own GetRadius, an assigned one, the getter not installed --
// is the method call itself, so its answer is the call's (our design: the
// call_max_condition rule). The comparison is Python's `> 0.0` then its
// truth. Float maths here, under this file's -ffp-contract=off.
TypeVerdicts g_radius_verdicts{};

// "GetRadius", interned, or nullptr with MemoryError (tried again next time).
PyObject* get_radius_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetRadius");
}

// `self.GetRadius()`, the one body behind radius_positive_of and
// planet_world_radius. Where the call would reach ObjectClass.GetRadius
// (reaches_fixed) its body runs here on its two reads: 1 with *d set when
// both are exact floats (in doubles, no allocation), else 0 with *v a new
// reference (radius_of on the values read). Anything else is the method
// call itself: 0 with *v its result. -1 with the error.
int radius_value(PyObject* self, double* d, PyObject** v) {
    *v = nullptr;
    PyObject* name = get_radius_name();
    if (name == nullptr) return -1;
    if (reaches_fixed(g_radius_verdicts, self, name, "ObjectClass.GetRadius")) {
        PyObject* r = dict_field(g_radius, self);
        if (r == nullptr) return -1;
        PyObject* s = dict_field(g_scale, self);
        if (s == nullptr) {
            Py_DECREF(r);
            return -1;
        }
        if (PyFloat_CheckExact(r) && PyFloat_CheckExact(s)) {
            const double rv = PyFloat_AS_DOUBLE(r);
            const double sv = PyFloat_AS_DOUBLE(s);
            Py_DECREF(s);
            Py_DECREF(r);
            *d = (sv > 0.0 && std::isfinite(sv)) ? rv * sv : rv;
            return 1;
        }
        *v = radius_of(r, s);
    } else {
        if (PyErr_Occurred()) return -1;  // the instance dict's lookup raised
        *v = PyObject_CallMethodNoArgs(self, name);
    }
    return *v == nullptr ? -1 : 0;
}

int radius_positive_of(PyObject* self) {
    double d;
    PyObject* v;
    const int got = radius_value(self, &d, &v);
    if (got < 0) return -1;
    if (got == 1) return d > 0.0 ? 1 : 0;
    int out;
    if (PyFloat_CheckExact(v)) {
        out = PyFloat_AS_DOUBLE(v) > 0.0 ? 1 : 0;
    } else {
        const RowCallees* c = row_callees();
        out = c ? PyObject_RichCompareBool(v, c->zero, Py_GT) : -1;
    }
    Py_DECREF(v);
    return out;
}

// ── K2's planet rows (Stage 4c Task 4) ─────────────────────────────────────
// The per-planet reads of THE BLOCKER's planet rows (spec 2026-11-15-
// native-app-stage4c-rosters-design.md section 2.4, R1, R6; the frozen walk
// is tests/helpers/oracle_k2_planets._k2_planet_rows), for
// host_bindings.cc's combat_k2_planets, each exactly the walk's:
//   frames.containing_set(obj) is pset   (k2_planet_contained)
//   c = obj.GetWorldLocation(); c.x, c.y, c.z   (k2_planet_location)
//   collisions.world_radius(obj) = float(obj.GetRadius())   (an
//       ObjectClass: every Planet; k2_planet_world_radius)
//   bool(obj.IsHidden())   (k2_planet_hidden)
// Where a call would reach this file's getter body (reaches_fixed, decided
// per type version, plus the instance dict lacking the name) that body runs
// here on its reads, with no allocation where both are exact (the store's
// doubles into the floats the stock TGPoint3 would hold; the radius in
// doubles); anything else -- a class with its own method, an assigned one,
// a getter not installed -- is the method call itself, so the answer is the
// call's (our design: the Task 3 radius_positive / call_max_condition
// rule). IsHidden has no C getter: its body is ObjectClass's own Python
// function `return self._hidden`, which is read here (the bag_max_condition
// rule: the type resolves IsHidden to the engine's function under object's
// __getattribute__, per type version, and the instance names no IsHidden),
// else called. Float maths here, under this file's -ffp-contract=off.

// "GetWorldLocation" / "GetContainingSet" / "IsHidden", interned, or nullptr
// with MemoryError (tried again next time).
PyObject* get_world_location_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetWorldLocation");
}

PyObject* get_containing_set_name() {
    static PyObject* n = nullptr;
    return interned(n, "GetContainingSet");
}

PyObject* is_hidden_name() {
    static PyObject* n = nullptr;
    return interned(n, "IsHidden");
}

// `frames.containing_set(obj) is pset`: 1, 0, or -1 with the error.
// containing_set is `None` unless ids.implements(obj, "GetContainingSet")
// (the name in some class dict of the MRO: _PyType_Lookup), then
// `obj.GetContainingSet()` -- the call itself: a method_descriptor for every
// ObjectClass (Stage 4a's slot getter), so no Python frame runs for a stock
// class, and an override is called as the walk called it.
int planet_contained(PyObject* obj, PyObject* pset) {
    PyObject* name = get_containing_set_name();
    if (name == nullptr) return -1;
    if (_PyType_Lookup(Py_TYPE(obj), name) == nullptr) return 0;  // None is not pset
    PyObject* s = PyObject_CallMethodNoArgs(obj, name);
    if (s == nullptr) return -1;
    const int out = s == pset ? 1 : 0;
    Py_DECREF(s);
    return out;
}

// `c = obj.GetWorldLocation()`, then `c.x`, `c.y`, `c.z`: new references in
// xyz[] (all three, or none), 0; or -1 with the error.
int planet_location(PyObject* obj, PyObject* xyz[3]) {
    xyz[0] = xyz[1] = xyz[2] = nullptr;
    PyObject* name = get_world_location_name();
    if (name == nullptr) return -1;
    Own c;
    double v[3];
    bool have = false;
    if (reaches_fixed(g_loc_verdicts, obj, name, "ObjectClass.GetWorldLocation")) {
        PyObject* x = read_xform(obj);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        // The getter builds the registered TGPoint3 holding the store's
        // floats in its x / y / z slots; with that class stock, `c.x` reads
        // them back: the doubles are the answer, no point is built.
        if (exact_handle(x, &i, &g) && g_vec.point != nullptr &&
            g_vec.point == registered_point_type() && point_stock()) {
            Py_DECREF(x);
            try {
                const std::array<double, 3> p = dauntless::transform_store().position(i, g);
                v[0] = p[0];
                v[1] = p[1];
                v[2] = p[2];
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            have = true;
        } else {
            c.reset(store_position_x(x));  // the getter's own way (steals x)
            if (!c) return -1;
        }
    } else {
        if (PyErr_Occurred()) return -1;  // the instance dict's lookup raised
        c.reset(PyObject_CallMethodNoArgs(obj, name));
        if (!c) return -1;
    }
    if (!have && point_doubles(c.p, v)) have = true;
    static PyObject* names[3] = {nullptr, nullptr, nullptr};
    static const char* const kXyz[3] = {"x", "y", "z"};
    for (int k = 0; k < 3; ++k) {
        if (have) {
            xyz[k] = PyFloat_FromDouble(v[k]);
        } else {
            PyObject* n = interned(names[k], kXyz[k]);
            xyz[k] = n ? PyObject_GetAttr(c.p, n) : nullptr;  // `c.x`, `c.y`, `c.z`
        }
        if (xyz[k] == nullptr) {
            for (int j = 0; j < k; ++j) Py_CLEAR(xyz[j]);
            return -1;
        }
    }
    return 0;
}

// `float(obj.GetRadius())`: a new reference, or nullptr with the error.
PyObject* planet_world_radius(PyObject* obj) {
    double d;
    PyObject* v;
    const int got = radius_value(obj, &d, &v);
    if (got < 0) return nullptr;
    if (got == 1) return PyFloat_FromDouble(d);
    // float(v): float_new on an exact str is PyFloat_FromString, which is
    // also PyNumber_Float's last step; everything else is PyNumber_Float.
    PyObject* f = PyNumber_Float(v);
    Py_DECREF(v);
    return f;
}

// ObjectClass.IsHidden, the engine's own function (held for good once
// found), and its per-type verdicts.
struct HiddenFacts {
    PyObject* fn = nullptr;
    TypeVerdicts verdicts{};
};

HiddenFacts g_hidden_facts;

FieldRef g_hidden{"engine.appc.objects", "ObjectClass", "_hidden", FieldKind::kDict};

// The facts, or nullptr when they cannot be had (the caller makes the call;
// the resolve's own error is cleared, never the body's: as property_facts).
HiddenFacts* hidden_facts() {
    if (g_hidden_facts.fn != nullptr) return &g_hidden_facts;
    PyObject* m = PyImport_ImportModule("engine.appc.objects");
    PyObject* cls = m ? attr_of(m, "ObjectClass") : nullptr;
    PyObject* fn = cls && PyType_Check(cls)
                       ? own_function(cls, PyModule_GetDict(m), "IsHidden",
                                      "ObjectClass.IsHidden", "k2 planet rows")
                       : nullptr;
    Py_XDECREF(cls);
    Py_XDECREF(m);
    if (fn == nullptr) {
        PyErr_Clear();
        return nullptr;
    }
    // The import may have run Python that resolved them meanwhile.
    if (g_hidden_facts.fn != nullptr) {
        Py_DECREF(fn);
        return &g_hidden_facts;
    }
    g_hidden_facts.fn = fn;
    return &g_hidden_facts;
}

// `bool(obj.IsHidden())`: 1, 0, or -1 with the error.
int planet_hidden(PyObject* obj) {
    PyObject* name = is_hidden_name();
    if (name == nullptr) return -1;
#if !defined(Py_GIL_DISABLED)
    // Platform: the verdict cache is unlocked on free-threaded builds.
    if (HiddenFacts* f = hidden_facts()) {
        PyObject* fn = f->fn;
        const bool stock = type_verdict(f->verdicts, Py_TYPE(obj), [fn, name](PyTypeObject* x) {
            return _PyType_Lookup(x, getattribute_name()) == object_getattribute() &&
                   _PyType_Lookup(x, name) == fn;
        });
        PyObject* d = stock ? k1_built_dict(obj) : nullptr;
        if (d != nullptr && str_keys_only(d)) {
            if (PyDict_GetItemWithError(d, name) == nullptr) {
                if (PyErr_Occurred()) return -1;
                // The body: `return self._hidden`, then bool() of it.
                PyObject* v = dict_field(g_hidden, obj);
                if (v == nullptr) return -1;
                const int t = PyObject_IsTrue(v);
                Py_DECREF(v);
                return t;
            }
        }
    }
#endif
    PyObject* v = PyObject_CallMethodNoArgs(obj, name);
    if (v == nullptr) return -1;
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    return t;
}

// A point the body reads: its doubles where provable, else (or also) the
// object.
struct Pt {
    Own obj;
    double v[3] = {0.0, 0.0, 0.0};
    bool have = false;
    // The object, built from the doubles if there is none yet (exactly what
    // the store getter / stock GetCol would have returned). 0, or -1.
    int materialize() {
        if (obj) return 0;
        obj.reset(make_point_nothrow(v[0], v[1], v[2]));
        return obj ? 0 : -1;
    }
};

// `loc = self.GetWorldLocation()`. 0, or -1 with the error. Only a store
// read (no object any Python can reach) leaves doubles; an object's
// coordinates are read by the caller where the body reads them.
int relpos_location(PyObject* self, const RelposConsts& k, Pt* out) {
    if (reaches_fixed(g_loc_verdicts, self, k.get_world_location,
                      "ObjectClass.GetWorldLocation")) {
        PyObject* x = read_xform(self);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        if (!exact_handle(x, &i, &g)) {
            out->obj.reset(store_position_x(x));  // the store getter's own way
        } else {
            Py_DECREF(x);
            try {
                const std::array<double, 3> p = dauntless::transform_store().position(i, g);
                out->v[0] = p[0];
                out->v[1] = p[1];
                out->v[2] = p[2];
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            // No TGPoint3 registered: the store getter raises here, at the
            // call (make_point's RuntimeError), not later.
            if (registered_point_type() == nullptr) return out->materialize();
            out->have = true;
            return 0;
        }
    } else {
        out->obj.reset(PyObject_CallMethodNoArgs(self, k.get_world_location));
    }
    return out->obj ? 0 : -1;
}

// `forward = self.GetWorldRotation().GetCol(1)`. 0, or -1 with the error.
int relpos_forward(PyObject* self, const RelposConsts& k, Pt* out) {
    Own rot;
    if (reaches_fixed(g_rot_verdicts, self, k.get_world_rotation,
                      "ObjectClass.GetWorldRotation")) {
        PyObject* x = read_xform(self);
        if (x == nullptr) return -1;
        std::uint32_t i, g;
        if (!exact_handle(x, &i, &g)) {
            rot.reset(store_rotation_x(x));  // the store getter's own way
        } else {
            Py_DECREF(x);
            double m[9];
            try {
                const std::array<double, 9> r = dauntless::transform_store().rotation(i, g);
                std::memcpy(m, r.data(), sizeof m);
            } catch (const std::exception& e) {
                store_failed(e);
                return -1;
            }
            if (col1_stock()) {  // make_matrix(m).GetCol(1): m01, m11, m21
                out->v[0] = m[1];
                out->v[1] = m[4];
                out->v[2] = m[7];
                out->have = true;
                return 0;
            }
            rot.reset(make_matrix(m));
        }
    } else {
        rot.reset(PyObject_CallMethodNoArgs(self, k.get_world_rotation));
    }
    if (!rot) return -1;
    if (col1_doubles(rot.p, out->v)) {
        out->have = true;
        return 0;
    }
    out->obj.reset(PyObject_CallMethodOneArg(rot.p, k.get_col, k.int_one));
    if (!out->obj) return -1;
    out->have = point_doubles(out->obj.p, out->v);
    return 0;
}

// `ships.TGPoint3(a, b, c)`, the global looked up now (LOAD_GLOBAL).
PyObject* relpos_new_point(const RelposConsts& k, PyObject* a, PyObject* b, PyObject* c) {
    Own cls(load_global(k.globals, k.builtins, k.tgpoint3));
    if (!cls) return nullptr;
    return PyObject_CallFunctionObjArgs(cls.p, a, b, c, nullptr);
}

// `bool(a <op> b)`, as COMPARE_OP then a conditional jump. 1 / 0 / -1.
int relpos_test(PyObject* a, PyObject* b, int op) {
    Own r(PyObject_RichCompare(a, b, op));
    return r ? PyObject_IsTrue(r.p) : -1;
}

// `a.<n> <op> b.<n>` for PyNumber_* `op`: a new reference, or nullptr.
PyObject* relpos_attr_op(PyObject* a, PyObject* b, PyObject* n,
                         PyObject* (*op)(PyObject*, PyObject*)) {
    Own x(PyObject_GetAttr(a, n));
    if (!x) return nullptr;
    Own y(PyObject_GetAttr(b, n));
    if (!y) return nullptr;
    return op(x.p, y.p);
}

PyObject* get_relative_position_info(PyObject* self, PyObject* target) {
    const RelposConsts* k = relpos_consts();
    if (k == nullptr) return nullptr;
    Pt loc;
    if (relpos_location(self, *k, &loc) < 0) return nullptr;
    // `TGPoint3` is looked up after the call, as the body's LOAD_GLOBAL.
    Own cls(load_global(k->globals, k->builtins, k->tgpoint3));
    if (!cls) return nullptr;
    // Every coordinate read as a double is read where the body reads it,
    // after any step that can run Python (the lookup above can: a colliding
    // key's __eq__); here loc's, beside the target's (Task 6 review fix).
    if (loc.obj) loc.have = point_doubles(loc.obj.p, loc.v);
    Own diff, distance, unit;
    double u[3];
    double t[3];
    if (cls.p == reinterpret_cast<PyObject*>(g_vec.point) && loc.have &&
        point_doubles(target, t)) {
        // All doubles: point_doubles(target) proved the class stock, so
        // loc.x, TGPoint3(...), diff.Length() and diff.x are the plain
        // float operations below.
        const double d[3] = {t[0] - loc.v[0], t[1] - loc.v[1], t[2] - loc.v[2]};
        const double dist = std::sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        diff.reset(make_point_nothrow(d[0], d[1], d[2]));
        if (!diff) return nullptr;
        if (dist < 1e-9) {
            PyObject* zero = make_point_nothrow(0.0, 0.0, 0.0);
            if (zero == nullptr) return nullptr;
            return Py_BuildValue("(OONO)", diff.p, k->zero, zero, k->zero);
        }
        u[0] = d[0] / dist;
        u[1] = d[1] / dist;
        u[2] = d[2] / dist;
        unit.reset(make_point_nothrow(u[0], u[1], u[2]));
        if (!unit) return nullptr;
        distance.reset(PyFloat_FromDouble(dist));
        if (!distance) return nullptr;
    } else {
        if (loc.materialize() < 0) return nullptr;
        Own c[3];
        for (int i = 0; i < 3; ++i) {
            c[i].reset(relpos_attr_op(target, loc.obj.p, k->xyz[i], PyNumber_Subtract));
            if (!c[i]) return nullptr;
        }
        diff.reset(PyObject_CallFunctionObjArgs(cls.p, c[0].p, c[1].p, c[2].p, nullptr));
        if (!diff) return nullptr;
        distance.reset(PyObject_CallMethodNoArgs(diff.p, k->length));
        if (!distance) return nullptr;
        const int near = relpos_test(distance.p, k->tiny, Py_LT);
        if (near < 0) return nullptr;
        if (near) {
            PyObject* zero = relpos_new_point(*k, k->zero, k->zero, k->zero);
            if (zero == nullptr) return nullptr;
            return Py_BuildValue("(OONO)", diff.p, k->zero, zero, k->zero);
        }
        Own cls3(load_global(k->globals, k->builtins, k->tgpoint3));
        if (!cls3) return nullptr;
        Own q[3];
        for (int i = 0; i < 3; ++i) {
            Own a(PyObject_GetAttr(diff.p, k->xyz[i]));
            if (!a) return nullptr;
            q[i].reset(PyNumber_TrueDivide(a.p, distance.p));
            if (!q[i]) return nullptr;
        }
        unit.reset(PyObject_CallFunctionObjArgs(cls3.p, q[0].p, q[1].p, q[2].p, nullptr));
        if (!unit) return nullptr;
    }
    Pt fwd;
    if (relpos_forward(self, *k, &fwd) < 0) return nullptr;
    // unit.x / .y / .z are read AFTER GetWorldRotation().GetCol(1), as the
    // body reads them: that call can run Python which moves a unit it can
    // reach (a factory global keeping its points) or patches TGPoint3
    // (Task 6 review fix). Re-read in both branches.
    const bool have_u = point_doubles(unit.p, u);
    PyObject* angle = nullptr;
    if (have_u && fwd.have) {
        double cos_a = u[0] * fwd.v[0] + u[1] * fwd.v[1] + u[2] * fwd.v[2];
        if (cos_a > 1.0)
            cos_a = 1.0;
        else if (cos_a < -1.0)
            cos_a = -1.0;
        angle = PyFloat_FromDouble(std::acos(cos_a));
    } else {
        if (fwd.materialize() < 0) return nullptr;
        Own a(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[0], PyNumber_Multiply));
        if (!a) return nullptr;
        Own b(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[1], PyNumber_Multiply));
        if (!b) return nullptr;
        Own s(PyNumber_Add(a.p, b.p));
        if (!s) return nullptr;
        Own c(relpos_attr_op(unit.p, fwd.obj.p, k->xyz[2], PyNumber_Multiply));
        if (!c) return nullptr;
        Own cos_a(PyNumber_Add(s.p, c.p));
        if (!cos_a) return nullptr;
        const int above = relpos_test(cos_a.p, k->one, Py_GT);
        if (above < 0) return nullptr;
        if (above) {
            cos_a.reset(Py_NewRef(k->one));
        } else {
            const int below = relpos_test(cos_a.p, k->minus_one, Py_LT);
            if (below < 0) return nullptr;
            if (below) cos_a.reset(Py_NewRef(k->minus_one));
        }
        angle = PyObject_CallOneArg(k->acos, cos_a.p);
    }
    if (angle == nullptr) return nullptr;
    return Py_BuildValue("(OOON)", diff.p, distance.p, unit.p, angle);
}

// Test entries (tests/unit/test_stage4b_row_getters.py): `self.<field>`
// through the owned-read family, one per kind, so the replica is checked
// against the descriptor directly (the kinds Tasks 4-5 reuse included).
FieldRef g_test_drift{"engine.appc.ships", "ShipClass", "_drift_velocity", FieldKind::kPoint};
FieldRef g_test_ang{"engine.appc.ships", "ShipClass", "_current_angular_velocity",
                    FieldKind::kPoint};
FieldRef g_test_condition{"engine.appc.subsystems", "ShipSubsystem", "_condition",
                          FieldKind::kScalar};
FieldRef g_test_destroyed{"engine.appc.subsystems", "ShipSubsystem", "_destroyed",
                          FieldKind::kScalar};

PyObject* test_owned_drift(PyObject* self, PyObject*) {
    return owned_point_object(g_test_drift, self);
}
PyObject* test_owned_ang(PyObject* self, PyObject*) {
    return owned_point_object(g_test_ang, self);
}
PyObject* test_owned_condition(PyObject* self, PyObject*) {
    return owned_scalar_object(g_test_condition, self);
}
PyObject* test_owned_destroyed(PyObject* self, PyObject*) {
    return owned_scalar_object(g_test_destroyed, self);
}
PyObject* test_owned_cloak_state(PyObject* self, PyObject*) {
    return owned_scalar_object(g_cloak_state, self);
}
PyObject* test_owned_acceleration(PyObject* self, PyObject*) {
    return owned_opt_tuple_object(g_acceleration, self);
}


template <auto F>
PyCFunction fast() {
    return reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(F));
}

struct Fixed {
    const char* id;
    PyCFunction fn;
    int flags;  // METH_NOARGS, METH_O or METH_FASTCALL | METH_KEYWORDS
};

const Fixed kFixed[] = {
    {"_test_combat_enabled", &test_combat_enabled, METH_NOARGS},
    {"_test_echo_arg", &test_echo_arg, METH_O},
    {"_test_shared_a", &test_shared, METH_NOARGS},
    {"_test_shared_b", &test_shared, METH_NOARGS},
    // The store getters (Task 2): c_getters._fixed()'s ObjectClass rows.
    {"ObjectClass.GetWorldLocation", &get_world_location, METH_NOARGS},
    {"ObjectClass.GetTranslate", &get_translate, METH_NOARGS},
    {"ObjectClass.GetWorldForwardTG", &store_column<1, false>, METH_NOARGS},
    {"ObjectClass.GetWorldBackwardTG", &store_column<1, true>, METH_NOARGS},
    {"ObjectClass.GetWorldUpTG", &store_column<2, false>, METH_NOARGS},
    {"ObjectClass.GetWorldDownTG", &store_column<2, true>, METH_NOARGS},
    {"ObjectClass.GetWorldRightTG", &store_column<0, false>, METH_NOARGS},
    {"ObjectClass.GetWorldLeftTG", &store_column<0, true>, METH_NOARGS},
    {"ObjectClass.GetWorldRotation", &get_world_rotation, METH_NOARGS},
    {"ObjectClass.GetRotation", &get_rotation, METH_NOARGS},
    // The row and dict getters (Task 3).
    {"ObjectClass.GetRadius", &get_radius, METH_NOARGS},
    {"PhysicsObjectClass.GetVelocity", fast<get_velocity>(), METH_FASTCALL | METH_KEYWORDS},
    {"PhysicsObjectClass.GetVelocityTG", &get_velocity_tg, METH_NOARGS},
    {"PhysicsObjectClass.GetAccelerationTG", &get_acceleration_tg, METH_NOARGS},
    {"ShipClass.IsDoingInSystemWarp", &is_doing_in_system_warp, METH_NOARGS},
    {"ShipClass.IsCloaked", &ship_is_cloaked, METH_NOARGS},
    {"CloakingSubsystem.IsCloaked", &cloak_is_cloaked, METH_NOARGS},
    // The death family (Task 4).
    {"DamageableObject.IsDead", &is_dead, METH_NOARGS},
    {"DamageableObject.IsDying", &is_dying, METH_NOARGS},
    {"DamageableObject.GetLifeTime", &get_life_time, METH_NOARGS},
    // The condition getters (Task 5).
    {"ShipSubsystem.GetMaxCondition", &get_max_condition, METH_NOARGS},
    {"ShipSubsystem.GetConditionPercentage", &get_condition_percentage, METH_NOARGS},
    {"ShipSubsystem.IsDisabled", &is_disabled, METH_NOARGS},
    // GetRelativePositionInfo (Task 6).
    {"ShipClass.GetRelativePositionInfo", &get_relative_position_info, METH_O},
    // The event bus (Stage 4d, event_bus.h): the instance handler chain.
    {"TGEventHandlerObject.ProcessEvent", &event_bus::process_event, METH_O},
    {"TGEventHandlerObject.CallNextHandler", fast<event_bus::call_next_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGPythonInstanceWrapper.ProcessEvent", &event_bus::wrapper_process_event, METH_O},
    // ... and AddEvent with its dispatch (Task 3).
    {"TGEventManager.AddEvent", &event_bus::add_event, METH_O},
    // ... and handler registration (Task 4).
    {"TGEventManager.AddBroadcastPythonFuncHandler", fast<event_bus::add_func_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.AddBroadcastPythonMethodHandler", fast<event_bus::add_method_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.RemoveBroadcastHandler", fast<event_bus::remove_handler>(),
     METH_FASTCALL | METH_KEYWORDS},
    // ... and the tables' public calls (Task 5): the tables are C++'s.
    {"TGEventHandlerObject.AddPythonFuncHandlerForInstance",
     fast<event_bus::add_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.RemoveHandlerForInstance",
     fast<event_bus::remove_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.RemoveAllInstanceHandlers",
     &event_bus::remove_all_instance_handlers, METH_NOARGS},
    {"TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance",
     fast<event_bus::add_oldest_instance_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventHandlerObject.GetInstanceHandlers", &event_bus::get_instance_handlers, METH_O},
    {"TGEventHandlerObject.GetAllInstanceHandlers", &event_bus::get_all_instance_handlers,
     METH_NOARGS},
    {"TGEventHandlerObject.GetDispatchDepth", &event_bus::get_dispatch_depth, METH_NOARGS},
    {"TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
     fast<event_bus::add_wrapper_method_handler>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGPythonInstanceWrapper.GetAllInstanceMethodHandlers",
     &event_bus::get_all_wrapper_method_handlers, METH_NOARGS},
    {"TGEventManager.GetBroadcastHandlers", &event_bus::get_broadcast_handlers, METH_NOARGS},
    {"TGEventManager.GetBroadcastMethodHandlers", &event_bus::get_broadcast_method_handlers,
     METH_NOARGS},
    {"TGEventManager.GetBroadcastMethodIndex", &event_bus::get_broadcast_method_index, METH_O},
    {"TGEventManager.RemoveAllBroadcastHandlers",
     fast<event_bus::remove_all_broadcast_handlers>(), METH_FASTCALL | METH_KEYWORDS},
    {"TGEventManager.RemoveBroadcastHandlersIf", fast<event_bus::remove_broadcast_handlers_if>(),
     METH_FASTCALL | METH_KEYWORDS},
    // The owned-read family, one entry per kind (tests only).
    {"_test_owned_drift", &test_owned_drift, METH_NOARGS},
    {"_test_owned_ang", &test_owned_ang, METH_NOARGS},
    {"_test_owned_condition", &test_owned_condition, METH_NOARGS},
    {"_test_owned_destroyed", &test_owned_destroyed, METH_NOARGS},
    {"_test_owned_cloak_state", &test_owned_cloak_state, METH_NOARGS},
    {"_test_owned_acceleration", &test_owned_acceleration, METH_NOARGS},
};

// install_fixed_getter(cls, method_name, getter_id, doc) -> None
PyObject* install_fixed_getter(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 4) {
        PyErr_Format(PyExc_TypeError,
                     "install_fixed_getter(cls, method_name, getter_id, doc) "
                     "takes 4 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_Format(PyExc_TypeError, "install_fixed_getter: cls must be a class, not %.100s",
                     Py_TYPE(cls)->tp_name);
        return nullptr;
    }
    static const char* const what[] = {"", "method_name", "getter_id", "doc"};
    for (int i = 1; i < 4; ++i) {
        if (!PyUnicode_Check(args[i])) {
            PyErr_Format(PyExc_TypeError, "install_fixed_getter: %s must be str, not %.100s",
                         what[i], Py_TYPE(args[i])->tp_name);
            return nullptr;
        }
    }
    const char* name_utf8 = PyUnicode_AsUTF8(args[1]);
    const char* id_utf8 = PyUnicode_AsUTF8(args[2]);
    const char* doc_utf8 = PyUnicode_AsUTF8(args[3]);
    if (name_utf8 == nullptr || id_utf8 == nullptr || doc_utf8 == nullptr) return nullptr;
    const Fixed* f = nullptr;
    for (const Fixed& e : kFixed) {
        if (std::strcmp(e.id, id_utf8) == 0) {
            f = &e;
            break;
        }
    }
    if (f == nullptr) {
        PyErr_Format(PyExc_KeyError, "install_fixed_getter: no fixed getter %R", args[2]);
        return nullptr;
    }
    auto d = std::make_unique<Def>();
    d->name = name_utf8;
    d->doc = doc_utf8;
    d->def = PyMethodDef{d->name.c_str(), f->fn, f->flags, d->doc.c_str()};
    d->fixed_id = f->id;
    PyObject* descr = PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &d->def);
    if (descr == nullptr) return nullptr;
    defs().push_back(std::move(d));
    // The name is held for the set (a metaclass __setattr__ runs Python).
    PyObject* method = Py_NewRef(args[1]);
    const int rc = PyObject_SetAttr(cls, method, descr);
    Py_DECREF(method);
    Py_DECREF(descr);
    if (rc < 0) return nullptr;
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
    const bool hit = v != nullptr;
    Py_XDECREF(v);
    return PyUnicode_FromString(hit ? "dict" : "getattr");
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

// method_getter_target(descr) -> None | (cls, method_name, reads): what a
// descriptor made by install_slot_getter / install_global_call /
// install_fixed_getter calls now, found by its C function (a fixed getter
// by its PyMethodDef, Def::fixed_id): the class and
// method name it was installed as, and the attribute it reads (or
// "<global>.<call>()" for a global call, "fixed:<getter_id>" for a fixed
// getter).
// None for anything else, a builtin method_descriptor included.
// c_getters.install_all() checks the table with it.
PyObject* method_getter_target(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 1) {
        PyErr_SetString(PyExc_TypeError, "method_getter_target(descr)");
        return nullptr;
    }
    if (!Py_IS_TYPE(args[0], &PyMethodDescr_Type)) Py_RETURN_NONE;
    const PyMethodDef* md = reinterpret_cast<PyMethodDescrObject*>(args[0])->d_method;
    // A fixed getter: found by its own PyMethodDef (Def::fixed_id's note),
    // its function possibly shared. The class and name are the descriptor's
    // own (what PyDescr_NewMethod was given at install).
    for (const auto& d : defs()) {
        if (&d->def != md || d->fixed_id == nullptr) continue;
        auto* descr = reinterpret_cast<PyDescrObject*>(args[0]);
        PyObject* reads = PyUnicode_FromFormat("fixed:%s", d->fixed_id);
        if (reads == nullptr) return nullptr;
        return Py_BuildValue("(OON)", reinterpret_cast<PyObject*>(descr->d_type),
                             descr->d_name, reads);
    }
    // The slot and global-call trampolines are told apart by address: each
    // instance's body names its own g_slots[N] / g_calls[N], so no two are
    // identical code and none can be folded together.
    const PyCFunction f = md->ml_meth;
    for (std::size_t i = 0; i < g_used; ++i) {
        if (kTrampolines[i] != f) continue;
        const Slot& s = g_slots[i];
        return Py_BuildValue("(OOO)", s.owner, s.method, s.attr);
    }
    for (std::size_t i = 0; i < g_calls_used; ++i) {
        if (kCallTrampolines[i] != f) continue;
        const CallSlot& s = g_calls[i];
        PyObject* reads = PyUnicode_FromFormat("%U.%U()", s.global, s.call);
        if (reads == nullptr) return nullptr;
        return Py_BuildValue("(OON)", s.owner, s.method, reads);
    }
    Py_RETURN_NONE;
}

// ── The version-tag helper's test surface (instance_dict.h, Stage 4c) ─────
PyObject* type_tag_of(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "type_tag_of(cls: type)");
        return nullptr;
    }
    return PyLong_FromUnsignedLong(type_tag(reinterpret_cast<PyTypeObject*>(cls)));
}

PyObject* type_tag_probe(PyObject*, PyObject*) {
    return PyBool_FromLong(type_tag_live() ? 1 : 0);
}

PyObject* type_tag_force_fail_(PyObject*, PyObject* flag) {
    const int on = PyObject_IsTrue(flag);
    if (on < 0) return nullptr;
    type_tag_force_fail(on == 1);
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"type_tag_of", &type_tag_of, METH_O,
     "type_tag_of(cls) -> int: cls's version tag as every native cache reads "
     "it (instance_dict.h's type_tag; 0: none) (tests)."},
    {"type_tag_probe", &type_tag_probe, METH_NOARGS,
     "type_tag_probe() -> bool: whether type_tag hands out tags (its "
     "once-per-process self-probe passed and no forced failure) (tests)."},
    {"_type_tag_force_fail", &type_tag_force_fail_, METH_O,
     "_type_tag_force_fail(flag): TEST ONLY. True forces type_tag's probe-"
     "failure path (every tag 0: every cache misses, answers stay exact); "
     "False lifts it."},
    {"install_slot_getter", fast<install_slot_getter>(), METH_FASTCALL,
     "install_slot_getter(cls, method_name, attr_name, doc): put on `cls` a "
     "C method descriptor `method_name` whose call is exactly "
     "getattr(self, attr_name) (method_getters.h)."},
    {"install_global_call", fast<install_global_call>(), METH_FASTCALL,
     "install_global_call(cls, method_name, globals, global_name, call_name, "
     "doc): put on `cls` a C method descriptor `method_name` whose call is "
     "exactly `return <global_name>.<call_name>()` with `globals` as the "
     "function's globals, the global looked up at call time "
     "(method_getters.h)."},
    {"install_fixed_getter", fast<install_fixed_getter>(), METH_FASTCALL,
     "install_fixed_getter(cls, method_name, getter_id, doc): put on `cls` a "
     "C method descriptor `method_name` bound to the fixed C getter "
     "`getter_id` (method_getters.h)."},
    {"slot_getter_path", fast<slot_getter_path>(), METH_FASTCALL,
     "slot_getter_path(obj, cls, method_name) -> 'dict' | 'getattr': the "
     "path the installed getter takes on `obj` (tests)."},
    {"slot_getter_pool", fast<slot_getter_pool>(), METH_FASTCALL,
     "slot_getter_pool() -> (trampolines used, capacity) (tests)."},
    {"condition_register_property", &condition_register_property, METH_O,
     "condition_register_property(cls): hold TGModelProperty's __getattr__ / "
     "_field_value for the condition getters' data-bag read "
     "(properties.py, after the class body)."},
    {"relpos_register_vectors", fast<relpos_register_vectors>(), METH_FASTCALL,
     "relpos_register_vectors(point_cls, matrix_cls): hold TGPoint3 / "
     "TGMatrix3's members for GetRelativePositionInfo's fast path (math.py, "
     "after both class bodies)."},
    {"event_bus_register", fast<event_bus::register_bus>(), METH_FASTCALL,
     "event_bus_register(events_globals, wrapper_cls): hold events' namespace "
     "and the wrapper's stock GetPyWrapper / _owner_gone for the C AddEvent "
     "(event_bus.h; c_getters.register_event_bus)."},
    {"method_getter_target", fast<method_getter_target>(), METH_FASTCALL,
     "method_getter_target(descr) -> None | (cls, method_name, reads): what "
     "an installed C getter descriptor calls (c_getters.install_all)."},
};

}  // namespace

int combat_enabled() {
    // native_combat's module dict, held for good (combat_module_dict): the
    // read is always current; there is no C copy of the flag (spec 4b §2.1,
    // our design).
    PyObject* dict = combat_module_dict();
    if (dict == nullptr) return -1;
    PyObject* name = enabled_name();
    if (name == nullptr) return -1;
    // An exact, interned str looked up in a module dict: no Python runs
    // (its keys are str).
    PyObject* v = PyDict_GetItemWithError(dict, name);
    if (v == Py_True) return 1;
    if (v == Py_False) return 0;
    if (v == nullptr) {
        if (PyErr_Occurred()) return -1;
        // `if _enabled:` with the global deleted (tests only).
        raise_name_error(name);
        return -1;
    }
    // Truthiness, as `if _enabled:`; held, since __bool__ may rebind it.
    Py_INCREF(v);
    const int r = PyObject_IsTrue(v);
    Py_DECREF(v);
    return r;
}

int init_names() {
    // The names a type verdict reads (it cannot report an error), and the
    // shared row key (app_rows.h's nslot_name, read where errors are
    // cleared): interned here, once, so they are never nullptr after a
    // successful import.
    if (getattribute_name() == nullptr || nslot_name() == nullptr) return -1;
    if (g_object_getattribute == nullptr) {
        g_object_getattribute = _PyType_Lookup(&PyBaseObject_Type, g_getattribute_name);
        if (g_object_getattribute == nullptr) {
            PyErr_SetString(PyExc_SystemError, "method_getters: object has no __getattribute__");
            return -1;
        }
    }
    return 0;
}

int read_velocity_field(PyObject* self, double xyz[3], PyObject** obj) {
    return owned_point(g_velocity, self, xyz, obj);
}

int read_acceleration_field(PyObject* self, std::vector<double>* vals, PyObject** obj) {
    return owned_opt_tuple(g_acceleration, self, vals, obj);
}

int radius_positive(PyObject* obj) { return radius_positive_of(obj); }

int k2_planet_contained(PyObject* obj, PyObject* pset) { return planet_contained(obj, pset); }

int k2_planet_location(PyObject* obj, PyObject* xyz[3]) { return planet_location(obj, xyz); }

PyObject* k2_planet_world_radius(PyObject* obj) { return planet_world_radius(obj); }

int k2_planet_hidden(PyObject* obj) { return planet_hidden(obj); }

std::span<PyMethodDef> method_defs() { return kDefs; }

PyCFunction slot_getter_function(PyObject* descr) {
    if (descr == nullptr || !Py_IS_TYPE(descr, &PyMethodDescr_Type)) return nullptr;
    const PyCFunction f = reinterpret_cast<PyMethodDescrObject*>(descr)->d_method->ml_meth;
    for (std::size_t i = 0; i < g_used; ++i)
        if (kTrampolines[i] == f) return f;
    return nullptr;
}

}  // namespace dauntless::host::method_getters
