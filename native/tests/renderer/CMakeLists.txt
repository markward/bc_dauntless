add_executable(renderer_tests
    window_test.cc
    gl_caps_test.cc
    shader_test.cc
    pipeline_test.cc
    frame_test.cc
    alpha_blend_test.cc
    alpha_blend_render_test.cc
    frame_timer_test.cc
    plating_damage_test.cc
    part_severance_check_test.cc
    structure_parts_cache_test.cc
    plating_render_test.cc
    hull_interior_test.cc
    hull_fill_cache_test.cc
    geosphere_draw_test.cc
    atmosphere_pass_test.cc
    atmosphere_surface_test.cc
    decal_render_test.cc
    render_origin_precision_test.cc
    render_origin_math_test.cc
    render_clock_test.cc
    gpu_queue_test.cc
    gl_context_lock_test.cc
    render_call_test.cc
    scuff_texture_test.cc
    test_cone_light_frame.cc
    explosion_light_frame_test.cc
    skinned_program_test.cc
    skinned_render_test.cc
    hit_vfx_pass_test.cc
    lighting_test.cc
    dof_test.cc
    dof_pass_test.cc
    backdrop_pass_test.cc
    sun_pass_test.cc
    dust_pass_test.cc
    far_math_test.cc
    far_field_test.cc
    rock_near_test.cc
    rock_speck_test.cc
    rock_puff_gl_test.cc
    minor_field_test.cc
    minor_field_bench_test.cc
    rock_near_bench_test.cc
    rock_perf_equivalence_test.cc
    glm_exact_test.cc
    minor_pass_test.cc
    far_dither_test.cc
    far_pass_test.cc
    impostor_blend_gl_test.cc
    nebula_atmosphere_test.cc
    atmosphere_math_test.cc
    planet_detail_noise_test.cc
    planet_clipmap_schedule_test.cc
    planet_clipmap_atlas_test.cc
    planet_surface_draw_test.cc
    planet_detail_pass_test.cc
    planet_detail_bench_test.cc
    system_nebula_pass_test.cc
    nebula_noise_test.cc
    system_nebula_cache_test.cc
    motion_blur_shutter_test.cc
    motion_blur_skip_test.cc
    letterbox_pass_test.cc
    aabb_test.cc
    hull_cull_test.cc
    shadow_focus_test.cc
    model_parts_test.cc
    bone_palette_test.cc
    pose_sampler_test.cc
    node_anim_test.cc
    bridge_node_anim_store_test.cc
    animation_update_test.cc
    channel_binder_test.cc
    channel_binder_assets_test.cc
    glow_region_test.cc
    glow_impulse_test.cc
    ray_trace_test.cc
    shield_state_test.cc
    warp_in_flash_shape_test.cc
    warp_in_flash_pass_test.cc
    skin_shield_test.cc
    lens_flare_pass_test.cc
    bridge_pass_test.cc
    bridge_panels_test.cc
    bridge_probe_signature_test.cc
    bridge_probe_schedule_test.cc
    bridge_lighting_test.cc
    bridge_pbr_test.cc
    bridge_light_cull_test.cc
    bridge_ao_test.cc
    bridge_sky_shadow_test.cc
    bridge_highlight_test.cc
    bridge_pbr_frame_test.cc
    bridge_blend_test.cc
    bridge_probe_test.cc
    bridge_probe_array_test.cc
    bridge_probe_content_test.cc
    skinned_bridge_test.cc
    head_weld_seam_test.cc
    head_center_test.cc
    officer_jaw_test.cc
    hit_sway_test.cc
    hdr_msaa_target_test.cc
    hdr_msaa_resolve_test.cc
    hdr_target_test.cc
    hdr_format_test.cc
    cubemap_target_test.cc
    resolve_pass_test.cc
    filmic_pass_test.cc
    motion_blur_pass_test.cc
    bloom_pass_test.cc
    nonfinite_probe_test.cc
    rim_fresnel_test.cc
    smaa_pass_test.cc
    particle_math_test.cc
    particle_pass_test.cc
    asset_path_test.cc
    model_textures_test.cc
    opaque_degenerate_normal_test.cc
    cloak_pass_test.cc
    breach_venting_test.cc
    breach_debris_test.cc
    comm_pass_test.cc
    viewscreen_brightness_test.cc
    viewscreen_static_pass_test.cc
    viewscreen_bars_pass_test.cc
    viewscreen_rtt_size_test.cc
    light_matrix_test.cc
    shadow_map_target_test.cc
    torpedo_anim_test.cc
    torpedo_pass_test.cc
    torpedo_sprites_test.cc
    dynamic_lights_test.cc
    running_light_test.cc
    debug_volume_pass_test.cc
    starmap_pass_test.cc
    text_input_test.cc
    key_gate_test.cc
    ${CMAKE_SOURCE_DIR}/native/tests/support/content_root_test.cc
)

target_link_libraries(renderer_tests
    PRIVATE
        renderer
        GTest::gtest_main
)
# gl_context_lock_test.cc calls CGLLockContext directly (the recursion probe).
if(APPLE)
    target_link_libraries(renderer_tests PRIVATE "-framework OpenGL")
endif()

# Tests that read project files off disk (the mesh fixes, the undamaged-hull
# reference in data/, shader sources) need the project root to find them from
# wherever the test binary runs.
target_compile_definitions(renderer_tests PRIVATE
    OPEN_STBC_PROJECT_ROOT="${CMAKE_SOURCE_DIR}"
    # Bridge Lottie panel tests copy these beside a temp still.
    LOTTIE_FIXTURES="${CMAKE_SOURCE_DIR}/native/tests/lottie/fixtures")

# Force-load the nif static library so block parsers self-register via
# static initializers (matches the pattern used by nif_tests / assets_tests).
if(APPLE)
    target_link_options(renderer_tests PRIVATE
        "LINKER:-force_load,$<TARGET_FILE:nif>")
elseif(UNIX)
    target_link_options(renderer_tests PRIVATE
        "LINKER:--whole-archive"
        "$<TARGET_FILE:nif>"
        "LINKER:--no-whole-archive")
elseif(MSVC)
    target_link_options(renderer_tests PRIVATE
        "/WHOLEARCHIVE:$<TARGET_FILE:nif>")
endif()

target_include_directories(renderer_tests PRIVATE
    ${CMAKE_SOURCE_DIR}/native/tests/assets/gpu  # reuse gl_fixture for offscreen contexts
    ${CMAKE_SOURCE_DIR}/native/src/assets/src    # model_build.h (model_parts_test.cc)
    ${CMAKE_SOURCE_DIR}/native/tests             # support/content_root.h
    ${CMAKE_BINARY_DIR}/native/src/renderer      # embedded_*_{vs,fs}.h (shader source guards)
)

gtest_discover_tests(renderer_tests
    PROPERTIES
        ENVIRONMENT "GALLIUM_DRIVER=llvmpipe"
)
