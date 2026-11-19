"""The bit-exact differential of the native render feed's cloak and
running-light items (native App layer, Stage 2, Task 4; spec docs/
superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md §4).

``run(scene, frames)`` runs ONE world in lockstep: both items only read the
world (their outputs are renderer calls and hull_visibility reasons), so
per frame the scene's beat moves the world, then

* the NATIVE arm runs ``host_loop._push_cloak_refraction`` and
  ``_push_running_lights`` as the host frame calls them (the cloak item's
  fractions handed to the running lights), then
* the REFERENCE arm runs the frozen oracle
  (tests/helpers/render_feed_oracle.push_cloak_refraction, then
  push_running_lights),

each on a fresh recording renderer and a fresh hull_visibility frame. It
compares, bitwise (floats by ``float.hex``), every renderer call in order
and the hull_visibility reasons each arm left. It returns the first
difference as a string, or None.

Each frame it also checks the native arm actually ran natively: every ship
the native arm sent through an item is counted native
(``native_render_feed.counts()``), unless the scene expects Python ships.

NATIVE FIRST (every loop here: run, run_ships, run_emitters). The native
arm runs before the oracle each frame, so nothing the oracle reads (a lazy
push such as part_severance.detached_parts' first call, which re-pushes the
pose table) can repair the native state it is compared against. Running the
oracle first once hid a real table-order bug (Task 7).
"""
from __future__ import annotations

import collections
import contextlib

import App

from engine import host_loop, hull_visibility
from engine.appc import native_render_feed
from tests.helpers import render_feed_oracle as oracle

DT = 1.0 / 60.0


class Scene:
    """`session` is a host-loop-shaped session (ship_instances,
    ship_running_lights, ship_running_light_specs, scope_hidden); `player`
    the player ship or None; `beat(frame)` moves the world before the
    frame; `hides(frame)` records the frame's other hull_visibility reasons
    (warp, bridge, spv), run in both arms after their begin_frame;
    `t0` the game time of frame 0."""

    def __init__(self, session, player=None, beat=None, hides=None,
                 t0=100.0, preview_iids=()):
        self.session = session
        self.player = player
        self.beat = beat
        self.hides = hides
        self.t0 = t0
        self.preview_iids = tuple(preview_iids)


class Recorder:
    """The renderer surface both items call, recorded in order."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("set_"):
            return lambda *a: self.calls.append((name, _enc(a)))
        raise AttributeError(name)


# Iids by label, never by repr or order: production iids are
# `_dauntless_host.InstanceId` VALUES (equal and hashed by index and
# generation, no ordering; native/src/host/instance_id_type.h), so a fresh
# object naming the same instance gets the same label. run() names each by
# its ship's GetName(); an object it cannot name encodes as "?".
_iid_labels: dict = {}


def iid_labels(ship_instances):
    """{iid: ship name} for `ship_instances` {ship: iid}, keyed by the
    iid's value (int iids are encoded as ints, never labelled)."""
    return {iid: ship.GetName() for ship, iid in ship_instances.items()
            if not isinstance(iid, int)}


def _label(labels, v):
    try:
        return labels.get(v, "?")
    except TypeError:   # unhashable: not an iid
        return "?"


def _label_iids(session):
    _iid_labels.clear()
    _iid_labels.update(iid_labels(session.ship_instances))


def _enc(v):
    if not isinstance(v, (bool, int, float, list, tuple, set, frozenset,
                          str)) and v is not None:
        return ("iid", _label(_iid_labels, v))
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, float):
        return ("f", v.hex())
    if isinstance(v, int):
        return ("i", v)
    if isinstance(v, (list, tuple)):
        return tuple(_enc(x) for x in v)
    if isinstance(v, (set, frozenset)):
        return ("set", tuple(sorted(_enc(x) for x in v)))
    return ("r", repr(v))


@contextlib.contextmanager
def _game_time(t):
    um = App.g_kUtopiaModule
    had = "GetGameTime" in um.__dict__
    old = um.__dict__.get("GetGameTime")
    um.GetGameTime = lambda: t
    try:
        yield
    finally:
        if had:
            um.GetGameTime = old
        else:
            del um.GetGameTime


def _reasons():
    return tuple(sorted((_enc(iid), tuple(sorted(rs)))
                        for iid, rs in hull_visibility._reasons.items()))


