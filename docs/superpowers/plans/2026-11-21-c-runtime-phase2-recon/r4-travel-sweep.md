# R4 recon: Track 6 (travel and articulation) + the outside-writers sweep

Worktree `native-app-stage0`, branch `ws/native-objects` @ `dd64a3580`. Read-only.
Labels: **[code]** = code-read, file:line; **[meas]** = a command I ran (shown or
named); **[inf]** = inferred. SDK paths are relative to the BC SDK's
`Build/scripts`. Scripts and raw output for the sweep (§B) are in
`scratchpad/p2-recon/r4/` (`sweep.py`, `filt.py`, `classify.py`, `adds.py`,
`rows2.json`, `real.json`, `real.txt`).

---

## Part A. Track 6 inventory

### A0. Cadences at a glance

| Piece | Entry | Cadence | dt | Native today |
|---|---|---|---|---|
| In-system warp flight (AI + dash flight) | kernel M stops `WARP_ROW` -> `warp_flight.step(ship, dt)` `native_motion.py:287` | per GameLoop tick, per warping ship | `TICK_DELTA` | stop only (`motion_step.cc:491-492`) |
| Warp path planner | `plan_path` from `warp_flight.py:410,549`, `dash.py:263` | per AI (re)plan (R8: target moved > max(1000 GU, 5 %)) and per Set Course press | n/a | none |
| Dash | `dash.tick(player, _player_dt)` `host_loop.py:11395` (sim.travel, after the frame-end boundary); headless `tests/helpers/headless_mission.py:87` | per FRAME, player only | wall-clamped `_player_dt` (`host_loop.py:10815`) | none |
| Helm motion law | `_apply_input` -> `_PlayerControl.apply` `host_loop.py:8374/8377`, called at frame start `host_loop.py:11039` | per FRAME (before tick 0), player only | `_player_dt` | none (kernel M skips the setpoint-less player, `motion_step.h` step 5) |
| Tunnel warp ship pose | `_warp_apply_turn` + `player_control._warp_speed_override` `host_loop.py:13979-13991` (scene push), consumed by `_PlayerControl.apply` warp branch `host_loop.py:2647-2659` next frame | per FRAME while `warp_vfx` active | `_player_dt` | none |
| Warp states (slide + dewarp transition) | `warp_state.tick_warp_states` `engine/core/loop.py:108` -> `combat_warp_states_step` | per tick | `TICK_DELTA` | **native** (`warp_in_step.cc`, 298 lines) |
| Warp-in flash table | `warp_in_flash.advance` `loop.py:115-116` | per tick | | **native** (`vfx_bindings.cc:583-602`) |
| Articulation step | subsystem stage last piece | per tick | | **native** (`articulation_step.cc`, 411 lines) |
| Articulation after-walk | `native_subsystems._after_walk:307` -> `native_combat.art_after_step:8468` + `pose_sink.notify` | per tick, per ship whose pose moved | | Python |
| Part-slot resolution | `native_combat.resolve_stale_part_slots:7376` (called `:11043,:11177,:11522`) -> `_part_slot:7303` -> `part_severance.part_for_mount` | at step boundaries, stale ships only (~4x a tick scan, `:6981`) | | Python decides, C reads (`part_pose.h:14-17`) |
| Articulation queries | `part_transform_point/_vector`, `time_to_reach`, `posed_part_names`, `pose_for_part`, `leaf_for` | per call (mount positions: `subsystems.subsystem_world_position:61-87`, emitters, SPV) | | Python over native state reads (`native_combat.art_poses:4970`) |
| Nebula sensor fields | `nebula_runtime._scale_sensor:164` / `_restore_sensor:186` via effect-queue NEB_ENTER/EXIT/RESTORE delivery | per event | | tracker native (`combat_nebula_step`), save/restore Python |

### A1. In-system warp flight: `engine/appc/warp_flight.py` (572 lines) [code]

State: `WarpFlight` dataclass `:79-113` (Python object, NOT a family class), held on the ship in
`_insystem_warp_transit` = `native_combat.OwnedKeptPresence()` `ships.py:182` (the row holds the
presence flag `ObjectRow::_insystem_warp_transit` `mirror.h:240,782`; the object sits in
`__dict__["_insystem_warp_transit_keep"]`). Public fields: `target` (ship | `(point, end_dir)` |
None), `heading`, `speed_policy` ("ai"|"set_course"|"heading"), `exit_policy`
("keep_pre_warp"|"rest"|"engaged_impulse"), `engaged_speed`, `standoff_of` (a Python CALLABLE,
`dash._heading_standoffs:352` builds a closure over a dict), `drop_distance`, `ended_reason`,
`drop_point`. Private: `_obstacles, _path, _s, _plan_target, _speed, _last_dir, _straight,
_target_prev, _parts_hold, _held`.

| Function | Lines | What | Cadence | Writes on the ship |
|---|---|---|---|---|
| `to_system` / `to_local` / `_anchor` | 118-137 | set-local <-> system via `frames.frame_of_object(ship).anchor_gu` | per tick | - |
| `target_local` | 140-154 | target pos in ship's set frame via `frames.offset_between` (None = other frame) | per tick + `InSystemWarp` | - |
| `obstacles_for` | 157-179 | mapped set: `resolve.map_of(key).bodies` (name, position_gu, radius_gu); unmapped: `pSet.GetClassObjectList(Planet)` positions + `GetRadius()` | once per flight (cached `_obstacles`) | - |
| `_turn_toward` | 191-209 | rate-limited unit-vector turn (`AI_WARP_TURN_RATE_RAD_S = pi`) | per tick | - |
| `_face` | 212-225 | `AlignToVectors(fwd, up-kept)` | per tick | rotation (App method) |
| `_set_local` | 228-229 | `SetTranslateXYZ` | per tick | position |
| `_ai_speed` / `_policy_speed` | 232-248 | `ShipClass.IN_SYSTEM_WARP_SPEED_GUPS` (400, `ships.py:1012`); `set_course_speed`; `HEADING_DASH_GUPS` | per tick (memo `_speed`) | - |
| `_parts_time` | 253-266 | `articulation.time_to_reach(ship,"warp") + TICK_DELTA`, fail-open | at accept | - |
| `begin_ai_warp` | 269-279 | `_parts_hold`; `warp_state.set_state` WES_WARP_INITIATED or WES_WARPING | at `InSystemWarp` accept | warp engine `_warp_state` |
| `end_ai_warp` | 282-290 | "ai" flights: WES_NOT_WARPING | at end | warp engine `_warp_state` |
| `_finish` | 295-319 | exit policy -> `ship._current_speed`; `ship._end_in_system_warp(reason)`; `ship._publish_velocity`; `ship._warp_consumed = True` for "ai" | at end | `_current_speed`, `_velocity`, `_warp_consumed` |
| `step` | 324-350 | parts hold (`_held += dt`, returns False while held; then WES_WARPING); dispatch by target kind | per tick | |
| `_abort_if_target_gone` | 353-364 | target lost / other frame -> `_end_in_system_warp("aborted")`, `_warp_consumed` | per tick | |
| `_step_ship_target` | 367-427 | hysteresis straight/curve (`line_clear` comfort/hold), lead, R8 re-plan, pinned re-plan (`start_dir`), pivot | per tick | `_publish_velocity` |
| `_target_velocity` / `_lead_point` | 430-463 | finite-difference target velocity; quadratic intercept | per tick | - |
| `_straight_at_target` | 466-512 | old integrator arithmetic; land on drop edge -> `_finish` | per tick | position, `_velocity` |
| `_advance_along` | 515-542 | arc-length advance on `WarpPath` | per tick | position, rotation, `_velocity` |
| `_step_destination` | 545-553 | Set Course: plan once, advance | per tick | |
| `_step_heading` | 556-572 | heading dash: `drop_out(...)` look-ahead, else advance | per tick | |

