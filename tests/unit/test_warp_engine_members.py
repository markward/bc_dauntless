"""A WarpEngineSubsystem's record members through the test-only raw write
and read (T20 slice 20-WE, commit 1; native/src/host/subsystems_native.cc
the member table, tests/helpers/sub_members.py).

The engine's `_warp_state`, `_transition_remaining`, `_dewarp_drive` and
`_placement` are its kind record's (SubsystemWarp). A test reads them with
``sub_members.get`` and writes them with ``sub_members.put``: the raw write,
validated as the deleted descriptors validated (OwnedScalar(int),
OwnedOptFloat, OwnedOptView(16), OwnedRef("Object")), counted in
``setter_refusals()`` when refused, THE MAIN-THREAD RULE first, and no side
effect (no push of the ship's `arriving` flag)."""
import threading

import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.subsystems import (ImpulseEngineSubsystem,
                                    WarpEngineSubsystem)
from tests.helpers import sub_members as _sm

NAMES = ("_warp_state", "_transition_remaining", "_dewarp_drive",
         "_placement")
DRIVE = tuple(float(i) for i in range(16))


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _row(sub):
    return _h.combat_dump(_h.handle_of(sub))


def test_the_four_are_record_member_names():
    assert set(NAMES) <= _sm.names()


def test_a_fresh_engine_reads_its_defaults():
    w = WarpEngineSubsystem("Warp")
    assert _sm.get(w, "_warp_state") == 0
    assert _sm.get(w, "_transition_remaining") is None
    assert _sm.get(w, "_dewarp_drive") is None
    assert _sm.get(w, "_placement") is None


def test_each_write_lands_in_the_row_and_reads_back():
    w = WarpEngineSubsystem("Warp")
    _sm.put(w, _warp_state=4, _transition_remaining=1.5, _dewarp_drive=DRIVE)
    row = _row(w)
    assert row["_warp_state"] == 4
    assert row["_transition_remaining"] == [1.5]
    assert row["_transition_remaining_set"] == 1
    assert row["_dewarp_drive"] == list(DRIVE)
    assert _sm.get(w, "_warp_state") == 4
    assert _sm.get(w, "_transition_remaining") == 1.5
    assert _sm.get(w, "_dewarp_drive") == DRIVE
    _sm.put(w, _transition_remaining=None, _dewarp_drive=None)
    row = _row(w)
    assert row["_transition_remaining"] == [] and row["_dewarp_drive"] == []
    assert _sm.get(w, "_transition_remaining") is None
    assert _sm.get(w, "_dewarp_drive") is None


def test_an_integral_value_is_stored_as_its_int():
    w = WarpEngineSubsystem("Warp")
    _sm.put(w, _warp_state=5.0)
    assert _sm.get(w, "_warp_state") == 5
    assert type(_sm.get(w, "_warp_state")) is int
    _sm.put(w, _warp_state=True)
    assert _row(w)["_warp_state"] == 1
    _sm.put(w, _transition_remaining=2)
    assert _sm.get(w, "_transition_remaining") == 2.0
    assert type(_sm.get(w, "_transition_remaining")) is float


def test_the_placement_names_a_row_object_or_keeps_another():
    w = WarpEngineSubsystem("Warp")
    place = App.PlacementObject_Create("Arrive", "", None)
    _sm.put(w, _placement=place)
    assert _row(w)["_placement"] == _h.handle_of(place)
    assert _sm.get(w, "_placement") is place
    plain = object()
    _sm.put(w, _placement=plain)
    assert _row(w)["_placement"] == -2
    assert _sm.get(w, "_placement") is plain
    _sm.put(w, _placement=None)
    assert _row(w)["_placement"] == -1
    assert _sm.get(w, "_placement") is None


_REFUSALS = [
    ("state-fraction", "_warp_state", 2.5),
    ("state-str", "_warp_state", "4"),
    ("state-nan", "_warp_state", float("nan")),
    ("state-int64", "_warp_state", 2 ** 63),
    ("remaining-str", "_transition_remaining", "1.0"),
    ("remaining-object", "_transition_remaining", object()),
    ("remaining-overflow", "_transition_remaining", 10 ** 400),
    ("drive-short", "_dewarp_drive", (0.0,) * 15),
    ("drive-object", "_dewarp_drive", object()),
    ("drive-str-entry", "_dewarp_drive", ("x",) + (0.0,) * 15),
]


@pytest.mark.parametrize("name, bad", [c[1:] for c in _REFUSALS],
                         ids=[c[0] for c in _REFUSALS])
def test_a_value_the_record_cannot_hold_is_refused_and_counted(name, bad):
    w = WarpEngineSubsystem("Warp")
    _sm.put(w, _warp_state=4, _transition_remaining=1.5, _dewarp_drive=DRIVE)
    row = repr(_row(w))
    before = _h.setter_refusals().get(name, 0)
    with pytest.raises(TypeError) as e:
        _sm.put(w, **{name: bad})
    assert str(e.value).startswith("%s cannot hold " % name), e.value
    assert _h.setter_refusals().get(name, 0) == before + 1
    assert repr(_row(w)) == row


@pytest.mark.parametrize("name, bad", [c[1:] for c in _REFUSALS[:1]] + [
    ("_placement", None), ("_dewarp_drive", DRIVE)],
    ids=["bad-state", "placement", "drive"])
def test_an_off_main_write_is_refused_first_and_writes_nothing(name, bad):
    w = WarpEngineSubsystem("Warp")
    place = App.PlacementObject_Create("Arrive", "", None)
    _sm.put(w, _placement=place)
    row = repr(_row(w))
    errors = []

    def off():
        try:
            _sm.put(w, **{name: bad})
        except Exception as e:
            errors.append(e)
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == 1 and type(errors[0]) is RuntimeError, errors
    assert repr(_row(w)) == row
    assert _sm.get(w, "_placement") is place


def test_a_raw_slide_write_pushes_no_arriving_flag():
    ship = App.ShipClass_Create("V")
    w = WarpEngineSubsystem("Warp")
    ship.SetWarpEngineSubsystem(w)
    assert _h.combat_dump(_h.handle_of(ship))["arriving"] == 0
    _sm.put(w, _dewarp_drive=DRIVE)
    assert _h.combat_dump(_h.handle_of(ship))["arriving"] == 0


def test_only_a_warp_engine_holds_them():
    imp = ImpulseEngineSubsystem("Impulse")
    for name in NAMES:
        with pytest.raises(KeyError):
            _h.subsystem_member(imp, name)
        assert name not in _h.subsystem_members(imp)
    with pytest.raises(TypeError):
        _h.subsystem_set_members(imp, _warp_state=4)
