"""The ship's cached shield hull box and its AI due stamp are native record
members (C runtime phase 2, T20 slice 20-M2; Ruling AUD-7;
native/src/host/ships_native.h).

`ShipClass._set_shield_hull_box(box)` (an EXTENSION, decision M2-1) is the
realize step's write (host_loop._cache_shield_hull_box);
`_dauntless_host.ship_shield_hull_box(ship)` is combat._hull_box_for's read
and `ship_ai_walk_due(ship)` the AI inspector's. The deleted owned
descriptors' rules hold: the box is None or exactly (centre, half extents),
anything else refused (TypeError, counted, nothing written); writes refuse
off the main thread first; the members park with the record.
"""
import math
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import combat
from engine.appc import native_combat as nc
from engine.appc.objects import DamageableObject
from engine.appc.ships import ShipClass
from tests.helpers import row_growth, ship_members
from tests.helpers.rowless import forget_row

BOX = ((0.5, -1.0, 0.25), (3.0, 7.0, 1.5))


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _ship():
    return App.ShipClass_Create("Boxed")


def _dump(ship):
    return _h.combat_dump(_h.handle_of(ship))


def _row_box(ship):
    d = _dump(ship)
    return (d["hull_box_set"], tuple(d["_shield_hull_box_center"]),
            tuple(d["_shield_hull_box_half"]))


def test_the_setter_is_a_ship_class_method_table_entry_and_no_attribute_is_left():
    d = vars(ShipClass)["_set_shield_hull_box"]
    assert type(d).__name__ == "method_descriptor"
    owner, installed_as, _reads = _h.method_getter_target(d)
    assert (owner, installed_as) == (ShipClass, "_set_shield_hull_box")
    for name in ("_shield_hull_box", "_ai_next_walk_due"):
        for cls in ShipClass.__mro__:
            assert name not in vars(cls), (cls.__name__, name)
        assert name not in vars(_ship())


