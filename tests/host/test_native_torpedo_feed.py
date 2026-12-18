"""Native per-frame torpedo and torpedo-light feed (phase 6 follow-ups 1b
and 4).

`_h.torpedoes_debug()` / `dynamic_lights_debug()` read back what the feed
pushed, and `torpedo_scene` is a real host holding torpedoes of two kinds and
a disruptor in flight, a non-zero render origin and one torpedo in a frame
that is not viewed. The feed is compared bit for bit against the render
goldens recorded from the Python builders before they were deleted
(tests/helpers/render_golden.py). There is no Python copy of the feed any
more.

Packing and each feed's field order: tests/helpers/native_render_feeds.py.
"""
from tests.helpers import answer_stream as ans
from tests.helpers import driver_hooks
from tests.helpers import sub_members as _sm
import pytest

from tests.helpers.native_render_feeds import (
    LIGHT_FIELDS, TORPEDO_FIELDS, drop_from_frames, f32, light_values, pack,
    torpedo_dict_values)

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "set_torpedoes"),
    reason="native host not built")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen visual record's recorded answers, one stream per test."""
    yield from ans.stream(request, "torpedo_visual", "visual")


def _torps():
    """The pushed torpedoes, one packed `bytes` each."""
    return [pack(TORPEDO_FIELDS, r) for r in _h.torpedoes_debug()]


def _lights():
    """The pushed dynamic lights, one packed `bytes` each."""
    return [pack(LIGHT_FIELDS, r) for r in _h.dynamic_lights_debug()]


def _pack_torp_dict(d):
    """A `set_torpedoes` dict as the native side must hold it."""
    return pack(TORPEDO_FIELDS, torpedo_dict_values(d))


def _pack_light_dict(d):
    """A `set_dynamic_lights` dict as the native side must hold it."""
    return pack(LIGHT_FIELDS, light_values(d))


QUAD = {
    "position": (1.1, -2.2, 3.3),
    "core_texture": "C:/tex/core.tga", "core_color": (0.1, 0.2, 0.3, 0.4),
    "core_size_a": 0.7, "core_size_b": 1.3,
    "glow_texture": "glow \u00e9.tga", "glow_color": (0.5, 0.6, 0.7, 0.8),
    "glow_size_a": 2.5, "glow_size_b": 0.25, "glow_size_c": 4.75,
    "flares_texture": "", "flares_color": (0.9, 0.8, 0.7, 0.6),
    "num_flares": 8, "flares_size_a": 0.7, "flares_size_b": 0.4,
    "age": 1.5, "id": 77, "is_disruptor": False,
    "forward": (0.0, 0.0, 1.0),
    "shell_color": (1.0, 1.0, 1.0, 1.0), "bolt_core_color": (1.0, 1.0, 1.0, 1.0),
    "bolt_length": 0.0, "bolt_width": 0.0,
}
BOLT = dict(QUAD, position=(-9.5, 0.125, 8.0), core_texture="", glow_texture="",
            is_disruptor=True, id=-3, forward=(0.6, 0.0, 0.8),
            shell_color=(0.2, 0.9, 0.1, 1.0), bolt_core_color=(1.0, 1.0, 0.5, 0.9),
            bolt_length=3.5, bolt_width=0.3, num_flares=0, age=0.0)


def test_readback_returns_what_set_torpedoes_pushed():
    _h.set_torpedoes([QUAD, BOLT])
    try:
        assert _torps() == [_pack_torp_dict(QUAD), _pack_torp_dict(BOLT)]
        assert len(_h.torpedoes_debug()[0]) == 23
    finally:
        _h.set_torpedoes([])
    assert _torps() == []


POINT = {"position": (1.5, -2.5, 3.5), "color": (1.0, 0.5, 0.25),
         "radius": 12.5, "intensity": 0.75}
SEGMENT = dict(POINT, position_b=(4.0, 5.0, 6.0))
CONE = dict(POINT, direction=(0.0, 1.0, 0.0), up=(0.0, 0.0, 1.0),
            spot_tan_x=0.5, spot_tan_y=0.25)
ATTACHED = dict(POINT, instance_id=_h.InstanceId() if _h else None)


def test_readback_returns_what_set_dynamic_lights_pushed():
    _h.set_dynamic_lights([POINT, SEGMENT, CONE, ATTACHED])
    try:
        assert _lights() == [_pack_light_dict(d)
                             for d in (POINT, SEGMENT, CONE, ATTACHED)]
        # No position_b: a point light is a degenerate segment; no cone: -1.
        row = _h.dynamic_lights_debug()[0]
        assert row[0] == row[1] and row[6] == -1.0
        assert len(row) == 11
    finally:
        _h.set_dynamic_lights([])
    assert _lights() == []


# ── The scene: real host, torpedoes and a disruptor in flight ───────────────

from tests.host.test_native_k2_differential import (  # noqa: E402,F401
    ON, _Scene, _hermetic, host)
from tests.host.test_native_beam_feed import BeamScene  # noqa: E402


