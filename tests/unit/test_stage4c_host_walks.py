"""The host loop's per-frame deletion pass and active set read the set index,
not every member of every set (native App layer Stage 4c Task 6; spec
docs/superpowers/specs/2026-11-15-native-app-stage4c-rosters-design.md R1,
R4).

- ``host_loop._process_object_deletions``: a frame with nothing flagged is
  one native call (the index's count of flagged objects); otherwise each
  set's flagged identifiers are read from the index WHEN THE PASS REACHES
  THE SET, in slot order (so an object a handler flags in a set not reached
  yet goes this pass, in the old order), and the per-name body is the old
  one, unchanged.
- ``host_loop._resolve_active_set``: the sets holding the player come from
  the index (leaving entries included, as ``_objects`` still holds them),
  tested in ``_sets`` order.

Each is held to its frozen oracle's answers (tests/helpers/
oracle_host_walks.py, deleted by hygiene slice 2.11), recorded in
tests/fixtures/sdk_route_vectors.json.gz
(tests/helpers/answer_stream.py), on seeded scenes (the deletion pass: 12
seeds; the active set: 6 seeds of 150 ops), with Python mutating the scene
during the pass; counting ``_objects`` dicts prove no member is walked in
Python.
"""
import _dauntless_host as _h_obj  # the native record (C runtime phase 2 Task 8)
import gc
import random

import App
import pytest

import _dauntless_host as _h
from engine import host_loop as hl
from engine.appc import objects as objects_mod
from engine.appc import set_index
from engine.appc import warp as warp_mod
from engine.appc.objects import ObjectClass
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass_Create
from tests.helpers import answer_stream as ans

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_stage4c_host_walks.py::"
    "test_active_set_is_the_recorded_answer_across_set_moves":
        "test_stage4c_host_walks.py::"
        "test_active_set_equals_the_oracle_across_set_moves",
    "test_stage4c_host_walks.py::test_deletion_pass_is_the_recorded_pass":
        "test_stage4c_host_walks.py::test_deletion_pass_equals_the_oracle",
    "test_stage4c_host_walks.py::"
    "test_one_flagged_object_held_by_two_sets_goes_as_recorded":
        "test_stage4c_host_walks.py::"
        "test_one_flagged_object_held_by_two_sets_goes_as_the_oracle",
})


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen walks' recorded answers, one stream per test."""
    yield from ans.stream(request, "sdk_route", "host_walks")


def _name(s):
    """A set answer by its name (None for none)."""
    return None if s is None else s.GetName()


@pytest.fixture
def scene():
    """g_kSetManager._sets emptied (and no explicit rendered set) for the
    test, restored after."""
    mgr = App.g_kSetManager
    sets = mgr._sets
    saved = dict(sets)
    saved_rendered = mgr._rendered_set_name
    sets.clear()
    mgr._rendered_set_name = None
    try:
        yield sets
    finally:
        sets.clear()
        sets.update(saved)
        mgr._rendered_set_name = saved_rendered


class _CountingDict(_h.SetMembers):
    """A set's ``_objects`` with every whole-dict read counted (the doors'
    single-key reads and writes are not walks)."""

    walks = 0

    def items(self):
        type(self).walks += 1
        return super().items()

    def values(self):
        type(self).walks += 1
        return super().values()

    def keys(self):
        type(self).walks += 1
        return super().keys()

    def __iter__(self):
        type(self).walks += 1
        return super().__iter__()


def _counted(pSet):
    """Swap `pSet._objects` for a counting copy (same slots, same order:
    the index still mirrors it). A `SetMembers` subclass made by the
    test-only `_h._set_members_copy`: the doors accept a subtype, and refuse
    a plain dict (Stage 7d spec section 6.3)."""
    pSet._objects = _h._set_members_copy(pSet._objects, _CountingDict)
    return pSet


def _label(obj):
    return obj.__dict__.get("_lbl", "?")


# ── The deletion pass ───────────────────────────────────────────────────────

