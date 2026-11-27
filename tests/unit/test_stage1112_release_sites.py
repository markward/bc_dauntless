"""Native App layer Stage 11+12 Task B1 (spec docs/superpowers/specs/
2026-11-20-native-app-stage11-12-design.md §5.2 B1, rulings 5 and 12):
the five environment stages -- the defensive cloak, the warp states, the
nebula tracker, the radiation driver and the tractor force -- run their
compute with the GIL released. Each binding gathers under the GIL into C++
values, makes ONE released_compute call around its library call, and
applies under the GIL (the effect-queue appends, the result objects).

Per site, on a small in-process scene (built as the test_stage4d_* files
build theirs; nothing here boots a mission):
- `test_<site>_compute_is_released`: the GIL probe armed, one binding call
  is one compute call at that site (and no other), made with the GIL
  released; its compute timer counts it;
- `test_<site>_throw_abandons_cleanly`: the probe throws inside the
  released region: RuntimeError reaches Python with the GIL held again,
  the effect queue and the stage's state are as before the call, no
  compute is left open, and the next call works.

The source half (each released lambda is one library call; the gather and
the apply stay outside it) is tests/unit/test_native_k1_holds_gil.py; the
library's warp-state loop is native/tests/combat/warp_in_step_test.cc
(WarpInStepAll).
"""
from tests.helpers import sub_members as _sm
from tests.helpers import state_probe
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random

import pytest

import App
import _dauntless_host as _h
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc.placement import PlacementObject
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import (CloakingSubsystem, HullSubsystem,
                                    PowerSubsystem, SensorSubsystem,
                                    ShieldSubsystem, WarpEngineSubsystem)

DT = 1.0 / 60.0

# host_bindings.cc ComputeSite, in enum order (the probe's index) -> its
# compute timer (compute_kernel; the frame profiler's COMPUTE_ROWS).
SITE_INDEX = {"cloak": 8, "warp_states": 9, "nebula": 10, "radiation": 11,
              "tractors": 12, "k4": 7}
SITE_TIMER = {"cloak": 7, "warp_states": 8, "nebula": 9, "radiation": 10,
              "tractors": 11, "k4": 4}

_KEEP = []


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_effect_take()
    for k in SITE_TIMER.values():
        _h.combat_compute_take(k)
    yield
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    _h.combat_effect_take()
    App.g_kSetManager._sets.clear()
    del _KEEP[:]


def _slot(obj):
    return handle_of(obj)


def _set(name):
    s = App.g_kSetManager.GetSet(name)
    if s is None:
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
    return s


def _hexes(p):
    return tuple(float(c).hex() for c in (p.x, p.y, p.z))


# ── The scenes: (call, state) -- one binding call, and the stage's state ────

def _cloak_scene(_mp):
    """Ship S in set A: an AI, a target, a working cloak, its hull at 30%
    (under the 35% threshold): the step hides it (CLOAK_BEGIN)."""
    target = ShipClass()
    s = ShipClass()
    s.SetName("S")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    hull.SetCondition(300.0)
    s.SetHull(hull)
    cloak = CloakingSubsystem("Cloak")
    cloak.SetMaxCondition(100.0)
    cloak.SetDisabledPercentage(0.5)
    cloak.SetCondition(100.0)
    s.SetCloakingSubsystem(cloak)
    s.SetAI(object())
    s.SetTarget(target)
    pset = _set("A")
    pset.AddObjectToSet(target, "T")
    pset.AddObjectToSet(s, "S")
    _KEEP.extend([target, s])
    effect_queue.boundary()

    def call():
        return _h.combat_defensive_cloak_step(DT, False)

    def state():
        return (_h.combat_defensive_cloak_state(_slot(s)),
                _sm.get(cloak, '_cloak_state'), float(_sm.get(cloak, '_transition_elapsed')).hex())

    def drive():
        from engine.appc import defensive_cloak
        defensive_cloak.tick_defensive_cloak(DT)
    return call, state, drive


