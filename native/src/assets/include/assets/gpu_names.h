// native/src/assets/include/assets/gpu_names.h
//
// GL names of a Texture or Mesh, and the two hooks that let the host move GL
// work off the calling thread (spec 2026-12-03-render-thread-design §6.4).
//
// Texture and Mesh hold their names in a shared GpuNames, so the address a
// queued upload job writes to is stable however often the owner is moved,
// and a draw that resolves a name at draw time (a decal override, a lip-sync
// face slot) sees the uploaded value. Names are written by the upload job and
// read by draw code, both on the render thread, and by the free job, also on
// the render thread (FIFO behind the upload: GpuQueue::drain). The one read on
// another thread is release_gl_names' "nothing created" check on whichever
// thread drops the last owner; it fences (gpu_names.cc) before reading.
#pragma once

#include <atomic>
#include <functional>
#include <memory>

#include <glad/glad.h>

namespace assets {

struct GpuNames {
    GLuint tex = 0;  // Texture
    GLuint vao = 0;  // Mesh
    GLuint vbo = 0;  // Mesh
    GLuint ebo = 0;  // Mesh
    /// Textures that own these names (Texture::share adds one). The GL
    /// objects are deleted when the last owner lets go; always 1 for a Mesh.
    std::atomic<int> owners{1};
};

/// A texture as a draw resolves it: `ref->tex` at draw time. Null = none.
using TextureRef = std::shared_ptr<const GpuNames>;

using GlWork = std::function<void()>;
using GlWorkHook = std::function<void(GlWork)>;

/// When set, upload_image / upload_mesh return at once with names 0 and hand
/// the GL work to this hook (the host: renderer::gpu_queue().push). Empty
/// (the default: tools, unit tests) = the GL runs in the call, as before.
void set_gl_upload_hook(GlWorkHook hook);
/// When set, Texture / Mesh destructors (and move-assignment over a live
/// object) hand their glDelete* to this hook instead of calling GL (the host:
/// renderer::gpu_queue().defer_free). Empty = delete in the call, as before.
/// Set and cleared only by the host's init() / shutdown().
void set_gl_release_hook(GlWorkHook hook);

namespace detail {
/// Run `work` through the upload hook, or now when none is set.
void submit_gl_upload(GlWork work);
/// Delete `names`' GL objects through the release hook, or now when none is
/// set. Reads the names when the free RUNS, so a free queued before its
/// upload job ran deletes what that job created. No-op for null.
void release_gl_names(std::shared_ptr<GpuNames> names);
}  // namespace detail

}  // namespace assets
