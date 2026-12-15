// native/src/assets/include/assets/mesh.h
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <glm/glm.hpp>
#include <glad/glad.h>

#include <assets/gpu_names.h>
#include <renderer/thread_role.h>

namespace assets {

struct MeshCpu {
    struct Vertex {
        glm::vec3   position{};
        glm::vec3   normal{};
        glm::vec2   uv{};
        glm::u8vec4 color{255, 255, 255, 255};
        glm::u8vec4 bone_indices{0, 0, 0, 0};
        glm::u8vec4 bone_weights{0, 0, 0, 0};
        /// Optional second UV channel. Populated for shapes whose
        /// material binds a Dark-slot lightmap texture at uv_set=1 (BC
        /// bridge floors, doors, wall insets). Zero for everything else;
        /// shaders that don't sample uv1 ignore it.
        glm::vec2   uv1{};
    };

    std::vector<Vertex> vertices;
    std::vector<std::uint32_t> indices;
    std::vector<std::vector<glm::vec2>> extra_uvs;
    int material_index = -1;
    int node_index = -1;
};

/// A GL vertex array + buffers and the mesh's CPU-side description. The GL
/// names live in a shared GpuNames (gpu_names.h), like Texture's: a deferred
/// upload_mesh returns at once with vao() 0 and the queued job fills them.
class Mesh {
public:
    Mesh() = default;
    /// Adopt existing GL names (0s = none; GL-free tests use 0s).
    Mesh(GLuint vao, GLuint vbo, GLuint ebo,
         std::uint32_t index_count, int material_index, int node_index);
    /// Adopt shared names an upload job will fill.
    Mesh(std::shared_ptr<GpuNames> names,
         std::uint32_t index_count, int material_index, int node_index) noexcept;
    Mesh(Mesh&&) noexcept;
    Mesh& operator=(Mesh&&) noexcept;
    Mesh(const Mesh&) = delete;
    Mesh& operator=(const Mesh&) = delete;
    ~Mesh();

    /// GL names: draw code only (render thread). 0 until the upload ran.
    GLuint vao() const noexcept { DAUNTLESS_ASSERT_RENDER(); return names_ ? names_->vao : 0; }
    GLuint vbo() const noexcept { DAUNTLESS_ASSERT_RENDER(); return names_ ? names_->vbo : 0; }
    GLuint ebo() const noexcept { DAUNTLESS_ASSERT_RENDER(); return names_ ? names_->ebo : 0; }
    std::uint32_t index_count() const noexcept { return index_count_; }
    int material_index() const noexcept { return material_index_; }
    int node_index() const noexcept { return node_index_; }

    /// Source NiTriShape name (`av.obj.name`) this mesh was built from, set
    /// by build_model; empty for meshes built any other way (upload_mesh
    /// callers, composed officer heads). Hull decals restrict themselves to a
    /// shape by this name -- see Model::decals.
    const std::string& shape_name() const noexcept { return shape_name_; }
    void set_shape_name(std::string name) { shape_name_ = std::move(name); }

    /// NIF block index of the source NiTriShape, set by build_model; -1 for
    /// meshes built any other way. With shape_name() and the NIF's content
    /// hash (Model::content_hash) it is a shape's identity across launches --
    /// spec 2026-10-08-bridge-emitters §4.
    int source_block() const noexcept { return source_block_; }
    void set_source_block(int block) noexcept { source_block_ = block; }

    /// True for a mesh built from a shape a mesh fix added to the NIF
    /// (nif::File::added_shape_blocks). Such a shape takes only its own texture.
    bool added() const noexcept { return added_; }
    void set_added(bool a) noexcept { added_ = a; }

    /// Per-mesh hull-decal enable mask: bit i => Model::decals[i] may paint
    /// this mesh. Defaults to all sixteen bits (kMaxDecals); build_model
    /// clears bit i on every mesh whose shape_name() differs from decal i's
    /// `shape` (when that decal names one). The renderer ANDs it with the
    /// decals whose mask slot is bound.
    std::uint16_t decal_mask() const noexcept { return decal_mask_; }
    void set_decal_mask(std::uint16_t mask) noexcept { decal_mask_ = mask; }

    const std::optional<MeshCpu>& cpu_data() const noexcept { return cpu_data_; }
    void set_cpu_data(MeshCpu data) { cpu_data_ = std::move(data); }

    // Reserved for future LOD chains; empty in v1.
    const std::vector<Mesh>& lod_chain() const noexcept { return lod_chain_; }

private:
    std::shared_ptr<GpuNames> names_;
    std::uint32_t index_count_ = 0;
    int material_index_ = -1;
    int node_index_ = -1;
    std::string shape_name_;
    int source_block_ = -1;
    bool added_ = false;
    std::uint16_t decal_mask_ = 0xFFFF;
    std::optional<MeshCpu> cpu_data_;
    std::vector<Mesh> lod_chain_;
};

/// Upload a CPU-side mesh to a GL VAO/VBO/EBO triple: the asset uploader
/// (model builds, officer grafts, geosphere LODs). With the upload hook set
/// (the host) it returns at once with vao() 0 and queues the GL work with a
/// copy of the vertices (the rvalue overload moves them in); without one it
/// uploads in the call.
Mesh upload_mesh(const MeshCpu& cpu);
Mesh upload_mesh(MeshCpu&& cpu);
/// Upload in the call, whatever the hook: for a render pass's own meshes
/// (backdrop spheres, shield bubbles), built on the thread that draws them.
Mesh upload_mesh_now(const MeshCpu& cpu);

}  // namespace assets
