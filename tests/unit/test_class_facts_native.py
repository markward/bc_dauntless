"""THE CLASS FACTS are C (native/src/host/class_facts.h; C runtime phase 2,
T20 slice 20-G5a commit C1, decision G5-1).

What native_combat's `_flags` computed at every registration and pushed
through `combat_set_i` (the deleted `_push_extras` loop) is computed and
written by C in the loop's place (`_push_extras`' first statement), with
the same isinstance order and the same MRO reads. The deleted Python was
frozen in tests/helpers/oracle_class_facts.py; its answers are recorded in
tests/fixtures/class_fact_vectors.json.gz (tests/helpers/answer_stream.py):
every row class's facts and every engine subsystem class's per-type answers
are held to them, over values that differ from class to class (a fact read
from the wrong source, or never written, cannot match by coincidence)."""
import gc
import sys
import threading
import weakref

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from tests.helpers import answer_stream as ans
from tests.helpers import art_members
from tests.helpers import oracle_class_facts as oracle
from tests.helpers import sub_members

#: The facts a row holds, in the deleted dict's order. (The dict's
#: nebula_stock, warp_lookup_stock, def_ship_stock, warp_hold_stock and
#: is_warping_stock are no row fields since T20 slice 20-G5b -- three were
#: the constant 1, two the same isinstance as a fact kept -- so the frozen
#: `_flags`' answer is compared over the row's facts only.)
OBJECT_FACTS = ("is_meta_nebula", "is_damageable", "has_posed_parts",
                "is_ship_class", "arriving")
SUBSYSTEM_FACTS = ("weapon_kind", "dmg_class", "power_kind", "is_repair_bay",
                   "warp_in_kind")
#: The frozen dict's facts the row no longer holds (see above).
DELETED_FACTS = frozenset({"nebula_stock", "warp_lookup_stock",
                           "def_ship_stock", "warp_hold_stock",
                           "is_warping_stock"})
CLASS_ANSWERS = ("weapon_kind", "dmg_class", "power_kind", "is_repair_bay",
                 "warp_in_kind")


@pytest.fixture(autouse=True)
def _answers(request):
    """The frozen class facts' recorded answers, one stream per test."""
    yield from ans.stream(request, "class_fact", "class_facts")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    oracle.reset()
    yield
    nc.drain()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _row_facts(obj):
    """(what the row holds, what the frozen `_flags` answered, recorded),
    over the frozen dict's keys in its order less the deleted facts (which
    the row must not hold)."""
    h = handle_of(obj)
    want = ans.plain(ans.want(
        "facts " + _qualname(type(obj)),
        lambda: {k: v for k, v in oracle._flags(obj, h).items()
                 if k not in DELETED_FACTS}))
    row = _h.combat_dump(h)
    assert not DELETED_FACTS & set(row), sorted(DELETED_FACTS & set(row))
    return {k: row[k] for k in want}, want


def _oracle_answers(cls):
    return {"weapon_kind": oracle._weapon_kind_of_class(cls),
            "dmg_class": oracle._dmg_class(cls),
            "power_kind": oracle._power_kind(cls),
            "is_repair_bay": oracle._is_repair_bay(cls),
            "warp_in_kind": oracle._warp_in_kind(cls)}


def _wing_pose(deg):
    from engine.appc import part_pose
    return part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), deg)


