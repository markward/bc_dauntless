// native/src/scenegraph/include/scenegraph/instance.h
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <unordered_map>
#include <vector>
#include <glm/glm.hpp>
#include <glm/gtc/quaternion.hpp>
#include "scenegraph/breach_events.h"
#include "scenegraph/cow.h"
#include "scenegraph/damage_decals.h"
#include "scenegraph/hull_damage.h"

namespace scenegraph {

using ModelHandle = std::uint64_t;  // Opaque key into the asset cache.

struct InstanceId {
    std::uint32_t index = 0;
    std::uint32_t generation = 0;
    bool operator==(const InstanceId&) const = default;
};

/// Which renderer pass an instance is drawn in.
/// - Space: ships, planets, suns, dust, backdrops (default).
/// - Bridge: the bridge interior geometry, drawn after a depth clear.
/// - Comm: comm/remote-set geometry (starbase viewscreens, hailing faces),
///   drawn by the comm render branch for the active comm set only.
enum class Pass : std::uint8_t { Space = 0, Bridge = 1, Comm = 2 };

struct Instance {
    ModelHandle model_handle = 0;

    /// RENDER-space world matrix — what every pass reads. Written ONLY by
    /// World (resolve_render_space / the set_world_transform family) as
    /// [world_linear | float(world_translation_d − origin)], where origin is
    /// the render origin for a Space-pass instance and zero for Bridge/Comm.
    /// Never assign it directly: the next resolve_render_space rebuilds it
    /// from the two fields below and would silently undo the write.
    glm::mat4 world{1.0f};

    /// The pose's source of truth, split so the large part never meets a
    /// float before the render origin has been subtracted from it.
    /// world_linear: rotation·scale (float — bounded, precision is fine).
    /// world_translation_d: VIEW-space translation, in double.
    glm::mat3  world_linear{1.0f};
    glm::dvec3 world_translation_d{0.0};

    /// Transform-store binding (dauntless::TransformStore slot + uniform
    /// scale). When xform_index >= 0 the host recomposes `world` from the
    /// store at the top of every frame, so the object's position/rotation
    /// never crosses into Python just to be handed back as sixteen floats.
    /// xform_index < 0 = unbound: `world` is whatever was last pushed via
    /// set_world_transform (bridge geometry, officers, node-anim couplings and
    /// every render-interpolated ship still take that path).
    int           xform_index = -1;
    std::uint32_t xform_generation = 0;
    // double, not float: compose_world_matrix multiplies this by the store's
    // double-precision rotation and rounds to float only once, at the end —
    // matching engine/host_loop.py:_world_matrix_from. A float here would
    // round the scale before the multiply instead of after.
    double        xform_scale = 1.0;

    /// SIM source (native motion phase 3a): the store slot, uniform scale and
    /// per-set VIEW offset of the object's simulation pose. Gameplay point
    /// queries (host_bindings.cc hit_pose_of) compose from it instead of the
    /// drawn world_linear/world_translation_d, which may be interpolated.
    /// sim_xform_index < 0 = none: those queries read the drawn pose.
    int           sim_xform_index = -1;
    std::uint32_t sim_xform_generation = 0;
    double        sim_scale = 1.0;
    glm::dvec3    sim_view_offset{0.0};

    /// Native render interpolation (phase 3c, host_bindings.cc g_interp).
    /// interp_track: the frame-end capture snapshots this instance's sim
    /// source. interp_compose: interp_compose(alpha) draws it at its drawn
    /// pose (cleared by any explicit push or store binding: they win).
    /// interp_live: drawn from the live store pose instead of the lerp (the
    /// manually flown player).
    bool interp_track = false;
    bool interp_compose = false;
    bool interp_live = false;

    bool visible = true;
    Pass pass = Pass::Space;

    /// Which comm/remote set this instance belongs to (0 = none). Lets the
    /// comm render branch draw only the viewscreen's active set when several
    /// comm sets are realized at once.
    std::uint32_t comm_set_id = 0;

    /// True for ship hulls; gates the opaque-pass Fresnel rim term so it
    /// applies to hulls only. Planets share the opaque shader but must
    /// not receive a metallic rim — they default false. See `atmosphere`
    /// below for the planet-atmosphere effect's own per-instance params.
    bool rim_eligible = false;

