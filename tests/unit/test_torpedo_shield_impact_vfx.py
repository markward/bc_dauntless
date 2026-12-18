"""A torpedo absorbed by shields must produce a shield-impact flash.

Entered at the host poller (_advance_combat), not at apply_hit, so the whole
chain is exercised: projectiles.update_all resolves the hit and the bubble
entry, host_loop routes it, apply_hit runs the cascade, hit_feedback classifies
and pushes the flash.

A photon torpedo is 500 damage (Tactical/Projectiles/PhotonTorpedo.GetDamage)
against a Galaxy facing of 4000-8000 (ships/Hardpoints/galaxy.py:738-743), so a
full facing absorbs it outright and the impact must classify SHIELD.
"""
from tests.helpers import sub_members as _sm
import math

import pytest

from engine.appc import combat, hit_feedback, projectiles
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo, register
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
from tests.helpers.one_set import share_one_set

# Galaxy AABB half-extents x BC_MODEL_SCALE, as _cache_shield_hull_box leaves
# them. Values from native model_aabb (see damage.h shield_face, the face rule).
from engine.host_loop import BC_MODEL_SCALE
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members

GALAXY_HALF = tuple(v * BC_MODEL_SCALE for v in (232.064, 322.166, 70.4982))
SQRT3 = math.sqrt(3.0)


@pytest.fixture(autouse=True)
def _clear_registry():
    projectiles._active.clear()
    yield
    projectiles._active.clear()


def _target():
    s = ShipClass_Create("Target")
    ship_members.put(s, _hull=HullSubsystem("Hull"))
    s.GetHull().SetMaxCondition(20000.0)
    ss = ShieldSubsystem("Shield Generator")
    ss.SetMaxShields(ShieldSubsystem.FRONT_SHIELDS, 8000.0)
    for f in (1, 2, 3, 4, 5):
        ss.SetMaxShields(f, 4000.0)
    s.SetShieldSubsystem(ss)
    s.SetTranslateXYZ(0.0, 0.0, 0.0)
    ship_members.put(s, _shield_hull_box=((0.0, 0.0, 0.0), GALAXY_HALF))
    obj_members.put(s, _radius=math.sqrt(sum(v * v for v in GALAXY_HALF)))  # bounding sphere
    return s


def _shooter():
    s = ShipClass_Create("Shooter")
    s.SetTranslateXYZ(0.0, 5000.0, 0.0)
    return s


def _place_one_step_outside_the_bubble(t, dt):
    """Put the torpedo half a tick short of the bow bubble surface, so this
    tick's segment crosses it. Placing it at the BOUNDING SPHERE instead — as
    these tests used to — is unreachable in flight now that the bubble stops
    the shot 1.55 GU earlier; the torpedo would already be inside, which is the
    fall-through-to-hull case, not the shield case."""
    step = abs(_sm.get(t, '_velocity').y) * dt
    t.SetTranslateXYZ(0.0, GALAXY_HALF[1] * SQRT3 + 0.5 * step, 0.0)


def _torpedo_inbound(src, tgt, speed_gu_s=55.0):
    """A photon torpedo closing on the bow along -Y. Shooter, target and
    torpedo share one set: a torpedo only strikes a ship in its own set."""
    t = Torpedo()
    _sm.put(t, _damage=500.0)
    _sm.put(t, _damage_radius_factor=0.13)
    _sm.put(t, _source_ship=src)
    obj_members.put(t, _velocity=TGPoint3(0.0, -speed_gu_s, 0.0))
    register(t)
    share_one_set(t, src, tgt)
    return t


@pytest.fixture
def spawned(monkeypatch):
    """Every hit VFX the hit's native presentation spawned (its severity)."""
    from tests.helpers.hit_present_spy import observe
    calls = observe(monkeypatch)

    class _View:
        def __len__(self):
            return len(calls.spawns)
    return _View()