class TorpedoScene(BeamScene):
    """combat_stress on the real host, plus hand-made projectiles: photon and
    quantum torpedoes and a disruptor bolt in the viewed set (a non-zero
    render origin), and a photon in a second set that is not viewed.
    `ships`, `ship_instances`, `player`, `ship_emitters`, `viewed` (the
    projectiles in view), `far` (the one that is not) and `advance()`.

    `extended` adds what the 300-frame golden scene covers (the plan's
    Review Focus): `eye` (a fixed camera eye in view coordinates, at the
    player's start) with a photon in its fade band and one beyond its cull
    distance, both crawling so they stay there; a crowd of photons above the
    ship ring (many more torpedo lights than _LIGHT_BUDGET_TORPEDOES, so the
    budget spills and, until half of them expire, the cap is reached); real
    subsystem emitter lights on the first ships with baked emitters (their
    real instance ids) and one explosion light; and photons with a short
    lifetime that expire mid-run (`expiring`)."""

    def __init__(self, scene, extended=False):
        super().__init__(scene)
        from engine import host_loop
        from engine.systems import frames
        from engine.appc import projectiles
        import App
        from engine.appc.sets import SetClass_Create
        self.ship_emitters = {}
        frames.set_render_origin((12.5, -30.25, 4.0))
        host_loop._note_camera_eye(None)
        here = self.player.GetWorldLocation()
        base = (here.x, here.y, here.z)

        def col(r, g, b):
            c = App.TGColorA()
            c.SetRGBA(r, g, b, 1.0)
            return c

        def torp(name, at, vel, core, glow, flares, nflares, sizes, dest):
            t = projectiles.Torpedo()
            t.CreateTorpedoModel(
                "data/Textures/Tactical/%sCore.tga" % name, col(*core),
                sizes[0], sizes[1],
                "data/Textures/Tactical/%sGlow.tga" % name, col(*glow),
                sizes[2], sizes[3], sizes[4],
                "data/Textures/Tactical/%sFlares.tga" % name, col(*flares),
                nflares, sizes[5], sizes[6])
            return self._launch(t, name, at, vel, dest)

        photon = torp("Photon", (base[0] + 60, base[1] + 40, base[2] + 10),
                      (3.0, 4.0, 0.5), (1, 0.5, 0.1), (1, 0.4, 0), (1, 1, 0.5),
                      8, (0.2, 1.2, 3.0, 0.3, 0.6, 0.7, 0.4), self.scene.set)
        quantum = torp("Quantum", (base[0] - 15, base[1] + 25, base[2] + 3),
                       (-1.0, 2.0, 0.0), (0.3, 0.5, 1), (0.2, 0.4, 1),
                       (0.8, 0.9, 1), 6, (0.3, 1.0, 2.0, 0.5, 0.25, 0.5, 0.3),
                       self.scene.set)
        bolt = projectiles.Torpedo()
        bolt.CreateDisruptorModel(col(0.2, 0.9, 0.1), col(1, 1, 0.5), 3.5, 0.3)
        bolt = self._launch(bolt, "Bolt", (base[0], base[1] - 30, base[2]),
                            (0.0, 6.0, 0.8), self.scene.set)
        elsewhere = SetClass_Create()
        App.g_kSetManager.AddSet(elsewhere, "TorpFar")
        far = torp("Photon", (7.0, 8.0, 9.0), (1.0, 0.0, 0.0),
                   (1, 0.5, 0.1), (1, 0.4, 0), (1, 1, 0.5), 8,
                   (0.2, 1.2, 3.0, 0.3, 0.6, 0.7, 0.4), elsewhere)
        self.viewed = [photon, quantum, bolt]
        self.far = far
        self.far_set = elsewhere
        self.eye = None
        self.expiring = []
        if not extended:
            return
        import math
        from engine.appc import explosion_lights
        # The eye: fixed, in view coordinates (the player's set is viewed).
        self.eye = base
        fs, cull = host_loop.DYN_LIGHT_FADE_START_GU, host_loop.DYN_LIGHT_CULL_GU
        mid = 0.5 * (fs + cull)
        # Straight above and below the ship ring (it lies in z = 0, radius
        # ~20 GU), crawling: 0.05 GU/s moves 0.25 GU in 300 frames.
        self.band = torp("Photon", (base[0], base[1], base[2] + mid),
                         (0.0, 0.0, 0.05), (1, 0.5, 0.1), (1, 0.4, 0),
                         (1, 1, 0.5), 8, (0.2, 1.2, 3.0, 0.3, 0.6, 0.7, 0.4),
                         self.scene.set)
        self.culled = torp("Quantum", (base[0], base[1], base[2] - 1.4 * cull),
                           (0.0, 0.0, -0.05), (0.3, 0.5, 1), (0.2, 0.4, 1),
                           (0.8, 0.9, 1), 6,
                           (0.3, 1.0, 2.0, 0.5, 0.25, 0.5, 0.3), self.scene.set)
        # The crowd: 60 photons on a ring 8 GU across, 15 GU above the ships.
        self.crowd = []
        for i in range(60):
            a = 2.0 * math.pi * i / 60
            t = torp("Photon", (base[0] + 8.0 * math.cos(a),
                                base[1] + 8.0 * math.sin(a), base[2] + 15.0),
                     (0.01 * math.cos(a), 0.01 * math.sin(a), 0.0),
                     (1, 0.5, 0.1), (1, 0.4, 0.05 * (i % 7)), (1, 1, 0.5), 8,
                     (0.2, 1.2, 3.0 + 0.01 * i, 0.3, 0.6, 0.7, 0.4),
                     self.scene.set)
            self.crowd.append(t)
            if i % 2:
                t.SetLifetime(2.0 + 0.01 * i)     # expire around frame 125
                self.expiring.append(t)
        # Real emitter lights: _build_ship_emitter_cache for the first ships
        # that have baked emitters, keyed by their real instance id.
        for ship in self.ships:
            iid = self.ship_instances.get(ship)
            entries = host_loop._build_ship_emitter_cache(ship)
            if iid is not None and entries:
                self.ship_emitters[iid] = entries
            if len(self.ship_emitters) == 3:
                break
        # One fireball light, born long ago in a long life (so it burns all
        # run), below the ring.
        explosion_lights.register_at(
            (base[0], base[1], base[2] - 30.0), self.scene.set,
            size_gu=4.0, life_s=1000.0)
        import _dauntless_host as _h
        _h.explosion_lights_test_set_age(-1, 50.0)
        # A homing photon: a `_target_ship`, so K3 steers its velocity (and
        # its drawn `forward`) every tick. Launched 40 GU above the ring at
        # 2 GU/s, sideways to its target, with guidance for the whole run.
        foe = next(s for s in self.ships if s.GetName() == "Enemy-1")
        self.homing = torp("Quantum", (base[0], base[1], base[2] + 40.0),
                           (2.0, 0.0, 0.0), (0.3, 0.5, 1), (0.2, 0.4, 1),
                           (0.8, 0.9, 1), 6,
                           (0.3, 1.0, 2.0, 0.5, 0.25, 0.5, 0.3),
                           self.scene.set)
        _sm.put(self.homing, _target_ship=foe)
        self.homing.SetGuidanceLifetime(100.0)
        self.viewed += [self.band, self.culled, self.homing] + self.crowd

    @staticmethod
    def _rest_mount(ship, mount):
        """`mount` (body frame) in world space with no part transform: the
        ship's location plus its rotation times the mount."""
        from engine.appc.math import TGPoint3
        o = TGPoint3(*mount)
        o.MultMatrixLeft(ship.GetWorldRotation())
        p = ship.GetWorldLocation()
        return (p.x + o.x, p.y + o.y, p.z + o.z)

    @staticmethod
    def _launch(t, name, at, vel, kset):
        from engine.appc import projectiles
        from engine.appc.math import TGPoint3
        t.SetTranslateXYZ(*at)
        obj_members.put(t, _velocity=TGPoint3(*vel))
        t.SetLifetime(1e6)
        kset.AddObjectToSet(t, "torp-" + name + str(len(projectiles._active)))
        projectiles.register(t, None)
        return t

    def advance(self, ticks=1):
        """One frame: the beam scene's, then every projectile steps (as
        `cb.projectiles` does)."""
        from engine.appc import projectiles
        from engine.core.loop import TICK_DELTA
        from engine.appc.ship_iter import iter_ships
        super().advance(ticks)
        for _ in range(ticks):
            projectiles.update_all(TICK_DELTA, list(iter_ships()),
                                   ship_instances=self.ship_instances)

    def close(self):
        from engine import host_loop
        from engine.appc import explosion_lights, projectiles
        from engine.systems import frames
        explosion_lights.reset()
        projectiles._active.clear()
        host_loop._note_camera_eye(None)
        frames.reset_render_origin()


