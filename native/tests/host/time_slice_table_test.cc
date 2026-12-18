// native/tests/host/time_slice_table_test.cc
//
// The TimeSlice process table's Python-free core (native App layer Stage 8,
// Task 8b.2; spec 2026-11-18-native-app-stage8-timers-timeslice-proximity
// sections 2.3 and 3.2). Each rule is pinned on the core directly; the
// authority was the frozen Python manager (the oracle, retired at Stage
// 8.end), and the expected frame numbers below were produced by running it.
//
// The hooks are fakes: a process is a FakeProc whose `strong` count stands
// for its refcount (the test's own hold is 1; a held process handle adds 1),
// and an entry handle is a FakeRef that resolves while its target's count
// is above zero -- the weakref's test.
#include <gtest/gtest.h>

#include "time_slice_table.h"

#include <cmath>
#include <deque>
#include <functional>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace {

using dauntless::host::timeslice::DueEntry;
using dauntless::host::timeslice::due;
using dauntless::host::timeslice::kExceed;
using dauntless::host::timeslice::ProcessHooks;
using dauntless::host::timeslice::ProcessTable;
using dauntless::host::timeslice::ProcState;
using dauntless::host::timeslice::restamp;
using dauntless::host::timeslice::schedule;
using dauntless::host::timeslice::stable_order;
using dauntless::host::timeslice::unscheduled;

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
constexpr double kFrame = 1.0 / 60.0;

struct FakeProc {
    std::string name;
    ProcState st;
    int strong = 1;          // the test's own hold
    bool has_state = true;
    bool raises = false;
    std::function<void(FakeProc&, double)> on_update;
};

struct FakeRef {
    FakeProc* target = nullptr;
    int id = -1;
    bool released = false;
};

class FakeHooks : public ProcessHooks {
public:
    std::deque<FakeRef> refs;
    std::vector<std::pair<std::string, double>> runs;   // (name, delay given)
    std::vector<std::string> events;                    // "acquire X" / "release X"
    int held = 0;                                       // acquired, not dropped
    int releases = 0;
    std::function<void(FakeRef&)> on_acquire;           // re-entrancy probes
    std::function<void(FakeRef&)> on_release;

    void* acquire(void* r) override {
        FakeRef& ref = *static_cast<FakeRef*>(r);
        EXPECT_FALSE(ref.released) << "acquire of a released ref " << ref.id;
        events.push_back("acquire " + ref.target->name);
        if (on_acquire) on_acquire(ref);
        if (ref.target->strong <= 0) return nullptr;
        ++ref.target->strong;
        ++held;
        return ref.target;
    }
    std::vector<std::string> drops;                     // names, in drop order
    void drop(void* p) override {
        drops.push_back(static_cast<FakeProc*>(p)->name);
        --static_cast<FakeProc*>(p)->strong;
        --held;
    }
    ProcState* state(void* p) override {
        FakeProc* fp = static_cast<FakeProc*>(p);
        return fp->has_state ? &fp->st : nullptr;
    }
    void release(void* r) override {
        FakeRef& ref = *static_cast<FakeRef*>(r);
        EXPECT_FALSE(ref.released) << "ref " << ref.id << " released twice";
        ref.released = true;
        ++releases;
        events.push_back("release " + ref.target->name);
        if (on_release) on_release(ref);
    }
    bool update(void* p, double delay) override {
        FakeProc& fp = *static_cast<FakeProc*>(p);
        // S10: the due list's handle keeps the process alive for its run.
        EXPECT_GT(fp.strong, 0) << fp.name << " ran unheld";
        runs.emplace_back(fp.name, delay);
        if (fp.on_update) fp.on_update(fp, delay);
        return !fp.raises;
    }

    void* new_ref(FakeProc& p) {
        refs.emplace_back();
        FakeRef& r = refs.back();
        r.target = &p;
        r.id = static_cast<int>(refs.size()) - 1;
        return &r;
    }
    int unreleased() const {
        int n = 0;
        for (const FakeRef& r : refs) n += r.released ? 0 : 1;
        return n;
    }
};

class ProcessTableTest : public ::testing::Test {
protected:
    // Declared before the tables: they release into it when destroyed.
    FakeHooks hooks;
    std::deque<FakeProc> procs;
    ProcessTable table{hooks};
    ProcessTable other{hooks};

