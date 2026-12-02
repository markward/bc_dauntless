// native/src/host/compute_release.cc -- see compute_release.h.
//
// Moved out of host_bindings.cc unchanged (C runtime phase 2 hygiene, Task 3
// slice 3.9, into host_bindings_shared.cc; Ruling H-34 renamed it here in
// slice 3.1, with kernel_session::compute_take, the timers' read-and-reset).
// Not on DAUNTLESS_HOST_EXACT_FP_SOURCES, as host_bindings.cc is not (the
// home of kernel_session, kernel_session.cc, is).
#include "compute_release.h"

#include <array>
#include <cstddef>

#include "kernel_session.h"   // ComputeTaken, compute_take

// THE COMPUTE TIMERS' accumulators (compute_release.h).
std::array<ComputeTimer, kComputeKernels>& compute_timers() {
    static std::array<ComputeTimer, kComputeKernels> t;
    return t;
}

// Kernel `kernel`'s compute since the last take, then zeroed: the one
// read-and-reset, for combat_compute_take and the C kernel sessions'
// compute rows (Stage 5b; kernel_session.h). `kernel` 0 <= k <
// kComputeKernels (the caller checks).
namespace dauntless::host::kernel_session {
ComputeTaken compute_take(int kernel) {
    ComputeTimer& t = compute_timers()[static_cast<size_t>(kernel)];
    const ComputeTimer taken = t;
    t = ComputeTimer{};
    return {static_cast<double>(taken.ns) / 1e6, taken.calls};
}
}  // namespace dauntless::host::kernel_session

// THE GIL PROBE's state (compute_release.h).
GilProbe& gil_probe() {
    static GilProbe p;
    return p;
}
