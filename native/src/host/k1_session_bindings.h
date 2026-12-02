// native/src/host/k1_session_bindings.h
//
// THE K1 SESSION FAMILY (k1_session_bindings.cc; C runtime phase 2
// hygiene, Task 3 slice 3.8): the K1 session in C (`k1session`, with THE
// SDK ROUTES and their C API, k1_sdk_routes.h), StartFiring (`startfire`),
// its writes (`owned`) and the fire path's fallback counters (`firefb`).
// What another file's family calls of them: k1session.h, startfire.h,
// owned.h, firefb.h. Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The family's registrations, called in a row where the shared
// registration loop held their defs in PYBIND11_MODULE (host_bindings.cc;
// Ruling H-26a REVISED), native_context between the first and the second.
// A global namespace, not dauntless::host:: (Ruling H-32).
namespace k1_session_bindings {
// combat_k1_session_system / _tractor / _run / _entry,
// combat_k1_sdk_dumb_fire / _fire / _can_fire.
void install_session(pybind11::module_& m);
// install_start_firing, _test_start_firing_kind_of.
void install_start_firing(pybind11::module_& m);
// fire_fallback_counts, fire_fallback_reset, fire_native_counts.
void install_fallbacks(pybind11::module_& m);
}  // namespace k1_session_bindings
