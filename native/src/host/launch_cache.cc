// native/src/host/launch_cache.cc
//
// THE LAUNCH CACHE, natively: see launch_cache.h. Each body follows the
// Python it replaced (native_combat.py / weapon_subsystems.py at
// 5340a47e1) statement for statement (CC-5), each by-name callout
// (callout.h, or native_combat's globals) in the same place.
#include "launch_cache.h"

#include <Python.h>

#include <cstdint>
#include <unordered_set>
#include <vector>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "class_facts.h"
#include "combat_write_apply.h"
#include "dauntless/combat/mirror.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "native_base.h"
#include "properties_native.h"
#include "store_offmain.h"
#include "weapons_native.h"
#include "row_register.h"

namespace dauntless::host::launch_cache {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::call;
using ks::Host;
using ks::own;
using ks::Ref;
using ks::truth;

const char* const kWS = "engine.appc.weapon_subsystems";

// mirror.h's ammo_launch_state (the tests' names:
// tests/helpers/launch_states.py LAUNCH_*).
constexpr long kUncached = 0;
constexpr long kCached = 1;
constexpr long kUnresolved = 2;

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

// The sites test_launch_cache()["sites"] counts (TEST ONLY reads).
enum Site : int { kRefreshAll, kCompare, kSiteCount };
const char* const kSiteNames[kSiteCount] = {"refresh_all", "compare"};

// THE STATE (launch_cache.h). The dicts are owned; a body holds its own
// reference to the one it works on (borrow) across anything that can run
// Python, so a replaced dict (test_launch_cache(set=...)) stays alive and
// whole under it (CPA-66).
struct State {
    PyObject* tube = nullptr;
    PyObject* pulse_params = nullptr;
    PyObject* pulse_modules = nullptr;
    bool stale = false;
    std::int64_t resolves = 0;
    std::int64_t sites[kSiteCount] = {};
};

State& st() {
    static State* s = [] {
        auto* p = new State();  // never destroyed (it may own references at exit)
        p->tube = PyDict_New();
        p->pulse_params = PyDict_New();
        p->pulse_modules = PyDict_New();
        if (!p->tube || !p->pulse_params || !p->pulse_modules) throw py::error_already_set();
        return p;
    }();
    return *s;
}

Ref int_of(long v) { return own(PyLong_FromLong(v)); }

// (state, speed): a new 2-tuple.
Ref launch(long state, double speed) {
    Ref s = int_of(state);
    Ref f = own(PyFloat_FromDouble(speed));
    return own(PyTuple_Pack(2, s.p, f.p));
}

// `d.get(key)` of a dict (None when absent): NEW. A dict subclass or any
// other mapping is asked by its `get` attribute, as the Python's `.get`.
Ref dict_get(PyObject* d, PyObject* key) {
    if (PyDict_CheckExact(d)) {
        PyObject* v = PyDict_GetItemWithError(d, key);  // borrowed
        if (v == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            return borrow(Py_None);
        }
        return borrow(v);
    }
    Ref get = own(PyObject_GetAttr(d, nm("get")));
    return call(get.p, {key});
}

// `d.get(key, default)` of one of THE STATE's dicts (exact dicts).
Ref state_get(PyObject* d, PyObject* key, PyObject* dflt) {
    PyObject* v = PyDict_GetItemWithError(d, key);  // borrowed
    if (v == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return borrow(dflt);
    }
    return borrow(v);
}

void state_set(PyObject* d, PyObject* key, PyObject* v) {
    if (PyDict_SetItem(d, key, v) < 0) throw py::error_already_set();
}

// `d.pop(key, None)` of one of THE STATE's dicts: the value goes after the
// dict is consistent (its finaliser may re-enter).
void state_pop(PyObject* d, PyObject* key) {
    PyObject* v = PyDict_GetItemWithError(d, key);  // borrowed
    if (v == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        return;
    }
    Ref keep = borrow(v);
    if (PyDict_DelItem(d, key) < 0) throw py::error_already_set();
}

bool rich(PyObject* a, PyObject* b, int op) {
    const int r = PyObject_RichCompareBool(a, b, op);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// (a, b) = seq / (a, b, c) = seq: the unpack's ValueError for another length.
std::vector<Ref> unpack(PyObject* seq, Py_ssize_t n) {
    Ref fast = own(PySequence_Fast(seq, "cannot unpack non-iterable object"));
    const Py_ssize_t got = PySequence_Fast_GET_SIZE(fast.p);
    if (got != n) {
        if (got > n)
            PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %zd)", n);
        else
            PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %zd, got %zd)",
                         n, got);
        throw py::error_already_set();
    }
    std::vector<Ref> out;
    out.reserve(static_cast<std::size_t>(n));
    for (Py_ssize_t i = 0; i < n; ++i) out.push_back(borrow(PySequence_Fast_GET_ITEM(fast.p, i)));
    return out;
}