def _arm(scene, frame, native):
    r = Recorder()
    hull_visibility.begin_frame()
    if scene.hides is not None:
        scene.hides(frame)
    if native:
        fracs = host_loop._push_cloak_refraction(r, scene.session,
                                                 scene.player)
        host_loop._push_running_lights(r, scene.session,
                                       preview_iids=scene.preview_iids,
                                       cloak_fracs=fracs)
    else:
        oracle.push_cloak_refraction(r, scene.session, scene.player)
        oracle.push_running_lights(r, scene.session,
                                   preview_iids=scene.preview_iids)
    return r.calls, _reasons()


def run(scene, frames, expect_python=0):
    """None, or the first difference. `expect_python`: how many (ship,
    item) visits per frame the scene expects on the Python path."""
    for frame in range(frames):
        if scene.beat is not None:
            scene.beat(frame)
        _label_iids(scene.session)
        with _game_time(scene.t0 + frame * DT):
            # The production arm first (see NATIVE FIRST above).
            native_render_feed.reset_counts()
            got = _arm(scene, frame, native=True)
            ref = _arm(scene, frame, native=False)
        if ref != got:
            return _first_difference(frame, ref, got)
        c = native_render_feed.counts()
        py = c["cloak"]["python_ships"] + c["running_lights"]["python_ships"]
        nat = c["cloak"]["native_ships"] + c["running_lights"]["native_ships"]
        if py != expect_python:
            return "frame %d: %d Python visits, expected %d (%r)" % (
                frame, py, expect_python, c)
        if nat == 0:
            return "frame %d: no ship ran natively (%r)" % (frame, c)
    return None


def _first_difference(frame, ref, got):
    rc, rr = ref
    gc, gr = got
    if rr != gr:
        return "frame %d: hull reasons differ\n  ref %r\n  got %r" % (
            frame, rr, gr)
    for i, (a, b) in enumerate(zip(rc, gc)):
        if a != b:
            return "frame %d call %d differs\n  ref %r\n  got %r" % (
                frame, i, a, b)
    return "frame %d: call counts differ (%d vs %d)\n  ref %r\n  got %r" % (
        frame, len(rc), len(gc), rc, gc)


# ── Item A: the ship render feed (Task 5) ───────────────────────────────────
#
# ``run_ships(scene, frames)``: the item keeps a "last pushed" cache per
# render instance, so each arm keeps its OWN session caches (two
# ShipSessions over one ship_instances table) across the whole run, and the
# native arm's native cache lives in C++. Per frame, after the scene's beat:
#
# * the NATIVE arm runs host_loop._set_player_interp_mode (the frame's
#   pre-sync call) and host_loop._sync_instance_transforms; then
# * the REFERENCE arm runs the oracle's pre-sync player mode
#   (oracle.set_interp_mode, as the frame calls host_loop._set_interp_mode
#   before the sync) and oracle.sync_instance_transforms.
#
# Glow controllers (item B, Task 6) ride along: `add_glow` gives the native
# session a real ShipGlowController and the reference session the frozen
# oracle's over the same regions; their pushes are compared per instance in
# a list of their own (_encode_ops).
#
# Every push is recorded per render instance, in order: the renderer's
# set_emissive_scale and the host_io seams (set_instance_sim_source,
# interp_snap, interp_track, interp_set_live) for Python-path ships, and the
# native binding's own record of what it applied (native_render_feed's
# _op_log) for native ships. The per-instance sequences, the warp hides,
# session.warp_hidden_iids and the transform buffer's tracked set are
# compared bitwise. The iids are real render instances (the native arm
# applies to them); the reference arm only records.

from engine import host_io  # noqa: E402
from engine.core.native_transform_buffer import NativeTransformBuffer  # noqa: E402


class ShipSession:
    """The session fields _sync_instance_transforms reads and writes."""

    def __init__(self, ship_instances):
        self.ship_instances = ship_instances
        self.ship_glow_controllers = {}
        self.emissive_scales = {}
        self.sim_sources = {}
        self.interp_modes = {}
        self.warp_hidden_iids = set()
        self.planet_instances = {}
        self.planet_natural_scale = {}
        self.celestial_instances = {}


