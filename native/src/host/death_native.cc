// native/src/host/death_native.cc -- see death_native.h.
#include "death_native.h"
#include "event_bus.h"
#include "object_ids.h"
#include "rocks_native.h"

#include "combat_effect_queue.h"
#include "dauntless/combat/py_math.h"
#include "cxx_errors.h"
#include "countdown_walks.h"
#include "callout.h"
#include "damage_queues.h"
#include "death_walk.h"
#include "dev_log.h"
#include "game_rng.h"
#include "method_table.h"
#include "objects_native.h"
#include "part_slots.h"
#include "presentation_rng.h"
#include "store_offmain.h"
#include "subsystems_native.h"

#include "dauntless/combat/damage.h"

#include <cmath>
#include <cstring>
#include <utility>
#include <vector>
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
// TEST ONLY: BC's stream in the death bodies, scripted (a strong
// reference, or nullptr): the deleted `death_cascade._rand` a test patched.
PyObject* g_stream = nullptr;

// THE MAIN-THREAD RULE, FIRST (AB-2; checkpoint A sweep A10): 0 on
// the main thread; off it -1 with RuntimeError naming
// `entry`, before any argument is converted, any draw made or anything read
// or written (main_first below is retire's, with its own text).
int entry_first(const char* entry) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "%s: off the main thread (the main thread); nothing was written",
                 entry);
    return -1;
}


// `module.attr`, NEW, read at each call (callout.h).
using callout::mod_attr;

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

// OFF THE MAIN THREAD, A WHOLE CALL QUEUED (the F-5 paths, Ruling T20-3;
// AddDamage the fifth and DestroySystem made whole, Ruling CPA-17 OD-T1):
// native_combat._dmg_defer(key, <replay>, arg), both read now, for the main
// thread's drain (keyed on `key`: a call aimed at a collected object is
// dropped, as the condition write's). 0, or -1 with the error. Before
// configure() it raises native_combat._require_live's error and queues
// nothing: DamageSystem's order (native_combat.damage_system checks it
// before its thread test; A10 fix round 1).
int defer_whole(PyObject* key, const char* replay, PyObject* arg) {
    Ref live(call_mod("engine.appc.native_combat", "_require_live", {}));
    if (!live) return -1;
    Ref fn(mod_attr("engine.appc.native_combat", replay));
    if (!fn) return -1;
    Ref r(call_mod("engine.appc.native_combat", "_dmg_defer", {key, fn.get(), arg}));
    return r ? 0 : -1;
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
    if (!rocks::is_rock(ship)) return ship_begin(ship, killer);
    // A rock's death: its C body (rocks_native.h THE ROCK DEATH; T20 slice
    // 20-R2), called directly.
    return rocks::begin(ship, killer);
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
    if (entry_first("death_queue_blast") < 0) return nullptr;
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

// fn, None or no argument (off): the seam's new holder value.
PyObject* seam_arg(PyObject* const* args, Py_ssize_t nargs, const char* fn) {
    if (nargs > 1) {
        PyErr_Format(PyExc_TypeError, "%s([fn])", fn);
        return nullptr;
    }
    return Py_NewRef(nargs == 0 ? Py_None : args[0]);
}

PyObject* py_test_spy(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    PyObject* fn = seam_arg(args, nargs, "_test_death_spy");
    if (fn == nullptr) return nullptr;
    if (fn == Py_None) Py_CLEAR(fn);
    Py_XSETREF(g_spy, fn);
    Py_RETURN_NONE;
}

PyObject* py_test_stream(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    PyObject* fn = seam_arg(args, nargs, "_test_death_stream");
    if (fn == nullptr) return nullptr;
    if (fn == Py_None) Py_CLEAR(fn);
    Py_XSETREF(g_stream, fn);
    Py_RETURN_NONE;
}

PyMethodDef kDefs[] = {
    {"death_is_targetable", cxx_errors::meth<&py_is_targetable>(), METH_O,
     "objects._is_targetable(sub): True for None or a subsystem with no "
     "IsTargetable, else bool(sub.IsTargetable())."},
    {"death_queue_blast", cxx_errors::meth<&py_queue_blast>(), METH_O,
     "internal_blast.queue(sub): a subsystem's transition to DESTROYED queues "
     "its internal blast (death_native.h THE BLAST QUEUE)."},
    {"death_detached_parts", cxx_errors::meth<&py_detached_parts>(), METH_O,
     "part_severance.detached_parts(ship): the names of the parts the ship "
     "has shed (its `_parts_detached` set, made on first use)."},
    {"death_is_detached", cxx_errors::meth<&py_is_detached>(),
     METH_FASTCALL, "part_severance.is_detached(ship, part_name)."},
    {"_test_death_spy",
     cxx_errors::meth<&py_test_spy>(), METH_FASTCALL,
     "TEST ONLY: fn(kind, *args) stands in for the death bodies' recorded "
     "calls (DestroySystem, AddDamage, splash, plan, duration; "
     "NotImplemented: the real call); None clears."},
    {"_test_death_stream",
     cxx_errors::meth<&py_test_stream>(), METH_FASTCALL,
     "TEST ONLY: fn(n) answers BC's stream in the death bodies (the deleted "
     "death_cascade._rand); None clears."},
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
    // The table's detached bits (part_slots.h's push; T20 slice 20-I3a), then
    // the row's severed names (part_slots.h push_art_detached; 20-I3b).
    if (part_slots::push_posed_c(ship) < 0 || part_slots::push_art_detached_c(ship) < 0)
        return nullptr;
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
    // Off the main thread the whole call is queued (defer_whole): the
    // condition write AND the destroyed flag land together at the drain (it
    // was half-queued: the write deferred, then SetDestroyed refused).
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (!main) {
        if (defer_whole(sub, "_replay_destroy_system", self) < 0) return nullptr;
        Py_RETURN_NONE;
    }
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

// ══ THE THROES: ship_death, death_cascade, splash_damage, visible_damage ══
namespace {

// The cascade's constants (death_cascade.py's BC values; it pushes none:
// these are the C homes, and the module names them from the bindings).
constexpr double kThroesMin = 5.0;
constexpr double kLifetimeUnset = 1.0e6;
constexpr double kBlastSpacingUnit = 0.15;
constexpr long kBlastSpacingSteps = 4;
constexpr long kDamageChanceIn10 = 3;
constexpr double kDamageRadiusFraction = 0.25;
constexpr double kDamageStrength = 600.0;
constexpr double kBlastSizeFraction = 0.25;
constexpr std::size_t kMaxBlasts = 200;
// The final barrage's (death_cascade.py BLAST_LIFE / PUFFS_MAX: C homes).
constexpr double kBlastLife = 1.5;
constexpr long kPuffsMax = 5;

// visible_damage's `hole_scale`: the death cascade's blast size tier on the
// VISIBLE half of AddDamage (its gameplay half never sees it).
double g_hole_scale = 1.0;

// The recorder's seam: 1 with *out (NEW) when it answered, 0 when it is
// not set or answered NotImplemented (the real call runs), -1.
int spy(const char* kind, std::initializer_list<PyObject*> args, PyObject** out) {
    if (g_spy == nullptr) return 0;
    Ref k(PyUnicode_FromString(kind));
    if (!k) return -1;
    Ref fn(Py_NewRef(g_spy));
    std::vector<PyObject*> v{k.get()};
    v.insert(v.end(), args.begin(), args.end());
    *out = PyObject_Vectorcall(fn.get(), v.data(), v.size(), nullptr);
    if (*out == nullptr) return -1;
    if (*out == Py_NotImplemented) {
        Py_CLEAR(*out);
        return 0;
    }
    return 1;
}

// `except Exception as _e: dev_mode.log_swallowed(what, _e)`, the C
// log_swallowed (dev_log.h): 0, or -1 (a BaseException, or the log's error).
int swallow(const char* what) {
    if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
    PyObject *t, *v, *tb;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (tb != nullptr) PyException_SetTraceback(v, tb);
    Ref et(t), ev(v), etb(tb);
    PyObject* saved = PyErr_GetHandledException();
    PyErr_SetHandledException(ev.get());
    Ref w(PyUnicode_FromString(what));
    // The C log_swallowed (dev_log.h; Ruling OVR-1 slice 4c: no lookup).
    const int r = w ? dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return r;
}

// A draw stream: BC's (the C game stream behind GetRandomNumber), the
// presentation generator P, or a caller's Python callable.
struct Rand {
    PyObject* fn = nullptr;  // borrowed; nullptr / None: BC's
    bool presentation = false;
};

// rand(n) as a float (the deleted bodies only ever do arithmetic with it):
// 0, or -1.
int draw(const Rand& r, long n, double* out) {
    Ref arg(PyLong_FromLong(n));
    if (!arg) return -1;
    PyObject* fn = (r.fn == nullptr || r.fn == Py_None) ? g_stream : r.fn;
    Ref v(r.presentation ? presrng::rand_object(arg.get())
          : fn == nullptr ? dauntless::rng::get_random_number(arg.get())
                          : PyObject_CallOneArg(fn, arg.get()));
    if (!v) return -1;
    *out = PyFloat_AsDouble(v.get());
    return (*out == -1.0 && PyErr_Occurred()) ? -1 : 0;
}

PyObject* new_point(double x, double y, double z) {
    Ref cls(mod_attr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    Ref a(PyFloat_FromDouble(x)), b(PyFloat_FromDouble(y)), c(PyFloat_FromDouble(z));
    if (!a || !b || !c) return nullptr;
    return PyObject_CallFunctionObjArgs(cls.get(), a.get(), b.get(), c.get(), nullptr);
}

// float(obj.<attr>) of a point: 0, or -1.
int coord(PyObject* p, const char* attr, double* out) {
    Ref v(PyObject_GetAttrString(p, attr));
    Ref f(v ? PyNumber_Float(v.get()) : nullptr);
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

int xyz(PyObject* p, double* x, double* y, double* z) {
    if (coord(p, "x", x) < 0 || coord(p, "y", y) < 0 || coord(p, "z", z) < 0) return -1;
    return 0;
}

// `float(obj.<name>())` as native code calls it: 0, or -1.
int float_call(PyObject* obj, const char* name, double* out) {
    Ref v(ncall(obj, name, {}));
    Ref f(v ? PyNumber_Float(v.get()) : nullptr);
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// Positional-or-keyword arguments `names` into `out` (pre-filled with the
// defaults; nullptr = required). 0, or -1 (TypeError).
int bind(const char* fn, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
         const char* const* names, int n, PyObject** out) {
    if (nargs > n) {
        PyErr_Format(PyExc_TypeError, "%s() takes at most %d positional arguments (%zd given)",
                     fn, n, nargs);
        return -1;
    }
    for (Py_ssize_t i = 0; i < nargs; ++i) out[i] = args[i];
    const Py_ssize_t nkw = kwnames ? PyTuple_GET_SIZE(kwnames) : 0;
    for (Py_ssize_t k = 0; k < nkw; ++k) {
        const char* key = PyUnicode_AsUTF8(PyTuple_GET_ITEM(kwnames, k));
        if (key == nullptr) return -1;
        int slot = -1;
        for (int j = 0; j < n; ++j)
            if (std::strcmp(key, names[j]) == 0) slot = j;
        if (slot < 0 || slot < nargs) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected or repeated argument '%s'", fn,
                         key);
            return -1;
        }
        out[slot] = args[nargs + k];
    }
    for (int j = 0; j < n; ++j)
        if (out[j] == nullptr) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%s'", fn, names[j]);
            return -1;
        }
    return 0;
}

// ── death_cascade ──────────────────────────────────────────────────────────

// roll_duration(ship, rand): a set lifetime (<= 1e6) is honoured, else
// `float(rand(100)) / 10.0 + THROES_MIN`; a GetLifeTime that raises an
// Exception reads as unset.
int roll_duration(PyObject* ship, const Rand& rand, double* out) {
    double life;
    if (float_call(ship, "GetLifeTime", &life) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) return -1;
        PyErr_Clear();
        life = kLifetimeUnset * 10.0;
    }
    if (life > kLifetimeUnset) {
        double k;
        if (draw(rand, 100, &k) < 0) return -1;
        *out = k / 10.0 + kThroesMin;
        return 0;
    }
    *out = life;
    return 0;
}

// plan(duration, rand): the blast offsets, BC's spacing, capped.
int plan(double duration, const Rand& rand, std::vector<double>* times) {
    double t = 0.0;
    while (t < duration && times->size() < kMaxBlasts) {
        times->push_back(t);
        double k;
        if (draw(rand, kBlastSpacingSteps, &k) < 0) return -1;
        t += k * kBlastSpacingUnit;
    }
    return 0;
}

// roll_blast_scale(rand): the tier by `rand(1000) / 1000.0` against the
// cumulative chances of death_cascade.BLAST_SIZE_TIERS (the dial's table,
// read at use), then uniform in it by `rand(1001) / 1000.0`.
int roll_blast_scale(const Rand& rand, double* out) {
    double k;
    if (draw(rand, 1000, &k) < 0) return -1;
    const double pick = k / 1000.0;
    Ref tiers(mod_attr("engine.appc.death_cascade", "BLAST_SIZE_TIERS"));
    Ref seq(tiers ? PySequence_Fast(tiers.get(), "BLAST_SIZE_TIERS") : nullptr);
    if (!seq) return -1;
    double acc = 0.0, lo = 0.0, hi = 0.0;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.get()); ++i) {
        PyObject* row = PySequence_Fast_GET_ITEM(seq.get(), i);
        double v[3];
        for (int j = 0; j < 3; ++j) {
            Ref item(PySequence_GetItem(row, j));
            v[j] = item ? PyFloat_AsDouble(item.get()) : -1.0;
            if (PyErr_Occurred()) return -1;
        }
        acc += v[0];
        lo = v[1];
        hi = v[2];
        if (pick < acc) break;
    }
    if (draw(rand, 1001, &k) < 0) return -1;
    *out = lo + (hi - lo) * (k / 1000.0);
    return 0;
}

