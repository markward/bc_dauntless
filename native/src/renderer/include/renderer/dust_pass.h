// native/src/renderer/include/renderer/dust_pass.h
#pragma once

#include <glm/glm.hpp>

#include <renderer/frame.h>   // renderer::SunDescriptor

#include <atomic>
#include <cstdint>
#include <memory>
#include <vector>

namespace assets { class Texture; }
namespace scenegraph { struct Camera; }

namespace renderer {

/// Result of evaluating dust proximity to nearby bodies for one frame.
/// Pure data; produced by compute_dust_influence (no GL).
struct DustInfluence {
    float     density_mult = 1.0f;           // [1, kMaxDensityMult]
    // Unit world-space direction pointing radially OUTWARD from the
    // nearest sun (sun → camera). Zero when no sun is in range. Drives the
    // animated solar-wind drift; the drift rate is sun_tint (closeness).
    glm::vec3 sun_dir      = glm::vec3(0.0f);
    float     sun_tint     = 0.0f;           // [0,1] sun closeness: orange-mix factor AND drift rate
};

/// Evaluate density/tint/drift response for the camera against the active
/// suns and planets. Pure function — no GL, fully unit-testable.
///
/// `planets` are packed as vec4(x, y, z, radius). Density uses the
/// strongest body: a sun in range wins over any planet (spec §2-3 "sun
/// precedence"). Tint and the outward drift direction use the nearest
/// (greatest-closeness) sun.
/// `profile_dust` is the radial-profile `dust` column at the camera, 0-1;
/// lifts density only: max(body boost, 1 + (kMaxDensityMult-1)*dust). Never
/// affects tint or drift direction.
DustInfluence compute_dust_influence(
    const glm::vec3& camera_pos,
    const std::vector<SunDescriptor>& suns,
    const std::vector<glm::vec4>& planets,
    float profile_dust = 0.0f);

class Pipeline;

/// Generate `count` particle records uniformly distributed inside the
/// cube [-radius, radius]^3, with deterministic per-particle jitter in
/// the w channel. Pure CPU; testable without a GL context.
///
/// Cube — not sphere — because the vertex shader's toroidal wrap
/// operates on each axis independently in a 2*radius cube. Seeding in a
/// sphere produces visible density variations as the camera moves more
/// than a fraction of `radius`. The fragment shader clips visible
/// particles to the inscribed sphere.
///
/// Output layout: vec4(x, y, z, jitter) where jitter in [0, 1).
std::vector<glm::vec4> generate_dust_particles(std::uint32_t seed,
                                               int count,
                                               float radius);

/// C++ mirror of the GLSL toroidal-wrap formula in dust.vert. Kept here
/// as a regression guard; the shader is the source of truth for
/// rendering. If the two ever drift, visual tuning will catch it before
/// this test does.
glm::vec3 wrap_local_for_test(glm::vec3 particle_pos,
                              glm::vec3 camera_pos,
                              float radius);

/// Smear-length cap for the given 0..1 dash intensity (in-system-warp spec
/// §4: the player's Set Course / heading dash raises the dust pass's smear
/// cap so the dust stretches into streaks along the real travel direction).
/// 0 => `DustPass::kMaxSmearLength` (off-parity); 1 =>
/// `kMaxSmearLength * DustPass::kDashSmearScale`. Pure — testable without a
/// GL context; `DustPass::render` calls this internally.
float dash_smear_cap(float dash_intensity);

/// Density factor for the given 0..1 dash intensity (in-system-warp spec
/// §4: while dashing, dust draws at a reduced fraction of the location's
/// normal density instead of streaking at full count). 0 =>
/// 1.0 (off-parity, byte-identical draw count); 1 =>
/// `DustPass::kDashDustDensity`. Linear in between. Pure — testable without
/// a GL context.
float dash_density_factor(float dash_intensity);

/// Final per-frame dust draw count: `kParticleCount * density_mult`
/// (the location's normal count, from `compute_dust_influence`), clamped to
/// `particle_count_cap` (the seeded instance buffer size), then scaled by
/// `dash_density_factor(dash_intensity)` — so a dash shows 20% of what THIS
/// position would otherwise show, not 20% of the unmultiplied base count.
/// Pure — testable without a GL context; `DustPass::render` calls this
/// internally.
int dust_draw_count(float density_mult, float dash_intensity,
                    int particle_count_cap);

class DustPass {
public:
    // Tunable constants. Documented in the spec as the dials for visual
    // tuning. Changing these does not break correctness; it only changes
    // how the effect looks.
    // Sphere is ~52% of the cube the particles are seeded in; the rest
    // are discarded by the fragment shader. 512 seeded → ~265 visible.
    static constexpr int   kParticleCount        = 512;
    static constexpr float kVolumeRadius         = 40.0f;       // BC units
    static constexpr float kSmearSeconds         = 1.0f / 30.0f;
    // Hard cap on streak length so high-velocity camera motion (warp
    // exits, fast chase) doesn't stretch dust into screen-spanning lines.
    static constexpr float kMaxSmearLength       = 1.5f;        // BC units
    // In-system-warp dash (spec §4): at full dash intensity the cap is
    // raised to kMaxSmearLength * kDashSmearScale so the dust reads as
    // streaks at dash speed instead of vanishing under the ordinary cap
    // (10,000 GU/s would otherwise be capped at 1.5 GU). 20 * 1.5 = 30 GU.
    // The cap MUST stay inside the dust volume's diameter (2*kVolumeRadius
    // = 80 GU): dust.vert stretches each particle +-half the smear, so a
    // longer streak crosses the camera plane and clips to a screen-spanning
    // white line (the old 400x = 600 GU cap made the screen unreadable
    // mid-dash — live finding 2026-09-27). 30 GU tuned live.
    static constexpr float kDashSmearScale       = 20.0f;
    static constexpr float kSizeMin              = 0.02f;       // BC units
    static constexpr float kSizeMax              = 0.035f;
    // Brightness boosted ~1.6x (spec §1, "moderate").
    static constexpr float kBrightnessMin        = 0.8f;
    static constexpr float kBrightnessMax        = 1.6f;

