# Render thread

GL drawing runs on its own thread, one frame behind main. Design:
`docs/superpowers/specs/2026-12-03-render-thread-design.md` (§6 design, §11
outcomes). This file is the working summary for whoever touches the draw path.

## Frame flow (main)

`frame()` in `native/src/host/host_bindings.cc` is `publish()`:

1. `prepare_frame()` (`frame_prepare.h`): the transform-store sweep,
   `resolve_render_space`, attached-light resolution, `propagate`, animation,
   the rock-field steps. Everything Python reads back lives here.
2. `build_packet()` (`publish.cc`): the `FramePacket`.
3. key snapshot, before `poll_events()` (so a change in the poll is a rising edge).
4. `poll_events()`, then `ui_cef::pump()`.
5. `take_frame` (the newest CEF bitmap, into the packet).
6. `advance_render_clock()`.
7. `hand_over()`.

## Render thread

`RenderThread` (`render_thread.{h,cc}`) owns the GL context and runs
`render_packet(RenderContext&, const FramePacket&)` (`render_frame.cc`).
Pacing is **strictly one frame**: main waits in `main.wait_render` until the
render thread has taken packet N+1, so a packet is never queued behind another.

Between packets the thread waits on the GPU queue's condition variable.
`hand_over`, `stop` and the profiler requests kick it, so a packet is taken
at once. The 1 ms `kIdleWait` is only a re-check: a 50 ms backstop measured
no gain (perf register SIG-265).

The draw of packet N overlaps the start of main's frame N+1. Headless at
128 ships that overlap made both sides slower: main's sim by about 30% a
tick, the draw by about 35% (SIG-264, SIG-267). In awake windowed play it
does not show (SIG-269), so A-5 is not built.

The packet holds `Cow` hull damage and decals, a world snapshot, and
`shared_ptr` models. The CEF two-buffer handover lives in
`native/src/ui_cef/cef_paint_buffers.h`.

## Main to render channels

Every way main hands the render side anything. A new one needs a reason the
ones below don't fit.

- **The frame packet** (`renderer/frame_packet.h`): everything the draw reads each frame, built by `build_packet`.
- **The GPU resource queue** (`renderer/gpu_queue.h`, `gpu_queue()`): deferred uploads and frees. A free waits until every packet published before it has retired.
- **`render_call`** (`renderer/render_call.h`): blocking, rare, small.
- **`render_post`** (`host_bindings.cc`): fire-and-forget pass setters, run at the next GPU-queue drain.
- **Pass pending slots**: main stores a request in the pass (under its mutex, or in an atomic), and the draw applies it.
  - `FarPass::request_*` → `apply_requests` (atlas paths, prefetch, upload budget);
  - `SystemNebulaPass` profile set/clear → `apply_pending`;
  - `ViewscreenStaticPass::set_textures`, loaded at its next draw;
  - `DustPass::set_density`, reseeded at its next render;
  - `HullFillCache::prefetch`, which only touches the cache's mutex-guarded state and its worker.
- **`FrameRequests`** (`frame_packet.h`, `g_frame_requests`): a PNG, a nonfinite-probe dump reset, a swap interval and a bridge probe capture. `build_packet` takes them into the packet.
- **Settings serials** (`SceneSettings`: `sky_rebake_serial`, `history_reset_serial`, `nfprobe_counter_reset_serial`): main bumps a serial and the draw acts once when it differs from the one it last applied (`RenderContext::applied_*`).

## Waiting for the render side

`wait_for_render()` is called by `reset_frame_state`, `shutdown`,
`cef_shutdown`, `read_pixel`, the asset-path setters (`set_game_root`,
`set_project_asset_root`, `set_asset_overrides`: the draw's lazy loads read
them) and the rare readbacks. After a render-thread failure, lifetime
boundaries use `drain_render_for_lifetime`.
Draw stats reach Python through a render-to-main handback with the retired
packet (`RetiredDraw`), so when threaded they are **one frame late**.

