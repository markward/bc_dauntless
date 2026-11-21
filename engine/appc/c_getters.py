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
engine/appc/{events,objects,ships,subsystems,ai,timers,time_slice,
particles}.py,
App.py), so a getter exists
from the moment its class does. Engine modules build objects at import
(characters.py's `_NULL_MENU` registers a mirror row, calling GetObjID)
long before App.py finishes; a getter installed later would leave them an
explicit BC stub. This module imports no engine class and no App, so any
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
        # TGTimerManager.get_time is a fixed getter since Stage 8a (_timers()).
        # Stage 7b Task 5 review M1: the native weapon_too_dangerous loop
        # calls it per torpedo; `_damage` is the torpedo row's (C read).
        ("engine.appc.projectiles", "Torpedo", "GetDamage", "_damage",
         "Payload damage. Read by `AI/Preprocessors.py:709` to total the\n"
         "damage already inbound on a target before deciding to add to it.\n\n"
         "Only reachable since torpedoes became set members (gaps #6/#7): "
         "that\nloop starts from `GetClassObjectList(App.CT_TORPEDO)`, which "
         "was\npermanently empty. Without this accessor the SDK would read a "
         "truthy\n`_Stub` and `fIncomingDamage + _Stub` would raise inside a "
         "preprocessor."),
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
    ) + _row_getters() + _death_getters() + _condition_getters() + \
        _computed_getters() + _event_bus() + _node_getters() + \
        _ai_condition_getters() + _set_getters() + \
        _child_getters() + _match_getters() + _torpedo_getters() + _timers() + \
        _time_slice() + _particles() + _debris_chunks()


def _torpedo_getters() -> tuple:
    """Torpedo.GetTargetID (native App layer Stage 7b Task 5 review M1): its
    deleted body in C (method_getters.cc's getters_rows.cc
    torpedo_get_target_id; frozen in tests/helpers/oracle_app_getters.py
    TORPEDO_GETTERS): `self._target_ship` (the torpedo row's ref, a C
    read), NULL_ID for None, else its GetObjID()."""
    torp = ("engine.appc.projectiles", "Torpedo")
    return (
        torp + ("GetTargetID", "Torpedo.GetTargetID",
                "Object id of the ship this torpedo is homing on, or "
                "`NULL_ID`.\n\n`AI/Preprocessors.py:707` compares this "
                "against its candidate target's\nid to decide which in-flight "
                "torpedoes already threaten it. A\ndumbfire torpedo has no "
                "target and answers NULL_ID (0), which matches\nno real "
                "object -- so it correctly contributes nothing to the "
                "estimate.\n\nWithout this, the comparison read a truthy "
                "`_Stub`, `_Stub == id` was\nalways False, and the estimate "
                "silently stayed 0.0 -- the failure being\ninvisible rather "
                "than loud is exactly why it survived."),
    )


def _set_getters() -> tuple:
    """SDK set iteration and lookup (native App layer Stage 7d Task 4;
    native/src/host/set_iteration.h; spec
    docs/superpowers/specs/2026-11-18-native-app-stage7d-set-membership-design.md
    section 2.4). A subclass's own method still wins (_NullSet.GetObject)."""
    sets = ("engine.appc.sets", "SetClass")
    return (
        sets + ("GetObject", "SetClass.GetObject",
                "The member under identifier `name`, or None: "
                "`self._objects.get(name)`\n(198 SDK call sites)."),
        sets + ("GetFirstObject", "SetClass.GetFirstObject",
                "The first member in slot order, or None for an empty set."),
        sets + ("GetNextObject", "SetClass.GetNextObject",
                "The member after the FIRST entry whose object's GetObjID() "
                "is `obj_id`,\nwrapping to the first; None for no match. "
                "LEAVING entries count (a\nremoval handler walks the entry "
                "being removed); an id-less member\nnever matches. With an "
                "exact int this is the set index's by_id lookup\n(O(log n)); "
                "any other argument runs SetClass._get_next_object_py,\nthe "
                "Python body (MissionLib.HideCharacters' walk-until-wrap)."),
    )