    FakeProc& make(const std::string& name, double delay,
                   std::int64_t priority = 2, bool game = true) {
        procs.emplace_back();
        FakeProc& p = procs.back();
        p.name = name;
        p.st.delay = delay;
        p.st.priority = priority;
        p.st.game = game;
        return p;
    }
    // time_slice.py's Add: return early on an exact mark match.
    bool add(ProcessTable& t, FakeProc& p) {
        if (t.marked(p.st)) return false;
        t.append(p.st, hooks.new_ref(p));
        return true;
    }
    FakeProc& made(const std::string& name, double delay,
                   std::int64_t priority = 2, bool game = true) {
        FakeProc& p = make(name, delay, priority, game);
        add(table, p);
        return p;
    }
    static void kill(FakeProc& p) { --p.strong; }
    std::vector<std::string> live(ProcessTable& t) {
        std::vector<std::string> out;
        t.visit_live([&](void* p) {
            out.push_back(static_cast<FakeProc*>(p)->name);
            return true;
        });
        return out;
    }
    std::vector<std::string> ran() const {
        std::vector<std::string> out;
        for (const auto& r : hooks.runs) out.push_back(r.first);
        return out;
    }
};

using Names = std::vector<std::string>;

// ---------------------------------------------------------------------------
// The rule functions.

TEST(ProcessTableRules, DueIsStrictlyPastTheMargin) {
    EXPECT_EQ(kExceed, 1e-6);
    EXPECT_FALSE(due(1.0, 1.0));                 // on the delay
    EXPECT_FALSE(due(1.0 + 5e-7, 1.0));          // within the margin
    EXPECT_FALSE(due(1.0 + 1e-6, 1.0));          // ON the margin: not past it
    EXPECT_TRUE(due(1.0 + 2e-6, 1.0));
    EXPECT_TRUE(due(2.0, 1.0));
    EXPECT_FALSE(due(0.5, 1.0));
}

TEST(ProcessTableRules, NaNIsUnscheduledAndNeverDue) {
    ProcState st;
    EXPECT_TRUE(std::isnan(st.next));
    EXPECT_TRUE(unscheduled(st));
    EXPECT_FALSE(due(0.0, kNaN));
    EXPECT_FALSE(due(1e300, kNaN));
    EXPECT_FALSE(due(kInf, kNaN));
    st.delay = 0.25;
    schedule(st, 1.0);
    EXPECT_FALSE(unscheduled(st));
    EXPECT_EQ(st.next, 1.25);
}

TEST(ProcessTableRules, InfIsSpentAndNeverDue) {
    EXPECT_FALSE(due(0.0, kInf));
    EXPECT_FALSE(due(1e300, kInf));
    EXPECT_FALSE(due(kInf, kInf));
    ProcState st;
    st.next = kInf;
    EXPECT_FALSE(unscheduled(st));
}

TEST(ProcessTableRules, RestampIsFromThisRunAndSpendsANonPositiveDelay) {
    ProcState st;
    st.delay = 0.5;
    restamp(st, 7.0);
    EXPECT_EQ(st.next, 7.5);
    for (double d : {0.0, -0.5, -kInf, kNaN}) {
        st.delay = d;
        st.next = 1.0;
        restamp(st, 7.0);
        EXPECT_EQ(st.next, kInf) << d;
    }
}

// time_slice.py stores t + NaN and so never schedules or runs the process
// again (None is the only "unscheduled"); +inf is the NaN-free equivalent.
TEST(ProcessTableRules, ANaNScheduleIsStoredAsSpent) {
    ProcState st;
    st.delay = kNaN;
    schedule(st, 1.0);
    EXPECT_FALSE(unscheduled(st));
    EXPECT_EQ(st.next, kInf);
    st.delay = 0.5;
    restamp(st, kNaN);
    EXPECT_EQ(st.next, kInf);
}

