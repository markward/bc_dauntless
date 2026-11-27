// native/src/host/subsystem_deliveries.cc -- see subsystem_deliveries.h.
#include "subsystem_deliveries.h"
#include "cxx_errors.h"  // THE GUARD: every raw entry registered through it
#include "event_bus.h"

#include "combat_effect_queue.h"
#include "death_native.h"
#include "callout.h"
#include "dev_log.h"
#include "effect_drain.h"
#include "method_table.h"
#include "subsystems_native.h"
#include "watcher_native.h"

#include <initializer_list>
#include <vector>

namespace dauntless::host::subsystem_deliveries {
namespace {

// An owned reference.
class Ref {
public:
    Ref() = default;
    explicit Ref(PyObject* p) : p_(p) {}
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    ~Ref() { Py_XDECREF(p_); }
    PyObject* get() const { return p_; }
    explicit operator bool() const { return p_ != nullptr; }
    void reset(PyObject* p) {
        Py_XDECREF(p_);
        p_ = p;
    }

private:
    PyObject* p_ = nullptr;
};

// `module.attr`, NEW, read at each call (callout.h).
using callout::mod_attr;

// `module.fn(*args)`: 0, or -1.
int call_mod(const char* module, const char* fn, std::initializer_list<PyObject*> args) {
    Ref f(mod_attr(module, fn));
    if (!f) return -1;
    std::vector<PyObject*> v(args);
    Ref r(PyObject_Vectorcall(f.get(), v.data(), v.size(), nullptr));
    return r ? 0 : -1;
}

// `module.fn(*args)`, its result NEW.
PyObject* call_mod_r(const char* module, const char* fn, std::initializer_list<PyObject*> args) {
    return callout::call_mod(module, fn, args);
}

// `try: ... except Exception as e: dev_mode.log_swallowed(what, e)` for the
// pending error: an Exception is logged and cleared (0); anything else
// propagates (-1).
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
    // The C log (dev_log.h; Ruling OVR-1 slice 4f: no lookup).
    const int rc = w ? dauntless::host::dev_log::log_swallowed(w.get(), ev.get()) : -1;
    PyErr_SetHandledException(saved);
    Py_XDECREF(saved);
    return rc;
}

// A body's result under the deleted body's `except Exception`: 0 stays 0,
// -1 is swallowed or propagated.
int guarded(int rc, const char* what) { return rc == 0 ? 0 : swallow(what); }

// `obj.<name>()` as native code calls it (subsystems::native_call0); an
// AttributeError for no such attribute. NEW.
PyObject* ncall0(PyObject* obj, const char* name) {
    PyObject* out = nullptr;
    const int got = subsystems::native_call0(obj, name, &out);
    if (got == 0) PyErr_SetString(PyExc_AttributeError, name);
    return got == 1 ? out : nullptr;
}

// `obj.<name>(arg)` AS NATIVE CODE CALLS IT (method_table::call_native, any
// calling convention; checkpoint A sweep A8c-4, M19, OD-C10): the C function,
// the attribute only for an object no App class declares `name` on. NEW.
PyObject* ncall1(PyObject* obj, const char* name, PyObject* arg) {
    PyObject* pyname = PyUnicode_InternFromString(name);
    if (pyname == nullptr) return nullptr;
    PyObject* r = method_table::call_native(obj, name, pyname, &arg, 1);
    Py_DECREF(pyname);
    return r;
}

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

// print(text) through the builtin (capsys and the host's stdout see it).
int print(PyObject* text) {
    PyObject* builtins = PyEval_GetBuiltins();  // borrowed
    PyObject* p = builtins ? PyDict_GetItemString(builtins, "print") : nullptr;
    if (p == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "no builtin print");
        return -1;
    }
    Ref r(PyObject_CallOneArg(p, text));
    return r ? 0 : -1;
}

// dev_mode.is_enabled() as the C read of the --developer flag (dev_log.h;
// Ruling OVR-1 slice 4f: no lookup): 1 / 0 / -1.
int dev_enabled() { return dauntless::host::dev_log::developer_mode(); }

