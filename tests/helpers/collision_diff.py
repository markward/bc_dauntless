"""The bit-exact differential of the native collision step (native App
layer, Stage 1, Task 5; spec docs/superpowers/specs/
2026-11-12-native-app-stage1-collisions-design.md section 5).

``run(build, frames)`` builds one scene twice, fresh, from the same seed, and
runs ``frames`` frames of the collision stage in each arm:

* the REFERENCE arm calls the frozen oracle
  (tests/helpers/collision_oracle.tick_collisions);
* the NATIVE arm calls ``collisions.tick_collisions`` (always the native
  step since the stage closed), and must actually have run it: every frame counted as a native frame by
  ``native_collisions.counts()``.

Per frame it records, bitwise (floats by ``float.hex``):

* every collidable's store position (``GetTranslate``; a chunk's ``_loc``)
  and its ``collision_state.overlay``;
* the frame's ``tick_collisions`` return value;
* every ``App.g_kEventManager.AddEvent`` (type, source, destination, the
  collision points and force when the event has them), in order;
* every ``combat.apply_hit`` call, with all its arguments, in order.

Objects are named by label, never by id or ObjID (a second arm's objects get
other ids): an ObjectClass by ``GetName()``, a debris chunk by its
``_diff_label`` (or, for one spawned during the run, the order it was first
seen). It returns the first difference as a string, or None.

A scene builder is ``build(rng) -> Scene``; it may register event handlers
(the arm clears every broadcast handler before building).

``run_lockstep(build, frames)`` is for a scene two fresh builds cannot
reproduce (combat_stress's fight diverges between two loads by itself): one
world, and per frame both steps on the same saved state, with the events
and damage recorded rather than delivered, compared, then a real native
step. See its docstring for what it cannot show.
"""
from __future__ import annotations

import contextlib
import random

import App

from engine.appc import collision_state, collisions, native_collisions
from engine.appc.math import TGPoint3

DT = 1.0 / 60.0
SEED = 20261112


class Scene:
    """What a builder returns. `objects` is informational (the record walks
    the live roster); `beat(frame)` runs before each frame's collision stage
    (scripted motion, a mid-run change); `boundary` runs the combat tick
    boundary after each frame (a lethal hit's death check), as the host's
    frame does."""

    def __init__(self, objects=(), beat=None, ship_instances=None,
                 boundary=True, expect_python_frames=0, expect_asks=0):
        self.objects = list(objects)
        self.beat = beat
        self.ship_instances = ship_instances
        self.boundary = boundary
        self.expect_python_frames = expect_python_frames
        self.expect_asks = expect_asks


# ── Encoding ─────────────────────────────────────────────────────────────────

def _hx(v):
    return float(v).hex()


class _Labels:
    def __init__(self):
        self.spawned = {}
        self.keep = []

    def __call__(self, obj):
        if obj is None:
            return None
        d = getattr(obj, "__dict__", None) or {}
        lab = d.get("_diff_label")
        if lab is not None:
            return lab
        from engine.appc.debris_chunk import DebrisChunk
        if isinstance(obj, DebrisChunk):
            key = id(obj)
            if key not in self.spawned:
                self.spawned[key] = "spawned-chunk-%d" % len(self.spawned)
                d["_diff_label"] = self.spawned[key]
                self.keep.append(obj)
            return self.spawned[key]
        from engine.appc.planet import Planet
        from engine.appc.ships import ShipClass
        if isinstance(obj, (ShipClass, Planet)):
            return "obj:" + str(obj.GetName())
        # Anything else (a torpedo: "Torpedo N" counts process-wide) by the
        # order this arm first named it.
        key = id(obj)
        if key not in self.spawned:
            self.spawned[key] = "%s#%d" % (type(obj).__name__,
                                           len(self.spawned))
            self.keep.append(obj)      # its id is never reused this arm
        return self.spawned[key]


def _enc(v, label):
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return ("int", v)
    if isinstance(v, float):
        return ("f", _hx(v))
    if isinstance(v, TGPoint3):
        return ("P", _hx(v.x), _hx(v.y), _hx(v.z))
    if isinstance(v, (tuple, list)):
        return tuple(_enc(x, label) for x in v)
    return ("O", label(v))


# ── One arm ──────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _patched(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


def fresh_world() -> None:
    """What one arm must not inherit from the other: sets, broadcast
    handlers, live chunks and everything else in flight, the collision
    store, the game clock, every RNG.

    The previous world's sets are DELETED, as a mission swap and
    tests/helpers/fresh_world._fresh_world delete them (DeleteAllSets
    releases every object's id, AI tree and native row), the mission-scoped
    module state is forgotten (host_loop.reset_mission_state), and what that
    released is collected now, before this arm builds objects with the same
    names (an SDK condition's __del__ looks its ship up by name). Dropping
    the sets only (`_sets.clear()`) kept the first arm's world alive in the
    id registry through the second."""
    import gc
    from engine import host_loop
    from engine.appc import debris_chunk, native_combat
    from tests.helpers import headless_mission
    from tests.helpers.k1_fight import _seed_every_rng
    App.g_kSetManager.DeleteAllSets()
    host_loop.reset_mission_state(None)
    gc.collect()
    App.g_kEventManager.RemoveAllBroadcastHandlers(methods=False)
    debris_chunk.clear(False)
    headless_mission.clear_in_flight()
    native_combat.drain(boundary=True)
    collision_state.clear()
    App.g_kTimerManager._time = 0.0
    _seed_every_rng(SEED)


def _record_state(label):
    from tests.helpers import collision_oracle
    rows = []
    for o in collision_oracle.iter_collidables():
        try:
            p = o.GetTranslate()
            pos = (_hx(p.x), _hx(p.y), _hx(p.z))
        except Exception as e:      # a deleted object's freed slot
            pos = ("raised", type(e).__name__)
        cv = collision_state.overlay(o)
        ov = None if cv is None else (_hx(cv.x), _hx(cv.y), _hx(cv.z))
        rows.append((label(o), pos, ov))
    return rows


