#pragma once
// Officer hit sway: a small procedural lean composed onto the spine / neck /
// head bones on top of whatever animation is playing (the lip-sync jaw is
// composed the same way). State lives in scenegraph::Instance::hit_sway.
#include <assets/model.h>
#include <scenegraph/instance.h>

#include <glm/glm.hpp>
#include <vector>

namespace renderer {

inline constexpr float kHitSwayMaxRad = 0.27925f;  // 16 degrees (Mark 2026-12-12: doubled from 8)

inline constexpr float kHitSwayShareSpine = 0.30f;   // "Bip01 Spine"
inline constexpr float kHitSwayShareSpine1 = 0.25f;  // "Bip01 Spine1"
inline constexpr float kHitSwayShareSpine2 = 0.20f;  // "Bip01 Spine2"
inline constexpr float kHitSwayShareNeck = 0.10f;    // "Bip01 Neck"
inline constexpr float kHitSwayShareHead = 0.15f;    // "Bip01 Head"

// Kick curve: 1 at t == rise_s, eased out, exactly 0 for t < 0 or t >= settle_s.
float hit_sway_kick(float t, float rise_s, float settle_s);

// True while any nudge still has a non-zero kick at `now`.
bool hit_sway_active(const scenegraph::Instance& inst, double now);

// Composes the lean onto the listed bones of `locals` (translations kept).
void apply_hit_sway(const assets::Model& model, std::vector<glm::mat4>& locals,
                    const scenegraph::Instance& inst, double now);

}  // namespace renderer
