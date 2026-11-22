// native/src/host/death_native.cc -- see death_native.h.
#include "death_native.h"

#include "combat_effect_queue.h"
#include "countdown_walks.h"
#include "damage_queues.h"
#include "method_table.h"
#include "subsystems_native.h"

#include <cstring>
#include <initializer_list>
#include <span>

namespace dauntless::host::death {
namespace {

namespace mt = dauntless::host::method_table;

// An owned reference.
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

// The recorder's seam (TEST ONLY; a strong reference, or nullptr).
PyObject* g_spy = nullptr;

PyObject* mod_attr(const char* module, const char* attr) {
    Ref m(PyImport_ImportModule(module));
    if (!m) return nullptr;
    return PyObject_GetAttrString(m.get(), attr);
}

// `module.fn(*args, **kw)` (kw may be nullptr): NEW, or nullptr.
PyObject* call_mod(const char* module, const char* fn, std::initializer_list<PyObject*> args,
                   PyObject* kw = nullptr) {
    Ref f(mod_attr(module, fn));
    if (!f) return nullptr;
    Ref a(PyTuple_New(static_cast<Py_ssize_t>(args.size())));
    if (!a) return nullptr;
    Py_ssize_t i = 0;
    for (PyObject* o : args) PyTuple_SET_ITEM(a.get(), i++, Py_NewRef(o));
    return PyObject_Call(f.get(), a.get(), kw);
}

// `obj.<name>(*args)` AS NATIVE CODE CALLS IT (THE RULE). NEW, or nullptr.
PyObject* ncall(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    Ref pyname(PyUnicode_InternFromString(name));
    if (!pyname) return nullptr;
    return mt::call_native(obj, name, pyname.get(), args.begin(),
                           static_cast<Py_ssize_t>(args.size()));
}

// hasattr(obj, name): 1 / 0 / -1.
int has_attr(PyObject* obj, const char* name) {
    PyObject* v = PyObject_GetAttrString(obj, name);
    if (v != nullptr) {
        Py_DECREF(v);
        return 1;
    }
    if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
    PyErr_Clear();
    return 0;
}

// engine.core.ids.implements(obj, name): `name` defined on obj's class MRO.
bool implements(PyObject* obj, const char* name) {
    Ref n(PyUnicode_InternFromString(name));
    if (!n) {
        PyErr_Clear();
        return false;
    }
    return _PyType_Lookup(Py_TYPE(obj), n.get()) != nullptr;
}

// bool(obj.<name>()) as native code calls it: 1 / 0 / -1.
int truthy_call(PyObject* obj, const char* name) {
    Ref r(ncall(obj, name, {}));
    return r ? PyObject_IsTrue(r.get()) : -1;
}

// `a > 0.0` as Python compares it: 1 / 0 / -1.
int positive(PyObject* v) {
    Ref zero(PyFloat_FromDouble(0.0));
    return zero ? PyObject_RichCompareBool(v, zero.get(), Py_GT) : -1;
}

// objects._is_critical: `sub is None or not hasattr(sub, "IsCritical")` ->
// 0, else bool(sub.IsCritical()).
int is_critical(PyObject* sub) {
    if (sub == Py_None) return 0;
    const int has = has_attr(sub, "IsCritical");
    if (has <= 0) return has;
    return truthy_call(sub, "IsCritical");
}

// ZERO_CROSS(ship, sub, crossed, killer) appended (effect_queue.emit).
int emit_zero_cross(PyObject* ship, PyObject* sub, bool crossed, PyObject* killer) {
    void* ptrs[4] = {Py_NewRef(ship), Py_NewRef(sub), Py_NewRef(crossed ? Py_True : Py_False),
                     Py_NewRef(killer)};
    effect_queue().append_objects(EffectKind::ZERO_CROSS, std::span<void* const>(ptrs, 4));
    return 0;
}

// NOTE_WRITE.
int note_write(PyObject* ship, PyObject* sub, PyObject* before, PyObject* killer) {
    if (ship == Py_None || sub == Py_None) return 0;
    Ref after(ncall(sub, "GetCondition", {}));
    if (!after) return -1;
    const int still = positive(after.get());
    if (still != 0) return still < 0 ? -1 : 0;
    const int crossed = positive(before);
    if (crossed < 0) return -1;
    if (!crossed) {
        const int crit = is_critical(sub);
        if (crit <= 0) return crit;
    }
    return emit_zero_cross(ship, sub, crossed != 0, killer);
}

// THE CONDITION WRITE (the deleted objects.write_condition).
int write_condition(PyObject* ship, PyObject* sub, PyObject* value, PyObject* killer) {
    if (subsystems::is_subsystem(sub)) {
        Ref r(subsystems::set_condition_chain(sub, value, killer, ship));
        return r ? 0 : -1;
    }
    Ref before(ncall(sub, "GetCondition", {}));
    if (!before) return -1;
    Ref r(ncall(sub, "SetCondition", {value}));
    if (!r) return -1;
    return note_write(ship, sub, before.get(), killer);
}

// The deleted objects._route_zero_crossing (crossed only).
int route_zero_crossing(PyObject* ship, PyObject* sub) {
    Ref power(implements(ship, "GetPowerSubsystem") ? ncall(ship, "GetPowerSubsystem", {})
                                                     : Py_NewRef(Py_None));
    if (!power) return -1;
    if (power.get() != Py_None && sub == power.get()) {
        // Only a real, targetable power plant breaches: an asteroid's hidden
        // plant (SetTargetable(0)) zeroed by the cascade must not.
        const int t = is_targetable(power.get());
        if (t < 0) return -1;
        if (t) damage_queues::breach_arm(ship);
        return 0;
    }
    Ref hull(implements(ship, "GetHull") ? ncall(ship, "GetHull", {}) : Py_NewRef(Py_None));
    if (!hull) return -1;
    if (hull.get() != Py_None && sub == hull.get()) return countdown_walks::cascade_schedule(ship);
    return 0;
}

// The deleted death_check._is_breached_plant.
int is_breached_plant(PyObject* ship, PyObject* sub) {
    if (!implements(ship, "GetPowerSubsystem")) return 0;
    Ref power(ncall(ship, "GetPowerSubsystem", {}));
    if (!power) return -1;
    if (sub != power.get()) return 0;
    const int t = is_targetable(sub);
    if (t <= 0) return t;
    return truthy_call(sub, "IsDestroyed");
}

// The deleted objects._begin_death: the one death entry.
int begin_death(PyObject* ship, PyObject* killer) {
    Ref rock(call_mod("engine.rocks.rock", "is_rock", {ship}));
    if (!rock) return -1;
    const int is_rock = PyObject_IsTrue(rock.get());
    if (is_rock < 0) return -1;
    Ref kw(Py_BuildValue("{s:O}", "killer", killer));
    if (!kw) return -1;
    Ref r(is_rock ? call_mod("engine.rocks.death", "begin", {ship}, kw.get())
                  : call_mod("engine.appc.ship_death", "begin", {ship}, kw.get()));
    return r ? 0 : -1;
}

// getattr(obj, name, None): NEW, or nullptr.
PyObject* getattr_or_none(PyObject* obj, const char* name) {
    PyObject* v = nullptr;
    Ref n(PyUnicode_InternFromString(name));
    if (!n) return nullptr;
    if (_PyObject_LookupAttr(obj, n.get(), &v) < 0) return nullptr;
    return v != nullptr ? v : Py_NewRef(Py_None);
}

PyObject* py_queue_blast(PyObject*, PyObject* sub) {
    if (queue_blast(sub) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_detached_parts(PyObject*, PyObject* ship) { return detached_parts(ship); }

PyObject* py_is_detached(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_SetString(PyExc_TypeError, "is_detached(ship, part_name)");
        return nullptr;
    }
    const int t = is_detached(args[0], args[1]);
    return t < 0 ? nullptr : PyBool_FromLong(t);
}

PyObject* py_is_targetable(PyObject*, PyObject* sub) {
    const int t = is_targetable(sub);
    return t < 0 ? nullptr : PyBool_FromLong(t);
}

PyObject* py_test_spy(PyObject*, PyObject* fn) {
    Py_XSETREF(g_spy, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"death_is_targetable", &py_is_targetable, METH_O,
     "objects._is_targetable(sub): True for None or a subsystem with no "
     "IsTargetable, else bool(sub.IsTargetable())."},
    {"death_queue_blast", &py_queue_blast, METH_O,
     "internal_blast.queue(sub): a subsystem's transition to DESTROYED queues "
     "its internal blast (death_native.h THE BLAST QUEUE)."},
    {"death_detached_parts", &py_detached_parts, METH_O,
     "part_severance.detached_parts(ship): the names of the parts the ship "
     "has shed (its `_parts_detached` set, made on first use)."},
    {"death_is_detached", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(&py_is_detached)),
     METH_FASTCALL, "part_severance.is_detached(ship, part_name)."},
    {"_test_death_spy", &py_test_spy, METH_O,
     "TEST ONLY: fn(kind, *args) stands in for the death bodies' recorded "
     "calls (the hull cascade's DestroySystem); None clears."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int is_targetable(PyObject* sub) {
    if (sub == Py_None) return 1;
    const int has = has_attr(sub, "IsTargetable");
    if (has <= 0) return has < 0 ? -1 : 1;
    return truthy_call(sub, "IsTargetable");
}

int check(PyObject* ship, PyObject* sub, bool crossed, PyObject* killer) {
    if (implements(ship, "IsInvincible")) {
        const int inv = truthy_call(ship, "IsInvincible");
        if (inv != 0) return inv < 0 ? -1 : 0;
    }
    Ref cond(ncall(sub, "GetCondition", {}));
    if (!cond) return -1;
    const int restored = positive(cond.get());
    if (restored != 0) return restored < 0 ? -1 : 0;  // ruling I1
    if (crossed && route_zero_crossing(ship, sub) < 0) return -1;
    for (const char* state : {"IsDying", "IsDead"}) {
        const int s = truthy_call(ship, state);
        if (s != 0) return s < 0 ? -1 : 0;
    }
    int dies = is_critical(sub);
    if (dies == 0) dies = is_breached_plant(ship, sub);
    if (dies <= 0) return dies;
    return begin_death(ship, killer);
}

int queue_blast(PyObject* sub) {
    Ref ship;
    const int climbs = has_attr(sub, "_climb_to_ship");
    if (climbs < 0) return -1;
    ship.reset(climbs ? ncall(sub, "_climb_to_ship", {}) : Py_NewRef(Py_None));
    if (!ship) return -1;
    if (ship.get() == Py_None) return 0;
    const int has_hull = has_attr(ship.get(), "GetHull");
    if (has_hull < 0) return -1;
    if (has_hull) {
        Ref hull(ncall(ship.get(), "GetHull", {}));
        if (!hull) return -1;
        if (hull.get() == sub) return 0;  // hull = ship death, not a blast
    }
    const int has_dying = has_attr(ship.get(), "IsDying");
    if (has_dying < 0) return -1;
    if (has_dying) {
        const int dying = truthy_call(ship.get(), "IsDying");
        if (dying != 0) return dying < 0 ? -1 : 0;
    }
    // `try: radius = float(sub.GetRadius()) * RADIUS_SCALE except Exception:
    // return`.
    Ref r(ncall(sub, "GetRadius", {}));
    Ref f(r ? PyNumber_Float(r.get()) : nullptr);
    if (!f) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        return 0;
    }
    const double radius = PyFloat_AS_DOUBLE(f.get()) * damage_queues::ib_radius_scale();
    if (radius <= 0.0) return 0;
    damage_queues::ib_push(ship.get(), sub, radius);
    return 0;
}

PyObject* detached_parts(PyObject* ship) {
    Ref d(getattr_or_none(ship, "_parts_detached"));
    if (!d || d.get() != Py_None) return d.release();
    d.reset(PySet_New(nullptr));
    if (!d) return nullptr;
    if (PyObject_SetAttrString(ship, "_parts_detached", d.get()) < 0) {
        // `except Exception: return set()` (a double may refuse the write).
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return nullptr;
        PyErr_Clear();
        return d.release();
    }
    // The table's detached bits and the row's severed names (the bridge's
    // pushes, native_combat, until Task 20).
    for (const char* push : {"push_posed_parts", "push_art_detached"}) {
        Ref r(call_mod("engine.appc.native_combat", push, {ship}));
        if (!r) return nullptr;
    }
    return d.release();
}

int is_detached(PyObject* ship, PyObject* part_name) {
    Ref d(detached_parts(ship));
    return d ? PySequence_Contains(d.get(), part_name) : -1;
}

int note_breach(PyObject* ship, PyObject* plant) {
    return emit_zero_cross(ship, plant, true, Py_None);
}

int cascade_destroy(PyObject* ship, PyObject* sub) {
    if (g_spy != nullptr) {
        Ref kind(PyUnicode_FromString("DestroySystem"));
        if (!kind) return -1;
        Ref spy(Py_NewRef(g_spy));
        Ref r(PyObject_CallFunctionObjArgs(spy.get(), kind.get(), ship, sub, nullptr));
        return r ? 0 : -1;
    }
    Ref r(ncall(ship, "DestroySystem", {sub}));
    return r ? 0 : -1;
}

PyObject* damage_system(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames) {
    // (subsystem, amount, source=None), by position or keyword.
    static const char* const kNames[] = {"subsystem", "amount", "source"};
    PyObject* a[3] = {nullptr, nullptr, Py_None};
    if (nargs > 3) {
        PyErr_Format(PyExc_TypeError,
                     "DamageSystem() takes from 2 to 3 positional arguments but %zd were given",
                     nargs);
        return nullptr;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) a[i] = args[i];
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        const char* key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        if (key == nullptr) return nullptr;
        int slot = -1;
        for (int j = 0; j < 3; ++j)
            if (std::strcmp(key, kNames[j]) == 0) slot = j;
        if (slot < 0) {
            PyErr_Format(PyExc_TypeError,
                         "DamageSystem() got an unexpected keyword argument '%s'", key);
            return nullptr;
        }
        if (slot < nargs) {
            PyErr_Format(PyExc_TypeError, "DamageSystem() got multiple values for argument '%s'",
                         key);
            return nullptr;
        }
        a[slot] = args[nargs + k];
    }
    if (a[0] == nullptr || a[1] == nullptr) {
        PyErr_SetString(PyExc_TypeError,
                        "DamageSystem() missing required argument: 'subsystem' or 'amount'");
        return nullptr;
    }
    PyObject *sub = a[0], *source = a[2];
    if (sub == Py_None) Py_RETURN_NONE;
    Ref amt(PyNumber_Float(a[1]));
    if (!amt) return nullptr;
    if (PyFloat_AS_DOUBLE(amt.get()) <= 0.0) Py_RETURN_NONE;
    Ref done(call_mod("engine.appc.native_combat", "damage_system",
                      {self, sub, amt.get(), source}));
    if (!done) return nullptr;
    const int t = PyObject_IsTrue(done.get());
    if (t < 0) return nullptr;
    if (t) Py_RETURN_NONE;
    // `max(0.0, cur - amt)`: the difference when it is greater, else 0.0.
    Ref cur(ncall(sub, "GetCondition", {}));
    if (!cur) return nullptr;
    Ref diff(PyNumber_Subtract(cur.get(), amt.get()));
    if (!diff) return nullptr;
    const int gt = positive(diff.get());
    if (gt < 0) return nullptr;
    Ref value(gt ? Py_NewRef(diff.get()) : PyFloat_FromDouble(0.0));
    if (!value || write_condition(self, sub, value.get(), source) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* destroy_system(PyObject* self, PyObject* sub) {
    if (sub == Py_None) Py_RETURN_NONE;
    Ref zero(PyFloat_FromDouble(0.0));
    if (!zero || write_condition(self, sub, zero.get(), Py_None) < 0) return nullptr;
    const int has = has_attr(sub, "SetDestroyed");
    if (has < 0) return nullptr;
    if (has) {
        Ref r(ncall(sub, "SetDestroyed", {Py_True}));
        if (!r) return nullptr;
    }
    Py_RETURN_NONE;
}

int install(PyObject* module) {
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

}  // namespace dauntless::host::death
