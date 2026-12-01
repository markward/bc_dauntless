"""The native base type and the lifetime of an App object's native records
(C runtime phase 2 Task 5; spec docs/superpowers/specs/2026-11-21-c-runtime-
phase2-native-objects-design.md §5.1 and §10 "Native base type").

Every App object derives ``_dauntless_host.NativeBase`` (native/src/host/
native_base.h): its instance struct carries the combat-mirror row handle
(``_dauntless_host.handle_of(obj)``) and, for an ObjectClass, its transform
slot. The SHADOW owns the records: its dealloc records their free, running
no Python, and native_combat.drain() applies it. The row object table's
entry for the one canonical shadow is a back-pointer that owns nothing: an
untracked, callback-less weakref CPython clears at the shadow's death and,
in a cyclic collection, before any finaliser (an SDK ``__del__`` sees
None; ruling T5-1) -- one weakref object a row in memory, zero GC cost. It
replaced the Stage 7e ``RowToken`` in ``__dict__["_nrow"]`` and
the ``__dict__["_nslot"]`` handle, which no engine code names any more.

The free events themselves (refcount, cycle, frozen, another thread,
forget_rows, a registration that raises) stay pinned by
tests/unit/test_native_row_free_events.py.
"""
import ast
import copy
import gc
import os
import pickle
import weakref

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from tests.helpers import row_read  # noqa: E402
from tests.helpers import ship_members

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

KINDS = ("Object", "Subsystem", "AiNode", "Condition", "Ammo", "Set")


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    gc.collect()
    nc.drain()
    yield
    nc.reset()


@pytest.fixture
def no_auto_gc():
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


def _make(kind):
    if kind == "Object":
        from engine.appc.objects import ObjectClass
        return ObjectClass()
    if kind == "Subsystem":
        from engine.appc.subsystems import SensorSubsystem
        return SensorSubsystem("Base")
    if kind == "AiNode":
        from engine.appc.ai import PlainAI
        return PlainAI()
    if kind == "Ammo":
        from engine.appc.weapon_subsystems import TorpedoAmmoType
        return TorpedoAmmoType("Photon")
    if kind == "Set":
        from engine.appc.sets import SetClass_Create
        return SetClass_Create()
    if kind == "Property":
        # A hardpoint template: its row is lazy (a subsystem naming it
        # registers it), so register it here.
        from engine.appc.properties import ShieldProperty
        prop = ShieldProperty("Base Shields")
        nc.register(prop, "Property")
        return prop
    from engine.appc.ai import TGCondition
    return TGCondition()


def _forget_id(obj):
    from engine.core import ids
    get = getattr(obj, "GetObjID", None)
    if get is not None:
        oid = get()
        if isinstance(oid, int):
            ids.unregister(oid)


def _pending(h):
    return h in [e[0] for e in _h.combat_pending_frees()]


# ── The base type ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_every_row_owner_is_a_native_base_carrying_its_handle(kind):
    obj = _make(kind)
    assert isinstance(obj, _h.NativeBase)
    h = _h.handle_of(obj)
    assert isinstance(h, int) and h >= 0
    assert h >> nc._KIND_SHIFT == nc._kind(kind)
    # The handle lives in the base, never in the instance dict.
    assert "_nslot" not in obj.__dict__ and "_nrow" not in obj.__dict__
    assert gc.is_tracked(obj)                    # the collector sees it
    assert weakref.ref(obj)() is obj             # __weakref__ kept


def test_tgobject_and_the_property_classes_derive_the_base():
    from engine.appc.properties import ShieldProperty, TGModelProperty
    from engine.core.ids import TGObject
    assert issubclass(TGObject, _h.NativeBase)
    assert issubclass(TGModelProperty, TGObject)
    prop = ShieldProperty("Shields")
    # A template is a native object with its record from construction (C
    # runtime phase 2 Task 7; tests/unit/test_properties_native.py).
    assert _h.handle_of(prop) is not None
    # The property surface did not change: TGObject's names fall through to
    # the data-bag catch-all, as when TGModelProperty was a plain class.
    assert prop.GetObjID() is None
    assert prop.GetObjType() is None
    assert not hasattr(prop, "IsTypeOf")


def test_handle_of_answers_none_for_anything_without_a_row():
    assert _h.handle_of(None) is None
    assert _h.handle_of(object()) is None
    assert _h.handle_of(_h.NativeBase()) is None


def test_class_assignment_between_app_classes_keeps_the_records():
    """A test's __class__ reassignment between two App classes sharing the
    base's layout still works (the engine's own, RockClass's, went with
    C runtime phase 2 Task 12: rock-ness is a flag)."""
    from engine.appc.ships import ShipClass

    class Swapped(ShipClass):
        pass
    ship = ShipClass()
    h = _h.handle_of(ship)
    xform = _h.native_xform_of(ship)
    ship.__class__ = Swapped
    assert _h.handle_of(ship) == h and _h.native_xform_of(ship) == xform


