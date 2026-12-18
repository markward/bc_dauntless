// native/tests/host/timer_table_test.cc
//
// The Python-free timer core (spec 2026-11-18-native-app-stage8-timers-
// timeslice-proximity-design.md §2.2 T3-T9, T12; §3.1 "The Python-free
// core"). The behavioural authority was the frozen oracle (TGTimer._advance,
// TGTimerManager.tick; retired at Stage 8.end):
// each test pins one of its ruled quirks on the C++ core directly. The
// table's values are plain ints here (stand-ins for the binding's strong
// TGTimer references); a "Python exception" is a step returning kAbort.
#include <gtest/gtest.h>

#include "timer_table.h"

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <type_traits>
#include <vector>

namespace {

using dauntless::host::timers::advance;
using dauntless::host::timers::OrderedIds;
using dauntless::host::timers::step_timers;
using dauntless::host::timers::Step;
using dauntless::host::timers::TimerState;
using dauntless::host::timers::walk;
using dauntless::host::timers::WalkResult;

using Table = OrderedIds<int>;
using Entry = Table::Entry;

std::vector<std::int64_t> ids_of(const std::vector<Entry>& snap) {
    std::vector<std::int64_t> out;
    for (const Entry& e : snap) out.push_back(e.id);
    return out;
}

std::vector<std::int64_t> ids_of(const Table& t) { return ids_of(t.snapshot()); }

void put(Table& t, std::int64_t id, int value) { t.at(t.insert_or_keep(id)) = value; }

TimerState timer(double start, double delay, double duration) {
    TimerState s;
    s.start = start;
    s.next_fire = start;  // SetTimerStart sets both
    s.delay = delay;
    s.duration = duration;
    return s;
}

}  // namespace

// ---------------------------------------------------------------- the table

TEST(TimerTableOrder, AnOverwriteKeepsItsSlot) {  // T3
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    put(t, 10, 4);  // timers[10] = timer: dict assignment keeps the position
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{10, 20, 30}));
    EXPECT_EQ(t.snapshot()[0].value, 4);
    EXPECT_EQ(t.size(), 3u);
}

TEST(TimerTableOrder, EraseThenInsertAppends) {  // T3
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    ASSERT_TRUE(t.erase(10).has_value());
    put(t, 10, 1);
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{20, 30, 10}));
}

TEST(TimerTableOrder, EraseReturnsTheValueAndAMissingIdIsANoOp) {
    Table t;
    put(t, 10, 7);
    std::optional<int> got = t.erase(10);
    ASSERT_TRUE(got.has_value());
    EXPECT_EQ(*got, 7);
    EXPECT_FALSE(t.erase(10).has_value());  // pop(id, None)
    EXPECT_FALSE(t.erase(99).has_value());
    EXPECT_EQ(t.size(), 0u);
    EXPECT_FALSE(t.contains(10));
}

TEST(TimerTableOrder, FindAndContainsSeeOnlyLiveEntries) {
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    t.erase(10);
    EXPECT_FALSE(t.contains(10));
    EXPECT_EQ(t.find(10), nullptr);
    ASSERT_NE(t.find(20), nullptr);
    EXPECT_EQ(*t.find(20), 2);
}

TEST(TimerTableOrder, ManyEraseInsertCyclesKeepOrderAndBoundTheSlots) {
    // Tombstones are compacted (outside a walk), so Remove + Add cycles
    // with no tick in between neither grow the slots without bound nor
    // disturb the order.
    Table t;
    put(t, 1, 1);
    put(t, 2, 2);
    for (int i = 0; i < 1000; ++i) {
        t.erase(1);
        put(t, 1, 1);
        t.erase(2);
        put(t, 2, 2);
    }
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{1, 2}));
    EXPECT_LE(t.slot_count(), 64u);
}

