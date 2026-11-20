"""The warp-in flash render feed (warp-in spec 6.3).

The native VFX feed (native_combat.vfx_feed; Stage 9+10 Task D2, which
deleted host_loop._build_warp_in_flash_render_data and _warp_in_flash_params)
turns the warp_in_flash records into the renderer's flashes: centre in
RENDER space (frames.to_render, so a flash in a set outside the viewed frame
is dropped), forward passed unshifted (a direction), radius/age/lifetime
carried as-is. vfx_feeds_debug reads the feed back in doubles.
"""
import pytest

import App
import _dauntless_host as _h
import engine.host_loop as host_loop
from engine.appc import native_combat, warp_in_dials, warp_in_flash
from engine.appc.sets import SetClass_Create
from engine.systems import frames


@pytest.fixture(autouse=True)
def _isolate():
    def _clear():
        App.g_kSetManager._sets.clear()
        App.g_kSetManager.ClearRenderedSet()
        warp_in_flash.reset()
        warp_in_dials.reset()
        frames.reset_render_origin()
    _clear()
    yield
    _clear()


def _set(name):
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def _flashes():
    return native_combat.vfx_feeds_debug()[1]


def test_feed_skips_flashes_outside_viewed_set():
    viewed = _set("Viewed")
    other = _set("Elsewhere")
    App.g_kSetManager.MakeRenderedSet("Viewed")
    warp_in_flash.spawn(viewed, (1.0, 2.0, 3.0), (0.0, 1.0, 0.0), 2.0, 1.5)
    warp_in_flash.spawn(other, (9.0, 9.0, 9.0), (0.0, 1.0, 0.0), 3.0, 1.5)

    out = _flashes()

    assert [d["radius"] for d in out] == [2.0]
    assert out[0]["world_center"] == (1.0, 2.0, 3.0)


def test_feed_is_empty_with_nothing_viewed():
    viewed = _set("Viewed")
    warp_in_flash.spawn(viewed, (1.0, 2.0, 3.0), (0.0, 1.0, 0.0), 2.0, 1.5)
    assert _flashes() == []


def test_feed_carries_age_and_lifetime():
    viewed = _set("Viewed")
    App.g_kSetManager.MakeRenderedSet("Viewed")
    warp_in_flash.spawn(viewed, (10.0, 20.0, 30.0), (1.0, 0.0, 0.0), 2.5, 1.5)
    warp_in_flash.advance(0.25)
    frames.set_render_origin((10.0, 0.0, 0.0))

    out = _flashes()

    assert out == [{
        "world_center": (0.0, 20.0, 30.0),   # render space: origin subtracted
        "forward": (1.0, 0.0, 0.0),          # a direction: never shifted
        "radius": 2.5,
        "age": pytest.approx(0.25),
        "lifetime": 1.5,
    }]


def test_params_are_the_warp_in_dials():
    warp_in_dials._dials["core_radii"] = 2.5
    warp_in_dials._dials["tint_g"] = 0.5
    warp_in_dials._push()
    p = native_combat.vfx_feeds_debug()[2]
    assert p == _h.warp_in_flash_params() == {
        "core_radii": 2.5,
        "streak_radii": warp_in_dials.DEFAULTS["streak_radii"],
        "ring_radii": warp_in_dials.DEFAULTS["ring_radii"],
        "intensity": warp_in_dials.DEFAULTS["intensity"],
        "streak_end": warp_in_dials.DEFAULTS["streak_end"],
        "ring_rise": warp_in_dials.DEFAULTS["ring_rise"],
        "tint": (warp_in_dials.DEFAULTS["tint_r"], 0.5,
                 warp_in_dials.DEFAULTS["tint_b"]),
    }


def test_a_dial_step_pushes_the_look():
    """The dials reach the native feed on change, not per frame."""
    warp_in_dials._step("intensity", +1)
    assert _h.warp_in_flash_params()["intensity"] == warp_in_dials.get(
        "intensity")
    warp_in_dials.reset()
    assert _h.warp_in_flash_params()["intensity"] == \
        warp_in_dials.DEFAULTS["intensity"]


def test_the_native_default_look_is_the_dials_defaults():
    """Before any push the native look equals DEFAULTS (vfx_tables.h
    WarpInParams; the renderer's WarpInFlashParams are the same numbers)."""
    from engine.appc import warp_in_dials as d
    native = _h.warp_in_flash_params()
    for k in ("core_radii", "streak_radii", "ring_radii", "intensity",
              "streak_end", "ring_rise"):
        assert native[k] == d.DEFAULTS[k]
    assert native["tint"] == (d.DEFAULTS["tint_r"], d.DEFAULTS["tint_g"],
                              d.DEFAULTS["tint_b"])


def test_combat_push_sends_flashes_and_params():
    viewed = _set("Viewed")
    App.g_kSetManager.MakeRenderedSet("Viewed")
    warp_in_flash.spawn(viewed, (1.0, 2.0, 3.0), (0.0, 1.0, 0.0), 2.0, 1.5)
    warp_in_dials._dials["intensity"] = 6.5
    warp_in_dials._push()

    host_loop._push_combat_render_data([])

    assert [f[2] for f in _h.warp_in_flashes_debug()] == [2.0]
    assert _h.warp_in_flashes_debug()[0][0] == (1.0, 2.0, 3.0)
    # The dial look reached the renderer's params with the flashes.
    assert _h.frame_state_debug()["warp_in_flash_intensity"] == 6.5
