"""Every world-space render feed carries only the VIEWED frame, expressed in
the viewed set's local coordinates (system-frames Plan 2, Task 5).

The renderer draws in the viewed set's set-local coordinates, but several sets
coexist (the set you warped away from stays alive, and its ships keep
fighting). Each feed below used to hand the renderer positions from EVERY set,
raw. Every test places one item in each of three sets:

  (a) the viewed set                      -> exactly its raw position,
  (b) another region of the same system   -> local + offset_between(view, set),
  (c) an unmapped set (another frame)     -> absent.
"""
import pytest

import App
import engine.host_loop as host_loop
from engine.appc import explosion_lights, hit_vfx, native_combat, projectiles
from engine.appc.lens_flare import LensFlare_Create, aggregate_lens_flares_for_renderer
from engine.appc.math import TGPoint3
from engine.appc.planet import Planet, Sun
from engine.appc.projectiles import Torpedo, register
from engine.appc.sets import SetClass_Create
from engine.systems import frames
from tests.helpers import bc_assets, native_render_feeds
from tests.helpers.bc_assets import require_game_asset
from tests.helpers.mapped_regions import load_region
from tests.helpers.native_on import native_combat_on  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def _isolate():
    def _clear():
        App.g_kSetManager._sets.clear()
        App.g_kSetManager.ClearRenderedSet()
        projectiles._active.clear()
        explosion_lights.reset()
        hit_vfx.reset()
        host_loop._note_camera_eye(None)
    _clear()
    yield
    _clear()
    native_render_feeds.clear()


@pytest.fixture
def world():
    """Viewed Ona1, the other Ona region, and an unrelated one-set frame."""
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    other = SetClass_Create()
    App.g_kSetManager.AddSet(other, "QuickBattle")
    App.g_kSetManager.MakeRenderedSet("Ona1")
    off = frames.offset_between(ona1, ona2)
    assert off is not None and off != (0.0, 0.0, 0.0), "premise: regions differ"
    assert frames.offset_between(ona1, other) is None, "premise: other frame"
    return ona1, ona2, other, off


def _shifted(p, off):
    return (p[0] + off[0], p[1] + off[1], p[2] + off[2])


def _vfx_feeds():
    """The native VFX feeds in doubles (native_combat.vfx_feeds_debug:
    shockwaves, warp-in flashes, params, hit VFX, explosion lights)."""
    from engine.appc import native_combat
    return native_combat.vfx_feeds_debug()


A, B, C = (1.0, 2.0, 3.0), (4.0, 5.0, 6.0), (7.0, 8.0, 9.0)


# ── the helpers ─────────────────────────────────────────────────────────────

def test_in_view_same_set_is_the_raw_point_itself(world):
    ona1, ona2, other, off = world
    assert frames.in_view(ona1, ona1, *A) == A
    assert frames.in_view(ona1, ona2, *B) == pytest.approx(_shifted(B, off))
    assert frames.in_view(ona1, other, *C) is None
    assert frames.in_view(None, ona1, *A) is None


def test_shifted_returns_the_same_point_for_a_zero_or_missing_offset():
    p = TGPoint3(1.0, 2.0, 3.0)
    assert frames.shifted(p, (0.0, 0.0, 0.0)) is p
    assert frames.shifted(p, None) is p
    q = frames.shifted(p, (10.0, 20.0, 30.0))
    assert (q.x, q.y, q.z) == (11.0, 22.0, 33.0)
    r = frames.shifted(p, (10.0, 20.0, 30.0), -1.0)
    assert (r.x, r.y, r.z) == (-9.0, -18.0, -27.0)


# ── dust planets ────────────────────────────────────────────────────────────

def _planet(pSet, name, xyz, radius):
    p = Planet(radius, "")
    p.SetWorldLocation(TGPoint3(*xyz))
    pSet.AddObjectToSet(p, name)
    return p


