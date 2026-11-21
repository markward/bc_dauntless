"""TGModelProperty hierarchy + manager.

See docs/superpowers/specs/2026-05-08-model-property-manager-design.md; the
templates are native objects since C runtime phase 2 Task 7
(native/src/host/properties_native.h).
"""
import _dauntless_host as _h

from engine.appc import c_getters as _c_getters
from engine.core.ids import TGObject

#: The mask TGModelProperty puts on a name a base defines (C:
#: _dauntless_host.PropertyMask; properties_native.h THE MASK): a read raises
#: AttributeError, so the data bag answers the name, as it did before
#: TGModelProperty was a TGObject (C runtime phase 2 Task 5).
_BagFallthrough = _h.PropertyMask

#: read_indexed_setter_args(prop, field, index) -> tuple | None: the trailing
#: args of the last ``Set<field>(index, *args)`` -- the multi-component
#: indexed setters (``SetGlowRegionPosition(0, x, y, z)``) a plain
#: ``Get<field>(0)`` cannot read back -- last write winning; None when never
#: set, or for an object that is no property template. The C read of the
#: template's data bag (properties_native.h THE CATCH-ALL).
read_indexed_setter_args = _h.property_indexed_args


class TGModelProperty(TGObject):
    """BC's TGModelProperty, a TGObject (as BC's is: app_surface_generated),
    and a native object (C runtime phase 2 Task 7; native/src/host/
    properties_native.h): ``__init__`` (C) makes the template's record, the
    combat mirror's Property row (dauntless/combat/mirror.h THE NATIVE
    PROPERTY OBJECT), and every App method of this class and its 28
    subclasses is a C method from the property method table
    (native/src/host/methods/property.def). Its ``__getattr__`` (C) is the
    data bag: a missing ``Set<F>(*args)`` stores ``args[-1]`` under ``(F,
    args[:-1])`` in the instance-dict mapping, ``Get<F>(*args)`` reads it
    (None unset), any other missing name raises AttributeError.

    The property surface is its own (unchanged by the TGObject base): no BC
    stub surface is installed on the property classes (``_app_surface_bag``:
    TGObject.__init_subclass__ skips them), every inherited TGObject name is
    masked (PropertyMask) so the bag serves it, and ``__init__`` does not run
    TGObject's (no object id, no strong id registry entry: a template lives
    exactly as long as Python holds it)."""

    # TGObject.__init_subclass__: no app-surface stubs on the property
    # classes; the data-bag catch-all is their surface (our design).
    _app_surface_bag = True


_c_getters.install(TGModelProperty)


def _mask_inherited_names(installed=None) -> None:
    """Mask, on TGModelProperty, every public name a base defines (TGObject's
    C methods and BC stubs), so the data-bag catch-all answers it
    (PropertyMask), and drop a mask whose name no base defines any more.
    Run at import and after every c_getters.install of a base (`installed`):
    a name installed on TGObject later is masked then, never shadowing the
    bag (C runtime phase 2 Task 6; the mask was a one-time snapshot)."""
    if installed is not None and installed not in TGModelProperty.__mro__[1:]:
        return
    want = {n for base in TGModelProperty.__mro__[1:] if base is not object
            for n in vars(base) if not n.startswith("_")}
    own = vars(TGModelProperty)
    for name in [n for n, v in own.items()
                 if isinstance(v, _BagFallthrough) and n not in want]:
        type.__delattr__(TGModelProperty, name)
    for name in sorted(want):
        if name not in own:
            type.__setattr__(TGModelProperty, name, _BagFallthrough(name))


_mask_inherited_names()
_c_getters.after_install(_mask_inherited_names)


# ── Subclass hierarchy ────────────────────────────────────────────────────────
# Every class body holds its BC class constants and its method table's
# install only: the methods (typed members, the BC bag names) are C
# (methods/property.def; the record's members, dauntless/combat/
# property_members.h). A class's methods sit where the deleted Python
# methods sat, so the surface is unchanged; where that is not BC's own class
# the .def marks the entry EXTENSION.

class PositionOrientationProperty(TGModelProperty):
    """Bare-position / orientation property: viewscreen anchors,
    first-person camera mounts (SDK App.py:9106-9107: SetOrientation(forward,
    up, right) and SetPosition(TGPoint3))."""


class ObjectEmitterProperty(PositionOrientationProperty):
    """Emitter point on a hull (shuttle / probe / decoy launch position):
    position, orientation and the emitted object type, read back by the
    LaunchObject action."""

    OEP_UNKNOWN = 0
    OEP_SHUTTLE = 1
    OEP_PROBE   = 2
    OEP_DECOY   = 3


