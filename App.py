import math
import sys
from engine.appc import c_getters as _c_getters
from engine.core import app_surface as _app_surface
from engine.core import stub_telemetry
from engine.appc.constants_generated import CLASS_CONSTANTS, MODULE_CONSTANTS
from engine.appc.constants_apply import DEVIATIONS, apply_constants
# The CT_* int-tag -> class registry the isinstance-based type filters read.
# Underscore-prefixed so it does not read as SDK-visible App surface.
from engine.appc import object_types as _object_types
from engine.appc.events import (
    TGEvent, TGEvent_Create,
    TGBoolEvent, TGBoolEvent_Create,
    CollisionEvent, CollisionEvent_Create,
    TGKeyboardEvent, ET_KEYBOARD_EVENT, ET_KEYBOARD,
    WeaponHitEvent, ET_WEAPON_HIT, ET_WARP_BUTTON_PRESSED,
    ET_TORPEDO_RELOAD, ET_TORPEDO_FIRED,
    ET_WEAPON_FIRED, ET_WEAPON_FIRE_FAILED, ET_TORPEDO_AMMO_CONSUMED,
    ET_PLAYER_TORPEDO_TYPE_CHANGED,
    ET_FRIENDLY_FIRE_DAMAGE, ET_FRIENDLY_FIRE_REPORT, ET_FRIENDLY_FIRE_GAME_OVER,
    ObjectExplodingEvent, ObjectExplodingEvent_Create,
    WaypointEvent, WaypointEvent_Create,
    TGEventHandlerObject, TGEventHandlerObject_Cast, TGEventManager,
    TGPythonInstanceWrapper,
    ET_INPUT_TOGGLE_BRIDGE_AND_TACTICAL,
)
from engine.appc import input as _input_consts   # keyboard WC_/KY_ table source
from engine.appc.input import (
    TGInputManager, KeyboardBinding,
    WC_LBUTTON, WC_RBUTTON, WC_MBUTTON,
    KY_LBUTTON, KY_RBUTTON, KY_MBUTTON,
    WC_F1, WC_F2, WC_F3, WC_F4, WC_F5, WC_F6, WC_F9,
    KY_F1, KY_F2, KY_F3, KY_F4, KY_F5,
    WC_F, WC_G, WC_X,
    KY_F, KY_G, KY_X,
    KS_KEYDOWN, KS_KEYUP, KS_KEYREPEAT, KS_NORMAL,
    init_input_pipeline, register_input_handlers,
)
from engine.appc.windows import (
    TacticalControlWindow,
    SubtitleWindow, SubtitleWindow_Cast,
    CinematicWindow_Cast,
    STStylizedWindow_CreateW,
)
from engine.appc.tg_ui.widgets import (
    TGPane, TGPane_Create, TGPane_Cast,
    TGIcon, TGIcon_Create, TGIcon_Cast,
    TGParagraph, TGParagraph_Create, TGParagraph_CreateW, TGParagraph_Cast,
    TGIconGroup,
    TGFrame, TGFrame_Create, TGFrame_Cast,
    STTiledIcon, STTiledIcon_Create, STTiledIcon_Cast,
    WC_BACKSPACE, WC_TAB, WC_LINEFEED, WC_RETURN, WC_SPACE, WC_CURSOR,
)
from engine.appc.tg_ui import layout as _tg_ui_layout


class TGUIObject:
    """SDK-referenced anchor constants for AlignTo (widget.AlignTo(other,
    App.TGUIObject.ALIGN_BL, App.TGUIObject.ALIGN_UL)). Bound directly to
    engine.appc.tg_ui.layout's ALIGN_* sentinels — the single source of
    truth the layout resolver's ANCHOR_FRACTIONS/AlignTo is keyed on — so
    real SDK AlignTo calls resolve real anchors instead of both arguments
    collapsing to the int()==0 _NamedStub stub (App's module __getattr__
    would otherwise hand back a fresh stub for TGUIObject itself)."""
    ALIGN_UL = _tg_ui_layout.ALIGN_UL
    ALIGN_UC = _tg_ui_layout.ALIGN_UC
    ALIGN_UR = _tg_ui_layout.ALIGN_UR
    ALIGN_CL = _tg_ui_layout.ALIGN_CL
    ALIGN_CC = _tg_ui_layout.ALIGN_CC
    ALIGN_CR = _tg_ui_layout.ALIGN_CR
    ALIGN_BL = _tg_ui_layout.ALIGN_BL
    ALIGN_BC = _tg_ui_layout.ALIGN_BC
    ALIGN_BR = _tg_ui_layout.ALIGN_BR


from engine.appc.tg_ui.managers import (
    g_kFontManager, g_kIconManager, g_kImageManager,
    g_kFocusManager, g_kRootWindow,
)
from engine.appc.tg_ui.graphics_mode import (
    GraphicsModeInfo, GraphicsModeInfo_GetCurrentMode,
    TGUIModule_PixelAlignValue,
)
from engine.appc.tg_ui.st_widgets import (
    STCharacterMenu, STCharacterMenu_CreateW,
    STToggle, STToggle_CreateW, STToggle_Cast,
    STWarpButton, STWarpButton_CreateW, STWarpButton_Cast,
    SortedRegionMenu, SortedRegionMenu_CreateW, SortedRegionMenu_Cast,
    SortedRegionMenu_SetWarpButton, SortedRegionMenu_GetWarpButton,
    SortedRegionMenu_SetPauseSorting, SortedRegionMenu_ClearSetCourseMenu,
    SortedRegionMenu_IsSortingPaused, SortedRegionMenu_GetRoot,
    STRoundedButton, STRoundedButton_CreateW, STRoundedButton_Cast,
    STSubPane, STSubPane_Create, STSubPane_Cast,
    STButton_Cast, STStylizedWindow_Cast,
)
from engine.appc.tg_ui.eng_power import (
    EngPowerCtrl, EngPowerCtrl_Create, EngPowerCtrl_GetPowerCtrl, EngPowerCtrl_Cast,
    EngPowerDisplay, EngPowerDisplay_Create, EngPowerDisplay_GetPowerDisplay,
    EngPowerDisplay_Cast,
)
from engine.appc.radar import (
    RadarDisplay_Create, RadarDisplay_Cast,
    RadarScope_Create, RadarBlip_Create,
    _RadarDisplay as RadarDisplay,
    _RadarScope as RadarScope,
    _RadarBlip as RadarBlip,
)
from engine.appc.timers import TGTimer, TGTimer_Create, TGTimerManager
from engine.appc.math import (
    TGPoint3, TGMatrix3,
    TGPoint3_GetModelForward, TGPoint3_GetModelBackward,
    TGPoint3_GetModelUp, TGPoint3_GetModelDown,
    TGPoint3_GetModelRight, TGPoint3_GetModelLeft,
    TGPoint3_GetRandomUnitVector,
    TGGeomUtils_LineSphereIntersection,
)
NiPoint3 = TGPoint3  # SDK App.py:189 binds NiPoint3; ours is the same 3-vector (no stock script calls it)
from engine.appc.objects import (
    ObjectClass, PhysicsObjectClass, DamageableObject,
    ObjectGroup, ObjectGroupWithInfo,
    ObjectGroup_ForceToGroup, ObjectGroup_FromModule, ObjectGroupWithInfo_Cast,
    ObjectClass_Cast, PhysicsObjectClass_Cast, DamageableObject_Cast,
    ObjectClass_GetObject, ObjectClass_GetObjectByID,
    DamageableObject_GetObjectByID,
    DamageableObject_SetDamageGeometryEnabled,
    DamageableObject_IsDamageGeometryEnabled,
    DamageableObject_SetVolumeDamageGeometryEnabled,
    DamageableObject_IsVolumeDamageGeometryEnabled,
    DamageableObject_SetBreakableComponentsEnabled,
    DamageableObject_IsBreakableComponentsEnabled,
    PhysicsObjectClass_GetObject,
    IsNull,
)
from engine.rocks.rock import DamageableObject_Create
from engine.appc.sets import (
    SetClass, SetManager, SetClass_Create, SetClass_GetNull,
    SetClass_MakeDisplayName,
)
from engine.appc.bridge_set import (
    BridgeSet,
    BridgeSet_Create,
    BridgeSet_Cast,
    BridgeObjectClass,
    BridgeObjectClass_Create,
    ViewScreenObject,
    ViewScreenObject_Create,
    ZoomCameraObjectClass,
    ZoomCameraObjectClass_Create,
    ZoomCameraObjectClass_GetObject,
    ModelManager,
    CameraObjectClass,
    CameraObjectClass_Create,
    CameraObjectClass_CreateFromNiCamera,
    CameraObjectClass_Cast,
    CameraObjectClass_GetObject,
)
from engine.appc.camera_modes import CameraMode_Create
from engine.appc.placement import (
    PlacementObject, Waypoint, Waypoint_Create,
    Waypoint_Cast, PlacementObject_Cast,
    PlacementObject_Create,
    PlacementObject_GetObjectBySetName, PlacementObject_GetObject,
)
from engine.appc.lights import (
    Light, LightPlacement, LightPlacement_Create,
)
from engine.appc.backdrops import (
    Backdrop, StarSphere, BackdropSphere,
    StarSphere_Create, BackdropSphere_Create,
)
from engine.appc.ships import (
    ShipClass, ShipClass_Create, ShipClass_GetObject,
    ShipClass_Cast, ShipClass_GetObjectByID,
)
from engine.appc.actions import (
    TGAction, TGNullAction, TGAction_CreateNull, TGAction_Cast,
    TGScriptAction, TGScriptAction_Create,
    TGSequence, TGSequence_Create, TGSequence_Cast,
    TGTimedAction, TGSoundAction, TGSoundAction_Create,
    TGAnimAction, TGAnimAction_Create,
    TGAnimPosition, TGAnimPosition_Create,
    SubtitleAction, SubtitleAction_Create,
    TGActionManager,
    TGActionManager_RegisterAction, TGActionManager_UnregisterAction,
    TGActionManager_KillActions,
    TGActionManager_FindAction, TGActionManager_SkipEvents,
    TGCreditAction, TGCreditAction_Create,
    TGCreditAction_SetDefaultColor, TGCreditAction_GetDefaultColor,
    TGConditionAction, TGConditionAction_Create,
    TGObjPtrEvent, TGObjPtrEvent_Create,
    TGObject_GetTGObjectPtr,
)
from engine.appc.warp import (
    WarpSequence_Create,
    WarpSequence_Cast,
    WarpSequence_GetWarpSet,
    ChangeRenderedSetAction_Create,
    ChangeRenderedSetAction_CreateFromSet,
)
from engine.audio.tg_sound import (
    TGSound, TGSoundManager, g_kSoundManager, TGSound_Create,
    TGSoundRegion, TGSoundRegion_GetRegion, TGSoundRegion_Create,
)
from engine.core.game import (
    Game, Episode, Mission, Game_GetCurrentGame, _set_current_game,
    Game_GetDifficulty, Game_SetDifficulty,
    Game_SetDifficultyMultipliers, Game_SetDefaultDifficultyMultipliers,
    Game_GetOffensiveDifficultyMultiplier, Game_GetDefensiveDifficultyMultiplier,
    Game_GetCurrentPlayer, Game_SetCurrentPlayer,
)
from engine.appc.localization import TGLocalizationManager, TGLocalizationDatabase, TGString, _TGString
from engine.appc.var_manager import TGVarManager
from engine.appc.save_load import SaveLoadManager
from engine.appc.config_mapping import TGConfigMapping
from engine.appc.lod_models import LODModelManager
from engine.appc.animation_manager import AnimationManager
from engine.appc.music_manager import MusicManager
from engine.appc.debug import (
    CPyDebug, TGProfilingInfo,
    TGProfilingInfo_EnableProfiling, TGProfilingInfo_DisableProfiling,
    TGProfilingInfo_IsProfilingEnabled,
    TGProfilingInfo_StartTiming, TGProfilingInfo_StopTiming,
    TGProfilingInfo_GetTotalTime, TGProfilingInfo_ResetTimings,
)
# SDK callers use TGProfilingInfo_EndTiming; we already have _StopTiming.
TGProfilingInfo_EndTiming = TGProfilingInfo_StopTiming
from engine.appc.planet import (
    Planet, Sun,
    Planet_Create, Sun_Create, Planet_GetObject, Planet_Cast,
    ProximityManager,
)
from engine.appc.lens_flare import LensFlare, LensFlare_Create
from engine.appc.characters import (
    CharacterClass, CharacterClass_Create, CharacterClass_CreateNull,
    CharacterClass_Cast, CharacterClass_GetObject,
    CharacterClass_GetCharacterFromMenu,
    CharacterClass_SetVolumeForLineType, CharacterClass_GetVolumeForLineType,
    STButton, STMenu, STTopLevelMenu,
    STButton_Create, STButton_CreateW, STMenu_Cast, STMenu_Create, STMenu_CreateW,
    STTopLevelMenu_CreateW, STTopLevelMenu_Cast, STTopLevelMenu_CreateNull,
    STTopLevelMenu_GetOpenMenu,
)
# STButton size-to-text flag — TacticalMenuHandlers uses App.STBSF_SIZE_TO_TEXT.
# Read straight from the q13 measured table (App.py is the definition site;
# STButton has no such class attribute of its own — see characters.py).
STBSF_SIZE_TO_TEXT = MODULE_CONSTANTS["STBSF_SIZE_TO_TEXT"]
from engine.appc.target_menu import (
    STSubsystemMenu, STSubsystemMenu_Cast,
    STComponentMenu, STComponentMenu_Cast,
    STTargetMenu,
    STTargetMenu_CreateW, STTargetMenu_GetTargetMenu,
    _reset_target_menu_singleton,
)
from engine.sdk_ui.widgets.ship_display import (
    ShipDisplay_Create, ShipDisplay_Cast,
    ShieldsDisplay_Create, DamageDisplay_Create, STFillGauge_Create,
)
from engine.appc.ai import (
    ArtificialIntelligence,
    TGCondition, TGConditionHandler,
    ConditionScript, ConditionScript_Create, ConditionScript_Cast,
    TGCondition_Cast,
    PlainAI, PlainAI_Create,
    PriorityListAI, PriorityListAI_Create,
    SequenceAI, SequenceAI_Create,
    RandomAI, RandomAI_Create,
    PreprocessingAI, PreprocessingAI_Create, PreprocessingAI_Cast,
    OptimizedFireScript,
    ConditionalAI, ConditionalAI_Create,
    ConditionEventCreator,
    BuilderAI, BuilderAI_Create,
    ProximityCheck, ProximityCheck_Create, ProximityCheck_CreateWithEvent,
    CharacterAction, CharacterAction_Create, CharacterAction_CreateByName,
    CharacterAction_Cast,
    CSP_LOW, CSP_NORMAL, CSP_HIGH,
    CSP_SPONTANEOUS, CSP_MISSION_CRITICAL,
    ArtificialIntelligence_GetAIByID,
)
from engine.appc.time_slice import (
    TimeSliceProcess, PythonMethodProcess, g_kAIManager,
)
from engine.appc.subsystems import (
    ShipSubsystem, PoweredSubsystem, WeaponSystem,
    TorpedoSystem, PhaserSystem, PulseWeaponSystem, TractorBeamSystem,
    TorpedoTube,
    SensorSubsystem, ImpulseEngineSubsystem, WarpEngineSubsystem,
    WarpEngineSubsystem_GetWarpEffectTime, WarpEngineSubsystem_SetWarpEffectTime,
    ShieldSubsystem,
    CloakingSubsystem,
)
from engine.appc.warp_in_flash import WarpFlash_Create, WarpFlash_CreateWithoutShip
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.properties import (
    TGModelProperty,
    TGModelPropertyManager, TGModelPropertySet,
    PositionOrientationProperty,
    ObjectEmitterProperty,
    EffectEmitterProperty, SmokeEmitterProperty, SparkEmitterProperty,
    ExplodeEmitterProperty, BlinkingLightProperty,
    EngineGlowProperty,
    SubsystemProperty,
    HullProperty, PowerProperty,
    WeaponProperty, EnergyWeaponProperty,
    PhaserProperty, PulseWeaponProperty, TractorBeamProperty,
    TorpedoTubeProperty,
    PoweredSubsystemProperty,
    ShieldProperty, SensorProperty, RepairSubsystemProperty,
    WeaponSystemProperty, TorpedoSystemProperty,
    ShipProperty,
    EngineProperty, ImpulseEngineProperty, WarpEngineProperty,
    CloakingSubsystemProperty,
    PositionOrientationProperty_Create,
    HullProperty_Create, PowerProperty_Create,
    PhaserProperty_Create, PulseWeaponProperty_Create,
    TractorBeamProperty_Create, TorpedoTubeProperty_Create,
    ShieldProperty_Create, SensorProperty_Create,
    RepairSubsystemProperty_Create, TorpedoSystemProperty_Create,
    ShipProperty_Create,
    EngineProperty_Create, ImpulseEngineProperty_Create, WarpEngineProperty_Create,
    WeaponSystemProperty_Create,
    CloakingSubsystemProperty_Create,
    ObjectEmitterProperty_Create, ObjectEmitterProperty_Cast,
    EffectEmitterProperty_Create, EffectEmitterProperty_Cast,
    SmokeEmitterProperty_Create, SmokeEmitterProperty_Cast,
    SparkEmitterProperty_Create, SparkEmitterProperty_Cast,
    ExplodeEmitterProperty_Create, ExplodeEmitterProperty_Cast,
    BlinkingLightProperty_Create, BlinkingLightProperty_Cast,
)
from engine.appc.articulated_part import (
    ArticulatedPartProperty, ArticulatedPartProperty_Create,
)
from engine.appc.particles import (
    AnimTSParticleController_Create,
    SparkParticleController_Create,
    DebrisParticleController_Create,
    EffectAction_Create,
    ExplosionPlumeController_Create,
    EffectController,
    EffectController_GetEffectLevel,
)

