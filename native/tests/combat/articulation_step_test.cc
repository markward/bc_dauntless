// The native articulation step (articulation_step.h; Stage 3c Task 12) on
// hand-built mirror rows: the math against bits the frozen Python oracle
// (once tests/helpers/oracle_articulation.py) printed, and tick_ship's
// transition
// machine -- relabel, drop, snap. The whole-step differential is
// tests/integration/test_native_articulation_differential.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <cstdint>
#include <string>
#include <vector>

#include "dauntless/combat/articulation_step.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::articulation;
using dauntless::TransformStore;

namespace {

constexpr int kCruise = static_cast<int>(ArtState::Cruise);
constexpr int kYellow = static_cast<int>(ArtState::Yellow);
constexpr int kRed = static_cast<int>(ArtState::Red);

// The frozen oracle's pose_from6((0.5, -1.0, 0.25, 30.0, 10.0, -20.0))
RigPose pose_p() {
    RigPose p;
    const double r[9] = {0x1.d9d033a6cb461p-1,  0x1.82da5b38b04e6p-2,
                         -0x1.e688521467b58p-6, -0x1.58e869f82dce2p-2,
                         0x1.9175d46546540p-1,  -0x1.0ae549a7175e3p-1,
                         -0x1.63a1a7e0b7389p-3, 0x1.f838b8c811c16p-2,
                         0x1.b4ab2f290beabp-1};
    for (int i = 0; i < 9; ++i) p.r[i] = r[i];
    p.t[0] = 0.5;
    p.t[1] = -1.0;
    p.t[2] = 0.25;
    return p;
}

void expect_bits(const RigPose& got, const RigPose& want) {
    for (int i = 0; i < 9; ++i) EXPECT_EQ(got.r[i], want.r[i]) << "r" << i;
    for (int i = 0; i < 3; ++i) EXPECT_EQ(got.t[i], want.t[i]) << "t" << i;
}

struct World {
    TransformStore store;
    Mirror m{store};
    std::string leaf = "bop";

    // A ShipClass row on `leaf`, with one part "wing": cruise and yellow at
    // pose_p(), red and warp the NIF pose; spreads as _swing_spreads gives
    // (rotation only, no anchor travel worth the name).
    int64_t ship() {
        auto [xi, xg] = store.alloc();
        const int64_t h = m.register_row(Kind::Object, xi, xg);
        m.set_i(h, Field::is_ship_class, 1);
        RigPart part;
        part.name = "wing";
        part.transition_seconds = 2.0;
        part.poses[kCruise] = pose_p();
        part.poses[kYellow] = pose_p();
        bool raised = false;
        part.rot_spread = rot_angle(RigPose{}, pose_p());
        part.trans_spread =
            dist(apply(RigPose{}, {0, 0, 0}), apply(pose_p(), {0, 0, 0}),
                 raised);
        m.set_rig(leaf, Rig{part});
        m.set_art_leaf(h, &leaf);
        return h;
    }

    void force(int state) {
        m.set_global_i(Global::art_dev_override, state);
    }
};

}  // namespace

// ── The math, against the oracle's bits ─────────────────────────────────

TEST(ArticulationMath, SlerpAtTheEndsAndHalfway) {
    bool raised = false;
    const Quat q0{1.0, 0.0, 0.0, 0.0};
    // oracle _to_quat(euler_to_matrix(0, 0, 90))
    const Quat q1{0x1.6a09e667f3bcdp-1, 0.0, 0.0, 0x1.6a09e667f3bccp-1};
    EXPECT_EQ(slerp(q0, q1, 0.0, raised), q0);
    EXPECT_EQ(slerp(q0, q1, 1.0, raised), q1);
    const Quat half{0x1.d906bcf328d47p-1, 0.0, 0.0, 0x1.87de2a6aea963p-2};
    EXPECT_EQ(slerp(q0, q1, 0.5, raised), half);
    EXPECT_FALSE(raised);
}

TEST(ArticulationMath, InterpolateSwingsAboutTheAnchor) {
    bool raised = false;
    const RigPose got =
        interpolate(RigPose{}, pose_p(), {0.3, -1.2, 0.4}, 0.4, raised);
    RigPose want;
    const double r[9] = {0x1.f9b112dd5408ap-1,  0x1.3f3a03a235055p-3,
                         0x1.c83130cc05c7cp-7,  -0x1.315e46b15f5e3p-3,
                         0x1.edbd3ec4f4b1dp-1,  -0x1.bfe210cdb745cp-3,
                         -0x1.853b18266528ep-5, 0x1.b61d0a83ec862p-3,
                         0x1.f38e37f4d1ebfp-1};
    for (int i = 0; i < 9; ++i) want.r[i] = r[i];
    want.t[0] = 0x1.8565e31f1b1fap-3;
    want.t[1] = -0x1.52b8acda97624p-2;
    want.t[2] = 0x1.9965ea73fcc06p-4;
    expect_bits(got, want);
    EXPECT_FALSE(raised);
    // u clamps: at or below 0 the start, at or above 1 the end.
    expect_bits(interpolate(RigPose{}, pose_p(), {0, 0, 0}, -1.0, raised),
                RigPose{});
    expect_bits(interpolate(RigPose{}, pose_p(), {0, 0, 0}, 2.0, raised),
                pose_p());
}

