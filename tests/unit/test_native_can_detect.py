"""Every sensor-detection caller dispatches to the native kernel (Task 6).

Each differential test builds the SAME world twice from real engine objects,
once on the Python reference (``PY``: the frozen oracle answers every public
sensor name, the lock-break latch included;
tests/helpers/oracle_sensor_detection.py ``stand_in``) and once natively
(``ON``), and compares the answers, the lock-break latch and the floats (by ``float.hex()``, never a
tolerance) step by step. World state changes only through real setters and
public APIs, so the mirror sees every change the way it would in the game.

The native arm also counts the kernel's ANSWERS (a refusal is not one), so a
test can never pass because the native arm quietly answered nothing.
"""
from tests.helpers import sub_members as _sm
import math
from collections import Counter

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "sensor_kernel_can_detect"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import sensor_contacts  # noqa: E402
from engine.appc import sensor_detection as sd  # noqa: E402
from engine.appc import sensor_occlusion as occ  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import CloakingSubsystem, SensorSubsystem  # noqa: E402
from engine.core import step_memo  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import oracle_sensor_detection as oracle  # noqa: E402
from tests.helpers.rocks import make_major_rock  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402

#: The arms (configure() environments, told apart by identity). PY: the
#: frozen Python oracle answers every public sensor name; ON: native.
PY = {}
ON = {}
#: The PY arm's patches (undone by the next _fresh and after each test).
_ARM_PATCH = pytest.MonkeyPatch()
_ARM = [None]

@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    _ARM_PATCH.undo()
    _ARM[0] = None
    nc.reset()


@pytest.fixture
def answered():
    """The kernel's ANSWERS per query since the test began, read when
    indexed (``_h.sensor_query_counts``: a refusal is not one; a query the
    kernel asks itself -- can_detect's own range, concealment sample and
    occlusion test, a probe's can_detect -- is counted too). The oracle arm
    never reaches the kernel, so these are the native arm's."""
    start = _h.sensor_query_counts()

    class _Answered:
        def __getitem__(self, name):
            key = name[len("sensor_kernel_"):].replace("occ_blocked",
                                                       "blocked")
            return _h.sensor_query_counts()[key] - start[key]
    return _Answered()


def _fresh(env):
    """A clean engine for one arm: the arm, the latch, the occlusion
    caches, the memo and the game clock."""
    _ARM_PATCH.undo()
    nc.reset()
    sd.reset_concealment_state()
    occ.reset()
    step_memo.forget()
    App.g_kTimerManager._time = 0.0
    nc.configure(env)
    assert nc._h.combat_live()
    _ARM[0] = env
    if env is PY:
        oracle.stand_in(_ARM_PATCH)


def _both(scenario):
    """Run `scenario` natively and hold its trace to this test's case of
    tests/fixtures/sensor_vectors.json.gz (the frozen oracle arm's trace,
    recorded while the two agreed: the oracle arm runs first, at record
    time only). Returns the native trace."""
    want = None
    if bv.recording("sensor"):
        _fresh(PY)
        want = scenario()
    _fresh(ON)
    got = scenario()
    bv.answers("sensor", bv.case_name(), got, want)
    return got


def _outcome(call):
    """``("ok", answer)`` or ``("raise", type name, message)``."""
    try:
        return ("ok", call())
    except Exception as e:  # noqa: BLE001  the exception IS the answer
        return ("raise", type(e).__name__, str(e))


def _latch(observer, target) -> bool:
    """The pair's latch from its owner: the oracle's in the PY arm, else
    the native one."""
    if _ARM[0] is not PY:
        return _h.sensor_kernel_latched(nc._h.handle_of(observer), nc._h.handle_of(target))
    return oracle._latched(observer, target)


def _hex(x) -> str:
    return float(x).hex()


def _set():
    return App.SetClass_Create()


def _ship(pSet, name, x, y=0.0, z=0.0, base_range=2000.0):
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), float(y), float(z))
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(base_range)
    ship.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(ship, name)
    return ship


