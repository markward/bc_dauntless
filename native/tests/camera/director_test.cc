#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <deque>
#include <map>
#include <optional>
#include <random>
#include <string>
#include <utility>
#include <vector>

#include "dauntless/camera/cinematic_director.h"
#include "dauntless/camera/cinematic_tuning.h"
#include "dauntless/camera/finishing.h"
#include "dauntless/camera/shot.h"
#include "scene_fixtures.h"

using namespace dauntless::camera;
using namespace dauntless::camera::fixtures;

namespace {

// 1/64 s is exact in binary, so shot ages and cooldowns add up without rounding
// and the tests can mirror the director's clocks frame for frame.
constexpr double kDt = 1.0 / 64.0;
constexpr int kFps = 64;
constexpr uint32_t kSeed = 20261204;

bool is(const CinematicDirector& d, const char* name) { return std::string(d.current_shot()) == name; }

bool in(const std::string& s, std::initializer_list<const char*> names) {
    for (const char* n : names)
        if (s == n) return true;
    return false;
}

ShotKind kind_named(const std::string& name) {
    for (int k = 0; k <= int(ShotKind::Establishing); ++k)
        if (name == shot_name(ShotKind(k))) return ShotKind(k);
    ADD_FAILURE() << "no shot named " << name;
    return ShotKind::Orbit;
}

// atan2 form: acos cannot resolve angles below ~1e-8.
double angle(const Vec3& a, const Vec3& b) { return std::atan2(length(cross(a, b)), dot(a, b)); }

// Cut with next_shot() until the cut lands on `want`; returns the cut frame.
std::optional<CameraPose> seek(CinematicDirector& d, const SceneView& s, const char* want, double dt = kDt) {
    for (int i = 0; i < 1000; ++i) {
        d.next_shot();
        auto p = d.update(s, dt);
        if (p && p->cut && is(d, want)) return p;
    }
    return std::nullopt;
}

// A ship that is neither us nor our target, 30 GU off our right side.
ShipView bystander() { return ship(5, {30, 0, 0}, {0, 1, 0}, 2.0); }

// Share of each kind over many consecutive next_shot() cuts. The pick never
// repeats the current kind, so the cuts form a Markov chain with
// P(i -> j) = w_j / (W - w_i) for j != i (W = the sum over the valid kinds).
// The expected share is that chain's stationary distribution, found by power
// iteration; it differs from the plain w_j / W by a few points.
std::map<std::string, double> no_repeat_shares(const std::vector<std::pair<const char*, double>>& table) {
    const size_t n = table.size();
    double total = 0;
    for (const auto& e : table) total += e.second;
    std::vector<double> pi(n, 1.0 / double(n));
    for (int it = 0; it < 2000; ++it) {
        std::vector<double> next(n, 0.0);
        for (size_t i = 0; i < n; ++i)
            for (size_t j = 0; j < n; ++j)
                if (i != j) next[j] += pi[i] * table[j].second / (total - table[i].second);
        pi = next;
    }
    std::map<std::string, double> out;
    for (size_t i = 0; i < n; ++i) out[table[i].first] = pi[i];
    return out;
}

void check_weights(const SceneView& s, const std::vector<std::pair<const char*, double>>& table) {
    CinematicDirector d(kSeed);
    ASSERT_TRUE(d.update(s, kDt).has_value());
    std::map<std::string, int> count;
    const int cuts = 2000;
    for (int i = 0; i < cuts; ++i) {
        d.next_shot();
        auto p = d.update(s, kDt);
        ASSERT_TRUE(p.has_value());
        ASSERT_TRUE(p->cut) << "cut " << i;
        ++count[d.current_shot()];
    }
    const auto want = no_repeat_shares(table);
    for (const auto& [name, n] : count) EXPECT_TRUE(want.count(name)) << name << " is not in the table";
    for (const auto& [name, share] : want)
        EXPECT_NEAR(double(count[name]) / cuts, share, 0.03) << name;
}

}  // namespace

