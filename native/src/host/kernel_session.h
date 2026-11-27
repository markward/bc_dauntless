// native/src/host/kernel_session.h
//
// THE KERNEL SESSION, shared (T20 slice 20-I1a, commit 1; Ruling T20-6
// I1-2): what every native kernel driver reuses -- the K1 session
// (host_bindings.cc, namespace k1session; Stage 5b Task 2) first, the K2,
// K0 and tractor drivers (kernel_drivers.h) after it. Moved out of
// k1session unchanged ("never a new per-file copy"):
//   * the error plumbing: rethrow_as_python, caught, chain, kernel,
//     with_finally (Python's try / finally; kernel_drivers.cc's, shared
//     with the render feeds in T20 slice 20-I1b);
//   * Host: native_combat's, step_memo's and weapon_subsystems' globals and
//     the interned names the bodies read in place;
//   * the entry's pieces (_k1_entry): require_configured (native_combat.
//     _require_live's RuntimeError and text), drain_due (a recorded row
//     free, native_base.h, or a non-empty off-main queue, offmain_queue.h),
//     parts_stale, and `entry` itself (its launch check and refresh are
//     the launch cache's, launch_cache.h; T20 slice 20-I2a);
//   * the clocks (_k1_clocks' replicas): weapons_now, memo_active,
//     drift_now;
//   * the K1 compute stack (_k1_compute_enter / _exit): compute_enter,
//     compute_exit, over compute_take (host_bindings.cc's accumulators);
//   * the session's own deferral (effect_queue.session / session_ended):
//     `session(h, body)` runs `body()` inside it;
//   * set_applier (combat_applier_install).
// Every function: the GIL held, a Python error as py::error_already_set.
// References are raw (Ref), not py::object: a Debug build's py::object
// checks the GIL on every inc/dec. Our design throughout.
#pragma once

#include <Python.h>

#include <cstdint>
#include <initializer_list>
#include <optional>
#include <type_traits>
#include <utility>

#include <pybind11/pybind11.h>

#include "combat_drain.h"
#include "dauntless/combat/mirror.h"
#include "effect_drain.h"
#include "launch_cache.h"
#include "pyhelp.h"

