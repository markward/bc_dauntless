// The AI walk's core (native App layer Stage 5c Tasks 5-8) -- see ai_walk.h.
//
// THE REFERENCE was the frozen oracle, tests/helpers/ai_walker_oracle.py
// (retired at native App layer Stage 7c's close; the walk is held to the
// vectors it recorded, tests/fixtures/ai_walk_vectors/):
// `_tick_ai_python`, `_dispatch_ai`, `_reconcile_focus`,
// `_flush_pending_got_focus`, `_reconcile_active`, `release_root_scratch`;
// (Task 6) `_tick_plain`, `_tick_preprocessing`, `_tick_builder`,
// `_retain_subtree_focus` and `_queue_got_focus`'s latch test; (Task 7)
// `_tick_priority_list`, `_dispatch_priority_child` with its rollback,
// `_tick_sequence` with `_wrap_or_finish`, `_tick_random`,
// `_tick_conditional`, `_refresh_conditional_status_python`,
// `_condition_statuses_python`, `_any_condition_python` and
// `_eval_conditional_python`'s hit test. Each step names the statement it
// stands for. No Python include path: every Python arm is a Bridge op.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/ai_walk.h"

#include <algorithm>
#include <limits>
#include <memory>
#include <stdexcept>
#include <utility>

namespace dauntless::combat::ai_walk {
namespace {

// A handle a frame holds (a Python frame's local, or a loaded list's item
// while its loop runs), and whether a bridge op pinned it (P3). `version` !=
// 0: not the node `h` but its child list of that `ain_ais_version` (a
// loop's iterator, R7; Stage 7c §5.3).
struct Held {
    int64_t h;
    bool pinned;
    int64_t version = 0;
};

// A walk-state list (`_reached_this_tick` / `_reached_this_tick_all`): its
// handles in order, how many leading ones are pinned (pins are taken in
// bulk at an op's entry and the list only grows at its end between ops, so
// the pinned ones are always a prefix), how many running reconcilers hold
// it as their `reached` argument, and whether a root walk replaced it as
// the current list while one did (P1).
struct HList {
    std::vector<int64_t> v;
    size_t pinned = 0;
    int users = 0;
    bool retired = false;
};

// A live PreprocessingAI visit (THE VISIT LOCALS, ai_walk.h): its node, and
// whether the bridge holds its `inst` / `method` record.
struct Visit {
    int64_t node;
    bool captured;
};

// A condition-status key in the making (`args`): the statuses, each the
// Condition row's int (Stage 7c Task 3: the row always holds it).
struct KeyBuf {
    std::vector<int64_t> key;
};

// A pending GotFocus (`_pending_got_focus`'s `(node, inst)`; Stage 9+10
// Task B2, THE FOCUS EDGES): the node, its focus instance's capture token,
// the instance's GotFocus flag as it was at the queue (METHOD_*; ASK for
// an entry Python queued), and whether the bridge pinned the node (the
// tuple's hold on it, THE PINS: so a cut releases each entry's instance
// and THEN its node, as the tuple's dealloc did; B2 review M-1).
struct Pending {
    int64_t node;
    int64_t keep;
    int64_t flag;
    bool pinned = false;
};

struct State {
    long depth = 0;                    // `_focus_depth`
    int64_t ooa_ship = -1;             // `_ooa_cache[0]` (-1: None)
    bool ooa_dead = false;             // `_ooa_cache[1]`
    HList* reached = nullptr;          // `_reached_this_tick`
    HList* all = nullptr;              // `_reached_this_tick_all` (+ its ids)
    std::vector<HList*> retired;       // replaced while a reconciler held them
    std::vector<HList*> pool;          // emptied lists for reuse (never freed)
    std::vector<Held> frames;          // every running frame's held handles
    std::vector<Visit> visits;         // live PreprocessingAI visits, outermost first
    std::vector<Pending> pending;      // `_pending_got_focus` (THE FOCUS EDGES)
    // Warm release batches (B2 review N-6): a stack, as a release's op may
    // run a walk that releases too.
    std::vector<std::unique_ptr<std::vector<PinRef>>> batches;  // stable addresses
    size_t batches_used = 0;
    size_t captured = 0;               // how many of them (a prefix) are captured
    double min_due = std::numeric_limits<double>::infinity();
    // Scratch reused across walks (no allocation once warm; Task 6 review
    // n5): `_retain_subtree_focus`'s stack and finds, which no op runs
    // between; and a stack of key buffers, one per evaluation in progress
    // (an EvalFunc may walk a tree that evaluates).
    std::vector<int64_t> retain_stack, retain_found;
    std::vector<int64_t> tree_scratch;  // the tree detach's node list (no op runs while used)
    std::vector<std::unique_ptr<KeyBuf>> keys;
    size_t keys_used = 0;
    Counts counts;
    uint64_t total_ops = 0;
    const char* error = "";
};

State& st() {
    static State s;
    if (s.reached == nullptr) {
        s.reached = new HList();
        s.all = new HList();
    }
    return s;
}

// One op counted (the public note_op, declared in ai_walk.h, is this).
void count_op(Op op) {
    State& s = st();
    ++s.counts.ops[static_cast<size_t>(op)];
    ++s.total_ops;
}

int fail(const char* what) {
    st().error = what;
    return -1;
}

bool contains(const std::vector<int64_t>& v, int64_t h) {
    return std::find(v.begin(), v.end(), h) != v.end();
}

// One `unpin` op releasing visit `visit`'s record (-1: none), then `items`.
int unpin(Bridge& b, const std::vector<PinRef>& items, int64_t visit = -1) {
    if (items.empty() && visit == -1) return 0;
    note_op(Op::Unpin);
    return b.unpin(items, visit);
}

// Stage 9+10 Task B2: `order` released in that order (THE FOCUS EDGES'
// releases): a capture through `release_capture_quiet` while it cannot
// finalise its instance and nothing before it went to the op; the rest,
// in order, through one `unpin` op.
// A warm batch from the stack (no allocation once warm), handed back by
// the Batch's destructor, emptied.
struct Batch {
    std::vector<PinRef>& v;
    Batch() : v(take()) {}
    ~Batch() {
        v.clear();
        --st().batches_used;
    }
    Batch(const Batch&) = delete;
    Batch& operator=(const Batch&) = delete;
    static std::vector<PinRef>& take() {
        State& s = st();
        if (s.batches_used == s.batches.size())
            s.batches.push_back(std::make_unique<std::vector<PinRef>>());
        return *s.batches[s.batches_used++];
    }
};

int release_in_order(Bridge& b, const std::vector<PinRef>& order) {
    Batch drop;
    for (const PinRef& p : order) {
        if (p.capture && drop.v.empty() && b.release_capture_quiet(p.h)) continue;
        drop.v.push_back(p);
    }
    return unpin(b, drop.v);
}

// `del _pending_got_focus[n:]`: the cut tuples released last first, each
// its instance (the capture) and then its node (where pinned: THE PINS; B2
// review M-1).
int cut_pending(Bridge& b, size_t n) {
    State& s = st();
    if (s.pending.size() <= n) return 0;
    Batch order;
    for (size_t i = s.pending.size(); i > n; --i) {
        const Pending& e = s.pending[i - 1];
        order.v.push_back({e.keep, 0, true});
        if (e.pinned) order.v.push_back({e.node});
    }
    s.pending.resize(n);
    return release_in_order(b, order.v);
}

// The pinned items of l.v[from:], last first (a list dealloc's and `del
// l[n:]`'s order), into *out; then l.v cut to `from`.
void cut(HList& l, size_t from, std::vector<PinRef>* out) {
    if (from >= l.v.size()) return;
    for (size_t i = std::min(l.pinned, l.v.size()); i > from; --i)
        out->push_back({l.v[i - 1]});
    l.v.resize(from);
    l.pinned = std::min(l.pinned, from);
}

HList* take_list() {
    State& s = st();
    if (s.pool.empty()) return new HList();
    HList* l = s.pool.back();
    s.pool.pop_back();
    return l;
}

// `<global> = []` (STORE_GLOBAL: the new list stored, then the old one
// released): emptied in place when no reconciler holds it, else retired (the
// reconciler keeps it) and replaced (P1).
int reset_list(Bridge& b, HList*& cur) {
    if (cur->users == 0) {
        std::vector<PinRef> drop;
        cut(*cur, 0, &drop);
        return unpin(b, drop);
    }
    cur->retired = true;
    st().retired.push_back(cur);
    cur = take_list();
    return 0;
}

void use(HList* l) { ++l->users; }

// A reconciler's `reached` argument released at its return: a retired list
// nobody holds any more goes, its pinned items with it.
int unuse(Bridge& b, HList* l) {
    if (--l->users > 0 || !l->retired) return 0;
    State& s = st();
    s.retired.erase(std::find(s.retired.begin(), s.retired.end(), l));
    l->retired = false;
    std::vector<PinRef> drop;
    cut(*l, 0, &drop);
    s.pool.push_back(l);
    return unpin(b, drop);
}

void hold(int64_t h) { st().frames.push_back({h, false, 0}); }

// A loop's iterator over node `h`'s child list of version `version` (R7).
void hold_list(int64_t h, int64_t version) { st().frames.push_back({h, false, version}); }

PinRef pin_ref(const Held& e) { return {e.h, e.version}; }

// Frame entries [from, to) released (pinned ones through unpin, in the
// given order) and erased; `to` is the top of the stack.
int release_frames(Bridge& b, size_t from, bool last_first) {
    State& s = st();
    std::vector<PinRef> drop;
    if (last_first) {
        for (size_t i = s.frames.size(); i > from; --i)
            if (s.frames[i - 1].pinned) drop.push_back(pin_ref(s.frames[i - 1]));
    } else {
        for (size_t i = from; i < s.frames.size(); ++i)
            if (s.frames[i].pinned) drop.push_back(pin_ref(s.frames[i]));
    }
    s.frames.resize(from);
    return unpin(b, drop);
}

// `local = h` for the local in frame entry `slot` (STORE_FAST: the new
// value stored, then the old one released).
int rebind(Bridge& b, size_t slot, int64_t h) {
    State& s = st();
    const Held old = s.frames[slot];
    s.frames[slot] = {h, false, 0};
    if (!old.pinned) return 0;
    return unpin(b, {pin_ref(old)});
}

// Frame entry `slot` released and erased (a loop's iterator at its
// exhaustion, with the frame's later locals kept).
int drop_slot(Bridge& b, size_t slot) {
    State& s = st();
    const Held old = s.frames[slot];
    s.frames.erase(s.frames.begin() + static_cast<std::ptrdiff_t>(slot));
    if (!old.pinned) return 0;
    return unpin(b, {pin_ref(old)});
}

// A loaded list's loop has ended at [base, top): the iterator, and with it
// its hold on every item, goes (last first); with `keep_last` the loop
// variable keeps the last item, at frames[base]. Our design: an item the
// reconciler's `reached` list also holds needs no loop-variable hold of its
// own (that list outlives the frame).
int end_loop(Bridge& b, size_t base, bool keep_last) {
    State& s = st();
    const size_t n = s.frames.size() - base;
    if (n == 0) return 0;
    if (!keep_last) return release_frames(b, base, /*last_first=*/true);
    const Held last = s.frames.back();
    s.frames.pop_back();
    const int r = release_frames(b, base, /*last_first=*/true);
    s.frames.push_back(last);
    return r;
}

// `_ooa_cache`'s verdict for Object row `ship` (R12): not a
// DamageableObject is alive; else IsDying (`_dying`, or `_life_time` below
// the threshold) or IsDead.
bool out_of_action(const Mirror& m, int64_t ship) {
    const ObjectRow* o = m.object(ship);
    if (o == nullptr || o->is_damageable == 0) return false;
    return o->_dying != 0 || o->_life_time < kDyingThreshold || o->_dead != 0;
}

int kind_body(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status);
void note_kind_run(NodeKind kind);
void reached_push(int64_t node);

// `_dispatch_ai`'s body.
int dispatch(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    State& s = st();
    // if ai is None: return US_DONE
    if (node == -1) {
        *status = kUsDone;
        return 0;
    }
    // ship = ai.GetShip() if hasattr(ai, "GetShip") else None: the row's
    // ain_ship; the TEST-ONLY observer stands where the call was (P6).
    if (b.observing()) {
        note_op(Op::ObserveRoot);
        if (b.observe_root(node) < 0) return -1;
    }
    const AiNodeRow* row = m.ai_node(node);
    if (row == nullptr) return fail("aitree: the AI walk reached a stale AiNode handle");
    int64_t ship = row->ain_ship;
    if (ship >= 0 && m.object(ship) == nullptr) ship = -1;  // a freed row reads None
    if (ship == kRefUnrepresentable) {
        // P8: no Object row, so not a DamageableObject: alive. The slot
        // cannot name it, so it is emptied; counted.
        ++s.counts.death_checks;
        s.ooa_ship = -1;
        s.ooa_dead = false;
    } else if (ship >= 0) {
        // if _ooa_cache[0] is ship: if _ooa_cache[1]: return US_DONE
        if (s.ooa_ship == ship) {
            if (s.ooa_dead) {
                *status = kUsDone;
                return 0;
            }
        } else {
            // _dead = _out_of_action(ship); _ooa_cache[:] = ship, _dead
            const bool dead = out_of_action(m, ship);
            ++s.counts.death_checks;
            s.ooa_ship = ship;
            s.ooa_dead = dead;
            if (dead) {
                *status = kUsDone;
                return 0;
            }
        }
    }
    // if node_id not in _reached_this_tick_all_ids: add, append
    if (!contains(s.all->v, node)) s.all->v.push_back(node);
    // handler = <the kind>; NotStock: `_DISPATCH_BY_TYPE` (P7, P19)
    const auto kind = static_cast<NodeKind>(row->ain_kind & 7);
    if (kind == NodeKind::NotStock) {
        note_op(Op::Foreign);
        return b.foreign(node, gt, status);
    }
    // if _AI_BREAKDOWN is not None: return _timed_dispatch(handler, ...)
    if (b.breakdown()) {
        note_op(Op::Timed);
        return b.timed(node, kind, gt, status);
    }
    // return handler(ai, game_time): every stock kind's body is the core's
    // (Tasks 6-7)
    return kind_body(m, b, node, kind, gt, status);
}

// R10 (Task 8): `getattr(root_ai, <name>, ())` read from the root's row
// (an unset list reads empty), each member held by this frame as the fresh
// list's iteration holds it. -1 for a stale root.
int load_root_list(const Mirror& m, int64_t root, RootList which) {
    const AiNodeRow* r = m.ai_node(root);
    if (r == nullptr) return fail("aitree: the AI walk's root end reached a stale AiNode handle");
    const bool focused = which == RootList::Focused;
    if ((focused ? r->ain_focused_set : r->ain_active_set) == 0) return 0;
    for (int64_t h : focused ? r->ain_focused : r->ain_active) hold(h);
    return 0;
}

// R10 (Task 8): `root_ai.<name> = list(reached)`. The row as it is NOW (a
// LostFocus or activation hook may have rewritten it) against `reached`:
// set and equal, nothing is written and nothing asked; else the row takes
// the list and `store_root_keep` replaces the keep (P20). Our design: the
// list only changes on an arrival or a departure, both edges.
int store_root_list(Mirror& m, Bridge& b, int64_t root, RootList which,
                    const std::vector<int64_t>& reached) {
    const AiNodeRow* r = m.ai_node(root);
    if (r == nullptr) return fail("aitree: the AI walk's root end reached a stale AiNode handle");
    const bool focused = which == RootList::Focused;
    if ((focused ? r->ain_focused_set : r->ain_active_set) != 0 &&
        (focused ? r->ain_focused : r->ain_active) == reached)
        return 0;
    try {
        m.set_ids(root, focused ? Field::ain_focused : Field::ain_active, reached);
        m.set_i(root, focused ? Field::ain_focused_set : Field::ain_active_set, 1);
    } catch (const std::exception&) {
        return fail("aitree: the AI walk could not store a root list");
    }
    note_op(Op::StoreRootKeep);
    return b.store_root_keep(root, which);
}

int lost_focus_body(Mirror& m, Bridge& b, int64_t node);

// `_reconcile_focus(root_ai, _reached_this_tick)`'s body.
int reconcile_focus(Mirror& m, Bridge& b, int64_t root) {
    State& s = st();
    ++s.counts.reconcile[0];
    HList* reached = s.reached;  // the argument, bound as the statement starts
    use(reached);
    const size_t base = s.frames.size();
    // for node in getattr(root_ai, "_focused_preprocessors", ()):
    int r = load_root_list(m, root, RootList::Focused);
    const size_t n = s.frames.size() - base;
    //     if id(node) not in reached_ids: _dispatch_lost_focus(node)
    for (size_t i = 0; r == 0 && i < n; ++i) {
        const int64_t h = s.frames[base + i].h;
        if (!contains(reached->v, h)) r = lost_focus_body(m, b, h);
    }
    if (r == 0 && n > 0) r = end_loop(b, base, !contains(reached->v, s.frames.back().h));
    // root_ai._focused_preprocessors = list(reached)
    if (r == 0) r = store_root_list(m, b, root, RootList::Focused, reached->v);
    // return: the locals go in co_varnames order (root_ai, reached,
    // reached_ids, node): `reached`, then the loop variable
    const int r2 = unuse(b, reached);
    const int r1 = release_frames(b, base, /*last_first=*/false);
    return (r < 0 || r1 < 0 || r2 < 0) ? -1 : 0;
}

// ain_isa bits (native_combat._ain_isa: bit k-1 for handler kind k):
// PlainAI (kind 1), ConditionalAI (kind 5), PreprocessingAI (kind 6).
constexpr int64_t kIsaPlain = int64_t{1} << 0;
constexpr int64_t kIsaConditional = int64_t{1} << 4;
constexpr int64_t kIsaPreprocessing = int64_t{1} << 5;
constexpr const char* kStaleCondition =
    "aitree: the AI walk reached a stale Condition handle";
constexpr int64_t kMethodNone = 0;  // native_combat.METHOD_NONE
constexpr int64_t kMethodAsk = 2;   // native_combat.METHOD_ASK
int bad_ref(Bridge& b, int64_t node, Field field);

// Stage 9+10 Task B1: may row `h`'s verdict `v` be trusted to SKIP a Python
// call? 1 yes (Current); 2 its class changed and the `refresh_verdict` op
// decided it again (A3 review M5): the caller re-reads the row; 0 the
// object's own instance dict overrides the hook: the caller takes the
// Python path (B1 review M-1). -1 an op failed. After the refresh the state
// is asked once more, so an override present then still wins on this very
// edge (B1 re-review R-1).
int trust(Bridge& b, int64_t h, Verdict v, bool on) {
    switch (b.verdict_state(h, v, on)) {
        case VerdictState::Current: return 1;
        case VerdictState::Override: return 0;
        case VerdictState::Stale: break;
    }
    note_op(Op::RefreshVerdict);
    if (b.refresh_verdict(h) < 0) return -1;
    return b.verdict_state(h, v, on) == VerdictState::Override ? 0 : 2;
}

// Stage 9+10 Task B2 (THE FOCUS EDGES): the row's say on the node's focus
// instance (`_script_instance` when not None, else
// `_preprocessing_instance`): 1 one is set, 0 none, -1 the row cannot say
// (no PlainAI / PreprocessingAI isa bit: A2 review M4).
int focus_present(const AiNodeRow& r) {
    const bool plain = (r.ain_isa & kIsaPlain) != 0;
    const bool pre = (r.ain_isa & kIsaPreprocessing) != 0;
    if (!plain && !pre) return -1;
    if (plain && r.ain_script_inst_set != 0) return 1;
    if (pre && r.ain_pre_inst_set != 0) return 1;
    return 0;
}

}  // namespace

// `cond.SetActive()` / `cond.SetInactive()`'s stock body `body` (0
// TGCondition's, 1 ConditionScript's) on the row (Stage 9+10 Task B1).
int condition_body(Mirror& m, Bridge& b, int64_t cond, bool on, int body) {
    if (m.condition(cond) == nullptr) return fail(kStaleCondition);
    if (body == 1 && b.verdict_state(cond, Verdict::CondSuper, on) != VerdictState::Current) {
        // ConditionScript's `super().SetActive()`, its target not
        // TGCondition's own: made in Python (B1 review I-1)
        note_op(Op::ConditionSuper);
        if (b.condition_super(cond, on) < 0) return -1;
        if (m.condition(cond) == nullptr) return fail(kStaleCondition);
    } else {
        // self._active = True / False   (TGCondition's whole body)
        try {
            m.set_i(cond, Field::cond_active, on ? 1 : 0);
        } catch (const std::exception&) {
            return fail("aitree: the AI walk could not store a condition's _active");
        }
    }
    if (body != 1) return 0;
    // ConditionScript's: inst = self._instance; hook = getattr(inst,
    // "Activate" | "Deactivate", None) if inst else None; if callable(hook):
    // the call. The row proves "nothing to call" when there is no instance
    // (`if inst` on None), or when its class has no such method (NONE) and
    // is unchanged since that was decided; anything else is the op.
    const ConditionRow* r = m.condition(cond);
    if (r->cond_inst_set == 0) return 0;
    if ((on ? r->cond_inst_activate : r->cond_inst_deactivate) == kMethodNone) {
        const int t = trust(b, cond, Verdict::CondInstance, on);
        if (t < 0) return -1;
        if (t != 0) {
            r = m.condition(cond);  // an op may have run Python
            if (r == nullptr) return fail(kStaleCondition);
            if (r->cond_inst_set == 0 ||
                (on ? r->cond_inst_activate : r->cond_inst_deactivate) == kMethodNone)
                return 0;
        }
    }
    note_op(Op::ConditionHook);
    return b.condition_hook(cond, on);
}

// `cond.SetActive()` / `cond.SetInactive()` (Stage 9+10 Task B1): the
// class's own method through Python (cond_hook 2), else its stock body.
int condition_set_active(Mirror& m, Bridge& b, int64_t cond, bool on) {
    const ConditionRow* r = m.condition(cond);
    if (r == nullptr) return fail(kStaleCondition);
    int64_t hook = r->cond_hook;
    if (hook == 0 || hook == 1) {
        const int t = trust(b, cond, Verdict::CondHook, on);
        if (t < 0) return -1;
        if (t == 0) {
            hook = 2;  // its own instance-dict SetActive: Python
        } else {
            r = m.condition(cond);
            if (r == nullptr) return fail(kStaleCondition);
            hook = r->cond_hook;
        }
    }
    if (hook == 0 || hook == 1)
        return condition_body(m, b, cond, on, static_cast<int>(hook));
    note_op(Op::ConditionActivate);
    return b.condition_activate(cond, on);
}

namespace {

// ConditionalAI's `_on_activated` / `_on_deactivated` (Stage 9+10 Task B1):
// `for cond in self._conditions: cond.SetActive()` (SetInactive). The list
// is read once, at the loop's start (Python iterated the tuple the read
// returned), each member held as that tuple held it (THE PINS: released
// where the loop and then the frame let go). A member the row cannot name
// raises through bad_ref at its place (P7, as the evaluation's reads).
int conditions_edge(Mirror& m, Bridge& b, int64_t node, bool on) {
    State& s = st();
    const AiNodeRow* row = m.ai_node(node);
    if (row == nullptr) return fail("aitree: the AI walk's activation reached a stale AiNode handle");
    const size_t base = s.frames.size();
    for (int64_t c : row->ain_conditions) hold(c);  // no row pointer kept past here
    const size_t n = s.frames.size() - base;
    int r = 0;
    size_t at = n;  // where the loop stopped on an error
    for (size_t i = 0; i < n; ++i) {
        const int64_t c = s.frames[base + i].h;
        r = c < 0 ? bad_ref(b, node, Field::ain_conditions) : condition_set_active(m, b, c, on);
        if (r < 0) {
            at = i;
            break;
        }
    }
    // the loop's end (its iterator, then the tuple, last first), `cond`
    // kept: the last member, or on an error the one the loop stopped at;
    // then the frame's return releases `cond`
    if (at < n && at + 1 < n) {
        const Held stopped = s.frames[base + at];
        s.frames.erase(s.frames.begin() + static_cast<std::ptrdiff_t>(base + at));
        s.frames.push_back(stopped);
    }
    const int r1 = n > 0 ? end_loop(b, base, /*keep_last=*/true) : 0;
    const int r2 = release_frames(b, base, /*last_first=*/false);
    return (r < 0 || r1 < 0 || r2 < 0) ? -1 : 0;
}

// `node.SetActive()` / `node.SetInactive()`: the stock body on the row
// (5a Task 6c); on an edge only, the hook (Stage 9+10 Task B1, spec §5.2
// B-E1/E3): `ain_hook` 0 (ArtificialIntelligence's empty hooks) nothing; 1
// (ConditionalAI's, trusted only on a row with the ConditionalAI isa bit,
// A2 review M4) the condition loop here; 2, or a verdict its class no
// longer matches once decided again, `activation_hook` (Python's own
// method lookup).
int activation(Mirror& m, Bridge& b, int64_t h, bool activate) {
    State& s = st();
    const AiNodeRow* row = m.ai_node(h);
    if (row == nullptr) return fail("aitree: the AI walk's activation reached a stale AiNode handle");
    // if [not] self._is_active_in_tree: return
    if ((row->ain_is_active_in_tree != 0) == activate) {
        ++s.counts.no_edge_tests;
        return 0;
    }
    // self._is_active_in_tree = True / False
    try {
        m.set_i(h, Field::ain_is_active_in_tree, activate ? 1 : 0);
    } catch (const std::exception&) {
        return fail("aitree: the AI walk could not store _is_active_in_tree");
    }
    // self._on_activated() / self._on_deactivated()
    auto hook_of = [](const AiNodeRow& r) -> int64_t {
        if (r.ain_hook == 1 && (r.ain_isa & kIsaConditional) == 0) return 2;
        return r.ain_hook == 0 || r.ain_hook == 1 ? r.ain_hook : 2;
    };
    int64_t hook = hook_of(*row);
    if (hook != 2) {
        const int t = trust(b, h, Verdict::NodeHook, activate);
        if (t < 0) return -1;
        if (t == 0) {
            hook = 2;  // its own instance-dict hook: Python
        } else {
            row = m.ai_node(h);  // an op may have run Python
            if (row == nullptr)
                return fail("aitree: the AI walk's activation reached a stale AiNode handle");
            hook = hook_of(*row);
        }
    }
    if (hook == 0) return 0;
    if (hook == 1) return conditions_edge(m, b, h, activate);
    note_op(Op::ActivationHook);
    return b.activation_hook(h, activate);
}

// `_reconcile_active(root_ai, _reached_this_tick_all)`'s body.
int reconcile_active(Mirror& m, Bridge& b, int64_t root) {
    State& s = st();
    ++s.counts.reconcile[2];
    HList* reached = s.all;  // the argument, bound as the statement starts
    use(reached);
    const size_t base = s.frames.size();
    // for node in getattr(root_ai, "_active_nodes", ()):
    int r = load_root_list(m, root, RootList::Active);
    const size_t n = s.frames.size() - base;
    //     if id(node) not in reached_ids: node.SetInactive()
    for (size_t i = 0; r == 0 && i < n; ++i) {
        const int64_t h = s.frames[base + i].h;
        if (!contains(reached->v, h)) r = activation(m, b, h, /*activate=*/false);
    }
    if (r == 0 && n > 0) r = end_loop(b, base, !contains(reached->v, s.frames.back().h));
    // for node in reached: node.SetActive()   (the list read live; the
    // first iteration rebinds `node`, releasing the first loop's last item)
    for (size_t i = 0; r == 0 && i < reached->v.size(); ++i) {
        if (i == 0 && s.frames.size() > base) r = release_frames(b, base, false);
        if (r == 0) r = activation(m, b, reached->v[i], /*activate=*/true);
    }
    // root_ai._active_nodes = list(reached)
    if (r == 0) r = store_root_list(m, b, root, RootList::Active, reached->v);
    // return: `reached`, then the loop variable (co_varnames order)
    const int r2 = unuse(b, reached);
    const int r1 = release_frames(b, base, /*last_first=*/false);
    return (r < 0 || r1 < 0 || r2 < 0) ? -1 : 0;
}

// `if is_root:` the walk state reset, field by field in the oracle's
// order (the slot's ship, reached, reached-all and its ids, pending).
int root_reset(Bridge& b) {
    State& s = st();
    s.ooa_ship = -1;
    s.ooa_dead = false;
    if (reset_list(b, s.reached) < 0) return -1;
    if (reset_list(b, s.all) < 0) return -1;
    return cut_pending(b, 0);
}

// A kind's run (aitree_walk_counts).
void note_kind_run(NodeKind kind) {
    const auto i = static_cast<size_t>(kind);
    if (i < 8) ++st().counts.kind_runs[i];
}

// `_reached_this_tick.append(node)`.
void reached_push(int64_t node) { st().reached->v.push_back(node); }

// ── THE LEAF KINDS (Task 6, plan P11; our design) ───────────────────────────

constexpr const char* kStale = "aitree: the AI walk reached a stale AiNode handle";

// ain_isa bits (mirror.h: bit k-1 for stock kind k) of the classes whose
// `_contained_ai` / `_ais` are mirrored descriptors: ConditionalAI and
// PreprocessingAI (BuilderAI subclasses it); PriorityListAI, SequenceAI,
// RandomAI.
constexpr int64_t kIsaContained = (int64_t{1} << 4) | (int64_t{1} << 5);
constexpr int64_t kIsaAis = (int64_t{1} << 1) | (int64_t{1} << 2) | (int64_t{1} << 3);

int set_row(Mirror& m, int64_t h, Field f, int64_t v) {
    try {
        m.set_i(h, f, v);
    } catch (const std::exception&) {
        return fail("aitree: the AI walk could not write an AiNode row");
    }
    return 0;
}

// `ai._status`, read for a `return ai._status`.
int status_of(const Mirror& m, int64_t node, int64_t* status) {
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    *status = r->ain_status;
    return 0;
}

int bad_ref(Bridge& b, int64_t node, Field field) {
    note_op(Op::BadRef);
    b.bad_ref(node, field);
    return -1;
}

// `tick_ai(node.<field>, game_time)` as a statement, `ref` the reference
// just read (never -1: the caller tested `is not None`). The call's
// argument is held by this frame while the callee runs (the callee's frame
// holds none, Task 5) and released when it returns, before the next
// statement (and before the frame's locals on an error: CPython clears the
// value stack first). -2: `bad_ref`.
int tick_ref(Mirror& m, Bridge& b, int64_t node, Field field, int64_t ref, double gt) {
    if (ref == kRefUnrepresentable) return bad_ref(b, node, field);
    State& s = st();
    const size_t at = s.frames.size();
    hold(ref);
    int64_t ignored = 0;
    const int r = tick(m, b, ref, gt, &ignored);
    const int r2 = release_frames(b, at, /*last_first=*/false);
    return (r < 0 || r2 < 0) ? -1 : 0;
}

// `_queue_got_focus(node)` (Stage 9+10 Task B2, THE FOCUS EDGES): `if
// node._got_focus_called: return`, `inst = _focus_instance_of(node)`, `if
// inst is None: return`, the dedup, `_pending_got_focus.append((node,
// inst))`, on the rows; a node they cannot describe through the op.
int queue_got_focus(const Mirror& m, Bridge& b, int64_t node) {
    State& s = st();
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (r->ain_got_focus_called != 0) return 0;
    int present = focus_present(*r);
    if (present >= 0) {
        const int t = trust(b, node, Verdict::Focus, true);
        if (t < 0) return -1;
        r = m.ai_node(node);  // an op may have run Python
        if (r == nullptr) return fail(kStale);
        present = t == 0 ? -1 : focus_present(*r);
    }
    if (present < 0) {
        note_op(Op::FocusHook);
        int64_t keep = -1;
        if (b.focus_hook(node, FocusHook::Queue, -1, &keep) < 0) return -1;
        if (keep >= 0) s.pending.push_back({node, keep, kMethodAsk});
        return 0;
    }
    if (present == 0 || pending_has(node)) return 0;
    const int64_t flag = r->ain_focus_got;
    const int64_t keep = b.focus_capture(node);
    if (keep < 0) return -1;
    s.pending.push_back({node, keep, flag});
    return 0;
}

// `_dispatch_lost_focus(node)` (Stage 9+10 Task B2, THE FOCUS EDGES): the
// LostFocus call unless the row proves there is none, then `node._has_focus
// = False`, `node._got_focus_called = False` on the row.
int lost_focus_body(Mirror& m, Bridge& b, int64_t node) {
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    bool call = true;
    if (focus_present(*r) >= 0) {
        const int t = trust(b, node, Verdict::Focus, false);
        if (t < 0) return -1;
        if (t != 0) {
            r = m.ai_node(node);
            if (r == nullptr) return fail(kStale);
            const int p = focus_present(*r);
            call = p < 0 || (p > 0 && r->ain_focus_lost != kMethodNone);
        }
    }
    if (call) {
        note_op(Op::FocusHook);
        if (b.focus_hook(node, FocusHook::Lost, -1, nullptr) < 0) return -1;
    }
    if (set_row(m, node, Field::ain_has_focus, 0) < 0) return -1;
    return set_row(m, node, Field::ain_got_focus_called, 0);
}

// `_flush_pending_got_focus()` (Stage 9+10 Task B2, THE FOCUS EDGES).
int flush_got_focus(Mirror& m, Bridge& b) {
    State& s = st();
    ++s.counts.reconcile[1];
    // if not _pending_got_focus: return
    if (s.pending.empty()) return 0;
    // pending = list(_pending_got_focus); del _pending_got_focus[:]
    std::vector<Pending> local = std::move(s.pending);
    s.pending.clear();
    const size_t base = s.frames.size();
    // the list's tuples hold the nodes: each entry's pin (if taken) moves
    // to this frame
    for (const Pending& e : local) s.frames.push_back({e.node, e.pinned, 0});
    // for node, inst in pending:
    int r = 0;
    size_t bound = 0;  // the loop variables' entry
    for (size_t i = 0; i < local.size(); ++i) {
        bound = i;
        const Pending& e = local[i];
        // if node._got_focus_called: continue
        const AiNodeRow* row = m.ai_node(e.node);
        if (row == nullptr) {
            r = fail(kStale);
            break;
        }
        if (row->ain_got_focus_called != 0) continue;
        // got = getattr(inst, "GotFocus", None)
        // if callable(got): _run_script_step(node, got)
        if (e.flag != kMethodNone || !b.capture_has_no_hook(e.keep, /*got=*/true)) {
            note_op(Op::FocusHook);
            r = b.focus_hook(e.node, FocusHook::Got, e.keep, nullptr);
            if (r < 0) break;
        }
        // node._got_focus_called = True
        r = set_row(m, e.node, Field::ain_got_focus_called, 1);
        if (r < 0) break;
    }
    // return: `pending` (its tuples last first, each its instance then its
    // node; the loop variables' entry outlives it), then `node`, `inst`
    Batch order;
    auto node_of = [&](size_t j) {
        const Held& h = s.frames[base + j];
        if (h.pinned) order.v.push_back(pin_ref(h));
    };
    for (size_t j = local.size(); j-- > 0;) {
        if (j == bound) continue;
        order.v.push_back({local[j].keep, 0, true});
        node_of(j);
    }
    node_of(bound);
    order.v.push_back({local[bound].keep, 0, true});
    s.frames.resize(base);
    const int r2 = release_in_order(b, order.v);
    local.clear();
    if (s.pending.empty() && s.pending.capacity() < local.capacity()) s.pending.swap(local);
    return (r < 0 || r2 < 0) ? -1 : 0;
}

// `_tick_plain`.
int plain(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::Plain);
    // if ai._status != US_ACTIVE: return ai._status
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_status != kUsActive) {
            *status = r->ain_status;
            return 0;
        }
    }
    // ai._has_focus = True
    if (set_row(m, node, Field::ain_has_focus, 1) < 0) return -1;
    // _reached_this_tick.append(ai)
    reached_push(node);
    // _queue_got_focus(ai)
    if (queue_got_focus(m, b, node) < 0) return -1;
    // if game_time < ai._next_update_time:
    //     _note_due(ai._next_update_time); return ai._status
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (gt < r->ain_next_update_time) {
            note_due(r->ain_next_update_time);
            *status = r->ain_status;
            return 0;
        }
    }
    // inst = ai.GetScriptInstance() ... _note_due(ai._next_update_time)
    note_op(Op::PlainStep);
    if (b.plain_step(node, gt) < 0) return -1;
    // return ai._status
    return status_of(m, node, status);
}