Ship-side counterparts (ShipClass, `ships.py`) [code]: `InSystemWarp:1019-1098` (facing gate
`IN_SYSTEM_WARP_FACING_COS 0.985`, standoff `distance + target.GetRadius()`, `_warp_consumed`
latch in `__dict__` `:1058,1084`), `begin_warp_flight:1100-1104`, `_post_in_system_warp:1106-1120`
(TGBoolEvent ET_IN_SYSTEM_WARP -> `App.g_kEventManager.AddEvent`), `_end_in_system_warp:1122-1164`
(sets `ended_reason`, clears transit, zero `_publish_velocity`, `_motion_vel = None`,
`warp_flight.end_ai_warp`, posts False), `StopInSystemWarp:1169-1178` (pops `_warp_consumed`),
SetAI `:364`, ClearAI `:380`, `_retire_ai_tree:631` all call `_end_in_system_warp`.
`IsDoingInSystemWarp` is a C getter (`c_getters.py:268`). `PhysicsObjectClass._publish_velocity`
`objects.py:697-706` (writes `_velocity` only).

### A2. Path planner: `engine/systems/warp_path.py` (1,042 lines, pure) [code]

No engine imports (`:53-58`: bisect, heapq, math, typing). Public: `clearance_gu:82`,
`comfort_gu:88`, `keep_out_gu:93`, `Obstacle(NamedTuple):117`, `WarpPath:163` (`point_at:206`,
`tangent_at:221`, `end`, flags incl. `enters_body`), `SmoothPath(WarpPath):479` (cubic Bezier,
arc-length table `_CURVE_TABLE=128`), `line_clear:783`, `plan_path:800-998` (smooth curve search
`_smooth_curve:366`, then the tangent-and-arc Dijkstra `_shortest:621` with `heapq`, end-dir
turn), `set_course_speed:999`, `drop_out:1004`. Tunables `:61-79`. Callers: only
`warp_flight.py:54` and `dash.py:243,371` [meas: `grep -rn warp_path engine tools App.py`].
Tests: `tests/unit/test_warp_path.py` (558 lines, 39 tests, pure), plus
`test_line_of_sight_and_warp_obstacles.py`, `test_in_system_warp_e2e.py`.

### A3. Dash: `engine/appc/dash.py` (709 lines) and `dash_helm.py` (214) [code]

State: `_Dash` record `dash.py:65-92` (button, course module, dest_set, placement name, waypoint
OBJECT, end, forward, path, queues, flight, t0/t_align/t_parts/t_engage, pos0/rot0/axis/angle,
pending flight + cruise, `enter_sound` handle) stored in `player.__dict__["_dash"]` (`:277,333`;
deleted `:481,564`); arrival turn in `player.__dict__["_arrival_turn"]` = (target matrix, set)
`:650`.

| Function | Lines | Logic | SDK / Python callouts (residue) |
|---|---|---|---|
| `start_set_course` | 229-298 | placement via `arrival_points.placement_in`, `frames.system_position`, `plan_path`, `_align_duration`, `_turn_to` | `warp._clear_all_targets` (SetTarget -> ET_TARGET_WAS_CHANGED, SDK `TacticalMenuHandlers.TargetChanged`), `warp._stand_down_player_ai` (ClearAI + `MissionLib.g_sPlayerShipController`), `bridge_officers.enable_helm_menu`, `dash_helm.sync` |
| `start_heading` | 301-349 | heading = nose; engaged = v.fwd; builds `WarpFlight(heading)` with `standoff_of` closure | same, `button.put_back_queues` |
| `_heading_standoffs` | 352-390 | per-body arrival range from `handoff.arrival_range` + `resolve.map_of` | Python data |
| `_parts_time`, `_begin_parts_hold`, `_maybe_start_enter_warp` | 95-136 | articulation hold; WES_WARP_INITIATED; pre-roll | `_start_enter_warp` -> `warp._play_attached("Enter Warp")` (audio) |
| `tick` | 419-451 | per frame: `ship_death._out_of_action` -> cancel; align/cruise/engage; drop-out when flight ended | |
| `_align` / `_cruise` | 454-472 | smoothstep rotation; hold pos; constant-velocity cruise | |
| `_engage` | 516-535 | `WarpFlight(set_course, rest)` reusing path; `warp._silence_ship_weapons`; WES_WARPING; `player.begin_warp_flight` | `_play_engage_queues` (TGSequence_Create + SDK queue actions), `_on_engage_fx` (dash_vfx) |
| `drop_out` | 549-614 | end flight, zero speed (unless "body"), placement translate, hand-off | `warp.clear_arrived_course`, `handoff.hand_off` (Remove/AddObjectToSet -> ET_EXITED_SET/ET_ENTERED_SET), `handoff.post_exited_warp`, `_on_drop_out_fx` (VFX + "Exit Warp"), `dash_helm.sync`, "after" TGSequence |
| `_cancel` / `abandon` | 475-513 | delete state; queues back; WES_NOT_WARPING | `enter_sound.Stop()`, `dash_vfx.reset` |
| `_step_arrival_turn`, `_rotation_to`, `_turn_rate`, `_begin_arrival_turn` | 644-709 | turn at `_effective_motion(player).max_ang_vel` (imports `host_loop._PlayerControl.TURN_RATE_RAD_PER_S` `:661`) | |
| `dash_helm.sync` etc. | `dash_helm.py:138-214` | Helm menu entries (UI over SDK STMenu objects) | stays Python (UI) |

### A4. Warp states / set-to-set warp ship-state logic [code]

- `warp_state.py` (195): facade `get_state/set_state/is_ship_warping/is_arriving:72-105` over
  `WarpEngineSubsystem` methods; `tick_warp_states:108` -> native; flythrough registry list
  `_flythrough_ships:34` + `begin/end/sync_flythrough:129-186`; `_radius_seeder:39`.
- `WarpEngineSubsystem` (`subsystems.py:1950-2203`, Track 3 family): owned `_warp_state`,
  `_transition_remaining`, `_dewarp_drive` (OwnedOptView, `_DewarpDrive` `:1914`), `_placement`
  (OwnedRef); Python bodies `SetWarpSequence:2052` (posts ET_SET_WARP_SEQUENCE), `SetWarpState:2076`,
  `TransitionToState:2083-2104`, `_begin_dewarp_drive:2116`, `_hold_ship:2129`,
  `_stop_ship_weapons:2139`, `_end_dewarp_drive:2154`, `GetWarpExitLocation:2026`;
  `step_dewarp_drive`/`tick_transition` already delegate to `native_motion.warp_sub_step`.
  Stock-identity tuples `_STOCK_WARP_IN:2200`, `_STOCK_IS_WARPING:2189` (read by native_combat).
- `warp.py` (1,689). **Ship-state logic (to C):** `_PlacePlayerAction._do_play:819-865` (set move,
  `PlaceObjectByName`, `_begin_npc_arrival`, zero `_publish_velocity`, `_motion_vel = None`);
  `_WarpDepartAction._do_play:948-1022` (WES_WARPING, weapon silencing, park in "warp" set);
  `_ArriveFinalizeAction:1053` (WES_DEWARP_ENDING); `_WarpVfxBeginAction:523` /
  `_WarpVfxEndAction:569` (flythrough register + WES_WARP_INITIATED / release);
  `_begin_npc_arrival:1427-1448` (SetPlacement, SetWarpState, TransitionToState -> native slide,
  flash); `_silence_ship_weapons:868-909`; `_align_duration:149-170`; `_parts_warp_time:173-193`.
  **SDK-forced (stays Python):** `WarpSequence(TGSequence):1101` + `WarpSequence_Create:1249`
  (SDK appends actions: `AI/PlainAI/Warp.py`, `Actions/ShipScriptActions.py`,
  `Maelstrom/Episode2/E2M1/Ep2Cutscene.py`), `_MissionChangePoint:585-616` (SDK
  LoadEpisode/Initialize), `_HoldUntilAction:618-701` (preload hold), `_TransitReleaseAction:703`,
  `ChangeRenderedSetAction:739`, the queue helpers `queue_before/transit/after:1467-1493`,
  `execute_warp:1654-1689` (dash fork), `MissionLib.RemoveControl/ReturnControl`.
