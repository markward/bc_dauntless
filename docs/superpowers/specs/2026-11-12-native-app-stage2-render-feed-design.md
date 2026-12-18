# Native App layer Stage 2: the renderer reads C++ state

**Status:** design, for Mark's approval. Branch `ws/native-app-stage2-renderer`
(from `project/native-app-layer`, worktree `.claude/worktrees/native-app-stage0`).
Merges into the project branch after Mark's live check, as Stage 1 did
(programme §3.4).

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 2.
**Stage 1 (the pattern):** `2026-11-12-native-app-stage1-collisions-design.md`.

Labels used throughout: **SDK-forced** (an SDK script or the SDK API
requires it), **our design** (we chose it and can change it), **platform**
(the OS, GL or the Python runtime forces it).

## 1. Why, and what the three rows really are

The programme sized Stage 2 at ≈ 1.6 ms a frame at 128 ships (SIG-230):
`scene_push` 0.6 + `sim.render_xforms` 0.6 + `cb.render_data` 0.4. A code
trace (2026-11-12) corrects what those rows contain:

- **`sim.render_xforms`** (`engine/host_loop.py`, inside `sim`). The pose is
  already native: `interp_capture`, `interp_sample` and one `interp_compose`
  are bulk native calls. The cost is **one Python loop over every ship**,
  `_sync_instance_transforms`, doing 6-10 getter calls per ship to decide
  values that are pushed only when they change: the subsystem glow
  controller (`subsystem_glow.ShipGlowController.update`, the player every
  frame, AI ships at 20 Hz staggered), the emissive scale (dying, dead,
  `DisableGlowAlphaMaps`), `GetScale()`, the view offset, the sim-source
  guard and the interpolation mode. Then four dict prunes over N.
- **`cb.render_data`** (in `render_prep`, not the sim). Torpedo and beam
  feeds are already native. The Python cost is building lists for
  `set_dynamic_lights_budgeted`, mainly **emitter lights**
  (`_build_emitter_light_render_data`: per ship within ≈ 86 GU of the
  camera, per emitter: subsystem health, impulse, articulated part pose,
  severed mask), plus explosion lights, shockwaves, hit VFX, warp-in
  flashes, particle descriptors, and the frames table built **twice**
  (`native_combat._beam_frames`, once per feed).
- **`scene_push`** is a profiler *mark*, a phase running until `r.frame`,
  not a scope. Most of it is not per-ship: comm and bridge sets, the
  viewscreen, **audio** (`tick_audio`), set lights and backdrops,
  environment feeds. Its per-ship Python is two loops: **cloak**
  (`_push_cloak_refraction`: every cloak-capable ship, every frame,
  `GetTransitionFraction()` and an **unguarded** `r.set_visible`) and
  **running lights** (`_push_running_lights`: per lit ship, dying/dead,
  power-plant glow state, cloak fraction, articulated parts).

So the 1.6 ms is an upper bound, and much of `scene_push` is out of reach
here. Nobody has measured how the three rows split between the per-ship
loops and the rest. **Task 0 measures that before anything is built**
(§5).

