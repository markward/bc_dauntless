# R2 recon: Tracks 3 + 4 (subsystems + properties; weapons, projectiles, debris, rocks, damage)

Tree: worktree `native-app-stage0`, branch `ws/native-objects` at `dd64a3580` (= phase 1 tip `c4eaf874d` + the spec).
Read-only. Labels: **[code]** = read at file:line; **[meas]** = a command I ran (shown or saved under
`scratchpad/p2-recon/r2/`); **[inf]** = my inference.

Raw AST outlines (every class, method line + length, class-level descriptors), saved for the plan writer
[meas, `scratchpad/p2-recon/r2/outline.py`]:
- `r2/subsystems_outline.txt` (subsystems.py), `r2/weapons_outline.txt` (weapon_subsystems.py),
  `r2/misc1.txt` (native_subsystems, subsystem_types, subsystem_cascade, defensive_cloak, tractor, weapon_config,
  projectiles, torpedo_scan, debris_chunk, combat), `r2/misc2.txt` (hull_breakup, death_cascade, ship_death,
  splash_damage, internal_blast, warp_core_breach, part_severance, visible_damage, collisions, native_collisions,
  death_check, rocks/{rock,death,breakup,motion,vfx,minors}).
- `r2/tests_family.txt`: 723 test files that import these modules, each with `__dict__` count, setattr count and
  private-family-attribute count.

Note on the starting maps: the group reports were written at `5833fd759`; phase 1 since then deleted
`collision_avoidance.py`, the Python torpedo scan (`torpedo_scan.PythonTorpedoScan`), and `beam_blockers.py`
(moved to `tests/helpers/beam_blockers_oracle.py`) [meas: `git diff --stat 5833fd759..HEAD`]. Line numbers below
are at HEAD.

---

## 0. Headline facts

1. **Every Python body in these families runs per SDK call, per event delivery or per setup; none runs per
   tick** [code]. The per-tick work is already native: subsystem stage `native_subsystems.step_all:230` → one
   `combat_subsys_run` per set (`native/src/combat/src/subsystem_step.cc:799`); K0 `native_combat.k0_weapons:10508`;
   K1 SDK routes `:10292-10437`; K2 `k2_phasers:11026`; K3 `run_k3:11870`; K4 `k4_update:11671`; tractors
   `tractor_force_step:10399`; defensive cloak `defensive_cloak.tick_defensive_cloak:166`; collisions
   `native_collisions.tick:208` → `collisions_run` (`native/src/host/collision_stops.cc:571`); death walk
   `_h.death_advance` (`ship_death.py:156`); chunk tick `_h.chunks_tick`. The one per-frame Python left is
   `hull_breakup.drain` (`host_loop.py:11356-11358`; two dict loops, empty in steady state).
2. **The seam is ~152 per-field descriptors**: 88 in `subsystems.py`, 51 in `weapon_subsystems.py`, 13 in
   `projectiles.py` [meas: grep of `= native_combat.Owned*|*Field(` class attributes]. All are `Owned*` kinds:
   the C++ row is the only copy. So "fields become C++ members" is mostly re-homing: the values already live in
   `SubsystemRow` (`mirror.h:832-958`, ~125 members), `PropertyRow` (`:960`), `AmmoRow` (`:981`), the torpedo
   table (`torpedo_table.cc`) and the chunk records (`debris_chunks.cc`).
3. **UpdateCharge has no engine caller** [code]. Its only caller is the frozen K0 oracle
   (`tests/helpers/oracle_k0.py:50` `emitter.UpdateCharge(dt)`); K0's C steps are `step_energy`/`step_pulse`/
   `pulse_watch`/`step_tube` (`k0_charging.cc:432-455`). "UpdateCharge becomes the C step" = install those as the
   method; the Python bodies (`weapon_subsystems.py:904-949`, `:2592-2604`, `:2646-2683`) must first be frozen into
   `tests/helpers/oracle_k0.py` (it calls the class method today), or K0's differentials compare C with C.
   App surface: `UpdateCharge` is bound on EnergyWeapon / PhaserBank / PulseWeapon / TractorBeamProjector in the
   SDK App.py (`App.py:6440, 6510`; `tools/probes/results/q13c_symbol_map.txt:4357,9912,12076,34157`).
4. **Nothing in these families draws Python `random` except two bodies**: `debris_chunk.spawn` (S2) and the death
   blast's hull point through `ObjectClass.GetRandomPointOnModel` (S2). All other gameplay draws here are already
   S1 (`GetRandomNumber`) [code; table §8].
5. **Collision fallback deletion reaches one non-goal module**: `engine/rocks/scenery_contact.py` (rock-field
   contact, our feature) calls `collisions._resolve_body:78`, `_Body:81`, `_bubble_contact:90`, `_BUBBLE_MISS:91`,
   `COLLISION_RESTITUTION:110`, `_ke_damage:116`, `_trace_own_hull:123`, `scuff_radius_gu:137` [code]. Those
   helpers cannot be deleted with `resolve_collisions` unless scenery_contact is ported or keeps them.

---

## 1. Inventory

### 1.1 Classes in scope [code]

| Class (ours) | File:lines | BC class / base | Created by today | Row kind |
|---|---|---|---|---|
| `ShipSubsystem(TGEventHandlerObject)` | `subsystems.py:351-1380` | ShipSubsystem (43 own) | `__init__:437` (registers row first: `native_combat.register(self,"Subsystem")` `:440`); pods `ShipSubsystem(name)` `ships.py:1861` | SubsystemRow |
| `PoweredSubsystem(ShipSubsystem)` | `:1435-1562` | PoweredSubsystem | base only | SubsystemRow |
| `HullSubsystem(ShipSubsystem)` | `:1566-1580` | HullClass | `ships.py` SetupProperties (HullProperty pass, `:1585`) | SubsystemRow |
| `SensorSubsystem(PoweredSubsystem)` | `:1583-1824` | SensorSubsystem | `ShipClass_Create` `ships.py:2320` | SubsystemRow |
| `ImpulseEngineSubsystem(PoweredSubsystem)` | `:1827-1911` | ImpulseEngineSubsystem | `ships.py:2321` | SubsystemRow |
| `_DewarpDrive` (slots) | `:1914-1947` | none (our design) | `WarpEngineSubsystem._begin_dewarp_drive:2115` | encoded into `_dewarp_drive` OwnedOptView |
| `WarpEngineSubsystem(PoweredSubsystem)` | `:1950-2179` | WarpEngineSubsystem | `ships.py:2322` | SubsystemRow |
| `ShieldSubsystem(PoweredSubsystem)` | `:2206-2523` | ShieldClass | `ships.py:2323` | SubsystemRow |
| `PowerSubsystem(ShipSubsystem)` | `:2526-2771` | PowerSubsystem | `ships.py:2324` | SubsystemRow |
| `_RepairQueueField(OwnedRefList)` | `:2793-2819` | none | class attr | descriptor |
| `RepairSubsystem(PoweredSubsystem)` | `:2839-2991` | RepairSubsystem | `ships.py:2325` | SubsystemRow (`is_repair_bay`) |
| `CloakingSubsystem(PoweredSubsystem)` | `:3001-3298` | CloakingSubsystem | `CloakingSubsystem_Create` `App.py:660`; SetupProperties `ships.py:1690` | SubsystemRow |
| `_EnergyWeaponFireMixin` | `weapon_subsystems.py:723-1013` | EnergyWeapon | mixin | — |
| `Weapon(ShipSubsystem)` | `:1090-1213` | Weapon | base | SubsystemRow |
| `WeaponSystem(PoweredSubsystem)` | `:1216-1489` | WeaponSystem | base | SubsystemRow |
| `TorpedoAmmoType` (plain object) | `:1538-1633` | TorpedoAmmoType | `TorpedoSystem.LoadAmmoType:1732` / `AddAmmoType:1829` | AmmoRow |
| `TorpedoSystem(WeaponSystem)` | `:1636-2037` | TorpedoSystem | `ships.py:2316` | SubsystemRow (`weapon_kind`) |
| `_HeldFireWeaponSystem(WeaponSystem)` | `:2114-2133` | none | base | — |
| `PhaserSystem` | `:2144-2189` | PhaserSystem | `ships.py:2317` | SubsystemRow |
| `PulseWeaponSystem` | `:2192-2201` | PulseWeaponSystem | `ships.py:2318` | SubsystemRow |
| `TractorBeamSystem` | `:2204-2346` | TractorBeamSystem | `ships.py:2319` | SubsystemRow |
| `PhaserBank(_EnergyWeaponFireMixin, WeaponSystem)` | `:2357-2459` | PhaserBank | SetupProperties pass 4 `ships.py:1816` (`child_cls(prop.GetName())`) | SubsystemRow |
| `PulseWeapon(...)` | `:2462-2612` | PulseWeapon | `ships.py:1816` | SubsystemRow |
| `TractorBeam(...)` | `:2615-2683` | TractorBeamProjector | `ships.py:1816` | SubsystemRow |
| `TorpedoTube(Weapon)` | `:2698-3206` | TorpedoTube | `ships.py:1816` | SubsystemRow |
| `_TorpVelocity(OwnedTorpPoint)` | `projectiles.py:31-44` | — | class attr | descriptor |
| `Torpedo(ObjectClass)` | `projectiles.py:47-332` | Torpedo (21 own) | `weapon_subsystems._new_projectile:559` (`Torpedo()`, then `mod.Create(torp)` `:570`) | torpedo table row (`torpedo_row_add`), NO Object row ("row-less by design") |
| `_ActiveList(list)` | `projectiles.py:340-400` | — | module `_active` | mirrors into torpedo table order |
| `NativeTorpedoScan` | `torpedo_scan.py:29-66` | — | `get_scan:73` | `torpedo_scan_*` bindings |
| `DebrisChunk` (plain class, NOT ObjectClass) | `debris_chunk.py:56-166` | none (our design) | `debris_chunk.spawn:172` → `DebrisChunk(...)` `:213` → `_h.chunk_spawn` `:87` | chunk record (`debris_chunks.cc`) |
| `RockClass(ShipClass)` | `engine/rocks/rock.py:16-56` | none (our design; SDK sees ShipClass) | `maybe_become_rock:84` reassigns `ship.__class__ = RockClass` `:98` (called from `ShipClass.SetupProperties` `ships.py:1902-1903`); `RockClass_Create:181`; `DamageableObject_Create:237` (`App.py:134`) | Object row, `is_rock` flag pushed by `native_combat.reclassify:7899` (`:6669`) |

