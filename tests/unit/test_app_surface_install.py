"""Stage 4d (stubs) Task 2: BC's own App surface as explicit, marked stubs.

engine/core/app_surface.py maps every engine TGObject subclass to the BC
class(es) it stands for and, at class definition (TGObject.__init_subclass__),
puts one cached marked stub on the class for every BC name that class's
surface has and nothing on its MRO implements. Spec
docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md §2.2-2.3,
R4. Since Task 4 there is no catch-all __getattr__: a name BC never had
raises AttributeError (tests/unit/test_stage4d_no_catch_all.py).
"""
import gc

import pytest

import App  # noqa: F401 -- the whole engine class tree, verified at import
from engine.appc.actions import TGAction
from engine.appc.app_surface_generated import surface_of
from engine.appc.asteroid_field import AsteroidField as EngineAsteroidField
from engine.appc.characters import CharacterClass
from engine.appc.events import TGEventHandlerObject_Cast
from engine.appc.lights import Light
from engine.appc.sets import SetClass, _NullSet, _RendererStub
from engine.appc.subsystems import HullSubsystem, ShieldSubsystem
from engine.appc.weapon_subsystems import TractorBeam, _HeldFireWeaponSystem
from engine.core import app_surface, stub_telemetry
from engine.core.game import Game
from engine.core.ids import TGObject, _Stub, implements
from engine.rocks.rock import RockClass


@pytest.fixture
def telemetry():
    prev = stub_telemetry.ENABLED
    stub_telemetry.reset()
    stub_telemetry.set_enabled(True)
    yield
    stub_telemetry.set_enabled(prev)
    stub_telemetry.reset()


def _subclasses(root=TGObject):
    out, stack = [], [root]
    while stack:
        for s in stack.pop().__subclasses__():
            if s not in out:
                out.append(s)
                stack.append(s)
    return out


def _key(cls):
    return "%s:%s" % (cls.__module__, cls.__qualname__)


# -- the stub itself --------------------------------------------------------

def test_a_bc_name_tgobject_lacks_is_an_explicit_marked_stub():
    for name in ("Destroy", "GetObjType", "IsTypeOf", "Print"):
        attr = vars(TGObject)[name]
        assert attr is app_surface.stub_for(name)
        assert attr._dauntless_app_stub is True
        assert app_surface.is_stub(attr)
    # GetObjID is real (Stage 4a's C getter): never stubbed.
    assert not app_surface.is_stub(vars(TGObject)["GetObjID"])


def test_one_cached_function_per_name():
    assert app_surface.stub_for("Print") is app_surface.stub_for("Print")
    assert app_surface.stub_for("Print") is not app_surface.stub_for("Destroy")


def test_a_stub_call_returns_todays_truthy_chainable_stub():
    got = TGObject().Print()
    assert isinstance(got, _Stub)
    assert bool(got) is True
    assert isinstance(got.AndThen().More, _Stub)
    assert (got._stub_name, got._stub_owner) == ("Print", "TGObject")


def test_telemetry_records_on_call_not_on_access(telemetry):
    obj = TGObject()
    obj.Print
    assert hasattr(obj, "Print")
    assert getattr(obj, "Print", None) is not None
    assert stub_telemetry.snapshot()["attr_hits"] == {}
    obj.Print()
    obj.Print(1, two=2)
    assert stub_telemetry.snapshot()["attr_hits"] == {("TGObject", "Print"): 2}


def test_telemetry_owner_is_the_receivers_class(telemetry):
    class _Double(TGObject):
        pass

    _Double().Destroy()
    assert stub_telemetry.snapshot()["attr_hits"] == {("_Double", "Destroy"): 1}


# -- implements() and the other introspection --------------------------------

def test_implements_is_false_for_a_stub():
    obj = TGObject()
    assert not implements(obj, "Print")
    assert implements(obj, "GetObjID")


def test_implements_finds_a_real_method_below_a_base_stub():
    class _Real(TGObject):
        def Print(self):
            return "mine"

    assert implements(_Real(), "Print")
    assert _Real().Print() == "mine"
    assert vars(_Real)["Print"] is not app_surface.stub_for("Print")


