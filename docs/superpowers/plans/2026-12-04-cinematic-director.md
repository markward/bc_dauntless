# Cinematic Director Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace BC's F9/F1 DropAndWatch with the signed-off auto-cutting cinematic director, written in C++ as the first stage of a native camera system.

**Architecture:** A pure C++ library `native/src/camera/` (`dauntless_camera`: no Python, no GL) turns a per-frame `SceneView` snapshot into a `CameraPose`. A host adapter (`native/src/host/cinematic_bindings.{h,cc}`) fills the snapshot from native stores (render roster, mirror rows, K3 torpedo table, interp drawn poses), steps the director, applies its render effects (DOF, motion-blur cut, star scale), and exposes one `_dauntless_host.cinematic` submodule. Python keeps six named bridge lines (spec §6).

**Tech Stack:** C++20, pybind11, GoogleTest, GLSL 410, Python 3.11 / pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-cinematic-director-design.md` (approved by Mark 2026-12-04). Behavioural reference: `git show spike/cinematic-camera:engine/cameras/cinematic_director.py` (the spike; every shot's maths is ported from it).

## Deviations from the spec (found in recon; flagged to Mark with the plan)

1. **The camera pose is pushed by Python, not written natively (spec §5.4 step 3).** On `release/0.4` the exterior camera is solved in the VIEWED set's coordinates and moved by the render origin in Python (`_view_pose_of`, `_frames.view_to_render` inside `_push_space_camera`). Reproducing that in C++ would port the frames system too. So `cinematic.frame()` returns the pose (which spec §6.1 already requires for audio and aim) and the existing `_push_space_camera` sends it. DOF, motion blur, star scale and the letterbox cover are still applied natively. The push joins the native camera system in the next stage.
2. **The setting is an On/Off toggle "Cinematic Director" (`graphics.cinematic_director_on`, default On), not a Director/Classic choice (spec §7).** The Configuration panel's trailing-toggle pattern (`camera_shake`) fits it with no new control type. Off = BC's original view, as specified.

## Global Constraints

- Work in worktree `.claude/worktrees/cinematic-director`, branch `ws/cinematic-director` (off `release/0.4` 2a582ea4f). Never commit to `main`.
- ⛔ No destructive git: `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage explicit pathspecs. Commit with `git commit -F <file>`. Tell every subagent the same.
- ⛔ Focused tests only: the files each task names, plus the tree guards `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`. Never a whole suite, never a gate. Never an empty pytest file list (it runs the whole suite).
- ⛔ Never launch `./build/dauntless` or a headless game run without asking Mark.
- Build: `cmake --build build --target <targets> -j 8` (never bare `-j`; never change `CMAKE_BUILD_TYPE`). The worktree needs its own configured `build/` (configure line below). No symlinked `build/`. No `uv run --active`; use `.venv/bin/python -m pytest`.
- Configure once (Task 1): `cmake -B build -S . -DCMAKE_BUILD_TYPE=Debug -DPython3_EXECUTABLE=$PWD/.venv/bin/python3 -DPYTHON_EXECUTABLE=$PWD/.venv/bin/python3 -DPython3_ROOT_DIR=$HOME/.local/share/uv/python/cpython-3.11.15-macos-aarch64-none -DPython3_FIND_FRAMEWORK=NEVER -DPython3_FIND_STRATEGY=LOCATION` plus `-DFETCHCONTENT_SOURCE_DIR_<X>=<main checkout>/build/_deps/<x>-src` for CEF, GOOGLETEST, NLOHMANN_JSON, OPENAL_SOFT, PYBIND11, FREETYPE. `uv sync` first.
- Game units throughout; rotations column-vector, right-handed: `R` col 0 = right, col 1 = forward, col 2 = up. `interp_sample` returns `rot9` ROW-major: column j is `(rot[j], rot[3+j], rot[6+j])`.
- The camera reads DRAWN poses (interp), never sim poses.
- The director's randomness is its own `std::mt19937`; never the gameplay RNG behind `GetRandomNumber`.
- Every tuning value in spec §4 lives in `cinematic_tuning.h` once, with a one-line comment (Mark's feedback where it set the value). Tests read the constants by name, never re-type them.
- Every `_dauntless_host.cinematic.*` function that writes state refuses off the main thread first (`store_offmain::require_main`).
- Shot names (used in logs and tests): `flyby underpass chase glide orbit ots reverse gunner torpedo kill drone crossfire bystander near_miss establishing`.

## Review Focus

1. **Ultra-wide displays (3840x1200, visible aspect ≈ 3.48 after bars).** The subject must fill 0.45-0.70 of the height on single-subject shots. Pinned: Task 3/4 fill tests at aspect 3.48.
2. **The target dies or leaves mid-shot** (ots/reverse/gunner/crossfire subject gone). Expect a cut on that frame, never a camera aimed at a stale point. Pinned: Task 6 `LostSubjectCutsSameFrame`.
3. **Pause mid kill shot.** Expect the pose frozen and the time scale held, with slow motion resuming on unpause. Never a time scale stuck at 0.28 after leaving cinematic mode. Pinned: Task 6 `PauseFreezes`, Task 6 `StopRestoresTimeScale`.
4. **No other ships, or the player alone and parked.** Expect a valid shot every frame (orbit/glide/flyby/underpass), and no division by zero in the fit with a zero radius or coincident eye/look. Pinned: Task 3 `DegenerateInputsStayFinite`.
5. **Mission swap or player ship replaced while cinematic.** Expect a fresh director, no reference to the old player row, and DOF/star scale/letterbox restored. Pinned: Task 8 `test_reset_restores_renderer`, Task 9 `test_mission_swap_resets_director`.

---

## File Structure

```
native/src/camera/CMakeLists.txt                     dauntless_camera STATIC (C++20), no deps beyond std
native/src/camera/include/dauntless/camera/
  vec.h               Vec3 = std::array<double,3>, add/sub/mul/dot/len/cross/unit/lerp/clamp/smooth/rotate/approach
  cinematic_tuning.h  every §4 constant
  framing.h           visible_aspect, letterbox_cover, frame_fov, fit_fov
  scene_view.h        SceneView, ShipView, TorpView (input)
  camera_pose.h       CameraPose, DofRequest (output)
  spring_body.h       SpringBody (omega/zeta/vmax critically-damped follower)
  finishing.h         clear_hulls, apply_roll, BlastBoom
  shot.h              Shot base, ShotKind enum, make_shot(kind, ...)
  cinematic_director.h CinematicDirector
native/src/camera/src/{framing,spring_body,finishing,cinematic_director}.cc
native/src/camera/src/shots/{cruise,combat,event}_shots.cc
native/tests/camera/CMakeLists.txt                   camera_tests (gtest)
native/tests/camera/{framing,finishing,cruise_shots,combat_shots,event_shots,director}_test.cc
native/tests/camera/scene_fixtures.h                 synthetic SceneView builders
native/src/host/cinematic_bindings.{h,cc}            adapter + `cinematic` submodule
native/src/renderer/shaders/{backdrop,dof}.frag      star scale; near-field bleed behind a uniform
native/src/renderer/{frame,backdrop_pass,dof_pass}.cc star scale + bleed flag plumbing
engine/host_loop.py, engine/appc/bridge_set.py       bridge lines (spec §6)
engine/renderer.py                                   wrappers + _REQUIRED_BINDINGS
engine/settings_store.py, engine/ui/configuration_panel.py, native/assets/ui-cef/js/configuration_panel.js
```

---

### Task 1: Camera library, framing and tuning

**Files:**
- Create: `native/src/camera/CMakeLists.txt`, `include/dauntless/camera/{vec.h,cinematic_tuning.h,framing.h}`, `src/framing.cc`
- Create: `native/tests/camera/CMakeLists.txt`, `native/tests/camera/framing_test.cc`
- Modify: `native/CMakeLists.txt` (add `add_subdirectory(src/camera)` beside `src/combat`), `native/tests/CMakeLists.txt` (add `add_subdirectory(camera)`)

**Interfaces:**
- Produces: namespace `dauntless::camera`.
  - `vec.h` helpers with the spike's semantics; `unit(a, fallback={0,1,0})`.
  - `double visible_aspect(int fb_w, int fb_h)`: fb aspect with the letterbox removed.
  - `double letterbox_cover(int fb_w, int fb_h)`: total bar fraction for 2.39:1, at least `kLetterboxMin`.
  - `double frame_fov(double radius, double dist, double fill, double lo_deg, double hi_deg)` returns radians.
  - `struct Sphere { Vec3 c; double r; };`
  - `double fit_fov(const Vec3& eye, const Vec3& look, const Vec3& up_ref, std::span<const Sphere> s, double margin, double lo_deg, double hi_deg, double aspect)`: radians. Fits height OR width (spike `_fit_fov`).
  - `cinematic_tuning.h` constants: `kShotMinS=4.5, kShotMaxS=8.0, kTorpCutChance=0.25, kTorpCooldownS=25.0, kFireCutChance=0.45, kKillRangeGu=900.0, kSlowmoScale=0.28, kLetterboxAspect=2.39, kLetterboxMin=0.08, kLetterboxTransitionS=0.8, kBoomMaxDeg=1.6, kBoomTauS=0.45, kBoomReachRadii=10.0, kActionGu=150.0, kNearbyGu=900.0, kBystanderGu=400.0, kHullClearance=1.02, kWatchdogS=0.6, kWatchdogMinFill=0.035, kTorpHoldS=1.8, kStarScaleRefDeg=30.0, kDofFocusTauS=0.35, kDofRampS=0.25, kDofNearStrength=1.0, kDofMaxRadiusFrac=0.006, kDofNearSharpFrac=0.5, kDofNearFullFrac=0.2`, plus the per-shot fit margins, FOV limits and validity multipliers from spec §4.1 (named `k<Shot><What>`).

- [ ] **Step 1: Configure the worktree's build** (Global Constraints line); `uv sync`. Expected: configure succeeds.
- [ ] **Step 2: Write failing tests** in `framing_test.cc`:
  - `VisibleAspect.Ultrawide`: `visible_aspect(3840,1200)` ≈ 3.48 ± 0.01. `letterbox_cover(3840,1200) == kLetterboxMin`.
  - `VisibleAspect.Sixteen9`: `letterbox_cover(1920,1080)` ≈ `1 - (1920/2.39)/1080` ± 1e-6; `visible_aspect` ≈ 2.39.
  - `FitFov.HeightBinds`: one sphere r=10 at distance 100, aspect 1.0, margin 1.0: `2*atan(10/100)` ± 1e-6.
  - `FitFov.WidthBinds`: two spheres r=10 at ±200 lateral, distance 100, aspect 2.0: the fov is the one whose horizontal half-angle covers 210 lateral; it is greater than the height-only answer.
  - `FitFov.Clamps`: results never fall outside [lo, hi].
  - `FitFov.DegenerateFinite`: eye == look, radius 0, empty span: all return finite values within [lo, hi].
- [ ] **Step 3: Run** `cmake --build build --target camera_tests -j 8 && build/native/tests/camera/camera_tests`. Expected: FAIL (link or assertion).
- [ ] **Step 4: Implement** `framing.cc` by porting spike `set_view_aspect`, `_frame_fov` and `_fit_fov`; the aspect is passed explicitly (no global).
- [ ] **Step 5: Run** the same command. Expected: PASS.
- [ ] **Step 6: Commit** `feat(camera): dauntless_camera library, framing and tuning`.

### Task 2: Scene types, spring body, finishing

**Files:**
- Create: `scene_view.h`, `camera_pose.h`, `spring_body.h`, `finishing.h`, `src/spring_body.cc`, `src/finishing.cc`, `native/tests/camera/scene_fixtures.h`, `finishing_test.cc`

**Interfaces:**
- Produces:
```cpp
struct ShipView { int64_t id; Vec3 pos; Mat3 rot; Vec3 vel; double radius;
                  bool dying, dead, hidden; };            // Mat3 = std::array<Vec3,3> COLUMNS
struct TorpView { int64_t id; Vec3 pos, vel; int64_t target_id; };
struct SceneView {
  ShipView player; bool have_player = false;
  std::optional<int64_t> target_id;                       // player's live target
  std::vector<ShipView> others;                           // same set, within kNearbyGu, not hidden
  bool player_firing = false;                             // any player phaser bank firing
  std::vector<TorpView> player_torps;                     // in flight, source == player
  double aspect = 16.0/9.0;                               // visible aspect
  bool interactive = true;                                // CinematicWindow.IsInteractive()
};
struct DofRequest { bool on=false; double focus_gu=0, blend=0, near_sharp_gu=0, near_full_gu=0; };
struct CameraPose { Vec3 eye, look, up; double fov_y=0, roll=0;
                    DofRequest dof; bool cut=false; double time_scale=1.0;
                    std::optional<int64_t> subject; const char* shot="" ; };
class SpringBody { public: void reset(const Vec3& p);
  Vec3 step(const Vec3& goal, double dt, double omega, double zeta, double vmax); };
void clear_hulls(Vec3& eye, const SceneView& s);           // push out to kHullClearance*r of every hull
void apply_roll(CameraPose& p);                            // rotate up about (look-eye) by p.roll
class BlastBoom { public: void kick(const Vec3& at, double radius, const Vec3& eye);
  void step(double dt); double angle_rad() const; void reset(); };
```
- `scene_fixtures.h`: `ShipView ship(id, pos, fwd, radius)`, `SceneView cruise_scene()`, `combat_scene(dist)`, `crowd_scene(n, spread)`.

- [ ] **Step 1: Failing tests** in `finishing_test.cc`:
  - `ClearHulls.PushesOut`: eye inside a hull of r=10 ends exactly `kHullClearance*10` from its centre. An eye already outside is unchanged.
  - `ClearHulls.EveryHull`: an eye inside two overlapping hulls ends outside both.
  - `Boom.WithinReach`: a kick at 5 radii gives `angle_rad() > 0`, at most `kBoomMaxDeg` in radians.
  - `Boom.BeyondReach`: a kick at 11 radii gives 0.
  - `Boom.Decays`: after `kBoomTauS` the angle is `e^-1` of its start ± 2%.
  - `Boom.NoBlastNoShake`: a fresh boom stepped 10 s stays 0.
  - `Spring.Converges`: a goal 100 away is reached within 1% in 5 s at omega 0.9, zeta 0.6, and speed never exceeds vmax.
  - `Roll.KeepsOrthonormal`: after `apply_roll`, up is unit and ⟂ to the view direction.
- [ ] **Step 2: Run** `camera_tests --gtest_filter='ClearHulls.*:Boom.*:Spring.*:Roll.*'`. Expected: FAIL.
- [ ] **Step 3: Implement** by porting spike `_Body`, `_finish` (hull clearance, roll) and `_blasts`/`_kick`. Shake is the boom only (`HANDHELD_K=0` is gone, not ported).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(camera): scene view, spring body, finishing`.

### Task 3: Cruise and free shots

**Files:**
- Create: `shot.h`, `src/shots/cruise_shots.cc`, `native/tests/camera/cruise_shots_test.cc`

**Interfaces:**
- Produces:
```cpp
enum class ShotKind { Flyby, Underpass, Chase, Glide, Orbit, Ots, Reverse, Gunner,
                      Torpedo, Kill, Drone, Crossfire, Bystander, NearMiss, Establishing };
const char* shot_name(ShotKind);
class Shot { public: virtual ~Shot() = default;
  // nullopt = cannot hold (forces a cut)
  virtual std::optional<CameraPose> frame(const SceneView& s, double dt) = 0;
  virtual bool exempt_from_watchdog() const { return false; }
  virtual double time_scale() const { return 1.0; } };
// valid(): can this shot start now? (spike validity rules, §4.1)
bool shot_valid(ShotKind, const SceneView&);
std::unique_ptr<Shot> make_shot(ShotKind, const SceneView&, std::mt19937&,
                                std::optional<int64_t> subject = {});
```
- This task implements Flyby, Underpass, Chase, Glide, Orbit, Drone, NearMiss and Establishing. `make_shot` for the others returns nullptr until Tasks 4-5.

- [ ] **Step 1: Failing tests** (fixed seed 1234; each shot stepped 3 s at dt 1/60):
  - `CruiseShots.FillBand` (parameterised over the 8 kinds × aspects {16/9, 2.39, 3.48}): every frame's subject (player; establishing: the group) has an on-screen angular height ÷ fov in [0.45, 0.70] for single-subject shots, and in (0, 0.70] for establishing. Every frame's eye clears every hull (≥ `kHullClearance*r`). fov stays within that shot's limits.
  - `CruiseShots.EstablishingValidity`: `shot_valid(Establishing, crowd_scene(3, 100))` is true; `crowd_scene(2,100)` is false; `crowd_scene(3, 200)` is false.
  - `CruiseShots.DroneFramesBoth`: in `combat_scene(dist < 30(r+r_t))` both ships are inside the frame.
  - `CruiseShots.DegenerateInputsStayFinite`: player radius 0, zero velocity, no others. Every kind that is valid returns finite eye/look/up/fov.
- [ ] **Step 2: Run** `camera_tests --gtest_filter='CruiseShots.*'`. Expected: FAIL.
- [ ] **Step 3: Implement** by porting `FlybyShot`, `UnderpassShot`, `ChaseShot`, `GlideShot`, `OrbitShot`, `DroneShot`, `NearMissShot`, `EstablishingShot` and `_action_frame`. Draw from the passed `mt19937` in the spike's draw order. Read margins and FOV limits from `cinematic_tuning.h`.
- [ ] **Step 4: Run.** Expected: PASS. If a spike shot measures outside the band at 3.48, stop and report it (the spike's measured band is the acceptance criterion). Do not retune silently.
- [ ] **Step 5: Commit** `feat(camera): cruise and free-floating shots`.

### Task 4: Combat shots

**Files:**
- Create: `src/shots/combat_shots.cc`, `native/tests/camera/combat_shots_test.cc`

**Interfaces:**
- Consumes: Task 3's `Shot`, `make_shot`, `shot_valid`.
- Produces: Ots, Reverse, Gunner, Crossfire and Bystander via `make_shot`. Ots, Reverse and Bystander set `CameraPose::dof.on = true` and `dof.focus_gu` = distance to their subject. Others set `dof.on = false`.

- [ ] **Step 1: Failing tests:**
  - `CombatShots.FillBand`: as Task 3, for the 5 kinds, aspects {16/9, 2.39, 3.48}, on `combat_scene(dist)` with dist = 10(r+r_t). The subject is the target for ots/gunner, the player for reverse, and both for crossfire (in (0, 0.70]).
  - `CombatShots.OtsValidity`: valid when 4r < dist < 25(r+r_t); invalid at 3r and at 26(r+r_t).
  - `CombatShots.CrossfireValidity`: invalid at dist ≥ 25(r+r_t).
  - `CombatShots.BystanderNeedsThirdShip`: invalid with no other ship within `kBystanderGu`; valid with one at 300 GU.
  - `CombatShots.DofOnlyForeground`: `dof.on` is true for ots/reverse/bystander only.
  - `CombatShots.SubjectGoneCannotHold`: remove the target from the scene; `frame()` returns nullopt for ots, reverse, gunner and crossfire.
- [ ] **Step 2: Run** `--gtest_filter='CombatShots.*'`. Expected: FAIL.
- [ ] **Step 3: Implement** by porting `OverShoulderShot`, `ReverseShot`, `GunnerShot` (crash zoom), `CrossfireShot` and `BystanderShot`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(camera): combat shots`.

### Task 5: Torpedo and kill shots

**Files:**
- Create: `src/shots/event_shots.cc`, `native/tests/camera/event_shots_test.cc`

**Interfaces:**
- Produces: Torpedo (subject = torpedo id; holds `kTorpHoldS` after the torpedo leaves `player_torps`, then nullopt) and Kill (subject = dying ship id). Both have `exempt_from_watchdog() == true`. Kill's `time_scale()` ramps 1 → `kSlowmoScale` → 1 as the spike's `KillShot.time_scale()` does, and returns 1.0 whenever `SceneView::interactive` is false (spec §4.6).

- [ ] **Step 1: Failing tests:**
  - `EventShots.TorpedoRidesAndHolds`: the eye trails the torpedo while it is in flight. After it disappears the shot holds for `kTorpHoldS` ± 1 frame, then returns nullopt.
  - `EventShots.KillDollyZoom`: the start distance is 7·v·r and the end 2.4·v·r (the spike's definition of v). The start fov is 18°. The subject's on-screen height stays within ±10% across the dolly.
  - `EventShots.KillTimeScaleRamp`: the minimum over the shot == `kSlowmoScale` ± 1e-6, and the value at shot end is 1.0.
  - `EventShots.KillNoSlowmoWhenScripted`: with `interactive=false`, `time_scale()` == 1.0 on every frame.
- [ ] **Step 2: Run** `--gtest_filter='EventShots.*'`. Expected: FAIL.
- [ ] **Step 3: Implement** by porting `TorpedoShot` and `KillShot`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(camera): torpedo and kill shots`.

### Task 6: The director

**Files:**
- Create: `cinematic_director.h`, `src/cinematic_director.cc`, `native/tests/camera/director_test.cc`

**Interfaces:**
- Consumes: Tasks 2-5.
- Produces:
```cpp
class CinematicDirector {
 public:
  explicit CinematicDirector(uint32_t seed);
  // real_dt: unscaled, unpaused real time (0 while paused). nullopt: no player.
  std::optional<CameraPose> update(const SceneView& s, double real_dt);
  void next_shot();          // F1 again
  void stop();               // left cinematic: next update starts fresh
  void reset(uint32_t seed); // mission swap
  double time_scale() const; // 1.0 unless the kill shot is slowing the game
  const char* current_shot() const;
};
```
- Owns: shot timer (uniform in [`kShotMinS`, `kShotMaxS`]); weight tables (spec §4.2, exact numbers); no immediate repeat; and interrupts in order: (1) the current shot cannot hold → cut; (2) a ship in `others` newly `dying` within `kKillRangeGu` → Kill; (3) a new id in `player_torps` → Torpedo with chance `kTorpCutChance`, at most once per `kTorpCooldownS`; (4) `player_firing` rising edge → a combat cut with chance `kFireCutChance`; (5) `next_shot()`. It also owns the watchdog (`kWatchdogS`, `kWatchdogMinFill`, exempt shots skipped). Blasts are detected by diffing consecutive SceneViews: a ship turning `dying`, a ship turning `dead`, a torpedo id gone. Each kicks `BlastBoom` at its position and radius (torpedo radius: the spike's). Finishing order follows the spike's `_finish`. DOF easing: a focus pull with tau `kDofFocusTauS` and an engage/release ramp of `kDofRampS` on `blend`. `near_sharp_gu = kDofNearSharpFrac·focus` and `near_full_gu = kDofNearFullFrac·focus`. `cut=true` on the frame a shot starts. In developer builds the host logs; the core does not print.

- [ ] **Step 1: Failing tests** (seed fixed):
  - `Director.CutTiming`: over 600 s of `cruise_scene`, every shot lasts within [4.5, 8.0] s (except interrupts), and no shot follows itself.
  - `Director.CruiseWeights` / `CombatWeights`: over 2000 cuts, each kind's frequency is within ±3 percentage points of its weight share (cruise, combat, and parked tables).
  - `Director.LostSubjectCutsSameFrame`: drop the target during ots. That frame's pose is a new shot (`cut=true`) whose subject is not the dropped id.
  - `Director.KillInRange` / `KillOutOfRange`: a ship turning dying at 800 GU gives `current_shot()=="kill"` on that frame; at 1000 GU it does not.
  - `Director.TorpedoChanceAndCooldown`: 4000 launches spaced 1 s give a torpedo cut on 25% ± 3 of eligible launches, and never two torpedo cuts within 25 s.
  - `Director.FireCutChance`: firing rising edges cut with frequency 45% ± 3.
  - `Director.NextShot`: `next_shot()` gives `cut=true` on the next update.
  - `Director.Watchdog`: a subject held off-frame for 0.59 s gives no cut; for 0.61 s it gives a cut. Torpedo and kill shots never cut by the watchdog.
  - `Director.BlastJoltOnlyNear`: a ship turning dead at 5 radii from the eye rolls the pose's up vector; at 20 radii it does not. Without blasts there is zero frame-to-frame jitter beyond the shot's own motion (pose equals the shot's unfinished pose plus clearance and roll).
  - `Director.PauseFreezes`: `real_dt=0` returns an identical pose and an unchanged `time_scale()`.
  - `Director.StopRestoresTimeScale`: `stop()` during a kill sets `time_scale()` to 1.0, and the next update starts a fresh, non-kill shot.
  - `Director.DofEasing`: the focus moves 63% ± 3 of a step in `kDofFocusTauS`. Blend ramps 0→1 over `kDofRampS` on an ots cut and 1→0 on a cut to drone. far blur is not represented (always off at the adapter).
  - `Director.Deterministic`: two directors with the same seed and inputs produce identical pose streams.
- [ ] **Step 2: Run** `--gtest_filter='Director.*'`. Expected: FAIL.
- [ ] **Step 3: Implement** by porting `CinematicDirectorMode.Update/_direct/_watch_subject/_blasts/_kick/_finish` and the spike's weighted pick.
- [ ] **Step 4: Run** all `camera_tests`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(camera): cinematic director`.

### Task 7: Renderer: long-lens stars and DOF near-field bleed

**Files:**
- Modify: `native/src/renderer/shaders/backdrop.frag` (`uniform float u_star_scale;` and `smoothstep(0.6*u_star_scale, 0.0, d)` only; **not** the ×2 brightness), `native/src/renderer/backdrop_pass.cc`, `native/src/renderer/frame.cc`, `native/src/host/host_bindings.cc` (the sky bake decision near line 1972)
- Modify: `native/src/renderer/shaders/dof.frag` (near-field bleed behind `uniform int u_near_bleed;`), the DOF pass source that sets its uniforms, and `renderer::DofParams` or the `dauntless_dof` namespace (a `set_near_bleed(bool)` / `near_bleed()` pair)
- Test: `native/tests/renderer/backdrop_pass_test.cc`, `native/tests/renderer/dof_pass_test.cc`

**Interfaces:**
- Produces (C++, used by Task 8):
  - `dauntless_procedural_sky::set_star_scale(float)` / `star_scale()`. 1.0 means normal. Below 0.999 the sky draws per frame, not from the baked cubemap, using the bake's time.
  - `dauntless_dof::set_near_bleed(bool)` / `near_bleed()`, default **true**. Mark's §8.4 review decides whether Camera Realism High keeps it on; the director always sets it true while running.
- Port the spike's diff: `git -C .claude/worktrees/cinematic-camera diff 97b4b848b spike/cinematic-camera -- native/src/renderer native/src/host/host_bindings.cc`. Drop its `3.0*` brightness line (keep `1.5*`) and its standalone `procedural_sky_set_star_scale` binding (Task 8 owns the Python door).

- [ ] **Step 1: Failing tests:**
  - `BackdropPass.StarScaleShrinksCore`: a frame rendered at star scale 0.25 has a lit-pixel count per star below 0.5× the count at 1.0 (same seed, direct path).
  - `BackdropPass.LongLensSkipsBake`: star scale < 0.999 renders through the direct path (the existing test seam's path counter or flag). At 1.0 it uses the cubemap.
  - `DofPass.NearBleedSpreadsForeground`: a sharp background pixel next to a blurred near-field quad picks up foreground colour with bleed on, and stays unchanged with bleed off.
- [ ] **Step 2: Build and run** `cmake --build build --target renderer_tests -j 8 && build/native/tests/renderer/renderer_tests --gtest_filter='*Backdrop*:*Dof*:*Sky*'`. Expected: the new tests FAIL; the existing ones pass. (Hand-run gtests need `DAUNTLESS_GAME_DIR` set to the game path in `settings.json`.)
- [ ] **Step 3: Implement** the port.
- [ ] **Step 4: Run** the same. Expected: PASS (all filtered).
- [ ] **Step 5: Commit** `feat(renderer): long-lens star scale and DOF near-field bleed flag`.

### Task 8: Host adapter and the `cinematic` submodule

**Files:**
- Create: `native/src/host/cinematic_bindings.{h,cc}` (namespace `cinematic_bindings`, `void install(pybind11::module_& m)` called from `PYBIND11_MODULE` beside the other `*_bindings::install` calls)
- Modify: `native/src/host/CMakeLists.txt` (source + link `dauntless_camera`), `native/src/host/host_bindings.cc` (the install call), and a header exposing `interp_drawn_pose` if it is not already reachable (follow `render_host_state.h`'s pattern)
- Test: `tests/unit/test_cinematic_bindings.py` (new), `tests/unit/test_offmain_ratchet.py` (the submodule's functions)

**Interfaces:**
- Consumes: Task 6 `CinematicDirector`, Task 7 setters, `renderer::letterbox`, `dauntless_dof::{set_enabled,enabled,set_params}`, `dauntless_motion_blur::{set_enabled,enabled}`, `render_roster::entries()`, the combat mirror (`_dead _dying _hidden _containing_set o_radius _scale _velocity ship_target`, and phaser banks' `_firing` with `_parent_ship`), the K3 `TorpedoRow` table (`alive source vel target cset xform_index`), and `interp_drawn_pose(inst, alpha, out)`. Read `render_feed_bindings.cc` for how it walks the roster to instances and rows without a Python callout.
- Produces `_dauntless_host.cinematic` (a `def_submodule`):
```
frame(player, real_dt: float, alpha: float, interactive: bool, fb_w: int, fb_h: int)
    -> ((eye3, look3, up3, fov_y) | None)      # look is a POINT; set-local coords of the player's set
time_scale() -> float
next_shot() -> None
stop() -> None          # restores DOF enable+params, motion blur, star scale, near-bleed
reset() -> None         # stop() + director.reset(new seed)
letterbox_cover() -> float   # target cover while running, else 0.0
current_shot() -> str
set_enabled(on: bool) / enabled() -> bool   # the setting (Director vs Classic); default True
```
- `frame` builds a `SceneView`: `others` = ships in the player's containing set within `kNearbyGu`, not hidden. `target_id` = the `ship_target` handle when that row is alive and not dead. `player_firing` = any bank whose `_parent_ship` is the player with `_firing`. `player_torps` = alive K3 rows with `source` == the player. Positions come from drawn poses (interp, with `alpha`); torpedoes come from their transform-store row. Then it steps the director, and while running: DOF enabled with params (focus, blend, `kDofNearStrength`, far 0, far ceiling 0, `kDofMaxRadiusFrac`, near_sharp, near_full); motion blur off for the frame of a cut, then restored; star scale `min(1, fov/kStarScaleRefDeg)`; near bleed on. On its first running frame it saves what it overrides. `stop()` and the next `frame` that returns None restore it. A row-less or untracked player returns None. In developer mode it prints `[cine] cut -> <shot>` on each cut (`dauntless::is_developer_mode()`).
- Off-main: `frame next_shot stop reset set_enabled` refuse first. `time_scale letterbox_cover current_shot enabled` are reads.

- [ ] **Step 1: Failing tests** in `tests/unit/test_cinematic_bindings.py`. Use `tests/helpers/k1_fight`'s combat_stress scene (S = a ship, a target in range); the renderer state is read back through the existing getters (`dof_enabled`, `motion_blur_enabled`, `procedural_sky` star scale getter added in Task 7 if missing):
  - `test_frame_returns_pose_and_overrides_dof`: with DOF off before, `frame(...)` returns a 4-tuple, `dof_enabled()` is True, and `current_shot()` is one of the shot names.
  - `test_stop_restores_renderer`: after `stop()`, DOF enable, motion blur and star scale equal their pre-frame values.
  - `test_reset_restores_renderer`: same for `reset()`, and the next `frame` starts with `cut` (shot changes).
  - `test_no_player_returns_none`: `frame(None, ...)` returns None and leaves the renderer untouched.
  - `test_time_scale_one_when_idle`: `time_scale() == 1.0` before any frame and after `stop()`.
  - `test_letterbox_cover`: running at 3840x1200 gives `letterbox_cover() == 0.08` ± 1e-6; idle gives 0.0.
  - In `test_offmain_ratchet.py`: walk `_h.cinematic` too; `frame next_shot stop reset set_enabled` go in REFUSES with their shapes, and the reads go in ALLOWLIST with reasons.
- [ ] **Step 2: Build and run** `cmake --build build --target _dauntless_host dauntless -j 8 && .venv/bin/python -m pytest tests/unit/test_cinematic_bindings.py tests/unit/test_offmain_ratchet.py tests/unit/test_offmain_ratchet_types.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the adapter.
- [ ] **Step 4: Run** the same. Expected: PASS.
- [ ] **Step 5: Commit** `feat(host): cinematic adapter and _dauntless_host.cinematic`.

### Task 9: Python bridge

**Files:**
- Modify: `engine/host_loop.py` (`_active_cutscene_camera` ~8373; the exterior camera block ~13108-13470; `_pump_letterbox` ~2908; the accumulator ~10547; `reset_mission_state` ~7258), `engine/appc/bridge_set.py` (`AddModeHierarchy` ~515), `engine/renderer.py` (wrappers + `_REQUIRED_BINDINGS`)
- Test: `tests/host/test_cinematic_bridge.py` (new); keep green `tests/host/test_cutscene_camera_selection.py`, `tests/unit/test_cutscene_camera.py`, `tests/host/test_letterbox_pump.py`, `tests/host/test_frame_rate_independence.py`, `tests/unit/test_renderer_binding_manifest.py`, `tests/unit/test_camera_mode_stack.py`, `tests/unit/test_dof_bindings.py`

**Interfaces:**
- Consumes: Task 8's submodule.
- Bridge lines, each with a comment `# BRIDGE (cinematic director, spec §6): removed when the camera stack goes native`:
  1. `_active_cutscene_camera`: in the cinematic branch, when the resolved player-camera mode is a `DropAndWatchMode`, a player exists and `cinematic.enabled()`, return `(_pcam, _CINE)`, where `_CINE` is a module sentinel. A live set camera still wins (it is checked first, unchanged). Script-started cinematic mode is included.
  2. Exterior block: when `_cc[1] is _CINE`, call `cinematic.frame(player, real_dt, _interp_alpha, interactive, fb_w, fb_h)`. `real_dt` = `_wall_dt` (0 when `pause.sim_frozen`); `interactive` = the cinematic window's `IsInteractive()`; fb size from `host_io.framebuffer_size()`. Use the returned `(eye, look, up, fov)` for `_push_space_camera`, `manual_aim.note_camera`, `_note_camera_eye` and `tick_audio` in place of the computed pose and `director.effective_fov_y_rad`. Skip `camera_shake.perturb` and the `_focus_solver`/`r.set_dof_params` block for that frame. If it returns None, fall back to BC's DropAndWatch mode for that frame. When the previous frame ran the director and this one does not, call `cinematic.stop()`.
  3. Accumulator: `_frame_dt = _frame_dt * _h.cinematic.time_scale()` right before `step_accumulator`.
  4. `_pump_letterbox`: while the director ran this frame, pass the snapshot `{"visible": True, "covered": cinematic.letterbox_cover(), "transition_s": 0.8}` (the snapshot keys `letterbox_snapshot()` returns).
  5. `reset_mission_state`: `cinematic.reset()`.
  6. `bridge_set.AddModeHierarchy`: when parent is `"InvalidCinematic"`, child is `"DropAndWatch"` and the existing edge is already `"DropAndWatch"`, call `cinematic.next_shot()`.
- `engine/renderer.py`: `cinematic_enabled()` / `set_cinematic_enabled(on)` wrappers, with the binding names in `_REQUIRED_BINDINGS`.

- [ ] **Step 1: Failing tests** in `tests/host/test_cinematic_bridge.py`, in the style of `test_cutscene_camera_selection.py`'s fakes:
  - `test_f9_selects_director`: cinematic active, DropAndWatch resolved, player present → `_active_cutscene_camera()[1] is _CINE`.
  - `test_set_camera_wins`: a live set camera → its mode, not `_CINE`.
  - `test_classic_setting_keeps_dropandwatch`: `cinematic.set_enabled(False)` → the DropAndWatch mode.
  - `test_script_started_cinematic_gets_director_non_interactive`: `StartCinematicMode(None, 0)` → `_CINE`, and the exterior block passes `interactive=False` (spy on `cinematic.frame`).
  - `test_f1_again_requests_next_shot`: two `AddModeHierarchy("InvalidCinematic","DropAndWatch")` calls → `next_shot` called once.
  - `test_time_scale_scales_frame_dt`: monkeypatch `time_scale` to 0.5 → the accumulator receives half the frame dt.
  - `test_mission_swap_resets_director`: `reset_mission_state()` calls `cinematic.reset()`.
  - `test_leaving_cinematic_stops`: a frame with `_CINE` then one without → `stop()` called once.
  - `test_pose_feeds_audio_and_aim`: the pose `frame` returns reaches `manual_aim.note_camera` and `tick_audio`'s `camera_position`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/host/test_cinematic_bridge.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the six lines and the wrappers.
- [ ] **Step 4: Run** the new file plus the seven files listed above and the tree guards. Expected: PASS.
- [ ] **Step 5: Commit** `feat(cinematic): host loop bridge`.

### Task 10: Setting and Configuration row

**Files:**
- Modify: `engine/settings_store.py` (a `Setting("cinematic_director", "graphics", "cinematic_director_on", bool, lambda c: c.r.cinematic_enabled(), lambda c, v: c.r.set_cinematic_enabled(v), reset_default=True)` beside `camera_shake`), `engine/ui/configuration_panel.py` (the `camera_shake` pattern: field, setter arg, action `toggle:cinematic_director`, focus order lists at ~855/~867), `native/assets/ui-cef/js/configuration_panel.js` (`CP_GRAPHICS_TRAILING` gains `['cinematic_director', 'Cinematic Director']`), `engine/host_loop.py` (pass `set_cinematic_director=r.set_cinematic_enabled` at ~12167)
- Test: `tests/unit/test_settings_store.py`, `tests/unit/test_configuration_panel.py`

**Interfaces:**
- The row label is **Cinematic Director**: On = director (default), Off = BC's original. Its hint: "Cinematic view (F9) cuts between shots of the action. Off: the original Bridge Commander view."

- [ ] **Step 1: Failing tests:**
  - `test_settings_store.py`: `cinematic_director` defaults True, round-trips False through save/load, and an absent key reads True with no migration.
  - `test_configuration_panel.py`: the row is present in the snapshot, `toggle:cinematic_director` flips it and calls the setter, and the JS/Python focus orders still match (`test_js_graphics_focusables_match_python`).
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/unit/test_settings_store.py tests/unit/test_configuration_panel.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Bump `settings_store`'s version only if its header comment's rules require one for a new key (they do not for an additive key with a default; check).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(settings): Cinematic Director toggle`.

### Task 11: Docs, A/B, live check

**Files:**
- Modify: `CLAUDE.md` (one Key-reference row: "Cinematic director — native camera system stage 1"; paths, the six bridge lines, the Director/Classic toggle, ⚠️ slow motion only when interactive, ⚠️ RNG private)

- [ ] **Step 1:** Add the CLAUDE.md row and run `.venv/bin/python -m pytest tests/docs -q`. Expected: PASS. Commit `docs: cinematic director row`.
- [ ] **Step 2: Golden A/B** with the director off by construction (no F9): `tools/golden_ab.py` against `release/0.4` 2a582ea4f, following its usage text. Expected: 11/11 identical. Record the result in the commit message of the next step, or report a difference and stop.
- [ ] **Step 3: DOF near-bleed render A/B for Mark.** Produce before/after screenshots at Camera Realism High outside cinematic mode, with bleed on vs off (`dauntless_dof::set_near_bleed`). ⛔ This needs a game run, so ask Mark first and let him choose the scene. Record his verdict. If he says no, set Camera Realism High to bleed off (the director still forces it on) and add a test pinning that.
- [ ] **Step 4: Live check by Mark** (spec §8.5): cruise, a Quick Battle fight, torpedo runs, a kill, pause mid-shot, the toggle Off, a mission swap while cinematic, a failed-mission fade (script-started, no slow motion), on his 3840x1200 display. Give him the plain launch command for this worktree's build; do not launch it yourself.
- [ ] **Step 5:** After Mark's OK, and only when he says merge: run the merge gate once (`scripts/gate_merge.sh`), then `--no-ff` merge to `release/0.4`.
