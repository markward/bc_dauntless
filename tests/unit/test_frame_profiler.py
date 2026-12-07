"""engine.core.frame_profiler — the Python half of the frame profiler.

The value of a profiler is entirely in whether its numbers mean what the
report says they mean, so these tests pin the attribution rules rather than
just exercising the API.
"""
import time

import pytest

from engine.core import frame_profiler as fp


@pytest.fixture(autouse=True)
def _isolated_profiler():
    """Every test starts from a clean, disabled profiler and leaves one behind.

    The module holds process-global state, and set_enabled(native=False) keeps
    the C++ timer out of it entirely — these tests must not depend on whether
    the extension module was built.
    """
    fp.set_enabled(False, native=False)
    fp.reset()
    yield
    fp.set_enabled(False, native=False)
    fp.reset()


def _busy(seconds: float) -> None:
    """Spin for a real interval. sleep() would work too, but a busy wait keeps
    the measured time CPU time on every platform's clock."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def test_disabled_records_nothing():
    fp.begin_frame()
    fp.mark("a")
    _busy(0.002)
    fp.mark("b")
    fp.end_frame()
    assert fp.phases() == {}
    assert fp.frames() == 0
    assert fp.frame_ms() == 0.0


def test_first_mark_names_the_span_that_began_at_begin_frame():
    """mark() opens a phase; it does not close one that was never opened.

    So work done between begin_frame() and the SECOND mark belongs to the
    first mark's name. Getting this backwards would shift every phase's cost
    onto its neighbour, and the report would still look entirely plausible.
    """
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("first")
    _busy(0.005)
    fp.mark("second")
    fp.end_frame()

    phases = fp.phases()
    assert set(phases) == {"first", "second"}
    assert phases["first"] > phases["second"]
    assert phases["first"] >= 4.0     # ~5 ms of busy work landed here


def test_end_frame_closes_the_last_phase():
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("only")
    _busy(0.003)
    fp.end_frame()
    assert fp.phases()["only"] >= 2.0


def test_frame_total_covers_the_whole_body():
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("a")
    _busy(0.002)
    fp.mark("b")
    _busy(0.002)
    fp.end_frame()

    total = fp.frame_ms()
    phases = fp.phases()
    # The total is the span, so it is at least the sum of the parts (equal up
    # to the cost of the mark() calls themselves).
    assert total >= phases["a"] + phases["b"] - 0.5
    assert fp.frames() == 1


def test_first_sample_seeds_rather_than_blending():
    """A new phase must report its measured time, not alpha x it.

    Seeding from zero would make every phase read ~15% of its true cost on the
    first frame and climb from there — long enough to mislead anyone who
    glances at the first report.
    """
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("solo")
    _busy(0.004)
    fp.end_frame()
    first = fp.phases()["solo"]
    assert first >= 3.0, "first sample was blended toward zero"


def test_repeated_frames_smooth_toward_the_new_value():
    fp.set_enabled(True, native=False)
    # One expensive frame, then many cheap ones: the average must fall.
    fp.begin_frame(); fp.mark("p"); _busy(0.010); fp.end_frame()
    expensive = fp.phases()["p"]
    for _ in range(40):
        fp.begin_frame(); fp.mark("p"); fp.end_frame()
    assert fp.phases()["p"] < expensive / 2.0


def test_toggling_clears_accumulated_state():
    """Re-enabling must not blend against samples from a different scene."""
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); _busy(0.003); fp.end_frame()
    assert fp.phases()

    fp.set_enabled(False, native=False)
    assert fp.phases() == {}
    fp.set_enabled(True, native=False)
    assert fp.phases() == {}
    assert fp.frames() == 0


def test_scope_accumulates_across_uses_in_one_frame():
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("phase")
    with fp.scope("helper"):
        _busy(0.002)
    with fp.scope("helper"):
        _busy(0.002)
    fp.end_frame()
    # Two 2 ms uses accumulate into one 4 ms entry, not overwrite each other.
    assert fp.phases()["helper"] >= 3.0


def test_record_adds_a_span_measured_elsewhere_under_the_open_scope():
    """record() is for a span something else timed (the native combat
    kernels' compute timers): it lands as a CHILD of the scope open around
    the call, sums within the frame like a repeated scope, and adds the
    entries it is given to the calls column."""
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("sim")
    with fp.scope("cb.phasers"):
        assert fp.open_scope() == "cb.phasers"
        fp.record("k2.compute", 0.25, 3)
        fp.record("k2.compute", 0.5, 2)
    assert fp.open_scope() == "sim"
    fp.end_frame()
    assert fp.phases()["k2.compute"] == pytest.approx(0.75)
    assert fp.parents()["k2.compute"] == "cb.phasers"
    assert fp.calls()["k2.compute"] == 5


def test_record_is_a_no_op_when_disabled():
    fp.begin_frame()
    fp.record("k2.compute", 1.0, 1)
    fp.end_frame()
    assert fp.phases() == {}
    assert fp.open_scope() is None


def test_scope_is_a_passthrough_when_disabled():
    ran = []
    with fp.scope("x"):
        ran.append(1)
    assert ran == [1]
    assert fp.phases() == {}


def test_should_report_fires_on_the_interval_only():
    fp.set_enabled(True, native=False)
    fired = [fp.should_report() for _ in range(fp.REPORT_EVERY * 2)]
    assert fired.count(True) == 2
    assert fired[fp.REPORT_EVERY - 1] is True


def test_should_report_is_false_while_disabled():
    assert not any(fp.should_report() for _ in range(fp.REPORT_EVERY + 5))


def test_report_says_so_when_the_render_half_is_missing(monkeypatch):
    """A report that silently omitted the render passes would read as
    'the render costs nothing' — the single most misleading thing it could do."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()

    text = "\n".join(fp.report_lines())
    assert "UNAVAILABLE" in text


def _present_report(monkeypatch, swap_interval):
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "space", "cpu_ms": 1.0, "gpu_ms": 2.0, "calls": 1, "depth": 1},
        {"name": "present", "cpu_ms": 9.0, "gpu_ms": 0.0, "calls": 1, "depth": 1},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 12.0, "gpu_ms": 3.0, "frames": 10, "enabled": True,
                 "swap_interval": swap_interval},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    return fp.report_lines()


