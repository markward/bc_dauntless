"""The per-step ship scan's recorder (native App layer Stage 11+12, Task 0,
R7; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§5 B2 and §9 R7).

``tests/fixtures/step_scan_vectors.json.gz`` is the step scan as recorded
at Task 0 (``native_combat.step_scan``: the native ``combat_step_scan``
over the tick's ships list, then the step's frame table; since Task B2 over
the tick's Ships roster read, held from the list point) over scripted fleets
(:data:`CASES`), built in-process (no mission). Each step of a case takes
the tick's list as the host does (``host_loop._all_ships_for_tick()``, the
native Ships roster, as ``_ships_this_tick``), runs the step's beat (which
may change the world AFTER the list was taken: a ship leaving its set
mid-tick), scans it (:func:`scan`), records ``combat_step_dump()``
(:func:`observe_scan`) and the scan's exclusion counts, then ends the step
(``native_combat.clear_step``).

Per scan: the list as given (labels in order), then the dump: ``taken``,
the kept ships by label with their list index, the excluded rows, the sets
by label, the frame table (per set: the frame key as the label of the
first set in the table with an equal key, ``None`` for frame_of's None;
the anchor by ``float.hex()``) and ``serial`` as its move since the case
began; ``scan_excluded`` per reason since the case began.

Objects by label in creation order (ships and rocks ``O``, sets ``S``;
their BC names in a header). Row handles are never stored (the run's
numbers): each is read back to its object (``combat_row_object``).
Recorded by ``python -m tests.helpers.step_scan_scenes --record``; a moved
vector is BLOCKED after Task 0 (diagnose, then Mark rules), never
re-recorded.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.names = {}

    def label(self, obj, prefix, name):
        lab = self.labels.name(obj, prefix)
        self.names[lab] = name
        return obj

    def handle(self, h):
        """A row handle's object by label (``"gone"``: no live object)."""
        import _dauntless_host as _h
        obj = _h.combat_row_object(h)
        if obj is None:
            return "gone"
        return self.labels.get(obj)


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
    s.SetRadius(1.0)
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    return w.label(s, "O", name)


def rock(w, pSet, name, pos):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(2.0, name=name, hull=1.0e6, mass=100.0)
    r.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(r, name)
    return w.label(r, "O", name)


def ships_for_tick():
    """The tick's list, as the host takes it (``_ships_this_tick``): since
    Stage 11+12 Task B2, ``native_combat.tick_ships()``, the Ships roster
    read once with its handles held for the step's scan."""
    from engine.appc import native_combat
    return native_combat.tick_ships()


def scan():
    """THE scan call: ``native_combat.step_scan()``. B2 retargeted it from
    ``step_scan(ships)`` (the tick's list passed in) to the scan of the
    tick's held roster read (the recorded rows unchanged)."""
    from engine.appc import native_combat
    return native_combat.step_scan()


def observe_scan(w, serial0):
    """THE scan observer (spec §9 R7): ``combat_step_dump()`` by label."""
    import _dauntless_host as _h
    d = _h.combat_step_dump()
    first_of_key = {}
    frames = []
    for set_h, key, ax, ay, az in d["frames"]:
        lab = w.handle(set_h)
        kind = None if key == -1 else first_of_key.setdefault(key, lab)
        frames.append([lab, kind, [float(ax).hex(), float(ay).hex(),
                                   float(az).hex()]])
    return {"taken": bool(d["taken"]),
            "ships": [[w.handle(h), int(i)]
                      for h, i in zip(d["ships"], d["index"])],
            "excluded": [w.handle(h) for h in d["excluded"]],
            "sets": [w.handle(h) for h in d["sets"]],
            "frames": frames,
            "serial": int(d["serial"]) - serial0}


#: The production steps :func:`drive_frame` mirrors, in order: (module,
#: function, production text, driver text). engine/host_loop.py at
#: 83a917154, B2's shape: the whole tick's list (``_run_frame_sim``'s
#: ``_whole_tick``; since Task B2 the tick's roster read, held for the
#: scan), then the combat step's scan and its end (``_advance_combat_step``).
#: The scene's beat sits where the tick's weapons advance runs in
#: production (between the list and the scan: handlers there move, add and
#: delete ships).
PRODUCTION_STEPS = (
    ("engine.host_loop", "_run_frame_sim",
     "_ships_this_tick = _native_combat.tick_ships()",
     "ships_for_tick()"),
    ("engine.host_loop", "_advance_combat_step",
     "_native_combat.step_scan()", "st = scan()"),
    ("engine.host_loop", "_advance_combat_step",
     "_native_combat.clear_step()", "native_combat.clear_step()"),
)
#: What the production steps nest: none in Python. The list is the native
#: Ships roster, read as host_loop._all_ships_for_tick reads it, by
#: native_combat.tick_ships, which is the C step driver since T20 slice
#: 20-I2b (step_drivers.h: combat_step_roster's body; the alias is pinned
#: by tests/unit/test_step_drivers_native.py).
NESTED_STEPS = ()


