#include <gtest/gtest.h>
#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>
#include "scenegraph/damage_decals.h"

using scenegraph::DamageDecal;
using scenegraph::DamageDecalRing;
using scenegraph::WeaponClass;

namespace {
const DamageDecal* first_active(const DamageDecalRing& ring) {
    for (const auto& d : ring.slots()) if (d.active) return &d;
    return nullptr;
}
}  // namespace

TEST(DamageDecalRing, AddCreatesOneActiveDecal) {
    DamageDecalRing ring;
    ring.add({1, 2, 3}, {0, 0, 1}, 0.2f, 0.5f, WeaponClass::Scorch, 10.0f);
    EXPECT_EQ(ring.count(), 1u);
    const DamageDecal* d = first_active(ring);
    ASSERT_NE(d, nullptr);
    EXPECT_FLOAT_EQ(d->point_body.x, 1.0f);
    EXPECT_FLOAT_EQ(d->intensity, 0.5f);
    EXPECT_EQ(d->weapon_class, WeaponClass::Scorch);
}

TEST(DamageDecalRing, IntensityClampsToOne) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 5.0f, WeaponClass::Scorch, 0.0f);
    EXPECT_FLOAT_EQ(first_active(ring)->intensity, 1.0f);
}

TEST(DamageDecalRing, CoLocatedSameClassHitsMergeNotAllocate) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 0.0f);
    // 0.05 < 0.5 * 0.2 = 0.1 -> merges
    ring.add({0.05f, 0, 0}, {0, 0, 1}, 0.2f, 0.3f, WeaponClass::Scorch, 1.0f);
    EXPECT_EQ(ring.count(), 1u);
    const DamageDecal* d = first_active(ring);
    EXPECT_FLOAT_EQ(d->intensity, 0.7f);   // 0.4 + 0.3
    EXPECT_FLOAT_EQ(d->birth_time, 1.0f);  // ember re-ignited
}

TEST(DamageDecalRing, DistantHitAllocatesSecondSlot) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 0.0f);
    ring.add({5, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 0.0f);
    EXPECT_EQ(ring.count(), 2u);
}

TEST(DamageDecalRing, DifferentClassDoesNotMerge) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 0.0f);
    ring.add({0.01f, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::HeatGlow, 0.0f);
    EXPECT_EQ(ring.count(), 2u);
}

TEST(DamageDecalRing, FullRingEvictsOldest) {
    DamageDecalRing ring;
    // Fill all 24 slots with spatially-distinct scorch decals.
    for (int i = 0; i < 24; ++i) {
        ring.add({static_cast<float>(i) * 10.0f, 0, 0}, {0, 0, 1},
                 0.2f, 0.4f, WeaponClass::Scorch, static_cast<float>(i));
    }
    EXPECT_EQ(ring.count(), 24u);
    // One more distinct hit evicts slot seq=1 (the first, at x=0).
    ring.add({999.0f, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 100.0f);
    EXPECT_EQ(ring.count(), 24u);
    for (const auto& d : ring.slots()) {
        if (d.active) EXPECT_NE(d.point_body.x, 0.0f);  // x=0 was evicted
    }
}

TEST(DamageDecalRing, MergeRefreshesFifoAgeSoReinforcedScarSurvives) {
    DamageDecalRing ring;
    // Fill all 24 slots; x=0 is the oldest (seq=1), x=10 the next-oldest.
    for (int i = 0; i < 24; ++i) {
        ring.add({static_cast<float>(i) * 10.0f, 0, 0}, {0, 0, 1},
                 0.2f, 0.4f, WeaponClass::Scorch, static_cast<float>(i));
    }
    // Reinforce the oldest decal (x=0) — a merge that refreshes its FIFO age.
    ring.add({0.0f, 0, 0}, {0, 0, 1}, 0.2f, 0.3f, WeaponClass::Scorch, 50.0f);
    EXPECT_EQ(ring.count(), 24u);  // merged, not allocated
    // A new distinct hit now evicts the next-oldest (x=10), not the refreshed x=0.
    ring.add({999.0f, 0, 0}, {0, 0, 1}, 0.2f, 0.4f, WeaponClass::Scorch, 60.0f);
    bool has_x0 = false, has_x10 = false;
    for (const auto& d : ring.slots()) {
        if (!d.active) continue;
        if (d.point_body.x == 0.0f) has_x0 = true;
        if (d.point_body.x == 10.0f) has_x10 = true;
    }
    EXPECT_TRUE(has_x0);    // refreshed by the merge — survives eviction
    EXPECT_FALSE(has_x10);  // now the oldest — evicted instead
}

TEST(DamageDecalRing, TickReclaimsColdHeatGlowButKeepsScorch) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.9f, WeaponClass::HeatGlow, 0.0f);
    ring.add({5, 0, 0}, {0, 0, 1}, 0.2f, 0.9f, WeaponClass::Scorch, 0.0f);
    ring.tick(1.0f);              // within 3 s lifetime
    EXPECT_EQ(ring.count(), 2u);
    ring.tick(3.5f);             // past 3 s — glow reclaimed, scorch stays
    EXPECT_EQ(ring.count(), 1u);
    EXPECT_EQ(first_active(ring)->weapon_class, WeaponClass::Scorch);
}