Almost every input these loops read already exists in a C++ store: the
combat mirror's ObjectRow (`_scale`, `_dead`, `_dying`, `_hidden`,
`_containing_set`, `_speed_setpoint`) and SubsystemRow (`_condition`,
`_max_condition`, `_destroyed`, `_threshold_state`, `_max_speed`, the
cloak's `_transition_elapsed` / `_transition_duration`), the native
severed mask, the published part poses, the frames table. Python reads
them back out through getters to decide what to send the renderer. That
round trip is what this stage removes.

## 2. Goals, non-goals, anti-goals

**Goals**
- The per-ship Python loops that feed the renderer run natively, reading
  the C++ stores directly (§3 A-F).
- Same pictures: every value sent to the renderer equals what the Python
  code sends today, proved by a differential against a frozen Python copy,
  as Stage 1.
- Measured: a Release capture of the SIG-230 scene, on against off.

**Non-goals** (stay Python, for now)
- **Particles** (`particles.snapshot_descriptors`): SDK-forced. They are
  the SDK `Effects.py` controller objects; SDK scripts set their curves and
  emitters.
- **Set lights and backdrops** (`_aggregate_lights`, `_aggregate_backdrops`):
  SDK-forced inputs (SDK-created set objects), few objects per frame.
- **Audio** (`tick_audio`, attached sources), comm sets, bridge characters,
  the viewscreen, camera, reticle and star map: not renderer state feeds,
  or not per ship.
- **Explosion lights, shockwaves, hit VFX, warp-in flashes**: our design,
  Python-only lists sized by live effects, not by ships. Only if Task 0
  shows them.

**Anti-goals** (a failure even if it works)
- Any visible change. A glow, light or cloak that differs is a bug.
- Any change an SDK script could observe. The getters stay; SDK calls keep
  working.
- Touching the gameplay pose. Gameplay reads the sim pose (`hit_pose_of`);
  the drawn pose path is unchanged.
- A mod class that overrides a getter these loops call (`IsDisabled`,
  `IsDestroyed`, `GetConditionPercentage`, `GetTransitionFraction`,
  `GetScale`, `IsDying`, `IsDead`) silently losing its override.

## 3. Scope

Each item is our design unless marked.

**A. Ship render feed.** Replace the per-ship body of
`_sync_instance_transforms` with one native call over the instances, given
an iid → mirror row table (`native_combat` already builds one,
`_iids_table`). Per ship it decides, from the mirror:
- emissive scale: dying/dead → dark; `DisableGlowAlphaMaps` (SDK-forced)
  → `glow_maps.is_dark`, which moves to a native flag pushed on change
  (it is an epoch plus a global toggle today);
- scale (`_scale`, SDK-forced: `SetScale`);
- the view offset from the frames table;
- the sim-source and interpolation-mode guards (push on change).
The player-only inputs (throttle notch, warp-glow envelope) stay Python
and are passed in as two numbers a frame.

**B. Subsystem glow controller.** `ShipGlowController.update` moves to C++:
state classification, edge tracking, damage-flicker windows, dim/flicker
mapping, the throttle ease, the 20 Hz staggered AI poll. Its per-region
state lives in C++. There is no randomness (the flicker runs in the
shader), so an exact match is possible. The Python controller is frozen as
the oracle.

**C. Cloak visibility.** Hull visibility and the cloak list from the
cloak SubsystemRow; `set_visible` only on a change. The rule set in
`_push_cloak_refraction`'s docstring (player keeps a faint shell, an enemy
fully cloaked is hidden and not pushed: BC stealth, SDK-forced in effect)
is kept exactly.

**D. Running-light levels.** `running_lights.level_for` from the mirror
(dying/dead, power-plant state, cloak fraction) and the native
`is_dark` flag. The light specs are already pushed once at spawn.
Articulated re-sends stay as they are (on part movement).

**E. Emitter lights.** The body-frame emitter structs, built once at spawn
(`_build_ship_emitter_cache`, from SDK hardpoint properties: SDK-forced
input) move to a per-iid C++ store. Each frame C++ builds the emitter
entries for `set_dynamic_lights_budgeted`: camera-distance fade and cull,
subsystem health intensity (`light_emitters.resolve_emitter_intensity`),
impulse, articulated part pose from the published poses, the severed
mask. Explosion lights stay Python and are appended.

**F. One frames table a frame.** `_beam_frames()` is built once and shared
by the beam and torpedo feeds.

**The getter gate (our design; Stage 1's and K2's rule).** A ship whose
class overrides any getter an item reads (the anti-goals list) runs that
item in Python for that ship, through the existing per-class check
(`native_combat._k2_python_candidates` pattern). Counted per item; shown in
a profiler line `render feed native:`.

