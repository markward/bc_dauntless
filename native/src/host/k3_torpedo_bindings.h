// native/src/host/k3_torpedo_bindings.h
//
// THE K3 TORPEDO KERNEL'S BINDINGS (k3_torpedo_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): torpedo_table.h, k3_projectiles.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace k3_torpedo_bindings {
// The table's block: combat_torp_add, combat_torp_drop,
// combat_torp_clear, combat_torp_size, combat_torp_handles,
// combat_torp_reorder, combat_torp_set_visual, combat_torp_dump.
void install_table(pybind11::module_& m);
// combat_k3_kinds, combat_k3_begin, combat_k3_next, combat_k3_end,
// combat_k3_apply_hits, combat_k3_abandon, combat_k3_open,
// combat_k3_counts, combat_k3_reset_counts.
void install(pybind11::module_& m);
}  // namespace k3_torpedo_bindings