class ShipScene:
    """`ship_instances` {ship: InstanceId}; `player` the player ship or
    None; `beat(frame)` moves the world before the frame;
    `interpolated(frame)` the frame's player_is_interpolated (None: never
    set, the manually flown player); `hd_boost` the hull-discharge boost
    (None: no driver); `python_iids` what the caller sends to Python (the
    SPV's previewed player); `throttle(frame)` the player's impulse notch
    (None: no player control); `t0` the game time of frame 0.

    Glow controllers (item B, Task 6) are added with `add_glow`: a real
    ShipGlowController in the native session, registered on the real
    instance, and the frozen oracle's controller over the same regions in
    the reference session."""

    def __init__(self, ship_instances, player=None, beat=None,
                 interpolated=None, hd_boost=None, model_scale=0.5,
                 python_iids=(), throttle=None, t0=1.0):
        self.ship_instances = ship_instances
        # The player's impulse notch a frame (None: no player control) and
        # the game time of frame 0 (the glow controller ages on it).
        self.throttle = throttle
        self.t0 = t0
        self.player = player
        self.beat = beat
        self.interpolated = interpolated
        self.hd_boost = hd_boost
        self.model_scale = model_scale
        self.python_iids = frozenset(python_iids)
        self.ref = ShipSession(ship_instances)
        self.nat = ShipSession(ship_instances)
        self.ref_buf = NativeTransformBuffer()
        self.nat_buf = NativeTransformBuffer()


def _key(iid):
    return (iid.index, iid.generation) if hasattr(iid, "generation") else iid


class _ShipRecorder(Recorder):
    def __init__(self, log, lightning):
        super().__init__()
        self._log = log
        self._lightning = lightning

    def nebula_lightning_enabled(self):
        return self._lightning

    def set_emissive_scale(self, iid, scale):
        self._log.append(("emissive", iid, scale))

    # The glow controller's three pushes (engine.renderer's signatures).
    def set_glow_region_dim(self, iid, idx, dim, etime, flick):
        self._log.append(("glow_dim", iid, idx, dim, etime, flick))

    def set_glow_region_impulse(self, iid, idx, start, target, t0, powered,
                                axis=(0.0, 0.0, 0.0)):
        self._log.append(("glow_impulse", iid, idx, start, target, t0,
                          powered, tuple(axis)))

    def set_glow_region_gain(self, iid, idx, gain, axis=(0.0, 0.0, 0.0)):
        self._log.append(("glow_gain", iid, idx, gain, tuple(axis)))


class _Boost:
    def __init__(self, v):
        self._v = v

    def emissive_boost(self):
        return self._v


@contextlib.contextmanager
def _seams(log):
    """Record the host_io seams the Python body calls into `log`."""
    def sim_source(iid, i, g, s, off):
        log.append(("sim_source", iid, i, g, s, tuple(off)))
        return True

    def track(iid, track_, compose):
        log.append(("track", iid, bool(compose)) if track_
                   else ("untrack", iid))

    patch = {
        "set_instance_sim_source": sim_source,
        "interp_snap": lambda iid: log.append(("snap", iid)),
        "interp_set_live": lambda iid, live: log.append(
            ("live", iid, bool(live))),
        "interp_track": track,
        "interp_compose": lambda alpha: None,
    }
    old = {n: getattr(host_io, n) for n in patch}
    for n, f in patch.items():
        setattr(host_io, n, f)
    try:
        yield
    finally:
        for n, f in old.items():
            setattr(host_io, n, f)


def _encode_ops(log):
    """{iid key: [op, ...]} with floats as float.hex. The glow controller's
    ops go to their own list, {(iid key, "glow"): [op, ...]}: the item runs
    at its own point in the frame, so only its per-instance order counts."""
    out = {}
    for op in log:
        kind, iid = op[0], op[1]
        rest = []
        for v in op[2:]:
            if isinstance(v, bool):
                rest.append(v)
            elif isinstance(v, float):
                rest.append(v.hex())
            elif isinstance(v, tuple):
                rest.append(tuple(x.hex() for x in v))
            else:
                rest.append(v)
        k = (_key(iid), "glow") if kind.startswith("glow_") else _key(iid)
        out.setdefault(k, []).append((kind,) + tuple(rest))
    return out


class _Control:
    def __init__(self, level):
        self.impulse_level = level


def add_glow(scene, ship, regions_of):
    """A glow controller for `ship`: the production ShipGlowController
    (registered on the real instance through engine.renderer, its regions
    from `regions_of(sub)`) in the native session, and the frozen oracle's
    over the same regions in the reference session. Returns the live one."""
    from engine import renderer
    from engine.appc.subsystem_glow import ShipGlowController
    from tests.helpers import render_feed_oracle as orc
    iid = scene.ship_instances[ship]
    live = ShipGlowController(renderer, iid, ship, regions_of=regions_of)
    scene.nat.ship_glow_controllers[iid] = live
    scene.ref.ship_glow_controllers[iid] = orc.GlowController.from_live(live)
    return live