def _bare(pSet, name, x):
    """A ShipClass with NO sensor subsystem: the sensorless dial applies."""
    ship = ShipClass_Create("BirdOfPrey")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    pSet.AddObjectToSet(ship, name)
    return ship


def _dense_nebula(pSet):
    """test_nebula_concealment's dense core: sphere r=200 at the origin."""
    n = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    n.SetupDamage(0.0, 0.0)
    n.AddNebulaSphere(0.0, 0.0, 0.0, 200.0)
    n.SetFbmDials(0.02, 3.0, 0.0)
    pSet.AddObjectToSet(n, "neb")
    return n


# ── Kernel-typed constants (Task 5 review) ───────────────────────────────────

def test_kernel_typed_constants_match_python():
    """sensor_detect.cc types these two rather than reading a global: kCloak-
    Cloaked (IsCloaked) and kDyingThreshold (IsDying). Pinned here so a
    Python change cannot drift silently."""
    from engine.appc import objects
    assert CloakingSubsystem.CLOAK_CLOAKED == 2
    assert objects.DYING_THRESHOLD == 1.0e6


# ── step_memo.on_forget ──────────────────────────────────────────────────────

def test_on_forget_runs_at_forget_and_at_the_outermost_exit(monkeypatch):
    calls = []
    monkeypatch.setattr(step_memo, "_forget_hooks", [])
    step_memo.on_forget(lambda: calls.append("x"))
    step_memo.forget()
    assert calls == ["x"]
    with step_memo.combat_step():
        with step_memo.combat_step():
            pass
        assert calls == ["x"]              # inner exit: no forget
    assert calls == ["x", "x"]             # outermost exit forgets


def test_native_memo_clear_is_registered():
    assert _h.combat_memo_clear in step_memo._forget_hooks


# ── Differential scenarios ───────────────────────────────────────────────────

def test_cloak_offline_sensorless_cases(answered):
    def scenario():
        s = _set()
        obs = _ship(s, "obs", 0.0)
        near_cloaked = _ship(s, "nc", 4.0)
        near_cloaked.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        near_cloaked.GetCloakingSubsystem().InstantCloak()
        far_cloaked = _ship(s, "fc", 400.0)
        far_cloaked.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        far_cloaked.GetCloakingSubsystem().InstantCloak()
        mid = _ship(s, "mid", 400.0, 10.0)
        mid.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        mid.GetCloakingSubsystem().StartCloaking()
        bare = _bare(s, "bare", 1500.0)
        far = _bare(s, "far", 2600.0)
        trace = []
        for o, t in ((obs, near_cloaked), (obs, far_cloaked), (obs, mid),
                     (obs, bare), (obs, far), (bare, obs), (bare, far),
                     (far, bare)):
            trace.append((sd.can_detect(o, t), sd.is_hidden_by_cloak(t),
                          _hex(sd.effective_sensor_range(o)),
                          sd.in_reach(o, t), sd.jammed(o, t)))
        sensors = obs.GetSensorSubsystem()
        sensors.SetCondition(20.0)                      # disabled
        trace.append((sd.can_detect(obs, bare),
                      _hex(sd.effective_sensor_range(obs))))
        sensors.SetCondition(60.0)                      # damaged: 0.6 range
        trace.append((sd.can_detect(obs, bare), sd.can_detect(obs, far),
                      _hex(sd.effective_sensor_range(obs))))
        sensors.SetCondition(0.0)                       # destroyed
        trace.append((sd.can_detect(obs, bare), sd.in_reach(obs, bare),
                      _hex(sd.effective_sensor_range(obs))))
        return trace

    trace = _both(scenario)
    assert trace[0][0] is True and trace[1][0] is False      # the bubble
    assert answered["sensor_kernel_can_detect"] >= 11
    assert answered["sensor_kernel_effective_sensor_range"] >= 11
    assert answered["sensor_kernel_is_hidden_by_cloak"] >= 8
    assert answered["sensor_kernel_in_reach"] >= 9


