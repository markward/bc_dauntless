// The AI walk's core (native App layer Stage 5c, spec
// docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design.md
// R5, R6, R10-R12, R15; plan docs/superpowers/plans/2026-11-16-native-app-
// stage5c-node-table.md P1-P3, P6-P8, P11, P12, P14, P19, P20). Task 5:
// the skeleton; Task 6: the leaf kinds (PlainAI, PreprocessingAI,
// BuilderAI); Task 7: the containers (PriorityListAI, SequenceAI, RandomAI,
// ConditionalAI) and the condition evaluation (R7, R8); Task 8: the root's
// lists in its row (R10) and the roster's ops (R11). P21's transitional
// `root_list` op is gone.
//
// This library has NO Python include path (native/src/combat/CMakeLists.txt):
// a Python call here does not compile. The core holds AI rows by HANDLE only
// (mirror.h AiNode rows) and never a row pointer across a bridge call: a
// script run by a bridge op may build AI and grow the tables (R5). Every arm
// that needs Python is one `Bridge` method, implemented in
// native/src/host/aitree.cc (`HostBridge`) with the GIL held, which makes the
// Python calls of that arm in the oracle's statement order (the frozen
// Python walker, tests/helpers/ai_walker_oracle.py, retired at native App
// layer Stage 7c's close for the vectors it recorded,
// tests/fixtures/ai_walk_vectors/).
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
//    breakdown is on (R15), else to its body here (Tasks 6-7). Our design.
//  - THE LEAF KINDS (Task 6, plan P11; our design): `_tick_plain`,
//    `_tick_preprocessing` and `_tick_builder` statement by statement on
//    the rows. Each arm that calls Python is ONE op, and only that arm:
//    a due PlainAI step (`plain_step`), a due PreprocessingAI step
//    (`preprocess_step`: the script step, our 5a preprocessor kinds, the
//    FireScript sync gate and call, the reschedule, and the PS_* tests on
//    the raw result), the GotFocus queue's Python arm (`focus_hook` Queue,
//    only for a node the rows cannot describe: THE FOCUS EDGES), the
//    SelectTarget gate while the row's DamageEvent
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
//    follows the rows while every node it meets is a stock kind (not
//    NotStock) and has a row; a -2 (a `_contained_ai` or a `_ais` member
//    with no AiNode row, None included) or a NotStock node hands the whole
//    statement to the `retain_subtree_focus` op, before the core pushed
//    anything. On the rows a node's `_contained_ai` is
//    followed only when its class declares that owned descriptor
//    (`ain_isa`: ConditionalAI, PreprocessingAI) and its `_ais` only when
//    its class declares that one (PriorityListAI, SequenceAI, RandomAI).
//    A DIVERGENCE (Stage 5c final review M4; our design): the oracle's
//    `n.__dict__.get(...)` also follows a plain instance attribute of
//    either name on a stock-kind node whose class does not declare it (a
//    PlainAI subclass carrying a `_contained_ai`); the core does not. No
//    row can record such an attribute, and probing each node's dict would
//    add a lookup per node to every retain, the hottest skip path (an
//    evading ship's AvoidObstacles). Only test types reach it: no engine
//    or SDK code writes either name on such a class.
//  - THE CONTAINERS (Task 7; our design): `_tick_priority_list` (its
//    ConditionalAI refresh, the dormant-PreprocessingAI probe gated on its
//    due time, with `_note_due_ret`, `_dispatch_priority_child` with its
//    rollback of focus, reached-all and pending GotFocus, and the all-done
//    tail), `_tick_sequence` (with `_wrap_or_finish`), `_tick_random` and
//    `_tick_conditional`, statement by statement on the rows. A Python arm
//    is one op: the RandomAI draw (`random_draw`: `random.choice` stays a
//    Python call, the shared stream, one per draw in the walk's order), an
//    EvalFunc call (`eval_conditional`, a memo miss), and a child-list read
//    the row cannot make (`child_entry`, R7 below).
//  - THE CONDITION EVALUATION (Task 7, R8; our design): a status is the
//    Condition row's `cond_status` (Stage 7c Task 3: TGCondition `_status`
//    is OwnedScalar(int), so the row always holds it; P14's bridge read and
//    its op are gone, and a bool status reads as int(True)). The memo's hit
//    (`cache[0] is eval_fn and cache[1] == key`) is tested on the row: the
//    entry's function address against `ain_eval_fn_addr` and the key
//    element for element (memo_hit_row). The contained-DONE fold stays
//    outside the memo. A condition list member with no row (or None) raises
//    through bad_ref (P7: 5a's `GetStatus` type-test arm is gone).
//    SDK-forced: the EvalFunc and the RNG stream are Python's.
//  - R7, LIVE CHILD LISTS (Task 7; Stage 7c Task 3 §5; SDK-forced fidelity,
//    scripts edit trees mid-walk; the design is ours): `_ais` is OWNED by
//    the row with a version (`ain_ais_version`): an assignment (a REBIND:
//    RemoveAI on a PriorityList, RemoveAIByPriority) takes a fresh one, an
//    in-place AddAI / Sequence RemoveAI / RemoveAIByIndex (an EDIT) keeps
//    it. A `for` over `ai._ais` (the priority list's loop, its all-done
//    generator, `_wrap_or_finish`'s re-arm) records the version at its
//    start and holds the list (the iterator's reference: pinned by the
//    bridge at the next op, released where Python's iterator lets it go).
//    Each step reads `ain_ais[i]` from the row while the row is still on
//    that version, ending at its current length, so an in-place AddAI
//    (append + sort) is seen at the next index; a -2 entry there is
//    `child_entry`'s read of the attribute. Once an op rebinds the list the
//    loop has DIVERGED: every step is `child_entry` on the recorded version,
//    which reads the STASH the rebind saved into the loop's pin (the old
//    handles and members, aitree_set_children), unpacking as Python does
//    and raising its errors. The Sequence's `ai._ais[idx]`, `len` and every
//    truth test are fresh row reads (a -2 entry or an index out of range:
//    `child_entry`'s read of the attribute).
//  - THE VISIT LOCALS (Task 6; our design): a PreprocessingAI visit's
//    Python locals -- `inst` and `method`, which a later statement uses
//    (the arity test, the step) after an op may have rebound the node's
//    fields (test_ai_node_memos.py's mid-visit rebinding), and the locals
//    its ops assign (the step's `nxt`, ...), which Python's frame keeps
//    until it returns -- live in a bridge-side record. The core keeps a
//    stack of live visits; the bridge captures a record for each one at
//    the first op entered while it is live (its `inst` / `method` read from
//    the node's kept fields -- the row's presence, then its `<name>_keep`,
//    Stage 7c Task 3: no Python ran between the visit's start and
//    that op), and the leaf ops work on the top record. A captured record
//    is released at the visit's return, through `unpin(handles, 1)`: its
//    locals up to `contained` in co_varnames order, then the frame's held
//    handles (`contained`), then the rest. A visit that saw no op captures
//    nothing. A record's release names its node (`unpin`'s `visit`): the
//    bridge checks it is the top record (Task 6 review n4).
//  - THE DEPTH LIMIT (our design): a walk deeper than kMaxWalkDepth (a
//    cyclic tree) fails with kDepthError, which the host raises as
//    RecursionError. Core-to-core recursion has no Python frame, so
//    Py_EnterRecursiveCall cannot see it.
//  - THE WALK OBSERVER (P6; TEST-ONLY, our design): while
//    `Bridge::observing()` is true, the core calls `observe_root(node)` where
//    `_dispatch_ai` calls `ai.GetShip()`: at every dispatch of a node (the
//    test harness's walk marker is the ROOT's GetShip; it filters).
//  - The root end: the focus reconcile reads the root's previous focus list
//    from its row (`ain_focused`, R10; unset reads empty, the oracle's
//    `getattr(root_ai, name, ())`), sends each departure to the native
//    `lost_focus` (THE FOCUS EDGES), and stores the reached list into the
//    row; then the GotFocus flush (THE FOCUS EDGES); the activation
//    reconcile reads `ain_active`, tests and
//    stores each node's `ain_is_active_in_tree` row (a departure clears it,
//    a reached node sets it) and on an EDGE only runs the node's hook,
//    then stores the reached-all list.
//  - THE ACTIVATION EDGES (Stage 9+10 Task B1, spec
//    2026-11-19-native-app-stage9-10 §5.2 B-E1/E3; our design unless
//    labelled): on an edge the row's `ain_hook` decides the hook. 0
//    (ArtificialIntelligence's empty `_on_activated` / `_on_deactivated`):
//    nothing. 1 (ConditionalAI's, trusted only on a row with the
//    ConditionalAI isa bit, A2 review M4): the condition loop here, over
//    `ain_conditions` as it was when the loop began (Python iterated the
//    tuple it read; each member held as that tuple held it), each member
//    through condition_set_active (a member with no Condition row raises
//    through bad_ref at its place, P7). 2: `activation_hook`, Python's own
//    method lookup. A condition's SetActive / SetInactive: `cond_hook` 2 is
//    the `condition_activate` op (its class's own method); 0 / 1 the stock
//    body here: `_active` written FIRST (SDK-observable: an Activate reads
//    it), then for 1 (ConditionScript's) the instance's Activate /
//    Deactivate through `condition_hook` unless the row proves there is
//    none (no instance, or a NONE flag). ConditionScript's body writes
//    `_active` natively only while its super() target (the next
//    SetActive / SetInactive in the MRO after ConditionScript) is
//    TGCondition's own, as defined; else the `condition_super` op makes
//    that super() call in Python (a patched TGCondition, a mixin between
//    them; B1 review I-1). A condition shared by two nodes is set by each.
//    Every SKIP (hook 0, the native loop for 1, a stock condition body, a
//    NONE flag) is taken only after `verdict_state` says Current: the
//    cached verdict holds for the class as it is NOW (else, Stale, the
//    `refresh_verdict` op decides it again first: A3 review M5, a method
//    patched on after the verdict was cached is CALLED), and the object's
//    own instance dict does not override that hook name (else, Override,
//    the Python path: the B1 review M-1 ruling). An in-place `__code__`
//    swap of a stock hook keeps its identity and is not seen (accepted).
//    So an edge on nodes and conditions with no hook makes no op and no
//    CPython call. After a Stale verdict is decided again (`refresh_verdict`),
//    the state is asked once more: an instance-dict override present then
//    still wins (B1 re-review R-1).
//  - THE FOCUS EDGES (Stage 9+10 Task B2, spec §5.2 B-E4; our design unless
//    labelled). A node's FOCUS instance is the oracle's
//    `_focus_instance_of`: `_script_instance` when not None, else
//    `_preprocessing_instance`. The row speaks for it only with the PlainAI
//    or PreprocessingAI isa bit (A2 review M4): the owned fields' presence
//    (`ain_script_inst_set`, `ain_pre_inst_set`) and its GotFocus /
//    LostFocus flags (`ain_focus_got` / `ain_focus_lost`, METHOD_NONE /
//    CLASS / ASK, A2). Any other row, or a `verdict_state(node, Focus)`
//    that answers Override (the node's own dict, or for a PlainAI with no
//    PreprocessingAI bit its class, holds a focus name the flags cannot
//    speak for), takes Python's path through the `focus_hook` op.
//    * The queue (`_queue_got_focus`): the latch on the row; no focus
//      instance -> nothing; already pending -> nothing (dedup on the core's
//      vector of node handles); else the entry: the node, its instance
//      CAPTURED (`focus_capture`, a non-op strong reference, every entry
//      with an instance: Python's tuple held it, so a mid-walk rebind still
//      calls the old one and the old one lives until the flush returns;
//      our design, a superset of the spec's "flagged only"), and the
//      GotFocus flag as it was. A node the rows cannot describe: the
//      `focus_hook(Queue)` op decides the instance in Python and captures it.
//    * The flush (`_flush_pending_got_focus`): the vector moved out (the
//      oracle's `pending = list(...)`, `del pending[:]`; a nested root walk
//      starts its own), each node held by this frame; per entry: latch set
//      -> skip; a non-NONE flag, or a captured instance whose class no
//      longer proves "no GotFocus" (`capture_has_no_hook`: no Python code;
//      a class patched on between the queue and the flush included) ->
//      `focus_hook(Got)` on the captured instance (the script-step policy);
//      then the latch, on the row.
//    * A departure (`_dispatch_lost_focus`; also the forwarder's body):
//      `focus_hook(Lost)` (the CURRENT focus instance, Python's lookup)
//      unless the row proves there is nothing to call (no instance, or a
//      NONE flag), once `verdict_state(node, Focus, false)` says Current;
//      then `_has_focus` and `_got_focus_called` cleared on the row.
//    * Releases: an entry's node is pinned as the tuple held it (THE PINS:
//      `unpinned` reports a pending node until an op's pin step takes it).
//      A cut (the rollback's `del l[n:]`, a root walk's reset,
//      release_walk_state) releases the entries last first, each its
//      capture and THEN its node, as the tuple's dealloc did (B2 review
//      M-1); the flush's return releases the list's tuples the same way,
//      then the loop variables' node and instance. A capture goes through
//      `release_capture_quiet` (no op) while that cannot finalise it and
//      nothing before it in the batch went to the op; anything else as a
//      `PinRef` (a capture with `capture` set) in order, through `unpin`.
//      Accepted (B2 review N-1): the flush's `got` local is not kept to its
//      return (a rebound-away instance whose entry is the last latch-clear
//      one but not the last finalises in list order, not last).
//  - THE TREE DETACH (Stage 9+10 Task B4, spec §5.2 B-E5; our design
//    unless labelled): `ShipClass._deactivate_ai_tree(root)`, the core's
//    `deactivate_tree`. The node list is `root.GetAllAIsInTree()` built on
//    the rows BEFORE any hook runs (Python built the list first): self;
//    each `ain_ais` member in list order, recursively (a PriorityList
//    entry's child); then `ain_contained` when not None; duplicates kept;
//    followed only where the class declares the owned descriptor
//    (`ain_isa`, as `_retain_subtree_focus`). A tree the rows cannot follow
//    (a -2 member: no AiNode row, or None; a NotStock node, whose class
//    may hold its own lists) is listed by the `tree_nodes` op (the root's
//    own GetAllAIsInTree). A cyclic tree fails with kDepthError before any
//    hook (Python's RecursionError). Each member is held by this frame as
//    the list held it (THE PINS). Per node, in list order: when its row
//    has focus (`HasFocus()`, the C getter's read), the departure (THE
//    FOCUS EDGES: LostFocus unless the rows prove none); then the
//    SetInactive edge (THE ACTIVATION EDGES' `activation()`); so a gate's
//    conditions Deactivate before the LostFocus of a leaf below it
//    (SDK-observable, R6). Then the root's two lists stored empty
//    (`_focused_preprocessors` first; a store as the root end's: one the
//    row already holds empty writes nothing). Releases: the list's
//    entries last first at the loop's end, the last one kept as the loop
//    variable until the return (after the lists' stores); on an error,
//    the entries the loop variables held (`node`, and `set_inactive`'s
//    node, the previous one while a LostFocus raised) outlive the list,
//    in that order. Not called (THE PATCH RULE, below): a node's own
//    `GetAllAIsInTree`, `HasFocus` or `SetInactive`, or a patched
//    `ai_driver._dispatch_lost_focus`; the hooks behind them (LostFocus,
//    `_on_deactivated`, a condition's SetInactive and Deactivate) are
//    edges, decided as on a walk's edge, so a patch is called. So an
//    override of `GetAllAIsInTree` on a stock-kind class, a patch of a
//    stock class or an instance attribute is NOT called for a tree the
//    rows can follow (only a NotStock node or a -2 member sends the tree to
//    `tree_nodes`); pinned by test_stage910_edges.py. A row-less member raises R3's TypeError
//    there on the main thread; off the main thread the host's attribute
//    body duck-types it (aitree.h `deactivate_tree`; B4 review n-4).
//  - THE PATCH RULE (controller ruling on the Stage 9+10 A+B review I-1;
//    our design). It supersedes the B4 review m-3 premise, which called
//    `GetAllAIsInTree` "App (SWIG) surface": the SDK's App.py binds none,
//    though the retail App exposes one (tools/probes/results/
//    q13b_method_surface.txt). EDGE / ACTION hooks are CALLED when
//    patched, on the class, a base or the instance (THE ACTIVATION EDGES'
//    and THE FOCUS EDGES' identity checks: Stale -> `refresh_verdict`,
//    Override -> Python's path): a node's `_on_activated` /
//    `_on_deactivated`; a condition's `SetActive` / `SetInactive`
//    (TGCondition's, ConditionScript's) and its instance's `Activate` /
//    `Deactivate`; a focus instance's `GotFocus` / `LostFocus`; the ship's
//    `ClearAI` at the root end (`root_done`); builder and SDK block
//    functions, EvalFuncs and script-instance hooks. Tree-STATE READS are
//    read from the rows and a patch is NOT seen: `HasFocus`, `GetAI`,
//    `GetAllAIsInTree` (on a tree the rows can follow), `GetStatus`,
//    `IsActive`, and a node's `_is_active_in_tree` latch (its own
//    SetInactive is not called on the rows; ArtificialIntelligence's
//    SetActive is gone, A+B review M-3): the stage-5 walk's rule for a
//    stock GetStatus, extended. Internal ai_driver glue
//    (`_dispatch_lost_focus`, `_memoisable_evalfunc`, `_activate_builder`)
//    are forwarders into C, not patch points. The walk itself runs on the
//    main thread only (the host's `require_main_walk`, A+B review M-1).
//  - The root end's lists: a store compares the row as it is
//    then (a hook may have rewritten it) with the list: unchanged (and
//    set), it writes nothing and asks nothing; else it writes the row and
//    asks `store_root_keep` (R10: an arrival or a departure is an edge,
//    which calls Python anyway, so a settled walk allocates nothing and
//    makes no op). Each reconciler's `reached` argument is
//    the walk-state list as its statement starts: a root walk nested in the
//    root end (a hook calling tick_ai) replaces the walk state, so the
//    outer root's LATER statements read the inner walk's lists, while a
//    reconciler already running keeps its own (P1: 5a's R10 adoption, no
//    save/restore; Python's argument binding).
//  - THE WALK STATE (P2; our design): the depth, the out-of-action slot
//    (ship handle + verdict), and the reached and reached-all lists as
//    handle vectors. A root walk's start empties them in place (no
//    allocation) unless a running reconciler still holds one, which is then
//    retired and replaced (P1). Pending GotFocus is the core's too (Stage
//    9+10 Task B2): node handles and capture tokens (THE FOCUS EDGES).
//  - THE PINS (R6, P3; our design): what the core holds that Python's
//    frames would hold -- each frame's node, a container's loop variable and
//    its loop's child list (R7), the root end's loaded lists and loop
//    variable, the reached and reached-all vectors (retired ones included)
//    -- is pinned by the bridge (an owned reference, through the
//    host's handle -> object table) at the entry of every bridge op, each
//    entry exactly once (`unpinned` / `mark_pinned`). A pinned item is
//    released, through `unpin`, at the statement where Python released it:
//    a frame's exit, a loop's end, the next root walk's start, a rollback's
//    `del l[n:]`, or `release_walk_state`. A walk that never entered the
//    bridge pinned nothing and releases nothing. So a due leaf under a
//    wrapper (a PreprocessingAI over it) is its step op (P11: the due step
//    is ONE op) plus the wrapper's exit `unpin` of its `contained`, which
//    the step pinned: a permanent P3 release, not a transitional op. The
//    ship (an Object row) is not pinned: the host has no handle -> object
//    table for Object rows, and a ship's own finaliser is a row free
//    deferred to the drain (an
//    accepted divergence, aitree.h). Python's `_ooa_cache[0]` kept the ship
//    until the NEXT root walk's start (or release_root_scratch); natively a
//    node's `_ship` keeps it while the walk state holds the node, so the
//    window is a ship whose root was not pushed (out of action: dispatch
//    returns before the reached-all push), freed when its tree goes.
//  - THE EXIT CRITERION (Stage 5c; our design, the threading
//    precondition): a walk in which nothing is due and no focus or
//    activation edge happens makes no op, so the host makes no CPython call
//    for it (`bridge_free_walks`; the host's `python_calls`). Pinned on the
//    stock SDK trees by tests/unit/test_ai_walk_nothing_due_no_python.py and
//    by the gtest AiWalk.ASettledForestOfEveryKindWalksTickAfterTickWithNoOp.
//    The core does not release the GIL; the host holds it for the whole walk.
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
    Foreign, Timed,
    ActivationHook, ObserveRoot, Unpin,
    /* Task 6 */ PlainStep, PreprocessStep,
    SelectTargetInit, ArityProbe, ActivateBuilder,
    /* Task 7 */ EvalConditional, RandomDraw, ChildEntry,
    /* Task 8 */ StoreRootKeep, GetAI, RootDone,
    /* Task 6, beyond the plan's list */ RetainSubtreeFocus, BadRef,
    /* Stage 9+10 Task B1 */ ConditionActivate, ConditionHook, RefreshVerdict,
    ConditionSuper, /* Stage 9+10 Task B2 */ FocusHook,
    /* Stage 9+10 Task B4 */ TreeNodes, kCount
};

