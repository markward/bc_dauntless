"""Four alert states, and warp outranks all of them.

Warp wins because wing position is a FLIGHT configuration -- warp entry should
visibly re-configure the ship. NPCs never show 'yellow': BC never takes an NPC
off Red Alert (measured; stbc-oracle bible s13 N2), which is why NPC
articulation keys off 'has a target' rather than off alert level.

The rule is the NATIVE articulation step's (articulation_step.cc
state_for; the Python ``articulation.state_for`` was deleted with
``tick_ship`` in native App layer Stage 3e Task 11, its frozen copy is
tests/helpers/oracle_articulation.py): read here from the state a ship's
parts head for after one native step (``articulation_stage.native_state``).
"""
import pytest

import App
from engine.appc import articulation, part_pose
from engine.appc.subsystems import WarpEngineSubsystem
from tests.helpers.articulation_stage import (  # noqa: F401
    native_state, rig_store, rigged_ship, state_rig, step_articulation)
from tests.helpers import art_members

LEAF = "staterig"


@pytest.fixture
def ships(rig_store):
    """(player, npc), both on the state rig's leaf; the player is the
    current game's."""
    rig_store(LEAF, (state_rig(),))
    game = App.Game()
    App._set_current_game(game)
    player = rigged_ship(LEAF, "Player")
    npc = rigged_ship(LEAF, "NPC")
    game.SetPlayer(player)
    try:
        yield player, npc
    finally:
        App._set_current_game(None)


def _warp(ship):
    we = WarpEngineSubsystem("Warp Engines")
    we.SetWarpState(App.WarpEngineSubsystem.WES_WARPING)
    ship.SetWarpEngineSubsystem(we)


def test_warp_beats_red_alert(ships):
    """THE precedence rule. A ship running under fire is still in its travel
    shape."""
    player, _npc = ships
    player.SetAlertLevel(App.ShipClass.RED_ALERT)
    _warp(player)
    assert native_state(player) == "warp"


def test_player_states_follow_alert_level(ships):
    player, _npc = ships
    player.SetAlertLevel(App.ShipClass.RED_ALERT)
    assert native_state(player) == "red"
    player.SetAlertLevel(App.ShipClass.YELLOW_ALERT)
    assert native_state(player) == "yellow"
    player.SetAlertLevel(App.ShipClass.GREEN_ALERT)
    assert native_state(player) == "cruise"


def test_an_npc_uses_red_when_it_has_a_target(ships):
    """NPCs never leave Red Alert in BC, so alert level carries no signal for
    them. 'Has a target' is the measured proxy."""
    player, npc = ships
    npc.SetTarget(player)
    assert native_state(npc) == "red"
    npc.SetTarget(None)
    assert native_state(npc) == "cruise"


def test_an_npc_NEVER_shows_yellow(ships):
    """Pinned deliberately. Inventing NPC alert levels was rejected."""
    player, npc = ships
    npc.SetAlertLevel(App.ShipClass.YELLOW_ALERT)
    for target in (player, None):
        npc.SetTarget(target)
        assert native_state(npc) != "yellow"


# The easing tests that lived here (ease_angle / TRAVEL_SECONDS /
# rotation_for) moved with the pose runtime: see
# tests/unit/test_articulation_transitions.py for the transition timing and
# the interrupted-transition rule.


def _tip(ship, part, x):
    return part_pose.apply(articulation.pose_for_part(ship, part), x)


def test_mirrored_parts_stay_in_sync(rig_store):
    """The real BoP case: the wing pair is authored mirrored (+45 / -45 about
    the fore-aft axis, mirrored anchors) with one transition time, so both
    reach their target -- and every point in between -- on the same tick,
    as mirror images. Stepped natively (Stage 3e Task 11), the state forced
    to cruise by the dev override (released by rig_store)."""
    articulation.set_dev_override("cruise")
    port, starboard = articulation.rig_for("birdofprey")
    ship = rigged_ship("birdofprey")
    step_articulation(ship, 0.7)
    a = _tip(ship, port, (-1.0, 0.45, -0.7))
    b = _tip(ship, starboard, (1.0, 0.45, -0.7))
    assert a != pytest.approx((-1.0, 0.45, -0.7)), "mid-swing, not at rest"
    assert (a[0], a[1], a[2]) == pytest.approx((-b[0], b[1], b[2]), abs=1e-12)

    # And at completion:
    step_articulation(ship, port.transition_seconds)
    for part, x in ((port, (-1.0, 0.45, -0.7)), (starboard, (1.0, 0.45, -0.7))):
        assert _tip(ship, part, x) == pytest.approx(
            part_pose.apply(part.pose_for("cruise"), x), abs=1e-12)
    assert not art_members.transitions(ship)
