"""The particle controllers' native records, registry and render feed
(native App layer Stage 9+10, Task D3; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2 D3):
native/src/host/particle_core.h, particle_records.{h,cc}.

The behaviour (the registry, every descriptor, tick by tick) is the R10
vectors' (tests/unit/test_presentation_feed_vectors.py) and the stock golden
(tests/unit/test_stock_particle_output_unchanged.py). Here: the SDK surface
is C (method descriptors on the Python classes, the controller's numbers in
a non-GC ParticleRecord), the registry hands back the controller OBJECTS in
order (part_severance / hull_breakup read them), the seed is ONE native P
draw at construction, and a frame -- the advance and the feed -- runs no
Python, attaching through the row's render instance and anchoring a wreck
site at the store (the Appc contract: no Python override is called)."""
from tests.helpers import sub_members as _sm
import gc
import sys

import pytest

import App
import _dauntless_host as _h
from engine.appc import native_combat, particles as P
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers import contract_vectors as cv
from tests.helpers import fake_instances
from tests.helpers.unresolved_frame import unresolve_frame
from tests.helpers.viewed_set import release_viewed_set, viewed_set


def _python_frames(fn):
    """The Python functions entered while fn() runs (sys.setprofile sees
    every Python frame; a C call is a 'c_call', not counted)."""
    entered = []
    own = getattr(fn, "__code__", None)

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code is not own:
            entered.append(frame.f_code.co_qualname)
    sys.setprofile(prof)
    try:
        fn()
    finally:
        sys.setprofile(None)
    return entered


@pytest.fixture(autouse=True)
def _clean():
    P.reset()
    native_combat.reset_vfx_feed_counts()
    yield
    P.reset()
    native_combat.reset_vfx_feed_counts()
    release_viewed_set()


@pytest.fixture
def iids():
    made = []

    def make():
        made.append(_h.create_instance(0))
        return made[-1]
    yield make
    for i in made:
        _h.destroy_instance(i)


def _controller(cls=None):
    c = (cls or P.AnimTSParticleController)()
    c.SetEmitLife(1.0)
    c.SetEffectLifeTime(5.0)
    c.AddColorKey(0.0, 1.0, 0.5, 0.25)
    c.AddAlphaKey(0.0, 1.0)
    c.AddSizeKey(0.0, 1.5)
    return c


def _ship(pSet, name, at=(0.0, 0.0, 0.0)):
    ship = App.ShipClass_Create()
    pSet.AddObjectToSet(ship, name)
    ship.SetTranslateXYZ(*at)
    return ship


# ── The surface ────────────────────────────────────────────────────────────

def test_the_registry_entry_points_are_c_bindings():
    builtin = type(len)
    for fn in (P.register, P.deregister, P.advance, P.reset, P.active,
               _h.particles_active_count, _h.particles_snapshot):
        assert type(fn) is builtin, fn


_SETTERS = ("AddColorKey", "AddAlphaKey", "AddSizeKey", "SetEmitVelocity",
            "SetAngleVariance", "SetEmitLife", "SetEmitLifeVariance",
            "SetEmitFrequency", "SetEffectLifeTime", "SetInheritsVelocity",
            "SetDrawOldToNew", "SetTextureCells", "SetEmitFromObject",
            "AttachEffect", "SetEmitPositionAndDirection", "SetEmitRadius",
            "SetTargetAlphaBlendModes",
            "stop_emitting", "is_emitting", "has_live_particles",
            "_effective_stop_age")


def test_the_sdk_setters_are_c_method_descriptors():
    own = vars(P.AnimTSParticleController)
    for name in _SETTERS:
        assert type(own[name]).__name__ == "method_descriptor", name
    for name in ("SetDamping", "SetTailLength"):
        assert type(vars(P.SparkParticleController)[name]).__name__ == \
            "method_descriptor", name
    # A plain controller has no SetDamping: the tolerant fallback no-ops it
    # (it stays Python, on the class).
    assert "SetDamping" not in own
    assert P.AnimTSParticleController().SetDamping(0.3) is None
    # SetUpRandomVelocity is BC's ExplosionPlumeController's (T20 slice
    # 20-L, decision L-4): the plume's C method, not the base's; the SDK's
    # ExplosionPlumeController_Create makes a plume.
    assert "SetUpRandomVelocity" not in own
    plume = vars(P.ExplosionPlumeController)["SetUpRandomVelocity"]
    assert type(plume).__name__ == "method_descriptor"
    c = P.ExplosionPlumeController_Create()
    assert type(c) is P.ExplosionPlumeController
    c.SetUpRandomVelocity(30.0, 2.0)
    assert (c._rv_cone, c._rv_speed) == (30.0, 2.0)


