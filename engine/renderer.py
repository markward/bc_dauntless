"""Pythonic wrapper around the _dauntless_host extension module.

Re-exports the binding functions with type hints. Application code should
import from here, not from _dauntless_host directly.
"""
import logging
from typing import List, Tuple

import _dauntless_host as _h

_logger = logging.getLogger(__name__)

InstanceId = _h.InstanceId


# ── Native-binding manifest ──────────────────────────────────────────────────
# The set of _dauntless_host bindings this façade expects. `host_bindings.cc`
# compiles into *both* build/dauntless and the _dauntless_host module, so a
# forgotten `cmake --build` leaves a stale .so where an entire feature silently
# no-ops while every test stays green. validate_bindings() (below) checks the
# live module against this manifest at real-host boot to catch that loudly.
#
# The manifest is hand-maintained but kept honest by
# tests/unit/test_renderer_binding_manifest.py, which derives ground truth from
# this file's own `_h.NAME` / `getattr(_h, "NAME")` references — you cannot add
# or remove a wrapper without updating the manifest, or the gate goes red.
#
# REQUIRED: called hard (`_h.NAME(...)`). A missing one is a broken/stale build —
#   the façade crashes the moment that code path runs. `InstanceId` (a type,
#   resolved at the import above) is deliberately excluded: its absence already
#   hard-fails `import`, so it needs no manifest entry.
_REQUIRED_BINDINGS = frozenset({
    "set_fullscreen", "fullscreen",
    "add_box_region", "add_cylinder_region", "add_sphere_region",
    "running_light_count", "running_lights_enabled", "running_lights_set_enabled",
    "set_running_light_dials", "set_running_light_levels", "set_running_lights",
    "set_plating_params", "plating_param_defaults",
    "set_interior_near_gu", "interior_near_gu", "interior_near_gu_default",
    "ambient_gradient_get", "ambient_gradient_set", "ambient_gradient_set_enabled",
    "assemble_officer", "bridge_pass_set_enabled", "bridge_quality",
    "set_bridge_ao_tuning",
    "cef_composite", "cef_devtools_open", "cef_initialize", "cef_pump",
    "cef_reload", "cef_shutdown",
    "cef_toggle_devtools", "cinematic", "clear_glow_regions",
    "clear_hologram_ship",
    "clear_subsystem_pins",
    "clear_viewscreen_comm_source", "clear_viewscreen_scene_source",
    "consume_mouse_delta", "create_bridge_instance", "create_comm_instance",
    "create_instance", "damage_decals_tick",
    "destroy_instance", "dof_enabled", "dof_near_bleed", "dof_set_enabled",
    "dof_set_params",
    "dust_set_enabled", "filmic_enabled",
    "filmic_set_enabled", "frame", "get_instance_bounds",
    "get_instance_head_center", "hdr_lens_flare_enabled",
    "hdr_lens_flare_set_enabled", "hdr_set_enabled",
    "hdr_lens_flare_set_strength_scale", "hdr_lens_flare_strength_scale",
    "prefetch_hull_fill", "prewarm_trace_accel", "hull_source_string",
    "prefetch_structure_parts", "structure_parts_set_cache_root",
    "set_instance_rigged",
    "init", "letterbox_set",
    "load_animation_clips",
    "load_instance_clip", "load_model", "model_aabb", "model_bounds",
    "motion_blur_enabled",
    "motion_blur_set_enabled",
    "msaa_max_samples", "msaa_set_samples", "nebula_lightning_enabled",
    "nebula_lightning_set_enabled",
    "nonfinite_probe_enabled", "nonfinite_probe_set_enabled",
    "nonfinite_probe_stats",
    "normal_map_set_enabled", "normal_map_set_flip_green",
    "normal_map_set_strength",
    "play_instance_gesture", "play_instance_idle",
    "play_instance_walk",
    "procedural_sky_enabled", "procedural_sky_set_enabled",
    "procedural_sky_star_scale", "restore_rest_pose",
    "rim_set_enabled", "set_asset_overrides", "set_backdrops",
    "set_bridge_ambient_scale", "set_bridge_ambient_tint",
    "set_bridge_camera", "set_bridge_debug_view", "set_bridge_lighting",
    "set_bridge_quality",
    "set_bridge_wall_time", "set_camera", "set_comm_set_id", "set_cursor_locked",
    "set_dash_intensity", "set_render_origin", "reset_render_origin",
    "set_dust_planets", "set_dust_profile", "set_emissive_scale", "set_game_root", "set_glow_region_dim",
    "set_instance_atmosphere",
    "set_instance_surface",
    "set_project_asset_root", "prewarm_scuff_normal_texture",
    "set_glow_region_gain", "set_glow_region_impulse",
    "set_hologram_only_mode", "set_hologram_ship", "set_hull_discharges",
    "set_instance_decals",
    "set_instance_animation", "set_instance_rest_pose", "set_lens_flares",
    "set_lighting", "set_nebula_godrays", "set_nebula_wake", "set_nebulae",
    "set_rim_eligible", "set_rim_strength", "set_spv_hull_mode",
    "set_surface_rock",
    "set_subsystem_pins", "set_suns",
    "set_system_nebula_profile", "set_system_nebula_star",
    "set_system_nebula_flashes",
    "system_nebula_prebuild", "system_nebula_prebuilt",
    "system_nebula_set_dials", "system_nebula_dials",
    "minors_add_cloud", "minors_remove_cloud", "minors_detach",
    "minors_fade_out", "minors_set_fragments", "minors_set_player",
    "minors_set_dials", "minors_set_enabled", "minors_enabled",
    "minors_drain_contacts", "minors_stats", "minors_clear",
    "far_set_catalogue", "far_set_rocks", "far_set_sources",
    "far_set_frame", "far_set_dials", "far_set_enabled", "far_enabled",
    "far_stats", "hull_stats", "far_clear", "far_prefetch_atlases", "far_pump_atlas_uploads",
    "rock_specks_set_enabled", "rock_specks_enabled",
    "rock_puffs_set_enabled", "rock_puffs_enabled",
    "rockfield_drain_contacts", "rockfield_set_shield_inflate",
    "rockfield_rearm", "rockfield_catalogue_size", "rockfield_set_player",
    "rockfield_set_promoted", "rockfield_query_large",
    "set_viewscreen_brightness", "set_viewscreen_comm_source",
    "set_viewscreen_enabled", "set_viewscreen_model",
    "set_viewscreen_off_texture",
    "set_viewscreen_scene_source", "set_viewscreen_static",
    "set_viewscreen_target_instance",
    "set_viewscreen_static_source", "set_viewscreen_bars",
    "clear_viewscreen_bars", "set_visible", "set_warp_flash_intensity",
    "set_warp_streak_intensity", "set_warp_travel_dir", "set_world_transform",
    "shadows_set_enabled", "shield_hit", "shield_register", "shield_unregister",
    "should_close", "shutdown", "smaa_set_enabled",
    "volumetric_nebulae_enabled", "volumetric_nebulae_set_enabled",
})

# OPTIONAL: soft-guarded (`getattr(_h, "NAME", None)` / `hasattr(_h, "NAME")`).
# These degrade to no-ops by design and may be legitimately absent in a minimal
# or headless build config — so a missing one is warned (under --developer),
# never fatal. `set_officer_face` also appears as a hard `_h.set_officer_face`
# call *inside* its own hasattr guard, so it is optional despite that inner ref.
_OPTIONAL_BINDINGS = frozenset({
    "request_frame_png",
    "cef_execute_javascript", "clear_debug_boxes", "clear_debug_cones",
    "clear_debug_cylinders",
    "clear_debug_spheres",
    "clear_spv_overlay_beams",
    "clear_target_reticle",
    "instance_node_world", "instance_surface_points", "play_instance_node_anim",
    "play_instance_node_clip", "set_cloak_dials", "set_cloak_ships",
    "clear_transform_gizmo",
    "set_debug_boxes", "set_debug_cones", "set_debug_cylinders", "set_debug_spheres",
    "set_officer_face",
    "set_officer_jaw", "add_officer_hit_sway", "set_spv_overlay_beams",
    "set_target_reticle", "set_transform_gizmo",
    "spawn_test_character", "stop_instance_node_anim",
    "planet_detail_target_type", "get_surface_type_params", "set_surface_type_params",
    "set_planet_detail_budget", "set_planet_detail_debug",
})


def validate_bindings(*, strict: bool = False) -> list[str]:
    """Check the live `_h` module against the binding manifest at real-host boot.

    Returns the sorted list of every missing binding name (empty == clean) so it
    is assertable without scraping log output. Catches a stale/incomplete .so
    loudly at startup rather than as a silently-dead feature mid-mission.

    Required-missing → logged at ERROR (always); raises RuntimeError if `strict`.
    Optional-missing → logged at WARNING (only under --developer); never raises.

    Invoked only from the real-host boot path (host_loop.run, right after
    r.init). Unit tests that monkeypatch `renderer._h` never call it, so their
    partial fakes are never inspected; and it never runs at import time.
    """
    missing_required = sorted(n for n in _REQUIRED_BINDINGS if not hasattr(_h, n))
    missing_optional = sorted(n for n in _OPTIONAL_BINDINGS if not hasattr(_h, n))

    if missing_required:
        _logger.error(
            "_dauntless_host is missing required binding(s) — stale/incomplete "
            "native module; rebuild with `cmake --build build -j`: %s",
            ", ".join(missing_required),
        )
    if missing_optional:
        # Lazy import avoids any import-order coupling; dev_mode imports
        # _dauntless_host, not renderer, so there is no cycle either way.
        from engine import dev_mode
        if dev_mode.is_enabled():
            _logger.warning(
                "_dauntless_host is missing optional binding(s) — the matching "
                "features will silently no-op: %s",
                ", ".join(missing_optional),
            )

    if missing_required and strict:
        raise RuntimeError(
            "missing required _dauntless_host bindings (rebuild the native "
            "module with `cmake --build build -j`): " + ", ".join(missing_required)
        )
    return sorted(set(missing_required) | set(missing_optional))


def init(width: int, height: int, title: str) -> None:
    _h.init(width, height, title)


def shutdown() -> None:
    _h.shutdown()


