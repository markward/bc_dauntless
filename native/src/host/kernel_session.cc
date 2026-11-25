// native/src/host/kernel_session.cc
//
// THE KERNEL SESSION, shared: see kernel_session.h. Moved out of
// host_bindings.cc's k1session unchanged (T20 slice 20-I1a, commit 1).
#include "kernel_session.h"

#include <Python.h>

#include <cstdint>
#include <initializer_list>

#include "combat_write_apply.h"
#include "effect_drain.h"
#include "native_base.h"
#include "offmain_queue.h"
#include "sensor_queries.h"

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
        p->nc_d = globals_of("engine.appc.native_combat");
        p->sm_d = globals_of("engine.core.step_memo");
        p->ws = PyImport_ImportModule("engine.appc.weapon_subsystems");
        if (p->ws == nullptr) throw py::error_already_set();
        p->s_enabled = intern("_enabled");
        p->s_drain = intern("drain");
        p->s_pulse_stale = intern("_pulse_stale");
        p->s_pulse_modules = intern("_pulse_modules");
        p->s_refresh_stale_launches = intern("_refresh_stale_launches");
        p->s_part_swept = intern("_part_swept");
        p->s_part_gen = intern("_part_gen");
        p->s_part_pending = intern("_part_pending");
        p->s_resolve_stale_part_slots = intern("resolve_stale_part_slots");
        p->s_App = intern("App");
        p->s_g_kUtopiaModule = intern("g_kUtopiaModule");
        p->s_GetGameTime = intern("GetGameTime");
        p->s_game_time = intern("_game_time");
        p->s_depth = intern("_depth");
        p->s_active = intern("active");
        p->s_k1_compute = intern("_k1_compute");
        p->s_k1_compute_enter = intern("_k1_compute_enter");
        p->s_k1_compute_exit = intern("_k1_compute_exit");
        p->s_prof = intern("_prof");
        p->s_open_scope = intern("open_scope");
        p->s_compute_record = intern("_compute_record");
        p->s_k1_log_kernel_no_fires = intern("_k1_log_kernel_no_fires");
        p->s_k1_no_fire = intern("_k1_no_fire");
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
// fire_control_native() call). `_enabled` is read with no Python run;
// nothing but exactly True passes. The message is native_combat's
// _require_live's.
void require_configured(Host& h) {
    Ref en = global(h.nc_d, h.s_enabled);
    if (en.p == Py_True) return;
    PyErr_SetString(PyExc_RuntimeError,
                    "native combat: configure() has not run (it runs in setup_sdk, "
                    "before the first load); every native entry needs the mirror live");
    throw py::error_already_set();
}

// Whether _refresh_stale_launches() has anything to do.
bool launches_stale(Host& h) {
    Ref stale = global(h.nc_d, h.s_pulse_stale);
    if (stale.p != Py_False) return true;
    Ref mods = own(PyObject_GetAttr(h.ws, h.s_pulse_modules));
    PyObject* sys_modules = PySys_GetObject("modules");  // borrowed
    if (!PyDict_CheckExact(mods.p) || sys_modules == nullptr || !PyDict_CheckExact(sys_modules))
        return true;
    Py_ssize_t pos = 0;
    PyObject *script, *mod;
    while (PyDict_Next(mods.p, &pos, &script, &mod)) {
        PyObject* cur = PyDict_GetItemWithError(sys_modules, script);  // borrowed
        if (cur == nullptr) {
            if (PyErr_Occurred()) throw py::error_already_set();
            cur = Py_None;
        }
        if (cur != mod) return true;
    }
    return false;
}

