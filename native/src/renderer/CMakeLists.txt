# Embed shader sources as string literals. Each shader gets a generated header
# with a constexpr string, chunked to stay under MSVC's per-literal size cap. This keeps shader text in *.vert /
# *.frag (so editors highlight them) without runtime file I/O.

function(embed_shader OUT_VAR INPUT_PATH SYMBOL_NAME)
    file(READ "${INPUT_PATH}" SRC)
    # The read happens at CONFIGURE time, so without this a shader edit does not
    # regenerate the header -- the build stays green and silently ships the old
    # shader until someone re-runs cmake for an unrelated reason.
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
                 "${CMAKE_CURRENT_SOURCE_DIR}/${INPUT_PATH}")
    set(GENERATED "${CMAKE_CURRENT_BINARY_DIR}/embedded_${SYMBOL_NAME}.h")
    # MSVC caps a single string literal at 16380 bytes (error C2026) and applies
    # that limit per literal, *before* adjacent literals are concatenated -- so
    # emit the source as a run of chunked raw literals rather than one big one.
    # opaque.frag is already 41 KB and clang/gcc have no such limit, so without
    # this the Windows build fails outright. The concatenated result is
    # byte-identical on every compiler.
    string(LENGTH "${SRC}" SRC_LEN)
    set(SRC_LITERAL "")
    set(CHUNK_POS 0)
    while(CHUNK_POS LESS SRC_LEN)
        math(EXPR CHUNK_REMAINING "${SRC_LEN} - ${CHUNK_POS}")
        if(CHUNK_REMAINING GREATER 8000)
            set(CHUNK_LEN 8000)
        else()
            set(CHUNK_LEN ${CHUNK_REMAINING})
        endif()
        string(SUBSTRING "${SRC}" ${CHUNK_POS} ${CHUNK_LEN} CHUNK)
        string(APPEND SRC_LITERAL "R\"GLSL(${CHUNK})GLSL\"\n")
        math(EXPR CHUNK_POS "${CHUNK_POS} + ${CHUNK_LEN}")
    endwhile()
    if(SRC_LEN EQUAL 0)
        set(SRC_LITERAL "\"\"")
    endif()
    # Stage, then copy only on a real change. file(WRITE) rewrites
    # unconditionally and so bumps the header's mtime on every configure,
    # which rebuilds every translation unit that includes it -- and a
    # reconfigure is triggered by editing any CMakeLists in the project.
    # configure_file(COPYONLY) leaves the output untouched when the bytes
    # match, so an unrelated reconfigure costs nothing.
    file(WRITE "${GENERATED}.staged"
"// Generated. Do not edit.\n#pragma once\nnamespace renderer::shader_src {\nconstexpr const char* ${SYMBOL_NAME} =\n${SRC_LITERAL};\n}\n")
    configure_file("${GENERATED}.staged" "${GENERATED}" COPYONLY)
    set(${OUT_VAR} "${GENERATED}" PARENT_SCOPE)
endfunction()

