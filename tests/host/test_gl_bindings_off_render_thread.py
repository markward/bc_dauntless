"""The GL-at-call-time bindings, called from main with the render thread on.

Render-thread spec 2026-12-03 §4 (plan Task 4): with DAUNTLESS_RENDER_INLINE=0
the GL context lives on the render thread and main has none, so none of these
bindings may make a GL call when Python calls it. Each one became stored state
a pass applies at its next draw, a GPU queue job, a cached value, or a
blocking render_call:

  set_system_nebula_profile,   stored; uploaded at the next frame()
  system_nebula_set_dials        ("system_nebula.upload")
  dust_set_density             stored; reseeded at the next dust draw
                                 ("dust.reseed")
  far_pump_atlas_uploads(n)    a budget the next frame() spends
                                 ("rock.atlas.pump")
  far_set_catalogue            the old decodes dropped at the next frame()
  set_viewscreen_static_source stored; loaded at the next static draw
  prewarm_scuff_normal_texture decoded on main, uploaded by a GPU queue job
  msaa_max_samples             cached by init()
  read_pixel                   wait_for_render, then render_call (main
                                 blocks, GIL released)
  set_swap_interval            a packet request the next draw applies
  cef_initialize               the composite pass is made at the first
                                 composite (DAUNTLESS_TEST_CEF=1 only: it
                                 starts CEF's helper processes)

Each is called on main (this thread); then frame() + wait_for_render(), and
the effect is checked through the binding Python already reads back, or the
apply's profiler scope in profiler_last_frame_raw("render") (a GPU-queue job
drained while the render thread waits for a packet lands in that frame).
"""
import os

import pytest

pytest.importorskip("_dauntless_host")
import _dauntless_host as h  # noqa: E402

from engine.paths import PROJECT_ROOT  # noqa: E402

# Its subject is the render thread: never the suite's inline default.
pytestmark = pytest.mark.render_threaded

_MAJORS = os.path.join(PROJECT_ROOT, "native", "assets", "rocks", "majors")


def _profile(**overrides):
    d = {
        "r": [0.0, 60000.0, 120000.0, 240000.0],
        "nebula": [0.0, 0.0, 1.0, 0.05],
        "k_sys": 2.0e-5,
        "star_radius": 2000.0,
        "cloud_rgb": (0.6, 0.35, 0.7),
        "star_rgb": (1.0, 1.0, 1.0),
    }
    d.update(overrides)
    return d


def _atlas(name):
    d = os.path.join(_MAJORS, name)
    return {"albedo": os.path.join(d, "impostor_base.png"),
            "normal": os.path.join(d, "impostor_normal.png"),
            "avg_albedo": (0.5, 0.5, 0.5)}


def _scopes_after_a_frame():
    h.frame()
    h.wait_for_render()
    return {s["name"] for s in h.profiler_last_frame_raw("render")["scopes"]}


@pytest.fixture
def threaded_host(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "0")
    h.init(64, 64, "test_gl_bindings_off_render_thread")
    h.set_camera(eye=(0.0, 0.0, 100.0), target=(0.0, 0.0, 0.0),
                 up=(0.0, 1.0, 0.0), fov_y_rad=1.0472, near=1.0,
                 far=200000.0)
    h.profiler_set_enabled(True)
    try:
        yield h
    finally:
        h.profiler_set_enabled(False)
        h.shutdown()


def test_system_nebula_profile_and_dials_upload_on_the_render_thread(threaded_host):
    h.set_system_nebula_profile(_profile())
    assert h.system_nebula_has_profile() is True, "answered on main at once"
    assert "system_nebula.upload" in _scopes_after_a_frame()
    h.system_nebula_set_dials({"g": 0.25})
    assert h.system_nebula_dials()["g"] == 0.25
    assert "system_nebula.upload" in _scopes_after_a_frame(), "g rebuilds the table"
    h.set_system_nebula_profile(None)
    assert h.system_nebula_has_profile() is False
    _scopes_after_a_frame()


def test_dust_density_reseeds_on_the_render_thread(threaded_host):
    _scopes_after_a_frame()   # the first draw makes (and seeds) the buffer
    h.dust_set_density(100)
    assert "dust.reseed" in _scopes_after_a_frame()


def test_far_catalogue_prefetch_and_pump_run_on_the_render_thread(threaded_host):
    h.far_set_catalogue([_atlas("carbonaceous_01"), _atlas("icy_01")], [])
    h.far_prefetch_atlases()
    assert h.far_pump_atlas_uploads(0) >= 1
    _scopes_after_a_frame()
    assert h.far_pump_atlas_uploads(0) == 2
    for _ in range(6000):
        if h.far_pump_atlas_uploads(1) == 0:
            break
        _scopes_after_a_frame()
    else:
        pytest.fail("the atlases never uploaded")
    h.far_set_catalogue([], [])   # drops on the render thread: never blocks main
    _scopes_after_a_frame()


def test_viewscreen_static_source_loads_on_the_render_thread(threaded_host):
    # The static draws over the bridge viewscreen's feed: the bridge view
    # with the screen on and the static on, so the stored source loads.
    noise = os.path.join(PROJECT_ROOT, "native", "assets", "textures",
                         "scuff_normal.tga")
    h.bridge_pass_set_enabled(True)
    h.set_viewscreen_enabled(True)
    h.set_viewscreen_static(True, 1.0)
    h.set_viewscreen_static_source([noise])
    assert "viewscreen_static.load" in _scopes_after_a_frame()


def test_scuff_prewarm_uploads_on_the_render_thread(threaded_host):
    h.prewarm_scuff_normal_texture()
    assert "scuff.upload" in _scopes_after_a_frame(), "the upload job ran"


def test_cached_and_blocking_bindings(threaded_host):
    assert h.msaa_max_samples() >= 4, "GL 3.3 guarantees 4; cached at init"
    h.set_swap_interval(0)
    assert h.swap_interval() == 0
    _scopes_after_a_frame()
    px = h.read_pixel(32, 32)
    assert len(px) == 4


@pytest.mark.skipif(os.environ.get("DAUNTLESS_TEST_CEF") != "1",
                    reason="starts CEF's helper processes: DAUNTLESS_TEST_CEF=1")
def test_cef_initialize_makes_the_composite_pass_at_the_first_composite(threaded_host):
    html = os.path.join(PROJECT_ROOT, "native", "assets", "ui-cef", "hello.html")
    assert h.cef_initialize(64, 64, html, 1.0) is True
    try:
        _scopes_after_a_frame()
    finally:
        h.cef_shutdown()
