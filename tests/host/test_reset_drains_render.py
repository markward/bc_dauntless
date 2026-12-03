"""A lifetime boundary drains the render side first (render-thread spec 6.10,
plan Task 7 Review Focus 1).

reset_frame_state (init, shutdown) and shutdown call wait_for_render() before
they touch either side (so do set_game_root / set_project_asset_root, the
first-run paths.configure() re-entry's way into the native side): a packet
still being drawn names models, passes and CEF buffers the reset is about to
destroy. In inline mode every packet has retired before frame() returns, so
this only bites with the render thread.
"""
import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402


def test_reset_right_after_a_publish_waits_for_the_draw(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "0")
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_DELAY_MS", raising=False)
    monkeypatch.delenv("DAUNTLESS_RENDER_TEST_THROW_AT", raising=False)
    h.init(320, 180, "test_reset_drains_render")
    try:
        h.profiler_set_gpu_enabled(False)
        h.profiler_set_enabled(True)
        for _ in range(4):
            h.frame()
        h.wait_for_render()
        before = h.profiler_frame("render")["frames"]
        h.frame()             # published; the render thread may still draw it
    finally:
        h.shutdown()          # reset_frame_state: must not crash mid-draw
    try:
        # The packet published last was drawn before the reset tore the side
        # down. A frame resolves when the frame RING_DEPTH (3) later begins:
        # `before` counts the frames resolved when packet 4 closed; packet
        # 5's frame begins (resolving one more), closes, and the thread's
        # next frame begins (one more again) before the stop. A packet
        # dropped undrawn would leave one fewer. profiler_frame("render")
        # reads the timer itself once the thread has stopped.
        after = h.profiler_frame("render")["frames"]
        assert after == before + 2, (before, after)
    finally:
        h.profiler_set_enabled(False)