def _row_getters() -> tuple:
    """The row and dict getters (Stage 4b Task 3): each reads mirrored
    fields exactly as their descriptors do (the C++-owned `_velocity`,
    `_acceleration` and `_cloak_state` from the mirror row while it owns
    them, else the instance dict; the dict-backed `_radius`, `_scale` and
    `_cloaking_subsystem` from the dict; `_insystem_warp_transit`'s
    presence from the row since Stage 7c, the flight being kept) and
    computes what the deleted Python body computed."""
    obj = ("engine.appc.objects", "ObjectClass")
    phys = ("engine.appc.objects", "PhysicsObjectClass")
    ship = ("engine.appc.ships", "ShipClass")
    cloak = ("engine.appc.subsystems", "CloakingSubsystem")
    return (
        obj + ("GetRadius", "ObjectClass.GetRadius",
               "The radius as DRAWN: base x GetScale(), as BC's "
               "(CameraModes.md\ns3.1; the scaled-GetRadius audit). A "
               "non-positive or non-finite scale\ncounts as 1, the same guard "
               "as collisions.world_radius. Readers that\napply the scale "
               "themselves read GetBaseRadius()."),
        phys + ("GetVelocity", "PhysicsObjectClass.GetVelocity",
                "GetVelocity(space=DIRECTION_WORLD_SPACE): the velocity, a "
                "fresh TGPoint3 (`space` is accepted and not read)."),
        phys + ("GetVelocityTG", "PhysicsObjectClass.GetVelocityTG",
                "The velocity, a fresh TGPoint3."),
        phys + ("GetAccelerationTG", "PhysicsObjectClass.GetAccelerationTG",
                "World-space acceleration the ship's controller commanded on "
                "its last\nmotion tick: the motion law's own step / dt (Mark "
                "2026-11-06), recorded\nby ship_motion.step_vector_velocity -- "
                "the AI integrator and the\nplayer's helm both run it -- and "
                "zero (ship_motion._no_thrust) for a\ntick the law did not fly "
                "(immobile, warp flight, arriving, drifting).\nNot dv/dt: a "
                "direct velocity write (a warp drop-out, a dash stop, a\n"
                "scripted SetVelocity) gives no one-tick spike. Zero for an "
                "object\nnever stepped.\n\nBC returns the real acceleration, "
                "sideways components included while\nturning (stbc-oracle "
                "results_mac/probe_accel_gk.json: measured as dv/dt,\nup to "
                "~1.9 GU/s^2; while the law alone moves the ship its step IS "
                "that\ndv/dt). FireScript.PredictTargetLocation feeds it to\n"
                "GetPredictedPosition, so a turning target's predicted point "
                "swings off\nits current one and the AI's 10-degree torpedo "
                "window opens less often;\na constant zero made the AI fire "
                "21-32% more torpedoes than BC's.\nReturns a fresh vec so "
                "callers can mutate without leaking state."),
        ship + ("IsDoingInSystemWarp", "ShipClass.IsDoingInSystemWarp",
                "Whether the ship is mid in-system-warp (the SDK\n"
                "ShipClass.IsDoingInSystemWarp query). AvoidObstacles uses "
                "this to\nskip collision steering during a warp, because the "
                "warp check does\nits own clearance "
                "(Preprocessors.py:1692-1693).\n\nTrue while a transit "
                "recorded by InSystemWarp is still being\nadvanced by the "
                "integrator. The explicit ``_doing_in_system_warp``\nflag "
                "remains honoured for tests / future warp-VFX passes."),
        ship + ("IsCloaked", "ShipClass.IsCloaked",
                "1 if the ship's cloak has fully engaged, else 0. Ships with "
                "no\ncloaking subsystem are never cloaked. SDK "
                "ShipClass.IsCloaked.\n\nMust be a real 0/1, not a truthy "
                "_Stub: HelmMenuHandlers.\nShipIdentified gates "
                "hail-button creation on `not pShip.IsCloaked()`, so\na stub "
                "suppressed the Hail button for every non-cloaking "
                "ship/station —\ne.g. E1M2's \"Haven Facility\" never "
                "appeared. The cloak is asked\nthrough its own IsCloaked."),
        cloak + ("IsCloaked", "CloakingSubsystem.IsCloaked",
                 "1 when the cloak state is CLOAK_CLOAKED, else 0."),
    )


def _death_getters() -> tuple:
    """The death family (Stage 4b Task 4): `_dead`, `_dying` and
    `_life_time` are C++-owned (native_combat.OwnedScalar; the row while it
    owns them, else the instance dict), read exactly as their descriptors
    read them."""
    dmg = ("engine.appc.objects", "DamageableObject")
    return (
        dmg + ("IsDead", "DamageableObject.IsDead",
               "1 if the object is dead (SetDead), else 0."),
        dmg + ("IsDying", "DamageableObject.IsDying",
               "1 if the object is dying, else 0: `_dying` (the combat "
               "death path,\nship_death, sets it) or a life time below "
               "objects.DYING_THRESHOLD\n(BC derives IsDying from m_lifeTime "
               "< g_dyingThreshold; a finite\nSetLifeTime counts down to "
               "removal). The threshold is objects'\nglobal, read at call "
               "time; `_life_time` is not read when `_dying`\nis true."),
        dmg + ("GetLifeTime", "DamageableObject.GetLifeTime",
               "The life time countdown (BC m_lifeTime): LIFETIME_UNSET "
               "(1e30) until\nSetLifeTime; Effects.DeathExplosion reads it "
               "to size the explosion."),
    )


def _node_getters() -> tuple:
    """The AI node getters (native App layer Stage 5a Task 2; spec
    docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
    R4): each is its deleted body ``1 if self.<attr> else 0``, one generic
    attribute read and one truth test in C, no override check (the Appc
    contract). The frozen bodies are
    tests/helpers/oracle_app_getters.py's ``NODE_GETTERS``. ``IsActive``
    (``self._status == self.US_ACTIVE``) stays Python."""
    node = ("engine.appc.ai", "ArtificialIntelligence")
    return (
        node + ("IsInterruptable", "ArtificialIntelligence.IsInterruptable",
                "1 if the node is interruptable (SetInterruptable; default "
                "1), else 0.\nA PreprocessingAI over an ACTIVE contained "
                "node that is not\ninterruptable skips its preprocessor "
                "(AI/Compound/Defend.py,\nCallDamageAI.py set it); the "
                "native walk reads `_interruptable`\nfor that itself."),
        node + ("HasFocus", "ArtificialIntelligence.HasFocus",
                "1 if the node is on the active dispatch path (the walk "
                "sets the\nfocus latch on every node it reaches), else 0."),
        node + ("IsPaused", "ArtificialIntelligence.IsPaused",
                "1 if the node is paused (Pause / Unpause), else 0."),
    )


def _ai_condition_getters() -> tuple:
    """The AI condition's getter (native App layer Stage 9+10 Task B1; spec
    2026-11-19-native-app-stage9-10 §5.2 B-E1/E3): ``IsActive`` is its
    deleted body ``1 if self._active else 0``, `_active` being the row's
    owned bool (`cond_active`, which the native activation edges write), one
    read and one truth test in C, no override check (the Appc contract)."""
    return (
        ("engine.appc.ai", "TGCondition", "IsActive", "TGCondition.IsActive",
         "1 if the condition is active (SetActive; an AI tree activates "
         "its\nConditionalAI's conditions when the node becomes active in "
         "the tree;\na ConditionEventCreator when it observes one), else "
         "0.\nSDK callers guard on it: `if pCondition.IsActive():`."),
    )


