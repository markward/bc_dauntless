"""Ruling CPA-81 (T20 slice 20-G5a commit C2; review cpa-review-20-G1-Y.md
I-2): the subsystem record's TEST-ONLY raw writer
(`_dauntless_host.subsystem_set_members`, tests/helpers/sub_members.put)
refuses what the deleted owned kinds' setters refused, as they refused it:
TypeError "<name> cannot hold '<type>': <why>", counted in
setter_refusals() under the member's name, nothing written. The cases are
the retired kind tests' (test_owned_kinds_7b.py at de5b875c7^:
test_vec_tuple_refusals, test_ids_refusals, test_slot_map_refusals_and_
round_trip) and OwnedFloatList's `_floats` rule. Before this, a 3-number
colour was taken and read None, a "1" component was taken, a float list of
strs raised ValueError, an id or slot of 2**70 leaked OverflowError."""
import re
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from tests.helpers import sub_members as _sm

BIG = 2 ** 70


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _refused(sub, name, bad, why):
    """Writing `bad` raises the counted TypeError with `why`, and the member
    reads as it did."""
    before = _h.setter_refusals().get(name, 0)
    was = _sm.get(sub, name)
    with pytest.raises(TypeError) as e:
        _sm.put(sub, **{name: bad})
    assert str(e.value) == "%s cannot hold %r: %s" % (
        name, type(bad).__name__, why), str(e.value)
    assert _h.setter_refusals().get(name, 0) == before + 1, name
    assert _sm.get(sub, name) == was, (name, bad)


def _bank():
    from engine.appc.weapon_subsystems import PhaserBank
    return PhaserBank("Refusals bank")


# ── OwnedVecTuple(4): the beam colours ──────────────────────────────────────

@pytest.mark.parametrize("name", ["_outer_shell_color", "_inner_core_color"])
@pytest.mark.parametrize("bad, why", [
    ((1.0, 1.0, 1.0), "{n} needs 4 numbers, not 'tuple'"),
    ([], "{n} needs 4 numbers, not 'list'"),
    (None, "{n} is not optional"),
    ("abcd", "{n} needs 4 numbers, not 'str'"),
    ((1.0, "1", 1.0, 1.0), "not a number: 'str'"),
    ((1.0, 1.0, 1.0, 1.0, 1.0), "{n} needs 4 numbers, not 'tuple'"),
    (5, "{n} needs 4 numbers, not 'int'"),
    ((1.0, 1.0, BIG ** 20, 1.0), "int too large to convert to float"),
], ids=["three", "empty", "none", "str", "str_component", "five", "int",
        "overflow"])
def test_a_colour_the_record_cannot_hold_is_refused(name, bad, why):
    sub = _bank()
    _sm.put(sub, **{name: (0.5, 0.25, 0.125, 1.0)})
    _refused(sub, name, bad, why.format(n=name))


def test_a_colour_takes_a_list_or_tuple_of_four_ints_and_floats():
    sub = _bank()
    _sm.put(sub, _outer_shell_color=[1, 0.5, 0.25, True])
    got = _sm.get(sub, "_outer_shell_color")
    assert got == (1.0, 0.5, 0.25, 1.0)
    assert all(type(c) is float for c in got)
    _sm.put(sub, _inner_core_color=(0, 0, 0, 0))
    assert _sm.get(sub, "_inner_core_color") == (0.0, 0.0, 0.0, 0.0)


# ── OwnedFloatList: the shield faces, a tube's slot lists ───────────────────

def _shields():
    from engine.appc.subsystems import ShieldSubsystem
    return ShieldSubsystem("Refusals shields")


@pytest.mark.parametrize("name", ["_max_shields", "_current_shields",
                                  "_charge_per_second"])
@pytest.mark.parametrize("bad, why", [
    (["x"] * 6, "not a number: 'str'"),
    ("abcdef", "not a list: 'str'"),
    (None, "not a list: 'NoneType'"),
    ((float(i) for i in range(6)), "not a list: 'generator'"),
    ([1.0, b"1", 1.0, 1.0, 1.0, 1.0], "not a number: 'bytes'"),
    ([1.0, None, 1.0, 1.0, 1.0, 1.0], "not a number: 'NoneType'"),
], ids=["strs", "str", "none", "generator", "bytes", "none_item"])
def test_a_float_list_the_record_cannot_hold_is_refused(name, bad, why):
    sub = _shields()
    _sm.put(sub, **{name: [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]})
    _refused(sub, name, bad, why)


def test_a_float_list_past_a_double_raises_float_s_overflow_uncounted():
    """OwnedFloatList caught TypeError only: float()'s OverflowError went
    through, counted nowhere, nothing written."""
    sub = _shields()
    before = dict(_h.setter_refusals())
    with pytest.raises(OverflowError):
        _sm.put(sub, _max_shields=[1.0, BIG ** 20, 1.0, 1.0, 1.0, 1.0])
    assert _h.setter_refusals() == before


