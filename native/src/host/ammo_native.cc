// native/src/host/ammo_native.cc -- the torpedo ammo type is native (C
// runtime phase 2 Task 11c slice 3). ammo_native.h has the shape.

#include "ammo_native.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it

#include <algorithm>
#include <cstdint>
#include <stdexcept>

#include "dauntless/combat/mirror.h"
#include "native_base.h"
#include "objects_native.h"

namespace dauntless::host::ammo {
namespace {

namespace cb = dauntless::combat;
using cb::Field;

class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }

private:
    PyObject* p_ = nullptr;
};

struct Names {
    PyObject* name = nullptr;
    PyObject* launch_speed = nullptr;
    PyObject* power_cost = nullptr;
    PyObject* script = nullptr;
    PyObject* unlimited = nullptr;
    PyObject* available = nullptr;
    PyObject* max_torpedoes = nullptr;
} n;

native_base::Object* base(PyObject* o) { return reinterpret_cast<native_base::Object*>(o); }

std::int64_t handle(PyObject* o) { return native_base::handle_of(o, cb::Kind::Ammo); }

// The record: `h` >= 0 its Ammo row (read through the mirror's generic
// getters, written through its setters, which bump the epoch), else `p` the
// parked record.
struct Rec {
    std::int64_t h = -1;
    cb::AmmoRow* p = nullptr;
};

int stale(PyObject* o, const char* method, std::int64_t h) {
    PyErr_Format(PyExc_ValueError, "%.200s.%s: its Ammo row %lld is gone",
                 Py_TYPE(o)->tp_name, method, static_cast<long long>(h));
    return -1;
}

// `o`'s record (its row, else its parked record, made with the defaults
// when it has none). 0, or -1: no native base, or a stale row handle.
int rec_of(PyObject* o, Rec* out, const char* method) {
    if (!native_base::check(o)) {
        PyErr_Format(PyExc_TypeError, "%s: %.200s has no native base", method,
                     Py_TYPE(o)->tp_name);
        return -1;
    }
    const std::int64_t h = handle(o);
    if (h >= 0) {
        if (cb::mirror().ammo(h) == nullptr) return stale(o, method, h);
        out->h = h;
        out->p = nullptr;
        return 0;
    }
    native_base::Object* b = base(o);
    if (b->ammo_parked == nullptr) b->ammo_parked = new cb::AmmoRow();
    out->h = -1;
    out->p = b->ammo_parked;
    return 0;
}

// A writer's record: THE MAIN-THREAD RULE first.
int wrec_of(PyObject* o, Rec* out, const char* method) {
    if (native_base::check(o) && objects::main_only(o, method) < 0) return -1;
    return rec_of(o, out, method);
}

std::int64_t& parked_i(cb::AmmoRow& r, Field f) {
    switch (f) {
        case Field::_unlimited: return r._unlimited;
        case Field::_available: return r._available;
        default: return r._max_torpedoes;
    }
}

std::int64_t get(const Rec& r, Field f) {
    return r.h >= 0 ? cb::mirror().get_i(r.h, f) : parked_i(*r.p, f);
}

int put(const Rec& r, Field f, std::int64_t v) {
    if (r.h < 0) {
        parked_i(*r.p, f) = v;
        return 0;
    }
    try {
        cb::mirror().set_i(r.h, f, v);
    } catch (const std::exception& e) {
        PyErr_SetString(PyExc_ValueError, e.what());
        return -1;
    }
    return 0;
}

// int(v) in int64 (OverflowError past it, as the deleted OwnedScalar(int)).
int to_i64(PyObject* v, std::int64_t* out) {
    Ref i(PyNumber_Long(v));
    if (!i) return -1;
    const long long x = PyLong_AsLongLong(i.get());
    if (x == -1 && PyErr_Occurred()) return -1;
    *out = x;
    return 0;
}

PyObject* dict_get(PyObject* o, PyObject* name) {
    PyObject** dp = _PyObject_GetDictPtr(o);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    PyObject* v = d != nullptr ? PyDict_GetItemWithError(d, name) : nullptr;
    if (v != nullptr) return Py_NewRef(v);
    if (!PyErr_Occurred()) PyErr_SetObject(PyExc_AttributeError, name);
    return nullptr;
}

int dict_set(PyObject* o, PyObject* name, PyObject* v) { return PyObject_GenericSetAttr(o, name, v); }

// `self.<name>` of a Python-object slot as the deleted method read it.
PyObject* slot(PyObject* self, PyObject* name) { return dict_get(self, name); }

