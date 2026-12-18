// native/tests/host/gil_guard_test.cc
//
// The Debug GIL guard (gil_guard.h; native App layer Stage 11+12 Task A1,
// spec 2026-11-20-native-app-stage11-12-design.md §4.2 A1, ruling 2):
// NoPythonScope's thread-local depth, AllowPythonScope's save / zero /
// restore, the two verdicts, and DAUNTLESS_REQUIRE_GIL aborting inside a
// NoPythonScope (Debug) but not under an AllowPythonScope. Python is never
// initialised here, so PyGILState_Check() reads 1 (CPython: no thread-state
// key yet) and only the scope can make the guard fire; the no-GIL verdict
// is pinned through gil_fault.
#include <gtest/gtest.h>

#include "gil_guard.h"

#include <thread>

namespace {

using dauntless::host::AllowPythonScope;
using dauntless::host::gil_fault;
using dauntless::host::no_python_depth;
using dauntless::host::NoPythonScope;

TEST(GilGuard, NoPythonScopeNestsAndUnwinds) {
    EXPECT_EQ(no_python_depth(), 0);
    {
        NoPythonScope a;
        EXPECT_EQ(no_python_depth(), 1);
        {
            NoPythonScope b;
            EXPECT_EQ(no_python_depth(), 2);
        }
        EXPECT_EQ(no_python_depth(), 1);
    }
    EXPECT_EQ(no_python_depth(), 0);
}

TEST(GilGuard, AllowPythonScopeZeroesThenRestores) {
    NoPythonScope a;
    NoPythonScope b;
    {
        AllowPythonScope allow;
        EXPECT_EQ(no_python_depth(), 0);
        {
            NoPythonScope inner;  // a walk nested in a bridge op
            EXPECT_EQ(no_python_depth(), 1);
        }
        EXPECT_EQ(no_python_depth(), 0);
    }
    EXPECT_EQ(no_python_depth(), 2);
}

TEST(GilGuard, DepthIsPerThread) {
    NoPythonScope a;
    int seen = -1;
    std::thread t([&] { seen = no_python_depth(); });
    t.join();
    EXPECT_EQ(seen, 0);
    EXPECT_EQ(no_python_depth(), 1);
}

TEST(GilGuard, TheVerdicts) {
    EXPECT_EQ(gil_fault(1, 0), nullptr);
    EXPECT_STREQ(gil_fault(0, 0), "no GIL");
    EXPECT_STREQ(gil_fault(0, 1), "no GIL");
    EXPECT_STREQ(gil_fault(1, 1), "inside NoPythonScope");
}

TEST(GilGuard, RequireOutsideAnyScopePasses) {
    DAUNTLESS_REQUIRE_GIL("gil_guard_test outside");
    SUCCEED();
}

TEST(GilGuard, RequireUnderAllowPythonScopePasses) {
    NoPythonScope s;
    AllowPythonScope allow;
    DAUNTLESS_REQUIRE_GIL("gil_guard_test allowed");
    SUCCEED();
}

TEST(GilGuard, RequireAfterTheScopeClosesPasses) {
    { NoPythonScope s; }
    DAUNTLESS_REQUIRE_GIL("gil_guard_test after");
    SUCCEED();
}

#ifndef NDEBUG
TEST(GilGuardDeathTest, RequireInsideNoPythonScopeAborts) {
    GTEST_FLAG_SET(death_test_style, "threadsafe");
    EXPECT_DEATH(
        {
            NoPythonScope s;
            DAUNTLESS_REQUIRE_GIL("gil_guard_test inside");
        },
        "DAUNTLESS_REQUIRE_GIL: gil_guard_test inside: inside NoPythonScope");
}
#endif

}  // namespace