int mark_cloak_dirty() {
    Ref why(PyUnicode_FromString("cloak"));
    return why ? call_mod("engine.appc.contact_refresh", "mark_dirty", {why.get()}) : -1;
}

// evt = App.<create>(); evt.SetEventType(App.<et>); evt.SetSource(src);
// [evt.SetObjPtr(objptr)]; evt.SetDestination(dest);
// App.g_kEventManager.AddEvent(evt). 0, or -1.
int post(const char* create, const char* et, PyObject* src, PyObject* objptr, PyObject* dest) {
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    Ref evt(PyObject_CallMethod(app.get(), create, nullptr));
    if (!evt) return -1;
    Ref type(PyObject_GetAttrString(app.get(), et));
    if (!type) return -1;
    Ref r(PyObject_CallMethod(evt.get(), "SetEventType", "O", type.get()));
    if (r) r.reset(PyObject_CallMethod(evt.get(), "SetSource", "O", src));
    if (r && objptr != nullptr) r.reset(PyObject_CallMethod(evt.get(), "SetObjPtr", "O", objptr));
    if (r) r.reset(PyObject_CallMethod(evt.get(), "SetDestination", "O", dest));
    if (!r) return -1;
    Ref em(PyObject_GetAttrString(app.get(), "g_kEventManager"));
    if (!em) return -1;
    r.reset(event_bus::post(em.get(), evt.get()));
    return r ? 0 : -1;
}

// The deleted `_fire_threshold_event(event_attr)`.
int threshold_event(PyObject* sub, const char* et) {
    Ref ship(subsystems::owning_ship(sub, nullptr));
    int rc = ship ? 0 : -1;
    if (rc == 0)
        rc = post("TGEvent_Create", et, sub, nullptr, ship.get() != Py_None ? ship.get() : sub);
    return guarded(rc, "subsystem threshold event");
}

// `cloak._climb_to_ship()` (its C function), NEW.
PyObject* climb(PyObject* sub) { return subsystems::climb_to_ship(sub, nullptr); }

// The deleted `_stop_weapons`: every weapon system's StopFiring.
int stop_weapons(PyObject* cloak) {
    Ref ship(climb(cloak));
    if (!ship) return guarded(-1, "cloak weapons stop");
    if (ship.get() == Py_None) return 0;
    for (const char* getter : {"GetPhaserSystem", "GetPulseWeaponSystem", "GetTorpedoSystem"}) {
        // `fn = getattr(ship, getter, None); system = fn() if callable(fn)
        // else None` (the C function when the class installed one).
        Ref system;
        if (method_table::resolve_fixed(ship.get(), getter) != nullptr) {
            system.reset(ncall0(ship.get(), getter));
            if (!system) return guarded(-1, "cloak weapons stop");
        } else {
            Ref fn(PyObject_GetAttrString(ship.get(), getter));
            if (!fn) {
                if (!PyErr_ExceptionMatches(PyExc_AttributeError))
                    return guarded(-1, "cloak weapons stop");
                PyErr_Clear();
                continue;
            }
            if (!PyCallable_Check(fn.get())) continue;
            system.reset(PyObject_CallNoArgs(fn.get()));
            if (!system) return guarded(-1, "cloak weapons stop");
        }
        if (system.get() == Py_None) continue;
        // StopFiring is resolved TWICE per system: has_attr is a real
        // attribute lookup (a descriptor's __get__ runs there, before the
        // stop), then ncall0 resolves it again on its own (the C function
        // when an App class declares it, else the attribute). A class whose
        // StopFiring lookup has a side effect therefore sees it before each
        // stop: tests/unit/test_stage4d_defensive_cloak.py's _FlushOnLookup
        // is coupled to that order (checkpoint A sweep A4 m5).
        const int has = has_attr(system.get(), "StopFiring");
        if (has < 0) return guarded(-1, "cloak weapons stop");
        if (!has) continue;
        Ref r(ncall0(system.get(), "StopFiring"));
        if (!r) return guarded(-1, "cloak weapons stop");
    }
    return 0;
}

