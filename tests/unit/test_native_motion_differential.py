"""Kernel M driving the motion stage against the Python stage, on random
scripted ships (native motion phase 2, Task 5).

40 seeds x 180 ticks: 10 asset-free ships in one set -- nine with an impulse
engine of 3 pods (as test_impulse_degradation_motion._galaxy) and one bare
ship (no engine). Every tick a few random beats hit random ships: SetSpeed
in both frames (negative, above the cap, one NaN per seed),
SetTargetAngularVelocityDirect, CompleteStop, `_speed_setpoint = None`, a pod's
SetCondition and SetDisabledPercentage, the engine's TurnOff / TurnOn and
SetPowerPercentageWanted, SetStatic, SetStationary, SetVelocity and
SetAngularVelocity in both spaces, a pod's and the engine's `_radiation_out`,
SetDying, the current player moved between ships, and the motion law's own
inputs: SetTargetAngularVelocityFraction (the keyboard turn) and the stored
turn goals kernel M steers itself (ShipClass._steer_turn_goal):
TurnTowardLocation (a random point, and one exactly astern: the about-face),
TurnTowardOrientation (a roll constraint), and TurnDirectionsToDirections
with and without secondaries. Ships sit both near the
origin (where a mis-ordered product in the translate survives the add) and
thousands of GU out; rates are large and small, and the stage's dt is long or
short, tick by tick, all in the same scene.

Each seed runs fresh with kernel M, then with the frozen oracle installed
(tests/helpers/oracle_motion.py, native App layer Stage 3c: the stage all in
Python); the per-tick golden_fight._pose_rows + motion_fight.motion_rows,
plus each ship's `_motion_vel`, commanded `_acceleration`, angular setpoint
and whether its turn goal still owns it, must be equal, and the native arm
hands no row to Python and refuses none.
"""
import gc
import random
import weakref

import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine import host_loop  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import native_motion  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.appc.ships import ShipClass, ShipClass_Create  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers import golden_fight, motion_fight  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402
from tests.helpers import sub_members as _sm

SEEDS = range(20261104, 20261104 + 40)
TICKS = 180
SHIPS = 10
MODEL, WORLD = 0, 1
POD_MAX_CONDITION = 2600.0
#: The stage's dt, drawn per tick: the loop's own, a long hitch, tiny.
DTS = (1.0 / 60.0, 1.0 / 60.0, 1.0 / 60.0, 1.0 / 30.0, 0.25, 0.7,
       1.0 / 240.0)


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def _galaxy(name):
    ship = ShipClass_Create(name)
    ies = ship.GetImpulseEngineSubsystem()
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    for i in range(3):
        pod = ShipSubsystem("pod%d" % i)
        pod.SetMaxCondition(POD_MAX_CONDITION)
        ies.AddChildSubsystem(pod)
    return ship


def _vec(rng, scale):
    return TGPoint3(rng.uniform(-scale, scale), rng.uniform(-scale, scale),
                    rng.uniform(-scale, scale))


def _position(rng, i):
    """Half the ships near the origin, half thousands of GU out."""
    if i % 2 == 0:
        return _vec(rng, 0.05)
    return _vec(rng, 6000.0)


def _build(rng):
    pSet = App.SetClass_Create()
    pSet.SetName("Diff")
    App.g_kSetManager._sets["Diff"] = pSet
    ships = []
    for i in range(SHIPS):
        name = "D%d" % i
        if i == SHIPS - 1:
            ship = ShipClass()
            ship.SetName(name)
        else:
            ship = _galaxy(name)
        p = _position(rng, i)
        ship.SetTranslateXYZ(p.x, p.y, p.z)
        R = TGMatrix3()
        R.MakeRotation(rng.uniform(-3.0, 3.0), _unit(rng))
        ship.SetMatrixRotation(R)
        pSet.AddObjectToSet(ship, name)
        ships.append(ship)
    App.Game_SetCurrentPlayer(ships[rng.randrange(SHIPS)])
    return ships


def _unit(rng):
    v = _vec(rng, 1.0)
    v.Unitize()
    return v


def _speed(rng, nan_left):
    r = rng.random()
    if nan_left[0] and r < 0.01:
        nan_left[0] = False
        return float("nan")
    if r < 0.2:
        return rng.uniform(-8.0, 0.0)           # reverse, past the cap too
    if r < 0.35:
        return rng.uniform(6.3, 40.0)           # above the cap
    if r < 0.4:
        return 0.0
    return rng.uniform(0.0, 6.3)