# Versioned marker for Dauntless-only code in hardpoint files (spec
# 2026-09-26 section 4.3). Emitted code guards with
#   if hasattr(App, "DAUNTLESS_ENV") and App.DAUNTLESS_ENV >= N:
# so stock stbc.exe skips it. Bump ONLY when newly emitted hardpoint code
# needs engine surface an older Dauntless lacks, and guard that code with the
# new level. Must stay a real definition: this module's __getattr__ answers
# any undefined name with a stub. Not a measured BC constant -- never add it
# to constants_generated.py.
# Level 2 = running-light blocks (Dauntless-created BlinkingLightProperty
# templates attached via DauntlessAttachTemplate; spec 2026-10-22 4.1).
DAUNTLESS_ENV = 2

from engine.appc.attach_templates import queue as DauntlessAttachTemplate

# ── App.CT_* object type-tag constants ────────────────────────────────────────
# In the original BC engine these are integer enum tags, and since the q13
# constant sweep they are ints here too (measured values, read out of the
# generated table below — never hand-typed). In the SDK they reach five call
# sites, all of which our shim answers with an isinstance() filter:
#   1. pPropSet.GetPropertiesByType(CT_X)   — property templates by type
#   2. pSet.GetClassObjectList(CT_X)        — set queries by object class
#   3. pObject.IsTypeOf(CT_X)               — runtime type check
#   4. pShip.StartGetSubsystemMatch(CT_X)   — a ship's subsystems by type
#   5. pSubsystem.IsTypeOf(CT_X) / GetObjType()
# isinstance() needs a real class, so the tag -> class map that used to BE
# these bindings now lives in engine.appc.object_types, registered just below.
# Consumers call object_types.resolve_class(), which takes either an int tag or
# a class, so engine code that still passes a class keeps working.
#
# Property-type and subsystem-type CT_* map to the matching *Property class —
# property sets hold templates, not live subsystems. Object-type CT_* map to
# their ObjectClass subclass. For object types not yet implemented in the
# engine, a minimal placeholder class is defined inline; when a real
# implementation lands the mapping here updates to point at it.

# Torpedo is NO LONGER a placeholder (2026-09-01, emitter gaps #6/#7). It is
# the live projectile class, so CT_TORPEDO now matches real in-flight
# torpedoes and `pSet.GetClassObjectList(App.CT_TORPEDO)` finally answers —
# which is what AI/Preprocessors.py:705's incoming-damage estimate and
# ConditionIncomingTorps.PeriodicCheck have always been asking for. The old
# `class Torpedo(ObjectClass): pass` stub matched nothing that ever flew.
from engine.appc.projectiles import Torpedo

class Nebula(ObjectClass): pass
class Debris(ObjectClass): pass
class AsteroidField(ObjectClass): pass
class AsteroidTile(ObjectClass): pass

class GridClass(ObjectClass):
    # SDK boilerplate calls Create → AddObjectToSet → SetHidden(1) on every
    # region; nothing ever sets line length, step, position, or un-hides.
    # See docs/superpowers/deferred/2026-05-18-gridclass-debug-overlay.md.
    def __init__(self):
        ObjectClass.__init__(self)
        ObjectClass.SetHidden(self, True)
        self._line_length = 0.0
        self._step = 0.0

    def SetLineLength(self, length): self._line_length = float(length)
    def GetLineLength(self): return self._line_length
    def SetStep(self, step): self._step = float(step)
    def GetStep(self): return self._step
    def UpdatePosition(self, *args, **kwargs): pass
    def Update(self, *args, **kwargs): pass

Grid = GridClass  # legacy alias for CT_GRID and any code reading the old name

def GridClass_Create(): return GridClass()

class Placement(ObjectClass): pass
class MultiplayerGame: pass

# tag name -> the class our isinstance-based filters need for that tag. The
# INT comes from MODULE_CONSTANTS (the generated q13 dump); only the class is
# written here. Registering through this one loop means a name can never carry
# a tag the registry does not know about, which is the shape of failure that
# empties a query silently. The alternative shape — 37 `CT_X = <int>` lines
# plus 37 `register(CT_X, Cls)` calls — buys back grep-ability at the price of
# two lists that can drift, which is precisely the failure this guards.
#
# TO LOOK UP A VALUE (the loop binds these via globals(), so grepping this
# file for `CT_NEBULA =` finds nothing):
#     grep "'CT_NEBULA'" engine/appc/constants_generated.py     -> 0x800e
# or at runtime:  python -c "import App; print(App.CT_NEBULA)"  -> 32782
#
# NOTE these names are deliberately NOT in CORRECT_EXISTING at the bottom of
# this module. They are already bound FROM the measured table, so a correction
# pass would be a no-op — and adding them would make apply_constants silently
# heal a future hand-typed regression here before the constant-surface audit
# could see it (the same self-heal hazard tasks 7 and 8 document for the
# shared-class families).
_CT_CLASS_FOR_TAG = [
    # Property / subsystem templates — property sets hold design-time
    # templates, so these map to the *Property class, not the subsystem class.
    ("CT_SUBSYSTEM_PROPERTY",            SubsystemProperty),
    ("CT_POSITION_ORIENTATION_PROPERTY", PositionOrientationProperty),
    ("CT_OBJECT_EMITTER_PROPERTY",       ObjectEmitterProperty),
    ("CT_EFFECT_EMITTER_PROPERTY",       EffectEmitterProperty),
    ("CT_SMOKE_EMITTER_PROPERTY",        SmokeEmitterProperty),
    ("CT_SPARK_EMITTER_PROPERTY",        SparkEmitterProperty),
    ("CT_EXPLODE_EMITTER_PROPERTY",      ExplodeEmitterProperty),
    ("CT_BLINKING_LIGHT_PROPERTY",       BlinkingLightProperty),
    ("CT_HULL_SUBSYSTEM",                HullProperty),
    ("CT_POWER_SUBSYSTEM",               PowerProperty),
    ("CT_SHIELD_SUBSYSTEM",              ShieldProperty),
    ("CT_SENSOR_SUBSYSTEM",              SensorProperty),
    ("CT_REPAIR_SUBSYSTEM",              RepairSubsystemProperty),
    ("CT_IMPULSE_ENGINE_SUBSYSTEM",      ImpulseEngineProperty),
    ("CT_WARP_ENGINE_SUBSYSTEM",         WarpEngineProperty),
    ("CT_CLOAKING_SUBSYSTEM",            CloakingSubsystemProperty),
    ("CT_PHASER_SYSTEM",                 PhaserProperty),
    ("CT_PULSE_WEAPON_SYSTEM",           PulseWeaponProperty),
    ("CT_TORPEDO_SYSTEM",                TorpedoSystemProperty),
    ("CT_TRACTOR_BEAM_SYSTEM",           TractorBeamProperty),
    ("CT_WEAPON_SYSTEM",                 WeaponSystemProperty),
    ("CT_WEAPON",                        WeaponProperty),
    ("CT_ENERGY_WEAPON",                 EnergyWeaponProperty),
    ("CT_SHIP",                          ShipProperty),
    ("CT_SHIP_SUBSYSTEM",                ShipSubsystem),
    # Object classes (set / runtime type tags)
    ("CT_OBJECT",                        ObjectClass),
    ("CT_DAMAGEABLE_OBJECT",             DamageableObject),
    ("CT_CHARACTER",                     CharacterClass),
    ("CT_BACKDROP",                      Backdrop),
    ("CT_PROXIMITY_CHECK",               ProximityCheck),
    ("CT_PLANET",                        Planet),
    ("CT_SUN",                           Sun),
    ("CT_NEBULA",                        Nebula),
    ("CT_TORPEDO",                       Torpedo),
    ("CT_DEBRIS",                        Debris),
    ("CT_ASTEROID_FIELD",                AsteroidField),
    ("CT_ASTEROID_TILE",                 AsteroidTile),
    ("CT_GRID",                          Grid),
    ("CT_PLACEMENT",                     Placement),
    ("CT_MULTIPLAYER_GAME",              MultiplayerGame),
    ("CT_ST_MENU",                       STMenu),
    ("CT_SORTED_REGION_MENU",            SortedRegionMenu),
]

for _ct_name, _ct_cls in _CT_CLASS_FOR_TAG:
    globals()[_ct_name] = MODULE_CONSTANTS[_ct_name]
    _object_types.register(MODULE_CONSTANTS[_ct_name], _ct_cls)
del _ct_name, _ct_cls

# MetaNebula factories — imported here (not at the top) so that the
# `Nebula` base class and `CT_NEBULA` tag above are already bound when
# engine.appc.nebula does `from App import Nebula`, avoiding a circular import.
from engine.appc.nebula import MetaNebula, MetaNebula_Create, Nebula_Cast, MetaNebula_Cast

# AsteroidField factories — imported here (after the bare `AsteroidField` base
# class and `CT_ASTEROID_FIELD` tag are bound) so engine.appc.asteroid_field can
# do `from App import AsteroidField` without a circular import. The richer
# subclass is an instance of the base, so CT_ASTEROID_FIELD isinstance checks
# (GetClassObjectList) and AsteroidField_Cast still match.
from engine.appc.asteroid_field import (
    AsteroidField, AsteroidFieldPlacement_Create, AsteroidField_Cast)

# ── Shield SDK surface ────────────────────────────────────────────────────────
# SDK calls App.ShieldClass.NUM_SHIELDS / .FRONT_SHIELDS etc.  Map the class
# name onto the engine's ShieldSubsystem.
ShieldClass = ShieldSubsystem


def ShieldClass_Cast(obj):
    """Lenient pass-through: returns obj if it's a ShieldSubsystem, else None.

    Rejects _NamedStub explicitly so undefined-attribute chains don't slip
    through and keep producing stub-tracker hits."""
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, ShieldSubsystem):
        return obj
    return None


def PositionOrientationProperty_Cast(obj):
    """Returns obj if it's a PositionOrientationProperty, else None.

    MissionLib.GetPositionOrientationFromProperty (MissionLib.py:1815) casts
    each property in a CT_POSITION_ORIENTATION_PROPERTY list through this; the
    DockWithStarbase / UndockFromStarbase AI then reads GetPosition/GetForward/
    GetUp off the result.  ObjectEmitterProperty subclasses
    PositionOrientationProperty, so it matches too (SDK hierarchy)."""
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, PositionOrientationProperty):
        return obj
    return None


def ShieldProperty_Cast(obj):
    """Lenient pass-through: returns obj if it's a ShieldProperty, else None."""
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, ShieldProperty):
        return obj
    return None


def PulseWeaponProperty_Cast(obj):
    """SDK Conditions/ConditionPulseReady.py:139 —
    `App.PulseWeaponProperty_Cast(pWeapon.GetProperty()).GetOrientationForward()`.
    Was undefined; the stub dotted to 0 and excluded every weapon, so
    ConditionPulseReady read FALSE forever (heatmap ranks 83-88)."""
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, PulseWeaponProperty):
        return obj
    return None


def SubsystemProperty_Cast(obj):
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, SubsystemProperty):
        return obj
    return None


