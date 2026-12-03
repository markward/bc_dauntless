// native/tests/scenegraph/world_snapshot_test.cc
//
// World::snapshot_for_draw (render-thread spec 6.3): the copy of the scene a
// frame packet carries. Every slot's draw state is copied; the skeletal
// animation evaluation state is not (the draw reads only bone_palette). Hull
// damage and decals are copy-on-write: the snapshot shares the live world's
// blocks until the live side mutates one.
#include <gtest/gtest.h>

#include <scenegraph/cow.h>
#include <scenegraph/world.h>

#include <glm/glm.hpp>

namespace {

TEST(WorldSnapshot, CopiesDrawStateNotAnim) {
    scenegraph::World w;
    const auto a = w.create_instance(11);
    const auto dead = w.create_instance(12);
    const auto b = w.create_instance(13);
    w.destroy_instance(dead);

    glm::mat4 m(1.0f);
    m[3] = glm::vec4(4.0f, 5.0f, 6.0f, 1.0f);
    w.set_world_transform(a, m);
    w.set_visible(b, false);
    w.set_pass(b, scenegraph::Pass::Bridge);
    w.set_emissive_scale(a, 0.25f);
    w.set_officer_face(b, 2, 3, 0.5f);
    w.set_bone_palette(a, {glm::mat4(2.0f), glm::mat4(3.0f)});
    w.get(a)->node_overrides[4] = glm::mat4(5.0f);
    w.get(a)->glow_regions[1].active = true;
    w.get(a)->glow_regions[1].radius = 7.0f;
    w.get(a)->severed_parts = 0x5u;
    // Animation evaluation state, which the snapshot leaves default.
    w.get(a)->anim.channels.resize(3);
    w.get(a)->anim.channels[0].clip_index = 2;
    w.get(a)->anim.rest_locals.resize(3, glm::mat4(9.0f));
    w.get(a)->anim.last_locals.resize(3, glm::mat4(8.0f));
    w.get(a)->anim.has_rest = true;
    w.get(a)->anim.dirty = false;

    const scenegraph::World s = w.snapshot_for_draw();

    // Ids resolve the same way: alive ones valid, the destroyed one not.
    EXPECT_TRUE(s.is_valid(a));
    EXPECT_TRUE(s.is_valid(b));
    EXPECT_FALSE(s.is_valid(dead));

    const scenegraph::Instance* sa = s.get(a);
    const scenegraph::Instance* sb = s.get(b);
    ASSERT_NE(sa, nullptr);
    ASSERT_NE(sb, nullptr);
    EXPECT_EQ(sa->model_handle, 11u);
    EXPECT_EQ(sb->model_handle, 13u);
    EXPECT_EQ(sa->world, w.get(a)->world);
    EXPECT_FLOAT_EQ(sa->world[3].x, 4.0f);
    EXPECT_FALSE(sb->visible);
    EXPECT_EQ(sb->pass, scenegraph::Pass::Bridge);
    EXPECT_FLOAT_EQ(sa->emissive_scale, 0.25f);
    EXPECT_TRUE(sb->face_active);
    EXPECT_EQ(sb->face_slot_a, 2);
    EXPECT_EQ(sb->face_slot_b, 3);
    ASSERT_EQ(sa->bone_palette.size(), 2u);
    EXPECT_EQ(sa->bone_palette[1], glm::mat4(3.0f));
    ASSERT_EQ(sa->node_overrides.count(4), 1u);
    EXPECT_EQ(sa->node_overrides.at(4), glm::mat4(5.0f));
    EXPECT_TRUE(sa->glow_regions[1].active);
    EXPECT_FLOAT_EQ(sa->glow_regions[1].radius, 7.0f);
    EXPECT_EQ(sa->severed_parts, 0x5u);
    EXPECT_EQ(s.render_origin(), w.render_origin());

    // The animation evaluation state is default in the copy...
    EXPECT_TRUE(sa->anim.channels.empty());
    EXPECT_TRUE(sa->anim.rest_locals.empty());
    EXPECT_TRUE(sa->anim.last_locals.empty());
    EXPECT_FALSE(sa->anim.has_rest);
    EXPECT_TRUE(sa->anim.dirty);
    // ...and untouched in the live world.
    EXPECT_EQ(w.get(a)->anim.channels.size(), 3u);
    EXPECT_TRUE(w.get(a)->anim.has_rest);

    // The copy is independent: a later live write does not reach it.
    w.get(a)->bone_palette[1] = glm::mat4(4.0f);
    w.set_visible(a, false);
    EXPECT_EQ(sa->bone_palette[1], glm::mat4(3.0f));
    EXPECT_TRUE(sa->visible);
}

TEST(WorldSnapshot, CowSharesUntilMutate) {
    scenegraph::World w;
    const auto id = w.create_instance(1);
    w.get(id)->hull_damage.mutate().add(glm::vec3(1.0f, 0.0f, 0.0f), glm::vec3(0.0f, 0.0f, 1.0f),
                                        2.0f, 0.5f, scenegraph::HullDamageKind::Surface);
    w.get(id)->decals.mutate().add(glm::vec3(0.0f), glm::vec3(0.0f, 0.0f, 1.0f), 1.0f, 0.5f,
                                   scenegraph::WeaponClass::Scorch, 0.0f);

    const scenegraph::World s = w.snapshot_for_draw();
    const scenegraph::Instance* live = w.get(id);
    const scenegraph::Instance* snap = s.get(id);
    ASSERT_NE(snap, nullptr);

    // Shared: one block each, not a copy.
    EXPECT_EQ(&snap->hull_damage.get(), &live->hull_damage.get());
    EXPECT_EQ(&snap->decals.get(), &live->decals.get());
    const std::uint32_t rev = snap->hull_damage.get().revision();

    // A live mutate clones the shared block, then writes the clone.
    w.get(id)->hull_damage.mutate().add(glm::vec3(20.0f, 0.0f, 0.0f),
                                        glm::vec3(0.0f, 0.0f, 1.0f), 2.0f, 0.5f,
                                        scenegraph::HullDamageKind::Surface);
    w.get(id)->decals.mutate().add(glm::vec3(30.0f, 0.0f, 0.0f), glm::vec3(0.0f, 0.0f, 1.0f),
                                   1.0f, 0.5f, scenegraph::WeaponClass::Scorch, 0.0f);

    EXPECT_NE(&snap->hull_damage.get(), &w.get(id)->hull_damage.get());
    EXPECT_NE(&snap->decals.get(), &w.get(id)->decals.get());
    EXPECT_EQ(snap->hull_damage.get().count(), 1u);
    EXPECT_EQ(snap->hull_damage.get().revision(), rev);
    EXPECT_EQ(snap->decals.get().count(), 1u);
    EXPECT_EQ(w.get(id)->hull_damage.get().count(), 2u);
    EXPECT_EQ(w.get(id)->decals.get().count(), 2u);
}

TEST(Cow, DefaultHoldsAnEmptyValue) {
    const scenegraph::Cow<scenegraph::HullDamageStore> c;
    EXPECT_EQ(c.get().count(), 0u);
    EXPECT_EQ(c.get().revision(), 0u);
}

TEST(Cow, UnsharedMutateWritesInPlace) {
    scenegraph::Cow<scenegraph::DamageDecalRing> c;
    const scenegraph::DamageDecalRing* before = &c.get();
    c.mutate().add(glm::vec3(0.0f), glm::vec3(0.0f, 0.0f, 1.0f), 1.0f, 0.5f,
                   scenegraph::WeaponClass::Scorch, 0.0f);
    EXPECT_EQ(&c.get(), before);
    EXPECT_EQ(c.get().count(), 1u);
}

TEST(Cow, CopySharesAndAMovedFromCowStaysValid) {
    scenegraph::Cow<scenegraph::DamageDecalRing> a;
    a.mutate().add(glm::vec3(0.0f), glm::vec3(0.0f, 0.0f, 1.0f), 1.0f, 0.5f,
                   scenegraph::WeaponClass::Scorch, 0.0f);
    scenegraph::Cow<scenegraph::DamageDecalRing> b = a;
    EXPECT_EQ(&a.get(), &b.get());
    scenegraph::Cow<scenegraph::DamageDecalRing> c = std::move(a);
    EXPECT_EQ(&c.get(), &b.get());
    EXPECT_EQ(a.get().count(), 1u);  // NOLINT(bugprone-use-after-move): get() stays valid
}

}  // namespace
