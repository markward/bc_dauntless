"""The proximity table BUILD's recorder (native App layer Stage 11+12, Task
0, R6; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§5 B3 and §9 R6).

``tests/fixtures/proximity_build_vectors.json.gz`` records two things from
today's code, in-process (no mission):

* THE BUILT TABLE (:data:`BUILD_CASES`): directed check lists (an anchored
  check with an object listed twice under two trigger types, an
  explicitly-registered check, an anchorless check, a check whose centre
  or object answers ``GetWorldLocation`` itself, a trigger type that is
  neither inside nor outside, sets with and without a manager), then the
  doors between passes (a re-arm patched in place, a radius, a removed
  object, a new set). After each step ONE production pass
  (``planet.evaluate_proximity_checks``, the C pass, building its table
  in C when it is stale; since B3 through GameLoop's proximity stage,
  ``loop._proximity_pass``) and
  :func:`observe_table`: the doors the step and the pass called
  (``proximity_table.touch`` / ``touch_sets``, spied by name), the epoch's
  move in the pass, the table by label (a rebuild is a new label),
  the levels (each set with its check count, ``None`` with no manager)
  and every row in order: check, object (``"WHOLE"`` for a whole-check
  row), explicit anchor, ``where``, ``r2`` by ``float.hex()``, ``want``,
  and the two transform slots the store reads (the centre's, then the
  object's), each by the object that owns it (``0`` for an always-row's
  zero pair);
* THE EPOCH ACROSS A SCRIPTED DEATH (:data:`DEATH_CASES`): FedAttack's
  ``TooFar`` block (a ConditionalAI on ``ConditionInRange``: its proximity
  sphere, anchored on the target) on the ship of ``sdk_ai_world``, then ``ship_death.begin``, the throes run out
  (``ship_death.advance``: ``_mark_dead``'s tree release) and the end of
  linger (``ship_death._remove``), or ``begin`` then ``retire``; after
  each step (a ``gc.collect()`` closing it) the epoch's move since the
  case began and the doors called in it (``proximity_table.touch`` /
  ``touch_sets``, spied by name: every engine door calls them through the
  module attribute).

Objects by label in creation order (sets ``S``, checks ``C``, bodies
``B``, tables ``T``), floats by ``float.hex()``, epochs as deltas (an epoch
is this process's count). Recorded by
``python -m tests.helpers.proximity_build_scenes --record``; a moved vector
is BLOCKED after Task 0 (diagnose, then Mark rules), never re-recorded.
"""
from __future__ import annotations

import gc

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.names = {}
        # A held table's build serial -> the token its label is given.
        self.tables = {}

    def label(self, obj, prefix, name=None):
        lab = self.labels.name(obj, prefix)
        if name is not None:
            self.names[lab] = name
        return obj

    def get(self, obj):
        return self.labels.get(obj)


def _own_class():
    from engine.appc.math import TGPoint3
    from engine.appc.objects import ObjectClass

    class Own(ObjectClass):
        """Answers GetWorldLocation itself: the store cannot test it."""

        def __init__(self, xyz):
            super().__init__()
            self._own = list(xyz)

        def GetWorldLocation(self):
            return TGPoint3(*self._own)
    return Own


