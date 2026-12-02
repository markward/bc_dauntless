"""The kernels compute with the GIL released (kernels off the lock, Task 3;
spec docs/superpowers/specs/2026-11-03-kernels-off-the-lock-design.md goal 3,
plan Review Focus 3).

host_bindings_shared.h's released_compute releases the GIL around exactly each
compute call -- K0-K3's next(), K3's apply_hits (the native damage of its
hits), kernel M's motion step (native motion phase 2: the fight runs the
motion stage too), the subsystem stage's walk (native App layer Stage
3d, Task 5) and the environment stages (native App layer Stage 11+12 Task
B1: the defensive cloak, the warp states, the nebula tracker, the
radiation driver, the tractor force; the fight runs them too) -- and its
source guard is
tests/unit/test_native_k1_holds_gil.py. This
file is the behavioural half, through the test-only GIL probe
(combat_gil_probe_*): armed, each released compute call records whether
PyGILState_Check() read 0 inside it, and can be made to throw from inside
the released region.

- In a headless fight every compute call of every site ran with the GIL
  released, and the probe counted nothing while unarmed.
- A throw inside compute (GIL released) re-acquires the GIL as it unwinds:
  the driver abandons its session as for any other exception, the exception
  reaches the caller, and the fight carries on with nothing left open,
  pending or failing the mirror audit.
- apply_hits' compute is K3's: the k3.compute row counts it.
"""
from tests.helpers import sub_members as _sm
import random
import threading

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine import host_loop
from engine.appc import effect_queue
from engine.appc import collisions
from engine.appc import defensive_cloak
from engine.appc import native_combat as nc
from engine.appc import native_motion
from engine.appc import warp_state
from engine.appc.ship_iter import iter_ships
from engine.core import frame_profiler as fp
from engine.core import loop as game_loop
from engine.core.loop import TICK_DELTA
from tests.helpers import bc_assets

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k0_next"),
    reason="native combat bindings not built")

# The probe's sites (host_bindings_shared.h ComputeSite), in order; "motion" is
# kernel M's (native motion phase 2), driven by the motion stage;
# "subsystems" the subsystem stage's walk (Stage 3d, Task 5); from "k4" on
# the sites native App layer Stage 11+12 releases (Task A1 named them).
SITES = ("k0", "k1", "k2", "k3", "k3_hits", "motion", "subsystems",
         "k4", "cloak", "warp_states", "nebula", "radiation", "tractors",
         "collisions", "prox_report")
K0, K1, K2, K3, K3_HITS, MOTION, SUBSYSTEMS = range(7)
(K4, CLOAK, WARP_STATES, NEBULA, RADIATION, TRACTORS, COLLISIONS,
 PROX_REPORT) = range(7, 15)
# The sites with a released compute today, which this fight reaches. The
# Stage 11+12 tasks that release a site add it here (B1-B3, C1).
LIVE = SITES[:7] + ("k4", "cloak", "warp_states", "nebula", "radiation",
                    "tractors", "collisions", "prox_report")
LIVE_SITES = tuple(SITES.index(name) for name in LIVE)
# Each live site's binding, whose Python-level calls are its compute calls
# (K1: none since Stage 5b; counted by its sessions instead).
SITE_BINDING = {
    "k0": "combat_k0_next", "k1": "combat_k1_next",
    "k2": "combat_k2_next", "k3": "combat_k3_next",
    "k3_hits": "combat_k3_apply_hits", "motion": "combat_motion_step",
    "subsystems": "combat_subsys_run",
    "k4": "combat_k4_eligible",
    "cloak": "combat_defensive_cloak_step",
    "warp_states": "combat_warp_states_step",
    "nebula": "combat_nebula_step", "radiation": "combat_radiation_step",
    "tractors": "combat_tractor_force_step",
    # The collision step (Task C1): begin's snapshot and each segment of
    # the walk are released. Since Task C4 the segments are taken in C by
    # collisions_run (one per stop, and the tail), so its compute calls are
    # the begins, the runs and the stops
    # (test_every_compute_call_runs_with_the_gil_released).
    "collisions": "collisions_run",
    # The proximity pass (Task B3): one released compute per REPORT, i.e.
    # per pass plus one per row whose handler may have run, so its count is
    # the reports its test-only observer sees, not its binding's calls
    # (test_every_compute_call_runs_with_the_gil_released).
    "prox_report": "proximity_pass"}