def _warp_scene(_mp):
    """One ship in set A sliding onto a placement (test_stage4d_warp_state_
    step's _slide)."""
    s = ShipClass()
    s.SetName("slider")
    s.SetRadius(2.0)
    s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
    _set("A").AddObjectToSet(s, "slider")
    s.SetTranslateXYZ(-50.0, 20.0, 5.0)
    p = PlacementObject()
    p.SetTranslateXYZ(100.0, 0.0, 0.0)
    sub = s.GetWarpEngineSubsystem()
    sub.SetPlacement(p)
    sub.SetWarpState(WarpEngineSubsystem.WES_WARPING)
    sub.TransitionToState(WarpEngineSubsystem.WES_DEWARP_INITIATED)
    _KEEP.extend([s, p])

    def call():
        return _h.combat_warp_states_step(DT)

    def state():
        return (float(state_probe.read(sub, "_dewarp_drive").elapsed).hex(),
                float(state_probe.read(sub, "_transition_remaining")).hex(),
                _hexes(s.GetWorldLocation()))

    def drive():
        from engine.appc import warp_state
        warp_state.tick_warp_states(DT)
    return call, state, drive


def _nebula_scene(_mp):
    """Nebula N0 (radius 100 at the origin, armed), ship A inside it, ship B
    outside (test_stage4d_nebula_tracker's _two_ship_world)."""
    pset = App.SetClass_Create()
    n = App.MetaNebula_Create(0.5, 0.5, 0.5, 100.0, 1.0, "i.tga", "e.tga")
    n.AddNebulaSphere(0.0, 0.0, 0.0, 100.0)
    n.SetupDamage(0.0, 1600.0)
    pset.AddObjectToSet(n, "N0")
    ships = []
    for name, y in (("A", 0.0), ("B", 500.0)):
        s = ShipClass_Create(name)
        s.SetTranslateXYZ(0.0, y, 0.0)
        pset.AddObjectToSet(s, name)
        ships.append(s)
    _KEEP.extend([pset, n] + ships)

    def call():
        return _h.combat_nebula_step(pset, 1.0 / 16.0)

    def state():
        return tuple(_h.combat_nebula_inside_any(_slot(s)) for s in ships)

    from engine.appc.nebula_runtime import NebulaTracker
    tracker = NebulaTracker()

    def drive():
        tracker.update(pset, 1.0 / 16.0)
    return call, state, drive


REGION = "Vesuvi4"


def _radiation_scene(mp):
    """A mapped set (REGION) irradiated at 0.5 everywhere, ships A and B
    1000 GU from the star, shields up (test_stage4d_radiation_driver's
    _two_ship_world)."""
    from engine.systems import frames, region_hooks, resolve
    from engine.systems.profile import Profile, ProfileRow
    probe = App.SetClass_Create()
    probe.SetName(REGION)
    region_hooks.mark_mapped(probe)
    f = frames.frame_of(probe)
    m = resolve.map_of(f.key[1])
    star = next(b for b in m.bodies if b.orbits is None)
    anchor = tuple(f.anchor_gu)
    star = tuple(float(c) for c in star.position_gu)
    mp.setattr(m, "profile", Profile(rows=[ProfileRow(0.0, radiation=0.5)]))
    pset = App.SetClass_Create()
    pset.SetName(REGION)
    region_hooks.mark_mapped(pset)
    ships = []
    for name in ("A", "B"):
        s = ShipClass_Create(name)
        hull = HullSubsystem("Hull")
        hull.SetMaxCondition(10000.0)
        s.SetHull(hull)
        sh = ShieldSubsystem("Shield Generator")
        for face in range(ShieldSubsystem.NUM_SHIELDS):
            sh.SetMaxShields(face, 5000.0)
            sh.SetCurrentShields(face, 500.0)
        s.SetShieldSubsystem(sh)
        sh.TurnOn()
        s.SetPowerSubsystem(PowerSubsystem("Power"))
        sensor = SensorSubsystem("Sensors")
        sensor.SetBaseSensorRange(2000.0)
        s.SetSensorSubsystem(sensor)
        s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
        s.SetTranslateXYZ(star[0] + 1000.0 - anchor[0], star[1] - anchor[1],
                          star[2] - anchor[2])
        pset.AddObjectToSet(s, name)
        ships.append(s)
    _KEEP.extend([probe, pset] + ships)
    from engine.appc.radiation import RadiationDriver
    from engine.systems import profile
    driver = RadiationDriver(profile.sample_for_object, rng=random.Random(5))

    def call():
        return _h.combat_radiation_step(pset, 1.0 / 16.0, 0.5)

    def state():
        return (tuple(_h.combat_radiation_accumulators()),
                tuple(_h.combat_radiation_outages()),
                tuple(float(s.GetShieldSubsystem().GetCurrentShields(0)).hex()
                      for s in ships))

    def drive():
        driver.update(pset, 1.0 / 16.0)
    return call, state, drive


