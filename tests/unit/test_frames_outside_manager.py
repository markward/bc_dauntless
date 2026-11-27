"""A set OUTSIDE the set manager is refused as before the frames moved onto
the Set row (native App layer Stage 11+12 Task A3, fix round 1; like for
like: the controller's ruling on A3 concern 1).

The deleted per-frame tables were built from ``App.g_kSetManager``'s sets
only (``native_combat._beam_frames``; ``native_collisions.set_frames`` over
the manager's sets and the debris chunks' sets): a set outside the manager
had no entry. Each native reader refused it -- the beam, torpedo, VFX
(hit, shockwave, warp-in, explosion light) and particle feeds counted a
``frames`` skip, the collision step read "never interacts", and the
row-based ``_h.frame_offset`` follows the feeds' rule (ValueError) -- even
where Python's ``frames.py`` (which never asks the manager) would answer.
The membership is the Set row's ``set_in_manager``, written at the
manager's doors (the set order push of ``SetManager._sets``).

Two ways a set is outside: built with ``SetClass_Create`` and never
``AddSet``-ed (here named and marked onto a region of the viewed system,
so frames.py WOULD place it), and a mapped region ``DeleteSet``-ed while
its objects live on. (K3 / K4's step compares are NOT here: their deleted
per-step table framed the step's sets with no manager filter, so the rows
answer them as before.)
"""
import pytest

import App
import _dauntless_host as _h
import engine.host_loop as host_loop
from engine.appc import (explosion_lights, hit_vfx, native_combat, projectiles,
                         shockwaves)
from engine.appc.math import TGPoint3
from engine.appc.sets import SetClass_Create
from engine.systems import frames, region_hooks
from tests.helpers import native_render_feeds
from tests.helpers.mapped_regions import load_region
from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)

A = (1.0, 2.0, 3.0)
B = (4.0, 5.0, 6.0)


@pytest.fixture(autouse=True)
def _isolate():
    def _clear():
        App.g_kSetManager._sets.clear()
        App.g_kSetManager.ClearRenderedSet()
        projectiles._active.clear()
        explosion_lights.reset()
        hit_vfx.reset()
        shockwaves.reset()
        host_loop._note_camera_eye(None)
    _clear()
    yield
    _clear()
    native_render_feeds.clear()


def _never_added():
    """A set never AddSet-ed, named and marked onto Ona's second region:
    frames.py places it in the viewed system's frame."""
    s = SetClass_Create()
    s.SetName("Ona2")
    region_hooks.mark_mapped(s)
    return s


def _deleted():
    """Ona's second region, mapped, then DeleteSet-ed (held here)."""
    s = load_region("Ona", "Ona2")
    App.g_kSetManager.DeleteSet("Ona2")
    assert App.g_kSetManager.GetSet("Ona2") is None
    return s


OUTSIDE = {"never_added": _never_added, "deleted": _deleted}


@pytest.fixture
def view():
    ona1 = load_region("Ona", "Ona1")
    App.g_kSetManager.MakeRenderedSet("Ona1")
    return ona1


def _premise(view, outside):
    """frames.py itself WOULD place the outside set (same system frame)."""
    assert frames.offset_between(view, outside) is not None


# ── the membership on the row, at the manager's doors ───────────────────────

def _member(s):
    return _h.combat_dump(native_combat._h.handle_of(s))["set_in_manager"]


def test_the_row_follows_the_manager_doors():
    s = SetClass_Create()
    assert _member(s) == 0                       # never added
    App.g_kSetManager.AddSet(s, "Doors")
    assert _member(s) == 1
    App.g_kSetManager.DeleteSet("Doors")
    assert _member(s) == 0
    App.g_kSetManager.AddSet(s, "Doors")
    App.g_kSetManager.RemoveSet("Doors")
    assert _member(s) == 0
    App.g_kSetManager.AddSet(s, "Doors")
    App.g_kSetManager.DeleteAllSets()
    assert _member(s) == 0


def test_a_row_registered_after_its_set_was_added_is_a_member():
    """A Set row (re)made while the set is already in the manager (a
    deferred registration, a forget_rows re-register) reads its membership
    at the door that pushes its frame."""
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, "Late")
    _h.test_set_row_put(s, set_in_manager=0)
    assert _member(s) == 0
    native_combat.push_set_frame(s)
    assert _member(s) == 1


def test_a_replaced_manager_is_synced_before_a_read(monkeypatch, view):
    """App.g_kSetManager swapped for a new manager (a harness, a test):
    the readers sync it first (sets.current_manager_sync, as the native
    rosters do), so the old manager's sets stop being members."""
    from engine.appc.sets import SetManager
    s = load_region("Ona", "Ona2")
    assert _member(s) == 1
    fresh = SetManager()
    fresh._sets["Ona1"] = view
    monkeypatch.setattr(App, "g_kSetManager", fresh)
    with pytest.raises(ValueError):
        _h.frame_offset(native_combat._h.handle_of(view),
                        native_combat._h.handle_of(s))
    assert _member(s) == 0


# ── _h.frame_offset (the feeds' rule) ───────────────────────────────────────

@pytest.mark.parametrize("how", sorted(OUTSIDE))
def test_frame_offset_refuses_a_set_outside_the_manager(view, how):
    outside = OUTSIDE[how]()
    _premise(view, outside)
    hv, ho = native_combat._h.handle_of(view), native_combat._h.handle_of(outside)
    with pytest.raises(ValueError, match="set manager"):
        _h.frame_offset(hv, ho)
    with pytest.raises(ValueError, match="set manager"):
        _h.frame_offset(ho, hv)
    assert _h.frame_offset(ho, ho) == (0.0, 0.0, 0.0)  # `a is b`: unresolved