**What stays a mirror copy.** The mirror is still a copy of Python-owned
fields until Stage 3. Stage 2 reads the mirror; it does not change who owns
anything. A value the mirror cannot hold (a dropped row) sends that ship to
the Python path for that item, counted.

## 4. Equivalence

- **Discrete outputs** (visible, emissive on/off, glow region state, which
  emitters are lit): exact.
- **Floats**: bitwise against the frozen Python oracle, using Stage 1's
  method (`-ffp-contract=off`, Python's operand order, `py_math.h`). The
  oracle lives in `tests/helpers/`; a change to a native item changes its
  oracle in the same commit.
- **Differential scenes**: damage to each glow region kind (impulse, warp,
  sensors) through disabled and destroyed; throttle changes; a ship dying;
  `DisableGlowAlphaMaps`; cloak and decloak including `InstantDecloak`,
  player and enemy; running lights through power loss and cloak; emitter
  lights on an articulated part, one severed, at the cull edge; a
  getter-overriding class; `combat_stress` at 64 ships in lockstep.
- **A/B switch while the stage is open:** `DAUNTLESS_NATIVE_RENDER_FEED`,
  on unless `=0`, deleted at close.

## 5. Order

0. **Cloak visibility fix** (§7, Python) and **measure first** (no other code change): the Stage 0 Python stack sampler on
   the SIG-230 scene, Release, splitting the three rows by function. If the
   per-ship loops are a small share, Mark decides whether the stage is
   still worth its size before Task 1.
1. F (frames table once): trivial, and both feeds depend on it.
2. C and D (cloak, running lights): small, mirror-only inputs.
3. A (ship render feed) with the native `is_dark` flag.
4. B (glow controller), the largest port, after A has the per-ship table.
5. E (emitter lights).
6. Measure (Release, on vs `=0`), Mark's live check, close (delete the
   switch and the Python loop bodies; the oracles stay in `tests/helpers/`),
   merge into the project branch.

Each of 1-5 is independently shippable behind the switch.

**Live check (Mark):** impulse glow with throttle (player and AI);
damage flicker on each region kind; a disabled and a destroyed engine; a
dying ship going dark; an E-mission `DisableGlowAlphaMaps` beat; cloak and
decloak, player shell and enemy vanish; running lights on a mod ship through
power loss; emitter lights on the LC Intrepid nacelle, and off when a part
is severed; warp nacelle glow on a cross-system warp.

## 6. Calls made here (check these)

1. **Measure before building** (Task 0), because `scene_push` turned out to
   be mostly non-ship work and the 1.6 ms is an upper bound.
2. **Particles, set lights, backdrops, audio, explosion lights, shockwaves,
   hit VFX, warp-in flashes are out of scope**, unless Task 0 shows one.
3. **Bitwise equivalence**, as Stage 1, including render-only floats. It
   costs effort on the glow ease and the light fades; the alternative is a
   tolerance plus the live check.
4. **The glow controller's state moves to C++ whole**, rather than C++
   only polling and Python keeping the edge tracking.
5. **The player's throttle notch and warp-glow envelope stay Python** and
   are passed in (two numbers a frame).
6. **Getter-overriding classes run Python per ship, per item**, never the
   whole frame (Stage 1 fell back per frame; per ship is cheaper here
   because items are independent per ship).
7. **The Python bodies stay in production as the per-ship fallback** (the
   getter gate and dropped rows need them; production cannot import
   `tests/helpers`). The oracle is a separate frozen copy. Close deletes the
   switch and the whole-loop Python, not the per-ship bodies. Same shape as
   Stage 1's `_tick_python`, and they go at the same point: when Stage 3
   deletes `native_combat._drop` (programme §4 item 3), the dropped-row half
   of the reason goes; the getter gate's half stays (mods). *(2026-11-13:
   the getter gate is deleted (Mark's ruling), so dropped rows are the
   whole production reason; the programme spec §4 item 3 carries the exit
   criterion.)*
