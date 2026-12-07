"""prepare_frame() is the main-side CPU half of frame() (render-thread spec
6.5). It runs once per frame on main's timer, inside "publish" and before
"hand_over" (the draw, timed on the render side). Headless GLFW is enough:
scope timing is context-independent.
"""
import os

import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402


@pytest.fixture(scope="module")
def host():
    os.environ["OPEN_STBC_HOST_HEADLESS"] = "1"
    h.init(320, 180, "test_prepare_frame_order")
    try:
        yield h
    finally:
        h.profiler_set_enabled(False)
        h.shutdown()


def test_prepare_frame_runs_before_draw_and_once(host):
    host.profiler_set_gpu_enabled(False)
    host.profiler_set_enabled(True)
    for _ in range(8):
        host.frame()
    scopes = host.profiler_scopes("main")
    names = [s["name"] for s in scopes]
    assert names.count("prepare") == 1, names
    assert "hand_over" in names, names
    assert names.index("prepare") < names.index("hand_over"), names
    # The draw ran, on the render side's timer.
    assert "space.opaque" in [s["name"] for s in host.profiler_scopes("render")]
    # frame_timer merges repeat runs of one scope name into one slot and adds
    # to `calls`, so the count above cannot tell once from twice.
    prepare = [s for s in scopes if s["name"] == "prepare"][0]
    assert prepare["calls"] == 1, prepare