TEST(Director, CutTiming) {
    // Chase and orbit run on the shared shot clock, [kShotMinS, kShotMaxS]. The
    // others draw their own length in the spike (flyby 6.0-8.4 s while moving,
    // near_miss 5.1-6.7, underpass 5.4-7.0, glide 6.5-9.0, drone 6.0-9.0).
    constexpr double kLongestOwnLengthS = 9.0;
    SceneView s = cruise_scene();
    CinematicDirector d(kSeed);
    std::string cur;
    int frames = 0, shots = 0;
    for (int i = 0; i < 600 * kFps; ++i) {
        auto p = d.update(s, kDt);
        ASSERT_TRUE(p.has_value());
        if (p->cut) {
            if (!cur.empty()) {
                const double len = frames * kDt;
                EXPECT_NE(cur, d.current_shot()) << "a shot followed itself at frame " << i;
                EXPECT_GE(len, kShotMinS) << cur;
                if (in(cur, {"chase", "orbit"})) EXPECT_LE(len, kShotMaxS + kDt) << cur;
                else EXPECT_LE(len, kLongestOwnLengthS + kDt) << cur;
                ++shots;
            }
            cur = d.current_shot();
            frames = 0;
        }
        ++frames;
    }
    EXPECT_GT(shots, 600 / 9);
}

TEST(Director, CruiseWeights) {
    SceneView s = cruise_scene();
    s.others.push_back(bystander());  // bystander is valid; no target, moving: cruise
    check_weights(s, {{"flyby", kCruiseWFlyby}, {"near_miss", kCruiseWNearMiss},
                      {"drone", kCruiseWDrone}, {"underpass", kCruiseWUnderpass},
                      {"glide", kCruiseWGlide}, {"bystander", kCruiseWBystander},
                      {"orbit", kCruiseWOrbit}, {"chase", kCruiseWChase}});
}

TEST(Director, CombatWeights) {
    // Target at 40 GU and a bystander: every combat kind is valid, establishing
    // included (three ships within kActionGu).
    SceneView s = combat_scene(40.0);
    s.others.push_back(bystander());
    for (int k = 0; k <= int(ShotKind::Establishing); ++k)
        if (ShotKind(k) != ShotKind::Torpedo && ShotKind(k) != ShotKind::Kill)
            ASSERT_TRUE(shot_valid(ShotKind(k), s)) << shot_name(ShotKind(k));
    check_weights(s, {{"drone", kCombatWDrone}, {"crossfire", kCombatWCrossfire},
                      {"bystander", kCombatWBystander}, {"near_miss", kCombatWNearMiss},
                      {"establishing", kCombatWEstablishing}, {"ots", kCombatWOts},
                      {"reverse", kCombatWReverse}, {"gunner", kCombatWGunner},
                      {"chase", kCombatWChase}, {"flyby", kCombatWFlyby},
                      {"underpass", kCombatWUnderpass}});
}

TEST(Director, ParkedWeights) {
    SceneView s = cruise_scene();
    s.player.vel = {};  // stopped, no target: parked
    check_weights(s, {{"orbit", kParkedWOrbit}, {"glide", kParkedWGlide},
                      {"flyby", kParkedWFlyby}, {"underpass", kParkedWUnderpass}});
}

TEST(Director, LostSubjectCutsSameFrame) {
    SceneView s = combat_scene(40.0);
    CinematicDirector d(kSeed);
    ASSERT_TRUE(seek(d, s, "ots"));
    for (int i = 0; i < kFps / 2; ++i) ASSERT_FALSE(d.update(s, kDt)->cut);
    SceneView lost = s;  // the target is gone
    lost.target_id.reset();
    lost.others.clear();
    auto p = d.update(lost, kDt);
    ASSERT_TRUE(p.has_value());
    EXPECT_TRUE(p->cut);
    EXPECT_FALSE(is(d, "ots"));
    EXPECT_NE(p->subject, std::optional<int64_t>(2));
}

