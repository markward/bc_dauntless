// native/src/host/aitree.h
//
// The AI tree engine (phase 6 AI part 4, A5), built in seams. THE PYTHON
// WALKER IS GONE FROM THE ENGINE (Task 8): what this file calls
// `_tick_all_ai_python`, `_tick_ai_python`, the `_tick_*` bodies and the
// `*_python` condition bodies lived, until native App layer Stage 7c
// retired it, only in the frozen test oracle
// tests/helpers/ai_walker_oracle.py (verbatim as of commit 1a9aa97af, then
// kept equal to this walk). This walk is now held to the vectors recorded
// while the oracle agreed with it (tests/fixtures/ai_walk_vectors/, checked
// by tests/unit/test_ai_walk_vectors.py and its siblings; Stage 7c spec
// §10): a change here that moves a vector is BLOCKED unless Mark rules it a
// behaviour change. "The oracle's" below names the retired Python
// statement a step stands for (it is in git history). In ai_driver
// the names with a Python caller outside the walk are one-statement
// FORWARDERS into this unit (`aitree_run` for the ones without a binding of
// their own): Python entry points, not patch points (Stage 5a Task 6a, spec
// R1 / R8 class i; the forwarders with no such caller are deleted). There is
// no `_native_walker` flag any more; the walk is always this one.
//
// C RUNTIME PHASE 2 TASK 17 (spec docs/superpowers/specs/2026-11-21-c-
// runtime-phase2-native-objects-design.md §5.1, §10): the nodes and
// conditions are NATIVE OBJECTS (ai_native_objects.h). The "owned
// descriptors", "row plans" and "the descriptor's read / write" the
// sections below name are gone: each such read or write is the record
// member's own (ai_native_objects.h member_get / member_set, the deleted
// descriptors' rules), the kept objects are instance-dict slots under their
// own names (`_script_instance`, ...), and an AI write off the main thread
// is refused (AB-2) where the descriptors queued it. The walk itself and
// every vector are unchanged.
//
// Task 2 (S1): the per-tick ROSTER and its sleep scheduling, i.e.
// `_tick_all_ai_python` in C++ (since native App layer Stage 3c Task 10
// its ship list, rock, defensive-cloak, no-AI and sleep skips decided with
// no Python call: see the roster divergence below), plus the walk's
// min-due slot that `_note_due` writes. Each root walk is the native walk
// (Task 4). Task 3 (S2): the CONDITION
// EVALUATION,
// ai_driver's `_refresh_conditional_status_python`,
// `_eval_conditional_python` (the memo, in the node's row since Stage 5c
// Task 4, included) and `_tick_conditional`'s two status reads; ai_driver's public
// names are forwarders into them. Task 4 (S4): the WALK,
// `_tick_ai_python`, `_dispatch_ai`, every stock `_tick_*` handler and the
// helpers they call by global name (`_dispatch_priority_child` and its
// rollback, `_queue_got_focus`, `_focus_instance_of`, `_retain_subtree_focus`,
// `_note_due_ret`). Task 5 (S3): the root end's focus and activation
// RECONCILIATION, `_reconcile_focus` (with `_dispatch_lost_focus`),
// `_flush_pending_got_focus` and `_reconcile_active`.
//
// Python surface (raw METH_FASTCALL; a missing name is a stale binary):
//   aitree_tick_all(game_time, globals)   the roster; `globals` is ai_driver's
//                                         module dict, read at call time;
//                                         returns with the walk state dropped
//   aitree_note_due(when)                 `if when < slot: slot = when`
//                                         (the slot is the walk core's C
//                                         double: float(when); Stage 5c P12)
//   aitree_walk_min_due()                 the slot's value (a float)
//   aitree_walk_min_due_reset()           slot = float("inf")
//   aitree_roster_count()                 how many rosters have started
//   aitree_set_phase_key_fn(fn_or_None)   the test-only phase-key hook (below)
//   aitree_phase_key_fn()                 the hook now set (None if none)
//   aitree_is_defensive(handle)           the roster's hiding skip (tests)
//   aitree_refresh_conditional(ai, globals)
//   aitree_eval_conditional(ai, eval_fn, args, globals) -> pre-fold status
//   aitree_conditional_counts()           (native S2 entries, TGCondition
//                                         statuses read from `_status`)
//   aitree_run(name, globals, *args)      the native body of one ai_driver
//                                         forwarder with a Python caller
//                                         outside the walk (a `_tick_*`
//                                         handler, `_dispatch_lost_focus`)
//   aitree_tick(ai, game_time, globals)   tick_ai with the native walker
//   aitree_walk_counts()                  (native walks, then native runs of
//                                         each stock handler kind)
//   aitree_kind_cache_clear()             drop the per-type handler-kind
//                                         cache (the test reset)
//   aitree_reconcile_counts()             (native runs of the focus
//                                         reconcile, the flush statement and
//                                         the activation reconcile, then
//                                         activation edge tests that found
//                                         no edge)
//   aitree_death_checks()                 the core's out-of-action
//                                         computations (every one-slot cache
//                                         miss, non-DamageableObject and
//                                         row-less ships included)
//   aitree_bridge_counts() -> dict        the walk core's walks, its
//                                         bridge-free walks, each bridge
//                                         op's count, the roster's
//                                         `held_ships` and `python_calls`,
//                                         every call into Python the host
//                                         walk made (Stage 5c; tests; THE
//                                         PYTHON CALL COUNT, aitree.cc)
//   aitree_set_walk_observer(fn_or_None)  the TEST-ONLY walk observer
//                                         (Stage 5c P6; below)
//   aitree_set_lost_focus_observer(fn_or_None=None)  TEST-ONLY (OVR-1 fix
//                                         round 2 F4f): every
//                                         `_dispatch_lost_focus` C body
//                                         call (aitree_run's, the row-less
//                                         detach's) is fn(node, body) in
//                                         place of it; body(node) runs it
//                                         (aitree.cc THE LOST-FOCUS
//                                         OBSERVER; tests/conftest.py
//                                         clears it)
//   aitree_constants() -> dict            the core's US_* / PS_* /
//                                         DYING_THRESHOLD twins (tests)
//   aitree_focus_depth()                  the walk state's depth (0 between
//                                         walks)
//   aitree_release_walk_state()           drop the walk state as the roster's
//                                         return does; False inside a walk,
//                                         else whether it dropped something
//                                         (the test reset)
//   aitree_kind_of(type) -> int           the handler kind of a node type
//                                         (below; ai_native_objects.cc)
//   aitree_object_of(handle) -> object    an AI row's live object (THE ROW
//                                         TABLE, below)
//   aitree_owned_counts() -> tuple        (row reads, row writes, descriptor
//                                         reads, descriptor writes) of the
//                                         owned node scalars (below; tests)
//
// THE ROWS (native App layer Stage 5c Task 1; spec R1, R3, R4; plan P4,
// P5, P13; our design). Every ArtificialIntelligence node and TGCondition
// has a combat mirror row of kind AiNode / Condition (mirror.h), registered
// by its class's C __init__ (C runtime phase 2 Task 17: the record is the
// native object, ai_native_objects.h; off the main thread it raises
// RuntimeError naming the class). An AiNode
// row records its handler kind (`ain_kind`, kind_of's answer for its type)
// and the stock classes the type subclasses (`ain_isa`), pushed at
// registration (a node built before configure() is registered, and pushed,
// by configure(): Stage 7a D1). THE ROW TABLE maps a row's handle back to its
// object: since Stage 7e Task 3 it is THE ROW OBJECT TABLE every row kind
// shares (combat_write_apply.h; per kind a vector indexed by row index of
// (handle, weak reference)), filled at registration; here read only by
// bridge code (the ops, the pins and the handle check of THE BRIDGE below,
// since Task 5); a stale or unknown handle (or a row of another kind) is a
// ValueError, a live row whose object is gone a RuntimeError (a row waits
// for the drain after its object dies). An entry whose object died stays
// in the table (a dead weak reference) until its row is freed (the drain's
// combat_unregister empties it), its index is bound again or the table is
// cleared, so the table's size is bounded by the peak row count, not by the
// rows alive now (Task 1 review g3). The walk's entries (`aitree_tick_all`, `aitree_tick`,
// `aitree_run`, `aitree_refresh_conditional`, `aitree_eval_conditional`)
// make nothing live (P13 retired by Stage 7a, spec §2.4; our design):
// before configure() each raises the native entries' shared RuntimeError
// naming configure() (aitree.cc require_configured: `native_combat.
// _enabled` exactly True, read with no Python run), before it walks or
// writes anything. A node has a row only once configure() has pushed it.
//
// THE OWNED NODE SCALARS (Stage 5c Task 2; spec §1 row 1, R2, R9, R16;
// plan P9, P17; pre-flight PF2, PF8; our design). `_status`, `_has_focus`,
// `_got_focus_called`, `_next_update_time`, `_is_active_in_tree`,
// PreprocessingAI's `_last_preprocess_status` and SequenceAI's
// `_current_index` / `_loops_remaining` are owned by the node's row
// (native_combat.OwnedScalar; `_last_preprocess_status` is a
// PreprocessStatusField, which stores only an int 0-4: any other value is
// mapped by R9's order, the live arm's -- 1 if `== PS_SKIP_ACTIVE`, elif 2
// if `== PS_SKIP_DORMANT`, elif 0 if `not (!= PS_NORMAL)`, elif 3 if
// `== PS_DONE`, else PS_INVALID -- counted; a comparison that raises raises
// at the write). Every walk read and
// write of them goes by the node's handle (the one its native base carries,
// native_base.h, then the row; aitree.cc owned_get / owned_set), where that
// is provably the descriptor's answer with no Python run (a str-keyed built
// dict, the owner class's own descriptor on the type, a row handle; for a write the descriptor's own main-thread test,
// store_offmain::on_main_thread(), and a value the row holds as
// given); anything else (a row-less test double, a stale handle, a value
// the row cannot hold exactly) is the descriptor
// through PyObject_GetAttr / SetAttr, which validates, coerces or raises
// its own error. `ArtificialIntelligence.HasFocus` reads `_has_focus` as
// IsDead reads `_dead` (getters_rows.cc owned_truth). The oracle's and
// the harness's reads of these are attribute reads (R16, risk 1).
//
// THE OWNED NODE FIELDS (Stage 5c Task 3 mirrored them; Stage 7c Task 3,
// spec 2026-11-18-native-app-stage7c §2 rows 10-26, §4.4, §5, §7, OWNS
// them; our design). The fields only Python writes but the walk reads --
// `_ship`, `_interruptable`, `_contained_ai`, `_current_child`, `_ais`
// (handles, PriorityList priorities, a VERSION), `_skip_dormant`,
// `_conditions`, BuilderAI `_activated` / `_activation_failed`, the
// preprocessing instance (presence, id(), class DamageEvent flag) and
// method (presence, truth, interned id), the EvalFunc (presence, id()),
// TGCondition `_status` (an int) and ShipClass `_ai` (ai_root with has_ai)
// -- are OWNED by the rows: nothing is in __dict__ while the row lives. A
// reference's -2 referent and a kept field's object (the preprocessing
// instance and method, the EvalFunc: the deleted native_combat.OwnedKept*
// descriptors, now ai_native_objects.cc's kept writers) sit in
// `<name>_keep`; a child list's unnamed members in `_ais_unnamed`. The
// walk core reads them from the rows; the host reads a kept field as its
// descriptor does, with no Python run (kept_value: the row's presence, then
// the keep). The walk's one write, RandomAI's `_current_child`, is the
// node record's, made by the draw itself (ai_native_objects.h random_draw).
//
// THE CHILD-LIST VERSION AND THE REBIND STASH (Stage 7c Task 3, spec §5;
// our design). A container's `_ais` has no list object: the row's
// `ain_ais_version` is its identity. An assignment (a REBIND) takes a
// fresh, never-reused version; an in-place AddAI / Sequence RemoveAI /
// RemoveAIByIndex (an EDIT) keeps it. Both are `aitree_set_children`. A
// loop's list pin is keyed by the version it began on; a rebind of a
// pinned version first STASHES the old content into the pin (the row's
// old handles and priorities, a reference to the old `_ais_keep` /
// `_ais_unnamed`), which the diverged loop's `child_entry` reads and the
// pin's last release lets go (R6). A rebind with no open loop stashes
// nothing. `aitree_list_counts()` counts the stashes (test-only).
//
// THE ROOT LISTS (Stage 5c Task 8; spec R10, plan P20; our design). A
// root's `_focused_preprocessors` / `_active_nodes` are OWNED by its row
// (ain_focused / ain_active, AiNode handles, with a set flag; the deleted
// native_combat.RootNodeList's rules): a read is a fresh list (AttributeError while
// never set, so the oracle's `getattr(root, name, ())` default holds), a
// write takes row-holding nodes only (TypeError otherwise) and replaces
// `<name>_keep` in the instance dict with a tuple of the members, the root
// itself left out (P20: a root lists itself in `_active_nodes`). The walk's
// root end reads the row and, when the reached list differs from the row
// as it is at the store (or the list was never set), writes the row and
// asks the `store_root_keep` op, which replaces the keep by the same rule
// (the old tuple released there, at the store statement). An unchanged
// list writes and asks nothing, so a settled walk makes no op.
// The tree detach (deactivate_tree below, the deleted Python
// `ships._deactivate_ai_tree`; C since Stage 9+10 Task B4: ai_walk.h THE
// TREE DETACH) stores [] by the root end's rule; the AI inspector reads and
// writes through ai_node_field / ai_node_set_field (ai_native_objects.h;
// R16).
//
// THE NATIVE MEMOS AND THE SELECTTARGET LATCH (Stage 5c Task 4; spec R8,
// R14; plan P14; pre-flight PF3, PF10; our design). The EvalFunc memo
// (ConditionalAI `_evalfn_cache`) and the preprocessor arity cache
// (PreprocessingAI `_preprocess_arity_cache`) are OWNED by the node's row:
// the memo as (EvalFunc address, int64 status vector, int64 status), the
// cache as (instance address, interned method id, arity). The object part
// is held strongly in the instance's `<name>_keep` slot, so a recorded
// address cannot be reused while its entry lives. The attributes are views
// (the deleted native_combat.EvalMemoField / ArityCacheField; their rules
// are the record member's, ai_native_objects.h): a read is a fresh
// `(fn, key tuple, status)` / `(inst, method str, arity)` or AttributeError,
// a write takes the whole tuple, and a key or status that is not an exact
// int within int64 stores NO entry (dropping the previous one, as the dict
// write replaced it), so a bool, float, NaN or str status is never
// memoised: a lost saving, never a wrong answer. The walk TESTS both in C
// when `memo_row` admits the node (the main thread and a live AiNode
// row; aitree.cc): `cache[0] is fn and cache[1]
// == key` is the address and the int64s (args that are an exact list or
// tuple of exact ints are compared in place, with no key tuple built; any
// other key item is compared as tuple equality compares it, `int == item`),
// and `cache[0] is not inst or cache[1] != method` is the address and, for
// an exact str method, ain_pre_method_id (the owned
// `_preprocessing_method`'s id) against the recorded id. It WRITES them
// into the row in C by the descriptors' rule (write_memo; the arity write
// only while the method is still the node's `_preprocessing_method`
// object -- method_is_current: the row's ain_pre_method_set, then the
// identity of `_preprocessing_method_keep`), else through the attribute. A memo hit runs no Python. The
// oracle reads and writes through the views (R16), so both walkers keep the
// same entries. The SelectTarget gate reads the instance's class flag
// (ain_pre_inst_damage_event, ai_mutators.cc's damage event flag) for the
// instance it records (ain_pre_inst_addr): 0, nothing is read; 1 (a
// class-level plain function), 5a's gate until the sentinel
// `_dauntless_codeaiset_done` reads true, which sets ain_select_latched,
// and then nothing is read until a `_preprocessing_instance` write clears
// it; 2 (attributes from a `__getattr__` / non-object `__getattribute__`,
// as the engine's `_AIScriptInstance`; or a descriptor DamageEvent), or no
// row: 5a's gate, as Python's, every visit (Task 3 review i1).
//
// S4, THE WALK (native App layer Stage 5a Task 6a; spec R1, R8, R9; our
// design, the SDK references neither ai_driver nor these names). ai_driver's
// `tick_ai` forwards to `_aitree_tick`. The walk runs the bodies of the
// driver functions whose body IS the walk (spec R8 class i: `tick_ai`,
// `_dispatch_ai`, the `_tick_*` handlers, `_dispatch_priority_child`,
// `_queue_got_focus`, `_focus_instance_of`, `_retain_subtree_focus`, the
// reconcilers and `_dispatch_lost_focus`, the S2 names, `_note_due` and
// `_note_due_ret`; those with no Python caller outside the walk are deleted
// from ai_driver, the others stay as forwarders) directly, with no lookup
// of their module globals: a patch, wrapper or reassigned `__code__` of one
// of them is not seen by the walk.
// Glue with a real Python body of its own (class ii:
// `_report_script_error`, `_resolve_dispatch`, `_timed_dispatch`) is still
// called by its module-global name at the call. `fire_ai_done` (the root
// end's) is C, called directly since Ruling OVR-1 (ai_native_objects.h);
// so is `_sync_fire_script_target_subsystem` behind its C gate since OVR-1
// slice 3e (host_bindings.h fire_sync). `_memoisable_evalfunc` left
// class ii in Stage 9+10 Task B3: its body is C (evalfunc_verdict.h), run
// directly; the name is a forwarder for test callers. `_activate_builder`
// left it in Task B5 the same way (ai_mutators.h), and
// `_ensure_select_target_initialized` behind its C gate under Ruling OVR-1
// (ai_native_objects.h; tests observe it through
// `ai_set_ensure_select_observer`).
//
// THE WALK CORE AND THE BRIDGE (native App layer Stage 5c Task 5; spec R4,
// R5, R6, R12; plan P1-P3, P6-P8, P12, P19, P21; our design, the SDK sees
// none of it). `tick_ai`'s body, `_dispatch_ai`, the root end's reconcilers
// and the walk state run in the Python-free core,
// native/src/combat/src/ai_walk.{h,cc} (its header carries the rules), which
// holds AI rows by HANDLE, never a row pointer across a Python call. Every
// arm that needs Python is one op of `HostBridge` in aitree.cc, with the GIL
// held: a NotStock node's `_DISPATCH_BY_TYPE` handler (`foreign`), the breakdown's
// `_timed_dispatch` (`timed`), LostFocus (`lost_focus`), the GotFocus flush
// (`flush_got_focus`), a condition instance's Activate / Deactivate
// (`condition_hook`), the root list's keep (`store_root_keep`, Task 8; P21's
// transitional `root_list` op is gone), the pending list's truncation, the
// TEST-ONLY observer and the pin release (`unpin`, which takes the pin step
// first, as every op does: Task 7 review o4). The roster's own arms are two
// more (Task 8): `get_ai` and `root_done` (THE ROSTER BY HANDLE below). A
// node reached by the walk is fetched by its handle through THE
// ROW TABLE; an object reached with no AiNode row (a duck-typed double, a
// node after forget_rows) raises TypeError naming its type (spec R3, P7).
//
// THE LEAF KINDS (Stage 5c Task 6; plan P7, P11; our design). PlainAI,
// PreprocessingAI and BuilderAI run in the core (ai_walk.h THE LEAF KINDS):
// the status gate, `_has_focus`, the reached push, the GotFocus latch test,
// the not-due arms and their `_note_due`, the SelectTarget latch, the arity
// hit, the `_interruptable` bypass, the PS_* mapping, `_retain_subtree_focus`
// and the contained-done fold read and write rows. The Python arms are one
// op each, their bodies here: `plain_step_impl` (a due PlainAI step),
// `preprocess_step_impl` (a due PreprocessingAI step: the call under the
// script-step policy with our 5a preprocessor kinds and the phase-key seam,
// the `_last_preprocess_status` store, the FireScript sync gate and call by
// name, the reschedule, `_note_due`, then the PS_* tests on the raw result,
// ps_decision), `select_target_impl`, `arity_impl`, `queue_got_focus_impl`
// (after its latch test), the BuilderAI activation (C since Stage 9+10
// Task B5: ai_mutators.h, run directly),
// `retain_subtree_focus_impl` (a subtree the rows cannot follow) and
// `bad_ref` (a contained reference the row cannot follow: R3's TypeError,
// or `None._status`'s AttributeError). A PreprocessingAI visit's Python
// locals live in a visit record (THE VISIT LOCALS below). ai_driver's
// `_tick_plain` / `_tick_preprocessing` / `_tick_builder` forwarders reach
// the core's bodies through aitree_run (`aw::run_node`).
//
// THE CONTAINERS (Stage 5c Task 7; spec R7, R8; plan P7, P14; our design).
// PriorityListAI, SequenceAI, RandomAI and ConditionalAI run in the core
// (ai_walk.h THE CONTAINERS, THE CONDITION EVALUATION, R7), and with them
// `_dispatch_priority_child`'s rollback and the condition evaluation: the
// child lists, the condition statuses (every Condition row holds an int
// since Stage 7c Task 3), and the EvalFunc memo's hit are read from rows.
// The transitional `run_kind` op, the old per-kind handlers and P14's
// `condition_status` op are gone. The Python arms, one op each:
// `eval_conditional` (an EvalFunc on a memo miss: eval_impl's miss body;
// an answer the int64 row cannot hold is written through the descriptor,
// which raises), `random_draw` (the untried refill -- `list(ai._ais)` built
// from the row --, CPython's `choice` index drawn from the one game stream
// (game_rng.h, C runtime phase 2 Task 4; one draw per pick in the walk's
// order, no Python call) --, the remove, the
// re-arm, `_current_child`) and `child_entry` (R7: a loop's step after its
// list was rebound, read from the pin's stash, or at a -2 entry, read
// through the attribute, with Python's unpacking and errors; the
// Sequence's subscript when the row cannot answer). THE PINS keep a loop's
// child list (by its version, with the stash) as a Python iterator keeps
// it. ai_driver's
// container forwarders, `_refresh_conditional_status` and
// `_eval_conditional` reach the core through aitree_run,
// aitree_refresh_conditional and aitree_eval_conditional (the last tests
// the memo on the row for a key of exact ints, else runs eval_impl
// whole).
//
// THE VISIT LOCALS (Stage 5c Task 6; our design). `_tick_preprocessing`'s
// frame keeps `inst` and `method` as read at its start, and every local
// its statements assign (`cache`, `sig`, `arity`, `result`,
// `next_update_fn`, `nxt`, `interval`, the cell `bound`), until it
// returns; a later statement uses `inst` / `method` even if an earlier op
// rebound the node's fields. The host keeps one record per live visit
// that the bridge has seen: captured at the first op entered while the
// visit is live (its `inst` / `method` read as the kept fields' descriptors
// read them -- the row's presence, then the keep: kept_value --, as no
// Python ran since the visit started), written by the leaf ops, and
// released at the visit's return through `unpin`, in co_varnames order
// around the core's `contained`. A visit in which no op ran has no record.
//
// Dispatch is by the row's kind (`ain_kind`, kind_of's answer for its type,
// pushed at registration; P5): BuilderAI,
// PreprocessingAI, ConditionalAI, PriorityListAI, SequenceAI, RandomAI,
// PlainAI in `_resolve_dispatch`'s order (`issubclass`), decided once per
// type and cached by kind_of, the cache holding a strong reference to each
// type (`aitree_kind_cache_clear()`, called by the test suite's per-test
// reset). Only a node of no stock kind (NotStock: a test type subclassing
// ArtificialIntelligence) is dispatched through `_DISPATCH_BY_TYPE` /
// `_resolve_dispatch`, as Python's `_dispatch_ai` does (the `foreign` op),
// and its handler's result must be an exact int within int64 (P19:
// TypeError naming the handler otherwise); a handler put there for a stock
// type is not looked at.
//
// THE WALK OBSERVER (P6; TEST-ONLY, as `aitree_set_phase_key_fn`):
// `aitree_set_walk_observer(fn)` makes the core call fn(node) at each node
// dispatch, where `_dispatch_ai` calls `ai.GetShip()` (the walk calls no
// GetShip: the ship is the node's `_ship` row). The walk differential's
// native side logs its walk mark from it; the conftest per-test reset
// clears it.
//
// THE WALK STATE (Stage 5a Task 6b; since Stage 5c Task 5 the core's, plan
// P1, P2; our design, the SDK sees none of it). The oracle's walk globals
// (`_focus_depth`, `_ooa_cache`, `_reached_this_tick`,
// `_reached_this_tick_all`, `_reached_this_tick_all_ids`,
// `_pending_got_focus`) are the core's process-wide state: a depth counter,
// the out-of-action slot (a ship handle and its verdict) and the reached
// and reached-all lists as handle vectors (the reached-all dedup reads the
// vector itself). Since Stage 9+10 Task B2 pending GotFocus is the core's
// too: node handles, each with a capture token (the instance's strong
// reference, focus_edges.h THE CAPTURES) and its GotFocus flag (ai_walk.h
// THE FOCUS EDGES). No Python code can read or write any of it.
//  - A ROOT walk (depth 0) resets it at its start, in Python's order: the
//    slot, then reached, reached-all, pending. A list is emptied in place
//    (no allocation) and its pinned items released after (STORE_GLOBAL's
//    order), so a root walk's lists live until the NEXT root walk starts,
//    where Python's globals let them go (the walk differential's lifetime
//    scenes pin it).
//  - P1 (5a's R10): a root walk nested in another (a focus or activation
//    hook calling tick_ai at the root end) replaces the state; the outer
//    root's LATER root-end statements read the inner walk's lists, while a
//    reconciler already running keeps the list it was handed (Python binds
//    the argument as the statement starts): that list is retired, not
//    emptied, and released when the reconciler returns. No save / restore.
//  - Roster end: `aitree_tick_all` drops the state when the roster returns
//    (its locals already released), normally or with an error pending; the
//    oracle's `release_root_scratch()`. `aitree_release_walk_state()` does
//    the same for the test reset; inside a walk (depth != 0) both drop
//    nothing.
//
// THE PINS (spec R6, plan P3; our design). What the core holds that a
// Python frame or the walk globals would hold -- a root-end loop's loaded
// list and loop variable, the reached and reached-all lists, a retired list
// -- is pinned at each bridge op's pin step, the first thing every op does
// before it can run Python (one owned reference per held entry, taken
// through THE ROW TABLE; a dead weak reference is R4's RuntimeError), and
// when a walk nested in an op returns to its handler, normally or with an
// error (Stage 5c final review M3). A frame's release while an error
// unwinds the core takes the step with that error set aside (M2). Nothing
// else pins: a handler's focus push is pinned by the next op's step or the
// nested return. A pinned item is released at the
// statement where Python released it (the next root walk's start, a
// rollback's `del l[n:]`, a loop's end, a reconciler's return, the walk
// state's release), last item first where Python released a list. A walk
// that made no bridge op pinned nothing and releases nothing. A finaliser
// (SDK conditions tear down in `__del__`) therefore runs where Python runs
// it (the differential's `_finaliser_drop_scene`).
//
// S3, THE ROOT END (since Stage 5c Task 5, in the core). The order is
// Python's: LostFocus in the root's previous `_focused_preprocessors` order,
// GotFocus in arrival (`_pending_got_focus`) order (since Stage 9+10 Task
// B2 the queue, flush, cut and each departure are the core's, Python only
// through the `focus_hook` op: ai_walk.h THE FOCUS EDGES), SetInactive in
// the previous
// `_active_nodes` order, SetActive in reached order. The `{id(n) for n in
// reached}` sets are membership tests by handle. The root's lists are its
// row's (THE ROOT LISTS above); the tree detach (deactivate_tree below)
// resets them (the core's detach, Stage 9+10 Task B4) and the AI inspector
// reads them through ai_node_field. Every
// LostFocus / GotFocus is called as a script step (below).
//
// THE ROSTER BY HANDLE (Stage 5c Task 8; spec R11, R15, plan P10, P12,
// PF6; our design). `aitree_tick_all` reads its globals once, in its
// prologue (`_AI_BREAKDOWN` and `_AI_TICKS`, `AI_MAX_SLEEP_TICKS` and its
// truth, `_TICK_SECONDS` into the cap `game_time + max_sleep *
// _TICK_SECONDS`, the game time as a double), then walks the native set
// index BY HANDLE (native_roster.h next_handle: no reference taken). Per
// ship, from rows only: the defensive skip, the live-row refusal, the
// sleep test (`game_time < due <= cap` as doubles), and `ai =
// ship.GetAI()` as the row's `ai_root` (P10; -1 None, skipped; -2, an AI
// with no AiNode row, asks GetAI through the `get_ai` op, whose answer
// raises R3's TypeError naming its type). The root walk is the core's,
// with the roster's own bridge; the stamp `min(_walk_min_due, cap)` is a
// double into the row; `status == US_DONE` is the walk's int against the
// core's constant (R15), and the oracle's tail is read on the rows since
// Stage 9+10 Task B4 (spec §5.2 B-E5): the root's `ain_done_fired` (owned
// `_done_event_fired`, absent until set) tested and set, then "still
// installed" as the ship row's `ai_root` (re-found through the set index
// when the walk ran Python; a ship whose row went mid-walk reads not
// installed); only then the `root_done` op: an App ship's C ClearAI
// (method_table.h call_native; Ruling OVR-1 slice 4g: an override,
// `ClearAI = None` included, is not consulted; the vector recorder sees it
// at the App-call observer), else, for a ship no App class declares it on,
// `getattr(ship, "ClearAI")()` when callable, else fire_ai_done's C
// function. A done root already fired, or
// replaced, makes no op. THE ROSTER'S HELD SLOTS: the frame's `ship` and `ai`
// locals are filled only by the first bridge op of that ship's walk (or a
// roster op), from the roster's object() and THE ROW TABLE, and released
// where the oracle rebinds them: `ship` at the next ship yielded, `ai` at
// the next ship that reaches the GetAI statement (after GetAI returns, for
// the `get_ai` op). A ship a set holds whose walk makes no bridge op is
// never referenced, and its path makes no CPython call; a ship that left
// every set since its set was reached is found in the registry and held
// from its yield (fix round 1: only a cycle may keep it, and a collection
// before its walk's first op would take it). `aitree_bridge_counts()
// ["held_ships"]` counts the fills.
//
// THE ACTIVATION EDGE (Stage 5a Task 6c; since Stage 5c Task 5 in the core,
// from the row; spec §2 item 6, R1; our design). `node.SetActive()` /
// `node.SetInactive()` is not called: the core runs the stock body, `if
// [not] self._is_active_in_tree: return`, the store of True / False in the
// node's row (owned since Stage 5c Task 2), then, on an edge only, the C
// `_on_activated` / `_on_deactivated` of the node's kind (ConditionalAI's:
// its conditions' C SetActive / SetInactive; a subclass's own hook is never
// called, Ruling OVR-1). Every node has a
// row (P7): 5a's arm calling a test double's own SetActive is gone.
//
// `DAUNTLESS_AI_BREAKDOWN`: with the breakdown on, `_dispatch_ai` hands each
// handler to the Python `_timed_dispatch` (the profiler whose table the
// breakdown report reads; called by name): a foreign type's handler, or for
// a stock kind its C handler (aitree.cc THE BREAKDOWN'S C HANDLERS: the
// kind's native body; OVR-1 fix round 2 F4g, no `_tick_<kind>` global is
// read), which `_timed_dispatch` calls under a timer. `_AI_BREAKDOWN` is read once per roster run, in its
// prologue, and handed to every root walk of that run (R15; Stage 5c Task
// 7); any other host entry (aitree_tick, aitree_run, a condition entry)
// reads it once. Not at each dispatch. The results are the same; the timings carry the
// `_timed_dispatch` frame per node that the walk does not have with the
// breakdown off.
// A diagnostic only.
//
// THE SCRIPT STEP (native App layer Stage 5a Task 4; our design, the SDK
// cannot see it). The walk calls each SDK script entry point itself (a leaf
// Update, a preprocessor method, a GotFocus / LostFocus hook), with no
// `_run_script_step` frame; for a dEndTime preprocessor it computes
// `game_time + 1.0` inside the guarded region, as the old lambda did. On
// success Python is not entered beyond the script. On an error that is an
// Exception (`except Exception as exc:`), the walk attaches the traceback,
// makes it the exception being handled (written into the thread's topmost
// exc_info item, whose previous value is restored exactly afterwards, as
// Python's `except` block does, a generator's own empty item included; so
// `sys.exc_info()` and the `__context__` of anything the report raises are
// what that block gives), calls the module global
// `_report_script_error(ai, type(exc), exc, exc.__traceback__)`, by name at
// the call (spec R8 class ii), and goes on with None. The policy (the
// `_last_script_error` record, the once-per-(node ID, exception type)
// report, the printed traceback, `traceback.print_exception` so the SDK
// script's frames show) stays that one Python body, shared with
// `_run_script_step`, which the oracle and any Python caller still use. A
// BaseException that is not an Exception propagates, unreported. An error
// raised by the report propagates.
//
// THE PREPROCESSOR KINDS (native App layer Stage 5a Task 5; our design, the
// SDK cannot see them). Two preprocessor classes of ours
// (engine/appc/ai_optimized.py) carry a class flag, and the walk runs their
// step itself when `_preprocessing_method` is "Update" and the instance
// has no attribute of its own shadowing the method (Python's attribute
// lookup order: an instance attribute is what Python would call, so it is
// called here too):
//  - phased avoidance (`_dauntless_avoid_base`, the SDK class): with no
//    instance `Update`, the walk looks `Update` up on that base at call time
//    and calls it with (inst, game_time + 1.0) (arity >= 1) or (inst,);
//    a result equal to PS_DONE (App.PreprocessingAI's, read at call time)
//    becomes PS_NORMAL. While `frame_profiler._enabled` is true (read at
//    call time) that runs inside `frame_profiler.scope("ai.avoid")`'s
//    __enter__ / __exit__, the exception passed to __exit__; with it false,
//    no scope at all. With no instance `GetNextUpdateTime`, the interval is
//    `_dauntless_avoid_next(inst)` (the SDK method captured at class build;
//    None reads 0.0), times the phase factor computed in C on the first
//    call only (its Python copy, `ai_optimized._phase_factor`, left engine/
//    in hygiene slice 2.0: tests/fixtures/ai_phase_vectors.json.gz holds its
//    answers) (the `_avoid_phase_applied` latch in the instance's __dict__, kept
//    where it is): the ship's abs(ObjID) for a real int, else the next
//    `ai_optimized._PHASE_FALLBACK` ordinal (read at call time), through
//    the avalanche hash, `((h % 16) + 1) / 16.0`.
//  - ManagePower (`_dauntless_walk_kind == "manage_power"`), with neither
//    method shadowed: PS_NORMAL and an interval of 3.0, no Python call.
// The arity probe is unchanged (functools.wraps keeps the SDK signature on
// our Update); its cache is the row's since Stage 5c Task 4 (below).
//
// THE DEATH CHECK (Stage 5a Task 1; since Stage 5c Task 5 the core's, from
// rows only, spec R12, plan P8; our design, the SDK cannot see the call).
// `_dispatch_ai`'s `ship_death._out_of_action(ship)` is decided from the
// ship's Object row, named by the node's `_ship` row: not `is_damageable`
// (not a DamageableObject) is alive; else `_dying`, or `_life_time` below
// the core's constexpr twin of objects.DYING_THRESHOLD, or `_dead`. A `_ship`
// with no Object row (-2) is alive, empties the slot and is counted. The
// verdict is stored in the slot (the oracle's `_ooa_cache`), keyed on the
// ship's handle. `ship_death._out_of_action` keeps its Python body for its
// callers outside the walk (spec R2); the oracle still calls it.
//
// THE NODE READS (native App layer Stage 5a Task 2; our design). Two node
// methods the walk called are read instead. `contained.IsInterruptable()`
// in `_tick_preprocessing`'s bypass: IsInterruptable is now the C getter
// `1 if self._interruptable else 0` (c_getters._node_getters, as HasFocus and
// IsPaused), so the walk reads the contained node's mirrored
// `ain_interruptable` row (Stage 5c Task 6); a contained object with no
// AiNode row raises TypeError naming its type (plan P7: 5a's type-test arm,
// which called a test double's IsInterruptable(), is gone).
// `ai.GetScriptInstance()` in `_tick_plain`: the walk reads
// `ai._script_instance` (on a PlainAI the owned field's row presence and
// keep, Stage 9+10 Task A2; else generic attribute lookup) and calls the method
// only when that is None (it builds the lazy `_AIScriptInstance`, Python).
// The oracle still calls both methods.
//
// S2 resolves at call time, through `globals`: `_MEMO_KEY_TYPES`, `US_*`.
// The EvalFunc memo verdict (Stage 9+10 Task B3) is C
// (evalfunc_verdict::memoisable), taken on a verdict miss and kept in the
// node's row (ain_memo_verdict_fn_addr + ain_memo_verdict) for the node's
// own kept EvalFunc only; the mirror drops it when ain_eval_fn_addr is
// rebound to another address (the old function may die and its address be
// reused). `c.GetStatus()` (Stage 5a Task
// 6c; spec R1; our design): the walk runs TGCondition's body, `return
// self._status`, and never looks the method up: since Stage 5c Task 7 it
// reads the Condition row (`cond_status`; an int since Stage 7c Task 3,
// OwnedScalar(int) storing int(value), so a bool status reads 1); an
// object in a condition list
// with no Condition row (a test double, None) raises (plan P7: 5a's arm
// calling a double's own GetStatus() is gone).
//
// Bit-exact with the Python roster: the same Python callbacks in the same
// order, every callee resolved at call time through the lookup Python does,
// the same stores, and an exception propagates at the point Python's would
// (skipping that ship's stamp and every later ship). The GIL is held
// throughout; nothing borrowed is held across a Python call.
//
// FRAME-LOCAL LIFETIMES (a standing rule for every native walker function):
// each Python local (the roster's max_sleep, ship, ai, clear; its
// `due` and `status` are C values since Stage 5c Task 8, and `ship` / `ai`
// held slots, THE ROSTER BY HANDLE) is an owned slot
// at function scope that keeps its object until the statement rebinding that
// name, the new object stored before the old one is released (STORE_FAST's
// order); the iterator drops at loop exhaustion and the locals in
// co_varnames order at return (_PyFrame_Clear). A finaliser (SDK conditions
// tear down in __del__) therefore runs at the same point under both rosters.
// In the walk core (Stage 5c) the same rule holds by pinning (THE PINS
// above): a core frame holds handles, pinned at the first bridge op after
// it took them and released where Python released the local.
// One departure, ruled (Stage 9+10 Task B4; B4 review m-1): the roster's
// `get_ai` local (the ship's bound GetAI, from a done root's still-
// installed check to the next done root or the roster's return) is gone,
// because that check now reads the ship row (the Appc contract). A ship
// that left every set and replaced its AI in its own walk is therefore
// released at the next ship's yield (`ship` rebound) instead of at the
// next done root or the roster's end, so its and its tree's finalisers run
// earlier. Only a ship no set holds is affected (the replays cannot see
// it).
//
// `_aitree_run` and `_GLOBALS` are not patch points either: the forwarders
// are Python entry points into the walk, which never calls them.
//
// KNOWN, ACCEPTED DIVERGENCES:
//  - hasattr, getattr, callable and min are the builtins' semantics applied
//    directly, not looked up through LOAD_GLOBAL, so a module-level shadow of
//    one of those names in ai_driver is ignored natively (Python would call
//    the shadow). Nothing defines one.
//  - The roster (native App layer Stage 3c Task 10, spec 2026-11-14 5.2;
//    Stage 5c Task 8, spec R11; our design) imports nothing and calls
//    neither iter_non_rock_ships nor defensive_cloak.is_defensive, nor
//    GetAI: the ships come from the native set index (native_roster.h), the
//    hiding ships from their rows' def_hiding (Stage 4d Task 3), and the AI
//    from the ship's `ai_root` row; only an AI with no AiNode row (-2) is
//    asked of GetAI (`get_ai`). So a patched or wrapped
//    iter_non_rock_ships / is_defensive, or a non-ShipClass object, is not
//    seen, and neither is an overridden GetAI (on the class or the
//    instance) where the roster reads `ai_root` -- every ship whose slot
//    holds None or a node with a row (the Appc contract); the oracle still
//    calls all three. GetAI IS looked up and called, as the oracle does,
//    by the `get_ai` op (a slot holding an AI with no row); since Stage
//    9+10 Task B4 the still-installed check after a tree ends US_DONE is
//    the ship row's `ai_root`, so an overridden GetAI is not seen there
//    either.
//  - The roster's globals (Stage 5c Task 8, spec R15): `_TICK_SECONDS` (and
//    with it the cap) is read once per roster run, in its prologue, as
//    `AI_MAX_SLEEP_TICKS` and `_AI_BREAKDOWN` are; the oracle reads
//    `_TICK_SECONDS` at each ship's sleep test and stamp. A script changing
//    it mid-run is seen from the next run on, by every ship of that run,
//    the walked ship's own stamp included. The sleep test and the stamp are
//    double arithmetic (P12): a game time or cap that is no float is
//    converted once (an int is exact below 2**53), and `status ==
//    US_DONE` reads the core's constant, not the module global (pinned
//    equal, R15).
//  - The roster's held slots (Stage 5c Task 8, spec R11): a ship a set
//    holds whose walk makes no bridge op is never referenced by the roster
//    (the oracle's `ship` / `ai` locals held it and its root from the
//    yield / GetAI statement on); no Python runs while it is not, so only a
//    C-level count could tell. Such a ship whose walk does use Python is
//    fetched from the set index at that walk's first op. A ship that left
//    every set since its set was reached is found in the registry and held
//    from its yield (fix round 1: only a cycle may keep it, and a
//    collection before its walk would take it, where the oracle's
//    generator list held it).
//  - Likewise `tuple`, `int`, `any`, `all`, `type` and `Exception` in S2:
//    the builtins' own operations (PySequence_Tuple, PyNumber_Long, ...),
//    never a module-level shadow.
//  - Cyclic-GC trigger points differ: the native walk allocates less than
//    the Python one did, so a cyclic collection (and with it a finaliser of
//    cyclic garbage) can run at a different point. Deferred, per the ledger.
//  - `load_global` reads `globals["__builtins__"]`, not the builtins the
//    running function captured at its creation.
//  - The GetStatus and activation gates (Stage 5a Task 6c; spec R1): the
//    walk never calls GetStatus on a TGCondition, nor SetActive /
//    SetInactive on any node, so an override, an instance
//    attribute, a class patch or a reassigned `__code__` of any of them is
//    not seen by the walk (the Appc contract; no engine TGCondition
//    subclass overrides GetStatus and no AI node class overrides SetActive
//    / SetInactive). Since Stage 5c Task 7 a condition with no Condition
//    row raises TypeError naming its type (P7), where 5a called its own
//    GetStatus. Python callers outside the walk still call the
//    methods. The walk's own run of their bodies pushes no frame: a tracer
//    or profiler (sys.settrace / setprofile, cProfile) does not see it, and
//    it cannot raise RecursionError at the recursion limit. The oracle
//    still calls all three.
//  - The walk core (Stage 5c Task 5; plan P2, P3, P6, P7, P12, P19, P21):
//    * an object with no AiNode row reached by the walk (a duck-typed
//      double, a node after forget_rows; as a node or in a root list)
//      raises TypeError naming its type (spec R3), where 5a dispatched it
//      through `_DISPATCH_BY_TYPE` and called its SetActive / SetInactive;
//      a row-less root raises before the root reset;
//    * the walk calls no GetShip (the ship is the `_ship` row; P6), and a
//      `_ship` that is no Object reads alive with no IsDying / IsDead read;
//    * a NotStock handler's result (and `_timed_dispatch`'s) must be an
//      exact int within int64 (P19), and the walk returns a fresh int, not
//      the handler's own object;
//    * the game time must convert to a float at each host entry (P12; an
//      int is exact below 2**53), and the min-due slot is a double, so an
//      int due time reads back as a float;
//    * (gone, Task 8) the root's `_focused_preprocessors` / `_active_nodes`
//      are read once, at the reconciler's statement, from the row: both
//      walkers iterate a fresh list (the descriptor's read), so a hook's
//      write during the loop is seen by neither;
//    * the ship is not pinned (an Object row has no handle -> object table
//      here): Python's `_ooa_cache[0]` kept the walk's last ship until the
//      NEXT root walk's start (or release_root_scratch). Natively a node's
//      `_ship` keeps it while the walk state holds the node, so the window
//      is a ship whose root was not pushed (out of action: the dispatch
//      returns before the reached-all push), which is freed when its tree
//      goes rather than at the next root start (an Object's finaliser is a
//      row free deferred to the drain);
//    * a walk that made no bridge op pinned nothing: a node held only by
//      the walk state after such a walk is not kept alive until the next
//      root walk (Python's lists would keep it). Since Task 8 a settled
//      walk makes no op (the root lists are rows), so this is live.
//    * `_retain_subtree_focus` on the rows follows a stock-kind node's
//      `_contained_ai` / `_ais` only where its class declares the owned
//      descriptor; the oracle's `getattr(n, ...)` (its `n.__dict__.get`
//      before Stage 7c) also follows a plain instance attribute of either
//      name on another stock-kind class (a PlainAI subclass carrying
//      `_contained_ai`). Only test types do that (final review M4; ai_walk.h
//      THE LEAF KINDS).
//  - The root lists (Stage 5c Task 8, spec R10, P20): a member with no
//    AiNode row is refused at the write (TypeError), where Python stored
//    anything and its root end raised at the read; the keep leaves the
//    root itself out, so a root's own list no longer keeps it alive (both
//    walkers write through the descriptor, so they agree); an unchanged
//    list is not rewritten, so the keep is not a new (equal) tuple.
//  - The owned node scalars (Stage 5c Task 2) are read and written by
//    handle with no attribute lookup. A subclass property or class
//    attribute of one of those names is refused at construction
//    (pre-flight PF2), so the walk never honours one; a `__dict__` write of
//    one never reaches the row, so neither walker sees it; and the row holds
//    only its type, so a custom truth object or an int subclass stored there
//    is not kept (its truth or int value is, read at the write by the
//    descriptor on both walkers alike; P9, P17). A preprocessor result whose
//    comparison with a PS_* raises now raises at the
//    `_last_preprocess_status` store (R9 as ruled after Task 2), before the
//    FireScript sync and `GetNextUpdateTime`, where before 5c it raised at
//    the mapping after them; both walkers store through the descriptor, so
//    they agree.
//  - The owned node fields (Stage 5c Task 3 mirrored them; Stage 7c Task 3
//    owns them): a value whose truth or encoding raises (`_interruptable`,
//    `_activated`, `_preprocessing_method`, `_skip_dormant`) raises at the
//    assignment, where before 5c it raised at the walk's read; a value the
//    row cannot hold (a malformed `_ais`, a non-iterable `_conditions`, a
//    `_status` int() would lose) is refused (TypeError, counted), and reads
//    are normalised (truth fields read bool, `_ais` / `_conditions` a
//    tuple; spec §11.1). `del` of one is refused. A subclass property or
//    class attribute of one of those names is refused at construction.
//  - The `Sequence.RemoveAI` release order (Stage 7c Task 3, spec §5.4):
//    before 7c `list.remove` released the removed member inside the edit,
//    before the push; now the member is released when the new
//    `_ais_keep` tuple replaces the old, after the row write. Both happen
//    inside RemoveAI; only a finaliser reading that node's row could tell,
//    and none does.
//  - The containers in the core (Stage 5c Task 7; spec R7, R8; plan P7;
//    our design):
//    * a child or `_current_child` with no AiNode row raises R3's
//      TypeError at the read (Stage 7c: a malformed `_ais` is refused at
//      its write, so P14's "not an exact list" TypeError is gone);
//    * a Sequence's `ai._ais[idx]` at a -2 entry or out of the row's
//      range is Python's subscript of the attribute's tuple
//      (`child_entry`); a negative index reads from the end, as Python's;
//    * the frame's `eval_fn` local is not held across the contained AI's
//      tick: a script rebinding the EvalFunc mid-walk drops the frame's
//      hold at the rebinding, not at the frame's return; until Stage 9+10
//      Task B3 the old function was still held by the node's
//      `_evalfn_memoisable` verdict tuple until the node's next evaluation,
//      so its release was not observable there (Task 7 review o3). The
//      verdict is the row's since B3 and holds nothing: the old function
//      is held on by the memo's keep when it has an entry, else it is
//      released at the rebinding (seen only by a finaliser or weakref on
//      the function or what it alone holds; our design). `args` holds no
//      Python object (the `c*` status probes that pinned it are gone, PF1);
//    * the memo's hit is tested on the row against the node's owned
//      `_evaluation_function` and the condition rows, never through the
//      `_evalfn_cache` attribute, so a node class with a `__getattribute__`
//      of its own is not asked (no engine class has one);
//    * a condition's status is read with no Python (Stage 7c: always an
//      int in the row); the comprehension holds no condition reference of
//      its own (a status read runs no script, so nothing can be released
//      under it);
//    * `_refresh_conditional_status` called from Python on a node that is
//      no ConditionalAI reads its (empty) condition row and returns, where
//      Python raised AttributeError on `_evaluation_function`; and
//      `_refresh_conditional_status` / `_eval_conditional` on an object
//      with no AiNode row raise R3's TypeError (P7), where Python ran on
//      any object.
//  - The node's kind (Stage 5c Task 1, plan P5): the row's `ain_kind` /
//    `ain_isa` are decided once, from the type, at registration (for a node
//    built before configure(), at configure()), so a `__class__`
//    reassignment after that is not
//    seen by the walk (5a's once-per-type rule; no engine code reassigns a
//    node's class, and the SDK's only `__class__` writes are in its App.py,
//    which the shim replaces).
//  - The native memos (Stage 5c Task 4; spec R8, plan P14): a memo key or
//    status that is not an exact int within int64 stores no entry (before,
//    bool / float / str / None keys were memoised, a NaN hitting only as
//    the same object), and an arity entry's method is the interned exact
//    str, so a str-subclass method name compares as the exact str does.
//    Both walkers write through the same rule, so they agree; the
//    EvalFunc / probe runs again where it would have hit.
//  - The SelectTarget latch (Stage 5c Task 4; spec R14): the gate's
//    DamageEvent test is decided from the instance's CLASS when the
//    instance is bound, so an instance-level DamageEvent (in its own
//    __dict__) is not seen, and once latched (the sentinel read true) the
//    walk reads nothing for the gate: the sentinel is trusted to be only
//    ever set (ai_driver.py sets it; the SDK never assigns DamageEvent or
//    `pCodeAI = None`). The oracle still evaluates the gate every visit.
//    So a class-level property (or other descriptor) for `pCodeAI` or
//    `_dauntless_codeaiset_done` on a flag-1 class is not read once
//    latched, and any side effect of its getter is skipped (test doubles
//    only: SDK preprocessors keep both as plain instance attributes).
//  - The walk's builtins (`id`, `len`, `isinstance`, `type`, `range`,
//    `float`, `sum`, `getattr`, `callable`, TypeError/ValueError in the arity
//    probe's except) likewise, and so is the `(TypeError, ValueError)` tuple.
//  - A driver function or handler run natively pushes no Python frame:
//    tracers and profilers do not see it, `sys._getframe()` in a script
//    called from it shows no driver frames, a printed traceback lacks them,
//    and the recursion limit counts one level per host entry into the
//    walk (Python would count about four per tick_ai), so a cyclic tree
//    raises RecursionError later natively (Py_EnterRecursiveCall keeps the
//    C stack safe there). Since Stage 5c Task 6 a PreprocessingAI's
//    contained walk recurses inside the core with no host entry: the core
//    stops at kMaxWalkDepth (1000) levels, whatever sys.getrecursionlimit()
//    says, and the host raises RecursionError ("maximum recursion depth
//    exceeded in the AI tree walk").
//  - The leaf kinds in the core (Stage 5c Task 6; plan P7, P11):
//    * a contained object with no AiNode row raises TypeError naming its
//      type, at the bare node's walk of it or at the bypass test, where 5a
//      called its IsInterruptable() or dispatched it;
//    * `_retain_subtree_focus` follows the rows for stock kinds, reading
//      `_contained_ai` only on ConditionalAI / PreprocessingAI and `_ais`
//      only on PriorityListAI / SequenceAI / RandomAI (the classes whose
//      descriptors mirror them): a plain attribute of either name on
//      another stock class (a PlainAI subclass setting `_contained_ai`) is
//      not seen; a NotStock node, a -2 or a malformed `_ais` hands the
//      whole statement to the bridge, which runs it as Python;
//    * after a due PlainAI step the walk reads `ai._status` once the step's
//      locals are released (Python loads it first): only a finaliser of one
//      of those locals writing `_status` could tell;
//    * a PreprocessingAI's `arity >= 1` compares a C integer (an arity is
//      always an exact int within int64: a probe's count or a stored
//      entry, ArityCacheField);
//    * the not-due arm maps the stored `_last_preprocess_status` int on
//      the row, as Python does (the descriptor stores ints, P17);
//    * a leaf forwarder (`_tick_plain`, ...) called by name on a node of
//      another kind runs that kind's body on the node's row (a PlainAI's
//      row reads as a bare PreprocessingAI), where Python would read the
//      missing attributes and raise; the walk itself only ever calls a
//      node's own kind.
//  - `_reached_this_tick_all_ids` (the rollback's `.clear()` / `.update()`
//    included) is the core's dedup over the reached-all handle vector
//    (Stage 5c Task 5): no id set exists, so no id is ever reused across a
//    freed object (a handle carries a generation).
//  - The walk state is not module globals (Stage 5a Task 6b): a Python
//    handler (a foreign type's) or hook can no longer read, append to or
//    rebind the reached / pending lists, the out-of-action slot or the
//    depth by name; `aitree_focus_depth()` reads the depth.
//  - The roster's return drops the walk state also when the roster raised;
//    the game loop's `release_root_scratch()` call after `tick_all_ai` was
//    skipped by an escaping exception.
//  - The arity probe counts `sum(1 for ...)` as a C integer (the same int).
//  - The death check (Stage 5a Task 1; rows since Stage 5c Task 5, R12) is
//    the ship's Object row, not `ship_death._out_of_action`'s method calls:
//    a patched `_out_of_action`, an IsDying / IsDead override or instance
//    attribute on a DamageableObject, a non-DamageableObject that defines
//    IsDying / IsDead, and a rebinding of objects.DYING_THRESHOLD are not
//    seen (the Appc contract; IsDying / IsDead are DamageableObject surface
//    only, so every engine class answers the same as Python's MRO-guarded
//    body; the threshold is the core's constexpr twin, pinned equal by
//    tests/unit/test_ai_walk_core.py). The oracle still calls
//    `_out_of_action`.
//  - The node reads (Stage 5a Task 2): the walk does not call
//    IsInterruptable on an ArtificialIntelligence, or GetScriptInstance on a
//    node whose `_script_instance` is set, so an override or instance
//    attribute of either is not seen there (the Appc contract). Neither has
//    an override in engine/ or the SDK's node classes.
//  - The script step (Stage 5a Task 4): a reported script error's
//    traceback has no `_run_script_step` frame (it starts at the script's
//    own frame), and a script call that raises before entering a Python
//    frame (a wrong-arity call, a C callable) reports with `tb` None, so no
//    "Traceback" block is printed for it; the `[ai] ... raised` header and
//    the exception line (`TypeError: ...`) still print, and
//    `_last_script_error` is still recorded. A patched `_run_script_step` is
//    not seen by the walk; `_report_script_error` is. The step adds no
//    Python frame, so the recursion limit counts one level fewer per step.
//  - The preprocessor kinds (Stage 5a Task 5): our wrapper frames
//    (`Phased*.Update`, `*_NonLethal.Update`, `ManagePower.Update` /
//    `GetNextUpdateTime`) are not entered, so a patch of any of them, or of
//    `frame_profiler.scope` while the profiler is off, is not seen by the
//    walk (spec R1); the phase factor has no Python copy (hygiene slice 2.0),
//    so a module global of ai_optimized named `_phase_key` is not seen
//    either. The test seam is `aitree_set_phase_key_fn(fn_or_None)`
//    (TEST-ONLY, as `ai_memo_force_off`): when set, the walk keys the phase
//    on fn(node) instead of the ship's ObjID;
//    tests/helpers/k1_fight.py's `_deterministic_loop` sets it beside its
//    Python patch and its MonkeyPatch undo clears it, as does the conftest
//    per-test reset. Nor is a subclass of the
//    flagged classes that overrides Update / GetNextUpdateTime at class
//    level (it inherits the flag; none exists). A patch of the SDK class's
//    `Update`, and an instance attribute shadowing either method, are seen.
//    A reported avoidance error's traceback starts at the SDK frame; the
//    scope's __enter__ / __exit__ are found by generic attribute lookup
//    rather than the special-method lookup `with` uses (the same functions
//    for contextlib's manager).
//  - The seams (Stage 5a Task 6a; spec R1, R8, R9): the walk does not look
//    up its class (i) driver names, so a patch of `tick_ai`, `_dispatch_ai`,
//    a `_tick_*` handler, a focus helper, a reconciler, an S2 name,
//    `_note_due` or `_note_due_ret` (a wrapper, a replacement, a reassigned
//    `__code__`, from a test or from a callback mid-walk) is not seen by the
//    walk; a Python caller of the name still reaches the native body. A
//    stock node type's handler is its kind: an entry for it in
//    `_DISPATCH_BY_TYPE`, or a patched `_resolve_dispatch` answering for it,
//    is not seen (the oracle still dispatches through both). The kind of a
//    type is decided once: a type whose bases are reassigned after its first
//    walk keeps its first kind until `aitree_kind_cache_clear()`, as its
//    `_DISPATCH_BY_TYPE` entry kept its handler. With the breakdown on, a
//    stock kind's handler is its C handler (never the `_tick_<kind>`
//    global; OVR-1 fix round 2 F4g), where Python handed
//    `_timed_dispatch` the `_DISPATCH_BY_TYPE` entry.
//  - On an exception, Python keeps the frame's locals alive through the
//    traceback (the frame object) until the caller's `except` clause ends;
//    the native roster releases them before it returns the error. A
//    finaliser of a local can therefore run earlier natively when the roster
//    raises. This cannot be matched from C++ (there is no frame object to
//    hang them on).
#pragma once

