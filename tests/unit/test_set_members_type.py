"""`_h.SetMembers`: the read-only dict subtype a SetClass holds as
`_objects` and `_non_torpedo`, written only by the three native membership
doors (`_h.set_door_add` / `set_door_leaving` / `set_door_pop`), which write
the dict(s) and the native SetIndex in one call.

Spec docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
§2.1 (the type), §2.2 (the doors, re-entrancy), §6.4 (these tests).
"""
from tests.helpers import obj_ids  # noqa: E402
import copy
import gc
import pickle
import types
import weakref

import App
import _dauntless_host as _h
import pytest

from engine.appc import set_index
from engine.appc.projectiles import Torpedo
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass_Create
from engine.core import ids


def _members(**items):
    """A SetMembers holding `items`, in order (the test-only copy)."""
    return _h._set_members_copy(items, _h.SetMembers)


# ── The type ────────────────────────────────────────────────────────────────

def test_a_set_holds_both_names_as_set_members():
    s = SetClass()
    assert type(s._objects) is _h.SetMembers
    assert type(s._non_torpedo) is _h.SetMembers
    assert s._objects is not s._non_torpedo
    assert isinstance(s._objects, dict)
    assert _h.SetMembers.__base__ is dict


@pytest.mark.parametrize("mutate", [
    lambda m: m.__setitem__("k", 1),
    lambda m: m.__delitem__("a"),
    lambda m: m.pop("a"),
    lambda m: m.pop("a", None),
    lambda m: m.popitem(),
    lambda m: m.clear(),
    lambda m: m.update({"k": 1}),
    lambda m: m.update(k=1),
    lambda m: m.setdefault("k", 1),
    lambda m: m.__ior__({"k": 1}),
    lambda m: m.__reduce__(),
    lambda m: m.__reduce_ex__(2),
    lambda m: m.__init__({"k": 1}),
    lambda m: m.__init__(k=1),
], ids=["setitem", "delitem", "pop", "pop_default", "popitem", "clear",
        "update", "update_kw", "setdefault", "ior", "reduce", "reduce_ex",
        "init_arg", "init_kw"])
def test_every_mutator_is_refused(mutate):
    m = _members(a=1, b=2)
    with pytest.raises(TypeError):
        mutate(m)
    assert list(m.items()) == [("a", 1), ("b", 2)]


def test_the_statement_forms_are_refused():
    m = _members(a=1)
    with pytest.raises(TypeError):
        m["k"] = 1
    with pytest.raises(TypeError):
        del m["a"]
    with pytest.raises(TypeError):
        m |= {"k": 1}
    assert dict(m) == {"a": 1}


def test_construction_takes_no_arguments():
    assert len(_h.SetMembers()) == 0
    with pytest.raises(TypeError):
        _h.SetMembers({"a": 1})
    with pytest.raises(TypeError):
        _h.SetMembers(a=1)
    with pytest.raises(TypeError):
        _h.SetMembers([("a", 1)])
    with pytest.raises(TypeError):  # fromkeys writes through __setitem__
        _h.SetMembers.fromkeys(["a"])


def test_pickle_and_copy_are_refused():
    m = _members(a=1)
    with pytest.raises(TypeError):
        pickle.dumps(m)
    with pytest.raises(TypeError):
        copy.copy(m)
    with pytest.raises(TypeError):
        copy.deepcopy(m)


def test_every_read_works_and_copies_are_plain_dicts():
    m = _members(a=1, b=2)
    assert m.get("a") == 1 and m.get("z") is None and m["b"] == 2
    assert "a" in m and "z" not in m
    assert len(m) == 2 and bool(m) and not bool(_h.SetMembers())
    assert list(m) == ["a", "b"]
    assert list(m.keys()) == ["a", "b"] and list(m.values()) == [1, 2]
    assert list(m.items()) == [("a", 1), ("b", 2)]
    assert m == {"a": 1, "b": 2}
    assert repr(m) == "{'a': 1, 'b': 2}"
    for c in (m.copy(), dict(m), m | {"c": 3}, {"c": 3} | m):
        assert type(c) is dict
    assert m.copy() == {"a": 1, "b": 2}
    with pytest.raises(KeyError):
        m["z"]


