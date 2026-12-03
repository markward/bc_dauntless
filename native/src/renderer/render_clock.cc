#include "renderer/render_clock.h"

#include <GLFW/glfw3.h>

#include <atomic>
#include <cstdlib>

namespace renderer {

namespace {
std::atomic<double> g_step{0.0};   // > 0 means fixed mode
std::atomic<double> g_fixed_now{0.0};
std::atomic<bool> g_inline{false};
}  // namespace

double render_now() noexcept {
    if (g_step.load(std::memory_order_relaxed) > 0.0)
        return g_fixed_now.load(std::memory_order_relaxed);
    return glfwGetTime();
}

void configure_render_clock_from_env() {
    double step = 0.0;
    if (const char* s = std::getenv("DAUNTLESS_FIXED_CLOCK_STEP")) {
        char* end = nullptr;
        const double v = std::strtod(s, &end);
        if (end != s && v > 0.0) step = v;
    }
    g_fixed_now.store(0.0);
    g_step.store(step);
}

void advance_render_clock() noexcept {
    const double step = g_step.load(std::memory_order_relaxed);
    if (step > 0.0)
        g_fixed_now.store(g_fixed_now.load(std::memory_order_relaxed) + step,
                          std::memory_order_relaxed);
}

bool render_inline() noexcept { return g_inline.load(std::memory_order_relaxed); }

void configure_render_inline_from_env() {
    const char* s = std::getenv("DAUNTLESS_RENDER_INLINE");
    g_inline.store(s != nullptr && s[0] == '1' && s[1] == '\0');
}

}  // namespace renderer
