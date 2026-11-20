// The AI walk's core (native App layer Stage 5c Tasks 5-7; ai_walk.h) on
// hand-built mirror rows, with a FakeBridge recording every op in order.
// Task 6: the leaf kinds (Plain, Preprocessing, Builder) run in the core;
// Task 7: the containers (PriorityList, Sequence, Random, Conditional) too.
// The fake's ops stand for aitree.cc's bodies (a due step writes the row as
// the host's does). `kBody` (a NotStock node, served by the `foreign` op) is
// the stand-in kind for a node given a body (tick a child, build a node); by
// default it answers kUsActive. The fake pins at every op's entry, as the
// host's bridge does (P3), captures every live PreprocessingAI visit's
// locals there (THE VISIT LOCALS), and pins when a nested walk returns to a
// body (the host pins there too). Child lists (R7): the fake keeps every
// list object by its id (`lists`), so a test can edit one in place or
// rebind a node to another, and `child_entry` reads the list it is given.
// The Python side is tests/unit/test_ai_walk_vectors.py (the walk held to
// the vectors the frozen oracle agreed with; the oracle is retired).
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

// The stand-in for a node whose body a test writes: a NotStock node, run by
// the `foreign` op (Task 7: every stock kind is the core's).
constexpr NodeKind kBody = NodeKind::NotStock;

struct Rec {
    Op op;
    int64_t h = -1;
    // StoreRootKeep: which; hook: activated; PreprocessStep: the arity;
    // Unpin: the visit records released (0 / 1); BadRef: the Field;
    // ChildEntry: the list's version (Stage 7c Task 3); FocusHook: which.
    int64_t arg = 0;
    std::vector<int64_t> hs{};       // Unpin: the handles; StoreRootKeep: the keep
    std::vector<int64_t> lists{};    // Unpin: the list versions released
    int64_t index = 0;               // ChildEntry: the index; FocusHook: the capture
    std::vector<int64_t> caps{};     // Unpin: the captures released (Stage 9+10 B2)
    std::vector<PinRef> items{};     // Unpin: every item, in order
};

// A focus capture the fake holds (Stage 9+10 Task B2): its node, and the
// node's focus instance address when it was taken.
struct Capture {
    int64_t node;
    int64_t addr;
};

struct FakeBridge : Bridge {
    Mirror& m;
    std::vector<Rec> log;
    std::vector<int64_t> pinned;       // a multiset: the nodes pinned now
    std::vector<int64_t> pinned_lists; // a multiset: the list versions pinned now
    std::vector<int64_t> pin_calls;    // every handle ever pinned, in order
    std::vector<int64_t> visits;       // captured visit records (their nodes)
    std::vector<int64_t> captures;     // every visit ever captured, in order
    bool bd = false, obs = false;
    // A node's body, run by foreign (default: answers kUsActive).
    std::map<int64_t, std::function<int(int64_t*)>> body;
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
    // Task 7. A child list's content by version (R7; Stage 7c Task 3: the
    // version is the row's `ain_ais_version`): what child_entry reads --
    // for a version the row has left, what the host's STASH holds.
    std::map<int64_t, std::vector<int64_t>> lists;
    // An EvalFunc's answer per ConditionalAI (default kUsActive), and a hook
    // run inside the op (a script editing the tree mid-walk).
    std::map<int64_t, int64_t> eval_answer;
    std::map<int64_t, std::function<int()>> on_eval;
    std::vector<std::vector<int64_t>> evaluated;  // eval_conditional's args
    // random_draw's pick per RandomAI (default: the first child).
    std::map<int64_t, int64_t> draw;
    // Stage 9+10 Task B1. Rows whose verdicts read stale (verdict_current
    // false) until refresh_verdict runs `on_refresh` on them; the condition
    // hook's body; `_active` as each condition_hook op saw it; every
    // verdict_current question (row, Verdict).
    std::vector<int64_t> stale;
    // Rows whose own instance dict overrides the hook (B1 review M-1), and
    // conditions whose ConditionScript super() target is not TGCondition's
    // own (B1 review I-1).
    std::vector<int64_t> overridden, broken_super;
    std::function<int(int64_t)> on_refresh;
    std::function<int(int64_t, bool)> on_cond_hook;
    std::vector<int64_t> active_at_hook;
    std::vector<std::pair<int64_t, int64_t>> verdicts_asked;
    // Stage 9+10 Task B2. The live captures by token; captures whose
    // instance has gained a hook (capture_has_no_hook false); whether a
    // release may be quiet; the captures released quietly; what the Queue
    // op answers per node (default: a fresh capture unless pending); a hook
    // run inside focus_hook.
    std::map<int64_t, Capture> held_caps;
    int64_t next_capture = 1;
    std::vector<int64_t> hooked, released_quiet, loud;  // loud: never quiet
    bool quiet = true;
    std::map<int64_t, int64_t> queue_answer;
    std::function<int(int64_t, FocusHook, int64_t)> on_focus;
    // Stage 9+10 Task B4: what `tree_nodes` answers per root (absent: the
    // op answers 1, "GetAllAIsInTree is not callable").
    std::map<int64_t, std::vector<int64_t>> tree_answer;
    explicit FakeBridge(Mirror& mm) : m(mm) {}