class _World:
    """A seeded scene of sets and members, logging every deletion-pass
    effect by label, with seeded Python ops run inside the pass (from the
    delete broadcast)."""

    MAKERS = ("ship", "ship", "object", "object", "torpedo", "stub")

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.fx = random.Random(seed * 7919 + 1)
        self.log = []
        self.sets = []
        self.pool = []
        self.n = 0
        self.fx_budget = 30

    def fresh(self, stem):
        self.n += 1
        return "%s%d" % (stem, self.n)

    def new_set(self):
        s = SetClass()
        name = self.fresh("Set")
        s.SetName(name)
        s.subscribe(lambda ev, obj, ident, _n=name:
                    self.log.append((ev, _n, ident, _label(obj))))
        App.g_kSetManager._sets[name] = s
        self.sets.append(s)
        return s

    def make(self, flagged=None):
        from engine.appc.projectiles import Torpedo
        what = self.rng.choice(self.MAKERS)
        lbl = self.fresh(what)
        if what == "ship":
            obj = ShipClass_Create(lbl)
        elif what == "object":
            obj = ObjectClass()
        elif what == "torpedo":
            obj = Torpedo()
        else:
            obj = App._NamedStub(lbl)
        obj.__dict__["_lbl"] = lbl
        if flagged is not None and what != "stub":
            obj.SetDeleteMe(flagged)   # before any set holds it: the door
        self.pool.append(obj)
        return obj

    def flaggable(self):
        return [o for o in self.pool if hasattr(type(o), "SetDeleteMe")]

    def entries(self):
        return [(s, k) for s in self.sets for k in list(dict.keys(s._objects))]

    def build(self, ops=60):
        rng = self.rng
        for _ in range(3):
            self.new_set()
        for _ in range(ops):
            held = self.entries()
            op = rng.choice(("add", "add", "add", "flag", "flag", "unflag",
                             "second_name", "overwrite", "readd", "remove",
                             "hide", "order", "flag_unheld"))
            if op in ("overwrite", "readd", "remove", "second_name") and not held:
                op = "add"
            if op == "add":
                rng.choice(self.sets).AddObjectToSet(
                    self.make(flagged=rng.choice((None, None, 1))),
                    self.fresh("id"))
            elif op in ("flag", "unflag"):
                objs = self.flaggable()
                if objs:
                    rng.choice(objs).SetDeleteMe(1 if op == "flag" else 0)
            elif op == "flag_unheld":
                # Flagged while no set holds it, then added: the door reads it.
                obj = self.make()
                if hasattr(type(obj), "SetDeleteMe"):
                    obj.SetDeleteMe(1)
                rng.choice(self.sets).AddObjectToSet(obj, self.fresh("id"))
            elif op == "second_name":
                s, k = rng.choice(held)
                rng.choice(self.sets).AddObjectToSet(s._objects[k],
                                                     self.fresh("alias"))
            elif op == "overwrite":
                s, k = rng.choice(held)
                s.AddObjectToSet(self.make(flagged=rng.choice((None, 1))), k)
            elif op == "readd":
                s, k = rng.choice(held)
                obj = s._objects[k]
                s.RemoveObjectFromSet(k)
                s.AddObjectToSet(obj, k)        # popped, re-added: the end
            elif op == "remove":
                s, k = rng.choice(held)
                s.RemoveObjectFromSet(k)
            elif op == "hide":
                # A mission swap's hide: entries LEAVING, still in _objects.
                set_index.hide_contacts(rng.choice(self.sets))
            else:
                self.order_op(rng)

    def order_op(self, rng):
        sets = App.g_kSetManager._sets
        how = rng.choice(("move_last", "alias", "drop", "new", "back"))
        names = list(sets)
        if how == "move_last" and names:
            k = rng.choice(names)
            sets[k] = sets.pop(k)
        elif how == "alias" and names:
            sets[self.fresh("SetAlias")] = sets[rng.choice(names)]
        elif how == "drop" and names:
            del sets[rng.choice(names)]
        elif how == "new":
            self.new_set()
        else:
            out = [s for s in self.sets
                   if not any(v is s for v in sets.values())]
            if out:
                s = rng.choice(out)
                sets[s.GetName()] = s

    def during_pass(self, obj):
        """Seeded Python ops run from inside the pass (the delete broadcast
        of `obj`), as an SDK ET_DELETE_OBJECT_PUBLIC handler could."""
        fx = self.fx
        for _ in range(fx.choice((0, 1, 1, 2))):
            if self.fx_budget <= 0:
                return
            self.fx_budget -= 1
            held = self.entries()
            op = fx.choice(("flag", "flag", "unflag", "add_flagged",
                            "add_then_flag", "remove", "overwrite",
                            "readd_deleted", "hide", "order"))
            if op in ("remove", "overwrite") and not held:
                op = "add_flagged"
            if op in ("flag", "unflag"):
                objs = self.flaggable()
                if objs:
                    fx.choice(objs).SetDeleteMe(1 if op == "flag" else 0)
            elif op == "add_flagged":
                fx.choice(self.sets).AddObjectToSet(self.make(flagged=1),
                                                    self.fresh("fx"))
            elif op == "add_then_flag":
                o = self.make()
                fx.choice(self.sets).AddObjectToSet(o, self.fresh("fx"))
                if hasattr(type(o), "SetDeleteMe"):
                    o.SetDeleteMe(1)
            elif op == "remove":
                s, k = fx.choice(held)
                s.RemoveObjectFromSet(k)
            elif op == "overwrite":
                s, k = fx.choice(held)
                s.AddObjectToSet(self.make(flagged=fx.choice((None, 1))), k)
            elif op == "readd_deleted":
                # The deleted object, still flagged, under a new name.
                fx.choice(self.sets).AddObjectToSet(obj, self.fresh("back"))
            elif op == "hide":
                set_index.hide_contacts(fx.choice(self.sets))
            else:
                self.order_op(fx)

    def state(self):
        return [(s.GetName(), [(k, _label(o)) for k, o in
                               dict.items(s._objects)])
                for s in self.sets]


