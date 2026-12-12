#include "renderer/hit_sway.h"

#include <glm/gtc/quaternion.hpp>

#include <algorithm>
#include <cmath>

namespace renderer {

namespace {

struct BoneShare {
    const char* name;
    float share;
};
constexpr BoneShare kBones[] = {
    {"Bip01 Spine", kHitSwayShareSpine},   {"Bip01 Spine1", kHitSwayShareSpine1},
    {"Bip01 Spine2", kHitSwayShareSpine2}, {"Bip01 Neck", kHitSwayShareNeck},
    {"Bip01 Head", kHitSwayShareHead},
};

float smoothstep(float e0, float e1, float x) {
    const float t = std::clamp((x - e0) / (e1 - e0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

}  // namespace

float hit_sway_kick(float t, float rise_s, float settle_s) {
    if (t < 0.0f || t >= settle_s || rise_s <= 0.0f) return 0.0f;
    const float u = t / rise_s;
    const float k = u * std::exp(1.0f - u) *
                    (1.0f - smoothstep(0.75f * settle_s, settle_s, t));
    return std::max(k, 0.0f);
}

bool hit_sway_active(const scenegraph::Instance& inst, double now) {
    for (const auto& n : inst.hit_sway) {
        if (n.peak_rad == 0.0f) continue;
        const double t = now - n.start;
        if (t >= 0.0 && t < n.settle_s) return true;
    }
    return false;
}

void apply_hit_sway(const assets::Model& model, std::vector<glm::mat4>& locals,
                    const scenegraph::Instance& inst, double now) {
    glm::vec2 v(0.0f);
    for (const auto& n : inst.hit_sway) {
        if (n.peak_rad == 0.0f) continue;
        const float k = hit_sway_kick(static_cast<float>(now - n.start),
                                      n.rise_s, n.settle_s);
        v += glm::vec2(n.dir_x, n.dir_y) * (n.peak_rad * k);
    }
    const float mag = glm::length(v);
    if (!(mag > 0.0f)) return;
    const float angle = std::min(mag, kHitSwayMaxRad);
    // Leans TOWARD v: axis = z x v.
    const glm::vec3 axis(-v.y / mag, v.x / mag, 0.0f);

    const auto& bones = model.skeleton.bones;
    const std::size_t n = std::min(bones.size(), locals.size());
    // Parent world rotations from the UNMODIFIED locals (parents precede
    // children is not assumed: resolve by walking the chain).
    std::vector<glm::mat3> rp(n, glm::mat3(1.0f));
    std::vector<char> done(n, 0);
    auto parent_rot = [&](auto&& self, std::size_t i) -> glm::mat3 {
        // world rotation OF bone i
        if (done[i]) return rp[i];
        const int p = bones[i].parent_index;
        glm::mat3 r = glm::mat3(locals[i]);
        if (p >= 0 && static_cast<std::size_t>(p) < n)
            r = self(self, static_cast<std::size_t>(p)) * r;
        rp[i] = r;
        done[i] = 1;
        return r;
    };

    // Compute every target's parent rotation before touching any local.
    struct Edit { std::size_t bi; glm::vec3 axis_local; float ang; };
    Edit edits[5];
    int ne = 0;
    for (const auto& bs : kBones) {
        for (std::size_t i = 0; i < n; ++i) {
            if (bones[i].name != bs.name) continue;
            glm::mat3 pr(1.0f);
            const int p = bones[i].parent_index;
            if (p >= 0 && static_cast<std::size_t>(p) < n)
                pr = parent_rot(parent_rot, static_cast<std::size_t>(p));
            edits[ne++] = {i, glm::inverse(pr) * axis, angle * bs.share};
            break;
        }
    }
    for (int e = 0; e < ne; ++e) {
        glm::mat4& l = locals[edits[e].bi];
        const glm::quat q = glm::angleAxis(edits[e].ang, glm::normalize(edits[e].axis_local));
        const glm::mat3 m = glm::mat3_cast(q) * glm::mat3(l);
        for (int c = 0; c < 3; ++c) l[c] = glm::vec4(m[c], l[c][3]);
    }
}

}  // namespace renderer
