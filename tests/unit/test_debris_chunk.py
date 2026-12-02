"""A detached hull chunk is a persistent, tumbling, colliding body.

Native since Stage 11+12 Task C2: the chunk is a record in the collision
store (native/src/host/debris_chunks.h), ticked by ``_h.chunks_tick(dt)``,
which pushes each chunk's transform to its REAL render instance itself.
What it pushes is read back through the tick's render observer
(``_h.chunks_set_render_observer``) and ``instance_translation``."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
from engine.appc import collision_state
import pytest

import _dauntless_host as _h
from engine.appc.math import TGPoint3, TGMatrix3
from tests.helpers.one_set import share_one_set
from tests.helpers.viewed_set import viewed_set, release_viewed_set
from tests.helpers import event_posts


class _FakeRenderer:
    """What the native chunk tick pushed (its render observer): the last
    matrix per instance, every destroyed instance, in order."""

    def __init__(self):
        self.transforms = {}
        self.destroyed = []
        self.visible = {}

    def __call__(self, name, iid, value):
        if name == "set_world_transform":
            self.transforms[iid] = list(value)
        elif name == "set_visible":
            self.visible[iid] = value
        else:
            self.destroyed.append(iid)


def _tick(dt, seen=None):
    """One frame's chunk tick, as host_loop runs it: the viewed set pushed,
    then the native tick (observed by `seen`)."""
    from engine.systems import frames
    _h.chunks_set_render_observer(seen)
    try:
        _h.frame_view_set(frames.viewing_set())
        _h.chunks_tick(dt)
    finally:
        _h.chunks_set_render_observer(None)


def _parent(rot=None, pset=None):
    """A real parent (debris_chunk.spawn is C and refuses a double: T20
    slice 20-R1, OD-R9): at (10, 0, 0) moving +x at 1 GU/s, mass 120,
    radius 3, in the viewed set (a chunk's transform is pushed only in the
    viewed frame)."""
    from tests.helpers.chunk_parent import chunk_parent
    return chunk_parent(rot=rot, pset=pset)


@pytest.fixture(autouse=True)
def _clean():
    _h.chunks_clear(True)
    yield
    _h.chunks_clear(True)
    release_viewed_set()


def _spawn(dc, cells=200, centroid=(2.0, 0.0, 0.0), radius=0.5):
    return dc.spawn(_h.create_instance(0), _parent(), cells, centroid, radius,
                    parent_mass=120.0, parent_occupied_cells=1000)


def test_spawn_places_the_chunk_on_the_parent_and_pushes_it_away():
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    # I1: the chunk's location is the PIECE's centre -- parent location plus
    # the body-frame centroid rotated into world (identity here), not the
    # parent's origin. Rotation then happens about the piece, not about a
    # point 2 GU away from it.
    assert c.GetWorldLocation().x == pytest.approx(12.0)
    assert c.GetWorldLocation().y == 0.0 and c.GetWorldLocation().z == 0.0
    assert c.GetMass() == pytest.approx(120.0 * 200 / 1000)
    assert c.GetRadius() == 0.5
    assert c.GetScale() == 1.0
    v = c.GetVelocity()
    # parent velocity (1,0,0) + separation along centre->centroid (+x)
    assert v.x == pytest.approx(1.0 + dc.kChunkSeparationSpeed)
    assert v.y == 0.0 and v.z == 0.0
    w = TGPoint3(*_h.chunk_row(c)[3])
    assert math.sqrt(w.x * w.x + w.y * w.y + w.z * w.z) == pytest.approx(dc.kChunkTumbleRate)
    assert c.IsImmobile() is False
    assert c.GetHull() is None


def test_tick_integrates_position_and_pushes_a_transform():
    from engine.appc import debris_chunk as dc
    r = _FakeRenderer()
    c = _spawn(dc)
    x0 = c.GetWorldLocation().x
    _tick(0.5, r)
    assert c.GetWorldLocation().x == pytest.approx(x0 + 0.5 * (1.0 + dc.kChunkSeparationSpeed))
    assert c.iid in r.transforms


def test_the_chunk_record_is_the_pose_row_the_native_collision_step_reads():
    """The chunk IS its pose row (Stage 11+12 Task C2): after a tick moved
    it, the row the native collision step (native App layer, Stage 1)
    reads holds what the chunk's getters answer."""
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    _tick(0.5)
    row = _h.combat_test_coll_chunk(_h.chunk_key(c))
    assert row is not None
    loc, rot, vel = row[0], row[1], row[2]
    assert loc == (c.GetWorldLocation().x, c.GetWorldLocation().y, c.GetWorldLocation().z)
    assert rot == tuple(c.GetWorldRotation().as_tuple())
    assert vel == (c.GetVelocity().x, c.GetVelocity().y, c.GetVelocity().z)


