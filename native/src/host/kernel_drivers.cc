// native/src/host/kernel_drivers.cc
//
// THE KERNEL DRIVERS, natively: see kernel_drivers.h. Each body follows the
// Python it replaced (native_combat.k2_phasers / run_k2 / _run_k2 /
// _K2PhaserContext / _kdmg_ctx / _k2_send_present_constants, T20 slice
// 20-I1a) statement for statement (CC-5), the Python callouts in the same
// places relative to the kernels' own C draws (PF-3).
#include "kernel_drivers.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "callout.h"
#include "combat_drain.h"
#include "cxx_errors.h"
#include "dauntless/combat/k0_charging.h"
#include "dauntless/combat/k2_beams.h"
#include "dauntless/combat/mirror.h"
#include "k2_present.h"
#include "kernel_session.h"
#include "launch_cache.h"
#include "part_slots.h"
#include "native_base.h"
#include "store_offmain.h"
#include "dev_log.h"

namespace dauntless::host::kernel_drivers {

namespace {

// The tractor stage's compute timer (compute_kernel; exported below as
// _dauntless_host.TIMER_TRACTORS, which native_combat.TIMER_TRACTORS
// aliases).
constexpr int kTimerTractors = 11;

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace ks = dauntless::host::kernel_session;
namespace co = dauntless::host::callout;

using ks::borrow;
using ks::call;
using ks::call_global;
using ks::global;
using ks::Host;
using ks::lookup_attr;
using ks::own;
using ks::Ref;
using ks::truth;
using ks::with_finally;

constexpr std::int64_t kRefNone = -1;

// `mod.attr`, read now (callout.h): a held reference.
Ref mod_attr(const char* mod, const char* attr) { return own(co::mod_attr(mod, attr)); }

// `mod.fn(*args)`, fn read now (callout.h).
Ref call_mod(const char* mod, const char* fn, std::initializer_list<PyObject*> args) {
    return own(co::call_mod(mod, fn, args));
}

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

Ref int_of(std::int64_t v) { return own(PyLong_FromLongLong(v)); }

// `x` as an int64 (OverflowError / TypeError as PyLong_AsLongLong).
std::int64_t as_i64(PyObject* x) {
    const long long v = PyLong_AsLongLong(x);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return static_cast<std::int64_t>(v);
}

// `a != b`, Python's.
bool ne(PyObject* a, PyObject* b) {
    const int r = PyObject_RichCompareBool(a, b, Py_NE);
    if (r < 0) throw py::error_already_set();
    return r == 1;
}

// `slot(obj)`: obj's Object row handle, or -1 (no row, or a row of another
// kind).
std::int64_t object_slot(PyObject* obj) {
    return dauntless::host::native_base::handle_of(obj, cb::Kind::Object);
}

// ── THE DRIVER HOOKS (TEST ONLY; kernel_drivers.h) ─────────────────────────

// The points' names, in Hook's order (kernel_drivers.h).
constexpr const char* kHookNames[] = {"k2.after_part_resolve", "k2.applier_resolver",
                                      "k2.begin",             "k2.next",
                                      "k2.drain",             "k2.abandon",
                                      "k0.next",              "beam.feed",
                                      "torpedo.feed",         "torpedo.lights",
                                      "k3.next",              "k3.end",
                                      "k3.apply_hits",        "parts.resolve_stale",
                                      "parts.resolve",        "drain.applied"};
static_assert(sizeof(kHookNames) / sizeof(kHookNames[0]) == static_cast<size_t>(Hook::kCount));

PyObject* g_hooks[static_cast<int>(Hook::kCount)] = {};

// ── THE IIDS CACHE (kernel_drivers.h) ──────────────────────────────────────

enum Holder : int { kK2 = 0, kK3 = 1, kBeam = 2, kHolders = 3 };

struct Key {
    bool unsent = true;   // _K2_UNSENT
    py::object ref;       // the cache's weakref.ref, or null: None
    std::int64_t version = -1;
};

struct IidsState {
    py::object ref;   // weakref.ref(the map), or null
    std::int64_t version = -1;
    py::object table;  // {handle: iid}, or null
    std::array<Key, kHolders> sent;
    std::array<std::optional<Key>, kHolders> staged;
};

IidsState& iids() {
    static auto* s = new IidsState();  // never destroyed (no teardown order)
    return *s;
}

int holder_of(int which) {
    if (which < 0 || which >= kHolders) {
        PyErr_Format(PyExc_ValueError, "iids holder %d: 0 (K2), 1 (K3) or 2 (beam)", which);
        throw py::error_already_set();
    }
    return which;
}

// _iids_table(ship_instances): {Object handle: iid} for any mapping of
// ship -> iid, built now (a ship with no Object row left out).
Ref build_table(PyObject* si) {
    Ref table = own(PyDict_New());
    Ref items = own(PyObject_CallMethodNoArgs(si, nm("items")));
    Ref it = own(PyObject_GetIter(items.p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref item(x);
        Ref pair = own(PySequence_Fast(item.p, "cannot unpack non-iterable object"));
        const Py_ssize_t n = PySequence_Fast_GET_SIZE(pair.p);
        if (n != 2) {
            if (n > 2)
                PyErr_SetString(PyExc_ValueError, "too many values to unpack (expected 2)");
            else
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected 2, got %zd)",
                             n);
            throw py::error_already_set();
        }
        PyObject* ship = PySequence_Fast_GET_ITEM(pair.p, 0);
        PyObject* iid = PySequence_Fast_GET_ITEM(pair.p, 1);
        const std::int64_t h = object_slot(ship);
        if (h >= 0) {
            Ref k = int_of(h);
            if (PyDict_SetItem(table.p, k.p, iid) < 0) throw py::error_already_set();
        }
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return table;
}

// _k2_iids(ship_instances): the table cached on (the map, its version).
Ref cached_table(PyObject* si) {
    {
        IidsState& c = iids();
        if (c.ref) {
            PyObject* target = PyWeakref_GetObject(c.ref.ptr());  // borrowed
            if (target == nullptr) throw py::error_already_set();
            if (target == si) {
                Ref cv = int_of(c.version);
                Ref ver = own(PyObject_GetAttr(si, nm("version")));
                const int eq = PyObject_RichCompareBool(cv.p, ver.p, Py_EQ);
                if (eq < 0) throw py::error_already_set();
                if (eq == 1) {
                    IidsState& now = iids();   // re-read: the compare may run Python
                    if (now.table) return borrow(now.table.ptr());
                }
            }
        }
    }
    Ref table = build_table(si);
    Ref ref = own(PyWeakref_NewRef(si, nullptr));
    Ref ver = own(PyObject_GetAttr(si, nm("version")));
    const std::int64_t v = as_i64(ver.p);
    IidsState& c = iids();
    c.ref = py::reinterpret_borrow<py::object>(ref.p);
    c.version = v;
    c.table = py::reinterpret_borrow<py::object>(table.p);
    return table;
}

// The iids part of _K2Context.delta for holder `which`: (table or None,
// send). `si` a TrackedInstances: its cached table, sent when the key
// differs from the one `which` holds (the cache's key staged); None: {}
// sent once (the None key staged) unless `which` holds the None key.
// `stage` false: nothing staged (test_k2_context).
std::pair<Ref, bool> stage(int which, PyObject* si, bool stage = true) {
    if (stage) iids().staged[which].reset();
    if (si != Py_None) {
        Ref table = cached_table(si);
        IidsState& c = iids();
        const Key& sent = c.sent[which];
        const bool differs =
            sent.unsent || sent.ref.ptr() != c.ref.ptr() || sent.version != c.version;
        if (differs && stage) c.staged[which] = Key{false, c.ref, c.version};
        return {std::move(table), differs};
    }
    IidsState& c = iids();
    const Key& sent = c.sent[which];
    if (sent.unsent || sent.ref) {
        if (stage) c.staged[which] = Key{false, py::object(), -1};
        return {borrow(Py_None), true};
    }
    return {borrow(Py_None), false};
}

void commit(int which) {
    IidsState& c = iids();
    if (c.staged[which]) {
        c.sent[which] = *c.staged[which];
        c.staged[which].reset();
    }
}

void unsend(int which) {
    IidsState& c = iids();
    c.sent[which] = Key{};
    c.staged[which].reset();
}

void forget() {
    IidsState& c = iids();
    // Moved out first and dropped at the end, the state already reset:
    // dropping a table or a weak reference may run Python.
    py::object ref = std::move(c.ref), table = std::move(c.table);
    std::array<Key, kHolders> old_sent;
    for (int i = 0; i < kHolders; ++i) {
        old_sent[i] = std::move(c.sent[i]);
        c.sent[i] = Key{};
        c.staged[i].reset();
    }
    c.ref = py::object();
    c.table = py::object();
    c.version = -1;
}

// ── The player and the damage context ──────────────────────────────────────

// `App.Game_GetCurrentGame().GetPlayer()` as _k2_player_handle / _kdmg_ctx
// read it: `import App` (its error propagates), then inside `try ... except
// Exception: player = None` the two hasattr-guarded calls. A held
// reference (None for none).
Ref current_player() {
    Ref app = own(co::module("App"));
    PyObject* fn = nullptr;
    const int has_fn = lookup_attr(app.p, nm("Game_GetCurrentGame"), &fn);
    Ref player;
    if (has_fn >= 0) {
        Ref game;
        if (has_fn == 0) {
            game = borrow(Py_None);
        } else {
            Ref f(fn);
            game = Ref(PyObject_CallNoArgs(f.p));
        }
        if (game.p != nullptr) {
            if (game.p == Py_None) {
                player = borrow(Py_None);
            } else {
                PyObject* gp = nullptr;
                const int has_gp = lookup_attr(game.p, nm("GetPlayer"), &gp);
                if (has_gp == 0) {
                    player = borrow(Py_None);
                } else if (has_gp == 1) {
                    Ref g(gp);
                    player = Ref(PyObject_CallNoArgs(g.p));
                }
            }
        }
    }
    if (player.p == nullptr) {
        if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
        PyErr_Clear();
        player = borrow(Py_None);
    }
    return player;
}

// _k2_player_handle(): combat.shields_block's player, as an Object handle
// (-1: None, or an object with no Object row).
std::int64_t player_handle_now() {
    Ref player = current_player();
    if (player.p == Py_None) return kRefNone;
    const std::int64_t h = object_slot(player.p);
    return h < 0 ? kRefNone : h;
}

// `type(x) in (int, float)`.
bool int_or_float(PyObject* x) { return PyLong_CheckExact(x) || PyFloat_CheckExact(x); }

// _kdmg_ctx(weapon, ship_instances): the kernels' damage context (the
// binding's k2_pulse_ctx keys), computed exactly as the Python did.
Ref kdmg_ctx(PyObject* weapon, PyObject* si) {
    bool ok = true;
    Ref player = current_player();
    // _dmg_handle(player, "Object"): -1 for None, the Object row, else None.
    std::int64_t player_h = kRefNone;
    if (player.p != Py_None) {
        const std::int64_t h = dauntless::host::native_base::handle_of(player.p);
        if (h < 0 || (h >> cb::kHandleKindShift) != static_cast<std::int64_t>(cb::Kind::Object)) {
            ok = false;
            player_h = kRefNone;
        } else {
            player_h = h;
        }
    }
    player = Ref();
    Ref scale = mod_attr("engine.host_loop", "PHASER_INTENSITY_SCALE");
    // intensity = tuple(float(x) for x in scale); a length other than 3 or
    // an item not exactly int / float: TypeError -- caught with ValueError
    // and OverflowError: not ok, (0.0, 0.0, 0.0).
    Ref intensity;
    {
        auto attempt = [&]() -> Ref {
            Ref it = own(PyObject_GetIter(scale.p));
            Ref items = own(PyList_New(0));
            while (PyObject* x = PyIter_Next(it.p)) {
                Ref item(x);
                Ref f = own(PyNumber_Float(item.p));
                if (PyList_Append(items.p, f.p) < 0) throw py::error_already_set();
            }
            if (PyErr_Occurred()) throw py::error_already_set();
            Ref t = own(PyList_AsTuple(items.p));
            bool bad = PyTuple_GET_SIZE(t.p) != 3;
            if (!bad) {
                Ref it2 = own(PyObject_GetIter(scale.p));
                while (PyObject* x = PyIter_Next(it2.p)) {
                    Ref item(x);
                    if (!int_or_float(item.p)) {
                        bad = true;
                        break;
                    }
                }
                if (PyErr_Occurred()) throw py::error_already_set();
            }
            if (bad) {
                PyErr_SetNone(PyExc_TypeError);
                throw py::error_already_set();
            }
            return t;
        };
        try {
            intensity = attempt();
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_TypeError) && !e.matches(PyExc_ValueError) &&
                !e.matches(PyExc_OverflowError))
                throw;
            ok = false;
            intensity = own(Py_BuildValue("(ddd)", 0.0, 0.0, 0.0));
        }
    }
    Ref radius = mod_attr("engine.appc.combat", "PHASER_DEFAULT_DAMAGE_RADIUS");
    Ref phaser_system = mod_attr("engine.appc.weapon_subsystems", "PhaserSystem");
    Ref pp_low = own(PyObject_GetAttr(phaser_system.p, nm("PP_LOW")));
    if (!int_or_float(radius.p) || !PyLong_CheckExact(pp_low.p)) {
        ok = false;
        radius = own(PyFloat_FromDouble(0.0));
        pp_low = int_of(0);
    }
    Ref d = own(PyDict_New());
    auto put = [&](const char* k, PyObject* v) {
        if (PyDict_SetItem(d.p, nm(k), v) < 0) throw py::error_already_set();
    };
    put("ok", ok ? Py_True : Py_False);
    Ref ph = int_of(player_h);
    put("player", ph.p);
    Ref god = call_mod("engine.dev_combat_cheats", "god_mode_active", {});
    put("god_mode", truth(god.p) ? Py_True : Py_False);
    Ref dbl = call_mod("engine.dev_combat_cheats", "double_player_weapons_active", {});
    put("double_damage", truth(dbl.p) ? Py_True : Py_False);
    Ref npc = call_mod("engine.dev_combat_cheats", "disable_npc_shields_active", {});
    put("npc_shields_off", truth(npc.p) ? Py_True : Py_False);
    put("intensity", intensity.p);
    Ref fr = own(PyNumber_Float(radius.p));
    put("default_radius", fr.p);
    put("pp_low", pp_low.p);
    Ref codes = mod_attr("engine.appc.effect_queue", "_HIT_WEAPON_CODES");
    Ref code = own(PyObject_GetItem(codes.p, weapon));
    put("hit_weapon", code.p);
    Ref ids = mod_attr("engine.appc.combat", "_WEAPON_TYPE_IDS");
    Ref id = own(PyObject_GetItem(ids.p, weapon));
    Ref idi = own(PyNumber_Long(id.p));
    put("weapon_hit_type", idi.p);
    put("has_instances", si != Py_None ? Py_True : Py_False);
    return d;
}