def _tractor_scene(mp):
    """test_native_tractor's world: the Vor'cha 30 GU ahead of the Galaxy,
    whose tractors grip it in PULL mode."""
    from engine.appc import weapon_subsystems as ws
    from tests.helpers.k0_fight import World
    w = World(mp, True, "release_sites_tractor")
    g, v = w.ships["Galaxy"], w.ships["Vorcha"]
    v.SetTranslateXYZ(0.0, 30.0, 0.0)
    tractors = g.GetTractorBeamSystem()
    tractors.TurnOn()
    tractors.SetMode(ws.TractorBeamSystem.TBS_PULL)
    tractors.StartFiring(v)
    assert any(tractors.GetWeapon(i).IsFiring()
               for i in range(tractors.GetNumWeapons()))
    _KEEP.append(w)
    handles = [_slot(g), _slot(v)]

    def call():
        return _h.combat_tractor_force_step(handles, DT)

    def state():
        return (_hexes(g.GetWorldLocation()), _hexes(v.GetWorldLocation()))

    def drive():
        # The motion stage's tractor step: it opens motion.tractors itself.
        from engine.appc import native_motion
        native_motion.tick_tractors(DT)
    return call, state, drive


SCENES = {"cloak": _cloak_scene, "warp_states": _warp_scene,
          "nebula": _nebula_scene, "radiation": _radiation_scene,
          "tractors": _tractor_scene}


@pytest.fixture
def scene(request, monkeypatch):
    site = request.param
    if site == "tractors":
        nc.reset()
    call, state, drive = SCENES[site](monkeypatch)
    yield site, call, state, drive
    if site == "tractors":
        for w in _KEEP:
            if hasattr(w, "close"):
                w.close()
        nc.reset()
        App.g_kModelPropertyManager.ClearLocalTemplates()


def _released(site, call):
    _h.combat_gil_probe_arm(True)
    try:
        call()
    finally:
        _h.combat_gil_probe_arm(False)
    return _h.combat_gil_probe_take()


def _check_released(site, call):
    i = SITE_INDEX[site]
    got = _released(site, call)
    assert got["released"][i] == got["calls"][i] > 0, got
    # One binding call: one compute, at this site only.
    assert got["calls"][i] == 1, got
    assert sum(got["calls"]) == 1, got
    assert got["released"] == got["calls"], got
    assert _h.combat_compute_take(SITE_TIMER[site])[1] == 1


def _check_throw(site, call, state):
    i = SITE_INDEX[site]
    size = _h.combat_effect_size()
    before = state()
    _h.combat_gil_probe_arm(True, throw_site=i)
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            call()
    finally:
        _h.combat_gil_probe_arm(False)
    got = _h.combat_gil_probe_take()
    assert got["thrown"] == 1, got
    assert got["released"][i] == got["calls"][i] == 1, got
    # The GIL is held again, no compute is open, nothing was written.
    assert _h.combat_gil_probe_check() == 1
    assert _h.combat_compute_depth() == 0
    assert _h.combat_effect_size() == size
    assert state() == before
    # The next call works: the stage steps.
    call()
    assert state() != before or _h.combat_effect_size() > size


def _params(site):
    return pytest.param(site, id=site)


@pytest.mark.parametrize("scene", [_params("cloak")], indirect=True)
def test_cloak_compute_is_released(scene):
    site, call, _state, _drive = scene
    _check_released(site, call)