namespace {
// A ship (id 7) `dist` GU ahead turns dying after half a second.
std::pair<bool, bool> kill_at(double dist) {
    SceneView s = cruise_scene();
    s.others.push_back(ship(7, {0, dist, 0}, {1, 0, 0}, 3.0));
    CinematicDirector d(kSeed);
    for (int i = 0; i < kFps / 2; ++i) d.update(s, kDt);
    s.others[0].dying = true;
    auto p = d.update(s, kDt);
    const bool kill_now = is(d, "kill") && p->cut && p->subject == std::optional<int64_t>(7);
    bool kill_later = false;
    for (int i = 0; i < 10 * kFps; ++i) {
        d.update(s, kDt);
        kill_later = kill_later || is(d, "kill");
    }
    return {kill_now, kill_later};
}
}  // namespace

TEST(Director, KillInRange) {
    EXPECT_LT(800.0, kKillRangeGu);
    EXPECT_TRUE(kill_at(800.0).first);
}

TEST(Director, KillOutOfRange) {
    EXPECT_GT(1000.0, kKillRangeGu);
    const auto [now, later] = kill_at(1000.0);
    EXPECT_FALSE(now);
    EXPECT_FALSE(later);
}

TEST(Director, TorpedoChanceAndCooldown) {
    // A launch is eligible (spike _direct) when the target is live, the current
    // shot has run more than kTorpCutMinShotAgeS, it is not a torpedo or kill
    // shot, and kTorpCooldownS has passed since the last torpedo cut.
    const SceneView base = combat_scene(40.0);
    CinematicDirector d(kSeed);
    const int launches = 4000, life = 2 * kFps;  // one launch a second, each flies 2 s
    std::deque<std::pair<int64_t, long>> flying;  // id, launch frame
    int64_t next_id = 100;
    int launched = 0, eligible = 0, cuts = 0, age = 0;
    std::optional<long> last_cut;
    std::string cur;
    for (long f = 0; launched < launches || f % kFps != 0; ++f) {
        while (!flying.empty() && f - flying.front().second >= life) flying.pop_front();
        bool elig = false;
        if (f > 0 && f % kFps == 0 && launched < launches) {
            flying.push_back({next_id++, f});
            ++launched;
            elig = !in(cur, {"torpedo", "kill"}) && age * kDt > kTorpCutMinShotAgeS &&
                   (!last_cut || (f - *last_cut) * kDt >= kTorpCooldownS);
        }
        SceneView s = base;
        for (const auto& [id, at] : flying) {
            TorpView t;
            t.id = id;
            t.pos = {0, 3.0 + 8.0 * (f - at) * kDt, 0};
            t.vel = {0, 8, 0};
            t.target_id = 2;
            s.player_torps.push_back(t);
        }
        auto p = d.update(s, kDt);
        ASSERT_TRUE(p.has_value());
        if (p->cut) {
            cur = d.current_shot();
            age = 0;
        }
        ++age;
        if (p->cut && cur == "torpedo") {
            EXPECT_TRUE(elig) << "torpedo cut on an ineligible launch at frame " << f;
            if (last_cut) EXPECT_GE((f - *last_cut) * kDt, kTorpCooldownS);
            last_cut = f;
            ++cuts;
        }
        eligible += elig;
    }
    ASSERT_GT(eligible, 300);
    EXPECT_NEAR(double(cuts) / eligible, kTorpCutChance, 0.03) << cuts << " / " << eligible;
}