def _rate(rng):
    """Small or large: a large one under a long dt spins far."""
    return _vec(rng, rng.choice((0.02, 0.3, 3.0)))


def _pods(ship):
    ies = ship.GetImpulseEngineSubsystem()
    if ies is None:
        return []
    return [ies.GetChildSubsystem(i)
            for i in range(ies.GetNumChildSubsystems())]


def _beat(rng, ships, nan_left):
    ship = rng.choice(ships)
    ies = ship.GetImpulseEngineSubsystem()
    pods = _pods(ship)
    op = rng.randrange(25)
    if op in (0, 1, 2):
        ship.SetSpeed(_speed(rng, nan_left), _vec(rng, 2.0),
                      rng.choice((MODEL, WORLD)))
    elif op in (3, 4):
        ship.SetTargetAngularVelocityDirect(_rate(rng))
    elif op == 5:
        ship.CompleteStop()
    elif op == 6:
        ship_members.put(ship, _speed_setpoint=None)
    elif op == 7 and pods:
        pod = rng.choice(pods)
        pod.SetCondition(rng.choice((0.0, POD_MAX_CONDITION,
                                     rng.uniform(0.0, POD_MAX_CONDITION))))
    elif op == 8 and pods:
        rng.choice(pods).SetDisabledPercentage(rng.uniform(0.0, 1.0))
    elif op == 9 and ies is not None:
        if rng.random() < 0.5:
            ies.TurnOff()
        else:
            ies.TurnOn()
    elif op == 10 and ies is not None:
        ies.SetPowerPercentageWanted(rng.uniform(0.0, 1.25))
    elif op == 11:
        ship.SetStatic(1 if rng.random() < 0.3 else 0)
    elif op == 12:
        ship.SetStationary(1 if rng.random() < 0.3 else 0)
    elif op == 13:
        ship.SetVelocity(_vec(rng, rng.choice((0.1, 5.0, 60.0))))
    elif op == 14:
        ship.SetAngularVelocity(_rate(rng), rng.choice((MODEL, WORLD)))
    elif op == 15 and pods:
        _sm.put(rng.choice(pods), _radiation_out=rng.random() < 0.5)
    elif op == 16 and ies is not None:
        _sm.put(ies, _radiation_out=rng.random() < 0.3)
    elif op == 17:
        ship.SetDying(1 if rng.random() < 0.2 else 0)
    elif op == 18:
        App.Game_SetCurrentPlayer(rng.choice(ships))
    elif op == 19:
        frac = _unit(rng)
        k = rng.uniform(0.0, 1.0)
        ship.SetTargetAngularVelocityFraction(
            TGPoint3(frac.x * k, frac.y * k, frac.z * k))
    elif op == 20:
        ship.TurnTowardLocation(_vec(rng, 6000.0))
    elif op == 21:
        # Exactly astern: the about-face (the collinear-opposite branch).
        R = ship.GetWorldRotation()
        f, p = R.GetCol(1), ship.GetWorldLocation()
        d = rng.uniform(5.0, 500.0)
        ship.TurnTowardLocation(TGPoint3(p.x - f.x * d, p.y - f.y * d,
                                         p.z - f.z * d))
    elif op == 22:
        ship.TurnTowardOrientation(_unit(rng), _unit(rng))
    elif op == 23:
        ship.TurnDirectionsToDirections(_unit(rng), _unit(rng))
    elif op == 24:
        ship.TurnDirectionsToDirections(_unit(rng), _unit(rng),
                                        _vec(rng, 1.0), _vec(rng, 1.0))


def _drop_scene(refs):
    """Drop a run's scene as a mission swap does
    (engine.host_loop.reset_mission_state, then reset_sdk_globals'
    SetManager.DeleteAllSets, which releases every object of every set:
    Stage 4c fixes Task 4), collect it, drain its rows' frees (as the game's tick boundary
    does), and assert every ship of it was freed: never nc.reset(). Stage
    3c needed nc.reset() here (an iids pin or an undelivered effect kept
    every ship alive); since Stage 4c fixes §2 the scene goes with what
    held it, and the 80 scenes of the seeds are not left to the teardown
    (over PENDING_FREES_WARN pending row frees, "mirror frees pending")."""
    host_loop.reset_mission_state(None)
    App.g_kSetManager.DeleteAllSets()
    host_loop.release_previous_game()   # the dev loader's next step
    gc.collect()
    nc.drain()
    gc.collect()
    assert [r().GetName() for r in refs if r() is not None] == []
    assert nc.pending_frees() == []