@pytest.mark.parametrize("scene", [_params("cloak")], indirect=True)
def test_cloak_throw_abandons_cleanly(scene):
    _check_throw(*scene[:3])


@pytest.mark.parametrize("scene", [_params("warp_states")], indirect=True)
def test_warp_states_compute_is_released(scene):
    site, call, _state, _drive = scene
    _check_released(site, call)


@pytest.mark.parametrize("scene", [_params("warp_states")], indirect=True)
def test_warp_states_throw_abandons_cleanly(scene):
    _check_throw(*scene[:3])


@pytest.mark.parametrize("scene", [_params("nebula")], indirect=True)
def test_nebula_compute_is_released(scene):
    site, call, _state, _drive = scene
    _check_released(site, call)


@pytest.mark.parametrize("scene", [_params("nebula")], indirect=True)
def test_nebula_throw_abandons_cleanly(scene):
    _check_throw(*scene[:3])


@pytest.mark.parametrize("scene", [_params("radiation")], indirect=True)
def test_radiation_compute_is_released(scene):
    site, call, _state, _drive = scene
    _check_released(site, call)


@pytest.mark.parametrize("scene", [_params("radiation")], indirect=True)
def test_radiation_throw_abandons_cleanly(scene):
    _check_throw(*scene[:3])


@pytest.mark.parametrize("scene", [_params("tractors")], indirect=True)
def test_tractors_compute_is_released(scene):
    site, call, _state, _drive = scene
    _check_released(site, call)


@pytest.mark.parametrize("scene", [_params("tractors")], indirect=True)
def test_tractors_throw_abandons_cleanly(scene):
    _check_throw(*scene[:3])


def test_the_warp_refusals_keep_their_shape_and_handle_order():
    """combat_warp_states_step's result after the move into the library
    (warp_in_step_all): [(ship handle, reason, not-stock handle or -1)] in
    the roster's order -- here two row-less ships (refused, nothing of them
    written) around one that slides."""
    from tests.helpers.rowless import forget_row
    s, sub = [], []
    for name, x in (("a", -10.0), ("b", 0.0), ("c", 10.0)):
        ship = ShipClass()
        ship.SetName(name)
        ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp"))
        _set("A").AddObjectToSet(ship, name)
        ship.SetTranslateXYZ(x, 0.0, 0.0)
        p = PlacementObject()
        p.SetTranslateXYZ(x, 100.0, 0.0)
        w = ship.GetWarpEngineSubsystem()
        w.SetPlacement(p)
        w.SetWarpState(WarpEngineSubsystem.WES_WARPING)
        w.TransitionToState(WarpEngineSubsystem.WES_DEWARP_INITIATED)
        _KEEP.extend([ship, p])
        s.append(ship)
        sub.append(w)
    forget_row(s[0], s[2])
    refused = _h.combat_warp_states_step(DT)
    assert refused == [(-1, "no_row", -1), (-1, "no_row", -1)], refused
    assert float(state_probe.read(sub[1], "_dewarp_drive").elapsed) == DT


@pytest.mark.parametrize("scene", [_params(s) for s in sorted(SCENES)],
                         indirect=True)
def test_reset_drains_the_sites_compute_timer(scene):
    """The released compute counts into its site's timer whether the
    profiler is on or not; native_combat.reset (every test's) drains it,
    as it drains K0-K4's, so no test inherits another's count (the
    profiler-row tests assert every accumulator is empty after a fight)."""
    site, call, _state, _drive = scene
    call()
    nc.reset()
    assert _h.combat_compute_take(SITE_TIMER[site]) == (0.0, 0)


# ── The profiler rows (fix round 1: the controller's ruling on concern 1) ───

# Each site's driver and the profiler scope its stage runs under in the host
# (GameLoop.tick's gl.cloak / gl.warp_states, the motion stage's
# motion.tractors; the host runs the nebula and radiation stages straight
# under the frame's "sim" phase). The row is <site>.compute there, and
# <site>.compute@<scope> under any other scope.
HOME = {"cloak": "gl.cloak", "warp_states": "gl.warp_states",
        "nebula": None, "radiation": None, "tractors": None}