def test_report_flags_the_vsync_wait_when_the_interval_is_one(monkeypatch):
    lines = _present_report(monkeypatch, 1)
    assert "VSYNC ON" in lines[0]
    present = [ln for ln in lines if "present" in ln]
    assert present and "vsync wait" in present[0]


def test_report_does_not_claim_a_vsync_wait_when_uncapped(monkeypatch):
    """A hidden window defaults to interval 0. The old report hard-coded the
    vsync note and so told every headless capture the opposite of the truth:
    that a real, uncapped cost was a block it could ignore."""
    lines = _present_report(monkeypatch, 0)
    assert "uncapped" in lines[0]
    present = [ln for ln in lines if "present" in ln]
    assert present and "not a vsync wait" in present[0]


def test_report_says_unknown_rather_than_guessing(monkeypatch):
    lines = _present_report(monkeypatch, -1)
    assert "unknown" in lines[0]


def test_report_states_that_the_threads_do_not_add(monkeypatch):
    """Main and render are two timers (render-thread spec 6.9). Without
    saying so, a reader adds the two totals and gets a number no frame took
    (with the render thread on, the halves overlap)."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 5.0, "gpu_ms": 4.0, "frames": 3, "enabled": True},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()

    text = "\n".join(fp.report_lines())
    assert "do not nest" in text and "do not add up" in text
    totals = [ln for ln in text.splitlines() if ln.strip().startswith("totals:")][0]
    assert "main publish" in totals and "render cpu" in totals, totals


def test_a_phase_that_stops_running_decays_toward_zero():
    """Otherwise its last reading freezes in the table and keeps being read as
    a live cost long after the work stopped happening."""
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); _busy(0.008); fp.end_frame()
    hot = fp.phases()["p"]

    # "p" never runs again; the frames still turn over.
    for _ in range(40):
        fp.begin_frame()
        fp.mark("other")
        fp.end_frame()
    assert fp.phases()["p"] < hot / 4.0


def test_marks_repeated_in_one_frame_sum_rather_than_replace():
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("a"); _busy(0.002)
    fp.mark("b"); _busy(0.001)
    fp.mark("a"); _busy(0.002)
    fp.end_frame()
    # Both "a" spans belong to the frame's total for "a".
    assert fp.phases()["a"] >= 3.0


def _nested_frame():
    """One frame shaped like the real loop: two mark() phases, each with a
    scope subtree under it, exactly as host_loop nests them.

        sim                 <- mark
          sim.gameloop      <- scope, once per catch-up tick
            gl.ai           <- scope, inside the tick
          sim.weapons       <- scope, once per catch-up tick (since 2026-10-30)
          sim.combat        <- scope, once per catch-up tick
            cb.projectiles  <- scope, inside it
          sim.effects       <- scope, once per catch-up tick (native combat on)
          sim.collisions    <- scope, once per frame
    """
    fp.begin_frame()
    fp.mark("sim")
    fp.note_sim_ticks(3)
    for _ in range(3):
        with fp.scope("sim.gameloop"):
            with fp.scope("gl.ai"):
                _busy(0.001)
    for _ in range(3):
        with fp.scope("sim.weapons"):
            _busy(0.0005)
        with fp.scope("sim.combat"):
            with fp.scope("cb.projectiles"):
                _busy(0.001)
        with fp.scope("sim.effects"):
            _busy(0.0005)
    with fp.scope("sim.collisions"):
        _busy(0.0005)
    fp.end_frame()


def _phase_rows(lines):
    """The python-phase table's rows, keyed by the name they carry."""
    rows = {}
    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            continue
        head = stripped.split()[0]
        if head in ("sim", "sim.gameloop", "gl.ai", "sim.weapons",
                    "sim.combat", "cb.projectiles", "sim.effects",
                    "sim.collisions"):
            rows[head] = ln
    return rows


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def test_the_report_indents_children_under_their_parent(monkeypatch):
    """The Python half nests now -- sim > sim.gameloop > gl.ai -- and printing
    all of it at one indentation put children ABOVE their parents with nothing
    marking the relation, so the column summed to ~3x the real frame."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    fp.set_enabled(True, native=False)
    _nested_frame()

    lines = fp.report_lines()
    rows = _phase_rows(lines)
    assert set(rows) == {"sim", "sim.gameloop", "gl.ai", "sim.weapons",
                         "sim.combat", "cb.projectiles", "sim.effects",
                         "sim.collisions"}, sorted(rows)

    # Parents print ABOVE their children...
    order = [ln for ln in lines if ln in rows.values()]
    assert order.index(rows["sim"]) < order.index(rows["sim.gameloop"])
    assert order.index(rows["sim.gameloop"]) < order.index(rows["gl.ai"])
    assert order.index(rows["sim.combat"]) < order.index(rows["cb.projectiles"])

    # ...and deeper, so the containment is visible without reading the names.
    assert _indent_of(rows["sim.gameloop"]) > _indent_of(rows["sim"])
    assert _indent_of(rows["gl.ai"]) > _indent_of(rows["sim.gameloop"])
    assert _indent_of(rows["cb.projectiles"]) > _indent_of(rows["sim.combat"])
    assert _indent_of(rows["sim.combat"]) == _indent_of(rows["sim.gameloop"])


def test_the_report_says_the_phase_column_must_not_be_summed(monkeypatch):
    """Indentation alone still invites adding the column up. The nesting is
    stated in words as well, because that sum is ~3x the real frame cost."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    fp.set_enabled(True, native=False)
    _nested_frame()
    text = "\n".join(fp.report_lines())
    assert "included in" in text and "do not sum" in text.lower()