def _child_getters() -> tuple:
    """The child-subsystem getters (Stage 7b Task 2; spec
    docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
    §3.3): `_children` is row-owned (an OwnedRefList), so an int argument
    is answered from the row's ids in C (the live members, in order); every
    other call (a name, None, no argument, a keyword, a row-less or stale
    object, a -2 member, a type whose `_children` is not the stock
    descriptor) runs the Python body, subsystems._num_child_subsystems_body
    / _child_subsystem_body, held at import (register_child_bodies)."""
    sub = ("engine.appc.subsystems", "ShipSubsystem")
    return (
        sub + ("GetNumChildSubsystems", "ShipSubsystem.GetNumChildSubsystems",
               "The number of child subsystems (a weapon system's banks or "
               "tubes, an\nengine's pods). SDK consumers iterate them via "
               "GetNumChildSubsystems +\nGetChildSubsystem(i) (E2M2 "
               "PrepMarauder, E5M2 CreateGeronimo)."),
        sub + ("GetChildSubsystem", "ShipSubsystem.GetChildSubsystem",
               "GetChildSubsystem(arg=None): the child at index `arg` (an "
               "int; None out\nof range), the first child named `arg` (a "
               "str; None if none), else\nNone."),
    )


def _match_getters() -> tuple:
    """The rating's App callbacks (Stage 11+12 Task E3; native/src/host/
    subsystem_match.h; spec 2026-11-20-native-app-stage11-12-design.md
    §8.1 E3): C methods with the deleted Python bodies' signatures. The
    CT -> class table is pushed by engine.appc.subsystem_types at import
    (`_h.subsystem_match_register`). The native target rating calls all
    four by attribute, so a subclass's or an instance's own is used."""
    sub = ("engine.appc.subsystems", "ShipSubsystem")
    ship = ("engine.appc.ships", "ShipClass")
    return (
        sub + ("GetCombinedConditionPercentage",
               "ShipSubsystem.GetCombinedConditionPercentage",
               "The condition percentage of this subsystem and its children: "
               "`self.GetConditionPercentage()` (asked by attribute; our "
               "ships' subsystems report their own, a weapon system's "
               "children being separate subsystems)."),
        ship + ("StartGetSubsystemMatch", "ShipClass.StartGetSubsystemMatch",
                "StartGetSubsystemMatch(match_type=None): an iterator over "
                "the ship's subsystems matching `match_type`, a CT_* tag "
                "(a snapshot of the twelve top-level slots, in slot order, "
                "that are instances of the class the tag selects: "
                "engine.appc.subsystem_types). A `None` or unknown filter "
                "gives an empty iterator, so SDK while-loops end cleanly. "
                "Pair with GetNextSubsystemMatch / EndGetSubsystemMatch."),
        ship + ("GetNextSubsystemMatch", "ShipClass.GetNextSubsystemMatch",
                "GetNextSubsystemMatch(iterator=None): the next subsystem of "
                "an iterator from StartGetSubsystemMatch, or None when it is "
                "spent (the SDK while-loop's end)."),
        ship + ("EndGetSubsystemMatch", "ShipClass.EndGetSubsystemMatch",
                "EndGetSubsystemMatch(iterator=None): a no-op, for symmetry "
                "with the SDK's native iterator API; returns None."),
    )


def register_child_bodies(num_body, child_body) -> None:
    """Hold engine/appc/subsystems.py's GetNumChildSubsystems /
    GetChildSubsystem bodies for the C getters' non-row calls (Stage 7b
    Task 2; our design, as register_property_template): taken right after
    the class body, so a later rebinding of the module names is not seen."""
    _h.children_register(num_body, child_body)


def _condition_getters() -> tuple:
    """The condition getters (Stage 4b Task 5): `_condition`,
    `_max_condition` and `_disabled_percentage` read as their OwnedScalar
    descriptors read them, `_property` from the dict, and the property's
    max asked as the deleted body asked it (`prop.GetMaxCondition()`, any
    Exception reading as none; a stock property's data bag read in C where
    that is the same answer)."""
    sub = ("engine.appc.subsystems", "ShipSubsystem")
    return (
        sub + ("GetMaxCondition", "ShipSubsystem.GetMaxCondition",
               "The max condition: the property template's MaxCondition "
               "when it is set\nand float() of it is > 0, else "
               "_max_condition. The property template\nis the "
               "authoritative max-condition, mirroring BC's C++ subsystems\n"
               "which delegate max to their property. This matters when a "
               "mission\nmutates the max AFTER load via the property -- "
               "e.g. E1M2 CreateDebris\ndoes pHull.GetProperty()."
               "SetMaxCondition(300) then SetCondition(300) to\npeg an "
               "asteroid at full health. Properties are SHARED templates "
               "(one\nper ship class), so per-ship current condition stays "
               "in _condition\nwhile the (per-class) max comes from here. "
               "Any Exception from the\nproperty's GetMaxCondition reads as "
               "no property max; a max float()\nrefuses raises."),
        sub + ("GetConditionPercentage",
               "ShipSubsystem.GetConditionPercentage",
               "The condition as a fraction of GetMaxCondition() (asked "
               "through the\nmethod: a subclass may override it), clamped "
               "to [0, 1]: a mission may\nset condition above the "
               "(possibly lowered) max; 100% is the ship's\nintended full "
               "health, never an overflowing bar. 0.0 when the max is\n"
               "<= 0."),
        sub + ("IsDisabled", "ShipSubsystem.IsDisabled",
               "SDK Preprocessors.py:823, 974 -- condition has fallen at or "
               "below\nDisabledPercentage x MaxCondition. Mirrors the same "
               "heuristic the\nrating loop applies via "
               "GetDisabledPercentage() / GetMaxCondition()\n/ "
               "GetCondition(); kept consistent so callers and raters "
               "agree.\nReads _max_condition, not the property max. 0 when "
               "_max_condition <= 0."),
    )


