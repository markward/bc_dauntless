"""What the C runtime phase 2 contract recorders share (phase 2, Task 2;
plan docs/superpowers/plans/2026-11-21-c-runtime-phase2-native-objects.md):
the value encoding, the BC getter surface per class, the call recorder and
the event spy.

The contracts pin BEHAVIOUR through the App surface (the names the SDK's
App.py binds) and the events and effects it produces, never a private
field: phase 2 moves those fields into C++ members. A value with no App
getter is read through tests/helpers/state_probe.read (its REGISTRY is the
one place a later task repoints).

* :func:`enc` -- one canonical JSON value per answer: floats by
  ``float.hex()``, points ``["pt", x, y, z]``, colours ``["rgba", ...]``,
  a labelled object by its label, else by its SDK name (``["named",
  GetName()]``, a torpedo ammo type ``["ammo", GetAmmoName()]``), TGObject's
  catch-all stub ``["stub"]``; never ``id()`` and never a type name (an
  object with neither label nor name encodes as ``"<Type>"``, which every
  completeness test rejects).
* :data:`SURFACE` -- per BC class, its no-argument (or per-face / per-slot)
  getters, read off the SDK's App.py (``Appc.<Class>_<Name>``); :data:`BC_CHAIN`
  maps each of OUR leaf classes to the BC classes whose getters it answers
  (ours do not derive like BC's: our PhaserBank is a WeaponSystem).
* :func:`answers` -- every getter of an object's chain, called through the
  instance as the SDK calls it (a stub answer is behaviour too), each
  answer or ``["raise", <exception type>]``.
* :class:`Events` -- every ``g_kEventManager.AddEvent`` post (type, source,
  destination by label), the spy the Stage 11+12 recorders use.

A TEST helper. Our design.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv

FACES = tuple(range(6))


def public(obj, name, *default):
    """``getattr(obj, name[, default])`` for a PUBLIC name only (asserted):
    the one dynamic attribute read of the phase 2 recorders, so the state
    probe's guard (tests/unit/test_state_probe.py) still proves they read
    no private field but through tests/helpers/state_probe."""
    assert not name.startswith("_"), name
    return getattr(obj, name, *default)
SLOTS = tuple(range(4))

#: BC getters by BC class (SDK App.py, ``Appc.<Class>_<Name>``): ``name``
#: (no argument) or ``(name, args)`` for each argument tuple asked.
_F = [("GetCurShields", (f,)) for f in FACES] + \
    [("GetMaxShields", (f,)) for f in FACES] + \
    [("GetShieldChargePerSecond", (f,)) for f in FACES] + \
    [("GetSingleShieldPercentage", (f,)) for f in FACES] + \
    [("IsShieldBreached", (f,)) for f in FACES] + \
    [("IsShieldDamaged", (f,)) for f in FACES] + \
    [("GetOppositeShield", (f,)) for f in FACES]

SURFACE = {
    "ShipSubsystem": (
        "GetName", "GetDisplayName", "GetCondition", "GetMaxCondition",
        "GetConditionPercentage", "GetCombinedConditionPercentage",
        "GetDisabledPercentage", "GetRadius", "GetRepairComplexity",
        "GetRepairPointsNeeded", "GetPosition", "GetPositionTG",
        "GetWorldLocation", "GetNumChildSubsystems", "IsCritical",
        "IsDisabled", "IsInvincible", "IsTargetable",
        "HasTargetableChildSubsystem", "GetParentShip", "GetParentSubsystem",
        "GetProperty", "IsDestroyed", "IsDamaged"),
    "PoweredSubsystem": (
        "GetNormalPowerPercentage", "GetNormalPowerWanted",
        "GetPowerPercentage", "GetPowerPercentageWanted", "GetPowerReceived",
        "GetPowerWanted", "IsOn"),
    "ShieldClass": tuple(_F) + (
        "GetNumShields", "GetShieldPercentage", "GetShieldGlowColor",
        "GetShieldGlowDecay", "IsAnyShieldBreached"),
    "PowerSubsystem": (
        "GetAvailablePower", "GetBackupBatteryLimit", "GetBackupBatteryPower",
        "GetBackupConduitCapacity", "GetMainBatteryLimit",
        "GetMainBatteryPower", "GetMainConduitCapacity",
        "GetMaxMainConduitCapacity", "GetPowerDispensed", "GetPowerOutput",
        "GetPowerWanted"),
    "SensorSubsystem": (
        "GetBaseSensorRange", "GetIdentificationTime", "GetNumProbes",
        "GetSensorRange"),
    "ImpulseEngineSubsystem": (
        "GetCurMaxAccel", "GetCurMaxAngularAccel", "GetCurMaxAngularVelocity",
        "GetCurMaxSpeed", "GetMaxAccel", "GetMaxAngularAccel",
        "GetMaxAngularVelocity", "GetMaxSpeed", "GetTractorBeamSystem"),
    "WarpEngineSubsystem": (
        "GetWarpEffectTime", "GetWarpSpeed", "GetWarpState"),
    "CloakingSubsystem": (
        "GetCloakTime", "GetShieldDelay", "IsCloaked", "IsCloaking",
        "IsDecloaking", "IsTryingToCloak"),
    "RepairSubsystem": (),
    "WeaponSystem": (
        "GetFiringChainMode", "GetGroupFireMode", "GetLastGroupFired",
        "GetLastWeaponFired", "GetNumFiringChains", "GetNumWeapons",
        "IsFiring", "IsSingleFire", "IsTryingToFire", "ShouldBeAimed"),
    "PhaserSystem": ("GetPowerLevel",),
    "TorpedoSystem": (
        "GetCurrentAmmoTypeNumber", "GetNumAmmoTypes", "GetNumReady",
        "GetCurrentAmmoType") + tuple(
            ("GetNumAvailableTorpsToType", (s,)) for s in SLOTS) + tuple(
            ("GetAmmoType", (s,)) for s in SLOTS),
    "TractorBeamSystem": ("GetMode",),
    "Weapon": (
        "GetDamageRadiusFactor", "GetOverallConditionPercentage",
        "GetTargetID", "IsDumbFire", "IsFiring") + tuple(
            ("IsMemberOfGroup", (g,)) for g in range(5)),
    "EnergyWeapon": (
        "GetChargeLevel", "GetChargePercentage", "GetFireLoopSound",
        "GetFireSound", "GetFireStartSound", "GetMaxCharge", "GetMaxDamage",
        "GetMaxDamageDistance", "GetMinFiringCharge",
        "GetNormalDischargeRate", "GetPowerSetting", "GetRechargeRate"),
    "PhaserBank": (
        "GetArcHeightAngleMax", "GetArcHeightAngleMin", "GetArcHeightAngles",
        "GetArcWidthAngleMax", "GetArcWidthAngleMin", "GetArcWidthAngles",
        "GetLength", "GetMaxPhaserRange", "GetOrientationForward",
        "GetOrientationRight", "GetOrientationUp", "GetPhaserTextureEnd",
        "GetPhaserTextureStart", "GetPhaserWidth", "GetWidth"),
    "PulseWeapon": (
        "GetArcHeightAngleMax", "GetArcHeightAngleMin", "GetArcHeightAngles",
        "GetArcWidthAngleMax", "GetArcWidthAngleMin", "GetArcWidthAngles",
        "GetCooldownTime", "GetDamageScale", "GetLastFireTime",
        "GetLaunchSpeed"),
    "TorpedoTube": (
        "GetDirection", "GetImmediateDelay", "GetLastFireTime", "GetMaxReady",
        "GetNumReady", "GetReloadDelay", "GetRight", "IsSkewFire"),
    "TorpedoAmmoType": (
        "GetAmmoName", "GetLaunchSound", "GetLaunchSpeed", "GetMaxTorpedoes",
        "GetPowerCost", "GetTorpedoScript"),
    "Torpedo": (
        "GetDamage", "GetDamageRadiusFactor", "GetGuidanceLifeTime",
        "GetLaunchSound", "GetLaunchSpeed", "GetLifetime",
        "GetMaxAngularAccel", "GetMaxLifetime", "GetModuleName", "GetParentID",
        "GetTargetID", "GetTargetOffset", "GetVelocityTG", "GetWorldLocation",
        "GetName", "IsDead"),
    # OURS (NOT BC surface): the weapon's own copies of its property's beam
    # visuals, icons and placement that ShipSubsystem.SetProperty writes
    # (engine/appc/subsystems.py, the SetProperty copy), read back through
    # our public getters on the weapon (the renderer and HUD read them).
    "OursWeaponCopies": (
        "GetOuterShellColor", "GetInnerShellColor", "GetOuterCoreColor",
        "GetInnerCoreColor", "GetTextureName", "GetNumSides",
        "GetTaperRadius", "GetTaperRatio", "GetTaperMinLength",
        "GetTaperMaxLength", "GetPerimeterTile", "GetTextureSpeed",
        "GetIconNum", "GetIconPositionX", "GetIconPositionY",
        "IsIconAboveShip", "GetIndicatorIconNum",
        "GetIndicatorIconPositionX", "GetIndicatorIconPositionY",
        "GetPosition2D", "GetMainRadius", "GetCoreScale",
        "GetLengthTextureTilePerUnit", "GetPhaserWidth", "GetDirection",
        "GetRight", "GetUp"),
    # A ship or rock's own answers (ObjectClass .. ShipClass; the rock
    # contract's flags and the damage contracts' bodies).
    "Ship": (
        "GetName", "GetRadius", "GetBaseRadius", "GetScale", "GetMass",
        "GetGenus", "GetSpecies", "IsTargetable", "IsScannable",
        "IsHailable", "GetWorldLocation", "GetWorldRotation",
        "GetVelocityTG", "GetAngularVelocityTG", "GetAI", "IsDying",
        "IsDead", "GetLifeTime", "GetSplashDamage", "GetSplashDamageRadius",
        "IsImmobile", "IsStationary", "GetContainingSet", "IsHidden"),
    # Ours (a severed hull piece, engine/appc/debris_chunk.py; its getters
    # are C methods over the chunk record, method_getters.cc).
    "DebrisChunk": (
        "GetWorldLocation", "GetTranslate", "GetWorldRotation", "GetVelocity",
        "GetRadius", "GetMass", "GetScale", "GetContainingSet", "IsImmobile",
        "GetHull"),
    # Properties (SDK App.py ``Appc.<Class>Property_<Name>``).
    "TGModelProperty": ("GetName",),
    "PositionOrientationProperty": (
        "GetForward", "GetPosition", "GetRight", "GetUp"),
    "ObjectEmitterProperty": ("GetEmittedObjectType",),
    "BlinkingLightProperty": (
        "GetColor", "GetDuration", "GetPeriod", "GetRadius",
        "GetTextureName"),
    "SubsystemProperty": (
        "GetDisabledPercentage", "GetMaxCondition", "GetPosition",
        "GetPosition2D", "GetPositionTG", "GetRadius", "GetRepairComplexity",
        "IsCritical", "IsPrimary", "IsTargetable"),
    "PoweredSubsystemProperty": ("GetNormalPowerPerSecond",),
    "PowerProperty": (
        "GetBackupBatteryLimit", "GetBackupConduitCapacity",
        "GetMainBatteryLimit", "GetMainConduitCapacity", "GetPowerOutput"),
    "RepairSubsystemProperty": ("GetMaxRepairPoints", "GetNumRepairTeams"),
    "SensorProperty": ("GetBaseSensorRange", "GetMaxProbes"),
    "ShieldProperty": tuple(
        ("GetMaxShields", (f,)) for f in FACES) + tuple(
        ("GetShieldChargePerSecond", (f,)) for f in FACES) + (
        "GetShieldGlowColor", "GetShieldGlowDecay"),
    "EngineProperty": ("GetEngineType",),
    "ImpulseEngineProperty": (
        "GetEngineSound", "GetMaxAccel", "GetMaxAngularAccel",
        "GetMaxAngularVelocity", "GetMaxSpeed"),
    "CloakingSubsystemProperty": ("GetCloakStrength",),
    "WeaponSystemProperty": (
        "GetFiringChainString", "GetWeaponSystemType", "IsAimedWeapon",
        "IsSingleFire") + tuple(("GetTorpedoScript", (s,)) for s in SLOTS),
    "TorpedoSystemProperty": ("GetNumAmmoTypes",) + tuple(
        ("GetMaxTorpedoes", (s,)) for s in SLOTS),
    "WeaponProperty": (
        "GetDamageRadiusFactor", "GetGroups", "GetIconNum",
        "GetIconPositionX", "GetIconPositionY", "GetWeaponID", "IsDumbfire",
        "IsIconAboveShip") + tuple(("IsMemberOfGroup", (g,))
                                   for g in range(5)),
    "EnergyWeaponProperty": (
        "GetFireSound", "GetIndicatorIconNum", "GetIndicatorIconPositionX",
        "GetIndicatorIconPositionY", "GetMaxCharge", "GetMaxDamage",
        "GetMaxDamageDistance", "GetMinFiringCharge",
        "GetNormalDischargeRate", "GetRechargeRate"),
    "PhaserProperty": (
        "GetArcHeightAngleMax", "GetArcHeightAngleMin", "GetArcHeightAngles",
        "GetArcWidthAngleMax", "GetArcWidthAngleMin", "GetArcWidthAngles",
        "GetCoreScale", "GetInnerCoreColor", "GetInnerShellColor",
        "GetLength", "GetLengthTextureTilePerUnit", "GetMainRadius",
        "GetNumSides", "GetOrientationForward", "GetOrientationUp",
        "GetOuterCoreColor", "GetOuterShellColor", "GetPerimeterTile",
        "GetPhaserTextureEnd", "GetPhaserTextureStart", "GetPhaserWidth",
        "GetTaperMaxLength", "GetTaperMinLength", "GetTaperRadius",
        "GetTaperRatio", "GetTextureName", "GetTextureSpeed", "GetWidth"),
    "PulseWeaponProperty": (
        "GetArcHeightAngleMax", "GetArcHeightAngleMin", "GetArcHeightAngles",
        "GetArcWidthAngleMax", "GetArcWidthAngleMin", "GetArcWidthAngles",
        "GetCooldownTime", "GetModuleName", "GetOrientationForward",
        "GetOrientationRight", "GetOrientationUp"),
    "TractorBeamProperty": (
        "GetArcHeightAngleMax", "GetArcHeightAngleMin", "GetArcHeightAngles",
        "GetArcWidthAngleMax", "GetArcWidthAngleMin", "GetArcWidthAngles",
        "GetCoreScale", "GetInnerCoreColor", "GetInnerShellColor",
        "GetLengthTextureTilePerUnit", "GetMainRadius", "GetNumSides",
        "GetOrientationForward", "GetOrientationRight", "GetOrientationUp",
        "GetOuterCoreColor", "GetOuterShellColor", "GetPerimeterTile",
        "GetTaperMaxLength", "GetTaperMinLength", "GetTaperRadius",
        "GetTaperRatio", "GetTextureEnd", "GetTextureName",
        "GetTextureSpeed", "GetTextureStart", "GetTractorBeamWidth"),
    "TorpedoTubeProperty": (
        "GetDirection", "GetImmediateDelay", "GetMaxReady", "GetReloadDelay",
        "GetRight"),
    "ShipProperty": (
        "GetAffiliation", "GetAIString", "GetDamageResolution",
        "GetDeathExplosionSound", "GetGenus", "GetMass", "GetModelFilename",
        "GetRotationalInertia", "GetShipName", "GetSpecies", "IsStationary"),
}

_SUB = ("ShipSubsystem",)
_POW = _SUB + ("PoweredSubsystem",)
_WS = _POW + ("WeaponSystem",)
_EW = _SUB + ("Weapon", "EnergyWeapon")
#: Ours, not BC surface (SURFACE["OursWeaponCopies"]).
_OURS_W = ("OursWeaponCopies",)
_PROP = ("TGModelProperty",)
_SPROP = _PROP + ("SubsystemProperty",)
_PSPROP = _SPROP + ("PoweredSubsystemProperty",)
_WPROP = _SPROP + ("WeaponProperty",)
_EWPROP = _WPROP + ("EnergyWeaponProperty",)

#: OUR leaf class -> the BC classes whose getters it answers, base first.
BC_CHAIN = {
    "ShipSubsystem": _SUB,
    "HullSubsystem": _SUB,
    "PowerSubsystem": _SUB + ("PowerSubsystem",),
    "SensorSubsystem": _POW + ("SensorSubsystem",),
    "ShieldSubsystem": _POW + ("ShieldClass",),
    "ImpulseEngineSubsystem": _POW + ("ImpulseEngineSubsystem",),
    "WarpEngineSubsystem": _POW + ("WarpEngineSubsystem",),
    "CloakingSubsystem": _POW + ("CloakingSubsystem",),
    "RepairSubsystem": _POW + ("RepairSubsystem",),
    "PhaserSystem": _WS + ("PhaserSystem",),
    "PulseWeaponSystem": _WS,
    "TorpedoSystem": _WS + ("TorpedoSystem",),
    "TractorBeamSystem": _WS + ("TractorBeamSystem",),
    "WeaponSystem": _WS,
    "PhaserBank": _EW + ("PhaserBank",) + _OURS_W,
    "PulseWeapon": _EW + ("PulseWeapon",) + _OURS_W,
    "TractorBeam": _EW + _OURS_W,
    "TorpedoTube": _SUB + ("Weapon", "TorpedoTube") + _OURS_W,
    "TorpedoAmmoType": ("TorpedoAmmoType",),
    "Torpedo": ("Torpedo",),
    "TGModelProperty": _PROP,
    "PositionOrientationProperty": _PROP + ("PositionOrientationProperty",),
    "ObjectEmitterProperty": _PROP + ("PositionOrientationProperty",
                                      "ObjectEmitterProperty"),
    "EffectEmitterProperty": _PROP + ("PositionOrientationProperty",),
    "SmokeEmitterProperty": _PROP + ("PositionOrientationProperty",),
    "SparkEmitterProperty": _PROP + ("PositionOrientationProperty",),
    "ExplodeEmitterProperty": _PROP + ("PositionOrientationProperty",),
    "BlinkingLightProperty": _PROP + ("PositionOrientationProperty",
                                      "BlinkingLightProperty"),
    "EngineGlowProperty": _PROP,
    "SubsystemProperty": _SPROP,
    "HullProperty": _SPROP,
    "PowerProperty": _SPROP + ("PowerProperty",),
    "PoweredSubsystemProperty": _PSPROP,
    "ShieldProperty": _PSPROP + ("ShieldProperty",),
    "SensorProperty": _PSPROP + ("SensorProperty",),
    "RepairSubsystemProperty": _PSPROP + ("RepairSubsystemProperty",),
    "WeaponSystemProperty": _PSPROP + ("WeaponSystemProperty",),
    "TorpedoSystemProperty": _PSPROP + ("WeaponSystemProperty",
                                        "TorpedoSystemProperty"),
    "EngineProperty": _SPROP + ("EngineProperty",),
    "ImpulseEngineProperty": _PSPROP + ("ImpulseEngineProperty",),
    "WarpEngineProperty": _PSPROP,
    "CloakingSubsystemProperty": _PSPROP + ("CloakingSubsystemProperty",),
    "WeaponProperty": _WPROP,
    "EnergyWeaponProperty": _EWPROP,
    "PhaserProperty": _EWPROP + ("PhaserProperty",),
    "PulseWeaponProperty": _EWPROP + ("PulseWeaponProperty",),
    "TractorBeamProperty": _EWPROP + ("TractorBeamProperty",),
    "TorpedoTubeProperty": _WPROP + ("TorpedoTubeProperty",),
    "ShipProperty": _PROP + ("ShipProperty",),
    "ShipClass": ("Ship",),
    "RockClass": ("Ship",),
    "DamageableObject": ("Ship",),
    "DebrisChunk": ("DebrisChunk",),
    # Ours (articulated parts, engine/appc/articulated_part.py): a name only.
    "ArticulatedPartProperty": _PROP,
}


def getters(obj):
    """`obj`'s getters, in chain order, each ``(name, args)`` once. An
    unknown leaf class raises: a new class names its chain here."""
    name = type(obj).__name__
    if name not in BC_CHAIN:
        raise AssertionError("no BC chain for %s" % name)
    out, seen = [], set()
    for bc in BC_CHAIN[name]:
        for g in SURFACE[bc]:
            key = (g, ()) if isinstance(g, str) else g
            if key not in seen:
                seen.add(key)
                out.append(key)
    return out


def _is_stub(v) -> bool:
    from engine.core.ids import _Stub
    return isinstance(v, _Stub) or type(v).__name__ == "_NamedStub"


def enc(v, labels=None, depth=0):
    """One answer as a canonical JSON value (module doc)."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return ["f", v.hex()]
    if isinstance(v, str):
        return str(v)
    if _is_stub(v):
        return ["stub"]
    if depth > 6:
        return ["deep"]
    if isinstance(v, (list, tuple)):
        return [enc(x, labels, depth + 1) for x in v]
    if isinstance(v, dict):
        return [[enc(k, labels, depth + 1), enc(x, labels, depth + 1)]
                for k, x in v.items()]
    if labels is not None:
        got = labels.get(v, False)
        if got is not False:
            return got
    from engine.core.ids import TGObject
    if type(v).__name__ == "TGMatrix3":
        return ["m3"] + [enc(v.GetCol(i)) for i in range(3)]
    named = _named(v)
    if named is not None:
        return named
    if public(type(v), "GetNumActions", None) is not None:
        # A TGSequence (ScanAllObjects' answer): how many actions it holds
        # (it is not played here; a script action has no public getter).
        return ["sequence", int(v.GetNumActions())]
    if isinstance(v, TGObject):
        # Its catch-all answers every public name: never a point. An
        # unlabelled, unnamed object: the completeness tests reject "<".
        return "<%s>" % type(v).__name__
    if (hasattr(v, "r") and hasattr(v, "g") and hasattr(v, "b")
            and hasattr(v, "a")):
        try:
            return ["rgba", cv.hexf(v.r), cv.hexf(v.g), cv.hexf(v.b),
                    cv.hexf(v.a)]
        except (TypeError, ValueError):
            pass
    if hasattr(v, "x") and hasattr(v, "y") and hasattr(v, "z"):
        try:
            return ["pt", cv.hexf(v.x), cv.hexf(v.y), cv.hexf(v.z)]
        except (TypeError, ValueError):
            pass
    return "<%s>" % type(v).__name__