// `_retain_subtree_focus(ai)`: the stack walk on the rows, its pushes held
// back until the walk is done; a node the rows cannot follow (a -2 -- a
// `_contained_ai` or a `_ais` member with no AiNode row, None included --
// or a NotStock node) hands the whole statement to the bridge. A stock-kind node's `_contained_ai` / `_ais` are followed only
// where its class declares the mirrored descriptor (`ain_isa`); a plain
// instance attribute of either name on another stock-kind class is not
// (ai_walk.h, THE LEAF KINDS: a divergence only test types reach).
int retain_subtree_focus(const Mirror& m, Bridge& b, int64_t ai) {
    const AiNodeRow* r = m.ai_node(ai);
    if (r == nullptr) return fail(kStale);
    // node = ai._contained_ai; if node is None: return
    const int64_t first = r->ain_contained;
    if (first == -1) return 0;
    // The state's scratch (no op runs until the walk is done).
    State& s = st();
    std::vector<int64_t>& stack = s.retain_stack;
    std::vector<int64_t>& found = s.retain_found;
    stack.assign(1, first);
    found.clear();
    bool rows_follow = true;
    // while stack: n = stack.pop()
    while (rows_follow && !stack.empty()) {
        const int64_t n = stack.back();
        stack.pop_back();
        if (n == kRefUnrepresentable) {
            rows_follow = false;
            break;
        }
        const AiNodeRow* x = m.ai_node(n);
        if (x == nullptr) return fail(kStale);
        if (static_cast<NodeKind>(x->ain_kind & 7) == NodeKind::NotStock) {
            rows_follow = false;
            break;
        }
        // if n._has_focus: _reached_this_tick.append(n)
        if (x->ain_has_focus != 0) found.push_back(n);
        // child = n.__dict__.get("_contained_ai"); if child is not None: push
        if ((x->ain_isa & kIsaContained) != 0 && x->ain_contained != -1)
            stack.push_back(x->ain_contained);
        // for c in (n.__dict__.get("_ais") or ()): push c[1] / c
        // (a -2 member is pushed and sends the statement to the bridge when
        // it is popped: the finds are held back until the walk is done)
        if ((x->ain_isa & kIsaAis) != 0)
            for (int64_t c : x->ain_ais) stack.push_back(c);
    }
    if (!rows_follow) {
        // The op runs Python, which may walk (and reuse the scratch): its
        // finds go in a vector of their own.
        std::vector<int64_t> got;
        note_op(Op::RetainSubtreeFocus);
        const int rc = b.retain_subtree_focus(ai, &got);
        for (int64_t n : got) reached_push(n);
        return rc;
    }
    for (int64_t n : found) reached_push(n);
    return 0;
}

