"""PhaserSystem.StartFiring + the host_loop held-trigger pump honour the
global phaser fire-range gate (PHASER_MAX_RANGE_GU = 700 GU ≈ 122.5 km).

In stock BC the gate is a single engine-wide constant, not per-bank —
MaxDamageDistance controls damage falloff shape, not firing range.
"""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc import sensor_detection
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import PhaserSystem, PHASER_MAX_RANGE_GU
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401

import App

# One set for every double here: the interim cross-set weapon guard
# (system-frames Plan 2 Ruling 5) puts a target outside the shooter's set --
# or a setless one -- out of phaser range.
_SHARED_SET = App.SetClass_Create()


class _Target:
    def __init__(self, x, y, z):
        self._loc = TGPoint3(float(x), float(y), float(z))
    def GetWorldLocation(self):
        return self._loc
    def GetContainingSet(self):
        return _SHARED_SET
    def IsDead(self):
        return 0


class _Ship:
    def __init__(self, x, y, z):
        self._loc = TGPoint3(float(x), float(y), float(z))
    def GetWorldLocation(self):
        return self._loc
    def GetContainingSet(self):
        return _SHARED_SET
    def GetWorldRotation(self):
        # Identity rotation — no rotation needed for these tests.
        class _R:
            def GetCol(self, i):
                if i == 0: return TGPoint3(1.0, 0.0, 0.0)
                if i == 1: return TGPoint3(0.0, 1.0, 0.0)
                return TGPoint3(0.0, 0.0, 1.0)
        return _R()


class _FakeBank:
    """Stub bank reporting max damage distance + Fire/CanFire capture."""
    def __init__(self, max_damage_distance, can_fire=True):
        self._mdd = float(max_damage_distance)
        self._can_fire = can_fire
        _sm.put(self, _firing=False)
        self.fire_calls = []
    def GetMaxDamageDistance(self):
        return self._mdd
    def CanFire(self):
        return self._can_fire
    def Fire(self, target, offset):
        self.fire_calls.append((target, offset))
        _sm.put(self, _firing=True)
    def IsFiring(self):
        return _sm.get(self, '_firing')
    def StopFiring(self):
        _sm.put(self, _firing=False)
    def GetPosition(self):
        return TGPoint3(0.0, 0.0, 0.0)
    def GetEmitterDirection(self):
        return TGPoint3(0.0, 1.0, 0.0)
    def GetFiringArc(self):
        return 360.0  # wide arc so direction never gates
    # BC tick surface (update_weapons group walk).
    def IsMemberOfGroup(self, g):
        return 1
    def IsDumbFire(self):
        return 0


# ── helpers ────────────────────────────────────────────────────────────────

def _build_system(banks, ship):
    """Build a PhaserSystem populated with the given banks, parented to ship."""
    sys = PhaserSystem("test_phasers")
    _sm.put(sys, _parent_ship=ship)
    # On, through the engine's state: StartFiring reads `_is_on` natively
    # (an IsOn patch is not seen since Stage 4b, spec 2026-11-15 §2.5).
    sys.TurnOn()
    sys.GetParentShip = lambda: ship
    sys._weapons = list(banks)
    sys.GetNumWeapons = lambda: len(banks)
    sys.GetWeapon = lambda i: banks[i] if 0 <= i < len(banks) else None
    return sys


# ── target_in_system_range ────────────────────────────────────────────────

def test_global_constant_matches_observed_bc_range():
    """Sanity: PHASER_MAX_RANGE_GU = 700 GU = 122.5 km (HUD-observed in
    stock BC, Galaxy class)."""
    assert PHASER_MAX_RANGE_GU == 700.0


def test_target_at_global_range_boundary_returns_true():
    ship = _Ship(0, 0, 0)
    target = _Target(PHASER_MAX_RANGE_GU, 0, 0)
    banks = [_FakeBank(max_damage_distance=60.0)]
    sys = _build_system(banks, ship)
    assert sys._can_engage(ship, target) is True


def test_target_beyond_global_range_returns_false():
    ship = _Ship(0, 0, 0)
    target = _Target(PHASER_MAX_RANGE_GU + 1.0, 0, 0)
    banks = [_FakeBank(max_damage_distance=60.0)]
    sys = _build_system(banks, ship)
    assert sys._can_engage(ship, target) is False