ROW = {"cloak": "cloak.compute", "warp_states": "warp_states.compute",
       "nebula": "nebula.compute", "radiation": "radiation.compute",
       "tractors": "tractors.compute"}
PARENT = {"cloak": "gl.cloak", "warp_states": "gl.warp_states",
          "nebula": "sim", "radiation": "sim", "tractors": "motion.tractors"}


def _profiled(drive, scope=None):
    from engine.core import frame_profiler as fp
    fp.set_enabled(True, native=False)
    try:
        fp.begin_frame()
        fp.mark("sim")
        if scope is None:
            drive()
        else:
            with fp.scope(scope):
                drive()
        fp.end_frame()
        return dict(fp.calls()), dict(fp.parents()), dict(fp._last_raw)
    finally:
        fp.set_enabled(False, native=False)
        fp.reset()


@pytest.mark.parametrize("scene", [_params(s) for s in sorted(SCENES)],
                         indirect=True)
def test_the_driver_records_its_compute_row(scene):
    """A driver call with the profiler on reports its site's compute as
    <site>.compute under its stage's scope (one call), and the timer is
    drained: nothing is left for the next call to carry."""
    site, _call, _state, drive = scene
    calls, parents, raw = _profiled(drive, HOME[site])
    row = ROW[site]
    assert calls.get(row) == 1, calls
    assert parents[row] == PARENT[site], parents
    assert 0.0 <= raw[row] <= raw[PARENT[site]], raw
    assert _h.combat_compute_take(SITE_TIMER[site]) == (0.0, 0)


@pytest.mark.parametrize("scene", [_params(s) for s in ("cloak",
                                                        "warp_states")],
                         indirect=True)
def test_a_driver_under_another_scope_reports_apart(scene):
    """Run under a scope that is not its stage's, the row is
    <site>.compute@<scope>, so no row has two parents."""
    site, _call, _state, drive = scene
    calls, parents, _raw = _profiled(drive, "elsewhere")
    row = "%s@elsewhere" % ROW[site]
    assert calls.get(row) == 1, calls
    assert parents[row] == "elsewhere", parents
    assert ROW[site] not in calls, calls


@pytest.mark.parametrize("scene", [_params(s) for s in sorted(SCENES)],
                         indirect=True)
def test_the_driver_drains_its_timer_with_the_profiler_off(scene):
    """The take runs whether the profiler is on or not (as kernel M's and
    the subsystem walk's), so the accumulator never grows in play."""
    site, _call, _state, drive = scene
    drive()
    assert _h.combat_compute_take(SITE_TIMER[site]) == (0.0, 0)


@pytest.mark.parametrize("scene", [_params(s) for s in sorted(SCENES)],
                         indirect=True)
def test_a_throw_in_the_drivers_compute_still_drains(scene):
    """A probe throw inside the released compute: the driver's take runs
    on the way out (the span counted the call), so nothing is carried."""
    site, _call, _state, drive = scene
    _h.combat_gil_probe_arm(True, throw_site=SITE_INDEX[site])
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            drive()
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
    assert _h.combat_compute_take(SITE_TIMER[site]) == (0.0, 0)


# ── Task B2 (spec 2026-11-20 §5.2 B2): the step scan reads the Ships
# roster, and K4's compute is released ─────────────────────────────