    void pin_step() {
        std::vector<PinRef> v;
        unpinned(&v);
        for (const PinRef& p : v) {
            if (p.version != 0) {
                pinned_lists.push_back(p.version);
                continue;
            }
            pinned.push_back(p.h);
            pin_calls.push_back(p.h);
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
    int foreign(int64_t node, double, int64_t* status) override {
        pin_step();
        log.push_back({Op::Foreign, node});
        auto it = body.find(node);
        if (it != body.end()) return it->second(status);
        *status = kUsActive;
        return 0;
    }
    int timed(int64_t node, NodeKind, double, int64_t* status) override {
        pin_step();
        log.push_back({Op::Timed, node});
        *status = kUsActive;
        return 0;
    }
    int activation_hook(int64_t node, bool activated) override {
        pin_step();
        log.push_back({Op::ActivationHook, node, activated ? 1 : 0});
        return on_hook ? on_hook(node, activated) : 0;
    }
    // The keep the host would build: the row's members, the root left out
    // (P20).
    int store_root_keep(int64_t root, RootList which) override {
        pin_step();
        Rec r{Op::StoreRootKeep, root, static_cast<int64_t>(which)};
        const AiNodeRow* row = m.ai_node(root);
        for (int64_t h : which == RootList::Focused ? row->ain_focused : row->ain_active)
            if (h != root) r.hs.push_back(h);
        log.push_back(r);
        return 0;
    }
    int observe_root(int64_t node) override {
        pin_step();
        log.push_back({Op::ObserveRoot, node});
        return 0;
    }
    int unpin(std::span<const PinRef> items, int64_t visit) override {
        pin_step();  // every op's pin step first, as the host's (Task 7 review o4)
        Rec r{Op::Unpin, -1, visit != -1 ? 1 : 0};
        if (visit != -1) {
            EXPECT_FALSE(visits.empty()) << "released a visit that was not captured";
            if (!visits.empty()) {
                EXPECT_EQ(visits.back(), visit) << "released another visit's record";
                visits.pop_back();
            }
        }
        for (const PinRef& p : items) {
            r.items.push_back(p);
            if (p.capture) {
                r.caps.push_back(p.h);
                EXPECT_EQ(held_caps.erase(p.h), 1u) << "released a capture not held: " << p.h;
                continue;
            }
            auto& from = p.version != 0 ? pinned_lists : pinned;
            const int64_t key = p.version != 0 ? p.version : p.h;
            (p.version != 0 ? r.lists : r.hs).push_back(key);
            auto it = std::find(from.begin(), from.end(), key);
            EXPECT_NE(it, from.end()) << "unpinned an item that was not pinned: " << key;
            if (it != from.end()) from.erase(it);
        }
        log.push_back(r);
        return 0;
    }
    // ── Task 6: the leaf ops ──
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
    int retain_subtree_focus(int64_t node, std::vector<int64_t>*) override {
        pin_step();
        log.push_back({Op::RetainSubtreeFocus, node});
        return 0;
    }
    int bad_ref(int64_t node, Field field) override {
        pin_step();
        log.push_back({Op::BadRef, node, static_cast<int64_t>(field)});
        return -1;
    }
    // ── Task 7: the containers' ops ──
    int eval_conditional(int64_t node, std::span<const int64_t> statuses,
                         int64_t* pre_fold) override {
        pin_step();
        log.push_back({Op::EvalConditional, node});
        evaluated.emplace_back(statuses.begin(), statuses.end());
        auto hook = on_eval.find(node);
        if (hook != on_eval.end() && hook->second() < 0) return -1;
        auto it = eval_answer.find(node);
        *pre_fold = it != eval_answer.end() ? it->second : kUsActive;
        // The miss body's memo write (memoisable; every key is ints).
        m.set_i(node, Field::ain_memo_fn_addr, m.get_i(node, Field::ain_eval_fn_addr));
        m.set_ids(node, Field::ain_memo_key,
                  std::vector<int64_t>(statuses.begin(), statuses.end()));
        m.set_i(node, Field::ain_memo_status, *pre_fold);
        m.set_i(node, Field::ain_memo_set, 1);
        return 0;
    }
    int random_draw(int64_t node, int64_t* child) override {
        pin_step();
        log.push_back({Op::RandomDraw, node});
        auto it = draw.find(node);
        *child = it != draw.end() ? it->second : m.ai_node(node)->ain_ais.front();
        m.set_i(*child, Field::ain_status, kUsActive);
        m.set_ref(node, Field::ain_current_child, *child);
        return 0;
    }
    int child_entry(int64_t node, int64_t version, int64_t index, int64_t* child,
                    bool* end) override {
        pin_step();
        Rec r{Op::ChildEntry, node, version};
        r.index = index;
        log.push_back(r);
        const std::vector<int64_t>& l = lists[version];
        if (index < 0 || static_cast<size_t>(index) >= l.size()) {
            if (end == nullptr) return -1;  // the subscript's IndexError
            *end = true;
            return 0;
        }
        if (end != nullptr) *end = false;
        *child = l[static_cast<size_t>(index)];
        return 0;
    }
    // ── Task 8: the roster's ops (the host's roster makes them; never the
    // core) ──
    int get_ai(int64_t ship, int64_t* root) override {
        pin_step();
        log.push_back({Op::GetAI, ship});
        *root = -1;
        return 0;
    }
    int root_done(int64_t ship, int64_t) override {
        pin_step();
        log.push_back({Op::RootDone, ship});
        return 0;
    }
    // ── Stage 9+10 Task B1: the activation edges' ops ──
    int condition_activate(int64_t cond, bool on) override {
        pin_step();
        log.push_back({Op::ConditionActivate, cond, on ? 1 : 0});
        return 0;
    }
    int condition_hook(int64_t cond, bool on) override {
        pin_step();
        log.push_back({Op::ConditionHook, cond, on ? 1 : 0});
        active_at_hook.push_back(m.get_i(cond, Field::cond_active));
        return on_cond_hook ? on_cond_hook(cond, on) : 0;
    }
    VerdictState verdict_state(int64_t h, Verdict v, bool) override {
        if (v == Verdict::CondSuper)  // not cached: asked of every body 1
            return std::find(broken_super.begin(), broken_super.end(), h) ==
                           broken_super.end()
                       ? VerdictState::Current
                       : VerdictState::Stale;
        verdicts_asked.push_back({h, static_cast<int64_t>(v)});
        if (std::find(overridden.begin(), overridden.end(), h) != overridden.end())
            return VerdictState::Override;
        return std::find(stale.begin(), stale.end(), h) == stale.end()
                   ? VerdictState::Current
                   : VerdictState::Stale;
    }
    // TGCondition's body run by Python's super() (B1 review I-1).
    int condition_super(int64_t cond, bool on) override {
        pin_step();
        log.push_back({Op::ConditionSuper, cond, on ? 1 : 0});
        m.set_i(cond, Field::cond_active, on ? 1 : 0);
        return 0;
    }
    int refresh_verdict(int64_t h) override {
        pin_step();
        log.push_back({Op::RefreshVerdict, h});
        stale.erase(std::remove(stale.begin(), stale.end(), h), stale.end());
        return on_refresh ? on_refresh(h) : 0;
    }
    // ── Stage 9+10 Task B2: the focus edges ──
    int64_t take_capture(int64_t node) {
        const int64_t t = next_capture++;
        const AiNodeRow* r = m.ai_node(node);
        const int64_t addr = r == nullptr ? 0
                             : r->ain_script_inst_set != 0 ? r->ain_script_inst_addr
                                                          : r->ain_pre_inst_addr;
        held_caps[t] = {node, addr};
        return t;
    }
    int focus_hook(int64_t node, FocusHook which, int64_t keep, int64_t* captured) override {
        pin_step();
        Rec r{Op::FocusHook, node, static_cast<int64_t>(which)};
        r.index = keep;
        log.push_back(r);
        if (which == FocusHook::Got)
            EXPECT_EQ(held_caps.count(keep), 1u) << "GotFocus on a capture not held";
        if (which == FocusHook::Queue) {
            auto it = queue_answer.find(node);
            *captured = it != queue_answer.end() ? it->second
                        : pending_has(node)       ? -1
                                                  : take_capture(node);
            if (*captured >= 0 && it != queue_answer.end()) held_caps[*captured] = {node, 0};
        }
        return on_focus ? on_focus(node, which, keep) : 0;
    }
    int64_t focus_capture(int64_t node) override { return take_capture(node); }
    bool capture_has_no_hook(int64_t keep, bool) override {
        EXPECT_EQ(held_caps.count(keep), 1u) << "asked of a capture not held";
        return std::find(hooked.begin(), hooked.end(), keep) == hooked.end();
    }
    bool release_capture_quiet(int64_t keep) override {
        if (!quiet || std::find(loud.begin(), loud.end(), keep) != loud.end()) return false;
        EXPECT_EQ(held_caps.erase(keep), 1u) << "released a capture not held: " << keep;
        released_quiet.push_back(keep);
        return true;
    }
    // ── Stage 9+10 Task B4: the tree detach ──
    int tree_nodes(int64_t root, std::vector<int64_t>* nodes) override {
        pin_step();
        log.push_back({Op::TreeNodes, root});
        auto it = tree_answer.find(root);
        if (it == tree_answer.end()) return 1;
        *nodes = it->second;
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
    // The ops from `from`, less the StoreRootKeeps (R10: a list's first
    // store, or a change) and the Unpins the walk's root start makes (the
    // release of the walk-state pins the previous walk's ops took).
    std::vector<Op> walk_ops(size_t from) const {
        std::vector<Op> out;
        bool started = false;
        for (size_t i = from; i < log.size(); ++i) {
            if (log[i].op == Op::StoreRootKeep) continue;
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
        b.pinned_lists.clear();
        b.pin_calls.clear();
        b.visits.clear();
        b.held_caps.clear();
    }
    void TearDown() override {
        b.body.clear();
        b.step.clear();
        b.on_eval.clear();
        b.on_focus = nullptr;
        b.quiet = true;
        b.hooked.clear();
        b.loud.clear();
        b.queue_answer.clear();
        b.tree_answer.clear();
        b.on_hook = nullptr;
        b.on_refresh = nullptr;
        b.on_cond_hook = nullptr;
        b.stale.clear();
        b.overridden.clear();
        b.broken_super.clear();
        EXPECT_GE(release_walk_state(b), 0);
        EXPECT_TRUE(b.pinned.empty()) << "pins left after the walk state was released";
        EXPECT_TRUE(b.pinned_lists.empty()) << "list pins left after every frame returned";
        EXPECT_TRUE(b.visits.empty()) << "visit locals left after every frame returned";
        EXPECT_TRUE(b.held_caps.empty()) << "focus captures left after the walk state went";
        EXPECT_EQ(pending_len(), 0u);
        b.held_caps.clear();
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
        if (kind != NodeKind::NotStock)
            m.set_i(h, Field::ain_isa, int64_t{1} << (static_cast<int64_t>(kind) - 1));
        m.set_i(h, Field::ain_interruptable, 1);
        if (on_ship != -1) m.set_ref(h, Field::ain_ship, on_ship);
        return h;
    }
    // A PlainAI leaf (Task 6: walked by the core).
    int64_t plain(int64_t on_ship = -1) { return node(NodeKind::Plain, on_ship); }
    // A settled PlainAI leaf: its GotFocus latch set and not due before `due`.
    int64_t idle(double due = 100.0) {
        const int64_t h = plain();
        m.set_i(h, Field::ain_got_focus_called, 1);
        m.set_f(h, Field::ain_next_update_time, due);
        return h;
    }
    // Stage 9+10 Task B2: a PlainAI's `_script_instance` set (an instance at
    // a made-up address; its focus flags NONE unless a test sets them).
    void with_script(int64_t h, int64_t addr = 0) {
        m.set_i(h, Field::ain_script_inst_set, 1);
        m.set_i(h, Field::ain_script_inst_addr, addr != 0 ? addr : 0x3000 + (h & 0xffff));
    }
    // A PreprocessingAI with a preprocessor bound (an instance at a made-up
    // address, method id 0) over `contained` (-1: none). `kind` Builder
    // makes a BuilderAI.
    int64_t pre(int64_t contained = -1, NodeKind kind = NodeKind::Preprocessing) {
        const int64_t h = node(kind);
        m.set_i(h, Field::ain_isa,
                (1 << 5) | (kind == NodeKind::Builder ? (1 << 6) : 0));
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
    // A PriorityList's priorities 0, 1, ... for `n` children, else none.
    std::vector<int64_t> prios_for(int64_t node, size_t n) {
        std::vector<int64_t> prios;
        if (m.get_i(node, Field::ain_kind) == static_cast<int64_t>(NodeKind::PriorityList))
            for (size_t i = 0; i < n; ++i) prios.push_back(static_cast<int64_t>(i));
        return prios;
    }
    // `node`'s `_ais` REBOUND to `children` (Stage 7c Task 3: an
    // assignment, a fresh version; aitree_set_children's row write).
    // Returns the new version; its content is what child_entry reads.
    int64_t bind_list(int64_t n, std::vector<int64_t> children) {
        m.set_ai_children(n, children, prios_for(n, children.size()), /*rebind=*/true);
        const int64_t v = m.get_i(n, Field::ain_ais_version);
        b.lists[v] = children;
        return v;
    }
    // An in-place append to `node`'s current list (AddAI: an EDIT, the
    // version kept).
    void append(int64_t n, int64_t child) {
        const int64_t v = m.get_i(n, Field::ain_ais_version);
        b.lists[v].push_back(child);
        const std::vector<int64_t> c = b.lists[v];
        m.set_ai_children(n, c, prios_for(n, c.size()), /*rebind=*/false);
    }
    int64_t plist(std::vector<int64_t> children) {
        const int64_t h = node(NodeKind::PriorityList);
        bind_list(h, children);
        return h;
    }
    // A SequenceAI over `children`, looping `loops` times (-1: forever).
    int64_t seq(std::vector<int64_t> children, int64_t loops = -1, bool skip_dormant = false) {
        const int64_t h = node(NodeKind::Sequence);
        bind_list(h, children);
        m.set_i(h, Field::ain_loops_remaining, loops);
        m.set_i(h, Field::ain_skip_dormant, skip_dormant ? 1 : 0);
        return h;
    }
    int64_t rnd(std::vector<int64_t> children) {
        const int64_t h = node(NodeKind::Random);
        bind_list(h, children);
        return h;
    }
    // A TGCondition row and its (int) status (Stage 7c Task 3: the row
    // owns it; P14's exact flag is gone).
    int64_t condition(int64_t status) {
        const int64_t h = m.register_row(Kind::Condition);
        m.set_i(h, Field::cond_status, status);
        return h;
    }
    // Stage 9+10 Task B1: a Condition row whose SetActive / SetInactive
    // are `hook`'s (0 TGCondition's, 1 ConditionScript's, 2 its own), with
    // a script instance (`inst`) whose Activate / Deactivate flags are
    // `on_flag` / `off_flag` (0 NONE, 1 CLASS, 2 ASK).
    int64_t cond_row(int64_t hook, int64_t on_flag = 0, int64_t off_flag = 0, bool inst = true) {
        const int64_t h = m.register_row(Kind::Condition);
        m.set_i(h, Field::cond_hook, hook);
        m.set_i(h, Field::cond_inst_set, inst ? 1 : 0);
        m.set_i(h, Field::cond_inst_addr, inst ? 0x2000 + (h & 0xffff) : 0);
        m.set_i(h, Field::cond_inst_activate, on_flag);
        m.set_i(h, Field::cond_inst_deactivate, off_flag);
        return h;
    }
    // A node (a NotStock body: its tick is the foreign op) whose class's
    // `_on_activated` / `_on_deactivated` are `hook`'s (0
    // ArtificialIntelligence's, 1 ConditionalAI's, 2 its own), with the
    // ConditionalAI isa bit (kind 5) unless `conditional` is false, over
    // `conds`.
    int64_t edged(int64_t hook, std::vector<int64_t> conds = {}, bool conditional = true) {
        const int64_t h = node(kBody);
        m.set_i(h, Field::ain_isa, conditional ? int64_t{1} << 4 : 0);
        m.set_i(h, Field::ain_hook, hook);
        m.set_ids(h, Field::ain_conditions, conds);
        return h;
    }
    // The ops of the log from `from` that B1 adds or keeps on an edge.
    std::vector<Rec> edge_ops(size_t from = 0) const {
        std::vector<Rec> out;
        for (size_t i = from; i < b.log.size(); ++i) {
            const Op op = b.log[i].op;
            if (op == Op::ActivationHook || op == Op::ConditionActivate ||
                op == Op::ConditionHook || op == Op::RefreshVerdict || op == Op::BadRef ||
                op == Op::ConditionSuper)
                out.push_back(b.log[i]);
        }
        return out;
    }
    // A ConditionalAI over `contained` gated by `conds`, its EvalFunc at
    // `fn` (0: none).
    int64_t gated(int64_t contained, std::vector<int64_t> conds, int64_t fn = 0x77) {
        const int64_t h = node(NodeKind::Conditional);
        m.set_ids(h, Field::ain_conditions, conds);
        if (fn != 0) {
            m.set_i(h, Field::ain_eval_fn_set, 1);
            m.set_i(h, Field::ain_eval_fn_addr, fn);
        }
        if (contained != -1) m.set_ref(h, Field::ain_contained, contained);
        return h;
    }
    // A memo entry on `gated` node `h`: its EvalFunc, the key, the answer.
    void memo(int64_t h, std::vector<int64_t> key, int64_t status) {
        m.set_i(h, Field::ain_memo_fn_addr, m.get_i(h, Field::ain_eval_fn_addr));
        m.set_ids(h, Field::ain_memo_key, key);
        m.set_i(h, Field::ain_memo_status, status);
        m.set_i(h, Field::ain_memo_set, 1);
    }
    int64_t walk(int64_t n, double gt = 0.0) {
        int64_t status = -99;
        EXPECT_EQ(tick(m, b, n, gt, &status), 0) << error();
        return status;
    }
    // `child` ticked from `parent`'s body (a nested, non-root walk).
    void ticks(int64_t parent, std::vector<int64_t> children) {
        b.body[parent] = [this, children](int64_t* status) {
            for (int64_t c : children) {
                int64_t s = 0;
                if (tick(m, b, c, 0.0, &s) < 0) return -1;
                b.pin_step();  // the host pins when a nested walk returns
            }
            *status = kUsActive;
            return 0;
        };
    }
    bool ran(int64_t n) const {
        for (const Rec& r : b.log)
            if ((r.op == Op::Foreign || r.op == Op::PlainStep || r.op == Op::PreprocessStep) &&
                r.h == n)
                return true;
        return false;
    }
    int64_t status(int64_t n) const { return m.get_i(n, Field::ain_status); }
    // A root's lists, as its row holds them (R10, Task 8).
    std::vector<int64_t> focused(int64_t root) const { return m.get_ids(root, Field::ain_focused); }
    std::vector<int64_t> active(int64_t root) const { return m.get_ids(root, Field::ain_active); }
    // `root_ai.<name> = list(...)` written straight into the row (a test's
    // previous walk).
    void set_focused(int64_t root, std::vector<int64_t> v) {
        m.set_ids(root, Field::ain_focused, v);
        m.set_i(root, Field::ain_focused_set, 1);
    }
    void set_active(int64_t root, std::vector<int64_t> v) {
        m.set_ids(root, Field::ain_active, v);
        m.set_i(root, Field::ain_active_set, 1);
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
    // R10: the root end's first stores of its (empty) lists are the only ops.
    EXPECT_TRUE(b.ops(0, Op::StoreRootKeep).empty());
    EXPECT_EQ(b.count(Op::StoreRootKeep), 2u);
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
    const int64_t parent = node(kBody, s);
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
    const int64_t parent = node(kBody);
    const int64_t child = node(kBody);
    ticks(parent, {child, child});
    walk(parent);
    EXPECT_EQ(b.count(Op::Foreign), 3u);  // the child ran twice
    EXPECT_EQ(active(parent), (std::vector<int64_t>{parent, child}));
}

TEST_F(AiWalk, NotStockGoesToForeign) {
    const int64_t n = node(NodeKind::NotStock);
    b.body[n] = [](int64_t* status) {
        *status = 7;
        return 0;
    };
    EXPECT_EQ(walk(n), 7);
    const std::vector<Op> ops = b.ops(0, Op::StoreRootKeep);
    ASSERT_EQ(ops, (std::vector<Op>{Op::Foreign, Op::ActivationHook}));
    EXPECT_EQ(b.log[0].op, Op::Foreign);
    EXPECT_EQ(b.log[0].h, n);
}

TEST_F(AiWalk, TheBreakdownSendsAStockKindToTimed) {
    const int64_t n = node(NodeKind::Plain);
    b.bd = true;
    walk(n);
    EXPECT_EQ(b.count(Op::Timed), 1u);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
    b.bd = false;
}

TEST_F(AiWalk, TheObserverIsCalledAtEachDispatchWhileSet) {
    const int64_t parent = node(kBody);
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
    const int64_t root = node(kBody);
    const int64_t leaf = idle();
    ticks(root, {leaf});
    walk(root);
    const size_t start = b.log.size();
    walk(root);
    // The root end: everything after the walk's last dispatch op.
    size_t end_from = start;
    for (size_t i = start; i < b.log.size(); ++i)
        if (b.log[i].op == Op::Foreign) end_from = i + 1;
    for (Op op : {Op::FocusHook, Op::ActivationHook, Op::Unpin, Op::StoreRootKeep})
        EXPECT_EQ(b.count(op, end_from), 0u) << "op " << op_name(op);
    EXPECT_EQ(b.ops(end_from), std::vector<Op>{});
}

// R10 (Task 8): an unchanged root list writes nothing and asks nothing.
TEST_F(AiWalk, UnchangedRootListsAskForNoKeep) {
    const int64_t root = node(kBody);
    const int64_t leaf = idle();
    ticks(root, {leaf});
    walk(root);
    EXPECT_EQ(b.count(Op::StoreRootKeep), 2u);  // both lists, first stored
    const std::vector<int64_t> f0 = focused(root), a0 = active(root);
    const size_t start = b.log.size();
    walk(root);
    EXPECT_EQ(b.count(Op::StoreRootKeep, start), 0u);
    EXPECT_EQ(focused(root), f0);
    EXPECT_EQ(active(root), a0);
    // A list never set reads as empty and is stored on the first walk, even
    // when the walk reaches no focus node: unset differs from empty.
    const int64_t bare_root = node(kBody);
    const size_t start2 = b.log.size();
    walk(bare_root);
    EXPECT_EQ(m.get_i(bare_root, Field::ain_focused_set), 1);
    EXPECT_EQ(b.count(Op::StoreRootKeep, start2), 2u);
}

// R10: a new member is an edge; the keep is rewritten once per list that
// changed, with the root left out (P20).
TEST_F(AiWalk, AnArrivalRewritesTheKeepOnce) {
    const int64_t a = idle();
    const int64_t root = plist({a});
    walk(root);
    const int64_t c = idle();
    append(root, c);
    m.set_i(a, Field::ain_status, kUsDone);  // the list moves on to `c`
    const size_t start = b.log.size();
    walk(root);
    std::vector<Rec> keeps;
    for (size_t i = start; i < b.log.size(); ++i)
        if (b.log[i].op == Op::StoreRootKeep) keeps.push_back(b.log[i]);
    ASSERT_EQ(keeps.size(), 2u);
    EXPECT_EQ(keeps[0].arg, static_cast<int64_t>(RootList::Focused));
    EXPECT_EQ(keeps[0].hs, std::vector<int64_t>{c});
    EXPECT_EQ(keeps[1].arg, static_cast<int64_t>(RootList::Active));
    EXPECT_EQ(keeps[1].hs, std::vector<int64_t>{c});  // the root left out
    EXPECT_EQ(focused(root), std::vector<int64_t>{c});
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, c}));
}

// R10: the store compares the row as it is THEN (a hook may have written
// the list through its descriptor, which rewrote the keep itself), not the
// list the loop loaded.
TEST_F(AiWalk, AStoreComparesTheRowAsAHookLeftIt) {
    const int64_t root = node(kBody);
    const int64_t leaf = idle();
    ticks(root, {leaf});
    walk(root);
    // A departed node's deactivation hook writes exactly the reached list.
    const int64_t gone = node(kBody);
    m.set_i(gone, Field::ain_is_active_in_tree, 1);
    set_active(root, {root, leaf, gone});
    b.on_hook = [this, root, leaf](int64_t h, bool activated) {
        if (!activated) {
            EXPECT_EQ(active(root), (std::vector<int64_t>{root, leaf, h}));
            set_active(root, {root, leaf});
        }
        return 0;
    };
    const size_t start = b.log.size();
    walk(root);
    EXPECT_EQ(b.count(Op::ActivationHook, start), 1u);
    EXPECT_EQ(b.count(Op::StoreRootKeep, start), 0u);  // equal by then
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, leaf}));
}

