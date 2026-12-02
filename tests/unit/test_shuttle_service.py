"""Tau Ceti shuttle service: roster, lanes, staggered start, docking out of
the world (a docked shuttle is in no set), and the Starbase 12 legs (undock,
depart, warp out; approach, enter the bay, dock) and the Dry Docks legs
(to a random dock, two circles, out to the lane, warp back)."""
from tests.helpers import sub_members as _sm
from tests.helpers import obj_ids  # noqa: E402
import math
from engine.appc import collision_state
import random

import pytest

import App
import _dauntless_host
import _dauntless_host as _h
from engine.appc import collisions, warp_state
from engine.core.loop import GameLoop
from engine.systems import owners, shuttle_service as ss
from tests.helpers import shuttle_steps
from tests.helpers.fresh_world import _fresh_world
from tests.helpers.death_throes import MAX_THROES_DURATION

DT = 1.0 / 60.0


def _build_world():
    _fresh_world()
    ss.reset()
    import Systems.Starbase12.Starbase12 as sb
    import Systems.DryDock.DryDock as dd
    sb.Initialize()
    dd.Initialize()


def _place_player(set_name):
    pSet = App.g_kSetManager.GetSet(set_name)
    player = App.ShipClass_Create()
    pSet.AddObjectToSet(player, "player")
    App.Game_GetCurrentGame().SetPlayer(player)
    # Where a free-roam player starts (~225 GU from the bay mouth), not the
    # origin, which is next to Starbase 12's bay.
    start = pSet.GetObject("Player Start")
    if start is not None:
        player.SetTranslate(start.GetWorldLocation())
        player.UpdateNodeOnly()
    return player


@pytest.fixture
def world(monkeypatch):
    # Object ids come off a process-wide counter, and the AI's update phase
    # is derived from them (aitree.cc phase_factor), so without a fixed
    # start the result depends on how many objects earlier tests made.
    from engine.core import ids as _ids
    monkeypatch.setattr(obj_ids.COUNTER, "next", 900_000_000)
    _build_world()
    # The dock choice is random: a fixed seed keeps every run the same. So
    # are the AI's own draws (update cadences, avoidance and warp-direction
    # searches), from the shim's unseeded system wrapper: seed it too, or
    # the run depends on what every earlier test drew.
    _dauntless_host.shuttle_set_rng(random.Random(1701))
    App.g_kSystemWrapper.SetRandomSeed(1701)
    player = _place_player("Starbase12")
    yield player
    ss.reset()


def _run(seconds):
    for _ in range(int(round(seconds / DT))):
        ss.tick(DT)


def _names():
    return ["SB12 Shuttle %d" % i for i in range(1, 11)]


def _sets_holding_shuttles():
    found = []
    for pSet in App.g_kSetManager._sets.values():
        for n in _names():
            if pSet.GetObject(n) is not None:
                found.append((pSet.GetName(), n))
    return found


def test_both_regions_get_a_lane_point(world):
    """2,000 GU out, facing away. The Dry Docks' along Dry Dock's forward;
    Starbase 12's straight out of the bay, from "Docking Exit End" along the
    exit axis, so the station is behind a departing shuttle (_lane_axis)."""
    for set_name, station in (("Starbase12", "Starbase 12"),
                              ("DryDock", "Dry Dock")):
        pSet = App.g_kSetManager.GetSet(set_name)
        lane = pSet.GetObject(ss.LANE_NAME)
        st = pSet.GetObject(station)
        assert lane is not None and st is not None
        if set_name == "Starbase12":
            b, fwd, _up = _h.shuttle_hardpoint_world(st, "Docking Exit End")
        else:
            b, fwd = st.GetWorldLocation(), st.GetWorldRotation().GetCol(1)
        a = lane.GetWorldLocation()
        d = math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2)
        assert d == pytest.approx(2000.0, abs=1e-3)
        lf = lane.GetWorldRotation().GetCol(1)
        assert (a.x - b.x) * fwd.x + (a.y - b.y) * fwd.y + (a.z - b.z) * fwd.z \
            == pytest.approx(2000.0, abs=1e-3)
        assert lf.x * fwd.x + lf.y * fwd.y + lf.z * fwd.z == pytest.approx(1.0, abs=1e-4)


def test_the_lane_axis_holds_its_anchor_across_python_calls(world, monkeypatch):
    """The C `_lane_axis` holds its `_ANCHORS` entry STRONGLY across the
    Python calls it makes (the hardpoint callout, home_stations) before
    `_anchor_pose` reads it again: a caller that replaces the entry mid-call
    (`ss._ANCHORS` is the C dict) must not free it under the C. The station
    lookup is SetClass's C GetObject (checkpoint A sweep A8c-4), so an
    instance patch of the set's GetObject is not called; the hardpoint
    callout (MissionLib's, by name at each call) is the Python call that
    replaces the entry."""
    import MissionLib
    finalized = []

    class _Anchor(str):
        def __del__(self):
            finalized.append(True)

    pSet = App.g_kSetManager.GetSet("Starbase12")
    pSet.DeleteObjectFromSet(ss.LANE_NAME)
    assert pSet.GetObject(ss.LANE_NAME) is None
    monkeypatch.setitem(ss._ANCHORS, "Starbase12", _Anchor("Starbase 12"))
    orig = MissionLib.GetPositionOrientationFromProperty
    seen = []

    def hardpoint(station, prop):
        if not seen:
            ss._ANCHORS["Starbase12"] = "Starbase 12"
            seen.append(bool(finalized))    # freed now = the C held none
        return orig(station, prop)

    monkeypatch.setattr(MissionLib, "GetPositionOrientationFromProperty", hardpoint)
    patched = []
    monkeypatch.setattr(pSet, "GetObject", lambda name: patched.append(name))
    ss.on_region_built(pSet, "Starbase12")
    assert seen == [False]
    assert patched == []                    # the C GetObject, not the patch
    assert type(pSet).GetObject(pSet, ss.LANE_NAME) is not None
    assert finalized == [True]


def test_starbase_12_is_behind_a_shuttle_leaving_for_its_lane(world):
    """From the bay's clearance point, every shuttle's own lane point lies
    away from the station's centre: BC's Intercept only detours round a ship
    ahead of it (Intercept.py:275)."""
    st = _h.shuttle_home_station()
    _h.shuttle_exit_point(st)
    pSet = App.g_kSetManager.GetSet("Starbase12")
    p = pSet.GetObject("SB12 Shuttle Exit").GetWorldLocation()
    c = st.GetWorldLocation()
    for s in ss.roster():
        q = pSet.GetObject(_h.shuttle_lane_name(s)).GetWorldLocation()
        assert ((c.x - p.x) * (q.x - p.x) + (c.y - p.y) * (q.y - p.y)
                + (c.z - p.z) * (q.z - p.z)) < 0.0, s.name


def _gap(p, q):
    return math.sqrt((p.x - q.x) ** 2 + (p.y - q.y) ** 2 + (p.z - q.z) ** 2)


def test_each_shuttle_has_its_own_lane_point_in_both_regions(world):
    """R6: a shuttle arrives at, departs from and holds at its own point
    round the region's lane point, at least 30 GU from every other one."""
    for set_name in ("Starbase12", "DryDock"):
        pSet = App.g_kSetManager.GetSet(set_name)
        centre = pSet.GetObject(ss.LANE_NAME).GetWorldLocation()
        start = pSet.GetObject("Player Start").GetWorldLocation()
        points = []
        for s in ss.roster():
            wp = pSet.GetObject(_h.shuttle_lane_name(s))
            assert wp is not None, (set_name, s.name)
            p = wp.GetWorldLocation()
            assert _gap(p, centre) < 100.0
            assert _gap(p, start) > 1000.0
            points.append(p)
        assert min(_gap(p, q) for i, p in enumerate(points)
                   for q in points[i + 1:]) >= 30.0


def test_ten_shuttles_start_docked_and_staggered(world):
    r = ss.roster()
    assert [s.name for s in r] == _names()
    assert [s.index for s in r] == list(range(1, 11))
    assert all(s.phase is ss.Phase.DOCKED for s in r)
    assert [s.timer for s in r] == [i * 60.0 for i in range(10)]


def test_docked_shuttles_are_in_no_set(world):
    assert _sets_holding_shuttles() == []


def test_the_first_launches_on_the_first_tick(world):
    ss.tick(DT)
    r = ss.roster()
    assert r[0].phase is ss.Phase.UNDOCKING
    assert all(s.phase is ss.Phase.DOCKED for s in r[1:])
    ship = App.g_kSetManager.GetSet("Starbase12").GetObject("SB12 Shuttle 1")
    assert ship is not None and ship is r[0].ship
    owner, key = owners.owner_of(ship)
    assert (owner.name, key) == ("tau_ceti_shuttles", 1)


def test_the_shuttle_starts_at_the_exit_start_point(world):
    ss.tick(DT)
    sb = App.g_kSetManager.GetSet("Starbase12").GetObject("Starbase 12")
    import MissionLib
    pos, fwd, _up = MissionLib.GetPositionOrientationFromProperty(
        sb, "Docking Exit Start")
    pos.MultMatrixLeft(sb.GetWorldRotation())
    pos.Add(sb.GetWorldLocation())
    fwd.MultMatrixLeft(sb.GetWorldRotation())
    ship = ss.roster()[0].ship
    loc, f = ship.GetWorldLocation(), ship.GetWorldRotation().GetCol(1)
    assert (loc.x, loc.y, loc.z) == pytest.approx((pos.x, pos.y, pos.z), abs=1e-3)
    assert (f.x, f.y, f.z) == pytest.approx((fwd.x, fwd.y, fwd.z), abs=1e-3)


def test_one_launch_a_minute(world):
    # The real loop: a launch waits for the shuttle before it to be out of
    # the bay (~55 s of undocking), so the ships have to move.
    _sim(125.0)
    launched = [s.ship is not None for s in ss.roster()]
    assert launched == [True] * 3 + [False] * 7


def test_paused_outside_tau_ceti(world):
    _sim(65.0)
    assert ss.roster()[1].ship is not None
    other = App.SetClass_Create()
    App.g_kSetManager.AddSet(other, "Vesuvi6")
    world.GetContainingSet().RemoveObjectFromSet("player")
    other.AddObjectToSet(world, "player")
    ss.tick(DT)
    assert all(s.phase is ss.Phase.DOCKED for s in ss.roster())
    assert _sets_holding_shuttles() == []
    frozen = [s.timer for s in ss.roster()]
    _run(30.0)
    assert [s.timer for s in ss.roster()] == frozen
    assert _sets_holding_shuttles() == []
    other.RemoveObjectFromSet("player")
    App.g_kSetManager.GetSet("Starbase12").AddObjectToSet(world, "player")
    ss.tick(DT)
    r = ss.roster()
    assert r[0].phase is ss.Phase.UNDOCKING
    assert all(s.phase is ss.Phase.DOCKED for s in r[1:])
    assert r[1].timer == pytest.approx(60.0 - DT, abs=1e-6)


def test_region_built_twice_keeps_one_roster(world):
    import Systems.Starbase12.Starbase12 as sb
    sb.Initialize()
    assert len(ss.roster()) == 10
    assert App.g_kSetManager.GetSet("Starbase12").GetObject(ss.LANE_NAME) is not None


def test_a_replaced_set_docks_the_shuttles_that_were_in_it(world):
    ss.tick(DT)
    assert ss.roster()[0].phase is ss.Phase.UNDOCKING
    import Systems.Starbase12.Starbase12 as sb
    sb.Initialize()
    assert ss.roster()[0].phase is ss.Phase.DOCKED


def test_reset_forgets_everything(world):
    ss.tick(DT)
    ss.reset()
    assert ss.roster() == []


def test_in_no_mission_group(world):
    ss.tick(DT)
    import MissionLib
    m = MissionLib.GetMission()
    for g in (m.GetFriendlyGroup(), m.GetEnemyGroup(), m.GetNeutralGroup()):
        assert not g.IsNameInGroup("SB12 Shuttle 1")


def test_a_launched_shuttle_is_given_the_undock_leg(world):
    ss.tick(DT)
    s = ss.roster()[0]
    assert s.phase is ss.Phase.UNDOCKING
    assert s.ship.GetAI() is not None
    sb = _home().GetObject("Starbase 12")
    assert sb.GetObjID() in collision_state.disabled_ids(s.ship)


# Two shuttles in one set never come closer than this (a shuttle's hull
# radius is 0.12 GU, ships/Hardpoints/shuttle.py).
MIN_SEPARATION_GU = 2.0