- Host tunnel ship pose (per frame): `_warp_phase_speeds:4891`, `_warp_apply_turn:4981-5012`
  (nlerp rotation write), `_warp_speed_override` set `host_loop.py:13985`, consumed
  `_PlayerControl.apply:2647-2659` (translate + `_publish_velocity`).
- `warp_gates.py` (188) and `warp_button.py` (169): only App queries (`IsDisabled`, `IsOn`,
  `GetNebula().IsObjectInNebula`, `AsteroidField.IsShipInside`, MissionLib property lookup) and
  STWarpButton private fields `warp_button.py:66-78` (a UI class, not a family). No family
  internals [meas: sweep]. Candidates to leave Python (per-press UI/SDK glue) [inf].
- `warp_in_flash.py` / `warp_in_dials.py`: already native tables; SDK `WarpFlash_Create*`
  (`Actions/EffectScriptActions.py`) stays a Python entry over `_h.warp_in_flash_spawn`.

### A5. Articulation [code]

| File | Lines | Holds | Python logic left |
|---|---|---|---|
| `articulation.py` | 704 | `_dev_override:221`, `_derived_boxes:530`, `_leaf_models:537` (per leaf) | `rig_for:113`, `posed_part_names:157`, `pose_for_part:189`, `force_pose:242`/`force_part_pose:303`/`force_state_poses:319`/`_store_forced:337` (dev SPV, writes `_articulation_poses/_transitions`), `leaf_for:363` (caches `_articulation_leaf`), `time_to_reach:394-426` (+ `_transition_duration:469`, `_swing_spreads:447`, `_rot_angle`), `part_boxes_for:559` (host_io.model_nodes), `detachable_for:603`, `part_transform_point:614`, `part_transform_vector:656`, `_live_part:671` |
| `articulated_part.py` | 310 | `ArticulatedPartProperty:24-127` (template; `SetAnchor/SetTransitionSeconds/SetStatePose/SetBreakFraction` + legacy `SetPivot/SetAxis/SetStateAngle/SetDetachFraction`), `_RigStore(dict):149` pushing `native_combat.push_rig` on every mutation, `_BY_LEAF:228`, `snapshot_for_leaf:248` (reads `App.g_kModelPropertyManager._local`) | factory `ArticulatedPartProperty_Create:130` is called by hardpoint scripts (`hardpoint_overrides.py` `__parts__`, mod hardpoints) -> Track 0 property shape |
| `part_pose.py` | 193 | pure math (euler, quat slerp, `interpolate:169`, `apply:86`, `matrix4_model:185`) | C twin: `articulation_step.h` exposes `to_quat/from_quat/slerp/interpolate/apply/...` (lines 80-97) |
| `physical_parents.py` | 118 | `_preview:30` (SPV overlay), `_warned:31` | `part_for_property:70` -> `part_severance.part_for_mount:119` -> `host_io.model_nearest_part` (renderer model geometry) |
| `part_severance.py` (Track 4 home) | 582 | `_mount_parts` cache; `ship._part_damage`, `ship._parts_detached` written `:236,:248` | `part_for_point:77`, `part_for_mount:119`, `part_for_live_point:167`, `authored_mount_subsystem:519` (C twin `part_pose.cc:53`) |

Native pieces: `articulation_step.{h,cc}` (rig machine, state rule, refusals RIG/STATE/MATH,
`articulation_step.h:59-97`); `Mirror::rig(art_leaf)`, `RigPose/RigPart/Rig` `mirror.h:661-681`,
art pose/transition dicts `mirror.h:694-716`, `ObjectRow::part_poses` `:798`, `art_leaf:815`,
`art_detached:816`, `SubsystemRow::part_slot/part_gen:932-933`, `Mirror::part_gen()` `:1308`;
`part_pose.{h,cc}` (`apply_part_pose:49`, `authored_mount_subsystem`; header states "WHICH part a
mount sits on is never decided here: Python resolves it and pushes the subsystem's part slot",
`part_pose.h:14-17`); bindings `combat_set_rig:23805`, `combat_set_art_dev_override:23889`,
`_leaf:23903`, `_detached:23910`, `combat_set_art_poses:23949`, `_transitions:23971`,
`combat_art_poses:24006`, `combat_art_transitions:24018`, `combat_art_state:24045`
(`host_bindings.cc`). Descriptors `OwnedPoseMap` (`native_combat.py:4791`, `ships.py:117-118`),
`PartLeafField:7122` (`objects.py:114`).

### A6. Helm motion law [code]

`_PlayerControl` `host_loop.py:2318-2862` (one instance for the run, `:12111`). Its own state
(NOT a family): `impulse_level`, `_current_speed`, `_current_pitch/yaw/roll_rate`,
`_drift_velocity`, `_warp_speed_override`, `_ai_owned`, `_dash_owned`, `_manual_throttle_nudge`
(`_reset_state:2378-2404`). Per-frame `apply:2625-2862`:
1. warp override branch `:2647-2659` (translate along nose, `_publish_velocity`, `_no_thrust`, `_drop_motion_vel`);
2. dash ownership `:2663-2679` (`dash.is_dashing`, full-stop -> `dash.drop_out`), arrival-turn cancel `:2684-2687`;
3. helm-AI arbitration `:2691-2730` (`_detect_manual_flight_input:2527`, `_cancel_player_ai:2607` writes `MissionLib.g_sPlayerShipController`, `_sync_control_from_ship:2573` clears setpoints, `_end_in_system_warp("aborted")`; mid-warp takeover at full impulse `:2700-2717`; `_sync_ship_integrator_from_control:2561`);
4. throttle edges (key reading) `:2742-2755`;
5. `impulse_online_fraction(ies)` -> inertial drift branch `:2762-2781`;
6. `_effective_motion` `ship_motion.py:108`, `_cap_keep:151`, angular targets with unitised diagonals `:2808-2827`, `law_step_vector` `ship_motion.py:166` on the rate vector, `_apply_body_rotation:2474-2512` (writes `_current_angular_velocity`, `SetMatrixRotation(R.D)`), `step_vector_velocity` `ship_motion.py:179-246` (writes `_motion_vel`, `_acceleration`), `_publish_velocity`, `_current_speed`, `SetTranslateXYZ` `:2849-2862`.

`ship_motion.py` (309) keeps the law the helm shares (`law_step_vector`, `step_vector_velocity`,
`_effective_motion`, `_cap_keep`, `_no_thrust`) and `tick_all_ship_motion:258` (stage driver) +
`tick_tractors:279`; the per-ship step is already a frozen oracle (`tests/helpers/oracle_motion.py`).
Kernel M has the same law in C but **in an anonymous namespace** (`motion_step.cc:29-115`:
`cap_keep:79`, `ramp_toward:88`, `law_step_vector:97`; step_vector_velocity inside `plan_step:466`),
so it is not callable from a helm entry today. `ship_motion` importers outside the family:
`host_loop.py` (5), `native_motion.py` (5), `c_getters.py` (2), `loop.py`, `weapon_subsystems.py`,
`warp.py`, `tractor.py`, `native_combat.py`, `dash.py` [meas].

### A7. Nebula sensor fields [code]

`ShipClass._nebula_sensor_saved = OwnedScalar(bool)`, `_nebula_sensor_base = OwnedScalar(float)`
`ships.py:174-177`, init `:331-332`; row fields `ObjectRow::nebula_sensor_saved/base`
`mirror.h:820-821`, `Mirror::clear_nebula_sensor_saved:1212`. Python writers/readers:
`nebula_runtime._scale_sensor:164-183` and `_restore_sensor:186-199`, called from the effect-queue
nebula deliveries `deliver_enter:204`, `deliver_exit:223`, `deliver_restore:229` (cadence: per
event). They call `SensorSubsystem.GetBaseSensorRange/SetBaseSensorRange`. SDK residue in the same
delivery: `_fire` (`ET_ENTERED/EXITED_NEBULA`, `ET_ENVIRONMENT_DAMAGE` through
`events.dispatch_passes`), `_ignores_env_damage` (reads SDK handler names), the radiation
listeners. `_apply_creation_hit:87-115` is damage logic (engine-only `GetCurrentShields/
SetCurrentShields`, `IsImmuneToDamage`) — Track 4 shaped [inf].

