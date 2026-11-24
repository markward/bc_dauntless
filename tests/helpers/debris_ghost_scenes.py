"""The debris chunks' and rock ghost pairs' recorder (native App layer Stage
11+12, Task 0, R3; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6 C2 /
C3 and §9 R3).

``tests/fixtures/debris_ghost_vectors.json.gz`` is today's
``engine.appc.debris_chunk`` and ``engine.rocks.death``'s ghost pairs over
scripted scenes (:data:`CASES`), built in-process from objects (no
mission). Each frame (:func:`drive_frame`, the production order guarded by
``tests/unit/test_contract_frame_drivers.py``): the scene's beat, then
``rocks.death.advance(dt)`` (GameLoop's tick: the ghost pairs, then the
native dying countdown; the scene's dt, so a 10 s ghost cap is reached in
a few frames), then the viewed set's push and ``_h.chunks_tick(DT)`` (the
native chunk tick since Stage 11+12 Task C2: it pushes to the chunks' REAL
model-0 instances itself, its renderer calls observed through
``chunks_set_render_observer``).

Spawns are seeded: each scene seeds the one C game stream
(``App.g_kSystemWrapper.SetRandomSeed``; native/src/host/game_rng.h), which
``debris_chunk.spawn`` draws the tumble axis from (C runtime phase 2 Task 4:
the ``rng=`` seam it had went with the module ``random`` draw).

Per frame (:func:`_frame_row`), in call order: the renderer's calls
(``set_visible``, ``set_world_transform``, ``destroy_instance``), every
``EnableCollisionsWith`` call (a Python caller's spied on the class; the
ghost unmask's is DamageableObject's C function since checkpoint A sweep
A8c-4, logged as the same row by the TEST-ONLY App-call observer,
``method_table_set_call_observer``; a duck's logs itself), every method a
duck peer was asked (``IsDead``,
``GetContainingSet``, ``GetWorldLocation``, ...: a peer with no row is read
through its attributes, the order of checks visible), and anything a
production ``try`` swallowed (``dev_mode.log_swallowed``: the fail-open
"rock ghost separation"); then every live chunk in ``live()`` order (pose,
rotation, velocity, tumble, its collision mask by peer label, its
frame-hidden flag), the ghost list (pair labels, ``time_left``) and every
labelled object's collision mask.

Objects by label in creation order (ships and rocks ``O<n>``, chunks
``C<n>``, ducks ``D<n>``, render instances by the chunk that owns them),
ObjIDs by their object's label (an ObjID is the run's number), floats by
``float.hex()``. Recorded by
``python -m tests.helpers.debris_ghost_scenes --record`` (the replay test
writes each case under ``DAUNTLESS_CONTRACT_RECORD``); a moved vector is
BLOCKED (diagnose, then Mark rules). The tumble joining the C stream (C
runtime phase 2 Task 4) did not move it: each scene seeds the C stream with
the seed its ``random.Random`` had, and the C generator is bit-identical.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1
DT = 1.0 / 60.0


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.names = {}
        self.log = []

    def label(self, obj, prefix):
        lab = self.labels.name(obj, prefix)
        if prefix != "C" and hasattr(type(obj), "GetName"):
            self.names.setdefault(lab, str(obj.GetName()))
        return lab

    def get(self, obj):
        return self.labels.get(obj)

    def by_objid(self, objid):
        for obj in self.labels._held:
            fn = getattr(type(obj), "GetObjID", None)
            if fn is not None and fn(obj) == objid:
                return self.labels.get(obj)
        return "<objid>"

    def iid_label(self, iid):
        from engine.appc import debris_chunk
        for obj in self.labels._held:
            if isinstance(obj, debris_chunk.DebrisChunk) and obj.iid == iid:
                return "iid:" + self.labels.get(obj)
        return "<iid>"

    def enc(self, v):
        if v is None or isinstance(v, (bool, str, int)):
            return v
        if isinstance(v, float):
            return ["f", v.hex()]
        if isinstance(v, (list, tuple)):
            return [self.enc(x) for x in v]
        got = self.labels._by_id.get(id(v))
        if got is not None:
            return got
        return "<%s>" % type(v).__name__


def observe_chunk_renderer(w, name, iid, args):
    """THE chunk renderer-call observer (review I3): every renderer call the
    chunk tick makes (``set_visible``, ``set_world_transform``,
    ``destroy_instance``), as ``["r", name, chunk iid label, args...]`` in
    the frame's call stream. Retargeted by Task C2 (the cap eviction's
    destroy and the transform push are native, in ``_h.chunks_tick``): fed
    by :func:`_render_observer`, the native tick's render observer
    (``_h.chunks_set_render_observer``), which reports each call as it
    applies it to the REAL instance -- the rows the recording renderer
    produced. The resulting native state is ALSO recorded every frame
    (:func:`observe_chunk_instances`); an instance's visible flag has no
    readback, so the visibility rows come only from here."""
    w.log.append(["r", name, w.iid_label(iid)] + list(args))


def _render_observer(w):
    """The native chunk tick's render observer for `w` (Task C2): each
    call's (name, iid, value) -- value the visible flag, the row-major
    16-double matrix, or None for a destroy -- as the deleted recording
    renderer passed it on (``[bool(visible)]``, ``[enc(list(m))]``,
    ``[]``)."""
    def seen(name, iid, value):
        if name == "set_visible":
            args = [bool(value)]
        elif name == "set_world_transform":
            args = [w.enc(list(value))]
        else:
            args = []
        observe_chunk_renderer(w, name, iid, args)
    return seen


def observe_chunk_instances(w):
    """THE chunk native-state observer (review I3): per chunk ever spawned
    (label order), its render instance's drawn translation
    (``instance_translation(iid, drawn=True)``, view space) or None once
    the instance is destroyed: readable whichever side pushed it (the
    native tick since Task C2; unchanged by it)."""
    import _dauntless_host as _h
    from engine.appc import debris_chunk
    out = []
    for obj in w.labels._held:
        if isinstance(obj, debris_chunk.DebrisChunk):
            t = _h.instance_translation(obj.iid, drawn=True)
            out.append([w.get(obj), None if t is None else [
                float(x).hex() for x in t]])
    return out


class Duck:
    """A ghost peer that is no ShipClass and has no row: every method the
    ghost walk asks it is logged. `raises` names one that raises."""

    def __init__(self, w, name, pos, radius, raises=None):
        self._w = w
        self._name = name
        self._pos = pos
        self._radius = radius
        self._raises = raises
        self._set = None
        self.objid = 0x7D000000 + len(w.labels._held)

    def _note(self, name):
        self._w.log.append(["duck", self._w.get(self), name])
        if name == self._raises:
            raise RuntimeError("duck %s" % name)

    def GetName(self):
        return self._name

    def IsDead(self):
        self._note("IsDead")
        return 0

    def GetContainingSet(self):
        self._note("GetContainingSet")
        return self._set

    def GetWorldLocation(self):
        from engine.appc.math import TGPoint3
        self._note("GetWorldLocation")
        return TGPoint3(*self._pos)

    def GetRadius(self):
        self._note("GetRadius")
        return self._radius

    def GetScale(self):
        self._note("GetScale")
        return 1.0

    def GetObjID(self):
        return self.objid

    def EnableCollisionsWith(self, other, on):
        self._w.log.append(["enable", self._w.get(self), self._w.get(other),
                            int(on)])


def _spy_enable(w, mp):
    import _dauntless_host as _h
    from engine.appc.objects import DamageableObject
    real = DamageableObject.EnableCollisionsWith

    def enable(self, other, on):
        w.log.append(["enable", w.get(self), w.get(other), int(on)])
        return real(self, other, on)
    mp.setattr(DamageableObject, "EnableCollisionsWith", enable)

    # The unmask as native code calls it (call_native: the C function of a
    # DamageableObject; a duck, no App object, answers by attribute and logs
    # itself), logged as the class spy logs a Python caller's.
    def observe(obj, name, args, body):
        if name == "EnableCollisionsWith" and isinstance(obj, DamageableObject):
            other, on = args
            w.log.append(["enable", w.get(obj), w.get(other), int(on)])
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # cleared by the run (finally)


def _hx3(p):
    return [float(p.x).hex(), float(p.y).hex(), float(p.z).hex()]


def _mask(w, obj):
    from engine.appc import collision_state
    return sorted(w.by_objid(i) for i in collision_state.disabled_ids(obj))


def observe_chunk(w, c):
    """THE chunk observer (spec §9 R3): one live chunk as recorded, its
    pose, rotation (row-major), velocity, tumble and frame-hidden flag.
    Retargeted by Task C2 to the native record's readback
    (``_h.chunk_row(c)``: the record IS the chunk; same row)."""
    import _dauntless_host as _h
    loc, rot, vel, ang, frame_hidden = _h.chunk_row(c)[:5]
    return [w.get(c), [float(x).hex() for x in loc],
            [float(x).hex() for x in rot],
            [float(x).hex() for x in vel], [float(x).hex() for x in ang],
            _mask(w, c), bool(frame_hidden)]


def observe_ghosts(w):
    """THE ghost list observer (spec §9 R3): ``[a, b, time_left hex]`` per
    pair in list order. Retargeted by Task C3 (the ghost pairs are the
    native table of native/src/host/rock_ghosts.h): its readback
    ``_h.ghosts_entries()``, fresh ``{"a", "b", "time_left"}`` dicts in the
    table's order -- the rows the deleted ``death._ghosts`` list gave."""
    import _dauntless_host as _h
    return [[w.get(g["a"]), w.get(g["b"]), float(g["time_left"]).hex()]
            for g in _h.ghosts_entries()]


