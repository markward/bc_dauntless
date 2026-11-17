// The AI walk's core (native App layer Stage 5c Tasks 5-6; ai_walk.h) on
// hand-built mirror rows, with a FakeBridge recording every op in order.
// Task 6: the leaf kinds (Plain, Preprocessing, Builder) run in the core;
// the fake's leaf ops stand for aitree.cc's P11 bodies (a due step writes
// the row as the host's does). The fake's run_kind stands for the
// transitional container handlers (gone in Task 7): `kBody` (RandomAI, still
// served by run_kind) is the stand-in kind for a node given a body (tick a
// child, push focus, build a node); by default it answers kUsActive. The
// fake pins at every op's entry, as the host's bridge does (P3), captures
// every live PreprocessingAI visit's locals there (THE VISIT LOCALS), and
// pins right after a body pushes focus (the host's walk-state wrappers pin
// there too). The Python side, against the frozen oracle, is
// tests/unit/test_ai_walk_differential.py.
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
#include <string>
#include <vector>

#include "dauntless/combat/ai_walk.h"
#include "dauntless/combat/mirror.h"
#include "dauntless/transform_store.h"

using namespace dauntless::combat;
using namespace dauntless::combat::ai_walk;
using dauntless::TransformStore;

namespace {

// A kind the core still hands to run_kind (until Task 7): the stand-in for
// a node whose body a test writes.
constexpr NodeKind kBody = NodeKind::Random;

struct Rec {
    Op op;
    int64_t h = -1;
    // RootList: which*2+store; hook: activated; PreprocessStep: the arity;
    // Unpin: the visit records released; BadRef: the Field.
    int64_t arg = 0;
    std::vector<int64_t> hs{};       // Unpin / RootList store: the handles
};

struct FakeBridge : Bridge {
    Mirror& m;
    std::vector<Rec> log;
    std::vector<int64_t> pinned;     // a multiset: what is pinned now
    std::vector<int64_t> pin_calls;  // every handle ever pinned, in order
    std::vector<int64_t> visits;     // captured visit records (their nodes)
    std::vector<int64_t> captures;   // every visit ever captured, in order
    std::map<int64_t, std::vector<int64_t>> focused, active;
    size_t pending = 0;
    std::vector<int64_t> queued;     // the nodes behind `pending`
    bool bd = false, obs = false;
    // A node's body, run by run_kind (default: answers kUsActive).
    std::map<int64_t, std::function<int(int64_t*)>> body;
    std::function<int()> on_flush;
    std::function<int(int64_t, bool)> on_hook;
    // The leaf ops' answers (Task 6). A due step reschedules by `interval`
    // (default 1.0); a PreprocessingAI step answers `ps` (default
    // kPsNormal); a PlainAI step answers `plain_status` (default: the
    // status unchanged). `step` replaces a node's step outright.
    std::map<int64_t, double> interval;
    std::map<int64_t, int64_t> ps, plain_status;
    std::map<int64_t, std::function<int()>> step;
    std::map<int64_t, int> latch_on_call;  // select_target_init latches on call N
    std::map<int64_t, int> select_calls;
    int64_t probed_arity = 1;
    bool builder_fails = false;

    explicit FakeBridge(Mirror& mm) : m(mm) {}

