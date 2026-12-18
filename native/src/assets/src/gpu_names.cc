// native/src/assets/src/gpu_names.cc -- see assets/gpu_names.h.
#include <assets/gpu_names.h>

#include <atomic>
#include <utility>

namespace assets {

namespace {

// Set and cleared only by the host's init() / shutdown(), on main, while no
// other thread runs asset code; read wherever a Texture / Mesh is made or dies.
GlWorkHook& upload_hook() {
    static GlWorkHook hook;
    return hook;
}

GlWorkHook& release_hook() {
    static GlWorkHook hook;
    return hook;
}

void delete_names(GpuNames& n) {
    if (n.tex) glDeleteTextures(1, &n.tex);
    if (n.vao) glDeleteVertexArrays(1, &n.vao);
    if (n.vbo) glDeleteBuffers(1, &n.vbo);
    if (n.ebo) glDeleteBuffers(1, &n.ebo);
    n.tex = n.vao = n.vbo = n.ebo = 0;
}

bool all_zero(const GpuNames& n) {
    return n.tex == 0 && n.vao == 0 && n.vbo == 0 && n.ebo == 0;
}

}  // namespace

void set_gl_upload_hook(GlWorkHook hook) { upload_hook() = std::move(hook); }
void set_gl_release_hook(GlWorkHook hook) { release_hook() = std::move(hook); }

namespace detail {

void submit_gl_upload(GlWork work) {
    if (const auto& hook = upload_hook()) {
        hook(std::move(work));
    } else {
        work();
    }
}

void release_gl_names(std::shared_ptr<GpuNames> names) {
    if (!names) return;
    // Another Texture owns these names too (Texture::share): it deletes them.
    if (names->owners.fetch_sub(1, std::memory_order_acq_rel) > 1) return;
    // Sole owner with nothing created: no upload job is pending on these
    // names (it would hold a reference), so there is nothing to free. The
    // job that wrote the names ran on the render thread and dropped its
    // reference there (a release-ordered decrement); use_count()'s relaxed
    // load does not synchronise with it, so the acquire fence makes the
    // job's writes visible before all_zero reads them. Without it main could
    // read the names as still 0 and leak the job's GL objects.
    if (names.use_count() == 1) {
        std::atomic_thread_fence(std::memory_order_acquire);
        if (all_zero(*names)) return;
    }
    if (const auto& hook = release_hook()) {
        hook([n = std::move(names)] { delete_names(*n); });
    } else {
        delete_names(*names);
    }
}

}  // namespace detail

}  // namespace assets
