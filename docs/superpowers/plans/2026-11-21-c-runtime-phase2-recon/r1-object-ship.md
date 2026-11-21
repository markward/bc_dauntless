# R1 recon: Tracks 1 + 2 (ObjectClass family, ShipClass)

Tree: worktree `native-app-stage0`, branch `ws/native-objects` at `dd64a3580`. Read-only.
Labels: **[code]** code-read at file:line; **[meas]** a command I ran (grep / AST
scripts in `scratchpad/p2-recon/r1/`: `subclasses.py`, `outside.py`, `methods.py`);
**[inf]** inferred. Line numbers are this tree's (the c-runtime group reports cite
`5833fd759`; their numbers drift by a few lines; verified ones below).

---

## 0. Headlines

1. **Every ObjectClass instance already gets a native part today**: `ObjectClass.__init__`
   allocates a transform-store slot and a row token and calls
   `native_combat.register(self, "Object")` (objects.py:151-169), so menus, characters,
   planets, placements, lights, backdrops, nebulae, proximity checks all have an Object
   mirror row now. Exception: `Torpedo` (row-less by design: `register` returns early on
   `_is_torpedo_class`, native_combat.py:5847-5848). Spec §5.1's "non-family subclasses get
   a native ObjectClass part" is today's shape with a different owner. [code]
2. **The turn math has two copies, and the C one is incomplete for the SDK call**: kernel M's
   `steer_turn_goal` / `turn_rotation` (motion_step.cc:180-367) return only the setpoint;
   `turn_rotation`'s comment says "its primary and roll angles are not read by the motion
   step" (motion_step.cc:217-219). The SDK-facing `TurnToward*` returns an ETA computed from
   those angles (`_begin_turn_goal`, ships.py:674-689). The C version must grow the angle
   outputs. The Python steer is ALSO the motion oracle's dependency:
   `tests/helpers/oracle_motion.py:192` calls `ship._steer_turn_goal(...)`. [code]
3. **`SetupProperties` (ships.py:1518-1906, 273 code lines [meas]) writes the internals of
   Tracks 3 and 4** (subsystem ctors, `PhaserBank._max_charge` / `_charge_level`,
   `TorpedoTube._max_ready` / `_resize_slots()`, `CloakingSubsystem._transition_duration`,
   `TorpedoAmmoType`, `ObjectEmitter`) and imports SDK projectile modules
   (`_resolve_torpedo_ammo`, ships.py:2179-2264). Moving it "in Track 2" means either Track 2
   waits for 3-4 natives or SetupProperties moves last within 2-4. [code, inf]
4. **Rock-ness is a class fact read in ~25 engine sites and 30 test files** and the
   `__class__` swap is also undone in tests and in the recorded set-doors op stream
   (`tests/unit/test_set_doors_differential.py:674-679`: ShipClass <-> RockClass both ways).
   RockClass overrides `SetAI` (ignored + logged), `ClearAI` (no retire, no ET_AI_DONE,
   no warp end) and `SetAngularVelocity` (rock.py:45-56): a native flag must branch those
   three methods. [code, meas]
5. **Non-family subclasses write family private fields directly**: `CharacterClass` writes
   `self._hidden` (characters.py:642, 1038-1079), `GridClass` `self._hidden = True`
   (App.py:395), `PlacementObject` `self._targetable = False` (placement.py:38) and reads
   `self._containing_set` (placement.py:84), `LightPlacement` reads `self._containing_set`
   (lights.py:91-93). If those become native members with no Python attribute, these
   subclasses must call App methods (SetHidden/SetTargetable/GetContainingSet) instead. [code]

---

## 1. Inventory

### 1.1 Classes in scope

| Class | file:line | BC base (SURFACE) | Created by today | Notes |
|---|---|---|---|---|
| `TGObject` | engine/core/ids.py:293 | TGObject | `__init__` ids.py:301 (`_obj_id = next(_counter)`, strong `_registry`) | `__init_subclass__` installs BC stubs (`app_surface.install`, ids.py:294-299); `GetObjID` C slot getter (c_getters.py:67) |
| `TGEventHandlerObject` | engine/appc/events.py:596 | TGEventHandlerObject | no `__init__` | handler tables are C++ (`_event_tables`, event_bus.h); c_getters install events.py:613 |
| `ObjectClass` | engine/appc/objects.py:97 | BaseObjectClass+ObjectClass | `__init__` objects.py:116-205 | slot + row token + `register(self,"Object")` |
| `PhysicsObjectClass` | objects.py:653 | PhysicsObjectClass | `__init__` :683-690 | |
| `DamageableObject` | objects.py:951 | DamageableObject | `__init__` :977-1007 (makes a `TGModelPropertySet`) ; `DamageableObject_Create` rock.py:237 (plain DO or a rock) | |
| `ShipClass` | engine/appc/ships.py:56 | ShipClass | `ShipClass_Create` ships.py:2299-2326 (ShipClass() + SetName + 10 default subsystems); bare `ShipClass()` in tests | |
| `RockClass` | engine/rocks/rock.py:16 | none (engine-only; app_surface.py:96) | `__class__` reassignment: `maybe_become_rock` rock.py:84-101 (from SetupProperties ships.py:1902-1903), `RockClass_Create` rock.py:181-220 (ShipClass_Create then swap, rock.py:197-200) | no `__init__` by design (rock.py:17-18) |
| `ObjectGroup` | objects.py:1239 | ObjectGroup (TGEventHandlerObject, not ObjectClass) | `__init__` :1263-1277; held WEAKLY in ids (`hold_weakly`, :1276-1277); `ObjectGroup_ForceToGroup` :1561, `ObjectGroup_FromModule` :1621 | class-level `_live` WeakSet, `_by_name` dict of WeakSets (:1253, :1261) |
| `ObjectGroupWithInfo` | objects.py:1519 | ObjectGroupWithInfo | `__init__` :1527-1529 | dunders :1543-1556 must stay assignable class attrs (SDK `FixApp.py:16-18` assigns them; our engine never calls FixApp [meas: grep FixApp engine = 0 callers]) |

### 1.2 ObjectClass (objects.py) — methods with a Python body

Cadence key: **S** per SDK call, **T** per tick (engine), **E** per event, **U** setup.

| Method | lines | What it does | Cadence | Native today |
|---|---|---|---|---|
| `__init__` | 116-205 | slot alloc + `new_row_token` + `register`; eager `_name`, `_display_name`, `_script`, `_radius`, `_scale`, `_hidden`, `_containing_set`, `_delete_me`, `_hailable`(F), `_scannable`(T), `_targetable`(T); second-`__init__` keeps token/slot (:147-153) | U | row via native_combat |
| `IsTypeOf` | 209-221 | `_is_type_of(self, cls, _ISTYPEOF_CACHE)` | S | **C** (`_dauntless_host.is_type_of`, host_bindings.cc:22514) |
| `GetName` / `SetName` | 223-252 | SetName posts **ET_NAME_CHANGE** (src=dest=self) only on a rename from a non-empty old name, synchronously via `App.g_kEventManager.AddEvent` | S (114 SDK files call SetName at spawn) | — |
| `GetScript`/`SetScript` | 254-258 | plain | U | — |
| `GetBaseRadius`/`SetRadius` | 263-275 | `_radius = float(r)` (engine surface, not BC) | U | `GetRadius` is **C** (c_getters `_row_getters`, getters_rows.cc) |
| `GetScale`/`SetScale`/`IsHidden`/`SetHidden` | 277-287 | plain coerce | S | — |
| `GetDisplayName`/`SetDisplayName` | 289-295 | falls back to `_name`; `str(name)` (QB passes `App.TGString`, quickbattle/spawn.py:274-276) | S/U | — |
| `SetHailable`/`IsHailable` | 304-321 | change-only; posts **ET_HAILABLE_CHANGE** TGBoolEvent (src=self), **swallows** exceptions | S | — |
| `SetScannable`/`IsScannable` | 328-347 | change-only; posts **ET_SCANNABLE_CHANGE**, NOT swallowed | S | — |
| `SetTargetable`/`IsTargetable` | 356-360 | plain, no event | S | — |
| `ReplaceTexture` | 362-379 | `registry_texture.queue_replace(self, ...)` (registry_texture.py:49) | U | — |
| `SetTranslateXYZ`/`SetTranslate`/`SetWorldLocation` | 387-405 | `get_store().set_position(*self._xform, ...)` | S | store native |
| `GetRandomPointOnModel` / `_random_point_on_model` | 410-464 | renderer surface points (`render_instances.instance_for`, `renderer.instance_surface_points`, `frames.shifted`) else gaussian on bounding sphere; RNG = Python `random` or `presentation_rng` in scope | S (death scripts) | — **§6 RNG reach** |
| `SetMatrixRotation`/`SetAngleAxisRotation`/`AlignToVectors` | 468-539 | TGMatrix3 math then `set_rotation` | S | store native |
| `RandomOrientation` | 478-497 | Shoemake from 3 `App.g_kSystemWrapper.GetRandomNumber(1<<24)` draws | S (Multi1) | — **SDK RNG stream** |
| `Rotate`, `UpdateNodeOnly`, `Update`, `DetachObject` | 541, 589, 592, 608 | `pass` | S | — |
| `PlaceObjectByName` | 546-585 | set-local Waypoint lookup (type-checked) else `placement._waypoint_registry`; copies pose | S | — |
| `AttachObject` | 595-606 | anchors a `ProximityCheck` (`obj._anchor = self`) | S | — |
| `SetDeleteMe`/`IsDeleteMe`/`GetDeleteMe` | 611-624 | `_delete_me` bool + `set_index.on_delete_me(self)` (`_h.set_index_set_delete_me`) | S (QB EndSimulation) | roster native |
| `GetNode` / `GetAnimNode` | 626-633 | `_ObjectNodeRef(self)` (a **weakref** to the object, :57-83) / `_NodeStub()` | S | — |
| `GetContainingSetName` | 643-646 | `_containing_set.GetName()` | S | `GetContainingSet` is **C** slot getter (c_getters.py:84) |

