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
