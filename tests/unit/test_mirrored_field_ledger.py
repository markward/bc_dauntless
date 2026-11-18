"""The mirrored-field ledger (native App layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§1, §10; our design).

A MIRRORED field is one Python still owns: its value sits in the instance
`__dict__` and a copy is pushed into the row (the NativeField family that is
not an OwnedField, plus the adoption slots and the torpedo fields that are
no NativeField). Stage 7 removes them family by family, so this ledger is
the explicit list of every one still declared in `engine.appc`, as
"<module> <Class>.<attribute> <descriptor class>". A field converted to an
owned kind must leave the list in the same commit (each 7b task deletes its
rows); a new mirrored field fails here until it is listed, which is the
point: it should be owned. 138 at the 7e tip; 7b's exit is 34 (7c's 26 and
the 8 of spec §9). Boots nothing."""
import importlib
import inspect
import pkgutil

import App  # noqa: F401  (the engine's App surface, as the engine imports it)
import engine.appc as appc
from engine.appc import native_combat as nc

#: Every mirrored field declared in engine.appc.
LEDGER = frozenset([
    "ai ArtificialIntelligence._interruptable TruthField",
    "ai ArtificialIntelligence._ship NativeRefField",
    "ai BuilderAI._activated TruthField",
    "ai BuilderAI._activation_failed TruthField",
    "ai ConditionalAI._conditions NativeRefList",
    "ai ConditionalAI._contained_ai NativeRefField",
    "ai ConditionalAI._evaluation_function CallableAddressField",
    "ai PreprocessingAI._contained_ai NativeRefField",
    "ai PreprocessingAI._preprocessing_instance ScriptInstanceField",
    "ai PreprocessingAI._preprocessing_method MethodNameField",
    "ai PriorityListAI._ais AiChildList",
    "ai RandomAI._ais AiChildList",
    "ai RandomAI._current_child NativeRefField",
    "ai SequenceAI._ais AiChildList",
    "ai SequenceAI._skip_dormant NativeField",
    "ai TGCondition._status ConditionStatusField",
    "nebula MetaNebula._damage NebulaDamageField",
    "nebula MetaNebula._fbm NativeField",
    "nebula MetaNebula._seed NativeField",
    "nebula MetaNebula._spheres NativeField",
    "objects DamageableObject._splash_damage NativeField",
    "objects DamageableObject._splash_damage_radius NativeField",
    "objects ObjectClass._articulation_leaf PartLeafField",
    "objects ObjectClass._containing_set NativeRefField",
    "objects ObjectClass._hidden NativeField",
    "objects ObjectClass._radius NativeField",
    "objects ObjectClass._scale NativeField",
    "objects PhysicsObjectClass._mass NativeField",
    "objects PhysicsObjectClass._static NativeField",
    "projectiles Torpedo._damage TorpedoField",
    "projectiles Torpedo._damage_radius_factor TorpedoField",
    "projectiles Torpedo._guidance_initial TorpedoField",
    "projectiles Torpedo._guidance_lifetime TorpedoField",
    "projectiles Torpedo._max_angular_accel TorpedoField",
    "projectiles Torpedo._target_offset TorpedoField",
    "projectiles Torpedo._target_ship TorpedoField",
    "projectiles Torpedo._ttl TorpedoField",
    "ships ShipClass._ai AiRootField",
    "ships ShipClass._alert_level NativeField",
    "ships ShipClass._cloaking_subsystem NativeMountRefField",
    "ships ShipClass._hull NativeMountRefField",
    "ships ShipClass._impulse_engine_subsystem NativeMountRefField",
    "ships ShipClass._insystem_warp_transit PresenceField",
    "ships ShipClass._manual_target_offset NativeField",
    "ships ShipClass._phaser_system NativeMountRefField",
    "ships ShipClass._power_subsystem NativeMountRefField",
    "ships ShipClass._powered_consumers NativeRefList",
    "ships ShipClass._pulse_weapon_system NativeMountRefField",
    "ships ShipClass._repair_subsystem NativeMountRefField",
    "ships ShipClass._sensor_subsystem NativeMountRefField",
    "ships ShipClass._shield_hull_box HullBoxField",
    "ships ShipClass._shield_subsystem NativeMountRefField",
    "ships ShipClass._speed_setpoint SpeedSetpointField",
    "ships ShipClass._stationary NativeField",
    "ships ShipClass._target TruthField",
    "ships ShipClass._target_subsystem NativeRefField",
    "ships ShipClass._torpedo_system NativeMountRefField",
    "ships ShipClass._tractor_beam_system NativeMountRefField",
    "ships ShipClass._turn_goal TurnGoalField",
    "ships ShipClass._use_target_offset NativeField",
    "ships ShipClass._warp_engine_subsystem WarpSlotField",
    "subsystems CloakingSubsystem.CLOAK_RESERVE_DRAIN_PER_SECOND NativeClassDefault",
    "subsystems CloakingSubsystem.POWER_MODE NativeClassDefault",
    "subsystems CloakingSubsystem._transition_duration NativeField",
    "subsystems ImpulseEngineSubsystem._max_accel NativeField",
    "subsystems ImpulseEngineSubsystem._max_angular_accel NativeField",
    "subsystems ImpulseEngineSubsystem._max_angular_velocity NativeField",
    "subsystems ImpulseEngineSubsystem._max_speed NativeField",
    "subsystems PowerSubsystem._backup_battery_watcher PowerWatcherField",
    "subsystems PowerSubsystem._main_battery_watcher PowerWatcherField",
    "subsystems PoweredSubsystem.DRAWS_DIRECT_FROM_MAIN NativeClassDefault",
    "subsystems PoweredSubsystem.POWER_MODE NativeClassDefault",
    "subsystems PoweredSubsystem._is_on NativeField",
    "subsystems PoweredSubsystem._normal_power NativeField",
    "subsystems PoweredSubsystem._power_percentage_wanted NativeField",
    "subsystems RepairSubsystem._queue NativeRefList",
    "subsystems SensorSubsystem._base_sensor_range NativeField",
    "subsystems SensorSubsystem._known_objects NativeField",
    "subsystems SensorSubsystem._probe_ids NativeField",
    "subsystems ShieldSubsystem._charge_per_second NativeFloatList",
    "subsystems ShieldSubsystem._max_shields NativeFloatList",
    "subsystems ShieldSubsystem._shield_watchers ShieldWatchersField",
    "subsystems ShipSubsystem._arc_height_hi NativeField",
    "subsystems ShipSubsystem._arc_height_lo NativeField",
    "subsystems ShipSubsystem._arc_set NativeField",
    "subsystems ShipSubsystem._arc_width_hi NativeField",
    "subsystems ShipSubsystem._arc_width_lo NativeField",
    "subsystems ShipSubsystem._children NativeRefList",
    "subsystems ShipSubsystem._combined_watcher CondWatcherField",
    "subsystems ShipSubsystem._condition_watcher CondWatcherField",
    "subsystems ShipSubsystem._core_scale NativeField",
    "subsystems ShipSubsystem._damage_radius_factor NativeField",
    "subsystems ShipSubsystem._direction NativeField",
    "subsystems ShipSubsystem._inner_core_color NativeField",
    "subsystems ShipSubsystem._length NativeField",
    "subsystems ShipSubsystem._length_texture_tile_per_unit NativeField",
    "subsystems ShipSubsystem._main_radius NativeField",
    "subsystems ShipSubsystem._max_damage NativeField",
    "subsystems ShipSubsystem._max_damage_distance NativeField",
    "subsystems ShipSubsystem._num_sides NativeField",
    "subsystems ShipSubsystem._outer_shell_color NativeField",
    "subsystems ShipSubsystem._parent_ship NativeRefField",
    "subsystems ShipSubsystem._parent_subsystem NativeRefField",
    "subsystems ShipSubsystem._perimeter_tile NativeField",
    "subsystems ShipSubsystem._phaser_width NativeField",
    "subsystems ShipSubsystem._position PartKeyField",
    "subsystems ShipSubsystem._property PartKeyRefField",
    "subsystems ShipSubsystem._radius NativeField",
    "subsystems ShipSubsystem._right NativeField",
    "subsystems ShipSubsystem._taper_max_length NativeField",
    "subsystems ShipSubsystem._taper_min_length NativeField",
    "subsystems ShipSubsystem._taper_radius NativeField",
    "subsystems ShipSubsystem._taper_ratio NativeField",
    "subsystems ShipSubsystem._texture_speed NativeField",
    "subsystems ShipSubsystem._up NativeField",
    "weapon_subsystems PhaserSystem._power_level NativeField",
    "weapon_subsystems PulseWeapon._charge_watcher ChargeWatcherField",
    "weapon_subsystems PulseWeapon._cooldown_time NativeField",
    "weapon_subsystems PulseWeapon._damage_radius_factor NativeField",
    "weapon_subsystems PulseWeapon._watch_checks NativeField",
    "weapon_subsystems TorpedoAmmoType._max_torpedoes NativeField",
    "weapon_subsystems TorpedoAmmoType._unlimited NativeField",
    "weapon_subsystems TorpedoSystem._ammo_by_slot NativeSlotMap",
    "weapon_subsystems TorpedoSystem._selected_slot NativeField",
    "weapon_subsystems TorpedoTube._damage_radius_factor NativeField",
    "weapon_subsystems TorpedoTube._immediate_delay NativeField",
    "weapon_subsystems TorpedoTube._max_ready MaxReadyField",
    "weapon_subsystems TorpedoTube._reload_delay NativeField",
    "weapon_subsystems TorpedoTube._skew_fire NativeField",
    "weapon_subsystems TractorBeamSystem.DRAWS_DIRECT_FROM_MAIN NativeClassDefault",
    "weapon_subsystems TractorBeamSystem._mode NativeField",
    "weapon_subsystems WeaponSystem._firing_chain_mode NativeField",
    "weapon_subsystems WeaponSystem._single_fire NativeField",
    "weapon_subsystems _EnergyWeaponFireMixin._max_charge NativeField",
    "weapon_subsystems _EnergyWeaponFireMixin._min_firing_charge NativeField",
    "weapon_subsystems _EnergyWeaponFireMixin._normal_discharge_rate NativeField",
    "weapon_subsystems _EnergyWeaponFireMixin._power_setting NativeField",
    "weapon_subsystems _EnergyWeaponFireMixin._recharge_rate NativeField",
])

#: The mirrored descriptor classes that are no NativeField.
_NOT_NATIVE = (nc.ChargeWatcherField, nc.CondWatcherField, nc.PartLeafField,
               nc.TorpedoField, nc.MountSlotField)


def _declared() -> set:
    out = set()
    for m in pkgutil.iter_modules(appc.__path__):
        mod = importlib.import_module("engine.appc." + m.name)
        for cls in vars(mod).values():
            if not inspect.isclass(cls) or cls.__module__ != mod.__name__:
                continue
            for attr, d in vars(cls).items():
                mirrored = (isinstance(d, nc.NativeField)
                            and not isinstance(d, nc.OwnedField)) \
                    or isinstance(d, _NOT_NATIVE)
                if mirrored:
                    out.add("%s %s.%s %s" % (m.name, cls.__qualname__, attr,
                                             type(d).__name__))
    return out


def test_every_mirrored_field_is_in_the_ledger():
    got = _declared()
    assert sorted(got - LEDGER) == [], "new mirrored fields: own them"
    assert sorted(LEDGER - got) == [], (
        "converted or removed: delete their ledger rows")