// The cascade's presentation (SDK Effects callouts in the presentation
// scope): death_cascade.<fn>(*args), by name at each call.
int present(const char* fn, std::initializer_list<PyObject*> args) {
    Ref r(call_mod("engine.appc.death_cascade", fn, args));
    return r ? 0 : -1;
}

// ── visible_damage ─────────────────────────────────────────────────────────

// queue_world_hole(ship, pEmitPos, fRadius, fDamage): nothing for a None
// ship or point, or a point without float x / y / z (AttributeError /
// TypeError); else the world hole, both scaled by the hole scale.
int queue_world_hole(PyObject* ship, PyObject* p, PyObject* radius, PyObject* damage) {
    if (ship == Py_None || p == Py_None) return 0;
    double x, y, z;
    if (xyz(p, &x, &y, &z) < 0) {
        if (!PyErr_ExceptionMatches(PyExc_AttributeError) &&
            !PyErr_ExceptionMatches(PyExc_TypeError))
            return -1;
        PyErr_Clear();
        return 0;
    }
    Ref r(PyNumber_Float(radius));
    if (!r) return -1;
    Ref d(PyNumber_Float(damage));
    if (!d) return -1;
    damage_queues::vd_queue(1, ship, x, y, z, PyFloat_AS_DOUBLE(r.get()) * g_hole_scale,
                            PyFloat_AS_DOUBLE(d.get()) * g_hole_scale);
    return 0;
}

// queue_body_volume(ship, x, y, z, influRad, strength): float() each.
int queue_body_volume(PyObject* ship, PyObject* const* v) {
    if (ship == Py_None) return 0;
    double d[5];
    for (int i = 0; i < 5; ++i) {
        Ref f(PyNumber_Float(v[i]));
        if (!f) return -1;
        d[i] = PyFloat_AS_DOUBLE(f.get());
    }
    damage_queues::vd_queue(0, ship, d[0], d[1], d[2], d[3], d[4]);
    return 0;
}