_ACTIVE = []


@pytest.fixture
def spies(monkeypatch):
    """The pass's two calls out, logged by label; the delete broadcast also
    runs the active world's in-pass ops."""
    real_silence = warp_mod._silence_ship_weapons
    real_broadcast = objects_mod.broadcast_object_deleted

    def silence(obj):
        if _ACTIVE:
            _ACTIVE[-1].log.append(("silence", _label(obj)))
        real_silence(obj)

    def broadcast(obj):
        real_broadcast(obj)
        if _ACTIVE:
            w = _ACTIVE[-1]
            w.log.append(("deleted", _label(obj)))
            w.during_pass(obj)

    monkeypatch.setattr(warp_mod, "_silence_ship_weapons", silence)
    monkeypatch.setattr(objects_mod, "broadcast_object_deleted", broadcast)
    yield
    _ACTIVE.clear()


def _run(seed, sweep, *, effects=True):
    """Build world `seed`, run `sweep` once, return (log, state); the world
    is taken out of _sets and dropped after."""
    w = _World(seed)
    w.build()
    if not effects:
        w.fx_budget = 0
    w.log.append(("pass",))
    _ACTIVE.append(w)
    try:
        sweep()
    finally:
        _ACTIVE.pop()
    out = (w.log, w.state())
    for s in w.sets:
        s._subscribers.clear()
    App.g_kSetManager._sets.clear()
    del w
    gc.collect()
    return out


@pytest.mark.parametrize("seed", range(12))
def test_deletion_pass_is_the_recorded_pass(scene, spies, seed):
    """Same removals, silences, broadcasts and in-pass ops, in the same
    order, and the same sets after, as the old pass, with Python flagging,
    unflagging, adding, removing, overwriting, hiding and re-ordering sets
    from inside the pass."""
    want = ans.want("the pass")
    got = _run(seed, hl._process_object_deletions)
    assert ans.canon(got) == want
    deleted = sum(1 for e in got[0] if e[0] == "deleted")
    assert deleted > 0, "the seed deleted nothing"


