"""The native set index (engine/appc/set_index.py) answers
SetClass.GetClassObjectList exactly as the old scan of `SetClass._objects`
did: same objects, same order, a new list each call.

Spec: docs/superpowers/specs/2026-11-05-phase6-engine-stages-native-design.md
§4.1; plan docs/superpowers/plans/2026-11-07-phase6-ai-p1-set-index.md.
"""
from tests.helpers import obj_ids  # noqa: E402
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import ast
import gc
import os
import subprocess
import sys
import textwrap
import types
import weakref
from pathlib import Path

import App
import _dauntless_host as _h
import pytest

from engine.appc import contact_index, object_types, set_index
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass, ShipClass_Create

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _scan(pSet, cls):
    return [o for o in pSet._objects.values() if isinstance(o, cls)]


def _class_for(tag):
    from engine.appc.properties import ShipProperty
    cls = object_types.resolve_class(tag)
    return ShipClass if cls is ShipProperty else cls


def _ship(name):
    s = ShipClass_Create(name)
    return s


def _mixed_set():
    from engine.appc.placement import Waypoint
    from engine.appc.planet import Planet_Create, Sun_Create
    from engine.appc.projectiles import Torpedo
    from engine.rocks.rock import RockClass_Create
    s = SetClass()
    s.SetName("IndexTest")
    members = [
        (_ship("Alpha"), "Alpha"),
        (Torpedo(), "Torp 1"),
        (Planet_Create(170.0, ""), "Planet"),
        (RockClass_Create(1.0, name="Rock"), "Rock"),
        (Sun_Create(4000.0, 4000.0, 500.0), "Sun"),
        (App.MetaNebula_Create(0.6, 0.35, 0.72, 145.0, 10.5, "i.tga", "e.tga"),
         "Nebula"),
        (Torpedo(), "Torp 2"),
        (_ship("Bravo"), "Bravo"),
        (Waypoint(), "Way"),
        (App.CharacterClass_Create(), "Kiska"),
        (Torpedo(), "Torp 3"),
    ]
    for obj, name in members:
        s.AddObjectToSet(obj, name)
    return s


def test_class_lists_match_the_scan_for_every_ct_tag():
    s = _mixed_set()
    tags = list(object_types.registered_tags()) + [App.CT_SHIP]
    for tag in tags:
        cls = _class_for(tag)
        if not isinstance(cls, type):
            continue
        got = s.GetClassObjectList(tag)
        want = _scan(s, cls)
        assert [id(o) for o in got] == [id(o) for o in want], (tag, cls)
        assert s.GetClassObjectList(tag) is not got
    # A member added after the buckets exist joins each bucket it belongs to.
    late = _ship("Charlie")
    s.AddObjectToSet(late, "Charlie")
    for tag in tags:
        cls = _class_for(tag)
        if isinstance(cls, type):
            assert ([id(o) for o in s.GetClassObjectList(tag)]
                    == [id(o) for o in _scan(s, cls)]), (tag, cls)


def test_overwrite_keeps_the_slot():
    s = SetClass()
    a, b, c, d = (_ship(n) for n in "abcd")
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(b, "B")
    s.AddObjectToSet(c, "C")
    s.AddObjectToSet(d, "B")
    assert s.GetClassObjectList(App.CT_SHIP) == [a, d, c]
    # Popped and re-added: to the end, as the dict does.
    s.RemoveObjectFromSet("A")
    s.AddObjectToSet(a, "A")
    assert s.GetClassObjectList(App.CT_SHIP) == [d, c, a]


def test_exit_handlers_still_see_the_leaving_object(monkeypatch):
    s = SetClass()
    s.SetName("ExitTest")
    ship = _ship("Leaver")
    other = _ship("Stayer")
    s.AddObjectToSet(ship, "Leaver")
    s.AddObjectToSet(other, "Stayer")
    seen = []

    def exited(_dest, _event):
        seen.append((list(s.GetClassObjectList(App.CT_SHIP)),
                     contact_index.ships_in(s), set_index.ships_in(s)))

    mod = types.ModuleType("_tsi_exit")
    mod.Exited = exited
    monkeypatch.setitem(sys.modules, "_tsi_exit", mod)
    App.g_kEventManager.AddBroadcastPythonFuncHandler(
        App.ET_EXITED_SET, s, "_tsi_exit.Exited")

    s.DeleteObjectFromSet("Leaver")

    assert len(seen) == 1
    class_list, contacts, index_contacts = seen[0]
    assert any(o is ship for o in class_list)
    assert all(o is not ship for o in contacts)
    assert index_contacts == (other,)  # LEAVING hides it from the contact view
    assert all(o is not ship for o in s.GetClassObjectList(App.CT_SHIP))
    assert all(o is not ship for o in contact_index.ships_in(s))
    assert set_index.ships_in(s) == (other,)


def test_rock_conversion_moves_buckets():
    from engine.rocks.rock import RockClass, maybe_become_rock
    s = SetClass()
    ship = _ship("Asteroid 1")
    s.AddObjectToSet(ship, "Asteroid 1")
    assert s.GetClassObjectList(App.CT_SHIP) == [ship]
    assert s.GetClassObjectList(RockClass) == []

    ship.SetGenus(App.GENUS_ASTEROID)
    assert maybe_become_rock(ship) is True

    assert s.GetClassObjectList(RockClass) == [ship]
    assert s.GetClassObjectList(App.CT_SHIP) == [ship]


def _clear_other_holders():
    """Other registries hold ships (and, through `_containing_set` or a
    bucket key, their set) until the per-test reset: the mission-scoped ones
    (host_loop.reset_mission_state, which does NOT touch the set index), the
    contact buckets and the global id registry (both cleared by
    tests/conftest.py between tests)."""
    import engine.host_loop as hl
    from engine.core import ids
    hl.reset_mission_state(None)
    contact_index.reset()
    obj_ids.strong_clear()
    gc.collect()


def _tracked():
    t = _h.set_index_tracked()
    return t["sets"], t["entries"]


def _populated():
    s = SetClass()
    a, b = _ship("A"), _ship("B")
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(b, "B")
    s.AddObjectToSet(a, "A2")
    s.GetClassObjectList(App.CT_SHIP)
    s.GetClassObjectList(App.CT_OBJECT)
    set_index.ships_in(s)
    return s, a, b


def _key_state(key):
    """What the index holds under one address (an int: the object may be
    dead). Asserting only a test's OWN keys keeps the test independent of
    whatever else the process-global index tracks."""
    return _h.set_index_key_state(key)


_GONE = {"set": False, "watched": False, "entries": 0, "held_by": 0}


def test_a_dropped_set_is_released_without_a_reset():
    """The index holds members BORROWED and each set by a weakref whose
    callback forgets it: a set and its ships die with the last outside
    reference, and the index forgets the set, with no reset call."""
    s, a, b = _populated()
    keys = [id(o) for o in (s, a, b)]
    assert _key_state(keys[0]) == {"set": True, "watched": True, "entries": 3,
                                   "held_by": 0}
    assert _key_state(keys[1])["held_by"] == 1
    refs = [weakref.ref(o) for o in (s, a, b)]
    del s, a, b
    _clear_other_holders()
    assert [r() for r in refs] == [None, None, None]
    assert [_key_state(k) for k in keys] == [_GONE] * 3


def test_a_set_dying_with_members_inside_leaves_no_entries():
    s = SetClass()
    things = [types.SimpleNamespace() for _ in range(4)]
    for i, o in enumerate(things):
        s.AddObjectToSet(o, f"thing {i}")
    s.GetClassObjectList(types.SimpleNamespace)
    key = id(s)
    assert _key_state(key)["entries"] == 4
    ref = weakref.ref(s)
    del s
    _clear_other_holders()  # the global id registry holds every TGObject
    assert ref() is None
    assert _key_state(key) == _GONE
    assert [_key_state(id(o))["held_by"] for o in things] == [0] * 4


def test_forget_set_drops_the_set():
    s, a, b = _populated()
    set_index.forget_set(s)
    assert _key_state(id(s)) == _GONE
    assert [_key_state(id(o))["held_by"] for o in (a, b)] == [0, 0]
    set_index.forget_set(s)  # twice is harmless
    assert _key_state(id(s)) == _GONE