// The deleted `_play_cloak_sfx(name)`: a 3D one-shot at the owning ship.
int play_sfx(PyObject* cloak, const char* name) {
    auto body = [&]() -> int {
        Ref app(PyImport_ImportModule("App"));
        if (!app) return -1;
        Ref mgr(PyObject_GetAttrString(app.get(), "g_kSoundManager"));
        if (!mgr) {
            if (!PyErr_ExceptionMatches(PyExc_AttributeError)) return -1;
            PyErr_Clear();
            return 0;
        }
        if (mgr.get() == Py_None) return 0;
        Ref snd(PyObject_CallMethod(mgr.get(), "GetSound", "s", name));
        if (!snd) return -1;
        if (snd.get() == Py_None) return 0;
        Ref ship(climb(cloak));
        if (!ship) return -1;
        int has = 0;
        if (ship.get() != Py_None && (has = has_attr(ship.get(), "GetWorldLocation")) < 0) return -1;
        if (ship.get() != Py_None && has) {
            Ref loc(ncall0(ship.get(), "GetWorldLocation"));
            if (!loc) return -1;
            Ref x(PyObject_GetAttrString(loc.get(), "x"));
            Ref y(x ? PyObject_GetAttrString(loc.get(), "y") : nullptr);
            Ref z(y ? PyObject_GetAttrString(loc.get(), "z") : nullptr);
            if (!z) return -1;
            Ref pos(PyTuple_Pack(3, x.get(), y.get(), z.get()));
            Ref play(pos ? PyObject_GetAttrString(snd.get(), "Play") : nullptr);
            Ref kw(play ? PyDict_New() : nullptr);
            if (!kw || PyDict_SetItemString(kw.get(), "position", pos.get()) < 0) return -1;
            Ref empty(PyTuple_New(0));
            if (!empty) return -1;
            Ref r(PyObject_Call(play.get(), empty.get(), kw.get()));
            return r ? 0 : -1;
        }
        Ref r(PyObject_CallMethod(snd.get(), "Play", nullptr));
        return r ? 0 : -1;
    };
    return guarded(body(), "cloak sfx");
}

// [cloak] <name> -> <verb>: `name` the ship's GetName() when it has one,
// else "<ship>".
int cloak_line(PyObject* ship, PyObject* verb, bool need_ship) {
    Ref name;
    int has = 0;
    if ((!need_ship || ship != Py_None) && (has = has_attr(ship, "GetName")) < 0) return -1;
    if ((!need_ship || ship != Py_None) && has)
        name.reset(ncall0(ship, "GetName"));
    else
        name.reset(PyUnicode_FromString("<ship>"));
    if (!name) return -1;
    Ref text(PyUnicode_FromFormat("[cloak] %S -> %S", name.get(), verb));
    return text ? print(text.get()) : -1;
}

// ── The native bodies ───────────────────────────────────────────────────────

PyObject* op(PyObject* ops, Py_ssize_t i) { return PyTuple_GET_ITEM(ops, i); }

int need(PyObject* ops, Py_ssize_t n, const char* kind) {
    if (PyTuple_GET_SIZE(ops) == n) return 0;
    PyErr_Format(PyExc_TypeError, "%s delivery takes %zd operands (%zd given)", kind, n,
                 PyTuple_GET_SIZE(ops));
    return -1;
}

// `x == k` for an int code operand: 1 / 0 / -1.
int is_code(PyObject* x, long k) {
    Ref v(PyLong_FromLong(k));
    return v ? PyObject_RichCompareBool(x, v.get(), Py_EQ) : -1;
}

// `sub.<slot>`: a subsystem's watcher Python-object slot, read from its
// instance dict (the record-held slot, never an attribute; C runtime phase
// 2 Task 10 fix round 1). NEW; AttributeError when absent.
PyObject* watcher_slot(PyObject* sub, const char* slot) {
    PyObject** dp = _PyObject_GetDictPtr(sub);
    PyObject* d = dp != nullptr ? *dp : nullptr;
    PyObject* w = d != nullptr ? PyDict_GetItemString(d, slot) : nullptr;  // borrowed
    if (w == nullptr) {
        PyErr_SetString(PyExc_AttributeError, slot);
        return nullptr;
    }
    return Py_NewRef(w);
}