def set_fullscreen(on: bool) -> None:
    """Full-screen the window on the monitor it occupies, or restore it.

    The monitor's CURRENT video mode is used, so nothing changes resolution
    and alt-tab stays quick. Idempotent, which matters because the settings
    pass re-applies every value at boot.
    """
    _h.set_fullscreen(bool(on))


def fullscreen() -> bool:
    """True while the window is full-screen."""
    return bool(_h.fullscreen())


def should_close() -> bool:
    return _h.should_close()


def frame() -> None:
    _h.frame()


def load_model(nif_path: str, texture_search_path,
               texture_replacements=None, decals=None,
               scale: float = 1.0, geosphere: bool = False,
               interior: bool = False, sibling_overlay_dirs=None) -> int:
    """Load (and cache) a NIF model. `texture_replacements`, when given, is a
    list of (old_substring, new_abs_path) pairs baking BC ReplaceTexture swaps
    into a distinct per-registry model variant (Federation hull names). None /
    empty is byte-identical to the plain load.

    `decals` is `engine.appc.hull_decals.decals_for(...)`'s output: a list of
    (shape, origin, u_axis, v_axis, normal, depth, mask_abs_path) registry
    name-decal projectors. None / empty is byte-identical to the plain
    load.

    `scale` bakes a uniform scale into the vertices (glTF only); it is part
    of the model's identity.

    `geosphere` loads the planet variant (spec
    docs/superpowers/specs/2026-10-06-planet-geosphere-design.md); a
    non-sphere NIF loads unchanged.

    `interior` loads as an interior set: shapes authored without normals get
    generated ones (spec 2026-10-08-bridge-lighting-baseline-design.md).

    `sibling_overlay_dirs` is the replacements-overlay search list for the
    bridge PBR roughness/metalness/normal sibling maps (spec
    2026-10-09-bridge-pbr §9.2/§9.3): used only when `interior` is True. None
    / empty is byte-identical to the plain interior load."""
    return _h.load_model(nif_path, texture_search_path, texture_replacements, decals, scale, geosphere, interior,
                          list(sibling_overlay_dirs or []))


def create_instance(model: int) -> InstanceId:
    return _h.create_instance(model)


def destroy_instance(iid: InstanceId) -> None:
    _h.destroy_instance(iid)


def set_world_transform(iid: InstanceId, mat4_row_major: list) -> None:
    _h.set_world_transform(iid, mat4_row_major)


def spawn_test_character(nif_path: str):
    """Dev-only (SP1): load a skinned character NIF and spawn one instance
    framed in front of the active camera, tagged for the active render pass
    (bridge or space) — the host computes placement from its own camera + pass
    state. Returns the InstanceId, or None when the host binding is unavailable
    (e.g. headless tests or a stale .so without it).
    """
    fn = getattr(_h, "spawn_test_character", None)
    if fn is None:
        return None
    return fn(nif_path)


def set_visible(iid: InstanceId, visible: bool) -> None:
    # hull-visibility-guard: the wrapper itself
    _h.set_visible(iid, visible)


def set_instance_decals(iid: InstanceId, decals) -> None:
    """Replace one instance's baked hull decals for drawing (the SPV's live
    decal preview). `decals` is a list of load_model-shaped entries
    (shape_or_empty, origin, u_axis, v_axis, normal, depth, mask_path), body
    frame, at most 4 -- an empty list draws none -- or None to go back to the
    baked list. Bad entries are skipped natively; never raises."""
    _h.set_instance_decals(iid, decals)


def set_emissive_scale(iid: InstanceId, scale: float) -> None:
    """Scale an instance's self-illumination (emissive + glow). 1.0 = normal,
    0.0 = destroyed/dark hull."""
    _h.set_emissive_scale(iid, scale)


def set_game_root(root: str) -> None:
    """Point the renderer's relative asset paths at a BC install."""
    _h.set_game_root(root)


def set_project_asset_root(root: str) -> None:
    """Point the renderer's project-authored asset loads (native/assets/) at
    the checkout. Pushed once at boot beside set_game_root; no hasattr guard:
    a hasattr guard on a required binding turns a loud missing-binding failure
    into a silently inert feature."""
    _h.set_project_asset_root(str(root))


def prewarm_scuff_normal_texture() -> None:
    """Load the collision-scuff normal map at boot instead of on the first
    scuff drawn (perf-register P-11). After set_project_asset_root."""
    _h.prewarm_scuff_normal_texture()


def set_asset_overrides(overrides: dict) -> None:
    """Install mod asset overrides in the renderer (case-folded keys)."""
    _h.set_asset_overrides(overrides)


def set_camera(eye: Tuple[float, float, float],
               target: Tuple[float, float, float],
               up: Tuple[float, float, float],
               fov_y_rad: float, near: float, far: float) -> None:
    _h.set_camera(eye, target, up, fov_y_rad, near, far)


def set_render_origin(x: float, y: float, z: float) -> None:
    """The floating render origin, in VIEW coordinates (doubles). Native
    subtracts it from every Space-pass instance's translation at the next
    frame(); the Space camera and every world-space feed must then be in the
    same render space (engine.systems.frames.to_render)."""
    _h.set_render_origin(float(x), float(y), float(z))


def reset_render_origin() -> None:
    """Back to render origin (0,0,0) for a new mission, and drop the passes'
    memory of the old origin (dust smear, nebula history, motion blur), so
    the jump is not read as camera travel."""
    _h.reset_render_origin()


def set_lighting(ambient: Tuple[float, float, float],
                 directionals: list) -> None:
    """Configure the renderer's lighting state for subsequent frame()s.

    `directionals` is a list of ((dx, dy, dz), (r, g, b)) tuples where
    (dx, dy, dz) is the direction TOWARD the light source and (r, g, b)
    is the color × dimmer product. Up to 4 entries are honored;
    additional ones are silently dropped by the bindings.
    """
    _h.set_lighting(ambient, directionals)


def set_bridge_lighting(ambient: Tuple[float, float, float],
                        directionals: list) -> None:
    """Configure the bridge pass's lighting for subsequent frame()s.

    Same shape as set_lighting, but feeds the bridge pass exclusively.
    Stock BC bridges author only ambient (directionals empty).
    """
    _h.set_bridge_lighting(ambient, directionals)


def set_bridge_ambient_scale(scale: float) -> None:
    """Ambient multiplier for the bridge interior render only: the
    alert-level scale from engine/bridge_lighting.py (green x1.5,
    yellow/red x1.0). The comm-set viewscreen feed always renders with the unscaled
    bridge lighting, so viewscreen brightness stays constant across alert
    levels."""
    _h.set_bridge_ambient_scale(float(scale))


def set_bridge_ambient_tint(rgb) -> None:
    """Ambient colour (r, g, b) for the bridge interior render only: the
    bridge's own colour for the shown status, multiplied in beside the
    alert-level scale. White = none. Never the comm-set viewscreen feed."""
    r, g, b = rgb
    _h.set_bridge_ambient_tint(float(r), float(g), float(b))


def set_bridge_wall_time(t: float) -> None:
    """Advance NiFlipController-driven texture animations on the bridge.

    Called each tick with a monotonic wall clock; the bridge pass uses
    this to compute the current animation frame per material.
    """
    _h.set_bridge_wall_time(t)


def set_bridge_ao_tuning(radius: float, strength: float, bias: float,
                         bias_dist: float, bias_facing: float, min_len: float,
                         main_direct: float, main_final: float,
                         detail_samples: int, detail_radius: float,
                         detail_strength: float, detail_bias: float,
                         detail_direct: float, detail_final: float,
                         map_occlusion: float) -> None:
    """Bridge AO kernel look (engine/bridge_ao_dials.py). Developer dials."""
    _h.set_bridge_ao_tuning(float(radius), float(strength), float(bias),
                            float(bias_dist), float(bias_facing), float(min_len),
                            float(main_direct), float(main_final),
                            int(detail_samples), float(detail_radius),
                            float(detail_strength), float(detail_bias),
                            float(detail_direct), float(detail_final),
                            float(map_occlusion))


def set_bridge_quality(level: int) -> None:
    """Bridge rendering quality: 0 Low, 1 Medium (default), 2 High. Drives
    the bridge AO's sample count and target resolution scale. Out-of-range
    values clamp."""
    _h.set_bridge_quality(int(level))


def bridge_quality() -> int:
    """Current bridge rendering quality level (see set_bridge_quality)."""
    return _h.bridge_quality()


def set_bridge_debug_view(view: int) -> None:
    """Developer Options -> Lighting tab's Bridge Debug View row: 0 Off,
    1 Normals, 2 Light Only, 3 AO Only, 4 Triangle ID, 5 Mesh ID. A no-op
    unless the binary was launched with --developer."""
    _h.set_bridge_debug_view(int(view))


def damage_decals_tick(game_time: float) -> None:
    """Age every ship's persistent damage-decal ring on the game clock.

    Reclaims cold phaser heat-glows and supplies the shader's decal time
    (drives ember cool-down). Must be called each tick; without it the decal
    clock stays frozen and glows never cool.
    """
    _h.damage_decals_tick(game_time)


def set_suns(suns: list) -> None:
    """Configure the renderer's sun list. Each entry is a dict:
        {"position": (x,y,z), "radius": float,
         "base_texture_path": str, "corona_radius": float,
         "flare_texture_path": str}
    flare_texture_path == "" disables the flare-overlay layer for that sun
    (body + corona still draw).
    """
    _h.set_suns(suns)


def set_lens_flares(flares: list) -> None:
    """Configure the renderer's lens-flare list. Each entry is a dict:
        {
            "source_world_pos": (x, y, z),
            "elements": [
                {
                    "wedges":       int,    # 3..64
                    "texture_path": str,    # absolute
                    "position":     float,  # 0=at source, 1=screen center, 2=opposite
                    "size":         float,  # fraction of viewport height
                    "freq":         float,  # Hz wobble (0 = off)
                    "amp":          float,  # wobble amplitude (0 = off)
                }, ...
            ],
        }
    """
    _h.set_lens_flares(flares)


def set_backdrops(backdrops: list) -> None:
    """Configure the renderer's ordered backdrop list. Each entry is a
    dict matching engine.appc.backdrops.aggregate_for_renderer's output:

        {
            "texture_path": str (absolute),
            "kind": "star" | "backdrop",
            "h_tile": float, "v_tile": float,
            "h_span": float, "v_span": float,
            "world_rotation": list[9],
            "target_poly_count": int,
        }
    """
    _h.set_backdrops(backdrops)


