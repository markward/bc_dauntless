// native/src/renderer/gl_context_lock.cc -- see renderer/gl_context_lock.h.
#include "renderer/gl_context_lock.h"

#ifdef __APPLE__
#include <OpenGL/OpenGL.h>
#endif

namespace renderer {

GlContextLock::GlContextLock(void* cgl_context) noexcept : ctx_(cgl_context) {
#ifdef __APPLE__
    if (ctx_ != nullptr) CGLLockContext(static_cast<CGLContextObj>(ctx_));
#endif
}

GlContextLock::~GlContextLock() {
#ifdef __APPLE__
    if (ctx_ != nullptr) CGLUnlockContext(static_cast<CGLContextObj>(ctx_));
#endif
}

}  // namespace renderer