class EffectEmitterProperty(PositionOrientationProperty):
    """Base of BC's effect emitter points (SDK App.py:9872, CT 0x8141). The
    Smoke / Spark / Explode subclasses are bridge-interior damage-effect
    spawn points (placement-only until bridge damage effects are built)."""


class SmokeEmitterProperty(EffectEmitterProperty):
    """CT 0x8142 — SDK App.py:9889."""


class SparkEmitterProperty(EffectEmitterProperty):
    """CT 0x8143 — SDK App.py:9906."""


class ExplodeEmitterProperty(EffectEmitterProperty):
    """CT 0x8144 — SDK App.py:9923."""


class BlinkingLightProperty(EffectEmitterProperty):
    """A ship running light (CT 0x8145, SDK App.py:9940-9968). Defaults are
    the binary constructor's (FUN_0067B590): Radius 0.1, Period 3.0,
    Duration 1.0, no texture, white. How the lights render, and why it
    departs from BC: docs/superpowers/specs/2026-10-14-ship-running-lights-
    design.md."""


class EngineGlowProperty(TGModelProperty):
    pass


class SubsystemProperty(TGModelProperty):
    """A subsystem template: targetable (default 1), the damage display's
    Position2D, and the WeaponsDisplay icon descriptors (hoisted from
    WeaponProperty / EnergyWeaponProperty so every subsystem property's copy
    reads one typed value; the icon number is the arc-icon number, unrelated
    to the DamageDisplay glyph, which comes from the subsystem class)."""


class HullProperty(SubsystemProperty):
    pass


class PowerProperty(SubsystemProperty):
    pass


class WeaponProperty(SubsystemProperty):
    """Base of every emitter template: the per-emitter body-frame basis
    (Direction = firing axis, default +Y; Up, +Z; Right = Forward x Up, +X),
    the damage radius factor and the weapon-group mask (Groups, 1-based ids:
    K1 reads it from the record)."""


class EnergyWeaponProperty(WeaponProperty):
    """Energy-weapon template (phasers, pulse cannons, tractors): the charge
    model (MaxCharge, MinFiringCharge, NormalDischargeRate, RechargeRate),
    the arcs (radians, full sphere by default), the strip's Length / Width
    and its texture tiling."""


class PhaserProperty(EnergyWeaponProperty):
    """Phaser-beam template: the layered colours (stored as RGBA tuples, a
    TGColorA coerced) and the BC beam geometry (galaxy.py:418-438)."""


class PulseWeaponProperty(EnergyWeaponProperty):
    """Pulse-weapon template: the charge model plus a per-shot cooldown and
    the projectile module."""


class TractorBeamProperty(PhaserProperty):
    """Tractor-beam emitter template: drawn as a textured beam exactly like
    a phaser (the PhaserProperty beam surface). Ship building routes by
    EXACT property type (ships.py _CHILD_DISPATCH), so being a PhaserProperty
    subclass does not mis-route it into a phaser bank."""


class TorpedoTubeProperty(WeaponProperty):
    """Torpedo-tube template: per-tube reload timing (ImmediateDelay,
    ReloadDelay, MaxReady)."""


class PoweredSubsystemProperty(SubsystemProperty):
    pass


class ShieldProperty(PoweredSubsystemProperty):
    FRONT_SHIELDS  = 0
    REAR_SHIELDS   = 1
    TOP_SHIELDS    = 2
    BOTTOM_SHIELDS = 3
    LEFT_SHIELDS   = 4
    RIGHT_SHIELDS  = 5
    NUM_SHIELDS    = 6


class SensorProperty(PoweredSubsystemProperty):
    pass


class RepairSubsystemProperty(PoweredSubsystemProperty):
    pass


class WeaponSystemProperty(PoweredSubsystemProperty):
    """A weapon system template: its torpedo scripts by slot (slot 0's
    launch resolved at SetTorpedoScript, native_combat.push_slot0_launch:
    the SDK projectile module is imported), its firing chains (parsed from
    the SDK's ``"<indices>;<label>;..."`` string; K1 reads them from the
    record) and AimedWeapon (property+0x51, default 0)."""

    WST_UNKNOWN = 0
    WST_PHASER  = 1
    WST_TORPEDO = 2
    WST_PULSE   = 3
    WST_TRACTOR = 4