def PoweredSubsystemProperty_Cast(obj):
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, PoweredSubsystemProperty):
        return obj
    return None


def CloakingSubsystemProperty_Cast(obj):
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, CloakingSubsystemProperty):
        return obj
    return None


def RepairSubsystemProperty_Cast(obj):
    if isinstance(obj, _NamedStub):
        return None
    if isinstance(obj, RepairSubsystemProperty):
        return obj
    return None


def PhaserSystem_Cast(obj):
    """SDK Preprocessors.py:493 — `pPhaserSystem = App.PhaserSystem_Cast(pWeaponSystem)`."""
    return obj if isinstance(obj, PhaserSystem) else None


def TorpedoSystem_Cast(obj):
    """SDK Preprocessors.py:506 — `pTorpSystem = App.TorpedoSystem_Cast(pWeaponSystem)`.
    Also Preprocessors.py:445 (dumb-fire guard)."""
    return obj if isinstance(obj, TorpedoSystem) else None


def TractorBeamSystem_Cast(obj):
    """SDK Preprocessors.py:479 — `pTractor = App.TractorBeamSystem_Cast(pWeaponSystem)`."""
    return obj if isinstance(obj, TractorBeamSystem) else None


def ShipSubsystem_Cast(obj):
    """SDK Preprocessors.py:326 — `pSubsystem = App.ShipSubsystem_Cast(App.TGObject_GetTGObjectPtr(id))`."""
    return obj if isinstance(obj, ShipSubsystem) else None


def TorpedoTube_Cast(obj):
    """SDK Preprocessors.py:455 — `pTube = App.TorpedoTube_Cast(pWeaponSystem.GetChildSubsystem(iChild))`."""
    return obj if isinstance(obj, TorpedoTube) else None


def PowerSubsystem_Cast(obj):
    """SDK Conditions/ConditionPowerBelow.py:91 —
    `pPower = App.PowerSubsystem_Cast( App.TGObject_GetTGObjectPtr(self.idPower) )`.
    Called from ConditionPowerBelow.__del__, so the lazy import must degrade
    to None once the interpreter tears down the import system
    (`ImportError: sys.meta_path is None`); the __del__ null-checks."""
    try:
        from engine.appc.subsystems import PowerSubsystem
    except ImportError:
        return None
    return obj if isinstance(obj, PowerSubsystem) else None


def SensorSubsystem_Cast(obj):
    """EngineerCharacterHandlers.AnnounceSystemDisabled:924 —
    `App.SensorSubsystem_Cast(pSource)` decides the "SensorsDisabled" line."""
    from engine.appc.subsystems import SensorSubsystem
    return obj if isinstance(obj, SensorSubsystem) else None


def ImpulseEngineSubsystem_Cast(obj):
    from engine.appc.subsystems import ImpulseEngineSubsystem
    return obj if isinstance(obj, ImpulseEngineSubsystem) else None


def WarpEngineSubsystem_Cast(obj):
    from engine.appc.subsystems import WarpEngineSubsystem
    return obj if isinstance(obj, WarpEngineSubsystem) else None


def RepairSubsystem_Cast(obj):
    from engine.appc.subsystems import RepairSubsystem
    return obj if isinstance(obj, RepairSubsystem) else None


def TractorBeamProjector_Cast(obj):
    """SDK class = the individual tractor projector. Our engine models the
    projector as TractorBeam (weapon_subsystems.py:1583) under a
    TractorBeamSystem; the disabled/destroyed event source may be either,
    so match both — the announce line is the same ("TractorDisabled")."""
    from engine.appc.weapon_subsystems import TractorBeam, TractorBeamSystem
    return obj if isinstance(obj, (TractorBeam, TractorBeamSystem)) else None


def ShieldSubsystem_Cast(obj):
    """Lenient pass-through used by shield-watcher conditions; returns obj if
    it's a ShieldSubsystem, else None (mirrors ShieldClass_Cast above)."""
    return obj if isinstance(obj, ShieldSubsystem) else None


def CloakingSubsystem_Create(name):
    """Construct a runtime cloaking device. Mirrors the Appc.new_* subsystem
    factory; the SDK reaches a ship's cloak via pShip.GetCloakingSubsystem(),
    but mission/setup code may build one directly."""
    return CloakingSubsystem(name)


def CloakingSubsystem_Cast(obj):
    """Lenient pass-through used by CloakShip / FedAttack cloak doctrines;
    returns obj if it's a CloakingSubsystem, else None."""
    return obj if isinstance(obj, CloakingSubsystem) else None


def PulseWeapon_Cast(obj):
    """SDK Conditions/ConditionPulseReady.py:133 —
    `pWeapon = App.PulseWeapon_Cast(pPulseSystem.GetChildSubsystem(iChild))`.
    Reachable from ConditionPulseReady.__del__ (via GetWeapons), so the lazy
    import degrades to None at interpreter shutdown like PowerSubsystem_Cast."""
    try:
        from engine.appc.subsystems import PulseWeapon
    except ImportError:
        return None
    return obj if isinstance(obj, PulseWeapon) else None


def PhaserBank_Cast(obj):
    """SDK AI/PlainAI/PhaserSweep.py:52 and
    Conditions/ConditionInPhaserFiringArc.py:173 —
    `pBank = App.PhaserBank_Cast(pSystem.GetChildSubsystem(i))`.
    Was undefined: a truthy _NamedStub made the sweep never pick a bank and
    the arc condition read TRUE for every target (heatmap ranks 7-10/61)."""
    try:
        from engine.appc.weapon_subsystems import PhaserBank
    except ImportError:
        return None
    return obj if isinstance(obj, PhaserBank) else None


def PulseWeaponSystem_Cast(obj):
    """SDK AI/Preprocessors.py:771 (FireScript) —
    `pPulseSystem = App.PulseWeaponSystem_Cast(pWeaponSystem)`, then
    `range(pPulseSystem.GetNumChildSubsystems())`. Was undefined, so the
    truthy _NamedStub took the branch and int()-coerced GetNumChildSubsystems
    to 0 — the AI never enumerated pulse-weapon firing directions at all."""
    return obj if isinstance(obj, PulseWeaponSystem) else None


def WeaponSystem_Cast(obj):
    """SDK AI/PlainAI/StarbaseAttack.py:112,129 —
    `pWeapSystem = App.WeaponSystem_Cast(pSystem)` over a
    CT_WEAPON_SYSTEM match. Any WeaponSystem (phaser/torpedo/pulse/tractor
    aggregator OR a leaf bank, which subclasses WeaponSystem here) passes."""
    return obj if isinstance(obj, WeaponSystem) else None


def Weapon_Cast(obj):
    """SDK AI/PlainAI/IntelligentCircleObject.py:62-64 —
    `pWeapon = App.Weapon_Cast(pSystem.GetChildSubsystem(i))`, `if pWeapon:`.
    Was undefined, so the truthy _NamedStub made the script build its entire
    weapon list out of stubs.

    Casts to the per-emitter LEAF subsystem (phaser bank / pulse weapon /
    tractor beam / torpedo tube), never the containing WeaponSystem — "a
    System is a container of weapons, not a weapon."  Our engine's
    PhaserBank/PulseWeapon/TractorBeam inherit WeaponSystem rather than
    Weapon (weapon_subsystems.py — they mix in _EnergyWeaponFireMixin for
    charge/fire behaviour instead of deriving from Weapon), so a plain
    `isinstance(obj, Weapon)` would reject them.  Reuse
    engine.appc.subsystem_types's CT_WEAPON class tuple — the single source
    of truth for exactly this leaf-emitter split — rather than inventing a
    second, divergent notion of "weapon" here."""
    try:
        from engine.appc.subsystem_types import subsystem_class_for_ct
    except ImportError:
        return None
    # subsystem_class_for_ct returns None for an unmapped CT -- `or ()`
    # keeps the isinstance() call total (isinstance(obj, None) raises
    # TypeError; isinstance(obj, ()) is a clean, always-false match).
    weapon_classes = subsystem_class_for_ct(CT_WEAPON) or ()
    return obj if isinstance(obj, weapon_classes) else None


# ── FuzzyLogic ───────────────────────────────────────────────────────────────
# Used by SDK PlainAI scripts (TorpedoRun, FollowObject, etc.) for
# behaviour smoothing. Two forms:
#   - FuzzyLogic_BreakIntoSets: pure function, triangular memberships
#     in N bands defined by N threshold peaks.
#   - FuzzyLogic class: weighted-edge rule engine (see class docstring below).

def FuzzyLogic_BreakIntoSets(value, thresholds):
    """Return tuple of N floats summing to 1.0, representing triangular
    memberships in N bands whose peaks are at the N thresholds.

    For 3 thresholds (lo, mid, hi):
      - value <= lo                       → (1.0, 0.0, 0.0)
      - lo < value < mid                  → linear interp: (1-t, t, 0.0)
      - value == mid                      → (0.0, 1.0, 0.0)
      - mid < value < hi                  → linear interp: (0.0, 1-t, t)
      - value >= hi                       → (0.0, 0.0, 1.0)

    Generalises to N thresholds: peak of band i is at threshold[i];
    the value's position between adjacent thresholds gives a 2-element
    ramp; all other bands are 0.0. SDK callers (TorpedoRun.py:156,159,233,
    FollowObject.py:110) consistently unpack N values from N thresholds.
    """
    t = list(thresholds)
    n_bands = len(t)
    result = [0.0] * n_bands
    if value <= t[0]:
        result[0] = 1.0
        return tuple(result)
    if value >= t[-1]:
        result[-1] = 1.0
        return tuple(result)
    for i in range(len(t) - 1):
        if t[i] <= value <= t[i + 1]:
            span = t[i + 1] - t[i]
            if span <= 0.0:
                result[i + 1] = 1.0
                return tuple(result)
            frac = (value - t[i]) / span
            result[i] = 1.0 - frac
            result[i + 1] = frac
            return tuple(result)
    result[-1] = 1.0
    return tuple(result)


class FuzzyLogic:
    """Weighted-edge fuzzy inference — a faithful port of Appc's FuzzyLogic.

    Ground truth: STBC-Reverse-Engineering-1/docs/gameplay/ai-architecture.md
    sec.12 (ctor 0x0047cd10, GetResultBySet 0x0047d0b0). A "rule" is literally a
    weighted edge `inputSet --confidence--> outputSet` carrying a runtime
    percentage-in-set scratch value. A script fuzzifies its inputs with
    FuzzyLogic_BreakIntoSets, pushes the memberships in with SetPercentageInSet,
    and reads back the UNNORMALIZED weighted sum of confidence x percentage over
    every edge targeting an output set. There is no defuzzification, no centroid,
    no normalization and no clamping — all blending is done in Python by the
    caller, which compares the raw sums against each other
    (AI/PlainAI/FollowObject.py:150-152).

    Every SDK caller uses the 2-arg AddRule(in, out) form, so confidence
    defaults to 1.0.
    """

    def __init__(self):
        self._max_rules: int = 0
        # Each rule: [input_set, output_set, confidence, percentage].
        self._rules: list = []

    def SetMaxRules(self, n) -> None:
        self._max_rules = int(n)

    def GetMaxRules(self) -> int:
        return self._max_rules

    def AddRule(self, input_set, output_set, confidence: float = 1.0) -> int:
        """Append a rule; return its index, or -1 at capacity."""
        if self._max_rules and len(self._rules) >= self._max_rules:
            return -1
        self._rules.append([int(input_set), int(output_set), float(confidence), 0.0])
        return len(self._rules) - 1

    def GetRule(self, index):
        i = int(index)
        if not (0 <= i < len(self._rules)):
            return None
        in_set, out_set, conf, _pct = self._rules[i]
        return (in_set, out_set, conf)

    def RemoveRule(self, index) -> None:
        """SWAP-REMOVE — the last rule is copied over `index`. Rule indices are
        NOT stable across removal (ai-architecture.md sec.12, 0x0047cdf0)."""
        i = int(index)
        if not (0 <= i < len(self._rules)):
            return
        last = self._rules.pop()
        if i < len(self._rules):
            self._rules[i] = last

    def SetRuleConfidence(self, index, confidence) -> None:
        i = int(index)
        if 0 <= i < len(self._rules):
            self._rules[i][2] = float(confidence)

    def SetPercentageInSet(self, set_id, value) -> None:
        """Write the percentage onto every rule whose INPUT set matches."""
        sid = int(set_id)
        v = float(value)
        for rule in self._rules:
            if rule[0] == sid:
                rule[3] = v

    def GetResultBySet(self, set_id) -> float:
        """Unnormalized sum of confidence x percentage over every rule whose
        OUTPUT set matches."""
        sid = int(set_id)
        return sum(rule[2] * rule[3] for rule in self._rules if rule[1] == sid)


# ── AIScriptAssist helpers ───────────────────────────────────────────────────
# C++-side helpers exposed to PlainAI / ConditionIncomingTorps scripts for
# torpedo-evasion logic. SDK App.py binds these directly to Appc symbols (see
# sdk/.../App.py:10162, 11200). The two AI paths that drive NPC torpedo
# evasion both funnel through here:
#   - PlainAI/EvadeTorps.py:82 polls AIScriptAssist_GetIncomingTorpIDsInSet
#     every 0.15s and steers away from the returned torpedo ids;
#   - ConditionIncomingTorps.py:174 gates the evasion AI on
#     AIScriptAssist_TorpIsIncoming for a single torpedo.
#
# ARITY comes from the RE'd binary (../STBC-Reverse-Engineering-1 Ghidra
# annotations), NOT from inference:
#   0x006063d0  TorpIsIncoming(PyObject*, float, long, int)  argfmt 'OOfli'
#   0x00473830  GetIncomingTorpIDsInSet(PyObject*, float, int, int)  'OOfii'
# -> five args: (object, [object|set], float threshold, long source-id,
#    int source-filter-armed). The prior 3-arg TorpIsIncoming raised
#    TypeError on every ConditionIncomingTorps call (swallowed by the event
#    dispatcher), so no NPC ever evaded.
#
# Parameter MEANINGS and the closing-time metric are derived from the SDK
# call sites; the derivation (and what is inference vs. grounded) lives with
# the C (native/src/host/torpedoes_native.cc torpedo_is_incoming;
# native/src/transforms torpedo_scan.h). `bMatchFiringObject` is
# the SDK's `(self.sFiringObject is not None)` -- whether the source filter is
# armed -- so it is truthiness-tested, not int-coerced.