def test_handler_cast_ignores_a_stub_handler_surface():
    # Our Game derives TGObject; BC's Game is a TGEventHandlerObject, so its
    # surface stubs RemoveHandlerForInstance on our Game. The cast asks for a
    # REAL handler surface: a stub must not pass it.
    assert app_surface.is_stub(vars(Game)["RemoveHandlerForInstance"])
    game = Game.__new__(Game)
    assert TGEventHandlerObject_Cast(game) is None


# -- the class map ------------------------------------------------------------

def test_explicit_map_entries():
    assert app_surface.bc_classes_of(HullSubsystem) == ("HullClass",)
    assert app_surface.bc_classes_of(ShieldSubsystem) == ("ShieldClass",)
    assert app_surface.bc_classes_of(TractorBeam) == ("TractorBeamProjector",)
    assert app_surface.bc_classes_of(Light) == ("LightObjectClass",)
    assert app_surface.bc_classes_of(EngineAsteroidField) == (
        "AsteroidFieldPlacement", "AsteroidField")


def test_engine_only_classes_inherit_their_base_surface():
    for cls in (RockClass, _NullSet, _HeldFireWeaponSystem, App.Debris,
                App.AsteroidTile, App.Placement):
        assert app_surface.bc_classes_of(cls) == ()
        assert not any(app_surface.is_stub(v) for v in vars(cls).values())


def test_default_is_the_classes_own_bc_name():
    from engine.appc.ships import ShipClass
    assert app_surface.bc_classes_of(ShipClass) == ("ShipClass",)


def test_asteroid_field_placement_names_resolve():
    # AsteroidFieldPlacement_Create returns our AsteroidField; the SDK then
    # calls PlacementObject's SetNavPoint / SetStatic on it (recon §4a).
    for name in ("SetNavPoint", "SetStatic", "ConfigField", "SetFieldRadius"):
        assert name in surface_of("AsteroidFieldPlacement")
        assert hasattr(EngineAsteroidField, name)


def test_every_class_map_entry_names_a_live_class():
    # The function-local classes exist once their factory has run.
    App.WeaponsDisplay_Create()
    App._repair_area_pane_class()
    from engine.appc import dialogue_patches
    dialogue_patches.play_then([], lambda: None)
    live = {_key(c) for c in app_surface._all_classes()}
    assert [k for k in app_surface.CLASS_MAP if k not in live] == []


def test_every_tgobject_subclass_is_mapped_or_engine_only():
    for cls in _subclasses():
        bc = app_surface.bc_classes_of(cls)
        assert isinstance(bc, tuple), _key(cls)


def test_every_bc_name_resolves_on_its_class():
    for cls in [TGObject] + _subclasses():
        if getattr(cls, "_app_surface_bag", False):
            # The property classes (TGObjects since C runtime phase 2 Task
            # 5): no stubs are installed; an instance's data-bag catch-all
            # answers their surface, as before they were TGObjects.
            continue
        for bc in app_surface.bc_classes_of(cls):
            missing = [n for n in surface_of(bc) if not hasattr(cls, n)]
            assert not missing, (_key(cls), bc, missing[:5])


def test_an_unmapped_engine_class_fails_at_definition():
    with pytest.raises(TypeError, match="app_surface"):
        class _Unmapped(TGObject):
            __module__ = "engine.appc._no_such_module"
    # The refused class lingers in TGObject.__subclasses__() until collected
    # (the traceback held it): gone before anything walks the tree again.
    gc.collect()
    assert not any(c.__name__ == "_Unmapped" for c in _subclasses())


def test_a_class_outside_the_engine_inherits_its_base_surface():
    class _Double(TGObject):
        pass

    assert app_surface.bc_classes_of(_Double) == ()
    assert not any(app_surface.is_stub(v) for v in vars(_Double).values())


def test_a_mapped_class_gets_its_bc_surface(monkeypatch):
    monkeypatch.setitem(app_surface.CLASS_MAP,
                        "%s:%s" % (__name__, "test_a_mapped_class_gets_its_bc_surface.<locals>._Hull"),
                        ("HullClass",))

    class _Hull(TGObject):
        def GetMaxCondition(self):
            return 7.0

    own = vars(_Hull)
    assert own["GetMaxCondition"] is not app_surface.stub_for("GetMaxCondition")
    stubbed = {n for n, v in own.items() if app_surface.is_stub(v)}
    # Every HullClass name nothing on the MRO has, and nothing else.
    assert stubbed == set(surface_of("HullClass")) - set(surface_of("TGObject")) \
        - {"GetMaxCondition"}


