"""The rating's App callbacks are C methods (native App layer Stage 11+12
Task E3; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E3 and §9 R9).

``ShipSubsystem.GetCombinedConditionPercentage`` and
``ShipClass.StartGetSubsystemMatch`` / ``GetNextSubsystemMatch`` /
``EndGetSubsystemMatch`` are method descriptors (no Python frame), the
Python signatures unchanged; the match iterator is a C object. Pinned: the
descriptors and their ``c_getters`` records, the iterator, an override of any
of them NOT used by the native rating path (C runtime phase 2 Task 18;
programme §3.2: the native rating calls their C functions, a Python override
reaches the SDK body only), the frozen Python bodies' results
(``float.hex()``), and what the held table cannot see.
"""
from tests.helpers import sub_members as _sm
import random

import pytest

import App
import AI.Preprocessors as pp

from engine.appc import ai_native, c_getters, subsystem_types
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem, ShipSubsystem
from engine.appc.weapon_subsystems import PhaserSystem
from tests.helpers import ship_members

_h = pytest.importorskip("_dauntless_host")

from engine.appc.ai import PreprocessingAI_Create  # noqa: E402
from engine.appc.objects import ObjectGroup  # noqa: E402

_WEAPON_SLOTS = ("_torpedo_system", "_phaser_system", "_pulse_weapon_system",
                 "_tractor_beam_system")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ai_native, "_force_python", False)
    App.g_kSetManager._sets.clear()
    ai_native.reset_stats()
    yield
    App.g_kSetManager._sets.clear()


