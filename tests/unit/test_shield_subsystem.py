import pytest
"""ShieldSubsystem: six-face shield slots with seed-on-max behavior."""
from engine.appc.subsystems import ShieldSubsystem, PoweredSubsystem
from engine.appc.properties import ShieldProperty
from tests.helpers.subsystem_stage import tick_subsystem


def test_is_powered_subsystem():
    assert issubclass(ShieldSubsystem, PoweredSubsystem)


def test_defaults_zero_per_face():
    s = ShieldSubsystem("Shield Generator")
    for face in range(ShieldProperty.NUM_SHIELDS):
        assert s.GetMaxShields(face) == 0.0
        assert s.GetCurrentShields(face) == 0.0
        assert s.GetShieldChargePerSecond(face) == 0.0


def test_set_max_seeds_current_when_current_zero():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 8000.0)
    assert s.GetMaxShields(ShieldProperty.FRONT_SHIELDS) == 8000.0
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 8000.0


def test_set_max_does_not_overwrite_nonzero_current():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 8000.0)
    s.SetCurrentShields(ShieldProperty.FRONT_SHIELDS, 3000.0)  # take damage
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 10000.0)     # repair upgrade
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 3000.0  # unchanged


def test_charge_per_second():
    s = ShieldSubsystem("Shield Generator")
    s.SetShieldChargePerSecond(ShieldProperty.REAR_SHIELDS, 11.0)
    assert s.GetShieldChargePerSecond(ShieldProperty.REAR_SHIELDS) == 11.0


def test_faces_are_independent():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 8000.0)
    s.SetMaxShields(ShieldProperty.REAR_SHIELDS, 4000.0)
    assert s.GetMaxShields(ShieldProperty.FRONT_SHIELDS) == 8000.0
    assert s.GetMaxShields(ShieldProperty.REAR_SHIELDS) == 4000.0
    assert s.GetMaxShields(ShieldProperty.TOP_SHIELDS) == 0.0


def test_face_constants_on_subsystem():
    """SDK reads App.ShieldClass.FRONT_SHIELDS / NUM_SHIELDS — the class
    itself must carry them, not just ShieldProperty."""
    assert ShieldSubsystem.NUM_SHIELDS == 6
    assert ShieldSubsystem.FRONT_SHIELDS == 0
    assert ShieldSubsystem.REAR_SHIELDS == 1
    assert ShieldSubsystem.TOP_SHIELDS == 2
    assert ShieldSubsystem.BOTTOM_SHIELDS == 3
    assert ShieldSubsystem.LEFT_SHIELDS == 4
    assert ShieldSubsystem.RIGHT_SHIELDS == 5


def test_set_cur_shields_aliases_set_current_shields():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 8000.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 3000.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 3000.0


def test_single_shield_percentage_full():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    # SetMaxShields seeds current to max when current was 0
    assert s.GetSingleShieldPercentage(ShieldProperty.FRONT_SHIELDS) == 1.0


def test_single_shield_percentage_half():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 50.0)
    assert s.GetSingleShieldPercentage(ShieldProperty.FRONT_SHIELDS) == 0.5


def test_single_shield_percentage_zero_max_returns_zero():
    """A face with max=0 (unshielded ship) reports 0% without raising."""
    s = ShieldSubsystem("Shield Generator")
    assert s.GetSingleShieldPercentage(ShieldProperty.FRONT_SHIELDS) == 0.0


def test_single_shield_percentage_zero_current():
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 0.0)
    assert s.GetSingleShieldPercentage(ShieldProperty.FRONT_SHIELDS) == 0.0