def test_views_are_live():
    s = SetClass()
    keys, values, items = s._objects.keys(), s._objects.values(), s._objects.items()
    a = types.SimpleNamespace()
    s.AddObjectToSet(a, "A")
    assert list(keys) == ["A"] and list(values) == [a]
    assert list(items) == [("A", a)]


def test_set_members_copy_makes_the_given_subclass():
    class Counting(_h.SetMembers):
        reads = 0

        def values(self):
            type(self).reads += 1
            return super().values()

    src = SetClass()
    a, b = types.SimpleNamespace(), types.SimpleNamespace()
    src.AddObjectToSet(a, "A")
    src.AddObjectToSet(b, "B")
    c = _h._set_members_copy(src._objects, Counting)
    assert type(c) is Counting
    assert list(c.items()) == [("A", a), ("B", b)]
    list(c.values())
    assert Counting.reads == 1
    with pytest.raises(TypeError):
        c["X"] = a
    with pytest.raises(TypeError):
        _h._set_members_copy({}, dict)


# ── The doors refuse a rebound dict ─────────────────────────────────────────

@pytest.mark.parametrize("name", ["_objects", "_non_torpedo"])
def test_a_door_refuses_a_rebound_dict(name):
    s = SetClass()
    s.AddObjectToSet(types.SimpleNamespace(), "A")
    setattr(s, name, dict(getattr(s, name)))  # tests may rebind; engine may not
    with pytest.raises(TypeError, match="a rebound _objects"):
        s.AddObjectToSet(types.SimpleNamespace(), "B")
    with pytest.raises(TypeError, match="a rebound _objects"):
        s.RemoveObjectFromSet("A")


def test_a_door_accepts_a_set_members_subclass():
    class Sub(_h.SetMembers):
        pass

    s = SetClass()
    a = types.SimpleNamespace()
    s.AddObjectToSet(a, "A")
    s._objects = _h._set_members_copy(s._objects, Sub)
    b = types.SimpleNamespace()
    s.AddObjectToSet(b, "B")
    assert type(s._objects) is Sub
    assert list(s._objects.items()) == [("A", a), ("B", b)]
    assert s.RemoveObjectFromSet("A") is a
    assert list(s._objects.items()) == [("B", b)]
    assert _h.set_index_entry_count(s) == 1


# ── The door flags (spec §2.2) ──────────────────────────────────────────────

def _rec(obj):
    return set_index.record_args(obj)


def test_record_args_are_the_ten_values():
    ship = ShipClass_Create("Rec")
    other = ShipClass_Create("Target")
    ship.SetTarget(other)
    rec = set_index.record_args(ship)
    assert rec == (True, True, other.GetObjID(), ship.GetObjID(), False,
                   set_index._handle(ship), False, False, False, False)
    t = Torpedo()
    assert set_index.record_args(t)[0:2] == (False, False)
    assert set_index.record_args(t)[9] is True
    assert set_index.record_args(types.SimpleNamespace()) == (
        False, False, -1, -1, False, -1, False, False, False, False)
    assert (set_index.NT_CHANGED, set_index.CONTACT, set_index.DEFERRED) == (1, 2, 4)


def test_the_add_door_flags():
    s = SetClass()
    ship, torp = ShipClass_Create("F"), Torpedo()
    nt, contact = set_index.NT_CHANGED, set_index.CONTACT
    assert _h.set_door_add(s, "F", ship, _rec(ship)) == nt | contact
    assert _h.set_door_add(s, "F", ship, _rec(ship)) == nt  # seen already
    assert _h.set_door_add(s, "T", torp, _rec(torp)) == 0  # torpedo, absent
    # A torpedo over a non-torpedo pops it from _non_torpedo; the ship
    # leaves the contact view.
    assert _h.set_door_add(s, "F", torp, _rec(torp)) == nt | contact
    assert list(s._non_torpedo) == []
    s.RemoveObjectFromSet("T")
    s.RemoveObjectFromSet("F")