def _run_isolated(code):
    """Run `code` in a fresh interpreter: what it does to the set index (a
    reset, a forced collection) must not reach the live sets that
    tests/conftest.py keeps across tests in this process."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(PROJECT_ROOT), str(PROJECT_ROOT / "build" / "python")]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code)],
                       cwd=PROJECT_ROOT, env=env, capture_output=True,
                       text=True, timeout=300)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), (
        f"rc={r.returncode}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr[-4000:]}")


def test_reset_forgets_every_set():
    _run_isolated("""
        import App
        import _dauntless_host as _h
        from engine.appc import set_index
        from engine.appc.sets import SetClass
        from engine.appc.ships import ShipClass
        s = SetClass()
        # A bare ship: before configure() a ship has no native record and
        # ShipClass_Create's slot setters refuse (C runtime phase 2 Task 13).
        s.AddObjectToSet(ShipClass(), "A")
        assert _h.set_index_tracked()["sets"] >= 1
        set_index.reset()
        t = _h.set_index_tracked()
        assert (t["sets"], t["entries"], t["watched"], t["classes"]) == (0, 0, 0, 0), t
        print("OK")
    """)


def test_set_lists_survive_a_collection_inside_the_binding():
    """Review fix: sets_holding computed its set keys, THEN allocated the
    output list. With the list freelist empty that allocation can run a
    gen-0 collection whose weakref callbacks forget and free sets in a
    garbage cycle, and the binding then borrowed freed pointers (a fatal
    _PyObject_AssertFailed here). The output is allocated before the keys
    are read, so a set returned is a set still tracked."""
    _run_isolated("""
        import gc, types
        import App
        import _dauntless_host as _h
        from engine.appc import set_index
        from engine.appc.sets import SetClass
        from engine.core import ids
        x = types.SimpleNamespace()
        gc.collect()
        base = _h.set_index_tracked()["sets"]
        for trial in range(20):
            gc.collect()
            gc.disable()
            for i in range(6):
                s = SetClass()
                s.AddObjectToSet(x, "x")
                s._cycle = s  # garbage only to the cycle collector
                _h.ids_strong_pop(s.GetObjID())
            del s
            drain = [[] for _ in range(200)]  # the list freelist, emptied
            gc.set_threshold(1, 10, 10)
            gc.enable()
            got = set_index.sets_holding(x)
            gc.set_threshold(700, 10, 10)
            still = _h.set_index_tracked()["sets"] - base
            assert len(got) <= still, (trial, len(got), still)
            assert all(type(o) is SetClass for o in got)
            got = drain = None
            gc.collect()
        print("OK")
    """)


def test_every_object_returning_binding_survives_a_collection_inside_it():
    """Final-review fix: set_index_hide_all computed its changed set keys,
    THEN allocated the output list, so a gen-0 collection inside that
    allocation freed sets it was about to return (a SIGSEGV). Every binding
    that turns core keys into Python objects is driven here under the same
    pressure: a cycle of dead sets holding a visible ship, the list freelist
    drained, a gen-0 threshold of 1. A returned object must be alive and of
    the right type; a set returned must still be tracked."""
    _run_isolated("""
        import gc, faulthandler
        faulthandler.enable()
        import App
        import _dauntless_host as _h
        from _dauntless_host import native_set_handle
        from App import Nebula
        from engine.appc import set_index  # configures the binding
        from engine.appc.ships import ShipClass

        class FakeSet(_h.NativeBase):
            # The doors write a set's own read-only member dicts.
            def __init__(self):
                self._objects = _h.SetMembers()
                self._non_torpedo = _h.SetMembers()

        def rec(contact=False, ship=False, target=-1, planet=False):
            # set_index.record_args' ten values, by hand (no handle).
            return (contact, ship, target, -1, False, -1, planet, False,
                    False, False)

        SHIP, NEB = rec(True, True, 7), rec(True)
        ship = ShipClass.__new__(ShipClass)
        ship._xform = _h.transform_alloc()  # ship_positions reads its position
        # combat_collidables reads GetRadius: the native record's (C
        # runtime phase 2 Task 8), parked on a bare instance.
        _h.object_set_members(ship, _radius=2.0, _scale=1.0)
        neb = Nebula.__new__(Nebula)
        keep = FakeSet()  # a live set the member-returning bindings read
        _h.set_door_add(keep, "ship", ship, SHIP)
        _h.set_door_add(keep, "neb", neb, NEB)
        # Stage 4c Task 4: K2's planet rows read a Set-rowed set's planets
        # (a set apart, so the rosters above never see the planet).
        from engine.appc.planet import Planet
        pkeep = FakeSet()
        native_set_handle(pkeep, 3 << _h.COMBAT_KIND_SHIFT)  # a Set handle
        planet = Planet.__new__(Planet)
        planet._xform = _h.transform_alloc()
        _h.object_set_members(planet, _radius=3.0, _scale=1.0, _hidden=False)
        _h.object_set_containing_set(planet, pkeep)
        _h.set_door_add(pkeep, "planet", planet, rec(planet=True))
        # The step's ship: its containing set is read from its Object row,
        # which owns it (Stage 7d Task 5). A -2 there reads the keep, as
        # ObjectClass's OwnedRef does (pkeep's handle names no live row).
        from engine.appc import native_combat as nc
        carrier = FakeSet()
        ch = _h.combat_register(nc._kind("Object"), py_id=id(carrier))
        _h.combat_set_ref(ch, nc._fid("_containing_set"),
                          nc.REF_UNREPRESENTABLE)
        native_set_handle(carrier, ch)
        carrier.__dict__.update(_containing_set_keep=pkeep)

        def k2_planets():
            sets, rows = _h.combat_k2_planets([carrier], None)
            assert len(rows) == 1, rows
            return [s for _x, s in sets]

        gc.collect()
        base = _h.set_index_tracked()["sets"]
        CALLS = {
            "class_objects": (lambda: _h.set_index_class_objects(keep, ShipClass),
                              ShipClass),
            "ships": (lambda: _h.set_index_ships(keep), ShipClass),
            "ship_positions": (lambda: [p[0] for p in _h.set_index_ship_positions(keep)],
                               ShipClass),
            "nebulae": (lambda: _h.set_index_nebulae(keep), Nebula),
            "targeting": (lambda: _h.set_index_targeting(keep, 7), ShipClass),
            "sets_holding": (lambda: _h.set_index_sets_holding(ship), FakeSet),
            "hide_all": (lambda: _h.set_index_hide_all()[0], FakeSet),
            # The Stage 4c rosters walk the pushed set order.
            "roster_objects": (lambda: [o for o, _hd in
                                        _h.combat_roster_objects("ships")],
                               ShipClass),
            "roster_iter": (lambda: [o for o, _hd in
                                     _h.combat_roster_iter("non_rock_ships")],
                            ShipClass),
            # Stage 4c Task 3: the collision stage's members (this ship
            # has no handle, so it comes back refused).
            "collidables": (lambda: _h.combat_collidables()[2], ShipClass),
            # Stage 4c Task 4: THE BLOCKER's planets (the step's sets).
            "k2_planets": (k2_planets, FakeSet),
        }
        _h.set_index_set_order([keep])
        for name, (call, kind) in CALLS.items():
            for trial in range(20):
                _h.set_door_add(keep, "ship", ship, SHIP)  # re-shown
                _h.set_door_add(keep, "neb", neb, NEB)
                gc.collect()
                gc.disable()
                for i in range(6):
                    s = FakeSet()
                    s._cycle = s  # garbage only to the cycle collector
                    _h.set_door_add(s, "x", ship, SHIP)  # visible: changed
                del s
                drain = [[] for _ in range(200)]  # the list freelist, emptied
                gc.set_threshold(1, 10, 10)
                gc.enable()
                got = call()
                gc.set_threshold(700, 10, 10)
                assert all(type(o) is kind for o in got), (name, trial)
                if kind is FakeSet:
                    still = _h.set_index_tracked()["sets"]
                    assert len(got) <= still, (name, trial, len(got), still)
                else:
                    assert len(got) >= 1, (name, trial)
                got = drain = None
                gc.collect()
            assert _h.set_index_tracked()["sets"] == base, name
            print(name, "survived", flush=True)  # names the crashing binding
        print("OK")
    """)


def test_a_set_outliving_reset_mission_state_keeps_its_lists():
    """HostController's swap runs reset_mission_state BEFORE
    reset_sdk_globals tears down against still-live sets, and conftest keeps
    sets across tests: a live set's lists must survive it."""
    import engine.host_loop as hl
    from engine.appc.projectiles import Torpedo
    s, a, b = _populated()
    t = Torpedo()
    s.AddObjectToSet(t, "Torp")
    ships = s.GetClassObjectList(App.CT_SHIP)
    torps = s.GetClassObjectList(App.CT_TORPEDO)
    contacts = set_index.ships_in(s)
    hl.reset_mission_state(None)
    assert s.GetClassObjectList(App.CT_SHIP) == ships == [a, b, a]
    assert s.GetClassObjectList(App.CT_TORPEDO) == torps == [t]
    assert set_index.ships_in(s) == contacts == (a, b)