namespace dauntless::host::kernel_session {

namespace py = pybind11;
namespace cb = dauntless::combat;

// The owned-reference helpers (pyhelp, shared).
using pyhelp::borrow;
using pyhelp::boundary;
using pyhelp::call;
using pyhelp::global;
using pyhelp::lookup_attr;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

// Inside a catch block: the in-flight exception as a Python error
// (py::error_already_set), a C++ one translated as pybind translates it at
// a binding's boundary.
[[noreturn]] void rethrow_as_python();

// Inside a catch block: the in-flight exception, as a Python error.
py::error_already_set caught();

// `x` raised while `e` was being handled: Python's implicit chaining.
void chain(py::error_already_set& x, const py::error_already_set& e);

// A kernel call, as the binding that made it raised.
template <class F>
auto kernel(F&& f) -> decltype(f()) {
    try {
        return f();
    } catch (...) {
        rethrow_as_python();
    }
}

// Run `finally_` after `body` whether it raised or not, a raise in
// `finally_` chained to the body's (Python's try / finally). Moved here
// from kernel_drivers.cc unchanged (T20 slice 20-I1b: the render feeds
// share it).
template <class Finally>
[[noreturn]] void finally_then_rethrow(Finally& finally_) {
    py::error_already_set err = caught();
    try {
        finally_();
    } catch (py::error_already_set& x) {
        chain(x, err);
        throw;
    }
    throw err;
}

template <class Body, class Finally>
auto with_finally(Body&& body, Finally&& finally_) -> decltype(body()) {
    using R = decltype(body());
    if constexpr (std::is_void_v<R>) {
        try {
            body();
        } catch (...) {
            finally_then_rethrow(finally_);
        }
        finally_();
    } else {
        std::optional<R> r;
        try {
            r.emplace(body());
        } catch (...) {
            finally_then_rethrow(finally_);
        }
        finally_();
        return std::move(*r);
    }
}

struct Host {
    PyObject* sm_d;     // engine.core.step_memo's
    PyObject* ws;       // weapon_subsystems (held)
    // Interned names.
    PyObject *s_enabled;
    PyObject *s_App, *s_g_kUtopiaModule;
    PyObject *s_GetGameTime, *s_game_time, *s_depth;
    PyObject *s_active, *s_open_scope;
    PyObject *s_add_note, *s_notes, *s_name;
    PyObject *s_GetParentShip, *s_target_list, *s_dict, *s_get;
    PyObject *s_TGPoint3, *s_x, *s_y, *s_z;
    PyObject *why_no_row, *msg_no_row, *why_tractor_row, *msg_tractor_row;
    PyObject *zero, *one, *kind_shift, *k1_index, *float_zero;
};


Host& host();

// `name(*args)`, the module function `name` of globals `d`.
Ref call_global(PyObject* d, PyObject* name, std::initializer_list<PyObject*> args);

double as_double(PyObject* o);

// `_slot_of(obj)`: the row handle `obj` carries (native_base.h) as an int,
// or a null Ref for None (no row, or no NativeBase).
Ref slot_of(Host&, PyObject* obj);

// `(slot >> _KIND_SHIFT) != _kind(<kind>)` -- false: of that kind.
bool other_kind(Host& h, PyObject* slot, cb::Kind kind);

std::int64_t as_handle(PyObject* slot);

// ── The entry (_k1_entry) ─────────────────────────────────────────────────

// The mirror configured, or RuntimeError naming configure() (Stage 7a spec
// §2.4): THE LIVE FLAG's check (row_register.h; T20 slice 20-Z).
void require_configured(Host& h);

// Whether the entry calls THE DRAIN (combat_drain.h, its C): a recorded row
// free (native_base.h) or a non-empty off-main queue (offmain_queue.h).
bool drain_due();

// Whether resolve_stale_part_slots(ships) has anything to do (its own
// early out: part_slots.h any_stale). Called past require_configured.
bool parts_stale(Host& h);

struct Clocks {
    double now;
    bool use_memo;
    double drift;
};


// `import App`: sys.modules' entry, else the import.
Ref import_app(Host& h);

// weapon_subsystems._game_time(): float(App.g_kUtopiaModule.GetGameTime());
// on any error, the Python clock (which logs the swallow and answers 0.0).
double weapons_now(Host& h);

// step_memo.active(): `_depth > 0`.
bool memo_active(Host& h);

// The nebula drift clock (sensor_queries.h drift_now).
double drift_now(Host&);

// The K1 entry's part resolve: test_part_resolve_sites()["k1_entry"]
// counted, the interpose hook "parts.resolve_stale" asked, else the C sweep
// (kernel_drivers.cc; part_slots.h).
void resolve_stale_from_entry(PyObject* ships);

// _k1_entry(ships): `ships_of()` builds the ship list, only when the part
// slots need it.
template <class ShipsOf>
Clocks entry(Host& h, ShipsOf&& ships_of) {
    require_configured(h);
    // THE DRAIN when due, its C (combat_drain.h; T20 slice 20-F2: no
    // longer native_combat.drain by name).
    if (drain_due())
        dauntless::host::combat_drain::drain(dauntless::host::combat_drain::Site::K1Entry, false);
    // The launch cache's check and refresh are C (launch_cache.h; T20 slice
    // 20-I2a: no longer native_combat._pulse_stale / weapon_subsystems.
    // _pulse_modules read in place and _refresh_stale_launches by name).
    if (dauntless::host::launch_cache::launches_stale())
        dauntless::host::launch_cache::refresh_stale_launches();
    if (parts_stale(h)) {
        // The C sweep (part_slots.h; T20 slice 20-I3a: no longer
        // native_combat.resolve_stale_part_slots by name), its site counted
        // and its interpose hook asked (kernel_drivers.cc).
        Ref ships = ships_of();
        resolve_stale_from_entry(ships.p);
    }
    Clocks c;
    c.now = weapons_now(h);
    c.use_memo = memo_active(h);
    c.drift = drift_now(h);
    return c;
}

// ── The compute timers ─────────────────────────────────────────────────────

// Kernel `kernel`'s compute since the last take, then zeroed (host_bindings.
// cc's accumulators; combat_compute_take's read). 0 <= kernel < the count.
struct ComputeTaken {
    double ms;
    std::int64_t calls;
};
ComputeTaken compute_take(int kernel);

// frame_profiler._enabled is exactly False.
bool profiler_off(Host& h);

// _k1_compute_enter / _k1_compute_exit (spec B12): THE K1 COMPUTE STACK,
// C since T20 slice 20-Z (one [scope, ms, calls] per open K1 session).
void compute_enter(Host& h);
void compute_exit(Host& h);

// The deleted native_combat._compute_record(k, where, ms, n): `if n and
// frame_profiler._enabled`, `k<k>.compute` under the kernel's home scope
// (K0-K4), else `k<k>.compute@<where>`.
void compute_record(Host& h, int k, PyObject* where, double ms, std::int64_t n);

// The deleted native_combat.site_compute_taken(k) (an environment stage's
// timer 7-13, to the profiler under its home scope, else `<row>@<scope>`).
void site_compute_taken(Host& h, int k);

// reset()'s: timers 0-4 and 7-13 drained, THE K1 COMPUTE STACK emptied.
// THE MAIN-THREAD RULE first.
void compute_forget();

// TEST ONLY: THE K1 COMPUTE STACK as [(scope, ms, calls)], copied first.
pybind11::list k1_compute_stack();

// TEST ONLY: compute_enter (enter) or compute_exit, the K1 timer's take
// replaced by `take` for that one call when given (the real timer still
// read and zeroed). Nothing is left armed after the call.
void test_k1_compute(bool enter, std::optional<ComputeTaken> take);

// THE DRIVER'S NO-FIRES (T20 slice 20-Z; fire control native only, R2, R3):
// a no-fire this driver found, not the kernel -- `why` one of "no_row",
// "unnamed_target", "sdk_can_fire", "tractor_row" (KeyError else) --
// counted and logged once per why through THE ONCE TABLE.
void k1_no_fire(PyObject* why, PyObject* message);

// The kernel's no-fire whys counted for the first time (a DONE record's
// no_fire_new): one line each.
void k1_log_kernel_no_fires(PyObject* names);

// The driver's counts summed into combat_k1_counts()'s k1_no_fire dict
// (`why[k] = why.get(k, 0) + n` for each, in order), and their reset
// (combat_k1_reset_counts).
void k1_py_no_fire_into(PyObject* why_dict);
void k1_py_no_fire_reset();

// ── The session's deferral (effect_queue.session / session_ended) ─────────

// session_ended(): `if not deferring(): flush(boundary=False)`.
void session_ended(Host&);

// The body's exception `body` gets the delivery error `x` as notes.
void note_delivery_error(Host& h, PyObject* body, PyObject* x);

// combat_applier_install(ctx): the previous context (owned).
Ref set_applier(PyObject* ctx);

// effect_queue.session() around the body.
template <class Body>
Ref session(Host& h, Body&& body) {
    namespace drain = dauntless::host::effect_drain;
    if (drain::deferring()) return body();   // the enclosing one delivers
    const std::uint64_t epoch = drain::session_enter();
    Ref r;
    try {
        r = body();
    } catch (...) {
        // except BaseException as body: deliver, a delivery error noted
        py::error_already_set err = caught();
        try {
            if (drain::session_exit(epoch)) {
                try {
                    session_ended(h);
                } catch (py::error_already_set& x) {
                    if (!x.matches(PyExc_Exception)) throw;
                    note_delivery_error(h, err.value().ptr(), x.value().ptr());
                }
            }
        } catch (py::error_already_set& x) {
            chain(x, err);
            throw;
        }
        throw err;
    }
    if (drain::session_exit(epoch)) session_ended(h);
    return r;
}

}  // namespace dauntless::host::kernel_session