def procedural_sky_enabled() -> bool:
    """True when the procedural sky (Modern VFX) is on; False = stock BC."""
    return _h.procedural_sky_enabled()


def procedural_sky_star_scale() -> float:
    """The long-lens star scale (1.0 = unscaled). Only the cinematic director
    sets it; read-only here."""
    return float(_h.procedural_sky_star_scale())


def set_procedural_sky_enabled(enabled: bool) -> None:
    """Toggle the map-driven procedural sky. On = the baked galaxy sky;
    Off = the original STBC authored starbox (byte-identical stock BC)."""
    _h.procedural_sky_set_enabled(enabled)


def filmic_enabled() -> bool:
    """Read the Filmic Filter toggle (Modern VFX). Default: on."""
    return _h.filmic_enabled()


def set_filmic_enabled(enabled: bool) -> None:
    """Toggle the Filmic Filter (Modern VFX): film grain + vignette +
    chromatic aberration on the exterior view. Default: on."""
    _h.filmic_set_enabled(enabled)


def motion_blur_enabled() -> bool:
    """Read the Motion Blur toggle (Modern VFX). Default: on."""
    return _h.motion_blur_enabled()


def set_motion_blur_enabled(enabled: bool) -> None:
    """Toggle camera Motion Blur (Modern VFX) on the exterior view. Default: on."""
    _h.motion_blur_set_enabled(enabled)


def set_warp_streak_intensity(intensity: float) -> None:
    """Set the 0..1 star-streak intensity for the warp flythrough."""
    _h.set_warp_streak_intensity(float(intensity))


def set_warp_flash_intensity(intensity: float) -> None:
    """Set the 0..1 warp-flash intensity for the warp flythrough."""
    _h.set_warp_flash_intensity(float(intensity))


def set_warp_travel_dir(direction) -> None:
    """Set the world-space travel direction (x, y, z) for the warp flythrough."""
    x, y, z = direction
    _h.set_warp_travel_dir(float(x), float(y), float(z))


def set_dash_intensity(intensity: float) -> None:
    """Set the 0..1 intensity for the player's in-system-warp dash (raises
    the dust pass's smear cap; separate from the warp flythrough's streak
    channel -- a dash never uses `u_warp_streak`'s drift/prism mode)."""
    _h.set_dash_intensity(float(intensity))


def volumetric_nebulae_enabled() -> bool:
    """Read the Volumetric Nebulae toggle (Modern VFX). Default: on."""
    return _h.volumetric_nebulae_enabled()


def set_volumetric_nebulae_enabled(enabled: bool) -> None:
    """Toggle Volumetric Nebulae (Modern VFX). Default: on."""
    _h.volumetric_nebulae_set_enabled(enabled)


def nebula_lightning_enabled() -> bool:
    """Read the Nebula Lightning toggle (Modern VFX). Default: on."""
    return _h.nebula_lightning_enabled()


def set_nebula_lightning_enabled(enabled: bool) -> None:
    """Toggle Nebula Lightning (Modern VFX). Default: on."""
    _h.nebula_lightning_set_enabled(enabled)


def set_dust_enabled(enabled: bool) -> None:
    """Toggle the space-dust pass. Default: on after init()."""
    _h.dust_set_enabled(enabled)


def set_dust_planets(planets: list) -> None:
    """Configure planet centres+radii used by the dust pass for proximity
    density scaling. Each entry is a dict {position: (x,y,z), radius: r}
    in game units. Applied each frame()."""
    _h.set_dust_planets(planets)


def set_dust_profile(dust: float) -> None:
    """Radial-profile `dust` column at the camera (0-1): lifts the dust
    pass's density only (never tint, never drift). Applied each frame()."""
    _h.set_dust_profile(dust)


def letterbox_set(covered: float) -> None:
    """Set the cutscene letterbox TOTAL covered fraction (BC's fCoveredArea;
    0.125 => 6.25% per bar). Clamped native-side to [0, 1]. The bars draw over
    the 3D scene and under the entire CEF overlay, so all UI sits on top."""
    _h.letterbox_set(float(covered))


def set_nebulae(nebulae: list) -> None:
    """Configure the active set's MetaNebula volumes for the nebula pass.
    Each entry: {"spheres": [(x,y,z,r)...], "rgb": (r,g,b),
    "visibility": float, "external_tex": str, "internal_tex": str,
    "fbm": (freq, gain, floor), "seed": (sx, sy, sz)}.
    Empty list = no nebula (pass early-outs)."""
    _h.set_nebulae(nebulae)


def set_system_nebula_profile(profile: dict | None) -> None:
    """Set (dict) or clear (None) the system-scale nebula profile: keys r,
    nebula (lists, GU / 0-1), k_sys, star_radius, cloud_rgb, star_rgb
    (3-tuples), optional g, floor, scatter, far_gu. Builds and uploads the
    far-field table (CPU, seconds; cached per session -- system_nebula_prebuild
    builds it ahead on a worker) -- push once per system, never per frame.
    Drawn whenever Volumetric Nebulae is on
    (docs/superpowers/specs/2026-09-29-system-nebula-render-design.md)."""
    _h.set_system_nebula_profile(profile)


def system_nebula_prebuild(profile: dict) -> None:
    """Start building `profile`'s far-field table (same keys as
    set_system_nebula_profile) on a worker thread and return at once, so a
    later set_system_nebula_profile(profile) costs only the texture upload.
    Built tables are cached for the session; a no-op if already built or
    building."""
    _h.system_nebula_prebuild(profile)


def system_nebula_prebuilt(profile: dict) -> bool:
    """True once `profile`'s far-field table is built -- by a prebuild or an
    earlier set_system_nebula_profile. Never blocks; False with the host
    down."""
    return bool(_h.system_nebula_prebuilt(profile))


def set_system_nebula_star(pos: tuple | None) -> None:
    """The system nebula's star centre in RENDER space (relative to the
    floating origin), applied each frame(); None when the viewed set has no
    sun (the pass then lights clumps by the emissive floor only)."""
    _h.set_system_nebula_star(pos)


def set_system_nebula_flashes(flashes: list) -> None:
    """Lightning flashes that light the system-scale nebula's haze and clumps.
    Same shape as set_nebula_godrays: each {"dir": (x,y,z) render-space unit
    vector TOWARD the flash, "intensity": float, "color": (r,g,b)}; up to 4.
    Empty list = none (the pass renders exactly as without the feature)."""
    _h.set_system_nebula_flashes(flashes)


def system_nebula_set_dials(dials: dict) -> None:
    """Set the system-scale nebula's live look dials (developer tuning --
    engine/dev_nebula_dials.py): optional keys lane_size, lane_contrast, g,
    floor, near_range; any key omitted resets that dial to
    the native struct default. A g or floor change rebuilds the far-field
    table when a profile is already uploaded (measured ~7 s for Vesuvi
    (15 rows) on the Debug build, ~0.2 s for 3-row systems; cached per
    session and prebuilt during the warp tunnel)."""
    _h.system_nebula_set_dials(dials)


def system_nebula_dials() -> dict:
    """Current system-scale nebula look dials (empty before init)."""
    return _h.system_nebula_dials()


# ── Minor rocks (docs/superpowers/specs/2026-10-01-minor-rocks-design.md) ──


def minors_add_cloud(desc: dict) -> None:
    """Add (or replace, by id) a minor-rock cloud from a desc dict."""
    _h.minors_add_cloud(desc)


def minors_remove_cloud(id: int) -> None:
    """Remove a minor-rock cloud at once (no fade)."""
    _h.minors_remove_cloud(id)


def minors_detach(id: int, p0, v, t0: float, debris: list) -> None:
    """Turn an instance-anchored cloud free at VIEW-space p0, moving at v."""
    _h.minors_detach(id, p0, v, t0, debris)


def minors_fade_out(id: int, seconds: float) -> None:
    """Fade a cloud out over `seconds` of game time."""
    _h.minors_fade_out(id, seconds)


def minors_set_fragments(family: int, entries: list) -> None:
    """Set a family's [(lod0_handle, lod1_handle, bound_radius_mu), ...]."""
    _h.minors_set_fragments(family, entries)


def minors_set_player(iid) -> None:
    """The InstanceId whose hull box touches minors, or None."""
    _h.minors_set_player(iid)


def minors_set_dials(d: dict) -> None:
    """Set the native minor dials; an omitted key resets to its default."""
    _h.minors_set_dials(d)


def minors_set_enabled(enabled: bool) -> None:
    """Turn the minor-rock step and draw on or off."""
    _h.minors_set_enabled(bool(enabled))


def minors_enabled() -> bool:
    """Whether minor rocks step and draw."""
    return _h.minors_enabled()


def minors_drain_contacts() -> list:
    """Touches since the last drain: [{"point", "radius", "rel_speed"}, ...]."""
    return _h.minors_drain_contacts()


def minors_stats() -> dict:
    """{"clouds", "minors", "drawn", "bins", "draw_calls"} for the last frame."""
    return _h.minors_stats()


def minors_clear() -> None:
    """Drop every cloud, fragment table and pending contact."""
    _h.minors_clear()


# ── Far tier (docs/superpowers/specs/2026-10-01-far-tier-design.md) ──


def far_set_catalogue(entries: list, view_dirs: list) -> None:
    """Catalogue by index: [{"albedo", "normal", "avg_albedo"}, ...] plus the
    impostor bake's view directions; empty atlas paths mean no impostor.
    Optional per entry: "kind", "family", "lod0"/"lod1" model handles and
    "bound_radius_mu" -- a silicate fragment / major with both handles
    streams in the rock-fields near band."""
    _h.far_set_catalogue(entries, view_dirs)


def far_set_rocks(rocks: list) -> None:
    """Flagged rocks: [{"instance", "index", "radius_mu"}, ...]; replaces the list."""
    _h.far_set_rocks(rocks)


def far_set_sources(sources: list) -> None:
    """Disc density sources as DiscSource.to_native() dicts."""
    _h.far_set_sources(sources)


def far_set_frame(system, anchor) -> None:
    """The viewed system (None: none) and view-space origin's system position."""
    _h.far_set_frame(system, anchor)


