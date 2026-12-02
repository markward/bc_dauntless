// native/src/host/k1_session_bindings.cc -- see k1_session_bindings.h.
//
// THE K1 SESSION FAMILY (C runtime phase 2 hygiene, Task 3 slice 3.8):
// moved from host_bindings.cc whole (no statement change): the fire path's
// fallback counters (`firefb`), WeaponSystem's StartFiring writes
// (`owned`), the K1 session in C (`k1session`, THE SDK ROUTES included),
// the SDK routes' C API (`dauntless::host::k1_sdk_routes`) and StartFiring
// (`startfire`), with their registrations (three installs, called where
// the shared registration loop held their defs in PYBIND11_MODULE: Ruling
// H-26a REVISED). firefb.h, owned.h, k1session.h and startfire.h declare
// what another file's family calls. K1's step (k1_step.h) and the K1
// launch modules and append entries are kernel_bindings.cc's (slice 3.1);
// the combat_k1_* bindings of the combat mirror scope stay in
// host_bindings.cc. Not on
// DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not.
#include "k1_session_bindings.h"

#include <Python.h>
#include <pybind11/pybind11.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <initializer_list>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "ammo_native.h"             // ammo::unlimited
#include "callout.h"                 // callout::call_mod, mod_attr (by name)
#include "class_facts.h"             // class_facts::weapon_kind
#include "cxx_errors.h"              // THE GUARD: every raw entry registered through it
#include "firefb.h"                  // firefb::Key, Native, count (this family's header)
#include "host_bindings_shared.h"    // main_first
#include "instance_dict.h"           // k0_dict_of
#include "k1_sdk_routes.h"           // the SDK routes' C API (this family's)
#include "k1_step.h"                 // K1Step, k1_step, k1_no_fire_names (K1's step)
#include "k1session.h"               // k1session::clear_depleted (this family's header)
#include "kernel_session.h"          // THE KERNEL SESSION
#include "method_table.h"            // resolve_native, resolve_fixed, call_fixed (THE RULE)
#include "native_base.h"             // native_base::handle_of
#include "native_context.h"          // nativectx::Scope
#include "offmain_queue.h"           // offmain_queue::nonempty
#include "owned.h"                   // owned::instance_dict (this family's header)
#include "pyhelp.h"
#include "sensor_queries.h"          // can_detect_rows
#include "startfire.h"               // startfire::Kind, Host, reads_of (this family's header)
#include "store_offmain.h"           // require_main, on_main_thread
#include "subsystems_native.h"       // subsystems::is_subsystem, record_of
#include "typefacts.h"               // typefacts::tag_for, plain_dict (the AI memo family)
#include "weapons_native.h"          // weapons::shared (the record's writes)
#include "dauntless/combat/fire_gates.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/combat/weapon_geometry.h"

namespace py = pybind11;
// THE GUARD (cxx_errors.h): every raw entry below registers through it.
namespace cxx_errors = ::dauntless::host::cxx_errors;

namespace {

using dauntless::host::k0_dict_of;

}  // namespace

// ── The fire path's fallbacks, counted (Stage 5b, spec B13) ─────────────────
// Every time a native fire body hands a call to the Python it stands for --
// StartFiring's prescan (B2), the K1 session's target-list read (Task 2's
// carry) and subsystems_hidden's inputs (Task 6) -- one named counter goes
// up (TargetVisible's gate hands nothing back since T20 slice 20k-c). Python reads them all, zeros
// included, as native_combat.counts()["fire_fallbacks"]
// (_dauntless_host.fire_fallback_counts()); native_combat.reset() zeroes
// them. A fallback taken in stock play is a bug to fix (B13). Our design.
// The keys (Key, Native) and count() on each: firefb.h.
namespace firefb {

constexpr const char* kNames[] = {
    "prescan_pending", "prescan_system_row",
    "prescan_ship_row", "prescan_target_row",
    "prescan_sets", "prescan_kind", "prescan_gate_row",
    "hidden_target_row", "hidden_frame_row",
    "hidden_view", "hidden_belt_miss", "hidden_source_stale",
    "session_target_list"};
static_assert(sizeof(kNames) / sizeof(kNames[0]) == static_cast<std::size_t>(Key::kCount));

std::uint64_t* counts() {
    static std::uint64_t c[static_cast<std::size_t>(Key::kCount)] = {};
    return c;
}

constexpr const char* kNativeNames[] = {"target_visible_native", "hidden_native",
                                        "start_firing", "system_session"};
static_assert(sizeof(kNativeNames) / sizeof(kNativeNames[0]) ==
              static_cast<std::size_t>(Native::kCount));

std::uint64_t* native_counts() {
    static std::uint64_t c[static_cast<std::size_t>(Native::kCount)] = {};
    return c;
}

namespace {

PyObject* dict_of_counts(const std::uint64_t* c, const char* const* names, std::size_t n) {
    PyObject* d = PyDict_New();
    if (d == nullptr) return nullptr;
    for (std::size_t i = 0; i < n; ++i) {
        PyObject* v = PyLong_FromUnsignedLongLong(c[i]);
        if (v == nullptr || PyDict_SetItemString(d, names[i], v) < 0) {
            Py_XDECREF(v);
            Py_DECREF(d);
            return nullptr;
        }
        Py_DECREF(v);
    }
    return d;
}

PyObject* counts_fn(PyObject*, PyObject*) {
    return dict_of_counts(counts(), kNames, static_cast<std::size_t>(Key::kCount));
}

PyObject* native_counts_fn(PyObject*, PyObject*) {
    return dict_of_counts(native_counts(), kNativeNames,
                          static_cast<std::size_t>(Native::kCount));
}

PyObject* reset_fn(PyObject*, PyObject*) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the counts are
    // the fire bodies', so off the main thread nothing is zeroed.
    dauntless::host::store_offmain::require_main("fire_fallback_reset");
    for (std::size_t i = 0; i < static_cast<std::size_t>(Key::kCount); ++i) counts()[i] = 0;
    for (std::size_t i = 0; i < static_cast<std::size_t>(Native::kCount); ++i)
        native_counts()[i] = 0;
    Py_RETURN_NONE;
}

PyMethodDef counts_def = {
    "fire_fallback_counts", cxx_errors::meth<&counts_fn>(), METH_NOARGS,
    "fire_fallback_counts() -> {name: n}: every native fire body's hand-backs to "
    "Python since the last reset, by name, zeros included (spec B13)."};
PyMethodDef native_counts_def = {
    "fire_native_counts", cxx_errors::meth<&native_counts_fn>(), METH_NOARGS,
    "fire_native_counts() -> {target_visible_native, hidden_native, start_firing, "
    "system_session: n}: TargetVisible gates and subsystems_hidden calls a native fire "
    "body answered itself, entries to the start-firing body and K1 system sessions "
    "begun, since the last fire_fallback_reset."};
PyMethodDef reset_def = {
    "fire_fallback_reset", cxx_errors::meth<&reset_fn>(), METH_NOARGS,
    "fire_fallback_reset(): zero fire_fallback_counts() and fire_native_counts()."};

}  // namespace
}  // namespace firefb

// ── WeaponSystem's StartFiring writes ───────────────────────────────────────
// (Stage 5b, spec B5.) StartFiring's writes -- `_target_list` (through
// _add_target), `_held_target`, `_held_offset`, `_fire_held`,
// `_force_update` -- are the weapon system's record members since C runtime
// phase 2 Task 11, written by the weapon family's C functions
// (weapons_native.h shared). An object that is no ShipSubsystem has no
// record and is REFUSED, TypeError, before anything is written (T20 slice
// 20-B2: the attribute-write fallback for a test double is gone, Ruling T15
// "no fallbacks"; no caller reached it). read_list reads the target list as
// WeaponSystem's C function does.
namespace owned {

using pyhelp::borrow;
using pyhelp::own;
using pyhelp::Ref;

namespace {

enum F : int { kFireHeld, kForceUpdate };

}  // namespace

// `obj.__dict__` for a type whose `__dict__` is CPython's own: the
// instance dict (built if it was not yet). Null when the type's is not.
Ref instance_dict(PyObject* o) {
    if (PyObject* d = k0_dict_of(o)) return borrow(d);
    if (!typefacts::plain_dict(Py_TYPE(o))) return Ref();
    Ref d = own(PyObject_GenericGetDict(o, nullptr));
    if (!PyDict_CheckExact(d.p)) return Ref();
    return d;
}

namespace {

void check(int rc) {
    if (rc < 0) throw py::error_already_set();
}

// The writes' one type rule: `sys` is a ShipSubsystem (it has a native
// record; its weapon part is made by its constructor or, for an object no
// constructor ran on, by the first write: subsystem_members.h), else
// TypeError.
void require_subsystem(PyObject* sys) {
    if (dauntless::host::subsystems::is_subsystem(sys)) return;
    PyErr_Format(PyExc_TypeError,
                 "%.200s is not a ShipSubsystem: StartFiring's writes are a weapon "
                 "system's record members",
                 Py_TYPE(sys)->tp_name);
    throw py::error_already_set();
}

// `sys.<f> = True` (the held trigger, the force update).
void set_true(PyObject* sys, int f) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_flag(sys, f == kFireHeld ? 0 : 1));
}