TEST_F(AiWalk, LostFocusThenFlushThenActivationInPythonsOrder) {
    const int64_t root = node(kBody);
    // Two leaves that take focus and are not due; `c` arrives fresh, so
    // its GotFocus is queued (an arrival) when the next walk takes it.
    // (Stage 9+10 Task B2: each with a focus instance whose hooks are
    // class-level, so both edges make their `focus_hook`.)
    const int64_t a = idle();
    const int64_t c = plain();
    m.set_f(c, Field::ain_next_update_time, 100.0);
    for (int64_t h : {a, c}) {
        with_script(h);
        m.set_i(h, Field::ain_focus_got, 1);
        m.set_i(h, Field::ain_focus_lost, 1);
    }
    ticks(root, {a});
    walk(root);
    // The next walk takes the other branch.
    ticks(root, {c});
    const size_t start = b.log.size();
    walk(root);
    std::vector<Rec> edges;
    for (size_t i = start; i < b.log.size(); ++i) {
        const Op op = b.log[i].op;
        if (op == Op::FocusHook || op == Op::ActivationHook) edges.push_back(b.log[i]);
    }
    ASSERT_EQ(edges.size(), 4u);
    EXPECT_EQ(edges[0].op, Op::FocusHook);
    EXPECT_EQ(edges[0].h, a);
    EXPECT_EQ(edges[0].arg, static_cast<int64_t>(FocusHook::Lost));
    EXPECT_EQ(edges[1].op, Op::FocusHook);
    EXPECT_EQ(edges[1].h, c);
    EXPECT_EQ(edges[1].arg, static_cast<int64_t>(FocusHook::Got));
    EXPECT_EQ(edges[2].op, Op::ActivationHook);
    EXPECT_EQ(edges[2].h, a);
    EXPECT_EQ(edges[2].arg, 0);
    EXPECT_EQ(edges[3].op, Op::ActivationHook);
    EXPECT_EQ(edges[3].h, c);
    EXPECT_EQ(edges[3].arg, 1);
    EXPECT_EQ(focused(root), std::vector<int64_t>{c});
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, c}));
    EXPECT_EQ(m.get_i(a, Field::ain_is_active_in_tree), 0);
    EXPECT_EQ(m.get_i(c, Field::ain_is_active_in_tree), 1);
}

TEST_F(AiWalk, NoBridgeCallNoPins) {
    // A walk that makes no op (here a nested one: a node on a dying ship,
    // walked from its parent's body) takes no pin.
    const int64_t s = ship();
    m.set_i(s, Field::_dying, 1);
    const int64_t parent = node(kBody);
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
    const int64_t root = node(kBody);
    const int64_t leaf = idle();
    ticks(root, {leaf});
    walk(root);
    // Held: reached-all {root, leaf}, reached {leaf}: each entry pinned once
    // however many ops ran after it was taken.
    EXPECT_GT(b.log.size(), 4u);
    EXPECT_EQ(sorted(b.pin_calls), sorted({root, leaf, leaf}));
}

TEST_F(AiWalk, PinsReleaseAtTheNextRootStart) {
    const int64_t root = node(kBody);
    const int64_t leaf = idle();
    ticks(root, {leaf});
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
    EXPECT_EQ(b.log[start + 2].op, Op::Foreign);
}

TEST_F(AiWalk, NodeCreatedInsideABridgeCallIsWalked) {
    const int64_t root = node(kBody);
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
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, made}));
    EXPECT_EQ(m.get_i(root, Field::ain_is_active_in_tree), 1);
}

TEST_F(AiWalk, NestedRootAdoptsTheInnerState) {
    // P1: a root walk started from the root end (here from the GotFocus
    // flush) replaces the walk state; the outer root's activation
    // reconcile, whose statement starts after it, reads the INNER walk's
    // reached-all list and stores it.
    // (Stage 9+10 Task B2: the flush's GotFocus is the leaf's, whose
    // focus_hook walks the inner root.)
    const int64_t outer = node(kBody);
    const int64_t inner = node(kBody);
    const int64_t leaf = plain();
    m.set_f(leaf, Field::ain_next_update_time, 100.0);
    with_script(leaf);
    m.set_i(leaf, Field::ain_focus_got, 1);
    ticks(outer, {leaf});
    bool once = false;
    b.on_focus = [&](int64_t, FocusHook which, int64_t) {
        if (once || which != FocusHook::Got) return 0;
        once = true;
        int64_t st = 0;
        return tick(m, b, inner, 0.0, &st);
    };
    walk(outer);
    EXPECT_TRUE(once);
    EXPECT_EQ(m.get_i(leaf, Field::ain_got_focus_called), 1);
    EXPECT_EQ(active(inner), std::vector<int64_t>{inner});
    EXPECT_EQ(active(outer), std::vector<int64_t>{inner});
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
    EXPECT_EQ(active(inner), std::vector<int64_t>{inner});
    EXPECT_EQ(active(outer), std::vector<int64_t>{outer});
    // Held now: only the inner walk's reached-all list (the outer's, retired,
    // went with the reconciler).
    EXPECT_EQ(b.pinned, std::vector<int64_t>{inner});
}

TEST_F(AiWalk, ARejectedChildsCutPinsAreReleasedLastFirst) {
    // A priority-list child whose body walks two leaves (they take focus)
    // and then reports dormant: the rollback's `del l[n:]` releases the cut
    // pins as a list does, last first: the reached list's, then
    // reached-all's (the body's own entry included).
    const int64_t x = node(kBody);
    const int64_t y = idle();
    const int64_t z = idle();
    const int64_t root = plist({x});
    b.body[x] = [&](int64_t* status) {
        int64_t st = 0;
        for (int64_t c : {y, z}) {
            if (tick(m, b, c, 0.0, &st) < 0) return -1;
            b.pin_step();
        }
        m.set_i(x, Field::ain_status, kUsDormant);
        *status = kUsDormant;
        return 0;
    };
    walk(root);
    std::vector<std::vector<int64_t>> cuts;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin && !r.hs.empty()) cuts.push_back(r.hs);
    ASSERT_GE(cuts.size(), 2u);
    EXPECT_EQ(cuts[0], (std::vector<int64_t>{z, y}));
    EXPECT_EQ(cuts[1], (std::vector<int64_t>{z, y, x}));
    EXPECT_EQ(active(root), std::vector<int64_t>{root});
    EXPECT_EQ(focused(root), std::vector<int64_t>{});
}

TEST_F(AiWalk, ANoneNodeIsDoneAndResetsAtTheRoot) {
    const int64_t root = node(kBody);
    walk(root);
    EXPECT_EQ(walk(-1), kUsDone);
    // A root walk of None still reset the walk state: nothing left to drop.
    EXPECT_EQ(release_walk_state(b), 0);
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
    const int64_t root = node(kBody);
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
    // so the walk makes no op at all (Task 8: the root lists are rows; the
    // first walk's pins are released first, as the roster's end does).
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    walk(root, 0.0);
    ASSERT_EQ(b.count(Op::PreprocessStep), 1u);
    ASSERT_EQ(b.count(Op::PlainStep), 1u);
    ASSERT_GE(release_walk_state(b), 0);
    const size_t start = b.log.size();
    const size_t caps = b.captures.size();
    const Counts c0 = counts();
    EXPECT_EQ(walk(root, 0.5), kUsActive);
    EXPECT_EQ(b.ops(start), std::vector<Op>{});
    for (size_t i = 0; i < static_cast<size_t>(Op::kCount); ++i)
        EXPECT_EQ(counts().ops[i], c0.ops[i]) << op_name(static_cast<Op>(i));
    EXPECT_EQ(counts().bridge_free_walks - c0.bridge_free_walks, 2u);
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
    set_focused(leaf, {leaf});
    set_active(leaf, {leaf});
    EXPECT_EQ(walk(leaf, 2.0), kUsActive);
    EXPECT_EQ(b.ops(0), std::vector<Op>{Op::PlainStep});  // no keep: unchanged
    EXPECT_EQ(m.get_f(leaf, Field::ain_next_update_time), 3.0);
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 1);
    EXPECT_EQ(focused(leaf), std::vector<int64_t>{leaf});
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
    with_script(leaf);
    m.set_i(leaf, Field::ain_focus_got, 1);
    walk(leaf);
    EXPECT_EQ(b.count(Op::FocusHook), 1u);
    EXPECT_EQ(m.get_i(leaf, Field::ain_got_focus_called), 1);  // the flush set it
    const int64_t taken = b.next_capture;
    const size_t start = b.log.size();
    walk(leaf);
    EXPECT_EQ(b.count(Op::FocusHook, start), 0u);
    EXPECT_EQ(b.next_capture, taken);  // nothing captured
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
    EXPECT_EQ(focused(root), (std::vector<int64_t>{root, leaf}));
    b.ps[root] = kPsSkipActive;
    const size_t start = b.log.size();
    EXPECT_EQ(walk(root, 1.0), kUsActive);
    EXPECT_EQ(b.count(Op::PlainStep, start), 0u);      // the child did not run
    EXPECT_EQ(b.count(Op::FocusHook, start), 0u);      // ... nor lose focus
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 1);
    EXPECT_EQ(focused(root), (std::vector<int64_t>{root, leaf}));
    EXPECT_EQ(active(root), std::vector<int64_t>{root});  // activation: reached only
    // The not-due arm reproduces it from the stored status.
    const size_t again = b.log.size();
    walk(root, 1.5);
    EXPECT_EQ(b.count(Op::PreprocessStep, again), 0u);
    EXPECT_EQ(focused(root), (std::vector<int64_t>{root, leaf}));
}

