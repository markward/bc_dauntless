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
    debris_chunk.clear(None)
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