    // ── Proximity response (spec §2-5) ───────────────────────────────
    // Density ceiling near suns AND the overseed factor for the instance
    // buffer. Base visible target stays kParticleCount; the buffer is
    // seeded with kParticleCount * kMaxDensityMult particles and the
    // per-frame draw count scales between the two.
    static constexpr int   kMaxDensityMult       = 10;
    // Buffer is overseeded to the density ceiling; the per-frame draw
    // count scales between kParticleCount and this.
    static constexpr int   kSeededCount          = kParticleCount * kMaxDensityMult;
    static constexpr float kPlanetPeakMult       = 5.0f;   // density near planets
    static constexpr float kSunPeakMult          = 10.0f;  // density near suns
    // Closeness ramps from 1 at a body's surface to 0 at this multiple of
    // its radius. Used by density, tint, AND the solar-wind drift.
    static constexpr float kInfluenceRadii       = 5.0f;
    // Solar-wind drift: dust streams radially away from the nearest sun.
    // Speed (GU/s) at the surface (closeness 1); scales down by closeness
    // so it ramps in over the radius-relative influence zone. Folded into
    // the toroidal wrap, so the field recycles seamlessly at any speed.
    static constexpr float kSunDriftSpeed        = 25.0f;  // GU/s at closeness 1
    // Warp fly-past drift: particles stream PAST the (near-stationary) camera
    // along the travel axis during warp, recycling via the toroidal wrap.
    // Speed (GU/s) scaled by streak intensity. Tunable.
    static constexpr float kWarpDriftSpeed       = 75.0f; // GU/s at streak 1
    // Mark 2026-09-28: 20% of the location's normal dust while dashing
    // (in-system-warp spec §4) — a dash reduces per-frame dust draw count
    // to this fraction instead of drawing full density at streak speed.
    static constexpr float kDashDustDensity      = 0.2f;
    static constexpr float kVelocityClampSeconds = 0.1f;        // dt guard
    static constexpr std::uint32_t kSeed         = 0xD057C0DEu;

