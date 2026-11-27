"""The setter refusal counter and the children generation are C counters (C
runtime phase 2 Task 20 slice 20-G1, decisions G1-1 and G1-2; our design).

`native_combat.setter_refusals()` was a Python dict the C setters reached by
attribute at every refusal, and `native_combat._children_gen` a Python int
the subsystem record bumped by attribute. Both are C state now:

- `_dauntless_host.setter_refusals()` is a FRESH dict {member name: count}
  in first-refusal order; `native_combat.setter_refusals` is that binding;
  `setter_refusals_clear()` empties it, `native_combat.reset()` and the
  per-test reset (tests/helpers/in_flight.py IN_FLIGHT_RESETS) call it;
- `_dauntless_host.children_gen()` is the count of `_children` writes: the
  glow item's re-check key (native_render_feed.glow passes it).

Boots nothing."""
import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.subsystems import (PoweredSubsystem, ShipSubsystem,
                                    WarpEngineSubsystem)
from tests.helpers import in_flight
from tests.helpers import sub_members as _sm


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _refuse(name, bad, cls=PoweredSubsystem):
    sub = cls("Refuser")
    with pytest.raises(TypeError, match="%s cannot hold" % name):
        _sm.put(sub, **{name: bad})


def test_a_refusal_is_counted_under_its_member_name():
    assert _h.setter_refusals() == {}
    _refuse("POWER_MODE", "x")
    assert _h.setter_refusals() == {"POWER_MODE": 1}
    _refuse("POWER_MODE", 2.5)
    _refuse("_warp_state", 2.5, WarpEngineSubsystem)
    _refuse("POWER_MODE", None)
    got = _h.setter_refusals()
    assert got == {"POWER_MODE": 3, "_warp_state": 1}
    assert list(got) == ["POWER_MODE", "_warp_state"]
    assert all(type(k) is str and type(v) is int for k, v in got.items())


def test_the_read_is_a_fresh_dict():
    _refuse("POWER_MODE", "x")
    a = _h.setter_refusals()
    a["POWER_MODE"] = 99
    a["made up"] = 1
    assert _h.setter_refusals() == {"POWER_MODE": 1}
    assert _h.setter_refusals() is not _h.setter_refusals()


def test_native_combat_reads_the_c_counter():
    assert nc.setter_refusals is _h.setter_refusals
    assert not hasattr(nc, "_setter_refusals")
    _refuse("POWER_MODE", "x")
    assert nc.setter_refusals() == {"POWER_MODE": 1}


def test_the_clear_and_the_reset_empty_it():
    _refuse("POWER_MODE", "x")
    _h.setter_refusals_clear()
    assert _h.setter_refusals() == {}
    _refuse("POWER_MODE", "x")
    _refuse("POWER_MODE", "x")
    assert _h.setter_refusals() == {"POWER_MODE": 2}    # counts from zero
    nc.reset()
    assert _h.setter_refusals() == {}


def test_the_per_test_reset_clears_it():
    assert ("_dauntless_host", "setter_refusals_clear") in \
        in_flight.IN_FLIGHT_RESETS


def test_a_good_write_counts_nothing():
    sub = PoweredSubsystem("Good")
    _sm.put(sub, POWER_MODE=1)
    assert _h.setter_refusals() == {}


# ── the children generation ───────────────────────────────────────────────

def test_a_children_write_bumps_the_c_generation():
    top, a, b = (ShipSubsystem(n) for n in ("Top", "A", "B"))
    g = _h.children_gen()
    assert type(g) is int
    top.AddChildSubsystem(a)
    assert _h.children_gen() == g + 1
    _sm.put(top, _children=[a, b])
    assert _h.children_gen() == g + 2
    _sm.get(top, "_children")
    top.GetNumChildSubsystems()
    assert _h.children_gen() == g + 2           # a read bumps nothing


def test_the_generation_survives_a_reset():
    """A cache key: it only ever grows, so a controller checked before a
    reset can never read a generation it already saw."""
    top, a = ShipSubsystem("Top"), ShipSubsystem("A")
    top.AddChildSubsystem(a)
    g = _h.children_gen()
    nc.reset()
    nc.configure({})
    assert _h.children_gen() == g


def test_the_glow_item_is_handed_the_c_generation(monkeypatch):
    from engine.appc import native_render_feed as nrf
    top, a = ShipSubsystem("Top"), ShipSubsystem("A")
    top.AddChildSubsystem(a)
    seen = []

    class _Host:
        def __getattr__(self, name):
            return getattr(_h, name)

        def render_feed_glow_update(self, *args):
            seen.append(args[6])
            return []
    monkeypatch.setattr(nc, "_h", _Host())
    nrf.glow({1: object()}, None, 0.0, 0.0, 0.0)
    assert seen == [_h.children_gen()] and seen[0] >= 1
