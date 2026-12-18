// native/tests/host/damage_queues_test.cc
//
// The damage-system queues' cores (native App layer Stage 9+10 Task C3;
// spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
// §6.1, §6.2 C3): warp_core_breach's armed FIFO, breached set and growing
// wounds, visible_damage's budgeted pending walk and internal_blast's capped
// queue, over tables of plain ids and fake hooks. No Python here: the hooks
// stand in for the per-entry bodies (_emit_due, detonate, _advance_one,
// _blast) and the budget clock. The behavioural contract is R7
// (tests/fixtures/damage_queue_vectors.json.gz); this pins each queue's
// quirk: the breach queue is FIFO and sees arms made mid-drain, `_breached`
// ends a chain; the budget holds a realised entry at EXACTLY budget_ms
// (`>=`) once one was processed, and a held entry does not age; the blast
// cap evicts the OLDEST entry.
#include <gtest/gtest.h>

#include "damage_queues_core.h"

#include <functional>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

namespace dq = dauntless::host::damage_queues;
using Log = std::vector<std::string>;

bool same(const int& a, const int& b) { return a == b; }

// ── warp_core_breach ──────────────────────────────────────────────────────

struct BreachFake {
    dq::BreachTable<int> t;
    Log log;
    std::function<void(int)> on_detonate;
    std::function<void(dq::Wound<int>&)> on_emit;
    int fail_detonate = -1;
    int throw_detonate = -1;  // the bindings' abort: a C++ exception
    int throw_emit = -1;
    double due_age = 1.0;  // a wound is kept while age < due_age

    int emit_due(dq::Wound<int>& w) {
        log.push_back("emit " + std::to_string(w.ship));
        if (w.ship == throw_emit) throw std::runtime_error("emit");
        if (on_emit) on_emit(w);
        return w.age < due_age ? 1 : 0;
    }
    int detonate(const int& s) {
        log.push_back("detonate " + std::to_string(s));
        if (s == fail_detonate) return -1;
        if (s == throw_detonate) throw std::runtime_error("detonate");
        if (on_detonate) on_detonate(s);
        return 0;
    }
};

std::vector<int> wounds(const dq::BreachTable<int>& t) {
    std::vector<int> out;
    for (const auto& w : t.growing) out.push_back(w->ship);
    return out;
}

TEST(DamageQueues, BreachArmIgnoresAQueuedOrBreachedShip) {
    BreachFake f;
    dq::breach_arm(f.t, 2, same);
    dq::breach_arm(f.t, 0, same);
    dq::breach_arm(f.t, 2, same);
    EXPECT_EQ(f.t.armed, (std::vector<int>{2, 0}));
    f.t.breached.push_back(5);
    dq::breach_arm(f.t, 5, same);
    EXPECT_EQ(f.t.armed, (std::vector<int>{2, 0}));
}

TEST(DamageQueues, BreachDrainsFifoAndPicksUpArmsMadeMidDrain) {
    BreachFake f;
    dq::breach_arm(f.t, 2, same);
    dq::breach_arm(f.t, 0, same);
    f.on_detonate = [&](int s) {
        if (s == 2) {
            dq::breach_arm(f.t, 1, same);  // a chain: drained this tick
            dq::breach_arm(f.t, 2, same);  // already breached: ignored
        }
    };
    ASSERT_EQ(dq::breach_advance(f.t, 0.25, same, f), 0);
    EXPECT_EQ(f.log, (Log{"detonate 2", "detonate 0", "detonate 1"}));
    EXPECT_TRUE(f.t.armed.empty());
    EXPECT_EQ(f.t.breached, (std::vector<int>{2, 0, 1}));
}

TEST(DamageQueues, BreachSkipsAShipBreachedWhileQueued) {
    BreachFake f;
    f.t.armed = {3, 3};  // only reachable through a hook's direct append
    ASSERT_EQ(dq::breach_advance(f.t, 0.0, same, f), 0);
    EXPECT_EQ(f.log, (Log{"detonate 3"}));
}

