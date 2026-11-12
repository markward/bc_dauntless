# Native App layer, Stage 1: collisions in C++

Programme: `2026-11-11-native-app-layer-programme-design.md` (rules §3, the
stage list §4). Branch `ws/native-app-stage1-collisions`, off
`project/native-app-layer`; it merges back into the project branch after
Mark's live check, with no gate (§3.4).

Labels, as everywhere in this programme: **SDK-forced** (the SDK scripts need
it), **our design** (we chose it), **platform** (the machine or Python makes it so).

## 1. Why this stage, and what it should buy

`sim.collisions` costs 1.03-1.10 ms a frame at 128 ships (Release, SIG-230),
10.8% of the main thread by the sampler (SIG-231): `_candidate_pairs` 3.3,
`_deepest_piece_overlap` 1.6, the rest mostly the per-object snapshot
(`iter_collidables`, `_resolve_body`, `world_radius`, `is_rock`,
`containing_set`). Nearly all of it is spent proving that nothing touches.
None of that is SDK code: `engine/appc/collisions.py` is entirely our design.
The SDK's only part is receiving the three collision events (§4).

Expected result (inferred, not measured): the per-frame cost becomes a native
walk plus Python only for real contacts, so well under 0.2 ms a frame at 128
ships in `combat_stress`. The stage also proves the pattern later stages
reuse: a C++ stage that stops at each event, lets Python handlers run, and
resumes on live state.

## 2. What moves, what stays

| Part | Today | After Stage 1 | Label |
|---|---|---|---|
| Overlay apply + decay (`_apply_overlay_all`) | Python, per frame | C++ | our design |
| Roster (`iter_collidables`) stays Python (call 8); body snapshot (`_resolve_body`) | Python | C++, from the mirror and the transform store | our design |
| Broad phase (`_candidate_pairs`), cross-set offsets (`frames.offset_between`) | Python | C++ | our design |
| Narrow phase: hull pieces (`_deepest_piece_overlap`), shield bubble (`_bubble_contact`) | Python | C++ | our design |
| Impulse into the overlay, de-penetration, impact vs grind decision, damage amounts, scuff sizes, tangents | Python | C++ | our design |
| The three events and their order (planet, cloaked, object collision, all before damage) | Python | Python, at a stop (§4) | events SDK-forced; their order is our design, recorded in `collisions.py` |
| Hull trace onto the own mesh (`_trace_own_hull`) and `combat.apply_hit` | Python | Python, at a stop | our design; moves with the damage stage |
| Scenery contact, minor rocks, debris chunk motion | separate pumps | unchanged | out of scope |

### 2.1 State that changes owner (rule 3.1: C++ holds the only copy)

- `_collision_velocity` (the overlay). Readers today: `collisions.py`,
  `collision_avoidance.py:195`. They read it through a getter.
- `_collisions_on`: written by `DamageableObject.SetCollisionsOn` and read
  by `IsCollisionsOn` (`objects.py:1181-1186`). These are SDK-called App
  methods, so the surface is SDK-forced; they now forward to C++.
- `_collision_disabled_ids`: written by `EnableCollisionsWith`
  (`objects.py:1197`) and `debris_chunk.py`. Read by `collisions.py` and
  `collision_avoidance.py` (two sites), which switch to a getter.

### 2.2 Inputs C++ reads but does not own (today's mirror model stands)

Already native: pose (transform store), `_velocity`,
`_current_angular_velocity`, `_mass`, `_static` / `_stationary`, `_radius` /
`_scale`, `is_rock`, the shield hull box, the part poses, and
`beam_geometry::shields_block` (the C++ twin of `combat.shields_block`).

Missing; add each as a pushed field or row:
- the hull piece spheres and each piece's part tag (`hull_bounds`,
  `_hull_bound_spheres`). They are re-pushed (`sync_native_pieces`) on a
  pose-name change, on severance, on `reset_ship` and at row registration,
  and cleared with the row. Their other Python readers stay
  Python.
- the warping flag (`warp_state.is_ship_warping`, i.e. the warp engine's
  `IsWarping`). There is no mirror field for it today.
- set frames: the system key and anchor that `frames.frame_of` resolves.
  `SetRow` has an anchor but no system key.
- planets: none needed; every ObjectClass already has a mirror row (§6 call 8).
  (`native_combat._k2_planet_rows`).