    DustPass();
    ~DustPass();
    DustPass(const DustPass&) = delete;
    DustPass& operator=(const DustPass&) = delete;

    /// Render the dust pass. Caller is responsible for the scene depth
    /// buffer being populated (so ships/planets occlude dust correctly).
    /// `dt_seconds` is the host-loop frame delta used for velocity.
    /// `render_origin` is the floating render origin `camera`, `suns` and
    /// `planets` are relative to (renderer/render_origin.h): the smear
    /// velocity and the toroidal wrap are keyed to the WORLD eye
    /// (eye + origin), so the field stays put in the world while the origin
    /// follows the camera. Zero: byte-identical to before.
    /// `dash_intensity` (0..1) raises the smear cap (dash_smear_cap, above)
    /// during a player Set Course / heading dash — separate from
    /// `warp_streak`, which drives the tunnel's own drift/prism mode and is
    /// left untouched by a dash (0 there throughout).
    void render(const scenegraph::Camera& camera,
                float dt_seconds,
                Pipeline& pipeline,
                const std::vector<SunDescriptor>& suns,
                const std::vector<glm::vec4>& planets,
                float warp_streak = 0.0f,
                glm::vec3 warp_travel = glm::vec3(0.0f, 1.0f, 0.0f),
                const glm::dvec3& render_origin = glm::dvec3(0.0),
                float dash_intensity = 0.0f,
                float profile_dust = 0.0f);

    void set_enabled(bool enabled) { enabled_ = enabled; }
    bool enabled() const { return enabled_; }

    /// Forget the previous eye and the render origin it was in: the next
    /// frame draws no velocity smear. For a discontinuity in the origin (a
    /// mission swap resetting it to zero), which is not camera travel.
    void reset_motion_history() {
        have_prev_ = false;
        prev_origin_ = glm::dvec3(0.0);
    }
    bool has_motion_history() const { return have_prev_; }

    /// Reseed the per-instance buffer with `count` particles (clamped to
    /// [0, 50000]). No GL: the count is stored and render() reseeds the
    /// buffer at its next draw (render-thread spec §4), so any thread may
    /// call it.
    void set_density(int count);

    /// Particles in the GL instance buffer; -1 before the first draw made
    /// it. Test seam for set_density's deferred reseed.
    int instance_buffer_count() const { return buffered_count_; }

private:
    bool       enabled_      = true;
    bool       initialized_  = false;   // GL objects created lazily on first render
    glm::vec3  prev_eye_     = glm::vec3(0.0f);
    glm::dvec3 prev_origin_  = glm::dvec3(0.0);   // the render origin prev_eye_ was in
    bool       have_prev_    = false;
    // set_density's request (any thread); render() reseeds to it.
    std::atomic<int> requested_count_{kSeededCount};
    int        particle_count_ = kSeededCount;   // render side: the draw cap
    int        buffered_count_ = -1;     // particles in instance_vbo_
    // Accumulated solar-wind drift distance (GU), wrapped to [0, 2*kVolumeRadius)
    // so it stays precise over long sessions. Multiplied by the outward
    // direction and folded into the toroidal wrap each frame.
    float      sun_drift_phase_ = 0.0f;
    // Accumulated warp fly-past drift distance (GU), wrapped to
    // [0, 2*kVolumeRadius). Mirrors sun_drift_phase_; reset to 0 when not
    // warping so off-parity (streak 0) leaves zero residual drift.
    float      warp_drift_phase_ = 0.0f;

    // GL objects, populated in initialize_gl(). 0 means "not yet created".
    unsigned int vao_              = 0;
    unsigned int quad_vbo_         = 0;
    unsigned int quad_ebo_         = 0;
    unsigned int instance_vbo_     = 0;

    std::unique_ptr<assets::Texture> texture_;

    void initialize_gl();
    void rebuild_instance_buffer(std::uint32_t seed, int count);
    bool ensure_texture();
};

}  // namespace renderer