TEST(Director, FireCutChance) {
    // A rising edge is eligible (spike _direct) when the target is live and the
    // current shot has run more than kFireCutMinShotAgeS and is not already a
    // combat angle. Every kind the cut can choose is valid in this scene. To see
    // many edges, each period starts a fresh shot (next_shot) and fires 100
    // frames (1.5625 s) into it.
    SceneView s = combat_scene(40.0);
    s.others.push_back(bystander());
    CinematicDirector d(kSeed);
    const int edges = 6000, period = 104, fire_at = 100;
    ASSERT_GT(fire_at * kDt, kFireCutMinShotAgeS);
    int eligible = 0, cuts = 0, age = 0;
    std::string cur;
    for (long f = 0; f < long(edges) * period; ++f) {
        if (f % period == 0) d.next_shot();
        const bool edge = f % period == fire_at;
        s.player_firing = edge;  // one frame on, the rest off
        const bool elig = edge && age * kDt > kFireCutMinShotAgeS &&
                          !in(cur, {"gunner", "reverse", "ots", "torpedo", "crossfire", "drone",
                                    "bystander", "kill"});
        auto p = d.update(s, kDt);
        ASSERT_TRUE(p.has_value());
        if (p->cut) {
            cur = d.current_shot();
            age = 0;
        }
        ++age;
        // (An ineligible edge can still coincide with a watchdog cut, so only
        // eligible edges are counted.)
        if (elig) {
            ++eligible;
            cuts += p->cut && in(cur, {"crossfire", "drone", "bystander", "gunner", "reverse", "ots"});
        }
    }
    ASSERT_GT(eligible, 1000);
    EXPECT_NEAR(double(cuts) / eligible, kFireCutChance, 0.03) << cuts << " / " << eligible;
}

TEST(Director, NextShot) {
    SceneView s = cruise_scene();
    CinematicDirector d(kSeed);
    EXPECT_TRUE(d.update(s, kDt)->cut);  // the first frame starts a shot
    for (int i = 0; i < kFps / 2; ++i) ASSERT_FALSE(d.update(s, kDt)->cut);
    const std::string before = d.current_shot();
    d.next_shot();
    auto p = d.update(s, kDt);
    EXPECT_TRUE(p->cut);
    EXPECT_NE(before, d.current_shot());
}

namespace {
// A hull of radius 2000 centred on `at`: the clearance pushes the lens 2040 GU
// out, so whatever sits at `at` shrinks to a speck in every lens.
ShipView swallowing_hull(Vec3 at) { return ship(9, at, {0, 1, 0}, 2000.0); }

// Cruise: half a second in, the player is a speck for `lost` frames (dt 0.01),
// then visible again. Returns the cuts seen from then on.
int watchdog_cuts(int lost) {
    const double dt = 0.01;
    SceneView s = cruise_scene();
    CinematicDirector d(kSeed);
    for (int i = 0; i < 50; ++i) d.update(s, dt);
    SceneView hidden = s;
    hidden.others.push_back(swallowing_hull(s.player.pos));
    int cuts = 0;
    for (int i = 0; i < lost; ++i) cuts += d.update(hidden, dt)->cut;
    for (int i = 0; i < 10; ++i) cuts += d.update(s, dt)->cut;
    return cuts;
}
}  // namespace

TEST(Director, Watchdog) {
    EXPECT_EQ(watchdog_cuts(int(std::lround((kWatchdogS - 0.01) / 0.01))), 0);
    EXPECT_EQ(watchdog_cuts(int(std::lround((kWatchdogS + 0.01) / 0.01))), 1);
}

TEST(Director, WatchdogSparesKill) {
    SceneView s = cruise_scene();
    s.others.push_back(ship(7, {0, 100, 0}, {1, 0, 0}, 0.3));
    CinematicDirector d(kSeed);
    for (int i = 0; i < 10; ++i) d.update(s, kDt);
    s.others[0].dying = true;
    ASSERT_TRUE(d.update(s, kDt)->cut);
    ASSERT_TRUE(is(d, "kill"));
    s.others.push_back(swallowing_hull(s.others[0].pos));
    for (int i = 0; i < 4 * kFps; ++i) {
        auto p = d.update(s, kDt);
        ASSERT_FALSE(p->cut) << "frame " << i;
        ASSERT_TRUE(is(d, "kill"));
    }
}

TEST(Director, WatchdogSparesTorpedo) {
    // Launch a torpedo every 3 s until the director rides one.
    SceneView s = combat_scene(40.0);
    CinematicDirector d(kSeed);
    int64_t id = 100;
    bool riding = false;
    for (int f = 1; f < 600 * kFps && !riding; ++f) {
        if (f % (3 * kFps) == 0) {
            TorpView t;
            t.id = id++;
            t.pos = {0, 3, 0};
            t.vel = {0, 8, 0};
            s.player_torps = {t};
        }
        riding = d.update(s, kDt)->cut && is(d, "torpedo");
    }
    ASSERT_TRUE(riding);
    for (int i = 0; i < kFps; ++i) {  // a speck for 1 s while riding
        TorpView& t = s.player_torps[0];
        t.pos = t.pos + t.vel * kDt;
        SceneView hidden = s;
        hidden.others.push_back(swallowing_hull(t.pos));
        auto p = d.update(hidden, kDt);
        ASSERT_FALSE(p->cut) << "frame " << i;
        ASSERT_TRUE(is(d, "torpedo"));
    }
}

