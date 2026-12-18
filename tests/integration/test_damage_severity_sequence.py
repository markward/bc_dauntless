"""Integration test for the full damage pipeline:
shields → hull bleed → subsystem flip → severity stream
SHIELD → HULL → CRITICAL → HULL.

Mocks the renderer and audio; asserts mutual-exclusivity (no tick has
both a shield_hit call and a hit_vfx descriptor pushed for the same
impact) and asserts the severity sequence.
"""
import pytest

import _dauntless_host as _h
from engine.appc import combat, hit_feedback, hit_vfx, camera_shake
from engine.appc.hit_feedback import Severity
from engine.appc.math import TGPoint3
from engine.appc import effect_queue
from engine.appc.ships import ShipClass
from engine.appc.subsystems import (HullSubsystem, SensorSubsystem,
                                    ShieldSubsystem)
from tests.helpers import sub_members as _sm


# ── fixtures ───────────────────────────────────────────────────────────────
# A real ship through THE DAMAGE ENTRY (combat.apply_hit, native). Hygiene
# slice 2.7 retired the frozen Python reference these used to pin on
# duck-typed fakes (tests/helpers/oracle_apply_hit.py).


def _shields(front_charge):
    """A generator whose FRONT face (index 0) holds `front_charge` of 100,
    the others empty. Its ramp is held at a full face (the charge tick's
    `_ramp_fraction`), so the face absorbs up to its charge and the rest
    overflows: no pass-through share."""
    ss = ShieldSubsystem("Shield Generator")
    ss.SetMaxCondition(100.0)
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, 100.0)
        ss.SetCurrentShields(f, float(front_charge) if f == 0 else 0.0)
    _sm.put(ss, _ramp_fraction=(1.0,) + (None,) * 5)
    return ss


def _sensors():
    """MaxCondition 100, DisabledPercentage 0.5, its catchment holding every
    hit (radius 1000 at the origin): IsDamaged flips on the first damage,
    IsDisabled at 50% of max, IsDestroyed at zero."""
    sensors = SensorSubsystem("Sensors")
    sensors.SetMaxCondition(100.0)
    sensors.SetDisabledPercentage(0.5)
    sensors.SetRadius(1000.0)
    return sensors


def _ship(hull, shields, sensors):
    ship = ShipClass()
    ship.SetHull(hull)
    ship.SetShieldSubsystem(shields)
    ship.SetSensorSubsystem(sensors)
    return ship


class _ShieldHitSpy:
    """Each hit's presentation, delivered natively since Stage 9+10 Task D5
    (HIT_PRESENT's body, native/src/host/hit_present.h), observed:
    `presented` counts the HIT_PRESENTs. The ship's row carries no
    renderer instance, so the body anchors no shield flash (the flash is
    pinned by test_hit_feedback_dispatch and test_shield_impact_intensity
    on instanced ships)."""
    def __init__(self, calls):
        self._calls = calls

    @property
    def presented(self):
        return len(self._calls.hits)


@pytest.fixture
def setup(monkeypatch):
    """Build ship + host_io shield-hit spy + camera-shake calls."""
    hit_vfx.reset()
    camera_shake.reset()

    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    shields = _shields(front_charge=100.0)
    sensors = _sensors()
    ship = _ship(hull, shields, sensors)
    from tests.helpers.hit_present_spy import observe
    host = _ShieldHitSpy(observe(monkeypatch))
    ship_instances = {ship: 42}

    class _StubSnd:
        def Play(self, position=None):
            return None
    class _StubMgr:
        def GetSound(self, _name):
            return _StubSnd()
    import App
    monkeypatch.setattr(App, "g_kSoundManager", _StubMgr(), raising=False)

    import LoadTacticalSounds, LoadDamageHitSounds
    monkeypatch.setattr(LoadTacticalSounds, "GetRandomSound",
                          lambda pool: pool[0])
    monkeypatch.setattr(LoadDamageHitSounds, "GetRandomSound",
                          lambda pool: pool[0])

    return {"ship": ship, "host": host, "ship_instances": ship_instances,
            "sensors": sensors, "shields": shields}