def far_set_dials(d: dict) -> None:
    """Set the native far dials; an omitted key resets to its default."""
    _h.far_set_dials(d)


def far_set_enabled(enabled: bool) -> None:
    """Turn the far tier's build and draws on or off."""
    _h.far_set_enabled(bool(enabled))


def far_enabled() -> bool:
    """Whether the far tier builds and draws."""
    return _h.far_enabled()


def rock_specks_set_enabled(enabled: bool) -> None:
    """Turn the rock-fields speck band (the near band's large rocks past
    their billboard range as specks) on or off; far_set_enabled still gates
    it."""
    _h.rock_specks_set_enabled(bool(enabled))


def rock_specks_enabled() -> bool:
    """Whether the rock-fields speck band draws."""
    return _h.rock_specks_enabled()


def rock_puffs_set_enabled(enabled: bool) -> None:
    """Turn the rock-fields puffs (a field's far look) on or off;
    far_set_enabled still gates them."""
    _h.rock_puffs_set_enabled(bool(enabled))


def rock_puffs_enabled() -> bool:
    """Whether the rock-fields puffs draw."""
    return _h.rock_puffs_enabled()


def hull_stats() -> dict:
    """{"opaque_instances", "opaque_culled", "opaque_mesh_draws",
    "shadow_instances", "shadow_culled", "shadow_mesh_draws"} for the last
    frame; the opaque half is summed over every camera that frame drew."""
    return _h.hull_stats()


def far_stats() -> dict:
    """{"sources", "rocks", "impostors", "specks", "draw_calls"}, plus the
    near band's {"near_cells", "near_small", "near_large", "near_ghosted",
    "near_meshes", "near_billboards"}; impostors, specks, draw_calls and
    near_meshes / near_billboards summed over the last frame's cameras
    (near_billboards counts only billboards that drew: an atlas that failed
    to load draws none)."""
    return _h.far_stats()


def far_clear() -> None:
    """Drop sources, flagged rocks, frame and the near band's cells and
    contacts (keeps the catalogue)."""
    _h.far_clear()


def far_prefetch_atlases() -> None:
    """Queue every impostor atlas not yet loaded for decoding on worker
    threads (mission load in far_tier, and the warp-tunnel preload): at most
    kMaxAtlasDecodesInFlight workers, which take queued atlases themselves
    until none is left. No GL work; a no-op before the far pass exists."""
    _h.far_prefetch_atlases()


def far_pump_atlas_uploads(max_uploads: int) -> int:
    """Upload at most `max_uploads` prefetched atlases whose decode finished
    (never waits on one) and return how many were still pending (queued,
    decoding, or decoded and not uploaded) at the last frame(). With the
    render thread on that count lags one frame, never early: a prefetch just
    requested reads as at least 1 until the render side has started it."""
    return _h.far_pump_atlas_uploads(int(max_uploads))


def rockfield_drain_contacts() -> list:
    """Player/large near-rock touches since the last drain: [{"point",
    "normal", "rock_centre" (VIEW-space tuples), "rock_radius", "rel_speed",
    "pen", "key" (int; rockfield_rearm)}, ...]."""
    return _h.rockfield_drain_contacts()


def rockfield_rearm(key: int) -> None:
    """Clear one large rock's touch cooldown, so its next touching step
    reports again (scenery_contact rejected its touch for geometry)."""
    _h.rockfield_rearm(int(key))


def rockfield_catalogue_size() -> int:
    """Rocks in the native near catalogue; 0 after a host init (its model
    handles died with the old session)."""
    return _h.rockfield_catalogue_size()


def rockfield_set_player(iid) -> None:
    """The InstanceId the near band streams around and whose hull box meets
    its rocks, or None (streams around the main camera, no contacts). The
    near band's own player -- independent of minors_set_player."""
    _h.rockfield_set_player(iid)


def rockfield_set_shield_inflate(scale: float) -> None:
    """> 0: the player's near-band contact box half extents x this (shields
    up); <= 0: the bare hull box."""
    _h.rockfield_set_shield_inflate(float(scale))


def rockfield_set_promoted(keys) -> None:
    """Large near-rock keys promoted to real objects (rock-promotion): the
    near band draws nothing and reports no contact for them. Replaces the
    list."""
    _h.rockfield_set_promoted(list(keys))


def rockfield_query_large(centre_sys, radius_gu: float, min_radius_gu: float) -> list:
    """Large near rocks (every current source) with radius >= min_radius_gu
    within radius_gu of centre_sys (SYSTEM coords), nearest first: [{"key",
    "pos" (system), "radius", "rock" (catalogue index), "axis", "rate",
    "phase"}, ...]. Includes promoted keys. Camera-independent."""
    return _h.rockfield_query_large(tuple(centre_sys), float(radius_gu), float(min_radius_gu))


def set_nebula_wake(points: list) -> None:
    """Player nebula wake trail points for the additive billboard pass.
    Each: {"pos": (x,y,z), "strength": float, "size": float}. Empty = no wake."""
    _h.set_nebula_wake(points)


def set_nebula_godrays(flashes: list) -> None:
    """God-ray lights: lightning flashes and the star. Each: {"dir": (x,y,z),
    "intensity": float, "color": (r,g,b)}, plus "distance" (render-space GU)
    for a light with a body on screen -- the star; hulls nearer than it
    occlude its shafts. Empty list = no god-rays."""
    _h.set_nebula_godrays(flashes)


def set_hull_discharges(discharges: list) -> None:
    """Active hull electrical discharges for the crackle pass. Each:
    {"world_pos": (x,y,z), "age": float, "life": float, "size": float,
     "color": (r,g,b)}. Empty list = none."""
    _h.set_hull_discharges(discharges)



def set_rim_enabled(enabled: bool) -> None:
    """Toggle the opaque-pass Fresnel rim term. Default: on after init()."""
    _h.rim_set_enabled(enabled)


def set_normal_map_enabled(enabled: bool) -> None:
    """Toggle tangent-space normal mapping on hulls. Default: on after init().

    Inert on stock BC assets, which ship no `_normal` textures at all.
    """
    _h.normal_map_set_enabled(enabled)


def set_normal_map_strength(strength: float) -> None:
    """Scale the normal map's tangent-space xy. 0 == flat, 1 == as authored."""
    _h.normal_map_set_strength(float(strength))


def set_normal_map_flip_green(flip: bool) -> None:
    """Flip the normal map's green channel. Default: on.

    Texture row 0 (v == 0) is always the image's TOP row, so v runs downward
    in image space; flipping green is what makes a standard OpenGL-convention
    (+Y up) authored map render correctly out of the box. Turn off only for a
    map authored to the DirectX convention (-Y).
    """
    _h.normal_map_set_flip_green(flip)


def set_hdr_enabled(enabled: bool) -> None:
    """Toggle the HDR resolve (tonemap+bloom+grade). Default: on after init()."""
    _h.hdr_set_enabled(enabled)


def hdr_lens_flare_enabled() -> bool:
    """Read the Modern Lens Flares toggle (Modern VFX). Default: on."""
    return bool(_h.hdr_lens_flare_enabled())


def set_hdr_lens_flare_enabled(enabled: bool) -> None:
    """Toggle image-based Modern Lens Flares (Modern VFX). Default: on. When on,
    the classic per-sun billboard flares are suppressed by the host loop."""
    _h.hdr_lens_flare_set_enabled(enabled)


def set_hdr_lens_flare_strength_scale(scale: float) -> None:
    """Scale the modern lens flare's strength. Default 0.5 (Camera Realism
    Medium); High sets 1.0."""
    _h.hdr_lens_flare_set_strength_scale(float(scale))


def hdr_lens_flare_strength_scale() -> float:
    """Read the modern lens flare's strength scale. Default 0.5."""
    return float(_h.hdr_lens_flare_strength_scale())


def prefetch_hull_fill(model: int) -> None:
    """Start decoding a hull's fill volume on the native background worker so
    the first cut never loads it synchronously. Never blocks; no-op for an
    unknown handle or empty source. No hasattr guard (see
    set_project_asset_root).
    """
    _h.prefetch_hull_fill(model)


def prefetch_structure_parts(model: int) -> None:
    """Start a hull's structure-part detection (severance's regions) on a
    native worker now, at realize / warp preload, not at its first damaged
    draw. Read from the .sps disk cache when it holds the hull. Never blocks;
    no-op for an unknown handle, an empty source or a glTF rock. No hasattr
    guard (see set_project_asset_root).
    """
    _h.prefetch_structure_parts(model)


def structure_parts_set_cache_root(root) -> None:
    """Where structure-part segmentations are cached on disk
    (paths.structure_parts_cache_root()). Pushed at boot; the native side
    does no disk I/O until it is. No hasattr guard (see
    set_project_asset_root).
    """
    _h.structure_parts_set_cache_root(str(root))


def prewarm_trace_accel(model: int) -> None:
    """Build a loaded model's ray-trace BVH now, so its first trace (a hit
    point, a manual-aim pick, a damage probe) does not pay for it in combat
    (perf-register SIG-039/040: 7.7 ms on a station). No-op for an unknown
    handle. No hasattr guard (see set_project_asset_root).
    """
    _h.prewarm_trace_accel(model)


def hull_source_string(path: str, scale: float) -> str:
    """C++'s assets::hull_source_string: the bare path at scale 1.0, else
    "<path>#s=<scale as float32 %.6g>" -- the exact Model::source string the
    hull-volume caches key on. Never format a scale in Python for a cache
    key: a double %.6g can differ from the float32 one."""
    return str(_h.hull_source_string(str(path), float(scale)))


def set_nonfinite_probe_enabled(enabled: bool, dump_dir: str = "",
                                max_dumps: int = 8) -> None:
    """Toggle the developer NaN/Inf detector on the HDR target.

    Off by default: it inspects every texel and does a synchronous readback.
    Checked each frame BEFORE bloom, because bloom_prefilter.frag sanitises its
    input -- the source of a non-finite value is invisible downstream of it.
    `dump_dir` must be an ABSOLUTE path (GLFW changes the process cwd on macOS);
    empty means count and log but write no PNGs. Enabling resets the counters.
    """
    _h.nonfinite_probe_set_enabled(bool(enabled), str(dump_dir), int(max_dumps))


