"""The attached-sound pump's recorder (native App layer Stage 11+12, Task 0,
R4; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E1 and §9 R4).

``tests/fixtures/audio_pump_vectors.json.gz`` is today's attached-sound
pump over scripted scenes (:data:`CASES`), built in-process (no mission)
on the audio system's NULL backend (``_dauntless_host.audio.init(
backend="null")``, as the audio tests run it). Sources start as the game
starts them: ``TGSound.Play(attach_node=node)`` (tg_sound.py: the frame
check, the launch, ``attached_sources.attach``, ``scene_scope.register``);
a re-attach and ``attach``'s early returns call ``attached_sources.attach``
directly.

Each frame (:func:`drive_frame`, THE frame driver): the scene's beat
(moves, a freed owner, a finished source, a re-attach, a set change, a
node whose position read starts failing, ...), then the steps of
``host_loop.tick_audio`` that touch attached sources, in its order
(:data:`PRODUCTION_STEPS`): the viewed set, ``scene_scope.
set_active_frame`` (which asks ``attached_sources.owner_frame`` of every
source outside the new frame) and ``attached_sources.pump(dt)`` (the
scene's dt; one frame runs dt 0). Before its first attach a scene runs
one unrecorded pre-roll of the same steps (:func:`preroll`), as the game
has run ``tick_audio`` before any sound plays.

Per frame: the null backend's call log for those steps (its test readback,
``_dauntless_host.audio.debug_command_log()``; native/src/audio
NullBackend ``LoggedCall``s): ``stop`` / ``set_position`` /
``set_velocity`` with the source by label and every float by
``float.hex()``; :func:`observe_attached`, the attached table in order,
both after the beat (``beat_attached``: what ``attach`` stored, or did
not) and after the pump (``attached``);
:func:`observe_owner_frames`, ``attached_sources.owner_frame(h)`` for
every source played so far and ``scene_scope.active_frame()``, each frame
key as ``[kind, label]`` -- the label of the first-created set whose
frame has that key (a key is never stored).

Sources by label in play order (``H0``, ``H1``, ...: the null backend
hands its source handles out in that order from 1 after each init, so a
handle in the log maps to the label that played it); objects by label
(``O0``..., ducks ``D0``..., sets ``S0``...; their names in a header).
Recorded by ``python -m tests.helpers.audio_pump_scenes --record``; a
moved vector is BLOCKED after Task 0 (diagnose, then Mark rules), never
re-recorded.
"""
from __future__ import annotations

import gc
import struct

import App

from tests.helpers import contract_vectors as cv

FORMAT = 2
DT = 1.0 / 60.0


