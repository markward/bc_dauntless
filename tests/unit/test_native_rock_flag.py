"""A rock is a flag (C runtime phase 2 Task 12 slice 4;
native/src/host/rocks_native.h): the deleted RockClass shadow and its
``__class__`` swap are gone, and every reader reads the object record's flag.
Real ships throughout."""
import threading
from tests.helpers import swallow_observer

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.properties import HullProperty, ShipProperty
from engine.rocks import rock as rock_mod


def _make(genus, cls=None, name="Test"):
    ship = ShipClass_Create(name) if cls is None else cls()
    ps = ship.GetPropertySet()
    sp = ShipProperty("Mass")
    sp.SetGenus(genus)
    sp.SetMass(400.0)
    ps.AddToSet("Scene Root", sp)
    hp = HullProperty("Hull")
    hp.SetMaxCondition(2500.0)
    hp.SetCritical(1)
    hp.SetPrimary(1)
    hp.SetRadius(0.8)
    ps.AddToSet("Scene Root", hp)
    ship.SetupProperties()
    return ship


def test_the_module_names_are_the_c_bindings():
    assert rock_mod.is_rock is _h.object_is_rock
    assert rock_mod.maybe_become_rock is _h.ship_maybe_become_rock
    assert rock_mod.become_rock is _h.ship_become_rock
    assert not hasattr(rock_mod, "RockClass")
    assert not hasattr(rock_mod, "_STOCK_ROCK_SET_ANGULAR_VELOCITY")


def test_a_rock_stays_a_shipclass_and_the_kernels_see_the_flag():
    rock = _make(App.GENUS_ASTEROID)
    assert type(rock) is ShipClass
    assert rock_mod.is_rock(rock) is True
    assert _h.combat_dump(_h.handle_of(rock))["is_rock"] == 1
    ship = _make(App.GENUS_SHIP)
    assert rock_mod.is_rock(ship) is False
    assert _h.combat_dump(_h.handle_of(ship))["is_rock"] == 0


def test_a_shipclass_subclass_never_becomes_a_rock():
    class Mine(ShipClass):
        pass
    sub = _make(App.GENUS_ASTEROID, cls=Mine)
    assert rock_mod.is_rock(sub) is False
    assert rock_mod.maybe_become_rock(sub) is False


def test_no_record_reads_no_rock():
    assert rock_mod.is_rock(object()) is False
    assert rock_mod.is_rock(None) is False


def test_the_flag_survives_a_parked_record():
    from tests.helpers.rowless import forget_row
    rock = _make(App.GENUS_ASTEROID)
    forget_row(rock)
    assert _h.handle_of(rock) is None
    assert rock_mod.is_rock(rock) is True          # the parked record's
    nc.register(rock, "Object")
    assert _h.combat_dump(_h.handle_of(rock))["is_rock"] == 1


def test_becoming_a_rock_detaches_the_ai_without_announcing():
    ship = _make(App.GENUS_SHIP)
    ai = App.PlainAI_Create(ship, "Before")
    ship.SetAI(ai)
    assert ship.GetAI() is ai
    done = []
    # Every fire_ai_done, through its TEST-ONLY C observer (Ruling OVR-5):
    # ClearAI calls the C function directly, never the ai_driver attribute
    # (Ruling OVR-1, slice 2b).
    _h.ai_set_fire_ai_done_observer(lambda ship_, ai_, body: done.append((ship_, ai_)))
    try:
        rock_mod.become_rock(ship)
        assert ship.GetAI() is None
        assert done == []
        # The flag alone keeps the tree (the deleted bare __class__ swap's
        # stand-in); a rock's ClearAI only detaches it: no ET_AI_DONE.
        other = _make(App.GENUS_SHIP, name="Other")
        tree = App.PlainAI_Create(other, "Kept")
        other.SetAI(tree)
        _h._test_set_rock(other, True)
        assert other.GetAI() is tree
        other.ClearAI()
        assert other.GetAI() is None
        assert done == []
    finally:
        _h.ai_set_fire_ai_done_observer(None)


def test_set_ai_on_a_rock_installs_nothing_and_logs(monkeypatch):
    import engine.dev_mode as dev_mode
    logged = []
    swallow_observer.intercept(monkeypatch,
                               lambda what, e: logged.append((what, str(e))))
    # Option A (Ruling OVR-1 slice 4f): the native log is the C one, never a
    # patch of the Python name.
    patched = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda *a, **k: patched.append(a))
    rock = _make(App.GENUS_ASTEROID, name="Pebble")
    rock.SetAI(App.PlainAI_Create(rock, "Nope"))
    assert rock.GetAI() is None
    assert logged == [("SetAI on a rock ignored", "Pebble")]
    rock.SetAI(None)
    assert logged == [("SetAI on a rock ignored", "Pebble")]
    assert patched == []


def test_the_flag_reaches_the_set_index():
    """The native rosters read the index's copy, which the flag's writer
    pushes (rocks_native.h index_set_rock, a C call): a rock made after it
    joined its set leaves the non-rock roster at once."""
    from engine.appc.sets import SetClass
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    try:
        sets.clear()
        s = SetClass()
        sets["R"] = s
        ship = _make(App.GENUS_SHIP, name="Flip")
        s.AddObjectToSet(ship, "Flip")
        assert [o for o, _x in _h.combat_roster("non_rock_ships")] == [ship]
        rock_mod.become_rock(ship)
        assert [o for o, _x in _h.combat_roster("non_rock_ships")] == []
        assert [o for o, _x in _h.combat_roster("ships")] == [ship]
        _h._test_set_rock(ship, False)
        assert [o for o, _x in _h.combat_roster("non_rock_ships")] == [ship]
    finally:
        sets.clear()
        sets.update(saved)


def test_the_flag_is_refused_off_the_main_thread():
    ship = _make(App.GENUS_SHIP)
    err = []

    def run():
        try:
            _h._test_set_rock(ship, True)
        except BaseException as e:  # noqa: BLE001 - reported below
            err.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert len(err) == 1 and isinstance(err[0], RuntimeError), err
    assert rock_mod.is_rock(ship) is False