def test_aggregate_planets_by_frame(world):
    ona1, ona2, other, off = world
    _planet(ona1, "pa", A, 111.0)
    _planet(ona2, "pb", B, 222.0)
    _planet(other, "pc", C, 333.0)
    out = host_loop._aggregate_planets(
        list(App.g_kSetManager._sets.values()), view=ona1)
    by_r = {e["radius"]: e["position"] for e in out}
    assert by_r[111.0] == A
    assert by_r[222.0] == pytest.approx(_shifted(B, off))
    assert 333.0 not in by_r


def test_aggregate_planets_with_no_view_is_empty(world):
    ona1, *_ = world
    _planet(ona1, "pa", A, 111.0)
    assert host_loop._aggregate_planets([ona1], view=None) == []


# ── lens flares ─────────────────────────────────────────────────────────────

def _flare(pSet, name, xyz, radius):
    sun = Sun(radius=radius, model_path="data/Textures/SunBase.tga")
    sun.SetWorldLocation(xyz)
    pSet.AddObjectToSet(sun, name)
    flare = LensFlare_Create(pSet)
    flare.SetSource(sun, 6)
    flare.AddFlare(8, "data/textures/rays.tga", 0.0, 0.3)
    flare.Build()


def test_lens_flares_by_frame(world):
    require_game_asset("data/textures/rays.tga")
    ona1, ona2, other, off = world
    _flare(ona1, "fa", A, 4001.0)
    _flare(ona2, "fb", B, 4002.0)
    _flare(other, "fc", C, 4003.0)
    out = aggregate_lens_flares_for_renderer(
        bc_assets.GAME_ROOT, [ona1, ona2, other], view=ona1)
    by_r = {e["source_radius"]: e["source_world_pos"] for e in out}
    assert by_r[4001.0] == A
    assert by_r[4002.0] == pytest.approx(_shifted(B, off))
    assert 4003.0 not in by_r


def test_lens_flares_with_no_view_are_empty(world):
    require_game_asset("data/textures/rays.tga")
    ona1, *_ = world
    _flare(ona1, "fa", A, 4001.0)
    assert aggregate_lens_flares_for_renderer(
        bc_assets.GAME_ROOT, [ona1], view=None) == []


# ── torpedoes and their lights (the native torpedo feed) ────────────────────

def _torps():
    return native_render_feeds.torpedoes()[0]


def _torp_lights():
    """Every light the torpedo feed drew (no explosion or emitter light is
    live in these tests, so all are torpedoes')."""
    return native_render_feeds.torpedoes()[1]


def _torpedo(pSet, name, xyz):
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


def _three_torpedoes(world):
    ona1, ona2, other, _off = world
    return (_torpedo(ona1, "ta", A), _torpedo(ona2, "tb", B),
            _torpedo(other, "tc", C))


def test_torpedo_render_data_by_frame(world, native_combat_on):
    *_, off = world
    ta, tb, tc = _three_torpedoes(world)
    by_id = {e["id"]: e["position"] for e in _torps()}
    assert by_id[int(ta._id)] == pytest.approx(A)
    assert by_id[int(tb._id)] == pytest.approx(_shifted(B, off))
    assert int(tc._id) not in by_id


def test_torpedo_lights_by_frame(world, native_combat_on):
    *_, off = world
    _three_torpedoes(world)
    got = [e["position"] for e in _torp_lights()]
    assert len(got) == 2
    assert any(p == pytest.approx(A) for p in got)
    assert any(p == pytest.approx(_shifted(B, off)) for p in got)


def test_torpedo_light_fade_judges_the_converted_position(world,
                                                          native_combat_on):
    """The camera eye is in the viewed set's coordinates; a torpedo that is
    right beside it once converted must not be culled by its raw number."""
    ona1, ona2, _other, off = world
    _torpedo(ona2, "tb", (-off[0], -off[1], -off[2]))   # converts to origin
    host_loop._note_camera_eye((0.0, 0.0, 0.0))
    (entry,) = _torp_lights()
    assert entry["position"] == pytest.approx((0.0, 0.0, 0.0), abs=1e-3)
    assert entry["intensity"] == pytest.approx(host_loop._TORPEDO_LIGHT_INTENSITY)