namespace {
// Cruise with ship 7 (r 1) dying far off from the start (so no kill shot). After
// a second it turns dead `radii` radii from the lens (no death when radii < 0).
std::vector<CameraPose> blast_run(double radii, SceneView* scene_out = nullptr) {
    SceneView s = cruise_scene();
    ShipView x = ship(7, {0, 500, 0}, {1, 0, 0}, 1.0);
    x.dying = true;
    s.others.push_back(x);
    if (scene_out) *scene_out = s;
    CinematicDirector d(kSeed);
    std::vector<CameraPose> out;
    for (int i = 0; i < kFps; ++i) out.push_back(*d.update(s, kDt));
    if (radii >= 0.0) {
        s.others[0].dead = true;
        s.others[0].pos = out.back().eye + Vec3{1, 0, 0} * (radii * s.others[0].radius);
    }
    for (int i = 0; i < kFps / 2; ++i) out.push_back(*d.update(s, kDt));
    return out;
}
}  // namespace

TEST(Director, BlastJoltOnlyNear) {
    SceneView s;
    const auto calm = blast_run(-1.0, &s);
    const auto near = blast_run(5.0);
    const auto far = blast_run(20.0);
    ASSERT_EQ(calm.size(), near.size());
    double jolt = 0.0;
    for (size_t i = 0; i < calm.size(); ++i) {
        EXPECT_FALSE(calm[i].cut && i > 0);
        // Nothing within reach: bit-for-bit the calm run.
        EXPECT_EQ(far[i].up.x, calm[i].up.x);
        EXPECT_EQ(far[i].up.y, calm[i].up.y);
        EXPECT_EQ(far[i].up.z, calm[i].up.z);
        EXPECT_EQ(far[i].look.x, calm[i].look.x);
        if (i < size_t(kFps)) EXPECT_EQ(near[i].up.x, calm[i].up.x);
        else jolt = std::max(jolt, angle(near[i].up, calm[i].up));
    }
    EXPECT_GT(jolt, 1e-4);
    EXPECT_LE(jolt, 2.0 * kBoomMaxDeg * std::numbers::pi / 180.0);

    // Without blasts the pose is the shot's own pose plus clearance and roll.
    // Rebuild the same shot: the director's draws so far are the jolt phase and
    // its weighted pick, two mt19937 words each (draw.h uniform01).
    std::mt19937 rng(kSeed);
    rng.discard(4);
    auto shot = make_shot(kind_named(calm[0].shot), s, rng);
    ASSERT_NE(shot, nullptr);
    for (int i = 0; i < kFps; ++i) {
        auto raw = shot->frame(s, kDt);
        ASSERT_TRUE(raw.has_value());
        CameraPose want = *raw;
        clear_hulls(want.eye, s);
        apply_roll(want);
        const CameraPose& got = calm[i];
        EXPECT_LT(length(got.eye - want.eye), 1e-9) << i;
        EXPECT_LT(angle(got.look - got.eye, want.look - want.eye), 1e-9) << i;
        EXPECT_LT(length(got.up - want.up), 1e-9) << i;
        EXPECT_NEAR(got.fov_y, want.fov_y, 1e-12) << i;
    }
}