def test_a_tube_s_slot_lists_are_float_lists_too():
    from engine.appc.weapon_subsystems import TorpedoTube
    tube = TorpedoTube("Refusals tube")
    _sm.put(tube, _reload_timers=[0.0, 1.5])
    assert _sm.get(tube, "_reload_timers") == (0.0, 1.5)
    _refused(tube, "_reload_timers", ["1"], "not a number: 'str'")
    _refused(tube, "_reload_advanced_at", {0.0: 1}, "not a list: 'dict'")


def test_a_list_or_tuple_subclass_is_no_list_or_tuple():
    """`type(value) not in (list, tuple)` (fix round 1, review Y m-3): a
    namedtuple colour and a list-subclass float list are refused."""
    import collections
    C = collections.namedtuple("C", "r g b a")
    sub = _bank()
    _sm.put(sub, _outer_shell_color=(0.5, 0.25, 0.125, 1.0))
    _refused(sub, "_outer_shell_color", C(1.0, 1.0, 1.0, 1.0),
             "_outer_shell_color needs 4 numbers, not 'C'")

    class L(list):
        pass
    shields = _shields()
    _sm.put(shields, _max_shields=[1.0] * 6)
    _refused(shields, "_max_shields", L([1.0] * 6), "not a list: 'L'")


# ── OwnedIds: a sensor array's known objects (set) and probes (list) ───────

def _sensors():
    from engine.appc.subsystems import SensorSubsystem
    return SensorSubsystem("Refusals sensors")


@pytest.mark.parametrize("name", ["_known_objects", "_probe_ids"])
@pytest.mark.parametrize("bad, why", [
    (None, "'NoneType' object is not iterable"),
    (5, "'int' object is not iterable"),
    (["a"], "not an int id: 'str'"),
    ([1.5], "not an int id: 'float'"),
    ([BIG], "%d does not fit the int64 row" % BIG),
    ([-BIG], "%d does not fit the int64 row" % -BIG),
    (("1",), "not an int id: 'str'"),
], ids=["none", "int", "str", "float", "big", "minus_big", "str_tuple"])
def test_an_id_list_the_record_cannot_hold_is_refused(name, bad, why):
    sub = _sensors()
    _sm.put(sub, **{name: [1]})
    _refused(sub, name, bad, why)


def test_an_id_iterator_raising_midway_is_refused():
    """OwnedIds' `except (TypeError, OverflowError)` around the whole loop
    (fix round 1, review Y m-3): a TypeError the iterator raises midway is
    a counted refusal, its text the why."""
    sub = _sensors()
    _sm.put(sub, _probe_ids=[7])

    def gen():
        yield 1
        raise TypeError("midway")
    _refused(sub, "_probe_ids", gen(), "midway")


def test_an_id_list_takes_any_iterable_of_ints_within_int64():
    sub = _sensors()
    _sm.put(sub, _known_objects={5, 3, 9}, _probe_ids=iter([4, 2, 4]))
    assert _sm.get(sub, "_known_objects") == (3, 5, 9)    # sorted, unique
    assert _sm.get(sub, "_probe_ids") == (4, 2, 4)
    _sm.put(sub, _probe_ids=[2 ** 63 - 1, -2 ** 63, True])
    assert _sm.get(sub, "_probe_ids") == (2 ** 63 - 1, -2 ** 63, 1)
    _refused(sub, "_probe_ids", [2 ** 63], "%d does not fit the int64 row"
             % 2 ** 63)


# ── OwnedSlotMap: a torpedo system's ammo by slot ───────────────────────────

def _torpedoes():
    from engine.appc.weapon_subsystems import TorpedoAmmoType, TorpedoSystem
    system = TorpedoSystem("Refusals torpedoes")
    ammo = TorpedoAmmoType("Refusals photon",
                           script="Tactical.Projectiles.PhotonTorpedo")
    return system, ammo


def test_a_slot_map_the_record_cannot_hold_is_refused():
    system, ammo = _torpedoes()
    _sm.put(system, _ammo_by_slot={0: ammo})
    for bad, why in (
            (None, "'NoneType' object has no attribute 'items'"),
            ([ammo], "'list' object has no attribute 'items'"),
            ({"0": ammo}, "not an int slot: 'str'"),
            ({BIG: ammo}, "%d does not fit the int64 row" % BIG),
            ({1.0: ammo}, "not an int slot: 'float'")):
        _refused(system, "_ammo_by_slot", bad, why)


