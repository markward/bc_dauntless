"""The App getters that are C method descriptors (native App layer Stage 4a).

BC's SWIG layer bound each App method straight onto an Appc C function
(`new.instancemethod(Appc.X, None, Class)`), so an SDK call such as
`pShip.GetAI()` ran no Python frame. Stage 4 does the same for our App
classes: each entry here becomes, on its class, a real method descriptor
(`_dauntless_host.install_slot_getter`; native/src/host/method_getters.h)
whose call is exactly `PyObject_GetAttr(self, attr_name)` -- the Python body
`return self.<attr_name>` it replaces, with no frame and no bound-method
object. Spec docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-design.md.

Those Python bodies are deleted (Task 3): THIS table is where each getter is
defined, and its docstring lives here. `UtopiaModule.GetGameTime` is the
same binding for a body that read a global
(`_dauntless_host.install_global_call`): `g_kTimerManager.get_time()`, the
global looked up in App's namespace at call time, so a test that replaces
the manager or its method steers it as before. Stage 4b adds fixed-function
getters (`_fixed()`, `_dauntless_host.install_fixed_getter`): a descriptor
bound to one C function of its own (a store or row read, a computation),
named by a getter id (spec
docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md).

WHEN (our design; Task 3 ruling A): each defining module calls
`install(<Class>)` right after the class body (engine/core/ids.py,
engine/appc/{events,objects,ships,ai,timers}.py, App.py), so a getter exists
from the moment its class does. Engine modules build objects at import
(characters.py's `_NULL_MENU` registers a mirror row, calling GetObjID)
long before App.py finishes; a getter installed later would leave them a
`__getattr__` stub. This module imports no engine class and no App, so any
module can call `install` that early. `install_all()`, at the end of the
root App.py, installs nothing: it checks every table entry is the C
getter it names on its class (`_h.method_getter_target`: installed as that
class's method, reading the table's attribute) and raises if one is not,
then records INSTALLED.

It is an ordinary class attribute (our design; the Appc contract): a
subclass that defines the method keeps its own (SubtitleAction.GetObjID);
assigning `Class.M = f` replaces the descriptor in the class dict, and
`del Class.M` then removes the attribute, after which Python's MRO decides
what `M` is. Nothing puts the descriptor back except `install` again, which
only tests do. There is no switch, no fallback and no per-call gate
(SIG-235). Platform: a C method descriptor checks its receiver, so an
unbound call with an object that is not an instance (`TGObject.GetObjID(x)`)
raises TypeError, as BC's own instancemethod binding did; no caller makes
one.
"""
from __future__ import annotations

import sys

import _dauntless_host as _h

# (cls, method_name, what it reads) for every table entry, in table order,
# once install_all() has checked them: the attribute name for a slot getter,
# then "<global>.<method>()" for a global call, then "fixed:<getter_id>" for
# a fixed-function getter.
INSTALLED: tuple = ()