// The dealloc's clear (checkpoint A sweep A9a item 11): the values handed to
// `release` in order, the table empty after, nothing allocated (noexcept),
// and a release that re-enters the table sees each value already gone.
TEST(TimerTableOrder, ReleaseAllInPlaceHandsEveryValueBackInOrder) {
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    t.erase(20);
    static_assert(noexcept(t.release_all_in_place([](int) {})),
                  "the dealloc's clear must not throw");
    std::vector<int> seen;
    std::vector<std::size_t> live_at;
    std::vector<bool> present;
    seen.reserve(4);
    live_at.reserve(4);
    present.reserve(4);
    t.release_all_in_place([&](int v) {
        seen.push_back(v);
        live_at.push_back(t.size());
        present.push_back(t.contains(v == 1 ? 10 : 30));
    });
    EXPECT_EQ(seen, (std::vector<int>{1, 3}));
    EXPECT_EQ(live_at, (std::vector<std::size_t>{1, 0}));   // gone before its release
    EXPECT_EQ(present, (std::vector<bool>{false, false}));
    EXPECT_EQ(t.size(), 0u);
    EXPECT_EQ(t.slot_count(), 0u);
    EXPECT_TRUE(t.snapshot().empty());
    put(t, 40, 4);                                           // usable after
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{40}));
}

TEST(TimerTableOrder, ReleaseAllInPlaceReachesAValueAReleaseAdds) {
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    std::vector<int> seen;
    seen.reserve(4);
    t.release_all_in_place([&](int v) {
        seen.push_back(v);
        if (v == 1) {
            put(t, 30, 3);       // a re-entrant add: released too
            t.erase(20);         // a re-entrant delete: never released here
        }
    });
    EXPECT_EQ(seen, (std::vector<int>{1, 3}));
    EXPECT_EQ(t.size(), 0u);
}

TEST(TimerTableOrder, TakeAllEmptiesTheTableInOrder) {  // _timers.clear()
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    t.erase(20);
    std::vector<int> taken = t.take_all();
    EXPECT_EQ(taken, (std::vector<int>{1, 3}));
    EXPECT_EQ(t.size(), 0u);
    EXPECT_TRUE(t.snapshot().empty());
    EXPECT_FALSE(t.contains(10));
    EXPECT_FALSE(t.contains(30));
    EXPECT_EQ(t.find(10), nullptr);
    put(t, 20, 2);
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{20}));
}

// ---------------------------------------------------------------- the walk

TEST(TimerTableWalk, TheSnapshotIsNotAffectedByAnInsertOrEraseDuringTheWalk) {  // T4
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    std::vector<Entry> snap = t.snapshot();
    std::vector<std::int64_t> stepped;
    WalkResult r = walk(snap, [&](const Entry& e) {
        stepped.push_back(e.id);
        if (e.id == 10) {
            t.erase(20);   // deleted mid-walk: still stepped
            put(t, 40, 4); // added mid-walk: not stepped this walk
        }
        return Step::kContinue;
    });
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(r.stepped, 3u);
    EXPECT_EQ(stepped, (std::vector<std::int64_t>{10, 20, 30}));
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{10, 30, 40}));
}

TEST(TimerTableWalk, AnAbortLeavesTheRestUnstepped) {  // T9
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    std::vector<std::int64_t> stepped;
    WalkResult r = walk(t.snapshot(), [&](const Entry& e) {
        stepped.push_back(e.id);
        return e.id == 20 ? Step::kAbort : Step::kContinue;
    });
    EXPECT_TRUE(r.aborted);
    EXPECT_EQ(r.stepped, 2u);
    EXPECT_EQ(stepped, (std::vector<std::int64_t>{10, 20}));
}

// ------------------------------------------------------------- advance()

TEST(TimerTableAdvance, NotYetDueDoesNotFire) {
    TimerState s = timer(5.0, 1.0, -1.0);
    EXPECT_FALSE(advance(s, 4.999));
    EXPECT_EQ(s.next_fire, 5.0);
    EXPECT_FALSE(s.done);
}

TEST(TimerTableAdvance, DueIsGreaterOrEqual) {
    TimerState s = timer(5.0, 1.0, -1.0);
    EXPECT_TRUE(advance(s, 5.0));
    EXPECT_EQ(s.next_fire, 6.0);
    EXPECT_FALSE(s.done);
}