def nonfinite_probe_enabled() -> bool:
    """True when the non-finite probe is running."""
    return bool(_h.nonfinite_probe_enabled())


def nonfinite_probe_stats() -> dict:
    """Probe counters plus the grid cells flagged on the most recent hit.

    Keys: enabled, frames_probed, frames_flagged, dumps_written, grid_w,
    grid_h, last_cells (list of (x, y), bottom-left origin).
    """
    return dict(_h.nonfinite_probe_stats())


def request_frame_png(path: str) -> None:
    """Write the next finished frame to `path` as a PNG, once (developer
    diagnostics; engine/dev_scripted_run.py's DAUNTLESS_DEV_SCREENSHOT)."""
    fn = getattr(_h, "request_frame_png", None)
    if fn is not None:
        fn(str(path))


def set_shadows_enabled(enabled: bool) -> None:
    """Toggle sun shadow mapping (Modern VFX). Default: on after init()."""
    _h.shadows_set_enabled(enabled)



def set_smaa_enabled(enabled: bool) -> None:
    """Toggle the post-process SMAA 1x pass. Default: on after init()."""
    _h.smaa_set_enabled(enabled)


def set_ambient_gradient(strength: float) -> None:
    """Directional-ambient strength, clamped to [0, 1].

    0 is the stock flat ambient and is byte-identical to the pre-gradient
    renderer. 1 swings ambient from 0 at the antipode to 2x on the
    light-facing side. Defaults to the engine's tuned default, biased high
    for calibration.
    """
    _h.ambient_gradient_set(float(strength))


def ambient_gradient() -> float:
    """Current directional-ambient strength."""
    return float(_h.ambient_gradient_get())


def set_ambient_gradient_enabled(enabled: bool) -> None:
    """Directional ambient on/off, for the Cinematic Lighting master.

    On restores the engine's tuned strength rather than a value passed from
    Python, so that constant has exactly one home and retuning it after a
    live look is a single change in frame.cc.
    """
    _h.ambient_gradient_set_enabled(bool(enabled))


def set_dof_enabled(enabled: bool) -> None:
    """Depth of field on/off. Default off; Camera Realism High turns it on.

    Off means the pass never runs. On is not enough on its own: the pass also
    needs a focused subject (blend > 0 via set_dof_params), so the default
    deep-focus frame stays byte-identical to the pre-DOF renderer.
    """
    _h.dof_set_enabled(bool(enabled))


def dof_enabled() -> bool:
    """Whether depth of field is enabled."""
    return bool(_h.dof_enabled())


def dof_near_bleed() -> bool:
    """Whether the DOF pass's near-field bleed is on (default on). Only the
    cinematic director sets it; read-only here."""
    return bool(_h.dof_near_bleed())


def set_dof_params(focus_gu: float, blend: float,
                   near_strength: float, far_strength: float,
                   far_ceiling: float, max_radius_frac: float,
                   near_sharp_gu: float, near_full_gu: float) -> None:
    """Push this frame's DOF parameters.

    `focus_gu` is the camera-to-subject distance in game units and `blend` the
    0..1 engage ramp; both come from engine.cameras.dof.FocusSolver. The other
    four are lens shape, authored as module constants in that same file so
    retuning them after a live look needs no rebuild.
    """
    _h.dof_set_params(float(focus_gu), float(blend),
                      float(near_strength), float(far_strength),
                      float(far_ceiling), float(max_radius_frac),
                      float(near_sharp_gu), float(near_full_gu))


# ── Cinematic director (_dauntless_host.cinematic) ───────────────────────────
# BRIDGE (cinematic director, spec §6): removed when the camera stack goes native
# The director itself is native (native/src/host/cinematic_bindings.cc); these
# are the only Python callers' way in, from engine/host_loop.py and
# engine/appc/bridge_set.py. Spec docs/superpowers/specs/
# 2026-12-04-cinematic-director-design.md.

def cinematic_frame(player, real_dt: float, alpha: float, interactive: bool,
                    fb_w: int, fb_h: int):
    """Step the director on `player`'s scene (drawn poses at `alpha`;
    `real_dt` the unscaled wall frame time, 0 while paused) and apply its
    renderer state. Returns ((eye), (look point), (up), fov_y radians) in
    the player's set's coordinates, or None (no player, or a row-less or
    untracked one), which restores the renderer."""
    return _h.cinematic.frame(player, float(real_dt), float(alpha),
                              bool(interactive), int(fb_w), int(fb_h))


def cinematic_time_scale() -> float:
    """The game time scale the director wants (1.0 unless its kill shot is
    slowing the game)."""
    return float(_h.cinematic.time_scale())


def cinematic_next_shot() -> None:
    """Cut to a new shot on the director's next frame (F1 again)."""
    _h.cinematic.next_shot()


def cinematic_stop() -> None:
    """Left cinematic mode: restore what the director overrode; the next
    frame starts a fresh shot."""
    _h.cinematic.stop()


def cinematic_reset() -> None:
    """stop(), and a fresh director (mission swap)."""
    _h.cinematic.reset()


def cinematic_letterbox_cover() -> float:
    """The total letterbox cover the director wants while it runs, else 0."""
    return float(_h.cinematic.letterbox_cover())


def set_msaa_samples(samples: int) -> None:
    """Set MSAA sample count for the opaque space pass.

    0 disables MSAA entirely — no multisample buffer is allocated and no
    resolve blit runs, so the frame is byte-identical to the pre-MSAA
    renderer. 2/4/8 are clamped against GL_MAX_SAMPLES when applied, and a
    driver that refuses the allocation silently falls back to 0.
    """
    _h.msaa_set_samples(int(samples))


def max_msaa_samples() -> int:
    """GL_MAX_SAMPLES for the live context — the ceiling the UI offers.

    Requires a current GL context; returns 0 before init().
    """
    return int(_h.msaa_max_samples())


def set_rim_eligible(instance_id: InstanceId, eligible: bool) -> None:
    """Mark a ship-hull instance as eligible for the Fresnel rim term.
    Planets are left ineligible so they don't receive a metallic rim."""
    _h.set_rim_eligible(instance_id, eligible)


# Rim intensity for ships whose hardpoint stats don't author 'SpecularCoef'.
# Must match the Instance::rim_strength default in scenegraph/instance.h.
DEFAULT_RIM_STRENGTH = 0.1


def set_rim_strength(instance_id: InstanceId, strength: float) -> None:
    """Fresnel rim intensity for a rim-eligible instance. Sourced from the
    hardpoint stats' optional 'SpecularCoef' key (via ShipClass.SetSpecularKs);
    ships without one use DEFAULT_RIM_STRENGTH."""
    _h.set_rim_strength(instance_id, float(strength))


def set_instance_rigged(instance_id: InstanceId, rigged: bool) -> None:
    """Flag an instance as carrying an articulation rig: at the identity pose
    (no node overrides) its wear hits are still filed on the part they struck,
    so the damage follows the part when it swings (layered damage phase 4).
    """
    _h.set_instance_rigged(instance_id, bool(rigged))


def set_surface_rock(instance_id: InstanceId, rock: bool) -> None:
    """Mark an instance as rock (rock-class spec §2): craters expose rock,
    no venting, grey-brown debris."""
    _h.set_surface_rock(instance_id, rock)


def set_instance_atmosphere(instance_id: InstanceId, params) -> None:
    """Planet atmosphere (spec 2026-10-07). `params` is None (airless) or an
    engine.planets.atmosphere.Atmosphere."""
    if params is None:
        _h.set_instance_atmosphere(instance_id, None)
        return
    _h.set_instance_atmosphere(instance_id, (tuple(params.color), tuple(params.sunset_color),
                                             params.thickness, params.density, params.limb,
                                             params.intensity, params.mie))


def set_instance_surface(instance_id: InstanceId, params) -> None:
    """Planet surface detail (spec 2026-10-08). `params` is None (no detail)
    or the 8-tuple engine.planets.surface.to_binding produces -- already
    shaped for the native binding, unlike set_instance_atmosphere above."""
    _h.set_instance_surface(instance_id, params)


def planet_detail_target_type() -> int:
    """The planet surface-detail clipmap's current target's Surface.type, or
    0 (none) with no target or no native binding (spec 2026-10-08 §7 dev
    tuning; the "surface" dial group's type-table target)."""
    fn = getattr(_h, "planet_detail_target_type", None)
    return int(fn()) if fn is not None else 0


def get_surface_type_params(surface_type: int) -> dict:
    """The live (dev-tunable) TypeParams for one surface type, as a dict, or
    {} with no native binding."""
    fn = getattr(_h, "get_surface_type_params", None)
    return dict(fn(int(surface_type))) if fn is not None else {}


def set_surface_type_params(surface_type: int, params: dict) -> None:
    """Write named TypeParams fields for one surface type into
    `live_params(type)`; unknown keys raise ValueError. No-op with no native
    binding."""
    fn = getattr(_h, "set_surface_type_params", None)
    if fn is not None:
        fn(int(surface_type), dict(params))


def set_planet_detail_budget(cost: int) -> None:
    """Per-frame bake cost budget for the planet surface-detail clipmap
    (spec default 65536*8). No-op with no native binding."""
    fn = getattr(_h, "set_planet_detail_budget", None)
    if fn is not None:
        fn(int(cost))


def set_planet_detail_debug(on: bool) -> None:
    """Tint the sampled clipmap level (debug visualisation). No-op with no
    native binding."""
    fn = getattr(_h, "set_planet_detail_debug", None)
    if fn is not None:
        fn(bool(on))


def add_sphere_region(instance_id: InstanceId, center, radius: float) -> int:
    """Store a sphere glow region at a hardpoint. center is a 3-tuple in game
    units / body frame; radius in game units. Returns the region index (>=0) or
    -1 on failure. Used for sensor arrays and baked hardpoint spheres; warp and
    impulse volumes are baked cylinders (see engine/appc/subsystem_glow.py)."""
    return _h.add_sphere_region(instance_id, tuple(center), float(radius))