// The watcher's crossings between the two operands, its C walk (T20
// slice 20-W, watcher_native.h fire_crossed; option A: a patch of the
// deleted `_fire_crossed` is never asked). A slot holding no watcher
// raises TypeError naming the kind.
int crossed(PyObject* w, PyObject* old_v, PyObject* new_v, const char* kind) {
    return watcher::deliver_crossed(w, old_v, new_v, kind);
}

int tractor(PyObject* ops, const char* et, const char* kind) {
    if (need(ops, 2, kind) < 0) return -1;
    return post("TGEvent_Create", et, op(ops, 0), nullptr, op(ops, 1));
}
int b_tractor_started(PyObject* ops) {
    return tractor(ops, "ET_TRACTOR_BEAM_STARTED_FIRING", "TRACTOR_STARTED");
}
int b_tractor_stopped(PyObject* ops) {
    return tractor(ops, "ET_TRACTOR_BEAM_STOPPED_FIRING", "TRACTOR_STOPPED");
}

// SHIELD_CROSS(generator, index, old, new): `generator._shield_watchers
// [index]` -- its checks as registered now (ruling E3).
int b_shield_cross(PyObject* ops) {
    if (need(ops, 4, "SHIELD_CROSS") < 0) return -1;
    Ref ws(watcher_slot(op(ops, 0), "_shield_watchers"));
    Ref w(ws ? PyObject_GetItem(ws.get(), op(ops, 1)) : nullptr);
    return w ? crossed(w.get(), op(ops, 2), op(ops, 3), "SHIELD_CROSS") : -1;
}

// BATTERY_CROSS(plant, which, old, new): 0 main, else backup.
int b_battery_cross(PyObject* ops) {
    if (need(ops, 4, "BATTERY_CROSS") < 0) return -1;
    const int main = is_code(op(ops, 1), 0);
    if (main < 0) return -1;
    Ref w(watcher_slot(op(ops, 0), main ? "_main_battery_watcher" : "_backup_battery_watcher"));
    return w ? crossed(w.get(), op(ops, 2), op(ops, 3), "BATTERY_CROSS") : -1;
}

// BREACH(plant): the deleted `_trigger_breach`: only a TARGETABLE plant
// (objects._is_targetable's rule) with a ship takes the one death path,
// NOTE_BREACH (death_native.h).
int b_breach(PyObject* ops) {
    if (need(ops, 1, "BREACH") < 0) return -1;
    PyObject* plant = op(ops, 0);
    auto body = [&]() -> int {
        if (plant != Py_None) {
            const int has = has_attr(plant, "IsTargetable");
            if (has < 0) return -1;
            if (has) {
                Ref t(ncall0(plant, "IsTargetable"));
                if (!t) return -1;
                const int yes = PyObject_IsTrue(t.get());
                if (yes < 0) return -1;
                if (!yes) return 0;
            }
        }
        Ref ship(ncall0(plant, "GetParentShip"));
        if (!ship) return -1;
        if (ship.get() == Py_None) return 0;
        return death::note_breach(ship.get(), plant);
    };
    return guarded(body(), "warp core breach trigger");
}

// DECLOAK(cloak, was_cloaked): the forced decloak's tail (its state write is
// the native piece's): the dev log, the contact mark, and
// ET_DECLOAK_COMPLETED when it was fully cloaked.
int b_decloak(PyObject* ops) {
    if (need(ops, 2, "DECLOAK") < 0) return -1;
    PyObject* cloak = op(ops, 0);
    if (cloak_dev_log(cloak, "forced decloak") < 0 || mark_cloak_dirty() < 0) return -1;
    const int was = PyObject_IsTrue(op(ops, 1));
    if (was < 0) return -1;
    return was ? fire(cloak, "ET_DECLOAK_COMPLETED") : 0;
}