def _run_tick(ships, dt, ship_instances, monkeypatch):
    """Drive _advance_combat, capturing the shield flashes (the native
    HIT_PRESENT body's, Stage 9+10 Task D5: observed). The target's ROW
    holds a real headless instance (the session map's door, which the body
    reads); the kernel's own map stays `ship_instances` (an int: its sphere
    tier, as before)."""
    import _dauntless_host as _h
    from engine import host_loop
    from tests.helpers import fake_instances
    from tests.helpers.hit_present_spy import observe
    import App
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)
    # The step scan reads the Ships roster (native App layer Stage 11+12
    # Task B2): the ships go in one REGISTERED set, the torpedoes with them
    # (share_one_set's set is outside the manager, so out of the roster).
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "TorpShieldImpactVfx")
    for s in ships:
        pSet.AddObjectToSet(s, s.GetName())
    for t in projectiles._active:
        obj_members.set_containing_set(t, pSet)
    iid = _h.create_instance(0)
    try:
        fake_instances.make({s: iid for s in ship_instances})
        host_loop._advance_combat(ships, dt, ship_instances=ship_instances)
        host_loop._combat_tick_boundary()   # as the host does (native damage)
    finally:
        _h.destroy_instance(iid)
        App.g_kSetManager._sets.pop("TorpShieldImpactVfx", None)
    return [c["point"] for c in calls.shield_hits]


def test_torpedo_absorbed_by_shields_fires_a_shield_flash(monkeypatch):
    src, tgt = _shooter(), _target()
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    _place_one_step_outside_the_bubble(t, dt)

    calls = _run_tick([src, tgt], dt, {tgt: 1}, monkeypatch)

    assert tgt.GetHull().GetCondition() == 20000.0, "shields should have absorbed it"
    assert len(calls) == 1, "a fully-absorbed torpedo must flash the shields"


def test_torpedo_shield_flash_is_anchored_on_the_bubble(monkeypatch):
    src, tgt = _shooter(), _target()
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    _place_one_step_outside_the_bubble(t, dt)

    calls = _run_tick([src, tgt], dt, {tgt: 1}, monkeypatch)

    assert len(calls) == 1
    # The bow bubble surface, not the hull nose and not where the torpedo
    # happened to stop.
    assert calls[0][1] == pytest.approx(GALAXY_HALF[1] * SQRT3, abs=1.0)


# ── partial absorption must still flash the shields ────────────────────────
#
# BC's impact loop runs TWO passes (stbc_reference spec/ShieldFacingDamage.md
# §3.1): pass 1 hits the facing and fires a shield-hit event, then the residual
# is RE-DISPATCHED against the hull in pass 2. A shot that overdraws a weakened
# facing therefore produces BOTH a shield flash and a hull impact.
#
# We classified winner-take-all: any hull leak-through returned HULL, which took
# the hit_vfx branch and never called shield_hit. So once a facing was worn down
# — the normal state after any sustained exchange — torpedoes stopped flashing
# the shields entirely, which reads as "torpedoes don't hit shields".

def test_partial_absorption_fires_both_the_flash_and_the_hull_impact(monkeypatch,
                                                                    spawned):
    src, tgt = _shooter(), _target()
    # Facing worn down to 200 of 1000 (f = 0.2, above the 0.1 bypass): the
    # ramp says absorb 52 % = 260 of the torpedo's 500, but the face only
    # holds 200, so it absorbs 200 and the overdraw joins the bleed: 300 leaks.
    tgt.GetShields().SetMaxShields(ShieldSubsystem.FRONT_SHIELDS, 1000.0)
    tgt.GetShields().SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 200.0)
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    _place_one_step_outside_the_bubble(t, dt)

    calls = _run_tick([src, tgt], dt, {tgt: 1}, monkeypatch)

    assert tgt.GetShields().GetCurrentShields(ShieldSubsystem.FRONT_SHIELDS) == 0.0
    assert tgt.GetHull().GetCondition() == 20000.0 - 300.0
    assert len(calls) == 1, "the facing absorbed 200 — it must flash"
    assert len(spawned) == 1, "and the 300 that got through must show a hull impact"


def test_zero_absorption_does_not_flash(monkeypatch):
    """A facing that is fully down absorbs nothing, so there is nothing to
    flash — only the hull impact."""
    src, tgt = _shooter(), _target()
    tgt.GetShields().SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 0.0)
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    _place_one_step_outside_the_bubble(t, dt)

    calls = _run_tick([src, tgt], dt, {tgt: 1}, monkeypatch)

    assert tgt.GetHull().GetCondition() < 20000.0
    assert calls == []


