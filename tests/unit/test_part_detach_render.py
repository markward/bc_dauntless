"""A severed part's debris chunk must inherit the parent's render state.

REGRESSION (finding I2). `renderer.create_instance(model)` hands back an
instance with `Instance::world` at IDENTITY and `Instance::rim_eligible`
false. Left uncopied, that meant two live bugs:

  * no Fresnel rim -- the chunk read as a different material from the hull
    it just left (rim_eligible defaults false; planets and debris share
    that default on purpose, but a ship-hull chunk must not).
  * a one-frame flash at the world origin, in MODEL units, at scale 1
    (100x too big) -- `debris_chunk.tick` (which pushes the chunk's real,
    drifting transform) runs on the NEXT tick, and a severance triggered
    from inside `collisions.tick_collisions` happens AFTER this frame's
    `debris_chunk.tick` already ran.

The native structure-chunk path (`renderer::apply_severed_pieces`) already
copies world/visible/pass/comm_set_id/rim_eligible/rim_strength from parent
to child for exactly this reason, and sets emissive_scale 0 (a dead chunk);
this mirrors it for the appendage-severance chunk, using what Python can
actually reach (there is no getter for a live instance's current pass /
comm_set_id / rim_eligible / rim_strength / visible -- see the fix report).
"""
import pytest
import _dauntless_host as _h

from engine.appc import part_detach_render
from engine.appc.math import TGPoint3, TGMatrix3
from tests.helpers import art_members
from tests.helpers.art_ship import ArtShip, place


class _FakeRenderer:
    def __init__(self, model=77):
        self.model = model
        self.created = []
        self.world = {}
        self.visible = {}
        self.rim_eligible = {}
        self.rim_strength = {}
        self.emissive = {}
        self.surface_rock = {}

    def create_instance(self, model):
        iid = 900 + len(self.created)
        self.created.append(model)
        return iid

    def set_world_transform(self, iid, mat):
        self.world[iid] = mat

    def set_visible(self, iid, v):
        self.visible[iid] = v

    def set_rim_eligible(self, iid, v):
        self.rim_eligible[iid] = v

    def set_rim_strength(self, iid, v):
        self.rim_strength[iid] = v

    def set_surface_rock(self, iid, v):
        self.surface_rock[iid] = v

    def set_emissive_scale(self, iid, v):
        self.emissive[iid] = v

    def set_instance_atmosphere(self, iid, params):
        pass

    def set_instance_surface(self, iid, params):
        pass


class _Ship(ArtShip):
    """Stands in for a ShipClass. Mirrors only the surface _spawn_chunk touches."""

    def __init__(self, pSet=None):
        super().__init__()
        art_members.set_leaf(self, "birdofprey")
        self._loc = TGPoint3(10.0, 20.0, 30.0)
        self._rot = TGMatrix3()
        self._set = pSet
        # The record holds the same pose the getters answer (art_ship's
        # rule): a C reader sees (10, 20, 30) too.
        place(self, (10.0, 20.0, 30.0), self._rot)

    def GetContainingSet(self): return self._set

    def GetWorldLocation(self): return self._loc
    def GetWorldRotation(self): return self._rot
    def GetVelocity(self): return TGPoint3(0.0, 0.0, 0.0)
    def GetScale(self): return 1.0
    def GetMass(self): return 4000.0
    def GetSpecularKs(self): return None