TEST(TimerTableAdvance, MissedPeriodsCollapseToOneFire) {  // T6
    TimerState s = timer(1.0, 0.25, -1.0);
    EXPECT_TRUE(advance(s, 2.0));  // 1.0, 1.25, 1.5, 1.75, 2.0 all missed
    EXPECT_EQ(s.next_fire, 2.25);  // the loop runs while abs >= next_fire
    EXPECT_FALSE(s.done);
    EXPECT_FALSE(advance(s, 2.2));
}

TEST(TimerTableAdvance, ZeroOrNegativeDelayIsAOneShot) {  // T6
    for (double delay : {0.0, -1.0, -0.0}) {
        TimerState s = timer(1.0, delay, -1.0);
        EXPECT_TRUE(advance(s, 3.0)) << delay;
        EXPECT_TRUE(s.done) << delay;
        EXPECT_EQ(s.next_fire, 1.0) << delay;  // done before any +=
    }
}

TEST(TimerTableAdvance, DurationIsMeasuredAgainstAbsoluteTime) {  // T7
    // Started at 100 with duration 5: the manager's clock is already past
    // 5, so the first step that reaches it fires AND finishes.
    TimerState s = timer(100.0, 1.0, 5.0);
    EXPECT_FALSE(advance(s, 99.0));
    EXPECT_TRUE(s.done);  // not due, but abs >= duration: done unfired
    TimerState u = timer(100.0, 1.0, 5.0);
    EXPECT_TRUE(advance(u, 100.0));
    EXPECT_TRUE(u.done);
    EXPECT_EQ(u.next_fire, 101.0);
}

TEST(TimerTableAdvance, DurationNotReachedOrNotPositiveKeepsRunning) {  // T7
    TimerState s = timer(0.0, 1.0, 10.0);
    EXPECT_TRUE(advance(s, 9.5));
    EXPECT_FALSE(s.done);
    EXPECT_TRUE(advance(s, 10.0));
    EXPECT_TRUE(s.done);
    TimerState z = timer(0.0, 1.0, 0.0);  // duration 0: no limit
    EXPECT_TRUE(advance(z, 1000.0));
    EXPECT_FALSE(z.done);
}

TEST(TimerTableAdvance, DoneIsSticky) {  // T8
    TimerState s = timer(0.0, -1.0, -1.0);
    ASSERT_TRUE(advance(s, 0.0));
    ASSERT_TRUE(s.done);
    // SetTimerStart (start + next_fire) and a re-add leave done set.
    s.start = 50.0;
    s.next_fire = 50.0;
    s.delay = 1.0;
    EXPECT_FALSE(advance(s, 60.0));
    EXPECT_TRUE(s.done);
    EXPECT_EQ(s.next_fire, 50.0);  // not stepped at all
}

TEST(TimerTableAdvance, DoubleSumsAreBitEqualToPython) {  // T12
    // Reference values from Python 3 floats (the oracle's arithmetic):
    //   t = 0.0; 600 x (t += 1/60; timer._advance(t)), start 0, delay 0.1
    //   -> t = 0x1.400000000002bp+3, 101 fires, next_fire 0x1.4333333333328p+3
    double t = 0.0;
    TimerState s = timer(0.0, 0.1, -1.0);
    int fires = 0;
    for (int i = 0; i < 600; ++i) {
        t += 1.0 / 60.0;
        fires += advance(s, t) ? 1 : 0;
    }
    EXPECT_EQ(t, 0x1.400000000002bp+3);
    EXPECT_EQ(fires, 101);
    EXPECT_EQ(s.next_fire, 0x1.4333333333328p+3);

    //   start 0.3, delay 1/3, duration 50, clock += 0.7 until done
    //   -> 72 ticks, 72 fires, t 0x1.933333333333bp+5,
    //      next_fire 0x1.951111111111dp+5
    t = 0.0;
    TimerState u = timer(0.3, 1.0 / 3.0, 50.0);
    fires = 0;
    int ticks = 0;
    while (!u.done) {
        t += 0.7;
        ++ticks;
        fires += advance(u, t) ? 1 : 0;
    }
    EXPECT_EQ(ticks, 72);
    EXPECT_EQ(fires, 72);
    EXPECT_EQ(t, 0x1.933333333333bp+5);
    EXPECT_EQ(u.next_fire, 0x1.951111111111dp+5);
}

