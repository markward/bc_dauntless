"""publish(): the frame binding's order (render-thread spec 6.2 and 6.7, plan
Task 7).

frame() is publish(): prepare_frame, build_packet, the key snapshot, the GLFW
poll, the CEF pump, the CEF frame's take, the render clock, then hand_over
(inline: the draw on this thread). The packet is built BEFORE the poll and
the pump, so a JS->Python handler the pump runs writes main-side state for
the NEXT packet, as it landed in the next frame() before the split.

The main timer holds main's half; the draw's scopes are on the render timer.
"""
import os

import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402

ORDER = ["prepare", "build_packet", "poll_events", "cef.pump", "hand_over"]


@pytest.fixture(scope="module")
def host():
    os.environ["OPEN_STBC_HOST_HEADLESS"] = "1"
    h.init(320, 180, "test_publish_order")
    try:
        yield h
    finally:
        h.profiler_set_enabled(False)
        h.shutdown()


def _frames(host, n=8):
    host.profiler_set_gpu_enabled(False)
    host.profiler_set_enabled(True)
    for _ in range(n):
        host.frame()


def test_main_scopes_run_in_publish_order(host):
    _frames(host)
    main = host.profiler_scopes("main")
    names = [s["name"] for s in main]
    for n in ORDER:
        assert n in names, (n, names)
    assert [names.index(n) for n in ORDER] == sorted(names.index(n) for n in ORDER), names
    by_name = {s["name"]: s for s in main}
    # publish encloses them, once each.
    assert by_name["publish"]["depth"] == 0, main
    for n in ORDER:
        assert by_name[n]["depth"] == 1, by_name[n]
        assert by_name[n]["calls"] == 1, by_name[n]


def test_the_draw_is_timed_on_the_render_side(host):
    _frames(host)
    main = {s["name"] for s in host.profiler_scopes("main")}
    render = host.profiler_scopes("render")
    names = [s["name"] for s in render]
    assert "space.opaque" in names, names
    assert "space.opaque" not in main, sorted(main)
    # render encloses the draw: uploads first, present last of its children.
    assert names[0] == "render" and render[0]["depth"] == 0, render
    top = [s["name"] for s in render if s["depth"] == 1]
    assert top[0] == "render.uploads", top
    assert top[-1] == "present", top


def test_an_unknown_thread_name_is_refused(host):
    with pytest.raises(ValueError):
        host.profiler_scopes("sim")
    with pytest.raises(ValueError):
        host.profiler_frame("sim")
