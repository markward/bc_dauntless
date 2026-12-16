// native/src/renderer/include/renderer/scene_settings.h
//
// Every scalar, toggle, dial and small descriptor the draw reads that Python
// sets through a binding (render-thread spec 6.3 "Scene settings"). Main
// owns one (dauntless::host::globals::g_settings; its setters
// write it); build_packet copies it into FramePacket::settings, and the draw
// reads only that copy.
//
// Two fields keep their main-side home in the renderer (frame.cc), because
// renderer gtests and renderer code set them with no host: the render
// toggles (RenderToggles, the dauntless_* namespaces, read deep inside the
// passes) and the instance decal overrides (set_instance_decal_override).
// Their getters answer from the packet's copy while a draw runs on the
// calling thread (ScopedDrawSettings), from main's storage otherwise.
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include <glm/glm.hpp>

#include <assets/decal_override.h>
#include <renderer/bridge_ao_pass.h>
#include <renderer/bridge_probe_schedule.h>
#include <renderer/bridge_quality.h>
#include <renderer/cloak_pass.h>
#include <renderer/frame.h>
#include <renderer/gizmo_pass.h>
#include <renderer/hologram_pass.h>
#include <renderer/hull_interior_policy.h>
#include <renderer/lighting.h>
#include <renderer/nebula_atmosphere.h>
#include <renderer/nebula_godray_pass.h>
#include <renderer/plating_damage.h>
#include <renderer/running_light_store.h>
#include <renderer/starmap_pass.h>
#include <renderer/system_nebula_pass.h>
#include <renderer/target_reticle_pass.h>
#include <renderer/viewscreen_bars_pass.h>
#include <renderer/warp_in_flash_shape.h>
#include <scenegraph/camera.h>
#include <scenegraph/instance.h>

namespace renderer {

/// The dauntless_* toggle namespaces of frame.cc, as one value. Defaults are
/// the shipped ones (frame.cc's comments say why each is what it is).
/// Main's home: frame.cc.
struct RenderToggles {
    bool normal_map = true;
    float normal_strength = 1.0f;
    bool normal_flip_green = true;
    bool nan_debug = false;
    bool rim = true;
    bool hdr = true;
    bool hdr_lens_flare = true;
    float hdr_lens_flare_strength = 0.5f;
    bool shadows = true;
    float ambient_gradient = 0.8f;
    bool procedural_sky = true;
    bool filmic = true;
    bool volumetric_nebulae = true;
    bool nebula_lightning = true;
    bool motion_blur = true;
    float warp_streak = 0.0f;
    float warp_flash = 0.0f;
    glm::vec3 warp_travel{0.0f, 1.0f, 0.0f};
    float dash = 0.0f;
    /// dauntless_procedural_sky::star_scale (the cinematic director's long
    /// lens; 1 = the baked cubemap sky).
    float star_scale = 1.0f;
    /// dauntless_plating::g_params (hull plating dials).
    std::array<float, plating::kParamCount> plating{};
};

/// The viewscreen's comm feed: a comm set drawn from its own camera.
struct ViewscreenComm {
    bool active = false;
    std::uint32_t set_id = 0;
    scenegraph::Camera cam;
};

/// The viewscreen's scene feed: the space scene from a chosen camera.
struct ViewscreenScene {
    bool active = false;
    scenegraph::Camera cam;
};

/// The static / "snow" overlay over the viewscreen feed.
struct ViewscreenStatic {
    bool on = false;
    float intensity = 0.0f;
};

/// The bridge pass's settings (bridge lighting, alert, AO, probes, viewscreen
/// look, editor overlays). The pass applies them at the start of each draw
/// (BridgePass::apply_settings).
struct BridgeSettings {
    float alert_ambient_scale = 1.0f;
    /// Colour of the main bridge view's ambient for the shown status (white =
    /// none): ambient x scale x tint.
    glm::vec3 alert_ambient_tint{1.0f};
    int alert_level = 0;
    BridgeQuality quality = kDefaultBridgeQuality;
    BridgeAoTuning ao_tuning;
    int debug_view = 0;
    unsigned long long highlight_model = 0;
    int highlight_selected = -1;
    int highlight_hover = -1;
    glm::vec3 probe_origin{0.0f};
    std::array<float, kBridgeStates> probe_scales{1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    /// Ambient colour each state's base probe is captured with (white = none).
    std::array<glm::vec3, kBridgeStates> probe_tints{
        glm::vec3{1.0f}, glm::vec3{1.0f}, glm::vec3{1.0f}, glm::vec3{1.0f},
        glm::vec3{1.0f}};
    double wall_time = 0.0;
    unsigned long long viewscreen_model = 0;
    std::string viewscreen_off_texture;
    float viewscreen_brightness = 1.0f;
    bool pbr_enabled = true;
};

struct SceneSettings {
    RenderToggles toggles;