def _posed_ship():
    """A ShipClass with a part drawn off its NIF pose (has_posed_parts 1)."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    _h.art_state_put(ship, poses={"left wing": _wing_pose(10.0)})
    return ship


def _arriving_ship():
    """A ShipClass whose warp slot holds an engine with a slide (arriving 1)."""
    from engine.appc.math import TGMatrix3
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import WarpEngineSubsystem
    ship = ShipClass()
    warp = WarpEngineSubsystem("Facts Warp")
    ship.SetWarpEngineSubsystem(warp)
    sub_members.put(warp, _dewarp_drive=(0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                    + tuple(TGMatrix3().MakeIdentity().as_tuple()) + (0.0,))
    return ship


#: The engine ObjectClass subclasses `_stock_objects` cannot build with no
#: arguments, or that register no Object row when built, each with why its
#: facts are covered anyway (20-G5a review X M-4; hygiene slice 2.9 closed
#: it, minors C36). A new subclass that is neither built nor named here
#: fails test_every_engine_object_class_is_covered.
_OBJECT_EXCLUSIONS = {
    # Constructors with required arguments; every fact of theirs is the
    # base ObjectClass's (no MetaNebula, Damageable or Ship base), which
    # the built ObjectClass and PlacementObject cover.
    "engine.appc.backdrops.Backdrop": "takes a name",
    "engine.appc.lights.Light": "takes six light parameters",
    "engine.appc.target_menu.STSubsystemMenu": "takes its subsystem",
    # Built bare it registers no row (measured): no Object facts to
    # compare here.
    "engine.appc.projectiles.Torpedo": "registers no Object row",
}


def _engine_object_classes():
    from tests.unit.test_native_combat_mirror import (_all_subclasses,
                                                      _registered_bases)
    from engine.appc.objects import ObjectClass
    _registered_bases()                     # imports every engine module
    return sorted((c for c in _all_subclasses(ObjectClass)
                   if c.__module__.startswith("engine.")),
                  key=lambda c: (c.__module__, c.__qualname__))


def _qualname(cls):
    return "%s.%s" % (cls.__module__, cls.__qualname__)


def _stock_objects():
    """Every engine class that registers an Object row: the eight whose
    state a fact reads, built through their factories (a ship, a rock, a
    planet, a sun, a nebula ...), then one of every other engine ObjectClass
    subclass built with no arguments (derived, not a hand list: 20-G5a
    review X M-4), less `_OBJECT_EXCLUSIONS`."""
    from engine.appc.ai import ProximityCheck_Create
    from engine.appc.nebula import MetaNebula_Create
    from engine.appc.objects import DamageableObject
    from engine.appc.placement import Waypoint_Create
    from engine.appc.planet import Planet_Create, Sun_Create
    from engine.rocks.rock import RockClass_Create
    made = [App.ShipClass_Create("Facts Ship"),
            RockClass_Create(2.0, seed="facts", name="Facts Rock"),
            DamageableObject(), Planet_Create(100.0, ""),
            Sun_Create(500.0, 50.0, 10.0), MetaNebula_Create(),
            Waypoint_Create("Facts Waypoint", "nowhere"),
            ProximityCheck_Create()]
    have = {type(o) for o in made}
    for cls in _engine_object_classes():
        if cls in have or _qualname(cls) in _OBJECT_EXCLUSIONS:
            continue
        made.append(cls())
    return made


def _covered_and_excluded():
    """(the classes `_stock_objects` built with a row, the excluded ones
    that really cannot be built with no arguments or register no row)."""
    built = {type(o) for o in _stock_objects() if handle_of(o) is not None}
    excluded = set()
    for cls in _engine_object_classes():
        if _qualname(cls) not in _OBJECT_EXCLUSIONS:
            continue
        try:
            obj = cls()
        except TypeError:
            excluded.add(cls)
            continue
        if handle_of(obj) is None:
            excluded.add(cls)
    return built, excluded


def _engine_subsystem_classes():
    from tests.unit.test_native_combat_mirror import (_all_subclasses,
                                                      _registered_bases)
    from engine.appc.subsystems import ShipSubsystem
    _registered_bases()                     # imports every engine module
    return sorted((c for c in _all_subclasses(ShipSubsystem)
                   if c.__module__.startswith("engine.")),
                  key=lambda c: (c.__module__, c.__qualname__))


def _engine_subsystems():
    out = []
    for cls in _engine_subsystem_classes():
        try:
            out.append(cls("Facts " + cls.__name__))
        except TypeError:
            continue                        # a class with another signature
    return out


# ── The Object side covers every engine class (C36) ────────────────────────

def test_every_engine_object_class_is_covered():
    """Every engine ObjectClass subclass is built by `_stock_objects` with
    an Object row, or named in `_OBJECT_EXCLUSIONS` and really unbuildable
    with no arguments or row-less (the reason it names holds)."""
    built, excluded = _covered_and_excluded()
    for cls in _engine_object_classes():
        name = _qualname(cls)
        if name in _OBJECT_EXCLUSIONS:
            assert cls in excluded, (name, _OBJECT_EXCLUSIONS[name])
        else:
            assert cls in built, name
    assert {_qualname(c) for c in excluded} == set(_OBJECT_EXCLUSIONS)


# ── The Python is gone ──────────────────────────────────────────────────────

def test_the_python_class_fact_code_is_gone():
    for name in ("_flags", "_weapon_kind", "_weapon_kind_of_class",
                 "_warp_in_kind", "_is_repair_bay", "_power_kind",
                 "_dmg_class", "_dmg_class_of", "_dmg_snapshot",
                 "_kind_by_type", "_repair_bay_by_type", "_power_kind_by_type",
                 "_dmg_classes", "_WEAPON_KINDS", "_POWER_KINDS", "_dmg_stock",
                 # the loop's write wrapper, its last user gone with it
                 "_call"):
        assert not hasattr(nc, name), name


def test_the_oracle_holds_its_own_kind_ids():
    """CC-2 (fix round 1, review X m6): the frozen oracle names no live
    native_combat name (20-Z may delete `_kind` / `_KIND_SHIFT`): its kind
    ids are its own, equal to the build's."""
    assert oracle._kind is not nc._kind
    assert oracle._KIND_SHIFT == _h.COMBAT_KIND_SHIFT
    for name in ("Object", "Subsystem", "AiNode", "Condition"):
        assert oracle._kind(name) == dict(_h.combat_kinds())[name]