def add_box_region(instance_id: InstanceId, center, half_extents,
                   forward=(0.0, 1.0, 0.0), up=(0.0, 0.0, 1.0)) -> int:
    """Store a box glow region at a hardpoint. center and half_extents are
    3-tuples in game units. `forward`/`up` are a body-space direction basis that
    tilts the box (default identity = body-axis-aligned, byte-identical to the
    legacy 2-arg call). Returns the region index, or -1."""
    return _h.add_box_region(instance_id, tuple(center), tuple(half_extents),
                             tuple(forward), tuple(up))


def clear_glow_regions(instance_id: InstanceId) -> None:
    """Deactivate every glow region on an instance, so they can be
    re-registered. Used by the SPV's Save refresh (host_loop.
    refresh_ship_glow); regions otherwise register once, at spawn."""
    _h.clear_glow_regions(instance_id)


def add_cylinder_region(instance_id: InstanceId, center, axis, radius: float,
                        length: float) -> int:
    """Store a cylinder glow region from center along axis (unit dir) for
    length, radius wide (all game units / body frame; aft=0, fore=length).
    Returns the region index (>=0) or -1 on failure."""
    return _h.add_cylinder_region(instance_id, tuple(center), tuple(axis),
                                  float(radius), float(length))


def set_glow_region_dim(instance_id: InstanceId, region_index: int,
                        dim_target: float, disable_time: float,
                        flicker: float) -> None:
    """Update a glow region's dim target [0,1], last state-change edge time
    (game-time secs; <0 = healthy), and flicker flag (1 = disabled/continuous
    flicker, 0 = solid settle)."""
    _h.set_glow_region_dim(instance_id, int(region_index),
                           float(dim_target), float(disable_time), float(flicker))


def set_glow_region_gain(instance_id: InstanceId, region_index: int,
                         gain: float, gate_axis=(0.0, 0.0, 0.0)) -> None:
    """Update a glow region's brightness gain. 1.0 = untouched; >1 brightens the
    glow inside the region (impulse engine power/speed) and feeds HDR bloom.
    `gate_axis` (model-space direction, 0 = none) restricts the boost to faces
    whose normal points along it — used to glow only the aft impulse faces."""
    _h.set_glow_region_gain(instance_id, int(region_index), float(gain),
                            tuple(gate_axis))


def set_glow_region_impulse(instance_id: InstanceId, region_index: int,
                            start_frac: float, target_frac: float, t0: float,
                            powered: bool, gate_axis=(0.0, 0.0, 0.0)) -> None:
    """Drive a glow region's gain from the impulse throttle. The renderer eases
    `start_frac` (the eased throttle at game time `t0`) toward `target_frac`
    and adds the slow pulse itself at upload, from the glow flicker's game
    clock -- so this is pushed only when one of the inputs changes, not every
    frame. `powered=False` pins the gain to 1.0. `gate_axis` as
    set_glow_region_gain. A later set_glow_region_gain on the region replaces
    this with a plain gain."""
    _h.set_glow_region_impulse(instance_id, int(region_index),
                               float(start_frac), float(target_frac),
                               float(t0), bool(powered), tuple(gate_axis))


# ── Shield pass ─────────────────────────────────────────────────────────────

def model_aabb(model: int) -> Tuple[Tuple[float, float, float],
                                     Tuple[float, float, float]]:
    """Return (center, half_extents) of a loaded model's CPU-side vertex
    union. Used by engine.shields to size the shield bubble."""
    return _h.model_aabb(model)


def model_bounds(model: int) -> List[Tuple[float, float, float, float]]:
    """Return [(cx, cy, cz, radius), ...] — the model's authored per-shape
    bounding spheres, composed through the node hierarchy into model space.

    The pieces a hull is actually made of. A single model-wide bound cannot
    express a CONCAVE hull, which is why a ship sitting in a starbase's docking
    bay reads as inside the station; engine.appc.hull_bounds caches these per
    ship so collision can descend them instead.

    MUST be listed in the name table at the top of this module as well as
    defined here. This façade only re-exports what it names, so a binding that
    exists on _h but is missing from the list is invisible to callers -- and a
    caller written to degrade gracefully when the binding is absent then
    degrades silently and permanently, which is exactly how the per-shape
    bounds shipped inert.
    """
    return _h.model_bounds(model)


def shield_register(instance_id: InstanceId, mode: int, decay_seconds: float,
                    default_color: Tuple[float, float, float, float],
                    aabb_center: Tuple[float, float, float],
                    aabb_half_extents: Tuple[float, float, float]) -> None:
    """Register a ship's shield state with the render pass. mode=0 ellipsoid,
    mode=1 skin. default_color is the ShieldGlowColor RGBA the renderer
    substitutes when shield_hit is called with rgba=(0,0,0,0)."""
    _h.shield_register(instance_id, mode, decay_seconds, default_color,
                       aabb_center, aabb_half_extents)


def shield_unregister(instance_id: InstanceId) -> None:
    """Remove a ship's shield state. No-op if unregistered."""
    _h.shield_unregister(instance_id)


def shield_hit(instance_id: InstanceId,
               point: Tuple[float, float, float],
               rgba: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
               intensity: float = 1.0) -> None:
    """Push a shield-hit flash for the given ship at a world-space point.
    rgba=(0,0,0,0) substitutes the ship's default ShieldGlowColor.

    The native binding takes the point RELATIVE TO THE INSTANCE'S
    TRANSLATION (the floating render origin); it is formed here in doubles.
    A stale instance drops the hit. The subtraction is host_io's, shared."""
    from engine.host_io import _instance_relative
    rel = _instance_relative(instance_id, point, host=_h)
    if rel is None:
        return
    _h.shield_hit(instance_id, rel, rgba, intensity)


# ── Bridge view ─────────────────────────────────────────────────────────────

def create_bridge_instance(model: int) -> InstanceId:
    """Like create_instance but tags the new instance for the bridge pass."""
    return _h.create_bridge_instance(model)


def create_comm_instance(model: int) -> InstanceId:
    """Like create_instance but tags the new instance for the comm pass."""
    return _h.create_comm_instance(model)


def set_comm_set_id(iid: "InstanceId", set_id: int) -> None:
    """Tag a comm-pass instance with a set id for active-set filtering."""
    _h.set_comm_set_id(iid, set_id)


def assemble_officer(body_nif: str, head_nif: str,
                     body_tex=None, head_tex=None,
                     placement_nif=None, sample_at_start: bool = False,
                     face_images=None) -> int:
    """SP3: compose a bridge officer from a body NIF + head NIF (head grafted
    onto the body's 'Bip01 Head' bone), overriding the body/head Base textures,
    and load placement_nif's clip into the composed model's animations[0].
    Returns a ModelHandle. The caller plays the clip via set_instance_animation.

    face_images (optional): {slot: tga_path} lip-sync face textures, slots
    'a'/'e'/'u'/'blink1'/'blink2'/'eyesclosed'; uploaded for set_officer_face.
    """
    return _h.assemble_officer(body_nif, head_nif, body_tex, head_tex,
                               placement_nif, sample_at_start,
                               face_images or {})


def set_officer_face(iid: InstanceId, slot_a: str, slot_b: str, mix: float) -> None:
    """Lip-sync: blend an officer's head face texture between two slots by mix.
    Slots: 'neutral','a','e','u','blink1','blink2','eyesclosed'. No-op without
    an engine/renderer (hasattr-guarded), mirroring the other r.* wrappers."""
    if hasattr(_h, "set_officer_face"):
        _h.set_officer_face(iid, slot_a, slot_b, float(mix))


def set_officer_jaw(iid: InstanceId, openness: float) -> None:
    """Lip-sync: drive an officer's jaw-bone openness (0.0 closed..1.0 open).
    No-op without an engine/renderer (hasattr-guarded), mirroring the other
    r.* wrappers."""
    if hasattr(_h, "set_officer_jaw"):
        _h.set_officer_jaw(iid, float(openness))


def add_officer_hit_sway(iid: InstanceId, dir_x: float, dir_y: float,
                         peak_deg: float, delay_s: float, rise_s: float,
                         settle_s: float) -> None:
    """Add a hit-sway impulse to a bridge officer. No-op without an
    engine/renderer (hasattr-guarded), mirroring set_officer_jaw."""
    if hasattr(_h, "add_officer_hit_sway"):
        _h.add_officer_hit_sway(iid, float(dir_x), float(dir_y),
                                float(peak_deg), float(delay_s),
                                float(rise_s), float(settle_s))


def load_instance_clip(iid: InstanceId, nif_path: str) -> int:
    """Append a NIF's animation clips to this officer instance's model.

    Returns the first new clip index (>= 1; index 0 is the placement clip baked
    at assemble_officer time), or -1 on failure (bad iid, unreadable NIF, NIF
    has no clips). Idempotent: repeated calls with the same path return the same
    index without re-appending, so the Task-5 controller can call this freely
    on every gesture start without unbounded model growth. Officer models are
    per-instance (assemble_officer never dedupes), so this never bleeds across
    characters.
    """
    return _h.load_instance_clip(iid, nif_path)


def set_instance_animation(iid: InstanceId, clip_index: int,
                           loop: bool = False,
                           sample_at_start: bool = False) -> None:
    """SP2: play model.animations[clip_index] on this instance through the GPU
    bone palette. loop=False plays once and holds the last frame;
    sample_at_start holds frame 0 instead (for move-from-station clips)."""
    _h.set_instance_animation(iid, clip_index, loop, sample_at_start)


def set_instance_rest_pose(iid: InstanceId, clip_index: int,
                           at_start: bool = False) -> None:
    """Freeze an officer at its static placement (rest) pose. at_start holds
    frame 0 (move-from-station clips); otherwise the last frame (stand/seated
    clips). Faithful to the SDK's TGAnimPosition — no play-through."""
    _h.set_instance_rest_pose(iid, clip_index, at_start)


def restore_rest_pose(iid: InstanceId) -> None:
    """Snap the instance back to its stored rest pose (AT_DEFAULT)."""
    _h.restore_rest_pose(iid)


def play_instance_idle(iid: InstanceId, clip_index: int) -> None:
    """Loop a layered idle (breathing) over the officer's rest pose: the idle
    clip drives the body, the placement supplies the root. Loops until a gesture
    or restore_rest_pose replaces it."""
    _h.play_instance_idle(iid, clip_index)


