// native/tests/host/death_walk_test.cc
//
// The ship death walk's core (native App layer Stage 9+10 Task C1; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.1,
// §6.2 C1): deathwalk::advance over a table of plain ids and fake hooks.
// No Python here: the hooks stand in for the Python callouts (a blast, the
// final barrage, _mark_dead's sequence, the lock scan, _remove). The
// behavioural contract is R6 (tests/fixtures/death_schedule_vectors.json.gz);
// this pins the walk's re-entrancy quirks, which were the deleted Python
// list's: the LIVE list (an entry appended mid-walk is visited), forget's
// IN-PLACE compaction under the running index, the survivors write, the
// hulk eviction and its `list.remove` by equality.
#include <gtest/gtest.h>

#include "death_walk_core.h"

#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace {

namespace dw = dauntless::host::deathwalk;
using Table = dw::Table<int>;
using Log = std::vector<std::string>;

struct Fake {
    Table t;
    Log log;
    std::function<void(int)> on_mark_dead;
    std::function<void(int)> on_blast;
    std::function<void(int)> on_remove;
    int fail_mark_dead = -1;

    int fire_blast(const dw::Entry<int>& e, bool sound_ok, const int&) {
        log.push_back("blast " + std::to_string(e.ship) + (sound_ok ? " s" : ""));
        if (on_blast) on_blast(e.ship);
        return 0;
    }
    int fire_final(const dw::Entry<int>& e) {
        log.push_back("final " + std::to_string(e.ship));
        return 0;
    }
    int mark_dead(const int& ship) {
        log.push_back("dead " + std::to_string(ship));
        if (ship == fail_mark_dead) return -1;
        if (on_mark_dead) on_mark_dead(ship);
        return 0;
    }
    int clear_locks(const int& ship) {
        log.push_back("locks " + std::to_string(ship));
        return 0;
    }
    int remove(const int& ship) {
        log.push_back("remove " + std::to_string(ship));
        if (on_remove) on_remove(ship);
        return 0;
    }
    int ship_equal(const int& a, const int& b) { return a == b ? 1 : 0; }
    int not_in_list() {
        log.push_back("ValueError");
        return -1;
    }

    void begin(int ship, double duration, std::vector<double> blasts = {}) {
        dw::begin(t, ship, duration, std::move(blasts), 0);
    }
    int advance(double dt) { return dw::advance(t, dt, *this); }
    std::vector<int> ships() const {
        std::vector<int> out;
        for (const auto& e : t.live) out.push_back(e->ship);
        return out;
    }
};

TEST(DeathWalk, AnEntryBegunMidWalkIsVisitedInTheSameWalk) {
    Fake f;
    f.begin(1, 0.25);
    f.on_mark_dead = [&](int ship) {
        if (ship == 1) f.begin(2, 0.25);
    };
    ASSERT_EQ(f.advance(0.25), 0);
    // 2 was appended while 1 died and was walked (and died) in this walk.
    EXPECT_EQ(f.log, (Log{"final 1", "dead 1", "locks 1", "final 2",
                          "dead 2", "locks 2"}));
    EXPECT_EQ(f.ships(), (std::vector<int>{1, 2}));
}

TEST(DeathWalk, AResetMidWalkEndsItAndTheSurvivorsComeBack) {
    // C1 review M3: `_active.clear()` (a mission swap's reset) from 2's
    // SetDead. 2 still finishes its throes end (a hulk, a survivor), the
    // loop then ends (3 is never walked), and `_active[:] = survivors`
    // puts 1 and 2 back.
    Fake f;
    f.begin(1, 5.0);
    f.begin(2, 0.25);
    f.begin(3, 0.25);
    f.on_mark_dead = [&](int ship) {
        if (ship == 2) dw::reset(f.t);
    };
    ASSERT_EQ(f.advance(0.25), 0);
    EXPECT_EQ(f.log, (Log{"final 2", "dead 2", "locks 2"}));
    EXPECT_EQ(f.ships(), (std::vector<int>{1, 2}));
    EXPECT_EQ(f.t.live[0]->time_left, 4.75);
    EXPECT_EQ(f.t.live[1]->phase, dw::Phase::Hulk);
}