def make_set(w, name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return w.label(s, "S", name)


def body(w, pSet, name, pos):
    from engine.appc.ships import ShipClass_Create
    s = ShipClass_Create(name)
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    return w.label(s, "B", name)


def own(w, pSet, name, pos):
    o = _own_class()(pos)
    pSet.AddObjectToSet(o, name)
    return w.label(o, "B", name)


def check(w, pSet, anchor, watched, radius, explicit=False):
    """A check on `pSet`'s manager: anchored by AttachObject (as
    ConditionInRange does), registered with `anchor` (`explicit`), or
    anchorless (`anchor` None); `watched` is [(obj, trigger type)]."""
    from engine.appc.ai import ProximityCheck_Create
    c = w.label(ProximityCheck_Create(900), "C")
    c.SetRadius(radius)
    pm = pSet.GetProximityManager()
    if explicit:
        pm.AddProximityCheck(c, anchor)
    else:
        pm.AddObject(c)
        if anchor is not None:
            anchor.AttachObject(c)
    for obj, tt in watched:
        c.AddObjectToCheckList(obj, tt)
    return c


def _xform_label(w, pair):
    if tuple(pair) == (0, 0):
        return 0
    for obj in w.labels._held:
        xf = getattr(obj, "__dict__", {}).get("_xform")
        if xf is not None and tuple(xf) == tuple(pair):
            return w.get(obj)
    return "<xform>"


def observe_table(w):
    """THE build observer (spec §9 R6): the table the pass holds, as
    rows. Since B3 the build and the table are C's
    (native/src/host/proximity_pass.cc), so this reads C's readbacks:
    ``_h.proximity_table_levels()`` (the held table's build serial and
    its levels) and ``_h.proximity_table_rows()`` (its rows, in R6's
    order: check, object, explicit anchor, where, r2, want, the anchor
    and object slots; a whole-check row is the one with an explicit
    anchor, its object None). A table is labelled by its build serial
    (a rebuild is a new serial, so a new label, as a new ``_Table`` was);
    the rows are the same."""
    import _dauntless_host as _h
    info = _h.proximity_table_levels()
    if info is None:
        return None
    serial, held_levels = info
    levels = [[w.get(s), None if checks is None else len(checks)]
              for s, checks in held_levels]
    rows = []
    for (check, obj, anchor, where, r2, want, a_slot,
         o_slot) in _h.proximity_table_rows():
        rows.append([
            w.get(check),
            "WHOLE" if anchor is not None else w.get(obj),
            w.get(anchor) if anchor is not None else None,
            list(where),
            float(r2).hex(),
            int(want),
            _xform_label(w, a_slot),
            _xform_label(w, o_slot),
        ])
    token = w.tables.setdefault(serial, object())
    return {"table": w.labels.name(token, "T"), "levels": levels,
            "rows": rows}


#: The production step :func:`drive_frame` mirrors: (module, function,
#: production text, driver text). engine/core/loop.py ``GameLoop.tick``'s
#: proximity stage, ``_proximity_pass`` (since B3: the C pass, which builds
#: its table in C when it is stale, then the ProxReport compute timer to the
#: profiler). The rest of the GameLoop tick is not mirrored (no AI, motion
#: or timer runs in these scenes).
PRODUCTION_STEPS = (
    ("engine.core.loop", "GameLoop.tick",
     "_proximity_pass()", "loop._proximity_pass()"),
)
#: What the production step nests: the stage calls the C pass and takes its
#: compute timer; the C pass calls the module's RUN and FINISH.
NESTED_STEPS = (
    ("engine.core.loop", "_proximity_pass", "evaluate_proximity_checks()"),
    ("engine.core.loop", "_proximity_pass",
     "native_combat.site_compute_taken(native_combat.TIMER_PROX_REPORT)"),
    ("engine.appc.proximity_table", "install_pass",
     "_h.proximity_install(_run, _finish_old_way, observe)"),
)


def drive_frame(w, name, step, doors):
    """THE frame driver (review I4): the step (a door, or nothing), then
    the production pass (guarded against production); the step's row."""
    from engine.appc import proximity_table
    from engine.core import loop
    del doors[:]
    step()
    step_doors = list(doors)
    del doors[:]
    e0 = proximity_table.epoch()
    loop._proximity_pass()
    row = {"step": name, "step_doors": step_doors,
           "pass_doors": list(doors),
           "pass_moved_epoch": proximity_table.epoch() - e0}
    row.update(observe_table(w) or {"table": None})
    return row


def run_build(mp, case):
    """Today's rows for a :data:`BUILD_CASES` value: a names header, then
    one row per step."""
    from engine.appc import proximity_table
    w = World()
    rows = []
    doors = []
    try:
        proximity_table.reset()
        _spy_doors(mp, doors)
        steps = case(w)
        for name, step in steps:
            rows.append(drive_frame(w, name, step, doors))
    finally:
        proximity_table.reset()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": dict(w.names)}] + rows


# ── The build scenes ─────────────────────────────────────────────────────────

def _directed(w):
    """Set A: C0 anchored on P (AttachObject) watching Alpha inside,
    Beta outside, Alpha AGAIN outside (both of Alpha's rows take its
    FIRST trigger type) and an Own body (always); C1 registered with an
    explicit anchor (one whole-check row); C2 anchorless (centred on
    itself) watching Gamma under trigger type 2 (want never); C3 anchored
    on an Own centre (every row always). Set B: C4 watching B's ships.
    Set E: no manager until the build creates it. Then the doors: Alpha
    re-armed outside on C0 (patched in place, no rebuild), C0's radius,
    Beta removed from C0, a new set with a check, C2's anchor set."""
    a = make_set(w, "A")
    b = make_set(w, "B")
    make_set(w, "E")
    p = body(w, a, "P", (0.0, 0.0, 0.0))
    alpha = body(w, a, "Alpha", (10.0, 0.0, 0.0))
    beta = body(w, a, "Beta", (0.0, 300.0, 0.0))
    gamma = body(w, a, "Gamma", (0.0, 0.0, 40.0))
    odd = own(w, a, "Odd", (5.0, 5.0, 5.0))
    q = body(w, b, "Q", (1.0, 1.0, 1.0))
    r = body(w, b, "R", (2.0, 2.0, 2.0))
    held = {}

    def init():
        held["c0"] = check(w, a, p, [(alpha, 0), (beta, 1), (alpha, 1),
                                     (odd, 0)], 50.0)
        held["c1"] = check(w, a, p, [(beta, 0)], 20.0, explicit=True)
        held["c2"] = check(w, a, None, [(gamma, 2), (alpha, 0)], 7.5)
        held["c3"] = check(w, a, odd, [(alpha, 0), (beta, 1)], 12.0)
        held["c4"] = check(w, b, q, [(r, 1), (q, 0)], 3.0)

    def new_set():
        d = make_set(w, "D")
        dd = body(w, d, "Dd", (9.0, 9.0, 9.0))
        held["c5"] = check(w, d, dd, [(dd, 0)], 1.0)

    return [
        ("init", init),
        ("quiet", lambda: None),
        ("retrigger", lambda: held["c0"].SetTriggerType(alpha, 1)),
        ("radius", lambda: held["c0"].SetRadius(75.0)),
        ("remove", lambda: held["c0"].RemoveObjectFromCheckList(beta)),
        ("new set", new_set),
        ("anchor", lambda: p.AttachObject(held["c2"])),
    ]


#: name -> build(world) -> [(step name, step()), ...].
BUILD_CASES = {
    "directed": _directed,
}


# ── The death epoch trace ────────────────────────────────────────────────────

def _spy_doors(mp, log):
    from engine.appc import proximity_table
    for name in ("touch", "touch_sets"):
        real = getattr(proximity_table, name)

        def door(real=real, name=name):
            log.append(name)
            return real()
        mp.setattr(proximity_table, name, door)


def _death_world():
    from tests.helpers import sdk_ai_world
    sdk_ai_world.retire_previous_side()
    ships, target = sdk_ai_world.world()
    return ships[0], target


def run_death(mp, case):
    """Today's rows for a :data:`DEATH_CASES` value: one row per step:
    its name, the epoch's move since the case began, the doors called in
    the step."""
    from engine.appc import proximity_table, ship_death
    doors = []
    rows = []
    try:
        ours, target = _death_world()
        _spy_doors(mp, doors)
        e0 = proximity_table.epoch()
        for name, step in case(ours, target):
            del doors[:]
            step()
            gc.collect()
            rows.append({"step": name,
                         "epoch": proximity_table.epoch() - e0,
                         "doors": list(doors)})
    finally:
        ship_death.reset()
        proximity_table.reset()
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return rows


def _install_ai(ours, target):
    """FedAttack's TooFar block, built as the SDK's BuilderCreate19 builds
    it (AI/Compound/FedAttack.py): a ConditionalAI on ConditionInRange
    (its proximity sphere anchored on the target, watching `ours`) around
    a PlainAI Stay, installed on `ours`."""
    from engine.appc.ai import PlainAI_Create
    in_range = App.ConditionScript_Create(
        "Conditions.ConditionInRange", "ConditionInRange", 50.0, "Target",
        ours.GetName())

    def EvalFunc(bInRange):
        if bInRange:
            return App.ArtificialIntelligence.US_DONE
        return App.ArtificialIntelligence.US_ACTIVE
    stay = PlainAI_Create(ours, "Stay")
    stay.SetScriptModule("Stay")
    too_far = App.ConditionalAI_Create(ours, "TooFar")
    too_far.SetInterruptable(1)
    too_far.SetContainedAI(stay)
    too_far.AddCondition(in_range)
    too_far.SetEvaluationFunction(EvalFunc)
    ours.SetAI(too_far)


def _advance_to_dead(ours):
    from engine.appc import ship_death
    ship_death.advance(ship_death.MAX_THROES_DURATION + 1.0)
    assert ours.IsDead(), "the throes did not end"


def _death_advance(ours, target):
    """The death the game runs: the throes, the tree released when they
    end (``_mark_dead``), then the end of linger (``_remove``)."""
    from engine.appc import ship_death
    return [
        ("ai", lambda: _install_ai(ours, target)),
        ("begin", lambda: ship_death.begin(ours)),
        ("throes end", lambda: _advance_to_dead(ours)),
        ("remove", lambda: ship_death._remove(ours)),
    ]


def _death_retire(ours, target):
    """A scripted death: begin, then retire (``_mark_dead`` and
    ``_remove`` in one step)."""
    from engine.appc import ship_death
    return [
        ("ai", lambda: _install_ai(ours, target)),
        ("begin", lambda: ship_death.begin(ours)),
        ("retire", lambda: ship_death.retire(ours)),
    ]


#: name -> steps(ours, target) -> [(step name, step()), ...].
DEATH_CASES = {
    "death_advance": _death_advance,
    "death_retire": _death_retire,
}


#: Every case: name -> (runner, case).
CASES = {}
CASES.update({n: (run_build, c) for n, c in BUILD_CASES.items()})
CASES.update({n: (run_death, c) for n, c in DEATH_CASES.items()})


def run(mp, case):
    runner, c = case
    return runner(mp, c)


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_proximity_build_vectors.py",
                             "proximity_build_vectors.json.gz",
                             sys.argv[1:]))