TEST_F(AiWalk, SkipDormantAndDoneEndTheVisit) {
    const int64_t leaf = plain();
    const int64_t root = pre(leaf);
    b.ps[root] = kPsSkipDormant;
    EXPECT_EQ(walk(root, 0.0), kUsDormant);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
    EXPECT_EQ(focused(root), std::vector<int64_t>{root});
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
    for (Op op : b.ops(0))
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
    EXPECT_EQ(focused(root), std::vector<int64_t>{leaf});  // the bare node takes none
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
    // SKIP_ACTIVE over a list the row cannot follow (Stage 7c Task 3: a
    // member with no AiNode row, -2; before, a shape flag): the whole
    // retain is the bridge's, and the core pushes nothing itself.
    const int64_t list = node(NodeKind::PriorityList);
    m.set_i(list, Field::ain_isa, 1 << 1);
    m.set_i(list, Field::ain_interruptable, 1);  // no bypass
    m.set_i(list, Field::ain_has_focus, 1);
    m.set_ai_children(list, {kRefUnrepresentable}, {0}, /*rebind=*/true);
    const int64_t root = pre(list);
    b.ps[root] = kPsSkipActive;
    walk(root, 0.0);
    EXPECT_EQ(b.count(Op::RetainSubtreeFocus), 1u);
    EXPECT_EQ(focused(root), std::vector<int64_t>{root});
    // Well formed: the core follows the rows, in the oracle's stack order.
    const int64_t x = plain(), y = plain();
    m.set_i(x, Field::ain_has_focus, 1);
    m.set_i(y, Field::ain_has_focus, 1);
    m.set_ai_children(list, {x, y}, {}, /*rebind=*/true);
    walk(root, 2.0);
    EXPECT_EQ(b.count(Op::RetainSubtreeFocus), 1u);
    EXPECT_EQ(focused(root), (std::vector<int64_t>{root, list, y, x}));
}

TEST_F(AiWalk, AContainedCycleFailsAtTheDepthLimit) {
    const int64_t root = bare(-1);
    m.set_ref(root, Field::ain_contained, root);
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, root, 0.0, &st), -1);
    EXPECT_STREQ(error(), kDepthError);
    EXPECT_EQ(depth(), 0);
}


// ── Task 7: the containers in the core (R7, R8, P7, P14) ──────────────────

TEST_F(AiWalk, NothingDueContainerTreeMakesNoBridgeCall) {
    // PriorityList > Conditional (a memo hit) > Sequence > Plain, the leaf
    // not due: after the first walk (its activation edges, its pins
    // released as the roster's end does), a walk makes no op at all.
    const int64_t leaf = idle();
    const int64_t s = seq({leaf});
    const int64_t c1 = condition(1);
    const int64_t g = gated(s, {c1});
    memo(g, {1}, kUsActive);
    const int64_t root = plist({g});
    EXPECT_EQ(walk(root, 0.0), kUsActive);
    ASSERT_EQ(b.count(Op::EvalConditional), 0u);
    ASSERT_GE(release_walk_state(b), 0);
    const size_t start = b.log.size();
    const Counts c0 = counts();
    EXPECT_EQ(walk(root, 0.5), kUsActive);
    EXPECT_EQ(b.ops(start), std::vector<Op>{});
    for (size_t i = 0; i < static_cast<size_t>(Op::kCount); ++i)
        EXPECT_EQ(counts().ops[i], c0.ops[i]) << op_name(static_cast<Op>(i));
    EXPECT_EQ(focused(root), std::vector<int64_t>{leaf});
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, g, s, leaf}));
    EXPECT_GT(counts().kind_runs[static_cast<size_t>(NodeKind::Conditional)], 0u);
}

TEST_F(AiWalk, DormantPreprocessingChildIsProbedOnlyWhenDue) {
    const int64_t p = pre();
    m.set_i(p, Field::ain_status, kUsDormant);
    m.set_f(p, Field::ain_next_update_time, 5.0);
    const int64_t root = plist({p});
    min_due_reset();
    walk(root, 1.0);
    EXPECT_EQ(b.count(Op::PreprocessStep), 0u);
    EXPECT_EQ(min_due(), 5.0);  // `_note_due_ret(child._next_update_time)`
    EXPECT_EQ(status(root), kUsActive);
    walk(root, 5.0);
    EXPECT_EQ(b.count(Op::PreprocessStep), 1u);
    // A dormant child of any other kind is never probed.
    const int64_t q = plain();
    m.set_i(q, Field::ain_status, kUsDormant);
    const int64_t r2 = plist({q});
    walk(r2, 9.0);
    EXPECT_EQ(b.count(Op::PlainStep), 0u);
}

TEST_F(AiWalk, RejectedProbeRollsBackFocusAndPending) {
    // A due dormant preprocessor probed and still dormant: its focus, its
    // reached-all entry and the GotFocus it queued are rolled back, its
    // latches restored, and the walk goes on to the next child.
    const int64_t p = pre();
    m.set_i(p, Field::ain_status, kUsDormant);
    b.ps[p] = kPsSkipDormant;
    const int64_t other = idle();
    const int64_t root = plist({p, other});
    // (Stage 9+10 Task B2: the queue and its cut are the core's; the cut
    // capture is released with no op, nothing else holding up a release.)
    const int64_t taken = b.next_capture;
    EXPECT_EQ(walk(root, 0.0), kUsActive);
    EXPECT_EQ(b.next_capture, taken + 1);  // p's instance captured once
    EXPECT_EQ(b.released_quiet, std::vector<int64_t>{taken});
    EXPECT_EQ(b.count(Op::FocusHook), 0u);
    EXPECT_EQ(pending_len(), 0u);
    EXPECT_EQ(m.get_i(p, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(p, Field::ain_got_focus_called), 0);
    EXPECT_EQ(status(p), kUsDormant);
    EXPECT_EQ(focused(root), std::vector<int64_t>{other});
    EXPECT_EQ(active(root), (std::vector<int64_t>{root, other}));
}

TEST_F(AiWalk, SequenceWrapsAndRearmsOnAForeverLoop) {
    const int64_t x = idle();
    const int64_t y = plain();
    m.set_i(y, Field::ain_got_focus_called, 1);
    b.plain_status[y] = kUsDone;
    m.set_i(x, Field::ain_status, kUsDone);
    const int64_t s = seq({x, y}, /*loops=*/-1);
    m.set_i(s, Field::ain_current_index, 1);
    EXPECT_EQ(walk(s, 0.0), kUsActive);
    EXPECT_EQ(m.get_i(s, Field::ain_current_index), 0);
    EXPECT_EQ(status(x), kUsActive);
    EXPECT_EQ(status(y), kUsActive);
    EXPECT_EQ(m.get_i(s, Field::ain_loops_remaining), -1);
    // A finite loop on its last pass finishes instead.
    const int64_t z = plain();
    m.set_i(z, Field::ain_got_focus_called, 1);
    b.plain_status[z] = kUsDone;
    const int64_t once = seq({z}, /*loops=*/1);
    EXPECT_EQ(walk(once, 0.0), kUsDone);
    EXPECT_EQ(m.get_i(once, Field::ain_loops_remaining), 0);
    EXPECT_EQ(m.get_i(once, Field::ain_current_index), 1);
    EXPECT_EQ(status(z), kUsDone);
}

TEST_F(AiWalk, SequenceHoldsOnADormantChildUnlessSkipDormant) {
    const int64_t d = idle();
    m.set_i(d, Field::ain_status, kUsDormant);
    const int64_t e = idle();
    const int64_t s = seq({d, e}, -1, /*skip_dormant=*/false);
    EXPECT_EQ(walk(s, 0.0), kUsActive);
    EXPECT_EQ(m.get_i(s, Field::ain_current_index), 0);
    EXPECT_EQ(m.get_i(e, Field::ain_has_focus), 0);  // never reached
    m.set_i(s, Field::ain_skip_dormant, 1);
    EXPECT_EQ(walk(s, 1.0), kUsActive);
    EXPECT_EQ(m.get_i(s, Field::ain_current_index), 1);
    EXPECT_EQ(m.get_i(e, Field::ain_has_focus), 1);
}

TEST_F(AiWalk, RandomDrawsOnlyWhenTheChildFinished) {
    const int64_t a = idle();
    const int64_t c = idle();
    const int64_t r = rnd({a, c});
    m.set_ref(r, Field::ain_current_child, a);
    EXPECT_EQ(walk(r, 0.0), kUsActive);
    EXPECT_EQ(b.count(Op::RandomDraw), 0u);
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 1);
    m.set_i(a, Field::ain_status, kUsDone);
    b.draw[r] = c;
    walk(r, 1.0);
    EXPECT_EQ(b.count(Op::RandomDraw), 1u);
    EXPECT_EQ(m.ai_node(r)->ain_current_child, c);
    EXPECT_EQ(m.get_i(c, Field::ain_has_focus), 1);
    // No current child draws too.
    m.set_ref(r, Field::ain_current_child, -1);
    walk(r, 2.0);
    EXPECT_EQ(b.count(Op::RandomDraw), 2u);
}

TEST_F(AiWalk, InPlaceAppendInsideALoopIsSeen) {
    // A conditional child whose EvalFunc (an op) appends a child to the
    // root's own list in place, then answers dormant: the loop goes on and
    // reaches the new child, read from the row (same list id).
    const int64_t g = gated(-1, {condition(1)});
    b.eval_answer[g] = kUsDormant;
    const int64_t root = plist({g});
    const int64_t added = idle();
    b.on_eval[g] = [&]() {
        append(root, added);
        return 0;
    };
    walk(root, 0.0);
    EXPECT_EQ(b.count(Op::ChildEntry), 0u);
    EXPECT_EQ(m.get_i(added, Field::ain_has_focus), 1);
    EXPECT_EQ(focused(root), std::vector<int64_t>{added});
}

TEST_F(AiWalk, RebindingInsideALoopContinuesOverTheOldList) {
    // Review Focus 1: the EvalFunc REBINDS the root's list (RemoveAI): the
    // rest of the loop goes through ChildEntry with the OLD list's id, so
    // the removed child is still reached and the new list's is not.
    const int64_t g = gated(-1, {condition(1)});
    b.eval_answer[g] = kUsDormant;
    const int64_t removed = idle();
    const int64_t fresh = idle();
    const int64_t root = plist({g, removed});
    const int64_t old_id = m.get_i(root, Field::ain_ais_version);
    b.on_eval[g] = [&]() {
        bind_list(root, {g, fresh});
        return 0;
    };
    walk(root, 0.0);
    std::vector<int64_t> ids, idx;
    for (const Rec& r : b.log)
        if (r.op == Op::ChildEntry) {
            ids.push_back(r.arg);
            idx.push_back(r.index);
        }
    EXPECT_EQ(ids, std::vector<int64_t>{old_id});
    EXPECT_EQ(idx, std::vector<int64_t>{1});
    EXPECT_EQ(m.get_i(removed, Field::ain_has_focus), 1);
    EXPECT_EQ(m.get_i(fresh, Field::ain_has_focus), 0);
    // The old list was pinned at the op and released when the loop let it go.
    std::vector<int64_t> released;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin)
            for (int64_t l : r.lists) released.push_back(l);
    EXPECT_EQ(released, std::vector<int64_t>{old_id});
}