def _arm(build, frames, dt, native, fresh=True):
    from engine.appc import combat, effect_queue
    from tests.helpers import collision_oracle
    label = _Labels()
    log = []
    frame_no = [0]

    def add_event(evt, _orig=App.g_kEventManager.AddEvent):
        cls = type(evt)
        pts = force = None
        if getattr(cls, "GetNumPoints", None) is not None:
            pts = tuple(_enc(evt.GetPoint(i), label)
                        for i in range(evt.GetNumPoints()))
        if getattr(cls, "GetCollisionForce", None) is not None:
            force = _enc(evt.GetCollisionForce(), label)
        log.append(("event", frame_no[0], evt.GetEventType(),
                    label(evt.GetSource()), label(evt.GetDestination()),
                    pts, force))
        return _orig(evt)

    def apply_hit(*args, _orig=combat.apply_hit, **kw):
        log.append(("apply_hit", frame_no[0], _enc(args, label),
                    tuple(sorted((k, _enc(v, label)) for k, v in kw.items()))))
        return _orig(*args, **kw)

    if fresh:
        fresh_world()
    rng = random.Random(SEED)
    scene = build(rng)
    native_collisions.reset_counts()
    rows = []
    with _patched(App.g_kEventManager, "AddEvent", add_event), \
            _patched(combat, "apply_hit", apply_hit):
        for f in range(frames):
            frame_no[0] = f
            if scene.beat is not None:
                scene.beat(f)
            if native:
                hits = collisions.tick_collisions(
                    dt, ship_instances=scene.ship_instances)
            else:
                hits = collision_oracle.tick_collisions(
                    dt, ship_instances=scene.ship_instances)
            hits = [(label(a), label(b), _enc(c, label), _enc(v, label))
                    for a, b, c, v in hits]
            if scene.boundary:
                effect_queue.boundary()
            rows.append((f, _record_state(label), hits))
    return rows, log, native_collisions.counts(), scene


def _first_difference(ref, nat):
    (r_rows, r_log, _rc, _rs), (n_rows, n_log, _nc, _ns) = ref, nat
    for i in range(max(len(r_log), len(n_log))):
        a = r_log[i] if i < len(r_log) else None
        b = n_log[i] if i < len(n_log) else None
        if a != b:
            return ("call %d differs (frame %s):\n  oracle %r\n  native %r"
                    % (i, (a or b)[1], a, b))
    for (f, a_state, a_hits), (_f, b_state, b_hits) in zip(r_rows, n_rows):
        if a_hits != b_hits:
            return "frame %d hits differ:\n  oracle %r\n  native %r" % (
                f, a_hits, b_hits)
        if a_state != b_state:
            for x, y in zip(a_state, b_state):
                if x != y:
                    return ("frame %d state differs:\n  oracle %r\n"
                            "  native %r" % (f, x, y))
            return "frame %d roster differs:\n  oracle %r\n  native %r" % (
                f, [x[0] for x in a_state], [y[0] for y in b_state])
    if len(r_rows) != len(n_rows):
        return "frame counts differ: %d vs %d" % (len(r_rows), len(n_rows))
    return None


#: The two arms of the latest run: (oracle, native), each
#: (rows, log, native counts, scene). Tests read it to assert their scene
#: did what it is for (a contact happened, an ASK was taken).
LAST = None


def run(build, frames=60, dt=DT, fresh=True):
    """Both arms of `build` for `frames` frames; the first difference, or
    None. Also None-or-message checks that the native arm really ran the
    native step every frame (scene.expect_python_frames of them may run the
    whole-frame Python fallback)."""
    global LAST
    ref = _arm(build, frames, dt, native=False, fresh=fresh)
    nat = _arm(build, frames, dt, native=True, fresh=fresh)
    LAST = (ref, nat)
    counts = nat[2]
    expect_py = nat[3].expect_python_frames
    if counts.get("python_frames", 0) != expect_py:
        return "native arm ran %r whole-frame Python fallbacks (expected %d): %r" % (
            counts.get("python_frames"), expect_py, counts)
    if counts.get("native_frames", 0) != frames - expect_py:
        return "native arm ran the native step on %r of %d frames: %r" % (
            counts.get("native_frames"), frames, counts)
    if counts.get("asks", 0) != nat[3].expect_asks:
        return ("native arm handed back %r pairs to Python (expected %d): "
                "an ASK resolves with the oracle's own code, so a scene "
                "that asks unexpectedly compares Python with itself: %r" % (
                    counts.get("asks"), nat[3].expect_asks, counts))
    return _first_difference(ref, nat)


def calls(kind: str) -> list:
    """The oracle arm's logged calls of `kind` ("apply_hit" or "event") in
    the latest run (both arms agree when run() returned None)."""
    return [row for row in LAST[0][1] if row[0] == kind]


def native_counts() -> dict:
    """The native arm's native_collisions.counts() in the latest run."""
    return LAST[1][2]


# ── Lockstep: one world, both steps per frame ────────────────────────────────

def _save_state():
    """What the collision stage itself writes: every collidable's position
    and overlay (with apply_hit and AddEvent stubbed, nothing else)."""
    from tests.helpers import collision_oracle
    from engine.appc.debris_chunk import DebrisChunk
    saved = []
    for o in collision_oracle.iter_collidables():
        p = o._loc if isinstance(o, DebrisChunk) else o.GetTranslate()
        cv = collision_state.overlay(o)
        saved.append((o, (p.x, p.y, p.z),
                      None if cv is None else (cv.x, cv.y, cv.z)))
    return saved


def _restore_state(saved) -> None:
    from engine.appc.debris_chunk import DebrisChunk
    for o, p, cv in saved:
        if isinstance(o, DebrisChunk):
            o._loc = TGPoint3(*p)
        else:
            o.SetTranslateXYZ(*p)
        collision_state.set_overlay(o, None if cv is None else TGPoint3(*cv))


