// The AI walk's core, skeleton (native App layer Stage 5c Task 5; ai_walk.h)
// on hand-built mirror rows, with a FakeBridge recording every op in order.
// The fake's run_kind stands for the transitional per-kind handlers in
// aitree.cc: by default it answers kUsActive; a test gives a node a body
// (tick a child, push focus, build a node). The fake pins at every op's
// entry, as the host's bridge does (P3), and right after a body pushes
// focus (the host's walk-state wrappers pin there too). The Python side,
// against the frozen oracle, is tests/unit/test_ai_walk_differential.py.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <functional>
#include <map>
#include <new>
#include <span>
#include <vector>

#include "dauntless/combat/ai_walk.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::ai_walk;
using dauntless::TransformStore;

namespace {

struct Rec {
    Op op;
    int64_t h = -1;
    int64_t arg = 0;                 // RootList: which*2+store; hook: activated
    std::vector<int64_t> hs;         // Unpin / RootList store: the handles
};

struct FakeBridge : Bridge {
    Mirror& m;
    std::vector<Rec> log;
    std::vector<int64_t> pinned;     // a multiset: what is pinned now
    std::vector<int64_t> pin_calls;  // every handle ever pinned, in order
    std::map<int64_t, std::vector<int64_t>> focused, active;
    size_t pending = 0;
    bool bd = false, obs = false;
    // A node's body, run by run_kind (default: answers kUsActive).
    std::map<int64_t, std::function<int(int64_t*)>> body;
    std::function<int()> on_flush;
    std::function<int(int64_t, bool)> on_hook;

    explicit FakeBridge(Mirror& mm) : m(mm) {}

    void pin_step() {
        std::vector<int64_t> v;
        unpinned(&v);
        for (int64_t h : v) {
            pinned.push_back(h);
            pin_calls.push_back(h);
        }
        mark_pinned();
    }
    int run_kind(int64_t node, NodeKind, double, int64_t* status) override {
        pin_step();
        log.push_back({Op::RunKind, node});
        auto it = body.find(node);
        if (it != body.end()) return it->second(status);
        *status = kUsActive;
        return 0;
    }
    int foreign(int64_t node, double, int64_t* status) override {
        pin_step();
        log.push_back({Op::Foreign, node});
        *status = 7;
        return 0;
    }
    int timed(int64_t node, NodeKind, double, int64_t* status) override {
        pin_step();
        log.push_back({Op::Timed, node});
        *status = kUsActive;
        return 0;
    }
    int lost_focus(int64_t node) override {
        pin_step();
        log.push_back({Op::LostFocus, node});
        return 0;
    }
    int flush_got_focus() override {
        pin_step();
        log.push_back({Op::FlushGotFocus});
        pending = 0;
        return on_flush ? on_flush() : 0;
    }
    size_t pending_len() const override { return pending; }
    int pending_truncate(size_t n) override {
        pin_step();
        log.push_back({Op::PendingTruncate, -1, static_cast<int64_t>(n)});
        pending = std::min(pending, n);
        return 0;
    }
    int activation_hook(int64_t node, bool activated) override {
        pin_step();
        log.push_back({Op::ActivationHook, node, activated ? 1 : 0});
        return on_hook ? on_hook(node, activated) : 0;
    }
    int root_list(int64_t root, RootList which, bool store,
                  std::vector<int64_t>* handles) override {
        pin_step();
        auto& lists = which == RootList::Focused ? focused : active;
        Rec r{Op::RootList, root, static_cast<int64_t>(which) * 2 + (store ? 1 : 0)};
        if (store) {
            lists[root] = *handles;
            r.hs = *handles;
        } else {
            *handles = lists[root];
        }
        log.push_back(r);
        return 0;
    }
    int observe_root(int64_t node) override {
        pin_step();
        log.push_back({Op::ObserveRoot, node});
        return 0;
    }
    int unpin(std::span<const int64_t> hs) override {
        Rec r{Op::Unpin};
        for (int64_t h : hs) {
            r.hs.push_back(h);
            auto it = std::find(pinned.begin(), pinned.end(), h);
            EXPECT_NE(it, pinned.end()) << "unpinned a handle that was not pinned: " << h;
            if (it != pinned.end()) pinned.erase(it);
        }
        log.push_back(r);
        return 0;
    }
    bool breakdown() const override { return bd; }
    bool observing() const override { return obs; }