# ── Canonical shadow ────────────────────────────────────────────────────────

def test_canonical_shadow_returned_by_c():
    """Every C entry that returns an object returns THE shadow: the row
    object table, the AI walk's lookup, the rosters, the live list."""
    from engine.appc.ai import PlainAI
    from engine.appc.sets import SetClass_Create
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Base Canon")
    try:
        ship = App.ShipClass_Create("Canon")
        pSet.AddObjectToSet(ship, "Canon")
        h = _h.handle_of(ship)
        assert _h.combat_row_object(h) is ship
        assert nc.row_object(h) is ship
        assert (h, ship) in [(k, o) for k, o in nc.row_objects()]
        roster = _h.combat_roster("ships")
        assert [o for o, k in roster if k == h] == [ship]
        node = PlainAI(ship, "Canon AI")
        assert _h.aitree_object_of(_h.handle_of(node)) is node
        assert _h.combat_row_object(_h.handle_of(pSet)) is pSet
    finally:
        App.g_kSetManager._sets.pop("Base Canon", None)


# ── Lifetime: the shadow owns the records ───────────────────────────────────

def test_a_held_ship_dropped_by_the_engine_keeps_answering():
    """Review Focus #1, a ship: removed from its set, its id released and
    collections run, a ship the SDK still holds keeps answering IsDead() /
    GetName() from its live row (the shadow owns it). Once the last
    reference goes its row is freed at the drain, not before."""
    from engine.appc.sets import SetClass_Create
    from engine.core import ids
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "Base Stale")
    try:
        held = App.ShipClass_Create("Stale")
        pSet.AddObjectToSet(held, "Stale")
        h = _h.handle_of(held)
        was_dead = held.IsDead()
        held.SetDead()
        pSet.DeleteObjectFromSet("Stale")
        _forget_id(held)
        assert ids.get_object_by_id(held.GetObjID()) is None
        gc.collect()
        nc.drain()
        gc.collect()
        assert row_read.live(h)                       # the shadow still owns it
        assert _h.handle_of(held) == h
        assert held.IsDead() == 1 and was_dead == 0
        assert held.GetName() == "Stale"
        assert _h.combat_row_object(h) is held
        ref = weakref.ref(held)
        del held
        gc.collect()
        assert ref() is None
        assert _pending(h) or not row_read.live(h)
        nc.drain()
        assert not row_read.live(h)
    finally:
        App.g_kSetManager._sets.pop("Base Stale", None)


def test_a_held_node_of_a_retired_ai_tree_keeps_answering():
    """Review Focus #1, a retired AI tree: the ship's tree released
    (ai_teardown.tear_down, as on its death), a node the SDK still holds
    keeps answering GetName() / GetID() / GetObject(), and the
    walk's lookup still finds it. Freed at the drain once dropped."""
    from engine.appc import ai_teardown
    from engine.appc.ai import PlainAI, PriorityListAI
    ship = App.ShipClass_Create("Retired")
    root = PriorityListAI(ship, "Retired Root")
    leaf = PlainAI(ship, "Retired Leaf")
    root.AddAI(leaf, 1)
    ship.SetAI(root)
    nid = leaf.GetID()
    h = _h.handle_of(leaf)
    ai_teardown.tear_down(ship)
    assert ship_members.get(ship, "_ai", None) is None
    del root
    gc.collect()
    nc.drain()
    assert row_read.live(h) and _h.handle_of(leaf) == h
    assert leaf.GetName() == "Retired Leaf"
    assert leaf.GetID() == nid and leaf.GetObject() is ship
    assert _h.aitree_object_of(h) is leaf
    ref = weakref.ref(leaf)
    _forget_id(leaf)
    del leaf
    gc.collect()
    assert ref() is None
    nc.drain()
    assert not row_read.live(h)


def test_a_held_template_after_clear_local_templates_keeps_answering():
    """Review Focus #1, a property: after ClearLocalTemplates (each
    CreateShip's first step, loadspacehelper) a template the SDK still holds
    keeps answering GetName() and its data-bag reads, and its Property row
    stays live while held; freed at the drain once dropped."""
    from engine.appc.properties import ShieldProperty
    mgr = App.g_kModelPropertyManager
    prop = ShieldProperty("Base Held Shields")
    prop.SetMaxCondition(4000.0)
    mgr.RegisterLocalTemplate(prop)
    nc.register(prop, "Property")
    h = _h.handle_of(prop)
    assert h is not None and row_read.live(h)
    mgr.ClearLocalTemplates()
    assert mgr.FindByName("Base Held Shields",
                          mgr.LOCAL_TEMPLATES) is None
    gc.collect()
    nc.drain()
    assert row_read.live(h) and _h.handle_of(prop) == h
    assert prop.GetName() == "Base Held Shields"
    assert prop.GetMaxCondition() == 4000.0
    assert _h.combat_row_object(h) is prop
    ref = weakref.ref(prop)
    del prop
    gc.collect()
    assert ref() is None
    nc.drain()
    assert not row_read.live(h)