def _stubbed(step, label, frame):
    """Run `step` with AddEvent and apply_hit RECORDED ONLY (no dispatch, no
    damage), so the step's own writes are all it does; returns (calls,
    hits, state after)."""
    from engine.appc import combat
    log = []

    def add_event(evt):
        cls = type(evt)
        pts = force = None
        if getattr(cls, "GetNumPoints", None) is not None:
            pts = tuple(_enc(evt.GetPoint(i), label)
                        for i in range(evt.GetNumPoints()))
        if getattr(cls, "GetCollisionForce", None) is not None:
            force = _enc(evt.GetCollisionForce(), label)
        log.append(("event", frame, evt.GetEventType(),
                    label(evt.GetSource()), label(evt.GetDestination()),
                    pts, force))

    def apply_hit(*args, **kw):
        log.append(("apply_hit", frame, _enc(args, label),
                    tuple(sorted((k, _enc(v, label)) for k, v in kw.items()))))

    with _patched(App.g_kEventManager, "AddEvent", add_event), \
            _patched(combat, "apply_hit", apply_hit):
        hits = step()
    hits = [(label(a), label(b), _enc(c, label), _enc(v, label))
            for a, b, c, v in hits]
    return log, hits, _record_state(label)


#: The latest run_lockstep's totals: frames, contacts (apply_hit calls the
#: oracle made), native counts.
LOCKSTEP = None


def run_lockstep(build, frames, dt=DT):
    """ONE world, both steps every frame, for a scene two loads cannot
    reproduce (combat_stress: two fresh loads of the fight diverge on their
    own, oracle against oracle, independent of collisions). Per frame, after
    the beat: the state the stage writes is saved; the oracle runs with
    AddEvent and apply_hit recorded but not delivered; the state is
    restored; the native step runs the same way; the two runs' calls, hits
    and resulting positions and overlays must be bitwise equal. Then the
    state is restored once more and the native step runs FOR REAL (events
    delivered, damage applied), so the world goes on as the game's would.
    What it cannot show (a handler's change seen by a later pair) the
    two-arm scenes do. Returns the first difference, or None."""
    global LOCKSTEP
    from engine.appc import effect_queue
    from tests.helpers import collision_oracle
    fresh_world()
    scene = build(random.Random(SEED))
    label = _Labels()
    native_collisions.reset_counts()
    si = scene.ship_instances
    contacts = 0
    for f in range(frames):
        if scene.beat is not None:
            scene.beat(f)
        saved = _save_state()
        ref = _stubbed(
            lambda: collision_oracle.tick_collisions(dt, ship_instances=si),
            label, f)
        _restore_state(saved)
        nat = _stubbed(
            lambda: collisions.tick_collisions(dt, ship_instances=si),
            label, f)
        if ref != nat:
            for kind, a, b in zip(("calls", "hits", "state"), ref, nat):
                if a != b:
                    return ("frame %d %s differ:\n  oracle %r\n  native %r"
                            % (f, kind, a, b))
        contacts += sum(1 for row in ref[0] if row[0] == "apply_hit")
        _restore_state(saved)
        collisions.tick_collisions(dt, ship_instances=si)
        if scene.boundary:
            effect_queue.boundary()
    counts = native_collisions.counts()
    LOCKSTEP = {"frames": frames, "contacts": contacts, "counts": counts}
    # Two native steps a frame (the compared one and the real one), every
    # one native: without this the run could be the oracle against itself.
    if counts.get("asks", 0) != 0:
        return ("lockstep: %r pairs went back to Python (ASK): %r"
                % (counts.get("asks"), counts))
    if counts.get("python_frames", 0) != 0 or \
            counts.get("native_frames", 0) != 2 * frames:
        return ("lockstep: the native step ran %r of %d times natively, "
                "%r whole-frame Python fallbacks: %r" % (
                    counts.get("native_frames"), 2 * frames,
                    counts.get("python_frames"), counts))
    return None


# ── Contract vectors (native App layer Stage 11+12, Task 0, R2) ─────────────
#
# ``tests/fixtures/collision_vectors.json.gz`` (spec docs/superpowers/specs/
# 2026-11-20-native-app-stage11-12-design.md §6 and §9 R2): today's
# collision stage over the scenes of the native differential (tests/
# integration/test_native_collisions_differential.py, copied below: that
# file also boots combat_stress, so it is not imported) and the directed
# ones §9 R2 names (a planet impact, chunk-chunk, disabled masks, a handler
# lowering a later pair's shields mid-walk, a handler removing a member
# mid-walk). ONE arm, the production step (collisions.tick_collisions), on a
# fresh world (fresh_world()) seeded as run() seeds it. Per frame
# (:func:`record`), in call order: every ``collisions._emit_*`` call (spied
# BY NAME: the walk looks each up at its call, and C4's native walk calls
# them back the same way), every ``AddEvent`` post (type, source,
# destination, points, force), every ``combat.apply_hit`` call's normalised
# arguments (:func:`observe_damage`, the one function C4 retargets); then
# the frame's hits; then every collidable's position (a
# chunk's ``_loc``) and overlay after the frame. At the end, the
# ``native_collisions`` counts and refusals. Objects by label in first-seen
# order (the roster walk; ``O<n>``, chunks ``C<n>``), with a names header;
# floats by ``float.hex()``. Recorded by
# ``python -m tests.helpers.collision_diff --record``; a moved vector is
# BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.

VECTOR_FORMAT = 1
EMITS = ("_emit_planet_collision", "_emit_cloaked_collision",
         "_emit_object_collision")


class _VLabels:
    """First-seen labels: ``O<n>`` for a set member, ``C<n>`` for a debris
    chunk, ``<Type>#<n>`` for anything else; held strongly (an id() is
    never reused under a label)."""

    def __init__(self):
        self.by_id = {}
        self.held = []
        self.names = {}
        self.n = {}

    def __call__(self, obj):
        if obj is None:
            return None
        got = self.by_id.get(id(obj))
        if got is not None:
            return got
        from engine.appc.debris_chunk import DebrisChunk
        from engine.appc.objects import ObjectClass
        if isinstance(obj, DebrisChunk):
            prefix = "C"
        elif isinstance(obj, ObjectClass):
            prefix = "O"
        else:
            prefix = type(obj).__name__ + "#"
        k = self.n.get(prefix, 0)
        self.n[prefix] = k + 1
        label = "%s%d" % (prefix, k)
        self.by_id[id(obj)] = label
        self.held.append(obj)
        if prefix == "O":
            self.names[label] = str(obj.GetName())
        return label