def test_per_tick_rows_are_marked_apart_from_per_frame_ones(monkeypatch):
    """`sim.gameloop`, `sim.weapons`, `sim.combat` and `sim.effects` (and
    everything under them) are SUMS over the frame's N catch-up ticks;
    `sim.collisions` runs once per frame. Printed adjacent with nothing
    distinguishing them, the tick count beside the table invites dividing all
    of them by N -- wrong for the per-frame rows. (Until 2026-11-02 the mark
    still treated `sim.combat` as per frame, two days after combat moved into
    the tick loop.)"""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    fp.set_enabled(True, native=False)
    _nested_frame()
    rows = _phase_rows(fp.report_lines())

    marker = fp.PER_TICK_MARK
    assert rows["sim.gameloop"].rstrip().endswith(marker), rows["sim.gameloop"]
    assert rows["gl.ai"].rstrip().endswith(marker), rows["gl.ai"]
    for name in ("sim.weapons", "sim.combat", "cb.projectiles",
                 "sim.effects"):
        assert rows[name].rstrip().endswith(marker), rows[name]
    assert not rows["sim.collisions"].rstrip().endswith(marker)
    assert not rows["sim"].rstrip().endswith(marker)
    # And the legend says what the mark means, so it is not a mystery glyph.
    assert "per tick" in "\n".join(fp.report_lines())


