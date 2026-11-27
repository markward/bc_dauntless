"""combat.apply_hit must bypass shield absorption when the shield
generator is not powered (IsOn() == 0) — damage flows straight to the picked
subsystem / hull bleed, and the shield-bubble flash and absorbed_shields
readout stay at zero.

Two ways a generator ends up unpowered, both covered here: an explicit
TurnOff() (the engineering power slider at 0%) and a GREEN alert transition
(which also drains the faces).

NOT covered here, because it is no longer true: a ship that has simply never
been sent to alert. Shields default ON — see
tests/unit/test_shields_default_on.py.

Companion to test_apply_hit_routing.py — those fakes don't implement
IsOn() so they default to on; this file uses a real ShieldSubsystem so
the IsOn gate is exercised end-to-end.
"""
import sys
import types

from engine.appc.math import TGPoint3
from engine.appc.combat import apply_hit
from engine.appc.events import ET_WEAPON_HIT
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
from engine.appc import effect_queue
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members


def _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0):
    ship = ShipClass_Create("Target")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(hull_max)
    ship_members.put(ship, _hull=hull)
    ss = ShieldSubsystem("Shield Generator")
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, face_max)
    ship.SetShieldSubsystem(ss)
    obj_members.put(ship, _radius=20.0)
    return ship


def test_generator_turned_off_directly_does_not_absorb_damage():
    """The power-slider path: the engineering panel drives IsOn via
    TurnOff() at 0% without touching alert level. Damage must reach the hull.

    Covers the alert-independent half of the IsOn gate. The alert-driven
    half is covered by the GREEN-transition tests below; a ship that has
    simply never been sent to alert now keeps its shields UP (see
    tests/unit/test_shields_default_on.py)."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    shields = ship.GetShields()
    assert shields.IsOn() == 1
    shields.TurnOff()
    # TurnOff drains the faces; re-seed so this isolates the IsOn gate rather
    # than re-testing an empty face.
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        shields.SetCurrentShields(f, 1000.0)

    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)

    # Shields untouched (generator powered down).
    assert shields.GetCurrentShields(0) == 1000.0
    # Hull took the full damage.
    assert ship.GetHull().GetCondition() == 1500.0


def test_explicit_green_after_red_powers_down_and_skips_absorption():
    """RED→GREEN powers the generator down; subsequent damage flows straight
    to hull. The face charge is PRESERVED, not drained — destroying it made
    cycling alert a free instant recharge (confirmed in play 2026-08-19)."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    ship.SetAlertLevel(ShipClass.GREEN_ALERT)
    assert ship.GetShields().IsOn() == 0
    assert ship.GetShields().GetSingleShieldPercentage(0) == 0.0
    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetHull().GetCondition() == 1500.0


def test_yellow_alert_shields_absorb_damage():
    """YELLOW → shields powered → 500 damage absorbed by front face,
    hull untouched."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetShields().GetCurrentShields(0) == 500.0
    assert ship.GetHull().GetCondition() == 2000.0


def test_red_alert_shields_absorb_damage():
    """RED → shields powered → same absorption as YELLOW."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetShields().GetCurrentShields(0) == 500.0
    assert ship.GetHull().GetCondition() == 2000.0


def test_dropping_to_green_mid_combat_stops_absorbing():
    """Once shields drop, subsequent hits bypass them — even if the
    faces had charge a moment earlier."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    apply_hit(ship, 200.0, TGPoint3(0, 10, 0), source=None)
    assert ship.GetShields().GetCurrentShields(0) == 800.0

    ship.SetAlertLevel(ShipClass.GREEN_ALERT)
    # The generator is off, so absorption is skipped. The stored charge
    # SURVIVES the power-down (BC persists m_curShields) — draining it made
    # cycling alert a free recharge. What the consumers see is the query.
    assert ship.GetShields().IsOn() == 0
    assert ship.GetShields().GetSingleShieldPercentage(0) == 0.0
    assert ship.GetShields().GetCurrentShields(0) == 800.0   # preserved
    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
    # Hull takes the second hit.
    assert ship.GetHull().GetCondition() == 1500.0


# ── WeaponHitEvent.IsHullHit reflects the shield-vs-hull branch ──────────────
# ConditionAttacked / ConditionAttackedBy read pEvent.IsHullHit() to decide
# whether a hit reached the hull (1) or was absorbed by shields (0).

def _capture_weapon_hit_events():
    """Install a broadcast handler that records every WeaponHitEvent;
    returns (events_list, cleanup_callable)."""
    received = []

    def handler(_obj, evt):
        received.append(evt)

    mod = types.ModuleType("_test_is_hull_hit_capture")
    mod.handler = handler
    sys.modules["_test_is_hull_hit_capture"] = mod
    import App
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        ET_WEAPON_HIT, None, "_test_is_hull_hit_capture.handler")

    def cleanup():
        App.g_kEventManager.RemoveBroadcastHandler(
            ET_WEAPON_HIT, None, "_test_is_hull_hit_capture.handler")
        del sys.modules["_test_is_hull_hit_capture"]

    return received, cleanup


def test_event_is_hull_hit_zero_when_shields_absorb():
    """Full front shield absorbs the hit → emitted event IsHullHit()==0."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.SetAlertLevel(ShipClass.RED_ALERT)
    received, cleanup = _capture_weapon_hit_events()
    try:
        apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
        effect_queue.boundary()             # the tick boundary
        assert len(received) == 1
        assert received[0].IsHullHit() == 0
    finally:
        cleanup()


def test_event_is_hull_hit_one_when_face_down():
    """Front face at zero → damage reaches the hull → IsHullHit()==1.

    Drains the front face explicitly. This used to lean on the default
    alert leaving the whole generator unpowered, which tested the IsOn gate
    under a name that promises a drained face."""
    ship = _ship_with_full_shields_and_hull(hull_max=2000.0, face_max=1000.0)
    ship.GetShields().SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 0.0)
    received, cleanup = _capture_weapon_hit_events()
    try:
        apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
        effect_queue.boundary()             # the tick boundary
        assert len(received) == 1
        assert received[0].IsHullHit() == 1
    finally:
        cleanup()