// `_tick_preprocessing`'s body.
int preprocessing_body(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    int64_t inst_addr = 0, method_id = -1;
    // inst = ai._preprocessing_instance; method = ai._preprocessing_method
    // if inst is None or not method:
    //     if ai._contained_ai is not None: tick_ai(ai._contained_ai, game_time)
    //     return ai._status
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_pre_inst_set == 0 || r->ain_pre_method_truth == 0) {
            const int64_t c = r->ain_contained;
            if (c != -1 && tick_ref(m, b, node, Field::ain_contained, c, gt) < 0) return -1;
            return status_of(m, node, status);
        }
        inst_addr = r->ain_pre_inst_addr;
        method_id = r->ain_pre_method_id;
        // if callable(getattr(inst, "DamageEvent", None)) and getattr(inst,
        //         "pCodeAI", None) is not None:
        //     _ensure_select_target_initialized(inst)
        // The row's class flag decides (R14): 0 nothing to read; 1 asked
        // until latched; anything else asked every visit.
        int64_t flag = r->ain_pre_inst_damage_event;
        if (flag == 1 && r->ain_select_latched != 0) flag = 0;
        if (flag != 0) {
            note_op(Op::SelectTargetInit);
            if (b.select_target_init(node) < 0) return -1;
        }
    }
    // ai._has_focus = True
    if (set_row(m, node, Field::ain_has_focus, 1) < 0) return -1;
    // _reached_this_tick.append(ai)
    reached_push(node);
    // _queue_got_focus(ai)
    if (queue_got_focus(m, b, node) < 0) return -1;
    // cache = getattr(ai, "_preprocess_arity_cache", None)
    // if cache is None or cache[0] is not inst or cache[1] != method: <probe>
    // arity = cache[2]
    // A hit is proven on the row (R8): an entry for this very instance and,
    // the visit's method being an exact str (id >= 0), its interned id.
    // Anything else is the bridge's statement.
    int64_t arity = 0;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_arity_set != 0 && r->ain_arity_inst_addr == inst_addr && method_id >= 0 &&
            r->ain_arity_method_id == method_id) {
            arity = r->ain_arity;
        } else {
            note_op(Op::ArityProbe);
            if (b.arity_probe(node, &arity) < 0) return -1;
        }
    }
    // contained = ai._contained_ai   (a local: held to the frame's end)
    int64_t contained;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        contained = r->ain_contained;
    }
    if (contained >= 0) hold(contained);
    // if (contained is not None and contained._status == US_ACTIVE
    //         and not contained.IsInterruptable()):
    //     ai._status = US_ACTIVE; tick_ai(contained, game_time); return ai._status
    // IsInterruptable is `1 if self._interruptable else 0`, read from the
    // contained node's row (P7: an object with no row raises).
    if (contained != -1) {
        if (contained == kRefUnrepresentable) return bad_ref(b, node, Field::ain_contained);
        const AiNodeRow* c = m.ai_node(contained);
        if (c == nullptr) return fail(kStale);
        if (c->ain_status == kUsActive && c->ain_interruptable == 0) {
            if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
            int64_t ignored = 0;
            if (tick(m, b, contained, gt, &ignored) < 0) return -1;
            return status_of(m, node, status);
        }
    }
    // if game_time >= ai._next_update_time: <the step>  (one op, P11)
    // else: _note_due(ai._next_update_time); last = ai._last_preprocess_status
    int64_t decided;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (gt >= r->ain_next_update_time) {
            note_op(Op::PreprocessStep);
            if (b.preprocess_step(node, gt, arity, &decided) < 0) return -1;
        } else {
            note_due(r->ain_next_update_time);
            decided = r->ain_last_preprocess_status;
        }
    }
    // if <v> == PS_SKIP_ACTIVE:
    //     ai._status = US_ACTIVE; _retain_subtree_focus(ai); return ai._status
    if (decided == kPsSkipActive) {
        if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
        if (retain_subtree_focus(m, b, node) < 0) return -1;
        return status_of(m, node, status);
    }
    // if <v> == PS_SKIP_DORMANT: ai._status = US_DORMANT; return ai._status
    if (decided == kPsSkipDormant) {
        if (set_row(m, node, Field::ain_status, kUsDormant) < 0) return -1;
        return status_of(m, node, status);
    }
    // if <v> != PS_NORMAL: ai._status = US_DONE; return ai._status
    if (decided != kPsNormal) {
        if (set_row(m, node, Field::ain_status, kUsDone) < 0) return -1;
        return status_of(m, node, status);
    }
    // ai._status = US_ACTIVE
    if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
    // if ai._contained_ai is not None:
    //     tick_ai(ai._contained_ai, game_time)
    //     if ai._contained_ai._status == US_DONE: ai._status = US_DONE
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        const int64_t c = r->ain_contained;
        if (c != -1) {
            if (tick_ref(m, b, node, Field::ain_contained, c, gt) < 0) return -1;
            const AiNodeRow* again = m.ai_node(node);
            if (again == nullptr) return fail(kStale);
            const int64_t now = again->ain_contained;
            if (now < 0) return bad_ref(b, node, Field::ain_contained);
            const AiNodeRow* cr = m.ai_node(now);
            if (cr == nullptr) return fail(kStale);
            if (cr->ain_status == kUsDone && set_row(m, node, Field::ain_status, kUsDone) < 0)
                return -1;
        }
    }
    // return ai._status
    return status_of(m, node, status);
}