int field_of(PyObject* name, Field* out) {
    if (PyUnicode_Compare(name, n.unlimited) == 0) *out = Field::_unlimited;
    else if (PyUnicode_Compare(name, n.available) == 0) *out = Field::_available;
    else if (PyUnicode_Compare(name, n.max_torpedoes) == 0) *out = Field::_max_torpedoes;
    else return PyErr_Occurred() ? -1 : 0;
    return 1;
}

PyObject* read_field(const Rec& r, Field f) {
    const std::int64_t v = get(r, f);
    if (f == Field::_unlimited) return PyBool_FromLong(v != 0);
    return PyLong_FromLongLong(v);
}

// The member's raw write, typed as the deleted descriptor took it
// (OwnedScalar(bool): bool(v); OwnedScalar(int): int(v), int64).
// The record is fetched only AFTER the conversion, which may run Python
// that gives the type a row (its parked record is deleted) or takes the
// row back (checkpoint A sweep A9a item 2).
int write_field(PyObject* o, const char* method, Field f, PyObject* v) {
    std::int64_t x;
    if (f == Field::_unlimited) {
        const int t = PyObject_IsTrue(v);
        if (t < 0) return -1;
        x = t;
    } else if (to_i64(v, &x) < 0) {
        return -1;
    }
    Rec r;
    if (rec_of(o, &r, method) < 0) return -1;
    return put(r, f, x);
}

// ammo_init(self, name, launch_speed, power_cost, max_torpedoes, script):
// the deleted __init__ body after its registration, in its order.
PyObject* py_init(PyObject*, PyObject* const* a, Py_ssize_t nargs) {
    if (nargs != 6) {
        PyErr_SetString(PyExc_TypeError,
                        "ammo_init(self, name, launch_speed, power_cost, max_torpedoes, script)");
        return nullptr;
    }
    PyObject* self = a[0];
    Rec r;
    if (wrec_of(self, &r, "TorpedoAmmoType.__init__") < 0) return nullptr;
    if (dict_set(self, n.name, a[1]) < 0) return nullptr;
    Ref ls(PyNumber_Float(a[2]));
    if (!ls || dict_set(self, n.launch_speed, ls.get()) < 0) return nullptr;
    Ref pc(PyNumber_Float(a[3]));
    if (!pc || dict_set(self, n.power_cost, pc.get()) < 0) return nullptr;
    if (dict_set(self, n.script, a[5]) < 0) return nullptr;
    // `None` marks an UNDECLARED slot: the reserve is inert. A declared int
    // (incl. 0) is finite and spawns fully loaded.
    const bool none = a[4] == Py_None;
    std::int64_t mx = 0;
    if (!none && to_i64(a[4], &mx) < 0) return nullptr;
    if (rec_of(self, &r, "TorpedoAmmoType.__init__") < 0 ||
        put(r, Field::_unlimited, none ? 1 : 0) < 0 || put(r, Field::_max_torpedoes, mx) < 0 ||
        put(r, Field::_available, mx) < 0)
        return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_member(PyObject*, PyObject* const* a, Py_ssize_t nargs) {
    if (nargs != 2 || !PyUnicode_Check(a[1])) {
        PyErr_SetString(PyExc_TypeError, "ammo_member(ammo, name)");
        return nullptr;
    }
    Field f;
    const int k = field_of(a[1], &f);
    if (k < 0) return nullptr;
    if (k == 0) {
        PyErr_SetObject(PyExc_KeyError, a[1]);
        return nullptr;
    }
    Rec r;
    if (rec_of(a[0], &r, "ammo_member") < 0) return nullptr;
    return read_field(r, f);
}

PyObject* py_set_members(PyObject*, PyObject* args, PyObject* kw) {
    PyObject* o;
    if (!PyArg_ParseTuple(args, "O:ammo_set_members", &o)) return nullptr;
    Rec r;
    if (wrec_of(o, &r, "ammo_set_members") < 0) return nullptr;
    if (kw == nullptr) Py_RETURN_NONE;
    PyObject *k, *v;
    Py_ssize_t pos = 0;
    while (PyDict_Next(kw, &pos, &k, &v)) {
        Field f;
        const int found = field_of(k, &f);
        if (found < 0) return nullptr;
        if (found == 0) {
            PyErr_Format(PyExc_KeyError, "no ammo member %R", k);
            return nullptr;
        }
        if (write_field(o, "ammo_set_members", f, v) < 0) return nullptr;
    }
    Py_RETURN_NONE;
}

PyObject* py_member_names(PyObject*, PyObject*) {
    return PyTuple_Pack(3, n.unlimited, n.available, n.max_torpedoes);
}

PyMethodDef kMethods[] = {
    {"ammo_init", cxx_errors::meth<&py_init>(),
     METH_FASTCALL,
     "ammo_init(self, name, launch_speed, power_cost, max_torpedoes, script): "
     "TorpedoAmmoType.__init__'s slots and record (ammo_native.h)."},
    {"ammo_member", cxx_errors::meth<&py_member>(),
     METH_FASTCALL, "ammo_member(ammo, name): a record member, by the deleted attribute's name."},
    {"ammo_set_members",
     cxx_errors::meth<&py_set_members>(),
     METH_VARARGS | METH_KEYWORDS, "ammo_set_members(ammo, **members): raw record writes (tests)."},
    {"ammo_member_names", cxx_errors::meth<&py_member_names>(), METH_NOARGS, "The names ammo_member answers."},
    {nullptr, nullptr, 0, nullptr},
};

int intern(PyObject*& slot, const char* s) {
    slot = PyUnicode_InternFromString(s);
    return slot != nullptr ? 0 : -1;
}

}  // namespace