**A mission swap needs no drain.** A packet holds a world snapshot and
`shared_ptr`s to the models it draws, and a GPU free waits until the packets
that may name it have retired, so nothing a swap clears on main is freed under
a packet. `reset_frame_state` runs only at init and shutdown, never on a
swap. The stress test's 19 real swaps were clean (spec §6.10, §11).

## Rules

- Never call GL outside `render_frame.cc`'s call tree. Use `gpu_queue()`, `render_call` or `render_post`.
- GL on the render thread runs under the CGL lock (see "CGL lock"). A new place that issues GL outside `render_side_draw` and the GPU-queue drains takes `renderer::GlContextLock`, and never holds it across a wait on main.
- Never read a host global from draw code; the packet is its only input.
- Python-read state is computed in `prepare_frame`, never in the draw.
- GLFW key, cursor and window reads stay on main.
- A new test that must run threaded needs `@pytest.mark.render_threaded`; pytest draws inline by default (`tests/conftest.py`).
- Headless game runs are threaded. They need an empty `DAUNTLESS_MODS_DIR` when a mod ship is incomplete, or they hang on the pre-boot Mods screen.

## Env switches

None are in settings or Developer Options.

- `DAUNTLESS_RENDER_INLINE=1`: test-only, draw on the calling thread; the pytest default.
- `DAUNTLESS_FIXED_CLOCK_STEP`: fixed render clock step, for A/B captures.
- `DAUNTLESS_RENDER_CHECKSUM`: packet checksum counts (see `frame-profiler.md`).
- `DAUNTLESS_RENDER_TEST_DELAY_MS`, `_THROW_AT`, `_THROW_AFTER`, `_START_FAIL`, `_RESIZE_AT`: fault and timing injection for `tests/host/test_render_thread*.py`.
- `DAUNTLESS_RENDER_TEST_WINDOW_OPS=<p>`: every p publishes, before `poll_events`, run the next window op of a cycle (grow, shrink, move, fullscreen on, off, iconify, restore), logged `[render-test] window op <n>: <name>`. Headless skips fullscreen and iconify/restore (logged `skipped (headless)`). Grow, shrink and move are skipped while fullscreen (`skipped (fullscreen)`), move alternates direction, and the end of each cycle returns the window to the fullscreen state it began in. Restore waits (up to 300 publishes, logged `deferred`, then `gave up`) until the window reads iconified, so use a period of at least ~10 publishes (a macOS minimise animation is ~0.3 s).
- `DAUNTLESS_RENDER_TEST_SWAP=<frames>:<mod>[,<mod>...]`: `engine/host_loop.py run()` calls the controller's `swap_mission(<next mod>)` every `<frames>` frames, cycling the list (the dev mission picker's call), logged `[render-test] swap -> <mod>`. A malformed value warns once and is ignored.
- `DAUNTLESS_GL_MP_ENGINE=0`: Apple's multithreaded GL engine off (existing).

## CGL lock

macOS only, always on (no switch).

**Why the render thread locks: Apple's contract.** A context used from two
threads must hold `CGLLockContext` around `[NSOpenGLContext update]` and
around drawing and flushing. On main, AppKit already takes that lock inside
`update`, which runs from GLFW's Cocoa delegate (`windowDidResize`,
`windowDidMove`, `updateLayer`, `applicationDidChangeScreenParameters`).
This was observed on macOS 26.6 (2026-12-04). A stack sampled while main
waited on a resize read:
`-[GLFWWindowDelegate windowDidResize:]` -> `-[NSOpenGLContext update]` ->
`-[NSOpenGLContext lock]` -> `CGLLockContext`.
That lock only serialises anything if the drawing thread takes it too.

