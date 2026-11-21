"""BC's own App surface as explicit stubs on our classes (native App layer
Stage 4d; spec docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md
§2.2-2.4).

BC's SWIG layer gave each App class exactly the methods stbc.exe has
(engine/appc/app_surface_generated.py, measured from the binary), and no
TGObject-derived class had a catch-all: a name a class never had raises
AttributeError (SDK-forced: that is BC's behaviour). Our classes match it:

- Each of our App classes stands for one or more BC classes (its "BC
  classes", `bc_classes_of`). For every name in their surface that nothing
  real on the class's MRO implements, `install` puts ONE cached stub function
  on the class (`stub_for`), when the class is defined (TGObject's, and
  App.py's _TGTypedEvent's, __init_subclass__). The stub is marked
  `_dauntless_app_stub = True`; called, it records stub telemetry and answers
  today's value, a truthy chainable `_Stub(name, owner)`.
- A class can supply its own stub factory (`_app_stub_factory`, inherited
  like the catch-all it replaces): CharacterClass's data bag, SetClass's
  renderer stub, App.py's event and singleton stubs. Their stubs replace a
  base's default stub of the same name on the class, so the bag answers.
- A name the class's BC classes do NOT have, which it would inherit as a
  base's stub (our tree differs from BC's: our TGAction derives
  TGEventHandlerObject, BC's TGObject), is MASKED on the class by an
  `_Absent` descriptor raising AttributeError, as BC does (hasattr False). A
  real inherited method is never masked (our extensions stay).
- An engine-only class (CLASS_MAP value ()) adds nothing and inherits its
  base's stubs and masks. So does a class defined outside the engine (a test
  double, a script's or mod's subclass) -- unless its NAME is a BC class's:
  `bc_classes_of` then maps it to that class by name, and it gets that
  class's surface AND masks (a mod class named `Waypoint` may lose a stub it
  would otherwise have inherited; our design, by-name like the engine's own
  classes).
- A class with more than one base (a mod's `class X(App.ShipClass, Mixin)`
  included) is checked at definition: if a stub or mask on one base would
  shadow a REAL method of the same name later on its MRO (the mixin's), the
  class definition raises TypeError naming both (`_shadowed`). Before Stage
  4d the mixin's method won. No SDK class or shipped mod subclasses App
  classes this way (stubs final review M2; our design).

Introspection that asks "does this class really implement X?"
(`ids.implements`, the handler cast in events.py, TGAction's Play wrapping)
skips marked stubs and masks (`is_stub`).

The class map (our design): a class stands for the BC class of its own name
when stbc.exe has one; `CLASS_MAP` names the BC class(es) of every other
engine class, or () for an engine-only class. An engine class in neither is
a TypeError at definition: a new App class must say what it stands for.

`verify` (end of App.py import) checks every installed class is mapped or
engine-only and that no stub or mask shadows a real attribute later on its
MRO (a real method assigned to a base after a subclass got a stub of that
name). The same holds for a mask: a later class-level patch of a base's
method (e.g. a test patching TGEventHandlerObject.GetAttrInt) stays hidden
behind a subclass's mask (TGAction's) and only verify() reports it.
"""
from __future__ import annotations

from types import FunctionType

from engine.appc import c_getters as _c_getters
from engine.appc.app_surface_generated import SURFACE, surface_of
from engine.core import stub_telemetry as _telemetry

# engine.core.ids is imported at the BOTTOM: ids imports this module and
# calls install(TGObject) while it is still loading, so either module may
# be imported first (our design; platform: Python's circular-import rules).