def _computed_getters() -> tuple:
    """The computed getter (Stage 4b Task 6): GetRelativePositionInfo, a
    METH_O C function doing what the deleted body did, step for step (the
    method calls, attribute reads, arithmetic, comparisons and the
    ``TGPoint3`` global of ships' namespace), in doubles where that is
    provably the same answer (``register_vector_templates``)."""
    ship = ("engine.appc.ships", "ShipClass")
    return (
        ship + ("GetRelativePositionInfo", "ShipClass.GetRelativePositionInfo",
                "Geometry of a world-space point relative to this ship.\n\n"
                "Returns (diff_vec, distance, unit_dir, angle_off_forward_rad)"
                "\nwhere diff_vec = target - ship_world_location,\n"
                "distance = |diff_vec|, unit_dir = diff_vec / distance\n"
                "(zero vec if distance ≈ 0), and angle_off_forward is the "
                "angle\nbetween unit_dir and the ship's world-forward "
                "(model-Y mapped\nthrough GetWorldRotation())."),
    )


def _event_bus() -> tuple:
    """The event bus's C methods (Stage 4d; native/src/host/event_bus.h):
    the instance handler chain (Task 2), AddEvent (Task 3) and handler
    registration (Task 4). Not
    getters: the same descriptor binding, for method bodies that are C
    (spec 4d R8). The frozen Python bodies are
    tests/helpers/event_bus_oracle.py's."""
    obj = ("engine.appc.events", "TGEventHandlerObject")
    wrapper = ("engine.appc.events", "TGPythonInstanceWrapper")
    mgr = ("engine.appc.events", "TGEventManager")
    remove = (
        "Remove a previously-added broadcast handler.\n\n"
        "Supports both `(eType, dest, qualified_name)` (func handler, legacy)\n"
        "and `(eType, wrapper, method_name[, target])` (method handler, new).\n"
        "Falls through to the func-handler list first; if not found there,\n"
        "tries the method-handler list. The object is compared by identity\n"
        "(`_Stub.__eq__` is type-based), the name with ==; the first match\n"
        "goes (native/src/host/event_bus.h).")
    call_next = (
        "Pass control to the next (older) handler in the chain currently\n"
        "dispatching on this object. No-op outside a dispatch -- SDK handlers\n"
        "call it defensively, and it's the chain terminator when the current\n"
        "handler is the oldest. The argument is not read.")
    return (
        obj + ("ProcessEvent", "TGEventHandlerObject.ProcessEvent",
               "Dispatch through this object's instance-handler chain, "
               "BC-faithfully.\n\n"
               "BC's handler chain is LIFO: the MOST-RECENTLY-registered "
               "handler runs\nfirst, and control passes to the next (older) "
               "handler ONLY when a\nhandler calls "
               "``pObject.CallNextHandler(pEvent)``. A handler that\nreturns "
               "without calling it STOPS the chain. This is load-bearing: on\n"
               "the Helm menu both HelmMenuHandlers.Hail (registered first, at "
               "bridge\nload) and E1M2.HailHandler (registered later, at "
               "mission init) handle\nET_HAIL. HailHandler runs first, "
               "handles \"Haven\"/\"Facility\", and\nreturns without "
               "CallNextHandler -- so the generic Hail \"no response\"\n"
               "never fires and the mission's Soams sequence runs cleanly. "
               "Running all\nhandlers forward (the old behaviour) let both "
               "fire, so hailing the\ncolony played \"no response\" and "
               "stepped on the mission dialogue.\n\n"
               "The walk is over a snapshot of the handler list; names are "
               "resolved\nat each hop (unresolvable ones skipped); handler "
               "exceptions propagate;\nevent._chain_passed records whether "
               "the walk ran past the oldest\nhandler (native/src/host/"
               "event_bus.h)."),
        obj + ("CallNextHandler", "TGEventHandlerObject.CallNextHandler",
               call_next),
        wrapper + ("ProcessEvent", "TGPythonInstanceWrapper.ProcessEvent",
                   "Dispatch a direct-to-wrapper event to the registered "
                   "method on\nthe wrapped Python instance. Overrides the "
                   "parent's qualified-\nfunction dispatch since this wrapper "
                   "uses instance methods."),
        # The wrapper's own: the same C function (it inherited the base
        # body), a no-op there in practice (its ProcessEvent pushes no frame).
        wrapper + ("CallNextHandler", "TGEventHandlerObject.CallNextHandler",
                   call_next),
        # Task 3: AddEvent and the dispatch it runs.
        mgr + (
            "AddEvent", "TGEventManager.AddEvent",
            "Dispatch `event` now, then release it from the id registry.\n\n"
            "BC deletes an event once it has been processed; nothing looks "
            "one up\nby id afterwards (no SDK script does, and the engine's "
            "id lookups\nare all for objects). Held in the registry, every "
            "event ever posted\nstayed alive with the objects it names as "
            "source and destination:\na 36-ship Quick Battle left ~7,000 "
            "events behind per battle, and\nthey kept its ships and "
            "ObjectGroups (with their handlers) alive.\nA holder that keeps "
            "the event (a TGTimer, a button) still has it and\ncan post it "
            "again; only the id lookup goes, as in dispatch_passes.\n\n"
            "The destination's ProcessEvent runs first, unguarded; then the "
            "func and\nmethod broadcasts over snapshots, oldest first, a "
            "failing one logged\nand the walk continued "
            "(native/src/host/event_bus.h)."),
        # Task 4: handler registration and removal.
        mgr + ("AddBroadcastPythonFuncHandler",
               "TGEventManager.AddBroadcastPythonFuncHandler",
               "Register a module-qualified broadcast handler.\n\n"
               "`extra[0]`, when present, is BC's destination FILTER: "
               "dispatch is\nrestricted to events whose destination IS that "
               "object (identity, not\nequality -- `_Stub.__eq__` is "
               "type-based, so == would match unrelated\nstubs). 10 SDK "
               "sites pass one, including\nBridge/PowerDisplay.py:337-341, "
               "whose tractor and cloak HUD handlers\nre-read state off "
               "`pEvent.GetDestination()` and therefore repaint the\nPLAYER's "
               "indicator from whatever ship the event names. Dropping the\n"
               "filter made every NPC's cloak/tractor repaint the player's "
               "HUD.\nMirrors AddBroadcastPythonMethodHandler, which has "
               "always filtered.\n\nThe filter is held weakly, as the method "
               "handlers' is: a handler\nfiltered on an object can never run "
               "once that object is gone, and BC\ndrops it with the object. "
               "PowerDisplay registers its HUD handlers\nfiltered on the "
               "player's subsystems, and Quick Battle recreates the\nplayer "
               "every battle, so each battle's old player stayed alive in\n"
               "these lists (native/src/host/event_bus.h)."),
        mgr + ("AddBroadcastPythonMethodHandler",
               "TGEventManager.AddBroadcastPythonMethodHandler",
               "Method-based broadcast handler. Mirrors "
               "AddBroadcastPythonFuncHandler\nbut dispatches "
               "`getattr(wrapper.GetPyWrapper(), method_name)(evt)`\ninstead "
               "of a module-qualified function. `target` (if given) "
               "restricts\ndispatch to events whose destination matches "
               "`target` by identity;\nNone matches all events of "
               "`event_type`.\n\nAn identical registration (same wrapper and "
               "target by identity, same\nmethod) is kept ONCE. SDK "
               "Conditions/ConditionInRange.SetObjects\nre-registers its "
               "handlers on every run -- from SetTarget and from its\nown "
               "GroupChanged handler, which re-registers GroupChanged itself "
               "-- so\nappending blindly doubled that handler per "
               "ET_OBJECT_GROUP_CHANGED.\nIdentity, not ==: `_Stub.__eq__` is "
               "type-based.\n\nConstant time: the duplicate check reads an "
               "index, never the list.\nSDK ConditionInRange.SetTarget "
               "registers a handler set per AI\nretarget, and walking every "
               "handler of the type per registration\n(thousands in a large "
               "Quick Battle) made each retarget cost\nmilliseconds -- "
               "several on one tick were the 25-30 ms gl.ai hitch.\nDead "
               "entries (owner or filter freed) never run; they are dropped "
               "at\ndispatch, as before, and here whenever the list has "
               "doubled since\nits last prune, so the list stays within twice "
               "its live size\n(native/src/host/event_bus.h)."),
        mgr + ("RemoveBroadcastHandler", "TGEventManager.RemoveBroadcastHandler",
               remove),
        mgr + ("RemoveBroadcastHandlerForInstance",
               "TGEventManager.RemoveBroadcastHandler", remove),
    ) + _event_tables()


