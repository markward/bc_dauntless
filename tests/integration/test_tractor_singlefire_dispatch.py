"""TractorBeamSystem held-fire dispatch (the native K1 tractor walk since
fire control native only, M4; k1_fire_control.h, THE TRACTOR WALK):

1. SingleFire(1) (what every tractor hardpoint sets) keeps exactly ONE beam
   locked on the target per engage — a single grab beam.
2. The held-weapon pump's tractor walk (host_loop._pump_held_weapons, every
   tick) sustains that beam while the trigger (toggle) stays on; the beam
   does NOT auto-stop on charge depletion the way a phaser does
   (TractorBeam.UpdateCharge sustains it) — it is still firing well past the
   ~5 s its discharge rate would otherwise empty it.
3. The engage range is TRACTOR_MAX_RANGE_GU: a target beyond range never
   engages, and a held beam whose target drifts out of range is dropped on the
   next tick.

Mirrors tests/integration/test_pulse_singlefire_modes.py.
"""
from tests.helpers import sub_members as _sm
import pytest
from unittest.mock import patch

import App  # noqa: F401  (installs the SDK import finder via conftest)
from engine import host_loop
from engine.appc import effect_queue
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass_Create
from engine.core import step_memo
from tests.helpers import ship_members


# One set for every ship in this file: the interim cross-set weapon guard
# (system-frames Plan 2 Ruling 5) puts a target outside the shooter's set --
# or a setless one -- out of tractor range.
_SHARED_SET = App.SetClass_Create()

from engine.appc.subsystems import TractorBeam, TractorBeamSystem
from engine.appc.properties import TractorBeamProperty, WeaponSystemProperty
from engine.appc.weapon_subsystems import TRACTOR_MAX_RANGE_GU

from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)
from tests.helpers import obj_members  # noqa: E402

# Tractors are native only (fire control native only, M4).
pytestmark = pytest.mark.usefixtures("native_combat_on")


@pytest.fixture(autouse=True)
def _fresh_shared_set(native_combat_on):
    """The shared set, made per test: a module-level one loses its mirror
    row at the per-test reset, and the native tractor walk must name it."""
    global _SHARED_SET
    _SHARED_SET = App.SetClass_Create()


def _make_emitter(name):
    """Charged tractor emitter with rechargeable values so the re-arm
    hysteresis is reachable (MinFiringCharge + 0.20*MaxCharge <= MaxCharge)."""
    emitter = TractorBeam(name)
    prop = TractorBeamProperty(name)
    prop.SetMaxCharge(5.0)
    prop.SetMinFiringCharge(3.0)
    prop.SetRechargeRate(0.5)
    prop.SetNormalDischargeRate(1.0)
    # Forward ±25° cone (default +Y direction) so an ahead target is in-arc and
    # a target behind is out-of-arc — exercises arc drop / re-acquire.
    prop.SetArcWidthAngles(-0.436332, 0.436332)
    prop.SetArcHeightAngles(-0.436332, 0.436332)
    emitter.SetProperty(prop)
    # Pass-4 copies property values onto runtime fields; do it explicitly.
    _sm.put(emitter, _max_charge=5.0)
    _sm.put(emitter, _min_firing_charge=3.0)
    _sm.put(emitter, _recharge_rate=0.5)
    _sm.put(emitter, _normal_discharge_rate=1.0)
    _sm.put(emitter, _charge_level=5.0)   # MaxCharge -> CanFire true
    return emitter


def _build():
    """Ship with a TractorBeamSystem(SingleFire) owning two charged emitters,
    both with default forward orientation so an ahead target is in-arc.
    Returns (ship, parent_system)."""
    ship = ShipClass_Create("Test")
    obj_members.set_containing_set(ship, _SHARED_SET)
    ship.SetWorldLocation(TGPoint3(0, 0, 0))

    parent = TractorBeamSystem("Tractors")
    parent.TurnOn()
    parent.SetProperty(WeaponSystemProperty("Tractors"))
    parent.SetSingleFire(1)
    _sm.put(parent, _parent_ship=ship)
    ship_members.put(ship, _tractor_beam_system=parent)

    parent.AddChildSubsystem(_make_emitter("Aft Tractor"))
    parent.AddChildSubsystem(_make_emitter("Forward Tractor"))
    return ship, parent


def _num_firing(parent):
    return sum(1 for i in range(parent.GetNumWeapons())
               if parent.GetWeapon(i).IsFiring())


def _target_ahead(dist=50.0):
    """A live ship target in the shared set (the native walk names it)."""
    t = ShipClass_Create("Target")
    obj_members.set_containing_set(t, _SHARED_SET)
    t.SetWorldLocation(TGPoint3(0.0, dist, 0.0))
    return t


def _tick(ship, dt=0.34):
    """One held-weapon pump over the ship (its tractor walk), in the tick's
    effect scope."""
    with effect_queue.scope(), step_memo.combat_step():
        host_loop._pump_held_weapons([ship], dt)