def _first_torpedo_id(monkeypatch):
    """Number this scene's torpedoes from 1: the registration's id is a
    process-wide counter (the C registration's since C runtime phase 2
    Task 11c, `torpedo_set_next_id`), so a torpedo's drawn `id` would
    otherwise depend on the tests run before (the render goldens record
    it). The counter is put back when the test ends."""
    import _dauntless_host as _h
    from tests.helpers import state_probe
    prev = _h.torpedo_set_next_id(1)
    state_probe.restore_on_undo(monkeypatch, prev, _h.torpedo_set_next_id)


def _scene_fixture(monkeypatch, host, extended):
    _first_torpedo_id(monkeypatch)
    scene = _Scene(monkeypatch, host, ON)
    ts = None
    try:
        ts = TorpedoScene(scene, extended=extended)
        for _ in range(3):
            ts.advance()
        yield ts
    finally:
        if ts is not None:
            ts.close()
        scene.close()


@pytest.fixture
def torpedo_scene(monkeypatch, host):
    yield from _scene_fixture(monkeypatch, host, False)


@pytest.fixture
def busy_torpedo_scene(monkeypatch, host):
    yield from _scene_fixture(monkeypatch, host, True)


def test_scene_feeds_torpedoes_a_disruptor_and_lights(torpedo_scene):
    ts = torpedo_scene
    ok, torps, lights = _native_feed(ts)
    assert ok
    rows = _h.torpedoes_debug()
    # Two torpedoes and a bolt are in view; the fourth is in another frame.
    assert len(torps) == 3, len(torps)
    assert len({r[1] for r in rows if r[1]}) == 2     # two kinds (core texture)
    assert sum(1 for r in rows if r[17]) == 1         # one disruptor
    # Lights: a torpedo glow for each non-disruptor torpedo in view (no
    # camera eye, no emitters, no explosions): exactly two, none at the bolt.
    assert len(lights) == 2, len(lights)
    # The render origin is non-zero and every pushed position is in render
    # space: the set-local point minus the origin, row for row (the rows are
    # the viewed torpedoes, in _active order).
    from engine.systems import frames
    o = frames.render_origin()
    assert o == (12.5, -30.25, 4.0)

    for row, t in zip(rows, ts.viewed):
        p = t.GetTranslate()
        assert row[0] == (f32(p.x - o[0]), f32(p.y - o[1]), f32(p.z - o[2]))
    bolt_pos = rows[2][0]
    light_pos = [r[0] for r in _h.dynamic_lights_debug()]
    assert light_pos == [rows[0][0], rows[1][0]]
    assert bolt_pos not in light_pos


# ── The native feed ─────────────────────────────────────────────────────────

from engine.appc import native_combat as nc  # noqa: E402

# Match nothing the feed makes: a negative core size / a negative radius.
SENTINEL_T = dict(QUAD, core_size_a=-1.0, id=-99)
SENTINEL_L = dict(POINT, radius=-1.0)


def _native_feed(scene, spied=None):
    """native_combat.torpedo_feed, then what it pushed: (ok, torpedo bytes,
    light bytes). Both vectors are seeded with sentinels first, so a binding
    that skipped an assignment reads back the sentinel, never the frame
    pushed before it; the bindings' own counts must equal what they pushed.
    `spied` (a dict), when given, gets "torp_lights": the torpedo lights the
    feed built (before the blend's budget), and "explosion_lights" /
    "emitter_lights": the sizes of the two Python light groups it blended."""
    _h.set_torpedoes([SENTINEL_T])
    _h.set_dynamic_lights([SENTINEL_L, SENTINEL_L])
    returned = {"feed": [], "lights": []}

    def feed_spy(*a, **k):
        r = _h.combat_torpedo_feed(*a, **k)
        returned["feed"].append(r)
        return r

    def budgeted_spy(emitters, caps):
        # The explosion group is the native table's (Stage 9+10 D2), built
        # by combat_torpedo_feed: its size is the explosion feed's, read
        # back in the same frame (nothing moves between the two calls).
        r = _h.set_dynamic_lights_budgeted(emitters, caps)
        returned["lights"].append(r)
        returned["groups"] = (len(_h.vfx_feeds_debug()[4]), len(emitters))
        return r

    # The feed is native (render_feeds.h): it calls the two bindings' C
    # bodies, so the spies are interposed at its hook points.
    with pytest.MonkeyPatch.context() as mp:
        driver_hooks.hook(mp, "torpedo.feed", feed_spy)
        driver_hooks.hook(mp, "torpedo.lights", budgeted_spy)
        ok = nc.torpedo_feed(scene.ship_instances, scene.ship_emitters,
                             scene.player)
    torps, lights = _torps(), _lights()
    if ok:
        # (n_torpedoes, n_torpedo_lights, {skip reason: count}).
        ((n_torps, n_torp_lights, _skips),) = returned["feed"]
        assert n_torps == len(torps), returned
        assert returned["lights"] == [len(lights)], returned
        if spied is not None:
            spied["torp_lights"] = n_torp_lights
            spied["explosion_lights"], spied["emitter_lights"] = \
                returned["groups"]
    return ok, torps, lights


