// native/src/host/k1_step.h
//
// K1'S STEP (kernel_bindings.cc "K1's step: one session whole"; C runtime
// phase 2 hygiene, Task 3 slice 3.8). Its owner is K1's step itself: it
// sits beside the K1 launch modules and append entries it calls, and moved
// with them to kernel_bindings.cc (slice 3.1). Its two callers:
// combat_k1_next (k1_fire_control_bindings.cc) and the K1
// session (k1session, k1_session_bindings.cc). K1Step moved here whole; the
// two functions are declared, defined in kernel_bindings.cc.
// File-private in host_bindings.cc until the Task 3 split; external since,
// on purpose: another file uses each name declared here (Task 5 slice 5O
// kept it all).
#pragma once

#include <cstdint>

#include "pyhelp.h"   // pyhelp::Ref

struct K1Step {
    int kind;
    std::uint64_t no_fire_new;   // K1NoFire bits counted for the first time
};

// One K1 session step: the kernel's next() with the GIL released (THE GIL
// RELEASE), then its entries appended with the lock held.
K1Step k1_step();

// The K1NoFire names of `bits`, in order, as a tuple (owned).
pyhelp::Ref k1_no_fire_names(std::uint64_t bits);