TEST(ProcessTableRules, StableOrderSortsByPriorityKeepingTies) {
    ProcState s;
    int a, b, c, d, e;
    std::vector<DueEntry> v{{&a, &s, 3, 0.0}, {&b, &s, 2, 0.0},
                            {&c, &s, 3, 0.0}, {&d, &s, -4, 0.0},
                            {&e, &s, 2, 0.0}};
    stable_order(v);
    std::vector<void*> got;
    for (const DueEntry& x : v) got.push_back(x.proc);
    EXPECT_EQ(got, (std::vector<void*>{&d, &b, &e, &a, &c}));
}

// Past the size a library sorts by insertion (stable by accident): ties
// must still keep their order, so the sort itself must be a stable one.
TEST(ProcessTableRules, StableOrderKeepsTiesInALongDueList) {
    ProcState s;
    std::vector<int> slots(200);
    std::vector<DueEntry> v;
    for (int i = 0; i < 200; ++i) {
        v.push_back(DueEntry{&slots[i], &s, (i * 7) % 3, 0.0});
    }
    stable_order(v);
    for (std::size_t i = 1; i < v.size(); ++i) {
        ASSERT_LE(v[i - 1].priority, v[i].priority) << i;
        if (v[i - 1].priority == v[i].priority) {
            ASSERT_LT(v[i - 1].proc, v[i].proc) << "tie reordered at " << i;
        }
    }
}

// ---------------------------------------------------------------------------
// S5 at 60 Hz: the clock is a running sum of 1/60, as the game clock is. The
// frames are the oracle's; with no 1e-6 margin 5.0, 1.0, 0.5, 0.25 and 0.1
// each run a frame early somewhere in these ranges.

struct Cadence {
    double delay;
    int frames;
    std::vector<int> want;
};

std::vector<int> every(int first, int gap, int last) {
    std::vector<int> v;
    for (int f = first; f <= last; f += gap) v.push_back(f);
    return v;
}

TEST_F(ProcessTableTest, TheMarginAtExactMultiplesOfOneSixtieth) {
    const std::vector<Cadence> cases{
        {5.0, 700, {302, 603}},
        {1.0, 500, every(62, 61, 500)},
        {0.5, 500, every(32, 31, 500)},
        {0.25, 500, every(17, 16, 500)},
        {0.1, 500, every(8, 7, 500)},
        {kFrame, 500, every(3, 2, 500)},
        {2 * kFrame, 500, every(4, 3, 500)},
    };
    for (const Cadence& c : cases) {
        ProcessTable t{hooks};
        FakeProc& p = make("p", c.delay);
        add(t, p);
        std::vector<int> got;
        int frame = 0;
        p.on_update = [&](FakeProc&, double) { got.push_back(frame); };
        double clock = 0.0;
        for (frame = 1; frame <= c.frames; ++frame) {
            clock += kFrame;
            ASSERT_TRUE(t.tick(clock, clock));
        }
        EXPECT_EQ(got, c.want) << "delay " << c.delay;
    }
}

// ---------------------------------------------------------------------------
// S6: first sight only schedules.

TEST_F(ProcessTableTest, FirstSightOnlySchedules) {
    FakeProc& p = made("p", -1.0);      // due at once, were it scheduled
    FakeProc& q = made("q", 0.0);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    EXPECT_TRUE(hooks.runs.empty());
    EXPECT_EQ(p.st.next, 0.0);
    EXPECT_EQ(q.st.next, 1.0);
    ASSERT_TRUE(table.tick(1.5, 1.5));
    EXPECT_EQ(ran(), (Names{"p", "q"}));
    EXPECT_EQ(p.st.next, kInf);
    EXPECT_EQ(q.st.next, kInf);
}

// S9: a delay <= 0 is a one-shot; a later SetDelay does not re-arm it.
TEST_F(ProcessTableTest, ASpentOneShotIsNeverReArmed) {
    FakeProc& p = made("p", 0.0);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), Names{"p"});
    p.st.delay = 0.5;
    ASSERT_TRUE(table.tick(3.0, 3.0));
    ASSERT_TRUE(table.tick(100.0, 100.0));
    EXPECT_EQ(ran(), Names{"p"});
    EXPECT_EQ(p.st.next, kInf);
}