TEST(ArticulationMath, AnOverflowingSquareRaises) {
    // _dist's `(a[i] - b[i]) ** 2`: Python raises OverflowError.
    bool raised = false;
    dist({1e200, 0.0, 0.0}, {0.0, 0.0, 0.0}, raised);
    EXPECT_TRUE(raised);
    raised = false;
    dist({3.0, 0.0, 4.0}, {0.0, 0.0, 0.0}, raised);
    EXPECT_FALSE(raised);
}

// ── The transition machine ──────────────────────────────────────────────

TEST(ArticulationStep, ANewTransitionStartsFromTheCurrentPose) {
    World w;
    const int64_t h = w.ship();   // an NPC with no target: cruise
    const ArtStepResult r = step(w.m, h, 0.5);
    EXPECT_TRUE(r.stepped);
    EXPECT_TRUE(r.moved);
    EXPECT_TRUE(r.written);
    EXPECT_TRUE(r.flag_flipped);
    const ArtShipState& s = w.m.art_state(h);
    EXPECT_TRUE(s.poses_set);
    EXPECT_TRUE(s.transitions_set);
    ASSERT_EQ(s.transitions.size(), 1u);
    EXPECT_EQ(s.transitions[0].state, kCruise);
    expect_bits(s.transitions[0].pose0, RigPose{});
    EXPECT_EQ(s.transitions[0].duration, 2.0);   // a full swing
    EXPECT_EQ(s.transitions[0].u, 0.25);
    ASSERT_EQ(s.poses.size(), 1u);
    EXPECT_EQ(w.m.get_i(h, Field::has_posed_parts), 1);
    ASSERT_EQ(w.m.object(h)->part_poses.size(), 1u);
    EXPECT_FALSE(w.m.object(h)->part_poses[0].identity);
}

TEST(ArticulationStep, AnEqualTargetPoseRelabelsTheTransition) {
    World w;
    const int64_t h = w.ship();
    w.force(kCruise);
    step(w.m, h, 0.5);
    // Yellow's pose is cruise's: the transition keeps running, relabelled.
    w.force(kYellow);
    const ArtStepResult r = step(w.m, h, 0.5);
    EXPECT_TRUE(r.moved);
    const ArtShipState& s = w.m.art_state(h);
    ASSERT_EQ(s.transitions.size(), 1u);
    EXPECT_EQ(s.transitions[0].state, kYellow);
    expect_bits(s.transitions[0].pose0, RigPose{});   // not restarted
    EXPECT_EQ(s.transitions[0].u, 0.5);
    EXPECT_EQ(s.transitions[0].duration, 2.0);
}

TEST(ArticulationStep, ATransitionIsDroppedWhenThePoseIsAlreadyThere) {
    World w;
    const int64_t h = w.ship();
    // At cruise's pose, with a transition still heading for red (identity).
    ArtShipState st;
    st.poses_set = st.transitions_set = true;
    st.poses.push_back({"wing", pose_p()});
    ArtTransition tr;
    tr.name = "wing";
    tr.state = kRed;
    tr.u = 0.3;
    tr.duration = 2.0;
    st.transitions.push_back(tr);
    w.m.set_art_state(h, st);
    w.force(kCruise);
    const ArtStepResult r = step(w.m, h, 0.5);
    EXPECT_TRUE(r.stepped);
    EXPECT_FALSE(r.moved);
    EXPECT_TRUE(r.written);    // the drop changed the state
    const ArtShipState& s = w.m.art_state(h);
    EXPECT_TRUE(s.transitions.empty());
    ASSERT_EQ(s.poses.size(), 1u);
    expect_bits(s.poses[0].pose, pose_p());
    // Settled: nothing to do, nothing written.
    const ArtStepResult again = step(w.m, h, 0.5);
    EXPECT_FALSE(again.moved);
    EXPECT_FALSE(again.written);
}

