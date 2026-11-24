"""Checkpoint A sweep A8c-4 (Ruling OVR-1 option A, Ruling CPA-17: native
code calls C, never the App attribute): the native callers that called a
C-implemented App method by attribute (plan prepass-slices-plan.md §1.2
(ii), M1-M21, and the guard's findings) now call the C function -- through
``method_table::call_native`` or the family's C entry. A patch or a
subclass override of the method changes Python callers only.

Each pin has the option-A shape: a class-level override (a test subclass,
or a raw patch of the App class) is NOT entered, and the C body DID run --
the TEST-ONLY App-call observer (``method_table_set_call_observer``) saw
the call_native call, or the effect is the C function's answer.
"""
import sys
import types

import pytest

import App
import _dauntless_host as _h
from engine.appc import effect_queue as eq
from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.math import TGPoint3
from engine.appc.objects import ObjectClass, ObjectGroup
from engine.appc.projectiles import Torpedo
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass, ShipClass_Create
from engine.appc.subsystems import HullSubsystem, RepairSubsystem
from tests.helpers import event_posts
from tests.helpers import obj_members
from tests.helpers import sub_members as _sm


class _Boom:
    """A raw patch: records and raises (a native caller must not enter it)."""

    def __init__(self, name):
        self.name = name
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        raise AssertionError("native code called the patched %s" % self.name)


def _observe():
    """Every call_native call from now on, as (type name, method name)."""
    seen = []

    def observe(obj, name, args, body):
        seen.append((type(obj).__name__, name))
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)   # the conftest reset clears it
    return seen


def _set(name):
    pset = App.SetClass_Create()
    pset.SetName(name)
    App.g_kSetManager._sets[name] = pset
    return pset


@pytest.fixture(autouse=True)
def _sets():
    yield
    _h.method_table_set_call_observer(None)
    for k in [k for k in App.g_kSetManager._sets if k.startswith("A8c4")]:
        App.g_kSetManager._sets.pop(k, None)


# ── M1 / M2 / M3: the torpedo registry (torpedoes_native.cc) ────────────────

@pytest.fixture
def torps():
    nc.reset()
    nc.configure({})
    nc.torpedo_table_rebuild(projectiles._active)
    yield
    for t in list(projectiles._active):
        projectiles.expire(t)
    nc.reset()


class _NoSet(ShipClass):
    """A source whose Python GetContainingSet answers no set."""
    entered = []

    def GetContainingSet(self):
        _NoSet.entered.append(self)
        return None


def test_register_joins_the_source_set_through_its_c_getter(torps):
    pset = _set("A8c4 M1")
    src = _NoSet()
    pset.AddObjectToSet(src, "Src")
    del _NoSet.entered[:]
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    projectiles.register(t)
    assert _NoSet.entered == []
    # The C getter's answer: the torpedo is in its source's set.
    assert pset.GetObject("Torpedo %d" % t._id) is t
    assert src.GetContainingSet() is None        # a Python caller: the override
    assert _NoSet.entered == [src]


class _Misnamed(Torpedo):
    """A torpedo whose Python GetName answers a name no set holds."""
    entered = []

    def GetName(self):
        _Misnamed.entered.append(self)
        return "Not a torpedo"


def test_expire_leaves_the_set_by_its_c_name(torps):
    pset = _set("A8c4 M2")
    src = ShipClass()
    pset.AddObjectToSet(src, "Src")
    t = _Misnamed()
    _sm.put(t, _source_ship=src)
    projectiles.register(t)
    name = "Torpedo %d" % t._id
    assert pset.GetObject(name) is t
    del _Misnamed.entered[:]
    projectiles.expire(t)
    assert _Misnamed.entered == []
    assert pset.GetObject(name) is None           # removed by its C name


class _Elsewhere(ShipClass):
    """An observer whose Python pose is far away and flying off."""
    entered = []

    def GetWorldLocation(self):
        _Elsewhere.entered.append("GetWorldLocation")
        return TGPoint3(1.0e7, 1.0e7, 1.0e7)

    def GetVelocityTG(self):
        _Elsewhere.entered.append("GetVelocityTG")
        return TGPoint3(1.0e5, 1.0e5, 1.0e5)