    // The ops of the log other than `except`, from index `from`.
    std::vector<Op> ops(size_t from = 0, Op except = Op::kCount) const {
        std::vector<Op> out;
        for (size_t i = from; i < log.size(); ++i)
            if (log[i].op != except) out.push_back(log[i].op);
        return out;
    }
    size_t count(Op op, size_t from = 0) const {
        size_t n = 0;
        for (size_t i = from; i < log.size(); ++i) n += log[i].op == op;
        return n;
    }
};

struct AiWalk : ::testing::Test {
    TransformStore store;
    Mirror m{store};
    FakeBridge b{m};

    void SetUp() override {
        // The walk state is process-wide: start from none.
        ASSERT_GE(release_walk_state(b), 0);
        b.log.clear();
        b.pinned.clear();
        b.pin_calls.clear();
    }
    void TearDown() override {
        b.body.clear();
        b.on_flush = nullptr;
        b.on_hook = nullptr;
        EXPECT_GE(release_walk_state(b), 0);
        EXPECT_TRUE(b.pinned.empty()) << "pins left after the walk state was released";
    }

    // A ship Object row, alive unless the test says otherwise.
    int64_t ship(bool damageable = true) {
        const int64_t h = m.register_row(Kind::Object);
        m.set_i(h, Field::is_damageable, damageable ? 1 : 0);
        m.set_f(h, Field::_life_time, 1.0e30);  // objects.LIFETIME_UNSET
        return h;
    }
    int64_t node(NodeKind kind = NodeKind::Plain, int64_t on_ship = -1) {
        const int64_t h = m.register_row(Kind::AiNode);
        m.set_i(h, Field::ain_kind, static_cast<int64_t>(kind));
        if (on_ship != -1) m.set_ref(h, Field::ain_ship, on_ship);
        return h;
    }
    int64_t walk(int64_t n, double gt = 0.0) {
        int64_t status = -99;
        EXPECT_EQ(tick(m, b, n, gt, &status), 0) << error();
        return status;
    }
    // `child` ticked from `parent`'s body (a nested, non-root walk).
    void ticks(int64_t parent, std::vector<int64_t> children, bool focus = false) {
        b.body[parent] = [this, parent, children, focus](int64_t* status) {
            if (focus) {
                reached_push(parent);
                b.pin_step();
            }
            for (int64_t c : children) {
                int64_t s = 0;
                if (tick(m, b, c, 0.0, &s) < 0) return -1;
                b.pin_step();  // the host pins when a nested walk returns
            }
            *status = kUsActive;
            return 0;
        };
    }
    // A leaf that takes focus (`_reached_this_tick.append(ai)`).
    void focus_leaf(int64_t leaf) { ticks(leaf, {}, /*focus=*/true); }
    bool ran(int64_t n) const {
        for (const Rec& r : b.log)
            if (r.op == Op::RunKind && r.h == n) return true;
        return false;
    }
};

std::vector<int64_t> sorted(std::vector<int64_t> v) {
    std::sort(v.begin(), v.end());
    return v;
}

TEST_F(AiWalk, DyingShipEndsTheNodeWithNoBridgeCall) {
    const int64_t s = ship();
    m.set_i(s, Field::_dying, 1);
    const int64_t n = node(NodeKind::Plain, s);
    EXPECT_EQ(walk(n), kUsDone);
    // P21: the root end's transitional RootList ops are the only ones.
    EXPECT_TRUE(b.ops(0, Op::RootList).empty());
    EXPECT_FALSE(ran(n));
}

TEST_F(AiWalk, LifeTimeBelowTheThresholdIsDying) {
    const int64_t s = ship();
    m.set_f(s, Field::_life_time, 5.0);
    const int64_t n = node(NodeKind::Plain, s);
    EXPECT_EQ(walk(n), kUsDone);
    EXPECT_FALSE(ran(n));
    m.set_f(s, Field::_life_time, 2.0e6);
    EXPECT_EQ(walk(n), kUsActive);
    EXPECT_TRUE(ran(n));
}

TEST_F(AiWalk, NonDamageableShipIsAlive) {
    const int64_t s = ship(/*damageable=*/false);
    m.set_i(s, Field::_dead, 1);
    m.set_f(s, Field::_life_time, 0.0);
    const int64_t n = node(NodeKind::Plain, s);
    EXPECT_EQ(walk(n), kUsActive);
    EXPECT_TRUE(ran(n));
}

TEST_F(AiWalk, DeadShipIsOutOfAction) {
    const int64_t s = ship();
    m.set_i(s, Field::_dead, 1);
    EXPECT_EQ(walk(node(NodeKind::Plain, s)), kUsDone);
}

TEST_F(AiWalk, AnUnrepresentableShipReadsAliveAndIsCounted) {
    // P8: `_ship` -2 (no Object row) is alive, empties the slot, counted.
    const int64_t n = node(NodeKind::Plain);
    m.set_ref(n, Field::ain_ship, kRefUnrepresentable);
    const uint64_t before = counts().death_checks;
    EXPECT_EQ(walk(n), kUsActive);
    EXPECT_TRUE(ran(n));
    EXPECT_EQ(counts().death_checks - before, 1u);
}

TEST_F(AiWalk, OneDeathCheckPerShipPerRoot) {
    const int64_t s = ship();
    const int64_t parent = node(NodeKind::PriorityList, s);
    const int64_t child = node(NodeKind::Plain, s);
    ticks(parent, {child});
    const uint64_t before = counts().death_checks;
    walk(parent);
    EXPECT_TRUE(ran(child));
    EXPECT_EQ(counts().death_checks - before, 1u);
    // A new root walk asks again.
    walk(parent);
    EXPECT_EQ(counts().death_checks - before, 2u);
}

TEST_F(AiWalk, ReachedAllIsDeduplicatedByHandle) {
    const int64_t parent = node(NodeKind::Sequence);
    const int64_t child = node(NodeKind::Plain);
    ticks(parent, {child, child});
    walk(parent);
    EXPECT_EQ(b.count(Op::RunKind), 3u);  // the child ran twice
    EXPECT_EQ(b.active[parent], (std::vector<int64_t>{parent, child}));
}

TEST_F(AiWalk, NotStockGoesToForeign) {
    const int64_t n = node(NodeKind::NotStock);
    EXPECT_EQ(walk(n), 7);
    const std::vector<Op> ops = b.ops(0, Op::RootList);
    ASSERT_EQ(ops, (std::vector<Op>{Op::Foreign, Op::ActivationHook}));
    EXPECT_EQ(b.log[0].op, Op::Foreign);
    EXPECT_EQ(b.log[0].h, n);
}

TEST_F(AiWalk, TheBreakdownSendsAStockKindToTimed) {
    const int64_t n = node(NodeKind::Plain);
    b.bd = true;
    walk(n);
    EXPECT_EQ(b.count(Op::Timed), 1u);
    EXPECT_EQ(b.count(Op::RunKind), 0u);
    b.bd = false;
}

TEST_F(AiWalk, TheObserverIsCalledAtEachDispatchWhileSet) {
    const int64_t parent = node(NodeKind::PriorityList);
    const int64_t child = node(NodeKind::Plain);
    ticks(parent, {child});
    walk(parent);
    EXPECT_EQ(b.count(Op::ObserveRoot), 0u);
    b.obs = true;
    walk(parent);
    b.obs = false;
    ASSERT_EQ(b.count(Op::ObserveRoot), 2u);
    std::vector<int64_t> seen;
    for (const Rec& r : b.log)
        if (r.op == Op::ObserveRoot) seen.push_back(r.h);
    EXPECT_EQ(seen, (std::vector<int64_t>{parent, child}));
}

TEST_F(AiWalk, RootEndWithNoChangeMakesNoBridgeCall) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t leaf = node(NodeKind::Plain);
    ticks(root, {leaf});
    focus_leaf(leaf);
    walk(root);
    const size_t start = b.log.size();
    walk(root);
    // The root end: everything after the walk's last dispatch op.
    size_t end_from = start;
    for (size_t i = start; i < b.log.size(); ++i)
        if (b.log[i].op == Op::RunKind) end_from = i + 1;
    for (Op op : {Op::LostFocus, Op::FlushGotFocus, Op::ActivationHook, Op::Unpin})
        EXPECT_EQ(b.count(op, end_from), 0u) << "op " << op_name(op);
    EXPECT_EQ(b.ops(end_from, Op::RootList), std::vector<Op>{});
}