def test_torpedo_feeds_are_empty_with_no_viewing_set(world, monkeypatch,
                                                     native_combat_on):
    ona1, *_ = world
    App.g_kSetManager.ClearRenderedSet()
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: None)
    assert frames.viewing_set() is None
    _torpedo(ona1, "ta", A)
    torps, lights = native_render_feeds.torpedoes()
    assert torps == [] and lights == []


def test_render_feeds_follow_the_explicit_rendered_set(monkeypatch,
                                                       native_combat_on):
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    player = App.ShipClass_Create()
    player.SetName("Player")
    ona1.AddObjectToSet(player, "Player")
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)
    _torpedo(ona1, "t", (0.0, 0.0, 0.0))
    App.g_kSetManager.MakeRenderedSet("Ona2")      # a cutscene looking at Ona2
    off = frames.offset_between(ona2, ona1)
    (entry,) = _torps()
    assert entry["position"] == pytest.approx(off)  # expressed in Ona2's frame


# ── explosion lights ────────────────────────────────────────────────────────

def _dying_ship(pSet, name, xyz):
    s = App.ShipClass_Create()
    s.SetName(name)
    pSet.AddObjectToSet(s, name)
    s.SetTranslateXYZ(*xyz)
    explosion_lights.register(s, size_gu=10.0, count=1, spacing_s=1.0,
                              life_s=100.0)
    return s


def test_explosion_lights_by_frame(world):
    ona1, ona2, other, off = world
    _dying_ship(ona1, "a", A)
    _dying_ship(ona2, "b", B)
    _dying_ship(other, "c", C)
    explosion_lights.advance(1.0 / 60.0)
    out = _vfx_feeds()[4]
    got = [e["position"] for e in out]
    assert len(got) == 2
    assert A in got
    assert any(p == pytest.approx(_shifted(B, off)) for p in got)
    for e in out:
        assert set(e) == {"position", "color", "radius", "intensity"}, (
            "the birth set is engine-side bookkeeping; it never reaches "
            "the renderer")


# ── hit VFX ─────────────────────────────────────────────────────────────────

def test_hit_vfx_by_frame(world):
    import _dauntless_host as _h
    ona1, ona2, other, off = world
    iid = _h.create_instance(0)
    hit_vfx.spawn(TGPoint3(*A), pSet=ona1, instance_id=iid)
    hit_vfx.spawn(TGPoint3(*B), pSet=ona2)
    hit_vfx.spawn(TGPoint3(*C), pSet=other)
    out = _vfx_feeds()[3]
    _h.destroy_instance(iid)
    got = [e["position"] for e in out]
    assert len(got) == 2
    assert A in got
    assert any(p == pytest.approx(_shifted(B, off)) for p in got)
    assert "set" not in out[0]


def test_a_hull_hit_records_the_ships_set(world, monkeypatch):
    from engine.appc import hit_feedback
    ona1, ona2, *_ = world
    ship = App.ShipClass_Create()
    ship.SetName("S")
    ona2.AddObjectToSet(ship, "S")
    from tests.helpers.hit_present_spy import present
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    present(ship=ship, source=None, point=TGPoint3(*B), normal=None,
            damage=1.0, absorbed_hull=1.0, weapon_type="phaser",
            ship_instances=None)
    (entry,) = hit_vfx.snapshot()
    assert entry["set"] is ona2


# ── beams (the native beam feed) ────────────────────────────────────────────

def _tractor_beams(ships):
    return native_render_feeds.beams(ships)[1]


