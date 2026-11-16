# Native App layer Stage 4c (rosters): native rosters for the per-tick and per-frame Python set walks

**Status:** design, 2026-11-15. Programme item 4 (Stage 4 = 4a-4d). Main line: branch `ws/native-app-stage4c-rosters` in `.claude/worktrees/native-app-stage0`, from the 4b tip. The 4c fixes (version tags, ship retention, the order failure) are a parallel stream (`ws/native-app-stage4c-fixes`), rebased in before the post-4d gate. Recon: `.superpowers/sdd/2026-11-15-native-app-stage4c-rosters/recon/report.md` (copied from the 4c recon; hb line numbers predate 4b Task 7 — re-check). Like-for-like: no approval round; Mark: run through 4d without waiting.

## 1. Why
Every tick and frame our engine walks Python set membership to find ships, collidables and planets: `sim.ship_list`, `iter_collidables` (every frame), `tick_defensive_cloak`, `tick_warp_states`, the K2 planet rows (every K2 step and every frame from the beam feed), `_process_object_deletions` (every member of every set, every frame) and `_resolve_active_set`. Measured (128 ships, Release): the walks themselves are cheap (≈0.05-0.22% each); the cloak and warp bodies they drive are 0.74% and 0.65% (recon "Bottom line"). The programme goal is threading: each of these walks is a GIL-held Python pass that no SDK script asked for. 4c replaces each with a native roster from the SetIndex (which already serves motion, drift, subsystems, tractors, publish and the AI walk), so the per-tick path stops walking Python membership.

## 2. Scope
1. **SetIndex flags and roster kinds.** `is_planet` and `is_sun` on the record (pushed at `on_added` and `on_reclassified`); kinds `Planets` (Sun in), `PlanetsNoSun`, `Collidables` (= ship or planet); a `delete_me` flag (writer `SetDeleteMe`). A binding returning a roster in one call (objects + handles), and a lazy C iterator (the `NonRockShips` model) for walks that run Python between members.
2. **`sim.ship_list`** from the `Ships` roster (exact `iter_ships` order incl. rocks and bridge members). The kernels' `k0_ship_handles` pass may take the roster's handles directly.
3. **Collisions:** `native_collisions.tick` takes kinds, keys and sets from the `Collidables` roster; the `GetRadius() > 0` filter reads the row with `GetRadius`'s exact rule (`r*s` if `s > 0` and finite, else `r`; file-local float maths, `-ffp-contract=off`); row-less refused as today; the debris-chunk tail kept in `_live` order. `iter_collidables` becomes a frozen oracle in `tests/helpers`.
4. **K2 planet rows** natively from the `Planets` roster (or the class bucket) plus mirror rows (transform store, radius/scale, hidden); a planet-iid table cached by version like ship iids. `_k2_planet_rows` becomes an oracle.
5. **Cloak and warp walks:** `tick_warp_states` walks only ships whose warp row is active (`_dewarp_drive` or `_transition_remaining` set, mirrored as a row flag) in roster order; `tick_defensive_cloak` takes the roster plus a "has a functional cloak and an AI" prefilter. Their per-ship bodies move in 4d (R5): two named main-line tasks.
6. **Host walks:** `_process_object_deletions` from the `delete_me` flag (no per-frame walk of every member); `_resolve_active_set` from `set_index.sets_holding(player)`.
7. **Docs.**

