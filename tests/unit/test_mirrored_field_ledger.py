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
point: it should be owned. 138 at the 7e tip, 105 after 7b Task 2, 84
after Task 3, 46 after Task 4; 7b's exit is 34 (7c's 26 and the 8 of spec §9). Boots
nothing."""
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
    "objects ObjectClass._articulation_leaf PartLeafField",
    "objects ObjectClass._containing_set NativeRefField",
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
    "ships ShipClass._insystem_warp_transit PresenceField",
    "ships ShipClass._manual_target_offset NativeField",
    "ships ShipClass._speed_setpoint SpeedSetpointField",
    "ships ShipClass._stationary NativeField",
    "ships ShipClass._target TruthField",
    "ships ShipClass._target_subsystem NativeRefField",
    "ships ShipClass._turn_goal TurnGoalField",
    "ships ShipClass._use_target_offset NativeField",
    "subsystems PowerSubsystem._backup_battery_watcher PowerWatcherField",
    "subsystems PowerSubsystem._main_battery_watcher PowerWatcherField",
    "subsystems ShieldSubsystem._shield_watchers ShieldWatchersField",
    "subsystems ShipSubsystem._combined_watcher CondWatcherField",
    "subsystems ShipSubsystem._condition_watcher CondWatcherField",
    "weapon_subsystems PulseWeapon._charge_watcher ChargeWatcherField",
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