#: The Python record fields the native record replaced (Stage 11+12 Task C2):
#: a write of one would land in the chunk's __dict__ and change nothing.
_DELETED_RECORD_NAMES = ("_loc", "_vel", "_rot", "_current_angular_velocity",
                         "_containing_set", "_frame_hidden", "mass")


@pytest.mark.parametrize("name", _DELETED_RECORD_NAMES)
def test_a_write_of_a_deleted_record_field_is_refused(name):
    """Checkpoint A sweep A3 (m12): a stale `chunk._loc = ...` raises
    instead of landing silently in __dict__ while the record (the pose the
    collision step reads) keeps its value."""
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    before = _h.chunk_row(c)
    with pytest.raises(AttributeError, match=name):
        setattr(c, name, TGPoint3(1.0, 2.0, 3.0))
    assert name not in c.__dict__
    assert _h.chunk_row(c) == before


def test_the_python_object_slots_still_write():
    """The refusal names only the deleted record fields: the Python-object
    slots in __dict__ (`iid`, and any other name) still write."""
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    c.iid = 77
    c.note = "kept"
    assert c.iid == 77 and c.__dict__["note"] == "kept"


def test_a_move_of_a_released_chunk_makes_no_orphan_row():
    """A chunk released (evicted, cleared: its row forgotten) that is moved
    afterwards (an ASK's SetTranslateXYZ) moves its own last record; it
    never gets an orphan row back in the store."""
    from engine.appc import debris_chunk as dc
    gone = _spawn(dc)
    gone_key = _h.chunk_key(gone)
    live = [_spawn(dc) for _ in range(dc.kMaxLiveChunks)]
    _tick(0.0)                                 # the cap evicts `gone`
    assert _h.chunk_key(gone) is None        # released: the key goes too
    gone.SetTranslateXYZ(1.0, 2.0, 3.0)
    p = gone.GetWorldLocation()
    assert (p.x, p.y, p.z) == (1.0, 2.0, 3.0)
    assert _h.combat_test_coll_chunk(_h.chunk_key(live[0])) is not None
    assert _h.combat_test_coll_chunk(gone_key) is None


def test_tick_rotates_by_angular_velocity():
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    _h.chunk_set(c, "ang", (0.0, 0.0, math.pi / 2))   # yaw 90deg/s
    before = c.GetWorldRotation().GetCol(1)
    _tick(1.0)
    after = c.GetWorldRotation().GetCol(1)
    # forward has rotated ~90 degrees about the body Z axis
    dot = before.x * after.x + before.y * after.y + before.z * after.z
    assert abs(dot) < 1e-3


def test_cap_evicts_the_oldest_and_destroys_its_instance():
    from engine.appc import debris_chunk as dc
    r = _FakeRenderer()
    first = _spawn(dc)
    for i in range(dc.kMaxLiveChunks):
        _spawn(dc)
    _tick(0.0, r)     # eviction is applied on tick, which destroys natively
    assert first not in dc.live()
    assert first.iid in r.destroyed
    assert _h.instance_translation(first.iid, drawn=True) is None
    assert len(dc.live()) == dc.kMaxLiveChunks


def test_clear_destroys_every_instance():
    from engine.appc import debris_chunk as dc
    r = _FakeRenderer()
    a = _spawn(dc); b = _spawn(dc)
    _h.chunks_set_render_observer(r)
    try:
        _h.chunks_clear(True)
    finally:
        _h.chunks_set_render_observer(None)
    assert dc.live() == []
    assert r.destroyed == [a.iid, b.iid]
    assert _h.instance_translation(a.iid, drawn=True) is None