C getters already installed on ObjectClass (c_getters.py:129-170, method_getters.cc:529-540):
`GetWorldLocation, GetTranslate, GetWorld{Forward,Backward,Up,Down,Right,Left}TG,
GetWorldRotation, GetRotation, GetRadius, GetContainingSet`. [code]

### 1.3 PhysicsObjectClass (objects.py:653-849)

| Method | lines | Body | Cadence |
|---|---|---|---|
| `__init__` | 683-690 | `_velocity`, `_angular_velocity` (OwnedPoint), `_mass`, `_rotational_inertia`, `_static`, `_use_physics` | U |
| `SetVelocity` | 694-695 | `_velocity = TGPoint3(copy)` (ShipClass overrides) | S |
| `_publish_velocity` | 697-705 | engine-only velocity write (no law re-seed); 24 outside callers [meas] (dash.py ×7, warp_flight.py ×6, host_loop.py ×4, warp.py ×2, subsystems.py:2132, rocks/death.py:286, rocks/promotion.py:164) | T |
| `SetAngularVelocity` | 710-715 | spin + `_angular_space = int(space)` | S |
| `GetAngularVelocity`/`GetAngularVelocityTG` | 717-724 | copy of `_angular_velocity` (space ignored) | S |
| `GetMass`/`SetMass`/`GetRotationalInertia`/`SetRotationalInertia` | 728-738 | plain | U |
| `ApplyForce`, `SetAcceleration`, `SetAngularAcceleration(Linear)`, `TurnTowardOrientation`, `SetAngularDirectionType`, `SetNetType`, `SetDoNetUpdate`, `SetAI`, `ClearAI`, `SetupModel` | 742-803 | `pass` / constant returns | S |
| `SetStatic`/`IsStatic`/`SetUsePhysics`/`IsUsingPhysics` | 765-775 | plain | U |
| `LineCollides` | 807-849 | solid-ball segment test (fail-safe "collides" at r<=0) | S (DockWithStarbase) |

C getters: `GetVelocity, GetVelocityTG, GetAccelerationTG` (method_getters.cc:541-543). `_acceleration`
class default None (objects.py:666), owned on ShipClass. [code]

### 1.4 DamageableObject (objects.py:951-1233) + the death helpers

| Method | lines | Body | Cadence | Track |
|---|---|---|---|---|
| `__init__` | 977-1007 | `_property_set = TGModelPropertySet()`, `_vis_dmg_*_mod`, `_splash_damage(_radius)`, `_dying`, `_dead`, `_life_time = LIFETIME_UNSET` | U | 1 |
| `GetPropertySet` | 1009-1010 | plain | U | 1 |
| `SetLifeTime` | 1016-1030 | float or ignore; `object_lifetime.register(self)` if < DYING_THRESHOLD; `_note_dying_edge` | S | 1 |
| `SetDying` / `_note_dying_edge` | 1032-1046 | on an IsDying flip: `contact_refresh.mark_dirty("dying")` | S/E | 1 |
| `SetDead` | 1048-1055 | rising edge -> `ship_lifecycle.publish_destroyed(self)` (Python subscriber fan-out, ship_lifecycle.py:37-65) | E | 1/4 |
| `SetSplashDamage` / getters | 1058-1074 | plain (swallow TypeError/ValueError) | U | 1 |
| `HasClonedModel`/`GetClonedModelRadius` | 1076-1098 | 0 / GetRadius() | S | 1 |
| `SetCollisionsOn`/`CanCollide`/`EnableCollisionsWith` | 1100-1123 | `collision_state.*` (keyed by `_nslot`, collision_state.py:5) | S | 1 |
| `AddObjectDamageVolume`/`RemoveVisibleDamage`/`DamageRefresh` | 1132, 1168, 1173 | `visible_damage.queue_body_volume` / `clear_for` / no-op | U/S | 1 (renderer callout) |
| `DisableGlowAlphaMaps` | 1137-1142 | `glow_maps.disable_object(self)` | S | 1 (renderer callout) |
| `AddDamage` | 1144-1166 | visible hole + `combat.apply_hit(... bypass_shields=True)` for a ShipClass | S | **4** |
| `SetVisibleDamage{Radius,Strength}Modifier` | 1180-1197 | plain floats | U | 1 |
| `DamageSystem` | 1199-1221 | `native_combat.damage_system(...)`, else `write_condition` | S | **4** |
| `DestroySystem` | 1223-1233 | `write_condition(..., 0.0)` + `SetDestroyed(True)` | S | **4** |
| module: `_is_critical`, `target_reads_dead`, `_is_targetable`, `_route_zero_crossing`, `_begin_death`, `write_condition` | 857-948 | death routing (warp-core breach arm, cascade schedule, rock vs ship death) | E | **4** (callers: death_check.py:53-89, subsystems.py:827-836, manual_aim.py:150) |

C getters: `IsDead, IsDying, GetLifeTime` (c_getters `_death_getters`, method_getters.cc:548-550). [code]

### 1.5 ObjectGroup / ObjectGroupWithInfo + module functions (objects.py:1239-1638)

| Method | lines | Body | Cadence |
|---|---|---|---|
| `AddName` | 1279-1289 | list append + `_by_name` WeakSet + default flags; `_mark_changed` | S |
| `RemoveName` | 1291-1298 | posts even for an absent name (measured on original, :1296-1297) | S |
| `RemoveAllNames` | 1300-1306 | | S |
| `_mark_changed` | 1314-1331 | GROUP_CHANGED armed -> `_host_mod.tickq_post_group(self)` (tick_queues.cc) | S |
| `_post_changed` (static) | 1333-1350 | called back BY the native drain: posts ET_OBJECT_GROUP_CHANGED dest=group, isolated failure; also called from ai.py:1425 | T |
| `IsNameInGroup`, `GetNumActiveObjects`, `GetNameTuple` | 1352-1362 | | S (SelectTarget every update) |
| `GetActiveObjectTupleInSet` / `GetActiveObjectTuple` | 1365-1396 | name -> `pSet.GetObject`; the no-arg form walks `App.g_kSetManager._sets` | S |
| `SetEventFlag`/`ClearEventFlag`/`IsEventFlagSet` | 1399-1431 | flags as SETS; SetEventFlag re-adds self to `_live` | S |
| `broadcast_membership` (classmethod) | 1435-1506 | ET_OBJECT_GROUP_OBJECT_{ENTERED,EXITED}_SET per watching group, `_by_name` pre-filter, delivery over `list(cls._live)` | E (every set door: sets.py:295, 347, 380) |
| `_unindex_name` (module) | 1509-1516 | | |
| WithInfo `AddNameAndInfo`/`GetInfo`/`RemoveName`/`__getitem__`/`__setitem__`/`__delitem__` | 1531-1556 | `__getitem__` returns `{}` for unknown (SDK `.has_key` pattern) | S |
| `ObjectGroup_ForceToGroup` / `_find_nested_group` / `_add_leaf_names` / `ObjectGroup_FromModule` / `ObjectGroupWithInfo_Cast` | 1561-1638 | arg coercion; FromModule `importlib.import_module` of a mission module (**SDK-forced**: reads a mission global) | S |

### 1.6 Deletion bookkeeping, ids and casts