def test_no_two_shuttles_ever_share_a_pose(world):
    """Over 2,400 s -- past the first cycle, where the one-a-minute stagger
    has drifted, several shuttles are at the Dry Docks together and more of
    them want the bay than it holds -- no two shuttles in one set are ever
    within MIN_SEPARATION_GU of each other, and at most one is ever on a bay
    leg (ENTERING or UNDOCKING)."""
    seen = {}
    closest = (1e9, None)
    shared = 0
    in_bay = 0
    by_phase = {s.index: s for s in ss.roster()}
    loop = GameLoop()
    for i in range(int(2400 / DT)):
        loop.tick()
        poses = []
        for pSet in App.g_kSetManager._sets.values():
            here = []
            for n in _names():
                o = pSet.GetObject(n)
                if o is not None:
                    here.append(o)
                    l = o.GetWorldLocation()
                    poses.append((round(l.x, 3), round(l.y, 3), round(l.z, 3)))
            for a in range(len(here)):
                for b in range(a + 1, len(here)):
                    d = _dist(here[a], here[b])
                    if d < closest[0]:
                        sa = by_phase[int(here[a].GetName().split()[-1])]
                        sb = by_phase[int(here[b].GetName().split()[-1])]
                        closest = (d, (i * DT, sa.name, sa.phase.name,
                                       sb.name, sb.phase.name))
        assert len(poses) == len(set(poses))
        seen[len(poses)] = True
        circling = [s.dock_name for s in ss.roster()
                    if s.phase is ss.Phase.CIRCLING]
        shared = max([shared] + [circling.count(n) for n in circling])
        bay = sum(s.phase in (ss.Phase.ENTERING, ss.Phase.UNDOCKING)
                  for s in ss.roster())
        in_bay = max(in_bay, bay)
    assert 1 in seen
    assert shared >= 2           # docks were shared: the case is exercised
    assert in_bay == 1
    assert closest[0] >= MIN_SEPARATION_GU, closest


def test_a_failing_launch_parks_the_shuttle_and_never_raises(world, monkeypatch, capsys):
    # The launch's bay pose is "Docking Exit Start" (no other caller asks
    # for that hardpoint): shuttle 1's first launch finds none, by a real
    # SDK fault (the C launch reads the pose C to C).
    import MissionLib
    real = MissionLib.GetPositionOrientationFromProperty
    failed = []

    def bad(obj, hardpoint):
        if hardpoint == "Docking Exit Start" and not failed:
            failed.append(hardpoint)
            return (None, None, None)
        return real(obj, hardpoint)     # its own points: mutated in place
    monkeypatch.setattr(MissionLib, "GetPositionOrientationFromProperty", bad)
    _sim(125.0)                 # the real loop: launches wait for the bay
    assert failed == ["Docking Exit Start"]
    out = capsys.readouterr().out
    assert out.count("[shuttles]") == 1
    assert "has no position/orientation property" in out
    r = ss.roster()
    assert r[0].ship is None and r[0].phase is ss.Phase.DOCKED
    assert r[0].timer == pytest.approx(ss.DOCK_S - (125.0 - 1 * DT), abs=1.0)
    assert r[1].ship is not None and r[2].ship is not None


def test_a_create_ship_that_returns_none_is_parked(world, monkeypatch, capsys):
    import loadspacehelper
    monkeypatch.setattr(loadspacehelper, "CreateShip",
                        lambda *a, **k: None)
    _run(70.0)
    assert capsys.readouterr().out.count("[shuttles]") == 2
    assert all(s.phase is ss.Phase.DOCKED for s in ss.roster())


def _move_player_to(world, set_name):
    world.GetContainingSet().RemoveObjectFromSet("player")
    App.g_kSetManager.GetSet(set_name).AddObjectToSet(world, "player")


def test_the_warp_transit_set_neither_pauses_nor_restarts(world):
    from engine.appc import warp
    _run(65.0)
    before = [(s.phase, s.timer, s.ship) for s in ss.roster()]
    transit = warp.WarpSequence_GetWarpSet()
    world.GetContainingSet().RemoveObjectFromSet("player")
    transit.AddObjectToSet(world, "player")
    ss.tick(DT)
    after = [(s.phase, s.ship) for s in ss.roster()]
    assert after == [(p, sh) for p, _t, sh in before]


def test_no_player_neither_pauses_nor_restarts(world):
    _run(65.0)
    before = [(s.phase, s.ship) for s in ss.roster()]
    timers = [s.timer for s in ss.roster()]
    App.Game_GetCurrentGame().SetPlayer(None)
    ss.tick(DT)
    assert [(s.phase, s.ship) for s in ss.roster()] == before
    assert [s.timer for s in ss.roster()] == timers


# ── The Starbase 12 legs ─────────────────────────────────────────────────────
# Time runs through the real GameLoop.tick (AI, warp states, the service,
# motion) plus collisions.tick_collisions, which the host runs per frame.

# Headless ships load with GetRadius() == 0, so nothing could ever collide.
# The collision test gives Starbase 12 its model-wide bound (~150 GU,
# tests/unit/test_hull_bounds.py) and the shuttle a small one; the bay points
# (68-108 GU from the centre) then sit inside the station's sphere.
SB_RADIUS = 150.0
SHUTTLE_RADIUS = 0.5


def _home():
    return App.g_kSetManager.GetSet("Starbase12")


def _starbase():
    return _home().GetObject("Starbase 12")


def _dist(a, b):
    a, b = a.GetWorldLocation(), b.GetWorldLocation()
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2)


def _sim(seconds, until=None, each=None):
    """Tick the real loop; returns the game seconds `until` took, or None."""
    loop = GameLoop()
    for i in range(int(round(seconds / DT))):
        loop.tick()
        hits = collisions.tick_collisions(DT)
        if each is not None:
            each(hits)
        if until is not None and until():
            return (i + 1) * DT
    return None


def _arrive_home(s):
    """Put shuttle `s` at its own Starbase 12 lane point the way a warp back
    from the Dry Docks leaves it: in Starbase12, at the lane, no AI,
    collisions on, phase APPROACHING."""
    if s.ship is None:
        ss._launch(s)
    ship = s.ship
    _h.shuttle_release_bay(s)
    ship.ClearAI()
    home = _home()
    held = ship.GetContainingSet()
    if held is not home:
        if held is not None:
            held.RemoveObjectFromSet(s.name)
        home.AddObjectToSet(ship, s.name)
    lane = home.GetObject(_h.shuttle_lane_name(s))
    rot = lane.GetWorldRotation()
    ship.SetTranslate(lane.GetWorldLocation())
    ship.AlignToVectors(rot.GetCol(1), rot.GetCol(2))
    ship.SetVelocity(App.TGPoint3(0.0, 0.0, 0.0))
    ship.UpdateNodeOnly()
    _h.shuttle_enter(s, ss.Phase.APPROACHING)


def test_a_shuttle_undocks_and_reaches_the_lane(world):
    s = ss.roster()[0]
    lane = _home().GetObject(_h.shuttle_lane_name(s))
    seen, closest = set(), [1e9]

    def watch(_hits):
        seen.add(s.phase)
        if s.ship is not None and s.ship.GetContainingSet() is _home():
            closest[0] = min(closest[0], _dist(s.ship, lane))
    took = _sim(120.0, until=lambda: s.phase is ss.Phase.WARPING_OUT,
                each=watch)
    assert took is not None, sorted(p.name for p in seen)
    assert {ss.Phase.UNDOCKING, ss.Phase.DEPARTING} <= seen
    assert closest[0] < 15.0           # its own lane point, not the centre


def test_the_bay_legs_never_collide_with_the_starbase(world, monkeypatch):
    sb = _starbase()
    sb.SetRadius(SB_RADIUS)
    # The shuttle is sized at the SDK factory (the C _step launches C to C);
    # UndockFromStarbase.CreateAI, which runs after it, reads no radius.
    import loadspacehelper
    real = getattr(loadspacehelper.CreateShip, "_dauntless_home_station_orig",
                   loadspacehelper.CreateShip)

    def sized(*a, **k):
        ship = real(*a, **k)
        if ship is not None:
            ship.SetRadius(SHUTTLE_RADIUS)
        return ship
    monkeypatch.setattr(loadspacehelper, "CreateShip", sized)
    s = ss.roster()[0]
    sb_hull = sb.GetHull().GetCondition()
    bad, mask = [], []

    def watch(hits):
        ship = s.ship
        if ship is None:
            return
        for a, b, *_rest in hits:
            if {a, b} == {ship, sb}:
                bad.append((s.phase.name, a.GetName(), b.GetName()))
        off = sb.GetObjID() in collision_state.disabled_ids(ship)
        mask.append((s.phase, off))
    # Leaving: launch -> undock -> depart, up to the warp.
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.WARPING_OUT,
                each=watch) is not None
    assert s.ship.GetRadius() == SHUTTLE_RADIUS    # else `bad` is vacuous
    shuttle_hull = s.ship.GetHull().GetCondition()
    # Entering: back at the lane, approach -> enter -> docked.
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED,
                each=watch) is not None
    assert bad == []
    assert sb.GetHull().GetCondition() == sb_hull
    assert s.ship.GetHull().GetCondition() == shuttle_hull
    # Off on the bay legs, on everywhere else.
    assert {off for p, off in mask if p in (ss.Phase.UNDOCKING,
                                             ss.Phase.ENTERING)} == {True}
    assert {off for p, off in mask if p in (ss.Phase.DEPARTING,
                                             ss.Phase.APPROACHING)} == {False}
    assert sb.GetObjID() not in collision_state.disabled_ids(s.ship)


def test_a_shuttle_warps_to_the_dry_docks_lane(world):
    s = ss.roster()[0]
    assert _sim(180.0, until=lambda: s.phase is ss.Phase.TO_DOCK) is not None
    far = App.g_kSetManager.GetSet("DryDock")
    assert s.ship.GetContainingSet() is far
    assert not warp_state.is_ship_warping(s.ship)
    assert _dist(s.ship, far.GetObject(_h.shuttle_lane_name(s))) < 15.0


def test_an_arriving_shuttle_enters_the_bay_and_docks(world):
    s = ss.roster()[0]
    _arrive_home(s)
    seen = set()
    took = _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED,
                each=lambda _h: seen.add(s.phase))
    assert took is not None, sorted(p.name for p in seen)
    assert ss.Phase.ENTERING in seen
    assert s.ship.GetContainingSet() is None
    assert all(n != s.name for _set, n in _sets_holding_shuttles())
    assert s.timer == ss.DOCK_S



def test_an_undock_with_no_docking_exit_raises_before_its_leg(
        world, monkeypatch):
    """UndockFromStarbase.CreateAI returning None (no docking exit): the
    launch raises after placing the ship, the undock leg never given."""
    import AI.Compound.UndockFromStarbase as undock
    monkeypatch.setattr(undock, "CreateAI", lambda ship, station: None)
    s = ss.roster()[0]
    with pytest.raises(RuntimeError, match="Starbase 12 has no docking exit"):
        ss._launch(s)
    assert s.ship is not None and s.ship.GetContainingSet() is _home()
    assert s.phase is ss.Phase.UNDOCKING
    assert s.leg is None and s.ai is None and s.bay_station is None


def test_an_approach_with_no_starbase_waits_at_the_lane(world):
    """APPROACHING entered with Starbase 12 dead: the shuttle WAITs (its
    leg the avoided intercept to its own lane point)."""
    s = ss.roster()[0]
    ss._launch(s)
    _h.shuttle_release_bay(s)
    _starbase().SetDead(1)
    _h.shuttle_enter(s, ss.Phase.APPROACHING)
    assert s.phase is ss.Phase.WAITING and s.leg is ss.Phase.WAITING
    assert s.ai is s.ship.GetAI() and s.ai.GetName() == "SB12ShuttleAvoid"
    assert s.bay_station is None and not s.held


def test_an_entry_finished_short_of_the_bay_approaches_again(world):
    """ENTERING whose leg finished more than _DOCKED_GU short of "Docking
    Entry End" (still on the bay path): it approaches again, collisions
    with the station still off."""
    s = ss.roster()[0]
    for o in ss.roster()[1:]:
        o.timer = 1e9
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.ENTERING) is not None
    entry = _home().GetObject(ss._ENTRY)
    end = _home().GetObject(ss._ENTRY_END)
    assert ss._distance(s.ship, entry) <= ss._PUSHED_GU
    assert ss._distance(s.ship, end) > ss._DOCKED_GU
    ss.tick(DT)
    assert s.phase is ss.Phase.ENTERING         # its leg still runs
    s.ship.ClearAI()                            # the leg finished
    ss.tick(DT)
    assert s.phase is ss.Phase.APPROACHING and s.leg is ss.Phase.APPROACHING
    assert s.bay_station is _starbase()
    assert s.ai.GetName() == "SB12ShuttleAvoid"