TEST_F(AiWalk, AMinusTwoEntryStepsThroughChildEntryOnTheRowsVersion) {
    // Stage 7c Task 3: a member with no AiNode row is -2 in the row; the
    // loop's step at it is the bridge's read of the attribute, on the row's
    // current version (not a divergence), and the next step is the row's.
    const int64_t a = idle();
    const int64_t root = plist({kRefUnrepresentable, a});
    const int64_t v = m.get_i(root, Field::ain_ais_version);
    b.lists[v] = {a, a};  // what the attribute's tuple resolves the -2 to
    walk(root, 0.0);
    std::vector<int64_t> idx, ver;
    for (const Rec& r : b.log)
        if (r.op == Op::ChildEntry) {
            idx.push_back(r.index);
            ver.push_back(r.arg);
        }
    EXPECT_EQ(idx, std::vector<int64_t>{0});  // `a` is active: one child per tick
    EXPECT_EQ(ver, std::vector<int64_t>{v});
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 1);
}

TEST_F(AiWalk, ARebindTakesAFreshVersionAndAnEditKeepsIt) {
    // Stage 7c Task 3 (spec §5.2): the mirror's set_ai_children; versions
    // are never 0 and never reused.
    const int64_t p = node(NodeKind::PriorityList);
    const int64_t s = node(NodeKind::Sequence);
    const int64_t v0 = m.get_i(p, Field::ain_ais_version);
    EXPECT_NE(v0, 0);
    EXPECT_NE(m.get_i(s, Field::ain_ais_version), v0);
    const int64_t a = idle();
    EXPECT_EQ(m.set_ai_children(p, {a}, {3}, /*rebind=*/false), v0);
    EXPECT_EQ(m.get_i(p, Field::ain_ais_version), v0);
    EXPECT_EQ(m.get_ids(p, Field::ain_ais_priority), std::vector<int64_t>{3});
    EXPECT_EQ(m.set_ai_children(p, {}, {}, /*rebind=*/true), v0);
    const int64_t v1 = m.get_i(p, Field::ain_ais_version);
    EXPECT_NE(v1, v0);
    EXPECT_NE(v1, 0);
    // A priority per entry, or none; an entry that is no AiNode handle.
    EXPECT_THROW(m.set_ai_children(p, {a}, {1, 2}, true), std::invalid_argument);
    EXPECT_THROW(m.set_ai_children(p, {ship()}, {}, true), std::invalid_argument);
    EXPECT_EQ(m.get_i(p, Field::ain_ais_version), v1);  // nothing written
}

TEST_F(AiWalk, SetChildrenRebindInsideALoopDivergesOntoTheOldContent) {
    // Stage 7c Task 3 (spec §5.3-5.4): a rebind made INSIDE an op (the
    // EvalFunc) while the priority loop is open takes the row to a fresh
    // version; the loop has diverged and reads the old version's content
    // (the host's stash) through child_entry; an edit made by the same op
    // to the NEW list is not seen by the loop.
    const int64_t g = gated(-1, {condition(1)});
    b.eval_answer[g] = kUsDormant;
    const int64_t kept = idle();
    const int64_t fresh = idle();
    const int64_t root = plist({g, kept});
    const int64_t old_v = m.get_i(root, Field::ain_ais_version);
    b.on_eval[g] = [&]() {
        m.set_ai_children(root, {g}, {0}, /*rebind=*/true);
        b.lists[m.get_i(root, Field::ain_ais_version)] = {g};
        append(root, fresh);  // an edit of the new list
        return 0;
    };
    walk(root, 0.0);
    std::vector<int64_t> vers;
    for (const Rec& r : b.log)
        if (r.op == Op::ChildEntry) vers.push_back(r.arg);
    EXPECT_EQ(vers, std::vector<int64_t>{old_v});
    EXPECT_EQ(m.get_i(kept, Field::ain_has_focus), 1);
    EXPECT_EQ(m.get_i(fresh, Field::ain_has_focus), 0);
    EXPECT_NE(m.get_i(root, Field::ain_ais_version), old_v);
}

TEST_F(AiWalk, MemoHitNoCall) {
    const int64_t g = gated(idle(), {condition(1), condition(0)});
    memo(g, {1, 0}, kUsActive);
    EXPECT_EQ(walk(g, 0.0), kUsActive);
    EXPECT_EQ(b.count(Op::EvalConditional), 0u);
    // Another EvalFunc (the memo names the old one) is a miss.
    m.set_i(g, Field::ain_eval_fn_addr, 0x99);
    walk(g, 1.0);
    EXPECT_EQ(b.count(Op::EvalConditional), 1u);
}

TEST_F(AiWalk, MemoMissCallsEvalConditional) {
    const int64_t c = condition(1);
    const int64_t g = gated(idle(), {c});
    memo(g, {0}, kUsDormant);
    b.eval_answer[g] = kUsActive;
    EXPECT_EQ(walk(g, 0.0), kUsActive);
    ASSERT_EQ(b.count(Op::EvalConditional), 1u);
    EXPECT_EQ(b.evaluated.back(), std::vector<int64_t>{1});
    // The miss body wrote the entry: the same statuses hit.
    walk(g, 1.0);
    EXPECT_EQ(b.count(Op::EvalConditional), 1u);
}

TEST_F(AiWalk, ContainedDoneFoldIsOutsideTheMemo) {
    const int64_t leaf = plain();
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    b.plain_status[leaf] = kUsDone;
    const int64_t g = gated(leaf, {condition(1)});
    memo(g, {1}, kUsActive);
    EXPECT_EQ(walk(g, 0.0), kUsDone);
    EXPECT_EQ(status(g), kUsDone);
    EXPECT_EQ(m.get_i(g, Field::ain_memo_status), kUsActive);
    EXPECT_EQ(b.count(Op::EvalConditional), 0u);
}

TEST_F(AiWalk, NoEvalFuncIsAnyNonZeroCondition) {
    // `any(c.GetStatus() != 0 ...)`, stopping at the first non-zero; no
    // conditions at all leaves the status alone (_tick_conditional: dormant).
    const int64_t leaf = idle();
    const int64_t g = gated(leaf, {condition(0), condition(3), condition(0)}, /*fn=*/0);
    EXPECT_EQ(walk(g, 0.0), kUsActive);
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 1);
    const int64_t none = gated(idle(), {condition(0)}, 0);
    EXPECT_EQ(walk(none, 0.0), kUsDormant);
    const int64_t empty = gated(idle(), {}, 0);
    EXPECT_EQ(walk(empty, 0.0), kUsDormant);
}

TEST_F(AiWalk, EveryConditionStatusIsTheRowsInt) {
    // Stage 7c Task 3: P14 is gone -- the walk reads every status from its
    // Condition row (TGCondition `_status` is OwnedScalar(int)) and asks no
    // op for it; the memo's hit is tested on the row.
    const int64_t c = condition(5);
    const int64_t exact = condition(1);
    const int64_t g = gated(idle(), {exact, c});
    memo(g, {1, 0}, kUsDormant);
    EXPECT_EQ(walk(g, 0.0), kUsActive);
    EXPECT_EQ(b.count(Op::EvalConditional), 1u);
    EXPECT_EQ(b.evaluated.back(), (std::vector<int64_t>{1, 5}));
    walk(g, 1.0);  // the miss wrote {1, 5}: a hit
    EXPECT_EQ(b.count(Op::EvalConditional), 1u);
    const int64_t any = gated(idle(), {c}, 0);
    EXPECT_EQ(walk(any, 0.0), kUsActive);
}

TEST_F(AiWalk, ARowlessConditionRaisesThroughTheBridge) {
    // P7: a condition the row cannot name (-2) raises where it is read.
    const int64_t g = gated(idle(), {kRefUnrepresentable}, 0);
    int64_t st = 0;
    EXPECT_EQ(tick(m, b, g, 0.0, &st), -1);
    ASSERT_EQ(b.count(Op::BadRef), 1u);
    for (const Rec& r : b.log)
        if (r.op == Op::BadRef) {
            EXPECT_EQ(r.h, g);
            EXPECT_EQ(r.arg, static_cast<int64_t>(Field::ain_conditions));
        }
    EXPECT_EQ(depth(), 0);
}

// ── Task 9: the exit pin's core half (spec exit criterion; our design) ────

TEST_F(AiWalk, ASettledForestOfEveryKindWalksTickAfterTickWithNoOp) {
    // The roster's steady state with nothing due: N ships, each with a tree
    // that reaches every stock kind (PriorityList > Conditional, a memo hit
    // > Sequence > Builder > Random > Preprocessing > Plain), each root
    // walked once a tick and the walk state released at the tick's end (the
    // roster's). After the warm-up (the edges, the first steps, the draw,
    // the builder's activation), every walk of every tick enters no op --
    // `unpin` included (Task 7 review o1) -- and the walks scale with the
    // ships: 7 per ship (each tick_ai, the nested ones too).
    auto forest = [&](int n) {
        std::vector<int64_t> roots;
        for (int i = 0; i < n; ++i) {
            const int64_t s = ship();
            const int64_t leaf = idle();
            const int64_t p = pre(leaf);
            const int64_t rd = rnd({p});
            const int64_t bld = pre(rd, NodeKind::Builder);
            const int64_t sq = seq({bld});
            const int64_t g = gated(sq, {condition(1)});
            memo(g, {1}, kUsActive);
            const int64_t root = plist({g});
            for (int64_t h : {leaf, p, rd, bld, sq, g, root}) m.set_ref(h, Field::ain_ship, s);
            roots.push_back(root);
        }
        return roots;
    };
    auto tick_all = [&](const std::vector<int64_t>& roots, double gt) {
        for (int64_t r : roots) EXPECT_EQ(walk(r, gt), kUsActive);
        EXPECT_GE(release_walk_state(b), 0);
    };
    std::map<int, uint64_t> walks_per_tick;
    for (int n : {4, 8}) {
        const std::vector<int64_t> roots = forest(n);
        const size_t warm = b.log.size();
        tick_all(roots, 0.0);
        ASSERT_EQ(b.count(Op::ActivateBuilder, warm), static_cast<size_t>(n));
        ASSERT_EQ(b.count(Op::RandomDraw, warm), static_cast<size_t>(n));
        tick_all(roots, 0.1);
        for (double gt : {0.25, 0.5, 0.75}) {
            const size_t start = b.log.size();
            const size_t pins = b.pin_calls.size();
            const Counts c0 = counts();
            tick_all(roots, gt);
            EXPECT_EQ(b.ops(start), std::vector<Op>{}) << "n " << n << " at " << gt;
            for (size_t i = 0; i < static_cast<size_t>(Op::kCount); ++i)
                EXPECT_EQ(counts().ops[i], c0.ops[i]) << op_name(static_cast<Op>(i));
            const uint64_t walks = counts().walks - c0.walks;
            EXPECT_EQ(counts().bridge_free_walks - c0.bridge_free_walks, walks);
            EXPECT_EQ(b.pin_calls.size(), pins) << "a walk with no op pinned something";
            walks_per_tick[n] = walks;
        }
        for (int64_t r : roots) EXPECT_EQ(active(r).size(), 7u);
    }
    EXPECT_EQ(walks_per_tick[4], 4u * 7u);
    EXPECT_EQ(walks_per_tick[8], 2u * walks_per_tick[4]);
}

}  // namespace

// ── Stage 9+10 Task B1: the activation edges (spec §5.2 B-E1/E3) ──────────

// ain_hook 0 (ArtificialIntelligence's empty hooks): an edge writes the row
// and makes no op at all.
TEST_F(AiWalk, AHookZeroEdgeMakesNoOp) {
    const int64_t n = edged(0, {}, /*conditional=*/false);
    walk(n);
    EXPECT_EQ(m.get_i(n, Field::ain_is_active_in_tree), 1);
    EXPECT_EQ(b.ops(0, Op::StoreRootKeep), (std::vector<Op>{Op::Foreign}));
    // the deactivation edge too (the node departs: another root walks)
    const int64_t other = edged(0, {}, false);  // no hook of its own
    set_active(other, {other, n});
    const size_t start = b.log.size();
    walk(other);
    EXPECT_EQ(m.get_i(n, Field::ain_is_active_in_tree), 0);
    EXPECT_TRUE(edge_ops(start).empty());
}

// ain_hook 1 over conditions whose rows prove no hook (TGCondition's, or a
// ConditionScript whose instance has no Activate, or none): each condition's
// `_active` is written, and no op is made.
TEST_F(AiWalk, AHookOneEdgeOverNoneFlagConditionsMakesNoOp) {
    const int64_t c0 = cond_row(0);
    const int64_t c1 = cond_row(1, /*on=*/0, /*off=*/0);
    const int64_t c2 = cond_row(1, 1, 1, /*inst=*/false);  // `if inst`: None
    const int64_t n = edged(1, {c0, c1, c2});
    walk(n);
    EXPECT_EQ(b.ops(0, Op::StoreRootKeep), (std::vector<Op>{Op::Foreign}));
    for (int64_t c : {c0, c1, c2}) EXPECT_EQ(m.get_i(c, Field::cond_active), 1) << c;
}