def test_incoming_ids_read_the_observers_c_pose(torps):
    pset = _set("A8c4 M3")
    src = ShipClass()
    src.SetTranslateXYZ(500.0, 0.0, 0.0)
    pset.AddObjectToSet(src, "Src")
    obs = _Elsewhere()
    pset.AddObjectToSet(obs, "Obs")
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    t.SetTranslateXYZ(0.0, 100.0, 0.0)
    obj_members.put(t, _velocity=TGPoint3(0.0, -10.0, 0.0))     # at the observer
    projectiles.register(t)
    seen = _observe()
    del _Elsewhere.entered[:]
    got = projectiles.incoming_ids(obs, 1.0e6, 0, False)
    assert _Elsewhere.entered == []
    assert ("_Elsewhere", "GetWorldLocation") in seen
    assert ("_Elsewhere", "GetVelocityTG") in seen
    assert got == [t.GetObjID()]                  # incoming at its C pose


# ── M4 / M5: the launch (weapons_native.cc SPAWN) ───────────────────────────

class _FakeSnd:
    def __init__(self, name):
        self.name = name
        self.attached = []
        self.plays = 0

    def AttachToNode(self, node):
        self.attached.append(node)

    def Play(self, *a, **k):
        self.plays += 1

    def SetLooping(self, v):
        pass

    def SetPriority(self, v):
        pass


class _FakeMgr:
    def __init__(self):
        self.sounds = {}

    def GetSound(self, name):
        return self.sounds.setdefault(name, _FakeSnd(name))


def test_the_launch_places_and_attaches_through_the_c_functions(monkeypatch):
    from tests.helpers import k0_fight
    from tests.helpers.p2_weapon_scenes import DUEL
    mgr = _FakeMgr()
    monkeypatch.setattr("engine.audio.tg_sound.TGSoundManager.instance",
                        classmethod(lambda cls: mgr))
    set_xyz = _Boom("Torpedo.SetTranslateXYZ")
    get_node = _Boom("Torpedo.GetNode")
    nc.reset()
    w = k0_fight.World(monkeypatch, True, "checkpoint_a_c_lookups_a8c4", DUEL)
    try:
        fired = []

        def add_event(evt, _orig):
            if (evt.GetEventType() == App.ET_TORPEDO_FIRED
                    and isinstance(evt.GetSource(), Torpedo)):
                fired.append(evt.GetSource())
            return _orig(evt)
        event_posts.observe(monkeypatch, add_event)
        monkeypatch.setattr(Torpedo, "SetTranslateXYZ", set_xyz)
        monkeypatch.setattr(Torpedo, "GetNode", get_node)
        seen = _observe()
        w.ships["Galaxy"].GetTorpedoSystem().StartFiring(w.ships["Vorcha"])
        for _t in range(60):
            if fired:
                break
            w.tick()
        assert fired, "no tube launch"
        assert set_xyz.calls == [] and get_node.calls == []
        # M5: the C store write placed it (it is in flight, off the origin).
        torp = fired[0]
        assert torp in projectiles._active
        p = _h.transform_get_position(*torp._xform)
        assert p != (0.0, 0.0, 0.0)
        # M4: the launch sound attached to the torpedo's C node.
        assert ("Torpedo", "GetNode") in seen
        attached = [n for s in mgr.sounds.values() for n in s.attached]
        assert attached and all(n._owner() is torp for n in attached[:1])
    finally:
        w.close()
        nc.reset()
        App.g_kModelPropertyManager.ClearLocalTemplates()


# ── weapons::ncall: every calling convention through call_native (m5) ───────

def test_weapon_ncall_calls_through_call_native(monkeypatch):
    from engine.appc.subsystems import TorpedoSystem
    from engine.appc.weapon_subsystems import TorpedoSystem as _TS
    boom = _Boom("TorpedoSystem.GetAmmoType")
    ts = TorpedoSystem("A8c4 Torps")
    seen = _observe()
    monkeypatch.setattr(_TS, "GetAmmoType", boom)
    assert ts.GetNumAvailableTorpsToType(0) == 0   # C: no type in slot 0
    assert boom.calls == []
    assert (type(ts).__name__, "GetAmmoType") in seen


# ── firing_ship_node: the phaser fire sound's node (weapons_native.cc) ──────