Subsystem factories: there is no SDK `*Subsystem_Create` for subsystems except `CloakingSubsystem_Create`
(`App.py:660`); every other subsystem is made by `ShipClass_Create` (`ships.py:2299-2326`) or
`ShipClass.SetupProperties` (`ships.py:1518`; children pass 4 `:1793-1834`, engine pods pass 5 `:1846-1874`).
`TorpedoSubsystem_Create` (named in the spec §5.1) does not exist [code: grep of `App.py`]. `*_Cast` functions:
`App.py:584-715` (PhaserSystem_Cast ... Weapon_Cast), `Torpedo_Cast:902`, `Torpedo_GetObjectByID:912`.

### 1.2 Fields

Class-level descriptor fields (all OWNED: row is the only copy) [code; full list `r2/*_outline.txt` ATTR lines]:
- `ShipSubsystem`: 43 (`subsystems.py:355-434`): condition family, `_parent_subsystem/_parent_ship/_property`
  (OwnedRef), `_children` (OwnedRefList), mount `_position/_direction/_up/_right` (OwnedPoint), arcs, beam visuals
  (14 scalars + 2 OwnedVecTuple), damage scalars, `_in_repair_queue/_threshold_state/_invincible/
  _repair_complexity/_critical`, `_combined_watcher/_condition_watcher` (CondWatcherField).
- `PoweredSubsystem` 9 (`:1442-1461`, incl. OwnedClassDefault `POWER_MODE`, `DRAWS_DIRECT_FROM_MAIN`);
  `SensorSubsystem` 3 (`:1587-1589`, OwnedIds ×2); `ImpulseEngineSubsystem` 4 (`:1834-1837`);
  `WarpEngineSubsystem` 4 (`:1962-1971`, OwnedOptFloat/OwnedOptView/OwnedRef); `ShieldSubsystem` 6
  (`:2229-2240`, OwnedFloatList/OwnedRampField/ShieldWatchersField); `PowerSubsystem` 11 (`:2549-2561`,
  PowerWatcherField ×2); `RepairSubsystem` 2 (`:2856-2857`, `_RepairQueueField`, OwnedNotifiedSet);
  `CloakingSubsystem` 6 (`:3047-3076`).
- `_EnergyWeaponFireMixin` 10 (`weapon_subsystems.py:742-754`); `Weapon` 4 (`:1120-1123`, OwnedOffset);
  `WeaponSystem` 13 (`:1235-1247`); `TorpedoAmmoType` 3 (`:1548-1551`); `TorpedoSystem` 3 (`:1640-1642`,
  OwnedOptInt, OwnedSlotMap); `PhaserSystem` 1; `TractorBeamSystem` 4 (`:2237-2253`, EngageStateField);
  `PulseWeapon` 4 (`:2470-2479`, ChargeWatcherField); `TorpedoTube` 8 (`:2715-2727`, OwnedMaxReady,
  OwnedFloatList ×2).
- `Torpedo` 13 (`projectiles.py:110-123`: OwnedTorpFloat ×7, `_TorpVelocity`, OwnedTorpRef, OwnedTorpOffset,
  OwnedTorpPoint ×2, OwnedMountKey). Plus 23 `__slots__` names (`:91-101`) that are ordinary slots
  (visuals, `_src`, `_cset`, `_scan_live`, `_rad`, `_id`), and `__dict__["_vis_native"]` (`:181`).
- `DebrisChunk`: none; Python `property`s over `_h.chunk_row`/`chunk_set` (`debris_chunk.py:92-162`); the
  record's C getters installed by `c_getters.install(DebrisChunk)` `:169`; `__dict__["_origin_ref"]` (a weakref,
  `:93`, written by `chunk_spawn`).
- `RockClass`: none of its own; it writes `__dict__` `_model_override`, `_rock_family`, `_rock_generation`
  (`rock.py:22-28`) and owned ShipClass fields `_angular_space`, `_ai` (`:26-29,47`).

Plain `__dict__` attributes (not descriptors) [meas: `r2/plain.py`]:

| Class | Plain attrs (first write line) | Notes |
|---|---|---|
| ShipSubsystem | `_name@441, _child_subsystem@445, _width@492, _inner_shell_color@504, _outer_core_color@505, _texture_name@507, _targetable@527, _primary@528, _damaged@544, _icon_num..._indicator_icon_position_y_px@560-566, _position_2d@569` | UI/visual data; `_targetable` is read by `objects._is_targetable` |
| PoweredSubsystem | `_current_power@1466, _power_source@1486` | |
| SensorSubsystem | `_max_probes@1603, _num_probes@1607` | |
| WarpEngineSubsystem | `_warp_sequence@2009` (an SDK WarpSequence object: Python-object slot), `_warp_effect_time@2010` | |
| _EnergyWeaponFireMixin | `_loop_handle@860` (audio handle) | |
| WeaponSystem | `_weapon_system_type@1255, _next_emitter_index@1259` | (`TractorBeamSystem` makes `_next_emitter_index` owned) |
| TorpedoAmmoType | `_name@1556, _launch_speed@1560, _power_cost@1564, _script@1567` | `_script` = projectile module name |
| PhaserSystem | `_aimed_weapon@2159` | |

Who writes the owned fields from outside the class [code]:
- `ShipClass.SetupProperties` writes weapon privates directly: `cl._transition_duration` `ships.py:1696`;
  `child._max_charge/_min_firing_charge/_normal_discharge_rate/_recharge_rate/_charge_level/_cooldown_time`
  `:1768-1780`; `tube._immediate_delay/_reload_delay/_max_ready/_num_ready` and `tube._resize_slots()`
  `:1785-1791`. Track 2 (SetupProperties) and Tracks 3/4 must move together or these become an accessor layer.
