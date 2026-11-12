# Native App Layer Stage 1: Collisions in C++ — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the per-frame collision walk (`engine/appc/collisions.py:tick_collisions`) into C++. The walk stops at each contact so Python can post the events and apply the damage. The C++ result is bit-exact with today's Python loop.

**Architecture:** A new C++ collision store owns three things: each object's knockback overlay, its "collisions on" flag and its disabled-peer ids. It also holds the hull piece spheres, pushed once from Python, and rows for debris chunks. A resumable C++ session takes a roster from Python. It reads poses from the transform store and everything else from the combat mirror, then walks every pair in `(i, k)` order. At each impact, grind or ask it returns a record. Python runs that record's side effects, then resumes the session. Today's Python loop becomes a frozen oracle in `tests/helpers/`, and a differential test pins the two together.

**Tech Stack:** C++20 (`native/src/combat`, `-ffp-contract=off`), pybind11 bindings in `native/src/host/host_bindings.cc`, Python 3.11, pytest.

**Spec:** `docs/superpowers/specs/2026-11-12-native-app-stage1-collisions-design.md`. The programme rules are in `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` §3.

## Global Constraints

- Work in worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-app-stage1-collisions`. Never touch main.
- Build in the worktree: `cmake --build build -j --target dauntless _dauntless_host`. Never run cmake from `native/`. Never change `CMAKE_BUILD_TYPE`.
- ⛔ No gate scripts and no whole-suite runs. Run only the focused test files each task names, plus `tests/docs`, `tests/unit/test_path_indirection.py` and `tests/unit/test_install_write_guard.py`. An empty pytest file list runs the WHOLE suite, so always name files.
- ⛔ Banned git commands: `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage with explicit paths. Write the commit message to a file and use `git commit -F`. End it with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- ⛔ Never launch `./build/dauntless`, headless included. Pytest is fine.
- Every new C++ source goes in `DAUNTLESS_COMBAT_SOURCES` (`native/src/combat/CMakeLists.txt`), which carries the bit-exact compile flags. Copy the `#pragma clang fp contract(off)` line from the top of an existing source such as `tractor_force.cc`. Python's float operations must be reproduced in the same order: use `py_math.h` (`py_pow`, `py_min`, `py_max`) wherever the Python uses `**`, `min` or `max`.
- Never type a tuning constant twice. Python pushes `COLLISION_RESTITUTION`, `COLLISION_DAMAGE_COEFF`, `COLLISION_DECAY_TAU`, `COLLISION_FALLBACK_MASS`, `COLLISION_GRIND_COEFF`, `kGrindMinDamageRate`, `COLLISION_RADIUS_SCALE`, `SCUFF_RADIUS_MIN_GU`, `SCUFF_RADIUS_MAX_GU`, `SHIELD_ELLIPSOID_AXIS_SCALE` and `hit_feedback.SHIELD_SPLASH_REACH_PER_RADIUS` to C++ at every `begin`.
- Rotation convention: column-vector, `v_world = R · v_body`. Copy the exact operand order of `TGPoint3.MultMatrixLeft` (`engine/appc/math.py`).
- Units are GU throughout. Never name anything `*_m`.

## Review Focus

1. **A handler that changes collision state mid-frame.** For example, E1M1's `EnableCollisionsWith(pPlayer, 0)`, or `SetCollisionsOn(0)` inside a collision event handler. Later pairs in the same frame must see the change, exactly as the Python loop does. Pinned by Task 5 `test_handler_disables_collisions_mid_frame`.
2. **An object destroyed by a collision's own damage.** Its later pairs this frame still resolve, as today: the body snapshot keeps it. Pinned by Task 5 `test_lethal_impact_keeps_later_pairs`.
3. **Rocks against shields.** Three cases: bubble hit, bubble miss, and a rock already inside the bubble. A wrong branch either bounces a rock off nothing or lets it hit the hull through raised shields. Pinned by Task 4's geometry differential and Task 5 `test_rock_vs_shielded_ship_scenes`.
4. **Rigged hull pieces.** Pieces on an articulated part (Bird of Prey wings) are moved by the part's live pose, and skipped once severed. Pinned by Task 3 `test_piece_slots_follow_pose_names` and Task 4 `test_piece_overlap_posed_and_detached`.
5. **A collision state from the last mission leaking.** An overlay or flag must not survive a mission swap. Pinned by Task 1 `test_reset_mission_state_clears_collision_store`.

