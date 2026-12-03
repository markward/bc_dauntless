"""The frame profiler reports two threads (render-thread spec 6.9, plan
Task 7): main's rows (python loop phases, then publish and its children),
then the render side's (render and its passes). They do not nest in each
other and do not add, so the report's headline is the main loop period and
how long each side waited, not a sum.
"""
from engine.core import frame_profiler as fp

_SCOPES = {
    "main": [
        {"name": "publish", "cpu_ms": 4.0, "gpu_ms": 0.0, "calls": 1, "depth": 0,
         "gpu_measured": False},
        {"name": "prepare", "cpu_ms": 1.0, "gpu_ms": 0.0, "calls": 1, "depth": 1,
         "gpu_measured": False},
        {"name": "hand_over", "cpu_ms": 2.0, "gpu_ms": 0.0, "calls": 1, "depth": 1,
         "gpu_measured": False},
        {"name": "main.wait_render", "cpu_ms": 0.5, "gpu_ms": 0.0, "calls": 1,
         "depth": 2, "gpu_measured": False},
    ],
    "render": [
        {"name": "render", "cpu_ms": 6.0, "gpu_ms": 0.0, "calls": 1, "depth": 0,
         "gpu_measured": False},
        {"name": "render.wait_packet", "cpu_ms": 1.25, "gpu_ms": 0.0, "calls": 1,
         "depth": 1, "gpu_measured": False},
        {"name": "render.uploads", "cpu_ms": 0.25, "gpu_ms": 0.0, "calls": 1,
         "depth": 1, "gpu_measured": False},
        {"name": "space", "cpu_ms": 3.0, "gpu_ms": 0.0, "calls": 1, "depth": 1,
         "gpu_measured": False},
    ],
}
_FRAMES = {
    "main": {"cpu_ms": 4.0, "gpu_ms": 0.0, "frames": 10, "enabled": True,
             "swap_interval": 0, "gpu_timer": "none", "gpu_requested": False},
    "render": {"cpu_ms": 6.0, "gpu_ms": 0.0, "frames": 10, "enabled": True,
               "swap_interval": 0, "gpu_timer": "none", "gpu_requested": False},
}


def setup_function(_fn):
    fp.set_enabled(False, native=False)
    fp.reset()


def teardown_function(_fn):
    fp.set_enabled(False, native=False)


def _report(monkeypatch):
    from engine import host_io
    asked = []

    def scopes(thread="main"):
        asked.append(thread)
        return _SCOPES[thread]

    monkeypatch.setattr(host_io, "profiler_scopes", scopes)
    monkeypatch.setattr(host_io, "profiler_frame",
                        lambda thread="main": _FRAMES[thread])
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("sim"); fp.end_frame()
    return fp.report_lines(), asked


def _index(lines, pred):
    for i, ln in enumerate(lines):
        if pred(ln):
            return i
    raise AssertionError("no such line:\n" + "\n".join(lines))


def _is_row(ln, name):
    """A table row: the name, then its cpu ms."""
    parts = ln.split()
    if len(parts) < 2 or parts[0] != name:
        return False
    try:
        float(parts[1])
    except ValueError:
        return False
    return True


def _row(name):
    return lambda ln: _is_row(ln, name)


def test_the_report_has_a_main_block_then_a_render_block(monkeypatch):
    lines, asked = _report(monkeypatch)
    assert set(asked) == {"main", "render"}, asked
    main_head = _index(lines, lambda ln: "main thread" in ln)
    render_head = _index(lines, lambda ln: "render thread" in ln)
    assert main_head < _index(lines, _row("publish")) < render_head
    assert render_head < _index(lines, _row("render.uploads"))
    assert render_head < _index(lines, _row("space"))
    # Python's phases belong to the main thread's block.
    assert main_head < _index(lines, _row("sim")) < render_head


def test_the_headline_is_the_loop_period_and_the_waits(monkeypatch):
    lines, _ = _report(monkeypatch)
    head = lines[_index(lines, lambda ln: "frame = main loop period" in ln)]
    assert "waited: main 0.500 ms, render 1.250 ms" in head, head
    text = "\n".join(lines)
    assert "do not nest" in text and "add" in text, text


def test_the_old_single_frame_row_is_gone(monkeypatch):
    lines, _ = _report(monkeypatch)
    assert not [ln for ln in lines if _is_row(ln, "frame")], lines