class _Boom(type):
    """A class test that raises on one chosen member while armed."""
    bad = None

    def __instancecheck__(cls, obj):
        if obj is _Boom.bad:
            raise RuntimeError("class test raised")
        return isinstance(obj, types.SimpleNamespace)


class _Picky(metaclass=_Boom):
    pass


def test_a_raising_class_test_leaves_no_half_built_bucket():
    """Final-review fix: an isinstance raising partway through building a
    bucket (create_bucket) or re-testing a member (reassess) erased nothing,
    so the next read silently returned the partial bucket. The bucket is
    erased: the next read builds it again (and raises again)."""
    s = SetClass()
    first, bad, last = (types.SimpleNamespace(n=i) for i in range(3))
    for name, o in (("First", first), ("Bad", bad), ("Last", last)):
        s.AddObjectToSet(o, name)
    _Boom.bad = bad
    try:
        for _ in range(2):  # create_bucket: raises, and raises again
            with pytest.raises(RuntimeError):
                set_index.class_objects(s, _Picky)
        _Boom.bad = None
        assert set_index.class_objects(s, _Picky) == [first, bad, last]
        other = types.SimpleNamespace(n=9)
        _Boom.bad = other
        with pytest.raises(RuntimeError):  # reassess, on an overwrite
            s.AddObjectToSet(other, "Bad")
        with pytest.raises(RuntimeError):
            set_index.class_objects(s, _Picky)
        _Boom.bad = None
        assert set_index.class_objects(s, _Picky) == [first, other, last]
        assert set_index.class_objects(s, _Picky) == _scan(s, types.SimpleNamespace)
    finally:
        _Boom.bad = None


class _Thing:
    pass


class _NotThing:
    pass


class _BoomThing(type):
    armed = False

    def __instancecheck__(cls, obj):
        if _BoomThing.armed:
            raise RuntimeError("class test raised")
        return type(obj) is _Thing


class _PickyThing(metaclass=_BoomThing):
    pass


def test_a_raising_reclassification_leaves_no_stale_bucket_in_any_set():
    """A class test raising while one set re-tests a reclassified object
    still re-tests (and so erases) the other sets' buckets: none keeps the
    object under its old class."""
    a = _Thing()
    s1, s2 = SetClass(), SetClass()
    s1.AddObjectToSet(a, "A")
    s2.AddObjectToSet(a, "A")
    assert set_index.class_objects(s1, _PickyThing) == [a]
    assert set_index.class_objects(s2, _PickyThing) == [a]
    a.__class__ = _NotThing
    _BoomThing.armed = True
    try:
        with pytest.raises(RuntimeError):
            _h.set_index_reclassified(a, False)
    finally:
        _BoomThing.armed = False
    assert set_index.class_objects(s1, _PickyThing) == []
    assert set_index.class_objects(s2, _PickyThing) == []


def test_a_removed_object_is_released():
    s = SetClass()
    a, b = _ship("A"), _ship("B")
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(b, "B")
    s.AddObjectToSet(_ship("C"), "B")  # the overwrite drops b
    s.RemoveObjectFromSet("A")
    refs = [weakref.ref(o) for o in (a, b)]
    del a, b
    _clear_other_holders()
    assert [r() for r in refs] == [None, None]


def test_a_write_around_the_doors_is_refused():
    """Stage 7d (spec 2026-11-18 section 2.1): `_objects` and `_non_torpedo`
    are read-only `_h.SetMembers`, written only by the native doors, which
    write the index in the same call. A Python write around them raises, and
    the dicts and the index stay in step (the audit that used to catch the
    drift is gone)."""
    from engine.appc.projectiles import Torpedo
    s = SetClass()
    a, torp = _ship("A"), Torpedo()
    s.AddObjectToSet(a, "A")
    s.AddObjectToSet(torp, "Torp")
    for members in (s._objects, s._non_torpedo):
        with pytest.raises(TypeError):
            members["Poked"] = _ship("Poked")
        with pytest.raises(TypeError):
            members.pop("A")
        with pytest.raises(TypeError):
            del members["A"]
        with pytest.raises(TypeError):
            members.clear()
    assert list(s._objects.items()) == [("A", a), ("Torp", torp)]
    assert list(s._non_torpedo.items()) == [("A", a)]
    assert set_index.entry_count(s) == 2
    assert s.GetClassObjectList(App.CT_SHIP) == [a]


def test_dict_setitem_bypasses_the_type_and_only_the_guard_catches_it():
    """`dict.__setitem__(s._objects, k, v)` writes a dict subtype directly
    (platform): the type cannot refuse it, so the writer guard flags it."""
    src = (
        "def f(s, k, v):\n"
        "    dict.__setitem__(s._objects, k, v)\n"
        "    dict.pop(s._non_torpedo, k)\n"
    )
    assert _lines(src) == [(2, "item"), (3, "item")]


def test_a_non_string_identifier_is_refused_before_any_change():
    s = SetClass()
    ship = _ship("A")
    before = _tracked()
    with pytest.raises(TypeError):
        s.AddObjectToSet(ship, 5)
    assert s._objects == {}
    assert _tracked() == before
    assert ship.GetContainingSet() is not s


def test_removing_an_absent_or_non_string_name_is_a_silent_no_op():
    s = SetClass()
    s.AddObjectToSet(_ship("A"), "A")
    assert s.RemoveObjectFromSet(None) is None
    assert s.RemoveObjectFromSet("nope") is None
    assert s.DeleteObjectFromSet(None) is None
    assert s.DeleteObjectFromSet(7) is None
    assert [o.GetName() for o in s.GetClassObjectList(App.CT_SHIP)] == ["A"]


def test_a_set_deleted_by_a_mission_change_still_answers_like_its_dict():
    """Ruling: mission_change no longer forgets a deleted set. While anything
    still holds it, its lists match its `_objects`; its weakref forgets it
    when it dies."""
    from tests.helpers.mission_change_fixtures import (
        _forget_world, _install, _world)
    from engine.core import mission_change
    try:
        _world()
        doomed = App.g_kSetManager.GetSet("Beol4")
        npc = App.ShipClass_Create()
        npc.SetName("Warbird 1")
        doomed.AddObjectToSet(npc, "Warbird 1")
        _install("_t.Old", Terminate=lambda m: None)
        _install("_t.New", Initialize=lambda m: None)
        assert mission_change.change(mission="_t.New") is True
        assert App.g_kSetManager.GetSet("Beol4") is not doomed
        assert doomed.GetClassObjectList(App.CT_SHIP) == _scan(doomed, ShipClass)
        assert npc in doomed.GetClassObjectList(App.CT_SHIP)
    finally:
        _forget_world()


# ── Review Focus 5: one writer of SetClass._objects ──────────────────────────

# `__init__` too: ``dict.__init__(s._objects, {...})`` runs dict's own
# init, which merges in C past the read-only type (platform: a subtype's
# tp_init is not consulted when dict's own descriptor is called), so only
# this guard can refuse it. An alias (``d = s._objects; dict.pop(d, k)``)
# is beyond any AST guard: that form stays uncatchable.
_MUTATORS = {"pop", "clear", "update", "setdefault", "popitem",
             "__setitem__", "__delitem__", "__ior__", "__init__"}
# The member dicts: `_objects` and `_non_torpedo` (Stage 7d: both written
# only by the native doors).
_NAMES = {"_objects", "_non_torpedo"}
# Rebinding either is allowed only where SetClass creates them, and in
# classes that own an UNRELATED attribute of the same name (a list, not a
# set's dict): (file relative to the project root, class, function).
_REBIND_ALLOWED = {
    ("engine/appc/sets.py", "SetClass", "__init__"),
    # engine.appc.planet.ProximityManager's own object list.
    ("engine/appc/planet.py", "ProximityManager", "__init__"),
    ("engine/appc/planet.py", "ProximityManager", "_forget"),
}


def _is_objects(node):
    """`<x>._objects` / `<x>._non_torpedo`, or `<x>.__dict__["_objects"]` /
    `<x>.__dict__["_non_torpedo"]`."""
    if isinstance(node, ast.Attribute):
        return node.attr in _NAMES
    return (isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "__dict__"
            and isinstance(node.slice, ast.Constant)
            and node.slice.value in _NAMES)


