"""THE FROZEN ORACLE of the Stage 4b App getters (native App layer Stage 4b;
spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 and §3).

Copies, as they stood when Stage 4b deleted them, of the Python bodies that
are now C method descriptors (the generated method tables,
native/src/host/methods/<family>.def), with the module-level imports and helpers they read. For the 4b
differentials only: nothing in the engine reads this file. Each Stage 4b
task appends its own section below; a section is never edited afterwards,
except C runtime phase 2 Task 1: every field read goes through
tests/helpers/state_probe (today the same read), so the task that moves a
field repoints the probe and no body here changes.
"""
from __future__ import annotations

from tests.helpers import state_probe


# ── Task 2: the store getters (engine/appc/objects.py, ObjectClass) ─────────
# The imports and helpers objects.py had for them, verbatim.

from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.transform_store import (
    NativeTransformStore, StaleHandleError, get_store)

import _dauntless_host as _host_mod

# The raw native point builder; None on a stale build without it (the
# readers raise AttributeError then, _no_transform_point).
_transform_point = getattr(_host_mod, "transform_point", None)


def _no_transform_point():
    """A binary with the native store but without `transform_point` is stale:
    CLAUDE.md's contract is an AttributeError, never a StaleHandleError."""
    raise AttributeError(
        "module '_dauntless_host' has no attribute 'transform_point'")


def ObjectClass_GetTranslate(self) -> TGPoint3:
    store = get_store()
    if type(store) is NativeTransformStore:
        if _transform_point is None:
            _no_transform_point()
        xform = tuple(state_probe.read(self, "_xform"))
        try:
            return _transform_point(*xform)
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc
    x, y, z = store.get_position(*state_probe.read(self, "_xform"))
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldLocation(self) -> TGPoint3:
    store = get_store()
    if type(store) is NativeTransformStore:
        if _transform_point is None:
            _no_transform_point()
        xform = tuple(state_probe.read(self, "_xform"))
        try:
            return _transform_point(*xform)
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc
    x, y, z = store.get_position(*state_probe.read(self, "_xform"))
    return TGPoint3(x, y, z)


def ObjectClass_GetRotation(self) -> TGMatrix3:
    result = TGMatrix3()
    result.set_from_tuple(get_store().get_rotation(
        *state_probe.read(self, "_xform")))
    return result


def ObjectClass_GetWorldRotation(self) -> TGMatrix3:
    result = TGMatrix3()
    result.set_from_tuple(get_store().get_rotation(
        *state_probe.read(self, "_xform")))
    return result


def ObjectClass_GetWorldForwardTG(self) -> TGPoint3:
    """World-forward = R · model_forward = column 1 of R.

    See CLAUDE.md ↦ "Rotation matrix convention" — column-vector is
    the project-wide convention. Prefer this helper over reading
    `GetWorldRotation().GetCol(1)` at the call site.
    """
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 1)
    return TGPoint3(x, y, z)


# World-direction siblings of GetWorldForwardTG (column-vector convention:
# col0=right, col1=forward, col2=up). Without these, ObjectClass is a
# TGObject so the names fall through __getattr__ to a truthy _Stub —
# QuickBattle.GenerateShips does pShip.AlignToVectors(player.GetWorldBackwardTG(),
# player.GetWorldUpTG()), and stub "vectors" build a degenerate (zero-column)
# rotation that later crashes render interpolation.
def ObjectClass_GetWorldBackwardTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 1)
    return TGPoint3(-x, -y, -z)


def ObjectClass_GetWorldUpTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 2)
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldDownTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 2)
    return TGPoint3(-x, -y, -z)


def ObjectClass_GetWorldRightTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 0)
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldLeftTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(
        *state_probe.read(self, "_xform"), 0)
    return TGPoint3(-x, -y, -z)


#: The Task 2 getters: method name -> its frozen ObjectClass body.
STORE_GETTERS = {
    "GetWorldLocation": ObjectClass_GetWorldLocation,
    "GetTranslate": ObjectClass_GetTranslate,
    "GetWorldForwardTG": ObjectClass_GetWorldForwardTG,
    "GetWorldBackwardTG": ObjectClass_GetWorldBackwardTG,
    "GetWorldUpTG": ObjectClass_GetWorldUpTG,
    "GetWorldDownTG": ObjectClass_GetWorldDownTG,
    "GetWorldRightTG": ObjectClass_GetWorldRightTG,
    "GetWorldLeftTG": ObjectClass_GetWorldLeftTG,
    "GetWorldRotation": ObjectClass_GetWorldRotation,
    "GetRotation": ObjectClass_GetRotation,
}