RADIUS = 4.0


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    yield
    _h.combat_gil_probe_arm(False)
    _h.combat_gil_probe_take()
    fp.set_enabled(False, native=False)
    fp.reset()
    nc.reset()


class _Fight:
    """combat_stress with the native switch on (the K1 differential's
    scene), its op stream, and the host's per-tick drive."""

    def __init__(self, mp):
        from tests.helpers import k1_fight as k1d
        self.k1d = k1d
        self.scene = k1d._Scene(mp, k1d.ON)
        self.rng = random.Random(k1d.SEED)
        # Headless ships have radius 0, so no torpedo could touch one (the
        # K3 differential's note): a nominal hull, so K3 hits land and
        # apply_hits computes.
        for s in self.scene.ships:
            s.SetRadius(RADIUS)
        # The environment stages (Stage 11+12 Task B1), as the host builds
        # them (host_loop: the radiation driver listens to the tracker).
        from engine.appc.nebula_runtime import NebulaTracker
        from engine.appc.radiation import RadiationDriver
        from engine.systems import profile as _profile
        self.nebula = NebulaTracker()
        self.radiation = RadiationDriver(_profile.sample_for_object)
        self.nebula.env_listeners.append(self.radiation.on_local_event)
        self.set = self.scene.player.GetContainingSet()

    def tick(self):
        """One frame of one tick. An exception (the probe's throw) still
        reaches the boundary, as the host's next frame would."""
        try:
            for _ in range(self.rng.randint(0, 2)):
                self.scene.op(self.rng, self.k1d.OPS)
            App.g_kTimerManager._time += TICK_DELTA
            # GameLoop.tick's order: the cloak before the AI window, the
            # warp states before motion (whose last stage is the tractor
            # force), then the subsystems.
            defensive_cloak.tick_defensive_cloak(TICK_DELTA)
            # GameLoop.tick's proximity stage (Task B3: its reports are
            # released), between the AI window and the warp states.
            game_loop._proximity_pass()
            warp_state.tick_warp_states(TICK_DELTA)
            native_motion.tick_all_ship_motion(TICK_DELTA)
            game_loop._update_ship_subsystems()
            ships = list(iter_ships())
            with host_loop._combat_effect_scope():
                host_loop._advance_weapons(ships, TICK_DELTA)
                host_loop._advance_combat(ships, TICK_DELTA,
                                          player=self.scene.player,
                                          push_render_data=False)
            # The host's per-tick nebula then radiation stages.
            self.nebula.update(self.set, TICK_DELTA)
            self.radiation.update(self.set, TICK_DELTA)
            # The frame's collision stage (host_loop's sim.collisions; Task
            # C1 releases its begin and each segment of its walk).
            collisions.tick_collisions(TICK_DELTA)
        finally:
            host_loop._combat_tick_boundary()


def _spy_calls(mp, names):
    """Count Python-level calls of each binding in `names`."""
    calls = dict.fromkeys(names, 0)
    for name in names:
        orig = getattr(_h, name)

        def spy(*a, _orig=orig, _name=name, **kw):
            calls[_name] += 1
            return _orig(*a, **kw)
        mp.setattr(_h, name, spy)
    return calls


#: The K3 driver's hook points (T20 slice 20-I2b: its driver is C and calls
#: the bindings' bodies) and the binding each stands for.
_K3_HOOKS = {"k3.next": "combat_k3_next",
             "k3.apply_hits": "combat_k3_apply_hits"}


def _hook_calls(mp, points):
    """Count the C driver's calls at each hook point in `points` (a
    driver_hooks interpose: the counter calls the binding), keyed by the
    binding's name."""
    from tests.helpers import driver_hooks
    calls = {_K3_HOOKS[p]: 0 for p in points}
    for point in points:
        name = _K3_HOOKS[point]
        inner = driver_hooks.current(point) or getattr(_h, name)

        def spy(*a, _inner=inner, _name=name, **kw):
            calls[_name] += 1
            return _inner(*a, **kw)
        driver_hooks.hook(mp, point, spy)
    return calls