TEST(ArticulationStep, AtUOfOneThePoseSnapsToTheTarget) {
    World w;
    const int64_t h = w.ship();
    ArtShipState st;
    st.poses_set = st.transitions_set = true;
    st.poses.push_back({"wing", RigPose{}});
    ArtTransition tr;
    tr.name = "wing";
    tr.state = kCruise;
    tr.u = 0.95;
    tr.duration = 1.0;
    st.transitions.push_back(tr);
    w.m.set_art_state(h, st);
    const ArtStepResult r = step(w.m, h, 0.1);
    EXPECT_TRUE(r.moved);
    const ArtShipState& s = w.m.art_state(h);
    EXPECT_TRUE(s.transitions.empty());
    ASSERT_EQ(s.poses.size(), 1u);
    expect_bits(s.poses[0].pose, pose_p());   // exactly the target
}

TEST(ArticulationStep, ThePlayerFollowsItsAlertLevel) {
    World w;
    const int64_t h = w.ship();
    w.m.set_global_i(Global::RED_ALERT, 2);
    w.m.set_global_i(Global::YELLOW_ALERT, 1);
    w.m.set_global_i(Global::player_handle, h);
    w.m.set_i(h, Field::has_target, 1);     // ignored for the player
    w.m.set_i(h, Field::alert_level, 1);    // yellow
    step(w.m, h, 0.5);
    EXPECT_EQ(w.m.art_state(h).transitions[0].state, kYellow);
    w.m.set_i(h, Field::alert_level, 2);    // red: back toward identity
    step(w.m, h, 0.5);
    EXPECT_EQ(w.m.art_state(h).transitions[0].state, kRed);
}

TEST(ArticulationStep, AWarpingPlayerAtRedAlertReadsWarp) {
    // state_for's order: warp outranks the player's alert level.
    World w;
    const int64_t h = w.ship();
    w.m.set_global_i(Global::RED_ALERT, 2);
    w.m.set_global_i(Global::YELLOW_ALERT, 1);
    w.m.set_global_i(Global::player_handle, h);
    w.m.set_i(h, Field::alert_level, 2);    // red
    // At cruise's pose, so either state (both the NIF pose) moves the wing.
    ArtShipState st;
    st.poses_set = st.transitions_set = true;
    st.poses.push_back({"wing", pose_p()});
    w.m.set_art_state(h, st);
    const int64_t warp = w.m.register_row(Kind::Subsystem);
    w.m.set_ref(h, Field::_warp_engine_subsystem, warp);
    w.m.set_i(warp, Field::_warp_state, 1);  // not WES_NOT_WARPING
    step(w.m, h, 0.5);
    ASSERT_EQ(w.m.art_state(h).transitions.size(), 1u);
    EXPECT_EQ(w.m.art_state(h).transitions[0].state,
              static_cast<int>(ArtState::Warp));
    // Out of warp again: the alert level decides (red; the same target
    // pose, so the transition is relabelled).
    w.m.set_i(warp, Field::_warp_state, 0);
    step(w.m, h, 0.5);
    ASSERT_EQ(w.m.art_state(h).transitions.size(), 1u);
    EXPECT_EQ(w.m.art_state(h).transitions[0].state, kRed);
}

TEST(ArticulationStep, RiglessAndRefusedShipsAreLeftAlone) {
    World w;
    const int64_t h = w.ship();
    // No leaf (a scriptless ship): rigless, no refusal.
    w.m.set_art_leaf(h, nullptr);
    ArtStepResult r = step(w.m, h, 0.5);
    EXPECT_FALSE(r.stepped);
    EXPECT_EQ(r.refusal, -1);
    // An unrepresentable state push: refused, untouched.
    w.m.set_art_leaf(h, &w.leaf);
    ArtShipState bad;
    bad.unrepresentable = true;
    w.m.set_art_state(h, bad);
    r = step(w.m, h, 0.5);
    EXPECT_EQ(r.refusal, static_cast<int32_t>(ArtRefusal::STATE));
    EXPECT_TRUE(w.m.art_state(h).unrepresentable);
    // A pose so far off that its new transition's duration would raise in
    // Python (_dist overflows): refused, and the state left as it was.
    ArtShipState far;
    far.poses_set = far.transitions_set = true;
    RigPose there;
    there.t[0] = 1e200;
    far.poses.push_back({"wing", there});
    w.m.set_art_state(h, far);
    r = step(w.m, h, 0.5);
    EXPECT_EQ(r.refusal, static_cast<int32_t>(ArtRefusal::MATH));
    EXPECT_TRUE(w.m.art_state(h).transitions.empty());
    EXPECT_EQ(w.m.art_state(h).poses[0].pose.t[0], 1e200);
}