#include <Python.h>

#include <cstdint>
#include <span>
#include <vector>

namespace dauntless::host::aitree {

// The functions above, for host_bindings.cc to add to the module.
std::span<PyMethodDef> method_defs();

// The tree detach, the deleted Python `ShipClass._deactivate_ai_tree(root)`
// (Stage 9+10 Task B4, spec §5.2 B-E5). Its callers: the binding
// `aitree_deactivate_tree`, ships_native.cc retire_ai_tree and Track C's
// death walk (death_walk.cc):
// on the main thread, a root with an AiNode row goes to the walk core
// (ai_walk.h THE TREE DETACH: per node of GetAllAIsInTree on the rows,
// LostFocus where it has focus, then the SetInactive edge; then the
// root's two lists emptied), calling Python only for a hook the rows
// cannot rule out; a root with no row runs the old Python body through the
// attributes, each focused node departing through `_dispatch_lost_focus`'s
// C body called directly (OVR-1 fix round 2 F4f: a patch of the ai_driver
// global is seen by Python callers only); off the main thread the detach is
// refused (AB-2). GIL held; 0, or -1 with a Python error set.
// THE CALLER'S CONTRACT (B4 review n-2): `root` is borrowed, and the caller
// must OWN a reference to it for the whole call. The rows path pins each
// member through the core's frames, but the attribute body holds `root`
// only through the bound `GetAllAIsInTree` it read; a non-method callable
// there would not keep it alive, and a hook running `ship._ai = None`
// could then free a borrowed root (so never pass the `_ai` keep's
// borrowed pointer straight in: take a reference first). A caller that
// swallows the failure (Track C's death walk, as `ShipClass`'s `except
// Exception`) must swallow only `PyExc_Exception`: a BaseException that is
// not an Exception propagates, as before.
// A row-less MEMBER of a root that has a row (B4 review n-4): it sends the
// tree to the `tree_nodes` op, which raises R3's TypeError (`_handle_of`)
// before any hook (B2 review N-4's precedent: the TypeError is raised up
// front instead of mid-loop). Off the main thread nothing of this runs: the
// whole detach is refused first (AB-2). Only a root with NO row takes the
// attribute body (aitree.cc detach_by_attributes), on the main thread: each
// member's HasFocus is its C function (method_table call_native), its
// SetInactive the attribute when callable.
int deactivate_tree(PyObject* root);

// sets.current_manager_sync() made natively (native App layer Stage 3c,
// review M-9; our design): App.g_kSetManager against sets._current_manager
// with dict reads only, the Python function called only when they differ
// (or cannot be read as plain module dicts). For a stage that reads the
// native roster, before it reads the set order. GIL held; -1: a Python
// error is set.
int sets_manager_sync();

// The handler kind of a node type (aitree_kind_of's answer; the record's
// ain_kind at construction, ai_native_objects.cc). -1 with an error.
int node_kind_of(PyObject* type);

// `_h.condition_set_active(cond, on, body)` for C callers (the AI family's
// C methods): body -1 the C body of the row's kind (cond_hook), 0 / 1
// TGCondition's / ConditionScript's C body. 0 / -1.
int condition_set_active(PyObject* cond, bool on, int body);

// `aitree_set_children(h, ids, prios, rebind, old_keep, old_unnamed)` for C
// callers: a container's `_ais` in one write (a REBIND of a version a loop
// holds stashes the old content into its pin: THE CHILD-LIST VERSION). 0 /
// -1.
int set_children(std::int64_t h, std::vector<std::int64_t> ids, std::vector<std::int64_t> prios,
                 bool rebind, PyObject* old_keep, PyObject* old_unnamed);

}  // namespace dauntless::host::aitree