def _no_skips():
    """No torpedo skipped by either feed since the last count reset."""
    return (not any(nc.torpedo_feed_counts()["skips"].values())
            and not any(nc.beam_feed_counts()["skips"].values()))


def _vis_hex(rec):
    """A visual record with every float by hex (its types kept)."""
    if isinstance(rec, tuple):
        return tuple(_vis_hex(x) for x in rec)
    return ("float", rec.hex()) if type(rec) is float else (
        type(rec).__name__, rec)


def test_the_scene_visual_records_are_the_recorded_ones(torpedo_scene):
    """THE VISUAL RECORD is C (torpedoes_native.cc; T20 slice 20-I2a,
    Ruling T20-9 I2-3): for every torpedo of the feed scene the C record,
    the one cached at its Create*Model and the frozen Python's agree, float
    for float (the textures resolved against the game root, the colours
    undimmed, the bolt's)."""
    from engine.appc import projectiles
    active = list(projectiles._active)
    assert len(active) >= 4
    kinds = set()
    for t in active:
        want = ans.want("the record")
        assert ans.canon(_vis_hex(_h.test_torpedo_visual_record(t))) == want
        assert ans.canon(_vis_hex(t.__dict__["_vis_native"])) == want
        kinds.add((t._core_texture, bool(t._is_disruptor)))
    assert len(kinds) >= 3, kinds          # two torpedo kinds and a bolt


def test_a_skipped_torpedo_drops_only_itself_and_its_light(torpedo_scene,
                                                          monkeypatch):
    """The far torpedo's set left out of the frames table: the feed cannot
    tell which frame it is in, so that one torpedo is skipped (counted
    "frames") and every other torpedo and light is drawn -- here exactly
    the frame drawn with the set in the table, which draws nothing of a set
    in another frame."""
    from engine import host_loop
    ts = torpedo_scene
    nc.reset_torpedo_feed_counts()
    ok, *want = _native_feed(ts)
    assert ok and _no_skips(), nc.torpedo_feed_counts()
    want = tuple(want)
    assert len(want[0]) == 3 and want[1], "premise: three in view, lit"
    drop_from_frames(monkeypatch, ts.far_set)
    nc.reset_torpedo_feed_counts()
    ok, torps, lights = _native_feed(ts)
    assert ok
    assert (torps, lights) == want
    assert nc.torpedo_feed_counts()["skips"] == dict(
        dict.fromkeys(_h.combat_torpedo_skip_names(), 0), frames=1)
    # host_loop's frame is the native feed's.
    _h.set_torpedoes([SENTINEL_T])
    _h.set_dynamic_lights([SENTINEL_L])
    try:
        host_loop._push_combat_render_data(
            ts.ships, ship_instances=ts.ship_instances,
            ship_emitters=ts.ship_emitters, player=ts.player)
        assert (_torps(), _lights()) == want
        c = nc.torpedo_feed_counts()
        assert c["native"] == 2 and c["skips"]["frames"] == 2, c
    finally:
        _h.set_torpedoes([])
        _h.set_dynamic_lights([])


def test_skip_counts_reach_the_profiler_line(torpedo_scene, monkeypatch):
    import types
    from engine import host_io
    from engine.core import frame_profiler as fp
    ts = torpedo_scene
    nc.reset_torpedo_feed_counts()
    nc.reset_beam_feed_counts()
    args = (ts.ship_instances, ts.ship_emitters, ts.player)
    assert nc.torpedo_feed(*args) is True
    # The far set unframed: its torpedo is one skip, the rest is drawn.
    drop_from_frames(monkeypatch, ts.far_set)
    assert nc.torpedo_feed(*args) is True
    assert len(_torps()) == 3
    # A "ship" with no row: one skip in each beam walk.
    assert nc.beam_feed(ts.ships + [types.SimpleNamespace()],
                        ts.ship_instances) is True
    assert nc.torpedo_feed_counts() == {
        "native": 2,
        "skips": dict(dict.fromkeys(_h.combat_torpedo_skip_names(), 0),
                      frames=1)}
    assert nc.beam_feed_counts() == {
        "native": 1,
        "skips": dict(dict.fromkeys(_h.combat_beam_skip_names(), 0),
                      ship_row=2)}
    monkeypatch.setattr(host_io, "profiler_scopes",
                        lambda thread="main": [] if thread == "main" else [])
    monkeypatch.setattr(
        host_io, "profiler_frame",
        lambda thread="main": {"cpu_ms": 0.0, "gpu_ms": 0.0, "frames": 0, "enabled": False})
    fp.set_enabled(True, native=False)
    try:
        fp.begin_frame(); fp.mark("p"); fp.end_frame()
        lines = [ln for ln in fp.report_lines() if " feed: " in ln]
    finally:
        fp.set_enabled(False)
    assert lines == ["  beam feed: native 1, skipped 2 (ship_row 2)",
                     "  torpedo feed: native 2, skipped 1 (frames 1)"]
    nc.reset()
    assert nc.torpedo_feed_counts()["native"] == 0
    assert nc.beam_feed_counts()["native"] == 0


def test_the_skip_name_lists_are_the_combat_reasons_then_the_feeds_own():
    """Each feed's skip names: the combat library's skip reasons
    (combat_feed_skip_reasons, enum order), then the reasons the host feed
    counts itself (render_feeds.cc beam() / torp())."""
    native = _h.combat_feed_skip_reasons()
    assert tuple(_h.combat_beam_skip_names()) == tuple(native["beam"]) + (
        "view_row",)
    assert tuple(_h.combat_torpedo_skip_names()) == tuple(
        native["torpedo"]) + ("duplicate", "view_row")


