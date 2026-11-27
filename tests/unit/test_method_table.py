"""C runtime phase 2 Task 6: the generated per-family method tables.

Spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
§5.2 "The method table" and §10 "Method table source": ONE C declaration,
an X-macro `.def` per family (native/src/host/methods/<family>.def,
`METHOD(Class, Name, c_function, flags)`), generates the C registry;
`c_getters.install(cls)` asks C for the class's entries
(`_dauntless_host.method_table(class_name)` -> ((name, id), ...)), so there
is no hand-kept Python twin. Every later task (T7-T19) adds its methods
only through its family's `.def`.

What is pinned here:
- the 136 entries the Python tables held at BASE (f73d329f9) resolve
  identically: same class, same method, same kind and read (attribute,
  global call or C function, spelled as BASE's kFixed spelled it), same
  calling convention (the docstring is text, not identity: not pinned);
- the table matches BC's measured surface (`surface_of`), or the `.def`
  marks the entry EXTENSION: a permanent Dauntless extension of the class's
  surface the engine relies on (C runtime phase 2 Task 7: the property
  family's hoisted accessors), pinned below so adding one is deliberate.
  The ENGINE mark (an entry with a removal task) is still accepted by the
  macro, but T20 slice 20-L left none: ENGINE below is empty;
- a Python-level patch or subclass override changes Python callers only:
  native code calls the C function (programme spec §3.2);
- the property data bag masks every public TGObject name, however late it
  was installed (the Task 5 review carry: the mask was a one-time snapshot).
"""
import glob
import importlib
import os
import re

import pytest

import _dauntless_host as _h

import App  # noqa: F401  (the whole App surface, installed and checked)
from engine.appc import c_getters
from engine.appc.app_surface_generated import surface_of
from engine.core import app_surface

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_METHODS = os.path.join(_ROOT, "native", "src", "host", "methods")

#: The families, in registry order (spec §5.3's tracks).
FAMILIES = ("object", "property", "subsystem", "weapon", "projectile", "ship",
            "ai", "set", "event", "timer", "time_slice", "particle",
            "articulation", "watcher")

