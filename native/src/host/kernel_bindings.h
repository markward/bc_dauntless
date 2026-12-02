// native/src/host/kernel_bindings.h
//
// The kernel bindings' helpers other host bindings call (C runtime phase 2
// hygiene, Task 3 slice 3.1; Ruling H-30: their owner is the kernel
// bindings, kernel_bindings.cc, which defines them). The bodies themselves
// (namespace dauntless::host::kbind) are declared in kernel_drivers.h; K1's
// step in k1_step.h. Callers here: the combat mirror scope's per-system
// binding files and combat_drain::unregister_row (mirror_store_bindings.cc).
//
// Global: file-private in host_bindings.cc until the Task 3 split; external
// now (Task 5 narrows it).
//
// Declarations only, no inline or template body (one constexpr table).
#pragma once

#include <Python.h>

#include <pybind11/pybind11.h>

#include <cstdint>
#include <span>
#include <tuple>
#include <utility>
#include <vector>

#include "set_index_bindings.h"                // roster::Kind
#include "dauntless/combat/k2_beams.h"         // K2Context
#include "dauntless/combat/subsystem_step.h"   // SubsystemEntry

// combat_k2_scan_rows's body: each ship's Object handle, -1 for none (a new
// list; nullptr with the Python error set).
PyObject* k2_scan_rows(PyObject* ships, PyObject* obj_kind,
                       PyObject* kind_shift);

// The (bank, target, bubble entry, trace tier) of each damage pulse the last
// combat_k2_next record carried (combat_k2_last_hits).
using K2LastHit = std::tuple<std::int64_t, std::int64_t, bool, int>;
std::vector<K2LastHit>& k2_last_hits();

// THE K1 LAUNCH MODULES: drop every row's module (combat_clear keeps the
// property templates'), or row `h`'s (combat_unregister).
void k1_launch_modules_clear(bool keep_properties = false);
void k1_launch_module_release(std::int64_t h);

// The subsystem stage's entries into the combat effect queue, in walk order.
void subsys_append_entries(
    std::span<const dauntless::combat::SubsystemEntry> entries);

// Namespace kbind's own helpers the combat mirror scope's bindings also use
// (beyond kernel_drivers.h, which the drivers read).
namespace dauntless::host::kbind {

// K2's per-step context dict, parsed into the kernel's K2Context
// (combat_k2_begin, combat_beam_feed and combat_k3_begin share it).
void k2_apply_ctx(dauntless::combat::K2Context& c, const pybind11::dict& d);

// The hit tiers' names, by K2/K3 HitTier (K2's and K3's records).
constexpr const char* kK2Tiers[] = {"mesh", "sphere", "fallback", "origin"};

// A native roster, whole: [(object, handle or -1)] (combat_roster_rows).
std::vector<std::pair<pybind11::object, std::int64_t>> roster_rows(roster::Kind kind);

}  // namespace dauntless::host::kbind