// ---------------------------------------------------------- step_timers()
//
// The manager's walk: a timer's fields are read at its turn (T5), a fired
// timer is delivered, then done is read again and a finished timer popped
// BY ID (T4); an aborting delivery stops the walk (T9).

namespace {

struct Manager {
    Table table;
    std::map<int, TimerState> records;  // value -> its record (TGTimer._trec)
    std::vector<std::int64_t> delivered;
    std::vector<int> released;

    void add(std::int64_t id, int value) { put(table, id, value); }

    WalkResult tick(double abs, const std::function<Step(const Entry&)>& on_fire) {
        return step_timers(
            table, table.snapshot(), abs,
            [&](const Entry& e) -> TimerState* {
                auto it = records.find(e.value);
                return it == records.end() ? nullptr : &it->second;
            },
            [&](const Entry& e) {
                delivered.push_back(e.id);
                return on_fire ? on_fire(e) : Step::kContinue;
            },
            [&](int v) { released.push_back(v); });
    }
};

}  // namespace

TEST(TimerTableStep, DueTimersFireInInsertionOrderAndOneShotsArePopped) {  // T3
    Manager m;
    m.records[1] = timer(0.0, -1.0, -1.0);
    m.records[2] = timer(0.0, 1.0, -1.0);
    m.records[3] = timer(9.0, -1.0, -1.0);
    m.add(30, 3);
    m.add(10, 1);
    m.add(20, 2);
    WalkResult r = m.tick(0.5, nullptr);
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10, 20}));
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{30, 20}));
    EXPECT_EQ(m.released, (std::vector<int>{1}));
}

TEST(TimerTableStep, ADeletedTimerIsStillSteppedAndFires) {  // T4
    Manager m;
    m.records[1] = timer(0.0, 1.0, -1.0);
    m.records[2] = timer(0.0, 1.0, -1.0);
    m.add(10, 1);
    m.add(20, 2);
    m.tick(0.0, [&](const Entry& e) {
        if (e.id == 10) m.table.erase(20);  // DeleteTimer from a handler
        return Step::kContinue;
    });
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10, 20}));
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{10}));
}

TEST(TimerTableStep, FieldsAreReadAtTheTimersTurn) {  // T5
    Manager m;
    m.records[1] = timer(0.0, 1.0, -1.0);
    m.records[2] = timer(5.0, 1.0, -1.0);
    m.add(10, 1);
    m.add(20, 2);
    m.tick(1.0, [&](const Entry& e) {
        if (e.id == 10) {  // SetTimerStart on the later timer
            m.records[2].start = 0.5;
            m.records[2].next_fire = 0.5;
        }
        return Step::kContinue;
    });
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10, 20}));
}

TEST(TimerTableStep, AReArmedTimerIsSteppedAtItsOldPositionWithNewFields) {  // T4
    // ConditionTimer.Activate: RemoveTimer(id), SetTimerStart, AddTimer.
    Manager m;
    m.records[1] = timer(0.0, 1.0, -1.0);
    m.records[2] = timer(9.0, 1.0, -1.0);
    m.records[3] = timer(0.0, 1.0, -1.0);
    m.add(10, 1);
    m.add(20, 2);
    m.add(30, 3);
    m.tick(1.0, [&](const Entry& e) {
        if (e.id == 10) {
            m.table.erase(20);
            m.records[2].start = 0.0;
            m.records[2].next_fire = 0.0;
            m.add(20, 2);
        }
        return Step::kContinue;
    });
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10, 20, 30}));
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{10, 30, 20}));
}