// `_tick_preprocessing`: the visit pushed for its locals (THE VISIT LOCALS),
// the body, then the frame's exit in co_varnames order: `inst` and
// `method` (the visit record), then `contained` (the held handles).
int preprocessing(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::Preprocessing);
    State& s = st();
    const size_t base = s.frames.size();
    s.visits.push_back({node, false});
    int64_t result = 0;
    const int r = preprocessing_body(m, b, node, gt, &result);
    // the frame's exit
    const Visit v = s.visits.back();
    s.visits.pop_back();
    if (v.captured) --s.captured;
    std::vector<PinRef> drop;
    for (size_t i = base; i < s.frames.size(); ++i)
        if (s.frames[i].pinned) drop.push_back(pin_ref(s.frames[i]));
    s.frames.resize(base);
    const int r2 = unpin(b, drop, v.captured ? v.node : -1);
    if (r < 0 || r2 < 0) return -1;
    *status = result;
    return 0;
}

// `_tick_builder`.
int builder(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::Builder);
    // if ai._activation_failed: return US_DONE
    // if not ai._activated:
    //     _activate_builder(ai)
    //     if ai._activation_failed: return US_DONE
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_activation_failed != 0) {
            *status = kUsDone;
            return 0;
        }
        if (r->ain_activated == 0) {
            note_op(Op::ActivateBuilder);
            if (b.activate_builder(node) < 0) return -1;
            const AiNodeRow* again = m.ai_node(node);
            if (again == nullptr) return fail(kStale);
            if (again->ain_activation_failed != 0) {
                *status = kUsDone;
                return 0;
            }
        }
    }
    // return _tick_preprocessing(ai, game_time)
    return preprocessing(m, b, node, gt, status);
}