// Stage 9+10 Task B1: a row's cached method verdict (spec §5.2 B-E1/E3;
// A3 review M5): `ain_hook` (NodeHook, the node's class), `cond_hook`
// (CondHook, the condition's class), and `cond_inst_activate` /
// `cond_inst_deactivate` (CondInstance, the class of the condition's
// `_instance`), each cached from the class as it was when written; and
// CondSuper, not cached: whether ConditionScript's super() target for the
// method is TGCondition's own, as defined (B1 review I-1). Focus (Stage 9+10
// Task B2): the node row's focus instance and flags (`on` true: the
// queue's question, the instance's identity; false: a departure's, also
// its LostFocus flag when NONE) still describe the object (THE FOCUS EDGES).
enum class Verdict : int {
    NodeHook = 0, CondHook = 1, CondInstance = 2, CondSuper = 3, Focus = 4
};
// The `focus_hook` op's arms (THE FOCUS EDGES): GotFocus on a captured
// instance, LostFocus on the current one, the queue's Python path.
enum class FocusHook : int { Got = 0, Lost = 1, Queue = 2 };
// What `Bridge::verdict_state` found: the verdict holds (Current), its
// class changed since it was cached (Stale: decide it again), or the
// object's own instance dict overrides the hook (Override: Python).
enum class VerdictState : int { Current = 0, Stale = 1, Override = 2 };