- `ShipSubsystem.SetProperty:589` (134 lines) copies the property's values into owned slots; `PowerSubsystem.
  SetProperty:2590`, `PulseWeapon.SetProperty:2501`. Depends on Track 0 properties being native.
- The kernels and the subsystem stage write rows directly (no Python).
- `sensor_contacts.py:506` writes `sensors._known_objects = ()`.
- `rocks/death.py:270` `piece._rock_generation = gen`; `:286` `piece._publish_velocity(...)`; reads
  `rock.__dict__["_rock_family"/"_rock_generation"]` `:236-237`.
- `part_detach_render.py:109` `chunk._frame_hidden = True`.
- `shuttle_service.py:520` calls `sub._end_dewarp_drive()`.

### 1.3 App methods with Python bodies, by cadence [code; per-method lines in the outline files]

| Class | Per SDK call (App surface bodies) | Per event (delivery from the effect drain) | Setup |
|---|---|---|---|
| ShipSubsystem | ~95 getters/setters `:571-1373` (most 1-3 lines); non-trivial: `SetCondition:815` → `_set_condition:833-856` (native first, then the FALLBACK body `:845-856`), `SetConditionPercentage:858`, `SetMaxCondition:882-894` (native first, FALLBACK `:890-894`), `_condition_changed:896-925` (fallback-only caller), `Repair:963`, `GetWorldLocation:1076`, `IsTypeOf:724` (36), `GetObjType:761`, `GetParentShip:780` (25), `GetConditionWatcher:1211`, `GetCombinedPercentageWatcher:1226`, `AddChildSubsystem:1281`, `IsTargetable/IsDamaged/IsDestroyed/IsHittableFromLocation:1325-1380` | `_deliver_threshold_event:927` (SUBSYS_EVENT) → `_fire_threshold_event:1251` (posts ET_SUBSYSTEM_*) + `internal_blast.queue`; `_auto_enqueue_for_repair:867` (REPAIR_ADD) | `__init__:437` (133), `SetProperty:589` (134), `_strip_emit_position:1119` (88) |
| PoweredSubsystem | `SetPowerPercentageWanted:1504` (posts ET_SUBSYSTEM_POWER_CHANGED), `Turn:1526`, TurnOn/Off, getters | `_fire:1544` | `__init__:1463` |
| SensorSubsystem | `probes:1626`, `GetIdentificationTime:1647`, `IsObjectKnown:1653`, `AddKnownObject:1669`, `RemoveKnownObject:1680`, `ScanAllObjects:1690` (27), `IdentifyObject:1718`, `ForceObjectIdentified:1731`, `GetSensorRange:1753`, `IsObjectNear/Far/Visible:1795-1824` | — | `__init__:1591` |
| ImpulseEngineSubsystem | Get/Set max speed/accel family `:1862-1911` | — | `__init__:1839` |
| WarpEngineSubsystem | `GetWarpExitLocation:2027`, `SetWarpSequence:2051`, `SetWarpState:2075`, `TransitionToState:2082` (20), `IsWarping:2176` | `_begin_dewarp_drive:2115`, `_hold_ship:2128`, `_stop_ship_weapons:2138`, `_end_dewarp_drive:2153`; `step_dewarp_drive:2158`/`tick_transition:2169` are the Python twins of `warp_in_step.cc:35,44` (stock-gated, `native_combat._warp_in_kind:6828`) | `__init__:2003` |
| ShieldSubsystem | `HasShields:2293`, Set/GetMax/Current/CurShields `:2313-2347`, TurnOn/Off `:2372-2382`, `GetNumShields:2384`, `GetSingleShieldPercentage:2399` (33), `GetShieldPercentage:2433`, charge/sec `:2451-2456`, **`ApplyDamage:2475` (49) reached only from `combat._apply_hit` `combat.py:819`** [code, group2 §a] | — | `__init__:2242` |
| PowerSubsystem | battery/conduit getters `:2583-2688`, `AddPower:2690`, `DeductPower:2693`, `StealPower:2700`, `StealPowerFromReserve:2711` | `_trigger_breach:2728` (44; BREACH delivery) | `__init__:2563`, `SetProperty:2590` |
| RepairSubsystem | `GetMaxRepairPoints:2886`, `GetNumRepairTeams:2894`, `AddToRepairList:2903` (=`AddSubsystem`), `IsBeingRepaired:2935`, `HandleIncreasePriority:2972` | `_fire_repair_event:2953`, `_discard:2984` | `__init__:2859`; module `HandleRepairPriorityEvent:3421` (instance handler) |
| CloakingSubsystem | `StartCloaking:3095`, `StopCloaking:3121`, `InstantCloak:3140`, `InstantDecloak:3147`, `IsCloaking/IsDecloaking/IsTryingToCloak:3157-3169`, `GetTransitionFraction:3179` | `_cloak_begin_effects:3106`, `_decloak_begin_effects:3132`, `_force_decloak:3196`, `_fire:3213`, `_cloak_dev_log:3223`, `_stop_weapons:3248`, `_play_cloak_sfx:3274` (audio) | `__init__:3078` |
| _EnergyWeaponFireMixin | `CanFire:795`/`Fire:827` (→ `native_combat.k1_*`), `StopFiring:839`, `IsBeamOn:865`, `accumulate_dwell:870`, `take_dwell:882`, `SetPowerSetting:895`, **`UpdateCharge:904` (46, no engine caller)** | `_play_fire_sfx:951` (FIRE_SOUND), `_stop_loop_sound:856` (LOOP_STOP) | — |
| Weapon / WeaponSystem | `FireDumb:1150` (→`k1_dumb_fire`), `SetSingleFire:1283`, `ShouldBeAimed:1292`, `IsSkewFire:1324`, `IsMemberOfGroup:1199/1333`, `SetFiringChainMode:1356`, `IsInTargetList:1385`, `IsDamaged/IsDisabled/IsDestroyed:1416-1451` (aggregates), `StopFiring:1452`, `StopFiringAtTarget:1467`, `IsFiring:1472` | — | `__init__:1125/1249` |
| TorpedoAmmoType | `SetMaxTorpedoes:1589`, `SetTorpedoScript:1599`, `AddAvailable:1612`, **`GetLaunchSpeed:1620`, `GetPowerCost:1624` (read the projectile module)** | — | `__init__:1553` |
| TorpedoSystem | `RemoveAmmoType:1719`, `LoadAmmoType:1732` (31), `GetNumReady:1764`, `IsAmmoTypeSelectable:1796`, `SetAmmoType:1836` (29), `_unload_all_tubes:1866`, `GetCurrentAmmoType:1898`, `SetCurrentAmmoSlot:1922`, `CycleAmmoType:1931` (24), `SetSkewFire:2003`, `SetFiringChainMode:2011` (27) | `_post_cant_fire:1664` (49), `_announce_player_type_change:1956` (46) | `__init__:1644` |
| PhaserSystem / TractorBeamSystem | `SetPowerLevel:2161`; `SetMode:2286`, `IsTryingToFire:2294`, `IsEngaged:2297`, `IsFiring:2305`, `StopFiring:2341` | `_sync_firing_event:2311` (29) | `__init__` |
| PhaserBank | `GetChargePercentage:2396`, `SetChargeLevel:2409`, `CanHit:2415` (45; uses `_emitter_in_arc`) | — | `__init__:2366` |
| PulseWeapon | `GetLaunchSpeed:2514` (23, module read), `GetChargeWatcher:2538`, `SetChargeLevel:2548`, `GetDamageScale:2565`, `CanFire:2579`/`Fire:2584` (→K1), **`UpdateCharge:2592` (13, oracle only)**, `StopFiring:2606` | WATCH via `_charge_watcher` | `SetProperty:2501` |
| TractorBeam | `SetChargeLevel:2640`, **`UpdateCharge:2646` (38, oracle only)** | — | `__init__:2622` |
| TorpedoTube | slot helpers `:2756-2838`, `SetNumReady/IncNumReady/DecNumReady:2856-2863`, `CanFire:2920`/`Fire:2948` (→K1), `ReloadTorpedo:3045` (40), `UnloadTorpedo:3158`, `SetSkewFire:3199` | `_broadcast_weapon_fired:2972`, `_broadcast_weapon_fire_failed:2980` (35), `_broadcast_ammo_consumed_if_player:3016`, `_broadcast_reload:3086`, `_broadcast_torpedo_fired:3116` (41), `_broadcast_unload:3180` | `__init__:2731` |
| Torpedo | `CreateTorpedoModel:183`, `CreateDisruptorModel:204`, `SetDamage:225`, `SetTargetOffset:232`, `SetGuidanceLifetime:248`, `SetLifetime`, `SetMaxAngularAccel`, `GetVelocityTG:314`, `GetNode:324`; properties `_source_ship/_radius/_containing_set:270-312` | — | `__init__:125` (57) |
| DebrisChunk | `IsImmobile`, `GetHull` (None), properties over the record | — | `__init__:77` |
| RockClass | `SetAngularVelocity:45` (stores `_angular_space`), `SetAI:49` (ignored + log), `ClearAI:55`, `_become_rock:20` (zero shields) | — | `maybe_become_rock:84` |

Module functions in the families (non-App, ours) with outside callers: §4.

### 1.4 Damage / death / debris bodies (Track 4, our design unless noted) [code]

| Body | Lines | Cadence | Calls out to |
|---|---|---|---|
| `combat.apply_hit` | `combat.py:625-650` | per hit | `native_combat.apply_hit:12239`, else **`_apply_hit:653-938`** (286 lines) |
| `combat.post_weapon_hit` | `:941` | WEAPON_HIT delivery | `App.g_kEventManager.AddEvent` |
| `combat._resolve_hit_point` | `:86-141` | per splash target / collision trace / frames.py | `host_io.ray_trace_mesh` |
| `death_cascade.roll_duration/roll_blast_scale/plan/begin` | `death_cascade.py:160-211` | per death begin | S1 `_rand:154` |
| `death_cascade._fire_blast` | `:214-261` | per blast (native walk callout, `death_install` `ship_death.py:305-314`) | S1, S2 point, `ship.AddDamage`, `_debris_explosion` (SDK `Effects.CreateDebrisExplosion`), `_light` (explosion_lights), `_death_sound` (SDK `Effects.GetDeathExplosionSound`) |
| `death_cascade._fire_final` | `:264-299` | once per death | SDK `Effects.CreateDebrisSparks/CreateDebrisExplosion`, P |
| `ship_death.begin` | `ship_death.py:86-127` | per death | `roll_duration`, `_h.death_begin`, **`ship.RunDeathScript()` (SDK, presentation scope)**, `_broadcast_exploding`, `effect_queue.emit(SPLASH)` |
| `ship_death._remove/retire/_broadcast_*` | `:188-291` | death walk callouts | events, set removal |
| `splash_damage.apply/_impact_point` | `splash_damage.py:34-109` | SPLASH delivery | `combat.apply_hit` per target, `combat._resolve_hit_point`, `frames` |
| `death_check.note_write/_check` | `death_check.py:43-95` | per zero write / ZERO_CROSS delivery | `objects._begin_death/_route_zero_crossing` |
| `subsystem_cascade.schedule/_fire` | `subsystem_cascade.py:52-83` | per death / native countdown callout | `ship.DestroySystem` |
| `hull_breakup.after_wear/drain/_split/_spawn_components/_destroy_subsystems_inside/_silence_emitters_inside/part_at_rest_point/on_severed_part` | `hull_breakup.py:56-383` | per wear event (callout from `hit_present.cc` via `hit_feedback.py:252`, and `damage_queues.cc:428`), drain per frame, `severed_mask`/`on_severed_part` per frame from host_loop (`:870,899,1520,1659`) | `host_io.hull_split_parts`, `sub.SetCondition(0.0)`, `particles.active()` + `stop_emitting`, `debris_chunk.spawn`, `host_io.breach_burst`, `renderer.destroy_instance` |
| `debris_chunk.spawn` | `debris_chunk.py:172-221` | per severed piece | S2 ×3, `_h.chunk_spawn`, `collision_state.set_disabled_ids` |
| `part_severance.*` | `part_severance.py:62-582` | per hit on articulated ship (`record_hit:272`), `sever:431` | `sub.SetCondition` (`_destroy_subsystems_on_part:540`), particles (`_silence_emitters_on:350`) |
| `internal_blast.queue` | `internal_blast.py:61-77` | per SUBSYS_DESTROYED | `_h.dq_ib_queue` (rest native) |
| `visible_damage.queue_*` / `hole_scale` | `visible_damage.py:84-161` | per AddDamage/collision | `_h.dq_vd_*` |
| `warp_core_breach.*` | `warp_core_breach.py:72-85` | 3 readbacks | `_h.dq_breach_*` |
| `rocks.death.begin/_break_up/debris_specs/advance` | `rocks/death.py:71-353` | per rock death | `rock.RunDeathScript` (SDK), `ship_death._broadcast_exploding`, `RockClass_Create`, `breakup.plan` (private crc32 RNG), `minors.register_free_cloud`, `_h.rock_death_*` |
| `rocks.breakup.plan` | `rocks/breakup.py:127-150` | per rock death | `random.Random(zlib.crc32(name))` `:79-80` |

---

## 2. Existing native pieces to build on [code]

| Piece | Where | What it already does |
|---|---|---|
| `SubsystemRow` (omnibus) | `native/src/combat/include/dauntless/combat/mirror.h:832-958` | every subsystem's state (conditions, power, shields, cloak, repair, weapons K0-K2 inputs, tube slots, beam visuals, warp state, tractor, watchers' committed values, `power_kind`, `is_repair_bay`, `weapon_kind`, `dmg_class`) |
| `PropertyRow`, `AmmoRow` | `mirror.h:960, 981` | MaxCondition, firing chains, groups, power/repair values; ammo stock + launch state |
| subsystem stage | `combat/src/subsystem_step.cc:177-798` (`shield_piece:177`, `power_piece:597`, `cloak_piece:634`, `repair_piece:708`, `articulation_piece:785`, `run:799`) | per-tick shield charge + watchers, power plant + consumers, cloak timing + forced decloak, repair queue; queues effect entries; skips counted |
| K0 | `combat/src/k0_charging.cc` (`energy_into:249`, `pulse_into:324`, `watch_into:342`, `step_energy:432`, `step_pulse:438`, `pulse_watch:444`, `step_tube:450`, session `:571-874`) | UpdateCharge and UpdateReload for every weapon |
| K1 | `combat/src/k1_fire_control.cc` (2,188 lines), `fire_gates.cc`, `weapon_geometry.cc` (`_resolve_aim_world`, `_resolve_bank_aim_world`, `_emitter_in_arc`, `_subsystem_world_position`, `target_offset_world`, `body_point_world` twins) | CanFire/Fire/FireDumb/StartFiring, SPAWN entries |
| K2 | `k2_beams.cc` (1,267), `beam_block.cc`, `beam_feed.cc`, `beam_geometry.cc`, `beam_trace.cc`, `host/k2_present.cc` | beams, blocking, damage pulses |
| K3 / torpedo table | `k3_projectiles.cc` (959), `torpedo_table.cc` (275), `torpedo_feed.cc`, `projectile_geometry.cc`; bindings `combat_torp_*` (18), `combat_k3_*` (9), `torpedo_scan_*` (9) | torpedo motion, guidance, hits; incoming scan |
| K4 | `k4_eligibility.cc` | damage eligibility |
| tractors | `tractor_force.cc` (267) | the tractor law |
| defensive cloak | `defensive_cloak.cc` (217), bindings `combat_defensive_cloak_*` | controller step |
| damage | `combat/src/damage.cc` (615; `combat._apply_hit` port at `:468`), `damage.h` (`set_condition`, `damage_system`, `set_max_condition`, `dmg_target_representable`); bindings `combat_apply_hit`, `combat_dmg_set_condition`, `combat_dmg_damage_system`, `combat_dmg_set_max_condition`, `combat_set_condition`, `combat_damage_system` | the whole hit chain, condition chain, threshold state machine, watcher commits |
| death walk | `host/death_walk.cc` (347; `_h.death_begin/advance/forget/mark_dead/clear_locks/entries/install`) | throes/hulk schedule, blast timing, lock scan; Python callouts by (holder, name) |
| damage queues | `host/damage_queues.cc` (1,065; `dq_breach_*`, `dq_vd_*`, `dq_ib_*`) | visible damage, internal blast, breach; callouts `hull_breakup.after_wear` (`:428`), `hit_vfx.spawn` |
| HIT_PRESENT | `host/hit_present.cc` (1,109) | hit feedback; callouts `hull_breakup.after_wear`, `part_severance.record_hit`, sound pickers |
| cascade countdown | `host/countdown_walks.cc` (`subsys_cascade_*`) | the 3 s subsystem cascade; callout `subsystem_cascade._fire` |
| debris chunks | `host/debris_chunks.cc` (728; `chunk_spawn`, `chunk_set`, `chunk_row`, `chunks_tick`, `chunks_live`, `chunks_clear`), `combat/collision_store.h` (`ChunkRow`) | chunk records, integration, cap eviction, mask release |
| rock ghosts / rock death table | `host/rock_ghosts.cc` (`ghosts_*`), `_h.rock_death_*` | ghost pairs; rock death schedule |
| collisions | `combat/src/collision_step.cc` (458), `collision_geometry.cc` (471), `collision_store.cc`, `collision_frames.cc`; `host/collision_stops.cc` (662; `run:571`, `impact:542`, `grind:559`, `damage_entry:466`, `native_hit:352`, `trace_own_hull:171`) | the whole walk, impacts, grinds, damage entries |
| effect drain | `host/effect_drain.cc`; `effect_queue._DELIVER` (`effect_queue.py:786-791`, 33 kinds) | the drain; deliveries are Python by kind (26 of 33 are this track: §3) |
| subsystem type / match | `_h.subsystem_is_type_of`, `subsystem_class_for_ct_register`, `subsystem_match_register` (`subsystem_types.py:176-183`) | IsTypeOf, StartGetSubsystemMatch in C |
| C method descriptors | `engine/appc/c_getters.py` (1,052) + `host/method_getters.cc` (1,059), `owned_descr.cc` (753) | `ShipSubsystem.GetNumChildSubsystems/GetChildSubsystem/GetCombinedConditionPercentage/GetNextSubsystemMatch/GetMaxCondition/GetConditionPercentage/IsDisabled` (`c_getters.py:362-450`), cloak `IsCloaked` (`:236,286`), `Torpedo.GetDamage` (`:107`, torp group `:186`), DebrisChunk getters (`:837`) |
| presentation RNG | `native/src/host/presentation_rng.{h,cc}` (xoshiro256** + splitmix64; `presrng_*` bindings, draw log + scripted mode for tests) | the template for the C gameplay generator (§6) |
| GIL / thread guards | `host/gil_guard.h:45` `NoPythonScope`; `ComputeSite::{K0,K1,K2,K3,K3Hits,K4,Subsystems,Tractors,Cloak,Collisions,WarpStates,...}` | the released computes |

---

## 3. SDK-forced residue (calls into SDK Python, and the Python objects held for them) [code]

| Site | What is called | Python object held | Notes |
|---|---|---|---|
| `weapon_subsystems._resolve_projectile_module:381` (+ cache `_projectile_modules` `:378`, reset `:431`) | `__import__` of the ammo's script (loader, L) | module object per script; native launch cache `native_combat` `:7507` ("per-type launch cache") | photon fallback for an unliftable `.pyc` |
| `_new_projectile:559-571` | `mod.Create(torp)` (SDK projectile script: calls `SetDamage`, `CreateTorpedoModel`/`CreateDisruptorModel`, `SetGuidanceLifetime`, ... on the Torpedo) | the Torpedo shadow passed to SDK | mid-launch callout: a native launch must call out in the middle (§7) |
| `_play_launch_sound:606` | `mod.GetLaunchSound()` | — | then TGSoundManager (Python audio) |
| `TorpedoAmmoType.GetLaunchSpeed:1620`, `GetPowerCost:1624`; `PulseWeapon.GetLaunchSpeed:2514`; `pulse_module_params:495`, `_resolve_pulse_module:523`, `tube_launch_params:466` | module reads | module | `native_combat` pushes launch params (`push_ammo_launch`, `push_pulse_params`) |
| every `_fire*` / `_broadcast_*` / `_post_*` body (subsystems `:1251,1544,2953,3213`; weapons `:695,1664,2972-3193`; combat `post_weapon_hit:941`; ship_death `:252,279`; effect_queue `_tractor_event:633`) | `App.g_kEventManager.AddEvent(evt)` → synchronous SDK handlers (`event_bus.cc`) | event objects | only the post is SDK-forced; the body (choose event, fill it) is ours |
| watchers: `_combined_watcher/_condition_watcher` (CondWatcherField), `_shield_watchers` (ShieldWatchersField), `_main/_backup_battery_watcher` (PowerWatcherField), `_charge_watcher` (ChargeWatcherField) | `FloatRangeWatcher._fire_crossed` → SDK range handlers (Brex.py:108; Conditions `ConditionSystemBelow/ConditionPowerBelow/ConditionSingleShieldBelow/ConditionPulseReady`, `EngineerCharacterHandlers`, `ScienceCharacterHandlers` [meas: SDK grep]) | `FloatRangeWatcher` objects handed to SDK | Python-object slots on the native subsystem |
| `ShipClass.RunDeathScript` (`ships.py:2158`) from `ship_death.begin:110-117`, `rocks/death.py:79-82` | the mission's death script (E1M2/E3M2/E7M1) inside `presentation_rng.scope()` | ship | |
| `death_cascade._debris_explosion:302`, `_fire_final:264`, `_death_sound:335` | SDK `Effects.CreateDebrisExplosion/CreateDebrisSparks/GetDeathExplosionSound` | actions | presentation; `Effects` stays SDK Python |
| `hit_feedback` pickers (`hit_feedback.py:208-229`) | `LoadTacticalSounds.GetRandomSound`, `LoadDamageHitSounds.GetRandomSound` | — | native HIT_PRESENT callouts; P scope |
| instance handlers | `RepairSubsystem` + `HandleRepairPriorityEvent:3421` (engine-registered); SDK registers ET_SUBSYSTEM_COMPLETELY_* handlers on SHIPS, not subsystems (Maelstrom.py:223, E7M3.py:1166-3867) [meas: SDK grep] | `TGEventHandlerObject` base of ShipSubsystem | Track 1 owns the handler table |
| `WarpEngineSubsystem._warp_sequence` (`:2009`) | SDK `WarpSequence` object | Python-object slot | set by `SetWarpSequence:2051` |
| audio (not SDK, but Python): `_play_fire_sfx:951`, `_stop_loop_sound:856`, `_play_cloak_sfx:3274`, `_play_launch_sound:606` | `engine.audio.tg_sound.TGSoundManager` | `_loop_handle` | another group's system (audio stays Python this phase per non-goals? not listed: [inf] callouts) |

Not SDK-forced (ours, to move): every `_DELIVER` body except its post; `_apply_hit`; the cloak SFX choice;
`SetProperty`'s copy; `hull_breakup`; `splash_damage`; the death rolls; `debris_chunk.spawn`; RockClass's overrides.

Deliveries in this track (25 of `_DELIVER`'s 33, `effect_queue.py:603-783`): `_fire_sound` (bank
`_play_fire_sfx`), `_loop_stop`, `_weapon_fired` (`_post_weapon_fired`), `_weapon_fire_failed`, `_torpedo_fired`,
`_ammo_consumed`, `_torpedo_reload`, `_watch`, `_spawn` (`spawn_launch`), `_tractor_started/_stopped`,
`_shield_cross`, `_battery_cross`, `_breach` (`_trigger_breach`), `_decloak` (`_force_decloak` tail),
`_cloak_done`, `_repair_cannot`, `_repair_done`, `_cloak_begin`, `_decloak_begin`, `_def_log`, `_cond_watch`,
`_subsys_event`, `_repair_add`, `_zero_cross` (`death_check._check`), `_splash` (`ship_death.deliver_splash`),
`_weapon_hit` (`combat.post_weapon_hit`). Each reaches a PRIVATE method of the family object by name.

---

## 4. Outside readers/writers of the families' private state and non-App helpers [meas: grep; code]

Method: (a) AST list of every `_name` the family classes define/assign, grepped across `engine/`, `tools/`,
`App.py` outside the family files (raw: `r2/outside.txt`, noisy: same names on Property/widget classes); (b) a
receiver-pattern grep (`sub._`, `tube._`, `torp._`, `chunk._` ...; raw `r2/recv.txt`); (c) per-helper grep.
Confirmed hits only (false positives such as `properties.py`'s own `_position`, widgets' `_children`, UI `_loc`
removed by reading each):

| Outside module:line | Reads/writes | Family |
|---|---|---|
| `engine/appc/ships.py:1696,1768-1791` | writes 12 weapon/cloak privates + `tube._resize_slots()` | weapons, cloak (Track 2 SetupProperties) |
| `engine/appc/objects.py:943` (`write_condition`) | calls `subsystem._set_condition(value, killer=, ship=)` | subsystems (Track 1 DamageableObject) |
| `engine/appc/objects.py:1834` | `getattr(o, "_parent_ship")` | subsystems |
| `engine/appc/effect_queue.py:603-783` | 25 private-method calls (§3) + `subsystem._condition_watcher/_combined_watcher`, `generator._shield_watchers[i]`, `plant._main/_backup_battery_watcher`, `watcher._charge_watcher` | all |
| `engine/appc/native_combat.py` (Track 7) | `_charge_watcher` ×7, `_shield_watchers` ×8, `_ramp_fraction` ×6, `_climb_to_ship` ×3, `_dewarp_drive` ×2, torpedo fields ×~30, `_resize_slots`, `_begin_dewarp_drive`, `_set_condition` (replays `:12134-12160`) | all |
| `engine/appc/native_render_feed.py:287,305,318` | `getattr(sub,"_parent_subsystem")`, `sub._children` | subsystems |
| `engine/appc/subsystem_glow.py:209,221` | `_radiation_out`, `_parent_subsystem` | subsystems |
| `engine/appc/sensor_contacts.py:506` | writes `sensors._known_objects = ()` | sensor |
| `engine/appc/sensor_identification.py:78` | `sensors._owner_ship()` | sensor |
| `engine/ui/engineering_power_panel.py:176` | `tractor._wants_power()` | tractor system |
| `engine/ui/eng_repair_pane.py:60` | `bay._queue` | repair |
| `engine/ui/ai_inspector_model.py:361` | `tube._reload_timers` | tube |
| `engine/appc/part_detach_render.py:109` | `chunk._frame_hidden = True`; `:103` `debris_chunk.spawn` | debris |
| `engine/systems/shuttle_service.py:519-520` | `sub.is_dewarp_driving()`, `sub._end_dewarp_drive()` | warp engine |
| `engine/appc/warp_state.py:105` | `sub.is_dewarp_driving()` | warp engine |
| `engine/appc/camera_modes.py:796-900` | `projectiles._active` iteration, `t._source_ship`, `t._id` | torpedo registry |
| `engine/appc/planet.py:483,512` | `projectiles.sized_torpedo_in(pSet)` | torpedo registry |
| `engine/host_loop.py:1201` `projectiles.update_all`, `:7543` `projectiles.reset`, `:7559-7560` `hull_breakup.reset`, `:11356-11358` `hull_breakup.drain`, `:864-1659` `hull_breakup.severed_mask/on_severed_part/forget_instance`, `:11363` `collisions.tick_collisions` | drivers / readbacks | |
| `engine/rocks/death.py:236-237,270,286` | `rock.__dict__["_rock_family"/"_rock_generation"]`, `piece._rock_generation`, `piece._publish_velocity` | RockClass |
| `engine/rocks/promotion.py:156,164` | `rock._field_key = key`, `rock._publish_velocity(...)` | RockClass |
| `engine/rocks/scenery_contact.py:78-137` | `collisions._resolve_body/_Body/_bubble_contact/_BUBBLE_MISS/_ke_damage/_trace_own_hull/scuff_radius_gu`, `combat.apply_hit` | collisions Python helpers |
| `engine/appc/weapon_tactical_commands.py:95` | `weapon_config._torpedo_system(ship)` | weapon_config (helper) |
| `engine/core/app_surface.py:96` | `"engine.rocks.rock:RockClass": ()` registry entry | RockClass |

Non-App helpers of the families called from outside [meas: per-name grep]:

| Helper | Defined | Outside callers |
|---|---|---|
| `subsystems._is_offline` | `subsystems.py:159` | ship_display_panel, subsystem_glow, native_combat, ship_motion, radiation, sensor_detection (C twins: `subsystem_step.h`, `sensor_detect.h`, `impulse.h`) |
| `subsystem_world_position` / `_subsystem_world_position` | `:31`, `:61` | host_loop, glow_region_overlay, ship_property_viewer(+_panel), phaser_overlay, target_reticle, combat, articulation; C twin `weapon_geometry.cc` |
| `target_offset_world` | `:93` | manual_aim, part_severance, articulation, projectiles; C twin `weapon_geometry.h` |
| `impulse_online_fraction/impulse_output_fraction/active_impulse_emitters/impulse_fractions` | `:196,234,291,3523` | host_loop, ships, ship_motion; C twin `impulse.cc` |
| `iter_subsystems` | `:3439` | objects, shuttle_service, quickbattle/sim_restore, golden_fight |
| `repair_ship_fully` | `:3461` | developer_options_panel, death_check |
| `weapon_subsystems._emitter_in_arc`, `_resolve_bank_aim_world` | `:169`, `:107` | weapons_display_panel, phaser_overlay, golden_fight `:468`; C twins `weapon_geometry.cc` |
| `combat._iter_subsystems` | `combat.py:268` | host_loop, glow_region_overlay, ship_property_viewer(+_panel), phaser_overlay, part_severance, native_combat, subsystem_glow, hull_breakup, subsystem_cascade |
| `combat._resolve_hit_point` | `:86` | collisions, splash_damage, `engine/systems/frames.py`, oracles |
| `combat._hull_box_for` | `:315` | host_loop, cameras/zoom_fit, collisions, native_combat |
| `combat.shields_block` | `:350` | ship_display_panel, target_list_view, hit_feedback, collisions, native_combat, rocks/{scenery_contact,minor_contact,rock} |
| `combat.cloak_shields_suspended` | `:595` | science_scan_labels |
| `combat._shield_face_from_hit_point` | `:500` | host_loop |
| `combat._body_frame_delta` | `:144` | manual_aim |
| `combat._splash_weight` | `:189` | splash_damage |
| `collisions.world_radius` | `collisions.py:118` | host_loop, c_getters, combat, native_combat, camera_modes, splash_damage, oracles |
| `collisions._collisions_enabled` | `:209` | host_loop, warp_state, warp, native_collisions |
| `collisions._resolve_body` | `:239` | host_loop (comment), debris_chunk (doc), c_getters (doc), scenery_contact (CODE) |
| `rocks.rock.is_rock` / `isinstance(.., RockClass)` | `rock.py:66` | host_loop `:6135,6755,8209`, collisions `:156,378,386,1109`, hull_breakup `:67`, set_index `:210-214`, part_detach_render `:178`, ship_iter `:90-100`, camera_modes `:285`, objects `:924`, splash_damage `:40,56`, sensor_occlusion `:118-127`, minors `:499`, far_tier `:83,354`, native_combat `:6660-6669` |

---

## 5. Tests [meas: greps; per-file counts in `r2/tests_family.txt`]

Scale: 723 test files import these modules; 387 of them read `__dict__` or a family private attribute (2,019
private-attribute references in total); 301 in `tests/unit`, 48 `tests/integration`, 28 `tests/helpers`, 5
`tests/host`. 37 test files define 64 Python SUBCLASSES of family classes; 22 files `setattr` a family class
directly.

Highest-impact files (private-attr + `__dict__` count): `test_native_fire_gates.py` (94),
`test_stage7b_torpedo_nebula_fields.py` (34 dict/57 priv), `test_native_owned_fields.py` (54/7),
`test_native_combat_k3_mirror.py` (38/18), `test_torpedo_owned_fields.py`, `test_stage4b_row_getters.py`,
`test_stage3d_owned_conditions.py`, `test_stage7b_power_weapon_fields.py`, `test_effect_queue.py` (22 setattr),
`test_native_k1_dispatch.py`, `test_native_projectile_geometry.py`, `test_weapon_power_factor.py`,
`test_stage7b_subsystem_fields.py`, `test_stage4b_condition_getters.py`, `test_owned_kinds_7b.py`,
`test_native_beam_geometry.py`, `test_stage7b_torpedo_c_reads.py`, `test_torpedo_advance.py`,
`test_native_k0_dispatch.py`, `test_native_k2_dispatch.py` (44 setattr), `test_stage4d_warp_state_step.py`,
`tests/host/test_weapons_display_panel.py` (26).

What breaks, by kind:

| Kind | Files | Breaks when |
|---|---|---|
| Patch a family class/method (`setattr(Class, ...)`) | `test_effect_queue.py` (10), `test_native_start_firing.py` (7), `test_native_k1_dispatch.py` (6), `test_subsystem_stage_events.py` (5), `test_native_k2_dispatch.py` (5), `test_native_damage_dispatch.py` (4), `test_start_firing_kinds_native.py` (3), `test_proximity_skips_torpedoes.py` (3), `test_native_k0_patches_not_honoured.py` (3), `test_stage4b_condition_getters.py` (2), `tests/host/test_native_k2_differential.py` (2), `tests/helpers/effect_split.py` (2), + 10 single-use files | still works on ordinary shadow classes (descriptor is an assignable attribute) but a patched PRIVATE delivery method (`_fire_threshold_event`, `_broadcast_*`) disappears when the delivery moves to C |
| Subclass a family class (64 subclasses / 37 files) | top: `test_owned_kinds_7b.py` (6), `test_native_k2_dispatch.py` (5), `test_stage4d_defensive_cloak.py`, `test_stage4b_row_getters.py`, `test_native_start_firing.py`, `test_native_owned_fields.py`, `test_native_k0_patches_not_honoured.py` (3 each) | the native part must be created by the base `__init__` (spec §5.1) — works if so; tests that subclass to prove "an override is not honoured" keep meaning |
| Drive `UpdateCharge` directly | 22 files: `test_energy_weapon_power_gate.py` (12), `test_energy_weapon_update_charge.py` (8), `test_weapon_power_factor.py` (7), `test_native_k0_patches_not_honoured.py` (6), `test_pulse_weapon_fire.py` (6), `test_native_k0_refusals.py`, `test_phaser_charge_stops_fire.py`, `test_no_phantom_charge_probe.py` (5 each), `test_native_k0_dispatch.py` (4), `test_phaser_canfire_fidelity.py`, `test_switch_deleted.py`, `test_energy_weapon_discharge_source.py` (3), + `tests/helpers/oracle_k0.py:50`, `golden_fight.py:389` | behaviour pinned via the Python body; becomes the C method: pass/fail must be re-checked, oracle_k0 must freeze the body |
| Call `combat._apply_hit` / patch it | `test_apply_hit_splash_radius_override.py:11`, `test_weapon_hit_event_weapon_type.py:99`, `test_apply_hit_intensity.py:20`, `test_stage3d_damage_fallbacks.py:88`, `test_stage3e_rowless_refusals.py:111,304`, `test_sensor_step_answers.py:99`, `test_cross_set_interaction_gate.py:101`, `test_collisions_quiet.py:85` | deleted body: rewrite through `apply_hit` or delete |
| Condition-setter fallbacks / `_set_condition_py` / reasons | `test_stage3d_damage_fallbacks.py`, `test_stage3e_rowless_refusals.py`, `test_stage3e_offmain.py`, `test_native_damage_dispatch.py`, `test_native_damage_patches_not_honoured.py`, `test_native_damage_fast_path.py` | deleted |
| Python collision loop (`resolve_collisions`, `_respond_pair`, `_candidate_pairs`, contact helpers) | `test_collisions.py`, `test_collision_broadphase.py`, `test_rock_shield_collision.py`, `test_collision_radius_scale.py`, `test_collision_event.py`, `test_planet_collision_event.py`, `test_cross_set_interaction_gate.py`, `test_collision_hull_wear.py`, `test_collision_scuff.py`, `test_collision_sustained_contact.py`, `test_debris_chunk.py`, `test_scenery_contact.py`, `test_stage3e_rowless_refusals.py`, `tests/integration/{test_frame_tripwire,test_damage_queue_order,test_native_damage_differential,test_native_damage_missions,test_e1m1_dock_immobility,test_e1m2_rocks}.py`, `tests/helpers/collision_diff.py` | the Python pair loop goes; these become native-path tests or are deleted |
| RNG injection (`rand=`, `rng=`) / stream pins | `test_death_cascade.py` (injects `rand=`; pins `g_kSystemWrapper._rng`), `test_ship_death.py`, `test_death_cascade_fireball.py`, `test_ship_death_hulks.py`, `test_rock_breakup.py`, `test_rock_death.py`, `test_rock_debris_minors.py`, `test_object_random_point_on_model.py`, `test_presentation_rng.py`, `test_particles_death_probe.py`, `tests/integration/test_presentation_rng_falsifier.py`, `tests/helpers/death_schedule_diff.py:95-99` (`digests()` = sha of `App.g_kSystemWrapper._rng.getstate()` + `random.getstate()`), `debris_ghost_scenes.py:356-419` (`spawn(..., rng=random.Random(11/23))`); 46 files seed/pin S1 or S2 | `_SystemWrapper._rng` (a Python `random.Random`, `App.py:1026`) and `random.getstate()` stop being the streams |
| Oracles reading family privates | `oracle_k0.py` (tube `_reload_timers/_reload_delay/_reload_advanced_at/_num_ready/_max_ready/_set_slot/_ensure_slots`; 17 users), `oracle_k2.py` (`bank._target`, `bank._strip_emit_position`; 12 users), `oracle_k3.py` (`t._source_ship/_age/_velocity/_ttl/_target_ship/_guidance_lifetime/_position`; 17 users), `oracle_k4.py` (7), `start_firing_oracle.py` (5), `cloak_warp_oracle.py`, `nebula_radiation_oracle.py` (`subsystems._is_offline`) | the names go with the descriptors |
| Golden A/B scene readers | `tests/helpers/golden_fight.py:153-250`: `AttrView(t).get("_mode"/"_engage_state"/"_was_firing"/"_next_emitter_index")`, `getattr(w,"_reload_timers"/"_last_fire_time")`, `getattr(sub,"_condition")`, `getattr(repair,"_queue")`, `_main_battery_power/_backup_battery_power/_available_power/_cloak_state/_transition_elapsed/_charge_accum`, `subs.iter_subsystems`, `ws._emitter_in_arc` `:468` | §7 risk 2: each side of `tools/golden_ab.py` runs ITS OWN tree's `golden_fight.py` (`tools/golden_ab_side.py:91-117`), so HEAD's readers must produce the same values from a different route |
| `subsystem_stage` helper | `tests/helpers/subsystem_stage.py` (33 users) | stays (drives the native stage) |

---

## 6. Recording plan input

Existing contracts that pin this track [code: fixtures + consumers]:

| Fixture | Pins | Consumers | Re-recordable? |
|---|---|---|---|
| `death_schedule_vectors.json.gz` (9+10 R6) | death walk, cascade, lifetime, subsystem cascade, rock deaths; every callback with S1/S2 digests; splash, `_break_up`, `_debris_explosion/_light/_death_sound/_fire_final` STUBBED (`death_schedule_diff.py:22-28`) | `test_death_schedule_vectors.py`, `test_native_death_walk_quiet.py`, `test_native_countdown_walks.py` | **No recorder** ("cannot be re-recorded", `test_death_schedule_vectors.py:9-13`); spec §8 consents to the C-RNG re-record, so the recorder must be rebuilt (record via the native walk + a digest of the C stream) |
| `damage_queue_vectors.json.gz` (9+10) | visible damage, internal blast, breach queues | `test_damage_queue_vectors.py`, `test_visible_damage*.py`, `test_internal_blast.py`, `test_warp_core_breach.py`, `test_native_damage_queues.py` | no recorder; seeds every RNG (`damage_queue_diff.py:350`); no stream digest in its rows [meas: grep `digest|getstate` in damage_queue_diff / hit_present_corpus / effect_drain_diff: none] |
| `hit_present_vectors.json.gz` | HIT_PRESENT incl. `hull_breakup.after_wear` callout | `test_hit_present_vectors.py`, `test_hit_present_native.py` | no recorder; P scripted (`hit_present_corpus.py:26-96`) |
| `effect_drain_vectors.json.gz` | drain order, nested flush | `test_effect_drain_vectors.py` | no recorder |
| `collision_vectors.json.gz` (11+12 R2) | collision stage incl. the **ASK** case (`collision_diff.py:675` `_v_ask`, `_v_far_rock`, duck shields `_VDuckShields:658`) | `test_collision_vectors.py` + 4 | no recorder (Task P) |
| `debris_ghost_vectors.json.gz` (11+12 R3) | chunk spawn with SCRIPTED `rng=random.Random(...)`, ticks, eviction, ghosts | `test_debris_ghost_vectors.py`, `test_rock_ghosts.py` | recorder `python -m tests.helpers.debris_ghost_scenes --record` exists but "never re-recorded" by rule |
| `subsystem_match_vectors.json.gz` (11+12 R9) | StartGetSubsystemMatch sequences per stock ship + GetCombinedConditionPercentage after scripted damage | `test_subsystem_match_vectors.py` | recorder exists |
| `k2_rest_vectors.json.gz`, `k2_planets_vectors.json` | K2 resting contacts / planet rows | `test_k2_rest_vectors.py`, `test_stage4c_k2_planet_rows.py` | |
| `presentation_feed_vectors.json.gz` | particles / VFX feed | `test_presentation_feed_vectors.py` | |
| golden scenes (code, no recordings) | K1 fights, tractor modes, dumb fire, host frames, subsystem stage rows | `tools/golden_ab.py` | A/B per run |

Behaviours with NO recorded contract today (Task 0 candidates; recorders in the R1-R9 pattern of
`tests/helpers/contract_vectors.py`: objects by label, floats by `.hex()`, gz, completeness test, planted-mutation
proof) [inf from the above]:

| # | Contract | Why now | Source of truth to record from |
|---|---|---|---|
| A | **K0 per-weapon charge/reload** per tick (charge, firing, depleted, beam countdown, cooldown, watcher value + WATCH entry, tube slots/num_ready) for phaser/pulse/tractor/tube under powered, starved, damaged, held, depleted, cloaked | `UpdateCharge` Python bodies and the oracle's private-attr reads go; today only a LIVE oracle (`oracle_k0.py`) pins K0 | the native K0 run (equal to the oracle today) |
| B | **Subsystem App surface** (Track 3): scripted SDK-call sequences per stock ship (`sdk_ai_world`): SetPowerPercentageWanted/Turn/TurnOn/Off; shield Set/Get Max/Current/CurShields, GetSingleShieldPercentage, ShieldPercentage; Start/StopCloaking, Instant(De)Cloak, transition fraction; ScanAllObjects/IdentifyObject/ForceObjectIdentified/IsObjectKnown/AddProbe/probes; AddToRepairList/HandleIncreasePriority/IsBeingRepaired; StealPower/DeductPower/AddPower/battery setters; WarpEngine SetPlacement/GetWarpExitLocation/TransitionToState/SetWarpState; SetCondition/SetConditionPercentage/SetMaxCondition/Repair with threshold events — returns, events posted (type, source, dest), effect entries queued | every body moves to C; none is pinned except via golden stage rows | today's Python |
| C | **Setup result** (Tracks 2/3 together): every App getter of every subsystem, child and ammo type after `ShipClass_Create`+`SetupProperties` for every stock hardpoint (and the `.pyc`-only mod ships the suite has, if any) | SetupProperties + SetProperty copy move; `ships.py:1764-1791` writes privates | today's Python |
| D | **Weapon App surface**: TorpedoSystem LoadAmmoType/SetAmmoType/RemoveAmmoType/CycleAmmoType/SetCurrentAmmoSlot/FillAmmoType/GetNumReady/IsAmmoTypeSelectable/SetFiringChainMode/SetSkewFire; TorpedoTube ReloadTorpedo/UnloadTorpedo/Set/Inc/DecNumReady + their broadcasts; PhaserSystem SetPowerLevel; TractorBeamSystem SetMode/IsEngaged/IsTryingToFire + `_sync_firing_event`; PhaserBank CanHit; WeaponSystem target list / StopFiringAtTarget / IsDamaged-Disabled-Destroyed aggregates | bodies move | today's Python |
| E | **Launch trace**: `spawn_launch` for each stock projectile module (tube, pulse, dumb): order of `mod.Create` callout vs set join vs `ET_TORPEDO_ENTERED_SET` vs launch sound vs `ET_TORPEDO_FIRED`/`ET_WEAPON_FIRED`; the torpedo's App getters after Create and after launch (DRF override, velocity, offset, pulse damage scale) | Torpedo becomes native; the launch body moves around a mid-body callout | today's Python |
| F | **Splash** per target (`splash_damage.apply`: targets, weights, impact points/normals, apply_hit args) — stubbed in R6 | moves to C | today's Python |
| G | **hull_breakup** (fake `hull_split_parts`/`structure_part_at`/particles: throttle, pending, awaiting poll, `_severed` guard, subsystems killed, emitters silenced, chunk spawns, burst, orphan destroy) — no vector, live-only today | ruling 26 overturned | today's Python |
| H | **Rock**: rock flag behaviours (shields zeroed, SetAI ignored+log, ClearAI, SetAngularVelocity space), `RockClass_Create`/`DamageableObject_Create` outputs, rock death begin order, `breakup.plan` outputs per name/radius/generation | `__class__` game and RockClass shadow go | today's Python |
| I | **K2/K3/K4 differentials** to vectors (as 11+12 ruling 24 did for render feed / collisions): today `oracle_k2/k3/k4` are LIVE oracles reading private attrs | the private names go | the native kernels (equal today) |
| J | **Golden scene private rows** (§5): add a test-only native dump binding that answers the same values, verified against today's `getattr` reads at Task 0 | golden A/B keeps working across the change | today |

Re-records on the C RNG (spec §5.4 / §8 consent covers "golden fights and death vectors"): death_schedule (no
recorder: rebuild one), golden A/B baseline. **Needs Mark** (spec §8: "any other re-record"): debris_ghost_vectors
(chunk spawns draw on the C stream instead of the scripted `rng=`), collision_vectors' ASK / far_rock cases (duck
shields become impossible). damage_queue / hit_present / effect_drain carry no stream digest (measured), so
they move only if a recorded body's draw order moves.

---

## 7. §5.5 deletions and moves: exactly what each touches [code]

**(a) Condition-setter fallbacks (Track 3, delete).**
- `subsystems.py:845-856` (`_set_condition` body after `native_combat.set_condition`), `:890-894`
  (`SetMaxCondition` body), and `_condition_changed:896-925` (its only callers are those fallbacks, `:846, :894`
  [meas: grep of engine/ and native/src]; its logic lives in `damage.cc` set_condition).
- `native_combat.py`: `set_condition:12336` (the `None`→`_set_condition_py` route), `_set_condition_py:12357-12377`,
  `damage_system:12379` (`None`→`_damage_system_py`), `_damage_system_py:12399-12417`, `set_max_condition:12419`,
  `_dmg_refused/_dmg_no_row/_dmg_python` reasons `class`/`unrepresentable`/`reentrant`/`by_design`
  (`:12049-12121`), the off-main replays `_replay_set_condition/_replay_damage_system/_replay_set_max_condition`
  (`:12137-12160`), and the `"class"` reason in `host_bindings.cc:5217, 5692`.
- `objects.py:943` `write_condition` calls `subsystem._set_condition` — becomes the C method.

**(b) `combat._apply_hit` chunk/torpedo path (Track 4, delete).**
- `combat.py:653-938` (`_apply_hit`) and `apply_hit`'s fallback line `:648`; `ShieldSubsystem.ApplyDamage:2475`
  (only `_apply_hit` calls it, `combat.py:819`).
- `native_combat._rowless_by_design:12080` + `_rowless_classes`, `_dmg_no_row`'s `by_design` branch.
- `collision_stops.cc:478` (`module("engine.appc.combat").attr("_apply_hit")` on refusal) and
  `collision_stops.h:108-143` comments; `python_entry` (`:344-348`) route.
- Chunk struck in a collision: today "runs its Python body ... hull damage is a no-op (GetHull() None)"
  (`native_combat.py:12024-12032`); the native entry must present the impact (HIT_PRESENT + ET_WEAPON_HIT) for
  a chunk target — a contract today only the Python body meets.

**(c) Collisions Python fallback + ASK (Track 4, delete; Mark 2026-11-21).**
- `native_collisions.py`: whole-frame path `:224-236` (`failed` → `C.resolve_collisions`), `_body:255`, `_ask:263`,
  `python_frames`/`asks`/`_ask_reasons` counts `:93-112`.
- `collision_stops.cc:589-594` (ASK → `nc_mod._ask`), `record_dict`'s ASK branch `:615-622`.
- `collision_step.cc`: `ask(...)` `:252-263` and its 6 sites (`:310` row dropped mid-step, `:344`
  invalid_argument, `:400-405` NaN/zero constant/no transform) → counted refusal (log once, skip the pair);
  snapshot failures `:128-160` (`failed` list) → refusal per entry.
- `collisions.py`: `resolve_collisions:1068`, `_candidate_pairs:993`, `_respond_pair:685` (184),
  `_hull_contact:581`, `_shield_contact:648`, `_grind_contact:490`, `_deepest_piece_overlap:301`,
  `_shield_pair:382`, `_shielded_against_rocks:373`, `_closest_on_ellipsoid:395`, `_contact_point_velocity:474`,
  `_apply_overlay_all:975`, `_overlay_vec:199`, broadphase constants `:60-65`. **KEEP or port first**:
  `_emit_object_collision:871`, `_emit_planet_collision:916`, `_emit_cloaked_collision:948` (the C walk's
  callouts, `collision_stops.cc:547-552`), `tick_collisions:1140`, `_collisions_enabled:209`,
  `_collision_disabled_ids:232`, `world_radius:118`, `contact_radius:159`, `_boundary_shrink:151`,
  `scuff_radius_gu:78`, `_trace_own_hull:91` + `_Body` + `_resolve_body:239` + `_bubble_contact:421` +
  `_ke_damage:290` (all used by `rocks/scenery_contact.py`), constants pushed by `native_collisions.constants:153`.

**(d) Move `UpdateCharge` to C (Track 4).** Bodies `weapon_subsystems.py:904-949` (mixin, incl.
`_discharge_rate_per_second:898` and PhaserBank's override `:2373`), `:2592-2604` (pulse: cooldown + mixin +
`_charge_watcher._update`), `:2646-2683` (tractor). C: `k0_charging.cc` `step_energy/step_pulse/pulse_watch`.
The method becomes a C method that runs one weapon's step and applies its writes + WATCH entry (the K0 session
already logs and applies per weapon). Freeze the Python bodies into `oracle_k0.py` first.

**(e) Move `hull_breakup` to C (Track 4; ruling 26 overturned).** All of `hull_breakup.py` (§1.4). Touches:
callouts in `hit_present.cc` and `damage_queues.cc:428` become direct C calls; `host_io.hull_split_parts`
(renderer worker job) stays C; subsystem kill via the native condition chain; `particles.active()` emitter
silencing (`_emit_from` / `_emit_pos` attributes of Python controller objects, `particles.py:75,241-242`) —
particle controllers are native records since 9+10 D, but `active()` hands back Python objects (9+10 §15.6);
`debris_chunk.spawn` (C); per-frame `drain` (host_loop `:11356`); the readers `severed_mask/on_severed_part/
part_at_rest_point/forget_instance` (host_loop `:864-1659`, light/emitter code) — keep as C bindings.
State keyed by `id(ship)` (`_last_wear_check`, `_pending_wear`, `_awaiting`, `_severed` with a weakref) →
native object handles.

**(f) Move death/splash bodies to C on the C RNG (Track 4).** `death_cascade.roll_duration/plan/_fire_blast`
(the gameplay half), `ship_death.begin` (rolls + `death_begin` + callouts), `splash_damage.apply/_impact_point`,
`death_check`, `subsystem_cascade._fire` (if in scope). Callouts that stay Python: `RunDeathScript`, SDK
`Effects.*`, `explosion_lights.register` [inf], audio, the event posts' handler calls, `ai_teardown.release_tree`
(ruling 21 stands).

---

## 8. Python random draws in these bodies (for the RNG move) [code]

| Site | Stream | Draws | Gameplay? |
|---|---|---|---|
| `death_cascade.roll_duration:160-174` | S1 `App.g_kSystemWrapper.GetRandomNumber` via `_rand:154-157` | `rand(100)` once (only when lifetime unset) | yes (throes length) |
| `death_cascade.plan:192-204` | S1 | `rand(4)` per blast (≤ MAX_BLASTS 200), all drawn up front at begin | yes (blast times) |
| `death_cascade._fire_blast:233` | S1 | `rand(10)` per blast | yes (damage roll) |
| `death_cascade._fire_blast:237` → `ObjectClass.GetRandomPointOnModel` (`objects.py:410-462`) | **S2 module `random`** (`objects.py:11`; `rng = presentation_rng if in_scope() else random`) | live: `randrange(len(pts))` ×1; headless/no instance: `gauss` ×3 (Python's gauss caches pairs) | yes (AddDamage point) |
| `death_cascade.roll_blast_scale:177-189` (damaging blast) | S1 | `rand(1000)` + `rand(1001)` | yes (hole size → breakup) |
| `death_cascade` non-damaging point/size, `_debris_explosion:311` puffs, `_fire_final`, `_death_sound` | P (`presentation_rng`, native already) | — | no |
| `debris_chunk.spawn:179,199` | **S2** (`rng = rng or random`) | `uniform(-1,1)` ×3 per chunk | yes (tumble of a collidable body) |
| `ship_death.begin:114-117` `RunDeathScript` | P inside scope | — | (mod scripts) |
| `hit_feedback` pickers | P inside scope | — | no |
| `rocks/breakup.py:79-80,102,112-113,130` `plan` | private `random.Random(zlib.crc32(name))`: `uniform` in `_small_radii`, `uniform` ×2 per `_unit`, `kSpreadCandidates` units per major | yes (piece sizes/directions) |
| `rocks/death.py:184-191` `debris_specs` | private `random.Random(crc32(name+"#gravel"))`: `uniform`, `random`, `uniform` per gravel piece | presentation-ish (minors) |
| `hull_breakup`, `splash_damage`, `part_severance`, `subsystems.py`, `weapon_subsystems.py`, `projectiles.py`, `combat.py`, `collisions.py` | none (grep) | — | — |
| K0-K4, subsystem stage, collisions, tractors | none (`rng-map.md` §4, still true: no RNG in `native/src/combat/src/*.cc`) | — | — |

Interleaving facts for the one-stream design [code/inf]:
- S1 today is `_SystemWrapper._rng = random.Random()` (`App.py:1026`), `GetRandomNumber:1028-1036` answers P inside
  a presentation scope (`presentation_rng.in_scope()`, thread-local `_local.depth`), `SetRandomSeed:1038`.
  The C generator must keep that scope switch (the C damage entry already reads `_local.depth` in
  `collision_stops.cc:248-270`).
- S2 consumers left in the engine after this track (outside it): `ai_driver.py:31` RandomAI (Track 5),
  `objects.GetRandomPointOnModel` (Track 1), `native_combat.py:958` private self-check, `dev_missions/
  damage_preview.py:90-92` (`random.seed(seed)` with `SetRandomSeed`). Once tracks 1/4/5 move, nothing
  production draws S2 [inf].
- Private seeded generators touched by moving code: rocks' crc32 generators IF rocks death/breakup move (spec §6
  says "the crc32 name hashes rocks seed from are untouched": only if rocks.death/breakup stay Python — a plan
  decision, §9 risk 4).
- Seeding: tests seed all streams with `k1_fight._seed_every_rng:147` / `k3_fight.seed_every_rng:73` (+ 2 private
  copies, `rng-map.md` §5): they call `random.seed`, `SetRandomSeed`, `reset_random_unit_vector_rng`,
  `presentation_rng.reset` — update all copies when S2 retires.
- Threading: every current draw is on the main thread with the GIL; the kernels run released
  (`ComputeSite::*`) and draw nothing. A C generator drawn from a released compute would be a new hazard: keep
  the P-style thread check (9+10 ruling 7) [inf].

---

## 9. Risks and ordering

1. **Tracks 2-3-4 share SetupProperties and the subsystem tree; move them as one unit** [code]. `SetupProperties`
   (`ships.py:1518-1905`) creates every child weapon, writes 12 weapon privates directly (`:1764-1791`), calls
   `maybe_become_rock` (`:1902`), and the ship's subsystem slots are `OwnedMountRef` descriptors (`ships.py:73-100`).
   `ShipSubsystem.SetProperty` needs native property objects (Track 0). `objects.write_condition:943` (Track 1)
   calls the subsystem's private `_set_condition`. Order: Track 0 properties → Track 1 DamageableObject damage
   entries → Track 2 SetupProperties + Track 3 subsystems together → Track 4.
2. **The golden A/B harness and every K-oracle read private attribute names that go** (§5). `tools/golden_ab.py`
   runs each tree's own `golden_fight.py`, so HEAD's rows must equal base's: add a test-only native dump (Task 0,
   contract J) before the first descriptor goes. `oracle_k0/k2/k3` read tube/bank/torpedo privates: record K0/K2/K3
   vectors (contract A, I) and retire or rewrite the oracles in the same track (CLAUDE.md: "a change to the native
   walk changes the oracle in the same commit").
3. **Torpedo launch is re-entrant into SDK Python mid-body** [code]: `_new_projectile:559-571` builds the torpedo,
   then `mod.Create(torp)` runs SDK code that calls `SetDamage`, `CreateTorpedoModel`, `SetGuidanceLifetime` on it;
   then `_launch_projectile:574-603` overwrites DRF/velocity/target and `register` joins the set (posting
   ET_TORPEDO_ENTERED_SET to synchronous handlers), then the launch sound, then `_broadcast_torpedo_fired` or the
   pulse damage scale + `_post_weapon_fired`. Contract E must pin this order; the native launch calls out at the
   same points. The SPAWN delivery runs inside the effect drain (nested-flush rule).
4. **RockClass's `__class__` game and rock death**: the SDK holds `pShip` across `SetupProperties`, so a flag is
   the only option (spec). 18 engine sites test rock-ness (§4 table). RockClass's own overrides (`SetAI` ignore,
   `ClearAI`, `SetAngularVelocity` storing `_angular_space`, shields zeroed) become flag branches in ShipClass's C
   methods; `_STOCK_ROCK_SET_ANGULAR_VELOCITY` (`rock.py:63`) feeds `native_combat._warp_hold_stock:6859` (a stock
   gate that goes). `rocks/death.py` and `rocks/promotion.py` write RockClass privates (`_rock_generation`,
   `_rock_family`, `_model_override`, `_field_key`, `_publish_velocity`); the plan must rule whether rock death /
   breakup move (then their crc32 generators become private C generators, re-recorded) or stay Python (then those
   fields need App-visible homes). `app_surface.py:96` lists RockClass.
5. **Identity keys and weak references** [code]: `hull_breakup` keys on `id(ship)` + `weakref(ship)` (`:39-42,
   139-143`); `DebrisChunk` holds its parent by weakref (`__dict__["_origin_ref"]`); `projectiles._active` is an
   identity list read by `camera_modes.py:892-900`; `effect_queue` deliveries hold subsystem/weapon objects as
   operands (`_DELIVER` take Python objects). One canonical shadow per native object (spec §5.1) keeps these
   working only if every C return path returns THE shadow.
6. **Stock-identity gates that disappear when methods become C**: `subsystems.py:2185-2201` (`_STOCK_IS_WARPING`,
   `_STOCK_WARP_IN`, `_STOCK_WARP_IN_CONSTANTS`), `:3316-3323` (`_STOCK_DEFENSIVE_*`), `native_combat._warp_stock:
   6759`, `_defensive_roles:6786`, `_warp_in_kind:6828`, `_warp_hold_stock:6859`, `damage_snapshot_stock:11969`,
   `k2/k3/k4_snapshot_stock`; with them the `not_stock` refusal paths (`defensive_cloak._log_not_stock:140`,
   warp-in not-stock). Tests that prove "a patch is not honoured" (e.g. `test_native_k0_patches_not_honoured.py`,
   `test_native_damage_patches_not_honoured.py`) change meaning, not result.
7. **Collision deletion leaves `scenery_contact.py` needing the Python contact helpers** (§0.5, §7c). Either port
   scenery contact (rock fields, our feature, a stated non-goal) or keep `_resolve_body/_Body/_bubble_contact/
   _ke_damage/_trace_own_hull` as plain helpers over App getters. Also: the ASK vector cases (`_v_ask`,
   `_v_far_rock`) assign a duck shield generator to `ship._shield_subsystem`; with native subsystems that cannot
   be built, so those cases need Mark's ruling (retire or re-record).
8. **A chunk hit's presentation contract lives only in the deleted body** (§7b): today a collision on a chunk runs
   `_apply_hit` (HIT_PRESENT + ET_WEAPON_HIT, no hull damage). The native damage entry must cover a chunk target
   before `_apply_hit` is deleted, or chunk impacts go silent.
9. **death_schedule_vectors has no recorder and digests Python stream states** (`death_schedule_diff.py:95-99`):
   the consented C-RNG re-record needs a rebuilt recorder whose digest is the C stream's state; and its stubs
   (splash, breakup, `_debris_explosion`, `_fire_final`) hide exactly the bodies this track moves (contracts F, G).
10. **Threading** [code]: deliveries and death callouts run on the main thread with the GIL inside the effect
    drain; kernels run in `released_compute` (`NoPythonScope`, `gil_guard.h:45`). Moving a delivery body to C
    must not move its SDK post into a released region; the subsystem stage's entries are queued, delivered after
    `step_all`'s flush (`native_subsystems.py:264`). The off-main damage queue (`_dmg_defer`, `native_combat.py:
    12123`) replays Python methods by class (`_replay_*`): it must replay the C methods.
11. **Cross-track**: sensor_detection's row-less Python rules (`_py_*`, `sensor_detection.py:233-871`;
    `python_rowless` counter `:168`) serve torpedo targets; Track 4 making Torpedo native should take
    `python_rowless` to 0 (spec §5.1). Track 5 (AI) reads weapons through FireScript / SelectTarget (native
    preprocessors read weapon rows). Track 6 (warp/dash) calls `WarpEngineSubsystem` internals
    (`is_dewarp_driving`, `_end_dewarp_drive`, `TransitionToState`; `warp.py:1441`, `shuttle_service.py:519`).
    UI/audio callers (`weapons_display_panel`, `phaser_overlay`, `engineering_power_panel`, `eng_repair_pane`,
    `ai_inspector_model`) read privates or helpers (§4).