// `sys._held_target = value`.
void set_held_target(PyObject* sys, PyObject* value) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_held_target(sys, value));
}

// `sys._held_offset = value`.
void set_held_offset(PyObject* sys, PyObject* value) {
    require_subsystem(sys);
    check(dauntless::host::weapons::shared::set_held_offset(sys, value));
}

// The target list's members (a list), read as WeaponSystem's C function
// reads them (its tidy made). `sys` a ShipSubsystem (require_subsystem
// first: the caller's).
struct ListRead {
    Ref members;
};

ListRead read_list(PyObject* sys) {
    ListRead r;
    PyObject* out = nullptr;
    check(dauntless::host::weapons::shared::target_members(sys, &out));
    r.members = Ref(out);
    return r;
}

// WeaponSystem._add_target(target), its C function.
void add_target(PyObject* sys, PyObject* target) {
    require_subsystem(sys);
    if (target == Py_None) return;
    check(dauntless::host::weapons::shared::add_target(sys, target));
}

}  // namespace
}  // namespace owned

// ── The K1 session, natively (engine/appc/native_combat.py; Stage 5b B4) ────
// native_combat's deleted k1_system and k1_tractor_start (their bindings
// below are called directly), _k1_entry and run_k1 with
// effect_queue.session / session_ended around the run, statement for
// statement (the deleted Python's effects are recorded in tests/fixtures/
// fire_glue_vectors.json.gz, k1/*; _k1_entry and run_k1 stay one-statement
// forwarders to the bindings below). Python is
// called only when there is work:
//   * the entry: RuntimeError unless `_enabled` is exactly True (configured,
//     Stage 7a: nothing makes the mirror live lazily any more);
//     drain() only with a recorded row free (native_base.h) or a
//     non-empty off-main queue (offmain_queue.h);
//     _refresh_stale_launches() only when `_pulse_stale` is not exactly
//     False or a `ws._pulse_modules[script]` is not `sys.modules`'s;
//     resolve_stale_part_slots(ships) only when `_part_swept != _part_gen`
//     or `_part_pending` is non-empty;
//   * the ship list: its `system._target_list` read is made where Python
//     made it (before the entry, every system session), because that read
//     tidies a kernel-cleared list (THE TARGET-LIST READ, below); the list
//     itself (GetParentShip, the members' `__dict__` test) is built only
//     when the part slots need it (those reads have no side effects);
//   * the clocks are replicas of _k1_clocks (the Utopia game time,
//     step_memo.active(), native_combat.now()); a read that raises is
//     answered by the Python clock (which logs, or swallows);
//   * _k1_compute_enter / _exit (spec B12): the take on enter only with an
//     open session, open_scope() unless frame_profiler is exactly off, the
//     row recorded (native_combat._compute_record) only when it has calls
//     and the profiler is not exactly off;
//   * the session's own deferral: the C drain's (effect_drain.h, Stage
//     9+10 D4: its state is C, no effect_queue global is read); a body
//     error gets the delivery error as a note, effect_queue.session's
//     text;
//   * _k1_no_fire / _k1_log_kernel_no_fires only on a no-fire.
// The module state is read and written in place (B4): an exact bool / int /
// container is read here, any other value calls the Python predicate it
// stands for. No App method is checked for an override (the Appc contract).
// Every body pushes nativectx::kEngine. Python errors travel as
// py::error_already_set; a C++ exception from the kernel becomes the
// Python exception the old binding raised (pybind's translators) at the
// point the Python body would have seen it.
// References are raw (Ref), not py::object: a Debug build's py::object
// checks the GIL on every inc/dec. Our design throughout.
namespace k1session {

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

// THE KERNEL SESSION's shared pieces (kernel_session.h; T20 slice 20-I1a:
// moved out of here unchanged).
namespace ks = dauntless::host::kernel_session;
using ks::as_double;
using ks::as_handle;
using ks::call_global;
using ks::caught;
using ks::chain;
using ks::Clocks;
using ks::compute_enter;
using ks::compute_exit;
using ks::Host;
using ks::host;
using ks::import_app;
using ks::kernel;
using ks::other_kind;
using ks::require_configured;
using ks::rethrow_as_python;
using ks::session;
using ks::set_applier;
using ks::slot_of;
using ks::entry;

namespace {

// The row handle `system` carries naming a Subsystem row: true with `*out`.
bool subsystem_row(Host& h, PyObject* sys, std::int64_t* out) {
    Ref s = slot_of(h, sys);
    if (s.p == nullptr || other_kind(h, s.p, cb::Kind::Subsystem)) return false;
    *out = as_handle(s.p);
    return true;
}

// THE TARGET-LIST READ (spec §7.2, "§2 Task 2 premise corrected"). Python's k1_system and
// k1_tractor_start evaluated _k1_system_ships(system) BEFORE _k1_entry,
// every session, and its `system._target_list` read (the deleted
// OwnedRefList.__get__) had a side effect: a list a kernel cleared is tidied (_tidy pops
// `<name>_unnamed` when the row holds no -2 entry and `<name>_keep` when it
// is empty). The read is made here, at that point: owned::read_list,
// WeaponSystem's C read of the record (its tidy made). Returns the members
// (owned), the read's side effects made. Only a ShipSubsystem record carries
// a Subsystem row (row_register.cc refuses the kind for anything else: T20
// slice 20-Z2 B3's census, Ruling T20-41b), so a system that is no
// ShipSubsystem is require_subsystem's TypeError: the Python read it once
// made (counted session_target_list, B13) is gone, its counter kept at 0
// (CC-6: the fire-fallback key set is unchanged).
Ref target_members(Host&, PyObject* sys) {
    owned::require_subsystem(sys);
    owned::ListRead r = owned::read_list(sys);
    return std::move(r.members);
}

// The ships a system session's walk may read part slots of: the parent
// ship and every entry of the system's target list (_k1_system_ships;
// `members` the list as read at the session's start).
Ref system_ships(Host& h, PyObject* sys, PyObject* members) {
    Ref ship = own(PyObject_CallMethodNoArgs(sys, h.s_GetParentShip));
    Ref ships = own(PyList_New(0));
    if (ship.p != Py_None && PyList_Append(ships.p, ship.p) < 0) throw py::error_already_set();
    Ref it = own(PyObject_GetIter(members));
    while (PyObject* t = PyIter_Next(it.p)) {
        Ref item(t);
        if (t == Py_None) continue;
        PyObject* d = nullptr;
        const int found = lookup_attr(t, h.s_dict, &d);
        if (found < 0) throw py::error_already_set();
        Py_XDECREF(d);
        if (found == 1 && PyList_Append(ships.p, t) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    return ships;
}

// The session run's body for `system`: the walk's pins, the applier, the
// session whole.
Ref body(Host& h, PyObject* sys) {
    Ref pins = own(PyDict_New());
    if (sys != nullptr) {   // walk.pin(system)
        Ref s = slot_of(h, sys);
        if (s.p != nullptr && PyDict_SetItem(pins.p, s.p, sys) < 0) throw py::error_already_set();
    }
    Ref prev;
    bool have_prev = false;
    std::uint64_t fresh = 0;
    std::int64_t result = 0;
    try {
        // _applier_context(walk): (pins, None -- the row object table),
        // built inside the try.
        Ref ctx = own(PyTuple_Pack(2, pins.p, Py_None));
        prev = set_applier(ctx.p);
        have_prev = true;
        fresh = kernel([] { return k1_step().no_fire_new; });   // combat_k1_next
        result = kernel([] { return cb::k1_kernel().result(); });
        kernel([] { cb::k1_kernel().end(); });
    } catch (...) {
        // except BaseException: combat_k1_abandon(); raise
        // finally: the previous applier back
        py::error_already_set err = caught();
        try {
            kernel([] {
                cb::k1_kernel().abandon();
                // combat_k1_abandon's binding: trust no offset source.
                cb::mirror().forget_offset_sources();
            });
        } catch (py::error_already_set& x) {
            chain(x, err);
            err = x;
        }
        if (have_prev) {
            try {
                set_applier(prev.p);
            } catch (py::error_already_set& y) {
                chain(y, err);
                err = y;
            }
        }
        throw err;
    }
    set_applier(prev.p);
    if (fresh != 0) {
        Ref names = k1_no_fire_names(fresh);
        dauntless::host::kernel_session::k1_log_kernel_no_fires(names.p);
    }
    return own(PyLong_FromLongLong(result));
}

// run_k1's body: the compute stack, the deferral, the run.
Ref run_session(PyObject* sys) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    compute_enter(h);
    Ref r;
    try {
        r = session(h, [&] { return body(h, sys); });
    } catch (...) {
        py::error_already_set err = caught();
        try {
            compute_exit(h);   // finally
        } catch (py::error_already_set& x) {
            chain(x, err);
            throw;
        }
        throw err;
    }
    compute_exit(h);
    return r;
}

// ── The bodies ────────────────────────────────────────────────────────────

// combat_k1_session_system(system, dt).
void system(PyObject* sys, double dt) {
    // THE MAIN-THREAD RULE first (CPA-53; final review I1): the system
    // session count, a row-less system's no-fire count and once line, and
    // the session are C state, so off the main thread nothing is counted.
    kernel([] { dauntless::host::store_offmain::require_main("combat_k1_session_system"); });
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    firefb::count(firefb::Native::system_session);
    require_configured(h);
    std::int64_t row = -1;
    if (!subsystem_row(h, sys, &row)) {
        dauntless::host::kernel_session::k1_no_fire(h.why_no_row, h.msg_no_row);
        return;
    }
    // _k1_entry(_k1_system_ships(system)): the target list read first.
    Ref members = target_members(h, sys);
    const Clocks c = entry(h, [&] { return system_ships(h, sys, members.p); });
    members = Ref();   // the argument list's lifetime: the entry's call
    kernel([&] { cb::k1_kernel().begin_system(row, dt, c.now, c.use_memo, c.drift); });
    run_session(sys);
}

// combat_k1_session_tractor(system, target, offset).
void tractor_start(PyObject* sys, PyObject* target, PyObject* offset) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    // The engage intent, the weapon record's writes (owned, B5):
    // _add_target, `_fire_held = True`, `_held_target`, `_held_offset`.
    owned::add_target(sys, target);
    owned::set_true(sys, owned::kFireHeld);
    owned::set_held_target(sys, target);
    owned::set_held_offset(sys, offset);
    require_configured(h);    // a loud failure before configure()
    std::int64_t row = -1;
    if (!subsystem_row(h, sys, &row)) {
        dauntless::host::kernel_session::k1_no_fire(h.why_tractor_row, h.msg_tractor_row);
        return;
    }
    // _k1_entry(_k1_system_ships(system)): the target list read first.
    Ref members = target_members(h, sys);
    const Clocks c = entry(h, [&] { return system_ships(h, sys, members.p); });
    members = Ref();   // the argument list's lifetime: the entry's call
    // th = REF_NONE if target is None else _handle_of(target, "Object")
    std::int64_t th = -1;
    if (target != Py_None) {
        Ref s = slot_of(h, target);
        th = (s.p == nullptr || other_kind(h, s.p, cb::Kind::Object))
                 ? cb::kRefUnrepresentable
                 : as_handle(s.p);
    }
    std::optional<std::array<double, 3>> xyz;
    Ref point_cls = own(PyObject_GetAttr(own(PyImport_ImportModule("engine.appc.math")).p,
                                         h.s_TGPoint3));
    const int is_point = PyObject_IsInstance(offset, point_cls.p);
    if (is_point < 0) throw py::error_already_set();
    if (is_point == 1) {
        Ref x = own(PyObject_GetAttr(offset, h.s_x));
        Ref y = own(PyObject_GetAttr(offset, h.s_y));
        Ref z = own(PyObject_GetAttr(offset, h.s_z));
        xyz = std::array<double, 3>{as_double(x.p), as_double(y.p), as_double(z.p)};
    }
    kernel([&] {
        cb::k1_kernel().begin_tractor(row, th, xyz, c.now, c.use_memo, c.drift);
    });
    run_session(sys);
}

// run_k1(dt, system): the begun session run whole; its result (a new
// reference). `dt` is not read (run_k1 never read it).
PyObject* run(double /*dt*/, PyObject* system_or_null) {
    return run_session(system_or_null).release();
}

// _k1_entry(ships): (now, use_memo, drift), a new reference.
PyObject* entry(PyObject* ships) {
    const nativectx::Scope scope(nativectx::kEngine);
    const Clocks c = entry(host(), [&] { return borrow(ships); });
    return own(Py_BuildValue("(dOd)", c.now, c.use_memo ? Py_True : Py_False, c.drift)).release();
}

// ── THE SDK ROUTES (k1_sdk_routes.h; T20 slice 20-Z2 A4, decision Z-4) ────
// The deleted native_combat.k1_dumb_fire / k1_fire / k1_can_fire and their
// glue (_sdk_leaf, _handle_of, _weapon_ship), statement for statement
// (CC-5; its traces are recorded test vectors,
// tests/fixtures/sdk_route_vectors.json.gz). The Python called
// its bindings; each step here is that binding's body: combat_require_live
// (require_configured), combat_k1_no_fire (its main-thread check, then THE
// DRIVER'S NO-FIRES), combat_k1_session_entry (the entry under its native
// context), combat_k1_begin_* / combat_k1_weapon_target /
// combat_k1_can_fire (the kernel, its C++ errors as the binding raised
// them), combat_k1_session_run (run_session) and combat_k1_clear_depleted
// (clear_depleted). Option A: the App methods the glue reached by attribute
// (a subsystem's `_climb_to_ship`, a ship's GetTarget, a non-tube's Fire)
// are the method table's C functions (resolve_native; the attribute only
// for an object no App class declares the name on); the engine Python it
// called (weapon_subsystems._dewarp_blocks_fire, _game_time) is called by
// name at the call (CC-4).

// `obj.<name>(*args)` as the glue's attribute call, under Option A: the C
// function resolve_native finds (unobserved, as the attribute call was),
// else the attribute. Owned.
Ref fixed_call(PyObject* obj, const char* name, std::initializer_list<PyObject*> args) {
    if (const dauntless::host::method_table::Entry* e = dauntless::host::method_table::resolve_native(obj, name))
        return own(dauntless::host::method_table::call_fixed(*e, obj, args.begin(),
                                            static_cast<Py_ssize_t>(args.size())));
    // A new reference released after the call (pyhelp::intern's is held for
    // good: per call it would leak one; 20-Z2 review X m-1).
    std::vector<PyObject*> v;
    v.reserve(args.size() + 1);
    v.push_back(obj);
    v.insert(v.end(), args.begin(), args.end());
    PyObject* const n = PyUnicode_InternFromString(name);
    if (n == nullptr) throw py::error_already_set();
    PyObject* r = PyObject_VectorcallMethod(n, v.data(),
                                            v.size() | PY_VECTORCALL_ARGUMENTS_OFFSET, nullptr);
    Py_DECREF(n);
    return own(r);
}

// hasattr(obj, name), under Option A: an App class declaring `name` on
// obj's MRO, else the attribute lookup.
bool has_attr(PyObject* obj, const char* name) {
    if (dauntless::host::method_table::resolve_native(obj, name) != nullptr) return true;
    PyObject* const n = PyUnicode_InternFromString(name);   // released (X m-1)
    if (n == nullptr) throw py::error_already_set();
    PyObject* v = nullptr;
    const int found = lookup_attr(obj, n, &v);
    Py_DECREF(n);
    if (found < 0) throw py::error_already_set();
    Py_XDECREF(v);
    return found == 1;
}

// _k1_no_fire(why, message): combat_k1_no_fire's body.
void sdk_no_fire(const char* why, const char* message) {
    kernel([] { dauntless::host::store_offmain::require_main("combat_k1_no_fire"); });
    Ref w(PyUnicode_InternFromString(why));     // released (review X m-1)
    Ref m(PyUnicode_FromString(message));
    if (w.p == nullptr || m.p == nullptr) throw py::error_already_set();
    dauntless::host::kernel_session::k1_no_fire(w.p, m.p);
}

// _h.weapon_kind_of_class(type(obj)).
int weapon_kind_of_class(PyObject* obj) {
    const int k = dauntless::host::class_facts::weapon_kind(
        reinterpret_cast<PyObject*>(Py_TYPE(obj)));
    if (k < 0) throw py::error_already_set();
    return k;
}

// _handle_of(value, target): value's row handle when it is a row of
// `kind`, else REF_UNREPRESENTABLE.
std::int64_t handle_of_kind(Host& h, PyObject* value, cb::Kind kind) {
    Ref s = slot_of(h, value);
    if (s.p == nullptr || other_kind(h, s.p, kind)) return cb::kRefUnrepresentable;
    return as_handle(s.p);
}

// _sdk_leaf(weapon, kinds): the Subsystem handle of a leaf kind in
// `kinds`, else nullopt after the counted no-fire "no_row".
std::optional<std::int64_t> sdk_leaf(Host& h, PyObject* weapon,
                                     std::initializer_list<int> kinds) {
    require_configured(h);    // _require_live()
    Ref s = slot_of(h, weapon);
    bool refused = s.p == nullptr || other_kind(h, s.p, cb::Kind::Subsystem);
    if (!refused) {
        const int k = weapon_kind_of_class(weapon);
        refused = std::find(kinds.begin(), kinds.end(), k) == kinds.end();
    }
    if (refused) {
        sdk_no_fire("no_row", "a weapon with no mirror row");
        return std::nullopt;
    }
    return as_handle(s.p);
}

// _weapon_ship(weapon): [ship], or [] when it climbs to none.
Ref weapon_ship(PyObject* weapon) {
    Ref ship = has_attr(weapon, "_climb_to_ship") ? fixed_call(weapon, "_climb_to_ship", {})
                                                  : borrow(Py_None);
    Ref ships = own(PyList_New(0));
    if (ship.p != Py_None && PyList_Append(ships.p, ship.p) < 0) throw py::error_already_set();
    return ships;
}

// combat_k1_session_entry(ships)'s clocks (the binding's native context).
Clocks sdk_entry(Host& h, PyObject* ships) {
    const nativectx::Scope scope(nativectx::kEngine);
    return entry(h, [&] { return borrow(ships); });
}

// combat_k1_weapon_target(h): the weapon row's stamped `_target`.
std::int64_t weapon_target(std::int64_t weapon) {
    return kernel([&] { return cb::mirror().get_ref(weapon, cb::Field::_target); });
}

}  // namespace

// combat_k1_clear_depleted(h): THE MAIN-THREAD RULE first, then a released
// compute's refusal, then the weapon row's `_depleted` := 0.
void clear_depleted(std::int64_t weapon) {
    const int main = dauntless::host::store_offmain::on_main_thread();
    if (main < 0) throw py::error_already_set();
    if (main == 0)
        throw std::runtime_error(
            "combat_k1_clear_depleted: off the main thread (the main "
            "thread only); nothing was written");
    cb::refuse_during_compute("combat_k1_clear_depleted");
    cb::mirror().set_i(weapon, cb::Field::_depleted, 0);
}

namespace {

// THE MAIN-THREAD RULE (CPA-53; Ruling T20-41, over CC-5 parity with the
// frozen Python, which had none): a route writes C state (the kernel's
// session and counts, the no-fires, the latch), so off the main thread it
// refuses first, naming its binding, before anything is read or written.
void sdk_main_only(const char* door) {
    kernel([door] { dauntless::host::store_offmain::require_main(door); });
}

// k1_dumb_fire(tube): None.
void sdk_dumb_fire(PyObject* tube) {
    sdk_main_only("combat_k1_sdk_dumb_fire");
    Host& h = host();
    if (weapon_kind_of_class(tube) != 8) {
        Ref blocks = own(dauntless::host::callout::call_mod(
            "engine.appc.weapon_subsystems", "_dewarp_blocks_fire", {tube}));
        if (!truth(blocks.p))       // the warp-in hold, as a tube's
            fixed_call(tube, "Fire", {Py_None, Py_None});   // Fire(target=None, offset=None)
        return;
    }
    const std::optional<std::int64_t> w = sdk_leaf(h, tube, {8});
    if (!w) return;
    Ref ships = weapon_ship(tube);
    const Clocks c = sdk_entry(h, ships.p);
    kernel([&] { cb::k1_kernel().begin_dumb(*w, c.now, c.use_memo, c.drift); });
    run_session(nullptr);
}

// k1_fire(weapon, target, offset): Fire's bool.
bool sdk_fire(PyObject* weapon, PyObject* target, PyObject* offset) {
    sdk_main_only("combat_k1_sdk_fire");
    Host& h = host();
    const std::optional<std::int64_t> w = sdk_leaf(h, weapon, {5, 6, 7, 8});
    if (!w) return false;
    const std::int64_t th =
        target == Py_None ? -1 : handle_of_kind(h, target, cb::Kind::Object);
    if (th == cb::kRefUnrepresentable) {
        sdk_no_fire("unnamed_target", "a Fire whose target the mirror cannot name");
        return false;
    }
    Ref ships = weapon_ship(weapon);
    if (target != Py_None && PyList_Append(ships.p, target) < 0) throw py::error_already_set();
    // The cannon decision's `ship.GetTarget()` fallback (target None, no
    // stamped _target): SDK state the mirror does not hold, read here.
    std::optional<std::int64_t> ship_target;
    if (target == Py_None && weapon_target(*w) == -1 && PyList_GET_SIZE(ships.p) > 0 &&
        has_attr(PyList_GET_ITEM(ships.p, 0), "GetTarget")) {
        Ref first = borrow(PyList_GET_ITEM(ships.p, 0));
        Ref st = fixed_call(first.p, "GetTarget", {});
        ship_target = st.p == Py_None ? -1 : handle_of_kind(h, st.p, cb::Kind::Object);
    }
    const Clocks c = sdk_entry(h, ships.p);
    std::optional<std::array<double, 3>> xyz;
    Ref point_cls = own(dauntless::host::callout::mod_attr("engine.appc.math", "TGPoint3"));
    const int is_point = PyObject_IsInstance(offset, point_cls.p);
    if (is_point < 0) throw py::error_already_set();
    if (is_point == 1) {
        Ref x = own(PyObject_GetAttr(offset, h.s_x));
        Ref y = own(PyObject_GetAttr(offset, h.s_y));
        Ref z = own(PyObject_GetAttr(offset, h.s_z));
        xyz = std::array<double, 3>{as_double(x.p), as_double(y.p), as_double(z.p)};
    }
    kernel([&] {
        cb::k1_kernel().begin_fire(*w, th, xyz, ship_target, c.now, c.use_memo, c.drift);
    });
    const bool fired = truth(run_session(nullptr).p);
    if (target != Py_None && th >= 0) {
        // The kernel wrote `_target = target` in the row only: keep the
        // referent alive as a Python write would (OwnedRef's `_keep`; spec
        // §3.3, the Task 7 ruling). Liveness only, never read.
        try {
            if (weapon_target(*w) == th) {
                // Held names (review X m-1): Host's "__dict__", a static
                // for the keep's key.
                static PyObject* const s_keep = pyhelp::intern("_target_keep");
                Ref d = own(PyObject_GetAttr(weapon, h.s_dict));
                if (s_keep == nullptr || PyObject_SetItem(d.p, s_keep, target) < 0)
                    throw py::error_already_set();
            }
        } catch (py::error_already_set& e) {
            if (!e.matches(PyExc_ValueError)) throw;   // except ValueError: pass
        }
    }
    return fired;
}

// k1_can_fire(weapon): CanFire's int.
long sdk_can_fire(PyObject* weapon) {
    sdk_main_only("combat_k1_sdk_can_fire");
    Host& h = host();
    const std::optional<std::int64_t> w = sdk_leaf(h, weapon, {5, 6, 7, 8});
    if (!w) return 0;
    double now = 0.0;
    if (weapon_kind_of_class(weapon) == 8) {
        Ref t = own(dauntless::host::callout::call_mod("engine.appc.weapon_subsystems",
                                                       "_game_time", {}));
        now = as_double(t.p);
    }
    cb::CanFireResult r;
    try {
        r = kernel([&] { return cb::k1_kernel().sdk_can_fire(*w, now); });
    } catch (py::error_already_set& e) {
        if (!e.matches(PyExc_ValueError)) throw;
        sdk_no_fire("sdk_can_fire", "a CanFire the mirror cannot answer");
        return 0;
    }
    if (r.clear_depleted)
        kernel([&] { clear_depleted(*w); });   // the latch clear, in the record
    return r.ok ? 1 : 0;
}

// The routes' bindings (tests: a non-leaf object reaches no SDK method).
PyObject* sdk_dumb_fire_fn(PyObject*, PyObject* tube) {
    return boundary([&]() -> PyObject* {
        sdk_dumb_fire(tube);
        Py_RETURN_NONE;
    });
}

PyObject* sdk_fire_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) {
        PyErr_SetString(PyExc_TypeError, "combat_k1_sdk_fire(weapon, target, offset)");
        return nullptr;
    }
    return boundary([&]() -> PyObject* {
        return Py_NewRef(sdk_fire(args[0], args[1], args[2]) ? Py_True : Py_False);
    });
}