def _time_slice() -> tuple:
    """The TimeSlice scheduler's C methods (native App layer Stage 8, Task
    8b.3; native/src/host/time_slice_bindings.h, over the Python-free core
    time_slice_table.h). Not getters: the same descriptor binding, for
    method bodies that are C. The frozen Python bodies they replaced (the
    oracle, retired at Stage 8.end) live on as tests/fixtures/
    time_slice_vectors.json.gz (spec
    docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-proximity-design.md
    §2.3, §3.2). Each process field lives in the process's ProcessRecord
    (`_process_record`); a process with none raises AttributeError."""
    proc = ("engine.appc.time_slice", "TimeSliceProcess")
    pmp = ("engine.appc.time_slice", "PythonMethodProcess")
    mgr = ("engine.appc.time_slice", "TimeSliceProcessManager")
    return (
        proc + ("SetPriority", "TimeSliceProcess.SetPriority",
                "Set the priority band: int(p) (lower runs first; NORMAL 2, "
                "LOW 3). Past int64 raises OverflowError."),
        proc + ("GetPriority", "TimeSliceProcess.GetPriority",
                "The priority band, an int."),
        proc + ("SetDelay", "TimeSliceProcess.SetDelay",
                "Set the delay: float(d) seconds. A spent one-shot is not "
                "re-armed\n(the next fire time is not touched)."),
        proc + ("GetDelay", "TimeSliceProcess.GetDelay",
                "The delay, a float in seconds."),
        proc + ("SetDelayUsesGameTime", "TimeSliceProcess.SetDelayUsesGameTime",
                "1 if int(v) else 0: run on the game clock (1) or the real "
                "clock (0)."),
        proc + ("GetDelayUsesGameTime", "TimeSliceProcess.GetDelayUsesGameTime",
                "1: the game clock; 0: the real clock."),
        proc + ("Update", "TimeSliceProcess.Update",
                "Update(dTimeAvailable=0.0): the default, a no-op. "
                "PythonMethodProcess and\nSDK subclasses override it; the "
                "manager dispatches every due\nprocess as "
                "proc.Update(proc._delay)."),
        pmp + ("Update", "PythonMethodProcess.Update",
               "Update(dTimeAvailable=0.0): getattr(instance, "
               "method_name)(dTimeAvailable).\n\nThe instance is "
               "`self._instance` (a weakref.ref is called; anything\nelse "
               "is used as is); nothing happens when it is None or "
               "`self._method_name`\nis empty. BC passes the process delay "
               "as the time-available budget\n(HelmMenuHandlers."
               "ProcessWrapper.ProcessFunc(self, dTimeAvailable))."),
        mgr + ("Add", "TimeSliceProcessManager.Add",
               "Register `proc` once. Constant time: the process's record "
               "carries its\nmanager's mark (serial, epoch), so nothing "
               "walks the table (SDK\nConditionIncomingTorps starts a "
               "process per instance per torpedo\nlaunch). Dead entries go "
               "at the next walk. A process with no record\nis a "
               "TypeError."),
        mgr + ("Remove", "TimeSliceProcessManager.Remove",
               "Drop every entry for `proc` and every dead entry; clear "
               "`proc`'s mark,\nwhichever manager set it. A process in the "
               "running tick's due list\nstill runs."),
        mgr + ("clear", "TimeSliceProcessManager.clear",
               "Forget every process. One that outlives this can be added "
               "again\n(its mark is from an older epoch); its next fire time "
               "is kept."),
        mgr + ("_live", "TimeSliceProcessManager._live",
               "Drop the dead entries; a new list of the live processes, in "
               "order.\nThe only way to read the queue."),
        mgr + ("count", "TimeSliceProcessManager.count",
               "How many live entries the table holds (dead ones dropped)."),
        mgr + ("tick", "TimeSliceProcessManager.tick",
               "tick(game_time, real_time): fire every due process in "
               "priority order.\n\nBC's rule, measured on the original "
               "(stbc-oracle sched probe): a\nprocess runs on the first "
               "frame whose time since its last run EXCEEDS\nits delay "
               "(by more than 1e-6), and its clock restarts at that run.\n"
               "The first tick that sees a process only schedules it. Due "
               "processes\nrun stable-sorted by priority; an Update that "
               "raises stops the tick\n(it is not restamped). Each Update "
               "runs under the \"delivery\" native\ncontext "
               "(native/src/host/time_slice_bindings.h)."),
    )


