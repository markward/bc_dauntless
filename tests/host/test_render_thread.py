"""The render thread (render-thread spec 6.1, 6.2, 6.8, 6.12).

With DAUNTLESS_RENDER_INLINE unset (or not "1") init() hands the GL context to
a RenderThread: frame() publishes the packet into a one-slot mailbox and waits
(main.wait_render) until the render thread has TAKEN it, so main builds N+1
while the render thread draws N, never further ahead. wait_for_render() waits
until every published packet has been drawn and retired.

Each test sets the environment it needs with monkeypatch, so they run
threaded whatever the suite's default. The tests that could hang or abort the
process if the thread misbehaved (an exception on the render thread, a
blocking render_call while the thread idles) run in a child process with a
timeout. Nothing here depends on macOS (spec decision 4: the threaded smoke
test is the platform smoke test).
"""
import os
import subprocess
import sys
import textwrap
import time

import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402

# Its subject is the render thread: never the suite's inline default.
pytestmark = pytest.mark.render_threaded

# FrameTimer::kRingDepth: a frame's results resolve that many frames later.
RING_DEPTH = 3


@pytest.fixture
def threaded_env(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "0")
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_DELAY_MS", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_THROW_AT", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_THROW_AFTER", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_START_FAIL", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_RESIZE_AT", raising=False)
    return monkeypatch


def _start(title, w=160, h_=90):
    h.init(w, h_, title)
    h.set_camera(eye=(0.0, 0.0, 100.0), target=(0.0, 0.0, 0.0),
                 up=(0.0, 1.0, 0.0), fov_y_rad=1.0472, near=1.0,
                 far=200000.0)
    h.profiler_set_gpu_enabled(False)
    h.profiler_set_enabled(True)


def _stop():
    h.profiler_set_enabled(False)
    h.shutdown()