def test_the_seeds_reach_the_in_pass_ops(scene, spies):
    """Coverage of the differential: across the seeds, deletions happen,
    in-pass ops run, and some object flagged during the pass is deleted in
    the same pass."""
    deletions = fx_deleted = 0
    for seed in range(12):
        log, _state = _run(seed, hl._process_object_deletions)
        deleted = [e[1] for e in log if e[0] == "deleted"]
        deletions += len(deleted)
        fx_deleted += sum(1 for lbl in deleted if lbl.startswith(
            ("ship", "object", "torpedo")) and
            any(e[0] == "added" and e[2].startswith("fx") and e[3] == lbl
                for e in log[log.index(("pass",)):]))
    assert deletions > 20
    assert fx_deleted > 0


def test_review_focus_5_flagged_ahead_of_the_pass_goes_in_the_old_order(
        scene, spies):
    """Review Focus 5: an object a handler flags (or adds flagged) in a set
    the pass has not reached yet is deleted THIS pass, in the old order; one
    flagged in a set already passed waits for the next pass; one unflagged
    ahead of the pass stays."""
    def sweep_with(sweep):
        log = []
        a, b = SetClass(), SetClass()
        App.g_kSetManager._sets["A"] = a
        App.g_kSetManager._sets["B"] = b
        objs = {}
        for s, names in ((a, ("a1", "a2", "a3")), (b, ("b1", "b2", "b3"))):
            for n in names:
                o = ObjectClass()
                o.__dict__["_lbl"] = n
                objs[n] = o
                s.AddObjectToSet(o, n)
        objs["a1"].SetDeleteMe(1)
        objs["b2"].SetDeleteMe(1)
        late = ObjectClass()
        late.__dict__["_lbl"] = "late"

        class _W:
            pass
        w = _W()
        w.log = log

        def during_pass(obj):
            if _label(obj) == "a1":
                objs["a3"].SetDeleteMe(1)   # already passed: next pass
                objs["b3"].SetDeleteMe(1)   # ahead: this pass
                objs["b2"].SetDeleteMe(0)   # ahead, unflagged: stays
                late.SetDeleteMe(1)
                b.AddObjectToSet(late, "late")  # ahead, added flagged
        w.during_pass = during_pass
        _ACTIVE.append(w)
        try:
            sweep()
        finally:
            _ACTIVE.pop()
        left = (list(dict.keys(a._objects)), list(dict.keys(b._objects)))
        App.g_kSetManager._sets.clear()
        return [e for e in log if e[0] == "deleted"], left

    want = ans.want("the pass")
    got = sweep_with(hl._process_object_deletions)
    assert got == ([("deleted", "a1"), ("deleted", "b3"),
                    ("deleted", "late")],
                   (["a2", "a3"], ["b1", "b2"]))
    assert ans.canon(got) == want