PyObject* sdk_can_fire_fn(PyObject*, PyObject* weapon) {
    return boundary([&]() -> PyObject* { return PyLong_FromLong(sdk_can_fire(weapon)); });
}

// ── The bindings ──────────────────────────────────────────────────────────

bool arity(const char* name, Py_ssize_t nargs, Py_ssize_t want) {
    if (nargs == want) return true;
    PyErr_Format(PyExc_TypeError, "%s() takes %zd arguments (%zd given)", name, want, nargs);
    return false;
}

PyObject* system_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (!main_first("combat_k1_session_system")) return nullptr;
    if (!arity("combat_k1_session_system", nargs, 2)) return nullptr;
    return boundary([&]() -> PyObject* {
        system(args[0], as_double(args[1]));
        Py_RETURN_NONE;
    });
}

PyObject* tractor_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    // THE MAIN-THREAD RULE first (CPA-53; the hygiene phase's slice 1.1):
    // before the arity check and the engage intent's writes.
    if (!main_first("combat_k1_session_tractor")) return nullptr;
    if (!arity("combat_k1_session_tractor", nargs, 3)) return nullptr;
    return boundary([&]() -> PyObject* {
        tractor_start(args[0], args[1], args[2]);
        Py_RETURN_NONE;
    });
}

PyObject* run_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    // THE MAIN-THREAD RULE first (Ruling T20-48): the session it runs is a
    // released compute and its applier, compute stack and offsets are C state.
    if (!main_first("combat_k1_session_run")) return nullptr;
    // run_k1(dt, system=None): `dt` is not read (run_k1 never read it).
    PyObject* sys = Py_None;
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    if (nargs < 1 || nargs > 2 || nargs + nkw > 2) {
        PyErr_SetString(PyExc_TypeError, "combat_k1_session_run(dt, system=None)");
        return nullptr;
    }
    if (nargs == 2) sys = args[1];
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, i);
        if (nargs == 2 || PyUnicode_CompareWithASCIIString(k, "system") != 0) {
            PyErr_Format(PyExc_TypeError, "combat_k1_session_run() got an unexpected keyword %R", k);
            return nullptr;
        }
        sys = args[nargs + i];
    }
    // `dt` (args[0]) is not read, as run_k1 never read it.
    return boundary([&]() -> PyObject* { return run(0.0, sys == Py_None ? nullptr : sys); });
}

