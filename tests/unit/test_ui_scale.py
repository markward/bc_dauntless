"""The CEF UI scale rule (issues #46, #51, #38).

On Windows, and on Linux X11, GLFW reports the window in PHYSICAL pixels, so
framebuffer == window and the old device-scale-factor (framebuffer / window)
stayed 1 at every desktop scale: a 4K screen at 150-300% laid the UI out at
3840x2160 and every panel was a half or a quarter of its intended size. On
macOS Retina framebuffer / window already carries the factor (2), so the Mac
must stay exactly as it is.

`layout_scale` answers how much LARGER than one CSS pixel per window unit the
UI is laid out; host_loop._compute_cef_resize turns it into the view size and
dsf. See engine/ui/ui_scale.py.
"""
import math

import pytest

from engine.ui import ui_scale
from engine.ui.ui_scale import layout_scale, parse_override


# ── The automatic rule ─────────────────────────────────────────────────────

def test_windows_4k_at_150_percent_uses_the_desktop_scale():
    # GLFW on Windows: framebuffer == window == 3840x2160, content scale 1.5.
    assert layout_scale(3840, 2160, 3840, 2160, 1.5) == 1.5


def test_windows_1080p_at_100_percent_is_unchanged():
    assert layout_scale(1920, 1080, 1920, 1080, 1.0) == 1.0


def test_macos_retina_is_unchanged():
    # framebuffer is 2x the window points; GLFW's content scale is ALSO 2.
    # Multiplying the two would double the Mac UI: the platform's own ratio
    # already does the job, so no extra layout scale.
    assert layout_scale(5120, 2880, 2560, 1440, 2.0) == 1.0


def test_linux_x11_at_200_percent_uses_the_desktop_scale():
    # X11 reports the window in pixels, and Xft.dpi 192 -> content scale 2.
    assert layout_scale(2560, 1440, 2560, 1440, 2.0) == 2.0


def test_windows_4k_at_300_percent():
    # Issue #38: a 65" UHD at 300% -> a 1280x720 layout.
    assert layout_scale(3840, 2160, 3840, 2160, 3.0) == 3.0


def test_small_window_never_lays_out_shorter_than_720_lines():
    # The default 1280x720 window on a 150% desktop: scaling would lay the
    # HUD out in 853x480, which it was never designed for. The auto rule
    # stops at the 720-line layout today's default window already gets.
    assert layout_scale(1280, 720, 1280, 720, 1.5) == 1.0
    assert layout_scale(1920, 1080, 1920, 1080, 2.0) == 1.5


def test_desktop_scale_below_100_percent_never_shrinks_the_ui():
    assert layout_scale(1920, 1080, 1920, 1080, 0.75) == 1.0


def test_missing_content_scale_is_todays_behaviour():
    # A stale build without the binding: content scale None -> scale 1.
    assert layout_scale(3840, 2160, 3840, 2160, None) == 1.0
    for bad in (0.0, -1.0, float("nan"), float("inf"), "x"):
        assert layout_scale(3840, 2160, 3840, 2160, bad) == 1.0


def test_zero_window_is_scale_one():
    assert layout_scale(0, 0, 0, 0, 2.0) == 1.0


# ── The settings.json override: [graphics] ui_scale ────────────────────────

def test_override_replaces_the_desktop_scale():
    # ui_scale = screen pixels per UI pixel, like Windows' percentage / 100.
    assert layout_scale(3840, 2160, 3840, 2160, 1.5, override=3.0) == 3.0


def test_override_bypasses_the_720_line_floor():
    # An explicit choice is the player's: no floor.
    assert layout_scale(1280, 720, 1280, 720, 1.0, override=2.0) == 2.0


def test_override_on_retina_is_relative_to_the_platform_ratio():
    # The same meaning on the Mac: ui_scale 1 = one screen pixel per UI
    # pixel, so the layout grows to the framebuffer (factor 0.5 of points).
    assert layout_scale(5120, 2880, 2560, 1440, 2.0, override=1.0) == 0.5
    assert layout_scale(5120, 2880, 2560, 1440, 2.0, override=3.0) == 1.5