// CLASS (and ASK) flags: one condition_hook per flagged condition, in list
// order, each after its `_active` write; the deactivation edge reads the
// Deactivate flag.
TEST_F(AiWalk, AHookOneEdgeCallsEachFlaggedConditionsHookInOrder) {
    const int64_t a = cond_row(1, /*on=*/1, /*off=*/0);
    const int64_t z = cond_row(1, 0, 0);
    const int64_t c = cond_row(1, 2, 1);
    const int64_t n = edged(1, {a, z, c});
    walk(n);
    std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].op, Op::ConditionHook);
    EXPECT_EQ(e[0].h, a);
    EXPECT_EQ(e[0].arg, 1);
    EXPECT_EQ(e[1].op, Op::ConditionHook);
    EXPECT_EQ(e[1].h, c);
    EXPECT_EQ(b.active_at_hook, (std::vector<int64_t>{1, 1}));  // `_active` first
    // departure: SetInactive across the list; only `c` has a Deactivate
    const int64_t other = edged(0, {}, false);  // no hook of its own
    set_active(other, {other, n});
    const size_t start = b.log.size();
    walk(other);
    e = edge_ops(start);
    ASSERT_EQ(e.size(), 1u);
    EXPECT_EQ(e[0].op, Op::ConditionHook);
    EXPECT_EQ(e[0].h, c);
    EXPECT_EQ(e[0].arg, 0);
    EXPECT_EQ(b.active_at_hook.back(), 0);
    for (int64_t x : {a, z, c}) EXPECT_EQ(m.get_i(x, Field::cond_active), 0) << x;
}

// A condition whose class defines its own SetActive (cond_hook 2): the op
// calls it; the core writes nothing for it.
TEST_F(AiWalk, AForeignConditionGoesToConditionActivate) {
    const int64_t f = cond_row(2, 1, 1);
    const int64_t n = edged(1, {f});
    walk(n);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 1u);
    EXPECT_EQ(e[0].op, Op::ConditionActivate);
    EXPECT_EQ(e[0].h, f);
    EXPECT_EQ(e[0].arg, 1);
    EXPECT_EQ(m.get_i(f, Field::cond_active), 0);
}

// ain_hook 2 (the class's own `_on_activated`): one activation_hook op.
// ain_hook 1 on a row without the ConditionalAI isa bit is ASK too (A2
// review M4: a flag is trusted only on the class it speaks for).
TEST_F(AiWalk, AHookTwoOrAnUnprovenHookOneIsOneActivationHook) {
    const int64_t c = cond_row(1, 1, 1);
    for (const auto& [hook, conditional] : {std::pair{int64_t{2}, true},
                                            std::pair{int64_t{1}, false}}) {
        const int64_t n = edged(hook, {c}, conditional);
        const size_t start = b.log.size();
        walk(n);
        const std::vector<Rec> e = edge_ops(start);
        ASSERT_EQ(e.size(), 1u) << hook;
        EXPECT_EQ(e[0].op, Op::ActivationHook);
        EXPECT_EQ(e[0].h, n);
        EXPECT_EQ(e[0].arg, 1);
        EXPECT_EQ(m.get_i(c, Field::cond_active), 0);  // Python's to write
    }
}

// The loop runs over the list as it was when the loop began (Python
// iterated the tuple it read): a hook that adds a condition to the node is
// not followed into it; a condition listed twice is set twice.
TEST_F(AiWalk, TheConditionLoopRunsOverASnapshot) {
    const int64_t a = cond_row(1, 1, 0);
    const int64_t late = cond_row(1, 1, 0);
    const int64_t n = edged(1, {a, a});
    b.on_cond_hook = [this, n, a, late](int64_t, bool) {
        m.set_ids(n, Field::ain_conditions, {a, a, late});
        return 0;
    };
    walk(n);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].h, a);
    EXPECT_EQ(e[1].h, a);
    EXPECT_EQ(m.get_i(late, Field::cond_active), 0);
}

// A member the row cannot name (-2: no Condition row; -1: None) raises
// through bad_ref at its place (the walk's rule for a condition list, P7),
// after the members before it were set.
TEST_F(AiWalk, ARowlessConditionMemberRaisesAtItsPlace) {
    const int64_t a = cond_row(1, 1, 0);
    const int64_t n = edged(1, {a, kRefUnrepresentable});
    int64_t status = 0;
    EXPECT_EQ(tick(m, b, n, 0.0, &status), -1);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].op, Op::ConditionHook);
    EXPECT_EQ(e[1].op, Op::BadRef);
    EXPECT_EQ(e[1].arg, static_cast<int64_t>(Field::ain_conditions));
}

// A3 review M5: a verdict whose class changed since it was decided (a
// method patched onto the class or a base) is decided again by Python
// before the core trusts it, and the edge follows the NEW verdict.
TEST_F(AiWalk, AStaleNodeVerdictIsRefreshedBeforeTheEdgeTrustsIt) {
    const int64_t n = edged(0, {}, false);
    b.stale = {n};
    b.on_refresh = [this](int64_t h) {
        m.set_i(h, Field::ain_hook, 2);  // `_on_activated` was patched in
        return 0;
    };
    walk(n);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].op, Op::RefreshVerdict);
    EXPECT_EQ(e[0].h, n);
    EXPECT_EQ(e[1].op, Op::ActivationHook);
    // current again: the next edge asks nothing of Python
    const int64_t other = edged(0, {}, false);  // no hook of its own
    set_active(other, {other, n});
    m.set_i(n, Field::ain_hook, 0);
    const size_t start = b.log.size();
    walk(other);
    EXPECT_TRUE(edge_ops(start).empty());
}

TEST_F(AiWalk, AStaleConditionOrInstanceVerdictIsRefreshedFirst) {
    const int64_t c = cond_row(0);   // TGCondition's, then patched
    const int64_t d = cond_row(1, 0, 0);   // no Activate, then patched in
    b.stale = {c, d};
    b.on_refresh = [this, c, d](int64_t h) {
        if (h == c) m.set_i(h, Field::cond_hook, 2);
        if (h == d) m.set_i(h, Field::cond_inst_activate, 1);
        return 0;
    };
    const int64_t n = edged(1, {c, d});
    walk(n);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 4u);
    EXPECT_EQ(e[0].op, Op::RefreshVerdict);
    EXPECT_EQ(e[0].h, c);
    EXPECT_EQ(e[1].op, Op::ConditionActivate);
    EXPECT_EQ(e[1].h, c);
    EXPECT_EQ(e[2].op, Op::RefreshVerdict);
    EXPECT_EQ(e[2].h, d);
    EXPECT_EQ(e[3].op, Op::ConditionHook);
    EXPECT_EQ(e[3].h, d);
}

// A verdict that is not trusted to skip is never asked about: an op runs
// anyway (hook 2, a CLASS flag) and Python looks the method up there.
TEST_F(AiWalk, OnlyASkipAsksWhetherItsVerdictIsCurrent) {
    const int64_t c = cond_row(1, 1, 0);
    const int64_t n = edged(1, {c});
    walk(n);
    // the node's hook (1, a skip of `_on_activated`) and the condition's
    // hook (1) were asked; the instance's CLASS flag was not
    EXPECT_EQ(b.verdicts_asked,
              (std::vector<std::pair<int64_t, int64_t>>{
                  {n, static_cast<int64_t>(Verdict::NodeHook)},
                  {c, static_cast<int64_t>(Verdict::CondHook)}}));
}

// The forwarders' bodies (condition_body): TGCondition's writes `_active`
// only; ConditionScript's then calls the instance hook when flagged.
// condition_set_active dispatches on the row's cond_hook.
TEST_F(AiWalk, ConditionBodyAndDispatchOnARow) {
    const int64_t c = cond_row(1, 1, 0);
    ASSERT_EQ(condition_body(m, b, c, true, 0), 0) << error();
    EXPECT_EQ(m.get_i(c, Field::cond_active), 1);
    EXPECT_TRUE(edge_ops().empty());
    ASSERT_EQ(condition_body(m, b, c, true, 1), 0) << error();
    ASSERT_EQ(edge_ops().size(), 1u);
    EXPECT_EQ(edge_ops()[0].op, Op::ConditionHook);
    ASSERT_EQ(condition_body(m, b, c, false, 1), 0) << error();
    EXPECT_EQ(m.get_i(c, Field::cond_active), 0);
    EXPECT_EQ(edge_ops().size(), 1u);  // no Deactivate
    const int64_t f = cond_row(2);
    ASSERT_EQ(condition_set_active(m, b, f, true), 0) << error();
    EXPECT_EQ(edge_ops().back().op, Op::ConditionActivate);
    EXPECT_EQ(condition_set_active(m, b, -5, true), -1);
}

// B1 review M-1: an instance-dict override of a hook the edge would skip
// sends that object to the Python path (the node's activation_hook, the
// condition's condition_activate, the instance's condition_hook), with no
// refresh.
TEST_F(AiWalk, AnInstanceDictOverrideTakesThePythonPath) {
    const int64_t plainc = cond_row(0);
    const int64_t script = cond_row(1, /*on=*/0, 0);
    const int64_t n = edged(0, {}, false);
    const int64_t g = edged(1, {plainc, script});
    b.overridden = {n, plainc, script};
    walk(n);
    std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 1u);
    EXPECT_EQ(e[0].op, Op::ActivationHook);
    EXPECT_EQ(e[0].h, n);
    const size_t start = b.log.size();
    b.overridden = {plainc, script};
    walk(g);
    e = edge_ops(start);
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].op, Op::ConditionActivate);   // plainc's own SetActive
    EXPECT_EQ(e[0].h, plainc);
    EXPECT_EQ(e[1].op, Op::ConditionActivate);   // script's own SetActive
    EXPECT_EQ(e[1].h, script);
    // only the instance's Activate overridden: the body runs, then the hook
    const int64_t inst_only = cond_row(1, 0, 0);
    const int64_t g2 = edged(1, {inst_only});
    const size_t start2 = b.log.size();
    b.overridden.clear();
    walk(g2);  // no override yet: no op
    EXPECT_TRUE(edge_ops(start2).empty());
    ASSERT_EQ(condition_body(m, b, inst_only, false, 1), 0) << error();
    b.overridden = {inst_only};
    // CondHook is not asked by condition_body; CondInstance is: Override
    ASSERT_EQ(condition_body(m, b, inst_only, true, 1), 0) << error();
    EXPECT_EQ(edge_ops().back().op, Op::ConditionHook);
    EXPECT_EQ(m.get_i(inst_only, Field::cond_active), 1);
}

// B1 review I-1: ConditionScript's body writes `_active` natively only while
// its super() target is TGCondition's own; else Python makes that call
// (condition_super), and the instance hook follows it.
TEST_F(AiWalk, ABrokenSuperChainCallsSuperInPythonFirst) {
    const int64_t c = cond_row(1, /*on=*/1, 0);
    b.broken_super = {c};
    const int64_t g = edged(1, {c});
    walk(g);
    const std::vector<Rec> e = edge_ops();
    ASSERT_EQ(e.size(), 2u);
    EXPECT_EQ(e[0].op, Op::ConditionSuper);
    EXPECT_EQ(e[1].op, Op::ConditionHook);
    EXPECT_EQ(b.active_at_hook.back(), 1);
    // TGCondition's own body (0) never asks
    const size_t start = b.log.size();
    ASSERT_EQ(condition_body(m, b, c, false, 0), 0) << error();
    EXPECT_TRUE(edge_ops(start).empty());
}

// Review N-1: on an error the loop variable is the member the loop stopped
// at, released last (after the rest of the snapshot).
TEST_F(AiWalk, OnAnErrorTheLoopVariableIsTheMemberItStoppedAt) {
    const int64_t a = cond_row(1, 1, 0);
    const int64_t z = cond_row(1, 1, 0);
    const int64_t n = edged(1, {a, z});
    b.on_cond_hook = [](int64_t, bool) { return -1; };  // a's Activate raises out
    int64_t status = 0;
    EXPECT_EQ(tick(m, b, n, 0.0, &status), -1);
    std::vector<int64_t> released;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin)
            for (int64_t h : r.hs)
                if (h == a || h == z) released.push_back(h);
    EXPECT_EQ(released, (std::vector<int64_t>{z, a}));
}

// ── Stage 9+10 Task B2: the focus edges (ai_walk.h THE FOCUS EDGES) ──────────

// A not-due PlainAI leaf with a script instance whose GotFocus / LostFocus
// flags are `got` / `lost` (0 NONE, 1 CLASS, 2 ASK).
int64_t focus_leaf(AiWalk& t, int64_t got = 0, int64_t lost = 0) {
    const int64_t h = t.plain();
    t.m.set_f(h, Field::ain_next_update_time, 100.0);
    t.with_script(h);
    t.m.set_i(h, Field::ain_focus_got, got);
    t.m.set_i(h, Field::ain_focus_lost, lost);
    return h;
}

std::vector<Rec> focus_ops(const FakeBridge& b, size_t from = 0) {
    std::vector<Rec> out;
    for (size_t i = from; i < b.log.size(); ++i)
        if (b.log[i].op == Op::FocusHook) out.push_back(b.log[i]);
    return out;
}