#: Every entry of c_getters' Python tables at BASE f73d329f9 (_table(),
#: _global_calls(), _fixed()), in their order: (module, class, method, kind,
#: what it reads (a fixed getter: its id), the C function kFixed bound
#: (None: not a fixed getter),
#: its PyMethodDef flags). Frozen; never edited (OVR-1 slice 4a dropped
#: the docstring digest column: a docstring is text, not behaviour).
BASE = (
    ('engine.core.ids', 'TGObject', 'GetObjID', 'slot', '_obj_id',
     None, 'METH_NOARGS'),
    ('engine.appc.events', 'TGEvent', 'GetEventType', 'slot', '_event_type',
     None, 'METH_NOARGS'),
    ('engine.appc.events', 'TGEvent', 'GetDestination', 'slot', '_destination',
     None, 'METH_NOARGS'),
    ('engine.appc.events', 'TGEvent', 'GetSource', 'slot', '_source',
     None, 'METH_NOARGS'),
    ('App', '_TGTypedEvent', 'GetEventType', 'slot', '_event_type',
     None, 'METH_NOARGS'),
    ('App', '_TGTypedEvent', 'GetDestination', 'slot', '_destination',
     None, 'METH_NOARGS'),
    ('App', '_TGTypedEvent', 'GetSource', 'slot', '_source',
     None, 'METH_NOARGS'),
    # C runtime phase 2 Task 8: a C function over the object's native
    # record (objects_native.h), no longer the slot read of `_containing_set`
    # (no attribute holds it); the docstring is unchanged.
    ('engine.appc.objects', 'ObjectClass', 'GetContainingSet', 'fixed', 'ObjectClass.GetContainingSet',
     'objects::get_containing_set', 'METH_NOARGS'),
    # C runtime phase 2 Task 13: the ship's row-backed state read by C
    # functions (ships_native.h), no longer the slot reads of the bridge's
    # owned descriptors; the docstrings are unchanged.
    ('engine.appc.ships', 'ShipClass', 'GetAI', 'fixed', 'ShipClass.GetAI',
     'ships::get_ai', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'GetShields', 'fixed', 'ShipClass.GetShields',
     'ships::get_shield', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'GetHull', 'fixed', 'ShipClass.GetHull',
     'ships::get_hull', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'GetCloakingSubsystem', 'fixed', 'ShipClass.GetCloakingSubsystem',
     'ships::get_cloak', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'GetTarget', 'fixed', 'ShipClass.GetTarget',
     'ships::get_target', 'METH_NOARGS'),
    # C runtime phase 2 Task 17: the record's ship member, a C function
    # (was the `_ship` slot getter).
    ('engine.appc.ai', 'ArtificialIntelligence', 'GetShip', 'fixed', 'ArtificialIntelligence.GetShip',
     'ai_get_ship', 'METH_NOARGS'),
    # C runtime phase 2 Task 11c: a C function over the torpedo's native
    # record (torpedoes_native.h), no longer the slot read of `_damage` (no
    # attribute holds it); the docstring is unchanged.
    ('engine.appc.projectiles', 'Torpedo', 'GetDamage', 'fixed', 'Torpedo.GetDamage',
     'torpedoes::get_damage', 'METH_NOARGS'),
    ('App', '_UtopiaModule', 'GetGameTime', 'global', 'g_kTimerManager.get_time()',
     None, 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldLocation', 'fixed', 'ObjectClass.GetWorldLocation',
     'get_world_location', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetTranslate', 'fixed', 'ObjectClass.GetTranslate',
     'get_translate', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldForwardTG', 'fixed', 'ObjectClass.GetWorldForwardTG',
     'store_column<1, false>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldBackwardTG', 'fixed', 'ObjectClass.GetWorldBackwardTG',
     'store_column<1, true>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldUpTG', 'fixed', 'ObjectClass.GetWorldUpTG',
     'store_column<2, false>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldDownTG', 'fixed', 'ObjectClass.GetWorldDownTG',
     'store_column<2, true>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldRightTG', 'fixed', 'ObjectClass.GetWorldRightTG',
     'store_column<0, false>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldLeftTG', 'fixed', 'ObjectClass.GetWorldLeftTG',
     'store_column<0, true>', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetWorldRotation', 'fixed', 'ObjectClass.GetWorldRotation',
     'get_world_rotation', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetRotation', 'fixed', 'ObjectClass.GetRotation',
     'get_rotation', 'METH_NOARGS'),
    ('engine.appc.objects', 'ObjectClass', 'GetRadius', 'fixed', 'ObjectClass.GetRadius',
     'get_radius', 'METH_NOARGS'),
    ('engine.appc.objects', 'PhysicsObjectClass', 'GetVelocity', 'fixed', 'PhysicsObjectClass.GetVelocity',
     'get_velocity', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.objects', 'PhysicsObjectClass', 'GetVelocityTG', 'fixed', 'PhysicsObjectClass.GetVelocityTG',
     'get_velocity_tg', 'METH_NOARGS'),
    ('engine.appc.objects', 'PhysicsObjectClass', 'GetAccelerationTG', 'fixed', 'PhysicsObjectClass.GetAccelerationTG',
     'get_acceleration_tg', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'IsDoingInSystemWarp', 'fixed', 'ShipClass.IsDoingInSystemWarp',
     'is_doing_in_system_warp', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'IsCloaked', 'fixed', 'ShipClass.IsCloaked',
     'ship_is_cloaked', 'METH_NOARGS'),
    ('engine.appc.subsystems', 'CloakingSubsystem', 'IsCloaked', 'fixed', 'CloakingSubsystem.IsCloaked',
     'subsystems::cl_is_cloaked', 'METH_NOARGS'),
    ('engine.appc.objects', 'DamageableObject', 'IsDead', 'fixed', 'DamageableObject.IsDead',
     'is_dead', 'METH_NOARGS'),
    ('engine.appc.objects', 'DamageableObject', 'IsDying', 'fixed', 'DamageableObject.IsDying',
     'is_dying', 'METH_NOARGS'),
    ('engine.appc.objects', 'DamageableObject', 'GetLifeTime', 'fixed', 'DamageableObject.GetLifeTime',
     'get_life_time', 'METH_NOARGS'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'GetMaxCondition', 'fixed', 'ShipSubsystem.GetMaxCondition',
     'subsystems::get_max_condition', 'METH_NOARGS'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'GetConditionPercentage', 'fixed', 'ShipSubsystem.GetConditionPercentage',
     'subsystems::get_condition_percentage', 'METH_NOARGS'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'IsDisabled', 'fixed', 'ShipSubsystem.IsDisabled',
     'subsystems::is_disabled', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'GetRelativePositionInfo', 'fixed', 'ShipClass.GetRelativePositionInfo',
     'get_relative_position_info', 'METH_O'),
    ('engine.appc.events', 'TGEventHandlerObject', 'ProcessEvent', 'fixed', 'TGEventHandlerObject.ProcessEvent',
     'event_bus::process_event', 'METH_O'),
    ('engine.appc.events', 'TGEventHandlerObject', 'CallNextHandler', 'fixed', 'TGEventHandlerObject.CallNextHandler',
     'event_bus::call_next_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGPythonInstanceWrapper', 'ProcessEvent', 'fixed', 'TGPythonInstanceWrapper.ProcessEvent',
     'event_bus::wrapper_process_event', 'METH_O'),
    ('engine.appc.events', 'TGPythonInstanceWrapper', 'CallNextHandler', 'fixed', 'TGEventHandlerObject.CallNextHandler',
     'event_bus::call_next_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventManager', 'AddEvent', 'fixed', 'TGEventManager.AddEvent',
     'event_bus::add_event', 'METH_O'),
    ('engine.appc.events', 'TGEventManager', 'AddBroadcastPythonFuncHandler', 'fixed', 'TGEventManager.AddBroadcastPythonFuncHandler',
     'event_bus::add_func_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventManager', 'AddBroadcastPythonMethodHandler', 'fixed', 'TGEventManager.AddBroadcastPythonMethodHandler',
     'event_bus::add_method_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventManager', 'RemoveBroadcastHandler', 'fixed', 'TGEventManager.RemoveBroadcastHandler',
     'event_bus::remove_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventManager', 'RemoveBroadcastHandlerForInstance', 'fixed', 'TGEventManager.RemoveBroadcastHandler',
     'event_bus::remove_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'AddPythonFuncHandlerForInstance', 'fixed', 'TGEventHandlerObject.AddPythonFuncHandlerForInstance',
     'event_bus::add_instance_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'RemoveHandlerForInstance', 'fixed', 'TGEventHandlerObject.RemoveHandlerForInstance',
     'event_bus::remove_instance_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'RemoveAllInstanceHandlers', 'fixed', 'TGEventHandlerObject.RemoveAllInstanceHandlers',
     'event_bus::remove_all_instance_handlers', 'METH_NOARGS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'AddOldestPythonFuncHandlerForInstance', 'fixed', 'TGEventHandlerObject.AddOldestPythonFuncHandlerForInstance',
     'event_bus::add_oldest_instance_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'GetInstanceHandlers', 'fixed', 'TGEventHandlerObject.GetInstanceHandlers',
     'event_bus::get_instance_handlers', 'METH_O'),
    ('engine.appc.events', 'TGEventHandlerObject', 'GetAllInstanceHandlers', 'fixed', 'TGEventHandlerObject.GetAllInstanceHandlers',
     'event_bus::get_all_instance_handlers', 'METH_NOARGS'),
    ('engine.appc.events', 'TGEventHandlerObject', 'GetDispatchDepth', 'fixed', 'TGEventHandlerObject.GetDispatchDepth',
     'event_bus::get_dispatch_depth', 'METH_NOARGS'),
    ('engine.appc.events', 'TGPythonInstanceWrapper', 'AddPythonMethodHandlerForInstance', 'fixed', 'TGPythonInstanceWrapper.AddPythonMethodHandlerForInstance',
     'event_bus::add_wrapper_method_handler', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGPythonInstanceWrapper', 'GetAllInstanceMethodHandlers', 'fixed', 'TGPythonInstanceWrapper.GetAllInstanceMethodHandlers',
     'event_bus::get_all_wrapper_method_handlers', 'METH_NOARGS'),
    ('engine.appc.events', 'TGEventManager', 'GetBroadcastHandlers', 'fixed', 'TGEventManager.GetBroadcastHandlers',
     'event_bus::get_broadcast_handlers', 'METH_NOARGS'),
    ('engine.appc.events', 'TGEventManager', 'GetBroadcastMethodHandlers', 'fixed', 'TGEventManager.GetBroadcastMethodHandlers',
     'event_bus::get_broadcast_method_handlers', 'METH_NOARGS'),
    ('engine.appc.events', 'TGEventManager', 'GetBroadcastMethodIndex', 'fixed', 'TGEventManager.GetBroadcastMethodIndex',
     'event_bus::get_broadcast_method_index', 'METH_O'),
    ('engine.appc.events', 'TGEventManager', 'RemoveAllBroadcastHandlers', 'fixed', 'TGEventManager.RemoveAllBroadcastHandlers',
     'event_bus::remove_all_broadcast_handlers', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.events', 'TGEventManager', 'RemoveBroadcastHandlersIf', 'fixed', 'TGEventManager.RemoveBroadcastHandlersIf',
     'event_bus::remove_broadcast_handlers_if', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.ai', 'ArtificialIntelligence', 'IsInterruptable', 'fixed', 'ArtificialIntelligence.IsInterruptable',
     'ai_is_interruptable', 'METH_NOARGS'),
    ('engine.appc.ai', 'ArtificialIntelligence', 'HasFocus', 'fixed', 'ArtificialIntelligence.HasFocus',
     'ai_has_focus', 'METH_NOARGS'),
    ('engine.appc.ai', 'ArtificialIntelligence', 'IsPaused', 'fixed', 'ArtificialIntelligence.IsPaused',
     'ai_is_paused', 'METH_NOARGS'),
    ('engine.appc.ai', 'TGCondition', 'IsActive', 'fixed', 'TGCondition.IsActive',
     'cond_is_active', 'METH_NOARGS'),
    ('engine.appc.sets', 'SetClass', 'GetObject', 'fixed', 'SetClass.GetObject',
     'set_iteration::get_object', 'METH_O'),
    ('engine.appc.sets', 'SetClass', 'GetFirstObject', 'fixed', 'SetClass.GetFirstObject',
     'set_iteration::get_first_object', 'METH_NOARGS'),
    ('engine.appc.sets', 'SetClass', 'GetNextObject', 'fixed', 'SetClass.GetNextObject',
     'set_iteration::get_next_object', 'METH_O'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'GetNumChildSubsystems', 'fixed', 'ShipSubsystem.GetNumChildSubsystems',
     'subsystems::get_num_child_subsystems', 'METH_NOARGS'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'GetChildSubsystem', 'fixed', 'ShipSubsystem.GetChildSubsystem',
     'subsystems::get_child_subsystem', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.subsystems', 'ShipSubsystem', 'GetCombinedConditionPercentage', 'fixed', 'ShipSubsystem.GetCombinedConditionPercentage',
     'subsystem_match::get_combined_condition_percentage', 'METH_NOARGS'),
    ('engine.appc.ships', 'ShipClass', 'StartGetSubsystemMatch', 'fixed', 'ShipClass.StartGetSubsystemMatch',
     'subsystem_match::start', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.ships', 'ShipClass', 'GetNextSubsystemMatch', 'fixed', 'ShipClass.GetNextSubsystemMatch',
     'subsystem_match::next_match', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.ships', 'ShipClass', 'EndGetSubsystemMatch', 'fixed', 'ShipClass.EndGetSubsystemMatch',
     'subsystem_match::end', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.projectiles', 'Torpedo', 'GetTargetID', 'fixed', 'Torpedo.GetTargetID',
     'torpedo_get_target_id', 'METH_NOARGS'),
    ('engine.appc.timers', 'TGTimer', 'SetTimerStart', 'fixed', 'TGTimer.SetTimerStart',
     'timers::set_timer_start', 'METH_O'),
    ('engine.appc.timers', 'TGTimer', 'GetTimerStart', 'fixed', 'TGTimer.GetTimerStart',
     'timers::get_timer_start', 'METH_NOARGS'),
    ('engine.appc.timers', 'TGTimer', 'SetDelay', 'fixed', 'TGTimer.SetDelay',
     'timers::set_delay', 'METH_O'),
    ('engine.appc.timers', 'TGTimer', 'GetDelay', 'fixed', 'TGTimer.GetDelay',
     'timers::get_delay', 'METH_NOARGS'),
    ('engine.appc.timers', 'TGTimer', 'SetDuration', 'fixed', 'TGTimer.SetDuration',
     'timers::set_duration', 'METH_O'),
    ('engine.appc.timers', 'TGTimer', 'GetDuration', 'fixed', 'TGTimer.GetDuration',
     'timers::get_duration', 'METH_NOARGS'),
    ('engine.appc.timers', 'TGTimerManager', 'AddTimer', 'fixed', 'TGTimerManager.AddTimer',
     'timers::add_timer', 'METH_O'),
    ('engine.appc.timers', 'TGTimerManager', 'RemoveTimer', 'fixed', 'TGTimerManager.RemoveTimer',
     'timers::remove_timer', 'METH_O'),
    ('engine.appc.timers', 'TGTimerManager', 'DeleteTimer', 'fixed', 'TGTimerManager.DeleteTimer',
     'timers::delete_timer', 'METH_O'),
    ('engine.appc.timers', 'TGTimerManager', 'tick', 'fixed', 'TGTimerManager.tick',
     'timers::tick', 'METH_O'),
    ('engine.appc.timers', 'TGTimerManager', 'get_time', 'fixed', 'TGTimerManager.get_time',
     'timers::get_time', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'SetPriority', 'fixed', 'TimeSliceProcess.SetPriority',
     'timeslice::set_priority', 'METH_O'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'GetPriority', 'fixed', 'TimeSliceProcess.GetPriority',
     'timeslice::get_priority', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'SetDelay', 'fixed', 'TimeSliceProcess.SetDelay',
     'timeslice::set_delay', 'METH_O'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'GetDelay', 'fixed', 'TimeSliceProcess.GetDelay',
     'timeslice::get_delay', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'SetDelayUsesGameTime', 'fixed', 'TimeSliceProcess.SetDelayUsesGameTime',
     'timeslice::set_delay_uses_game_time', 'METH_O'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'GetDelayUsesGameTime', 'fixed', 'TimeSliceProcess.GetDelayUsesGameTime',
     'timeslice::get_delay_uses_game_time', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcess', 'Update', 'fixed', 'TimeSliceProcess.Update',
     'timeslice::process_update', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.time_slice', 'PythonMethodProcess', 'Update', 'fixed', 'PythonMethodProcess.Update',
     'timeslice::pmp_update', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', 'Add', 'fixed', 'TimeSliceProcessManager.Add',
     'timeslice::manager_add', 'METH_O'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', 'Remove', 'fixed', 'TimeSliceProcessManager.Remove',
     'timeslice::manager_remove', 'METH_O'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', 'clear', 'fixed', 'TimeSliceProcessManager.clear',
     'timeslice::manager_clear', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', '_live', 'fixed', 'TimeSliceProcessManager._live',
     'timeslice::manager_live', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', 'count', 'fixed', 'TimeSliceProcessManager.count',
     'timeslice::manager_count', 'METH_NOARGS'),
    ('engine.appc.time_slice', 'TimeSliceProcessManager', 'tick', 'fixed', 'TimeSliceProcessManager.tick',
     'timeslice::manager_tick', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'AddColorKey', 'fixed', 'AnimTSParticleController.AddColorKey',
     'particles::add_color_key', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'AddAlphaKey', 'fixed', 'AnimTSParticleController.AddAlphaKey',
     'particles::add_alpha_key', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'AddSizeKey', 'fixed', 'AnimTSParticleController.AddSizeKey',
     'particles::add_size_key', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitVelocity', 'fixed', 'AnimTSParticleController.SetEmitVelocity',
     'particles::set_emit_velocity', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetAngleVariance', 'fixed', 'AnimTSParticleController.SetAngleVariance',
     'particles::set_angle_variance', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitLife', 'fixed', 'AnimTSParticleController.SetEmitLife',
     'particles::set_emit_life', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitLifeVariance', 'fixed', 'AnimTSParticleController.SetEmitLifeVariance',
     'particles::set_emit_life_variance', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitFrequency', 'fixed', 'AnimTSParticleController.SetEmitFrequency',
     'particles::set_emit_frequency', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEffectLifeTime', 'fixed', 'AnimTSParticleController.SetEffectLifeTime',
     'particles::set_effect_life_time', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetInheritsVelocity', 'fixed', 'AnimTSParticleController.SetInheritsVelocity',
     'particles::set_inherits_velocity', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetDrawOldToNew', 'fixed', 'AnimTSParticleController.SetDrawOldToNew',
     'particles::set_draw_old_to_new', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetTextureCells', 'fixed', 'AnimTSParticleController.SetTextureCells',
     'particles::set_texture_cells', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitFromObject', 'fixed', 'AnimTSParticleController.SetEmitFromObject',
     'particles::set_emit_from_object', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'AttachEffect', 'fixed', 'AnimTSParticleController.AttachEffect',
     'particles::attach_effect', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitPositionAndDirection', 'fixed', 'AnimTSParticleController.SetEmitPositionAndDirection',
     'particles::set_emit_position_and_direction', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetEmitRadius', 'fixed', 'AnimTSParticleController.SetEmitRadius',
     'particles::set_emit_radius', 'METH_O'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetUpRandomVelocity', 'fixed', 'AnimTSParticleController.SetUpRandomVelocity',
     'particles::set_up_random_velocity', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'SetTargetAlphaBlendModes', 'fixed', 'AnimTSParticleController.SetTargetAlphaBlendModes',
     'particles::set_target_alpha_blend_modes', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'stop_emitting', 'fixed', 'AnimTSParticleController.stop_emitting',
     'particles::stop_emitting', 'METH_NOARGS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'is_emitting', 'fixed', 'AnimTSParticleController.is_emitting',
     'particles::is_emitting', 'METH_NOARGS'),
    ('engine.appc.particles', 'AnimTSParticleController', 'has_live_particles', 'fixed', 'AnimTSParticleController.has_live_particles',
     'particles::has_live_particles', 'METH_NOARGS'),
    ('engine.appc.particles', 'AnimTSParticleController', '_effective_stop_age', 'fixed', 'AnimTSParticleController._effective_stop_age',
     'particles::effective_stop_age', 'METH_NOARGS'),
    ('engine.appc.particles', 'SparkParticleController', 'SetDamping', 'fixed', 'SparkParticleController.SetDamping',
     'particles::set_damping', 'METH_O'),
    ('engine.appc.particles', 'SparkParticleController', 'SetTailLength', 'fixed', 'SparkParticleController.SetTailLength',
     'particles::set_tail_length', 'METH_O'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetWorldLocation', 'fixed', 'DebrisChunk.GetWorldLocation',
     'debris_chunks::get_world_location', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetTranslate', 'fixed', 'DebrisChunk.GetTranslate',
     'debris_chunks::get_translate', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'SetTranslateXYZ', 'fixed', 'DebrisChunk.SetTranslateXYZ',
     'debris_chunks::set_translate_xyz', 'METH_FASTCALL | METH_KEYWORDS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetWorldRotation', 'fixed', 'DebrisChunk.GetWorldRotation',
     'debris_chunks::get_world_rotation', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetVelocity', 'fixed', 'DebrisChunk.GetVelocity',
     'debris_chunks::get_velocity', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetRadius', 'fixed', 'DebrisChunk.GetRadius',
     'debris_chunks::get_radius', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetMass', 'fixed', 'DebrisChunk.GetMass',
     'debris_chunks::get_mass', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetScale', 'fixed', 'DebrisChunk.GetScale',
     'debris_chunks::get_scale', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetObjID', 'fixed', 'DebrisChunk.GetObjID',
     'debris_chunks::get_obj_id', 'METH_NOARGS'),
    ('engine.appc.debris_chunk', 'DebrisChunk', 'GetContainingSet', 'fixed', 'DebrisChunk.GetContainingSet',
     'debris_chunks::get_containing_set', 'METH_NOARGS'),
)