def _armed(name):
    s = ShipClass_Create(name)
    s.SetName(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    s.SetHull(hull)
    for slot in _WEAPON_SLOTS:
        ship_members.get(s, slot).SetMaxCondition(400.0)
    sen = s.GetSensorSubsystem()
    sen.SetMaxCondition(100.0)
    sen.SetBaseSensorRange(2000.0)
    return s


def _pair():
    """(set, ours, them, the bound SelectTarget instance of ours)."""
    pSet = App.SetClass_Create()
    pSet.SetName("Rate")
    App.g_kSetManager._sets["Rate"] = pSet
    ours = _armed("Ours")
    pSet.AddObjectToSet(ours, "Ours")
    them = _armed("Them")
    them.SetTranslateXYZ(0.0, 40.0, 0.0)
    pSet.AddObjectToSet(them, "Them")
    group = ObjectGroup()
    group.AddName("Them")
    node = PreprocessingAI_Create(ours, "Select")
    node.SetPreprocessingMethod(pp.SelectTarget(group), "Update")
    inst = node.GetPreprocessingInstance()
    inst.dDamageReceived = {}
    return pSet, ours, them, inst


def _is_c(cls, name):
    return type(cls.__dict__[name]).__name__ == "method_descriptor"


def test_the_four_methods_are_c_method_descriptors():
    assert _is_c(ShipSubsystem, "GetCombinedConditionPercentage")
    for name in ("StartGetSubsystemMatch", "GetNextSubsystemMatch",
                 "EndGetSubsystemMatch"):
        assert _is_c(ShipClass, name), name
    recorded = {(cls.__name__, m) for cls, m, _r in c_getters.INSTALLED}
    assert ("ShipSubsystem", "GetCombinedConditionPercentage") in recorded
    for name in ("StartGetSubsystemMatch", "GetNextSubsystemMatch",
                 "EndGetSubsystemMatch"):
        assert ("ShipClass", name) in recorded


def test_the_iterator_is_a_c_object_and_a_none_filter_is_empty():
    ship = ShipClass_Create("Test")
    it = ship.StartGetSubsystemMatch(App.CT_WEAPON_SYSTEM)
    assert type(it).__name__ == "subsystem_match_iterator"
    assert type(it).__module__ == "_dauntless_host"
    assert iter(it) is it
    empty = ship.StartGetSubsystemMatch(None)
    assert ship.GetNextSubsystemMatch(empty) is None
    assert ship.GetNextSubsystemMatch(None) is None
    assert ship.EndGetSubsystemMatch(empty) is None
    assert ship.EndGetSubsystemMatch() is None
    assert ship.StartGetSubsystemMatch() is not None
    assert ship.GetNextSubsystemMatch(ship.StartGetSubsystemMatch()) is None


def test_the_iterator_is_a_snapshot_taken_at_start():
    ship = ShipClass_Create("Test")
    it = ship.StartGetSubsystemMatch(App.CT_PHASER_SYSTEM)
    first = ship.GetNextSubsystemMatch(it)
    assert isinstance(first, PhaserSystem)
    ship_members.put(ship, _phaser_system=None)
    assert ship.GetNextSubsystemMatch(it) is None
    # a snapshot of the slots: a later Start sees the change
    again = ship.StartGetSubsystemMatch(App.CT_PHASER_SYSTEM)
    assert ship.GetNextSubsystemMatch(again) is None


def test_a_python_iterator_still_works_and_a_non_iterator_raises():
    ship = ShipClass_Create("Test")
    sub = ship.GetHull()
    assert ship.GetNextSubsystemMatch(iter([sub])) is sub
    with pytest.raises(TypeError):
        ship.GetNextSubsystemMatch(5)
    with pytest.raises(TypeError):
        ship.StartGetSubsystemMatch(App.CT_WEAPON_SYSTEM, 1)


def _old_start(self, match_type=None):
    """The frozen Python body StartGetSubsystemMatch had before E3."""
    if match_type is None:
        return iter(())
    # The raw slots, as the body read them (ship_members: the record, never
    # a getter a subclass could override).
    candidates = [ship_members.get(self, name) for name in (
        "_sensor_subsystem", "_impulse_engine_subsystem",
        "_warp_engine_subsystem", "_torpedo_system",
        "_phaser_system", "_pulse_weapon_system",
        "_tractor_beam_system", "_shield_subsystem",
        "_power_subsystem", "_repair_subsystem",
        "_cloaking_subsystem", "_hull")]
    target_class = subsystem_types.subsystem_class_for_ct(match_type)
    if target_class is None:
        return iter(())
    return iter([s for s in candidates
                 if s is not None and isinstance(s, target_class)])


def _drain(ship, it):
    out = []
    sub = ship.GetNextSubsystemMatch(it)
    while sub is not None:
        out.append(sub)
        sub = ship.GetNextSubsystemMatch(it)
    return out


def test_every_filter_shape_matches_the_frozen_python_body():
    ship = ShipClass_Create("Test")
    ship.SetHull(HullSubsystem("Hull"))
    ct_names = [n for n in dir(App) if n.startswith("CT_")]
    filters = [getattr(App, n) for n in ct_names]
    filters += [None, 7, True, False, 0, -1, 2 ** 70, 1.5, "x",
                PhaserSystem, App.HullProperty, object()]
    for f in filters:
        want = list(_old_start(ship, f))
        got = _drain(ship, ship.StartGetSubsystemMatch(f))
        assert [id(s) for s in got] == [id(s) for s in want], f


def test_the_filter_resolves_through_the_held_function_for_non_ints():
    """A Property class in the tag slot (a pre-flip save) is normalised by
    the held subsystem_class_for_ct; the table answers exact ints."""
    ship = ShipClass_Create("Test")
    ship.SetHull(HullSubsystem("Hull"))
    assert _drain(ship, ship.StartGetSubsystemMatch(App.HullProperty)) == \
        [ship.GetHull()]
    assert _drain(ship, ship.StartGetSubsystemMatch(True)) == []


def test_combined_condition_equals_the_python_body_hex():
    rng = random.Random(11)
    for _ in range(200):
        sub = HullSubsystem("Hull")
        mx = rng.choice([0.0, -3.0, 1.0, 300.0, 1000.0, 7.25, 1e-300])
        sub.SetMaxCondition(mx)
        _sm.put(sub, _condition=mx * rng.choice([0.0, 0.1, 0.3333333333333333, 1.0,
                                          1.7]))
        want = sub.GetConditionPercentage()
        got = sub.GetCombinedConditionPercentage()
        assert type(got) is type(want)
        assert got.hex() == want.hex()


def test_combined_condition_calls_the_percentages_c_function():
    """C runtime phase 2 Task 9 (programme spec §3.2): native code calls
    GetConditionPercentage's C function; a subclass override or an instance
    attribute changes Python callers only."""
    class Fixed(HullSubsystem):
        def GetConditionPercentage(self):
            return 0.125
    sub = Fixed("Hull")
    assert sub.GetConditionPercentage() == 0.125
    assert sub.GetCombinedConditionPercentage() == 1.0
    sub = HullSubsystem("Hull")
    sub.GetConditionPercentage = lambda: 0.5
    assert sub.GetCombinedConditionPercentage() == 1.0


def test_a_subclass_overriding_combined_condition_is_not_seen_by_the_rating():
    """The native rating calls GetCombinedConditionPercentage's C function
    (C runtime phase 2 Task 18; method_table.h THE RULE): a hull class's
    Python override reaches the SDK body only."""
    class Half(HullSubsystem):
        def GetCombinedConditionPercentage(self):
            return 0.5

    pSet, ours, them, inst = _pair()
    stock = inst.GetTargetRating(them)
    ship_members.put(them, _hull=Half("Hull"))
    them.GetHull().SetMaxCondition(1000.0)
    r = inst.GetTargetRating(them)
    assert r.hex() == stock.hex()
    assert pp.SelectTarget.GetTargetRating(inst, them) != stock
    s = ai_native.stats()["select"]
    assert s["native"] >= 2 and s["python"] == 0, s


def test_a_ship_overriding_the_match_methods_is_not_used_by_the_rating(monkeypatch):
    """The native rating calls StartGetSubsystemMatch / GetNext / End's C
    functions (C runtime phase 2 Task 18; method_table.h THE RULE): an
    override on the ship's class is what the SDK body calls, never the
    native rating."""
    calls = []
    real_start = ShipClass.StartGetSubsystemMatch
    real_next = ShipClass.GetNextSubsystemMatch

    class Spy(ShipClass):
        def StartGetSubsystemMatch(self, match_type=None):
            calls.append("start")
            return real_start(self, match_type)

        def GetNextSubsystemMatch(self, iterator=None):
            calls.append("next")
            return real_next(self, iterator)

    pSet, ours, them, inst = _pair()
    stock = inst.GetTargetRating(them)
    them.__class__ = Spy
    calls.clear()
    r = inst.GetTargetRating(them)
    assert r.hex() == stock.hex()
    assert calls == [], calls
    assert pp.SelectTarget.GetTargetRating(inst, them).hex() == stock.hex()
    assert "start" in calls and "next" in calls, calls
    s = ai_native.stats()["select"]
    assert s["python"] == 0, s


def test_the_iterator_is_gc_tracked_and_traverses_its_items():
    """F-2: the iterator holds strong references to subsystems, so it is
    GC-tracked and tp_traverse reports them (the list_iterator it replaced
    did): a cycle through one (an iterator kept on a subsystem it holds) is
    then visible to the collector. (Not tested by a weakref going None: every
    subsystem is also held by the row object table until the mirror clears,
    so no object here is ever garbage; the traverse is what the collector
    sees.) A spent iterator holds nothing."""
    import gc
    ship = ShipClass_Create("Cycle")
    hull = HullSubsystem("Hull")
    ship.SetHull(hull)
    it = ship.StartGetSubsystemMatch(App.CT_HULL_SUBSYSTEM)
    hull._kept_iter = it
    assert gc.is_tracked(it)
    assert any(r is hull for r in gc.get_referents(it))
    assert any(r is it for r in gc.get_referents(hull.__dict__))
    assert next(it) is hull
    assert not any(r is hull for r in gc.get_referents(it))
    gc.collect()                      # the traverse and clear run: no crash