**Render thread: the whole draw.** `render_side_draw` (`publish.cc`) holds
`renderer::GlContextLock` (`renderer/gl_context_lock.h`, a no-op off Apple)
over steps 3-6: the GPU-queue drain, `render_packet`, the CEF release and the
swap. The idle drain while waiting for a packet and the exit drain take it
too, since uploads and frees are GL. The inline path goes through the same
`render_side_draw`, so it locks alike (uncontended: main draws and updates on
one thread). The context comes from `Window::cgl_context()`.

**Main: no lock of its own** (ruled 2026-12-04). This covers `poll_events`,
`Window::set_fullscreen`, the test resize and the `WINDOW_OPS` cycle. GLFW
is not patched. Main waits for the draw only inside AppKit's `update`. A lock
over every `glfwPollEvents` would make each main frame wait for the render
thread's draw and swap, up to a frame under vsync, which throws away the
overlap the render thread is for.

**The one-frame resize race this leaves.** The race is in the size variable,
not in a stale surface. `glfwSetWindowSize` is one synchronous
`[NSWindow setFrame:display:]` on main, and the framebuffer-size callback
fires inside it. So a render frame that began before the resize, and read
the old size, can finish after the drawable has already changed: one frame
is drawn at the wrong scale. The next frame is correct, and nothing persists.

The spike saw this only on shrinks, with the render thread uncapped (the
displays were asleep). Locking main's window ops hides it (spike matrix,
spec §11 stage 0a), because no frame can straddle a locked op. A player's
mouse drag would need the poll locked as well: AppKit's live resize runs
inside `glfwPollEvents`, where there is no op call to wrap.

**Live drag check: passed** (Mark, 2026-12-07): no visible glitch while
dragging, resizing or toggling fullscreen, so main stays unlocked.

**Main's wait is bounded by the pacing, not by the lock.** Each frame the
render thread releases the lock and waits for the next packet, which main
cannot hand over until `poll_events` returns. So main, waiting inside
`update`, waits for one draw at most. A drawer that loops lock, draw, swap,
unlock with no wait of its own starves main instead: the spike's free-running
render loop kept main in `update` for up to 3 s with the displays awake
(SIG-270). **Never let the render thread free-run while it takes this lock.**
The game, 58 scripted window ops awake: no frame of 40 ms or more at a resize
or move (SIG-270). Releasing the lock before the swap is worse: the resize
race shows on every spike run (SIG-270).

**If a future macOS stopped locking inside `update`:**
`gl_context_lock_test`'s `GlfwResizeWaitsForTheLock` /
`GlfwMoveWaitsForTheLock` would fail. They pin that a resize or move on main
waits while another thread holds the lock.

**Recursion.** The CGL lock is recursive on one thread (also pinned by
`gl_context_lock_test`). Nothing nests it: no code under the render thread's
lock reaches `update`.

**The frame profiler's GL** on the render thread (the GPU timer's queries,
`DAUNTLESS_PROFILE_GPU=1`) is locked too, in short holds: `apply_profiler_requests`
with `begin_frame` (the counter-bits probe and `resolve`'s query reads),
the `push`/`pop` of the packet-wait scope, `end_frame`, and `drop_frame` on
every early exit. **The lock is never held across the packet wait:** main,
waiting for it in AppKit's `update` during a resize, would never hand over
the packet the render thread waits for, which is a deadlock. The inline path
needs none of this: main draws and updates on one thread.

The spike (`native/tools/render_thread_spike/`, `-DDAUNTLESS_BUILD_SPIKES=ON`)
sets the lock with `--main-lock=none|ops|poll|both` and
`--render-lock=none|draw|swap`. `--cgl-lock` is this design
(`--main-lock=none --render-lock=draw`).

## Tools and tests

- `tools/render_ab.py`: image and contact A/B against a base, on a fixed clock with a seeded game RNG, with a per-side noise mask where only base noise excuses a difference.
- `tests/host/test_render_thread_stress.py`: the slow 10k-frame threaded stress test.
- Profiler: `frame-profiler.md` (two blocks). Latency: `perf-cadences-and-latency.md` §9.