def test_an_entry_finished_at_no_distance_from_the_bay_approaches_again(world):
    """The dock test is `_distance(s.ship, end) <= _DOCKED_GU`, as the
    deleted Python's: a distance that is no number (NaN) docks nothing and
    approaches again, as the Python did."""
    s = ss.roster()[0]
    for o in ss.roster()[1:]:
        o.timer = 1e9
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.ENTERING) is not None
    entry = _home().GetObject(ss._ENTRY)
    end = _home().GetObject(ss._ENTRY_END)
    assert ss._distance(s.ship, entry) <= ss._PUSHED_GU
    nan = float("nan")
    end.SetTranslateXYZ(nan, nan, nan)
    end.UpdateNodeOnly()
    assert math.isnan(ss._distance(s.ship, end))
    s.ship.ClearAI()                            # the leg finished
    ss.tick(DT)
    assert s.phase is ss.Phase.APPROACHING and s.leg is ss.Phase.APPROACHING

def test_starbase_destroyed_shuttles_wait(world, capsys):
    s = ss.roster()[0]
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.ENTERING) is not None
    _sim(5.0)
    _starbase().SetDead(1)
    _sim(120.0)
    lane = _home().GetObject(_h.shuttle_lane_name(s))
    assert s.phase is ss.Phase.WAITING
    assert s.ship.GetContainingSet() is _home()
    assert _dist(s.ship, lane) < 20.0
    assert ss.roster()[1].timer <= 0.0     # due, but nowhere to launch from
    assert all(o.phase is ss.Phase.DOCKED for o in ss.roster()[1:])
    assert [n for _set, n in _sets_holding_shuttles()] == [s.name]
    # Gone outright (removed from the set) is the same: still waiting.
    _home().RemoveObjectFromSet("Starbase 12")
    _sim(10.0)
    assert s.phase is ss.Phase.WAITING
    assert "[shuttles]" not in capsys.readouterr().out


def test_player_docking_pushes_a_shuttle_and_it_recovers(world, capsys):
    s = ss.roster()[0]
    _arrive_home(s)

    def near_the_bay():
        wp = _home().GetObject("Docking Entry")
        return (s.phase is ss.Phase.ENTERING and wp is not None
                and _dist(s.ship, wp) < 60.0)
    assert _sim(300.0, until=near_the_bay) is not None
    # BC's player docking (DockWithStarbase.SetupDockPositions) clears
    # everything within 300 GU of "Docking Entry" -- run the real thing.
    import AI.Compound.DockWithStarbase as dock
    dock.SetupDockPositions(world, "Starbase 12")
    assert _dist(s.ship, _home().GetObject("Docking Entry")) >= 299.0
    # The player now sits at the bay mouth: the bay is the player's, so the
    # pushed shuttle goes back out to its clearance point and holds there.
    assert _h.shuttle_player_owns_bay()
    seen = []
    _sim(90.0, each=lambda _h: seen.append(s.phase))
    assert ss.Phase.APPROACHING in seen
    assert ss.Phase.ENTERING not in seen
    _assert_holding(s)
    # The player leaves: the shuttle enters and docks.
    _to_player_start(world)
    seen.clear()
    took = _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED,
                each=lambda _h: seen.append(s.phase))
    assert took is not None, sorted({p.name for p in seen})
    assert ss.Phase.ENTERING in seen
    assert "[shuttles]" not in capsys.readouterr().out


def test_a_persistent_tick_failure_prints_once(world, monkeypatch, capsys):
    # A real fault: the frame's first Game call each tick (the excluded-
    # mission check), read by name at the call. The world has started the
    # service already, so it is the tick that trips.
    def boom():
        raise RuntimeError("no presence")
    monkeypatch.setattr(App, "Game_GetCurrentGame", boom)
    _run(1.0)
    assert capsys.readouterr().out.count("[shuttles] tick failed") == 1


def test_varying_tick_failures_are_bounded(world, monkeypatch, capsys):
    n = [0]

    def boom():
        n[0] += 1
        raise RuntimeError("failure %d" % n[0])
    monkeypatch.setattr(App, "Game_GetCurrentGame", boom)
    _run(10.0)
    printed = capsys.readouterr().out.count("[shuttles] tick failed")
    assert n[0] == 600
    assert 1 <= printed <= ss._TICK_ERRORS_MAX
    assert len(_h.shuttle_tick_errors()) <= ss._TICK_ERRORS_MAX


# ── The bay is the player's while the player docks, is docked or undocks ────

def _to_player_start(player):
    player.SetTranslate(_home().GetObject("Player Start").GetWorldLocation())
    player.UpdateNodeOnly()


def _assert_holding(s):
    """At its own point round the outside clearance point, stopped,
    collisions with the station back on."""
    assert s.phase is ss.Phase.APPROACHING
    approach = _home().GetObject(_h.shuttle_approach_name(s))
    assert _dist(s.ship, approach) <= 15.0
    assert s.ship.GetVelocityTG().Length() < 0.5
    assert _starbase().GetObjID() not in \
        collision_state.disabled_ids(s.ship)


@pytest.fixture
def bay_flag(monkeypatch):
    # The step "player_owns_bay" stands in for every call, the C tick's
    # included.
    flag = [False]
    shuttle_steps.intercept(monkeypatch, "player_owns_bay", lambda: flag[0])
    return flag


def test_the_bay_is_the_players_while_docking_docked_or_undocking(
        world, monkeypatch):
    assert not _h.shuttle_player_owns_bay()    # free roam at Player Start
    sb = _starbase()
    import AI.Compound.UndockFromStarbase as undock
    world.SetAI(undock.CreateAI(world, sb))
    assert _h.shuttle_player_owns_bay()
    import AI.Compound.DockWithStarbase as dock
    # Graff's docked scene needs the bridge set, which a headless world lacks;
    # the rest of the tree is BC's own.
    monkeypatch.setattr(dock, "CreatePlayerDockAction", lambda *_a:
                        App.TGScriptAction_Create("MissionLib", "FadeIn"))
    world.SetAI(dock.CreateAI(world, sb))
    assert _h.shuttle_player_owns_bay()
    intercept = App.PlainAI_Create(world, "Elsewhere")
    intercept.SetScriptModule("Intercept")
    intercept.GetScriptInstance().SetTargetObjectName(ss.LANE_NAME)
    world.SetAI(intercept)
    assert not _h.shuttle_player_owns_bay()
    world.ClearAI()
    # At the bay mouth with no docking AI (just undocked and coasting out,
    # or parked there): still the player's.
    import MissionLib
    pos = MissionLib.GetPositionOrientationFromProperty(
        sb, "Docking Entry Start")[0]
    pos.MultMatrixLeft(sb.GetWorldRotation())
    pos.Add(sb.GetWorldLocation())
    world.SetTranslate(pos)
    world.UpdateNodeOnly()
    assert _h.shuttle_player_owns_bay()
    _to_player_start(world)
    assert not _h.shuttle_player_owns_bay()


def test_a_due_shuttle_waits_docked_while_the_player_owns_the_bay(
        world, bay_flag):
    bay_flag[0] = True
    _run(5.0)
    s = ss.roster()[0]
    assert s.phase is ss.Phase.DOCKED and s.ship is None
    assert s.timer <= 0.0
    bay_flag[0] = False
    ss.tick(DT)
    assert s.phase is ss.Phase.UNDOCKING
    assert s.ship.GetContainingSet() is _home()


def test_an_approaching_shuttle_holds_until_the_bay_is_free(world, bay_flag):
    bay_flag[0] = True
    s = ss.roster()[0]
    _arrive_home(s)
    seen = set()
    _sim(120.0, each=lambda _h: seen.add(s.phase))
    assert ss.Phase.ENTERING not in seen
    _assert_holding(s)
    bay_flag[0] = False
    took = _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED,
                each=lambda _h: seen.add(s.phase))
    assert took is not None
    assert ss.Phase.ENTERING in seen


def test_an_entering_shuttle_backs_out_when_the_player_takes_the_bay(
        world, bay_flag):
    s = ss.roster()[0]
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.ENTERING) is not None
    _sim(5.0)
    bay_flag[0] = True
    _sim(150.0)
    _assert_holding(s)
    bay_flag[0] = False
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED) is not None


def test_each_shuttle_holds_at_its_own_point_outside_the_bay(world):
    """R6: the hold points round the bay's outside clearance point are one
    per shuttle, at least 30 GU apart, all well clear of Starbase 12."""
    _h.shuttle_entry_points(_starbase())
    centre = _home().GetObject("SB12 Shuttle Approach").GetWorldLocation()
    sb = _starbase().GetWorldLocation()
    points = [_home().GetObject(_h.shuttle_approach_name(s)).GetWorldLocation()
              for s in ss.roster()]
    assert min(_gap(p, q) for i, p in enumerate(points)
               for q in points[i + 1:]) >= 30.0
    assert all(_gap(p, centre) < 100.0 for p in points)
    assert all(_gap(p, sb) > SB_RADIUS + 50.0 for p in points)


def test_one_shuttle_in_the_bay_at_a_time(world):
    """R6: a shuttle due to launch stays docked while another is ENTERING; an
    arriving one holds at its own point while another is UNDOCKING."""
    a, b = ss.roster()[0], ss.roster()[1]
    for o in ss.roster()[2:]:
        o.timer = 1e9
    b.timer = 1e9
    _arrive_home(a)
    assert _sim(300.0, until=lambda: a.phase is ss.Phase.ENTERING) is not None
    b.timer = 0.0                       # due while `a` enters
    pairs = []
    assert _sim(300.0, until=lambda: b.phase is ss.Phase.UNDOCKING,
                each=lambda _h: pairs.append((a.phase, b.phase))) is not None
    # `b` stayed docked all the time `a` was entering, and launched only
    # once `a` had docked (on that very tick).
    assert ss.Phase.ENTERING in {pa for pa, _pb in pairs}
    assert all(pb is ss.Phase.DOCKED for pa, pb in pairs
               if pa is ss.Phase.ENTERING)
    assert a.phase is ss.Phase.DOCKED
    # `a` comes back while `b` undocks: it holds outside until `b` is out.
    a.timer = 1e9
    _arrive_home(a)
    both = []

    def watch(_h):
        both.append((a.phase, b.phase))
    assert _sim(300.0, until=lambda: b.phase is not ss.Phase.UNDOCKING,
                each=watch) is not None
    assert all(pa is not ss.Phase.ENTERING for pa, _pb in both)
    _assert_holding(a)
    assert _sim(300.0, until=lambda: a.phase is ss.Phase.DOCKED) is not None


def test_an_undocking_shuttle_departs_when_the_player_takes_the_bay(
        world, bay_flag):
    """It leaves the bay legs at once (the bay waypoints would take it
    through the docking player), collisions with the station still off
    until it is clear of it."""
    s = ss.roster()[0]
    ss.tick(DT)
    assert s.phase is ss.Phase.UNDOCKING
    bay_flag[0] = True
    _sim(DT)
    assert s.phase is ss.Phase.DEPARTING
    assert s.bay_station is _starbase()
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.WARPING_OUT) \
        is not None
    assert s.bay_station is None


def test_a_refused_warp_departs_again(world):
    s = ss.roster()[0]
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.WARPING_OUT) \
        is not None
    s.ship.ClearAI()                  # the Warp AI dropped, still at home
    _sim(DT)
    assert s.phase is ss.Phase.DEPARTING
    assert s.ship.GetAI() is not None
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.TO_DOCK) is not None


# ── The Dry Docks legs ───────────────────────────────────────────────────────

DOCKS = ("Dry Dock", "Dry Dock2", "Dry Dock3")
# Headless ships load with GetRadius() == 0. The collision checks give each
# dock its hardpoint hull radius (8 GU, ships/Hardpoints/drydock.py), the
# Station its own (11 GU, spacefacility.py) and the shuttle a small sphere.
DOCK_RADIUS = 8.0
STATION_RADIUS = 11.0
# CircleObject dips this far inside a band's near edge while it settles
# and goes this far outside the far edge at most. The dip depends on the
# AI's random draws (App.g_kSystemWrapper): under the vector motion law,
# with the service's settle speed (_SETTLE_CIRCLE_SPEED), up to 1.63 GU over
# 30 seeds (2026-11-06; 2.03 GU over 60 under the old scalar ramp,
# 2026-10-26), so the bound is that plus a margin.
# It must fit in the service's inset above the floor (_BAND_INSET_GU) and,
# with the outward slack, in the gap between bands (_BAND_GAP_GU):
# test_orbit_bands_come_from_the_dock_layout checks both.
BAND_SLACK_IN, BAND_SLACK_OUT = 2.25, 0.5


def _size_the_dry_docks():
    for name in DOCKS:
        _far().GetObject(name).SetRadius(DOCK_RADIUS)
    _far().GetObject("Station").SetRadius(STATION_RADIUS)


def _far():
    return App.g_kSetManager.GetSet("DryDock")


def _only_the_first():
    """Keep every shuttle but the first docked for the whole test."""
    for o in ss.roster()[1:]:
        o.timer = 1e9
    return ss.roster()[0]


