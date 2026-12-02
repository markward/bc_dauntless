// native/src/host/k1session.h
//
// THE K1 SESSION'S NAMES (`k1session`, k1_session_bindings.cc "The K1
// session, natively"; C runtime phase 2 hygiene, Task 3 slices 3.10 and
// 3.8; Ruling H-30: the K1 session family owns them). What another file's
// family names through k1session:: is declared here: the field strength
// family (field_strength_bindings.cc), FireScript's Update (`fire`,
// fire_script_bindings.cc) and the combat mirror scope's
// combat_k1_clear_depleted (k1_fire_control_bindings.cc). The three using-
// declarations are THE KERNEL SESSION's (kernel_session.h), named in
// k1session as in its file. File-private in host_bindings.cc until the Task
// 3 split; external now (Task 5 narrows it). Declarations only.
#pragma once

#include <cstdint>

#include "kernel_session.h"

namespace k1session {

namespace ks = dauntless::host::kernel_session;
using ks::host;
using ks::import_app;
using ks::rethrow_as_python;

// combat_k1_clear_depleted(h): THE MAIN-THREAD RULE first, then a released
// compute's refusal, then the weapon row's `_depleted` := 0.
void clear_depleted(std::int64_t weapon);

}  // namespace k1session