TEST(Director, TorpedoImpactJoltsNear) {
    // A torpedo in flight from the start (so it is not a launch), which vanishes
    // after a second: near the lens it jolts, far away it does not.
    auto run = [](std::optional<double> gone_at) {
        SceneView s = cruise_scene();
        TorpView t;
        t.id = 50;
        t.pos = {0, 400, 0};
        t.vel = {0, 8, 0};
        s.player_torps.push_back(t);
        CinematicDirector d(kSeed);
        std::vector<CameraPose> out;
        for (int i = 0; i < kFps; ++i) out.push_back(*d.update(s, kDt));
        if (gone_at) {
            s.player_torps[0].pos = out.back().eye + Vec3{0, 0, *gone_at};
            out.push_back(*d.update(s, kDt));
            s.player_torps.clear();
        }
        for (int i = 0; i < kFps / 2; ++i) out.push_back(*d.update(s, kDt));
        return out;
    };
    const auto calm = run(std::nullopt);
    const auto near = run(2.0);
    const auto far = run(2.5 * kBoomReachRadii * kTorpBlastRadiusGu);
    ASSERT_EQ(near.size(), calm.size() + 1);  // the runs share a clock frame for frame
    double near_jolt = 0;
    for (size_t i = kFps + 1; i < calm.size(); ++i) {
        near_jolt = std::max(near_jolt, angle(near[i].up, calm[i].up));
        EXPECT_EQ(far[i].up.x, calm[i].up.x) << i;
        EXPECT_EQ(far[i].up.y, calm[i].up.y) << i;
        EXPECT_EQ(far[i].look.z, calm[i].look.z) << i;
    }
    EXPECT_GT(near_jolt, 1e-4);
}

namespace {
// Ship 7 dying 100 GU ahead after half a second: a kill shot in slow motion.
SceneView kill_ready(CinematicDirector& d) {
    SceneView s = cruise_scene();
    s.others.push_back(ship(7, {0, 100, 0}, {1, 0, 0}, 3.0));
    for (int i = 0; i < kFps / 2; ++i) d.update(s, kDt);
    s.others[0].dying = true;
    return s;
}
}  // namespace

// While a kill shot runs nothing else cuts: not F1, not a phaser volley, not a
// torpedo launch, not a second ship dying in range.
TEST(Director, KillBlocksOtherCuts) {
    CinematicDirector d(kSeed);
    SceneView s = kill_ready(d);
    s.target_id = 8;
    s.others.push_back(ship(8, {0, 60, 0}, {1, 0, 0}, 3.0));  // a live target
    s.others.push_back(ship(9, {0, 80, 0}, {1, 0, 0}, 3.0));
    ASSERT_TRUE(d.update(s, kDt)->cut);
    ASSERT_TRUE(is(d, "kill"));
    for (int i = 0; i < 4 * kFps; ++i) {
        d.next_shot();
        s.player_firing = i % 8 == 0;
        TorpView t;
        t.id = 1000 + i;  // a new launch every frame
        t.pos = {0, 3, 0};
        t.vel = {0, 8, 0};
        s.player_torps = {t};
        s.others.back().dying = i > 10;
        auto p = d.update(s, kDt);
        ASSERT_FALSE(p->cut) << "frame " << i;
        ASSERT_TRUE(is(d, "kill"));
        ASSERT_EQ(p->subject, std::optional<int64_t>(7));
    }
}

TEST(Director, PauseFreezes) {
    CinematicDirector a(kSeed), b(kSeed);
    const SceneView s = kill_ready(a);
    kill_ready(b);
    std::optional<CameraPose> last;
    for (int i = 0; i < kFps; ++i) {
        last = a.update(s, kDt);
        b.update(s, kDt);
    }
    ASSERT_TRUE(is(a, "kill"));
    const double ts = a.time_scale();
    ASSERT_LT(ts, 1.0);
    for (int i = 0; i < 30; ++i) {
        auto p = a.update(s, 0.0);
        ASSERT_TRUE(p.has_value());
        EXPECT_FALSE(p->cut);
        EXPECT_EQ(p->eye.x, last->eye.x);
        EXPECT_EQ(p->eye.y, last->eye.y);
        EXPECT_EQ(p->eye.z, last->eye.z);
        EXPECT_EQ(p->look.y, last->look.y);
        EXPECT_EQ(p->up.x, last->up.x);
        EXPECT_EQ(p->fov_y, last->fov_y);
        EXPECT_EQ(p->dof.blend, last->dof.blend);
        EXPECT_EQ(p->dof.focus_gu, last->dof.focus_gu);
        EXPECT_EQ(p->time_scale, last->time_scale);
        EXPECT_EQ(a.time_scale(), ts);
    }
    // No draws and no clocks moved while paused: the run carries on exactly as
    // one that never paused.
    for (int i = 0; i < 6 * kFps; ++i) {
        auto pa = a.update(s, kDt), pb = b.update(s, kDt);
        ASSERT_EQ(pa->eye.x, pb->eye.x) << i;
        ASSERT_EQ(pa->up.z, pb->up.z) << i;
        ASSERT_EQ(a.time_scale(), b.time_scale()) << i;
        ASSERT_STREQ(a.current_shot(), b.current_shot()) << i;
    }
}