TEST(DamageQueues, BreachGrowsWoundsBeforeTheDrainAndWritesSurvivors) {
    BreachFake f;
    for (int s : {7, 8}) {
        auto w = std::make_shared<dq::Wound<int>>();
        w->ship = s;
        w->age = s == 7 ? 0.5 : 0.9;
        f.t.growing.push_back(w);
    }
    dq::breach_arm(f.t, 1, same);
    f.on_detonate = [&](int s) {  // a detonation's wound: appended after
        auto w = std::make_shared<dq::Wound<int>>();
        w->ship = s;
        f.t.growing.push_back(w);
    };
    ASSERT_EQ(dq::breach_advance(f.t, 0.25, same, f), 0);
    // 7 at 0.75 kept, 8 at 1.15 dropped; the new wound not grown this tick.
    EXPECT_EQ(f.log, (Log{"emit 7", "emit 8", "detonate 1"}));
    EXPECT_EQ(wounds(f.t), (std::vector<int>{7, 1}));
    EXPECT_DOUBLE_EQ(f.t.growing[0]->age, 0.75);
    EXPECT_DOUBLE_EQ(f.t.growing[1]->age, 0.0);
}

TEST(DamageQueues, BreachResetMidGrowEndsTheWalkAndSurvivorsComeBack) {
    BreachFake f;
    for (int s : {7, 8}) {
        auto w = std::make_shared<dq::Wound<int>>();
        w->ship = s;
        f.t.growing.push_back(w);
    }
    f.on_emit = [&](dq::Wound<int>& w) {
        if (w.ship == 7) dq::breach_reset(f.t);
    };
    ASSERT_EQ(dq::breach_advance(f.t, 0.25, same, f), 0);
    EXPECT_EQ(f.log, (Log{"emit 7"}));
    EXPECT_EQ(wounds(f.t), (std::vector<int>{7}));
}

TEST(DamageQueues, BreachAbortLeavesTheRestQueued) {
    BreachFake f;
    dq::breach_arm(f.t, 1, same);
    dq::breach_arm(f.t, 2, same);
    f.fail_detonate = 1;
    EXPECT_EQ(dq::breach_advance(f.t, 0.0, same, f), -1);
    EXPECT_EQ(f.t.armed, (std::vector<int>{2}));
    EXPECT_EQ(f.t.breached, (std::vector<int>{1}));
}

// The bindings' hooks abort by THROWING (a py::error_already_set), not by
// -1 (Track C review M4): the same outcome, pinned on that path too.
TEST(DamageQueues, BreachThrowFromADetonationLeavesTheRestQueued) {
    BreachFake f;
    dq::breach_arm(f.t, 1, same);
    dq::breach_arm(f.t, 2, same);
    f.throw_detonate = 1;
    EXPECT_THROW(dq::breach_advance(f.t, 0.0, same, f), std::runtime_error);
    EXPECT_EQ(f.log, (Log{"detonate 1"}));
    EXPECT_EQ(f.t.armed, (std::vector<int>{2}));
    EXPECT_EQ(f.t.breached, (std::vector<int>{1}));
}

TEST(DamageQueues, BreachThrowMidGrowWritesNoSurvivorsAndSkipsTheDrain) {
    BreachFake f;
    for (int s : {7, 8, 9}) {
        auto w = std::make_shared<dq::Wound<int>>();
        w->ship = s;
        w->age = 5.0;  // every one would be dropped by a survivors write
        f.t.growing.push_back(w);
    }
    dq::breach_arm(f.t, 1, same);
    f.throw_emit = 8;
    EXPECT_THROW(dq::breach_advance(f.t, 0.25, same, f), std::runtime_error);
    EXPECT_EQ(f.log, (Log{"emit 7", "emit 8"}));
    // No survivors write: all three still there, the walked ones aged in
    // place (Python's `entry["age"] += dt` before the call).
    EXPECT_EQ(wounds(f.t), (std::vector<int>{7, 8, 9}));
    EXPECT_DOUBLE_EQ(f.t.growing[0]->age, 5.25);
    EXPECT_DOUBLE_EQ(f.t.growing[1]->age, 5.25);
    EXPECT_DOUBLE_EQ(f.t.growing[2]->age, 5.0);
    EXPECT_EQ(f.t.armed, (std::vector<int>{1}));  // the drain never ran
}