def test_parse_override_absent_zero_and_garbage_mean_auto():
    for raw in (None, 0, 0.0, -1, "garbage", "", [], {}, True, False,
                float("nan"), float("inf")):
        assert parse_override(raw) == 0.0, raw


def test_parse_override_clamps_to_the_sane_range():
    assert parse_override(10) == ui_scale.UI_SCALE_MAX == 4.0
    assert parse_override(0.1) == ui_scale.UI_SCALE_MIN == 0.5
    assert parse_override(1.25) == 1.25
    assert parse_override("2") == 2.0


def test_read_override_reads_graphics_ui_scale(tmp_path):
    from engine.settings_store import SettingsStore
    path = tmp_path / "settings.json"
    path.write_text('{"version": 3, "graphics": {"ui_scale": 3}}',
                    encoding="utf-8")
    store = SettingsStore(path)
    store.load()
    assert ui_scale.read_override(store) == 3.0


def test_read_override_absent_is_auto(tmp_path):
    from engine.settings_store import SettingsStore
    store = SettingsStore(tmp_path / "missing.json")
    store.load()
    assert ui_scale.read_override(store) == 0.0


def test_read_override_never_raises():
    class _Broken:
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert ui_scale.read_override(_Broken()) == 0.0


# ── The native binding: soft-guarded ───────────────────────────────────────

def test_host_io_window_content_scale_is_soft_guarded(monkeypatch):
    import types
    from engine import host_io
    monkeypatch.setattr(host_io, "_h", types.SimpleNamespace())
    assert host_io.window_content_scale() is None
    monkeypatch.setattr(host_io, "_h", types.SimpleNamespace(
        window_content_scale=lambda: (1.5, 1.5)))
    assert host_io.window_content_scale() == 1.5
    monkeypatch.setattr(host_io, "_h", None)
    assert host_io.window_content_scale() is None


def test_host_io_window_content_scale_swallows_a_raising_binding(monkeypatch):
    import types
    from engine import host_io

    def _boom():
        raise RuntimeError("window_content_scale: init must be called first")
    monkeypatch.setattr(host_io, "_h", types.SimpleNamespace(
        window_content_scale=_boom))
    assert host_io.window_content_scale() is None


def test_real_binding_reports_a_positive_scale_when_built():
    _h = pytest.importorskip("_dauntless_host")
    assert hasattr(_h, "window_content_scale"), (
        "stale build: rebuild build/ (cmake --build build)")


# ── The live CEF view: one source of truth for panels' hit-tests ──────────

class _FakeWindow:
    def __init__(self, win):
        self._win = win

    def window_size(self):
        return self._win


def test_cef_px_per_css_reads_the_published_view(monkeypatch):
    # Windows 150%: framebuffer == window, but CEF rasterises at 1.5.
    monkeypatch.setattr(ui_scale, "_cef_view", None)
    ui_scale.publish_cef_view(2560, 1440, 1.5)
    h = _FakeWindow((3840, 2160))
    assert ui_scale.cef_px_per_css(h, (3840, 2160)) == 1.5
    # ...while the GL passes still size points by framebuffer / window.
    assert ui_scale.gl_px_per_point(h, (3840, 2160)) == 1.0


def test_cef_px_per_css_on_retina_is_unchanged(monkeypatch):
    monkeypatch.setattr(ui_scale, "_cef_view", None)
    h = _FakeWindow((2560, 1440))
    assert ui_scale.cef_px_per_css(h, (5120, 2880)) == 2.0   # fallback
    ui_scale.publish_cef_view(2560, 1440, 2.0)
    assert ui_scale.cef_px_per_css(h, (5120, 2880)) == 2.0   # published
    assert ui_scale.gl_px_per_point(h, (5120, 2880)) == 2.0


def test_scale_helpers_never_raise(monkeypatch):
    monkeypatch.setattr(ui_scale, "_cef_view", None)

    class _Broken:
        def window_size(self):
            raise RuntimeError("no window")
    assert ui_scale.cef_px_per_css(_Broken(), (100, 100)) == 1.0
    assert ui_scale.gl_px_per_point(object(), (100, 100)) == 1.0
    assert ui_scale.gl_px_per_point(_FakeWindow((0, 0)), (100, 100)) == 1.0
