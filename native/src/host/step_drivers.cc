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

#include <cstddef>
#include <cstdint>

#include <pybind11/pybind11.h>

#include "callout.h"
#include "dauntless/combat/mirror.h"
#include "kernel_drivers.h"
#include "kernel_session.h"
#include "store_offmain.h"
#include "torpedoes_native.h"

namespace dauntless::host::step_drivers {

namespace {

namespace py = pybind11;
namespace cb = dauntless::combat;
namespace co = dauntless::host::callout;
namespace kd = dauntless::host::kernel_drivers;
namespace ks = dauntless::host::kernel_session;

using ks::borrow;
using ks::call_global;
using ks::Host;
using ks::own;
using ks::Ref;
using ks::truth;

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

int scan_traverse(PyObject* self, visitproc visit, void* arg) {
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
    {Py_tp_traverse, reinterpret_cast<void*>(&scan_traverse)},
    {Py_tp_clear, reinterpret_cast<void*>(&scan_clear)},
    {Py_tp_dealloc, reinterpret_cast<void*>(&scan_dealloc)},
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
// body, its own main-thread check included).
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
    kd::count_part_resolve(kd::ResolveSite::StepScan);
    call_global(h.nc_d, nm("resolve_stale_part_slots"), {ships.p});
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
        call_global(h.nc_d, nm("_log_once"), {key.p, msg.p});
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
          },
          "native_combat.reset's statements for the step drivers: the step's scan and the "
          "tick's roster read dropped (the native step state is reset() 's own call).");
    m.def("combat_current_scan",
          [] {
              require_main("combat_current_scan");
              return as_obj(current_scan(ks::host()));
          },
          "THE CURRENT SCAN: the held step scan, re-taken when there is none or its serial "
          "is not the native state's (until K3 and K4 are C).");
    m.def("combat_held_scan",
          [] {
              PyObject* s = state().step;
              return s != nullptr ? py::reinterpret_borrow<py::object>(s) : py::object(py::none());
          },
          "The held step scan, or None (until K4 is C).");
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