---

### Task 1: Collision-owned state moves to C++ (overlay, on flag, disabled ids)

**Files:**
- Create: `native/src/combat/include/dauntless/combat/collision_store.h`, `native/src/combat/src/collision_store.cc`
- Create: `engine/appc/collision_state.py`
- Modify: `native/src/combat/CMakeLists.txt` (source list), `native/src/host/host_bindings.cc` (bindings), `engine/appc/native_combat.py` (`_REQUIRED_BINDINGS`; forget an Object's collision state when its row is unregistered)
- Modify: `engine/appc/objects.py:1170-1205` (`SetCollisionsOn`, `CanCollide`, `EnableCollisionsWith`), `engine/appc/collisions.py` (`_overlay_vec`, `_ensure_overlay` callers, `_collisions_enabled`, `_collision_disabled_ids`, `_apply_overlay_all`, the impulse writes in `_respond_pair`), `engine/appc/collision_avoidance.py:195,508-515,836-861`, `engine/appc/debris_chunk.py` (its `_collision_disabled_ids` writes; a chunk key at construction, released in `_destroy` / `clear`), `engine/host_loop.py:reset_mission_state`
- Test: `tests/unit/test_collision_state.py` (new). Rewrite the six test files that reach into `__dict__["_collision_velocity"]` or the other two attributes (`grep -rln "_collision_velocity\|_collisions_on\|_collision_disabled_ids" tests`) so they use the accessors.

**Interfaces:**
- Produces (C++, `dauntless::combat`):
  - `struct CollisionState { bool overlay_set = false; Vec3 overlay{0,0,0}; bool on = true; std::vector<int64_t> disabled; /* sorted, unique */ };`
  - `class CollisionStore`, with:
    - `CollisionState& state(int kind, int64_t key)`
    - `const CollisionState* find(int kind, int64_t key) const`
    - `void forget(int kind, int64_t key)`
    - `int64_t add_chunk()`
    - `void clear()`
  - `CollisionStore& collision_store();`
  - Kinds: `kCollObject = 0` (key = the mirror Object handle) and `kCollChunk = 1` (key from `add_chunk`).
- Produces (bindings): `combat_coll_get(kind, key) -> (overlay_set, ox, oy, oz, on, tuple disabled)`, `combat_coll_set_overlay(kind, key, overlay_set, x, y, z)`, `combat_coll_add_overlay(kind, key, dx, dy, dz)` (creates a zero overlay first if none, then `x = x + dx`), `combat_coll_set_on(kind, key, on)`, `combat_coll_set_disabled(kind, key, ids)`, `combat_coll_chunk_add() -> int`, `combat_coll_forget(kind, key)`, `combat_coll_clear()`.
- Produces (Python, `engine/appc/collision_state.py`): `key_of(obj) -> tuple[int, int] | None`, `overlay(obj) -> TGPoint3 | None` (a fresh copy, or None if never collided), `set_overlay(obj, p: TGPoint3 | None)`, `add_overlay(obj, dx, dy, dz)`, `collisions_on(obj) -> bool`, `set_collisions_on(obj, on)`, `disabled_ids(obj) -> frozenset`, `set_disabled_ids(obj, ids)`, `set_collision_with(obj, peer_id, enabled)`, `register_chunk(chunk) -> None` (stores `chunk._ckey`), `release_chunk(chunk)`, `clear()`. An object with no key (a duck-typed test double) keeps these three values in its own `__dict__` under today's names. This is our design: the Python test doubles need it.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_collision_state.py`:
  - `test_overlay_absent_until_added`: a fresh `ShipClass`. `overlay(s) is None`; after `add_overlay(s, 1.0, 0.0, -2.0)`, `overlay(s)` equals `(1.0, 0.0, -2.0)` and `"_collision_velocity" not in s.__dict__`.
  - `test_add_overlay_is_x_plus_dx`: after `set_overlay(s, TGPoint3(0.1, 0.2, 0.3))` and `add_overlay(s, -(0.7 * 0.3), 0.0, 0.0)`, `overlay(s).x == 0.1 + -(0.7 * 0.3)` bitwise (`math.copysign` / `==` on floats).
  - `test_set_collisions_on_forwards`: `s.SetCollisionsOn(0)`. Then `collisions_on(s) is False`, `s.CanCollide() == 0`, and `"_collisions_on" not in s.__dict__`.
  - `test_enable_collisions_with_is_symmetric_by_reader`: `a.EnableCollisionsWith(b, 0)`, then `b.GetObjID() in disabled_ids(a)`; `a.EnableCollisionsWith(b, 1)` removes it.
  - `test_chunk_keys`: a `DebrisChunk` built through `debris_chunk.spawn`'s test path has `_ckey`. Its `disabled_ids` holds the origin ship's id (`debris_chunk.py:168`), and `release_chunk` forgets it.
  - `test_reset_mission_state_clears_collision_store`: set an overlay and `SetCollisionsOn(0)` on a ship, then call `host_loop.reset_mission_state()`. Afterwards `combat_coll_get` for that key returns `(False, 0.0, 0.0, 0.0, True, ())`.
  - `test_unregistered_row_forgets_state`: an overlay on a ship whose row is unregistered (drop the ship, `gc.collect()`) leaves no state under the old handle.
- [ ] **Step 2: Run them to make sure they fail.** Run `uv run pytest tests/unit/test_collision_state.py -q`. Expected: ImportError for `engine.appc.collision_state`.
- [ ] **Step 3: Implement the C++ store and bindings, then the Python accessors.** Then switch every listed reader and writer to the accessors. The `_respond_pair` impulse becomes `add_overlay(a.obj, -(j * a.inv_mass * nx), ...)` for A and `add_overlay(b.obj, j * b.inv_mass * nx, ...)` for B. `_apply_overlay_all` reads with `overlay()` and writes the decayed vector with `set_overlay`. In `_collisions_enabled`, the SDK flag's default stays True.
- [ ] **Step 4: Build and run.** Run `cmake --build build -j --target dauntless _dauntless_host`, then `uv run pytest tests/unit/test_collision_state.py <the six rewritten files> tests/unit/test_collisions.py tests/unit/test_collision_sustained_contact.py tests/unit/test_collision_event.py -q`. Expected: all pass.
- [ ] **Step 5: Commit** the files above: `feat(collisions): overlay, collisions-on flag and disabled ids owned by C++`.

### Task 2: Mirror inputs the step needs (warp state, set frames)

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/mirror.h` (an `ObjectRow` field `_warp_engine_subsystem` and a `SubsystemRow` field `_warp_state`, beside `_impulse_engine_subsystem`), `native/src/combat/src/mirror.cc` (field table entries), `engine/appc/subsystems.py` (`WarpEngineSubsystem._warp_state` becomes a `native_combat.NativeField(int)`), and the ship's warp-engine reference: follow how `_impulse_engine_subsystem` is declared and pushed (`grep -n _impulse_engine_subsystem engine/appc/*.py`).
- Create: `native/src/combat/include/dauntless/combat/collision_frames.h`, `src/collision_frames.cc`.
- Test: `tests/unit/test_native_collision_inputs.py` (new).

**Interfaces:**
- Produces (C++):
  - `bool coll_is_warping(const Mirror& m, int64_t object)`: the C++ twin of `warp_state.is_ship_warping`. False when the object is not a ShipClass row, has no warp engine, or its `_warp_state` is `WES_NOT_WARPING` (0).
  - `struct SetFrame { int64_t system = -1; Vec3 anchor{0,0,0}; };`
  - `std::optional<Vec3> coll_offset_between(int64_t set_a, int64_t set_b, const std::unordered_map<int64_t, SetFrame>& frames)`: the twin of `frames.offset_between`. Returns zero for the same set handle (≥ 0). Returns `nullopt` for -1, or when either set has no mapped frame, or when the systems differ. Otherwise returns `anchor_b - anchor_a`, component-wise.
- Produces (Python): `native_collisions.set_frames(sets) -> dict[int, tuple[int, float, float, float]]` in `engine/appc/native_collisions.py` (created here, extended in Task 5). It maps each set's mirror handle to `(system id, ax, ay, az)` for mapped sets only. The system id is the index of `frame.key` in a per-call key list. Both come from `frames.frame_of(pSet)`, so the anchor is exactly the one `offset_between` uses.
- Produces (bindings): `combat_test_coll_is_warping(handle) -> bool`, `combat_test_coll_offset(set_a, set_b, frames) -> tuple | None`.

- [ ] **Step 1: Write the failing tests.**
  - `test_is_warping_matches_python`: for a ship with a warp engine, step `_warp_state` through every `WES_*` value. `combat_test_coll_is_warping(h)` must equal `warp_state.is_ship_warping(ship)` each time. The same holds for a ship with no warp engine, and for a Planet.
  - `test_offset_matches_frames`: build two regions of one mapped system, one unmapped set and a second system with `engine.systems` test helpers (see `tests/unit/test_system_frames*.py` for fixtures). For every ordered pair, `combat_test_coll_offset(ha, hb, set_frames(all_sets))` must equal `frames.offset_between(a, b)`, bitwise (`None` ↔ `None`).
- [ ] **Step 2: Run them to make sure they fail.** `uv run pytest tests/unit/test_native_collision_inputs.py -q`. Expected: AttributeError naming the binding.
- [ ] **Step 3: Implement the fields, the two functions and the bindings.**
- [ ] **Step 4: Build and run.** Run the new test file and `tests/unit/test_warp*.py` (the specific files that exist). Expected: pass.
- [ ] **Step 5: Commit**: `feat(collisions): mirror warp state and set frames for the native step`.

### Task 3: Hull piece spheres pushed to C++

**Files:**
- Modify: `native/src/combat/include/dauntless/combat/collision_store.h` / `.cc` (pieces per Object handle), `native/src/host/host_bindings.cc`, `engine/appc/hull_bounds.py` (`cache_hull_bound_spheres` pushes; clearing the cache clears the push), `engine/appc/native_combat.py` (`_push_pose_table`: when a ship's pose names change, re-push its pieces' slots).
- Test: `tests/unit/test_native_collision_pieces.py` (new).

**Interfaces:**
- Produces (C++): `struct HullPiece { Vec3 centre; double radius; int64_t part_slot; };`. `centre` is body frame, GU at scale 1. `part_slot` is an index into the ship's mirror pose table, or -1 for an untagged piece. The store gains `void set_pieces(int64_t handle, std::vector<HullPiece>)` and `const std::vector<HullPiece>* pieces(int64_t handle) const`; it returns nullptr when there are none (that is `has_hull_bounds` false).
- Produces (binding): `combat_coll_set_pieces(handle, [(cx, cy, cz, r, slot), ...])`.
- Produces (Python): `hull_bounds.push_native_pieces(ship) -> None`. Each slot is `native_combat._pose_names(ship).index(part)` for a tagged piece whose name is in that tuple, else -1.
- Consumes: `native_combat._pose_names`, and the mirror's `part_poses` (`PartPose.identity`, `.detached`) through `apply_part_pose` (`part_pose.h`).

- [ ] **Step 1: Write the failing tests.**
  - `test_pieces_pushed_at_cache`: `cache_hull_bound_spheres(ship, [(100.0, 0.0, 0.0, 50.0)])` makes the native pieces for the ship's handle equal the cached `(centre, r)` pairs, in GU at scale 1, with slot -1. Read them through a test binding `combat_test_coll_pieces(handle)`.
  - `test_piece_slots_follow_pose_names`: on a rigged ship fixture (see `tests/unit/test_hull_bounds_parts.py`), each tagged piece's slot equals its name's index in `_pose_names(ship)`. After the pose names change (`_push_pose_table` with new names), the slots are re-pushed.
- [ ] **Step 2: Run them to make sure they fail.** Expected: AttributeError for the binding.
- [ ] **Step 3: Implement it.**
- [ ] **Step 4: Run** the new file, `tests/unit/test_hull_bounds_parts.py` and `tests/unit/test_hull_bounds*.py` (the files that exist). Expected: pass.
- [ ] **Step 5: Commit**: `feat(collisions): hull piece spheres mirrored to C++`.

### Task 4: Native contact geometry, bit-exact with the Python helpers

**Files:**
- Create: `native/src/combat/include/dauntless/combat/collision_geometry.h`, `native/src/combat/src/collision_geometry.cc`.
- Modify: `native/src/combat/CMakeLists.txt`, `native/src/host/host_bindings.cc` (test bindings).
- Test: `tests/unit/test_native_collision_geometry.py` (new).

**Interfaces:**
- Produces (C++): the twins below. Each takes the snapshot bodies plus the mirror, the store and the transform store, and each follows its Python twin line by line, including where it reads live state.
  - `struct CollBody { int kind; int64_t key; Vec3 center; double radius, inv_mass; bool movable; Vec3 velocity, angular; double shrink; double contact() const { return radius * shrink; } };`
  - `CollBody coll_snapshot(...)`: the twin of `_resolve_body`.
  - `double coll_world_radius(...)`: the twin of `world_radius`.
  - `PieceOverlap coll_deepest_piece_overlap(...)`: the twin of `_deepest_piece_overlap`. It returns one of none, miss, or a hit `(ca, ra, cb, rb)`, and reads the other body's location LIVE from the store as the Python does.
  - `BubbleResult coll_bubble_contact(...)`: the twin of `_bubble_contact`. It returns one of use-hull, miss, or a hit `(point, normal, pen)`.
  - `Vec3 coll_closest_on_ellipsoid(Vec3 e, Vec3 y)`: the twin of `_closest_on_ellipsoid`. It runs 64 bisection steps; `sum(...)` starts from 0 and adds left to right; `** 2` is `py_pow(x, 2.0)`.
  - `std::optional<HullContact> coll_hull_contact(...)`: the twin of `_hull_contact`.
  - `ShieldContact coll_shield_contact(...)`: the twin of `_shield_contact`.
  - `double coll_scuff_radius(double r_small, double pen)`.
- A helper that hits something it cannot decide throws `std::invalid_argument`, as `beam_geometry::shields_block`'s `fall_back` does. Examples: a target with no real `GetShields`, or a stale part slot. The step (Task 5) turns that throw into an ASK.
- Produces (bindings): `combat_test_coll_*` for each twin, taking roster keys and returning plain tuples.

- [ ] **Step 1: Write the failing differential tests.** In each test, build real objects with the existing fixtures from `tests/unit/test_collisions.py` and `tests/unit/test_rock_shield_collision.py`. Then compare the native binding with the Python function, bitwise, over seeded random positions, velocities, spins and scales (`random.Random(1234)`, 500 cases each):
  - `test_snapshot_matches_resolve_body`: covers ship, immobile ship, planet and chunk, with and without overlay and spin.
  - `test_closest_on_ellipsoid_matches`.
  - `test_piece_overlap_matches`.
  - `test_piece_overlap_posed_and_detached`: a rigged ship with a part posed off identity, then the part detached.
  - `test_bubble_contact_matches_all_branches`: asserts that each of hit, miss and use-hull occurs at least once.
  - `test_hull_contact_matches`: includes concentric and NaN centres.
- [ ] **Step 2: Run them to make sure they fail** (missing bindings).
- [ ] **Step 3: Implement the twins.**
- [ ] **Step 4: Build, then run** the new file. Expected: 0 mismatches. A mismatch means the operand order differs from the Python, so find it; never loosen a comparison.
- [ ] **Step 5: Commit**: `feat(collisions): native contact geometry, bit-exact with collisions.py`.

### Task 5: The native step, its Python driver and the frozen oracle

**Files:**
- Create: `native/src/combat/include/dauntless/combat/collision_step.h`, `native/src/combat/src/collision_step.cc`.
- Create: `tests/helpers/collision_oracle.py`. It is a verbatim copy of today's `tick_collisions`, `resolve_collisions`, `_apply_overlay_all`, `_candidate_pairs` and `iter_collidables`, importing the per-pair helpers from `engine.appc.collisions`. Its module docstring says it is frozen and that a change to the native step changes it in the same commit.
- Create: `tests/helpers/collision_diff.py`. It builds a scene twice from the same seed and runs N frames of `tick_collisions` once with the oracle and once with the native path. It records per frame: every roster object's store position, its `collision_state.overlay`, and the sequence of `AddEvent` calls (type, source id, destination id, points, force) and `apply_hit` calls (all arguments), with `combat.apply_hit` and `App.g_kEventManager.AddEvent` wrapped. It returns the first difference, or None.
- Modify: `engine/appc/native_collisions.py` (driver), `engine/appc/collisions.py` (`tick_collisions` dispatches on `native_collisions.enabled()`), `engine/appc/debris_chunk.py` (`tick` pushes each live chunk with `combat_coll_chunk_push`), `native/src/host/host_bindings.cc`, `engine/appc/native_combat.py` (`_REQUIRED_BINDINGS`).
- Test: `tests/integration/test_native_collisions_differential.py` (new).

**Interfaces:**
- Consumes: Tasks 1-4 (`collision_store()`, `coll_is_warping`, `coll_offset_between`, pieces, every `coll_*` geometry twin).
- Produces (C++): a resumable session.
  - `void coll_begin(std::vector<RosterEntry> roster, std::unordered_map<int64_t, SetFrame> frames, CollConstants k, double dt, bool resolve_pairs, bool npc_shields_off, int64_t player)`, where `struct RosterEntry { int kind; int64_t key; int64_t set; };`. It applies and decays every overlay first (the twin of `_apply_overlay_all`, every roster entry), then snapshots the bodies of the entries whose `_collisions_enabled` twin holds (`on` && !`coll_is_warping`).
  - `std::optional<CollRecord> coll_next()` walks pairs `(i, k)`, `i < k`, in index order over the snapshot. Per pair:
    - frame offset (`nullopt` → skip);
    - the disabled-id check, read live;
    - shield contact, then hull contact;
    - the impulse into the overlays, then de-penetration written to the store or chunk row;
    - it returns an IMPACT record. A grind whose damage passes `kGrindMinDamageRate` returns a GRIND record. A throw from a geometry twin returns an ASK record carrying both snapshot bodies and `b_offset`, with nothing applied for that pair. `nullopt` means the walk is done.
  - `std::vector<ChunkPose> coll_take_chunk_poses()`.
- Record fields (`CollRecord`):
  - `kind` (`IMPACT` = 1, `GRIND` = 2, `ASK` = 3), `i`, `k`;
  - `contact`, `normal`, `pen`, `r_small`, `boundary_a`, `boundary_b`, `reach`, `j`, `v_rel`, `damage`, `scuff_r`, `flash_r`;
  - `tan_a` / `tan_b` (optional);
  - `shielded_a`, `shielded_b`, `shield_pt_a` / `shield_pt_b` (optional);
  - `b_offset`;
  - for ASK, `body_a` / `body_b`.

  Every value is computed as `_respond_pair` / `_grind_contact` compute it.
- Produces (bindings): `combat_coll_begin(kinds, keys, sets, frames, constants_dict, dt, resolve_pairs, npc_shields_off, player)`, `combat_coll_next() -> dict | None`, `combat_coll_take_chunk_poses() -> list[(key, x, y, z)]`, `combat_coll_chunk_push(key, loc3, rot9, vel3, ang3_or_None, mass, radius, scale, obj_id, set_handle)`.
- Produces (Python, `native_collisions.py`):
  - `enabled() -> bool`: `os.environ.get("DAUNTLESS_NATIVE_COLLISIONS") != "0"`.
  - `tick(dt, ship_instances) -> list`: the same return value as today's `tick_collisions`, i.e. `(a.obj, b.obj, contact, v_rel)` per impact. It builds the roster from `collisions.iter_collidables()` (unchanged; it holds the objects alive for the step). It calls `begin` with `resolve_pairs = not disable_collisions_active()`, then loops on `next`. Before each record's side effects, and once at the end, it applies `take_chunk_poses()` to `chunk._loc`. Per record:
    - IMPACT: `_emit_planet_collision`, then `_emit_cloaked_collision` and `_emit_object_collision`, both skipped if either party is a `DebrisChunk`; then `_trace_own_hull` + `apply_hit` for A, then for B. The arguments are exactly `_respond_pair`'s, with B's points shifted by `-b_offset` through `frames.shifted`.
    - GRIND: trace + `apply_hit` per movable side, exactly as `_grind_contact` does.
    - ASK: build two `collisions._Body` from the record and call `collisions._respond_pair(a, b, ship_instances, dt, b_offset=...)`. Count it, and log once per reason via `dev_mode.log_swallowed`-style one-time logging.

- [ ] **Step 1: Write the failing differential tests**, each asserting `collision_diff.run(scene, frames=N) is None`:
  - `test_head_on_ram` (60 frames);
  - `test_glancing_ram_with_spin`;
  - `test_resting_grind` (120 frames);
  - `test_rock_vs_shielded_ship_scenes`: hit, miss, rock already inside the bubble, shields down;
  - `test_starbase_bay_concavity`: a ship inside the FedStarbase bay with pieces cached; no contact;
  - `test_e1m2_scaled_asteroids`: E1M2's `SetScale(3)` rocks against a planet and a station; reuse `tests/integration/test_e1m2_target_zoom_fit.py`'s setup;
  - `test_cross_region_pair`;
  - `test_debris_chunk_strike`;
  - `test_immobile_ship`;
  - `test_handler_disables_collisions_mid_frame`: an `ET_OBJECT_COLLISION` handler calls `EnableCollisionsWith` on a third ship that overlaps in the same frame;
  - `test_lethal_impact_keeps_later_pairs`;
  - `test_nan_position`;
  - `test_dev_disable_collisions_still_decays`;
  - `test_combat_stress_64` (`engine.dev_missions.combat_stress` headless through the mission harness, 300 frames).
- [ ] **Step 2: Run them to make sure they fail.** `uv run pytest tests/integration/test_native_collisions_differential.py -q`. Expected: AttributeError for `combat_coll_begin`.
- [ ] **Step 3: Implement the step, the bindings and the driver.**
- [ ] **Step 4: Build and run** the new file. Then run every existing collision test file (`ls tests/unit | grep -i collision` plus `tests/unit/test_planet_collision_event.py`, `tests/unit/test_rock_shield_collision.py`) twice: once as is, once with `DAUNTLESS_NATIVE_COLLISIONS=0`. Expected: all pass both ways.
- [ ] **Step 5: Commit**: `feat(collisions): native collision step with stops; Python loop frozen as the oracle`.

### Task 6: Docs, register row and the CLAUDE.md row

**Files:**
- Modify: `CLAUDE.md`. Add one "Native collisions" row to the reference table. It covers: `engine/appc/native_collisions.py`, `collision_state.py`, `native/src/combat/src/collision_*.cc`; the oracle and differential; `DAUNTLESS_NATIVE_COLLISIONS`; ⚠️ a change to the native step changes `tests/helpers/collision_oracle.py` in the same commit; the overlay, `_collisions_on` and `_collision_disabled_ids` are C++-owned (read through `collision_state`).
- Modify: the spec's §6, to record any call the implementation had to change.
- Test: `tests/docs`.

- [ ] **Step 1:** Write the row (one table row, in the style of its neighbours).
- [ ] **Step 2:** Run `uv run pytest tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py -q`. Expected: pass.
- [ ] **Step 3: Commit**: `docs: native collisions row`.

### Task 7 (NOT run by subagents; needs Mark): measure and live check

- [ ] Ask Mark before launching anything. Then capture the SIG-230 scene (Release, `DAUNTLESS_MISSION=engine.dev_missions.combat_stress`, 128 ships, exterior) with the native step on and with `DAUNTLESS_NATIVE_COLLISIONS=0`. Record captures and a signal in `docs/reference/engine/perf-register.md`; the row of interest is `sim.collisions` per frame.
- [ ] Mark's live check, from the spec §5.
- [ ] After the live check, close the stage: delete the Python loop from `collisions.py` (keep the per-pair helpers: ASK uses them) and the switch. Merge `ws/native-app-stage1-collisions` into `project/native-app-layer`.