// S7: the clock is the process's flag's, read at collection.
TEST_F(ProcessTableTest, TheClockIsChosenByTheFlag) {
    FakeProc& g = made("g", 1.0, 2, true);
    FakeProc& r = made("r", 1.0, 2, false);
    ASSERT_TRUE(table.tick(10.0, 100.0));
    EXPECT_EQ(g.st.next, 11.0);
    EXPECT_EQ(r.st.next, 101.0);
    ASSERT_TRUE(table.tick(12.0, 100.5));
    EXPECT_EQ(ran(), Names{"g"});
    EXPECT_EQ(g.st.next, 13.0);
    r.st.game = true;                   // now reads the game clock: 14 > 101? no
    ASSERT_TRUE(table.tick(14.0, 200.0));
    EXPECT_EQ(ran(), (Names{"g", "g"}));
    EXPECT_EQ(r.st.next, 101.0);
}

// ---------------------------------------------------------------------------
// S8: stable sort by priority, read at collection.

TEST_F(ProcessTableTest, DueProcessesRunByPriorityTiesInRegistrationOrder) {
    for (auto [n, prio] : std::vector<std::pair<std::string, int>>{
             {"a", 3}, {"b", 2}, {"c", 3}, {"d", 2}, {"e", 0}, {"f", 2}}) {
        made(n, 0.5, prio);
    }
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"e", "b", "d", "f", "a", "c"}));
}

TEST_F(ProcessTableTest, PriorityIsReadAtCollection) {
    FakeProc& a = made("a", 0.5, 2);
    FakeProc& b = made("b", 0.5, 3);
    a.on_update = [&](FakeProc&, double) { b.st.priority = 0; };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b"}));   // b was collected at 3
    hooks.runs.clear();
    ASSERT_TRUE(table.tick(3.0, 3.0));
    EXPECT_EQ(ran(), (Names{"b", "a"}));
}

// ---------------------------------------------------------------------------
// S3 / S9: the delay read at the call, and again for the restamp.

TEST_F(ProcessTableTest, UpdateGetsTheDelayReadAtTheCall) {
    FakeProc& a = made("a", 0.5, 2);
    FakeProc& b = made("b", 0.5, 3);
    a.on_update = [&](FakeProc&, double) { b.st.delay = 0.25; };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    ASSERT_EQ(hooks.runs.size(), 2u);
    EXPECT_EQ(hooks.runs[0].second, 0.5);
    EXPECT_EQ(hooks.runs[1].second, 0.25);
    EXPECT_EQ(b.st.next, 2.25);
}

TEST_F(ProcessTableTest, TheRestampReadsTheDelayAfterUpdate) {
    FakeProc& a = made("a", 3 * kFrame);
    FakeProc& b = made("b", 3 * kFrame);
    a.on_update = [](FakeProc& self, double) { self.st.delay = 0.5; };
    b.on_update = [](FakeProc& self, double) { self.st.delay = 0.0; };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(a.st.next, 2.5);
    EXPECT_EQ(b.st.next, kInf);
}

TEST_F(ProcessTableTest, ALateRunRestampsFromItsOwnClockNotTheGrid) {
    FakeProc& p = made("p", 1.0);
    ASSERT_TRUE(table.tick(0.0, 0.0));
    ASSERT_TRUE(table.tick(3.7, 3.7));
    EXPECT_EQ(p.st.next, 4.7);
    ASSERT_TRUE(table.tick(4.0, 4.0));
    EXPECT_EQ(ran(), Names{"p"});
}

// ---------------------------------------------------------------------------
// S10: the due list holds strong handles.

