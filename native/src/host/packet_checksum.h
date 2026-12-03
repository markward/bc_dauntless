// native/src/host/packet_checksum.h
//
// The frame packet's checksum (render-thread spec §7 stage 5, plan Task 10):
// a test switch that proves the draw reads only what main put in the packet.
//
// DAUNTLESS_RENDER_CHECKSUM=1, read once by init() (publish.cc
// configure_packet_checksum_from_env), makes build_packet record
// packet_checksum(*pkt) in FramePacket::checksum on main, and render_packet
// recompute it on the render side over the world it is about to draw, before
// it draws. A packet whose records changed between the two (something main
// wrote while the render thread held the packet: an alias into main-side
// state) counts a mismatch, read on main as
// profiler_frame("render")["checksum_mismatch"] (and "checksum_checked", the
// packets compared). Unset, build_packet records nothing and render_packet
// compares nothing: the cost is one relaxed load per frame.
//
// What it hashes (FNV-1a 64):
//  - the views: serial, framebuffer size, `now` and dt, cameras, render
//    origin, space view, viewscreen size. Not draw_now or the CEF frame:
//    publish sets those after build_packet;
//  - the world it is GIVEN (the packet's snapshot on main, the world the
//    draw reads on the render side): every alive instance's id, model
//    handle, visibility, pass, world matrix and bone palette;
//  - every per-frame vector: its size and its elements' bytes. An element
//    holding a std::string hashes the string object's own bytes (short
//    strings inline; a long string's heap text is not followed), so the
//    positions, colours and sizes are covered;
//  - the SceneSettings members that are trivially copyable (toggles,
//    lighting, flags, dials, serials) and BridgeSettings' POD members.
//
// The hash is over this packet's bytes, compared with itself: two packets
// with equal records may hash apart (padding), which the check never
// compares. Header-only, no GL, no globals (host_tests).
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <type_traits>
#include <vector>

#include <renderer/frame_packet.h>

