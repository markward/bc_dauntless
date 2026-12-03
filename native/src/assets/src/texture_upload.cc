#include <assets/texture.h>

#include "gl_handle.h"

#include <cstdio>
#include <memory>
#include <string>
#include <utility>

namespace assets {

namespace {

GLenum gl_format_internal(Image::Format f) {
    switch (f) {
        case Image::Format::RGBA8: return GL_RGBA8;
        case Image::Format::RGB8:  return GL_RGB8;
        case Image::Format::R8:    return GL_R8;
    }
    return GL_RGBA8;
}

GLenum gl_format(Image::Format f) {
    switch (f) {
        case Image::Format::RGBA8: return GL_RGBA;
        case Image::Format::RGB8:  return GL_RGB;
        case Image::Format::R8:    return GL_RED;
    }
    return GL_RGBA;
}

/// Drains the GL error queue; throws GlUploadError if any error was set.
void check_gl(const char* op) {
    GLenum err = glGetError();
    if (err == GL_NO_ERROR) return;
    while (glGetError() != GL_NO_ERROR) {}  // drain remainder
    char buf[8];
    std::snprintf(buf, sizeof(buf), "%X", err);
    throw GlUploadError(
        std::string("GL error during ") + op + ": 0x" + buf, err);
}

bool wants_mipmaps(const Image& image, bool generate_mipmaps) {
    return generate_mipmaps && image.width > 4 && image.height > 4;
}

/// The GL half of an upload: a new texture name holding `image`. Throws
/// GlUploadError (the name freed) when GL reports an error.
GLuint create_texture_gl(const Image& image, bool mipmaps) {
    detail::TextureHandle handle;
    GLuint id = 0;
    glGenTextures(1, &id);
    handle = detail::TextureHandle(id);
    glBindTexture(GL_TEXTURE_2D, id);

    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    glTexImage2D(
        GL_TEXTURE_2D, /*level=*/0,
        gl_format_internal(image.format),
        static_cast<GLsizei>(image.width),
        static_cast<GLsizei>(image.height),
        /*border=*/0,
        gl_format(image.format),
        GL_UNSIGNED_BYTE,
        image.pixels.data());

    if (mipmaps) {
        glGenerateMipmap(GL_TEXTURE_2D);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR);
    } else {
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    }
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT);

    // A one-channel image is a grayscale MASK (an 8-bit TGA spec/glow map,
    // which is how mod authors commonly export them), but a bare GL_R8
    // texture samples as (v, 0, 0, 1): green and blue read as zero, so any
    // shader that multiplies by `.rgb` keeps only the red component. That is
    // what tinted every CGSovereign specular highlight red in every system.
    // Replicate R into G and B so the sampler sees neutral grey (v, v, v, 1).
    // Sampling-time only; the texel storage is still one byte.
    if (image.format == Image::Format::R8) {
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_G, GL_RED);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_B, GL_RED);
    }
    glBindTexture(GL_TEXTURE_2D, 0);

    check_gl("upload_image");
    return handle.release();
}

}  // namespace

Texture upload_image_now(const Image& image, bool generate_mipmaps) {
    const bool mipmaps = wants_mipmaps(image, generate_mipmaps);
    return Texture(create_texture_gl(image, mipmaps), image.width, image.height, mipmaps);
}

Texture upload_image(const Image& image, bool generate_mipmaps) {
    const bool mipmaps = wants_mipmaps(image, generate_mipmaps);
    auto names = std::make_shared<GpuNames>();
    // The job owns a copy of the pixels: the caller's Image is usually a
    // decode temporary. Names are written only by the job, read by draws.
    detail::submit_gl_upload([names, image, mipmaps] {
        names->tex = create_texture_gl(image, mipmaps);
    });
    return Texture(std::move(names), image.width, image.height, mipmaps);
}

void set_texture_max_level(const Texture& tex, int max_level) {
    if (tex.id() == 0) return;
    glBindTexture(GL_TEXTURE_2D, tex.id());
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAX_LEVEL, max_level);
    glBindTexture(GL_TEXTURE_2D, 0);
}

}  // namespace assets