# "<module>:<qualname>" -> the BC class(es) the class stands for; () =
# engine-only (inherits its base's surface). Our design; recon §3. Classes
# named as their BC class need no entry.
CLASS_MAP: dict[str, tuple[str, ...]] = {
    # Our name differs from BC's.
    "engine.appc.subsystems:HullSubsystem": ("HullClass",),
    "engine.appc.subsystems:ShieldSubsystem": ("ShieldClass",),
    "engine.appc.weapon_subsystems:TractorBeam": ("TractorBeamProjector",),
    "engine.appc.lights:Light": ("LightObjectClass",),
    # AsteroidFieldPlacement_Create returns our AsteroidField, and the SDK
    # then calls PlacementObject's SetNavPoint / SetStatic on it.
    "engine.appc.asteroid_field:AsteroidField": ("AsteroidFieldPlacement",
                                                 "AsteroidField"),
    "engine.appc.windows:_STStylizedWindow": ("STStylizedWindow",),
    "engine.appc.windows:_CinematicWindow": ("CinematicWindow",),
    # Stands for both MWT_BRIDGE and MWT_TACTICAL: their common base.
    "engine.appc.windows:_MainViewWindow": ("MainWindow",),
    "App:_TacWeaponsCtrl": ("TacWeaponsCtrl",),
    "App:_repair_area_pane_class.<locals>.RepairAreaPane": ("TGPane",),
    "App:WeaponsDisplay_Create.<locals>._SelfParentedPane": ("TGPane",),
    "App:WeaponsDisplay_Create.<locals>._BackRefPane": ("TGPane",),
    # App.py's non-TGObject shims with BC's surface (spec §2.4, R3).
    "App:_TGTypedEvent": ("TGEvent",),
    "App:_TGIntEvent": ("TGIntEvent",),
    "App:_TGStringEvent": ("TGStringEvent",),
    "App:_TGFloatEvent": ("TGFloatEvent",),
    "App:_UtopiaModule": ("UtopiaModule",),
    "App:_SystemWrapper": ("TGSystemWrapperClass",),
    # Engine-only: no BC class of their own.
    "engine.rocks.rock:RockClass": (),
    "engine.appc.sets:_NullSet": (),
    "engine.appc.characters:_NullMenuClass": (),
    "engine.appc.weapon_subsystems:_HeldFireWeaponSystem": (),
    "App:Debris": (),
    "App:AsteroidTile": (),
    "App:Placement": (),
    "engine.appc.actions:TGNullAction": (),
    "engine.appc.dialogue_patches:play_then.<locals>._Then": (),
    "engine.appc.warp:_WarpSoundAction": (),
    "engine.appc.warp:_ClearTargetsAction": (),
    "engine.appc.warp:_ArrivalClearTargetsAction": (),
    "engine.appc.warp:_ArrivalExitedWarpAction": (),
    "engine.appc.warp:_ArrivalClearCourseAction": (),
    "engine.appc.warp:_EnableHelmMenuAction": (),
    "engine.appc.warp:_WarpVfxBeginAction": (),
    "engine.appc.warp:_WarpVfxEndAction": (),
    "engine.appc.warp:_MissionChangePoint": (),
    "engine.appc.warp:_HoldUntilAction": (),
    "engine.appc.warp:_TransitReleaseAction": (),
    "engine.appc.warp:_PlacePlayerAction": (),
    "engine.appc.warp:_WarpDepartAction": (),
    "engine.appc.warp:_ArriveFinalizeAction": (),
}

for _key, _bcs in CLASS_MAP.items():
    for _bc in _bcs:
        if _bc not in SURFACE:
            raise KeyError("app_surface.CLASS_MAP[%r]: %r is not a BC class"
                           % (_key, _bc))

_MISSING = object()
_STUBS: dict[str, FunctionType] = {}
_ABSENTS: dict[str, "_Absent"] = {}
# Installed classes that are not TGObjects (App.py's shims), for verify.
_OTHER_ROOTS: list = []


def stub_for(name: str):
    """The one default stub function for BC method `name` (cached: every
    class stubbing `name` holds this same object)."""
    fn = _STUBS.get(name)
    if fn is None:
        fn = _STUBS[name] = _make_stub(name)
    return fn


def _make_stub(name: str):
    def stub(self, *args, **kwargs):
        owner = type(self).__name__
        if _telemetry.ENABLED:
            _telemetry.record_attr(owner, name)
        return _ids._Stub(name, owner)
    return mark(stub, name, "a truthy _Stub")


def mark(fn, name: str, answer: str):
    """Name `fn` after BC method `name` and mark it as a stub answering
    `answer` (for a class's own `_app_stub_factory`)."""
    fn.__name__ = fn.__qualname__ = name
    fn.__doc__ = ("BC's %s, not implemented: an explicit stub "
                  "(engine/core/app_surface.py) answering %s." % (name, answer))
    fn._dauntless_app_stub = True
    return fn


class _Absent:
    """Masks, on a class, a base's stub for a name the class's own BC
    class(es) never had: the name raises AttributeError on an instance and
    on the class, as in BC (hasattr False). A non-data descriptor, so an
    instance attribute of that name still wins (our design)."""
    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, obj, owner=None):
        who = owner if obj is None else type(obj)
        raise AttributeError("%r object has no attribute %r"
                             % (who.__name__, self.name),
                             name=self.name, obj=obj)

    def __repr__(self) -> str:
        return "<app_surface absent %s>" % self.name


def _absent_for(name: str) -> _Absent:
    a = _ABSENTS.get(name)
    if a is None:
        a = _ABSENTS[name] = _Absent(name)
    return a


def is_stub(attr) -> bool:
    """Is `attr` (a value from a class's __dict__) one of our marked stubs
    or masks, i.e. NOT an implementation?"""
    t = type(attr)
    if t is FunctionType:
        return attr.__dict__.get("_dauntless_app_stub") is True
    return t is _Absent


def class_key(cls) -> str:
    return "%s:%s" % (cls.__module__, cls.__qualname__)