@pytest.mark.parametrize("kind", KINDS)
def test_free_deferred_to_drain(kind, no_auto_gc):
    """A shadow's death RECORDS its row's free (no Python runs) and CPython
    clears the table's weakref at once; the row itself lives until the
    drain."""
    obj = _make(kind)
    h = _h.handle_of(obj)
    _forget_id(obj)
    del obj
    assert _pending(h)
    assert row_read.live(h)                           # not freed under a kernel
    assert _h.combat_row_object(h) is None       # the shadow is gone
    nc.drain()
    assert not row_read.live(h)
    assert not _pending(h)


def test_an_object_slot_is_freed_with_its_row(no_auto_gc):
    from engine.appc.objects import ObjectClass
    from engine.appc.transform_store import get_store
    store = get_store()
    obj = ObjectClass()
    h, xform = _h.handle_of(obj), _h.native_xform_of(obj)
    assert xform == obj.__dict__["_xform"]
    live = store.live_count()
    _forget_id(obj)
    del obj
    assert (h, (store, xform)) in _h.combat_pending_frees()
    nc.drain()
    assert store.live_count() == live - 1


def test_free_is_not_applied_while_a_kernel_session_is_open(no_auto_gc):
    """A REAL session open (K0's: THE DRAIN is C since T20 slice 20-F2 and
    reads the kernels' state, never a Python `_session_open`)."""
    obj = _make("Subsystem")
    h = _h.handle_of(obj)
    _forget_id(obj)
    del obj
    _h.combat_k0_begin([], 0.0, 0.0)
    try:
        nc.drain()
        assert row_read.live(h) and _pending(h)
    finally:
        _h.combat_k0_abandon()
    nc.drain()
    assert not row_read.live(h)


class _ScriptInstance:
    """An SDK-style AI script instance: holds its node (`pCodeAI`)."""

    def __init__(self, node):
        self.pCodeAI = node

    def Update(self, dEndTime):
        return 0


def _dev_swap():
    """The developer mission swap (as test_ships_freed_on_mission_swap)."""
    from engine.core.game import _set_current_game
    from engine.host_loop import HostController, MissionSession

    class _StubLoader:
        def load(self, name):
            return MissionSession(mission_name=name)

    class _FakeRenderer:
        def destroy_instance(self, iid):
            pass

    hc = HostController()
    hc.renderer = _FakeRenderer()
    hc.loader = _StubLoader()
    hc.session = MissionSession(mission_name="prev")
    hc.swap_mission("Next.Mission")
    hc._drain_pending_swap()
    _set_current_game(None)


def test_cycle_through_python_slot_is_collected():
    """node -> its SDK script instance (a Python-object slot in the node's
    __dict__) -> pCodeAI -> node: the collector traverses the base's
    instance dict, so the cycle is collected after a mission swap and the
    rows are freed at the drain."""
    from engine.appc.ai import PreprocessingAI
    from engine.appc.sets import SetClass_Create
    App.g_kSetManager._sets.clear()
    region = SetClass_Create()
    App.g_kSetManager.AddSet(region, "Base Cycle")
    ship = App.ShipClass_Create("Cycle")
    region.AddObjectToSet(ship, "Cycle")
    node = PreprocessingAI(ship, "Cycle Pre")
    inst = _ScriptInstance(node)
    node.SetPreprocessingMethod(inst, "Update")
    assert node.GetPreprocessingInstance() is inst
    hs = [_h.handle_of(ship), _h.handle_of(node)]
    refs = [weakref.ref(o) for o in (ship, node, inst, region)]
    del ship, node, inst, region
    _dev_swap()
    gc.collect()
    nc.drain()
    gc.collect()
    nc.drain()
    assert [r() for r in refs if r() is not None] == []
    assert not any(row_read.live(h) for h in hs)


# ── Copy and pickle (r0 A.2 traps) ──────────────────────────────────────────

@pytest.mark.parametrize("kind", ("Object", "Subsystem", "Ammo", "Set",
                                  "Property"))
def test_copy_and_pickle_of_a_row_owner_are_explicit_errors(kind):
    """An object owns its records: a copy cannot carry them. copy.copy,
    copy.deepcopy and pickle of any App object but an AI node or condition
    -- a TGModelProperty template included (a TGObject since Task 5; before
    it a plain class, which copy.copy duplicated, row handle and all) --
    raise TypeError (the Stage 7e token made deepcopy and pickle raise;
    copy.copy, which shared the token and its row, now raises too) and
    leave the original's row alone."""
    obj = _make(kind)
    h = _h.handle_of(obj)
    for fn in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            fn(obj)
    assert _h.handle_of(obj) == h and row_read.live(h)


