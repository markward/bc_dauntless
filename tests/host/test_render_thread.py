"""The render thread (render-thread spec 6.1, 6.2, 6.8, 6.12; plan Task 9).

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

# FrameTimer::kRingDepth: a frame's results resolve that many frames later.
RING_DEPTH = 3


@pytest.fixture
def threaded_env(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "0")
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_DELAY_MS", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_THROW_AT", raising=False)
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
    script = textwrap.dedent("""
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


def test_render_exception_surfaces(threaded_env):
    # Review Focus 5: an exception on the render thread reaches main as a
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


def test_render_call_while_the_render_thread_idles(threaded_env):
    # Carried item 1: a blocking render_call (read_pixel) from main while the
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
    # Review Focus 3: the window resized on main (as an OS resize delivered
    # by poll_events would) while the render thread draws; the packet
    # carries the framebuffer size and the render side resizes its targets
    # lazily (spec 6.8). DAUNTLESS_RENDER_TEST_RESIZE_AT=<n> (read at init)
    # has main grow the window before frame n's poll. In a child process: a
    # resize that broke the context must fail this test, not the run.
    png = str(tmp_path / "after_resize.png")
    res = _run_child("""
        import struct
        before = h.framebuffer_size()
        h.nonfinite_probe_set_enabled(True)
        for _ in range(12):
            h.frame()
        h.request_frame_png(%r)
        h.frame()
        h.wait_for_render()
        after = h.framebuffer_size()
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
    """ % (png, png), {"DAUNTLESS_RENDER_TEST_RESIZE_AT": "4"})
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    out = dict(line.split("=", 1) for line in res.stdout.splitlines()
               if "=" in line)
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
