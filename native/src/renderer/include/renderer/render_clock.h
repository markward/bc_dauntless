// The render-side clock. Real mode reads glfwGetTime(); with
// DAUNTLESS_FIXED_CLOCK_STEP=<seconds> it is a counter advanced one step per
// published packet, so two runs are pixel-comparable.
#pragma once

namespace renderer {

double render_now() noexcept;
void configure_render_clock_from_env();
void advance_render_clock() noexcept;

// DAUNTLESS_RENDER_INLINE=1: GL stays on the main thread.
bool render_inline() noexcept;
void configure_render_inline_from_env();

}  // namespace renderer