PyObject* entry_fn(PyObject*, PyObject* ships) {
    return boundary([&]() -> PyObject* { return entry(ships); });
}

PyMethodDef system_def = {
    "combat_k1_session_system",
    cxx_errors::meth<&system_fn>(), METH_FASTCALL,
    "combat_k1_session_system(system, dt): WeaponSystem.StartFiring's immediate update "
    "(dt 0) as one session (the deleted Python's effects: tests/fixtures/"
    "fire_glue_vectors.json.gz). A system with no Subsystem row does not fire (k1_no_fire "
    "no_row, logged once); the ships whose part slots the walk reads are resolved at the "
    "entry when stale."};
PyMethodDef tractor_def = {
    "combat_k1_session_tractor",
    cxx_errors::meth<&tractor_fn>(), METH_FASTCALL,
    "combat_k1_session_tractor(system, target, offset): TractorBeamSystem.StartFiring "
    "after its gates: the engage intent written (refusing a non-subsystem), then the "
    "engage as one system session (the range check, the engage at `offset`, the firing "
    "edge's event). A system with no row engages nothing (k1_no_fire tractor_row, logged "
    "once)."};
PyMethodDef run_def = {
    "combat_k1_session_run",
    cxx_errors::meth<&run_fn>(),
    METH_FASTCALL | METH_KEYWORDS,
    "combat_k1_session_run(dt, system=None) -> int: native_combat.run_k1's body: the "
    "begun session run whole inside its own deferral; its result."};
