// native/src/host/kernel_session.cc
//
// THE KERNEL SESSION, shared: see kernel_session.h. Moved out of
// host_bindings.cc's k1session unchanged (T20 slice 20-I1a, commit 1).
#include "kernel_session.h"

#include <Python.h>

#include <array>
#include <cstdint>
#include <initializer_list>
#include <iterator>
#include <optional>
#include <vector>

#include "combat_write_apply.h"
#include "dev_log.h"
#include "effect_drain.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "part_slots.h"
#include "row_register.h"
#include "sensor_queries.h"
#include "store_offmain.h"

namespace dauntless::host::kernel_session {

// Inside a catch block: the in-flight exception as a Python error
// (py::error_already_set), a C++ one translated as pybind translates it at
// a binding's boundary.
[[noreturn]] void rethrow_as_python() {
    try {
        throw;
    } catch (py::error_already_set&) {
        throw;
    } catch (...) {
        py::detail::try_translate_exceptions();
        throw py::error_already_set();
    }
}

// Inside a catch block: the in-flight exception, as a Python error.
py::error_already_set caught() {
    try {
        rethrow_as_python();
    } catch (py::error_already_set& e) {
        return e;
    }
}

// `x` raised while `e` was being handled: Python's implicit chaining.
void chain(py::error_already_set& x, const py::error_already_set& e) {
    PyException_SetContext(x.value().ptr(), Py_NewRef(e.value().ptr()));
}



Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto intern = [](const char* s) {
            PyObject* o = PyUnicode_InternFromString(s);
            if (o == nullptr) throw py::error_already_set();
            return o;
        };
        auto globals_of = [](const char* name) {
            PyObject* m = PyImport_ImportModule(name);  // held
            if (m == nullptr) throw py::error_already_set();
            return PyModule_GetDict(m);                 // borrowed; m is held
        };
        p->sm_d = globals_of("engine.core.step_memo");
        p->ws = PyImport_ImportModule("engine.appc.weapon_subsystems");
        if (p->ws == nullptr) throw py::error_already_set();
        p->s_enabled = intern("_enabled");
        p->s_App = intern("App");
        p->s_g_kUtopiaModule = intern("g_kUtopiaModule");
        p->s_GetGameTime = intern("GetGameTime");
        p->s_game_time = intern("_game_time");
        p->s_depth = intern("_depth");
        p->s_active = intern("active");
        p->s_open_scope = intern("open_scope");
        p->s_add_note = intern("add_note");
        p->s_notes = intern("__notes__");
        p->s_name = intern("__name__");
        p->s_GetParentShip = intern("GetParentShip");
        p->s_target_list = intern("_target_list");
        p->s_dict = intern("__dict__");
        p->s_get = intern("get");
        p->s_TGPoint3 = intern("TGPoint3");
        p->s_x = intern("x");
        p->s_y = intern("y");
        p->s_z = intern("z");
        p->why_no_row = intern("no_row");
        p->msg_no_row = intern("a weapon system with no mirror row");
        p->why_tractor_row = intern("tractor_row");
        p->msg_tractor_row = intern("a tractor system with no mirror row engages nothing");
        p->zero = PyLong_FromLong(0);
        p->one = PyLong_FromLong(1);
        p->kind_shift = PyLong_FromLong(dauntless::combat::kHandleKindShift);  // native_combat._KIND_SHIFT
        p->k1_index = PyLong_FromLong(1);
        p->float_zero = PyFloat_FromDouble(0.0);
        if (!p->zero || !p->one || !p->kind_shift || !p->k1_index || !p->float_zero)
            throw py::error_already_set();
        return p;
    }();
    return *h;
}

// `name(*args)`, the module function `name` of globals `d`.
Ref call_global(PyObject* d, PyObject* name, std::initializer_list<PyObject*> args) {
    Ref fn = global(d, name);
    return call(fn.p, args);
}

double as_double(PyObject* o) {
    const double v = PyFloat_AsDouble(o);
    if (v == -1.0 && PyErr_Occurred()) throw py::error_already_set();
    return v;
}

// `_slot_of(obj)`: the row handle `obj` carries (native_base.h) as an int,
// or a null Ref for None (no row, or no NativeBase).
Ref slot_of(Host&, PyObject* obj) {
    const std::int64_t v = dauntless::host::native_base::handle_of(obj);
    if (v < 0) return Ref();
    return own(PyLong_FromLongLong(v));
}