TEST_F(ProcessTableTest, RemovedOrDroppedMidTickStillRunsIfDue) {
    FakeProc& a = made("a", 0.5);
    FakeProc& b = made("b", 0.5);
    FakeProc& c = made("c", 0.5);
    a.on_update = [&](FakeProc&, double) {
        table.remove(b.st, &b);
        kill(c);
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b", "c"}));
    EXPECT_EQ(b.st.next, 2.5);           // restamped: it ran
    EXPECT_EQ(c.st.next, 2.5);
    EXPECT_EQ(hooks.held, 0);
    EXPECT_EQ(c.strong, 0);              // the due list's hold was the last
    EXPECT_EQ(live(table), Names{"a"});
    hooks.runs.clear();
    ASSERT_TRUE(table.tick(3.0, 3.0));
    EXPECT_EQ(ran(), Names{"a"});
}

// The oracle's `due` list (and its loop variable `proc`) hold every due
// process until tick returns, so one that ran and lost its last other
// reference is still alive, and still counted live, for the rest of the
// tick (Task 8b.3; the differential's `count` inside an Update saw it).
// They are given back as CPython frees those locals: the list in reverse
// order, then the loop variable's process (the last one reached).
TEST_F(ProcessTableTest, EveryDueProcessIsHeldUntilTheTickEnds) {
    FakeProc& a = made("a", 0.5);
    FakeProc& b = made("b", 0.5);
    FakeProc& c = made("c", 0.5);
    int a_strong_in_b = -1;
    int a_strong_in_c = -1;
    std::vector<std::string> live_in_c;
    a.on_update = [&](FakeProc& self, double) { kill(self); };
    b.on_update = [&](FakeProc&, double) { a_strong_in_b = a.strong; };
    c.on_update = [&](FakeProc&, double) {
        a_strong_in_c = a.strong;
        live_in_c = live(table);
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    hooks.drops.clear();
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b", "c"}));
    EXPECT_EQ(a_strong_in_b, 1);         // the due list's hold only
    EXPECT_EQ(a_strong_in_c, 1);
    EXPECT_EQ(live_in_c, (Names{"a", "b", "c"}));
    EXPECT_EQ(a.strong, 0);              // given back when the tick ended
    EXPECT_EQ(hooks.held, 0);
    // The last drops are the due list's: b, a (reverse), then c (`proc`).
    ASSERT_GE(hooks.drops.size(), 3u);
    EXPECT_EQ(Names(hooks.drops.end() - 3, hooks.drops.end()), (Names{"b", "a", "c"}));
}

TEST_F(ProcessTableTest, AFailedTickGivesBackTheRaiserLast) {
    FakeProc& a = made("a", 0.5);
    FakeProc& b = made("b", 0.5);
    FakeProc& c = made("c", 0.5);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    b.raises = true;
    hooks.drops.clear();
    EXPECT_FALSE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b"}));
    EXPECT_EQ(hooks.held, 0);
    // The due list in reverse (c, a), then the raiser (`proc` = b).
    ASSERT_GE(hooks.drops.size(), 3u);
    EXPECT_EQ(Names(hooks.drops.end() - 3, hooks.drops.end()), (Names{"c", "a", "b"}));
}

TEST_F(ProcessTableTest, AProcessAddedMidTickIsFirstSeenNextTick) {
    FakeProc& a = made("a", 0.5);
    FakeProc& d = make("d", -1.0);
    a.on_update = [&](FakeProc&, double) { add(table, d); };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), Names{"a"});
    EXPECT_TRUE(unscheduled(d.st));
    ASSERT_TRUE(table.tick(2.1, 2.1));   // first sight: scheduled only
    EXPECT_EQ(ran(), Names{"a"});
    EXPECT_EQ(d.st.next, 2.1 - 1.0);
    ASSERT_TRUE(table.tick(2.2, 2.2));
    EXPECT_EQ(ran(), (Names{"a", "d"}));
}

// ---------------------------------------------------------------------------
// S11: an Update that raised.

TEST_F(ProcessTableTest, AFailedUpdateStopsTheTickAndIsNotRestamped) {
    FakeProc& a = made("a", 0.5);
    FakeProc& b = made("b", 0.5);
    FakeProc& c = made("c", 0.5);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    b.raises = true;
    EXPECT_FALSE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b"}));
    EXPECT_EQ(a.st.next, 2.5);           // ran before the raise: restamped
    EXPECT_EQ(b.st.next, 1.5);           // the raiser: not restamped
    EXPECT_EQ(c.st.next, 1.5);           // never ran
    EXPECT_EQ(hooks.held, 0);            // every collected handle given back
    b.raises = false;
    hooks.runs.clear();
    ASSERT_TRUE(table.tick(2.1, 2.1));
    EXPECT_EQ(ran(), (Names{"b", "c"}));
}