class TorpedoSystemProperty(WeaponSystemProperty):
    """Torpedo weapon system + its ammo-slot declaration (sovereign.py:
    627-633): per slot SetMaxTorpedoes + SetTorpedoScript, then
    SetNumAmmoTypes. GetMaxTorpedoes is None for a slot never declared
    (the seeding path's "undeclared / unlimited"), a declared 0 stays 0."""


class ShipProperty(TGModelProperty):
    """Ship template: mass, model, affiliation, AI string ... (the BC bag
    names; GlobalPropertyTemplates.py, ships/Hardpoints/*.py)."""


class EngineProperty(SubsystemProperty):
    EP_IMPULSE = 0
    EP_WARP    = 1


class ImpulseEngineProperty(PoweredSubsystemProperty):
    pass


class WarpEngineProperty(PoweredSubsystemProperty):
    pass


class CloakingSubsystemProperty(PoweredSubsystemProperty):
    """Cloaking system (CloakStrength, default 100.0: the ship loader maps
    it to the cloak's transition duration)."""


for _cls in (PositionOrientationProperty, ObjectEmitterProperty,
             BlinkingLightProperty, SubsystemProperty, WeaponProperty,
             EnergyWeaponProperty, PhaserProperty, PulseWeaponProperty,
             TractorBeamProperty, TorpedoTubeProperty,
             PoweredSubsystemProperty, PowerProperty, ShieldProperty,
             SensorProperty, RepairSubsystemProperty, WeaponSystemProperty,
             TorpedoSystemProperty, ShipProperty, EngineProperty,
             ImpulseEngineProperty, CloakingSubsystemProperty):
    _c_getters.install(_cls)
del _cls

# The C __init__ (the record), __getattr__ (the data bag) and __repr__.
_h.property_install(TGModelProperty, WeaponSystemProperty)


# ── Factory functions ─────────────────────────────────────────────────────────
# SDK call sites use App.XxxProperty_Create("Name") (the SDK's
# Appc.new_XxxProperty): the class itself, so the call makes the native
# record and its shadow together, with no Python frame.

PositionOrientationProperty_Create = PositionOrientationProperty
HullProperty_Create = HullProperty
PowerProperty_Create = PowerProperty
PhaserProperty_Create = PhaserProperty
PulseWeaponProperty_Create = PulseWeaponProperty
TractorBeamProperty_Create = TractorBeamProperty
TorpedoTubeProperty_Create = TorpedoTubeProperty
ShieldProperty_Create = ShieldProperty
SensorProperty_Create = SensorProperty
RepairSubsystemProperty_Create = RepairSubsystemProperty
TorpedoSystemProperty_Create = TorpedoSystemProperty
ShipProperty_Create = ShipProperty
EngineProperty_Create = EngineProperty
ImpulseEngineProperty_Create = ImpulseEngineProperty
WarpEngineProperty_Create = WarpEngineProperty
WeaponSystemProperty_Create = WeaponSystemProperty
CloakingSubsystemProperty_Create = CloakingSubsystemProperty
ObjectEmitterProperty_Create = ObjectEmitterProperty


def ObjectEmitterProperty_Cast(obj):
    """Lenient pass-through: returns obj if it's an ObjectEmitterProperty, else None.

    Rejects _NamedStub explicitly so undefined-attribute chains don't slip
    through and keep producing stub-tracker hits.
    """
    if obj is None:
        return None
    import App
    if isinstance(obj, App._NamedStub):
        return None
    if isinstance(obj, ObjectEmitterProperty):
        return obj
    return None


EffectEmitterProperty_Create = EffectEmitterProperty
SmokeEmitterProperty_Create = SmokeEmitterProperty
SparkEmitterProperty_Create = SparkEmitterProperty
ExplodeEmitterProperty_Create = ExplodeEmitterProperty
BlinkingLightProperty_Create = BlinkingLightProperty


def _strict_cast(obj, cls):
    """obj if it is a `cls`, else None (stubs included) — the
    ObjectEmitterProperty_Cast contract, for the EffectEmitter family."""
    if obj is None:
        return None
    import App
    if isinstance(obj, App._NamedStub):
        return None
    return obj if isinstance(obj, cls) else None


def EffectEmitterProperty_Cast(obj):   return _strict_cast(obj, EffectEmitterProperty)
def SmokeEmitterProperty_Cast(obj):    return _strict_cast(obj, SmokeEmitterProperty)
def SparkEmitterProperty_Cast(obj):    return _strict_cast(obj, SparkEmitterProperty)
def ExplodeEmitterProperty_Cast(obj):  return _strict_cast(obj, ExplodeEmitterProperty)
def BlinkingLightProperty_Cast(obj):   return _strict_cast(obj, BlinkingLightProperty)