def play_instance_gesture(iid: InstanceId, clip_index: int) -> None:
    """Play a transient gesture/reaction clip layered over the officer's rest
    pose (root + un-animated bones stay at the station; only gesture-tracked
    bones move). Plays once and holds the last frame until restore_rest_pose."""
    _h.play_instance_gesture(iid, clip_index)


def play_instance_walk(iid: InstanceId, clip_index: int) -> None:
    """Play a full clip with root motion applied (non-layered): the clip's baked
    Bip01 root translation moves the character across the set (turbolift walk-on).
    Plays once and settles at the last frame — unlike play_instance_gesture, which
    anchors the root at the placement pose."""
    _h.play_instance_walk(iid, clip_index)


def play_instance_node_anim(iid: InstanceId, clip_index: int,
                            loop: bool = False, reverse: bool = False) -> None:
    """Play a non-skinned instance's embedded clip on its node hierarchy
    (bridge doors). No-op without the host binding (headless)."""
    fn = getattr(_h, "play_instance_node_anim", None)
    if fn is not None:
        fn(iid, clip_index, loop, reverse)


def play_instance_node_clip(iid: InstanceId, path: str,
                            loop: bool = False, reverse: bool = False) -> None:
    """Play an external NIF clip on a non-skinned instance's node hierarchy
    (chair turn). No-op without the host binding (headless)."""
    fn = getattr(_h, "play_instance_node_clip", None)
    if fn is not None:
        fn(iid, path, loop, reverse)


def stop_instance_node_anim(iid: InstanceId) -> None:
    """Clear any bridge-node clip + overrides on this instance."""
    fn = getattr(_h, "stop_instance_node_anim", None)
    if fn is not None:
        fn(iid)


def instance_node_world(iid: InstanceId, node_name: str,
                        animated: bool = True):
    """16 floats (row-major) of the named node's world transform, or None."""
    fn = getattr(_h, "instance_node_world", None)
    return fn(iid, node_name, animated) if fn is not None else None


def instance_surface_points(iid: InstanceId, drawn: bool = False):
    """World-space sample of the instance model's hull surface points (spread
    across the hull) for VFX anchoring. Returns a list of (x,y,z), or [].
    On the SIM pose (phase 3a); `drawn=True` samples the drawn hull."""
    fn = getattr(_h, "instance_surface_points", None)
    r = fn(iid, drawn=drawn) if fn is not None else None
    return r if r else []


def load_animation_clips(path: str) -> list:
    """Parse a NIF's keyframe controllers into animation clips.

    Returns [{"name": str, "duration": float, "tracks": [...]}] where each
    track is {"node": str, "translation": [(t,x,y,z), ...],
    "rotation": [(t,x,y,z,w), ...]}. Used to drive the bridge camera
    walk-on cutscene (see engine/bridge_cutscene.py)."""
    return _h.load_animation_clips(path)


def set_bridge_camera(eye: Tuple[float, float, float],
                      target: Tuple[float, float, float],
                      up: Tuple[float, float, float],
                      fov_y_rad: float, near: float, far: float) -> None:
    """Set the bridge pass camera. No-op until bridge_pass_set_enabled(True)."""
    _h.set_bridge_camera(eye, target, up, fov_y_rad, near, far)


def bridge_pass_set_enabled(enabled: bool) -> None:
    """Enable or disable the bridge render pass."""
    _h.bridge_pass_set_enabled(enabled)


def set_viewscreen_model(handle: int) -> None:
    """Register which loaded model handle is the bridge viewscreen surface, so
    the bridge pass binds the RTT feed texture there. No-op until
    set_viewscreen_enabled(True)."""
    _h.set_viewscreen_model(handle)


def set_viewscreen_off_texture(path: str) -> None:
    """Set the texture drawn on the viewscreen while the RTT feed is off (BC's
    ViewScreenObject.SetOffTexture — the mission loading screen). Absolute path;
    "" clears it, leaving the panel on the NIF's own material."""
    _h.set_viewscreen_off_texture(path)


def set_viewscreen_enabled(on: bool) -> None:
    """Enable/disable the viewscreen render-to-texture feed. When on (and in
    bridge view), the renderer renders the forward space scene into the
    offscreen target and maps it onto the viewscreen instance."""
    _h.set_viewscreen_enabled(on)


def set_viewscreen_comm_source(set_id, eye, target, up, fov_y_rad, near, far) -> None:
    """Configure the comm viewscreen feed to render a remote set through the
    given camera parameters."""
    _h.set_viewscreen_comm_source(set_id, eye, target, up, fov_y_rad, near, far)


def clear_viewscreen_comm_source() -> None:
    """Disable the comm viewscreen feed, returning to the space view."""
    _h.clear_viewscreen_comm_source()


def set_viewscreen_scene_source(eye, target, up, fov_y_rad, near, far) -> None:
    """Render the live exterior scene into the viewscreen RTT through the given
    camera (ViewscreenZoomTarget). Takes precedence over the forward feed; the
    comm source still wins over this. Game units; column-vector convention."""
    _h.set_viewscreen_scene_source(eye, target, up, fov_y_rad, near, far)


def clear_viewscreen_scene_source() -> None:
    """Disable the scene source, returning the viewscreen to the forward feed."""
    _h.clear_viewscreen_scene_source()


def set_viewscreen_target_instance(iid) -> None:
    """The viewscreen feed's target hull (an InstanceId), or -1 for none. On the
    viewscreen render only this hull draws decks and rooms behind its holes;
    every other hull's holes are painted as far wreckage."""
    _h.set_viewscreen_target_instance(iid)


def set_viewscreen_static_source(paths) -> None:
    """Register the noise texture frames (absolute paths) for the viewscreen
    static overlay. Idempotent on the native side (cached by path)."""
    _h.set_viewscreen_static_source(paths)


def set_viewscreen_bars(name, detail, dot_rgb) -> None:
    """Show the top-left target readout (affiliation dot + name, then the
    detail line) on the viewscreen target feed. `dot_rgb` is 0-255 ints;
    drawn into the RTT on the scene feed only, text always white."""
    _h.set_viewscreen_bars(name, detail, dot_rgb)


def clear_viewscreen_bars() -> None:
    """Hide the viewscreen target readout."""
    _h.clear_viewscreen_bars()


def set_viewscreen_static(on, intensity) -> None:
    """Enable/disable the viewscreen static overlay and set this frame's
    intensity (0..1). Composited over the comm/forward feed in the RTT."""
    _h.set_viewscreen_static(on, intensity)


def set_viewscreen_brightness(b) -> None:
    """Multiplier (0..1) applied to the viewscreen content for the
    ViewOn/ViewOff fade. 1.0 = full brightness (no fade)."""
    _h.set_viewscreen_brightness(b)


def consume_mouse_delta() -> Tuple[float, float]:
    """Return (dx, dy) accumulated cursor motion in pixels since the last
    call. Reset on each call. GLFW raw mode while cursor is locked."""
    return _h.consume_mouse_delta()


def set_cursor_locked(locked: bool) -> None:
    """Lock the cursor (hidden + raw deltas) or release it."""
    _h.set_cursor_locked(locked)


# ── CEF overlay ─────────────────────────────────────────────────────────────

def cef_initialize(view_width: int, view_height: int, html_path: str,
                   device_scale_factor: float = 1.0) -> bool:
    """Initialise the CEF overlay browser. Idempotent; returns True on success.

    ``device_scale_factor`` should match the GL framebuffer's DPR
    (framebuffer_size / window_size). On Retina that's typically 2.0;
    on non-Retina it's 1.0. CEF then renders the bitmap at view_size *
    dsf so the composite pass can blit 1:1 without bilinear upscaling.
    """
    return _h.cef_initialize(view_width, view_height, html_path,
                             device_scale_factor=device_scale_factor)


def cef_pump() -> None:
    """Run one iteration of CEF's message loop. Call once per frame."""
    _h.cef_pump()


def cef_composite() -> None:
    """Blit the latest CEF bitmap over the current framebuffer."""
    _h.cef_composite()


def cef_shutdown() -> None:
    """Tear down CEF. Call before the GL context is destroyed."""
    _h.cef_shutdown()


def cef_toggle_devtools() -> None:
    """Open or close the DevTools window for the overlay browser."""
    _h.cef_toggle_devtools()


def cef_devtools_open() -> bool:
    """True while the overlay browser's DevTools window is open."""
    return bool(_h.cef_devtools_open())


def cef_reload() -> None:
    """Reload the overlay browser's current document."""
    _h.cef_reload()


# ── Ship Property Viewer ─────────────────────────────────────────────────────

def set_hologram_ship(instance_id: InstanceId,
                      color=(0.30, 0.62, 1.0),
                      opacity_facing: float = 0.20,
                      opacity_grazing: float = 0.70) -> None:
    """Draw the given render instance as a translucent Fresnel hologram.

    instance_id is the InstanceId of the ship's render instance.
    color is the RGB tint (r, g, b) in [0, 1].
    opacity_facing and opacity_grazing control the Fresnel ramp endpoints:
    faces aligned with the camera get opacity_facing (0.20 = 80% transparent),
    faces perpendicular get opacity_grazing (0.70 = 30% transparent).
    """
    _h.set_hologram_ship(instance_id, tuple(color),
                         float(opacity_facing), float(opacity_grazing))


def clear_hologram_ship() -> None:
    """Deactivate the hologram overlay. Takes effect next frame()."""
    _h.clear_hologram_ship()


# ── Running lights (docs/superpowers/specs/2026-10-14-ship-running-lights-design.md) ──

def set_running_lights(iid, lights, phase: float) -> None:
    """A ship's running lights, sent once at spawn (running-lights spec §4.3).
    `lights` is a list of 9-tuples (px,py,pz, r,g,b, size, period, duration),
    body frame, unscaled GU. An empty list removes the ship."""
    _h.set_running_lights(iid, [tuple(float(v) for v in l) for l in lights],
                          float(phase))


def set_running_light_levels(levels) -> None:
    """Per-frame (instance_id, level) brightness; unlisted ships draw dark."""
    _h.set_running_light_levels([(iid, float(lv)) for iid, lv in levels])


def set_plating_params(params) -> None:
    """SPIKE: hull-plating layer params, slot order per plating_dials."""
    _h.set_plating_params([float(v) for v in params])