| Function | file:line | Body | Called from [code] |
|---|---|---|---|
| `_mark_deleted` | objects.py:1643-1660 | `__dict__["_deleted"]=True` + row `obj_deleted` via `combat_set_i` | effect_drain.cc:98 reads `_deleted`; warp.py:1172 reads it |
| `broadcast_object_deleted` | objects.py:1663-1694 | mark, post ET_DELETE_OBJECT_PUBLIC (src=dest=obj), guarded, then `forget_deleted` | sets.py:379, ship_death.py:214, host_loop.py:7406, shuttle_service.py:743, sim_restore.py:306 |
| `forget_deleted` / `forget_deleted_all` | 1697-1732 | per object: torpedo forget, else `ai_teardown.tear_down` (ships), `planet.forget_deleted`, `ship_lifecycle.forget`, `registry_texture.forget`, `target_menu.forget_ship`; then id release | warp.py:1178 |
| `forget_deleted_with_sets` | 1735-1771 | set deletion; `warp.ships_in_transit()` spared | sets.py:910 |
| `release_ids` / `_release_own_ids` / `_release_attached_ids` | 1774-1837 | `ids.unregister`; one `ids._registry.copy()` scan for `_parent_ship` / `_anchor_obj` | projectiles.py:630, 654 |
| `ObjectClass_Cast`, `PhysicsObjectClass_Cast`, `DamageableObject_Cast`, `ShipClass_Cast` | 1840-1872, ships.py:2339 | `isinstance` | SDK |
| `ObjectClass_GetObject`, `PhysicsObjectClass_GetObject`, `ShipClass_GetObject` | 1875-1907, ships.py:2329 | `pSet.GetObject` + isinstance | SDK |
| `ObjectClass_GetObjectByID`, `DamageableObject_GetObjectByID`, `ShipClass_GetObjectByID` (1- or 2-arg) | 1910-1952, ships.py:2348-2373 | `ids.get_object_by_id` + isinstance | SDK |
| `IsNull` | objects.py:1957-1996 | None, stub class names, `__dict__["_is_null"]` | SDK |
| ids: `get_object_by_id`, `unregister`, `register`, `clear_weak`, `hold_weakly`, `hold_tree_weakly`, `allocate_id`, `implements` (+cache) | ids.py:20-290 | strong `_registry`, weak `_weak_registry`, native condition id map (`_h.condition_by_obj_id`, `condition_obj_id_forget`, `condition_obj_ids_clear`); `_findable_hook` set by native_combat.py:6583 | everywhere |

ids counter: `_counter = itertools.count(1)` (ids.py:10), shared with C (`ai_ids.cc:195-216`
reads `ids._counter` from the module dict for TGCondition ids). Native-first objects must take
ids from the same counter (or the counter moves to C and Python's `next(_counter)` callers move
with it: `TGObject.__init__` ids.py:302, `allocate_id` ids.py:123). [code]

### 1.7 ShipClass (ships.py) — methods with a Python body (spans [meas: `methods.py`])

**Identity / flags (plain `__dict__` get/set, S/U):** `GetGenus..SetSpecularKs` 1209-1240,
`SetNetType/GetNetType/GetNetPlayerID/SetNetPlayerID` 1180-1191, `IsDocked/SetDocked` 2085-2087,
`IsDestroyBrokenSystems/Set` 2091-2095, `IsInvincible/Set`, `IsHurtable/Set` 2105-2115,
`IsImmuneToDamage` 2117-2122 (engine surface; readers combat.py:779, nebula_runtime.py:98,
radiation.py:270), `IsImmobile` 1226-1233, `IsStationary/SetStationary` 1223-1224.
`IsPlayerShip` 1193-1206: `App.Game_GetCurrentGame().GetPlayer() is self` (native has the
player handle: `game.py:399-402 _push_player`). `GetShipProperty` 1242-1259 (scans the property set).

**Control (per SDK AI call, every AI update of every ship):**

| Method | lines | Body |
|---|---|---|
| `SetSpeed` | 443-454 | `_speed_setpoint = (float, TGPoint3 copy, int)` |
| `SetImpulse` | 456-497 | fraction x `ies.GetAuthoredMaxSpeed() * impulse_output_fraction(ies)` (subsystems.py:234; authored max when rated is 0), then SetSpeed |
| `GetSpeedSetpoint`, `GetTargetAngularVelocitySetpoint` | 499, 549 | `getattr(self, ..., None)` |
| `SetTargetAngularVelocityDirect` | 502-509 | setpoint copy, fraction None, `_turn_goal = None` |
| `SetTargetAngularVelocityFraction` | 536-547 | fraction copy, setpoint 0, goal None |
| `GetAngularVelocityTG` / `GetAngularVelocity` | 511-534 | body rate -> world (R·w); falls back to Physics spin when body rate is 0 |
| `GetImpulse` / `IsReverse` | 552-569 | `|_current_speed| / authored max` clamped; sign |
| `SetVelocity` | 571-614 | super + drift snapshot + `_motion_vel` re-seed (bit-exact no-op rules) |
| `CompleteStop` | 616-631 | zero speed/rate, zero setpoints, goal None, `_end_in_system_warp("stopped")` |
| `GetPredictedPosition` | 638-645 | p + v t + a t²/2 |
| `TurnDirectionsToDirections` | 651-672 | body-frame 'from', world 'to' -> `_begin_turn_goal(("dirs",...))` |
| `_begin_turn_goal` | 674-689 | store goal; ONE derating walk (imp_f); steer once at dt=1/60; ETA = (|primary|+|roll|)/max_av |
| `_turn_goal_vectors` | 691-707 | goal spec -> world vectors |
| `_turn_rotation` | 709-829 | axis-angle + roll (60 code lines), `_frame_rotation` (ships.py:13-46, Python 3.11 `sum` order note :20-24) |
| `_steer_turn_goal` | 831-888 | cubic plan; writes setpoint, fraction None, `_turn_goal_owns_setpoint = True`; imports `BC_IMPULSE_TAU` from ship_motion |
| `TurnTowardOrientation` / `TurnTowardDirection` / `TurnTowardLocation` / `TurnTowardDifference` | 890-1002 | wrappers; Location stores a "loc" goal and returns **None** (not an ETA, :932-959); Direction passes zero secondaries |

**In-system warp (Track 6 overlap):** `InSystemWarp` 1019-1098 (creates `warp_flight.WarpFlight`,
`warp_flight.begin_ai_warp`, `_warp_consumed` in `__dict__`), `begin_warp_flight` 1100-1104
(caller dash.py:533), `_post_in_system_warp` 1106-1120 (posts ET_IN_SYSTEM_WARP),
`_end_in_system_warp` 1122-1164 (callers dash.py:36,494,569; warp_flight.py:314,362,482;
host_loop.py:2605), `StopInSystemWarp` 1169-1178. `IN_SYSTEM_WARP_SPEED_GUPS`/`_FACING_COS` class
constants 1012-1017. C getter `IsDoingInSystemWarp`.

**AI attachment:** `SetAI` 343-366, `ClearAI` 368-382 (bDelete arg), `_retire_ai_tree` 384-396
(`_deactivate_ai_tree` = `_h.aitree_deactivate_tree`, aitree.cc:5256; `ai_driver.fire_ai_done`
posts ET_AI_DONE, ai_driver.py:503-525; `ai_teardown.release_tree(old, spare=ai)`). Outside
caller of `_deactivate_ai_tree`: ai_driver.py:749. C getter `GetAI` (slot `_ai`).

**Alert:** `GetAlertLevel` 1264; `ProcessEvent` 1266-1291 (override of the C ProcessEvent:
for ET_SET_ALERT_LEVEL sets `event._chain_passed`, calls super, then `_h.tickq_post_alert`
(tick_queues.cc:372)); `SetAlertLevel` 1293-1332 (TurnOn/Off + SetPowerPercentageWanted on
phaser/torpedo/pulse/shields: Track 3/4 objects). Called by the native tick-queue drain and at
the end of SetupProperties (ships.py:1896).

**Subsystem slots:** `_attach_subsystem` 1338-1352 (`SetParentShip`, PoweredSubsystem ->
`_powered_consumers` whole write; outside callers subsystems.py:783, 1240,
weapon_subsystems.py:1181), `AddPoweredConsumer`, the 12 `Get/Set*Subsystem` 1362-1453 (Set =
`_attach_subsystem`; `SetTractorBeamSystem` also `TurnOn()`), `GetWeaponSystemGroup` 1391-1414
(phaser -> pulse fallback when `GetNumWeapons()==0`), `StopFiringWeapons` 1416-1430,
`IsTryingToCloak` 1446-1450, `GetSubsystems` 1455-1476, `GetObjectEmitters` 1478-1481,
`GetSubsystemByProperty` 1483-1507. C getters: `GetShields, GetHull, GetCloakingSubsystem`
(slots), `IsCloaked`, `Start/Next/EndGetSubsystemMatch` (subsystem_match.cc).

