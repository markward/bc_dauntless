// native/src/renderer/dust_pass.cc
#include "renderer/dust_pass.h"

#include "renderer/thread_role.h"

#include "renderer/pipeline.h"

#include <renderer/asset_path.h>
#include <renderer/frame_timer.h>
#include <renderer/render_origin.h>

#include <assets/texture.h>
#include <scenegraph/camera.h>

#include <glad/glad.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <string>
#include <vector>

namespace renderer {

std::vector<glm::vec4> generate_dust_particles(std::uint32_t seed,
                                               int count,
                                               float radius) {
    std::vector<glm::vec4> out;
    if (count <= 0) return out;
    out.reserve(static_cast<std::size_t>(count));

    // splitmix32 — small, deterministic, no <random> overhead. Sufficient
    // for uncorrelated sample dimensions when stepped per-output.
    std::uint32_t s = seed;
    auto next_u32 = [&s]() -> std::uint32_t {
        s += 0x9E3779B9u;
        std::uint32_t z = s;
        z = (z ^ (z >> 16)) * 0x85EBCA6Bu;
        z = (z ^ (z >> 13)) * 0xC2B2AE35u;
        return z ^ (z >> 16);
    };
    auto next_unit = [&]() -> float {
        // 24 bits → float in [0, 1). 16777216.0f = 2^24.
        return static_cast<float>(next_u32() >> 8) / 16777216.0f;
    };

    for (int i = 0; i < count; ++i) {
        // Uniform in the cube [-radius, radius]^3. The shader wraps each
        // axis independently in a 2*radius cube, so uniform-in-cube is
        // the only seeding that survives wrap without density artifacts.
        // The fragment shader clips to the inscribed sphere, so visible
        // particles remain spherically bounded; ~48% of seeded particles
        // are in the cube's corners and get discarded — bake that into
        // kParticleCount upstream if a visible-density target matters.
        const float x = next_unit() * 2.0f - 1.0f;
        const float y = next_unit() * 2.0f - 1.0f;
        const float z = next_unit() * 2.0f - 1.0f;
        const float jitter = next_unit();
        out.emplace_back(x * radius, y * radius, z * radius, jitter);
    }
    return out;
}

glm::vec3 wrap_local_for_test(glm::vec3 particle_pos,
                              glm::vec3 camera_pos,
                              float radius) {
    glm::vec3 local = particle_pos - camera_pos;
    // std::fmod is not equivalent to GLSL mod() for negative dividends.
    // GLSL: mod(x, y) = x - y * floor(x / y). Always non-negative for
    // positive y. Reproduce that explicitly.
    auto glsl_mod = [](float x, float y) {
        return x - y * std::floor(x / y);
    };
    const float two_r = 2.0f * radius;
    local.x = glsl_mod(local.x + radius, two_r) - radius;
    local.y = glsl_mod(local.y + radius, two_r) - radius;
    local.z = glsl_mod(local.z + radius, two_r) - radius;
    return local;
}

float dash_smear_cap(float dash_intensity) {
    if (dash_intensity < 0.0f) dash_intensity = 0.0f;
    if (dash_intensity > 1.0f) dash_intensity = 1.0f;
    return DustPass::kMaxSmearLength *
           (1.0f + dash_intensity * (DustPass::kDashSmearScale - 1.0f));
}

float dash_density_factor(float dash_intensity) {
    if (dash_intensity < 0.0f) dash_intensity = 0.0f;
    if (dash_intensity > 1.0f) dash_intensity = 1.0f;
    return 1.0f - (1.0f - DustPass::kDashDustDensity) * dash_intensity;
}

int dust_draw_count(float density_mult, float dash_intensity,
                    int particle_count_cap) {
    int count = static_cast<int>(
        std::lround(static_cast<float>(DustPass::kParticleCount) * density_mult));
    if (count < 0) count = 0;
    if (count > particle_count_cap) count = particle_count_cap;

    const float factor = dash_density_factor(dash_intensity);
    count = static_cast<int>(std::lround(static_cast<float>(count) * factor));
    if (count < 0) count = 0;
    return count;
}

namespace {

// Closeness ramp: 1 at/inside the body surface, smoothly 0 by
// kInfluenceRadii * radius. Returns 0 for non-positive radius.
float body_closeness(const glm::vec3& camera_pos,
                     const glm::vec3& center,
                     float radius) {
    if (radius <= 0.0f) return 0.0f;
    const float d = glm::length(camera_pos - center);
    const float far = DustPass::kInfluenceRadii * radius;
    if (d <= radius) return 1.0f;
    if (d >= far)    return 0.0f;
    // Smoothstep from surface->far, then invert so surface=1, far=0.
    const float t = (d - radius) / (far - radius);   // 0..1
    const float s = t * t * (3.0f - 2.0f * t);       // smoothstep
    return 1.0f - s;
}

}  // namespace

DustInfluence compute_dust_influence(
    const glm::vec3& camera_pos,
    const std::vector<SunDescriptor>& suns,
    const std::vector<glm::vec4>& planets,
    float profile_dust) {
    DustInfluence out;

    // Nearest (greatest-closeness) sun drives drift + tint + sun density.
    float best_sun_close = 0.0f;
    glm::vec3 best_sun_pos(0.0f);
    for (const auto& s : suns) {
        const float c = body_closeness(camera_pos, s.position, s.radius);
        if (c > best_sun_close) {
            best_sun_close = c;
            best_sun_pos   = s.position;
        }
    }

    // Strongest planet closeness (density only).
    float best_planet_close = 0.0f;
    for (const auto& p : planets) {
        const float c = body_closeness(camera_pos,
                                       glm::vec3(p.x, p.y, p.z), p.w);
        if (c > best_planet_close) best_planet_close = c;
    }

    // Density: sun precedence. A sun in range wins over any planet.
    if (best_sun_close > 0.0f) {
        out.density_mult =
            1.0f + best_sun_close * (DustPass::kSunPeakMult - 1.0f);
    } else {
        out.density_mult =
            1.0f + best_planet_close * (DustPass::kPlanetPeakMult - 1.0f);
    }

    // Tint scales with nearest-sun closeness; sun_tint doubles as the
    // solar-wind drift rate (both are "how close are we to the sun").
    out.sun_tint = best_sun_close;

    // Outward drift direction: radially away from the nearest sun
    // (sun → camera). Unit-length when a sun is in range, else zero.
    // A single direction for the whole 40 GU dust volume is exact at
    // sun scale (radii are thousands of GU) and keeps the drift a clean
    // translation that the toroidal wrap recycles seamlessly.
    if (best_sun_close > 0.0f) {
        const glm::vec3 outward = camera_pos - best_sun_pos;
        const float len = glm::length(outward);
        if (len > 1e-4f) out.sun_dir = outward / len;
    }

    // Radial system profile (spec 2026-09-23-radial-system-profile): the
    // `dust` column lifts density only -- never tint, never drift.
    const float profile_mult =
        1.0f + std::clamp(profile_dust, 0.0f, 1.0f) *
                   (static_cast<float>(DustPass::kMaxDensityMult) - 1.0f);
    out.density_mult = std::max(out.density_mult, profile_mult);

    return out;
}

DustPass::DustPass() = default;

DustPass::~DustPass() {
    if (vao_) glDeleteVertexArrays(1, &vao_);
    if (quad_vbo_) glDeleteBuffers(1, &quad_vbo_);
    if (quad_ebo_) glDeleteBuffers(1, &quad_ebo_);
    if (instance_vbo_) glDeleteBuffers(1, &instance_vbo_);
}

void DustPass::set_density(int count) {
    if (count < 0) count = 0;
    if (count > 50000) count = 50000;
    // Note: setting count below kSeededCount caps the proximity density boost,
    // since draw_count in render() is clamped to particle_count_.
    requested_count_.store(count, std::memory_order_relaxed);
}

void DustPass::render(const scenegraph::Camera& camera,
                      float dt_seconds,
                      Pipeline& pipeline,
                      const std::vector<SunDescriptor>& suns,
                      const std::vector<glm::vec4>& planets,
                      float warp_streak,
                      glm::vec3 warp_travel,
                      const glm::dvec3& origin,
                      float dash_intensity,
                      float profile_dust) {
    particle_count_ = requested_count_.load(std::memory_order_relaxed);
    if (!enabled_ || particle_count_ <= 0) {
        // Still update prev_eye_ tracking so we don't get a phantom huge
        // velocity on the frame after re-enabling.
        prev_eye_ = camera.eye;
        prev_origin_ = origin;
        have_prev_ = true;
        return;
    }
    initialize_gl();
    if (buffered_count_ != particle_count_) {
        DAUNTLESS_FRAME_SCOPE("dust.reseed");
        rebuild_instance_buffer(kSeed, particle_count_);
    }
    if (!ensure_texture()) return;

    // Camera velocity in world units / second. First frame and abnormal
    // dt suppress the streak entirely.
    // The WORLD eye's travel: under the floating origin the render-space eye
    // barely moves, the origin carries it (render_origin.h).
    glm::vec3 velocity(0.0f);
    if (have_prev_ && dt_seconds > 0.0f && dt_seconds < kVelocityClampSeconds) {
        velocity = render_origin::eye_travel(camera.eye, prev_eye_,
                                             origin, prev_origin_)
                   / dt_seconds;
    }
    prev_eye_ = camera.eye;
    prev_origin_ = origin;
    have_prev_ = true;

    glm::vec3 smear = -velocity * kSmearSeconds;
    const float smear_len = glm::length(smear);
    const float smear_cap = dash_smear_cap(dash_intensity);
    if (smear_len > smear_cap) {
        smear *= (smear_cap / smear_len);
    }

    auto& shader = pipeline.dust_shader();
    shader.use();
    shader.set_mat4("u_view", camera.view_matrix());
    shader.set_mat4("u_proj", camera.proj_matrix());
    shader.set_vec3("u_camera_pos",      camera.eye);
    shader.set_vec3("u_smear",           smear);
    shader.set_float("u_radius",         kVolumeRadius);
    shader.set_float("u_size_min",       kSizeMin);
    shader.set_float("u_size_max",       kSizeMax);
    shader.set_float("u_brightness_min", kBrightnessMin);
    shader.set_float("u_brightness_max", kBrightnessMax);

    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, texture_->id());
    shader.set_int("u_dust_tex", 0);

    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE);          // additive
    glDepthFunc(GL_LEQUAL);
    glDepthMask(GL_FALSE);
    glDisable(GL_CULL_FACE);                    // billboards face the camera

    const DustInfluence inf = compute_dust_influence(camera.eye, suns, planets,
                                                     profile_dust);

    // Solar-wind drift: advance the accumulated drift distance by the
    // proximity-scaled speed, wrapped to the 2R period so it stays precise
    // over long sessions. Folded into the toroidal wrap in the shader as a
    // world-space translation, so dust streams away from the sun and
    // recycles seamlessly. dt is guarded against the same abnormal-frame
    // window the velocity streak uses.
    if (dt_seconds > 0.0f && dt_seconds < kVelocityClampSeconds) {
        sun_drift_phase_ += kSunDriftSpeed * inf.sun_tint * dt_seconds;
        const float period = 2.0f * kVolumeRadius;
        sun_drift_phase_ = std::fmod(sun_drift_phase_, period);
    }
    const glm::vec3 sun_drift = inf.sun_dir * sun_drift_phase_;

    // The wrap is keyed to the WORLD eye (eye + origin): the shader folds
    // u_sun_drift INTO the wrap, so subtracting the origin's phase there
    // makes the field world-anchored with no shader change. Origin zero:
    // phase zero, byte-identical.
    const glm::vec3 origin_phase =
        render_origin::wrap_phase(origin, 2.0 * kVolumeRadius);

    shader.set_vec3 ("u_sun_drift", sun_drift - origin_phase);
    shader.set_float("u_sun_tint",  inf.sun_tint);

    // Warp fly-past drift: while warping, advance an accumulator along the
    // travel axis (mirrors the sun-drift pattern) and fold it into the
    // toroidal wrap so particles stream PAST the near-stationary camera.
    // At streak 0 the phase is reset to 0 so off-parity holds (no residual
    // drift, no elongation, prism branch skipped via v_streak == 0).
    if (warp_streak > 0.0f && dt_seconds > 0.0f && dt_seconds < kVelocityClampSeconds) {
        warp_drift_phase_ += kWarpDriftSpeed * warp_streak * dt_seconds;  // GU/s, tunable
        warp_drift_phase_ = std::fmod(warp_drift_phase_, 2.0f * kVolumeRadius);
    } else if (warp_streak <= 0.0f) {
        warp_drift_phase_ = 0.0f;
    }
    const glm::vec3 warp_drift =
        -glm::normalize(warp_travel + glm::vec3(1e-5f)) * warp_drift_phase_;
    shader.set_float("u_warp_streak", warp_streak);
    shader.set_vec3 ("u_warp_travel", warp_travel);
    shader.set_vec3 ("u_warp_drift",  warp_drift);

    int draw_count = dust_draw_count(inf.density_mult, dash_intensity,
                                     particle_count_);

    glBindVertexArray(vao_);
    glDrawElementsInstanced(GL_TRIANGLES, 6, GL_UNSIGNED_INT, nullptr,
                            draw_count);
    glBindVertexArray(0);

    // Restore defaults so later passes don't inherit our state.
    glEnable(GL_CULL_FACE);
    glDepthMask(GL_TRUE);
    glDepthFunc(GL_LESS);
    glDisable(GL_BLEND);
}

