"""Phase E — per-frame cloak refraction wiring (_push_cloak_refraction).

The GL refraction + chromatic-dispersion + glow-keyed translucent-hull pass
itself is validated by the native build (the Pipeline constructor compiles
cloak_refraction.{vert,frag}) and is verified visually in the live GUI. This
pins the Python side that feeds it: for each cloak-capable ship, hide the opaque
hull the moment cloaking begins (frac > 0) — the translucent cloak shell then
owns the hull for the whole transition so its opacity fades gradually — and push
a (instance_id, frac) shell entry for transitioning ships and the player's own
cloaked ship, while a fully-cloaked enemy is hidden and NOT pushed (invisible).

Since native App layer Stage 11+12 Task D2 the cloak item pushes its list to
the renderer natively and the flush pushes the hull natively: both are read
back here (`_h.cloak_last_push`, `_h.hide_last_flush`), the same values the
fake renderer used to receive.
"""
from tests.helpers import sub_members as _sm
import _dauntless_host as _h

import App  # noqa: F401  (loads the engine shim)

from engine import hull_visibility
from engine.host_loop import _push_cloak_refraction
from engine.appc.subsystems import CloakingSubsystem
from tests.helpers import fake_instances
from tests.helpers.subsystem_stage import ship_for, tick_subsystem


import pytest


@pytest.fixture(autouse=True)
def _fresh_hull_visibility():
    hull_visibility.clear()
    yield
    hull_visibility.clear()


class _FakeRenderer:
    """What the frame pushed for the hulls and the cloak pass (read back from
    the native pushes)."""

    def __init__(self):
        self.visible = {}
        self.cloak_ships = None


def _FakeShip(cloak=None):
    """A real ShipClass holding `cloak` (ship_for): the render feed decides
    a ship's cloak from its mirror row, and a row-less duck-typed fake is a
    refusal since native App layer Stage 3e Task 6 (nothing drawn)."""
    from engine.appc.ships import ShipClass
    return ship_for(cloak) if cloak is not None else ShipClass()


class _FakeSession:
    def __init__(self, mapping):
        # The session map's owner: the cloak item walks its render roster
        # (native App layer Stage 11+12 Task D1).
        self.ship_instances = fake_instances.make(mapping)


def _push(r, session, player):
    """The cloak push records its hide reason; the frame's one flush pushes
    the combined visibility (engine/hull_visibility.py)."""
    hull_visibility.begin_frame()
    serial = _h.cloak_last_push()[0]
    _push_cloak_refraction(r, session, player)
    got, ships = _h.cloak_last_push()
    if got != serial:
        r.cloak_ships = list(ships)
    hull_visibility.flush()
    r.visible.update((i, bool(v)) for i, v in _h.hide_last_flush())


def _decloaked():
    return CloakingSubsystem("Cloak")


def _cloaking_half():
    c = CloakingSubsystem("Cloak")
    c.StartCloaking()
    tick_subsystem(c, _sm.get(c, '_transition_duration') * 0.5)
    return c


def _fully_cloaked():
    c = CloakingSubsystem("Cloak")
    c.InstantCloak()
    return c


def test_decloaked_ship_visible_and_not_pushed():
    r = _FakeRenderer()
    ship = _FakeShip(_decloaked())
    session = _FakeSession({ship: 11})
    _push(r, session, player=None)
    assert r.visible[11] is True
    assert r.cloak_ships == []


def test_cloaking_ship_hidden_and_pushed_with_frac():
    r = _FakeRenderer()
    ship = _FakeShip(_cloaking_half())
    session = _FakeSession({ship: 7})
    _push(r, session, player=None)
    # Opaque hull leaves the render as soon as cloaking begins; the cloak shell
    # now draws the (fading) hull for the whole transition.
    assert r.visible[7] is False
    assert len(r.cloak_ships) == 1
    iid, frac = r.cloak_ships[0]
    assert iid == 7
    assert 0.4 < frac < 0.6                      # ~0.5 through the transition


def test_fully_cloaked_enemy_hidden_and_not_pushed():
    r = _FakeRenderer()
    enemy = _FakeShip(_fully_cloaked())
    session = _FakeSession({enemy: 5})
    _push(r, session, player=object())  # player is someone else
    assert r.visible[5] is False                 # hull hidden
    assert r.cloak_ships == []                    # truly invisible — no shell


def test_fully_cloaked_player_hidden_but_shimmer_pushed():
    r = _FakeRenderer()
    player = _FakeShip(_fully_cloaked())
    session = _FakeSession({player: 3})
    _push(r, session, player=player)
    assert r.visible[3] is False                 # hull hidden
    assert r.cloak_ships == [(3, 1.0)]            # faint shimmer for the pilot


def test_ship_without_cloak_is_untouched():
    r = _FakeRenderer()
    plain = _FakeShip(None)
    session = _FakeSession({plain: 9})
    _push(r, session, player=None)
    assert r.visible[9] is True                   # no cloak reason: shown
    assert hull_visibility.hidden_iids() == frozenset()
    assert r.cloak_ships == []


def test_none_session_is_safe():
    r = _FakeRenderer()
    serial = _h.cloak_last_push()[0]
    _push_cloak_refraction(r, None, player=None)  # must not raise
    assert _h.cloak_last_push()[0] == serial      # nothing pushed


def test_the_list_reaches_the_renderer_natively():
    """The cloak pass's own list (the renderer's state, read back) holds
    the pushed shells, at float precision."""
    iid = _h.create_instance(0)
    try:
        r = _FakeRenderer()
        player = _FakeShip(_fully_cloaked())
        session = _FakeSession({player: iid})
        _push(r, session, player=player)
        assert r.cloak_ships == [(iid, 1.0)]
        assert _h.cloak_ships_current() == [(iid, 1.0)]
        assert _h.instance_visible(iid) is False
        player.GetCloakingSubsystem().InstantDecloak()
        _push(r, session, player=player)
        assert r.cloak_ships == [] and _h.cloak_ships_current() == []
        assert _h.instance_visible(iid) is True
    finally:
        _h.destroy_instance(iid)