@pytest.fixture
def fr(monkeypatch):
    from engine import renderer as real_renderer, host_io

    fake = _FakeRenderer()
    monkeypatch.setattr(real_renderer, "create_instance", fake.create_instance)
    monkeypatch.setattr(real_renderer, "set_world_transform", fake.set_world_transform)
    monkeypatch.setattr(real_renderer, "set_visible", fake.set_visible)
    monkeypatch.setattr(real_renderer, "set_rim_eligible", fake.set_rim_eligible)
    monkeypatch.setattr(real_renderer, "set_rim_strength", fake.set_rim_strength)
    monkeypatch.setattr(real_renderer, "set_emissive_scale", fake.set_emissive_scale)
    monkeypatch.setattr(host_io, "instance_model", lambda iid: fake.model)
    monkeypatch.setattr(host_io, "set_instance_node_hidden", lambda *a, **k: True)
    from tests.helpers import chunk_spawn
    chunk_spawn.intercept(monkeypatch, lambda *a, **k: None)
    # The chunk's first pose is pushed in the VIEWED set's coordinates, so the
    # fake ship must sit in the viewed set; same set -> the raw numbers.
    from engine.appc.sets import SetClass_Create
    from engine.systems import frames
    fake.set = SetClass_Create()
    monkeypatch.setattr(frames, "viewing_set", lambda: fake.set)
    return fake


def test_the_chunk_gets_the_parents_world_pose_not_identity(fr):
    """REGRESSION: was IDENTITY (origin, scale 1) -- 100x too big at (0,0,0)."""
    ship = _Ship(fr.set)
    part_detach_render._spawn_chunk(ship, ship_iid=1, part_name="left wing01")

    chunk_iid = 900
    assert chunk_iid in fr.world, "the chunk must get an explicit world transform"
    mat = fr.world[chunk_iid]
    assert (mat[3], mat[7], mat[11]) == pytest.approx((10.0, 20.0, 30.0)), (
        "translation must match the parent ship's world location")
    assert mat[0] == pytest.approx(0.01), (
        "scale must be BC_MODEL_SCALE, not the create_instance default of 1.0")


def test_the_chunk_is_rim_eligible(fr):
    """REGRESSION: was False -- the chunk had no Fresnel rim, a visibly
    different material from the hull it just left."""
    ship = _Ship(fr.set)
    part_detach_render._spawn_chunk(ship, ship_iid=1, part_name="left wing01")

    chunk_iid = 900
    assert fr.rim_eligible.get(chunk_iid) is True


def test_the_chunk_is_visible_and_dark(fr):
    """Ruling 12: a rig-part chunk is dead like a structure chunk (whose
    native split sets emissive_scale 0): no window glow from the moment it
    leaves. Nothing sets it again -- the host lights ship instances only."""
    ship = _Ship(fr.set)
    part_detach_render._spawn_chunk(ship, ship_iid=1, part_name="left wing01")

    chunk_iid = 900
    assert fr.visible.get(chunk_iid) is True
    assert fr.emissive.get(chunk_iid) == 0.0


def test_a_chunk_spawned_hidden_is_marked_frame_hidden(fr, monkeypatch):
    """A chunk whose first frame is out of the viewed frame starts hidden; it
    must carry debris_chunk's _frame_hidden flag, or debris_chunk.tick -- which
    only calls set_visible(True) when that flag is set -- never re-shows it
    once its frame is viewed (final review M2)."""
    from engine.appc import debris_chunk

    made = []

    def spawn(iid, origin_ship, cells, *_rest, **_k):
        # A real native chunk (the fixture stubs spawn out).
        made.append(debris_chunk.DebrisChunk(
            iid, origin_ship, cells, 1.0, 0.5, 1.0, None, TGPoint3(),
            TGMatrix3(), TGPoint3(), None, 0x7C0FFF00))
        return made[-1]

    from tests.helpers import chunk_spawn
    chunk_spawn.intercept(monkeypatch, spawn)
    monkeypatch.setattr(part_detach_render, "_copy_render_state",
                        lambda ship, iid: False)
    try:
        part_detach_render._spawn_chunk(_Ship(fr.set), ship_iid=1,
                                        part_name="left wing01")
        assert len(made) == 1
        # The flag is the native record's (C runtime phase 2 Task 12).
        assert _h.chunk_row(made[0])[4] is True
    finally:
        _h.chunks_clear()