# ── the torpedo feed ────────────────────────────────────────────────────────

def _torpedo(pSet, name, xyz):
    from engine.appc.projectiles import Torpedo, register
    t = Torpedo()
    c = App.TGColorA()
    c.SetRGBA(1.0, 0.25, 0.0, 1.0)
    t.CreateTorpedoModel(
        "data/Textures/Tactical/TorpedoCore.tga", c, 0.2, 1.2,
        "data/Textures/Tactical/TorpedoGlow.tga", c, 3.0, 0.3, 0.6,
        "data/Textures/Tactical/TorpedoFlares.tga", c, 8, 0.7, 0.4,
    )
    t.SetTranslateXYZ(*xyz)
    pSet.AddObjectToSet(t, name)
    register(t)
    return t


def test_the_torpedo_feed_refuses_a_never_added_set(view, native_combat_on):
    outside = _never_added()
    _premise(view, outside)
    ta = _torpedo(view, "ta", A)
    tb = _torpedo(outside, "tb", B)
    native_combat.reset_torpedo_feed_counts()
    torps, _lights = native_render_feeds.torpedoes()
    ids = {e["id"] for e in torps}
    assert int(ta._id) in ids and int(tb._id) not in ids
    assert native_combat.torpedo_feed_counts()["skips"]["frames"] == 1


# ── the beam feed ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", sorted(OUTSIDE))
def test_the_beam_feed_refuses_a_set_outside_the_manager(view, how,
                                                         native_combat_on):
    from tests.unit.test_render_feeds_by_frame import _tractor_pair
    outside = OUTSIDE[how]()
    _premise(view, outside)
    up = (0.0, 50.0, 0.0)
    inside = _tractor_pair(view, A, view, (A[0], A[1] + 50.0, A[2]))
    away = _tractor_pair(outside, B, outside, (B[0], B[1] + 50.0, B[2]))
    native_combat.reset_beam_feed_counts()
    _phasers, tractors = native_render_feeds.beams([inside, away])
    assert len(tractors) == 2                     # Ona1's pair alone
    assert all(t["target"] == pytest.approx(
        (A[0] + up[0], A[1] + up[1], A[2] + up[2])) for t in tractors)
    assert native_combat.beam_feed_counts()["skips"]["frames"] == 1


# ── the VFX feeds (hit, shockwave, warp-in, explosion light) ────────────────

@pytest.mark.parametrize("how", sorted(OUTSIDE))
def test_the_vfx_feeds_refuse_a_set_outside_the_manager(view, how,
                                                        native_combat_on):
    from engine.appc import warp_in_flash
    outside = OUTSIDE[how]()
    _premise(view, outside)
    native_combat.reset_vfx_feed_counts()
    for pSet in (view, outside):
        hit_vfx.spawn(TGPoint3(0.0, 0.0, 0.0), pSet=pSet)
        shockwaves.spawn((0.0, 0.0, 0.0), 1.0, 1.0, pSet=pSet)
        warp_in_flash.spawn(pSet, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 1.0, 1.0)
        explosion_lights.register_at((0.0, 0.0, 0.0), pSet, size_gu=1.0,
                                     life_s=1.0)
    explosion_lights.advance(0.05)
    assert native_combat.vfx_feed() is True
    assert native_combat.torpedo_feed(None, {}, None) is True
    assert len(_h.hit_vfx_debug()) == len(_h.shockwaves_debug()) == \
        len(_h.warp_in_flashes_debug()) == len(_h.dynamic_lights_debug()) == 1
    skips = native_combat.vfx_feed_counts()["skips"]
    assert {k: v for k, v in skips.items() if v} == {
        "hit_vfx_frames": 1, "shockwaves_frames": 1, "warp_in_frames": 1,
        "explosion_frames": 1}
    warp_in_flash.reset()


# ── the particle feed ───────────────────────────────────────────────────────

@pytest.mark.parametrize("how", sorted(OUTSIDE))
def test_the_particle_feed_refuses_a_set_outside_the_manager(
        view, how, native_combat_on):
    from engine.appc import particles as P
    from tests.unit.test_render_feeds_by_frame import _world_smoke
    outside = OUTSIDE[how]()
    _premise(view, outside)
    P.reset()
    try:
        _world_smoke(view, A)
        _world_smoke(outside, B)
        native_combat.reset_vfx_feed_counts()
        assert native_combat.vfx_feed() is True
        got = [d["emit_pos"] for d in _h.particle_emitters_debug()]
        skips = native_combat.vfx_feed_counts()["skips"]
    finally:
        P.reset()
    assert got == [A]
    assert skips["particles_frames"] == 1


# ── the collision step's frames ─────────────────────────────────────────────

@pytest.mark.parametrize("how", sorted(OUTSIDE))
def test_collisions_never_pair_a_set_outside_the_manager(view, how):
    outside = OUTSIDE[how]()
    _premise(view, outside)
    hv, ho = native_combat._h.handle_of(view), native_combat._h.handle_of(outside)
    assert _h.combat_test_coll_offset(hv, ho) is None
    assert _h.combat_test_coll_offset(ho, hv) is None
    assert _h.combat_test_coll_offset(ho, ho) == (0.0, 0.0, 0.0)
