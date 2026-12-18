# Stage 7d (set membership) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each set membership door becomes one native call that writes the
read-only `SetMembers` dict(s), the `SetIndex` and the Set row's contact ids.
`GetObject` / `GetFirstObject` / `GetNextObject` become native.
`_containing_set` becomes C++-owned. `DAUNTLESS_SET_INDEX_AUDIT` is deleted.

**Architecture:**
- Task 1 freezes today's door behaviour as a pure-Python oracle with a
  seeded differential, green on the unchanged tree.
- Task 2 adds `SetMembers` and the native doors.
- Task 3 moves the Set row write into them.
- Task 4 adds the native SDK getters.
- Task 5 converts `_containing_set`.
- Task 6 records the oracle to vectors, retires it, and writes the docs.

**Tech Stack:** C++ (CPython C API type and pybind11 bindings in
`native/src/host`; `SetIndex` in `native/src/combat`), Python 3.11, pytest,
gtest.

**Spec:** `docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md`.
Recon: session scratchpad `s7/recon-next/r-7de.md` §7d.

## Global Constraints

- **Rules:** session scratchpad `rules-stage7.md`. That means:
  - no launches;
  - launch-list files are edited but never run;
  - the banned git commands stay banned; stage explicit paths only;
  - commit with `git commit -F`;
  - build only with `cmake --build build -j 6 --target dauntless _dauntless_host combat_tests`.
- **Commit trailers (exactly):**
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` /
  `Claude-Session: https://claude.ai/code/session_0179sU6997Zgb2BU153GXnqx`.
- **Branch:** off the 7c tip. Line numbers below are from the 7e tip:
  re-anchor them by name.
- **No golden or A/B expectation may move.** The door differential (Task 1)
  stays green after every task.
- **Appc contract:** no gate honouring a Python override. `GetNextObject`'s
  non-int argument path is argument-shape dispatch, not an override gate
  (spec §2.4).
- **Inside a native door,** no Python-reachable step (a GC-tracked
  allocation, an isinstance, a DECREF that can free) runs between the dict
  write and the index write. Dropped refs are parked until both agree
  (spec §2.2).
- **The door must not write the mirror off the main thread** (spec §2.3).

## Review Focus

1. Re-entrancy: a collection or `__del__` inside a door, or a re-entrant
   door from a removal handler. The dict, `_non_torpedo` and the index must
   agree at every Python-visible point.
2. `_non_torpedo`'s three branches. That includes the in-place rebuild and
   `previous`'s torpedo flag read before the core add.
3. Set row push points: exactly today's conditions (spec §2.3), and
   off-main deferral.
4. `GetNextObject`: first match, LEAVING included, wrap, `kNoId`, non-int
   arguments.
5. `_containing_set`: every former `__dict__` reader, C++ included, now
   reads the row. Torpedo and DebrisChunk are untouched.

## Parallelism

- **Task 1 runs first and alone.** It must pass on the unchanged tree.
- **Tasks 2 → 3 → 4 run strictly serially.** They edit the same si layer,
  `set_index.{h,cc}` and `sets.py`.
- **Task 5** touches `objects.py`, nc's `_k4_player_frame`, hb regions far
  from si (~14712, ~14850, ~23550), `c_getters.py` and the owned guards. It
  is independent of Tasks 2-4. It may run in parallel with them **only in
  its own worktree** off the same base, merged before Task 6. Otherwise it
  runs after Task 4.
- **Task 6 runs last.**

---

### Task 1: Freeze the door oracle and its seeded differential (S, 0.25)

**Files:**
- `tests/helpers/set_doors_oracle.py` (new).
  - **What it copies, verbatim, over `ShadowSet`:** the three doors,
    `_index_member`, `_forget_in_proximity`, `_clear_containing_set`,
    `GetObject` / `GetFirstObject` / `GetNextObject`, and the facade's push
    conditions (`on_added`, `on_leaving`, `on_removed`).
  - **`ShadowSet` holds:** plain `objects` / `non_torpedo` dicts, a LEAVING
    set, a containing map and an effect log.
  - **Contact view:** modelled as `distinct_live`.
  - **Imports:** no `engine` import. The class tests are injected.