#: The two BASE fixed rows whose id named ANOTHER class's entry (the same C
#: function): the id is generated from its own (Class, Name) now. The C
#: function is unchanged (test below).
RENAMED = {
    ("TGPythonInstanceWrapper", "CallNextHandler"):
        "TGEventHandlerObject.CallNextHandler",
}

#: The BASE entries T20 slice 20-L deleted (decision L-5): the
#: RemoveBroadcastHandler alias, no BC surface, with no engine, SDK or test
#: caller but the event-bus fuzz's own (tests/helpers/event_bus_diff.py,
#: which now calls RemoveBroadcastHandler, the same C function).
DELETED = {("TGEventManager", "RemoveBroadcastHandlerForInstance")}

#: The BASE entries T20 slice 20-L moved to the class BC declares them on
#: (decision L-4): the same C function, its row on the named class.
MOVED = {("AnimTSParticleController", "SetUpRandomVelocity"):
         "ExplosionPlumeController"}

_FLAGS = {"METH_NOARGS": 0x0004, "METH_O": 0x0008, "METH_FASTCALL": 0x0080,
          "METH_FASTCALL | METH_KEYWORDS": 0x0080 | 0x0002}

#: The BASE entries that left the registry: C runtime phase 2 Task 12 (T6-4)
#: made the DebrisChunk a native object, no BC class, so it has no BC surface
#: and no table: its ten methods are the native type's own
#: (_dauntless_host.DebrisChunkBase, debris_chunks.h). They were ENGINE "T12".
RETIRED = {("DebrisChunk", n) for n in (
    "GetWorldLocation", "GetTranslate", "SetTranslateXYZ", "GetWorldRotation",
    "GetVelocity", "GetRadius", "GetMass", "GetScale", "GetObjID",
    "GetContainingSet")}