def test_the_probe_reads_one_with_the_gil_held():
    """The negative control: PyGILState_Check() is 1 where the GIL is held,
    so a 0 inside compute is the release, not a probe that always reads 0."""
    assert _h.combat_gil_probe_check() == 1


def test_every_compute_call_runs_with_the_gil_released(monkeypatch):
    with monkeypatch.context() as mp:
        fight = _Fight(mp)
        for _ in range(10):                 # unarmed: the probe is idle
            fight.tick()
        idle = _h.combat_gil_probe_take()
        assert idle["calls"] == [0] * len(SITES), idle
        # The hook counter calls the real binding (armed before the
        # binding spies, so their count stays the Python callers').
        k3_hit_calls = _hook_calls(mp, ("k3.apply_hits",))
        spied = _spy_calls(mp, tuple(SITE_BINDING[n] for n in LIVE)
                           + ("combat_coll_begin",))
        k1_before = nc.counts()["k1_records"]
        k2_before = nc.counts()["k2_records"]
        k0_before = nc.counts()["k0_records"]["DONE"]
        k3_before = nc.counts()["k3_records"]
        k4_before = nc.counts()["k4_runs"]
        tractor_calls = [0]
        tractor_step = nc.tractor_force_step

        def tractor_spy(*a, **kw):
            tractor_calls[0] += 1
            return tractor_step(*a, **kw)
        mp.setattr(nc, "tractor_force_step", tractor_spy)
        from engine.appc import native_collisions
        stops_before = native_collisions.counts()
        from engine.appc import proximity_table
        reports = []
        proximity_table.install_pass(
            observe=lambda start, rows: reports.append(start))
        try:
            _h.combat_gil_probe_arm(True)
            for _ in range(240):
                fight.tick()
            _h.combat_gil_probe_arm(False)
        finally:
            proximity_table.install_pass()
        got = _h.combat_gil_probe_take()
        k1_sessions = nc.counts()["k1_records"] - k1_before
        k2_sessions = nc.counts()["k2_records"] - k2_before
        k0_sessions = nc.counts()["k0_records"]["DONE"] - k0_before
        k3_sessions = nc.counts()["k3_records"] - k3_before
        k4_calls = nc.counts()["k4_runs"] - k4_before
        stops_after = native_collisions.counts()
        # (A refused pair is no stop since T20 slice 20-J.)
        stops = sum(stops_after[k] - stops_before[k]
                    for k in ("impacts", "grinds"))
    print("GIL probe:", got, "binding calls:", spied,
          "K1 sessions:", k1_sessions)
    # Every binding call made one compute call, and each ran released. K1
    # is not seen through its binding: since native App layer Stage 5b
    # (Task 2) every K1 session runs in C through host_bindings.cc's shared
    # k1_step(), so production never calls combat_k1_next. Each session's
    # one compute returns one DONE record, so the kernel's session count
    # (k1_records) is K1's call count (test_native_write_apply's
    # test_kernel_records_carry_no_writes observes K1 the same way).
    assert spied["combat_k1_next"] == 0, spied
    # K2 likewise since T20 slice 20-I1a: its driver is C
    # (kernel_drivers.cc) and calls the binding's body, k2_next(), never
    # the binding by name; one session, one compute, one DONE record.
    assert spied["combat_k2_next"] == 0, spied
    # ... and K0's and the tractor force's: their drivers' calls of the
    # body are counted at the driver (K0: one DONE record a session; the
    # tractor step: one compute a call of native_combat.tractor_force_step).
    assert spied["combat_k0_next"] == 0, spied
    assert spied["combat_tractor_force_step"] == 0, spied
    # ... and K3's since T20 slice 20-I2b: one DONE record a session, and
    # its apply_hits calls counted at the driver's hook point.
    assert spied["combat_k3_next"] == 0, spied
    assert spied["combat_k3_apply_hits"] == 0, spied
    # ... and K4's: each of its calls counted by the kernel (k4_runs).
    assert spied["combat_k4_eligible"] == 0, spied
    want = [spied[SITE_BINDING[n]] if n in LIVE else 0 for n in SITES]
    want[K1] = k1_sessions
    want[K2] = k2_sessions
    want[K0] = k0_sessions
    want[K3] = k3_sessions
    want[K3_HITS] = k3_hit_calls["combat_k3_apply_hits"]
    want[K4] = k4_calls
    want[TRACTORS] = tractor_calls[0]
    # The proximity pass: one released report per report its observer saw
    # (each pass at least one).
    want[PROX_REPORT] = len(reports)
    # The collision step: one released begin, and per run one released
    # segment per stop plus the tail.
    want[COLLISIONS] = (spied["combat_coll_begin"]
                        + spied["collisions_run"] + stops)
    assert reports.count(0) >= 240, reports[:10]
    assert got["calls"] == want, (got, spied, k1_sessions, len(reports))
    assert all(got["calls"][i] > 0 for i in LIVE_SITES), got
    assert got["released"] == got["calls"], got