# -- Review Focus 1: a stub never shadows a real attribute -------------------

def test_verify_passes_on_the_engine_tree():
    app_surface.verify()


def test_a_base_method_assigned_late_under_a_subclass_stub_fails_verify(monkeypatch):
    class _Base(TGObject):
        pass

    monkeypatch.setitem(
        app_surface.CLASS_MAP,
        "%s:%s" % (__name__, "test_a_base_method_assigned_late_under_a_subclass_stub_fails_verify.<locals>._Sub"),
        ("HullClass",))

    class _Sub(_Base):
        pass

    name = sorted(set(surface_of("HullClass")) - set(surface_of("TGObject")))[0]
    assert app_surface.is_stub(vars(_Sub)[name])
    app_surface.verify([_Base, _Sub])
    monkeypatch.setattr(_Base, name, lambda self: "real", raising=False)
    with pytest.raises(RuntimeError, match=name):
        app_surface.verify([_Base, _Sub])


def test_a_stub_before_a_real_method_in_the_mro_fails_at_definition(monkeypatch):
    monkeypatch.setitem(
        app_surface.CLASS_MAP,
        "%s:%s" % (__name__, "test_a_stub_before_a_real_method_in_the_mro_fails_at_definition.<locals>._Stubbed"),
        ("HullClass",))

    class _Stubbed(TGObject):
        pass

    name = sorted(set(surface_of("HullClass")) - set(surface_of("TGObject")))[0]

    class _Real(TGObject):
        pass

    setattr(_Real, name, lambda self: "real")
    with pytest.raises(TypeError, match=name):
        class _Both(_Stubbed, _Real):
            pass
    gc.collect()
    assert not any(c.__name__ == "_Both" for c in _subclasses())


# -- Review Focus 5: TGAction's hook and the installer -----------------------

def test_an_action_gets_its_stubs_and_its_play_wrapped(monkeypatch):
    monkeypatch.setitem(
        app_surface.CLASS_MAP,
        "%s:%s" % (__name__, "test_an_action_gets_its_stubs_and_its_play_wrapped.<locals>._Act"),
        ("CharacterAction",))

    class _Act(TGAction):
        def Play(self):
            return None

    own = vars(_Act)
    assert own["Play"]._registers is True
    stubs = [v for v in own.values() if app_surface.is_stub(v)]
    assert stubs
    assert not any(getattr(v, "_registers", False) for v in stubs)
    for bc in app_surface.bc_classes_of(_Act):
        assert all(hasattr(_Act, n) for n in surface_of(bc))


def test_a_stub_is_never_wrapped_as_an_actions_play():
    class _Act(TGAction):
        Play = app_surface.stub_for("Play")

    assert vars(_Act)["Play"] is app_surface.stub_for("Play")


def _engine(cls):
    return cls.__module__ == "App" or cls.__module__.startswith("engine.")


def test_no_engine_action_play_or_start_is_a_stub():
    for cls in [TGAction] + [c for c in _subclasses(TGAction) if _engine(c)]:
        for name in ("Play", "Start"):
            fn = vars(cls).get(name)
            assert not app_surface.is_stub(fn), (_key(cls), name)


# -- the bag classes' own stubs win over a base's (Task 4 converted them) ----

def test_a_base_stub_never_shadows_the_character_bag():
    char = CharacterClass()
    # TGObject's Print / Destroy / GetObjType stubs would answer a truthy
    # _Stub; CharacterClass's bag answers None (no-op / data.get).
    assert char.Print() is None
    assert char.Destroy() is None
    assert char.GetObjType() is None
    assert not implements(char, "Print")


def test_a_base_stub_never_shadows_the_set_bag():
    for cls in (SetClass, _NullSet):
        s = cls.__new__(cls)
        assert isinstance(s.Print(), _RendererStub)
        assert isinstance(s.Destroy(), _RendererStub)


def test_a_name_bc_never_had_raises():
    # Task 4 removed the catch-all: as in BC.
    with pytest.raises(AttributeError):
        TGObject().GetWarpCore()


# -- class-level probes keep today's answer for a stubbed receiver -----------

