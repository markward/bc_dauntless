#pragma once
#include <atomic>
#include <mutex>
#include <string>
#include <vector>
#include <cstdint>
#include <assets/texture.h>
namespace renderer { class Shader; }

namespace renderer {

/// Composites the BC "View Screen Static" noise over the viewscreen RTT.
/// Owns the (up to 3) noise frames; cycles them by wall time and alpha-blends
/// the current frame at `intensity` so the framebuffer computes
/// out = mix(feed, noise, intensity). Orientation-agnostic (noise is isotropic).
class ViewscreenStaticPass {
public:
    ViewscreenStaticPass() = default;
    ~ViewscreenStaticPass();
    ViewscreenStaticPass(const ViewscreenStaticPass&) = delete;
    ViewscreenStaticPass& operator=(const ViewscreenStaticPass&) = delete;

    /// Noise frames from absolute paths. No GL and no file I/O: the paths
    /// are stored and the frames load at the next render(), on the render
    /// thread (render-thread spec §4). No-op if the path set is unchanged.
    /// Frames that fail to load are skipped.
    void set_textures(const std::vector<std::string>& paths);
    /// Frames loaded, or a set_textures still to load: frame() gates the
    /// draw on it, and render() then loads (and early-outs if none loaded).
    bool has_textures() const {
        return !frames_.empty() || pending_.load(std::memory_order_acquire);
    }
    /// Test seam: noise frames loaded (GL textures made) so far.
    int frame_count() const { return static_cast<int>(frames_.size()); }

    /// Draw the current noise frame over the bound framebuffer, alpha-blended
    /// at `intensity`. Saves/restores blend + depth + cull state.
    void render(Shader& shader, float intensity, double wall_time);

    /// Test-only: register a single 1x1 (v,v,v,1) frame without file I/O.
    void set_solid_noise_for_test(float v);

private:
    void ensure_quad();
    void apply_pending();   // render thread: load the stored paths if new
    std::mutex requested_mutex_;
    std::vector<std::string> requested_paths_;   // guarded by requested_mutex_
    std::atomic<bool> pending_{false};
    std::vector<assets::Texture> frames_;
    std::vector<std::string> loaded_paths_;
    std::uint32_t vao_ = 0;
    std::uint32_t vbo_ = 0;
};

}  // namespace renderer