int b_cloak_done(PyObject* ops) {
    if (need(ops, 2, "CLOAK_DONE") < 0) return -1;
    const int cloaked = PyObject_IsTrue(op(ops, 1));
    if (cloaked < 0) return -1;
    return fire(op(ops, 0), cloaked ? "ET_CLOAK_COMPLETED" : "ET_DECLOAK_COMPLETED");
}

int b_repair_cannot(PyObject* ops) {
    if (need(ops, 2, "REPAIR_CANNOT") < 0) return -1;
    return repair_event(op(ops, 0), "ET_REPAIR_CANNOT_BE_COMPLETED", op(ops, 1), nullptr);
}

int b_repair_done(PyObject* ops) {
    if (need(ops, 2, "REPAIR_DONE") < 0) return -1;
    if (subsystems::rp_discard(op(ops, 0), op(ops, 1)) < 0) return -1;
    return repair_event(op(ops, 0), "ET_REPAIR_COMPLETED", op(ops, 1), nullptr);
}

int b_cloak_begin(PyObject* ops) {
    if (need(ops, 1, "CLOAK_BEGIN") < 0) return -1;
    return cloak_begin_effects(op(ops, 0));
}

int b_decloak_begin(PyObject* ops) {
    if (need(ops, 1, "DECLOAK_BEGIN") < 0) return -1;
    return decloak_begin_effects(op(ops, 0));
}

// DEF_LOG(ship, code, pct): the defensive-cloak controller's dev trace
// (defensive_cloak.h DefensiveLog: 0 forced out, 1 repaired, 2 timeout,
// 3 hide; the deleted deliver_log / _dev_log).
int b_def_log(PyObject* ops) {
    if (need(ops, 3, "DEF_LOG") < 0) return -1;
    const int on = dev_enabled();
    if (on <= 0) return on;
    PyObject *ship = op(ops, 0), *code = op(ops, 1), *pct = op(ops, 2);
    int which = 3;
    for (int k = 0; k < 3; ++k) {
        const int eq = is_code(code, k);
        if (eq < 0) return -1;
        if (eq) {
            which = k;
            break;
        }
    }
    Ref verb;
    if (which == 0) {
        verb.reset(PyUnicode_FromString("re-engaging (forced out)"));
    } else if (which == 2) {
        verb.reset(PyUnicode_FromString("re-engaging (timeout)"));
    } else {
        // `int(pct * 100)`
        Ref hundred(PyLong_FromLong(100));
        Ref prod(hundred ? PyNumber_Multiply(pct, hundred.get()) : nullptr);
        Ref whole(prod ? PyNumber_Long(prod.get()) : nullptr);
        if (!whole) return -1;
        verb.reset(which == 1 ? PyUnicode_FromFormat("re-engaging (repaired %S%%)", whole.get())
                              : PyUnicode_FromFormat("defensive hide (hull %S%%)", whole.get()));
    }
    if (!verb) return -1;
    return cloak_line(ship, verb.get(), false);
}

// COND_WATCH(subsystem, which, old, new): the watcher the subsystem holds
// NOW (0 its condition watcher, else its combined one), against its checks
// as registered now (ruling E3); none, nothing.
int b_cond_watch(PyObject* ops) {
    if (need(ops, 4, "COND_WATCH") < 0) return -1;
    const int cond = is_code(op(ops, 1), 0);
    if (cond < 0) return -1;
    Ref w(watcher_slot(op(ops, 0), cond ? "_condition_watcher" : "_combined_watcher"));
    if (!w) return -1;
    return w.get() == Py_None ? 0 : crossed(w.get(), op(ops, 2), op(ops, 3), "COND_WATCH");
}

// SUBSYS_EVENT(subsystem, which): the threshold event (0 destroyed, 1
// disabled, else operational); a destroyed one's internal blast queued
// after it.
int b_subsys_event(PyObject* ops) {
    if (need(ops, 2, "SUBSYS_EVENT") < 0) return -1;
    PyObject* sub = op(ops, 0);
    const int destroyed = is_code(op(ops, 1), 0);
    if (destroyed < 0) return -1;
    if (destroyed) {
        if (threshold_event(sub, "ET_SUBSYSTEM_DESTROYED") < 0) return -1;
        return guarded(death::queue_blast(sub), "internal blast queue");
    }
    const int disabled = is_code(op(ops, 1), 1);
    if (disabled < 0) return -1;
    return threshold_event(sub, disabled ? "ET_SUBSYSTEM_DISABLED" : "ET_SUBSYSTEM_OPERATIONAL");
}