PyObject* ship_class() {
    static PyObject* cls = nullptr;  // a strong reference, made once
    if (cls == nullptr) cls = mod_attr("engine.appc.ships", "ShipClass");
    return cls;
}

// DamageableObject.AddDamage's body (the hole scale as set).
int add_damage(PyObject* self, PyObject* p, PyObject* radius, PyObject* damage) {
    if (queue_world_hole(self, p, radius, damage) < 0) return -1;
    PyObject* cls = ship_class();
    if (cls == nullptr) return -1;
    const int ship = PyObject_IsInstance(self, cls);
    if (ship <= 0) return ship;
    for (const char* ax : {"x", "y", "z"}) {
        const int has = has_attr(p, ax);
        if (has <= 0) return has;
    }
    Ref dmg(PyNumber_Float(damage));
    if (!dmg) return -1;
    Ref rad(PyNumber_Float(radius));
    if (!rad) return -1;
    Ref kw(Py_BuildValue("{s:O,s:O,s:O}", "source", Py_None, "splash_radius", rad.get(),
                         "bypass_shields", Py_True));
    if (!kw) return -1;
    Ref r(call_mod("engine.appc.combat", "apply_hit", {self, dmg.get(), p}, kw.get()));
    return r ? 0 : -1;
}

// The cascade's damaging blast: AddDamage with the hole scale `m` (the
// recorder's seam in its place when set).
int blast_add_damage(PyObject* ship, PyObject* p, double radius, double m) {
    Ref r(PyFloat_FromDouble(radius)), s(PyFloat_FromDouble(kDamageStrength));
    if (!r || !s) return -1;
    const double prev = g_hole_scale;
    g_hole_scale = m;
    PyObject* out = nullptr;
    int rc = spy("AddDamage", {ship, p, r.get(), s.get()}, &out);
    Py_XDECREF(out);
    if (rc == 0) {
        // The ship's AddDamage as native code calls it (the C method; a
        // double's by attribute).
        Ref done(ncall(ship, "AddDamage", {p, r.get(), s.get()}));
        rc = done ? 0 : -1;
    }
    g_hole_scale = prev;
    return rc < 0 ? -1 : 0;
}

// _fire_blast's body: 0, or -1 (the caller swallows an Exception).
int fire_blast_body(PyObject* ship, bool sound_ok, const Rand& rand) {
    double k;
    if (draw(rand, 10, &k) < 0) return -1;
    const bool damaging = k < static_cast<double>(kDamageChanceIn10);
    Ref point;
    if (damaging) {
        point.reset(ncall(ship, "GetRandomPointOnModel", {}));
    } else {
        presrng::Scope p;
        point.reset(ncall(ship, "GetRandomPointOnModel", {}));
    }
    if (!point) return -1;
    double radius;
    if (float_call(ship, "GetRadius", &radius) < 0) return -1;
    Rand pres;
    pres.presentation = true;
    double m;
    if (roll_blast_scale(damaging ? rand : pres, &m) < 0) return -1;
    if (damaging && blast_add_damage(ship, point.get(), radius * kDamageRadiusFraction, m) < 0)
        return -1;
    Ref size(PyFloat_FromDouble(radius * kBlastSizeFraction * m));
    if (!size) return -1;
    if (present("_debris_explosion", {ship, point.get(), size.get()}) < 0) return -1;
    if (present("_light", {ship, size.get()}) < 0) return -1;
    if (sound_ok && present("_death_sound", {ship}) < 0) return -1;
    return 0;
}

// The final barrage's frame (the deleted Python _fire_final's locals), so
// they live through the swallow's log and are released in that frame's
// slot order: radius, App, Effects, pSet, root, point, then the actions
// list (last to first), then `action` (the loop variable's last value).
struct FinalFrame {
    Ref radius, app, effects, pset, root, point, action;
    std::vector<PyObject*> actions;  // owned

    FinalFrame() = default;
    FinalFrame(const FinalFrame&) = delete;
    FinalFrame& operator=(const FinalFrame&) = delete;
    ~FinalFrame() { clear(); }

    void clear() {
        radius.reset(nullptr);
        app.reset(nullptr);
        effects.reset(nullptr);
        pset.reset(nullptr);
        root.reset(nullptr);
        point.reset(nullptr);
        while (!actions.empty()) {
            PyObject* a = actions.back();
            actions.pop_back();
            Py_DECREF(a);
        }
        action.reset(nullptr);
    }
};

// `<module>.<fn>(*args)`: NEW, or nullptr.
PyObject* call_attr(PyObject* module, const char* fn, std::initializer_list<PyObject*> args) {
    Ref f(PyObject_GetAttrString(module, fn));
    if (!f) return nullptr;
    return PyObject_Vectorcall(f.get(), const_cast<PyObject**>(args.begin()), args.size(),
                               nullptr);
}

// _fire_final's body (death_cascade.py, deleted; Ruling OVR-1 slice 4d),
// statement for statement: 0, or -1 (the caller swallows an Exception).
int fire_final_body(PyObject* ship, FinalFrame& f) {
    // Room for every action first (sparks + at most 4 explosions), so no
    // push_back below can throw with a new action not yet held.
    f.actions.reserve(5);
    {
        Ref r(ncall(ship, "GetRadius", {}));
        if (!r) return -1;
        f.radius.reset(PyNumber_Float(r.get()));
        if (!f.radius) return -1;
    }
    f.app.reset(PyImport_ImportModule("App"));
    if (!f.app) return -1;
    f.effects.reset(PyImport_ImportModule("Effects"));
    if (!f.effects) return -1;
    f.pset.reset(ncall(ship, "GetContainingSet", {}));
    if (!f.pset) return -1;
    f.root.reset(f.pset.get() != Py_None ? ncall(f.pset.get(), "GetEffectRoot", {})
                                         : Py_NewRef(Py_None));
    if (!f.root) return -1;
    long count = 2;
    {
        Ref level(call_attr(f.app.get(), "EffectController_GetEffectLevel", {}));
        if (!level) return -1;
        Ref ec(PyObject_GetAttrString(f.app.get(), "EffectController"));
        if (!ec) return -1;
        Ref medium(PyObject_GetAttrString(ec.get(), "MEDIUM"));
        if (!medium) return -1;
        const int ge = PyObject_RichCompareBool(level.get(), medium.get(), Py_GE);
        if (ge < 0) return -1;
        if (ge) count = 4;
    }
    // The points and the SDK builders draw in the scope; the actions play
    // outside it, so nothing Play() dispatches inline draws from P.
    {
        presrng::Scope p;
        f.point.reset(ncall(ship, "GetRandomPointOnModel", {}));
        if (!f.point) return -1;
        Ref one(PyFloat_FromDouble(1.0)), zero(PyLong_FromLong(0));
        if (!one || !zero) return -1;
        PyObject* sparks = call_attr(f.effects.get(), "CreateDebrisSparks",
                                     {one.get(), f.point.get(), zero.get(), f.root.get()});
        if (sparks == nullptr) return -1;
        f.actions.push_back(sparks);
        Ref life(PyFloat_FromDouble(kBlastLife)), flag(PyLong_FromLong(1));
        if (!life || !flag) return -1;
        for (long i = 0; i < count; ++i) {
            // The builder is read, then the point (Python's argument order).
            Ref build(PyObject_GetAttrString(f.effects.get(), "CreateDebrisExplosion"));
            if (!build) return -1;
            Ref at(ncall(ship, "GetRandomPointOnModel", {}));
            if (!at) return -1;
            PyObject* const a[5] = {f.radius.get(), life.get(), at.get(), flag.get(),
                                    f.root.get()};
            PyObject* blast = PyObject_Vectorcall(build.get(), a, 5, nullptr);
            if (blast == nullptr) return -1;
            f.actions.push_back(blast);
        }
    }
    // The finale's explosions get the full puff count (_tune, by name).
    Ref puffs(PyLong_FromLong(kPuffsMax));
    if (!puffs) return -1;
    for (std::size_t i = 1; i < f.actions.size(); ++i) {
        f.action.reset(Py_NewRef(f.actions[i]));
        if (present("_tune", {f.action.get(), puffs.get()}) < 0) return -1;
    }
    for (std::size_t i = 0; i < f.actions.size(); ++i) {
        f.action.reset(Py_NewRef(f.actions[i]));
        Ref r(ncall(f.action.get(), "Play", {}));
        if (!r) return -1;
    }
    if (present("_light", {ship, f.radius.get()}) < 0) return -1;
    return present("_death_sound", {ship});
}