def test_the_record_is_native_and_not_tracked_by_the_collector():
    c = _controller()
    rec = c.__dict__["_prec"]
    assert type(rec).__name__ == "ParticleRecord"
    assert not gc.is_tracked(rec)
    assert rec.emit_life == 1.0 and rec.effect_life_time == 5.0
    assert rec.color_keys == [(0.0, 1.0, 0.5, 0.25)]


def test_the_seed_is_one_native_p_draw_in_construction_order(monkeypatch):
    log = []
    cv.install_p_log(monkeypatch, log)
    a = P.AnimTSParticleController_Create()
    s = P.SparkParticleController_Create(1.0, 0.5, 0.01)
    d = P.DebrisParticleController_Create()
    assert log == [cv.p_event("random", ())] * 3
    assert len({a._seed, s._seed, d._seed}) == 3
    assert all(0.0 <= x < 1.0 for x in (a._seed, s._seed, d._seed))


def test_a_spark_carries_its_constructor_arguments_and_duration():
    s = P.SparkParticleController_Create(2.0, 0.5, 0.01)
    assert (s._effect_life_time, s._duration, s._emit_frequency) == \
        (2.0, 0.5, 0.01)
    assert s._effective_stop_age() == 0.5
    s.SetDamping(0.3)
    s.SetTailLength(0.2)
    assert (s._damping, s._tail_length) == (0.3, 0.2)
    assert P.DebrisParticleController_Create()._roll_rate == 2.0


# ── The registry ───────────────────────────────────────────────────────────

def test_active_hands_back_the_controller_objects_in_order():
    a, b, c = _controller(), _controller(), _controller()
    for x in (a, b, a, c):
        P.register(x)
    got = P.active()
    assert len(got) == 3 and all(g is w for g, w in zip(got, (a, b, c)))
    P.deregister(b)
    P.deregister(b)                    # absent: nothing happens
    assert [x is y for x, y in zip(P.active(), (a, c))] == [True, True]
    assert _h.particles_active_count() == 2


def test_register_restarts_an_active_controller_once():
    c = _controller()
    P.register(c)
    P.advance(1.0)
    c.stop_emitting()
    assert not c.is_emitting() and c._effect_age == 1.0
    P.register(c)
    assert c.is_emitting() and c._effect_age == 0.0
    assert _h.particles_active_count() == 1


def test_advance_prunes_past_the_life_and_the_last_particles():
    c = _controller()
    c.SetEffectLifeTime(2.0)
    P.register(c)
    P.advance(2.5)                     # past the life, particles to 3.0
    assert _h.particles_active_count() == 1
    P.advance(0.5)
    assert _h.particles_active_count() == 0


def test_a_controller_without_a_record_is_refused():
    with pytest.raises(TypeError):
        P.register(object())


# ── The feed ───────────────────────────────────────────────────────────────

def _scene(iids):
    """A viewed set with: a ship rendered (attached), a ship not rendered
    (its wreck site), a point emitter at the set's effect root, an emitter
    attached to a ship's node. All four drawn."""
    pSet = viewed_set()
    shown = _ship(pSet, "Shown", (1.0, 2.0, 3.0))
    shown.SetVelocity(TGPoint3(4.0, 5.0, 6.0))
    wreck = _ship(pSet, "Wreck", (7.0, 8.0, 9.0))
    inst = fake_instances.make({shown: iids()})
    out = []
    for emit, attach in ((shown, shown.GetNode()), (wreck, None),
                         (TGPoint3(-1.0, -2.0, -3.0), pSet.GetEffectRoot()),
                         (None, wreck.GetNode())):
        c = _controller()
        if emit is not None:
            c.SetEmitFromObject(emit)
        c.SetEmitPositionAndDirection(TGPoint3(0.5, 0.25, 0.0),
                                      TGPoint3(0.0, 0.0, 1.0))
        if attach is not None:
            c.AttachEffect(attach)
        P.EffectAction_Create(c).Start()
        out.append(c)
    return pSet, shown, wreck, inst, out