@pytest.mark.parametrize("kind", ("AiNode", "Condition"))
def test_a_pickle_round_trip_of_an_ai_row_makes_its_own_row(kind):
    """ai.py's __reduce_ex__ (as before): a fresh row for the copy, then
    the state; the original keeps its own."""
    obj = _make(kind)
    h = _h.handle_of(obj)
    for make in (lambda: pickle.loads(pickle.dumps(obj)),
                 lambda: copy.copy(obj)):
        dup = make()
        ch = _h.handle_of(dup)
        assert ch is not None and ch != h
        assert _h.combat_row_object(ch) is dup
        _forget_id(dup)
        del dup
        gc.collect()
        nc.drain()
        assert not row_read.live(ch)
    assert row_read.live(h) and _h.combat_row_object(h) is obj


def test_a_second_object_init_keeps_the_live_row_and_slot():
    """A second ObjectClass.__init__ on a live object (a mod class whose
    bases both chain to it) keeps the object's transform slot and row: none
    is freed while the object lives, and no slot leaks."""
    from engine.appc.objects import ObjectClass
    from engine.appc.transform_store import get_store
    store = get_store()
    obj = ObjectClass()
    h, xform = _h.handle_of(obj), _h.native_xform_of(obj)
    live = store.live_count()
    first_id = obj.GetObjID()
    ObjectClass.__init__(obj)
    assert _h.handle_of(obj) == h and _h.native_xform_of(obj) == xform
    assert not _pending(h)
    nc.drain()
    assert row_read.live(h)
    assert store.live_count() == live
    from engine.core import ids
    ids.unregister(first_id)        # the second init took a second id
    _forget_id(obj)
    del obj
    gc.collect()
    nc.drain()
    assert not row_read.live(h)
    assert store.live_count() == live - 1


@pytest.mark.parametrize("kind", ("AiNode", "Condition"))
def test_forget_rows_keeps_an_ai_record(kind):
    """An AI node's or condition's record is a native object (C runtime
    phase 2 Task 17), not a mirror row: forget_rows and the mirror clear
    keep it, its handle and its row object entry, as a property
    template's (Task 7)."""
    obj = _make(kind)
    h = _h.handle_of(obj)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    assert _h.handle_of(obj) == h and _h.combat_row_object(h) is obj


@pytest.mark.parametrize("kind", ("Object", "Subsystem"))
def test_forget_rows_leaves_every_object_row_less(kind):
    """forget_rows (test isolation) sets every live object's handle back to
    -1, so its later death frees no row of the rebuilt mirror; registered
    again it carries the new row."""
    obj = _make(kind)
    assert _h.handle_of(obj) is not None
    nc.forget_rows()
    _h.combat_clear()
    nc.configure({})
    assert _h.handle_of(obj) is None
    nc.register(obj, kind)
    h = _h.handle_of(obj)
    assert h is not None and _h.combat_row_object(h) is obj


def test_a_bind_refuses_an_object_without_the_base():
    h = _h.combat_register(nc._kind("Subsystem"))
    with pytest.raises(TypeError):
        _h.combat_row_bind(h, object())
    obj = _make("Subsystem")
    with pytest.raises(ValueError):              # it carries another row
        _h.combat_row_bind(h, obj)
    _h.combat_unregister(h)


# ── No dict-held handle or token left ───────────────────────────────────────

def _python_files():
    out = [os.path.join(_ROOT, "App.py")]
    for base, dirs, files in os.walk(os.path.join(_ROOT, "engine")):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        out += [os.path.join(base, f) for f in files if f.endswith(".py")]
    return out


def test_no_nslot_or_nrow_left():
    """No engine module (nor App.py) names the old dict-held handle or row
    token: no string constant, attribute, keyword or name ``_nslot`` /
    ``_nrow`` (nor ``ROW_TOKEN``). The handle is the native base's."""
    banned = {"_nslot", "_nrow", "ROW_TOKEN"}
    hits = []
    for path in _python_files():
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                names.append(n.value)
            elif isinstance(n, ast.Attribute):
                names.append(n.attr)
            elif isinstance(n, ast.Name):
                names.append(n.id)
            elif isinstance(n, ast.keyword) and n.arg:
                names.append(n.arg)
            elif isinstance(n, ast.arg):
                names.append(n.arg)
            for v in names:
                if v in banned:
                    hits.append("%s:%d %s" % (os.path.relpath(path, _ROOT),
                                              n.lineno, v))
    assert hits == []
    assert not hasattr(_h, "RowToken")
    assert not hasattr(_h, "combat_row_token")