// `(slot >> _KIND_SHIFT) != _kind(<kind>)` -- false: of that kind.
bool other_kind(Host& h, PyObject* slot, cb::Kind kind) {
    const long long want = static_cast<long long>(kind);
    if (PyLong_CheckExact(slot)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(slot, &overflow);
        if (overflow == 0) {
            if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
            // C++20: >> on a negative is arithmetic, as Python's.
            return (v >> dauntless::combat::kHandleKindShift) != want;
        }
    }
    Ref shifted = own(PyNumber_Rshift(slot, h.kind_shift));
    Ref k = own(PyLong_FromLongLong(want));
    const int ne = PyObject_RichCompareBool(shifted.p, k.p, Py_NE);
    if (ne < 0) throw py::error_already_set();
    return ne == 1;
}

std::int64_t as_handle(PyObject* slot) {
    const long long v = PyLong_AsLongLong(slot);
    if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
    return static_cast<std::int64_t>(v);
}

// ── The entry (_k1_entry) ─────────────────────────────────────────────────

// The mirror configured, or RuntimeError naming configure() (Stage 7a spec
// §2.4; our design): configure() runs in setup_sdk, before the first load,
// so a session before it is a bug, never a lazy go-live (the former
// fire_control_native() call). THE LIVE FLAG is read (row_register.h; T20
// slice 20-Z): no Python runs. The message is its require_live's.
void require_configured(Host&) {
    if (dauntless::host::row_register::require_live() < 0) throw py::error_already_set();
}

// Whether resolve_stale_part_slots(ships) has anything to do (its own
// early outs, read in place). Called past require_configured.
bool parts_stale(Host&) {
    // (No polled rows since C runtime phase 2 Task 16: the leaf is the
    // record's member, its every write marks the row pending.) THE PART
    // STATE is C (part_slots.h; T20 slice 20-I3a): no longer native_combat.
    // _part_swept / _part_gen / _part_pending read in place.
    return dauntless::host::part_slots::any_stale();
}


// `import App`: sys.modules' entry, else the import.
Ref import_app(Host& h) {
    PyObject* m = PyImport_GetModule(h.s_App);
    if (m == nullptr) {
        if (PyErr_Occurred()) throw py::error_already_set();
        m = PyImport_Import(h.s_App);
    }
    return own(m);
}

// weapon_subsystems._game_time(): float(App.g_kUtopiaModule.GetGameTime());
// on any error, the Python clock (which logs the swallow and answers 0.0).
double weapons_now(Host& h) {
    try {
        Ref app = import_app(h);
        Ref utopia = own(PyObject_GetAttr(app.p, h.s_g_kUtopiaModule));
        Ref t = own(PyObject_CallMethodNoArgs(utopia.p, h.s_GetGameTime));
        Ref f = own(PyNumber_Float(t.p));
        return PyFloat_AS_DOUBLE(f.p);
    } catch (py::error_already_set& e) {
        // `except Exception`: the Python clock reads it again and handles
        // the error its way.
        if (!e.matches(PyExc_Exception)) throw;
    }
    Ref fn = own(PyObject_GetAttr(h.ws, h.s_game_time));
    Ref v = call(fn.p, {});
    return as_double(v.p);
}

// step_memo.active(): `_depth > 0`.
bool memo_active(Host& h) {
    Ref depth = global(h.sm_d, h.s_depth);
    if (PyLong_CheckExact(depth.p)) {
        const int gt = PyObject_RichCompareBool(depth.p, h.zero, Py_GT);
        if (gt < 0) throw py::error_already_set();
        return gt == 1;
    }
    Ref v = call_global(h.sm_d, h.s_active, {});
    return truth(v.p);
}

// The nebula drift clock (sensor_queries.h drift_now: App.g_kTimerManager.
// GetGameTime() by its getattr default, 0.0 without one or on any
// Exception). The sensor entries own it; this delegates.
double drift_now(Host&) {
    double t;
    if (dauntless::host::sensor_queries::drift_now(&t) < 0) throw py::error_already_set();
    return t;
}