#: The ENGINE entries today: names not on BC's surface, each with the task
#: that removes it. The END state has none: T20 slice 20-L made the last 25
#: EXTENSIONs (23, below), a METHOD on the BC class that declares it
#: (ExplosionPlumeController.SetUpRandomVelocity) or deleted
#: (TGEventManager.RemoveBroadcastHandlerForInstance).
ENGINE = {}


#: The entries the tasks after Task 6 added, per family (C runtime phase 2
#: Task 7: every App method of the 29 property classes; Task 8: every App
#: method of ObjectClass, PhysicsObjectClass, DamageableObject, ObjectGroup
#: and ObjectGroupWithInfo; Task 9: the moved subsystem classes' and
#: WeaponSystem's three aggregate predicates (Task 13 deleted the cloak's
#: _set_transition_duration); Task 13: ShipClass's 82 non-motion methods;
#: Task 17: every App method of
#: the AI node, condition and handler classes, 85 entries where Task 6 had
#: 5; Task 16: ArticulatedPartProperty's 12 methods, a family of its own;
#: Task 14: ShipClass's 15 motion API methods; Task 15: InSystemWarp and
#: StopInSystemWarp; Task 15 fix round 1: WarpEngineSubsystem's
#: GetWarpState, SetWarpState and IsWarping; Task 10: the repair queue's
#: six (AddToRepairList, AddSubsystem, IsBeingRepaired,
#: HandleIncreasePriority, _repair_queue, _clear_repair_queue); Task 13:
#: ShipClass's 82 non-motion methods, and the cloak's
#: _set_transition_duration deleted; Task 19: the sensors' known set and
#: probe list and the radiation outage flag, 7; Task 11: every App method of
#: the weapon classes (Weapon, WeaponSystem, TorpedoSystem, PhaserSystem,
#: TractorBeamSystem, PhaserBank, PulseWeapon, TractorBeam, TorpedoTube),
#: 158 entries where Task 9 had 3 (11b: TorpedoTube._reload_slot_progress,
#: the inspector's read)); Task 11c: every App method of Torpedo, 14 entries
#: where Stage 7b had 2, and TorpedoAmmoType's 10 (weapon 168); Task 12:
#: ShieldSubsystem.ApplyDamage deleted with combat._apply_hit (subsystem 191;
#: the hit's absorption ramp is damage.h's); Task 12 slice 3:
#: DamageableObject.AddDamage / DamageSystem / DestroySystem (object 104);
#: Task 11 fix round 1: the EXTENSION readers Torpedo._get_source_ship
#: (projectile 15) and TorpedoAmmoType._is_unlimited (weapon 169);
#: checkpoint A sweep A5a: Torpedo.SetVelocity, a stub until then
#: (projectile 16); T19b part B slice S1: SensorSubsystem's five band
#: methods (GetIdentificationTime, GetSensorRange, IsObjectNear,
#: IsObjectFar, IsObjectVisible: BC surface, no EXTENSION) (subsystem 196);
#: slice S2: ScanAllObjects, IdentifyObject, ForceObjectIdentified (BC
#: surface, no EXTENSION) (subsystem 199); T20 slice 20-M2: ShipClass's
#: GetAngularVelocity / GetAngularVelocityTG (BC surface, no EXTENSION; the
#: PhysicsObjectClass rows stay) (ship 101) and the EXTENSION writer
#: ShipClass._set_shield_hull_box (decision M2-1) (ship 102); T20 slice
#: 20-WE: WarpEngineSubsystem's SetPlacement, GetPlacement,
#: GetWarpExitLocation, GetWarpExitRotation, TransitionToState (BC surface)
#: and the EXTENSIONs is_dewarp_driving and _end_dewarp_drive (subsystem 206);
#: T20 slice 20-NC: MetaNebula's AddNebulaSphere, GetNebulaSpheres,
#: SetupDamage, IsObjectInNebula (BC surface) and the EXTENSIONs GetDamage,
#: SetFbmDials, GetFbmDials, GetSeed (object 112); T20 slice 20-W:
#: FloatRangeWatcher, a family of its own: AddRangeCheck, RemoveRangeCheck,
#: GetWatchedVariable (BC surface) and the EXTENSION _update (watcher 4);
#: T20 slice 20-Z2 A6: THE STRIP, ShipSubsystem's EXTENSIONs
#: _emitter_world_position and _strip_emit_position (subsystem 208).
ADDED = {"property": 233, "object": 112, "subsystem": 208, "weapon": 169,
         "ai": 80, "articulation": 12, "ship": 102, "projectile": 16,
         "watcher": 4}