TEST(TimerTableStep, AFinishedTimersPopByIdRemovesAReInsertedEntry) {  // T4
    // A one-shot whose own handler re-adds it (still done: T8) is popped by
    // id after the delivery, so the re-added entry goes too.
    Manager m;
    m.records[1] = timer(0.0, -1.0, -1.0);
    m.records[2] = timer(9.0, 1.0, -1.0);
    m.add(10, 1);
    m.add(20, 2);
    m.tick(0.0, [&](const Entry& e) {
        if (e.id == 10) {
            m.table.erase(10);
            m.add(10, 1);  // now at the end
        }
        return Step::kContinue;
    });
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{20}));
    // The walk's pop released the RE-ADDED entry (the handler's own erase
    // handed its value back to the handler).
    EXPECT_EQ(m.released, (std::vector<int>{1}));
}

TEST(TimerTableStep, DoneIsReadAgainAfterTheDelivery) {  // T4
    // A repeating timer that its handler finishes is popped this tick.
    Manager m;
    m.records[1] = timer(0.0, 1.0, -1.0);
    m.add(10, 1);
    m.tick(0.0, [&](const Entry&) {
        m.records[1].done = true;
        return Step::kContinue;
    });
    EXPECT_TRUE(m.table.snapshot().empty());
}

TEST(TimerTableStep, AnAbortStopsTheWalkAndAOneShotThatRaisedIsPoppedNextTick) {  // T9
    Manager m;
    m.records[1] = timer(0.0, -1.0, -1.0);
    m.records[2] = timer(0.0, -1.0, -1.0);
    m.add(10, 1);
    m.add(20, 2);
    WalkResult r = m.tick(0.0, [](const Entry& e) {
        return e.id == 10 ? Step::kAbort : Step::kContinue;
    });
    EXPECT_TRUE(r.aborted);
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10}));
    EXPECT_TRUE(m.records[1].done);   // advanced before the raise
    EXPECT_FALSE(m.records[2].done);  // never stepped
    EXPECT_EQ(m.records[2].next_fire, 0.0);
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{10, 20}));

    m.delivered.clear();
    r = m.tick(0.0, nullptr);
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{20}));  // 10 silent
    EXPECT_TRUE(m.table.snapshot().empty());
}

TEST(TimerTableStep, AMissingRecordAborts) {  // AttributeError today
    Manager m;
    m.records[2] = timer(0.0, -1.0, -1.0);
    m.add(10, 1);  // no record for value 1
    m.add(20, 2);
    WalkResult r = m.tick(0.0, nullptr);
    EXPECT_TRUE(r.aborted);
    EXPECT_EQ(r.stepped, 1u);
    EXPECT_TRUE(m.delivered.empty());
    EXPECT_FALSE(m.records[2].done);
}

TEST(TimerTableStep, ATimerAddedDuringTheWalkWaitsForTheNextTick) {  // T4
    Manager m;
    m.records[1] = timer(0.0, 1.0, -1.0);
    m.records[2] = timer(0.0, -1.0, -1.0);
    m.add(10, 1);
    m.tick(0.0, [&](const Entry& e) {
        if (e.id == 10) m.add(20, 2);
        return Step::kContinue;
    });
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10}));
    EXPECT_FALSE(m.records[2].done);
}

TEST(TimerTableStep, TheRecordIsLookedUpAgainAfterTheDelivery) {  // T4
    // The handler ran Python, which may have replaced the timer's record:
    // done is read from the record found AFTER the delivery (the oracle
    // reads timer._done afresh), and a record gone by then aborts (today's
    // AttributeError).
    TimerState first = timer(0.0, 1.0, -1.0);
    TimerState finished = timer(0.0, 1.0, -1.0);
    finished.done = true;
    std::map<std::int64_t, TimerState*> rec{{10, &first}, {20, &first}};
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    std::vector<std::int64_t> delivered;
    WalkResult r = step_timers(
        t, t.snapshot(), 0.0,
        [&](const Entry& e) -> TimerState* {
            auto it = rec.find(e.id);
            return it == rec.end() ? nullptr : it->second;
        },
        [&](const Entry& e) {
            delivered.push_back(e.id);
            if (e.id == 10) rec[10] = &finished;  // replaced: done
            return Step::kContinue;
        },
        [](int) {});
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(delivered, (std::vector<std::int64_t>{10}));  // 20 shares first: not due again
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{20}));

    TimerState other = timer(5.0, 1.0, -1.0);
    rec = {{20, &other}};
    other.next_fire = 0.0;
    r = step_timers(
        t, t.snapshot(), 0.0,
        [&](const Entry& e) -> TimerState* {
            auto it = rec.find(e.id);
            return it == rec.end() ? nullptr : it->second;
        },
        [&](const Entry&) {
            rec.clear();  // the record is gone when the walk reads done
            return Step::kContinue;
        },
        [](int) {});
    EXPECT_TRUE(r.aborted);
    EXPECT_EQ(ids_of(t), (std::vector<std::int64_t>{20}));
}