def _venc(v, label):
    if v is None or isinstance(v, (bool, str)):
        return v
    from engine.core.tracked_instances import TrackedInstances
    if isinstance(v, TrackedInstances):
        return "ship_instances-map"     # the scene's map, one per scene
    import _dauntless_host as _h
    if isinstance(v, _h.InstanceId):
        return ["iid", label(v)]
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return ["f", v.hex()]
    if isinstance(v, TGPoint3):
        return ["pt", _hx(v.x), _hx(v.y), _hx(v.z)]
    if isinstance(v, (tuple, list)):
        return [_venc(x, label) for x in v]
    if isinstance(v, dict):
        return [[_venc(k, label), _venc(x, label)] for k, x in v.items()]
    return label(v)


def _vstate(label):
    from tests.helpers import collision_oracle
    rows = []
    for o in collision_oracle.iter_collidables():
        try:
            p = o.GetTranslate()
            pos = [_hx(p.x), _hx(p.y), _hx(p.z)]
        except Exception as e:      # a deleted object's freed slot
            pos = ["raised", type(e).__name__]
        ov = collision_state.overlay(o)
        rows.append([label(o), pos, None if ov is None else
                     [_hx(ov.x), _hx(ov.y), _hx(ov.z)]])
    return rows


def observe_damage(mp, calls, label):
    """THE collision damage observer (spec §9 R2): every damage entry the
    walk makes, as ``["apply_hit", args, sorted kwargs]`` rows in the
    frame's call stream, normalised. Today that is ``combat.apply_hit``
    (``native_collisions._impact`` / ``_grind`` import it by name at each
    call). The task that moves the walk's damage into C (C4) retargets
    exactly this function to the native entry's readback, producing the
    same rows."""
    from engine.appc import combat
    real = combat.apply_hit

    def apply_hit(*args, **kw):
        calls.append(["apply_hit", _venc(list(args), label),
                      [[k, _venc(kw[k], label)] for k in sorted(kw)]])
        return real(*args, **kw)
    mp.setattr(combat, "apply_hit", apply_hit)


#: The production steps :func:`drive_frame` mirrors, in order (review I4):
#: (module, function, the production line's text, the driver's line's
#: text); ``tests/unit/test_contract_frame_drivers.py`` checks both orders.
#: At ``e9bf60e76``: host_loop.py:11308 the chunks' tick (the chunk scenes'
#: beat runs it, so it is not in the driver), :11316 the collision stage,
#: :11339 the frame-end effect boundary. NOT mirrored: the ticks (the
#: beat moves the world), hull_breakup's drain, rock_vfx and the scenery
#: and minor contacts between the collisions and the boundary.
PRODUCTION_STEPS = (
    ("engine.host_loop", "_run_frame_sim",
     "collisions.tick_collisions(", "collisions.tick_collisions("),
    ("engine.host_loop", "_run_frame_sim",
     "_effect_queue.boundary()", "effect_queue.boundary()"),
)
#: What the production steps nest: the stage is the native walk.
NESTED_STEPS = (
    ("engine.appc.collisions", "tick_collisions",
     "native_collisions.tick(dt, ship_instances)"),
)


def drive_frame(scene, f, dt, calls, label):
    """THE frame driver (review I4): the scene's beat, then the frame's
    steps in the order :data:`PRODUCTION_STEPS` lists (guarded against
    production); the frame's row. `calls` is the frame's call stream (the
    spies append to it)."""
    from engine.appc import effect_queue
    del calls[:]
    if scene.beat is not None:
        scene.beat(f)
    hits = collisions.tick_collisions(dt, ship_instances=scene.ship_instances)
    hits = [_venc(list(h), label) for h in hits]
    frame_calls = list(calls)
    if scene.boundary:
        effect_queue.boundary()
    return {"frame": f, "calls": frame_calls, "hits": hits,
            "state": _vstate(label)}


def record(mp, build, frames, dt=DT):
    """Today's rows for one scene: a names header, one row per frame, the
    counts. `build(rng, mp) -> Scene`."""
    label = _VLabels()
    calls = []

    def add_event(evt, _orig=App.g_kEventManager.AddEvent):
        cls = type(evt)
        pts = force = None
        if getattr(cls, "GetNumPoints", None) is not None:
            pts = [_venc(evt.GetPoint(i), label)
                   for i in range(evt.GetNumPoints())]
        if getattr(cls, "GetCollisionForce", None) is not None:
            force = _venc(evt.GetCollisionForce(), label)
        calls.append(["event", evt.GetEventType(), label(evt.GetSource()),
                      label(evt.GetDestination()), pts, force])
        return _orig(evt)

    def spy(name):
        real = getattr(collisions, name)

        def emit(*args, **kw):
            calls.append(["emit", name, _venc(list(args), label),
                          [[k, _venc(kw[k], label)] for k in sorted(kw)]])
            return real(*args, **kw)
        mp.setattr(collisions, name, emit)

    fresh_world()
    scene = build(random.Random(SEED), mp)
    native_collisions.reset_counts()
    for o in scene.objects:
        label(o)
    for name in EMITS:
        spy(name)
    mp.setattr(App.g_kEventManager, "AddEvent", add_event)
    observe_damage(mp, calls, label)
    rows = []
    for f in range(frames):
        rows.append(drive_frame(scene, f, dt, calls, label))
    tail = {"counts": native_collisions.counts(),
            "refusals": native_collisions.refusals()}
    cleanup = getattr(scene, "cleanup", None)
    if cleanup is not None:
        cleanup()
    mp.undo()
    import engine.dev_combat_cheats as cheats
    cheats.reset()
    fresh_world()
    return [{"names": dict(label.names)}] + rows + [tail]


# Scene parts (copied from the differential; see the section comment).

def _v_set(name="Vec"):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    return pSet


def _v_nif(spheres):
    from engine.host_loop import BC_MODEL_SCALE
    inv = 1.0 / BC_MODEL_SCALE
    return [(cx * inv, cy * inv, cz * inv, r * inv)
            for cx, cy, cz, r in spheres]