#: The EXTENSION entries: ours, permanent (not removed by any task), each
#: where the deleted Python method sat (C runtime phase 2 Task 7: the
#: property surface is unchanged). Adding one is deliberate.
EXTENSIONS = {
    # C runtime phase 2 Task 8: the ObjectClass family's engine-facing names,
    # where the deleted Python methods sat.
    *{("ObjectClass", n) for n in (
        "GetScript", "SetScript", "GetBaseRadius", "SetRadius",
        "SetTargetable", "SetWorldLocation", "IsDeleteMe", "GetDeleteMe",
        "GetContainingSetName")},
    ("PhysicsObjectClass", "_publish_velocity"),
    # C runtime phase 2 Task 11c: the torpedo's engine-facing names, where
    # the deleted Python methods sat.
    ("Torpedo", "GetTargetOffset"), ("Torpedo", "_set_launch_offset"),
    ("Torpedo", "SetRadius"),
    # C runtime phase 2 Task 11c: the ammo type's loaded-round bookkeeping.
    ("TorpedoAmmoType", "GetAvailable"), ("TorpedoAmmoType", "SetAvailable"),
    ("TorpedoAmmoType", "AddAvailable"),
    # C runtime phase 2 Task 11 fix round 1: the records' engine readers
    # (the by-name torpedo_member / ammo_member reads engine code used).
    ("Torpedo", "_get_source_ship"), ("TorpedoAmmoType", "_is_unlimited"),
    # C runtime phase 2 Task 14: the motion API's engine-facing reads.
    ("ShipClass", "GetSpeedSetpoint"),
    # T20 slice 20-M2 (decision M2-1): the realize step's write of the hull
    # AABB, where the deleted owned attribute `_shield_hull_box` sat.
    ("ShipClass", "_set_shield_hull_box"),
    ("ShipClass", "GetTargetAngularVelocitySetpoint"),
    ("DamageableObject", "SetDying"),
    # C runtime phase 2 Task 12 slice 3: BC's are ShipClass's; the deleted
    # Python methods sat on DamageableObject.
    ("DamageableObject", "DamageSystem"),
    ("DamageableObject", "DestroySystem"),
    # T20 slice 20-NC: MetaNebula's engine-facing reads and dials, where the
    # deleted Python methods sat.
    *{("MetaNebula", n) for n in (
        "GetDamage", "SetFbmDials", "GetFbmDials", "GetSeed")},
    *{("TGModelProperty", n) for n in (
        "SetPosition", "GetPosition", "GetPositionTG", "SetPhysicalParent",
        "GetPhysicalParent")},
    *{("SubsystemProperty", n) for n in (
        "GetTargetable", "SetIconNum", "GetIconNum", "SetIconPositionX",
        "GetIconPositionX", "SetIconPositionY", "GetIconPositionY",
        "SetIconAboveShip", "IsIconAboveShip", "SetIndicatorIconNum",
        "GetIndicatorIconNum", "SetIndicatorIconPositionX",
        "GetIndicatorIconPositionX", "SetIndicatorIconPositionY",
        "GetIndicatorIconPositionY")},
    *{("WeaponProperty", n) for n in (
        "GetDirection", "SetDirection", "GetRight", "SetRight", "GetUp",
        "SetUp", "GetOrientationForward", "GetOrientationUp",
        "GetOrientationRight", "SetOrientation")},
    *{("EnergyWeaponProperty", n) for n in (
        "SetLength", "GetLength", "SetWidth", "GetWidth",
        "SetLengthTextureTilePerUnit", "GetLengthTextureTilePerUnit",
        "GetArcWidthAngles", "SetArcWidthAngles", "GetArcHeightAngles",
        "SetArcHeightAngles")},
    ("ShieldProperty", "SetSkinShielding"),
    ("ShieldProperty", "GetSkinShielding"),
    *{("WeaponSystemProperty", n) for n in (
        "GetAimedWeapon", "SetTorpedoScript", "GetTorpedoScript",
        "GetFiringChains")},
    # C runtime phase 2 Task 9: the subsystem family's engine-facing names,
    # where the deleted Python methods sat.
    *{("CloakingSubsystem", n) for n in (
        "GetTransitionFraction", "_force_decloak",)},
    *{("ImpulseEngineSubsystem", n) for n in (
        "GetAuthoredMaxAccel", "GetAuthoredMaxAngularAccel",
        "GetAuthoredMaxAngularVelocity", "GetAuthoredMaxSpeed", "SetMaxAccel",
        "SetMaxAngularAccel", "SetMaxAngularVelocity", "SetMaxSpeed",)},
    *{("PoweredSubsystem", n) for n in (
        "GetNormalPowerPerSecond", "GetPowerPerSecond",
        "SetNormalPowerPerSecond", "SetPowerPerSecond",)},
    *{("RepairSubsystem", n) for n in (
        "GetMaxRepairPoints", "GetNumRepairTeams", "HandleIncreasePriority",
        "_repair_queue", "_clear_repair_queue",)},
    # C runtime phase 2 Task 15 fix round 1: the warp engine's state read;
    # T20 slice 20-WE: the slide's presence and its end.
    ("WarpEngineSubsystem", "IsWarping"),
    ("WarpEngineSubsystem", "is_dewarp_driving"),
    ("WarpEngineSubsystem", "_end_dewarp_drive"),
    *{("SensorSubsystem", n) for n in (
        "GetMaxProbes", "SetBaseSensorRange", "SetMaxProbes",)},
    # C runtime phase 2 Task 19: the known set, the probe walk and the
    # radiation outage flag, where the deleted Python methods (and the
    # contact manager's descriptor write) sat.
    *{("SensorSubsystem", n) for n in (
        "probes", "AddKnownObject", "RemoveKnownObject",
        "_forget_known_objects",)},
    ("ShipSubsystem", "_radiation_outage"),
    *{("ShieldSubsystem", n) for n in (
        "GetCurrentShields", "HasShields", "SetCurrentShields",
        "SetMaxShields", "SetShieldChargePerSecond",)},
    *{("ShipSubsystem", n) for n in (
        "GetArcHeightAngles", "GetArcWidthAngles", "GetCoreScale",
        "GetCritical", "GetDamageRadiusFactor", "GetDirection", "GetIconNum",
        "GetIconPositionX", "GetIconPositionY", "GetIndicatorIconNum",
        "GetIndicatorIconPositionX", "GetIndicatorIconPositionY",
        "GetInnerCoreColor", "GetInnerShellColor", "GetLength",
        "GetLengthTextureTilePerUnit", "GetMainRadius", "GetMaxDamage",
        "GetMaxDamageDistance", "GetNumSides", "GetOrientationForward",
        "GetOrientationRight", "GetOrientationUp", "GetOuterCoreColor",
        "GetOuterShellColor", "GetPerimeterTile", "GetPhaserWidth",
        "GetPosition2D", "GetPrimary", "GetRight", "GetTaperMaxLength",
        "GetTaperMinLength", "GetTaperRadius", "GetTaperRatio",
        "GetTargetable", "GetTextureName", "GetTextureSpeed", "GetUp",
        "GetWidth", "IsDamaged", "IsDestroyed", "IsIconAboveShip",
        "SetCritical", "SetDamageRadiusFactor", "SetDamaged", "SetDestroyed",
        "SetDirection", "SetDisabledPercentage", "SetMaxCondition", "SetName",
        "SetPrimary", "SetRadius", "SetRepairComplexity", "SetRight",
        "SetTargetable", "SetUp", "_climb_to_ship", "_has_arc",
        "_owning_ship",)},
    # T20 slice 20-Z2 A6: THE STRIP (weapons_native.h), where the deleted
    # Python methods sat.
    ("ShipSubsystem", "_emitter_world_position"),
    ("ShipSubsystem", "_strip_emit_position"),
    # C runtime phase 2 Task 11: the weapon family's engine-facing names
    # where the deleted Python methods sat (methods/weapon.def).
    *{("PhaserBank", n) for n in (
        "IsBeamOn", "accumulate_dwell", "take_dwell",)},
    *{("PhaserSystem", n) for n in (
        "GetAimedWeapon", "SetAimedWeapon", "_can_engage",)},
    *{("PulseWeapon", n) for n in (
        "IsBeamOn", "_shot_cost", "accumulate_dwell", "take_dwell",)},
    *{("TorpedoSystem", n) for n in (
        "AddAmmoType", "CycleAmmoType", "GetCurrentAmmoSlot",
        "GetSelectableAmmoSlots", "IsAmmoTypeSelectable",
        "SetCurrentAmmoSlot", "_post_cant_fire", "_unload_all_tubes",)},
    *{("TorpedoTube", n) for n in (
        "_reload_slot_progress", "_resize_slots", "_restart_reloading_slots",
        "_set_slot",)},
    *{("TractorBeam", n) for n in (
        "IsBeamOn", "accumulate_dwell", "take_dwell",)},
    *{("TractorBeamSystem", n) for n in (
        "IsEngaged", "_any_child_firing", "_wants_power",)},
    *{("WeaponSystem", n) for n in (
        "GetFiringChains", "GetForceUpdate", "GetNumTargets", "GetNumWeapons",
        "GetSingleFire", "GetTarget", "GetWeaponSystemType", "IsDamaged",
        "IsDestroyed", "IsDumbFire", "IsMemberOfGroup", "IsSkewFire",
        "SetSingleFire", "SetTarget", "SetWeaponSystemType",
        "_active_chain_groups", "_add_target", "_can_engage",
        "_target_members",)},
    # C runtime phase 2 Task 13: ShipClass's engine-facing names, where the
    # deleted Python methods sat (ships_native.h).
    *{("ShipClass", n) for n in (
        "GetGenus", "SetGenus", "GetSpecies", "SetSpecies", "GetShipName",
        "SetShipName", "GetAIString", "SetAIString", "GetDamageResolution",
        "SetDamageResolution", "GetModelFilename", "SetModelFilename",
        "IsStationary", "SetStationary", "IsImmobile",
        "GetDeathExplosionSound", "SetDeathExplosionSound", "GetSpecularKs",
        "_attach_subsystem", "AddPoweredConsumer", "SetSensorSubsystem",
        "SetImpulseEngineSubsystem", "SetWarpEngineSubsystem",
        "SetTorpedoSystem", "SetPhaserSystem", "SetPulseWeaponSystem",
        "SetTractorBeamSystem", "GetShieldSubsystem", "SetShieldSubsystem",
        "SetPowerSubsystem", "SetRepairSubsystem", "IsTryingToCloak",
        "SetCloakingSubsystem", "SetHull", "GetObjectEmitters",
        "set_manual_target_offset", "is_using_target_offset",
        "IsImmuneToDamage")},
    # C runtime phase 2 Task 17: the AI family's accessors and edge hooks
    # where the deleted Python methods sat (the engine's, never BC's).
    *{("ConditionScript", n) for n in (
        "RegisterExternalFunctions", "GetModuleName", "GetClassName",
        "GetArguments")},
    *{("ArtificialIntelligence", n) for n in (
        "GetExternalFunctions", "SetInactive", "_on_activated",
        "_on_deactivated", "ForceUpdate")},
    ("PlainAI", "GetScriptModule"),
    ("PriorityListAI", "GetAIs"),
    ("RandomAI", "GetAIs"),
    *{("ConditionalAI", n) for n in (
        "GetEvaluationFunction", "GetConditions", "_on_activated",
        "_on_deactivated")},
    ("ConditionEventCreator", "GetConditions"),
    ("ConditionEventCreator", "GetEvent"),
    *{("BuilderAI", n) for n in (
        "GetModuleName", "GetAIBlock", "GetDependencies",
        "GetDependencyObjects")},
    # T20 slice 20-W: FloatRangeWatcher's value push, where the deleted
    # Python method sat.
    ("FloatRangeWatcher", "_update"),
    # T20 slice 20-L (Ruling T20-1 D3, decision L-1): the engine- and
    # test-facing entry points that were ENGINE "T20" -- the event bus's
    # registration and introspection, the timer and time-slice managers'
    # ticks and queues, the particle controller's sheet setter and
    # emission reads.
    *{("TGEventHandlerObject", n) for n in (
        "AddOldestPythonFuncHandlerForInstance", "GetInstanceHandlers",
        "GetAllInstanceHandlers", "GetDispatchDepth")},
    ("TGPythonInstanceWrapper", "GetAllInstanceMethodHandlers"),
    *{("TGEventManager", n) for n in (
        "GetBroadcastHandlers", "GetBroadcastMethodHandlers",
        "GetBroadcastMethodIndex", "RemoveAllBroadcastHandlers",
        "RemoveBroadcastHandlersIf")},
    ("TGTimerManager", "tick"),
    ("TGTimerManager", "get_time"),
    *{("TimeSliceProcessManager", n) for n in (
        "Add", "Remove", "clear", "_live", "count", "tick")},
    *{("AnimTSParticleController", n) for n in (
        "SetTextureCells", "stop_emitting", "is_emitting",
        "has_live_particles", "_effective_stop_age")},
    # C runtime phase 2 Task 16: ArticulatedPartProperty is ours (BC has no
    # articulation surface), every method an extension.
    *{("ArticulatedPartProperty", n) for n in (
        "SetPivot", "SetAxis", "SetStateAngle", "SetDetachFraction",
        "GetName", "SetAnchor", "SetTransitionSeconds", "SetStatePose",
        "SetBreakFraction", "pose6_for", "pose_for", "authored_states")},
}