    /// Fresnel rim intensity for rim_eligible instances. Authored per-ship
    /// by the hardpoint stats' 'SpecularCoef' key; ships without one keep
    /// this default.
    float rim_strength = 0.1f;

    /// True for rocks (RockClass, rock-class spec §2): craters expose rock,
    /// no venting, grey-brown debris. Default false.
    bool surface_is_rock = false;

    float far_fade = 0.0f;  // far tier: 0 = mesh, 1 = skip, between = dithered (far-tier spec §3)

    /// Scales the ship's self-illumination (material emissive + glow map) at
    /// draw time. 1.0 = normal; 0.0 = no self-light, used for destroyed ships
    /// so a dead hull goes dark in space (diffuse-lit, specular, and rim
    /// terms are unaffected, so the hull stays visible).
    float emissive_scale = 1.0f;

    /// Planet atmosphere (spec 2026-10-07): a thin scattering shell drawn
    /// around a planet instance. Disabled (enabled = false) by default, so
    /// an un-configured instance renders byte-identically to before this
    /// field existed. Colours are linear RGB; thickness is a fraction of the
    /// planet's radius.
    struct Atmosphere {
        bool      enabled = false;
        glm::vec3 color{1.0f};          // linear
        glm::vec3 sunset_color{1.0f};   // linear
        float     thickness = 0.0f;     // fraction of radius
        float     density = 0.0f;
        float     limb = 0.0f;
        // Shell-HALO brightness multiplier only (not the surface limb term
        // above): the shader's in-scatter saturates at ~0.06 against a sun
        // colour of ~1 at the lit limb, far under the lit surface, so the
        // halo is invisible after tonemapping without this. Default 9.0
        // matches engine.planets.atmosphere.Atmosphere's own default.
        float     intensity = 9.0f;
        // Grey Mie forward-lobe strength (sigma * mie in every channel).
        // Default 0.2 matches engine.planets.atmosphere.Atmosphere's.
        float     mie = 0.2f;
    };
    Atmosphere atmosphere;

    /// Planet surface detail (spec 2026-10-08). type 0 = none (default), so an
    /// un-configured instance renders byte-identically.
    struct Surface {
        int           type = 0;            // planet_detail::SurfaceType
        glm::vec3     ocean{0.0f};         // linear
        bool          has_ocean = false;
        float         ocean_tol = 0.15f;
        float         strength = 1.0f;
        float         albedo = 1.0f;
        float         scale = 1.0f;
        std::uint32_t seed = 0;
    };
    Surface surface;

    /// Per-instance skinning palette (world_pose * inverse_bind per bone).
    /// Empty = the renderer falls back to the model's bind pose. Set by the
    /// placement system; SP2 rewrites it per frame. Runtime state, not saved.
    std::vector<glm::mat4> bone_palette;

    /// Per-instance officer FACE override (lip-sync). When face_active, the
    /// bridge sub-pass blends the HEAD meshes' base texture between the face
    /// textures in slots face_slot_a and face_slot_b by face_mix (0 = a,
    /// 1 = b). A slot is an index into the model's Model::textures (the value
    /// Model::face_textures maps a slot name to), resolved to a GL id at draw
    /// time; -1 (or a texture with no GL name) falls back to the head's own
    /// base texture (= neutral), so ("neutral","neutral",0) renders
    /// byte-identically to the un-overridden head. Off (face_active=false) for
    /// every officer that never speaks. Runtime state, never serialized.
    bool  face_active = false;
    int   face_slot_a = -1;  // Model::textures index; -1 = neutral
    int   face_slot_b = -1;  // Model::textures index; -1 = neutral
    float face_mix    = 0.0f;

    /// Per-instance officer JAW override (lip-sync). When jaw_active, the
    /// bridge sub-pass rotates the "Bip01 Ponytail1" bone by jaw_openness
    /// (0 = closed/rest, 1 = fully open). Runtime state, never serialized.
    bool  jaw_active = false;
    float jaw_openness = 0.0f;   // 0 = closed (rest), 1 = fully open