def _v_ship(pSet, name, pos, vel=(0.0, 0.0, 0.0), radius=2.0, mass=1000.0,
            hull=1.0e6, pieces=None, shields_up=False, half=None, rng=None):
    import math
    from engine.appc import hull_bounds as hb
    from engine.appc.math import TGMatrix3
    from tests.helpers.shielded_ship import make_shielded_ship
    kw = {"half": half} if half is not None else {}
    s = make_shielded_ship(name, hull_max=hull, shields_up=shields_up,
                           radius=radius, **kw)
    s.SetMass(mass)
    s.SetTranslateXYZ(*pos)
    if rng is not None:
        m = TGMatrix3()
        m.MakeRotation(rng.uniform(-math.pi, math.pi),
                       TGPoint3(0.267, 0.534, 0.801))
        s.SetMatrixRotation(m)
    s.SetVelocity(TGPoint3(*vel))
    if pieces is not None:
        hb.cache_hull_bound_spheres(s, _v_nif(pieces))
    pSet.AddObjectToSet(s, name)
    return s


def _v_rock(pSet, name, pos, vel=(0.0, 0.0, 0.0), radius=1.0, mass=100.0,
            hull=1.0e6):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(radius, name=name, hull=hull, mass=mass)
    r.SetTranslateXYZ(*pos)
    r.SetVelocity(TGPoint3(*vel))
    pSet.AddObjectToSet(r, name)
    return r


def _v_planet(pSet, name, pos, radius):
    from engine.appc.planet import Planet
    p = Planet(radius, "")
    p.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(p, name)
    return p


_V_Z = TGPoint3(0.0, 0.0, 1.0)


def _v_drive(objs, spin=False):
    from engine.appc.math import TGMatrix3

    def beat(_frame):
        for o in objs:
            if o.IsImmobile():
                continue
            v = o.GetVelocity()
            p = o.GetTranslate()
            o.SetTranslateXYZ(p.x + v.x * DT, p.y + v.y * DT, p.z + v.z * DT)
            w = getattr(o, "_current_angular_velocity", None)
            if spin and w is not None:
                D = TGMatrix3()
                D.MakeRotation(w.z * DT, _V_Z)
                o.SetMatrixRotation(o.GetWorldRotation().MultMatrix(D))
    return beat


def _v_chunk_tick():
    """The chunks' frame, as host_loop runs it: the viewed set pushed, then
    the native chunk tick (Stage 11+12 Task C2). The scenes' chunks have no
    render instance (iid 0: a null renderer's outcome, as before)."""
    import _dauntless_host as _h
    from engine.systems import frames
    _h.frame_view_set(frames.viewing_set())
    _h.chunks_tick(DT)


def _v_chunk(parent, s, label, pos, vel, ang, n):
    from engine.appc.debris_chunk import DebrisChunk
    from engine.appc.math import TGMatrix3
    # Constructing a chunk makes it live (the newest), as the deleted
    # `_live.append` did here.
    c = DebrisChunk(0, parent, 3, 40.0, 0.8, 1.0, TGPoint3(0.0, 0.0, 0.0),
                    TGPoint3(*pos), TGMatrix3(), TGPoint3(*vel),
                    TGPoint3(*ang), 0x7C100000 + n)
    c._containing_set = s
    collision_state.set_overlay(c, None)
    return c


# The scenes of the differential.

def _v_head_on(rng, mp):
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0),
                pieces=[(0.0, 0.0, 0.0, 1.5), (0.0, 1.2, 0.0, 0.8)], rng=rng)
    b = _v_ship(s, "B", (4.5, 0.3, 0.0), (-3.0, 0.0, 0.0),
                pieces=[(0.0, 0.0, 0.0, 1.5)], rng=rng)
    c = _v_ship(s, "Bystander", (40.0, 0.0, 0.0))
    return Scene([a, b, c], beat=_v_drive([a, b, c]))


def _v_glancing(rng, mp):
    from engine.appc.math import TGMatrix3
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
                pieces=[(0.0, 0.0, 0.0, 1.0), (1.6, 0.0, 0.0, 0.7)])
    turn = TGMatrix3()
    turn.MakeRotation(-0.6, _V_Z)
    a.SetMatrixRotation(turn)
    a._current_angular_velocity = TGPoint3(0.0, 0.0, 3.0)
    b = _v_ship(s, "B", (3.0, 0.4, 0.0), (0.0, 0.0, 0.0), mass=5000.0,
                rng=rng, pieces=[(0.0, 0.0, 0.0, 1.4)])
    b._current_angular_velocity = TGPoint3(0.2, -0.4, 0.9)
    c = _v_ship(s, "C", (6.5, 2.2, 0.0), (-2.0, 0.0, 0.0), rng=rng,
                pieces=[(0.0, 0.0, 0.0, 1.4)])
    c._current_angular_velocity = TGPoint3(0.0, 0.5, -1.2)
    return Scene([a, b, c], beat=_v_drive([a, b, c], spin=True))


def _v_grind(rng, mp):
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), mass=500.0)
    b = _v_ship(s, "B", (3.0, 0.0, 0.0), (0.0, 0.0, 0.0), mass=800.0)
    return Scene([a, b], beat=_v_drive([a, b]))


def _v_rock_shields(rng, mp):
    objs = []
    half = (1.0, 3.0, 0.5)
    s1 = _v_set("Hit")
    objs += [_v_ship(s1, "Ship1", (0.0, 0.0, 0.0), shields_up=True,
                     half=half, radius=2.0),
             _v_rock(s1, "Rock1", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))]
    s2 = _v_set("Miss")
    objs += [_v_ship(s2, "Ship2", (0.0, 0.0, 0.0), shields_up=True,
                     half=half, radius=4.0),
             _v_rock(s2, "Rock2", (2.3, 0.0, 2.3), (0.0, 0.0, 0.0),
                     radius=0.5)]
    s3 = _v_set("Inside")
    objs += [_v_ship(s3, "Ship3", (0.0, 0.0, 0.0), shields_up=True,
                     half=half, radius=2.0),
             _v_rock(s3, "Rock3", (0.0, 2.2, 0.0), (0.0, -1.0, 0.0),
                     radius=0.6)]
    s4 = _v_set("Down")
    objs += [_v_ship(s4, "Ship4", (0.0, 0.0, 0.0), shields_up=False,
                     half=half, radius=2.0),
             _v_rock(s4, "Rock4", (2.8, 0.0, 0.0), (-3.0, 0.0, 0.0))]
    return Scene(objs, beat=_v_drive(objs))


