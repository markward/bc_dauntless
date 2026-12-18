"""How large the CEF UI is laid out: the desktop's scale, or the player's.

Issues #46, #51 and #38. CEF lays the page out in logical (CSS) pixels and
rasterises it at logical x device-scale-factor. host_loop._compute_cef_resize
used to take the logical view = the window size and dsf = framebuffer /
window. That is right where GLFW reports the window in POINTS (macOS, and
Linux Wayland with a buffer scale): a Retina screen gets dsf 2.

Windows, and Linux X11, report the window in PHYSICAL pixels instead, so
framebuffer == window and the dsf stayed 1 at every desktop scale. A 4K
screen at 150-300% laid the page out at 3840x2160 and every panel was a half
or a quarter of its intended size. There the desktop's scale is what GLFW's
glfwGetWindowContentScale reports (host_io.window_content_scale).

THE RULE (`layout_scale`), the factor the layout grows by on top of
framebuffer / window:

  - `[graphics] ui_scale` in settings.json, when set (> 0): the player's
    choice, clamped to 0.5-4. Its meaning is the Windows percentage / 100:
    screen pixels per UI pixel. So the factor is ui_scale / (fb / window).
  - else, where fb / window is already > 1 (Retina, Wayland): 1. The
    platform's own ratio does the job; GLFW's content scale there is the
    SAME factor, so multiplying the two would double the Mac UI.
  - else the desktop content scale, at least 1, and never so large that the
    layout drops below AUTO_MIN_LAYOUT_HEIGHT lines (today's default window
    is 1280x720 at scale 1; the HUD was never laid out for less).
  - a missing or nonsense content scale (stale build, headless): 1, which
    is the old behaviour exactly.

Pure functions only: nothing here reads a binding or a file at import.
"""
from __future__ import annotations

import math

# The sane range for the settings.json override.
UI_SCALE_MIN = 0.5
UI_SCALE_MAX = 4.0

# The automatic rule never lays the UI out in fewer lines than this.
AUTO_MIN_LAYOUT_HEIGHT = 720

# fb / window this close to 1 means "the platform reports physical pixels".
_RATIO_EPS = 1e-3


def _finite_positive(value):
    """`value` as a float when it is a finite number > 0, else None. A bool
    is not a number here (json `true` must not read as scale 1)."""
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0.0:
        return None
    return f


def parse_override(raw) -> float:
    """The `[graphics] ui_scale` value as a clamped scale, or 0.0 for auto
    (absent, 0, negative, or not a number)."""
    f = _finite_positive(raw)
    if f is None:
        return 0.0
    return max(UI_SCALE_MIN, min(f, UI_SCALE_MAX))


def read_override(store=None) -> float:
    """Read `[graphics] ui_scale` from settings.json through SettingsStore,
    at USE (the config dir can change after import). Never raises: a bad
    or unreadable file is auto."""
    try:
        if store is None:
            from engine.settings_store import SettingsStore
            store = SettingsStore()
            store.load()
        return parse_override(store.get("graphics", "ui_scale", 0.0))
    except Exception as exc:  # a settings problem must never stop the UI
        try:
            from engine import dev_mode
            dev_mode.log_swallowed("ui_scale setting read", exc)
        except Exception:
            pass
        return 0.0


# ── The live CEF view: ONE place that says how big a CSS pixel is ─────────
# host_loop.run() publishes every view it hands CEF (boot and every resize),
# so a panel that hit-tests its own CEF chrome against the framebuffer
# cursor reads the dsf CEF actually rasterises at, rather than re-deriving
# framebuffer / window (wrong once the desktop scale is applied).
_cef_view = None  # (view_w, view_h, dsf) or None before any CEF view


def publish_cef_view(view_w, view_h, dsf) -> None:
    """Record the view and dsf just handed to cef_initialize / cef_resize."""
    global _cef_view
    _cef_view = (int(view_w), int(view_h), float(dsf))


def cef_px_per_css(h, fb) -> float:
    """Framebuffer pixels per CEF CSS pixel, for hit-testing CEF-drawn
    chrome with the framebuffer cursor. The published dsf when a CEF view
    exists; else (no CEF view: unit tests, a --no-cef build) the old
    framebuffer / window height, which is what CEF would have used.
    Never raises; 1.0 when nothing is known."""
    if _cef_view is not None and _cef_view[2] > 0.0:
        return _cef_view[2]
    return gl_px_per_point(h, fb)


def gl_px_per_point(h, fb) -> float:
    """Framebuffer pixels per window unit: the device scale the NATIVE GL
    passes size their points by (frame_prepare.cc: framebuffer / window
    height -- the subsystem pins, the reticle, the star map). Hit-tests of
    something those passes DRAW (a pin, a gizmo handle) must use this, not
    the CEF dsf, or the pick radius and the drawn disc disagree on a scaled
    Windows desktop. 1.0 when unknown."""
    try:
        fb_h = float(fb[1])
        _w, win_h = h.window_size()
        return fb_h / float(win_h) if win_h > 0 and fb_h > 0 else 1.0
    except Exception:
        return 1.0


def layout_scale(fb_w, fb_h, win_w, win_h, content_scale,
                 override=0.0) -> float:
    """The factor the CEF layout is scaled by on top of framebuffer / window
    (see the module docstring for the rule). 1.0 = the old behaviour."""
    if win_w <= 0 or win_h <= 0 or fb_w <= 0 or fb_h <= 0:
        return 1.0
    platform_ratio = float(fb_w) / float(win_w)
    forced = parse_override(override)
    if forced > 0.0:
        return forced / platform_ratio
    if platform_ratio > 1.0 + _RATIO_EPS:
        return 1.0
    scale = _finite_positive(content_scale)
    if scale is None:
        return 1.0
    scale = min(scale, UI_SCALE_MAX,
                float(win_h) / float(AUTO_MIN_LAYOUT_HEIGHT))
    return max(1.0, scale)