def _cls(module, qualname):
    obj = importlib.import_module(module)
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


def _entries():
    """[(class name, info)] for every registry entry, in registry order."""
    out = []
    for cls_name in _h.method_table_classes():
        for name, mid in _h.method_table(cls_name):
            info = _h.method_table_info(mid)
            assert (info["class"], info["name"]) == (cls_name, name), info
            out.append((cls_name, info))
    return out


def _id(cls_name, name):
    for n, mid in _h.method_table(cls_name):
        if n == name:
            return mid
    raise KeyError((cls_name, name))


_METHOD_RE = re.compile(
    r"^\s*METHOD\(\s*(\w+)\s*,\s*(\w+)\s*,\s*(.+?)\s*,\s*(METH_[A-Z_]+(?:\s*\|\s*METH_[A-Z_]+)*)\s*\)\s*$",
    re.M)


def _def_lines():
    """{(class, name): (family, c_function as spelled, flags)} from the .def
    files, the declaration itself."""
    out = {}
    for fam in FAMILIES:
        with open(os.path.join(_METHODS, fam + ".def"), encoding="utf-8") as f:
            text = f.read()
        for cls_name, name, fn, flags in _METHOD_RE.findall(text):
            fn = fn.strip()
            while fn.startswith("(") and fn.endswith(")"):
                fn = fn[1:-1].strip()
            assert (cls_name, name) not in out, (cls_name, name)
            out[(cls_name, name)] = (fam, fn, " ".join(flags.split()))
    return out


# ── the tables are C's ──────────────────────────────────────────────────────

def test_one_def_file_per_family():
    assert sorted(os.path.basename(p)[:-4]
                  for p in glob.glob(os.path.join(_METHODS, "*.def"))) == \
        sorted(FAMILIES)
    assert _h.method_table_families() == FAMILIES


def test_the_python_tables_are_gone():
    for name in ("_table", "_global_calls", "_fixed", "_row_getters",
                 "_death_getters", "_node_getters", "_ai_condition_getters",
                 "_child_getters", "_match_getters", "_condition_getters",
                 "_computed_getters", "_event_bus", "_time_slice",
                 "_event_tables", "_timers", "_debris_chunks", "_particles",
                 "_set_getters", "_torpedo_getters"):
        assert not hasattr(c_getters, name), name


def test_the_registry_is_the_def_files():
    lines = _def_lines()
    got = {}
    for cls_name, info in _entries():
        got[(cls_name, info["name"])] = info
    assert set(got) == set(lines)
    for key, (fam, _fn, flags) in lines.items():
        assert got[key]["family"] == fam, key
        assert got[key]["flags"] == _FLAGS[flags], key


def test_method_table_of_an_unknown_class_is_empty():
    assert _h.method_table("NoSuchClass") == ()
    with pytest.raises(TypeError):
        _h.method_table(1)
    with pytest.raises((IndexError, ValueError)):
        _h.method_table_info(len(_entries()) + 5)


