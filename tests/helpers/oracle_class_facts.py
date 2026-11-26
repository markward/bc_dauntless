"""The deleted native_combat class facts, FROZEN (T20 slice 20-G5a commit
C1: the class facts are C, native/src/host/class_facts.h). Verbatim from
native_combat.py at ae28e2ede: `_flags` and the per-type answers it read
(`_weapon_kind` / `_weapon_kind_of_class`, `_warp_in_kind`,
`_is_repair_bay`, `_power_kind`, `_dmg_class`) with their caches, plus
`reset()`'s four cache clears as `reset()`. Test-only: never imported by
engine/. tests/unit/test_class_facts_native.py compares what C writes and
answers with it, row for row and class for class."""
import _dauntless_host as _h

# The kind ids, frozen in the oracle's own globals (CC-2; fix round 1, review
# X m6): the build's own table, never native_combat's `_kind` /
# `_KIND_SHIFT`, which 20-Z may delete.
_KIND_SHIFT = _h.COMBAT_KIND_SHIFT
_KIND_IDS = dict(_h.combat_kinds())


def _kind(name: str) -> int:
    return _KIND_IDS[name]

DMG_LEAF, DMG_AGGREGATE = 0, 1


def reset() -> None:
    """native_combat.reset()'s per-class cache clears (verbatim)."""
    _kind_by_type.clear()
    _repair_bay_by_type.clear()
    _power_kind_by_type.clear()
    _dmg_classes.clear()


#: Subsystem.weapon_kind by class, in isinstance order (a bank is not a
#: system: PhaserBank derives from WeaponSystem, not PhaserSystem).
_WEAPON_KINDS = None
_kind_by_type: dict = {}


def _weapon_kind(obj) -> int:
    return _weapon_kind_of_class(type(obj))


def _weapon_kind_of_class(cls) -> int:
    global _WEAPON_KINDS
    k = _kind_by_type.get(cls)
    if k is None:
        if _WEAPON_KINDS is None:
            from engine.appc import weapon_subsystems as ws
            _WEAPON_KINDS = ((ws.PhaserSystem, 1), (ws.PulseWeaponSystem, 2),
                             (ws.TractorBeamSystem, 3), (ws.TorpedoSystem, 4),
                             (ws.PhaserBank, 5), (ws.PulseWeapon, 6),
                             (ws.TractorBeam, 7), (ws.TorpedoTube, 8))
        k = 0
        for klass, kind in _WEAPON_KINDS:
            if issubclass(cls, klass):
                k = kind
                break
        _kind_by_type[cls] = k
    return k



def _flags(obj, h) -> dict:
    k = h >> _KIND_SHIFT
    if k == _kind("Object"):
        from engine.appc.nebula import MetaNebula
        from engine.appc.objects import DamageableObject
        from engine.appc.ships import ShipClass
        # Class facts, by what the class IS (Stage 3e spec §3; the Appc
        # contract: no override and no patch is obeyed, and nothing here
        # calls Python). They stand in for the old implements() flags,
        # which in the engine reduced to these (the class scan,
        # tests/unit/test_stage3e_class_facts.py): GetSensorSubsystem,
        # GetCloakingSubsystem and GetShields are ShipClass's alone, and
        # IsDead is DamageableObject's.
        # The rock flag is no class fact: the record's own (rocks_native.h
        # THE FLAG; C runtime phase 2 Task 12), written by C, never here.
        return {
            "is_meta_nebula": int(isinstance(obj, MetaNebula)),
            # The native nebula tracker visits every MetaNebula (its own
            # body; Ruling OVR-1 retired R5's override check, AUD-3).
            "nebula_stock": int(isinstance(obj, MetaNebula)),
            # 0: the target reads dead in K1/K2/K3 (a Planet's IsDead is
            # TGObject's truthy stub in Python); the firing ship hands back.
            "is_damageable": int(isinstance(obj, DamageableObject)),
            "has_posed_parts": (_h.part_posed_flag(obj)
                                if isinstance(obj, ShipClass) else 0),
            # K2's shields_block, the sensor getters, the render feed's
            # items and the native hit all answer for a ShipClass only.
            "is_ship_class": int(isinstance(obj, ShipClass)),
            # Weapon.FireDumb's warp-in hold (K1's native dumb fire).
            "arriving": _h.warp_arriving_flag(obj),
            # The native radiation driver's and warp-state step's warp
            # engine lookup and the native defensive-cloak controller's
            # getters read the record, whatever the class overrides
            # (Ruling OVR-1 retired R5's override checks, AUD-3): always 1.
            "warp_lookup_stock": 1,
            "def_ship_stock": 1,
            # The native warp-state step's hold and guards read the record
            # and write the store for any ShipClass, whatever its class
            # overrides (Ruling OVR-1/OVR-3 retired R5's override check).
            "warp_hold_stock": int(isinstance(obj, ShipClass)),
        }
    if k == _kind("Subsystem"):
        # has_shields is not here: the mirror derives it from _max_shields.
        return {"weapon_kind": _weapon_kind(obj),
                # The condition chain's rules for this class (damage).
                "dmg_class": _dmg_class(type(obj)),
                # The native power piece's rules for this class.
                "power_kind": _power_kind(type(obj)),
                # The native repair piece runs this class's Update.
                "is_repair_bay": _is_repair_bay(type(obj)),
                # The native radiation driver's IsWarping reads the record
                # (Ruling OVR-1, AUD-3): always 1.
                "is_warping_stock": 1,
                # The native warp-state step's bodies: what the class IS.
                "warp_in_kind": _warp_in_kind(type(obj))}
    return {}