def test_chunks_are_collidable_and_take_impulses():
    # Correction 2: the ship must be a REAL ShipClass built the way
    # tests/unit/test_collisions.py's _ship() helper does it -- the _Parent
    # fake is not a ShipClass and would be classified immovable. And the
    # ship sits at x=0.7, not 0.8: with both radii 0.5 and
    # COLLISION_RADIUS_SCALE 0.8 the effective boundary is 0.8, and
    # dist2 >= sum_r*sum_r at exactly 0.8 is NOT an overlap.
    # (The production stage since T20 slice 20-J: the ship in the chunk's
    # set -- its parent's, the viewed set -- one tick_collisions frame. The
    # chunks are the roster's tail, so the ship is the pair's A side.)
    from engine.appc.ships import ShipClass
    from engine.appc import debris_chunk as dc
    from tests.helpers import collision_stage as stage
    from tests.helpers.viewed_set import place_in_viewed_set
    c = _spawn(dc, centroid=(0.0, 0.0, 0.0))
    c.SetTranslateXYZ(0.0, 0.0, 0.0)
    _h.chunk_set(c, "vel", (+2.0, 0.0, 0.0))
    ship = ShipClass()
    ship.SetTranslateXYZ(0.7, 0.0, 0.0)
    ship.SetRadius(0.5)
    ship.SetMass(120.0)
    ship.SetVelocity(TGPoint3(-2.0, 0.0, 0.0))
    place_in_viewed_set(ship)
    hits = stage.frame()
    assert [(h[0], h[1]) for h in hits] == [(ship, c)]
    assert collision_state.overlay(c) is not None   # impulse landed


def test_iter_collidables_yields_live_chunks():
    from engine.appc import debris_chunk as dc
    from tests.helpers.collision_diff import iter_collidables
    c = _spawn(dc)
    assert c in list(iter_collidables())


def test_tick_collisions_runs_end_to_end_with_a_live_chunk():
    # C1: DebrisChunk has no transform-store slot (`_xform`), and
    # iter_collidables() yields live chunks, so resolve_collisions' bulk
    # get_positions([o._xform ...]) raised AttributeError on the first
    # spawned chunk -- inside tick_collisions, which host_loop.run() does not
    # guard, so the frame loop exited. This drives the real per-frame entry
    # point with a REAL ShipClass registered in a live set plus one chunk.
    import App
    from engine.appc.ships import ShipClass
    from engine.appc import debris_chunk as dc, collisions
    App.g_kSetManager._sets.clear()
    try:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, "test")
        ship = ShipClass()
        ship.SetTranslateXYZ(50.0, 0.0, 0.0)
        ship.SetRadius(1.0)
        ship.SetMass(120.0)
        ship.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
        pSet.AddObjectToSet(ship, "Ship")
        chunk = _spawn(dc)
        from tests.helpers import collision_diff
        assert chunk in list(collision_diff.iter_collidables())
        hits = collisions.tick_collisions(1.0 / 60.0, {})
        assert hits == []                     # far apart: ran, nothing hit
    finally:
        App.g_kSetManager._sets.clear()