def _arrive_far(s):
    """Put shuttle `s` at its own Dry Docks lane point the way the warp out
    leaves it: in DryDock, at the lane, no AI, collisions on, phase
    TO_DOCK."""
    if s.ship is None:
        ss._launch(s)
    ship = s.ship
    _h.shuttle_release_bay(s)
    ship.ClearAI()
    far = _far()
    held = ship.GetContainingSet()
    if held is not far:
        if held is not None:
            held.RemoveObjectFromSet(s.name)
        far.AddObjectToSet(ship, s.name)
    lane = far.GetObject(_h.shuttle_lane_name(s))
    rot = lane.GetWorldRotation()
    ship.SetTranslate(lane.GetWorldLocation())
    ship.AlignToVectors(rot.GetCol(1), rot.GetCol(2))
    ship.SetVelocity(App.TGPoint3(0.0, 0.0, 0.0))
    ship.UpdateNodeOnly()
    _h.shuttle_enter(s, ss.Phase.TO_DOCK)


def _swept(prev, ship, dock):
    """The angle (radians) the dock->ship direction turned since `prev`,
    measured independently of the service; returns (angle, new direction)."""
    a, b = ship.GetWorldLocation(), dock.GetWorldLocation()
    v = (a.x - b.x, a.y - b.y, a.z - b.z)
    if prev is None:
        return 0.0, v
    cross = (prev[1] * v[2] - prev[2] * v[1], prev[2] * v[0] - prev[0] * v[2],
             prev[0] * v[1] - prev[1] * v[0])
    dot = sum(x * y for x, y in zip(prev, v))
    return math.atan2(math.sqrt(sum(c * c for c in cross)), dot), v


def test_the_dock_is_chosen_at_random(world):
    s = _only_the_first()
    chosen = []
    for _ in range(30):
        _arrive_far(s)
        assert s.phase is ss.Phase.TO_DOCK
        chosen.append(s.dock_name)
    assert set(chosen) == set(DOCKS)
    _far().GetObject("Dry Dock2").SetDead(1)
    chosen.clear()
    for _ in range(30):
        _arrive_far(s)
        chosen.append(s.dock_name)
    assert set(chosen) == {"Dry Dock", "Dry Dock3"}
    # The service's own Random: the same seed, the same choices.
    _dauntless_host.shuttle_set_rng(random.Random(7))
    first = []
    for _ in range(10):
        _arrive_far(s)
        first.append(s.dock_name)
    _dauntless_host.shuttle_set_rng(random.Random(7))
    again = []
    for _ in range(10):
        _arrive_far(s)
        again.append(s.dock_name)
    assert first == again


def _loc(name):
    return _far().GetObject(name).GetWorldLocation()


def test_orbit_bands_come_from_the_dock_layout(world):
    """R7: each dock's bands are disjoint, ~8 GU wide, start outside
    max(2 x its hull radius, 20 GU) and end inside half the distance to the
    nearest other standing station minus 5 GU -- so bands round two docks
    never meet either."""
    others = DOCKS + ("Station",)
    outer = {}
    for name in DOCKS:
        bands = _h.shuttle_bands(name)
        assert bands, name
        floor = max(2.0 * _far().GetObject(name).GetHull().GetRadius(), 20.0)
        cap = min(_gap(_loc(name), _loc(o)) for o in others if o != name) \
            / 2.0 - 5.0
        assert bands[0][0] - BAND_SLACK_IN >= floor
        assert bands[-1][1] + BAND_SLACK_OUT <= cap + 0.5
        for near, far in bands:
            assert 6.0 <= far - near <= 9.0
        for (_n0, f0), (n1, _f1) in zip(bands, bands[1:]):
            assert f0 + BAND_SLACK_OUT < n1 - BAND_SLACK_IN   # never overlap
        outer[name] = bands[-1][1]
    for i, a in enumerate(DOCKS):
        for b in DOCKS[i + 1:]:
            assert outer[a] + outer[b] + 10.0 <= _gap(_loc(a), _loc(b))
    # The two docks 89 GU apart have room for two orbits each.
    assert (len(_h.shuttle_bands("Dry Dock"))
            == len(_h.shuttle_bands("Dry Dock3")) == 2)
    # A dock destroyed frees its neighbours' room.
    _far().GetObject("Dry Dock3").SetDead(1)
    assert len(_h.shuttle_bands("Dry Dock")) > 2


def _occupy(s, dock, slot):
    """`s` circling `dock` on orbit `slot` (set up by hand)."""
    _arrive_far(s)
    s.dock_name, s.orbit_slot = dock, slot
    s.bearing_accum, s.bearing_prev = 0.0, None
    s.leave_at = ss.CIRCLES * 2.0 * math.pi
    _h.shuttle_enter(s, ss.Phase.CIRCLING)


def test_a_full_house_holds_at_the_lane(world):
    """R7: a dock with no free orbit is not eligible; with none eligible the
    shuttle holds at its own Dry Docks lane point until one frees."""
    for o in ss.roster():
        o.timer = 1e9
    shuttles = iter(ss.roster())
    for name in DOCKS:
        for slot in range(len(_h.shuttle_bands(name))):
            _occupy(next(shuttles), name, slot)
    waiting = next(shuttles)
    _arrive_far(waiting)
    assert waiting.phase is ss.Phase.TO_DOCK and waiting.dock_name is None
    _sim(10.0)
    assert waiting.phase is ss.Phase.TO_DOCK and waiting.dock_name is None
    assert _dist(waiting.ship,
                 _far().GetObject(_h.shuttle_lane_name(waiting))) < 15.0
    assert waiting.ship.GetVelocityTG().Length() < 0.5
    # The outermost orbit on Dry Dock2 frees: it goes there.
    leaver = next(o for o in ss.roster() if o.dock_name == "Dry Dock2"
                  and o.orbit_slot == len(_h.shuttle_bands("Dry Dock2")) - 1)
    _h.shuttle_dock(leaver)
    _sim(DT)
    assert waiting.dock_name == "Dry Dock2"
    assert waiting.orbit_slot == len(_h.shuttle_bands("Dry Dock2")) - 1


def test_orbits_fill_outward_and_empty_inward(world):
    """No shuttle ever crosses another's orbit: a newcomer takes the orbit
    outside every occupied one (one flying in at a time per dock), and a
    shuttle only leaves when no shuttle at its dock is outside it -- until
    then it circles on, a whole turn at a time."""
    for o in ss.roster():
        o.timer = 1e9
    a, b, c = ss.roster()[:3]
    _occupy(a, "Dry Dock", 1)
    _arrive_far(b)
    # Dry Dock's outer orbit is taken: not eligible, even with orbit 0 free.
    assert b.dock_name in ("Dry Dock2", "Dry Dock3")
    # One flying in per dock: `c` goes to the remaining dock.
    _arrive_far(c)
    assert {b.dock_name, c.dock_name} == {"Dry Dock2", "Dry Dock3"}
    # `a` inside `b`: `a` may not leave until `b` has gone.
    _h.shuttle_dock(c)
    _occupy(b, "Dry Dock", 1)
    _occupy(a, "Dry Dock", 0)
    a.bearing_accum = a.leave_at
    a.bearing_prev = _h.shuttle_radial(a.ship, _far().GetObject("Dry Dock"))
    _sim(DT)
    assert a.phase is ss.Phase.CIRCLING
    assert a.leave_at == pytest.approx((ss.CIRCLES + 1) * 2.0 * math.pi)
    _h.shuttle_dock(b)
    a.bearing_accum = a.leave_at
    _sim(DT)
    assert a.phase is ss.Phase.LEAVING_DOCKS


def test_neighbouring_docks_keep_their_shuttles_apart(world):
    """R7: four shuttles circling Dry Dock and Dry Dock3 (89 GU apart) at
    once, two orbits each, never come within 2 x the shuttle radius + 5 GU
    of a shuttle at the other dock, never within MIN_SEPARATION_GU of any
    shuttle, never touch a station, and stay in their own bands."""
    _size_the_dry_docks()
    _far().GetObject("Dry Dock2").SetDead(1)
    for o in ss.roster():
        o.timer = 1e9
    four = ss.roster()[:4]
    state = {"cross": 1e9, "any": 1e9, "hits": [], "out_of_band": []}

    def watch(hits):
        for x, y, *_rest in hits:
            if x.GetName() in _names() or y.GetName() in _names():
                state["hits"].append((x.GetName(), y.GetName()))
        live = [s for s in four if s.ship is not None
                and s.ship.GetContainingSet() is _far()]
        for i, s in enumerate(live):
            if s.phase is ss.Phase.CIRCLING:
                near, far = _h.shuttle_bands(s.dock_name)[s.orbit_slot]
                d = _dist(s.ship, _far().GetObject(s.dock_name))
                if not near - BAND_SLACK_IN <= d <= far + BAND_SLACK_OUT:
                    state["out_of_band"].append((s.name, s.orbit_slot, d))
            for t in live[i + 1:]:
                d = _dist(s.ship, t.ship)
                state["any"] = min(state["any"], d)
                if (s.phase is t.phase is ss.Phase.CIRCLING
                        and s.dock_name != t.dock_name):
                    state["cross"] = min(state["cross"], d)
    for pair in (four[:2], four[2:]):
        for s in pair:
            _arrive_far(s)
            s.ship.SetRadius(SHUTTLE_RADIUS)
        assert _sim(120.0, each=watch, until=lambda: all(
            s.phase is ss.Phase.CIRCLING for s in pair)) is not None
    assert sorted((s.dock_name, s.orbit_slot) for s in four) == [
        ("Dry Dock", 0), ("Dry Dock", 1), ("Dry Dock3", 0), ("Dry Dock3", 1)]
    assert _sim(900.0, each=watch, until=lambda: all(
        s.phase is not ss.Phase.CIRCLING for s in four)) is not None
    assert state["cross"] >= 2 * SHUTTLE_RADIUS + 5.0, state["cross"]
    assert state["any"] >= MIN_SEPARATION_GU, state["any"]
    assert state["hits"] == []
    assert state["out_of_band"] == []


def test_circles_twice_then_leaves(world):
    _size_the_dry_docks()
    s = _only_the_first()
    _arrive_far(s)
    s.ship.SetRadius(SHUTTLE_RADIUS)
    dock = _far().GetObject(s.dock_name)
    took_to = _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING)
    assert took_to is not None
    assert s.bearing_accum == 0.0
    assert s.ship.GetAI() is not None
    state = {"prev": None, "swept": 0.0, "dmin": 1e9, "dmax": 0.0,
             "at_leave": None, "hits": []}

    def watch(hits):
        for a, b, *_rest in hits:
            if s.ship in (a, b):
                state["hits"].append((s.phase.name, a.GetName(), b.GetName()))
        if state["at_leave"] is not None:
            return
        ang, state["prev"] = _swept(state["prev"], s.ship, dock)
        state["swept"] += ang
        if s.phase is ss.Phase.CIRCLING:
            d = _dist(s.ship, dock)
            state["dmin"] = min(state["dmin"], d)
            state["dmax"] = max(state["dmax"], d)
            # Never leaves early: below two turns of real motion it circles.
            assert s.bearing_accum < 4 * math.pi
            assert s.bearing_accum == pytest.approx(state["swept"], abs=0.05)
        else:
            state["at_leave"] = state["swept"]
    took = _sim(600.0, until=lambda: s.phase is ss.Phase.LEAVING_DOCKS,
                each=watch)
    assert took is not None, (s.phase, s.bearing_accum)
    # It left on the tick its real motion completed two turns.
    assert 4 * math.pi <= state["at_leave"] < 4 * math.pi + 0.1
    near, far = _h.shuttle_bands(s.dock_name)[s.orbit_slot]
    assert near - BAND_SLACK_IN <= state["dmin"]
    assert state["dmax"] <= far + BAND_SLACK_OUT
    assert state["hits"] == []
    assert s.ship.GetAI() is not None          # flying out to the lane


def test_a_shuttle_held_still_counts_no_turns(world):
    s = _only_the_first()
    _arrive_far(s)
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING) is not None
    _sim(10.0)
    turned = s.bearing_accum
    assert turned > 0.0
    # Held still (an AI that keeps it in place, at rest): no motion, no turns.
    s.ship.SetVelocity(App.TGPoint3(0.0, 0.0, 0.0))
    s.ai = ss._plain(s.ship, "Hold", "Stay")
    s.ship.SetAI(s.ai)
    dock = _far().GetObject(s.dock_name)
    state = {"prev": None, "swept": 0.0}

    def watch(_h):
        ang, state["prev"] = _swept(state["prev"], s.ship, dock)
        state["swept"] += ang
    _sim(30.0, each=watch)
    assert s.phase is ss.Phase.CIRCLING
    # It coasts to a stop (~0.05 rad); 30 s of circling would be ~1.5 rad.
    assert s.bearing_accum - turned < 0.1
    assert s.bearing_accum - turned == pytest.approx(state["swept"], abs=0.01)


