// native/src/host/k2_beam_bindings.h
//
// THE K2 BEAM KERNEL'S BINDINGS (k2_beam_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.12): k2_beams.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace k2_beam_bindings {
// combat_k2_kinds, combat_k2_begin.
void install_begin(pybind11::module_& m);
// combat_k2_scan_rows, combat_k2_next, combat_k2_drain, combat_k2_rests,
// combat_k2_end, combat_k2_abandon, combat_k2_open, combat_k2_counts,
// combat_k2_last_hits, combat_k2_take_hits.
void install_drain(pybind11::module_& m);
// combat_k2_reset_counts.
void install_reset_counts(pybind11::module_& m);
}  // namespace k2_beam_bindings