// The final observer (TEST ONLY; a strong reference, or nullptr).
PyObject* g_final_observer = nullptr;

// ── ship_death ─────────────────────────────────────────────────────────────

}  // namespace

// ship_death._out_of_action (death_native.h): exported for the shuttle
// service's _step (T19b S7d), outside the anonymous namespace.
int out_of_action(PyObject* ship) {
    if (ship == Py_None) return 0;
    for (const char* state : {"IsDying", "IsDead"}) {
        if (!implements(ship, state)) continue;
        const int s = truthy_call(ship, state);
        if (s != 0) return s;
    }
    return 0;
}

namespace {

// _broadcast_exploding: ET_OBJECT_EXPLODING (source = destination = ship),
// the killer's id as the firing player (App.NULL_ID for none). Raise-safe.
int broadcast_exploding(PyObject* ship, PyObject* killer) {
    auto body = [&]() -> int {
        Ref app(PyImport_ImportModule("App"));
        if (!app) return -1;
        Ref evt(PyObject_CallMethod(app.get(), "ObjectExplodingEvent_Create", nullptr));
        if (!evt) return -1;
        Ref et(PyObject_GetAttrString(app.get(), "ET_OBJECT_EXPLODING"));
        if (!et) return -1;
        for (auto [name, v] : {std::pair<const char*, PyObject*>{"SetEventType", et.get()},
                               {"SetSource", ship},
                               {"SetDestination", ship}}) {
            Ref r(PyObject_CallMethod(evt.get(), name, "O", v));
            if (!r) return -1;
        }
        Ref id(killer != Py_None ? dauntless::host::object_ids::obj_id(killer)
                                 : PyObject_GetAttrString(app.get(), "NULL_ID"));
        if (!id) return -1;
        Ref r(PyObject_CallMethod(evt.get(), "SetFiringPlayerID", "O", id.get()));
        if (!r) return -1;
        Ref em(PyObject_GetAttrString(app.get(), "g_kEventManager"));
        if (!em) return -1;
        Ref a(event_bus::post(em.get(), evt.get()));
        return a ? 0 : -1;
    };
    return body() == 0 ? 0 : swallow("broadcast ET_OBJECT_EXPLODING");
}

// _broadcast_destroyed: ET_OBJECT_DESTROYED (source = destination = ship).
// Raise-safe.
int broadcast_destroyed(PyObject* ship) {
    auto body = [&]() -> int {
        Ref app(PyImport_ImportModule("App"));
        if (!app) return -1;
        Ref evt(PyObject_CallMethod(app.get(), "TGEvent_Create", nullptr));
        if (!evt) return -1;
        Ref et(PyObject_GetAttrString(app.get(), "ET_OBJECT_DESTROYED"));
        if (!et) return -1;
        for (auto [name, v] : {std::pair<const char*, PyObject*>{"SetEventType", et.get()},
                               {"SetSource", ship},
                               {"SetDestination", ship}}) {
            Ref r(PyObject_CallMethod(evt.get(), name, "O", v));
            if (!r) return -1;
        }
        Ref em(PyObject_GetAttrString(app.get(), "g_kEventManager"));
        if (!em) return -1;
        Ref a(event_bus::post(em.get(), evt.get()));
        return a ? 0 : -1;
    };
    return body() == 0 ? 0 : swallow("broadcast ET_OBJECT_DESTROYED");
}

// _remove: the locks, the set removal by name (only when the entry is this
// ship: a rebuilt namesake survives; its own swallow), then the delete
// broadcast: objects.broadcast_object_deleted's C body, called directly
// (objects_native.h broadcast_deleted; checkpoint A sweep A8a: a patch of
// the module attribute reaches Python callers only), a C++ exception in it
// the binding's error (OD-9).
int remove(PyObject* ship) {
    if (death_walk::clear_ship_locks(ship) < 0) return -1;
    auto body = [&]() -> int {
        const int has_set = has_attr(ship, "GetContainingSet");
        if (has_set < 0) return -1;
        Ref pset(has_set ? ncall(ship, "GetContainingSet", {}) : Py_NewRef(Py_None));
        if (!pset) return -1;
        if (pset.get() == Py_None) return 0;
        const int has_name = has_attr(ship, "GetName");
        if (has_name <= 0) return has_name;
        Ref name(ncall(ship, "GetName", {}));
        if (!name) return -1;
        const int has_get = has_attr(pset.get(), "GetObject");
        if (has_get < 0) return -1;
        if (has_get) {
            Ref o(ncall(pset.get(), "GetObject", {name.get()}));
            if (!o) return -1;
            if (o.get() != ship) return 0;
        }
        Ref r(ncall(pset.get(), "RemoveObjectFromSet", {name.get()}));
        return r ? 0 : -1;
    };
    if (body() < 0 && swallow("remove dead ship from set") < 0) return -1;
    return cxx_errors::call_direct([&] { return objects::broadcast_deleted(ship); });
}

// ── splash_damage ──────────────────────────────────────────────────────────

int is_rock(PyObject* obj) { return rocks::is_rock(obj) ? 1 : 0; }

// `world_radius(obj) if hasattr(obj, "GetRadius") else 0.0`.
int drawn_radius(PyObject* obj, double* out) {
    const int has = has_attr(obj, "GetRadius");
    if (has < 0) return -1;
    if (!has) {
        *out = 0.0;
        return 0;
    }
    Ref r(call_mod("engine.appc.collisions", "world_radius", {obj}));
    Ref f(r ? PyNumber_Float(r.get()) : nullptr);
    if (!f) return -1;
    *out = PyFloat_AS_DOUBLE(f.get());
    return 0;
}

// _impact_point(target, centre, ship_instances): (point, normal) on the
// target's hull, traced from the blast centre toward the target centre
// (combat._resolve_hit_point, by name); the target's centre and no normal
// when the two coincide. NEW, or nullptr.
PyObject* impact_point(PyObject* target, PyObject* centre, PyObject* ship_instances) {
    Ref loc(ncall(target, "GetWorldLocation", {}));
    if (!loc) return nullptr;
    double lx, ly, lz, cx, cy, cz;
    if (xyz(loc.get(), &lx, &ly, &lz) < 0 || xyz(centre, &cx, &cy, &cz) < 0) return nullptr;
    const double dx = lx - cx, dy = ly - cy, dz = lz - cz;
    // `** 0.5` through py_pow (libm pow, CPython's float_pow): clang folds
    // std::pow(x, 0.5) into a sqrt, an ulp off for some x (T20 slice 20-Xa
    // fix round 1; Ruling CPA-67).
    const double dist = dauntless::combat::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
    double r_tgt;
    if (drawn_radius(target, &r_tgt) < 0) return nullptr;
    if (dist <= 1e-6) {
        Ref p(new_point(lx, ly, lz));
        return p ? PyTuple_Pack(2, p.get(), Py_None) : nullptr;
    }
    const double inv = 1.0 / dist;
    const double ux = dx * inv, uy = dy * inv, uz = dz * inv;
    Ref direction(new_point(ux, uy, uz));
    Ref origin(new_point(cx, cy, cz));
    Ref fallback(new_point(lx - ux * r_tgt, ly - uy * r_tgt, lz - uz * r_tgt));
    Ref reach(PyFloat_FromDouble(dist + r_tgt));
    if (!direction || !origin || !fallback || !reach) return nullptr;
    return call_mod("engine.appc.combat", "_resolve_hit_point",
                    {ship_instances, target, origin.get(), direction.get(), reach.get(),
                     fallback.get()});
}

// float(obj.<name>()) when it has the attribute, else 0.0.
int splash_value(PyObject* obj, const char* name, double* out) {
    const int has = has_attr(obj, name);
    if (has < 0) return -1;
    *out = 0.0;
    return has ? float_call(obj, name, out) : 0;
}

// splash_damage.apply(ship, ship_instances): the ship's authored splash to
// every other non-rock ship within its radius, in the target's frame, the
// linear falloff, shields bypassed; each hit's Exception swallowed.
int splash_apply(PyObject* ship, PyObject* ship_instances) {
    if (ship == Py_None) return 0;
    int rock = is_rock(ship);
    if (rock != 0) return rock < 0 ? -1 : 0;  // a rock's death splashes nothing
    double amount, radius;
    if (splash_value(ship, "GetSplashDamage", &amount) < 0 ||
        splash_value(ship, "GetSplashDamageRadius", &radius) < 0)
        return -1;
    if (amount <= 0.0 || radius <= 0.0) return 0;
    Ref centre_set(call_mod("engine.systems.frames", "containing_set", {ship}));
    if (!centre_set) return -1;
    Ref c(ncall(ship, "GetWorldLocation", {}));
    if (!c) return -1;
    double cx, cy, cz;
    if (xyz(c.get(), &cx, &cy, &cz) < 0) return -1;
    Ref it(call_mod("engine.appc.ship_iter", "iter_ships", {}));
    Ref ships(it ? PySequence_List(it.get()) : nullptr);
    if (!ships) return -1;
    Ref radius_o(PyFloat_FromDouble(radius));
    if (!radius_o) return -1;
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(ships.get()); ++i) {
        PyObject* target = PyList_GET_ITEM(ships.get(), i);
        if (target == ship) continue;
        rock = is_rock(target);
        if (rock != 0) {
            if (rock < 0) return -1;
            continue;  // no death splash lands on a rock
        }
        Ref tgt_set(call_mod("engine.systems.frames", "containing_set", {target}));
        if (!tgt_set) return -1;
        Ref off(call_mod("engine.systems.frames", "offset_between",
                         {tgt_set.get(), centre_set.get()}));
        if (!off) return -1;
        if (off.get() == Py_None) continue;  // another frame: never reached
        double o[3];
        for (int j = 0; j < 3; ++j) {
            Ref item(PySequence_GetItem(off.get(), j));
            if (!item) return -1;
            o[j] = PyFloat_AsDouble(item.get());
            if (PyErr_Occurred()) return -1;
        }
        Ref centre(new_point(cx + o[0], cy + o[1], cz + o[2]));
        if (!centre) return -1;
        double px, py, pz, lx, ly, lz;
        if (xyz(centre.get(), &px, &py, &pz) < 0) return -1;
        Ref loc(ncall(target, "GetWorldLocation", {}));
        if (!loc || xyz(loc.get(), &lx, &ly, &lz) < 0) return -1;
        const double dx = px - lx, dy = py - ly, dz = pz - lz;
        // `** 0.5` through py_pow (libm pow, CPython's float_pow): clang folds
        // std::pow(x, 0.5) into a sqrt, an ulp off for some x (T20 slice 20-Xa
        // fix round 1; Ruling CPA-67).
        const double d = dauntless::combat::py_pow(dx * dx + dy * dy + dz * dz, 0.5);
        double r_tgt;
        if (drawn_radius(target, &r_tgt) < 0) return -1;
        const double w = dauntless::combat::splash_falloff(r_tgt, radius, d);
        if (w <= 0.0) continue;
        Ref pn(impact_point(target, centre.get(), ship_instances));
        if (!pn) return -1;
        Ref hit_amount(PyFloat_FromDouble(amount * w));
        if (!hit_amount) return -1;
        Ref kw(Py_BuildValue("{s:O,s:O,s:O,s:s,s:O,s:O}", "source", ship, "normal",
                             PyTuple_GET_ITEM(pn.get(), 1), "ship_instances", ship_instances,
                             "weapon_type", "torpedo", "splash_radius", radius_o.get(),
                             "bypass_shields", Py_True));
        if (!kw) return -1;
        Ref r(call_mod("engine.appc.combat", "apply_hit",
                       {target, hit_amount.get(), PyTuple_GET_ITEM(pn.get(), 0)}, kw.get()));
        if (!r && swallow("splash damage apply_hit") < 0) return -1;
    }
    return 0;
}