TEST(Director, StopRestoresTimeScale) {
    CinematicDirector d(kSeed);
    const SceneView s = kill_ready(d);
    for (int i = 0; i < kFps; ++i) d.update(s, kDt);
    ASSERT_TRUE(is(d, "kill"));
    ASSERT_LT(d.time_scale(), 1.0);
    d.stop();
    EXPECT_EQ(d.time_scale(), 1.0);
    EXPECT_STREQ(d.current_shot(), "");
    auto p = d.update(s, kDt);  // ship 7 is still dying: no new kill shot
    ASSERT_TRUE(p.has_value());
    EXPECT_TRUE(p->cut);
    EXPECT_FALSE(is(d, "kill"));
    EXPECT_FALSE(is(d, ""));
    EXPECT_EQ(p->time_scale, 1.0);
}

TEST(Director, DofFocusPull) {
    // Rack focus: ots on a target 40 GU out, which jumps to 50 GU along the same
    // line (the eye stays put). Focus eases in dioptres, so measure there.
    const double dt = kDofFocusTauS / 32.0;
    SceneView s = combat_scene(40.0);
    CinematicDirector d(kSeed);
    ASSERT_TRUE(seek(d, s, "ots", dt));
    std::optional<CameraPose> p;
    for (int i = 0; i < int(2.0 / dt); ++i) p = d.update(s, dt);
    ASSERT_TRUE(is(d, "ots"));
    const double inv0 = 1.0 / p->dof.focus_gu;
    s.others[0].pos = {0, 50, 0};
    for (int i = 0; i < 32; ++i) p = d.update(s, dt);
    ASSERT_TRUE(is(d, "ots"));
    const double inv_target = 1.0 / length(s.others[0].pos - p->eye);
    const double moved = (inv0 - 1.0 / p->dof.focus_gu) / (inv0 - inv_target);
    EXPECT_NEAR(moved, 1.0 - std::exp(-1.0), 0.03);
    EXPECT_TRUE(p->dof.on);
    EXPECT_DOUBLE_EQ(p->dof.near_sharp_gu, kDofNearSharpFrac * p->dof.focus_gu);
    EXPECT_DOUBLE_EQ(p->dof.near_full_gu, kDofNearFullFrac * p->dof.focus_gu);
}

namespace {
// Cut until a cut lands on `want` from a frame whose blend is fully engaged
// (`engaged`) or exactly off; between tries, wait on a shot whose depth of
// field matches so the blend can settle there.
std::optional<CameraPose> seek_blend(CinematicDirector& d, const SceneView& s, const char* want,
                                     bool engaged, double& blend_before) {
    CameraPose p = *d.update(s, kDt);
    for (int i = 0; i < 50000; ++i) {
        const bool dof_shot = is(d, "ots") || is(d, "reverse") || is(d, "bystander");
        const bool ready = engaged ? p.dof.blend >= 0.99 : p.dof.blend == 0.0;
        if (ready || dof_shot != engaged) d.next_shot();
        blend_before = p.dof.blend;
        p = *d.update(s, kDt);
        if (ready && p.cut && is(d, want)) return p;
    }
    return std::nullopt;
}
}  // namespace

