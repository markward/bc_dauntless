// Thread roles: which thread is "main" (Python, sim) and which is "render"
// (GL). In inline mode (render_inline()) one thread holds both roles. Before
// any mark_* call both queries are true, so code that never ran init (unit
// tests) is unaffected.
#pragma once

namespace renderer {

void mark_main_thread();
void mark_render_thread();
// The marked render thread has exited (RenderThread's exit and stop() call
// this). Cleared by the next mark_render_thread() and by
// reset_thread_roles_for_test().
void mark_render_thread_stopped();
bool render_thread_stopped() noexcept;
bool on_main_thread() noexcept;
bool on_render_thread() noexcept;

// Test hook: forget both marks (environment-style; not an engine binding).
void reset_thread_roles_for_test() noexcept;

[[noreturn]] void thread_role_violation(const char* fn, const char* role);

}  // namespace renderer

#ifndef NDEBUG
#define DAUNTLESS_ASSERT_MAIN()                                              \
    do {                                                                     \
        if (!::renderer::on_main_thread())                                   \
            ::renderer::thread_role_violation(__func__, "main");             \
    } while (0)
#define DAUNTLESS_ASSERT_RENDER()                                            \
    do {                                                                     \
        if (!::renderer::on_render_thread())                                 \
            ::renderer::thread_role_violation(__func__, "render");           \
    } while (0)
#else
#define DAUNTLESS_ASSERT_MAIN() ((void)0)
#define DAUNTLESS_ASSERT_RENDER() ((void)0)
#endif