def _table() -> tuple:
    """The slot getters: ``(module, class qualname, method_name, attr_name,
    doc)``. Data only (no class is imported here). Each getter's docstring
    lives here, in `doc`."""
    return (
        ("engine.core.ids", "TGObject", "GetObjID", "_obj_id",
         "The object's engine-wide id (its key in the TGObject registry)."),
        ("engine.appc.events", "TGEvent", "GetEventType", "_event_type",
         "The event's ET_* type."),
        ("engine.appc.events", "TGEvent", "GetDestination", "_destination",
         "The handler object the event is sent to, or None (a broadcast)."),
        ("engine.appc.events", "TGEvent", "GetSource", "_source",
         "The object the event came from, or None."),
        # App.py's typed events (Int/String/Float). GetSource was a stub
        # until 2026-09-19 (App.py's comment above SetSource).
        ("App", "_TGTypedEvent", "GetEventType", "_event_type",
         "The event's ET_* type."),
        ("App", "_TGTypedEvent", "GetDestination", "_destination",
         "The handler object the event is sent to, or None."),
        ("App", "_TGTypedEvent", "GetSource", "_source",
         "The object the event came from, or None. "
         "MissionLib.ConditionChangedRedirect casts it to a TGCondition."),
        ("engine.appc.objects", "ObjectClass", "GetContainingSet",
         "_containing_set", "The SetClass the object is in, or None."),
        ("engine.appc.ships", "ShipClass", "GetAI", "_ai",
         "The ship's AI tree root, or None (the player, an AI-less ship)."),
        ("engine.appc.ships", "ShipClass", "GetShields", "_shield_subsystem",
         "SDK-facing alias of GetShieldSubsystem: pShip.GetShields() in "
         "mission scripts and SDK helpers."),
        ("engine.appc.ships", "ShipClass", "GetHull", "_hull",
         "The ship's hull subsystem, or None."),
        ("engine.appc.ships", "ShipClass", "GetCloakingSubsystem",
         "_cloaking_subsystem",
         "Return the ship's cloaking device, or None if it has none.\n"
         "SDK CloakShip.CheckCloak (Preprocessors.py:2111) and the\n"
         "FedAttack/NonFedAttack doctrines gate cloak usage on this being\n"
         "truthy; None keeps the non-cloak path active for ships with no\n"
         "CloakingSubsystemProperty in their hardpoint."),
        ("engine.appc.ships", "ShipClass", "GetTarget", "_target",
         "The ship's current target object, or None."),
        ("engine.appc.ai", "ArtificialIntelligence", "GetShip", "_ship",
         "The ship this AI node drives (the native AI tree calls it)."),
        ("engine.appc.timers", "TGTimerManager", "get_time", "_time",
         "The manager's clock, in seconds (game time for g_kTimerManager)."),
    )


def _global_calls() -> tuple:
    """The global-call getters: ``(module, class qualname, method_name,
    global_name, call_name, doc)``. The globals are the defining module's
    own namespace (the deleted body's ``__globals__``)."""
    return (
        ("App", "_UtopiaModule", "GetGameTime", "g_kTimerManager", "get_time",
         "Game time: App.g_kTimerManager.get_time(), the manager looked "
         "up at call time (239 SDK call sites)."),
    )


def _fixed() -> tuple:
    """The fixed-function getters (Stage 4b): ``(module, class qualname,
    method_name, getter_id, doc)``. `getter_id` names one C function in
    method_getters.cc's fixed table (kFixed): a getter whose body is C code
    of its own, a store or row read or a computation, rather than an
    attribute read (`_dauntless_host.install_fixed_getter`). Spec
    docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-design.md
    §2.1.

    The store getters (Task 2) read the object's transform-store slot,
    named by ``self._xform``, from the native store (always: the old
    PythonTransformStore branch is deleted, spec §2.3) and return a fresh
    TGPoint3 / TGMatrix3. A stale handle raises
    transform_store.StaleHandleError."""
    obj = ("engine.appc.objects", "ObjectClass")
    return (
        obj + ("GetWorldLocation", "ObjectClass.GetWorldLocation",
               "The object's world position, a fresh TGPoint3."),
        obj + ("GetTranslate", "ObjectClass.GetTranslate",
               "The object's position, a fresh TGPoint3 (the same store read "
               "as GetWorldLocation)."),
        obj + ("GetWorldForwardTG", "ObjectClass.GetWorldForwardTG",
               "World-forward = R · model_forward = column 1 of R.\n\n"
               "See CLAUDE.md ↦ \"Rotation matrix convention\" — "
               "column-vector is\nthe project-wide convention. Prefer this "
               "helper over reading\n`GetWorldRotation().GetCol(1)` at the "
               "call site."),
        obj + ("GetWorldBackwardTG", "ObjectClass.GetWorldBackwardTG",
               "World-backward: column 1 of R, negated. QuickBattle."
               "GenerateShips aligns new ships with it."),
        obj + ("GetWorldUpTG", "ObjectClass.GetWorldUpTG",
               "World-up: column 2 of R."),
        obj + ("GetWorldDownTG", "ObjectClass.GetWorldDownTG",
               "World-down: column 2 of R, negated."),
        obj + ("GetWorldRightTG", "ObjectClass.GetWorldRightTG",
               "World-right (starboard): column 0 of R."),
        obj + ("GetWorldLeftTG", "ObjectClass.GetWorldLeftTG",
               "World-left (port): column 0 of R, negated."),
        obj + ("GetWorldRotation", "ObjectClass.GetWorldRotation",
               "The object's world rotation R, a fresh TGMatrix3 (row-major, "
               "column-vector convention: col 0 right, 1 forward, 2 up)."),
        obj + ("GetRotation", "ObjectClass.GetRotation",
               "The object's rotation, a fresh TGMatrix3 (the same store read "
               "as GetWorldRotation)."),
    )