def test_update_regenerates_face():
    s = ShieldSubsystem("Shield Generator")
    s.TurnOn()  # Regen requires the generator to be powered (alert-level gate).
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 50.0)
    s.SetShieldChargePerSecond(ShieldProperty.FRONT_SHIELDS, 10.0)
    tick_subsystem(s, 1.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 60.0


def test_update_clamps_at_max():
    s = ShieldSubsystem("Shield Generator")
    s.TurnOn()
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 95.0)
    s.SetShieldChargePerSecond(ShieldProperty.FRONT_SHIELDS, 100.0)
    tick_subsystem(s, 1.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 100.0


def test_update_zero_charge_rate_noop():
    s = ShieldSubsystem("Shield Generator")
    s.TurnOn()
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 50.0)
    # charge_per_second defaults to 0
    tick_subsystem(s, 1.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 50.0


def test_update_skips_unshielded_face():
    """A face with max=0 (e.g. asteroid-like object) stays at 0 even if
    something erroneously set its charge_per_second."""
    s = ShieldSubsystem("Shield Generator")
    s.TurnOn()
    s.SetShieldChargePerSecond(ShieldProperty.FRONT_SHIELDS, 100.0)
    tick_subsystem(s, 1.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 0.0


def test_update_powered_down_still_regenerates():
    """A powered-down generator (TurnOff / alert GREEN) preserves its charge
    AND keeps regenerating it: measured on the original exe, a face preset to
    50 % climbs at the same 9.2–9.5/s at green as at red (stbc-oracle bible
    §5.3 S5, `regen_green_face50`). Only the disabled/destroyed generator
    stops regen (S6)."""
    s = ShieldSubsystem("Shield Generator")
    s.TurnOff()
    assert s.IsOn() == 0
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 50.0)
    s.SetShieldChargePerSecond(ShieldProperty.FRONT_SHIELDS, 10.0)
    tick_subsystem(s, 1.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 60.0


def test_update_independent_per_face():
    s = ShieldSubsystem("Shield Generator")
    s.TurnOn()
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetMaxShields(ShieldProperty.REAR_SHIELDS, 200.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, 0.0)
    s.SetCurShields(ShieldProperty.REAR_SHIELDS, 0.0)
    s.SetShieldChargePerSecond(ShieldProperty.FRONT_SHIELDS, 10.0)
    s.SetShieldChargePerSecond(ShieldProperty.REAR_SHIELDS, 20.0)
    tick_subsystem(s, 2.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 20.0
    assert s.GetCurrentShields(ShieldProperty.REAR_SHIELDS) == 40.0


# ── The absorption ramp: a hit on the front face (C runtime phase 2 Task 12
# deleted ShieldSubsystem.ApplyDamage with combat._apply_hit; the ramp is
# damage.h's, so these drive a real hit and read what the face kept and
# what reached the hull) ──────────────────────────────────────────────────

def _hit_front(cur, damage, rear=None):
    """A real ship (hull max 1e6, no subsystem in the catchment) whose front
    face has max 100 and `cur` (the rear `rear`, if given), hit on the front
    for `damage`: (what reached the hull, the generator)."""
    from engine.appc import effect_queue as eq
    from engine.appc.combat import apply_hit
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import HullSubsystem
    ship = ShipClass_Create("Ramp")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1.0e6)
    ship.SetHull(hull)
    s = ShieldSubsystem("Shield Generator")
    s.SetMaxCondition(100.0)
    s.SetMaxShields(ShieldProperty.FRONT_SHIELDS, 100.0)
    s.SetCurShields(ShieldProperty.FRONT_SHIELDS, cur)
    if rear is not None:
        s.SetMaxShields(ShieldProperty.REAR_SHIELDS, 100.0)
        s.SetCurShields(ShieldProperty.REAR_SHIELDS, rear)
    ship.SetShieldSubsystem(s)
    apply_hit(ship, damage, TGPoint3(0.0, 10.0, 0.0), None)   # body +Y
    eq.reset()
    return 1.0e6 - hull.GetCondition(), s


def test_apply_damage_partial():
    overflow, s = _hit_front(100.0, 30.0)
    assert overflow == 0.0
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 70.0


def test_apply_damage_full_face_absorbs_everything():
    """f ≥ 0.6: the face takes the whole hit (bible §5.2 — zero hull share
    over 152 pooled hits above 0.6)."""
    overflow, s = _hit_front(100.0, 50.0)
    assert overflow == 0.0
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 50.0


def test_apply_damage_weakened_face_leaks_on_the_ramp():
    """0.1 < f < 0.6: the hull share is 0.6·(1 − 2(f − 0.1)); at f = 0.5
    that is 0.12, and the face absorbs the complement."""
    overflow, s = _hit_front(50.0, 50.0)
    assert overflow == pytest.approx(6.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == pytest.approx(6.0)


def test_apply_damage_face_below_a_tenth_is_bypassed():
    """f ≤ 0.1: the face is not touched and everything reaches the hull
    (`phaser_high_front_57_face25` from t = 5.69)."""
    overflow, s = _hit_front(8.0, 50.0)
    assert overflow == 50.0
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 8.0


def test_apply_damage_overdraw_adds_to_the_bleed():
    """f = 0.2: b = 0.48, the face should absorb 26 of 50 but holds only
    20 — the 6 overdraw is added to the 24 bleed (clean-room §3.3 step 5)."""
    overflow, s = _hit_front(20.0, 50.0)
    assert overflow == pytest.approx(30.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 0.0


def test_apply_damage_other_faces_untouched():
    _overflow, s = _hit_front(100.0, 40.0, rear=100.0)
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 60.0
    assert s.GetCurrentShields(ShieldProperty.REAR_SHIELDS) == 100.0


def test_apply_damage_zero_amount_noop():
    overflow, s = _hit_front(75.0, 0.0)
    assert overflow == 0.0
    assert s.GetCurrentShields(ShieldProperty.FRONT_SHIELDS) == 75.0


def test_the_generator_has_no_apply_damage():
    """The hit's ramp is damage.h's alone: no Python-visible ApplyDamage."""
    assert not hasattr(ShieldSubsystem("Shield Generator"), "ApplyDamage")