def _named(v):
    """An unlabelled object by the name the SDK knows it by, never by its
    type: a torpedo ammo type by ``GetAmmoName()`` (``["ammo", name]``),
    anything whose CLASS defines ``GetName`` (a property template, a set, a
    ship, a subsystem) by ``GetName()`` (``["named", name]``). None: no
    name."""
    try:
        if public(type(v), "GetAmmoName", None) is not None:
            return ["ammo", str(v.GetAmmoName())]
        if public(type(v), "GetName", None) is not None:
            name = v.GetName()
            if isinstance(name, str):
                return ["named", str(name)]
    except Exception:  # noqa: BLE001  no name to give
        return None
    return None


def call(obj, name, args=(), labels=None):
    """``obj.<name>(*args)`` through the instance, encoded, or ``["raise",
    <exception type>]``."""
    try:
        return enc(public(obj, name)(*args), labels)
    except Exception as e:  # noqa: BLE001  the failure IS the answer
        return ["raise", type(e).__name__]


#: Getters answering an object id: the id is a process-lifetime counter
#: (it depends on what ran before), so the answer is recorded as the
#: object it names (``["id", <label or type>]``; 0 / unknown as ``["id",
#: None]``).
ID_GETTERS = frozenset(("GetTargetID", "GetParentID", "GetObjID",
                        "GetPlayerID"))
