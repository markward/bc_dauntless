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
from engine.appc import sets as sets_mod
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
    _h.torpedo_table_rebuild(projectiles._active)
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


class _ClaimsNull(_Blind):
    """A real set whose `__class__` CLAIMS to be the null set."""
    __class__ = property(lambda self: sets_mod._NullSet)


def test_a_set_claiming_to_be_the_null_set_is_read_through_c():
    """The null-set gate is the set's REAL type (PyObject_TypeCheck, F3;
    checkpoint A sweep A9a item 9): a `__class__` claim does not send a
    real set's GetObject through the attribute."""
    pset = _ClaimsNull()
    pset.SetName("A9a Claims")
    App.g_kSetManager._sets["A9a Claims"] = pset
    assert isinstance(pset, sets_mod._NullSet)       # the claim
    obj = ShipClass()
    pset.AddObjectToSet(obj, "Found")
    del _Blind.entered[:]
    assert App.ObjectClass_GetObject(pset, "Found") is obj
    assert _Blind.entered == []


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


# ── M20: the target rating's ObjectGroupWithInfo_Cast (ai_memo_bindings.cc) ─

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


# ── M7: an attached sound's owner set (audio_attach.cc) ─────────────────────

class _OtherFrame(ShipClass):
    """An owner whose Python GetContainingSet answers another frame's set."""
    entered = []
    other = None

    def GetContainingSet(self):
        _OtherFrame.entered.append(self)
        return _OtherFrame.other


def test_an_attached_sound_reads_its_owners_c_set(tmp_path):
    from engine.audio import attached_sources
    from engine.audio.tg_sound import (
        TGSound, TGSoundManager, init_audio_for_tests, shutdown_audio_for_tests)
    from tests.audio.test_attached_sources import _wav
    App.g_kSetManager._sets.clear()
    App.g_kSetManager.ClearRenderedSet()
    attached_sources.reset_for_tests()
    init_audio_for_tests()
    try:
        wav = tmp_path / "x.wav"
        wav.write_bytes(_wav())
        TGSoundManager.instance().LoadSound(str(wav), "A8c4", TGSound.LS_3D)
        a = App.SetClass_Create()
        App.g_kSetManager.AddSet(a, "A8c4 Audio A")
        b = App.SetClass_Create()
        App.g_kSetManager.AddSet(b, "A8c4 Audio B")
        App.g_kSetManager.MakeRenderedSet("A8c4 Audio A")
        ship = _OtherFrame()
        ship.SetName("A8c4 Owner")
        a.AddObjectToSet(ship, "A8c4 Owner")
        ship.SetTranslateXYZ(1.0, 2.0, 3.0)
        _OtherFrame.other = b
        handle = TGSoundManager.instance().GetSound("A8c4").Play(
            attach_node=ship.GetNode())
        _h.audio_attach_clear_counts() if hasattr(_h, "audio_attach_clear_counts") else None
        before = _h.audio_attach_counts()["python_containing"]
        del _OtherFrame.entered[:]
        _h.audio.clear_command_log()
        attached_sources.pump(dt=0.016)
        assert _OtherFrame.entered == []
        moved = [tuple(c["f"][:3]) for c in _h.audio.debug_command_log()
                 if c["op"] == "set_position"]
        assert moved == [(1.0, 2.0, 3.0)]          # in the viewed frame: its C set
        assert _h.audio_attached() == [handle._pid]
        assert _h.audio_attach_counts()["python_containing"] == before
    finally:
        _OtherFrame.other = None
        shutdown_audio_for_tests()
        attached_sources.reset_for_tests()
        App.g_kSetManager._sets.clear()
        App.g_kSetManager.ClearRenderedSet()


# ── M8: the scene reconcile's player set (render_reconcile.cc) ──────────────

class _NoFrame(ShipClass):
    """A player whose Python GetContainingSet answers no set."""

    def GetContainingSet(self):
        return None


def test_the_reconcile_reads_the_players_c_set(monkeypatch):
    from tests.unit.test_render_reconcile import (
        _Renderer, _add_ship, _hidden, _make_set, _set_player)
    from engine import host_loop
    from engine.core.game import _set_current_game
    monkeypatch.setattr(host_loop, "_ship_nif_path", lambda ship, **k: "fake.nif")
    App.g_kSetManager.DeleteAllSets()
    App.g_kSetManager.ClearRenderedSet()
    host_loop._note_camera_eye(None)
    _set_current_game(None)
    r = _Renderer()
    sess = host_loop.MissionSession(mission_name="t")
    try:
        main = _make_set("A8c4 Main")
        cut = _make_set("A8c4 Cut")
        p = _add_ship(main, "Player")
        _add_ship(cut, "Extra", (5.0, 0.0, 0.0))
        _set_player(p)
        p.__class__ = _NoFrame
        App.g_kSetManager.MakeRenderedSet("A8c4 Cut")
        _h.render_reconcile_reset_counts()
        host_loop._reconcile_runtime_instances(sess, r)
        # The player's C set is "Main" (another frame): realized, hidden.
        assert p in sess.ship_instances and _hidden(sess, p)
        assert _h.render_reconcile_counts()["python_containing"] == 0
    finally:
        sess.teardown(r)
        _set_current_game(None)
        host_loop._note_camera_eye(None)
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


