"""The sensors' known set, probe list and the radiation outage flag are
native record members (C runtime phase 2 Task 19; spec
docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§10 "Six small non-goal writers are pulled in too"; native/src/host/
subsystems_native.h).

Pins: no descriptor holds `_known_objects`, `_probe_ids` or
`_radiation_out`; AddProbe, probes, IsObjectKnown, AddKnownObject,
RemoveKnownObject and the contact manager's wipe are C method descriptors
over the record; a native caller asks the C GetObjID, never a patch
(Mark's option A); a GetObjID that raises is swallowed and logged, nothing
written; a record write off the main thread is refused first, nothing
written; probes() prunes a dead id and writes only on a change; the outage
flag reads back through the capability gate (subsystems._is_offline), on
the subsystem and on its parent.
"""
import threading
from tests.helpers import swallow_observer

import App
import _dauntless_host as _h
from tests.helpers import sub_members as _sm

from engine.appc import sensor_contacts, subsystems
from engine.appc.objects import TGObject
from engine.core.game import Game, _set_current_game
from engine.appc.subsystems import SensorSubsystem, ShipSubsystem
import pytest  # noqa: E402
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: E402,F401

# Every sensor query here is answered by the native kernel
# (tests/helpers/sensor_refusals.py); a test whose subject is a query it
# does not answer is marked expects_sensor_refusal.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

METHODS = ("AddProbe", "probes", "IsObjectKnown", "AddKnownObject",
           "RemoveKnownObject", "_forget_known_objects")


def _known(s):
    return _h.subsystem_members(s)["_known_objects"]


def _probes(s):
    return _h.subsystem_members(s)["_probe_ids"]


def test_no_descriptor_holds_the_moved_members():
    assert "_known_objects" not in vars(SensorSubsystem)
    assert "_probe_ids" not in vars(SensorSubsystem)
    assert "_radiation_out" not in vars(ShipSubsystem)
    s = SensorSubsystem("Sensors")
    assert "_known_objects" not in vars(s)
    assert "_probe_ids" not in vars(s)
    assert "_radiation_out" not in vars(s)


def test_the_methods_are_c_method_descriptors():
    for name in METHODS:
        attr = vars(SensorSubsystem)[name]
        assert type(attr).__name__ == "method_descriptor", name


def test_known_set_add_remove_reads_back_sorted():
    s = SensorSubsystem("Sensors")
    a, b = App.ShipClass_Create(), App.ShipClass_Create()
    s.AddKnownObject(b)
    s.AddKnownObject(a)
    s.AddKnownObject(b)
    assert _known(s) == tuple(sorted((a.GetObjID(), b.GetObjID())))
    assert (s.IsObjectKnown(a), s.IsObjectKnown(b)) == (1, 1)
    s.RemoveKnownObject(a)
    assert _known(s) == (b.GetObjID(),)
    assert (s.IsObjectKnown(a), s.IsObjectKnown(b)) == (0, 1)
    assert s.IsObjectKnown(None) == 0


def test_a_raising_get_obj_id_is_logged_and_writes_nothing(monkeypatch):
    s = SensorSubsystem("Sensors")
    a = App.ShipClass_Create()
    s.AddKnownObject(a)
    logged = []
    from engine import dev_mode
    swallow_observer.intercept(monkeypatch,
                               lambda what, e: logged.append(what))

    class _Bad:
        def GetObjID(self):
            raise RuntimeError("no id")
    s.AddKnownObject(_Bad())
    s.RemoveKnownObject(_Bad())
    assert s.IsObjectKnown(_Bad()) == 0
    assert logged == ["AddKnownObject", "RemoveKnownObject"]
    assert _known(s) == (a.GetObjID(),)


def test_native_callers_ask_the_c_get_obj_id_not_a_patch(monkeypatch):
    s = SensorSubsystem("Sensors")
    a = App.ShipClass_Create()
    real = a.GetObjID()
    monkeypatch.setattr(TGObject, "GetObjID", lambda self: 424242)
    assert a.GetObjID() == 424242          # Python callers see the patch
    s.AddKnownObject(a)
    assert _known(s) == (real,)
    assert s.IsObjectKnown(a) == 1
    s.RemoveKnownObject(a)
    assert _known(s) == ()


def test_the_managers_wipe_clears_the_set():
    player = App.ShipClass_Create()
    sensors = player.GetSensorSubsystem()
    other = App.ShipClass_Create()
    sensors.AddKnownObject(other)
    assert _known(sensors) == (other.GetObjID(),)
    game = Game()                    # the C entry reads the game's player
    game.SetPlayer(player)
    _set_current_game(game)
    sensor_contacts.on_exited_set(None, player)
    assert _known(sensors) == ()