def _flat(targets):
    for t in targets:
        if isinstance(t, (ast.Tuple, ast.List)):
            yield from _flat(t.elts)
        elif isinstance(t, ast.Starred):
            yield from _flat([t.value])
        else:
            yield t


def _writes(tree):
    """(line, class, function, kind) for every mutation of `_objects` or
    `_non_torpedo`: kind "item" (an item written, deleted, a mutator called
    on it, or an unbound dict mutator called with it: ``dict.pop(s._objects,
    k)``, which bypasses the read-only type) or "rebind" (the attribute
    itself assigned, deleted or set via setattr)."""
    out = []

    def visit(node, cls, func):
        if isinstance(node, ast.ClassDef):
            cls, func = node.name, None
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = node.name
        kinds = []
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = (node.targets if isinstance(node, (ast.Assign, ast.Delete))
                       else [node.target])
            for t in _flat(targets):
                if isinstance(t, ast.Subscript) and _is_objects(t.value):
                    kinds.append("item")
                elif _is_objects(t):
                    kinds.append("rebind")
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Attribute) and f.attr in _MUTATORS
                    and _is_objects(f.value)):
                kinds.append("item")
            elif (isinstance(f, ast.Attribute) and f.attr in _MUTATORS
                    and node.args and _is_objects(node.args[0])):
                kinds.append("item")  # dict.<mutator>(<x>._objects, ...)
            named = ((isinstance(f, ast.Name) and f.id in ("setattr", "delattr"))
                     or (isinstance(f, ast.Attribute)
                         and f.attr in ("__setattr__", "__delattr__")))
            if named and any(isinstance(a, ast.Constant) and a.value in _NAMES
                             for a in node.args):
                kinds.append("rebind")
        for kind in kinds:
            out.append((node.lineno, cls, func, kind))
        for child in ast.iter_child_nodes(node):
            visit(child, cls, func)

    visit(tree, None, None)
    return out


def _sources():
    files = sorted((PROJECT_ROOT / "engine").rglob("*.py"))
    files += [PROJECT_ROOT / "App.py", PROJECT_ROOT / "tools" / "mission_harness.py"]
    return files


def test_get_class_object_list_does_not_import_the_facade_per_call():
    """Final-review fix: GetClassObjectList is the AI's hot path; the facade
    is fetched once into a module global, not imported on every call (a
    top-level import would cycle through App)."""
    src = (PROJECT_ROOT / "engine" / "appc" / "sets.py").read_text()
    method = next(n for n in ast.walk(ast.parse(src))
                  if isinstance(n, ast.FunctionDef) and n.name == "GetClassObjectList")
    imported = [a.name for n in ast.walk(method)
                if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names]
    assert "set_index" not in imported


def test_objects_dict_has_one_writer():
    """Stage 7d: no Python writes an item of `_objects` or `_non_torpedo` at
    all (the native doors do), and only SetClass.__init__ binds them."""
    bad, init_binds = [], []
    for path in _sources():
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, cls, func, kind in _writes(tree):
            if kind == "rebind" and (rel, cls, func) in _REBIND_ALLOWED:
                if (rel, cls, func) == ("engine/appc/sets.py", "SetClass", "__init__"):
                    init_binds.append(line)
            else:
                bad.append(f"{rel}:{line} {cls}.{func} ({kind})")
    assert not bad, "a second write path into SetClass._objects: " + ", ".join(bad)
    assert len(init_binds) == 2  # the guard still sees both names bound


def _lines(src):
    return [(line, kind) for line, _c, _f, kind in _writes(ast.parse(src))]


def test_the_writer_guard_catches_each_item_mutation():
    src = (
        "def f(s, k):\n"
        "    s._objects[k] = 1\n"
        "    del s._objects[k]\n"
        "    s._objects.pop(k)\n"
        "    s._objects.clear()\n"
        "    s._objects.update({})\n"
        "    s._objects.setdefault(k, 1)\n"
        "    s._objects.popitem()\n"
        "    s._objects.get(k)\n"
        "    s.__dict__['_objects'][k] = 1\n"
        "    s.__dict__['_objects'].pop(k)\n"
    )
    assert _lines(src) == [(n, "item") for n in (2, 3, 4, 5, 6, 7, 8, 10, 11)]


def test_the_writer_guard_catches_each_non_torpedo_and_unbound_form():
    src = (
        "def f(s, k):\n"
        "    s._non_torpedo[k] = 1\n"
        "    del s._non_torpedo[k]\n"
        "    s._non_torpedo.pop(k)\n"
        "    s.__dict__['_non_torpedo'][k] = 1\n"
        "    s._objects.__setitem__(k, 1)\n"
        "    s._non_torpedo.__delitem__(k)\n"
        "    dict.__setitem__(s._objects, k, 1)\n"
        "    dict.__delitem__(s.__dict__['_objects'], k)\n"
        "    dict.pop(s._objects, k)\n"
        "    dict.update(s._non_torpedo, {})\n"
        "    dict.clear(s._objects)\n"
        "    dict.__ior__(s._objects, {})\n"
        "    dict.__init__(s._objects, {})\n"
        "    s._non_torpedo.__init__(k=1)\n"
        "    dict.get(s._objects, k)\n"
        "    dict.pop(other, k)\n"
    )
    assert _lines(src) == [(n, "item") for n in range(2, 16)]


def test_the_writer_guard_catches_each_rebind():
    src = (
        "def f(s, d):\n"
        "    s._objects = {}\n"
        "    s._objects: dict = {}\n"
        "    s._objects |= d\n"
        "    del s._objects\n"
        "    a, s._objects = 1, {}\n"
        "    setattr(s, '_objects', {})\n"
        "    object.__setattr__(s, '_objects', {})\n"
        "    delattr(s, '_objects')\n"
        "    s.__dict__['_objects'] = {}\n"
        "    del s.__dict__['_objects']\n"
        "    x = s.__dict__['_objects']\n"
        "    getattr(s, '_objects')\n"
    )
    assert _lines(src) == [(n, "rebind") for n in range(2, 12)]


def test_the_writer_guard_catches_each_non_torpedo_rebind():
    src = (
        "def f(s, d):\n"
        "    s._non_torpedo = {}\n"
        "    s._non_torpedo |= d\n"
        "    setattr(s, '_non_torpedo', {})\n"
        "    s.__dict__['_non_torpedo'] = {}\n"
        "    del s._non_torpedo\n"
        "    x = s._non_torpedo\n"
    )
    assert _lines(src) == [(n, "rebind") for n in range(2, 7)]


def test_the_writer_guard_allows_only_the_listed_rebinds():
    src = (
        "class SetClass:\n"
        "    def __init__(self):\n"
        "        self._objects = {}\n"
        "    def Other(self):\n"
        "        self._objects = {}\n"
    )
    hits = [(c, f) for _l, c, f, _k in _writes(ast.parse(src))]
    assert hits == [("SetClass", "__init__"), ("SetClass", "Other")]
    assert ("engine/appc/sets.py", "SetClass", "Other") not in _REBIND_ALLOWED


# Recorded at 738b126bd, when contact_index kept its own buckets.
EXPECTED_PUSHES = [
    ("PushSet", ["A"], []),
    "--nebula",
    ("PushSet", ["A"], ["Neb"]),
    "--torpedo",
    "--second and third ship",
    ("PushSet", ["A", "B"], ["Neb"]),
    ("PushSet", ["A", "B", "C"], ["Neb"]),
    "--same ship added again under its own identifier",
    "--remove, delete",
    ("PushSet", ["B", "C"], ["Neb"]),
    ("PushSet", ["B", "C"], []),
    "--absent names",
    "--forget_set, reset",
    ("OtherSet", ["A"], []),
    ("OtherSet", [], []),
    ("PushSet", ["B", "C", "A"], []),
    ("PushSet", [], []),
]


