"""Native App layer Stage 3e Task 3 (spec 2026-11-14 §2.4; our design): a
Property row keeps its row whatever hardpoint value a mod writes. Its
MaxCondition, Groups and firing chains each carry an ok flag
(MaxCondition_ok, groups_ok, chains_ok), as power_props_ok and
repair_props_ok already do: a value the row cannot hold is stored neutral
with its flag 0, and every native reader of it refuses, counted.

* MaxCondition_ok 0: the damage chain refuses (`unrepresentable` in
  damage_python_calls()) and the Python body runs.
* groups_ok 0 on a weapon's property, chains_ok 0 on its system's: fire
  control does not fire that system, counted k1_no_fire "property_value".

Stock hardpoints are numeric, so every flag is 1 in stock.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")

from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.properties import SensorProperty  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (HullSubsystem,  # noqa: E402
                                    SensorSubsystem)
from tests.unit import test_native_k1_dispatch as k1  # noqa: E402

_switch = k1._switch     # the dispatch module's per-test reset (autouse)

REASONS = {"class": 0, "unrepresentable": 0, "off_main": 0,
           "by_design": 0}
OK_FLAGS = ("MaxCondition_ok", "groups_ok", "chains_ok")


@pytest.fixture(autouse=True)
def _clean_effects():
    eq.reset()
    yield
    eq.reset()


def _row(prop) -> dict:
    assert handle_of(prop) is not None, "the Property lost its row"
    return _h.combat_dump(handle_of(prop))


def test_bad_max_condition_property_is_refused_not_dropped():
    """MaxCondition "abc": the row stays (flag 0); a SetCondition the
    native chain would answer through GetMaxCondition refuses
    (`unrepresentable`), and the setter does what the deleted Python body
    did up to its first error (C runtime phase 2 Task 9): the value lands,
    then the percentage's float("abc") raises."""
    ship = ShipClass_Create("PropOk")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(500.0)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensors")
    sensor.SetMaxCondition(100.0)
    prop = SensorProperty("Sensors")
    prop.SetMaxCondition(100.0)
    sensor.SetProperty(prop)
    ship.SetSensorSubsystem(sensor)
    nc.configure({})
    assert _row(prop)["MaxCondition_ok"] == 1
    prop.SetMaxCondition("abc")
    row = _row(prop)
    assert row["MaxCondition_ok"] == 0
    assert row["MaxCondition"] == 0.0 and row["MaxCondition_set"] == 0
    assert handle_of(sensor) is not None
    with pytest.raises(ValueError):
        sensor.SetCondition(30.0)
    assert sensor.GetCondition() == 30.0
    want = dict(REASONS, unrepresentable=1)
    assert nc.damage_python_calls() == want
    # A good value back: the flag returns and the chain answers again.
    prop.SetMaxCondition(100.0)
    assert _row(prop)["MaxCondition_ok"] == 1
    sensor.SetCondition(40.0)
    assert sensor.GetCondition() == 40.0
    assert nc.damage_python_calls() == want


_TUBES = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
          ("Ahead", "vorcha", (10.0, 240.0, 5.0), 3.141592653589793))


def _armed(w):
    """The Galaxy's torpedo system holding fire on the Vor'cha ahead, two
    forward tubes loaded."""
    torps = w.ships["Galaxy"].GetTorpedoSystem()
    tubes = k1._weapons(torps)
    for t in tubes:
        t.SetNumReady(0)
    for t in tubes[:2]:
        t.SetSkewFire(1)
        t.SetNumReady(1)
    torps._add_target(w.ships["Ahead"])
    _sm.put(torps, _fire_held=True)
    _sm.put(torps, _held_target=w.ships["Ahead"])
    return torps, tubes


def _refused_once(torps):
    nc.k1_system(torps, 0.0)
    c = nc.counts()["k1_no_fire"]
    assert c.get("property_value", 0) == 1, c
    assert sum(c.values()) == 1, c


def test_bad_groups_property_is_refused_not_dropped(monkeypatch):
    """A tube's Groups mask the row cannot hold (past int64): the row stays
    (groups_ok 0), and its system does not fire, counted."""
    w = k1.World(monkeypatch, True, _TUBES, "prop_ok_groups",
                 player="Galaxy")
    try:
        torps, tubes = _armed(w)
        prop = tubes[0].GetProperty()
        assert _row(prop)["groups_ok"] == 1
        prop.SetGroups(1 << 70)
        row = _row(prop)
        assert row["groups_ok"] == 0 and row["_groups"] == 0
        _refused_once(torps)
        assert tubes[0].GetNumReady() == 1 and tubes[1].GetNumReady() == 1
    finally:
        w.close()


def test_bad_firing_chain_property_is_refused_not_dropped(monkeypatch):
    """A system's firing chains the record could not hold (chains_ok 0,
    stored empty): the system does not fire, counted."""
    w = k1.World(monkeypatch, True, _TUBES, "prop_ok_chains",
                 player="Galaxy")
    try:
        torps, tubes = _armed(w)
        prop = torps.GetProperty()
        assert _row(prop)["chains_ok"] == 1
        # Through the surface a chain is always representable (the C parser
        # keeps single digits; C runtime phase 2 Task 7): the record's flag
        # is written as a mod's unholdable chain would leave it.
        h = handle_of(prop)
        _h.combat_set_id_lists(h, nc._fid("_firing_chains"), [])
        _h.combat_set_i(h, nc._fid("chains_ok"), 0)
        row = _row(prop)
        assert row["chains_ok"] == 0 and list(row["_firing_chains"]) == []
        _refused_once(torps)
        assert tubes[0].GetNumReady() == 1 and tubes[1].GetNumReady() == 1
    finally:
        w.close()


def test_stock_properties_set_every_ok_flag(monkeypatch):
    """Every Property row of two stock ships reads all three flags 1."""
    w = k1.World(monkeypatch, True, _TUBES, "prop_ok_stock",
                 player="Galaxy")
    try:
        # The two ships' own templates (C runtime phase 2 Task 7: a template
        # is a native object that outlives the per-test mirror reset, so the
        # row object table also names templates earlier tests left alive).
        from engine.appc.subsystems import iter_subsystems
        props = []
        for ship in w.ships.values():
            for sub in iter_subsystems(ship):
                prop = sub.GetProperty()
                if prop is not None and prop not in props:
                    props.append(prop)
        assert props
        for prop in props:
            row = _row(prop)
            assert all(row[f] == 1 for f in OK_FLAGS), (prop, row)
        nc.audit_mirror()
        assert nc.audit_failures() == [], nc.audit_failures()
    finally:
        w.close()