embed_shader(SHADER_OPAQUE_VS shaders/opaque.vert opaque_vs)
embed_shader(SHADER_OPAQUE_FS shaders/opaque.frag opaque_fs)
embed_shader(SHADER_SKINNED_VS shaders/skinned.vert skinned_vs)
embed_shader(SHADER_MINOR_VS shaders/minor.vert minor_vs)
embed_shader(SHADER_IMPOSTOR_VS shaders/impostor.vert impostor_vs)
embed_shader(SHADER_SPECK_VS shaders/speck.vert speck_vs)
embed_shader(SHADER_SPECK_FS shaders/speck.frag speck_fs)
embed_shader(SHADER_ROCK_SPECK_VS shaders/rock_speck.vert rock_speck_vs)
embed_shader(SHADER_ROCK_SPECK_FS shaders/rock_speck.frag rock_speck_fs)
embed_shader(SHADER_ROCK_PUFF_VS shaders/rock_puff.vert rock_puff_vs)
embed_shader(SHADER_ROCK_PUFF_FS shaders/rock_puff.frag rock_puff_fs)
embed_shader(SHADER_ROCK_PUFF_HASH_VS shaders/rock_puff_hash.vert rock_puff_hash_vs)
embed_shader(SHADER_ROCK_PUFF_HASH_FS shaders/rock_puff_hash.frag rock_puff_hash_fs)
embed_shader(SHADER_BACKDROP_VS shaders/backdrop.vert backdrop_vs)
embed_shader(SHADER_BACKDROP_FS shaders/backdrop.frag backdrop_fs)
embed_shader(SHADER_SUN_VS shaders/sun.vert sun_vs)
embed_shader(SHADER_SUN_FS shaders/sun.frag sun_fs)
embed_shader(SHADER_SUN_FLARE_VS shaders/sun_flare.vert sun_flare_vs)
embed_shader(SHADER_SUN_FLARE_FS shaders/sun_flare.frag sun_flare_fs)
embed_shader(SHADER_ATMOSPHERE_VS shaders/atmosphere.vert atmosphere_vs)
embed_shader(SHADER_ATMOSPHERE_FS shaders/atmosphere.frag atmosphere_fs)
embed_shader(SHADER_PLANET_BAKE_FS shaders/planet_bake.frag planet_bake_fs)
embed_shader(SHADER_DUST_VS shaders/dust.vert dust_vs)
embed_shader(SHADER_DUST_FS shaders/dust.frag dust_fs)
embed_shader(SHADER_NEBULA_VS shaders/nebula.vert nebula_vs)
embed_shader(SHADER_NEBULA_FS shaders/nebula.frag nebula_fs)
embed_shader(SHADER_NEBULA_SHELL_VS shaders/nebula_shell.vert nebula_shell_vs)
embed_shader(SHADER_NEBULA_SHELL_FS shaders/nebula_shell.frag nebula_shell_fs)
embed_shader(SHADER_NEBULA_VOLUMETRIC_VS shaders/nebula_volumetric.vert nebula_volumetric_vs)
embed_shader(SHADER_NEBULA_VOLUMETRIC_FS shaders/nebula_volumetric.frag nebula_volumetric_fs)
embed_shader(SHADER_NEBULA_UPSAMPLE_FS shaders/nebula_upsample.frag nebula_upsample_fs)
embed_shader(SHADER_SYSTEM_NEBULA_FS shaders/system_nebula.frag system_nebula_fs)
embed_shader(SHADER_NEBULA_GODRAY_VS shaders/nebula_godray.vert nebula_godray_vs)
embed_shader(SHADER_NEBULA_GODRAY_FS shaders/nebula_godray.frag nebula_godray_fs)
embed_shader(SHADER_NEBULA_GODRAY_MASK_FS shaders/nebula_godray_mask.frag nebula_godray_mask_fs)
embed_shader(SHADER_NEBULA_GODRAY_COMPOSITE_FS shaders/nebula_godray_composite.frag nebula_godray_composite_fs)
embed_shader(SHADER_SHIELD_VS shaders/shield.vert shield_vs)
embed_shader(SHADER_SHIELD_FS shaders/shield.frag shield_fs)
embed_shader(SHADER_LENS_FLARE_VS shaders/lens_flare.vert lens_flare_vs)
embed_shader(SHADER_LENS_FLARE_FS shaders/lens_flare.frag lens_flare_fs)
embed_shader(SHADER_LENS_FLARE_HDR_FS shaders/lens_flare_hdr.frag lens_flare_hdr_fs)
embed_shader(SHADER_LENS_FLARE_BLUR_FS shaders/lens_flare_blur.frag lens_flare_blur_fs)
embed_shader(SHADER_TORPEDO_VS shaders/torpedo.vert torpedo_vs)
embed_shader(SHADER_TORPEDO_FS shaders/torpedo.frag torpedo_fs)
embed_shader(SHADER_DISRUPTOR_VS shaders/disruptor.vert disruptor_vs)
embed_shader(SHADER_DISRUPTOR_FS shaders/disruptor.frag disruptor_fs)
embed_shader(SHADER_HIT_VFX_VS shaders/hit_vfx.vert hit_vfx_vs)
embed_shader(SHADER_HIT_VFX_FS shaders/hit_vfx.frag hit_vfx_fs)
embed_shader(SHADER_HULL_DISCHARGE_VS shaders/hull_discharge.vert hull_discharge_vs)
embed_shader(SHADER_HULL_DISCHARGE_FS shaders/hull_discharge.frag hull_discharge_fs)
embed_shader(SHADER_RUNNING_LIGHT_VS shaders/running_light.vert running_light_vs)
embed_shader(SHADER_RUNNING_LIGHT_FS shaders/running_light.frag running_light_fs)
embed_shader(SHADER_NEBULA_WAKE_VS shaders/nebula_wake.vert nebula_wake_vs)
embed_shader(SHADER_NEBULA_WAKE_FS shaders/nebula_wake.frag nebula_wake_fs)
embed_shader(SHADER_PHASER_VS shaders/phaser.vert phaser_vs)
embed_shader(SHADER_PHASER_FS shaders/phaser.frag phaser_fs)
embed_shader(SHADER_HOLOGRAM_VS shaders/hologram.vert hologram_vs)
embed_shader(SHADER_HOLOGRAM_FS shaders/hologram.frag hologram_fs)
embed_shader(SHADER_HULL_INTERIOR_VS shaders/hull_interior.vert hull_interior_vs)
embed_shader(SHADER_HULL_INTERIOR_FS shaders/hull_interior.frag hull_interior_fs)
embed_shader(SHADER_SUBSYSTEM_PIN_VS shaders/subsystem_pin.vert subsystem_pin_vs)
embed_shader(SHADER_SUBSYSTEM_PIN_FS shaders/subsystem_pin.frag subsystem_pin_fs)
embed_shader(SHADER_TARGET_RETICLE_VS shaders/target_reticle.vert target_reticle_vs)
embed_shader(SHADER_TARGET_RETICLE_FS shaders/target_reticle.frag target_reticle_fs)
embed_shader(SHADER_STARMAP_VS shaders/starmap.vert starmap_vs)
embed_shader(SHADER_STARMAP_FS shaders/starmap.frag starmap_fs)
embed_shader(SHADER_BRIDGE_VS shaders/bridge.vert bridge_vs)
embed_shader(SHADER_BRIDGE_FS shaders/bridge.frag bridge_fs)
embed_shader(SHADER_BRIDGE_AO_FS shaders/bridge_ao.frag bridge_ao_fs)
embed_shader(SHADER_PROBE_PREFILTER_VS shaders/probe_prefilter.vert probe_prefilter_vs)
embed_shader(SHADER_PROBE_PREFILTER_FS shaders/probe_prefilter.frag probe_prefilter_fs)
embed_shader(SHADER_BRDF_LUT_VS shaders/brdf_lut.vert brdf_lut_vs)
embed_shader(SHADER_BRDF_LUT_FS shaders/brdf_lut.frag brdf_lut_fs)
embed_shader(SHADER_VS_STATIC_VS shaders/viewscreen_static.vert viewscreen_static_vs)
embed_shader(SHADER_VS_STATIC_FS shaders/viewscreen_static.frag viewscreen_static_fs)
embed_shader(SHADER_VS_BARS_VS shaders/viewscreen_bars.vert viewscreen_bars_vs)
embed_shader(SHADER_VS_BARS_FS shaders/viewscreen_bars.frag viewscreen_bars_fs)
embed_shader(SHADER_SKINNED_BRIDGE_VS shaders/skinned_bridge.vert skinned_bridge_vs)
embed_shader(SHADER_RESOLVE_VS shaders/resolve.vert resolve_vs)
embed_shader(SHADER_RESOLVE_FS shaders/resolve.frag resolve_fs)
embed_shader(SHADER_FILMIC_FS shaders/filmic.frag filmic_fs)
embed_shader(SHADER_MOTION_BLUR_FS shaders/motion_blur.frag motion_blur_fs)
embed_shader(SHADER_DOF_FS shaders/dof.frag dof_fs)
embed_shader(SHADER_SMAA_LIB   shaders/smaa_lib.glsl  smaa_lib)
embed_shader(SHADER_SMAA_EDGE_VS   shaders/smaa_edge.vert   smaa_edge_vs)
embed_shader(SHADER_SMAA_EDGE_FS   shaders/smaa_edge.frag   smaa_edge_fs)
embed_shader(SHADER_SMAA_WEIGHT_VS shaders/smaa_weight.vert smaa_weight_vs)
embed_shader(SHADER_SMAA_WEIGHT_FS shaders/smaa_weight.frag smaa_weight_fs)
embed_shader(SHADER_SMAA_BLEND_VS  shaders/smaa_blend.vert  smaa_blend_vs)
embed_shader(SHADER_SMAA_BLEND_FS  shaders/smaa_blend.frag  smaa_blend_fs)
embed_shader(SHADER_SHADOW_VS shaders/shadow.vert shadow_vs)
embed_shader(SHADER_SHADOW_FS shaders/shadow.frag shadow_fs)
embed_shader(SHADER_SHADOW_PARTS_VS shaders/shadow_parts.vert shadow_parts_vs)
embed_shader(SHADER_SHADOW_PARTS_FS shaders/shadow_parts.frag shadow_parts_fs)
embed_shader(SHADER_NONFINITE_PROBE_FS shaders/nonfinite_probe.frag nonfinite_probe_fs)
embed_shader(SHADER_BLOOM_PREFILTER_FS shaders/bloom_prefilter.frag bloom_prefilter_fs)
embed_shader(SHADER_BLOOM_DOWN_FS shaders/bloom_down.frag bloom_down_fs)
embed_shader(SHADER_BLOOM_UP_FS shaders/bloom_up.frag bloom_up_fs)
embed_shader(SHADER_SHOCKWAVE_VS shaders/shockwave.vert shockwave_vs)
embed_shader(SHADER_SHOCKWAVE_FS shaders/shockwave.frag shockwave_fs)
embed_shader(SHADER_WARP_IN_FLASH_VS shaders/warp_in_flash.vert warp_in_flash_vs)
embed_shader(SHADER_WARP_IN_FLASH_FS shaders/warp_in_flash.frag warp_in_flash_fs)
embed_shader(SHADER_SKYBOX_VS shaders/skybox.vert skybox_vs)
embed_shader(SHADER_SKYBOX_FS shaders/skybox.frag skybox_fs)
embed_shader(SHADER_CLOAK_REFRACTION_VS shaders/cloak_refraction.vert cloak_refraction_vs)
embed_shader(SHADER_CLOAK_REFRACTION_FS shaders/cloak_refraction.frag cloak_refraction_fs)