# ── M12 / M13: the AI walk's HasFocus and GetScriptInstance (aitree.cc) ─────

class _Focus:
    def __init__(self, log):
        self.log = log

    def Update(self):
        return App.ArtificialIntelligence.US_ACTIVE

    def GetNextUpdateTime(self):
        return 100.0

    def GotFocus(self):
        self.log.append("GotFocus")

    def LostFocus(self):
        self.log.append("LostFocus")


def test_the_rowless_detach_asks_has_focus_through_c(monkeypatch):
    from engine.appc import ai_driver
    from engine.appc.ai import PlainAI
    from tests.helpers import ai_fields
    log = []
    leaf = PlainAI(None, "A8c4 leaf")
    ai_fields.set(leaf, "_script_instance", _Focus(log))
    ai_driver.tick_ai(leaf, 0.0)
    assert leaf.HasFocus() and log == ["GotFocus"]
    boom = _Boom("PlainAI.HasFocus")
    monkeypatch.setattr(PlainAI, "HasFocus", boom)
    seen = _observe()

    class RowlessRoot:
        def GetAllAIsInTree(self):
            return [leaf]
    _h.aitree_deactivate_tree(RowlessRoot())
    assert boom.calls == []
    assert ("PlainAI", "HasFocus") in seen
    assert log == ["GotFocus", "LostFocus"]       # the C HasFocus answered 1


def test_the_walk_builds_a_missing_script_instance_through_c(monkeypatch):
    from engine.appc import ai_driver
    from engine.appc.ai import PlainAI
    from tests.helpers import ai_fields
    leaf = PlainAI(None, "A8c4 bag")
    assert ai_fields.attr(leaf, "_script_instance") is None
    boom = _Boom("PlainAI.GetScriptInstance")
    monkeypatch.setattr(PlainAI, "GetScriptInstance", boom)
    seen = _observe()
    ai_driver.tick_ai(leaf, 0.0)
    assert boom.calls == []
    assert ("PlainAI", "GetScriptInstance") in seen
    assert ai_fields.attr(leaf, "_script_instance") is not None   # the C body built it


# ── M14: the internal blast's subsystem name (damage_queues.cc) ─────────────

def test_the_internal_blast_logs_the_subsystems_c_name(monkeypatch):
    from engine.appc import internal_blast as ib
    from engine.appc.subsystems import SensorSubsystem
    from tests.helpers.damage_queue_rig import rig as _rig
    ib.reset()
    try:
        with _rig(monkeypatch) as rig:
            ship = rig.ship()
            rig.realise(ship)
            sensors = ship.GetSensorSubsystem()
            name = sensors.GetName()
            sensors.SetRadius(0.01)                   # buried: contained
            boom = _Boom("SensorSubsystem.GetName")
            monkeypatch.setattr(SensorSubsystem, "GetName", boom)
            printed = []                              # the rig silences print
            monkeypatch.setattr("builtins.print", lambda *a, **k: printed.append(a))
            seen = _observe()
            ib.queue(sensors)
            ib.advance(0.0, ship_instances=rig.instances)
            assert boom.calls == []
            assert ("SensorSubsystem", "GetName") in seen
            assert any(str(a[0]).startswith("[internal-blast] %s contained" % name)
                       for a in printed), printed
    finally:
        ib.reset()


# ── M15: the severance's mounted subsystems (breakup_native.cc) ─────────────

def test_mounted_subsystems_skip_the_probe_for_a_c_get_position(monkeypatch):
    from engine.appc.subsystems import SensorSubsystem
    ship = ShipClass_Create("A8c4 Mounts")
    sensor = SensorSubsystem("A8c4 Sensor")
    _sm.put(sensor, _position=TGPoint3(1.0, 2.0, 3.0))
    ship.SetSensorSubsystem(sensor)

    def probe(self):
        raise RuntimeError("a8c4: the attribute was read")
    # A class-level descriptor that raises when READ: the deleted hasattr
    # probe read it; the C entry is found without it.
    monkeypatch.setattr(SensorSubsystem, "GetPosition", property(probe))
    seen = _observe()
    got = dict(_h.severance_mounted_subsystems(ship, keep_raising=True))
    assert got[sensor] == (1.0, 2.0, 3.0)
    assert ("SensorSubsystem", "GetPosition") in seen