def test_push_set_members_sees_the_same_lists_at_the_same_points(monkeypatch):
    """The native combat mirror holds each set's ship and nebula lists. Which
    door pushes them, in which order, and what lists they carry, was recorded
    from contact_index's own buckets before they moved onto the set index;
    the move must not change a single entry. Since Stage 7d Task 3 the door
    writes the Set row itself and `set_index._push` (the contact mark) is
    the follow-up at the same points: the spy sits there, and the row it
    sees is the one the door wrote."""
    from engine.appc import native_combat
    from engine.appc.projectiles import Torpedo
    seen = []
    real = set_index._push

    def ids(objs):
        return [-2 if handle_of(o) is None else handle_of(o) for o in objs]

    def spy(pSet):
        ships = contact_index.ships_in(pSet)
        nebulae = contact_index.nebulae_in(pSet)
        seen.append((pSet.GetName(), [o.GetName() for o in ships],
                     [o.GetName() for o in nebulae]))
        if handle_of(pSet) is not None:
            row = _h.combat_dump(handle_of(pSet))
            assert (row["ships"], row["nebulae"]) == (ids(ships), ids(nebulae))
        return real(pSet)

    pSet = SetClass()
    pSet.SetName("PushSet")
    other = SetClass()
    other.SetName("OtherSet")
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    neb = App.MetaNebula_Create(0.6, 0.35, 0.72, 145.0, 10.5, "i.tga", "e.tga")
    neb.SetName("Neb")
    monkeypatch.setattr(set_index, "_push", spy)
    monkeypatch.setattr(native_combat, "push_set_members",
                        lambda pSet: pytest.fail("a main-thread round trip"))

    pSet.AddObjectToSet(a, "A")
    seen.append("--nebula")
    pSet.AddObjectToSet(neb, "Neb")
    seen.append("--torpedo")
    pSet.AddObjectToSet(Torpedo(), "Torp")
    seen.append("--second and third ship")
    pSet.AddObjectToSet(b, "B")
    pSet.AddObjectToSet(c, "C")
    seen.append("--same ship added again under its own identifier")
    pSet.AddObjectToSet(a, "A")
    seen.append("--remove, delete")
    pSet.RemoveObjectFromSet("A")
    pSet.DeleteObjectFromSet("Neb")
    seen.append("--absent names")
    pSet.RemoveObjectFromSet("Nope")
    pSet.DeleteObjectFromSet("Nope")
    seen.append("--forget_set, reset")
    other.AddObjectToSet(a, "A")
    contact_index.forget_set(other)
    pSet.AddObjectToSet(a, "A")
    contact_index.reset()

    assert seen == EXPECTED_PUSHES


def test_drift_case_an_overwritten_identifier_drops_the_old_ship():
    """Recorded drift case 1: contact_index's own bucket kept the replaced
    ship forever; the set index mirrors the dict slot."""
    s = SetClass()
    old, new = _ship("Old"), _ship("New")
    s.AddObjectToSet(old, "Slot")
    s.AddObjectToSet(new, "Slot")
    assert contact_index.ships_in(s) == (new,)
    assert contact_index.sets_holding(old) == []


def test_drift_case_an_object_under_a_second_identifier_stays_listed():
    """Recorded drift case 2: one removal used to drop the ship from the
    contact bucket although the set still held it under another name."""
    s = SetClass()
    a = _ship("A")
    s.AddObjectToSet(a, "One")
    s.AddObjectToSet(a, "Two")
    s.RemoveObjectFromSet("One")
    assert contact_index.ships_in(s) == (a,)
    assert contact_index.sets_holding(a) == [s]
    s.RemoveObjectFromSet("Two")
    assert contact_index.ships_in(s) == ()


def test_drift_case_a_hidden_entry_shown_again_keeps_its_slot():
    """Recorded drift case 3: after a hide (contact_index.reset /
    forget_set), an entry shown again by an overwrite takes its ORIGINAL
    slot position, as the dict does; the old buckets appended it at the end,
    which gave (X, Y) here. The index answers (Y, X)."""
    s = SetClass()
    x, y = _ship("X"), _ship("Y")
    s.AddObjectToSet(y, "Y")
    contact_index.forget_set(s)
    s.AddObjectToSet(x, "X")
    s.AddObjectToSet(y, "Y")  # re-added under its old name: an overwrite
    assert contact_index.ships_in(s) == (y, x)
    assert s.GetClassObjectList(App.CT_SHIP) == [y, x]


def test_reset_and_forget_hide_the_view_but_not_the_class_lists():
    s, t = SetClass(), SetClass()
    a, b = _ship("A"), _ship("B")
    s.AddObjectToSet(a, "A")
    t.AddObjectToSet(b, "B")
    contact_index.forget_set(s)
    assert contact_index.ships_in(s) == ()
    assert contact_index.ships_in(t) == (b,)
    contact_index.reset()
    assert contact_index.ships_in(t) == ()
    assert s.GetClassObjectList(App.CT_SHIP) == [a]
    assert t.GetClassObjectList(App.CT_SHIP) == [b]
    c = _ship("C")
    s.AddObjectToSet(c, "C")
    assert contact_index.ships_in(s) == (c,)
    t.RemoveObjectFromSet("B")  # a hidden entry: nothing to change
    assert contact_index.ships_in(t) == ()
    assert t.GetClassObjectList(App.CT_SHIP) == []


# ── The set order and the rock flag (native App layer Stage 3c, Task 7) ─────

def _order():
    return [id(s) for s in _h.set_index_set_order_now()]


def _values():
    return [id(s) for s in App.g_kSetManager._sets.values()]


def test_set_order_follows_every_write_of_the_managers_dict(monkeypatch):
    """g_kSetManager._sets' values, in order with multiplicity, reach the
    native rosters on every kind of write: the manager's methods, direct
    dict writes (tests and host_loop write it directly), and a whole new
    dict assigned (a monkeypatch); a SetManager that is not the current one
    pushes nothing."""
    from engine.appc.sets import SetManager
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    try:
        sets.clear()
        assert _order() == []
        a, b, c = SetClass(), SetClass(), SetClass()
        writes = [
            lambda: App.g_kSetManager.AddSet(a, "A"),
            lambda: sets.__setitem__("B", b),
            lambda: sets.setdefault("C", c),
            lambda: sets.__setitem__("A", a),   # an overwrite keeps its slot
            lambda: sets.pop("B"),
            lambda: sets.__setitem__("B", b),   # popped, re-added: the end
            lambda: sets.__setitem__("A2", a),  # one set under two names
            lambda: sets.__delitem__("A2"),
            lambda: App.g_kSetManager.DeleteSet("C"),
            lambda: App.g_kSetManager.RemoveSet("B"),
            lambda: sets.update({"D": c, "B": b}),
            lambda: sets.__ior__({"E": a}),
            lambda: sets.popitem(),
        ]
        for i, write in enumerate(writes):
            write()
            assert _order() == _values(), i
        assert _values() == [id(a), id(c), id(b)]
        sets.clear()
        assert _order() == []
        sets.update({"A": a, "C": c, "B": b})
        other = SetManager()
        other.AddSet(SetClass(), "Elsewhere")
        assert _order() == _values()        # not the current manager
        monkeypatch.setattr(App.g_kSetManager, "_sets", {"Z": c})
        assert _order() == [id(c)]
        App.g_kSetManager._sets["Y"] = b    # the wrapped dict pushes too
        assert _order() == [id(c), id(b)]
        monkeypatch.undo()
        assert App.g_kSetManager._sets is sets
        assert _order() == _values()
    finally:
        sets.clear()
        sets.update(saved)
    assert _order() == _values()


def test_rock_flag_at_add_and_reclassify():
    """The index's rock flag (the native rosters' rock test) is
    isinstance(obj, RockClass) at add, and after native_combat.reclassify;
    the ship flag likewise."""
    from engine.appc import native_combat
    from engine.rocks.rock import RockClass, RockClass_Create
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    try:
        sets.clear()
        s = SetClass()
        sets["R"] = s
        rock = RockClass_Create(1.0, name="Rock")
        ship = _ship("Turned")
        s.AddObjectToSet(rock, "Rock")
        s.AddObjectToSet(ship, "Turned")
        assert [o for o, _h_ in _h.combat_roster("ships")] == [rock, ship]
        assert [o for o, _h_ in _h.combat_roster("non_rock_ships")] == [ship]
        ship.__class__ = RockClass
        native_combat.reclassify(ship)
        assert [o for o, _h_ in _h.combat_roster("non_rock_ships")] == []
        ship.__class__ = ShipClass
        native_combat.reclassify(ship)
        assert [o for o, _h_ in _h.combat_roster("non_rock_ships")] == [ship]
    finally:
        sets.clear()
        sets.update(saved)


