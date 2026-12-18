// native/src/renderer/include/renderer/gl_context_lock.h
//
// RAII hold of the macOS CGL context lock (CGLLockContext / CGLUnlockContext)
// on a renderer::Window's context (Window::cgl_context()). Apple's rule for a
// context touched from two threads: lock around [NSOpenGLContext update] and
// around drawing and flushing. Main takes none of its own: AppKit's
// -[NSOpenGLContext update], which GLFW's delegate calls, takes the lock
// itself (observed on macOS 26.6). The render side holds this over its draw
// and its GPU-queue drains (docs/reference/engine/render-thread.md, "CGL
// lock"). Always on: there is no switch.
//
// A no-op off Apple and for a null context. The lock is recursive on one
// thread (pinned by native/tests/renderer/gl_context_lock_test.cc), but the
// design never nests it.
#pragma once

namespace renderer {

class GlContextLock {
public:
    /// `cgl_context`: a CGLContextObj, or null (no lock).
    explicit GlContextLock(void* cgl_context) noexcept;
    ~GlContextLock();
    GlContextLock(const GlContextLock&) = delete;
    GlContextLock& operator=(const GlContextLock&) = delete;

private:
    void* ctx_ = nullptr;
};

}  // namespace renderer
