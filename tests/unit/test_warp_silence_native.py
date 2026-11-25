"""warp._silence_ship_weapons is C (T20 slice 20-WE, the T15 carry;
native/src/host/travel_native.h silence_ship_weapons, bound as
`_dauntless_host.warp_silence_ship_weapons`).

The warp's depart and arrive walk every member of a set and stop each
weapon bank of each SHIP (a looping fire sound must not follow the ship into
the new system). The deleted Python body, statement for statement: a
ShipClass only, per weapon-system getter the system (a raising getter
skipped), its child count (a raising count skipped), each child's
StopFiring (a raising stop swallowed, the next bank still stops). Option A:
the banks' StopFiring and the systems' getters are the C functions native
code calls (an instance patch is not called); Python callers keep the
module attribute as the patch point (the name is an alias)."""
import pytest

import App
import _dauntless_host as _h

from engine.appc import warp
from engine.appc.ships import ShipClass_Create
from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem


def _armed(n=3):
    ship = ShipClass_Create("Silenced")
    phasers = PhaserSystem("Phasers")
    banks = [PhaserBank("Bank%d" % i) for i in range(n)]
    for b in banks:
        phasers.AddChildSubsystem(b)
    ship.SetPhaserSystem(phasers)
    return ship, phasers, banks


def _stops(fn, raise_for=()):
    """Run fn with the App-call observer; the banks whose StopFiring was
    called natively, in order (those in `raise_for` raise there)."""
    seen = []

    def observer(obj, name, args, body):
        if name == "StopFiring":
            seen.append(obj)
            if any(obj is r for r in raise_for):
                raise ValueError("jammed")
        return body(obj, *args)
    _h.method_table_set_call_observer(observer)
    try:
        fn()
    finally:
        _h.method_table_set_call_observer(None)
    return seen


def test_the_module_name_is_the_c_function():
    assert warp._silence_ship_weapons is _h.warp_silence_ship_weapons


def test_every_bank_of_every_system_is_stopped_in_order():
    ship, phasers, banks = _armed()
    seen = _stops(lambda: warp._silence_ship_weapons(ship))
    assert seen == banks


def test_an_instance_patch_of_a_banks_stop_is_never_called():
    ship, phasers, banks = _armed()
    called = []
    banks[1].StopFiring = lambda: called.append("patched")
    seen = _stops(lambda: warp._silence_ship_weapons(ship))
    assert called == []
    assert seen == banks


def test_a_raising_stop_is_swallowed_and_the_next_bank_still_stops():
    ship, phasers, banks = _armed()
    seen = _stops(lambda: warp._silence_ship_weapons(ship),
                  raise_for=(banks[0],))
    assert seen == banks


def test_what_is_no_ship_is_left_alone():
    seen = _stops(lambda: warp._silence_ship_weapons(App.ObjectClass()))
    assert seen == []
    assert warp._silence_ship_weapons(None) is None


def test_a_ship_with_no_weapon_systems_is_fine():
    ship = ShipClass_Create("Bare")
    assert _stops(lambda: warp._silence_ship_weapons(ship)) == []


def test_an_object_that_is_no_ship_is_never_asked_even_with_weapons():
    """The ShipClass test comes first: an object of another class whose
    own GetPhaserSystem would answer real banks is left alone (the set
    walks hand every member to the silence)."""
    from engine.appc.objects import PhysicsObjectClass
    ship, phasers, banks = _armed()

    class Decoy(PhysicsObjectClass):
        def GetPhaserSystem(self):
            return phasers

    seen = _stops(lambda: warp._silence_ship_weapons(Decoy()))
    assert seen == []