# ── Task 3: the row and dict getters ────────────────────────────────────────
# engine/appc/objects.py (ObjectClass.GetRadius; PhysicsObjectClass
# GetVelocity / GetVelocityTG / GetAccelerationTG), engine/appc/ships.py
# (ShipClass.IsDoingInSystemWarp / IsCloaked) and engine/appc/subsystems.py
# (CloakingSubsystem.IsCloaked), verbatim, with the imports and helpers
# objects.py had for them. The method bodies are copied byte for byte; the
# `DIRECTION_WORLD_SPACE` default is PhysicsObjectClass's class constant.

import math


def _point_copy_stale(p):
    """A binary with the host module but without `point_copy` is stale:
    CLAUDE.md's contract is an AttributeError."""
    raise AttributeError(
        "module '_dauntless_host' has no attribute 'point_copy'")


_point_copy = getattr(_host_mod, "point_copy", _point_copy_stale)

DIRECTION_WORLD_SPACE = 1


def ObjectClass_GetRadius(self) -> float:
    """The radius as DRAWN: base x GetScale(), as BC's (CameraModes.md
    s3.1; the scaled-GetRadius audit). A non-positive or non-finite scale
    counts as 1, the same guard as collisions.world_radius. Readers that
    apply the scale themselves read GetBaseRadius()."""
    r = state_probe.read(self, "_radius")
    s = state_probe.read(self, "_scale")
    if s > 0.0 and math.isfinite(s):
        return r * s
    return r


def PhysicsObjectClass_GetVelocity(self, space: int = DIRECTION_WORLD_SPACE) -> TGPoint3:
    return _point_copy(state_probe.read(self, "_velocity"))


def PhysicsObjectClass_GetVelocityTG(self) -> TGPoint3:
    return _point_copy(state_probe.read(self, "_velocity"))


def PhysicsObjectClass_GetAccelerationTG(self) -> TGPoint3:
    """World-space acceleration the ship's controller commanded on its last
    motion tick: the motion law's own step / dt (Mark 2026-11-06), recorded
    by the motion law's step_vector_velocity -- the AI integrator and the
    player's helm both run it -- and zero (the law's _no_thrust) for a
    tick the law did not fly (immobile, warp flight, arriving, drifting).
    Not dv/dt: a direct velocity write (a warp drop-out, a dash stop, a
    scripted SetVelocity) gives no one-tick spike. Zero for an object
    never stepped.

    BC returns the real acceleration, sideways components included while
    turning (stbc-oracle results_mac/probe_accel_gk.json: measured as dv/dt,
    up to ~1.9 GU/s^2; while the law alone moves the ship its step IS that
    dv/dt). FireScript.PredictTargetLocation feeds it to
    GetPredictedPosition, so a turning target's predicted point swings off
    its current one and the AI's 10-degree torpedo window opens less often;
    a constant zero made the AI fire 21-32% more torpedoes than BC's.
    Returns a fresh vec so callers can mutate without leaking state."""
    a = state_probe.read(self, "_acceleration")
    if a is None:
        return TGPoint3(0.0, 0.0, 0.0)
    return TGPoint3(a[0], a[1], a[2])


def ShipClass_IsDoingInSystemWarp(self) -> int:
    """Whether the ship is mid in-system-warp (the SDK
    ShipClass.IsDoingInSystemWarp query). AvoidObstacles uses this to
    skip collision steering during a warp, because the warp check does
    its own clearance (Preprocessors.py:1692-1693).

    True while a transit recorded by InSystemWarp is still being
    advanced by the integrator. The explicit ``_doing_in_system_warp``
    flag remains honoured for tests / future warp-VFX passes."""
    if state_probe.read(self, "_insystem_warp_transit") is not None:
        return 1
    return 1 if state_probe.read(self, "_doing_in_system_warp", False) \
        else 0


def ShipClass_IsCloaked(self) -> int:
    """1 if the ship's cloak has fully engaged, else 0. Ships with no
    cloaking subsystem are never cloaked. SDK ShipClass.IsCloaked.

    Must be a real 0/1, not a truthy __getattr__ _Stub: HelmMenuHandlers.
    ShipIdentified gates hail-button creation on `not pShip.IsCloaked()`, so
    a stub suppressed the Hail button for every non-cloaking ship/station —
    e.g. E1M2's "Haven Facility" never appeared."""
    cloak = state_probe.read(self, "_cloaking_subsystem")
    # C runtime phase 2 Task 9 (re-anchored): a CloakingSubsystem is asked
    # through its C function, never an override; anything else by method.
    from engine.appc.subsystems import CloakingSubsystem
    if isinstance(cloak, CloakingSubsystem):
        import _dauntless_host as _h
        return 1 if _h.method_table_call(dict(_h.method_table(
            "CloakingSubsystem"))["IsCloaked"], cloak) else 0
    return 1 if (cloak is not None and cloak.IsCloaked()) else 0