# ── SingleFire round-trip on the system (inherited from base) ────────────────

def test_single_fire_round_trips_on_tractor_system():
    parent = TractorBeamSystem("Tractors")
    parent.SetSingleFire(1)
    assert parent.GetSingleFire() == 1


# ── SingleFire(1): one sustained grab beam ───────────────────────────────────

def test_single_fire_engages_exactly_one_emitter():
    ship, parent = _build()
    target = _target_ahead()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
    assert _num_firing(parent) == 1, "SingleFire tractor should engage one beam"
    assert parent.IsFiring() == 1
    assert parent.IsTryingToFire() == 1


def test_held_tick_keeps_single_beam_engaged():
    ship, parent = _build()
    target = _target_ahead()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
        _tick(ship)
    # Still exactly one beam — SingleFire branch must not light the second.
    assert _num_firing(parent) == 1


# ── Sustain: a tractor holds continuously, no depletion auto-stop ────────────

def test_tractor_sustains_past_depletion_window():
    ship, parent = _build()
    target = _target_ahead()
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
        assert _num_firing(parent) == 1
        # 10 s at discharge 1.0/s from MaxCharge 5.0 would empty a phaser
        # bank twice over; the tractor must still be holding.
        for _ in range(100):
            for i in range(parent.GetNumWeapons()):
                parent.GetWeapon(i).UpdateCharge(0.1)
            _tick(ship)
    assert _num_firing(parent) == 1, "tractor must sustain past the discharge window"


# ── _can_engage range gate ───────────────────────────────────────────────────

def test_out_of_range_target_never_engages():
    ship, parent = _build()
    target = _target_ahead(dist=TRACTOR_MAX_RANGE_GU + 50.0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
    assert _num_firing(parent) == 0
    assert parent.IsFiring() == 0


def test_held_beam_drops_when_target_leaves_range():
    ship, parent = _build()
    target = _target_ahead(dist=50.0)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
        assert _num_firing(parent) == 1
        # Target warps out beyond tractor range -> next retry drops the beam.
        target.SetWorldLocation(TGPoint3(0.0, TRACTOR_MAX_RANGE_GU + 100.0, 0.0))
        _tick(ship)
    assert _num_firing(parent) == 0
    assert parent.IsFiring() == 0


# ── Arc loss drops the beam; it re-acquires while still toggled on ───────────

def test_arc_loss_drops_beam_then_reacquires():
    ship, parent = _build()
    target = _target_ahead(dist=50.0)   # in the forward cone
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
        assert _num_firing(parent) == 1
        # A tight turn swings the target behind — out of every emitter's arc.
        target.SetWorldLocation(TGPoint3(0.0, -50.0, 0.0))
        _tick(ship)
        assert _num_firing(parent) == 0, "out-of-arc target must drop the beam"
        # Still engaged (never toggled off): swing it back into the arc and the
        # beam re-fires automatically on the next retry.
        target.SetWorldLocation(TGPoint3(0.0, 50.0, 0.0))
        _tick(ship)
        assert _num_firing(parent) == 1, "in-arc target must re-acquire the beam"


# ── Shield gate: a tractor grips only shields-down targets ───────────────────

def _shielded_target(charged: bool):
    """Target ship with a powered shield generator, charged or depleted."""
    from engine.appc.subsystems import ShieldSubsystem
    t = ShipClass_Create("Shielded")
    obj_members.set_containing_set(t, _SHARED_SET)
    t.SetWorldLocation(TGPoint3(0.0, 50.0, 0.0))
    sh = ShieldSubsystem("Shields")
    sh.TurnOn()
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        sh.SetMaxShields(f, 100.0)                       # seeds current = max
        if not charged:
            sh.SetCurrentShields(f, 0.0)
    t.SetShieldSubsystem(sh)
    return t


# The target's shields are NOT an engagement gate. Measured on the original
# exe (stbc-oracle bible §7.5 R1): `tractor_engage_r20` (shields up) and
# `tractor_engage_r20_noshields` both lock within one sample of StartFiring.
# Three tests here used to pin the opposite ("active shields deflect the
# tractor"), which was a design story with no capture behind it.

@pytest.mark.parametrize("charged", [True, False])
def test_shield_state_does_not_gate_engagement(charged):
    ship, parent = _build()
    target = _shielded_target(charged=charged)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
    assert _num_firing(parent) == 1


def test_shields_raised_mid_grip_keep_the_beam():
    from engine.appc.subsystems import ShieldSubsystem
    ship, parent = _build()
    target = _shielded_target(charged=False)
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, "hit")
        assert _num_firing(parent) == 1
        sh = target.GetShieldSubsystem()
        for f in range(ShieldSubsystem.NUM_SHIELDS):
            sh.SetCurrentShields(f, 100.0)
        _tick(ship)
        assert _num_firing(parent) == 1