PyMethodDef entry_def = {
    "combat_k1_session_entry", cxx_errors::meth<&entry_fn>(), METH_O,
    "combat_k1_session_entry(ships) -> (now, use_memo, drift): native_combat._k1_entry's "
    "body: the drain point, stale launches and part slots, then the clocks."};
PyMethodDef sdk_dumb_fire_def = {
    "combat_k1_sdk_dumb_fire", cxx_errors::meth<&sdk_dumb_fire_fn>(), METH_O,
    "combat_k1_sdk_dumb_fire(tube): Weapon.FireDumb's route (k1_sdk_routes.h): a tube's "
    "one-tube dumb-fire session, a non-tube's own Fire past the warp-in hold."};
PyMethodDef sdk_fire_def = {
    "combat_k1_sdk_fire", cxx_errors::meth<&sdk_fire_fn>(), METH_FASTCALL,
    "combat_k1_sdk_fire(weapon, target, offset) -> bool: Fire's route (k1_sdk_routes.h): a "
    "one-weapon native session."};
PyMethodDef sdk_can_fire_def = {
    "combat_k1_sdk_can_fire", cxx_errors::meth<&sdk_can_fire_fn>(), METH_O,
    "combat_k1_sdk_can_fire(weapon) -> int: CanFire's route (k1_sdk_routes.h): the native "
    "rule, its depleted latch cleared in the row."};

}  // namespace
}  // namespace k1session

// THE SDK ROUTES' C API (k1_sdk_routes.h): weapons_native.cc's Weapon
// methods call these directly.
namespace dauntless::host::k1_sdk_routes {
PyObject* dumb_fire(PyObject* tube) { return k1session::sdk_dumb_fire_fn(nullptr, tube); }
PyObject* fire(PyObject* weapon, PyObject* target, PyObject* offset) {
    PyObject* a[3] = {weapon, target, offset};
    return k1session::sdk_fire_fn(nullptr, a, 3);
}
PyObject* can_fire(PyObject* weapon) { return k1session::sdk_can_fire_fn(nullptr, weapon); }
}  // namespace dauntless::host::k1_sdk_routes