- `tests/unit/test_set_doors_differential.py` (new).

**Interfaces:**
- `ShadowWorld(is_ship, is_nebula, is_torpedo, is_planet, is_sun, is_rock)`
  with `.add(set, ident, obj)`, `.remove(set, name)`, `.delete(set, name)`,
  `.hide(set)`, `.first(set)`, `.next(set, obj_id)`, `.get(set, name)`,
  `.state()`, `.log`.

**Tests (non-launch):** the differential of spec §6.1.
- Seeds: ≥ 8 × 200 ops.
- Op set: every op the spec lists, including removal handlers that re-add
  or remove.
- Compared after each op: the items of `_objects` and `_non_torpedo`;
  containing sets; class lists, contact views, `held_sets`, handles; the
  Set row ids; the ordered effect log.
- The real side is spied on: `AddEvent`, `_fire` subscriber,
  `on_exited_set`, ObjectGroup, `broadcast_object_deleted`,
  `publish_added`, `proximity_cache.bump`, `contact_refresh.mark_dirty`,
  `hum_allocator.mark_dirty`.
- An assertion that the run reached every op and a duplicate-entry walk.
- **Mutation proof.** Three planted mutations (spec §6.1) each fail it.
  Use backup by `cp`, then restore and `diff`.

**Focused runs:**
- `uv run pytest tests/unit/test_set_doors_differential.py tests/unit/test_set_index.py -p no:cacheprovider`;
- the tree guards.

- [ ] Write the oracle and the differential. Run them on the unchanged
  tree: green.
- [ ] Mutation proof, recorded in the report.
- [ ] Also report: does the §2.3 stale-order case occur in the seeds?
  Count it, but change nothing.
- [ ] Commit.

### Task 2: `SetMembers` and the native doors; delete the audit (M, 0.5)

**Files:**
- `native/src/host/set_members.{h,cc}` (new, plus its CMake source-list
  entry). The `SetMembers` dict subtype of spec §2.1, with:
  - test-only `_set_members_copy(members, cls)`;
  - mutators, `__init__` args and `__reduce(_ex)__` all refused.
- `native/src/combat/include/dauntless/combat/set_index.h`,
  `src/set_index.cc`:
  - an `is_torpedo` record flag (add, `set_is_torpedo`);
  - `torpedo(obj)`;
  - `holds(set, obj)` (every entry, LEAVING included).
- hb, si:
  - `set_door_add(set, ident, obj, rec) -> int flags`;
  - `set_door_leaving(set, ident) -> int`;
  - `set_door_pop(set, name, absent) -> (removed|absent, int)`;
  - `set_index_holds(set, obj)`;
  - `set_index_reclassified` also takes `is_torpedo`;
  - the `set_index_audit()` / `"audit"` early return is deleted from the
    target-rating code (~10922, ~11068).

  The raw `set_index_add` / `_leaving` / `_remove` bindings get no
  production caller. Their direct test callers move onto the doors, or the
  bindings are renamed `_test_*` (spec §2.6).
- `engine/appc/sets.py`:
  - `__init__` binds both names to `_h.SetMembers()`;
  - the three doors are rewritten per spec §2.2, with Python calls in
    today's order;
  - `_index_member` is deleted;
  - `GetClassObjectList`'s audit block is deleted.
- `engine/appc/set_index.py`:
  - `record_args(obj)` and the flag constants;
  - `on_added` / `on_leaving` / `on_removed` are deleted;
  - `on_reclassified` passes `is_torpedo`.
- `engine/appc/ai_native.py`: `REASONS` without `"audit"`.

**Interfaces:**
- `set_index.record_args(obj) -> tuple` (10 values, spec §2.2).
- `set_index.NT_CHANGED`, `CONTACT`, `DEFERRED`.
- `_h.SetMembers`.
- `_h.set_door_add` / `set_door_leaving` / `set_door_pop` /
  `set_index_holds`.

