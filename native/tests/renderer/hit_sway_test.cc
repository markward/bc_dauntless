#include <gtest/gtest.h>
#include <glm/gtc/matrix_transform.hpp>
#include <glm/gtc/quaternion.hpp>
#include <glm/gtx/quaternion.hpp>
#include <scenegraph/world.h>
#include <assets/model.h>
#include <renderer/animation_update.h>
#include <renderer/hit_sway.h>

#include <cmath>
#include <cstring>
#include <vector>

namespace {

const char* kNames[] = {"Bip01", "Bip01 Spine", "Bip01 Spine1",
                        "Bip01 Spine2", "Bip01 Neck", "Bip01 Head"};

assets::Model chain_model(bool spine_names = true) {
    assets::Model m;
    glm::mat4 world(1.0f);
    for (int i = 0; i < 6; ++i) {
        assets::Bone b;
        b.name = spine_names ? kNames[i] : (i == 0 ? "A" : "B");
        b.parent_index = i - 1;
        b.local_transform = glm::translate(glm::mat4(1.0f), glm::vec3(0, 0, 10));
        world = world * b.local_transform;
        b.inverse_bind_pose = glm::inverse(world);
        m.skeleton.bones.push_back(b);
    }
    m.skeleton.root_bone_index = 0;
    return m;
}

std::vector<glm::mat4> locals_of(const assets::Model& m) {
    std::vector<glm::mat4> l;
    for (auto& b : m.skeleton.bones) l.push_back(b.local_transform);
    return l;
}

glm::vec3 head_pos(const assets::Model& m, const std::vector<glm::mat4>& locals) {
    glm::mat4 w(1.0f);
    for (std::size_t i = 0; i < locals.size(); ++i) w = w * locals[i];
    return glm::vec3(w[3]);
}

scenegraph::Instance nudged(float dx, float dy, float peak, double start = 0.0) {
    scenegraph::World world;
    auto id = world.create_instance(1);
    world.add_officer_hit_sway(id, dx, dy, peak, start, 0.15f, 1.0f);
    return *world.get(id);
}

float angle_of(const glm::mat4& a, const glm::mat4& b) {
    glm::quat q = glm::quat_cast(glm::mat3(a)) * glm::inverse(glm::quat_cast(glm::mat3(b)));
    return glm::angle(glm::normalize(q));
}

}  // namespace

TEST(HitSwayKick, PeaksAtRiseTime) {
    EXPECT_NEAR(renderer::hit_sway_kick(0.15f, 0.15f, 1.0f), 1.0f, 1e-4f);
    for (float t : {0.05f, 0.10f, 0.20f, 0.40f})
        EXPECT_LT(renderer::hit_sway_kick(t, 0.15f, 1.0f), 1.0f);
}

TEST(HitSwayKick, ZeroBeforeStartAndAfterSettle) {
    EXPECT_EQ(renderer::hit_sway_kick(-0.01f, 0.15f, 1.0f), 0.0f);
    EXPECT_EQ(renderer::hit_sway_kick(1.0f, 0.15f, 1.0f), 0.0f);
    EXPECT_EQ(renderer::hit_sway_kick(1.5f, 0.15f, 1.0f), 0.0f);
    float k = renderer::hit_sway_kick(0.99f, 0.15f, 1.0f);
    EXPECT_GE(k, 0.0f);
    EXPECT_LE(k, 0.05f);
}

TEST(HitSwayKick, NeverNegative) {
    for (int i = 0; i <= 120; ++i)
        EXPECT_GE(renderer::hit_sway_kick(i * 0.01f, 0.15f, 1.0f), 0.0f);
}

TEST(HitSway, LeansTowardTheNudgeDirection) {
    assets::Model m = chain_model();
    const glm::vec3 base = head_pos(m, locals_of(m));
    {
        auto inst = nudged(1, 0, renderer::kHitSwayMaxRad);
        auto l = locals_of(m);
        renderer::apply_hit_sway(m, l, inst, 0.15);
        glm::vec3 p = head_pos(m, l);
        EXPECT_GT(p.x, 0.5f);
        EXPECT_LT(p.z, base.z);
    }
    {
        auto inst = nudged(0, 1, renderer::kHitSwayMaxRad);
        auto l = locals_of(m);
        renderer::apply_hit_sway(m, l, inst, 0.15);
        EXPECT_GT(head_pos(m, l).y, 0.5f);
    }
}