// ── StartFiring, natively: one body, four kinds (Stage 5b B1, B2, B5, B10) ──
// install_start_firing(cls, kind) sets `cls.StartFiring` to a C method
// descriptor, `StartFiring(self, target=None, offset=None)`, its kind fixed
// at install (engine/appc/weapon_subsystems.py installs WeaponSystem "base",
// _HeldFireWeaponSystem "held", TorpedoSystem "torpedo", TractorBeamSystem
// "tractor"). Python callers reach it through the MRO as before -- an
// unbound `WeaponSystem.StartFiring(phasers, t)` runs the base kind -- and
// see a class or instance patch of StartFiring as Python does. All four run
// ONE body, start_firing(sys, target, offset, kind) (the deleted Python
// bodies' effects: tests/fixtures/fire_effect_vectors.json.gz), which pushes
// nativectx::kEngine:
//   * the held kind's `target is None` bail; the tractor's `not self.IsOn()
//     or target is None` bail, in that order (IsOn as `_is_on`);
//   * THE PRESCAN (B2), before any gate (can_detect writes its latch and
//     memo): native_combat._enabled exactly True; no push queued
//     (the off-main queue empty; a pending row free is no reason: B2 as
//     amended, 5b spec §7); the
//     system's live Subsystem row of a weapon-
//     system kind, its class reading attributes generically; its climbed
//     ship's live, damageable, placed Object row; a non-None target's live,
//     placed Object row; for a phaser system both
//     containing sets answerable; and the gates without side effects
//     answered from the rows -- offline (weapon_system_offline), cloak
//     (cloak_blocks_fire), dewarp (the ship row's `arriving`) and the
//     torpedo kind's ammo (current_ammo_type) -- none throwing. Any of these
//     failing counts its key (firefb, B13) and runs THE FALLBACK;
//   * with rows: the ammo gate (a finite empty type calls the engine's
//     TorpedoSystem._post_cant_fire, captured at install, and returns: B10),
//     IsOn as `_is_on`, offline / cloak / dewarp, then the tractor engages
//     (k1session::tractor_start) or, for a target, detect -- the C
//     can_detect (sensor_queries::can_detect_rows, counted there; a kernel
//     refusal reads NOT detectable), any error read as detectable (the
//     gate's `except Exception`) -- and engage (a phaser system's
//     PHASER_MAX_RANGE_GU; pulse and tractor True; torpedo none); then the
//     writes (owned, B5) in the old order and k1session::system(sys, 0.0);
//   * THE FALLBACK (B2): the deleted Python preambles as the Python calls
//     they made (GetCurrentAmmoType, `getattr(ammo, "_unlimited", True)`,
//     GetAvailable), then the old body: every gate called
//     back at its module-global name in the reference's order, `self.
//     _can_engage(self.GetParentShip(), target)` when the object has one;
//     the same writes and sessions.
// No App method is checked for a Python override or patch (native App layer
// Stage 4b §2.5, Stage 5b B3; the Appc contract, our design): with rows a
// patched gate, IsDisabled, GetParentShip, _can_engage or _post_cant_fire
// is not called; nor is a patched IsOn (the tractor's bail reads `_is_on`,
// as the base body does). kind_of(type) (fire::update's dispatch) is isinstance
// against the four installed classes, tractor first, memoised on the type's
// version tag. References are raw (Ref), not py::object: a Debug build's
// py::object checks the GIL on every inc/dec.
namespace startfire {

namespace cb = dauntless::combat;

using pyhelp::borrow;
using pyhelp::call;
using pyhelp::global;
using pyhelp::lookup_attr;
using pyhelp::own;
using pyhelp::Ref;
using pyhelp::truth;

constexpr int kKinds = 4;
constexpr const char* kKindNames[kKinds] = {"base", "held", "torpedo", "tractor"};

// Subsystem weapon_kind codes (mirror.h).
constexpr std::int64_t kPhaserSystem = 1, kTorpedoSystem = 4;

namespace {

// What install_start_firing set: each kind's class and the qualified name
// its errors name, TorpedoSystem._post_cant_fire as it was at install.
struct Installed {
    PyObject* cls[kKinds] = {};
    std::string qual[kKinds];
    PyObject* post_cant_fire = nullptr;
    unsigned int gen = 1;
};

Installed& installed() {
    static Installed* i = new Installed();
    return *i;
}

}  // namespace

PyObject* need(PyObject* o) {
    if (o == nullptr) throw py::error_already_set();
    return o;
}

Host& host() {
    static Host* h = [] {
        auto* p = new Host();
        auto intern = [](const char* s) { return need(PyUnicode_InternFromString(s)); };
        auto globals_of = [](const char* name) {
            PyObject* m = need(PyImport_ImportModule(name));  // held
            return PyModule_GetDict(m);
        };
        p->ws_d = globals_of("engine.appc.weapon_subsystems");
        p->s_is_on = intern("_is_on");
        p->s_is_offline = intern("_is_offline");
        p->s_cloak_blocks = intern("_cloak_blocks_fire");
        p->s_dewarp_blocks = intern("_dewarp_blocks_fire");
        p->s_target_undetectable = intern("_target_undetectable");
        p->s_can_engage = intern("_can_engage");
        p->s_GetParentShip = intern("GetParentShip");
        p->s_GetCurrentAmmoType = intern("GetCurrentAmmoType");
        p->s_GetAvailable = intern("GetAvailable");
        p->s_getattribute = intern("__getattribute__");
        p->object_getattribute = _PyType_Lookup(&PyBaseObject_Type, p->s_getattribute);
        if (p->object_getattribute == nullptr) throw std::logic_error("object has no __getattribute__");
        p->zero = need(PyLong_FromLong(0));
        p->one = need(PyLong_FromLong(1));
        p->float_zero = need(PyFloat_FromDouble(0.0));
        return p;
    }();
    return *h;
}

namespace {

// o.<name>: the instance dict's value for a plain type whose own attribute
// has no __get__, else the generic read.
K0_INLINE Ref attr(PyObject* o, PyObject* name) {
    PyTypeObject* t = o->ob_type;
    if (reads_of(t).plain) {
        PyObject* descr = _PyType_Lookup(t, name);  // borrowed
        if (descr == nullptr || descr->ob_type->tp_descr_get == nullptr) {
            if (PyObject* d = k0_dict_of(o)) {
                PyObject* v = PyDict_GetItemWithError(d, name);  // borrowed
                if (v != nullptr) return borrow(v);
                if (PyErr_Occurred()) throw py::error_already_set();
            }
        }
    }
    return own(PyObject_GetAttr(o, name));
}

// hasattr(o, name). A plain type's own plain function is found (its __get__
// cannot fail).
K0_INLINE bool has(PyObject* o, PyObject* name) {
    PyTypeObject* t = o->ob_type;
    if (reads_of(t).plain) {
        PyObject* descr = _PyType_Lookup(t, name);
        if (descr != nullptr && PyFunction_Check(descr)) return true;
    }
    PyObject* r = nullptr;
    const int found = lookup_attr(o, name, &r);
    if (found < 0) throw py::error_already_set();
    Py_XDECREF(r);
    return found == 1;
}

// o.<name>(*args): `o` and up to kMethodArgs arguments copied into a fixed
// array, the bound checked first (a longer list is a programming error,
// refused in every build, never a write past the array).
constexpr std::size_t kMethodArgs = 4;
K0_INLINE Ref method(PyObject* o, PyObject* name, std::initializer_list<PyObject*> args) {
    if (args.size() > kMethodArgs) throw std::logic_error("startfire::method: too many arguments");
    PyObject* a[kMethodArgs + 1];
    std::size_t n = 0;
    a[n++] = o;
    for (PyObject* x : args) a[n++] = x;
    return own(PyObject_VectorcallMethod(name, a, n, nullptr));
}

// `if <gate>(*args): return` -- the reference body's global, called.
K0_INLINE bool gate(PyObject* name, std::initializer_list<PyObject*> args) {
    Ref fn = global(host().ws_d, name);
    return truth(call(fn.p, args).p);
}

// TorpedoSystem._post_cant_fire as captured at install (B10), called.
void post_cant_fire(PyObject* sys) {
    PyObject* fn = installed().post_cant_fire;
    if (fn == nullptr) {
        PyErr_SetString(PyExc_RuntimeError,
                        "StartFiring: TorpedoSystem was not installed (install_start_firing)");
        throw py::error_already_set();
    }
    call(fn, {sys});
}

// ── kind_of ─────────────────────────────────────────────────────────────────

struct KindSlot {
    PyTypeObject* type = nullptr;
    unsigned int tag = 0, gen = 0;
    int kind = -1;
};
constexpr std::size_t kKindSlots = 64;

}  // namespace

// The kind fire::update runs for a system of type `t`: isinstance against
// the installed classes, TractorBeamSystem, TorpedoSystem,
// _HeldFireWeaponSystem, WeaponSystem in that order; nullopt for none.
// Memoised on the type's version tag (and the install generation).
std::optional<Kind> kind_of(PyTypeObject* t) {
    static auto* table = new KindSlot[kKindSlots];
    KindSlot& e = table[(reinterpret_cast<std::uintptr_t>(t) >> 4) % kKindSlots];
    const unsigned int tag = typefacts::tag_for(t);
    const Installed& in = installed();
    if (e.type != t || e.tag != tag || tag == 0 || e.gen != in.gen) {
        e.type = t;
        e.tag = tag;
        e.gen = in.gen;
        e.kind = -1;
        for (Kind k : {Kind::Tractor, Kind::Torpedo, Kind::Held, Kind::Base}) {
            PyObject* c = in.cls[static_cast<int>(k)];
            if (c != nullptr && PyType_IsSubtype(t, reinterpret_cast<PyTypeObject*>(c))) {
                e.kind = static_cast<int>(k);
                break;
            }
        }
    }
    if (e.kind < 0) return std::nullopt;
    return static_cast<Kind>(e.kind);
}

// ── The prescan (B2) ────────────────────────────────────────────────────────

using firefb::Key;

namespace {

// What the rows answered.
struct Rows {
    std::int64_t sys = -1, ship = -1, target = -1, weapon_kind = 0;
    bool offline = false, cloak = false, dewarp = false, ammo_empty = false;
};

}  // namespace

bool xform_ok(const cb::Mirror& m, const cb::ObjectRow& o) {
    if (o.xform_index < 0 || o.xform_gen < 0 ||
        o.xform_index > std::numeric_limits<std::uint32_t>::max() ||
        o.xform_gen > std::numeric_limits<std::uint32_t>::max())
        return false;
    return m.store().valid(static_cast<std::uint32_t>(o.xform_index),
                           static_cast<std::uint32_t>(o.xform_gen));
}

// The row handle `obj` carries (native_base.h) naming a row of `kind`: its
// handle, else -1.
std::int64_t row_of(Host&, PyObject* obj, cb::Kind kind) {
    return dauntless::host::native_base::handle_of(obj, kind);
}

namespace {

// The rows answer every gate of `kind` (nullopt, `r` filled), or the key
// of the first thing they cannot answer. Reads only; runs no Python.
std::optional<Key> prescan(Host& h, PyObject* sys, PyObject* target, Kind kind, Rows& r) {
    {
        // A queued push (a write made off the main thread, waiting for the
        // drain) leaves its row behind its Python copy. The gates read rows
        // well past the system, ship and target (children, the parent
        // system, the cloak, the ammo, and through can_detect the set's
        // sensors, nebulae and rocks), so any queued push counts as one
        // they may read. Pending row FREES do not: a freed row is a
        // collected object's, never one held alive here, and the Python
        // gates' own native can_detect never drained them either (spec
        // §7.2, "B2 amended"; stock play queues no push: every write is the main
        // thread's).
        if (dauntless::host::offmain_queue::nonempty()) return Key::prescan_pending;
    }
    const cb::Mirror& m = cb::mirror();
    r.sys = row_of(h, sys, cb::Kind::Subsystem);
    const cb::SubsystemRow* s = r.sys < 0 ? nullptr : m.subsystem(r.sys);
    if (s == nullptr) return Key::prescan_system_row;
    r.weapon_kind = s->weapon_kind;
    if (r.weapon_kind < kPhaserSystem || r.weapon_kind > kTorpedoSystem || !reads_of(Py_TYPE(sys)).plain)
        return Key::prescan_kind;
    try {
        r.ship = cb::climb_to_ship_of(m, r.sys);
    } catch (const std::invalid_argument&) {
        return Key::prescan_ship_row;
    }
    const cb::ObjectRow* so = r.ship < 0 ? nullptr : m.object(r.ship);
    if (so == nullptr || !so->is_damageable || !xform_ok(m, *so)) return Key::prescan_ship_row;
    const cb::ObjectRow* to = nullptr;
    if (target != Py_None) {
        r.target = row_of(h, target, cb::Kind::Object);
        to = r.target < 0 ? nullptr : m.object(r.target);
        if (to == nullptr || !xform_ok(m, *to)) return Key::prescan_target_row;
    }
    // The range gate runs after can_detect (which writes its latch and
    // memo): everything it reads must answer now. _same_set reads both
    // containing sets.
    if (to != nullptr && r.weapon_kind == kPhaserSystem) {
        auto set_ok = [&](std::int64_t sh) { return sh == -1 || (sh >= 0 && m.set(sh) != nullptr); };
        if (!set_ok(so->_containing_set) || !set_ok(to->_containing_set)) return Key::prescan_sets;
    }
    try {
        r.offline = cb::weapon_system_offline(m, r.sys);
        r.cloak = cb::cloak_blocks_fire(m, r.ship);
        r.dewarp = so->arriving != 0;   // warp_state.is_arriving (pushed)
        if (kind == Kind::Torpedo) {
            // `finite and ammo.GetAvailable() <= 0`; finite: `ammo is not
            // None and not getattr(ammo, "_unlimited", True)`.
            const cb::AmmoRow* ammo = cb::current_ammo_type(m, *s);
            r.ammo_empty = ammo != nullptr && !ammo->_unlimited && ammo->_available <= 0;
        }
    } catch (const std::invalid_argument&) {
        return Key::prescan_gate_row;
    }
    return std::nullopt;
}

// ── The body ────────────────────────────────────────────────────────────────

// `not _target_undetectable(self, target)` with rows: the C can_detect for
// the pair (sensor_queries::can_detect_rows: step_memo, the two clocks, the
// kernel; counted there; a kernel refusal reads NOT detectable, Ruling
// T20k-1 K-5), inside the gate's `except Exception: return False`: only an
// Exception reads "detectable"; a BaseException that is not one
// (KeyboardInterrupt, SystemExit, from a clock's Python) propagates.
bool detectable(const Rows& r) {
    const int got = dauntless::host::sensor_queries::can_detect_rows(r.ship, r.target);
    if (got >= 0) return got == 1;
    if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
    PyErr_Clear();
    return true;   // raised past can_detect, caught by the gate
}

// StartFiring's writes, in the old body's order (B5).
void writes(PyObject* sys, PyObject* target, PyObject* offset) {
    owned::add_target(sys, target);
    owned::set_held_target(sys, target);
    owned::set_held_offset(sys, offset);
    owned::set_true(sys, owned::kFireHeld);
    owned::set_true(sys, owned::kForceUpdate);   // SetForceUpdate(1): bool(1)
}

// PoweredSubsystem.IsOn's `_is_on`: a ShipSubsystem's is its record's (C
// runtime phase 2 Task 9, subsystems_native.h); a stand-in's, its attribute.
bool sys_is_on(Host& h, PyObject* sys) {
    if (const auto* rec = dauntless::host::subsystems::record_of(sys)) return rec->powered()._is_on != 0;
    return truth(attr(sys, h.s_is_on).p);
}

// The rows answered every gate.
void native(Host& h, PyObject* sys, PyObject* target, PyObject* offset, Kind kind, const Rows& r) {
    if (kind == Kind::Torpedo && r.ammo_empty) {
        post_cant_fire(sys);
        return;
    }
    // if not self.IsOn(): return -- PoweredSubsystem.IsOn's `_is_on` (the
    // tractor's was read first, by start_firing)
    if (kind != Kind::Tractor && !sys_is_on(h, sys)) return;
    if (r.offline || r.cloak || r.dewarp) return;
    if (kind == Kind::Tractor) {
        k1session::tractor_start(sys, target, offset);
        return;
    }
    if (target != Py_None) {
        if (!detectable(r)) return;
        // _can_engage: PhaserSystem's PHASER_MAX_RANGE_GU; _HeldFire's True
        // (pulse, tractor); TorpedoSystem has none.
        const cb::Mirror& m = cb::mirror();
        if (r.weapon_kind == kPhaserSystem &&
            !cb::_target_within_range_gu(m, r.ship, r.target, m.globals().PHASER_MAX_RANGE_GU))
            return;
    }
    writes(sys, target, offset);
    k1session::system(sys, 0.0);
}

// The old body (WeaponSystem.StartFiring's, frozen as start_firing_py),
// its gates called back by name.
void base_python(Host& h, PyObject* sys, PyObject* target, PyObject* offset) {
    // if not self.IsOn(): return -- PoweredSubsystem.IsOn's `_is_on`
    if (!sys_is_on(h, sys)) return;
    if (gate(h.s_is_offline, {sys})) return;
    if (gate(h.s_cloak_blocks, {sys})) return;
    if (gate(h.s_dewarp_blocks, {sys})) return;
    if (gate(h.s_target_undetectable, {sys, target})) return;
    // if (target is not None and hasattr(self, "_can_engage")
    //         and not self._can_engage(self.GetParentShip(), target)): return
    if (target != Py_None) {
        // `self._can_engage` as native code calls it (C runtime phase 2
        // Task 11, THE RULE): the weapon family's C function, called by
        // its row's flags (call_fixed: nothing ties a row's flags to its
        // function's signature); only an object no App class declares it
        // on is asked by attribute.
        if (const dauntless::host::method_table::Entry* e =
                dauntless::host::method_table::resolve_fixed(sys, "_can_engage")) {
            Ref ship = method(sys, h.s_GetParentShip, {});
            PyObject* a[2] = {ship.p, target};
            if (!truth(own(dauntless::host::method_table::call_fixed(*e, sys, a, 2)).p)) return;
        } else if (has(sys, h.s_can_engage)) {
            Ref engage = attr(sys, h.s_can_engage);
            Ref ship = method(sys, h.s_GetParentShip, {});
            if (!truth(call(engage.p, {ship.p, target}).p)) return;
        }
    }
    writes(sys, target, offset);
    k1session::system(sys, 0.0);
}

// THE FALLBACK (spec B2): each kind's deleted preamble as the Python calls it
// made, then the old body.
void fallback(Host& h, PyObject* sys, PyObject* target, PyObject* offset, Kind kind) {
    if (kind == Kind::Torpedo) {
        // ammo = self.GetCurrentAmmoType()
        // finite = ammo is not None and not getattr(ammo, "_unlimited", True)
        // if finite and ammo.GetAvailable() <= 0: self._post_cant_fire(); return
        Ref ammo = method(sys, h.s_GetCurrentAmmoType, {});
        bool finite = false;
        if (ammo.p != Py_None) {
            // The ammo type's record (C runtime phase 2 Task 11c,
            // ammo_native.h); a test double's attribute.
            int unlimited = 1;
            if (dauntless::host::ammo::unlimited(ammo.p, true, &unlimited) < 0)
                throw py::error_already_set();
            finite = unlimited == 0;
        }
        if (finite) {
            Ref available = method(ammo.p, h.s_GetAvailable, {});
            const int le = PyObject_RichCompareBool(available.p, h.zero, Py_LE);
            if (le < 0) throw py::error_already_set();
            if (le == 1) {
                post_cant_fire(sys);
                return;
            }
        }
    } else if (kind == Kind::Tractor) {
        // (`not self.IsOn() or target is None` was read by start_firing)
        if (gate(h.s_is_offline, {sys})) return;
        if (gate(h.s_cloak_blocks, {sys})) return;
        if (gate(h.s_dewarp_blocks, {sys})) return;
        k1session::tractor_start(sys, target, offset);
        return;
    }
    base_python(h, sys, target, offset);
}

}  // namespace

void start_firing(PyObject* sys, PyObject* target, PyObject* offset, Kind kind) {
    const nativectx::Scope scope(nativectx::kEngine);
    Host& h = host();
    firefb::count(firefb::Native::start_firing);
    if (kind == Kind::Tractor) {
        // TractorBeamSystem's `if not self.IsOn() or target is None: return`,
        // in that order: IsOn as PoweredSubsystem.IsOn reads it (`_is_on`,
        // as the base body reads it), then the None bail.
        if (!sys_is_on(h, sys) || target == Py_None) return;
    } else if (kind == Kind::Held && target == Py_None) {
        return;   // _HeldFireWeaponSystem's `target is None` bail
    }
    Rows r;
    if (const std::optional<Key> why = prescan(h, sys, target, kind, r)) {
        firefb::count(*why);
        fallback(h, sys, target, offset, kind);
        return;
    }
    native(h, sys, target, offset, kind, r);
}

namespace {

// ── The descriptor ──────────────────────────────────────────────────────────

// `StartFiring(self, target=None, offset=None)`'s arguments, bound as
// CPython binds a Python function's (keywords first, then the positional
// count), its TypeErrors with the function's qualified name.
bool bind(Kind kind, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames,
          PyObject** target, PyObject** offset) {
    const char* qual = installed().qual[static_cast<int>(kind)].c_str();
    PyObject** slots[2] = {target, offset};
    bool set[2] = {false, false};
    for (Py_ssize_t i = 0; i < nargs && i < 2; ++i) {
        *slots[i] = args[i];
        set[i] = true;
    }
    const Py_ssize_t nkw = kwnames == nullptr ? 0 : PyTuple_GET_SIZE(kwnames);
    for (Py_ssize_t i = 0; i < nkw; ++i) {
        PyObject* k = PyTuple_GET_ITEM(kwnames, i);
        int which = -1;
        if (PyUnicode_CompareWithASCIIString(k, "target") == 0) which = 0;
        else if (PyUnicode_CompareWithASCIIString(k, "offset") == 0) which = 1;
        else if (PyUnicode_CompareWithASCIIString(k, "self") == 0) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument 'self'", qual);
            return false;
        }
        if (which < 0) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%S'", qual, k);
            return false;
        }
        if (set[which]) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%S'", qual, k);
            return false;
        }
        *slots[which] = args[nargs + i];
        set[which] = true;
    }
    if (nargs > 2) {
        PyErr_Format(PyExc_TypeError,
                     "%s() takes from 1 to 3 positional arguments but %zd were given", qual,
                     nargs + 1);
        return false;
    }
    return true;
}