# Thread roles + the main->render GPU resource queue (spec 2026-12-03-render-
# thread-design §6.1, §6.4). Its own library because the assets library needs
# both (Texture::id() asserts the render role; uploads and frees go through the
# queue's hooks) and the renderer already depends on assets. No GL, no GLFW.
add_library(render_threading STATIC
    thread_role.cc
    gpu_queue.cc
)
target_include_directories(render_threading PUBLIC include)
target_compile_features(render_threading PUBLIC cxx_std_20)

add_library(renderer STATIC
    asset_path.cc
    alpha_blend.cc
    window.cc
    gl_context_lock.cc
    text_input.cc
    key_gate.cc
    gl_caps.cc
    shader.cc
    bone_palette.cc
    pose_sampler.cc
    channel_binder.cc
    node_anim.cc
    bridge_node_anim_store.cc
    animation_update.cc
    hit_sway.cc
    pipeline.cc
    frame.cc
    frame_timer.cc
    render_clock.cc
    hdr_msaa_target.cc
    hdr_target.cc
    cubemap_target.cc
    ldr_target.cc
    bloom_pass.cc
    nonfinite_probe.cc
    resolve_pass.cc
    filmic_pass.cc
    motion_blur_pass.cc
    dof_pass.cc
    smaa_pass.cc
    sphere_mesh.cc
    backdrop_pass.cc
    sun_pass.cc
    dust_pass.cc
    far_math.cc
    far_field.cc
    rock_near.cc
    rock_speck.cc
    rock_puffs.cc
    minor_field.cc
    minor_pass.cc
    rock_shading.cc
    far_pass.cc
    nebula_pass.cc
    nebula_volumetric_pass.cc
    nebula_atmosphere.cc
    atmosphere_math.cc
    planet_detail_noise.cc
    planet_clipmap_schedule.cc
    planet_clipmap_atlas.cc
    planet_detail_uniforms.cc
    planet_detail_pass.cc
    atmosphere_pass.cc
    system_nebula_pass.cc
    nebula_noise.cc
    system_nebula_cache.cc
    nebula_godray_pass.cc
    shockwave_pass.cc
    warp_in_flash_shape.cc
    warp_in_flash_pass.cc
    aabb.cc
    hull_cull.cc
    model_parts.cc
    glow_region.cc
    dynamic_lights.cc
    ray_trace.cc
    shield_state.cc
    skin_shield.cc
    shield_pass.cc
    lens_flare_pass.cc
    lens_flare_hdr_pass.cc
    torpedo_pass.cc
    torpedo_sprites.cc
    hit_vfx_pass.cc
    hull_discharge_pass.cc
    running_light_pass.cc
    running_light_math.cc
    running_light_store.cc
    nebula_wake_pass.cc
    particle_pass.cc
    phaser_pass.cc
    hologram_pass.cc
    cloak_pass.cc
    breach_venting.cc
    breach_debris.cc
    hull_interior_pass.cc
    hull_interior_policy.cc
    model_draw_helpers.cc
    scuff_texture.cc
    hull_fill_cache.cc
    model_textures.cc
    structure_parts_cache.cc
    plating_damage.cc
    part_severance_check.cc
    part_severance_jobs.cc
    subsystem_pin_pass.cc
    debug_volume_pass.cc
    gizmo_pass.cc
    target_reticle_pass.cc
    starmap_pass.cc
    letterbox_pass.cc
    bridge_pass.cc
    bridge_panels.cc
    bridge_ao_pass.cc
    bridge_probe.cc
    bridge_probe_array.cc
    viewscreen_static_pass.cc
    viewscreen_bars_pass.cc
    viewscreen_rtt_size.cc
    light_matrix.cc
    shadow_map_target.cc
    head_center.cc
)
target_include_directories(renderer
    PUBLIC include
    PRIVATE "${CMAKE_CURRENT_BINARY_DIR}"
)
target_compile_features(renderer PUBLIC cxx_std_20)
# head_center.cc runs per bridge officer per frame (perf-register SIG-183), so
# it is optimised in Debug too, and never contracts a multiply-add, so its
# answer keeps the bits of the -O0 code it came from (head_center_test.cc).
# MSVC rejects /O2 beside this directory's Debug /RTC1, so there it keeps
# only the exact-float flag.
if(MSVC)
    set_source_files_properties(head_center.cc PROPERTIES
        COMPILE_OPTIONS "/fp:precise")
else()
    set_source_files_properties(head_center.cc PROPERTIES
        COMPILE_OPTIONS "-ffp-contract=off;$<$<CONFIG:Debug>:-O2>")
endif()
target_link_libraries(renderer PUBLIC render_threading assets scenegraph voxel glad glfw glm)
# Bridge Lottie panels: BridgePass holds a lottie::PanelWorker (bridge_panels.h).
target_link_libraries(renderer PUBLIC lottie)
# Phase 5a: window.cc's DAUNTLESS_GL_MP_ENGINE experiment calls CGLEnable.
if(APPLE)
    target_link_libraries(renderer PRIVATE "-framework OpenGL")
endif()
# nlohmann/json reads the viewscreen bars font metrics (viewscreen_bars_pass.cc).
target_link_libraries(renderer PRIVATE nlohmann_json::nlohmann_json)
