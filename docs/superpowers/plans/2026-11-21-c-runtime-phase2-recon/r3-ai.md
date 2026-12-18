# R3 recon: Track 5, AI node objects

Worktree `native-app-stage0`, branch `ws/native-objects` at dd64a3580. Read-only recon.
Labels: **[code]** = code-read at file:line; **[meas]** = a command I ran (shown); **[inf]** = inferred.
"Row" means today's mirror row (`AiNodeRow` / `ConditionRow`). "Member" means the Phase 2 C++ member.

---

## 0. Corrections to the starting map and the brief

| Claim | Fact |
|---|---|
| Brief: "frozen walker oracle `tests/helpers/ai_walker_oracle.py`, `ai_walk_diff.py`" | **Both are gone.** They were retired in cf264fe14 ("retire the AI walker oracle; the vectors are the walk's contract (Task 4)") [meas: `ls`, `git log --diff-filter=D`]. The contract now is the recorded vectors only: `tests/fixtures/ai_walk_vectors/` (5 dirs, 103 files, 2.5 MB) [meas]. `aitree.h:1-19` says a change that moves a vector is BLOCKED unless Mark rules it a behaviour change [code]. |
| CLAUDE.md: `test_ai_walk_differential.py`, `test_ai_sdk_scripts_differential.py` | Renamed. They are now `tests/unit/test_ai_walk_vectors.py` (59 tests, 57 vector files) and `tests/unit/test_ai_sdk_scripts_vectors.py` (39 vector files: 33 cases from `tests/helpers/sdk_ai_world.py:240-291` plus 6 awake scenes) [meas]. |
| group3: "RandomAI draws from Python's `random` stream, the same stream the SDK uses" | **Wrong.** RandomAI draws through `ai_driver`'s module `random` (`random.choice`, `aitree.cc:3966-3978`, global looked up by name through `n->random` / `n->choice`). The SDK draws through `App.g_kSystemWrapper.GetRandomNumber`, which is a **separate** `random.Random()` instance (`App.py:1025-1039`: `self._rng = _random.Random()`; `randrange(n)`; presentation scope goes to `presentation_rng`) [code]. Today they are two streams. The test harness seeds both with 0 (`_seed_every_rng`: `random.seed(seed)` plus `App.g_kSystemWrapper.SetRandomSeed(seed)`, `tests/host/test_native_k2_differential.py:198-205`) [code]. |
| "32 Owned* descriptor fields on ai.py" | Confirmed: 32 [meas: `grep -c "= native_combat\.(Owned\|Root\|Preprocess\|Arity\|EvalMemo)" engine/appc/ai.py`]. |
| Spec §5.2: "the method table from `app_surface_generated.py`" | Two BC App methods in this family are **not implemented today**. `PlainAI.SetScriptInstance` and `ConditionScript.GetConditionScript` are listed in `app_surface_generated.py:987,331` [code] and absent from ai.py. `GetConditionScript` **is called by the SDK**: `AI/Compound/Defend.py:18`, `pScript = self.pAttackedCondition.GetConditionScript()` [code, SDK]. Today that call raises AttributeError inside a script step. **Found gap: ask Mark before any fix.** The generated table plus its drift test will surface it. |

---

## 1. Inventory

### 1.1 Classes in scope, their BC base, and how they are created

BC bases are from `app_surface_generated.py` SURFACE [meas: python import of SURFACE]. The `ours` column is the class line in `engine/appc/ai.py`.

| Class (ours) | BC bases | BC App methods | Created by |
|---|---|---|---|
| `TGCondition` :111 | `TGObject` (ours derives from nothing) | AddHandler, GetStatus, IsActive, RemoveHandler, SetActive, SetInactive, SetStatus | `__init__` :130 (`_h.condition_init(self)`, then `_handlers=[]`); only as the base of ConditionScript. SDK never calls a TGCondition factory [inf] |
| `TGConditionHandler` :236 | — | AddCondition, ConditionChanged, RemoveCondition | a mixin |
| `ConditionScript(TGCondition)` :251 | `TGCondition` | GetConditionScript (**missing**) | `ConditionScript_Create` :354, `__init__` :282 (id bind, `_import_dotted` + `cls(self,*args)`); also engine `engine/wings/tree.py:44` and `engine/compat/wing_library/Conditions/ConditionWing.py:6` |
| `_AIScriptInstance` :383 | — (ours) | — | the data-bag fallback in SetScriptModule :897, GetScriptInstance :905, GetPreprocessingInstance :1215, and C's one-argument SetPreprocessingMethod (class captured by value at install, `ai_mutators.h:66-70`) |
| `OptimizedFireScript` :429 | BC: a `PreprocessingAI` subclass node with 8 methods | ours: an **empty marker class** mixed into the FireScript wrapper (`ai_optimized._non_lethal_class` :732) | never instantiated on its own. This differs from BC's shape (our design); left as-is |
| `ArtificialIntelligence` :458 | — | CallExternalFunction, GetAllAIsInTree, GetFocusAIs, GetID, GetName, GetObject, GetShip, HasFocus, IsActive, IsInterruptable, IsPaused, Pause, RegisterExternalFunction, Reset, SetInterruptable, Unpause, UnregisterExternalFunction | `__init__` :549 (`_h.ai_node_init(self, pShip)` first, `_h.ai_id_init(self)` last) |
| `PlainAI` :852 | AI | GetScriptInstance, SetScriptInstance (**missing**), SetScriptModule, StopCallingActivate | `PlainAI_Create` :920 |
| `PriorityListAI` :926 | AI | AddAI, RemoveAI, RemoveAIByPriority | `PriorityListAI_Create` :954 |
| `SequenceAI` :960 | AI | AddAI, GetAI, GetLoopCount, RemoveAI, RemoveAIByIndex, SetDoubleCheckAllDone, SetLoopCount, SetResetIfInterrupted, SetSkipDormant | `SequenceAI_Create` :1028 |
| `RandomAI` :1034 | AI | AddAI | `RandomAI_Create` :1078 |
| `PreprocessingAI` :1085 | AI | ForceDormantStatus, ForceStatusChange, ForceUpdate, GetContainedAI, GetPreprocessingInstance, SetContainedAI, SetPreprocessingMethod | `PreprocessingAI_Create` :1243; `PreprocessingAI_Cast` :1247 |
| `ConditionalAI(AI, TGConditionHandler)` :1253 | AI, TGConditionHandler | GetContainedAI, SetContainedAI, SetEvaluationFunction | `ConditionalAI_Create` :1343 |
| `ConditionEventCreator(TGConditionHandler)` :1349 | `TGObject`, `TGConditionHandler` | SetEvent | its class call (SDK `App.ConditionEventCreator()`; App.py:269 re-exports it) [inf] |
| `BuilderAI(PreprocessingAI)` :1438 | PreprocessingAI | AddAIBlock, AddDependency, AddDependencyObject | `BuilderAI_Create` :1514 |
| module functions | — | `ArtificialIntelligence_GetAIByID` :2695, `ConditionScript_GetByID` :368, `ConditionScript_Cast` :358, `TGCondition_Cast` :362 | — |
| **Out of track, but in the file** | | | |
| `ProximityCheck(ObjectClass)` :1527-1930 | ObjectClass | — | the ProximityManager / ObjectClass tracks (non-goal per spec §3). It gets a native ObjectClass part only |
| `CharacterAction(TGAction)` :1932-2690 | TGAction | — | crew/actions (non-goal). Python callers: `engine/bridge_idle_gestures.py:52`, `actions.py:71`, `dialogue_patches.py:188` |
| CSP_* constants :~2680 | — | — | imported by `characters.py:35`, `crew_speech.py:341`, `crew_hazard_prompts.py:124` |