// The deepest walk the core recurses into (our design; Python's default
// recursion limit), and its error.
inline constexpr long kMaxWalkDepth = 1000;
inline constexpr char kDepthError[] =
    "maximum recursion depth exceeded in the AI tree walk";

// The ops' names in snake case, by Op (aitree_bridge_counts' keys).
const char* op_name(Op op);

// One item the core holds that the bridge pins (THE PINS): the object of
// AiNode row `h` (`version` 0), or node `h`'s child list of `version`, the
// `ain_ais_version` its row held when a loop over it began (R7: a loop's
// iterator holds its list; Stage 7c §5.4: the bridge stashes that list's
// content into the pin if a rebind replaces it while the pin lives).
// Stage 9+10 Task B2: `capture` set, `h` is a focus capture's token (THE
// FOCUS EDGES), released by the bridge in the item's place.
struct PinRef {
    int64_t h;
    int64_t version = 0;
    bool capture = false;
};

// Each op: 0, or -1 with a Python error pending (the core unwinds at that
// statement). Every op starts with the P3 pin step (the bridge's job).
class Bridge {
public:
    virtual ~Bridge() = default;
    // NotStock: `_DISPATCH_BY_TYPE` / `_resolve_dispatch`, a None handler's
    // `ai._status`, else the handler (through `_timed_dispatch` with the
    // breakdown on); *status the result, an exact int within int64, else
    // TypeError naming the handler (P19).
    virtual int foreign(int64_t node, double gt, int64_t* status) = 0;
    // A stock kind with the breakdown on: `_timed_dispatch(_tick_<kind>,
    // ai, game_time)`, *status as for foreign.
    virtual int timed(int64_t node, NodeKind kind, double gt, int64_t* status) = 0;
    virtual int activation_hook(int64_t node, bool activated) = 0;  // _on_(de)activated
    // R10 (Task 8): the root's row list `which` (ain_focused / ain_active)
    // was just rewritten by the core -- its content or order changed, or it
    // was never set: `<name>_keep` in the root's instance dict replaced by a
    // tuple of the row's members, the root itself left out (P20). The old
    // tuple is released here, at the store statement, as the descriptor's
    // write releases it.
    virtual int store_root_keep(int64_t root, RootList which) = 0;
    virtual int observe_root(int64_t node) = 0;      // TEST-ONLY observer (P6)
    // P3: release one pin of each item, in span order. `visit` (a node, or
    // -1): first release that node's visit record, the top one (THE VISIT
    // LOCALS) -- its locals before `contained` in co_varnames order, then
    // the items, then its remaining locals; a top record of another node is
    // SystemError (-1). Else 0. Like every op it first takes the pin step
    // (Task 7 review o4), so what the core holds unpinned (a loop's list,
    // the retain finds) is pinned before a release can run a finaliser.
    virtual int unpin(std::span<const PinRef> items, int64_t visit) = 0;
    virtual bool breakdown() const = 0;              // `_AI_BREAKDOWN is not None` (R15)
    virtual bool observing() const = 0;              // the observer is set (P6)

