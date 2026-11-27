"""Warp arrival velocity — EXACTLY ZERO. The ship arrives at rest.

Corrected 2026-08-10 from the clean-room reference. This was briefly implemented
as "keep the commanded throttle, re-aim along the new facing" — a chosen default,
and wrong.

BC derives velocity by one of three rules during drop-out, and at completion the
not-warping entry action sets velocity to the ZERO VECTOR. That was checked
rather than assumed: 243 reads of the vector, one write, all three components
zeroed.

Not a default we get to pick. Do not re-introduce a "preserve throttle" rule
because it feels better to fly.
"""
import math

import App
from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.warp import _PlacePlayerAction


def teardown_function(_):
    App.g_kSetManager._sets.clear()


def _space_set(name):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    return pSet


def _ship(velocity, heading_rot=None):
    """A real ship (it has a native record: the arrival is C, travel_native's
    warp_arrive_at_rest, and refuses a record-less double) carrying
    `velocity` into the warp. Its PlaceObjectByName installs `heading_rot`,
    as the real placement turns the ship onto the marker's facing."""
    src = _space_set("Src")
    ship = App.ShipClass_Create()
    ship.SetName("player")
    src.AddObjectToSet(ship, "player")
    ship.SetVelocity(TGPoint3(*velocity))
    v = ship.GetVelocity()
    assert (v.x, v.y, v.z) == tuple(velocity)   # the carried-in vector is real
    ship.placed_as = []

    def _place(name):
        ship.placed_as.append(name)
        if heading_rot is not None:
            ship.SetMatrixRotation(heading_rot)
    ship.PlaceObjectByName = _place
    return ship


def _run(ship, dest_name="dest"):
    dest = _space_set(dest_name)
    _PlacePlayerAction(ship, dest_name, "placement_a")._do_play()
    assert ship.placed_as == ["placement_a"]
    assert dest.GetObject("player") is ship
    return dest


def test_arrival_velocity_is_the_zero_vector():
    """All three components zeroed, regardless of throttle carried in."""
    ship = _ship((0.0, 4.0, 0.0))
    _run(ship)
    v = ship.GetVelocity()
    assert (v.x, v.y, v.z) == (0.0, 0.0, 0.0)


def test_heading_does_not_leak_into_arrival_velocity():
    """Guards the specific error this replaced: velocity re-aimed along the
    placement's facing. A ship arriving pointing +X must still be at rest."""
    R = TGMatrix3()
    R.MakeZRotation(-math.pi / 2.0)            # nose +Y -> +X
    ship = _ship((0.0, 3.0, 0.0), heading_rot=R)
    _run(ship)
    f = ship.GetWorldForwardTG()
    assert abs(f.x - 1.0) < 1e-6               # the placement did turn it
    v = ship.GetVelocity()
    assert (v.x, v.y, v.z) == (0.0, 0.0, 0.0)


def test_a_stopped_ship_arrives_stopped():
    ship = _ship((0.0, 0.0, 0.0))
    _run(ship)
    v = ship.GetVelocity()
    assert (v.x, v.y, v.z) == (0.0, 0.0, 0.0)


def test_no_destination_set_leaves_velocity_untouched():
    """Existing no-op path must stay a no-op — do not stamp velocity on a ship
    that never moved."""
    ship = _ship((9.0, 9.0, 9.0))
    _PlacePlayerAction(ship, "", "placement_a")._do_play()
    v = ship.GetVelocity()
    assert (v.x, v.y, v.z) == (9.0, 9.0, 9.0)
    assert ship.placed_as == []
