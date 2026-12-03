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

The packet holds `Cow` hull damage and decals, a world snapshot, and
`shared_ptr` models. The CEF two-buffer handover lives in
`native/src/ui_cef/cef_paint_buffers.h`.

## Main to render channels

- the GPU resource queue (`renderer/gpu_queue.h`, `gpu_queue()`): deferred uploads and frees;
- `render_call` (`renderer/render_call.h`): blocking, rare, small;
- `render_post` (`host_bindings.cc`): fire-and-forget pass setters.

## Waiting for the render side

`wait_for_render()` is called by `reset_frame_state`, `shutdown`,
`cef_shutdown`, `read_pixel`, `set_game_root` and the rare readbacks. After a
render-thread failure, lifetime boundaries use `drain_render_for_lifetime`.
Draw stats reach Python through a render-to-main handback with the retired
packet (`RetiredDraw`), so when threaded they are **one frame late**.

## Rules

- Never call GL outside `render_frame.cc`'s call tree. Use `gpu_queue()`, `render_call` or `render_post`.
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
- `DAUNTLESS_GL_MP_ENGINE=0`: Apple's multithreaded GL engine off (existing).

## CGL lock

Pending the Task 0 spike verdict. The lock points are marked `CGL-LOCK POINT`
in `window.cc` and `host_bindings.cc`.

## Tools and tests

- `tools/render_ab.py`: image and contact A/B against a base, on a fixed clock with a seeded game RNG, with a per-side noise mask where only base noise excuses a difference.
- `tests/host/test_render_thread_stress.py`: the slow 10k-frame threaded stress test.
- Profiler: `frame-profiler.md` (two blocks). Latency: `perf-cadences-and-latency.md` §9.
