"""Stage 4d (stubs) Task 4: the catch-all __getattr__s are gone.

TGObject, CharacterClass, SetClass and App.py's _TGTypedEvent, _UtopiaModule
and _SystemWrapper answered every missing name. In BC no TGObject-derived
class has a catch-all (SDK-forced: a name the class never had raises
AttributeError), and a class with a __getattr__ cannot have its method loads
specialised by CPython 3.11+ (platform), which is why they go. BC names the
class has and we have not implemented stay explicit stubs with today's
answer (engine/core/app_surface.py); every other name raises.

Spec docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md
§2.4, R2-R4, R7.
"""
import copy
import dis

import pytest

import App
from engine.appc.actions import TGAction, TGSequence
from engine.appc.app_surface_generated import surface_of
from engine.appc.characters import CharacterClass
from engine.appc.sets import SetClass, _NullSet, _RendererStub
from engine.appc.ships import ShipClass
from engine.core import app_surface, stub_telemetry
from engine.core.ids import TGObject, _Stub, implements


def _subclasses(root):
    out, stack = [root], [root]
    while stack:
        for s in stack.pop().__subclasses__():
            if s not in out:
                out.append(s)
                stack.append(s)
    return out


def _converted():
    """Every class whose catch-all went, with every subclass of it."""
    roots = (TGObject, App._TGTypedEvent, App._UtopiaModule, App._SystemWrapper)
    out = []
    for r in roots:
        out.extend(_subclasses(r))
    return out


@pytest.fixture
def telemetry():
    prev = stub_telemetry.ENABLED
    stub_telemetry.reset()
    stub_telemetry.set_enabled(True)
    yield
    stub_telemetry.set_enabled(prev)
    stub_telemetry.reset()


def _instances():
    return [
        ("TGObject", TGObject()),
        ("CharacterClass", CharacterClass()),
        ("SetClass", SetClass()),
        ("_TGTypedEvent", App._TGTypedEvent()),
        ("_TGIntEvent", App._TGIntEvent()),
        ("_UtopiaModule", App.g_kUtopiaModule),
        ("_SystemWrapper", App.g_kSystemWrapper),
    ]


# -- a name BC never had raises, as in BC ------------------------------------

@pytest.mark.parametrize("label,obj", _instances(), ids=lambda v: v if isinstance(v, str) else "")
def test_a_name_bc_never_had_raises_attribute_error(label, obj):
    with pytest.raises(AttributeError):
        obj.GetWarpCoreOfDoom
    assert not hasattr(obj, "GetWarpCoreOfDoom")
    assert getattr(obj, "GetWarpCoreOfDoom", None) is None


@pytest.mark.parametrize("label,obj", _instances(), ids=lambda v: v if isinstance(v, str) else "")
def test_an_underscore_name_raises(label, obj):
    # The App.py singletons' and events' catch-alls answered these too.
    with pytest.raises(AttributeError):
        obj._no_such_internal
    assert getattr(obj, "_no_such_internal", None) is None


def test_a_missing_name_records_no_telemetry(telemetry):
    for _label, obj in _instances():
        hasattr(obj, "GetWarpCoreOfDoom")
    assert stub_telemetry.snapshot()["attr_hits"] == {}


def test_dunders_get_pythons_defaults():
    # R7: copy / pickle no longer meet a stub __deepcopy__ / __setstate__.
    o = TGObject()
    assert getattr(o, "__deepcopy__", None) is None
    assert getattr(o, "__setstate__", None) is None or \
        not isinstance(getattr(o, "__setstate__"), _Stub)
    assert not hasattr(App.g_kSystemWrapper, "__deepcopy__")
    assert not isinstance(copy.copy(App._TGIntEvent()), (_Stub, App._Stub))


# -- BC names keep today's answers -------------------------------------------

def test_a_tgobject_bc_name_still_stubs():
    got = TGObject().Print()
    assert isinstance(got, _Stub) and got
    assert isinstance(got.AddName("x"), _Stub)


def test_the_character_bag_keeps_its_answers_for_bc_names():
    c = CharacterClass()
    assert c.SetGender("female") is None
    assert c.GetGender() == "female"
    assert c.IsHidden() in (0, 1)
    # Inherited TGObject names answer the bag's no-op, not a truthy _Stub.
    assert c.Print() is None
    assert c.Destroy() is None
    assert c.GetObjType() is None
    assert c.IsTypeOf(0) == 0
    # A bag method is not an implementation (implements() as before).
    assert not implements(c, "SetGender")
    assert not implements(c, "Print")


def test_a_set_keeps_its_renderer_stub_for_bc_names():
    for cls in (SetClass, _NullSet):
        s = cls.__new__(cls)
        assert isinstance(s.CreateCamera("x"), _RendererStub)
        assert isinstance(s.Print(), _RendererStub)
        assert isinstance(s.Destroy(), _RendererStub)
        assert not implements(s, "CreateCamera")