def test_warps_back_to_starbase_12(world):
    s = _only_the_first()
    _arrive_far(s)
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING) is not None
    _h.shuttle_enter(s, ss.Phase.LEAVING_DOCKS)
    far_lane = _far().GetObject(_h.shuttle_lane_name(s))
    seen, closest = set(), [1e9]

    def watch(_h):
        seen.add(s.phase)
        if s.ship.GetContainingSet() is _far():
            closest[0] = min(closest[0], _dist(s.ship, far_lane))
    took = _sim(180.0, until=lambda: s.phase is ss.Phase.APPROACHING,
                each=watch)
    assert took is not None, sorted(p.name for p in seen)
    assert ss.Phase.WARPING_BACK in seen
    assert closest[0] < 15.0           # left from its own lane point
    assert s.ship.GetContainingSet() is _home()
    assert not warp_state.is_ship_warping(s.ship)
    assert _dist(s.ship, _home().GetObject(_h.shuttle_lane_name(s))) < 15.0
    # Then Task 2's legs take it into the bay.
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.DOCKED) is not None


def test_a_refused_warp_back_leaves_the_docks_again(world):
    s = _only_the_first()
    _arrive_far(s)
    _h.shuttle_enter(s, ss.Phase.LEAVING_DOCKS)
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.WARPING_BACK) \
        is not None
    s.ship.ClearAI()                  # the Warp AI dropped, still in DryDock
    _sim(DT)
    assert s.phase is ss.Phase.LEAVING_DOCKS
    assert s.ship.GetAI() is not None
    assert _sim(180.0, until=lambda: s.phase is ss.Phase.APPROACHING) \
        is not None


def test_a_destroyed_dock_mid_circle(world, capsys):
    s = _only_the_first()
    _arrive_far(s)
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING) is not None
    _sim(10.0)
    first = s.dock_name
    _far().GetObject(first).SetDead(1)
    _sim(DT)
    # Another standing dock, flown to afresh.
    assert s.phase is ss.Phase.TO_DOCK
    assert s.dock_name in DOCKS and s.dock_name != first
    second = s.dock_name
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING) is not None
    assert s.dock_name == second
    assert s.bearing_accum < 0.5
    # On the way to `second` again (re-entered until the RNG picks it), it is
    # removed from the set outright: the last one is chosen.
    third = next(n for n in DOCKS if n not in (first, second))
    for _ in range(50):
        _h.shuttle_enter(s, ss.Phase.TO_DOCK)
        if s.dock_name == second:
            break
    assert s.dock_name == second
    _far().RemoveObjectFromSet(second)
    _sim(DT)
    assert s.phase is ss.Phase.TO_DOCK and s.dock_name == third
    # None left: out to the lane and home.
    _far().GetObject(third).SetDead(1)
    _sim(DT)
    assert s.phase is ss.Phase.LEAVING_DOCKS
    assert s.dock_name is None
    assert _sim(180.0, until=lambda: s.phase is ss.Phase.APPROACHING) \
        is not None
    # An arrival with no dock standing goes straight back out.
    _arrive_far(s)
    assert s.phase is ss.Phase.LEAVING_DOCKS
    assert "[shuttles]" not in capsys.readouterr().out


def test_a_circling_shuttle_whose_ai_dropped_circles_on_with_its_count(world):
    """A CIRCLING shuttle whose leg AI dropped short of its leave_at starts
    the circle again, its turn count and leave_at kept (T19b S7c pin)."""
    s = _only_the_first()
    _occupy(s, "Dry Dock", 0)
    s.bearing_accum = 1.0
    s.bearing_prev = _h.shuttle_radial(s.ship, _far().GetObject("Dry Dock"))
    old = s.ai
    s.ship.ClearAI()
    _sim(DT)
    assert s.phase is ss.Phase.CIRCLING and s.leg is ss.Phase.CIRCLING
    assert s.ai is not None and s.ai is not old
    assert s.ship.GetAI() is s.ai
    assert 1.0 <= s.bearing_accum < 1.1
    assert s.leave_at == ss.CIRCLES * 2.0 * math.pi


def test_the_settle_speed_ends_only_on_a_script_that_has_it(world, capsys):
    """Crossing _SETTLE_RAD sets CircleObject's default speed through
    getattr(script, "SetCircleSpeed", None): a script without it is left
    alone; a lookup failing any other way raises, and the shuttle is
    parked (T19b S7c pin)."""
    s = _only_the_first()
    _occupy(s, "Dry Dock", 0)
    dock = _far().GetObject("Dry Dock")

    class _Ai:
        def __init__(self, script):
            self.script = script

        def GetScriptInstance(self):
            return self.script

    class _Bare:
        pass

    class _Counting:
        def __init__(self):
            self.calls = []

        def SetCircleSpeed(self, *args):
            self.calls.append(args)

    class _Broken:
        @property
        def SetCircleSpeed(self):
            raise LookupError("no speed")

    def cross(script):
        # Half a turn in one tick from a standing start: settling ends.
        s.ai = _Ai(script)
        s.bearing_accum = 0.0
        r = _h.shuttle_radial(s.ship, dock)
        s.bearing_prev = (-r[0], -r[1], -r[2])
        _sim(DT)

    counting = _Counting()
    cross(counting)
    assert counting.calls == [()]
    assert s.phase is ss.Phase.CIRCLING     # not its AI: circles on
    assert s.bearing_accum > ss._SETTLE_RAD
    cross(_Bare())
    assert s.phase is ss.Phase.CIRCLING
    cross(None)
    assert s.phase is ss.Phase.CIRCLING
    assert "[shuttles]" not in capsys.readouterr().out
    cross(_Broken())
    assert s.phase is ss.Phase.DOCKED
    assert "not launched: LookupError: no speed" in capsys.readouterr().out


def test_entering_a_phase_with_no_leg_only_sets_it(world):
    """_enter into DOCKED or LOST (no start) sets the phase and nothing
    else; a phase that is not a member is TypeError, the phase kept (T19b
    S7c pin)."""
    s = _only_the_first()
    _occupy(s, "Dry Dock", 0)
    ai = s.ai
    _h.shuttle_enter(s, ss.Phase.LOST)
    assert s.phase is ss.Phase.LOST
    assert s.ai is ai and s.leg is ss.Phase.CIRCLING
    assert s.ship.GetAI() is ai
    with pytest.raises(TypeError):
        _h.shuttle_enter(s, ss.Phase.CIRCLING.value)
    assert s.phase is ss.Phase.LOST


def test_every_enter_goes_through_the_step_observer(world, monkeypatch):
    """T19b S7c (D7-7): the step "enter" reaches the TEST-ONLY observer from
    the C legs (a check entering TO_DOCK, whose start enters LEAVING_DOCKS)
    and from the binding, in order, with the body's own (shuttle, phase)
    tuple; an intercepting spy stands in for the body (nothing runs)."""
    from tests.helpers import shuttle_steps
    s = _only_the_first()
    _arrive_far(s)
    assert s.phase is ss.Phase.TO_DOCK and s.dock_name in DOCKS
    seen = []

    def spy(args, _orig):
        assert type(args) is tuple and len(args) == 2
        seen.append(args)
        _orig(*args)

    shuttle_steps.observe(monkeypatch, "enter", spy)
    for name in DOCKS:
        _far().GetObject(name).SetDead(1)
    _sim(DT)
    assert seen == [(s, ss.Phase.TO_DOCK), (s, ss.Phase.LEAVING_DOCKS)]
    assert s.phase is ss.Phase.LEAVING_DOCKS and s.dock_name is None
    _h.shuttle_enter(s, ss.Phase.LOST)
    assert seen[-1] == (s, ss.Phase.LOST) and s.phase is ss.Phase.LOST
    stood_in = []
    shuttle_steps.intercept(monkeypatch, "enter",
                            lambda sh, ph: stood_in.append((sh, ph)))
    ai = s.ai
    _h.shuttle_enter(s, ss.Phase.TO_DOCK)
    assert stood_in == [(s, ss.Phase.TO_DOCK)]
    assert len(seen) == 3                 # the newest spy is outermost
    assert s.phase is ss.Phase.LOST and s.ai is ai
    with pytest.raises(ValueError):
        shuttle_steps.observe(monkeypatch, "entr", spy)


# ── Losses ───────────────────────────────────────────────────────────────────

def _kill(s, killer=None):
    """`s` takes a fatal hit through the real combat path (from `killer`, if
    any) and its death throes run out: ShipClass.SetDead fires ship_lifecycle
    "destroyed"."""
    from engine.appc import combat, effect_queue, ship_death
    ship = s.ship
    if killer is not None:
        combat.apply_hit(ship, 1.0e6, ship.GetWorldLocation(), killer,
                         weapon_type="phaser")
        effect_queue.boundary()             # the tick boundary (ruling M5)
    else:
        ship_death.begin(ship)
    assert ship.IsDying() or ship.IsDead()
    ship_death.advance(MAX_THROES_DURATION + 0.1)
    assert ship.IsDead()
    return ship


def test_a_destroyed_shuttle_is_lost_and_recorded(world):
    _sim(5.0)
    s = ss.roster()[0]
    assert s.phase is ss.Phase.UNDOCKING
    when = App.g_kUtopiaModule.GetGameTime()
    assert when > 0.0
    _kill(s, killer=world)
    assert s.phase is ss.Phase.LOST
    assert s.ship is None
    assert _h.shuttle_losses() == [ss.Loss(index=1, name="SB12 Shuttle 1",
                                           set_name="Starbase12",
                                           game_time=pytest.approx(when),
                                           killer="player")]
    # An unattributed death records no killer.
    _sim(70.0, until=lambda: ss.roster()[1].ship is not None)
    _kill(ss.roster()[1])
    assert [(x.index, x.killer)
            for x in _h.shuttle_losses()] == [(1, "player"), (2, None)]


def test_a_lost_shuttle_never_relaunches(world):
    _sim(DT)
    s = ss.roster()[0]
    _kill(s)
    s.timer = 0.0
    _run(1.0)
    assert s.phase is ss.Phase.LOST and s.ship is None
    # Away and back (the restart), and its region built again: still lost.
    App.g_kSetManager.AddSet(App.SetClass_Create(), "Vesuvi6")
    _move_player_to(world, "Vesuvi6")
    ss.tick(DT)
    _move_player_to(world, "Starbase12")
    ss.tick(DT)
    import Systems.Starbase12.Starbase12 as sb
    sb.Initialize()
    _run(1.0)
    assert s.phase is ss.Phase.LOST and s.ship is None
    assert all(o.phase is not ss.Phase.LOST for o in ss.roster()[1:])


def test_reset_on_mission_change_brings_all_ten_back(world):
    _sim(DT)
    _kill(ss.roster()[0])
    assert _h.shuttle_losses()
    # A mission change: reset, then the regions are built again.
    ss.reset()
    assert _h.shuttle_losses() == []
    import Systems.Starbase12.Starbase12 as sb
    import Systems.DryDock.DryDock as dd
    sb.Initialize()
    dd.Initialize()
    r = ss.roster()
    assert [s.name for s in r] == _names()
    assert all(s.phase is ss.Phase.DOCKED and s.ship is None for s in r)
    assert [s.timer for s in r] == [i * 60.0 for i in range(10)]


# ── Quick Battle: a battle is a simulation ───────────────────────────────────

def _fake_qb():
    """A stand-in for the QuickBattle module: the two functions install()
    wraps, recording their calls."""
    import types
    qb = types.ModuleType("FakeQuickBattle")
    calls = []
    qb.StartSimulation2 = lambda *a: calls.append("start")
    qb.EndSimulation = lambda *a: calls.append("end")
    return qb, calls


def _halve_hull(ship):
    hull = ship.GetHull()
    hull.SetCondition(hull.GetCondition() * 0.5)


def test_install_wraps_start_and_end_once(world):
    qb, calls = _fake_qb()
    assert ss.install(qb) is True
    assert ss.install(qb) is False
    for name in ("StartSimulation2", "EndSimulation"):
        assert "_dauntless_shuttle_service_orig" in qb.__dict__[name].__dict__
    qb.StartSimulation2()
    qb.EndSimulation()
    assert calls == ["start", "end"]
    # Under another module's wrapper (spawn's): still found, never twice.
    inner = qb.EndSimulation

    def outer(*a):
        return inner(*a)
    outer._dauntless_spawn_orig = inner
    qb.EndSimulation = outer
    assert ss.install(qb) is False