def test_beams_by_frame(world, native_combat_on):
    """A tow in each set, each beam's ends in its own set: Ona1's drawn raw,
    Ona2's shifted into Ona1's coordinates, the other frame's not drawn."""
    ona1, ona2, other, off = world
    up = (0.0, 50.0, 0.0)
    ships = [_tractor_pair(pSet, at, pSet, _shifted(at, up))
             for pSet, at in ((ona1, A), (ona2, B), (other, C))]
    out = _tractor_beams(ships)
    targets = [d["target"] for d in out]
    assert len(out) == 4                  # two pairs, outer + inner each
    assert any(t == pytest.approx(_shifted(A, up)) for t in targets)
    bx = _shifted(_shifted(B, up), off)
    assert any(t == pytest.approx(bx) for t in targets)
    assert not any(t == pytest.approx(_shifted(C, up)) for t in targets)


# ═════ Fix round 1 ═══════════════════════════════════════════════════════════

# ── (1) the bridge is not a space scene ─────────────────────────────────────

def _bridge():
    from engine.appc.bridge_set import BridgeSet_Create
    b = BridgeSet_Create()
    App.g_kSetManager.AddSet(b, "bridge")
    return b


def test_feeds_survive_a_cutscene_that_ends_on_the_bridge(monkeypatch,
                                                          native_combat_on):
    """E6M1:1651 & co end cutscenes with ChangeRenderedSet("bridge"), and only
    a warp resets it -- the tactical view must keep drawing the player's set."""
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    _bridge()
    player = App.ShipClass_Create()
    player.SetName("Player")
    ona1.AddObjectToSet(player, "Player")
    monkeypatch.setattr(App, "Game_GetCurrentPlayer", lambda: player)
    _torpedo(ona1, "t", A)

    App.g_kSetManager.MakeRenderedSet("bridge")
    (entry,) = _torps()
    assert entry["position"] == pytest.approx(A)   # Ona1's own coordinates

    App.g_kSetManager.MakeRenderedSet("Ona2")      # a space cutscene
    (entry,) = _torps()
    assert entry["position"] == pytest.approx(
        _shifted(A, frames.offset_between(ona2, ona1)))


# ── (2) beams: each endpoint in its own set, real descriptor path ──────────

def _tractor_pair(shooter_set, shooter_xyz, target_set, target_xyz):
    from unittest.mock import patch
    from tests.unit.test_tractor_beam_render_data import (
        _ship_with_tractor, _target)
    ship, parent = _ship_with_tractor()
    target = _target()
    # Engage at the helpers' in-range positions in ONE set, THEN place the
    # pair: the weapon's range gate is not what this file tests, the drawn
    # beam is. The interim cross-set weapon guard (system-frames Plan 2
    # Ruling 5) refuses a cross-set engagement, so the target joins its own
    # set only once the beam is lit (no tick runs here to drop it).
    shooter_set.AddObjectToSet(ship, "Source")
    shooter_set.AddObjectToSet(target, "Target")
    with patch("engine.audio.tg_sound.TGSoundManager.instance"):
        parent.StartFiring(target, None)
    assert parent.IsFiring()
    if target_set is not shooter_set:
        shooter_set.RemoveObjectFromSet("Target")
        target_set.AddObjectToSet(target, "Target")
    ship.SetTranslateXYZ(*shooter_xyz)
    target.SetTranslateXYZ(*target_xyz)
    return ship


def test_a_beam_across_regions_draws_each_end_in_its_own_set(
        world, native_combat_on):
    ona1, ona2, _other, off = world
    # The same geometry built in ONE set: the target where Ona2's (0,50,0)
    # sits in Ona1's coordinates.
    base_ship = _tractor_pair(ona1, (0.0, 0.0, 0.0),
                              ona1, _shifted((0.0, 50.0, 0.0), off))
    baseline = _tractor_beams([base_ship])
    ona1.RemoveObjectFromSet("Source")
    ona1.RemoveObjectFromSet("Target")
    assert len(baseline) == 2

    ship = _tractor_pair(ona1, (0.0, 0.0, 0.0), ona2, (0.0, 50.0, 0.0))
    out = _tractor_beams([ship])
    assert len(out) == 2
    for got, want in zip(out, baseline):
        assert got["emitter"] == pytest.approx(want["emitter"])
        assert got["target"] == pytest.approx(want["target"])
    assert out[0]["target"] == pytest.approx(_shifted((0.0, 50.0, 0.0), off))

    # Viewed from Ona2 the TARGET end is raw and the emitter end shifts.
    App.g_kSetManager.MakeRenderedSet("Ona2")
    back = frames.offset_between(ona2, ona1)
    out2 = _tractor_beams([ship])
    assert out2[0]["target"] == pytest.approx((0.0, 50.0, 0.0))
    assert out2[0]["emitter"] == pytest.approx(
        _shifted(baseline[0]["emitter"], back))