def AIScriptAssist_GetIncomingTorpIDsInSet(pShip, pSet, fDangerTimeThreshold,
                                           iFiringObjectID, bMatchFiringObject):
    from engine.appc.projectiles import incoming_ids
    # Must be a fresh LIST: ConditionIncomingTorps.py:166 keeps the return
    # value as self.liIncoming and .append()s/.remove()s on it (:270, :278).
    return list(incoming_ids(pShip, float(fDangerTimeThreshold),
                             int(iFiringObjectID), bool(bMatchFiringObject)))


def AIScriptAssist_TorpIsIncoming(pShip, pTorp, fDangerTimeThreshold,
                                  iFiringObjectID, bMatchFiringObject):
    import _dauntless_host
    return 1 if _dauntless_host.torpedo_is_incoming(
        pShip, pTorp, float(fDangerTimeThreshold), int(iFiringObjectID),
        bool(bMatchFiringObject)) else 0


def Torpedo_Cast(obj):
    """Return `obj` if it is a real in-flight torpedo, else None. Mirrors the
    SWIG downcast the SDK uses to test whether a set-event's object is a
    torpedo (ConditionIncomingTorps.py:233,260). A correct None for non-torps
    matters: the prior _NamedStub returned a truthy stub for EVERY object, so
    ConditionIncomingTorps mistook every ship entering a set for a torpedo."""
    from engine.appc.projectiles import Torpedo
    return obj if isinstance(obj, Torpedo) else None


def Torpedo_GetObjectByID(pSet, obj_id):
    """The in-flight torpedo with this object id, or None. SDK
    PlainAI/EvadeTorps.py:110 resolves each incoming id this way. `pSet` is
    ignored: our torpedoes live in the module-level registry, not a set."""
    from engine.appc.projectiles import get_by_id
    return get_by_id(obj_id)


# ── App.AT_* ammo-type constants ─────────────────────────────────────────────
# Plain int ammo-type indices, matching the real Appc.AT_* enum.  The SDK's
# only uses are as the first arg of TorpedoSystem.SetAmmoType — a 0-based
# slot selection in the same domain as GetAmmoTypeNumber() and
# range(GetNumAmmoTypes()) (AI/Preprocessors.py:548,640 pass raw indices to
# the same call; E2M0.py:720 selects the Sovereign's slot-1 Quantum via
# AT_TWO).
AT_ONE   = 0
AT_TWO   = 1
AT_THREE = 2
AT_FOUR  = 3
AT_FIVE  = 4

# ── Numeric constants ──────────────────────────────────────────────────────────
NULL_ID = 0
PI = math.pi
HALF_PI = math.pi / 2.0
TWO_PI = math.pi * 2.0
FOURTH_PI = math.pi / 4.0

# ── Singletons ─────────────────────────────────────────────────────────────────
g_kEventManager = TGEventManager()
g_kTimerManager = TGTimerManager(g_kEventManager)
g_kRealtimeTimerManager = TGTimerManager(g_kEventManager)
g_kInputManager, g_kKeyboardBinding = init_input_pipeline(g_kEventManager)
register_input_handlers(g_kEventManager)

# ── TopWindow shim ─────────────────────────────────────────────────────────────
# See engine/appc/top_window.py and
# docs/superpowers/specs/2026-06-03-top-window-shim-design.md.
# TopWindow_GetTopWindow() must precede any SDK import that might call it
# at module-load time — keep this block at the singleton initialisation site.
from engine.appc.top_window import (
    TopWindow_GetTopWindow,
    MWT_BRIDGE, MWT_TACTICAL, MWT_CONSOLE, MWT_EDITOR, MWT_OPTIONS,
    MWT_SUBTITLE, MWT_TACTICAL_MAP, MWT_CINEMATIC, MWT_MULTIPLAYER,
    MWT_CD_CHECK, MWT_MODAL_DIALOG,
)


def TacticalControlWindow_GetTacticalControlWindow():
    return TacticalControlWindow.GetInstance()


def TacticalControlWindow_Create():
    # SDK TacticalMenuHandlers.CreateMenus() calls this to create and get the
    # singleton TCW. In the real engine this creates a new window; in dauntless
    # we return the same singleton so AddMenuToList / AddChild calls land on one
    # place regardless of which call site the SDK uses to reach the window.
    return TacticalControlWindow.GetInstance()
g_kSetManager = SetManager()
# The manager whose dict feeds the native set order (sets.py _SetDict).
from engine.appc.sets import register_current_manager as _register_set_manager
_register_set_manager(g_kSetManager)
g_kModelManager = ModelManager()
g_kAnimationManager = AnimationManager()
g_kMusicManager = MusicManager()
g_kTGActionManager = TGActionManager()
g_kModelPropertyManager = TGModelPropertyManager()
g_kLODModelManager = LODModelManager()
from engine.appc.texture_anim import g_kTextureAnimManager  # noqa: E402 (spec 2026-10-16 §7.5)
g_kLocalizationManager = TGLocalizationManager()
g_kConfigMapping = TGConfigMapping()
# VarManager shares the event-type allocator with Game_GetNextEventType so
# IDs returned by MakeEpisodeEventType are unique across all event-type sources.
# Lambda indirection — Game_GetNextEventType is defined further down in this
# module, so we can't reference it directly at this point.
g_kVarManager = TGVarManager(event_type_allocator=lambda: Game_GetNextEventType())


# ── TGSystemWrapper ────────────────────────────────────────────────────────────
# SDK App.py:279 binds TGSystemWrapperClass.GetRandomNumber(n) which returns
# an int in [0, n-1].  Effects.py uses it heavily for particle-effect
# randomisation; mission scripts use it for AI variation.
#
# ONE C stream answers it (native/src/host/game_rng.{h,cc}; C runtime phase 2
# Task 4): CPython 3.11's random.Random, so a seed's sequence is
# bit-identical to random.Random(seed).randrange(n), drawn by every engine
# draw in code that moves to C as well. Entropy-seeded per process;
# SetRandomSeed reseeds it.
import hashlib as _hashlib

import _dauntless_host as _h


def _random_seed_key(seed):
    """random.Random.seed(seed)'s (Python 3.11, version 2) reduction of
    `seed` to what its C seed takes: None, or an int (abs()'d in C); a
    str / bytes / bytearray through sha512, a float by its hash (as
    size_t), anything else TypeError."""
    if seed is None or isinstance(seed, int):
        return seed
    if isinstance(seed, (str, bytes, bytearray)):
        if isinstance(seed, str):
            seed = seed.encode()
        return int.from_bytes(seed + _hashlib.sha512(seed).digest(), "big")
    if isinstance(seed, float):
        return hash(seed) & 0xFFFFFFFFFFFFFFFF
    raise TypeError("The only supported seed types are: None,\n"
                    "int, float, str, bytes, and bytearray.")


def _named_stub_method(name):
    """_UtopiaModule's and _SystemWrapper's stub for BC method `name`
    (installed by engine/core/app_surface.py for every BC name the class
    does not implement): calling it answers what calling the _NamedStub
    their old catch-all __getattr__ vended answered (Stage 4d removed it; a
    name BC's class never had raises AttributeError, as in BC)."""
    fn = _NAMED_STUB_METHODS.get(name)
    if fn is None:
        def fn(self, *args, **kwargs):
            if stub_telemetry.ENABLED:
                stub_telemetry.record_attr(type(self).__name__, name)
            return _NamedStub(name)._call(args, 2)
        fn = _NAMED_STUB_METHODS[name] = _app_surface.mark(
            fn, name, "a _NamedStub")
    return fn


_NAMED_STUB_METHODS = {}


class _SystemWrapper:
    # BC's TGSystemWrapperClass surface we do not implement: _NamedStubs.
    _app_stub_factory = staticmethod(_named_stub_method)

    #: The C GetRandomNumber (game_rng.h): inside a presentation scope (an
    #: SDK script the engine runs only to present) P's draw, so it never
    #: shifts a gameplay roll (engine/appc/presentation_rng.py); 0 for
    #: n <= 0 (no draw); else randrange(int(n)) from the game stream.
    GetRandomNumber = _h.rng_get_random_number

    def SetRandomSeed(self, seed) -> None:
        # The thread before the seed's conversion, which can run the seed's
        # own Python (a str subclass's encode): rng_seed's own refusal.
        if not _h.is_main_thread():
            raise RuntimeError("rng_seed: off the main thread; nothing was written")
        _h.rng_seed(_random_seed_key(seed))

    def GetTimeSinceFrameStart(self) -> float:
        """Seconds since the current frame started. Phase 1 doesn't
        run a frame timer, so this returns 0.0 — SDK preprocessors
        (SelectTarget) compare this against a `dEndTime` budget; with a
        generous deadline the always-zero return keeps work in-budget."""
        return 0.0


_app_surface.install_root(_SystemWrapper)
g_kSystemWrapper = _SystemWrapper()

# ── Event-type constants ────────────────────────────────────────────────────
# Task 5 (q13 constant-surface sweep) deleted the invented assignments here:
# the 145 event-type names this block used to hand-number are now applied
# from the measured table (engine/appc/constants_generated.py) via
# App.py's `apply_constants(..., correct_existing=CORRECT_EXISTING)` call
# below, where CORRECT_EXISTING covers every ET_ name the q13 dump supplies.
#
# Two names below survive by hand because the dump does NOT carry them —
# they are Dauntless-only events with no BC counterpart. Both values are
# well under BC's measured ET_ band (BC's smallest real ET_ values start at
# ET_KEYBOARD = 0x30002; every other real ET_ constant is 0x800000+), so
# neither can ever collide with a future, more complete measurement.

# Fired once the Game's pre-load (asset streaming) finishes. SDK Game.py binds
# Game_SetPreLoadDoneEvent to store an event the engine posts when loading is
# done; the QuickBattle boot chain (Game.LoadEpisode -> Episode.LoadMission)
# uses it to drive the synchronous mission-start cascade. Not in the q13 dump.
ET_PRELOAD_DONE = 108

# ── FloatRangeWatcher condition event ─────────────────────────────────────────
# Crossing event broadcast by a power subsystem's battery watcher when the
# main/backup battery fraction crosses a registered threshold. The SDK
# allocates this via UtopiaModule_GetNextEventType (Conditions/
# ConditionPowerBelow.py:21); Dauntless assigns its own stable ET_* int. Not
# in the q13 dump.
ET_POWER_FRACTION_CHANGED = 1075

_next_event_type_id = 1200  # _EVENT_TYPE_FLOOR

# Dauntless's own fixed event ints inside the allocator's range (our design):
# ET_KEYBOARD_EVENT, the Tactical weapon-command fallback, and the action
# sequence plumbing (engine/appc/{events,weapon_tactical_commands,actions}.py).
# The counter is never reset (modules stay imported, so a number an SDK module
# took at import must never be issued again; not by a mission swap, not by the
# per-test conftest reset), so it can climb to these, and over a long process
# (a one-process pytest run) to BC's own fixed ET_* values (131075 = 0x20003
# and up): the allocator skips those too, every int App ET_* constant at or
# above the floor (_fixed_event_types).
_RESERVED_EVENT_TYPES = frozenset((0x1000, 0x1400, 0x5E01, 0x5E02, 0x5E03))
_EVENT_TYPE_FLOOR = 1200

# (len(globals()) when built, the set): rebuilt when App's namespace grows or
# shrinks, so a constant set after the first allocation is skipped as well.
_fixed_event_types_cache = (-1, frozenset())


def _fixed_event_types() -> frozenset:
    """Every int App ET_* value at or above the allocator's floor, plus
    _RESERVED_EVENT_TYPES. Built lazily (after constants_apply has run at
    import end) and rebuilt when App's namespace changes size."""
    global _fixed_event_types_cache
    import builtins
    g = builtins.globals()   # App binds its own `globals` (SWIG's cvar)
    size, fixed = _fixed_event_types_cache
    if size != len(g):
        fixed = _RESERVED_EVENT_TYPES | frozenset(
            v for k, v in list(g.items())
            if k.startswith("ET_") and type(v) is int and v >= _EVENT_TYPE_FLOOR)
        _fixed_event_types_cache = (len(g), fixed)
    return fixed


def Game_GetNextEventType() -> int:
    global _next_event_type_id
    fixed = _fixed_event_types()
    while _next_event_type_id in fixed:
        _next_event_type_id += 1
    result = _next_event_type_id
    _next_event_type_id += 1
    return result


Mission_GetNextEventType = Game_GetNextEventType
Episode_GetNextEventType = Game_GetNextEventType
# Module-level alias used by AI/Compound/, Conditions/, MainMenu/ scripts:
#   ET_X = App.UtopiaModule_GetNextEventType()
# SDK App.py:10687 binds this to Appc.UtopiaModule_GetNextEventType — same
# event-id allocator under the hood as the Game/Mission/Episode forms above.
UtopiaModule_GetNextEventType = Game_GetNextEventType


def UtopiaModule_ConvertGameUnitsToKilometers(fGameUnits) -> float:
    """BC's single display-boundary unit conversion (SDK App.py:10662).

    Everything spatial inside the engine is in game units; only the UI
    converts. SDK callers: BridgeHandlers.py:1389 (the helm officer's
    "<impulse> : <speed> kph" tooltip) and the range readouts.

    Undefined, this resolved to a truthy App._NamedStub whose int() coerces to
    0 — so the tooltip's `str(int(fVel))` printed 0 for EVERY speed, however
    fast the ship was going. Silent by construction; heatmap rank 63, 256 hits
    over 23/233 runs. It also cost diagnostic time: a "2 : 0 kph" reading while
    undocking from Starbase 12 was taken as evidence the ship was stationary,
    when only the readout was dead.

    The factor is not a guess in the other direction either — engine/units.py
    was DERIVED from this call site (a Galaxy's SetMaxSpeed(6.3) GU/s shows as
    3969 kph in stock BC ⇒ 1 GU = 175 m), so both sides share one constant and
    cannot drift.

    ⚠️ The association order is deliberate and load-bearing, not style. The SDK
    caller TRUNCATES (`str(int(fVel))`), so a last-bit rounding error one below
    the true value costs a whole displayed km/h. `gu * 0.175` makes 6.3 GU/s
    print as 3968, not BC's 3969, because 1.1025*3600 evaluates to
    3968.9999999999995. Dividing first keeps all four checked speeds landing on
    BC's integers; test_convert_game_units_to_kilometers.py pins them. If you
    refactor this line, re-run that test rather than assuming the algebra is
    equivalent — in floating point it is not.
    """
    from engine.units import GU_TO_M
    return float(fGameUnits) / 1000.0 * GU_TO_M

