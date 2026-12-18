// native/src/host/packet_checksum.h
//
// The frame packet's checksum (render-thread spec §7 stage 5):
// a test switch that proves the draw reads only what main put in the packet.
//
// DAUNTLESS_RENDER_CHECKSUM=1, read once by init() (publish.cc
// configure_packet_checksum_from_env), makes build_packet record
// packet_checksum(*pkt) in FramePacket::checksum on main, and render_packet
// recompute it on the render side over the world it draws, before it draws
// and again on its way out (PacketChecksumCheck): main runs its whole next
// tick during the draw, so most writes into shared state land between the
// two. A packet whose records differ from build_packet's either time counts
// a mismatch, read on main as profiler_frame("render")["checksum_mismatch"]
// ("checksum_mismatch_during_draw": of those, the ones that matched as the
// draw began; "checksum_checked": packets compared). Unset, build_packet
// records nothing and render_packet compares nothing: one relaxed load and
// one optional test per frame.
//
// What it hashes (FNV-1a 64), above all what the packet SHARES with main:
//  - every alive instance's decal ring and hull-damage store (Cow blocks),
//    the rock speck and puff instance lists (shared_ptr<const vector>), and
//    the models (shared_ptr<const Model>: pointer identity and counts, in
//    handle order);
//  - the values copied in: the views (not draw_now or the CEF frame: publish
//    sets them after build_packet), the DOF, every alive instance's id,
//    model handle, visibility, pass, matrix and bone palette; the shields
//    (instance-id order); the rest of the rock fields; every per-frame
//    vector; the scene settings member by member, the string and vector ones
//    included, decal overrides in key order.
// A type pod() is given must be trivially copyable (static_assert); the
// deliberate skips are listed at the end of packet_checksum. Maps are hashed
// in sorted key order, never hash order.
//
// The hash is over this packet's bytes, compared with itself: two packets
// with equal records may hash apart (padding), which the check never
// compares. Header-only, no GL, no globals (host_tests).
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <string>
#include <type_traits>
#include <vector>

#include <assets/decal_override.h>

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
    /// A trivially copyable value's bytes. Anything else is a compile error:
    /// hash its members, or skip it in the list at packet_checksum's end.
    template <class T>
    void pod(const T& v) noexcept {
        static_assert(std::is_trivially_copyable_v<T>,
                      "packet_checksum: hash this type's members, or list it as a skip");
        bytes(&v, sizeof(T));
    }
    /// A vector of trivially copyable elements: its size, then their bytes.
    template <class T>
    void elements(const std::vector<T>& v) noexcept {
        static_assert(std::is_trivially_copyable_v<T>,
                      "packet_checksum: use object_bytes for this element type");
        size(v.size());
        if (!v.empty()) bytes(v.data(), v.size() * sizeof(T));
    }
    /// A vector of elements that hold a std::string (the VFX descriptors):
    /// its size, then each element's OBJECT bytes. A short string sits in
    /// the object; a long one's heap text is not followed (its pointer is
    /// hashed). Positions, colours and sizes are all covered.
    template <class T>
    void object_bytes(const std::vector<T>& v) noexcept {
        size(v.size());
        if (!v.empty()) bytes(v.data(), v.size() * sizeof(T));
    }
    void str(const std::string& v) noexcept {
        size(v.size());
        bytes(v.data(), v.size());
    }
    void size(std::uint64_t n) noexcept { bytes(&n, sizeof n); }
    std::uint64_t value() const noexcept { return h_; }

private:
    std::uint64_t h_ = 0xcbf29ce484222325ull;
};