void DustPass::initialize_gl() {
    if (initialized_) return;

    // Quad: 4 verts, 6 indices. Corners in NDC-ish local space [-1, +1]
    // matched with UVs in [0, 1]. Layout: vec2 corner, vec2 uv.
    const float quad_verts[] = {
        // corner.xy        uv.xy
        -1.0f, -1.0f,       0.0f, 0.0f,
        +1.0f, -1.0f,       1.0f, 0.0f,
        -1.0f, +1.0f,       0.0f, 1.0f,
        +1.0f, +1.0f,       1.0f, 1.0f,
    };
    const unsigned int quad_idx[] = { 0, 1, 2, 2, 1, 3 };

    glGenVertexArrays(1, &vao_);
    glBindVertexArray(vao_);

    glGenBuffers(1, &quad_vbo_);
    glBindBuffer(GL_ARRAY_BUFFER, quad_vbo_);
    glBufferData(GL_ARRAY_BUFFER, sizeof(quad_verts), quad_verts, GL_STATIC_DRAW);
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float),
                          reinterpret_cast<void*>(0));
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float),
                          reinterpret_cast<void*>(2 * sizeof(float)));
    glEnableVertexAttribArray(1);

    glGenBuffers(1, &quad_ebo_);
    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, quad_ebo_);
    glBufferData(GL_ELEMENT_ARRAY_BUFFER, sizeof(quad_idx), quad_idx,
                 GL_STATIC_DRAW);

    glGenBuffers(1, &instance_vbo_);
    glBindBuffer(GL_ARRAY_BUFFER, instance_vbo_);
    glVertexAttribPointer(2, 4, GL_FLOAT, GL_FALSE, sizeof(glm::vec4),
                          reinterpret_cast<void*>(0));
    glEnableVertexAttribArray(2);
    glVertexAttribDivisor(2, 1);   // per-instance

    glBindVertexArray(0);
    glBindBuffer(GL_ARRAY_BUFFER, 0);
    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, 0);

    initialized_ = true;

    // First population of the instance buffer.
    rebuild_instance_buffer(kSeed, particle_count_);
}