# ── Player hardpoint file (set by MissionLib.CreatePlayerShip) ─────────────────
_player_hardpoint_filename: "str | None" = None


def Game_GetPlayerHardpointFileName() -> "str | None":
    return _player_hardpoint_filename


def Game_SetPlayerHardpointFileName(filename: str) -> None:
    global _player_hardpoint_filename
    _player_hardpoint_filename = filename


# ── UtopiaModule ───────────────────────────────────────────────────────────────

class _UtopiaModule:
    # BC's UtopiaModule surface we do not implement: _NamedStubs.
    _app_stub_factory = staticmethod(_named_stub_method)

    def __init__(self):
        # Friendly-fire damage accumulator: tracks recent unintended-friendly
        # damage dealt by the player (MissionLib.py:3722-3724).  Crew comments
        # ("Friendly Fire") fire when this exceeds a threshold; SDK clears it
        # to 0 between missions.  Float (damage units), default 0.
        self._friendly_fire = 0.0
        # Maximum permitted friendly-fire accumulation before the full reaction
        # (MissionLib.py SetMaxFriendlyFire; read back as GetFriendlyFireTolerance).
        # 5000.0 is the ENGINE DEFAULT, decoded from a real BC save taken in E8M1
        # — a mission that sets neither this nor the warning points, so the saved
        # values ARE the defaults (docs/reference/engine/
        # bcs-save-format.md, preamble scalars 1 and 3).
        #
        # This default is load-bearing, not cosmetic. MissionLib:3727 reads
        #     if total >= tolerance: GAME_OVER  elif <crossed a warning>: REPORT
        # so a 0 tolerance makes the first branch always win and the REPORT
        # unreachable — which silently killed the XO's friendly-fire warning in
        # QuickBattle (it sets warning points but never a tolerance).
        self._friendly_fire_max = 5000.0
        # Threshold below the max that triggers the warning ("watch your fire")
        # rather than the full violation (MissionLib.py SetFriendlyFireWarningPoints).
        # 300.0 is the engine default from the same save; QuickBattle.py:770
        # setting exactly 300 corroborates it.
        self._friendly_fire_warning_points = 300.0
        # Tractor-time accumulator: seconds the player has held a friendly
        # ship in tractor (MissionLib.py:3870-3873).  Triggers warnings when
        # held too long.  Float (seconds), default 0.
        self._friendly_tractor_time = 0.0
        # Captain name — saved in BCS save filenames (MissionLib.py:2801) and
        # shown in UI.  Default "Picard" matches the BC default profile.
        self._captain_name = "Picard"
        # Per-torpedo-type ammo economy. Keys are TorpedoSystem ammo-type
        # indices, values are int counts. -1 is the SDK sentinel for
        # "unset / unlimited"; getters return it for unseen types so
        # DockWithStarbase (Actions/ShipScriptActions.py:382-395) sees the
        # same default as the original engine.
        self._max_torpedo_load: dict = {}
        self._starbase_torpedo_load: dict = {}
        # Multiplayer object-ID policy (Multi1.py sets 1 before building its
        # asteroid field). Stored only: the headless engine has no client ID
        # ranges for it to change.
        self._ignore_client_id_for_object_creation = 0

    def SetIgnoreClientIDForObjectCreation(self, value) -> None:
        self._ignore_client_id_for_object_creation = int(value)

    def IsIgnoreClientIDForObjectCreation(self) -> int:
        return self._ignore_client_id_for_object_creation

    # GetGameTime is a C method descriptor (g_kTimerManager.get_time(), the
    # manager looked up at call time): engine/appc/c_getters.py.

    def SetCurrentFriendlyFire(self, value) -> None:
        self._friendly_fire = float(value)

    def GetCurrentFriendlyFire(self) -> float:
        return self._friendly_fire

    def SetMaxFriendlyFire(self, value) -> None:
        self._friendly_fire_max = float(value)

    def GetMaxFriendlyFire(self) -> float:
        return self._friendly_fire_max

    def GetFriendlyFireTolerance(self) -> float:
        """SWIG's asymmetric getter for the SetMaxFriendlyFire value
        (sdk/.../App.py:3259-3260). MissionLib.FriendlyFireHandler:3726 reads
        the game-over ceiling back through THIS name, not GetMaxFriendlyFire."""
        return self._friendly_fire_max

    def SetFriendlyFireWarningPoints(self, value) -> None:
        self._friendly_fire_warning_points = float(value)

    def GetFriendlyFireWarningPoints(self) -> float:
        return self._friendly_fire_warning_points

    def SetFriendlyTractorTime(self, value) -> None:
        self._friendly_tractor_time = float(value)

    def GetFriendlyTractorTime(self) -> float:
        return self._friendly_tractor_time

    def SetCaptainName(self, name) -> None:
        self._captain_name = str(name)

    def GetCaptainName(self):
        # SDK chains .GetCString() on the result — return _TGString so the
        # downstream call resolves on a real method, not a _NamedStub.
        return _TGString(self._captain_name)

    # ── Multiplayer state ────────────────────────────────────────────────────
    # The headless harness never enters network play; all three accessors
    # report the single-player offline state.  Real multiplayer requires the
    # network stack which is Phase 2.
    def IsHost(self) -> int: return 0
    def IsClient(self) -> int: return 0
    def IsMultiplayer(self) -> int: return 0
    def GetNetwork(self): return None  # SDK callers guard with `if pNetwork:`

    # ── Save/Load delegation ────────────────────────────────────────────────
    # The actual save/load machinery lives in engine.appc.save_load.SaveLoadManager;
    # UtopiaModule just delegates so the SDK call surface
    # (g_kUtopiaModule.SaveToFile etc.) stays unchanged.
    def SaveToFile(self, filename) -> int:
        return _save_load_manager.SaveToFile(filename)

    def LoadFromFile(self, filename) -> int:
        return _save_load_manager.LoadFromFile(filename)

    def SaveMissionState(self) -> int:
        return _save_load_manager.SaveMissionState()

    def LoadMissionState(self, module_name) -> int:
        return _save_load_manager.LoadMissionState(module_name)

    def SetLoadFromFileName(self, filename) -> None:
        _save_load_manager.SetLoadFromFileName(filename)

    def SetInternalLoadFileName(self, filename) -> None:
        _save_load_manager.SetInternalLoadFileName(filename)

    def GetSaveFilename(self):
        return _save_load_manager.GetSaveFilename()

    def GetLoadFilename(self):
        return _save_load_manager.GetLoadFilename()

    # ── Torpedo economy ─────────────────────────────────────────────────────
    # MissionLib.SetMaxTorpsForPlayer / SetTotalTorpsAtStarbase write here at
    # mission init; Actions.ShipScriptActions.DockWithStarbase reads on dock.
    def SetMaxTorpedoLoad(self, iType, iNumTorps) -> None:
        self._max_torpedo_load[int(iType)] = int(iNumTorps)

    def GetMaxTorpedoLoad(self, iType) -> int:
        return self._max_torpedo_load.get(int(iType), -1)

    def SetCurrentStarbaseTorpedoLoad(self, iType, iNumTorps) -> None:
        self._starbase_torpedo_load[int(iType)] = int(iNumTorps)

    def GetCurrentStarbaseTorpedoLoad(self, iType) -> int:
        return self._starbase_torpedo_load.get(int(iType), -1)

    # Event-type allocator on the UtopiaModule receiver as well, matching the
    # SDK pattern App.g_kUtopiaModule.GetNextEventType() (in addition to the
    # module-level App.UtopiaModule_GetNextEventType form).
    def GetNextEventType(self) -> int:
        return Game_GetNextEventType()

# The table's GetGameTime for _UtopiaModule, from the moment the class exists
# (Stage 4a): engine/appc/c_getters.py.
_c_getters.install(_UtopiaModule)
# Then BC's surface as stubs (Stage 4d), around the real methods and getters.
_app_surface.install_root(_UtopiaModule)

_save_load_manager = SaveLoadManager()
g_kUtopiaModule = _UtopiaModule()


# ── Typed event objects ────────────────────────────────────────────────────────
# SDK scripts create these, store a typed value via Set*, then pass the event
# to a handler which reads it back via Get*, so they need real storage.

def _app_stub_method(name):
    """_TGTypedEvent's stub for BC method `name` (installed by
    engine/core/app_surface.py for every BC name the class does not
    implement): a truthy App._Stub, as its old catch-all __getattr__
    answered (Stage 4d removed it; a name BC's event class never had,
    underscore names included, raises AttributeError, as in BC)."""
    fn = _APP_STUB_METHODS.get(name)
    if fn is None:
        def fn(self, *args, **kwargs):
            if stub_telemetry.ENABLED:
                stub_telemetry.record_attr(type(self).__name__, name)
            return _Stub()
        fn = _APP_STUB_METHODS[name] = _app_surface.mark(fn, name, "an App._Stub")
    return fn


_APP_STUB_METHODS = {}


class _TGTypedEvent:
    """Base for Int/String/Float event objects."""
    # BC's TGEvent surface (and each subclass's) we do not implement.
    _app_stub_factory = staticmethod(_app_stub_method)

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        _app_surface.install(cls)

    def __init__(self):
        self._event_type = 0
        self._destination = None
        self._source = None
    # GetEventType, GetDestination and GetSource are C method descriptors:
    # engine/appc/c_getters.py.
    def SetEventType(self, t): self._event_type = t
    def SetDestination(self, d): self._destination = d
    # Undefined (falling through to a catch-all __getattr__'s _Stub) until 2026-09-19:
    # SetSource was a no-op stub call and GetSource always returned a fresh,
    # non-None _Stub — silent because these route through THIS module's own
    # _Stub, not engine.core.stub_telemetry, so it never surfaced on the
    # heatmap. MissionLib.ConditionChangedRedirect (:2536) does
    # App.TGCondition_Cast(pEvent.GetSource()) — with GetSource() a stub, the
    # cast always returned None and the redirect silently never fired,
    # independent of the TGCondition_Cast gap itself. engine/appc/ai.py
    # (TGCondition.SetStatus), ai_driver.py, bridge_officers.py and
    # float_range_watcher.py already called SetSource on these events and
    # relied on it silently doing nothing.
    def SetSource(self, s): self._source = s

_c_getters.install(_TGTypedEvent)  # its table getters (Stage 4a)
_app_surface.install_root(_TGTypedEvent)  # then BC's surface as stubs (4d)

class _TGIntEvent(_TGTypedEvent):
    def __init__(self): super().__init__(); self._val = 0
    def SetInt(self, v): self._val = int(v) if not isinstance(v, _Stub) else 0
    def GetInt(self): return self._val

class _TGStringEvent(_TGTypedEvent):
    def __init__(self): super().__init__(); self._val = ""
    def SetString(self, v): self._val = str(v) if not isinstance(v, _Stub) else ""
    def GetString(self): return _TGString(self._val)
    def GetCString(self): return self._val

class _TGFloatEvent(_TGTypedEvent):
    def __init__(self): super().__init__(); self._val = 0.0
    def SetFloat(self, v): self._val = float(v) if not isinstance(v, _Stub) else 0.0
    def GetFloat(self): return self._val

def TGIntEvent_Create(): return _TGIntEvent()
def TGStringEvent_Create(): return _TGStringEvent()
def TGFloatEvent_Create(): return _TGFloatEvent()


# ── NiPoint2 — 2-float (x, y) value used by layout helpers ───────────────────
# SDK TacticalMenuHandlers.CreateOrdersStatusDisplay:
#   kSize = App.NiPoint2(0.0, 0.0)
#   pPopupMenu.GetDesiredSize(kSize)
#   pPane.Resize(kSize.x, ...)
class NiPoint2:
    def __init__(self, x: float = 0.0, y: float = 0.0):
        self.x = float(x)
        self.y = float(y)


# ── TGColorA — 4-float RGBA value (NetImmerse NiColorA) ───────────────────────
# Hardpoint scripts and Tactical/Projectiles/* allocate these to hold shield-
# glow / weapon / torpedo / UI panel tints, then hand them to engine setters
# such as ShieldProperty.SetShieldGlowColor and pTorp.CreateTorpedoModel.
# Both method (SetRGBA/GetR/...) and attribute (kColor.r = 0.0) forms are used
# in the SDK; UITree.py:292 reads via attribute, StylizedWindow.py writes via
# attribute, hardpoints write via SetRGBA.
class TGColorA:
    def __init__(self, r=0.0, g=0.0, b=0.0, a=0.0):
        self.r = float(r)
        self.g = float(g)
        self.b = float(b)
        self.a = float(a)

    def SetRGBA(self, r, g, b, a):
        self.r = float(r); self.g = float(g)
        self.b = float(b); self.a = float(a)

    def SetR(self, v): self.r = float(v)
    def SetG(self, v): self.g = float(v)
    def SetB(self, v): self.b = float(v)
    def SetA(self, v): self.a = float(v)

    def GetR(self): return self.r
    def GetG(self): return self.g
    def GetB(self): return self.b
    def GetA(self): return self.a

    def ScaleRGB(self, k):
        k = float(k)
        self.r *= k; self.g *= k; self.b *= k

    def Copy(self, other):
        self.r = other.r; self.g = other.g
        self.b = other.b; self.a = other.a


# ── NiColorA — NetImmerse RGBA colour; alias and named constants ───────────────
# TGColorA (above) and NiColorA are the same layout in BC.  EngineerMenuHandlers
# and several art scripts write colour attributes using the NiColorA name.
NiColorA = TGColorA   # same implementation; different BC module name
NiColorA_BLACK = NiColorA(0.0, 0.0, 0.0, 1.0)
NiColorA_WHITE = NiColorA(1.0, 1.0, 1.0, 1.0)

# ── STButton colours referenced in TacticalMenuHandlers ──────────────────────
# TacticalMenuHandlers.OverrideButtonColors uses these module-level colour
# constants.  Headless: real NiColorA objects with reasonable defaults; the
# exact RGBA values are irrelevant because dauntless never renders them.
g_kSTMenu2NormalBase    = NiColorA(0.5, 0.5, 0.5, 1.0)
g_kSTMenu2HighlightedBase = NiColorA(0.8, 0.8, 0.8, 1.0)
g_kSTMenu2Disabled      = NiColorA(0.3, 0.3, 0.3, 0.5)