/// An unordered map's keys in ascending order (never hash order).
template <class Map, class Less>
std::vector<typename Map::key_type> sorted_keys(const Map& m, Less less) {
    std::vector<typename Map::key_type> keys;
    keys.reserve(m.size());
    for (const auto& kv : m) keys.push_back(kv.first);
    std::sort(keys.begin(), keys.end(), less);
    return keys;
}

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

    f.pod(pkt.dof);

    // The scene. The decal ring and the hull-damage store are SHARED with
    // main (Cow, copy-on-write): their blocks are hashed through the
    // packet's pointer, so a write main made without cloning shows here.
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
        f.pod(inst.decals.get().slots());
        const scenegraph::HullDamageStore& hd = inst.hull_damage.get();
        f.pod(hd.revision());
        f.bytes(hd.records().data(), hd.records().size_bytes());
    });
    f.pod(alive);

    // The models, SHARED with main's model table, in handle order: which
    // model (pointer identity) and its draw-relevant shape (counts). Not the
    // vectors' contents (built once at load; GL names inside are written by
    // the render side's upload jobs) and not `animations` (main only, never
    // read by the draw: reading it here would race main's writes).
    for (const auto h : sorted_keys(pkt.models, std::less<>{})) {
        const auto& m = pkt.models.at(h);
        f.pod(h);
        const auto ptr = reinterpret_cast<std::uintptr_t>(m.get());
        f.pod(ptr);
        if (!m) continue;
        f.size(m->nodes.size());
        f.size(m->meshes.size());
        f.size(m->textures.size());
        f.size(m->materials.size());
        f.size(m->decals.size());
        f.size(m->texture_animations.size());
    }

    // Shields, copied: every state in instance-id order.
    {
        std::vector<scenegraph::InstanceId> ids;
        for (const auto& kv : pkt.shields) ids.push_back(kv.first);
        std::sort(ids.begin(), ids.end(), [](const auto& a, const auto& b) {
            return a.index != b.index ? a.index < b.index : a.generation < b.generation;
        });
        f.size(ids.size());
        for (const auto& id : ids) {
            f.pod(id);
            f.pod(*pkt.shields.find(id));
        }
    }

    // Rock fields. The speck and puff instance lists are SHARED with main
    // (shared_ptr<const vector>): hashed through the packet's pointer.
    {
        const renderer::RockFieldsDraw& r = pkt.rocks;
        const auto& mi = r.minors;
        f.pod(mi.stepped);
        f.pod(mi.dials);
        f.pod(mi.specks_on);
        f.pod(mi.speck_p_min);
        f.size(mi.fragments.size());
        for (const int fam : sorted_keys(mi.fragments, std::less<>{})) {
            f.pod(fam);
            f.elements(mi.fragments.at(fam));
        }
        f.elements(mi.minors);
        const auto& fa = r.far;
        f.pod(fa.dials);
        f.elements(fa.catalogue);
        f.elements(fa.views.dirs);
        f.pod(fa.views.grid);
        f.elements(fa.rocks);
        f.pod(fa.anchor);
        f.pod(r.near_built);
        f.size(r.near.meshes.size());
        for (const auto& b : r.near.meshes) {
            f.pod(b.family);
            f.pod(b.slot);
            f.pod(b.lod);
            f.elements(b.items);
        }
        for (const auto* bins : {&r.near.billboards, &r.near.billboards_fading}) {
            f.size(bins->size());
            for (const auto& b : *bins) {
                f.pod(b.rock);
                f.elements(b.items);
            }
        }
        f.pod(r.near.mesh_count);
        f.pod(r.near.billboard_count);
        f.pod(r.near.billboard_fading_count);
        f.pod(r.near_lod0_pixel_radius);
        f.pod(r.specks.hidden);
        f.pod(r.specks.version);
        f.size(r.specks.instances ? 1 : 0);
        if (r.specks.instances) f.elements(*r.specks.instances);
        f.pod(r.specks.origin_sys);
        f.pod(r.specks.dials);
        f.pod(r.speck_in_gu);
        f.pod(r.speck_in_fade_gu);
        f.pod(r.puffs.version);
        f.size(r.puffs.instances ? 1 : 0);
        if (r.puffs.instances) f.elements(*r.puffs.instances);
        f.pod(r.puffs.origin_sys);
        f.pod(r.puffs.dials);
        f.elements(r.near_small_frags);
        f.elements(r.near_large_frags);
        f.pod(r.far_catalogue_serial);
    }

    // Per-frame vectors (copied or moved): plain elements, or the object
    // bytes of descriptors that hold a std::string.
    f.object_bytes(pkt.suns);
    f.elements(pkt.dust_planets);
    f.object_bytes(pkt.nebulae);
    f.elements(pkt.nebula_wake);
    f.elements(pkt.nebula_godrays);
    f.elements(pkt.hull_discharges);
    f.object_bytes(pkt.lens_flares);
    f.object_bytes(pkt.backdrops);
    f.elements(pkt.dynamic_lights);
    f.object_bytes(pkt.particle_emitters);
    f.object_bytes(pkt.torpedoes);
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

    // Scene settings, member by member.
    const renderer::SceneSettings& s = pkt.settings;
    f.pod(s.toggles);
    f.pod(s.lighting);
    f.pod(s.bridge_lighting);
    f.pod(s.bridge.alert_ambient_scale);
    f.pod(s.bridge.alert_ambient_tint);
    f.pod(s.bridge.alert_level);
    f.pod(s.bridge.quality);
    f.pod(s.bridge.ao_tuning);
    f.pod(s.bridge.debug_view);
    f.pod(s.bridge.highlight_model);
    f.pod(s.bridge.highlight_selected);
    f.pod(s.bridge.highlight_hover);
    f.pod(s.bridge.probe_origin);
    f.pod(s.bridge.probe_scales);
    f.pod(s.bridge.probe_tints);
    f.pod(s.bridge.wall_time);
    f.pod(s.bridge.viewscreen_model);
    f.str(s.bridge.viewscreen_off_texture);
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
    f.pod(s.viewscreen_bars.visible);
    f.str(s.viewscreen_bars.name);
    f.str(s.viewscreen_bars.detail);
    f.pod(s.viewscreen_bars.dot_rgb);
    f.pod(s.hologram_ship);
    f.pod(s.transform_gizmo);
    f.pod(s.target_reticle);
    f.pod(s.starmap_scene.enabled);
    f.pod(s.starmap_scene.viewport);
    f.object_bytes(s.starmap_scene.discs);
    f.object_bytes(s.starmap_scene.lines);
    f.object_bytes(s.starmap_scene.points);
    f.object_bytes(s.starmap_scene.brackets);
    f.object_bytes(s.starmap_scene.starclouds);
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
    f.pod(s.system_nebula.has_profile);
    f.pod(s.system_nebula.has_star);
    f.pod(s.system_nebula.star);
    f.elements(s.system_nebula.flashes);
    f.pod(s.system_nebula.dials);
    f.pod(s.system_nebula.look);
    f.pod(s.system_nebula.k_sys);
    f.pod(s.system_nebula.cloud_rgb);
    f.pod(s.system_nebula.star_rgb);
    f.pod(s.minors_enabled);
    f.pod(s.far_enabled);
    f.pod(s.rock_specks_enabled);
    f.pod(s.rock_puffs_enabled);
    f.pod(s.msaa_samples);
    f.pod(s.smaa_enabled);
    f.pod(s.nfprobe_enabled);
    f.str(s.nfprobe_dump_dir);
    f.pod(s.nfprobe_max_dumps);
    f.pod(s.sky_rebake_serial);
    f.pod(s.history_reset_serial);
    f.pod(s.nfprobe_counter_reset_serial);
    f.size(s.decal_overrides.size());
    for (const auto key : sorted_keys(s.decal_overrides, std::less<>{})) {
        const assets::DecalOverride& o = s.decal_overrides.at(key);
        f.pod(key);
        f.object_bytes(o.decals);
        f.object_bytes(o.textures);
        f.elements(o.mesh_masks);
    }

    // Deliberately NOT hashed:
    //  - draw_now, cef: publish sets them after build_packet;
    //  - requests: one-shot flags the draw consumes (FrameRequests), copied;
    //  - running_lights (RunningLightStore): a per-instance map, copied; its
    //    draw-relevant positions are rebuilt per frame by the pass;
    //  - Instance members beyond those above (atmosphere, surface, glow,
    //    faces, node overrides, breach events, ...): value copies in the
    //    snapshot, the same class as the matrix this already hashes;
    //  - the models' vector CONTENTS and `animations` (see above).
    return f.value();
}