def _latch_walk():
    """An observer in clear space, a target walked through the dense core
    and out the other side in 40 steps, the game clock advancing each step.
    Records answer, latch and concealment (hex) per step.

    The clock jumps 30 s a step so the two clocks can never be confused:
    can_detect's own density sample reads the drift clock (_game_time, 0.0
    today) while the occlusion cache reads the Utopia game time; a kernel fed
    the wrong one samples a visibly drifted field."""
    s = _set()
    _dense_nebula(s)
    obs = _ship(s, "obs", 0.0, 0.0, 1000.0)
    tgt = _bare(s, "tgt", -400.0)
    trace = []
    for i in range(40):
        tgt.SetTranslateXYZ(-400.0 + 20.0 * i, 0.0, 0.0)
        App.g_kTimerManager.tick(30.0)
        trace.append((sd.can_detect(obs, tgt), _latch(obs, tgt),
                      _hex(sd.concealment_at(tgt))))
    return trace


def test_nebula_latch_sequence(answered):
    trace = _both(_latch_walk)
    latches = [step[1] for step in trace]
    assert True in latches and False in latches              # not vacuous
    # The hysteresis band answers differently on the way in and out.
    band = [step for step in trace
            if sd.LOCK_BREAK_T - sd.HYSTERESIS
            <= float.fromhex(step[2]) < sd.LOCK_BREAK_T]
    assert {step[0] for step in band} == {True, False}
    assert answered["sensor_kernel_can_detect"] == 40
    # can_detect's own sample and the trace's direct one, per step.
    assert answered["sensor_kernel_concealment_at"] == 80