def CloakingSubsystem_IsCloaked(self) -> int:
    return 1 if (state_probe.read(self, "_cloak_state")
                 == self.CLOAK_CLOAKED) else 0


#: The Task 3 getters: (class name, method name) -> its frozen body.
ROW_GETTERS = {
    ("ObjectClass", "GetRadius"): ObjectClass_GetRadius,
    ("PhysicsObjectClass", "GetVelocity"): PhysicsObjectClass_GetVelocity,
    ("PhysicsObjectClass", "GetVelocityTG"): PhysicsObjectClass_GetVelocityTG,
    ("PhysicsObjectClass", "GetAccelerationTG"):
        PhysicsObjectClass_GetAccelerationTG,
    ("ShipClass", "IsDoingInSystemWarp"): ShipClass_IsDoingInSystemWarp,
    ("ShipClass", "IsCloaked"): ShipClass_IsCloaked,
    ("CloakingSubsystem", "IsCloaked"): CloakingSubsystem_IsCloaked,
}


# ── Task 4: the death family (engine/appc/objects.py, DamageableObject) ─────
# The three bodies, verbatim, and the module constant IsDying read
# (objects.DYING_THRESHOLD, a global looked up at call time: a test that
# patches objects' copy patches this one too).

DYING_THRESHOLD = 1.0e6


def DamageableObject_IsDying(self) -> int:
    # Faithful: BC derives IsDying from m_lifeTime < g_dyingThreshold. The
    # combat death path (ship_death) also sets _dying directly; OR them so
    # one IsDying signal serves both drivers.
    return 1 if (state_probe.read(self, "_dying")
                 or state_probe.read(self, "_life_time") < DYING_THRESHOLD) \
        else 0


def DamageableObject_GetLifeTime(self) -> float:
    return state_probe.read(self, "_life_time")


def DamageableObject_IsDead(self) -> int:
    return 1 if state_probe.read(self, "_dead") else 0


#: The Task 4 getters: method name -> its frozen DamageableObject body.
DEATH_GETTERS = {
    "IsDead": DamageableObject_IsDead,
    "IsDying": DamageableObject_IsDying,
    "GetLifeTime": DamageableObject_GetLifeTime,
}


# ── Task 5: the condition getters (engine/appc/subsystems.py, ShipSubsystem) ─
# The three bodies, verbatim. GetConditionPercentage asks `self.GetMaxCondition()`
# through the method (on an engine subsystem, the C getter; a subclass may
# override it). WeaponSystem.IsDisabled stays a Python override and is not here.

def ShipSubsystem_GetMaxCondition(self) -> float:
    # The property template is the authoritative max-condition, mirroring
    # BC's C++ subsystems which delegate max to their property. This matters
    # when a mission mutates the max AFTER load via the property — e.g. E1M2
    # CreateDebris does pHull.GetProperty().SetMaxCondition(300) then
    # SetCondition(300) to peg an asteroid at full health. Properties are
    # SHARED templates (one per ship class), so per-ship current condition
    # stays in self._condition while the (per-class) max comes from here.
    prop = state_probe.read(self, "_property")
    if prop is not None:
        try:
            pm = _property_max(prop)
        except Exception:
            pm = None
        if pm is not None and float(pm) > 0.0:
            return float(pm)
    return state_probe.read(self, "_max_condition")


def _property_max(prop):
    """`prop.GetMaxCondition()` as native code asks it (C runtime phase 2
    Task 7; re-anchored here, the rest of the body stays the frozen Python):
    a property template's value is its own C function's -- the data bag's
    exact value, never a patch or override (programme spec §3.2) -- read
    through the bag's C getter held at import; any other object (a test
    double) by attribute."""
    from engine.appc.properties import TGModelProperty
    if isinstance(prop, TGModelProperty):
        return _BAG_GETATTR(prop, "GetMaxCondition")()
    return prop.GetMaxCondition()


def _bag_getattr():
    from engine.appc.properties import TGModelProperty
    return vars(TGModelProperty)["__getattr__"]


#: The property data bag's C __getattr__, as installed (held before any
#: test patches the class).
_BAG_GETATTR = _bag_getattr()


def ShipSubsystem_GetConditionPercentage(self) -> float:
    # C runtime phase 2 Task 9: native code calls GetMaxCondition's C
    # function, never a patch or a subclass override (re-anchored here: the
    # call is C against C, the rest of the body the frozen Python).
    import _dauntless_host as _h
    mx = _h.method_table_call(
        dict(_h.method_table("ShipSubsystem"))["GetMaxCondition"], self)
    if mx <= 0:
        return 0.0
    # Clamp: a mission may set condition above the (possibly lowered) max;
    # 100% is the ship's intended full health, never an overflowing bar.
    return max(0.0, min(1.0, state_probe.read(self, "_condition") / mx))


