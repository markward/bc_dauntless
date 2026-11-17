// The AI walk's core (native App layer Stage 5c, spec
// docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
// R5, R6, R12, R15; plan docs/superpowers/plans/2026-11-16-native-app-stage5c-
// node-table.md P1-P3, P6-P8, P12, P19, P21). Task 5: the skeleton.
//
// This library has NO Python include path (native/src/combat/CMakeLists.txt):
// a Python call here does not compile. The core holds AI rows by HANDLE only
// (mirror.h AiNode rows) and never a row pointer across a bridge call: a
// script run by a bridge op may build AI and grow the tables (R5). Every arm
// that needs Python is one `Bridge` method, implemented in
// native/src/host/aitree.cc (`HostBridge`) with the GIL held, which makes the
// Python calls of that arm in the oracle's statement order
// (tests/helpers/ai_walker_oracle.py, frozen).
//
// THE RULES (each labelled: SDK-forced, our design, platform):
//  - tick() is the oracle's `_tick_ai_python`; dispatch is its
//    `_dispatch_ai`; the root end is `_reconcile_focus`,
//    `_flush_pending_got_focus` and `_reconcile_active` (our design: the
//    statement order is the oracle's, R16).
//  - Dispatch (Task 5): handle -1 is `ai is None` (US_DONE). The node's ship
//    is its row's `ain_ship` (P8: -1 None; a since-freed ship row reads
//    None; -2, an object with no Object row, reads ALIVE, empties the
//    out-of-action slot and is counted). The death check (R12) reads the
//    ship's Object row: not `is_damageable` is alive; else `_dying`, or
//    `_life_time < kDyingThreshold` (objects.DYING_THRESHOLD's constexpr
//    twin), or `_dead`. One verdict per ship per root walk (the one-slot
//    cache, keyed on the ship handle; our design, as the oracle's slot).
//    Then the reached-all dedup by handle, then the row's `ain_kind`
//    (decided once per type at registration, P5): NotStock goes to
//    `foreign` (its `_DISPATCH_BY_TYPE` handler, P7/P19; with the breakdown
//    on the bridge hands that handler to `_timed_dispatch`, after the
//    oracle's handler resolution), a stock kind to `timed` while the
//    breakdown is on (R15), else `run_kind` (Task 5's transitional op,
//    gone in Task 7). Our design.
//  - THE WALK OBSERVER (P6; TEST-ONLY, our design): while
//    `Bridge::observing()` is true, the core calls `observe_root(node)` where
//    `_dispatch_ai` calls `ai.GetShip()`: at every dispatch of a node (the
//    test harness's walk marker is the ROOT's GetShip; it filters).
//  - The root end: the focus reconcile reads the root's previous focus list
//    through `root_list(Focused, load)` (P21, gone in Task 8), sends each
//    departure to `lost_focus`, and stores the reached list through
//    `root_list(Focused, store)`; `flush_got_focus` only when the bridge's
//    pending list is non-empty (P2: its length is a C count, no Python);
//    the activation reconcile reads `root_list(Active, load)`, tests and
//    stores each node's `ain_is_active_in_tree` row (a departure clears it,
//    a reached node sets it) and calls `activation_hook` on an EDGE only,
//    then `root_list(Active, store)`. Each reconciler's `reached` argument is
//    the walk-state list as its statement starts: a root walk nested in the
//    root end (a hook calling tick_ai) replaces the walk state, so the
//    outer root's LATER statements read the inner walk's lists, while a
//    reconciler already running keeps its own (P1: 5a's R10 adoption, no
//    save/restore; Python's argument binding).
//  - THE WALK STATE (P2; our design): the depth, the out-of-action slot
//    (ship handle + verdict), and the reached and reached-all lists as
//    handle vectors. A root walk's start empties them in place (no
//    allocation) unless a running reconciler still holds one, which is then
//    retired and replaced (P1). Pending GotFocus stays bridge-side (an
//    arrival is an edge): the core reads `pending_len()` and truncates
//    through `pending_truncate`.
//  - THE PINS (R6, P3; our design): what the core holds that Python's
//    frames would hold -- each frame's node and the root end's loaded lists
//    and loop variable, the reached and reached-all vectors (retired ones
//    included) -- is pinned by the bridge (an owned reference, through the
//    host's handle -> object table) at the entry of every bridge op, each
//    entry exactly once (`unpinned` / `mark_pinned`). A pinned item is
//    released, through `unpin`, at the statement where Python released it:
//    a frame's exit, a loop's end, the next root walk's start, a rollback's
//    `del l[n:]`, or `release_walk_state`. A walk that never entered the
//    bridge pinned nothing and releases nothing. The ship (an Object row)
//    is not pinned: the host has no handle -> object table for Object rows,
//    and a ship's own finaliser is a row free deferred to the drain (an
//    accepted divergence, aitree.h).
//  - Errors: an op returns -1 with a Python error pending; the core unwinds
//    at that statement (frames release their pins on the way out). The
//    core's own errors (a stale node handle) also return -1, with `error()`
//    naming them and no Python error set: the host raises it.
//  - Constants (R15): US_* / PS_* are ai.py's, pinned by
//    tests/unit/test_ai_walk_core.py; kDyingThreshold is objects.py's
//    DYING_THRESHOLD (R12), pinned there too.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <vector>

#include "dauntless/combat/mirror.h"

