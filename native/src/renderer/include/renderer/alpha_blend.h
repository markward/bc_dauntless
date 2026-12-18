// native/src/renderer/include/renderer/alpha_blend.h
// NetImmerse (NiAlphaProperty) blend factors mapped to OpenGL blend state.
#pragma once

#include <cstdint>
#include <optional>

#include <assets/material.h>

namespace renderer {

// How a blended draw writes: Premultiplied = the shader outputs
// (colour - glow) * a + glow with alpha a, drawn ONE / ONE_MINUS_SRC_ALPHA;
// Straight = the shader outputs (colour, a) under the mapped factors.
enum class BlendOutput : int { None = 0, Premultiplied = 1, Straight = 2 };

struct BlendState {
    std::uint32_t src;      // GL enum for the colour source factor
    std::uint32_t dst;      // GL enum for the colour destination factor
    BlendOutput   output;   // the value of the shaders' u_blend_output uniform
};

inline bool operator==(const BlendState& a, const BlendState& b) {
    return a.src == b.src && a.dst == b.dst && a.output == b.output;
}

// One NetImmerse factor (0..10) as its GL enum; std::nullopt outside 0..10.
std::optional<std::uint32_t> ni_blend_factor_to_gl(std::uint32_t ni_factor);

// The blend state for a blended material. The pair (6, 7) is Premultiplied
// with {GL_ONE, GL_ONE_MINUS_SRC_ALPHA}; any other valid pair is Straight
// with the mapped factors; an out-of-range factor falls back to the (6, 7)
// state and writes ONE stderr line per distinct (src, dst) pair.
BlendState blend_state_for(const assets::Material& mat);

// Applies `s` with glBlendFuncSeparate(s.src, s.dst, GL_ZERO, GL_ONE):
// destination alpha is never changed.
void apply_blend_state(const BlendState& s);

}  // namespace renderer