def test_the_phase_table_carries_per_frame_call_counts(monkeypatch):
    """The generic backstop for the per-tick problem: a row entered 3 times in
    one frame says so, so nobody has to guess which rows are sums."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    fp.set_enabled(True, native=False)
    _nested_frame()
    assert fp.calls() == {"sim": 1, "sim.gameloop": 3, "gl.ai": 3,
                          "sim.weapons": 3, "sim.combat": 3,
                          "cb.projectiles": 3, "sim.effects": 3,
                          "sim.collisions": 1}
    rows = _phase_rows(fp.report_lines())
    # "<name> <cpu ms> <calls> [mark]"
    assert rows["gl.ai"].split()[2] == "3", rows["gl.ai"]
    assert rows["sim.combat"].split()[2] == "3", rows["sim.combat"]
    assert rows["sim.collisions"].split()[2] == "1", rows["sim.collisions"]


def test_sim_ticks_is_smoothed_like_every_other_number_beside_it(monkeypatch):
    """The raw last-frame count was printed beside EMA-smoothed costs, so
    dividing one by the other mixed an instantaneous value into an average."""
    fp.set_enabled(True, native=False)
    for n in (10, 10, 10, 10, 0):
        fp.begin_frame()
        fp.note_sim_ticks(n)
        fp.end_frame()
    assert fp.sim_ticks() == 0                 # instantaneous, unchanged
    assert fp.sim_ticks_avg() > 1.0            # smoothed, still remembers the 10s

    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    tick_line = [ln for ln in fp.report_lines() if "sim ticks" in ln]
    assert tick_line, fp.report_lines()
    assert "avg" in tick_line[0] and "last frame" in tick_line[0]


def test_report_flags_a_dead_gpu_column_rather_than_printing_zeros(monkeypatch):
    """A driver that returns zeroed GL_TIMESTAMP counters (Apple's GL does)
    yields a full column of 0.000, which reads as 'the GPU is free' -- the
    exact misreading the UNAVAILABLE line exists to prevent elsewhere."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 0.0, "calls": 1, "depth": 0},
        {"name": "present", "cpu_ms": 7.0, "gpu_ms": 0.0, "calls": 1, "depth": 1},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 0.0, "frames": 400, "enabled": True,
                 "swap_interval": 0},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    text = "\n".join(fp.report_lines())
    assert "GPU TIMING UNAVAILABLE" in text
    # And the column itself must not read as a measured zero.
    frame_row = [ln for ln in fp.report_lines()
                 if ln.strip().startswith("render ")][0]
    assert "0.000" not in frame_row, frame_row


def _elapsed_report(monkeypatch, timer="elapsed", frames=400):
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 5.0, "calls": 1, "depth": 0,
         "gpu_measured": timer != "none"},
        {"name": "space", "cpu_ms": 3.0, "gpu_ms": 4.25, "calls": 1, "depth": 1,
         "gpu_measured": timer != "none"},
        {"name": "space.opaque", "cpu_ms": 1.0, "gpu_ms": 0.0, "calls": 1,
         "depth": 2, "gpu_measured": timer == "timestamp"},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 5.0 if timer != "none" else 0.0,
                 "frames": frames, "enabled": True, "swap_interval": 0,
                 "gpu_timer": timer},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    return fp.report_lines()


def _row(lines, name):
    return [ln for ln in lines if ln.strip().startswith(name + " ")][0]


def test_a_nested_scope_under_time_elapsed_shows_a_dash_not_a_zero(monkeypatch):
    """GL_TIME_ELAPSED cannot nest, so nested scopes carry no GPU query. A
    0.000 there would read as a free pass; the column must say 'not timed'."""
    lines = _elapsed_report(monkeypatch)
    # columns: label, cpu ms, gpu ms, calls
    assert _row(lines, "space.opaque").split()[:3] == ["space.opaque", "1.000", "-"]
    assert _row(lines, "space").split()[:3] == ["space", "3.000", "4.250"]


def test_the_report_names_the_time_elapsed_limitation(monkeypatch):
    text = "\n".join(_elapsed_report(monkeypatch))
    assert "GL_TIME_ELAPSED" in text
    assert "top-level" in text
    assert "GPU TIMING UNAVAILABLE" not in text


