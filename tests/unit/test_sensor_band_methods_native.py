"""SensorSubsystem's band methods are C (C runtime phase 2, T19b part B
slice S1): GetIdentificationTime, GetSensorRange, IsObjectNear, IsObjectFar
and IsObjectVisible are rows of methods/subsystem.def; the band helpers have
no Python name at all (decision B-1).

What the C bodies owe, each pinned here:
- the dials are read by name at every use, the near fraction BEFORE the
  band reads;
- App methods are the C bodies: a Python override or patch of
  GetSensorRange / GetContainingSet / GetSensorSubsystem is never consulted;
- an owner or a target that is no ObjectClass is REFUSED (Ruling CPA-49
  NB-2): RuntimeError naming the method and the type;
- the distance is Python's `(dx**2 + dy**2 + dz**2) ** 0.5`, to the bit;
- a position read that raises is swallowed as subsystems._get_xyz swallowed
  it (the origin, both contexts logged);
- no row pointer is held across the dial read (the rows may move);
- off the main thread the 20k sensor entry refuses.
"""
import math
import random
import threading

import pytest

import _dauntless_host as _h
from engine.appc import sensor_dials
from engine.appc.sets import SetClass
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from tests.helpers import beam_vectors as bv
from tests.helpers import row_growth, swallow_observer
from tests.helpers import sub_members as _sm
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_sensor_band_methods_native.py::test_the_c_answers_as_recorded":
        "test_sensor_band_methods_native.py::"
        "test_the_c_answers_as_the_frozen_python_did",
})

pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

MOVED = ("GetIdentificationTime", "GetSensorRange", "IsObjectNear",
         "IsObjectFar", "IsObjectVisible")
INTERNAL = ("_band_distance", "_own_band", "_probe_band")


def _sensor(base_range):
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(base_range)
    return sensors


def _player_in_set(base_range=2000.0):
    s = SetClass()
    player = ShipClass_Create("Galaxy")
    sensors = _sensor(base_range)
    player.SetSensorSubsystem(sensors)
    s.AddObjectToSet(player, "player")
    return s, player, sensors


def _ship_at(s, name, x, y=0.0, z=0.0):
    ship = ShipClass_Create("BirdOfPrey")
    ship.SetTranslateXYZ(float(x), float(y), float(z))
    s.AddObjectToSet(ship, name)
    return ship


def _probe_at(s, owner_sensors, x, base_range=1000.0):
    probe = ShipClass_Create("Probe")
    probe.SetTranslateXYZ(float(x), 0.0, 0.0)
    probe.SetSensorSubsystem(_sensor(base_range))
    s.AddObjectToSet(probe, "Probe %d" % probe.GetObjID())
    owner_sensors.AddProbe(probe.GetObjID())
    return probe


# ── the surface ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", MOVED)
def test_the_method_is_a_c_row(name):
    attr = vars(SensorSubsystem)[name]
    assert type(attr).__name__ == "method_descriptor", (name, type(attr))


@pytest.mark.parametrize("name", INTERNAL)
def test_the_band_helpers_have_no_python_name(name):
    assert not hasattr(SensorSubsystem, name)
    assert not hasattr(_sensor(10.0), name)


# ── the dials, by name, at use ──────────────────────────────────────────────

def test_identification_time_reads_the_dial_at_every_call(monkeypatch):
    sensors = _sensor(10.0)
    assert sensors.GetIdentificationTime() == sensor_dials.get(
        "identification_time_s")
    asked = []
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 7.25)
    assert sensors.GetIdentificationTime() == 7.25
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 9.5)
    assert sensors.GetIdentificationTime() == 9.5
    assert asked == ["identification_time_s"] * 2


def test_near_reads_the_near_fraction_at_every_call(monkeypatch):
    s, player, sensors = _player_in_set(2000.0)
    mid = _ship_at(s, "mid", 1500.0)
    assert sensors.IsObjectNear(mid) == 0
    asked = []
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 0.8)
    assert sensors.IsObjectNear(mid) == 1
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 0.7)
    assert sensors.IsObjectNear(mid) == 0
    assert asked == ["near_fraction"] * 2


def test_near_reads_the_dial_before_the_band(monkeypatch):
    """The Python read `near_fraction` first: a dial read that moves the
    target is answered for the target's NEW place."""
    s, player, sensors = _player_in_set(2000.0)
    tgt = _ship_at(s, "tgt", 1500.0)

    def get(name):
        tgt.SetTranslateXYZ(100.0, 0.0, 0.0)
        return 0.5
    monkeypatch.setattr(sensor_dials, "get", get)
    assert sensors.IsObjectNear(tgt) == 1