def test_a_typed_event_bc_name_still_answers_apps_stub():
    for cls in (App._TGTypedEvent, App._TGIntEvent, App._TGFloatEvent,
                App._TGStringEvent):
        e = cls()
        assert type(e.Duplicate()) is App._Stub
        assert type(e.GetObjID()) is App._Stub


def test_the_singletons_bc_names_still_answer_a_named_stub():
    got = App.g_kUtopiaModule.GetGamePath()
    assert isinstance(got, App._NamedStub) and got._name == "GetGamePath()"
    got = App.g_kSystemWrapper.GetIniInt("x", "y")
    assert isinstance(got, App._NamedStub) and got._name == "GetIniInt()"


def test_bc_stubs_record_when_called(telemetry):
    CharacterClass().SetGender("male")
    SetClass().CreateCamera("x")
    App._TGIntEvent().Duplicate()
    App.g_kSystemWrapper.GetIniInt("a", "b")
    hits = stub_telemetry.snapshot()["attr_hits"]
    assert hits[("CharacterClass", "SetGender")] == 1
    assert hits[("SetClass", "CreateCamera")] == 1
    assert hits[("_TGIntEvent", "Duplicate")] == 1
    assert hits[("_SystemWrapper", "GetIniInt")] == 1


# -- the one catch-all left: the property data bag, in C -----------------------
# C runtime phase 2 Task 7 (spec docs/superpowers/specs/2026-11-21-c-runtime-
# phase2-native-objects-design.md §10 "Property catch-all"; our design): the
# property templates' surface is NOT BC stubs but the data bag, served by the
# property type in C (TGModelProperty.__getattr__, a C method;
# native/src/host/properties_native.h THE CATCH-ALL). Its `Set*` / `Get*`
# answer every name on an instance (a mod's setter, our GlowRegion /
# LightEmitter extension); every other missing name raises AttributeError, as
# in BC. Ruling T2-1 keeps today's gaps: a BC name of a property class that
# is neither a C method nor a Set* / Get* name raises (the P-a..P-d contracts
# pin it), and they are listed here, so a new one is deliberate.
PROPERTY_GAPS = frozenset((
    "DecRefCount", "Destroy", "Duplicate", "Edit", "IncRefCount", "IsTypeOf",
    "Print", "WriteInit", "IsCritical", "IsPrimary", "IsDumbfire",
    "IsMemberOfGroup", "IsSingleFire", "IsStationary"))


def _is_property_class(cls):
    from engine.appc.properties import TGModelProperty
    return isinstance(cls, type) and issubclass(cls, TGModelProperty)


def _is_the_c_property_bag(k):
    """`k` is TGModelProperty and its __getattr__ is the C data bag."""
    from engine.appc.properties import TGModelProperty
    fn = k.__dict__.get("__getattr__")
    return (k is TGModelProperty
            and type(fn).__name__ == "method_descriptor"
            and fn.__objclass__ is TGModelProperty)


def test_every_bc_name_resolves_on_its_class():
    gaps = set()
    for cls in _converted():
        for bc in app_surface.bc_classes_of(cls):
            missing = [n for n in surface_of(bc) if not hasattr(cls, n)]
            if _is_property_class(cls):
                # The C bag (test_the_property_bag_is_the_only_catch_all_and_
                # it_is_c) answers a Set* / Get* name on an instance.
                probe = cls.__new__(cls)
                missing = [n for n in missing if not hasattr(probe, n)]
                gaps.update(missing)
                assert set(missing) <= PROPERTY_GAPS, (
                    app_surface.class_key(cls), bc,
                    sorted(set(missing) - PROPERTY_GAPS))
                continue
            assert not missing, (app_surface.class_key(cls), bc, missing[:5])
    assert gaps == PROPERTY_GAPS


# -- masking: an inherited stub BC's class never had raises ------------------

def test_an_inherited_stub_outside_the_classes_bc_surface_is_masked():
    # Our TGAction derives TGEventHandlerObject, BC's TGObject: BC's
    # TGSequence never had TGEventHandlerObject's GetAttrInt.
    assert "GetAttrInt" in surface_of("TGEventHandlerObject")
    assert "GetAttrInt" not in surface_of("TGSequence")
    seq = TGSequence()
    with pytest.raises(AttributeError):
        seq.GetAttrInt
    assert not hasattr(seq, "GetAttrInt")
    assert not hasattr(TGSequence, "GetAttrInt")
    assert not implements(seq, "GetAttrInt")


def test_a_real_inherited_method_is_never_masked():
    # Our extension: a real TGEventHandlerObject method on every action.
    assert "AddPythonFuncHandlerForInstance" not in surface_of("TGAction")
    assert implements(TGSequence(), "AddPythonFuncHandlerForInstance")
    assert callable(TGSequence().AddPythonFuncHandlerForInstance)