/// The draw's check of one packet (render_packet): the recorded checksum
/// against the packet as the draw begins and again as it ends. Main runs its
/// whole next tick while this packet draws, so a write main makes into
/// something the packet still shares lands in that window and shows only in
/// the second hash.
struct PacketChecksumResult {
    bool before_ok = true;
    bool after_ok = true;
};
class PacketChecksumCheck {
public:
    PacketChecksumCheck(const renderer::FramePacket& pkt, const scenegraph::World& world)
        : pkt_(pkt), world_(world),
          before_ok_(packet_checksum(pkt, world) == pkt.checksum.value_or(0)) {}
    PacketChecksumResult finish() const {
        return {before_ok_, packet_checksum(pkt_, world_) == pkt_.checksum.value_or(0)};
    }

private:
    const renderer::FramePacket& pkt_;
    const scenegraph::World& world_;
    bool before_ok_;
};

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
/// render_packet: one recorded packet compared, before and after its draw.
/// Any thread.
void note_packet_checksum(PacketChecksumResult result) noexcept;

struct PacketChecksumCounts {
    std::uint64_t checked = 0;
    /// Packets whose records differed from build_packet's, before or after
    /// the draw.
    std::uint64_t mismatches = 0;
    /// Of those, the ones that matched as the draw began: main wrote while
    /// the packet was being drawn.
    std::uint64_t mismatches_during_draw = 0;
};
/// The counts since init (main reads them for profiler_frame("render")).
PacketChecksumCounts packet_checksum_counts() noexcept;

}  // namespace dauntless::host