// ── the bindings ───────────────────────────────────────────────────────────

Rand rand_of(PyObject* fn) {
    Rand r;
    r.fn = fn;
    return r;
}

PyObject* py_roll_duration(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    if (entry_first("death_roll_duration") < 0) return nullptr;
    static const char* const kN[] = {"ship", "rand"};
    PyObject* a[2] = {nullptr, Py_None};
    if (bind("roll_duration", args, nargs, kwnames, kN, 2, a) < 0) return nullptr;
    double d;
    if (roll_duration(a[0], rand_of(a[1]), &d) < 0) return nullptr;
    return PyFloat_FromDouble(d);
}

PyObject* times_list(const std::vector<double>& times) {
    Ref out(PyList_New(static_cast<Py_ssize_t>(times.size())));
    if (!out) return nullptr;
    for (std::size_t i = 0; i < times.size(); ++i) {
        PyObject* f = PyFloat_FromDouble(times[i]);
        if (f == nullptr) return nullptr;
        PyList_SET_ITEM(out.get(), static_cast<Py_ssize_t>(i), f);
    }
    return out.release();
}

PyObject* py_plan(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (entry_first("death_plan") < 0) return nullptr;
    static const char* const kN[] = {"duration", "rand"};
    PyObject* a[2] = {nullptr, Py_None};
    if (bind("plan", args, nargs, kwnames, kN, 2, a) < 0) return nullptr;
    Ref d(PyNumber_Float(a[0]));
    if (!d) return nullptr;
    std::vector<double> times;
    if (plan(PyFloat_AS_DOUBLE(d.get()), rand_of(a[1]), &times) < 0) return nullptr;
    return times_list(times);
}

PyObject* py_begin_plan(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (entry_first("death_begin_plan") < 0) return nullptr;
    static const char* const kN[] = {"ship", "duration", "rand"};
    PyObject* a[3] = {nullptr, nullptr, Py_None};
    if (bind("begin", args, nargs, kwnames, kN, 3, a) < 0) return nullptr;
    PyObject* pa[2] = {a[1], a[2]};
    return py_plan(nullptr, pa, 2, nullptr);
}

PyObject* py_roll_blast_scale(PyObject*, PyObject* rand) {
    if (entry_first("death_roll_blast_scale") < 0) return nullptr;
    double m;
    if (roll_blast_scale(rand_of(rand), &m) < 0) return nullptr;
    return PyFloat_FromDouble(m);
}