def ShipSubsystem_IsDisabled(self) -> int:
    """SDK Preprocessors.py:823, 974 — condition has fallen at or below
    DisabledPercentage × MaxCondition. Mirrors the same heuristic the
    rating loop applies via GetDisabledPercentage() / GetMaxCondition()
    / GetCondition(); kept consistent so callers and raters agree."""
    if state_probe.read(self, "_max_condition") <= 0.0:
        return 0
    threshold = (state_probe.read(self, "_disabled_percentage")
                 * state_probe.read(self, "_max_condition"))
    return 1 if state_probe.read(self, "_condition") <= threshold else 0


#: The Task 5 getters: method name -> its frozen ShipSubsystem body.
CONDITION_GETTERS = {
    "GetMaxCondition": ShipSubsystem_GetMaxCondition,
    "GetConditionPercentage": ShipSubsystem_GetConditionPercentage,
    "IsDisabled": ShipSubsystem_IsDisabled,
}


# ── Task 6: GetRelativePositionInfo (engine/appc/ships.py, ShipClass) ────────
# The body, verbatim. Its `TGPoint3` is a global looked up at call time (in
# ships.py, ships' own import of engine.appc.math.TGPoint3; here, this
# module's, the same class): a test that rebinds ships' copy rebinds this one
# too. It asks `self.GetWorldLocation()` and `self.GetWorldRotation()`
# through the method (on an engine object, the Task 2 C getters).

def ShipClass_GetRelativePositionInfo(self, target_vec):
    """Geometry of a world-space point relative to this ship.

    Returns (diff_vec, distance, unit_dir, angle_off_forward_rad)
    where diff_vec = target - ship_world_location,
    distance = |diff_vec|, unit_dir = diff_vec / distance
    (zero vec if distance ≈ 0), and angle_off_forward is the angle
    between unit_dir and the ship's world-forward (model-Y mapped
    through GetWorldRotation()).
    """
    import math as _math
    loc = self.GetWorldLocation()
    diff = TGPoint3(
        target_vec.x - loc.x,
        target_vec.y - loc.y,
        target_vec.z - loc.z,
    )
    distance = diff.Length()
    if distance < 1e-9:
        return diff, 0.0, TGPoint3(0.0, 0.0, 0.0), 0.0
    unit = TGPoint3(diff.x / distance, diff.y / distance, diff.z / distance)
    # World-forward = R · model_forward = column 1 of R; see
    # CLAUDE.md ↦ "Rotation matrix convention".
    forward = self.GetWorldRotation().GetCol(1)
    # Clamp to acos domain to guard against FP drift outside [-1, 1].
    cos_a = unit.x * forward.x + unit.y * forward.y + unit.z * forward.z
    if cos_a > 1.0: cos_a = 1.0
    elif cos_a < -1.0: cos_a = -1.0
    angle = _math.acos(cos_a)
    return diff, distance, unit, angle


# ── Stage 5a Task 2: the node getters (engine/appc/ai.py, ArtificialIntelligence)
# The three bodies, verbatim (spec docs/superpowers/specs/2026-11-16-native-
# app-stage5a-walk-glue-design.md R4). IsActive (`self._status ==
# self.US_ACTIVE`) is not a truth-of-attribute body and stays Python.

def ArtificialIntelligence_HasFocus(self) -> int:
    return 1 if state_probe.read(self, "_has_focus") else 0
def ArtificialIntelligence_IsPaused(self) -> int:
    return 1 if state_probe.read(self, "_paused") else 0
def ArtificialIntelligence_IsInterruptable(self) -> int:
    return 1 if state_probe.read(self, "_interruptable") else 0


#: The Stage 5a node getters: method name -> its frozen ArtificialIntelligence body.
NODE_GETTERS = {
    "IsInterruptable": ArtificialIntelligence_IsInterruptable,
    "HasFocus": ArtificialIntelligence_HasFocus,
    "IsPaused": ArtificialIntelligence_IsPaused,
}


# ── Stage 7b Task 5 review M1: the torpedo getters (engine/appc/projectiles.py,
# Torpedo). The two bodies, verbatim, as they stood when they became C method
# descriptors (GetDamage a slot getter, GetTargetID a fixed getter).

def Torpedo_GetDamage(self) -> float:
    return state_probe.read(self, "_damage")


def Torpedo_GetTargetID(self) -> int:
    target = state_probe.read(self, "_target_ship")
    if target is None:
        import App
        return App.NULL_ID
    return target.GetObjID()


#: The Stage 7b torpedo getters: method name -> its frozen Torpedo body.
TORPEDO_GETTERS = {
    "GetDamage": Torpedo_GetDamage,
    "GetTargetID": Torpedo_GetTargetID,
}
