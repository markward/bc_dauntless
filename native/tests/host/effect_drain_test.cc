// native/tests/host/effect_drain_test.cc
//
// The combat effect drain's core (native App layer Stage 9+10 Task D4; spec
// docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2
// D4): effectdrain::flush / drain over a fake queue and a fake delivery
// table of labels. No Python here: the hooks stand in for the binding's
// take-and-resolve, gone rule, `_DELIVER[kind](*ops)` call, error capture
// and report. The behavioural contract is R8
// (tests/fixtures/effect_drain_vectors.json.gz); this pins the rules the
// deleted Python drain had: the hold on a non-boundary flush and its
// re-post, the nested flush, the epoch, the gone rule per kind family, the
// Exception / BaseException split and the counts.
#include <gtest/gtest.h>

#include "effect_drain_core.h"

#include <functional>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace {

namespace ed = dauntless::host::effectdrain;
using dauntless::host::EffectKind;
using State = ed::State<std::string, std::string>;
using Item = ed::Item<std::string>;
using Log = std::vector<std::string>;

// An error a delivery raises: an Exception (collected) or not (propagates).
struct Raised {
    std::string what;
    bool exception = true;
};

struct Fake {
    State s;
    std::vector<std::pair<EffectKind, std::string>> queue;
    std::set<std::string> freed;     // a kernel row gone: resolve fails
    std::set<std::string> deleted;   // the gone rule's subjects
    Log log;
    std::map<int, std::function<void()>> armed;   // by delivery number
    std::set<int> raise_on;                       // Exception on delivery n
    std::set<int> abort_on;                       // BaseException on n
    int n = 0;
    Raised pending;
    bool has_pending = false;
    std::vector<std::vector<std::pair<EffectKind, std::string>>> reports;
    int report_rc = 0;

    void post(EffectKind k, std::string label) { queue.emplace_back(k, std::move(label)); }

    // The hooks (effect_drain_core.h).
    int take(std::vector<Item>& out) {
        auto taken = std::move(queue);
        queue.clear();
        for (auto& [k, label] : taken)
            out.push_back(Item{k, freed.count(label) == 0, label});
        return 0;
    }
    bool queue_empty() const { return queue.empty(); }
    int gone(EffectKind, const std::string& subject) { return deleted.count(subject) ? 1 : 0; }
    int deliver(EffectKind k, const std::string& ops) {
        ++n;
        const int me = n;
        log.push_back(std::to_string(me) + " " + dauntless::host::effect_kind_name(k) + " " + ops);
        if (auto it = armed.find(me); it != armed.end()) {
            auto f = std::move(it->second);
            armed.erase(it);
            f();
        }
        if (raise_on.count(me)) {
            pending = Raised{"raise " + std::to_string(me), true};
            has_pending = true;
            return -1;
        }
        if (abort_on.count(me)) {
            pending = Raised{"abort " + std::to_string(me), false};
            has_pending = true;
            return -1;
        }
        return 0;
    }
    bool catch_exception(std::string* out) {
        EXPECT_TRUE(has_pending);
        if (!pending.exception) return false;
        *out = pending.what;
        has_pending = false;
        return true;
    }
    void repost(EffectKind k, std::string&& ops) { queue.emplace_back(k, std::move(ops)); }
    int report(std::vector<std::pair<EffectKind, std::string>>&& errors) {
        reports.push_back(std::move(errors));
        return report_rc;
    }
    void clear_queue() { queue.clear(); }

    int flush(bool boundary = true) { return ed::flush(s, *this, boundary); }
    void reset() { ed::reset(s, *this); }
};

TEST(EffectDrain, AFlushDeliversEveryEntryInOrderAndCounts) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::SPLASH, "s0");
    f.post(EffectKind::SHIELD_CROSS, "s1");
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 SPLASH s0", "3 SHIELD_CROSS s1"}));
    EXPECT_EQ(f.s.counts.delivered, 3);
    EXPECT_EQ(f.s.counts.damage, 1);
    EXPECT_EQ(f.s.counts.skipped_gone, 0);
    EXPECT_TRUE(f.queue.empty());
    EXPECT_FALSE(f.s.draining);
    EXPECT_TRUE(f.s.boundary);
}