def test_a_torpedo_without_create_model_draws_the_default_record(
        torpedo_scene):
    """A torpedo no Create*Model ever ran on carries the default visual
    record from Torpedo.__init__ (the record its own defaults make), pushed
    at row-add, and draws natively as the Python builders drew it (the edge
    case golden's frames 50-59 pin it bit for bit): white, sizeless,
    untextured, lit by nothing (a zero glow radius). Create*Model replaces
    the record."""
    from engine import host_loop
    from engine.appc import projectiles
    ts = torpedo_scene
    bare = projectiles.Torpedo()
    # The record its defaults make (the frozen Python; the C record is
    # torpedoes_native.cc THE VISUAL RECORD, T20 slice 20-I2a) is the C
    # default every torpedo holds from birth.
    default = _h.torpedo_default_visual()
    ans.hold("the bare record", default)
    assert bare.__dict__.get("_vis_native") == default
    here = ts.player.GetWorldLocation()
    TorpedoScene._launch(bare, "Bare", (here.x, here.y, here.z + 30.0),
                         (0.0, 0.0, 0.0), ts.scene.set)
    assert bare.__dict__.get("_k3_row") is not None
    nc.reset_torpedo_feed_counts()
    spied = {}
    ok, torps, lights = _native_feed(ts, spied)
    assert ok and _no_skips(), nc.torpedo_feed_counts()
    assert len(torps) == 4
    assert spied["torp_lights"] == 2      # the two lit torpedoes, not the bare
    row = next(r for r in _h.torpedoes_debug() if r[16] == bare._id)
    b = host_loop.TORPEDO_BRIGHTNESS
    assert row[1] == row[5] == row[10] == ""
    assert tuple(row[2]) == (f32(b), f32(b), f32(b), 1.0)
    assert (row[3], row[4], row[7], row[8], row[9], row[12]) == (
        0.0, 0.0, 0.0, 0.0, 0.0, 0)
    assert row[17] is False
    # Create*Model replaces the record (and the row's copy).
    col = __import__("App").TGColorA()
    col.SetRGBA(0.5, 0.25, 1.0, 1.0)
    bare.CreateTorpedoModel(
        "data/Textures/Tactical/PhotonCore.tga", col, 0.2, 1.2,
        "data/Textures/Tactical/PhotonGlow.tga", col, 3.0, 0.3, 0.6,
        "data/Textures/Tactical/PhotonFlares.tga", col, 8, 0.7, 0.4)
    assert bare.__dict__["_vis_native"] != default
    ok, torps, lights = _native_feed(ts, spied)
    assert ok and _no_skips(), nc.torpedo_feed_counts()
    assert spied["torp_lights"] == 3      # now lit too
    row = next(r for r in _h.torpedoes_debug() if r[16] == bare._id)
    assert row[12] == 8 and row[1].endswith("PhotonCore.tga")


def test_a_pending_torpedo_light_list_is_blended_once(torpedo_scene):
    """The pair: one feed, one blend. A second blend raises, and so does a
    blend after a plain Python light push (set_dynamic_lights invalidates
    the pending list), so a stale torpedo-light list can never be drawn."""
    ts = torpedo_scene
    caps = (64, 10, 10, 40)
    args = (ts.ship_instances, ts.ship_emitters, ts.player)
    try:
        assert nc.torpedo_feed(*args) is True
        with pytest.raises(ValueError):
            _h.set_dynamic_lights_budgeted([], caps)
        # A feed straight from the binding, so nothing blends it ...
        _h.combat_torpedo_feed({
            "view": -1, "origin": (0.0, 0.0, 0.0), "frames": {},
            "brightness": 0.25, "light_radius_scale": 50.0,
            "light_intensity": 1.0, "fade_start": 74.0, "cull": 85.0,
            "eye": None, "expected_rows": -1})
        # ... then any Python push of the lights.
        _h.set_dynamic_lights([POINT])
        with pytest.raises(ValueError):
            _h.set_dynamic_lights_budgeted([], caps)
        assert _lights() == [_pack_light_dict(POINT)]
    finally:
        _h.set_torpedoes([])
        _h.set_dynamic_lights([])


# ── The native driver's statement order (CC-5; render_feeds.h THE TORPEDO
# FEED)

def test_the_callouts_run_in_the_python_order(torpedo_scene, monkeypatch):
    """Each by-name callout of the torpedo feed, in torpedo_feed's order:
    the view, the camera eye (read BEFORE the context), the render origin,
    the host_loop knobs (read after it, at call), the binding, the emitter
    lights, then the budgeted push."""
    from engine import host_loop
    from engine.appc import native_render_feed
    from engine.systems import frames
    ts = torpedo_scene
    log, inside = [], [False]
    monkeypatch.setattr(host_loop, "_last_camera_eye", (1.0, 2.0, 3.0))
    monkeypatch.setattr(host_loop, "TORPEDO_BRIGHTNESS", 0.25)
    real_view, real_origin = frames.viewing_set, frames.render_origin

    def view():
        if not inside[0]:
            log.append("viewing_set")
        return real_view()

    def origin():
        if not inside[0]:
            log.append("render_origin")
            # Read after this: the knobs. Read before it: the eye.
            host_loop._last_camera_eye = (9.0, 9.0, 9.0)
            host_loop.TORPEDO_BRIGHTNESS = 0.5
        return real_origin()
    monkeypatch.setattr(frames, "viewing_set", view)
    monkeypatch.setattr(frames, "render_origin", origin)
    real_emitters = native_render_feed.emitter_lights

    def emitters(*a):
        log.append("emitter_lights")
        inside[0] = True
        try:
            return real_emitters(*a)
        finally:
            inside[0] = False
    monkeypatch.setattr(native_render_feed, "emitter_lights", emitters)
    sent = []

    def feed(ctx):
        log.append("feed")
        sent.append(dict(ctx))
        return _h.combat_torpedo_feed(ctx)

    def lights(*a):
        log.append("lights")
        return _h.set_dynamic_lights_budgeted(*a)
    with pytest.MonkeyPatch.context() as mp:
        driver_hooks.hook(mp, "torpedo.feed", feed)
        driver_hooks.hook(mp, "torpedo.lights", lights)
        assert nc.torpedo_feed(ts.ship_instances, ts.ship_emitters,
                               ts.player) is True
    assert log == ["viewing_set", "render_origin", "feed", "emitter_lights",
                   "lights"], log
    (ctx,) = sent
    assert ctx["eye"] == (1.0, 2.0, 3.0)
    assert ctx["brightness"] == 0.5