    // ── Task 6: the leaf kinds' Python arms (P11). The visit's `inst` /
    // `method` are the top visit record (THE VISIT LOCALS). ──
    // A due PlainAI step: `inst = ai.GetScriptInstance()` to `_note_due`
    // (it writes ain_status / ain_next_update_time through the descriptors).
    virtual int plain_step(int64_t node, double gt) = 0;
    // A due PreprocessingAI step, `arity` the visit's: the call under the
    // script-step policy (our 5a kinds included), `result is None`,
    // `ai._last_preprocess_status = result` (P17), the FireScript sync, the
    // reschedule, `_note_due`; then the mapping's tests on the RAW result in
    // the oracle's order: *result is kPsSkipActive, kPsSkipDormant, kPsDone
    // when `result != PS_NORMAL`, else kPsNormal.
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
    // follow (THE LEAF KINDS above): each `_reached_this_tick.append(n)` is
    // `n`'s handle appended to *found, which the core pushes, in order,
    // when the op returns (also when it fails: the appends before the
    // error stand, as Python's).
    virtual int retain_subtree_focus(int64_t node, std::vector<int64_t>* found) = 0;
    // `node`'s reference `field` cannot be followed: read it through Python
    // and raise there (R3's TypeError naming a row-less object's type --
    // `ain_contained`, `ain_current_child`, a member of `ain_conditions` --
    // or the AttributeError of `None._status`). Always -1.
    virtual int bad_ref(int64_t node, Field field) = 0;

