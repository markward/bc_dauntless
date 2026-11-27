// native/src/host/step_drivers.cc
//
// THE STEP DRIVERS, natively: see step_drivers.h. Each body follows the
// Python it replaced (native_combat._StepScan / tick_ships / step_scan /
// _current_scan / clear_step, T20 slice 20-I2b) statement for statement
// (CC-5), each by-name callout (callout.h, native_combat's globals) in the
// same place.
#include "step_drivers.h"

#include <Python.h>
#include <structmember.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "callout.h"
#include "combat_drain.h"
#include "combat_write_apply.h"
#include "cxx_errors.h"
#include "dauntless/combat/mirror.h"
#include "frames_rows.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "native_base.h"
#include "store_offmain.h"
#include "subsystems_native.h"
#include "torpedoes_native.h"
#include "dev_log.h"

namespace dauntless::host::step_drivers {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace kd = dauntless::host::kernel_drivers;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::call;
using ks::call_global;
using ks::Host;
using ks::own;
using ks::Ref;
using ks::truth;
using ks::with_finally;

// An interned name (callout.h; held for the process), borrowed.
PyObject* nm(const char* s) {
    PyObject* n = co::name(s);
    if (n == nullptr) throw py::error_already_set();
    return n;
}

void require_main(const char* door) { dauntless::host::store_offmain::require_main(door); }

// ── A STEP SCAN (the deleted _StepScan) ────────────────────────────────────

struct ScanObject {
    PyObject_HEAD
    PyObject* ships;
    PyObject* sets;
    long long serial;
    char ok;
    char k4_fresh;
};

PyMemberDef kScanMembers[] = {
    {"ships", T_OBJECT_EX, offsetof(ScanObject, ships), 0,
     "The tick's roster read the scan read (K4's indices are into it)."},
    {"ok", T_BOOL, offsetof(ScanObject, ok), 0, "True once the scan is taken."},
    {"sets", T_OBJECT_EX, offsetof(ScanObject, sets), 0, "The Set handles in play (a list)."},
    {"serial", T_LONGLONG, offsetof(ScanObject, serial), 0,
     "combat_step_serial() when the scan was taken (-1 before)."},
    {"k4_fresh", T_BOOL, offsetof(ScanObject, k4_fresh), 0, "True until K4 has used it."},
    {nullptr, 0, 0, 0, nullptr},
};

int scan_traverse(PyObject* self, visitproc visit, void* arg) noexcept {
    auto* s = reinterpret_cast<ScanObject*>(self);
    Py_VISIT(s->ships);
    Py_VISIT(s->sets);
    Py_VISIT(Py_TYPE(self));
    return 0;
}

int scan_clear(PyObject* self) {
    auto* s = reinterpret_cast<ScanObject*>(self);
    Py_CLEAR(s->ships);
    Py_CLEAR(s->sets);
    return 0;
}

void scan_dealloc(PyObject* self) {
    PyTypeObject* tp = Py_TYPE(self);
    PyObject_GC_UnTrack(self);
    scan_clear(self);
    tp->tp_free(self);
    Py_DECREF(tp);
}

PyType_Slot kScanSlots[] = {
    {Py_tp_doc, const_cast<char*>(
                    "One step's scan, as K4 and K3 read it (native/src/host/step_drivers.h).")},
    {Py_tp_members, kScanMembers},
    {Py_tp_traverse, reinterpret_cast<void*>(cxx_errors::nothrow<&scan_traverse>)},
    {Py_tp_clear, reinterpret_cast<void*>(cxx_errors::guarded<&scan_clear>)},
    {Py_tp_dealloc, reinterpret_cast<void*>(cxx_errors::guarded<&scan_dealloc>)},
    {0, nullptr},
};

PyType_Spec kScanSpec = {
    "_dauntless_host.StepScan", sizeof(ScanObject), 0,
    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_DISALLOW_INSTANTIATION, kScanSlots};

PyTypeObject* g_scan_type = nullptr;   // held for the process

ScanObject* scan_of(PyObject* o) { return reinterpret_cast<ScanObject*>(o); }

// `_StepScan(ships)`: serial -1, ok False, sets [], k4_fresh True.
Ref new_scan(PyObject* ships) {
    Ref sets = own(PyList_New(0));
    Ref o = own(g_scan_type->tp_alloc(g_scan_type, 0));
    ScanObject* s = scan_of(o.p);
    s->ships = Py_NewRef(ships);
    s->sets = sets.release();
    s->serial = -1;
    s->ok = 0;
    s->k4_fresh = 1;
    return o;
}

// ── THE STEP STATE (step_drivers.h) ────────────────────────────────────────

struct State {
    PyObject* tick_ships = nullptr;   // the tick's roster read (a list), or null
    PyObject* step = nullptr;         // the step's scan, or null
};

State& state() {
    static auto* s = new State();   // never destroyed (no teardown order)
    return *s;
}

// `slot = v` (held), the value it held dropped last: dropping it may run
// Python, which then sees the new value.
void replace(PyObject*& slot, PyObject* v) {
    PyObject* old = slot;
    slot = v != nullptr ? Py_NewRef(v) : nullptr;
    Py_XDECREF(old);
}

// What each step-scan exclusion means (the deleted _SCAN_EXCLUDED_TEXT).
constexpr kd::Text kScanText[] = {
    {"no_row", "a ship in ships_list has no mirror row"},
    {"stale", "a ship in ships_list names a freed mirror row"},
    {"is_dead", "a ship in ships_list has no real IsDead"},
    {"not_ship", "an entry of ships_list is not a ShipClass"},
    {"duplicate", "a ship is listed twice in ships_list (the first kept)"},
    {"set", "a ship in ships_list is in a set the mirror cannot name"},
};

// tick_ships(): the Ships roster read, held as the tick's.
Ref tick_ships_now() {
    py::list l = ks::kernel([] { return dauntless::host::kbind::step_roster(); });
    Ref ships(l.release().ptr());
    replace(state().tick_ships, ships.p);
    return ships;
}

// The torpedo table made current (_k3_table_current: torpedo_table_current's
// body, its own main-thread check included). A raw C-API body called
// directly, outside its cxx_errors::meth trampoline: its C++ exceptions reach
// the nearest boundary, the calling binding's pybind11 m.def, whose
// translator is the one the trampoline would use (as k3_walk's
// py_rows_objects / expire_torpedo below).
void table_current() {
    own(dauntless::host::torpedoes::reg::py_table_current(nullptr, nullptr));
}

// step_scan()'s body.
Ref take_scan(Host& h) {
    ks::require_configured(h);
    Ref ships = state().tick_ships != nullptr ? borrow(state().tick_ships) : Ref();
    if (ships.p == nullptr || !dauntless::host::kbind::step_roster_held())
        ships = tick_ships_now();
    // A step boundary: K3 (and the kernels after it) read fresh part slots.
    kd::resolve_stale_parts(kd::ResolveSite::StepScan, ships.p);
    Ref scan = new_scan(ships.p);
    replace(state().step, scan.p);
    // The torpedo table is made current BEFORE the native scan reads the
    // rows, so every torpedo's set (and its target's and source's) is
    // framed now.
    table_current();
    py::tuple r = ks::kernel([] {
        return dauntless::host::kbind::step_scan(static_cast<long long>(cb::Kind::Object),
                                                 cb::kHandleKindShift);
    });
    Ref sets = borrow(r[0].ptr());
    Ref fresh = borrow(r[1].ptr());
    r = py::tuple();
    Ref it = own(PyObject_GetIter(fresh.p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref why(x);
        Ref key = own(Py_BuildValue("(sO)", "scan_excluded", why.p));
        Ref text = kd::text_of(kScanText, sizeof(kScanText) / sizeof(kScanText[0]), why.p);
        Ref msg = own(PyUnicode_FromFormat(
            "torpedoes and eligibility: %S -- that ship is left out of the step (scan_excluded "
            "%S)",
            text.p, why.p));
        if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    ScanObject* s = scan_of(scan.p);
    s->ok = 1;
    {
        PyObject* old = s->sets;
        s->sets = sets.release();
        Py_XDECREF(old);
    }
    s->serial = static_cast<long long>(dauntless::host::kbind::step_serial());
    return scan;
}

// clear_step()'s body.
void clear_step() {
    State& st = state();
    if (st.step != nullptr || st.tick_ships != nullptr) {
        replace(st.step, nullptr);
        replace(st.tick_ships, nullptr);
        dauntless::host::kbind::step_reset();
    }
}

py::object as_obj(Ref r) { return py::reinterpret_steal<py::object>(r.release()); }

}  // namespace

Ref current_scan(Host& h) {
    Ref st = state().step != nullptr ? borrow(state().step) : Ref();
    if (st.p == nullptr ||
        scan_of(st.p)->serial != static_cast<long long>(dauntless::host::kbind::step_serial()))
        st = take_scan(h);
    return st;
}

namespace {

// ── THE K3 STEP (the deleted run_k3 / _K3Context / _k3_walk /
// _k3_apply_hits / _kernel_hits_landed) ──────────────────────────────────

// What each K3 refusal means (the deleted _K3_REFUSAL_TEXT).
constexpr kd::Text kK3Text[] = {
    {"table", "an _active entry has no torpedo row (a repeat or a non-Torpedo) -- not stepped"},
    {"unrepresentable", "a torpedo field the mirror cannot hold -- not stepped"},
    {"torpedo_xform", "a torpedo with no live transform -- not stepped"},
    {"stale_ref",
     "a torpedo's target, source or set has no mirror row -- it flies on, no hit test"},
    {"ship_cache", "a ship whose position or bound the mirror cannot read -- never hit"},
    {"frame", "a set with no frame -- the torpedo flies on, no hit test"},
    {"steer_point",
     "a steer point the mirror cannot compute -- the torpedo flies on, no hit test"},
    {"guide",
     "a guide the mirror cannot decide (its target left out of the step) -- the torpedo "
     "flies on, no hit test"},
    {"shields_block",
     "a target's shields the mirror cannot read -- the torpedo flies on, no hit test"},
    {"bubble",
     "a shield bubble the mirror cannot intersect -- the torpedo flies on, no hit test"},
    {"resolve_hit",
     "a hit point the mirror cannot resolve -- the torpedo flies on, no hit test"},
    {"hit_context",
     "the step's damage context cannot be represented -- the hit is not applied, the "
     "torpedo spent"},
    {"hit_unrepresentable",
     "a hit on a ship the mirror cannot name whole -- not applied, the torpedo spent"},
    {"hit_fallback",
     "a hit the native damage chain cannot apply -- not applied, the torpedo spent"},
};

// The driver's own count (counts()["k3_view_offset_skips"]): scan sets
// whose view offset raised, omitted from the context.
std::int64_t g_k3_view_skips = 0;

void put(PyObject* d, const char* k, PyObject* v) {
    if (PyDict_SetItem(d, nm(k), v) < 0) throw py::error_already_set();
}

// _k3_log_refusals(names): one line each through THE ONCE TABLE (dev_log.h).
void k3_log_refusals(Host& h, PyObject* names) {
    Ref it = own(PyObject_GetIter(names));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref name(x);
        Ref key = own(Py_BuildValue("(sO)", "k3_refusal", name.p));
        Ref text = kd::text_of(kK3Text, sizeof(kK3Text) / sizeof(kK3Text[0]), name.p);
        Ref msg = own(PyUnicode_FromFormat("torpedoes: %S (k3_refusal %S)", text.p, name.p));
        if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
}

// combat_row_object(h)'s body (combat_write_apply.h rowobj::object_or_none,
// its one copy): the live object of row `h`, or None.
Ref row_object(PyObject* h) {
    PyObject* o = dauntless::host::rowobj::object_or_none(h);
    if (o == nullptr) throw py::error_already_set();
    return Ref(o);
}

// _K3Context._view_delta(d): while the context's table is truthy, a view
// offset for -1 (None) and for every set of the step scan with a live
// object (frames.view_offset, by name); one that raises (any Exception)
// is omitted, counted and logged once.
void k3_view_delta(Host& h, PyObject* d, PyObject* table, PyObject* scan) {
    if (table == nullptr || !truth(table)) return;
    Ref offsets = own(PyDict_New());
    {
        Ref none_h = own(PyLong_FromLong(-1));
        if (PyDict_SetItem(offsets.p, none_h.p, Py_None) < 0) throw py::error_already_set();
    }
    Ref sets = own(PyObject_GetAttr(scan, nm("sets")));
    Ref it = own(PyObject_GetIter(sets.p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref hs(x);
        Ref p_set = row_object(hs.p);
        if (p_set.p == Py_None) continue;
        PyObject* off = co::call_mod("engine.systems.frames", "view_offset", {p_set.p});
        if (off == nullptr) {
            if (!PyErr_ExceptionMatches(PyExc_Exception)) throw py::error_already_set();
            PyErr_Clear();
            // Omitted: a hit on a ship with an instance in this set is the
            // resolve_hit refusal (the torpedo flies on). Counted.
            ++g_k3_view_skips;
            Ref key = own(Py_BuildValue("(ss)", "k3_view_offset", "skipped"));
            Ref msg = own(PyUnicode_FromString(
                "torpedoes: a set's view offset raised -- hits there with an instance are "
                "refused (k3_view_offset_skips)"));
            if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
            continue;
        }
        Ref offr(off);
        if (PyDict_SetItem(offsets.p, hs.p, offr.p) < 0) throw py::error_already_set();
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    put(d, "view_offsets", offsets.p);
}

// combat_k3_next(), or the armed "k3.next" fn (called as the Python driver
// called the binding: no argument, untraced).
Ref k3_next_rec() {
    if (Ref f = kd::armed(kd::Hook::K3Next); f.p != nullptr) return call(f.p, {});
    py::tuple r = ks::kernel([] { return dauntless::host::kbind::k3_next(false); });
    return Ref(r.release().ptr());
}

// combat_k3_end(), or the armed "k3.end" fn.
void k3_end_now() {
    if (Ref f = kd::armed(kd::Hook::K3End); f.p != nullptr) {
        call(f.p, {});
        return;
    }
    ks::kernel([] { dauntless::host::kbind::k3_end(); });
}

// combat_k3_apply_hits(pulse), or the armed "k3.apply_hits" fn.
Ref k3_apply_rec(PyObject* pulse) {
    if (Ref f = kd::armed(kd::Hook::K3ApplyHits); f.p != nullptr) return call(f.p, {pulse});
    py::tuple r = ks::kernel([&] {
        return dauntless::host::kbind::k3_apply_hits(py::reinterpret_borrow<py::dict>(pulse));
    });
    return Ref(r.release().ptr());
}

// `a, b, ... = seq` (n values): Python's unpack errors.
std::vector<Ref> unpack(PyObject* seq, Py_ssize_t n) {
    Ref fast = own(PySequence_Fast(seq, "cannot unpack non-iterable object"));
    const Py_ssize_t k = PySequence_Fast_GET_SIZE(fast.p);
    if (k != n) {
        if (k > n)
            PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %zd)", n);
        else
            PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %zd, got %zd)",
                         n, k);
        throw py::error_already_set();
    }
    std::vector<Ref> out;
    out.reserve(static_cast<std::size_t>(n));
    for (Py_ssize_t i = 0; i < n; ++i) out.push_back(borrow(PySequence_Fast_GET_ITEM(fast.p, i)));
    return out;
}

// _k3_apply_hits(ship_instances, walk): THE HITS, after the expiries.
void k3_apply_hits(Host& h, PyObject* si, PyObject* pins) {
    Ref torpedo = own(PyUnicode_FromString("torpedo"));
    Ref pulse = kd::damage_ctx(torpedo.p, si);
    Ref ctx = own(PyTuple_Pack(2, pins, Py_None));   // _applier_context(walk)
    Ref prev = ks::set_applier(ctx.p);
    Ref fresh;
    with_finally(
        [&] {
            Ref r = k3_apply_rec(pulse.p);
            std::vector<Ref> got = unpack(r.p, 2);
            fresh = std::move(got[1]);
            // _kernel_hits_landed: the step memo's Python tables cleared
            // before Python reads them (by name).
            if (truth(got[0].p)) own(co::call_mod("engine.core.step_memo", "forget_tables", {}));
        },
        [&] {
            ks::set_applier(prev.p);
            // apply_hits' compute is K3's (released and timed with
            // next()'s): into k3.compute, beside the walk's.
            kd::report_compute(h, 3);
        });
    if (truth(fresh.p)) k3_log_refusals(h, fresh.p);
}

// _k3_walk(ship_instances, walk): DONE's Python side.
PyObject* k3_walk(Host& h, PyObject* si, PyObject* pins) {
    Ref rec;
    with_finally(
        [&] {
            try {
                // From begin on only this try (which abandons) may raise
                // (THE FAULT SEAM's point: test-only).
                ks::kernel([] { dauntless::host::cxx_errors::fault_point("k3.after_begin"); });
                rec = k3_next_rec();
                k3_end_now();
            } catch (...) {
                py::error_already_set err = ks::caught();
                try {
                    if (ks::kernel([] { return dauntless::host::kbind::k3_open(); }))
                        ks::kernel([] { dauntless::host::kbind::k3_abandon(); });
                } catch (py::error_already_set& x) {
                    ks::chain(x, err);
                    throw;
                }
                throw err;
            }
        },
        [&] { kd::report_compute(h, 3); });
    std::vector<Ref> parts = unpack(rec.p, 5);
    rec = Ref();
    if (truth(parts[4].p)) k3_log_refusals(h, parts[4].p);
    // Every handle to its object BEFORE any expire(): `_active.remove`
    // drops the torpedo's row (and its registry entry).
    Ref expiring = own(dauntless::host::torpedoes::reg::py_rows_objects(nullptr, parts[2].p));
    Ref it = own(PyObject_GetIter(expiring.p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref t(x);
        // projectiles.expire (its C body: the binding the module binds).
        own(dauntless::host::torpedoes::expire_torpedo(t.p));
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    if (truth(parts[3].p)) k3_apply_hits(h, si, pins);
    return PyList_New(0);
}

// run_k3(dt, all_ships, ship_instances): projectiles.update_all's body
// through K3. `all_ships` is not read.
PyObject* k3_run(double dt, PyObject* si) {
    Host& h = ks::host();
    ks::require_configured(h);
    // A session start (ruling R2): THE DRAIN, its C (combat_drain.h; T20
    // slice 20-F2: no longer native_combat.drain by name).
    dauntless::host::combat_drain::drain(dauntless::host::combat_drain::Site::K3, false);
    own(co::module("engine.appc.projectiles"));   // k3_snapshot_stock
    Ref st = current_scan(h);
    table_current();
    bool plain = false;
    if (si != Py_None) {
        Ref tracked = own(co::mod_attr("engine.core.tracked_instances", "TrackedInstances"));
        plain = reinterpret_cast<PyObject*>(Py_TYPE(si)) != tracked.p;
    }
    // _K3Context(None if plain else ship_instances, st).delta(): THE
    // CONTEXT HEAD (kernel_drivers.h), then the view offsets.
    Ref table;
    Ref ctx = kd::context_head(kd::kIidsK3, plain ? Py_None : si, &table, true);
    k3_view_delta(h, ctx.p, table.p, st.p);
    if (plain) {
        // A plain mapping (a test's): its table is built and sent every
        // step, and the key reads unsent, as K2's.
        table = kd::iids_build(si);
        put(ctx.p, "iids", table.p);
        k3_view_delta(h, ctx.p, table.p, st.p);
    }
    {
        Ref hio = own(co::mod_attr("engine.host_io", "_h"));
        put(ctx.p, "trace", hio.p != Py_None ? Py_True : Py_False);
    }
    {
        Ref active = own(co::mod_attr("engine.appc.projectiles", "_active"));
        const Py_ssize_t n = PyObject_Length(active.p);
        if (n < 0) throw py::error_already_set();
        Ref n_o = own(PyLong_FromSsize_t(n));
        put(ctx.p, "n_active", n_o.p);
    }
    {
        Ref serial = own(PyObject_GetAttr(st.p, nm("serial")));
        put(ctx.p, "scan_serial", serial.p);
    }
    // The clocks (kernel_session.h: the K1 session's replicas, as K2's).
    const double now = ks::weapons_now(h);
    const bool use_memo = ks::memo_active(h);
    const double drift = ks::drift_now(h);
    // Everything the walk needs is made BEFORE begin: from begin on, only
    // the walk's try (which abandons) may raise, or the session leaks and
    // every later begin throws. The walk's pin set (_K1Walk().pins).
    Ref pins = own(PyDict_New());
    {
        py::dict cd = py::reinterpret_borrow<py::dict>(ctx.p);
        const std::array<double, 2> clocks{now, drift};
        ks::kernel([&] { dauntless::host::kbind::k3_begin(dt, clocks, use_memo, cd); });
    }
    if (plain)
        kd::iids_unsend(kd::kIidsK3);
    else
        kd::iids_commit(kd::kIidsK3);   // begin took the context
    return k3_walk(h, si, pins.p);
}

// ── THE K4 STEP (the deleted k4_update / _k4_player_frame / _k4_weight /
// _k4_refused / _k4_mark / k4_clear_marks / k4_snapshot_stock) ────────────

// What each K4 refusal means (the deleted _K4_REFUSAL_TEXT).
constexpr kd::Text kK4Text[] = {
    {"player", "the player has no mirror row"},
    {"nonfinite", "a ship's radius, position or score is not finite"},
    {"frame", "a set it must compare has no frame"},
    {"set", "a set it must compare has no mirror row"},
};

// The driver's own refusals (the deleted _k4_refusals_py), summed into
// counts()["k4_refusals"] with the kernel's.
enum K4PyRefusal : int { kK4Player = 0, kK4Frame = 1, kK4PyRefusals = 2 };
constexpr const char* kK4PyNames[kK4PyRefusals] = {"player", "frame"};
std::int64_t g_k4_refusals[kK4PyRefusals] = {};

// The Object rows K4 last marked eligible (obj_eligible = 1): the rows the
// next verdict, a refusal or damage_eligibility.reset() clears.
std::vector<std::int64_t>& k4_marked() {
    static auto* v = new std::vector<std::int64_t>();   // never destroyed
    return *v;
}

// `slot(obj)`: obj's Object row handle, or -1 (no row, or another kind).
std::int64_t object_slot(PyObject* obj) {
    return dauntless::host::native_base::handle_of(obj, cb::Kind::Object);
}

// _k4_refused(why): its one log line, through THE ONCE TABLE (dev_log.h).
void k4_refused(Host& h, PyObject* why) {
    Ref key = own(Py_BuildValue("(sO)", "k4_refusal", why));
    Ref text = kd::text_of(kK4Text, sizeof(kK4Text) / sizeof(kK4Text[0]), why);
    Ref msg = own(PyUnicode_FromFormat(
        "damage eligibility: %S -- no ship's subsystems are eligible this step, hull only "
        "(k4_refusal %S)",
        text.p, why));
    if (dauntless::host::dev_log::log_once(key.p, msg.p) < 0) throw py::error_already_set();
}

// `player.GetContainingSet()` as native code calls an App method (Option
// A; subsystems_native.h shared::c_call0, the property call rule): the C
// function of the first App class on its MRO that declares it (call_fixed:
// the old caller made a plain attribute call), else (a test double) by
// attribute.
Ref containing_set(PyObject* player) {
    return own(dauntless::host::subsystems::shared::c_call0(player, nm("GetContainingSet")));
}

// _k4_player_frame(st, player): a player outside the scan's ships may sit
// in a set the scan never met: it joins the step's sets, or false when
// that set's frame is unresolved (K4 refuses `frame`). A set the scan met
// is the kernel's to refuse.
bool k4_player_frame(PyObject* scan, PyObject* player) {
    Ref pset = player != Py_None ? containing_set(player) : borrow(Py_None);
    const std::int64_t h = dauntless::host::native_base::handle_of(pset.p);
    pset = Ref();
    if (h < 0) return true;
    Ref sets = own(PyObject_GetAttr(scan, nm("sets")));
    Ref hk = own(PyLong_FromLongLong(h));
    const int in = PySequence_Contains(sets.p, hk.p);
    if (in < 0) throw py::error_already_set();
    if (in == 1) return true;
    if ((h >> cb::kHandleKindShift) != static_cast<std::int64_t>(cb::Kind::Set)) return true;
    std::optional<std::int64_t> sys_id;
    try {
        sys_id = dauntless::host::frames_rows::frame_of(h).sys;
    } catch (const std::invalid_argument&) {
        // no live row: the kernel's own refusal (set)
    }
    if (sys_id && *sys_id == cb::kFrameUnresolved) return false;
    if (PyList_Append(sets.p, hk.p) < 0) throw py::error_already_set();
    return true;
}

// _k4_mark(handles): obj_eligible 0 on each row marked before and not now
// (a row freed since its mark is skipped), then 1 on each of `handles`;
// the marks then are `handles`. Each write the mirror's (obj_eligible is
// no object's record member, so the deleted generic writers' family guard
// passed it: T20 slice 20-G5b).
void k4_mark(const std::vector<std::int64_t>& handles) {
    auto set = [](std::int64_t h, std::int64_t v) {
        cb::mirror().set_i(h, cb::Field::obj_eligible, v);
    };
    // Copied first (CPA-66: nothing below runs Python, but the list is the
    // state the last line replaces).
    const std::vector<std::int64_t> before = k4_marked();
    for (const std::int64_t h : before) {
        bool keep = false;
        for (const std::int64_t k : handles)
            if (k == h) {
                keep = true;
                break;
            }
        if (keep) continue;
        try {
            set(h, 0);
        } catch (const std::invalid_argument&) {
            // freed since its mark (its ship collected, or forget_rows):
            // nothing left to clear (the ValueError the Python swallowed)
        }
    }
    for (const std::int64_t h : handles) ks::kernel([&] { set(h, 1); });
    k4_marked() = handles;
}

// k4_clear_marks(): every row K4 marked back to 0.
void k4_clear_marks() {
    if (!k4_marked().empty()) k4_mark({});
}

// damage_eligibility.set_current(ids), by name.
void set_current(PyObject* ids) {
    own(co::call_mod("engine.appc.damage_eligibility", "set_current", {ids}));
}

// _k4_weight(w): a weight as the double Python's `w * x` uses, or nullopt
// (not a float, or an int a double holds exactly).
std::optional<double> k4_weight(PyObject* w) {
    if (PyFloat_CheckExact(w)) return PyFloat_AS_DOUBLE(w);
    if (PyLong_CheckExact(w)) {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(w, &overflow);
        if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
        constexpr long long kExact = 1LL << 53;
        if (overflow == 0 && -kExact <= v && v <= kExact) return static_cast<double>(v);
    }
    return std::nullopt;
}

// k4_update(player, ships): damage_eligibility.update's body through K4.
// `ships` is not read (the kernel decides over the step's scan).
void k4_update(PyObject* player) {
    Host& h = ks::host();
    ks::require_configured(h);
    // `from engine.appc import damage_eligibility` (its constants and
    // set_current are read by name at each use).
    own(co::module("engine.appc.damage_eligibility"));
    // A scan K4 has already used is re-taken (of the same held read).
    Ref st = state().step != nullptr ? borrow(state().step) : Ref();
    if (st.p == nullptr || !scan_of(st.p)->k4_fresh)
        st = take_scan(h);
    else
        st = current_scan(h);
    scan_of(st.p)->k4_fresh = 0;
    int why = -1;
    std::int64_t ph = -1;
    if (player != Py_None) {
        ph = object_slot(player);
        if (ph < 0)
            why = kK4Player;
        else if (!k4_player_frame(st.p, player))
            why = kK4Frame;
    }
    if (why >= 0) {
        ++g_k4_refusals[why];
        Ref name = own(PyUnicode_FromString(kK4PyNames[why]));
        k4_refused(h, name.p);
        Ref none = own(PyFrozenSet_New(nullptr));
        set_current(none.p);
        k4_clear_marks();
        return;
    }
    Ref max_count = own(co::mod_attr("engine.appc.damage_eligibility", "DEFAULT_MAX_ELIGIBLE"));
    Ref prox = own(co::mod_attr("engine.appc.damage_eligibility", "PROX_WEIGHT"));
    const std::optional<double> pw = k4_weight(prox.p);
    Ref size = own(co::mod_attr("engine.appc.damage_eligibility", "SIZE_WEIGHT"));
    const std::optional<double> sw = k4_weight(size.p);
    if (!PyLong_CheckExact(max_count.p) || !pw || !sw) {
        // Our own module's constants: a value no stock code can produce.
        PyErr_SetString(PyExc_TypeError,
                        "damage_eligibility: max_count must be an int and the weights plain "
                        "numbers (K4)");
        throw py::error_already_set();
    }
    // `len(eligible) >= max_count`: any value past the list's length (or
    // below 0) decides the same as this clamp: max(-1, min(n, 1 << 62)).
    std::int64_t cut;
    {
        int overflow = 0;
        const long long v = PyLong_AsLongLongAndOverflow(max_count.p, &overflow);
        if (v == -1 && PyErr_Occurred()) throw py::error_already_set();
        constexpr long long kCap = 1LL << 62;
        if (overflow > 0)
            cut = kCap;
        else if (overflow < 0)
            cut = -1;
        else
            cut = v > kCap ? kCap : (v < -1 ? -1 : v);
    }
    // Raise or not (the compute is released), the timer never carries a
    // call into the next one's row.
    py::object r = with_finally(
        [&] {
            return ks::kernel([&] {
                return dauntless::host::kbind::k4_eligible(ph, cut, *pw, *sw);
            });
        },
        [&] { kd::report_compute(h, 4); });
    std::vector<Ref> got = unpack(r.ptr(), 2);
    r = py::object();
    if (got[1].p != Py_None) k4_refused(h, got[1].p);
    if (got[0].p == Py_None) {   // refused (counted by the kernel)
        Ref none = own(PyFrozenSet_New(nullptr));
        set_current(none.p);
        k4_clear_marks();
        return;
    }
    Ref ids = own(PySet_New(nullptr));
    std::vector<std::int64_t> marks;
    if (player != Py_None) {
        Ref id = own(PyLong_FromVoidPtr(player));
        if (PySet_Add(ids.p, id.p) < 0) throw py::error_already_set();
        marks.push_back(ph);
    }
    Ref scanned = own(PyObject_GetAttr(st.p, nm("ships")));
    Ref it = own(PyObject_GetIter(got[0].p));
    while (PyObject* x = PyIter_Next(it.p)) {
        Ref i(x);
        Ref ship = own(PyObject_GetItem(scanned.p, i.p));
        Ref id = own(PyLong_FromVoidPtr(ship.p));
        if (PySet_Add(ids.p, id.p) < 0) throw py::error_already_set();
        const std::int64_t sh = object_slot(ship.p);
        if (sh >= 0) marks.push_back(sh);
    }
    if (PyErr_Occurred()) throw py::error_already_set();
    set_current(ids.p);
    k4_mark(marks);
}

}  // namespace

void install(py::module_& m) {
    g_scan_type = reinterpret_cast<PyTypeObject*>(PyType_FromSpec(&kScanSpec));
    if (g_scan_type == nullptr) throw py::error_already_set();
    m.add_object("StepScan", py::reinterpret_borrow<py::object>(
                                 reinterpret_cast<PyObject*>(g_scan_type)));
    m.def("combat_tick_ships",
          [] {
              require_main("combat_tick_ships");
              return as_obj(tick_ships_now());
          },
          "native_combat.tick_ships (its alias): THE tick's ship list, the Ships roster read "
          "once, its handles held natively for this step's scan. A new list. "
          "native/src/host/step_drivers.h.");
    m.def("combat_take_step_scan",
          [] {
              require_main("combat_take_step_scan");
              return as_obj(take_scan(ks::host()));
          },
          "native_combat.step_scan (its alias): scan the tick's Ships roster read (read now "
          "when none is held) into the native step state; the StepScan K4 and K3 read. "
          "native/src/host/step_drivers.h.");
    m.def("combat_clear_step",
          [] {
              require_main("combat_clear_step");
              clear_step();
          },
          "native_combat.clear_step (its alias): the step's scan and the tick's roster read "
          "dropped, the native step state emptied.");
    m.def("combat_step_drivers_reset",
          [] {
              require_main("combat_step_drivers_reset");
              replace(state().step, nullptr);
              replace(state().tick_ships, nullptr);
              for (std::int64_t& n : g_k4_refusals) n = 0;
              g_k3_view_skips = 0;
          },
          "native_combat.reset's statements for the step drivers: the step's scan and the "
          "tick's roster read dropped, the K4 driver's refusals and the K3 driver's view "
          "offset skips zeroed (the native step state is reset()'s own call).");
    m.def("combat_k3_run",
          [](double dt, py::handle /*all_ships*/, py::handle si) {
              require_main("combat_k3_run");
              return py::reinterpret_steal<py::object>(k3_run(dt, si.ptr()));
          },
          py::arg("dt"), py::arg("all_ships"), py::arg("ship_instances"),
          "native_combat.run_k3 (its alias): projectiles.update_all's body through K3 as one "
          "native call -- always [] (the step's hits applied after its expiries). "
          "native/src/host/step_drivers.h, THE K3 STEP.");
    m.def("combat_k4_update",
          [](py::handle player, py::handle /*ships*/) {
              require_main("combat_k4_update");
              k4_update(player.ptr());
          },
          py::arg("player"), py::arg("ships"),
          "native_combat.k4_update (its alias): damage_eligibility.update's body through K4 "
          "as one native call -- the eligible set always stored (a refusal stores the empty "
          "set). native/src/host/step_drivers.h, THE K4 STEP.");
    m.def("combat_k4_clear_marks",
          [] {
              require_main("combat_k4_clear_marks");
              k4_clear_marks();
          },
          "native_combat.k4_clear_marks (its alias): every row K4 marked eligible back to 0 "
          "(damage_eligibility.reset).");
    m.def("combat_k4_forget_marks",
          [] {
              require_main("combat_k4_forget_marks");
              // Moved out first and dropped after: nothing here runs Python.
              std::vector<std::int64_t> old;
              old.swap(k4_marked());
          },
          "K4's marks forgotten, no row written (native_combat.forget_rows: no row it "
          "marked is left).");
    m.def("combat_step_driver_counts",
          [] {
              // The counts copied before anything is allocated (CPA-66).
              const std::int64_t skips = g_k3_view_skips;
              std::int64_t k4[kK4PyRefusals];
              for (int i = 0; i < kK4PyRefusals; ++i) k4[i] = g_k4_refusals[i];
              py::dict d, why;
              for (int i = 0; i < kK4PyRefusals; ++i) why[kK4PyNames[i]] = k4[i];
              d["k4_refusals"] = why;
              d["k3_view_offset_skips"] = skips;
              return d;
          },
          "The step drivers' own counts: {\"k4_refusals\": {\"player\": n, \"frame\": n}, "
          "\"k3_view_offset_skips\": n} (counts() sums the K4 ones with the kernel's).");
    m.def("test_k4_mark",
          [](const std::vector<std::int64_t>& handles) {
              require_main("test_k4_mark");
              k4_mark(handles);
          },
          py::arg("handles"),
          "TEST-ONLY: K4's verdict onto the rows (the deleted _k4_mark): obj_eligible 0 on "
          "each row marked before and not now, then 1 on each of `handles`.");
    m.def("test_k4_marked",
          [] {
              // Copied before anything is allocated (CPA-66).
              const std::vector<std::int64_t> v = k4_marked();
              py::list out;
              for (const std::int64_t h : v) out.append(h);
              return out;
          },
          "TEST-ONLY: the Object rows K4 last marked eligible, in mark order.");
    m.def("test_k4_player_frame",
          [](py::handle player) {
              require_main("test_k4_player_frame");
              PyObject* st = state().step;
              if (st == nullptr) throw py::value_error("test_k4_player_frame: no step scan held");
              Ref scan = borrow(st);
              return k4_player_frame(scan.p, player.ptr());
          },
          py::arg("player"),
          "TEST-ONLY: the deleted _k4_player_frame over the held step scan (its sets may "
          "gain the player's).");
    m.def("test_step_state",
          [] {
              // The record copied (held) before anything is allocated
              // (CPA-66: an allocation may collect, and a collection's
              // callbacks may write the state).
              const bool held = dauntless::host::kbind::step_roster_held();
              const std::uint64_t serial = dauntless::host::kbind::step_serial();
              Ref ships = state().tick_ships != nullptr ? borrow(state().tick_ships) : Ref();
              Ref step = state().step != nullptr ? borrow(state().step) : Ref();
              py::dict d;
              d["held"] = held;
              d["ships"] = ships.p != nullptr ? as_obj(std::move(ships)) : py::object(py::none());
              d["step"] = step.p != nullptr ? as_obj(std::move(step)) : py::object(py::none());
              d["serial"] = serial;
              return d;
          },
          "TEST-ONLY: THE STEP STATE: {\"held\": the native roster held, \"ships\": the tick's "
          "held roster read or None, \"step\": the held scan or None, \"serial\": the native "
          "serial}.");
}

}  // namespace dauntless::host::step_drivers