std::int64_t handle_of(PyObject* o) { return dauntless::host::native_base::handle_of(o); }

bool of_kind(std::int64_t h, cb::Kind k) {
    // C++20: >> on a negative is arithmetic, as Python's.
    return (h >> cb::kHandleKindShift) == static_cast<std::int64_t>(k);
}

// A launch field's write (the int / float conversion, then the mirror; a
// stale handle the mirror's ValueError). The launch fields are no object's
// record member, so the deleted generic writers' family guard passed them
// (T20 slice 20-G5b).
void set_i(std::int64_t h, cb::Field f, PyObject* v) {
    const long long x = PyLong_AsLongLong(v);
    if (x == -1 && PyErr_Occurred()) throw py::error_already_set();
    cb::mirror().set_i(h, f, static_cast<std::int64_t>(x));
}

void set_f(std::int64_t h, cb::Field f, PyObject* v) {
    const double x = PyFloat_AsDouble(v);
    if (x == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    cb::mirror().set_f(h, f, x);
}

// row_objects(): [(handle, object)] in registration order, a fresh list.
Ref row_objects() { return own(dauntless::host::rowobj::live_list()); }

// One row of row_objects(): (h, obj), obj held.
struct Row {
    std::int64_t h;
    Ref obj;
};
Row row_at(PyObject* rows, Py_ssize_t i) {
    PyObject* item = PyList_GET_ITEM(rows, i);  // the list is ours (fresh)
    std::vector<Ref> hv = unpack(item, 2);
    const long long h = PyLong_AsLongLong(hv[0].p);
    if (h == -1 && PyErr_Occurred()) throw py::error_already_set();
    return Row{static_cast<std::int64_t>(h), std::move(hv[1])};
}

// The weapon kind of obj's type is 6 (a pulse cannon): THE CLASS FACTS'
// per-type answer, C (class_facts.h; T20 slice 20-G5a: no longer
// native_combat._weapon_kind by name).
bool is_pulse_cannon(PyObject* obj) {
    const int k = dauntless::host::class_facts::weapon_kind_of(obj);
    if (k < 0) throw py::error_already_set();
    return k == 6;
}

// isinstance(prop, engine.appc.properties.WeaponSystemProperty), the class
// read by name at each call (the Python's import at use).
bool is_weapon_system_property(PyObject* prop) {
    Ref cls = own(co::mod_attr("engine.appc.properties", "WeaponSystemProperty"));
    const int r = PyObject_IsInstance(prop, cls.p);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// _h.property_torpedo_script(prop, 0): the record's slot-0 script or None.
Ref slot0_script(PyObject* prop) {
    Ref zero = int_of(0);
    return own(dauntless::host::properties::ws_get_torpedo_script(prop, zero.p));
}

// weapon_subsystems._projectile_modules.get(script), by name: the dict
// read first, then its `get` (a non-dict's attribute), then `script_of()`
// evaluated -- the call's own order.
template <class ScriptOf>
Ref projectile_module(ScriptOf&& script_of) {
    Ref mods = own(co::mod_attr(kWS, "_projectile_modules"));
    if (PyDict_CheckExact(mods.p)) {
        Ref script = script_of();
        return dict_get(mods.p, script.p);
    }
    Ref get = own(PyObject_GetAttr(mods.p, nm("get")));
    Ref script = script_of();
    return call(get.p, {script.p});
}

// `ammo.__dict__.get("_script")`.
Ref ammo_script(PyObject* ammo) {
    Ref d = own(PyObject_GetAttr(ammo, nm("__dict__")));
    return dict_get(d.p, nm("_script"));
}

// ── weapon_subsystems.tube_launch_params (I2-2) ───────────────────────────

// (state, launch speed) of a resolved torpedo module: unresolved for None;
// cached with GetLaunchSpeed() (0.0 without one); uncached when that (or
// its hasattr, or its float()) raises an Exception.
Ref tube_launch_params(PyObject* mod) {
    if (mod == Py_None) return launch(kUnresolved, 0.0);
    double speed = 0.0;
    PyObject* probe = nullptr;
    const int has = ks::lookup_attr(mod, nm("GetLaunchSpeed"), &probe);  // hasattr
    Py_XDECREF(probe);
    bool raised = has < 0;
    if (has == 1) {
        // `mod.GetLaunchSpeed()`: the attribute read again, then called
        // (an SDK module's function, not an App object's method).
        PyObject* r = PyObject_CallMethodNoArgs(mod, nm("GetLaunchSpeed"));
        PyObject* f = r != nullptr ? PyNumber_Float(r) : nullptr;
        Py_XDECREF(r);
        if (f == nullptr) {
            raised = true;
        } else {
            speed = PyFloat_AS_DOUBLE(f);
            Py_DECREF(f);
        }
    }
    if (raised) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
        PyErr_Clear();  // uncached: a no-fire
        return launch(kUncached, 0.0);
    }
    return launch(kCached, speed);
}

// ── The window (refresh_stale_pulse_params / refresh_pulse_params) ────────

void push_pulse_body(Host& h, PyObject* bank);
void push_ammo_body(Host& h, PyObject* ammo);
void push_slot0_body(Host& h, PyObject* prop);
void push_slot0_row(PyObject* prop);
void refresh_all(Host& h);

void refresh_stale_body(Host& h) {
    if (st().stale) {
        st().stale = false;
        refresh_all(h);
    }
}

// _reachable_templates(rows): every live subsystem row's `_property` handle
// and every template the property manager holds (local, then global).
std::unordered_set<std::int64_t> reachable_templates(Host& h, PyObject* rows) {
    std::unordered_set<std::int64_t> out;
    const Py_ssize_t n = PyList_GET_SIZE(rows);
    for (Py_ssize_t i = 0; i < n; ++i) {
        Row r = row_at(rows, i);
        if (of_kind(r.h, cb::Kind::Subsystem) && handle_of(r.obj.p) == r.h) {
            const std::int64_t t = ks::kernel(
                [&] { return cb::mirror().get_ref(r.h, cb::Field::_property); });
            if (t >= 0) out.insert(t);
        }
    }
    Ref app = ks::import_app(h);
    Ref mgr;
    {
        PyObject* m = nullptr;
        const int got = ks::lookup_attr(app.p, nm("g_kModelPropertyManager"), &m);
        if (got < 0) throw py::error_already_set();
        mgr = got == 1 ? Ref(m) : borrow(Py_None);
    }
    // (getattr(mgr, "_local", None), getattr(mgr, "_global", None)): both
    // read before either is walked.
    Ref stores[2];
    {
        PyObject* s = nullptr;
        int got = ks::lookup_attr(mgr.p, nm("_local"), &s);
        if (got < 0) throw py::error_already_set();
        stores[0] = got == 1 ? Ref(s) : borrow(Py_None);
        s = nullptr;
        got = ks::lookup_attr(mgr.p, nm("_global"), &s);
        if (got < 0) throw py::error_already_set();
        stores[1] = got == 1 ? Ref(s) : borrow(Py_None);
    }
    for (Ref& store : stores) {
        Ref mapping = truth(store.p) ? std::move(store) : own(PyDict_New());  // store or {}
        Ref values = own(PyObject_CallMethodNoArgs(mapping.p, nm("values")));
        Ref it = own(PyObject_GetIter(values.p));
        while (PyObject* item = PyIter_Next(it.p)) {
            Ref prop(item);
            const std::int64_t t = handle_of(prop.p);
            if (t >= 0) out.insert(t);
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    return out;
}

// refresh_pulse_params(): every pulse bank, ammo type and REACHABLE torpedo
// property already built re-reads its launch, the rows read ONCE.
void refresh_all(Host& h) {
    ++st().sites[kRefreshAll];
    Ref rows = row_objects();
    const std::unordered_set<std::int64_t> reachable = reachable_templates(h, rows.p);
    const Py_ssize_t n = PyList_GET_SIZE(rows.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        Row r = row_at(rows.p, i);
        if (handle_of(r.obj.p) != r.h) continue;
        if (of_kind(r.h, cb::Kind::Subsystem) && is_pulse_cannon(r.obj.p))
            push_pulse_body(h, r.obj.p);
        else if (of_kind(r.h, cb::Kind::Ammo))
            push_ammo_body(h, r.obj.p);
        else if (of_kind(r.h, cb::Kind::Property) && reachable.count(r.h) != 0)
            push_slot0_body(h, r.obj.p);
    }
}

// ── The pulse cannon (push_pulse_params, weapon_subsystems.
// pulse_module_params) ─────────────────────────────────────────────────────

Ref module_script(PyObject* bank) {
    return own(dauntless::host::weapons::module_script(bank));
}

// pulse_module_params(script): the cached params, else the SDK resolve by
// name (its params cached, its module with them when it imported).
Ref pulse_params(PyObject* script) {
    Ref cache = borrow(st().pulse_params);
    Ref hit = state_get(cache.p, script, Py_None);
    if (hit.p == Py_None) {
        ++st().resolves;
        Ref got = own(co::call_mod(kWS, "_resolve_pulse_module", {script}));
        std::vector<Ref> mh = unpack(got.p, 2);
        hit = std::move(mh[1]);
        state_set(borrow(st().pulse_params).p, script, hit.p);
        if (mh[0].p != Py_None) state_set(borrow(st().pulse_modules).p, script, mh[0].p);
    }
    return hit;
}

void push_pulse_body(Host& h, PyObject* bank) {
    if (st().stale) refresh_stale_body(h);
    const std::int64_t row = handle_of(bank);
    if (row < 0) return;
    Ref script = module_script(bank);
    Ref params = pulse_params(script.p);
    std::vector<Ref> oks = unpack(params.p, 3);
    // Set before module_ok, the state that lets the kernel launch.
    Ref module = borrow(Py_None);
    if (truth(oks[0].p)) {
        Ref again = module_script(bank);
        module = state_get(borrow(st().pulse_modules).p, again.p, Py_None);
    }
    dauntless::host::kbind::set_launch_module(row, module.p);
    set_i(row, cb::Field::module_ok, oks[0].p);
    if (handle_of(bank) >= 0) set_f(row, cb::Field::launch_speed, oks[1].p);
    if (handle_of(bank) >= 0) set_f(row, cb::Field::lifetime, oks[2].p);
}

// ── Tubes (the deleted push_ammo_launch, _cache_tube_launch,
// _push_slot0_rows_of, _push_ammo_row, push_slot0_launch, _push_slot0_row) ──

// The cache learnt `script`'s launch: every live weapon system template
// whose slot 0 names it reads it now.
void push_slot0_rows_of(PyObject* script) {
    Ref rows = row_objects();
    const Py_ssize_t n = PyList_GET_SIZE(rows.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        Row r = row_at(rows.p, i);
        if (!of_kind(r.h, cb::Kind::Property) || handle_of(r.obj.p) != r.h) continue;
        if (!is_weapon_system_property(r.obj.p)) continue;
        Ref s0 = slot0_script(r.obj.p);
        if (rich(s0.p, script, Py_EQ)) push_slot0_row(r.obj.p);
    }
}

// _cache_tube_launch(script): resolved as Python's launch resolves it (by
// name), stored ONLY when not uncached, then the templates of it re-read.
void cache_tube(PyObject* script) {
    if (!truth(script)) return;
    {
        const int in = PyDict_Contains(borrow(st().tube).p, script);
        if (in < 0) throw py::error_already_set();
        if (in == 1) return;
    }
    ++st().resolves;
    Ref mod = own(co::call_mod(kWS, "_resolve_projectile_module", {script}));
    Ref l = tube_launch_params(mod.p);
    Ref state = borrow(PyTuple_GET_ITEM(l.p, 0));
    Ref uncached = int_of(kUncached);
    if (rich(state.p, uncached.p, Py_NE)) {
        state_set(borrow(st().tube).p, script, l.p);
        push_slot0_rows_of(script);
    }
}

void push_ammo_row(PyObject* ammo) {
    const std::int64_t row = handle_of(ammo);
    if (row < 0) return;
    // _ammo_launch(ammo)
    Ref state, speed;
    {
        Ref script = ammo_script(ammo);
        Ref l = truth(script.p) ? state_get(borrow(st().tube).p, script.p,
                                            launch(kUncached, 0.0).p)
                                : launch(kUnresolved, 0.0);
        std::vector<Ref> ss = unpack(l.p, 2);
        state = std::move(ss[0]);
        speed = std::move(ss[1]);
    }
    // _ammo_module(ammo, state): the module a kernel SPAWN of this type
    // carries, set before the state that lets the kernel launch.
    Ref cached = int_of(kCached);
    Ref module = borrow(Py_None);
    if (!rich(state.p, cached.p, Py_NE)) module = projectile_module([&] { return ammo_script(ammo); });
    dauntless::host::kbind::set_launch_module(row, module.p);
    set_i(row, cb::Field::ammo_launch_state, state.p);
    if (handle_of(ammo) >= 0) {
        Ref f = own(PyNumber_Float(speed.p));
        set_f(row, cb::Field::ammo_launch_speed, f.p);
    }
}

void push_ammo_body(Host& h, PyObject* ammo) {
    // A type built mid-swap resolves its module now (the window closed
    // first re-pushes every type, this one too).
    if (st().stale) refresh_stale_body(h);
    Ref script = ammo_script(ammo);
    cache_tube(script.p);
    push_ammo_row(ammo);
}

// _push_slot0_row(prop): the template's slot-0 launch as cached now.
void push_slot0_row(PyObject* prop) {
    const std::int64_t row = handle_of(prop);
    if (row < 0) return;
    // _slot0_launch(prop)
    Ref state, speed, module;
    {
        Ref script = slot0_script(prop);
        if (!truth(script.p)) {
            state = int_of(kUnresolved);
            speed = own(PyFloat_FromDouble(0.0));
            module = borrow(Py_None);
        } else {
            Ref dflt = launch(kUncached, 0.0);
            Ref l = state_get(borrow(st().tube).p, script.p, dflt.p);
            std::vector<Ref> ss = unpack(l.p, 2);
            state = std::move(ss[0]);
            speed = std::move(ss[1]);
            Ref cached = int_of(kCached);
            module = rich(state.p, cached.p, Py_EQ)
                         ? projectile_module([&] { return borrow(script.p); })
                         : borrow(Py_None);
        }
    }
    dauntless::host::kbind::set_launch_module(row, module.p);
    Ref f = own(PyNumber_Float(speed.p));
    own(dauntless::host::properties::set_slot0(prop, state.p, f.p));
}

void push_slot0_body(Host&, PyObject* prop) {
    if (!is_weapon_system_property(prop)) return;
    Ref script = slot0_script(prop);
    cache_tube(script.p);
    push_slot0_row(prop);
}

// ── The K1 entry's refresh (_refresh_stale_launches) ──────────────────────

// sys.modules.get(script) (None when absent).
Ref sys_module(PyObject* script) {
    PyObject* mods = PySys_GetObject("modules");  // borrowed
    if (mods == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "lost sys.modules");
        throw py::error_already_set();
    }
    Ref keep = borrow(mods);
    return dict_get(keep.p, script);
}

void refresh_stale_launches_body(Host& h) {
    if (st().stale) refresh_stale_body(h);
    ++st().sites[kCompare];
    // The comparison in dict order, over the entries as they stand (no
    // Python runs in the walk: sys.modules' get of a str).
    std::vector<Ref> stale;
    {
        Ref items = own(PyDict_Items(borrow(st().pulse_modules).p));
        const Py_ssize_t n = PyList_GET_SIZE(items.p);
        for (Py_ssize_t i = 0; i < n; ++i) {
            PyObject* kv = PyList_GET_ITEM(items.p, i);
            Ref script = borrow(PyTuple_GET_ITEM(kv, 0));
            Ref mod = borrow(PyTuple_GET_ITEM(kv, 1));
            Ref cur = sys_module(script.p);
            if (cur.p != mod.p) stale.push_back(std::move(script));
        }
    }
    if (stale.empty()) return;
    for (const Ref& script : stale) {
        state_pop(borrow(st().pulse_modules).p, script.p);
        state_pop(borrow(st().pulse_params).p, script.p);
    }
    Ref stale_set = own(PySet_New(nullptr));
    for (const Ref& script : stale)
        if (PySet_Add(stale_set.p, script.p) < 0) throw py::error_already_set();
    Ref rows = row_objects();
    const Py_ssize_t n = PyList_GET_SIZE(rows.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        Row r = row_at(rows.p, i);
        if (handle_of(r.obj.p) != r.h || !of_kind(r.h, cb::Kind::Subsystem)) continue;
        if (!is_pulse_cannon(r.obj.p)) continue;
        Ref script = module_script(r.obj.p);
        const int in = PySet_Contains(stale_set.p, script.p);
        if (in < 0) throw py::error_already_set();
        if (in == 1) push_pulse(r.obj.p);
    }
}

// reset()'s close: with the mirror live, each live template re-reads the
// cache as it stands (resolving nothing); the window closed after.
void close_window_body(Host& h) {
    if (st().stale) {
        if (dauntless::host::row_register::live()) {
            Ref rows = row_objects();
            const Py_ssize_t n = PyList_GET_SIZE(rows.p);
            for (Py_ssize_t i = 0; i < n; ++i) {
                Row r = row_at(rows.p, i);
                if (of_kind(r.h, cb::Kind::Property) && handle_of(r.obj.p) == r.h &&
                    is_weapon_system_property(r.obj.p))
                    push_slot0_row(r.obj.p);
            }
        }
    }
    st().stale = false;
}

// A cache replaced: the old dict dropped after the state names the new one.
void replace(PyObject** slot, PyObject* fresh) {
    PyObject* old = *slot;
    *slot = fresh;
    Py_DECREF(old);
}

void clear_body() {
    replace(&st().pulse_params, own(PyDict_New()).release());
    replace(&st().pulse_modules, own(PyDict_New()).release());
    replace(&st().tube, own(PyDict_New()).release());
}

using dauntless::host::store_offmain::require_main;  // THE MAIN-THREAD RULE (store_offmain.h)

template <class F>
int c_api(F&& f) {
    PyObject* r = pyhelp::boundary([&]() -> PyObject* {
        f();
        Py_RETURN_NONE;
    });
    if (r == nullptr) return -1;
    Py_DECREF(r);
    return 0;
}

// test_launch_cache(): the state as the read began. Every value copied
// (the scalars, a held reference to each dict) before anything allocates.
py::dict read_state() {
    const bool stale = st().stale;
    const std::int64_t resolves = st().resolves;
    std::int64_t sites[kSiteCount];
    for (int i = 0; i < kSiteCount; ++i) sites[i] = st().sites[i];
    Ref tube = borrow(st().tube);
    Ref params = borrow(st().pulse_params);
    Ref modules = borrow(st().pulse_modules);
    Ref out = own(PyDict_New());
    auto put = [&](const char* k, PyObject* v) {
        if (PyDict_SetItemString(out.p, k, v) < 0) throw py::error_already_set();
    };
    put("tube", own(PyDict_Copy(tube.p)).p);
    put("pulse_params", own(PyDict_Copy(params.p)).p);
    put("pulse_modules", own(PyDict_Copy(modules.p)).p);
    put("stale", stale ? Py_True : Py_False);
    put("resolves", own(PyLong_FromLongLong(resolves)).p);
    Ref s = own(PyDict_New());
    for (int i = 0; i < kSiteCount; ++i)
        if (PyDict_SetItemString(s.p, kSiteNames[i], own(PyLong_FromLongLong(sites[i])).p) < 0)
            throw py::error_already_set();
    put("sites", s.p);
    return py::reinterpret_steal<py::dict>(out.release());
}

void write_state(PyObject* d) {
    auto item = [&](const char* k) -> Ref {
        PyObject* v = PyDict_GetItemString(d, k);  // borrowed
        if (v == nullptr) {
            PyErr_Format(PyExc_KeyError, "test_launch_cache(set=...): %s", k);
            throw py::error_already_set();
        }
        return borrow(v);
    };
    Ref tube = own(PyDict_Copy(item("tube").p));
    Ref params = own(PyDict_Copy(item("pulse_params").p));
    Ref modules = own(PyDict_Copy(item("pulse_modules").p));
    const bool stale = truth(item("stale").p);
    replace(&st().tube, tube.release());
    replace(&st().pulse_params, params.release());
    replace(&st().pulse_modules, modules.release());
    st().stale = stale;
}

}  // namespace

// ── The doors ──────────────────────────────────────────────────────────────

void push_pulse(PyObject* bank) {
    require_main("launch_push_pulse");
    push_pulse_body(ks::host(), bank);
}

void push_ammo(PyObject* ammo) {
    require_main("launch_push_ammo");
    push_ammo_body(ks::host(), ammo);
}

void push_slot0(PyObject* prop) {
    require_main("launch_push_slot0");
    push_slot0_body(ks::host(), prop);
}

void mark_stale() {
    require_main("launch_mark_stale");
    st().stale = true;
}

void refresh_stale() {
    require_main("launch_refresh_stale");
    refresh_stale_body(ks::host());
}

void refresh_stale_launches() {
    require_main("launch_refresh_stale_launches");
    refresh_stale_launches_body(ks::host());
}

void close_window() {
    require_main("launch_close_window");
    close_window_body(ks::host());
}

void clear() {
    require_main("launch_cache_clear");
    clear_body();
}

bool window_open() { return st().stale; }

bool launches_stale() {
    if (st().stale) return true;
    // CPA-66 (T20 slice 20-Xa; 20-I2a review X m3): the lookup of a key that
    // is no exact str runs its __eq__ (Python), which may replace or clear
    // the cache: the dict and each (script, module) pair are HELD across it,
    // and the walk is over a snapshot of the items, never PyDict_Next on a
    // dict that may change under it.
    Ref mods = borrow(st().pulse_modules);
    PyObject* sys_modules = PySys_GetObject("modules");  // borrowed
    if (sys_modules == nullptr || !PyDict_CheckExact(sys_modules)) return true;
    Ref held_sys = borrow(sys_modules);
    Ref items = own(PyDict_Items(mods.p));
    const Py_ssize_t n = PyList_GET_SIZE(items.p);
    for (Py_ssize_t i = 0; i < n; ++i) {
        Ref pair = borrow(PyList_GET_ITEM(items.p, i));
        PyObject* script = PyTuple_GET_ITEM(pair.p, 0);
        PyObject* mod = PyTuple_GET_ITEM(pair.p, 1);
        PyObject* cur = PyDict_GetItemWithError(sys_modules, script);  // borrowed (held)
        if (cur == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            cur = Py_None;
        }
        if (cur != mod) return true;
    }
    return false;
}

int push_pulse_c(PyObject* bank) { return c_api([&] { push_pulse(bank); }); }
int push_ammo_c(PyObject* ammo) { return c_api([&] { push_ammo(ammo); }); }
int push_slot0_c(PyObject* prop) { return c_api([&] { push_slot0(prop); }); }

void install(py::module_& m) {
    m.def("launch_push_pulse", [](py::handle bank) { push_pulse(bank.ptr()); },
          py::arg("bank"),
          "A pulse cannon's projectile module, module_ok, launch_speed and lifetime into its "
          "row (the deleted native_combat.push_pulse_params; the row register and "
          "PulseWeapon.SetProperty call the C directly; launch_cache.h).");
    m.def("launch_push_ammo", [](py::handle ammo) { push_ammo(ammo.ptr()); }, py::arg("ammo"),
          "native_combat.push_ammo_launch (its alias): an ammo type's launch, its script's "
          "cached first (launch_cache.h).");
    m.def("launch_push_slot0", [](py::handle prop) { push_slot0(prop.ptr()); },
          py::arg("prop"),
          "A weapon system template's slot-0 launch, its script's cached first, into its "
          "record (the deleted native_combat.push_slot0_launch; SetTorpedoScript(0, ...) "
          "calls the C directly; launch_cache.h).");
    m.def("launch_mark_stale", [] { mark_stale(); },
          "native_combat.mark_pulse_stale (its alias): THE P6 WINDOW opened.");
    m.def("launch_refresh_stale", [] { refresh_stale(); },
          "native_combat.refresh_stale_pulse_params (its alias): the window closed with every "
          "built bank, ammo type and reachable template re-read.");
    m.def("launch_refresh_stale_launches", [] { refresh_stale_launches(); },
          "The K1 entry's refresh (the deleted native_combat._refresh_stale_launches; the "
          "kernel session's entry calls the C directly): the window closed, "
          "then every pulse module no longer sys.modules' re-read and its cannons re-pushed.");
    m.def("launch_close_window", [] { close_window(); },
          "native_combat.reset's: the window closed with no resolve.");
    m.def("launch_cache_clear", [] { clear(); },
          "weapon_subsystems._reset_projectile_module_cache's: the three caches emptied.");
    m.def("test_launch_cache",
          [](py::object set) -> py::object {
              require_main("test_launch_cache");
              if (set.is_none()) return read_state();
              write_state(set.ptr());
              return py::none();
          },
          py::arg("set") = py::none(),
          "TEST-ONLY: THE LAUNCH CACHE's state {tube, pulse_params, pulse_modules (copies), "
          "stale, resolves, sites}, read before any Python runs; or, with set=, replaced.");
    m.def("test_tube_launch_params",
          [](py::handle mod) {
              return py::reinterpret_steal<py::tuple>(tube_launch_params(mod.ptr()).release());
          },
          py::arg("mod"),
          "TEST-ONLY: tube_launch_params(mod), the launch cache's (launch_cache.h; the deleted "
          "weapon_subsystems.tube_launch_params): a resolved torpedo module's (state, launch "
          "speed).");
}

}  // namespace dauntless::host::launch_cache