TEST_F(AiWalk, AnArrivalAndADepartureWithNoneFlagsMakeNoOp) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);
    const int64_t c = focus_leaf(*this);
    ticks(root, {a});
    const int64_t taken = b.next_capture;
    walk(root);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 1);
    // captured, let go at the flush's return: after the node's pin (the
    // root's body op pinned the pending node), so through the unpin op
    EXPECT_TRUE(b.held_caps.empty());
    EXPECT_TRUE(b.released_quiet.empty());
    std::vector<int64_t> caps;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin) caps.insert(caps.end(), r.caps.begin(), r.caps.end());
    EXPECT_EQ(caps, std::vector<int64_t>{taken});
    ticks(root, {c});
    const size_t start = b.log.size();
    walk(root);
    EXPECT_TRUE(focus_ops(b, start).empty());
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 0);
    EXPECT_EQ(m.get_i(c, Field::ain_got_focus_called), 1);
    // the departure skipped only after its verdict was asked
    EXPECT_NE(std::find(b.verdicts_asked.begin(), b.verdicts_asked.end(),
                        std::pair<int64_t, int64_t>{a, static_cast<int64_t>(Verdict::Focus)}),
              b.verdicts_asked.end());
}

TEST_F(AiWalk, NoFocusInstanceQueuesNothingAndLosesWithNoOp) {
    const int64_t root = node(kBody);
    const int64_t a = idle();
    m.set_i(a, Field::ain_got_focus_called, 0);
    ticks(root, {a});
    const int64_t taken = b.next_capture;
    walk(root);
    EXPECT_EQ(b.next_capture, taken);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 0);  // no entry: no latch
    ticks(root, {});
    walk(root);
    EXPECT_TRUE(focus_ops(b).empty());
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 0);
}

TEST_F(AiWalk, FlaggedHooksMakeOneOpEach) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this, 1, 1);
    ticks(root, {a});
    const int64_t taken = b.next_capture;
    walk(root);
    std::vector<Rec> f = focus_ops(b);
    ASSERT_EQ(f.size(), 1u);
    EXPECT_EQ(f[0].h, a);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Got));
    EXPECT_EQ(f[0].index, taken);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 1);
    ticks(root, {});
    const size_t start = b.log.size();
    walk(root);
    f = focus_ops(b, start);
    ASSERT_EQ(f.size(), 1u);
    EXPECT_EQ(f[0].h, a);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Lost));
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 0);
}

TEST_F(AiWalk, AMidWalkRebindFlushesTheCapturedInstance) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this, 1, 0);
    m.set_i(a, Field::ain_script_inst_addr, 0xA);
    const int64_t later = node(kBody);
    // a later node's body rebinds a's instance (and its flags) mid-walk
    b.body[later] = [&](int64_t* status) {
        m.set_i(a, Field::ain_script_inst_addr, 0xB);
        m.set_i(a, Field::ain_focus_got, 0);
        *status = kUsActive;
        return 0;
    };
    ticks(root, {a, later});
    int64_t seen_addr = 0;
    b.on_focus = [&](int64_t, FocusHook which, int64_t keep) {
        if (which == FocusHook::Got) seen_addr = b.held_caps.at(keep).addr;
        return 0;
    };
    walk(root);
    ASSERT_EQ(focus_ops(b).size(), 1u);  // the flag as it was at the queue
    EXPECT_EQ(seen_addr, 0xA);
}

TEST_F(AiWalk, AHookGainedBetweenTheQueueAndTheFlushIsCalled) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);
    const int64_t later = node(kBody);
    b.body[later] = [&](int64_t* status) {
        for (const auto& [t, c] : b.held_caps)
            if (c.node == a) b.hooked.push_back(t);  // its class gains GotFocus
        *status = kUsActive;
        return 0;
    };
    ticks(root, {a, later});
    walk(root);
    const std::vector<Rec> f = focus_ops(b);
    ASSERT_EQ(f.size(), 1u);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Got));
}

TEST_F(AiWalk, ARowTheFlagsCannotDescribeTakesThePythonPath) {
    // A Plain kind with no PlainAI / PreprocessingAI isa bit (A2 review M4)
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);
    m.set_i(a, Field::ain_isa, 0);
    ticks(root, {a});
    walk(root);
    std::vector<Rec> f = focus_ops(b);
    ASSERT_EQ(f.size(), 2u);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Queue));
    EXPECT_EQ(f[1].arg, static_cast<int64_t>(FocusHook::Got));  // flag ASK
    EXPECT_EQ(f[1].index, b.next_capture - 1);
    // an instance Python found None: no entry, no latch
    const int64_t c = focus_leaf(*this);
    m.set_i(c, Field::ain_isa, 0);
    b.queue_answer[c] = -1;
    ticks(root, {c});
    const size_t start = b.log.size();
    walk(root);
    f = focus_ops(b, start);
    ASSERT_EQ(f.size(), 2u);  // c's Queue in the walk, a's departure at its end
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Queue));
    EXPECT_EQ(f[0].h, c);
    EXPECT_EQ(f[1].arg, static_cast<int64_t>(FocusHook::Lost));
    EXPECT_EQ(f[1].h, a);
    EXPECT_EQ(m.get_i(c, Field::ain_got_focus_called), 0);
}

TEST_F(AiWalk, AnOverriddenFocusVerdictTakesThePythonPath) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);
    b.overridden = {a};
    ticks(root, {a});
    walk(root);
    ticks(root, {});
    walk(root);
    const std::vector<Rec> f = focus_ops(b);
    ASSERT_EQ(f.size(), 3u);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Queue));
    EXPECT_EQ(f[1].arg, static_cast<int64_t>(FocusHook::Got));
    EXPECT_EQ(f[2].arg, static_cast<int64_t>(FocusHook::Lost));
}

TEST_F(AiWalk, AStaleDepartureVerdictIsDecidedAgainFirst) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);
    ticks(root, {a});
    walk(root);
    b.stale = {a};
    b.on_refresh = [&](int64_t h) {
        m.set_i(h, Field::ain_focus_lost, 1);  // its class gained LostFocus
        return 0;
    };
    ticks(root, {});
    const size_t start = b.log.size();
    walk(root);
    std::vector<Op> seen;
    for (size_t i = start; i < b.log.size(); ++i)
        if (b.log[i].op == Op::RefreshVerdict || b.log[i].op == Op::FocusHook)
            seen.push_back(b.log[i].op);
    EXPECT_EQ(seen, (std::vector<Op>{Op::RefreshVerdict, Op::FocusHook}));
}

// B1 re-review R-1: an instance override found once the stale verdict was
// decided again wins on that very edge (activation and focus alike).
TEST_F(AiWalk, AnOverrideFoundAfterARefreshWinsOnThatEdge) {
    const int64_t g = edged(0);
    b.stale = {g};
    b.on_refresh = [&](int64_t h) {
        b.overridden.push_back(h);
        return 0;
    };
    walk(g);
    EXPECT_EQ(b.count(Op::ActivationHook), 1u);

    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this);  // NONE flags
    ticks(root, {a});
    walk(root);
    b.overridden.clear();
    b.stale = {a};
    ticks(root, {});
    const size_t start = b.log.size();
    walk(root);
    const std::vector<Rec> f = focus_ops(b, start);
    ASSERT_EQ(f.size(), 1u);
    EXPECT_EQ(f[0].arg, static_cast<int64_t>(FocusHook::Lost));
}

TEST_F(AiWalk, ANodeReachedTwiceIsQueuedOnce) {
    const int64_t root = node(kBody);
    const int64_t a = focus_leaf(*this, 1, 0);
    ticks(root, {a, a});
    const int64_t taken = b.next_capture;
    walk(root);
    EXPECT_EQ(b.next_capture, taken + 1);
    EXPECT_EQ(focus_ops(b).size(), 1u);
}

TEST_F(AiWalk, ARollbackCutsTheQueueNativelyAndReleasesInOrder) {
    // Two entries cut by one rollback (`del _pending_got_focus[n:]`): the
    // tuples last first, each its instance and THEN its node (B2 review
    // M-1, M-2); with releases that could finalise, all through the op.
    b.quiet = false;
    const int64_t leaf = plain();
    with_script(leaf);
    b.plain_status[leaf] = kUsDone;     // the contained leaf ends: p folds to done
    const int64_t p = pre(leaf);
    const int64_t other = idle();
    const int64_t root = plist({p, other});
    const int64_t cap_p = b.next_capture, cap_leaf = cap_p + 1;
    EXPECT_EQ(walk(root, 0.0), kUsActive);
    EXPECT_EQ(status(p), kUsDone);
    EXPECT_EQ(pending_len(), 0u);
    const Rec* cut = nullptr;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin && !r.caps.empty()) cut = &r;
    ASSERT_NE(cut, nullptr);
    std::vector<std::pair<bool, int64_t>> got;
    for (const PinRef& x : cut->items) got.push_back({x.capture, x.h});
    EXPECT_EQ(got, (std::vector<std::pair<bool, int64_t>>{
                       {true, cap_leaf}, {false, leaf}, {true, cap_p}, {false, p}}));
    EXPECT_EQ(b.count(Op::FocusHook), 0u);
    EXPECT_EQ(m.get_i(p, Field::ain_got_focus_called), 0);
    EXPECT_EQ(m.get_i(leaf, Field::ain_got_focus_called), 0);
}

TEST_F(AiWalk, CapturesLeftByARaisingWalkGoAtTheNextResetInOrder) {
    // A walk that raised before its flush leaves its entries; the next root
    // walk's reset (`_pending_got_focus = []`) releases them, each instance
    // before its node; release_walk_state does the same.
    b.quiet = false;
    for (int round = 0; round < 2; ++round) {
        const int64_t root = node(kBody);
        const int64_t x = focus_leaf(*this);
        const int64_t y = focus_leaf(*this);
        b.body[root] = [this, x, y](int64_t*) {
            for (int64_t c : {x, y}) {
                int64_t st = 0;
                if (tick(m, b, c, 0.0, &st) < 0) return -1;
                b.pin_step();
            }
            return -1;  // raises after both were queued
        };
        const int64_t cx = b.next_capture, cy = cx + 1;
        int64_t status = 0;
        EXPECT_EQ(tick(m, b, root, 0.0, &status), -1);
        EXPECT_EQ(pending_len(), 2u);
        const size_t start = b.log.size();
        if (round == 0) {
            walk(node(kBody));  // the next root walk's reset
        } else {
            ASSERT_EQ(release_walk_state(b), 1);
        }
        EXPECT_EQ(pending_len(), 0u);
        std::vector<std::pair<bool, int64_t>> got;
        for (size_t i = start; i < b.log.size(); ++i)
            if (b.log[i].op == Op::Unpin && !b.log[i].caps.empty())
                for (const PinRef& p : b.log[i].items)
                    if (p.capture || p.h == x || p.h == y) got.push_back({p.capture, p.h});
        // y's tuple first; the reached / reached-all cuts release their own
        // holds first, in another unpin
        EXPECT_EQ(got, (std::vector<std::pair<bool, int64_t>>{
                           {true, cy}, {false, y}, {true, cx}, {false, x}}))
            << "round " << round;
        EXPECT_TRUE(b.held_caps.empty());
    }
}

TEST_F(AiWalk, TheFlushReleasesInPythonsOrder) {
    // pending = [(x, X), (y, Y)]: the list goes last first, y's tuple held
    // on by the loop variables, so X, x; then the loop variables: y, Y.
    b.quiet = false;
    const int64_t root = node(kBody);
    const int64_t x = focus_leaf(*this, 1, 0);
    const int64_t y = focus_leaf(*this, 1, 0);
    ticks(root, {x, y});
    const int64_t tx = b.next_capture, ty = tx + 1;
    walk(root);
    const Rec* last = nullptr;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin && !r.caps.empty()) last = &r;
    ASSERT_NE(last, nullptr);
    std::vector<std::pair<bool, int64_t>> got;
    for (const PinRef& p : last->items) got.push_back({p.capture, p.h});
    EXPECT_EQ(got, (std::vector<std::pair<bool, int64_t>>{
                       {true, tx}, {false, x}, {false, y}, {true, ty}}));
}

TEST_F(AiWalk, AQuietReleaseNeverOvertakesAnOpRelease) {
    // the first capture cannot be released quietly: the second follows it
    // through the op, though it could have been
    const int64_t root = node(kBody);
    const int64_t x = focus_leaf(*this, 1, 0);
    const int64_t y = focus_leaf(*this, 1, 0);
    ticks(root, {x, y});
    const int64_t tx = b.next_capture, ty = tx + 1;
    // y is the loop variables' entry: x's capture goes first; it may not
    // go quietly, y's might
    b.loud = {tx};
    walk(root);
    EXPECT_TRUE(b.released_quiet.empty());
    std::vector<int64_t> caps;
    for (const Rec& r : b.log)
        if (r.op == Op::Unpin) caps.insert(caps.end(), r.caps.begin(), r.caps.end());
    EXPECT_EQ(caps, (std::vector<int64_t>{tx, ty}));
}