def _ship_arm(scene, frame, native):
    from engine import host_loop
    from tests.helpers import render_feed_oracle as orc
    log = []
    r = _ShipRecorder(log, scene.hd_boost is not None)
    sess = scene.nat if native else scene.ref
    buf = scene.nat_buf if native else scene.ref_buf
    interp = (scene.interpolated(frame) if scene.interpolated is not None
              else None)
    level = scene.throttle(frame) if scene.throttle is not None else None
    control = _Control(level) if level is not None else None
    game_time = scene.t0 + frame * DT
    # Both arms' Python glow pushes reach this frame's recorder.
    for ctrl in sess.ship_glow_controllers.values():
        ctrl._r = r
    player = scene.player
    hull_visibility.begin_frame()
    old_boost = host_loop._hull_discharge
    host_loop._hull_discharge = (_Boost(scene.hd_boost)
                                 if scene.hd_boost is not None else None)
    native_render_feed._op_log = log if native else None
    try:
        with _seams(log):
            piid = sess.ship_instances.get(player)
            if piid is not None:
                if native:
                    host_loop._set_player_interp_mode(
                        sess, buf, player, piid, not interp,
                        python_iids=scene.python_iids)
                else:
                    orc.set_interp_mode(sess, buf, piid, not interp)
            if native:
                host_loop._sync_instance_transforms(
                    r, sess, player, buf, 0.5, game_time, scene.model_scale,
                    player_control=control,
                    player_is_interpolated=interp,
                    python_iids=scene.python_iids)
            else:
                orc.sync_instance_transforms(
                    r, sess, player, buf, 0.5, game_time, scene.model_scale,
                    player_control=control,
                    player_is_interpolated=interp)
    finally:
        host_loop._hull_discharge = old_boost
        native_render_feed._op_log = None
    return (_encode_ops(log), _reasons(),
            tuple(sorted(_key(i) for i in sess.warp_hidden_iids)),
            tuple(sorted(_key(i) for i in buf._tracked)))


def run_ships(scene, frames, expect_python=0, glow_python=0):
    """None, or the first difference. `expect_python`: how many ships a
    frame the scene expects on the item's Python path; `glow_python` the
    same for the glow controller (item B), checked when the scene has
    glow controllers."""
    for frame in range(frames):
        if scene.beat is not None:
            scene.beat(frame)
        # The production arm first (see NATIVE FIRST at the top). The paths
        # stay: the item's caches and the pre-sync player mode follow the
        # ship's last path.
        native_render_feed.reset_counts(keep_paths=True)
        got = _ship_arm(scene, frame, native=True)
        ref = _ship_arm(scene, frame, native=False)
        if ref != got:
            names = ("pushes", "hull reasons", "warp_hidden_iids",
                     "tracked")
            for name, a, b in zip(names, ref, got):
                if a != b:
                    return "frame %d: %s differ\n  ref %r\n  got %r" % (
                        frame, name, a, b)
        c = native_render_feed.counts()["ships"]
        if c["python_ships"] != expect_python:
            return "frame %d: %d Python ships, expected %d (%r)" % (
                frame, c["python_ships"], expect_python, c)
        if c["native_ships"] == 0 and expect_python < len(
                scene.ship_instances):
            return "frame %d: no ship ran natively (%r)" % (frame, c)
        if scene.nat.ship_glow_controllers:
            g = native_render_feed.counts()["glow"]
            if g["python_ships"] != glow_python:
                return "frame %d: %d Python glow ships, expected %d (%r)" % (
                    frame, g["python_ships"], glow_python, g)
            if g["native_ships"] == 0 and glow_python < len(
                    scene.nat.ship_glow_controllers):
                return "frame %d: no glow ran natively (%r)" % (frame, g)
    return None


def ship_pushes(scene, frame):
    """The native arm's pushes of one more frame (no comparison)."""
    return _ship_arm(scene, frame, native=True)[0]