def test_a_slot_map_unpacks_each_pair_as_the_deleted_kind_did():
    """`for slot, ammo in value.items()` (fix round 1, reviews X m3 / Y m-2):
    any 2-item iterable is a pair (a list pair accepted); a pair of another
    length is unpacking's ValueError, which the deleted kind's `except
    (TypeError, OverflowError, AttributeError)` let through UNCOUNTED; a
    pair that is no iterable is unpacking's TypeError, refused."""
    system, ammo = _torpedoes()

    class Pairs:
        def __init__(self, pairs):
            self.pairs = pairs

        def items(self):
            return self.pairs
    _sm.put(system, _ammo_by_slot=Pairs([[2, ammo]]))
    assert _sm.get(system, "_ammo_by_slot") == {2: ammo}
    before = dict(_h.setter_refusals())
    with pytest.raises(ValueError, match=r"^too many values to unpack "
                                         r"\(expected 2\)$"):
        _sm.put(system, _ammo_by_slot=Pairs([(3, ammo, 3)]))
    with pytest.raises(ValueError, match=r"^not enough values to unpack "
                                         r"\(expected 2, got 1\)$"):
        _sm.put(system, _ammo_by_slot=Pairs([(3,)]))
    assert _h.setter_refusals() == before
    assert _sm.get(system, "_ammo_by_slot") == {2: ammo}
    _refused(system, "_ammo_by_slot", Pairs([5]),
             "cannot unpack non-iterable int object")


def test_a_slot_map_takes_a_mapping_of_int_slots():
    system, ammo = _torpedoes()

    class Mapping:
        def items(self):
            return [(2, ammo), (True, None)]
    _sm.put(system, _ammo_by_slot=Mapping())
    assert _sm.get(system, "_ammo_by_slot") == {2: ammo, 1: None}
    _sm.put(system, _ammo_by_slot={0: ammo, 4: None})
    assert _sm.get(system, "_ammo_by_slot") == {0: ammo, 4: None}


# ── THE MAIN-THREAD RULE: checked before a refusal is counted ───────────────

@pytest.mark.parametrize("make, name, bad", [
    (_bank, "_outer_shell_color", (1.0, 1.0, 1.0)),
    (_shields, "_charge_per_second", ["x"] * 6),
    (_sensors, "_known_objects", [BIG]),
    (lambda: _torpedoes()[0], "_ammo_by_slot", {"0": None}),
], ids=["colour", "float_list", "ids", "slot_map"])
def test_off_the_main_thread_a_bad_value_is_the_thread_s_refusal(make, name,
                                                                 bad):
    sub = make()
    before = dict(_h.setter_refusals())
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match=re.escape("subsystem_set_members: a "
                                           "subsystem's record is written "
                                           "on the main thread only")):
            _sm.put(sub, **{name: bad})
    finally:
        _h.test_set_main_ident(None)
    assert _h.setter_refusals() == before


# ── THE MAIN-THREAD RULE: checked before any value is converted ─────────────

def _engage_armed(ran):
    """A tractor system's engage state: a hold point whose x coordinate's
    float() records that it ran."""
    from engine.appc.math import TGPoint3
    from engine.appc.weapon_subsystems import TractorBeamSystem

    class Coordinate:
        def __float__(self):
            ran.append("float")
            return 7.0
    system = TractorBeamSystem("Refusals tractors")
    _sm.put(system, _engage_state={"hold_point": TGPoint3(1.0, 2.0, 3.0)})
    point = TGPoint3()
    point.x = Coordinate()
    return system, "_engage_state", {"hold_point": point}


def _queue_armed(ran):
    """A repair bay's queue: an iterable whose iteration records that it
    ran."""
    from engine.appc.subsystems import RepairSubsystem, ShipSubsystem
    bay = RepairSubsystem("Refusals bay")
    _sm.put(bay, _queue=(ShipSubsystem("Queued"),))
    other = ShipSubsystem("Other")

    class Members:
        def __iter__(self):
            ran.append("iter")
            return iter((other,))
    return bay, "_queue", Members()


def _read(sub, name):
    got = _sm.get(sub, name)
    if name == "_engage_state":
        return {k: (p.x, p.y, p.z) for k, p in got.items()}
    return tuple(got)


@pytest.mark.parametrize("arm", [_engage_armed, _queue_armed],
                         ids=["engage_state", "queue"])
def test_off_the_main_thread_no_value_is_converted(arm):
    """Ruling T20-40 (20-M M2, FN-4): subsystem_set_members checks the
    thread before its member loop, so off the main thread a value's
    conversion (a coordinate's float(), a queue's iteration) never runs and
    the armed pre-value is intact."""
    ran = []
    sub, name, value = arm(ran)
    before = _read(sub, name)
    assert before and ran == []
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match=re.escape("subsystem_set_members: a "
                                           "subsystem's record is written "
                                           "on the main thread only")):
            _sm.put(sub, **{name: value})
    finally:
        _h.test_set_main_ident(None)
    assert ran == []
    assert _read(sub, name) == before
    _sm.put(sub, **{name: value})           # on the main thread: written
    assert ran and _read(sub, name) != before