    // ── Task 7: the containers' Python arms (R7, R8). ──
    // `_eval_conditional(ai, ai._evaluation_function, args)` on a memo miss
    // the core proved on the row (R8): args are `statuses` (each the
    // Condition row's int). The miss body: the call, its fallbacks,
    // `int(status)`, the verdict and the memo write. *pre_fold the answer;
    // one the int64 row cannot hold is written through `ai._status` (the
    // descriptor raises TypeError, as Python's next statement would).
    virtual int eval_conditional(int64_t node, std::span<const int64_t> statuses,
                                 int64_t* pre_fold) = 0;
    // `_tick_random`'s draw: `if not ai._untried: ai._untried =
    // list(ai._ais)`, `child = random.choice(ai._untried)` (the shared
    // stream: one call per draw, in the walk's order), `ai._untried.remove(
    // child)`, `child._status = US_ACTIVE`, `ai._current_child = child`;
    // *child its handle (R3's TypeError for a row-less one).
    virtual int random_draw(int64_t node, int64_t* child) = 0;
    // R7: item `index` of `node`'s child list of `version` -- while the
    // row still holds that version, its current `_ais` read through the
    // attribute (a -2 entry, an index out of range); after a rebind (the
    // loop diverged), the stash the rebind saved into the loop's pin (no
    // stash: SystemError, the invariant) -- read as Python reads it: a
    // PriorityList's entry unpacked as `_prio, child`, the child's handle
    // (R3's TypeError for a row-less one or None). `end` non-null: an
    // iteration step, *end true past the end; nullptr: the subscript
    // `ai._ais[index]` (IndexError past the end, a negative index from it).
    virtual int child_entry(int64_t node, int64_t version, int64_t index, int64_t* child,
                            bool* end) = 0;