// ── visible_damage ────────────────────────────────────────────────────────

struct VdFake {
    dq::VisibleTable<int> t;
    Log log;
    std::set<int> realised;
    double step = 0.00075;  // seconds a clock read advances
    int reads = 0;
    double dt = 0.25;
    double max_age = 5.0;
    int throw_tag = -1;  // advance_one throws on the entry with this pt[0]

    int realized(const dq::VdEntry<int>& e) { return realised.count(e.ship) ? 1 : 0; }
    int clock(double* out) {
        ++reads;
        *out = reads * step;
        return 0;
    }
    int advance_one(dq::VdEntry<int>& e) {
        if (static_cast<int>(e.pt[0]) == throw_tag) throw std::runtime_error("advance_one");
        if (!realised.count(e.ship)) {
            e.age += dt;
            return e.age < max_age ? 1 : 0;
        }
        log.push_back("emit " + std::to_string(static_cast<int>(e.pt[0])));
        return 0;
    }
};

void vd_queue(VdFake& f, int ship, int tag) {
    auto e = std::make_shared<dq::VdEntry<int>>();
    e->ship = ship;
    e->pt = {static_cast<double>(tag), 0.0, 0.0};
    f.t.pending.push_back(e);
}

TEST(DamageQueues, VisibleBudgetHoldsAtExactlyTheBudget) {
    // 0.75 ms a read: the first read is the start; the 1st realised entry is
    // processed without a read; the k-th later one reads k * 0.75 ms. The
    // 5th entry's read is EXACTLY 3.0 ms: held (`>=`).
    VdFake f;
    f.realised = {0};
    for (int k = 0; k < 7; ++k) vd_queue(f, 0, k);
    ASSERT_EQ(dq::vd_advance(f.t, 3.0, f), 0);
    EXPECT_EQ(f.log, (Log{"emit 0", "emit 1", "emit 2", "emit 3"}));
    ASSERT_EQ(f.t.pending.size(), 3u);
    EXPECT_EQ(f.t.pending[0]->pt[0], 4.0);
    EXPECT_EQ(f.reads, 1 + 3 + 3);
}

TEST(DamageQueues, VisibleBudgetAlwaysEmitsOneAndHeldEntriesDoNotAge) {
    VdFake f;
    f.realised = {0};
    f.step = 1.0;  // every check is far over budget
    vd_queue(f, 0, 0);
    vd_queue(f, 1, 9);  // unrealised: ages even past the budget
    vd_queue(f, 0, 1);
    ASSERT_EQ(dq::vd_advance(f.t, 3.0, f), 0);
    EXPECT_EQ(f.log, (Log{"emit 0"}));
    ASSERT_EQ(f.t.pending.size(), 2u);
    EXPECT_EQ(f.t.pending[0]->ship, 1);
    EXPECT_DOUBLE_EQ(f.t.pending[0]->age, 0.25);
    EXPECT_DOUBLE_EQ(f.t.pending[1]->age, 0.0);  // held: not aged
}

TEST(DamageQueues, VisibleUnrealisedEntriesAgeOutAtMaxAge) {
    VdFake f;
    vd_queue(f, 1, 0);
    for (int i = 0; i < 19; ++i) ASSERT_EQ(dq::vd_advance(f.t, 3.0, f), 0);
    ASSERT_EQ(f.t.pending.size(), 1u);  // 4.75 s
    ASSERT_EQ(dq::vd_advance(f.t, 3.0, f), 0);
    EXPECT_TRUE(f.t.pending.empty());   // 5.0 s: `age < MAX_PENDING_AGE` fails
}

TEST(DamageQueues, VisibleClearForDropsOnlyThatShip) {
    VdFake f;
    vd_queue(f, 1, 0);
    vd_queue(f, 2, 1);
    vd_queue(f, 1, 2);
    dq::vd_clear_for(f.t, 1, same);
    ASSERT_EQ(f.t.pending.size(), 1u);
    EXPECT_EQ(f.t.pending[0]->ship, 2);
}