TEST_F(ProcessTableTest, AProcessWithNoStateFailsTheTick) {
    FakeProc& a = made("a", 0.5);
    FakeProc& b = made("b", 0.5);
    FakeProc& c = made("c", 0.5);
    b.has_state = false;
    EXPECT_FALSE(table.tick(1.0, 1.0));
    EXPECT_EQ(a.st.next, 1.5);           // scheduled before the failure
    EXPECT_TRUE(unscheduled(c.st));
    EXPECT_TRUE(hooks.runs.empty());
    EXPECT_EQ(hooks.held, 0);
}

// ---------------------------------------------------------------------------
// S12: the state lives on the process; the dedupe mark.

TEST_F(ProcessTableTest, NextAndPrioritySurviveRemoveAndClearAndReAdd) {
    FakeProc& p = made("p", 0.5, 3);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    EXPECT_EQ(p.st.next, 1.5);
    table.remove(p.st, &p);
    EXPECT_TRUE(live(table).empty());
    EXPECT_TRUE(add(table, p));
    ASSERT_TRUE(table.tick(1.2, 1.2));   // not first sight again
    EXPECT_EQ(p.st.next, 1.5);
    table.clear();
    EXPECT_TRUE(add(table, p));
    EXPECT_EQ(p.st.priority, 3);
    ASSERT_TRUE(table.tick(1.6, 1.6));
    EXPECT_EQ(ran(), Names{"p"});
    EXPECT_EQ(p.st.next, 1.6 + 0.5);
}

TEST_F(ProcessTableTest, AddReturnsEarlyOnlyOnAnExactMark) {
    EXPECT_NE(table.serial(), 0u);
    EXPECT_NE(table.serial(), other.serial());
    FakeProc& p = make("p", 0.5);
    EXPECT_TRUE(add(table, p));
    EXPECT_FALSE(add(table, p));
    EXPECT_EQ(table.size(), 1u);
    EXPECT_EQ(p.st.mgr_serial, table.serial());
    EXPECT_EQ(p.st.epoch, table.epoch());
    EXPECT_FALSE(other.marked(p.st));
    // clear bumps the epoch: the old mark no longer matches.
    const std::uint64_t e = table.epoch();
    table.clear();
    EXPECT_EQ(table.epoch(), e + 1);
    EXPECT_EQ(table.size(), 0u);
    EXPECT_TRUE(add(table, p));
    EXPECT_EQ(table.size(), 1u);
}

TEST_F(ProcessTableTest, RemoveOnAnyTableClearsTheMarkSoDuplicatesArePossible) {
    FakeProc& p = make("p", 0.5);
    EXPECT_TRUE(add(table, p));
    other.remove(p.st, &p);              // not in `other`; the mark still goes
    EXPECT_EQ(p.st.mgr_serial, 0u);
    EXPECT_TRUE(add(table, p));
    EXPECT_EQ(live(table), (Names{"p", "p"}));
    ASSERT_TRUE(table.tick(1.0, 1.0));   // entry 1 schedules; entry 2 not due
    EXPECT_TRUE(hooks.runs.empty());
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"p", "p"}));  // one state, two entries, two runs
}

// The oracle: a duplicate with delay -1 runs in its first tick, because its
// first entry schedules next = t - 1 and the second sees it due.
TEST_F(ProcessTableTest, DuplicatesShareOneStateWithinATick) {
    FakeProc& p = make("p", -1.0);
    add(table, p);
    other.remove(p.st, &p);
    add(table, p);
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_EQ(hooks.runs.size(), 1u);
    EXPECT_EQ(hooks.runs[0].second, -1.0);
    EXPECT_EQ(p.st.next, kInf);
}

// ---------------------------------------------------------------------------
// S13: dead entries are dropped; their count is bounded.

TEST_F(ProcessTableTest, CompactionKeepsTheRelativeOrder) {
    for (const char* n : {"a", "b", "c", "d", "e", "f"}) made(n, 0.5);
    kill(procs[1]);
    kill(procs[3]);
    kill(procs[4]);
    EXPECT_EQ(table.size(), 6u);
    EXPECT_EQ(table.compact(), 3u);
    EXPECT_EQ(table.size(), 3u);
    EXPECT_EQ(live(table), (Names{"a", "c", "f"}));
    EXPECT_EQ(hooks.releases, 3);
}