template <Kind K>
PyObject* descriptor_fn(PyObject* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject* target = Py_None;
    PyObject* offset = Py_None;
    if (!bind(K, args, PyVectorcall_NARGS(nargs), kwnames, &target, &offset)) return nullptr;
    // The arguments are the caller's, held for the call.
    return pyhelp::boundary([&]() -> PyObject* {
        start_firing(self, target, offset, K);
        Py_RETURN_NONE;
    });
}

#define DAUNTLESS_STARTFIRING_DOC(what)                                              \
    "StartFiring($self, /, target=None, offset=None)\n--\n\n" what                     \
    " (one C body: k1_session_bindings.cc, namespace startfire; the deleted "        \
    "Python bodies' effects: tests/fixtures/fire_effect_vectors.json.gz)."

PyMethodDef descriptor_defs[kKinds] = {
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Base>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("Arm the BC tick: the gates, the writes, one immediate K1 "
                               "update (dt 0)")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Held>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("No target, nothing to fire at; else the base kind")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Torpedo>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("The ammo reserve gate (ET_CANT_FIRE on a finite empty type), "
                               "then the base kind")},
    {"StartFiring",
     cxx_errors::meth<&descriptor_fn<Kind::Tractor>>(),
     METH_FASTCALL | METH_KEYWORDS,
     DAUNTLESS_STARTFIRING_DOC("The gates, then the native engage (the intent recorded "
                               "before the range check)")},
};

