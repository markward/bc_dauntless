// native/src/assets/include/assets/texture.h
#pragma once

#include <cstdint>
#include <filesystem>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

#include <glad/glad.h>

#include <assets/gpu_names.h>
#include <renderer/thread_role.h>

namespace assets {

struct Image {
    enum class Format { RGBA8, RGB8, R8 };
    std::uint32_t width = 0;
    std::uint32_t height = 0;
    Format format = Format::RGBA8;
    std::vector<std::uint8_t> pixels;
};

/// A GL texture and its CPU-side description. The GL name lives in a shared
/// GpuNames (gpu_names.h): a deferred upload (upload_image with the upload
/// hook set) returns the Texture at once with id() 0, and the queued job
/// fills the name in before the next draw. width/height/has_mipmaps are
/// known at once and readable on any thread.
class Texture {
public:
    Texture() = default;
    /// Adopt an existing GL name (0 = none; GL-free tests use 0).
    Texture(GLuint id, std::uint32_t w, std::uint32_t h, bool mipmaps);
    /// Adopt shared names an upload job will fill.
    Texture(std::shared_ptr<GpuNames> names, std::uint32_t w, std::uint32_t h,
            bool mipmaps) noexcept;
    Texture(Texture&&) noexcept;
    Texture& operator=(Texture&&) noexcept;
    Texture(const Texture&) = delete;
    Texture& operator=(const Texture&) = delete;
    ~Texture();

    /// A second owner of the same GL texture (a reloaded model keeping the
    /// texture of a file that no longer decodes): the GL object is deleted
    /// when the last owner dies. Safe while another thread draws this one.
    Texture share() const;

    /// The GL name: draw code only (render thread). 0 until the upload ran.
    GLuint id() const noexcept {
        DAUNTLESS_ASSERT_RENDER();
        return names_ ? names_->tex : 0;
    }
    /// The names for a draw to resolve later (a decal override's mask).
    /// Null for a default-constructed or moved-from texture.
    TextureRef gpu_names() const noexcept { return names_; }
    std::uint32_t width() const noexcept { return width_; }
    std::uint32_t height() const noexcept { return height_; }
    bool has_mipmaps() const noexcept { return mipmaps_; }

private:
    std::shared_ptr<GpuNames> names_;
    std::uint32_t width_ = 0;
    std::uint32_t height_ = 0;
    bool mipmaps_ = false;
};

class TextureDecodeError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class UnsupportedTga : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

/// Thrown when a GL upload (glTexImage2D / glBufferData / etc.) leaves
/// glGetError() in a non-NO_ERROR state. Carries the raw GLenum from the
/// last error fetch.
class GlUploadError : public std::runtime_error {
public:
    GlUploadError(std::string what, GLenum gl_error)
        : std::runtime_error(std::move(what)), gl_error_(gl_error) {}
    GLenum gl_error() const noexcept { return gl_error_; }
private:
    GLenum gl_error_;
};

// Public utilities; the renderer can use these for its own internal assets
// (lens-dirt textures, color-grading LUTs) without going through AssetCache.
Image decode_tga(std::span<const std::uint8_t> bytes);
/// Decode a PNG (recognised by its 8-byte signature) or, failing that, a TGA
/// exactly as decode_tga does. PNG is the authoring format for project-owned
/// images such as hull-name decal masks; BC content stays on decode_tga.
Image decode_image(std::span<const std::uint8_t> bytes);
/// The asset uploader (model builds, officer faces, decal masks). With the
/// upload hook set (the host) it returns at once with id() 0 and queues the
/// GL work, copying the pixels; without one it uploads in the call. Throws
/// GlUploadError only when it uploads in the call; a queued upload that fails
/// is logged by the queue and leaves id() 0.
Texture upload_image(const Image& image, bool generate_mipmaps = true);
/// Upload in the call, whatever the hook: for a render pass's own textures,
/// loaded on the thread that draws them (spec §6.4: lazy loads during drawing
/// stay render-thread-local) and read back (id(), set_texture_max_level) at
/// once. Same GL state as upload_image.
Texture upload_image_now(const Image& image, bool generate_mipmaps = true);

/// Rewrite a tangent-space normal map's blue channel as z = sqrt(1 - x^2 - y^2)
/// from its red/green, in place. For a correctly encoded unit-length map this
/// is the authored z to within quantisation; for a map whose blue was exported
/// in unsigned 0..1 range (CGSovereign's top_normal.tga: 100% of its tilted
/// texels are unit length under z = B/255, 30% under the standard B/127.5-1)
/// it is the ONLY correct z -- read the standard way those texels come out
/// past 90 degrees, the shader's max(z, 0) pins them horizontal, and a
/// horizontal normal is immune to the strength multiplier. Recomputing every
/// texel needs no per-map heuristic. x^2 + y^2 > 1 clamps to z = 0. R8 images
/// have no x/y and are left untouched.
void reconstruct_normal_map_z(Image& image);

/// Set GL_TEXTURE_MAX_LEVEL on an already-uploaded texture. 1000 is GL's
/// default (the full chain). Applied after upload rather than during it because
/// the sensible clamp depends on how a texture is USED — the same sheet can be
/// bound at different atlas grids — and because upload_image's signature is
/// load-bearing: model_build.cc binds its address through a TextureUploaderFn
/// typedef. No-op on an empty texture.
///
/// Leaves GL_TEXTURE_2D UNBOUND — call it before you bind for drawing, never
/// after, or your draws sample an unbound sampler2D and paint solid black.
void set_texture_max_level(const Texture& tex, int max_level);

}  // namespace assets

namespace nif { struct NiRawImageData; }

namespace assets {
Image decode_raw_image(const nif::NiRawImageData& raw);

/// True when `bytes` start with the NetImmerse header line. Some BC-era mod
/// tools saved a texture as a NIF whose only block is an NiRawImageData (the
/// LB Sovereign mod's SOVn_glow.nif), and a model's NiImage names that file
/// as its external texture, so an external texture is not always a TGA.
bool is_nif_bytes(std::span<const std::uint8_t> bytes);

/// Decode a texture saved as a NIF: parse the file and decode its first
/// NiRawImageData via decode_raw_image. Throws TextureDecodeError when the
/// NIF holds no NiRawImageData, and nif::ParseError when it does not parse.
Image decode_nif_image_file(const std::filesystem::path& path);
}