# ── the 136 BASE entries resolve identically ────────────────────────────────

def test_the_136_base_entries_resolve_identically():
    assert len(BASE) == 136
    lines = _def_lines()
    for module, qualname, meth, kind, reads, fn, flags in BASE:
        cls = _cls(module, qualname)
        if (qualname, meth) in DELETED:
            # No entry, no attribute: the name is gone.
            assert meth not in vars(cls), (qualname, meth)
            assert (qualname, meth) not in lines, (qualname, meth)
            assert meth not in dict(_h.method_table(qualname)), (qualname, meth)
            continue
        if (qualname, meth) in MOVED:
            # The same C function, its row on the BC class that declares it;
            # the BASE class keeps no entry of the name.
            assert (qualname, meth) not in lines, (qualname, meth)
            assert meth not in dict(_h.method_table(qualname)), (qualname, meth)
            qualname = MOVED[(qualname, meth)]
            cls = c_getters.class_of(qualname)
            reads = "%s.%s" % (qualname, meth)
        if (qualname, meth) in RETIRED:
            # The native type's own method; no entry.
            d = vars(_h.DebrisChunkBase)[meth]
            assert type(d).__name__ == "method_descriptor", (qualname, meth)
            assert meth not in vars(cls), (qualname, meth)
            assert (qualname, meth) not in lines, (qualname, meth)
            continue
        want = "fixed:" + reads if kind == "fixed" else reads
        if (qualname, meth) in RENAMED:
            assert reads == RENAMED[(qualname, meth)]
            want = "fixed:%s.%s" % (qualname, meth)
        d = vars(cls)[meth]
        assert type(d).__name__ == "method_descriptor", (qualname, meth)
        assert _h.method_getter_target(d) == (cls, meth, want), (qualname, meth)
        assert (cls, meth, want) in c_getters.INSTALLED
        info = _h.method_table_info(_id(qualname, meth))
        assert info["kind"] == kind and info["reads"] == want, info
        assert info["flags"] == _FLAGS[flags], (qualname, meth)
        _fam, spelled, _fl = lines[(qualname, meth)]
        if kind == "fixed":
            assert spelled == fn, (qualname, meth, spelled, fn)
        elif kind == "slot":
            assert spelled == "SLOT(%s)" % reads, spelled
        else:
            g, c = reads[:-2].split(".")
            assert re.sub(r"\s", "", spelled) == "GLOBAL_CALL(%s,%s)" % (g, c)
    # The renamed ids still bind their BASE id's C function.
    for (cls_name, name), old in RENAMED.items():
        src_cls, src_name = old.split(".")
        assert _h.method_table_info(_id(cls_name, name))["fn"] == \
            _h.method_table_info(_id(src_cls, src_name))["fn"] != 0
    # ... and nothing else is in the registry but the families later tasks
    # added (ADDED).
    by_family = {}
    for _cls_name, info in _entries():
        by_family[info["family"]] = by_family.get(info["family"], 0) + 1
    base_families = {}
    for module, qualname, meth, *_rest in BASE:
        if (qualname, meth) in RETIRED or (qualname, meth) in DELETED:
            continue
        qualname = MOVED.get((qualname, meth), qualname)
        fam = _h.method_table_info(_id(qualname, meth))["family"]
        base_families[fam] = base_families.get(fam, 0) + 1
    assert {f: n - base_families.get(f, 0) for f, n in by_family.items()
            if n != base_families.get(f, 0)} == ADDED
    assert len(_entries()) == (136 - len(RETIRED) - len(DELETED) +
                               sum(ADDED.values()))
    assert len(c_getters.INSTALLED) == len(_entries())


# ── the table matches BC's surface ──────────────────────────────────────────

def _bc_surface(cls_name):
    cls = c_getters.class_of(cls_name)
    try:
        bcs = app_surface.bc_classes_of(cls)
    except TypeError:
        bcs = ()
    names = set()
    for b in bcs:
        names |= surface_of(b)
    return names


def test_method_table_matches_surface():
    """Every entry's name is on its class's BC surface, or its `.def` marks
    it EXTENSION (ours, permanent, pinned: EXTENSIONS), or ENGINE with the
    task that removes it (ruling: none at the END; ENGINE is empty since T20
    slice 20-L)."""
    marked = {}
    extended = set()
    for cls_name, info in _entries():
        key = (cls_name, info["name"])
        on_surface = info["name"] in _bc_surface(cls_name)
        if info["extension"] is not None:
            assert info["engine"] is None, key
            assert not on_surface, "%s.%s is BC surface but marked EXTENSION" % key
            assert info["extension"].startswith("ours: "), (key, info["extension"])
            extended.add(key)
            continue
        if info["engine"] is None:
            assert on_surface, \
                "%s.%s is not BC surface and not ENGINE / EXTENSION" % key
            continue
        assert not on_surface, "%s.%s is BC surface but marked ENGINE" % key
        m = re.match(r"T(\d+): \S", info["engine"])
        assert m and 7 <= int(m.group(1)) <= 20, (key, info["engine"])
        marked[key] = "T" + m.group(1)
    assert marked == ENGINE
    assert extended == EXTENSIONS


def test_the_table_classes_are_unique_engine_classes():
    """The registry is keyed by class name: each names exactly one installed
    App class (install() resolves it by __qualname__)."""
    for cls_name in _h.method_table_classes():
        cls = c_getters.class_of(cls_name)
        assert cls.__qualname__ == cls_name
        assert cls.__module__ == "App" or cls.__module__.startswith("engine.")


# ── patches and subclasses ──────────────────────────────────────────────────

def _timer_fires(monkeypatch, patch):
    """How often the NATIVE timer walk (TGTimerManager.tick, C over the
    timer's native record) fires a repeating timer set to start 1.0, delay
    1.0 through the C setters, over six 0.5 s ticks -- with `patch(timer)`
    applied after the C setters ran. Returns (fires, the timer)."""
    import sys
    import types
    from engine.appc.events import (TGEvent_Create, TGEventHandlerObject,
                                    TGEventManager)
    from engine.appc.timers import TGTimer, TGTimerManager
    fired = []
    mod = types.ModuleType("_mt_timer_probe")
    mod.cb = lambda obj, ev: fired.append(1)
    monkeypatch.setitem(sys.modules, "_mt_timer_probe", mod)
    em = TGEventManager()
    tm = TGTimerManager(em)
    dest = TGEventHandlerObject()
    ev = TGEvent_Create()
    ev.SetEventType(8061)
    ev.SetDestination(dest)
    dest.AddPythonFuncHandlerForInstance(8061, "_mt_timer_probe.cb")
    t = TGTimer()
    t.SetTimerStart(1.0)
    t.SetDelay(1.0)
    t.SetDuration(-1.0)
    t.SetEvent(ev)
    patch(t)
    tm.AddTimer(t)
    for _ in range(6):
        tm.tick(0.5)
    return len(fired), t


def test_patched_method_reaches_python_callers_only(monkeypatch):
    """The native timer walk reads the timer's record (what the C
    SetDelay wrote), never GetDelay / SetDelay as the class or the instance
    has them now: a class-level and an instance-level patch change what a
    Python caller sees and nothing the walk does."""
    from engine.appc.timers import TGTimer
    baseline, _ = _timer_fires(monkeypatch, lambda t: None)
    assert baseline == 3          # at 1.0, 2.0 and 3.0

    def patch(t):
        monkeypatch.setattr(TGTimer, "GetDelay", lambda self: 0.25)
        monkeypatch.setattr(TGTimer, "SetDelay", lambda self, v: None)
        monkeypatch.setattr(TGTimer, "GetTimerStart", lambda self: 0.0)
        monkeypatch.setattr(t, "GetDuration", lambda: 0.5, raising=False)
        t.SetDelay(0.1)           # the patch: the record keeps 1.0
    fires, t = _timer_fires(monkeypatch, patch)
    assert fires == baseline      # the walk followed the record
    assert t.GetDelay() == 0.25   # Python callers: the class patch
    assert t.GetTimerStart() == 0.0
    assert t.GetDuration() == 0.5  # ... and the instance patch
    monkeypatch.undo()
    assert (t.GetTimerStart(), t.GetDelay(), t.GetDuration()) == \
        (1.0, 1.0, -1.0)          # the C getters read the record