def test_a_battle_docks_what_it_damaged_or_destroyed_and_records_nothing(world):
    qb, _calls = _fake_qb()
    ss.install(qb)
    _sim(130.0)
    a, b, c, d = ss.roster()[:4]
    assert all(x.ship is not None and x.phase is not ss.Phase.DOCKED
               for x in (a, b, c))
    # Damaged before the battle and not touched in it: carries on.
    _halve_hull(c.ship)
    c_ship = c.ship
    qb.StartSimulation2()
    old_a = a.ship
    _halve_hull(old_a)
    old_b = _kill(b, killer=world)
    assert b.phase is ss.Phase.LOST
    assert _h.shuttle_losses() == []          # never during a battle
    # Launched during the battle, then damaged: docked too.
    ss._launch(d)
    old_d = d.ship
    _halve_hull(old_d)
    qb.EndSimulation()
    for x, old in ((a, old_a), (b, old_b), (d, old_d)):
        assert x.phase is ss.Phase.DOCKED and x.ship is None, x.name
        assert x.timer == ss.DOCK_S
        assert old.GetContainingSet() is None, x.name
    assert c.ship is c_ship and c.phase is not ss.Phase.DOCKED
    assert _h.shuttle_losses() == []
    flying = sorted(x.name for x in ss.roster() if x.ship is not None
                    and x.ship.GetContainingSet() is not None)
    assert sorted(n for _set, n in _sets_holding_shuttles()) == flying
    # The battle is over: a loss is recorded again.
    _kill(c)
    assert [x.index for x in _h.shuttle_losses()] == [3]


def test_an_end_with_no_battle_docks_nothing(world):
    qb, _calls = _fake_qb()
    ss.install(qb)
    _sim(DT)
    s = ss.roster()[0]
    ship = s.ship
    _halve_hull(ship)
    qb.EndSimulation()
    assert s.ship is ship and s.phase is ss.Phase.UNDOCKING


# ── Rebuilt and deleted regions, stations coming back ────────────────────────

def test_shrunk_orbit_bands_choose_again_instead_of_raising(world, capsys):
    """A neighbour coming back to standing (a battle rebuild) shrinks a
    dock's bands under a circling shuttle: its orbit no longer exists, so it
    chooses again rather than fail."""
    from engine.systems import home_stations as hs
    s = _only_the_first()
    _far().GetObject("Dry Dock3").SetDead(1)
    wide = len(_h.shuttle_bands("Dry Dock"))
    assert wide > 2
    _occupy(s, "Dry Dock", wide - 1)
    assert s.phase is ss.Phase.CIRCLING
    # Dry Dock3 rebuilt, as the battle restore rebuilds a home station.
    row = next(r for r in hs.stations_for_set("DryDock")
               if r.name == "Dry Dock3")
    _far().RemoveObjectFromSet("Dry Dock3")
    hs.forget_destroyed(row)
    hs.place_for_set(_far(), "DryDock")
    assert len(_h.shuttle_bands("Dry Dock")) == 2
    _sim(DT)
    assert s.phase is ss.Phase.TO_DOCK
    assert (s.dock_name is None
            or s.orbit_slot < len(_h.shuttle_bands(s.dock_name)))
    # Started on a slot that no longer exists (a hand-over): the same.
    s.dock_name, s.orbit_slot = "Dry Dock", wide - 1
    _h.shuttle_enter(s, ss.Phase.CIRCLING)
    assert s.phase is ss.Phase.TO_DOCK
    assert s.ship.GetContainingSet() is _far()
    assert "[shuttles]" not in capsys.readouterr().out


def test_lane_points_without_the_anchor_station():
    """A region built while its anchor station is not standing (destroyed
    earlier this mission) still gets its lane points, from the station's own
    placement point: the pose a rebuilt station gets."""
    from engine.systems import home_stations as hs
    _fresh_world()
    ss.reset()
    _sm.get(hs, '_destroyed').add(("Starbase12", "Starbase 12"))
    try:
        import Systems.Starbase12.Starbase12 as sb
        sb.Initialize()
        pSet = _home()
        assert pSet.GetObject("Starbase 12") is None
        row = next(r for r in hs.stations_for_set("Starbase12")
                   if r.name == "Starbase 12")
        loc, rot = hs.read_point(row, pSet)
        fwd = rot.GetCol(1)
        lane = pSet.GetObject(ss.LANE_NAME)
        assert lane is not None
        a = lane.GetWorldLocation()
        assert (a.x, a.y, a.z) == pytest.approx(
            (loc.x + 2000.0 * fwd.x, loc.y + 2000.0 * fwd.y,
             loc.z + 2000.0 * fwd.z), abs=1e-3)
        for i in range(1, 11):
            assert pSet.GetObject("%s %d" % (ss.LANE_NAME, i)) is not None
    finally:
        hs.reset()
        ss.reset()


def _entering(s):
    _arrive_home(s)
    assert _sim(300.0, until=lambda: s.phase is ss.Phase.ENTERING) \
        is not None
    station = _starbase()
    assert station.GetObjID() in collision_state.disabled_ids(s.ship)
    return station


def test_a_region_rebuilt_mid_entering_docks_and_releases_the_mask(world):
    s = _only_the_first()
    old = _entering(s)
    import Systems.Starbase12.Starbase12 as sb
    sb.Initialize()
    assert _starbase() is not old
    assert s.phase is ss.Phase.DOCKED
    assert s.bay_station is None
    assert old.GetObjID() not in collision_state.disabled_ids(s.ship)


def test_a_station_rebuilt_mid_entering_moves_the_mask(world):
    """The battle restore rebuilds Starbase 12 in its set (a new object, a
    new ObjID): the entering shuttle's collisions go off with the new one and
    back on with the old."""
    from engine.systems import home_stations as hs
    s = _only_the_first()
    old = _entering(s)
    row = hs.home_station_of(old)
    _home().RemoveObjectFromSet("Starbase 12")
    new = hs._build(row, _home(), *hs.read_point(row, _home()))
    assert new.GetObjID() != old.GetObjID()
    _sim(DT)
    assert s.phase is ss.Phase.ENTERING
    mask = collision_state.disabled_ids(s.ship)
    assert new.GetObjID() in mask and old.GetObjID() not in mask
    assert s.bay_station is new


def test_a_deleted_set_docks_its_shuttles(world):
    """E8M2 deletes Starbase12 outright: the shuttles in it are docked."""
    _sim(DT)
    s = ss.roster()[0]
    pSet = _home()
    assert s.ship.GetContainingSet() is pSet
    App.g_kSetManager.DeleteSet("Starbase12")
    ss.tick(DT)
    assert s.phase is ss.Phase.DOCKED
    assert pSet.GetObject(s.name) is None


def test_a_stale_killer_never_carries_into_the_next_life(world):
    """A shuttle hit fatally in a battle that ends mid-throes comes back
    docked with a fresh ship: its next, unattributed death names no killer."""
    qb, _calls = _fake_qb()
    ss.install(qb)
    _sim(DT)
    s = ss.roster()[0]
    qb.StartSimulation2()
    from engine.appc import combat, effect_queue
    combat.apply_hit(s.ship, 1.0e6, s.ship.GetWorldLocation(), world,
                     weapon_type="phaser")
    effect_queue.boundary()                 # the tick boundary (ruling M5)
    assert s.ship.IsDying() and s.killer == "player"
    qb.EndSimulation()
    assert s.phase is ss.Phase.DOCKED and s.ship is None
    assert s.killer is None
    ss._launch(s)
    _kill(s)
    assert [(x.index, x.killer) for x in _h.shuttle_losses()] == [(1, None)]


def test_the_owner_rebuild_docks_the_record_and_never_re_adds_old(world):
    """Insurance: should any restore path call the owner's rebuild, the
    roster record goes DOCKED and drops the old ship; nothing is built."""
    import types
    _sim(DT)
    s = ss.roster()[0]
    old = s.ship
    owner = owners.get(ss.OWNER_NAME)
    # Not this shuttle's current ship: nothing happens.
    assert owner.rebuild(App.ShipClass_Create("Other"),
                         types.SimpleNamespace(key=1)) is None
    assert s.ship is old and s.phase is ss.Phase.UNDOCKING
    old.GetContainingSet().RemoveObjectFromSet(s.name)   # as sim_restore does
    assert owner.rebuild(old, types.SimpleNamespace(key=1)) is None
    assert s.phase is ss.Phase.DOCKED and s.ship is None
    assert s.name not in [n for _set, n in _sets_holding_shuttles()]
    owner.after_rebuild(None, types.SimpleNamespace(key=1))


def test_a_held_arrival_enters_before_a_due_launch(world):
    """Arrivals first: a shuttle held outside the bay goes in before a due
    docked shuttle launches, even when the one undocking frees the bay
    between the arrival's check and the launcher's in the same tick."""
    for o in ss.roster():
        o.timer = 1e9
    arrival, undocking, due = ss.roster()[0], ss.roster()[1], ss.roster()[2]
    ss._launch(undocking)
    assert undocking.phase is ss.Phase.UNDOCKING
    _arrive_home(arrival)
    assert _sim(120.0, until=lambda: arrival.held) is not None
    assert arrival.phase is ss.Phase.APPROACHING
    due.timer = 0.0
    order = []

    def watch(_h):
        for s in (arrival, due):
            step = (s.name, s.phase)
            if s.phase in (ss.Phase.ENTERING, ss.Phase.UNDOCKING) \
                    and step not in order:
                order.append(step)
    assert _sim(300.0, until=lambda: arrival.phase is ss.Phase.DOCKED,
                each=watch) is not None
    assert order[0] == (arrival.name, ss.Phase.ENTERING), order
    _sim(DT)
    assert due.phase is ss.Phase.UNDOCKING


def _hold_outside(s):
    """Shuttle `s` arrives home and holds outside the bay (the player owns
    it, `bay_flag`)."""
    _arrive_home(s)
    assert _sim(120.0, until=lambda: s.held) is not None
    assert s.phase is ss.Phase.APPROACHING


def test_held_arrivals_enter_in_the_order_they_began_holding(world, bay_flag):
    """First come, first served: an arrival that began holding later never
    takes the bay ahead of one that has waited longer, whatever their order
    in the roster (the tick checks shuttles in roster order)."""
    for o in ss.roster():
        o.timer = 1e9
    first, later = ss.roster()[2], ss.roster()[0]
    bay_flag[0] = True
    _hold_outside(first)
    _hold_outside(later)
    bay_flag[0] = False
    order = []

    def watch(_h):
        for s in (first, later):
            if s.phase is ss.Phase.ENTERING and s.name not in order:
                order.append(s.name)
    assert _sim(300.0, until=lambda: first.phase is ss.Phase.DOCKED,
                each=watch) is not None
    assert order[0] == first.name, order
    assert later.phase is not ss.Phase.DOCKED


def test_an_arrival_joins_the_queue_behind_a_held_one(world, bay_flag):
    """An arrival whose approach ends while another holds outside the bay
    holds behind it, even when the bay is free as its own check runs (it
    freed this tick, before the held one's check)."""
    for o in ss.roster():
        o.timer = 1e9
    held, newcomer = ss.roster()[2], ss.roster()[0]
    bay_flag[0] = True
    _hold_outside(held)
    _arrive_home(newcomer)
    newcomer.ship.ClearAI()             # its approach leg ends this tick
    bay_flag[0] = False
    ss.tick(DT)
    assert held.phase is ss.Phase.ENTERING
    assert newcomer.phase is ss.Phase.APPROACHING and newcomer.held


def _player_docks(world):
    """BC's player docking: its waypoints, then SetupDockPositions -- the
    player at "Docking Entry", everything else within 300 GU of it pushed
    away (DockWithStarbase.py:52-103), run for real. The waypoints are put
    in this set the way MakeWaypoints builds them (_entry_points): the SDK's
    own MakeWaypoints reuses a same-named waypoint from the global registry,
    which an earlier test's set may have left there."""
    import AI.Compound.DockWithStarbase as dock
    _h.shuttle_entry_points(_starbase())
    dock.MakeWaypoints(_starbase())
    dock.SetupDockPositions(world, "Starbase 12")


def test_a_shuttle_pushed_while_undocking_goes_on_its_way(world):
    """BC's player docking pushes an undocking shuttle 300 GU out of the bay.
    It must not follow the bay waypoints back in through the docking player:
    it departs from where it was pushed to (round the station first when the
    push left the station in its way, so it is clear of it later)."""
    s = _only_the_first()
    world.SetRadius(SHUTTLE_RADIUS)
    assert _sim(10.0, until=lambda: s.phase is ss.Phase.UNDOCKING
                and _dist(s.ship, _starbase()) < 100.0) is not None
    _sim(5.0)
    assert s.phase is ss.Phase.UNDOCKING
    _player_docks(world)
    entry = _home().GetObject("Docking Entry")
    assert _dist(s.ship, entry) >= 299.0
    assert _dist(world, entry) < 1.0
    closest, seen = [1e9], []

    def watch(_h):
        seen.append(s.phase)
        if s.ship.GetContainingSet() is _home():
            closest[0] = min(closest[0], _dist(s.ship, world))
    _sim(120.0, each=watch)
    assert seen[0] is ss.Phase.DEPARTING, seen[:3]
    assert ss.Phase.UNDOCKING not in seen
    assert closest[0] > 100.0, closest[0]
    # Clear of the station: collisions with it are back on.
    assert s.bay_station is None
    assert _starbase().GetObjID() not in \
        collision_state.disabled_ids(s.ship)
    print("pushed undock: closest to the player %.1f GU" % closest[0])