def test_a_driver_with_no_gpu_timer_is_unavailable_from_the_first_frame(monkeypatch):
    """No counter bits at all is known from the driver up front, so the
    report does not wait GPU_ZERO_FRAMES of zeros to say so."""
    text = "\n".join(_elapsed_report(monkeypatch, timer="none", frames=1))
    assert "GPU TIMING UNAVAILABLE" in text
    assert "counter" in text


def _cpu_only_report(monkeypatch):
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 0.0, "calls": 1, "depth": 0,
         "gpu_measured": False},
        {"name": "space", "cpu_ms": 3.0, "gpu_ms": 0.0, "calls": 1, "depth": 1,
         "gpu_measured": False},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 0.0, "frames": 400, "enabled": True,
                 "swap_interval": 0, "gpu_timer": "none",
                 "gpu_requested": False},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    return fp.report_lines()


def test_cpu_only_report_says_gpu_timing_is_off_not_unavailable(monkeypatch):
    """Off is a choice, not a broken driver. Calling it UNAVAILABLE would send
    a reader chasing a driver fault that does not exist."""
    text = "\n".join(_cpu_only_report(monkeypatch))
    assert "GPU timing OFF" in text
    assert "UNAVAILABLE" not in text
    assert "DAUNTLESS_PROFILE_GPU=1" in text


def test_cpu_only_report_prints_no_gpu_numbers(monkeypatch):
    lines = _cpu_only_report(monkeypatch)
    assert _row(lines, "space").split()[:3] == ["space", "3.000", "-"]
    totals = [ln for ln in lines if ln.strip().startswith("totals:")][0]
    assert "gpu off" in totals, totals


def test_gpu_timing_is_requested_only_by_profile_gpu_1(monkeypatch):
    monkeypatch.delenv("DAUNTLESS_PROFILE_GPU", raising=False)
    assert fp.gpu_timing_requested_from_env() is False
    for value, expected in (("1", True), ("0", False), ("", False),
                            ("yes", False)):
        monkeypatch.setenv("DAUNTLESS_PROFILE_GPU", value)
        assert fp.gpu_timing_requested_from_env() is expected, value


