#include "mesh_upload.h"

#include <assets/texture.h>  // for GlUploadError

#include "gl_handle.h"

#include <cstddef>
#include <cstdio>
#include <memory>
#include <string>
#include <utility>

namespace assets {

namespace {

void check_gl(const char* op) {
    GLenum err = glGetError();
    if (err == GL_NO_ERROR) return;
    while (glGetError() != GL_NO_ERROR) {}
    char buf[8];
    std::snprintf(buf, sizeof(buf), "%X", err);
    throw GlUploadError(
        std::string("GL error during ") + op + ": 0x" + buf, err);
}

/// The GL half of an upload: fills `out` with a new VAO/VBO/EBO holding
/// `cpu`. Throws GlUploadError (the names freed, `out` untouched) when GL
/// reports an error.
void create_mesh_gl(const MeshCpu& cpu, GpuNames& out) {
    GLuint vao = 0, vbo = 0, ebo = 0;
    glGenVertexArrays(1, &vao);
    glGenBuffers(1, &vbo);
    glGenBuffers(1, &ebo);
    detail::VertexArrayHandle vao_h(vao);
    detail::BufferHandle      vbo_h(vbo);
    detail::BufferHandle      ebo_h(ebo);

    glBindVertexArray(vao);

    glBindBuffer(GL_ARRAY_BUFFER, vbo);
    glBufferData(
        GL_ARRAY_BUFFER,
        static_cast<GLsizeiptr>(cpu.vertices.size() * sizeof(MeshCpu::Vertex)),
        cpu.vertices.data(), GL_STATIC_DRAW);

    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, ebo);
    glBufferData(
        GL_ELEMENT_ARRAY_BUFFER,
        static_cast<GLsizeiptr>(cpu.indices.size() * sizeof(std::uint32_t)),
        cpu.indices.data(), GL_STATIC_DRAW);

    using V = MeshCpu::Vertex;
    const GLsizei stride = sizeof(V);

    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, stride,
                          reinterpret_cast<void*>(offsetof(V, position)));
    glEnableVertexAttribArray(1);
    glVertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, stride,
                          reinterpret_cast<void*>(offsetof(V, normal)));
    glEnableVertexAttribArray(2);
    glVertexAttribPointer(2, 2, GL_FLOAT, GL_FALSE, stride,
                          reinterpret_cast<void*>(offsetof(V, uv)));
    glEnableVertexAttribArray(3);
    glVertexAttribPointer(3, 4, GL_UNSIGNED_BYTE, GL_TRUE, stride,
                          reinterpret_cast<void*>(offsetof(V, color)));
    glEnableVertexAttribArray(4);
    glVertexAttribIPointer(4, 4, GL_UNSIGNED_BYTE, stride,
                           reinterpret_cast<void*>(offsetof(V, bone_indices)));
    glEnableVertexAttribArray(5);
    glVertexAttribPointer(5, 4, GL_UNSIGNED_BYTE, GL_TRUE, stride,
                          reinterpret_cast<void*>(offsetof(V, bone_weights)));
    glEnableVertexAttribArray(6);
    glVertexAttribPointer(6, 2, GL_FLOAT, GL_FALSE, stride,
                          reinterpret_cast<void*>(offsetof(V, uv1)));

    glBindVertexArray(0);
    glBindBuffer(GL_ARRAY_BUFFER, 0);
    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, 0);

    check_gl("upload_mesh");
    out.vao = vao_h.release();
    out.vbo = vbo_h.release();
    out.ebo = ebo_h.release();
}

}  // namespace

Mesh upload_mesh_now(const MeshCpu& cpu) {
    auto names = std::make_shared<GpuNames>();
    create_mesh_gl(cpu, *names);
    return Mesh(std::move(names), static_cast<std::uint32_t>(cpu.indices.size()),
                cpu.material_index, cpu.node_index);
}

Mesh upload_mesh(const MeshCpu& cpu) {
    return upload_mesh(MeshCpu(cpu));
}

Mesh upload_mesh(MeshCpu&& cpu) {
    auto names = std::make_shared<GpuNames>();
    const auto index_count = static_cast<std::uint32_t>(cpu.indices.size());
    const int material_index = cpu.material_index;
    const int node_index = cpu.node_index;
    // The job owns the vertices (moved in here; the const& overload copies).
    detail::submit_gl_upload([names, data = std::move(cpu)] {
        create_mesh_gl(data, *names);
    });
    return Mesh(std::move(names), index_count, material_index, node_index);
}

}  // namespace assets