// ── THE CONTAINERS (Task 7; spec R7, R8; plan P7, P14; our design) ─────────
// (Their ain_isa bits and kStaleCondition are defined above, with the
// activation edges, Stage 9+10 Task B1.)

// R8's hit: `cache[0] is eval_fn and cache[1] == key` on the row (the
// keep holds the entry's function, so its address is not reused while
// the entry lives; every key held is exact ints, P14).
bool memo_hit_row(const AiNodeRow& r, int64_t fn_addr, std::span<const int64_t> key,
                  int64_t* status) {
    if (r.ain_memo_set == 0 || r.ain_memo_fn_addr != fn_addr) return false;
    if (r.ain_memo_key.size() != key.size() ||
        !std::equal(key.begin(), key.end(), r.ain_memo_key.begin()))
        return false;
    *status = r.ain_memo_status;
    return true;
}

// A key buffer for one evaluation in progress, taken from the state's
// stack and given back at scope exit (no allocation once warm).
class KeyScope {
public:
    KeyScope() : s_(st()) {
        if (s_.keys_used == s_.keys.size()) s_.keys.push_back(std::make_unique<KeyBuf>());
        k_ = s_.keys[s_.keys_used++].get();
        k_->key.clear();
    }
    ~KeyScope() { --s_.keys_used; }
    KeyScope(const KeyScope&) = delete;
    KeyScope& operator=(const KeyScope&) = delete;
    KeyBuf& operator*() const { return *k_; }

private:
    State& s_;
    KeyBuf* k_;
};

// `args = [c.GetStatus() for c in ai._conditions]` (`_condition_statuses`):
// the condition list read live from the row, item by item, each status the
// Condition row's int (Stage 7c Task 3: `_status` is OwnedScalar(int), the
// row always holds it; P14's bridge read is gone); a member that is not a
// condition (or None) raises through bad_ref (P7). A status read runs no
// script (TGCondition.GetStatus is `return self._status`, which the walk
// reads; 5a Task 6c), so the comprehension holds nothing a release could
// reach.
int read_statuses(const Mirror& m, Bridge& b, int64_t node, KeyBuf& k) {
    State& s = st();
    for (size_t i = 0;; ++i) {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (i >= r->ain_conditions.size()) return 0;
        const int64_t c = r->ain_conditions[i];
        if (c < 0) return bad_ref(b, node, Field::ain_conditions);
        const ConditionRow* cr = m.condition(c);
        if (cr == nullptr) return fail(kStaleCondition);
        ++s.counts.status_reads;
        k.key.push_back(cr->cond_status);
    }
}

// `any(c.GetStatus() != 0 for c in ai._conditions)` (`_any_condition`),
// stopping at the first non-zero.
int any_condition(const Mirror& m, Bridge& b, int64_t node, bool* any) {
    State& s = st();
    for (size_t i = 0;; ++i) {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (i >= r->ain_conditions.size()) break;
        const int64_t c = r->ain_conditions[i];
        if (c < 0) return bad_ref(b, node, Field::ain_conditions);
        const ConditionRow* cr = m.condition(c);
        if (cr == nullptr) return fail(kStaleCondition);
        ++s.counts.status_reads;
        if (cr->cond_status != 0) {
            *any = true;
            return 0;
        }
    }
    *any = false;
    return 0;
}

// `_eval_conditional(ai, eval_fn, args)` with eval_fn the node's
// `_evaluation_function`: the memo's hit on the row (R8), else the op.
int evaluate(const Mirror& m, Bridge& b, int64_t node, const KeyBuf& k, int64_t* v) {
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (memo_hit_row(*r, r->ain_eval_fn_addr, k.key, v)) return 0;
    note_op(Op::EvalConditional);
    return b.eval_conditional(node, k.key, v);
}

// `_refresh_conditional_status_python(ai)`.
int refresh_body(Mirror& m, Bridge& b, int64_t node) {
    State& s = st();
    ++s.counts.s2_runs;
    // eval_fn = ai._evaluation_function; if eval_fn is not None:
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (r->ain_eval_fn_set != 0) {
        //     args = [c.GetStatus() for c in ai._conditions]
        //     ai._status = _eval_conditional(ai, eval_fn, args)
        int64_t v = 0;
        {
            KeyScope k;
            if (read_statuses(m, b, node, *k) < 0) return -1;
            if (evaluate(m, b, node, *k, &v) < 0) return -1;
        }
        if (set_row(m, node, Field::ain_status, v) < 0) return -1;
        //     if (ai._status == US_ACTIVE and ai._contained_ai is not None
        //             and ai._contained_ai._status == US_DONE):
        //         ai._status = US_DONE
        //     return     (the fold is outside the memo: R8)
        r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_status == kUsActive && r->ain_contained != -1) {
            if (r->ain_contained == kRefUnrepresentable)
                return bad_ref(b, node, Field::ain_contained);
            const AiNodeRow* c = m.ai_node(r->ain_contained);
            if (c == nullptr) return fail(kStale);
            if (c->ain_status == kUsDone) return set_row(m, node, Field::ain_status, kUsDone);
        }
        return 0;
    }
    // if not ai._conditions: return
    if (r->ain_conditions.empty()) return 0;
    // ai._status = US_ACTIVE if any(c.GetStatus() != 0 ...) else US_DORMANT
    bool any = false;
    if (any_condition(m, b, node, &any) < 0) return -1;
    return set_row(m, node, Field::ain_status, any ? kUsActive : kUsDormant);
}

