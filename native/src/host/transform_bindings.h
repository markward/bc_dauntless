// native/src/host/transform_bindings.h
//
// THE TRANSFORM STORE'S BINDINGS (transform_bindings.cc; C runtime phase 2
// hygiene, Task 3, Ruling H-27 (e)): the store's doors and THE OFF-MAIN
// RULE's bindings (store_offmain.h), its bulk reads, and its proximity
// queries, torpedo flight's broadphase and its counts. Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The family's module-body blocks, each called at its block's old place in
// PYBIND11_MODULE (host_bindings.cc), in this order. A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace transform_bindings {
// transform_alloc, transform_free, transform_get_position,
// transform_set_position, transform_get_rotation, transform_set_rotation,
// then store_offmain::install (is_main_thread, main_thread_ident,
// test_set_main_ident, transform_offmain_*; it captures the main thread's
// ident).
void install_store(pybind11::module_& m);
// transform_get_rotation_col, transform_get_positions.
void install_reads(pybind11::module_& m);
// transform_within_radius, transform_near_indices,
// transform_near_indices_sized, transform_proximity_report,
// transform_sweep_candidates, transform_live_count, transform_capacity.
void install_queries(pybind11::module_& m);
}  // namespace transform_bindings