def test_a_non_torpedo_over_a_torpedo_rebuilds_non_torpedo_in_place():
    s = SetClass()
    a, b, c = (types.SimpleNamespace() for _ in range(3))
    t = Torpedo()
    nt = s._non_torpedo
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(t, "Slot")
    s.AddObjectToSet(c, "C")
    assert list(nt.items()) == [("A", a), ("C", c)]
    assert _h.set_door_add(s, "Slot", b, _rec(b)) == set_index.NT_CHANGED
    assert s._non_torpedo is nt  # in place: same object
    assert list(nt.items()) == [("A", a), ("Slot", b), ("C", c)]
    assert list(s._objects.items()) == [("A", a), ("Slot", b), ("C", c)]


def test_the_removal_doors_flags():
    s = SetClass()
    ship = ShipClass_Create("R")
    torp = Torpedo()
    s.AddObjectToSet(ship, "R")
    s.AddObjectToSet(torp, "T")
    assert _h.set_door_leaving(s, "R") == set_index.CONTACT
    assert _h.set_door_leaving(s, "R") == 0  # already hidden
    absent = object()
    assert _h.set_door_pop(s, "R", absent) == (ship, set_index.NT_CHANGED)
    assert _h.set_door_pop(s, "T", absent) == (torp, 0)
    assert _h.set_door_pop(s, "T", absent) == (absent, 0)
    assert _h.set_door_pop(s, None, absent) == (absent, 0)
    assert _h.set_door_pop(s, 7, absent) == (absent, 0)
    assert len(s._objects) == 0 == _h.set_index_entry_count(s)
    s.AddObjectToSet(ship, "R")
    # Popped while visible: the contact view changes at the pop.
    assert _h.set_door_pop(s, "R", absent) == (
        ship, set_index.NT_CHANGED | set_index.CONTACT)
    with pytest.raises(TypeError):
        _h.set_door_pop(s, [], absent)  # unhashable, as dict.pop raises


def test_holds_counts_leaving_entries():
    s = SetClass()
    a = types.SimpleNamespace()
    s.AddObjectToSet(a, "A")
    assert _h.set_index_holds(s, a)
    _h.set_door_leaving(s, "A")
    assert _h.set_index_holds(s, a)
    s.RemoveObjectFromSet("A")
    assert not _h.set_index_holds(s, a)
    assert not _h.set_index_holds(SetClass(), a)


# ── Lifetime ────────────────────────────────────────────────────────────────

def _clear_other_holders():
    import engine.host_loop as hl
    from engine.appc import contact_index
    from engine.core import ids
    hl.reset_mission_state(None)
    contact_index.reset()
    obj_ids.strong_clear()
    gc.collect()


def test_a_set_ship_cycle_is_collected_and_forgotten():
    s = SetClass()
    ship = ShipClass_Create("Cyc")
    s.AddObjectToSet(ship, "Cyc")  # ship._containing_set is s: a cycle
    key = id(s)
    refs = [weakref.ref(s), weakref.ref(ship)]
    del s, ship
    _clear_other_holders()
    assert [r() for r in refs] == [None, None]
    assert _h.set_index_key_state(key) == {
        "set": False, "watched": False, "entries": 0, "held_by": 0}


def test_a_door_inside_a_values_loop_raises():
    s = SetClass()
    for n in "ABC":
        s.AddObjectToSet(types.SimpleNamespace(), n)
    with pytest.raises(RuntimeError):
        for _o in s._objects.values():
            s.AddObjectToSet(types.SimpleNamespace(), "New")
    with pytest.raises(RuntimeError):
        for _k in s._objects:
            s.RemoveObjectFromSet("A")


# ── Re-entrancy (spec §2.2, §4.1) ───────────────────────────────────────────

class _Obj(_h.NativeBase):
    """A member with a unique mirror handle, so the index's handle list
    names each entry's object in slot order."""
    n = 0

    def __init__(self):
        _Obj.n += 1
        _h.native_set_handle(self, 10_000 + _Obj.n)


def _make(torpedo=False):
    return Torpedo() if torpedo else _Obj()