TEST(Director, DofEasing) {
    const SceneView s = combat_scene(40.0);
    const int ramp = int(std::lround(kDofRampS / kDt));

    double b0 = 0;
    CinematicDirector in(kSeed);
    auto p = seek_blend(in, s, "ots", false, b0);
    ASSERT_TRUE(p.has_value());
    EXPECT_EQ(b0, 0.0);
    EXPECT_GT(p->dof.blend, 0.0);  // engaging from the cut frame
    for (int i = 1; i < ramp; ++i) p = in.update(s, kDt);
    EXPECT_NEAR(p->dof.blend, 1.0 - std::exp(-1.0), 0.03);
    for (int i = 0; i < 4 * ramp; ++i) p = in.update(s, kDt);
    EXPECT_GT(p->dof.blend, 0.98);

    CinematicDirector out(kSeed);
    auto q = seek_blend(out, s, "drone", true, b0);
    ASSERT_TRUE(q.has_value());
    ASSERT_GE(b0, 0.99);
    for (int i = 1; i < ramp; ++i) q = out.update(s, kDt);
    EXPECT_NEAR(q->dof.blend / b0, std::exp(-1.0), 0.03);
    bool off = false;
    for (int i = 0; i < 3 * kFps && !off; ++i) off = out.update(s, kDt)->dof.blend == 0.0;
    EXPECT_TRUE(off);
}

TEST(Director, Deterministic) {
    SceneView s = combat_scene(40.0);
    s.others.push_back(bystander());
    CinematicDirector a(kSeed), b(kSeed);
    for (int i = 0; i < 40 * kFps; ++i) {
        s.player_firing = i % 90 < 3;
        if (i % 700 == 0) {
            a.next_shot();
            b.next_shot();
        }
        auto pa = a.update(s, kDt), pb = b.update(s, kDt);
        ASSERT_TRUE(pa && pb);
        ASSERT_EQ(pa->eye.x, pb->eye.x) << i;
        ASSERT_EQ(pa->eye.y, pb->eye.y) << i;
        ASSERT_EQ(pa->look.z, pb->look.z) << i;
        ASSERT_EQ(pa->up.x, pb->up.x) << i;
        ASSERT_EQ(pa->fov_y, pb->fov_y) << i;
        ASSERT_EQ(pa->cut, pb->cut) << i;
        ASSERT_STREQ(a.current_shot(), b.current_shot()) << i;
    }
}

// The player's set changes mid-shot (in-system hand-off, ChangeRegion): the old
// set's world points are void, so cut at once, and ships left behind are not deaths.
TEST(Director, PlayerSetChangeRestartsShot) {
    SceneView s = cruise_scene();
    s.player_set = 4;
    ShipView x = ship(7, {0, 500, 0}, {1, 0, 0}, 1.0);
    x.dying = true;
    s.others.push_back(x);
    CinematicDirector gone(kSeed), kept(kSeed);
    CameraPose last;
    for (int i = 0; i < kFps; ++i) {
        last = *gone.update(s, kDt);
        kept.update(s, kDt);
    }
    // The dying ship sits at the lens, then the player crosses into another set.
    s.others[0].pos = last.eye + Vec3{1, 0, 0};
    gone.update(s, kDt);
    kept.update(s, kDt);
    SceneView next = s;
    next.player_set = 5;
    SceneView leave = next;
    leave.others.clear();
    auto g = gone.update(leave, kDt);
    auto k = kept.update(next, kDt);
    ASSERT_TRUE(g.has_value());
    EXPECT_TRUE(g->cut);
    ASSERT_TRUE(k.has_value());
    EXPECT_TRUE(k->cut);
    for (int i = 0; i < kFps; ++i) {
        g = gone.update(leave, kDt);
        k = kept.update(leave, kDt);
        EXPECT_FALSE(g->cut) << i;
        EXPECT_NEAR(g->up.x, k->up.x, 1e-6) << i;  // no blast kick from the ship left behind
        EXPECT_NEAR(g->up.y, k->up.y, 1e-6) << i;
        EXPECT_NEAR(g->up.z, k->up.z, 1e-6) << i;
    }
}
