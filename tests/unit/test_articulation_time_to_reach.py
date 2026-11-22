"""`articulation.time_to_reach(ship, state)`: how long until every part has
settled at its pose for `state`. The warp sequence holds its burst on this so
a ship never jumps while its wings are still swinging into the warp pose."""
import pytest

from engine.appc import articulation, articulated_part as ap
from tests.helpers.articulation_stage import (  # noqa: F401
    rig_store, rigged_ship, step_articulation)
from tests.helpers import art_members


def _part(name="wing left", seconds=4.75):
    p = ap.ArticulatedPartProperty_Create(name)
    p.SetAnchor(0.0, 0.0, 0.0)
    p.SetTransitionSeconds(seconds)
    p.SetStatePose("warp", 0.0, 0.0, 0.0, 0.0, 90.0, 0.0)
    return p


def _Ship(state):
    """A registered ship on the test rig's leaf. "warp" is the ship's own
    state (its warp engine warping, the native state_for's first rule);
    "cruise" is an NPC's with no target."""
    ship = rigged_ship("rigtest")
    if state == "warp":
        ship.SetWarpEngineSubsystem(_warping_engine())
    else:
        assert state == "cruise", state
    return ship


def _warping_engine():
    import App
    from engine.appc.subsystems import WarpEngineSubsystem
    we = WarpEngineSubsystem("Warp Engines")
    we.SetWarpState(App.WarpEngineSubsystem.WES_WARPING)
    return we


@pytest.fixture
def rig(rig_store):
    parts = (_part("wing left", 4.75), _part("wing right", 3.0))
    rig_store("rigtest", parts)
    articulation.set_dev_override(None)
    yield parts


def test_from_rest_it_is_the_slowest_parts_full_transition(rig):
    assert articulation.time_to_reach(_Ship("cruise"), "warp") == pytest.approx(4.75)


def test_an_in_flight_transition_counts_only_what_is_left(rig):
    ship = _Ship("warp")
    step_articulation(ship, 1.0)
    assert articulation.time_to_reach(ship, "warp") == pytest.approx(3.75, abs=1e-6)


def test_a_settled_ship_needs_no_time(rig):
    ship = _Ship("warp")
    step_articulation(ship, 10.0)
    assert articulation.time_to_reach(ship, "warp") == 0.0


def test_an_unrigged_ship_needs_no_time(rig):
    ship = _Ship("cruise")
    art_members.set_leaf(ship, "no_rig")
    assert articulation.time_to_reach(ship, "warp") == 0.0


def test_a_dev_override_pins_the_parts_so_nothing_is_awaited(rig):
    articulation.set_dev_override("cruise")
    assert articulation.time_to_reach(_Ship("cruise"), "warp") == 0.0