def _run(seed, oracle):
    with pytest.MonkeyPatch.context() as mp:
        if oracle:
            oracle_motion.install(mp)
        App.g_kSetManager._sets.clear()
        _set_current_game(None)
        rng = random.Random(seed)
        ships = _build(rng)
        nm.reset()
        nan_left = [True]
        rows = []
        for _t in range(TICKS):
            for _ in range(rng.randrange(4)):
                _beat(rng, ships, nan_left)
            native_motion.tick_all_ship_motion(rng.choice(DTS))
            rows.append(golden_fight._pose_rows(ships)
                        + motion_fight.motion_rows(ships) + _law_rows(ships))
        counts = nm.counts()
        refs = [weakref.ref(s) for s in ships]
        del ships
    _drop_scene(refs)
    return rows, counts


def _hexes(t):
    return None if t is None else tuple(float(v).hex() for v in t)


def _point(p):
    return None if p is None else _hexes((p.x, p.y, p.z))


def _law_rows(ships):
    """The motion law's state the motion rows do not carry: the velocity
    vector, the commanded acceleration, the angular setpoint, and whether
    the stored turn goal still owns it (the row bit
    ``_turn_goal_owns_setpoint``, Python's former ``goal[1] is setpoint``).
    Read through the descriptors: the row owns them (Stage 3c)."""
    rows = []
    for s in ships:
        av = ship_members.get(s, "_target_angular_velocity_setpoint")
        goal = ship_members.get(s, "_turn_goal")
        rows.append(["law", s.GetName(), _hexes(ship_members.get(s, '_motion_vel')),
                     _hexes(ship_members.get(s, '_acceleration')), _point(av),
                     goal is not None,
                     goal is not None and av is not None
                     and ship_members.get(s, "_turn_goal_owns_setpoint")])
    return rows


def _trace(rows):
    """A run's per-tick rows as a vector trace."""
    trace = fv.Trace()
    trace.per_tick("rows", rows)
    return trace


def _hold(case, native, python):
    """Hold the native run's rows to the recorded Python stage's (case
    `case` of tests/fixtures/motion_kernel_vectors.json.gz, per-tick
    digests); `python` (the oracle arm's rows) only at record time."""
    bv.hold("motion_kernel", case, lambda: _trace(native),
            None if python is None else (lambda: _trace(python)),
            digested=True)


def test_native_equals_python_on_random_scripted_ships():
    totals = {"native_calls": 0, "motion_warp_rows": 0, "steered": 0}
    recording = bv.recording("motion_kernel")
    for seed in SEEDS:
        native, counts = _run(seed, False)
        python = None
        if recording:
            python, p_counts = _run(seed, True)
            assert p_counts["native_calls"] == 0
        _hold(bv.case_name("seed%d" % seed), native, python)
        assert not any(counts["motion_refusals"].values()), (seed, counts)
        # One call a tick: nothing stopped the walk.
        assert counts["native_calls"] == TICKS, (seed, counts)
        totals["native_calls"] += counts["native_calls"]
        totals["motion_warp_rows"] += counts["motion_warp_rows"]
        # Ship-ticks a turn goal owned the setpoint at the end of.
        totals["steered"] += sum(1 for tick in native for r in tick
                                 if r[0] == "law" and r[-1])
    print("differential:", len(SEEDS), "seeds x", TICKS, "ticks x", SHIPS,
          "ships;", totals)
    # Kernel M steered the turn goals itself: none was refused (no refusal
    # of any reason, above; the turn_goal reason is gone since Stage 7c),
    # and plenty were steered.
    assert totals["steered"] > 0


# ── A warp row mid-set (Stage 3c Task 7, Review Focus 2) ─────────────────────

WARP_SEED = 20261114
WARP_TICKS = 120


_WARP_HANDLER = __name__ + "._on_warp_end"