    void pin_step() {
        std::vector<int64_t> v;
        unpinned(&v);
        for (int64_t h : v) {
            pinned.push_back(h);
            pin_calls.push_back(h);
        }
        mark_pinned();
        std::vector<int64_t> vis;
        uncaptured_visits(&vis);
        for (int64_t h : vis) {
            visits.push_back(h);
            captures.push_back(h);
        }
        mark_captured();
    }
    double next_of(int64_t node, double gt) {
        auto it = interval.find(node);
        return gt + (it != interval.end() ? it->second : 1.0);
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
        m.set_i(node, Field::ain_has_focus, 0);
        m.set_i(node, Field::ain_got_focus_called, 0);
        return 0;
    }
    int flush_got_focus() override {
        pin_step();
        log.push_back({Op::FlushGotFocus});
        pending = 0;
        for (int64_t h : queued) m.set_i(h, Field::ain_got_focus_called, 1);
        queued.clear();
        return on_flush ? on_flush() : 0;
    }
    size_t pending_len() const override { return pending; }
    int pending_truncate(size_t n) override {
        pin_step();
        log.push_back({Op::PendingTruncate, -1, static_cast<int64_t>(n)});
        pending = std::min(pending, n);
        if (queued.size() > pending) queued.resize(pending);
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
    int unpin(std::span<const int64_t> hs, size_t nvisits) override {
        Rec r{Op::Unpin, -1, static_cast<int64_t>(nvisits)};
        EXPECT_LE(nvisits, visits.size()) << "released a visit that was not captured";
        for (size_t i = 0; i < nvisits && !visits.empty(); ++i) visits.pop_back();
        for (int64_t h : hs) {
            r.hs.push_back(h);
            auto it = std::find(pinned.begin(), pinned.end(), h);
            EXPECT_NE(it, pinned.end()) << "unpinned a handle that was not pinned: " << h;
            if (it != pinned.end()) pinned.erase(it);
        }
        log.push_back(r);
        return 0;
    }
    // ── Task 6: the leaf ops ──
    int queue_got_focus(int64_t node) override {
        pin_step();
        log.push_back({Op::QueueGotFocus, node});
        if (std::find(queued.begin(), queued.end(), node) == queued.end()) {
            queued.push_back(node);
            ++pending;
        }
        return 0;
    }
    int plain_step(int64_t node, double gt) override {
        pin_step();
        log.push_back({Op::PlainStep, node});
        auto st = step.find(node);
        if (st != step.end()) return st->second();
        auto ps_it = plain_status.find(node);
        if (ps_it != plain_status.end()) m.set_i(node, Field::ain_status, ps_it->second);
        m.set_f(node, Field::ain_next_update_time, next_of(node, gt));
        note_due(m.get_f(node, Field::ain_next_update_time));
        return 0;
    }
    int preprocess_step(int64_t node, double gt, int64_t arity, int64_t* result) override {
        pin_step();
        log.push_back({Op::PreprocessStep, node, arity});
        auto st = step.find(node);
        if (st != step.end() && st->second() < 0) return -1;
        auto it = ps.find(node);
        *result = it != ps.end() ? it->second : kPsNormal;
        m.set_i(node, Field::ain_last_preprocess_status, *result);
        m.set_f(node, Field::ain_next_update_time, next_of(node, gt));
        note_due(m.get_f(node, Field::ain_next_update_time));
        return 0;
    }
    int select_target_init(int64_t node) override {
        pin_step();
        log.push_back({Op::SelectTargetInit, node});
        const int n = ++select_calls[node];
        auto it = latch_on_call.find(node);
        if (it != latch_on_call.end() && n >= it->second)
            m.set_i(node, Field::ain_select_latched, 1);
        return 0;
    }
    int arity_probe(int64_t node, int64_t* arity) override {
        pin_step();
        log.push_back({Op::ArityProbe, node});
        m.set_i(node, Field::ain_arity_inst_addr, m.get_i(node, Field::ain_pre_inst_addr));
        m.set_i(node, Field::ain_arity_method_id, m.get_i(node, Field::ain_pre_method_id));
        m.set_i(node, Field::ain_arity, probed_arity);
        m.set_i(node, Field::ain_arity_set, 1);
        *arity = probed_arity;
        return 0;
    }
    int activate_builder(int64_t node) override {
        pin_step();
        log.push_back({Op::ActivateBuilder, node});
        m.set_i(node, builder_fails ? Field::ain_activation_failed : Field::ain_activated, 1);
        return 0;
    }
    int retain_subtree_focus(int64_t node) override {
        pin_step();
        log.push_back({Op::RetainSubtreeFocus, node});
        return 0;
    }
    int bad_ref(int64_t node, Field field) override {
        pin_step();
        log.push_back({Op::BadRef, node, static_cast<int64_t>(field)});
        return -1;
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
    // The ops from `from`, less every RootList (P21, gone in Task 8) and the
    // Unpins the walk's root start makes (the release of the walk-state
    // pins the previous walk's RootList ops took).
    std::vector<Op> walk_ops(size_t from) const {
        std::vector<Op> out;
        bool started = false;
        for (size_t i = from; i < log.size(); ++i) {
            if (log[i].op == Op::RootList) continue;
            if (!started && log[i].op == Op::Unpin) continue;
            started = true;
            out.push_back(log[i].op);
        }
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
        b.visits.clear();
        b.captures.clear();
    }
    void TearDown() override {
        b.body.clear();
        b.step.clear();
        b.on_flush = nullptr;
        b.on_hook = nullptr;
        EXPECT_GE(release_walk_state(b), 0);
        EXPECT_TRUE(b.pinned.empty()) << "pins left after the walk state was released";
        EXPECT_TRUE(b.visits.empty()) << "visit locals left after every frame returned";
    }

    // A ship Object row, alive unless the test says otherwise.
    int64_t ship(bool damageable = true) {
        const int64_t h = m.register_row(Kind::Object);
        m.set_i(h, Field::is_damageable, damageable ? 1 : 0);
        m.set_f(h, Field::_life_time, 1.0e30);  // objects.LIFETIME_UNSET
        return h;
    }
    int64_t node(NodeKind kind = kBody, int64_t on_ship = -1) {
        const int64_t h = m.register_row(Kind::AiNode);
        m.set_i(h, Field::ain_kind, static_cast<int64_t>(kind));
        if (on_ship != -1) m.set_ref(h, Field::ain_ship, on_ship);
        return h;
    }
    // A PlainAI leaf (Task 6: walked by the core).
    int64_t plain(int64_t on_ship = -1) {
        const int64_t h = node(NodeKind::Plain, on_ship);
        m.set_i(h, Field::ain_isa, 1 << 0);
        m.set_i(h, Field::ain_interruptable, 1);
        return h;
    }
    // A PreprocessingAI with a preprocessor bound (an instance at a made-up
    // address, method id 0) over `contained` (-1: none). `kind` Builder
    // makes a BuilderAI.
    int64_t pre(int64_t contained = -1, NodeKind kind = NodeKind::Preprocessing) {
        const int64_t h = node(kind);
        m.set_i(h, Field::ain_isa,
                (1 << 5) | (kind == NodeKind::Builder ? (1 << 6) : 0));
        m.set_i(h, Field::ain_interruptable, 1);
        m.set_i(h, Field::ain_pre_inst_set, 1);
        m.set_i(h, Field::ain_pre_inst_addr, 0x1000 + (h & 0xffff));
        m.set_i(h, Field::ain_pre_method_truth, 1);
        m.set_i(h, Field::ain_pre_method_id, 0);
        if (contained != -1) m.set_ref(h, Field::ain_contained, contained);
        return h;
    }
    // A bare PreprocessingAI (no preprocessor) over `contained`.
    int64_t bare(int64_t contained) {
        const int64_t h = pre(contained);
        m.set_i(h, Field::ain_pre_inst_set, 0);
        m.set_i(h, Field::ain_pre_inst_addr, 0);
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
    const int64_t n = node(kBody, s);
    EXPECT_EQ(walk(n), kUsDone);
    // P21: the root end's transitional RootList ops are the only ones.
    EXPECT_TRUE(b.ops(0, Op::RootList).empty());
    EXPECT_FALSE(ran(n));
}

TEST_F(AiWalk, LifeTimeBelowTheThresholdIsDying) {
    const int64_t s = ship();
    m.set_f(s, Field::_life_time, 5.0);
    const int64_t n = node(kBody, s);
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
    const int64_t n = node(kBody, s);
    EXPECT_EQ(walk(n), kUsActive);
    EXPECT_TRUE(ran(n));
}

TEST_F(AiWalk, DeadShipIsOutOfAction) {
    const int64_t s = ship();
    m.set_i(s, Field::_dead, 1);
    EXPECT_EQ(walk(node(kBody, s)), kUsDone);
}

TEST_F(AiWalk, AnUnrepresentableShipReadsAliveAndIsCounted) {
    // P8: `_ship` -2 (no Object row) is alive, empties the slot, counted.
    const int64_t n = node(kBody);
    m.set_ref(n, Field::ain_ship, kRefUnrepresentable);
    const uint64_t before = counts().death_checks;
    EXPECT_EQ(walk(n), kUsActive);
    EXPECT_TRUE(ran(n));
    EXPECT_EQ(counts().death_checks - before, 1u);
}

TEST_F(AiWalk, OneDeathCheckPerShipPerRoot) {
    const int64_t s = ship();
    const int64_t parent = node(NodeKind::PriorityList, s);
    const int64_t child = node(kBody, s);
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
    const int64_t child = node(kBody);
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
    const int64_t child = node(kBody);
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
    const int64_t leaf = node(kBody);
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
    const int64_t a = node(kBody);
    const int64_t c = node(kBody);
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
    const int64_t child = node(kBody, s);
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
    const int64_t leaf = node(kBody);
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
    const int64_t leaf = node(kBody);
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
        for (int i = 0; i < 300; ++i) made = node(kBody);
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
    const int64_t outer = node(kBody);
    const int64_t inner = node(kBody);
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
    const int64_t outer = node(kBody);
    const int64_t inner = node(kBody);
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
    const int64_t x = node(kBody);
    const int64_t y = node(kBody);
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
    const int64_t root = node(kBody);
    walk(root);
    EXPECT_EQ(reached_all_len(), 1u);
    EXPECT_EQ(walk(-1), kUsDone);
    EXPECT_EQ(reached_all_len(), 0u);  // a root walk of None still resets
}

TEST_F(AiWalk, ReleaseWalkStateRefusesInsideAWalkAndReportsDrops) {
    const int64_t root = node(kBody);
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
    // A bare PreprocessingAI over a due leaf whose step fails: the core
    // unwinds at that statement and the depth comes back. On the way out
    // the call argument held for the leaf's walk (pinned at the step's
    // entry) is released first (CPython clears the value stack before the
    // locals), then the visit's locals record; the walk state keeps its pins
    // until the next root start.
    const int64_t leaf = plain();
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    const int64_t root = bare(leaf);
    b.step[leaf] = [] { return -1; };
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, root, 0.0, &st), -1);
    EXPECT_EQ(depth(), 0);
    ASSERT_EQ(b.ops(), (std::vector<Op>{Op::PlainStep, Op::Unpin, Op::Unpin}));
    EXPECT_EQ(b.log[1].hs, std::vector<int64_t>{leaf});
    EXPECT_EQ(b.log[1].arg, 0);
    EXPECT_TRUE(b.log[2].hs.empty());
    EXPECT_EQ(b.log[2].arg, 1);
    EXPECT_TRUE(b.visits.empty());
    EXPECT_EQ(sorted(b.pinned), sorted({root, leaf, leaf}));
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

// ── Task 6: the leaf kinds in the core (plan P7, P11) ─────────────────────

TEST_F(AiWalk, NothingDueLeafTreeMakesNoBridgeCall) {
    // Preprocessing over Plain, both rescheduled 1.0 ahead by the first
    // walk (whose GotFocus flush sets both latches): at 0.5 nothing is due,
    // so the walk makes no op but P21's RootList (and the root start's
    // release of the pins those took the walk before).
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    walk(root, 0.0);
    ASSERT_EQ(b.count(Op::PreprocessStep), 1u);
    ASSERT_EQ(b.count(Op::PlainStep), 1u);
    const size_t start = b.log.size();
    const size_t caps = b.captures.size();
    const Counts c0 = counts();
    EXPECT_EQ(walk(root, 0.5), kUsActive);
    EXPECT_EQ(b.walk_ops(start), std::vector<Op>{});
    for (size_t i = 0; i < static_cast<size_t>(Op::kCount); ++i) {
        const Op op = static_cast<Op>(i);
        if (op == Op::RootList || op == Op::Unpin) continue;
        EXPECT_EQ(counts().ops[i], c0.ops[i]) << op_name(op);
    }
    // The not-due arms noted both due times.
    min_due_reset();
    walk(root, 0.5);
    EXPECT_EQ(min_due(), 1.0);
    EXPECT_EQ(b.captures.size(), caps) << "a visit was captured in a walk with no leaf op";
}

TEST_F(AiWalk, DueLeafIsExactlyOneBridgeCall) {
    const int64_t leaf = plain();
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    m.set_i(leaf, Field::ain_is_active_in_tree, 1);
    b.focused[leaf] = {leaf};
    b.active[leaf] = {leaf};
    EXPECT_EQ(walk(leaf, 2.0), kUsActive);
    EXPECT_EQ(b.ops(0, Op::RootList), std::vector<Op>{Op::PlainStep});
    EXPECT_EQ(m.get_f(leaf, Field::ain_next_update_time), 3.0);
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 1);
    EXPECT_EQ(b.focused[leaf], std::vector<int64_t>{leaf});
}

TEST_F(AiWalk, NotDuePlainNotesItsDueTimeAndReturnsItsStatus) {
    const int64_t leaf = plain();
    m.set_f(leaf, Field::ain_next_update_time, 4.0);
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    min_due_reset();
    EXPECT_EQ(walk(leaf, 1.0), kUsActive);
    EXPECT_EQ(min_due(), 4.0);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
    // A status other than active: returned at the first statement, no
    // focus taken, nothing noted.
    m.set_i(leaf, Field::ain_status, kUsDormant);
    m.set_i(leaf, Field::ain_has_focus, 0);
    min_due_reset();
    EXPECT_EQ(walk(leaf, 9.0), kUsDormant);
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 0);
    EXPECT_TRUE(min_due() > 1.0e300);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
}

TEST_F(AiWalk, QueueGotFocusOnlyWhileTheLatchIsClear) {
    const int64_t leaf = plain();
    m.set_f(leaf, Field::ain_next_update_time, 100.0);
    walk(leaf);
    EXPECT_EQ(b.count(Op::QueueGotFocus), 1u);
    EXPECT_EQ(m.get_i(leaf, Field::ain_got_focus_called), 1);  // the flush set it
    const size_t start = b.log.size();
    walk(leaf);
    EXPECT_EQ(b.count(Op::QueueGotFocus, start), 0u);
}

TEST_F(AiWalk, SelectTargetAskedUntilLatched) {
    const int64_t root = pre();
    m.set_i(root, Field::ain_pre_inst_damage_event, 1);
    b.latch_on_call[root] = 2;
    std::vector<size_t> asked;
    for (int i = 0; i < 4; ++i) {
        const size_t start = b.log.size();
        walk(root, static_cast<double>(i));
        asked.push_back(b.count(Op::SelectTargetInit, start));
    }
    EXPECT_EQ(asked, (std::vector<size_t>{1, 1, 0, 0}));
    // Flag 0 never asks; flag 2 (ask Python) asks every visit, never latching.
    const int64_t none = pre();
    const int64_t ask = pre();
    m.set_i(ask, Field::ain_pre_inst_damage_event, 2);
    const size_t start = b.log.size();
    walk(none, 0.0);
    walk(ask, 0.0);
    walk(ask, 5.0);
    EXPECT_EQ(b.count(Op::SelectTargetInit, start), 2u);
    for (size_t i = start; i < b.log.size(); ++i)
        if (b.log[i].op == Op::SelectTargetInit) EXPECT_EQ(b.log[i].h, ask);
}

TEST_F(AiWalk, ArityHitMakesNoCall) {
    const int64_t root = pre();
    m.set_i(root, Field::ain_arity_set, 1);
    m.set_i(root, Field::ain_arity_inst_addr, m.get_i(root, Field::ain_pre_inst_addr));
    m.set_i(root, Field::ain_arity_method_id, 0);
    m.set_i(root, Field::ain_arity, 2);
    walk(root);
    EXPECT_EQ(b.count(Op::ArityProbe), 0u);
    // The step is handed the row's arity.
    ASSERT_EQ(b.count(Op::PreprocessStep), 1u);
    for (const Rec& r : b.log)
        if (r.op == Op::PreprocessStep) EXPECT_EQ(r.arg, 2);
}

TEST_F(AiWalk, ArityMissProbesOnce) {
    // A stale entry (another instance's): one probe, then hits.
    const int64_t root = pre();
    m.set_i(root, Field::ain_arity_set, 1);
    m.set_i(root, Field::ain_arity_inst_addr, 0x7);
    m.set_i(root, Field::ain_arity, 2);
    b.probed_arity = 0;
    walk(root, 0.0);
    walk(root, 5.0);
    EXPECT_EQ(b.count(Op::ArityProbe), 1u);
    for (const Rec& r : b.log)
        if (r.op == Op::PreprocessStep) EXPECT_EQ(r.arg, 0);
    // Another method (id 1 against the entry's 0) misses too.
    m.set_i(root, Field::ain_pre_method_id, 1);
    walk(root, 10.0);
    EXPECT_EQ(b.count(Op::ArityProbe), 2u);
    // A method the row cannot name (id -1, not an exact str): the core cannot
    // decide, so the bridge is asked on every visit.
    m.set_i(root, Field::ain_pre_method_id, -1);
    walk(root, 15.0);
    walk(root, 20.0);
    EXPECT_EQ(b.count(Op::ArityProbe), 4u);
}

TEST_F(AiWalk, NonInterruptableActiveChildBypassesThePreprocessor) {
    const int64_t leaf = plain();
    m.set_i(leaf, Field::ain_interruptable, 0);
    const int64_t root = pre(leaf);
    m.set_i(root, Field::ain_status, kUsDormant);
    min_due_reset();
    EXPECT_EQ(walk(root, 0.0), kUsActive);
    EXPECT_EQ(b.count(Op::PreprocessStep), 0u);
    EXPECT_EQ(b.count(Op::PlainStep), 1u);
    EXPECT_EQ(min_due(), 1.0);  // the leaf's fresh due time, not the root's
    // An interruptable one does not bypass.
    m.set_i(leaf, Field::ain_interruptable, 1);
    walk(root, 2.0);
    EXPECT_EQ(b.count(Op::PreprocessStep), 1u);
    // Nor does a contained node that is not active.
    m.set_i(leaf, Field::ain_interruptable, 0);
    m.set_i(leaf, Field::ain_status, kUsDormant);
    walk(root, 4.0);
    EXPECT_EQ(b.count(Op::PreprocessStep), 2u);
}

TEST_F(AiWalk, SkipActiveRetainsTheSubtreesFocus) {
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    walk(root, 0.0);
    EXPECT_EQ(b.focused[root], (std::vector<int64_t>{root, leaf}));
    b.ps[root] = kPsSkipActive;
    const size_t start = b.log.size();
    EXPECT_EQ(walk(root, 1.0), kUsActive);
    EXPECT_EQ(b.count(Op::PlainStep, start), 0u);      // the child did not run
    EXPECT_EQ(b.count(Op::LostFocus, start), 0u);      // ... nor lose focus
    EXPECT_EQ(b.focused[root], (std::vector<int64_t>{root, leaf}));
    EXPECT_EQ(b.active[root], std::vector<int64_t>{root});  // activation: reached only
    // The not-due arm reproduces it from the stored status.
    const size_t again = b.log.size();
    walk(root, 1.5);
    EXPECT_EQ(b.count(Op::PreprocessStep, again), 0u);
    EXPECT_EQ(b.focused[root], (std::vector<int64_t>{root, leaf}));
}

TEST_F(AiWalk, SkipDormantAndDoneEndTheVisit) {
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    b.ps[root] = kPsSkipDormant;
    EXPECT_EQ(walk(root, 0.0), kUsDormant);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
    EXPECT_EQ(b.focused[root], std::vector<int64_t>{root});
    EXPECT_EQ(walk(root, 0.5), kUsDormant);  // not due: the stored status
    b.ps[root] = kPsInvalid;
    EXPECT_EQ(walk(root, 1.0), kUsDone);
    EXPECT_EQ(walk(root, 1.5), kUsDone);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
}

TEST_F(AiWalk, TheContainedNodesDoneFoldsIntoTheWrapper) {
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    b.plain_status[leaf] = kUsDone;
    EXPECT_EQ(walk(root, 0.0), kUsDone);
    EXPECT_EQ(m.get_i(root, Field::ain_status), kUsDone);
}

TEST_F(AiWalk, BuilderActivatesOnceThenRunsAsPreprocessing) {
    const int64_t root = pre(-1, NodeKind::Builder);
    walk(root, 0.0);
    std::vector<Op> leaf_ops;
    for (Op op : b.ops(0, Op::RootList))
        if (op == Op::ActivateBuilder || op == Op::PreprocessStep) leaf_ops.push_back(op);
    EXPECT_EQ(leaf_ops, (std::vector<Op>{Op::ActivateBuilder, Op::PreprocessStep}));
    const size_t start = b.log.size();
    walk(root, 5.0);
    EXPECT_EQ(b.count(Op::ActivateBuilder, start), 0u);
    EXPECT_EQ(b.count(Op::PreprocessStep, start), 1u);
    EXPECT_GT(counts().kind_runs[static_cast<size_t>(NodeKind::Builder)], 0u);
}

TEST_F(AiWalk, AFailedBuilderIsDone) {
    const int64_t root = pre(-1, NodeKind::Builder);
    b.builder_fails = true;
    EXPECT_EQ(walk(root, 0.0), kUsDone);
    EXPECT_EQ(b.count(Op::PreprocessStep), 0u);
    const size_t start = b.log.size();
    EXPECT_EQ(walk(root, 1.0), kUsDone);
    EXPECT_EQ(b.count(Op::ActivateBuilder, start), 0u);
}

TEST_F(AiWalk, ABarePreprocessorWalksItsChild) {
    const int64_t leaf = plain();
    const int64_t root = bare(leaf);
    m.set_i(root, Field::ain_status, kUsDormant);
    EXPECT_EQ(walk(root, 0.0), kUsDormant);  // `return ai._status`, unchanged
    EXPECT_EQ(b.count(Op::PlainStep), 1u);
    EXPECT_EQ(b.focused[root], std::vector<int64_t>{leaf});  // the bare node takes none
}

TEST_F(AiWalk, ARowlessContainedRaisesThroughTheBridge) {
    // P7: a contained object with no AiNode row (-2) raises where the walk
    // reaches it: the bare path's walk, and the bypass test.
    for (bool is_bare : {true, false}) {
        const int64_t root = is_bare ? bare(-1) : pre(-1);
        m.set_ref(root, Field::ain_contained, kRefUnrepresentable);
        const size_t start = b.log.size();
        int64_t st = 0;
        EXPECT_EQ(tick(m, b, root, 0.0, &st), -1);
        EXPECT_EQ(depth(), 0);
        ASSERT_EQ(b.count(Op::BadRef, start), 1u);
        EXPECT_EQ(b.count(Op::PreprocessStep, start), 0u);
        for (size_t i = start; i < b.log.size(); ++i)
            if (b.log[i].op == Op::BadRef) {
                EXPECT_EQ(b.log[i].h, root);
                EXPECT_EQ(b.log[i].arg, static_cast<int64_t>(Field::ain_contained));
            }
    }
}

TEST_F(AiWalk, VisitLocalsAreCapturedAtTheFirstOpAndReleasedAtTheExit) {
    // A bare wrapper over a due leaf: the leaf's step is the first op while
    // the wrapper's frame is live, so its locals are captured there and
    // released (one record) when the wrapper returns.
    const int64_t leaf = plain();
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    const int64_t mid = bare(leaf);
    const int64_t root = bare(mid);
    walk(root, 0.0);
    EXPECT_EQ(b.captures, (std::vector<int64_t>{root, mid}));
    EXPECT_TRUE(b.visits.empty());
    size_t released = 0;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin) released += static_cast<size_t>(r.arg);
    EXPECT_EQ(released, 2u);
}

