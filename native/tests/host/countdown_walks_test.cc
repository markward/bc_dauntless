// native/tests/host/countdown_walks_test.cc
//
// The countdown walks' cores (native App layer Stage 9+10 Task C2; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.1,
// §6.2 C2): object_lifetime, subsystem_cascade and rocks.death's countdown
// over tables of plain ids and fake hooks. No Python here: the hooks stand
// in for the Python callouts (_expire, _fire, ship_death.retire) and the
// lifetime field's read / write. The behavioural contract is R6
// (tests/fixtures/death_schedule_vectors.json.gz); this pins each walk's
// re-entrancy quirk, which was the deleted Python list's: object_lifetime
// and subsystem_cascade walk the LIVE list (an entry added mid-walk is
// visited) and then write their survivors; rocks.death walks a SNAPSHOT and
// removes what it processed by identity.
#include <gtest/gtest.h>

#include "countdown_walks_core.h"

#include <functional>
#include <map>
#include <string>
#include <vector>

namespace {

namespace cw = dauntless::host::countdown;
using Log = std::vector<std::string>;

// ── object_lifetime ────────────────────────────────────────────────────────

struct LifeFake {
    cw::LifetimeTable<int> t;
    Log log;
    std::map<int, double> life;  // absent: the field is gone (None)
    double dt = 0.25;
    std::function<void(int)> on_expire;
    int fail_expire = -1;

    int step(const int& o) {
        auto it = life.find(o);
        if (it == life.end()) return cw::kLifeDrop;
        it->second -= dt;
        return it->second > 0.0 ? cw::kLifeKeep : cw::kLifeExpire;
    }
    int expire(const int& o) {
        log.push_back("expire " + std::to_string(o));
        if (o == fail_expire) return -1;
        if (on_expire) on_expire(o);
        return 0;
    }
};

std::vector<int> ids(const cw::LifetimeTable<int>& t) { return t.live; }

TEST(CountdownWalks, LifetimeRegisterDedupesByIdentity) {
    LifeFake f;
    cw::lifetime_register(f.t, 1);
    cw::lifetime_register(f.t, 2);
    cw::lifetime_register(f.t, 1);
    EXPECT_EQ(ids(f.t), (std::vector<int>{1, 2}));
}

TEST(CountdownWalks, LifetimeKeepsExpiresAndDrops) {
    LifeFake f;
    f.life = {{1, 0.25}, {2, 1.0}};
    for (int o : {1, 2, 3}) cw::lifetime_register(f.t, o);  // 3: no field
    ASSERT_EQ(cw::lifetime_advance(f.t, f), 0);
    EXPECT_EQ(f.log, (Log{"expire 1"}));
    EXPECT_EQ(ids(f.t), (std::vector<int>{2}));
}

TEST(CountdownWalks, LifetimeAnObjectRegisteredMidWalkIsVisited) {
    LifeFake f;
    f.life = {{1, 0.25}, {2, 1.0}, {4, 0.1}};
    f.on_expire = [&](int o) {
        if (o == 1) {
            cw::lifetime_register(f.t, 4);  // new: visited, expires too
            cw::lifetime_register(f.t, 1);  // still listed: deduped
        }
    };
    cw::lifetime_register(f.t, 1);
    cw::lifetime_register(f.t, 2);
    ASSERT_EQ(cw::lifetime_advance(f.t, f), 0);
    EXPECT_EQ(f.log, (Log{"expire 1", "expire 4"}));
    EXPECT_EQ(ids(f.t), (std::vector<int>{2}));  // the survivors write
}

TEST(CountdownWalks, LifetimeAResetMidWalkStopsItAndSurvivorsComeBack) {
    LifeFake f;
    f.life = {{1, 1.0}, {2, 0.25}, {3, 1.0}};
    f.on_expire = [&](int) { cw::lifetime_reset(f.t); };
    for (int o : {1, 2, 3}) cw::lifetime_register(f.t, o);
    ASSERT_EQ(cw::lifetime_advance(f.t, f), 0);
    EXPECT_EQ(f.log, (Log{"expire 2"}));
    EXPECT_EQ(ids(f.t), (std::vector<int>{1}));  // 3 never visited
    EXPECT_EQ(f.life[3], 1.0);
}

TEST(CountdownWalks, LifetimeAnAbortLeavesTheList) {
    LifeFake f;
    f.life = {{1, 0.25}, {2, 1.0}};
    f.fail_expire = 1;
    cw::lifetime_register(f.t, 1);
    cw::lifetime_register(f.t, 2);
    ASSERT_EQ(cw::lifetime_advance(f.t, f), -1);
    EXPECT_EQ(ids(f.t), (std::vector<int>{1, 2}));
    EXPECT_EQ(f.life[2], 1.0);  // never reached
}

// ── subsystem_cascade ──────────────────────────────────────────────────────

struct CascadeFake {
    cw::CascadeTable<int> t;
    Log log;
    std::function<void(int)> on_fire;
    int fail_fire = -1;

