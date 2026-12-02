# Motion law — how a ship's speed, course and turn rate move

Contributed by **jmanyc** (PR #14), who measured the original `stbc.exe` and
ported the law. It was then finished on main (2026-11-06). Kernel M
(`native/src/combat/src/motion_step.cc`) flies every ship by this law. Its
reference is the Python per-ship step `_step_ship_motion` and the drift
step (deleted from the engine in native App layer Stage 3e Task 11; their
frozen copy, `tests/helpers/oracle_motion.py`, was recorded and deleted by
C runtime phase 2 hygiene slice 2.8): the motion differentials (the
40-seed one included) and the golden `motion_branches` scene hold the
kernel to the recorded Python answers bit for bit
(`tests/fixtures/motion_kernel_vectors.json.gz`,
`golden_motion_branches_vectors.json.gz`). Since C
runtime phase 2 Task 14 the law has ONE implementation, kernel M's own
(`motion_step.h` `motion_law`: `step_vector_velocity`, `law_step_vector`,
`effective_motion`, the stored turn goal's `steer_turn_goal`), which three
callers share: the motion stage, the SDK's ShipClass motion API (SetSpeed,
SetImpulse, SetVelocity, CompleteStop, TurnDirectionsToDirections and the
TurnToward*: C methods, `native/src/host/ship_motion_native.cc`; a turn
steers the goal once and returns (|primary| + |roll|) / the live
MaxAngularVelocity from the steer's own angles) and the player's helm
(`_PlayerControl.apply` -> `_dauntless_host.helm_fly`, per frame; the key
reading, the AI hand-off, the dash and the tunnel override stay Python).
The Python law (the deleted `engine/appc/ship_motion.py`) and the Python
steer were frozen until hygiene slice 2.8 recorded them as those vectors
(the pod walks' too: `impulse_vectors.json.gz`); the stage's driver (`tick_all_ship_motion`,
`tick_tractors`) is `engine/appc/native_motion.py`'s. The contracts
`p2_ship_motion_api` and `p2_helm` pin the API and the helm. A unit test
steps one ship by kernel M through `tests/helpers/motion_stage.py`. Since Stage 3c (our design) C++ owns
the fields the kernel writes (`_current_speed`, `_velocity`,
`_current_angular_velocity`, `_drift_velocity`, `_motion_vel`,
`_acceleration`, the setpoint and its fraction, `_turn_goal_owns_setpoint`);
since C runtime phase 2 they are members of the ship's native record
(`native/src/host/ship_motion_native.h`, THE MOTION STATE), read and written
only by C methods; a Python attribute of those names is a dead instance-dict
entry nothing reads (tests use `tests/helpers/ship_members.py`). A ship with no
mirror row, or whose impulse engine, a pod, or a ref the impulse fractions
read (a `_parent_subsystem`, `_parent_ship` or `_property`) has no row, is
refused: it is not moved this tick and is counted in
`native_motion.counts()["motion_refusals"]` (`no_row`, `dropped_ref`). There
is no Python motion row since Stage 3e. Only a test that forgets a row, or
a ship holding an unnamed ref, reaches this; the stock scenes read 0.

Evidence tiers: **measured** = measured on the original through
stbc-oracle (per PR #14: the `motion_*`, `turnto`, `impulse_matrix` and
`probe_acc` runs). **Designed** = our choice, not recovered from BC.

## Linear: the law acts on the velocity vector (measured)

Each tick the velocity moves toward `forward × target speed` by
`min(MaxAccel, |gap| / tau) · dt`, with tau = 1 s (`BC_IMPULSE_TAU`). On a
straight line this is the old speed ramp. In a turn the course lags the nose
and the speed bleeds off. Turning at half impulse, the slide settles at
atan(w·tau) = 15.6-15.9°. At full impulse the cap binds: a Galaxy holds
MaxAccel / w = 1.5 / 0.28 = 5.36 GU/s (85%), with its course 32° off the
nose. The vector is stored on the ship as `_motion_vel = (vx, vy, vz, speed)`.
The AI integrator and the player's helm share it.

- **Speed orders** are fractions of the LIVE max speed (engine pods ×
  the Engines power slider). An AI Galaxy at Engines 125% reaches
  7.875 = 1.25 × 6.3 GU/s. (measured)
- **Reverse** is impulse 2 of 9, backwards (it was 1/4). (measured)
- A ship with no authored limits still snaps to its target speed. A ship
  whose live accel is 0 still closes at gap / tau. (designed, unchanged)

**The re-seed contract (designed).** The stored vector is trusted only while
`_current_speed` is bit-identical to `_motion_vel[3]`. Any code that writes
`_current_speed` directly (warp exit, a dash stop, drift, tests) breaks that
match, and the vector is re-seeded along the nose. A writer that must keep
the vector has to write both. None does today.

Code that moves a ship without the law and without writing `_current_speed`
must drop the vector instead (in C, on the record: a Python
`ship._motion_vel = None` writes a dead dict entry and drops nothing), or the law resumes the
course flown before it. Every in-system warp end does
(the flight's end, C since C runtime phase 2 Task 15: `travel_native.h`
`end_in_system_warp`, AI flights and dashes alike), so does a set-to-set
arrival (`warp._PlacePlayerAction` through `warp_arrive_at_rest`), and so do
the helm's warp burst and dash branches (`motion_no_thrust(player, True)`). The warp-in slide
writes `_current_speed = 0`, so it needs nothing.

**The SDK's `SetVelocity` is a hard set of the law's vector.** SDK-forced:
BC's law acts on the velocity vector itself, so a script's hard stop
(`StopShip` "so the ship doesn't drift"; `DockWithStarbase.
SetupDockPositions`: `SetVelocity(0)`, then `PlaceObjectByName("Docking
Entry")` facing the bay) is where the next step starts. Before 2026-11-16
it wrote only `_velocity`, the law flew on along its stored vector, and
E1M1's first dock, pressed at speed, slid sideways off the bay axis and
through the station's wall. `ShipClass.SetVelocity` now writes
`_motion_vel = (vx, vy, vz, _current_speed)`, so the law trusts the written
vector. Our design, three parts:

- The speed record `_current_speed` is left alone. `[3]` copies it so the
  vector is trusted, and the law's next step re-derives the speed from the
  written vector. So a setpoint-less drifter (`drift_step` flies its
  `_velocity`, never the law) keeps its speed record, as before. The
  alternative (`_current_speed = ±|v|`, signed by the nose) was A/B'd. It
  moved only the golden `motion_branches` drifters' `_current_speed`
  (0 → 1.118 on every tick); positions and velocities were identical.
- A write that already is the law's own start changes nothing, bit for
  bit. That is the trusted `_motion_vel[:3]`, or zero for a ship with no
  trusted vector and speed 0, which the law would re-seed at rest anyway.
- The engine's own velocity publishes never go through it. That covers the
  helm, warp flights and their ends, dashes, the set-to-set arrival, the
  warp-in hold, rock pieces and promotions (and the deleted frozen
  oracle's drift and law publishes, while it existed). They use `PhysicsObjectClass._publish_velocity`, which
  writes `_velocity` only, as kernel M does natively. Those paths keep or
  drop the law's state on purpose.

**The hand-flown player (our design, 2026-11-16 round 2).** The helm
(`_PlayerControl`) flies the player with its OWN speed. After every step
it flies (the law branch, and its engines-out drift), it writes that
speed onto the ship's record, `player._current_speed`. Kernel M keeps the
same record for every ship it flies. So for the player too the record
equals `_motion_vel[3]`, and `SetVelocity`'s trust test reads a live
value:

- A hard stop lands whatever the frame order, before or after the helm's
  manual-to-AI hand-off (`_sync_ship_integrator_from_control`).
- A script's push on a hand-flown player, parked or moving, is where the
  helm's next step starts.
- Behaviour change: the SDK's `GetImpulse` / `IsReverse` now read the
  hand-flown player live, where they read a stale record before.

What is pinned, and where:

- Both frame orders, on kernel M (until hygiene slice 2.8 on the frozen
  oracle too): the hard stop
  is applied after `SetAI`, both before and after the helm's next
  `apply()`.
- The push on a moving hand-flown player.
- The record staying equal to the helm's speed.

All in `tests/unit/test_set_velocity_reseeds_law.py`. Also
`tests/host/test_e1m1_dock_at_speed.py`: a real E1M1 dock at full impulse,
pressed between frames, flies the from-rest path.

Not covered: the helm's own engines-out drift snapshot
(`_PlayerControl._drift_velocity`) ignores a push on a hand-flown player
with every pod out (open).

**Every impulse pod out (SDK-forced).** A ship with every pod out flies
its frozen drift snapshot (`_drift_velocity`), not the law. `SetVelocity`
replaces a standing snapshot with the written vector, in the record (its C
method), so kernel M drifts on it (as the deleted oracle did). E2M1's tractor
push on the disabled-engines Karoon is one case. A snapshot is never
CREATED by `SetVelocity`: a powered ship's next step would read it as
"engines back" and re-seed its speed from it. Gap: a push in the same
tick the last pod goes out, before the first drift step takes the
snapshot, is lost. That step snapshots the nose at `_current_speed`.

Taking the helm from the AI (`_PlayerControl._sync_control_from_ship`)
resumes the vector's own speed, `_motion_vel[3]`, so the vector stays
trusted and a ship taken over mid-turn keeps its course lag. With no vector
standing it falls back to the velocity on the nose. Tests:
`tests/unit/test_motion_vector_reseed.py`.

## Angular: the same law on the rate vector (measured)

The turn rate moves toward its setpoint capped at MaxAngularAccel, then with
tau = 1 s. Every axis reaches 50 / 90 / 99% of the rate at 1.15 / 2.75 /
5.05 s. Before, it was a linear ramp that hit the cap at 2 s. Two or three
held turn keys are unitized as BC's `TurnShip` does (1/√2, 1/√3 per axis).
`SetTargetAngularVelocityFraction` is a fraction of the live max rate.

The law is asymptotic: below the cap each tick closes 1/60 of the gap, so a
rate easing to zero never lands on exactly zero until it underflows. A
Galaxy stopping from 0.28 rad/s is at ~3e-14 rad/s after 30 s and reaches
exact zero only after 22,123 ticks (~6 minutes). (The linear law is the
same: a speed easing onto its target closes geometrically.) Consequences:
`_integrate_rotation` runs every tick for any ship that turned in the last
~6 minutes, rotating it by a vanishing amount, and `GetAngularVelocityTG`'s
fall-back to the base field (below) rarely fires for a ship that has ever
turned. The law is left as it is.

## Turn goals (measured)

`TurnTowardLocation` / `TurnTowardOrientation` / the `TurnDirections…`
calls store a goal. It is re-planned every tick, and a point goal is
re-aimed as the ship moves. The remaining turn is the single rotation that
takes the current (forward, up) frame onto the goal frame. It is never more
than π. An about-face turns about the ship's own up axis. The plan is BC's
cubic: from rest, +A falling linearly to −A over tau = √(6θ / A), where
A = live MaxAngularAccel. A Galaxy turns 45 / 90 / 180° in 6.3 / 8.9 /
12.5 s. It peaks **past** its MaxAngularVelocity (0.37 rad/s on the
about-face, against a max of 0.28), and the plan does not cap it. This matched
within 1% on every run. Any other angular command ends the goal.
`CompleteStop` clears it too. Kernel M steers stored goals itself, only while the goal owns the setpoint
(`_turn_goal_owns_setpoint`); a case it cannot hold is a counted refusal
(`motion_refusals`), and the golden fights assert none occur.

## Warp-in mode: the slide holds the ship, kernel M skips it (designed)

A ship arriving by warp-in (`loadspacehelper.CreateShip(..., 1)`, warp-in
spec 6.1) is not flown by the law for the 2.0 s of its slide: its pose is the
slide's. Since native App layer Stage 4d Task 5 the slide and the dewarp
transition after it are a native step, `native/src/combat/src/warp_in_step.cc`
(kernel M's library, directory-wide `-ffp-contract=off`), run by
`warp_state.tick_warp_states` at `gl.warp_states`, before `gl.motion`, over
the `warp_active` roster; its own binding (not folded into the motion stage:
shuttles, wings and the warp-in flash read arrival in between). It is a
bit-exact port of `step_dewarp_drive` (with `_hold_ship`, `_end_dewarp_drive`)
then `tick_transition`, whose frozen copy's runs are recorded test vectors
(`tests/fixtures/environment_step_vectors.json.gz`, held by
`tests/unit/test_stage4d_warp_state_step.py`, the 1/60 landing included). Per tick:

- **The slide**: `elapsed += dt`; at `elapsed >= 2.0 - 1e-9` the ship is
  held at the placement and the slide ends, else at the smoothstep lerp
  `a + (b - a) * k`, `k = t*t*(3 - 2t)`, `t = elapsed / 2`.
- **The hold** writes the law's own fields so it resumes cleanly: the store
  pose, `_velocity` 0, `_angular_velocity` 0 with `_angular_space` WORLD (the
  presence flag set), `_current_speed` 0, `_current_angular_velocity` 0. The
  re-seed contract above needs nothing more (`_current_speed` is written).
- **Kernel M does not fly an arriving ship**: the row's `arriving` flag
  (`warp_state.is_arriving`) gives it `_no_thrust` and returns
  (`motion_step.cc`), so the law never fights the slide.
- **Refusals (R4)**: a row-less ship, an unnamed ref, an unwritable pose
  (Rulings OVR-1 and OVR-3 retired R5: the warp engine's own members, the
  ship's warp-engine lookup and the parent's hold and guard methods are the
  step's C bodies, whatever a class overrides or a patch assigns): nothing
  of that ship is written this tick (counted, `native_motion.counts()
  ["warp_refusals"]`). A parent whose own warp-engine slot is unnamed (-2) or
  freed refuses the slide's END: the slide never lands, every later landing
  tick refuses again, and the ship stays held where the last step put it.
- **Before `native_combat.configure`** there are no rows, so no slide
  advances (the mirror has no switch). In play warps only run after configure.
- A slide's native end writes the warp engine's `_placement` -1 with no
  Python; back under the GIL the step drops its `_placement_keep` (the
  referent the record cannot name) for each such ship, in roster order
  (`warp_state_bindings.cc`, the warp-states driver; T20 slice 20-Xa fix
  round 1).

## Acceleration is the controller's output (designed — Mark, 2026-11-06)

`GetAccelerationTG` returns what the law commanded this tick:
`(v − v0) / dt`, where v0 is the vector it stepped from (after any
re-seed). It reports zeros whenever the law does not fly the ship: immobile,
a warp flight or warp-in arrival, drift with no setpoint, engines-out drift.
The manually flown player reports its helm's value, and zeros on the helm's
warp, dash and dead-engine exits.

SDK readers (every call site in `Build/scripts`, outside `App.py`), all
feeding `GetPredictedPosition(location, velocity, acceleration, t)`:

| Reader | Use |
|---|---|
| `AI/Preprocessors.py:748` `FireScript.PredictTargetLocation` | the target's lead for weapon fire (torpedoes) |
| `AI/Preprocessors.py:1729` `AvoidObstacles.TestCourseOverride` | its OWN predicted position, for the collision check |
| `AI/PlainAI/Intercept.py:132` | the target's predicted position |
| `AI/PlainAI/Ram.py:99` | the target's predicted position |
| `AI/PlainAI/StationaryAttack.py:87` | the target's predicted position |
| `AI/PlainAI/TorpedoRun.py:143` | the target's predicted position |
| `AI/PlainAI/EvilShuttleDocking.py:96` | the target's predicted position |

Why: a before/after dv/dt turned every direct velocity write (warp drop-out,
dash stop) into a one-tick spike of v / dt. That spike fed FireScript's
`0.5·a·t²` torpedo lead and Intercept's prediction. A community
reverse-engineering comment on GitHub issue #9 says BC's impulse update
computes `accel = clamp(target − v, MaxAccel)` and integrates it. That is
community RE, not verified by us. Sideways acceleration in a turn is real:
measured up to ~1.9 GU/s² (`probe_acc`). With the old constant zero, the
AI fired 21-32% more torpedoes than the original (measured).

## `ShipClass.GetAngularVelocityTG` / `GetAngularVelocity` (designed, on a measured fact)

These now return the live controller rate, `_current_angular_velocity`:
world space from the TG call, body space for `DIRECTION_MODEL_SPACE`. They
used to return the base field, which is never written for a ship, so it read
0 in the middle of a turn. A ship with no controller rate (a drifter, a
rock) still reads the base field. The original reports the live rate
(stbc-oracle telemetry `w`): that fact is measured. Overriding these calls
on `ShipClass` to serve it, and the fall-back to the base field, are our
design. Callers:

| Caller | Wants the live rate? |
|---|---|
| SDK (`Build/scripts`) | none outside `App.py` |
| `engine/appc/camera_modes.py:_target_angular_velocity` (drop-and-watch camera) | yes, this is why the change was made |
| `engine/ui/ai_inspector_model.py` (dev AI inspector) | yes, it shows what the ship is doing |
| `engine/compat/fx_api/NanoFX_ScriptActions.py` (mod death spin kick) | yes: the kick starts from the current spin. Watch item: it then calls `SetAngularVelocity`, which writes the base field, and a ship still holding a controller rate keeps reporting that rate instead |

## Live-check list

None of this has been seen in a live game yet. Things to watch for:

- **Intercept can end its approach speeding up again.** Under the vector law
  a hostile about-faces at speed, brakes, then may pick speed up again to
  finish the approach (the intercept smoke test now checks the slowdown
  after the warp, not the final speed).
- **Shuttles are slower for the first ~10 s of each circle.** The Tau Ceti
  dry-dock shuttles (`native/src/host/shuttle_native.cc`; `engine/systems/shuttle_service.py` binds it) run
  `CircleObject` at `SetCircleSpeed(0.4)` until the bearing has turned
  0.5 rad, so the lagging course does not slide them inside the band; then
  the default speed.
- **About-faces exceed MaxAngularVelocity** (0.37 rad/s against 0.28 on a
  Galaxy's 180°), as measured; it should look like a swing, not a glitch.
- **Reverse is impulse 2 of 9** (was 1/4).
- **The course lags the nose in turns** (32° at full impulse on a Galaxy)
  and the speed bleeds to 85%.
- **Taking the conn mid-turn** keeps the lag: no snap of the course onto
  the nose.

## Open questions needing BC evidence

- **Does `SetImpulse` fix its speed at order time?** We resolve the
  fraction against the live max speed (pods × Engines slider) when the
  order is given; a later slider change does not reach a standing order
  until the AI re-issues it. BC may read the slider live.
- **Engines-out drift direction.** When every pod dies, the drift
  snapshot is the commanded direction (the nose) × the current speed, not
  the stored velocity vector, so a ship turning when its engines die
  drifts along its nose rather than its course. Which BC does is unknown.

## Known gaps

- K1's native pulse-weapon lead still uses a zero target acceleration
  (`native/src/combat/src/weapon_geometry.cc:350`).
- Tractors and collisions still don't act on the one velocity vector
  (the other half of issue #9).
- A helm AI that is installed but has not yet written a setpoint leaves
  the player's previous acceleration in place.
- A ship that already HAS an AI installed (its tree wrote a setpoint at
  some earlier point, from ordinary combat maneuvering) takes the ramp
  path even after its script fires a bare `SetVelocity` /
  `SetAngularVelocity`: the ramp overwrites `_velocity` from its own
  commanded speed every tick, so the scripted velocity is silently
  ignored. Only a setpoint-less ship drifts on it. E8M2's disabled Matan
  (`DisableMatan`), E7M2's JonKa, E8M1's Galor and E2M1's Karoon are all
  this case.