def test_one_flagged_object_held_by_two_sets_goes_as_recorded(
        scene, spies):
    """Final review: one flagged object held by two sets (and under two
    names in the first) is ONE count in the index but a flagged identifier
    per entry in each set. The pass removes and broadcasts it per entry, set
    by set, in the oracle's order, leaves the same members, and the count
    is back at its base once no set holds it."""
    def sweep_with(sweep):
        gc.collect()
        base = set_index.delete_me_pending()
        log = []
        a, b = SetClass(), SetClass()
        App.g_kSetManager._sets["A"] = a
        App.g_kSetManager._sets["B"] = b
        for name, s in (("A", a), ("B", b)):
            s.subscribe(lambda ev, obj, ident, _n=name:
                        log.append((ev, _n, ident, _label(obj))))
        objs = {}
        for n in ("a1", "both", "a2", "b1"):
            o = ObjectClass()
            o.__dict__["_lbl"] = n
            objs[n] = o
        a.AddObjectToSet(objs["a1"], "a1")
        a.AddObjectToSet(objs["both"], "both")
        a.AddObjectToSet(objs["a2"], "a2")
        a.AddObjectToSet(objs["both"], "alias")
        b.AddObjectToSet(objs["b1"], "b1")
        b.AddObjectToSet(objs["both"], "inB")
        objs["both"].SetDeleteMe(1)
        assert set_index.delete_me_pending() == base + 1
        assert set_index.flagged_identifiers(a) == ["both", "alias"]
        assert set_index.flagged_identifiers(b) == ["inB"]

        class _W:
            pass
        w = _W()
        w.log = log
        w.during_pass = lambda obj: None
        del log[:]
        _ACTIVE.append(w)
        try:
            sweep()
        finally:
            _ACTIVE.pop()
        left = (list(dict.keys(a._objects)), list(dict.keys(b._objects)))
        pending = set_index.delete_me_pending() - base
        for s in (a, b):
            s._subscribers.clear()
        App.g_kSetManager._sets.clear()
        return log, left, pending

    want = ans.want("the pass")
    got = sweep_with(hl._process_object_deletions)
    assert [e for e in got[0] if e[0] in ("silence", "deleted")] == [
        ("silence", "both"), ("deleted", "both"),
        ("silence", "both"), ("deleted", "both"),
        ("silence", "both"), ("deleted", "both")]
    assert got[1:] == ((["a1", "a2"], ["b1"]), 0)
    assert ans.canon(got) == want


def test_a_flagged_pass_walks_no_member_in_python(scene, spies):
    """With objects flagged, the pass reads each reached set's flagged
    identifiers from the index: no set's members are walked in Python."""
    a = _counted(SetClass())
    b = _counted(SetClass())
    App.g_kSetManager._sets["A"] = a
    App.g_kSetManager._sets["B"] = b
    keep = []
    for s, n in ((a, "x"), (a, "y"), (b, "z")):
        o = ObjectClass()
        keep.append(o)
        s.AddObjectToSet(o, n)
    keep[1].SetDeleteMe(1)
    _CountingDict.walks = 0
    hl._process_object_deletions()
    assert _CountingDict.walks == 0
    assert list(dict.keys(a._objects)) == ["x"]
    assert list(dict.keys(b._objects)) == ["z"]


def test_an_unflagged_frame_reads_no_set(scene, monkeypatch):
    """Nothing flagged anywhere: the pass is the index's count, and never
    reads the set manager. (Objects other tests left flagged in sets still
    alive would make the count non-zero, so this checks the count first.)"""
    gc.collect()        # earlier scenes' sets, kept alive only by cycles
    a = _counted(SetClass())
    App.g_kSetManager._sets["A"] = a
    o = ObjectClass()
    a.AddObjectToSet(o, "x")
    if set_index.delete_me_pending():
        pytest.skip("an earlier test left a flagged object in a live set")

    class _Boom:
        def __getattr__(self, name):
            raise AssertionError("the pass read the set manager: " + name)
    monkeypatch.setattr(App, "g_kSetManager", _Boom())
    _CountingDict.walks = 0
    hl._process_object_deletions()
    assert _CountingDict.walks == 0


def test_delete_me_pending_counts_flagged_held_objects(scene):
    """The count follows SetDeleteMe, the door's read, a second name, an
    overwrite of the object's only entry, the last removal and a forgotten
    set."""
    gc.collect()        # earlier scenes' sets, kept alive only by cycles
    base = set_index.delete_me_pending()
    a, b = SetClass(), SetClass()
    App.g_kSetManager._sets["A"] = a
    o = ObjectClass()
    a.AddObjectToSet(o, "x")
    assert set_index.delete_me_pending() == base
    o.SetDeleteMe(1)
    assert set_index.delete_me_pending() == base + 1
    o.SetDeleteMe(1)
    assert set_index.delete_me_pending() == base + 1
    a.AddObjectToSet(o, "x2")               # a second name: one object
    b.AddObjectToSet(o, "y")
    assert set_index.delete_me_pending() == base + 1
    a.AddObjectToSet(o, "x")                # overwrite with itself
    assert set_index.delete_me_pending() == base + 1
    a.RemoveObjectFromSet("x")
    a.RemoveObjectFromSet("x2")
    assert set_index.delete_me_pending() == base + 1
    b.RemoveObjectFromSet("y")              # held by no set: no record
    assert set_index.delete_me_pending() == base
    a.AddObjectToSet(o, "x")                # the door reads the flag
    assert set_index.delete_me_pending() == base + 1
    p = ObjectClass()
    a.AddObjectToSet(p, "x")                # overwrite the only entry
    assert set_index.delete_me_pending() == base
    p.SetDeleteMe(1)
    o.SetDeleteMe(0)
    a.AddObjectToSet(o, "z")
    assert set_index.delete_me_pending() == base + 1
    App.g_kSetManager._sets.clear()
    set_index.forget_set(a)                 # what a set's death runs
    assert set_index.delete_me_pending() == base