def _warp_in_kind(cls) -> int:
    """The native warp-state step's class fact for a subsystem class (native
    App layer Stage 4d Task 5): 0 for a class that is not a
    WarpEngineSubsystem (the step's isinstance check passes it over), 1 for
    one. By what the class IS: the step runs its own C body and constants,
    whatever a subclass overrides or a patch assigns (Ruling OVR-1 retired
    R5's override check and its value 2, AUD-3)."""
    from engine.appc import subsystems
    return int(issubclass(cls, subsystems.WarpEngineSubsystem))


_repair_bay_by_type: dict = {}


def _is_repair_bay(cls) -> int:
    """1 for a RepairSubsystem class (the native repair piece,
    subsystem_step.h THE REPAIR PIECE), by what the class IS: a subclass's
    own override is not honoured (spec §3 "Mods and patches (Part A)")."""
    k = _repair_bay_by_type.get(cls)
    if k is None:
        from engine.appc.subsystems import RepairSubsystem
        k = _repair_bay_by_type[cls] = int(issubclass(cls, RepairSubsystem))
    return k


_POWER_KINDS = None
_power_kind_by_type: dict = {}


def _power_kind(cls) -> int:
    """Which power rules a subsystem class has, for the native power piece
    (subsystem_step.h THE POWER PIECE): 3 a plant (PowerSubsystem.Update),
    2 the cloak's rules (draw from the reserve while trying to cloak), 1 the
    tractor's (a firing beam wanted, then PoweredSubsystem's draw), 0
    PoweredSubsystem's draw,
    -1 none (not a consumer: the pump hands such a ship's piece to Python).
    By what the class IS: a subclass's own override of those methods is not
    honoured (spec §3 "Mods and patches (Part A)")."""
    global _POWER_KINDS
    k = _power_kind_by_type.get(cls)
    if k is None:
        if _POWER_KINDS is None:
            from engine.appc import subsystems as ss
            from engine.appc import weapon_subsystems as ws
            _POWER_KINDS = ((ss.PowerSubsystem, 3), (ss.CloakingSubsystem, 2),
                            (ws.TractorBeamSystem, 1),
                            (ss.PoweredSubsystem, 0))
        k = -1
        for klass, kind in _POWER_KINDS:
            if issubclass(cls, klass):
                k = kind
                break
        _power_kind_by_type[cls] = k
    return k


_dmg_stock = None
_dmg_classes: dict = {}


def _dmg_snapshot() -> dict:
    """The stock classes the class flags are read against, imported once."""
    global _dmg_stock
    if _dmg_stock is None:
        from engine.appc.weapon_subsystems import WeaponSystem
        _dmg_stock = {"aggregate": WeaponSystem}
    return _dmg_stock


def damage_snapshot_stock() -> None:
    """host_loop: import the stock classes the
    damage class flags are read against."""
    _dmg_snapshot()


def _dmg_class(cls) -> int:
    """dmg_class for a ShipSubsystem class: DMG_LEAF or DMG_AGGREGATE
    (cached per class until reset())."""
    hit = _dmg_classes.get(("sub", cls))
    if hit is None:
        hit = _dmg_classes[("sub", cls)] = _dmg_class_of(cls)
    return hit


def _dmg_class_of(cls) -> int:
    st = _dmg_snapshot()
    return DMG_AGGREGATE if issubclass(cls, st["aggregate"]) else DMG_LEAF