    // ── Task 8: the roster's ops (R11; made by the host's roster in
    // aitree.cc, counted through note_op). `ship` is the roster's ship (an
    // Object handle). ──
    // `ai_root` is -2 (an AI with no AiNode row): `ai = ship.GetAI() if
    // hasattr(ship, "GetAI") else None`; *root -1 for None, else the AI's
    // handle (R3's TypeError naming a row-less one's type, P7).
    virtual int get_ai(int64_t ship, int64_t* root) = 0;
    // The oracle's US_DONE tail for root `root`, after the host's roster
    // decided on the rows (Stage 9+10 Task B4, spec §5.2 B-E5) that the
    // root's `ain_done_fired` was clear (now set) and the ship row's
    // `ai_root` is still `root`: `clear = getattr(ship, "ClearAI", None)`,
    // `if callable(clear): clear()`, else `fire_ai_done(ship, ai)` by
    // global name.
    virtual int root_done(int64_t ship, int64_t root) = 0;

    // ── Stage 9+10 Task B1: the activation edges' Python arms (spec §5.2
    // B-E1/E3). `cond` is a Condition row handle. ──
    // `cond.SetActive()` / `cond.SetInactive()` through Python's own method
    // lookup: a condition whose class defines its own (cond_hook 2).
    virtual int condition_activate(int64_t cond, bool on) = 0;
    // ConditionScript's instance hook after the core wrote `_active`:
    // `inst = self._instance`, `getattr(inst, "Activate" | "Deactivate",
    // None) if inst else None`, `callable`, the call under `except
    // Exception` -> `dev_mode.log_swallowed("condition Activate" |
    // "condition Deactivate", e)` (a BaseException propagates).
    virtual int condition_hook(int64_t cond, bool on) = 0;
    // NOT an op (no Python code runs): whether row `h`'s verdict `v` (for
    // CondInstance, the flag of Activate when `on`, else Deactivate; for
    // the hooks, the method of `on`) still holds for its class as the class
    // is NOW (the host: condition_edges.h), and no instance-dict entry of
    // that hook's name overrides it. Asked only before the core SKIPS a
    // Python call on that verdict. The A3 review M5 rule and the B1 review
    // M-1 ruling (our design): a method patched onto the class or a base,
    // or set on the object itself, is CALLED.
    virtual VerdictState verdict_state(int64_t h, Verdict v, bool on) = 0;
    // The verdicts of row `h` decided again from its classes as they are
    // now (native_combat.refresh_verdicts): a Python call, so an op.
    virtual int refresh_verdict(int64_t h) = 0;
    // ConditionScript's `super().SetActive()` / `SetInactive()` through
    // Python (`super(ConditionScript, cond)`): its super() target is not
    // TGCondition's own (B1 review I-1).
    virtual int condition_super(int64_t cond, bool on) = 0;