## 3. Rulings (ours, recorded)
- **R1 Order equality is the contract.** Each roster must equal the Python walk it replaces in order and multiplicity (overwrite keeps its slot, re-add goes last, an object under two names appears twice, `_sets` order, rock reclassification, `_NamedStub` excluded). Where the order reaches SDK handlers (the effect queue from `sim.ship_list`, collision events, `ET_CLOAK_*`) it is SDK-visible [ours, SDK-visible].
- **R2 Lazy rosters skip a collected ship** (the AI roster's existing ruling); a Python snapshot would have kept it alive. Recorded as the one accepted difference.
- **R3 Pre-configure:** rosters return no handle (-1) for row-less objects, collisions refuse them as today.
- **R4 Oracles:** `iter_collidables`, `_k2_planet_rows`, the per-frame deletion walk become frozen oracles under `tests/helpers`; `ship_iter.iter_ships` stays for load-time and dev paths.
- **R5 Cloak/warp bodies move in 4d, not 4c** (Mark, 2026-11-15: "make sure we don't miss them"). 4c removes the walks and the idle-ship visits. Two named 4d main-line tasks finish the job: **"native defensive cloak"** (the decision in C++, `ET_CLOAK_*` / `ET_DECLOAK_*` queued through the combat effect queue and delivered in today's order; event-order differential vs the Python body) and **"warp-state step in kernel M"** (dewarp drive and transition as a motion-kernel mode writing the pose natively; bit-exact differential vs `step_dewarp_drive`/`tick_transition`). Stage 4's exit: no per-tick Python pass over ships remains on the sim path, cloak and warp included.
- **R6 Radius maths** stays file-local under `-ffp-contract=off` (the 4b rule).

## 4. Tests
A randomised door-op differential (add, overwrite, remove, delete, reclassify, `_sets` order pushes, generator with Python mid-walk) comparing every roster kind against the Python scan it replaces; per-consumer differentials (collision oracle, K2/beam-feed blockers, effect-queue order, `ET_CLOAK_*` order, deletion order); `tests/integration/test_native_ai_ab.py` and `test_golden_fights.py` unchanged (BLOCKED if they would move). Focused files only.

## 5. Exit
No per-tick or per-frame Python walk of set membership remains on the sim path (ship list, collidables, cloak, warp states, K2 planets, deletions, active set); every replaced walk has a frozen oracle and a green differential; no golden or A/B expectation moved.

## 6. Outcome
Built on `ws/native-app-stage4c-rosters` (not merged, not live-checked). Commits per task (ledger `progress.md`): T1 `6b039ad68` (SetIndex flags `is_planet`/`is_sun`/`delete_me`, kinds, `combat_roster_objects`, shared `roster::Lazy`) + fix `ca712b7ae`; T2 `c581045a3` (ship list); T3 `a48fb17d2` (collisions); T4 `f7dfe8077` (K2 planets); T5 `89b31b585` (cloak and warp candidates); T6 `98faa5952` (deletions, active set); T7 docs.

Deviations and rulings (ours):
- `combat_roster_iter` (lazy) serves ship kinds only (ships, non_rock_ships, rocks, warp_active); other kinds raise `ValueError` (use `combat_roster_objects`). A snapshot-flag lazy walk would have admitted a left-every-set member differently from the Python scan.
- No versioned planet-iid table (§2.4): the binding reads `planet_instances.get(planet)` per call by the planet itself, exact for row-less planets, holds no scene alive; planets are few.
- Kernel handle intake (`k0_ship_handles` taking roster handles) not done: equal by audit, not construction; five bindings for one dict lookup.
- Deletions read per set: the pass removes by (set, identifier) and decides a whole set at once, so it reads each set's flagged identifiers when it reaches the set (plus an O(1) global "anything flagged?" count), not the lazy iterator and not a whole-pass snapshot. It uses `held_sets` (including LEAVING sets, as the old scan did), not the spec's `sets_holding`.
- Cloak prefilter is "cloak slot + AI", a superset of "functional cloak + AI". Warp walk admits by mirrored `dewarp_driving`/`transition_pending` row facts (unknown admitted).
- Cloak and warp BODIES are 4d tasks (R5): "native defensive cloak", "warp-state step in kernel M". The final review found two more per-tick Python passes over ships on the sim path, now named 4d main-line tasks too: "native radiation driver" (`RadiationDriver.update`, `engine/host_loop.py` ~11199) and "native nebula tracker" (`NebulaTracker.update`, ~11195).
- Set membership stays Python-owned (Mark 2026-11-16): C++-owned set membership is deferred out of Stage 4 to a future project named "No mirrors" (retire the pre-configure mode, convert the ~94 remaining NativeField-family fields to C++-owned, move set membership into C++). The SetIndex mirroring `_objects` is the intended Stage 4 end state.
- Roster kinds `Planets`, `PlanetsNoSun` and `DeleteMe` have test consumers only (final review M-1): K2 reads `ix.members(set)` with each record's `is_planet` (`combat_k2_planets`), and the deletion pass reads `flagged_identifiers`. Kept for the door-op differential in `test_set_index.py`; delete or keep at the 4d tip cleanup with the `combat_roster` rename.
- `GetRadius`'s body is read in one helper (`radius_value` in `method_getters.cc`) for both `radius_positive` and `k2_planet_world_radius` (final review M-2, done in the final fix wave). Every lazy roster entry point syncs the set manager in `roster::Lazy::begin`, as `Cursor::begin` does (M-3, same wave).
- `iter_collidables` stays as the oracle (`tests/helpers/collision_oracle.py`) and for collision_avoidance's test-only driver; `GetRadius` overrides are assumed side-effect-free. `combat_roster` stays an alias of `combat_roster_objects` until the stream merge (rename at the 4d tip).

Measurements: none in-game; no golden or A/B expectation moved (golden 21, A/B green at each task).

Follow-ups (from reviews): host_loop.py:26 hard import vs guarded import at :61 (and `warp_state.py`'s guarded import, final review M-4); interning failure leaves `s_cset`/`s_get` null (OOM only); `hidden_facts` re-imports per planet while `IsHidden` is patched; test gaps (instance-assigned `GetWorldLocation`/`GetRadius`, int-coordinate override); no gtest for `warp_pending`; global flagged count disabled by flagged objects in sets outside `_sets` (perf only); at the 4c-fixes merge, check whether `DeleteSet` calls `forget_set` on a live set (a mid-pass `DeleteSet` would diverge).