def test_set_order_push_survives_a_swapped_app_module(monkeypatch):
    """A write of the current manager's dict while sys.modules["App"] is
    swapped (hardpoint_override_writer.record_fn records against a stand-in)
    still pushes: the manager is registered, not looked up through the
    module (Task 7 review item)."""
    import sys
    import types
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    real_app = sys.modules["App"]
    try:
        sets.clear()
        a = SetClass()
        monkeypatch.setitem(sys.modules, "App", types.ModuleType("App"))
        sets["A"] = a
        monkeypatch.setitem(sys.modules, "App", real_app)
        assert _order() == [id(a)]
    finally:
        sys.modules["App"] = real_app
        sets.clear()
        sets.update(saved)


def test_replacing_the_current_manager_pushes_its_order(monkeypatch):
    """Replacing App.g_kSetManager is seen at the next stage
    (sets.current_manager_sync, the first call of every stage that reads the
    native roster): the new manager's order is pushed whole, and a write to
    the old manager's dict no longer pushes."""
    from engine.appc import sets as sets_mod
    from engine.appc.sets import SetManager
    old = App.g_kSetManager
    saved = dict(old._sets)
    try:
        a, b = SetClass(), SetClass()
        new = SetManager()
        new._sets["N1"] = a
        new._sets["N2"] = b
        monkeypatch.setattr(App, "g_kSetManager", new)
        sets_mod.current_manager_sync()
        assert _order() == [id(a), id(b)]
        old._sets["Old"] = SetClass()
        assert _order() == [id(a), id(b)]
        new._sets["N3"] = a
        assert _order() == [id(a), id(b), id(a)]
        monkeypatch.undo()
        sets_mod.current_manager_sync()
        assert _order() == [id(s) for s in old._sets.values()]
    finally:
        old._sets.pop("Old", None)
        sets_mod.register_current_manager(old)
        old._sets.clear()
        old._sets.update(saved)


# ── Stage 4c rosters: planet / sun / delete-me flags and roster kinds ───────
# Spec docs/superpowers/specs/2026-11-15-native-app-stage4c-rosters-design.md
# (R1: each roster equals the Python walk it replaces, in order and
# multiplicity; R2: a lazy roster skips a collected ship). Each kind is
# compared with the Python scan it stands for:
#   ships / non_rock_ships / rocks  ship_iter.iter_ships / _non_rock / _rocks
#   collidables     tests/helpers/collision_diff.iter_collidables' class filter, BEFORE its
#                   GetRadius() > 0 filter (the radius is read per row by
#                   the consumer, Task 3) and without the debris-chunk tail
#   planets         the K2 planet walk's class filter (isinstance Planet,
#                   a Sun included; tests/fixtures/k2_planets_vectors.json)
#   planets_no_sun  isinstance Planet and not Sun
#   delete_me       host_loop._process_object_deletions' selection
#                   (``obj.__dict__.get("_delete_me", False)``), member order

import random

_KINDS = ("ships", "non_rock_ships", "rocks", "planets", "planets_no_sun",
          "collidables", "delete_me")
# The kinds the lazy iterator serves (fix round 1 ruling): a member that
# left every set is admitted on its snapshot's flags, exact only for the
# ship and rock flags.
_SHIP_KINDS = ("ships", "non_rock_ships", "rocks")


def _admits(kind, obj):
    """The class filter of the Python scan `kind` stands for, read now."""
    from engine.appc.planet import Planet, Sun
    from engine.rocks.rock import RockClass
    if kind == "ships":
        return isinstance(obj, ShipClass)
    if kind == "non_rock_ships":
        return isinstance(obj, ShipClass) and not isinstance(obj, RockClass)
    if kind == "rocks":
        return isinstance(obj, ShipClass) and isinstance(obj, RockClass)
    if kind == "planets":
        return isinstance(obj, Planet)
    if kind == "planets_no_sun":
        return isinstance(obj, Planet) and not isinstance(obj, Sun)
    if kind == "collidables":
        return isinstance(obj, (ShipClass, Planet))
    if kind == "delete_me":
        return bool(_h.object_delete_me(obj))
    raise AssertionError(kind)


def _python_scan(kind):
    """The Python walk `kind` replaces, whole (no Python between members)."""
    from engine.appc import ship_iter
    if kind == "ships":
        return list(ship_iter.iter_ships())
    if kind == "non_rock_ships":
        return list(ship_iter.iter_non_rock_ships())
    if kind == "rocks":
        return list(ship_iter.iter_rocks())
    if kind == "delete_me":
        # host_loop._process_object_deletions' doomed lists, set by set.
        out = []
        for pSet in list(App.g_kSetManager._sets.values()):
            objs = getattr(pSet, "_objects", None)
            if not objs:
                continue
            out.extend(obj for _name, obj in list(objs.items())
                       if _h.object_delete_me(obj))
        return out
    # iter_collidables / the K2 planet walk: every set in _sets order, each
    # set's _objects in slot order, the class filter.
    return [obj for pSet in App.g_kSetManager._sets.values()
            for obj in ship_iter.iter_set_objects(pSet) if _admits(kind, obj)]


def _python_gen(kind):
    """`kind`'s walk as a generator (Python runs between members): the
    iter_ships shape, the set order snapshotted at the first next(), each
    set's members when the walk reaches it, the class test when it reaches
    the member."""
    from engine.appc import ship_iter
    if kind == "ships":
        return ship_iter.iter_ships()
    if kind == "non_rock_ships":
        return ship_iter.iter_non_rock_ships()
    if kind == "rocks":
        return ship_iter.iter_rocks()

    def gen():
        for _name, pSet in list(App.g_kSetManager._sets.items()):
            for obj in ship_iter.iter_set_objects(pSet):
                if _admits(kind, obj):
                    yield obj
    return gen()


def _assert_roster(kind, where=""):
    want = _python_scan(kind)
    got = _h.combat_roster_objects(kind)
    assert [id(o) for o, _hd in got] == [id(o) for o in want], (kind, where)
    assert ([hd for _o, hd in got]
            == [set_index._handle(o) for o in want]), (kind, where)


def _assert_all_rosters(where=""):
    for kind in _KINDS:
        _assert_roster(kind, where)


@pytest.fixture
def _own_sets():
    """g_kSetManager._sets emptied for the test and restored after."""
    sets = App.g_kSetManager._sets
    saved = dict(sets)
    sets.clear()
    try:
        yield sets
    finally:
        sets.clear()
        sets.update(saved)


class _World:
    """A seeded scene and the door ops the differential draws from."""

    MAKERS = ("ship", "ship", "ship", "rock", "rock", "planet", "sun",
              "torpedo", "stub", "waypoint")

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.sets = []      # every set made (some may be out of _sets)
        self.pool = []      # every object made: kept alive (R2 is its own test)
        self.n = 0
        for _ in range(3):
            self.new_set()

    def fresh(self, stem):
        self.n += 1
        return "%s%d" % (stem, self.n)

    def new_set(self):
        s = SetClass()
        name = self.fresh("Set")
        s.SetName(name)
        App.g_kSetManager._sets[name] = s
        self.sets.append(s)
        return s

    def make(self):
        from engine.appc.placement import Waypoint
        from engine.appc.planet import Planet_Create, Sun_Create
        from engine.appc.projectiles import Torpedo
        from engine.rocks.rock import RockClass_Create
        what = self.rng.choice(self.MAKERS)
        name = self.fresh(what)
        if what == "ship":
            obj = _ship(name)
        elif what == "rock":
            obj = RockClass_Create(1.0, name=name)
        elif what == "planet":
            obj = Planet_Create(10.0, "")
        elif what == "sun":
            obj = Sun_Create(10.0, 10.0, 5.0)
        elif what == "torpedo":
            obj = Torpedo()
        elif what == "stub":
            obj = App._NamedStub(name)
        else:
            obj = Waypoint()
        self.pool.append(obj)
        return obj

    def held(self):
        """(set, identifier) for every entry of every set made."""
        return [(s, k) for s in self.sets for k in list(s._objects)]

    def holders(self, obj):
        return [s for s in self.sets
                if any(o is obj for o in s._objects.values())]

    def held_ids(self):
        return {id(o) for s in self.sets for o in s._objects.values()}

    def op(self, exclude_reclassify=()):
        """One random door op; returns its name (for failure messages)."""
        from engine.appc import native_combat
        from engine.rocks.rock import RockClass
        rng = self.rng
        held = self.held()
        name = rng.choice(("add", "add", "add", "overwrite", "readd", "remove",
                           "delete", "second_name", "reclassify", "order",
                           "delete_me"))
        if name in ("overwrite", "readd", "remove", "delete") and not held:
            name = "add"
        if name == "add":
            rng.choice(self.sets).AddObjectToSet(self.make(), self.fresh("id"))
        elif name == "overwrite":
            s, ident = rng.choice(held)
            obj = rng.choice(self.pool) if rng.random() < 0.5 else self.make()
            s.AddObjectToSet(obj, ident)
        elif name == "readd":
            s, ident = rng.choice(held)
            obj = s._objects[ident]
            s.RemoveObjectFromSet(ident)
            s.AddObjectToSet(obj, ident)   # popped, re-added: the end
        elif name == "remove":
            s, ident = rng.choice(held)
            s.RemoveObjectFromSet(ident)
        elif name == "delete":
            s, ident = rng.choice(held)
            s.DeleteObjectFromSet(ident)
        elif name == "second_name":
            members = [o for s, k in held for o in (s._objects[k],)]
            if members:
                rng.choice(self.sets).AddObjectToSet(rng.choice(members),
                                                     self.fresh("alias"))
        elif name == "reclassify":
            # The rock conversion (engine/rocks/rock.py) is the only
            # __class__ swap; both directions, as the existing flag test.
            cands = [o for o in self.pool
                     if type(o) in (ShipClass, RockClass) and self.holders(o)
                     and id(o) not in exclude_reclassify]
            if cands:
                o = rng.choice(cands)
                o.__class__ = RockClass if type(o) is ShipClass else ShipClass
                native_combat.reclassify(o)
        elif name == "order":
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
        else:  # delete_me
            objs = [o for o in self.pool if hasattr(type(o), "SetDeleteMe")]
            if objs:
                rng.choice(objs).SetDeleteMe(rng.choice((0, 1)))
        return name