def test_a_raise_in_the_binding_still_leaves_the_table_dirty(
        torpedo_scene, monkeypatch):
    """The redirty sits in a `finally`: a plain `_active` list (the feed
    rebuilds the table for its own read) and combat_torpedo_feed raising --
    the table is left dirty for K3 all the same, the error propagates, and
    no frame counts."""
    from engine.appc import projectiles
    monkeypatch.setattr(projectiles, "_active", list(projectiles._active))
    nc.reset_torpedo_feed_counts()

    def boom(ctx):
        assert not _h.torpedo_table_is_dirty(), "premise: rebuilt for the read"
        raise RuntimeError("boom")
    with pytest.MonkeyPatch.context() as mp:
        driver_hooks.hook(mp, "torpedo.feed", boom)
        with pytest.raises(RuntimeError, match="boom"):
            nc.torpedo_feed(torpedo_scene.ship_instances, {}, None)
    assert _h.torpedo_table_is_dirty()
    assert nc.torpedo_feed_counts()["native"] == 0


def test_a_repeat_is_counted_only_while_a_set_is_viewed(torpedo_scene,
                                                         monkeypatch):
    """A torpedo listed twice is one row for the frame; its repeat is
    counted "duplicate" only when the frame has a viewed Set (with none,
    nothing is drawn and nothing is counted but the frame)."""
    from engine.appc import projectiles
    from engine.systems import frames
    ts = torpedo_scene
    t = projectiles._active[0]
    projectiles._active.append(t)
    try:
        nc.reset_torpedo_feed_counts()
        assert nc.torpedo_feed(ts.ship_instances, {}, None) is True
        assert nc.torpedo_feed_counts()["skips"]["duplicate"] == 1
        assert _h.torpedo_table_is_dirty()     # K3 still sees the repeat
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(frames, "viewing_set", lambda: None)
            assert nc.torpedo_feed(ts.ship_instances, {}, None) is True
        assert nc.torpedo_feed_counts() == {
            "native": 2,
            "skips": dict(dict.fromkeys(_h.combat_torpedo_skip_names(), 0),
                          duplicate=1)}
    finally:
        projectiles._active.remove(t)


# ── The VFX feed's order (CC-5; render_feeds.h THE VFX FEED) ────────────────

def test_the_vfx_feed_reads_the_view_then_the_origin(monkeypatch):
    """vfx_feed's frame context: the view read (and its "view_row" counted)
    before the render origin, each by name; one frame counted."""
    from engine.systems import frames
    log = []
    real_origin = frames.render_origin

    def view():
        log.append("viewing_set")
        return object()                 # a viewed set with no Set row

    def origin():
        log.append("render_origin")
        assert _h.combat_vfx_feed_counts()["skips"]["view_row"] == 1
        return real_origin()
    monkeypatch.setattr(frames, "viewing_set", view)
    monkeypatch.setattr(frames, "render_origin", origin)
    nc.reset_vfx_feed_counts()
    assert nc.vfx_feed() is True
    assert log == ["viewing_set", "render_origin"], log
    counts = _h.combat_vfx_feed_counts()
    assert counts == {"native": 1, "skips": dict(
        dict.fromkeys(counts["skips"], 0), view_row=1)}


# ── Render goldens (phase 6 follow-up 4) ────────────────────────────────────
#
# Recorded from the Python builders before they were deleted (Task 1), so
# each golden is what Python drew for the scene; the native feeds' frames
# are checked against it bit for bit. Recording is refused now
# (tests/helpers/render_golden.py): UPDATE_RENDER_GOLDEN=1 fails.

from tests.helpers import render_golden  # noqa: E402
from tests.host.test_native_beam_feed import (  # noqa: E402
    _record_or_check, golden_beam_frame)
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import art_members

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_native_torpedo_feed.py::"
    "test_the_scene_visual_records_are_the_recorded_ones":
        "test_native_torpedo_feed.py::"
        "test_the_scene_visual_records_are_the_frozen_python",
})


def _golden_lights(scene):
    """The pushed dynamic lights packed as `_lights()` packs them, but an
    attached light's instance id (index, generation) -- which depends on the
    instances the host made before this scene -- given as the name of the
    scene's ship it is (an unattached light: "")."""
    names = {(iid.index, iid.generation): ship.GetName()
             for ship, iid in scene.ship_instances.items()}
    out = []
    for r in _h.dynamic_lights_debug():
        iid = (r[9], r[10])
        if iid == (0, 0):
            name = ""
        else:
            assert iid in names, "a light on no scene ship's instance: %r" % (
                iid,)
            name = names[iid]
        out.append(pack(LIGHT_FIELDS, r[:9] + (0, 0))
                   + pack((("ship", "s", None),), [name]))
    return out


def golden_torpedo_frame(scene, spied=None):
    """This frame's torpedoes and lights, from the native feed, as a
    render_golden frame (a feed that pushed nothing leaves its sentinels, so
    the frame differs from the golden). `spied`: as _native_feed's."""
    _ok, torps, _lights_ = _native_feed(scene, spied)
    return render_golden.frame(torps=torps, lights=_golden_lights(scene),
                               source="native")


