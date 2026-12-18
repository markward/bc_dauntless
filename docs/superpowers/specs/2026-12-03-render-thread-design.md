# Render thread: draw frame N while the main thread builds frame N+1

**Status:** draft for Mark's approval, 2026-12-03.
**Branch:** `ws/render-thread`, off `release/0.4` `1e0a65a2f`, worktree `.claude/worktrees/render-thread`.
**Later sessions:** the sim on its own thread (roadmap J) and a shared job system for per-ship work (roadmap I's per-core split). Both are out of scope here.

## 1. Why

The single-player campaign runs well. Large battles (128 ships and more) are still CPU-limited, and Mark wants higher frame rates there.

Today one thread does everything, one piece after another. Python owns the loop. It runs the sim, the UI and the render feeds, then calls native `frame()`, which does all the GL drawing.

At 128 ships (SIG-242: Release, headless 1280×720, uncapped, before C runtime phase 2), the CPU frame was about 7.1 ms. About 4.5 ms of it was `r.frame`, the render CPU work. The rest was Python plus the sim: about 4.5 ms per 60 Hz tick, landing roughly every other frame.

If a second thread draws while the main thread builds the next frame, the frame time becomes roughly the **larger** of the two halves instead of their sum. That is the biggest available lever, and it does not touch game rules.

## 2. Goals, non-goals, anti-goals

**Goals**
- A dedicated render thread owns the GL context and does every GL call, the CEF texture upload and the buffer swap.
- The main thread keeps window events, the CEF pump, embedded Python and the sim. At the end of each frame it publishes an immutable **frame packet**. The render thread draws only from packets.
- At 128 and 256 ships in `combat_stress` (Release, uncapped), the frame time drops from about main + render to about max(main, render), with small overhead.
- The game plays and looks the same, and Mark verifies that live at the end.

**Non-goals**
- Moving the sim or any Python off the main thread. That is roadmap J, for a later session.
- Splitting per-ship work across cores. That is roadmap I's per-core split, for a later session.
- GPU-side optimisation, new visual features, or a player-facing setting for the render thread.

**Anti-goals** (a failure even if it runs)
- Any change to the sim. The golden fights A/B must stay 11 of 11 byte-identical against the base. The renderer reads the sim and never feeds it.
- Intermittent visual glitches: a hull drawn at the wrong pose, a flicker, an effect a frame early or late against its hull, a UI frame tearing. A race that shows once a minute is a failure.
- The render thread calling Python or taking the GIL, ever.
- A Python caller that now silently gets a stale or empty answer where it used to get the current one.

## 3. Mark's decisions (2026-12-03)

1. Approach A (rendering on its own thread) first. B (sim thread) and C (job system) come in later sessions.
2. **One frame of extra latency is acceptable.** The render thread draws frame N while the main thread builds N+1.
3. **New worktree and branch. The build does not have to work between stages.** Only the end result must work, and Mark verifies it live then.
4. **Every platform runs threaded.** There is one code path, and inline mode stays test-only. This branch is verified live on macOS only.
   - A threaded headless smoke test is written to run on any platform. No GitHub CI exists yet on `main` or `release/0.4`, so running it and the stage-0a spike on Linux belongs to the consolidation branch.
   - Windows and Linux are checked and polished in a **later consolidation branch**, once those machines are available to test on.
   - Known Windows risks go into that branch's checklist, written in this spec's outcomes section: the Win32 modal move/resize loop blocking `glfwPollEvents`, and driver behaviour with the context current on a second thread.

## 4. How it works today

`HB` = `native/src/host/host_bindings.cc`, `HL` = `engine/host_loop.py`. The references are at `1e0a65a2f`.

**Threads**
- `host_main.cc:348` calls Python's `engine.host_loop.run()` on the process main thread. There is no C++ loop.
- `init()` (HB:1527) creates the window, GL context, pipeline and every pass on that thread (`window.cc:60-138`).
- `frame()` (HB:1865) holds the GIL throughout.
- macOS turns on Apple's multithreaded GL engine (`kCGLCEMPEngine`, `window.cc:76-84`), so part of the driver work already runs on a driver thread.

**One frame**, in order:
1. Python's `while not r.should_close()` (HL:12617) runs CEF resize, input, `ui_panels` (`registry.render_all`, JS execution), then `_run_frame_sim` (HL:10451).
2. Inside `_run_frame_sim`: the fixed 60 Hz tick accumulator, the pending mission-swap drain, ticks, post-tick work, then `_xform_buf.capture()` and `interp_compose(alpha)` (HL:9909).
3. `render_prep`: camera and combat feeds.
4. The SPV and star map.
5. `scene_push`: lighting, environment, viewscreen, audio, letterbox, `hull_visibility.flush`.
6. `r.frame()` (HL:13778), whose steps are:
   - the transform-store sweep into instances (HB:1896);
   - `resolve_render_space`;
   - attached dynamic lights;
   - **`step_minor_field` / `step_near_field` (HB:1923-1930): gameplay collision steps whose contacts Python drains next frame**;
   - animation (`propagate`, `update_animations`, `update_bridge_node_anims`);
   - every pass, the viewscreen RTT, post and letterbox;
   - key/mouse previous-state snapshot (HB:2962);
   - `poll_events` (HB:2978);
   - `ui_cef::pump()` (HB:2988; JS→Python handlers run here, under the GIL);
   - the CEF upload and composite;
   - PNG/probe readbacks;
   - `swap_buffers` (HB:3049);
   - `frame_timer().end_frame()`.

**Shared state.** About 160 `g_*` globals (HB:285-865) make up the render state:
- `g_world` (the instance table) and `g_loaded_models`;
- the camera and lighting;
- per-frame descriptor vectors (lights, particles, torpedoes, beams, suns, nebulae, flares);
- interpolation state, the rock fields and the passes.

More lives in `renderer/frame.cc`: decal overrides, the lazy radius and box caches, toggle namespaces and stat counters.

Python writes all of this in place through bindings, some of it mid-tick (`hit_present.cc` writes shield hits, decals and hull damage into instances). Nothing is snapshotted. `reset_frame_state()` (HB:1376) is the closest existing list of "what `frame()` consumes".

**Bindings that make GL calls at call time** (must become queued work):
- `load_model` (HB:1190), which uploads textures and meshes and appends to `g_loaded_models`;
- `spawn_test_character`, `assemble_officer`;
- `set_instance_decals` (mask uploads);
- `set_system_nebula_profile` / `system_nebula_set_dials`;
- `set_viewscreen_static_source`;
- `dust_set_density`;
- `far_pump_atlas_uploads`;
- `prewarm_scuff_normal_texture`;
- `msaa_max_samples`;
- `set_swap_interval`;
- `read_pixel`;
- `cef_initialize` (composite pass);
- `init`/`shutdown`/`reset_frame_state`.

**Python reads of state that `frame()` writes:**
- `get_instance_head_center` reads last frame's bone palette (officer picking, bridge camera watch, zoom look-at).
- `instance_node_world` reads `node_overrides` (`bridge_node_anim.py:134`, deliberately one frame late).
- `drawn=True` reads of `inst->world`: `hit_pose_of`, `instance_translation`, `world_to_body`, `instance_surface_points`, `get_instance_bounds`, and `ray_trace_mesh_pick` for the SPV decals pane and the bridge editor.
- Rock contacts (`minors_drain_contacts`, `rockfield_drain_contacts`, `rockfield_query_large`).
- Profiler results.

**Safe reads:**
- Model CPU data (`model_aabb`, `model_bounds`, traces on `Mesh::cpu_data`) is immutable after load. The exception is the lazily built `Model::trace_accel`; see `model.h:222`.
- Hull boxes and radii are cached in Python at spawn.
- The camera's `interp_sample` is CPU-side native state.

**Existing worker patterns to reuse:**
- The Lottie `PanelWorker` (fence plus texture ring, non-blocking `glClientWaitSync`);
- `FarPass` (futures plus a budgeted upload pump on the GL thread);
- `SpeckBand` (generation stamps, cancel flag);
- `SeveranceJobs` (stale results discarded by revision);
- `offmain_queue.h` (the main-thread ident).

## 5. Approaches considered for the packet

1. **Copy-on-publish packet (chosen).** The main thread keeps writing render state exactly as today, into what becomes the main-side "scene". At the end of the frame, a `publish` step builds the packet:
   - per-frame descriptor vectors are **moved** into it;
   - per-instance draw records are **copied** into it;
   - large persistent per-instance data (hull damage records, decals) is shared by **version**: an immutable block re-made only when it changes.

   The render thread owns the packet until it hands it back.
   - Pros: writers barely change; the data flow is obvious; a packet can be dumped and compared.
   - Cost: one copy per frame on the main thread, which is the thread we are relieving. Bounded by about a few hundred instance records plus the vectors. Measured at the checkpoint.
2. **Render-owned state updated by a command stream.** Every binding becomes "record a command"; the render thread replays commands into its own state. No per-frame copy, but every one of ~110 binding names changes shape. Ordering bugs between commands and reads are easy to make, and a Python read of render state then needs its own main-side copy anyway. Rejected: more surface, same main-side copy for reads.
3. **Double-buffered globals** (every `g_*` has a front and a back, swapped at publish). Persistent state must be copied forward each swap, or every writer must write both. This is option 1 with the copy hidden and harder to see. Rejected.

## 6. Design

### 6.1 Thread ownership

| Main thread | Render thread |
|---|---|
| GLFW init, window creation, `poll_events`, key/mouse/cursor queries, cursor lock/shape, fullscreen, window size | The GL context (made current here after creation and never on main again) |
| CEF initialise and `pump()`, `OnPaint` into a CPU bitmap, JS→Python handlers | CEF texture upload and composite |
| Embedded Python, the sim, all render-feed writes, building and publishing the packet | Every pass, RTT, post, letterbox, star map, `swap_buffers`, swap interval |
| CPU-side asset decode (`load_model` returns a usable `Model` with CPU data at once) | GPU uploads and frees from the resource queue |
| Animation evaluation, transform sweep, render-space resolve, attached-light resolve (all CPU; Python reads them) | GPU timer queries and the render-side profiler scopes |
| Minor and near rock-field steps (gameplay) | PNG and probe readbacks, delivered asynchronously |

**Rules:**
- The render thread never takes the GIL and never calls Python.
- Everything a Python caller reads is main-side data.

### 6.2 Pipeline and pacing

- **Strictly one frame of latency** (Mark's decision 2). The main thread builds N+1 while the render thread draws N. After publishing N+1, main **waits until the render thread has taken it** before starting N+2. A packet is therefore never queued behind another, and the frame period is max(main, render).
- A queue slot that would let main run up to two frames ahead was considered and not adopted. It would smooth the light/heavy alternation of frames with and without a sim tick, but it costs a second frame of latency. Revisit only if stage-7 numbers show that alternation costs more than 15% (claude's call, 2026-12-03, from the review).
- The render thread waits for a packet, drains the resource queue, draws, swaps (under vsync, the swap blocks only the render thread) and hands the packet back for recycling.
- Both waits get profiler rows (`main.wait_render`, `render.wait_packet`). Those rows are how we see which half is the bottleneck.

### 6.3 The frame packet

Contents, by category (the builder finalises the list from `reset_frame_state` and the globals list):
- **Views:** both cameras (space and bridge), the render origin, DOF, framebuffer size and the frame dt.
- **Instance draw records:**
  - world matrix and translation, visibility and hide mask, scale, flags, fades;
  - bone palette and node overrides;
  - a reference to the instance's model;
  - hull-damage and decal blocks by version;
  - per-instance render toggles (atmosphere, surface, officer face, glow regions, emissive).
- **Per-frame vectors:** dynamic lights (resolved), particles, torpedoes, beams, shockwaves, hit VFX, shield hits, suns, backdrops, nebulae, flares, dust planets, running lights and levels, hull discharges.
- **Scene settings:** lighting, bridge lighting, probes, spots and alert state; viewscreen sources, target and bars; letterbox; reticle; star map; SPV/hologram overlays; every render toggle and dial that `frame()` reads.
- **Rock fields:** the draw-side state of the minor, near, far, speck and puff fields after main's step.
- **CEF:** the generation of the newest painted bitmap and the dirty rects since the last upload (see 6.7).
- **Requests:** a PNG, a probe dump, a swap-interval change, a bridge probe capture.

Each field the renderer reads moves into the packet. The main-side writers keep their current bindings and write the main-side scene. Only the readers in `frame()` change.

### 6.4 GPU resource queue

- `load_model` and the other GL-at-call-time bindings (§4) split in two:
  - a CPU part on main that returns at once, so `model_aabb` and friends work the same call;
  - an **upload job** pushed onto a main→render queue.
- The render thread drains the queue at the start of each frame, before drawing any packet that references the result.
- Model and texture handles are stable: no vector reallocation while the other thread reads. `g_loaded_models` becomes stable storage.
- Frees are queued too. A GPU object is freed only after the last packet that referenced it has been handed back.
- `far_pump_atlas_uploads`'s budget moves to the render thread. Lazy texture loads that happen during drawing today (`ensure_texture`, particle textures) stay render-thread-local.
- Between packets, the render thread drains the queue while it waits. A long synchronous load on main (a mission swap, the warp preload) then has its uploads done in parallel instead of serially: a side benefit.

### 6.5 Sim work and Python-read state move out of `frame()`

- `step_minor_field` and `step_near_field` run on main as part of publishing, **in the same position relative to the sim as today**: after the sim, with contacts drained by the next frame's sim. Rock-contact timing is unchanged. The golden fights do not cover rocks, so the builder adds a headless check that the contact stream matches the base for a scripted rock scene.
- The transform-store sweep, `resolve_render_space`, attached-light resolution, `propagate`, `update_animations` and `update_bridge_node_anims` also run on main during publishing, in today's order. Python's same-frame and next-frame reads then see exactly what they see today. `get_instance_head_center` and `instance_node_world` read main-side data with today's timing.
  - Cost: this work moves onto the main thread. The checkpoint measures it. If it is large, animation is the first candidate for the later job system, not for the render thread, because Python reads it.
- `drawn=True` reads use the main-side instance state.

### 6.6 Readbacks

- `request_frame_png`, the nonfinite probe, `read_pixel` and bridge probe status become asynchronous: requested in a packet, delivered back on a render→main queue.
- A blocking `wait_for_render()` (flush: wait until every published packet has been drawn and every queued upload has run) serves:
  - screenshots;
  - tests that read pixels after a frame;
  - `read_pixel`, which keeps its synchronous signature by flushing first.
- **Accepted readback change:** `far_pump_atlas_uploads` returns the count pending at the last `frame()` (the render side publishes it), where it used to return the count after its own work. It lags one frame, never early: a prefetch just requested reads as at least 1 until the render thread has started it. Its callers (`far_tier` reconcile, the warp preload) pump until 0, so they stop one frame later at worst. Docstrings at `engine/renderer.py` and `engine/rocks/far_tier.py` say so.
- GPU timer results are already polled from a 3-frame ring (`frame_timer.cc:342`). The timer becomes render-thread-owned; the host-side profiler scopes stay main-thread-owned. The profiler reports both threads (§6.9).

### 6.7 CEF

- `pump()` stays on main, after `poll_events`, as today (the NSApp event-queue order at HB:2970).
- `OnPaint` writes into the main-side bitmap. At publish, the packet takes the dirty rects since the last publish and a reference to an immutable copy of the bitmap (or of the dirty region). The builder picks whichever is cheaper. A two-bitmap swap with dirty-rect union is the expected choice.
- The render thread uploads and composites.
- JS→Python handlers keep running inside the main frame. They no longer run with GL current, so a handler that touched GL (fullscreen, MSAA, mission swap) now goes through the main-side scene, the resource queue or a packet request like everything else.

### 6.8 Window

- Fullscreen, resize, cursor and key state stay on main.
- The packet carries the framebuffer size; the render thread resizes targets lazily, as `frame()` does today (HB:1878).
- `glfwSwapInterval` needs the context, so a swap-interval change is a packet request. Fullscreen re-applies it (`window.cc:309-312`).
- `glfwMakeContextCurrent(nullptr)` on main after `init()`, then current on the render thread.

### 6.9 Profiler

- The frame profiler reports two threads:
  - main rows: today's Python rows plus `publish` and `main.wait_render`;
  - render rows: today's `r.frame` children plus `render.wait_packet` and `render.uploads`.
- The report's headline is the frame time (main loop period) and which side waited.
- `docs/reference/engine/frame-profiler.md` is updated in the same change. Its readers must know that Python and render rows no longer nest or add.

### 6.10 Lifetimes

- `reset_frame_state` (init and shutdown), `shutdown` and the first-run `paths.configure()` re-entry each **drain the render thread first** (`wait_for_render`). After that they reset both sides. So do the asset-path setters (`set_game_root`, `set_project_asset_root`, `set_asset_overrides`), whose values the draw's lazy loads read.
- **A mission swap needs no drain** (as built; this section first listed it). A packet holds a world snapshot and `shared_ptr`s to the models it draws, so nothing a swap clears on main is freed under a packet: a GPU free waits in the queue until every packet that may name it has retired (§6.4). `reset_frame_state` does not run on a swap, only at init and shutdown. The stress test's 19 real swaps (§11, stage 5) were clean.
- The pre-boot panel loop (`_run_preboot_panel`, HL:10102) and the boot notice use the same publish path. While main is inside a long synchronous load, the render thread has no new packet and presents nothing new; that is today's frozen-frame behaviour.

### 6.11 Inline mode, tests and headless runs

- An **inline** mode runs the render step on the calling thread at publish. It exists for pytest host tests, gtests and the stage-4 image captures, which need a frame finished when `frame()` returns.
- It is chosen by the test harness, not by players. It is not in Developer Options or settings.
- The game runs threaded, **including headless game runs** (`OPEN_STBC_HOST_HEADLESS=1`). Every perf capture is a headless game run, so inline headless runs would measure nothing. The tests that read back after `frame()` (about 48 in `tests/host` and 2 in `tests/integration`) are repaired at the end, against inline mode or `wait_for_render()`.
- At least one test drives the threaded mode under stress (§7, stage 5).

### 6.12 Apple's multithreaded GL engine

`kCGLCEMPEngine` stays as is through the checkpoint. After the thread is on, the builder measures with and without it on the render thread, and keeps whichever gives the shorter frame at 128 ships. Mark is told the result.

## 7. Stages

The build may be broken between stages 1 and 3 (Mark's ruling). Commit at every step anyway.

**Every launch of `./build/dauntless`** asks Mark first, because this is the shared perf machine. That covers the stage-0 and stage-7 captures, the `kCGLCEMPEngine` A/B, and the stage-5 stress run if it runs the game binary. Ask in batches where possible, so the work isn't held up between asks.

0. **Spike, then baseline.**
   - **0a. Spike first:** a throwaway, on the branch, before stage 1. Create the window and context on main, make the context current on a second thread, then draw and swap there while main polls events and pumps CEF. Exercise resize, fullscreen, Alt+Enter, minimise and restore, and dragging the window. **If it fails, stop and report to Mark before building stages 1-4**; those stages are not worth having on their own.
   - **0b. Baseline:** a fresh Release capture at 128 and 256 ships, `combat_stress`, uncapped, on `release/0.4` `1e0a65a2f`. Use the perf register's method, and record each frame's main-side and render-side split.
1. **Sim work and Python-read state out of `frame()`** (§6.5), still one thread.
2. **Resource queue** (§6.4). The queue drains synchronously at the start of `frame()`, still one thread.
3. **The packet** (§6.3, 6.6-6.10). `frame()` splits into `publish()` (main) and `render(packet)`, called back to back on one thread.
4. **Single-thread checkpoint.** Claude checks this alone; Mark need not look.
   - Golden fights A/B 11 of 11 identical.
   - Rendered-image comparison against `1e0a65a2f` for a fixed set of headless scenes: exterior combat, bridge, viewscreen, a planet with atmosphere, a rock field, a nebula, the SPV, CEF UI open. "Identical" means pixel-identical except where a documented ordering change makes a one-frame difference.
     - Today nothing runs on a fixed clock: `frame()`'s dt, phasers, shield-hit stamps and animation clips read `glfwGetTime()`, and the tick accumulator runs on wall time. So a **test-only fixed clock** is added on the branch in stage 1. Every render-side time source and the frame dt read it, and it advances by a fixed step per frame. The base gets the same hook as a temporary, uncommitted patch in a detached comparison worktree.
     - If patching the base proves impractical, fall back to two comparisons: (a) head inline against head threaded, pixel-exact, on the fixed clock; (b) base against head inline with a small per-pixel tolerance, every difference over tolerance explained. (Claude's call, from the review.)
   - Focused tests for touched modules.
   - The publish copy cost, measured.
5. **Render thread on.**
   - The GL context moves.
   - The mailbox and the waits are added.
   - A stress test runs 10,000 frames of a busy scene threaded, with randomised main-side delays, and checks every packet's draw records against the main-side scene at publish. It should also run under ThreadSanitizer on Linux or macOS if the toolchain allows; the builder decides.
6. **Tests repaired** (§6.11). Tree guards plus focused tests are green; no gate runs (per CLAUDE.md).
7. **Measure.**
   - Same captures as stage 0, plus the `kCGLCEMPEngine` comparison.
   - Perf register signals.
   - Docs: `frame-profiler.md`, this spec's outcomes section, CLAUDE.md rows that become wrong (frame profiler, ship-attached dynamic lights "resolved in `frame()`", letterbox, keyboard capture).
8. **Mark's live check.** It covers:
   - the campaign: E1M1 bridge and intro, a warp;
   - Quick Battle at 128+ ships;
   - the SPV and bridge editor;
   - pause and the mission picker;
   - fullscreen toggle, resize, Alt+Enter;
   - the first-run screen and boot notice.

   After that, the merge gate and merge on his go.

## 8. Success criteria

- At 128 and 256 ships (Release, uncapped), the mean frame period is lower than the stage-0 baseline's mean CPU frame.
  - It is also within 15% of the mean over frames of max(main busy, render busy), where:
    - main busy = the main loop period minus `main.wait_render`, so it **includes** `publish` and the work stage 1 moves onto main;
    - render busy = the render loop period minus `render.wait_packet`.
  - Both come from the threaded run's own rows. The stage-0 split is used only to explain the result, not to judge it.
- Golden A/B is 11 of 11 identical.
- The stage-4 image comparison is clean.
- The stage-5 stress test is clean.
- Mark's live check passes with no visual or input difference beyond the agreed one frame.

## 9. Risks

- **The publish copy eats the win.** The main thread may become the bottleneck, with the copy on top. Mitigation: version-shared blocks for large data; measure at the checkpoint before turning the thread on.
- **A missed render global** read by the render thread while main writes it: an intermittent glitch. Mitigation:
  - the packet is the render thread's only input, enforced by moving every `g_*` the passes read behind the packet;
  - a debug check that asserts the render thread never touches main-side scene globals (thread-ident asserts in accessors);
  - the stage-5 stress test.
- **Main-thread waits under vsync.** With swap interval 1, the render thread blocks in swap. Main then waits once it is one packet ahead, so at 60 Hz the frame time is still 16.6 ms; this is expected. Uncapped measurements show the gain.
- **macOS GL on a secondary thread with GLFW/Cocoa.** Context creation and window events stay on main. `NSOpenGLContext update` on resize may need main-thread coordination. Check early in stage 5 with a minimal spike on the branch.
- **CEF bitmap copy cost** at large window sizes. Use dirty rects.

## 10. Left to the builder

- The exact packet layout and field list, and the copy-versus-version decision per field.
- The bitmap handover mechanism for CEF.
- Queue implementations, and how stable handles are stored.
- Profiler row names (keep §6.9's meaning).
- The scene list for the image comparison (cover §4's passes).
- Whether ThreadSanitizer runs in stage 5.
- Where in `HL` the `publish` call sits, provided §6.5's order is kept.

## 11. Outcomes

### Stage 0a spike (plan Task 0)

The spike is built: `native/tools/render_thread_spike/`, behind `DAUNTLESS_BUILD_SPIKES`.

**Verdict (2026-12-04, corrected).**
- The render thread takes the CGL lock over its draw. That is Apple's contract, not a fix for a stale surface.
- Main takes no lock of its own.
- The only effect the spike saw is a one-frame size race during a resize.
- Four runs, in order, all in `~/Documents/dauntless-perf/`.

1. **`rt-spike-batch-20261204-1412`.** Setup: `--auto --no-fullscreen --repeat 3`, 10 runs a side, alternating.
   - No lock: 10 of 10 FAIL, 50 mismatches. Lock (main's ops and poll, plus the render thread's draw): 10 of 10 PASS. GL errors: 0. Hangs: none.
   - First reading (wrong): grows to 1280x800 left the context on a stale surface. The mismatch line printed the size the *frame* used, which made it look like a grow.
   - Later logging shows the failing ops are the even-numbered ones, which are **shrinks** to 640x480.
2. **`rt-spike-recheck-20261204-1439`.** The narrow design: the render thread locks its draw, and main relies on AppKit's lock inside `update`.
   - Narrow: 8 of 10 FAIL, 14 mismatches. No-lock controls: 5 of 5 FAIL, 34 mismatches.
   - A sampled stack (macOS 26.6) shows `-[NSOpenGLContext update]` takes the lock itself: `update` -> `-[NSOpenGLContext lock]` -> `CGLLockContext`.
3. **`rt-spike-matrix-20261204-1448`.** Runs `--main-lock=none|ops|poll|both` against `--render-lock=none|draw|swap`, 5 runs each:

   | main / render lock | runs failed (of 5) | mismatches |
   |---|---|---|
   | ops/draw | 0 | 0 |
   | ops/swap | 0 | 0 |
   | both/draw | 0 | 0 |
   | both/swap | 0 | 0 |
   | none/draw | 3 | 5 |
   | poll/draw | 3 | 5 |
   | poll/swap | 5 | 13 |
   | none/none | 5 | 12 |

   Locking main's **ops** is what hides the mismatches.
4. **`rt-spike-snapback-1506`.** No lock, 2 runs, 8 mismatches, with size logging. Findings:
   - Grows settle at 1280x800 and pass.
   - Every mismatch is a shrink: `frame_used=1280x800`, `g_fb_at_readback=640x480`, `drawable_probe=640x480`, the callback 0 frames ago.

**The reading: a one-frame race in the size variable, not a stale surface.**
- With the displays asleep, the swap does not block, so the render thread runs uncapped at thousands of frames a second.
- A resize op is one synchronous `[NSWindow setFrame:display:]` on main, about 1 ms, and the framebuffer-size callback fires inside it.
- So a frame that begins before the op, reading the old size, finishes after it. It draws at the old 1280x800 into the new, smaller 640x480 surface, and the centre reads black.
- The next frame is correct, and nothing persists.
- Locking the ops stops a frame from straddling one, which is why `ops/*` passes.

**Rulings (2026-12-04):**
- **(a) Keep the render-side lock.** It is Apple's documented contract for a context used from two threads: AppKit takes the lock inside `update` on main, which only protects anything if the render thread takes it too. Built: `render_side_draw` holds `renderer::GlContextLock` over the drain, `render_packet`, the CEF release and the swap, on the threaded and the inline path. The idle and exit GPU-queue drains, and the profiler's GPU-timer GL, take it in short holds. It is never held across the packet wait.
- **(b) No main-side lock.** The only effect observed is a one-frame mis-scale during an active resize, which Mark judges in Monday's live drag test. GLFW is not patched: a patch around `update` was built and then dropped, since AppKit already locks there.

**Follow-up.**
- If Monday's live drag shows a visible glitch, lock main's window ops and its poll (matrix `both/*`: 0 failures), at the cost of main waiting on the draw.
- The poll is needed as well as the ops because a mouse drag resizes from AppKit's live-resize loop inside `glfwPollEvents`, where there is no op call to wrap.

**Still unverified:** every spike run so far had the displays asleep. That leaves two gaps:
- the full-screen ops never ran (`--no-fullscreen`; GLFW lists no monitor);
- the vsync-paced behaviour (a swap that blocks, a render thread at the display rate) was never seen.

**Recursion.** The CGL lock is recursive on one thread, and nothing nests it. `gl_context_lock_test` pins both the recursion and that a resize or move on main waits while another thread holds the lock.

**Docs:** `docs/reference/engine/render-thread.md`, "CGL lock".

### Stage 4 checkpoint (plan Task 8), 2026-12-03

- **Image and contact A/B** (`tools/render_ab.py --base 1e0a65a2f`):
  - Setup:
    - HEAD at `c09a9e774`, running inline.
    - The base gets Task 1's render clock as an uncommitted patch, plus one `advance_render_clock()` call after the `now` read. HEAD has called it from `publish()` since Task 7.
    - Both sides run on the fixed 1/60 s clock, with the native game RNG seeded to 0.
    - Each side runs twice per scene, and only base's own run-to-run noise excuses a base-vs-HEAD difference.
  - Results:
    - **Pixel-identical, with no noise on either side:** `combat_exterior` (16 ships), `viewscreen_target`, `vesuvi`, `rock_field` and `spv`. In `rock_field` the 6 drained contacts are identical in content as well.
    - **`e1m1_bridge`:** this scene is nondeterministic on both trees. The bridge Lottie panels render on a worker thread, and `BridgePanels` uploads whatever that thread has finished, so the console screens land in one of a few states at random. Over six runs per side:
      - frame 60 has a single state;
      - frames 240 and 480 each take 3-4 distinct states, and the common states occur on both sides. At frame 240 the most common state occurs 4 times on each side; at frame 480 it occurs 3 times on base and 4 on HEAD.
      - Every differing pixel lies on the console strips where base's own runs differ.

      This is not a branch change. Two runs per side are too few to mask Lottie noise, so this scene needs more runs, or the panels frozen, to certify on its own.
    - **`pause_cef`:** unsupported headless. CEF starts only inside `build/dauntless`. Task 9's tests and Mark's live check cover the CEF handover.
  - The first run's differences all came from the harness. The base clock was never advanced, and the game RNG was seeded from `random_device`. Diagnosis: `.superpowers/sdd/2026-12-03-render-thread/task-8-diagnosis.md`, a session-local file.
- **Golden fights A/B** (`tools/golden_ab.py --base 1e0a65a2f`): 11 of 11 identical.
- **Publish cost:**
  - Setup: Release `build-release/`, headless, inline, muted, 128-ship `combat_stress` exterior, 1,500 frames.
  - Mods: an empty mods folder. An incomplete mod ship opens the pre-boot Mods screen, which waits forever when headless.
  - Results:
    - `build_packet` (the copy) costs 0.041-0.045 ms a frame and `prepare` 0.006-0.008 ms, well under the 0.5 ms budget, so no further member needs converting to `Cow`.
    - The draw is 2.66 ms, of which `space` is 1.59 and `bloom` 0.68.
    - The loop was pinned at 16.6 ms by `cef.pump`, at about 3.2 ticks a frame, so whole-frame numbers are not comparable with SIG-242. Stage 7 measures that.
  - Log: `~/Documents/dauntless-perf/rt8-publish-cs128-exterior-20261203-1912.log`.

### Stage 5 (plan Tasks 9-10)

- **Render thread:** owns the GL context, with strict one-frame pacing. Main waits in `main.wait_render` until the render thread has taken N+1. The thread wakes on a GPU-queue push. Failures surface as `RuntimeError("render thread: …")`; lifetime boundaries log rather than throw, so teardown still runs. Tests cover the resize mid-frame case (`DAUNTLESS_RENDER_TEST_RESIZE_AT`).
- **Stress test** (`tests/host/test_render_thread_stress.py`, `DAUNTLESS_RENDER_CHECKSUM=1`):
  - Scene: 10,000 threaded frames of 64-ship `combat_stress`, with 19 mission swaps and 19 load/destroy cycles.
  - Clean run: 0 checksum mismatches.
  - The swaps run with no render drain, and none is needed: packets hold world snapshots and `shared_ptr` models, so a swap frees nothing a packet draws (§6.10).
  - Mutation proofs:
    - The draw aliasing main's live world: 1,966 mismatches in 2,000 frames.
    - A no-clone `Cow::mutate`: 17 mismatches in 10,000 frames, all caught only by the after-draw recheck.
- **ThreadSanitizer:** a separate `build-tsan` tree. The venv Python runs with the TSan runtime inserted.
  - A 1,200-frame stress run gave 0 reports. The positive control (the aliasing mutation) gave 12.
  - Python, CEF and the system GL are not instrumented.

### Stage 7 measure (plan Task 13), 2026-12-03

Perf register C-700..C-709 and SIG-262. Release, headless, muted, 1,500 frames, base `1e0a65a2f` against the tip `18d36a9fe`, two runs a side, interleaved.

- **Every run is pinned at 16.6 ms** by `cef.pump` (perf register M-7), on both sides. So §8's first criterion (frame period below the baseline) cannot be read headless. The register's convention reads the CPU frame instead:

  | Ships | Base CPU frame (`loop − cef.pump`) | Tip main busy (`loop − cef.pump − main.wait_render`) | Tip render busy |
  |---|---|---|---|
  | 128 | 8.40 / 7.52 ms | 5.88 / 5.95 ms | 3.68 / 3.35 ms |
  | 256 | 12.58 / 12.48 ms | 8.72 / 8.69 ms | 4.81 / 4.71 ms |

- **Main is the bound at both sizes.** The CPU cost of the threaded frame, max(main, render), falls about 25% at 128 ships and about 30% at 256.
- **§8's second criterion** (frame period within 15% of max(main busy, render busy)) needs an uncapped frame. It is checked in Mark's live run, windowed with vsync off.
- **Finding for B:** at 128 ships, every main-thread row is 15-50% slower per tick with the render thread running (`sim` 3.2 → 4.1-4.4 ms a tick), although the code is identical. This reads as contention from the second busy thread (inferred, not traced). It does not show at 256. Candidates: QoS and core placement of the two threads, shared cache. The net CPU frame still falls. Investigated 2026-12-04: see "Main-thread contention investigation" below (perf register SIG-264..SIG-268, A-5).
- **`kCGLCEMPEngine`:** off is slower on both threads (main 6.4 / 7.0 ms, render 4.3 ms, at 128). It stays on (§6.12).

### Main-thread contention investigation (2026-12-04)

Perf register C-714..C-765, SIG-264..SIG-268, issue A-5. Release, headless, 128 ships (256 where named), interleaved, two or more runs a side.

- **H0, real or cross-binary?** Real. The same binary, threaded against `DAUNTLESS_RENDER_INLINE=1`: `sim` a tick 4.28 against 3.35 ms (+28%), C++ kernels included (SIG-264).
- **H1, the 1 ms idle poll:** not the cause. `hand_over`, `stop` and `post_profiler` already kick the condition variable the idle wait sleeps on, so a packet is never held back by the poll. A 50 ms backstop gained nothing (SIG-265). `kIdleWait` stays 1 ms.
- **H2, QoS:** main is already USER_INTERACTIVE. The render thread at USER_INTERACTIVE draws ≈ 0.4 ms faster at 128, but main does not move outside the noise; BACKGROUND puts the draw on the E-cores (18 ms). No change (SIG-266).
- **H3, `kCGLCEMPEngine`:** off does not help main and slows the draw; it stays on. **The CGL lock** costs nothing measurable against `72b1c7b38` (SIG-268).
- **H4, the cause:** the draw overlapping main's sim. With the overlap removed (the draw skipped, or the packet handed over before `cef.pump` so the draw runs in main's pump wait) the slowdown goes: hand-over-first gives main CPU frame 4.48 against 6.22 ms, `sim` a tick 2.94 against 4.25, render busy 2.76 against 3.80 (SIG-267). The probe clock explains ≈ 6-10%; the rest is inferred to be the shared P-cluster (L2, memory bandwidth).
- **Not committed.** Hand-over-first shows the previous pump's CEF bitmap with this frame's scene (the HUD one frame behind), and it only helps frames with slack. A version that keeps the HUD in step is issue A-5, for Mark to rule on.

### Windows / Linux consolidation branch: checklist

- **Win32 modal move/resize loop.** `glfwPollEvents` blocks inside it.
  - Main then stops publishing, and the render thread idles on its 1 ms wait. Nothing deadlocks, because no render-side wait depends on main.
  - Check that the picture doesn't freeze for longer than it does today, and that `hand_over` resumes cleanly afterwards.
- **Driver behaviour with the GL context current on a second thread.** Both Windows and Linux/Mesa: context unbind/rebind at `RenderThread` start and stop, `wglMakeCurrent` and `glXMakeCurrent` from the render thread, and swap from a non-main thread.
- **Swap interval.** `set_fullscreen`'s swap interval goes through a packet request. Check it takes effect on the render thread on each driver.
- **Lock points.** The CGL lock is macOS-only (`renderer::GlContextLock` is a no-op elsewhere; `render-thread.md` "CGL lock"). Decide whether Windows or Linux need any lock around a resize.
- **Tests to run on Linux:** the Task 0 spike (`DAUNTLESS_BUILD_SPIKES=ON`), and `tests/host/test_render_thread.py` (the platform smoke test, spec decision 4).
- **CI:** none exists yet. When it does, run the render-thread tests threaded.

### Final checks at the tip (2026-12-04, `fd830fe6e`)

- **Golden fights A/B** (`tools/golden_ab.py --base 1e0a65a2f`): 11 of 11 identical.
- **Image and contact A/B with HEAD threaded** (`tools/render_ab.py --base 1e0a65a2f --head-threaded`). Each HEAD child asserted that it ran on the render thread.
  - `combat_exterior`, `viewscreen_target`, `vesuvi`, `rock_field` and `spv` are pixel-identical to base, with no noise. The 6 contacts in `rock_field` are identical.
  - `e1m1_bridge` differs only on the console strips, as it did inline. At frame 240, 34 px differ by at most 2 levels. At frame 480 the difference is "noise only". The cause is Lottie panel noise, which both trees share.
- **ThreadSanitizer at the tip:** 0 warnings in 1,200 threaded frames, with `DAUNTLESS_RENDER_CHECKSUM=1`. 0 checksum mismatches, including during the draw.

### Stage 8: Mark's live check (2026-12-07, Debug `build/`, branch rebased onto release/0.4 at `1aeae3a98`)

Displays awake, windowed, render thread on. **Every item passed; Mark noted no issues.**

- Boot notice; E1M1 bridge intro and a warp.
- Window: edge drags (growing and shrinking, slow and fast), moving, fullscreen on and off with Alt+Enter, minimise and restore. No visible one-frame mis-scale was reported, so main takes no CGL lock of its own (stage 0a ruling stands).
- Pause menu and Load Mission; a large Quick Battle. Mark: performance is "noticeably improved". His screenshot shows 74 fps / 13.5 ms at 3840×1200 in the Debug build (an observation, not a perf-register capture).
- Ship Property Viewer and Bridge Editor picking.
- First-run screen (an invalid `DAUNTLESS_GAME_DIR`).

### Awake runs after the live check (2026-12-07, displays awake, no screen lock during any run)

- **fps, Release, windowed, vsync off, 128 ships** (C-766..C-771, SIG-269): every run sits at the 120 Hz display cap. Main's CPU frame: release/0.4 6.27 / 6.64 ms, branch 3.13 / 2.93, branch inline 6.21 / 5.94. `sim` a tick does not slow beside the draw (branch 3.59 / 3.34 against inline 3.29 / 3.39), so issue A-5 is not built.
- **Spike with fullscreen** (`rt-awake-20261207-0946`, `rt-spike-hang-20261207-0955`): the game's locking (render thread over draw and swap, main none) passed 4 of 5 runs, with one pixel mismatch and no hang in that batch. One earlier run ended "hang after op 5". It was main starved of the lock by the spike's free-running render loop (the render thread drew 110-350 frames during each slow op), not a deadlock. Releasing the lock before the swap failed pixels on every run. The spike gained `--render-lock=noswap` and a `sample` of itself on a hang (`SPIKE_SAMPLE_FILE`).
- **The game under scripted window ops** (`rt-game-ops-20261207-1013`, 58 ops, Release): no frame of 40 ms or more at a resize, move, minimise or restore. Fullscreen on and off cost ≈ 0.55 s each on main while the render thread waited for a packet (SIG-270). Whether release/0.4 pays the same is not measured.

The render-thread branch was rebased onto release/0.4 on 2026-12-06, before it merged (`5ba529004`). Hashes this section cites from before that rebase name the binaries actually measured; their merged equivalents are `72b1c7b38` → `116b43031`, `4e297afe3` → `20af5689d`, `5da9b4c91` → `e11fc5329`, `fd830fe6e` → `e19be1df4`, `c09a9e774` → `77bc68dbc`, `18d36a9fe` → `ff7125464` (the same changes, on top of release/0.4's newer commits).