TEST_F(AiWalk, LostFocusIsAnEntryOfItsOwn) {
    const int64_t a = focus_leaf(*this, 0, 1);
    m.set_i(a, Field::ain_has_focus, 1);
    m.set_i(a, Field::ain_got_focus_called, 1);
    ASSERT_EQ(lost_focus(m, b, a), 0) << error();
    ASSERT_EQ(focus_ops(b).size(), 1u);
    EXPECT_EQ(m.get_i(a, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(a, Field::ain_got_focus_called), 0);
    const int64_t n = focus_leaf(*this);
    m.set_i(n, Field::ain_has_focus, 1);
    const size_t start = b.log.size();
    ASSERT_EQ(lost_focus(m, b, n), 0) << error();
    EXPECT_TRUE(focus_ops(b, start).empty());
    EXPECT_EQ(m.get_i(n, Field::ain_has_focus), 0);
}

TEST_F(AiWalk, AGotFocusErrorStopsTheFlushAndReleasesEverything) {
    const int64_t root = node(kBody);
    const int64_t x = focus_leaf(*this, 1, 0);
    const int64_t y = focus_leaf(*this, 1, 0);
    ticks(root, {x, y});
    b.on_focus = [](int64_t, FocusHook, int64_t) { return -1; };
    int64_t status = 0;
    EXPECT_EQ(tick(m, b, root, 0.0, &status), -1);
    EXPECT_EQ(m.get_i(x, Field::ain_got_focus_called), 0);  // not latched
    EXPECT_EQ(m.get_i(y, Field::ain_got_focus_called), 0);
    EXPECT_TRUE(b.held_caps.empty());
}

// ── Stage 9+10 Task B4: THE TREE DETACH (ai_walk.h) ─────────────────────────

// A stock-kind node `h` made active in the tree, its hook `hook` (0: no
// Python hook).
void activate_row(AiWalk& t, int64_t h, int64_t hook = 0) {
    t.m.set_i(h, Field::ain_hook, hook);
    t.m.set_i(h, Field::ain_is_active_in_tree, 1);
}

// The ops of the log from `from` other than Unpin.
std::vector<Op> detach_ops(const FakeBridge& b, size_t from = 0) {
    return b.ops(from, Op::Unpin);
}

// Per node in GetAllAIsInTree order on the rows (self; `_ais` in list
// order; then `_contained_ai`): the departure where the row has focus, then
// the SetInactive edge; a gate's condition Deactivate before the LostFocus
// of the leaf below it; then the root's lists stored empty.
TEST_F(AiWalk, TheDetachRunsEachNodesDepartureThenItsEdgeInTreeOrder) {
    const int64_t leaf = focus_leaf(*this, 0, /*lost=*/1);
    activate_row(*this, leaf);
    m.set_i(leaf, Field::ain_has_focus, 1);
    m.set_i(leaf, Field::ain_got_focus_called, 1);
    const int64_t c = cond_row(1, /*on=*/0, /*off=*/1);
    m.set_i(c, Field::cond_active, 1);
    const int64_t gate = gated(leaf, {c});
    activate_row(*this, gate, /*hook=*/1);
    const int64_t second = focus_leaf(*this, 0, 1);  // has no focus: no LostFocus
    activate_row(*this, second);
    const int64_t root = plist({gate, second});
    activate_row(*this, root);
    set_active(root, {root, gate, leaf, second});
    m.set_ids(root, Field::ain_focused, {leaf});
    m.set_i(root, Field::ain_focused_set, 1);
    ASSERT_EQ(deactivate_tree(m, b, root), 0) << error();
    const std::vector<Op> want{Op::ConditionHook, Op::FocusHook, Op::StoreRootKeep,
                               Op::StoreRootKeep};
    EXPECT_EQ(detach_ops(b), want);
    EXPECT_EQ(b.log[0].h, c);
    EXPECT_EQ(b.log[0].arg, 0);
    for (const Rec& r : b.log)
        if (r.op == Op::FocusHook) {
            EXPECT_EQ(r.h, leaf);
            EXPECT_EQ(r.arg, static_cast<int64_t>(FocusHook::Lost));
        }
    for (int64_t h : {root, gate, leaf, second})
        EXPECT_EQ(m.get_i(h, Field::ain_is_active_in_tree), 0) << h;
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(leaf, Field::ain_got_focus_called), 0);
    EXPECT_EQ(m.get_i(c, Field::cond_active), 0);
    EXPECT_TRUE(m.ai_node(root)->ain_focused.empty());
    EXPECT_TRUE(m.ai_node(root)->ain_active.empty());
    EXPECT_EQ(m.get_i(root, Field::ain_focused_set), 1);
}

// No hook anywhere and the root's lists already set and empty: no op at all
// (the exit statement for the detach).
TEST_F(AiWalk, ADetachWithNoHooksMakesNoOp) {
    const int64_t leaf = focus_leaf(*this);
    activate_row(*this, leaf);
    m.set_i(leaf, Field::ain_has_focus, 1);
    const int64_t c = cond_row(1, 0, 0);
    const int64_t gate = gated(leaf, {c});
    activate_row(*this, gate, 1);
    const int64_t root = seq({gate});
    activate_row(*this, root);
    set_active(root, {});
    m.set_i(root, Field::ain_focused_set, 1);
    ASSERT_EQ(deactivate_tree(m, b, root), 0) << error();
    EXPECT_TRUE(b.log.empty());
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 0);
    EXPECT_EQ(m.get_i(gate, Field::ain_is_active_in_tree), 0);
}

// A node listed twice (a duplicate in `_ais`) is visited twice: its edges
// only once (the second visit finds no focus and no edge).
TEST_F(AiWalk, ADuplicateIsVisitedTwiceItsEdgesOnce) {
    const int64_t leaf = focus_leaf(*this, 0, 1);
    activate_row(*this, leaf);
    m.set_i(leaf, Field::ain_has_focus, 1);
    const int64_t root = seq({leaf, leaf});
    activate_row(*this, root);
    set_active(root, {});
    m.set_i(root, Field::ain_focused_set, 1);
    ASSERT_EQ(deactivate_tree(m, b, root), 0) << error();
    EXPECT_EQ(focus_ops(b).size(), 1u);
}

// A tree the rows cannot follow (a NotStock node under the root): the
// `tree_nodes` op lists it; a root whose GetAllAIsInTree is not callable
// (the op's 1) is left as it is, its lists unwritten.
TEST_F(AiWalk, ATreeTheRowsCannotFollowIsListedByTheOp) {
    const int64_t foreign = node(kBody);
    const int64_t hidden = focus_leaf(*this, 0, 1);
    m.set_i(hidden, Field::ain_has_focus, 1);
    const int64_t root = plist({foreign});
    activate_row(*this, root);
    b.tree_answer[root] = {root, foreign, hidden};
    ASSERT_EQ(deactivate_tree(m, b, root), 0) << error();
    std::vector<Op> got = detach_ops(b);
    ASSERT_GE(got.size(), 2u);
    EXPECT_EQ(got[0], Op::TreeNodes);
    EXPECT_EQ(got[1], Op::FocusHook);
    EXPECT_EQ(m.get_i(root, Field::ain_is_active_in_tree), 0);
    EXPECT_EQ(m.get_i(hidden, Field::ain_has_focus), 0);
    // not callable: nothing more
    const int64_t other = plist({node(kBody)});
    activate_row(*this, other);
    const size_t start = b.log.size();
    ASSERT_EQ(deactivate_tree(m, b, other), 0) << error();
    EXPECT_EQ(detach_ops(b, start), (std::vector<Op>{Op::TreeNodes}));
    EXPECT_EQ(m.get_i(other, Field::ain_is_active_in_tree), 1);
    EXPECT_EQ(m.get_i(other, Field::ain_active_set), 0);
}

// A cyclic tree fails with the depth error before any hook runs.
TEST_F(AiWalk, ACyclicTreeFailsWithTheDepthErrorBeforeAnyHook) {
    const int64_t leaf = focus_leaf(*this, 0, 1);
    m.set_i(leaf, Field::ain_has_focus, 1);
    const int64_t root = seq({leaf});
    append(root, root);
    EXPECT_EQ(deactivate_tree(m, b, root), -1);
    EXPECT_STREQ(error(), kDepthError);
    EXPECT_TRUE(b.log.empty());
    EXPECT_EQ(m.get_i(leaf, Field::ain_has_focus), 1);
}

// The pins (THE PINS): the list's entries are released at the loop's end,
// last first, the last kept (the loop variable) until after the root lists'
// stores.
TEST_F(AiWalk, TheDetachReleasesTheListThenTheListsThenTheLastNode) {
    const int64_t a = focus_leaf(*this, 0, 1);
    m.set_i(a, Field::ain_has_focus, 1);
    const int64_t x = plain();
    const int64_t y = plain();
    const int64_t root = seq({a, x, y});
    m.set_i(root, Field::ain_focused_set, 1);
    m.set_ids(root, Field::ain_active, {a});
    m.set_i(root, Field::ain_active_set, 1);
    ASSERT_EQ(deactivate_tree(m, b, root), 0) << error();
    // ops: LostFocus (pins all four), the list's unpin, StoreRootKeep
    // (active), the last node's unpin
    std::vector<Rec> unpins;
    std::vector<Op> order;
    for (const Rec& r : b.log) {
        order.push_back(r.op);
        if (r.op == Op::Unpin) unpins.push_back(r);
    }
    EXPECT_EQ(order, (std::vector<Op>{Op::FocusHook, Op::Unpin, Op::StoreRootKeep, Op::Unpin}));
    ASSERT_EQ(unpins.size(), 2u);
    EXPECT_EQ(unpins[0].hs, (std::vector<int64_t>{x, a, root}));
    EXPECT_EQ(unpins[1].hs, (std::vector<int64_t>{y}));
}

// An error in a LostFocus: the list goes (last first), then the node the
// loop stopped at (`node`), then the previous one (`set_inactive`'s); no
// list is stored.
TEST_F(AiWalk, AnErrorInALostFocusKeepsThatNodeThenThePreviousOne) {
    const int64_t p = plain();
    const int64_t a = focus_leaf(*this, 0, 1);
    m.set_i(a, Field::ain_has_focus, 1);
    const int64_t z = plain();
    const int64_t root = seq({p, a, z});
    m.set_i(root, Field::ain_focused_set, 1);
    m.set_ids(root, Field::ain_active, {a});
    m.set_i(root, Field::ain_active_set, 1);
    b.on_focus = [](int64_t, FocusHook, int64_t) { return -1; };
    EXPECT_EQ(deactivate_tree(m, b, root), -1);
    std::vector<Op> order;
    for (const Rec& r : b.log) order.push_back(r.op);
    EXPECT_EQ(order, (std::vector<Op>{Op::FocusHook, Op::Unpin}));
    EXPECT_EQ(b.log.back().hs, (std::vector<int64_t>{z, root, a, p}));
    EXPECT_EQ(m.get_i(root, Field::ain_active_set), 1);
    EXPECT_FALSE(m.ai_node(root)->ain_active.empty());
}

// An error in a SetInactive edge (a hook-2 node's `_on_deactivated`): only
// that node outlives the list.
TEST_F(AiWalk, AnErrorInASetInactiveKeepsOnlyThatNode) {
    const int64_t p = plain();
    activate_row(*this, p);
    const int64_t f = plain();
    activate_row(*this, f, /*hook=*/2);
    const int64_t z = plain();
    const int64_t root = seq({p, f, z});
    b.on_hook = [](int64_t, bool) { return -1; };
    EXPECT_EQ(deactivate_tree(m, b, root), -1);
    std::vector<Op> order;
    for (const Rec& r : b.log) order.push_back(r.op);
    EXPECT_EQ(order, (std::vector<Op>{Op::ActivationHook, Op::Unpin}));
    EXPECT_EQ(b.log.back().hs, (std::vector<int64_t>{z, p, root, f}));
    EXPECT_EQ(m.get_i(z, Field::ain_is_active_in_tree), 0);  // never activated anyway
}

// Within one node: its LostFocus before its SetInactive edge's hook
// (Warp.LostFocus re-enables collisions before the node goes inactive).
TEST_F(AiWalk, ANodesDepartureRunsBeforeItsOwnEdge) {
    const int64_t leaf = focus_leaf(*this, 0, 1);
    activate_row(*this, leaf, /*hook=*/2);
    m.set_i(leaf, Field::ain_has_focus, 1);
    m.set_i(leaf, Field::ain_focused_set, 1);
    m.set_i(leaf, Field::ain_active_set, 1);
    ASSERT_EQ(deactivate_tree(m, b, leaf), 0) << error();
    EXPECT_EQ(detach_ops(b), (std::vector<Op>{Op::FocusHook, Op::ActivationHook}));
}
