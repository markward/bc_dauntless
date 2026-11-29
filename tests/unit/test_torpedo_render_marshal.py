"""The torpedo descriptors the native torpedo feed draws (native_combat.
torpedo_feed; there is no Python copy). Every descriptor carries both the
torpedo-quad fields and the disruptor-bolt fields (id, is_disruptor, forward,
shell_color, bolt_core_color, bolt_length, bolt_width), for both projectile
families. The audit-authentic colours read too hot on screen, so
TORPEDO_BRIGHTNESS dims the quad layers' RGB (alpha untouched); disruptor-bolt
colours are exempt. Textures resolve against the game root once, when the
model is made (a recorded departure: never per frame)."""
from pathlib import Path

import App
import pytest

import engine.host_loop as hl
from engine.appc.projectiles import Torpedo, register
from engine.appc import projectiles
from tests.helpers import native_render_feeds
from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)
from tests.helpers.viewed_set import place_in_viewed_set, release_viewed_set
# The colour rule, frozen (the record is C: T20 slice 20-I2a).
from tests.helpers import answer_stream as ans
from engine.host_loop import TORPEDO_BRIGHTNESS
from tests.helpers import obj_members  # noqa: E402

pytestmark = pytest.mark.usefixtures("native_combat_on")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen colour rule's recorded answers, one stream per test."""
    yield from ans.stream(request, "torpedo_visual", "visual")


def _color_tuple(c):
    """The frozen colour rule's (r, g, b, a) for `c`, recorded in
    tests/fixtures/torpedo_visual_vectors.json.gz (the rule was
    tests/helpers/oracle_torpedo_visual.py, deleted by hygiene slice 2.11).
    The colour `c` is the test's own; its answer is asked in order."""
    return ans.plain(ans.want("colour"))


def _color(r, g, b, a=1.0):
    c = App.TGColorA()
    c.SetRGBA(r, g, b, a)
    return c


@pytest.fixture(autouse=True)
def clear_torpedo_registry():
    projectiles._active.clear()
    yield
    projectiles._active.clear()
    release_viewed_set()
    native_render_feeds.clear()


def _make_photon():
    t = Torpedo()
    core_color = _color(1.0, 0.99, 0.39)
    glow_color = _color(1.0, 0.25, 0.0)
    t.CreateTorpedoModel(
        "data/Textures/Tactical/TorpedoCore.tga",   core_color, 0.2, 1.2,
        "data/Textures/Tactical/TorpedoGlow.tga",   glow_color, 3.0, 0.3, 0.6,
        "data/Textures/Tactical/TorpedoFlares.tga", glow_color, 8, 0.7, 0.4,
    )
    obj_members.put(t, _velocity=App.TGPoint3(3.0, 4.0, 0.0))
    place_in_viewed_set(t)   # the render feed carries only the viewed frame
    register(t)
    return t, core_color, glow_color


def _make_disruptor():
    t = Torpedo()
    shell = _color(0.172549, 1.0, 0.172549)
    core = _color(0.639216, 1.0, 0.639216)
    t.CreateDisruptorModel(shell, core, 2.0, 0.2)
    # velocity left at __init__ default (0,0,0) to exercise the fallback.
    place_in_viewed_set(t)   # the render feed carries only the viewed frame
    register(t)
    return t, shell, core


def _torpedoes():
    return native_render_feeds.torpedoes()[0]


def test_torpedo_brightness_dims_the_quad_layers():
    assert TORPEDO_BRIGHTNESS == 0.25