def test_a_frame_of_the_particles_runs_no_python(iids):
    _scene(iids)
    ctx = _h.test_feed_ctx()    # built outside the probe

    def frame():
        for _ in range(3):
            P.advance(1.0 / 60.0)
            _h.particles_feed(ctx)

    assert _python_frames(frame) == []
    assert len(_h.particle_emitters_debug()) == 4     # not vacuous


def test_the_feed_attaches_through_the_row_and_anchors_wreck_sites(iids):
    pSet, shown, wreck, inst, cs = _scene(iids)
    d = _h.particles_feed_debug()
    assert len(d) == 4
    iid = inst[shown]
    assert (d[0]["instance_id"].index, d[0]["instance_id"].generation) == \
        (iid.index, iid.generation)
    assert d[0]["emit_vel_world"] == (4.0, 5.0, 6.0)
    assert d[0]["emit_pos"] == (0.5, 0.25, 0.0)       # body frame
    assert d[1]["instance_id"] is None
    assert d[1]["emit_pos"] == (7.0, 8.0, 9.0)        # the wreck site
    assert d[2]["emit_pos"] == (-1.0, -2.0, -3.0)     # the bare point
    assert d[3]["emit_pos"] == (0.5, 0.25, 0.0)       # node set, no anchor
    assert d[0]["emit_dir"] == (0.0, 0.0, 1.0)
    assert d[0]["size_keys"] == [(0.0, 1.5)]
    # Unrealised: the row's instance is gone, so the wreck site.
    inst.pop(shown)
    d = _h.particles_feed_debug()
    assert d[0]["instance_id"] is None and d[0]["emit_pos"] == (1.0, 2.0, 3.0)


def test_the_wreck_site_reads_the_store_not_a_python_get_world_location():
    called = []

    class _Patched(ShipClass):
        def GetWorldLocation(self):
            called.append(1)
            return TGPoint3(-9.0, -9.0, -9.0)

    pSet = viewed_set()
    ship = _Patched()
    pSet.AddObjectToSet(ship, "Patched")
    ship.SetTranslateXYZ(7.0, 8.0, 9.0)
    c = _controller()
    c.SetEmitFromObject(ship)
    P.register(c)
    ctx = _h.test_feed_ctx()
    assert _python_frames(lambda: _h.particles_feed(ctx)) == []
    assert called == []
    (d,) = _h.particles_feed_debug()
    assert d["emit_pos"] == (7.0, 8.0, 9.0)


def test_the_feed_pushes_the_renderer_list(iids):
    _scene(iids)
    assert native_combat.vfx_feed() is True
    pushed = _h.particle_emitters_debug()
    assert [p["emit_pos"] for p in pushed] == [
        (0.5, 0.25, 0.0), (7.0, 8.0, 9.0), (-1.0, -2.0, -3.0),
        (0.5, 0.25, 0.0)]
    assert pushed[0]["has_instance"] and not pushed[1]["has_instance"]
    assert pushed[0]["size_keys"] == [(0.0, 1.5)]


def test_an_emitter_in_an_unresolved_frame_is_dropped_and_counted(
        monkeypatch):
    """A set whose row frame is unresolved (frames.frame_of raised at its
    door; Stage 11+12 Task A3): its emitter is dropped and counted."""
    viewed = viewed_set()
    stray = App.SetClass_Create()
    App.g_kSetManager.AddSet(stray, "Stray")
    unresolve_frame(monkeypatch, stray)
    for pSet in (viewed, stray):
        c = _controller()
        c.SetEmitFromObject(TGPoint3(1.0, 0.0, 0.0))
        c.AttachEffect(pSet.GetEffectRoot())
        P.register(c)
    assert native_combat.vfx_feed() is True
    assert len(_h.particle_emitters_debug()) == 1
    skips = _h.combat_vfx_feed_counts()["skips"]
    assert {k: v for k, v in skips.items() if v} == {"particles_frames": 1}