def test_a_beam_at_a_target_in_another_frame_is_not_drawn(
        world, native_combat_on):
    ona1, _ona2, other, _off = world
    ship = _tractor_pair(ona1, (0.0, 0.0, 0.0), other, (0.0, 50.0, 0.0))
    assert _tractor_beams([ship]) == []


# ── (3) shockwaves ──────────────────────────────────────────────────────────

def test_shockwaves_by_frame(world):
    from engine.appc import shockwaves
    ona1, ona2, other, off = world
    shockwaves.reset()
    try:
        shockwaves.spawn(TGPoint3(*A), 1.0, 5.0, pSet=ona1)
        shockwaves.spawn(TGPoint3(*B), 2.0, 5.0, pSet=ona2)
        shockwaves.spawn(TGPoint3(*C), 3.0, 5.0, pSet=other)
        out = _vfx_feeds()[0]
    finally:
        shockwaves.reset()
    by_r = {e["max_radius"]: e["world_center"] for e in out}
    assert by_r[1.0] == A
    assert by_r[2.0] == pytest.approx(_shifted(B, off))
    assert 3.0 not in by_r
    for e in out:
        assert set(e) == {"world_center", "max_radius", "age", "lifetime", "tint"}


def test_a_breach_shockwave_records_the_ships_set(world):
    """The native detonation (Stage 9+10 Task C3) spawns into the native
    shockwave table with the ship's containing set (its owned reference)."""
    from engine.appc import shockwaves, warp_core_breach
    from engine.appc.subsystems import PowerSubsystem
    ona1, ona2, *_ = world
    ship = App.ShipClass_Create()
    ship.SetName("Doomed")
    ship.SetPowerSubsystem(PowerSubsystem("Core"))
    ona2.AddObjectToSet(ship, "Doomed")
    shockwaves.reset()
    try:
        warp_core_breach.detonate(ship)
        assert [e["set"] for e in shockwaves.render_data()] == [ona2]
    finally:
        shockwaves.reset()


# ── (3) world-anchored particles ────────────────────────────────────────────

def _world_smoke(pSet, xyz):
    from engine.appc import particles as P
    c = P.AnimTSParticleController()
    c.SetEmitLife(1.0); c.SetEmitFrequency(0.05); c.SetEffectLifeTime(100.0)
    c.CreateTarget("data/Textures/Effects/ExplosionB.tga")
    c.SetEmitPositionAndDirection(xyz, (0.0, -1.0, 0.0))
    c.AttachEffect(pSet.GetEffectRoot())
    P.EffectAction_Create(c).Start()
    return c


def test_world_anchored_particles_by_frame(world):
    from engine.appc import particles as P
    ona1, ona2, other, off = world
    P.reset()
    try:
        _world_smoke(ona1, A)
        _world_smoke(ona2, B)
        _world_smoke(other, C)
        got = [d["emit_pos"] for d in native_combat.particles_feed_debug()]
    finally:
        P.reset()
    assert len(got) == 2
    assert A in got
    assert any(p == pytest.approx(_shifted(B, off)) for p in got)


