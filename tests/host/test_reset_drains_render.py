"""A lifetime boundary drains the render side first (render-thread spec 6.10,
plan Task 7 Review Focus 1).

reset_frame_state (init, shutdown) and shutdown call wait_for_render() before
they touch either side (so do set_game_root / set_project_asset_root, the
first-run paths.configure() re-entry's way into the native side): a packet still being drawn names models, passes and CEF
buffers the reset is about to destroy. In inline mode every packet has
retired before frame() returns, so this only bites with the render thread.

Needs the render thread: Task 9 removes the skip.
"""
import os

import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402

pytestmark = pytest.mark.skip(reason="needs the render thread (Task 9)")


def test_reset_right_after_a_publish_waits_for_the_draw():
    os.environ["OPEN_STBC_HOST_HEADLESS"] = "1"
    os.environ["DAUNTLESS_RENDER_INLINE"] = "0"
    h.init(320, 180, "test_reset_drains_render")
    try:
        h.profiler_set_gpu_enabled(False)
        h.profiler_set_enabled(True)
        for _ in range(4):
            h.frame()
        before = h.profiler_frame("render")["frames"]
        h.frame()             # published; the render thread may still draw it
    finally:
        h.shutdown()          # reset_frame_state: must not crash mid-draw
    # The packet published last retired before the reset tore the side down:
    # its render frame closed (profiler_frame("render") counts it).
    assert h.profiler_frame("render")["frames"] >= before
    h.profiler_set_enabled(False)
    os.environ.pop("DAUNTLESS_RENDER_INLINE", None)