TEST(EffectDrain, ANonBoundaryFlushHoldsTheDamageKindsAndPutsThemBackInOrder) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::SPLASH, "s0");
    f.post(EffectKind::ZERO_CROSS, "s1");
    f.post(EffectKind::HIT_PRESENT, "s1");
    f.post(EffectKind::NEB_ENV, "s0");
    // A delivery's own posts go after the batch in the same flush, ahead of
    // the held entries put back at the end.
    f.armed[1] = [&] { f.post(EffectKind::LOOP_STOP, "b"); };
    ASSERT_EQ(f.flush(false), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 NEB_ENV s0", "3 LOOP_STOP b"}));
    ASSERT_EQ(f.queue.size(), 3u);
    EXPECT_EQ(f.queue[0], std::make_pair(EffectKind::SPLASH, std::string("s0")));
    EXPECT_EQ(f.queue[1], std::make_pair(EffectKind::ZERO_CROSS, std::string("s1")));
    EXPECT_EQ(f.queue[2], std::make_pair(EffectKind::HIT_PRESENT, std::string("s1")));
    EXPECT_EQ(f.s.counts.damage, 0);
    EXPECT_TRUE(f.s.held.empty());
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.s.counts.damage, 3);
}

TEST(EffectDrain, ANestedFlushDeliversOnlyWhatWasAppendedSince) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::SPLASH, "b");
    f.post(EffectKind::CLOAK_BEGIN, "c");
    f.armed[1] = [&] {
        f.post(EffectKind::RAD_ENV, "x");
        ASSERT_EQ(f.flush(), 0);   // nested: x alone, before b
        f.post(EffectKind::LOOP_STOP, "y");
    };
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 RAD_ENV x", "3 SPLASH b", "4 CLOAK_BEGIN c",
                          "5 LOOP_STOP y"}));
}

TEST(EffectDrain, ANestedFlushKeepsTheOuterFlushsBoundary) {
    // The nested drain holds by the OUTER flush's boundary flag, whatever
    // it was asked (a session's end inside a boundary delivers its damage).
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.armed[1] = [&] {
        f.post(EffectKind::SPLASH, "x");
        ASSERT_EQ(f.flush(false), 0);
    };
    ASSERT_EQ(f.flush(true), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 SPLASH x"}));
}

TEST(EffectDrain, AResetInADeliveryEndsTheDrainAndDropsTheHeld) {
    Fake f;
    f.post(EffectKind::SPLASH, "held");
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::LOOP_STOP, "b");
    f.post(EffectKind::FIRE_SOUND, "c");
    const auto epoch = f.s.epoch;
    f.armed[2] = [&] {
        f.reset();
        f.post(EffectKind::FIRE_SOUND, "after");   // queued for the next flush
    };
    ASSERT_EQ(f.flush(false), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 LOOP_STOP b"}));
    EXPECT_EQ(f.s.epoch, epoch + 1);
    ASSERT_EQ(f.queue.size(), 1u);   // the held SPLASH was not put back
    EXPECT_EQ(f.queue[0].second, "after");
    EXPECT_EQ(f.s.counts.delivered, 0);   // reset zeroed them
}

TEST(EffectDrain, AResetInANestedFlushEndsBoth) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::FIRE_SOUND, "b");
    f.armed[1] = [&] {
        f.post(EffectKind::LOOP_STOP, "x");
        f.post(EffectKind::LOOP_STOP, "y");
        ASSERT_EQ(f.flush(), 0);
    };
    f.armed[2] = [&] { f.reset(); };
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 LOOP_STOP x"}));
    EXPECT_TRUE(f.queue.empty());
}

TEST(EffectDrain, TheGoneRuleByKindFamily) {
    Fake f;
    f.deleted = {"dead"};
    f.freed = {"freed"};
    // Skipped: a resolve failure (any kind), a deleted subject of a damage,
    // stage, radiation or cloak kind. Served: weapon and nebula kinds.
    f.post(EffectKind::FIRE_SOUND, "freed");
    f.post(EffectKind::SPLASH, "dead");
    f.post(EffectKind::SHIELD_CROSS, "dead");
    f.post(EffectKind::RAD_ENV, "dead");
    f.post(EffectKind::CLOAK_BEGIN, "dead");
    f.post(EffectKind::DEF_LOG, "dead");
    f.post(EffectKind::FIRE_SOUND, "dead");
    f.post(EffectKind::NEB_ENV, "dead");
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND dead", "2 NEB_ENV dead"}));
    EXPECT_EQ(f.s.counts.skipped_gone, 6);
    EXPECT_EQ(f.s.counts.delivered, 2);
}