def test_torpedo_scene_matches_the_golden(busy_torpedo_scene):
    """300 frames: the camera eye on 40 frames, off 20, and the reorders at
    150, 151 and 220 that leave the torpedo table dirty at render time. The
    scene covers every case below, each in some frame: the eye known and
    not, disruptors, torpedo lights in the fade band and culled, explosion
    and emitter lights, a torpedo-light spill past its budget (below the cap,
    and at it), torpedoes expiring, a dirty table and a steered torpedo."""
    from engine import host_loop
    from engine.appc import projectiles
    ts = busy_torpedo_scene
    c = dict.fromkeys(
        ("eye", "no_eye", "disruptors", "torpedo_lights", "fade_band",
         "culled", "explosion_lights", "emitter_lights", "spill", "capped",
         "expired", "dirty", "steered"), 0)
    nc.reset_torpedo_feed_counts()
    frames = []
    before = last_fwd = None
    for k in range(300):
        ts.advance()
        eye = ts.eye if k % 60 < 40 else None
        host_loop._note_camera_eye(eye)
        c["eye" if eye is not None else "no_eye"] += 1
        if k in (150, 151, 220):
            projectiles._active.reverse()
            assert nc._h.torpedo_table_is_dirty()
            c["dirty"] += 1
        if eye is not None and ts.band in projectiles._active:
            p = ts.band.GetTranslate()
            fade = host_loop._camera_distance_fade((p.x, p.y, p.z))
            c["fade_band"] += fade is not None and 0.0 < fade < 1.0
        spied = {}
        frames.append(golden_torpedo_frame(ts, spied))
        rows = _h.torpedoes_debug()
        n_torps, n_lit = len(rows), spied["torp_lights"]
        c["disruptors"] += sum(1 for r in rows if r[17])
        c["torpedo_lights"] += n_lit
        # Every in-view non-disruptor torpedo here has a glow radius > 0, so
        # one with no light was culled by the camera distance.
        c["culled"] += sum(1 for r in rows if not r[17]) - n_lit
        c["explosion_lights"] += spied["explosion_lights"]
        c["emitter_lights"] += spied["emitter_lights"]
        c["spill"] += n_lit > host_loop._LIGHT_BUDGET_TORPEDOES
        c["capped"] += len(frames[-1]["lights"]) == host_loop._LIGHT_CAP
        if before is not None and n_torps < before:
            c["expired"] += 1
        before = n_torps
        # The homing torpedo's drawn forward turned (K3 steered it).
        fwd = next((tuple(r[18]) for r in rows if r[16] == ts.homing._id),
                   None)
        if fwd is not None and last_fwd is not None and fwd != last_fwd:
            c["steered"] += 1
        last_fwd = fwd
    print("\ntorpedo feed coverage over 300 frames: %r" % c)
    for case, n in c.items():
        assert n > 0, "no frame had %s: %r" % (case, c)
    assert c["spill"] > c["capped"], "premise: spill frames below the cap"
    assert all(t not in projectiles._active for t in ts.expiring)
    assert nc.torpedo_feed_counts()["native"] == 300
    assert _no_skips(), nc.torpedo_feed_counts()
    _record_or_check("torpedo_scene", frames)


def test_torpedo_knobs_match_the_golden(busy_torpedo_scene, monkeypatch):
    """Two frames, every per-frame knob changed between them: the knobs are
    read per call, so the second frame differs from the first (and both are
    the golden's)."""
    from engine import host_loop
    ts = busy_torpedo_scene
    host_loop._note_camera_eye(ts.eye)
    nc.reset_torpedo_feed_counts()
    frames, lit = [], []
    for knobs in ({}, KNOBS):
        for name, value in knobs.items():
            monkeypatch.setattr(host_loop, name, value)
        ts.advance()
        spied = {}
        frames.append(golden_torpedo_frame(ts, spied))
        lit.append(spied["torp_lights"])
    assert frames[0]["torps"] != frames[1]["torps"]
    assert frames[0]["lights"] != frames[1]["lights"]
    assert lit[1] < lit[0]               # the shorter cull drops lights
    assert len(frames[1]["lights"]) <= KNOBS["_LIGHT_CAP"]
    assert _no_skips()
    _record_or_check("torpedo_knobs", frames)


KNOBS = {"TORPEDO_BRIGHTNESS": 0.7, "_TORPEDO_LIGHT_RADIUS_SCALE": 20.0,
         "_TORPEDO_LIGHT_INTENSITY": 2.5, "DYN_LIGHT_FADE_START_GU": 10.0,
         "DYN_LIGHT_CULL_GU": 30.0, "_LIGHT_BUDGET_TORPEDOES": 3,
         "_LIGHT_CAP": 40}


# ── The edge cases: what the native feeds once handed back to Python ────────
#
# One scene, 60 frames: torpedo_scene's projectiles plus beam_scene's opening
# volley, then three cases, each in its own stretch of frames:
#
#   NON_SHIP (frames 10-29): a ship's phasers and tractor lit at a plain
#     DamageableObject (App.DamageableObject_Create on a model name that is
#     not a stock asteroid: a DamageableObject, not a ShipClass), through the
#     real StartFiring. Stopped, and the object removed, at frame 30.
#   LATE_BUMP (frame 40): from frame 30 a rigged Bird of Prey (Enemy-4) has
#     one of its real parts (from parts_for_ship) hinged by force_part_pose,
#     and a Fed ship's phasers are locked on a subsystem whose mount rides
#     that part (articulation._live_part resolves to it), so the drawn aim
#     point is the posed mount; at frame 40 the part generation is bumped
#     after the frame's ticks, before the feeds.
#   BARE (frames 50-59): a torpedo registered without CreateTorpedoModel /
#     CreateDisruptorModel.
#
# Task 1 recorded these frames from the Python builders, while the native
# feeds of the day handed exactly those frames back to Python. They now
# answer every case natively: no frame differs. (Until hygiene slice 2.3 a
# second run drew them with the kernels' frozen oracles in the kernels'
# place, Stage 3b Task 5; that arm is deleted.)

NON_SHIP = range(10, 30)
LATE_BUMP = 40
POSE_AT = 30
BARE_FROM = 50
EDGE_FRAMES = 60
BOP, BOP_FIRER = "Enemy-4", "Friend-1"


