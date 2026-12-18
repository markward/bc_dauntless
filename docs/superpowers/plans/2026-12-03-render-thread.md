# Render Thread Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One dedicated render thread owns the GL context and draws frame N from an immutable packet, while the main thread (window events, CEF pump, Python, sim) builds frame N+1.

**Architecture:**
- Today's monolithic native `frame()` splits into three parts:
  - `prepare_frame()`: main thread, CPU only; everything Python reads;
  - `publish()`: main thread; builds a `FramePacket` and hands it over;
  - `render_packet(const FramePacket&)`: render thread, all GL.
- GL work that bindings do at call time today becomes jobs on a main→render `GpuQueue`, or a blocking `render_call`.
- The draw code moves into its own translation unit, which can only see the packet. That is how "the render thread reads nothing else" is enforced.

**Tech Stack:** C++17, GLFW 3, OpenGL 4.1 core, pybind11, CPython 3.11, CEF (OSR), gtest, pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-render-thread-design.md`. Read its §4 (today's code, with line references) before any task.

## Global Constraints

- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/render-thread`, branch `ws/render-thread`, base `release/0.4` `1e0a65a2f`. Never `cd` to the main checkout.
- **The build may be broken between Tasks 2 and 7** (Mark's ruling). Commit at every step anyway. From Task 8 on, the build and the focused tests must be green.
- The render thread never takes the GIL and never calls Python.
- Everything a Python caller reads is main-side data, with today's timing (spec §6.5).
- **Strictly one frame of latency.** After publishing N+1, main waits until the render thread has taken it (spec §6.2).
- Every platform runs threaded. Inline mode is test-only, chosen by `DAUNTLESS_RENDER_INLINE=1`. It is not in settings and not in Developer Options. Headless game runs (`OPEN_STBC_HOST_HEADLESS=1`) are threaded.
- The sim must not change: `tools/golden_ab.py --base 1e0a65a2f` reports 11 of 11 identical at Tasks 8 and 13.
- **Banned git commands** (CLAUDE.md "Shared checkout"): `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage explicit paths. Commit with `git commit -F <file> -- <paths>`. End messages with:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_0179sU68wFSt9nB844vnBJSn
  ```
- Mutation proofs: `cp` backup, mutate, run, `cp` restore, `diff` clean.
- **Build** with `cmake --build build -j8` from the worktree root. Never use bare `-j`. Never change `CMAKE_BUILD_TYPE`. Never run cmake inside `native/`.
- **Tests: focused only.** Run the files each task names, plus the tree guards: `tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`. Never run a whole suite or either gate; only the controller runs the merge gate, at the end. ctest: `ctest --test-dir build -R <pattern>`.
- **Never launch `./build/dauntless`** or the spike binary without Mark's OK; the controller asks. Subagents never launch either.
- Never use `uv run --active`. Use `uv run pytest <files>`.
- Hand-run gtests need `DAUNTLESS_GAME_DIR` set to the game path from `settings.json`.

## Review Focus

1. **A mission swap while a packet is in flight.** `reset_frame_state` drains the render thread before it clears anything, so no packet draws a freed model or an instance from the old mission. Test in Task 7.
2. **A model evicted on main while the render thread still draws a packet that references it.** The packet's `shared_ptr` keeps it alive, and its GL names are freed only after that packet retires. Test in Task 3.
3. **A window resize or fullscreen toggle mid-frame.** The render thread uses the packet's framebuffer size, never a live query; no GL error, no one-frame stretched image beyond what today shows. Test in Task 9 (headless resize via `glfwSetWindowSize`).
4. **A CEF paint arriving while the render thread uploads the previous bitmap.** The bitmap being uploaded is never written; no torn UI. Test in Task 7.
5. **An exception thrown inside `render_packet` on the render thread.** It is captured, the render thread stops cleanly, and the next `frame()` on main re-raises it as a Python `RuntimeError`. No hang and no `std::terminate`. Test in Task 9.

---

### Task 0: Spike — GL on a second thread under GLFW (throwaway)

Spec §7 stage 0a. **Stop and report to Mark if it fails.**

**Files:**
- Create: `native/tools/render_thread_spike/main.cc`
- Create: `native/tools/render_thread_spike/CMakeLists.txt`
- Modify: `CMakeLists.txt`: `option(DAUNTLESS_BUILD_SPIKES "throwaway spikes" OFF)`, and `add_subdirectory` under it.

**Interfaces:** none. Nothing links against it.

- [ ] **Step 1: Write the spike.**
  - Window creation: copy `native/src/renderer/window.cc:34-84`'s hints (GL 4.1 core, forward-compatible), including the `kCGLCEMPEngine` enable and its `DAUNTLESS_GL_MP_ENGINE=0` opt-out.
  - Main thread:
    - `glfwMakeContextCurrent(nullptr)`, then start the render thread;
    - loop on `glfwPollEvents()`;
    - `F` toggles fullscreen (`glfwSetWindowMonitor`), `Esc` quits;
    - each second, set the window title to both threads' frame rates.
  - Render thread:
    - `glfwMakeContextCurrent(win)`, `gladLoadGLLoader`;
    - each frame: read the framebuffer size from an atomic that a main-side `glfwSetFramebufferSizeCallback` writes, then `glViewport`;
    - clear to a colour cycling with time, draw a rotating quad, `glfwSwapBuffers`, swap interval 1;
    - log `glGetError` to stderr when it isn't `GL_NO_ERROR`.
  - Flag `--cgl-lock` (macOS only): wrap the render thread's draw and swap, **and** the main thread's `glfwPollEvents`, in `CGLLockContext` / `CGLUnlockContext` on the window's CGL context. This is Apple's documented rule for one context touched by two threads (the main thread's resize handling calls `[NSOpenGLContext update]`).
- [ ] **Step 2: Build.** `cmake -B build -S . -DDAUNTLESS_BUILD_SPIKES=ON && cmake --build build -j8 --target render_thread_spike`. Expected: it links.
- [ ] **Step 3: The controller asks Mark to run it** (`./build/native/tools/render_thread_spike/render_thread_spike`, then again with `--cgl-lock`). Each run takes about two minutes:
  - drag-resize the window continuously for 20 s;
  - toggle fullscreen with `F` 10 times;
  - minimise and restore;
  - drag the window between displays if there are two.

  **Pass:** no crash, no hang, no `GL error` line, no frame stuck at the old size for more than a moment after a resize.
- [ ] **Step 4: Record the verdict** in the spec's outcomes section: which variant passed. If only `--cgl-lock` passes, Task 9 must use the lock. Commit the spike and the outcome. If neither passes: **stop and report to Mark.**

### Task 1: Thread roles, the render clock, and the inline switch

**Files:**
- Create: `native/src/renderer/include/renderer/thread_role.h`, `native/src/renderer/thread_role.cc`
- Create: `native/src/renderer/include/renderer/render_clock.h`, `native/src/renderer/render_clock.cc`
- Modify: `native/src/renderer/CMakeLists.txt` (sources)
- Modify: every render-side `glfwGetTime()` caller:
  - `native/src/host/host_bindings.cc:1878-1890` (frame dt);
  - `:979` (`shield_hit`);
  - `:4950` and `:5107` (clip start times);
  - `native/src/renderer/phaser_pass.cc`;
  - any others found with `grep -rn glfwGetTime native/src` (list them in the commit message).
- Modify: `engine/host_loop.py:259` `_frame_clock`.
- Test: `native/tests/renderer/render_clock_test.cc` (add to `native/tests/renderer/CMakeLists.txt`), `tests/host/test_fixed_clock_env.py`.

**Interfaces:**
- Produces, in `namespace renderer`:
  - `void mark_main_thread();` — called once in host `init()`.
  - `void mark_render_thread();` — called by whichever thread runs `render_packet`.
  - `bool on_main_thread() noexcept;`
  - `bool on_render_thread() noexcept;`
  - Macros `DAUNTLESS_ASSERT_MAIN()` / `DAUNTLESS_ASSERT_RENDER()`. They abort with the function name in Debug and compile to nothing in Release. In inline mode one thread is both roles, so both asserts pass.
- Produces, in `namespace renderer`:
  - `double render_now() noexcept;` — `glfwGetTime()`, or the fixed clock.
  - `void configure_render_clock_from_env();` — reads `DAUNTLESS_FIXED_CLOCK_STEP` (seconds, > 0). Called in `init()`.
  - `void advance_render_clock() noexcept;` — adds one step in fixed mode, no-op otherwise. Called once per `publish()`.
  - `bool render_inline() noexcept;` — `DAUNTLESS_RENDER_INLINE=1`, read once at `init()`.
- Produces in Python: with `DAUNTLESS_FIXED_CLOCK_STEP` set, `host_loop._frame_clock()` returns `n * step` on its n-th call, so the tick accumulator runs on the same fixed clock.

- [ ] **Step 1: Failing gtest.** `RenderClock.FixedStepAdvancesOnlyOnAdvance`:
  - set the env to `0.01`, configure;
  - `render_now()` returns `0.0` twice;
  - after `advance_render_clock()`, it returns `0.01`.

  `RenderClock.RealClockWithoutEnv`: two reads are non-decreasing.
- [ ] **Step 2: Failing pytest.** `test_fixed_clock_env_drives_frame_clock`: set the env to `"0.02"` (monkeypatch), reload nothing; three calls of `host_loop._frame_clock()` return `[0.02, 0.04, 0.06]` (or `[0.0, 0.02, 0.04]`, consistently).
- [ ] **Step 3: Run both** and confirm they fail: `ctest --test-dir build -R RenderClock`; `uv run pytest tests/host/test_fixed_clock_env.py`.
- [ ] **Step 4: Implement.** Replace each render-side `glfwGetTime()` with `renderer::render_now()`.
- [ ] **Step 5: Run.** Both pass, and `tests/host/test_frame_rate_independence.py` still passes. Commit.

### Task 2: `prepare_frame()` — main-side CPU work out of the draw

Spec §6.5. The behaviour must be identical; only the code moves.

**Files:**
- Create: `native/src/host/frame_prepare.h`, `native/src/host/frame_prepare.cc`
- Modify: `native/src/host/host_bindings.cc:1865-1960`. `frame()` calls `prepare_frame()` first, then draws as today.
- Modify: `native/src/host/CMakeLists.txt`
- Test: `tests/host/test_attached_lights_resolve_ordering.py` (existing, must stay green); new `tests/host/test_prepare_frame_order.py`

**Interfaces:**
- Produces: `struct PreparedFrame { int fb_w, fb_h; double now; float dt; };` and `PreparedFrame prepare_frame();` in `native/src/host/frame_prepare.h`, namespace `dauntless::host`. In this order, exactly today's:
  1. framebuffer size and clock (`render_now()`);
  2. `sync_instance_transforms_from_store()`;
  3. `g_world.resolve_render_space(g_render_origin)`;
  4. `resolve_attached_dynamic_lights`;
  5. the stat-counter zeroing;
  6. `step_minor_field` and `step_near_field` (under their existing enable flags);
  7. `g_world.propagate()`;
  8. `update_animations`;
  9. `update_bridge_node_anims`.
- `frame_prepare.cc` reaches the `g_*` globals through a new internal header `native/src/host/host_globals.h`. Move the declarations of the globals that `prepare_frame` needs out of `host_bindings.cc`'s anonymous namespace into `namespace dauntless::host::globals`. Keep the names. Do not move any other globals in this task.

- [ ] **Step 1: Failing test.** `test_prepare_frame_runs_before_draw_and_once`: on a headless `init` with the profiler on, after one `frame()` the `profiler_scopes` list has exactly one `prepare` entry, and it comes before `space.opaque`. Add a `DAUNTLESS_FRAME_SCOPE("prepare")` around `prepare_frame()`.
- [ ] **Step 2: Run it** and confirm it fails (no `prepare` scope).
- [ ] **Step 3: Implement the move.**
- [ ] **Step 4: Run** the new test, `tests/host/test_attached_lights_resolve_ordering.py`, `tests/host/test_get_instance_head_center.py` and `tests/host/test_sim_pose_hit_tests.py`. All pass. Commit.

### Task 3: GPU resource queue and deferred asset uploads

Spec §6.4.

**Files:**
- Create: `native/src/renderer/include/renderer/gpu_queue.h`, `native/src/renderer/gpu_queue.cc`
- Modify:
  - `native/src/assets/include/assets/texture.h` and `.cc`;
  - `native/src/assets/include/assets/mesh.h` and `.cc`;
  - `native/src/assets/src/texture_upload.cc`, `mesh_upload.cc`;
  - `native/src/assets/include/assets/cache.h` (header comment: no longer "caller must have a GL context").
- Modify: `native/src/scenegraph/include/scenegraph/instance.h:165-168`: `face_tex_a/_b` become `int face_slot_a/_b`, indices into `Model::textures`, with `-1` = neutral. Update `World::set_officer_face`, the `set_officer_face` binding (HB:4911) and the draw site that reads them.
- Modify: `native/src/host/host_bindings.cc` `load_model_impl` (HB:1190), `spawn_test_character`, `assemble_officer`, `set_instance_decals` + `assets::DecalMaskCache`, and `init()`.
- Test: `native/tests/renderer/gpu_queue_test.cc`, `native/tests/assets/deferred_upload_test.cc`, `tests/host/test_deferred_model_upload.py`

**Interfaces:**
- Produces, in `namespace renderer`:
  ```cpp
  class GpuQueue {
  public:
      void push(std::function<void()> job);              // any thread; FIFO
      void defer_free(std::function<void()> free_fn);    // retired after the last published packet
      void note_published(std::uint64_t serial);         // main: packet `serial` handed over
      void note_retired(std::uint64_t serial);           // render: packet `serial` finished
      std::size_t drain();                               // render: run jobs, then eligible frees
      void drain_all_for_shutdown();                     // render: everything, ignoring serials
  };
  GpuQueue& gpu_queue();
  ```
  - A free pushed while the latest published serial is `S` runs at the first `drain()` after `note_retired(S)`.
  - Before any packet exists (S = 0), it runs at the next `drain()`.
- Produces, in `namespace assets`:
  - `Texture` and `Mesh` hold their GL names in a `std::shared_ptr<GpuNames>`, so the address is stable across moves.
  - `id()`, `vao()`, `vbo()` and `ebo()` call `DAUNTLESS_ASSERT_RENDER()`. They are read only by draw code.
  - `void set_gl_release_hook(std::function<void(std::function<void()>)>);`
    - When set, destructors hand their `glDelete*` to it instead of calling GL.
    - The host sets it to `gpu_queue().defer_free` in `init()`.
  - `upload_image` and `upload_mesh` (production uploaders) return the object at once with names 0, and `push` a job that creates the GL objects and fills the shared names. They keep `keep_cpu_data` behaviour unchanged.
- `Model` CPU data stays readable on main at once (`model_aabb` the same call); the existing tests for it must pass unchanged.

- [ ] **Step 1: Failing gtests.**
  - `GpuQueue.FreeWaitsForRetire`: publish 1, `defer_free(f)`, `drain()` → `f` not run; `note_retired(1)`, `drain()` → `f` ran once.
  - `GpuQueue.JobsRunInOrder`.
  - `DeferredUpload.NamesZeroUntilDrain`: needs `gl_fixture`. Upload a 2×2 image; `id()` is 0 (assert disabled in tests via `mark_render_thread()` on the fixture thread); after `drain()`, `glIsTexture(id())`.
  - `DeferredUpload.DestructorDefers`: destroy before drain; after drain, no GL error and the name was never created, or was created and freed.
- [ ] **Step 2: Failing pytest.** `test_model_cpu_data_immediate_gpu_deferred`: headless `init` with `DAUNTLESS_RENDER_INLINE=1`. `load_model` then `model_aabb` returns the same box as today (compare to a literal from `tests/host/test_model_aabb*.py`'s fixture model), and one `frame()` later the model draws (`hull_stats` draw count > 0).
- [ ] **Step 3: Run them** and confirm they fail.
- [ ] **Step 4: Implement.** In this task `frame()` calls `gpu_queue().drain()` first and `note_published`/`note_retired` around its own draw with a local serial counter. Single thread still.
- [ ] **Step 5: Review Focus 2 test.** `GpuQueue.EvictedModelOutlivesPacket` (gtest): hold a `shared_ptr<const Model>` copy (stand-in for a packet), drop the cache's reference, `drain()` → its textures are still valid; drop the copy, publish/retire → freed.
- [ ] **Step 6: Run** all of the above plus `ctest --test-dir build -R "Asset|Texture|Mesh|DecalMask"`. Commit.

### Task 4: The remaining GL-at-call-time bindings

Spec §4's list. Each one becomes either an async job (frequent or large) or a blocking `render_call` (rare and small).

**Files:**
- Create: `native/src/renderer/include/renderer/render_call.h`
- Modify: `native/src/host/host_bindings.cc` (bindings below), `native/src/renderer/system_nebula_pass.cc`, `dust_pass.cc`, `far_pass.cc`, `viewscreen_static_pass.cc`, `scuff_texture.cc`, `native/src/ui_cef/cef_lifecycle.cc`
- Test: `tests/host/test_gl_bindings_off_render_thread.py`

**Interfaces:**
- Produces: `template <class F> auto render_call(F&& f) -> decltype(f());`
  - In inline mode, or on the render thread, it runs `f` directly.
  - Otherwise it pushes a job and blocks on a `std::promise` until the render thread has run it.
  - It never holds the GIL while blocking: wrap in `py::gil_scoped_release` at the binding.
- Per binding:

  | Binding | Becomes |
  |---|---|
  | `set_system_nebula_profile`, `system_nebula_set_dials` | Store the profile; the pass rebuilds its textures on the render thread at the next draw where the profile generation changed. |
  | `dust_set_density` | Store density; rebuild on the render thread when it changed. |
  | `far_pump_atlas_uploads(n)` | Store the budget `n`; the render thread pumps that many per frame. |
  | `set_viewscreen_static_source` | Store paths; load lazily on the render thread. |
  | `prewarm_scuff_normal_texture` | `gpu_queue().push`. |
  | `msaa_max_samples` | Cached from `query_gl_caps` at `init()`, returned from the cache. |
  | `read_pixel` | `wait_for_render()` (Task 7), then `render_call`. |
  | `set_swap_interval` | A packet request (Task 7). Until then, `render_call`. |
  | `cef_initialize` | Creates `CefCompositePass` lazily on the render thread at the first composite. |
  | `far_set_catalogue` | `FarPass::drop_decodes` must not block main on the render thread's work: drop on the render thread at its next drain. |

- [ ] **Step 1: Failing test.** `test_gl_bindings_off_render_thread` runs threaded (`DAUNTLESS_RENDER_INLINE=0`), so main has no GL context. No test-only engine binding may be added: Mark had those removed.
  - Call each binding in the table on main. Assert there is no crash and no GL error.
  - Then `frame()` + `wait_for_render()`, and check the effect through each pass's existing stats binding where one exists. Otherwise check that the pass's rebuild profiler scope ran.

  This test can only run after Task 9: mark it `@pytest.mark.skip(reason="needs the render thread (Task 9)")`, and the Task 9 implementer removes the skip.
- [ ] **Step 2: Implement** each row.
- [ ] **Step 3: Run** `ctest --test-dir build -R "Nebula|Dust|Far|Viewscreen|Scuff"` and `uv run pytest tests/host/test_dust*.py tests/host/test_system_nebula*.py tests/host/test_far*.py`. All pass on one thread. Commit.

### Task 5: `FramePacket` — views, models, instances, per-frame vectors

Spec §6.3, first half.

**Files:**
- Create: `native/src/renderer/include/renderer/frame_packet.h`
- Create: `native/src/host/publish.h`, `native/src/host/publish.cc`
- Modify: `native/src/scenegraph/include/scenegraph/world.h` (snapshot), `instance.h` (copy-on-write members)
- Test: `native/tests/scenegraph/world_snapshot_test.cc`, `native/tests/host/frame_packet_test.cc`

**Interfaces:**
- Produces, in `namespace renderer`:
  ```cpp
  struct FramePacket {
      std::uint64_t serial;
      int fb_w, fb_h; double now; float dt;
      Camera camera, bridge_camera; glm::dvec3 render_origin; DofParams dof;
      scenegraph::World world;                                   // draw snapshot
      std::unordered_map<scenegraph::ModelHandle,
                         std::shared_ptr<const assets::Model>> models;  // every model `world` references
      std::vector<DynamicLight> dynamic_lights;                  // resolved
      std::vector<ParticleEmitter> particle_emitters;
      std::vector<TorpedoDraw> torpedoes; std::vector<BeamDraw> beams;
      /* shockwaves, hit VFX, shield hits, suns, backdrops, nebulae, lens flares,
         dust planets, hull discharges: the exact element types the passes take today */
      SceneSettings settings;                                    // Task 6
      FrameRequests requests;                                    // Task 7
      CefFrameRef cef;                                           // Task 7
  };
  struct CefFrameRef { const std::uint8_t* pixels = nullptr; int w = 0, h = 0, stride = 0;
                       std::vector<std::array<int,4>> dirty; std::uint64_t generation = 0;
                       int buffer = -1; };                       // pixels == nullptr: nothing new
  ```
  `CefFrameRef` lives in `frame_packet.h`, so the renderer never includes `ui_cef`.
  ```cpp
  ```
  Use the element types the passes already consume; do not invent new ones.
- Produces:
  - `scenegraph::World World::snapshot_for_draw() const;` — copies every slot, except that `Instance::anim` (the `SkeletalAnim` evaluation state) is left default in the copy. Draw code needs only `bone_palette`.
  - `Instance::hull_damage` and `Instance::decals` become `scenegraph::Cow<T>`:
    - `const T& get() const`;
    - `T& mutate()`, which clones when shared;
    - copying a `Cow` shares.

    Update every writer to `.mutate()` and every reader to `.get()`.
- Produces: `std::unique_ptr<FramePacket> dauntless::host::build_packet(const PreparedFrame&);` in `publish.cc`.
  - Per-frame vectors are `std::move`d out of their `g_*` globals, which are left empty. This matches today's per-frame rebuild; check each one is rebuilt every frame before moving, and copy any that is not.
  - The world is `snapshot_for_draw()`.
  - `models` resolves each distinct handle through `resolve_model`'s storage as a `shared_ptr`.

- [ ] **Step 1: Failing gtests.**
  - `WorldSnapshot.CopiesDrawStateNotAnim`;
  - `WorldSnapshot.CowSharesUntilMutate`: the snapshot and the live world share `hull_damage` until a `mutate()` on the live side, after which the snapshot is unchanged;
  - `FramePacket.HoldsEveryReferencedModel`;
  - `FramePacket.VectorsMovedOut`.
- [ ] **Step 2: Run them** and confirm they fail.
- [ ] **Step 3: Implement.** The draw code is not switched yet (Task 6).
- [ ] **Step 4: Run** the new gtests plus `ctest --test-dir build -R "World|Instance|HullDamage|DamageDecal"`. Commit.

### Task 6: The draw reads only the packet

Spec §6.3, second half. After this task the draw is a free function in its own translation unit, and it **cannot** see `host_bindings.cc`'s globals.

**Files:**
- Create: `native/src/renderer/include/renderer/scene_settings.h`, `native/src/host/render_frame.h`, `native/src/host/render_frame.cc`
- Modify: `native/src/host/host_bindings.cc:1960-3006`. The body moves into `render_frame.cc`. Every `g_*` the body reads becomes either a packet field or a render-owned object passed in.
- Modify: `native/src/renderer/frame.cc`. The lazy caches `g_model_radius_cache` (`:472`) and `g_mesh_boxes_cache` (`:509`) are render-thread-only: `DAUNTLESS_ASSERT_RENDER()` at their accessors. `g_decal_overrides` (`:372`) moves into `SceneSettings`. The `dauntless_*` toggle namespaces (`:61-330`) are read from `SceneSettings`.
- Test: `native/tests/host/render_frame_isolation_test.cc`, `tests/host/test_render_frame_reads_packet.py`

**Interfaces:**
- Produces:
  ```cpp
  struct RenderContext {   // render-thread-owned, built in init(), never touched by main after
      renderer::Window* window; renderer::Pipeline* pipeline; renderer::FrameSubmitter* submitter;
      /* every pass's unique_ptr, the viewscreen/main HDR targets, BridgePanels, the rock-field
         renderers' GPU-side objects */
  };
  void render_packet(RenderContext&, const renderer::FramePacket&);   // render_frame.cc
  ```
- Produces: `renderer::SceneSettings`, a plain struct.
  - Every scalar, toggle, dial and small descriptor that `frame()` reads today and Python sets through a binding: lighting, bridge lighting/probes/spots/alert, viewscreen sources/target/bars/static brightness, letterbox `covered`, reticle and text, star map state, SPV overlays (hologram, pins, gizmo, debug volumes), every `dauntless_*` toggle, the cloak and running-light levels, decal overrides.
  - Main-side setters write `globals::g_settings.<field>`. `build_packet` copies `g_settings` into the packet.
- Produces: the rock-field draw state.
  - `MinorField`, `FarField`, near field, `SpeckBand` and puffs each get `DrawState draw_state() const`: instance lists, fades and versions, whatever their render pass reads today.
  - `build_packet` stores them in the packet; the passes read only those.
  - Speck GPU uploads (`g_speck_uploaded_version`, HB:2208) become render-owned.
- **Enforcement:** `render_frame.cc` includes no host header except `render_frame.h` and `frame_packet.h`. `host_globals.h` is not included.
  - A CTest `RenderFrameIsolation.NoHostGlobals` runs `grep -n "host_globals.h\|g_world\|g_settings" native/src/host/render_frame.cc` through `cmake -P` and fails on any match.
- `frame()` is now: `prepare_frame()` → `build_packet()` → `gpu_queue().drain()` → `render_packet(ctx, *pkt)`, with the poll and the CEF pump where they are today. Task 7 reorders this.

- [ ] **Step 1: Failing isolation test.**
- [ ] **Step 2: Failing pytest.** `test_render_frame_reads_packet`: headless inline. Change the lighting, then call `frame()` twice, reading `request_frame_png` both times. The first image reflects the change: same-frame, as today, since in inline mode the packet is built and drawn in the same call.
- [ ] **Step 3: Implement.** This is the largest task. Work pass by pass, and commit after each pass compiles against the packet.
- [ ] **Step 4: Run** the isolation CTest, the new pytest, `ctest --test-dir build -R "Frame|Pass|Letterbox|Viewscreen|Bridge"` and `uv run pytest tests/host/test_letterbox*.py tests/host/test_viewscreen*.py tests/host/test_running_light*.py tests/host/test_hull_damage_bindings.py`. Commit.

### Task 7: `publish()`, CEF handover, readbacks, lifetimes, per-thread profiler

Spec §6.6-6.10.

**Files:**
- Modify: `native/src/host/publish.cc`, `native/src/host/host_bindings.cc` (the `frame` binding, `reset_frame_state` HB:1376, `shutdown`, `request_frame_png` HB:3034, the nonfinite probe, `read_pixel`, `profiler_*` HB:8446-8500)
- Modify: `native/src/ui_cef/cef_client.{h,cc}`, `cef_lifecycle.{h,cc}`
- Modify: `native/src/renderer/include/renderer/frame_timer.h`, `frame_timer.cc`
- Modify: `engine/core/frame_profiler.py`
- Test: `native/tests/ui_cef/cef_handover_test.cc`, `tests/host/test_publish_order.py`, `tests/host/test_reset_drains_render.py`, `tests/unit/test_frame_profiler_two_threads.py`

**Interfaces:**
- `frame()` binding = `publish()`, which runs:
  1. `prepare_frame()`;
  2. `build_packet()`;
  3. the key/mouse previous-state snapshot (HB:2962);
  4. `poll_events()`;
  5. `ui_cef::pump()`;
  6. `packet->cef = ui_cef::take_frame()`;
  7. `advance_render_clock()`;
  8. `hand_over(std::move(packet))`.

  Today's order is kept: Python handlers that run during the pump write main-side state for the **next** packet, exactly as they land in the next `frame()` today. `hand_over` in inline mode = `gpu_queue().drain(); render_packet(ctx, pkt); swap; note_retired`.
- Produces, in `namespace dauntless::ui_cef`:
  ```cpp
  renderer::CefFrameRef take_frame();  // main: newest painted state since last take
  void release_frame(int buffer);      // render: done uploading
  ```
- Produces: `void hand_over(std::unique_ptr<renderer::FramePacket>);` in `publish.cc`. In inline mode it runs: drain, `render_packet`, swap, retire. From Task 9 it forwards to `RenderThread::hand_over`.
  - Two buffers. `OnPaint` writes the buffer the render thread is not using.
  - On `take_frame`, the other buffer gets the dirty rects it missed (a per-buffer pending union) before it can be written again.
- Produces: `void wait_for_render();` (C++ and the `_h.wait_for_render` binding). It returns once every published packet has retired and the GPU queue is empty. In inline mode it is a no-op.
  - `reset_frame_state`, `shutdown`, `paths.configure()` re-entry (via the `reset_frame_state` call path) and `read_pixel` call it first.
- Produces: `FrameRequests { std::optional<std::string> png_path; bool nonfinite_dump; std::optional<int> swap_interval; bool bridge_probe_capture; }`, executed by `render_packet`.
  - PNG and probe results are written by the render thread as today. Their Python consumers must `wait_for_render()` before reading the file; find them with `grep -rn request_frame_png engine tests` and update each.
- Produces: two `FrameTimer` instances, `frame_timer_main()` and `frame_timer_render()`.
  - `DAUNTLESS_FRAME_SCOPE` uses a `thread_local FrameTimer* current`. It is set to the render timer by whichever thread runs `render_packet` (and restored after, for inline), and to the main timer otherwise.
  - GPU queries only on the render timer.
  - `profiler_frame` / `profiler_scopes` take `thread: str = "main"` and accept `"render"`.
  - New scopes: `publish`, `main.wait_render`, `render.wait_packet`, `render.uploads`.
- `frame_profiler.py` prints both blocks: the main rows, then the render rows. The headline is "frame = main loop period; waited: main X ms, render Y ms". The old single `frame` row is gone. Update `docs/reference/engine/frame-profiler.md` in this task (spec §6.9).

- [ ] **Step 1: Failing gtest.** `CefHandover.UploadingBufferNeverWritten` (Review Focus 4): take frame A; paint twice; take B. A's pixels are unchanged until `release_frame(A.buffer)`, and B contains both paints.
- [ ] **Step 2: Failing pytests.**
  - `test_publish_order`: after one `frame()` with the profiler on, the main timer's scopes appear in this order: `prepare`, `build_packet`, `poll_events`, `cef.pump`, `hand_over`. The packet is built before the pump, so a UI handler's writes land in the next packet, as they land in the next `frame()` today.
  - `test_reset_drains_render` (Review Focus 1): with threading available (skip until Task 9), publish, then immediately `reset_frame_state` → no crash, `profiler_frame("render")` shows the packet retired before the reset.
  - `test_frame_profiler_two_threads`: report text contains both blocks.
- [ ] **Step 3: Run them** and confirm they fail.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** the new tests and `uv run pytest tests/host/test_frame_profiler_gl.py tests/unit/test_frame_profiler*.py tests/integration/test_frame_tripwire.py`. Commit.

### Task 8: Single-thread checkpoint (controller)

Spec §7 stage 4. Mark need not look. The build and the focused tests are green from here on.

**Files:**
- Create: `tools/render_ab.py`.
  - Runs a list of headless scenes at a base tree and at HEAD with `DAUNTLESS_FIXED_CLOCK_STEP=0.016666666666666666` and `DAUNTLESS_RENDER_INLINE=1`.
  - Writes a PNG per scene at fixed frames, plus the drained minor/near contact stream per frame (JSON).
  - Reports the first differing pixel and contact.
  - The base tree gets Task 1's render clock as a **temporary, uncommitted patch** in a detached worktree `.claude/worktrees/render-ab-base`. The patch is generated by `git diff 1e0a65a2f <Task 1 commit> -- <Task 1 files>` and applied there.
- Scenes:
  - `combat_stress` at 16 ships, exterior;
  - an E1M1 bridge view;
  - viewscreen on a target;
  - Vesuvi (planet with atmosphere, nebula, dust cloud);
  - a rock-field flythrough (contacts);
  - the SPV open (`--developer`);
  - pause menu open (CEF).

**Steps:**
- [ ] **Step 1:** Write `tools/render_ab.py` plus `tests/tools/test_render_ab_compare.py`, a pure unit test of its image/contact diff on synthetic inputs.
- [ ] **Step 2:** Run `uv run python tools/render_ab.py --base 1e0a65a2f`.
  - **Pass:** every scene is pixel-identical and every contact stream is identical, except documented ordering differences (record each in the spec's outcomes).
  - If patching the base fails, use the spec §7's fallback (tolerance diff, every difference explained).
- [ ] **Step 3:** Run `uv run python tools/golden_ab.py --base 1e0a65a2f`. **Pass:** 11 of 11 identical.
- [ ] **Step 4:** Measure the `publish` scope at 128 ships headless inline Release (a 1-minute `combat_stress` run). **This launches the game binary: ask Mark first.**
  - If `publish` exceeds 0.5 ms a frame, convert the next-largest copied member to `Cow` and re-measure before Task 9. Record it in the spec's outcomes.
- [ ] **Step 5:** Commit the tool, the test and the outcomes.

### Task 9: The render thread

Spec §6.1-6.2, §6.8, §6.12.

**Files:**
- Create: `native/src/host/render_thread.h`, `native/src/host/render_thread.cc`
- Modify: `native/src/host/host_bindings.cc` (`init`, `shutdown`, `frame`), `native/src/renderer/window.cc` (`set_swap_interval` only on the render thread; context handoff), `native/src/host/publish.cc` (`hand_over`)
- Test: `tests/host/test_render_thread.py`; remove the Task 4 and Task 7 skips.

**Interfaces:**
- Produces:
  ```cpp
  class RenderThread {
  public:
      RenderThread(RenderContext&, GLFWwindow*);       // main: unbinds the context on main, starts the thread
      void hand_over(std::unique_ptr<renderer::FramePacket>);  // main: blocks until the PREVIOUS packet was taken
      void wait_idle();                                // main: every packet retired, queue empty
      void stop();                                     // main: drains, joins, rebinds the context on main
      std::exception_ptr take_error();                 // main: an exception from render_packet, once
  };
  ```
- **Pacing** (strict one frame, spec §6.2):
  - `hand_over(N+1)` places it in a one-slot mailbox, then waits on a condition variable until the render thread has **taken** it.
  - The wait is the `main.wait_render` scope.
  - The render thread loop:
    1. waits for a packet (`render.wait_packet`), **draining the GPU queue while it waits**, in 1 ms timed waits;
    2. `mark_render_thread()`;
    3. drain (`render.uploads`);
    4. `render_packet`;
    5. the CEF `release_frame`;
    6. swap;
    7. `note_retired`;
    8. `frame_timer_render().end_frame()`.
- If Task 0 found `--cgl-lock` necessary: lock the CGL context around render steps 3-6 on the render thread and around `poll_events()` on main (macOS only).
- Errors: `render_packet` runs in `try`. On an exception the thread stores it, stops taking packets and exits. The next `hand_over` or `wait_idle` rethrows it on main as `std::runtime_error("render thread: " + what)` (Review Focus 5).
- `init()`: if `!render_inline()`, construct the `RenderThread` after every pass is created. The GPU caps are queried before handoff.
- `kCGLCEMPEngine` stays enabled as today. Task 13 measures it.

- [ ] **Step 1: Failing pytests.**
  - `test_threaded_frames_draw`: headless threaded; 120 `frame()` calls, `wait_for_render()`, `profiler_frame("render")` counts 120 frames. This is also the platform smoke test (spec decision 4), so it must not depend on macOS.
  - `test_strict_one_frame`: a test-only env `DAUNTLESS_RENDER_TEST_DELAY_MS=20` makes the render thread sleep per frame; 50 frames take ≥ 50×20 ms, and main's `main.wait_render` row is > 0. (An env switch, not an engine name: allowed.)
  - `test_render_exception_surfaces` (Review Focus 5): env `DAUNTLESS_RENDER_TEST_THROW_AT=10` → the 11th or 12th `frame()` raises `RuntimeError` containing `"render thread:"`, and `shutdown()` returns.
  - `test_resize_mid_frame` (Review Focus 3): call `glfwSetWindowSize` through the existing `set_window_size` binding if present; otherwise skip with reason. Then 10 frames: no GL error reported by the nonfinite/GL error probe.
- [ ] **Step 2: Run them** and confirm they fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new tests and the Task 4 and Task 7 tests, now unskipped. Commit.

### Task 10: Threaded stress test

Spec §7 stage 5.

**Files:**
- Create: `tests/host/test_render_thread_stress.py`
- Modify: `native/src/host/publish.cc`. Add an env-gated checksum: `DAUNTLESS_RENDER_CHECKSUM=1` makes `build_packet` record a 64-bit FNV-1a hash of the packet's draw records, and `render_packet` recompute it on the render thread. A mismatch is counted in `profiler_frame("render")["checksum_mismatch"]`.

- [ ] **Step 1: Write the test.**
  - Headless threaded, 64-ship `combat_stress` scene, 10,000 frames.
  - Main sleeps a random 0-8 ms (seeded) between frames.
  - Every 500 frames: a mission-style `reset_frame_state` + reload of 16 ships, and one `load_model` + evict cycle.
  - **Pass:** `checksum_mismatch == 0`, no exception, the frame count matches.
  - Mark `@pytest.mark.slow`. It is deep-tier by measurement later; do not hand-edit the tier lists.
- [ ] **Step 2: Mutation proof.** Make `build_packet` alias `g_world` (by reference) instead of snapshotting → the test fails with mismatches. Restore by `cp`, `diff` clean.
- [ ] **Step 3: ThreadSanitizer, optional.** Configure a separate tree `build-tsan` with `-DCMAKE_CXX_FLAGS=-fsanitize=thread` (a separate build dir, not `build/`), and run the stress test against it. Report findings. If the toolchain or CPython makes it impractical, record why in the spec's outcomes.
- [ ] **Step 4:** Commit.

### Task 11: Repair the tests that read back after `frame()`

Spec §6.11.

**Files:**
- Modify: `tests/conftest.py` and `tools/mission_harness.py` (both, as twins): set `DAUNTLESS_RENDER_INLINE=1` for pytest unless a test opts out with the marker `@pytest.mark.render_threaded`.
- Modify: the host and integration tests that break (spec §4: about 48 in `tests/host`, 2 in `tests/integration`).
- Modify: `native/tests/support/gl_fixture` users only if a gtest breaks.

- [ ] **Step 1:** Run the affected files, using the list from `grep -ln "_dauntless_host.init\|OPEN_STBC_HOST_HEADLESS" tests/host tests/integration`. Collect the failures.
- [ ] **Step 2:** Fix each. Use inline mode (the default under pytest), or add `wait_for_render()` where a test is marked threaded. Never change an assertion's expected value unless spec §6.5/§6.6 says the timing changed, and name the section in the commit.
- [ ] **Step 3:** Run the tree guards plus the touched files. Commit.

### Task 12: Docs and CLAUDE.md

**Files:** `docs/reference/engine/frame-profiler.md` (if not finished in Task 7), `docs/reference/engine/perf-cadences-and-latency.md` (a new row: the render thread's one-frame latency), `CLAUDE.md` rows that become wrong:
- "Frame profiler" (two threads; `r.frame` is now `render`);
- "Ship-attached dynamic lights" (resolved in `prepare_frame`, not `frame()`);
- "Cutscene letterbox" (it draws on the render thread);
- "Keyboard capture" (the GLFW reads stay on main);
- "Bridge Lottie panels" (render thread);
- a **new row "Render thread"** pointing at the spec, `publish.cc`, `render_frame.cc` and `render_thread.cc`, with the rules. Never call GL outside `render_frame.cc`'s call tree; use `gpu_queue()` or `render_call`. Never read a host global from draw code. Python-read state lives in `prepare_frame`.

- [ ] **Step 1:** Edit. Run `uv run pytest tests/docs`. Commit.

### Task 13: Measure (controller)

Spec §7 stage 7 and §8. **Each run launches the game binary: ask Mark first, batching the runs into one ask.**

- [ ] **Step 1:** Stage-0b baseline, if not already taken: `release/0.4` `1e0a65a2f` Release, `combat_stress` 128 and 256 ships, uncapped (`DAUNTLESS_PROFILE_FRAMES`), two runs each. Commands per `docs/reference/engine/perf-register.md` "Baseline scenarios".
- [ ] **Step 2:** The same at HEAD (Release worktree), two runs each, plus `DAUNTLESS_GL_MP_ENGINE=0` runs at 128.
- [ ] **Step 3:** Judge against spec §8:
  - mean frame period < baseline mean CPU frame;
  - mean frame period within 15% of mean(max(main busy, render busy)), where main busy = main loop period − `main.wait_render` and render busy = render loop period − `render.wait_packet`.

  Keep the `kCGLCEMPEngine` setting that gives the shorter frame at 128 and tell Mark.
- [ ] **Step 4:** Perf register: captures plus signals. Spec outcomes:
  - results;
  - the Windows/Linux consolidation checklist: the Win32 modal move/resize loop, driver behaviour with the context on a second thread, the spike and the threaded smoke test on Linux, and CI when it exists.

  Commit.
- [ ] **Step 5:** `uv run python tools/golden_ab.py --base 1e0a65a2f` → 11 of 11. `uv run python tools/render_ab.py --base 1e0a65a2f` with HEAD threaded (`DAUNTLESS_RENDER_INLINE=0`) → identical to inline.

### Task 14: Mark's live check, then merge (controller)

- [ ] **Step 1:** Hand Mark the spec §7 stage 8 checklist and the launch command (plain, no comments).
- [ ] **Step 2:** Record his result in the spec's outcomes and in memory, immediately.
- [ ] **Step 3:** On his go: `scripts/gate_merge.sh` once, then merge into `release/0.4` (`--no-ff`). Never push.