def test_a_subclass_whose_bc_class_has_a_masked_name_gets_its_stub_back(monkeypatch):
    # Base masks GetAttrInt (BC TGAction lacks it); a subclass standing for
    # a BC class that has it gets the stub again.
    monkeypatch.setitem(
        app_surface.CLASS_MAP,
        "%s:%s" % (__name__, "test_a_subclass_whose_bc_class_has_a_masked_name_gets_its_stub_back.<locals>._Handler"),
        ("TGEventHandlerObject",))
    assert app_surface.is_stub(vars(TGAction)["GetAttrInt"])

    class _Handler(TGAction):
        pass

    assert vars(_Handler)["GetAttrInt"] is app_surface.stub_for("GetAttrInt")
    assert isinstance(_Handler().GetAttrInt("x"), _Stub)


def test_an_instance_attribute_still_wins_over_a_mask():
    seq = TGSequence()
    seq.GetAttrInt = lambda name: 3
    assert seq.GetAttrInt("x") == 3


# -- specialisation is possible ----------------------------------------------

def _engine(cls):
    return cls.__module__ == "App" or cls.__module__.startswith("engine.")


def test_no_converted_class_has_a_catch_all():
    # Engine and App classes only: a test double may bring its own
    # __getattr__ on purpose (test_owners' worst-case _StubEverything).
    bad = []
    for cls in filter(_engine, _converted()):
        if cls.__getattribute__ is not object.__getattribute__:
            bad.append((app_surface.class_key(cls), "__getattribute__"))
        for k in cls.__mro__:
            if "__getattr__" in k.__dict__ and not _is_the_c_property_bag(k):
                bad.append((app_surface.class_key(cls), k.__qualname__))
    assert bad == []


def test_the_property_bag_is_the_only_catch_all_and_it_is_c():
    """The exception above is exactly the property family (spec §10): the
    bag is TGModelProperty's C method, no property class defines another,
    and a name outside Set* / Get* raises as in BC."""
    from engine.appc import properties as P
    holders = {k for cls in filter(_engine, _converted()) for k in cls.__mro__
               if "__getattr__" in k.__dict__}
    assert holders == {P.TGModelProperty}
    assert _is_the_c_property_bag(P.TGModelProperty)
    p = P.HullProperty("probe")
    assert p.GetWarpCoreOfDoom() is None        # the bag's Get
    assert p.SetWarpCoreOfDoom(3) is None
    assert p.GetWarpCoreOfDoom() == 3
    with pytest.raises(AttributeError):
        p.WarpCoreOfDoom
    with pytest.raises(AttributeError):
        p.IsCritical


def _load_op(fn, name):
    ops = [i.opname for i in dis.get_instructions(fn, adaptive=True)
           if i.argval == name and i.opname.startswith("LOAD_")]
    assert len(ops) == 1, ops
    return ops[0]


def _is_specialised(op):
    # Platform (CPython 3.11+): an unspecialised method load reads as the
    # bare or ADAPTIVE opcode; a specialised one names its shape.
    return op not in ("LOAD_METHOD", "LOAD_ATTR") and not op.endswith("ADAPTIVE")


@pytest.mark.parametrize("make,name,args", [
    (TGObject, "Print", ()),
    (CharacterClass, "GetGender", ()),
    (ShipClass, "GetName", ()),
    (SetClass, "GetName", ()),
    (App._TGIntEvent, "GetInt", ()),
    (lambda: App.g_kUtopiaModule, "GetMaxTorpedoLoad", (0,)),
    (lambda: App.g_kSystemWrapper, "GetTimeSinceFrameStart", ()),
], ids=["TGObject", "CharacterClass", "ShipClass", "SetClass", "_TGIntEvent",
        "_UtopiaModule", "_SystemWrapper"])
def test_a_method_load_specialises(make, name, args):
    obj = make()
    ns = {}
    exec("def call(o):\n    return o.%s(%s)\n"
         % (name, ", ".join(repr(a) for a in args)), ns)
    call = ns["call"]
    # Platform (CPython 3.11.15, measured in Task 4's fix round): an
    # instance with 30+ attributes (a real CharacterClass has 39, a
    # ShipClass 78) has its own dict, and its method load specialises to
    # LOAD_METHOD_WITH_DICT but does not stay there: sampled after every
    # call it alternates with LOAD_METHOD_ADAPTIVE (~62/38) on one
    # unchanging object. So: specialised at SOME point during warm-up. A
    # class with a __getattr__ on its MRO never gets there.
    seen = []
    for _ in range(256):
        call(obj)
        seen.append(_load_op(call, name))
    assert any(_is_specialised(op) for op in seen), sorted(set(seen))