#undef DAUNTLESS_STARTFIRING_DOC

// install_start_firing(cls, kind).
PyObject* install_fn(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 2) {
        PyErr_Format(PyExc_TypeError, "install_start_firing() takes 2 arguments (%zd given)", nargs);
        return nullptr;
    }
    PyObject* cls = args[0];
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "install_start_firing: cls must be a class");
        return nullptr;
    }
    int k = -1;
    for (int i = 0; i < kKinds; ++i)
        if (PyUnicode_Check(args[1]) && PyUnicode_CompareWithASCIIString(args[1], kKindNames[i]) == 0)
            k = i;
    if (k < 0) {
        PyErr_Format(PyExc_ValueError,
                     "install_start_firing: kind must be base, held, torpedo or tractor, not %R",
                     args[1]);
        return nullptr;
    }
    return pyhelp::boundary([&]() -> PyObject* {
        Installed& in = installed();
        Ref qual = own(PyObject_GetAttrString(cls, "__qualname__"));
        const char* q = PyUnicode_AsUTF8(qual.p);
        if (q == nullptr) throw py::error_already_set();
        Ref post;   // held across the setattr below (which may run Python)
        if (static_cast<Kind>(k) == Kind::Torpedo) {
            Ref name = own(PyUnicode_InternFromString("_post_cant_fire"));
            PyObject* p =
                PyDict_GetItemWithError(reinterpret_cast<PyTypeObject*>(cls)->tp_dict, name.p);
            if (p == nullptr) {
                if (!PyErr_Occurred())
                    PyErr_SetString(PyExc_AttributeError,
                                    "install_start_firing: the torpedo class has no _post_cant_fire");
                throw py::error_already_set();
            }
            post = borrow(p);
        }
        Ref descr = own(PyDescr_NewMethod(reinterpret_cast<PyTypeObject*>(cls), &descriptor_defs[k]));
        if (PyObject_SetAttrString(cls, "StartFiring", descr.p) < 0) throw py::error_already_set();
        Py_XSETREF(in.cls[k], Py_NewRef(cls));
        in.qual[k] = std::string(q) + ".StartFiring";
        if (post.p != nullptr) Py_XSETREF(in.post_cant_fire, post.release());
        ++in.gen;
        Py_RETURN_NONE;
    });
}

// _test_start_firing_kind_of(cls) -> "base" | "held" | "torpedo" | "tractor" | None.
PyObject* test_kind_of_fn(PyObject*, PyObject* cls) {
    if (!PyType_Check(cls)) {
        PyErr_SetString(PyExc_TypeError, "_test_start_firing_kind_of: a class");
        return nullptr;
    }
    const std::optional<Kind> k = kind_of(reinterpret_cast<PyTypeObject*>(cls));
    if (!k) Py_RETURN_NONE;
    return PyUnicode_InternFromString(kKindNames[static_cast<int>(*k)]);
}

PyMethodDef install_def = {
    "install_start_firing",
    cxx_errors::meth<&install_fn>(), METH_FASTCALL,
    "install_start_firing(cls, kind): set cls.StartFiring to the C method descriptor of "
    "`kind` (base, held, torpedo, tractor); the torpedo kind captures cls._post_cant_fire."};
PyMethodDef test_kind_of_def = {
    "_test_start_firing_kind_of", cxx_errors::meth<&test_kind_of_fn>(), METH_O,
    "_test_start_firing_kind_of(cls): the StartFiring kind fire::update runs for a "
    "system of class `cls` (kind_of), or None. Tests only."};

}  // namespace
}  // namespace startfire

// ── The registrations (Ruling H-26a REVISED) ─────────────────────────────
// Each family's PyMethodDefs, registered where the shared loop held them,
// in its order.
namespace k1_session_bindings {

void install_session(py::module_& m) {
    for (PyMethodDef* def : {&k1session::system_def, &k1session::tractor_def,
                             &k1session::run_def, &k1session::entry_def,
                             &k1session::sdk_dumb_fire_def, &k1session::sdk_fire_def,
                             &k1session::sdk_can_fire_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

void install_start_firing(py::module_& m) {
    for (PyMethodDef* def : {&startfire::install_def, &startfire::test_kind_of_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

void install_fallbacks(py::module_& m) {
    for (PyMethodDef* def : {&firefb::counts_def, &firefb::reset_def,
                             &firefb::native_counts_def})
        m.add_object(def->ml_name,
                     py::reinterpret_steal<py::object>(PyCFunction_NewEx(
                         def, nullptr, m.attr("__name__").ptr())));
}

}  // namespace k1_session_bindings