8. **A ship's path can change mid-life** (a dropped row, a class patched
   after first sight, the Ship Property Viewer rebuilding its glow
   controller). On a change the item's state is reset once on the new path:
   a running damage flicker restarts, a "last pushed" cache is cleared so
   the next frame pushes. Counted and logged once per ship. Rare, and dev
   tools are the common cause. No state transfer between C++ and Python.
9. **The getter gate covers every getter each item's Python body calls, on
   the ship and on its subsystems**, not only the anti-goal list: also
   `GetSpeedSetpoint`, `GetAuthoredMaxSpeed`, `GetPowerSubsystem`,
   `GetCloakingSubsystem`, `IsCloaked`, `GetWorldLocation`. The per-item
   getter list is written next to each native item and checked by a test
   against the Python body.
   **Removed 2026-11-13.** The per-frame getter gate cost ~0.40 ms a frame
   at 128 ships, about the whole native saving (SIG-235). Mark ruled that
   the contract is the ORIGINAL Appc: BC's renderer read its own C++
   state, so a Python override of an Appc getter was never seen by it, and
   the native path that ignores one is the faithful one. Every rowed ship
   now runs natively; the Python path is left for the switch (itself
   deleted at close, 2026-11-13), row-less ships, the forced glow preview, the SPV's previewed player, binding
   fallbacks and routine transients. `_glow_predicates_native`'s
   once-per-registration port-coverage check stays.
10. **While the Ship Property Viewer is open**, the player runs the Python
    path (its live edits, the forced-glow and running-light previews).
    Articulated running-light re-sends keep their small Python loop over
    ships with posed parts only.

## 7. Answered by Mark 2026-11-12: fix the cloak visibility (a)

**Cloak visibility overrides the other hides today.** `_push_cloak_refraction`
runs after the warp-transit hide (`_sync_instance_transforms`), the
bridge-view player hide (`_apply_bridge_player_visibility`) and the Ship
Property Viewer, and calls `set_visible(iid, frac <= 0)` on every
cloak-capable ship every frame. So a decloaked cloak-capable ship is shown
again whatever hid it: a Bird of Prey or Warbird player's own hull on the
bridge view (it reaches the viewscreen and the forward camera), and
cloak-capable NPCs during warp transit. This follows from the code; not
seen in play. A native item that pushes only on change would let the other
hides win, a visible change. Either:
- (a) **fix it**: visibility = no hide source holds (cloak, warp, bridge,
  scope, SPV), as a small Python fix first, live-checked on its own, so the
  oracle starts from the fixed behaviour; or
- (b) **keep it exactly**: the native item re-sends every frame, last
  writer wins, as today.

**Mark chose (a).** It becomes the first task, before Task 1: the Python
fix (visible = no hide source holds), its own unit tests, and Mark's live
check in a Bird of Prey (bridge view and viewscreen; an NPC warping out).
The oracle for item C is taken from the fixed code.

## 8. As built: where the code differs from this design

Short notes from Tasks 3-8 (2026-11-12). The design above is unchanged;
these record what was built differently.

- **Iids are `_dauntless_host.InstanceId` objects compared by identity, not
  ints** (ruling R4). No binding takes an iid as a key. Cloak and running
  lights key by row position. The C++ stores key by
  `index << 32 | generation`. Every answer maps back to the caller's own
  object. §3 A's "iid → mirror row table" is a list of `(handle, InstanceId)`
  rows.
- **Bindings return per-row fallback lists.** The shape is
  `(answers, fallback row positions)`, never a flat output, so Python runs
  only the rejected rows. Item E returns `(per_row, unregistered)` and
  interleaves the Python rows in roster order, because the light budget
  keeps a prefix.