// REPAIR_ADD(subsystem): the deleted `_auto_enqueue_for_repair`: its ship's
// repair bay's AddToRepairList(subsystem).
int b_repair_add(PyObject* ops) {
    if (need(ops, 1, "REPAIR_ADD") < 0) return -1;
    PyObject* sub = op(ops, 0);
    Ref ship(ncall0(sub, "_owning_ship"));
    if (!ship) return -1;
    if (ship.get() == Py_None) return 0;
    auto body = [&]() -> int {
        Ref bay(ncall0(ship.get(), "GetRepairSubsystem"));
        if (!bay) return -1;
        if (bay.get() == Py_None) return 0;
        const int has = has_attr(bay.get(), "AddToRepairList");
        if (has <= 0) return has;
        Ref r(ncall1(bay.get(), "AddToRepairList", sub));
        return r ? 0 : -1;
    };
    return guarded(body(), "repair auto-enqueue");
}

// ── THE DAMAGE KINDS' BODIES (C runtime phase 2 Task 12, carry T10-1) ──────
// Each the deleted effect_queue delivery: ZERO_CROSS and SPLASH are C calls
// (death_native.h); WEAPON_HIT's event callouts are Python, by name at each
// call.

// ZERO_CROSS(ship, subsystem, crossed, killer): THE CHECK
// (death_native.h), bool(crossed).
int b_zero_cross(PyObject* ops) {
    if (need(ops, 4, "ZERO_CROSS") < 0) return -1;
    const int crossed = PyObject_IsTrue(op(ops, 2));
    if (crossed < 0) return -1;
    return death::check(op(ops, 0), op(ops, 1), crossed != 0, op(ops, 3));
}

// SPLASH(ship): the death splash's delivery (death_native.h THE THROES,
// raise-safe), a C call: a patched ship_death.deliver_splash is never called.
int b_splash(PyObject* ops) {
    if (need(ops, 1, "SPLASH") < 0) return -1;
    return death::deliver_splash(op(ops, 0));
}

// `TGPoint3(x, y, z)` from three operands: NEW, or nullptr.
PyObject* point_of(PyObject* ops, Py_ssize_t i) {
    Ref cls(mod_attr("engine.appc.math", "TGPoint3"));
    if (!cls) return nullptr;
    return PyObject_CallFunctionObjArgs(cls.get(), op(ops, i), op(ops, i + 1), op(ops, i + 2),
                                        nullptr);
}