def _edge_fixture(monkeypatch, host):
    """The edge scene."""
    _first_torpedo_id(monkeypatch)
    scene = _Scene(monkeypatch, host, ON)
    ts = None
    try:
        ts = TorpedoScene(scene)
        ts._open_fire()
        for _ in range(30):
            ts.advance()
        yield ts
    finally:
        if ts is not None:
            ts.close()
        scene.close()


@pytest.fixture
def edge_scene(monkeypatch, host):
    yield from _edge_fixture(monkeypatch, host)


def _lit_at(system, target):
    return [b for b in _sm.get(system, '_children')
            if _sm.get(b, '_firing', None) and _sm.get(b, '_target') is target]


def _edge_frames(ts):
    """The edge scene's 60 frames (render_golden frames), every premise
    asserted."""
    import App
    from engine.appc import articulation, part_pose, projectiles
    from engine.appc.objects import DamageableObject
    from engine.appc.ships import ShipClass
    from engine.appc.ship_iter import iter_ships
    from engine.appc import part_severance, physical_parents
    sc = ts.scene
    shooter = next(s for s in ts.ships if s is not ts.player
                   and s.GetTractorBeamSystem() is not None
                   and s.GetPhaserSystem() is not None)
    posed, poser = sc.ship(BOP), sc.ship(BOP_FIRER)
    parts = [p.GetName() for p in articulation.parts_for_ship(posed)]
    assert parts, "premise: the Bird of Prey is rigged"
    leaf = articulation.leaf_for(posed)
    # The first mounted subsystem whose mount rides a rigged part.
    mounts = [(s, tuple(p))
              for s, p in part_severance._mounted_subsystems(posed)
              if p is not None]
    locked, mount, part = next(
        (s, p, physical_parents.part_for_property(
            leaf, physical_parents.property_of(s), p))
        for s, p in mounts
        if physical_parents.part_for_property(
            leaf, physical_parents.property_of(s), p) in parts)
    probe = bare = None
    seen = {"non_ship_phaser": 0, "non_ship_tractor": 0, "posed_lock": 0,
            "bare": 0}
    frames = []
    for k in range(EDGE_FRAMES):
        if k == NON_SHIP.start:
            probe = App.DamageableObject_Create("RenderGoldenProbe")
            assert type(probe) is DamageableObject
            assert not isinstance(probe, ShipClass)
            p = shooter.GetWorldLocation()
            f = shooter.GetWorldRotation().GetCol(1)
            sc.set.AddObjectToSet(probe, "RenderGoldenProbe")
            probe.SetTranslateXYZ(p.x + 5.0 * f.x, p.y + 5.0 * f.y,
                                  p.z + 5.0 * f.z)
            tb, ph = shooter.GetTractorBeamSystem(), shooter.GetPhaserSystem()
            tb.TurnOn()
            tb.StartFiring(probe, None)
            ph.TurnOn()
            ph.SetSingleFire(0)
            ph.StartFiring(probe)
        elif k == NON_SHIP.stop:
            shooter.GetTractorBeamSystem().StopFiring()
            shooter.GetPhaserSystem().StopFiring()
            sc.set.RemoveObjectFromSet("RenderGoldenProbe")
        if k == POSE_AT:
            articulation.force_part_pose(
                posed, part,
                part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0))
            assert art_members.live_part(
                posed, None, mount, True,
                physical_parents.property_of(locked)) == part, \
                "premise: the locked mount rides the posed part"
            sc.face(poser, posed)
            poser.SetTarget(posed)
            poser.SetTargetSubsystem(locked)
            ph = poser.GetPhaserSystem()
            ph.TurnOn()
            ph.SetSingleFire(0)
            ph.StartFiring(posed)
        if k == BARE_FROM:
            here = ts.player.GetWorldLocation()
            bare = TorpedoScene._launch(projectiles.Torpedo(), "Bare",
                                        (here.x, here.y, here.z + 30.0),
                                        (0.0, 0.0, 0.0), sc.set)
            # No Create*Model ran: the default record (Torpedo.__init__).
            assert bare._core_texture == "" and bare._core_color is None
            ans.hold("the bare record", bare.__dict__.get("_vis_native"))
        ts.advance()
        if k in NON_SHIP:
            seen["non_ship_phaser"] += bool(
                _lit_at(shooter.GetPhaserSystem(), probe))
            seen["non_ship_tractor"] += bool(
                _lit_at(shooter.GetTractorBeamSystem(), probe))
        if k == LATE_BUMP:
            assert not posed.IsDead()
            assert _lit_at(poser.GetPhaserSystem(), posed), \
                "premise: the firer's phasers are lit at the posed ship"
            assert poser.GetTargetSubsystem() is locked
            assert part in articulation.posed_part_names(posed)
            # The drawn aim point is the POSED mount, not the rest point
            # (THE MOUNT's production binding).
            at = _h.subsystem_world_position(locked, None)
            rest = TorpedoScene._rest_mount(posed, mount)
            assert (at.x, at.y, at.z) != rest, \
                "premise: the pose moves the locked mount"
            seen["posed_lock"] += 1
            _h.part_bump_gen()
        if k >= BARE_FROM:
            seen["bare"] += bare in projectiles._active
        f = golden_beam_frame(list(iter_ships()), ts.ship_instances)
        f.update((key, v) for key, v in golden_torpedo_frame(ts).items()
                 if key in ("torps", "lights"))
        frames.append(f)
    assert seen == {"non_ship_phaser": len(NON_SHIP),
                    "non_ship_tractor": len(NON_SHIP), "posed_lock": 1,
                    "bare": EDGE_FRAMES - BARE_FROM}, seen
    return frames


def _check_edge_frames(ts):
    nc.reset_torpedo_feed_counts()
    nc.reset_beam_feed_counts()
    frames = _edge_frames(ts)
    _record_or_check("edge_cases", frames)
    # Every frame built natively, nothing skipped.
    assert nc.beam_feed_counts()["native"] == EDGE_FRAMES
    assert nc.torpedo_feed_counts()["native"] == EDGE_FRAMES
    assert _no_skips(), (nc.beam_feed_counts(), nc.torpedo_feed_counts())


def test_edge_cases_match_the_golden(edge_scene):
    _check_edge_frames(edge_scene)