// Whether resolve_stale_part_slots(ships) has anything to do (its own
// early outs, read in place). Called past require_configured.
bool parts_stale(Host& h) {
    // (No polled rows since C runtime phase 2 Task 16: the leaf is the
    // record's member, its every write marks the row pending.)
    {
        Ref swept = global(h.nc_d, h.s_part_swept);
        Ref gen = global(h.nc_d, h.s_part_gen);
        const int ne = PyObject_RichCompareBool(swept.p, gen.p, Py_NE);
        if (ne < 0) throw py::error_already_set();
        if (ne == 1) return true;
    }
    Ref pending = global(h.nc_d, h.s_part_pending);
    if (PyDict_CheckExact(pending.p)) return PyDict_GET_SIZE(pending.p) != 0;
    return truth(pending.p);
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

// combat_compute_take(1).
ComputeTaken take_k1() { return compute_take(1); }

// `top[i] += v`.
void add_into(PyObject* top, Py_ssize_t i, PyObject* v) {
    Ref idx = own(PyLong_FromSsize_t(i));
    Ref cur = own(PyObject_GetItem(top, idx.p));
    Ref sum = own(PyNumber_InPlaceAdd(cur.p, v));
    if (PyObject_SetItem(top, idx.p, sum.p) < 0) throw py::error_already_set();
}

// frame_profiler._enabled is exactly False.
bool profiler_off(Host& h) {
    Ref prof = global(h.nc_d, h.s_prof);
    Ref en = own(PyObject_GetAttr(prof.p, h.s_enabled));
    return en.p == Py_False;
}

void compute_enter(Host& h) {
    Ref stack = global(h.nc_d, h.s_k1_compute);
    if (!PyList_CheckExact(stack.p)) {
        call_global(h.nc_d, h.s_k1_compute_enter, {});
        return;
    }
    if (PyList_GET_SIZE(stack.p) != 0) {
        const ComputeTaken k = take_k1();
        Ref top = borrow(PyList_GET_ITEM(stack.p, PyList_GET_SIZE(stack.p) - 1));
        Ref ms = own(PyFloat_FromDouble(k.ms));
        Ref n = own(PyLong_FromLongLong(k.calls));
        add_into(top.p, 1, ms.p);
        add_into(top.p, 2, n.p);
    }
    Ref scope;
    if (profiler_off(h)) {
        scope = borrow(Py_None);
    } else {
        Ref prof = global(h.nc_d, h.s_prof);
        scope = own(PyObject_CallMethodNoArgs(prof.p, h.s_open_scope));
    }
    Ref entry = own(PyList_New(3));
    PyList_SET_ITEM(entry.p, 0, scope.release());
    PyList_SET_ITEM(entry.p, 1, Py_NewRef(h.float_zero));
    PyList_SET_ITEM(entry.p, 2, Py_NewRef(h.zero));
    if (PyList_Append(stack.p, entry.p) < 0) throw py::error_already_set();
}

void compute_exit(Host& h) {
    Ref stack = global(h.nc_d, h.s_k1_compute);
    if (!PyList_CheckExact(stack.p)) {
        call_global(h.nc_d, h.s_k1_compute_exit, {});
        return;
    }
    const ComputeTaken k = take_k1();
    if (PyList_GET_SIZE(stack.p) == 0) return;   // reset() mid-session (tests)
    Ref top = own(PyObject_CallMethod(stack.p, "pop", nullptr));
    Ref fast = own(PySequence_Fast(top.p, "cannot unpack non-iterable object"));
    if (PySequence_Fast_GET_SIZE(fast.p) != 3) {
        PyErr_Format(PyExc_ValueError, "expected 3 values to unpack (got %zd)",
                     PySequence_Fast_GET_SIZE(fast.p));
        throw py::error_already_set();
    }
    PyObject* where = PySequence_Fast_GET_ITEM(fast.p, 0);
    Ref ms = own(PyFloat_FromDouble(k.ms));
    Ref n = own(PyLong_FromLongLong(k.calls));
    Ref total_ms = own(PyNumber_Add(PySequence_Fast_GET_ITEM(fast.p, 1), ms.p));
    Ref total_n = own(PyNumber_Add(PySequence_Fast_GET_ITEM(fast.p, 2), n.p));
    // _compute_record(1, where, ms, n): `if n and _prof._enabled`.
    if (truth(total_n.p) && !profiler_off(h))
        call_global(h.nc_d, h.s_compute_record, {h.k1_index, where, total_ms.p, total_n.p});
}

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

// combat_set_applier(ctx): the previous context (owned).
Ref set_applier(PyObject* ctx) {
    return own(dauntless::host::write_applier().set_context(ctx));
}


bool drain_due() {
    return dauntless::host::native_base::any_pending_free() ||
           dauntless::host::offmain_queue::nonempty();
}

}  // namespace dauntless::host::kernel_session
