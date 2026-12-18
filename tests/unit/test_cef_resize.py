"""Unit tests for the CEF OSR resize-decision helper.

The helper decides whether the windowless CEF browser must be re-sized to
track the host window, and to what logical size + device-scale-factor. CEF
lays out HTML/CSS in *logical* pixels (window points) and rasterises at
logical x dsf device pixels; keeping the overlay 1:1 with the framebuffer
(no stretch, DPI-correct) means logical == window-points and dsf ==
framebuffer/window. See engine/host_loop.py:_compute_cef_resize.
"""

from engine.host_loop import _compute_cef_resize


def test_no_change_returns_none():
    # Startup non-Retina state: view already matches the window, dsf 1.0.
    assert _compute_cef_resize(1280, 720, 1280, 720, 1280, 720, 1.0) is None


def test_no_change_retina_returns_none():
    # Retina: framebuffer is 2x the window points, dsf 2.0, view matches.
    assert _compute_cef_resize(2560, 1440, 1280, 720, 1280, 720, 2.0) is None


def test_grow_window_reports_new_logical_size():
    # Window grew to 1600x900 points (non-Retina). New logical view must be
    # the window *points*, not the framebuffer pixels, else the UI re-stretches.
    out = _compute_cef_resize(1600, 900, 1600, 900, 1280, 720, 1.0)
    assert out == (1600, 900, 1.0)


def test_grow_window_retina_uses_points_not_pixels():
    # Retina window grown to 1600x900 points => framebuffer 3200x1800.
    # Logical view stays in points (1600x900); dsf stays 2.0.
    out = _compute_cef_resize(3200, 1800, 1600, 900, 1280, 720, 2.0)
    assert out == (1600, 900, 2.0)


def test_dpi_change_only_triggers_resize():
    # Window dragged to a different-DPI monitor: same point size, new dsf.
    out = _compute_cef_resize(1280, 720, 1280, 720, 1280, 720, 2.0)
    assert out == (1280, 720, 1.0)


def test_zero_window_size_is_ignored():
    # Minimised / zero-size window must not produce a degenerate resize.
    assert _compute_cef_resize(0, 0, 0, 0, 1280, 720, 1.0) is None


# ── Desktop scaling on Windows / Linux X11 (issues #46, #51, #38) ─────────
# The window is reported in physical pixels (framebuffer == window), so the
# UI scale comes in as `ui_scale` (engine/ui/ui_scale.py:layout_scale): the
# view shrinks by it and the dsf rises by it, so CEF still rasterises 1:1
# with the framebuffer (sharp) while the layout is the intended size.

def test_windows_4k_at_150_percent_lays_out_at_2560x1440():
    assert _compute_cef_resize(3840, 2160, 3840, 2160, 3840, 2160, 1.0,
                               ui_scale=1.5) == (2560, 1440, 1.5)


def test_windows_4k_scaled_steady_state_returns_none():
    assert _compute_cef_resize(3840, 2160, 3840, 2160, 2560, 1440, 1.5,
                               ui_scale=1.5) is None


def test_windows_4k_at_300_percent_lays_out_at_720_lines():
    assert _compute_cef_resize(3840, 2160, 3840, 2160, 3840, 2160, 1.0,
                               ui_scale=3.0) == (1280, 720, 3.0)


def test_linux_x11_at_200_percent():
    assert _compute_cef_resize(2560, 1440, 2560, 1440, 2560, 1440, 1.0,
                               ui_scale=2.0) == (1280, 720, 2.0)


def test_retina_with_ui_scale_one_is_unchanged():
    assert _compute_cef_resize(5120, 2880, 2560, 1440, 1280, 720, 2.0,
                               ui_scale=1.0) == (2560, 1440, 2.0)


def test_moving_to_a_100_percent_monitor_drops_the_scale():
    # Dragged from a 150% monitor to a 100% one: same window, scale 1.
    assert _compute_cef_resize(3840, 2160, 3840, 2160, 2560, 1440, 1.5,
                               ui_scale=1.0) == (3840, 2160, 1.0)


def test_boot_probe_from_an_empty_view():
    # run()'s boot call passes 0x0 at dsf 0 so the first answer always lands.
    assert _compute_cef_resize(1920, 1080, 1920, 1080, 0, 0, 0.0) == (
        1920, 1080, 1.0)


def test_fractional_scale_keeps_the_raster_one_to_one():
    w, h, dsf = _compute_cef_resize(2560, 1440, 2560, 1440, 0, 0, 0.0,
                                    ui_scale=1.25)
    assert (w, h) == (2048, 1152)
    assert abs(w * dsf - 2560) < 1e-6