// ── The compute timers (_k1_compute_enter / _exit; spec B12) ──────────────
// THE K1 COMPUTE STACK and the compute rows are C since T20 slice 20-Z (the
// deleted native_combat._k1_compute / _k1_compute_enter / _k1_compute_exit
// / _compute_record / _COMPUTE_HOME / _SITE_HOME, statement for
// statement): one entry [scope, ms, calls] per open K1 session.

namespace {

struct K1Compute {
    PyObject* scope;  // owned (None while the profiler is off)
    double ms;
    std::int64_t calls;
};

// Never destroyed (no teardown order at exit).
std::vector<K1Compute>& k1_stack() {
    static auto* s = new std::vector<K1Compute>();
    return *s;
}

// The kernels' home scopes (the deleted _COMPUTE_HOME), K0-K4.
constexpr const char* kComputeHome[] = {"sim.weapons", "cb.held_weapons", "cb.phasers",
                                        "cb.projectiles", "cb.eligibility"};
// The environment stages' (the deleted _SITE_HOME), timers 7-13.
constexpr int kFirstSite = 7;
constexpr const char* kSiteHome[] = {"gl.cloak", "gl.warp_states", "sim",           "sim",
                                     "motion.tractors", "sim.collisions", "gl.proximity"};
constexpr int kComputeTimers = 14;

// engine.core.frame_profiler (held).
PyObject* profiler() {
    static PyObject* m = nullptr;
    if (m == nullptr) {
        m = PyImport_ImportModule("engine.core.frame_profiler");
        if (m == nullptr) throw py::error_already_set();
    }
    return m;
}

}  // namespace

// A one-shot stand-in for the next K1 take (TEST ONLY: test_k1_compute's
// `take`, consumed inside that call).
std::optional<ComputeTaken> g_take_once;

// combat_compute_take(1).
ComputeTaken take_k1() {
    if (g_take_once) {
        const ComputeTaken t = *g_take_once;
        g_take_once.reset();
        compute_take(1);   // the real timer still read and zeroed
        return t;
    }
    return compute_take(1);
}

// frame_profiler._enabled is exactly False.
bool profiler_off(Host& h) {
    Ref en = own(PyObject_GetAttr(profiler(), h.s_enabled));
    return en.p == Py_False;
}

// frame_profiler._enabled, truthy.
bool profiler_on(Host& h) {
    Ref en = own(PyObject_GetAttr(profiler(), h.s_enabled));
    return truth(en.p);
}

// frame_profiler.open_scope().
Ref open_scope(Host& h) { return own(PyObject_CallMethodNoArgs(profiler(), h.s_open_scope)); }

// `_compute_record(k, where, ms, n)`: `if n and _prof._enabled`, the row
// `k<k>.compute` under its home scope, else `k<k>.compute@<where>`.
void compute_record(Host& h, int k, PyObject* where, double ms, std::int64_t n) {
    if (n == 0 || !profiler_on(h)) return;
    Ref home = own(PyUnicode_FromString(kComputeHome[k]));
    const int eq = PyObject_RichCompareBool(where, home.p, Py_EQ);
    if (eq < 0) throw py::error_already_set();
    Ref name = eq == 1 ? own(PyUnicode_FromFormat("k%d.compute", k))
                       : own(PyUnicode_FromFormat("k%d.compute@%S", k, where));
    Ref ms_o = own(PyFloat_FromDouble(ms));
    Ref n_o = own(PyLong_FromLongLong(n));
    own(PyObject_CallMethod(profiler(), "record", "OOO", name.p, ms_o.p, n_o.p));
}

void compute_enter(Host& h) {
    auto& st = k1_stack();
    if (!st.empty()) {
        const ComputeTaken k = take_k1();
        st.back().ms += k.ms;
        st.back().calls += k.calls;
    }
    Ref scope = profiler_off(h) ? borrow(Py_None) : open_scope(h);
    st.push_back(K1Compute{scope.release(), 0.0, 0});
}

void compute_exit(Host& h) {
    const ComputeTaken k = take_k1();
    auto& st = k1_stack();
    if (st.empty()) return;   // reset() mid-session (tests)
    const K1Compute top = st.back();
    st.pop_back();
    Ref where(top.scope);     // owned: released at the end
    const double ms = top.ms + k.ms;
    const std::int64_t n = top.calls + k.calls;
    // _compute_record(1, where, ms, n): `if n and _prof._enabled`.
    if (n != 0 && !profiler_off(h)) compute_record(h, 1, where.p, ms, n);
}