def _v_rock_first(rng, mp):
    s = _v_set()
    rock = _v_rock(s, "Rock", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))
    ship = _v_ship(s, "Ship", (0.0, 0.0, 0.0), shields_up=True,
                   half=(1.0, 3.0, 0.5), radius=2.0)
    return Scene([rock, ship], beat=_v_drive([rock, ship]))


def _v_rock_first_cross(rng, mp):
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    rock = _v_rock(ona1, "Rock", (0.0, 6.5, 0.0), (0.0, -4.0, 0.0))
    ship = _v_ship(ona2, "Ship", (-off[0], -off[1], -off[2]),
                   shields_up=True, half=(1.0, 3.0, 0.5), radius=2.0)
    return Scene([rock, ship], beat=_v_drive([rock, ship]))


def _v_bay(rng, mp):
    s = _v_set()
    base = _v_ship(s, "Starbase", (0.0, 0.0, 0.0), radius=160.0, mass=1.0e6,
                   pieces=[(0.0, 120.0, 0.0, 40.0), (0.0, -120.0, 0.0, 40.0),
                           (60.0, 0.0, 0.0, 20.0)])
    base.SetStatic(1)
    ship = _v_ship(s, "Docked", (0.0, 0.0, 0.0), (0.0, 0.0, 0.4),
                   radius=2.0, pieces=[(0.0, 0.0, 0.0, 1.0)])
    return Scene([base, ship], beat=_v_drive([base, ship]))


def _v_cross_region(rng, mp):
    from engine.systems import frames
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    off = frames.offset_between(ona1, ona2)
    a = _v_ship(ona1, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0), radius=3.0,
                pieces=[(0.0, 0.0, 0.0, 2.0)])
    b = _v_ship(ona2, "B", (-off[0] + 5.0, -off[1] + 0.5, -off[2]),
                (-2.0, 0.0, 0.0), radius=3.0, pieces=[(0.0, 0.0, 0.0, 2.0)])
    c = _v_ship(ona2, "C", (0.0, 0.0, 0.0), radius=3.0)
    return Scene([a, b, c], beat=_v_drive([a, b, c]))


def _v_chunk_strike(rng, mp):
    s = _v_set()
    parent = _v_ship(s, "Parent", (-50.0, 0.0, 0.0))
    target = _v_ship(s, "Target", (0.0, 0.0, 0.0), radius=2.0)
    chunks = [_v_chunk(parent, s, "chunk%d" % i, pos, vel,
                       (0.1, 0.3, -0.2), i)
              for i, (pos, vel) in enumerate(
                  (((4.0, 0.2, 0.0), (-3.0, 0.0, 0.0)),
                   ((0.0, 4.2, 0.1), (0.0, -2.5, 0.0))))]
    mover = _v_drive([parent, target])

    def beat(f):
        mover(f)
        _v_chunk_tick()
    return Scene([parent, target] + chunks, beat=beat)


def _v_immobile(rng, mp):
    s = _v_set()
    anchor = _v_ship(s, "Anchor", (0.0, 0.0, 0.0), radius=3.0)
    anchor.SetStatic(1)
    post = _v_ship(s, "Post", (0.0, 9.0, 0.0), radius=2.0)
    post.SetStationary(1)
    mover = _v_ship(s, "Mover", (5.0, 0.0, 0.0), (-4.0, 0.0, 0.0))
    other = _v_ship(s, "Other", (0.0, 13.0, 0.0), (0.0, -3.0, 0.0))
    objs = [anchor, post, mover, other]
    return Scene(objs, beat=_v_drive(objs))


_V_HANDLER = {}


def _v_disable_c_on_collision(_dest, evt):
    """ET_OBJECT_COLLISION handler: the first collision exempts C from B."""
    c, b = _V_HANDLER.get("c"), _V_HANDLER.get("b")
    if c is not None and not _V_HANDLER.get("done"):
        _V_HANDLER["done"] = True
        c.EnableCollisionsWith(b, 0)


def _v_lower_shields_on_collision(_dest, evt):
    """ET_OBJECT_COLLISION handler: the first collision drops the shielded
    ship's shields (GREEN alert), before its own pair later in the walk."""
    ship = _V_HANDLER.get("shielded")
    if ship is not None and not _V_HANDLER.get("done"):
        _V_HANDLER["done"] = True
        from engine.appc.ships import ShipClass
        ship.SetAlertLevel(ShipClass.GREEN_ALERT)


def _v_remove_member_on_collision(_dest, evt):
    """ET_OBJECT_COLLISION handler: the first collision removes C from its
    set, before C's own pair later in the walk."""
    c = _V_HANDLER.get("c")
    if c is not None and not _V_HANDLER.get("done"):
        _V_HANDLER["done"] = True
        c.GetContainingSet().RemoveObjectFromSet(c.GetName())


def _v_count_planet_hits(_dest, evt):
    """ET_PLANET_COLLISION handler: E1M2's shape (it reads the event and
    changes the struck ship), here a hull write on the destination."""
    ship = evt.GetDestination()
    hull = ship.GetHull() if hasattr(type(ship), "GetHull") else None
    if hull is not None:
        hull.SetCondition(hull.GetCondition() - 1.0)


def _handler(mp, event, fn):
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        event, None, __name__ + "." + fn.__name__)


def _v_handler_disables(rng, mp):
    _V_HANDLER.clear()
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
    c = _v_ship(s, "C", (3.0, 3.0, 0.0), (0.0, -2.0, 0.0))
    _V_HANDLER.update(b=b, c=c)
    _handler(mp, App.ET_OBJECT_COLLISION, _v_disable_c_on_collision)
    return Scene([a, b, c], beat=_v_drive([a, b, c]))


def _v_lethal(rng, mp):
    s = _v_set()
    glass = _v_ship(s, "Glass", (0.0, 0.0, 0.0), (6.0, 0.0, 0.0), hull=1.0)
    wall = _v_ship(s, "Wall", (3.0, 0.0, 0.0), (-6.0, 0.0, 0.0))
    late = _v_ship(s, "Late", (0.0, 3.0, 0.0), (0.0, -3.0, 0.0))
    objs = [glass, wall, late]
    return Scene(objs, beat=_v_drive(objs))