# ── M16: a hull chunk's parent mask (debris_chunks.cc) ──────────────────────

def test_a_chunks_parent_mask_reads_the_parents_c_location():
    from engine.appc import collision_state, collisions
    from engine.appc import debris_chunk as dc
    from tests.unit.test_debris_chunk import _real_parent, _tick
    parent = _real_parent()
    c = dc.spawn(5, parent, 200, (1.0, 0.0, 0.0), 0.5,
                 parent_mass=120.0, parent_occupied_cells=1000)
    c.SetTranslateXYZ(0.5, 0.0, 0.0)              # inside the parent

    class _Far(type(parent)):
        entered = []

        def GetWorldLocation(self):
            _Far.entered.append(self)
            return TGPoint3(1.0e6, 0.0, 0.0)
    parent.__class__ = _Far
    seen = _observe()
    _tick(0.0)
    assert _Far.entered == []
    assert (type(parent).__name__, "GetWorldLocation") in seen
    # The C location: still inside, so still masked.
    assert parent.GetObjID() in collision_state.disabled_ids(c)
    assert collisions is not None
    dc.clear(True)


# ── M17 / M18: the rock ghost pairs' row-less ObjectClass peer (rock_ghosts.cc)

@pytest.fixture
def rocks_set():
    s = App.SetClass_Create()
    App.g_kSetManager.AddSet(s, "A8c4 Rocks")
    yield s
    _h.ghosts_clear()
    App.g_kSetManager.DeleteSet("A8c4 Rocks")


def _rock(pset, name, x):
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(1.0, name=name, hull=1.0e6, mass=100.0)
    r.SetTranslateXYZ(x, 0.0, 0.0)
    pset.AddObjectToSet(r, name)
    return r


def _parked(rock, **methods):
    """`rock` made row-less (its parked record), its class a subclass that
    answers `methods` in Python (each entry recorded)."""
    from tests.helpers.rowless import forget_row
    entered = []

    def wrap(name, fn):
        def m(self, *a):
            entered.append(name)
            return fn(self, *a)
        return m
    sub = type("_A8c4Rock", (type(rock),),
               {k: wrap(k, v) for k, v in methods.items()})
    forget_row(rock)
    assert _h.handle_of(rock) is None
    rock.__class__ = sub
    return entered


def test_a_parked_ghost_peer_is_gone_only_by_its_c_set(rocks_set):
    from engine.rocks import death
    a = _rock(rocks_set, "A", 0.0)
    b = _rock(rocks_set, "B", 0.5)                # overlapping: never clear
    death._ghost([a, b])
    entered = _parked(a, GetContainingSet=lambda self: None, IsDead=lambda self: 1)
    rowless = _h.ghosts_counts()["rowless"]
    death.advance(1.0 / 60.0)
    assert entered == []
    assert len(_h.ghosts_entries()) == 1          # its C set: not gone
    assert _h.ghosts_counts()["rowless"] == rowless   # a parked peer is no attribute read


def test_a_parked_ghost_peer_is_measured_by_its_c_pose(rocks_set):
    from engine.rocks import death
    a = _rock(rocks_set, "A", 0.0)
    b = _rock(rocks_set, "B", 0.5)
    death._ghost([a, b])
    entered = _parked(a, GetWorldLocation=lambda self: TGPoint3(1.0e6, 0.0, 0.0),
                      GetRadius=lambda self: 0.0)
    death.advance(1.0 / 60.0)
    assert entered == []
    assert len(_h.ghosts_entries()) == 1          # overlapping at its C pose


def test_the_unmask_calls_the_c_enable_collisions_with(rocks_set):
    from engine.appc import collision_state
    from engine.rocks import death
    a = _rock(rocks_set, "A", 0.0)
    b = _rock(rocks_set, "B", 0.5)
    death._ghost([a, b])
    assert a.GetObjID() in collision_state.disabled_ids(b)
    entered = []

    class _Deaf(type(a)):
        def EnableCollisionsWith(self, other, on):
            entered.append(on)
    a.__class__ = _Deaf
    b.__class__ = _Deaf
    b.SetTranslateXYZ(100.0, 0.0, 0.0)            # clear: unmasked, dropped
    seen = _observe()
    death.advance(1.0 / 60.0)
    assert entered == []
    assert seen.count(("_Deaf", "EnableCollisionsWith")) == 2
    assert _h.ghosts_entries() == []
    assert a.GetObjID() not in collision_state.disabled_ids(b)
    assert b.GetObjID() not in collision_state.disabled_ids(a)