// `_tick_conditional`.
int conditional(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    State& s = st();
    note_kind_run(NodeKind::Conditional);
    // eval_fn = ai._evaluation_function
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (r->ain_eval_fn_set != 0) {
        // args = _condition_statuses(ai)
        // ai._status = _eval_conditional(ai, eval_fn, args)
        int64_t v = 0;
        {
            KeyScope k;
            ++s.counts.s2_runs;
            if (read_statuses(m, b, node, *k) < 0) return -1;
            ++s.counts.s2_runs;
            if (evaluate(m, b, node, *k, &v) < 0) return -1;
        }
        if (set_row(m, node, Field::ain_status, v) < 0) return -1;
        // if ai._status == US_ACTIVE and ai._contained_ai is not None:
        //     tick_ai(ai._contained_ai, game_time)
        //     if ai._contained_ai._status == US_DONE: ai._status = US_DONE
        // return ai._status
        r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_status == kUsActive && r->ain_contained != -1) {
            if (tick_ref(m, b, node, Field::ain_contained, r->ain_contained, gt) < 0) return -1;
            r = m.ai_node(node);
            if (r == nullptr) return fail(kStale);
            const int64_t now = r->ain_contained;
            if (now < 0) return bad_ref(b, node, Field::ain_contained);
            const AiNodeRow* c = m.ai_node(now);
            if (c == nullptr) return fail(kStale);
            if (c->ain_status == kUsDone && set_row(m, node, Field::ain_status, kUsDone) < 0)
                return -1;
        }
        return status_of(m, node, status);
    }
    // active = _any_condition(ai) if ai._conditions else False
    bool active = false;
    if (!r->ain_conditions.empty()) {
        ++s.counts.s2_runs;
        if (any_condition(m, b, node, &active) < 0) return -1;
    }
    // if not active: ai._status = US_DORMANT; return ai._status
    if (!active) {
        if (set_row(m, node, Field::ain_status, kUsDormant) < 0) return -1;
        return status_of(m, node, status);
    }
    // ai._status = US_ACTIVE
    // if ai._contained_ai is not None: tick_ai(ai._contained_ai, game_time)
    if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
    r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (r->ain_contained != -1 &&
        tick_ref(m, b, node, Field::ain_contained, r->ain_contained, gt) < 0)
        return -1;
    return status_of(m, node, status);
}

// A loop over node `node`'s child list (R7): the list's `ain_ais_version`
// when the loop began (Stage 7c §5.3), and whether a rebind has taken the
// row off it.
struct Loop {
    int64_t node;
    int64_t version;
    bool diverged = false;
};

// The loop's item `i` (the list iterator's next): read from the row by
// index while the row still holds the loop's version, ending at the row's
// current length, so an in-place edit is seen exactly as Python's list
// iterator sees it; a -2 entry there (a member with no AiNode row, None
// included) is the bridge's read of the attribute. Once a rebind has taken
// the row off the loop's version the loop has DIVERGED for good: every step
// is the bridge's read of the stash its pin holds (the old content, saved
// at the rebind, aitree_set_children).
int loop_next(const Mirror& m, Bridge& b, Loop& l, int64_t i, int64_t* child, bool* end) {
    const AiNodeRow* r = m.ai_node(l.node);
    if (r == nullptr) return fail(kStale);
    if (!l.diverged && r->ain_ais_version != l.version) l.diverged = true;
    if (!l.diverged) {
        *end = i >= static_cast<int64_t>(r->ain_ais.size());
        if (*end) return 0;
        const int64_t c = r->ain_ais[static_cast<size_t>(i)];
        if (c != kRefUnrepresentable) {
            *child = c;
            return 0;
        }
    }
    note_op(Op::ChildEntry);
    return b.child_entry(l.node, l.version, i, child, end);
}

// `child = ai._ais[idx]` (a fresh read of the current list): the row's
// entry, else (out of range, or a -2 entry) the bridge's read of the
// attribute, which raises Python's IndexError or R3's TypeError.
int subscript(const Mirror& m, Bridge& b, int64_t node, int64_t idx, int64_t* child) {
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (idx >= 0 && idx < static_cast<int64_t>(r->ain_ais.size())) {
        const int64_t c = r->ain_ais[static_cast<size_t>(idx)];
        if (c != kRefUnrepresentable) {
            *child = c;
            return 0;
        }
    }
    note_op(Op::ChildEntry);
    return b.child_entry(node, r->ain_ais_version, idx, child, nullptr);
}

// `del _reached_this_tick[focus_n:]`, `del _reached_this_tick_all[all_n:]`
// (their pinned items released, last first; the ids set follows the
// list), `del _pending_got_focus[pending_n:]` (the core's, Stage 9+10 Task
// B2: the cut captures released): `_dispatch_priority_child`'s rollback.
int reached_truncate(Bridge& b, size_t focus_n, size_t all_n, size_t pending_n) {
    State& s = st();
    {
        std::vector<PinRef> drop;
        cut(*s.reached, focus_n, &drop);
        if (unpin(b, drop) < 0) return -1;
    }
    {
        std::vector<PinRef> drop;
        cut(*s.all, all_n, &drop);
        if (unpin(b, drop) < 0) return -1;
    }
    return cut_pending(b, pending_n);
}

// `_dispatch_priority_child(child, game_time)`: *status the child's status
// after it. Its argument is the caller's loop variable (held there).
int dispatch_priority_child(Mirror& m, Bridge& b, int64_t child, double gt, int64_t* status) {
    State& s = st();
    // focus_n = len(_reached_this_tick); all_n = len(_reached_this_tick_all)
    // pending_n = len(_pending_got_focus)
    const size_t focus_n = s.reached->v.size();
    const size_t all_n = s.all->v.size();
    const size_t pending_n = s.pending.size();
    // had_focus = child._has_focus; had_got = child._got_focus_called
    int64_t had_focus, had_got;
    {
        const AiNodeRow* c = m.ai_node(child);
        if (c == nullptr) return fail(kStale);
        had_focus = c->ain_has_focus;
        had_got = c->ain_got_focus_called;
    }
    // tick_ai(child, game_time)
    int64_t ignored = 0;
    if (tick(m, b, child, gt, &ignored) < 0) return -1;
    // if child._status != US_ACTIVE: <the rollback>; the latches restored
    {
        const AiNodeRow* c = m.ai_node(child);
        if (c == nullptr) return fail(kStale);
        if (c->ain_status != kUsActive) {
            if (reached_truncate(b, focus_n, all_n, pending_n) < 0) return -1;
            if (set_row(m, child, Field::ain_has_focus, had_focus) < 0) return -1;
            if (set_row(m, child, Field::ain_got_focus_called, had_got) < 0) return -1;
        }
    }
    // return child._status
    return status_of(m, child, status);
}

// `all(c._status == US_DONE for _p, c in ai._ais)`: the generator's frame
// (its iterator, then `c`) released when it is done or dropped, before the
// caller goes on (also on an error inside it).
int all_done(const Mirror& m, Bridge& b, int64_t node, bool* all) {
    State& s = st();
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    const size_t gbase = s.frames.size();
    Loop l{node, r->ain_ais_version};
    hold_list(node, l.version);  // `.0`
    *all = true;
    int rc = 0;
    for (int64_t i = 0;; ++i) {
        int64_t c = -1;
        bool end = false;
        rc = loop_next(m, b, l, i, &c, &end);
        if (rc < 0 || end) break;
        if (s.frames.size() == gbase + 1) hold(c);
        else if ((rc = rebind(b, gbase + 1, c)) < 0) break;
        const AiNodeRow* cr = m.ai_node(c);
        if (cr == nullptr) {
            rc = fail(kStale);
            break;
        }
        if (cr->ain_status != kUsDone) {
            *all = false;
            break;
        }
    }
    const int r2 = release_frames(b, gbase, /*last_first=*/false);
    return (rc < 0 || r2 < 0) ? -1 : 0;
}

// `_tick_priority_list`'s body; `base` is the frame's first entry: the
// loop's iterator, then `child`.
int priority_list_body(Mirror& m, Bridge& b, int64_t node, double gt, size_t base,
                       int64_t* status) {
    State& s = st();
    // for _prio, child in ai._ais:
    Loop l{node, 0};
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        l.version = r->ain_ais_version;
    }
    hold_list(node, l.version);
    for (int64_t i = 0;; ++i) {
        int64_t child = -1;
        bool end = false;
        if (loop_next(m, b, l, i, &child, &end) < 0) return -1;
        if (end) break;
        if (s.frames.size() == base + 1) hold(child);
        else if (rebind(b, base + 1, child) < 0) return -1;
        // if isinstance(child, ConditionalAI): _refresh_conditional_status(child)
        {
            const AiNodeRow* c = m.ai_node(child);
            if (c == nullptr) return fail(kStale);
            if ((c->ain_isa & kIsaConditional) != 0 && refresh_body(m, b, child) < 0) return -1;
        }
        const AiNodeRow* c = m.ai_node(child);
        if (c == nullptr) return fail(kStale);
        // if child._status == US_DONE: continue
        if (c->ain_status == kUsDone) continue;
        int64_t child_status = 0;
        if (c->ain_status == kUsDormant) {
            // if not (isinstance(child, PreprocessingAI)
            //         and _note_due_ret(child._next_update_time)
            //         and game_time >= child._next_update_time):
            //     continue
            if ((c->ain_isa & kIsaPreprocessing) == 0) continue;
            note_due(c->ain_next_update_time);
            if (!(gt >= c->ain_next_update_time)) continue;
            // if _dispatch_priority_child(child, game_time) == US_ACTIVE:
            //     ai._status = US_ACTIVE; return ai._status
            // continue
            if (dispatch_priority_child(m, b, child, gt, &child_status) < 0) return -1;
            if (child_status != kUsActive) continue;
            if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
            return status_of(m, node, status);
        }
        // if _dispatch_priority_child(child, game_time) == US_ACTIVE:
        //     ai._status = US_ACTIVE
        // return ai._status        (one child per tick)
        if (dispatch_priority_child(m, b, child, gt, &child_status) < 0) return -1;
        if (child_status == kUsActive && set_row(m, node, Field::ain_status, kUsActive) < 0)
            return -1;
        return status_of(m, node, status);
    }
    // The loop's end: its iterator, and the list with it, released (FOR_ITER
    // exhausted); `child` keeps the last item.
    if (drop_slot(b, base) < 0) return -1;
    // if ai._ais and all(c._status == US_DONE for _p, c in ai._ais):
    //     ai._status = US_DONE
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (!r->ain_ais.empty()) {
            bool all = false;
            if (all_done(m, b, node, &all) < 0) return -1;
            if (all && set_row(m, node, Field::ain_status, kUsDone) < 0) return -1;
        }
    }
    // return ai._status
    return status_of(m, node, status);
}

// `_tick_priority_list`: the body, then the frame's exit (a return in the
// loop: the value loaded, then the iterator popped, then `child`).
int priority_list(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::PriorityList);
    const size_t base = st().frames.size();
    int64_t result = 0;
    const int r = priority_list_body(m, b, node, gt, base, &result);
    const int r2 = release_frames(b, base, /*last_first=*/false);
    if (r < 0 || r2 < 0) return -1;
    *status = result;
    return 0;
}