No SDK file and no engine file subclasses an AI class. Only `ai.py` itself does (9 lines) and **31 test files** do [meas: grep `class \w+\((PlainAI|...)`]. Spec §5.1 says a Python subclass keeps working. Tests also use subclasses as foreign types (`_DISPATCH_BY_TYPE`).

### 1.2 Python bodies (App and engine-only), with their cadence

Cadence key: **T** = per tick, **S** = per SDK call, **E** = per event, **B** = tree build or setup, **D** = teardown.

| Method | ai.py lines | What it does | Cadence |
|---|---|---|---|
| TGCondition.SetStatus | 165-193 | `int(status)`; on a change: if `_active`, each live handler's `ConditionChanged(self)`; then **always** builds `App.TGIntEvent_Create()` ET_AI_CONDITION_CHANGED (int, source=dest=self) and `App.g_kEventManager.AddEvent` | S (SDK condition scripts, on every flip) |
| TGCondition.GetStatus | 162 | `_status` (the walk never calls it; it reads the row) | S |
| TGCondition.AddHandler / RemoveHandler / `_live_handlers` | 195-218 | a weakref list with a dedupe by `is`; a handler that cannot be weakly referenced is held strongly; `_handler_freed` :99 prunes dead entries | B, D |
| TGCondition.SetActive / SetInactive | 226-230 | forwarders into `_h.condition_set_active(self, on, 0)` | E (activation edge) |
| ConditionScript.`__init__` | 282-297 | id bind, `_import_dotted`, `cls(self, *args)`, `_init_error` | B |
| ConditionScript.RegisterExternalFunctions | 299-322 | the instance's `RegisterExternalFunctions(pAI)`, swallowed | B (from AddCondition) |
| ConditionScript.SetActive / SetInactive | 347-351 | `_h.condition_set_active(self, on, 1)` (the native body calls the instance's Activate/Deactivate) | E |
| GetModuleName / GetClassName / GetArguments | 324-331 | getters (not App) | S |
| `_AIScriptInstance.__getattr__` | 404-426 | Set*/Get*/Is* data bag | S |
| AI.GetID / GetName / GetObject | 598-601 | getters (GetShip is a C getter, `c_getters.py:102`) | S |
| AI.GetAllAIsInTree | 604-632 | a recursive duck-typed walk: self, then `_ais` children (a tuple entry gives `[1]`), then `_contained_ai` | S; also called back from C: `aitree.cc:4172,4729` and the native FireScript `host_bindings.cc:14212` |
| AI.GetFocusAIs | 634-646 | GetAllAIsInTree filtered by `HasFocus()` | S (FelixReportStatus) |
| AI.IsActive / Pause / Unpause / SetInterruptable | 651-653, 677 | flags (HasFocus, IsPaused and IsInterruptable are C getters, `c_getters.py:314-335`) | S |
| AI.Reset | 654-675 | ACTIVE, due 0.0, then `inst = _script_instance or _preprocessing_instance` (a **truth test** on the SDK instance), then `inst.Reset()`, swallowed | S |
| AI.CallExternalFunction | 705-721 | per mapping: `FunctionName or Name`; a CodeID resolves via `ConditionScript_GetByID`, then `_instance`; else `_external_function_instance()`; then `getattr`, then `method(*args)` | S/E (each SelectTarget retarget, FireScript's first UsingWeaponType, FelixReportStatus) |
| AI.Register/UnregisterExternalFunction | 732-774 | name → list of the SDK's **mapping dict objects**, deduped by (CodeID, fn name) and read at call time | B |
| AI.GetExternalFunctions | 776-779 | introspection (not App) | — |
| AI.SetInactive | 794-799 | the edge, `_on_deactivated` (not App; the attribute body of the tree detach) | E |
| AI.ForceUpdate | 808-844 | `_next_update_time = 0.0` | E (SelectTarget handlers) |
| PlainAI.SetScriptModule | 873-897 | `__import__("AI.PlainAI."+m)`, `cls(self)`, `_h.ai_set_script_instance`; the data-bag on failure | B |
| PlainAI.GetScriptInstance | 902-906 | makes a data-bag lazily (**a side effect**) | S |
| PlainAI.GetScriptModule / `_external_function_instance` / StopCallingActivate | 899, 913, 916 | — | S |
| PriorityListAI.AddAI / RemoveAI / RemoveAIByPriority / GetAIs | 938-951 | AddAI is `_h.ai_add_child` (an EDIT); the two removes REBIND the list | B/S |
| SequenceAI AddAI .. SetSkipDormant | 985-1025 | AddAI is a host call; RemoveAI uses `list.remove` (**equality**) and RemoveAIByIndex both EDIT; SetLoopCount writes `_loop_count` and `_loops_remaining` | B/S |
| RandomAI.AddAI / GetAIs | 1065-1075 | `_h.ai_add_child`, then `self._untried.append(ai)` (Python) | B |
| PreprocessingAI.SetContainedAI / GetContainedAI | 1124-1129 | host call / read | B |
| PreprocessingAI.SetPreprocessingMethod | 1131-1211 | normalises a trailing `()`. One arg: host call (method, then the data-bag). Two args: `optimized_version_of(inst)` (ai_optimized:971), host call, `instance.pCodeAI = self`, then `instance.CodeAISet()` (**unguarded**, by design) | B |
| PreprocessingAI.GetPreprocessingInstance | 1213-1216 | makes a data-bag lazily | S |
| ForceDormantStatus / ForceStatusChange | 1223-1224 | `pass` | S |
| ConditionalAI.SetContainedAI / SetEvaluationFunction / Get* / GetConditions | 1271-1317 | host call or descriptor write | B |
| ConditionalAI.AddCondition | 1284-1314 | `_h.ai_add_condition`; `cond.AddHandler(self)`; the condition's `RegisterExternalFunctions(self)`; `cond.SetActive()` if `_is_active_in_tree` | B |
| ConditionalAI.`_on_activated` / `_on_deactivated` | 1334-1340 | `_h.condition_set_active` over `_conditions` (the stock-hook sentinels) | E |
| ConditionEventCreator AddCondition / RemoveCondition / SetEvent / GetEvent / ConditionChanged | 1363-1410 | a plain list; AddCondition also does AddHandler then `cond.SetActive()`; ConditionChanged does `_h.tickq_post_condition(self._event)` | B / E |
| BuilderAI AddAIBlock .. GetDependencyObjects | 1467-1486 | plain dict/lists | B |
| module tail | 1425-1433, 1498-1511 | `tickq_install`, `ai_row_init_install(native_combat.__dict__)`, `ai_ids_install`, `freeze_stock_hooks()`, `ai_mutators_install({...descriptors..., "bag": _AIScriptInstance})` | import |
| pickling `_row_state` / `_rebuild_row` / `_set_row_state` | 55-90, 153-157, 591-595 | `__reduce_ex__` carries `__dict__` without `_nslot`, `_nrow`, `*_keep`, `*_unnamed`, plus every owned value | only if pickled. The SDK's `__getstate__` copies dicts holding pCodeAI |

`engine/appc/ai_driver.py` (761 lines) [code]:

| Name | Lines | What it is | Fate |
|---|---|---|---|
| `_timed_dispatch`, `ai_breakdown_report`, `_AI_BREAKDOWN`, `_AI_CHILD_TIME`, `_AI_TICKS` | 82-108, 175-184 | dev-only breakdown (`DAUNTLESS_AI_BREAKDOWN`) | keep (dev-only Python callout) |
| `_report_script_error`, `_run_script_step`, `reset_script_error_log`, `_reported_script_errors` | 111-172 | the script-error policy: stderr traceback once per (node id, exc type) | our design. The traceback print is a Python call either way [inf]. Keep it as a callout or move it to C |
| `_DISPATCH_BY_TYPE`, `_UNRESOLVED`, `_resolve_dispatch` | 200-225 | the foreign-type dispatch (only test types reach it) | keep (spec 5.1 subclass rule) |
| `_memoisable_evalfunc`, `_MEMO_KEY_TYPES` | 279-321 | a forwarder to `aitree_memoisable` (C); a tuple the C reads | keep |
| `_aitree` (stale-binding helper) | 378-386 | — | keep |
| `_sync_fire_script_target_subsystem` | 389 | already C (`host_bindings.cc` namespace firesync :16143), called by global name | keep the name or drop it |
| `_ensure_select_target_initialized` | 392-470 | **Python body** (engine work): a TGPythonInstanceWrapper, `dDamageReceived`, 4 `AddBroadcastPythonMethodHandler`s, the initial `pShip.SetTarget` | port to C |
| `_activate_builder` | 482-500 | a forwarder (the body is C, `ai_mutators.cc`) | — |
| `fire_ai_done` | 503-525 | **Python body**: a TGIntEvent ET_AI_DONE (int = id, src = dst = ship), swallowed | port to C. Called from `ships.py:392` and the roster's `root_done` op |
| `AI_MAX_SLEEP_TICKS`, `_env_int`, `_TICK_SECONDS` | 567-593 | read by C from `_GLOBALS` | keep or move into C config |
| `_note_due`, `_walk_min_due_*`, `tick_all_ai` :683, `tick_ai` :710, `_tick_*` :718-743, `_dispatch_lost_focus` :746, `_refresh_conditional_status` :756, `_eval_conditional` :760, `reset_roster_refusals`, `roster_refusals` | — | forwarders | keep as entry points |
| `import random` | 31 | read by C (`n->random`) for RandomAI's draw only | **goes** with the C RNG |

`engine/appc/ai_teardown.py` (265 lines), all Python, our design [code]:

| Function | Lines | Called from |
|---|---|---|
| `tear_down(ship)` | 25-41 | `objects.py:1725` (deletion sweep) |
| `release_tree(root, spare)` | 70-139 | `ships.py:396` (`_retire_ai_tree`); the **C death walk callout** `ship_death.py:311` `(ai_teardown, "release_tree")` via `_h.death_install` |
| `_nodes_of`, `_reachable`, `_condition_instance`, `_watched_outside`, `_event_creators_of`, `_release_event_creator_children` | 44-217 | release_tree |
| `silence(owners)` | 220-265 | `App.g_kEventManager.RemoveBroadcastHandlersIf(methods=teardown)`, `TGPythonInstanceWrapper.SetPyWrapper(None)`, `g_kAIManager._live()` / `Remove` |

What release_tree touches: the node's `_script_instance` and `_preprocessing_instance` set to None; the memos written `(None, None, 0)`; `cond.RemoveHandler(node)`; `cond._instance = None`; and it scans **SDK instance `__dict__`s** for ConditionEventCreators.

`ai_native.py` (362) is the stock-identity gate (`preprocessor_is_stock` :272, stats). It is SDK-forced and **stays** per the brief. `ai_optimized.py` (982) holds the preprocessor-instance replacements and wrappers [code]: `ManagePower` :116 (ours; walk kind `"manage_power"` decided in C), `_phased_avoidance_class` :495, `_non_lethal_class` :732, `_native_select_class` :890, `optimized_version_of` :971. These are **script instances**, not nodes, and they wrap SDK bodies, so they stay Python [inf]. **Decision for the plan:** ManagePower is our own and has no SDK body. It could become a native preprocessor kind, but the walk already answers it in C. Leave it. `ai_sensor_gate.py` (307) patches the SDK's `SelectTarget.FindGoodTarget`, `StarbaseAttack.GetTargets` and `FireScript.TargetVisible`, and the **App class** `ObjectGroup.GetActiveObjectTupleInSet` (:263-307). It is not a node file. It is a cross-track item for Track 1: the patch stays visible because the SDK callers are Python.

### 1.3 Fields: the 32 owned descriptors, and where each goes

Descriptor kinds are in `engine/appc/native_combat.py`: OwnedKept* :3363-3647, OwnedChildList :3679, EvalMemoField :4250, ArityCacheField :4276, RootNodeList :4302, OwnedPresentBool :4375. Row structs are `mirror.h:990-1037` (`AiNodeRow`, `ConditionRow`; about 60 distinct `ain_*`/`cond_*` names [meas]).

| ai.py line | Field | Descriptor | Row field(s) | Writers today | Phase 2 shape |
|---|---|---|---|---|---|
| 125 | TGCondition `_status` | OwnedScalar(int) | cond_status | SetStatus; the row init | int member |
| 128 | TGCondition `_active` | OwnedScalar(bool) | cond_active | condition_set_active (C) | bool member |
| 277 | ConditionScript `_instance` | **OwnedKeptInstance** | cond_inst_set/addr/activate/deactivate | `__init__`, release_tree :133 | **Python slot** (SDK script instance) + method-flag cache |
| 506-514 | AI `_status`, `_has_focus`, `_got_focus_called`, `_next_update_time`, `_is_active_in_tree` | OwnedScalar | ain_status ... | the walk (C), Reset, ForceUpdate, SetInactive | members |
| 521, 523 | `_focused_preprocessors`, `_active_nodes` | RootNodeList | ain_focused(_set), ain_active(_set) + `*_keep` tuples in `__dict__` | the walk's root end, the detach | handle vectors (the keep tuples go: `store_root_keep` op deleted) |
| 530 | `_done_event_fired` | OwnedPresentBool | ain_done_fired(_set) | the roster (C) | member (presence + bool; absent reads AttributeError today) |
| 545 | `_ship` | OwnedRef("Object") (+ `_ship_keep`) | ain_ship | the row init | ship **handle** (Track 1/2 object) |
| 546 | `_interruptable` | OwnedScalar(bool) | ain_interruptable | SetInterruptable | member |
| 859 | PlainAI `_script_instance` | **OwnedKeptInstance** (focus) | ain_script_inst_set/addr, ain_focus_got/lost | SetScriptModule, GetScriptInstance, release_tree | **Python slot** + focus flags |
| 933 / 975 / 1053 | `_ais` (PriorityList / Sequence / Random) | OwnedChildList | ain_ais, ain_ais_priority, ain_ais_version + `_ais_keep` / `_ais_unnamed` | AddAI (EDIT), removes (REBIND/EDIT) | handle vector + **version/stash semantics kept** (R7) |
| 969, 971 | Sequence `_current_index`, `_loops_remaining` | OwnedScalar | ain_current_index, ain_loops_remaining | the walk, SetLoopCount | members |
| 976 | `_skip_dormant` | OwnedScalar(bool) | ain_skip_dormant | SetSkipDormant | member |
| 1054 | Random `_current_child` | OwnedRef("AiNode") | ain_current_child | random_draw (C via `current_child_set`) | handle |
| 1102 | `_last_preprocess_status` | PreprocessStatusField | ain_last_preprocess_status | preprocess_step | member (R9 mapping) |
| 1108 / 1257 | `_contained_ai` (Preprocessing / Conditional) | OwnedRef("AiNode") | ain_contained | SetContainedAI | handle |
| 1110 | `_preprocessing_instance` | **OwnedKeptInstance** (select_gate, focus) | ain_pre_inst_set/addr/damage_event, ain_select_latched | SetPreprocessingMethod, GetPreprocessingInstance, release_tree | **Python slot** + DamageEvent/focus flags |
| 1115 | `_preprocessing_method` | **OwnedKeptMethod** | ain_pre_method_set/truth/id | SetPreprocessingMethod | **Python slot** (str identity matters: `method_is_current`) + interned id |
| 1119 | `_preprocess_arity_cache` | ArityCacheField (+ keep) | ain_arity_* | arity probe | member + keep slot |
| 1259 | `_evaluation_function` | **OwnedKeptCallable** | ain_eval_fn_set/addr | SetEvaluationFunction | **Python slot** (EvalFunc) |
| 1260 | `_conditions` | OwnedRefList("Condition") | ain_conditions | AddCondition | condition handles (a non-TGCondition test double still has its GetStatus called: `ai_driver.py:337-338`) |
| 1266 | `_evalfn_cache` | EvalMemoField (+ keep) | ain_memo_* | eval miss | member + keep slot |
| 1454, 1456 | BuilderAI `_activated`, `_activation_failed` | OwnedScalar(bool) | ain_activated(_failed) | activate_builder (C) | members |

Row-only fields with no descriptor: `ain_kind`, `ain_isa` (decided per type), `ain_hook`, `cond_hook` (the stock-hook verdicts, `native_combat.py:5678-5795`), `ain_memo_verdict*`, `ain_pre_inst_damage_event`, `ain_select_latched`.

**Plain `__dict__` fields that become members or slots** [code, the line where each is set]:

| Class | Field | Set at | Readers | Phase 2 |
|---|---|---|---|---|
| AI | `_name` | :559 | GetName | member (str) |
| AI | `_paused` | :560 | IsPaused (C getter reads the attribute), Pause/Unpause | member |
| AI | `_external_functions` | :568 | Call/Register/Unregister/GetExternalFunctions | slot (dict of name → list of the **SDK mapping dicts**, read lazily at call: keep the dict objects, [inf] an eager (CodeID, name) snapshot would differ if a script mutates a mapping after registering) |
| AI | `_last_script_error` | :585 | `_report_script_error`; vectors | member/slot |
| AI | `_id` | `ai_id_init` (C) | GetID | member; counter `ArtificialIntelligence._next_id` (class attr, Python, `ai.py:474`) moves to C |
| PlainAI | `_script_module` | :867, :887 | GetScriptModule (orbit_altitude, shuttle_service), inspector | member (str) |
| SequenceAI | `_loop_count`, `_reset_if_interrupted`, `_double_check_all_done` | :981-983 | GetLoopCount; two stored-unused | members |
| RandomAI | `_untried` | :1063, AddAI :1069, random_draw (C via setattr) | the walk, the inspector, vectors | **handle multiset** (`list.remove` removes the first equal one; duplicates allowed) |
| BuilderAI | `_module_name`, `_blocks` (dict name→AI), `_dependencies`, `_dep_objects` (arbitrary values), `_activation_error` | :1461-1465 | the activation (C reads them by attribute), `ai_walk_vectors.py:469-470` | members + slot (`_dep_objects` values are Python) |
| ConditionScript | `_module_name`, `_class_name`, `_args` (tuple of Python), `_init_error` | :286-297 | getters, the inspector (`__dict__.get("_class_name")`, `"_args"`) | members + slot (`_args`) |
| TGCondition | `_handlers` (weakref list) | :151 | AddHandler/RemoveHandler/SetStatus, `_watched_outside` | see §7 R-H: native handles for native handlers (ConditionalAI, ConditionEventCreator), weakref slot for Python ones (TGConditionAction, `actions.py:1245`) |
| TGCondition | `_obj_id` | `condition_init` (C, `next(ids._counter)`) | GetObjID; the id maps | member; **shares `engine/core/ids._counter` with TGObject ids (Track 1)** |
| ConditionEventCreator | `_conditions`, `_event` | :1360-1361 | ai_teardown `_release_event_creator_children` | members (handles) + slot (`_event`: a Python TGEvent, `events.py:121`) |

---

## 2. Native pieces to build on

| Piece | File:line | What it gives |
|---|---|---|
| Walk core (Python-free) | `native/src/combat/src/ai_walk.cc` (2,134), `.../include/dauntless/combat/ai_walk.h` (669) | every node kind's body by handle over `Mirror&` (`tick`, `run_node`, `condition_set_active`, `lost_focus`, `deactivate_tree` :597-644), focus/activation reconciles, the walk state, pins, the `Bridge` interface :417-578 |
| Row structs | `mirror.h:990` `AiNodeRow`, `:1030` `ConditionRow`; generic ids `Field::ain_*` (`mirror.h:63`) | natural seeds for the node members (rename to the object, drop the generic field-id access) [inf] |
| Host bridge | `native/src/host/aitree.cc` (5,363) + `aitree.h` (936): `HostBridge` ops :3363-4240; names table :120-335; Python entries :5230-5363 (`aitree_tick_all`, `aitree_tick`, `aitree_run`, `aitree_refresh_conditional`, `aitree_eval_conditional`, `aitree_note_due`, `aitree_walk_min_due(_reset)`, `aitree_deactivate_tree`, `aitree_set_children`, `condition_set_active`, `aitree_kind_of`, `aitree_object_of`, counts) | the ops are exactly the remaining Python seam (§3) |
| Mutators + builder activation | `native/src/host/ai_mutators.cc` (1,359): `ai_add_child`, `ai_set_contained`, `ai_add_condition`, `ai_set_script_instance`, `ai_set_preprocessing`, `aitree_activate_builder`, `ai_mutators_install`, `aitree_builder_install` (:1290-1312) | C bodies that today write through descriptor proofs. They become plain member writes |
| Row init | `ai_row_init.cc` (421): `ai_node_init`, `condition_init`, `ai_row_plans_clear`, `ai_row_init_install` (:390-398) | the factory's construction point (it becomes "create native object + shadow") |
| Id maps | `ai_ids.cc` (376): `ai_ids_install`, `ai_id_init`, `condition_script_id_bind`, `ai_by_id`, `condition_script_by_id`, `condition_by_obj_id`, `condition_obj_id_forget`, `condition_obj_ids_clear`, `ai_ids_sizes`, `ai_ids_bind_deferred` (:309-334) | weak id → object lookups through the row object table |
| Edges | `condition_edges.cc` (345, `aitree_set_stock_hooks` :290, `g_cond_active` FieldRef :321), `focus_edges.cc` (202, captures), `evalfunc_verdict.cc` (201, `aitree_memoisable`) | the hook verdicts and the focus captures |
| Tick queues | `tick_queues.cc` (433): `tickq_post_condition`, `tickq_drain_conditions`, `tickq_install` (:372-395) | ConditionEventCreator's deferred post (already native) |
| Native stock preprocessors | `host_bindings.cc` stockmemo :14327-14462, FireScript `fire::` (calls `GetAllAIsInTree` + `CallExternalFunction` through Python attributes :14212-14220; draws `App.g_kSystemWrapper.GetRandomNumber` through Python :13578-13584), firesync :16143-16517 | stays (SDK-forced gate). Its draw and its external-function calls can call C directly after Track 5 |
| C method getters | `c_getters.py:102` (GetShip ← `_ship`), `:314-349` (HasFocus, IsPaused, IsInterruptable, TGCondition.IsActive); `method_getters.cc`, `getters_rows.cc` | the seed of the generated tables |
| GIL discipline | `gil_guard.h`; `aitree.cc:2005-2023` `OpScope` (DAUNTLESS_REQUIRE_GIL + AllowPythonScope), `aitree.cc:4196-4235` `enter_core` (NoPythonScope over the core) | Stage 11+12 B4: the core runs under NoPythonScope and every op re-allows Python |
| Presentation RNG | `native/src/host/presentation_rng.cc` | the C GetRandomNumber must keep App.py:1031's `in_scope()` routing |
| C++ tests | `native/tests/combat/ai_walk_test.cc` (283 AI-row refs), `mirror_test.cc` (120) [meas] | a fake Mirror/Bridge harness for the core |

---

## 3. SDK-forced residue: where C calls Python today, and what stays

| Call site | Calls | SDK-forced? | Python object held |
|---|---|---|---|
| `aitree.cc:2387` plain_step_impl | `GetScriptInstance()` (only if `_script_instance` is None), `inst.Update(...)`, `inst.GetNextUpdateTime()` | yes | PlainAI script instance (slot) |
| `aitree.cc:3092` preprocess_step_impl | the preprocessor method by name (arity from `inspect.signature`, `arity_impl` :2973), `GetNextUpdateTime`, phased avoidance (:2757-2900), firesync by global name | yes, except the phased-avoidance and firesync glue (ours) | preprocessing instance + method str (slots) |
| `aitree.cc:2900` select_target_impl | `_ensure_select_target_initialized(inst)` by global name | **no** (our substitute for BC's C++ CodeAISet). Port it; its inside calls App (`TGPythonInstanceWrapper`, `AddBroadcastPythonMethodHandler` x4, `pShip.SetTarget`) | sentinel `_dauntless_codeaiset_done` on the SDK instance |
| `HostBridge::focus_hook` :3604 | GotFocus / LostFocus on the focus instance | yes | the capture tokens (`focus_edges.cc`) |
| `HostBridge::condition_hook` :3558 | instance `Activate` / `Deactivate`, swallowed | yes | condition instance slot |
| `HostBridge::condition_activate` :3500, `condition_super` :3589, `activation_hook` :3483 | a Python `SetActive` / `SetInactive` / `_on_(de)activated` override (cond_hook/ain_hook 2) | no (a patch or subclass path; see R-P) | — |
| `HostBridge::eval_conditional` :3861 / `eval_impl` :1237 | the EvalFunc on a memo miss | yes | EvalFunc slot |
| `HostBridge::random_draw` :3945 | `ai._untried` get/set, `random.choice(ai._untried)`, `list.remove` | **no**. It goes: C RNG plus a native untried pool, no Python | — |
| `HostBridge::activate_builder` :3779 → `ai_mutators.cc` | `__import__`/`sys.modules`, `BuilderCreateN(ship, *deps, **dep_objects)`, `gc_freeze.note_growth()` | yes (block builders); gc_freeze is ours | `_dep_objects` values, module name |
| `HostBridge::foreign` :3395, `timed` :3466 | `_DISPATCH_BY_TYPE` handler; `_timed_dispatch` (dev) | test/dev only | — |
| `HostBridge::store_root_keep` :3680 | `<name>_keep` tuples into `__dict__` | **no**. It goes | — |
| `HostBridge::child_entry` :3998 | `_ais` re-read, the stash | **no** (descriptor plumbing). The **semantics stay** (R7) | — |
| `HostBridge::bad_ref` :3803 | raises for a -2 ref | partly (a non-node member) | — |
| `HostBridge::get_ai` :4104 | `ship.GetAI()` for a -2 root | no; goes once every root is native | — |
| `HostBridge::root_done` :4133 | `ship.ClearAI()` by attribute lookup, else `fire_ai_done` | ClearAI is ShipClass (Track 2) C; fire_ai_done is ours | — |
| `HostBridge::tree_nodes` :4167, `aitree.cc:4729` | `GetAllAIsInTree()` for a tree the rows cannot follow | no | — |
| `HostBridge::refresh_verdict` :3660 | `native_combat.refresh_verdicts` (Python) | no (goes with native_combat) | — |
| `_report_script_error` by global name (from the core's script-step policy) | stderr traceback | ours | — |
| ai.py, Python-side callouts that remain SDK-forced | `SetScriptModule` `__import__`+`cls(self)` (:889-892); `ConditionScript.__init__` `_import_dotted`+`cls(self,*args)` (:292-294); `SetPreprocessingMethod` `optimized_version_of` (Python, ai_optimized), `instance.pCodeAI = self`, `instance.CodeAISet()` (:1172-1211); `ConditionScript.RegisterExternalFunctions` → the instance's (:315-320); `CallExternalFunction`'s final `method(*args)` (:721); `Reset` → `inst.Reset()` (:670-673); `SetStatus` → a handler's `ConditionChanged` (only Python handlers: TGConditionAction) | yes (script calls) | — |
| Event posts | SetStatus ET_AI_CONDITION_CHANGED (:187-193), fire_ai_done ET_AI_DONE (ai_driver:516-522), ConditionEventCreator (tickq) | delivery is through the native bus; the **event objects are Python** (`App.py:1387` `TGIntEvent_Create` → `_TGIntEvent`; `events.py:121` `TGEvent(TGObject)`) | the TGEvent is made through a callout unless an events track makes it native [inf] |
| Pickle hook | `__reduce_ex__` | yes (the SDK `__getstate__` copies dicts holding pCodeAI) | — |

The SDK never calls `AddHandler` itself [meas: SDK grep `.AddHandler(` gives 0; the only `def ConditionChanged`s are DynamicMusic.py:385 and ChainFollowThroughWarp.py:65, both event handlers, not condition handlers]. So every handler is engine-made: ConditionalAI, ConditionEventCreator, or TGConditionAction.

---

## 4. Outside readers and writers of the family's internals

Measured with a grep of the private-field names over `engine/ App.py tools/`, excluding ai.py, ai_driver, ai_teardown and native_combat [meas]:

| File:line | Reads/writes | Fix in Track 5 |
|---|---|---|
| `engine/ui/ai_inspector_model.py:43-232` (23 hits; dev-only UI) | `_status`, `_has_focus`, `_next_update_time`, `_interruptable`, `_conditions`, `_contained_ai`, `_preprocessing_method`, `_preprocessing_instance`, `_current_child`, `_ais`, `_current_index`, `_script_module`; `cond.__dict__.get("_class_name"/"_args")`, `cond._status` | rewrite onto App getters plus a dev-only native dump (`_h.ai_node_debug(node)`). A test reads it: `tests/unit/test_ai_inspector_model.py` |
| `engine/systems/shuttle_service.py:1580` | `node._script_instance` (deliberately NOT GetScriptInstance, which creates a bag) | needs a no-side-effect read. Options: App `GetScriptInstance` (it creates a bag when none; Python side effect) or an engine-only C call. **Decision** |
| `engine/orbit_altitude.py:60` | `getattr(cond, "_instance", None)` | the BC App `GetConditionScript()` (missing today) is exactly this. Implementing it serves both this and SDK Defend.py:18 (a found gap: ask Mark) |
| `engine/appc/ships.py:343-430` (Track 2) | SetAI/ClearAI write `_ai` (OwnedAiRoot `native_combat.py:3650`, has_ai); `_retire_ai_tree` calls `fire_ai_done` and `ai_teardown.release_tree(old, spare)`; `_deactivate_ai_tree` → `_h.aitree_deactivate_tree`; `_ai_next_walk_due` :167 (roster due stamp) | cross-track: the ship's AI root slot and walk-due become ShipClass members the roster reads |
| `engine/appc/ship_death.py:22,177,311` (Track 4) | `_h.death_mark_dead`; the death walk's callout `(ai_teardown, "release_tree")` | once release_tree is C, the death walk calls it directly |
| `engine/appc/objects.py:1721-1725` (Track 1) | `ai_teardown.tear_down(obj)` on the deletion sweep | call the C teardown |
| `engine/core/loop.py:52` | `tick_all_ai` | unchanged entry |
| `engine/core/frame_profiler.py:588,749-756` | `ai_breakdown_report`, `ai_native.stats` | unchanged |
| `engine/host_loop.py:332,7526` | `install_ai_sensor_gate`, `ai_native.reset_stats` | unchanged |
| `engine/core/gc_freeze.py:44,163` | `note_growth()`, read by C by name | unchanged |
| `engine/wings/tree.py:37,44,179` | `ConditionScript_Create`, App AI surface; doc refs | unchanged (App surface) |
| `engine/appc/c_getters.py:102,314-349` | the AI getter table entries | replaced by the generated table |
| `engine/appc/native_combat.py` | descriptor kinds; `register`/`row_plan`/`_init_by_assignment` :5548-5675; hooks `_ai_hook`/`_cond_hook`/`refresh_verdicts`/`freeze_stock_hooks` :5678-5795; `_ai_flags` :5797; `_ain_isa` :6719; `forget_rows` :6003; `reset` → `ai_driver.reset_roster_refusals` :673 | the AI part goes in Track 5 (spec says Track 7 deletes the rest) |
| `tools/record_evalfunc_verdicts.py:114` | `ai_driver._memoisable_evalfunc` | unchanged |
| `App.py:257-276` | re-exports the ai.py classes and factories | factories become the native ones; names unchanged |

No `__dict__` read of an AI node in `engine/` outside the family, except the inspector's condition `__dict__.get` [meas].

---

## 5. Tests

A grep of AI private names (fields plus `_DISPATCH_BY_TYPE`, `_ensure_select_target_initialized`, `_activate_builder`, `_dispatch_lost_focus`, `_handlers`) over `tests/` gives **112 files** [meas; the list is in `scratchpad/p2-recon/r3_testfields.txt`, classified in `r3_testclass.txt`]. 255 files import the AI modules [meas]. 31 files subclass AI classes; 7 files `setattr` on AI classes directly (`test_stage910_mutators` 8, `test_stage910_edges` 5, `test_stage5a_node_getters` 4, `test_ai_id_registry` 4, `test_stage910_focus` 1, `test_stage7c_ai_fields` 1, `test_stage5a_gates_gone` 1) [meas]. Ten files pickle or copy AI nodes [meas].

### 5.1 Machinery tests: they delete or rewrite with the descriptors

Each has many hits of `_nslot` / `combat_get|set|dump` / `native_combat.Owned*` / `_keep` / `__dict__` [meas, the `mach=` column]:

| File | mach | What it pins | Fate |
|---|---|---|---|
| `tests/unit/test_ai_tree_construction_calls.py` | 59 | Stage 9+10 single-host-call construction | rewrite to "factory makes native + shadow" |
| `test_owned_kinds_7b.py` | 39 | owned kinds | AI parts delete |
| `test_row_plan.py` | 30 (+7 subclasses) | row plans | delete the AI parts |
| `test_ai_walk_core.py` | 21 (+7 patches) | core over rows | rewrite (members) |
| `test_ai_node_memos.py` | 20 (2 vectors) | the memo views | rewrite reads; the vectors must not move |
| `test_stage5a_preprocessor_kinds.py` | 20 (3 vectors) | walk kinds | as above |
| `test_ai_node_mirror_pushes.py` | 20 | pushes | delete |
| `test_stage7c_ai_fields.py` | 18 | owned fields | delete/rewrite |
| `test_ai_node_owned_fields.py`, `test_owned_field_guard.py`, `test_owned_field_guard_cxx.py` | 17/17/12 | the owned guard | delete the AI parts |
| `test_ai_node_rows.py` | 14 | rows | delete |
| `test_stage910_mutators.py`, `test_stage910_method_flags.py`, `test_stage910_edges.py`, `test_stage910_focus.py` | 12/12/10/4 (+patches) | descriptor-proof paths, hook verdicts, patch-honouring | rewrite; the patch cases need a ruling (R-P) |
| `test_stage5a_node_getters.py`, `test_stage5a_glue_gates.py`, `test_ai_due_time_walking.py`, `test_ai_driver_subsystem_target_sync.py`, `test_ai_walk_nothing_due_no_python.py`, `test_conditional_eval_memo.py`, `test_native_target_rating.py`, `test_evalfunc_verdict_native.py`, `test_ai_tree_release_on_replace.py` | 11 .. 4 | mixed | rewrite reads |
| `tests/helpers/ai_walk_vectors.py`, `ai_row_dump.py`, `ai_edge_scenes.py`, `event_bus_oracle.py` | 12/11/5/10 | harness | §5.3 |

### 5.2 Behaviour tests: they keep their intent; private reads become App or dump reads

`mach=0`: about 60 files [meas]. Among them: `test_ai_activation_lifecycle` (21 name hits), `test_ai_script_exception_guard` (3 patches), `test_builder_ai_activation`, `test_ai_driver_leaf_focus`, `test_ai_detach_clears_focus`, `test_ai_reparent_activation`, `test_out_of_action_slot`, `test_force_update_reschedule`, `test_random_ai_without_replacement` (reads `_untried`), `test_get_focus_ais`, `test_condition_external_functions`, `test_condition_activate`, `test_ai_teardown_on_death`, `test_ai_event_creator_children_release`, `test_ai_tree_teardown_collect`, `test_gc_refreeze_ai_trees`, `test_ships_freed_on_mission_swap`, and the integration smokes (`test_*_smoke.py`, `test_m2objects_live_path`, `test_dormant_priority_child_recovers`, `test_fed_attack_survives_power_management`, `test_condition_hooks_reach_combat_ai`). Each reads 1-21 private names. Under shadows with no field attributes these become AttributeError. The plan needs ONE test-only native dump (named fields, the same normalised values) and a mechanical rewrite per file. The plan must not add per-field Python accessors (anti-goal).

### 5.3 The vector harness and the recorded vectors

| Fixture | Replayed by | What it records | What Track 5 breaks |
|---|---|---|---|
| `ai_walk_vectors/test_ai_walk_vectors/` (57) | `tests/unit/test_ai_walk_vectors.py` | call log (instance-level wrappers of script methods, EvalFuncs, `cond.Activate/Deactivate`, ForceUpdate/Reset, BuilderCreateN; module glue `_ensure_select_target_initialized`, `_sync_fire_script_target_subsystem`, `fire_ai_done`, `_report_script_error`, **`random.choice`**: `ai_walk_vectors.py:540-585`), plus a per-tick node snapshot `_NODE_FIELDS` :588-597 | (a) the snapshot reads `_status`.. by attribute (:611-619) and `_paused`, `_untried`, `_last_script_error`, `_activation_error` from **`__dict__`** (:658-661): every read must go through the test dump, and the text must stay identical. (b) Glue moved to C vanishes from the log: extend the fixed filter `FILTERED_NAMES` (:1334; precedent is the Stage 9+10 controller ruling on R1, 2026-11-19, which filtered `cond.SetActive/SetInactive`). (c) **`random.choice` lines and the drawn child move under the C RNG.** |
| `.../test_ai_sdk_scripts_vectors/` (39) | `test_ai_sdk_scripts_vectors.py` | the same, over SDK scripts (120/360 ticks) | 11 SDK AI files call `GetRandomNumber` (15 calls) [meas: grep SDK `AI/`]: Preprocessors, NonFedAttack, FedAttack, StationaryAttack, Defensive, Intercept, PhaserSweep, Warp, FollowThroughWarp, Ram, IntelligentCircleObject. The cases that reach a draw within the window move **if the C generator's sequence differs from `random.Random(0).randrange`** [inf] |
| `.../test_ai_walk_vectors_launch/` (2: k1 gameloop trees, dumb fire trees) | `test_ai_walk_vectors_launch.py` | per-tick digests (`tick_digest` :1131) | move with any RNG change [inf] |
| `.../test_stage5a_preprocessor_kinds/` (3), `.../test_ai_node_memos/` (2) | those tests | the same recorder | reads only (§5.3a) |
| `tests/fixtures/ai_edge_vectors.json.gz` (9 cases: activate_order, ask_focus, builder, falsy_condition, helm_graft, rebind_before_flush, root_done, shared_condition, warp_clear_ai) | `test_ai_edge_vectors.py`, built by `tests/helpers/ai_edge_scenes.py` | the edge order through `mark` entries | should hold (behaviour) if reads are re-pointed |
| `tests/fixtures/ai_row_init_vectors.json.gz` (12 fresh classes + builds) | `test_ai_row_init_vectors.py`, `test_row_plan.py`, `test_ai_tree_construction_calls.py`; dumper `tests/helpers/ai_row_dump.py` | `row` = `combat_dump` of the row, `attrs` through descriptors, **`dict` = the `__dict__` keys and their types** (e.g. `_nrow`, `_nslot`, `_ship_keep`, `_paused`) [meas: gzip read] | **necessarily moves**: it is a representation contract. It must be retired or replaced by an App-level construction vector. That is **not** covered by the §8 RNG consent, so Mark rules (R-V) |
| `tests/fixtures/evalfunc_memoisable_vectors.json` | `test_evalfunc_verdict_vectors.py` | verdicts over the corpus | unaffected (C already) |
| `tests/fixtures/tick_queue_vectors.json` | `test_tick_queue_vectors.py` | the retired tick-queue oracle's traces; **cannot be re-recorded** (its docstring) | unaffected if ConditionEventCreator keeps `tickq_post_condition` |
| `tests/helpers/death_schedule_diff.py` (+ `death_schedule_vectors.json.gz`) | uses `run_scene` | the death walk incl. the tree detach | moves with the RNG (death draws: Track 4) |
| `tests/helpers/native_ai_ab.py`, `tests/integration/test_native_ai_ab.py` | A/B of `ai_native._force_python` | byte-identical seeded scenes | stays; both arms share the RNG |

Measured: vector files that contain `random.choice` entries [meas: `gzip -dc | grep -o random.choice | wc -l`]:

| File | Count |
|---|---|
| `test_ai_walk_vectors/test_random_ai_tree_no_sensors_evasive_shape` | 138 |
| `test_ai_walk_vectors/test_r7_random_add_ai_mid_draw` | 80 |
| `test_ai_walk_vectors/test_every_stock_handler_runs_natively` | 20 |
| `test_ai_walk_vectors/test_a_patched_driver_function_is_called_by_both_walkers[_ensure_select_target_initialized]` | 20 |
| `test_ai_walk_vectors/test_the_ai_breakdown_path_dispatches_through_timed_dispatch` | 8 |
| `test_ai_sdk_scripts_vectors/test_awake_scene_walks_identically[NoSensorsEvasive]` | 2 |

**`_PATCHABLE`** (`test_ai_walk_vectors.py:2717`) is `("_ensure_select_target_initialized",)`. When that glue moves to C, the precedent is `_memoisable_evalfunc` (B3) and `_activate_builder` (B5): the name leaves `_PATCHABLE` and its parametrized vector file is dropped (`:2709-2716`).

Run-scene plumbing that Track 5 must keep working: `run_scene` restarts the AI and object id counters by monkeypatching `ArtificialIntelligence._next_id` and `ids._counter` (`ai_walk_vectors.py:852`). It also replaces `ai_driver._DISPATCH_BY_TYPE` (:854). If the counters move to C, the harness needs a test hook to set the bases.

conftest resets (`tests/conftest.py`): `aitree_release_walk_state`/`aitree_roster_count` (:1046), `reset_script_error_log` (:1651), `_DISPATCH_BY_TYPE.clear()` (:1786), `aitree_kind_cache_clear` (:1800), phase-key fn (:1809), walk observer (:1814), `uninstall_ai_sensor_gate` (:1957). Keep all of them.

C++ tests: `native/tests/combat/ai_walk_test.cc` and `mirror_test.cc` follow the row structs.

---

## 6. Recording plan input (Task 0)

**Already pinned** (keep them byte-identical through Track 5; that is the checkpoint gate): the 103 AI walk vectors, `ai_edge_vectors`, `evalfunc_memoisable_vectors`, `tick_queue_vectors`. The vectors that move only for the RNG are listed in §5.3: the 6 `random.choice` files, every SDK-script and launch vector whose script draws, and death_schedule. The **retire-or-replace** candidate is `ai_row_init_vectors` (representation).

**No recorded contract yet** (candidates, R-numbered in the Stage 11+12 §9 pattern; record from today's Python and C before any code moves):

| # | Behaviour that moves to C | Suggested scenes and contents |
|---|---|---|
| A1 | External-function registry: Register (dedupe key), Unregister (None = all, else by key), CallExternalFunction dispatch order across mappings, CodeID → `ConditionScript_GetByID` → `_instance`, a missing method skipped, PlainAI vs PreprocessingAI vs base `_external_function_instance` | directed scenes + FedAttack SelectTarget retarget + FelixReportStatus; log every dispatched `(node, fn name, args)` and the registry after each op |
| A2 | TGCondition SetStatus fan-out: change detection (`int()` coercion, a bool reads 1), handler order, dead weakref pruning, the strong fallback, the `_active` gate, then the ET_AI_CONDITION_CHANGED post (int/src/dst) unconditionally on a change; AddHandler dedupe; RemoveHandler first match | ConditionalAI + ConditionEventCreator + TGConditionAction on one condition; inactive vs active; a handler freed mid-list |
| A3 | GetAllAIsInTree / GetFocusAIs order (duck-typed `_ais` then `_contained_ai`, duplicates kept, PriorityList tuples) | every stock shape + a graft (HelmMenuHandlers OverrideAIInternal) |
| A4 | Reset / ForceUpdate (the `or` truth test on the script instance, the swallowed `inst.Reset()`) | the 4 SDK scripts with Reset (FollowWaypoints, Warp, ManeuverLoop, IntelligentCircleObject) + TractorDockTargets |
| A5 | `release_tree` / `silence` / `tear_down`: which instances and conditions are released, spare handling, event-creator children, which broadcast handlers are removed, which wrappers are cleared, which AI processes stop, in order | SetAI replace, graft (spare), ClearAI(0) detach-only, death, deletion sweep; record via event-bus handler table + `g_kAIManager._live()` + `__del__` marks |
| A6 | `_ensure_select_target_initialized`: the 4 broadcast registrations (types, method names, targets), the TGPythonInstanceWrapper owner idiom (weak), the initial SetTarget, the sentinel | FedAttack/NonFedAttack with ForceCurrentTargetString |
| A7 | `fire_ai_done` / root_done: ET_AI_DONE payload, the ClearAI-vs-fire choice | SetAI/ClearAI, root US_DONE, a ship with ClearAI shadowed |
| A8 | Construction contract at the App level (to replace `ai_row_init_vectors`): every App getter of a fresh object per class + `GetID`/`GetObjID` sequences in FedAttack/NonFedAttack builds, with no row or `__dict__` content | 12 classes as today's `fresh` + `builds` |
| A9 | BuilderAI Python-side lists (AddAIBlock overwrite, dependency order) feeding the C activation | CallDamageAI + directed cycles (already partly in `ai_edge_vectors` `builder`) |
| A10 | RandomAI pool semantics independent of the RNG: refill order (`list(_ais)`), duplicates, AddAI mid-cycle appends to untried, removal by first-equal | record the pool and the `len()` passed to each draw, not the draw. That **survives** the RNG change and pins the pool |
| A11 (RNG) | The stream merge: count and order of every GetRandomNumber / random.choice draw per tick in the golden fights and the AI vectors | a draw tap (test-only) on both streams; it tells the plan exactly which vectors move under the C RNG and why |

---

## 7. Risks, ordering, traps

**R-RNG (largest vector churn).** RandomAI and GetRandomNumber are separate generators today, both Mersenne Twister seeded 0 in tests. Spec §6 makes them one C stream.
- **Trap:** the §8 consent covers re-recording "golden fights and death vectors". It does **not** name the AI walk vectors, the SDK-script vectors or the launch digests. These move too: at least 6 files certainly (`random.choice` lines), plus any SDK-script vector whose scripts draw. **Mark needs to rule** that the RNG re-record covers them.
- **Option to minimise churn** [inf, builder's call per §7 of the spec]: implement the C generator as CPython's MT19937 with `init_by_array` seeding, and implement `randrange(n)` as `_randbelow_with_getrandbits`. Then `GetRandomNumber` stays bit-identical to today's `random.Random(seed).randrange`. Only scenes where RandomAI (or a moved engine draw) interleaves would move. Production entropy seeding is per process; `SetRandomSeed` reseeds.
- The C RNG must live where the Python-free walk core can draw inside `NoPythonScope` (the combat library). The App `GetRandomNumber` keeps `presentation_rng.in_scope()` routing (App.py:1031).
- The native FireScript's draw (`host_bindings.cc:13578`) goes through `App.g_kSystemWrapper.GetRandomNumber` by attribute. Decide: call C directly, or keep the App call (the patch rule).

**R-GC (lifetime and cycles).**
- Every node with a script instance is a cycle: node → `_script_instance_keep` → SDK instance → `pCodeAI` → node. The same holds for `_preprocessing_instance`, `_evaluation_function` (EvalFuncs are module functions, so mostly no cycle), and the condition `_instance` → `pCodeCondition`.
- Today the keeps sit in `__dict__`, so the cyclic GC sees them.
- Spec §5.1: the shadow owns the native object, and the native object holds a borrowed back pointer. If Python-object slots live **inside the C++ object**, the collector cannot traverse them, and unreleased trees (tests, grafts, anything not torn down) **leak forever**.
- **Rule for the plan:** keep slot objects GC-visible. Either store them in the shadow's instance dict (as the keeps are today), or give the shadow type a `tp_traverse`/`tp_clear` that visits the native object's slots.
- Pinned by `test_ai_tree_teardown_collect.py`, `test_gc_refreeze_ai_trees.py`, `test_ships_freed_on_mission_swap.py`, and the presentation-RNG falsifier noted in `ai_teardown.py:12-16`. Weakrefs: TGCondition handlers and the id maps need weakref-able shadows (ordinary classes: fine).

**R-P (the patch and override rule against today's behaviour).**
- Today the native edges honour a patched or overridden `TGCondition.SetActive/SetInactive`, `_on_activated/_on_deactivated`, GotFocus/LostFocus and `ConditionScript` super targets. These are hook verdicts 0/1/2: `native_combat.py:5678-5760`, `condition_edges.cc`, the A3 review M5 rule and the B1 review M-1 ruling.
- Spec §5.2: "a patch changes Python callers only". Under that rule the C edge calling `TGCondition.SetActive`'s C body directly would **stop** honouring a Python subclass override or patch.
- Stock and SDK are unaffected: the SDK never subclasses or patches. But it reverses a recorded ruling, and `ai_edge_vectors`, `test_stage910_edges` (5 patches) and the walk vectors with foreign hooks pin it.
- **Decision:** either keep the verdict-2 "call Python" arm for Python subclasses (the spec 5.1 subclass rule suggests yes), or rule it gone. The script-instance hooks (GotFocus etc.) are SDK objects, so they stay calls regardless.

**R-R7 (iterator semantics).** The child-list VERSION plus REBIND stash (`aitree.h:174-185`, `child_entry`) exists so that a script editing `_ais` mid-loop is seen exactly as a Python list iterator would see it. Pinned by `test_a_script_editing_the_list_mid_loop_is_seen_as_python_sees_it`, `test_add_ai_on_a_priority_list_being_scanned` and `test_r7_random_add_ai_mid_draw`. Without Python lists, the version and stash semantics must be kept in the native member, or those vectors move. Do not "simplify" them away.

**R-H (handler list typing).** Handlers are only ConditionalAI, ConditionEventCreator (both native after Track 5) and TGConditionAction (`actions.py:1245`, Python, non-goal). The list therefore holds a mix of native handles and weakref slots, in **one** registration order. `_handler_freed` pruning and the strong fallback for non-weakref-able handlers must be kept.

**R-V (vector re-shaping needs rulings).**
- `ai_row_init_vectors` (records rows plus `__dict__` keys) cannot survive. It needs a retire-and-replace ruling (proposal A8).
- The walk-vector snapshot's `__dict__` reads (`_paused`, `_untried`, `_last_script_error`, `_activation_error`) must be re-pointed to a native dump with identical normalised output.
- Glue that moves to C (`fire_ai_done`, `_ensure_select_target_initialized`, `random.choice`, maybe `_report_script_error`) needs `FILTERED_NAMES` extended. The precedent (Stage 9+10 R1) was a controller ruling.
- `_PATCHABLE` loses `_ensure_select_target_initialized` (B3/B5 precedent).

**R-ID (ids shared across tracks).** `TGCondition._obj_id` comes from `engine/core/ids._counter`, shared with every TGObject (Track 1). `ids.get_object_by_id` resolves conditions via `condition_by_obj_id` (E2M0.py:156). The AI id counter is `ArtificialIntelligence._next_id`. Both are monkeypatched by the vector harness (`ai_walk_vectors.py:852`). Move them with Track 1's id work, or expose test hooks.

**Cross-track ordering:**
- Track 0 first: slots, callout, factory/shadow, C RNG.
- Then Track 1 (TGObject ids, ObjectGroup; TGEvent stays Python), then Track 2 (ShipClass `_ai` root/has_ai/`_ai_next_walk_due` members, SetAI/ClearAI/`_retire_ai_tree`/`_deactivate_ai_tree`, `GetShip` handle). The roster reads ship members.
- Track 4's death walk calls `release_tree` as a Python callout (`ship_death.py:311`). Once Track 5 makes release_tree C, the callout becomes a direct call. So **Track 5's teardown and Track 4's death walk touch the same seam**: order them, or do them together.
- `ai_sensor_gate`'s patch of `ObjectGroup.GetActiveObjectTupleInSet` must stay assignable after Track 1.
- `ProximityCheck` and `CharacterAction` live in ai.py but belong to other tracks or non-goals. Consider moving them out of ai.py first, so Track 5's rewrite of ai.py does not touch them.

**What must move together inside Track 5:**
- The descriptor kinds and the bridge ops that serve them: `store_root_keep`, `child_entry` stash, `random_draw`, `get_ai` -2, `bad_ref` -2, `refresh_verdict`.
- The mutators (`ai_mutators.cc`) and the row init (`ai_row_init.cc`).
- The id maps (`ai_ids.cc`).
- `native_combat`'s AI register, row-plan and hook code.
- The vector harness's reads and the test dump.
- No dual path in between (spec §5.4).

**Threading.** The walk is GIL-held. The core runs under NoPythonScope and every op is an AllowPythonScope (`aitree.cc:2005-2023`, `4196-4235`). Every op deleted by Track 5 is one fewer Python re-entry. The C RNG draw and the untried pool become core-internal, so they need no op. The SDK callouts (§3) remain the only ops. Keep `DAUNTLESS_REQUIRE_GIL` at the callout helper.

**Re-entrancy traps to keep.**
- SDK scripts mutate the tree mid-walk: AddAI, SetContainedAI, SetAI, ClearAI and BuilderCreateN during Update (the R7 and P1 nested root walks in `aitree.h` THE WALK STATE).
- `__del__` finalisers of SDK conditions run where Python would run them (pins, `_finaliser_drop_scene`). With native slots, releasing a slot is the point where `__del__` runs, so the release must happen at the same statement.

**Perf.** `test_ai_walk_nothing_due_no_python.py` is the exit pin: a quiet walk makes zero Python calls. Measured by SIG-208/209. Members should only reduce op count. Take the spec's interleaved pair at the checkpoint after Tracks 4-6.