# ── Radar affiliation colours (LoadInterface.py:135-140 sets these through
# SetupColor; real objects so SetupColor and readers never meet a _Stub).
# Values are the SDK's own. g_kRadarUnknownColor was a live undefined-constant
# stub (docs/stub_heatmap.md rank 182).
g_kRadarFriendlyColor = NiColorA(80.0 / 255.0, 112.0 / 255.0, 230.0 / 255.0, 1.0)
g_kRadarEnemyColor    = NiColorA(216.0 / 255.0, 43.0 / 255.0, 43.0 / 255.0, 1.0)
g_kRadarNeutralColor  = NiColorA(1.0, 1.0, 0.68627, 1.0)
g_kRadarUnknownColor  = NiColorA(127.5 / 255.0, 127.5 / 255.0, 127.5 / 255.0, 1.0)

# ── App.globals — Appc.globals namespace (SDK App.py:13178). PowerDisplay and
# the engineering UI read indents + colours through it; colour values are
# LCARS approximations from the original UI (cosmetic — CEF restyles).
# NOTE: assigning globals = _AppcGlobals() shadows the builtin inside this
# module.  Capture _py_globals first so __getattr__'s memoize path still works.
_py_globals = globals  # preserve builtin before shadowing


class _AppcGlobals:
    DEFAULT_ST_INDENT_HORIZ = 5.0
    DEFAULT_ST_INDENT_VERT = 5.0
    g_kEngineeringWarpCoreColor      = NiColorA(0.25, 0.47, 1.00, 1.0)  # blue
    g_kEngineeringMainPowerColor     = NiColorA(1.00, 0.80, 0.20, 1.0)  # yellow
    g_kEngineeringBackupPowerColor   = NiColorA(1.00, 0.30, 0.15, 1.0)  # red
    g_kEngineeringEnginesColor       = NiColorA(0.85, 0.45, 0.95, 1.0)
    g_kEngineeringShieldsColor       = NiColorA(0.65, 0.55, 0.95, 1.0)
    g_kEngineeringWeaponsColor       = NiColorA(0.95, 0.60, 0.25, 1.0)
    g_kEngineeringSensorsColor       = NiColorA(0.95, 0.90, 0.30, 1.0)
    g_kEngineeringCloakColor         = NiColorA(0.95, 0.55, 0.20, 1.0)
    g_kEngineeringTractorColor       = NiColorA(0.95, 0.40, 0.55, 1.0)
    g_kEngineeringCtrlBkgndLineColor = NiColorA(0.30, 0.30, 0.30, 1.0)
    # LCARS interface-chrome border (QuickBattle ship-menu bar, StylizedWindow
    # frames). SDK App.py exports it at globals scope; exact Appc RGBA is not
    # recoverable, so a neutral LCARS-blue placeholder — headless never renders it.
    g_kInterfaceBorderColor          = NiColorA(0.60, 0.70, 1.00, 1.0)


globals = _AppcGlobals()
# SDK App.py re-exports the colours at module level (lines 13994-14003).
g_kEngineeringWarpCoreColor      = globals.g_kEngineeringWarpCoreColor
g_kEngineeringMainPowerColor     = globals.g_kEngineeringMainPowerColor
g_kEngineeringBackupPowerColor   = globals.g_kEngineeringBackupPowerColor
g_kEngineeringEnginesColor       = globals.g_kEngineeringEnginesColor
g_kEngineeringShieldsColor       = globals.g_kEngineeringShieldsColor
g_kEngineeringWeaponsColor       = globals.g_kEngineeringWeaponsColor
g_kEngineeringSensorsColor       = globals.g_kEngineeringSensorsColor
g_kEngineeringCloakColor         = globals.g_kEngineeringCloakColor
g_kEngineeringTractorColor       = globals.g_kEngineeringTractorColor
g_kEngineeringCtrlBkgndLineColor = globals.g_kEngineeringCtrlBkgndLineColor
g_kInterfaceBorderColor          = globals.g_kInterfaceBorderColor

# ── Ship species constants ────────────────────────────────────────────────────
# Used by WeaponsDisplay.SetShipIcon, other art routines, and symbolic
# comparisons against ShipProperty.GetSpecies() (MissionLib.py's
# `kSpecies == App.SPECIES_GALAXY`, TacticalCharacterHandlers.py, etc.).
# Read straight from the q13 measured table — App.py is the definition site
# for these two names (no engine/ module backs them). To look one up: grep
# constants_generated.py for the quoted name, e.g.
#     grep "'SPECIES_GALAXY'" engine/appc/constants_generated.py   -> 101
# BC's real numbering is not a small dense 0..N enum: measured values run
# 0..715 across federation/klingon/romulan/cardassian/ferengi/kessok/generic
# blocks (see MODULE_CONSTANTS for the full SPECIES_* set) — only the two
# names Dauntless actually compares against are bound here.
SPECIES_GALAXY    = MODULE_CONSTANTS["SPECIES_GALAXY"]
SPECIES_SOVEREIGN = MODULE_CONSTANTS["SPECIES_SOVEREIGN"]

# ── Tactical / Engineering display widget factories ────────────────────────────
# TacticalMenuHandlers and EngineerMenuHandlers create several purely-visual
# display widgets (weapons display, ship display sub-panels, power display,
# repair pane, etc.) whose only effect on the headless menu tree is being
# registered on the TCW via Set*/Add*.  They must survive a handful of layout
# calls (GetNthChild, Resize, SetFixedSize, GetBorderWidth, …) without crashing.
#
# Implementation: each factory returns a _DisplayWidget — a minimal subclass of
# the STStylizedWindow layout sink that overrides GetNthChild to always return
# a fresh TGPane so downstream TGPane_Cast(…GetNthChild(X)) succeeds.

class _DisplayWidget:
    """Minimal layout-sink widget for tactical/engineering display areas.

    All geometry and layout calls are no-ops.  GetNthChild always returns a
    fresh TGPane so SDK patterns like TGPane_Cast(w.GetNthChild(SLOT)).Resize(…)
    never encounter None.

    GetShipID() returns None so that SDK code that does:
        pShip = ShipClass_GetObjectByID(SetClass_GetNull(), pDisplay.GetShipID())
        if pShip == None: return
    exits early without crashing.
    """
    def __init__(self, name: str = ""):
        self._name = name
        self._children: list = []

    def SetUseScrolling(self, *_a) -> None:      pass
    def SetName(self, *_a) -> None:              pass
    def GetName(self) -> str:                    return self._name
    def GetNameParagraph(self):
        from engine.appc.tg_ui.widgets import TGParagraph
        return TGParagraph(self._name)
    def SetFixedSize(self, *_a) -> None:         pass
    def SetMaximumSize(self, *_a) -> None:       pass
    def InteriorChangedSize(self, *_a) -> None:  pass
    def Layout(self, *_a) -> None:               pass
    def Resize(self, *_a) -> None:               pass
    def GetWidth(self) -> float:                 return 0.0
    def GetHeight(self) -> float:                return 0.0
    def GetBorderWidth(self) -> float:           return 0.0
    def GetBorderHeight(self) -> float:          return 0.0
    def GetMaximumWidth(self) -> float:          return 0.0
    def GetMaximumHeight(self) -> float:         return 0.0
    def GetLeft(self) -> float:                  return 0.0
    def GetTop(self) -> float:                   return 0.0
    def AlignTo(self, *_a) -> None:              pass
    def SetPosition(self, *_a) -> None:          pass
    def Move(self, *_a) -> None:                 pass
    def SetNotVisible(self, *_a) -> None:        pass
    def SetVisible(self, *_a) -> None:           pass
    def SetMinimizable(self, *_a) -> None:       pass
    def SetEnabled(self, *_a) -> None:           pass
    def ResizeUI(self, *_a) -> None:             pass
    # SDK calls GetShipID() then passes it to ShipClass_GetObjectByID to check
    # whether a real ship exists.  Return None so the pShip == None guard fires.
    def GetShipID(self):                         return None
    # GetConceptualParent: some SDK functions (EngRepairPane, WeaponsDisplay)
    # walk up the widget tree via GetParent().GetConceptualParent().  Make the
    # top-level display widget terminate that chain gracefully.
    def GetConceptualParent(self):               return self
    # GetParent: PowerDisplay.py line 275 calls pPowerDisplay.GetParent().Resize(…).
    # Return self so that Resize() no-ops cleanly.
    def GetParent(self):                         return self
    def IsMinimized(self):                       return 0

    def AddChild(self, child, *_a) -> None:
        self._children.append(child)

    def GetNthChild(self, n):
        n = int(n)
        if 0 <= n < len(self._children):
            return self._children[n]
        # Return a fresh TGPane so TGPane_Cast(…GetNthChild(SLOT)).Resize(…) works.
        from engine.appc.tg_ui.widgets import TGPane
        return TGPane()

    def GetFirstChild(self):
        return self._children[0] if self._children else None

    def __getattr__(self, name):
        # Absorb any remaining SDK calls — these widgets have dozens of
        # display-only methods we'll never enumerate exhaustively.
        return lambda *_a, **_kw: None


class WeaponsDisplay:
    """Constants for child-pane slot indices (SDK App.WeaponsDisplay.*).

    Values are bound below straight from the q13 measured table — App.py is
    the definition site for this class (no engine/ module backs it). To look
    one up: engine.appc.constants_generated.CLASS_CONSTANTS["WeaponsDisplay"],
    or at runtime `App.WeaponsDisplay.<NAME>` (grepping this file for e.g.
    "TORPEDO_PANE =" finds nothing — see the loop right after this class).

    IMPORTANT — measured BC data, not a bug: BC shares ONE class namespace
    between what our reading treated as a separate border enum and pane enum,
    so several of these DELIBERATELY ALIAS, e.g.
    TORPEDO_PANE == TOP_RIGHT_BORDER == 0 and
    GLASS == LOWER_DISRUPTOR_INDICATOR_PANE == 8. Do NOT "fix" these by
    handing out unique sequential integers again — that was this class's
    previous (wrong) state. See
    test_weapons_display_keeps_bcs_intentional_duplicates.
    """


for _wd_name, _wd_value in CLASS_CONSTANTS["WeaponsDisplay"].items():
    setattr(WeaponsDisplay, _wd_name, _wd_value)


class EngRepairPane:
    """Constants for EngRepairPane child slots (SDK App.EngRepairPane.*).

    Values are bound below straight from the q13 measured table
    (CLASS_CONSTANTS["EngRepairPane"]) — App.py is the definition site for
    this class, so there is nothing to hand-type.
    """


for _erp_name, _erp_value in CLASS_CONSTANTS["EngRepairPane"].items():
    setattr(EngRepairPane, _erp_name, _erp_value)


def WeaponsDisplay_Cast(obj) -> "_DisplayWidget | None":
    """Return obj if it is a _DisplayWidget (headless WeaponsDisplay), else None.

    SDK code does:
        pDisplay = App.WeaponsDisplay_Cast(pParent.GetConceptualParent())
        pShip = App.ShipClass_GetObjectByID(App.SetClass_GetNull(), pDisplay.GetShipID())
        if pShip == None: return

    We need WeaponsDisplay_Cast to return the _DisplayWidget so that
    GetShipID() → None → ShipClass_GetObjectByID returns None → early exit.
    """
    return obj if isinstance(obj, _DisplayWidget) else None


def WeaponsDisplay_Create(width=0.0, height=0.0) -> "_DisplayWidget":
    w = _DisplayWidget("WeaponsDisplay")
    # Pre-seed DISPLAY_PANE (slot 0) with a _BackRefPane whose GetParent()
    # returns w and GetConceptualParent() returns w.  The torpedo pane lives
    # inside that pane.  This lets ResizeTorpedoPane walk:
    #   torp_pane.GetParent()          → display_pane (_BackRefPane, is TGPane)
    #   TGPane_Cast(display_pane)      → display_pane (passes isinstance check)
    #   display_pane.GetConceptualParent() → w (_DisplayWidget)
    #   WeaponsDisplay_Cast(w)         → w
    #   w.GetShipID()                  → None
    #   ShipClass_GetObjectByID(…, None) → None
    #   if pShip == None: return       ← exits cleanly
    from engine.appc.tg_ui.widgets import TGPane

    class _SelfParentedPane(TGPane):
        """TGPane whose GetParent() returns itself and GetConceptualParent() returns the owner.

        Used for all child panes of the WeaponsDisplay display_pane so that SDK
        patterns like:
            pParent = pUpperPane.GetParent()          # → self (a TGPane)
            pParent.GetWidth()                        # → 0.0 (safe)
            pParent.GetConceptualParent()             # → owner (_DisplayWidget)
        always terminate cleanly even when TGPane_Cast is applied.
        """
        def __init__(self, owner: "_DisplayWidget"):
            super().__init__()
            self._owner = owner

        def GetParent(self):
            return self  # TGPane_Cast(self) succeeds; GetWidth()/GetHeight() → 0.0

        def GetConceptualParent(self):
            return self._owner  # WeaponsDisplay_Cast(owner) → owner; owner.GetShipID() → None

        def GetNthChild(self, n):
            # Child panes of display_pane also need to be self-parented so the
            # same GetParent chain works one level deeper.
            n = int(n)
            if 0 <= n < len(self._children):
                return self._children[n][0]
            return _SelfParentedPane(self._owner)

    class _BackRefPane(_SelfParentedPane):
        """The DISPLAY_PANE itself — GetConceptualParent returns the top-level display widget."""
        pass

    display_pane = _BackRefPane(w)
    torp_pane = _SelfParentedPane(w)
    display_pane.AddChild(torp_pane)
    w.AddChild(display_pane)
    return w


def TacWeaponsCtrl_Create(width=0.0, height=0.0) -> "_DisplayWidget":
    return _DisplayWidget("TacWeaponsCtrl")


class _BeamToggle:
    """Tractor-beam on/off toggle button state.

    BridgeHandlers.ToggleTractorBeam flips this between 0 and 1 on each click;
    the TacWeaponsCtrl reads it to decide whether to engage or disengage the
    beam.  Stands in for BC's C++ toggle widget.
    """
    def __init__(self):
        self._state = 0

    def GetState(self) -> int:
        return self._state

    def SetState(self, s) -> None:
        self._state = int(s)