def test_an_emitter_from_an_object_with_no_row_keeps_its_emit_position():
    """Our design (D3): an emit-from object the mirror cannot name (no Object
    row: a stub, a subsystem, a test fake) has no wreck-site anchor; the
    emitter sits at its emit position in its attach node's set."""
    pSet = viewed_set()
    c = _controller()
    fake = object()
    c.SetEmitFromObject(fake)
    c.SetEmitPositionAndDirection((2.0, 3.0, 4.0), None)
    c.AttachEffect(pSet.GetEffectRoot())
    P.register(c)
    (d,) = _h.particles_feed_debug()
    assert d["instance_id"] is None and d["emit_pos"] == (2.0, 3.0, 4.0)
    assert d["emit_dir"] == (0.0, -1.0, 0.0)
    assert c._emit_from is fake


def test_the_record_takes_no_reference_to_the_emit_from_or_the_set():
    """The objects stay in the controller's __dict__ (GC-visible): setting
    them takes exactly that one reference each."""
    pSet = App.SetClass_Create()
    ship = _ship(pSet, "Held")
    root = pSet.GetEffectRoot()       # made (it holds the set) before
    c = _controller()
    before = sys.getrefcount(ship), sys.getrefcount(pSet)
    c.SetEmitFromObject(ship)
    c.AttachEffect(root)
    P.register(c)
    P.advance(0.1)
    assert (sys.getrefcount(ship), sys.getrefcount(pSet)) == \
        (before[0] + 1, before[1])
    assert c._emit_from is ship
    assert c._attach_node is root


def test_the_readers_see_the_emit_fields():
    """part_severance / hull_breakup read `_emit_from`, `_emit_pos` and call
    stop_emitting() on what active() hands back."""
    c = _controller()
    c.SetEmitPositionAndDirection(TGPoint3(0.1, 0.2, 0.3), None)
    P.register(c)
    (got,) = P.active()
    assert (got._emit_pos.x, got._emit_pos.y, got._emit_pos.z) == \
        (0.1, 0.2, 0.3)
    assert got._emit_dir is None and got._emit_from is None
    P.advance(0.5)
    got.stop_emitting()
    assert got._effective_stop_age() == 0.5


# ── D3 review follow-ups (Stage 9+10 Task D6) ──────────────────────────────

def _mounted(pSet, at=(1.0, 2.0, 3.0), mount=(0.5, -1.5, 2.5)):
    """A ship with a top-level phaser system and one child bank, each at
    `mount` in the ship's body frame."""
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem
    ship = _ship(pSet, "Mounted", at)
    system = PhaserSystem("Phasers")
    ship._attach_subsystem(system)
    bank = PhaserBank("Bank")
    system.AddChildSubsystem(bank)
    for sub in (system, bank):
        _sm.put(sub, _position=TGPoint3(*mount))
    return ship, system, bank


@pytest.mark.parametrize("which", ["system", "child"])
def test_a_subsystem_emit_from_emits_from_its_ship_at_its_mount(iids, which):
    """D3 review Low-1: a NanoFX effect emitting from a SUBSYSTEM (a mod's
    CreateControllerFX(sFile, pSubsystem, ...)) is mapped ONCE, at creation,
    to its parent ship with the subsystem's body-frame position as the emit
    position: it follows the ship through the row's render instance, at the
    mount, as the deleted per-frame GetWorldLocation did (ship + R * mount,
    whatever vEmitPos said), and a frame enters no Python."""
    from engine.compat.fx_api import NanoFX_ScriptActions as SA
    pSet = viewed_set()
    ship, system, bank = _mounted(pSet)
    sub = system if which == "system" else bank
    inst = fake_instances.make({ship: iids()})
    action = SA.CreateControllerFX("x.tga", sub, ship.GetNode(),
                                   vEmitPos=App.NiPoint3(9.0, 9.0, 9.0))
    action.Start()
    c = action.GetController()
    assert c._emit_from is ship
    ctx = _h.test_feed_ctx()
    assert _python_frames(lambda: _h.particles_feed(ctx)) == []
    (d,) = _h.particles_feed_debug()
    iid = inst[ship]
    assert (d["instance_id"].index, d["instance_id"].generation) == \
        (iid.index, iid.generation)
    assert d["emit_pos"] == (0.5, -1.5, 2.5)       # body frame: the mount