// `_tick_sequence`'s `_wrap_or_finish(i)`: *finished (it returned None,
// the status DONE), else *next = 0 (wrapped, the children re-armed).
int wrap_or_finish(Mirror& m, Bridge& b, int64_t node, int64_t i, int64_t* next,
                   bool* finished) {
    State& s = st();
    // remaining = int(getattr(ai, "_loops_remaining", 1))
    // if remaining > 0: remaining -= 1; ai._loops_remaining = remaining
    int64_t remaining;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        remaining = r->ain_loops_remaining;
    }
    if (remaining > 0) {
        remaining -= 1;
        if (set_row(m, node, Field::ain_loops_remaining, remaining) < 0) return -1;
    }
    // if remaining == 0:
    //     ai._current_index = i; ai._status = US_DONE; return None
    if (remaining == 0) {
        if (set_row(m, node, Field::ain_current_index, i) < 0) return -1;
        if (set_row(m, node, Field::ain_status, kUsDone) < 0) return -1;
        *finished = true;
        return 0;
    }
    // for child in ai._ais: child._status = US_ACTIVE
    // (the iterator released at its end, then `child` at the return)
    Loop l{node, 0};
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        l.version = r->ain_ais_version;
    }
    const size_t wbase = s.frames.size();
    hold_list(node, l.version);
    int rc = 0;
    for (int64_t k = 0;; ++k) {
        int64_t c = -1;
        bool end = false;
        rc = loop_next(m, b, l, k, &c, &end);
        if (rc < 0 || end) break;
        if (s.frames.size() == wbase + 1) hold(c);
        else if ((rc = rebind(b, wbase + 1, c)) < 0) break;
        if ((rc = set_row(m, c, Field::ain_status, kUsActive)) < 0) break;
    }
    const int r2 = release_frames(b, wbase, /*last_first=*/false);
    if (rc < 0 || r2 < 0) return -1;
    // return 0
    *next = 0;
    *finished = false;
    return 0;
}

// `_tick_sequence`'s body; `base` is the frame's `child`.
int sequence_body(Mirror& m, Bridge& b, int64_t node, double gt, size_t base, int64_t* status) {
    State& s = st();
    // if not ai._ais: ai._status = US_DONE; return ai._status
    // n = len(ai._ais); idx = getattr(ai, "_current_index", 0)
    int64_t n, idx;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_ais.empty()) {
            if (set_row(m, node, Field::ain_status, kUsDone) < 0) return -1;
            return status_of(m, node, status);
        }
        n = static_cast<int64_t>(r->ain_ais.size());
        idx = r->ain_current_index;
    }
    // idx = _wrap_or_finish(idx); `if idx is None: return ai._status`
    auto wrap = [&](bool* done) -> int {
        int64_t next = 0;
        if (wrap_or_finish(m, b, node, idx, &next, done) < 0) return -1;
        if (!*done) idx = next;
        return 0;
    };
    // ai._current_index = idx; ai._status = US_ACTIVE; return ai._status
    auto hold_here = [&]() -> int {
        if (set_row(m, node, Field::ain_current_index, idx) < 0) return -1;
        if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
        return status_of(m, node, status);
    };
    // for _ in range(n + 1):
    for (int64_t pass = 0; pass <= n; ++pass) {
        // if idx >= n: idx = _wrap_or_finish(idx); if idx is None: return
        if (idx >= n) {
            bool done = false;
            if (wrap(&done) < 0) return -1;
            if (done) return status_of(m, node, status);
        }
        // child = ai._ais[idx]
        int64_t child = -1;
        if (subscript(m, b, node, idx, &child) < 0) return -1;
        if (s.frames.size() == base) hold(child);
        else if (rebind(b, base, child) < 0) return -1;
        // if isinstance(child, ConditionalAI): _refresh_conditional_status(child)
        {
            const AiNodeRow* c = m.ai_node(child);
            if (c == nullptr) return fail(kStale);
            if ((c->ain_isa & kIsaConditional) != 0 && refresh_body(m, b, child) < 0) return -1;
        }
        int64_t cst;
        {
            const AiNodeRow* c = m.ai_node(child);
            if (c == nullptr) return fail(kStale);
            cst = c->ain_status;
        }
        // if child._status == US_DORMANT:
        //     if int(getattr(ai, "_skip_dormant", 0)): idx += 1; continue
        //     ai._current_index = idx; ai._status = US_ACTIVE; return
        if (cst == kUsDormant) {
            const AiNodeRow* r = m.ai_node(node);
            if (r == nullptr) return fail(kStale);
            if (r->ain_skip_dormant != 0) {
                ++idx;
                continue;
            }
            return hold_here();
        }
        // if child._status == US_DONE: idx += 1; continue
        if (cst == kUsDone) {
            ++idx;
            continue;
        }
        // tick_ai(child, game_time)
        int64_t ignored = 0;
        if (tick(m, b, child, gt, &ignored) < 0) return -1;
        // if child._status == US_DONE:
        //     idx += 1
        //     if idx >= n: idx = _wrap_or_finish(idx); if idx is None: return
        {
            const AiNodeRow* c = m.ai_node(child);
            if (c == nullptr) return fail(kStale);
            if (c->ain_status == kUsDone) {
                ++idx;
                if (idx >= n) {
                    bool done = false;
                    if (wrap(&done) < 0) return -1;
                    if (done) return status_of(m, node, status);
                }
            }
        }
        return hold_here();
    }
    // ai._current_index = 0
    // ai._status = US_ACTIVE if int(getattr(ai, "_loops_remaining", 1)) != 0 else US_DONE
    if (set_row(m, node, Field::ain_current_index, 0) < 0) return -1;
    int64_t remaining;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        remaining = r->ain_loops_remaining;
    }
    if (set_row(m, node, Field::ain_status, remaining != 0 ? kUsActive : kUsDone) < 0) return -1;
    return status_of(m, node, status);
}

int sequence(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::Sequence);
    const size_t base = st().frames.size();
    int64_t result = 0;
    const int r = sequence_body(m, b, node, gt, base, &result);
    const int r2 = release_frames(b, base, /*last_first=*/false);
    if (r < 0 || r2 < 0) return -1;
    *status = result;
    return 0;
}

// `_tick_random`'s body; `base` is the frame's `child`.
int random_body(Mirror& m, Bridge& b, int64_t node, double gt, size_t base, int64_t* status) {
    State& s = st();
    // if not ai._ais: ai._status = US_DONE; return ai._status
    int64_t child;
    {
        const AiNodeRow* r = m.ai_node(node);
        if (r == nullptr) return fail(kStale);
        if (r->ain_ais.empty()) {
            if (set_row(m, node, Field::ain_status, kUsDone) < 0) return -1;
            return status_of(m, node, status);
        }
        // child = ai._current_child
        child = r->ain_current_child;
    }
    if (child == kRefUnrepresentable) return bad_ref(b, node, Field::ain_current_child);
    if (child != -1) hold(child);
    // if child is None or child._status in (US_DONE, US_DORMANT): <the draw>
    bool redraw = child == -1;
    if (!redraw) {
        const AiNodeRow* c = m.ai_node(child);
        if (c == nullptr) return fail(kStale);
        redraw = c->ain_status == kUsDone || c->ain_status == kUsDormant;
    }
    if (redraw) {
        int64_t drawn = -1;
        note_op(Op::RandomDraw);
        if (b.random_draw(node, &drawn) < 0) return -1;
        // `child = random.choice(...)`, the local rebound
        if (s.frames.size() == base) hold(drawn);
        else if (rebind(b, base, drawn) < 0) return -1;
        child = drawn;
    }
    // tick_ai(child, game_time)
    int64_t ignored = 0;
    if (tick(m, b, child, gt, &ignored) < 0) return -1;
    // ai._status = US_ACTIVE; return ai._status
    if (set_row(m, node, Field::ain_status, kUsActive) < 0) return -1;
    return status_of(m, node, status);
}

int random_node(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    note_kind_run(NodeKind::Random);
    const size_t base = st().frames.size();
    int64_t result = 0;
    const int r = random_body(m, b, node, gt, base, &result);
    const int r2 = release_frames(b, base, /*last_first=*/false);
    if (r < 0 || r2 < 0) return -1;
    *status = result;
    return 0;
}

int kind_body(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status) {
    switch (kind) {
        case NodeKind::Plain: return plain(m, b, node, gt, status);
        case NodeKind::PriorityList: return priority_list(m, b, node, gt, status);
        case NodeKind::Sequence: return sequence(m, b, node, gt, status);
        case NodeKind::Random: return random_node(m, b, node, gt, status);
        case NodeKind::Conditional: return conditional(m, b, node, gt, status);
        case NodeKind::Preprocessing: return preprocessing(m, b, node, gt, status);
        case NodeKind::Builder: return builder(m, b, node, gt, status);
        default: break;
    }
    return fail("aitree: the AI walk was given a kind that is not a stock kind");
}

const char* const kOpNames[] = {
    "foreign", "timed",
    "activation_hook", "observe_root", "unpin",
    "plain_step", "preprocess_step",
    "select_target_init", "arity_probe", "activate_builder",
    "eval_conditional", "random_draw", "child_entry",
    "store_root_keep", "get_ai", "root_done",
    "retain_subtree_focus", "bad_ref",
    "condition_activate", "condition_hook", "refresh_verdict",
    "condition_super", "focus_hook", "tree_nodes",
};
static_assert(sizeof(kOpNames) / sizeof(kOpNames[0]) == static_cast<size_t>(Op::kCount));

}  // namespace

const char* op_name(Op op) {
    const auto i = static_cast<size_t>(op);
    return i < static_cast<size_t>(Op::kCount) ? kOpNames[i] : "?";
}

namespace {

// `_focus_depth += 1` ... `finally: _focus_depth -= 1`, an exception (a
// std::bad_alloc, or one a bridge lets through) included.
// The frames and visits past (frames0, visits0) dropped, unreleased (an
// exception unwinding the walk).
void unwind_to(size_t frames0, size_t visits0, size_t keys0) {
    State& s = st();
    if (s.frames.size() > frames0) s.frames.resize(frames0);
    while (s.visits.size() > visits0) {
        if (s.visits.back().captured) --s.captured;
        s.visits.pop_back();
    }
    s.keys_used = std::min(s.keys_used, keys0);
}

struct DepthScope {
    long& depth;
    explicit DepthScope(long& d) : depth(d) { ++depth; }
    ~DepthScope() { --depth; }
    DepthScope(const DepthScope&) = delete;
    DepthScope& operator=(const DepthScope&) = delete;
};

int tick_body(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status);

}  // namespace

int tick(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    const size_t keys0 = s.keys_used;
    try {
        return tick_body(m, b, node, gt, status);
    } catch (...) {
        // An exception unwinding the walk (out of memory): the frames and
        // visits this walk pushed go, their pins and visit records left held
        // (our design: the process is out of memory; nothing is released
        // into a half-unwound walk). The bridge drops its records past
        // captured_visits() without releasing them.
        unwind_to(frames0, visits0, keys0);
        throw;
    }
}

