"""The shuttle record is C (C runtime phase 2 T19b S7a, Ruling T19b-2 D7-1;
native/src/host/shuttle_native.h): `shuttle_service.Shuttle` is the C type
`_dauntless_host.ShuttleRecord`, with the deleted dataclass's fields and
defaults. `phase` and `leg` hold a Phase CODE and read back the cached enum
member (the service and its tests compare them with `is`)."""
import pytest

import _dauntless_host as _h
from engine.systems import shuttle_service as ss


def _rec():
    return ss.Shuttle(index=3, name="SB12 Shuttle 3")


def test_the_record_is_the_c_type():
    assert ss.Shuttle is _h.ShuttleRecord
    assert type(_rec()) is _h.ShuttleRecord


def test_defaults_are_the_old_dataclass_defaults():
    s = _rec()
    assert s.index == 3 and s.name == "SB12 Shuttle 3"
    assert s.phase is ss.Phase.DOCKED
    assert s.ship is None
    assert s.timer == 0.0 and type(s.timer) is float
    assert s.dock_name is None
    assert s.bearing_accum == 0.0 and type(s.bearing_accum) is float
    assert s.bearing_prev is None
    assert s.orbit_slot == 0 and type(s.orbit_slot) is int
    assert s.leave_at == 0.0 and type(s.leave_at) is float
    assert s.ai is None
    assert s.leg is None
    assert s.bay_station is None
    assert s.dock_mask is None
    assert s.held is False
    assert s.held_seq == 0 and type(s.held_seq) is int
    assert s.killer is None


def test_index_and_name_are_required_and_fields_take_positions():
    with pytest.raises(TypeError):
        ss.Shuttle(index=1)
    with pytest.raises(TypeError):
        ss.Shuttle(name="x")
    s = ss.Shuttle(2, "SB12 Shuttle 2", ss.Phase.CIRCLING, None, 5.5)
    assert (s.index, s.name, s.phase, s.timer) == (
        2, "SB12 Shuttle 2", ss.Phase.CIRCLING, 5.5)
    s = ss.Shuttle(index=4, name="n", held=True, killer="Bird")
    assert s.held is True and s.killer == "Bird"


def test_every_field_round_trips():
    s = _rec()
    ship, ai, station, dock = object(), object(), object(), object()
    s.ship = ship
    s.timer = 12.25
    s.dock_name = "Dry Dock2"
    s.bearing_accum = 1.5
    s.bearing_prev = (1.0, 2.0, 3.0)
    s.orbit_slot = 2
    s.leave_at = 6.5
    s.ai = ai
    s.leg = ss.Phase.TO_DOCK
    s.bay_station = station
    s.dock_mask = dock
    s.held = True
    s.held_seq = 7
    s.killer = "Bird of Prey"
    s.index = 9
    s.name = "renamed"
    assert s.ship is ship and s.ai is ai
    assert s.bay_station is station and s.dock_mask is dock
    assert s.timer == 12.25 and s.dock_name == "Dry Dock2"
    assert s.bearing_accum == 1.5 and s.bearing_prev == (1.0, 2.0, 3.0)
    assert s.orbit_slot == 2 and s.leave_at == 6.5
    assert s.leg is ss.Phase.TO_DOCK
    assert s.held is True and s.held_seq == 7 and s.killer == "Bird of Prey"
    assert s.index == 9 and s.name == "renamed"
    s.leg = None
    s.dock_name = None
    assert s.leg is None and s.dock_name is None


def test_an_int_write_to_a_float_field_reads_back_a_float():
    """The dataclass kept the int; the record holds a double (documented:
    every reader compares numbers with == or approx)."""
    s = _rec()
    s.timer = 5
    s.bearing_accum = 2
    s.leave_at = 3
    assert (s.timer, s.bearing_accum, s.leave_at) == (5.0, 2.0, 3.0)
    assert all(type(v) is float for v in (s.timer, s.bearing_accum, s.leave_at))


@pytest.mark.parametrize("phase", list(ss.Phase), ids=lambda p: p.name)
def test_phase_reads_back_the_member_itself(phase):
    s = _rec()
    s.phase = phase
    assert s.phase is phase
    s.leg = phase
    assert s.leg is phase


@pytest.mark.parametrize("bad", [None, 1, "DOCKED", 0, object()],
                         ids=["None", "int", "str", "zero", "object"])
def test_a_phase_write_that_is_not_a_member_raises(bad):
    s = _rec()
    s.phase = ss.Phase.CIRCLING
    with pytest.raises(TypeError):
        s.phase = bad
    assert s.phase is ss.Phase.CIRCLING


@pytest.mark.parametrize("bad", [1, "DOCKED", object()], ids=["int", "str", "object"])
def test_a_leg_write_that_is_neither_none_nor_a_member_raises(bad):
    s = _rec()
    s.leg = ss.Phase.WAITING
    with pytest.raises(TypeError):
        s.leg = bad
    assert s.leg is ss.Phase.WAITING


def test_wrong_number_types_raise_and_fields_cannot_be_deleted():
    s = _rec()
    with pytest.raises(TypeError):
        s.timer = "soon"
    with pytest.raises(TypeError):
        s.orbit_slot = 1.5
    with pytest.raises(TypeError):
        del s.ship
    assert s.timer == 0.0 and s.orbit_slot == 0 and s.ship is None


def test_repr_names_the_shuttle():
    text = repr(_rec())
    assert "SB12 Shuttle 3" in text and "DOCKED" in text and "3" in text


def test_the_roster_builds_records():
    """_restart fills the C-owned roster with records; roster() is that
    same list."""
    ss.reset()
    try:
        _h.shuttle_restart()
        r = ss.roster()
        assert r is ss._roster and r is ss.roster()
        assert [s.index for s in r] == list(range(1, ss.COUNT + 1))
        assert all(type(s) is _h.ShuttleRecord and s.phase is ss.Phase.DOCKED
                   for s in r)
    finally:
        ss.reset()
    assert ss.roster() == []


def test_a_record_in_a_cycle_is_collected():
    """GC traverse + clear: a record whose ship refers back to it goes."""
    import gc
    import weakref

    class _Ship:
        pass

    s = _rec()
    ship = _Ship()
    ship.record = s
    s.ship = ship
    gone = weakref.ref(ship)
    del s, ship
    gc.collect()
    assert gone() is None