    // ── Stage 9+10 Task B2: the focus edges (THE FOCUS EDGES). ──
    // The op. Got: `got = getattr(<capture keep>, "GotFocus", None)`,
    // `if callable(got): _run_script_step(node, got)`. Lost: `inst =
    // _focus_instance_of(node)`, `lost = getattr(inst, "LostFocus", None)
    // if inst is not None else None`, the same call. Queue (a node the
    // rows cannot describe): `inst = _focus_instance_of(node)`; None, or
    // the node already pending (pending_has) -> *captured -1; else the
    // instance captured, its token in *captured.
    virtual int focus_hook(int64_t node, FocusHook which, int64_t keep, int64_t* captured) = 0;
    // NOT ops (no Python code runs): node `node`'s focus instance (the row
    // says one is set) captured as a strong reference, its token (-1 with
    // a Python error: out of memory, or a dict the C read cannot use);
    // whether capture `keep`'s instance provably has no GotFocus (`got`) /
    // LostFocus (its class defines none, no `__getattr__`, object's
    // `__getattribute__`, no `__bool__` / `__len__`, and it has no such
    // attribute of its own); and capture `keep` released here when that
    // cannot finalise its instance (true), else left for `unpin` (false).
    virtual int64_t focus_capture(int64_t node) = 0;
    virtual bool capture_has_no_hook(int64_t keep, bool got) = 0;
    virtual bool release_capture_quiet(int64_t keep) = 0;