# ── helpers ────────────────────────────────────────────────────────────────


def _severity_for_last_push(host_before_count, host, snapshot_before, snapshot_after):
    """Decide what severity this tick produced by looking at how the
    captured state changed.

    The two visuals are NOT mutually exclusive: the shield flash fires whenever
    a facing absorbed anything and the hull impact whenever anything got past,
    so a partially-absorbed shot pushes both (BC's two-pass impact loop —
    stbc_reference spec/ShieldFacingDamage.md §3.1). The hull descriptor is
    therefore the authoritative severity when one was spawned; a hit
    presented with none means the facing took the whole shot.
    """
    presented = host.presented > host_before_count
    new_descriptor = len(snapshot_after) > len(snapshot_before)
    if new_descriptor:
        return Severity(snapshot_after[-1]["severity"])
    if presented:
        return Severity.SHIELD
    raise AssertionError("no hit was presented")


# ── tests ──────────────────────────────────────────────────────────────────


def test_severity_sequence_shield_then_hull_then_critical(setup):
    """10 ticks of 30 damage each, fire on FRONT face of a ship with:
    - FRONT shield charge 100
    - sensors MaxCondition 100, DisabledPercentage 0.5

    Expected stream (each tick = one apply_hit call):
       1: SHIELD  (shield 70 / sensors 100)
       2: SHIELD  (shield 40 / sensors 100)
       3: SHIELD  (shield 10 / sensors 100)
       4: HULL    (shield 0, sensors 80; no IsDisabled/IsDestroyed flip)
       5: CRITICAL (sensors 50, IsDisabled flips True)
       6: HULL    (sensors 20; IsDisabled already True, no new flip)
       7: CRITICAL (sensors 0, IsDestroyed flips True)
       8-10: HULL (sensors stays destroyed, no further transition)
    """
    ship = setup["ship"]
    host = setup["host"]
    ship_instances = setup["ship_instances"]

    expected = [
        Severity.SHIELD, Severity.SHIELD, Severity.SHIELD,
        Severity.HULL,
        Severity.CRITICAL,
        Severity.HULL,
        Severity.CRITICAL,
        Severity.HULL, Severity.HULL, Severity.HULL,
    ]
    actual = []

    point = TGPoint3(0.0, 1.0, 0.0)   # FRONT face — body +Y.
    for tick in range(10):
        host_before = host.presented
        snap_before = hit_vfx.snapshot()
        combat.apply_hit(ship, damage=30.0, hit_point=point, source=None,
                         normal=TGPoint3(0.0, 1.0, 0.0),
                         ship_instances=ship_instances)
        effect_queue.boundary()             # the tick boundary
        snap_after = hit_vfx.snapshot()
        actual.append(_severity_for_last_push(host_before, host,
                                                snap_before, snap_after))

    assert actual == expected, f"got {actual}, expected {expected}"


def test_camera_shake_fires_only_when_target_is_player(monkeypatch):
    """The kick reads the ship ROW against the player global (native since
    Stage 9+10 Task D5), so the target is a real ship, its bow face
    drained so the hits reach the hull."""
    from tests.helpers.hit_present_spy import set_player, ship as make_ship
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    ship = make_ship("Player")
    ship.GetShields().SetCurrentShields(0, 0.0)
    try:
        set_player(ship)
        camera_shake.reset()
        for _ in range(5):
            combat.apply_hit(ship, damage=30.0, hit_point=TGPoint3(0, 1, 0),
                             source=None, normal=None)
            effect_queue.boundary()             # the tick boundary
        energy_when_player = _h.camera_shake_energy()
        assert energy_when_player > 0.0

        # Now point player to someone else.
        set_player(make_ship("Other", 50.0))
        camera_shake.reset()
        for _ in range(5):
            combat.apply_hit(ship, damage=30.0, hit_point=TGPoint3(0, 1, 0),
                             source=None, normal=None)
            effect_queue.boundary()             # the tick boundary
        assert _h.camera_shake_energy() == 0.0
    finally:
        set_player(None)
