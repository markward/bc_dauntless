#include <assets/texture.h>

#include <utility>

namespace assets {

Texture::Texture(GLuint id, std::uint32_t w, std::uint32_t h, bool mipmaps)
    : names_(std::make_shared<GpuNames>()), width_(w), height_(h), mipmaps_(mipmaps) {
    names_->tex = id;
}

Texture::Texture(std::shared_ptr<GpuNames> names, std::uint32_t w,
                 std::uint32_t h, bool mipmaps) noexcept
    : names_(std::move(names)), width_(w), height_(h), mipmaps_(mipmaps) {}

Texture::Texture(Texture&& o) noexcept
    : names_(std::move(o.names_))
    , width_(std::exchange(o.width_, 0))
    , height_(std::exchange(o.height_, 0))
    , mipmaps_(std::exchange(o.mipmaps_, false)) {}

Texture& Texture::operator=(Texture&& o) noexcept {
    if (this != &o) {
        detail::release_gl_names(std::move(names_));
        names_   = std::move(o.names_);
        width_   = std::exchange(o.width_, 0);
        height_  = std::exchange(o.height_, 0);
        mipmaps_ = std::exchange(o.mipmaps_, false);
    }
    return *this;
}

Texture::~Texture() {
    detail::release_gl_names(std::move(names_));
}

}  // namespace assets
