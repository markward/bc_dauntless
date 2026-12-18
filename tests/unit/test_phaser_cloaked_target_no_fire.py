"""PhaserSystem.StartFiring + the host_loop held-trigger pump must NOT fire
(nor start the warm-up SFX) at a target the firing ship cannot detect — fully
cloaked being the canonical case.

Bug ("ship's horn"): an AI re-calls StartFiring every tick and the host loop
pumps every armed system every frame. Without a detectability gate at fire-
initiation, each call reached emitter.Fire() → _play_fire_sfx (the warm-up
sound); the per-tick damage chokepoint (host_loop, can_detect) then StopFiring'd
it the same frame; next tick it restarted → a continuous start/stop/restart
loop. The fire-initiation gate (_target_undetectable → can_detect) stops the
shot before any SFX, mirroring the authoritative host-loop chokepoint.

Mirrors the fixture shape of test_phaser_fire_range_gate.py.
"""
import pytest

import App
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import (CloakingSubsystem, PhaserSystem,
                                    SensorSubsystem)
from tests.helpers import sub_members as _sm
from tests.helpers.cloak_geometry import inside_gu, outside_gu
from tests.helpers.native_push import setattr_pushed
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401

# Real ships with mirror rows, so the detect gate is the native rule's answer
# and never a refusal (a refused query reads "not detectable": a "did not
# fire" assertion over a fake would pass for the wrong reason).
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")


def _ship(pSet, name, x, sensors=False, cloaked=False):
    """A real ship at (x, 0, 0) in `pSet`. Without `sensors` it models no
    sensor subsystem (the `sensorless_range_gu` dial is its range); with, a
    Galaxy's 2000 GU authored range, so its cloak bubble is the one
    tests.helpers.cloak_geometry measures."""
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    if sensors:
        s = SensorSubsystem("Sensors")
        _sm.put(s, _max_condition=100.0)
        _sm.put(s, _condition=100.0)
        s.SetBaseSensorRange(2000.0)
        ship.SetSensorSubsystem(s)
    if cloaked:
        ship.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
        ship.GetCloakingSubsystem().InstantCloak()
    pSet.AddObjectToSet(ship, name)
    return ship


def _phasers(ship):
    """A real, powered phaser system on `ship` (no banks: StartFiring's
    gates and its held-trigger latch are the subject; the shot itself is the
    native walk's)."""
    system = PhaserSystem("test_phasers")
    _sm.put(system, _max_condition=100.0)
    _sm.put(system, _condition=100.0)
    ship.SetPhaserSystem(system)
    system.TurnOn()
    return system


def _engaged(system) -> bool:
    return _sm.get(system, "_fire_held")


# ── StartFiring gate ──────────────────────────────────────────────────────

def test_start_firing_no_op_when_target_cloaked(monkeypatch):
    """STOCK-BC BEHAVIOUR, held under ENHANCED_SENSOR_CONTEST = False: a
    fully cloaked target is undetectable at any range, so StartFiring is a
    no-op and the held trigger must NOT latch (otherwise the host pump would
    keep trying: the ship's-horn loop). The same target uncloaked IS engaged
    (the twin), so the cloak is what stops it. The companion test pins the
    default configuration.
    """
    import engine.appc.sensor_detection as sd
    setattr_pushed(monkeypatch, sd, "ENHANCED_SENSOR_CONTEST", False)
    pSet = App.SetClass_Create()
    ship = _ship(pSet, "ship", 0.0)
    target = _ship(pSet, "target", 50.0, cloaked=True)  # in range, cloaked
    system = _phasers(ship)

    system.StartFiring(target=target)
    assert _engaged(system) is False

    target.GetCloakingSubsystem().InstantDecloak()
    system.StartFiring(target=target)
    assert _engaged(system) is True


def test_start_firing_engages_close_cloaked_target_but_not_beyond_the_bubble():
    """INTENTIONAL DIVERGENCE (ENHANCED_SENSOR_CONTEST default-on): a cloaked
    ship inside the bubble is a legal target and IS fired on.

    The firer carries 2000 GU authored sensors rather than the sensor-less
    `sensorless_range_gu` dial, and both distances are derived from that
    bubble so both cases sit INSIDE the 60 GU phaser range and the only thing
    separating them is detectability -- otherwise PhaserSystem._can_engage
    would be doing the work and the second assertion would pass for the
    wrong reason.
    """
    pSet = App.SetClass_Create()
    ship = _ship(pSet, "ship", 0.0, sensors=True)
    target = _ship(pSet, "target", inside_gu(), cloaked=True)
    system = _phasers(ship)

    # Inside the cloak bubble and inside weapon range → engaged (the held
    # trigger latches).
    system.StartFiring(target=target)
    assert _engaged(system) is True

    # Still inside the 60 GU weapon range, but outside the cloak bubble →
    # undetectable, so no held latch (the ship's-horn guard).
    system.StopFiring()
    assert _engaged(system) is False
    assert outside_gu() < 60.0
    target.SetTranslateXYZ(outside_gu(), 0.0, 0.0)
    system.StartFiring(target=target)
    assert _engaged(system) is False


def test_start_firing_dispatches_when_target_detectable():
    """Control: a detectable in-range target still fires (guards over-gating)."""
    pSet = App.SetClass_Create()
    ship = _ship(pSet, "ship", 0.0)
    target = _ship(pSet, "target", 50.0)
    system = _phasers(ship)

    system.StartFiring(target=target)

    assert _engaged(system) is True         # engaged (the shot: the native walk)


# ── held-trigger pump gate (host_loop._pump_held_weapons) ─────────────────