def test_planet_sun_and_delete_me_flags_at_the_doors(_own_sets):
    """is_planet / is_sun are pushed at add (isinstance Planet / Sun, decided
    at the door), delete_me at add (the object's ``_delete_me``) and by
    SetDeleteMe, which still writes the attribute it always did."""
    from engine.appc.planet import Planet_Create, Sun_Create
    s = SetClass()
    _own_sets["S"] = s
    planet = Planet_Create(10.0, "")
    sun = Sun_Create(10.0, 10.0, 5.0)
    ship = _ship("Ship")
    for obj, ident in ((ship, "Ship"), (planet, "Planet"), (sun, "Sun")):
        s.AddObjectToSet(obj, ident)
    assert [o for o, _ in _h.combat_roster_objects("planets")] == [planet, sun]
    assert ([o for o, _ in _h.combat_roster_objects("planets_no_sun")]
            == [planet])
    assert ([o for o, _ in _h.combat_roster_objects("collidables")]
            == [ship, planet, sun])
    assert _h.combat_roster_objects("delete_me") == []
    sun.SetDeleteMe(1)
    assert _h.object_delete_me(sun) is True
    ship.SetDeleteMe(1)
    assert [o for o, _ in _h.combat_roster_objects("delete_me")] == [ship, sun]
    ship.SetDeleteMe(0)
    assert [o for o, _ in _h.combat_roster_objects("delete_me")] == [sun]
    # Flagged while no set held it: the door reads it.
    s.RemoveObjectFromSet("Planet")
    planet.SetDeleteMe(1)
    s.AddObjectToSet(planet, "Planet")
    assert ([o for o, _ in _h.combat_roster_objects("delete_me")]
            == [sun, planet])
    _assert_all_rosters()


@pytest.mark.parametrize("seed", range(8))
def test_door_op_differential(_own_sets, seed):
    """Seeded door ops (add, overwrite, re-add, remove, delete, a member
    under a second name, rock reclassification, _sets order writes,
    SetDeleteMe) over ships, rocks, planets, suns, torpedoes, waypoints and
    _NamedStubs: after every op each roster kind equals its Python scan,
    objects and handles (R1)."""
    world = _World(seed)
    ops, nonempty = set(), set()
    reads_with_a_stub_held = 0
    for step in range(160):
        op = world.op()
        ops.add(op)
        _assert_all_rosters((seed, step, op))
        nonempty.update(k for k in _KINDS if _h.combat_roster_objects(k))
        if any(isinstance(o, App._NamedStub)
               for s in App.g_kSetManager._sets.values()
               for o in s._objects.values()):
            reads_with_a_stub_held += 1
    # The scene reached every case it claims to, a _NamedStub member among
    # them while the rosters were read.
    assert ops == {"add", "overwrite", "readd", "remove", "delete",
                   "second_name", "reclassify", "order", "delete_me"}
    assert nonempty == set(_KINDS)
    assert reads_with_a_stub_held > 0


def test_collidables_then_the_radius_filter_is_iter_collidables(_own_sets):
    """The Collidables roster with the consumer's GetRadius() > 0 read per
    row is iter_collidables' member part (Task 3's contract)."""
    from engine.appc import collisions, debris_chunk
    world = _World(99)
    for _ in range(80):
        world.op()
    zeroed = _h.combat_roster_objects("collidables")[0][0]
    zeroed.SetRadius(0.0)               # the radius filter has work to do
    chunks = list(debris_chunk.live())
    from tests.helpers import collision_diff
    members = list(collision_diff.iter_collidables())
    members = members[:len(members) - len(chunks)]
    got = [o for o, _hd in _h.combat_roster_objects("collidables")
           if o.GetRadius() > 0.0]
    assert [id(o) for o in got] == [id(o) for o in members]
    assert all(o is not zeroed for o in got)


def test_review_focus_1_two_identifiers_list_twice_in_every_roster(_own_sets):
    """An object under two identifiers (one set, and across two sets) is
    listed once per entry in every roster, as the Python walk lists it."""
    from engine.appc.planet import Planet_Create
    from engine.rocks.rock import RockClass_Create
    a, b = SetClass(), SetClass()
    _own_sets["A"] = a
    _own_sets["B"] = b
    ship = _ship("Twice")
    rock = RockClass_Create(1.0, name="RockTwice")
    planet = Planet_Create(10.0, "")
    for obj, ident in ((ship, "Twice"), (rock, "RockTwice"), (planet, "P")):
        a.AddObjectToSet(obj, ident)
        a.AddObjectToSet(obj, ident + " again")
        b.AddObjectToSet(obj, ident + " elsewhere")
    ship.SetDeleteMe(1)
    _assert_all_rosters()
    assert ([o for o, _ in _h.combat_roster_objects("ships")]
            == [ship, ship, rock, rock, ship, rock])
    assert [o for o, _ in _h.combat_roster_objects("planets")] == [planet] * 3
    assert [o for o, _ in _h.combat_roster_objects("delete_me")] == [ship] * 3


def test_review_focus_2_a_reclassified_rock_moves_between_rosters(_own_sets):
    """A rock reclassified (``__class__`` swap + native_combat.reclassify)
    mid-session moves between the ships / non-rock / rock rosters and stays
    a collidable, in its slot."""
    from engine.appc import native_combat
    from engine.rocks.rock import RockClass
    s = SetClass()
    _own_sets["S"] = s
    first, turned, last = _ship("First"), _ship("Turned"), _ship("Last")
    for o in (first, turned, last):
        s.AddObjectToSet(o, o.GetName())

    def names(kind):
        return [o.GetName() for o, _ in _h.combat_roster_objects(kind)]

    assert names("non_rock_ships") == ["First", "Turned", "Last"]
    turned.__class__ = RockClass
    native_combat.reclassify(turned)
    _assert_all_rosters()
    assert names("non_rock_ships") == ["First", "Last"]
    assert names("rocks") == ["Turned"]
    assert names("ships") == ["First", "Turned", "Last"]
    assert names("collidables") == ["First", "Turned", "Last"]
    turned.__class__ = ShipClass
    native_combat.reclassify(turned)
    _assert_all_rosters()
    assert names("rocks") == []
    assert names("non_rock_ships") == ["First", "Turned", "Last"]


def _lockstep(kind, world, stats, exclude):
    """Walk `kind`'s lazy native roster beside its Python generator, one
    member at a time, random door ops between two members: equal step by
    step, objects and handles. Every ship in the scene has a row, and the
    pool keeps every object alive, so nothing is passed over."""
    py = _python_gen(kind)
    nat = _h.combat_roster_iter(kind)
    end = object()
    ops = []
    while True:
        a = next(py, end)
        b = next(nat, end)
        assert a is (end if b is end else b[0]), (kind, ops)
        if a is end:
            break
        assert b[1] == set_index._handle(a), (kind, ops)
        stats["yields"] += 1
        if not world.holders(a):
            stats["gone_yields"] += 1   # found through the registry
        if len(ops) < 60:
            for _ in range(2):
                # An object that left every set keeps its snapshot's flags
                # (the rosters' documented rule): it is not reclassified.
                held = world.held_ids()
                exclude.update(id(o) for o in world.pool if id(o) not in held)
                ops.append(world.op(exclude_reclassify=exclude))
    assert nat.passed_row_less() == 0, (kind, ops)
    stats["ops"] += len(ops)