def _v_nan(rng, mp):
    nan, inf = float("nan"), float("inf")
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
    lost = _v_ship(s, "Lost", (nan, 0.0, 0.0))
    far = _v_ship(s, "Far", (inf, 0.0, 0.0))
    objs = [a, b, lost, far]
    return Scene(objs, beat=_v_drive(objs))


def _v_dev_disable(rng, mp):
    import _dauntless_host as _h
    import engine.dev_combat_cheats as cheats
    mp.setattr(_h, "developer_mode", True, raising=False)
    cheats.reset()
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.1, 0.0, 0.0), (-3.0, 0.0, 0.0))
    drive = _v_drive([a, b])

    def beat(f):
        if f == 3:
            cheats.set_disable_collisions(True)
        drive(f)
    return Scene([a, b], beat=beat)


class _VDuckShields:
    """A shield generator the mirror cannot name: a rock meeting this ship
    is a pair the native geometry cannot decide (an ASK)."""

    def HasShields(self):
        return True

    def IsOn(self):
        return False

    def IsDisabled(self):
        return False

    def IsDestroyed(self):
        return False


def _v_ask(rng, mp):
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    duck = _v_ship(s, "Duck", (0.0, 20.0, 0.0), radius=2.0)
    duck._shield_subsystem = _VDuckShields()
    rock = _v_rock(s, "Rock", (2.4, 20.0, 0.0), (-3.0, 0.0, 0.0))
    c = _v_ship(s, "C", (0.0, 40.0, 0.0), (0.0, 2.0, 0.0))
    d = _v_ship(s, "D", (0.0, 43.1, 0.0), (0.0, -2.0, 0.0))
    objs = [a, b, duck, rock, c, d]
    return Scene(objs, beat=_v_drive(objs))


def _v_far_rock(rng, mp):
    s = _v_set()
    duck = _v_ship(s, "Duck", (0.0, 0.0, 0.0), radius=2.0)
    duck._shield_subsystem = _VDuckShields()
    rock = _v_rock(s, "Rock", (0.0, 30.0, 0.0), (0.0, -1.0, 0.0))
    a = _v_ship(s, "A", (0.0, 60.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.1, 60.0, 0.0), (-2.0, 0.0, 0.0))
    objs = [duck, rock, a, b]
    return Scene(objs, beat=_v_drive(objs))


def _v_nan_scale(rng, mp):
    s = _v_set()
    ship = _v_ship(s, "Ship", (0.0, 0.0, 0.0), shields_up=True,
                   half=(1.0, 3.0, 0.5), radius=2.0)
    ship.SetScale(float("nan"))
    rock = _v_rock(s, "Rock", (0.0, 8.0, 0.0), (0.0, -1.0, 0.0))
    return Scene([ship, rock], beat=_v_drive([ship, rock]))


# The directed scenes (§9 R2).

def _v_planet_impact(rng, mp):
    """A ship and a rock driven into a planet (ET_PLANET_COLLISION before
    the impact damage; a handler on it changing the struck ship), a ship
    grinding along it, and a ship-ship ram in the same set."""
    s = _v_set()
    planet = _v_planet(s, "Haven", (0.0, 0.0, 0.0), 50.0)
    d = 0.8 * 50.0
    ship = _v_ship(s, "Rammer", (0.0, d + 2.0 + 0.3, 0.0), (0.0, -6.0, 0.0))
    rock = _v_rock(s, "Debris", (d + 1.3, 0.0, 0.0), (-6.0, 0.0, 0.0))
    a = _v_ship(s, "A", (0.0, 200.0, 0.0), (3.0, 0.0, 0.0))
    b = _v_ship(s, "B", (4.5, 200.0, 0.0), (-3.0, 0.0, 0.0))
    _handler(mp, App.ET_PLANET_COLLISION, _v_count_planet_hits)
    movers = [ship, rock, a, b]
    return Scene([planet] + movers, beat=_v_drive(movers))


def _v_chunk_chunk(rng, mp):
    """Two chunks of one parent striking each other (no events: a chunk
    party posts none), the parent far away."""
    s = _v_set()
    parent = _v_ship(s, "Parent", (-80.0, 0.0, 0.0))
    chunks = [_v_chunk(parent, s, "c%d" % i, pos, vel, ang, i)
              for i, (pos, vel, ang) in enumerate((
                  ((0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.1, 0.0, 0.3)),
                  ((2.2, 0.3, 0.0), (-2.0, 0.0, 0.0), (0.0, -0.2, 0.1))))]
    mover = _v_drive([parent])

    def beat(f):
        mover(f)
        _v_chunk_tick()
    return Scene([parent] + chunks, beat=beat)


def _v_masks(rng, mp):
    """Disabled masks: a pair exempted (EnableCollisionsWith 0) overlapping
    and closing, a ship with collisions off (SetCollisionsOn 0) its overlay
    still decaying, a mask lifted mid-run, and a control pair."""
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
    a.EnableCollisionsWith(b, 0)
    off = _v_ship(s, "Off", (0.0, 30.0, 0.0), (2.0, 0.0, 0.0))
    peer = _v_ship(s, "Peer", (3.0, 30.0, 0.0), (-2.0, 0.0, 0.0))
    off.SetCollisionsOn(0)
    collision_state.set_overlay(off, TGPoint3(0.5, 0.0, 0.0))
    c = _v_ship(s, "C", (0.0, 60.0, 0.0), (2.0, 0.0, 0.0))
    d = _v_ship(s, "D", (3.0, 60.0, 0.0), (-2.0, 0.0, 0.0))
    objs = [a, b, off, peer, c, d]
    drive = _v_drive(objs)

    def beat(f):
        if f == 12:
            a.EnableCollisionsWith(b, 1)
        drive(f)
    return Scene(objs, beat=beat)


def _v_handler_shields(rng, mp):
    """A handler on the first pair's ET_OBJECT_COLLISION lowers a later
    pair's ship's shields: that pair, later in the SAME walk, sees them
    down (without the handler the rock meets the bubble in frame 0: the
    ship takes a shielded hit)."""
    _V_HANDLER.clear()
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.1, 0.0, 0.0), (-2.0, 0.0, 0.0))
    ship = _v_ship(s, "Shielded", (0.0, 40.0, 0.0), shields_up=True,
                   half=(1.0, 3.0, 0.5), radius=2.0)
    # At 42.2 the rock meets the bubble in frame 0 (a shielded hit on the
    # ship, bypass_shields False) when no handler lowers the shields.
    rock = _v_rock(s, "Rock", (0.0, 42.2, 0.0), (0.0, -4.0, 0.0))
    _V_HANDLER.update(shielded=ship)
    _handler(mp, App.ET_OBJECT_COLLISION, _v_lower_shields_on_collision)
    objs = [a, b, ship, rock]
    return Scene(objs, beat=_v_drive(objs))