def test_the_c_function_ignores_a_patch_through_the_table(monkeypatch):
    """The registry's own handle on the C function (what a native caller
    added by T7+ calls: method_table::entries()), exercised through the
    test-only method_table_call."""
    from engine.appc.timers import TGTimer
    t = TGTimer()
    t.SetDelay(2.5)
    mid = _id("TGTimer", "GetDelay")
    monkeypatch.setattr(TGTimer, "GetDelay", lambda self: "patched")
    assert t.GetDelay() == "patched"            # a Python caller: the patch
    assert _h.method_table_call(mid, t) == 2.5  # native code: the C function
    monkeypatch.undo()
    assert t.GetDelay() == 2.5
    # A METH_O entry too, its argument passed.
    set_id = _id("TGTimer", "SetDelay")
    monkeypatch.setattr(TGTimer, "SetDelay", lambda self, v: None)
    t.SetDelay(9.0)
    assert t.GetDelay() == 2.5
    assert _h.method_table_call(set_id, t, 4.0) is None
    assert t.GetDelay() == 4.0


def test_a_second_class_with_a_table_name_from_another_module_is_refused():
    from engine.appc.timers import TGTimer
    other = type("TGTimer", (), {"__module__": "tests.unit._mt_other"})
    with pytest.raises(TypeError, match="engine.appc.timers.TGTimer"):
        c_getters.install(other)
    assert "GetDelay" not in vars(other)
    assert c_getters.class_of("TGTimer") is TGTimer


def test_method_table_call_checks_its_receiver():
    with pytest.raises(TypeError):
        _h.method_table_call(_id("TGTimer", "GetDelay"), object())


@pytest.mark.mutates_engine_classes
def test_subclass_method_wins():
    from engine.appc.timers import TGTimer

    class Sub(TGTimer):
        def GetDelay(self):
            return "sub"
    s = Sub()
    s.SetDelay(3.0)
    assert s.GetDelay() == "sub"
    # Installing the table again (what each defining module does once) never
    # touches a subclass's own method.
    c_getters.install(TGTimer)
    assert s.GetDelay() == "sub"
    assert vars(Sub)["GetDelay"].__qualname__.endswith("Sub.GetDelay")
    assert _h.method_table_call(_id("TGTimer", "GetDelay"), s) == 3.0
    # A subclass without its own inherits the C method.

    class Plain(TGTimer):
        pass
    p = Plain()
    p.SetDelay(1.5)
    assert p.GetDelay() == 1.5
    assert "GetDelay" not in vars(Plain)


# ── app_surface: a C method counts as real ──────────────────────────────────

def test_a_c_method_counts_as_real_for_the_surface_install():
    """An engine class named as a table class gets no throwaway stub for a
    name its method table provides (c_getters.install puts the C method
    there right after the class body); other surface names still get
    theirs."""
    from engine.core.ids import TGObject
    table = {n for n, _ in _h.method_table("TGTimer")}
    other = sorted(surface_of("TGTimer") - table - set(dir(TGObject)))
    assert other
    C = type("TGTimer", (TGObject,), {"__module__": "engine.appc._mt_probe"})
    assert not table & set(vars(C)), sorted(table & set(vars(C)))
    assert app_surface.is_stub(vars(C)[other[0]])
    # A class outside the engine (a double) keeps BC's stubs: nothing
    # installs C methods on it.
    D = type("TGTimer", (TGObject,), {"__module__": "tests.unit._mt_probe"})
    assert all(app_surface.is_stub(vars(D)[n]) for n in table)
    # The real class's C methods are real (ids.implements, verify).
    from engine.appc.timers import TGTimer
    from engine.core.ids import implements
    assert implements(TGTimer(), "GetDelay")
    assert not app_surface.is_stub(vars(TGTimer)["GetDelay"])


# ── the property data bag (Task 5 review carry) ─────────────────────────────

def _public_tgobject_names():
    from engine.core.ids import TGObject
    return {n for n in vars(TGObject) if not n.startswith("_")}


def test_the_property_bag_masks_every_public_tgobject_name():
    from engine.appc import properties
    from engine.appc.properties import TGModelProperty
    own = vars(TGModelProperty)
    masked = {n for n, v in own.items()
              if isinstance(v, _h.PropertyMask)}
    real = {n for n, v in own.items()
            if not isinstance(v, _h.PropertyMask)}
    assert masked == _public_tgobject_names() - real
    assert "GetObjID" in masked


@pytest.mark.mutates_engine_classes
def test_a_name_installed_on_tgobject_later_is_masked_too(monkeypatch):
    from engine.appc import properties
    from engine.appc.properties import ShieldProperty, TGModelProperty
    from engine.core.ids import TGObject
    assert "GetDelay" not in vars(TGObject)
    extra = (("GetDelay", _id("TGTimer", "GetDelay")),)
    real = c_getters._method_table
    monkeypatch.setattr(c_getters, "_method_table",
                        lambda n: real(n) + (extra if n == "TGObject" else ()))
    try:
        c_getters.install(TGObject)
        assert type(vars(TGObject)["GetDelay"]).__name__ == "method_descriptor"
        assert isinstance(vars(TGModelProperty)["GetDelay"],
                          _h.PropertyMask)
        p = ShieldProperty("probe")
        p.SetDelay(7)               # the bag's setter, as before
        assert p.GetDelay() == 7    # the bag's getter, not the timer's C one
        test_the_property_bag_masks_every_public_tgobject_name()
    finally:
        type.__delattr__(TGObject, "GetDelay")
        if "GetDelay" in vars(TGModelProperty):
            type.__delattr__(TGModelProperty, "GetDelay")
        monkeypatch.undo()
        c_getters.install(TGObject)
    test_the_property_bag_masks_every_public_tgobject_name()


# ── the remembered resolution follows the class's MRO ───────────────────────

def test_a_remembered_miss_is_dropped_when_the_class_moves_onto_an_app_class(
        monkeypatch):
    """call_native remembers resolve_fixed's answer per (type, name) under
    the type's version tag (method_table.cc resolve_remembered, read by a
    native post through resolve_native). A class with no App class
    declaring AddEvent on its MRO is remembered as a miss, which a native
    post refuses (CPA-80, T20 slice 20-Z2: no stand-in arm; its override is
    never asked); moved onto TGEventManager (`__bases__`), its tag is
    renewed and the next native post calls the C AddEvent, never the
    subclass's Python override (18-2)."""
    import App
    from engine.appc.events import TGEventManager, TGObject
    from engine.appc.ships import ShipClass
    from tests.helpers import event_posts

    asked = []

    class Sub(TGObject):
        def AddEvent(self, evt):
            asked.append(evt.GetEventType())

    def native_post(manager):
        monkeypatch.setattr(App, "g_kEventManager", manager)
        ship = ShipClass()
        _h.warp_start_flight(
            ship, _h.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {}))

    for _ in range(2):                      # the miss, remembered, and
        with pytest.raises(TypeError, match="Sub"):  # answered from memory
            native_post(Sub())
    assert asked == []

    Sub.__bases__ = (TGEventManager,)
    manager = Sub()
    seen = []
    event_posts.observe(
        monkeypatch,
        lambda evt, _orig: (seen.append(evt.GetEventType()), _orig(evt))[1],
        manager=manager)
    native_post(manager)
    assert seen == [App.ET_IN_SYSTEM_WARP]  # the C AddEvent ran the post
    assert asked == []                      # the override was not asked