def test_flagged_identifiers_are_slot_order_with_leaving_entries(scene):
    """The per-set read: identifiers in _objects order (an overwrite keeps
    its slot, a re-add goes last), an object under two names listed per
    name, a hidden (LEAVING) entry included, an unknown set empty."""
    a = SetClass()
    App.g_kSetManager._sets["A"] = a
    objs = [ObjectClass() for _ in range(4)]
    for i, o in enumerate(objs):
        a.AddObjectToSet(o, "n%d" % i)
    objs[0].SetDeleteMe(1)
    objs[2].SetDeleteMe(1)
    a.AddObjectToSet(objs[2], "alias")
    a.RemoveObjectFromSet("n0")
    a.AddObjectToSet(objs[0], "n0")         # re-added: last
    repl = ObjectClass()
    repl.SetDeleteMe(1)
    a.AddObjectToSet(repl, "n1")            # overwrite keeps the slot
    set_index.hide_contacts(a)
    want = [k for k, o in dict.items(a._objects)
            if _h_obj.object_delete_me(o)]
    assert want == ["n1", "n2", "alias", "n0"]
    assert set_index.flagged_identifiers(a) == want
    assert set_index.flagged_identifiers(SetClass()) == []


# ── The active set ──────────────────────────────────────────────────────────

class _LitWorld:
    """Sets with and without lights/backdrops and a player moving between
    them, seeded."""

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.sets = []
        self.n = 0
        self.player = ShipClass_Create("Player %d" % seed)
        self.others = [ObjectClass() for _ in range(3)]
        for _ in range(4):
            self.new_set()

    def fresh(self, stem):
        self.n += 1
        return "%s%d" % (stem, self.n)

    def new_set(self):
        s = SetClass()
        name = self.fresh("Lit")
        s.SetName(name)
        self.light(s)
        App.g_kSetManager._sets[name] = s
        self.sets.append(s)
        return s

    def light(self, s):
        how = self.rng.choice(("none", "lights", "backdrops"))
        s._lights = [object()] if how == "lights" else []
        s._backdrops = [object()] if how == "backdrops" else []

    def op(self):
        rng = self.rng
        p = self.player
        held = [(s, k) for s in self.sets for k in list(dict.keys(s._objects))]
        mine = [(s, k) for s, k in held if s._objects[k] is p]
        op = rng.choice(("enter", "enter", "second_name", "leave", "move",
                         "overwrite_player", "other", "hide", "relight",
                         "order", "render"))
        if op in ("leave", "overwrite_player") and not mine:
            op = "enter"
        if op == "enter":
            rng.choice(self.sets).AddObjectToSet(p, "player")
        elif op == "second_name":
            rng.choice(self.sets).AddObjectToSet(p, self.fresh("p"))
        elif op == "leave":
            s, k = rng.choice(mine)
            s.RemoveObjectFromSet(k)
        elif op == "move":
            for s, k in mine:
                s.RemoveObjectFromSet(k)
            rng.choice(self.sets).AddObjectToSet(p, "player")
        elif op == "overwrite_player":
            s, k = rng.choice(mine)
            s.AddObjectToSet(rng.choice(self.others), k)
        elif op == "other":
            rng.choice(self.sets).AddObjectToSet(rng.choice(self.others),
                                                 self.fresh("o"))
        elif op == "hide":
            set_index.hide_contacts(rng.choice(self.sets))
        elif op == "relight":
            self.light(rng.choice(self.sets))
        elif op == "render":
            mgr = App.g_kSetManager
            names = list(mgr._sets) + [None, None]
            mgr._rendered_set_name = rng.choice(names)
        else:
            sets = App.g_kSetManager._sets
            how = rng.choice(("move_last", "alias", "drop", "new", "back"))
            names = list(sets)
            if how == "move_last" and names:
                k = rng.choice(names)
                sets[k] = sets.pop(k)
            elif how == "alias" and names:
                sets[self.fresh("Alias")] = sets[rng.choice(names)]
            elif how == "drop" and names:
                del sets[rng.choice(names)]
            elif how == "new":
                self.new_set()
            else:
                out = [s for s in self.sets
                       if not any(v is s for v in sets.values())]
                if out:
                    s = rng.choice(out)
                    sets[s.GetName()] = s
        return op


