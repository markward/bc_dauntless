// native/src/host/preprocessor_entry_bindings.h
//
// THE PREPROCESSOR ENTRIES (preprocessor_entry_bindings.cc; C runtime phase
// 2 hygiene, Task 3 slice 3.7): GetTargetRating and TestCourseOverride as C
// callables (`ppentry`, file-private there). Declarations only.
#pragma once

#include <pybind11/pybind11.h>

// The family's registrations, called right after the shared registration
// loop in PYBIND11_MODULE (host_bindings.cc), where the loop held them
// (Ruling H-26a REVISED). A global namespace, not dauntless::host::
// (Ruling H-32).
namespace preprocessor_entry_bindings {
// make_target_rating, make_test_course_override.
void install(pybind11::module_& m);
}  // namespace preprocessor_entry_bindings