def _retarget(ship):
    """A real AI warp (InSystemWarp) at a setless target 13 GU along the
    nose, 10 GU standoff: it arrives at its first tick."""
    f = ship.GetWorldRotation().GetCol(1)
    p = ship.GetWorldLocation()
    t = _warp_step.target
    t.SetTranslateXYZ(p.x + f.x * 13.0, p.y + f.y * 13.0, p.z + f.z * 13.0)
    ship.StopInSystemWarp()             # the latch: one warp a cycle
    assert ship.InSystemWarp(t, 10.0) == 1


def _on_warp_end(_dest, event):
    """W1's flight ended (its arrival, inside the motion walk: the native
    flight's END post, ET_IN_SYSTEM_WARP False). The SDK-shaped handler
    writes the NEXT ship of the set (which the native walk must read after
    this row); on call 7 it takes the LAST ship out of the set (still
    stepped this tick: the set was snapshotted when the stage reached it)
    and on call 9 puts it back; then it RETARGETS the warping ship (a new
    flight, begun inside the post: the re-entrancy of spec Review Focus 4)."""
    if event.GetBool():
        return
    ship = App.ShipClass_Cast(event.GetDestination())
    if ship is not _warp_step.ships[1]:
        return
    _warp_step.calls += 1
    pSet = ship.GetContainingSet()
    last = _warp_step.ships[3]
    if _warp_step.calls == 7:
        pSet.RemoveObjectFromSet("W3")
    elif _warp_step.calls == 9:
        pSet.AddObjectToSet(last, "W3")
    nxt = _warp_step.ships[2]
    nxt.SetSpeed(1.0 + (_warp_step.calls % 5), TGPoint3(0.0, 1.0, 0.0),
                 MODEL)
    _retarget(ship)


class _warp_step:
    calls = 0
    ships = None
    target = None


def _run_warp(oracle):
    with pytest.MonkeyPatch.context() as mp:
        if oracle:
            oracle_motion.install(mp)
        App.g_kSetManager._sets.clear()
        _set_current_game(None)
        rng = random.Random(WARP_SEED)
        pSet = App.SetClass_Create()
        pSet.SetName("Warp")
        App.g_kSetManager._sets["Warp"] = pSet
        ships = []
        for i in range(4):
            ship = _galaxy("W%d" % i)
            p = _position(rng, i)
            ship.SetTranslateXYZ(p.x, p.y, p.z)
            pSet.AddObjectToSet(ship, "W%d" % i)
            ship.SetSpeed(_speed(rng, [False]), _vec(rng, 2.0), MODEL)
            ship.SetTargetAngularVelocityDirect(_rate(rng))
            ships.append(ship)
        _warp_step.calls = 0
        _warp_step.ships = ships
        _warp_step.target = App.ShipClass_Create("Mark")
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _WARP_HANDLER)
        try:
            _retarget(ships[1])
            nm.reset()
            nan_left = [False]
            rows = []
            for _t in range(WARP_TICKS):
                for _ in range(rng.randrange(3)):
                    _beat(rng, [ships[0], ships[2], ships[3]], nan_left)
                native_motion.tick_all_ship_motion(rng.choice(DTS))
                rows.append(golden_fight._pose_rows(ships)
                            + motion_fight.motion_rows(ships) + _law_rows(ships))
        finally:
            App.g_kEventManager.RemoveBroadcastHandler(
                App.ET_IN_SYSTEM_WARP, App.g_kEventManager, _WARP_HANDLER)
        counts = nm.counts()
        refs = [weakref.ref(s) for s in ships]
        # This test's own holds on the scene: the handler's list, its
        # target and the build loop's locals.
        _warp_step.ships = None
        _warp_step.target = None
        del ships, ship, pSet
    _drop_scene(refs)
    return rows, counts


def test_warp_row_mid_set():
    """Ship 2 of 4 in one set flies an in-system warp that arrives every
    tick: the walk stops there and flies it natively, its END post's
    handler writing the next ship, taking the last one out and back, and
    retargeting the warping ship; the walk then resumes on a re-read of the
    set's tail, so ships 3 and 4 (and every other field) are bit-equal to
    the oracle arm's (which flies the same native flight), every tick."""
    native, counts = _run_warp(False)
    python = None
    if bv.recording("motion_kernel"):
        python, p_counts = _run_warp(True)
        assert p_counts["native_calls"] == 0
    _hold(bv.case_name(), native, python)
    assert counts["motion_warp_rows"] == WARP_TICKS, counts
    assert counts["native_calls"] == 2 * WARP_TICKS, counts
    assert not any(counts["motion_refusals"].values()), counts
