# C runtime programme, phase 1: clean-up and the target-menu O(n²)

**Status:** written 2026-11-21. Branch `ws/native-cleanup` off `release/0.4`
`7937294f9` (worktree `native-app-stage0`).

## 1. Why

Mark set the target on 2026-11-21: Dauntless in stbc's shape, a C++ runtime
with a thin Python interface, "as little Python as possible", across all of
`engine/`. A five-part map (scratchpad `c-runtime/group{1..5}-report.md`)
found ~38k lines of Python logic to port and ~9k to delete. Mark's order:
"clean up and fix that issue in a branch first, then move onto the native
object as a second phase".

Phase 1 removes Python that is dead, a test-only reference living in
`engine/`, or an audit arm, and fixes the per-frame O(n²) in the target menu.
It changes no stock-game behaviour. Phase 2 (native objects) deletes the
`native_combat.py` bridge layer and is not this branch.

Every item was verified against the code (inventory: scratchpad
`cleanup/inventory.md`, read-only recon at `7937294f9`); nine map claims did
not hold and are recorded in §5.

## 2. Scope

| # | Item | Lines (engine/) | Action |
|---|---|---|---|
| D1 | `engine/appc/collision_avoidance.py` (old Python port of SDK AvoidObstacles; production calls only `invalidate_obstacle_snapshot`, a cache nobody reads) + the call `engine/core/loop.py:43-47` | 853 | delete; its tests go (§3) |
| D2 | `torpedo_scan.PythonTorpedoScan` (`get_scan()` always builds the native scan) | 88 | delete; drop the `python` backend param of `test_torpedo_scan_conformance.py` |
| D3 | Sensor-query audit arms under `DAUNTLESS_NATIVE_AUDIT=1` (`sensor_detection._audit_can_detect`, `_same`, `_audited`, `_FELL_BACK`, the `audit_enabled()` branches; `sensor_occlusion._audit_blocked` + branch) | ~95 | delete; the switch stays (it still gates the mirror audit, phase 2) |
| M1 | `engine/core/handover_smoother.py` (Python twin of `interp_handover_*`) | 87 | move to `tests/helpers/` |
| M2 | `transform_buffer.TransformBuffer`, `interpolate.lerp_point`, `interpolate.lerp_transform` (`advance_ticks`, `nlerp_rotation` stay: production) | 64 | move to `tests/helpers/` |
| M3 | `engine/appc/beam_blockers.py` (the K2 blocker's Python reference; no engine importer) | 167 | move to `tests/helpers/` (the bit-exact differential keeps working) |
| M4 | `collisions.iter_collidables` (only caller D1) | 18 | move to `tests/helpers/` |
| F1 | `STTargetMenu` child walk: `_rows()` rebuilt and `rows.index` per `GetNextChild`/`GetPrevChild`; `contact_for` a linear scan | — | memoise (§4) |
| C1 | Sensor queries answer a row-less observer or target (torpedoes) in Python, uncounted; CLAUDE.md's "Native combat mirror" row says no row-less Python remains | — | count it, report it in the frame profiler, correct the row |

Total: ~1,036 lines deleted, ~336 moved out of `engine/`.

## 3. Rulings (our design)

- **R1 A test-only reference moves, it is not deleted, when a differential
  test compares against it and no recorded vector pins the same behaviour**
  (M1-M4: none has one). It lands in `tests/helpers/` frozen, with a header
  saying so; native comments pointing at it are updated. Cost if wrong: a
  frozen copy to delete later.
- **R2 Tests of deleted code are deleted with it.** D1's three files
  (`tests/integration/test_collision_avoidance.py`,
  `tests/unit/test_avoidance_convergence_gate.py`,
  `tests/unit/test_avoidance_no_pieces_shortcircuit.py`) and the avoidance
  cases elsewhere (inventory row 1) go; the production avoidance (SDK body +
  native scan) stays pinned by `test_avoid_cadence_still_clears.py` and
  `test_native_ai_ab.py`. `native_ai_ab._rng_tail` drops the
  `collision_avoidance` element: it is compared within one run, not a
  recorded vector. Cost if wrong: none to behaviour.
- **R3 Out of phase 1** (each needs new C or is not like-for-like):
  weapon `UpdateCharge` bodies (need a native single-weapon K0 step),
  `ShipClass` turn math (needs a steer binding), the condition-setter
  fallbacks (their `class` reason is a live path), the collisions Python
  pair loop + ASK + whole-frame fallback (Mark's ruling 23 of Stage 11+12
  keeps them; converting to refusals is a behaviour change), `frames.py`
  (`frame_of` feeds the native rows), the force-python render bodies (also
  production for gated ships). Phase 2 or the owning system's stage.
- **R4 C1 adds a counter, not a port.** The row-less sensor path is live
  (torpedoes are row-less by design); phase 2 decides its port. The counter
  makes "0 / not 0" measurable.
- **R5 Generated tier lists are regenerated, never hand-edited.**
  `tests/gate_tiers/deep_pytest.txt` names deleted tests; it is regenerated
  from this branch's full-gate artefacts at the end.

## 4. F1: the target-menu memo (our design)

`STTargetMenu` keeps one memo `(contacts_obj, row_gen, rows, index_of,
contact_of)`:

- `contacts_obj` is the `_contacts` object, compared with `is` (a direct
  assignment, as `test_ship_display_panel.py` does, invalidates);
- `row_gen` is a counter bumped wherever `_row_cache` changes
  (`RebuildShipMenu` when it inserts, `ClearTargetList`, `forget_ship`);
- `index_of = {id(row): first index}` (first match, as `list.index`);
  `contact_of = {ship: first record}` (first match, as `contact_for`'s loop).

`GetNextChild` / `GetPrevChild` use `index_of` (a miss returns None, as the
`ValueError` branch does); `contact_for` uses `contact_of`; `_rows()` returns
the memo list to internal readers, and the `_children` property returns a
COPY (`STMenu.AddChild` / `InsertChildAfter` / `RemoveChild` / `KillChildren`
mutate it in place: today a throwaway list, so still a no-op). The SDK
surface (`GetFirstChild`, `GetNextChild`, `GetPrevChild`, `GetNumChildren`,
`GetObjectEntry`, `CycleTarget`'s use) answers exactly as before. The panels
(`sensors_panel.py:142`, `target_list_view.py:260-296`) and
`sensor_contacts._listed` need no change. `set_contact_distances` replaces
`_contacts` each frame, so the memo rebuilds once a frame: O(n) a frame
instead of O(n²) per poll.

New tests: a stale row's `GetNextChild` returns None after `forget_ship`; a
row added by `RebuildShipMenu` appears without a new push; `AddChild` on the
target menu leaves the projection unchanged; a duplicated ship keeps the
first-match answers; the walk is linear (call count of the row builder per
full `GetNextChild` walk is 1).

## 5. Rejected candidates (verified live; inventory §2)

`projectiles.incoming_ids` / `is_incoming` (SDK `AIScriptAssist_*`),
`anim_sample.py` (bridge camera cutscenes), `combat._apply_hit` (debris and
torpedo damage, row-less by design), the sensor `_py_*` bodies (row-less
objects, C1), `ai._AIScriptInstance` (mod AI scripts), the force-python
render bodies (gated ships), `transform_buffer.advance_ticks` and
`interpolate.nlerp_rotation`, `frames.frame_of`.

## 6. Verification

Focused tests per task plus the cheap tree guards (`tests/docs`,
`test_path_indirection.py`, `test_install_write_guard.py`,
`test_gate_tiers.py` — the last fails until R5's regeneration, accepted
between tasks). At the end, with Mark's consent: golden A/B identical, the
launch tier, the full gate (then R5), the merge gate once, Mark's live check
(the radar and target list at 128 ships; Tab/CycleTarget), merge into
`release/0.4`. Perf: one Release capture pair base/tip at 128 ships
(`STTargetMenu._rows` listcomp gone from the top rows).

## 7. Docs

CLAUDE.md "Beam blocking" row (the oracle's new path) and "Native combat
mirror" row (C1). `docs/reference/engine/`: `perf-cadences-and-latency.md`,
`frame-profiler.md` (+ the C1 line), `avoidance-duplication.md` (mark
historical), `native-combat/{collisions-map,rng-map,native-infra-patterns,
k2-beams-map,event-inventory,posed-parts-map}.md`,
`native-motion/{golden-fights-for-motion,motion-state-audit,
radius-scale-audit}.md`, `npc-ai-contract-review-2026-09-19.md`,
`aieditor-ai-surface-and-gaps.md`; engine docstrings and native comments
listed in inventory §4.