TEST_F(AiWalk, LostFocusThenFlushThenActivationInPythonsOrder) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t a = node(NodeKind::Plain);
    const int64_t c = node(NodeKind::Plain);
    focus_leaf(a);
    focus_leaf(c);
    ticks(root, {a});
    walk(root);
    // The next walk takes the other branch; an arrival is queued.
    ticks(root, {c});
    const auto c_body = b.body[c];
    b.body[c] = [this, c_body](int64_t* status) {
        b.pending = 1;
        return c_body(status);
    };
    const size_t start = b.log.size();
    walk(root);
    std::vector<Rec> edges;
    for (size_t i = start; i < b.log.size(); ++i) {
        const Op op = b.log[i].op;
        if (op == Op::LostFocus || op == Op::FlushGotFocus || op == Op::ActivationHook)
            edges.push_back(b.log[i]);
    }
    ASSERT_EQ(edges.size(), 4u);
    EXPECT_EQ(edges[0].op, Op::LostFocus);
    EXPECT_EQ(edges[0].h, a);
    EXPECT_EQ(edges[1].op, Op::FlushGotFocus);
    EXPECT_EQ(edges[2].op, Op::ActivationHook);
    EXPECT_EQ(edges[2].h, a);
    EXPECT_EQ(edges[2].arg, 0);
    EXPECT_EQ(edges[3].op, Op::ActivationHook);
    EXPECT_EQ(edges[3].h, c);
    EXPECT_EQ(edges[3].arg, 1);
    EXPECT_EQ(b.focused[root], std::vector<int64_t>{c});
    EXPECT_EQ(b.active[root], (std::vector<int64_t>{root, c}));
    EXPECT_EQ(m.get_i(a, Field::ain_is_active_in_tree), 0);
    EXPECT_EQ(m.get_i(c, Field::ain_is_active_in_tree), 1);
}