# Starbase 12's radius live, as host_loop._seed_ship_radius computes it from
# FedStarbase.nif's box: over BC Intercept's 150 GU "very large ship" line.
SB_LIVE_RADIUS = 296.4


def test_a_shuttle_pushed_behind_the_station_goes_round_it(world):
    """Pushed out of the bay through to the far side of Starbase 12, the
    station stands between the shuttle and its lane. A straight fly-out
    would pass the docking player, and with the station at its live radius
    BC's Intercept steers round it with a detour point the in-system warp
    chased round the station for ever (live 2026-10-26). It goes round the
    station at impulse first, then on to its lane and the warp."""
    s = _only_the_first()
    world.SetRadius(SHUTTLE_RADIUS)
    _starbase().SetRadius(SB_LIVE_RADIUS)
    assert _sim(10.0, until=lambda: s.phase is ss.Phase.UNDOCKING
                and _dist(s.ship, _starbase()) < 100.0) is not None
    _sim(5.0)
    _player_docks(world)
    p, c = s.ship.GetWorldLocation(), _starbase().GetWorldLocation()
    lane = _home().GetObject(_h.shuttle_lane_name(s)).GetWorldLocation()
    behind = ((c.x - p.x) * (lane.x - p.x) + (c.y - p.y) * (lane.y - p.y)
              + (c.z - p.z) * (lane.z - p.z))
    assert behind > 0.0, "the push left the station behind the shuttle"
    closest = [1e9]

    def watch(_h):
        if s.ship.GetContainingSet() is _home():
            closest[0] = min(closest[0], _dist(s.ship, world))
    took = _sim(300.0, until=lambda: s.phase is ss.Phase.WARPING_OUT,
                each=watch)
    assert took is not None, (s.phase, s.ship.GetWorldLocation())
    assert closest[0] > 100.0, closest[0]
    print("pushed behind the station: lane in %.0f s, closest to the player "
          "%.1f GU" % (took, closest[0]))



def _round_point_oracle(ship, station, lane, exit_end):
    """The deleted Python _round_point's arithmetic (T19b S7b), from the
    world locations and the "Docking Exit End" pose: the round point's
    (x, y, z), or None when the station is not ahead."""
    def xyz(v):
        return (v.x, v.y, v.z)
    p, c, q = (xyz(o.GetWorldLocation()) for o in (ship, station, lane))
    ahead = sum((ci - pi) * (qi - pi) for ci, pi, qi in zip(c, p, q))
    if ahead <= 0.0:
        return None
    _pos, fwd, up = exit_end
    f, u = xyz(fwd), xyz(up)
    side = (f[1] * u[2] - f[2] * u[1], f[2] * u[0] - f[0] * u[2],
            f[0] * u[1] - f[1] * u[0])
    sign = 1.0 if sum((pi - ci) * bi
                      for pi, ci, bi in zip(p, c, side)) >= 0.0 else -1.0
    r = max(station.GetRadius(), 200.0) + 50.0
    return tuple(ci + sign * r * bi for ci, bi in zip(c, side))


def test_the_round_point_is_the_recorded_point_bit_for_bit(world):
    """T19b S7b: the C _start_departing's round point against the deleted
    Python's arithmetic, over random shuttle positions round Starbase 12
    and station radii either side of _STATION_CLEAR_GU."""
    s = _only_the_first()
    ss._launch(s)
    sb = _starbase()
    lane = _home().GetObject(_h.shuttle_lane_name(s))
    rng = random.Random(20261123)
    c = sb.GetWorldLocation()
    rounds = straight = 0
    for i in range(400):
        sb.SetRadius(rng.choice((150.0, 199.99, 200.0, 296.0, 412.5)))
        s.ship.SetTranslateXYZ(c.x + rng.uniform(-450.0, 450.0),
                               c.y + rng.uniform(-450.0, 450.0),
                               c.z + rng.uniform(-450.0, 450.0))
        s.ship.UpdateNodeOnly()
        exit_end = _h.shuttle_hardpoint_world(sb, "Docking Exit End")
        want = _round_point_oracle(s.ship, sb, lane, exit_end)
        _h.shuttle_start_departing(s)
        if want is None:
            assert s.ai.GetName() == "SB12ShuttleAvoid", i
            straight += 1
            continue
        assert s.ai.GetName() == "SB12ShuttleRound", i
        got = _home().GetObject("SB12 Shuttle Round").GetWorldLocation()
        assert (got.x, got.y, got.z) == want, i
        rounds += 1
    assert rounds > 50 and straight > 50


def test_a_warp_engine_double_claiming_the_class_is_not_one(world):
    """X3 (F3): _stop_warp's isinstance gates are real type tests: an
    object whose __class__ claims WarpEngineSubsystem is not one, so
    nothing past GetWarpEngineSubsystem is asked."""
    from engine.appc.subsystems import WarpEngineSubsystem
    calls = []

    class Claims:
        @property
        def __class__(self):
            return WarpEngineSubsystem

        def __getattr__(self, name):
            calls.append(name)
            raise AttributeError(name)

    class Ship:
        def GetWarpEngineSubsystem(self):
            calls.append("GetWarpEngineSubsystem")
            return Claims()
    assert isinstance(Claims(), WarpEngineSubsystem)   # Python's would pass
    assert _h.shuttle_stop_warp(Ship()) is None
    assert calls == ["GetWarpEngineSubsystem"]

def test_bc_never_teleports_a_shuttle_back_after_the_player_undocks(world):
    """DockWithStarbase records objects it pushed from inside the starbase in
    g_kRestoreTranslateDict (by ObjID) and FinishedUndocking teleports them
    back minutes later. While the bay is the player's, the service takes its
    shuttles out of that record; anything else stays."""
    import AI.Compound.DockWithStarbase as dock
    s = _only_the_first()
    _sim(5.0)
    assert s.phase is ss.Phase.UNDOCKING
    _player_docks(world)
    other = App.ShipClass_Create("Visitor")
    _home().AddObjectToSet(other, "Visitor")
    there = App.TGPoint3(1.0, 2.0, 3.0)
    record = {s.ship.GetObjID(): there, other.GetObjID(): there}
    dock.g_kRestoreTranslateDict[world.GetObjID()] = record
    try:
        ss.tick(DT)
        assert _h.shuttle_player_owns_bay()
        assert dock.g_kRestoreTranslateDict[world.GetObjID()] == {
            other.GetObjID(): there}
    finally:
        dock.g_kRestoreTranslateDict.pop(world.GetObjID(), None)


# ── A shuttle in BC's warp set, mid NPC warp ─────────────────────────────────
# With the renderer on, an NPC warp is a flythrough: the ship is parked in
# BC's persistent "warp" set for the transit and a later step of its
# WarpSequence drops it into the destination (engine/appc/warp.py).

@pytest.fixture
def flythrough(monkeypatch):
    from engine.appc import warp
    monkeypatch.setattr(warp, "_vfx_enabled", lambda: True)


def _in_transit(s):
    """Run until shuttle `s` is in the warp set on its way to the Dry Docks;
    returns its playing WarpSequence."""
    from engine.appc import warp
    assert _sim(240.0, until=lambda: s.ship is not None
                and s.ship.GetContainingSet() is not None
                and s.ship.GetContainingSet().GetName() == "warp") is not None
    seq = s.ship.GetWarpEngineSubsystem().GetWarpSequence()
    assert isinstance(seq, warp.WarpSequence) and seq.IsPlaying()
    return seq


def _sets_holding(ship):
    return [pSet.GetName() for pSet in App.g_kSetManager._sets.values()
            if any(o is ship for o in pSet._objects.values())]


def test_docked_away_mid_transit_is_never_dropped_into_the_dry_docks(
        world, flythrough):
    s = _only_the_first()
    seq = _in_transit(s)
    ship = s.ship
    App.g_kSetManager.AddSet(App.SetClass_Create(), "Vesuvi6")
    _move_player_to(world, "Vesuvi6")
    _sim(DT)
    assert s.phase is ss.Phase.DOCKED
    _sim(30.0)
    assert not seq.IsPlaying()
    assert _sets_holding(ship) == []
    assert not warp_state.is_ship_warping(ship)
    # Back in Tau Ceti: launched into Starbase 12 alone.
    _move_player_to(world, "Starbase12")
    _sim(DT)
    assert s.phase is ss.Phase.UNDOCKING
    assert _sets_holding(ship) == ["Starbase12"]


def test_a_battle_discarding_a_ship_mid_transit_stops_its_warp(
        world, flythrough):
    qb, _calls = _fake_qb()
    ss.install(qb)
    s = _only_the_first()
    qb.StartSimulation2()
    seq = _in_transit(s)
    old = s.ship
    _halve_hull(old)
    qb.EndSimulation()
    assert s.phase is ss.Phase.DOCKED and s.ship is None
    _sim(30.0)
    assert not seq.IsPlaying()
    assert _sets_holding(old) == []


def test_a_mission_change_mid_transit_leaves_no_orphan(world, flythrough):
    s = _only_the_first()
    seq = _in_transit(s)
    ship = s.ship
    ss.reset()
    assert _sets_holding(ship) == []
    assert ship.GetAI() is None
    _sim(30.0)
    assert not seq.IsPlaying()
    assert _sets_holding(ship) == []


def test_a_launch_takes_the_ship_out_of_any_set_still_holding_it(world):
    """However a docked shuttle's ship came to be in a set (the warp set's
    hand-off, a mission's script), launching it leaves it in Starbase 12
    alone: never two sets, ticked twice."""
    from engine.appc import warp
    s = _only_the_first()
    _sim(DT)
    ship = s.ship
    _h.shuttle_dock(s)
    warp.WarpSequence_GetWarpSet().AddObjectToSet(ship, s.name)
    s.timer = 0.0
    _sim(DT)
    assert s.phase is ss.Phase.UNDOCKING
    assert _sets_holding(ship) == ["Starbase12"]


# ── Missions the service stays out of ────────────────────────────────────────

def _set_mission(name):
    App.Game_GetCurrentGame().GetCurrentEpisode().GetCurrentMission() \
        ._module_name = name


def test_the_service_stays_docked_through_e8m2(world):
    """R9: E8M2 targets every ship but the Chairo that enters Starbase12 before
    Omega Draconis 5 (E8M2.py:1533-1537), so the service does not run there:
    every shuttle stays docked, as when the player is away."""
    _set_mission("Maelstrom.Episode8.E8M2.E8M2")
    _sim(130.0)
    assert all(s.phase is ss.Phase.DOCKED and s.ship is None
               for s in ss.roster())
    assert _sets_holding_shuttles() == []
    # Any other mission: it runs.
    _set_mission("Maelstrom.Episode8.E8M1.E8M1")
    _sim(DT)
    assert ss.roster()[0].phase is ss.Phase.UNDOCKING


def test_flying_shuttles_dock_when_an_excluded_mission_is_current(world):
    s = _only_the_first()
    _sim(5.0)
    assert s.phase is ss.Phase.UNDOCKING
    _set_mission("Maelstrom.Episode8.E8M2.E8M2")
    _sim(DT)
    assert s.phase is ss.Phase.DOCKED
    assert _sets_holding_shuttles() == []


# ── Obstacle avoidance on the open-space legs (controller ruling R10) ────────

OBSTACLE_RADIUS = 20.0
# BC's AvoidObstacles keeps a ship at an obstacle's bound, not a margin
# outside it: with a 0.25 s re-decision and the shuttle's own momentum it
# grazes the bound while it slides round (measured, seeds 1-3, obstacle 60 or
# 100 GU short of the lane point: closest centre 0.91-1.05 x the radius, no
# contact). Without the preprocessor the shuttle rams the obstacle and stays
# stuck on it (879 contact ticks, never reaches its lane point in 240 s).
OBSTACLE_CLEARANCE = 0.85 * OBSTACLE_RADIUS