TEST(DamageQueues, VisibleAnEmptyQueueReadsNoClock) {
    VdFake f;
    ASSERT_EQ(dq::vd_advance(f.t, 3.0, f), 0);
    EXPECT_EQ(f.reads, 0);
}

TEST(DamageQueues, VisibleThrowWritesNoSurvivors) {
    VdFake f;
    f.realised = {0};
    vd_queue(f, 0, 0);
    vd_queue(f, 0, 1);
    vd_queue(f, 0, 2);
    f.throw_tag = 1;
    EXPECT_THROW(dq::vd_advance(f.t, 1000.0, f), std::runtime_error);
    EXPECT_EQ(f.log, (Log{"emit 0"}));
    // Entry 0 was emitted (a drop) but no survivors write ran: all kept.
    ASSERT_EQ(f.t.pending.size(), 3u);
    EXPECT_EQ(f.t.pending[0]->pt[0], 0.0);
}

// ── internal_blast ────────────────────────────────────────────────────────

struct IbFake {
    dq::BlastTable<int> t;
    Log log;
    std::set<int> realised;
    int fail = -1;
    int throw_sub = -1;

    int realized(const dq::BlastEntry<int>& e) { return realised.count(e.ship) ? 1 : 0; }
    int blast(dq::BlastEntry<int>& e) {
        log.push_back("blast " + std::to_string(e.sub));
        if (e.sub == throw_sub) throw std::runtime_error("blast");
        return e.sub == fail ? -1 : 0;
    }
};

std::vector<int> subs(const dq::BlastTable<int>& t) {
    std::vector<int> out;
    for (const auto& e : t.pending) out.push_back(e->sub);
    return out;
}

TEST(DamageQueues, BlastCapEvictsTheOldest) {
    IbFake f;
    for (int k = 0; k < 70; ++k) dq::ib_queue(f.t, 1, k, 0.3, 64);
    ASSERT_EQ(f.t.pending.size(), 64u);
    EXPECT_EQ(f.t.pending.front()->sub, 6);
    EXPECT_EQ(f.t.pending.back()->sub, 69);
}

TEST(DamageQueues, BlastRealisedIsDroppedUnrealisedAgesOut) {
    IbFake f;
    f.realised = {0};
    dq::ib_queue(f.t, 0, 10, 0.3, 64);
    dq::ib_queue(f.t, 1, 11, 0.3, 64);
    ASSERT_EQ(dq::ib_advance(f.t, 2.5, 5.0, f), 0);
    EXPECT_EQ(f.log, (Log{"blast 10"}));
    EXPECT_EQ(subs(f.t), (std::vector<int>{11}));
    ASSERT_EQ(dq::ib_advance(f.t, 2.5, 5.0, f), 0);
    EXPECT_TRUE(f.t.pending.empty());  // 5.0: `age < MAX_PENDING_AGE` fails
}

TEST(DamageQueues, BlastAbortWritesNoSurvivors) {
    IbFake f;
    f.realised = {0};
    f.fail = 10;
    dq::ib_queue(f.t, 0, 10, 0.3, 64);
    dq::ib_queue(f.t, 1, 11, 0.3, 64);
    EXPECT_EQ(dq::ib_advance(f.t, 1.0, 5.0, f), -1);
    EXPECT_EQ(subs(f.t), (std::vector<int>{10, 11}));
}

TEST(DamageQueues, BlastThrowWritesNoSurvivors) {
    IbFake f;
    f.realised = {0};
    f.throw_sub = 11;
    dq::ib_queue(f.t, 0, 10, 0.3, 64);
    dq::ib_queue(f.t, 0, 11, 0.3, 64);
    dq::ib_queue(f.t, 1, 12, 0.3, 64);
    EXPECT_THROW(dq::ib_advance(f.t, 1.0, 5.0, f), std::runtime_error);
    EXPECT_EQ(f.log, (Log{"blast 10", "blast 11"}));
    EXPECT_EQ(subs(f.t), (std::vector<int>{10, 11, 12}));
    EXPECT_DOUBLE_EQ(f.t.pending[2]->age, 0.0);  // never reached
}

}  // namespace