def test_a_working_gpu_column_is_not_flagged(monkeypatch):
    """The flag must key on 'zero across many resolved frames', not on any
    zero: a cheap pass legitimately measures 0.000."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 5.0, "calls": 1, "depth": 0},
        {"name": "anim", "cpu_ms": 1.0, "gpu_ms": 0.0, "calls": 1, "depth": 1},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 5.0, "frames": 400, "enabled": True,
                 "swap_interval": 0},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    text = "\n".join(fp.report_lines())
    assert "GPU TIMING UNAVAILABLE" not in text


def test_an_over_long_label_is_visibly_marked_not_silently_clipped(monkeypatch):
    """A clipped name reads as a different, shorter phase -- and panel scopes
    (`ui.<panel name>`, indented under ui.render_all) do overflow the column."""
    from engine import host_io
    long_name = "ui.a_panel_with_a_really_long_name_indeed"
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": long_name, "cpu_ms": 1.0, "gpu_ms": 1.0, "calls": 1, "depth": 2},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 1.0, "gpu_ms": 1.0, "frames": 10, "enabled": True,
                 "swap_interval": 0},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame()
    fp.mark("ui_panels")
    with fp.scope(long_name):
        pass
    fp.end_frame()

    lines = fp.report_lines()
    clipped = [ln for ln in lines if long_name[:20] in ln]
    assert clipped, lines
    for ln in clipped:
        assert long_name in ln or fp.CLIP_MARK in ln, ln


def test_report_is_ascii_only(monkeypatch):
    """The report is written from inside the frame loop, and Windows consoles
    default to cp1252. A box-drawing character in a printed line raises
    UnicodeEncodeError there — the profiler taking down the game it measures.
    This caught exactly that on the first live run."""
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 5.0, "calls": 1, "depth": 0},
        {"name": "present", "cpu_ms": 7.0, "gpu_ms": 0.0, "calls": 1, "depth": 1},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 5.0, "frames": 9, "enabled": True},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()

    for line in fp.report_lines():
        line.encode("cp1252")   # raises UnicodeEncodeError on failure


def test_print_report_never_raises(monkeypatch):
    """A dead or encoding-hostile stream must drop the report, not the frame."""
    import sys

    class _Hostile:
        def write(self, _):
            raise UnicodeEncodeError("cp1252", "x", 0, 1, "nope")

    monkeypatch.setattr(sys, "stderr", _Hostile())
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    fp.print_report()     # must return normally


def test_report_names_an_idle_capture_as_idle(monkeypatch):
    """The failure this exists to prevent: every early capture with this
    profiler measured a game with no combat in it (QuickBattle boots with an
    empty enemy list; the Maelstrom missions fire nothing in 900 ticks), and
    nothing in the output said so. Conclusions were drawn from an idle game."""
    monkeypatch.setattr(fp, "scene_summary",
                        lambda: "  scene: 9 ships, 0 projectiles in flight, "
                                "0 hull-damaged   <- IDLE: no combat")
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 1.0, "gpu_ms": 1.0, "frames": 5, "enabled": True,
                 "swap_interval": 0},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    text = "\n".join(fp.report_lines())
    assert "IDLE" in text


def test_scene_summary_never_raises_without_a_world():
    """Called at report time from inside the frame loop; there may be no
    mission (teardown, a swap in progress, a headless import context)."""
    line = fp.scene_summary()
    assert "scene:" in line


def test_scene_summary_flags_a_live_fight_as_not_idle(monkeypatch):
    class _Hull:
        def GetCondition(self): return 40.0
        def GetMaxCondition(self): return 100.0

    class _Ship:
        def GetHull(self): return _Hull()

    import engine.appc.ship_iter as si
    import engine.appc.projectiles as pr
    monkeypatch.setattr(si, "iter_ships", lambda: [_Ship(), _Ship()])
    monkeypatch.setattr(pr, "_active", [object(), object(), object()])

    line = fp.scene_summary()
    assert "2 ships" in line
    assert "3 projectiles" in line
    assert "2 hull-damaged" in line
    assert "IDLE" not in line


def test_enabling_mid_frame_does_not_report_a_garbage_total():
    """Toggling the profiler on is the DOCUMENTED primary workflow: the user
    hits the key mid-frame, so that frame's begin_frame() already ran while
    disabled and no-opped.

    end_frame() then measured (now - _frame_t0) with _frame_t0 still 0.0 --
    i.e. perf_counter() from its arbitrary epoch, hundreds of thousands of
    seconds. Because reset() also cleared _frame_seeded, that value was
    ASSIGNED rather than blended, so the headline "python loop" total started
    at ~8.5e8 ms and decayed over the following reports, reading as though the
    frame were getting faster.

    A frame the profiler did not open must not be reported at all.
    """
    fp.set_enabled(True, native=False)
    fp.reset()

    # The frame that was already in flight when the profiler came on: no
    # begin_frame(), because it ran before enabling.
    fp.end_frame()
    assert fp.frame_ms() == 0.0, (
        f"a frame that was never opened was reported as {fp.frame_ms()} ms")

    # A properly opened frame still reports.
    fp.begin_frame()
    fp.end_frame()
    assert fp.frame_ms() > 0.0
    assert fp.frame_ms() < 1000.0, (
        f"frame total {fp.frame_ms()} ms is wall-clock-epoch garbage, "
        "not a frame duration")


def test_reset_clears_the_report_interval_and_tick_count():
    """reset() left _since_report and _sim_ticks standing. A toggle-off /
    toggle-on near the end of an interval therefore made the very next frame
    report -- which is what turned the seeding bug above into an immediately
    visible ~8.5e8 ms line rather than a quietly wrong average."""
    fp.set_enabled(True, native=False)
    fp.note_sim_ticks(17)
    for _ in range(5):
        fp.begin_frame()
        fp.end_frame()

    fp.reset()
    assert fp.sim_ticks() == 0, "stale tick count survived a reset"
    # A full interval must elapse from the reset, not from wherever the
    # previous run happened to leave the counter.
    for i in range(fp.REPORT_EVERY - 1):
        assert not fp.should_report(), (
            f"reported after {i + 1} frames; the interval survived the reset")
    assert fp.should_report()


# ── Rock load line ───────────────────────────────────────────────────────────

_FAR = {"sources": 2, "rocks": 1, "impostors": 3, "specks": 40, "draw_calls": 61,
        "near_cells": 312, "near_small": 640, "near_large": 48, "near_ghosted": 1,
        "near_meshes": 410, "near_billboards": 270, "near_fading": 30,
        "band_specks": 900, "speck_cells": 75, "puffs": 400}
_MINORS = {"clouds": 4, "minors": 2300, "drawn": 2100, "bins": 9, "draw_calls": 12}


def test_rock_summary_states_every_band_and_the_draw_calls(monkeypatch):
    """The 'how many rocks, drawn how' line Mark asked for: near (streamed and
    drawn as meshes / billboards), speck band, puffs, far impostors + specks, minors,
    and the draw calls each side issued -- all from the last frame's stats."""
    from engine import renderer
    monkeypatch.setattr(renderer, "far_enabled", lambda: True)
    monkeypatch.setattr(renderer, "far_stats", lambda: dict(_FAR))
    monkeypatch.setattr(renderer, "minors_stats", lambda: dict(_MINORS))
    line = fp.rock_summary()
    for piece in ("cells 312", "small 640", "large 48", "ghosted 1",
                  "meshes 410", "billboards 270", "speck band 900 (75 cells)", "puffs 400",
                  "impostors 3", "specks 40", "minors 2100/2300 drawn",
                  "draw calls 61 rock + 12 minor"):
        assert piece in line, (piece, line)