def test_a_particle_on_an_unrealized_ship_is_placed_by_the_ships_set(world):
    """The wreck-site branch: an emit-from ship with no render instance --
    every ship in a left-behind set -- is drawn at its store position (its
    GetWorldLocation)."""
    from engine.appc import particles as P
    ona1, ona2, other, off = world
    P.reset()
    try:
        for pSet, name, xyz in ((ona1, "a", A), (ona2, "b", B), (other, "c", C)):
            s = App.ShipClass_Create()
            s.SetName(name)
            pSet.AddObjectToSet(s, name)
            s.SetTranslateXYZ(*xyz)
            c = _world_smoke(pSet, (0.0, 0.0, 0.0))
            c.SetEmitFromObject(s)
        got = [d["emit_pos"] for d in native_combat.particles_feed_debug()]
    finally:
        P.reset()
    assert len(got) == 2
    assert A in got
    assert any(p == pytest.approx(_shifted(B, off)) for p in got)


def test_instance_attached_particles_pass_through_untouched(world):
    """Resolved in C++ through inst->world (particle_pass.cc:185-189): the
    body-frame emit_pos must not be shifted. The instance is the ship row's
    (Stage 9+10 D3), which the session map owns."""
    import _dauntless_host as _h
    from engine.appc import particles as P
    from tests.helpers import fake_instances
    ona1, *_ = world
    P.reset()
    iid = _h.create_instance(0)
    try:
        s = App.ShipClass_Create()
        s.SetName("a")
        ona1.AddObjectToSet(s, "a")
        fake_instances.make({s: iid})
        c = _world_smoke(ona1, (0.0, 1.0, 0.0))
        c.SetEmitFromObject(s)
        (d,) = native_combat.particles_feed_debug()
    finally:
        P.reset()
        fake_instances.make({})
        _h.destroy_instance(iid)
    assert (d["instance_id"].index, d["instance_id"].generation) == \
        (iid.index, iid.generation)
    assert d["emit_pos"] == (0.0, 1.0, 0.0)


# ── (3) debris chunks ───────────────────────────────────────────────────────

class _ChunkRenderer:
    def __init__(self):
        self.transforms, self.visible = {}, {}

    def set_world_transform(self, iid, mat):
        self.transforms[iid] = mat

    def set_visible(self, iid, v):
        self.visible[iid] = v

    def destroy_instance(self, iid):
        pass


def _chunk_mesh_origin(c):
    """loc - R . centroid from the chunk's native record (the mesh origin
    the native chunk tick pushes; Stage 11+12 Task C2)."""
    import _dauntless_host as _h
    from engine.appc.math import TGMatrix3
    row = _h.chunk_row(c)
    rot = TGMatrix3()
    rot.set_from_tuple(row[1])
    off = TGPoint3(*row[10])
    off.MultMatrixLeft(rot)
    loc = row[0]
    return TGPoint3(loc[0] - off.x, loc[1] - off.y, loc[2] - off.z)


def test_debris_chunks_by_frame(world, monkeypatch):
    """The native chunk tick (Stage 11+12 Task C2) pushes each chunk in the
    VIEWED set's coordinates: its pushes read back through its render
    observer (the matrix's translation column)."""
    import _dauntless_host as _h
    from engine.appc import debris_chunk as dc
    from engine.systems import frames
    ona1, ona2, other, off = world
    seen = _ChunkRenderer()
    dc.clear(True)
    try:
        chunks = []
        for pSet, name, xyz in ((ona1, "a", A), (ona2, "b", B),
                                (other, "c", C)):
            s = App.ShipClass_Create()
            s.SetName(name)
            pSet.AddObjectToSet(s, name)
            s.SetTranslateXYZ(*xyz)
            chunks.append(dc.spawn(_h.create_instance(0), s, 100,
                                   (0.0, 0.0, 0.0), 0.5, parent_mass=100.0,
                                   parent_occupied_cells=1000))
        origins = [_chunk_mesh_origin(c) for c in chunks]

        def observed(name, iid, value):
            if name == "set_world_transform":
                seen.set_world_transform(iid, (value[3], value[7], value[11]))
            elif name == "set_visible":
                seen.set_visible(iid, value)
        _h.chunks_set_render_observer(observed)
        _h.frame_view_set(frames.viewing_set())
        _h.chunks_tick(0.0)
    finally:
        _h.chunks_set_render_observer(None)
        dc.clear(True)
    a, b, c = (ch.iid for ch in chunks)
    oa, ob = origins[0], origins[1]
    assert seen.transforms[a] == (oa.x, oa.y, oa.z)
    assert a not in seen.visible, "a same-set chunk makes no visibility call"
    assert seen.transforms[b] == pytest.approx(_shifted((ob.x, ob.y, ob.z), off))
    assert c not in seen.transforms
    assert seen.visible[c] is False