def test_far_asks_no_dial(monkeypatch):
    s, player, sensors = _player_in_set(2000.0)
    tgt = _ship_at(s, "tgt", 1500.0)
    asked = []
    monkeypatch.setattr(sensor_dials, "get",
                        lambda name: asked.append(name) or 0.0)
    assert sensors.IsObjectFar(tgt) == 1
    assert asked == []


# ── App methods are the C bodies ────────────────────────────────────────────

def test_a_python_override_of_the_range_is_not_consulted():
    class Boosted(SensorSubsystem):
        def GetSensorRange(self):
            return 1.0e9

    s = SetClass()
    player = ShipClass_Create("Galaxy")
    sensors = Boosted("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    player.SetSensorSubsystem(sensors)
    s.AddObjectToSet(player, "player")
    inside = _ship_at(s, "in", 1500.0)
    out = _ship_at(s, "out", 2500.0)
    assert sensors.IsObjectFar(inside) == 1      # the positive twin
    assert sensors.IsObjectFar(out) == 0
    assert sensors.IsObjectNear(out) == 0


def test_a_patched_containing_set_is_not_consulted(monkeypatch):
    s, player, sensors = _player_in_set(2000.0)
    other = SetClass()
    elsewhere = ShipClass_Create("BirdOfPrey")
    elsewhere.SetTranslateXYZ(10.0, 0.0, 0.0)
    other.AddObjectToSet(elsewhere, "elsewhere")
    here = _ship_at(s, "here", 10.0)
    monkeypatch.setattr(ShipClass, "GetContainingSet", lambda self: s)
    assert sensors.IsObjectFar(here) == 1        # the positive twin
    assert sensors.IsObjectFar(elsewhere) == 0
    assert sensors.IsObjectNear(elsewhere) == 0
    assert sensors.IsObjectVisible(elsewhere) == 0


def test_a_patched_probe_sensor_getter_is_not_consulted(monkeypatch):
    s, player, sensors = _player_in_set(2000.0)
    _probe_at(s, sensors, 4000.0)
    tgt = _ship_at(s, "tgt", 4400.0)
    assert sensors.IsObjectNear(tgt) == 1
    monkeypatch.setattr(ShipClass, "GetSensorSubsystem", lambda self: None)
    assert sensors.IsObjectNear(tgt) == 1
    assert sensors.IsObjectFar(tgt) == 1


def test_a_probe_that_is_no_ship_is_skipped():
    """`implements(probe, "GetSensorSubsystem")` is the probe's real type:
    an id that resolves to a planet (no ship) has no sensor array to ask."""
    from engine.appc.planet import Planet
    s, player, sensors = _player_in_set(2000.0)
    tgt = _ship_at(s, "tgt", 4400.0)
    rock = Planet()
    rock.SetTranslateXYZ(4400.0, 0.0, 0.0)
    s.AddObjectToSet(rock, "rock")
    sensors.AddProbe(rock.GetObjID())
    assert sensors.probes() == [rock]
    assert sensors.IsObjectFar(tgt) == 0
    assert sensors.IsObjectNear(tgt) == 0
    _probe_at(s, sensors, 4000.0)
    assert sensors.IsObjectFar(tgt) == 1         # the positive twin


# ── refusals (Ruling CPA-49 NB-2) ───────────────────────────────────────────

class _Duck:
    """What a test double looked like: the right methods, no record."""

    def __init__(self, pset, x):
        self._set, self._x = pset, x

    def GetContainingSet(self):
        return self._set

    def GetTranslate(self):
        import App
        p = App.TGPoint3()
        p.SetXYZ(self._x, 0.0, 0.0)
        return p

    def GetObjID(self):
        return 987654


@pytest.mark.parametrize("method", ("IsObjectNear", "IsObjectFar",
                                    "IsObjectVisible"))
def test_a_target_that_is_no_object_class_is_refused(method):
    s, player, sensors = _player_in_set(2000.0)
    real = _ship_at(s, "real", 10.0)
    assert getattr(sensors, method)(real) == 1   # the positive twin
    with pytest.raises(RuntimeError) as e:
        getattr(sensors, method)(_Duck(s, 10.0))
    assert "SensorSubsystem.%s" % method in str(e.value)
    assert "no native record" in str(e.value) and "_Duck" in str(e.value)


@pytest.mark.parametrize("method", ("IsObjectNear", "IsObjectFar",
                                    "IsObjectVisible"))
def test_none_and_an_unplaced_owner_answer_zero_before_any_refusal(method):
    s, player, sensors = _player_in_set(2000.0)
    assert getattr(sensors, method)(None) == 0
    orphan = _sensor(2000.0)                     # no parent ship
    assert getattr(orphan, method)(_Duck(s, 10.0)) == 0
    loose = ShipClass_Create("Galaxy")           # in no set
    ls = _sensor(2000.0)
    loose.SetSensorSubsystem(ls)
    assert getattr(ls, method)(_Duck(s, 10.0)) == 0
    assert orphan.GetSensorRange() == 0.0


@pytest.mark.expects_sensor_refusal
def test_a_rowless_object_class_is_the_sensor_queries_counted_refusal():
    """A real ObjectClass with no mirror row is no RuntimeError here: the
    methods hand it to the sensor queries, whose refusal (0 / 0.0, counted
    `python_rowless`) is the answer, exactly as the Python methods got it."""
    from engine.appc import sensor_detection as sd
    from tests.helpers.rowless import forget_row
    s, player, sensors = _player_in_set(2000.0)
    tgt = _ship_at(s, "tgt", 10.0)
    assert sensors.IsObjectVisible(tgt) == 1     # the positive twins
    assert sensors.GetSensorRange() == 2000.0
    forget_row(tgt)
    sd.reset_counts()
    assert sensors.IsObjectVisible(tgt) == 0
    assert sd.counts()["python_rowless"] == 1
    assert sensors.IsObjectFar(tgt) == 1         # pure distance: no row asked
    forget_row(player)
    sd.reset_counts()
    assert sensors.GetSensorRange() == 0.0
    assert sd.counts()["python_rowless"] == 1
    assert sensors.IsObjectFar(tgt) == 0


# ── the distance, to the bit ────────────────────────────────────────────────

def test_the_band_distance_is_pythons_to_the_bit():
    """`** 0.5` is libm pow, which is not sqrt: the sample must hold sums
    where the two differ by an ulp, and the band must take pow's."""
    rng = random.Random(1911)
    s, player, sensors = _player_in_set(1.0)
    o = (rng.uniform(-9e3, 9e3), rng.uniform(-9e3, 9e3), rng.uniform(-9e3, 9e3))
    player.SetTranslateXYZ(*o)
    tgt = _ship_at(s, "tgt", 0.0)
    places, not_sqrt = [], 0
    for i in range(40000):
        t = (rng.uniform(-9e3, 9e3), rng.uniform(-9e3, 9e3),
             rng.uniform(-9e3, 9e3))
        total = (t[0] - o[0]) ** 2 + (t[1] - o[1]) ** 2 + (t[2] - o[2]) ** 2
        differs = total ** 0.5 != math.sqrt(total)
        not_sqrt += differs
        if differs or i < 100:
            places.append(t)
    assert not_sqrt >= 5
    for place in places:
        tgt.SetTranslateXYZ(*place)
        t, at = tgt.GetTranslate(), player.GetTranslate()
        assert (t.x, t.y, t.z) == place and (at.x, at.y, at.z) == o
        d = ((t.x - at.x) ** 2 + (t.y - at.y) ** 2 + (t.z - at.z) ** 2) ** 0.5
        sensors.SetBaseSensorRange(d)
        assert sensors.GetSensorRange() == d
        assert sensors.IsObjectFar(tgt) == 1, d
        sensors.SetBaseSensorRange(math.nextafter(d, 0.0))
        assert sensors.IsObjectFar(tgt) == 0, d


# ── against the frozen Python's recorded answers ────────────────────────────

def _costs():
    """Every sensor-query tally: the kernel's per query, the entries'."""
    kernel, entry = _h.sensor_query_counts(), _h.sensor_counts()
    return ([kernel[k] for k in sorted(kernel)]
            + [entry[k] for k in sorted(entry)])


def _spent(before, after):
    return [b - a for a, b in zip(before, after)]


def test_the_c_answers_as_recorded():
    """Random scenes (12 scenes of seed 4219: two sets, probes in either,
    sensors on and off, the dial moved): every band answer and the
    sensor-query counts it cost, held to the frozen Python's (recorded in
    tests/fixtures/sensor_vectors.json.gz in hygiene slice 2.10: a stream
    of 744 labelled answers, each the answer and what it cost)."""
    wants = bv.Wants("sensor")
    rng = random.Random(4219)
    ones = asked_n = 0
    for scene in range(12):
        s, player, sensors = _player_in_set(rng.choice((0.0, 900.0, 2000.0)))
        other = SetClass()
        sensor_dials._dials["near_fraction"] = rng.choice((0.25, 0.5, 0.8))
        for _ in range(rng.randrange(0, 3)):
            probe = _probe_at(rng.choice((s, other)), sensors,
                              rng.uniform(-4000.0, 4000.0),
                              rng.choice((0.0, 700.0, 1500.0)))
            if rng.random() < 0.3:
                _sm.put(probe.GetSensorSubsystem(), _power_factor=0.0)
        targets = [None, player]
        for i in range(8):
            where = rng.choice((s, s, s, other))
            targets.append(_ship_at(where, "t%d" % i,
                                    rng.uniform(-5000.0, 5000.0),
                                    rng.uniform(-900.0, 900.0),
                                    rng.uniform(-900.0, 900.0)))
        for k, sen in enumerate((sensors, _sensor(2000.0))):   # the second
            # has no owner
            assert sen.GetSensorRange() == wants(
                "GetSensorRange s%d/%d" % (scene, k))
            for i, t in enumerate(targets):
                for name in ("IsObjectNear", "IsObjectFar", "IsObjectVisible"):
                    c0 = _costs()
                    got = getattr(sen, name)(t)
                    spent = _spent(c0, _costs())
                    want, want_spent = wants(
                        "%s s%d/%d t%d" % (name, scene, k, i))
                    assert (got, type(got)) == (want, int), (scene, name)
                    assert tuple(spent) == want_spent, (scene, name)
                    ones += got
                    asked_n += sum(spent)
    wants.close()
    assert ones > 40 and asked_n > 400           # not all zero, not free


# ── a position read that raises ─────────────────────────────────────────────

def test_a_stale_position_is_swallowed_as_get_xyz_swallowed_it(monkeypatch):
    from engine.appc.transform_store import get_store
    s, player, sensors = _player_in_set(2000.0)
    player.SetTranslateXYZ(100.0, 0.0, 0.0)
    tgt = _ship_at(s, "tgt", 1900.0)
    assert sensors.IsObjectNear(tgt) == 0        # 1800 away: far, not near
    get_store().free(*tgt._xform)
    seen = []
    swallow_observer.intercept(monkeypatch,
                               lambda context, exc: seen.append(
                                   (context, type(exc).__name__)))
    assert sensors.IsObjectNear(tgt) == 1        # read as the origin: 100
    assert seen == [("ship position via GetTranslate", "StaleHandleError"),
                    ("ship position via GetWorldLocation", "StaleHandleError")]


# ── rows may move under the dial read ───────────────────────────────────────

def test_the_dial_read_may_move_every_row(monkeypatch):
    s, player, sensors = _player_in_set(2000.0)
    _probe_at(s, sensors, 4000.0)
    tgt = _ship_at(s, "tgt", 4400.0)             # the probe's near band only
    assert sensors.IsObjectNear(tgt) == 1
    sub_h, ship_h = _h.handle_of(sensors), _h.handle_of(player)
    keep, moved = [], []
    # Each table's free slots are filled by its cheapest row, before the
    # native call: the ship made in the callout then costs one object row.
    row_growth.prepare(sub_h, lambda: SensorSubsystem("pad"), keep)
    row_growth.prepare(ship_h, DamageableObject, keep)

    def get(name):
        if not moved:
            moved.append(row_growth.grow_until_moved(
                sub_h, lambda: SensorSubsystem("pad"), keep))
            moved.append(row_growth.grow_until_moved(
                ship_h, lambda: ShipClass_Create("BirdOfPrey"), keep))
        return 0.5
    monkeypatch.setattr(sensor_dials, "get", get)
    assert sensors.IsObjectNear(tgt) == 1
    assert moved == [True, True]
    assert sensors.probes() != []


# ── threads ─────────────────────────────────────────────────────────────────

def test_off_the_main_thread_the_sensor_entry_refuses():
    """These methods check no thread of their own (probes() answers off
    main when nothing is pruned); the 20k entry they call refuses."""
    s, player, sensors = _player_in_set(2000.0)
    tgt = _ship_at(s, "tgt", 10.0)
    assert sensors.GetSensorRange() == 2000.0
    assert sensors.IsObjectVisible(tgt) == 1
    before = _h.sensor_query_counts()
    out = {}

    def off():
        for name, call in (("GetSensorRange", sensors.GetSensorRange),
                           ("IsObjectFar", lambda: sensors.IsObjectFar(tgt)),
                           ("IsObjectVisible",
                            lambda: sensors.IsObjectVisible(tgt))):
            try:
                out[name] = call()
            except RuntimeError as e:
                out[name] = str(e)
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert "sensor_effective_sensor_range: off the main thread" in out[
        "GetSensorRange"]
    assert "sensor_effective_sensor_range: off the main thread" in out[
        "IsObjectFar"]
    assert "sensor_can_detect: off the main thread" in out["IsObjectVisible"]
    assert _h.sensor_query_counts() == before