**Setup:** `SetupProperties` 1518-1906 (passes 1-6 + alert + `maybe_become_rock` +
`native_combat.push_posed_parts`), `_copy_powered_subsystem_fields` 1909-1935,
`SetScript` 1938-1958 (resolves the articulation leaf: `articulation.leaf_for`, imports the
ship script), `_resolve_torpedo_ammo` 2179-2264, `ShipClass_Create` 2299-2326.

**Targeting:** `SetTarget` 1962-2037 (str -> `GetContainingSet().GetObject`, else STTargetMenu
row scan; one write of `_target` (OwnedTargetRef); on change: `set_index.on_target_changed`
BEFORE the event, manual offset cleared, ET_TARGET_WAS_CHANGED src=dest=self **unguarded**,
synchronous); `Get/SetTargetSubsystem` 2038-2039; `GetTargetOffsetTG` 2041-2063 (manual offset
else `sub.GetPositionTG()`); `UseTargetOffsetTG` 2066-2073; engine-only
`set_manual_target_offset` 2075-2079 (manual_aim.py:204), `is_using_target_offset` 2081-2082
(manual_aim.py:128,155; native_combat.py:10650). C getter `GetTarget` (slot `_target`),
`GetRelativePositionInfo` (getters_relpos.cc).

**Death surface on the ship:** `SetDeathScript`/`GetDeathScript` 2147-2156 (`__dict__.get`),
`RunDeathScript` 2158-2172 (`events._resolve_handler(name)`, swallow).

Import-time identity captures used by native R5 flags: `_STOCK_GET_WARP_ENGINE_SUBSYSTEM`
ships.py:2274, `_STOCK_DEFENSIVE_SHIP` 2281-2284, `_STOCK_WARP_HOLD` 2292-2295,
`_STOCK_SET_ANGULAR_VELOCITY` 2296; rock.py:63 `_STOCK_ROCK_SET_ANGULAR_VELOCITY`; consumed by
native_combat `_warp_stock` (:6759), `_defensive_roles`, `_warp_hold_stock`. [code]

### 1.8 Fields: who owns, who writes

ObjectClass family (descriptor kinds, objects.py): `_radius`, `_scale`, `_hidden` OwnedScalar
(:103-105); `_containing_set` OwnedRef("Set") (:110); `_articulation_leaf` PartLeafField (:114);
`_velocity` OwnedPoint (:662), `_mass` OwnedScalar(float) (:669), `_angular_velocity`
OwnedPoint(optional) (:679), `_angular_space` AngularSpaceField (:680), `_static` OwnedScalar(bool)
(:681); `_dying`, `_dead` OwnedScalar(bool), `_life_time` OwnedScalar(float),
`_splash_damage(_radius)` OwnedScalar(float) (:967-975). Plain `__dict__`: `_name`,
`_display_name`, `_script`, `_delete_me`, `_hailable`, `_scannable`, `_targetable`, `_xform`
(tuple), row token, `_nslot`, `_obj_id`, lazy `_deleted`; Physics `_rotational_inertia`,
`_use_physics`; Damageable `_property_set`, `_vis_dmg_*_mod`. ObjectGroup: `_names` list,
`_event_flags` dict[str,set], `_default_flags` set; WithInfo `_info`.

ShipClass (39 descriptor fields, ships.py:73-204): 12 `OwnedMountRef("Subsystem")` slots
(`_warp_engine_subsystem` with `arriving=True`); `_powered_consumers` OwnedRefList;
`_target_subsystem` OwnedRef; `_use_target_offset` OwnedScalar(bool); `_manual_target_offset`
OwnedOffset; `_shield_hull_box` OwnedHullBox; `_hurtable`, `_invincible`(key
"Object._invincible") OwnedScalar; `_articulation_poses`/`_transitions` OwnedPoseMap;
`_current_speed` OwnedScalar(float); `_current_angular_velocity` OwnedPoint;
`_drift_velocity` OwnedPoint(opt); `_target_angular_velocity_setpoint` TurnGoalSetpoint;
`_motion_vel` OwnedOptTuple(4); `_acceleration` OwnedOptTuple(3);
`_target_angular_velocity_fraction` OwnedPoint(opt); `_turn_goal_owns_setpoint` OwnedScalar;
`_speed_setpoint` OwnedSpeedSetpoint; `_turn_goal` OwnedTurnGoal (FloatList encoding
`_goal_row` native_combat.py:3286, `_goal_of` :3316, `OwnedTurnGoal` :3330-3362: g[0]==1 loc; dirs with g[7] has-secondary, read by
motion_step.cc:302-322); `_stationary` OwnedScalar(int); `_ai_next_walk_due` OwnedScalar(float);
`_nebula_sensor_saved/_base` OwnedScalar; `_insystem_warp_transit` OwnedKeptPresence (flight in
`_insystem_warp_transit_keep`); `_ai` OwnedAiRoot (`_ai_keep` for a row-less root); `_target`
OwnedTargetRef (has_target too); `_alert_level` OwnedScalar(int). Plain `__dict__` (ships.py
`__init__` 206-341): `_net_type`, `_net_player_id`, `_object_emitters` (list),
`_docked`, `_destroy_broken_systems`, `_genus`, `_species`, `_affiliation`, `_ship_name`,
`_ai_string`, `_damage_resolution`, `_model_filename`, `_death_explosion_sound`, `_specular_ks`;
lazy `_warp_consumed`, `_death_script`. ObjectClass's `_hailable` is overridden True (:215).

Row struct: `mirror.h:737-834 ObjectRow` (119 `Kind::Object` field entries in mirror.cc [meas:
`grep -c`]); `is_rock`, `is_meta_nebula`, `is_damageable`, `is_ship_class`, `has_posed_parts` are
class facts from `native_combat._flags` (native_combat.py:6647-6693). [code]

### 1.9 RockClass path

- Becomes a rock: `ShipClass.SetupProperties` -> `maybe_become_rock` (ships.py:1902-1903 ->
  rock.py:84-101; only `type(ship) is ShipClass`, genus == `App.GENUS_ASTEROID`);
  `RockClass_Create` (rock.py:181-220; callers rocks/death.py pieces, rocks/promotion.py,
  `DamageableObject_Create` rock.py:237-253, tests); both call
  `native_combat.reclassify(ship)` (native_combat.py:7899-7911: `set_index.on_reclassified`
  -> `_h.set_index_reclassified`, `proximity_cache.bump()`, K2 seen-class lists, `_push_extras`).
- `_become_rock` (rock.py:20-43): `_model_override`, `_rock_family`, `_angular_space`,
  `_rock_generation` defaults; `_ai = None`; zero every shield face (max and current).
- Overrides: `SetAngularVelocity` (rock.py:45-47, same writes as base), `SetAI` (ignore + log,
  :49-53), `ClearAI` (`_ai = None` only, :55-56).
- `_install_hull` writes `ship._hull = hull` directly (rock.py:159), bypassing `SetHull`'s
  `_attach_subsystem` (no SetParentShip, no consumer list) [code].
- **isinstance / is_rock sites in engine/ [meas: grep]**: ship_iter.py:90-100;
  set_index.py:122,178,209-214; sensor_occlusion.py:118-127; native_combat.py:6660-6669;
  objects.py:923-924 (`_begin_death`); collisions.py:156,378,386,1109; hull_breakup.py:67;
  part_detach_render.py:178; camera_modes.py:285; splash_damage.py:40,56;
  host_loop.py:6135,6755,8209; rocks/minors.py:499; rocks/far_tier.py:83,354;
  rock.py:261 (`rock_model_override`). Native readers of the row's `is_rock`:
  collision_step.cc:152, collision_geometry.cc:57-60, sensor_detect.cc:474,
  hit_present.cc:238, k2_present.cc:211, set_index.cc (`set_is_rock`, :271).
- Rock attrs read outside: `_rock_family` rocks/death.py:231, rocks/minors.py:170;
  `_rock_generation` rocks/death.py:232,270; `_model_override`/`_stock_nif_rel` rock.py:263-268;
  `_field_key` rocks/promotion.py:156 / minors.py.

### 1.10 ObjectClass subclasses NOT in a phase-2 family [meas: AST `subclasses.py` + grep]

All chain to `ObjectClass.__init__` (so all get slot + token + Object row today).