def _event_tables() -> tuple:
    """The handler tables' public calls (Stage 4d Task 5, spec R1): the
    tables are C++'s (native/src/host/event_bus.h), and every engine site and
    test reaches them only through these. Each is the in-place mutation of
    the old Python table it replaced; the listings return copies."""
    obj = ("engine.appc.events", "TGEventHandlerObject")
    wrapper = ("engine.appc.events", "TGPythonInstanceWrapper")
    mgr = ("engine.appc.events", "TGEventManager")
    return (
        obj + ("AddPythonFuncHandlerForInstance",
               "TGEventHandlerObject.AddPythonFuncHandlerForInstance",
               "Register `qualified_name` ('module.function') as this "
               "object's newest\nhandler of `event_type`: ProcessEvent's "
               "LIFO chain runs it first\n(native/src/host/event_bus.h)."),
        obj + ("RemoveHandlerForInstance",
               "TGEventHandlerObject.RemoveHandlerForInstance",
               "Remove the first handler of `event_type` named == "
               "`qualified_name`\n(none: nothing happens)."),
        obj + ("RemoveAllInstanceHandlers",
               "TGEventHandlerObject.RemoveAllInstanceHandlers",
               "Remove every instance handler of this object."),
        obj + ("AddOldestPythonFuncHandlerForInstance",
               "TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance",
               "Make `qualified_name` the OLDEST handler of `event_type` "
               "(the LIFO\nchain runs it last), moving an earlier "
               "registration of it there.\nThe engine's warp step sits at "
               "the bottom of the Warp button's chain\nthis way "
               "(engine/appc/warp_button.py)."),
        obj + ("GetInstanceHandlers",
               "TGEventHandlerObject.GetInstanceHandlers",
               "A new list of this object's handler names for `event_type`, "
               "oldest\nfirst ([] for none)."),
        obj + ("GetAllInstanceHandlers",
               "TGEventHandlerObject.GetAllInstanceHandlers",
               "A copy of this object's instance handlers: {event_type: "
               "[qualified\nname, ...]}, in registration order."),
        obj + ("GetDispatchDepth", "TGEventHandlerObject.GetDispatchDepth",
               "How many ProcessEvent dispatches are in flight on this "
               "object."),
        wrapper + ("AddPythonMethodHandlerForInstance",
                   "TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance",
                   "Register a self-targeted method handler. Used by SDK "
                   "conditions\nthat listen for events sent directly to the "
                   "wrapper (e.g. timer\nevents) rather than broadcast across "
                   "the bus."),
        wrapper + ("GetAllInstanceMethodHandlers",
                   "TGPythonInstanceWrapper.GetAllInstanceMethodHandlers",
                   "A copy of the wrapper's own method handlers: {event_type: "
                   "[method\nname, ...]}."),
        mgr + ("GetBroadcastHandlers", "TGEventManager.GetBroadcastHandlers",
               "A copy of the func broadcast handlers: {event_type: [(dest, "
               "qualified_name,\nfilter), ...]}, oldest first. `filter` is "
               "None, a weakref.ref to the\nfilter object, or the object "
               "itself when it cannot be weakly referenced."),
        mgr + ("GetBroadcastMethodHandlers",
               "TGEventManager.GetBroadcastMethodHandlers",
               "A copy of the method broadcast handlers: {event_type: "
               "[(wrapper,\nmethod_name, filter), ...]}, oldest first."),
        mgr + ("GetBroadcastMethodIndex",
               "TGEventManager.GetBroadcastMethodIndex",
               "The dedupe index of `event_type`'s method handlers, "
               "`(length, {key:\nentry}, length at last prune)` (a copy), or "
               "None. Tests and the\ndifferential only."),
        mgr + ("RemoveAllBroadcastHandlers",
               "TGEventManager.RemoveAllBroadcastHandlers",
               "RemoveAllBroadcastHandlers(*event_types, funcs=True, "
               "methods=True)\n\nWith no type, remove every broadcast "
               "handler; with types, those\ntypes' handlers. funcs=False / "
               "methods=False leaves that table alone."),
        mgr + ("RemoveBroadcastHandlersIf",
               "TGEventManager.RemoveBroadcastHandlersIf",
               "RemoveBroadcastHandlersIf(funcs=None, methods=None)\n\n"
               "Remove every func handler for which funcs(dest, "
               "qualified_name) is\ntrue and every method handler for which "
               "methods(wrapper, method_name)\nis true, in place (a dispatch "
               "in progress keeps its snapshot)."),
    )