def test_gate_ignores_per_bank_max_damage_distance():
    """A target far beyond any bank's MaxDamageDistance but within the
    global range should still pass the gate — MaxDamageDistance only
    shapes damage, not range."""
    ship = _Ship(0, 0, 0)
    target = _Target(500, 0, 0)  # well beyond bank's 60 GU MDD
    banks = [_FakeBank(max_damage_distance=60.0)]
    sys = _build_system(banks, ship)
    assert sys._can_engage(ship, target) is True


def test_legacy_no_world_location_falls_through():
    """Ship without GetWorldLocation — non-positional tests still pass."""
    class _BareShip: pass
    class _BareTarget: pass
    banks = [_FakeBank(max_damage_distance=100.0)]
    sys = _build_system(banks, _BareShip())
    assert sys._can_engage(_BareShip(), _BareTarget()) is True


# ── StartFiring gate ──────────────────────────────────────────────────────
#
# Real ships with mirror rows (fix slice D1, Ruling CPA-62): StartFiring's
# detect gate is the C rule's answer, and an object with no row is refused
# there, so over a fake target "did not latch" would hold for the wrong
# reason and "latched" could not hold at all. Each ship has no sensor
# subsystem, so its sensor range is the `sensorless_range_gu` dial: both
# targets below are detectable, and only the phaser range separates them.

def _real_ship(pSet, name, x):
    """A real ship at (x, 0, 0) in `pSet`."""
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    pSet.AddObjectToSet(ship, name)
    return ship


def _real_phasers(ship):
    """A real, powered phaser system on `ship` (no banks: the gates and the
    held-trigger latch are the subject; the shot is the native walk's)."""
    system = PhaserSystem("test_phasers")
    _sm.put(system, _max_condition=100.0)
    _sm.put(system, _condition=100.0)
    ship.SetPhaserSystem(system)
    system.TurnOn()
    return system


def _detectable(ship, target) -> bool:
    return bool(sensor_detection.can_detect(ship, target))


@pytest.mark.usefixtures("no_sensor_refusals")
def test_start_firing_no_op_when_target_out_of_range():
    pSet = App.SetClass_Create()
    ship = _real_ship(pSet, "ship", 0.0)
    target = _real_ship(pSet, "target", PHASER_MAX_RANGE_GU + 100.0)
    system = _real_phasers(ship)
    # Detectable, so the range gate is what stops the shot.
    assert _detectable(ship, target)

    system.StartFiring(target=target)

    # _fire_held must NOT latch — otherwise a single out-of-range trigger
    # would leave the held-fire flag set indefinitely.
    assert _sm.get(system, '_fire_held') is False
    assert system.IsFiring() == 0

    # The twin: the same target moved inside the range IS engaged, so the
    # distance is what stopped it.
    target.SetTranslateXYZ(PHASER_MAX_RANGE_GU - 100.0, 0.0, 0.0)
    system.StartFiring(target=target)
    assert _sm.get(system, '_fire_held') is True


@pytest.mark.usefixtures("no_sensor_refusals")
def test_start_firing_dispatches_when_target_in_range():
    pSet = App.SetClass_Create()
    ship = _real_ship(pSet, "ship", 0.0)
    target = _real_ship(pSet, "target", 500.0)
    system = _real_phasers(ship)
    assert _detectable(ship, target)

    system.StartFiring(target=target)

    # Engaged: the held trigger latches (the shot itself is the native
    # walk's, fire control native only, M3).
    assert _sm.get(system, '_fire_held') is True


def test_start_firing_latches_at_the_range_boundary_and_not_past_it():
    """The gate is `<= PHASER_MAX_RANGE_GU`, as `_can_engage` answers it."""
    pSet = App.SetClass_Create()
    ship = _real_ship(pSet, "ship", 0.0)
    target = _real_ship(pSet, "target", PHASER_MAX_RANGE_GU + 1.0)
    system = _real_phasers(ship)

    system.StartFiring(target=target)
    assert _sm.get(system, '_fire_held') is False

    target.SetTranslateXYZ(PHASER_MAX_RANGE_GU, 0.0, 0.0)
    system.StartFiring(target=target)
    assert _sm.get(system, '_fire_held') is True