def _wav():
    data = struct.pack("<h", 0) * 8
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
            + b"fmt " + struct.pack("<I", 16)
            + struct.pack("<HHIIHH", 1, 1, 22050, 44100, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


def _audio():
    import _dauntless_host
    return _dauntless_host.audio


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.names = {}
        self.sources = {}       # null backend source handle -> label
        self.handles = []
        self.sets = []
        self.sound = None
        self.dt = DT

    def label(self, obj, prefix, name):
        lab = self.labels.name(obj, prefix, hold=(prefix != "O"))
        self.names[lab] = name
        if prefix == "S":
            self.sets.append(obj)
        return obj

    def play(self, node):
        """``TGSound.Play(attach_node=node)``, the handle labelled; None
        (nothing labelled) when Play refuses it."""
        h = self.sound.Play(attach_node=node)
        if h is None:
            return None
        lab = self.labels.name(h, "H")
        self.handles.append(h)
        self.sources[len(self.sources) + 1] = lab
        return h


class Duck:
    """A node that is no _ObjectNodeRef: the pump reads its
    GetWorldLocation (and GetContainingSet when it has one). `mode`
    scripts the read: ``"ok"``, ``"raise"``, ``"none"`` (returns None),
    ``"stub"`` (returns the engine's chainable stub, whose coordinates are
    no numbers), ``"text"`` (coordinates that are strings)."""

    def __init__(self, pos, pSet=None):
        self.pos = pos
        self._set = pSet
        self.mode = "ok"

    def GetWorldLocation(self):
        from engine.appc.math import TGPoint3
        if self.mode == "raise":
            raise RuntimeError("duck GetWorldLocation")
        if self.mode == "none":
            return None
        if self.mode == "stub":
            from engine.appc.objects import _NodeStub
            return _NodeStub()
        if self.mode == "text":
            class _Text:
                x, y, z = "1", "2", "3"
            return _Text()
        return TGPoint3(*self.pos)


class SetDuck(Duck):
    def GetContainingSet(self):
        return self._set


class Bare:
    """A node with no GetWorldLocation at all."""


def _call(w, c):
    op = c["op"]
    if op in ("set_position", "set_velocity"):
        return [op, w.sources.get(c["u"][0], "?%d" % c["u"][0])] + [
            float(x).hex() for x in c["f"][:3]]
    if op == "stop":
        return [op, w.sources.get(c["u"][0], "?%d" % c["u"][0])]
    return [op, list(c["u"]), [float(x).hex() for x in c["f"]],
            list(c["b"])]


def observe_attached(w):
    """THE attached-table observer (spec §9 R4): ``[source label, prev
    position hex or None]`` per entry in the table's order. Retargeted by
    Task E1 to the native table's readback (native/src/host/
    audio_attach.h): ``_h.audio_attached()`` (the playing ids, in order)
    and ``_h.audio_attached_prev(pid)`` (the previous position, None
    before the first pump); a source's label is its handle's (looked up
    by playing id among the handles played: a record's id is a live
    handle's, as the deleted dict's key was)."""
    import _dauntless_host as _h
    by_pid = {h._pid: h for h in w.handles if h._pid}
    rows = []
    for pid in _h.audio_attached():
        prev = _h.audio_attached_prev(pid)
        rows.append([w.labels.get(by_pid.get(pid)),
                     None if prev is None else [float(x).hex()
                                                for x in prev]])
    return rows


def _key(w, key):
    """A frame key as ``[kind, label of the first set with that key]``."""
    from engine.systems import frames
    if key is None:
        return None
    for s in w.sets:
        f = frames.frame_of(s)
        if f is not None and f.key == key:
            return [key[0], w.labels.get(s)]
    return "<key>"


def observe_owner_frames(w):
    """THE owner-frame observer (spec §9 R4): ``owner_frame(h)`` for every
    source played so far, in play order, and the active frame. E1 forwards
    ``owner_frame`` to the native record; this calls the public function,
    so it stays."""
    from engine.audio import attached_sources, scene_scope
    return {"owner_frame": [[w.labels.get(h),
                             _key(w, attached_sources.owner_frame(h))]
                            for h in w.handles],
            "active": _key(w, scene_scope.active_frame())}


# ── The frame driver ─────────────────────────────────────────────────────────

#: The production steps :func:`drive_frame` mirrors, in order:
#: (module, function, production text, driver text). engine/host_loop.py
#: ``tick_audio`` at 83a917154: ``viewed = _frames.viewing_set()`` :282,
#: ``scene_scope.set_active_frame(...)`` :283, ``attached_sources.pump(``
#: :286 (Task E1: the viewed set passed on, ``pump(dt, viewed)``; the
#: driver passes its own ``viewed``). Not mirrored (they read no attached
#: source): the hum allocator, the hum diagnostic, the listener update, the
#: music pump.
PRODUCTION_STEPS = (
    ("engine.host_loop", "tick_audio",
     "viewed = _frames.viewing_set()", "viewed = frames.viewing_set()"),
    ("engine.host_loop", "tick_audio",
     "scene_scope.set_active_frame(", "scene_scope.set_active_frame("),
    ("engine.host_loop", "tick_audio",
     "attached_sources.pump(", "attached_sources.pump("),
)
#: What the production steps nest: a frame change asks each source's
#: owner frame (the carry rule).
NESTED_STEPS = (
    ("engine.audio.scene_scope", "set_active_frame",
     "attached_sources.owner_frame(h)"),
)


def drive_frame(w, frame, beat):
    """THE frame driver (review I4): the scene's beat, then
    :data:`PRODUCTION_STEPS` in order (guarded against production); the
    frame's row (``frame`` None: the pre-roll, no row)."""
    from engine.audio import attached_sources, scene_scope
    from engine.systems import frames
    a = _audio()
    w.dt = DT
    if beat is not None:
        beat(w, frame)
    beat_attached = observe_attached(w)
    a.clear_command_log()
    viewed = frames.viewing_set()
    scene_scope.set_active_frame(
        frames.frame_of(viewed).key if viewed is not None else None)
    attached_sources.pump(w.dt, viewed)
    if frame is None:
        return None
    row = {"frame": frame, "dt": float(w.dt).hex(),
           "calls": [_call(w, c) for c in a.debug_command_log()],
           "beat_attached": beat_attached,
           "attached": observe_attached(w)}
    row.update(observe_owner_frames(w))
    return row


def preroll(w):
    """One unrecorded frame of the same steps before the scene's first
    attach (the game has run tick_audio before any sound plays)."""
    drive_frame(w, None, None)


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per frame."""
    from engine.audio import attached_sources, scene_scope
    from engine.audio.tg_sound import (TGSound, init_audio_for_tests,
                                       shutdown_audio_for_tests)
    build, frames = case
    a = _audio()
    attached_sources.reset_for_tests()
    scene_scope.reset_for_tests()
    init_audio_for_tests()
    w = World()
    rows = []
    try:
        # TGSoundManager.LoadSound's two steps, from bytes (no file).
        assert a.load_sound("pump.wav", "Pump", _wav(), True)
        w.sound = TGSound("Pump", True)
        assert w.sound.IsLoaded()
        beat = build(w)
        for f in range(frames):
            rows.append(drive_frame(w, f, beat))
    finally:
        attached_sources.reset_for_tests()
        scene_scope.reset_for_tests()
        shutdown_audio_for_tests()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": dict(w.names)}] + rows


# ── Scene parts ──────────────────────────────────────────────────────────────

def make_set(w, name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return w.label(s, "S", name)


def region(w, system, name):
    from tests.helpers.mapped_regions import load_region
    return w.label(load_region(system, name), "S", name)


def ship(w, pSet, name, pos):
    from engine.appc.ships import ShipClass_Create
    s = ShipClass_Create(name)
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    return w.label(s, "O", name)


def move_to(ship_, src, dst):
    name = ship_.GetName()
    src.RemoveObjectFromSet(name)
    dst.AddObjectToSet(ship_, name)


# ── The scenes ───────────────────────────────────────────────────────────────

def _moves(w):
    """Two ships' sources in the viewed set (one still, one flying), a
    duck node with no set and a duck in the viewed set: positions and the
    per-frame velocity (zero on the first pump)."""
    s = make_set(w, "A")
    App.g_kSetManager.MakeRenderedSet("A")
    still = ship(w, s, "Still", (5.0, -3.0, 2.0))
    flyer = ship(w, s, "Flyer", (100.0, 0.0, 0.0))
    loose = w.label(Duck((1.5, 2.5, -0.5)), "D", "loose")
    member = w.label(SetDuck((0.0, 40.0, 0.0), s), "D", "member")
    preroll(w)
    w.play(still.GetNode())
    w.play(flyer.GetNode())
    w.play(loose)
    w.play(member)

    def beat(w, f):
        flyer.SetTranslateXYZ(100.0 + 0.9 * f, 0.37 * f * f, -0.11 * f)
        loose.pos = (1.5 - 0.25 * f, 2.5, -0.5 + 0.125 * f)
        if f >= 3:
            member.pos = (0.0, 40.0 + 2.0 * (f - 3), 0.0)
    return beat


def _lifecycle(w):
    """A finished source (dead pid) dropped; an owner deleted from its
    set and collected (the node's weak ref None) dropped; a handle stopped
    (detached); a handle re-attached to another node (replaced in place:
    its order kept, its previous position forgotten); a new source played
    late (at the end)."""
    s = make_set(w, "A")
    App.g_kSetManager.MakeRenderedSet("A")
    order = ("Done", "Freed", "Stopped", "Moved", "Target", "Late")
    base = {n: 10.0 * k for k, n in enumerate(order)}
    w.ships = {n: ship(w, s, n, (base[n], 0.0, 0.0)) for n in order}
    preroll(w)
    hs = {n: w.play(w.ships[n].GetNode())
          for n in ("Done", "Freed", "Stopped", "Moved")}

    def beat(w, f):
        from engine.audio import attached_sources
        for n, o in w.ships.items():
            o.SetTranslateXYZ(base[n] + 0.5 * f, 0.25 * f, 0.0)
        if f == 2:
            _audio().debug_mark_finished(hs["Done"]._pid)
        if f == 3:
            w.ships.pop("Freed")
            s.DeleteObjectFromSet("Freed")   # the SDK delete frees it
            gc.collect()
        if f == 4:
            hs["Stopped"].Stop()
        if f == 5:
            attached_sources.attach(hs["Moved"], w.ships["Target"].GetNode())
        if f == 6:
            w.play(w.ships["Late"].GetNode())
    return beat


def _frames(w):
    """Frames: the viewed set is a mapped region; a source in the sibling
    region (shifted by the anchors' offset), one in the viewed region, a
    duck with no set (raw); a ship moving to an unmapped set while the
    view stays (dropped by the pump; its owner frame the new set's); then
    the view moves to that set with a ship moving there with it (carried
    by its owner frame) while every other source is stopped; a source
    played in the new view."""
    ona1 = region(w, "Ona", "Ona1")
    ona2 = region(w, "Ona", "Ona2")
    other = make_set(w, "Elsewhere")
    App.g_kSetManager.MakeRenderedSet("Ona1")
    here = ship(w, ona1, "Here", (1.0, 2.0, 3.0))
    sibling = ship(w, ona2, "Sibling", (-4.0, 5.0, 6.0))
    away = ship(w, ona1, "Away", (7.0, 8.0, 9.0))
    traveller = ship(w, ona1, "Traveller", (0.0, -1.0, 0.0))
    later = ship(w, other, "Later", (0.5, 0.5, 0.5))
    setless = w.label(Duck((3.0, 3.0, 3.0)), "D", "setless")
    preroll(w)
    w.play(here.GetNode())
    w.play(sibling.GetNode())
    w.play(away.GetNode())
    w.play(traveller.GetNode())
    w.play(setless)

    def beat(w, f):
        here.SetTranslateXYZ(1.0 + f, 2.0, 3.0)
        sibling.SetTranslateXYZ(-4.0, 5.0 + f, 6.0)
        traveller.SetTranslateXYZ(0.0, -1.0 - f, 0.0)
        later.SetTranslateXYZ(0.5 + f, 0.5, 0.5)
        if f == 1:
            move_to(away, ona1, other)
        if f == 3:
            move_to(traveller, ona1, other)
            App.g_kSetManager.MakeRenderedSet("Elsewhere")
        if f == 4:
            w.play(later.GetNode())
    return beat


def _no_view(w):
    """No rendered set and no player: sources in two different frames
    both pumped in raw coordinates (the active frame stays None, so no
    stop); then a set is viewed: the other frame's source is stopped, the
    viewed one's kept."""
    a = make_set(w, "A")
    b = make_set(w, "B")
    pa = ship(w, a, "InA", (1.0, 1.0, 1.0))
    pb = ship(w, b, "InB", (-2.0, 7.0, 0.5))
    preroll(w)
    w.play(pa.GetNode())
    w.play(pb.GetNode())

    def beat(w, f):
        pa.SetTranslateXYZ(1.0 + f, 1.0, 1.0)
        pb.SetTranslateXYZ(-2.0, 7.0 + 0.5 * f, 0.5)
        if f == 3:
            App.g_kSetManager.MakeRenderedSet("A")
    return beat


def _teleport(w):
    """The discontinuity guard: a node moved exactly c in one second
    (speed == c: zeroed, the guard is >=), just under c (kept), far over
    c (zeroed), and a ship teleported across the set."""
    from engine.audio import attached_sources
    c = attached_sources.SPEED_OF_SOUND_GU
    s = make_set(w, "A")
    App.g_kSetManager.MakeRenderedSet("A")
    jumper = ship(w, s, "Jumper", (0.0, 0.0, 0.0))
    exact = w.label(Duck((0.0, 0.0, 0.0)), "D", "exact")
    under = w.label(Duck((0.0, 0.0, 0.0)), "D", "under")
    preroll(w)
    w.play(exact)
    w.play(under)
    w.play(jumper.GetNode())
    under_step = c * (1.0 - 2.0 ** -20)

    def beat(w, f):
        w.dt = 1.0
        if f == 1:
            exact.pos = (c, 0.0, 0.0)
            under.pos = (0.0, under_step, 0.0)
        if f == 2:
            exact.pos = (c, 0.0, -c)      # |v| = c again, on z
            under.pos = (0.0, 0.0, 0.0)   # back: |v| just under c
        if f == 3:
            exact.pos = (c, 3.0 * c, -c)  # far over c
            jumper.SetTranslateXYZ(5000.0, -2000.0, 10.0)
        if f == 4:
            jumper.SetTranslateXYZ(5001.0, -2000.0, 10.0)
    return beat


def _guards(w):
    """The Python-node guards: duck nodes whose GetWorldLocation starts
    raising, returning None, returning the engine's chainable stub and
    returning string coordinates (each dropped on that frame), a node
    with no GetWorldLocation at all (dropped on the first pump), a good
    duck moving on through a frame with dt 0 (velocity zero; its position
    still taken as the next frame's previous); then attach's early
    returns (no handle, no node, a stopped handle: nothing added) and a
    handle stopped while attached."""
    from engine.audio import attached_sources
    make_set(w, "G")
    App.g_kSetManager.MakeRenderedSet("G")
    ducks = {m: w.label(Duck((float(k), 1.0, 2.0)), "D", m)
             for k, m in enumerate(("raise", "none", "stub", "text"))}
    good = w.label(Duck((0.0, 0.0, 0.0)), "D", "good")
    bare = w.label(Bare(), "D", "bare")
    preroll(w)
    hs = {m: w.play(d) for m, d in ducks.items()}
    w.play(good)
    w.play(bare)
    late = w.play(good)

    def beat(w, f):
        good.pos = (0.5 * f, -0.25 * f, 0.125 * f)
        if f == 2:
            for m, d in ducks.items():
                d.mode = m
        if f == 3:
            w.dt = 0.0
        if f == 4:
            late.Stop()
            attached_sources.attach(None, good)
            attached_sources.attach(hs["raise"], None)
            attached_sources.attach(late, good)
            attached_sources.attach(hs["none"], good)   # dropped, live: re-added
    return beat


#: name -> (build(world) -> beat, frames).
CASES = {
    "moves": (_moves, 6),
    "lifecycle": (_lifecycle, 8),
    "frames": (_frames, 6),
    "no_view": (_no_view, 5),
    "teleport": (_teleport, 5),
    "guards": (_guards, 6),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_audio_pump_vectors.py",
                             "audio_pump_vectors.json.gz", sys.argv[1:]))