def plating_param_defaults() -> List[float]:
    """The kParamCount shipped plating params (frame.cc's g_params
    initializer), never the live ones."""
    return [float(v) for v in _h.plating_param_defaults()]


def set_interior_near_gu(gu: float) -> None:
    """Rooms near distance for the main view (InteriorPolicy::near_gu).
    Developer Options -> "Hull damage" only."""
    _h.set_interior_near_gu(float(gu))


def interior_near_gu() -> float:
    return float(_h.interior_near_gu())


def interior_near_gu_default() -> float:
    return float(_h.interior_near_gu_default())


def set_running_light_dials(size_gu_per_radius: float, min_px: float,
                            intensity: float) -> None:
    _h.set_running_light_dials(float(size_gu_per_radius), float(min_px),
                               float(intensity))


def running_lights_set_enabled(enabled: bool) -> None:
    _h.running_lights_set_enabled(bool(enabled))


def running_lights_enabled() -> bool:
    return bool(_h.running_lights_enabled())


def running_light_count() -> int:
    return int(_h.running_light_count())


# ── Cloak refraction ─────────────────────────────────────────────────────────

def set_cloak_ships(ships) -> None:
    """Set the cloaking ships drawn as refractive shells this frame.

    ``ships`` is a list of ``(instance_id, frac)`` where ``frac`` in [0, 1] is
    cloak progress (0 = visible, 1 = fully cloaked). The pass bends and
    chromatically disperses the scene behind each hull. An empty list draws
    none. No-op on a stale binary that predates the binding."""
    fn = getattr(_h, "set_cloak_ships", None)
    if fn is None:
        return
    fn([(iid, float(frac)) for iid, frac in ships])


def set_cloak_dials(strength: float = 0.04, dispersion: float = 0.50,
                    tint=(0.20, 0.85, 0.55), opacity_floor: float = 0.10,
                    opacity_ceiling: float = 0.50, shimmer_amp: float = 0.010,
                    shimmer_speed: float = 6.0, vertex_wobble: float = 0.05,
                    normal_bias: float = 1.0) -> None:
    """Live-tune the cloak. ``strength`` = max screen-space refraction offset,
    ``dispersion`` = prism split, ``tint`` = rim glow (r,g,b). The cloaked hull
    keeps its textures with the glow map keying opacity between ``opacity_floor``
    (dark hull) and ``opacity_ceiling`` (glowing surfaces). ``shimmer_amp`` /
    ``shimmer_speed`` drive an animated screen-space wobble; ``vertex_wobble``
    (game units) displaces the silhouette; ``normal_bias`` in [0,1] weights the
    refraction toward grazing surfaces. No-op on a stale binary."""
    fn = getattr(_h, "set_cloak_dials", None)
    if fn is None:
        return
    fn(float(strength), float(dispersion), tuple(tint), float(opacity_floor),
       float(opacity_ceiling), float(shimmer_amp), float(shimmer_speed),
       float(vertex_wobble), float(normal_bias))


def set_subsystem_pins(pins: list) -> None:
    """Set the subsystem pin billboard list.

    pins: list of (world_pos:(x, y, z), icon_id:int, highlighted:bool).
    Applied each frame().
    """
    _h.set_subsystem_pins(pins)


def clear_subsystem_pins() -> None:
    """Clear all subsystem pin billboards. Takes effect next frame()."""
    _h.clear_subsystem_pins()


def set_spv_overlay_beams(beams: list) -> None:
    """Set the Ship Property Viewer phaser strip/arc overlay beams.

    `beams` is a list of PhaserBeamDescriptor dicts (engine.ui.phaser_overlay).
    No-ops silently if the host binding is unavailable (headless / pre-rebuild).
    """
    fn = getattr(_h, "set_spv_overlay_beams", None)
    if fn is not None:
        fn(beams)


def clear_spv_overlay_beams() -> None:
    """Clear the SPV phaser overlay beams. Takes effect next frame()."""
    fn = getattr(_h, "clear_spv_overlay_beams", None)
    if fn is not None:
        fn()


def set_debug_cylinders(cylinders: list) -> None:
    """Set the world-space debug wireframe cylinders (SPV glow-region overlay).

    `cylinders` is a list of dicts — center, axis, radius, length, color —
    built by engine.ui.glow_region_overlay. Rendered depth-test-off in
    viewer_mode only. No-ops silently if the host binding is unavailable
    (headless / pre-rebuild).
    """
    fn = getattr(_h, "set_debug_cylinders", None)
    if fn is not None:
        fn(cylinders)


def clear_debug_cylinders() -> None:
    """Clear the debug wireframe cylinders. Takes effect next frame()."""
    fn = getattr(_h, "clear_debug_cylinders", None)
    if fn is not None:
        fn()


def set_debug_boxes(boxes: list) -> None:
    """Set the world-space debug wireframe boxes (SPV glow-region overlay).

    `boxes` is a list of dicts — center, ex, ey, ez, color — built by
    engine.ui.glow_region_overlay for Box glow regions. Rendered
    depth-test-off in viewer_mode only. No-ops silently if the host binding
    is unavailable (headless / pre-rebuild).
    """
    fn = getattr(_h, "set_debug_boxes", None)
    if fn is not None:
        fn(boxes)


def clear_debug_boxes() -> None:
    """Clear the debug wireframe boxes. Takes effect next frame()."""
    fn = getattr(_h, "clear_debug_boxes", None)
    if fn is not None:
        fn()


def set_debug_spheres(spheres: list) -> None:
    """Set the world-space debug wireframe spheres (SPV selected-subsystem
    volume). `spheres` is a list of dicts — center, radius, color. Rendered
    depth-test-off in viewer_mode only. No-ops if the binding is unavailable."""
    fn = getattr(_h, "set_debug_spheres", None)
    if fn is not None:
        fn(spheres)


def clear_debug_spheres() -> None:
    """Clear the debug wireframe spheres. Takes effect next frame()."""
    fn = getattr(_h, "clear_debug_spheres", None)
    if fn is not None:
        fn()


def set_debug_cones(cones: list) -> None:
    """Set the world-space debug wireframe cones (SPV cone light-emitter
    overlay). `cones` is a list of dicts — apex, axis, radius (X), radius_y
    (Y, defaults to radius for a circular cone), up (world-space, orients
    the elliptical cross-section; if omitted, defaults to the native
    DebugCone struct default (0,1,0) — the SPV overlay always supplies its
    own ship-rotated up, so this binding-level default is moot for that
    caller), length, color. Rendered depth-test-off in viewer_mode only.
    No-ops if the binding is unavailable (headless / pre-rebuild)."""
    fn = getattr(_h, "set_debug_cones", None)
    if fn is not None:
        fn(cones)


def clear_debug_cones() -> None:
    """Clear the debug wireframe cones. Takes effect next frame()."""
    fn = getattr(_h, "clear_debug_cones", None)
    if fn is not None:
        fn()


def set_transform_gizmo(origin, ax, ay, az, length, highlight, handle_kind=0) -> None:
    """Set the Ship Property Viewer transform gizmo (three coloured arrows).

    `origin` and each axis (`ax`/`ay`/`az`) are 3-float tuples; `highlight`
    is 0/1/2 to brighten that axis or -1 for none. `handle_kind` is 0 for
    cone tips (Move) or 1 for cube tips (Scale). Rendered depth-test-off
    in viewer_mode only. No-ops silently if the host binding is unavailable
    (headless / pre-rebuild).
    """
    fn = getattr(_h, "set_transform_gizmo", None)
    if fn is not None:
        fn(origin, ax, ay, az, float(length), int(highlight), int(handle_kind))


def clear_transform_gizmo() -> None:
    """Hide the transform gizmo. Takes effect next frame()."""
    fn = getattr(_h, "clear_transform_gizmo", None)
    if fn is not None:
        fn()


def set_target_reticle(payload) -> None:
    """Feed the target reticle pass from a target_reticle.TargetReticlePayload.

    No-ops silently if the host binding is unavailable (headless tests).
    """
    fn = getattr(_h, "set_target_reticle", None)
    if fn is None:
        return
    fn(payload.visible, payload.ship_center, payload.ship_radius,
       payload.subtarget_pos, payload.bar_alignment)


def clear_target_reticle() -> None:
    """Hide the target reticle. Takes effect next frame()."""
    fn = getattr(_h, "clear_target_reticle", None)
    if fn is not None:
        fn()


def set_reticle_text(payload) -> None:
    """Push the reticle text overlay state (a build_reticle_text dict) to CEF.

    Reuses the existing cef_execute_javascript binding (present in both the
    CEF and no-CEF build configs); no-ops silently when unavailable (headless).
    """
    import json as _json
    fn = getattr(_h, "cef_execute_javascript", None)
    if fn is None:
        return
    fn("setReticleText(" + _json.dumps(payload) + ");")


def clear_reticle_text() -> None:
    """Hide the reticle text overlay. Takes effect next CEF pump."""
    fn = getattr(_h, "cef_execute_javascript", None)
    if fn is not None:
        fn('setReticleText({"visible": false});')


def set_hologram_only_mode(enabled: bool, bg=(0.0, 0.0, 0.0)) -> None:
    """When enabled, frame() clears to bg (r, g, b) and skips the space scene
    and bridge pass, drawing only the hologram + subsystem pins."""
    _h.set_hologram_only_mode(bool(enabled), tuple(bg))


def set_spv_hull_mode(enabled: bool) -> None:
    """Ship Property Viewer render mode. When enabled, the active hologram ship
    is drawn with its real hull textures instead of the Fresnel hologram.
    Default False = hologram."""
    _h.set_spv_hull_mode(bool(enabled))


def get_instance_bounds(instance_id: InstanceId):
    """World-space bounding sphere of an instance's model as
    (cx, cy, cz, radius), or None if the instance/model is not resolvable."""
    return _h.get_instance_bounds(instance_id)


def get_instance_head_center(instance_id: InstanceId):
    """World-space centre (cx, cy, cz) of a posed character's HEAD (vertices
    bound to 'Bip01 Head'), or the full skinned centre if there's no head bone,
    or None if unskinned / not yet posed. The officer zoom look-at point.
    Unlike get_instance_bounds (static AABB x instance world transform), this
    applies the bone palette — a bridge officer sits at an identity instance
    transform with their station offset baked into the palette."""
    return _h.get_instance_head_center(instance_id)
