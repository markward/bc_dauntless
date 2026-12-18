// native/src/host/sensor_kernel_bindings.h
//
// THE SENSOR KERNEL'S BINDINGS (sensor_kernel_bindings.cc; C runtime
// phase 2 hygiene, Task 3 slice 3.12): sensor_detect.h.
//
// Declarations only, no inline or template body.
#pragma once

#include <pybind11/pybind11.h>

// The system's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace,
// not dauntless::host:: (Ruling H-32).
namespace sensor_kernel_bindings {
// combat_sensor_skip_counts, combat_sensor_reset_skip_counts,
// sensor_kernel_can_detect, sensor_kernel_concealment_at,
// sensor_kernel_effective_sensor_range, sensor_kernel_in_reach,
// sensor_kernel_is_hidden_by_cloak, sensor_kernel_jammed,
// sensor_kernel_occ_blocked, sensor_kernel_occ_begin_tick,
// sensor_kernel_occ_reset, sensor_kernel_latch_reset,
// sensor_kernel_latched, sensor_kernel_set_latched,
// sensor_kernel_latch_snapshot, sensor_kernel_latch_restore,
// sensor_kernel_latch_pairs, combat_memo_clear,
// sensor_test_set_local_concealment, sensor_test_clear,
// sensor_query_counts, sensor_occ_state.
void install(pybind11::module_& m);
}  // namespace sensor_kernel_bindings
