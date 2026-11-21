# R0 — Track 0 machinery, properties, RNG, recording infra (plan recon)

Worktree `.claude/worktrees/native-app-stage0`, branch `ws/native-objects` @ `dd64a3580`.
Labels: **[code]** read at file:line; **[meas]** a command I ran (scripts in
`scratchpad/p2-recon/r0/`, run with `PYTHONPATH=build/python:. .venv/bin/python`, read-only);
**[inf]** inferred. SDK paths relative to the SDK's `Build/scripts`.

---

## A. How a Python App object and its C++ row are tied today (what §5.1 replaces)

### A.1 The pieces, end to end

| Piece | Where | What it is / does |
|---|---|---|
| Handle layout | `native/src/combat/include/dauntless/combat/mirror.h:28-55` | int64 = `index \| gen<<32 \| kind<<60`; **kind is 3 bits, all 8 used** (`Object, Subsystem, Property, Set, Profile, Ammo, AiNode, Condition`, :46-54). A 9th kind needs make_handle/kind_of/find + every `&7` in mirror.cc + rowobj's decoding changed together (:38-45) [code] |
| Row structs | `mirror.h:737 ObjectRow` (≈100 members), `:832 SubsystemRow` (≈125), `:960 PropertyRow`, `:981 AmmoRow`, `:990 AiNodeRow`, `:1030 ConditionRow`, `:1038 SetRow` | omnibus structs; fields addressed by `enum class Field` (`mirror.h:63`) through `field_name/field_kind/field_type` (:620-622). Field table in `native/src/combat/src/mirror.cc:14 FieldInfo`, counts per kind [meas, grep]: Object 88, Subsystem 149, AiNode 51, Property 18, Set 9, Condition 7, Ammo 5, Profile 2 |
| `class Mirror` | `mirror.h:1187-1430` | `register_row/unregister_row/clear`, `set_f/set_i/set_ref/set_ids/set_fv/set_floats/set_float_at/set_spheres`, `property(h)` (`mirror.cc:1915`), `checked/find/alloc/release` templates |
| Registration (Python) | `engine/appc/native_combat.py:5809 register(obj, kind)` → `:5861 _register_row` → `_h.combat_register(kind, xi, xg, obj_id, id(obj))` (Object) / `combat_register(kind)` | refuses off-main (:5836), refuses a class hiding a mirrored field (`_hidden_fields`, :5507/:5538) except Torpedo (`_is_torpedo_class`, :5993 → row-less by design), defers before configure (`_defer`, :5931; `_pending_rows`, `_register_pending` :5947, `_push_pending` :5971), else `_push_all` (:7871) |
| Call sites of register [code] | `objects.py:158` ("Object", inside `ObjectClass.__init__`), `subsystems.py:440` ("Subsystem"), `weapon_subsystems.py:1555` ("Ammo"), `sets.py:170` ("Set"), `ai.py:82` (fallback `_init_by_assignment` path), C init `_h.ai_node_init` (`ai.py:558`) / `_h.condition_init` (`ai.py:144`) via `native/src/host/ai_row_init.cc` + `RowPlan` (`native_combat.py:5548-5654`); **Property rows are lazy**: registered when a subsystem's `_property` (`subsystems.py:377 OwnedRef("Property", lazy=True, part_key=True)`) is written (`native_combat.py:2134`, also `:3850` NativeRefField) |
| Row token | `native_combat.py:158 ROW_TOKEN = "_nrow"`; C type `rowtok::Token` `host_bindings.cc:9497-9670` (`_dauntless_host.RowToken`, **not GC-tracked**, no tp_new, not picklable; fields `h, xi, xg`; dealloc records a `PendingFree` with no Python, :9545); made by `combat_row_token` (`host_bindings.cc:23542`) / `new_row_token` (`native_combat.py:5901`) | `ObjectClass.__init__` makes it with the transform slot before the row exists (`objects.py:146-151`); the row handle is set into it later (`tok.handle = h`, `native_combat.py:5889`) |
| `_nslot` | instance `__dict__["_nslot"]` = row handle int (`native_combat.py:5893`) | THE handle every reader uses: native readers via `app_rows.h:27 nslot_name()` / `k0_handle` (`host_bindings.cc` 49 refs, `getters_owned.cc` 9, `aitree.cc` 7, `countdown_walks.cc` 6, `ai_mutators.cc` 5, ... [meas, grep -c]); Python readers outside native_combat: `set_index.py`, `nebula_runtime.py`, `native_subsystems.py`, `native_motion.py:251`, `collision_state.py`, `subsystems.py`, `radiation.py`, `hull_bounds.py`, `glow_maps.py`, `defensive_cloak.py`, `ai.py` [meas, grep] |
| Row object table | `native/src/host/combat_write_apply.h:71-156 namespace rowobj` | per-kind vectors of `{handle, seq, weakref}`; `bind` (`combat_row_bind`, `host_bindings.cc:23568`), `get/borrowed` (`combat_row_object`, METH_O, `host_bindings.cc:9684`), `forget` (drain's `combat_unregister`), `clear` (`combat_rows_clear`); Python `row_object(h)` / `row_objects()` (`native_combat.py:161,169`) |
| Deferred frees | `rowtok::State` (`host_bindings.cc:9500-9534`) + `native_combat.py:6107-6560`: `defer_free` :6175, `drain(boundary)` :6443, `_apply_batch` :6407, `_apply_free` :6427 (frees store slot + `combat_unregister`, part caches), `_discard_pending_rows` :6526 | frees applied only at drain points (kernel sessions closed); drain also runs `transform_offmain_drain`, `set_index_offmain_drain`, `proximity_offmain_drain` (:6476-6478) |
| Off-main queue | `_pending_pushes` deque, `_queue_push` :6199, `_queue_owned` :6240, `_main_or_queue` decorator :6331 (18 uses [meas grep]), read-your-writes overlay `_owned_pending` / `_queued_view` :6233-6322 + C flag `owned_descr::set_pending_both` (`owned_descr.h:33-40`) | a write from a non-main thread (an SDK `__del__`, a weakref callback) is replayed at the drain |
| Owned descriptors | `native_combat.py:1104 NativeField`, `:1287 OwnedField(NativeField, _h.OwnedDescr)`, kinds :1459-5545; C read base `native/src/host/owned_descr.cc` (753 lines; `OwnedDescr.__get__` in C for scalar/point/ref/aggregate shapes, else Python `_get_slow`) | **240 class-attribute fields** [meas, AST over engine/]: subsystems.py 87, weapon_subsystems.py 51, ships.py 39, ai.py 32, objects.py 15, projectiles.py 12, nebula.py 4; per kind: OwnedScalar 127, OwnedRef 13, OwnedMountRef 12, OwnedPoint 9, OwnedTorpFloat 7, ... 48 kinds in use. **Properties: 0 descriptor fields** (all plain `__dict__`) |
| Generic bindings | `combat_set_f/_i/_ref/_ids/_fv/_floats/_id_lists/_spheres` (`host_bindings.cc:23648-23732`), `combat_get_scalar/_ref/_offset/_point` (`host_bindings.cc:5509,5551,5583,6334`), `combat_get_floats/_ids/_vec/_spheres` (`owned_descr.cc:605-702`), `combat_push_scalar` (`host_bindings.cc:5446`) | 23 of the 237 `_REQUIRED_BINDINGS` are `combat_get_/set_/push_*` [meas, AST]; 182 distinct `_h.` names in native_combat.py [meas]. Callers outside native_combat: `engine/core/tracked_instances.py:103,169,263` and `engine/appc/objects.py:1660` (`combat_set_i(h, _fid("obj_iid"/"obj_deleted"), …)`), `sensor_detection.py:226` (`combat_set_latched`) [code] |
| Lifecycle | `configure()` :502, `_go_live` :522, `reset()` :666, `forget_rows()` :6003 (test isolation: `hand_back_owned` every row, pop `_nslot`, `combat_rows_clear`, profile/part caches), `_unconfigure` :653 (test-only) | per-test: `tests/conftest.py:1113-1135` runs `native_combat.reset()`, `forget_rows()`, `_h.combat_clear()`, then configure again |

### A.2 Existing native "object/handle" types (is there a PyTypeObject today?)

| Type | File | Shape | Relevance |
|---|---|---|---|
| `RowToken` | `host_bindings.cc:9497-9670` | PyTypeObject, not GC, `{h, xi, xg}`; lives in `__dict__["_nrow"]` | the only per-object native Python object today; its dealloc = the object's death hook. **Spec §5.1's "shadow owns native" is this token generalised** [inf] |
| `OwnedDescr` | `owned_descr.cc` | descriptor BASE type (`tp_descr_get` in C); heap subclasses inherit the C slot (`owned_descr.cc:9-15`) | precedent for "C slot inherited by a Python heap subclass" |
| `InstanceId` | `native/src/host/instance_id_type.h` | immutable VALUE type with C `tp_hash/tp_richcompare` | value, not an object handle |
| DebrisChunk record | `native/src/host/debris_chunks.h:1-80` | native RECORD keyed `_ckey` in the chunk's `__dict__`; the native table holds the Python object **strongly** (record owns shadow, the reverse of §5.1); getters are C method descriptors (`c_getters._debris_chunks()` :824, kFixed `method_getters.cc` DebrisChunk rows); after release the record's last values go into `_crow`, a **PyCapsule** (`debris_chunks.cc:252`) | closest existing "native-first object with thin Python class" precedent; its ownership direction must flip for §5.1 |
| Launch module held natively | `native_combat.py:7619-7630` → `_h.combat_set_launch_module(h, mod)` (released by `combat_unregister`'s `k1_launch_module_release`, comment `native_combat.py:6089-6093`) | a native row holding a **strong Python reference** (the projectile module) | precedent for a native-side Python-object slot (not GC-visible) |
| `OwnedKept*` keeps | `native_combat.py:3363-3650` | the Python object stays in `__dict__["<name>_keep"]`; the row holds presence + `id()` | precedent for a GC-visible Python-object slot |

**What §5.1 needs and does not exist [inf]:** no PyTypeObject carries a C++ object pointer for an
App object; no capsule/handle carries one either (handles are ints found via `__dict__`). The
minimal new type is either (a) a `RowToken`-like non-GC token in `__dict__` whose dealloc frees the
C++ object (today's lifetime rule, no layout change), or (b) a C BASE type for `TGObject` /
`TGModelProperty` with a `this` pointer field (heap subclasses keep `__dict__`, `__weakref__`,
`isinstance`, class-attr assignment). Every engine App class derives `TGObject`
(`engine/core/ids.py:293`; only multi-base classes: `ai.py:1253 ConditionalAI(ArtificialIntelligence,
TGConditionHandler)`, `weapon_subsystems.py:2357/2462/2615` mixins — all one layout) [code], so (b)
is layout-feasible; `TGModelProperty` (`properties.py:8`) is a plain class, NOT a TGObject (BC's
derives TGObject: `app_surface_generated.py:2348`), so properties would need the base too.
Traps for (b): pickling (`ai.py:153,591 __reduce_ex__`), `__class__` assignment (RockClass,
leaving), `copy.copy` (token hazard, `native_combat.py:51-58`).

### A.3 Lifetime facts the design must keep

- **TGObject is strongly registered** at construction: `ids.py:301-303` puts every TGObject in
  `_registry` (strong dict) until `ids.unregister` (`ids.py:39`). So "lives as long as Python
  holds it" = until unregistered/deleted for most objects [code].
- Properties are per-CreateShip: `loadspacehelper.py:90-94` does `ClearLocalTemplates()`,
  `reload(mod)`, `mod.LoadPropertySet(pPropertySet)`, `pShip.SetupProperties()` [code, SDK]. A
  template then lives while module globals, the manager dict (`properties.py:1171-1182`), a
  property set entry (`:1254-1261`) or a subsystem's `_property_keep` hold it [code].
- **Owning edges must stay Python references** under "shadow owns native": a native container
  that should keep an object alive (manager templates, property set entries, a subsystem's
  `_property`) cannot do it with a handle; today they are Python dicts/lists or `_keep` entries
  [inf]. hardpoint_overrides' `BlinkingLightProperty_Create` locals (`hardpoint_overrides.py:28-38`)
  are held ONLY by the manager [code].
- Off-main: register raises off the main thread (`native_combat.py:5836`); token deallocs record
  on any thread (`host_bindings.cc:9521-9531`); `compute_depth` tripwire refuses row-table growth
  during a released compute (comment `native_combat.py:5826-5829`).

---

## B. The C method descriptor machinery (c_getters + method_getters)

| Item | Where | Fact |
|---|---|---|
| Table file | `engine/appc/c_getters.py` (1,052 lines) | `_table()` :62 slot getters, `_global_calls()` :118, `_fixed()` :129 (+ `_row_getters` :225, `_death_getters` :291, `_node_getters` :314, `_ai_condition_getters` :338, `_child_getters` :353, `_match_getters` :376, `_condition_getters` :418, `_computed_getters` :460, `_event_bus` :479, `_time_slice` :606, `_event_tables` :682, `_timers` :761, `_debris_chunks` :824, `_particles` :863, `_set_getters` :202, `_torpedo_getters` :180) |
| Counts | [meas] | **slot 15, global 1, fixed 120 = 136**; per class: AnimTSParticleController 22, ObjectClass 12, ShipClass 11, TGEventManager 10, DebrisChunk 10, TGEventHandlerObject 9, TimeSliceProcess 7, ShipSubsystem 6, TGTimer 6, ... ; `kFixed` has 128 rows incl. ~10 `_test_*` [meas, awk] |
| Install | `c_getters.install(cls)` :967, called by each defining module right after the class body; `install_all()` :1019 only VERIFIES (via `_h.method_getter_target`, `method_getters.cc:919`) and records `INSTALLED` | ordinary assignable class attribute; a subclass's own method wins; `del Class.M` → MRO decides (docstring :39-47) |
| Slot getter | `method_getters.cc:174 install_slot_getter` | `PyDescr_NewMethod` METH_NOARGS, one of **kPool=256** template trampolines (`:102`) because METH_NOARGS can't carry data; result = `PyObject_GetAttr(self, attr)` with a proven dict shortcut |
| Global call | `method_getters.cc:356 install_global_call` | `return <global>.<call>()` looked up at call time; **kCallPool=16** (`:300`) |
| Fixed getter | `method_getters.cc:524-699 kFixed[]` + `:702 install_fixed_getter` | `{id, PyCFunction, flags}`; flags METH_NOARGS / METH_O / `METH_FASTCALL\|METH_KEYWORDS` via `fast<F>()` cast (`:514`); **setters/actions with arguments already exist this way** (`TGTimer.SetDelay` METH_O, `AnimTSParticleController.SetEmitVelocity` METH_O, `SetTextureCells` FASTCALL, `DebrisChunk.SetTranslateXYZ` FASTCALL, `TGTimerManager.AddTimer`, `TimeSliceProcessManager.tick`) [code] |
| Per-install cost | `struct Def` `getters_internal.h:70` (name, doc, PyMethodDef, fixed_id) in `defs()` vector, never freed | one heap Def + one descriptor per (class, method) |
| FP rule | `method_getters.h:62-63` | `method_getters.cc` builds with `-ffp-contract=off` (Python rounding) |
| Property-specific C | `c_getters.register_property_template` :941 → `condition_register_property` (`getters_rows.cc:706`) | ShipSubsystem.GetMaxCondition's C body reads `prop._data.get(("MaxCondition", ()))` while the property type resolves `__getattr__`/`_field_value` to TGModelProperty's own (`getters_rows.cc:541-700`) |

**What generalising costs [inf from the above]:** the mechanism (`install_fixed_getter`) already
installs any C function with any calling convention as an ordinary class attribute. Missing: (1) a
DECLARATION source generating both halves (today `c_getters.py` rows and the `kFixed` C array are
hand-kept twins, checked only by `install_all`); (2) per-method C bodies + argument coercion
matching today's Python (`float(v)`, `int(v)`, `1 if value else 0`, TypeError text); (3) a name
→ C function registry that is not one hand-written array (generated `.inc`). The slot/call
trampoline pools are irrelevant to fixed functions.

**Surface source:** `engine/appc/app_surface_generated.py` (GENERATED by `tools/gen_app_surface.py`
from `tools/probes/results/ghidra_export/stbc_methods.csv` (36,539 rows; columns `c_symbol,
python_class, method, owning_class, binding_kind`) + `stbc_classes.csv`). `SURFACE[cls] =
(direct_bases, introduced_names)`, `surface_of(cls)` = inherited union. **Names only — no
signatures, arity or return types.** The CSV carries the Appc `c_symbol` (e.g.
`EffectController_AddAlphaKey`), usable as a generated C function name. Signatures exist only in
`tools/probes/results/q13d_signatures.txt` [meas, ls/grep; not read in full] and the SDK `App.py`.
Consumers: `engine/core/app_surface.py` (stub install; `install` :224, `install_root` :265,
`verify` :314), tests `test_app_surface_generated.py`, `test_app_surface_install.py`,
`test_stage4d_no_catch_all.py`. A generated method table must coexist with app_surface's stub
install (stubs fill names nothing real implements; a C descriptor counts as real) [code
`app_surface.py:1-50`].

---

## C. Properties (the Track 0 proof family)

### C.1 Inventory [code, `engine/appc/properties.py`, 1,280 lines]

29 classes, all reached from `App.py:292-330` imports; factories `*_Create(name)` = class call
(`:1095-1135`), casts `ObjectEmitterProperty_Cast` :1115, `_strict_cast` :1138-1153.
**153 test files construct property classes directly** (not via `_Create`) [meas, grep]; engine
code constructs only through `_Create` [meas]. So the native part must be made by `__init__`.

| Class (line) | BC base | `__init__` fields (plain `__dict__`) | Python bodies beyond trivial get/set |
|---|---|---|---|
| `TGModelProperty` :8 | TGObject (ours: plain class) | `_name, _data{}, _position=None, _physical_parent=None` :9-21 | `GetName` → `_TGString` :23; `SetName` + `bump_part_gen` :31; `SetPosition(*args)` 2 overloads :44; `GetPosition` copy :64; `SetPhysicalParent` + `bump_part_gen` :80; `_field_value` :90; **`__getattr__` catch-all** :94-129 (Set* stores `data[(field, _hashable_key(args[:-1]))]=args[-1]`, pushes on `_MIRRORED_FIELDS` :101-109, color tracker :112-122; Get* reads `_field_value`) |
| `PositionOrientationProperty` :208 | TGModelProperty | `_forward/_up/_right` | `SetOrientation(f,u,r)` :221 |
| `ObjectEmitterProperty` :236 | POP | `_emitted_type` | — |
| `EffectEmitterProperty` :263, Smoke :273, Spark :277, Explode :281 | POP | — | — |
| `BlinkingLightProperty` :285 | EffectEmitter | `_color,_radius,_period,_duration,_texture_name` | typed get/set :303-332 |
| `EngineGlowProperty` :336 | TGModelProperty | — | — |
| `SubsystemProperty` :340 | TGModelProperty | `_targetable=1, _position_2d, _icon_*` ×7 :341-375 | — |
| Hull :435, Power :439 | SubsystemProperty | — | — |
| `WeaponProperty` :443 | SubsystemProperty | `_direction,_up,_right,_damage_radius_factor,_groups` | `SetOrientation(f,u)` cross product :504; **`SetGroups` → `push_property`** :533 |
| `EnergyWeaponProperty` :545 | Weapon | ~16 floats + arcs | typed :587-660 |
| `PhaserProperty` :662 | EnergyWeapon | ~20 floats/ints, 4 colours, texture | `_coerce_color` :723 |
| `PulseWeaponProperty` :746, `TractorBeamProperty` :769 (subclasses PhaserProperty) | | `_cooldown_time,_module_name` | — |
| `TorpedoTubeProperty` :783 | Weapon | `_immediate_delay,_reload_delay,_max_ready` | — |
| `PoweredSubsystemProperty` :813 | Subsystem | — | — |
| `ShieldProperty` :817 | Powered | `_max_shields[6], _charge_per_second[6], _skin_shielding, _shield_glow_*` | per-face get/set :834-878 |
| Sensor :880, Repair :884 | Powered | — | — |
| `WeaponSystemProperty` :888 | Powered | `_torpedo_scripts{}, _firing_chains[], _aimed_weapon` | `SetTorpedoScript` → `push_slot0_launch` (slot 0) :934; **`SetFiringChainString` parser** :945-979 → `push_property`; `GetFiringChainString` → `_TGString` :981 |
| `TorpedoSystemProperty` :994 | WeaponSystem | `_num_ammo_types, _max_by_slot{}` | `GetMaxTorpedoes` None-for-undeclared :1024 |
| `ShipProperty` :1033 | TGModelProperty | — (all bag) | — |
| `EngineProperty` :1040, `ImpulseEngineProperty` :1055, `WarpEngineProperty` :1067, `CloakingSubsystemProperty` :1074 | | engine type / sound / cloak strength | — |
| `TGModelPropertyManager` :1164 | | `_local{}, _global{}` by name | Register/Find/Clear/Remove :1178-1210 (`GLOBAL_TEMPLATES=0, LOCAL_TEMPLATES=1` measured) |
| `_TGModelPropertyInstance` :1215, `_TGModelPropertyList` :1223 | | | SDK iteration protocol |
| `TGModelPropertySet` :1254 | | `_entries[(node, prop)]` | `GetPropertiesByType` resolves CT_* via `object_types.resolve_class` :1264 |
| `ArticulatedPartProperty` (`articulated_part.py:24`) | **ours** (not TGModelProperty) | rig data | Track 6 (articulation), not Track 0 [code] |

Global singleton `App.g_kModelPropertyManager = TGModelPropertyManager()` (`App.py:978`).
`ObjectClass._property_set = TGModelPropertySet()` (`objects.py:980`), `GetPropertySet` :1009.

### C.2 How stock hardpoints drive them [meas, `r0/setters.py` over SDK `ships/Hardpoints/*.py` + `GlobalPropertyTemplates.py`]

- Create counts: PositionOrientation 135, Phaser 135, Engine 104, Hull 70, Ship 56, TorpedoTube 54,
  WeaponSystem 52, Shield 49, Power 48, TractorBeam 41, Repair 36, Sensor 34, PulseWeapon 32,
  ImpulseEngine 29, WarpEngine 24, TorpedoSystem 18, ObjectEmitter 16, Cloaking 9, BlinkingLight 1.
- 18,061 setter calls, 321 distinct (class, setter): **173 typed (11,246 calls), 148 through the
  `__getattr__` bag (6,815 calls, 46 names)**. Bag names: SetMaxCondition/Critical/Primary/
  RepairComplexity/DisabledPercentage/Radius (735 each), SetDumbfire, SetWeaponID (262),
  SetNormalPowerPerSecond (251), SetPhaserTextureStart/End (135), SetWeaponSystemType, SetSingleFire
  (70), ShipProperty's 11 (Genus/Species/Mass/RotationalInertia/ShipName/ModelFilename/
  DamageResolution/Affiliation/Stationary/AIString/DeathExplosionSound), the 5 power values (48),
  SetTractorBeamWidth/TextureStart/TextureEnd (41), SetMaxRepairPoints/NumRepairTeams (36),
  SetBaseSensorRange (34), SetMaxProbes (33), the 4 impulse limits (29), SetGlowRegion* (≤6).
- **Every stock bag setter is a BC surface name** (139/139); the 9 that are not are
  `SetGlowRegion*` from `ships/Hardpoints/galaxy_dauntless_mods.py` — a Dauntless file in that SDK
  dir, not stock [meas].
- Example `galaxy.py` (1,490 lines): `X = App.TorpedoTubeProperty_Create("Forward Torpedo 1")`,
  ~20 setters incl. `SetPosition(x,y,z)`, `SetDirection(TGPoint3)`, then
  `App.g_kModelPropertyManager.RegisterLocalTemplate(X)`; `LoadPropertySet(pObj)` does
  `FindByName(name, LOCAL_TEMPLATES)` + `pObj.AddToSet("Scene Root", prop)` per template [code SDK].
- **The catch-all is load-bearing for OUR features beyond BC's surface** [meas, grep
  `hardpoint_overrides.py`]: indexed `SetGlowRegion{Shape 122, Radius 93, Extent 92, Axis 92,
  Position 38, Scale 29, Orientation 10}` and `SetLightEmitter{Kind, Position, Color, Intensity,
  Radius 29, Axis, Length 24, RadiusY, Up 20}`, read back by `read_indexed_setter_args`
  (`properties.py:157`) in `subsystem_glow.py:388-400` and `light_emitters.py:131-142`.

### C.3 hardpoint_overrides interaction [code]

`sdk_overrides.py:72-90`: after a stock `ships.Hardpoints.<leaf>` module executes,
`hardpoint_overrides.apply(leaf)` (`hardpoint_overrides.py:9-20`) runs `OVERRIDES[leaf](find)`,
`find = mgr.FindByName(name, LOCAL_TEMPLATES)`, then plain App setter calls on the found
templates (and new `BlinkingLightProperty_Create` + `RegisterLocalTemplate` +
`App.DauntlessAttachTemplate`); then `articulated_part.snapshot_for_leaf`,
`attach_templates.drain/record/wrap_load_property_set` (`attach_templates.py:42-55`, wraps the
module's `LoadPropertySet` to `AddToSet` the queued templates). File is GENERATED by the SPV
(`hardpoint_override_writer.py`; it reads `prop._name` at :143 and documents the `prop._data`
read-back quirk :11-13). 1,438 lines, straight-line setter calls: keeps working unchanged as long
as the setters (incl. the indexed bag) keep their names.

### C.4 Consumers of property state

| Consumer | Where | Reads | Cadence |
|---|---|---|---|
| `ShipClass.SetupProperties` | `ships.py:1518-~1900` | ~45 `prop.Get*()` (ShipProperty's 11, impulse 4, hull 7, sensor 2, shield per face, weapon-system type/SingleFire/AimedWeapon, power MaxCondition/Targetable/battery limits, cloak strength, torpedo pass 2 `GetNumAmmoTypes/GetMaxTorpedoes/GetTorpedoScript`), `isinstance(prop, XProperty)` dispatch, `sub.GetProperty() is prop` identity | per CreateShip (setup) |
| `ShipSubsystem.SetProperty` copy | `subsystems.py:589-724` | ~35 `hasattr(prop, "GetX")` + shape-checked reads (hasattr is ALWAYS true through the catch-all: comment :612-615); writes the subsystem's owned fields | setup |
| `PowerSubsystem._prop_f` | `subsystems.py:2601-2612` | `getattr(type(prop), name)`, `prop._field_value` | per SDK call |
| `WeaponSystem.SetProperty` | `weapon_subsystems.py:2501` | | setup |
| C GetMaxCondition | `getters_rows.cc:541-700` | `prop._data` dict in C | per SDK call (hot) |
| Native kernels via PropertyRow | `subsystem_step.cc:282,477,720`, `damage.cc:139`, `defensive_cloak.cc:105`, `k1_fire_control.cc:804,824,884,1273,1813`, `sensor_detect.cc:220` | MaxCondition(+_set/_ok), 5 power values + `power_props_ok`, `MaxRepairPoints/NumRepairTeams/repair_props_ok`, `_groups/groups_ok`, `_firing_chains/chains_ok`, `slot0_launch_state/speed` (PropertyRow `mirror.h:960-978`) | per tick |
| Row push | `native_combat.py:7924 push_property` (decorated `_main_or_queue`), `_property_values` :7798, `_power_property_values` :7757, `_repair_property_values` :7730, `_chain_values` :7782, `_push_extras` Property branch :7851-7854, `push_slot0_launch` :7604/`_push_slot0_row` :7615 (imports the projectile module: SDK-forced residue, `_cache_tube_launch` :7553), audit :9660-9675 | on mirrored-field write / SetGroups / SetFiringChainString / SetTorpedoScript(0) | per change |
| Physical parents | `physical_parents.py` (`part_for_property`), SPV `ship_property_viewer.py:246-312` | `GetPhysicalParent` | setup / dev |
| Glow + emitter lights | `subsystem_glow.py:388`, `light_emitters.py:131` | `read_indexed_setter_args` → `prop._data` scan | setup |

### C.5 Outside readers/writers of property privates [meas, grep]

`native_combat.py:7592,7608,7617-7625,7743-7806,7930-7953,9671-9675` (`_data`, `__dict__["_torpedo_scripts"]`, `_firing_chains`, `_groups`, `_nslot`); `hardpoint_override_writer.py:143` (`prop._name`); `subsystems.py:2608` (`_field_value`); `subsystem_glow.py` / `light_emitters.py` via `read_indexed_setter_args` (reads `_data`). No other engine module touches property privates; nobody writes them except the property classes and `push_property`.

### C.6 SDK-forced residue for properties

None of the property classes calls SDK Python [code]. Residue is around them: the hardpoint
module bodies (SDK), `LoadPropertySet`, `GetName()` returning a `_TGString` with `CompareC`
(MissionLib.GetPositionOrientationFromProperty), `GetPropertiesByType(CT_*)`, the projectile module
import behind `SetTorpedoScript(0)` (`push_slot0_launch`), and the dev `_color_consumer_tracker`.
Bag VALUES are arbitrary Python objects (TGPoint3, TGColorA, strings) → a native bag needs
Python-object slots or stays a Python dict [inf].

### C.7 Tests touching property internals [meas, grep]

| File | What breaks if bodies/fields go native |
|---|---|
| `tests/unit/test_property_field_value.py` | subclasses `PowerProperty` (:22), patches `TGModelProperty.__getattr__` (:43), calls `_field_value` |
| `tests/unit/test_stage4b_condition_getters.py` | subclasses `SubsystemProperty` 4 ways (:259-273), patches `TGModelProperty.__getattr__` (:327): pins the C GetMaxCondition gate |
| `test_property_icon_setters.py:134`, `test_property_set_orientation.py:71,121`, `test_property_set_position.py:91`, `test_property_set_width.py:47`, `test_physical_parent_property.py:33-34`, `test_galaxy_hardpoint_position_load.py:121` | read `prop._data` keys ("no leak into the bag") |
| `test_subsystem_glow_box_orientation.py:6`, `test_subsystem_glow.py` | fake props with `_data` for `read_indexed_setter_args` |
| `test_native_subsystems_power.py:121`, `test_stage3e_property_ok.py:49-50` | `combat_dump(prop.__dict__["_nslot"])` PropertyRow |
| Property-row tests: `test_stage3e_rowless_refusals.py`, `test_native_combat_weapons_mirror.py`, `test_owned_kinds_7b.py`, `test_native_row_object_table.py`, `test_native_subsystems_cloak_repair.py`, `test_native_combat_mirror_store.py`, `test_native_deferred_frees.py`, `test_native_combat_mirror.py`, `test_ai_node_rows.py`, `test_stage3e_drop_gone.py` | name `"Property"` / rows |
| Behaviour tests (keep, should pass unchanged): `test_properties.py`, `test_app_properties.py`, `test_blinking_light_property.py`, `test_engine_property_type.py`, `test_object_emitter_property.py`, `test_phaser_property_accessors.py`, `test_pulse_weapon_property_*.py`, `test_shield_property*.py`, `test_torpedo_system_property.py`, `test_weapon_property_setters.py`, `test_weapon_system_property_torpedo_script.py`, `test_subsystem_property_targetable.py`, `test_setup_properties_*.py` (13 files), `test_ship_setup_properties.py`, `test_ship_get_subsystem_by_property.py`, `test_ship_data_overrides.py` | |
| `tests/helpers/oracle_app_getters.py:274-319` | frozen `ShipSubsystem_GetMaxCondition` body calling `prop.GetMaxCondition()` |

216 test files mention a property class or `Property_Create` [meas].

---

## D. RNG

### D.1 Streams today

| Stream | Where | Seeding |
|---|---|---|
| **S1** `App.g_kSystemWrapper` (`App.py:1021-1050`) | `GetRandomNumber(n)`: `presentation_rng.in_scope()` → P; `n<=0` → 0; else `self._rng.randrange(int(n))` (`App.py:1028-1036`); `SetRandomSeed(seed)` → `random.Random.seed` (:1038); `_rng = random.Random()` (:1026) | entropy per process; reseeded only by `damage_preview.py:89` and SDK `Systems/Multi1/Multi1.py:97`, `Multi4_S.py:19`, `multi2_S.py:39`, `Multi6_S.py:58`, `Multi7_S.py:79` (rng-map §2); **not reseeded per test** (`tests/conftest.py` has no SetRandomSeed) |
| **S2** module `random` | engine draws: `objects.py:431` GetRandomPointOnModel (outside a P scope; `_random_point_on_model(rng)` :434 uses `randrange` live / 3×`gauss` headless :449-459), `debris_chunk.py:179-199` spawn (`rng or random`, 3 uniforms), RandomAI pick in C (`aitree.cc:3945-3976 random_draw`: looks up ai_driver's global `random`, calls `.choice(ai._untried)`) | never seeded in production |
| **P** presentation | `engine/appc/presentation_rng.py` (Python scope + C draws), native `native/src/host/presentation_rng.{h,cc}` + `presentation_rng_core.h` (`class Generator` :73: xoshiro256** seeded by splitmix64, `below/rand/random/uniform/gauss/randrange` with Python 3.11 argument rules, test-only `script` + draw `log`) | `PRESENTATION_SEED=0x9E5E17`, reset per mission (`host_loop.py:4479-4480`) and per test (`conftest.py:1926-1934`); draw bindings refuse off-main (presentation_rng.h:6-11) |
| Private | `math.py:475 _unit_vector_rng` (fixed seed, reset per test conftest.py:1924) used only by `TGPoint3_GetRandomUnitVector` (SDK callers: AI/Preprocessors.py, PlainAI EvadeTorps/Flee/Warp, Effects.py, E3M1) — **no engine caller** [meas grep] → stays Python with math (§5.4); `radiation.py:172`, `crew_hazard_prompts.py:93`, `late_arrivals.py:33,124`, `shuttle_service.py:284`, `nebula_thunder.py:42`, `hull_discharge.py:40`, `lip_sync_runtime.py:93-94`, `wings/roster.py:62,150`, rocks `breakup.py:79-80` / `death.py:184` (crc32 of name), `host_loop.py:12013` idle gestures | spec §6: untouched this phase |

### D.2 Engine gameplay draws in code that moves (spec §6 "draws in code that moves come from C")

| Draw | Where | Stream | Moves in |
|---|---|---|---|
| Death throes duration, blast plan, damage roll, damaging-blast size | `death_cascade.py:154-157 _rand` (= `App.g_kSystemWrapper.GetRandomNumber`), `roll_duration` :160, `plan` :192, `_fire_blast` :214-246 | S1 | Track 4 |
| Damage point of a damaging blast | `death_cascade.py:237` `ship.GetRandomPointOnModel()` outside scope | S2 | Track 4 (and ObjectClass's method, Track 1) |
| Debris spin | `debris_chunk.py:173-199` via `hull_breakup.py:177` | S2 | Track 4 |
| RandomAI pick | `aitree.cc:3945-3976` → `ai_driver.random.choice` (`ai_driver.py:31,730`) | S2 | Track 5 |
| Native FireScript target-subsystem pick | `host_bindings.cc:13560-13590` calls `App.g_kSystemWrapper.GetRandomNumber(len)` by attribute lookup | S1 (SDK-shaped call) | already C; becomes a direct C draw |
| `RandomOrientation` | `objects.py:481-487` (`rnd = App.g_kSystemWrapper.GetRandomNumber`) | S1 | Track 1 |
| The death walk passes `rand` objects through C | `native/src/host/death_walk_core.h:68,90,151`, `death_walk.cc:199-272` (`rand` = None → `_rand`) | S1 | Track 4 |

Presentation draws (P) inside those bodies stay P (`death_cascade.py:239-240,246,282-287,311-312,343`; `ship_death.py:115`; `rocks/death.py:79-80`).
**SDK draws** stay through `GetRandomNumber`: 346 calls in 58 files (spec §2).
`presentation_rng.in_scope()` is a Python `threading.local` depth (`presentation_rng.py:48,66-79`):
a C `GetRandomNumber` needs the scope depth in C too [inf].

### D.3 What pins the gameplay streams (the re-record touches)

| Contract | Where | Dependence |
|---|---|---|
| **Golden scenes** | `tests/helpers/golden_fight.py:699-724 SCENES` (11 scenes: `k1_ops_tpf1`, `k1_ops_tpf6`, `k1_gameloop_ai`, `k1_midwalk_handler`, `posed_fight`, `tractor_modes`, `sdk_dumb_fire`, `motion_branches`, `host_frames`, `host_frames_tpf1`, `native_subsystems_scene`); `run_scene` :783 seeds `random.seed(spec.seed)` (:797); scenes seed every RNG via `k1_fight._seed_every_rng` (`k1_fight.py:147-157,187,871`), `k3_fight.seed_every_rng` (`k3_fight.py:73-83`; `posed_fight.py:241`) | **NOT stored files**: "Nothing is recorded: the scenes are code, and tools/golden_ab.py compares their rows across commits" (`golden_fight.py:63-64`). The "re-record" = moving the A/B BASE to the commit that lands the C RNG [code] |
| `tools/golden_ab.py` (+ `_build`, `_side`, `_compare`) | base default `merge-base HEAD main` (:44) | checkpoints must pass `--base <C-RNG commit>` [inf] |
| `tests/fixtures/death_schedule_vectors.json.gz` | `tests/helpers/death_schedule_diff.py:91-99 digests()` = sha256 of `App.g_kSystemWrapper._rng.getstate()` and `random.getstate()` after every callback | moves with the C RNG; **its recorder was deleted** ("cannot be re-recorded", `test_death_schedule_vectors.py:1-14`) → a recorder must be rebuilt or the digest re-based on a C state accessor [code] |
| `ai_walk_vectors/` (5 dirs) | `tests/helpers/ai_walk_vectors.py:571` glues `random.choice` and logs its calls; `_seed_every_rng(0)` :857 | moves when RandomAI's pick leaves S2 (Track 5) [code] |
| `debris_ghost_vectors.json.gz` | `debris_ghost_scenes.py:356-409` injects `rng=random.Random(11/23)` into `debris_chunk.spawn` | moves (or loses its seam) when debris spin moves to C (Track 4) [code] |
| Seed-everything vector scenes | `collision_diff.py:72-82`, `damage_queue_diff.py:350`, `k2_rest_scenes.py:242` | seeded; may move if a moved draw is on their path [inf; not run] |
| Not RNG-dependent (private seeded fuzz generators) | `timer_diff`, `time_slice_diff`, `proximity_pass_diff`, `tick_queue_diff`, `set_doors`, `k2_planets` | [code: `random.Random(seed)` scene builders] |
| `hit_present_vectors` | P scripted (`ScriptedP`) | P unchanged |
| Tests reading `_rng.getstate()` | `test_death_cascade.py:366`, `test_ship_death.py:668-670`, `test_presentation_rng.py`, `test_presentation_rng_falsifier.py`, `test_bridge_idle_gestures.py`, `test_damage_preview_impulse_steps.py`, `test_native_avoid_scan.py`, `test_native_fire_script.py`, `test_fire_update_callable.py`, `test_stage4d_radiation_driver.py`, helpers `fire_diff.py`, `native_ai_ab.py` (16 sites [meas]) | need a C state accessor (like `presrng_state()`) |
| Sequence-reproducibility tests (seed→same) | `test_system_wrapper.py:26-31`, `test_random_orientation.py:21-37` | unaffected (no literal sequences) [code] |
| `random.choice` pinning | `test_ai_driver.py`, `test_random_ai_without_replacement.py`, `native_ai_ab.py` | Track 5 |

---

## E. Recording infra

| Item | Where | Fact |
|---|---|---|
| Plumbing | `tests/helpers/contract_vectors.py` (328 lines) | `RECORD_ENV = "DAUNTLESS_CONTRACT_RECORD"` (:26, comma-separated file names); `compare_or_record(target, doc)` :103; `compare` :112 (decompressed-text identity, first-difference report); `write` :43 (sorted compact JSON, gzip mtime 0); `Labels` :133, `norm` :177, `hexf` :128, `hexify` :237, `raw_floats` :316; `run_recorder(test_file, file_name)` :209 (pytest under RECORD_ENV, then replay); P log hooks `p_event` :267, `install_p_log` :303 |
| Older env | `DAUNTLESS_RECORD_VECTORS` (`test_stage4c_k2_planet_rows.py:134`, `test_set_doors_differential.py:147`) | Stage 4c/7d style, private writers |
| Recorder entry points | `__main__` of `tests/helpers/{render_half,debris_ghost,proximity_build,audio_pump,contact_refresh,step_scan,frames_table,subsystem_match}_scenes.py`, `collision_diff.py:897`; tools `record_ai_walk_vectors.py`, `record_evalfunc_verdicts.py` | |
| Fixtures | `tests/fixtures/*vectors*` (24 files/dirs) | file → users map in my notes: e.g. `subsystem_match_vectors` (per stock ship class via `sdk_ai_world`), `death_schedule_vectors` (recorder gone), `ai_row_init_vectors`, `damage_queue_vectors` |
| Stage 11+12 pattern | spec `2026-11-20-native-app-stage11-12-design.md` §9 (:777-805) | R1-R9 table: recorder committed in Task 0, generated, gz, compared on text, completeness test, labels/hex, recorder shown to catch planted mutations (cp-backed restore) before commit; checkpoints §10 |

---

## F. Recording plan input (Task 0 candidates for this track)

Existing contracts pinning Track 0 behaviour: **none about properties directly** [meas: no vector
names properties]; indirectly `subsystem_match_vectors` and the `ai_walk_vectors` SDK-script scenes
build stock ships through hardpoints + SetupProperties.

| # | Candidate (no contract today) | Content |
|---|---|---|
| P-a | Property surface per stock hardpoint | for every stock `ships/Hardpoints/*.py` (+ `hardpoint_overrides.apply`): per template, in registration order: class, name, every BC-surface `Get*`/`Is*` answer (typed and bag; `None` for unset), points/colours by hex, `GetFiringChainString`/chains, torpedo scripts, max-by-slot, `read_indexed_setter_args` for every `GlowRegion*`/`LightEmitter*` index, `GetPropertiesByType(CT_*)` lists, manager Find answers |
| P-b | SetupProperties outcome per stock ship | after CreateShip-equivalent: every subsystem's fields copied by `SetProperty` + SetupProperties (names, max condition, targetable, mounts, arcs, beam visuals, icons, shields per face, power/battery, ammo types) |
| P-c | PropertyRow view | `combat_dump` of each property row after setup and after scripted `SetMaxCondition`/`SetGroups`/`SetFiringChainString`/power/repair writes (incl. a non-numeric mod value → `*_ok=0`) |
| P-d | Bag semantics edge cases | unhashable args (`_hashable_key` repr fallback), last-write-wins for indexed setters, `Get*` on never-set → None, `SetPosition` both overloads, `SetName`/`SetPhysicalParent` part-gen bumps |
| R-a | C RNG contract (recorded AFTER the generator lands: it is the re-sequence) | `GetRandomNumber` for seeds × n (0, 1, negative, float, 2^31+), SetRandomSeed(any int), in-scope answers from P, RandomOrientation, death-cascade plans |
| R-b | death_schedule re-base | re-record with digests of the C state (needs a recorder rebuilt from the native walks) — covered by §8's one consented re-record |

Golden A/B: run at stage start against phase-1 tip (must be identical before anything moves), then
re-base to the C-RNG commit.

---

## G. Risks and ordering

1. **Kind field is full** (`mirror.h:38-54`, 3 bits, 8 kinds): new native kinds for Torpedo,
   DebrisChunk, per-kind subsystems cannot be added as row kinds without widening the handle
   (generation bits shrink; rowobj decoding in `combat_write_apply.h:93-120` too). Decide the
   native object handle scheme in Track 0, not per track.
2. **Ownership edges**: under "shadow owns native", every owning edge (manager templates, property
   set entries, subsystem `_property`, ship → subsystems, AI parent → child) must remain a Python
   reference or the object dies with its last shadow ref. Native `handle` fields are non-owning.
   Today owning edges are `__dict__` `_keep` entries (GC-visible). Python-object slots held by a
   non-GC native object (as `combat_set_launch_module` does) are invisible to the cyclic GC →
   leaks in cycles; keep slots in `__dict__` or make the token GC-tracked with `tp_traverse` [inf].
3. **Identity/canonical shadow**: `sub.GetProperty() is prop` (`ships.py:1505,1577,1685`),
   `IsLocalTemplate` (`prop in values()`), `RemoveTemplate` (`is not`) and 153 test files
   constructing classes directly → the native part is made in `__init__`, the shadow is the
   object; C entries returning objects must return that shadow (back-pointer, cleared at dealloc).
4. **The catch-all**: `TGModelProperty.__getattr__` (`properties.py:94`) is our tolerance design,
   load-bearing for 46 stock bag names (all BC-surface) AND our indexed `GlowRegion*`/
   `LightEmitter*` extension (~900 calls in `hardpoint_overrides.py`) AND mod setters;
   `ShipSubsystem.SetProperty` depends on `hasattr` always being True (`subsystems.py:612-615`).
   Moving the 46 to typed C members is mechanical; the indexed/unknown bag needs a decision
   (native bag with Python-object values, or keep `__getattr__` as SDK/mod-forced residue on the
   shadow). The C GetMaxCondition gate (`getters_rows.cc:541-700`) is keyed to the Python
   `__getattr__`/`_field_value` identity and must be rewritten with it.
5. **PropertyRow readers are in the no-Python combat library** (`native/src/combat`, 10 sites, C.4):
   native property objects must be reachable from `cb::` code without Python (Mirror holds them or
   a pointer table), with the compute tripwire rules (Stage 11+12 `released_compute`,
   `NoPythonScope`, `gil_guard.h`) and off-main rules (`register` refuses off-main;
   `push_property` is `_main_or_queue`).
6. **RNG moves fixtures that cannot be re-recorded as-is**: death_schedule (recorder deleted),
   ai_walk (glues `random.choice`), debris_ghost (`rng=` seam). Golden scenes are code: re-basing
   the A/B is the "re-record". Land the C RNG FIRST (Task 0/early Track 0) so every later
   checkpoint compares against a C-RNG base; any draw moved later (RandomAI, debris spin) is then
   a second re-sequence unless all stream joins land together — all moving draws must join the C
   stream in the SAME commit as the generator, or the spec's "sequence changes once" breaks.
7. **`presentation_rng.in_scope()` is Python** (`presentation_rng.py:66`): a C `GetRandomNumber`
   that must answer from P in scope needs the depth in C (thread-local), and every Python
   `scope()` user then writes the C depth.
8. **Two record envs** (`DAUNTLESS_CONTRACT_RECORD` vs `DAUNTLESS_RECORD_VECTORS`) — new vectors
   should use `contract_vectors` (the brief's `DAUNTLESS_RECORD_VECTORS` is the older one).
9. Per-test isolation depends on `forget_rows()` + `combat_clear()` (`conftest.py:1113-1135`) and
   `test_native_row_cost_census.py` pins one tracked object per row; both change with the token.