    /// Officer hit sway: up to two overlapping procedural leans composed onto
    /// the spine/neck/head bones (renderer/hit_sway.h). peak_rad == 0 marks an
    /// empty slot. Times are on the officer animation clock. Runtime only.
    struct HitSwayNudge {
        float dir_x = 0, dir_y = 0;   // unit lean direction, model XY
        float peak_rad = 0;
        double start = 0;
        float rise_s = 0.15f;
        float settle_s = 1.0f;
    };
    std::array<HitSwayNudge, 2> hit_sway{};
    /// The cached palette carries a sway lean: re-pose once more after the
    /// last nudge expires so it relaxes back instead of latching.
    bool hit_sway_posed = false;

    /// Per-instance node-local overrides for NON-SKINNED instances:
    /// node_index -> replacement local_transform. Empty = every node uses its
    /// model's static local (byte-identical to the un-animated render).
    ///
    /// TWO independent writers, on disjoint instances in practice:
    ///   - `set_instance_node_transform` / `set_instance_node_hidden`
    ///     (host_bindings.cc) — ship articulation (BoP wings) and
    ///     appendage severance, called from Python per part per tick. A
    ///     severed part's override is the ZERO matrix: compose_node_worlds
    ///     chains parent_world * local, so the whole subtree collapses to a
    ///     point and its triangles rasterize nothing.
    ///   - the bridge-node animation store (`BridgeNodeAnimStore::sample`,
    ///     host_bindings.cc) — REPLACES the whole map each frame for bridge
    ///     clip playback (chairs, doors, lifts).
    ///
    /// Consulted by every pass that draws a hull mesh, not just the bridge
    /// walk: the opaque hull draw and the plating mark (`draw_model`,
    /// frame.cc), the shadow depth pre-pass, cloak, hologram and hull
    /// interior passes (each via `draw_model_positions_only` /
    /// `compose_node_worlds`), and `walk_bridge_meshes` (bridge_pass.cc). A
    /// pass that draws a hull and skips this map draws an articulated or
    /// severed part at its REST pose instead of its live one. Runtime state,
    /// never serialized.
    std::unordered_map<int, glm::mat4> node_overrides;

    /// The ship has an articulation rig (set_instance_rigged, from both
    /// realize sites in host_loop). The identity pose CLEARS node_overrides,
    /// so a rigged hull at rest has no overrides and still needs its hits
    /// filed on the part they struck (layered damage phase 4 §2.1: the wear
    /// bindings attribute in rest space then). Runtime state, never
    /// serialized.
    bool rigged = false;

    /// ── Per-channel skeletal animation (BC TGAnimBlender-faithful) ──────────
    /// One channel per skeleton bone. clip_index < 0 = unbound: the bone shows
    /// its rest local (SkeletalAnim::rest_locals) or, without a rest pose, the
    /// skeleton bind local. Channels are (re)bound per bone by
    /// renderer::bind_clip via BC's exact case-sensitive node-name strcmp;
    /// bones a clip does not track keep their previous channel untouched
    /// (per-node last-bind-wins — every bridge animation in BC is
    /// non-exclusive). Runtime state, never serialized.
    struct BoneChannel {
        int    clip_index  = -1;   // into Model::animations
        int    track_index = -1;   // into clip.tracks (name-matched at bind)
        double start_wall_time = 0.0;
        float  blend_in_s = 0.0f;  // 0 = snap; else ramp seed→clip over this
        bool   loop = false;           // idle loops; gestures/walks clamp+hold
        bool   root_motion = false;    // root bone: APPLY track translation
        bool   use_clip_base = false;  // omitted-channel base = clip rest_locals
        bool   hold_at_start = false;  // evaluate at t=0 and settle immediately
        bool   settled = false;        // non-loop reached end AND blend done
        // Blend seed: the bone's local at bind time, decomposed once.
        glm::vec3 seed_t{0.0f};
        glm::quat seed_r{1.0f, 0.0f, 0.0f, 0.0f};
        float     seed_s = 1.0f;
    };
    struct SkeletalAnim {
        std::vector<BoneChannel> channels;   // sized to skeleton at first use
        std::vector<glm::mat4>  rest_locals; // placement pose, sampled ONCE
        std::vector<glm::mat4>  last_locals; // last evaluated pose (blend seeds)
        bool has_rest = false;
        bool dirty    = true;   // false = everything settled; skip rebuilds
    };
    SkeletalAnim anim;

