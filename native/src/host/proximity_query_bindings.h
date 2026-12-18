// native/src/host/proximity_query_bindings.h
//
// THE PROXIMITY QUERY FAMILY (proximity_query_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.9): GetNearObjects' cached query (`proxnear`) and
// THE PROXIMITY REPORT (proxpass::report_released, declared in
// proximity_pass.h). Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The family's module-body block, called at its old place in
// PYBIND11_MODULE (host_bindings.cc). A global namespace, not
// dauntless::host:: (Ruling H-32).
namespace proximity_query_bindings {
// prox_near, _test_prox_memo_hits, _test_radius_row_reads,
// _test_read_radius.
void install(pybind11::module_& m);
}  // namespace proximity_query_bindings
