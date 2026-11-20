"""The attached-sound pump's recorder (native App layer Stage 11+12, Task 0,
R4; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E1 and §9 R4).

``tests/fixtures/audio_pump_vectors.json.gz`` is today's
``engine.audio.attached_sources.pump(dt)`` over scripted scenes
(:data:`CASES`), built in-process (no mission) on the audio system's NULL
backend (``_dauntless_host.audio.init(backend="null")``, as the audio
tests run it). Each frame: the scene's beat (moves, a freed owner, a
finished source, a re-attach, a set change, ...), then ONE
``attached_sources.pump(dt)`` (the scene's dt).

Per frame: the null backend's call log for the pump (its test readback,
``_dauntless_host.audio.debug_command_log()``; native/src/audio
NullBackend ``LoggedCall``s), each call as ``[op, source, f...]`` with
the source by label and every float by ``float.hex()``; then
:func:`observe_attached`, the attached table in order.

Sources by label in play order (``H0``, ``H1``, ...: the null backend
hands its source handles out in that order from 1 after each init, so a
handle in the log maps to the label that played it); objects by label
(``O0``..., their BC names in a header; ducks ``D0``...). Recorded by
``python -m tests.helpers.audio_pump_scenes --record``; a moved vector is
BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
from __future__ import annotations

import gc
import struct

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1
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
        self.dt = DT

    def label(self, obj, prefix, name):
        lab = self.labels.name(obj, prefix, hold=(prefix != "O"))
        self.names[lab] = name
        return obj

    def play(self):
        """One looping positional source (not attached yet), labelled."""
        from engine.audio.tg_sound import _PlayingSound
        a = _audio()
        pid = a.play("Pump", looping=True, gain=1.0, category="SFX",
                     position=None, force_non_positional=False)
        assert pid, "the null backend refused a play"
        h = _PlayingSound(pid)
        lab = self.labels.name(h, "H")
        self.handles.append(h)
        self.sources[len(self.sources) + 1] = lab
        return h


class Duck:
    """A node that is no _ObjectNodeRef: the pump reads its
    GetWorldLocation (and GetContainingSet when it has one)."""

    def __init__(self, pos, pSet=None):
        self.pos = pos
        self._set = pSet

    def GetWorldLocation(self):
        from engine.appc.math import TGPoint3
        return TGPoint3(*self.pos)


class SetDuck(Duck):
    def GetContainingSet(self):
        return self._set


def _call(w, c):
    op = c["op"]
    if op in ("set_position", "set_velocity"):
        return [op, w.sources.get(c["u"][0], "?%d" % c["u"][0])] + [
            float(x).hex() for x in c["f"][:3]]
    return [op, list(c["u"]), [float(x).hex() for x in c["f"]],
            list(c["b"])]


def observe_attached(w):
    """THE attached-table observer (spec §9 R4): ``[source label, prev
    position hex or None]`` per entry in the table's order. The task that
    makes the table native (E1, ``audio_attach.{h,cc}``) retargets exactly
    this function to its readback (same rows)."""
    from engine.audio import attached_sources
    rows = []
    for entry in attached_sources._attached.values():
        prev = entry.prev_pos
        rows.append([w.labels.get(entry.handle),
                     None if prev is None else [float(x).hex()
                                                for x in prev]])
    return rows


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per frame."""
    from engine.audio import attached_sources, scene_scope
    from engine.audio.tg_sound import (init_audio_for_tests,
                                       shutdown_audio_for_tests)
    build, frames = case
    a = _audio()
    attached_sources.reset_for_tests()
    init_audio_for_tests()
    w = World()
    rows = []
    try:
        assert a.load_sound("pump.wav", "Pump", _wav(), True)
        beat = build(w)
        for f in range(frames):
            w.dt = DT
            if beat is not None:
                beat(w, f)
            a.clear_command_log()
            attached_sources.pump(w.dt)
            log = [_call(w, c) for c in a.debug_command_log()]
            rows.append({"frame": f, "dt": float(w.dt).hex(), "calls": log,
                         "attached": observe_attached(w)})
    finally:
        attached_sources.reset_for_tests()
        scene_scope.reset_for_tests()
        shutdown_audio_for_tests()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": dict(w.names)}] + rows


# ── Scene parts ──────────────────────────────────────────────────────────────

