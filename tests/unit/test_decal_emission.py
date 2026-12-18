"""A hit's presentation must emit a decal exactly when hull damage was
dealt, and never when shields fully absorbed the hit (the shield-gating
fix). Native since Stage 9+10 Task D5 (HIT_PRESENT's body, native/src/host/
hit_present.h): each hit is a real ship with a real headless instance,
delivered as combat.apply_hit hands it over; the decal is observed through
the presentation observer ("damage_decal_add": the host_io call's
arguments)."""
import pytest

from engine.appc import hit_feedback
from engine.appc import damage_decals as dd
from tests.helpers import game_clock
from tests.helpers.hit_present_spy import observe, present, ship as make_ship

import _dauntless_host as _h


class _Pt:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Decals:
    """The native body's decals as host_io.damage_decal_add's arguments
    (instance_id, world_point, world_normal, radius, intensity,
    weapon_class, time, world_tangent, dent)."""

    def __init__(self, calls):
        self._calls = calls

    @property
    def decal_calls(self):
        out = []
        for (iid, point, normal, radius, intensity, wclass, t), kw in \
                self._calls.decals:
            out.append(dict(instance_id=iid, world_point=point,
                            world_normal=normal, radius=radius,
                            intensity=intensity, weapon_class=wclass, time=t,
                            world_tangent=kw["world_tangent"],
                            dent=kw["dent"]))
        return out


@pytest.fixture
def decal(monkeypatch):
    return _Decals(observe(monkeypatch))


_IIDS = []


@pytest.fixture(autouse=True)
def _instances(monkeypatch):
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    yield
    for iid in _IIDS:
        _h.destroy_instance(iid)
    _IIDS.clear()


@pytest.fixture
def patched(monkeypatch):
    # Deterministic game clock (the real one).
    game_clock.pin(monkeypatch, 42.0)
    return monkeypatch


def _iid():
    iid = _h.create_instance(0)
    _IIDS.append(iid)
    return iid


def _dispatch(*, absorbed_hull, weapon_type="torpedo", normal=_Pt(0, 0, 1),
              persist_decal=True, tangent=None, decal_radius=None,
              decal_dent=0.0):
    ship = make_ship("Scarred")
    iid = _iid()
    present(
        ship=ship, source=None, point=_Pt(1, 2, 3), normal=normal,
        damage=10.0, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=absorbed_hull, sub_transition=None,
        ship_instances={ship: iid},
        weapon_type=weapon_type, radius=0.2, persist_decal=persist_decal,
        tangent=tangent, decal_radius=decal_radius, decal_dent=decal_dent,
    )
    return iid


def test_decal_emitted_when_hull_damaged(patched, decal):
    iid = _dispatch(absorbed_hull=5.0)
    assert len(decal.decal_calls) == 1
    call = decal.decal_calls[0]
    got = call["instance_id"]
    assert (got.index, got.generation) == (iid.index, iid.generation)
    assert call["world_point"] == (1, 2, 3)
    assert call["weapon_class"] == dd.WEAPON_CLASS_SCORCH
    # r_hit (0.2) is scaled by the per-class visual radius scale before emit.
    assert call["radius"] == pytest.approx(
        0.2 * dd.decal_radius_scale(dd.WEAPON_CLASS_SCORCH))
    assert call["time"] == 42.0
    assert 0.0 < call["intensity"] <= 1.0


def test_no_decal_when_shields_absorbed(patched, decal):
    _dispatch(absorbed_hull=0.0)        # shields ate it
    assert decal.decal_calls == []


def test_phaser_emits_heat_glow_class(patched, decal):
    _dispatch(absorbed_hull=3.0, weapon_type="phaser")
    assert decal.decal_calls[0]["weapon_class"] == dd.WEAPON_CLASS_HEAT_GLOW


def test_no_decal_without_normal(patched, decal):
    # No surface normal (sphere-entry / fallback hit) -> no decal; we lack a
    # reliable orientation for normal-aware falloff.
    _dispatch(absorbed_hull=5.0, normal=None)
    assert decal.decal_calls == []


def test_headless_host_none_is_safe(patched, decal):
    # With no renderer instance (an empty map) the hit emits no decal and
    # does not raise.
    ship = make_ship("Unseen")
    present(
        ship=ship, source=None, point=_Pt(1, 2, 3), normal=_Pt(0, 0, 1),
        damage=10.0, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0,
        absorbed_hull=5.0, sub_transition=None,
        ship_instances={},  # unmapped: caller-side skip
        weapon_type="torpedo", radius=0.2,
    )
    assert decal.decal_calls == []


def test_no_decal_when_persist_decal_false(patched, decal):
    # God mode (combat passes persist_decal=False): hull "damage" is still
    # reported for the transient spark, but must NOT leave a persistent scar.
    _dispatch(absorbed_hull=5.0, persist_decal=False)
    assert decal.decal_calls == []


def test_collision_emits_scuff_with_tangent_and_decal_radius(patched, decal):
    _dispatch(absorbed_hull=5.0, weapon_type="collision",
              tangent=_Pt(0, 1, 0), decal_radius=2.5)
    assert len(decal.decal_calls) == 1
    c = decal.decal_calls[0]
    assert c["weapon_class"] == dd.WEAPON_CLASS_SCUFF
    assert c["world_tangent"] == (0, 1, 0)
    assert c["radius"] == pytest.approx(2.5)        # chord, scale 1.0 — NOT 0.2 * anything


def test_weapon_callers_pass_no_tangent_and_keep_the_weapon_radius(patched, decal):
    _dispatch(absorbed_hull=5.0)                     # torpedo, radius=0.2
    c = decal.decal_calls[0]
    assert c["world_tangent"] is None
    assert c["radius"] == pytest.approx(0.2 * dd.decal_radius_scale(dd.WEAPON_CLASS_SCORCH))


def test_decal_radius_none_falls_back_to_the_hit_radius_for_a_collision(patched, decal):
    _dispatch(absorbed_hull=5.0, weapon_type="collision")
    assert decal.decal_calls[0]["radius"] == pytest.approx(0.2)


def test_dent_weight_reaches_the_decal(patched, decal):
    _dispatch(absorbed_hull=5.0, weapon_type="collision", decal_dent=1.0)
    assert decal.decal_calls[0]["dent"] == 1.0
    _dispatch(absorbed_hull=5.0)                 # weapons: never a dent
    assert decal.decal_calls[1]["dent"] == 0.0