TEST_F(AiWalk, NoBridgeCallNoPins) {
    // A walk that makes no op (here a nested one: a node on a dying ship,
    // walked from its parent's body) takes no pin.
    const int64_t s = ship();
    m.set_i(s, Field::_dying, 1);
    const int64_t parent = node(NodeKind::PriorityList);
    const int64_t child = node(NodeKind::Plain, s);
    size_t pins_before = 0, pins_after = 0;
    uint64_t free_before = 0, free_after = 0;
    b.body[parent] = [&](int64_t* status) {
        pins_before = b.pin_calls.size();
        free_before = counts().bridge_free_walks;
        int64_t st = 0;
        if (tick(m, b, child, 0.0, &st) < 0) return -1;
        pins_after = b.pin_calls.size();
        free_after = counts().bridge_free_walks;
        EXPECT_EQ(st, kUsDone);
        *status = kUsActive;
        return 0;
    };
    walk(parent);
    EXPECT_EQ(pins_after, pins_before);
    EXPECT_EQ(free_after - free_before, 1u);
}

TEST_F(AiWalk, FirstBridgeCallPinsEverythingHeldOnce) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t leaf = node(NodeKind::Plain);
    ticks(root, {leaf});
    focus_leaf(leaf);
    walk(root);
    // Held: reached-all {root, leaf}, reached {leaf}: each entry pinned once
    // however many ops ran after it was taken.
    EXPECT_GT(b.log.size(), 4u);
    EXPECT_EQ(sorted(b.pin_calls), sorted({root, leaf, leaf}));
}