// WEAPON_HIT(ship, source, damage, hit xyz, has_normal, normal xyz, radius,
// subsystem, weapon_type, is_hull_hit): the deleted combat.post_weapon_hit --
// a WeaponHitEvent(is_hull_hit=...) with source, target, damage, hit point,
// normal (None without one), radius, subsystem and weapon type set, its
// destination the ship when the ship is an App.TGEventHandlerObject, then
// App.g_kEventManager.AddEvent (the SDK's ET_WEAPON_HIT handlers). Errors
// propagate (the deleted delivery had no guard).
int b_weapon_hit(PyObject* ops) {
    if (need(ops, 14, "WEAPON_HIT") < 0) return -1;
    PyObject* ship = op(ops, 0);
    Ref cls(mod_attr("engine.appc.events", "WeaponHitEvent"));
    if (!cls) return -1;
    Ref args(PyTuple_New(0));
    Ref kw(Py_BuildValue("{s:O}", "is_hull_hit", op(ops, 13)));
    if (!args || !kw) return -1;
    Ref evt(PyObject_Call(cls.get(), args.get(), kw.get()));
    if (!evt) return -1;
    Ref hit(point_of(ops, 3));
    if (!hit) return -1;
    const int has_normal = PyObject_IsTrue(op(ops, 6));
    if (has_normal < 0) return -1;
    Ref normal(has_normal ? point_of(ops, 7) : Py_NewRef(Py_None));
    if (!normal) return -1;
    struct Set {
        const char* name;
        PyObject* v;
    };
    const Set sets[] = {{"SetSource", op(ops, 1)},   {"SetTarget", ship},
                        {"SetDamage", op(ops, 2)},   {"SetHitPoint", hit.get()},
                        {"SetNormal", normal.get()}, {"SetRadius", op(ops, 10)},
                        {"SetSubsystem", op(ops, 11)}, {"SetWeaponType", op(ops, 12)}};
    for (const Set& x : sets) {
        Ref r(PyObject_CallMethod(evt.get(), x.name, "O", x.v));
        if (!r) return -1;
    }
    Ref app(PyImport_ImportModule("App"));
    if (!app) return -1;
    Ref handler(PyObject_GetAttrString(app.get(), "TGEventHandlerObject"));
    if (!handler) return -1;
    const int is_handler = PyObject_IsInstance(ship, handler.get());
    if (is_handler < 0) return -1;
    if (is_handler) {
        Ref r(PyObject_CallMethod(evt.get(), "SetDestination", "O", ship));
        if (!r) return -1;
    }
    Ref em(PyObject_GetAttrString(app.get(), "g_kEventManager"));
    if (!em) return -1;
    Ref r(event_bus::post(em.get(), evt.get()));
    return r ? 0 : -1;
}

struct Body {
    EffectKind kind;
    effect_drain::NativeBody fn;
};

const Body kBodies[] = {
    {EffectKind::TRACTOR_STARTED, &b_tractor_started},
    {EffectKind::TRACTOR_STOPPED, &b_tractor_stopped},
    {EffectKind::SHIELD_CROSS, &b_shield_cross},
    {EffectKind::BATTERY_CROSS, &b_battery_cross},
    {EffectKind::BREACH, &b_breach},
    {EffectKind::DECLOAK, &b_decloak},
    {EffectKind::CLOAK_DONE, &b_cloak_done},
    {EffectKind::REPAIR_CANNOT, &b_repair_cannot},
    {EffectKind::REPAIR_DONE, &b_repair_done},
    {EffectKind::CLOAK_BEGIN, &b_cloak_begin},
    {EffectKind::DECLOAK_BEGIN, &b_decloak_begin},
    {EffectKind::DEF_LOG, &b_def_log},
    {EffectKind::COND_WATCH, &b_cond_watch},
    {EffectKind::SUBSYS_EVENT, &b_subsys_event},
    {EffectKind::REPAIR_ADD, &b_repair_add},
    {EffectKind::ZERO_CROSS, &b_zero_cross},
    {EffectKind::SPLASH, &b_splash},
    {EffectKind::WEAPON_HIT, &b_weapon_hit},
};

PyObject* py_cascade_wanted(PyObject*, PyObject* ship) {
    const int w = cascade_wanted(ship);
    return w < 0 ? nullptr : PyBool_FromLong(w);
}