def bc_classes_of(cls) -> tuple:
    """The BC classes `cls` stands for: its CLASS_MAP entry, else its own
    name if BC has that class -- for a class defined outside the engine
    too (a double or mod class named like a BC class gets that class's
    surface and masks) -- else () for any other class defined outside the
    engine (it inherits its base's surface). An engine class with neither
    is a TypeError."""
    key = class_key(cls)
    got = CLASS_MAP.get(key)
    if got is not None:
        return got
    if cls.__name__ in SURFACE:
        return (cls.__name__,)
    if _is_engine(cls):
        raise TypeError(
            "app_surface: %s is an engine App class that names no BC "
            "class: add it to CLASS_MAP in engine/core/app_surface.py (the BC "
            "class(es) it stands for, or () if it is engine-only)" % key)
    return ()


def _is_engine(cls) -> bool:
    mod = cls.__module__
    return mod == "App" or mod == "engine" or mod.startswith("engine.")


def install(cls) -> None:
    """Give `cls` its BC surface: a stub (from the class's
    `_app_stub_factory`, default `stub_for`) for every name nothing real on
    its MRO has, and a mask for every inherited stub whose name its BC
    classes lack. Called from TGObject.__init_subclass__ (and _TGTypedEvent's),
    and once for each root class."""
    if len(cls.__bases__) > 1:
        bad = _shadowed(cls)
        if bad:
            raise TypeError("app_surface: " + "; ".join(_describe(cls, *b) for b in bad))
    bcs = bc_classes_of(cls)
    if not bcs:
        return              # engine-only / a double: its base's stubs and masks
    names = surface_of(bcs[0]) if len(bcs) == 1 else \
        frozenset().union(*(surface_of(b) for b in bcs))
    factory = getattr(cls, "_app_stub_factory", stub_for)
    own = cls.__dict__
    mro = cls.__mro__
    # A C method counts as real: an engine class's own method table names
    # are installed by c_getters.install right after the class body (the
    # defining module's next statement; install_all checks every one), so
    # they get no throwaway stub first. A class outside the engine (a double
    # named like a BC class) gets nothing installed and keeps its stubs.
    real = _c_getters.names_of(cls.__qualname__) if _is_engine(cls) \
        else frozenset()
    for name in sorted(names):
        if name in own or name in real:
            continue
        hit = _MISSING
        for k in mro:
            hit = k.__dict__.get(name, _MISSING)
            if hit is not _MISSING:
                break
        if hit is _MISSING or is_stub(hit):
            want = factory(name)
            if hit is not want:
                type.__setattr__(cls, name, want)
    # Mask every inherited stub BC's class(es) never had.
    seen = set(own) | names
    for k in mro[1:]:
        for name, attr in list(k.__dict__.items()):
            if name in seen:
                continue
            seen.add(name)
            if type(attr) is FunctionType and is_stub(attr):
                type.__setattr__(cls, name, _absent_for(name))


def install_root(cls) -> None:
    """install() for a root class that is not a TGObject (App.py's shims),
    remembered so verify() walks it and its subclasses too."""
    install(cls)
    if cls not in _OTHER_ROOTS:
        _OTHER_ROOTS.append(cls)


def _shadowed(cls) -> list:
    """(name, stub owner, real owner) for every name whose first hit on
    `cls`'s MRO is a stub or mask while a later entry has a real attribute."""
    mro = cls.__mro__
    names = {n for k in mro for n, v in k.__dict__.items() if is_stub(v)}
    out = []
    for name in sorted(names):
        first = None
        for k in mro:
            v = k.__dict__.get(name, _MISSING)
            if v is _MISSING:
                continue
            if first is None:
                if not is_stub(v):
                    break
                first = k
            elif not is_stub(v):
                out.append((name, first, k))
                break
    return out


def _describe(cls, name, stub_owner, real_owner) -> str:
    return ("%s: the stub %s.%s shadows the real %s.%s"
            % (class_key(cls), stub_owner.__qualname__, name,
               real_owner.__qualname__, name))


def _all_classes() -> list:
    """TGObject, the other installed roots, and every subclass of them."""
    roots = [_ids.TGObject] + _OTHER_ROOTS
    out, stack, seen = list(roots), list(roots), set(roots)
    while stack:
        for s in stack.pop().__subclasses__():
            if s not in seen:
                seen.add(s)
                out.append(s)
                stack.append(s)
    return out


def verify(classes=None) -> None:
    """Check every installed class (or `classes`) is mapped or engine-only
    and that no stub or mask shadows a real attribute; raise RuntimeError
    naming every failure. Then drop ids.implements' cache."""
    problems = []
    for cls in _all_classes() if classes is None else classes:
        try:
            bc_classes_of(cls)
        except TypeError as e:
            problems.append(str(e))
        problems.extend(_describe(cls, *b) for b in _shadowed(cls))
    if problems:
        raise RuntimeError("app_surface.verify:\n  " + "\n  ".join(problems))
    _ids.clear_implements_cache()


from engine.core import ids as _ids  # noqa: E402 (see the top)
