"""A lifetime boundary drains the render side first (render-thread spec 6.10,
plan Task 7 Review Focus 1; Task 10 carried item 4).

reset_frame_state (init, shutdown) and shutdown call wait_for_render() before
they touch either side (so do set_game_root / set_project_asset_root, the
first-run paths.configure() re-entry's way into the native side): a packet
still being drawn names models, passes and CEF buffers the reset is about to
destroy. In inline mode every packet has retired before frame() returns, so
this only bites with the render thread.

Counting the frames drawn cannot see a reset that skipped the wait: stop()
joins the thread, so the in-flight packet is drawn either way, only later
than the reset. So the render thread is slowed (DAUNTLESS_RENDER_TEST_DELAY_MS)
to keep the last packet in flight when shutdown() starts, and the reset
records how many packets were still in flight when it began clearing state
(frame_state_debug()["render_in_flight_at_reset"]); it must be none. Runs in a
child process: a reset that tore state down under a draw may crash.
"""
import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("_dauntless_host")

# Its subject is the render thread: never the suite's inline default.
pytestmark = pytest.mark.render_threaded

DELAY_MS = 150


def test_reset_right_after_a_publish_waits_for_the_draw():
    env = dict(os.environ)
    env.update({"OPEN_STBC_HOST_HEADLESS": "1", "DAUNTLESS_RENDER_INLINE": "0",
                "DAUNTLESS_RENDER_TEST_DELAY_MS": str(DELAY_MS),
                "DAUNTLESS_RENDER_CHECKSUM": "1",
                "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    for k in ("DAUNTLESS_RENDER_TEST_THROW_AT", "DAUNTLESS_RENDER_TEST_THROW_AFTER",
              "DAUNTLESS_RENDER_TEST_START_FAIL", "DAUNTLESS_RENDER_TEST_RESIZE_AT"):
        env.pop(k, None)
    script = textwrap.dedent("""
        import time
        import _dauntless_host as h
        h.init(320, 180, "test_reset_drains_render")
        h.profiler_set_gpu_enabled(False)
        h.profiler_set_enabled(True)
        for _ in range(4):
            h.frame()
        h.wait_for_render()
        before = h.profiler_frame("render")["frames"]
        h.frame()          # taken; the render thread sleeps before drawing it
        t0 = time.perf_counter()
        h.shutdown()       # reset_frame_state: must not run under the draw
        took = time.perf_counter() - t0
        st = h.frame_state_debug()
        r = h.profiler_frame("render")
        print("IN_FLIGHT_AT_RESET=%d" % st["render_in_flight_at_reset"])
        print("CHECKED=%d" % r["checksum_checked"])
        print("BEFORE=%d" % before)
        print("AFTER=%d" % r["frames"])
        print("SHUTDOWN_S=%.3f" % took)
        h.profiler_set_enabled(False)
    """)
    try:
        res = subprocess.run([sys.executable, "-c", script], env=env,
                             capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        pytest.fail("child hung:\nstdout:\n%s\nstderr:\n%s" % (e.stdout, e.stderr))
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    out = dict(line.split("=", 1) for line in res.stdout.splitlines()
               if "=" in line)
    # The reset began with nothing in flight: the render side had drawn and
    # retired packet 5 first.
    assert int(out["IN_FLIGHT_AT_RESET"]) == 0, out
    # Packet 5 was drawn (render_packet compared its checksum: a render-side
    # counter), not dropped...
    assert int(out["CHECKED"]) == 5, out
    # ...and shutdown waited for that slowed draw.
    assert float(out["SHUTDOWN_S"]) >= 0.5 * DELAY_MS / 1000.0, out
    # A frame resolves when the frame RING_DEPTH (3) later begins: `before`
    # counts the frames resolved when packet 4 closed; packet 5's frame
    # begins (resolving one more), closes, and the thread's next frame
    # begins (one more again) before the stop. profiler_frame("render")
    # reads the timer itself once the thread has stopped.
    assert int(out["AFTER"]) == int(out["BEFORE"]) + 2, out


@pytest.mark.parametrize("setter", [
    "set_game_root('game')",
    "set_project_asset_root('assets')",
    "set_asset_overrides({})",
])
def test_an_asset_path_setter_waits_for_the_draw(setter):
    """The asset roots and the mod override map are read by the draw's lazy
    asset loads, and their setters run with the render thread live (the
    first-run paths.configure() re-entry; set_asset_overrides at boot, after
    init() started the thread). Each drains first: when it returns, the packet
    taken just before (held back by DAUNTLESS_RENDER_TEST_DELAY_MS) has been
    drawn, so its checksum was compared."""
    env = dict(os.environ)
    env.update({"OPEN_STBC_HOST_HEADLESS": "1", "DAUNTLESS_RENDER_INLINE": "0",
                "DAUNTLESS_RENDER_TEST_DELAY_MS": str(DELAY_MS),
                "DAUNTLESS_RENDER_CHECKSUM": "1",
                "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    for k in ("DAUNTLESS_RENDER_TEST_THROW_AT", "DAUNTLESS_RENDER_TEST_THROW_AFTER",
              "DAUNTLESS_RENDER_TEST_START_FAIL", "DAUNTLESS_RENDER_TEST_RESIZE_AT"):
        env.pop(k, None)
    script = textwrap.dedent("""
        import _dauntless_host as h
        h.init(320, 180, "test_asset_setter_drains_render")
        for _ in range(4):
            h.frame()
        h.wait_for_render()
        h.frame()          # taken; the render thread sleeps before drawing it
        h.%s
        print("CHECKED=%%d" %% h.profiler_frame("render")["checksum_checked"])
        h.shutdown()
    """ % setter)
    try:
        res = subprocess.run([sys.executable, "-c", script], env=env,
                             capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as e:
        pytest.fail("child hung:\nstdout:\n%s\nstderr:\n%s" % (e.stdout, e.stderr))
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    out = dict(line.split("=", 1) for line in res.stdout.splitlines()
               if "=" in line)
    # Packet 5 was drawn before the setter returned.
    assert int(out["CHECKED"]) == 5, out
