#include <assets/mesh.h>

#include <utility>

namespace assets {

Mesh::Mesh(GLuint vao, GLuint vbo, GLuint ebo,
           std::uint32_t index_count, int material_index, int node_index)
    : names_(std::make_shared<GpuNames>())
    , index_count_(index_count)
    , material_index_(material_index), node_index_(node_index) {
    names_->vao = vao;
    names_->vbo = vbo;
    names_->ebo = ebo;
}

Mesh::Mesh(std::shared_ptr<GpuNames> names,
           std::uint32_t index_count, int material_index, int node_index) noexcept
    : names_(std::move(names))
    , index_count_(index_count)
    , material_index_(material_index), node_index_(node_index) {}

Mesh::Mesh(Mesh&& o) noexcept
    : names_(std::move(o.names_))
    , index_count_(std::exchange(o.index_count_, 0))
    , material_index_(std::exchange(o.material_index_, -1))
    , node_index_(std::exchange(o.node_index_, -1))
    , shape_name_(std::move(o.shape_name_))
    , source_block_(std::exchange(o.source_block_, -1))
    , added_(std::exchange(o.added_, false))
    , decal_mask_(std::exchange(o.decal_mask_, std::uint16_t{0xFFFF}))
    , cpu_data_(std::move(o.cpu_data_))
    , lod_chain_(std::move(o.lod_chain_)) {}

Mesh& Mesh::operator=(Mesh&& o) noexcept {
    if (this != &o) {
        detail::release_gl_names(std::move(names_));
        names_          = std::move(o.names_);
        index_count_    = std::exchange(o.index_count_, 0);
        material_index_ = std::exchange(o.material_index_, -1);
        node_index_     = std::exchange(o.node_index_, -1);
        shape_name_     = std::move(o.shape_name_);
        source_block_   = std::exchange(o.source_block_, -1);
        added_          = std::exchange(o.added_, false);
        decal_mask_     = std::exchange(o.decal_mask_, std::uint16_t{0xFFFF});
        cpu_data_      = std::move(o.cpu_data_);
        lod_chain_      = std::move(o.lod_chain_);
    }
    return *this;
}

Mesh::~Mesh() {
    detail::release_gl_names(std::move(names_));
}

}  // namespace assets