TEST_F(AiWalk, PinsReleaseAtTheNextRootStart) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t leaf = node(NodeKind::Plain);
    ticks(root, {leaf});
    focus_leaf(leaf);
    walk(root);
    EXPECT_EQ(sorted(b.pinned), sorted({root, leaf, leaf}));
    const size_t start = b.log.size();
    walk(root);
    // The root start's releases come first, in the oracle's order: the
    // reached list, then the reached-all list (each released as a list
    // dealloc releases its items, last first).
    ASSERT_GE(b.log.size(), start + 2);
    EXPECT_EQ(b.log[start].op, Op::Unpin);
    EXPECT_EQ(b.log[start].hs, std::vector<int64_t>{leaf});
    EXPECT_EQ(b.log[start + 1].op, Op::Unpin);
    EXPECT_EQ(b.log[start + 1].hs, (std::vector<int64_t>{leaf, root}));
    EXPECT_EQ(b.log[start + 2].op, Op::RunKind);
}

TEST_F(AiWalk, NodeCreatedInsideABridgeCallIsWalked) {
    const int64_t root = node(NodeKind::PriorityList);
    int64_t made = -1;
    b.body[root] = [&](int64_t* status) {
        // Grow the AiNode table well past its capacity, then walk the new
        // node: the core holds handles, never a row, across the op.
        for (int i = 0; i < 300; ++i) made = node(NodeKind::Plain);
        int64_t st = 0;
        if (tick(m, b, made, 0.0, &st) < 0) return -1;
        b.pin_step();
        *status = kUsActive;
        return 0;
    };
    EXPECT_EQ(walk(root), kUsActive);
    EXPECT_TRUE(ran(made));
    EXPECT_EQ(b.active[root], (std::vector<int64_t>{root, made}));
    EXPECT_EQ(m.get_i(root, Field::ain_is_active_in_tree), 1);
}

TEST_F(AiWalk, NestedRootAdoptsTheInnerState) {
    // P1: a root walk started from the root end (here from the GotFocus
    // flush) replaces the walk state; the outer root's activation
    // reconcile, whose statement starts after it, reads the INNER walk's
    // reached-all list and stores it.
    const int64_t outer = node(NodeKind::Plain);
    const int64_t inner = node(NodeKind::Plain);
    b.body[outer] = [this](int64_t* status) {
        b.pending = 1;
        *status = kUsActive;
        return 0;
    };
    bool once = false;
    b.on_flush = [&]() {
        if (once) return 0;
        once = true;
        int64_t st = 0;
        return tick(m, b, inner, 0.0, &st);
    };
    walk(outer);
    EXPECT_TRUE(once);
    EXPECT_EQ(b.active[inner], std::vector<int64_t>{inner});
    EXPECT_EQ(b.active[outer], std::vector<int64_t>{inner});
    EXPECT_EQ(m.get_i(outer, Field::ain_is_active_in_tree), 0);
}

TEST_F(AiWalk, NestedRootFromAnActivationHookKeepsTheOuterLocal) {
    // A reconciler already running keeps the list it was handed (Python's
    // argument binding): an inner root walk from an activation hook leaves
    // the outer storing its own reached-all list, and the retired list's
    // pins are released when that reconciler returns.
    const int64_t outer = node(NodeKind::Plain);
    const int64_t inner = node(NodeKind::Plain);
    bool once = false;
    b.on_hook = [&](int64_t h, bool on) {
        if (once || h != outer || !on) return 0;
        once = true;
        int64_t st = 0;
        return tick(m, b, inner, 0.0, &st);
    };
    walk(outer);
    EXPECT_TRUE(once);
    EXPECT_EQ(b.active[inner], std::vector<int64_t>{inner});
    EXPECT_EQ(b.active[outer], std::vector<int64_t>{outer});
    // Held now: only the inner walk's reached-all list (the outer's, retired,
    // went with the reconciler).
    EXPECT_EQ(b.pinned, std::vector<int64_t>{inner});
}