TEST(RelativeToBody, InvertsRotationAndScaleOfAnInstanceRelativePoint) {
    // The point arrives RELATIVE TO THE INSTANCE'S TRANSLATION (the floating
    // render origin: no large translation is ever inverted in float), so only
    // rotation·scale is undone.
    const glm::mat3 lin =
        glm::mat3(glm::rotate(glm::mat4(1.0f), glm::radians(90.0f),
                              glm::vec3(0, 0, 1))) * 2.0f;
    glm::vec3 body = scenegraph::relative_to_body(lin, glm::vec3(0, 2, 0));
    // World-Y maps back to +X in body after undoing the +90 deg Z rotation
    // and the x2 scale.
    EXPECT_NEAR(body.x, 1.0f, 1e-5f);
    EXPECT_NEAR(body.y, 0.0f, 1e-5f);
    EXPECT_NEAR(body.z, 0.0f, 1e-5f);
}

TEST(RelativeToBody, AMillionGUOutKeepsSubUlpOffsets) {
    // A game-scale hull (x0.01) 1e6 GU out: the caller subtracts the
    // translation in double, so a 0.004 GU offset -- far below float's
    // 1/16 GU at 1e6 -- still lands at 0.4 model units.
    const double tx = 1e6 + 0.3;
    const double hit_x = tx + 0.004;
    const glm::vec3 rel(static_cast<float>(hit_x - tx), 0.0f, 0.0f);
    glm::vec3 body = scenegraph::relative_to_body(glm::mat3(0.01f), rel);
    EXPECT_NEAR(body.x, 0.4f, 1e-4f);
}

TEST(DirToBody, NormalisesResult) {
    const glm::mat3 lin =
        glm::mat3(glm::rotate(glm::mat4(1.0f), glm::radians(90.0f),
                              glm::vec3(0, 0, 1))) * 3.0f;
    glm::vec3 body = scenegraph::dir_to_body(lin, glm::vec3(0, 2, 0));
    EXPECT_NEAR(glm::length(body), 1.0f, 1e-4f);
    // Direction must be correct, not just unit length: world +Y maps to
    // body +X after undoing the +90 deg Z rotation. (A hardcoded unit
    // return would pass the length check alone.)
    EXPECT_NEAR(body.x, 1.0f, 1e-4f);
    EXPECT_NEAR(body.y, 0.0f, 1e-4f);
    EXPECT_NEAR(body.z, 0.0f, 1e-4f);
}

TEST(DirToBody, ZeroStaysZero) {
    EXPECT_EQ(scenegraph::dir_to_body(glm::mat3(2.0f), glm::vec3(0.0f)),
              glm::vec3(0.0f));
}

TEST(DamageDecalRing, HeatGlowDoesNotMergeSoEachGlowCoolsIndependently) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.5f, WeaponClass::HeatGlow, 0.0f);
    // Co-located: would merge if it were Scorch, but HeatGlow must allocate a
    // separate slot so each transient glow ages and cools on its own.
    ring.add({0.01f, 0, 0}, {0, 0, 1}, 0.2f, 0.5f, WeaponClass::HeatGlow, 1.0f);
    EXPECT_EQ(ring.count(), 2u);
}

TEST(DamageDecalRing, ScorchSurvivesHeatGlowFlooding) {
    DamageDecalRing ring;
    // One persistent Scorch, the oldest decal (seq=1).
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 1.0f, WeaponClass::Scorch, 0.0f);
    // Flood with far more distinct HeatGlow decals than free slots remain.
    for (int i = 0; i < 40; ++i) {
        ring.add({static_cast<float>(i + 1) * 10.0f, 0, 0}, {0, 0, 1},
                 0.2f, 0.5f, WeaponClass::HeatGlow, static_cast<float>(i));
    }
    EXPECT_EQ(ring.count(), 24u);
    // Eviction must prefer the transient HeatGlow; the oldest-overall Scorch
    // survives the phaser flood.
    bool scorch_present = false;
    for (const auto& d : ring.slots()) {
        if (d.active && d.weapon_class == WeaponClass::Scorch) scorch_present = true;
    }
    EXPECT_TRUE(scorch_present) << "phaser flooding evicted the persistent scorch";
}

