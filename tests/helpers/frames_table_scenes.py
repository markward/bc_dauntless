"""The frames table's recorder (native App layer Stage 11+12, Task 0, R8;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §4
A3 and §9 R8).

``tests/fixtures/frames_table_vectors.json`` is today's
``engine.systems.frames`` answer for every set of scripted systems
(:data:`CASES`), built in-process (no mission), step by step across the
writes that can move a set's frame: a region module's ``Initialize`` (the
region hook's ``mark_mapped``), a direct ``region_hooks.mark_mapped``,
``SetClass.SetName`` (a mapped set renamed out of the map and back, an
unmapped set renamed onto a region's name) and ``resolve.reset_cache``.

After every step (:func:`observe_frames`), per set in creation order:
``frame_of``'s key CLASS -- ``"own"`` (the set's own one-set frame) or
``["system", <label>]``, the label of the first-created set whose frame
key is equal (a frame key is this process's value, never stored: only
"same frame as label X") -- and its anchor by ``float.hex()``; then
``offset_between(a, b)`` for every ordered pair (``None``: different
frames).

Sets by label in creation order (``S0``, ``S1``, ...; their BC names in a
header). Recorded by ``python -m tests.helpers.frames_table_scenes
--record``; a moved vector is BLOCKED after Task 0 (diagnose, then Mark
rules), never re-recorded.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.sets = []
        self.names = {}

    def add(self, pSet, name):
        lab = self.labels.name(pSet, "S")
        self.sets.append(pSet)
        self.names[lab] = name
        return pSet


def make_set(w, name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return w.add(s, name)


def region(w, system, name):
    from tests.helpers.mapped_regions import load_region
    return w.add(load_region(system, name), name)


def _hx3(t):
    return [float(c).hex() for c in t]


def observe_frames(w):
    """THE frames observer (spec §9 R8): per set, ``[label, key class,
    anchor hex]``, then every ordered pair's ``offset_between``. Track A's
    A3 keeps ``frames.frame_of`` / ``offset_between`` as the Python API
    and ties the Set row's frame to it by a parity test; if a task makes
    the row the only source, it retargets exactly this function to the
    row's readback (same rows)."""
    from engine.systems import frames
    first_of_key = {}
    rows = []
    for s in w.sets:
        lab = w.labels.get(s)
        f = frames.frame_of(s)
        if f is None:
            rows.append([lab, None, None])
            continue
        if f.key[0] == "set":
            assert f.key[1] is s
            kind = "own"
        else:
            kind = ["system", first_of_key.setdefault(f.key, lab)]
        rows.append([lab, kind, _hx3(f.anchor_gu)])
    offsets = []
    for a in w.sets:
        for b in w.sets:
            off = frames.offset_between(a, b)
            offsets.append([w.labels.get(a), w.labels.get(b),
                            None if off is None else _hx3(off)])
    return {"frames": rows, "offsets": offsets}


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per step."""
    w = World()
    rows = []
    try:
        for name, step in case(w):
            step()
            row = {"step": name}
            row.update(observe_frames(w))
            rows.append(row)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": dict(w.names)}] + rows


# ── The scenes ───────────────────────────────────────────────────────────────

def _ona(w):
    """Ona: two regions loaded through their modules (mapped, one system
    frame, distinct anchors), a plain set (own), a set carrying the third
    region's NAME but never mapped (own: frame_of reads the mapped flag),
    then mapped by hand (now the system's), a mapped region renamed out of
    the map (own) and back (system), an unmapped set renamed onto a
    region's name (still own), and the resolver's cache dropped (same
    answers)."""
    from engine.systems import region_hooks, resolve
    held = {}

    def init():
        held["ona1"] = region(w, "Ona", "Ona1")
        held["ona2"] = region(w, "Ona", "Ona2")
        held["deep"] = make_set(w, "DeepSpace")
        held["ona3"] = make_set(w, "Ona3")
        held["plain"] = make_set(w, "Plain")

    return [
        ("init", init),
        ("mark_mapped Ona3", lambda: region_hooks.mark_mapped(held["ona3"])),
        ("rename Ona2 out", lambda: held["ona2"].SetName("Renamed")),
        ("rename Ona2 back", lambda: held["ona2"].SetName("Ona2")),
        ("rename Plain onto Ona1",
         lambda: held["plain"].SetName("Ona1")),
        ("rename Plain onto Vesuvi4",
         lambda: held["plain"].SetName("Vesuvi4")),
        ("reset_cache", resolve.reset_cache),
    ]


def _two_systems(w):
    """Two systems side by side (Vesuvi and Belaruz regions, mapped):
    never one frame; a Vesuvi region renamed to a Belaruz region's name
    while mapped moves into Belaruz's frame at that region's anchor; an
    unmapped set marked mapped under a name in no map stays own."""
    from engine.systems import region_hooks
    held = {}

    def init():
        held["v4"] = region(w, "Vesuvi", "Vesuvi4")
        held["v5"] = region(w, "Vesuvi", "Vesuvi5")
        held["b1"] = region(w, "Belaruz", "Belaruz1")
        held["arena"] = make_set(w, "Arena")

    return [
        ("init", init),
        ("rename Vesuvi5 to Belaruz2",
         lambda: held["v5"].SetName("Belaruz2")),
        ("mark_mapped Arena",
         lambda: region_hooks.mark_mapped(held["arena"])),
        ("rename Arena to Belaruz3",
         lambda: held["arena"].SetName("Belaruz3")),
    ]


#: name -> build(world) -> [(step name, step()), ...].
CASES = {
    "ona": _ona,
    "two_systems": _two_systems,
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_frames_table_vectors.py",
                             "frames_table_vectors.json", sys.argv[1:]))