    // ── Lighting ─────────────────────────────────────────────────────────
    Lighting lighting;
    Lighting bridge_lighting;
    BridgeSettings bridge;

    // ── Which views draw ─────────────────────────────────────────────────
    bool hologram_only_mode = false;
    bool bridge_pass_enabled = false;
    bool viewscreen_enabled = false;
    bool spv_hull_mode = false;
    glm::vec3 hologram_bg{0.0f};

    // ── Viewscreen ───────────────────────────────────────────────────────
    ViewscreenComm comm_source;
    ViewscreenScene scene_source;
    std::optional<scenegraph::InstanceId> viewscreen_target;
    ViewscreenStatic viewscreen_static;
    ViewscreenBars viewscreen_bars;

    // ── Overlays ─────────────────────────────────────────────────────────
    HologramShip hologram_ship;
    GizmoPass::Gizmo transform_gizmo;
    TargetReticle target_reticle;
    StarMapScene starmap_scene;
    scenegraph::Camera starmap_camera;
    float letterbox_covered = 0.0f;

    // ── Space scene ──────────────────────────────────────────────────────
    float decal_game_time = 0.0f;
    float interior_near_gu = InteriorPolicy{}.near_gu;
    float dust_profile = 0.0f;
    bool dust_enabled = true;
    bool dof_enabled = false;
    WarpInFlashParams warp_in_flash_params;
    bool running_lights_enabled = true;
    RunningLightDials running_light_dials;
    CloakDials cloak;
    SystemNebulaDrawState system_nebula;
    bool minors_enabled = true;
    bool far_enabled = true;
    bool rock_specks_enabled = true;
    bool rock_puffs_enabled = true;

    // ── Post ─────────────────────────────────────────────────────────────
    int msaa_samples = 0;
    bool smaa_enabled = true;

    // ── Developer non-finite probe ───────────────────────────────────────
    bool nfprobe_enabled = false;
    std::string nfprobe_dump_dir;
    int nfprobe_max_dumps = 8;

    // ── Requests to the render side, as serials main bumps and the draw
    //    applies once each. They stay serials rather than one-shot
    //    FrameRequests (frame_packet.h) because main compares them with the
    //    draw's applied copy: frame_state_debug reports "as the next draw
    //    will find it", and the non-finite counters' mirror waits until the
    //    draw has applied main's latest reset (host_bindings.cc publish). ──
    std::uint64_t sky_rebake_serial = 0;      // set_backdrops changed the sky
    std::uint64_t history_reset_serial = 0;   // reset_render_origin: drop motion history
    std::uint64_t nfprobe_counter_reset_serial = 0;   // the probe was (re)enabled

    /// Per-instance hull-decal overrides (set_instance_decals), keyed by the
    /// full InstanceId (index << 32 | generation). Main's home: frame.cc.
    std::unordered_map<std::uint64_t, assets::DecalOverride> decal_overrides;
};

/// The settings of the draw running on THIS thread, or nullptr outside one.
/// The toggle getters and instance_decal_override read through it.
const SceneSettings* draw_settings() noexcept;

/// Installs `s` as this thread's draw settings for its lifetime (the draw,
/// render_packet). Nests: the previous value is restored on destruction.
/// Pass nullptr to step outside a draw (main-side work called from inside
/// one, e.g. the inline CEF pump).
class ScopedDrawSettings {
public:
    explicit ScopedDrawSettings(const SceneSettings* s) noexcept;
    ~ScopedDrawSettings();
    ScopedDrawSettings(const ScopedDrawSettings&) = delete;
    ScopedDrawSettings& operator=(const ScopedDrawSettings&) = delete;

private:
    const SceneSettings* prev_;
};

/// Copy main's renderer-side settings (frame.cc storage: the toggles, the
/// plating dials, the instance decal overrides) into `out`, for build_packet.
void snapshot_renderer_settings(SceneSettings& out);

}  // namespace renderer
