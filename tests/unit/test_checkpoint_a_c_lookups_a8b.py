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


# ── B6: impulse_output_fraction in the live limits ──────────────────────────
#
# ImpulseEngineSubsystem's GetMaxSpeed / GetMaxAccel / GetMaxAngularVelocity
# / GetMaxAngularAccel are the authored limit x impulse.cc's output fraction
# (cb::impulse_fractions, the walk the motion API and kernel M read), never a
# Python name (Ruling CPA-4). The oracle is the frozen verbatim Python
# (tests/helpers/impulse_oracle.py impulse_output_fraction).

import App  # noqa: E402
from engine.appc import subsystems  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem)
from tests.helpers import impulse_oracle  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import sub_members as _sm  # noqa: E402

_LIMITS = (("GetMaxSpeed", 6.3), ("GetMaxAccel", 1.5),
           ("GetMaxAngularVelocity", 0.28), ("GetMaxAngularAccel", 0.12))


def _galaxy(n_pods=3):
    ship = App.ShipClass_Create("Galaxy")
    ies = ImpulseEngineSubsystem("Impulse Engines")
    ies.SetMaxSpeed(6.3)
    ies.SetMaxAccel(1.5)
    ies.SetMaxAngularVelocity(0.28)
    ies.SetMaxAngularAccel(0.12)
    for i in range(n_pods):
        pod = ShipSubsystem("pod%d" % i)
        pod.SetMaxCondition(2600.0)
        ies.AddChildSubsystem(pod)
    ship.SetImpulseEngineSubsystem(ies)
    ies.TurnOn()
    ies.SetPowerPercentageWanted(1.0)
    return ship, ies


def _pod(ies, i):
    return ies.GetChildSubsystem(i)


_CASES = {
    "healthy": lambda s, e: None,
    "one pod disabled": lambda s, e: _sm.put(_pod(e, 1), _disabled_percentage=1.1),
    "one pod destroyed": lambda s, e: _pod(e, 0).SetCondition(0.0),
    "one pod at 50%": lambda s, e: _pod(e, 2).SetCondition(1300.0),
    "master off": lambda s, e: e.TurnOff(),
    "master disabled": lambda s, e: _sm.put(e, _disabled_percentage=1.1),
    "master destroyed": lambda s, e: _sm.put(e, _destroyed=True),
    "slider 0": lambda s, e: e.SetPowerPercentageWanted(0.0),
    "slider 1.25": lambda s, e: e.SetPowerPercentageWanted(1.25),
    "radiation outage on the master": lambda s, e: _sm.put(e, _radiation_out=True),
    "a dying parent ship": lambda s, e: obj_members.put(s, _dying=True),
}


# Each case's own output fraction: a case whose setup stopped applying
# reads the healthy 1.0 on both the C walk and the oracle, and fails here.
_EXPECTED = {
    "healthy": 1.0,
    "one pod disabled": 2.0 / 3.0,
    "one pod destroyed": 2.0 / 3.0,
    "one pod at 50%": 2.5 / 3.0,
    "master off": 0.0,
    "master disabled": 0.0,
    "master destroyed": 0.0,
    "slider 0": 0.0,
    "slider 1.25": 1.25,
    "radiation outage on the master": 0.0,
    "a dying parent ship": 0.0,
}


@pytest.mark.parametrize("case", sorted(_CASES))
def test_the_live_limits_are_the_c_walk_not_the_python_name(case):
    ship, ies = _galaxy()
    _CASES[case](ship, ies)
    # The Python names are gone (OD-7b): nothing in engine/ answers.
    assert not hasattr(subsystems, "impulse_output_fraction")
    assert not hasattr(subsystems, "_impulse_output_fraction_unnamed")
    # The frozen walk's output fraction, recorded (tests/fixtures/
    # impulse_vectors.json.gz).
    f = bv.unhex(bv.reference(
        "impulse", bv.case_name(),
        lambda: impulse_oracle.impulse_output_fraction(ies)))
    assert f == pytest.approx(_EXPECTED[case], abs=1e-12), case
    for getter, authored in _LIMITS:
        assert getattr(ies, getter)().hex() == (authored * f).hex(), getter
    # The same walk the motion API reads.
    assert _h.combat_impulse_fractions(_h.handle_of(ies))[1].hex() == f.hex()


def test_the_cases_move_the_fraction():
    """The cases are not all one value: the pin above compares more than
    the healthy fraction."""
    seen = set()
    for case in _CASES:
        ship, ies = _galaxy()
        _CASES[case](ship, ies)
        seen.add(impulse_oracle.impulse_output_fraction(ies))
    assert len(seen) >= 4
    assert sorted(_EXPECTED) == sorted(_CASES)


class _DuckPod:
    def IsDisabled(self):
        return 0

    def GetConditionPercentage(self):
        return 1.0


def _duck_pod(ship, ies):
    ies.AddChildSubsystem(_DuckPod())


def _rowless_pod(ship, ies):
    from tests.helpers.rowless import forget_row
    forget_row(ies.GetChildSubsystem(0))


def _rowless_engine(ship, ies):
    from tests.helpers.rowless import forget_row
    forget_row(ies)


@pytest.mark.parametrize("unnamed", [_duck_pod, _rowless_pod, _rowless_engine])
def test_an_engine_the_mirror_cannot_name_raises_runtimeerror(unnamed):
    """Ruling CPA-8 OD7, CPA-22: an engine the C walk cannot answer for (a
    duck pod the deleted Python walk could read, a pod or the engine itself
    with no row) raises RuntimeError, the type the motion API's reader of
    the same walk raises; no Python answers for it (the reach probe found
    no test, vector or fixture there)."""
    ship, ies = _galaxy(n_pods=1)
    assert ies.GetMaxSpeed() == 6.3
    unnamed(ship, ies)
    for getter, _authored in _LIMITS:
        with pytest.raises(RuntimeError):
            getattr(ies, getter)()
    # The motion API's reader of the same walk: the same type.
    with pytest.raises(RuntimeError):
        _h.motion_limits(ship)