def test_step_scan_order_is_iter_ships():
    """The step scan takes no list: it reads the Ships roster
    (engine.appc.ship_iter.iter_ships' order: every set in order, each set's
    members in order, rocks included) and keeps each member with a row, at
    its roster index. A row-less member (forget_row) is left out of the
    scan (no_row, counted) but stays in the scan's list, as iter_ships
    lists it."""
    from engine.appc.ship_iter import iter_ships
    from engine.rocks.rock import RockClass_Create
    from tests.helpers.rowless import forget_row
    a, b = _set("A"), _set("B")
    s1 = ShipClass_Create("S1")
    a.AddObjectToSet(s1, "S1")
    rock = RockClass_Create(2.0, name="Rock", hull=1.0e6, mass=100.0)
    a.AddObjectToSet(rock, "Rock")
    ghost = ShipClass_Create("Ghost")
    a.AddObjectToSet(ghost, "Ghost")
    s2 = ShipClass_Create("S2")
    b.AddObjectToSet(s2, "S2")
    _KEEP.extend([s1, rock, ghost, s2])
    forget_row(ghost)
    roster = list(iter_ships())
    assert [id(s) for s in roster] == [id(s) for s in (s1, rock, ghost, s2)]
    nc.clear_step()
    _h.combat_step_reset_counts()
    try:
        st = nc.step_scan()
        d = _h.combat_step_dump()
        assert [id(s) for s in st.ships] == [id(s) for s in roster]
        want = [(nc._h.handle_of(s), i) for i, s in enumerate(roster)
                if nc._h.handle_of(s) is not None]
        assert list(zip(d["ships"], d["index"])) == want
        assert len(want) == 3
        assert _h.combat_step_counts()["scan_excluded"]["no_row"] == 1
    finally:
        nc.clear_step()


def _k4_scene():
    """A player and three ships in set A, the step scanned (the tick's
    roster read); (call, state): one K4 binding call over the scan, and the
    kernel's run count (written after the compute, under the GIL)."""
    pset = _set("A")
    ships = []
    for i, (name, r) in enumerate((("P", 1.0), ("B", 3.0), ("C", 2.0),
                                   ("D", 0.5))):
        s = ShipClass_Create(name)
        s.SetRadius(r)
        s.SetTranslateXYZ(float(10 * i), 0.0, 0.0)
        pset.AddObjectToSet(s, name)
        ships.append(s)
    _KEEP.extend(ships)
    nc.clear_step()
    nc.step_scan()
    player = nc._h.handle_of(ships[0])

    def call():
        return _h.combat_k4_eligible(player, 3, 1.0, 1.0)

    def state():
        return (_h.combat_k4_counts()["k4_runs"], _h.combat_step_serial())
    return ships, call, state


def test_k4_compute_is_released():
    """K4's binding makes ONE released_compute call (site K4, timer 4)
    around the kernel: the GIL probe counts it released."""
    _ships, call, _state = _k4_scene()
    try:
        _check_released("k4", call)
        idx, fresh = call()
        assert fresh is None and len(idx) == 2, (idx, fresh)
    finally:
        nc.clear_step()


def test_k4_throw_abandons_cleanly():
    """A probe throw inside K4's released compute: RuntimeError with the
    GIL held again, no compute open, the kernel's count and the scan as
    before; the next call decides."""
    _ships, call, state = _k4_scene()
    try:
        _check_throw("k4", call, state)
    finally:
        nc.clear_step()


def test_a_throw_in_k4s_compute_still_drains():
    """k4_update takes K4's timer on the way out of a throw too (the B1
    drivers' rule), so nothing is carried into the next call's row."""
    ships, _call, _state = _k4_scene()
    _h.combat_compute_take(4)
    _h.combat_gil_probe_arm(True, throw_site=SITE_INDEX["k4"])
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            nc.k4_update(ships[0], ships)
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        nc.clear_step()
    assert _h.combat_compute_take(4) == (0.0, 0)


# ── Task B3: the proximity report (spec §5.2 B3) ────────────────────────────
# The proximity pass (planet.evaluate_proximity_checks, one C entry) asks
# the transform store which rows could fire with the GIL released: ONE
# released_compute (site ProxReport, timer 13) per report, i.e. one per
# pass plus one per row whose handler may have run (the rest re-tested).
# Its driver is GameLoop.tick's proximity stage, loop._proximity_pass,
# under gl.proximity.

PROX_SITE = 14          # ComputeSite::ProxReport, the probe's index
PROX_TIMER = 13         # compute_kernel(ProxReport): prox.compute