def test_the_fire_sound_attaches_to_the_ships_c_node(monkeypatch):
    from engine.appc.properties import PhaserProperty
    from engine.appc.weapon_subsystems import PhaserBank, PhaserSystem

    class _Snd(_FakeSnd):
        def Play(self, attach_node=0, position=None):
            self.attached.append(attach_node)

            class _H:
                def Stop(self_inner):
                    pass
            return _H()
    mgr = _FakeMgr()
    mgr.GetSound = lambda name: mgr.sounds.setdefault(name, _Snd(name))
    monkeypatch.setattr("engine.audio.tg_sound.TGSoundManager.instance",
                        classmethod(lambda cls: mgr))
    system = PhaserSystem("Phasers")
    ship = App.ShipClass_Create("A8c4 firing ship")
    ship.SetPhaserSystem(system)
    bank = PhaserBank("Bank")
    system.AddChildSubsystem(bank)
    prop = PhaserProperty("Bank")
    prop.SetFireSound("Galaxy Phaser")
    bank.SetProperty(prop)
    boom = _Boom("ShipClass.GetNode")
    monkeypatch.setattr(ShipClass, "GetNode", boom)
    seen = _observe()
    _h.effect_deliver_now(eq.FIRE_SOUND, bank)
    assert boom.calls == []
    assert ("ShipClass", "GetNode") in seen
    node = mgr.sounds["Galaxy Phaser Start"].attached[0]
    assert node is not None and node._owner() is ship


# ── M6: the legacy subsystem walk (subsystems_native.cc) ────────────────────

class _Legacy:
    """No GetSubsystems: iter_subsystems' legacy GetNumChildSubsystems /
    GetChildSubsystem walk (only an object that is no TGObject reaches it, so
    the attribute answers; the call is call_native's all the same)."""

    def __init__(self, kids):
        self.kids = kids

    def GetHull(self):
        return None

    def GetNumChildSubsystems(self):
        return len(self.kids)

    def GetChildSubsystem(self, i):
        return self.kids[i]


def test_the_legacy_walk_asks_for_children_through_call_native():
    a, b = HullSubsystem("A"), HullSubsystem("B")
    seen = _observe()
    assert _h.combat_iter_subsystems(_Legacy([a, b])) == [a, b]
    assert seen.count(("_Legacy", "GetChildSubsystem")) == 2


# ── M9 / M10 / GetObject: the sets' C GetObject (objects_native.cc) ─────────

class _Blind(SetClass):
    """A set whose Python GetObject finds nothing."""
    entered = []

    def GetObject(self, name):
        _Blind.entered.append(name)
        return None


def _blind(name):
    s = _Blind()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    return s


class _Lost(ObjectClass):
    """A waypoint-like object whose Python pose is elsewhere."""


def test_place_object_by_name_reads_the_waypoint_through_c(monkeypatch):
    from engine.appc.placement import Waypoint
    pset = _blind("A8c4 M9")
    wp = Waypoint()
    wp.SetName("A8c4 WP")
    wp.SetTranslateXYZ(1.0, 2.0, 3.0)
    pset.AddObjectToSet(wp, "A8c4 WP")
    ship = ShipClass()
    pset.AddObjectToSet(ship, "Ship")
    loc, rot = _Boom("Waypoint.GetWorldLocation"), _Boom("Waypoint.GetWorldRotation")
    monkeypatch.setattr(Waypoint, "GetWorldLocation", loc)
    monkeypatch.setattr(Waypoint, "GetWorldRotation", rot)
    del _Blind.entered[:]
    ship.PlaceObjectByName("A8c4 WP")
    assert _Blind.entered == [] and loc.calls == [] and rot.calls == []
    assert tuple(_h.transform_get_position(*ship._xform)) == (1.0, 2.0, 3.0)


def test_the_group_reads_a_set_through_its_c_get_object():
    pset = _blind("A8c4 M10")
    obj = ShipClass()
    pset.AddObjectToSet(obj, "Watched")
    group = ObjectGroup()
    group.AddName("Watched")
    del _Blind.entered[:]
    assert group.GetActiveObjectTupleInSet(pset) == (obj,)
    assert _Blind.entered == []
    assert pset.GetObject("Watched") is None       # a Python caller: the override
    assert _Blind.entered == ["Watched"]


@pytest.mark.parametrize("fn", ["ObjectClass_GetObject", "PhysicsObjectClass_GetObject"])
def test_app_get_object_reads_the_set_through_c(fn):
    pset = _blind("A8c4 GetObject")
    obj = ShipClass()
    pset.AddObjectToSet(obj, "Found")
    del _Blind.entered[:]
    assert getattr(App, fn)(pset, "Found") is obj
    assert _Blind.entered == []