### A8. SDK-forced residue for Track 6 (exact sites) [code]

| Site | SDK Python reached | Object held |
|---|---|---|
| `ShipClass._post_in_system_warp` `ships.py:1106-1120` (from `begin_warp_flight`, `_end_in_system_warp`) | ET_IN_SYSTEM_WARP handlers (`Bridge/ScienceMenuHandlers.py`) **synchronously**: `AddEvent` dispatches now (`native/src/host/event_bus.h:96-97`) | the ship (event source/dest) |
| `ShipClass.InSystemWarp` / `StopInSystemWarp` | called BY SDK `AI/PlainAI/Intercept.py` (+9 more files call InSystemWarp, `IsDoingInSystemWarp` 4 files) [meas: SDK grep] | - |
| `warp_state.set_state` -> `WarpEngineSubsystem.SetWarpState` | none (engine) but SDK reads `GetWarpState` (WarpSequence.py, HelmMenuHandlers, ConditionInRange, E6M3) | - |
| dash `_clear_all_targets` / `_stand_down_player_ai` | ET_TARGET_WAS_CHANGED -> `TacticalMenuHandlers.TargetChanged`; ET_AI_DONE; `MissionLib` globals | - |
| dash `_play_engage_queues` / "after" queue `dash.py:538-545,609-614` | SDK TGActions from the warp button's queues | queues list in `_Dash` |
| `handoff.hand_off` / `post_exited_warp` | ET_EXITED_SET / ET_ENTERED_SET / ET_EXITED_WARP handlers | dest set |
| `warp.clear_arrived_course` `warp.py:451` | button state (UI) | course module |
| `WarpSequence_Create` & its actions, `_MissionChangePoint` | SDK sequences, LoadEpisode | stays Python (spec §3) |
| `nebula_runtime._fire` | nebula events | |
| `ArticulatedPartProperty` setters | called by hardpoint scripts (SDK-shaped template surface) | the template object (snapshot holds objects, `_repush_holding:217`) |

### A9. Track 6 tests [code + meas: grep counts]