namespace dauntless::combat::ai_walk {

inline constexpr int64_t kUsActive = 0, kUsDone = 1, kUsDormant = 2;  // R15: ai.py's
inline constexpr int64_t kPsNormal = 0, kPsSkipActive = 1, kPsSkipDormant = 2,
                         kPsDone = 3, kPsInvalid = 4;
inline constexpr double kDyingThreshold = 1.0e6;  // R12: objects.py DYING_THRESHOLD

// The row's `ain_kind` (aitree.cc kind_of; native_combat._flags).
enum class NodeKind : int64_t {
    NotStock, Plain, PriorityList, Sequence, Random, Conditional, Preprocessing, Builder
};
enum class RootList : int { Focused = 0, Active = 1 };
enum class Op : int {
    RunKind, Foreign, Timed, LostFocus, FlushGotFocus, PendingTruncate,
    ActivationHook, RootList, ObserveRoot, Unpin,
    /* Task 6 */ QueueGotFocus, PlainStep, PreprocessStep,
    SelectTargetInit, ArityProbe, ActivateBuilder,
    /* Task 7 */ EvalConditional, ConditionStatus, RandomDraw, ChildEntry,
    /* Task 8 */ StoreRootKeep, GetAI, RootDone, kCount
};

// The ops' names in snake case, by Op (aitree_bridge_counts' keys).
const char* op_name(Op op);

// Each op: 0, or -1 with a Python error pending (the core unwinds at that
// statement). Every op starts with the P3 pin step (the bridge's job).
class Bridge {
public:
    virtual ~Bridge() = default;
    // A stock kind's handler, the transitional op (gone in Task 7): the
    // per-kind handler in aitree.cc, *status its exact-int result.
    virtual int run_kind(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;
    // NotStock: `_DISPATCH_BY_TYPE` / `_resolve_dispatch`, a None handler's
    // `ai._status`, else the handler (through `_timed_dispatch` with the
    // breakdown on); *status the result, an exact int within int64, else
    // TypeError naming the handler (P19).
    virtual int foreign(int64_t node, double gt, int64_t* status) = 0;
    // A stock kind with the breakdown on: `_timed_dispatch(_tick_<kind>,
    // ai, game_time)`, *status as for foreign.
    virtual int timed(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;
    virtual int lost_focus(int64_t node) = 0;        // `_dispatch_lost_focus`'s body
    virtual int flush_got_focus() = 0;               // `_flush_pending_got_focus`'s body
    virtual size_t pending_len() const = 0;          // P2: no Python
    virtual int pending_truncate(size_t n) = 0;      // PF4: del _pending_got_focus[n:]
    virtual int activation_hook(int64_t node, bool activated) = 0;  // _on_(de)activated
    // P21 (gone in Task 8): load = getattr(root, name, ()) into *handles
    // (each a node's handle; a row-less member raises R3's TypeError);
    // store = setattr(root, name, list(handles)).
    virtual int root_list(int64_t root, RootList which, bool store,
                          std::vector<int64_t>* handles) = 0;
    virtual int observe_root(int64_t node) = 0;      // TEST-ONLY observer (P6)
    virtual int unpin(std::span<const int64_t> handles) = 0;  // P3, released in span order
    virtual bool breakdown() const = 0;              // `_AI_BREAKDOWN is not None` (R15)
    virtual bool observing() const = 0;              // the observer is set (P6)
};

struct Counts {
    uint64_t walks = 0;             // tick() calls (aitree_walk_counts()[0])
    uint64_t bridge_free_walks = 0; // tick() calls during which no op ran
    uint64_t death_checks = 0;      // death-check computations (R12, P8)
    // native runs of the focus reconcile, the flush statement and the
    // activation reconcile, then activation tests that found no edge
    std::array<uint64_t, 3> reconcile{};
    uint64_t no_edge_tests = 0;
    std::array<uint64_t, size_t(Op::kCount)> ops{};
    std::array<uint64_t, 8> kind_runs{};  // by NodeKind (Plain..Builder)
};

// tick_ai's body: the walk of one subtree (node -1: `ai is None`).
int tick(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status);

// The walk's min-due slot (P12: a C double): `if when < slot: slot = when`.
void note_due(double when);
double min_due();
void min_due_reset();  // float("inf")

long depth();

// 5a's release_walk_state (the oracle's release_root_scratch): 1 dropped
// something, 0 not (or inside a walk: depth != 0), -1 an op failed.
int release_walk_state(Bridge& b);

// The walk-state API for the transitional handlers (deleted with them in
// Task 7). reached_push: `_reached_this_tick.append(node)`.
void reached_push(int64_t node);
size_t reached_len();
size_t reached_all_len();
// The rollback's statements in its order: del reached[focus_n:],
// reached_all[all_n:] (their pinned items released) and, through
// b.pending_truncate, pending[pending_n:] (only when pending_len() >
// pending_n); the reached-all dedup set follows the vector.
int reached_truncate(Bridge& b, size_t focus_n, size_t all_n, size_t pending_n);
// A transitional handler's run of `kind` (aitree_walk_counts).
void note_kind_run(NodeKind kind);

// P3: every held handle not pinned yet, appended to *out (frames first,
// then the reached lists, then retired lists); then mark_pinned() marks
// exactly those pinned. Nothing else may run between the two.
void unpinned(std::vector<int64_t>* out);
void mark_pinned();

const Counts& counts();
// The core's own error (a -1 with no Python error pending), or "".
const char* error();

}  // namespace dauntless::combat::ai_walk