def test_off_main_writes_are_refused_first_nothing_written():
    s = SensorSubsystem("Sensors")
    a = App.ShipClass_Create()
    s.AddKnownObject(a)
    s.AddProbe(a.GetObjID())
    b = App.ShipClass_Create()
    asked = []

    class _Counting:                 # the thread is checked before any ask
        def GetObjID(self):
            asked.append(1)
            return 77
    before = _h.subsystem_members(s)
    errors = []
    calls = (lambda: s.AddKnownObject(b), lambda: s.RemoveKnownObject(a),
             lambda: s.AddKnownObject(_Counting()),
             lambda: s.RemoveKnownObject(_Counting()),
             lambda: s._forget_known_objects(), lambda: s.AddProbe(5))

    def off():
        for c in calls:
            try:
                c()
            except RuntimeError as e:
                errors.append(str(e))
    t = threading.Thread(target=off)
    t.start()
    t.join()
    assert len(errors) == len(calls), errors
    assert all("off the main thread" in e for e in errors)
    assert asked == []
    assert _h.subsystem_members(s) == before


def test_add_probe_takes_int_of_the_id():
    s = SensorSubsystem("Sensors")
    s.AddProbe(7)
    s.AddProbe(9.0)
    assert _probes(s) == (7, 9)


def test_probes_prunes_a_dead_id_and_writes_only_on_a_change():
    s = SensorSubsystem("Sensors")
    probe = App.ShipClass_Create()
    s.AddProbe(probe.GetObjID())
    s.AddProbe(10 ** 9)                         # resolves to nothing
    assert s.probes() == [probe]
    assert _probes(s) == (probe.GetObjID(),)
    # No change: readable off the main thread (no write is attempted).
    out = []
    t = threading.Thread(target=lambda: out.append(s.probes()))
    t.start()
    t.join()
    assert out == [[probe]]
    assert SensorSubsystem("Empty").probes() == []


def test_the_outage_flag_gates_the_subsystem_and_its_children():
    parent = ShipSubsystem("Parent")
    kid = ShipSubsystem("Kid")
    parent.AddChildSubsystem(kid)
    assert _h.subsystem_members(parent)["_radiation_out"] is False
    assert not subsystems._is_offline(kid)
    _sm.put(parent, _radiation_out=True)
    assert subsystems._is_offline(parent)
    assert subsystems._is_offline(kid)
    _sm.put(parent, _radiation_out=False)
    assert not subsystems._is_offline(parent)


# ── The record is checked before GetObjID is asked (checkpoint A sweep A6-1
# 19-3): a write the record refuses raises, even when the id would have
# been swallowed; and the row is fetched again after the ask (OD-R7).

class _RaisingId:
    def GetObjID(self):
        raise RuntimeError("no id")


def test_a_row_less_sensor_raises_before_a_raising_get_obj_id_is_swallowed(
        monkeypatch):
    import pytest
    from engine.appc import native_combat as nc
    nc.configure({})
    stale = SensorSubsystem("Stale")
    _h.combat_unregister(_h.handle_of(stale))     # the row freed behind it
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda what, e: logged.append(what))
    with pytest.raises(ValueError, match="stale handle"):
        stale.AddKnownObject(_RaisingId())
    with pytest.raises(ValueError, match="stale handle"):
        stale.RemoveKnownObject(_RaisingId())
    assert logged == []


def test_a_known_write_lands_on_the_row_moved_by_get_obj_id():
    from tests.helpers import row_growth
    s = SensorSubsystem("Sensors")
    mover = row_growth.Mover(0, _h.handle_of(s),
                             lambda: SensorSubsystem("Grow"))

    class _MovingId:
        def GetObjID(self):
            mover._move()
            return 4242
    s.AddKnownObject(_MovingId())
    assert mover.moved
    assert _known(s) == (4242,)
    s.RemoveKnownObject(_MovingId())
    assert _known(s) == ()


def test_a_swallowed_id_makes_no_record_for_a_row_less_sensor(monkeypatch):
    """M2 (A6-1 fix round 1): the record check before GetObjID reads the
    record (stale handle, compute tripwire, kind) without making a parked
    one, so a swallowed id leaves a row-less sensor with none."""
    s = SensorSubsystem.__new__(SensorSubsystem)      # no row, no record
    assert _h.subsystem_has_parked(s) is False
    swallow_observer.intercept(monkeypatch, lambda what, e: None)
    s.AddKnownObject(_RaisingId())
    s.RemoveKnownObject(_RaisingId())
    assert _h.subsystem_has_parked(s) is False
    s.AddKnownObject(App.ShipClass_Create())          # a write makes one
    assert _h.subsystem_has_parked(s) is True
