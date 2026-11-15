"""BC's own App surface as explicit stubs on our classes (native App layer
Stage 4d; spec docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md
§2.2-2.3).

BC's SWIG layer gave each App class exactly the methods stbc.exe has
(engine/appc/app_surface_generated.py, measured from the binary). Each of
our TGObject subclasses stands for one or more of those BC classes (its
"BC classes", `bc_classes_of`), and for every name in their surface that
nothing on the class's MRO implements, `install` puts ONE cached stub
function on the class (`stub_for`), when the class is defined
(TGObject.__init_subclass__). The stub is marked `_dauntless_app_stub =
True`; called, it records stub telemetry and answers today's value, a
truthy chainable `_Stub(name, owner)`. Introspection that asks "does this
class really implement X?" (`ids.implements`, the handler cast in
events.py, constants_apply) skips marked stubs (`is_stub`).

The class map (our design): a class stands for the BC class of its own name
when stbc.exe has one; `CLASS_MAP` names the BC class(es) of every other
engine class, or () for an engine-only class, which adds no surface and
inherits its base's. A class defined outside the engine (a test double, a
script's subclass) defaults to engine-only. An engine class in neither is a
TypeError at definition: a new App class must say what it stands for.

Classes with a catch-all __getattr__ of their own (CharacterClass's data
bag, SetClass's renderer stub; `has_own_catch_all`) get no stubs of their
own, and each stub they would inherit from a base is replaced, on the
class, by a deferral to their __getattr__: a base's stub must not shadow
the bag (our design; Task 4 turns the bags into per-name methods).

`verify` (end of App.py import) checks every TGObject subclass is mapped or
engine-only and that no stub shadows a real attribute later on its MRO (a
real method assigned to a base after a subclass got a stub of that name).
"""
from __future__ import annotations

import sys
from types import FunctionType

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
_DEFERRALS: dict[str, "_CatchAllDeferral"] = {}


def stub_for(name: str):
    """The one stub function for BC method `name` (cached: every class
    stubbing `name` holds this same object)."""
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
    stub.__name__ = stub.__qualname__ = name
    stub.__doc__ = ("BC's %s, not implemented: an explicit stub "
                    "(engine/core/app_surface.py) answering a truthy _Stub."
                    % name)
    stub._dauntless_app_stub = True
    return stub


class _CatchAllDeferral:
    """On a class with its own catch-all __getattr__, stands in for a stub
    the class would inherit: the name answers what that __getattr__ answers,
    exactly as before the base had a stub (our design; Task 4 removes it)."""
    __slots__ = ("name",)
    _dauntless_app_stub = True

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return type(obj).__getattr__(obj, self.name)


def _deferral_for(name: str) -> _CatchAllDeferral:
    d = _DEFERRALS.get(name)
    if d is None:
        d = _DEFERRALS[name] = _CatchAllDeferral(name)
    return d


def is_stub(attr) -> bool:
    """Is `attr` (a value from a class's __dict__) one of our marked stubs,
    i.e. NOT an implementation?"""
    t = type(attr)
    if t is FunctionType:
        return attr.__dict__.get("_dauntless_app_stub") is True
    return t is _CatchAllDeferral


def class_key(cls) -> str:
    return "%s:%s" % (cls.__module__, cls.__qualname__)


def bc_classes_of(cls) -> tuple:
    """The BC classes `cls` stands for: its CLASS_MAP entry, else its own
    name if BC has that class, else () for a class defined outside the
    engine (a test double or a script's subclass inherits its base's
    surface). An engine class with neither is a TypeError."""
    key = class_key(cls)
    got = CLASS_MAP.get(key)
    if got is not None:
        return got
    if cls.__name__ in SURFACE:
        return (cls.__name__,)
    mod = cls.__module__
    if mod == "App" or mod == "engine" or mod.startswith("engine."):
        raise TypeError(
            "app_surface: %s is an engine TGObject subclass that names no BC "
            "class: add it to CLASS_MAP in engine/core/app_surface.py (the BC "
            "class(es) it stands for, or () if it is engine-only)" % key)
    return ()


def has_own_catch_all(cls) -> bool:
    """Does `cls` answer missing names with a __getattr__ of its own (not
    TGObject's)?"""
    # Through sys.modules, not _ids: install(TGObject) runs from inside
    # ids' own import, before this module's bottom import binds _ids.
    tgobject = sys.modules["engine.core.ids"].TGObject
    for k in cls.__mro__:
        if "__getattr__" in k.__dict__:
            return k is not tgobject
    return False


def install(cls) -> None:
    """Put a stub on `cls` for every name of its BC surface nothing on its
    MRO has; on a class with its own catch-all, defer inherited stubs to it.
    Called from TGObject.__init_subclass__ (and once for TGObject)."""
    bcs = bc_classes_of(cls)
    if len(cls.__bases__) > 1:
        bad = _shadowed(cls)
        if bad:
            raise TypeError("app_surface: " + "; ".join(_describe(cls, *b) for b in bad))
    bag = has_own_catch_all(cls)
    if bcs and not bag:
        names = surface_of(bcs[0]) if len(bcs) == 1 else \
            frozenset().union(*(surface_of(b) for b in bcs))
        mro = cls.__mro__
        for name in sorted(names):
            for k in mro:
                if name in k.__dict__:
                    break
            else:
                type.__setattr__(cls, name, stub_for(name))
    if bag:
        _defer_inherited_stubs(cls)


def _defer_inherited_stubs(cls) -> None:
    own = cls.__dict__
    seen = set(own)
    for k in cls.__mro__[1:]:
        for name, attr in list(k.__dict__.items()):
            if name in seen:
                continue
            seen.add(name)
            if type(attr) is FunctionType and is_stub(attr):
                type.__setattr__(cls, name, _deferral_for(name))


def _shadowed(cls) -> list:
    """(name, stub owner, real owner) for every name whose first hit on
    `cls`'s MRO is a stub while a later entry has a real attribute."""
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
    out, stack = [_ids.TGObject], [_ids.TGObject]
    seen = {_ids.TGObject}
    while stack:
        for s in stack.pop().__subclasses__():
            if s not in seen:
                seen.add(s)
                out.append(s)
                stack.append(s)
    return out


def verify(classes=None) -> None:
    """Check every TGObject subclass (or `classes`) is mapped or engine-only
    and that no stub shadows a real attribute; raise RuntimeError naming
    every failure. Then drop ids.implements' cache."""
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