# ── the torpedo meets the bubble, not the bounding sphere ──────────────────

def _k3_step(dt, ships):
    """One C torpedo step (K3) over `ships`, in one REGISTERED set with the
    torpedoes (the step scan reads the Ships roster), and the hits it
    applied (tests/helpers/k3_fight.step_hits)."""
    import App
    from tests.helpers.k3_fight import step_hits
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "TorpBubbleStep")
    for s in ships:
        pSet.AddObjectToSet(s, s.GetName())
    for t in projectiles._active:
        obj_members.set_containing_set(t, pSet)
    try:
        return step_hits(dt, ships)
    finally:
        App.g_kSetManager._sets.pop("TorpBubbleStep", None)

#
# Collision tested ship.GetRadius() -- an isotropic bounding sphere, 4.03 GU on
# a Galaxy -- against a bubble whose semi-axes are 4.02 / 5.58 / 1.22. It
# matched only on the flank, by coincidence:
#
#   bow/stern : detonated 1.55 GU INSIDE the bubble (1.7 ticks past crossing)
#   dorsal    : detonated 2.81 GU OUTSIDE, never reaching the shield at all
#
# BC's projectile loop calls TestHit, which intersects the shield ellipsoid
# FIRST and only falls to the hull when no live facing stops the shot
# (stbc_reference spec/ShieldFacingDamage.md §3.1, §2.3).

def test_torpedo_detonates_on_the_bubble_not_the_bounding_sphere():
    src, tgt = _shooter(), _target()
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    step = abs(_sm.get(t, '_velocity').y) * dt
    bubble_y = GALAXY_HALF[1] * SQRT3
    # One step outside the bubble — and still well outside the bounding
    # sphere, so the OLD rule would not have registered a hit this tick at all.
    t.SetTranslateXYZ(0.0, bubble_y + 0.5 * step, 0.0)
    assert t.GetTranslate().y > obj_members.get(tgt, "_radius"), "premise: outside the bounding sphere"

    hits = _k3_step(dt, [src, tgt])

    assert len(hits) == 1, "the segment crossed the bubble — that is the hit"
    assert t.GetTranslate().y == pytest.approx(bubble_y, abs=1e-3), \
        "the torpedo stops ON the bubble"


def test_torpedo_with_shields_down_still_uses_the_hull_path():
    src, tgt = _shooter(), _target()
    tgt.GetShields().TurnOff()
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    step = abs(_sm.get(t, '_velocity').y) * dt
    bubble_y = GALAXY_HALF[1] * SQRT3
    t.SetTranslateXYZ(0.0, bubble_y + 0.5 * step, 0.0)

    assert _k3_step(dt, [src, tgt]) == [], "no bubble to stop it out here"

    # It carries on and detonates at the bounding sphere, as before.
    t.SetTranslateXYZ(0.0, obj_members.get(tgt, "_radius") + 0.5 * step, 0.0)
    assert len(_k3_step(dt, [src, tgt])) == 1


def test_dorsal_torpedo_reaches_the_thin_axis_of_the_bubble():
    """The dorsal bubble semi-axis (1.22 GU) is far inside the bounding sphere
    (4.03), so the old rule detonated the torpedo 2.81 GU short of the shield."""
    src, tgt = _shooter(), _target()
    t = _torpedo_inbound(src, tgt)
    dt = 1.0 / 60.0
    speed = abs(_sm.get(t, '_velocity').y)
    obj_members.put(t, _velocity=TGPoint3(0.0, 0.0, -speed))  # straight down onto the dorsal
    step = speed * dt
    bubble_z = GALAXY_HALF[2] * SQRT3
    t.SetTranslateXYZ(0.0, 0.0, bubble_z + 0.5 * step)

    hits = _k3_step(dt, [src, tgt])

    assert len(hits) == 1
    assert t.GetTranslate().z == pytest.approx(bubble_z, abs=1e-3)
