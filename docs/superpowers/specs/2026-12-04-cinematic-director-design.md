# Cinematic director — native camera system, first stage

Date: 2026-12-04. Base: `release/0.4` (2a582ea4f). Branch: `ws/cinematic-director`.
Behavioural reference: the spike, branch `spike/cinematic-camera` (50f30cf07),
`engine/cameras/cinematic_director.py` plus its hooks in `engine/host_loop.py`,
`engine/appc/bridge_set.py` and the renderer (listed in §9).

## 1. Intent

BC's cinematic mode (F9 toggles it, F1 re-points the cinematic camera) is an
orbital "drop and watch" camera: it parks at a point and watches the ship go
by. It is meant to be an exciting view of the ship flying and fighting, and it
isn't.

The spike replaced it with an **automatic cinematic director**: a camera that
cuts between authored shots chosen from what is happening (cruising, a fight,
a torpedo launch, a ship dying), each with its own lens, framing and movement.
Mark play-tested it over five rounds on 2026-12-03 and signed it off ("this all
looks good", "no shots I dislike"). This project makes it a real engine
feature.

It is built **in C++, as the first stage of a native camera system**
(Mark 2026-12-04, option A), because the project's target is a C runtime with
as little Python as possible and a per-SYSTEM seam (memory
`feedback_target_is_c_runtime_thin_python`). The rest of the camera stack
(BC's camera modes in `engine/appc/camera_modes.py`, `engine/cameras/`) moves
native in a later stage (option B), which is when the Python bridge in §6
is deleted.

## 2. Goals

1. F9/F1 in exterior view runs the director by default: the shot list, cut
   grammar, framing and effects of the spike, as signed off (§4).
2. All of the director's logic is native: shot choice, shot maths, framing,
   blast jolt, slow-motion factor, subject watchdog, and applying its render
   effects. Python keeps only a few named bridge lines (§6).
3. The director's core is a pure C++ library with no Python or GL dependency,
   fed a scene snapshot, so every behaviour Mark signed off has a
   deterministic gtest.
4. The director is not configurable: it replaces BC's DropAndWatch view
   outright, with no setting and no hidden toggle (Mark 2026-12-04: "I don't
   think it needs to be configurable"). See §7.
5. Gameplay determinism is untouched when the director is not running, and the
   director never draws from the gameplay RNG (§5.6).

## 3. Non-goals, anti-goals, constraints

**Non-goals**
- Porting BC's other camera modes, cutscene cameras, chase, tracking, zoom
  fit or the DOF focus solver. That is the next stage (option B).
- F2-F6 and every other camera: unchanged.
- SDK-scripted cutscenes (`StartCutscene` ... `EndCutscene` with their own
  camera): unchanged. A scripted set camera always wins over cinematic mode,
  so warp run-ups and docking keep their authored cameras. The director
  replaces the player camera's cinematic view whenever cinematic mode is on
  and no scripted camera is live (§4.6).
- A modding API for shots, replays, or tuning dials. Tuning lives in one
  header (§5.7); rebuild to tune.
- **The 2x procedural-star brightness** from the spike. It changes every
  player's sky, not just cinematic mode, so it is a separate small change
  with its own review, outside this project.

**Anti-goals** (any of these is a failure even if the code works)
- Camera shake beyond nearby blasts (Mark: "camera shake is way too much").
- Ships small in frame on wide displays (Mark's display is 3840x1200, about
  3.5:1 once the letterbox is removed).
- A blurred background or sky; blocky stars on long lenses.
- Torpedo cam coming up too often.
- Any change to gameplay results while the director is off, or any change to
  a golden A/B.

**Constraints**
- Base `release/0.4`. Must coexist with `ws/render-thread`: the director
  writes the same renderer state the host loop writes today (camera pose,
  FOV, DOF params, letterbox, motion blur, sky), which that branch already
  packetises. Whichever branch merges second adapts; no special design.
- New `_dauntless_host` bindings refuse off the main thread, like every other
  door (`tests/unit/test_offmain_ratchet.py`, `test_offmain_ratchet_types.py`).
- The camera reads the DRAWN pose (`interp_sample`), never the sim pose
  (CLAUDE.md, Native ship motion row).
- Game units throughout; rotations column-vector right-handed
  (GetCol(0)=right, (1)=forward, (2)=up).
- Repository rules: focused tests only during development; no gate runs
  except the merge gate once before merge; no game launch without asking
  Mark.

## 4. What it does (behaviour, as signed off)

The spike file is the authority for each shot's maths; this section is
the contract the port must keep.

### 4.1 Shots

Each shot builds its own camera each frame from the scene, or reports that
it can no longer hold (subject gone, geometry invalid), which forces a cut.

| Shot | What the viewer sees | Validity / framing (spike values) |
|---|---|---|
| flyby | camera waits on the predicted path; telephoto far out, wide as the ship passes | fit 1.3, 4-75 deg |
| underpass | flyby from below, hull passes overhead | as flyby |
| chase | lagging spring chase that banks into turns (bank from yaw rate) | — |
| glide | slow dolly along the hull, close and wide ("model shot") | — |
| orbit | slow orbit with crane drift | parked / idle |
| ots | over the player's shoulder at the target, player hull defocused | DOF; fit target 2.6, 6-55 deg; valid when 4r < target dist < 25(r + r_t) |
| reverse | from behind the target, long lens back at the player | DOF; fit 2.0, 3-45 deg |
| gunner | long lens from the player's hull onto the target, crash zoom | fit 1.6 |
| torpedo | rides the player's newest torpedo in, holds the impact 1.8 s | — |
| kill | dolly zoom on a dying ship, game in slow motion | d0 = 7vr -> d1 = 2.4vr, fov0 18 deg |
| drone | free-floating spring camera framing player and target | fit both if dist < 30(r + r_t), 1.25, 8-75 deg |
| crossfire | free camera off the line between player and target | h 0.14-0.22; valid dist < 25(r + r_t); fit both 1.12, 15-95 deg |
| bystander | over a nearby third ship's hull at the fight | DOF; candidates within 400 GU; fit 1.4 |
| near_miss | camera left in space as the ship drifts past | fit 1.15, 6-85 deg |
| establishing | wide on a group of 3+ ships in one action area | n >= 3 and spread < ACTION_GU; fit 1.12 |

Per-shot dutch roll, side, height and offsets are drawn at shot start from
the ranges in the spike.

### 4.2 Choosing shots

- Shots draw their own lengths (default 4.5-8.0 s; e.g. gunner 3.5-5.5,
  glide and drone up to 9, kill 5, torpedo until impact + 1.8 s hold, capped
  at 30 s by us), then a weighted pick from the table for the
  situation, never repeating the current shot.
- **Cruise** weights: flyby 2.5, near_miss 2, drone 2, underpass 1.2,
  glide 2, bystander 1.5, orbit 0.8, chase 1.
- **Combat** (live target): drone 3, crossfire 3, bystander 2.5,
  near_miss 2, establishing 1.2, ots 2, reverse 2, gunner 1, chase 1,
  flyby 1, underpass 0.5.
- **Parked, no combat**: orbit, glide, flyby, underpass.
- Interrupts, highest priority first:
  1. the current shot cannot hold -> cut now;
  2. a ship newly dying within KILL_RANGE_GU (900) -> kill shot;
  3. the player launches a torpedo -> torpedo shot with chance 0.25, at most
     once per 25 s;
  4. the player's phasers start firing -> a combat cut with chance 0.45;
  5. F1 pressed again while already cinematic -> next shot.
- Subject watchdog: if the shot's subject is out of frame, or under 3.5% of
  the frame height, for 0.6 s, cut. Torpedo and kill shots are exempt.

### 4.3 Framing

- Framing fits the **visible** frame: the framebuffer aspect with the
  letterbox removed. The fitted spheres fill the height **or** the width,
  whichever binds (spike `_fit_fov`), within each shot's FOV limits. The pushed lens compensates for the bars
  (the letterbox is an overlay on the full framebuffer), so every display
  shows the framing signed off at cover 0.08 in its visible band.
- What was measured: the port reproduces the spike's own framing exactly
  (verified by loading the spike with the port's random draws). Per-shot
  bounding-sphere fill at seed 1234: underpass 0.59-1.30, chase 0.76-0.85,
  glide 1.49-1.87, orbit 0.89, near_miss 0.64-0.97, establishing 0.74-0.76,
  flyby 0.61-0.64, drone 0.38-0.51, ots 0.34, gunner 0.15-0.59, bystander
  0.24-0.49 (by aspect), reverse 0.48-0.49, crossfire 0.14-0.17. Bounding-sphere
  fill overstates long hulls. There is no numeric acceptance band: acceptance
  is Mark's live check.

### 4.4 Finishing (every frame, after the shot)

- **Hull clearance**: the eye is pushed out to 1.02 x radius of every nearby
  hull.
- **Dutch roll**: the shot's roll is applied about the view axis.
- **Shake**: none from handling or hits. Only a jolt from blasts (a ship's
  death and final blast, a torpedo impact) within BOOM_REACH_RADII (10) radii
  of the lens: up to 1.6 deg, decaying with tau 0.45 s.

### 4.5 Effects

- **Letterbox**: 2.39:1 bars, at least LETTERBOX_MIN (0.08) total cover even
  on displays wider than 2.39:1; slides in over 0.8 s on entry, out over 0.8 s on exit,
  through the existing native letterbox pass. While a script cutscene's bars
  are up the larger cover wins.
- **Depth of field**: on for the whole time the director runs, whatever the
  Camera Realism setting; restored to the player's setting on exit. Only
  foreground blur: far blur off; near blur only on shots flagged DOF (ots,
  reverse, bystander), with the near ramp as a fraction of the focus distance
  (sharp at 0.5 x focus, full at 0.2 x focus). The background and sky are
  never blurred.
- **Near-field bleed** in `dof.frag`: a blurred foreground hull spreads over
  the sharp pixels behind it, so out-of-focus edges read as soft rather than
  cut out. **This also changes what Camera Realism High players see
  outside cinematic mode** and needs its own render review (§8.4). It is
  built behind a uniform from the start (on for the director; on for Camera
  Realism High unless Mark's review says otherwise), so a "no" in that
  review keeps it in cinematic mode only. *Author's call (builder check Q4).*
- **DOF easing is native.** The spike's look includes the Python focus
  solver's 0.35 s focus pull, its 0.25 s engage/release ramp at each cut, near
  strength 1.0 and blur radius fraction 0.006. The director ports that easing
  and copies those values into `cinematic_tuning.h`; the Python solver
  (`engine/cameras/dof.py`) does not run while the director does. The
  developer DOF nudge keys therefore do not affect cinematic mode. The two
  homes re-join when the DOF solver moves native in the next stage.
  *Author's call (builder check Q3): "as little Python as possible" over
  dof.py's one-home rule, for one stage.*
- **Motion blur**: suppressed for the one frame of a cut, so a cut never
  smears.
- **Long-lens stars**: below 30 deg FOV the procedural sky is drawn per frame
  (not from the baked 1024 px cubemap, which magnifies into blocks) with the
  star core scaled by min(1, fov / 30 deg), so stars stay pin-points.
- **Slow motion**: during the kill shot the game's time scale ramps to 0.28
  and back. It slows the whole simulation: AI, physics, weapons and mission
  timers (the frame's sim time is scaled before the tick accumulator).
  Only in player-started (interactive) cinematic mode: in script-started
  cinematic mode the kill shot plays at normal speed (§4.6).

### 4.6 Script-started cinematic mode (Mark 2026-12-04)

The director runs **any time cinematic mode is on** and the player camera's
cinematic view would be shown, whoever switched it on: F9/F1, or a script
(`CameraScriptActions.StartCinematicMode`, `TopWindow.ToggleCinematicWindow`).
A live scripted set camera still wins (BC's precedence, unchanged), so in
stock content this mostly means `MissionLib.GameOver`'s fade-out after a
failed mission (MissionLib.py:1950), plus any mod or mission script that
switches cinematic mode on without its own camera.

The one difference: **no slow motion** when the cinematic window is
non-interactive (`CinematicWindow.IsInteractive()` false, which is how
scripts start it; F9/F1 is interactive). Scripted sequences and their timers
always run at normal speed. Everything else (shots, letterbox, DOF) is the
same. *This was offered with the option Mark picked; confirm on review.*

### 4.7 Lifecycle

- Entering cinematic mode starts a fresh shot. Leaving it restores DOF,
  star scale and time scale at once; the letterbox slides out over 0.8 s.
- A mission swap resets the director (`reset_mission_state`).
- **Pause** freezes the director: it advances on unscaled `_wall_dt` (0 while
  frozen), not on `_player_dt` (which slows during the kill shot) and not on
  game time (so slow motion does not slow its own camera moves).
  *Builder's call made by the author: the spike used wall clock with a
  0.5 s gap restart; this is the cleaner rule and keeps the letterbox and
  camera in step.*
- Developer mode prints `[cine] cut -> <shot>` on each cut; production is
  silent.

## 5. Native design

### 5.1 Library

A new library `native/src/camera/` (`dauntless_camera`), the home of the native
camera system. This stage puts only the director in it:

```
native/src/camera/
  include/dauntless/camera/
    scene_view.h        the snapshot the director reads (5.2)
    camera_pose.h       what it returns (5.3)
    cinematic_director.h
    cinematic_tuning.h  every constant in §4, one place (5.7)
    framing.h           fit_fov, frame_fov, visible aspect
  src/
    cinematic_director.cc   cut grammar, interrupts, watchdog, blasts
    shots/*.cc              one file per shot family
    framing.cc, finishing.cc, spring_body.cc
```

The core has **no Python and no GL dependency**: a scene snapshot in, a
camera pose out. Everything that touches the game or the renderer lives in a
thin adapter in `native/src/host/` (5.4, 5.5).

### 5.2 Inputs: `SceneView`

Filled once per frame by the adapter from existing native stores; the core
never reaches into game state itself.

| Field | Source on release/0.4 |
|---|---|
| player drawn pose (pos, R), velocity, radius | interp buffer (`interp_sample`), Object row `_velocity`, `_radius` x `_scale` |
| player's live target (or none) | the player's target reference |
| ships in the player's set within 900 GU: drawn pose, radius, velocity, alive / dying / dead / hidden | `native_roster` set iteration plus Object row fields (`_dead`, `_dying`, `_hidden`, `_containing_set`) |
| player's phasers firing this frame | K1 / K2 bank state (`IsFiring`) |
| player's newest in-flight torpedo (pos, velocity, target) and its id | K3 torpedo table (`_source_ship`, row id) |
| blast events this frame (ship death, final blast, torpedo impact): position, radius | death and impact paths (builder to locate the native event points) |
| framebuffer size, letterbox cover | host_io / window |
| player dt (paused = 0) | host loop |

The builder confirms each source while planning. Where an input has no native
source yet, the adapter may read it through the object's C method table. A new
Python callout is a last resort and is named as a bridge in the plan.

### 5.3 Output: `CameraPose`

`eye, look, up, fov_y, roll`, the DOF request (on/off, focus distance, near
ramp), `cut_this_frame`, `time_scale`, `letterbox_cover`, and the subject
used for the watchdog.

### 5.4 Applying it

A host-side adapter (`native/src/host/cinematic_bindings.{h,cc}`, its own
`install()` like every other system family since the host_bindings split)
owns one director instance and, each frame it runs:

1. fills `SceneView`;
2. steps the director;
3. writes the result to the renderer's state, except the camera: the adapter
   RETURNS the pose to Python, which pushes it via `_push_space_camera`
   (plan deviation 1, parked for the frame-loop work). It writes DOF enable and params, motion-blur skip on a cut, sky star scale
   and per-frame sky below 30 deg, letterbox cover. On exit it restores
   what it overrode.

### 5.5 The Python-facing seam

One system object, not a set of per-call bindings:

```
_dauntless_host.cinematic.frame(real_dt) -> pose | None  # None: not running
                                    # pose = (eye, target, up, fov_y)
_dauntless_host.cinematic.time_scale() -> float
_dauntless_host.cinematic.next_shot()
_dauntless_host.cinematic.stop()                       # leaving cinematic
_dauntless_host.cinematic.reset()                      # mission swap
_dauntless_host.cinematic.letterbox_cover() -> float   # for the Python animator
```

The exact spelling is the builder's; the shape (one object, these verbs)
is the decision.

### 5.6 Randomness

The director owns a private generator (e.g. `std::mt19937`, seeded from the
clock in the game, fixed in tests). It must **never** draw from the
gameplay C RNG behind `GetRandomNumber`: that would shift every golden fight
and death vector the moment a player pressed F9.

### 5.7 Tuning

Every constant in §4 sits in `cinematic_tuning.h` with a one-line comment
saying what it does, and Mark's feedback where it set the value (as
`bridge_lighting_tuning.h` does). Rebuild to tune.

## 6. Python bridge (temporary, named for removal)

These lines are the only Python. Each is removed when the camera stack moves
native (option B, next stage).

1. **Who gets the camera.** In `host_loop._active_cutscene_camera`'s
   cinematic branch: when the resolved mode is a `DropAndWatchMode`, there is
   a player, the director runs instead.
   `_push_space_camera`, the Python DOF focus update and `camera_shake.perturb`
   are skipped for that frame because the director has written the camera
   itself. The pose `frame()` returns goes to every other Python reader of
   the camera that frame: the audio listener (`tick_audio`),
   `manual_aim.note_camera` and `_note_camera_eye` (the dynamic-light gate),
   so sound and lights follow what the viewer sees. *Author's call (builder
   check Q2).*
   `real_dt` is the unscaled, unpaused real frame time, taken before the
   slow-motion scale is applied, so the director never slows itself.
2. **F1 again.** `bridge_set.AddModeHierarchy`: re-pointing
   `InvalidCinematic` -> `DropAndWatch` when that edge already exists calls
   `cinematic.next_shot()`.
3. **Slow motion.** Before `step_accumulator`, `_frame_dt` is multiplied by
   `cinematic.time_scale()` (1.0 when the director is not running).
4. **Letterbox.** `_pump_letterbox` takes the director's cover (visible, 0.8 s
   transition) while it runs, as the spike did, because the animator is still
   Python.
5. **Mission swap.** `reset_mission_state` calls `cinematic.reset()`.

## 7. Setting

None. Mark 2026-12-04: "I don't think it needs to be configurable unless
there's very little additional effort to keep it so." Keeping it was small
(a setting, a Configuration row, two bindings) but would keep a second camera
path alive that every later native camera stage would have to keep working,
so it was dropped. BC's DropAndWatch still runs as the fallback for a frame
the director cannot serve (no player, an untracked player).

## 8. Testing

Focused tests only during development (CLAUDE.md "Test gate").

### 8.1 Core gtests (synthetic `SceneView`, fixed seed)

Ports of the spike's scratch checks, plus the grammar:
- every shot, at visible aspects 16:9, 2.39:1 and 3.48:1: subject fill as pinned
  per shot (§4.3), eye clear of every hull (>= 1.02 r), FOV within the shot's limits;
- validity rules for ots, crossfire, drone, establishing and bystander;
- cut timing within each shot's own length range (§4.2); no immediate repeats; weight tables by
  situation (statistical, fixed seed);
- interrupts in priority order: lost subject, kill in and out of range,
  torpedo chance and 25 s cooldown, phaser cut chance, `next_shot`;
- watchdog: off-frame or under 3.5% for 0.6 s cuts, torpedo and kill exempt;
- blast jolt: present within 10 radii, absent beyond, decays with tau 0.45 s;
  no shake without a blast;
- kill shot: dolly-zoom endpoints and time-scale ramp to 0.28 and back;
  time scale stays 1.0 when the scene is flagged non-interactive (§4.6);
- DOF request only on ots, reverse and bystander; far blur never;
- player dt 0 (pause) freezes the pose.

### 8.2 Adapter tests

A `SceneView` built from a small headless scene (ships, a target, a
torpedo, a dying ship) matches the objects; the director's camera reaches
the renderer state; exit restores DOF, star scale and letterbox; new bindings
refuse off the main thread (ratchet tests updated).

### 8.3 Python bridge tests (pytest, focused)

The switch in `_active_cutscene_camera` (director for DropAndWatch; a live set
camera still wins; script-started cinematic mode gets the director with no
slow motion, e.g. a `MissionLib.GameOver` sequence), F1-again calls
`next_shot`, time scale reaches `step_accumulator`, `reset_mission_state`
resets. Existing
focused files: camera_mode_stack, cutscene_camera, cutscene_camera_selection,
letterbox_pump, frame_rate_independence, renderer_binding_manifest,
dof_bindings, plus the cheap tree guards.

### 8.4 Renderer

- `renderer_tests` for the sky star scale and the per-frame long-lens path,
  and for the DOF near-field bleed.
- **Render A/B** for the DOF bleed with Camera Realism High outside cinematic
  mode: Mark looks at the before and after; the change is kept only on his
  OK. **Done 2026-12-07, kept on** (combat_stress exterior, 16 ships, a
  target selected): the defocused player hull's silhouette and glows gain a
  soft fringe. GPU cost of the DOF pass while engaged, Debug, headless:
  0.24-0.30 ms without the bleed, 1.95-1.99 ms with it at 3840x1200.
- Golden A/B 11/11 identical (director off, so gameplay must not move).

### 8.5 Live check

Mark play-tests the branch build: cruise, a fight in Quick Battle, torpedo
runs, a kill, pause during a shot, a mission swap while
cinematic, and his 3840x1200 display.

## 9. Spike changes and where they go

| Spike change (`spike/cinematic-camera`) | In this project |
|---|---|
| `engine/cameras/cinematic_director.py` | ported to `native/src/camera/` (§5); not carried |
| `host_loop.py`: `_active_cutscene_camera`, `_sync_cinematic_render`, DOF override, shake skip, letterbox, slow motion, reset | bridge lines in §6; the rendering effects move native (§5.4) |
| `bridge_set.py` `AddModeHierarchy` next shot | bridge line §6.2 |
| `dof.frag` near-field bleed | kept, own render review (§8.4) |
| `backdrop.frag` `u_star_scale`; `frame.cc` star scale; `backdrop_pass.cc` uniform; host bindings per-frame long-lens sky | kept; the binding moves to the cinematic adapter or the renderer's own bindings family (builder's call) |
| `backdrop.frag` stars x2 | **not here**: separate change (§3) |
| `renderer.py` wrapper + `_REQUIRED_BINDINGS` entry | only if a Python caller remains; otherwise dropped |

## 10. Approaches considered

- **A: native camera system, starting with the director (chosen by Mark
  2026-12-04).** The director's logic and effects are native from the start,
  in the library the whole camera system will live in. A handful of Python
  lines bridge it to the still-Python mode stack until the next stage. Ships
  in days; the camera is half native, half Python for a while.
- **B: the whole camera stack native in one go.** BC's modes, cutscene
  cameras, chase, tracking, zoom fit and DOF all behind one native system,
  director included. This is the target shape, but several times the work,
  since SDK scripts drive those modes directly and each needs its behaviour
  preserved. The director would wait for all of it. Deferred as the next
  stage.
- **Python first, native later**: dropped; it runs against "as little
  Python as possible".

## 11. Notes from the builder check

- The spike sits on 0.3.3 (`97b4b848b`), about 1,480 commits behind
  `release/0.4`; host-loop, DOF and pose sources have moved since. Expect
  porting differences; the live check (§8.5) is the arbiter.
- Pause already forces the cinematic camera off in the host loop; keep the
  director consistent with that.
- A Camera Realism change made mid-cinematic is what the exit restores.

## 12. Left to the builder

- Exact binding spelling; file split inside `shots/`.
- Locating the native points for blast events and the player's target.
- Whether the long-lens sky binding lives in the cinematic adapter or the
  renderer's bindings family.
- Task order and checkpoints.
