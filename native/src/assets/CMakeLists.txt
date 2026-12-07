add_library(assets STATIC
    src/animation_build.cc
    src/animation_load.cc
    src/cache.cc
    src/decal_override.cc
    src/file_bytes.cc
    src/gl_handle.cc
    src/gpu_names.cc
    src/flip_frame.cc
    src/gltf_load.cc
    src/gltf_model_build.cc
    src/hull_source.cc
    src/material_build.cc
    src/mesh_build.cc
    src/normal_gen.cc
    src/mesh_fix.cc
    src/mesh_lifetime.cc
    src/mesh_upload.cc
    src/model_build.cc
    src/model_compose.cc
    src/panel_files.cc
    src/path_resolver.cc
    src/pose_sample.cc
    src/skeleton_build.cc
    src/skin_offsets.cc
    src/skin_weights.cc
    src/smoothing_probe.cc
    src/tessellate.cc
    src/geosphere.cc
    src/texture_decode.cc
    src/texture_lifetime.cc
    src/texture_upload.cc
)
target_include_directories(assets PUBLIC include)
target_compile_features(assets PUBLIC cxx_std_20)
# render_threading: Texture::id() / Mesh::vao() assert the render role.
target_link_libraries(assets PUBLIC nif glm glad stb_image render_threading)
target_link_libraries(assets PRIVATE nlohmann_json::nlohmann_json cgltf)
