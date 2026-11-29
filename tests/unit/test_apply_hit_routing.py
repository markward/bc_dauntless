"""apply_hit routes damage via spherical-splash attribution:
shields absorb first, then hull takes full post-shield damage unconditionally,
and each non-hull subsystem within the splash sphere takes weighted damage.
Broadcasts WeaponHitEvent at the end.

Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
damage.h), on a real ship (tests/helpers/hit_ship.py). Hygiene slice 2.7
retired the frozen Python reference these used to pin on duck-typed fakes
(tests/helpers/oracle_apply_hit.py).
"""
import sys
import types
import pytest

from engine.appc.math import TGPoint3
from engine.appc.combat import apply_hit
from engine.appc.events import ET_WEAPON_HIT
from engine.appc.subsystems import ShieldSubsystem
from engine.appc import effect_queue
from tests.helpers import hit_ship
from tests.helpers import sub_members as _sm


def _give_shields(ship, current):
    """A generator whose every face holds `current` of a `current` maximum:
    a face absorbs up to its charge, the rest overflows (no pass-through
    share). `current` 0: every face empty, nothing absorbed. The ramp is
    held at a full face (the charge tick's `_ramp_fraction`) only to be
    explicit: every test here is one hit on a face whose current equals its
    max, which an unset ramp reads the same (cur / max = 1.0, damage.cc)."""
    ss = ShieldSubsystem("Shield Generator")
    ss.SetMaxCondition(100.0)
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, float(current))
        ss.SetCurrentShields(f, float(current))
    _sm.put(ss, _ramp_fraction=(1.0,) * ShieldSubsystem.NUM_SHIELDS)
    ship.SetShieldSubsystem(ss)
    return ss


def _ship(current, hull_max=1000.0, children=()):
    ship, hull, subs = hit_ship.ship(children, hull_max=hull_max)
    _give_shields(ship, current)
    return ship, hull, subs


def test_full_damage_absorbed_by_shields():
    ship, hull, _subs = _ship(1000.0, hull_max=2000.0)
    apply_hit(ship, 500.0, TGPoint3(0, 10, 0), source=None)
    assert hull.GetCondition() == 2000.0


def test_excess_bleeds_to_hull_when_no_subsystem_match():
    ship, hull, _subs = _ship(100.0)
    apply_hit(ship, 500.0, TGPoint3(0, 100, 0), source=None)
    # Shields absorbed 100, hull took remaining 400.
    assert hull.GetCondition() == 600.0


def test_splash_hit_at_subsystem_centre_damages_it():
    """Splash model: impact directly on the bridge (d=0 → w=1.0).
    Shields absorb 100; post-shield=400. Hull takes 400 unconditionally.
    Bridge (r_sub=2, r_hit=0.15) is within range so it takes 400, capped at 300.
    """
    ship, hull, (bridge,) = _ship(100.0, children=[
        ("Bridge", (0, 5, 0), 2.0, 300.0)])
    apply_hit(ship, 500.0, TGPoint3(0, 5, 0), source=None)
    # Bridge should be destroyed (took full 400, capped at max 300).
    assert bridge.GetCondition() == 0.0
    # Hull takes full post-shield damage: 1000 - 400 = 600.
    assert hull.GetCondition() == 600.0


def test_hull_zero_marks_ship_dying():
    ship, hull, _subs = _ship(0.0, hull_max=100.0)
    assert ship.IsDying() == 0
    apply_hit(ship, 100.0, TGPoint3(0, 0, 0), source=None)
    assert hull.GetCondition() == 0.0
    effect_queue.boundary()             # the death runs at the boundary
    assert ship.IsDying() == 1


def test_apply_hit_broadcasts_weapon_hit_event():
    received = []

    def handler(_obj, evt):
        received.append(evt.GetDamage())

    mod = types.ModuleType("_test_apply_hit_broadcast")
    mod.handler = handler
    sys.modules["_test_apply_hit_broadcast"] = mod
    try:
        import App
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            ET_WEAPON_HIT, None, "_test_apply_hit_broadcast.handler")

        ship, _hull, _subs = _ship(10000.0)
        apply_hit(ship, 42.0, TGPoint3(0, 0, 0), source=None)
        effect_queue.boundary()             # the tick boundary
        assert received == [42.0]
    finally:
        # Remove the test handler from g_kEventManager so it doesn't leak.
        import App
        App.g_kEventManager.RemoveBroadcastHandler(
            ET_WEAPON_HIT, None, "_test_apply_hit_broadcast.handler")
        del sys.modules["_test_apply_hit_broadcast"]