    int fire(const int& s) {
        log.push_back("fire " + std::to_string(s));
        if (s == fail_fire) return -1;
        if (on_fire) on_fire(s);
        return 0;
    }
};

std::vector<std::pair<int, double>> rows(const cw::CascadeTable<int>& t) {
    std::vector<std::pair<int, double>> out;
    for (const auto& e : t.live) out.emplace_back(e->ship, e->time_left);
    return out;
}

TEST(CountdownWalks, CascadeScheduleDedupesAndCountsDown) {
    CascadeFake f;
    cw::cascade_schedule(f.t, 1, cw::kCascadeDelay);
    cw::cascade_schedule(f.t, 2, cw::kCascadeDelay);
    cw::cascade_schedule(f.t, 1, cw::kCascadeDelay);
    ASSERT_EQ(cw::cascade_advance(f.t, 0.5, f), 0);
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{1, 1.0}, {2, 1.0}}));
    ASSERT_EQ(cw::cascade_advance(f.t, 1.0, f), 0);  // 0.0: due (`> 0.0`)
    EXPECT_EQ(f.log, (Log{"fire 1", "fire 2"}));
    EXPECT_TRUE(f.t.live.empty());
}

TEST(CountdownWalks, CascadeOneScheduledMidWalkIsVisited) {
    CascadeFake f;
    f.on_fire = [&](int s) {
        if (s == 1) {
            cw::cascade_schedule(f.t, 3, cw::kCascadeDelay);  // visited
            cw::cascade_schedule(f.t, 1, cw::kCascadeDelay);  // deduped
        }
    };
    cw::cascade_schedule(f.t, 1, 0.25);
    ASSERT_EQ(cw::cascade_advance(f.t, 0.25, f), 0);
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{3, 1.25}}));
}

TEST(CountdownWalks, CascadeAnAbortLeavesTheList) {
    CascadeFake f;
    f.fail_fire = 1;
    cw::cascade_schedule(f.t, 1, 0.25);
    cw::cascade_schedule(f.t, 2, 1.0);
    ASSERT_EQ(cw::cascade_advance(f.t, 0.25, f), -1);
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{1, 0.0}, {2, 1.0}}));
}

// ── rocks.death ────────────────────────────────────────────────────────────

struct RockFake {
    cw::RockTable<int> t;
    Log log;
    std::vector<int> setless;
    std::function<void(int)> on_retire;
    int fail_retire = -1;

    int skip(const int& r) {
        for (int s : setless)
            if (s == r) return 1;
        return 0;
    }
    int retire(const int& r) {
        log.push_back("retire " + std::to_string(r));
        if (r == fail_retire) return -1;
        if (on_retire) on_retire(r);
        return 0;
    }
};

std::vector<std::pair<int, double>> rows(const cw::RockTable<int>& t) {
    std::vector<std::pair<int, double>> out;
    for (const auto& e : t.live) out.emplace_back(e->rock, e->time_left);
    return out;
}

TEST(CountdownWalks, RockSnapshotSkipsAndRemovesByIdentity) {
    RockFake f;
    f.setless = {2};
    f.on_retire = [&](int r) {
        if (r == 1) cw::rock_begin(f.t, 4, 0.25);  // appended: not visited
    };
    cw::rock_begin(f.t, 1, 0.25);
    cw::rock_begin(f.t, 2, 0.25);
    cw::rock_begin(f.t, 3, 1.0);
    EXPECT_TRUE(cw::rock_is_dying(f.t, 2));
    ASSERT_EQ(cw::rock_advance(f.t, 0.25, f), 0);
    EXPECT_EQ(f.log, (Log{"retire 1"}));  // 2: no set, dropped unretired
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{3, 0.75}, {4, 0.25}}));
    EXPECT_FALSE(cw::rock_is_dying(f.t, 2));
}

TEST(CountdownWalks, RockAResetMidWalkLeavesTheSnapshotRunning) {
    RockFake f;
    f.on_retire = [&](int r) {
        if (r == 1) {
            cw::rock_reset(f.t);
            cw::rock_begin(f.t, 5, 1.0);  // after the reset: survives
        }
    };
    cw::rock_begin(f.t, 1, 0.25);
    cw::rock_begin(f.t, 2, 0.25);
    ASSERT_EQ(cw::rock_advance(f.t, 0.25, f), 0);
    EXPECT_EQ(f.log, (Log{"retire 1", "retire 2"}));
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{5, 1.0}}));
}

TEST(CountdownWalks, RockAnAbortRemovesNothing) {
    RockFake f;
    f.fail_retire = 1;
    cw::rock_begin(f.t, 1, 0.25);
    cw::rock_begin(f.t, 2, 0.25);
    ASSERT_EQ(cw::rock_advance(f.t, 0.25, f), -1);
    EXPECT_EQ(rows(f.t), (std::vector<std::pair<int, double>>{{1, 0.0}, {2, 0.25}}));
}

TEST(CountdownWalks, EmptyTablesWalkNothing) {
    LifeFake l;
    CascadeFake c;
    RockFake r;
    EXPECT_EQ(cw::lifetime_advance(l.t, l), 0);
    EXPECT_EQ(cw::cascade_advance(c.t, 1.0, c), 0);
    EXPECT_EQ(cw::rock_advance(r.t, 1.0, r), 0);
}

}  // namespace