void park(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Ammo))) return;
    if (!native_base::check(o)) return;
    const cb::AmmoRow* row = cb::mirror().ammo(h);
    if (row == nullptr) return;  // already freed: nothing to keep
    native_base::Object* b = base(o);
    try {
        if (b->ammo_parked == nullptr) b->ammo_parked = new cb::AmmoRow();
    } catch (...) {
        return;  // out of memory: the record is lost, as the row
    }
    *b->ammo_parked = *row;
}

void unpark(PyObject* o, std::int64_t h) noexcept {
    if (!cb::handle_is_kind(h, static_cast<std::int64_t>(cb::Kind::Ammo))) return;
    if (!native_base::check(o)) return;
    native_base::Object* b = base(o);
    if (b->ammo_parked == nullptr) return;
    const cb::AmmoRow p = *b->ammo_parked;
    try {
        auto& m = cb::mirror();
        m.set_i(h, Field::_unlimited, p._unlimited);
        m.set_i(h, Field::_available, p._available);
        m.set_i(h, Field::_max_torpedoes, p._max_torpedoes);
        m.set_i(h, Field::ammo_launch_state, p.ammo_launch_state);
        m.set_f(h, Field::ammo_launch_speed, p.ammo_launch_speed);
    } catch (...) {
        return;  // a stale row: the parked record stays
    }
    delete b->ammo_parked;
    b->ammo_parked = nullptr;
}

int unlimited(PyObject* ammo, bool dflt, int* out) {
    if (native_base::check(ammo) &&
        (handle(ammo) >= 0 || base(ammo)->ammo_parked != nullptr)) {
        Rec r;
        if (rec_of(ammo, &r, "_unlimited") < 0) return -1;
        *out = get(r, Field::_unlimited) != 0 ? 1 : 0;
        return 0;
    }
    PyObject* v = nullptr;
    const int found = _PyObject_LookupAttr(ammo, n.unlimited, &v);
    if (found < 0) return -1;
    if (found == 0) {
        *out = dflt ? 1 : 0;
        return 0;
    }
    const int t = PyObject_IsTrue(v);
    Py_DECREF(v);
    if (t < 0) return -1;
    *out = t;
    return 0;
}

PyObject* get_ammo_name(PyObject* self, PyObject*) { return slot(self, n.name); }

PyObject* get_max_torpedoes(PyObject* self, PyObject*) {
    Rec r;
    if (rec_of(self, &r, "GetMaxTorpedoes") < 0) return nullptr;
    return read_field(r, Field::_max_torpedoes);
}