# ── Item E: the subsystem emitter lights (Task 7) ───────────────────────────
#
# ``run_emitters(scene, frames)``: the item keeps no state across frames,
# so per frame, after the scene's beat, at the frame's game time:
#
# * the NATIVE arm runs the production call site,
#   native_combat.torpedo_feed(ship_instances, ship_emitters, player), and
#   takes the emitter list it hands set_dynamic_lights_budgeted;
# * then the REFERENCE arm runs the frozen oracle,
#   oracle.build_emitter_light_render_data(ship_instances, ship_emitters,
#   player) (NATIVE FIRST, at the top).
#
# The two lists are compared bitwise and in order: each light's keys in
# order, floats by float.hex, and its instance_id by value (named by the
# ship whose InstanceId equals it).


class EmitterScene:
    """`ship_instances` {ship: InstanceId}; `ship_emitters` {iid: the
    _build_ship_emitter_cache list}; `player` the player ship or None;
    `beat(frame)` moves the world before the frame; `t0` the game time of
    frame 0."""

    def __init__(self, ship_instances, ship_emitters, player=None,
                 beat=None, t0=10.0):
        self.ship_instances = ship_instances
        self.ship_emitters = ship_emitters
        self.player = player
        self.beat = beat
        self.t0 = t0


def _enc_light(d, labels):
    out = []
    for k, v in d.items():
        if k == "instance_id":
            out.append((k, _label(labels, v)))
        elif isinstance(v, float):
            out.append((k, v.hex()))
        elif isinstance(v, tuple):
            out.append((k, tuple(x.hex() if isinstance(x, float)
                                 else ("?", repr(x)) for x in v)))
        else:
            out.append((k, ("?", repr(v))))
    return tuple(out)


def _emitter_native_arm(scene):
    from engine.appc import native_combat
    got = []
    h = native_combat._h
    real = h.set_dynamic_lights_budgeted

    def spy(emitters, caps):
        got.append(list(emitters))
        return real(emitters, caps)
    h.set_dynamic_lights_budgeted = spy
    try:
        assert native_combat.torpedo_feed(scene.ship_instances,
                                          scene.ship_emitters, scene.player)
    finally:
        h.set_dynamic_lights_budgeted = real
    assert len(got) == 1
    return got[0]


def run_emitters(scene, frames, expect_python=0, lights=None):
    """None, or the first difference. `expect_python`: how many ships a
    frame (of those with emitters) the scene expects on the item's Python
    path (an int, or a callable of the frame). `lights`, a list: each
    frame's native list is appended to it."""
    for frame in range(frames):
        if scene.beat is not None:
            scene.beat(frame)
        labels = iid_labels(scene.ship_instances)
        with _game_time(scene.t0 + frame * DT):
            # The production arm first (see NATIVE FIRST at the top).
            native_render_feed.reset_counts(keep_paths=True)
            got = _emitter_native_arm(scene)
            ref = oracle.build_emitter_light_render_data(
                scene.ship_instances, scene.ship_emitters, scene.player)
        if lights is not None:
            lights.append(got)
        a = [_enc_light(d, labels) for d in ref]
        b = [_enc_light(d, labels) for d in got]
        if a != b:
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    return "frame %d light %d differs\n  ref %r\n  got %r" % (
                        frame, i, x, y)
            return "frame %d: %d lights vs %d\n  ref %r\n  got %r" % (
                frame, len(a), len(b), a, b)
        want = expect_python(frame) if callable(expect_python) \
            else expect_python
        c = native_render_feed.counts()["emitters"]
        with_lights = sum(1 for i in scene.ship_instances.values()
                          if scene.ship_emitters.get(i))
        if c["python_ships"] != want:
            return "frame %d: %d Python emitter ships, expected %d (%r)" % (
                frame, c["python_ships"], want, c)
        if c["native_ships"] != with_lights - want:
            return "frame %d: %d native emitter ships, expected %d (%r)" % (
                frame, c["native_ships"], with_lights - want, c)
    return None


# ── The whole-scene lockstep (Task 8) ───────────────────────────────────────
#
# ``run_lockstep(...)``: every item at once over a real fight (combat_stress
# at 64 ships, tests/integration/test_native_render_feed_differential.py),
# as Stage 1's collision lockstep. ONE world: per frame the beat runs one
# host tick (the test's: GameLoop.tick, then the combat stage as the host
# runs it), then every NATIVE arm at its real host-loop site
# (ships + glow through _sync_instance_transforms, emitters through
# native_combat.torpedo_feed, cloak + running lights through
# _push_cloak_refraction / _push_running_lights), then every oracle arm,
# each pair compared bitwise as the scenes above compare them. The items
# only read the world, so the oracle arms leave nothing for the sim. Then
# the counts: every item ran natively for every ship it served, none took
# the Python path and no path changed.