def _throw_arm(fight, site, ticks=400):
    """Arm a throw at `site`'s next compute call and tick until it fires.
    Returns the exception and the tick it came on."""
    _h.combat_gil_probe_arm(True, throw_site=site)
    for t in range(ticks):
        try:
            fight.tick()
        except RuntimeError as e:
            if "GIL probe" in str(e):
                return e, t
            raise
    raise AssertionError("site %s never computed in %d ticks"
                         % (SITES[site], ticks))


@pytest.mark.parametrize("site", LIVE_SITES, ids=LIVE)
def test_a_throw_in_compute_reacquires_and_abandons(monkeypatch, site):
    """Review Focus 3: compute throws with the GIL released. The release's
    destructor re-acquires the GIL as the throw unwinds (pybind translates
    it to RuntimeError with the GIL held), the driver abandons the session
    as for any exception, and the fight goes on with nothing left open."""
    with monkeypatch.context() as mp:
        fight = _Fight(mp)
        err, _t = _throw_arm(fight, site)
        assert "thrown in compute" in str(err)
        got = _h.combat_gil_probe_take()
        # The throwing call ran released and was the site's last call.
        assert got["released"][site] == got["calls"][site] >= 1, got
        assert got["thrown"] == 1, got
        # The GIL is held again, here and on another thread's turn.
        assert _h.combat_gil_probe_check() == 1
        out = []
        th = threading.Thread(target=lambda: out.append(sum(range(1000))))
        th.start()
        th.join(10.0)
        assert out == [499500]
        # No session left open; the abandoned one's records are gone.
        assert not _h.combat_k0_open()
        assert _h.combat_k1_depth() == 0
        assert not _h.combat_k2_open()
        assert not _h.combat_k3_open()
        assert _h.combat_effect_size() == 0
        # The fight carries on natively, and the mirror still agrees.
        records = nc.counts()["k1_records"]
        for _ in range(60):
            fight.tick()
        assert nc.counts()["k1_records"] > records
        assert _h.combat_gil_probe_take()["thrown"] == 0


def test_apply_hits_compute_is_k3_compute(monkeypatch):
    """apply_hits (the native damage of K3's hits) is timed into K3's
    accumulator and reported in the k3.compute row with next()'s: the row's
    calls are every K3 next() and apply_hits call, and nothing is left in
    the accumulator after a tick."""
    with monkeypatch.context() as mp:
        fight = _Fight(mp)
        # The K3 driver is C (T20 slice 20-I2b): its calls are counted at
        # its hook points.
        spied = _hook_calls(mp, ("k3.next", "k3.apply_hits"))
        fp.set_enabled(True, native=False)
        rows = 0
        for _ in range(240):
            fp.begin_frame()
            fp.mark("sim")
            before = dict(spied)
            with fp.scope("sim.combat"):
                fight.tick()
            fp.end_frame()
            n = sum(spied[k] - before[k] for k in spied)
            assert fp.calls().get("k3.compute", 0) == n, (fp.calls(), n)
            assert _h.combat_compute_take(3) == (0.0, 0)
            rows += n
        fp.set_enabled(False, native=False)
    assert spied["combat_k3_apply_hits"] > 0, spied
    assert effect_queue.counts()["failed"] == 0