namespace dauntless::host {

/// FNV-1a 64 over raw bytes.
class Fnv1a64 {
public:
    void bytes(const void* p, std::size_t n) noexcept {
        const auto* b = static_cast<const unsigned char*>(p);
        for (std::size_t i = 0; i < n; ++i) {
            h_ ^= b[i];
            h_ *= 0x100000001b3ull;
        }
    }
    /// A trivially copyable value's bytes; anything else hashes nothing (the
    /// "members that are POD" rule; see the header comment).
    template <class T>
    void pod(const T& v) noexcept {
        if constexpr (std::is_trivially_copyable_v<T>) bytes(&v, sizeof(T));
    }
    /// A vector's size, then its elements' object bytes (any element type).
    template <class T>
    void elements(const std::vector<T>& v) noexcept {
        const std::uint64_t n = v.size();
        bytes(&n, sizeof n);
        if (n != 0) bytes(v.data(), v.size() * sizeof(T));
    }
    std::uint64_t value() const noexcept { return h_; }

private:
    std::uint64_t h_ = 0xcbf29ce484222325ull;
};

/// The packet's draw records, with `world` standing for its scene: the
/// packet's own snapshot on main, the world the draw reads on the render
/// side.
inline std::uint64_t packet_checksum(const renderer::FramePacket& pkt,
                                     const scenegraph::World& world) {
    Fnv1a64 f;
    // Views.
    f.pod(pkt.serial);
    f.pod(pkt.fb_w);
    f.pod(pkt.fb_h);
    f.pod(pkt.now);
    f.pod(pkt.dt);
    f.pod(pkt.camera);
    f.pod(pkt.bridge_camera);
    f.pod(pkt.render_origin);
    f.pod(pkt.device_scale);
    f.pod(pkt.space_view);
    f.pod(pkt.space_camera);
    f.pod(pkt.space_target_h);
    f.pod(pkt.viewscreen_w);
    f.pod(pkt.viewscreen_h);

    // The scene.
    f.pod(world.render_origin());
    std::uint64_t alive = 0;
    world.for_each_alive([&](const scenegraph::Instance& inst) {
        ++alive;
        f.pod(inst.id.index);
        f.pod(inst.id.generation);
        f.pod(inst.model_handle);
        f.pod(inst.visible);
        f.pod(inst.pass);
        f.pod(inst.world);
        f.elements(inst.bone_palette);
    });
    f.pod(alive);

    // Per-frame vectors.
    f.elements(pkt.suns);
    f.elements(pkt.dust_planets);
    f.elements(pkt.nebulae);
    f.elements(pkt.nebula_wake);
    f.elements(pkt.nebula_godrays);
    f.elements(pkt.hull_discharges);
    f.elements(pkt.lens_flares);
    f.elements(pkt.backdrops);
    f.elements(pkt.dynamic_lights);
    f.elements(pkt.particle_emitters);
    f.elements(pkt.torpedoes);
    f.elements(pkt.phaser_beams);
    f.elements(pkt.tractor_beams);
    f.elements(pkt.shockwaves);
    f.elements(pkt.warp_in_flashes);
    f.elements(pkt.hit_vfx);
    f.elements(pkt.cloak_ships);
    f.elements(pkt.spv_overlay_beams);
    f.elements(pkt.subsystem_pins);
    f.elements(pkt.debug_cylinders);
    f.elements(pkt.debug_boxes);
    f.elements(pkt.debug_spheres);
    f.elements(pkt.debug_cones);

    // Scene settings: the trivially copyable members.
    const renderer::SceneSettings& s = pkt.settings;
    f.pod(s.toggles);
    f.pod(s.lighting);
    f.pod(s.bridge_lighting);
    f.pod(s.bridge.alert_ambient_scale);
    f.pod(s.bridge.alert_level);
    f.pod(s.bridge.quality);
    f.pod(s.bridge.ao_tuning);
    f.pod(s.bridge.debug_view);
    f.pod(s.bridge.highlight_model);
    f.pod(s.bridge.highlight_selected);
    f.pod(s.bridge.highlight_hover);
    f.pod(s.bridge.probe_origin);
    f.pod(s.bridge.probe_scales);
    f.pod(s.bridge.wall_time);
    f.pod(s.bridge.viewscreen_model);
    f.pod(s.bridge.viewscreen_brightness);
    f.pod(s.bridge.pbr_enabled);
    f.pod(s.hologram_only_mode);
    f.pod(s.bridge_pass_enabled);
    f.pod(s.viewscreen_enabled);
    f.pod(s.spv_hull_mode);
    f.pod(s.hologram_bg);
    f.pod(s.comm_source);
    f.pod(s.scene_source);
    f.pod(s.viewscreen_target);
    f.pod(s.viewscreen_static);
    f.pod(s.viewscreen_bars);
    f.pod(s.hologram_ship);
    f.pod(s.transform_gizmo);
    f.pod(s.target_reticle);
    f.pod(s.starmap_scene);
    f.pod(s.starmap_camera);
    f.pod(s.letterbox_covered);
    f.pod(s.decal_game_time);
    f.pod(s.interior_near_gu);
    f.pod(s.dust_profile);
    f.pod(s.dust_enabled);
    f.pod(s.dof_enabled);
    f.pod(s.warp_in_flash_params);
    f.pod(s.running_lights_enabled);
    f.pod(s.running_light_dials);
    f.pod(s.cloak);
    f.pod(s.system_nebula);
    f.pod(s.minors_enabled);
    f.pod(s.far_enabled);
    f.pod(s.rock_specks_enabled);
    f.pod(s.rock_puffs_enabled);
    f.pod(s.msaa_samples);
    f.pod(s.smaa_enabled);
    f.pod(s.nfprobe_enabled);
    f.pod(s.nfprobe_max_dumps);
    f.pod(s.sky_rebake_serial);
    f.pod(s.history_reset_serial);
    f.pod(s.nfprobe_counter_reset_serial);
    return f.value();
}

/// The packet's checksum over its own snapshot (build_packet's).
inline std::uint64_t packet_checksum(const renderer::FramePacket& pkt) {
    return packet_checksum(pkt, pkt.world);
}

// The switch and the render side's counts (defined in publish.cc).

/// init(): read DAUNTLESS_RENDER_CHECKSUM ("1" = on) once and zero the
/// counts. Main, with no render thread running.
void configure_packet_checksum_from_env();
/// True when build_packet records checksums (the switch, as init read it).
bool packet_checksum_enabled() noexcept;
/// render_packet: one recorded packet compared (`match` = the recomputed
/// checksum equalled the recorded one). Any thread.
void note_packet_checksum(bool match) noexcept;

struct PacketChecksumCounts {
    std::uint64_t checked = 0;
    std::uint64_t mismatches = 0;
};
/// The counts since init (main reads them for profiler_frame("render")).
PacketChecksumCounts packet_checksum_counts() noexcept;

}  // namespace dauntless::host