| Class | file:line | Base | `__init__` chain | Constructed by | Writes family fields? |
|---|---|---|---|---|---|
| `STMenu` | characters.py:144 | ObjectClass | :151 `super().__init__()` | `STMenu_CreateW/Create` characters.py:436-441; target_menu.py:665 | no |
| `STTopLevelMenu` | characters.py:369 | STMenu | :371 super(label) | `STTopLevelMenu_CreateW` :432 | no |
| `_NullMenuClass` | characters.py:1770 | STTopLevelMenu | inherited | module global `_NULL_MENU` at IMPORT (:1796) | no |
| `STCharacterMenu` | tg_ui/st_widgets.py:12 | STMenu | :15 super | `STCharacterMenu_CreateW` :431 | no |
| `SortedRegionMenu` | tg_ui/st_widgets.py:261 | STMenu | :269 super | `SortedRegionMenu_CreateW` :453 | no |
| `STSubsystemMenu` | target_menu.py:77 | STMenu | :85 super | target_menu.py:614 | no |
| `STComponentMenu` | target_menu.py:121 | STMenu | inherited | — | no |
| `STTargetMenu` | target_menu.py:130 | STTopLevelMenu | :172 super | singleton `STTargetMenu_CreateW` :755-758 | no |
| `CharacterClass` | characters.py:510 | ObjectClass | :624 super | `CharacterClass_Create` :1540, `_CreateNull` :1546, :1707 | **`_hidden`** (:642, 1038-1079) |
| `Planet` | planet.py:31 | ObjectClass | :32 super + `SetRadius` | `Planet_Create` :96-102 | via SetRadius |
| `Sun` | planet.py:89 | Planet | inherited | `Sun_Create` :105-121 | via SetRadius |
| `Light` | lights.py:19 | ObjectClass | :31 super + `SetName` | sets.py:575, 589; lights.py:89 | no |
| `PlacementObject` | placement.py:19 | ObjectClass | :20 super | `PlacementObject_Create` :168-177 | **`_targetable=False`** (:38), reads `_containing_set` (:84) |
| `Waypoint` | placement.py:99 | PlacementObject | :100 super | `Waypoint_Create` :153-155 | inherited |
| `LightPlacement` | lights.py:74 | PlacementObject | inherited | `LightPlacement_Create` :97-98 | reads `_containing_set` (:91-93) |
| `Backdrop` / `StarSphere` / `BackdropSphere` | backdrops.py:69 / 108 / 113 | ObjectClass / Backdrop | :80 super, :109/:114 super(kind) | `StarSphere_Create` :118, `BackdropSphere_Create` :122 | no |
| `ProximityCheck` | ai.py:1527 | ObjectClass | :1541 super | `ProximityCheck_Create(WithEvent)` ai.py:1913-1925 | overrides `GetRadius`/`SetRadius` (own `_proximity_radius`); `_anchor` property over `__dict__["_anchor_obj"]` |
| `Nebula` (bare) | App.py:384 | ObjectClass | inherited | only via MetaNebula | — |
| `MetaNebula` | nebula.py:16 | App.Nebula | :32 super | `MetaNebula_Create` :134-136 | **4 owned descriptors on its Object row**: `_spheres` OwnedSpheres, `_fbm` OwnedVecTuple(3), `_seed` OwnedVecTuple(3,opt), `_damage` OwnedOptTuple(2) (nebula.py:16-30) |
| `AsteroidField` (bare) | App.py:386 | ObjectClass | inherited | via engine subclass | — |
| `AsteroidField` (engine) | asteroid_field.py:13 | App.AsteroidField | :14 super | `AsteroidFieldPlacement_Create` :56-63 | no |
| `AsteroidTile`, `Debris`, `Placement` | App.py:387, 385, 410 | ObjectClass | inherited | never constructed [meas: no construction site] (CT tags only; app_surface.py:100-102 "engine-only") | — |
| `GridClass` | App.py:389 | ObjectClass | :393 `ObjectClass.__init__(self)` (explicit, not super) | `GridClass_Create` App.py:408 | **`self._hidden = True`** (App.py:395) |
| `Torpedo` | projectiles.py:47 | ObjectClass | :125 super | weapon_subsystems.py:566 | Track 4 (row-less; own `_velocity`, `_containing_set` pushed via `push_torpedo_field` projectiles.py:312) |