# ── The rows: C against the frozen Python ───────────────────────────────────

def test_every_row_class_holds_the_frozen_facts_over_distinct_values():
    """Every stock Object class, a posed and an arriving ship, and every
    engine subsystem class: the row holds what the frozen `_flags` answers.
    Each fact that a class can move takes at least two values over the set
    (weapon_kind every kind 0..8, power_kind every kind -1..3), so a fact
    written from the wrong source, or not written, cannot match."""
    # The classes engine code makes at run time (a `<locals>` qualname)
    # are the process's history, so the recorded facts are asked of the
    # module-level classes only (test_every_engine_object_class_is_covered
    # still builds every class).
    objects = [o for o in _stock_objects()
               if "<locals>" not in type(o).__qualname__]
    posed, arriving = _posed_ship(), _arriving_ship()
    # Their state was made after their registration: written again here.
    for ship in (posed, arriving):
        _h.class_facts_write(ship, handle_of(ship))
    subs = [o for o in _engine_subsystems()
            if "<locals>" not in type(o).__qualname__]
    seen = {}
    for obj in objects + [posed, arriving] + subs:
        got, want = _row_facts(obj)
        assert got == want, type(obj).__name__
        assert tuple(want) == (OBJECT_FACTS if obj in objects + [posed, arriving]
                               else SUBSYSTEM_FACTS), type(obj).__name__
        for k, v in want.items():
            seen.setdefault(k, set()).add(v)
    for k in OBJECT_FACTS + SUBSYSTEM_FACTS:
        assert len(seen[k]) >= 2, (k, seen[k])
    assert seen["weapon_kind"] == set(range(9))
    assert seen["power_kind"] == {-1, 0, 1, 2, 3}
    assert len(subs) >= 20


def test_every_engine_subsystem_class_answers_as_the_frozen_python():
    """The per-type answers over every engine ShipSubsystem class (and
    two that are none), class for class."""
    from engine.appc.objects import ObjectClass
    classes = [c for c in _engine_subsystem_classes()
               if "<locals>" not in c.__qualname__] + [ObjectClass, object]
    values = {k: set() for k in CLASS_ANSWERS}
    for cls in classes:
        want = ans.plain(ans.want("answers " + _qualname(cls),
                                  lambda: _oracle_answers(cls)))
        assert _h.test_class_facts_of_class(cls) == want, cls
        assert _h.weapon_kind_of_class(cls) == want["weapon_kind"], cls
        for k, v in want.items():
            values[k].add(v)
    assert all(len(v) >= 2 for v in values.values()), values


def test_a_non_class_raises_issubclass_s_type_error():
    with pytest.raises(TypeError, match="issubclass"):
        oracle._weapon_kind_of_class(5)
    with pytest.raises(TypeError, match="issubclass"):
        _h.weapon_kind_of_class(5)


def test_a_row_of_no_fact_kind_is_written_nothing():
    """A Set, an Ammo and a Property row have no class fact: the write
    leaves the row as it was (the deleted `_flags` answered {})."""
    from engine.appc.properties import SensorProperty
    from engine.appc.sets import SetClass
    from engine.appc.weapon_subsystems import TorpedoAmmoType
    prop = SensorProperty("Facts Array")
    nc.register(prop, "Property")
    for obj in (SetClass(), TorpedoAmmoType("Facts photon"), prop):
        h = handle_of(obj)
        assert oracle._flags(obj, h) == {}
        before = _h.combat_dump(h)
        _h.class_facts_write(obj, h)
        assert _h.combat_dump(h) == before, type(obj).__name__