// ── Collision scuffs (spec 2026-09-20 §1–§3) ────────────────────────────────

TEST(TangentOnSurface, ProjectsTheHintOntoThePlaneAndNormalises) {
    const glm::vec3 t = scenegraph::tangent_on_surface({0, 0, 1}, {2.0f, 0.0f, 5.0f});
    EXPECT_NEAR(t.x, 1.0f, 1e-5f);
    EXPECT_NEAR(t.y, 0.0f, 1e-5f);
    EXPECT_NEAR(t.z, 0.0f, 1e-5f);
}

TEST(TangentOnSurface, ZeroOrParallelHintDerivesAUnitPerpendicular) {
    for (const glm::vec3 hint : {glm::vec3(0.0f), glm::vec3(0, 0, 3)}) {
        const glm::vec3 t = scenegraph::tangent_on_surface({0, 0, 1}, hint);
        EXPECT_NEAR(glm::length(t), 1.0f, 1e-5f);
        EXPECT_NEAR(glm::dot(t, glm::vec3(0, 0, 1)), 0.0f, 1e-5f);
    }
    // Deterministic: the same inputs always give the same tangent.
    EXPECT_EQ(scenegraph::tangent_on_surface({0, 1, 0}, {}),
              scenegraph::tangent_on_surface({0, 1, 0}, {}));
}

TEST(DamageDecalRing, ScuffStoresAUnitTangentOrthogonalToItsNormal) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.5f, WeaponClass::Scuff, 0.0f,
             /*tangent=*/{3.0f, 0.0f, 9.0f});
    const DamageDecal* d = first_active(ring);
    ASSERT_NE(d, nullptr);
    EXPECT_EQ(d->weapon_class, WeaponClass::Scuff);
    EXPECT_NEAR(d->tangent_body.x, 1.0f, 1e-5f);
    EXPECT_NEAR(glm::dot(d->tangent_body, d->normal_body), 0.0f, 1e-5f);
}

TEST(DamageDecalRing, ScuffWithNoTangentStillGetsAUnitPerpendicular) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.5f, WeaponClass::Scuff, 0.0f);
    const DamageDecal* d = first_active(ring);
    ASSERT_NE(d, nullptr);
    EXPECT_NEAR(glm::length(d->tangent_body), 1.0f, 1e-5f);
    EXPECT_NEAR(glm::dot(d->tangent_body, d->normal_body), 0.0f, 1e-5f);
}

TEST(DamageDecalRing, CoLocatedScuffsMergeAndTakeTheFreshTangent) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 0.0f, {1, 0, 0});
    ring.add({1, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 1.0f, {0, 1, 0});
    EXPECT_EQ(ring.count(), 1u);
    const DamageDecal* d = first_active(ring);
    ASSERT_NE(d, nullptr);
    EXPECT_NEAR(d->intensity, 0.8f, 1e-5f);
    EXPECT_NEAR(d->tangent_body.y, 1.0f, 1e-5f);
}

TEST(DamageDecalRing, ScuffDoesNotMergeIntoAScorchAtTheSamePoint) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scorch, 0.0f);
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 1.0f, {1, 0, 0});
    EXPECT_EQ(ring.count(), 2u);
}

TEST(DamageDecalRing, ScuffEvictsHeatGlowBeforeAnyScorch) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 1.0f, WeaponClass::Scorch, 0.0f);   // oldest
    for (int i = 0; i < 23; ++i) {
        ring.add({static_cast<float>(i + 1) * 10.0f, 0, 0}, {0, 0, 1},
                 0.2f, 0.5f, WeaponClass::HeatGlow, static_cast<float>(i));
    }
    ASSERT_EQ(ring.count(), 24u);
    ring.add({999, 0, 0}, {0, 0, 1}, 0.2f, 0.5f, WeaponClass::Scuff, 50.0f, {1, 0, 0});
    bool scorch_present = false;
    for (const auto& d : ring.slots())
        if (d.active && d.weapon_class == WeaponClass::Scorch) scorch_present = true;
    EXPECT_TRUE(scorch_present) << "a scuff evicted the persistent scorch instead of a HeatGlow";
}

