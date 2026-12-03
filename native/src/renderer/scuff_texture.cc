// native/src/renderer/scuff_texture.cc
#include "renderer/scuff_texture.h"

#include "renderer/thread_role.h"

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

#include <assets/file_bytes.h>
#include <assets/texture.h>
#include <renderer/asset_path.h>
#include <renderer/frame_timer.h>
#include <renderer/gpu_queue.h>

namespace renderer {
namespace {

// Render side (ensure_* runs on the draw path, the prewarm's job in a drain).
unsigned int    g_id       = 0;
unsigned int    g_override = 0;
bool            g_tried    = false;
assets::Texture g_owner;            // owns g_id
// Bumped by reset_scuff_normal_texture: a prewarm upload queued in an older
// GL session installs nothing.
std::atomic<std::uint64_t> g_session{0};

// The CPU half: read + decode + rebuild Z. Null (logged) when the file is
// absent or undecodable. Any thread.
std::shared_ptr<assets::Image> decode_scuff_map() {
    // TGA, decoded with decode_tga. PNG would also work now through
    // assets::decode_image (decode_tga alone refuses a PNG as "indexed").
    const std::string resolved = project_asset_path("textures/scuff_normal.tga");
    // One block, not istreambuf_iterator: byte-at-a-time this 12.6 MB file
    // cost ~350 ms in Debug (perf-register P-11).
    const auto file = assets::read_binary_file(resolved);
    if (!file) {
        std::fprintf(stderr, "[scuff] no normal map at %s -- collision scuffs draw "
                     "albedo only\n", resolved.c_str());
        return nullptr;
    }
    try {
        auto img = std::make_shared<assets::Image>(assets::decode_tga(*file));
        assets::reconstruct_normal_map_z(*img);
        return img;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[scuff] failed to load '%s': %s\n", resolved.c_str(), e.what());
        return nullptr;
    }
}

// The GL half (render thread).
void install(const assets::Image& img) {
    DAUNTLESS_ASSERT_RENDER();
    try {
        // GL_REPEAT (upload_image's default) is what the per-scuff UV offset
        // relies on; mipmaps are the band limit at range.
        assets::Texture tex = assets::upload_image_now(img, /*generate_mipmaps=*/true);
        g_id    = tex.id();
        g_owner = std::move(tex);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[scuff] failed to upload the normal map: %s\n", e.what());
    }
}

}  // namespace

unsigned int ensure_scuff_normal_texture() {
    if (g_override != 0) return g_override;
    if (g_tried) return g_id;
    g_tried = true;
    if (const auto img = decode_scuff_map()) install(*img);
    return g_id;
}

void prewarm_scuff_normal_texture() {
    // Decode here (the caller: main, at boot); upload on the render thread's
    // next drain (render-thread spec §4). A failed decode still queues the
    // job, so the draw path remembers the failure instead of retrying it.
    const std::uint64_t session = g_session.load();
    std::shared_ptr<assets::Image> img = decode_scuff_map();
    gpu_queue().push([session, img = std::move(img)] {
        if (g_session.load() != session || g_tried) return;
        DAUNTLESS_FRAME_SCOPE("scuff.upload");
        g_tried = true;
        if (img) install(*img);
    });
}

unsigned int scuff_normal_texture_id() { return g_id; }

void reset_scuff_normal_texture() {
    ++g_session;
    g_owner = assets::Texture{};
    g_id    = 0;
    g_tried = false;
}

void set_scuff_normal_texture_override(unsigned int id) { g_override = id; }

}  // namespace renderer
