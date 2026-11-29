"""The torpedo lights the native torpedo feed draws (native_combat.
torpedo_feed; there is no Python copy), read back as set_dynamic_lights
entries. Task 11 of the
authentic-projectile-visuals plan: BC's torpedoes carry a glow-colored
dynamic light that attaches to ships within radius (weapon-firing-mechanics
audit §5.5); disruptor bolts carry no light at all ("the bolt illuminates
nothing"). One point light per in-flight torpedo-style projectile; disruptor
bolts are skipped entirely."""
import App
import pytest

from engine.appc.projectiles import Torpedo, register
from engine.appc import projectiles
from engine.appc import explosion_lights
from tests.helpers import native_render_feeds
from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)
from tests.helpers.viewed_set import place_in_viewed_set, release_viewed_set
# The colour rule, frozen (the record is C: T20 slice 20-I2a).
from tests.helpers import answer_stream as ans
from engine.host_loop import (
    _TORPEDO_LIGHT_RADIUS_SCALE, _TORPEDO_LIGHT_INTENSITY,
)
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


def _torpedo_lights():
    """The lights the torpedo feed drew (no explosion or emitter lights
    exist here, so every light is a torpedo's)."""
    return native_render_feeds.torpedoes()[1]


def _color(r, g, b, a=1.0):
    c = App.TGColorA()
    c.SetRGBA(r, g, b, a)
    return c


@pytest.fixture(autouse=True)
def clear_torpedo_registry():
    projectiles._active.clear()
    explosion_lights.reset()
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
    t.SetTranslateXYZ(5.0, 6.0, 7.0)
    obj_members.put(t, _velocity=App.TGPoint3(3.0, 4.0, 0.0))
    place_in_viewed_set(t)   # the render feed carries only the viewed frame
    register(t)
    return t, core_color, glow_color


def _make_disruptor():
    t = Torpedo()
    shell = _color(0.172549, 1.0, 0.172549)
    core = _color(0.639216, 1.0, 0.639216)
    t.CreateDisruptorModel(shell, core, 2.0, 0.2)
    place_in_viewed_set(t)   # the render feed carries only the viewed frame
    register(t)
    return t, shell, core


def test_photon_torpedo_emits_exactly_one_light():
    t, core_color, glow_color = _make_photon()
    out = _torpedo_lights()
    assert len(out) == 1

    entry = out[0]
    assert entry["position"] == pytest.approx((5.0, 6.0, 7.0))
    assert entry["color"] == pytest.approx(_color_tuple(glow_color)[:3])
    # photon: glow_size_a=3.0, glow_size_b=0.3 -> max=3.0. Radius = the scale
    # (a live tuning knob — "Tune live in QuickBattle"; halved to 50 after
    # Mark's live pass) times glow_size. Pin against the named constant, NOT a
    # bare literal, so a re-tune of the scale doesn't orphan this test — same
    # treatment as the intensity assertion below.
    assert entry["radius"] == pytest.approx(
        _TORPEDO_LIGHT_RADIUS_SCALE * 3.0)
    # Intensity is a tuning knob (VFX calibrate-up-then-down convention), not
    # audit-pinned evidence, so pin it against the named constant rather than
    # a bare literal — plus a sanity floor so a future accidental 0.0 fails.
    assert entry["intensity"] == _TORPEDO_LIGHT_INTENSITY
    assert entry["intensity"] > 0
    # A point light: no second end.
    assert entry["position_b"] == entry["position"]


def test_disruptor_emits_no_light():
    _make_disruptor()
    out = _torpedo_lights()
    assert out == []


def test_mixed_registry_emits_one_light_for_the_photon_only():
    _make_photon()
    _make_disruptor()
    out = _torpedo_lights()
    assert len(out) == 1


def test_torpedo_with_no_create_call_is_skipped():
    t = Torpedo()
    t.SetTranslateXYZ(1.0, 1.0, 1.0)
    place_in_viewed_set(t)   # the render feed carries only the viewed frame
    register(t)
    out = _torpedo_lights()
    assert out == []


def test_empty_registry_emits_no_lights():
    out = _torpedo_lights()
    assert out == []


def test_torpedo_lights_are_world_space_and_carry_no_instance_id():
    """Torpedo lights are genuinely world-space; only ship emitters attach.
    A stray instance_id here would make the renderer re-transform a world
    position through some ship's matrix."""
    _make_photon()          # registers one photon (same setup as
                            # test_mixed_registry_emits_one_light_for_the_photon_only)
    out = _torpedo_lights()
    assert len(out) == 1
    assert (out[0]["instance_index"], out[0]["instance_generation"]) == (0, 0)