def _v_handler_removes(rng, mp):
    """A handler on the first pair's ET_OBJECT_COLLISION removes C from its
    set: what C's pair with D, later in the same walk, does (today: it
    still resolves that frame), and that C meets nothing after."""
    _V_HANDLER.clear()
    s = _v_set()
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (2.0, 0.0, 0.0))
    b = _v_ship(s, "B", (3.0, 0.0, 0.0), (-2.0, 0.0, 0.0))
    c = _v_ship(s, "C", (0.0, 30.0, 0.0), (2.0, 0.0, 0.0))
    d = _v_ship(s, "D", (3.0, 30.0, 0.0), (-2.0, 0.0, 0.0))
    _V_HANDLER.update(c=c)
    _handler(mp, App.ET_OBJECT_COLLISION, _v_remove_member_on_collision)
    objs = [a, b, c, d]
    return Scene(objs, beat=_v_drive([a, b, d]))


# The mesh scenes (review I2): REAL hull instances in ship_instances, so
# _trace_own_hull's ray_trace_mesh hits a mesh and the damage carries the
# MESH normal (with no instance it falls back to the boundary point and the
# contact normal). The renderer comes up headless with stock hulls
# (tests/helpers/headless_models.py, as the K2 rest vectors); each instance
# reads its ship's SIM pose (set_instance_sim_source: the trace's pose, the
# CLAUDE.md "Native ship motion" rule) while its DRAWN transform stays where
# the scene placed it, so drawn and sim poses differ as the ships move.

def _v_mesh_world(mp, hulls):
    """(Models, place(ship, hull) -> iid, the owning instance map)."""
    from engine import host_io
    from tests.helpers import fake_instances
    from tests.helpers.headless_models import MODEL_SCALE, Models
    models = Models(mp).__enter__()
    instances = fake_instances.make()

    def place(ship, hull):
        iid = models.place(ship, hull)
        xf = ship.__dict__["_xform"]
        host_io.set_instance_sim_source(iid, xf[0], xf[1],
                                        MODEL_SCALE * ship.GetScale(),
                                        (0.0, 0.0, 0.0))
        instances[ship] = iid
        return iid
    return models, place, instances


def _v_mesh_ram(rng, mp):
    """Two Galaxy hulls ramming beam to beam, a Vor'cha closing on the
    second one's bow: every party traced onto its own mesh (sim pose)."""
    s = _v_set()
    models, place, inst = _v_mesh_world(mp, ("galaxy", "vorcha"))
    a = _v_ship(s, "A", (0.0, 0.0, 0.0), (3.0, 0.0, 0.0), radius=3.2)
    b = _v_ship(s, "B", (6.9, 0.0, 0.0), (-3.0, 0.0, 0.0), radius=3.2)
    c = _v_ship(s, "C", (6.9, 5.4, 0.0), (0.0, -3.0, 0.0), radius=2.5)
    place(a, "galaxy")
    place(b, "galaxy")
    place(c, "vorcha")
    scene = Scene([a, b, c], beat=_v_drive([a, b, c]), ship_instances=inst)
    scene.cleanup = lambda: models.__exit__(None, None, None)
    return scene


def _v_mesh_rock(rng, mp):
    """A rock into a Vor'cha hull with shields down, and a grind of a
    Galaxy along it: the hull's trace on its mesh (sim pose, drawn pose left
    at spawn)."""
    s = _v_set()
    models, place, inst = _v_mesh_world(mp, ("galaxy", "vorcha"))
    ship = _v_ship(s, "Hull", (0.0, 0.0, 0.0), (0.0, 0.5, 0.0), radius=2.5)
    rock = _v_rock(s, "Rock", (0.0, 4.2, 0.4), (0.0, -3.0, 0.0), radius=1.0)
    other = _v_ship(s, "Grinder", (3.6, 0.0, 0.0), (0.0, 1.0, 0.0),
                    radius=2.6)
    place(ship, "vorcha")
    place(other, "galaxy")
    scene = Scene([ship, rock, other], beat=_v_drive([ship, rock, other]),
                  ship_instances=inst)
    scene.cleanup = lambda: models.__exit__(None, None, None)
    return scene


#: name -> (build(rng, mp), frames).
VECTOR_CASES = {
    "head_on": (_v_head_on, 60),
    "glancing_spin": (_v_glancing, 90),
    "grind": (_v_grind, 60),
    "rock_shields": (_v_rock_shields, 60),
    "rock_first": (_v_rock_first, 60),
    "rock_first_cross_region": (_v_rock_first_cross, 60),
    "bay": (_v_bay, 30),
    "cross_region": (_v_cross_region, 60),
    "chunk_strike": (_v_chunk_strike, 60),
    "immobile": (_v_immobile, 60),
    "handler_disables": (_v_handler_disables, 30),
    "lethal": (_v_lethal, 30),
    "nan_position": (_v_nan, 20),
    "dev_disable": (_v_dev_disable, 40),
    "ask": (_v_ask, 30),
    "far_rock": (_v_far_rock, 30),
    "nan_scale": (_v_nan_scale, 10),
    "planet_impact": (_v_planet_impact, 40),
    "chunk_chunk": (_v_chunk_chunk, 40),
    "masks": (_v_masks, 30),
    "handler_shields": (_v_handler_shields, 20),
    "handler_removes": (_v_handler_removes, 20),
    "mesh_ram": (_v_mesh_ram, 30),
    "mesh_rock": (_v_mesh_rock, 30),
}


if __name__ == "__main__":
    import sys
    from tests.helpers import contract_vectors as _cv
    sys.exit(_cv.run_recorder("tests/unit/test_collision_vectors.py",
                              "collision_vectors.json.gz", sys.argv[1:]))
