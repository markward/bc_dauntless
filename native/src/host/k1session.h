// native/src/host/k1session.h
//
// THE K1 SESSION'S NAMES (`k1session`, host_bindings.cc "The K1 session in
// C"; C runtime phase 2 hygiene, Task 3 slice 3.10; Ruling H-30: the K1
// session family owns them). What another file's family names through
// k1session:: is declared here: the field strength family
// (field_strength_bindings.cc). Both are THE KERNEL SESSION's
// (kernel_session.h), named in k1session as in host_bindings.cc. Global,
// as the namespace was (anonymous) there. Declarations only.
#pragma once

#include "kernel_session.h"

namespace k1session {

namespace ks = dauntless::host::kernel_session;
using ks::host;
using ks::import_app;
using ks::rethrow_as_python;

}  // namespace k1session