def test_a_departing_shuttle_avoids_a_ship_on_its_line(world):
    """R10: the open-space legs run inside BC's AvoidObstacles preprocessor.
    A stationary ship parked on a departing shuttle's line, 60 GU short of
    its lane point (past where the in-system warp drops it, so flown at
    impulse), is flown round: no contact, never deeper than
    OBSTACLE_CLEARANCE into its bound, and the shuttle reaches its lane."""
    App.g_kSystemWrapper.SetRandomSeed(1)       # AI update jitter
    s = _only_the_first()
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.DEPARTING) \
        is not None
    s.ship.SetRadius(SHUTTLE_RADIUS)
    a = s.ship.GetWorldLocation()
    b = _home().GetObject(_h.shuttle_lane_name(s)).GetWorldLocation()
    d = _gap(a, b)
    k = (d - 60.0) / d
    obstacle = App.ShipClass_Create("Freighter")
    _home().AddObjectToSet(obstacle, "Obstacle")
    obstacle.SetTranslate(App.TGPoint3(a.x + k * (b.x - a.x),
                                       a.y + k * (b.y - a.y),
                                       a.z + k * (b.z - a.z)))
    obstacle.SetRadius(OBSTACLE_RADIUS)
    obstacle.UpdateNodeOnly()
    closest, hits = [1e9], []

    def watch(collided):
        closest[0] = min(closest[0], _dist(s.ship, obstacle))
        hits.extend(1 for x, y, *_r in collided if obstacle in (x, y))
    took = _sim(240.0, until=lambda: s.phase is ss.Phase.WARPING_OUT,
                each=watch)
    print("departing past an obstacle: closest centre %.1f GU, %d contact "
          "ticks, took %s s" % (closest[0], len(hits), took))
    assert hits == []
    assert took is not None
    assert closest[0] > OBSTACLE_CLEARANCE, closest[0]


def test_the_target_dock_is_out_of_avoidance_on_the_docks_legs(world):
    """R10: TO_DOCK flies straight at its dock inside AvoidObstacles, which
    would steer it away from a dock with a real bound; the per-pair collision
    mask (which the preprocessor reads) keeps that dock out of the scan on
    TO_DOCK and CIRCLING, and is lifted for LEAVING_DOCKS."""
    _size_the_dry_docks()
    s = _only_the_first()
    _arrive_far(s)
    s.ship.SetRadius(SHUTTLE_RADIUS)
    dock = _far().GetObject(s.dock_name)
    masked = []

    def watch(_h):
        masked.append((s.phase, dock.GetObjID() in
                       collision_state.disabled_ids(s.ship)))
    assert _sim(120.0, until=lambda: s.phase is ss.Phase.CIRCLING,
                each=watch) is not None
    _sim(10.0, each=watch)
    assert {m for p, m in masked if p in (ss.Phase.TO_DOCK,
                                           ss.Phase.CIRCLING)} == {True}
    _h.shuttle_enter(s, ss.Phase.LEAVING_DOCKS)
    assert dock.GetObjID() not in collision_state.disabled_ids(s.ship)
    assert s.dock_mask is None


def test_a_cxx_error_in_a_shuttles_step_parks_it(world, capsys):
    """Ruling T19b-3: a C++ error inside one shuttle's `try` body (fault
    point "shuttle.or_park", one shot) takes the Python's `except
    Exception as exc: _park(s, exc)` path: one park line, that shuttle
    docked for a full period, no raise; the next shuttle's step runs. The
    MemoryError carries pybind's text, std::bad_alloc's what():
    "std::bad_alloc" (libc++ / libstdc++) or "bad allocation" (MSVC)
    (checkpoint A sweep A7b C1b: THE PATTERN is pybind's translation)."""
    first, second = ss.roster()[0], ss.roster()[1]
    second.timer = 0.0                      # due too: its step must still run
    capsys.readouterr()
    try:
        _h.cxx_set_fault("shuttle.or_park")
        assert ss.tick(DT) is None
    finally:
        _h.cxx_set_fault(None)
    out = capsys.readouterr().out
    assert out in {"[shuttles] SB12 Shuttle 1 not launched: MemoryError: %s\n" % w
                   for w in ("std::bad_alloc", "bad allocation")}
    assert first.phase is ss.Phase.DOCKED and first.timer == ss.DOCK_S
    assert second.phase is ss.Phase.UNDOCKING


# ── The dev-only off switch (DAUNTLESS_DEV_RENDER_OFF=shuttle_service) ───────

def test_switched_off_the_service_docks_its_shuttles_and_does_nothing(world):
    """For a with/without cost capture: off, every flying shuttle docks and
    tick does nothing (no launch, no timer runs); on again, it carries on."""
    s = _only_the_first()
    _sim(5.0)
    assert s.phase is ss.Phase.UNDOCKING
    try:
        ss.set_enabled(False)
        assert ss.enabled() is False
        assert s.phase is ss.Phase.DOCKED
        assert _sets_holding_shuttles() == []
        timers = [o.timer for o in ss.roster()]
        ss.roster()[1].timer = 0.0
        timers[1] = 0.0
        _sim(30.0)
        assert [o.timer for o in ss.roster()] == timers
        assert all(o.phase is ss.Phase.DOCKED for o in ss.roster())
        assert _sets_holding_shuttles() == []
    finally:
        ss.set_enabled(True)
    _sim(DT)
    assert ss.roster()[1].phase is ss.Phase.UNDOCKING


def test_a_second_battle_start_without_an_end_keeps_the_first(world):
    """Quick Battle can start again without ending (StartSimulation2 twice):
    what the first start recorded, and what the battle has destroyed so
    far, must survive into the one battle the End restores."""
    qb, _calls = _fake_qb()
    ss.install(qb)
    _sim(DT)
    s = _only_the_first()
    qb.StartSimulation2()
    old = s.ship
    _halve_hull(old)                    # damaged under the first start
    qb.StartSimulation2()               # again, no End between
    qb.EndSimulation()
    assert s.phase is ss.Phase.DOCKED and s.ship is None
    assert old.GetContainingSet() is None
    # A loss under the first start stays a battle loss too.
    ss._launch(s)
    qb.StartSimulation2()
    _kill(s)
    qb.StartSimulation2()
    qb.EndSimulation()
    assert _h.shuttle_losses() == []
    assert s.phase is ss.Phase.DOCKED


# ── The swallow paths (pinned before the frame moved to C, T19b S7d) ─────────

def test_a_ship_reset_cannot_take_out_is_logged_and_the_rest_forgotten(
        world, monkeypatch, caplog):
    """reset() logs a shuttle whose ship it cannot take out (the
    logger's ERROR record, the exception attached) and forgets everything
    anyway. A real fault: _stop_warp's class read finds no class, before
    the ship's AI is dropped or it leaves its set."""
    import logging
    ss.tick(DT)
    s = ss.roster()[0]
    ship = s.ship
    assert ship is not None and ship.GetContainingSet() is _home()
    caplog.set_level(logging.ERROR, logger="engine.systems.shuttle_service")
    with monkeypatch.context() as m:
        m.setattr(warp_state, "WarpEngineSubsystem", None)
        ss.reset()
    recs = [r for r in caplog.records
            if r.name == "engine.systems.shuttle_service"]
    assert len(recs) == 1
    r = recs[0]
    assert r.levelno == logging.ERROR
    assert r.getMessage() == \
        "shuttles: taking SB12 Shuttle 1 out on reset failed"
    assert r.exc_info is not None and r.exc_info[0] is TypeError
    assert "is not a class" in str(r.exc_info[1])
    assert ship.GetContainingSet() is _home()      # the rest was skipped
    assert ss.roster() == [] and _h.shuttle_losses() == []


def test_a_shuttle_that_cannot_dock_while_parked_waits_a_dock_period(
        world, capsys):
    """_park: one line, then the shuttle docks; when the dock itself fails
    it is only marked DOCKED for DOCK_S (nothing else of the dock ran)."""
    class _Broken:
        def GetContainingSet(self):
            raise RuntimeError("gone")
    s = ss.roster()[0]
    sentinel = object()
    s.timer = 1e9
    s.ship = _Broken()
    s.phase = ss.Phase.DEPARTING
    s.leg = ss.Phase.DEPARTING
    s.ai = sentinel
    ss.tick(DT)
    out = capsys.readouterr().out
    assert out.count("[shuttles]") == 1
    assert "[shuttles] SB12 Shuttle 1 not launched: RuntimeError: gone" in out
    assert s.phase is ss.Phase.DOCKED and s.timer == ss.DOCK_S
    assert s.ai is sentinel and s.leg is ss.Phase.DEPARTING
    assert isinstance(s.ship, _Broken)
    s.ship = None


def test_a_battle_end_failing_for_one_shuttle_still_brings_the_rest_back(
        world, monkeypatch, capsys):
    """_battle_ended: each shuttle has its own try. One whose damage cannot
    be read is parked (docked, its ship kept); the next still comes back
    with its old ship discarded."""
    from engine.appc import subsystems
    qb, _calls = _fake_qb()
    ss.install(qb)
    _sim(65.0)
    a, b = ss.roster()[:2]
    assert a.ship is not None and b.ship is not None
    qb.StartSimulation2()
    old_a, old_b = a.ship, b.ship
    _halve_hull(old_a)
    _halve_hull(old_b)
    real = subsystems.iter_subsystems

    def iter_subsystems(ship):
        if ship is old_a:
            raise RuntimeError("no subsystems")
        return real(ship)
    monkeypatch.setattr(subsystems, "iter_subsystems", iter_subsystems)
    capsys.readouterr()
    qb.EndSimulation()
    out = capsys.readouterr().out
    assert out.count("[shuttles]") == 1
    assert "[shuttles] SB12 Shuttle 1 not launched: RuntimeError: " \
        "no subsystems" in out
    assert a.phase is ss.Phase.DOCKED and a.ship is old_a
    assert a.timer == ss.DOCK_S and old_a.GetContainingSet() is None
    assert b.phase is ss.Phase.DOCKED and b.ship is None
    assert old_b.GetContainingSet() is None


def test_a_base_exception_in_the_frame_propagates_out_of_tick(
        world, monkeypatch, capsys):
    """tick swallows Exception only (`except Exception`): a KeyboardInterrupt
    from the frame propagates, nothing printed."""
    def interrupt():
        raise KeyboardInterrupt
    monkeypatch.setattr(App, "Game_GetCurrentGame", interrupt)
    with pytest.raises(KeyboardInterrupt):
        ss.tick(DT)
    assert "[shuttles]" not in capsys.readouterr().out
    assert len(_h.shuttle_tick_errors()) == 0


def test_the_bay_owner_is_a_step_every_tick_and_binding_call_goes_through(
        world, monkeypatch):
    """The step "player_owns_bay" (args ()): each tick's call (C's) and the
    binding's reach the observer; its answer is the step's."""
    seen = []

    def spy(args, _orig):
        seen.append(args)
        return _orig(*args)
    shuttle_steps.observe(monkeypatch, "player_owns_bay", spy)
    ss.tick(DT)
    ss.tick(DT)
    assert seen == [(), ()]
    assert _h.shuttle_player_owns_bay() is False
    assert seen == [(), (), ()]
    shuttle_steps.intercept(monkeypatch, "player_owns_bay", lambda: "yes")
    assert _h.shuttle_player_owns_bay() == "yes"


def test_the_bay_mouth_distance_is_the_recorded_distance_bit_for_bit(world):
    """_player_owns_bay's mouth test is `(p.x - loc.x) ** 2 + ... <=
    _BAY_NEAR_GU * _BAY_NEAR_GU` with CPython's float ** (libm pow), left to
    right: points within an ulp of the edge, where ** 2 and x * x answer
    differently, as the deleted Python answered."""
    world.ClearAI()
    pSet = _home()
    mouth = pSet.GetObject(ss._ENTRY)
    loc = mouth.GetWorldLocation() if mouth is not None else \
        _h.shuttle_hardpoint_world(_starbase(), "Docking Entry Start")[0]
    lim = ss._BAY_NEAR_GU * ss._BAY_NEAR_GU
    r = random.Random(5)
    split = 0
    for _ in range(12000):
        dx = r.uniform(-ss._BAY_NEAR_GU, ss._BAY_NEAR_GU)
        span = math.sqrt(lim - dx * dx)
        dy = r.uniform(-span, span)
        dz = math.sqrt(max(lim - dx ** 2 - dy ** 2, 0.0))
        dz += r.randint(-3, 3) * math.ulp(dz)
        world.SetTranslate(App.TGPoint3(loc.x + dx, loc.y + dy, loc.z + dz))
        world.UpdateNodeOnly()
        p = world.GetWorldLocation()
        want = ((p.x - loc.x) ** 2 + (p.y - loc.y) ** 2 + (p.z - loc.z) ** 2
                <= lim)
        naive = ((p.x - loc.x) * (p.x - loc.x) + (p.y - loc.y) * (p.y - loc.y)
                 + (p.z - loc.z) * (p.z - loc.z) <= lim)
        split += want != naive
        assert _h.shuttle_player_owns_bay() is want, (p.x, p.y, p.z)
    assert split >= 5