    // ── Stage 9+10 Task B4: the tree detach (THE TREE DETACH). ──
    // A tree the rows cannot follow: `get_tree = getattr(root,
    // "GetAllAIsInTree", None)`; not callable -> 1 (the detach does
    // nothing more, as Python's `return`); else `get_tree()` iterated, each
    // member's handle appended to *nodes (R3's TypeError for a row-less
    // one) -> 0.
    virtual int tree_nodes(int64_t root, std::vector<int64_t>* nodes) = 0;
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
    // The condition evaluation (aitree_conditional_counts): its entries
    // (a refresh, `_tick_conditional`'s status reads, its eval, its `any`)
    // and the condition statuses read.
    uint64_t s2_runs = 0, status_reads = 0;
};

// tick_ai's body: the walk of one subtree (node -1: `ai is None`).
int tick(Mirror& m, Bridge& b, int64_t node, double gt, int64_t* status);

// Stage 9+10 Task B1 (spec §5.2 B-E1/E3): `cond.SetActive()` (`on`) /
// `cond.SetInactive()` on Condition row `cond`: its class's own method
// through `condition_activate` when the row's `cond_hook` is 2, else that
// stock body here (condition_body). -1 with error() set for a stale handle.
int condition_set_active(Mirror& m, Bridge& b, int64_t cond, bool on);
// The stock body `body` of SetActive / SetInactive on `cond`: 0
// TGCondition's (`self._active = on`), 1 ConditionScript's (that, then the
// instance's Activate / Deactivate through `condition_hook` unless the row
// proves there is none). The forwarders' entry (`_h.condition_set_active`).
int condition_body(Mirror& m, Bridge& b, int64_t cond, bool on, int body);

// Stage 9+10 Task B2 (THE FOCUS EDGES): `_dispatch_lost_focus(node)` on
// AiNode row `node` (the walk's departures and the forwarder's body).
int lost_focus(Mirror& m, Bridge& b, int64_t node);
// Stage 9+10 Task B4 (spec §5.2 B-E5, THE TREE DETACH):
// `ShipClass._deactivate_ai_tree(root)` on AiNode row `root`.
int deactivate_tree(Mirror& m, Bridge& b, int64_t root);
// Node `node` is in the pending GotFocus queue (the Queue op's dedup), and
// the queue's length (tests).
bool pending_has(int64_t node);
size_t pending_len();

// A stock kind's handler (`_tick_plain` ... `_tick_builder`) run on `node`
// as a call, outside a dispatch (ai_driver's forwarders through aitree_run:
// the breakdown's `_timed_dispatch`, tests). NotStock: -1 with error() set.
int run_node(Mirror& m, Bridge& b, int64_t node, NodeKind kind, double gt, int64_t* status);

// `_refresh_conditional_status(ai)`'s body on `node` (aitree_refresh_
// conditional, the Python entry; the walk calls it itself).
int refresh_conditional(Mirror& m, Bridge& b, int64_t node);

// R8's hit test on the row: an entry for the EvalFunc at `fn_addr` whose
// key is `key`, element for element; *status its answer. No Python.
bool memo_hit(const Mirror& m, int64_t node, int64_t fn_addr, std::span<const int64_t> key,
              int64_t* status);

// The walk's min-due slot (P12: a C double): `if when < slot: slot = when`.
void note_due(double when);
double min_due();
void min_due_reset();  // float("inf")

long depth();

// 5a's release_walk_state (the oracle's release_root_scratch): 1 dropped
// something, 0 not (or inside a walk: depth != 0), -1 an op failed.
int release_walk_state(Bridge& b);

// A host entry's own S2 run (aitree_eval_conditional; aitree_conditional_
// counts).
void note_s2_run();

// P3: every held item not pinned yet, appended to *out (frames first,
// then the reached lists, then retired lists); then mark_pinned() marks
// exactly those pinned. Nothing else may run between the two.
void unpinned(std::vector<PinRef>* out);
void mark_pinned();
// THE VISIT LOCALS: every live PreprocessingAI visit not captured yet, its
// node, outermost first; then mark_captured() marks exactly those
// captured. captured_visits(): how many records the bridge holds.
void uncaptured_visits(std::vector<int64_t>* out);
void mark_captured();
size_t captured_visits();

const Counts& counts();
// One op counted (aitree_bridge_counts): the core counts its own; the
// host's roster counts `get_ai` and `root_done` (Task 8).
void note_op(Op op);
// The core's own error (a -1 with no Python error pending), or "".
const char* error();

}  // namespace dauntless::combat::ai_walk