TEST(EffectDrain, TheGoneRuleIsReadAtDeliveryNotAtTake) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::ZERO_CROSS, "s");
    f.armed[1] = [&] { f.deleted.insert("s"); };
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a"}));
    EXPECT_EQ(f.s.counts.skipped_gone, 1);
}

TEST(EffectDrain, AHeldDamageEntryIsNotCheckedForGoneUntilItsBoundary) {
    Fake f;
    f.deleted = {"dead"};
    f.post(EffectKind::SPLASH, "dead");
    ASSERT_EQ(f.flush(false), 0);
    EXPECT_EQ(f.s.counts.skipped_gone, 0);
    ASSERT_EQ(f.queue.size(), 1u);
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.s.counts.skipped_gone, 1);
}

TEST(EffectDrain, ExceptionsAreReportedOnceAtTheOutermostFlush) {
    Fake f;
    f.raise_on = {2, 3};
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::LOOP_STOP, "b");
    f.armed[1] = [&] {
        f.post(EffectKind::SPLASH, "x");
        ASSERT_EQ(f.flush(), 0);   // nested: its error joins the outer's
    };
    f.post(EffectKind::FIRE_SOUND, "c");
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 SPLASH x", "3 LOOP_STOP b", "4 FIRE_SOUND c"}));
    ASSERT_EQ(f.reports.size(), 1u);
    EXPECT_EQ(f.reports[0],
              (std::vector<std::pair<EffectKind, std::string>>{
                  {EffectKind::SPLASH, "raise 2"}, {EffectKind::LOOP_STOP, "raise 3"}}));
    EXPECT_EQ(f.s.counts.failed, 2);
    EXPECT_EQ(f.s.counts.delivered, 4);
    EXPECT_TRUE(f.s.errors.empty());
}

TEST(EffectDrain, AReportErrorIsTheFlushs) {
    Fake f;
    f.raise_on = {1};
    f.report_rc = -1;
    f.post(EffectKind::FIRE_SOUND, "a");
    EXPECT_EQ(f.flush(), -1);
    EXPECT_FALSE(f.s.draining);
}

TEST(EffectDrain, NoErrorsNoReport) {
    Fake f;
    f.post(EffectKind::FIRE_SOUND, "a");
    ASSERT_EQ(f.flush(), 0);
    EXPECT_TRUE(f.reports.empty());
}

TEST(EffectDrain, ABaseExceptionLeavesMidBatchDroppingTheRestAndTheErrors) {
    Fake f;
    f.raise_on = {1};
    f.abort_on = {2};
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::LOOP_STOP, "b");
    f.post(EffectKind::SPLASH, "c");
    f.post(EffectKind::SPLASH, "d");
    EXPECT_EQ(f.flush(false), -1);
    EXPECT_TRUE(f.has_pending);   // still the caller's
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 LOOP_STOP b"}));
    EXPECT_TRUE(f.reports.empty());
    // The rest of the batch (SPLASH c, d: never reached, so never held)
    // left with it.
    EXPECT_TRUE(f.queue.empty());
    EXPECT_FALSE(f.s.draining);
    EXPECT_TRUE(f.s.boundary);
    EXPECT_TRUE(f.s.errors.empty());
    EXPECT_EQ(f.s.counts.delivered, 2);
}

TEST(EffectDrain, ABaseExceptionStillPutsBackWhatWasHeld) {
    Fake f;
    f.abort_on = {2};
    f.post(EffectKind::SPLASH, "h");
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::LOOP_STOP, "b");
    EXPECT_EQ(f.flush(false), -1);
    ASSERT_EQ(f.queue.size(), 1u);
    EXPECT_EQ(f.queue[0].second, "h");
}