def test_rock_summary_states_the_translucent_fades(monkeypatch):
    """Rock fade (2026-10-03): how many of the drawn billboards drew
    translucent (fading) rather than solid or dithered."""
    from engine import renderer
    monkeypatch.setattr(renderer, "far_enabled", lambda: True)
    monkeypatch.setattr(renderer, "far_stats", lambda: dict(_FAR))
    monkeypatch.setattr(renderer, "minors_stats", lambda: dict(_MINORS))
    line = fp.rock_summary()
    assert "billboards 270, fading 30" in line, line
    assert "mid" not in line, line


def test_rock_summary_says_when_the_tier_is_off(monkeypatch):
    from engine import renderer
    monkeypatch.setattr(renderer, "far_enabled", lambda: False)
    monkeypatch.setattr(renderer, "far_stats", lambda: dict(_FAR))
    monkeypatch.setattr(renderer, "minors_stats", lambda: dict(_MINORS))
    assert "ROCK FIELDS OFF" in fp.rock_summary()


def test_rock_summary_never_raises(monkeypatch):
    """A profiler must never be the thing that raises inside the frame loop."""
    from engine import renderer

    def boom():
        raise RuntimeError("no host")
    monkeypatch.setattr(renderer, "far_enabled", boom)
    monkeypatch.setattr(renderer, "far_stats", boom)
    monkeypatch.setattr(renderer, "minors_stats", boom)
    assert "rocks: unavailable" in fp.rock_summary()


def test_the_report_carries_the_rock_line(monkeypatch):
    from engine import host_io, renderer
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(host_io, "profiler_frame",
                        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0,
                                 "enabled": False})
    monkeypatch.setattr(renderer, "far_enabled", lambda: True)
    monkeypatch.setattr(renderer, "far_stats", lambda: dict(_FAR))
    monkeypatch.setattr(renderer, "minors_stats", lambda: dict(_MINORS))
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    lines = fp.report_lines()
    assert any(ln.strip().startswith("rocks:") for ln in lines)


# ── GPU focus (perf-register.md M-1) ─────────────────────────────────────────

def test_gpu_focus_is_read_from_a_comma_list(monkeypatch):
    monkeypatch.delenv("DAUNTLESS_PROFILE_GPU_FOCUS", raising=False)
    assert fp.gpu_focus_from_env() == []
    monkeypatch.setenv("DAUNTLESS_PROFILE_GPU_FOCUS",
                       " space.opaque, rock.puffs.draw ,,")
    assert fp.gpu_focus_from_env() == ["space.opaque", "rock.puffs.draw"]


def test_a_gpu_focus_turns_gpu_timing_on(monkeypatch):
    """A focus without GPU timing would time nothing, silently."""
    monkeypatch.delenv("DAUNTLESS_PROFILE_GPU", raising=False)
    monkeypatch.setenv("DAUNTLESS_PROFILE_GPU_FOCUS", "space.opaque")
    assert fp.gpu_timing_requested_from_env() is True