@pytest.mark.parametrize("seed", range(6))
def test_active_set_is_the_recorded_answer_across_set_moves(scene, seed):
    """After every seeded op (enter, a second name, leave, move, overwrite
    the player's entry, hide, relight, re-order or alias _sets, an explicit
    rendered set), the index answer is the oracle's, for the player and for
    None; and the same inside the removal broadcast of a player leaving
    (its entry LEAVING, still in _objects)."""
    w = _LitWorld(seed)
    checked_leaving = []

    def on_set(ev, obj, ident):
        if ev == "removed" and obj is w.player:
            assert _name(hl._resolve_active_set(w.player)) == ans.want(
                "active set, leaving")
            checked_leaving.append(ident)
    for s in w.sets:
        s.subscribe(on_set)
    answers = set()
    for i in range(150):
        op = w.op()
        for s in w.sets:
            s.subscribe(on_set)
        got = hl._resolve_active_set(w.player)
        # A set by its name: each set a world makes has its own (fresh()).
        assert _name(got) == ans.want("active set"), (i, op)
        assert _name(hl._resolve_active_set(None)) == ans.want(
            "active set, no player")
        answers.add(_name(got))
    assert checked_leaving
    assert len(answers) > 2
    # The name compare above stands in for `is`: sound only while every set
    # the world made has its own name (hygiene 2.11 m5).
    names = [s.GetName() for s in w.sets]
    assert len(set(names)) == len(names) > 2, names


def test_active_set_first_holding_lit_set_in_sets_order(scene):
    """A player in two lit sets: the first in _sets order wins, and moving
    that set last changes the answer; a dark set holding it is passed
    over; a hidden (LEAVING) entry still counts."""
    p = ShipClass_Create("Two Sets")
    a, b, dark = SetClass(), SetClass(), SetClass()
    for s, lit in ((a, True), (b, True), (dark, False)):
        s._lights = [object()] if lit else []
    sets = App.g_kSetManager._sets
    sets["Dark"] = dark
    sets["A"] = a
    sets["B"] = b
    for s in (dark, b, a):
        s.AddObjectToSet(p, "player")
    assert hl._resolve_active_set(p) is a
    sets["A"] = sets.pop("A")
    assert hl._resolve_active_set(p) is b
    set_index.hide_contacts(b)
    assert hl._resolve_active_set(p) is b
    b.RemoveObjectFromSet("player")
    assert hl._resolve_active_set(p) is a


def test_active_set_walks_no_member_in_python(scene):
    """The player's sets come from the index: no set's members are walked
    in Python."""
    p = ShipClass_Create("Counted")
    a = _counted(SetClass())
    b = _counted(SetClass())
    b._lights = [object()]
    App.g_kSetManager._sets["A"] = a
    App.g_kSetManager._sets["B"] = b
    for i in range(5):
        a.AddObjectToSet(ObjectClass(), "a%d" % i)
    b.AddObjectToSet(p, "player")
    _CountingDict.walks = 0
    assert hl._resolve_active_set(p) is b
    assert _CountingDict.walks == 0