def test_an_emitter_from_an_object_node_follows_its_owner():
    """D3 review Low-2: SetEmitFromObject(an _ObjectNodeRef) anchors at the
    node's owner's store position while the owner lives (no instance
    attach), in the owner's set; once the owner's row object is gone (its
    death, here its row taken back) the emitter keeps its emit position."""
    pSet = viewed_set()
    owner = _ship(pSet, "Owner", (4.0, 5.0, 6.0))
    c = _controller()
    c.SetEmitFromObject(owner.GetNode())
    c.SetEmitPositionAndDirection(TGPoint3(0.5, 0.25, 0.0), None)
    P.register(c)
    (d,) = _h.particles_feed_debug()
    assert d["instance_id"] is None and d["emit_pos"] == (4.0, 5.0, 6.0)
    owner.SetTranslateXYZ(7.0, 8.0, 9.0)
    (d,) = _h.particles_feed_debug()
    assert d["emit_pos"] == (7.0, 8.0, 9.0)        # follows, read each frame
    c.AttachEffect(pSet.GetEffectRoot())           # a set once the owner goes
    h = native_combat._h.handle_of(owner)
    native_combat._take_back_rows([h])
    assert _h.combat_row_object(h) is None
    (d,) = _h.particles_feed_debug()
    assert d["emit_pos"] == (0.5, 0.25, 0.0)


def test_an_emitter_whose_object_has_a_bad_instance_is_dropped_and_counted():
    """D3 review Low-2: a row whose session-map value is not an InstanceId
    (obj_iid -2) draws no emitter and is counted "particles_iid" (Python
    handed that value to the renderer, whose cast raised for the frame)."""
    pSet = viewed_set()
    ship = _ship(pSet, "Odd", (1.0, 0.0, 0.0))
    good = _ship(pSet, "Good", (2.0, 0.0, 0.0))
    inst = fake_instances.make({ship: 12345})     # present, not an iid
    for emit in (ship, good):
        c = _controller()
        c.SetEmitFromObject(emit)
        P.register(c)
    assert native_combat.vfx_feed() is True
    assert [p["emit_pos"] for p in _h.particle_emitters_debug()] == [
        (2.0, 0.0, 0.0)]
    skips = _h.combat_vfx_feed_counts()["skips"]
    assert {k: v for k, v in skips.items() if v} == {"particles_iid": 1}
    del inst


def test_set_of_a_set_effect_root_with_no_set_row_is_that_set():
    """D3 review Nit-2: _controller_set of an emitter attached to a set's
    effect root answers the set itself, as the deleted Python did, even for
    a set the mirror has no Set row for."""
    from engine.appc.sets import SetEffectRoot

    class _Rowless:
        """A set the mirror never registered (no Set row)."""
    pset = _Rowless()
    c = _controller()
    c.AttachEffect(SetEffectRoot(pset))
    assert P._controller_set(c) is pset


@pytest.mark.parametrize("readback", ["rows", "snapshot"])
def test_a_readback_survives_a_collection_that_empties_the_registry(readback):
    """D3 review Nit-1: the readbacks build Python objects, and a collection
    those allocations trigger may run code that changes the registry (here
    a gc callback that resets it, at the first collection). Each copies the
    registry first: it answers the registry as it was when called, and
    reads nothing freed. (active() makes one list, whose growth allocates
    no tracked object, so no collection can run inside it; it holds its
    controllers first all the same.) Enough controllers that the freelists
    run dry and the allocations count toward a collection."""
    pSet = viewed_set()
    made = []
    n = 2500   # past the tuple freelist (2000 a size): fresh allocations
    for i in range(n):
        c = _controller()
        c.SetEmitFromObject(TGPoint3(float(i), 0.0, 0.0))
        c.AttachEffect(pSet.GetEffectRoot())
        P.register(c)
        made.append(c)
    del made
    fired = []

    def reset_once(phase, _info):
        if phase == "start" and not fired:
            fired.append(1)
            P.reset()
    call = {"rows": _h.particles_rows,
            "snapshot": _h.particles_snapshot}[readback]
    old, was = gc.get_threshold(), gc.isenabled()
    gc.callbacks.append(reset_once)
    gc.set_threshold(1, 1, 1)
    gc.enable()
    try:
        got = call()
    finally:
        if not was:
            gc.disable()
        gc.set_threshold(*old)
        gc.callbacks.remove(reset_once)
    assert fired, "premise: a collection ran during the readback"
    assert len(got) == n
    if readback == "snapshot":
        assert [d["emit_pos"][0] for d in got] == [float(i) for i in range(n)]
    assert P.active() == []