// Declaring a max makes the type finite (App.py:9573).
PyObject* set_max_torpedoes(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE before the value's conversion (fix round 2).
    if (native_base::check(self) && objects::main_only(self, "SetMaxTorpedoes") < 0)
        return nullptr;
    std::int64_t x;
    if (to_i64(v, &x) < 0) return nullptr;
    Rec r;
    if (wrec_of(self, &r, "SetMaxTorpedoes") < 0) return nullptr;
    if (put(r, Field::_max_torpedoes, x) < 0 || put(r, Field::_unlimited, 0) < 0) return nullptr;
    if (get(r, Field::_available) > x && put(r, Field::_available, x) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* get_torpedo_script(PyObject* self, PyObject*) { return slot(self, n.script); }

PyObject* set_torpedo_script(PyObject* self, PyObject* script) {
    // THE MAIN-THREAD RULE first: refused off the main thread, nothing
    // written and nothing pushed.
    if (objects::main_only(self, "SetTorpedoScript") < 0) return nullptr;
    if (dict_set(self, n.script, script) < 0) return nullptr;
    // native_combat from sys.modules, imported only when absent (sys_module
    // .h's rule; fix round 2): no builtins.__import__ per call.
    PyObject* name = PyUnicode_FromString("engine.appc.native_combat");
    if (name == nullptr) return nullptr;
    PyObject* nc = PyImport_GetModule(name);
    if (nc == nullptr && !PyErr_Occurred()) nc = PyImport_Import(name);
    Py_DECREF(name);
    if (nc == nullptr) return nullptr;
    PyObject* r = PyObject_CallMethod(nc, "push_ammo_launch", "O", self);
    Py_DECREF(nc);
    if (r == nullptr) return nullptr;
    Py_DECREF(r);
    Py_RETURN_NONE;
}

// Rounds loaded for this type (GetNumAvailableTorpsToType(slot)).
PyObject* get_available(PyObject* self, PyObject*) {
    Rec r;
    if (rec_of(self, &r, "GetAvailable") < 0) return nullptr;
    return read_field(r, Field::_available);
}

// `_is_unlimited()` (EXTENSION): the record's flag.
PyObject* is_unlimited(PyObject* self, PyObject*) {
    Rec r;
    if (rec_of(self, &r, "_is_unlimited") < 0) return nullptr;
    return PyBool_FromLong(get(r, Field::_unlimited) != 0);
}

PyObject* set_available(PyObject* self, PyObject* v) {
    // THE MAIN-THREAD RULE before the value's conversion (fix round 2).
    if (native_base::check(self) && objects::main_only(self, "SetAvailable") < 0)
        return nullptr;
    std::int64_t x;
    if (to_i64(v, &x) < 0) return nullptr;
    Rec r;
    if (wrec_of(self, &r, "SetAvailable") < 0) return nullptr;
    if (get(r, Field::_unlimited) == 0)
        x = std::max<std::int64_t>(0, std::min(x, get(r, Field::_max_torpedoes)));
    if (put(r, Field::_available, x) < 0) return nullptr;
    Py_RETURN_NONE;
}

// Load (+) or expend (-) rounds, clamped to [0, max]; no-op for an
// unlimited type. K1 logs a launch's AddAvailable(-1) itself
// (k1_fire_control.cc, log_launch): change both.
PyObject* add_available(PyObject* self, PyObject* delta) {
    // THE MAIN-THREAD RULE before the read, the unlimited no-op and the
    // delta's conversion (fix round 2; T11-R3 extended).
    if (native_base::check(self) && objects::main_only(self, "AddAvailable") < 0)
        return nullptr;
    Rec r;
    if (rec_of(self, &r, "AddAvailable") < 0) return nullptr;
    if (get(r, Field::_unlimited) != 0) Py_RETURN_NONE;
    std::int64_t d;
    if (to_i64(delta, &d) < 0) return nullptr;
    if (wrec_of(self, &r, "AddAvailable") < 0) return nullptr;
    const std::int64_t x =
        std::max<std::int64_t>(0, std::min(get(r, Field::_available) + d,
                                           get(r, Field::_max_torpedoes)));
    if (put(r, Field::_available, x) < 0) return nullptr;
    Py_RETURN_NONE;
}

// SDK TorpedoRun.py:130 -- used to predict torpedo intercept points.
PyObject* get_launch_speed(PyObject* self, PyObject*) {
    Ref v(slot(self, n.launch_speed));
    return v ? PyNumber_Float(v.get()) : nullptr;
}

// SDK App.py:9570 -- per-shot power debit.
PyObject* get_power_cost(PyObject* self, PyObject*) {
    Ref v(slot(self, n.power_cost));
    return v ? PyNumber_Float(v.get()) : nullptr;
}

int install(PyObject* module) {
    if (intern(n.name, "_name") < 0 || intern(n.launch_speed, "_launch_speed") < 0 ||
        intern(n.power_cost, "_power_cost") < 0 || intern(n.script, "_script") < 0 ||
        intern(n.unlimited, "_unlimited") < 0 || intern(n.available, "_available") < 0 ||
        intern(n.max_torpedoes, "_max_torpedoes") < 0)
        return -1;
    for (PyMethodDef* d = kMethods; d->ml_name != nullptr; ++d) {
        PyObject* f = PyCFunction_NewEx(d, nullptr, nullptr);
        if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
            Py_XDECREF(f);
            return -1;
        }
    }
    return 0;
}

}  // namespace dauntless::host::ammo
