// native/src/host/gil_guard.h
//
// THE DEBUG GIL GUARD (native App layer Stage 11+12 Task A1, spec
// 2026-11-20-native-app-stage11-12-design.md §4.2 A1 and ruling 2; our
// design). pybind11's Debug assert already guards a py::handle's reference
// counts; this guards the raw C-API chokepoints it cannot see (aitree's Ref
// and bridge ops, the row object table's lookups, the effect queue's object
// entries and its release, the K1 launch modules and K1Held, the timer,
// TimeSlice and tick queue entries, the roster cursors' owned set order).
//
//   DAUNTLESS_REQUIRE_GIL(where)  Debug: this thread holds the GIL
//       (PyGILState_Check() == 1) and is in no NoPythonScope, else one
//       stderr line "DAUNTLESS_REQUIRE_GIL: <where>: no GIL" (or
//       "...: inside NoPythonScope") and std::abort(). Release: nothing.
//   NoPythonScope     RAII: a region that must reach no Python (a released
//       compute opens one; Stage 11+12 Task B4 the AI walk's core). The
//       depth is THREAD-LOCAL: it says what this thread may do, not what
//       another thread holding the GIL may.
//   AllowPythonScope  RAII: inside a NoPythonScope, a region that may
//       (a bridge op): saves the depth, sets 0, restores it.
//
// A process that never initialised Python (the C++ tests) reads
// PyGILState_Check() as 1 (CPython: no thread-state key yet), so only a
// NoPythonScope makes the guard fire there.
#pragma once

#include <Python.h>

#include <cstdio>
#include <cstdlib>

namespace dauntless::host {

namespace gil_guard_detail {
inline int& depth() {
    thread_local int d = 0;
    return d;
}
}  // namespace gil_guard_detail

// This thread's NoPythonScope depth (0 outside any, and under an
// AllowPythonScope).
inline int no_python_depth() { return gil_guard_detail::depth(); }

class NoPythonScope {
public:
    NoPythonScope() { ++gil_guard_detail::depth(); }
    ~NoPythonScope() { --gil_guard_detail::depth(); }
    NoPythonScope(const NoPythonScope&) = delete;
    NoPythonScope& operator=(const NoPythonScope&) = delete;
};

class AllowPythonScope {
public:
    AllowPythonScope() : saved_(gil_guard_detail::depth()) {
        gil_guard_detail::depth() = 0;
    }
    ~AllowPythonScope() { gil_guard_detail::depth() = saved_; }
    AllowPythonScope(const AllowPythonScope&) = delete;
    AllowPythonScope& operator=(const AllowPythonScope&) = delete;

private:
    int saved_;
};

// The guard's verdict for a PyGILState_Check() result and a depth: nullptr
// (Python may run here), "no GIL" or "inside NoPythonScope".
inline const char* gil_fault(int gil_state, int depth) {
    if (gil_state != 1) return "no GIL";
    if (depth != 0) return "inside NoPythonScope";
    return nullptr;
}

[[noreturn]] inline void gil_guard_abort(const char* where, const char* why) {
    std::fprintf(stderr, "DAUNTLESS_REQUIRE_GIL: %s: %s\n", where, why);
    std::fflush(stderr);
    std::abort();
}

inline void require_gil(const char* where) {
    if (const char* why = gil_fault(PyGILState_Check(), no_python_depth()))
        gil_guard_abort(where, why);
}

}  // namespace dauntless::host

#ifdef NDEBUG
#define DAUNTLESS_REQUIRE_GIL(where) ((void)0)
#else
#define DAUNTLESS_REQUIRE_GIL(where) ::dauntless::host::require_gil(where)
#endif