def _key(cls) -> tuple:
    return (cls.__module__, cls.__qualname__)


def install(cls) -> None:
    """Install `cls`'s table entries on it: called by its defining module
    right after the class body. Raises KeyError for a class the table does
    not name."""
    key = _key(cls)
    found = False
    for module, qualname, method_name, attr_name, doc in _table():
        if (module, qualname) == key:
            _h.install_slot_getter(cls, method_name, attr_name, doc)
            found = True
    for module, qualname, method_name, global_name, call_name, doc in \
            _global_calls():
        if (module, qualname) == key:
            # The module is mid-import, but already in sys.modules: its
            # namespace dict is the one the body would have had as globals.
            _h.install_global_call(cls, method_name,
                                   vars(sys.modules[cls.__module__]),
                                   global_name, call_name, doc)
            found = True
    for module, qualname, method_name, getter_id, doc in _fixed():
        if (module, qualname) == key:
            _h.install_fixed_getter(cls, method_name, getter_id, doc)
            found = True
    if not found:
        raise KeyError("c_getters.install: %s.%s has no table entry" % key)


def _class_of(module: str, qualname: str):
    obj = sys.modules[module]
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


def _not_installed(cls, method_name: str, reads: str):
    """None when `cls`'s own `method_name` is the C getter the table asks
    for: installed as (cls, method_name), reading `reads`. Else why not."""
    descr = vars(cls).get(method_name)
    kind = type(descr).__name__
    if kind != "method_descriptor":
        return kind
    target = _h.method_getter_target(descr)
    if target is None:
        return "not a C getter"
    owner, installed_as, got = target
    if owner is not cls or installed_as != method_name:
        return "installed as %s.%s" % (owner.__qualname__, installed_as)
    if got != reads:
        return "reads %s" % got
    return None


def install_all() -> None:
    """Check every table entry is the C getter it names on its class (each
    defining module installed its own): a method_descriptor installed as
    that class's method, reading the table's attribute (or calling its
    global, or bound to its fixed C function). Raise RuntimeError naming
    every one that is not. Then record INSTALLED."""
    global INSTALLED
    entries = [(m, q, meth, attr) for m, q, meth, attr, _doc in _table()]
    entries += [(m, q, meth, "%s.%s()" % (g, c))
                for m, q, meth, g, c, _doc in _global_calls()]
    entries += [(m, q, meth, "fixed:" + gid)
                for m, q, meth, gid, _doc in _fixed()]
    done, missing = [], []
    for module, qualname, method_name, reads in entries:
        try:
            cls = _class_of(module, qualname)
        except (KeyError, AttributeError):
            missing.append("%s.%s.%s (no such class)"
                           % (module, qualname, method_name))
            continue
        why = _not_installed(cls, method_name, reads)
        if why is not None:
            missing.append("%s.%s.%s (%s)"
                           % (module, qualname, method_name, why))
        done.append((cls, method_name, reads))
    if missing:
        raise RuntimeError(
            "c_getters: not installed as C method descriptors: %s (each "
            "defining module calls c_getters.install(<Class>) after the "
            "class body)" % ", ".join(missing))
    INSTALLED = tuple(done)
    # implements() caches per-class answers; drop any taken mid-import.
    from engine.core.ids import clear_implements_cache
    clear_implements_cache()