def test_spawn_rotates_the_centroid_into_world():
    from engine.appc import debris_chunk as dc
    rot = TGMatrix3()
    rot.MakeRotation(math.pi / 2, TGPoint3(0.0, 0.0, 1.0))   # yaw 90deg
    parent = _parent(rot=rot)
    c = dc.spawn(7, parent, 200, (2.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    loc = c.GetWorldLocation()
    # body +x under a 90deg yaw lands on world +/-y, never on +x
    assert loc.x == pytest.approx(10.0, abs=1e-6)
    assert abs(loc.y) == pytest.approx(2.0, abs=1e-6)


def test_pure_yaw_tumbles_in_place_and_swings_the_mesh_origin():
    # I1: with zero velocity and a pure yaw, the piece's centre (_loc) must
    # NOT move -- the old code rotated about the model origin, so a nacelle
    # 2 GU out orbited at ~0.8 GU/s. The pushed matrix's translation is the
    # MESH origin (_loc - R.centroid), which does swing round the fixed
    # centroid as R turns.
    from engine.appc import debris_chunk as dc
    r = _FakeRenderer()
    c = _spawn(dc)
    _h.chunk_set(c, "vel", (0.0, 0.0, 0.0))
    _h.chunk_set(c, "ang", (0.0, 0.0, math.pi / 2))
    _tick(0.0, r)
    m0 = list(r.transforms[c.iid])
    loc0 = c.GetWorldLocation()
    # mesh origin sits at _loc - centroid (identity R): 12 - 2 = 10
    assert (m0[3], m0[7], m0[11]) == pytest.approx((10.0, 0.0, 0.0))
    assert _h.instance_translation(c.iid, drawn=True) == (m0[3], m0[7], m0[11])
    _tick(1.0, r)
    loc1 = c.GetWorldLocation()
    assert (loc1.x, loc1.y, loc1.z) == pytest.approx((loc0.x, loc0.y, loc0.z))
    m1 = list(r.transforms[c.iid])
    assert (m1[3], m1[7], m1[11]) != pytest.approx((m0[3], m0[7], m0[11]))
    # ...and by exactly the centroid's length: the origin stays 2 GU from
    # the fixed centroid.
    d = math.sqrt((m1[3] - loc1.x) ** 2 + (m1[7] - loc1.y) ** 2 + (m1[11] - loc1.z) ** 2)
    assert d == pytest.approx(2.0)


def _real_parent():
    from engine.appc.ships import ShipClass
    p = ShipClass()
    p.SetTranslateXYZ(0.0, 0.0, 0.0)
    p.SetRadius(3.0)
    p.SetMass(120.0)
    p.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    share_one_set(p)        # its chunks inherit it; collisions are same-set only
    return p


def _registered_parent():
    """_real_parent in a set the set manager holds: the production stage's
    roster reads registered sets only (T20 slice 20-J)."""
    from engine.appc.ships import ShipClass
    from tests.helpers import collision_stage as stage
    p = ShipClass()
    p.SetTranslateXYZ(0.0, 0.0, 0.0)
    p.SetRadius(3.0)
    p.SetMass(120.0)
    p.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    stage.register(p)
    return p


def test_fresh_chunk_never_grinds_its_parent(monkeypatch):
    # I2: a chunk spawns INSIDE the parent's sphere and recedes at 0.15 GU/s,
    # so without a mask the grind channel abrades the parent for ~20 s.
    # (The production stage since T20 slice 20-J; its damage entries
    # observed at native_collisions._damage_observer.)
    from engine.appc import debris_chunk as dc, native_collisions
    from tests.helpers import collision_stage as stage
    hits = []
    monkeypatch.setattr(native_collisions, "_damage_observer",
                        lambda args, kw: hits.append(args))
    parent = _registered_parent()
    c = dc.spawn(5, parent, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    assert parent.GetObjID() in collision_state.disabled_ids(c)
    try:
        for _ in range(120):
            stage.frame(1.0 / 60.0)
    finally:
        stage.forget_sets()
    assert hits == []


def test_mask_clears_once_the_chunk_is_clear_of_the_parent():
    from engine.appc import debris_chunk as dc, collisions
    parent = _real_parent()
    c = dc.spawn(_h.create_instance(0), parent, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    _tick(1.0 / 60.0)
    assert parent.GetObjID() in collision_state.disabled_ids(c)   # still inside
    clear_dist = (c.GetRadius() + parent.GetRadius()) * collisions.COLLISION_RADIUS_SCALE
    c.SetTranslateXYZ(clear_dist + 0.01, 0.0, 0.0)
    _tick(0.0)
    assert collision_state.disabled_ids(c) == frozenset()


def test_mask_clears_when_the_parent_is_gone():
    # The parent is held by weakref (a chunk outlives its parent by design).
    # A real ship in no set (debris_chunk.spawn refuses a double: T20 slice
    # 20-R1, OD-R9), its id released from the ObjID registry
    # (engine/core/ids.py pins every registered object) so it can be
    # collected inside a test.
    import gc
    from engine.appc import debris_chunk as dc, collisions
    from engine.core import ids
    parent = _parent(pset=False)
    c = dc.spawn(_h.create_instance(0), parent, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    assert c.__dict__["_origin_ref"]() is parent            # weakref, dereferenced
    assert parent.GetObjID() in collision_state.disabled_ids(c)
    ids.unregister(parent.GetObjID())
    del parent
    gc.collect()
    assert c.__dict__["_origin_ref"]() is None
    _tick(0.0)
    assert collision_state.disabled_ids(c) == frozenset()


def _impacting_ship_and_chunk(dc):
    from engine.appc.ships import ShipClass
    c = _spawn(dc, centroid=(0.0, 0.0, 0.0))
    c.SetTranslateXYZ(0.0, 0.0, 0.0)
    _h.chunk_set(c, "vel", (+2.0, 0.0, 0.0))
    ship = ShipClass()
    ship.SetTranslateXYZ(0.7, 0.0, 0.0)
    ship.SetRadius(0.5)
    ship.SetMass(120.0)
    ship.SetVelocity(TGPoint3(-2.0, 0.0, 0.0))
    return ship, c


def test_a_chunk_impact_posts_no_collision_event(monkeypatch):
    # I3: MissionLib.FriendlyFireCollisionHandler does ObjectClass_Cast on
    # both parties and calls .GetName() on the result OUTSIDE its try; a
    # DebrisChunk casts to None, so an ET_OBJECT_COLLISION with a chunk party
    # is a traceback in every friendly-fire mission. The impact still lands
    # (impulse + damage) -- only the event is withheld.
    # (The production stage since T20 slice 20-J. The chunks are the
    # roster's tail, so a ship-chunk pair always has the chunk as B: the
    # deleted Python loop's chunk-as-A order is unreachable in play.)
    from engine.appc import debris_chunk as dc, collisions
    from tests.helpers import collision_stage as stage
    from tests.helpers.viewed_set import place_in_viewed_set
    posted = []
    monkeypatch.setattr(collisions, "_emit_object_collision",
                        lambda *a, **k: posted.append(a))
    cloaked = []
    monkeypatch.setattr(collisions, "_emit_cloaked_collision",
                        lambda *a, **k: cloaked.append(a))
    ship, c = _impacting_ship_and_chunk(dc)
    place_in_viewed_set(ship)
    hits = stage.frame()
    assert [(h[0], h[1]) for h in hits] == [(ship, c)]
    assert posted == [] and cloaked == []


def test_a_ship_ship_impact_still_posts_the_collision_event(monkeypatch):
    from engine.appc.ships import ShipClass
    from engine.appc import collisions
    from tests.helpers import collision_stage as stage
    posted = []
    monkeypatch.setattr(collisions, "_emit_object_collision",
                        lambda *a, **k: posted.append(a))
    a = ShipClass(); a.SetTranslateXYZ(0.0, 0.0, 0.0); a.SetRadius(0.5)
    a.SetMass(120.0); a.SetVelocity(TGPoint3(+2.0, 0.0, 0.0))
    b = ShipClass(); b.SetTranslateXYZ(0.7, 0.0, 0.0); b.SetRadius(0.5)
    b.SetMass(120.0); b.SetVelocity(TGPoint3(-2.0, 0.0, 0.0))
    try:
        assert stage.collide(a, b)
    finally:
        stage.forget_sets()
    assert len(posted) == 1


def test_mission_swap_destroys_every_chunk_instance():
    # host_loop._drain_pending_swap clears chunks with the controller's
    # renderer in hand (reset_mission_state(self.renderer)), so every live
    # chunk's render instance is destroyed -- natively, by chunks_clear
    # (Stage 11+12 Task C2), observable through its render observer.
    from engine.host_loop import HostController, MissionSession
    from engine.appc import debris_chunk as dc

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _SwapRenderer:     # what the swap's other resets may call
        def set_world_transform(self, iid, mat):
            pass

        def destroy_instance(self, iid):
            pass

    seen = _FakeRenderer()
    a = _spawn(dc); b = _spawn(dc)
    h = HostController()
    h.renderer = _SwapRenderer()
    h.loader = _StubLoader()
    h.session = MissionSession(mission_name="prev")
    h.swap_mission("Next.Mission")
    _h.chunks_set_render_observer(seen)
    try:
        h._drain_pending_swap()
    finally:
        _h.chunks_set_render_observer(None)
    assert dc.live() == []
    assert seen.destroyed == [a.iid, b.iid]


def test_a_live_mirror_chunk_collision_presents_the_chunk_side_hit(
        monkeypatch):
    """A DebrisChunk is row-less BY DESIGN (a collision body, not an
    ObjectClass), so the native collision step's damage entry on the chunk
    side reports it natively (C runtime phase 2 Task 12; before, the kept
    Python body did, counted `by_design`) -- its HIT_PRESENT (impact
    feedback) and ET_WEAPON_HIT are delivered -- never a no_row refusal.
    combat.apply_hit is NOT stubbed: the hit goes through the live mirror
    and native_collisions."""
    import App
    from engine.appc import debris_chunk as dc, collisions
    from engine.appc import effect_queue as eq, native_combat as nc
    from engine.appc import native_collisions
    from engine.appc.ships import ShipClass
    assert nc._h.combat_live(), "the mirror is live in every test (conftest)"
    App.g_kSetManager._sets.clear()
    try:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, "test")
        parent = ShipClass()
        parent.SetTranslateXYZ(40.0, 0.0, 0.0)
        parent.SetRadius(3.0)
        parent.SetMass(120.0)
        parent.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
        pSet.AddObjectToSet(parent, "Parent")
        ship = ShipClass()
        ship.SetTranslateXYZ(0.7, 0.0, 0.0)
        ship.SetRadius(0.5)
        ship.SetMass(120.0)
        ship.SetVelocity(TGPoint3(-2.0, 0.0, 0.0))
        pSet.AddObjectToSet(ship, "Ship")
        c = dc.spawn(_h.create_instance(0), parent, 200, (0.0, 0.0, 0.0),
                     0.5, parent_mass=120.0, parent_occupied_cells=1000)
        assert c.GetContainingSet() is pSet
        assert handle_of(c) is None       # row-less by design
        c.SetTranslateXYZ(0.0, 0.0, 0.0)
        _h.chunk_set(c, "vel", (+2.0, 0.0, 0.0))
        refused0 = nc.damage_refusals()["no_row"]
        keyless0 = collision_state.refusals()["keyless"]
        eq.reset()
        native_collisions.reset_counts()
        hit_on = {"HIT_PRESENT": [], "WEAPON_HIT": []}
        hits0 = nc.damage_counts()["hits"]
        # HIT_PRESENT and WEAPON_HIT are delivered by native bodies (Stage
        # 9+10 Task D5; C runtime phase 2 Task 12): each HIT_PRESENT's ship
        # from the presentation observer's "hit_present" (the body's
        # inputs), each ET_WEAPON_HIT's target from the event manager.
        _h.presentation_set_observer(
            lambda kind, *a: hit_on["HIT_PRESENT"].append(a[0]["ship"])
            if kind == "hit_present" else None)
        event_posts.intercept(
            monkeypatch,
            lambda evt: hit_on["WEAPON_HIT"].append(evt.GetTarget())
            if evt.GetEventType() == App.ET_WEAPON_HIT else None)
        try:
            collisions.tick_collisions(1.0 / 60.0, {})
            eq.boundary()
        finally:
            _h.presentation_set_observer(None)
        assert native_collisions.counts()["impacts"] == 1, \
            native_collisions.counts()
        assert native_collisions.counts()["python_frames"] == 0
        assert not any(native_collisions.refusals().values()), \
            native_collisions.refusals()
        assert collision_state.refusals()["keyless"] == keyless0
        assert c in hit_on["HIT_PRESENT"], hit_on
        assert c in hit_on["WEAPON_HIT"], hit_on
        assert ship in hit_on["HIT_PRESENT"], hit_on
        assert nc.damage_refusals()["no_row"] == refused0
        assert not any(nc.damage_python_calls().values())
        assert nc.damage_counts()["hits"] == hits0 + 2      # both sides
    finally:
        App.g_kSetManager._sets.clear()


@pytest.mark.parametrize("how", ["never_added", "deleted"])
def test_a_chunk_in_a_set_outside_the_manager_is_placed_as_frames_py_places_it(how):
    """The deleted Python tick placed a chunk through frames.in_view, which
    answers for ANY set (frame_of reads the set's mapped flag and name): a
    set never AddSet-ed, or DeleteSet-ed while its chunk lives (the chunk
    holds the set, so its row lives on outside the manager). The native
    tick gives that answer (Stage 11+12 Task C2 fix round; the K3/K4 rule,
    not the feeds' refusal): the transform is pushed shifted into the
    viewed set's coordinates, nothing is hidden, nothing skipped."""
    import App
    from engine.appc import debris_chunk as dc
    from engine.appc.ships import ShipClass_Create
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    from tests.unit.test_frames_outside_manager import _never_added
    App.g_kSetManager._sets.clear()
    try:
        load_region("Ona", "Ona1")
        App.g_kSetManager.MakeRenderedSet("Ona1")
        outside = (_never_added() if how == "never_added"
                   else load_region("Ona", "Ona2"))
        parent = ShipClass_Create("Parent")
        outside.AddObjectToSet(parent, "Parent")
        parent.SetTranslateXYZ(3.0, -2.0, 7.0)
        c = dc.spawn(_h.create_instance(0), parent, 200, (0.0, 0.0, 0.0),
                     0.5, parent_mass=120.0, parent_occupied_cells=1000)
        _h.combat_coll_set_disabled(*collision_state.key_of(c), [])   # no parent read
        if how == "deleted":
            App.g_kSetManager.DeleteSet("Ona2")
            assert App.g_kSetManager.GetSet("Ona2") is None
        assert c.GetContainingSet() is outside
        loc = c.GetWorldLocation()
        want = frames.in_view(frames.viewing_set(), outside,
                              loc.x, loc.y, loc.z)
        assert want is not None and want != (loc.x, loc.y, loc.z)  # premise
        seen = _FakeRenderer()
        _tick(0.0, seen)
        m = seen.transforms[c.iid]
        assert (m[3], m[7], m[11]) == want
        assert c.iid not in seen.visible
        assert _h.chunk_row(c)[4] is False
        assert _h.chunks_counts()["frames"] == 0
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager._sets.clear()


def test_the_frames_chunk_tick_runs_without_a_window_host():
    """host_loop's dc.tick block calls the native module (`_native_host`),
    never `_h`: in _run_frame_sim `_h` is the window host (ctx.h), None on a
    headless frame (tests/helpers/host_frame_fight.py), where the deleted
    Python tick needed no host at all. Checkpoint 2 caught
    `_h.frame_view_set` raising AttributeError on None there. A source pin:
    running the frame needs a loaded mission (launch tier)."""
    import inspect
    import re
    from engine import host_loop
    src = inspect.getsource(host_loop._run_frame_sim)
    start = src.index('frame_profiler.scope("dc.tick")')
    end = src.index('frame_profiler.scope("dc.breakup_drain")', start)
    block = src[start:end]
    assert "_native_host.chunks_tick(_player_dt)" in block
    assert "_native_host.frame_view_set(" in block
    assert not re.search(r"(?<![\w.])_h\.", block), block


# ── C runtime phase 2 Task 12 slice 1: the chunk is a native object ─────────

def test_the_chunk_is_a_native_object_that_owns_its_record():
    """The DebrisChunk is a shadow of a native object (Task 12): its record
    key and its released copy are members of the native struct, never
    instance attributes, and the class carries no Python accessor layer
    over the record (spec §3 anti-goal)."""
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    assert isinstance(c, _h.DebrisChunkBase)
    for name in ("_ckey", "_crow", "component_cells"):
        assert name not in c.__dict__, name
    key = _h.chunk_key(c)
    assert isinstance(key, int) and _h.combat_test_coll_chunk(key) is not None
    for name in ("mass", "radius", "scale", "_loc", "_rot", "_vel",
                 "_current_angular_velocity", "_containing_set",
                 "_frame_hidden", "origin_ship"):
        assert not hasattr(dc.DebrisChunk, name), name
    _h.chunks_clear()
    assert _h.chunk_key(c) is None             # released: no live key
    assert "_crow" not in c.__dict__           # the copy is the struct's
    assert c.GetRadius() == 0.5                # ... and still answers
    assert _h.chunk_key(object()) is None


def test_a_chunk_has_no_bc_method_table():
    """A native DebrisChunk is not a BC class: it has no method-table
    entries (T6-4); its methods are the native type's own."""
    from engine.appc import debris_chunk as dc
    assert _h.method_table("DebrisChunk") == ()
    assert "debris" not in _h.method_table_families()
    for name in ("GetWorldLocation", "GetTranslate", "SetTranslateXYZ",
                 "GetWorldRotation", "GetVelocity", "GetRadius", "GetMass",
                 "GetScale", "GetObjID", "GetContainingSet", "IsImmobile",
                 "GetHull"):
        assert name in vars(_h.DebrisChunkBase), name
        assert name not in vars(dc.DebrisChunk), name


def test_a_spinning_chunk_body_carries_its_record_tumble():
    """collisions._resolve_body reads a chunk's tumble from its native
    record (Task 12: no `_current_angular_velocity` attribute), rotated into
    world space."""
    from engine.appc import collisions, debris_chunk as dc
    c = _spawn(dc)
    _h.chunk_set(c, "ang", (0.0, 0.0, 1.5))
    w = collisions._resolve_body(c).angular
    assert (w.x, w.y, w.z) == (0.0, 0.0, 1.5)   # identity rotation


def test_a_chunk_added_to_a_set_takes_it_through_its_record():
    """The set doors write a chunk's containing set into its native record
    (objects::set_containing_set's chunk branch), and removing it clears it."""
    from engine.appc import debris_chunk as dc
    from engine.appc.sets import SetClass_Create
    c = _spawn(dc)
    s = SetClass_Create()
    s.AddObjectToSet(c, "chunk")
    assert c.GetContainingSet() is s
    assert _h.chunk_row(c)[9] == handle_of(s)
    s.RemoveObjectFromSet("chunk")
    assert c.GetContainingSet() is None


# ── A chunk's row is not held across Python (checkpoint A sweep A9c) ────────
# A live chunk's record is a node of the collision store's map: it stays
# put until the chunk is RELEASED, which frees it (the chunk keeps a
# released copy). Python that runs inside a native write can release it.

def test_a_set_write_lands_in_the_record_the_chunk_has_after_the_old_sets_drop():
    """Storing the new set drops the old `_cset` value, whose dealloc runs
    Python that releases the chunk: the handle is written to the record the
    chunk has AFTER the store (its released copy), not to the freed row."""
    from engine.appc import debris_chunk as dc

    class _Dropper:
        armed = False

        def __del__(self):
            if _Dropper.armed:
                _Dropper.armed = False
                _h.chunks_clear(False)

    c = _spawn(dc)
    _h.chunk_set(c, "set", _Dropper())
    assert _h.chunk_row(c)[9] == -1 and _h.chunk_row(c)[12] is True
    new_set = viewed_set()
    assert handle_of(new_set) >= 0
    _Dropper.armed = True
    _h.chunk_set(c, "set", new_set)
    assert not _Dropper.armed
    row = _h.chunk_row(c)
    assert row[12] is False                 # released inside the write
    assert row[9] == handle_of(new_set)


@pytest.mark.parametrize("what, at", [("loc", 0), ("vel", 2), ("ang", 3)])
def test_a_vector_write_converts_before_it_takes_the_record(what, at):
    """chunk_set's (x, y, z) conversion runs Python (a component's
    `__float__`) that releases the chunk: the vector is written to the
    record the chunk has after the conversion."""
    from engine.appc import debris_chunk as dc

    class _Releases:
        def __float__(self):
            _h.chunks_clear(False)
            return 9.0

    c = _spawn(dc)
    assert _h.chunk_row(c)[12] is True
    _h.chunk_set(c, what, (7.0, 8.0, _Releases()))
    row = _h.chunk_row(c)
    assert row[12] is False
    assert row[at] == (7.0, 8.0, 9.0)


def test_a_release_inside_the_render_observer_still_draws_the_chunks_instance():
    """The observer (TEST ONLY) runs before the renderer call it reports.
    One that releases the chunk and spawns another (whose record may take
    the freed one's memory) changes nothing about the call that follows:
    the instance was read before the observer ran."""
    from engine.appc import debris_chunk as dc
    c = _spawn(dc)
    iid = c.iid
    before = _h.instance_translation(iid, drawn=True)
    state = {"armed": True, "others": []}

    def seen(name, got, value):
        if name == "set_world_transform" and state["armed"]:
            state["armed"] = False
            state["pushed"] = (value[3], value[7], value[11])
            _h.chunks_clear(False)
            for _ in range(8):
                state["others"].append(_spawn(dc))

    _tick(0.5, seen)
    assert not state["armed"] and dc.live() == state["others"]
    after = _h.instance_translation(iid, drawn=True)
    assert after != before
    assert tuple(after) == pytest.approx(state["pushed"])
    for o in state["others"]:
        assert tuple(_h.instance_translation(o.iid, drawn=True)) != \
            pytest.approx(state["pushed"])