def test_the_report_names_the_focus_scopes(monkeypatch):
    from engine import host_io
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [
        {"name": "render", "cpu_ms": 8.0, "gpu_ms": 5.0, "calls": 1, "depth": 0,
         "gpu_measured": True},
        {"name": "space", "cpu_ms": 3.0, "gpu_ms": 4.25, "calls": 1, "depth": 1,
         "gpu_measured": True},
        {"name": "space.opaque", "cpu_ms": 1.0, "gpu_ms": 2.5, "calls": 1,
         "depth": 2, "gpu_measured": True},
        {"name": "space.shield", "cpu_ms": 0.5, "gpu_ms": 0.0, "calls": 1,
         "depth": 2, "gpu_measured": False},
    ])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 8.0, "gpu_ms": 5.0, "frames": 400, "enabled": True,
                 "swap_interval": 0, "gpu_timer": "elapsed",
                 "gpu_requested": True, "gpu_focus": ["space.opaque"]},
    )
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()
    lines = fp.report_lines()
    text = "\n".join(lines)
    assert "GPU focus: space.opaque" in text
    assert _row(lines, "space.opaque").split()[:3] == ["space.opaque", "1.000",
                                                       "2.500"]
    assert _row(lines, "space.shield").split()[:3] == ["space.shield", "0.500",
                                                       "-"]


_HULLS = {"opaque_instances": 40, "opaque_culled": 24, "opaque_mesh_draws": 410,
          "shadow_instances": 9, "shadow_culled": 55, "shadow_mesh_draws": 80}


def test_hull_summary_states_both_passes(monkeypatch):
    """Phase 5a: the hull pass and the shadow pass, each as drawn / culled /
    mesh draws, so a slow space.opaque or shadow scope reads against its load."""
    from engine import renderer
    monkeypatch.setattr(renderer, "hull_stats", lambda: dict(_HULLS), raising=False)
    line = fp.hull_summary()
    assert "opaque 40 drawn, 24 culled, 410 mesh draws" in line, line
    assert "shadow 9 drawn, 55 culled, 80 mesh draws" in line, line


def test_hull_summary_never_raises(monkeypatch):
    from engine import renderer

    def boom():
        raise RuntimeError("no native module")
    monkeypatch.setattr(renderer, "hull_stats", boom, raising=False)
    assert fp.hull_summary() == "  hulls: unavailable"


def test_the_report_says_whether_the_native_feeds_ran(monkeypatch):
    """A perf capture must show from its log that the beam and torpedo feeds
    were native every frame, and every item they skipped, by reason (only
    the reasons that were counted)."""
    from engine import host_io
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False},
    )
    monkeypatch.setattr(nc, "beam_feed_counts", lambda: {
        "native": 118,
        "skips": dict(dict.fromkeys(_h.combat_beam_skip_names(), 0),
                      frames=2, part_stale=3)})
    monkeypatch.setattr(nc, "torpedo_feed_counts", lambda: {
        "native": 120,
        "skips": dict.fromkeys(_h.combat_torpedo_skip_names(), 0)})
    fp.set_enabled(True, native=False)
    fp.begin_frame(); fp.mark("p"); fp.end_frame()

    lines = [ln for ln in fp.report_lines() if " feed: " in ln]
    assert lines == [
        "  beam feed: native 118, skipped 5 (frames 2, part_stale 3)",
        "  torpedo feed: native 120, skipped 0"]


def test_collisions_native_line_prints_with_the_report():
    """The counters set by real refusals (T20 slice 20-J: the refusal
    counters are C): five frames whose duck pair is refused, then two that
    left a body out of their snapshot."""
    from engine.appc import native_collisions as nco
    from engine.core import frame_profiler
    from tests.helpers import collision_refusal_scene as crs
    nco.reset_counts()
    try:
        crs.refuse(pair_frames=5, snapshot_frames=2)
        (line,) = frame_profiler._collisions_native_lines()
        assert line == ("  collisions native: frames native 5, python 2; "
                        "asks 5 (%s 5)" % crs.DUCK_WHY)
    finally:
        nco.reset_counts()


def test_gc_refreeze_line_prints_with_the_report(monkeypatch):
    from engine.core import frame_profiler, gc_freeze
    monkeypatch.setattr(gc_freeze, "counts", lambda: {
        "passes": 5, "refrozen": 3,
        "skips": {"gen1": 1, "cap": 0, "no_growth": 1, "unfrozen": 0}})
    (line,) = frame_profiler._gc_refreeze_lines()
    assert line == ("  gc refreeze: passes 5, refrozen 3, skipped 2 "
                    "(gen1 1, no_growth 1)")
    assert "_gc_refreeze_lines()" in __import__("inspect").getsource(
        frame_profiler.report_lines)