PyObject* py_fire_blast(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (entry_first("death_fire_blast") < 0) return nullptr;
    static const char* const kN[] = {"ship", "sound_ok", "rand"};
    PyObject* a[3] = {nullptr, nullptr, Py_None};
    if (bind("_fire_blast", args, nargs, kwnames, kN, 3, a) < 0) return nullptr;
    const int sound = PyObject_IsTrue(a[1]);
    if (sound < 0) return nullptr;
    if (fire_blast(a[0], sound != 0, a[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_fire_final(PyObject*, PyObject* ship) {
    if (entry_first("death_fire_final") < 0) return nullptr;
    if (fire_final(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_set_final_observer(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "death_set_final_observer(fn_or_None=None)");
        return nullptr;
    }
    PyObject* fn = nargs == 1 ? args[0] : Py_None;
    Py_XSETREF(g_final_observer, fn == Py_None ? nullptr : Py_NewRef(fn));
    Py_RETURN_NONE;
}

PyObject* py_ship_begin(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (entry_first("death_ship_begin") < 0) return nullptr;
    static const char* const kN[] = {"ship", "killer"};
    PyObject* a[2] = {nullptr, Py_None};
    if (bind("begin", args, nargs, kwnames, kN, 2, a) < 0) return nullptr;
    if (ship_begin(a[0], a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_deliver_splash(PyObject*, PyObject* ship) {
    if (entry_first("death_deliver_splash") < 0) return nullptr;
    if (deliver_splash(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_splash_apply(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    if (entry_first("death_splash_apply") < 0) return nullptr;
    static const char* const kN[] = {"ship", "ship_instances"};
    PyObject* a[2] = {nullptr, Py_None};
    if (bind("apply", args, nargs, kwnames, kN, 2, a) < 0) return nullptr;
    // `except Exception: log_swallowed(...)` is per hit; the rest raises.
    if (splash_apply(a[0], a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_impact_point(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "_impact_point(target, centre, ship_instances)");
        return nullptr;
    }
    return impact_point(args[0], args[1], args[2]);
}

PyObject* py_splash_weight(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                           PyObject* kwnames) {
    static const char* const kN[] = {"r_sub", "r_hit", "d"};
    PyObject* a[3] = {nullptr, nullptr, nullptr};
    if (bind("death_splash_weight", args, nargs, kwnames, kN, 3, a) < 0) return nullptr;
    double v[3];
    for (int i = 0; i < 3; ++i) {
        v[i] = PyFloat_AsDouble(a[i]);
        if (v[i] == -1.0 && PyErr_Occurred()) return nullptr;
    }
    return PyFloat_FromDouble(dauntless::combat::splash_falloff(v[0], v[1], v[2]));
}

PyObject* py_out_of_action(PyObject*, PyObject* ship) {
    const int o = out_of_action(ship);
    return o < 0 ? nullptr : PyBool_FromLong(o);
}

PyObject* py_broadcast_exploding(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames) {
    if (entry_first("death_broadcast_exploding") < 0) return nullptr;
    static const char* const kN[] = {"ship", "killer"};
    PyObject* a[2] = {nullptr, Py_None};
    if (bind("_broadcast_exploding", args, nargs, kwnames, kN, 2, a) < 0) return nullptr;
    if (broadcast_exploding(a[0], a[1]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_broadcast_destroyed(PyObject*, PyObject* ship) {
    if (entry_first("death_broadcast_destroyed") < 0) return nullptr;
    if (broadcast_destroyed(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_remove(PyObject*, PyObject* ship) {
    if (entry_first("death_remove") < 0) return nullptr;
    if (remove(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_retire(PyObject*, PyObject* ship) {
    if (retire(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_queue_world_hole(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames) {
    if (entry_first("death_queue_world_hole") < 0) return nullptr;
    static const char* const kN[] = {"ship", "pEmitPos", "fRadius", "fDamage"};
    Ref zero(PyFloat_FromDouble(0.0));
    if (!zero) return nullptr;
    PyObject* a[4] = {nullptr, nullptr, nullptr, zero.get()};
    if (bind("queue_world_hole", args, nargs, kwnames, kN, 4, a) < 0) return nullptr;
    if (queue_world_hole(a[0], a[1], a[2], a[3]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* py_queue_body_volume(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                               PyObject* kwnames) {
    if (entry_first("death_queue_body_volume") < 0) return nullptr;
    static const char* const kN[] = {"ship", "x", "y", "z", "influRad", "strength"};
    Ref zero(PyFloat_FromDouble(0.0));
    if (!zero) return nullptr;
    PyObject* a[6] = {nullptr, nullptr, nullptr, nullptr, nullptr, zero.get()};
    if (bind("queue_body_volume", args, nargs, kwnames, kN, 6, a) < 0) return nullptr;
    if (queue_body_volume(a[0], a + 1) < 0) return nullptr;
    Py_RETURN_NONE;
}

// queue_body_scuff(ship, x, y, z, radius_gu, tangent_body=(1, 0, 0),
// intensity=1.0, dent=0.0): float() each (the tangent as given: one not of
// length 3 fails at advance's unpack).
PyObject* py_queue_body_scuff(PyObject*, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames) {
    if (entry_first("death_queue_body_scuff") < 0) return nullptr;
    static const char* const kN[] = {"ship", "x", "y", "z", "radius_gu", "tangent_body",
                                     "intensity", "dent"};
    Ref one(PyFloat_FromDouble(1.0)), zero(PyFloat_FromDouble(0.0));
    Ref tangent(Py_BuildValue("(ddd)", 1.0, 0.0, 0.0));
    if (!one || !zero || !tangent) return nullptr;
    PyObject* a[8] = {nullptr, nullptr, nullptr, nullptr, nullptr, tangent.get(), one.get(),
                      zero.get()};
    if (bind("queue_body_scuff", args, nargs, kwnames, kN, 8, a) < 0) return nullptr;
    if (a[0] == Py_None) Py_RETURN_NONE;
    double v[4];
    for (int i = 0; i < 4; ++i) {
        Ref f(PyNumber_Float(a[1 + i]));
        if (!f) return nullptr;
        v[i] = PyFloat_AS_DOUBLE(f.get());
    }
    Ref inten(PyNumber_Float(a[6]));
    if (!inten) return nullptr;
    Ref seq(PySequence_Fast(a[5], "tangent_body"));
    if (!seq) return nullptr;
    std::vector<double> t;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.get()); ++i) {
        Ref f(PyNumber_Float(PySequence_Fast_GET_ITEM(seq.get(), i)));
        if (!f) return nullptr;
        t.push_back(PyFloat_AS_DOUBLE(f.get()));
    }
    Ref dent(PyNumber_Float(a[7]));
    if (!dent) return nullptr;
    damage_queues::vd_queue_scuff(a[0], v[0], v[1], v[2], v[3], PyFloat_AS_DOUBLE(inten.get()),
                                  std::move(t), PyFloat_AS_DOUBLE(dent.get()));
    Py_RETURN_NONE;
}

// death_hole_scale(m=None): the hole scale (None leaves it), the previous
// value returned: `visible_damage.hole_scale`'s state, for a test.
PyObject* py_hole_scale(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // A write of visible_damage's hole scale (A10 fix round 1, concern 4).
    if (entry_first("death_hole_scale") < 0) return nullptr;
    const double prev = g_hole_scale;
    if (nargs > 1) {
        PyErr_SetString(PyExc_TypeError, "death_hole_scale(m=None)");
        return nullptr;
    }
    if (nargs == 1 && args[0] != Py_None) {
        const double m = PyFloat_AsDouble(args[0]);
        if (m == -1.0 && PyErr_Occurred()) return nullptr;
        g_hole_scale = m;
    }
    return PyFloat_FromDouble(prev);
}

PyMethodDef kThroesDefs[] = {
    {"death_roll_duration", cxx_errors::meth<&py_roll_duration>(), METH_FASTCALL | METH_KEYWORDS,
     "death_cascade.roll_duration(ship, rand=None)."},
    {"death_plan", cxx_errors::meth<&py_plan>(), METH_FASTCALL | METH_KEYWORDS,
     "death_cascade.plan(duration, rand=None): the blast offsets."},
    {"death_begin_plan", cxx_errors::meth<&py_begin_plan>(), METH_FASTCALL | METH_KEYWORDS,
     "death_cascade.begin(ship, duration, rand=None): plan(float(duration), rand)."},
    {"death_roll_blast_scale", cxx_errors::meth<&py_roll_blast_scale>(), METH_O,
     "death_cascade.roll_blast_scale(rand)."},
    {"death_fire_blast", cxx_errors::meth<&py_fire_blast>(), METH_FASTCALL | METH_KEYWORDS,
     "death_cascade._fire_blast(ship, sound_ok, rand=None): one blast (raise-safe)."},
    {"death_fire_final", cxx_errors::meth<&py_fire_final>(), METH_O,
     "death_cascade._fire_final(ship): the final barrage (raise-safe)."},
    {"death_set_final_observer", cxx_errors::meth<&py_set_final_observer>(), METH_FASTCALL,
     "TEST ONLY: every final barrage becomes fn(ship, body); None or no argument "
     "clears it (death_native.h THE FINAL OBSERVER)."},
    {"death_ship_begin", cxx_errors::meth<&py_ship_begin>(), METH_FASTCALL | METH_KEYWORDS,
     "ship_death.begin(ship, killer=None)."},
    {"death_deliver_splash", cxx_errors::meth<&py_deliver_splash>(), METH_O, "ship_death.deliver_splash(ship)."},
    {"death_splash_apply", cxx_errors::meth<&py_splash_apply>(), METH_FASTCALL | METH_KEYWORDS,
     "splash_damage.apply(ship, ship_instances=None)."},
    {"death_impact_point", cxx_errors::meth<&py_impact_point>(), METH_FASTCALL,
     "splash_damage._impact_point(target, centre, ship_instances)."},
    {"death_splash_weight", cxx_errors::meth<&py_splash_weight>(), METH_FASTCALL | METH_KEYWORDS,
     "death_splash_weight(r_sub, r_hit, d): damage.h splash_falloff (the "
     "linear splash falloff; no engine Python name)."},
    {"death_out_of_action", cxx_errors::meth<&py_out_of_action>(), METH_O, "ship_death._out_of_action(ship)."},
    {"death_broadcast_exploding", cxx_errors::meth<&py_broadcast_exploding>(), METH_FASTCALL | METH_KEYWORDS,
     "ship_death._broadcast_exploding(ship, killer=None)."},
    {"death_broadcast_destroyed", cxx_errors::meth<&py_broadcast_destroyed>(), METH_O,
     "ship_death._broadcast_destroyed(ship)."},
    {"death_remove", cxx_errors::meth<&py_remove>(), METH_O, "ship_death._remove(ship)."},
    {"death_retire", cxx_errors::meth<&py_retire>(), METH_O, "ship_death.retire(ship)."},
    {"death_queue_world_hole", cxx_errors::meth<&py_queue_world_hole>(), METH_FASTCALL | METH_KEYWORDS,
     "visible_damage.queue_world_hole(ship, pEmitPos, fRadius, fDamage=0.0)."},
    {"death_queue_body_volume", cxx_errors::meth<&py_queue_body_volume>(), METH_FASTCALL | METH_KEYWORDS,
     "visible_damage.queue_body_volume(ship, x, y, z, influRad, strength=0.0)."},
    {"death_queue_body_scuff", cxx_errors::meth<&py_queue_body_scuff>(), METH_FASTCALL | METH_KEYWORDS,
     "visible_damage.queue_body_scuff(ship, x, y, z, radius_gu, tangent_body=(1, 0, 0), "
     "intensity=1.0, dent=0.0)."},
    {"death_hole_scale", cxx_errors::meth<&py_hole_scale>(), METH_FASTCALL,
     "death_hole_scale(m=None) -> the previous hole scale (visible_damage's)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int broadcast_exploding_entry(PyObject* ship, PyObject* killer) {
    return broadcast_exploding(ship, killer);
}

double lifetime_unset() { return kLifetimeUnset; }

int ship_begin(PyObject* ship, PyObject* killer) {
    if (ship == Py_None) return 0;
    const int out = out_of_action(ship);
    if (out != 0) return out < 0 ? -1 : 0;
    const int has = has_attr(ship, "SetDying");
    if (has < 0) return -1;
    if (has) {
        Ref r(ncall(ship, "SetDying", {Py_True}));
        if (!r) return -1;
    }
    // BC's window, honouring a set lifetime; the cascade planned against it
    // (the recorder's scripted plan in its place when it answers one).
    const Rand s1;
    double duration;
    PyObject* scripted = nullptr;
    int sp = spy("duration", {ship}, &scripted);
    if (sp < 0) return -1;
    if (sp == 1) {
        Ref held(scripted);
        duration = PyFloat_AsDouble(scripted);
        if (duration == -1.0 && PyErr_Occurred()) return -1;
    } else if (roll_duration(ship, s1, &duration) < 0) {
        return -1;
    }
    std::vector<double> times;
    Ref dur(PyFloat_FromDouble(duration));
    if (!dur) return -1;
    sp = spy("plan", {dur.get()}, &scripted);
    if (sp < 0) return -1;
    Ref held(scripted);
    if (sp == 1) {
        Ref seq(PySequence_Fast(scripted, "plan"));
        if (!seq) return -1;
        for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(seq.get()); ++i) {
            const double t = PyFloat_AsDouble(PySequence_Fast_GET_ITEM(seq.get(), i));
            if (t == -1.0 && PyErr_Occurred()) return -1;
            times.push_back(t);
        }
    } else if (plan(duration, s1, &times) < 0) {
        return -1;
    }
    if (death_walk::begin_entry(ship, duration, std::move(times), Py_None) < 0) return -1;
    // The mission's death script before the fireball, in the presentation
    // scope (ruling R1); raise-safe. A non-ship has none of its own.
    if (implements(ship, "RunDeathScript")) {
        Ref r;
        {
            presrng::Scope p;
            r.reset(ncall(ship, "RunDeathScript", {}));
        }
        if (!r && swallow("run death script from begin") < 0) return -1;
    }
    if (broadcast_exploding(ship, killer) < 0) return -1;
    // The splash, queued after the EXPLODING handlers ran (native damage
    // M2), delivered in the same flush when the death began in one.
    void* ptrs[1] = {Py_NewRef(ship)};
    effect_queue().append_objects(EffectKind::SPLASH, std::span<void* const>(ptrs, 1));
    return 0;
}

int fire_blast(PyObject* ship, bool sound_ok, PyObject* rand) {
    if (fire_blast_body(ship, sound_ok, rand_of(rand)) < 0 && swallow("death cascade blast") < 0)
        return -1;
    return 0;
}

namespace {

// The barrage, raise-safe: its frame lives through the swallow's log. A
// C++ exception in the body (the actions vector's std::bad_alloc) is its
// Python error (cxx_errors.h; OVR-1 fix round 1 F2), swallowed as any
// Exception the body raises.
int fire_final_raw(PyObject* ship) {
    FinalFrame f;
    int rc;
    try {
        cxx_errors::fault_point("death.fire_final");
        rc = fire_final_body(ship, f);
    } catch (...) {
        cxx_errors::set_from_current();
        rc = -1;
    }
    if (rc < 0) rc = swallow("death cascade final barrage");
    if (rc < 0) {
        PyObject *t, *v, *tb;
        PyErr_Fetch(&t, &v, &tb);
        f.clear();
        PyErr_Restore(t, v, tb);
    }
    return rc;
}

// The body as the observer's second argument: body(ship).
PyObject* py_final_body(PyObject*, PyObject* ship) {
    if (entry_first("fire_final_body") < 0) return nullptr;
    if (fire_final_raw(ship) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyMethodDef g_final_body_def = {"fire_final_body", cxx_errors::meth<&py_final_body>(), METH_O,
                                "death_cascade._fire_final's C body (the final observer's "
                                "second argument)."};

}  // namespace

int fire_final(PyObject* ship) {
    if (g_final_observer == nullptr) return fire_final_raw(ship);
    static PyObject* const body_fn = PyCFunction_New(&g_final_body_def, nullptr);
    if (body_fn == nullptr) return -1;
    Ref fn(Py_NewRef(g_final_observer));  // the call may clear the hook
    PyObject* const a[2] = {ship, body_fn};
    Ref r(PyObject_Vectorcall(fn.get(), a, 2, nullptr));
    return r ? 0 : -1;
}

int broadcast_destroyed_ship(PyObject* ship) { return broadcast_destroyed(ship); }
int remove_ship(PyObject* ship) { return remove(ship); }

namespace {

// THE MAIN-THREAD RULE, FIRST (AB-2; checkpoint A sweep A7-X9): 0 on
// the main thread; off it -1 with RuntimeError naming
// `method`, before anything is read or written (and before the fault
// point, so an off-main call never throws the seam's fault).
int main_first(const char* method) {
    const int main = store_offmain::on_main_thread();
    if (main < 0) return -1;
    if (main) return 0;
    PyErr_Format(PyExc_RuntimeError,
                 "death.%s: an object is retired on the main thread only "
                 "(the main thread); nothing was written",
                 method);
    return -1;
}

}  // namespace

// No C++ exception leaves it (cxx_errors.h; OVR-1 fix round 1 F2): its
// callers are raw C (the binding, the expiry, the rock countdown).
int retire(PyObject* ship) {
    if (ship == Py_None) return 0;
    if (main_first("retire") < 0) return -1;
    try {
        cxx_errors::fault_point("death.retire");
        return death_walk::mark_dead_ship(ship) < 0 || remove(ship) < 0 ? -1 : 0;
    } catch (...) {
        cxx_errors::set_from_current();
        return -1;
    }
}

namespace {

// THE EXPIRY's body (the deleted _expire's `try`): 0, or -1 with the error.
int expire_body(PyObject* obj) {
    const int has = has_attr(obj, "IsDead");
    if (has < 0) return -1;
    if (has) {
        const int dead = truthy_call(obj, "IsDead");
        if (dead != 0) return dead < 0 ? -1 : 0;
    }
    PyObject* out = nullptr;
    const int rc = spy("splash", {obj}, &out);
    Py_XDECREF(out);
    if (rc < 0) return -1;
    if (rc == 0 && splash_apply(obj, Py_None) < 0) return -1;
    return retire(obj);
}

}  // namespace

// A C++ exception in the body is its Python error (cxx_errors.h; OVR-1
// fix round 1 F2), swallowed as any Exception the body raises; so is the
// off-main refusal, which comes first (AB-2; checkpoint A sweep A7-X9).
int expire(PyObject* obj) {
    int rc;
    try {
        rc = main_first("expire");
        if (rc == 0) {
            cxx_errors::fault_point("death.expire");
            rc = expire_body(obj);
        }
    } catch (...) {
        cxx_errors::set_from_current();
        rc = -1;
    }
    return rc < 0 ? swallow("expire lifetime object") : 0;
}

int deliver_splash(PyObject* ship) {
    PyObject* out = nullptr;
    int rc = spy("splash", {ship}, &out);
    Py_XDECREF(out);
    if (rc == 0) rc = splash_apply(ship, Py_None);
    return rc < 0 ? swallow("apply death splash damage") : 0;
}

PyObject* add_damage_method(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames) {
    static const char* const kN[] = {"pEmitPos", "fRadius", "fDamage"};
    PyObject* a[3] = {nullptr, nullptr, nullptr};
    if (bind("AddDamage", args, nargs, kwnames, kN, 3, a) < 0) return nullptr;
    // Off the main thread the whole call is queued (defer_whole): the hole
    // and the hit land together at the drain, in order (Ruling CPA-17
    // OD-T1; the hit alone was deferred, the hole queued on the thread).
    const int main = store_offmain::on_main_thread();
    if (main < 0) return nullptr;
    if (!main) {
        // configure()'s error FIRST, before the point is read (float(p.x)
        // runs caller code; checkpoint A sweep A9a item 6). defer_whole
        // asks again: its other caller has nothing to read first.
        {
            Ref live(call_mod("engine.appc.native_combat", "_require_live", {}));
            if (!live) return nullptr;
        }
        // The point as it is NOW (A10 fix round 1, review m5): a fresh
        // TGPoint3 of its float x / y / z, so a caller that moves its point
        // before the drain moves neither the hole nor the hit. A point
        // without them is queued as given (the replay then does what the
        // main-thread call does with it).
        Ref point(Py_NewRef(a[0]));
        if (a[0] != Py_None) {
            double x, y, z;
            if (xyz(a[0], &x, &y, &z) == 0) {
                point.reset(new_point(x, y, z));
                if (!point) return nullptr;
            } else if (PyErr_ExceptionMatches(PyExc_AttributeError) ||
                       PyErr_ExceptionMatches(PyExc_TypeError)) {
                PyErr_Clear();
            } else {
                return nullptr;
            }
        }
        Ref arg(PyTuple_Pack(3, point.get(), a[1], a[2]));
        if (!arg || defer_whole(self, "_replay_add_damage", arg.get()) < 0) return nullptr;
        Py_RETURN_NONE;
    }
    if (add_damage(self, a[0], a[1], a[2]) < 0) return nullptr;
    Py_RETURN_NONE;
}

PyObject* add_object_damage_volume(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kwnames) {
    // THE MAIN-THREAD RULE, first (AB-2): the SDK's wreck scripts run on it.
    if (objects::main_only(self, "AddObjectDamageVolume") < 0) return nullptr;
    if (kwnames != nullptr && PyTuple_GET_SIZE(kwnames) > 0) {
        PyErr_SetString(PyExc_TypeError,
                        "DamageableObject.AddObjectDamageVolume() takes no keyword arguments");
        return nullptr;
    }
    if (nargs != 5) {
        PyErr_Format(PyExc_TypeError,
                     "DamageableObject.AddObjectDamageVolume() takes 5 arguments (%zd given)",
                     nargs);
        return nullptr;
    }
    if (queue_body_volume(self, args) < 0) return nullptr;
    Py_RETURN_NONE;
}

int install(PyObject* module) {
    PyObject* mod_name = PyModule_GetNameObject(module);
    if (mod_name == nullptr) return -1;
    for (PyMethodDef* table : {kDefs, kThroesDefs})
        for (PyMethodDef* d = table; d->ml_name != nullptr; ++d) {
            PyObject* f = PyCFunction_NewEx(d, nullptr, mod_name);
            if (f == nullptr || PyModule_AddObject(module, d->ml_name, f) < 0) {
                Py_XDECREF(f);
                Py_DECREF(mod_name);
                return -1;
            }
        }
    Py_DECREF(mod_name);
    // The cascade's BC constants: their C home, named by death_cascade.
    struct {
        const char* name;
        double v;
    } const kFloats[] = {{"DEATH_THROES_MIN", kThroesMin},
                         {"DEATH_LIFETIME_UNSET", kLifetimeUnset},
                         {"DEATH_BLAST_SPACING_UNIT", kBlastSpacingUnit},
                         {"DEATH_DAMAGE_RADIUS_FRACTION", kDamageRadiusFraction},
                         {"DEATH_DAMAGE_STRENGTH", kDamageStrength},
                         {"DEATH_BLAST_SIZE_FRACTION", kBlastSizeFraction},
                         {"DEATH_BLAST_LIFE", kBlastLife}};
    for (const auto& f : kFloats) {
        PyObject* v = PyFloat_FromDouble(f.v);
        if (v == nullptr || PyModule_AddObject(module, f.name, v) < 0) {
            Py_XDECREF(v);
            return -1;
        }
    }
    struct {
        const char* name;
        long v;
    } const kInts[] = {{"DEATH_BLAST_SPACING_STEPS", kBlastSpacingSteps},
                       {"DEATH_DAMAGE_CHANCE_IN_10", kDamageChanceIn10},
                       {"DEATH_MAX_BLASTS", static_cast<long>(kMaxBlasts)},
                       {"DEATH_PUFFS_MAX", kPuffsMax}};
    for (const auto& f : kInts)
        if (PyModule_AddIntConstant(module, f.name, f.v) < 0) return -1;
    return 0;
}

}  // namespace dauntless::host::death