int run_node(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    const size_t keys0 = s.keys_used;
    try {
        if (kind == NodeKind::NotStock)
            return fail("aitree: run_node was given a kind that is not a stock kind");
        if (m.ai_node(node) == nullptr) return fail(kStale);
        return kind_body(m, b, node, kind, gt, status);
    } catch (...) {
        unwind_to(frames0, visits0, keys0);  // as tick's
        throw;
    }
}

int lost_focus(Mirror& m, Bridge& b, int64_t node) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    const size_t keys0 = s.keys_used;
    try {
        return lost_focus_body(m, b, node);
    } catch (...) {
        unwind_to(frames0, visits0, keys0);  // as tick's
        throw;
    }
}

namespace {

// `ai.GetAllAIsInTree()` on the rows (THE TREE DETACH): `out` gets the
// nodes in the method's order; *follow false when a node the rows cannot
// follow is met (a -2 reference, a NotStock node). -1: kDepthError (a
// cyclic tree) or a stale handle. No Python, no op.
int tree_on_rows(const Mirror& m, int64_t n, long depth, std::vector<int64_t>& out, bool* follow) {
    if (n == kRefUnrepresentable) {
        *follow = false;
        return 0;
    }
    if (depth >= kMaxWalkDepth) return fail(kDepthError);
    const AiNodeRow* r = m.ai_node(n);
    if (r == nullptr) return fail(kStale);
    if (static_cast<NodeKind>(r->ain_kind & 7) == NodeKind::NotStock) {
        *follow = false;
        return 0;
    }
    // out = [self]
    out.push_back(n);
    // for child in getattr(self, "_ais", None) or (): out.extend(<child's>)
    // (a PriorityList entry's child). The row is re-fetched after each
    // recursion rather than kept across it (B4 review n-3), though the
    // mirror is const here and nothing is written while the list is built.
    if ((r->ain_isa & kIsaAis) != 0) {
        const size_t count = r->ain_ais.size();
        for (size_t i = 0; i < count && *follow; ++i) {
            const int64_t c = m.ai_node(n)->ain_ais[i];
            if (tree_on_rows(m, c, depth + 1, out, follow) < 0) return -1;
        }
    }
    // contained = getattr(self, "_contained_ai", None); if not None: extend
    if (*follow && (m.ai_node(n)->ain_isa & kIsaContained) != 0) {
        const int64_t c = m.ai_node(n)->ain_contained;
        if (c != -1 && tree_on_rows(m, c, depth + 1, out, follow) < 0) return -1;
    }
    return 0;
}

const std::vector<int64_t> kNoNodes;

// `ShipClass._deactivate_ai_tree(ai)`'s body (THE TREE DETACH).
int deactivate_tree_body(Mirror& m, Bridge& b, int64_t root) {
    State& s = st();
    if (m.ai_node(root) == nullptr) return fail(kStale);
    const size_t base = s.frames.size();
    // for node in ai.GetAllAIsInTree():   the list first, each member held
    // by this frame as the list holds it
    {
        std::vector<int64_t>& tree = s.tree_scratch;  // no op runs while used
        tree.clear();
        bool follow = true;
        if (tree_on_rows(m, root, 0, tree, &follow) < 0) return -1;
        if (follow) {
            for (int64_t h : tree) hold(h);
        } else {
            std::vector<int64_t> got;  // the op runs Python: its own vector
            note_op(Op::TreeNodes);
            const int t = b.tree_nodes(root, &got);
            if (t < 0) return -1;
            if (t > 0) return 0;  // `if not callable(get_tree): return`
            for (int64_t h : got) hold(h);
        }
    }
    const size_t n = s.frames.size() - base;
    int r = 0;
    size_t at = n;        // where the loop stopped on an error
    bool lost = false;    // ... in the LostFocus statement
    for (size_t i = 0; i < n; ++i) {
        const int64_t h = s.frames[base + i].h;
        const AiNodeRow* row = m.ai_node(h);
        if (row == nullptr) {
            r = fail(kStale);
        } else if (row->ain_has_focus != 0) {
            // if node.HasFocus(): _dispatch_lost_focus(node)
            r = lost_focus_body(m, b, h);
            lost = r < 0;
        }
        // set_inactive = getattr(node, "SetInactive", None); set_inactive()
        if (r == 0) r = activation(m, b, h, /*activate=*/false);
        if (r < 0) {
            at = i;
            break;
        }
    }
    if (r < 0) {
        // The value stack first (the iterator, then the list, last first),
        // then the locals in co_varnames order: `node` (the entry the loop
        // stopped at), `set_inactive` (that entry's bound method, or the
        // previous one's while its LostFocus raised).
        const Held stopped = s.frames[base + at];
        const bool prev = lost && at > 0;
        const Held before = prev ? s.frames[base + at - 1] : Held{};
        s.frames.erase(s.frames.begin() + static_cast<std::ptrdiff_t>(base + at));
        if (prev) s.frames.erase(s.frames.begin() + static_cast<std::ptrdiff_t>(base + at - 1));
        const size_t locals = s.frames.size();
        s.frames.push_back(stopped);
        if (prev) s.frames.push_back(before);
        Batch order;
        for (size_t i = locals; i-- > base;)
            if (s.frames[i].pinned) order.v.push_back(pin_ref(s.frames[i]));
        for (size_t i = locals; i < s.frames.size(); ++i)
            if (s.frames[i].pinned) order.v.push_back(pin_ref(s.frames[i]));
        s.frames.resize(base);
        (void)unpin(b, order.v);
        return -1;
    }
    // the loop's end: the iterator and the list go, `node` keeps the last
    if (n > 0) r = end_loop(b, base, /*keep_last=*/true);
    // ai._focused_preprocessors = []; ai._active_nodes = []
    if (r == 0) r = store_root_list(m, b, root, RootList::Focused, kNoNodes);
    if (r == 0) r = store_root_list(m, b, root, RootList::Active, kNoNodes);
    // return: `node`, then `set_inactive` (both the last entry's)
    const int r1 = release_frames(b, base, /*last_first=*/false);
    return (r < 0 || r1 < 0) ? -1 : 0;
}

}  // namespace

int deactivate_tree(Mirror& m, Bridge& b, int64_t root) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    const size_t keys0 = s.keys_used;
    try {
        return deactivate_tree_body(m, b, root);
    } catch (...) {
        unwind_to(frames0, visits0, keys0);  // as tick's
        throw;
    }
}

bool pending_has(int64_t node) {
    for (const Pending& e : st().pending)
        if (e.node == node) return true;
    return false;
}

size_t pending_len() { return st().pending.size(); }

int refresh_conditional(Mirror& m, Bridge& b, int64_t node) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    const size_t keys0 = s.keys_used;
    try {
        if (m.ai_node(node) == nullptr) return fail(kStale);
        return refresh_body(m, b, node);
    } catch (...) {
        unwind_to(frames0, visits0, keys0);  // as tick's
        throw;
    }
}

bool memo_hit(const Mirror& m, int64_t node, int64_t fn_addr, std::span<const int64_t> key,
              int64_t* status) {
    const AiNodeRow* r = m.ai_node(node);
    return r != nullptr && memo_hit_row(*r, fn_addr, key, status);
}

namespace {

int tick_body(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status) {
    State& s = st();
    // A walk deeper than the limit (a cyclic tree): Python's RecursionError,
    // raised by the host (THE DEPTH LIMIT).
    if (s.depth >= kMaxWalkDepth) return fail(kDepthError);
    ++s.counts.walks;
    const uint64_t ops0 = s.total_ops;
    // is_root = _focus_depth == 0; if is_root: <reset>
    const bool is_root = s.depth == 0;
    if (is_root && root_reset(b) < 0) return -1;
    // _focus_depth += 1; try: status = _dispatch_ai(ai, game_time)
    // finally: _focus_depth -= 1
    int64_t result = 0;
    int r;
    {
        DepthScope depth(s.depth);
        r = dispatch(m, b, node, gt, &result);
    }
    // if is_root and ai is not None: the root end
    if (r == 0 && is_root && node != -1) {
        r = reconcile_focus(m, b, node);
        // _flush_pending_got_focus()
        if (r == 0) r = flush_got_focus(m, b);
        if (r == 0) r = reconcile_active(m, b, node);
    }
    if (r < 0) return -1;
    if (s.total_ops == ops0) ++s.counts.bridge_free_walks;
    *status = result;
    return 0;
}

}  // namespace

void note_due(double when) {
    State& s = st();
    if (when < s.min_due) s.min_due = when;
}

double min_due() { return st().min_due; }

void min_due_reset() { st().min_due = std::numeric_limits<double>::infinity(); }

long depth() { return st().depth; }

int release_walk_state(Bridge& b) {
    State& s = st();
    // if _focus_depth != 0: return False
    if (s.depth != 0) return 0;
    bool dropped = s.ooa_ship != -1;
    s.ooa_ship = -1;
    s.ooa_dead = false;
    if (!s.reached->v.empty()) {
        if (reset_list(b, s.reached) < 0) return -1;
        dropped = true;
    }
    if (!s.all->v.empty()) {
        if (reset_list(b, s.all) < 0) return -1;
        dropped = true;
    }
    if (!s.pending.empty()) {
        if (cut_pending(b, 0) < 0) return -1;
        dropped = true;
    }
    return dropped ? 1 : 0;
}

void note_s2_run() { ++st().counts.s2_runs; }

void unpinned(std::vector<PinRef>* out) {
    State& s = st();
    for (const Held& e : s.frames)
        if (!e.pinned) out->push_back(pin_ref(e));
    for (HList* l : {s.reached, s.all})
        for (size_t i = l->pinned; i < l->v.size(); ++i) out->push_back({l->v[i]});
    for (HList* l : s.retired)
        for (size_t i = l->pinned; i < l->v.size(); ++i) out->push_back({l->v[i]});
    for (const Pending& e : s.pending)
        if (!e.pinned) out->push_back({e.node});
}

void mark_pinned() {
    State& s = st();
    for (Held& e : s.frames) e.pinned = true;
    for (HList* l : {s.reached, s.all}) l->pinned = l->v.size();
    for (HList* l : s.retired) l->pinned = l->v.size();
    for (Pending& e : s.pending) e.pinned = true;
}

void uncaptured_visits(std::vector<int64_t>* out) {
    State& s = st();
    for (size_t i = s.captured; i < s.visits.size(); ++i) out->push_back(s.visits[i].node);
}

void mark_captured() {
    State& s = st();
    for (Visit& v : s.visits) v.captured = true;
    s.captured = s.visits.size();
}

size_t captured_visits() { return st().captured; }

const Counts& counts() { return st().counts; }

void note_op(Op op) { count_op(op); }

const char* error() { return st().error; }

}  // namespace dauntless::combat::ai_walk