TEST_F(AiWalk, ReachedTruncateCutsPendingThroughTheBridge) {
    b.pending = 3;
    ASSERT_EQ(reached_truncate(b, 0, 0, 3), 0);
    EXPECT_EQ(b.count(Op::PendingTruncate), 0u);
    ASSERT_EQ(reached_truncate(b, 0, 0, 1), 0);
    ASSERT_EQ(b.count(Op::PendingTruncate), 1u);
    EXPECT_EQ(b.log.back().arg, 1);
    EXPECT_EQ(b.pending, 1u);
}

TEST_F(AiWalk, ReachedTruncateReleasesTheCutPinsLastFirst) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t x = node(NodeKind::Plain);
    const int64_t y = node(NodeKind::Plain);
    b.body[root] = [&](int64_t* status) {
        const size_t f = reached_len(), a = reached_all_len();
        int64_t st = 0;
        for (int64_t c : {x, y}) {
            if (tick(m, b, c, 0.0, &st) < 0) return -1;
            b.pin_step();
        }
        const size_t before = b.log.size();
        if (reached_truncate(b, f, a, b.pending_len()) < 0) return -1;
        EXPECT_EQ(b.log.size(), before + 1);
        EXPECT_EQ(b.log.back().op, Op::Unpin);
        EXPECT_EQ(b.log.back().hs, (std::vector<int64_t>{y, x}));
        EXPECT_EQ(reached_all_len(), a);
        *status = kUsActive;
        return 0;
    };
    walk(root);
    EXPECT_EQ(b.active[root], std::vector<int64_t>{root});
}

TEST_F(AiWalk, ANoneNodeIsDoneAndResetsAtTheRoot) {
    const int64_t root = node(NodeKind::Plain);
    walk(root);
    EXPECT_EQ(reached_all_len(), 1u);
    EXPECT_EQ(walk(-1), kUsDone);
    EXPECT_EQ(reached_all_len(), 0u);  // a root walk of None still resets
}

TEST_F(AiWalk, ReleaseWalkStateRefusesInsideAWalkAndReportsDrops) {
    const int64_t root = node(NodeKind::Plain);
    int inside = -2;
    b.body[root] = [&](int64_t* status) {
        inside = release_walk_state(b);
        *status = kUsActive;
        return 0;
    };
    walk(root);
    EXPECT_EQ(inside, 0);
    EXPECT_EQ(depth(), 0);
    EXPECT_EQ(release_walk_state(b), 1);
    EXPECT_EQ(release_walk_state(b), 0);
}

TEST_F(AiWalk, MinDueKeepsTheSmallest) {
    min_due_reset();
    note_due(3.0);
    note_due(5.0);
    note_due(2.5);
    EXPECT_EQ(min_due(), 2.5);
    min_due_reset();
    EXPECT_TRUE(min_due() > 1.0e300);
}

TEST_F(AiWalk, AnOpErrorUnwindsAndRestoresTheDepth) {
    const int64_t root = node(NodeKind::PriorityList);
    const int64_t leaf = node(NodeKind::Plain);
    b.body[root] = [&](int64_t*) { return -1; };
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, root, 0.0, &st), -1);
    EXPECT_EQ(depth(), 0);
    (void)leaf;
}

TEST_F(AiWalk, AnExceptionThroughTheWalkRestoresTheDepth) {
    // An allocation failure inside an op unwinds the core: the depth comes
    // back (Python's `finally`), and the frames the walk pushed go.
    const int64_t root = node(NodeKind::PriorityList);
    b.body[root] = [](int64_t*) -> int { throw std::bad_alloc(); };
    int64_t st = 0;
    EXPECT_THROW(tick(m, b, root, 0.0, &st), std::bad_alloc);
    EXPECT_EQ(depth(), 0);
    b.body.clear();
    EXPECT_EQ(walk(root), kUsActive);
}

TEST_F(AiWalk, AStaleNodeHandleIsTheCoresOwnError) {
    const int64_t n = node(NodeKind::Plain);
    m.unregister_row(n);
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, n, 0.0, &st), -1);
    EXPECT_NE(std::string(error()), "");
    EXPECT_EQ(depth(), 0);
}

}  // namespace