def test_speed_label_never_reads_a_stub_getai_as_an_ai():
    # PhysicsObjectClass / DamageableObject / Torpedo carry BC's GetAI as a
    # stub; the readout asks whether the CLASS really has one.
    from types import SimpleNamespace
    from engine.appc.objects import DamageableObject
    from engine.ui.weapons_display_panel import _speed_label_for
    assert app_surface.is_stub(DamageableObject.GetAI)
    obj = DamageableObject.__new__(DamageableObject)
    control = SimpleNamespace(impulse_level=3, _current_speed=1.0)
    assert _speed_label_for(obj, control) == "Speed 3 : 630 kph"


def test_shuttle_killer_never_reads_a_stub_firing_player(monkeypatch):
    # WeaponHitEvent carries BC's GetFiringPlayerID as a stub: no killer id.
    from engine.appc.events import WeaponHitEvent
    from engine.systems import shuttle_service as ss
    assert app_surface.is_stub(vars(WeaponHitEvent)["GetFiringPlayerID"])
    asked = []
    monkeypatch.setattr(App, "TGObject_GetTGObjectPtr",
                        lambda fid: asked.append(fid))

    class _Ship:
        def CallNextHandler(self, event):
            pass

    ss.ObjectExploding(_Ship(), WeaponHitEvent.__new__(WeaponHitEvent))
    assert asked == []


# -- import order ---------------------------------------------------------------

def test_app_surface_imports_first_in_a_fresh_interpreter():
    # ids imports app_surface at its bottom and app_surface reads ids: either
    # one may be the first engine module a tool or test imports.
    import pathlib
    import subprocess
    import sys
    root = pathlib.Path(__file__).resolve().parents[2]
    for first in ("engine.core.app_surface", "engine.core.ids"):
        done = subprocess.run(
            [sys.executable, "-c",
             "import %s; from engine.core import app_surface, ids; "
             "assert app_surface.is_stub(vars(ids.TGObject)['Print'])" % first],
            cwd=root, capture_output=True, text=True)
        assert done.returncode == 0, (first, done.stderr[-2000:])


# -- every engine class is mapped, lazily imported or function-local ------------

_WALK = r'''
import ast, importlib, pathlib, pkgutil, sys
from tools.mission_harness import setup_sdk
setup_sdk()   # dev_missions import SDK modules (MissionLib, ...)
import App, engine
from engine.appc.app_surface_generated import SURFACE
from engine.core import app_surface
failed = []
for m in pkgutil.walk_packages(engine.__path__, "engine."):
    try:
        importlib.import_module(m.name)
    except BaseException as e:
        failed.append("import %s: %r" % (m.name, e))
classes = app_surface._all_classes()
for cls in classes:
    mod = cls.__module__
    if mod == "App" or mod.startswith("engine."):
        try:
            app_surface.bc_classes_of(cls)
        except TypeError as e:
            failed.append(str(e))
try:
    app_surface.verify()
except RuntimeError as e:
    failed.append(str(e))
# Function-local classes exist only once their function runs: find every
# nested class statement deriving a TGObject class by name, statically.
names = {c.__name__ for c in classes}
root = pathlib.Path(".")
files = [root / "App.py"] + sorted((root / "engine").rglob("*.py"))
for path in files:
    module = ".".join(path.with_suffix("").parts)
    if module.endswith(".__init__"):
        module = module[: -len(".__init__")]
    def walk(node, quals, in_func):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                walk(child, quals + [child.name, "<locals>"], True)
            elif isinstance(child, ast.ClassDef):
                bases = {b.attr if isinstance(b, ast.Attribute) else getattr(b, "id", None)
                         for b in child.bases}
                key = "%s:%s" % (module, ".".join(quals + [child.name]))
                if in_func and bases & names and key not in app_surface.CLASS_MAP \
                        and child.name not in SURFACE:
                    failed.append("function-local %s is not in CLASS_MAP" % key)
                walk(child, quals + [child.name], in_func)
            else:
                walk(child, quals, in_func)
    walk(ast.parse(path.read_text(encoding="utf-8")), [], False)
print("\n".join(failed))
sys.exit(1 if failed else 0)
'''


def test_every_engine_class_is_mapped_including_lazy_imports():
    # A lazily imported engine module defining an unmapped TGObject class
    # raises TypeError when it is first imported, mid-game: import every
    # module under engine/ here (in a fresh interpreter, so no module's
    # import-time hooks leak into this session) so the gap fails the suite.
    import pathlib
    import subprocess
    import sys
    root = pathlib.Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", _WALK], cwd=root,
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, (done.stdout[-3000:], done.stderr[-3000:])