class _TacWeaponsCtrl(TGEventHandlerObject):
    """Headless stand-in for BC's C++ TacWeaponsCtrl tactical-weapons widget.

    In stock BC this compiled widget owns the tractor beam-toggle button and,
    when ET_OTHER_BEAM_TOGGLE_CLICKED reaches it (re-fired by
    BridgeHandlers.ToggleTractorBeam after flipping the toggle state), engages
    or disengages the player's tractor beam.  Our renderer has no such C++
    widget, so we reproduce exactly that behaviour here — the missing link that
    makes the toggle → StartFiring path reach the tractor system.
    """
    def __init__(self):
        super().__init__()
        self._beam_toggle = _BeamToggle()
        self._cloak_toggle = _BeamToggle()
        self.AddPythonFuncHandlerForInstance(
            ET_OTHER_BEAM_TOGGLE_CLICKED, "App._tac_weapons_beam_toggled")
        self.AddPythonFuncHandlerForInstance(
            ET_OTHER_CLOAK_TOGGLE_CLICKED, "App._tac_weapons_cloak_toggled")

    def GetBeamToggle(self) -> "_BeamToggle":
        return self._beam_toggle

    def GetCloakToggle(self):
        """The cloak toggle button — or None when the player ship has no
        cloaking device.  BC's BridgeHandlers.ToggleCloak calls
        pWeapons.GetCloakToggle() and returns early on None ("Not all ships can
        cloak…"), so a non-cloak ship sees no cloak control at all."""
        import MissionLib
        player = MissionLib.GetPlayer()
        if player is None or player.GetCloakingSubsystem() is None:
            return None
        return self._cloak_toggle

    def RefreshCloakToggle(self) -> None:
        """Resync the cloak toggle button to the device's actual intent so a
        forced decloak (damaged cloak) or a scripted cloak is reflected in the
        button / power-display state — mirrors BC TacWeaponsCtrl.RefreshCloakToggle."""
        import MissionLib
        player = MissionLib.GetPlayer()
        cloak = player.GetCloakingSubsystem() if player is not None else None
        engaged = cloak is not None and bool(cloak.IsTryingToCloak())
        self._cloak_toggle.SetState(1 if engaged else 0)


_g_tac_weapons_ctrl = None


def TacWeaponsCtrl_GetTacWeaponsCtrl() -> "_TacWeaponsCtrl":
    global _g_tac_weapons_ctrl
    if _g_tac_weapons_ctrl is None:
        _g_tac_weapons_ctrl = _TacWeaponsCtrl()
    return _g_tac_weapons_ctrl


def _tac_weapons_beam_toggled(pObject, pEvent):
    """Engage/disengage the player's tractor beam to match the toggle state.

    Mirrors TacticalInterfaceHandlers.FireWeapons (StartFiring with the current
    target / StopFiring), but driven by the beam toggle rather than a held fire
    key.  Tractor lives in its own WG_TRACTOR group, untouched by the
    WG_PRIMARY→pulse fallback.
    """
    toggle = pObject.GetBeamToggle()
    import MissionLib
    player = MissionLib.GetPlayer()
    if player is None:
        return
    tractor = player.GetWeaponSystemGroup(ShipClass.WG_TRACTOR)
    if tractor is None:
        return
    if toggle.GetState():
        target = player.GetTarget()
        if target is None:
            # Nothing to grab — snap the toggle back off so the button state
            # matches the (non-)firing reality.
            toggle.SetState(0)
            return
        # The tractor is a manual-control system (the alert-level power policy
        # leaves it OFF by design — ships.py _apply_alert_power); the beam
        # toggle IS its power switch.  Power it on before firing, else
        # StartFiring bails on `not self.IsOn()`.
        if hasattr(tractor, "TurnOn"):
            tractor.TurnOn()
        tractor.StartFiring(target, None)
    else:
        tractor.StopFiring()
        if hasattr(tractor, "TurnOff"):
            tractor.TurnOff()


def ToggleTractorFromInput():
    """Flip the tractor beam toggle and engage/disengage directly.

    The keyboard path uses this instead of re-posting ET_OTHER_BEAM_TOGGLE_CLICKED
    through the tactical window: in the live engine the SDK
    BridgeHandlers.ToggleTractorBeam chain (window handler resolution +
    CallNextHandler + event re-fire) does not reliably reach the
    TacWeaponsCtrl, so we drive the same TacWeaponsCtrl logic here with no
    indirection.
    """
    ctrl = TacWeaponsCtrl_GetTacWeaponsCtrl()
    toggle = ctrl.GetBeamToggle()
    new_state = 0 if toggle.GetState() else 1
    toggle.SetState(new_state)
    # The player has no UI to pick a tractor mode, so a manual grab uses PULL:
    # draw the target in to its standoff and hold it there (the intuitive
    # tractor-beam behaviour).  Mission/AI scripts still drive HOLD/TOW/DOCK on
    # NPC ships via SetMode directly.
    if new_state:
        import MissionLib
        player = MissionLib.GetPlayer()
        if player is not None:
            tr = player.GetWeaponSystemGroup(ShipClass.WG_TRACTOR)
            if tr is not None and hasattr(tr, "SetMode"):
                tr.SetMode(TractorBeamSystem.TBS_PULL)
    _tac_weapons_beam_toggled(ctrl, None)


def _tac_weapons_cloak_toggled(pObject, pEvent):
    """Engage/disengage the player's cloak to match the toggle state — the
    engine-side stand-in for BC's C++ TacWeaponsCtrl cloak handling.

    BC's BridgeHandlers.ToggleCloak flips the toggle button then re-fires
    ET_OTHER_CLOAK_TOGGLE_CLICKED to this control; the control acts on the
    toggle state (StartCloaking when on, StopCloaking when off).  The state
    machine no-ops a redundant call, so an already-cloaked ship is unaffected
    by a spurious "on".
    """
    toggle = pObject._cloak_toggle
    import MissionLib
    player = MissionLib.GetPlayer()
    if player is None:
        return
    cloak = player.GetCloakingSubsystem()
    if cloak is None:
        toggle.SetState(0)
        return
    if toggle.GetState():
        cloak.StartCloaking()
    else:
        cloak.StopCloaking()


def ToggleCloakFromInput():
    """Flip the cloak toggle and engage/disengage directly (keyboard path).

    Mirrors ToggleTractorFromInput: the SDK BridgeHandlers.ToggleCloak window
    chain (handler resolution + CallNextHandler + event re-fire) does not
    reliably reach the TacWeaponsCtrl in our host, so the Alt+C poller drives
    the same logic here with no indirection.  No-op when the player ship has no
    cloaking device.  Resyncs the toggle to the device's real state before
    flipping, so a forced decloak (damaged cloak) doesn't leave the button stuck
    "on" and swallow the next press.
    """
    import MissionLib
    player = MissionLib.GetPlayer()
    if player is None or player.GetCloakingSubsystem() is None:
        return
    ctrl = TacWeaponsCtrl_GetTacWeaponsCtrl()
    ctrl.RefreshCloakToggle()
    toggle = ctrl._cloak_toggle
    toggle.SetState(0 if toggle.GetState() else 1)
    _tac_weapons_cloak_toggled(ctrl, None)


class EngRepairPaneWidget(_DisplayWidget):
    """The live repair-queue pane. Created by the unmodified SDK
    (EngineerMenuHandlers.py:84) and added as a child of the Engineering
    menu; CrewMenuPanel detects this class and projects the queue via
    engine.ui.eng_repair_pane.repair_pane_snapshot."""
    def __init__(self, width=0.0, height=0.0, rows=0):
        super().__init__("EngRepairPane")
        self._pane_width, self._pane_height, self._pane_rows = width, height, rows

    def GetNthChild(self, n):
        """The three list areas answer with their live contents (see
        _repair_area_pane_class); the other slots as _DisplayWidget's."""
        for name, area in _REPAIR_AREAS.items():
            if int(n) == getattr(EngRepairPane, name, None):
                return _repair_area_pane_class()(area)
        return super().GetNthChild(n)

    def IsVisible(self) -> int:
        # _DisplayWidget defines no IsVisible; its __getattr__ catch-all
        # (line ~1380) would return a lambda giving None -> bool(None) ->
        # False, which crew_menus.js treats as "skip this node entirely"
        # (visible === false check runs before the node.type check) -- the
        # pane would never render. The pane genuinely IS visible whenever it
        # exists as a child of the open Engineering menu, so this always
        # returns the SDK integer-bool true (1), matching the convention
        # used by sibling widgets (e.g. engine/appc/characters.py:69).
        return 1


def _repair_area_pane_class():
    """TGPane subclass for one of the repair pane's three list areas, built on
    first use (TGPane lives in engine.appc.tg_ui, imported late here)."""
    global _RepairAreaPane
    if _RepairAreaPane is None:
        from engine.appc.tg_ui.widgets import TGPane

        class RepairAreaPane(TGPane):
            """EngRepairPane's REPAIR_AREA / WAITING_AREA / DESTROYED_AREA:
            one child per subsystem listed there, read live from the player's
            repair queue (engine.ui.eng_repair_pane.repair_pane_snapshot, the
            same rows the crew menu draws). E2M0 counts the repair area's
            children to have Picard suggest repairs (WarbirdsWarpOut) and
            points its repair-tutorial arrows at these areas."""
            def __init__(self, area):
                super().__init__()
                self._area = area

            def _rows(self):
                from engine.ui.eng_repair_pane import repair_pane_snapshot
                return repair_pane_snapshot(Game_GetCurrentPlayer(),
                                            lambda wid, sub: None)[self._area]

            def GetNumChildren(self) -> int:
                return len(self._rows())

        _RepairAreaPane = RepairAreaPane
    return _RepairAreaPane


_RepairAreaPane = None
_g_repair_pane = None
_REPAIR_AREAS = {"REPAIR_AREA": "repair", "WAITING_AREA": "waiting",
                 "DESTROYED_AREA": "destroyed"}


def EngRepairPane_Create(width=0.0, height=0.0, n=0) -> "EngRepairPaneWidget":
    global _g_repair_pane
    pane = EngRepairPaneWidget(width, height, n)
    # Pre-seed one child (index 0 = DIVIDER) so GetNthChild(DIVIDER).Layout()
    # keeps working (SDK layout path).
    from engine.appc.tg_ui.widgets import TGPane
    pane.AddChild(TGPane())
    _g_repair_pane = pane
    return pane


def EngRepairPane_GetRepairPane() -> "EngRepairPaneWidget":
    """The live repair pane (the last one EngineerMenuHandlers created), as
    BC's singleton accessor returns it; a detached one before any exists, so
    a caller's GetNthChild(...) still answers. Without this the name fell to
    the stub and E2M0's WarbirdsWarpOut raised on
    TGPane_Cast(pane.GetNthChild(REPAIR_AREA)).GetNumChildren() (user report
    2026-11-03: the Warbirds' retreat never ran)."""
    if _g_repair_pane is None:
        return EngRepairPane_Create()
    return _g_repair_pane


# EngPowerDisplay_Create, EngPowerCtrl_GetPowerCtrl and related names are
# imported from engine.appc.tg_ui.eng_power at the top of this module.


# ── Stub call tracker ─────────────────────────────────────────────────────────
class _StubTracker:
    def __init__(self):
        self._data = {}      # {name: {mission: call_count}}
        self._mission = None

    def set_mission(self, name):
        self._mission = name

    def reset_mission(self):
        self._mission = None

    def record(self, name):
        if self._mission is None:
            return
        self._data.setdefault(name, {}).setdefault(self._mission, 0)
        self._data[name][self._mission] += 1

    def report(self):
        rows = []
        for name, missions in self._data.items():
            rows.append((name, len(missions), sum(missions.values())))
        rows.sort(key=lambda r: (-r[1], -r[2], r[0]))
        return rows

    def clear(self):
        self._data.clear()
        self._mission = None

_stub_tracker = _StubTracker()


# ── Color consumer tracker ────────────────────────────────────────────────────
import _dauntless_host as _dauntless_host_for_tracker
# Records (setter_name, mission, caller_file:line, rgba) for every stub call
# whose arg list contains a TGColorA.  Off by default — enable only when
# running the gameloop harness with --color-consumers so frame inspection
# overhead stays out of the normal path.
class _ColorConsumerTracker:
    def __init__(self):
        self._enabled = False
        # key = (name, mission, caller, rgba) → count
        self._data: dict = {}

    # The property templates' C setters test a C bool (properties_native.h):
    # every change of the state is told to it.
    def enable(self):
        self._enabled = True
        _dauntless_host_for_tracker.property_color_tracking(True)

    def disable(self):
        self._enabled = False
        _dauntless_host_for_tracker.property_color_tracking(False)

    def is_enabled(self): return self._enabled

    def record(self, name, color, caller_file, caller_line):
        if not self._enabled:
            return
        mission = _stub_tracker._mission
        if mission is None:
            return
        rgba = (color.r, color.g, color.b, color.a)
        key = (name, mission, "%s:%d" % (caller_file, caller_line), rgba)
        self._data[key] = self._data.get(key, 0) + 1

    def report(self):
        # rows sorted: most-called first, then by name
        rows = [(n, m, c, rgba, count) for (n, m, c, rgba), count in self._data.items()]
        rows.sort(key=lambda r: (-r[4], r[0], r[1], r[2]))
        return rows

    def clear(self):
        self._data.clear()


_color_consumer_tracker = _ColorConsumerTracker()


# ── Emission recorder ─────────────────────────────────────────────────────────
# Captures shuttle / probe / decoy launch events when the
# Actions.ShipScriptActions.LaunchObject hook (engine/appc/emission.py) is
# installed. Off by default; tests and the harness opt in.
class _EmissionRecorder:
    def __init__(self):
        self._enabled = False
        self._mission = None
        self._events = []

    def enable(self):
        self._enabled = True

    def disable(self):
        self._enabled = False

    def is_enabled(self):
        return self._enabled

    def set_mission(self, name):
        self._mission = name

    def reset_mission(self):
        self._mission = None

    def record(self, ship_id, emitter_name, emitter_type,
               world_position, world_forward, world_up):
        if not self._enabled:
            return
        self._events.append({
            "mission": self._mission,
            "ship_id": ship_id,
            "emitter_name": emitter_name,
            "emitter_type": emitter_type,
            "world_position": (world_position.x, world_position.y, world_position.z),
            "world_forward":  (world_forward.x,  world_forward.y,  world_forward.z),
            "world_up":       (world_up.x,       world_up.y,       world_up.z),
        })

    def events(self):
        return list(self._events)

    def clear(self):
        self._events = []


_emission_recorder = _EmissionRecorder()