TEST(DamageDecalRing, RingOfPersistentClassesEvictsTheOldestOverall) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 1.0f, WeaponClass::Scuff, 0.0f, {1, 0, 0});  // seq 1
    for (int i = 0; i < 23; ++i) {
        ring.add({static_cast<float>(i + 1) * 10.0f, 0, 0}, {0, 0, 1},
                 0.2f, 0.5f, WeaponClass::Scorch, static_cast<float>(i));
    }
    ASSERT_EQ(ring.count(), 24u);
    ring.add({999, 0, 0}, {0, 0, 1}, 0.2f, 0.5f, WeaponClass::Scuff, 50.0f, {1, 0, 0});
    for (const auto& d : ring.slots())
        if (d.active) EXPECT_NE(d.point_body.x, 0.0f) << "the oldest (x=0) scuff should be gone";
}

TEST(DamageDecalRing, TickNeverReclaimsAScuff) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 0.2f, 1.0f, WeaponClass::Scuff, 0.0f, {1, 0, 0});
    ring.tick(1e6f);
    EXPECT_EQ(ring.count(), 1u);
}

// ── Dent weight: impacts crumple (1), grinds scrape (0) ─────────────────────

TEST(DamageDecalRing, ScuffStoresItsDentWeight) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.5f, WeaponClass::Scuff, 0.0f,
             /*tangent=*/{1, 0, 0}, /*dent=*/1.0f);
    const DamageDecal* d = first_active(ring);
    ASSERT_NE(d, nullptr);
    EXPECT_FLOAT_EQ(d->dent, 1.0f);
}

TEST(DamageDecalRing, DentWeightDefaultsToScrape) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.5f, WeaponClass::Scuff, 0.0f, {1, 0, 0});
    EXPECT_FLOAT_EQ(first_active(ring)->dent, 0.0f);
}

TEST(DamageDecalRing, MergingAGrindIntoAnImpactKeepsTheDent) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 0.0f, {1, 0, 0}, 1.0f);
    ring.add({1, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 1.0f, {1, 0, 0}, 0.0f);
    ASSERT_EQ(ring.count(), 1u);
    EXPECT_FLOAT_EQ(first_active(ring)->dent, 1.0f);
    // ...and an impact landing on a scrape upgrades it.
    ring.add({1, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 2.0f, {1, 0, 0}, 0.0f);
    DamageDecalRing ring2;
    ring2.add({0, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 0.0f, {1, 0, 0}, 0.0f);
    ring2.add({1, 0, 0}, {0, 0, 1}, 5.0f, 0.4f, WeaponClass::Scuff, 1.0f, {1, 0, 0}, 1.0f);
    EXPECT_FLOAT_EQ(first_active(ring2)->dent, 1.0f);
}

// A co-located Scorch merge deepens the one deposit (intensity adds, capped at 1).
TEST(DamageDecalRing, ScorchMergeAddsIntensity) {
    DamageDecalRing ring;
    ring.add({0, 0, 0}, {0, 0, 1}, 1.0f, 0.25f, WeaponClass::Scorch, 0.0f);
    ring.add({0, 0, 0}, {0, 0, 1}, 1.0f, 0.25f, WeaponClass::Scorch, 1.0f);
    ASSERT_EQ(ring.count(), 1u);
    EXPECT_FLOAT_EQ(first_active(ring)->intensity, 0.5f);
}

// A frame packet's world snapshot shares each instance's ring (cow.h); the
// per-frame tick must clone it only when it reclaims something, or every
// ring would be copied every frame while a packet is in flight.
TEST(DamageDecalRing, CowTickClonesOnlyWhenItReclaims) {
    scenegraph::Cow<DamageDecalRing> live;
    live.mutate().add({0, 0, 0}, {0, 0, 1}, 0.2f, 0.9f, WeaponClass::HeatGlow, 0.0f);
    live.mutate().add({5, 0, 0}, {0, 0, 1}, 0.2f, 0.9f, WeaponClass::Scorch, 0.0f);
    const scenegraph::Cow<DamageDecalRing> snapshot = live;

    scenegraph::tick_decals(live, 1.0f);    // within the glow lifetime
    EXPECT_EQ(&live.get(), &snapshot.get()) << "nothing reclaimed: still shared";
    EXPECT_EQ(live.get().count(), 2u);

    scenegraph::tick_decals(live, 3.5f);    // the glow goes cold
    EXPECT_NE(&live.get(), &snapshot.get());
    EXPECT_EQ(live.get().count(), 1u);
    EXPECT_EQ(snapshot.get().count(), 2u) << "the snapshot never changes";
}