def _agree(s):
    """The dicts and the index agree: same entries, same order (torpedoes
    have no handle: -1), and `_non_torpedo` is `_objects` without
    torpedoes, in order."""
    objs = list(s._objects.items())
    if _h.set_index_handles(s) != [set_index._handle(o) for _k, o in objs]:
        return False
    if _h.set_index_entry_count(s) != len(objs):
        return False
    want = [(k, o) for k, o in objs if not isinstance(o, Torpedo)]
    have = list(s._non_torpedo.items())
    return len(want) == len(have) and all(
        a[0] == b[0] and a[1] is b[1] for a, b in zip(want, have))


class _Collecting(type):
    """A class whose isinstance, while armed, runs a full collection: the
    add door re-tests its member against every bucket of the set AFTER the
    dicts and the index core agree, so the collection runs inside it."""
    armed = False

    def __instancecheck__(cls, obj):
        if _Collecting.armed:
            gc.collect()
        return False


class _Bucket(metaclass=_Collecting):
    pass


def test_a_collection_inside_each_door_sees_dicts_and_index_agree():
    s = SetClass()
    for i in range(4):
        s.AddObjectToSet(_make(torpedo=i == 2), "m%d" % i)
    set_index.class_objects(s, _Bucket)  # a bucket whose test collects
    bad, seen = [], [0]

    def cb(phase, _info):
        if phase == "start":
            seen[0] += 1
            if not _agree(s):
                bad.append((list(s._objects), _h.set_index_handles(s)))

    gc.collect()
    gc.callbacks.append(cb)
    old = gc.get_threshold()
    # Threshold 1 as well: a collection at any GC allocation in or around
    # the removal doors (the pop door's returned tuple).
    gc.set_threshold(1, 1, 1)
    _Collecting.armed = True
    try:
        for step in range(30):
            junk = []
            junk.append(junk)  # garbage for every collection
            del junk
            name = "m%d" % (step % 6)
            if step % 3 == 2:
                s.RemoveObjectFromSet(name)
            else:
                s.AddObjectToSet(_make(torpedo=step % 4 == 1), name)
    finally:
        _Collecting.armed = False
        gc.set_threshold(*old)
        gc.callbacks.remove(cb)
    assert seen[0] >= 20  # at least every add door collected
    assert bad == []
    assert _agree(s)


class _Reenters(_h.NativeBase):
    """A member whose finaliser runs a door on the same set, and checks the
    dicts and the index agree when it starts."""
    ran = []

    def __init__(self, s, door):
        _h.native_set_handle(self, 30_000 + len(_Reenters.ran) * 100 + id(self) % 97)
        self.s = s
        self.door = door

    def __del__(self):
        _Reenters.ran.append(_agree(self.s))
        self.door(self.s)


class _ReentersTorpedo(Torpedo):
    """A torpedo whose finaliser runs a door on the same set."""

    def __init__(self, s, door):
        super().__init__()
        self.s = s
        self.door = door

    def __del__(self):
        _Reenters.ran.append(_agree(self.s))
        self.door(self.s)


