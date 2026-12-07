#include "renderer/thread_role.h"

#include "renderer/render_clock.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <thread>

namespace renderer {

namespace {
std::atomic<bool> g_main_set{false};
std::atomic<bool> g_render_set{false};
std::thread::id g_main_id;
std::thread::id g_render_id;
std::atomic<bool> g_inline{false};
std::atomic<bool> g_render_stopped{false};
}  // namespace

// Declared in render_clock.h; defined here so the role library stands alone.
bool render_inline() noexcept { return g_inline.load(std::memory_order_relaxed); }

void configure_render_inline_from_env() {
    const char* s = std::getenv("DAUNTLESS_RENDER_INLINE");
    g_inline.store(s != nullptr && s[0] == '1' && s[1] == '\0');
}

void mark_main_thread() {
    g_main_id = std::this_thread::get_id();
    g_main_set.store(true, std::memory_order_release);
}

void mark_render_thread() {
    g_render_id = std::this_thread::get_id();
    g_render_stopped.store(false, std::memory_order_release);
    g_render_set.store(true, std::memory_order_release);
}

void mark_render_thread_stopped() {
    g_render_stopped.store(true, std::memory_order_release);
}

bool render_thread_stopped() noexcept {
    return g_render_stopped.load(std::memory_order_acquire);
}

bool on_main_thread() noexcept {
    if (!g_main_set.load(std::memory_order_acquire)) return true;
    return g_main_id == std::this_thread::get_id();
}

bool on_render_thread() noexcept {
    if (render_inline()) return on_main_thread();
    if (!g_render_set.load(std::memory_order_acquire)) return true;
    return g_render_id == std::this_thread::get_id();
}

void reset_thread_roles_for_test() noexcept {
    g_main_set.store(false);
    g_render_set.store(false);
    g_render_stopped.store(false);
}

void thread_role_violation(const char* fn, const char* role) {
    std::fprintf(stderr, "thread role violation: %s must run on the %s thread\n",
                 fn, role);
    std::abort();
}

}  // namespace renderer