- debris chunks: rows of their own. Their pose is pushed by
  `debris_chunk.tick` each frame (there are few of them). Their motion stays
  Python.
- the module constants (`COLLISION_*`, `kGrindMinDamageRate`,
  `SHIELD_ELLIPSOID_AXIS_SCALE`, the scuff band). Python pushes them, as
  `push_globals` does, so no number is typed twice.

## 3. The step

`collisions.tick_collisions(dt, ship_instances)` keeps its signature and its
place in the frame (`host_loop.py:11409`, once per render frame on
`_player_dt`). It becomes:

1. Call the native step. It applies and decays every overlay, takes the
   roster and the body snapshot, then walks the candidate pairs in the
   order Python uses today (sorted index pairs over `iter_collidables`'
   order: sets, then objects within a set, then chunks).
2. The step returns at the first pair that produces an impact or a grind
   (a **stop**), carrying a contact record. The record holds the two
   objects, the kind, the contact point, the normal, the penetration, both
   boundary points, the trace reach, the impulse magnitude, `v_rel`, the
   damage, the scuff and flash radii, the tangents, the shielded flags and
   the shield points. Every number in it is computed exactly as
   `_respond_pair` / `_grind_contact` computes it today.
3. Python performs that contact's side effects in today's order:
   - an impact gets `_emit_planet_collision`, then `_emit_cloaked_collision`
     and `_emit_object_collision` (skipped for debris), then the trace and
     `apply_hit` for A, then for B;
   - a grind gets the trace and `apply_hit` only.

   Python then resumes the step at the next pair.
4. Resume reads live state: positions, flags and the mirror. So a handler
   that calls `SetCollisionsOn`, `EnableCollisionsWith`, `SetTranslate`, or
   kills or moves a ship is seen by the later pairs exactly as the Python
   loop sees it today. What Python snapshots at the start (the roster, the
   body centres and velocities), the step snapshots at the start too. What
   Python reads live per pair (the disabled-id sets, `GetWorldLocation` in
   the narrow-phase culls), the step reads live too.
5. The dev toggle Disable Collisions keeps its meaning: the overlay still
   decays, and no pairs are resolved.

The pattern is kernel M's segments (`native_motion.py`). A raise from Python
at a stop propagates, as it does today. A raise inside the native step
follows kernel M's rule: no pair is resolved twice.

## 4. Event delivery (events SDK-forced; their order is our design, unchanged)

The SDK handlers are fixed: `MissionLib.FriendlyFireCollisionHandler`,
`E1M2.PlanetCollision` / `ObjectCollision`,
`HelmMenuHandlers.CloakedCollision` and `Effects.CollisionEffect`. Pairs,
sources, destinations, the point in the destination's own frame, and the
"events before damage" order all stay as `collisions.py` documents them.
Running these from a stop means no event moves to a different pair, frame
or position in the sequence.

## 5. Proof

- **Bit-exact differential.** Today's Python loop moves to
  `tests/helpers/collision_oracle.py` as a frozen reference, as the AI
  walker oracle did. A differential test runs seeded scenes through both
  and compares, per frame:
  - every position and overlay, bitwise;
  - the contact records in order;
  - the event sequence;
  - every `apply_hit` call's arguments.

  Scenes:
  - a head-on ram;
  - a glancing ram with spin;
  - a resting grind;
  - a rock against a shielded ship (bubble hit, bubble miss, rock already
    inside the bubble);
  - a starbase docking bay (concavity);
  - E1M2's scaled asteroids against Haven and the Facility;
  - a cross-region pair;
  - a debris chunk strike;
  - an immobile ship;
  - a handler that disables collisions mid-frame;
  - a NaN position;
  - `combat_stress` at 64 ships.

  ⚠️ A change to the native step changes the oracle in the same commit.
- **A/B switch while the stage is open:** `DAUNTLESS_NATIVE_COLLISIONS`, on
  unless `=0`. It is deleted with the Python loop when the stage closes.
  **Closed 2026-11-12:** the switch is deleted. The Python loop
  (`collisions._tick_python`) is KEPT, as the whole-frame fallback of
  call 13 (a roster entry with no mirror row or chunk key); deleting it
  would leave such an object colliding with nothing. The counts reset per
  mission. Perf: SIG-233.