def test_lazy_roster_follows_the_generator_with_python_mid_walk(_own_sets):
    """Review Focus 3: a walk that runs Python between members follows the
    generator's snapshot-when-reached rule, for every ship kind (the lazy
    iterator's), under random door ops run between two members (a member
    added or removed in the set being walked, in a set not reached yet,
    reclassified before it is reached, flagged SetDeleteMe, the set order
    rewritten), seeded."""
    stats = dict(yields=0, gone_yields=0, ops=0)
    for seed in range(6):
        world = _World(1000 + seed)
        for _ in range(80):
            world.op()
        exclude = set()
        for kind in _SHIP_KINDS:
            _lockstep(kind, world, stats, exclude)
            _assert_all_rosters((seed, kind))
    # The walks reached the cases they claim to.
    assert stats["yields"] > 300, stats
    assert stats["gone_yields"] > 0, stats


def test_review_focus_3_named_mid_walk_cases(_own_sets):
    """The snapshot-when-reached rule, case by case, for the lazy roster
    and the generator alike: a ship added to the set being walked is not
    seen, one added to a set not reached yet is; one removed from a set not
    reached yet is not, a later one removed from the set being walked still
    is (the snapshot); a later member reclassified to a rock is tested when
    reached."""
    from engine.appc import native_combat
    from engine.rocks.rock import RockClass
    s1, s2 = SetClass(), SetClass()
    _own_sets["S1"] = s1
    _own_sets["S2"] = s2
    a, b, c = _ship("A"), _ship("B"), _ship("C")
    d, e = _ship("D"), _ship("E")
    for o in (a, b, c):
        s1.AddObjectToSet(o, o.GetName())
    for o in (d, e):
        s2.AddObjectToSet(o, o.GetName())
    keep = []

    def walk(it):
        out = []
        for item in it:
            obj = item[0] if isinstance(item, tuple) else item
            out.append(obj.GetName())
            if obj is a:
                late = _ship("Late")              # set being walked: unseen
                keep.append(late)
                s1.AddObjectToSet(late, "Late")
                ahead = _ship("Ahead")            # set not reached: seen
                keep.append(ahead)
                s2.AddObjectToSet(ahead, "Ahead")
                s2.RemoveObjectFromSet("D")       # not reached: gone
                s1.RemoveObjectFromSet("C")       # snapshot: still seen
                b.__class__ = RockClass           # reached later: tested then
                native_combat.reclassify(b)
        return out

    def restore():
        s1.RemoveObjectFromSet("Late")
        s2.RemoveObjectFromSet("Ahead")
        s2.AddObjectToSet(d, "D")
        s1.AddObjectToSet(c, "C")
        b.__class__ = ShipClass
        native_combat.reclassify(b)
        s2.RemoveObjectFromSet("E")   # D was re-added last: E after it again
        s2.AddObjectToSet(e, "E")

    from engine.appc import ship_iter
    want = walk(ship_iter.iter_non_rock_ships())
    assert want == ["A", "C", "E", "Ahead"]
    restore()
    assert [o.GetName() for o, _ in _h.combat_roster_objects(
        "non_rock_ships")] == ["A", "B", "C", "D", "E"]
    got = walk(_h.combat_roster_iter("non_rock_ships"))
    assert got == want


def test_r2_the_lazy_roster_passes_over_a_collected_ship(_own_sets):
    """R2: a ship deleted from every set and collected mid-walk is passed
    over (a Python snapshot would have kept it alive); the walk goes on."""
    s = SetClass()
    _own_sets["S"] = s
    first, gone, last = _ship("First"), _ship("Gone"), _ship("Last")
    for o in (first, gone, last):
        s.AddObjectToSet(o, o.GetName())
    ref = weakref.ref(gone)
    del gone
    it = _h.combat_roster_iter("ships")
    obj, _hd = next(it)
    assert obj is first
    s.DeleteObjectFromSet("Gone")
    gc.collect()
    assert ref() is None
    assert [o.GetName() for o, _ in it] == ["Last"]
    assert it.passed_row_less() == 0


def test_roster_kinds_refuse_an_unknown_name():
    with pytest.raises(ValueError):
        _h.combat_roster_objects("moons")
    with pytest.raises(ValueError):
        _h.combat_roster_iter("moons")


@pytest.mark.parametrize("kind", ["planets", "planets_no_sun", "collidables",
                                  "delete_me"])
def test_the_lazy_roster_serves_only_the_ship_kinds(kind):
    """Fix round 1 ruling: combat_roster_iter refuses every kind but ships,
    non_rock_ships and rocks. A member that left every set mid-walk is
    admitted on its snapshot's flags, which a SetDeleteMe after it left
    would make wrong, and a live row-less member (a torpedo) would be
    passed over: neither is a recorded ruling, so those walks take the
    snapshot (combat_roster_objects), which serves every kind."""
    with pytest.raises(ValueError):
        _h.combat_roster_iter(kind)
    assert isinstance(_h.combat_roster_objects(kind), list)
    for ok in _SHIP_KINDS:
        iter(_h.combat_roster_iter(ok))


def test_a_lazy_walk_sees_a_replaced_set_manager(monkeypatch):
    """Final review M-3: the lazy roster (roster::Lazy) registers a REPLACED
    App.g_kSetManager when its walk begins, as Cursor::begin does, so a walk
    begun with no stage's sync before it reads the new manager's sets, not
    the old manager's order. Nothing here calls current_manager_sync."""
    from engine.appc import sets as sets_mod
    from engine.appc.sets import SetManager
    old = App.g_kSetManager
    sets_mod.current_manager_sync()     # the old manager is the current one
    mine = _ship("NewManagersShip")
    pSet = SetClass()
    new = SetManager()
    new._sets["NM"] = pSet
    pSet.AddObjectToSet(mine, "NewManagersShip")
    try:
        monkeypatch.setattr(App, "g_kSetManager", new)
        for kind in _SHIP_KINDS:
            got = [o for o, _hd in _h.combat_roster_iter(kind)]
            want = [] if kind == "rocks" else [mine]
            assert got == want, kind
        assert sets_mod._current_manager is new
    finally:
        monkeypatch.undo()
        sets_mod.register_current_manager(old)


# ── Stage 4c Task 2: the per-tick ship list is the Ships roster ─────────────
# host_loop._all_ships_for_tick (sim.ship_list) reads combat_roster_objects
# ("ships"); ship_iter.iter_ships stays as its frozen oracle (spec R1, R4).
# The oracle runs first, then iter_ships is made to raise, so the list can
# only come from the roster.

def _assert_tick_list_is_iter_ships(monkeypatch, where=""):
    from engine import host_loop
    from engine.appc import ship_iter
    want = list(ship_iter.iter_ships())

    def _no_python_walk(*_a, **_k):
        raise AssertionError("the tick list walked iter_ships")
    from engine.appc import native_combat
    with monkeypatch.context() as mp:
        mp.setattr(ship_iter, "iter_ships", _no_python_walk)
        mp.setattr(host_loop, "_iter_ships", _no_python_walk, raising=False)
        got = host_loop._all_ships_for_tick()
        # The tick's list in the host since Stage 11+12 Task B2: the same
        # read, its handles held for the step scan (combat_step_roster).
        held = native_combat.tick_ships()
    native_combat.clear_step()
    assert type(got) is list, where
    assert [id(o) for o in got] == [id(o) for o in want], where
    assert type(held) is list, where
    assert [id(o) for o in held] == [id(o) for o in want], where
    return got


@pytest.mark.parametrize("seed", range(8))
def test_the_tick_ship_list_is_iter_ships_under_door_ops(_own_sets, seed,
                                                         monkeypatch):
    """After every seeded door op of Task 1's scenes the per-tick ship list
    equals list(iter_ships()), order and multiplicity (R1): rocks in,
    _NamedStubs out, a ship under two names twice. (A row-less ship, R3:
    tests/unit/test_stage4c_ship_list.py.)"""
    world = _World(seed)
    twice = 0
    for step in range(160):
        op = world.op()
        got = _assert_tick_list_is_iter_ships(monkeypatch, (seed, step, op))
        ids = [id(o) for o in got]
        twice += len(ids) - len(set(ids))
    assert twice > 0