# ── TGModelPropertyManager ────────────────────────────────────────────────────
# loadspacehelper.py:90 calls ClearLocalTemplates() between ship loads, so the
# manager is genuinely stateful across hardpoint imports. App.py's singleton
# lives for the whole session.
#
# Renderer-only methods (RegisterFilter, AddFilter, ApplyFilters, etc.) are
# Phase 2 concerns; they fall through to App.py's _NamedStub via __getattr__.

class TGModelPropertyManager:
    # BC measured values (q13 dump, CLASS_CONSTANTS["TGModelPropertyManager"]
    # in engine/appc/constants_generated.py) -- swapped from the invented
    # 0/1 pairing.
    GLOBAL_TEMPLATES = 0
    LOCAL_TEMPLATES  = 1

    def __init__(self):
        self._local: dict = {}
        self._global: dict = {}

    def _store(self, scope):
        return self._local if scope == self.LOCAL_TEMPLATES else self._global

    def RegisterLocalTemplate(self, prop):
        self._local[prop.GetName()] = prop

    def RegisterGlobalTemplate(self, prop):
        self._global[prop.GetName()] = prop

    def ClearLocalTemplates(self):
        self._local.clear()

    def ClearGlobalTemplates(self):
        self._global.clear()

    def FindByName(self, name, scope):
        return self._store(scope).get(name)

    def FindByNameAndType(self, name, type_cls, scope):
        prop = self._store(scope).get(name)
        return prop if isinstance(prop, type_cls) else None

    def IsLocalTemplate(self, prop):
        return prop in self._local.values()

    def IsGlobalTemplate(self, prop):
        return prop in self._global.values()

    def RemoveTemplate(self, prop):
        self._local  = {k: v for k, v in self._local.items()  if v is not prop}
        self._global = {k: v for k, v in self._global.items() if v is not prop}


# ── TGModelPropertyInstance / TGModelPropertyList ─────────────────────────────
# SDK call sites (loadspacehelper.py:171-189) iterate the result of
# GetPropertyList()/GetPropertiesByType() via TGBeginIteration / TGGetNumItems
# / TGGetNext / TGDoneIterating / TGDestroy. TGGetNext returns an "instance"
# wrapper exposing GetProperty() to extract the underlying TGModelProperty —
# see SDK App.py:2316-2342 for reference.

class _TGModelPropertyInstance:
    def __init__(self, prop):
        self._prop = prop

    def GetProperty(self):
        return self._prop


class _TGModelPropertyList:
    def __init__(self, props):
        self._props = list(props)
        self._index = 0

    def __iter__(self):
        # Preserve Python list() compatibility for tests/non-SDK callers.
        return iter(self._props)

    def TGBeginIteration(self):
        self._index = 0

    def TGGetNumItems(self):
        return len(self._props)

    def TGGetNext(self):
        prop = self._props[self._index]
        self._index += 1
        return _TGModelPropertyInstance(prop)

    def TGDoneIterating(self):
        self._index = 0

    def TGDestroy(self):
        pass


# ── TGModelPropertySet ────────────────────────────────────────────────────────
# Holds (node_name, prop) pairs. node_name (e.g. "Scene Root") is a renderer
# concept stored but unused in Phase 1.

class TGModelPropertySet:
    def __init__(self):
        self._entries: list = []

    def AddToSet(self, node_name, prop):
        self._entries.append((node_name, prop))

    def GetPropertyList(self):
        return _TGModelPropertyList([prop for _node, prop in self._entries])

    def GetPropertiesByType(self, type_cls):
        # SDK callers pass a CT_* int type tag (CT_OBJECT_EMITTER_PROPERTY,
        # CT_SUBSYSTEM_PROPERTY, CT_POSITION_ORIENTATION_PROPERTY); engine
        # callers may pass the Property class directly. Resolve to the class
        # this isinstance filter needs.
        #
        # Deliberately NOT guarded: an unresolvable argument becomes None and
        # isinstance() raises TypeError, exactly as it did when a _NamedStub
        # for an undefined CT_ was passed straight through. Swallowing that
        # into an empty list would turn a loud failure into a silent one --
        # the opposite of what this sweep is for. GetClassObjectList differs
        # only because BC's own contract there is "no matches" (see sets.py).
        from engine.appc import object_types
        type_cls = object_types.resolve_class(type_cls)
        return _TGModelPropertyList(
            [prop for _node, prop in self._entries if isinstance(prop, type_cls)]
        )
