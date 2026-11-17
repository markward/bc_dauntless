// The AI walk's core (native App layer Stage 5c Tasks 5-6) -- see ai_walk.h.
//
// THE REFERENCE is the frozen oracle, tests/helpers/ai_walker_oracle.py:
// `_tick_ai_python`, `_dispatch_ai`, `_reconcile_focus`,
// `_flush_pending_got_focus`, `_reconcile_active`, `release_root_scratch`,
// `_dispatch_priority_child`'s rollback, and (Task 6) `_tick_plain`,
// `_tick_preprocessing`, `_tick_builder`, `_retain_subtree_focus` and
// `_queue_got_focus`'s latch test; each step names the statement it stands
// for. No Python include path: every Python arm is a Bridge op.
#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/ai_walk.h"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

namespace dauntless::combat::ai_walk {
namespace {

// A handle a frame holds (a Python frame's local, or a loaded list's item
// while its loop runs), and whether a bridge op pinned it (P3).
struct Held {
    int64_t h;
    bool pinned;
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
    size_t captured = 0;               // how many of them (a prefix) are captured
    double min_due = std::numeric_limits<double>::infinity();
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

void note_op(Op op) {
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

// One `unpin` op releasing the top `visits` visit records, then `hs`.
int unpin(Bridge& b, const std::vector<int64_t>& hs, size_t visits = 0) {
    if (hs.empty() && visits == 0) return 0;
    note_op(Op::Unpin);
    return b.unpin(hs, visits);
}

// The pinned items of l.v[from:], last first (a list dealloc's and `del
// l[n:]`'s order), into *out; then l.v cut to `from`.
void cut(HList& l, size_t from, std::vector<int64_t>* out) {
    if (from >= l.v.size()) return;
    for (size_t i = std::min(l.pinned, l.v.size()); i > from; --i) out->push_back(l.v[i - 1]);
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
        std::vector<int64_t> drop;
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
    std::vector<int64_t> drop;
    cut(*l, 0, &drop);
    s.pool.push_back(l);
    return unpin(b, drop);
}

void hold(int64_t h) { st().frames.push_back({h, false}); }

// Frame entries [from, to) released (pinned ones through unpin, in the
// given order) and erased; `to` is the top of the stack.
int release_frames(Bridge& b, size_t from, bool last_first) {
    State& s = st();
    std::vector<int64_t> drop;
    if (last_first) {
        for (size_t i = s.frames.size(); i > from; --i)
            if (s.frames[i - 1].pinned) drop.push_back(s.frames[i - 1].h);
    } else {
        for (size_t i = from; i < s.frames.size(); ++i)
            if (s.frames[i].pinned) drop.push_back(s.frames[i].h);
    }
    s.frames.resize(from);
    return unpin(b, drop);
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

bool is_leaf(NodeKind k) {
    return k == NodeKind::Plain || k == NodeKind::Preprocessing || k == NodeKind::Builder;
}

int leaf(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status);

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
    // return handler(ai, game_time): a leaf kind here (Task 6), a container
    // through the transitional op (Task 7)
    if (is_leaf(kind)) return leaf(m, b, node, kind, gt, status);
    note_op(Op::RunKind);
    return b.run_kind(node, kind, gt, status);
}

// `_reconcile_focus(root_ai, _reached_this_tick)`'s body.
int reconcile_focus(Bridge& b, int64_t root) {
    State& s = st();
    ++s.counts.reconcile[0];
    HList* reached = s.reached;  // the argument, bound as the statement starts
    use(reached);
    const size_t base = s.frames.size();
    // for node in getattr(root_ai, "_focused_preprocessors", ()):
    int r;
    {
        std::vector<int64_t> prev;
        note_op(Op::RootList);
        r = b.root_list(root, RootList::Focused, /*store=*/false, &prev);
        if (r == 0)
            for (int64_t h : prev) hold(h);
    }
    const size_t n = s.frames.size() - base;
    //     if id(node) not in reached_ids: _dispatch_lost_focus(node)
    for (size_t i = 0; r == 0 && i < n; ++i) {
        const int64_t h = s.frames[base + i].h;
        if (!contains(reached->v, h)) {
            note_op(Op::LostFocus);
            r = b.lost_focus(h);
        }
    }
    if (r == 0 && n > 0) r = end_loop(b, base, !contains(reached->v, s.frames.back().h));
    // root_ai._focused_preprocessors = list(reached)
    if (r == 0) {
        note_op(Op::RootList);
        r = b.root_list(root, RootList::Focused, /*store=*/true, &reached->v);
    }
    // return: the locals go in co_varnames order (root_ai, reached,
    // reached_ids, node): `reached`, then the loop variable
    const int r2 = unuse(b, reached);
    const int r1 = release_frames(b, base, /*last_first=*/false);
    return (r < 0 || r1 < 0 || r2 < 0) ? -1 : 0;
}

// `node.SetActive()` / `node.SetInactive()`: the stock body on the row
// (5a Task 6c), the hook on an edge only.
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
    int r;
    // for node in getattr(root_ai, "_active_nodes", ()):
    {
        std::vector<int64_t> prev;
        note_op(Op::RootList);
        r = b.root_list(root, RootList::Active, /*store=*/false, &prev);
        if (r == 0)
            for (int64_t h : prev) hold(h);
    }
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
    if (r == 0) {
        note_op(Op::RootList);
        r = b.root_list(root, RootList::Active, /*store=*/true, &reached->v);
    }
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
    if (b.pending_len() > 0) {
        note_op(Op::PendingTruncate);
        if (b.pending_truncate(0) < 0) return -1;
    }
    return 0;
}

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

// `_queue_got_focus(node)`: its first statement, `if node._got_focus_called:
// return`, on the row; the rest is the op.
int queue_got_focus(const Mirror& m, Bridge& b, int64_t node) {
    const AiNodeRow* r = m.ai_node(node);
    if (r == nullptr) return fail(kStale);
    if (r->ain_got_focus_called != 0) return 0;
    note_op(Op::QueueGotFocus);
    return b.queue_got_focus(node);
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
// back until the walk is done; a node the rows cannot follow (a -2, a
// NotStock node whose `_contained_ai` / `_ais` are plain attributes, a
// malformed `_ais`) hands the whole statement to the bridge.
int retain_subtree_focus(const Mirror& m, Bridge& b, int64_t ai) {
    const AiNodeRow* r = m.ai_node(ai);
    if (r == nullptr) return fail(kStale);
    // node = ai._contained_ai; if node is None: return
    const int64_t first = r->ain_contained;
    if (first == -1) return 0;
    std::vector<int64_t> stack{first}, found;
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
        if ((x->ain_isa & kIsaAis) != 0) {
            if (x->ain_ais_shape_ok == 0) {
                rows_follow = false;
                break;
            }
            for (int64_t c : x->ain_ais) stack.push_back(c);
        }
    }
    if (!rows_follow) {
        note_op(Op::RetainSubtreeFocus);
        return b.retain_subtree_focus(ai);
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
    std::vector<int64_t> drop;
    for (size_t i = base; i < s.frames.size(); ++i)
        if (s.frames[i].pinned) drop.push_back(s.frames[i].h);
    s.frames.resize(base);
    const int r2 = unpin(b, drop, v.captured ? 1 : 0);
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

int leaf(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status) {
    switch (kind) {
        case NodeKind::Plain: return plain(m, b, node, gt, status);
        case NodeKind::Preprocessing: return preprocessing(m, b, node, gt, status);
        case NodeKind::Builder: return builder(m, b, node, gt, status);
        default: break;
    }
    return fail("aitree: run_leaf was given a kind that is not a leaf");
}

const char* const kOpNames[] = {
    "run_kind", "foreign", "timed", "lost_focus", "flush_got_focus", "pending_truncate",
    "activation_hook", "root_list", "observe_root", "unpin",
    "queue_got_focus", "plain_step", "preprocess_step",
    "select_target_init", "arity_probe", "activate_builder",
    "eval_conditional", "condition_status", "random_draw", "child_entry",
    "store_root_keep", "get_ai", "root_done",
    "retain_subtree_focus", "bad_ref",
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
void unwind_to(size_t frames0, size_t visits0) {
    State& s = st();
    if (s.frames.size() > frames0) s.frames.resize(frames0);
    while (s.visits.size() > visits0) {
        if (s.visits.back().captured) --s.captured;
        s.visits.pop_back();
    }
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
    try {
        return tick_body(m, b, node, gt, status);
    } catch (...) {
        // An exception unwinding the walk (out of memory): the frames and
        // visits this walk pushed go, their pins and visit records left held
        // (our design: the process is out of memory; nothing is released
        // into a half-unwound walk). The bridge drops its records past
        // captured_visits() without releasing them.
        unwind_to(frames0, visits0);
        throw;
    }
}

int run_leaf(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status) {
    State& s = st();
    const size_t frames0 = s.frames.size();
    const size_t visits0 = s.visits.size();
    try {
        if (!is_leaf(kind)) return fail("aitree: run_leaf was given a kind that is not a leaf");
        if (m.ai_node(node) == nullptr) return fail(kStale);
        return leaf(m, b, node, kind, gt, status);
    } catch (...) {
        unwind_to(frames0, visits0);  // as tick's
        throw;
    }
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
        r = reconcile_focus(b, node);
        if (r == 0) {
            // _flush_pending_got_focus(): `if not _pending_got_focus:
            // return` read in C (P2)
            ++s.counts.reconcile[1];
            if (b.pending_len() > 0) {
                note_op(Op::FlushGotFocus);
                r = b.flush_got_focus();
            }
        }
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
    if (b.pending_len() > 0) {
        note_op(Op::PendingTruncate);
        if (b.pending_truncate(0) < 0) return -1;
        dropped = true;
    }
    return dropped ? 1 : 0;
}

void reached_push(int64_t node) { st().reached->v.push_back(node); }

size_t reached_len() { return st().reached->v.size(); }

size_t reached_all_len() { return st().all->v.size(); }

int reached_truncate(Bridge& b, size_t focus_n, size_t all_n, size_t pending_n) {
    State& s = st();
    // del _reached_this_tick[focus_n:]
    {
        std::vector<int64_t> drop;
        cut(*s.reached, focus_n, &drop);
        if (unpin(b, drop) < 0) return -1;
    }
    // del _reached_this_tick_all[all_n:]   (the ids set follows the list)
    {
        std::vector<int64_t> drop;
        cut(*s.all, all_n, &drop);
        if (unpin(b, drop) < 0) return -1;
    }
    // del _pending_got_focus[pending_n:]
    if (b.pending_len() > pending_n) {
        note_op(Op::PendingTruncate);
        return b.pending_truncate(pending_n);
    }
    return 0;
}

void note_kind_run(NodeKind kind) {
    const auto i = static_cast<size_t>(kind);
    if (i < 8) ++st().counts.kind_runs[i];
}

void unpinned(std::vector<int64_t>* out) {
    State& s = st();
    for (const Held& e : s.frames)
        if (!e.pinned) out->push_back(e.h);
    for (HList* l : {s.reached, s.all})
        for (size_t i = l->pinned; i < l->v.size(); ++i) out->push_back(l->v[i]);
    for (HList* l : s.retired)
        for (size_t i = l->pinned; i < l->v.size(); ++i) out->push_back(l->v[i]);
}

void mark_pinned() {
    State& s = st();
    for (Held& e : s.frames) e.pinned = true;
    for (HList* l : {s.reached, s.all}) l->pinned = l->v.size();
    for (HList* l : s.retired) l->pinned = l->v.size();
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

const char* error() { return st().error; }

}  // namespace dauntless::combat::ai_walk