# ── apply_hit presents the hit with its per-stage breakdown ─────────────────

class _SpyDispatch:
    """Each HIT_PRESENT's inputs as its native body receives them (the
    presentation observer, Stage 9+10 Task D5): the deleted dispatch's
    keywords."""
    def __init__(self, monkeypatch):
        from tests.helpers.hit_present_spy import observe
        self.calls = observe(monkeypatch).hits


def test_apply_hit_calls_dispatch_with_absorbed_shields(monkeypatch):
    """Shield absorbs the entire hit; absorbed_shields=damage, others=0."""
    spy = _SpyDispatch(monkeypatch)

    ship = _make_ship_with_full_shield(face_charge=100.0)
    apply_hit(ship, damage=30.0, hit_point=TGPoint3(0, 1, 0),
              source=None,
              normal=TGPoint3(0, -1, 0))
    effect_queue.boundary()             # the tick boundary

    assert len(spy.calls) == 1
    kw = spy.calls[0]
    assert kw["absorbed_shields"] == pytest.approx(30.0)
    assert kw["absorbed_subsystem"] == pytest.approx(0.0)
    assert kw["absorbed_hull"] == pytest.approx(0.0)
    assert kw["sub_transition"] is None
    assert kw["normal"].y == pytest.approx(-1.0)


def test_apply_hit_calls_dispatch_with_hull_bleed(monkeypatch):
    """Shields drained; hull takes the full post-shield overflow."""
    spy = _SpyDispatch(monkeypatch)

    ship = _make_ship_with_full_shield(face_charge=10.0)
    apply_hit(ship, damage=30.0, hit_point=TGPoint3(0, 1, 0),
              source=None,
              normal=None)
    effect_queue.boundary()             # the tick boundary

    kw = spy.calls[0]
    assert kw["absorbed_shields"] == pytest.approx(10.0)
    # No subsystems in splash range → absorbed_subsystem stays 0;
    # hull takes the full post-shield 20.
    assert kw["absorbed_subsystem"] == pytest.approx(0.0)
    assert kw["absorbed_hull"] == pytest.approx(20.0)


def test_apply_hit_dispatch_captures_subsystem_transition(monkeypatch):
    """A subsystem in splash range that flips disabled this tick produces sub_transition='disabled'.

    The flipping sub is at body (0, 1, 0) with radius=10; hit_point is
    (0, 1, 0) so d=0 < r_sub+r_hit — it is within the splash sphere and
    will be damaged, triggering the transition detection.
    """
    spy = _SpyDispatch(monkeypatch)

    ship = _make_ship_with_flipping_sub()
    apply_hit(ship, damage=50.0, hit_point=TGPoint3(0, 1, 0),
              source=None,
              normal=None)
    effect_queue.boundary()             # the tick boundary

    kw = spy.calls[0]
    assert kw["sub_transition"] == "disabled"


def _make_ship_with_full_shield(*, face_charge):
    """Ship with FRONT shield charged to `face_charge`, no children.
    No subsystems in splash range so absorbed_subsystem stays 0."""
    ship, _hull, _subs = _ship(face_charge)
    return ship


def _make_ship_with_flipping_sub():
    """Ship with one subsystem that a 50 hit disables (max 100, disabled at
    half: undamaged before, damaged and disabled after), no shields. The sub
    is at body (0, 1, 0) with radius=10 so a hit at (0, 1, 0) puts it
    within the splash sphere (d=0 < r_sub+r_hit)."""
    ship, _hull, (flipping,) = _ship(0.0, children=[
        ("Flipping", (0, 1, 0), 10.0, 100.0)])
    flipping.SetDisabledPercentage(0.5)
    return ship