def test_subsystem_walk_runs_without_gil(monkeypatch):
    """The subsystem stage's walk (native App layer Stage 3d, Task 5; spec
    2026-11-14-native-app-stage3d-conditions-design.md §4.2): its repair
    piece writes nothing back into Python, so combat_subsys_run computes
    the walk released, at its own probe site, once a set. The scene has a
    repairing subsystem: the player's sensors set below max, queued in its
    repair bay, and repaired by the walks the probe counts."""
    with monkeypatch.context() as mp:
        fight = _Fight(mp)
        sensors = fight.scene.player.GetSensorSubsystem()
        sensors.SetCondition(sensors.GetMaxCondition() * 0.5)
        host_loop._combat_tick_boundary()   # its REPAIR_ADD delivered
        bay = fight.scene.player.GetRepairSubsystem()
        assert sensors in list(_sm.get(bay, "_queue"))
        before = sensors.GetCondition()
        spied = _spy_calls(mp, ("combat_subsys_run",))
        _h.combat_gil_probe_arm(True)
        for _ in range(10):
            App.g_kTimerManager._time += TICK_DELTA
            game_loop._update_ship_subsystems()
            host_loop._combat_tick_boundary()
        _h.combat_gil_probe_arm(False)
        got = _h.combat_gil_probe_take()
    assert sensors.GetCondition() > before
    assert len(got["calls"]) == len(SITES), got
    n = got["calls"][SUBSYSTEMS]
    assert n == spied["combat_subsys_run"] >= 1, (got, spied)
    assert got["released"][SUBSYSTEMS] == n, got


def test_a_row_registered_while_a_compute_is_released_throws(monkeypatch):
    """THE COMPUTE TRIPWIRE (native App layer Stage 3e, spec §2.5; our
    design): while a released compute holds row references, register_row
    and unregister_row throw std::logic_error (RuntimeError here), so a
    mirror object built or freed by another thread cannot grow or shrink a
    row table under it. The probe holds the tick's first compute call; a
    thread waits for the compute depth, tries both, then lets it go. That
    thread is named the main thread for the two calls, so the tripwire is
    what refuses: off the main thread the bindings refuse first (the
    hygiene phase's slice 1.2)."""
    with monkeypatch.context() as mp:
        fight = _Fight(mp)
        spare = _h.combat_register(nc._kind("Set"))   # in no roster
        out = {}

        def other():
            import time
            until = time.monotonic() + 10.0
            while (_h.combat_compute_depth() == 0
                   and time.monotonic() < until):
                time.sleep(0.0005)
            out["depth"] = _h.combat_compute_depth()
            _h.test_set_main_ident(threading.get_ident())
            try:
                for name, call in (
                        ("register",
                         lambda: _h.combat_register(nc._kind("Set"))),
                        ("unregister", lambda: _h.combat_unregister(spare))):
                    try:
                        call()
                        out[name] = None
                    except RuntimeError as e:
                        out[name] = str(e)
            finally:
                _h.test_set_main_ident(None)
            _h.combat_gil_probe_step()

        th = threading.Thread(target=other)
        _h.combat_gil_probe_arm(True, holds=1, hold_ms=10000.0)
        th.start()
        for _ in range(10):
            if not th.is_alive():
                break
            fight.tick()
        th.join(10.0)
        _h.combat_gil_probe_arm(False)
        _h.combat_gil_probe_take()
        assert out.get("depth", 0) >= 1, out
        assert "released compute" in (out.get("register") or ""), out
        assert "released compute" in (out.get("unregister") or ""), out
        assert _h.combat_compute_depth() == 0     # unwound with the compute
        _h.combat_dump(spare)                      # never freed under it
        _h.combat_unregister(spare)                # the main thread can