TEST_F(ProcessTableTest, TheTickDropsDeadEntriesSoChurnDoesNotGrowTheTable) {
    made("keep", 0.5);
    double t = 0.0;
    for (int i = 0; i < 1000; ++i) {
        FakeProc& p = made("churn", 0.5);
        if (i % 2) {
            t += kFrame;
            ASSERT_TRUE(table.tick(t, t));
        }
        kill(p);
        t += kFrame;
        ASSERT_TRUE(table.tick(t, t));
        ASSERT_EQ(table.size(), 1u) << i;
    }
    EXPECT_EQ(hooks.releases, 1000);
    EXPECT_EQ(hooks.held, 0);
}

TEST_F(ProcessTableTest, RemoveDropsDeadEntriesAndKeepsTheOrder) {
    for (const char* n : {"a", "b", "c", "d", "e"}) made(n, 0.5);
    kill(procs[0]);
    kill(procs[3]);
    table.remove(procs[2].st, &procs[2]);
    EXPECT_EQ(table.size(), 2u);
    EXPECT_EQ(live(table), (Names{"b", "e"}));
    EXPECT_EQ(hooks.releases, 3);
}

TEST_F(ProcessTableTest, EveryOwnedHandleIsReleasedExactlyOnce) {
    {
        ProcessTable t{hooks};
        for (const char* n : {"a", "b", "c", "d"}) add(t, make(n, 0.5));
        kill(procs[0]);
        ASSERT_TRUE(t.tick(1.0, 1.0));                  // a: dead, released
        t.remove(procs[1].st, &procs[1]);               // b: released
        EXPECT_EQ(hooks.releases, 2);
    }                                                   // c, d: the destructor
    EXPECT_EQ(hooks.releases, 4);
    EXPECT_EQ(hooks.held, 0);
}

// ---------------------------------------------------------------------------
// Re-entrancy: Update callbacks that add, remove, clear and tick.

TEST_F(ProcessTableTest, AnUpdateMayClearTheTable) {
    FakeProc& a = made("a", 0.5);
    made("b", 0.5);
    a.on_update = [&](FakeProc&, double) { table.clear(); };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"a", "b"}));
    EXPECT_EQ(table.size(), 0u);
    EXPECT_EQ(hooks.releases, 2);
    EXPECT_EQ(hooks.held, 0);
}

