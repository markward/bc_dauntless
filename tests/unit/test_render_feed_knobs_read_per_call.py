"""The render feeds read host_loop's knobs and light budgets at each call,
never cached (T20 slice 20-Xa P3; 20-I1b review Y M2 / X M-2): the beam
feed's four beam knobs, put into the context its build receives, and the
torpedo feed's four light caps, read AFTER the emitter lights are built
(render_feeds.cc, THE BEAM FEED / THE TORPEDO FEED; CC-5).

Each knob is patched to a distinct value between two calls, and the second
call's build must see the new value. The builds are interposed at the
drivers' TEST-ONLY hook points (tests/helpers/driver_hooks.py), so no
scene is needed: the feed's own reads are the subject.
"""
import pytest

from engine import host_loop
from engine.appc import native_combat as nc
from engine.appc import native_render_feed
from tests.helpers import driver_hooks

BEAM_KNOBS = (
    ("PHASER_BEAM_WIDTH_MUTATOR", "width_mutator"),
    ("PHASER_BEAM_BRIGHTNESS", "phaser_brightness"),
    ("TRACTOR_BEAM_BRIGHTNESS", "tractor_brightness"),
    ("TRACTOR_BEAM_END_WIDTH_SCALE", "tractor_end_width_scale"),
)

LIGHT_CAPS = ("_LIGHT_CAP", "_LIGHT_BUDGET_EXPLOSIONS",
              "_LIGHT_BUDGET_TORPEDOES", "_LIGHT_BUDGET_EMITTERS")


@pytest.fixture
def configured():
    nc.configure({})


def _beam_ctxs(monkeypatch):
    seen = []

    def build(ships, ctx):
        seen.append(dict(ctx))
        return (0, 0, {})
    driver_hooks.hook(monkeypatch, "beam.feed", build)
    return seen


@pytest.mark.parametrize("name,key", BEAM_KNOBS, ids=[k[0] for k in BEAM_KNOBS])
def test_each_beam_knob_is_read_at_each_call(configured, monkeypatch, name,
                                             key):
    seen = _beam_ctxs(monkeypatch)
    first = 0.25 + 0.125 * BEAM_KNOBS.index((name, key))
    monkeypatch.setattr(host_loop, name, first)
    assert nc.beam_feed([], {}) is True
    monkeypatch.setattr(host_loop, name, first + 3.5)
    assert nc.beam_feed([], {}) is True
    assert [c[key] for c in seen] == [first, first + 3.5]


def _light_caps(monkeypatch, during=None):
    caps = []
    driver_hooks.hook(monkeypatch, "torpedo.feed", lambda ctx: (0, 0, {}))
    driver_hooks.hook(monkeypatch, "torpedo.lights",
                      lambda emitters, c: caps.append(tuple(c)))
    if during is not None:
        real = native_render_feed.emitter_lights

        def emitter_lights(*a):
            during()
            return real(*a)
        monkeypatch.setattr(native_render_feed, "emitter_lights",
                            emitter_lights)
    return caps


@pytest.mark.parametrize("name", LIGHT_CAPS)
def test_each_light_cap_is_read_at_each_call(configured, monkeypatch, name):
    caps = _light_caps(monkeypatch)
    i = LIGHT_CAPS.index(name)
    monkeypatch.setattr(host_loop, name, 101 + i)
    assert nc.torpedo_feed({}, {}, None) is True
    monkeypatch.setattr(host_loop, name, 201 + i)
    assert nc.torpedo_feed({}, {}, None) is True
    assert [c[i] for c in caps] == [101 + i, 201 + i]


@pytest.mark.parametrize("name", LIGHT_CAPS)
def test_each_light_cap_is_read_after_the_emitter_lights(configured,
                                                         monkeypatch, name):
    """CC-5: the caps are read after emitter_lights returns, so a value it
    leaves (here: set inside it) is the one the budget sees."""
    i = LIGHT_CAPS.index(name)
    monkeypatch.setattr(host_loop, name, 7 + i)
    caps = _light_caps(
        monkeypatch, during=lambda: monkeypatch.setattr(host_loop, name, 77 + i))
    assert nc.torpedo_feed({}, {}, None) is True
    assert [c[i] for c in caps] == [77 + i]


class _ListItems(dict):
    """A mapping whose items() yields 2-lists, not tuples."""

    def items(self):
        return [[k, v] for k, v in dict.items(self)]


def test_a_skip_mapping_s_items_are_unpacked_as_python_does(configured,
                                                            monkeypatch):
    """The feed's tally takes a build's skips by `for why, n in
    got.items()`: a 2-list item is unpacked, never read as a tuple (T20
    slice 20-Xa; 20-I1b review X M-3)."""
    driver_hooks.hook(monkeypatch, "beam.feed",
                      lambda ships, ctx: (0, 0, _ListItems(view_row=2)))
    nc.reset_beam_feed_counts()
    assert nc.beam_feed([], {}) is True
    assert nc.beam_feed_counts()["skips"]["view_row"] == 2


class _ShapedItems(dict):
    """A mapping whose items() yields sequences of a given length."""

    def __init__(self, shape):
        super().__init__(view_row=1)
        self.shape = shape

    def items(self):
        return [self.shape]


@pytest.mark.parametrize("shape, why", [
    (["view_row"], "not enough values to unpack"),
    (["view_row", 1, 2], "too many values to unpack"),
], ids=["one_item", "three_items"])
def test_a_skip_item_of_the_wrong_length_is_python_s_unpack_error(
        configured, monkeypatch, shape, why):
    """`for why, n in got.items()` on an item that is no 2-sequence raises
    Python's unpack ValueError, nothing counted (20-Xa fix round 1; 20-Xa
    review Y m-1: the size check was unpinned)."""
    driver_hooks.hook(monkeypatch, "beam.feed",
                      lambda ships, ctx: (0, 0, _ShapedItems(list(shape))))
    nc.reset_beam_feed_counts()
    with pytest.raises(ValueError, match=why):
        nc.beam_feed([], {})
    assert not any(nc.beam_feed_counts()["skips"].values())