| Test file | Drives / reads | Breaks when |
|---|---|---|
| `tests/unit/test_warp_flight.py` (16 tests) | `warp_flight.step`, `to_system/to_local/obstacles_for/_chord_clear`, `AI_WARP_TURN_RATE_RAD_S`, `._insystem_warp_transit` objects, patches `warp_flight.step` | Python flight goes |
| `tests/unit/test_warp_path.py` (39 tests, pure) | `plan_path`, `line_clear`, `drop_out`, `WarpPath` methods; patches `wp` module | planner -> C (rewrite over a binding or gtest) |
| `test_dash_set_course.py` (48 tests), `test_dash_heading.py` (23) | `dash.tick/_state/is_dashing/_on_engage_fx`, `_PlayerControl`, flight internals (`_parts_hold`, `_path`), patches `dash`, `warp`, `articulation.time_to_reach` | dash state moves off `__dict__["_dash"]` |
| `test_in_system_warp.py` (14), `_parts_hold.py` (8), `_preserves_speed.py` (4), `test_handoff.py` (22) | `InSystemWarp`, `warp_flight.step`, `WarpFlight`, `target_local`, `_warp_consumed` | flight native |
| `test_native_motion_{driver,kernel,publish}.py`, `test_stage3e_roster_handles.py` | patch `warp_flight.step` as the WARP_ROW stop's Python | the stop is gone |
| `tests/unit/test_player_ai_motion_handoff.py` (16), `tests/host/test_player_control*.py`, `test_player_impulse_degradation.py`, `test_helm_reset_on_new_player.py`, `test_ship_motion.py`, `test_set_velocity_reseeds_law.py`, `test_motion_vector_reseed.py`, `test_motion_acceleration.py`, `test_player_control_velocity.py` (29 files name `_PlayerControl`) | helm Python state + ship fields | helm law -> C (key reading stays, state may move) |
| `tests/helpers/oracle_motion.py` | imports `ship_motion` law + calls `warp_flight.step` (`:35-41,:81`) | must become self-contained when `ship_motion` moves to `tests/helpers` and warp_flight goes |
| `tests/helpers/motion_fight.py` (golden `motion_branches`) | records `flight.speed_policy`, `_parts_hold`, `_held` (`:98-105`), `__dict__["_warp_consumed"]` (`:116`), `_effective_motion` | record function must read a native readback with identical values, else a golden re-record (Mark's) |
| 65 files reference `articulation.`; key: `test_articulation{,_states,_transitions,_time_to_reach,_fresh_part,_native_state,_inputs_pushed,_render_push}.py`, `test_part_for_mount.py`, `test_physical_parent_consumers.py`, SPV `tests/ui/test_spv_*` | Python queries, `force_pose`, `time_to_reach` (patched in 6 files) | queries -> C |
| nebula: `test_nebula.py`, `test_stage4d_nebula_tracker.py`, `test_radiation.py`, `tests/helpers/nebula_radiation_oracle.py` | `_nebula_sensor_*` via descriptors | fields become members |
| E2E: `tests/integration/test_in_system_warp_e2e.py` (4), `test_campaign_warp_transitions.py`, `test_e1m2_intercept_planet_warp.py`, `test_ai_intercept_smoke.py` | headless dash/warp through `headless_mission` | must still pass (behaviour contract) |

### A10. Recording plan input [code + inf]

Pinned today: golden `motion_branches` (AI straight in-system warp `Warper`, parts-hold
`WarperBoP`, dewarp `Arriver`; `motion_fight.py:16-20,214-305`) — **no curved/re-planned AI warp,
no Set Course, no heading dash, no helm, no tunnel pose**; `test_stage4d_warp_state_step.py` +
`tests/helpers/cloak_warp_oracle.py` (warp states, native); articulation step differential
(`tests/integration/test_native_articulation_differential.py`, oracle_articulation). No vector
file exists for any Track 6 piece [meas: `ls tests/fixtures`].

Candidate Task 0 recordings (R-pattern of Stage 11+12):
- **T6-P planner vectors**: `plan_path` (start, end, obstacles, end_dir, start_dir) -> pieces /
  sampled `point_at/tangent_at` / `length_gu` / flags; `line_clear` (comfort, hold); `drop_out`;
  `set_course_speed`. Inputs: the shipped system maps (Vesuvi, E1M2 Haven, Tau Ceti fold) + the
  39 unit-test geometries.
- **T6-F flight tick vectors**: per tick pose, `_velocity`, `_current_speed`, `ended_reason`,
  `drop_point`, `_warp_consumed`, WES state, event rows (ET_IN_SYSTEM_WARP order) for: AI straight,
  AI curved, R8 re-plan, moving-target lead, pinned re-plan pivot, target lost / other frame,
  parts hold, Set Course destination, heading body drop-out, StopInSystemWarp/SetAI/ClearAI abort.
- **T6-D dash phase vectors**: press -> align -> parts hold -> pre-roll -> engage -> flight ->
  drop-out (arrived same set / other region / body / stopped / aborted) -> arrival turn; event and
  queue-play order; cancel on death; `abandon`.
- **T6-H helm vectors**: an input record per frame (impulse level, held axis bits, nudge,
  full-stop edge) -> pose, `_velocity`, `_motion_vel`, `_acceleration`, `_current_speed`,
  `_current_angular_velocity`; drift branch; warp-override branch; AI hand-off edges both ways;
  mid-warp takeover.
- **T6-A articulation query vectors**: `time_to_reach`, `part_transform_point/_vector`,
  `posed_part_names`, `part_for_property` with preview overlay, `force_pose` family.
- **T6-N nebula sensor**: enter/exit/restore sequences over two nebulae (the single-nebula
  assumption `nebula_runtime.py:189-193`).
- **T6-W tunnel pose**: `_warp_apply_turn` + speed override per frame (presentation clock input).

---

## Part B. The outside-writers sweep

### B0. How I searched [meas]

`r4/sweep.py` (AST, CPython `ast`): (1) family classes = every class defined in the 8 family
modules (`objects.py, ships.py, subsystems.py, weapon_subsystems.py, projectiles.py,
debris_chunk.py, engine/rocks/rock.py, ai.py`), closed under subclassing by name across the tree
(27 family-derived classes found: `Planet`, `Sun`, `Light`, `PlacementObject`, `Waypoint`,
`Backdrop*`, `CharacterClass`, `STMenu` + 6 menu subclasses, `MetaNebula`, and App.py's
`AsteroidField, AsteroidTile, Debris, GridClass, Nebula, Placement`, plus 2 bench classes);
(2) family PRIVATE names = `def _x`, class-level `_x = ...` (descriptors), `self._x` in their
methods (465 names); family PUBLIC ENGINE-ONLY methods = `def X` not in
`app_surface_generated.SURFACE` nor in the SDK `App.py` (106); family MODULE HELPERS = module
defs/assignments that are not App names (191); (3) scanned 543 files (`engine/**`, `tools/**`
minus `tools/probes` (Py 1.5), `App.py`) for `obj._x` loads/stores, `getattr/setattr/hasattr/
delattr(obj, "_x")`, `obj.__dict__["_x"]` / `.get/.pop/.setdefault("_x")`, `famod.helper`,
`from famod import helper`, and `obj.EngineOnlyMethod(`. Skipped: `self._x` inside a non-family,
non-derived class (its own attribute). 2,762 raw rows; then (`filt.py`) dropped list-method
noise of `_ActiveList` and self-rows in derived classes whose name is not inherited (749); then
(`classify.py`) dropped receivers that are not family instances by hand-checked rules (menus'
`_children`, `Mission._module_name`, singletons' `_instance`, actions' `_playing/_ship/_obj_id`,
widgets' `_width/_id`, SetClass `_proximity_manager/_set_dict`, quickbattle module globals,
FloatRangeWatcher's own `_value/_owner`, ...), leaving **568 real rows in 80 modules**, of which
145 are `native_combat.py` (Track 7). `r4/adds.py` adds the attributes outside modules ATTACH
to family instances (not defined by the family). Limits: receivers are resolved by name, not
type (each surviving row was eyeballed); `import ... as alias` of a family module other than
`_short` is not followed; App-surface method calls (the normal API) are not listed.

### B1. Attributes outside modules attach to family instances [meas: adds.py]

| Module:line | Attribute | Owner of the logic |
|---|---|---|
| `appc/dash.py:277,333,481,564` / `:650,687` | `player.__dict__["_dash"]`, `["_arrival_turn"]` | T6 (dash) |
| `appc/part_severance.py:236,248` | `ship._part_damage`, `ship._parts_detached` (read `native_render_feed.py:560`, `native_combat`) | T4 (severance) |
| `rocks/death.py:270`; read `:231-232`, `rocks/minors.py:170` | `piece._rock_generation`; `_rock_family` | T4 (rocks) |
| `rocks/promotion.py:156` | `rock._field_key` | rock scenery tier (non-goal) — pull in? |
| `ships.py:1058,1084` + `warp_flight.py:319,363,483` | `__dict__["_warp_consumed"]` (family-defined in `__dict__`, written outside) | T6 |

### B2. The table (excluding Track 6's own modules' Part A rows, which are repeated here for completeness)

Mode: R read, W write, C call, I import. Track: T0 machinery/properties, T1 ObjectClass family,
T2 ShipClass, T3 subsystems, T4 weapons/projectiles/debris/rocks/damage, T5 AI, T6 travel and
articulation, T7 bridge; **pull in** = a non-family system that WRITES internals (spec §3);
**NG-read** = a non-goal system that only READS (needs a C read on the shadow; decision);
**dev/tool** = developer-only or tool.

| Module | Line(s) | Attribute / helper | Mode | Cadence | Track |
|---|---|---|---|---|---|
| `engine/host_loop.py` (helm) | 2314-2315, 2587 | `_motion_vel` | R/W | per frame | T6 (helm) |
| host_loop (helm) | 2502-2503, 2568-2569, 2594 | `_current_angular_velocity` | R/W | per frame | T6 |
| host_loop (helm) | 2566, 2779, 2859 | `_current_speed` | W | per frame | T6 |
| host_loop (helm) | 2599-2600 | `_speed_setpoint`, `_target_angular_velocity_setpoint` | W | AI->manual edge | T6 |
| host_loop (helm) | 2604-2605, 2697 | `_insystem_warp_transit`, `_end_in_system_warp()` | R/C | per frame / edge | T6 |
| host_loop (helm, tunnel) | 2658, 2715, 2778, 2853 | `_publish_velocity()` | C | per frame | T6 |
| host_loop | 127, 2449, 4901 | `subsystems.impulse_online_fraction`, `GetAuthoredMaxSpeed` | I/C | per frame | T6 (uses T3) |
| host_loop | 973, 1033 | `GetTransitionFraction` (cloak, engine-only) | C | per frame, Python fallback paths `_running_level_python:964`, `_cloak_decision_python:1023` | T3 (render feed fallback) |
| host_loop | 1201, 7543, 4213 | `projectiles.update_all`, `projectiles.reset`, `weapon_subsystems._reset_projectile_module_cache` | C/I | per tick / per mission | T4 |
| host_loop | 4459 | `ObjectGroup._live` | R | mission swap | T1 |
| host_loop | 6094 | `ship._shield_hull_box` | W | at realize | T2/T3 (shield face) |
| host_loop | 6234, 6514 | `obj._xform` / `ship._xform` | R | per frame per object | T1 |
| host_loop | 6132, 6809-6814, 8104, 8274-8279; 8284; 6179 | `GetBaseRadius`, `GetContainingSetName`, `GetSpecularKs` (engine-only) | C | at realize | T1/T2 |
| host_loop | 5847, 6134, 6754, 8208 | `rocks.rock.rock_model_override`, `is_rock` | I | at realize | T4 |
| host_loop | 7406 | `objects.broadcast_object_deleted` | I/C | per deletion | T1 |
| host_loop | 11297, 11318 | `subsystems.subsystem_world_position`, `active_impulse_emitters` | I/C | per frame (hull discharge, wake) | T3 helpers, NG callers |
| `appc/dash.py` | 287-288, 338-339 | `_speed_setpoint`, `_target_angular_velocity_setpoint` | W | per press | T6 |
| dash | 289, 462, 472, 513, 562, 575, 709 | `_publish_velocity()` | C | per frame | T6 |
| dash | 450, 493-494, 568-569 | `_insystem_warp_transit`, `_end_in_system_warp()` | R/C | per frame / end | T6 |
| dash | 512, 561, 574 | `_current_speed` | W | at end | T6 |
| dash | 533 | `begin_warp_flight()` | C | at engage | T6 |
| `appc/warp_flight.py` | 307-312 | `_current_speed` | R/W | at end | T6 |
| warp_flight | 314, 362, 482 | `_end_in_system_warp()` | C | at end | T6 |
| warp_flight | 315, 422, 511, 533, 541, 572 | `_publish_velocity()` | C | per tick | T6 |
| warp_flight | 319, 363, 483 | `_warp_consumed` | W | at end | T6 |
| warp_flight | 333 | `_insystem_warp_transit` | R | per tick | T6 |
| `appc/warp.py` | 857-858, 864-865 | `_publish_velocity()`, `_motion_vel` | C/W | per warp arrival | T6 |
| warp | 1135, 1200 | `WarpEngineSubsystem.SetWarpSequence` (engine-only) | C | per warp | T6/T3 |
| warp | 1174, 1178 | `ship._containing_set`, `objects.forget_deleted_all` | R/C | stranded release | T1 |
| `appc/ship_motion.py` | 71, 126-147 | `impulse_output_fraction`, `GetAuthored*` (engine-only IES getters) | I/C | per frame (helm) | T6 (-> tests/helpers) |
| ship_motion | 222, 241, 243-255 | `_motion_vel`, `_acceleration` | R/W | per frame (helm) | T6 |
| `appc/articulation.py` | 342-343 | `_articulation_poses`, `_articulation_transitions` | W | SPV event edges (dev) | T6 |
| articulation | 370, 380 | `_articulation_leaf` | R/W | first use per ship | T6 |
| `appc/warp_state.py` | 95, 105 | `IsWarping`, `is_dewarp_driving` (engine-only) | C | per query | T6 |
| `systems/handoff.py` | 101 | `_insystem_warp_transit` | R | per frame | T6 (pull in with dash) |
| `appc/nebula_runtime.py` | 178-199 | `_nebula_sensor_saved`, `_nebula_sensor_base` | R/W | per nebula event | T6 |
| nebula_runtime | 83, 98, 109-110 | `GetCurrentShields`, `SetCurrentShields`, `IsImmuneToDamage` | C | creation hit (event) | T4 shape |
| nebula_runtime | 258, 264 | `__dict__["_nslot"]` | R | per call | T7 (handle) |
| `appc/effect_queue.py` | 593, 597, 601 | bank `_play_fire_sfx`, `_stop_loop_sound`; `weapon_subsystems._post_weapon_fired` | C | per delivery | T4 |
| effect_queue | 606-618 | tube `_broadcast_weapon_fire_failed`, `_broadcast_torpedo_fired`, `_broadcast_ammo_consumed_if_player`, `_broadcast_reload` | C | per delivery | T4 |
| effect_queue | 625, 630 | `_charge_watcher`; `weapon_subsystems.spawn_launch` | R/C | per delivery | T4 |
| effect_queue | 660-661, 744, 748 | subsystem `_condition_watcher`, `_combined_watcher`, `_deliver_threshold_event`, `_auto_enqueue_for_repair` | R/C | per delivery | T3 |
| effect_queue | 669, 673-674, 679 | `_shield_watchers`; plant `_main/_backup_battery_watcher`, `_trigger_breach` | R/C | per delivery | T3 |
| effect_queue | 686-693, 731, 735 | cloak `_cloak_dev_log`, `_fire`, `_cloak_begin_effects`, `_decloak_begin_effects` | C | per delivery | T3 |
| effect_queue | 697-702 | repair `_fire_repair_event`, `_discard` | C | per delivery | T3 |
| `appc/sets.py` | 260-263, 409-410 | `obj._containing_set` | R/W | Add/RemoveObjectFromSet | T1 |
| sets | 295, 347, 380; 379; 910 | `ObjectGroup.broadcast_membership`, `objects.broadcast_object_deleted`, `forget_deleted_with_sets` | C | per membership change | T1 |
| `appc/ai_teardown.py` | 31, 35 | `ship._ai` | R/W | AI retire | T5 |
| ai_teardown | 63-64, 120, 158, 210, 262 | `_script_instance`, `_preprocessing_instance`, `_conditions`, `_live_handlers`, `g_kAIManager._live`; `cond._instance` W `:137,217` (`ConditionScript`) | R/W | AI retire | T5 |
| `appc/ai_driver.py` | 99; 135 | `_preprocessing_instance`; `_last_script_error` | R/W | per dispatch / error | T5 |
| `ui/ai_inspector_model.py` | 43-232, 495, 613 | AI node `_status,_has_focus,_class_name,_args,_next_update_time,_interruptable,_conditions,_contained_ai,_preprocessing_method/_instance,_current_child,_ais,_current_index,_script_module`; `GetAIs`; ship `_speed_setpoint`, `_ai_next_walk_due` | R | dev panel poll | dev / T5 (needs read API) |
| ai_inspector_model | 360-361, 404, 426, 435 | `weapon_subsystems._SLOT_LOADED`, `tube._reload_timers`, `_EnergyWeaponFireMixin`, `GetCurrentAmmoSlot`, `GetAvailable` | I/R/C | dev panel | dev / T4 |
| `appc/combat.py` | 185, 239-241, 294, 331, 780, 819-823 | `subsystem_world_position`; `IsDamaged/IsDestroyed`; `s._children`; `ship._shield_hull_box`; `IsImmuneToDamage`; shields `ApplyDamage/GetCurrentShields` | I/C/R | per hit | T4 |
| `appc/collisions.py` | 155, 376, 385, 1108; 252; 269; 1092 | `is_rock`; `IsImmobile`; `_current_angular_velocity`; `o._xform` | I/C/R | per frame (fallback only per §5.5 ruling, deleted) | T4 (delete with fallback) |
| `appc/death_check.py` | 53, 70, 89, 95 | `objects._is_critical`, `_begin_death`, `_route_zero_crossing`, `_is_targetable`; `IsDestroyed` | I/C | per condition write | T1/T4 (death) |
| `appc/ship_death.py` | 97, 214 | `SetDying` (engine-only), `broadcast_object_deleted` | C | per death | T4 |
| `appc/hull_breakup.py` | 67, 177, 230 | `rock.is_rock`, `debris_chunk.spawn`, `IsDestroyed` | C | per breakup | T4 |
| `appc/part_detach_render.py` | 103, 109, 177, 192 | `debris_chunk.spawn`, `chunk._frame_hidden` W, `is_rock`, `GetSpecularKs` | C/W | per sever | T4 |
| `appc/internal_blast.py` | 63 | `sub._climb_to_ship()` | C | per blast | T4 |
| `appc/splash_damage.py` | 39 | `is_rock` | I | per splash | T4 |
| `appc/torpedo_scan.py` | 86 | `projectiles._scan_reset` | C | per scan | T4 |
| `appc/weapon_config.py` | 117, 144, 189, 222, 224, 261, 281, 327 | `GetFiringChains`, `IsEngaged`, `GetSelectableAmmoSlots`, `ammo._unlimited`, `GetCurrentAmmoSlot`, `CycleAmmoType` | C/R | per player command / HUD poll | T4 (player weapon commands; pull in) |
| `appc/weapon_tactical_commands.py` | 101, 107 | `GetSelectableAmmoSlots`, `GetCurrentAmmoSlot` | C | per command | T4 |
| `appc/float_range_watcher.py` | 202, 213 | `self._owner._watch_checks` (PulseWeapon) | W | Add/RemoveRangeCheck | T4 |
| `appc/native_subsystems.py` | 218, 380-388 | `_nslot`; ship `_shield/_power/_cloaking/_repair_subsystem`, `_powered_consumers`; bay `_queue` | R | per resync | T3/T7 (driver) |
| `appc/native_render_feed.py` | 287, 302-306, 318, 560 | `_parent_subsystem`, `IsDestroyed`, `sub._children`, `_parts_detached` | R/C | per frame (feed fallbacks) | T7 / T3 |
| `appc/subsystem_glow.py` | 132, 138, 209, 221, 239, 260 | `GetSpeedSetpoint`, `GetAuthoredMaxSpeed`, `sub._radiation_out`, `_parent_subsystem`, `IsDestroyed` | C/R | per glow evaluation (Python path) | NG-read (render) / T3 |
| `appc/planet.py` | 413; 483, 512; 552, 652; 814-816 | `ProximityCheck._manager_set` W; `projectiles.sized_torpedo_in`; `obj._xform` R; `check._check_objects` R/W | W/C/R | ProximityManager (per tick queries) | NG (ProximityManager) — WRITES T5's ProximityCheck: pull in or T5 |
| `appc/proximity_table.py` | 112-136 | `ProximityCheck.Evaluate` (engine-only), `_evaluate_one` | C | per tick proximity pass | NG — calls T5 privates: pull in / T5 |
| `appc/sensor_contacts.py` | 243, 506, 509 | `RemoveKnownObject`; `sensors._known_objects` W | C/W | per sweep / set exit | NG (sensor contacts) WRITES T3: pull in |
| `appc/sensor_identification.py` | 59, 78 | `AddKnownObject`, `sensors._owner_ship()` | C | per identify | NG — calls T3 helpers |
| `appc/sensor_detection.py` | 47, 787 | `subsystems._is_offline`, `_get_xyz`; `sensors.probes()` | I/C | per can_detect (Python path) | NG-read |
| `appc/sensor_occlusion.py` | 117-118, 198 | `_get_xyz`, `rock.effective_radius` | I | per occlusion | NG-read |
| `appc/perception.py` | 70 | `_get_xyz` | I | | NG-read |
| `appc/contact_index.py` | 98 | `s._xform` | R | per refresh | NG-read |
| `appc/set_index.py` | 228 | `ship._target` | R | per SetTarget | T2 |
| `appc/radiation.py` | 78, 85, 270, 277-278 | `_is_offline`, `GetCurrentShields`, `IsImmuneToDamage`, `SetCurrentShields` | I/C | per radiation chunk | NG (radiation stays) writes shields via engine-only API: needs C methods |
| `appc/camera_modes.py` | 284; 892-903 | `is_rock`, `effective_radius`; `projectiles._active`, `t._source_ship`, `t._id` | I/R | per frame (torpedo cam) | NG-read (cameras) |
| `appc/lights.py` | 91-93 | `self._containing_set` (Light, derived) | R | per light build | T1 (unmoved subclass) |
| `appc/placement.py` | 38, 84 | `self._targetable` W, `self._containing_set` R (PlacementObject, derived) | W/R | init / query | T1 (unmoved subclass) |
| `appc/characters.py` | 642, 1038-1080 | `self._hidden` (CharacterClass/STMenu, derived) | W/R | per flag call | T1 (unmoved subclass) |
| `App.py` | 395 | `self._hidden` (GridClass) | W | init | T1 (unmoved subclass) |
| App.py | 257; 888, 897, 916 | `ai.CSP_LOW/CSP_HIGH`; `projectiles.incoming_ids`, `is_incoming`, `get_by_id` | I | per SDK call (`AIScriptAssist_*`, `Torpedo_GetObjectByID`) | T5 / T4 |
| `appc/particles.py` | 239, 244 | `objects._ObjectNodeRef`, `node._owner` | I/R | per emitter pos | T1 helper, NG caller |
| `audio/attached_sources.py` | 22, 134 | `_ObjectNodeRef`, `node._owner` | I/R | per attach | T1 helper, NG caller |
| `compat/fx_api/NanoFX_ScriptActions.py` | 152, 161 | `_ObjectNodeRef`, `pAttachTo._owner` | I/R | per mod FX | T1 helper, NG caller |
| `appc/save_load.py` | 269-272 | `ObjectGroup._names` | R | per save | T1 |
| `quickbattle/sim_restore.py` | 98, 116; 105, 128; 216, 450, 458; 306 | `subsystems.iter_subsystems`; `TorpedoAmmoType.Get/SetAvailable`; `obj.__dict__["_delete_me"]`; `broadcast_object_deleted` | I/C/R | per battle end | QB (non-goal) WRITES T4 ammo: pull in? / T1 |
| `systems/shuttle_service.py` | 519-520; 723, 743; 1578-1580 | `sub.is_dewarp_driving()`, `sub._end_dewarp_drive()`; `iter_subsystems`, `broadcast_object_deleted`; `GetScriptModule`, `node._script_instance` | C/R | per shuttle event | world system (non-goal) WRITES T6 warp state: **pull in** (or a C method) |
| `systems/station_hostility.py` | 127 | `GetContainingSetName` | C | per hit | NG |
| `systems/apply_map.py` | 195 | `GetBaseRadius` | C | region load | setup |
| `rocks/death.py` | 74; 219; 231-232; 286 | `SetDying`; `RockClass_Create`, `effective_radius`; `_rock_family/_rock_generation`; `piece._publish_velocity` | C/I/R | per rock death | T4 |
| `rocks/promotion.py` | 147, 164 | `RockClass_Create`, `rock._publish_velocity` | I/C | per promotion | rock tiers (non-goal) creates/moves T4 rocks: pull in? |
| `rocks/minors.py` | 99, 170, 492 | `effective_radius`, `_rock_family`, `is_rock` | I/R | per halo rebuild | NG-read |
| `rocks/far_tier.py` | 46 | `is_rock` | I | | NG-read |
| `manual_aim.py` | 128, 150, 204 | `is_using_target_offset`, `objects.target_reads_dead`, `set_manual_target_offset` | C | per frame | T2 (engine-only methods; manual aim is input glue) |
| `ui/weapons_display_panel.py` | 255, 310, 340 | `_EnergyWeaponFireMixin`, `_emitter_in_arc`, `_resolve_bank_aim_world`, `IsDestroyed` | I/C | HUD 10 Hz | NG-read (UI) |
| `ui/engineering_power_panel.py` | 175-176 | `GetNumWeapons`, `tractor._wants_power()` | C | HUD poll | NG-read (UI calls a T3/T4 private) |
| `ui/eng_repair_pane.py` | 57-61 | `bay._queue`, `IsDestroyed` | R/C | HUD poll | NG-read |
| `ui/subsystem_tree.py` | 45-107 | `IsDestroyed`, `IsDamaged` | C | HUD poll | NG-read |
| `ui/target_list_view.py` | 163, 186, 506 | `HasShields`, `IsDestroyed` | C | 2 Hz | NG-read |
| `ui/ship_display_panel.py` | 457, 569 | `_is_offline`, `GetShieldSubsystem` | I/C | HUD poll | NG-read |
| `ui/sensors_panel.py` | 106 | `player._containing_set` | R | HUD poll | NG-read |
| `ui/ship_property_viewer.py`, `_panel.py`, `spv_decals_pane.py`, `phaser_overlay.py`, `target_reticle.py` | 16, 281, 323; 1296; 321; 14, 186; 11 | `subsystem_world_position`, `GetObjectEmitters`, `GetBaseRadius` | I/C | dev / per frame | dev / NG-read |
| `ui/developer_options_panel.py` | 478 | `subsystems.repair_ship_fully` | I | dev action | dev |
| `bridge_lighting.py` | 73 | `power.IsDestroyed` | C | per frame | NG-read |
| `dev_keybindings.py` | 94 | `SetCurrentShields` | C | dev key | dev |
| `dev_missions/combat_stress.py`, `felix_destroy.py` | 238, 298; 88 | `GetBaseRadius` | C | setup | dev |
| `core/frame_profiler.py` | 1045 | `projectiles._active` | R | report | dev |
| `appc/glow_maps.py`, `hull_bounds.py`, `native_motion.py` | 41; 135; 350 | `__dict__["_nslot"]` | R | per push | T7 (handle) |
| `tools/bench/owned_read_bench.py` | 185-315 | 15 owned fields written directly (`_radius,_hull,_shield_hull_box,_position,_children,_outer_shell_color,_parent_subsystem,_max_shields,_ramp_fraction,_known_objects,_probe_ids,_queue,_target_offset,_target_ship`), `projectiles._active/register/expire` | W/C | bench | tool: delete with descriptors (T7) |
| `appc/native_combat.py` | 145 real rows: `_nslot` R x45 (+W x1), `_k3_row` x9, `_articulation_leaf` x4, `_climb_to_ship` x4, `_charge_watcher`/`_shield_watchers`/`_watch_checks`/`_cond_owner`/`_cond_which`/`_checks`, `_articulation_poses/_transitions`, `_torpedo_scripts`, torpedo VFX props (`_core_texture` ... `_bolt_width`, 20 names), `_reload_timers`, `_reload_advanced_at`, `_turn_goal_owns_setpoint` W, `_depleted` W, `_native_pieces_state` W, `_STOCK_*` identity tuples (10), `IsWarping`, `_warp_engine_subsystem`, `_dewarp_drive` | R/W/C | everywhere | T7 (deleted) |

Not real (receiver checked, not a family instance) and excluded: `_children` on menus/widgets in
`characters.py, st_widgets.py, crew_menu_panel.py, info_box_panel.py, star_map_panel.py,
windows.py, dash_helm.py, warp.py:1629, sdk_mirror_panel.py, foundation/quickbattle.py,
weapon_tactical_commands.py:239, tools/bake_set_course_catalog.py`; `_module_name` (Mission/
Episode); `_instance` (TCW, TGSoundManager); `_playing/_ship/_obj_id` (actions, WarpSequence);
`_data/_database/_event/_anim_node` (characters); `_width/_id/_widget_id/_parent/_highlighted`
(widgets); `_proximity_manager/_set_dict/_written/_owner` in `sets.py`; `_value/_owner` in
`float_range_watcher.py:100-122` (the watcher's own); `light._placement`; `game._player`;
`carrier.render_instance`; `self._name` in App.py's `_Stub`; `MetaNebula.__dict__[...]`;
quickbattle module globals. Full lists in `r4/rows2.json`.

### B3. What the sweep says about the stage's size [meas + inf]

- **Outside writers that are non-goal systems (pull-in candidates beyond spec §3's list):**
  `sensor_contacts.py:506` (writes `SensorSubsystem._known_objects`), `planet.py:413,816`
  (ProximityManager writes `ProximityCheck._manager_set/_check_objects`), `shuttle_service.py:520`
  (calls `WarpEngineSubsystem._end_dewarp_drive`), `sim_restore.py:128` (QB restores torpedo ammo
  via `SetAvailable`), `rocks/promotion.py:156,164` (creates RockClass and publishes velocity),
  `radiation.py:278` (writes shields through engine-only `SetCurrentShields`). The rest of the
  non-goal callers only READ or call engine-only methods: they need those methods in the shadow's
  C table (~40 engine-only names in use: `IsDestroyed/IsDamaged` alone 15+ sites, `GetBaseRadius`
  12, `GetAuthored*` 9, `GetCurrentShields/SetCurrentShields` 8, `GetObjectEmitters` 3,
  `is_dewarp_driving`, `begin_warp_flight`, `set_manual_target_offset`, ...).
- **Unmoved subclasses writing inherited ObjectClass fields** (spec §5.1 "a native ObjectClass
  part"): `characters.py` `_hidden` x7, `App.py:395` GridClass `_hidden`, `placement.py:38`
  `_targetable`, reads of `_containing_set` (`lights.py:91-93`, `placement.py:84`). Track 1 must
  give these a C setter/getter the subclass calls, or the field writes break.
- **Delivery coupling:** `effect_queue.py:593-748` calls 23 private methods/fields of T3/T4
  objects (fire SFX, broadcasts, watchers, breach, cloak effects, repair events). Each becomes a
  callout target or a C method; this is the single largest outside-caller cluster after
  `native_combat.py`.
- **Module helpers used across the tree:** `rocks.rock.is_rock` (13 importers),
  `subsystems.subsystem_world_position` (8), `objects.broadcast_object_deleted` (6),
  `subsystems._get_xyz` / `_is_offline` (6), `rock.effective_radius` (5), `iter_subsystems` (3),
  `objects._ObjectNodeRef` (3). With RockClass becoming a flag (§5.1), `is_rock` becomes a flag
  read at 13 sites.

---

## Part C. Risks and ordering (Track 6)

1. **Synchronous SDK events mid-walk.** A flight's end or abort posts ET_IN_SYSTEM_WARP through
   `AddEvent`, which DISPATCHES now (`event_bus.h:96-97`), from inside kernel M's WARP_ROW stop
   (`native_motion.py:287` -> `warp_flight._finish` -> `ships.py:1164`). That is why the native
   walk re-reads the rest of the set after a warp row (`native_motion.py:54-58`). A C flight
   inside the released walk cannot call Python: it needs a stop kind for "post the event" (keeps
   order), or the post moves to the effect queue/boundary (order change: a Mark ruling, and the
   ScienceMenuHandlers Launch Probe enable would trail by the rest of the stage). Same for
   `end_ai_warp` -> `SetWarpState` (fine once T3 makes it a member) and the dash's `drop_out`
   (per frame, outside the walk: its callouts stay Python-order).
2. **Golden `motion_branches` reads Python flight internals** (`motion_fight.py:98-116`:
   `speed_policy`, `_parts_hold`, `_held`, `__dict__["_warp_consumed"]`). Unless the record reads
   identical values from a native readback, the A/B differs by construction and needs a re-record
   (Mark's, spec §8). Plan: add the readback in Task 0 and re-point the recorder before the port.
3. **Part attribution and model geometry.** `part_for_mount` asks the renderer
   (`host_io.model_nearest_part`) and caches per leaf; physical parents add a dev preview
   overlay; part slots are resolved in Python at step boundaries (`native_combat.py:7303-7412`)
   and C only reads them (`part_pose.h:14-17`). The combat library links only `dauntless_transforms`
   (`native/src/combat/CMakeLists.txt:61`; no renderer, no Python): moving articulation queries to C needs a
   per-leaf attribution table pushed from the host (realize time) or a host-side seam. Rig
   templates are `ArticulatedPartProperty` objects that hardpoint scripts create (T0 property
   machinery must land first).
4. **Planner port size and exactness.** `warp_path.py` is 1,042 lines of float geometry with
   `heapq` tie order, `bisect` arc-length lookup, `math.dist`/`sum` evaluation order. Bit-exact
   C needs `-ffp-contract=off` and Python-order sums; no vectors exist today (Task 0 T6-P).
5. **Helm cadence and placement.** The helm runs per FRAME with `_player_dt` at frame start,
   outside kernel M (which skips the setpoint-less player). "Through kernel M's C law" means
   exposing `law_step_vector`/`step_vector_velocity`/`cap_keep`/`effective_motion` from
   `motion_step.cc`'s anonymous namespace (`:29-115`) as a helm entry taking an input record; do
   not move the helm into the per-tick walk (frame-rate behaviour change). Keys, the AI
   hand-off's `MissionLib.g_sPlayerShipController` write (`host_loop.py:2616-2621`), dash /
   arrival-turn arbitration and the tunnel override stay host-loop Python or become explicit
   inputs. 29 test files construct `_PlayerControl`.
6. **Python objects in the flight.** `WarpFlight.standoff_of` is a closure (`dash.py:387-390`),
   `target` is a ship object or tuple, `_Dash` holds the waypoint, the button, the course module
   and a playing sound. Native flight needs: target as a handle (stale = abort, as
   `_abort_if_target_gone`), standoff table as data, obstacles as pushed map bodies (system maps
   live in Python `resolve.map_of`), frames anchors (native: `frames_table.h`, Set rows). The
   dash's SDK/UI/audio pieces stay Python callouts per frame.
7. **Must move together:** flight + planner + the WARP_ROW stop deletion + `ships.py`
   `InSystemWarp/begin_warp_flight/_end_in_system_warp/StopInSystemWarp` (T2 surface, T6 body) +
   `OwnedKeptPresence` deletion (T7); dash after flight (it builds WarpFlights and reads
   `ended_reason`); helm after kernel M's law is exposed (T2 turn math uses the same law);
   articulation queries after T0 properties and T3 subsystems (mount positions,
   `subsystem_world_position`); nebula sensor fields with T3 SensorSubsystem (base range is a
   sensor member). Tests to rewrite in the same tasks: §A9.
8. **Non-goal writers found by the sweep** (B3 first bullet) are not on spec §3's pull-in list;
   each needs a ruling: pull in, or give the shadow a C method (the anti-goal forbids a Python
   accessor layer, not an App-shaped C method).