void site_compute_taken(Host& h, int k) {
    if (k < 0 || k >= kComputeTimers)
        throw py::value_error("combat_site_compute_taken: timer 0-13 (compute_kernel)");
    const ComputeTaken t = compute_take(k);
    if (t.calls == 0 || !profiler_on(h)) return;
    if (k < kFirstSite) {
        PyObject* key = PyLong_FromLong(k);
        if (key != nullptr) {
            PyErr_SetObject(PyExc_KeyError, key);
            Py_DECREF(key);
        }
        throw py::error_already_set();
    }
    Ref where = open_scope(h);
    Ref rows = own(PyObject_GetAttrString(profiler(), "COMPUTE_ROWS"));
    Ref row = own(PySequence_GetItem(rows.p, k));
    Ref home = own(PyUnicode_FromString(kSiteHome[k - kFirstSite]));
    const int eq = PyObject_RichCompareBool(where.p, home.p, Py_EQ);
    if (eq < 0) throw py::error_already_set();
    Ref name = eq == 1 ? borrow(row.p) : own(PyUnicode_FromFormat("%S@%S", row.p, where.p));
    Ref ms = own(PyFloat_FromDouble(t.ms));
    Ref n = own(PyLong_FromLongLong(t.calls));
    own(PyObject_CallMethod(profiler(), "record", "OOO", name.p, ms.p, n.p));
}

void compute_forget() {
    dauntless::host::store_offmain::require_main("combat_compute_forget");
    for (int k = 0; k < static_cast<int>(std::size(kComputeHome)); ++k) compute_take(k);
    for (int k = kFirstSite; k < kComputeTimers; ++k) compute_take(k);
    auto& st = k1_stack();
    std::vector<K1Compute> old;
    old.swap(st);
    for (K1Compute& e : old) Py_DECREF(e.scope);
}

void test_k1_compute(bool enter, std::optional<ComputeTaken> take) {
    g_take_once = take;
    try {
        if (enter)
            compute_enter(host());
        else
            compute_exit(host());
    } catch (...) {
        g_take_once.reset();
        throw;
    }
    g_take_once.reset();
}

py::list k1_compute_stack() {
    // Copied first (CPA-66): the tuples' allocations may run a collection.
    std::vector<K1Compute> copy = k1_stack();
    for (K1Compute& e : copy) Py_INCREF(e.scope);
    py::list out;
    for (K1Compute& e : copy) {
        py::object scope = py::reinterpret_steal<py::object>(e.scope);
        out.append(py::make_tuple(scope, e.ms, e.calls));
    }
    return out;
}

// ── THE DRIVER'S NO-FIRES (T20 slice 20-Z) ─────────────────────────────────
// The deleted native_combat._K1_PY_NO_FIRE / _k1_no_fire_py / _k1_no_fire /
// _K1_NO_FIRE_TEXT / _k1_log_kernel_no_fires, statement for statement.

namespace {

constexpr const char* kPyNoFire[] = {"no_row", "unnamed_target", "sdk_can_fire",
                                     "tractor_row"};
std::array<std::int64_t, std::size(kPyNoFire)> g_py_no_fire{};

// What each of the kernel's K1NoFire whys means, for its one log line.
struct WhyText {
    const char* why;
    const char* text;
};
constexpr WhyText kNoFireText[] = {
    {"tractor_row", "a tractor walk the mirror cannot read"},
    {"stale_row", "a row the walk reads is unnamed or freed"},
    {"stub_or_unplaced", "a ship with no real IsDead or no valid transform"},
    {"pulse_ship_target", "a pulse system with no live target-list entry"},
    {"pulse_module", "a pulse module unresolved, or its power setting out of range"},
    {"ammo_row", "a torpedo ammo slot names no live ammo row"},
    {"part_stale",
     "a posed ship's part slot is not current (its part resolution raised: retried every "
     "step)"},
    {"unslotted_ship", "a ship in the pump has no mirror row"},
    {"gate", "a pump gate the mirror could not answer"},
    {"structure", "a weapon system's child structure the walk cannot follow"},
    {"not_k1_system", "a held weapon system of no fire-control kind"},
    {"can_fire", "a weapon's CanFire the mirror could not answer"},
    {"decision", "a Fire decision the mirror could not make"},
    {"launch", "a launch the kernel cannot make (k1_launch_reasons)"},
    {"walk", "a mid-walk read the mirror could not answer"},
    {"reseed", "single fire's reseed with a child the mirror cannot name (skipped)"},
    {"retry", "a retry target the mirror cannot read (treated as gone)"},
    {"is_dead", "a retry target whose IsDead the mirror cannot answer (treated as gone)"},
};

// The no-fire line: `"fire control: %s -- does not fire (no_fire %s)"`.
void log_no_fire(PyObject* why, PyObject* text) {
    Ref key = own(Py_BuildValue("(sO)", "k1_no_fire", why));
    Ref msg = own(PyUnicode_FromFormat("fire control: %S -- does not fire (no_fire %S)", text,
                                       why));
    if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
}

}  // namespace