// ------------------------------------------- compaction, re-entrancy (8a.3)
//
// 8a.2 review M3/M4/N1/N2: compaction waits for the OUTERMOST walk (the
// slot indices the walk's owner holds stay put), a release or a delivery may
// re-enter the table (DECREF -> __del__ -> DeleteTimer / AddTimer, or a
// handler's _timers.clear()), and the live-entry visitor allocates nothing.

static_assert(!std::is_copy_constructible_v<Table>, "N1: a table owns its values once");
static_assert(!std::is_copy_assignable_v<Table>, "N1: a table owns its values once");

TEST(TimerTableWalk, CompactionWaitsForTheOutermostGuard) {  // M3
    Table t;
    for (int i = 0; i < 40; ++i) put(t, i, i);
    const std::size_t slots = t.slot_count();
    {
        Table::WalkGuard outer(t);
        {
            Table::WalkGuard inner(t);
            for (int i = 0; i < 30; ++i) t.erase(i);  // 30 tombstones > 10 live
            EXPECT_EQ(t.slot_count(), slots);       // deferred inside a walk
        }
        EXPECT_EQ(t.slot_count(), slots);  // the inner guard does not compact
        put(t, 100, 100);                  // appends (a slot index survives)
        EXPECT_EQ(t.slot_count(), slots + 1);
    }
    EXPECT_EQ(t.slot_count(), 11u);  // the outermost guard compacts
    std::vector<std::int64_t> want;
    for (int i = 30; i < 40; ++i) want.push_back(i);
    want.push_back(100);
    EXPECT_EQ(ids_of(t), want);
    for (std::int64_t id : want) {  // the index was rewritten with the slots
        ASSERT_NE(t.find(id), nullptr) << id;
        EXPECT_EQ(*t.find(id), static_cast<int>(id));
    }
}

TEST(TimerTableStep, AReleaseThatReEntersTheTableIsSafe) {  // M4
    // A finished timer's release (the binding's DECREF) runs __del__, which
    // deletes and adds other timers: the table is consistent throughout and
    // the walk goes on over its snapshot.
    Manager m;
    for (int i = 1; i <= 40; ++i) {
        m.records[i] = timer(0.0, i == 1 ? -1.0 : 1.0, -1.0);
        m.add(i * 10, i);
    }
    std::vector<int> released;
    std::size_t slots_in_release = 0;
    WalkResult r = step_timers(
        m.table, m.table.snapshot(), 0.0,
        [&](const Entry& e) -> TimerState* { return &m.records[e.value]; },
        [&](const Entry&) { return Step::kContinue; },
        [&](int v) {
            released.push_back(v);
            for (int i = 2; i <= 35; ++i) m.table.erase(i * 10);  // DeleteTimer x34
            put(m.table, 999, 999);                              // AddTimer
            slots_in_release = m.table.slot_count();
        });
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(r.stepped, 40u);
    EXPECT_EQ(released, (std::vector<int>{1}));
    EXPECT_EQ(slots_in_release, 41u);  // no compaction inside the walk
    std::vector<std::int64_t> want{360, 370, 380, 390, 400, 999};
    EXPECT_EQ(ids_of(m.table), want);
    EXPECT_EQ(m.table.slot_count(), want.size());  // compacted at the end
    for (std::int64_t id : want) ASSERT_NE(m.table.find(id), nullptr) << id;
}

