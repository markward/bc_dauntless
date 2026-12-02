// native/src/host/damage_bindings.h
//
// THE DAMAGE FAMILY (damage_bindings.cc; C runtime phase 2 hygiene, Task 3
// slice 3.2): native damage's helpers, THE FAST DAMAGE ENTRIES and THE
// DAMAGE ENTRY. What other files use (the kernel bindings' bodies `kbind`,
// kernel_bindings.cc; the subsystem stage, subsystem_stage_bindings.cc;
// combat_apply_hit and combat_damage_system, effect_queue_bindings.cc; the
// install of the three combat_dmg_* registrations, host_bindings.cc) is
// declared here; the types and templates it needs are defined here whole.
// File-private in host_bindings.cc until the Task 3 split; external since,
// on purpose: another file uses each name declared here (Task 5 slice 5O
// kept it all).
//
// It carries template bodies: never include it from a
// DAUNTLESS_HOST_EXACT_FP_SOURCES file (one COMDAT under two flag sets).
#pragma once

#include <Python.h>
#include <pybind11/pybind11.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "combat_write_apply.h"   // write_applier (dmg_fast_run)
#include "dauntless/combat/damage.h"
#include "dauntless/combat/k2_beams.h"   // K2PulseCtx
#include "dauntless/combat/mirror.h"     // Vec3

// The alias the global-scope declarations below name (the family has no
// namespace of its own to hold it).
namespace py = pybind11;

// The DamageOut buffers damage_run reuses: one per nesting depth (the
// Python an entry's resolution may run -- a test's registry -- may make
// another native damage call), each cleared before use and keeping its
// capacity, so a call allocates (and moves its entries through a vector's
// regrowth) only the first time.
struct DamageOutPool {
    std::vector<std::unique_ptr<dauntless::combat::DamageOut>> outs;
    size_t depth = 0;
};

// The pool's one instance (damage_bindings.cc).
DamageOutPool& damage_out_pool();

// What a damage.h call answered: done, or that it fell back (the mirror as
// it was, nothing queued). A condition write's caller counts the reason
// (native_combat.damage_python_calls, Stage 3d spec §4.4; our design) and
// raises float()'s error; a hit raises the fallback (C runtime phase 2
// Task 12: no Python body stands behind it).
// NoRow: a hit on a target with no Object row that is no row-less type
// (THE DAMAGE ENTRY): nothing ran.
enum class DmgRun { Done, Unrepresentable, NoRow };

// A native damage call's entries into the effect queue, in order
// (damage_bindings.cc).
void damage_append_entries(const std::vector<dauntless::combat::DamageEntry>& entries,
                           PyObject* held, PyObject* target = nullptr);

// The reason a non-kernel damage call fell back (damage_bindings.cc).
PyObject* dmg_answer(DmgRun r);

// Run a damage.h call: the reason when it fell back (the mirror is as it
// was, nothing queued: the caller runs the Python); else (Done) its
// entries queued, their operands resolved through the session's applier
// context. Its writes are the mirror's alone: the rows own every value
// (Stage 3d).
template <class Fn>
DmgRun damage_run_why(Fn&& fn, PyObject* held, PyObject* target = nullptr,
                      std::string* why = nullptr) {
    namespace cb = dauntless::combat;
    namespace hq = dauntless::host;
    DamageOutPool& pool = damage_out_pool();
    if (pool.depth == pool.outs.size())
        pool.outs.push_back(std::make_unique<cb::DamageOut>());
    cb::DamageOut& out = *pool.outs[pool.depth];
    out.clear();
    struct Depth {
        DamageOutPool& p;
        ~Depth() { --p.depth; }
    } depth{pool};
    ++pool.depth;
    try {
        fn(out);
    } catch (const std::invalid_argument& e) {
        if (why != nullptr) *why = e.what();
        return DmgRun::Unrepresentable;
    }
    damage_append_entries(out.entries, held, target);
    return DmgRun::Done;
}

// damage_run_why, true when done.
template <class Fn>
bool damage_run(Fn&& fn, PyObject* held) {
    return damage_run_why(std::forward<Fn>(fn), held) == DmgRun::Done;
}

// A kernel's damage entries, every H operand the object handle `held`
// names now (damage_bindings.cc).
void damage_append_held(const std::vector<dauntless::combat::DamageEntry>& entries,
                        std::int64_t held);

// A kernel's damage context from the driver's dict (damage_bindings.cc).
dauntless::combat::K2PulseCtx k2_pulse_ctx(const py::dict& d);

// An optional point argument: None, or three floats (damage_bindings.cc).
void damage_point(const py::object& o, bool& has, dauntless::combat::Vec3& v);

// Run `fn` (a damage_run_why call) under the reused context `ctx`; the
// caller's context restored and the pins emptied after, whatever happens.
// A Python object (dmg_answer: True or the fallback's reason), or nullptr
// with an error set.
template <class Fn>
PyObject* dmg_fast_run(PyObject* ctx, Fn&& fn) {
    namespace hq = dauntless::host;
    PyObject* prev = hq::write_applier().set_context(ctx);
    if (prev == nullptr) return nullptr;
    DmgRun done = DmgRun::Unrepresentable;
    std::optional<py::error_already_set> err;
    const char* what = nullptr;
    try {
        done = fn();
    } catch (py::error_already_set& e) {
        err.emplace(std::move(e));      // fetched: no error is set now
    } catch (const std::exception& e) {
        what = e.what();
    }
    PyObject* back = hq::write_applier().set_context(prev);
    Py_DECREF(prev);
    Py_XDECREF(back);
    PyObject* pins = PyTuple_GET_ITEM(ctx, 0);
    if (PyDict_GET_SIZE(pins) != 0) PyDict_Clear(pins);
    if (back == nullptr) {
        // Restoring a context it held a moment ago cannot fail; if it did,
        // its error wins.
        return nullptr;
    }
    if (err) {
        err->restore();
        return nullptr;
    }
    if (what != nullptr) {
        PyErr_SetString(PyExc_RuntimeError, what);
        return nullptr;
    }
    return dmg_answer(done);
}

// The reused context `ctx` is usable: a (pins dict, registry) tuple not
// already installed (damage_bindings.cc).
bool dmg_fast_ctx_ok(PyObject* ctx);

// THE DAMAGE ENTRY: combat.apply_hit's whole hit (damage_bindings.cc).
DmgRun hit_entry(dauntless::combat::HitInput in,
                 const dauntless::combat::DamageContext& dc, PyObject* target,
                 PyObject* source);

// The family's module-body block: THE FAST DAMAGE ENTRIES' three
// registrations (combat_dmg_set_condition, combat_dmg_damage_system,
// combat_dmg_set_max_condition), called at their old place inside
// PYBIND11_MODULE's combat mirror installs (host_bindings.cc). A global
// namespace named after the file (Ruling H-32).
namespace damage_bindings {
void install(pybind11::module_& m);
}  // namespace damage_bindings