    /// Per-instance persistent damage decals (object space, body frame).
    /// Runtime VFX state only — never serialized to saves. Copy-on-write
    /// (cow.h): read with .get(), write with .mutate(); a frame packet's
    /// world snapshot shares the block until main next writes it.
    Cow<DamageDecalRing> decals;

    /// Per-instance layered hull damage (plating wear + holes, body frame).
    /// Merge-not-evict; runtime VFX only — never serialized to saves.
    /// Copy-on-write like `decals`.
    Cow<HullDamageStore> hull_damage;

    /// Structure parts (renderer::structure_parts_for indices) that have
    /// broken off this hull: bit i hides part i in the plating draw and its
    /// mark (hull_split_parts sets it). Runtime state, never serialized.
    std::uint32_t severed_parts = 0;
    /// A severed-part chunk draws ONLY the structure parts whose bits are set
    /// (the assembly that came off together); 0 = not a chunk, every part
    /// draws. Runtime state, never serialized.
    std::uint32_t shown_parts = 0;
    /// The last full severance check of this instance
    /// (renderer::split_severed_parts): a check is skipped while the damage
    /// store revision, severed_parts and the deck-break wear all match it.
    /// Runtime state, never serialized.
    struct PartCheckStamp {
        bool valid = false;
        std::uint32_t revision = 0;
        std::uint32_t severed_parts = 0;
        float deck_break = 0.0f;
    };
    PartCheckStamp part_check;

    /// Per-instance transient breach-event ring. Drives debris, venting and
    /// the molten rim on fresh tears (kRimLife; plating::build_rim_list feeds
    /// the plating draw and the interior). Runtime VFX only — never
    /// serialized to saves.
    BreachEventRing breach_events;

    /// Self-referential id stamped by World::create_instance so particle
    /// emitters built from breach events can carry an attached instance_id.
    InstanceId id{};

    /// Per-instance glow capsules (body frame, model units).
    /// Runtime VFX state only — never serialized. Fixed cap: a ship has at
    /// most a handful of glow regions.
    // Cap covers a ship's full glow set: warp nacelles + several impulse
    // engine pods + sensor array, with headroom for multi-hardpoint ships.
    static constexpr std::size_t kMaxGlowRegions = 12;
    struct GlowRegion {
        glm::vec3 center{0.0f};
        glm::vec3 axis{0.0f, 1.0f, 0.0f};
        float     radius = 0.0f;
        float     aft = 0.0f;
        float     fore = 0.0f;
        float     dim_target = 1.0f;
        float     disable_time = -1.0f;
        float     flicker = 0.0f;   // 1 = disabled (continuous flicker), 0 = solid settle
        float     gain = 1.0f;      // >1 brightens glow inside the region (impulse power/speed)
        glm::vec3 gain_axis{0.0f};  // aft dir (model space); non-zero gates gain to faces facing it
        // Impulse boost evaluated at upload (renderer/glow_impulse.h) from the
        // game clock instead of `gain`: set by set_glow_region_impulse, cleared
        // by set_glow_region_gain (warp regions keep the plain gain).
        bool      impulse = false;
        float     imp_start = 0.0f;    // eased throttle at imp_t0 (0..1)
        float     imp_target = 0.0f;   // commanded throttle (0..1)
        float     imp_t0 = 0.0f;       // game-time seconds of the last target change
        bool      imp_powered = false; // false (unhealthy pod) -> gain exactly 1
        float     shape = 0.0f;          // 0 = capsule/sphere, 1 = body-axis box
        glm::vec3 half_extents{0.0f};    // box half-extents (model units); box only
        // Box orientation in body space (columns of the box-local basis). The
        // identity (forward=+Y, up=+Z) yields R = I so the shader's body->box
        // rotation is a no-op — an unrotated box renders byte-identically.
        glm::vec3 forward{0.0f, 1.0f, 0.0f};
        glm::vec3 up{0.0f, 0.0f, 1.0f};
        bool      active = false;
    };
    std::array<GlowRegion, kMaxGlowRegions> glow_regions{};
};

}  // namespace scenegraph