def _swapped_subsystem():
    """A HullSubsystem's row, its object then made a PhaserSystem: every
    class fact the swap moves differs from the row's."""
    from engine.appc.subsystems import HullSubsystem
    from engine.appc.weapon_subsystems import PhaserSystem
    sub = HullSubsystem("Facts Hull")
    sub.__class__ = PhaserSystem
    got, want = _row_facts(sub)
    assert got != want
    return sub, got, want


def test_the_write_follows_the_class_the_object_has_now():
    sub, _was, want = _swapped_subsystem()
    _h.class_facts_write(sub, handle_of(sub))
    assert _row_facts(sub)[0] == want


# (T20 slice 20-Xb X-6: test_reclassify_still_writes_the_facts_again, 20-G5a's
# pin that reclassify re-pushed the class facts, goes with reclassify; the
# write itself is test_the_write_follows_the_class_the_object_has_now above.)


def test_a_stale_handle_raises_the_write_s_value_error():
    """A row freed under its handle: the write raises the mirror's
    ValueError (the deleted combat_set_i's, through pybind) and writes no
    other row."""
    sub, _was, _want = _swapped_subsystem()
    h = handle_of(sub)
    other = App.ShipClass_Create("Facts Other")
    before = _row_facts(other)[0]
    _h.combat_unregister(h)
    with pytest.raises(ValueError, match="combat mirror"):
        _h.class_facts_write(sub, h)
    assert _row_facts(other)[0] == before


# ── The pose table: the next statement, reading the written facts ──────────

def _spy_pieces(monkeypatch):
    """The pose table push's last step calls hull_bounds.sync_native_pieces
    BY NAME (part_slots.h): the spy records the row's facts at that call and
    the names it was handed."""
    from engine.appc import hull_bounds
    real = hull_bounds.sync_native_pieces
    seen = []

    def spy(ship, names):
        row = _h.combat_dump(handle_of(ship))
        seen.append((row["is_ship_class"], row["has_posed_parts"],
                     len(row["part_poses"]), tuple(names)))
        return real(ship, names)
    monkeypatch.setattr(hull_bounds, "sync_native_pieces", spy)
    return seen


def test_a_ship_s_pose_table_is_pushed_after_its_facts(monkeypatch):
    """`_push_extras`' next statement for an Object row: a ShipClass with a
    handle gets its pose table pushed with ITS has_posed_parts, read back
    from the row just written (facts first, then the table)."""
    ship = _posed_ship()
    seen = _spy_pieces(monkeypatch)
    _h.class_facts_write(ship, handle_of(ship))
    names = tuple(_h.part_pose_names(ship))
    assert seen == [(1, 1, len(names), names)], seen
    assert names


def test_a_registration_pushes_the_pose_table_after_the_facts(monkeypatch):
    """At registration the row is fresh (every fact 0): a ship registered at
    configure with its leaf and poses already set gets its pose table in the
    registration, so the table's push must read the facts the registration
    has just written (is_ship_class 1, has_posed_parts 1), never the fresh
    row's zeros."""
    from engine.appc.ships import ShipClass
    nc._unconfigure()
    ship = ShipClass()
    assert handle_of(ship) is None              # pending
    art_members.set_leaf(ship, "birdofprey")
    _h.art_state_put(ship, poses={"left wing": _wing_pose(10.0)})
    seen = _spy_pieces(monkeypatch)
    nc.configure({})
    names = tuple(_h.part_pose_names(ship))
    assert names and seen == [(1, 1, len(names), names)], seen


def test_no_pose_table_for_an_object_that_is_no_ship(monkeypatch):
    from engine.appc.objects import DamageableObject
    obj = DamageableObject()
    seen = _spy_pieces(monkeypatch)
    _h.class_facts_write(obj, handle_of(obj))
    assert seen == []