def _timers() -> tuple:
    """The timers' C methods (native App layer Stage 8a; native/src/host/
    timer_bindings.h): a TGTimer's numbers in the native record its
    ``__init__`` stores as ``_trec``, and the manager's table
    (``_timer_table``) with its walk. Not getters: the same descriptor
    binding, for method bodies that are C (as _event_bus()). The frozen
    Python bodies they replaced (the oracle, retired at Stage 8.end) live on
    as tests/fixtures/timer_vectors.json.gz; spec
    docs/superpowers/specs/2026-11-18-native-app-stage8-timers-timeslice-
    proximity-design.md §3.1."""
    timer = ("engine.appc.timers", "TGTimer")
    mgr = ("engine.appc.timers", "TGTimerManager")
    coerce = ("\n\nThe value must be a real number (a float, int, Decimal, "
              "Fraction:\n__float__ or __index__); anything else, a str or "
              "bytes included,\nraises TypeError here (nothing is parsed).")
    return (
        timer + ("SetTimerStart", "TGTimer.SetTimerStart",
                 "When the timer first fires, in the manager's clock (it also "
                 "resets\nthe next fire to it; a finished timer stays "
                 "finished)." + coerce),
        timer + ("GetTimerStart", "TGTimer.GetTimerStart",
                 "SetTimerStart's value, a float."),
        timer + ("SetDelay", "TGTimer.SetDelay",
                 "The period between fires; <= 0 makes it a one-shot. "
                 "Several periods\nmissed in one tick give ONE fire." + coerce),
        timer + ("GetDelay", "TGTimer.GetDelay", "SetDelay's value, a float."),
        timer + ("SetDuration", "TGTimer.SetDuration",
                 "The manager's ABSOLUTE time at which a repeating timer "
                 "stops (not a\nlength from its start); <= 0: never." + coerce),
        timer + ("GetDuration", "TGTimer.GetDuration",
                 "SetDuration's value, a float."),
        mgr + ("AddTimer", "TGTimerManager.AddTimer",
               "Add `timer` (a TGTimer: TypeError otherwise) and return its "
               "object id.\nConditions/ConditionAttacked.py:105 keys its "
               "forgiveness timers on this\nreturn value and deletes them "
               "through DeleteTimer(id); a None return\nsilently disabled "
               "cancel. Re-adding a timer keeps its place in the\nwalk "
               "order."),
        mgr + ("RemoveTimer", "TGTimerManager.RemoveTimer",
               "Remove a timer, given as the TGTimer or its GetObjID() int "
               "(as real\nAppc's: Conditions/ConditionTimer.py:73, the only "
               "SDK call site, passes\nthe int; engine callers pass the "
               "object). Absent: nothing happens."),
        mgr + ("DeleteTimer", "TGTimerManager.DeleteTimer",
               "Remove the timer with object id `obj_id` (absent: nothing "
               "happens).\nAn int, or a float equal to one, names an id; "
               "None or any other\nhashable names none; an unhashable key "
               "raises TypeError."),
        mgr + ("tick", "TGTimerManager.tick",
               "Advance the clock by `delta`, then step every timer the "
               "manager held\nwhen the tick began, in insertion order: a "
               "due timer posts its event\n(self._event_manager.AddEvent, "
               "looked up per fire) and a finished one\nis removed. A timer "
               "removed by an earlier handler this tick is still\nstepped; "
               "one added waits for the next tick. A handler's exception\n"
               "stops the walk and propagates (native/src/host/"
               "timer_bindings.h)." + coerce.replace("The value", "`delta`")),
        mgr + ("get_time", "TGTimerManager.get_time",
               "The manager's clock, in seconds (game time for "
               "g_kTimerManager)."),
    )


def _debris_chunks() -> tuple:
    """The debris chunk's getters (native App layer Stage 11+12 Task C2;
    native/src/host/debris_chunks.h): a chunk is a record in the collision
    store, and DebrisChunk (engine/appc/debris_chunk.py) is a thin class
    whose surface -- the one collisions._resolve_body and every other
    reader of a body reads -- reads that record: the live row its
    ``_ckey`` names, else the last values it was released with
    (``_crow``). Each returns a fresh TGPoint3 / TGMatrix3 / float, where
    the deleted Python returned its own attribute objects.
    ``SetTranslateXYZ`` writes the record (``float()`` of each, as
    ``TGPoint3(float(x), ...)`` did). Spec
    docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2
    C2."""
    chunk = ("engine.appc.debris_chunk", "DebrisChunk")

    def row(name, doc):
        return chunk + (name, "DebrisChunk.%s" % name, doc)
    return (
        row("GetWorldLocation", "The PIECE's centre (world, its set's "
            "coordinates), a fresh TGPoint3."),
        row("GetTranslate", "The PIECE's centre, a fresh TGPoint3 (the same "
            "record read as GetWorldLocation)."),
        row("SetTranslateXYZ", "SetTranslateXYZ(x, y, z): move the piece's "
            "centre (the record)."),
        row("GetWorldRotation", "The chunk's world rotation, a fresh "
            "TGMatrix3 (row-major, column-vector convention)."),
        row("GetVelocity", "The chunk's velocity (GU/s), a fresh TGPoint3."),
        row("GetRadius", "The chunk's collision radius, already its world "
            "size in GU (collisions.world_radius does not scale it)."),
        row("GetMass", "The chunk's mass: the parent's, by its share of "
            "the parent's cells."),
        row("GetScale", "The RENDER scale of the parent's shared model (not "
            "a size factor)."),
        row("GetObjID", "The chunk's own id (far above any SDK ObjID band)."),
        row("GetContainingSet", "The set the piece's coordinates are "
            "expressed in: its parent's at severance, or None."),
    )


