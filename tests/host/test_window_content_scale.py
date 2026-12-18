"""The real `_dauntless_host.window_content_scale` binding (#46, #51, #38).

glfwGetWindowContentScale on the live window: a positive (x, y) pair on the
main thread, a RuntimeError off it (GLFW window calls are main-thread only).
"""
import threading

import pytest

h = pytest.importorskip("_dauntless_host")


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    h.init(64, 64, "test_window_content_scale")
    try:
        yield h
    finally:
        h.shutdown()


def test_reports_a_positive_scale_pair(host):
    sx, sy = host.window_content_scale()
    assert sx > 0.0 and sy > 0.0


def test_host_io_reads_the_vertical_scale(host):
    from engine import host_io
    assert host_io.window_content_scale() == host.window_content_scale()[1]


def test_refuses_off_the_main_thread(host):
    caught = []

    def _off_main():
        try:
            host.window_content_scale()
        except RuntimeError as exc:
            caught.append(str(exc))

    t = threading.Thread(target=_off_main)
    t.start()
    t.join()
    assert caught and "window_content_scale" in caught[0]