- **Registration is lazy (our design).** A glow controller and an emitter
  list register on their first native frame, and again in four cases:
  - after a path change;
  - for a new controller or list object (the Ship Property Viewer's
    refresh);
  - when the part generation moves (emitters);
  - when the native store dropped them.

  Nothing is pushed from `_build_ship_emitter_cache` or the controller's
  constructor. A glow controller's region classes are checked again
  whenever any `_children` list is pushed (`native_combat._children_gen`).
  The native walk reads an aggregate's live children.
- **The glow update is its own binding** (`render_feed_glow_update`, ruling
  R1). It is called right after `render_feed_ships`.
- **§6 call 8, item A.** A ship whose native attempt resets it and is then
  rejected by the binding stays `AWAITING`. It is not reset or counted again
  until it is served natively.
- **§6 call 10.** The cloak item does not take the Ship Property Viewer path
  (ruling R3): it reads only mirrored cloak fields, which the viewer never
  edits. The emitter item needs no rule, because the viewer freezes the sim
  and the build runs only on sim frames. The forced glow preview sends the
  whole emitter frame to Python.
- **Item E keeps three cases on Python** (counted):
  - a hull with a severed structure part (the labels stay Python);
  - a rig whose mirror pose table is not in its registration's order yet
    (`native_combat._slot_names`, the names last pushed), routine and
    quiet;
  - a detached part the table cannot show.

  Since 2026-11-13 the second case no longer covers a ship posed before
  its leaf was known: learning the leaf re-pushes the table in
  `posed_part_names` order at once (`native_combat._leaf_learned`), and
  every push records its names, so a push in another order moves the part
  generation. The case remains for a rig whose order changes (a snapshot,
  restore or reset bumps the generation without a push) until the next
  `resolve_part_slots`. Hull pieces index the recorded names, so they
  always match the table the mirror holds. Before the fix, the late-leaf
  window had let a collision read the wrong part's pose for a hull piece.
- **Glow vs power and the radiation outage** (ruling R5, revised by Mark
  on 2026-11-13): the stage first kept the old rule, under which neither a
  power slider at 0% nor a radiation outage dimmed a region. Mark then ruled
  that an unpowered subsystem is offline and its lights go out. This is a
  deliberate visible change, landed on this branch so that dragging a
  system to 0% exercises the native glow path while testing. A new
  `OFFLINE` state applies (the destroyed look) when the slider is at
  exactly 0% on the subsystem or its system, or a radiation outage is live
  on either. Precedence: destroyed, then offline, then disabled. It changes
  the Python body, the native twin and the frozen oracle together. Running
  lights keep the old condition-only rule.
  An alert-level power-down counts too (Mark, 2026-11-13): `SetAlertLevel`
  puts the weapons at 0% below red alert and the shields at 0% at green, so
  lights on those systems go dark until the alert level powers them again.
- **The differential runs the native arm first** in every loop, so the
  oracle's lazy pushes cannot repair the state it is judged on.
- **The `combat_stress` lockstep drives the combat stage as the host does**
  (`_advance_weapons`, `_advance_combat`, `_combat_tick_boundary`), with
  every ship near death and its shields down. Without that, `GameLoop.tick`
  alone lands no hit in 300 frames. Its step scan is also the boundary that
  resolves a rig's part slots before the emitter build.

## 9. Closed 2026-11-13

- Live-verified by Mark: the stage on 2026-11-13, then the OFFLINE glow
  state and the getter-gate removal the same day.
- Measured: SIG-234 (before), SIG-235 (with the getter gate: about
  −0.14 ms a frame at 128 ships) and SIG-236 (gate removed: the three rows
  1.75 → 1.27 ms a frame at 128 ships, −27%).
- At close the `DAUNTLESS_NATIVE_RENDER_FEED` switch and every whole-loop
  Python branch (the `None` returns and their callers in `host_loop` and
  `native_combat.torpedo_feed`) are deleted. The per-ship Python bodies and
  the frozen oracle stay (call 7). Their exit criterion is in the programme
  spec, §4 item 3.