#: The latest run_lockstep's totals: frames, the roster at the end, the
#: summed per-item counts, and what the scene did: the item A and B push
#: kinds after frame 0 (a Counter) and the emitter lights each frame.
LOCKSTEP = None


class _LockSession:
    """The session fields the cloak and running-light items read."""

    def __init__(self, ship_instances, phases):
        self.ship_instances = ship_instances
        self.ship_running_lights = phases
        self.ship_running_light_specs = {}
        self.scope_hidden = set()


def run_lockstep(ships, player, beat, frames, make_iid, regions_of,
                 specs_of, t0=1.0):
    """None, or the first difference. `ships` the fight's ships (each gets
    a real model-0 render instance from `make_iid`), `player` the player
    ship, `beat(frame)` one host tick, `regions_of(sub)` / `specs_of(sub)`
    each ship's glow regions and emitter specs. A ship that leaves the
    roster (no containing set: destroyed and removed) is forgotten as the
    host loop forgets it (host_loop._forget_render_feed)."""
    global LOCKSTEP
    from engine import host_loop as hl
    instances = {s: make_iid() for s in ships}
    phases = {iid: 37.0 * k + 0.123
              for k, iid in enumerate(instances.values())}
    lock = Scene(_LockSession(instances, phases), player=player, t0=t0)
    ship_scene = ShipScene(instances, player=player, t0=t0)
    for s in ships:
        add_glow(ship_scene, s, regions_of)
    emitters = {instances[s]: hl._build_ship_emitter_cache(
        s, specs_of=specs_of) for s in ships}
    emit = EmitterScene(instances, emitters, player=player, t0=t0)
    totals = {i: {k: 0 for k in native_render_feed._COUNT_KEYS}
              for i in native_render_feed.ITEMS}
    later = collections.Counter()
    lights = []
    for frame in range(frames):
        beat(frame)
        for s in [s for s in instances if s.GetContainingSet() is None]:
            iid = instances.pop(s)
            for sess in (ship_scene.nat, ship_scene.ref):
                sess.ship_glow_controllers.pop(iid, None)
            emitters.pop(iid, None)
            phases.pop(iid, None)
            hl._forget_render_feed(s, iid)
        _label_iids(lock.session)
        labels = iid_labels(instances)
        t = t0 + frame * DT
        # Every native arm first (NATIVE FIRST, at the top of this file).
        native_render_feed.reset_counts(keep_paths=True)
        got_ships = _ship_arm(ship_scene, frame, native=True)
        with _game_time(t):
            got_emit = _emitter_native_arm(emit)
            got_lock = _arm(lock, frame, native=True)
        counts = native_render_feed.counts()
        ref_ships = _ship_arm(ship_scene, frame, native=False)
        with _game_time(t):
            ref_emit = oracle.build_emitter_light_render_data(
                instances, emitters, player)
            ref_lock = _arm(lock, frame, native=False)
        if ref_ships != got_ships:
            for name, a, b in zip(("pushes", "hull reasons",
                                   "warp_hidden_iids", "tracked"),
                                  ref_ships, got_ships):
                if a != b:
                    return "frame %d: ships %s differ\n  ref %r\n  got %r" % (
                        frame, name, a, b)
        a = [_enc_light(d, labels) for d in ref_emit]
        b = [_enc_light(d, labels) for d in got_emit]
        if a != b:
            return "frame %d: emitter lights differ (%d vs %d)\n  ref %r\n" \
                "  got %r" % (frame, len(a), len(b), a, b)
        if ref_lock != got_lock:
            return _first_difference(frame, ref_lock, got_lock)
        n = len(instances)
        lit = sum(1 for i in instances.values() if emitters.get(i))
        want = {"cloak": n, "running_lights": n, "ships": n, "glow": n,
                "emitters": lit}
        for item, c in counts.items():
            if c != {"native_ships": want[item], "python_ships": 0,
                     "path_changes": 0}:
                return "frame %d: %s counts %r, expected %d native" % (
                    frame, item, c, want[item])
            for k, v in c.items():
                totals[item][k] += v
        if frame > 0:
            later.update(op[0] for ops in got_ships[0].values()
                         for op in ops)
        lights.append(len(got_emit))
    LOCKSTEP = {"frames": frames, "roster": len(instances),
                "counts": totals, "later_ops": later, "lights": lights}
    return None