NOT ObjectClass subclasses (contrary to the dispatch's list) [code]: `BridgeObjectClass`
(bridge_set.py:51, plain class), `ViewScreenObject` (:86), `ZoomCameraObjectClass` (:168),
`CameraObjectClass` (:377) are `_LoudStub` subclasses (bridge_set.py:36, a `__getattr__`
returning a no-op lambda); `DebrisChunk` (debris_chunk.py:56) is a plain class; the camera
modes (camera_modes.py:70+) are plain `CameraMode`. None of these gets an ObjectClass part.

---

## 2. Existing native pieces to build on

| Piece | Where | Use for Tracks 1-2 |
|---|---|---|
| Object row | mirror.h:737-834 `ObjectRow`; mirror.cc field table (119 Object entries) and `Field` switch (e.g. :572 is_rock) | the member set of the native ObjectClass/Ship object |
| Row registration/token | `combat_register` host_bindings.cc:23479, `combat_row_token` :23542, `combat_set_i` :23651; Python `native_combat.register` :5809, `_register_row` :5861 | replaced by native-first creation |
| C method descriptors | `install_slot_getter` / `install_fixed_getter` (method_getters.cc:997) / `install_global_call`; tables in c_getters.py `_table`/`_fixed`/`_row_getters`/`_death_getters`/`_match_getters`/`_computed_getters`; ids in method_getters.cc:529-577 | the generator's target (getters exist; setters/actions are new) |
| Descriptor-aware C reads | `FieldRef`/`FieldKind` getters_internal.h:348-376; users getters_rows.cc:27-36,365-367, countdown_walks.cc:80-84, damage_queues.cc:238, rock_ghosts.cc:60-62, getters_rosters.cc:222 | each becomes a member read |
| Transform store | `transform_store.get_store()` (Python facade), getters_store.cc, store_offmain.cc | pose members/slot |
| Kernel M steer | motion_step.cc:110-367 (`cross`, `unitize`, `to_body`, `clamped_acos`, `py_div`, `py_square`, `frame_rotation` :180, `turn_rotation` :220, `steer_turn_goal` :302); constants `kBcImpulseTau`; `impulse_fractions` :542 (twin of `impulse_output_fraction`) | Track 2 turn API (needs angle outputs + ETA) |
| Event bus | event_bus.cc (C AddEvent; c_getters `_event_bus`) | SetName/SetHailable/SetScannable/SetTarget/membership/delete posts |
| Tick queues | tick_queues.cc (`tickq_post_alert` :372, `tickq_post_group`) | alert step, group-changed |
| Set index | set_index.h/.cc (`set_is_rock` :271, ClassFlags :358), `set_index_set_target` host_bindings.cc:23103, `set_index_set_delete_me` :22926, `set_index_reclassified` :22950 | target counts, delete-me, rock flag |
| AI tree | aitree.cc (`aitree_deactivate_tree` :5256), death_walk.cc:236-242 interns `_ai`, `_insystem_warp_transit`, `_target` | SetAI/ClearAI |
| Subsystem match | subsystem_match.cc:23-26 (12 slot attr names) | GetSubsystems, slot order |
| Relative position | getters_relpos.cc (558 lines) | already C |
| `is_type_of`, `point_copy` | host_bindings.cc:22514, :22565 | IsTypeOf |
| GIL rules | gil_guard.h:12-60 (`NoPythonScope`, `AllowPythonScope`); compute tripwire `mirror.h compute_depth` (native_combat.py:5829-5833) | every C method that calls out |

---

## 3. SDK-forced residue (and engine-Python callouts) in Tracks 1-2

**Calls into SDK Python (SDK-forced):**

| Site | file:line | Python held | Notes |
|---|---|---|---|
| Synchronous event posts into SDK handlers: SetName (ET_NAME_CHANGE), SetHailable (ET_HAILABLE_CHANGE, swallowed), SetScannable (ET_SCANNABLE_CHANGE), SetTarget (ET_TARGET_WAS_CHANGED, unguarded), `_post_in_system_warp` (ET_IN_SYSTEM_WARP), `broadcast_membership`, `_post_changed`, `broadcast_object_deleted`, `fire_ai_done` | objects.py:248-252, 311-315, 340-344, ships.py:2032-2037, 1114-1120, objects.py:1497-1506, 1342-1350, 1684-1693, ai_driver.py:517-522 | the event object (a Python TGEvent) | re-entrancy: handlers run INSIDE the C method; SetTarget writes state before posting so a re-entrant SetTarget sees it (ships.py:2008-2013) |
| `RunDeathScript` | ships.py:2158-2172 | `__dict__["_death_script"]` string -> `events._resolve_handler` (imports module) | swallow |
| `_retire_ai_tree` / SetAI / ClearAI | ships.py:343-396 | the AI root (SDK-built tree), `_ai_keep` | `release_tree` runs SDK `__del__` teardown now |
| `ShipClass.ProcessEvent` chain | ships.py:1266-1291 | the event's `_chain_passed` attribute | instance handlers first, alert step only if the chain passes |
| `_resolve_torpedo_ammo` | ships.py:2233-2245 | `__import__(script_name)`; `mod.GetName/GetLaunchSpeed/GetPowerCost` | projectile modules (SDK/mod) |
| `ObjectGroup_FromModule` | objects.py:1628-1634 | `importlib.import_module(module_name)` attr | mission module global |
| `RandomOrientation` | objects.py:486-488 | `App.g_kSystemWrapper.GetRandomNumber` | becomes the C RNG (§6) |
| `GetRandomPointOnModel` | objects.py:430-432 | module `random` / `presentation_rng` | §6: shared stream joins the C RNG; presentation stays P |
| `SetScript` -> `articulation.leaf_for` | ships.py:1955-1958 | imports the ship script (GetShipStats) | Track 6 |
| `ObjectGroupWithInfo.__getitem__/__setitem__/__delitem__` | objects.py:1543-1556 | class attributes FixApp may assign | shape constraint only |
| `IsPlayerShip` | ships.py:1198-1206 | `App.Game_GetCurrentGame().GetPlayer()` | native player handle exists (game.py:399-402) |
| `SetTarget` headless fallback | ships.py:1987-2002 | `STTargetMenu_GetTargetMenu()` rows (UI objects) | **a decision**: keep as a callout or drop (only reached with no containing set) |

**Calls into engine Python that does not move in phase 2 (not SDK-forced; plan must choose
"callout" vs "keep a Python method on the shadow"):** `registry_texture.queue_replace`
(objects.py:379), `visible_damage.queue_body_volume/clear_for/queue_world_hole` (:1135, :1178,
:1160), `glow_maps.disable_object` (:1142), `collision_state.*` (:1107-1123),
`object_lifetime.register` (:1029), `contact_refresh.mark_dirty` (:1046),
`ship_lifecycle.publish_destroyed` (:1055, Python subscriber fan-out),
`render_instances.instance_for` + `renderer.instance_surface_points` + `frames.shifted`
(:437-452), `placement._waypoint_registry` (:574-585), `set_index.on_delete_me` /
`on_target_changed` (thin `_h.` forwarders), `warp_flight.*` (Track 6), `combat.apply_hit`
(Track 4), `native_combat.damage_system` / `write_condition` (Track 4),
`ObjectEmitter(prop)` (object_emitter.py, SetupProperties pass 6), `AttachObject`'s
`ProximityCheck._anchor` write (objects.py:604-606).

---

## 4. Outside readers / writers of the family's internals [meas: `outside.py` + grep, verified by context]

### 4.1 Motion fields of ShipClass (all Track 6 "pulled in" code)
| Field | Writers / readers outside ships.py |
|---|---|
| `_current_speed` | host_loop.py `_PlayerControl` 2380-2859 (2566, 2779, 2859 write the player's); dash.py:512,561,574; warp_flight.py:303-312; subsystems.py:2134 (dewarp `_hold_ship`); ui/weapons_display_panel.py:218 (reads the control's own) |
| `_current_angular_velocity` | host_loop.py:2502-2503, 2563-2569, 2594; subsystems.py:2135; collisions.py:269 (read) |
| `_drift_velocity` | host_loop.py:2384-2786 (the control's OWN attribute, not the ship's) [code] |
| `_motion_vel` | ship_motion.py:206, 241; warp.py:864-865; host_loop.py:2314-2315, 2587 |
| `_acceleration` | ship_motion.py:243-255 (helm law) |
| `_speed_setpoint`, `_target_angular_velocity_setpoint` | dash.py:287-288, 338-339; host_loop.py:2599-2600; ui/ai_inspector_model.py:495 (read) |
| `_insystem_warp_transit` | dash.py:450, 493, 568; warp_flight.py:333; host_loop.py:2604, 2697; systems/handoff.py:101 |
| `_warp_consumed` | warp_flight.py:319, 363, 483 |
| `_publish_velocity()` | 24 call sites (§1.3) |
| `_end_in_system_warp()` / `begin_warp_flight()` | dash.py:36, 494, 533, 569; warp_flight.py:314, 362, 482; host_loop.py:2605 |
| `_turn_goal_owns_setpoint` | native_combat.py:2713, 3343 (descriptor side effects) |

### 4.2 Other ShipClass / ObjectClass internals read or written outside the family
| Attr / helper | Sites |
|---|---|
| `_shield_hull_box` | host_loop.py:6094 (write at realize), combat.py:319-331 (read) |
| `_articulation_poses/_transitions/_leaf` | articulation.py:50-674 (writes :342-343, :380), pose_sink.py:3, host_loop.py:9880, 9955, ui/ship_property_viewer_panel.py:758, 1209, ui/glow_region_overlay.py:268 |
| `_nebula_sensor_saved/_base` | nebula_runtime.py:172-199 (writes) |
| `_ai` | ai_teardown.py:31-35 (read + `= None`) |
| `_ai_next_walk_due` | ui/ai_inspector_model.py:613 |
| `_power/_shield/_cloaking/_repair_subsystem`, `_powered_consumers` | native_subsystems.py:380-384 (getattr) |
| `_hull` | rocks/rock.py:159 (direct write) |
| `_parts_detached`, `_part_damage` (EXTRA attrs stashed on ships) | part_severance.py:236, 248; read native_combat, native_render_feed |
| other extra per-object attrs in `__dict__` | glow_maps.py:58 (`_ATTR` epoch), dash.py:277, 333, 650 (`_dash`, `_arrival_turn`), rocks/promotion.py:156 (`_field_key`), planet.py:192, 207 (`_sun_warned`, `_flare_warned`, `_flare_texture`) — need the shadow's `__dict__` (spec §5.1 keeps it) |
| `_nslot` (the mirror handle) | glow_maps.py:41, hull_bounds.py, native_subsystems.py, nebula_runtime.py, collision_state.py:5-53 (keys state by it) |
| `_xform` | collisions.py:1091-1092, contact_index.py:98, planet.py:552, 652, projectiles.py:498, host_loop.py:6234, 6514, native proximity_pass.cc:91, getters_store.cc:49, host_bindings.cc:6577, 8096 |
| `_containing_set` | sets.py:260-263, 409-410 (the doors write it); warp.py:1174; ui/sensors_panel.py:106; debris_chunk.py:220 (chunk's own); native countdown_walks.cc:82, damage_queues.cc:238, rock_ghosts.cc:60, host_bindings.cc:24932 |
| `_delete_me` (`__dict__` truth) | set_index.py:183-193; ai.py:1797; host_loop.py:7370; quickbattle/sim_restore.py:216, 450 |
| `_deleted` | warp.py:1172; effect_drain.cc:98 |
| `_obj_id` | actions.py:723, ai.py:160, camera_modes.py:75, 96, target_menu.py:39, host_loop.py:4405, 4714; native event_bus.cc:50, ai_ids.cc:67 |
| `_target` (ship's) | set_index.py:227-228; native death_walk.cc:242, host_bindings.cc:8958, 16193-16206; K1/K2 writes (k1_fire_control.cc:383-390, k2_beams.cc:337) |
| `_species` | target_menu.py / ui hits are their OWN attrs [code: target_menu.py:88, mods_screen_panel.py:56] — not ship reads |
| `ObjectGroup._live` | ai_teardown.py:262; c_getters.py:663; host_loop.py:4459, 7501 |
| `ObjectGroup._names` | save_load.py:269-272 |
| `ids._registry` | actions.py:724; warp.py:1230; core/mission_change.py:277, 295; host_loop.py:4394-4406, 4715 |
| `ids.unregister` | tg_ui/eng_power.py:98, 103; host_loop.py:4407, 4716 |
| `GetBaseRadius` (engine surface) | hull_bounds.py:364; native_combat.py:10621; dev_missions/combat_stress.py:238, 298; felix_destroy.py:88; host_loop.py:6132, 6809, 6814, 8104, 8274, 8279; systems/apply_map.py:195; ui/phaser_overlay.py:184-186; ui/spv_decals_pane.py:321 |
| `IsImmobile` | collisions.py:252; rocks/death.py:113 |
| tools/ | tools/bench/owned_read_bench.py:95, 303-340 (`_radius`, `_scale`, `_hull`, `_shield_hull_box`, `_target`) |

### 4.3 Engine Python (non-family) importing family helpers [code]
objects.py helpers: manual_aim.py:150 (`target_reads_dead`); death_check.py:53-89
(`_is_critical`, `_begin_death`, `_is_targetable`, `_route_zero_crossing`);
subsystems.py:2756 (`_is_targetable`); `_ObjectNodeRef`: compat/fx_api/NanoFX_ScriptActions.py:152,
particles.py:239, projectiles.py:331, audio/attached_sources.py:22; `_point_copy`:
projectiles.py:28.

---

## 5. Tests

Counts [meas: grep over `tests/`]:
- 162 test files read a family-or-sibling private attribute through `__dict__[...]`/`.get`/`.pop`
  (the regex covers ObjectClass/ShipClass/subsystem-shared names, so the count includes
  Track 3/4 files). Top: test_native_deferred_frees.py (29), test_stage4b_row_getters.py (24),
  test_native_part_slots.py (23), test_effect_queue.py (21), test_native_row_tokens.py (16),
  test_native_motion_publish.py (14), test_native_fast_push.py (14), test_articulation_inputs_pushed.py
  (10), test_stage4b_death_family.py (9), test_set_index.py (9).
- 20 files `monkeypatch.setattr` a family class (list:
  scratchpad `p2-recon/r1/patch_files.txt`); patched names: `ShipClass.GetRadius` ×4,
  `ObjectClass.GetRadius` ×3, `ShipClass.GetWorldRotation` ×2, `GetVelocityTG` ×2,
  `GetWorldLocation`, `GetTarget`, `GetPredictedPosition`, `GetAI`, `_target_subsystem`,
  **`_steer_turn_goal`** (test_native_motion_kernel.py:487-494), `_stationary`,
  `RockClass.GetRadius`, **`ObjectGroup.broadcast_membership`** + `_live`
  (test_object_group_membership_events.py; test_set_doors_differential.py:244),
  `DamageableObject.EnableCollisionsWith`, `DamageableObject.DamageSystem`.
  Plus direct class assignment: test_engine_class_guard.py:38-230, test_native_near_objects.py:324, 609
  (`ObjectClass._radius = Seven()`: replaces the DESCRIPTOR).
- 23 files do `__class__ =` (10 of them `= RockClass`: test_hull_hit_smoke.py:179,
  test_native_avoid_scan.py:90, 477, test_ai_due_time_walking.py:240, test_beam_blockers.py:217,
  test_native_near_objects.py:179, test_stage4d_warp_state_step.py:611,
  test_native_motion_driver.py:508, 764, test_set_index.py:1057-1596 (both directions),
  test_set_doors_differential.py:677, test_ai_walk_vectors.py:1135, helpers/hit_present_corpus.py:180);
  17 call `native_combat.reclassify`; 30 files name `RockClass`.
- Turn API: 26 files (unit: test_turn_toward_{direction,location,orientation,difference}.py,
  test_turn_directions(_convergence).py, test_turn_goal_matches_original.py (stbc-oracle numbers),
  test_native_motion_{apply,kernel,driver,differential}.py, test_stage7c_control_fields.py;
  11 integration smoke files). `_steer_turn_goal`/`_turn_rotation` named by
  test_native_motion_{apply,kernel,differential}.py, test_owned_container_inplace_guard.py,
  integration/test_maneuver_loop_smoke.py, **helpers/oracle_motion.py:192** (CALLS it).
- 15 files use `oracle_motion` (incl. golden_fight.py, motion_fight.py, motion_stage.py,
  test_golden_fights.py): all depend on the Python `ShipClass._steer_turn_goal` existing.
- `oracle_app_getters` (frozen getter bodies) used by 9 files; `oracle_target_dead` by 3;
  `oracle_slot_getters` 1.
- 78 files call `SetupProperties()`; 103 call `.SetTarget(`; 45 build `ObjectGroup()` or name
  `broadcast_membership`; 16 name `forget_deleted*` / `broadcast_object_deleted` / `release_ids`.
- 148 files mention row-less / `forget_row` (helpers/rowless.py): the "row-less ship" double
  stops existing with native-first objects.

What breaks per kind:
| Test kind | Breaks when |
|---|---|
| `__dict__` reads of owned fields (`"_x" not in ship.__dict__`, `__dict__["_nslot"]`) | the row token / `_nslot` / ROW_TOKEN go (Track 7, but the family files go in 1-2) |
| patches of a C-descriptor getter (`ShipClass.GetRadius`) | still work for Python callers; any test asserting a NATIVE caller sees the patch breaks (programme §3.2: engine C never goes through the class attr) |
| patches of Python bodies (`_steer_turn_goal`, `broadcast_membership`, `DamageSystem`) | the body is C: the patch target disappears |
| `ObjectClass._radius = Seven()` (descriptor replacement) | no descriptor exists |
| `__class__ = RockClass` / reclassify | RockClass removed; needs a "set rock flag" test seam (or `SetGenus(GENUS_ASTEROID)` + SetupProperties) |
| oracle_motion / golden fights | lose `_steer_turn_goal` unless the oracle carries a frozen copy (§5.5's `ship_motion.py -> tests/helpers` ruling must take the steer helpers with it) |
| set_doors / ai_walk vectors | their op generators perform `__class__` swaps (incl. rock -> ship) |

---

## 6. Recording plan input

**Existing recorded contracts that pin this track:**
| Fixture | Pins |
|---|---|
| `set_doors_vectors.json.gz` (test_set_doors_differential.py) | doors' effects incl. `_containing_set`, names, class lists, rock lists, ship targets/target counts, SetDeleteMe flags, **rock reclassification ops** |
| `tick_queue_vectors.json` (test_tick_queue_vectors.py; tick_queue_diff.py:13-52) | ObjectGroup `_mark_changed` posts (incl. RemoveName of an absent name), ShipClass alert posts and `SetAlertLevel` calls; cannot be re-recorded (oracle deleted) |
| `death_schedule_vectors.json.gz` | SetDead, SetTarget, SetTargetSubsystem, DestroySystem, splash, AddDamage callbacks in death order |
| `subsystem_match_vectors.json.gz` | per stock ship class (sdk_ai_world) the slot sequences `StartGetSubsystemMatch(CT_*)` — a partial pin of SetupProperties' resulting slots |
| `frames_table_vectors.json` | `SetName` effects on frames |
| `step_scan_vectors.json.gz` | rocks (RockClass_Create) in the step scan |
| `ai_walk_vectors/`, `ai_edge_vectors.json.gz` | SetAI/AI tree (Track 5), include a reclassify-mid-set scene (test_ai_walk_vectors.py:1120-1135) |
| `contact_refresh_vectors.json.gz` | dying edges indirectly |
| golden A/B scenes (tests/helpers/golden_fight.py:699-718; `tools/golden_ab.py`, base vs HEAD, no file) | motion_branches, k1_*, posed_fight, tractor_modes, host_frames: the turn API + SetTarget in fights |
| test_turn_goal_matches_original.py | stbc-oracle turnto numbers (tolerance, not bit-exact) |

**No recorded contract yet (Task 0 candidates, R-pattern):**
1. **Turn/speed API vectors**: seeded call streams of SetSpeed / SetImpulse (with derated IES:
   damaged pods, power slider 0..1.25, engines off) / TurnTowardLocation / Direction /
   Orientation / Difference / TurnDirectionsToDirections (2- and 4-arg, zero secondaries,
   collinear, about-face, ~90° roll-degenerate) / SetTargetAngularVelocityDirect / Fraction /
   CompleteStop / SetVelocity on ships at varied poses: per call the return value (ETA hex or
   None) and the owned state after (`_turn_goal` floats, setpoint, fraction, owns flag,
   `_speed_setpoint`, `_motion_vel`, `_drift_velocity`). This is what lets the Python steer be
   deleted from `ships.py` (and is independent of the motion differential).
2. **Object setter/event vectors**: an op stream over object kinds (ship, planet, placement,
   menu, character, group) of SetName (first name, rename, same name), SetHailable,
   SetScannable, SetTargetable, SetDeleteMe, SetLifeTime (finite/unset/bad), SetDying,
   SetDead (edge), SetSplashDamage (bad types), SetRadius/SetScale/SetHidden, SetDisplayName
   (TGString): per op the event posts (type, src, dest, bool) in order, the getters after,
   the native flags pushed (delete_me, contact dirty marks, lifetime registry, lifecycle fan-out).
3. **SetTarget vectors**: string vs object vs None, unresolvable name, no containing set
   (target-menu fallback), same target re-set (no event), a handler that re-targets and one
   that raises; per call the event order, `set_index` target counts, manual offset cleared.
4. **Ship build vectors** (largest gap): per stock ship class and the SDK asteroid/genus-3
   hardpoints, after `ShipClass_Create` + `LoadPropertySet` + `SetupProperties` (+ a re-run
   for idempotence): every App getter of the ship and of every subsystem in the tree (names,
   max condition, targetable, power, disabled %, repair complexity, radius, sensor range,
   probes, shield maxima/charge rates, weapon charge fields, tube MaxReady/slots, ammo types
   with name/launch speed/power cost/max/script, object emitters, alert-level effects,
   rock-ness). subsystem_match vectors cover only the slot sequences.
5. **ObjectGroup membership/deletion vectors**: broadcast_membership and
   broadcast_object_deleted / forget_deleted_all / forget_deleted_with_sets over scripted
   groups and sets (which groups receive which event, in what order, ids released). NOTE
   (trap below): today's delivery order iterates a `WeakSet` (address-hashed); record with a
   single watching group per name, or fix the order first.
6. **AI attach vectors**: SetAI/ClearAI(0/1)/SetAI(graft) on ships and rocks: ET_AI_DONE posts,
   ET_IN_SYSTEM_WARP false posts, release vs spare (Track 5 shares).
7. **GetRandomPointOnModel / RandomOrientation**: re-recorded with the C RNG anyway (§6);
   record the draw count per call so the C port consumes the same number of draws.

---

## 7. Risks and ordering

**Must move together**
- ObjectClass + PhysicsObjectClass + DamageableObject + TGObject id assignment + the row
  token/transform slot (objects.py:151-169): the native object is created first, so
  `native_combat.register/_register_row/new_row_token` stop being called for Objects in the
  same change. The 15 Object-family descriptors are read by C through `FieldRef`
  (getters_rows.cc, countdown_walks.cc, damage_queues.cc, rock_ghosts.cc, getters_rosters.cc)
  and by kernels through the row: those readers switch in the same change.
- ShipClass's motion fields and kernel M: kernel M writes them in the row; when Ship members
  replace the row, kernel M's commit and every Python writer (§4.1, all Track 6 code) move
  together, or Track 6's helm/dash/warp-flight writers need App/engine C entry points at
  Track 2. Cross-track: **Track 2 cannot delete `_current_speed`-style attributes while
  `_PlayerControl` (host_loop.py:2318-2860), dash.py, warp_flight.py, subsystems.py:2128-2135
  write them** (Track 6 is "after Tracks 4-6" in the checkpoints).
- SetupProperties needs native properties (Track 0), native subsystem/weapon constructors and
  members (Tracks 3-4: it writes `PhaserBank._max_charge`, `TorpedoTube._resize_slots()`,
  `CloakingSubsystem._transition_duration`, ammo types) and `maybe_become_rock` (Track 4).
  Ordering options: SetupProperties moves at the end of Track 4, or Track 2 keeps it as Python
  over App methods until then (an accessor-layer smell the spec's anti-goals warn against).
- `SetAlertLevel` / `StopFiringWeapons` / `GetWeaponSystemGroup` / `IsTryingToCloak` /
  `GetTargetOffsetTG` / `SetImpulse` / `_begin_turn_goal` call subsystem methods (Track 3-4):
  in C they call the subsystems' C functions directly (fine once 3-4 exist; until then a C
  method would call Python subsystem methods by attribute).

**Traps**
1. **Identity**: `id(obj)` is a key in ObjectRow.py_id (K3/K4 name objects back by it,
   mirror.h:739-741), `_release_attached_ids` (`id(o) in gone`, objects.py:1815-1836),
   `forget_deleted_with_sets` (`id(obj) in transit`, :1765); weakrefs: `_ObjectNodeRef`
   (objects.py:65), `ObjectGroup._live`/`_by_name` WeakSets, `ids._weak_registry`
   (`hold_weakly`). The canonical shadow must be weakref-able and returned for every C entry.
2. **`__class__` games**: rock swap (rock.py:98, 198) plus tests swapping back to ShipClass;
   `maybe_become_rock` only for `type(ship) is ShipClass`; RockClass's three overrides
   (SetAI ignore, ClearAI bare, SetAngularVelocity) become flag branches inside the Ship's C
   methods. `native_combat._k2_seen` class lists and R5 stock-identity flags
   (`_warp_hold_stock` compares RockClass's own SetAngularVelocity, rock.py:63) must be
   re-derived for a flag.
3. **Non-family subclasses writing base fields** (`_hidden`, `_targetable`, `_containing_set`;
   §0 item 5) and **MetaNebula's four owned descriptors on the Object row**
   (nebula.py:16-30): with "no Python accessor layer over native fields", these must be
   rewritten to App calls, or MetaNebula's fields move with Track 6's nebula work.
4. **Re-entrancy**: SetName/SetScannable/SetTarget/ET_IN_SYSTEM_WARP/ET_AI_DONE post into SDK
   handlers synchronously mid-method; a C method must hold no native pointer across the
   callout that a handler can invalidate (a handler can delete the ship: SetDeleteMe,
   DeleteObjectFromSet), and must not run inside `NoPythonScope` / a released compute
   (gil_guard.h). `SetHailable` swallows, `SetScannable`/`SetTarget` do not: keep both.
5. **Off-main writes**: owned descriptors queue off-main writes with read-your-writes
   (native_combat.py `_main_or_queue` :6331, `_queued_view`); `register` raises off main
   (:5836-5840); mod threads are real callers (test_stage1112_offmain_writers.py:1-25). Native
   App setters called from a mod thread need the same rule (queue, or raise like host-only
   bindings).
6. **Delivery order of ObjectGroup membership events** iterates `list(cls._live)` (a WeakSet:
   order by referent hash = address) [code: objects.py:1492; inf: default `__hash__`]. A native
   group registry will impose a stable order; that is an event-order change only when 2+
   groups watch the same name with order-sensitive handlers. Needs a ruling or a recorded
   single-group contract.
7. **ids counter**: Python `itertools.count` read from C (ai_ids.cc:195-216). A native-first
   factory must take the same next id in the same sequence (TGObject, TGCondition, TGEvent ids
   interleave).
8. **Python 3.11 float-sum order** in `_frame_rotation` (ships.py:20-24) is matched by
   `frame_rotation`'s explicit `0.0 + p0 + p1 + p2` (motion_step.cc:177-180); the C ETA path
   must reuse that code, not a new implementation.
9. **`ObjectClass.__init__` called twice** (mod class with two bases, objects.py:147-153) and
   **`GridClass` calls `ObjectClass.__init__(self)` explicitly** (App.py:394): the native part
   creation must be idempotent per instance.
10. **Objects built at import** (`characters._NULL_MENU`, characters.py:1796; App.py builds two
    objects, native_combat.py:5821-5826 `_pending_rows`): the native part must exist before
    `configure()`, or deferral survives.
11. **ShipClass.ProcessEvent overrides a C method** (`super().ProcessEvent`) and tags the
    Python event (`_chain_passed`): the alert step becomes the native "oldest handler" default;
    the event bus (event_bus.cc) owns `_chain_passed` semantics.
12. **`TurnTowardLocation` returns None, the others an ETA** (ships.py:932-959 vs 907-930,
    961-1002): keep exactly.
13. **SDK default flags differ by class**: ObjectClass `_hailable=False`, ShipClass True
    (ships.py:215), PlacementObject `_targetable=False` (placement.py:38): native defaults per
    kind, or the subclass constructor sets them through App calls.

**Cross-track dependencies**
- Track 0 (properties): SetupProperties, GetShipProperty, `DamageableObject._property_set`,
  `_install_ship_property` (rock.py:162-178).
- Track 3: slots, `_attach_subsystem`, SetAlertLevel, impulse derating, GetTargetOffsetTG.
- Track 4: AddDamage/DamageSystem/DestroySystem/write_condition/_begin_death/rocks;
  torpedo ammo types; SetupProperties' weapon children.
- Track 5: SetAI/ClearAI/_retire_ai_tree/`_ai_keep`, ET_AI_DONE.
- Track 6: InSystemWarp/WarpFlight/`_end_in_system_warp`/dash/_PlayerControl/articulation
  (`SetScript` leaf, `_articulation_*`), MetaNebula fields, nebula sensor pair.
- Track 7: `_nslot`/ROW_TOKEN readers (glow_maps, hull_bounds, native_subsystems,
  nebula_runtime, collision_state) and `combat_get_*/combat_set_*` (objects.py:1660).