# ── Fallback stub ──────────────────────────────────────────────────────────────
class _Stub:
    """Returned for any App attribute not yet implemented.

    TRUTHY (``__bool__`` returns True) and has no ``__eq__``, so ``x == 0``
    is False and ``if x:`` passes — an undefined name sails through guards
    rather than reading as absent. That is the truthiness trap the stub
    telemetry records; it is NOT falsy. Numeric coercion (`int()`/`float()`)
    collapses to 0. See docs/stub_heatmap.md.
    """
    def __getattr__(self, name):
        return _Stub()

    def __call__(self, *args, **kwargs):
        return _Stub()

    def __bool__(self):
        # Truthiness trap: an undefined name sails through `if (x):` guards.
        if stub_telemetry.ENABLED:
            name = getattr(self, "_name", None)
            stub_telemetry.record_bool(name.partition(".")[0] if name else "App")
        return True

    def __hash__(self):
        return id(self)

    def __getitem__(self, key):
        return _Stub()

    def __setitem__(self, key, value):
        pass

    def __delitem__(self, key):
        pass

    def __repr__(self):
        return "<App._Stub>"

    # Numeric operators: return 0/0.0 so arithmetic in SDK scripts doesn't crash.
    # GetRadius() / 2, position comparisons, etc. all need to produce a numeric.
    # int()==0 is the collapse trap that has caused real bugs (WC_*/KY_*
    # keyboard constants, TGUIObject.ALIGN_* before it was bound to real
    # constants) — record_coercion is the signal that surfaces it.
    def __int__(self):
        if stub_telemetry.ENABLED:
            stub_telemetry.record_coercion("int")
        return 0

    def __float__(self):
        if stub_telemetry.ENABLED:
            stub_telemetry.record_coercion("float")
        return 0.0

    def __index__(self):
        if stub_telemetry.ENABLED:
            stub_telemetry.record_coercion("index")
        return 0
    def __add__(self, o):   return o if isinstance(o, str) else 0
    def __radd__(self, o):  return o if isinstance(o, str) else 0
    def __sub__(self, o):   return 0
    def __rsub__(self, o):  return 0
    def __mul__(self, o):   return 0
    def __rmul__(self, o):  return 0
    def __truediv__(self, o):  return 0.0
    def __rtruediv__(self, o): return 0.0
    def __floordiv__(self, o):  return 0
    def __rfloordiv__(self, o): return 0
    def __mod__(self, o):   return "" if isinstance(o, (str, tuple)) else 0
    def __rmod__(self, o):  return "" if isinstance(o, (str, tuple)) else 0
    def __neg__(self):      return 0
    def __pos__(self):      return 0
    def __abs__(self):      return 0
    def __or__(self, o):    return 0
    def __ror__(self, o):   return 0
    def __and__(self, o):   return 0
    def __rand__(self, o):  return 0
    def __xor__(self, o):   return 0
    def __rxor__(self, o):  return 0
    def __lshift__(self, o): return 0
    def __rshift__(self, o): return 0
    def __invert__(self):   return 0
    # Comparison operators: always False so guards like `fRadius >= 6000` skip
    def __lt__(self, o):    return False
    def __le__(self, o):    return False
    def __gt__(self, o):    return False
    def __ge__(self, o):    return False
    def __eq__(self, o):    return isinstance(o, type(self))
    def __ne__(self, o):    return not isinstance(o, type(self))


class _NamedStub(_Stub):
    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        name = self.__dict__.get("_name", "<unknown>")
        full = f"{name}.{attr}"
        if stub_telemetry.ENABLED:
            # Split at the FIRST dot so a chained access matches the
            # heatmap's owner|attr table shape (e.g. TGUIObject.ALIGN_BL ->
            # owner=TGUIObject, attr=ALIGN_BL; deeper chains keep the rest
            # of the dotted path as a breadcrumb in attr, same as the
            # instance stub path in engine/core/ids.py).
            owner, _dot, rest = full.partition(".")
            stub_telemetry.record_attr(owner, rest)
        return _NamedStub(full)

    def __repr__(self):
        return f"<App._NamedStub {self._name!r}>"

    def __call__(self, *args, **kwargs):
        return self._call(args, 2)

    def _call(self, args, depth):
        # `depth`: the caller's frame from here (2 = whoever called the
        # callable that called this: __call__, or an explicit stub method).
        _stub_tracker.record(self._name)
        if _color_consumer_tracker.is_enabled():
            for a in args:
                if isinstance(a, TGColorA):
                    import sys as _sys
                    frame = _sys._getframe(depth)
                    _color_consumer_tracker.record(
                        self._name, a, frame.f_code.co_filename, frame.f_lineno
                    )
                    break
        return _NamedStub(f"{self._name}()")


def __getattr__(name):
    # Keyboard constants live in engine.appc.input (the generated WC_/KY_ table).
    # Surface any name it defines as App.WC_*/App.KY_* so the explicit import
    # list can never drift a key into a _NamedStub (int()==0) dead slot.  Every
    # other absent symbol — and any WC_/KY_ name the table omits (the unwired
    # CTRL_/ALT_/CAPS_ modifier variants) — still falls through to _NamedStub.
    if name[:3] in ("WC_", "KY_"):
        val = getattr(_input_consts, name, None)
        if isinstance(val, int):
            _py_globals()[name] = val   # memoize: future lookups skip __getattr__
            return val
    if stub_telemetry.ENABLED:
        stub_telemetry.record_attr("App", name)
    return _NamedStub(name)


# ── Measured constant surface ─────────────────────────────────────────────
# Every App constant q13 read out of the running original game.  Applied last
# so the real classes defined above win over synthesized ones.  Additive for
# now: `correct_existing` grows one audited family at a time (see
# docs/superpowers/plans/2026-08-31-q13-constant-surface-sweep.md).
# Task 5 lands the ET_ family: every ET_ name the dump supplies now wins
# over whatever value this module (or an import it pulls in, e.g.
# engine.appc.events) already bound.  Task 6 adds CSP_MISSION_CRITICAL and
# CSP_SPONTANEOUS -- BC's polarity is the reverse of the invented values
# (lower number = higher priority); CSP_NORMAL is already correct at 1 so
# it does not need a correction entry.  NOTE this CORRECT_EXISTING entry is
# NOT what makes App.CSP_MISSION_CRITICAL/CSP_SPONTANEOUS correct day to
# day -- App.py already imports both names directly from engine.appc.ai
# above (the real definition site), so App.CSP_* tracks ai.py's literals
# automatically. This entry is defensive/consistency only, for the case
# where some other import path binds a stale value onto this module before
# apply_constants runs. A test that wants to catch a value regression at
# the definition site must read engine.appc.ai.CSP_*, not App.CSP_*.
#
# Task 7 (keyboard families): none of WC_/KY_/KBT_/GET_/KS_ are listed here,
# for two DIFFERENT reasons discovered while building this task's mutation
# proof (see tests/unit/test_keyboard_constant_table.py):
#
#   WC_*/KY_* -- engine.appc.constants_apply.apply_constants() unconditionally
#   skips every module-scope WC_/KY_ name (its _KEYBOARD_PREFIXES check) no
#   matter what correct_existing contains, because App.py's module
#   __getattr__ already has its own dedicated WC_/KY_ resolution+memoization
#   path straight into engine.appc.input (see __getattr__ below). Listing
#   them here would be dead code.
#
#   KeyboardBinding.KBT_*/GET_* and TGKeyboardEvent.KS_* -- these ARE real
#   classes, imported into App.py BY REFERENCE (App.KeyboardBinding IS
#   engine.appc.input.KeyboardBinding, the same object, not a copy). Unlike
#   CSP_ (a module-scope int, copied by value at import time, where the
#   correct_existing entry is genuinely inert/defensive), adding a
#   class-scope name here is NOT inert: apply_constants would setattr the
#   measured value onto the shared class object whenever its current value
#   disagrees, silently healing a definition-site mutation at every fresh App
#   import -- which defeats the point of a mutation-tested regression guard.
#   Verified directly: with "KeyboardBinding.KBT_MANY_TO_MANY" temporarily
#   added here, reverting the literal in engine/appc/input.py's class body to
#   its old sequential value did NOT turn the guard test red (apply_constants
#   silently restored it on import) -- exactly the self-heal risk ruling
#   PT6-2 warns about, just via a different mechanism (shared class identity
#   rather than a copied module-scope value). The class bodies in
#   engine/appc/input.py and engine/appc/events.py are therefore the sole
#   source of truth for these four families, with no CORRECT_EXISTING
#   backstop -- if one is ever wrong, only that class body needs fixing.
#
# Task 8 (UI class constants, 47 values across thirteen families) splits the
# same way, by definition site:
#
#   WeaponsDisplay (20), EngRepairPane.DIVIDER (1), STBSF_SIZE_TO_TEXT (1),
#   SPECIES_GALAXY/SPECIES_SOVEREIGN (2) -- 24 values. App.py IS the
#   definition site for all four names (WeaponsDisplay/EngRepairPane have no
#   engine/ counterpart; STBSF_SIZE_TO_TEXT/SPECIES_* are plain module-scope
#   ints with no engine module backing them). These are therefore bound the
#   same way the CT_* object type-tags are (see the loop right after each
#   class body, and the SPECIES_*/STBSF_SIZE_TO_TEXT module-scope assignments
#   above) -- straight out of CLASS_CONSTANTS/MODULE_CONSTANTS, NOT listed
#   here. A CORRECT_EXISTING entry for a name whose class body already reads
#   the measured value at definition time would be dead code at best; the
#   review round that landed this comment found it had also let 24 literal
#   values in the WeaponsDisplay/EngRepairPane class bodies (and the
#   STBSF_SIZE_TO_TEXT docstring) go stale and misleading for a full task
#   cycle, papered over by the correction silently running underneath.
#
#   TGParagraph.TGPF_*, TGSound.LS_*, EffectController.{LOW,MEDIUM,HIGH},
#   TGModelPropertyManager.{LOCAL,GLOBAL}_TEMPLATES,
#   FloatRangeWatcher.FRW_{BELOW,BOTH}, ObjectGroup.{EXITED_SET,DESTROYED},
#   TGFrame.NO_STRETCH_LR -- 19 values -- are DELIBERATELY ABSENT from this
#   frozenset (ObjectGroupWithInfo inherits EXITED_SET/DESTROYED from
#   ObjectGroup and was never separately wrong, so it needed no edit at all).
#   Every one of these classes is a REAL class defined in an engine/ module
#   and imported into this module BY REFERENCE (e.g. App.TGSound IS
#   engine.audio.tg_sound.TGSound, the same object) -- exactly Task 7's
#   KBT_/GET_ shared-identity hazard: adding a class-scope name here would
#   setattr the corrected value onto that SAME shared class object at every
#   fresh App import, silently healing over a future regression in the class
#   body's own literal before any guard test could see it. Their engine/
#   class bodies (engine/appc/tg_ui/widgets.py, engine/audio/tg_sound.py,
#   engine/appc/particles.py, engine/appc/properties.py,
#   engine/appc/float_range_watcher.py, engine/appc/objects.py) are the sole
#   source of truth; App.<Class>.<CONST> already reflects them by identity,
#   with no CORRECT_EXISTING backstop needed or wanted.
#
#   TGUIObject.ALIGN_* (3 values) is ALSO deliberately absent, for a
#   different and more serious reason found while building this task.
#   App.TGUIObject.ALIGN_UR/ALIGN_BL/ALIGN_BR are plain int COPIES of
#   engine.appc.tg_ui.layout's own ALIGN_* module constants (TGUIObject is
#   defined right here, not a shared class), and that layout module's
#   ANCHOR_FRACTIONS dict is keyed BY THOSE SAME INTEGERS to resolve every
#   AlignTo() call in the widget layout resolver
#   (engine/appc/tg_ui/widgets.py TGPane._resolve_child_rect). layout.py
#   used a 9-point compass numbering (ALIGN_UL=0 .. ALIGN_BR=8) for a richer
#   anchor set BC's real 4-anchor enum doesn't have. Naively setattr-ing
#   BC's measured UR=1/BL=2/BR=3 onto TGUIObject here, while
#   ANCHOR_FRACTIONS stayed keyed on layout.py's old 0..8 numbering, would
#   have made ALIGN_UR collide with layout's own ALIGN_UC(1), ALIGN_BL
#   collide with layout's old ALIGN_UR(2), and ALIGN_BR collide with
#   layout's ALIGN_CL(3) -- silently resolving every "align bottom-left" SDK
#   call (e.g. Tactical/Interface/TacticalControlWindow.py's
#   AlignTo(pane, App.TGUIObject.ALIGN_BL, App.TGUIObject.ALIGN_UL, 0)) to a
#   DIFFERENT anchor's fraction than the one requested -- a real, silent
#   layout corruption across the whole UI, not merely a documentation risk.
#   Fixed instead at the true numeric source, engine/appc/tg_ui/layout.py:
#   BC's four measured anchors (UL/UR/BL/BR) now use BC's own 0/1/2/3, and
#   the five anchors BC doesn't have (UC/CL/CC/CR/BC -- internal-only, no
#   SDK caller ever reaches them through App.TGUIObject) were shifted to
#   non-colliding slots 4-8. TGUIObject's `ALIGN_X = _tg_ui_layout.ALIGN_X`
#   copies then pick up the corrected values automatically, with
#   ANCHOR_FRACTIONS staying internally self-consistent by construction.
# Only the two families with a genuine self-heal risk stay here: ET_* and
# CSP_* are copied-by-value module-scope ints whose definition sites live
# elsewhere (engine.appc.events / engine.appc.ai) and could independently
# drift. Every other family this sweep corrected is bound directly from
# CLASS_CONSTANTS/MODULE_CONSTANTS at its own definition site (see the Task
# 8/9 comments above) and deliberately does NOT appear here.
CORRECT_EXISTING: frozenset[str] = frozenset(
    [n for n in MODULE_CONSTANTS if n.startswith("ET_")]
    + ["CSP_MISSION_CRITICAL", "CSP_SPONTANEOUS"]
)

apply_constants(
    sys.modules[__name__], MODULE_CONSTANTS, CLASS_CONSTANTS, DEVIATIONS,
    correct_existing=CORRECT_EXISTING, named_stub_factory=_NamedStub,
)

# DebrisChunk's getters are C method descriptors too (Stage 11+12 Task C2):
# its module is imported here so install_all finds the class (nothing App
# imports above reaches it).
from engine.appc import debris_chunk as _debris_chunk  # noqa: E402,F401

# The App getters that are C method descriptors (native App layer Stage 4a;
# engine/appc/c_getters.py): each defining module installed its own right
# after the class body; this checks every one is in place (raises if not).
_c_getters.install_all()

# BC's own surface as explicit stubs (Stage 4d; engine/core/app_surface.py):
# each class got its stubs when it was defined; this checks every App class
# names its BC class (or is engine-only) and that no stub shadows a real
# method (raises if one does: boot fails loudly).
_app_surface.verify()
