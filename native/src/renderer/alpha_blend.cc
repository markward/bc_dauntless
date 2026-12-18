// native/src/renderer/alpha_blend.cc
#include "renderer/alpha_blend.h"

#include <cstdio>
#include <set>
#include <utility>

#include <glad/glad.h>

namespace renderer {

std::optional<std::uint32_t> ni_blend_factor_to_gl(std::uint32_t f) {
    static const std::uint32_t kTable[11] = {
        GL_ONE, GL_ZERO, GL_SRC_COLOR, GL_ONE_MINUS_SRC_COLOR, GL_DST_COLOR,
        GL_ONE_MINUS_DST_COLOR, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA,
        GL_DST_ALPHA, GL_ONE_MINUS_DST_ALPHA, GL_SRC_ALPHA_SATURATE};
    if (f > 10) return std::nullopt;
    return kTable[f];
}

BlendState blend_state_for(const assets::Material& mat) {
    const BlendState standard{GL_ONE, GL_ONE_MINUS_SRC_ALPHA,
                              BlendOutput::Premultiplied};
    const auto s = ni_blend_factor_to_gl(mat.blend_src_factor);
    const auto d = ni_blend_factor_to_gl(mat.blend_dst_factor);
    if (!s || !d) {
        static std::set<std::pair<std::uint32_t, std::uint32_t>> warned;
        if (warned.insert({mat.blend_src_factor, mat.blend_dst_factor}).second) {
            std::fprintf(stderr,
                         "[alpha-blend] unknown NetImmerse blend factor "
                         "(src %u, dst %u); using SRC_ALPHA / "
                         "ONE_MINUS_SRC_ALPHA\n",
                         mat.blend_src_factor, mat.blend_dst_factor);
        }
        return standard;
    }
    if (mat.blend_src_factor == 6 && mat.blend_dst_factor == 7) return standard;
    return BlendState{*s, *d, BlendOutput::Straight};
}

void apply_blend_state(const BlendState& s) {
    glBlendFuncSeparate(s.src, s.dst, GL_ZERO, GL_ONE);
}

}  // namespace renderer