def make_set(name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def ship(w, pSet, name, pos):
    from engine.appc.ships import ShipClass_Create
    s = ShipClass_Create(name)
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    return w.label(s, "O", name)


def attach(w, node):
    from engine.audio import attached_sources
    h = w.play()
    attached_sources.attach(h, node)
    return h


# ── The scenes ───────────────────────────────────────────────────────────────

def _moves(w):
    """Two ships' sources in the viewed set (one still, one flying), a
    duck node with no set and a duck in the viewed set: positions and the
    per-frame velocity (zero on the first pump)."""
    s = make_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    still = ship(w, s, "Still", (5.0, -3.0, 2.0))
    flyer = ship(w, s, "Flyer", (100.0, 0.0, 0.0))
    attach(w, still.GetNode())
    attach(w, flyer.GetNode())
    loose = w.label(Duck((1.5, 2.5, -0.5)), "D", "loose")
    attach(w, loose)
    member = w.label(SetDuck((0.0, 40.0, 0.0), s), "D", "member")
    attach(w, member)

    def beat(w, f):
        flyer.SetTranslateXYZ(100.0 + 0.9 * f, 0.37 * f * f, -0.11 * f)
        loose.pos = (1.5 - 0.25 * f, 2.5, -0.5 + 0.125 * f)
        if f >= 3:
            member.pos = (0.0, 40.0 + 2.0 * (f - 3), 0.0)
    return beat


def _lifecycle(w):
    """A finished source (dead pid) dropped; an owner deleted from its
    set and collected (the node's weak ref None) dropped; a handle stopped (detached); a handle re-attached to
    another node (replaced in place: its order kept, its previous position
    forgotten); a new source attached late (at the end)."""
    s = make_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    order = ("Done", "Freed", "Stopped", "Moved", "Target", "Late")
    base = {n: 10.0 * k for k, n in enumerate(order)}
    w.ships = {n: ship(w, s, n, (base[n], 0.0, 0.0)) for n in order}
    hs = {n: attach(w, w.ships[n].GetNode())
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
            attach(w, w.ships["Late"].GetNode())
    return beat


def _frames(w):
    """Frames: the viewed set is a mapped region; a source in the sibling
    region (shifted by the anchors' offset), one in the viewed region, one
    in an unmapped set (another frame: dropped); then nothing viewed (raw
    coordinates for every node with a set); a node with no set is raw
    throughout."""
    from tests.helpers.mapped_regions import load_region
    ona1 = load_region("Ona", "Ona1")
    ona2 = load_region("Ona", "Ona2")
    other = make_set("Elsewhere")
    App.g_kSetManager.MakeRenderedSet("Ona1")
    here = ship(w, ona1, "Here", (1.0, 2.0, 3.0))
    sibling = ship(w, ona2, "Sibling", (-4.0, 5.0, 6.0))
    away = ship(w, other, "Away", (7.0, 8.0, 9.0))
    later = ship(w, other, "Later", (0.5, 0.5, 0.5))
    attach(w, here.GetNode())
    attach(w, sibling.GetNode())
    attach(w, away.GetNode())
    attach(w, w.label(Duck((3.0, 3.0, 3.0)), "D", "setless"))

    def beat(w, f):
        here.SetTranslateXYZ(1.0 + f, 2.0, 3.0)
        sibling.SetTranslateXYZ(-4.0, 5.0 + f, 6.0)
        later.SetTranslateXYZ(0.5 + f, 0.5, 0.5)
        if f == 2:
            App.g_kSetManager.ClearRenderedSet()
            attach(w, later.GetNode())
        if f == 4:
            App.g_kSetManager.MakeRenderedSet("Elsewhere")
    return beat


def _teleport(w):
    """The discontinuity guard: a node moved exactly c in one second
    (speed == c: zeroed, the guard is >=), just under c (kept), far over
    c (zeroed), and a ship teleported across the set."""
    from engine.audio import attached_sources
    c = attached_sources.SPEED_OF_SOUND_GU
    s = make_set("A")
    App.g_kSetManager.MakeRenderedSet("A")
    jumper = ship(w, s, "Jumper", (0.0, 0.0, 0.0))
    exact = w.label(Duck((0.0, 0.0, 0.0)), "D", "exact")
    under = w.label(Duck((0.0, 0.0, 0.0)), "D", "under")
    attach(w, exact)
    attach(w, under)
    attach(w, jumper.GetNode())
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


#: name -> (build(world) -> beat, frames).
CASES = {
    "moves": (_moves, 6),
    "lifecycle": (_lifecycle, 8),
    "frames": (_frames, 6),
    "teleport": (_teleport, 5),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_audio_pump_vectors.py",
                             "audio_pump_vectors.json.gz", sys.argv[1:]))
