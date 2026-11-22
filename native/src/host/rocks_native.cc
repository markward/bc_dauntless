// native/src/host/rocks_native.cc -- see rocks_native.h.
#include "rocks_native.h"

#include "method_table.h"
#include "objects_native.h"
#include "ships_native.h"

#include <initializer_list>

namespace dauntless::host::rocks {
namespace {

namespace mt = dauntless::host::method_table;

class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    PyObject* release() {
        PyObject* p = p_;
        p_ = nullptr;
        return p;
    }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

PyObject* g_module = nullptr;  // borrowed: the module installing us

PyObject* mod_attr(const char* module, const char* attr) {
    Ref m(PyImport_ImportModule(module));
    if (!m) return nullptr;
    return PyObject_GetAttrString(m.get(), attr);
}

// `module.fn(*args)`, the result dropped: 0, or -1.
int call_mod_void(const char* module, const char* fn, std::initializer_list<PyObject*> args) {
    Ref f(mod_attr(module, fn));
    if (!f) return -1;
    Ref r(PyObject_Vectorcall(f.get(), const_cast<PyObject**>(args.begin()), args.size(),
                              nullptr));
    return r ? 0 : -1;
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (THE RULE). NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return mt::call_native(obj, name, pyname.get(), args.begin(),
                           static_cast<Py_ssize_t>(args.size()));
}

// The module's own function `name`, called: 0, or -1.
int call_own(const char* name, std::initializer_list<PyObject*> args) {
    Ref f(PyObject_GetAttrString(g_module, name));
    if (!f) return -1;
    Ref r(PyObject_Vectorcall(f.get(), const_cast<PyObject**>(args.begin()), args.size(),
                              nullptr));
    return r ? 0 : -1;
}

// `self.__dict__.setdefault(key, value)`: 0, or -1.
int dict_setdefault(PyObject* self, const char* key, PyObject* value) {
    if (value == nullptr) return -1;
    Ref d(PyObject_GenericGetDict(self, nullptr));
    if (!d) return -1;
    Ref k(PyUnicode_InternFromString(key));
    if (!k) return -1;
    PyObject* got = PyDict_SetDefault(d.get(), k.get(), value);
    return got != nullptr ? 0 : -1;
}

// BECOME (the deleted RockClass._become_rock).
int become(PyObject* ship) {
    if (dict_setdefault(ship, "_model_override", Py_None) < 0) return -1;
    Ref silicate(PyUnicode_FromString("silicate"));
    if (dict_setdefault(ship, "_rock_family", silicate.get()) < 0) return -1;
    Ref kind(PyUnicode_FromString("rock"));
    if (!kind || call_own("object_init", {ship, kind.get()}) < 0) return -1;
    Ref zero(PyLong_FromLong(0));
    if (dict_setdefault(ship, "_rock_generation", zero.get()) < 0) return -1;
    if (ships::detach_ai(ship) < 0) return -1;
    Ref shields(ncall(ship, "GetShields", {}));
    if (!shields) return -1;
    if (shields.get() == Py_None) return 0;
    Ref count(PyObject_GetAttrString(shields.get(), "NUM_SHIELDS"));
    if (!count) return -1;
    const Py_ssize_t n = PyNumber_AsSsize_t(count.get(), PyExc_OverflowError);
    if (n == -1 && PyErr_Occurred()) return -1;
    Ref fzero(PyFloat_FromDouble(0.0));
    if (!fzero) return -1;
    for (Py_ssize_t face = 0; face < n; ++face) {
        Ref f(PyLong_FromSsize_t(face));
        if (!f) return -1;
        Ref a(ncall(shields.get(), "SetMaxShields", {f.get(), fzero.get()}));
        if (!a) return -1;
        Ref b(ncall(shields.get(), "SetCurrentShields", {f.get(), fzero.get()}));
        if (!b) return -1;
    }
    return 0;
}

// ── Python surface ──────────────────────────────────────────────────────────

PyObject* py_is_rock(PyObject*, PyObject* o) { return PyBool_FromLong(is_rock(o) ? 1 : 0); }

PyObject* py_become(PyObject*, PyObject* ship) {
    if (become_rock(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_maybe_become(PyObject*, PyObject* ship) {
    const int r = maybe_become_rock(ship);
    if (r < 0) return nullptr;
    return PyBool_FromLong(r);
}

PyObject* py_test_set_rock(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "_test_set_rock(obj, flag)");
        return nullptr;
    }
    const int t = PyObject_IsTrue(args[1]);
    if (t < 0) return nullptr;
    if (set_rock(args[0], t != 0) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"object_is_rock", reinterpret_cast<PyCFunction>(&py_is_rock), METH_O,
     "object_is_rock(obj): the rock flag of obj's record (rocks_native.h THE FLAG); False "
     "for an object with none. engine.rocks.rock.is_rock is this function."},
    {"ship_become_rock", reinterpret_cast<PyCFunction>(&py_become), METH_O,
     "ship_become_rock(ship): the rock flag, then BECOME (rocks_native.h): RockClass_Create's "
     "rock-making."},
    {"ship_maybe_become_rock", reinterpret_cast<PyCFunction>(&py_maybe_become), METH_O,
     "ship_maybe_become_rock(ship): SetupProperties' MAYBE BECOME (rocks_native.h): True when "
     "ship is (now) a rock."},
    {"_test_set_rock",
     reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_test_set_rock)),
     METH_FASTCALL,
     "TEST-ONLY: _test_set_rock(obj, flag): THE FLAG written alone (no BECOME), as the deleted "
     "`__class__` swap + native_combat.reclassify did for tests."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

bool is_rock(PyObject* o) {
    const dauntless::combat::ObjectRow* r = objects::record_of(o);
    return r != nullptr && r->is_rock != 0;
}

int set_rock(PyObject* o, bool flag) {
    bool row = false;
    dauntless::combat::ObjectRow* r = objects::record_for_write(o, "SetupProperties", &row);
    if (r == nullptr) {
        if (!PyErr_Occurred())
            PyErr_Format(PyExc_TypeError, "a rock flag needs an ObjectClass, not %R",
                         reinterpret_cast<PyObject*>(Py_TYPE(o)));
        return -1;
    }
    r->is_rock = flag ? 1 : 0;
    if (row) objects::wrote();
    if (call_own("set_index_set_rock", {o, flag ? Py_True : Py_False}) < 0) return -1;
    return call_mod_void("engine.appc.proximity_cache", "bump", {});
}

int become_rock(PyObject* ship) {
    if (set_rock(ship, true) < 0) return -1;
    return become(ship);
}

int maybe_become_rock(PyObject* ship) {
    if (is_rock(ship)) return become(ship) < 0 ? -1 : 1;
    Ref ship_cls(mod_attr("engine.appc.ships", "ShipClass"));
    if (!ship_cls) return -1;
    if (reinterpret_cast<PyObject*>(Py_TYPE(ship)) != ship_cls.get()) return 0;
    Ref genus(ncall(ship, "GetGenus", {}));
    Ref as_int(genus ? PyNumber_Long(genus.get()) : nullptr);
    if (!as_int) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    Ref asteroid(mod_attr("App", "GENUS_ASTEROID"));
    if (!asteroid) return -1;
    const int eq = PyObject_RichCompareBool(as_int.get(), asteroid.get(), Py_EQ);
    if (eq <= 0) return eq;
    return become_rock(ship) < 0 ? -1 : 1;
}

int log_set_ai_ignored(PyObject* rock) {
    Ref name(ncall(rock, "GetName", {}));
    Ref text(name ? PyObject_Str(name.get()) : nullptr);
    Ref err(text ? PyObject_CallOneArg(PyExc_RuntimeError, text.get()) : nullptr);
    Ref what(err ? PyUnicode_FromString("SetAI on a rock ignored") : nullptr);
    if (!what) return -1;
    return call_mod_void("engine.dev_mode", "log_swallowed", {what.get(), err.get()});
}

int install(PyObject* module) {
    g_module = module;
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* d = kDefs; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            Py_DECREF(mod_name);
            return -1;
        }
    }
    Py_DECREF(mod_name);
    return 0;
}

}  // namespace dauntless::host::rocks