PyMethodDef kDefs[] = {
    {"subsys_cascade_wanted", cxx_errors::meth<&py_cascade_wanted>(), METH_O,
     "subsystem_cascade's gate (TEST READBACK): the ship is not None and its "
     "IsDestroyBrokenSystems() (True when it does not implement one)."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace

int fire(PyObject* sub, const char* et) {
    const int cloak = subsystems::is_cloaking_subsystem(sub);
    if (cloak < 0) return -1;
    if (cloak && mark_cloak_dirty() < 0) return -1;
    Ref ship(subsystems::get_parent_ship(sub, nullptr));
    int rc = ship ? 0 : -1;
    if (rc == 0) {
        PyObject* owner = ship.get() != Py_None ? ship.get() : sub;
        rc = post("TGEvent_Create", et, owner, nullptr, owner);
    }
    return guarded(rc, "subsystem event broadcast");
}

int cloak_dev_log(PyObject* cloak, const char* verb) {
    const int on = dev_enabled();
    if (on <= 0) return on;
    Ref ship(subsystems::get_parent_ship(cloak, nullptr));
    Ref v(PyUnicode_FromString(verb));
    if (!ship || !v) return -1;
    return cloak_line(ship.get(), v.get(), true);
}

int cloak_begin_effects(PyObject* cloak) {
    if (cloak_dev_log(cloak, "cloaking") < 0 || fire(cloak, "ET_CLOAK_BEGINNING") < 0 ||
        play_sfx(cloak, "Cloak") < 0)
        return -1;
    // Cloaking keeps the shields (a decloaking ship comes back protected);
    // an already-firing beam is stopped (BC drops weapons on cloak).
    return stop_weapons(cloak);
}

int decloak_begin_effects(PyObject* cloak) {
    if (cloak_dev_log(cloak, "decloaking") < 0 || fire(cloak, "ET_DECLOAK_BEGINNING") < 0)
        return -1;
    return play_sfx(cloak, "Uncloak");
}

int repair_event(PyObject* bay, const char* et, PyObject* sub, PyObject* dest) {
    Ref ship;
    int rc = 0;
    if (dest == nullptr) {
        ship.reset(subsystems::owning_ship(bay, nullptr));
        if (!ship) rc = -1;
        else dest = ship.get() != Py_None ? ship.get() : bay;
    }
    if (rc == 0) rc = post("TGObjPtrEvent_Create", et, sub, sub, dest);
    return guarded(rc, "repair event broadcast");
}

int cascade_wanted(PyObject* ship) {
    if (ship == Py_None) return 0;
    Ref name(PyUnicode_FromString("IsDestroyBrokenSystems"));
    if (!name) return -1;
    Ref impl(call_mod_r("engine.core.ids", "implements", {ship, name.get()}));
    if (!impl) return -1;
    const int has = PyObject_IsTrue(impl.get());
    if (has <= 0) return has < 0 ? -1 : 1;
    Ref v(ncall0(ship, "IsDestroyBrokenSystems"));
    return v ? PyObject_IsTrue(v.get()) : -1;
}

int cascade_fire(PyObject* ship) {
    auto body = [&]() -> int {
        std::vector<PyObject*> targets;  // borrowed from `held`
        Ref held(PyList_New(0));
        if (!held) return -1;
        auto add = [&](PyObject* s) -> int {
            if (s == Py_None) return 0;
            for (PyObject* t : targets)
                if (t == s) return 0;
            if (PyList_Append(held.get(), s) < 0) return -1;
            targets.push_back(s);
            return 0;
        };
        for (const char* getter : {"GetHull", "GetPowerSubsystem"}) {
            const int has = has_attr(ship, getter);
            if (has < 0) return -1;
            if (!has) continue;
            Ref s(ncall0(ship, getter));
            if (!s || add(s.get()) < 0) return -1;
        }
        Ref it(subsystems::iter_subsystems(ship));
        if (!it) return -1;
        Ref iter(PyObject_GetIter(it.get()));
        if (!iter) return -1;
        while (PyObject* s = PyIter_Next(iter.get())) {
            const int rc = add(s);
            Py_DECREF(s);
            if (rc < 0) return -1;
        }
        if (PyErr_Occurred()) return -1;
        for (Py_ssize_t i = 0; i < PyList_GET_SIZE(held.get()); ++i) {
            // The ship's DestroySystem as native code calls it (the C
            // method since Task 12 slice 3; a double's by attribute), or
            // the recorder's seam (death_native.h cascade_destroy).
            const int has = has_attr(ship, "DestroySystem");
            if (has < 0) return -1;
            if (!has) continue;
            if (death::cascade_destroy(ship, PyList_GET_ITEM(held.get(), i)) < 0) return -1;
        }
        return 0;
    };
    return guarded(body(), "subsystem cascade fire");
}

int install(PyObject* module) {
    for (const Body& b : kBodies) effect_drain::set_native_body(b.kind, b.fn);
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

}  // namespace dauntless::host::subsystem_deliveries