@pytest.fixture
def prox(monkeypatch):
    """Set P: A anchors a check (radius 10) watching B (5 away: inside,
    fires every pass) and C (500 away: quiet). The pass's reports are
    logged through its test-only observer; the events are kept."""
    from engine.appc import proximity_table
    from engine.appc.ai import ProximityCheck_Create
    from engine.appc.objects import ObjectClass
    fired = []
    monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                        lambda evt: fired.append(evt)
                        if hasattr(evt, "GetProximityCheck") else None)
    s = _set("P")
    a, b, c = ObjectClass(), ObjectClass(), ObjectClass()
    b.SetTranslateXYZ(5.0, 0.0, 0.0)
    c.SetTranslateXYZ(500.0, 0.0, 0.0)
    for o, n in ((a, "A"), (b, "B"), (c, "C")):
        s.AddObjectToSet(o, n)
    chk = ProximityCheck_Create(900)
    chk.SetRadius(10.0)
    s.GetProximityManager().AddObject(chk)
    a.AttachObject(chk)
    chk.AddObjectToCheckList(b, 0)
    chk.AddObjectToCheckList(c, 0)
    _KEEP.extend([a, b, c, chk])
    reports = []
    proximity_table.install_pass(
        observe=lambda start, rows: reports.append((start, rows)))
    from engine.appc import planet
    planet.evaluate_proximity_checks()          # builds the table
    del reports[:], fired[:]
    _h.combat_compute_take(PROX_TIMER)
    try:
        yield reports, fired
    finally:
        proximity_table.install_pass()
        proximity_table.reset()
        _h.combat_compute_take(PROX_TIMER)


def test_prox_report_is_released(prox):
    """Each report of a pass is one released_compute call at ProxReport
    (and no other site), made with the GIL released; its compute timer
    counts each. Here: the first report (B's row), B fires, the rest is
    re-tested (a second report)."""
    from engine.appc import planet
    reports, fired = prox
    got = _released("prox_report", planet.evaluate_proximity_checks)
    assert reports == [(0, (0,)), (1, ())], reports
    assert len(fired) == 1
    assert got["calls"][PROX_SITE] == got["released"][PROX_SITE] == 2, got
    assert sum(got["calls"]) == 2, got
    assert got["released"] == got["calls"], got
    assert _h.combat_compute_take(PROX_TIMER)[1] == 2


def test_prox_report_throw_abandons_cleanly(prox):
    """A probe throw inside the released report: RuntimeError reaches
    Python with the GIL held again, no compute is open, no row ran; the
    table is kept and the next pass runs it."""
    from engine.appc import planet, proximity_table
    reports, fired = prox
    held = proximity_table.reusable_table()
    assert held is not None
    _h.combat_gil_probe_arm(True, throw_site=PROX_SITE)
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            planet.evaluate_proximity_checks()
    finally:
        _h.combat_gil_probe_arm(False)
    got = _h.combat_gil_probe_take()
    assert got["thrown"] == 1, got
    assert got["released"][PROX_SITE] == got["calls"][PROX_SITE] == 1, got
    assert _h.combat_gil_probe_check() == 1
    assert _h.combat_compute_depth() == 0
    assert fired == [] and reports == []
    assert proximity_table.reusable_table() == held
    planet.evaluate_proximity_checks()
    assert len(fired) == 1


def test_the_proximity_driver_records_its_compute_row(prox):
    """GameLoop's proximity stage (loop._proximity_pass) with the profiler
    on reports the pass's released reports as prox.compute under
    gl.proximity (two calls here), and the timer is drained."""
    from engine.core import loop
    calls, parents, raw = _profiled(loop._proximity_pass, "gl.proximity")
    assert calls.get("prox.compute") == 2, calls
    assert parents["prox.compute"] == "gl.proximity", parents
    assert 0.0 <= raw["prox.compute"] <= raw["gl.proximity"], raw
    assert _h.combat_compute_take(PROX_TIMER) == (0.0, 0)


def test_the_proximity_driver_drains_with_the_profiler_off(prox):
    from engine.core import loop
    loop._proximity_pass()
    assert _h.combat_compute_take(PROX_TIMER) == (0.0, 0)


def test_a_throw_in_the_proximity_report_still_drains(prox):
    from engine.core import loop
    _h.combat_gil_probe_arm(True, throw_site=PROX_SITE)
    try:
        with pytest.raises(RuntimeError, match="thrown in compute"):
            loop._proximity_pass()
    finally:
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
    assert _h.combat_compute_take(PROX_TIMER) == (0.0, 0)