@pytest.mark.parametrize("value, want", [
    (BOX, (1, BOX[0], BOX[1])),
    ([[0, 1, True], (3, 4.5, 5)], (1, (0.0, 1.0, 1.0), (3.0, 4.5, 5.0))),
    (None, (0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))),
])
def test_the_setter_writes_the_record_and_the_reads_answer_it(value, want):
    ship = _ship()
    assert _row_box(ship) == (0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    assert _h.ship_shield_hull_box(ship) is None
    ship._set_shield_hull_box(BOX)
    assert ship._set_shield_hull_box(value) is None
    assert _row_box(ship) == want
    read = None if value is None else (want[1], want[2])
    assert _h.ship_shield_hull_box(ship) == read
    assert ship_members.get(ship, "_shield_hull_box") == read
    assert "_shield_hull_box" not in vars(ship)


@pytest.mark.parametrize("bad", [
    "malformed", ((1.0, 2.0), (3.0, 4.0, 5.0)), ((1.0, 2.0, 3.0),),
    ((1.0, 2.0, 3.0), (4.0, 5.0, "6")), 7.0, (BOX[0], BOX[1], BOX[1]),
    (iter(BOX[0]), BOX[1]), ((1.0, 2.0, None), BOX[1]),
    ((1.0, 2.0, 10 ** 400), BOX[1])])
@pytest.mark.parametrize("via", ["setter", "put"])
def test_anything_else_is_refused_counted_and_writes_nothing(bad, via):
    ship = _ship()
    ship._set_shield_hull_box(BOX)
    before = _h.setter_refusals().get("_shield_hull_box", 0)
    with pytest.raises(TypeError, match="_shield_hull_box cannot hold"):
        if via == "setter":
            ship._set_shield_hull_box(bad)
        else:
            ship_members.put(ship, _shield_hull_box=bad)
    assert _h.setter_refusals().get("_shield_hull_box", 0) == before + 1
    assert _row_box(ship) == (1, BOX[0], BOX[1])


@pytest.mark.parametrize("via", ["setter", "put", "put-due"])
def test_an_off_main_write_refuses_first_and_writes_nothing(via):
    """THE MAIN-THREAD RULE before the value is looked at: a value the
    record cannot hold is refused as an off-main write (RuntimeError), not
    as a bad value (TypeError, counted), and a number is never asked for."""
    asked = []

    class SpyFloat:
        def __float__(self):
            asked.append("float")
            return 1.0

    ship = _ship()
    ship._set_shield_hull_box(BOX)
    ship_members.put(ship, _ai_next_walk_due=4.5)
    before = repr(sorted(_dump(ship).items()))
    counted = dict(_h.setter_refusals())
    errors = []

    def off():
        try:
            if via == "setter":
                ship._set_shield_hull_box("malformed")
            elif via == "put":
                _h.ship_set_members(ship, _shield_hull_box="malformed")
            else:
                _h.ship_set_members(ship, _ai_next_walk_due=SpyFloat())
        except Exception as e:      # noqa: BLE001 - its type is the pin
            errors.append(e)

    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert "off the main thread" in str(errors[0])
    if via == "setter":
        assert str(errors[0]).startswith("ShipClass._set_shield_hull_box:")
    assert asked == []
    assert dict(_h.setter_refusals()) == counted
    nc.drain()                  # nothing was queued
    assert repr(sorted(_dump(ship).items())) == before
    # Off the main thread the READS answer (no thread check).
    got = []
    t = threading.Thread(target=lambda: got.append(
        (_h.ship_shield_hull_box(ship), _h.ship_ai_walk_due(ship))))
    t.start()
    t.join()
    assert got == [(BOX, 4.5)]


def test_the_box_lands_on_its_row_after_a_component_moved_it():
    """The record is fetched after the conversions: a component whose
    __float__ grows the Object table (the row moves) still lands."""
    ship = _ship()
    mover = row_growth.Mover(0, _h.handle_of(ship), DamageableObject)

    class MovingInt(int):
        def __float__(self):
            mover._move()
            return 2.5

    ship._set_shield_hull_box(((1.0, MovingInt(2), 3.0), BOX[1]))
    assert mover.moved
    assert _row_box(ship) == (1, (1.0, 2.5, 3.0), BOX[1])


def test_the_box_and_the_due_stamp_park_with_the_record_and_come_back():
    ship = _ship()
    ship._set_shield_hull_box(BOX)
    ship_members.put(ship, _ai_next_walk_due=12.5)
    forget_row(ship)
    assert _h.handle_of(ship) is None
    assert _h.ship_shield_hull_box(ship) == BOX
    assert _h.ship_ai_walk_due(ship) == 12.5
    # A parked write is the record's, and comes back with the row.
    ship._set_shield_hull_box((BOX[1], BOX[0]))
    ship_members.put(ship, _ai_next_walk_due=20.25)
    nc.register(ship, "Object")
    assert _row_box(ship) == (1, BOX[1], BOX[0])
    assert _dump(ship)["ai_next_walk_due"] == 20.25
    assert "_shield_hull_box" not in vars(ship)
    assert "_ai_next_walk_due" not in vars(ship)


def test_the_readers_refuse_what_is_no_object_class():
    class Duck:
        _shield_hull_box = BOX
        _ai_next_walk_due = 3.0

    for fn in (_h.ship_shield_hull_box, _h.ship_ai_walk_due):
        with pytest.raises(TypeError, match=r"no native record \(Duck\)"):
            fn(Duck())
    from engine.appc.subsystems import HullSubsystem
    with pytest.raises(TypeError, match="no native record"):
        _h.ship_shield_hull_box(HullSubsystem("Hull"))


# ── the due stamp ────────────────────────────────────────────────────────────

def test_the_due_stamp_reads_none_until_stamped_and_the_raw_read_nan():
    ship = _ship()
    assert _h.ship_ai_walk_due(ship) is None
    assert math.isnan(ship_members.get(ship, "_ai_next_walk_due"))
    ship_members.put(ship, _ai_next_walk_due=3)
    assert _dump(ship)["ai_next_walk_due"] == 3.0
    assert _h.ship_ai_walk_due(ship) == 3.0
    assert type(ship_members.get(ship, "_ai_next_walk_due")) is float
    ship_members.put(ship, _ai_next_walk_due=float("nan"))
    assert _h.ship_ai_walk_due(ship) is None


@pytest.mark.parametrize("bad", ["soon", b"1.5", None, object()])
def test_a_due_stamp_the_record_cannot_hold_is_refused(bad):
    ship = _ship()
    ship_members.put(ship, _ai_next_walk_due=3.0)
    with pytest.raises(TypeError, match="_ai_next_walk_due cannot hold"):
        ship_members.put(ship, _ai_next_walk_due=bad)
    assert _dump(ship)["ai_next_walk_due"] == 3.0


# ── the engine's readers and writer ──────────────────────────────────────────

def test_the_realize_cache_writes_the_scaled_box_through_the_setter():
    from engine.host_loop import BC_MODEL_SCALE, _cache_shield_hull_box
    ship = _ship()
    _cache_shield_hull_box(ship, (1.0, -2.0, 4.0), (8.0, 16.0, 32.0))
    s = BC_MODEL_SCALE
    assert _row_box(ship) == (1, (1.0 * s, -2.0 * s, 4.0 * s),
                              (8.0 * s, 16.0 * s, 32.0 * s))


def test_hull_box_for_reads_a_ships_record_and_never_its_attribute():
    """combat._hull_box_for routes by type: a ShipClass's box is its
    record's (an instance attribute of the old name is not consulted); what
    is no ShipClass by its real type has no hull box (None), whatever it
    carries or claims."""
    ship = _ship()
    assert combat._hull_box_for(ship) is None
    ship.__dict__["_shield_hull_box"] = BOX     # a dead write: not read
    assert combat._hull_box_for(ship) is None
    del ship.__dict__["_shield_hull_box"]
    ship._set_shield_hull_box(BOX)
    assert combat._hull_box_for(ship) == BOX
    ship.SetScale(2.0)
    assert combat._hull_box_for(ship) == (
        tuple(2.0 * v for v in BOX[0]), tuple(2.0 * v for v in BOX[1]))

    class Double:
        _shield_hull_box = BOX

        def GetScale(self):
            return 1.0

    assert combat._hull_box_for(Double()) is None
    assert combat._hull_box_for(object()) is None

    class Claimer(Double):
        """Claims ShipClass through __class__ (as Mock(spec=...) does)."""
        __class__ = ShipClass

    assert isinstance(Claimer(), ShipClass)
    assert combat._hull_box_for(Claimer()) is None


def test_the_ai_inspector_reads_the_due_stamp_from_the_record():
    from engine.ui import ai_inspector_model
    ship = _ship()
    assert ai_inspector_model._walk_due_of(ship) is None
    ship_members.put(ship, _ai_next_walk_due=7.5)
    assert ai_inspector_model._walk_due_of(ship) == 7.5

    class Double:
        _ai_next_walk_due = 1.0

    assert ai_inspector_model._walk_due_of(Double()) is None