def test_a_door_run_by_a_finaliser_inside_a_door_leaves_them_agreeing():
    s = SetClass()
    keep = [_make() for _ in range(3)]
    for i, o in enumerate(keep):
        s.AddObjectToSet(o, "k%d" % i)
    _Reenters.ran = []
    # 1. The overwritten value's finaliser re-adds under another name.
    s.AddObjectToSet(
        _Reenters(s, lambda st: st.AddObjectToSet(keep[0], "again")), "victim")
    s.AddObjectToSet(_make(), "victim")  # drops the only reference
    assert _Reenters.ran == [True] and _agree(s)
    assert s._objects["again"] is keep[0]
    # 2. The popped value's finaliser removes another entry.
    s.AddObjectToSet(_Reenters(s, lambda st: st.RemoveObjectFromSet("k1")),
                     "victim2")
    s.RemoveObjectFromSet("victim2")
    assert _Reenters.ran == [True, True] and _agree(s)
    assert "k1" not in s._objects
    # 3. A torpedo over a non-torpedo whose finaliser adds: _non_torpedo's
    #    dropped value is released after the door.
    s.AddObjectToSet(
        _Reenters(s, lambda st: st.AddObjectToSet(_make(), "nt")), "slot")
    s.AddObjectToSet(Torpedo(), "slot")
    assert _Reenters.ran == [True, True, True] and _agree(s)
    # 4. A non-torpedo over a torpedo whose `_objects` entry was its only
    #    reference (a torpedo is not in `_non_torpedo`): the overwritten value
    #    is parked until the dicts, the rebuilt `_non_torpedo` and the index
    #    agree.
    t = _ReentersTorpedo(s, lambda st: st.RemoveObjectFromSet("k2"))
    s.AddObjectToSet(t, "torp")
    obj_ids.strong_pop(t.GetObjID())  # the id registry holds TGObjects
    del t
    s.AddObjectToSet(_make(), "torp")
    assert _Reenters.ran == [True] * 4 and _agree(s)
    assert "k2" not in s._objects
    # 5. Garbage cycles collected inside a door's bucket test: each
    #    finaliser re-enters the add door on the same set.
    set_index.class_objects(s, _Bucket)
    gc.collect()
    gc.disable()
    try:
        for i in range(5):
            r = _Reenters(s, lambda st, i=i: st.AddObjectToSet(_make(), "gc%d" % i))
            r.cycle = r
        del r
        _Collecting.armed = True
        s.AddObjectToSet(_make(), "trigger")
    finally:
        _Collecting.armed = False
        gc.enable()
    gc.collect()
    assert _Reenters.ran == [True] * 9
    assert all("gc%d" % i in s._objects for i in range(5))
    assert _agree(s)


# ── Task 2 review fixes (Stage 7d Task 3) ───────────────────────────────────

def test_removing_an_absent_unencodable_name_is_a_silent_no_op():
    """Review M1: a lone surrogate cannot be the index's text, but an
    absent name is still a no-op (spec section 2.2), not a
    UnicodeEncodeError."""
    s = SetClass()
    s.AddObjectToSet(types.SimpleNamespace(), "A")
    absent = object()
    assert _h.set_door_pop(s, "\ud800", absent) == (absent, 0)
    assert s.RemoveObjectFromSet("\ud800") is None
    assert s.DeleteObjectFromSet("\ud800") is None
    assert list(s._objects) == ["A"] == list(s._non_torpedo)
    assert _h.set_index_entry_count(s) == 1


class _Logged:
    log = []

    def __del__(self):
        _Logged.log.append("previous freed")


def test_an_overwritten_members_finaliser_runs_after_the_adds_broadcasts():
    """Review M2: AddObjectToSet holds the overwritten member until it
    returns, so its finaliser runs after publish_added, the subscribers and
    ET_ENTERED_SET, as before the doors moved native."""
    s = SetClass()
    s.AddObjectToSet(_Logged(), "Slot")
    _Logged.log = []
    s.subscribe(lambda event, obj, ident: _Logged.log.append(event))
    s.AddObjectToSet(types.SimpleNamespace(), "Slot")
    assert _Logged.log == ["added", "previous freed"]


class _RaisingHash(str):
    armed = False

    def __hash__(self):
        if _RaisingHash.armed:
            raise RuntimeError("armed")
        return str.__hash__(self)


def test_a_raise_in_the_non_torpedo_rebuild_leaves_no_entry_out_of_its_buckets():
    """Review M3: a raise among the `_non_torpedo` writes, after the index
    add and before the bucket reassessment, must not leave the new entry in
    no bucket: the set's buckets are dropped and rebuilt on the next read."""
    s = SetClass()
    s.AddObjectToSet(types.SimpleNamespace(), _RaisingHash("A"))
    s.AddObjectToSet(Torpedo(), "Slot")
    ship = ShipClass_Create("M3")
    assert s.GetClassObjectList(App.CT_SHIP) == []
    _RaisingHash.armed = True
    try:
        # A non-torpedo over a torpedo: the rebuild re-inserts "A".
        with pytest.raises(RuntimeError):
            s.AddObjectToSet(ship, "Slot")
    finally:
        _RaisingHash.armed = False
    assert s._objects["Slot"] is ship
    assert s.GetClassObjectList(App.CT_SHIP) == [ship]
    assert set_index.ships_in(s) == (ship,)