def test_an_unposed_ship_gets_an_empty_table(monkeypatch):
    """has_posed_parts 0 read back (fix round 1, review Y m-1): a leafed ship
    whose only pose is the NIF pose gets an empty table, and its hull pieces
    are handed no names."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    _h.art_state_put(ship, poses={"left wing": _wing_pose(0.0)})
    seen = _spy_pieces(monkeypatch)
    _h.class_facts_write(ship, handle_of(ship))
    assert seen == [(1, 0, 0, ())], seen


def test_no_pose_table_for_an_object_without_a_handle(monkeypatch):
    """The pose step's handle guard (`_h.handle_of(obj) is not None`; fix
    round 1, review Y m-5): a posed ShipClass with no row, written into
    another ship's row, pushes no table into that row."""
    from engine.appc.ships import ShipClass
    nc._unconfigure()
    rowless = ShipClass()
    _h.combat_pending_clear()                  # never given a row
    nc.configure({})
    assert handle_of(rowless) is None
    art_members.set_leaf(rowless, "birdofprey")
    _h.art_state_put(rowless, poses={"left wing": _wing_pose(10.0)})
    other = App.ShipClass_Create("Facts Other")
    h = handle_of(other)
    assert len(_h.combat_dump(h)["part_poses"]) == 0
    _h.class_facts_write(rowless, h)
    row = _h.combat_dump(h)
    assert row["is_ship_class"] == 1 and row["has_posed_parts"] == 1
    assert len(row["part_poses"]) == 0


# ── CC-5: every fact computed before the first write (review Y I-1) ─────────

def test_a_raise_while_computing_an_object_s_facts_writes_none():
    """The deleted `_flags` built its dict before the loop wrote it: a raise
    in a later fact (here ShipClass, read by name, made a non-class) leaves
    the row as it was, its first fact (is_meta_nebula, which this patch
    would move to 1) included."""
    from engine.appc import nebula, ships
    from engine.appc.objects import DamageableObject
    obj = DamageableObject()
    h = handle_of(obj)
    was = _row_facts(obj)[0]
    assert was["is_meta_nebula"] == 0
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(nebula, "MetaNebula", DamageableObject)
        mp.setattr(ships, "ShipClass", 5)
        with pytest.raises(TypeError):
            _h.class_facts_write(obj, h)
    assert _row_facts(obj)[0] == was


def test_a_raise_while_computing_a_subsystem_s_facts_writes_none(monkeypatch):
    """The Subsystem side: the last answer (warp_in_kind, WarpEngineSubsystem
    read by name, made a non-class) raises, and the row's weapon_kind (which
    the swapped class would move 0 -> 1) is unchanged."""
    from engine.appc import subsystems
    sub, was, _want = _swapped_subsystem()
    assert was["weapon_kind"] == 0
    monkeypatch.setattr(subsystems, "WarpEngineSubsystem", 5)
    with pytest.raises(TypeError):
        _h.class_facts_write(sub, handle_of(sub))
    assert _h.combat_dump(handle_of(sub))["weapon_kind"] == 0


# ── The memo ────────────────────────────────────────────────────────────────

def _decided():
    return _h.test_class_facts_counts()["decided"]


def test_each_answer_is_decided_once_per_type_until_reset():
    from engine.appc.weapon_subsystems import PhaserBank

    class Local(PhaserBank):
        pass
    d0 = _decided()
    assert _h.weapon_kind_of_class(Local) == 5
    d1 = _decided()
    assert d1 == d0 + 1
    assert _h.weapon_kind_of_class(Local) == 5
    assert _decided() == d1                  # remembered
    nc.reset()                               # forgets (the caches' clears)
    assert _h.weapon_kind_of_class(Local) == 5
    assert _decided() == d1 + 1


def test_a_class_changed_since_is_decided_again():
    """The memo is keyed on the type's version: a class re-based since its
    answer is asked afresh (the deleted dict kept the stale answer until
    reset(); END behaviour list)."""
    from engine.appc.weapon_subsystems import PhaserBank, TorpedoTube

    class Local(PhaserBank):
        pass
    assert _h.weapon_kind_of_class(Local) == 5
    d = _decided()
    Local.__bases__ = (TorpedoTube,)
    assert _h.weapon_kind_of_class(Local) == 8
    assert _decided() == d + 1


def test_the_memo_holds_no_class():
    """A class a test defines is freed once the test drops it (the deleted
    caches held it until reset(): tests/unit/test_subsystem_obj_type.py's
    classification walk saw it)."""
    from engine.appc.weapon_subsystems import PhaserSystem

    class Local(PhaserSystem):
        pass
    _h.test_class_facts_of_class(Local)
    gone = weakref.ref(Local)
    del Local
    gc.collect()
    assert gone() is None