void k1_no_fire(PyObject* why, PyObject* message) {
    std::size_t i = 0;
    while (i < std::size(kPyNoFire) &&
           !(PyUnicode_Check(why) && PyUnicode_CompareWithASCIIString(why, kPyNoFire[i]) == 0))
        ++i;
    if (i == std::size(kPyNoFire)) {
        PyErr_SetObject(PyExc_KeyError, why);
        throw py::error_already_set();
    }
    g_py_no_fire[i] += 1;
    log_no_fire(why, message);
}

void k1_log_kernel_no_fires(PyObject* names) {
    Ref it = own(PyObject_GetIter(names));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref name(x);
        Ref text;
        for (const WhyText& w : kNoFireText)
            if (PyUnicode_Check(name.p) && PyUnicode_CompareWithASCIIString(name.p, w.why) == 0)
                text = own(PyUnicode_FromString(w.text));
        log_no_fire(name.p, text.p != nullptr ? text.p : name.p);
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

void k1_py_no_fire_into(PyObject* why_dict) {
    for (std::size_t i = 0; i < std::size(kPyNoFire); ++i) {
        Ref key = own(PyUnicode_FromString(kPyNoFire[i]));
        PyObject* cur = PyDict_GetItemWithError(why_dict, key.p);  // borrowed
        if (cur == nullptr && PyErr_Occurred()) throw py::error_already_set();
        Ref n = own(PyLong_FromLongLong(g_py_no_fire[i]));
        Ref sum = cur != nullptr ? own(PyNumber_Add(cur, n.p)) : borrow(n.p);
        if (PyDict_SetItem(why_dict, key.p, sum.p) < 0) throw py::error_already_set();
    }
}

void k1_py_no_fire_reset() { g_py_no_fire.fill(0); }

// ── The session's deferral (effect_queue.session / session_ended) ─────────
// The drain's state is C (effect_drain.h, Stage 9+10 D4): read and written
// there, no module global.

// session_ended(): `if not deferring(): flush(boundary=False)`.
void session_ended(Host&) {
    if (dauntless::host::effect_drain::session_ended() < 0) throw py::error_already_set();
}

// The body's exception `body` gets the delivery error `x` as notes.
void note_delivery_error(Host& h, PyObject* body, PyObject* x) {
    Ref tname = own(PyObject_GetAttr(reinterpret_cast<PyObject*>(Py_TYPE(x)), h.s_name));
    Ref text = own(PyUnicode_FromFormat(
        "combat effect queue: the delivery at the session's end raised %S: %S", tname.p, x));
    own(PyObject_CallMethodOneArg(body, h.s_add_note, text.p));
    PyObject* notes = nullptr;
    const int found = lookup_attr(x, h.s_notes, &notes);
    if (found < 0) throw py::error_already_set();
    if (found == 0) return;
    Ref held(notes);
    Ref it = own(PyObject_GetIter(notes));
    while (PyObject* n = PyIter_Next(it.p)) {
        Ref note(n);
        own(PyObject_CallMethodOneArg(body, h.s_add_note, n));
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

// ── The run (_run_k1) ─────────────────────────────────────────────────────

// combat_applier_install(ctx): the previous context (owned).
Ref set_applier(PyObject* ctx) {
    return own(dauntless::host::write_applier().set_context(ctx));
}


bool drain_due() {
    return dauntless::host::native_base::any_pending_free() ||
           dauntless::host::offmain_queue::nonempty();
}

}  // namespace dauntless::host::kernel_session