def _severing_ship(pSet, name, xyz):
    s = App.ShipClass_Create()
    s.SetName(name)
    pSet.AddObjectToSet(s, name)
    s.SetTranslateXYZ(*xyz)
    return s


def _detach_renderer(monkeypatch):
    from engine import renderer
    r = _ChunkRenderer()
    for name in ("set_rim_eligible", "set_rim_strength", "set_emissive_scale"):
        monkeypatch.setattr(renderer, name, lambda *a, **k: None)
    monkeypatch.setattr(renderer, "set_world_transform", r.set_world_transform)
    monkeypatch.setattr(renderer, "set_visible", r.set_visible)
    monkeypatch.setattr(host_loop, "_world_matrix_from",
                        lambda o, rot, scale: (o.x, o.y, o.z))
    return r


def test_a_severed_chunks_first_frame_is_in_view_coordinates(world, monkeypatch):
    """REGRESSION (final review M2): part_detach_render pushed the chunk's
    FIRST pose in the ship's set-local coordinates, while debris_chunk.tick
    pushes every later one in the VIEWED set's -- a chunk severed off a ship
    in a sibling region flashed one frame a region-offset away."""
    from engine.appc import part_detach_render
    ona1, ona2, other, off = world
    r = _detach_renderer(monkeypatch)
    ship = _severing_ship(ona2, "b", B)
    part_detach_render._copy_render_state(ship, 901)
    assert r.transforms[901] == pytest.approx(_shifted(B, off))
    assert r.visible[901] is True


def test_a_severed_chunk_in_another_frame_starts_hidden(world, monkeypatch):
    """Same rule as debris_chunk.tick: not in the viewed frame -> hidden, and
    the chunk carries _frame_hidden so tick re-shows it when it is viewed."""
    from engine.appc import part_detach_render
    ona1, ona2, other, off = world
    r = _detach_renderer(monkeypatch)
    ship = _severing_ship(other, "c", C)
    assert part_detach_render._copy_render_state(ship, 902) is False
    assert 902 not in r.transforms
    assert r.visible[902] is False


# ── (3) emitter-light fade on the converted hull position ──────────────────

def test_emitter_light_fade_judges_the_converted_hull_position(world):
    from tests.unit.test_dynamic_light_camera_fade import _point_prop, _Sub
    from engine.appc import light_emitters
    ona1, ona2, other, off = world
    host_loop._note_camera_eye((0.0, 0.0, 0.0))
    ships, emitters = {}, {}
    placements = ((ona1, "a", (20.0, 0.0, 0.0)),
                  (ona2, "b", (-off[0], -off[1], -off[2])),   # -> the origin
                  (other, "c", (0.0, 0.0, 0.0)))
    for iid, (pSet, name, xyz) in enumerate(placements, start=1):
        s = App.ShipClass_Create()
        s.SetName(name)
        pSet.AddObjectToSet(s, name)
        s.SetTranslateXYZ(*xyz)
        prop = _point_prop(intensity=2.0)
        spec = light_emitters.baked_emitters(prop)[0]
        ships[s] = iid
        emitters[iid] = [(_Sub(prop), False, False, 0.0, spec,
                          light_emitters.emitter_spec_to_struct(spec))]
    out = host_loop._build_emitter_light_render_data(ships, emitters)
    assert sorted(d["instance_id"] for d in out) == [1, 2]
    assert all(d["intensity"] == pytest.approx(2.0) for d in out)