def drive_frame(w, k, beat, serial0):
    """THE frame driver (review I4): the tick's list, the scene's beat,
    the scan, the observation, the step's end, in :data:`PRODUCTION_STEPS`'
    order (guarded against production); the scan's row."""
    import _dauntless_host as _h
    from engine.appc import native_combat
    ships_for_tick()
    if beat is not None:
        beat(w, k)
    st = scan()
    # The observer (B2 retarget): the list the scan read, the step's
    # _StepScan.ships (the tick's roster read), where it was the list the
    # host passed in.
    row = {"scan": k, "list": [w.labels.get(s) for s in st.ships],
           "ok": bool(st.ok)}
    row.update(observe_scan(w, serial0))
    row["counts"] = {k2: int(v) for k2, v in
                     _h.combat_step_counts()["scan_excluded"].items()}
    native_combat.clear_step()
    return row


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per scan.

    The tick's list is the Ships roster (every ShipClass member of every
    managed set), so a case is only its own fleet when the set manager
    holds only the case's sets, as it did when the vectors were recorded:
    any set an earlier test left in the manager (say a golden scene's
    QuickBattleRegion, its ships row-less after a reset) is set aside for
    the case, checked to leave the roster empty, and put back after it."""
    import _dauntless_host as _h
    from engine.appc import native_combat
    build, scans = case
    w = World()
    rows = []
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    try:
        assert _h.combat_roster_object_list("ships") == []
        native_combat.clear_step()
        _h.combat_step_reset_counts()
        beat = build(w)
        serial0 = _h.combat_step_serial()
        for k in range(scans):
            rows.append(drive_frame(w, k, beat, serial0))
    finally:
        native_combat.clear_step()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        App.g_kSetManager._sets.update(others)
    return [{"names": dict(w.names)}] + rows


# ── The scenes ───────────────────────────────────────────────────────────────

def _fleet(w):
    """Ships and rocks in an unmapped set and in two regions of one
    system (one frame, two anchors), a set with only a rock, an empty set;
    then a ship added (scan 1), a ship moved to another set (scan 2), a
    rock removed (scan 3)."""
    a = make_set(w, "A")
    ona1 = region(w, "Ona", "Ona1")
    ona2 = region(w, "Ona", "Ona2")
    rocks = make_set(w, "Rocks")
    make_set(w, "Empty")
    ship(w, a, "A1", (0.0, 0.0, 0.0))
    rock(w, a, "ARock", (5.0, 0.0, 0.0))
    ship(w, a, "A2", (10.0, 0.0, 0.0))
    ship(w, ona1, "O1", (1.0, 1.0, 1.0))
    rock(w, ona1, "ORock", (2.0, 2.0, 2.0))
    mover = ship(w, ona2, "O2", (3.0, 3.0, 3.0))
    rock(w, rocks, "Lone", (0.0, 0.0, 0.0))

    def beat(w, k):
        if k == 1:
            ship(w, ona2, "Late", (4.0, 4.0, 4.0))
        if k == 2:
            ona2.RemoveObjectFromSet("O2")
            a.AddObjectToSet(mover, "O2")
        if k == 3:
            rocks.RemoveObjectFromSet("Lone")
    return beat


def _mid_tick(w):
    """The tick's list taken, then a ship leaves its set before the scan
    (scan 1); the next tick's list without it (scan 2); a ship deleted
    from its set after the list was taken (scan 3)."""
    a = make_set(w, "A")
    b = make_set(w, "B")
    ship(w, a, "Stay", (0.0, 0.0, 0.0))
    ship(w, a, "Leaver", (1.0, 0.0, 0.0))
    ship(w, b, "Other", (2.0, 0.0, 0.0))
    ship(w, b, "Doomed", (3.0, 0.0, 0.0))
    rock(w, b, "Rock", (4.0, 0.0, 0.0))

    def beat(w, k):
        if k == 1:
            a.RemoveObjectFromSet("Leaver")
        if k == 3:
            b.DeleteObjectFromSet("Doomed")
    return beat


def _rowless(w):
    """A ship with no mirror row (a test's forget_row) among ships and a
    rock: still in the tick's list (the roster lists it), left out by the
    scan."""
    from tests.helpers.rowless import forget_row
    a = make_set(w, "A")
    ship(w, a, "Alpha", (0.0, 0.0, 0.0))
    ghost = ship(w, a, "Ghost", (1.0, 0.0, 0.0))
    rock(w, a, "Rock", (2.0, 0.0, 0.0))
    ship(w, a, "Beta", (3.0, 0.0, 0.0))

    def beat(w, k):
        if k == 1:
            forget_row(ghost)
    return beat


#: name -> (build(world) -> beat(world, scan index), scans).
CASES = {
    "fleet": (_fleet, 4),
    "mid_tick": (_mid_tick, 4),
    "rowless": (_rowless, 3),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_step_scan_vectors.py",
                             "step_scan_vectors.json.gz", sys.argv[1:]))