def _particles() -> tuple:
    """The particle controllers' C methods (native App layer Stage 9+10 Task
    D3; native/src/host/particle_records.h, over the Python-free core
    particle_core.h): the SDK setters, the key adders and the analytic
    lifecycle of AnimTSParticleController (and SparkParticleController's
    two), each writing or reading the native record its ``__init__`` stores
    as ``_prec``. Not getters: the same descriptor binding, for method
    bodies that are C. A number is converted with float() (int() for the
    texture cells) WHEN IT IS SET (our design: the copy at spawn), where the
    deleted Python stored the object and converted it when the feed read it.
    The tolerant ``__getattr__`` (any other ``Set*`` / ``Add*`` a no-op)
    stays Python. Spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-
    design.md §7.2 D3."""
    anim = ("engine.appc.particles", "AnimTSParticleController")
    spark = ("engine.appc.particles", "SparkParticleController")

    def row(owner, name, doc):
        return owner + (name, "%s.%s" % (owner[1], name), doc)
    return (
        row(anim, "AddColorKey", "AddColorKey(t, r, g, b): a colour key at "
            "normalised life t."),
        row(anim, "AddAlphaKey", "AddAlphaKey(t, a): an alpha key."),
        row(anim, "AddSizeKey", "AddSizeKey(t, s): a size key (GU)."),
        row(anim, "SetEmitVelocity", "The particles' launch speed."),
        row(anim, "SetAngleVariance", "The launch cone's spread, degrees."),
        row(anim, "SetEmitLife", "Each particle's life, seconds."),
        row(anim, "SetEmitLifeVariance", "The spread of the particle life."),
        row(anim, "SetEmitFrequency", "Seconds between emitted particles."),
        row(anim, "SetEffectLifeTime", "How long the effect emits (it is "
            "kept until its last particle\nhas died)."),
        row(anim, "SetInheritsVelocity", "Truthy: particles inherit the "
            "emitter's velocity (1.0), else 0.0."),
        row(anim, "SetDrawOldToNew", "Truthy: draw oldest first (1), else 0."),
        row(anim, "SetTextureCells", "SetTextureCells(cols, rows): the "
            "target texture as a sprite sheet\nof `cols` frames by `rows` "
            "variants (each at least 1)."),
        row(anim, "SetEmitFromObject", "The object (or bare point) to emit "
            "from. An object with a render\ninstance carries the emitter; "
            "one without leaves it at its last\nworld location (the wreck "
            "site); a point is the world anchor."),
        row(anim, "AttachEffect", "The node the effect hangs off: a set's "
            "effect root or an object's\nGetNode(), naming the set a "
            "world-space emitter is drawn in."),
        row(anim, "SetEmitPositionAndDirection", "SetEmitPositionAndDirection"
            "(pos, dir): the emit point and\ndirection (body frame on an "
            "attached emitter), copied; None: unset."),
        row(anim, "SetEmitRadius", "Particles are born within this sphere."),
        row(anim, "SetUpRandomVelocity", "SetUpRandomVelocity(cone, speed): "
            "a random launch velocity."),
        row(anim, "SetTargetAlphaBlendModes", "Any call selects the additive "
            "blend (the SDK only ever asks\nfor (0, 7))."),
        row(anim, "stop_emitting", "Stop emitting now (the effect lives on "
            "until its last particle)."),
        row(anim, "is_emitting", "Whether stop_emitting has not been called "
            "since the last start."),
        row(anim, "has_live_particles", "Whether any particle may still be "
            "alive: the emission's end\n(stop, effect life or a spark's "
            "duration) plus the longest particle\nlife is past the age."),
        row(anim, "_effective_stop_age", "When emission ends: the explicit "
            "stop, the effect life or a\nspark's duration, whichever is "
            "first."),
        row(spark, "SetDamping", "The sparks' velocity decay rate."),
        row(spark, "SetTailLength", "The sparks' streak length multiplier."),
    )


def register_vector_templates(point_cls, matrix_cls) -> None:
    """Hold TGPoint3's ``__init__`` / ``Length`` / ``x`` / ``y`` / ``z`` and
    TGMatrix3's ``GetCol`` / ``m01`` / ``m11`` / ``m21`` for
    GetRelativePositionInfo's C fast path (Stage 4b Task 6; our design, as
    ``register_property_template``): engine/appc/math.py calls this right
    after both class bodies, before anything could patch them. While a
    class still resolves them to exactly these (decided per type version)
    the getter reads points' slots as doubles; a later patch makes it take
    the body's own Python-level steps, which call the patch."""
    _h.relpos_register_vectors(point_cls, matrix_cls)


def register_property_template(cls) -> None:
    """Hold TGModelProperty's own `__getattr__` and `_field_value` for the
    condition getters (Stage 4b Task 5 review fix; our design): GetMaxCondition
    reads a stock property's data bag in C only while the property's type
    resolves both to exactly these, so they are taken here, right after the
    class body (engine/appc/properties.py), before anything could patch
    them. A later patch is then a per-type mismatch: the Python call."""
    _h.condition_register_property(cls)


def register_event_bus(events_globals: dict, wrapper_cls) -> None:
    """Hold engine/appc/events.py's namespace and `wrapper_cls`'s own
    ``GetPyWrapper`` / ``_owner_gone`` for the C AddEvent (Stage 4d Task 3;
    our design, as ``register_property_template``): the dispatch reads the
    bus's globals (``_freed_types``, ``_SWEEP_SMALL``, ``_release_id`` ...)
    from that namespace at each use, and runs those two methods' bodies
    inline only while a wrapper's type resolves them to exactly these
    (decided per type version; an override is called). events.py calls this
    right after the wrapper's class body."""
    _h.event_bus_register(events_globals, wrapper_cls)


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
