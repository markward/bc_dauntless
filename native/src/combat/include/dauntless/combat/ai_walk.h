// The AI walk's core (native App layer Stage 5c, spec
// docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
// R5, R6, R12, R15; plan docs/superpowers/plans/2026-11-16-native-app-stage5c-
// node-table.md P1-P3, P6-P8, P11, P12, P19, P21). Task 5: the skeleton;
// Task 6: the leaf kinds (PlainAI, PreprocessingAI, BuilderAI).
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
//    breakdown is on (R15), a leaf kind (Plain, Preprocessing, Builder) to
//    its body here (Task 6), else `run_kind` (the containers' transitional
//    op, gone in Task 7). Our design.
//  - THE LEAF KINDS (Task 6, plan P11; our design): `_tick_plain`,
//    `_tick_preprocessing` and `_tick_builder` statement by statement on
//    the rows. Each arm that calls Python is ONE op, and only that arm:
//    a due PlainAI step (`plain_step`), a due PreprocessingAI step
//    (`preprocess_step`: the script step, our 5a preprocessor kinds, the
//    FireScript sync gate and call, the reschedule, and the PS_* tests on
//    the raw result), the GotFocus queue while `_got_focus_called` is clear
//    (`queue_got_focus`), the SelectTarget gate while the row's DamageEvent
//    flag asks (`select_target_init`, R14), the arity probe when the row
//    cannot prove a hit (`arity_probe`, R8), and the builder's activation
//    (`activate_builder`). The status gate, `_has_focus`, the reached push,
//    the not-due arms with their `_note_due`, the arity hit, the
//    `_interruptable` bypass (from the contained node's row), the PS_*
//    mapping, `_retain_subtree_focus` and the contained-done fold run here.
//    A contained reference the row cannot follow (-2, an object with no
//    AiNode row; or -1 where Python reads `None._status`) goes to `bad_ref`,
//    which raises Python's error there (R3's TypeError naming the type, P7:
//    5a's IsInterruptable type-test arm is gone). `_retain_subtree_focus`
//    follows the rows while every node it meets is a stock kind whose
//    `_contained_ai` / `_ais` are its mirrored descriptors and every `_ais`
//    is well formed (`ain_ais_shape_ok`); otherwise the whole statement is
//    the `retain_subtree_focus` op, before the core pushed anything.
//  - THE VISIT LOCALS (Task 6; our design): a PreprocessingAI visit's
//    Python locals -- `inst` and `method`, which a later statement uses
//    (the arity test, the step) after an op may have rebound the node's
//    fields (test_ai_node_memos.py's mid-visit rebinding), and the locals
//    its ops assign (the step's `nxt`, ...), which Python's frame keeps
//    until it returns -- live in a bridge-side record. The core keeps a
//    stack of live visits; the bridge captures a record for each one at
//    the first op entered while it is live (its `inst` / `method` read from
//    the node's `__dict__`: no Python ran between the visit's start and
//    that op), and the leaf ops work on the top record. A captured record
//    is released at the visit's return, through `unpin(handles, 1)`: its
//    locals up to `contained` in co_varnames order, then the frame's held
//    handles (`contained`), then the rest. A visit that saw no op captures
//    nothing.
//  - THE DEPTH LIMIT (our design): a walk deeper than kMaxWalkDepth (a
//    cyclic tree) fails with kDepthError, which the host raises as
//    RecursionError. Core-to-core recursion has no Python frame, so
//    Py_EnterRecursiveCall cannot see it.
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
//    accepted divergence, aitree.h). Python's `_ooa_cache[0]` kept the ship
//    until the NEXT root walk's start (or release_root_scratch); natively a
//    node's `_ship` keeps it while the walk state holds the node, so the
//    window is a ship whose root was not pushed (out of action: dispatch
//    returns before the reached-all push), freed when its tree goes.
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
    /* Task 8 */ StoreRootKeep, GetAI, RootDone,
    /* Task 6, beyond the plan's list */ RetainSubtreeFocus, BadRef, kCount
};

// The deepest walk the core recurses into (our design; Python's default
// recursion limit), and its error.
inline constexpr long kMaxWalkDepth = 1000;
inline constexpr char kDepthError[] =
    "maximum recursion depth exceeded in the AI tree walk";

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
    // P3: the handles, in span order. `visits` (0 or 1): first release the
    // top visit record (THE VISIT LOCALS) -- its locals before `contained`
    // in co_varnames order, then the handles, then its remaining locals.
    virtual int unpin(std::span<const int64_t> handles, size_t visits) = 0;
    virtual bool breakdown() const = 0;              // `_AI_BREAKDOWN is not None` (R15)
    virtual bool observing() const = 0;              // the observer is set (P6)

    // ── Task 6: the leaf kinds' Python arms (P11). The visit's `inst` /
    // `method` are the top visit record (THE VISIT LOCALS). ──
    // `_queue_got_focus(node)` after its latch test (the core read
    // `ain_got_focus_called == 0`): the focus instance, the dedup, the append.
    virtual int queue_got_focus(int64_t node) = 0;
    // A due PlainAI step: `inst = ai.GetScriptInstance()` to `_note_due`
    // (it writes ain_status / ain_next_update_time through the descriptors).
    virtual int plain_step(int64_t node, double gt) = 0;
    // A due PreprocessingAI step, `arity` the visit's: the call under the
    // script-step policy (our 5a kinds included), `result is None`,
    // `ai._last_preprocess_status = result` (P17), the FireScript sync, the
    // reschedule, `_note_due`; then the mapping's tests on the RAW result in
    // the oracle's order: *result is kPsSkipActive, kPsSkipDormant, the
    // stored status (3 or 4) when `result != PS_NORMAL`, else kPsNormal.
    virtual int preprocess_step(int64_t node, double gt, int64_t arity, int64_t* result) = 0;
    // The SelectTarget gate (R14) asked of Python: the DamageEvent / pCodeAI
    // / sentinel reads, ain_select_latched set when the sentinel reads true
    // on a flag-1 instance, `_ensure_select_target_initialized(inst)`.
    virtual int select_target_init(int64_t node) = 0;
    // The arity statement when the row proves no hit (R8): the cache test,
    // the probe on a miss and its write; *arity the visit's arity.
    virtual int arity_probe(int64_t node, int64_t* arity) = 0;
    virtual int activate_builder(int64_t node) = 0;  // `_activate_builder(ai)`
    // `_retain_subtree_focus(ai)` whole, for a subtree the rows cannot
    // follow (THE LEAF KINDS above).
    virtual int retain_subtree_focus(int64_t node) = 0;
    // `node`'s reference `field` cannot be followed: read it through Python
    // and raise there (R3's TypeError naming a row-less object's type, or
    // the AttributeError of `None._status`). Always -1.
    virtual int bad_ref(int64_t node, Field field) = 0;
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

// A leaf kind's handler (`_tick_plain` / `_tick_preprocessing` /
// `_tick_builder`) run on `node` as a call, outside a dispatch (ai_driver's
// forwarders through aitree_run: the breakdown's `_timed_dispatch`, tests).
// Any other kind: -1 with error() set.
int run_leaf(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status);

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
// THE VISIT LOCALS: every live PreprocessingAI visit not captured yet, its
// node, outermost first; then mark_captured() marks exactly those
// captured. captured_visits(): how many records the bridge holds.
void uncaptured_visits(std::vector<int64_t>* out);
void mark_captured();
size_t captured_visits();

const Counts& counts();
// The core's own error (a -1 with no Python error pending), or "".
const char* error();

}  // namespace dauntless::combat::ai_walk
