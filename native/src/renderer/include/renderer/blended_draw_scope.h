// native/src/renderer/include/renderer/blended_draw_scope.h
// GL state for blended draws (spec 2026-11-12-nialphaproperty-transparency
// §6.2, §6.4), shared by the space pass's blended phase, the single-pass
// paths (submit_opaque, submit_opaque_instance) and the bridge pass's set
// shapes. Needs a current GL context.
#pragma once

#include <glad/glad.h>

namespace renderer {

// Construction enables GL_BLEND and turns depth writes off (blended shapes
// never write depth, whatever NiZBufferProperty says; the depth test is left
// alone). Each mesh then sets its own factors (apply_blend_state), so
// destruction puts the caller's factors back -- later passes enable GL_BLEND
// and rely on them -- then GL_BLEND off and depth writes on.
class BlendedDrawScope {
public:
    BlendedDrawScope() {
        glGetIntegerv(GL_BLEND_SRC_RGB, &src_rgb_);
        glGetIntegerv(GL_BLEND_DST_RGB, &dst_rgb_);
        glGetIntegerv(GL_BLEND_SRC_ALPHA, &src_a_);
        glGetIntegerv(GL_BLEND_DST_ALPHA, &dst_a_);
        glEnable(GL_BLEND);
        glDepthMask(GL_FALSE);
    }
    ~BlendedDrawScope() {
        glDisable(GL_BLEND);
        glDepthMask(GL_TRUE);
        glBlendFuncSeparate(static_cast<GLenum>(src_rgb_), static_cast<GLenum>(dst_rgb_),
                            static_cast<GLenum>(src_a_), static_cast<GLenum>(dst_a_));
    }
    BlendedDrawScope(const BlendedDrawScope&) = delete;
    BlendedDrawScope& operator=(const BlendedDrawScope&) = delete;

private:
    GLint src_rgb_ = GL_ONE, dst_rgb_ = GL_ZERO, src_a_ = GL_ONE, dst_a_ = GL_ZERO;
};

}  // namespace renderer