def test_can_detect_feeds_the_kernel_both_clocks(monkeypatch):
    """Two clocks that are NOT the same value today: the nebula drift reads
    App.g_kTimerManager.GetGameTime (which the shim's TGTimerManager lacks:
    0.0), the occlusion cache the Utopia game time. The dense test nebula
    is saturated, so a swapped drift clock barely moves its density; the
    wiring is pinned by a drift clock the noise cannot take: only the
    DRIFT clock may reach the noise (an infinity there raises, as the
    Python's math.floor did), and only the occlusion clock is finite."""
    _fresh(ON)
    s = _set()
    _dense_nebula(s)
    a, b = _ship(s, "A", 0.0, 0.0, 1000.0), _bare(s, "B", 0.0)
    App.g_kTimerManager.tick(42.5)
    assert _h.sensor_clocks() == (0.0, 42.5)
    assert sd.can_detect(a, b) is False                 # the dense core
    monkeypatch.setattr(type(App.g_kTimerManager), "GetGameTime",
                        lambda self: float("inf"), raising=False)
    assert _h.sensor_clocks() == (float("inf"), 42.5)
    with pytest.raises(OverflowError):
        sd.can_detect(a, b)
    # The frozen Python raised the same (its type and message, recorded).
    bv.answers("sensor", bv.case_name("overflow"),
               [_outcome(lambda: sd.can_detect(a, b))],
               [_outcome(lambda: oracle.can_detect(a, b))]
               if bv.recording("sensor") else None)
    # The OCCLUSION clock is the Utopia time, never the drift clock: a
    # block cached at the Utopia time is still can_detect's answer while the
    # drift clock reads another finite time (fed the drift clock, the cache
    # would miss, and the rock, moved off the line, would block nothing).
    monkeypatch.setattr(type(App.g_kTimerManager), "GetGameTime",
                        lambda self: 7.0, raising=False)
    assert _h.sensor_clocks() == (7.0, 42.5)
    s2 = _set()
    c, d = _ship(s2, "C", 0.0), _ship(s2, "D", 100.0)
    rock = make_major_rock(s2, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
    assert occ.blocked(c, d) is True                    # cached at 42.5
    rock.SetTranslateXYZ(50.0, 100.0, 0.0)              # off the line
    assert sd.can_detect(c, d) is False                 # the cached block
    App.g_kTimerManager.tick(1.0)                       # a new Utopia time
    assert _h.sensor_clocks() == (7.0, 43.5)
    assert sd.can_detect(c, d) is True                  # recomputed: clear


def test_rock_occlusion_and_probe(answered):
    def scenario():
        s = _set()
        obs = _ship(s, "obs", 0.0, base_range=2000.0)
        tgt = _bare(s, "tgt", 100.0)
        rock = make_major_rock(s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
        trace = [(sd.can_detect(obs, tgt), occ.blocked(obs, tgt),
                  sd.in_reach(obs, tgt))]
        probe = ShipClass_Create("Probe")
        probe.SetTranslateXYZ(100.0, 50.0, 0.0)
        ps = SensorSubsystem("Sensor Array")
        _sm.put(ps, _max_condition=100.0)
        _sm.put(ps, _condition=100.0)
        ps.SetBaseSensorRange(1000.0)
        probe.SetSensorSubsystem(ps)
        s.AddObjectToSet(probe, "Probe")
        obs.GetSensorSubsystem().AddProbe(probe.GetObjID())
        App.g_kTimerManager.tick(0.25)
        trace.append((sd.can_detect(obs, tgt), occ.blocked(obs, tgt),
                      sd.in_reach(obs, tgt)))
        # The rock moves off the observer's line onto the probe's.
        App.g_kTimerManager.tick(0.25)
        rock.SetTranslateXYZ(100.0, 25.0, 0.0)
        trace.append((sd.can_detect(obs, tgt), occ.blocked(obs, tgt),
                      occ.blocked(probe, tgt)))
        App.g_kTimerManager.tick(0.25)
        rock.SetTranslateXYZ(500.0, 500.0, 0.0)
        trace.append((sd.can_detect(obs, tgt), occ.blocked(obs, tgt)))
        return trace

    trace = _both(scenario)
    assert trace[0][:2] == (False, True)
    assert trace[1][0] is True                    # the probe sees past it
    assert answered["sensor_kernel_can_detect"] >= 4
    assert answered["sensor_kernel_occ_blocked"] >= 5


def test_occlusion_cache_shared_with_scan_blocked(answered):
    def scenario():
        s = _set()
        a = _ship(s, "A", 0.0)
        b = _ship(s, "B", 100.0)
        rock = make_major_rock(s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
        App.g_kTimerManager.tick(1.0)
        trace = [sensor_contacts._scan_blocked(a, b)]
        rock.SetTranslateXYZ(50.0, 100.0, 0.0)      # off the line
        trace.append(sd.can_detect(a, b))           # same t: cached block
        App.g_kTimerManager.tick(1.0)
        trace.append(sd.can_detect(a, b))           # new t: recomputed
        return trace

    assert _both(scenario) == [True, False, True]
    # _scan_blocked's, and each can_detect's own occlusion test.
    assert answered["sensor_kernel_occ_blocked"] == 3
    assert answered["sensor_kernel_can_detect"] == 2


def test_memo_staleness_matches(answered):
    """TurnOff does not change a sensor's range (the power plant does, a
    tick later), so the sensor is DESTROYED through SetCondition instead: an
    immediate change the memo must hide until forget()."""
    def scenario():
        s = _set()
        a = _ship(s, "A", 0.0)
        b = _bare(s, "B", 100.0)
        trace = []
        with step_memo.combat_step():
            trace.append(sd.can_detect(a, b))
            a.GetSensorSubsystem().SetCondition(0.0)
            trace.append(sd.can_detect(a, b))       # stale in both arms
            step_memo.forget()
            trace.append(sd.can_detect(a, b))       # fresh
        return trace

    assert _both(scenario) == [True, True, False]
    assert answered["sensor_kernel_can_detect"] == 3


def test_outermost_block_exit_clears_the_native_memo(answered):
    def scenario():
        s = _set()
        a = _ship(s, "A", 0.0)
        b = _bare(s, "B", 100.0)
        trace = []
        with step_memo.combat_step():
            trace.append(sd.can_detect(a, b))
            a.GetSensorSubsystem().SetCondition(0.0)
        with step_memo.combat_step():
            trace.append(sd.can_detect(a, b))       # the exit forgot
        return trace

    assert _both(scenario) == [True, False]
    assert answered["sensor_kernel_can_detect"] == 2


class _Fake:
    """A plain object: no mirror row."""

    def __init__(self, pSet, x):
        self._s, self._x = pSet, x

    def GetContainingSet(self):
        return self._s

    def GetWorldLocation(self):
        return App.TGPoint3(self._x, 0.0, 0.0)

    def GetWorldTranslate(self):
        return App.TGPoint3(self._x, 0.0, 0.0)


def test_an_unregistered_pair_is_refused(answered):
    """A plain object has no row: every query about it is a counted refusal
    (False / 0.0), where the frozen Python rule would have answered it
    (Ruling T20-1 / T20k-1 K-4: a refusal, never a Python rule). The kernel
    is not asked."""
    _fresh(ON)
    s = _set()
    real = _ship(s, "real", 0.0)
    fake = _Fake(s, 500.0)
    assert nc._h.handle_of(fake) is None
    # What the frozen Python rule said (recorded): True.
    said = bv.reference("sensor", bv.case_name("python_said"),
                        (lambda: oracle.can_detect(real, fake))
                        if bv.recording("sensor") else None)
    assert sd.can_detect(real, _ship(s, "twin", 500.0)) is True
    got = [sd.can_detect(real, fake), sd.can_detect(fake, real),
           _hex(sd.concealment_at(fake)),
           _hex(sd.effective_sensor_range(fake)),
           _hex(sd.effective_sensor_range(None)),
           sd.is_hidden_by_cloak(fake), sd.jammed(real, fake),
           occ.blocked(real, fake)]
    assert got == [False, False, _hex(0.0), _hex(0.0), _hex(0.0), False,
                   False, False]
    assert got[0] is not said                  # a refusal, not Python's answer
    assert sd.counts() == {"native": 1, "python_rowless": 8, "refused": 0}
    assert answered["sensor_kernel_can_detect"] == 1           # the twin's only
    assert answered["sensor_kernel_jammed"] == 0
    assert answered["sensor_kernel_occ_blocked"] == 1


def test_a_torpedo_is_refused(answered):
    """A Torpedo carries no Object row: a sensor query about one is a
    counted refusal in either role, where the frozen Python rule answered
    (its concealment in a nebula, for one). No stock query asks about a
    torpedo (T20 slice 20k-a's measurement)."""
    from engine.appc import projectiles
    from engine.appc.projectiles import Torpedo
    _fresh(ON)
    s = _set()
    _dense_nebula(s)
    obs = _ship(s, "obs", 0.0, 0.0, 1000.0)
    torp = Torpedo()
    s.AddObjectToSet(torp, "torp")
    try:
        assert torp.GetContainingSet() is s
        # What the frozen Python rule said (recorded): a concealment > 0.
        said = bv.reference("sensor", bv.case_name("python_said"),
                            (lambda: _hex(oracle.concealment_at(torp)))
                            if bv.recording("sensor") else None)
        got = [_hex(sd.concealment_at(torp)), sd.can_detect(obs, torp),
               sd.can_detect(torp, obs),
               _hex(sd.effective_sensor_range(torp)),
               sd.is_hidden_by_cloak(torp), sd.jammed(obs, torp)]
    finally:
        projectiles.expire(torp)
    assert got == [_hex(0.0), False, False, _hex(0.0), False, False]
    assert float.fromhex(got[0]) < float.fromhex(said)   # refused, not Python's
    assert sd.counts() == {"native": 0, "python_rowless": 6, "refused": 0}
    assert answered["sensor_kernel_can_detect"] == 0
    assert answered["sensor_kernel_jammed"] == 0


def test_a_dropped_set_member_is_skipped_natively(answered):
    """A set list entry with no row (it reads -2; row-less via forget_rows
    (3e Task 6)) is skipped by the native occlusion walk -- not a blocker,
    counted -- so a pair in that set is answered natively (Stage 3b Task 4
    review; Python's occlusion treats a failing member as not blocked),
    with Python's answer and latch."""
    skipped = []

    def scenario():
        s = _set()
        _dense_nebula(s)
        obs = _ship(s, "obs", 0.0, 0.0, 1000.0)
        tgt = _bare(s, "tgt", 0.0)
        dropped = _bare(s, "dropped", 5000.0)
        # Its set entry now reads -2: occlusion's walk of the set's ships
        # reaches it and skips it.
        forget_row(dropped)
        trace = [(sd.can_detect(obs, tgt), _latch(obs, tgt))]
        tgt.SetTranslateXYZ(180.0, 0.0, 0.0)           # the hysteresis band
        trace.append((sd.can_detect(obs, tgt), _latch(obs, tgt)))
        tgt.SetTranslateXYZ(400.0, 0.0, 0.0)           # clear space
        trace.append((sd.can_detect(obs, tgt), _latch(obs, tgt)))
        skipped.append(nc.counts()["sensor_skipped_members"]["rock_members"])
        return trace

    trace = _both(scenario)
    assert trace == [(False, True), (False, True), (True, False)]
    assert answered["sensor_kernel_can_detect"] == 3          # every call native
    assert skipped[-1] > 0, skipped                    # the native arm's


class _PlainProperty:
    """A property the mirror cannot name (not a TGModelProperty): the
    sensor's `_property` reads -2, so any query reaching its max condition
    is one the kernel refuses."""

    def GetMaxCondition(self):
        return 100.0


def _probe(pSet, owner_sensors, name, x, base_range=100.0):
    probe = ShipClass_Create("Probe")
    probe.SetTranslateXYZ(float(x), 0.0, 0.0)
    ps = SensorSubsystem("Sensor Array")
    _sm.put(ps, _max_condition=100.0)
    _sm.put(ps, _condition=100.0)
    ps.SetBaseSensorRange(base_range)
    probe.SetSensorSubsystem(ps)
    pSet.AddObjectToSet(probe, name)
    owner_sensors.AddProbe(probe.GetObjID())
    return probe


def test_a_python_probe_walk_stays_python(answered):
    """(The name is the generated gate-tier list's, tests/gate_tiers/
    deep_pytest.txt, which may not be hand-edited: rename it to
    test_a_refused_observer_walks_no_probes at the next regeneration. There
    is no Python probe walk since T20 slice 20k-c.)

    The observer's own question is one the kernel refuses (its sensors'
    property is unnameable), so nothing walks ITS probes: the answer is
    False, as the frozen Python rule's is here (P1 cannot reach the target
    and the one-level rule stops at P1). P1 itself, asked directly, reaches
    through its own probe P2: that is one level, and native answers it."""
    def scenario():
        s = _set()
        obs = _ship(s, "obs", 0.0, base_range=100.0)
        obs.GetSensorSubsystem().SetProperty(_PlainProperty())
        p1 = _probe(s, obs.GetSensorSubsystem(), "P1", 1000.0)
        _probe(s, p1.GetSensorSubsystem(), "P2", 2000.0)
        tgt = _bare(s, "tgt", 2050.0)
        return [sd.can_detect(obs, tgt), sd.in_reach(obs, tgt),
                sd.can_detect(p1, tgt), sd.in_reach(p1, tgt)]

    assert _both(scenario) == [False, False, True, True]
    # The native arm (the last run): two refusals, two answers.
    assert sd.counts() == {"native": 2, "python_rowless": 0, "refused": 2}
    assert answered["sensor_kernel_in_reach"] >= 1


def test_reset_concealment_state_clears_native_latch():
    _fresh(ON)
    s = _set()
    _dense_nebula(s)
    obs = _ship(s, "obs", 0.0, 0.0, 1000.0)
    tgt = _bare(s, "tgt", 0.0)
    assert sd.can_detect(obs, tgt) is False
    assert _h.sensor_kernel_latched(nc._h.handle_of(obs), nc._h.handle_of(tgt)) is True
    sd.reset_concealment_state()
    assert _h.sensor_kernel_latched(nc._h.handle_of(obs), nc._h.handle_of(tgt)) is False


def test_python_latch_writes_reach_the_native_latch():
    """_latched/_set_latched ARE the native latch (one latch exists); a
    pair without rows has none."""
    _fresh(ON)
    s = _set()
    a, b = _ship(s, "A", 0.0), _bare(s, "B", 10.0)
    sd._set_latched(a, b, True)
    assert _h.sensor_kernel_latched(nc._h.handle_of(a), nc._h.handle_of(b)) is True
    assert sd._latched(a, b) is True
    sd._set_latched(a, b, False)
    assert _h.sensor_kernel_latched(nc._h.handle_of(a), nc._h.handle_of(b)) is False
    fake = _Fake(s, 0.0)
    sd._set_latched(a, fake, True)
    assert sd._latched(a, fake) is False
    assert sd.counts()["python_rowless"] == 1


def test_occlusion_begin_tick_and_reset_reach_native():
    _fresh(ON)
    s = _set()
    a, b = _ship(s, "A", 0.0), _ship(s, "B", 100.0)
    rock = make_major_rock(s, "Rock", at=(50.0, 0.0, 0.0), radius_gu=3.0)
    assert occ.blocked(a, b) is True
    rock.SetTranslateXYZ(50.0, 100.0, 0.0)
    assert occ.blocked(a, b) is True             # cached
    occ.begin_tick(3.0)
    assert occ.blocked(a, b) is False            # the tick time moved
    rock.SetTranslateXYZ(50.0, 0.0, 0.0)
    assert occ.blocked(a, b) is False            # cached
    occ.reset()
    assert occ.blocked(a, b) is True


def test_concealment_at_nan_profile_term(monkeypatch, answered):
    """A NaN profile term: Python's max(local, min(term, cap)) keeps `local`
    (min returns its NaN first argument; max keeps its first). std::min/max
    would answer the cap."""
    from engine.systems import frames, profile, region_hooks, resolve
    from engine.systems.profile import Profile, ProfileRow

    def scenario():
        s = App.SetClass_Create()
        s.SetName("Vesuvi4")
        region_hooks.mark_mapped(s)
        m = resolve.map_of(frames.frame_of(s).key[1])
        nan_profile = Profile(rows=[ProfileRow(0.0, sensors=0.5)],
                              full_concealment=float("nan"))
        monkeypatch.setattr(m, "profile", nan_profile)
        region_hooks.mark_mapped(s)          # the frame is re-pushed
        ship = _bare(s, "S", 0.0)
        out = []
        for x in (0.0, 1.0e4):
            ship.SetTranslateXYZ(x, 0.0, 0.0)
            assert profile.locate(ship)[0] is nan_profile   # term reached
            out.append(_hex(sd.concealment_at(ship)))
        return out

    trace = _both(scenario)
    assert not any(math.isnan(float.fromhex(v)) for v in trace)
    assert answered["sensor_kernel_concealment_at"] == 2


# ── Dispatch counters (Task 7: the scene audit proves native ran) ────────────

def _sensor_counts():
    """The dispatched-query half of counts() (it also carries K1's)."""
    c = nc.counts()
    return {k: c[k] for k in ("native_calls", "fallbacks")}


def test_counts_native_answers_and_fallbacks():
    """`counts()` names the sensor queries the kernel ANSWERED and the ones
    it refused; `reset()` zeroes both, and the oracle arm (PY) counts
    nothing."""
    _fresh(PY)
    s = _set()
    obs = _ship(s, "obs", 0.0)
    tgt = _ship(s, "tgt", 100.0)
    sd.can_detect(obs, tgt)
    assert _sensor_counts() == {"native_calls": 0, "fallbacks": 0}

    _fresh(ON)
    sd.can_detect(obs, tgt)
    sd.concealment_at(tgt)
    sd.effective_sensor_range(obs)
    sd.in_reach(obs, tgt)
    sd.is_hidden_by_cloak(tgt)
    sd.jammed(obs, tgt)
    occ.blocked(obs, tgt)
    assert _sensor_counts() == {"native_calls": 7, "fallbacks": 0}

    obs.GetSensorSubsystem().SetProperty(_PlainProperty())
    sd.effective_sensor_range(obs)               # the kernel cannot name it
    assert _sensor_counts() == {"native_calls": 7, "fallbacks": 1}

    nc.reset()
    assert _sensor_counts() == {"native_calls": 0, "fallbacks": 0}