TEST(EffectDrain, DeferringScopesAndSessions) {
    Fake f;
    EXPECT_FALSE(ed::deferring(f.s));
    const auto e1 = ed::scope_enter(f.s);
    const auto e2 = ed::scope_enter(f.s);
    EXPECT_TRUE(ed::deferring(f.s));
    EXPECT_FALSE(ed::scope_exit(f.s, e2));   // not the outermost
    EXPECT_TRUE(ed::scope_exit(f.s, e1));
    EXPECT_FALSE(ed::deferring(f.s));
    // Draining: the scope no longer defers; a session does.
    const auto e3 = ed::scope_enter(f.s);
    f.s.draining = true;
    EXPECT_FALSE(ed::deferring(f.s));
    const auto se = ed::session_enter(f.s);
    EXPECT_TRUE(ed::deferring(f.s));
    EXPECT_TRUE(ed::session_exit(f.s, se));
    f.s.draining = false;
    // A reset closes what is open: their exits do nothing.
    const auto se2 = ed::session_enter(f.s);
    f.reset();
    EXPECT_FALSE(ed::scope_exit(f.s, e3));
    EXPECT_FALSE(ed::session_exit(f.s, se2));
    EXPECT_EQ(f.s.depth, 0);
    EXPECT_EQ(f.s.sessions, 0);
}

TEST(EffectDrain, SessionEndedDeliversNowUnlessSomethingDefers) {
    Fake f;
    const auto e = ed::scope_enter(f.s);
    f.post(EffectKind::FIRE_SOUND, "a");
    ASSERT_EQ(ed::session_ended(f.s, f), 0);
    EXPECT_TRUE(f.log.empty());
    ASSERT_TRUE(ed::scope_exit(f.s, e));
    f.post(EffectKind::SPLASH, "d");
    ASSERT_EQ(ed::session_ended(f.s, f), 0);   // a non-boundary flush
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a"}));
    ASSERT_EQ(f.queue.size(), 1u);
}

TEST(EffectDrain, AnEmptyFlushDoesNothing) {
    Fake f;
    f.s.counts.delivered = 7;
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.s.counts.delivered, 7);
    EXPECT_TRUE(f.log.empty());
}

TEST(EffectDrain, AnEmptyFlushAfterAResetInADeliveryDropsTheStaleErrors) {
    // D4 review Minor 2: Python's flush, on an empty queue after a reset()
    // inside a delivery cleared `_draining`, was a new outermost flush: it
    // replaced `_errors`, so the outer flush found none and reported
    // nothing.
    Fake f;
    f.raise_on = {1};
    f.post(EffectKind::FIRE_SOUND, "a");
    f.post(EffectKind::LOOP_STOP, "b");
    f.armed[2] = [&] {
        f.reset();
        ASSERT_EQ(f.flush(), 0);   // empty queue, not draining
    };
    ASSERT_EQ(f.flush(), 0);
    EXPECT_EQ(f.log, (Log{"1 FIRE_SOUND a", "2 LOOP_STOP b"}));
    EXPECT_TRUE(f.reports.empty());
    EXPECT_TRUE(f.s.errors.empty());
}

TEST(EffectDrain, KindFamilies) {
    EXPECT_TRUE(ed::is_damage(EffectKind::HIT_PRESENT));
    EXPECT_TRUE(ed::is_damage(EffectKind::COND_WATCH));
    EXPECT_FALSE(ed::is_damage(EffectKind::SHIELD_CROSS));
    EXPECT_TRUE(ed::is_subsystem_subject(EffectKind::SHIELD_CROSS));
    EXPECT_TRUE(ed::is_subsystem_subject(EffectKind::CLOAK_BEGIN));
    EXPECT_TRUE(ed::is_subsystem_subject(EffectKind::REPAIR_ADD));
    EXPECT_FALSE(ed::is_subsystem_subject(EffectKind::DEF_LOG));
    EXPECT_FALSE(ed::is_subsystem_subject(EffectKind::SPLASH));
    EXPECT_TRUE(ed::gone_checked(EffectKind::DEF_LOG));
    EXPECT_TRUE(ed::gone_checked(EffectKind::RAD_ENV));
    EXPECT_FALSE(ed::gone_checked(EffectKind::NEB_ENTER));
    EXPECT_FALSE(ed::gone_checked(EffectKind::SPAWN));
    EXPECT_TRUE(ed::is_nebula(EffectKind::NEB_ENTER));
    EXPECT_TRUE(ed::is_nebula(EffectKind::NEB_RESTORE));
    EXPECT_FALSE(ed::is_nebula(EffectKind::RAD_ENV));
    EXPECT_FALSE(ed::is_nebula(EffectKind::REPAIR_DONE));
}

}  // namespace