- **Tests.** 52 test files touch collisions; 6 reach into
  `__dict__["_collision_velocity"]`. They are rewritten to the getters in
  this branch (§5.3 of the programme).
- **Measure.** The SIG-230 scene (Release, `combat_stress` 128, exterior),
  `sim.collisions` per frame, before against after, recorded as a signal. A
  contact-heavy scene too: a Vesuvi rock field or E1M2's belt.
- **Mark's live check** (passed 2026-11-12: every item below checked, no visible difference):
  - E1M2: an asteroid hits Haven (the mission-lost beat) and the Facility;
  - ramming a friendly ends the mission (friendly fire);
  - docking at a starbase without hull loss in the bay;
  - a rock bounces off raised shields with a flash;
  - scuff decals and a grind;
  - a severed chunk strikes something;
  - the cloaked-collision line.

## 6. Calls made here (check these)

1. **Stops, not batch-then-deliver.** A batch would be simpler but changes
   what later pairs in the same frame see after a handler ran. Stops keep
   the differential bit-exact.
2. **Damage stays Python** (`apply_hit` at the stop), so this stage cannot
   change how much a collision hurts. The native damage path takes it when
   the damage stage moves.
3. **Cadence unchanged.** Collisions run once per render frame, not per sim
   tick (`tick_collisions` on `_player_dt`). Changing that is a behaviour
   change, so it is noted here and not done.
4. **Cross-set pairs stay "always candidates"**, as `_candidate_pairs`
   does. Narrowing them is a later optimisation, outside a bit-exact port.
5. **Hull pieces are mirrored, not moved.** They are re-pushed on pose-name change, severance, `reset_ship` and
   row registration; ownership moves when `collision_avoidance` and `point_is_inside_hull`
   move.
6. **Debris chunks get collision rows** with a per-frame pose push, rather
   than staying a Python side list, so the walk has a single roster.
7. **Mission swap:** `reset_mission_state` clears the native collision store
   (overlays, flags, chunk rows).
8. **The roster stays Python's `iter_collidables`** (made during planning):
   the native set index orders entries per set but cannot reproduce the
   ShipClass-or-Planet filter in `_objects` order without a merge it does
   not expose, and the list is ~140 cheap iterations. The body snapshot,
   which is the expensive part, is native. Planets need no per-step rows:
   every ObjectClass already has a mirror row.
9. **ASK** (made during planning): a pair whose geometry a shared native
   helper cannot decide (it throws, as `beam_geometry::shields_block` does
   for a target with no real `GetShields`) is resolved by Python's
   `_respond_pair` from the record's snapshot bodies. So the per-pair Python
   helpers stay when the stage closes; only the loop is deleted.
10. **All pairs, no grid** (made during planning): the native walk tests every
   `(i, k)` pair in index order. Python's grid is conservative, so the
   contacts found and their order are the same; at ~140 objects that is
   ~10k sphere tests, microseconds natively.
11. **The chunk pose row moved into Task 4** (made during implementation):
    the step needs it to walk debris chunks.
12. **Object sets from the mirror** (made during implementation):
    `combat_coll_begin` reads each object's set from the mirror's
    `_containing_set`; a per-set frames table is still passed.
13. **A body that cannot be snapshotted** sends the whole frame to the Python
    loop. The fallback is counted. The same holds for **a collidable with no
    mirror row or chunk key** (a row dropped by `native_combat._drop`, or a
    class with a hidden field that never gets one): every frame runs in
    Python while that object lives, so the fallback can be permanent. Both
    are reported in the frame profiler's `collisions native:` line (native
    and Python frames, asks by reason). A per-object fallback is a possible
    later refinement.
14. **Far cull** (made during implementation): a conservative rock/ship cull
    runs before `shields_block`. It refuses any non-finite term, so a NaN
    or infinity is never culled.
15. **`_closest_on_ellipsoid` adds left to right** in Python (made during
    implementation). Python 3.12+'s `sum()` is compensated, so the
    reference would otherwise differ by version.
16. **A ship whose every piece is severed keeps "has bounds"**: it is a
    narrow-phase miss, not a broad-phase one.
17. **`combat_stress` proof** (made during implementation): a one-world
    lockstep that asserts the native step ran. Two fresh loads diverge at
    frame 62, before any collision, so a two-world compare cannot be used.
18. **The starbase bay scene uses synthetic pieces headless.** The real bay
    is on Mark's live check.