def test_the_null_set_still_searches_every_set():
    """The null set (BC's NULL pSet) keeps its engine search: the one set
    asked by attribute."""
    pset = _set("A8c4 Null")
    obj = ShipClass()
    pset.AddObjectToSet(obj, "Anywhere")
    assert App.ObjectClass_GetObject(None, "Anywhere") is obj
    assert App.ObjectClass_GetObject(App.SetClass_GetNull(), "Anywhere") is obj
    grp = ObjectGroup()
    grp.AddName("Anywhere")
    assert grp.GetActiveObjectTupleInSet(App.SetClass_GetNull()) == (obj,)


# ── M11 / broadcast_deleted: the objects' C GetName ─────────────────────────

class _Alias(ShipClass):
    """An object whose Python GetName answers a name no group holds."""
    entered = []

    def GetName(self):
        _Alias.entered.append(self)
        return "Nobody"


def test_group_membership_reads_the_objects_c_name(monkeypatch):
    group = ObjectGroup()
    group.AddName("A8c4 Member")
    group.SetEventFlag(ObjectGroup.ENTERED_SET)
    obj = _Alias()
    obj.SetName("A8c4 Member")
    posted = []

    def add_event(evt, _orig):
        if evt.GetEventType() == App.ET_OBJECT_GROUP_OBJECT_ENTERED_SET:
            posted.append(evt.GetObjPtr())
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    del _Alias.entered[:]
    ObjectGroup.broadcast_membership(obj, entered=True)
    assert _Alias.entered == []
    assert posted == [obj]                       # held by its C name


def test_a_failed_delete_broadcast_is_logged_under_the_c_name(monkeypatch):
    obj = _Alias()
    obj.SetName("A8c4 Deleted")
    logged = []

    def add_event(evt, _orig):
        if evt.GetEventType() == App.ET_DELETE_OBJECT_PUBLIC:
            raise RuntimeError("a8c4 handler")
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    monkeypatch.setattr(App.g_kEventManager, "_log_broadcast_failure",
                        lambda text, evt: logged.append(text))
    del _Alias.entered[:]
    _h.object_broadcast_deleted(obj)
    assert _Alias.entered == []
    assert logged == ["ET_DELETE_OBJECT_PUBLIC -> A8c4 Deleted"]


# ── M19: REPAIR_ADD (subsystem_deliveries.cc ncall1) ────────────────────────

def test_repair_add_enqueues_through_call_native(monkeypatch):
    ship = ShipClass_Create("A8c4 Repair")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    ship.SetHull(hull)
    ship.SetRepairSubsystem(RepairSubsystem("Engineering"))
    bay = ship.GetRepairSubsystem()
    _sm.put(hull, _condition=500.0)               # damaged, not queued
    assert _sm.get(bay, "_queue") == ()
    boom = _Boom("RepairSubsystem.AddToRepairList")
    monkeypatch.setattr(RepairSubsystem, "AddToRepairList", boom)
    seen = _observe()
    _h.effect_deliver_now(eq.REPAIR_ADD, hull)
    assert boom.calls == []
    assert ("RepairSubsystem", "AddToRepairList") in seen
    assert _sm.get(bay, "_queue") == (hull,)


# ── M20: the target rating's ObjectGroupWithInfo_Cast (host_bindings.cc) ────

def test_the_rating_casts_the_target_group_in_c():
    import AI.Preprocessors as pp
    from engine.appc.ai import PreprocessingAI_Create
    pset = _set("A8c4 Rate")
    ours = ShipClass_Create("Ours")
    ours.SetName("Ours")
    pset.AddObjectToSet(ours, "Ours")
    them = ShipClass_Create("Them")
    them.SetName("Them")
    them.SetTranslateXYZ(0.0, 40.0, 0.0)
    pset.AddObjectToSet(them, "Them")
    for s in (ours, them):
        hull = HullSubsystem("Hull")
        hull.SetMaxCondition(1000.0)
        s.SetHull(hull)
    info = App.ObjectGroupWithInfo()
    info["Them"] = {"Priority": 2.0}
    node = PreprocessingAI_Create(ours, "Select")
    node.SetPreprocessingMethod(pp.SelectTarget(info), "Update")
    inst = node.GetPreprocessingInstance()
    inst.dDamageReceived = {}
    real = _h.combat_ai_target_rating(inst, them, App)
    boom = _Boom("App.ObjectGroupWithInfo_Cast")
    fake = types.SimpleNamespace(**vars(App))
    fake.ObjectGroupWithInfo_Cast = boom
    got = _h.combat_ai_target_rating(inst, them, fake)
    assert boom.calls == []
    assert got.hex() == real.hex()
    # The priority was read (the cast's answer is the group itself).
    info["Them"] = {"Priority": 0.0}
    assert _h.combat_ai_target_rating(inst, them, fake) != real