TEST(HitSway, SpreadsOverTheFiveBones) {
    assets::Model m = chain_model();
    auto inst = nudged(1, 0, renderer::kHitSwayMaxRad);
    auto l = locals_of(m);
    renderer::apply_hit_sway(m, l, inst, 0.15);
    const float shares[] = {0, 0.30f, 0.25f, 0.20f, 0.10f, 0.15f};
    const float tol = glm::radians(0.01f);
    for (int i = 0; i < 6; ++i) {
        EXPECT_NEAR(angle_of(l[i], m.skeleton.bones[i].local_transform),
                    shares[i] * renderer::kHitSwayMaxRad, tol) << i;
        EXPECT_EQ(glm::vec3(l[i][3]), glm::vec3(0, 0, 10)) << i;
    }
}

TEST(HitSway, TotalIsClampedAndTwoNudgesAtMost) {
    assets::Model m = chain_model();
    scenegraph::World world;
    auto id = world.create_instance(1);
    for (int i = 0; i < 3; ++i)
        world.add_officer_hit_sway(id, 1, 0, renderer::kHitSwayMaxRad, 0.0, 0.15f, 1.0f);
    int n = 0;
    for (auto& s : world.get(id)->hit_sway) if (s.peak_rad != 0.0f) ++n;
    EXPECT_EQ(n, 2);
    auto l = locals_of(m);
    renderer::apply_hit_sway(m, l, *world.get(id), 0.15);
    float total = 0;
    for (int i = 1; i < 6; ++i)
        total += angle_of(l[i], m.skeleton.bones[i].local_transform);
    EXPECT_LE(total, renderer::kHitSwayMaxRad + 1e-4f);
}

TEST(HitSway, NoSpineBonesIsANoOp) {
    assets::Model m = chain_model(false);
    auto inst = nudged(1, 0, renderer::kHitSwayMaxRad);
    auto l = locals_of(m);
    auto before = l;
    renderer::apply_hit_sway(m, l, inst, 0.15);
    EXPECT_EQ(0, std::memcmp(before.data(), l.data(), sizeof(glm::mat4) * l.size()));
}

TEST(HitSway, SettledInstanceIsReposedWhileSwaying) {
    assets::Model m = chain_model();
    auto lookup = [&](scenegraph::ModelHandle) { return &m; };
    scenegraph::World world;
    auto id = world.create_instance(1);
    scenegraph::Instance& inst = *world.get(id);
    inst.anim.rest_locals = locals_of(m);
    inst.anim.has_rest = true;
    inst.anim.channels.assign(6, scenegraph::Instance::BoneChannel{});
    renderer::update_animations(world, lookup, -1.0);
    inst.anim.dirty = false;
    auto plain = inst.bone_palette;
    ASSERT_EQ(plain.size(), 6u);

    world.add_officer_hit_sway(id, 1, 0, renderer::kHitSwayMaxRad, 0.0, 0.15f, 1.0f);
    renderer::update_animations(world, lookup, 0.15);
    EXPECT_NE(0, std::memcmp(plain.data(), world.get(id)->bone_palette.data(),
                             sizeof(glm::mat4) * 6));

    EXPECT_FALSE(renderer::hit_sway_active(*world.get(id), 2.0));
    renderer::update_animations(world, lookup, 2.0);
    EXPECT_EQ(0, std::memcmp(plain.data(), world.get(id)->bone_palette.data(),
                             sizeof(glm::mat4) * 6));
}

TEST(HitSway, KeepsBoneScale) {
    assets::Model m = chain_model();
    auto l = locals_of(m);
    for (auto& b : l) {
        glm::vec4 t = b[3];
        b = b * glm::scale(glm::mat4(1.0f), glm::vec3(2.0f));
        b[3] = t;
    }
    auto inst = nudged(1, 0, renderer::kHitSwayMaxRad);
    renderer::apply_hit_sway(m, l, inst, 0.15);
    int swayed = 0;
    for (std::size_t i = 0; i < l.size(); ++i) {
        for (int c = 0; c < 3; ++c)
            EXPECT_NEAR(glm::length(glm::vec3(l[i][c])), 2.0f, 1e-4f);
        if (glm::angle(glm::quat_cast(glm::mat3(l[i]) / 2.0f)) > 1e-4f) ++swayed;
    }
    EXPECT_GE(swayed, 1);
}