In this task the doors still call `set_index._push(pSet)` (unchanged)
whenever they return `CONTACT`. Task 3 moves the row write native.

**Tests:**
- New `tests/unit/test_set_members_type.py` (spec §6.4).
- Rewrite these in `test_set_index.py`:
  - the audit and bypass tests (~524-552) become read-only tests;
  - the writer guard (~598-760) adds the `_non_torpedo` rebinds and items,
    and the `dict.<mutator>(<x>._objects …)` / `dict.__setitem__` forms,
    with a positive case for each;
  - the raw-binding GC tests (~265-407) move onto the doors where the
    intent survives.
- Other rewrites:
  - `test_native_target_rating.py` (~624-644): delete the audit case and
    update the `REASONS` reads;
  - `test_stage4c_host_walks.py` `_counted`: a counting `SetMembers`
    subclass through `_set_members_copy`;
  - `test_native_combat_world.py` (~447).
- **Launch-tier, edit only:** `tests/unit/test_stage3e_roster_handles.py`
  (~444-457): the audit test becomes a direct `set_index.handles`
  assertion.
- ctest: `set_index_test.cc` gets torpedo-flag cases and `holds`.

**Focused runs:**
- `uv run pytest tests/unit/test_set_doors_differential.py tests/unit/test_set_members_type.py tests/unit/test_set_index.py tests/unit/test_set.py tests/unit/test_set_index_targeting.py tests/unit/test_contact_index_set_maintenance.py tests/unit/test_set_transition_events.py tests/unit/test_torpedo_set_membership.py tests/unit/test_proximity_manager_iteration.py tests/unit/test_proximity_cached_candidates.py tests/unit/test_proximity_cache_generation.py tests/unit/test_stage4c_collidables_roster.py tests/unit/test_stage4c_host_walks.py tests/unit/test_object_groups.py tests/unit/test_ship_iter.py tests/unit/test_native_target_rating.py tests/unit/test_native_combat_world.py -p no:cacheprovider`;
- `ctest --test-dir build -R combat_SetIndex`;
- the tree guards.

- [ ] Write the failing tests: the type refusals, the guard forms, and
  the re-entrancy cases.
- [ ] Implement, then build.
- [ ] Focused runs. The differential stays green.
- [ ] `grep -rn DAUNTLESS_SET_INDEX_AUDIT engine native tools tests`
  returns only the spec and plan history.
- [ ] Commit.

### Task 3: The Set row's contact ids written natively (S, 0.25)

**Files:**
- hb, si:
  - `write_contacts(Host&, set)` (spec §2.3), called by the three doors on
    today's push conditions, and by `set_index_hide`, `hide_all`,
    `forget_set` and `reset`;
  - the main-thread check against `nc._MAIN_IDENT` (aitree's
    `on_descriptor_main_thread` pattern);
  - the `DEFERRED` flag;
  - the binding `set_index_write_contacts(set)`.
- `engine/appc/native_combat.py`:
  - `push_set_members` keeps `@_main_or_queue` and calls
    `_h.set_index_write_contacts`;
  - `_members` is deleted.
- `engine/appc/set_index.py`:
  - `_push` becomes `contact_refresh.mark_dirty("set")` only;
  - `hide_contacts` / `hide_all_contacts` / `forget_set` / `reset` mark
    dirty from the returned sets;
  - a door's `DEFERRED` calls `native_combat.push_set_members(pSet)`.
- `engine/appc/sets.py`: the flag follow-ups.
- `engine/appc/contact_index.py`: its docstring at ~32.

**Interfaces:**
- `_h.set_index_write_contacts(set) -> None`. The ids it writes are equal
  to the old `_members` output.

**Tests:**
- New `tests/unit/test_set_row_contacts_native.py` (spec §6.4). It uses a
  real thread for the off-main case, as `test_stage3e_offmain.py` does.
- The differential's Set row comparison is unchanged and green.