TEST(TimerTableStep, ADeliveryThatReEntersTheTableIsSafe) {  // M4
    // A handler erases most of the table (past the compaction threshold)
    // and re-adds some: later entries are still stepped from the snapshot,
    // a finished one's pop by id finds the live entry.
    Manager m;
    for (int i = 1; i <= 40; ++i) {
        m.records[i] = timer(0.0, -1.0, -1.0);  // all one-shots, all due
        m.add(i, i);
    }
    WalkResult r = m.tick(0.0, [&](const Entry& e) {
        if (e.id == 1) {
            for (int i = 2; i <= 40; ++i) m.table.erase(i);
            put(m.table, 7, 7);  // re-added: popped by id on its own turn
            put(m.table, 50, 50);
        }
        return Step::kContinue;
    });
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(m.delivered.size(), 40u);  // the snapshot is walked whole
    EXPECT_EQ(m.released, (std::vector<int>{1, 7}));
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{50}));
    EXPECT_EQ(m.table.slot_count(), 1u);
    ASSERT_NE(m.table.find(50), nullptr);
}

TEST(TimerTableStep, TakeAllDuringAWalkEmptiesTheTableAndLaterPopsFindNothing) {  // M4
    // _timers.clear() from a handler: the rest of the snapshot is still
    // stepped (and fires), and the finished ones' pops by id find nothing.
    Manager m;
    for (int i = 1; i <= 3; ++i) {
        m.records[i] = timer(0.0, -1.0, -1.0);
        m.add(i * 10, i);
    }
    std::vector<int> taken;
    WalkResult r = m.tick(0.0, [&](const Entry& e) {
        if (e.id == 10) taken = m.table.take_all();
        return Step::kContinue;
    });
    EXPECT_FALSE(r.aborted);
    EXPECT_EQ(m.delivered, (std::vector<std::int64_t>{10, 20, 30}));
    EXPECT_EQ(taken, (std::vector<int>{1, 2, 3}));
    EXPECT_TRUE(m.released.empty());
    EXPECT_EQ(m.table.size(), 0u);
    put(m.table, 40, 4);
    EXPECT_EQ(ids_of(m.table), (std::vector<std::int64_t>{40}));
}

TEST(TimerTableOrder, ForEachLiveVisitsLiveValuesInOrderAndStopsOnNonZero) {  // N2
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    put(t, 30, 3);
    t.erase(20);
    std::vector<int> seen;
    EXPECT_EQ(t.for_each_live([&](const int& v) {
        seen.push_back(v);
        return 0;
    }), 0);
    EXPECT_EQ(seen, (std::vector<int>{1, 3}));
    seen.clear();
    EXPECT_EQ(t.for_each_live([&](const int& v) {
        seen.push_back(v);
        return v == 1 ? 7 : 0;
    }), 7);
    EXPECT_EQ(seen, (std::vector<int>{1}));
}

TEST(TimerTableStep, TheClockIsReadAtEachTimersTurn) {  // T12 (8a.3)
    // The oracle advances each timer with `self._time` read at its turn,
    // and `_time` is settable, so a handler that writes the clock changes
    // the due-ness of the timers after it in the same walk.
    Table t;
    put(t, 10, 1);
    put(t, 20, 2);
    std::map<int, TimerState> rec{{1, timer(0.0, -1.0, -1.0)}, {2, timer(5.0, -1.0, -1.0)}};
    double clock = 1.0;
    std::vector<std::int64_t> delivered;
    step_timers(
        t, t.snapshot(), clock,
        [&](const Entry& e) -> TimerState* { return &rec[e.value]; },
        [&](const Entry& e) {
            delivered.push_back(e.id);
            if (e.id == 10) clock = 6.0;  // mgr._time = 6.0 from the handler
            return Step::kContinue;
        },
        [](int) {});
    EXPECT_EQ(delivered, (std::vector<std::int64_t>{10, 20}));
}
