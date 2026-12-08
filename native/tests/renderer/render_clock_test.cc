// renderer::render_now / thread roles (renderer/render_clock.h, thread_role.h).
#include <gtest/gtest.h>

#include <renderer/render_clock.h>
#include <renderer/thread_role.h>

#include <cstdlib>
#include <thread>

#ifdef _WIN32
// setenv(3)/unsetenv(3) are POSIX; the MSVC CRT spells them _putenv_s, where
// an empty value removes the variable (as host_main.cc does).
namespace {
int setenv(const char* name, const char* value, int /*overwrite*/) {
    return _putenv_s(name, value);
}
int unsetenv(const char* name) { return _putenv_s(name, ""); }
}  // namespace
#endif

TEST(RenderClock, FixedStepAdvancesOnlyOnAdvance) {
    setenv("DAUNTLESS_FIXED_CLOCK_STEP", "0.01", 1);
    renderer::configure_render_clock_from_env();
    EXPECT_EQ(renderer::render_now(), 0.0);
    EXPECT_EQ(renderer::render_now(), 0.0);
    renderer::advance_render_clock();
    EXPECT_DOUBLE_EQ(renderer::render_now(), 0.01);
    unsetenv("DAUNTLESS_FIXED_CLOCK_STEP");
    renderer::configure_render_clock_from_env();
}

TEST(RenderClock, RealClockWithoutEnv) {
    unsetenv("DAUNTLESS_FIXED_CLOCK_STEP");
    renderer::configure_render_clock_from_env();
    const double a = renderer::render_now();
    renderer::advance_render_clock();
    const double b = renderer::render_now();
    EXPECT_LE(a, b);
}

TEST(RenderClock, InlineSwitchReadsEnv) {
    setenv("DAUNTLESS_RENDER_INLINE", "1", 1);
    renderer::configure_render_inline_from_env();
    EXPECT_TRUE(renderer::render_inline());
    unsetenv("DAUNTLESS_RENDER_INLINE");
    renderer::configure_render_inline_from_env();
    EXPECT_FALSE(renderer::render_inline());
}

TEST(RenderClock, ThreadRolesPassBeforeMarkAndSplitAfter) {
    renderer::reset_thread_roles_for_test();
    EXPECT_TRUE(renderer::on_main_thread());
    EXPECT_TRUE(renderer::on_render_thread());
    renderer::mark_main_thread();
    std::thread t([] {
        renderer::mark_render_thread();
        EXPECT_TRUE(renderer::on_render_thread());
        EXPECT_FALSE(renderer::on_main_thread());
    });
    t.join();
    EXPECT_TRUE(renderer::on_main_thread());
    EXPECT_FALSE(renderer::on_render_thread());
    renderer::reset_thread_roles_for_test();
}

TEST(RenderClock, InlineMakesOneThreadBothRoles) {
    setenv("DAUNTLESS_RENDER_INLINE", "1", 1);
    renderer::configure_render_inline_from_env();
    renderer::reset_thread_roles_for_test();
    renderer::mark_main_thread();
    renderer::mark_render_thread();
    EXPECT_TRUE(renderer::on_main_thread());
    EXPECT_TRUE(renderer::on_render_thread());
    unsetenv("DAUNTLESS_RENDER_INLINE");
    renderer::configure_render_inline_from_env();
    renderer::reset_thread_roles_for_test();
}