def _frame_row(w, frame):
    import _dauntless_host as _h
    chunks = [observe_chunk(w, c) for c in _h.chunks_live()]
    ghosts = observe_ghosts(w)
    from engine.appc.objects import ObjectClass
    masks = [[w.get(o), _mask(w, o)] for o in w.labels._held
             if isinstance(o, ObjectClass)]
    return {"frame": frame, "calls": list(w.log), "chunks": chunks,
            "ghosts": ghosts, "masks": masks,
            "instances": observe_chunk_instances(w)}


#: The production steps :func:`drive_frame` mirrors, in order (review I4):
#: (module, function, the production line's text, the driver's line's
#: text); ``tests/unit/test_contract_frame_drivers.py`` checks both orders.
#: At ``e9bf60e76``: host_loop.py:11070 the whole tick's GameLoop tick
#: (``_tick_gameloop`` -> ``loop.tick()`` :12630 -> GameLoop.tick's
#: ``rock_death.advance(TICK_DELTA)``, engine/core/loop.py:132: the ghost
#: walk), then host_loop.py:11308 the chunks' tick (Task C2: the viewed
#: set pushed, then the native ``chunks_tick``). NOT mirrored: the rest of
#: the tick, the collisions after the chunks (R2's), hull_breakup's drain;
#: the ghost walk's dt is the scene's (the cap in a few frames).
PRODUCTION_STEPS = (
    ("engine.host_loop", "_run_frame_sim",
     "_tick_gameloop()", "death.advance(ghost_dt)"),
    ("engine.host_loop", "_run_frame_sim",
     "_native_host.frame_view_set(_frames.viewing_set())",
     "_h.frame_view_set(frames.viewing_set())"),
    ("engine.host_loop", "_run_frame_sim",
     "_native_host.chunks_tick(_player_dt)", "_h.chunks_tick(DT)"),
)
#: What the production steps nest: the GameLoop tick advances the rock
#: deaths, which walks the ghosts first (native since Task C3).
NESTED_STEPS = (
    ("engine.core.loop", "GameLoop.tick", "rock_death.advance(TICK_DELTA)"),
    ("engine.rocks.death", "advance", "_h.ghosts_advance(dt)"),
)