def _run_child(body, env_extra, timeout=120):
    """Run `body` in a fresh interpreter (same sys.path), threaded and
    headless. Returns the CompletedProcess; a hang fails on the timeout."""
    env = dict(os.environ)
    env.update({"OPEN_STBC_HOST_HEADLESS": "1", "DAUNTLESS_RENDER_INLINE": "0",
                "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    env.update(env_extra)
    # `import engine` first: on Windows it registers build/ as a DLL
    # directory, without which the extension's DLLs do not load.
    script = textwrap.dedent("""
        import engine
        import _dauntless_host as h
        h.init(160, 90, "test_render_thread_child")
        h.set_camera(eye=(0.0, 0.0, 100.0), target=(0.0, 0.0, 0.0),
                     up=(0.0, 1.0, 0.0), fov_y_rad=1.0472, near=1.0,
                     far=200000.0)
    """) + textwrap.dedent(body)
    try:
        return subprocess.run([sys.executable, "-c", script], env=env,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        pytest.fail("child hung past %d s:\nstdout:\n%s\nstderr:\n%s"
                    % (timeout, e.stdout, e.stderr))


def test_threaded_frames_draw(threaded_env):
    _start("test_threaded_frames_draw")
    try:
        for _ in range(120):
            h.frame()
        h.wait_for_render()
        render = h.profiler_frame("render")
        names = {s["name"] for s in h.profiler_scopes("render")}
        main = {s["name"] for s in h.profiler_scopes("main")}
    finally:
        _stop()
    # Every one of the 120 packets was drawn by a timed render frame: the
    # timer resolves a frame RING_DEPTH frames after it closed.
    assert render["frames"] == 120 - RING_DEPTH, render
    assert "space.opaque" in names and "present" in names, sorted(names)
    # The draw ran on the render thread, not inside main's hand_over.
    assert "space.opaque" not in main, sorted(main)
    assert "main.wait_render" in main, sorted(main)


def test_strict_one_frame(threaded_env):
    threaded_env.setenv("DAUNTLESS_RENDER_TEST_DELAY_MS", "20")
    _start("test_strict_one_frame")
    try:
        t0 = time.perf_counter()
        for _ in range(50):
            h.frame()
        h.wait_for_render()
        elapsed = time.perf_counter() - t0
        scopes = {s["name"]: s for s in h.profiler_scopes("main")}
    finally:
        _stop()
    # Main never runs more than one packet ahead: 50 drawn packets cost at
    # least 50 render-side delays.
    assert elapsed >= 50 * 0.020, elapsed
    # ...and main spent that time waiting for the render thread to take
    # each packet.
    assert "main.wait_render" in scopes, sorted(scopes)
    assert scopes["main.wait_render"]["cpu_ms"] > 0.0, scopes["main.wait_render"]


def test_idle_queue_work_is_not_timed_as_waiting(threaded_env):
    # GPU-queue work the render thread runs while it waits
    # for a packet (here wait_for_render's fence job) is its own top-level
    # row, render.idle_uploads, not part of render.wait_packet.
    _start("test_idle_queue_work_is_not_timed_as_waiting")
    try:
        for _ in range(4):
            h.frame()
        h.wait_for_render()   # its fence job runs in the next frame's wait
        h.frame()             # ends that frame
        h.wait_for_render()
        raw = h.profiler_last_frame_raw("render")["scopes"]
    finally:
        _stop()
    rows = {r["name"]: r for r in raw}
    assert "render.idle_uploads" in rows, sorted(rows)
    assert rows["render.idle_uploads"]["depth"] == 0, rows["render.idle_uploads"]
    assert rows["render.wait_packet"]["depth"] == 0, rows["render.wait_packet"]
    # The draw's own drain stays under "render".
    assert rows["render.uploads"]["depth"] == 1, rows["render.uploads"]


def test_render_exception_surfaces(threaded_env):
    # An exception on the render thread reaches main as a
    # RuntimeError at the next frame(), with no hang and no std::terminate,
    # and shutdown() still returns.
    res = _run_child("""
        raised_at = None
        message = ""
        for i in range(1, 31):
            try:
                h.frame()
            except RuntimeError as e:
                raised_at = i
                message = str(e)
                break
        print("RAISED_AT=%r" % (raised_at,))
        print("MESSAGE=%s" % message)
        # The game's teardown order (engine/host_loop.py, the run loop's
        # finally): CEF first, then the host. Neither may raise again: the
        # failure was reported at the frame() that hit it.
        h.cef_shutdown()
        print("CEF_SHUTDOWN_RETURNED")
        h.shutdown()
        print("SHUTDOWN_RETURNED")
    """, {"DAUNTLESS_RENDER_TEST_THROW_AT": "10"})
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "CEF_SHUTDOWN_RETURNED" in res.stdout, (res.stdout, res.stderr)
    assert "SHUTDOWN_RETURNED" in res.stdout, res.stdout
    assert ("RAISED_AT=11" in res.stdout or "RAISED_AT=12" in res.stdout), \
        (res.stdout, res.stderr)
    assert "render thread:" in res.stdout, res.stdout
    # The teardown logged the failure instead of raising it again (publish.h
    # drain_render_for_lifetime).
    assert "[render-thread] cef_shutdown after a failure" in res.stderr, \
        res.stderr


def test_failure_outside_the_draw_surfaces(threaded_env):
    # The whole loop body is under the catch, so an exception
    # after the draw (the timer view, capture_retired, ...) is the
    # render-thread failure too, never std::terminate (exit -6).
    # DAUNTLESS_RENDER_TEST_THROW_AFTER=<n> throws once packet n retired.
    res = _run_child("""
        raised_at = None
        message = ""
        for i in range(1, 31):
            try:
                h.frame()
            except RuntimeError as e:
                raised_at = i
                message = str(e)
                break
        print("RAISED_AT=%r" % (raised_at,))
        print("MESSAGE=%s" % message)
        h.cef_shutdown()
        h.shutdown()
        print("SHUTDOWN_RETURNED")
    """, {"DAUNTLESS_RENDER_TEST_THROW_AFTER": "10"})
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "SHUTDOWN_RETURNED" in res.stdout, (res.stdout, res.stderr)
    assert ("RAISED_AT=11" in res.stdout or "RAISED_AT=12" in res.stdout), \
        (res.stdout, res.stderr)
    assert "DAUNTLESS_RENDER_TEST_THROW_AFTER: packet 10" in res.stdout, \
        res.stdout


def test_a_thread_that_cannot_start_falls_back_inline(threaded_env):
    # If the render thread cannot be created, init() gives
    # the context back to main and draws inline, rather than failing init or
    # leaving the context unbound. DAUNTLESS_RENDER_TEST_START_FAIL=1 stands
    # in for std::thread throwing.
    res = _run_child("""
        h.profiler_set_gpu_enabled(False)
        h.profiler_set_enabled(True)
        for _ in range(6):
            h.frame()
        h.wait_for_render()
        main = sorted(s["name"] for s in h.profiler_scopes("main"))
        render = sorted(s["name"] for s in h.profiler_scopes("render"))
        px = h.read_pixel(80, 45)
        h.shutdown()
        print("MAIN=%s" % ",".join(main))
        print("RENDER=%s" % ",".join(render))
        print("PIXEL_LEN=%d" % len(px))
    """, {"DAUNTLESS_RENDER_TEST_START_FAIL": "1"}, timeout=60)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "[render-thread] could not start" in res.stderr, res.stderr
    out = dict(line.split("=", 1) for line in res.stdout.splitlines()
               if "=" in line)
    # Inline: the draw ran (its rows exist) inside main's hand_over, with no
    # wait on either side.
    assert "present" in out["RENDER"].split(","), out
    assert "render.wait_packet" not in out["RENDER"].split(","), out
    assert "main.wait_render" not in out["MAIN"].split(","), out
    assert out["PIXEL_LEN"] == "4", out


def test_render_call_while_the_render_thread_idles(threaded_env):
    # A blocking render_call (read_pixel) from main while the
    # render thread waits for a packet must wake it (the idle wait drains the
    # GPU queue), not wait for a packet the blocked main never sends.
    res = _run_child("""
        import time
        for _ in range(3):
            h.frame()
        h.wait_for_render()
        time.sleep(0.2)
        px = h.read_pixel(80, 45)
        print("PIXEL_LEN=%d" % len(px))
        h.shutdown()
        print("SHUTDOWN_RETURNED")
    """, {}, timeout=60)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "PIXEL_LEN=4" in res.stdout, (res.stdout, res.stderr)
    assert "SHUTDOWN_RETURNED" in res.stdout, res.stdout


def test_resize_mid_frame(threaded_env, tmp_path):
    # The window resized on main (as an OS resize delivered
    # by poll_events would) while the render thread draws; the packet
    # carries the framebuffer size and the render side resizes its targets
    # lazily (spec 6.8). DAUNTLESS_RENDER_TEST_RESIZE_AT=<n> (read at init)
    # has main grow the window before frame n's poll. In a child process: a
    # resize that broke the context must fail this test, not the run.
    png = str(tmp_path / "after_resize.png")
    res = _run_child("""
        import struct
        before = h.framebuffer_size()
        h.profiler_set_gpu_enabled(False)
        h.profiler_set_enabled(True)
        h.nonfinite_probe_set_enabled(True)
        for _ in range(12):
            h.frame()
        h.request_frame_png(%r)
        h.frame()
        h.wait_for_render()
        after = h.framebuffer_size()
        render_rows = sorted(s["name"] for s in h.profiler_scopes("render"))
        stats = h.nonfinite_probe_stats()
        h.nonfinite_probe_set_enabled(False)
        h.shutdown()
        with open(%r, "rb") as f:
            head = f.read(24)
        png_w, png_h = struct.unpack(">II", head[16:24])
        print("BEFORE=%%d,%%d" %% tuple(before))
        print("AFTER=%%d,%%d" %% tuple(after))
        print("PNG=%%d,%%d" %% (png_w, png_h))
        print("PROBED=%%d" %% stats["frames_probed"])
        print("FLAGGED=%%d" %% stats["frames_flagged"])
        print("RENDER_ROWS=%%s" %% ",".join(render_rows))
    """ % (png, png), {"DAUNTLESS_RENDER_TEST_RESIZE_AT": "4"})
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    out = dict(line.split("=", 1) for line in res.stdout.splitlines()
               if "=" in line)
    # The draw really ran on the render thread: only its loop enters the
    # wait-for-a-packet row.
    assert "render.wait_packet" in out["RENDER_ROWS"].split(","), out
    assert out["BEFORE"] != out["AFTER"], (out, res.stderr)
    # The packets drawn after the resize carry the new framebuffer size: the
    # PNG is the default framebuffer as the last packet drew it.
    assert out["PNG"] == out["AFTER"], (out, res.stderr)
    assert int(out["PROBED"]) > 0, out
    assert int(out["FLAGGED"]) == 0, out
    assert "GL error" not in res.stderr, res.stderr


def test_exit_without_shutdown_stops_the_thread_cleanly(threaded_env):
    # A process that leaves without shutdown() (an exception past the host
    # loop's own) must not std::terminate on a joinable thread or tear the
    # GPU queue down under it: the render thread is stopped at exit.
    res = _run_child("""
        for _ in range(5):
            h.frame()
        print("LEAVING")
    """, {}, timeout=60)
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "LEAVING" in res.stdout, res.stdout
    # Stopped by the module's Python atexit, inside
    # Py_Finalize, before any C++ static the draw touches is destroyed (the
    # C atexit is only the backstop).
    assert "[render-thread] stopped at exit" in res.stderr, res.stderr


def test_window_ops_cycle_headless(threaded_env, tmp_path):
    # DAUNTLESS_RENDER_TEST_WINDOW_OPS=<p> (read at init) runs the next op of
    # a fixed cycle every p publishes, before poll_events, while the render
    # thread draws. Headless, fullscreen and iconify/restore are skipped (a
    # hidden test window must never take over a display).
    png = str(tmp_path / "after_ops.png")
    res = _run_child("""
        h.profiler_set_gpu_enabled(False)
        for _ in range(40):
            h.frame()
        h.request_frame_png(%r)
        h.frame()
        h.wait_for_render()
        h.shutdown()
        print("DONE")
    """ % (png,), {"DAUNTLESS_RENDER_TEST_WINDOW_OPS": "3"})
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    assert "DONE" in res.stdout, (res.stdout, res.stderr)
    assert "RuntimeError" not in res.stderr, res.stderr
    ops = [l for l in res.stderr.splitlines() if "[render-test] window op" in l]
    assert any(l.endswith(": grow") for l in ops), ops
    assert any(l.endswith(": shrink") for l in ops), ops
    assert any(l.endswith(": move") for l in ops), ops
    for name in ("fullscreen on", "fullscreen off", "iconify", "restore"):
        assert any(("%s skipped (headless)" % name) in l for l in ops), (name, ops)
    # The op counter resets per init and counts up by one per logged op.
    nums = [int(l.split("window op ")[1].split(":")[0]) for l in ops]
    assert nums == list(range(1, len(nums) + 1)), nums
    from PIL import Image
    img = Image.open(png).convert("RGB")
    assert any(lo != hi for lo, hi in img.getextrema()), "last frame is blank"