TEST_F(AiWalk, AMalformedSubtreeIsRetainedThroughTheBridge) {
    // SKIP_ACTIVE over a list the row cannot follow (shape not ok): the
    // whole retain is the bridge's, and the core pushes nothing itself.
    const int64_t list = node(NodeKind::PriorityList);
    m.set_i(list, Field::ain_isa, 1 << 1);
    m.set_i(list, Field::ain_interruptable, 1);  // no bypass
    m.set_i(list, Field::ain_has_focus, 1);
    const int64_t root = pre(list);
    b.ps[root] = kPsSkipActive;
    walk(root, 0.0);
    EXPECT_EQ(b.count(Op::RetainSubtreeFocus), 1u);
    EXPECT_EQ(b.focused[root], std::vector<int64_t>{root});
    // Well formed: the core follows the rows, in the oracle's stack order.
    const int64_t x = plain(), y = plain();
    m.set_i(x, Field::ain_has_focus, 1);
    m.set_i(y, Field::ain_has_focus, 1);
    m.set_ids(list, Field::ain_ais, {x, y});
    m.set_i(list, Field::ain_ais_shape_ok, 1);
    walk(root, 2.0);
    EXPECT_EQ(b.count(Op::RetainSubtreeFocus), 1u);
    EXPECT_EQ(b.focused[root], (std::vector<int64_t>{root, list, y, x}));
}

TEST_F(AiWalk, AContainedCycleFailsAtTheDepthLimit) {
    const int64_t root = bare(-1);
    m.set_ref(root, Field::ain_contained, root);
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, root, 0.0, &st), -1);
    EXPECT_STREQ(error(), kDepthError);
    EXPECT_EQ(depth(), 0);
}

}  // namespace