TEST(DeathWalk, ForgetCompactsTheLiveListUnderTheRunningIndex) {
    // [1, 2, 3, 4]: 1 dies first; its handler forgets 2 and itself. The
    // compaction leaves [3, 4] and the walk, at index 1, visits 4 next: 3
    // is skipped this walk and, not being a survivor, dropped by the
    // survivors write. 1 was already walked, so the survivors bring it
    // back.
    Fake f;
    f.begin(1, 0.25);
    f.begin(2, 10.0);
    f.begin(3, 10.0);
    f.begin(4, 10.0);
    f.on_mark_dead = [&](int ship) {
        if (ship != 1) return;
        dw::forget(f.t, 2);
        dw::forget(f.t, 1);
        EXPECT_EQ(f.ships(), (std::vector<int>{3, 4}));
    };
    ASSERT_EQ(f.advance(0.25), 0);
    EXPECT_EQ(f.ships(), (std::vector<int>{1, 4}));
    EXPECT_EQ(f.t.live[0]->phase, dw::Phase::Hulk);
}

TEST(DeathWalk, AnAbortLeavesTheLiveListAndRunsMarkDeadAgainNextTick) {
    Fake f;
    f.begin(1, 0.25);
    f.begin(2, 0.25);
    f.fail_mark_dead = 1;
    ASSERT_EQ(f.advance(0.25), -1);
    EXPECT_EQ(f.ships(), (std::vector<int>{1, 2}));
    EXPECT_EQ(f.t.live[0]->phase, dw::Phase::Throes);
    f.fail_mark_dead = -1;
    f.log.clear();
    ASSERT_EQ(f.advance(0.25), 0);
    EXPECT_EQ(f.log, (Log{"dead 1", "locks 1", "final 2", "dead 2", "locks 2"}));
}

TEST(DeathWalk, TheCascadeFiresDueBlastsThrottlesSoundAndFinishesOnce) {
    Fake f;
    // duration 3.0: the final barrage at 0.5; gaps 0.4 (not due: <=), 0.41.
    f.begin(7, 3.0, {0.0, 0.4, 0.81, 2.0});
    ASSERT_EQ(f.advance(0.5), 0);
    EXPECT_EQ(f.log, (Log{"blast 7 s", "blast 7", "final 7"}));
    f.log.clear();
    ASSERT_EQ(f.advance(0.5), 0);
    EXPECT_EQ(f.log, (Log{"blast 7 s"}));
    f.log.clear();
    ASSERT_EQ(f.advance(2.0), 0);
    EXPECT_EQ(f.log, (Log{"blast 7 s", "dead 7", "locks 7"}));
    EXPECT_EQ(f.t.live[0]->cascade, nullptr);
}

TEST(DeathWalk, ShortWindowsFireTheFinalBarrageAtOnce) {
    Fake f;
    f.begin(1, 0.5, {0.0});
    ASSERT_EQ(f.advance(0.1), 0);
    EXPECT_EQ(f.log, (Log{"blast 1 s", "final 1"}));
}

TEST(DeathWalk, HulksPastTheCapAreEvictedOldestFirst) {
    Fake f;
    for (int i = 0; i < dw::kMaxHulks + 2; ++i) f.begin(i, 0.25);
    ASSERT_EQ(f.advance(0.25), 0);
    Log tail(f.log.end() - 2, f.log.end());
    EXPECT_EQ(tail, (Log{"remove 0", "remove 1"}));
    ASSERT_EQ(f.t.live.size(), static_cast<std::size_t>(dw::kMaxHulks));
    EXPECT_EQ(f.t.live.front()->ship, 2);
}

TEST(DeathWalk, AnEvictedHulkForgottenByItsRemoveIsListRemovesValueError) {
    // `_active.remove(entry)` after `_remove(ship)`: a remove whose
    // handler forgot the entry leaves nothing equal to it, and
    // list.remove raises (propagating out of the walk).
    Fake f;
    for (int i = 0; i < dw::kMaxHulks + 1; ++i) f.begin(i, 0.25);
    f.on_remove = [&](int ship) { dw::forget(f.t, ship); };
    ASSERT_EQ(f.advance(0.25), -1);
    EXPECT_EQ(f.log.back(), "ValueError");
    EXPECT_EQ(f.t.live.size(), static_cast<std::size_t>(dw::kMaxHulks));
}

TEST(DeathWalk, AnEmptyTableWalksNothing) {
    Fake f;
    EXPECT_EQ(f.advance(1.0), 0);
    EXPECT_TRUE(f.log.empty());
}

}  // namespace