// ── The drain's presentation constants (k2_present.h) ──────────────────────

// The constants as last sent (a tuple), or null: unsent.
PyObject* g_present_sent = nullptr;

// _k2_present_constants(): (float(hit_feedback.shield_impact_intensity(
// "phaser")), float(combat.PHASER_DEFAULT_DAMAGE_RADIUS), tuple(float(x) for
// x in host_loop.PHASER_INTENSITY_SCALE), int(hit_feedback.Severity.HULL)).
Ref present_constants() {
    Ref phaser = own(PyUnicode_FromString("phaser"));
    Ref si = call_mod("engine.appc.hit_feedback", "shield_impact_intensity", {phaser.p});
    Ref intensity = own(PyNumber_Float(si.p));
    Ref r = mod_attr("engine.appc.combat", "PHASER_DEFAULT_DAMAGE_RADIUS");
    Ref radius = own(PyNumber_Float(r.p));
    Ref scale_in = mod_attr("engine.host_loop", "PHASER_INTENSITY_SCALE");
    Ref items = own(PyList_New(0));
    {
        Ref it = own(PyObject_GetIter(scale_in.p));
        while (PyObject* x = PyIter_Next(it.p)) {
            Ref item(x);
            Ref f = own(PyNumber_Float(item.p));
            if (PyList_Append(items.p, f.p) < 0) throw py::error_already_set();
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    Ref scale = own(PyList_AsTuple(items.p));
    Ref severity = mod_attr("engine.appc.hit_feedback", "Severity");
    Ref hull = own(PyObject_GetAttr(severity.p, nm("HULL")));
    Ref hull_i = own(PyNumber_Long(hull.p));
    return own(PyTuple_Pack(4, intensity.p, radius.p, scale.p, hull_i.p));
}

// combat_k2_present_constants(*consts).
void send_constants(PyObject* consts) {
    PyObject* scale = PyTuple_GET_ITEM(consts, 2);
    if (PyTuple_GET_SIZE(scale) != 3) {
        PyErr_SetString(PyExc_TypeError,
                        "combat_k2_present_constants(): incompatible function arguments "
                        "(scale must hold 3 floats)");
        throw py::error_already_set();
    }
    std::array<double, 3> s{};
    for (int i = 0; i < 3; ++i) s[i] = ks::as_double(PyTuple_GET_ITEM(scale, i));
    dauntless::host::k2_present::set_constants(ks::as_double(PyTuple_GET_ITEM(consts, 0)),
                                               ks::as_double(PyTuple_GET_ITEM(consts, 1)), s,
                                               as_i64(PyTuple_GET_ITEM(consts, 3)));
}

// _k2_send_present_constants(): sent when they differ from the last sent.
void send_present_constants() {
    Ref consts = present_constants();
    if (g_present_sent == nullptr || ne(consts.p, g_present_sent)) {
        send_constants(consts.p);
        PyObject* old = g_present_sent;
        g_present_sent = consts.release();
        Py_XDECREF(old);
    }
}

// ── The K2 context (_K2PhaserContext.delta) ─────────────────────────────────

// The step's context dict as delta() made it for a fresh _K2PhaserContext
// over `cx_si` (None for a plain mapping): "iids" (when the key differs),
// "npc_shields_off", "player", "planets", "view_offsets".
Ref k2_delta(PyObject* ships, PyObject* cx_si, PyObject* planet_instances, bool do_stage) {
    // THE CONTEXT HEAD (kernel_drivers.h; the beam feed's and K3's too).
    Ref d = context_head(kK2, cx_si, nullptr, do_stage);
    // _view_delta: the viewing set read (its value unused: a fresh context
    // is stale), then the step's sets and their planet rows, then a view
    // offset for -1 and every step set.
    call_mod("engine.systems.frames", "viewing_set", {});
    py::tuple sets_rows = ks::kernel([&] {
        return dauntless::host::kbind::k2_planets(py::handle(ships), py::handle(planet_instances));
    });
    Ref sets = borrow(sets_rows[0].ptr());
    Ref rows = borrow(sets_rows[1].ptr());
    sets_rows = py::tuple();
    if (PyDict_SetItem(d.p, nm("planets"), rows.p) < 0) throw py::error_already_set();
    Ref offsets = own(PyDict_New());
    Ref none_h = int_of(kRefNone);
    if (PyDict_SetItem(offsets.p, none_h.p, Py_None) < 0) throw py::error_already_set();
    Ref it = own(PyObject_GetIter(sets.p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref item(x);
        Ref pair = own(PySequence_Fast(item.p, "cannot unpack non-iterable object"));
        if (PySequence_Fast_GET_SIZE(pair.p) != 2) {
            PyErr_SetString(PyExc_ValueError, "a step set is (handle, set)");
            throw py::error_already_set();
        }
        PyObject* h = PySequence_Fast_GET_ITEM(pair.p, 0);
        PyObject* p_set = PySequence_Fast_GET_ITEM(pair.p, 1);
        Ref off = call_mod("engine.systems.frames", "view_offset", {p_set});
        if (PyDict_SetItem(offsets.p, h, off.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (PyDict_SetItem(d.p, nm("view_offsets"), offsets.p) < 0) throw py::error_already_set();
    return d;
}

// ── The refusal lines (Ruling T20-6 I1-3) ───────────────────────────────────

// What each K2 refusal means, and its outcome (k2_beams.h REFUSALS).
constexpr Text kK2Text[] = {
    {"unslotted_ship", "a ship with no mirror row -- its beam step skipped"},
    {"not_ship_class", "a ship that is not a ShipClass -- its beam step skipped"},
    {"part_stale",
     "a posed part slot the walk reads is stale -- that ship's or bank's beam step skipped"},
    {"stale_row",
     "a row the walk reads is gone or unnamed -- that ship's or bank's beam step skipped"},
    {"stub_or_unplaced",
     "a ship or target with no placed transform -- that ship's or bank's beam step skipped"},
    {"gate",
     "a phaser system whose offline gate the mirror cannot read -- its ship's beam step "
     "skipped"},
    {"other",
     "a phaser system or bank the walk cannot read -- that ship's or bank's beam step "
     "skipped"},
    {"system_stop",
     "an offline phaser system with a child the walk cannot stop -- its ship's beam step "
     "skipped"},
    {"bank_stop", "a firing bank whose stop the walk cannot log -- the bank skipped"},
    {"can_detect", "a sensor question the mirror cannot answer -- not detected, the bank stops"},
    {"aim_point", "an aim point the mirror cannot read -- the bank does not fire"},
    {"shields_block", "a target's shields the mirror cannot read -- the bank does not fire"},
    {"bubble", "a shield bubble the mirror cannot compute -- the pulse misses"},
    {"resolve_hit", "a hit point the mirror cannot trace -- the pulse misses"},
    {"blocker", "a beam blocker the mirror cannot decide -- the beam is unblocked"},
    {"pulse_context", "a damage context the mirror cannot hold -- the pulse is not applied"},
    {"pulse_unrepresentable",
     "a target the mirror cannot name whole -- the pulse is not applied"},
    {"pulse_level", "a phaser power level with no intensity -- the pulse is not applied"},
    {"pulse_fallback", "a hit the native damage chain cannot apply -- the pulse is not applied"},
    // The drain's (k2_present.h; E1 review M2), named by combat_k2_drain.
    {"k2_present_unpresentable",
     "a resting contact the drain cannot present (its shields unknown, a power level with no "
     "intensity, an instance with no view offset) -- nothing is drawn for it"},
};

// `table.get(name, name)`, as a new str (kernel_drivers.h's text_of).
template <size_t N>
Ref text_of(const Text (&table)[N], PyObject* name) {
    return dauntless::host::kernel_drivers::text_of(table, N, name);
}

// _k2_log_refusals(names): one line each through THE ONCE TABLE (dev_log.h).
void k2_log_refusals(Host& h, PyObject* names) {
    Ref it = own(PyObject_GetIter(names));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref name(x);
        Ref key = own(Py_BuildValue("(sO)", "k2_refusal", name.p));
        Ref text = text_of(kK2Text, name.p);
        Ref msg = own(PyUnicode_FromFormat("phasers: %S this tick (k2_refusal %S)", text.p, name.p));
        if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

// ── The compute row (native_combat._compute_taken) ──────────────────────────

// _compute_taken(k): the kernel's compute, to the scope open around it:
// `_compute_record(k, _prof.open_scope(), ms, n)`, whose `if n and
// _prof._enabled` is read here first (k1session's compute_exit's form).
void compute_taken(Host& h, int k) {
    const ks::ComputeTaken t = ks::compute_take(k);
    Ref prof = own(PyImport_ImportModule("engine.core.frame_profiler"));
    Ref where = own(PyObject_CallMethodNoArgs(prof.p, nm("open_scope")));
    if (t.calls != 0 && !ks::profiler_off(h)) ks::compute_record(h, k, where.p, t.ms, t.calls);
}

// ── The K2 run (run_k2 / _run_k2) ───────────────────────────────────────────

// The open K2 session's pins (TEST ONLY readers: test_k2_session_pin), held
// while the run is.
PyObject* g_k2_pins = nullptr;

int64_t g_resolve_k2 = 0;    // test_part_resolve_sites()["k2"]
int64_t g_resolve_beam = 0;  // test_part_resolve_sites()["beam_feed"]
int64_t g_resolve_step_scan = 0;  // test_part_resolve_sites()["step_scan"]
int64_t g_resolve_k1_entry = 0;  // test_part_resolve_sites()["k1_entry"]

// combat_k2_next(), or the armed "k2.next" fn.
Ref k2_next_rec() {
    if (Ref f = armed(Hook::K2Next); f.p != nullptr) return call(f.p, {});
    py::tuple r = ks::kernel([] { return dauntless::host::kbind::k2_next(); });
    return Ref(r.release().ptr());
}

Ref k2_drain_fresh() {
    if (Ref f = armed(Hook::K2Drain); f.p != nullptr) return call(f.p, {});
    py::list r = ks::kernel([] { return dauntless::host::kbind::k2_drain(); });
    return Ref(r.release().ptr());
}

void k2_abandon_now() {
    if (Ref f = armed(Hook::K2Abandon); f.p != nullptr) {
        call(f.p, {});
        return;
    }
    ks::kernel([] { dauntless::host::kbind::k2_abandon(); });
}

// _run_k2's body (inside the session's deferral).
void run_k2_body(Host& h) {
    Ref pins = own(PyDict_New());
    PyObject* outer_pins = g_k2_pins;
    g_k2_pins = Py_NewRef(pins.p);
    struct PinsBack {
        PyObject* outer;
        ~PinsBack() {
            PyObject* mine = g_k2_pins;
            g_k2_pins = outer;
            Py_XDECREF(mine);
        }
    } pins_back{outer_pins};
    Ref prev;
    bool have_prev = false;
    try {
        Ref resolver;
        if (Ref f = armed(Hook::K2ApplierResolver); f.p != nullptr)
            resolver = call(f.p, {});
        else
            resolver = borrow(Py_None);
        Ref ctx = own(PyTuple_Pack(2, pins.p, resolver.p));
        resolver = Ref();
        prev = ks::set_applier(ctx.p);
        have_prev = true;
        Ref rec = k2_next_rec();
        if (ks::kernel([] { return dauntless::host::kbind::k2_take_hits(); }) != 0)
            call_mod("engine.core.step_memo", "forget_tables", {});
        Ref kind = own(PySequence_GetItem(rec.p, 0));
        Ref done = int_of(static_cast<std::int64_t>(cb::K2Kind::DONE));
        if (ne(kind.p, done.p)) {
            PyErr_Format(PyExc_RuntimeError, "combat K2: unknown record %R", rec.p);
            throw py::error_already_set();
        }
        Ref refused = own(PySequence_GetItem(rec.p, 1));
        if (truth(refused.p)) k2_log_refusals(h, refused.p);
        Ref fresh = k2_drain_fresh();
        if (truth(fresh.p)) k2_log_refusals(h, fresh.p);
        ks::kernel([] { dauntless::host::kbind::k2_end(); });
    } catch (...) {
        py::error_already_set err = ks::caught();
        try {
            if (ks::kernel([] { return dauntless::host::kbind::k2_open(); })) k2_abandon_now();
            // A raise in the walk's delivery lost the record: every reason
            // counted so far, logged once each. Never masks `err`.
            try {
                py::dict counts = ks::kernel([] { return dauntless::host::kbind::k2_counts(); });
                Ref names = own(PyList_New(0));
                for (auto kv : py::reinterpret_borrow<py::dict>(counts["k2_refusals"])) {
                    if (truth(kv.second.ptr()) &&
                        PyList_Append(names.p, kv.first.ptr()) < 0)
                        throw py::error_already_set();
                }
                if (truth(py::object(counts["k2_present_unpresentable"]).ptr())) {
                    Ref u = own(PyUnicode_FromString("k2_present_unpresentable"));
                    if (PyList_Append(names.p, u.p) < 0) throw py::error_already_set();
                }
                k2_log_refusals(h, names.p);
            } catch (py::error_already_set& x) {
                if (!x.matches(PyExc_Exception)) throw;
            }
        } catch (py::error_already_set& x) {
            ks::chain(x, err);
            err = x;
        }
        if (have_prev) {
            try {
                ks::set_applier(prev.p);
            } catch (py::error_already_set& y) {
                ks::chain(y, err);
                err = y;
            }
        }
        throw err;
    }
    ks::set_applier(prev.p);
}

// ── The K2 step (k2_phasers) ────────────────────────────────────────────────

PyObject* k2_phasers(PyObject* ships, double dt, PyObject* si, PyObject* planet_instances) {
    dauntless::host::store_offmain::require_main("combat_k2_phasers");
    Host& h = ks::host();
    ks::require_configured(h);                            // 1
    // 2: THE DRAIN, its C (combat_drain.h; T20 slice 20-F2: no longer
    // native_combat.drain by name).
    dauntless::host::combat_drain::drain(dauntless::host::combat_drain::Site::K2, false);
    own(co::module("engine.host_loop"));                  // 3
    Ref handles = own(dauntless::host::kbind::k2_ship_handles(ships));   // 4
    // 5: THE P6 WINDOW closed (the launch cache's, launch_cache.h; T20 slice
    // 20-I2a: no longer native_combat._pulse_stale and
    // refresh_stale_pulse_params by name).
    if (dauntless::host::launch_cache::window_open()) dauntless::host::launch_cache::refresh_stale();
    resolve_stale_parts(ResolveSite::K2, ships);          // 6
    if (Ref f = armed(Hook::K2AfterPartResolve); f.p != nullptr) call(f.p, {});
    send_present_constants();                             // 7
    bool plain = false;                                   // 8
    if (si != Py_None) {
        Ref tracked = mod_attr("engine.core.tracked_instances", "TrackedInstances");
        plain = reinterpret_cast<PyObject*>(Py_TYPE(si)) != tracked.p;
    }
    Ref ctx = k2_delta(ships, plain ? Py_None : si, planet_instances, true);   // 9
    if (plain) {                                          // 10
        Ref table = build_table(si);
        if (PyDict_SetItem(ctx.p, nm("iids"), table.p) < 0) throw py::error_already_set();
    }
    {                                                     // 11
        Ref hio = mod_attr("engine.host_io", "_h");
        if (PyDict_SetItem(ctx.p, nm("trace"), hio.p != Py_None ? Py_True : Py_False) < 0)
            throw py::error_already_set();
    }
    {                                                     // 12
        Ref phaser = own(PyUnicode_FromString("phaser"));
        Ref pulse = kdmg_ctx(phaser.p, si);
        if (PyDict_SetItem(ctx.p, nm("pulse"), pulse.p) < 0) throw py::error_already_set();
    }
    const double now = ks::weapons_now(h);                // 13
    const bool use_memo = ks::memo_active(h);
    const double drift = ks::drift_now(h);
    if (Ref f = armed(Hook::K2Begin); f.p != nullptr) {   // 14
        Ref dt_o = own(PyFloat_FromDouble(dt));
        Ref now_o = own(PyFloat_FromDouble(now));
        Ref drift_o = own(PyFloat_FromDouble(drift));
        call(f.p, {handles.p, dt_o.p, now_o.p, use_memo ? Py_True : Py_False, drift_o.p, ctx.p});
    } else {
        std::vector<std::int64_t> hv = py::cast<std::vector<std::int64_t>>(py::handle(handles.p));
        py::dict cd = py::reinterpret_borrow<py::dict>(ctx.p);
        ks::kernel([&] {
            dauntless::host::kbind::k2_begin(std::move(hv), dt, now, use_memo, drift, cd);
        });
    }
    if (plain)                                            // 15
        unsend(kK2);
    else
        commit(kK2);
    with_finally(                                         // 16
        [&] { ks::session(h, [&] { run_k2_body(h); return Ref(); }); },
        [&] { compute_taken(h, 2); });
    Py_RETURN_TRUE;
}

// ── The K0 step (k0_weapons / run_k0 / _run_k0) ─────────────────────────────

// What each K0 refusal means (k0_charging.h REFUSALS).
constexpr Text kK0Text[] = {
    {"no_row", "a ship with no mirror row"},
    {"not_weapon_system", "a ship whose weapon group the mirror cannot read"},
    {"stale_row", "a weapon whose row is gone"},
    {"slot_heal", "a torpedo tube whose slot lists disagree with its capacity"},
    {"power_level", "a phaser bank whose power level names no discharge entry"},
    {"parent", "a weapon whose parent system the mirror cannot read"},
    {"unrepresentable",
     "a weapon the mirror cannot name (an unnamed child, property or ammo row)"},
    {"unknown_kind", "a weapon of no kind the kernel steps"},
};

// _k0_log_refusals(names): one line each through THE ONCE TABLE (dev_log.h).
void k0_log_refusals(Host& h, PyObject* names) {
    Ref it = own(PyObject_GetIter(names));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref name(x);
        Ref key = own(Py_BuildValue("(sO)", "k0_refusal", name.p));
        Ref text = text_of(kK0Text, name.p);
        Ref msg = own(PyUnicode_FromFormat(
            "charging: %S -- not charged or reloaded this tick (k0_refusal %S)", text.p, name.p));
        if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

// combat_k0_next(), or the armed "k0.next" fn.
Ref k0_next_rec() {
    if (Ref f = armed(Hook::K0Next); f.p != nullptr) return call(f.p, {});
    py::tuple r = ks::kernel([] { return dauntless::host::kbind::k0_next(); });
    return Ref(r.release().ptr());
}

// _run_k0's body (inside the session's deferral). K0 writes the rows only
// and its queue entries name rows by handle: no applier context.
void run_k0_body(Host& h) {
    try {
        // Where `_k0_done()` was looked up, inside the try (a raise there is
        // the session's abandon): THE FAULT SEAM's point.
        ks::kernel([] { dauntless::host::cxx_errors::fault_point("k0.after_begin"); });
        Ref done = int_of(static_cast<std::int64_t>(cb::K0Kind::DONE));
        Ref rec = k0_next_rec();
        Ref kind = own(PySequence_GetItem(rec.p, 0));
        if (ne(kind.p, done.p)) {
            PyErr_Format(PyExc_RuntimeError, "combat K0: unknown record %R", rec.p);
            throw py::error_already_set();
        }
        ks::kernel([] { dauntless::host::kbind::k0_end(); });
        Ref refused = own(PySequence_GetItem(rec.p, 1));
        if (truth(refused.p)) k0_log_refusals(h, refused.p);
    } catch (...) {
        py::error_already_set err = ks::caught();
        try {
            if (ks::kernel([] { return dauntless::host::kbind::k0_open(); }))
                ks::kernel([] { dauntless::host::kbind::k0_abandon(); });
            // Every reason counted so far, logged once each; never masks
            // `err`.
            try {
                py::dict counts = ks::kernel([] { return dauntless::host::kbind::k0_counts(); });
                Ref names = own(PyList_New(0));
                for (auto kv : py::reinterpret_borrow<py::dict>(counts["k0_refusals"])) {
                    if (truth(kv.second.ptr()) && PyList_Append(names.p, kv.first.ptr()) < 0)
                        throw py::error_already_set();
                }
                k0_log_refusals(h, names.p);
            } catch (py::error_already_set& x) {
                if (!x.matches(PyExc_Exception)) throw;
            }
        } catch (py::error_already_set& x) {
            ks::chain(x, err);
            err = x;
        }
        throw err;
    }
}

// k0_weapons(ships, dt).
void k0_weapons(PyObject* ships_in, double dt) {
    dauntless::host::store_offmain::require_main("combat_k0_weapons");
    Host& h = ks::host();
    ks::require_configured(h);
    // A session start (ruling R2): THE DRAIN, its C (combat_drain.h; T20
    // slice 20-F2).
    dauntless::host::combat_drain::drain(dauntless::host::combat_drain::Site::K0, false);
    Ref ships = PyList_CheckExact(ships_in) ? borrow(ships_in) : own(PySequence_List(ships_in));
    // The clock every tube of this step reads (WSM D5): ONE read, Python's
    // own weapon_subsystems._game_time (its failure is its 0.0 and its log).
    Ref now_o = call_mod("engine.appc.weapon_subsystems", "_game_time", {});
    const double now = ks::as_double(now_o.p);
    ks::kernel([&] { dauntless::host::kbind::k0_begin(py::handle(ships.p), dt, now); });
    with_finally([&] { ks::session(h, [&] { run_k0_body(h); return Ref(); }); },
                 [&] { compute_taken(h, 0); });
}

// ── The tractor force step (tractor_force_step) ─────────────────────────────

// tractor_force_step(ships, dt).
void tractor_step(PyObject* ships, double dt) {
    dauntless::host::store_offmain::require_main("combat_tractor_force");
    Host& h = ks::host();
    ks::require_configured(h);
    std::optional<std::vector<std::int64_t>> handles;
    std::int64_t row_less = 0;
    if (ships != Py_None) {
        handles.emplace();
        Ref it = own(PyObject_GetIter(ships));
        while (PyObject* x = PyIter_Next(it.p)) {
            Ref ship(x);
            // `_h.handle_of(ship) if hasattr(ship, "__dict__") else None`
            PyObject* dict = nullptr;
            const int has_dict = lookup_attr(ship.p, nm("__dict__"), &dict);
            if (has_dict < 0) throw py::error_already_set();
            Py_XDECREF(dict);
            const std::int64_t hd = has_dict == 1 ? object_slot(ship.p) : -1;
            if (hd < 0) {
                // getattr(ship, "GetTractorBeamSystem", None) is not None
                PyObject* tb = nullptr;
                const int has_tb = lookup_attr(ship.p, nm("GetTractorBeamSystem"), &tb);
                if (has_tb < 0) throw py::error_already_set();
                const bool counted = has_tb == 1 && tb != Py_None;
                Py_XDECREF(tb);
                if (counted) ++row_less;
                continue;
            }
            handles->push_back(hd);
        }
        if (PyErr_Occurred()) throw py::error_already_set();
    }
    py::tuple r = with_finally(
        [&] {
            return ks::kernel(
                [&] { return dauntless::host::kbind::tractor_force_step(handles, dt); });
        },
        [&] { ks::site_compute_taken(h, kTimerTractors); });
    const bool skipped = truth(py::object(r[3]).ptr());
    const std::int64_t native_row_less = as_i64(py::object(r[4]).ptr());
    r = py::tuple();
    Ref why = own(PyUnicode_FromString("tractor_row"));
    Ref msg = own(PyUnicode_FromString("a ship with no mirror row: its tractor moves nothing"));
    for (std::int64_t i = 0; i < row_less + native_row_less; ++i) ks::k1_no_fire(why.p, msg.p);
    if (skipped) {
        Ref key = own(PyUnicode_FromString("tractor_force_skipped"));
        Ref text = own(PyUnicode_FromString("a tractor the mirror cannot name moved nothing"));
        if (dauntless::host::dev_log::log_once(key.p, text.p) < 0) throw py::error_already_set();
    }
}

// ── The bindings ────────────────────────────────────────────────────────────

// test_set_driver_hook(point, fn): the fn armed before (None for none).
py::object set_driver_hook(py::object point, py::object fn) {
    dauntless::host::store_offmain::require_main("test_set_driver_hook");
    if (point.is_none()) {
        for (PyObject*& f : g_hooks) Py_CLEAR(f);
        return py::none();
    }
    const std::string p = point.cast<std::string>();
    for (int i = 0; i < static_cast<int>(Hook::kCount); ++i) {
        if (p == kHookNames[i]) {
            PyObject* old = g_hooks[i];
            g_hooks[i] = fn.is_none() ? nullptr : Py_NewRef(fn.ptr());
            return old != nullptr ? py::reinterpret_steal<py::object>(old)
                                  : py::object(py::none());
        }
    }
    throw py::value_error("test_set_driver_hook: no point named '" + p + "'");
}

py::object as_obj(Ref r) { return py::reinterpret_steal<py::object>(r.release()); }

// test_iids_state(set=None): {"cache_version", "k2_sent", "k3_sent",
// "beam_sent"}: a sent key as its version (-1: the None key), None: UNSENT.
py::dict iids_state(py::object set) {
    if (!set.is_none()) {
        dauntless::host::store_offmain::require_main("test_iids_state");
        py::dict s = set.cast<py::dict>();
        IidsState& c = iids();
        if (s.contains("cache_version")) c.version = s["cache_version"].cast<std::int64_t>();
        const char* keys[kHolders] = {"k2_sent", "k3_sent", "beam_sent"};
        for (int i = 0; i < kHolders; ++i) {
            if (!s.contains(keys[i])) continue;
            py::object v = s[keys[i]];
            c.sent[i] = v.is_none() ? Key{} : Key{false, py::object(), v.cast<std::int64_t>()};
        }
    }
    // The record copied before anything is allocated (CPA-66: an allocation
    // may collect, and a collection's callbacks may write the state).
    std::int64_t version = 0;
    std::array<std::optional<std::int64_t>, kHolders> sent;
    {
        const IidsState& c = iids();
        version = c.version;
        for (int i = 0; i < kHolders; ++i)
            if (!c.sent[i].unsent) sent[i] = c.sent[i].version;
    }
    py::dict d;
    d["cache_version"] = version;
    const char* keys[kHolders] = {"k2_sent", "k3_sent", "beam_sent"};
    for (int i = 0; i < kHolders; ++i)
        d[keys[i]] = sent[i] ? py::object(py::int_(*sent[i])) : py::object(py::none());
    return d;
}

}  // namespace

void install(py::module_& m) {
    // The compute timers' indices (compute_kernel; T20 slice 20-Z: native_
    // combat's TIMER_* names are these).
    m.attr("TIMER_CLOAK") = 7;
    m.attr("TIMER_WARP_STATES") = 8;
    m.attr("TIMER_NEBULA") = 9;
    m.attr("TIMER_RADIATION") = 10;
    m.attr("TIMER_TRACTORS") = kTimerTractors;
    m.attr("TIMER_COLLISIONS") = 12;
    m.attr("TIMER_PROX_REPORT") = 13;
    m.def("combat_site_compute_taken",
          [](int k) {
              // THE MAIN-THREAD RULE first (CPA-53; final review I1): the
              // compute timer is taken and the profiler rows written.
              dauntless::host::store_offmain::require_main("combat_site_compute_taken");
              ks::site_compute_taken(ks::host(), k);
          },
          py::arg("k"),
          "An environment stage's binding call is over (or raised): its released compute, "
          "timer k (7-13), to the frame profiler under the stage's home scope, else "
          "`<row>@<scope>` (kernel_session.h; native_combat.site_compute_taken is this).");
    m.def("combat_compute_forget", [] { ks::compute_forget(); },
          "reset()'s: compute timers 0-4 and 7-13 drained and THE K1 COMPUTE STACK emptied "
          "(kernel_session.h). Main thread only.");
    m.def("test_k1_compute",
          [](bool enter, std::optional<std::pair<double, std::int64_t>> take) {
              dauntless::host::store_offmain::require_main("test_k1_compute");
              std::optional<ks::ComputeTaken> t;
              if (take) t = ks::ComputeTaken{take->first, take->second};
              ks::test_k1_compute(enter, t);
          },
          py::arg("enter"), py::arg("take") = py::none(),
          "TEST ONLY: a K1 session's compute enter (True) or exit, its timer's take "
          "replaced by (ms, calls) for that one call when given (kernel_session.h).");
    m.def("test_k1_compute_stack", [] { return ks::k1_compute_stack(); },
          "TEST ONLY: THE K1 COMPUTE STACK, [(scope, ms, calls)] per open K1 session.");
    m.def("combat_k0_weapons",
          [](py::handle ships, double dt) { k0_weapons(ships.ptr(), dt); }, py::arg("ships"),
          py::arg("dt"),
          "native_combat.k0_weapons (its alias): host_loop._advance_weapons(ships, dt) through "
          "K0 as one native call. native/src/host/kernel_drivers.h, THE K0 STEP.");
    m.def("combat_tractor_force",
          [](py::handle ships, double dt) { tractor_step(ships.ptr(), dt); }, py::arg("ships"),
          py::arg("dt"),
          "native_combat.tractor_force_step (its alias): one step of the tractor force, as one "
          "native call. native/src/host/kernel_drivers.h, THE TRACTOR STEP.");
    m.def("combat_k2_phasers",
          [](py::handle ships, double dt, py::handle si, py::handle planet_instances) {
              PyObject* r = k2_phasers(ships.ptr(), dt, si.ptr(), planet_instances.ptr());
              return py::reinterpret_steal<py::object>(r);
          },
          py::arg("ships"), py::arg("dt"), py::arg("ship_instances"),
          py::arg("planet_instances") = py::none(),
          "native_combat.k2_phasers (its alias): host_loop's `cb.phasers` step through K2 as "
          "one native call -- always True (every ship stepped, or refused). "
          "native/src/host/kernel_drivers.h, THE K2 STEP.");
    m.def("combat_kdmg_ctx",
          [](py::handle weapon, py::handle si) { return as_obj(kdmg_ctx(weapon.ptr(), si.ptr())); },
          py::arg("weapon"), py::arg("ship_instances"),
          "The kernels' damage context for a `weapon` (\"phaser\" / \"torpedo\") step: the "
          "dict K2's \"pulse\" and K3's apply_hits read (native_combat._kdmg_ctx's).");
    m.def("test_kdmg_ctx",
          [](py::handle weapon, py::handle si) { return as_obj(kdmg_ctx(weapon.ptr(), si.ptr())); },
          py::arg("weapon"), py::arg("ship_instances"),
          "TEST-ONLY: combat_kdmg_ctx's dict, for the tests that pin its keys.");
    m.def("combat_player_handle", [] { return player_handle_now(); },
          "combat.shields_block's player as an Object handle: -1 for None or an object with "
          "no Object row (App.Game_GetCurrentGame().GetPlayer(), any Exception -> None).");
    m.def("combat_k2_present_forget",
          [] {
              dauntless::host::store_offmain::require_main("combat_k2_present_forget");
              PyObject* old = g_present_sent;
              g_present_sent = nullptr;
              Py_XDECREF(old);
          },
          "The drain's presentation constants as last sent forgotten: the next K2 step sends "
          "them (native_combat.reset).");
    m.def("combat_iids_table",
          [](py::handle si) {
              dauntless::host::store_offmain::require_main("combat_iids_table");
              return as_obj(cached_table(si.ptr()));
          },
          py::arg("ship_instances"),
          "{Object handle: iid} for a TrackedInstances, cached on (the map, its version), "
          "weakly (THE IIDS CACHE).");
    m.def("combat_iids_build",
          [](py::handle si) { return as_obj(build_table(si.ptr())); }, py::arg("ship_instances"),
          "{Object handle: iid} for any mapping of ship -> iid, built now (uncached).");
    m.def("combat_iids_stage",
          [](int which, py::handle si) {
              dauntless::host::store_offmain::require_main("combat_iids_stage");
              auto [table, send] = stage(holder_of(which), si.ptr());
              return py::make_tuple(as_obj(std::move(table)), send);
          },
          py::arg("which"), py::arg("ship_instances"),
          "_K2Context.delta's iids part for holder `which` (0 K2, 1 K3, 2 beam): (table or "
          "None, send); the key to commit staged (THE IIDS CACHE).");
    m.def("combat_iids_commit",
          [](int which) {
              dauntless::host::store_offmain::require_main("combat_iids_commit");
              commit(holder_of(which));
          },
          py::arg("which"), "The holder took the last staged table: its key is the staged one.");
    m.def("combat_iids_unsend",
          [](int which) {
              dauntless::host::store_offmain::require_main("combat_iids_unsend");
              unsend(holder_of(which));
          },
          py::arg("which"), "The holder's key UNSENT: its table is sent again next time.");
    m.def("combat_iids_forget",
          [] {
              dauntless::host::store_offmain::require_main("combat_iids_forget");
              forget();
          },
          "The iids cache emptied and every holder's key UNSENT (native_combat.reset, "
          "forget_rows: every handle changed).");
    m.def("test_set_driver_hook", &set_driver_hook, py::arg("point") = py::none(),
          py::arg("fn") = py::none(),
          "TEST-ONLY: arm a driver hook point with fn (None disarms; no point: every one); "
          "returns the fn armed before (None). kernel_drivers.h, THE DRIVER HOOKS.");
    m.def("test_k2_context",
          [](py::handle ships, py::handle si, py::handle planet_instances) {
              // It fills THE IIDS CACHE (cached_table): a writer.
              dauntless::host::store_offmain::require_main("test_k2_context");
              return as_obj(k2_delta(ships.ptr(), si.ptr(), planet_instances.ptr(), false));
          },
          py::arg("ships"), py::arg("ship_instances"), py::arg("planet_instances"),
          "TEST-ONLY: the context K2 would build for these (iids, npc_shields_off, player, "
          "planets, view_offsets), no key staged or committed.");
    m.def("test_k2_present_constants", [] { return as_obj(present_constants()); },
          "TEST-ONLY: the drain's presentation constants as the K2 step reads them now.");
    m.def("test_k2_session_pin",
          [](py::handle obj) {
              dauntless::host::store_offmain::require_main("test_k2_session_pin");
              const std::int64_t h = dauntless::host::native_base::handle_of(obj.ptr());
              Ref k = h < 0 ? Ref() : int_of(h);
              // The open run's pin set, read after the allocation (CPA-66).
              if (g_k2_pins == nullptr) throw py::value_error("no K2 run is open");
              if (h < 0) return;
              if (PyDict_SetItem(g_k2_pins, k.p, obj.ptr()) < 0) throw py::error_already_set();
          },
          py::arg("obj"),
          "TEST-ONLY: pin `obj` in the open K2 run's pin set (walk.pin's), so the applier "
          "context's resolver answers it.");
    m.def("test_iids_state", &iids_state, py::arg("set") = py::none(),
          "TEST-ONLY: THE IIDS CACHE's version and each holder's sent key (a version, -1 the "
          "None key, None UNSENT); `set` writes those named first.");
    m.def("test_part_resolve_sites",
          [] {
              // The counters copied before anything is allocated (CPA-66).
              const std::int64_t k2 = g_resolve_k2, beam = g_resolve_beam,
                                 scan = g_resolve_step_scan, k1 = g_resolve_k1_entry;
              py::dict d;
              d["k2"] = k2;
              d["beam_feed"] = beam;
              d["step_scan"] = scan;
              d["k1_entry"] = k1;
              return d;
          },
          "TEST-ONLY: how often each native driver made its step-boundary part resolve: "
          "{\"k2\": n, \"beam_feed\": n, \"step_scan\": n, \"k1_entry\": n}, since the "
          "process started.");
}

// ── Shared with the render feeds (kernel_drivers.h) ─────────────────────────

Ref armed(Hook p) {
    PyObject* f = g_hooks[static_cast<int>(p)];
    return f != nullptr ? borrow(f) : Ref();
}

std::pair<Ref, bool> iids_stage(int which, PyObject* si) { return stage(holder_of(which), si); }

void iids_commit(int which) { commit(holder_of(which)); }

void iids_unsend(int which) { unsend(holder_of(which)); }

Ref iids_build(PyObject* si) { return build_table(si); }

std::int64_t player_handle() { return player_handle_now(); }

void resolve_stale_parts(ResolveSite site, PyObject* ships) {
    if (site == ResolveSite::K2)
        ++g_resolve_k2;
    else if (site == ResolveSite::BeamFeed)
        ++g_resolve_beam;
    else if (site == ResolveSite::StepScan)
        ++g_resolve_step_scan;
    else
        ++g_resolve_k1_entry;
    if (Ref f = armed(Hook::PartsResolveStale); f.p != nullptr) {
        call(f.p, {ships});
        return;
    }
    dauntless::host::part_slots::resolve_stale_parts(ships);
}

}  // namespace dauntless::host::kernel_drivers

namespace dauntless::host::kernel_session {

void resolve_stale_from_entry(PyObject* ships) {
    dauntless::host::kernel_drivers::resolve_stale_parts(
        dauntless::host::kernel_drivers::ResolveSite::K1Entry, ships);
}

}  // namespace dauntless::host::kernel_session

namespace dauntless::host::kernel_drivers {

Ref damage_ctx(PyObject* weapon, PyObject* si) { return kdmg_ctx(weapon, si); }

void report_compute(Host& h, int k) { compute_taken(h, k); }

Ref context_head(int which, PyObject* cx_si, Ref* table_out, bool do_stage) {
    which = holder_of(which);
    Ref d = own(PyDict_New());
    if (cx_si != Py_None) {
        Ref ver = own(PyObject_GetAttr(cx_si, nm("version")));
        Ref unset_version = int_of(-1);
        if (ne(ver.p, unset_version.p)) {
            auto [table, send] = stage(which, cx_si, do_stage);
            if (send && PyDict_SetItem(d.p, nm("iids"), table.p) < 0)
                throw py::error_already_set();
            if (table_out != nullptr) *table_out = std::move(table);
        }
    } else {
        auto [none, send] = stage(which, Py_None, do_stage);
        if (send) {
            Ref empty = own(PyDict_New());
            if (PyDict_SetItem(d.p, nm("iids"), empty.p) < 0) throw py::error_already_set();
        }
    }
    Ref cheat_v = call_mod("engine.dev_combat_cheats", "disable_npc_shields_active", {});
    const bool cheat = truth(cheat_v.p);
    cheat_v = Ref();
    const std::int64_t player = cheat ? player_handle_now() : kRefNone;
    if (PyDict_SetItem(d.p, nm("npc_shields_off"), cheat ? Py_True : Py_False) < 0)
        throw py::error_already_set();
    Ref ph = int_of(player);
    if (PyDict_SetItem(d.p, nm("player"), ph.p) < 0) throw py::error_already_set();
    return d;
}

Ref text_of(const Text* table, std::size_t n, PyObject* name) {
    if (PyUnicode_Check(name)) {
        const char* s = PyUnicode_AsUTF8(name);
        if (s == nullptr) throw py::error_already_set();
        for (std::size_t i = 0; i < n; ++i)
            if (std::strcmp(table[i].name, s) == 0)
                return own(PyUnicode_FromString(table[i].text));
    }
    return own(PyObject_Str(name));
}

}  // namespace dauntless::host::kernel_drivers