TEST_F(ProcessTableTest, AnUpdateMayRemoveItselfAndAddAnother) {
    FakeProc& a = made("a", 0.5);
    FakeProc& z = make("z", 0.5);
    a.on_update = [&](FakeProc& self, double) {
        table.remove(self.st, &self);
        add(table, z);
        add(table, self);                // its mark was cleared: appends
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(live(table), (Names{"z", "a"}));
    EXPECT_EQ(a.st.next, 2.5);
}

// The oracle: a nested tick runs the outer's process again (it is not yet
// restamped); the outer's restamp, from the outer clock, lands last.
TEST_F(ProcessTableTest, AnUpdateMayTickTheTableAgain) {
    FakeProc& q = made("q", 0.5);
    bool nested = false;
    q.on_update = [&](FakeProc&, double) {
        if (nested) return;
        nested = true;
        ASSERT_TRUE(table.tick(5.0, 5.0));
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    ASSERT_TRUE(table.tick(2.0, 2.0));
    EXPECT_EQ(ran(), (Names{"q", "q"}));
    EXPECT_EQ(q.st.next, 2.5);
    EXPECT_EQ(hooks.held, 0);
}

// ---------------------------------------------------------------------------
// The walk guard: a hook that re-enters the table DURING a walk (a dealloc's
// __del__, a collection) never erases under it. Remove the guard and the
// re-entrant remove erases C while the tick's pass is at B: the pass then
// reads D at C's index and C's handle is released before the pass is done.

TEST_F(ProcessTableTest, AReentrantRemoveDuringTheTickWalkTombstones) {
    for (const char* n : {"a", "b", "c", "d"}) made(n, 0.5);
    FakeProc& c = procs[2];
    bool once = false;
    hooks.on_acquire = [&](FakeRef& r) {
        if (r.target->name != "b" || once) return;
        once = true;
        table.remove(c.st, &c);
    };
    hooks.on_release = [&](FakeRef&) { EXPECT_FALSE(table.walking()); };
    hooks.events.clear();
    ASSERT_TRUE(table.tick(1.0, 1.0));
    EXPECT_EQ(hooks.events,
              (Names{"acquire a", "acquire b",
                     // the re-entrant remove's own pass
                     "acquire a", "acquire b", "acquire c", "acquire d",
                     "acquire d", "release c"}));
    EXPECT_TRUE(unscheduled(c.st));
    EXPECT_FALSE(unscheduled(procs[3].st));
    EXPECT_EQ(table.size(), 3u);
    EXPECT_EQ(live(table), (Names{"a", "b", "d"}));
    EXPECT_EQ(hooks.held, 0);
}

TEST_F(ProcessTableTest, AReentrantClearDuringAWalkTombstonesEverything) {
    for (const char* n : {"a", "b", "c"}) made(n, 0.5);
    const std::uint64_t e = table.epoch();
    bool once = false;
    hooks.on_acquire = [&](FakeRef& r) {
        if (r.target->name != "a" || once) return;
        once = true;
        table.clear();
    };
    hooks.on_release = [&](FakeRef&) { EXPECT_FALSE(table.walking()); };
    EXPECT_EQ(table.compact(), 0u);      // what is left once the walk ends
    EXPECT_EQ(table.size(), 0u);
    EXPECT_EQ(table.epoch(), e + 1);
    EXPECT_EQ(hooks.releases, 3);
    EXPECT_EQ(hooks.held, 0);
}

TEST_F(ProcessTableTest, AnEntryAppendedDuringAWalkIsKeptButNotVisited) {
    made("a", 0.5);
    made("b", 0.5);
    FakeProc& z = make("z", 0.5);
    bool once = false;
    hooks.on_acquire = [&](FakeRef& r) {
        if (r.target->name != "a" || once) return;
        once = true;
        add(table, z);
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    EXPECT_TRUE(unscheduled(z.st));      // not visited by the tick that saw it
    EXPECT_EQ(live(table), (Names{"a", "b", "z"}));
}

// A release that re-enters runs outside every walk and may mutate freely.
TEST_F(ProcessTableTest, AReleaseMayReenterTheTable) {
    made("a", 0.5);
    made("b", 0.5);
    FakeProc& z = make("z", 0.5);
    kill(procs[0]);
    hooks.on_release = [&](FakeRef& r) {
        EXPECT_FALSE(table.walking());
        if (r.target->name == "a") add(table, z);
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    EXPECT_EQ(live(table), (Names{"b", "z"}));
}

// tp_traverse: every handle the table owns, pending releases included.
TEST_F(ProcessTableTest, VisitRefsSeesEveryOwnedHandle) {
    for (const char* n : {"a", "b", "c", "d"}) made(n, 0.5);
    auto count = [&] {
        int n = 0;
        table.visit_refs([&](void*) { ++n; return 0; });
        return n;
    };
    EXPECT_EQ(count(), 4);
    kill(procs[1]);
    int mid = -1;
    hooks.on_acquire = [&](FakeRef& r) {
        if (r.target->name == "d") mid = count();
    };
    ASSERT_TRUE(table.tick(1.0, 1.0));
    hooks.on_acquire = nullptr;
    EXPECT_EQ(mid, 4);                   // b tombstoned but still owned
    EXPECT_EQ(count(), 3);
    EXPECT_EQ(count(), hooks.unreleased());
    // The visitor's first nonzero result stops the visit and is returned.
    int seen = 0;
    EXPECT_EQ(table.visit_refs([&](void*) { return ++seen == 2 ? 7 : 0; }), 7);
    EXPECT_EQ(seen, 2);
}

TEST_F(ProcessTableTest, VisitLiveStopsWhenTheCallbackFails) {
    for (const char* n : {"a", "b", "c"}) made(n, 0.5);
    Names seen;
    EXPECT_FALSE(table.visit_live([&](void* p) {
        seen.push_back(static_cast<FakeProc*>(p)->name);
        return seen.size() < 2;
    }));
    EXPECT_EQ(seen, (Names{"a", "b"}));
    EXPECT_EQ(hooks.held, 0);
}

}  // namespace