def test_photon_entry_fields(monkeypatch):
    # A fixture root the test chooses -- NOT the same paths.game_root() the
    # production code itself calls. Comparing _resolve_game_texture()'s
    # output to paths.game_asset()/paths.game_root() would be true by
    # construction (the code under test calls exactly that), and could never
    # catch a real resolution regression.
    fixture_root = Path("/fixture/bc/game")
    monkeypatch.setattr(hl._paths, "game_root", lambda: fixture_root)

    t, core_color, glow_color = _make_photon()
    (entry,) = _torpedoes()

    assert entry["is_disruptor"] is False
    assert entry["id"] == t._id

    fx, fy, fz = entry["forward"]
    assert (fx, fy, fz) == pytest.approx((0.6, 0.8, 0.0))
    mag = (fx * fx + fy * fy + fz * fz) ** 0.5
    assert mag == pytest.approx(1.0)

    assert entry["core_texture"] == str(fixture_root / "data/Textures/Tactical/TorpedoCore.tga")
    assert entry["glow_texture"] == str(fixture_root / "data/Textures/Tactical/TorpedoGlow.tga")
    assert entry["flares_texture"] == str(fixture_root / "data/Textures/Tactical/TorpedoFlares.tga")

    # Quad-layer colors are scaled by TORPEDO_BRIGHTNESS — RGB dimmed, alpha
    # left alone (the glow layer's additive alpha is the renderer's business).
    def dimmed(c):
        r, g, b, a = _color_tuple(c)
        return (r * TORPEDO_BRIGHTNESS, g * TORPEDO_BRIGHTNESS,
                b * TORPEDO_BRIGHTNESS, a)

    assert entry["core_color"] == pytest.approx(dimmed(core_color))
    assert entry["glow_color"] == pytest.approx(dimmed(glow_color))
    assert entry["flares_color"] == pytest.approx(dimmed(glow_color))
    assert entry["core_color"][3] == pytest.approx(_color_tuple(core_color)[3])

    # Disruptor-only fields still present, at their neutral defaults.
    assert entry["shell_color"] == pytest.approx((1.0, 1.0, 1.0, 1.0))
    assert entry["bolt_core_color"] == pytest.approx((1.0, 1.0, 1.0, 1.0))
    assert entry["bolt_length"] == 0.0
    assert entry["bolt_width"] == 0.0


def test_disruptor_entry_fields():
    t, shell, core = _make_disruptor()
    (entry,) = _torpedoes()

    assert entry["is_disruptor"] is True
    assert entry["id"] == t._id
    assert entry["bolt_length"] == 2.0
    assert entry["bolt_width"] == pytest.approx(0.2)

    assert entry["shell_color"] == pytest.approx(_color_tuple(shell))
    assert entry["bolt_core_color"] == pytest.approx(_color_tuple(core))

    # Disruptors never touch the torpedo quad fields -> empty strings,
    # NOT prefixed with the game/ root (guard on falsy input).
    assert entry["core_texture"] == ""
    assert entry["glow_texture"] == ""
    assert entry["flares_texture"] == ""

    # Zero velocity -> fallback forward.
    assert entry["forward"] == pytest.approx((0.0, 0.0, 1.0))


def test_textures_resolve_when_the_model_is_made_never_per_frame(monkeypatch):
    # 1,440 torpedoes x 3 textures used to mean 4,320 path resolutions a
    # frame (mods overlay + case-insensitive stat each) for three answers.
    # The native table resolves a torpedo's textures once, at Create*Model.
    calls = []
    real = hl._paths.game_asset
    monkeypatch.setattr(hl._paths, "game_asset",
                        lambda rel: calls.append(rel) or real(rel))
    for _ in range(20):
        _make_photon()
    assert len(calls) == 20 * 3
    calls.clear()
    assert len(_torpedoes()) == 20
    assert len(_torpedoes()) == 20
    assert calls == []


def test_a_new_game_root_is_seen_by_the_next_model(monkeypatch):
    # Resolve at use: a root picked in the first-run screen (paths.configure)
    # reaches every torpedo made after it.
    monkeypatch.setattr(hl._paths, "game_root", lambda: Path("/first/game"))
    first, _c, _g = _make_photon()
    monkeypatch.setattr(hl._paths, "game_root", lambda: Path("/second/game"))
    second, _c, _g = _make_photon()
    by_id = {e["id"]: e["core_texture"] for e in _torpedoes()}
    assert by_id[first._id].startswith(str(Path("/first/game")))
    assert by_id[second._id].startswith(str(Path("/second/game")))