def test_another_thread_s_ask_answers_and_remembers_nothing():
    from engine.appc.weapon_subsystems import TractorBeam

    class Local(TractorBeam):
        pass
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        d = _decided()
        assert _h.weapon_kind_of_class(Local) == 7
        assert _h.weapon_kind_of_class(Local) == 7
        # Off the main thread nothing is written, the TEST-ONLY decisions
        # counter included (fix round 1, review X m2).
        assert _decided() == d
    finally:
        _h.test_set_main_ident(None)
    d = _decided()
    assert _h.weapon_kind_of_class(Local) == 7
    assert _decided() == d + 1                  # not remembered: decided now
    assert _h.weapon_kind_of_class(Local) == 7
    assert _decided() == d + 1                  # kept on the main thread


def test_warp_in_kind_is_read_at_every_ask(monkeypatch):
    """The deleted `_warp_in_kind` had no cache: the class is read from
    `engine.appc.subsystems` at each ask, so a rebinding is seen at once."""
    from engine.appc import subsystems
    from engine.appc.subsystems import HullSubsystem
    assert _h.test_class_facts_of_class(HullSubsystem)["warp_in_kind"] == 0
    monkeypatch.setattr(subsystems, "WarpEngineSubsystem", HullSubsystem)
    assert _h.test_class_facts_of_class(HullSubsystem)["warp_in_kind"] == 1


# ── THE MAIN-THREAD RULE ────────────────────────────────────────────────────

@pytest.mark.parametrize("door", ["class_facts_write", "class_facts_forget"])
def test_a_writer_checks_the_thread_before_configure(door):
    sub, _was, _want = _swapped_subsystem()
    h = handle_of(sub)
    call = {"class_facts_write": lambda: _h.class_facts_write(sub, h),
            "class_facts_forget": _h.class_facts_forget}[door]
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^%s: off the main thread" % door):
            call()
    finally:
        _h.test_set_main_ident(None)


def test_off_the_main_thread_the_write_reads_and_writes_nothing():
    """Refused FIRST: no per-type decision made, the row as it was."""
    sub, was, _want = _swapped_subsystem()
    nc.reset()                              # the memo empty: a read decides
    d = _decided()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^class_facts_write: off"):
            _h.class_facts_write(sub, handle_of(sub))
    finally:
        _h.test_set_main_ident(None)
    assert _decided() == d
    assert _row_facts(sub)[0] == was


def test_off_the_main_thread_the_forget_keeps_the_memo():
    from engine.appc.weapon_subsystems import PulseWeapon
    _h.weapon_kind_of_class(PulseWeapon)
    d = _decided()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError, match="^class_facts_forget: off"):
            _h.class_facts_forget()
    finally:
        _h.test_set_main_ident(None)
    _h.weapon_kind_of_class(PulseWeapon)
    assert _decided() == d                  # still remembered


# ── CPA-66 ──────────────────────────────────────────────────────────────────

@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_counts_read_is_the_record_before_any_python_runs():
    """test_class_facts_counts copies its counters before it builds the
    dict: a collection's callback that decides meanwhile does not reach the
    answer."""
    from engine.appc.weapon_subsystems import PhaserBank
    nc.reset()
    ran = []

    def decide_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.weapon_kind_of_class(PhaserBank)

    d = _decided()
    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.set_threshold(1)
        gc.callbacks.append(decide_meanwhile)
        gc.enable()
        got = _h.test_class_facts_counts()
    finally:
        gc.callbacks.remove(decide_meanwhile)
        gc.set_threshold(*threshold)
        if not was_enabled:
            gc.disable()
        del hold
    assert ran, "no collection ran inside the read"
    assert got["decided"] == d
    assert _decided() == d + 1


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_class_answers_read_is_the_record_before_any_python_runs():
    """CPA-66 (fix round 1, review X m8): test_class_facts_of_class decides
    every answer before it builds its dict, so a collection's callback that
    re-bases the class (and forgets the memo) meanwhile does not reach the
    answer; the next read sees the new base."""
    from engine.appc.weapon_subsystems import PhaserBank, TorpedoTube

    class Local(PhaserBank):
        pass
    ran = []

    def rebase_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            Local.__bases__ = (TorpedoTube,)
            _h.class_facts_forget()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.set_threshold(1)
        gc.callbacks.append(rebase_meanwhile)
        gc.enable()
        got = _h.test_class_facts_of_class(Local)
    finally:
        gc.callbacks.remove(rebase_meanwhile)
        gc.set_threshold(*threshold)
        if not was_enabled:
            gc.disable()
        del hold
    assert ran, "no collection ran inside the read"
    assert got["weapon_kind"] == 5
    assert _h.test_class_facts_of_class(Local)["weapon_kind"] == 8