#: Getters answering an auto-numbered name ("Torpedo 49"): digits dropped.
NUMBERED_NAMES = frozenset(("Torpedo",))


def _by_id(value, labels):
    if not isinstance(value, int) or isinstance(value, bool):
        return enc(value, labels)
    import App as _App
    obj = _App.TGObject_GetTGObjectPtr(value) if value else None
    if obj is None:
        return ["id", None]
    got = labels.get(obj, False) if labels is not None else False
    return ["id", got if got is not False else "?" + type(obj).__name__]


def call_getter(obj, name, args=(), labels=None):
    """:func:`call`, with object ids and auto-numbered names normalised."""
    if name in ID_GETTERS:
        try:
            return _by_id(public(obj, name)(*args), labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            return ["raise", type(e).__name__]
    if name == "GetName" and type(obj).__name__ in NUMBERED_NAMES:
        import re
        got = call(obj, name, args, labels)
        return re.sub(r"\d+", "#", got) if isinstance(got, str) else got
    return call(obj, name, args, labels)


def answers(obj, labels=None) -> list:
    """Every getter of `obj`'s chain: ``[name, args, answer]``."""
    return [[g, enc(list(a)), call_getter(obj, g, a, labels)]
            for g, a in getters(obj)]


#: A ship's top-level subsystem getters, the order the trees walk.
SHIP_SLOTS = ("GetSensorSubsystem", "GetImpulseEngineSubsystem",
              "GetWarpEngineSubsystem", "GetTorpedoSystem", "GetPhaserSystem",
              "GetPulseWeaponSystem", "GetTractorBeamSystem", "GetShields",
              "GetPowerSubsystem", "GetRepairSubsystem",
              "GetCloakingSubsystem", "GetHull")


def tree(ship) -> list:
    """Every subsystem reachable from `ship`'s App slot getters and their
    children (GetNumChildSubsystems / GetChildSubsystem), depth first, each
    once."""
    out = []

    def walk(sub):
        if sub is None or any(sub is s for s in out):
            return
        out.append(sub)
        for i in range(sub.GetNumChildSubsystems()):
            walk(sub.GetChildSubsystem(i))
    for getter in SHIP_SLOTS:
        walk(public(ship, getter)())
    return out


#: An event's payload getters, by event type (App ``ET_*`` name): a fixed
#: list per type, so the record never depends on which methods an event
#: class happens to define (Task 8 moves the event classes).
EVENT_PAYLOAD = {
    "ET_WEAPON_HIT": ("GetDamage", "GetHitPoint", "GetSubsystem",
                      "GetNormal", "GetRadius", "GetWeaponType", "IsHullHit",
                      "GetTarget"),
    "ET_WEAPON_FIRED": ("GetObjPtr",),
    "ET_ADD_TO_REPAIR_LIST": ("GetObjPtr",),
    "ET_OBJECT_COLLISION": ("GetCollisionForce", "points"),
    "ET_PLANET_COLLISION": ("GetCollisionForce", "points"),
}


def event_extra(evt, labels) -> list:
    """`evt`'s payload: the :data:`EVENT_PAYLOAD` getters of its type
    (``points``: every ``GetPoint(i)``), none for any other type."""
    by_type = {public(App, n): g for n, g in EVENT_PAYLOAD.items()
               if isinstance(public(App, n, None), int)}
    out = []
    for g in by_type.get(int(evt.GetEventType()), ()):
        if g == "points":
            out.append(["points", [enc(evt.GetPoint(i), labels)
                                   for i in range(evt.GetNumPoints())]])
        else:
            out.append([g, call_getter(evt, g, (), labels)])
    return out


class Events:
    """Every ``App.g_kEventManager.AddEvent`` post while installed, as
    ``[type, source label, destination label, payload]`` (labels by
    `labels`, an unlabelled object by its SDK name (:func:`enc`); the payload
    :func:`event_extra`'s, or `extra(evt)`'s), then posted through. :meth:`take`
    hands back what was posted since the last take."""

    def __init__(self, mp, labels, extra=None):
        self.labels = labels
        self.rows = []
        self.extra = extra if extra is not None else (
            lambda evt: event_extra(evt, labels))
        orig = App.g_kEventManager.AddEvent

        def add_event(evt, _orig=orig):
            row = [int(evt.GetEventType()), self._lab(evt.GetSource()),
                   self._lab(evt.GetDestination())]
            if self.extra is not None:
                row.append(self.extra(evt))
            self.rows.append(row)
            return _orig(evt)
        mp.setattr(App.g_kEventManager, "AddEvent", add_event)

    def _lab(self, obj):
        """By label, else by SDK name (enc), never by type."""
        return enc(obj, self.labels)

    def take(self) -> list:
        out = self.rows
        self.rows = []
        return out


def stock_ships(names=None) -> list:
    """The stock ship scripts (subsystem_match_scenes.stock_ship_names)."""
    from tests.helpers import subsystem_match_scenes as sm
    got = sm.stock_ship_names()
    return got if names is None else [n for n in got if n in names]


def stock_hardpoints() -> list:
    """The stock hardpoint modules (the install's lifted
    ``ships/Hardpoints`` modules, by the manifest), sorted."""
    import json
    from pathlib import Path
    manifest = Path(__file__).resolve().parents[2] / "engine" / \
        "stock_manifest.json"
    names = set()
    for key in json.loads(manifest.read_text())["modules"]:
        parts = key.split("/")
        if len(parts) == 3 and parts[:2] == ["ships", "Hardpoints"] \
                and parts[2].endswith(".pyc"):
            stem = parts[2][:-len(".pyc")]
            if stem != "__init__":
                names.add(stem)
    return sorted(names)


def create_ship(kind, name=None):
    """A stock ship as the SDK builds one (loadspacehelper.CreateShip, the
    real hardpoint and SetupProperties), in no set."""
    import loadspacehelper
    ship = loadspacehelper.CreateShip(kind, None, name or kind, None, 0, 0)
    assert ship is not None and not App.IsNull(ship), kind
    return ship


def seed(n) -> None:
    """Every RNG seeded (k3_fight.seed_every_rng): the module ``random``,
    GetRandomNumber's, the random-unit-vector stream and the presentation
    generator."""
    from tests.helpers.k3_fight import seed_every_rng
    seed_every_rng(n)
