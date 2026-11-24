"""Checkpoint A sweep A8b (Ruling OVR-1 option A, OVR-20: "no module-
attribute lookup of a function that is C"): native callers that looked a C
function up by name now call it directly; a patch of the module attribute
changes Python callers only.

Covered here (each pin: the patch is NOT called, the C body DID run, and a
Python caller reaches the patch):
  * B5: the travel's parts hold (a flight's or dash's, travel_native.cc
    parts_time) and ``warp._parts_warp_time`` (``_h.warp_parts_warp_time``)
    read articulation::time_to_reach, never ``articulation.time_to_reach``.
    (A test that sets how long a ship's parts need sets the travel's
    observer: tests/helpers/parts_time.py.)
"""
import pytest

import _dauntless_host as _h
from engine.appc import articulation, articulated_part as ap
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem
from engine.core.loop import TICK_DELTA
from tests.helpers import art_members
from tests.helpers.articulation_stage import rig_store  # noqa: F401

_WES = WarpEngineSubsystem


def _boost():
    import engine.warp_vfx as warp_vfx
    return float(warp_vfx._T_ENTER_BOOST)


def _npc_and_target(dy=10000.0):
    ship = ShipClass()
    ship.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp Drive"))
    ship.SetTranslateXYZ(0.0, 0.0, 0.0)          # identity: nose on +Y
    target = ShipClass()
    target.SetTranslateXYZ(0.0, dy, 0.0)
    return ship, target


def _rigged(rig_store, ship):
    part = ap.ArticulatedPartProperty_Create("wing")
    part.SetAnchor(0.0, 0.0, 0.0)
    part.SetTransitionSeconds(0.5)
    part.SetStatePose("warp", 0.0, 0.0, 0.0, 0.0, 90.0, 0.0)
    rig_store("a8brig", (part,))
    articulation.set_dev_override(None)
    art_members.set_leaf(ship, "a8brig")


def _patch(monkeypatch):
    patched = []

    def time_to_reach(ship, state):
        patched.append((ship, state))
        return 9.0
    monkeypatch.setattr(articulation, "time_to_reach", time_to_reach)
    return patched


# ── B5: articulation.time_to_reach ──────────────────────────────────────────

def test_the_parts_hold_reads_the_c_time_to_reach_not_the_module_patch(
        monkeypatch):
    """A rig-less ship: the C answer is 0.0, so no hold, whatever the
    patch says."""
    patched = _patch(monkeypatch)
    ship, target = _npc_and_target()
    assert _h.warp_parts_warp_time(ship) == 0.0
    assert ship.InSystemWarp(target, 100.0) == 1
    assert _h.warp_flight_of(ship)._parts_hold == 0.0
    assert ship.GetWarpEngineSubsystem().GetWarpState() == _WES.WES_WARPING
    assert patched == []
    # A Python caller reaches the patch.
    assert articulation.time_to_reach(ship, "warp") == 9.0
    assert patched == [(ship, "warp")]


def test_a_rigged_ships_hold_is_the_c_time_to_reach(rig_store, monkeypatch):
    """The C body ran: a rigged ship's hold is the C answer (not the
    patch's 9.0), plus one tick (and the boost for the burst)."""
    ship, target = _npc_and_target()
    _rigged(rig_store, ship)
    c = _h.art_time_to_reach(ship, "warp")
    assert 0.0 < c < 9.0
    patched = _patch(monkeypatch)
    assert _h.warp_parts_warp_time(ship) == c + 1.0 / 60.0 + _boost()
    assert ship.InSystemWarp(target, 100.0) == 1
    assert _h.warp_flight_of(ship)._parts_hold == c + TICK_DELTA
    assert (ship.GetWarpEngineSubsystem().GetWarpState()
            == _WES.WES_WARP_INITIATED)
    assert patched == []


# ── OD-9: a C++ exception inside the direct call ────────────────────────────
#
# A fault point at the top of articulation::time_to_reach throws inside the
# travel's direct call: the travel translates it as the binding's boundary
# (THE GUARD) does, so the hold fails open (0.0) as it did for the
# binding's MemoryError / IndexError, and no error is left set.

_KINDS = {"bad_alloc": (), "out_of_range": ("an OD-9 probe", "out_of_range")}
_ERRORS = {"bad_alloc": MemoryError, "out_of_range": IndexError}


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_cxx_exception_in_time_to_reach_fails_the_hold_open(
        rig_store, kind):
    ship, target = _npc_and_target()
    _rigged(rig_store, ship)
    assert _h.art_time_to_reach(ship, "warp") > 0.0
    # The binding's error for the fault.
    _h.cxx_set_fault("articulation.time_to_reach", *_KINDS[kind])
    try:
        with pytest.raises(_ERRORS[kind]):
            _h.art_time_to_reach(ship, "warp")
    finally:
        _h.cxx_set_fault(None)
    _h.cxx_set_fault("articulation.time_to_reach", *_KINDS[kind])
    try:
        assert _h.warp_parts_warp_time(ship) == 0.0
    finally:
        _h.cxx_set_fault(None)
    _h.cxx_set_fault("articulation.time_to_reach", *_KINDS[kind])
    try:
        assert ship.InSystemWarp(target, 100.0) == 1
        assert _h.warp_flight_of(ship)._parts_hold == 0.0
    finally:
        _h.cxx_set_fault(None)