**Focused runs:**
- `uv run pytest tests/unit/test_set_row_contacts_native.py tests/unit/test_set_doors_differential.py tests/unit/test_stage3e_offmain.py tests/unit/test_contact_index_set_maintenance.py tests/unit/test_set_index.py tests/unit/test_native_can_detect.py tests/unit/test_native_combat_world.py -p no:cacheprovider`;
- the tree guards.

- [ ] Write the failing tests: the spy proves no Python round trip; an
  off-main door queues.
- [ ] Implement, build, run the focused tests.
- [ ] Commit.

### Task 4: Native `GetObject` / `GetFirstObject` / `GetNextObject`; proximity read (S, 0.25)

**Files:**
- `set_index.{h,cc}`:
  - per-set `by_id` (own id → `std::set<seq>`; LEAVING included; `kNoId`
    never inserted), kept by add, overwrite, remove and `forget_set`;
  - `next_after_id(set, id) -> optional<IndexKey>`.
- `native/src/host/method_getters.cc` `kFixed`:
  - `"SetClass.GetObject"` (METH_O);
  - `"SetClass.GetFirstObject"` (METH_NOARGS);
  - `"SetClass.GetNextObject"` (METH_O: an exact int goes through `by_id`;
    anything else calls `SetClass._get_next_object_py`).
- `engine/appc/c_getters.py`: install them on `SetClass`.
- `engine/appc/sets.py`:
  - the three methods are deleted, except `_get_next_object_py`, which is
    today's body verbatim;
  - `_forget_in_proximity` reads `_h.set_index_holds`.

**Interfaces:**
- `SetClass._get_next_object_py(obj_id)`.
- `SetIndex::next_after_id`.

**Tests:**
- New `tests/unit/test_set_iteration_native.py` (spec §6.4).
- Extend the differential's walks: −1, a duplicate, LEAVING, wrap, an
  id-less member, `bool` / `float` arguments.
- ctest `by_id` cases.

**Focused runs:**
- `uv run pytest tests/unit/test_set_iteration_native.py tests/unit/test_set_doors_differential.py tests/unit/test_set.py tests/unit/test_object_groups.py tests/unit/test_proximity_manager_iteration.py tests/unit/test_c_getters.py tests/unit/test_mission_harness.py -p no:cacheprovider`;
- `ctest --test-dir build -R combat_SetIndex`;
- the tree guards.

`test_mission_harness.py` references `GetNextObject`. Grep it for launch
markers before running; if it has any, edit only.

- [ ] Write the failing tests.
- [ ] Implement, build, run the focused tests.
- [ ] Commit.

### Task 5: `_containing_set` C++-owned (S-M, 0.3)