def drive_frame(w, frame, beat, ghost_dt):
    """THE frame driver (review I4): the scene's beat, then the frame's
    steps in the order :data:`PRODUCTION_STEPS` lists (guarded against
    production); the frame's row."""
    import _dauntless_host as _h
    from engine.rocks import death
    from engine.systems import frames
    w.log = []
    if beat is not None:
        beat(w, frame)
    death.advance(ghost_dt)
    _h.frame_view_set(frames.viewing_set())
    _h.chunks_tick(DT)
    return _frame_row(w, frame)


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per frame."""
    import _dauntless_host as _h
    from engine.rocks import death
    from tests.helpers import swallow_observer
    build, frames, ghost_dt = case
    w = World()
    # Every swallow, Python's and native code's, in place of the log (the C
    # log's TEST-ONLY observer, dev_log.h; OVR-1 slice 4f).
    swallow_observer.intercept(
        mp, lambda what, e: w.log.append(
            ["swallowed", what, type(e).__name__]))
    _spy_enable(w, mp)
    _h.chunks_clear(False)
    death.reset()
    _h.chunks_set_render_observer(_render_observer(w))
    beat = build(w)
    rows = []
    try:
        for f in range(frames):
            rows.append(drive_frame(w, f, beat, ghost_dt))
    finally:
        _h.chunks_set_render_observer(None)
        _h.method_table_set_call_observer(None)
        _h.chunks_clear(True)            # destroys the live instances
        death.reset()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": w.names}] + rows


# ── Scene parts ──────────────────────────────────────────────────────────────

def make_set(name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def ship(w, pSet, name, pos, radius=1.0, vel=(0.0, 0.0, 0.0), yaw=0.0):
    from engine.appc.math import TGMatrix3, TGPoint3
    from engine.appc.ships import ShipClass_Create
    s = ShipClass_Create(name)
    s.SetRadius(radius)
    s.SetMass(1000.0)
    s.SetTranslateXYZ(*pos)
    s.SetVelocity(TGPoint3(*vel))
    if yaw:
        m = TGMatrix3()
        m.MakeRotation(yaw, TGPoint3(0.267, 0.534, 0.801))
        s.SetMatrixRotation(m)
    pSet.AddObjectToSet(s, name)
    w.label(s, "O")
    return s


def rock(w, pSet, name, pos, radius=1.0):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(radius, name=name, hull=1.0e6, mass=100.0)
    r.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(r, name)
    w.label(r, "O")
    return r


def spawn(w, parent, centroid, radius=0.3, cells=5, occupied=100):
    """One chunk through the production spawn (its tumble from the seeded
    C game stream)."""
    from engine.appc import debris_chunk
    import _dauntless_host as _h
    iid = _h.create_instance(0)          # a REAL instance (read back)
    c = debris_chunk.spawn(iid, parent, cells, centroid, radius,
                           parent.GetMass(), occupied)
    w.label(c, "C")
    return c


def move(obj, dx, dy, dz):
    p = obj.GetTranslate()
    obj.SetTranslateXYZ(p.x + dx, p.y + dy, p.z + dz)


# ── The scenes ───────────────────────────────────────────────────────────────

def _chunks(w):
    """Chunks spawned from a rotated, moving parent (seeded tumble), drifting
    off at the parent's velocity (the parent itself held still) so their
    parent masks release frame by frame; ticks across frame changes: the
    viewed set moves to the sibling region (shifted transforms), to an
    unmapped set (hidden), and back (shown)."""
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    load_region("Ona", "Ona2")
    make_set("Elsewhere")
    App.g_kSetManager.MakeRenderedSet("Ona1")
    parent = ship(w, ona1, "Parent", (10.0, 0.0, 0.0), radius=1.0,
                  vel=(6.0, 0.0, 0.0), yaw=0.7)
    App.g_kSystemWrapper.SetRandomSeed(11)
    for centroid in ((0.5, 0.0, 0.0), (0.0, 0.6, 0.1), (-0.4, -0.2, 0.0)):
        spawn(w, parent, centroid)

    def beat(w, f):
        if f == 6:
            App.g_kSetManager.MakeRenderedSet("Ona2")
        if f == 9:
            App.g_kSetManager.MakeRenderedSet("Elsewhere")
        if f == 12:
            App.g_kSetManager.MakeRenderedSet("Ona1")
    return beat


def _cap(w):
    """Cap eviction (kMaxLiveChunks): 34 chunks spawned before the first
    tick (the two oldest evicted there), one more later (one more evicted);
    a rock ghosted with the first chunk: its peer gone by eviction."""
    from engine.rocks import death
    s = make_set("Cap")
    App.g_kSetManager.MakeRenderedSet("Cap")
    parent = ship(w, s, "Parent", (0.0, 0.0, 0.0), radius=3.0)
    App.g_kSystemWrapper.SetRandomSeed(23)
    first = None
    for k in range(34):
        c = spawn(w, parent, (0.05 * k - 0.8, 0.1, 0.0), cells=1 + k)
        first = first or c
    r = rock(w, s, "Rock", (0.6, 0.0, 0.0))
    death._ghost([r, first])

    def beat(w, f):
        if f == 2:
            spawn(w, parent, (0.0, 0.0, 0.4))
    return beat


def _ghosts(w):
    """Ghost pairs: a triple (three pairs) separating pair by pair (clear),
    a ship peer that dies, a peer removed from its set, a duck peer whose
    position read raises in spheres_clear (fail-open, logged), and a duck
    peer that never separates (expiry at the 10 s cap; the order of
    checks visible in what it was asked)."""
    from engine.rocks import death
    s = make_set("Rocks")
    App.g_kSetManager.MakeRenderedSet("Rocks")
    a = rock(w, s, "R1", (0.0, 0.0, 0.0))
    b = rock(w, s, "R2", (1.5, 0.0, 0.0))
    c = rock(w, s, "R3", (0.0, 1.5, 0.0))
    death._ghost([a, b, c])
    dying = ship(w, s, "Doomed", (0.0, 20.0, 0.0))
    r4 = rock(w, s, "R4", (1.0, 20.0, 0.0))
    death._ghost([r4, dying])
    r5 = rock(w, s, "R5", (0.0, 40.0, 0.0))
    r6 = rock(w, s, "R6", (1.0, 40.0, 0.0))
    death._ghost([r5, r6])
    r7 = rock(w, s, "R7", (0.0, 60.0, 0.0))
    bad = Duck(w, "Bad", (1.0, 60.0, 0.0), 1.0, raises="GetWorldLocation")
    w.label(bad, "D")
    bad._set = s
    death._ghost([r7, bad])
    r8 = rock(w, s, "R8", (0.0, 80.0, 0.0))
    stuck = Duck(w, "Stuck", (0.5, 80.0, 0.0), 1.0)
    w.label(stuck, "D")
    stuck._set = s
    death._ghost([r8, stuck])

    def beat(w, f):
        move(b, 0.6, 0.0, 0.0)
        if f >= 3:
            move(c, 0.0, 0.6, 0.0)
        if f == 4:
            dying.SetDead(1)
        if f == 6:
            s.RemoveObjectFromSet("R6")
    return beat


#: name -> (build(world) -> beat, frames, the ghost walk's dt).
CASES = {
    "chunks": (_chunks, 16, DT),
    "cap": (_cap, 4, DT),
    "ghosts": (_ghosts, 44, 0.25),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_debris_ghost_vectors.py",
                             "debris_ghost_vectors.json.gz", sys.argv[1:]))