# ── M21: a non-plain `_xform` writes the C store (no get_store) ─────────────

class _T(tuple):
    pass


class _I(int):
    pass


@pytest.mark.parametrize("make", [lambda i, g: _T((i, g)), lambda i, g: (_I(i), g),
                                  lambda i, g: [i, g]])
def test_a_non_plain_handle_writes_the_c_store(monkeypatch, make):
    from engine.appc import transform_store
    boom = _Boom("transform_store.get_store")
    o = ObjectClass()
    i, g = o._xform
    o._xform = make(i, g)
    monkeypatch.setattr(transform_store, "get_store", boom)
    o.SetTranslateXYZ(1.0, 2.0, 3.0)
    from engine.appc.math import TGMatrix3
    m = TGMatrix3()
    m.MakeZRotation(0.5)
    o.SetMatrixRotation(m)
    assert boom.calls == []
    assert tuple(_h.transform_get_position(i, g)) == (1.0, 2.0, 3.0)
    assert tuple(_h.transform_get_rotation(i, g)) == tuple(
        float(v) for v in m.as_tuple())


def _facade_error(fn):
    try:
        fn()
    except Exception as exc:                   # noqa: BLE001 -- compared
        cause = exc.__cause__
        return (type(exc).__name__, str(exc),
                None if cause is None else (type(cause).__name__, str(cause)))
    return None


@pytest.mark.parametrize("xform", [
    lambda i, g: _T((i, g + 1)),          # stale
    lambda i, g: _T((i, -1)),             # refused by the binding's conversion
    lambda i, g: _T((i, 1.5)),
    lambda i, g: _T((i, "a")),
    lambda i, g: _T((i, 2 ** 33)),
    lambda i, g: _T((i,)),                # arity
    lambda i, g: _T(()),
    lambda i, g: _T((i, g, 7)),
    lambda i, g: 5,                       # not iterable
])
def test_a_non_plain_handles_errors_are_the_facades(xform):
    """The facade's unpack and errors, reproduced: each the error
    NativeTransformStore.set_position / set_rotation raises for the same
    handle, its message and its cause."""
    from engine.appc.math import TGMatrix3
    from engine.appc.transform_store import NativeTransformStore
    store = NativeTransformStore(_h)
    o = ObjectClass()
    i, g = o._xform
    xf = xform(i, g)
    o._xform = xf
    m = TGMatrix3()
    t9 = tuple(float(v) for v in m.as_tuple())
    want_pos = _facade_error(lambda: store.set_position(*xf, 1.0, 2.0, 3.0))
    want_rot = _facade_error(lambda: store.set_rotation(*xf, t9))
    assert want_pos is not None and want_rot is not None
    assert _facade_error(lambda: o.SetTranslateXYZ(1.0, 2.0, 3.0)) == want_pos
    assert _facade_error(lambda: o.SetMatrixRotation(m)) == want_rot


# ── ConditionalAI.AddCondition: a ConditionScript's C RegisterExternalFunctions

def test_add_condition_wires_the_scripts_functions_through_c(monkeypatch):
    from engine.appc.ai import ConditionalAI_Create, ConditionScript, ConditionScript_Create
    mod = types.ModuleType("tests_a8c4_condition")
    hooked = []

    class Cond:
        def __init__(self, pCodeCondition, *args):
            self.pCodeCondition = pCodeCondition

        def RegisterExternalFunctions(self, pAI):
            hooked.append(pAI)
    mod.Cond = Cond
    monkeypatch.setitem(sys.modules, "tests_a8c4_condition", mod)
    cond = ConditionScript_Create("tests_a8c4_condition", "Cond")
    node = ConditionalAI_Create(None, "A8c4")
    boom = _Boom("ConditionScript.RegisterExternalFunctions")
    monkeypatch.setattr(ConditionScript, "RegisterExternalFunctions", boom)
    seen = _observe()
    node.AddCondition(cond)
    assert boom.calls == []
    assert ("ConditionScript", "RegisterExternalFunctions") in seen
    if cond.GetConditionScript() is not None:
        assert hooked == [node]                  # the C body ran the hook