**Files:**
- `engine/appc/objects.py`: `_containing_set = native_combat.OwnedRef("Set")`.
- `engine/appc/native_combat.py`: `_k4_player_frame` reads the row's ref
  (`combat_get_ref` or 7b's C read), not `player.__dict__`.
- hb:
  - the player-set read (~14712-14730), `startfire::target_ok`
    (~14850-14872) and `combat_k2_planets` (~23550-23600) read
    `ObjectRow::_containing_set` and resolve through 7e's native weak
    table. A −2 resolves through the keep, as `OwnedRef` does;
  - the `s_containing_set` intern is deleted.
- `GetContainingSet` (`c_getters.py` ~83): via 7b's chosen read path. Under
  7b option B, add a `kRef` replica.
- `tests/unit/test_owned_field_guard.py`: `OWNED_NAMES` gains
  `_containing_set`.
- 7b's `test_owned_field_guard_cxx.py`: its `_containing_set` entries go.
- 7b's `test_mirrored_field_ledger.py`: drop the row.
- If no `NativeRefField` user remains on the 7c tip, delete
  `NativeRefField`, its `_REF_DESCRIPTORS` entry in
  `tests/helpers/fire_diff.py`, and the related ledger rows.
- **Oracle policy (spec §6.2):** `tests/fixtures/k2_planets_vectors.json`
  is recorded from `tests/helpers/oracle_k2_planets.py` **before** the
  field changes. Then `test_stage4c_k2_planet_rows.py` and
  `test_set_index.py` read the vectors, and the oracle is deleted.

**Interfaces:** none new. `ObjectClass._containing_set` reads and writes as
before.

**Tests:**
- New `tests/unit/test_containing_set_owned.py` (spec §6.4).
- The vector-backed `test_stage4c_k2_planet_rows.py`, with its mutation
  proof.
- **Launch-tier, edit only, if a read needs it:**
  `test_stage4a_getter_differential.py` (~311: Torpedo, expected
  unchanged), `test_torpedoes_dropped_on_mission_swap.py` and
  `tests/integration/test_native_collisions_differential.py`.

**Focused runs:**
- `uv run pytest tests/unit/test_containing_set_owned.py tests/unit/test_stage4c_k2_planet_rows.py tests/unit/test_set.py tests/unit/test_set_transition_events.py tests/unit/test_system_frames.py tests/unit/test_c_getters.py tests/unit/test_placement.py tests/unit/test_physics_object.py tests/unit/test_native_can_detect.py tests/unit/test_native_k2_bindings.py tests/unit/test_native_combat_world.py tests/unit/test_native_combat_mirror.py tests/unit/test_native_deferred_registration.py tests/unit/test_native_row_free_events.py tests/unit/test_sensors_panel.py tests/unit/test_collision_broadphase.py tests/unit/test_target_menu_shim.py tests/unit/test_owned_field_guard.py tests/unit/test_set_doors_differential.py -p no:cacheprovider`
  (grep every file for launch markers first);
- the 7b guard tests;
- the tree guards.

- [ ] Record the k2-planets vectors and do their mutation proof.
- [ ] Write the failing tests.
- [ ] Convert the field and the readers. Build.
- [ ] Run the focused tests.
- [ ] Delete `oracle_k2_planets.py`.
- [ ] Commit.

### Task 6: Record → retire the door oracle; docs (S, 0.15)

**Files:**
- `tests/fixtures/set_doors_vectors.json`: recorded from the oracle over
  the differential's seeds, with labels, not ids.
- `tests/unit/test_set_doors_differential.py`: replays the vectors.
- `tests/helpers/set_doors_oracle.py`: deleted, **after** the mutation
  proof shows the vectors catch the three planted mutations.
- **Docs:**
  - the `set_index.py` module docstring (one writer; no audit; no Python
    round trip);
  - si's comment block in hb (~6264-6286);
  - the `sets.py` comments;
  - the `contact_index.py` docstring;
  - the programme spec item 7 (7d status line);
  - the 7d spec's Outcome.
  - CLAUDE.md: no row names the audit or the index (grep it). Change only
    what greps.
- **Follow-up:** the spec §2.3 stale-order quirk goes in the spec's
  Outcome, for Mark.

**Focused runs:**
- `uv run pytest tests/unit/test_set_doors_differential.py tests/docs -p no:cacheprovider`;
- the tree guards.

- [ ] Record the vectors and do the mutation proof (recorded in the
  report).
- [ ] Delete the oracle.
- [ ] Write the docs.
- [ ] Commit.

### End of 7d (controller, standing consent)

- **Headless golden A/B against the 7c tip:** zero diff, else BLOCKED.
- **7d's launch-tier tests:**
  - `tests/integration/test_native_ai_ab.py`
  - `tests/integration/test_golden_fights.py`
  - `tests/unit/test_stage3e_roster_handles.py`
  - `tests/unit/test_stage4_exit_no_python_ship_pass.py` (its allow-list
    may name the old Python `GetNextObject` / `GetObjectList`; edit if it
    names a deleted function)
  - `tests/unit/test_stage4c_ship_list.py`
  - `tests/unit/test_stage4a_getter_differential.py`
  - `tests/unit/test_torpedoes_dropped_on_mission_swap.py`
  - `tests/integration/test_native_collisions_differential.py`
  - `tests/host/test_native_k2_differential.py`
- **Owed to the end of stage 7:** perf (`combat_stress` 128 Release), the
  merge gate, and Mark's live check (spec §8).