void DustPass::rebuild_instance_buffer(std::uint32_t seed, int count) {
    DAUNTLESS_ASSERT_RENDER();
    if (instance_vbo_ == 0) return;
    const auto data = generate_dust_particles(seed, count, kVolumeRadius);
    glBindBuffer(GL_ARRAY_BUFFER, instance_vbo_);
    glBufferData(GL_ARRAY_BUFFER,
                 static_cast<GLsizeiptr>(data.size() * sizeof(glm::vec4)),
                 data.empty() ? nullptr : data.data(),
                 GL_STATIC_DRAW);
    glBindBuffer(GL_ARRAY_BUFFER, 0);
    particle_count_ = count;
    buffered_count_ = count;
}

bool DustPass::ensure_texture() {
    if (texture_) return texture_->id() != 0;
    // BC installation lives under the configured game root (default "game"
    // per CLAUDE.md). Other passes receive absolute paths from Python
    // (engine/appc/backdrops.py resolves them against project_root / "game");
    // the dust pass owns its single texture, so the relative path is
    // hardcoded here and resolved through resolve_asset_path.
    const std::string path = resolve_asset_path("data/Textures/spacedust.tga");
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        std::fprintf(stderr, "[dust] failed to open '%s'\n", path.c_str());
        texture_ = std::make_unique<assets::Texture>();  // sentinel (id == 0)
        return false;
    }
    in.seekg(0, std::ios::end);
    auto size = static_cast<std::size_t>(in.tellg());
    in.seekg(0, std::ios::beg);
    std::vector<std::uint8_t> bytes(size);
    in.read(reinterpret_cast<char*>(bytes.data()),
            static_cast<std::streamsize>(size));
    try {
        assets::Image img = assets::decode_tga(bytes);
        texture_ = std::make_unique<assets::Texture>(
            assets::upload_image_now(img, /*generate_mipmaps=*/true));
        return true;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "[dust] failed to decode '%s': %s\n",
                     path.c_str(), e.what());
        texture_ = std::make_unique<assets::Texture>();
        return false;
    }
}

}  // namespace renderer
