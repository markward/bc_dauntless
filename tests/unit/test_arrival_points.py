"""A default warp into DryDock arrives beside the Dry Dock, not inside it.

DryDock's "Player Start" is one unit from the Dry Dock home station, so the
region gets its own arrival point 20 GU forward and 30 GU left of it, facing
the same way (Mark, live 2026-10-26). A placement a mission linked is kept.
"""
import pytest

import App
from engine.appc import dash, warp
from engine.systems import arrival_points as ap
from tests.helpers.fresh_world import _fresh_world


@pytest.fixture
def drydock():
    _fresh_world()
    import Systems.DryDock.DryDock as region
    region.Initialize()
    return App.g_kSetManager.GetSet("DryDock")


def _xyz(p):
    return (round(p.x, 4), round(p.y, 4), round(p.z, 4))


def test_drydock_gets_a_point_forward_and_left_of_player_start(drydock):
    start = drydock.GetObject("Player Start")
    point = drydock.GetObject(ap.NAME)
    assert point is not None
    # "Player Start" is the origin facing +Y with +Z up, so left is -X.
    assert _xyz(start.GetWorldLocation()) == (0.0, 0.0, 0.0)
    assert _xyz(point.GetWorldLocation()) == (-30.0, 20.0, 0.0)
    for i in range(3):
        assert _xyz(point.GetWorldRotation().GetCol(i)) == \
            _xyz(start.GetWorldRotation().GetCol(i))


def test_the_point_is_clear_of_the_dry_dock(drydock):
    dock = drydock.GetObject("DryDock Start").GetWorldLocation()
    point = drydock.GetObject(ap.NAME).GetWorldLocation()
    d = ((dock.x - point.x) ** 2 + (dock.y - point.y) ** 2
         + (dock.z - point.z) ** 2) ** 0.5
    assert d > 30.0


def test_a_region_with_no_entry_gets_no_point():
    _fresh_world()
    import Systems.Starbase12.Starbase12 as region
    region.Initialize()
    assert App.g_kSetManager.GetSet("Starbase12").GetObject(ap.NAME) is None


def test_running_the_region_again_keeps_one_point(drydock):
    first = drydock.GetObject(ap.NAME)
    ap.add_for_set(drydock, "DryDock")
    assert drydock.GetObject(ap.NAME) is first


def test_only_the_default_placement_is_swapped(drydock):
    assert ap.placement_in(drydock, "Player Start") == ap.NAME
    assert ap.placement_in(drydock, "DryDock2") == "DryDock2"
    assert ap.placement_in(None, "Player Start") == "Player Start"


def test_a_tunnel_warp_arrives_at_the_point(drydock):
    player = App.ShipClass_Create()
    player.SetName("player")
    warp._PlacePlayerAction(player, "DryDock", "Player Start").Play()
    assert drydock.GetObject("player") is player
    assert _xyz(player.GetWorldLocation()) == (-30.0, 20.0, 0.0)


def test_a_linked_placement_still_wins_in_a_tunnel_warp(drydock):
    player = App.ShipClass_Create()
    player.SetName("player")
    warp._PlacePlayerAction(player, "DryDock", "DryDock Start").Play()
    assert _xyz(player.GetWorldLocation()) == (1.0, 1.0, 1.0)


def test_a_dash_plans_to_the_point(drydock):
    """Checkpoint A sweep (AUD-2): a Set Course dash into DryDock's default
    placement is planned to the arrival point, not to "Player Start" one
    unit from the Dry Dock: the dash's waypoint is the point and its planned
    end is the point's system position."""
    from engine.systems import frames
    point = drydock.GetObject(ap.NAME)
    start = drydock.GetObject("Player Start")
    player = App.ShipClass_Create()
    player.SetName("player")
    drydock.AddObjectToSet(player, "player")
    player.SetTranslateXYZ(400.0, -300.0, 50.0)
    try:
        assert dash.start_set_course(player, drydock, "Player Start", {}) is True
        st = dash._state(player)
        assert st.placement == ap.NAME
        assert st.waypoint is point
        want = frames.system_position(point)[1:]
        assert st.end == pytest.approx(want, abs=1e-9)
        assert st.path.end == pytest.approx(want, abs=1e-9)
        assert st.end != pytest.approx(frames.system_position(start)[1:],
                                       abs=1.0)
    finally:
        dash.abandon(player)


class _NotASet:
    """Answers GetObject as a set would, but is no SetClass."""

    def __init__(self, inner):
        self._inner = inner

    def GetObject(self, name):
        return self._inner.GetObject(name)


@pytest.mark.parametrize("make", [lambda s: object(), _NotASet],
                         ids=["plain", "duck"])
def test_a_dash_to_a_non_set_is_a_type_error(drydock, make):
    """Checkpoint A sweep (M4, ruling CPA-1): the C dash reads the
    destination through SetClass's own lookup, so a destination that is no
    SetClass is refused as SetClass.GetObject refuses one, TypeError, before
    anything is read or stored."""
    player = App.ShipClass_Create()
    player.SetName("player")
    drydock.AddObjectToSet(player, "player")
    with pytest.raises(TypeError):
        dash.start_set_course(player, make(drydock), "Player Start", {})
    assert dash._state(player) is None
    assert not dash.is_dashing(player)
