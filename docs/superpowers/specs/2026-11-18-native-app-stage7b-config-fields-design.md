# Native App layer Stage 7b — the static config families become C++-owned

**Status:** built, 2026-11-18 (Tasks 1-6; the Outcome is §11; the golden
A/B, the launch tier and the perf checks are owed, §11.6). Branch
`ws/native-app-stage7b-config-fields` off the Stage 7e tip (order 7a → 7e → **7b** → 7c → 7d). Recon: session
scratchpad `s7/recon-next/r-7bc.md` (+ `census_now.tsv`, `xref.txt`,
`c605_rates.tsv`). **Rulings 2026-11-18 (binding):** Q1 a field whose value
is a Python object keeps the "keep" pattern; Q3 the watcher slots and
`_articulation_leaf` are out of scope; Q4 a value the row cannot hold is
refused at the setter, counted; Q5 C base type vs per-getter C replicas is
decided by Task 1's microbenchmark (§3.2), and the C read paths land before
any field converts. Oracle policy: freeze → record → retire. Labels:
**SDK-forced**, **our design**, **platform**. "nc" =
`engine/appc/native_combat.py`, "hb" = `native/src/host/host_bindings.cc`.

## 1. Why

After 7a, 138 fields are still **mirrored**: Python owns the value in
`__dict__` and pushes a copy into the row (`NativeField` family). That is two
copies of every value and a push on every write. Programme rule §3.1 says a
field moves to C++ whole. 7b moves the 104 that are load-time configuration.
7c moves the control inputs and the AI fields, and 7d moves set membership.

**The cost is in the reads, not the storage.** C++ already has a row field
for every one of these fields (`mirror.cc` `kInfo`). But a mirrored read is a
plain dict read today, and an owned read runs a Python `__get__`
(`nc` `OwnedField.__get__` ~1146, `OwnedRef.__get__` ~1686). Measured (C-605,
Release, 64 ships, 850 ticks), reads a tick of 7b names:

| Field | Reads/tick | Where |
|---|---|---|
| `_radius`, `_scale` | 502 each | C++ fast paths: `prox.near` 269, `ai.avoid` 113, `sim.collisions` 46, `contacts.distances` 38 |
| `_children` | 163 | `gl.ai` (ImpulseEngine 34.5, TorpedoSystem 25.3), `sim.input` |
| 12 mount slots | ≈150 together | `gl.ai`, `scene_push`, `ui.target` |
| `_property` / `_parent_ship` | 66 / 61 | `gl.ai`, `scene_push`, `sim` |
| `_ammo_by_slot` / `_is_on` / `_parent_subsystem` / `_known_objects` | 39 / 26 / 24 / 17 | UI panels, `gl.ai`, `contacts.perceive` |

At an inferred ≈0.25-0.4 µs a Python `__get__` that is ≈0.4-0.65 ms a tick
at 64 ships, and more at 128. That number is not measured, and Task 1 measures
it. A naive conversion is a perf regression, so the read paths land first
(§3).

## 2. Scope: 104 fields

The 6b census on the 7a tip finds 138 mirrored fields. 26 are 7c's: 9
control inputs, `ShipClass._ai` and 16 AI-node fields. 8 are out of scope
(§9). That leaves 104.

| Group | n | Fields (file, class) |
|---|---|---|
| B1 subsystem geometry and beam visuals | 27 | `subsystems.py:363-406` ShipSubsystem: `_radius` (key `Subsystem._radius`), `_position`, `_direction`, `_up`, `_right`, `_arc_width_lo/hi`, `_arc_height_lo/hi`, `_arc_set`, `_length`, 11 beam visuals (`_length_texture_tile_per_unit` … `_num_sides`, `:389-399`), `_outer_shell_color`, `_inner_core_color`, `_max_damage`, `_max_damage_distance`, `_damage_radius_factor` |
| B2 subsystem structure | 4 | `_parent_subsystem`, `_parent_ship`, `_property`, `_children` |
| B3 ship mounts | 14 | `ships.py:67-93` ShipClass: the 12 slots (`_sensor_subsystem` … `_shield_subsystem`, `_warp_engine_subsystem` included), `_powered_consumers`, `_shield_hull_box` |
| B4 object core | 7 | `objects.py`: ObjectClass `_radius`, `_scale`, `_hidden`; PhysicsObjectClass `_mass`, `_static`; DamageableObject `_splash_damage`, `_splash_damage_radius` |
| B5 power, sensor, impulse, shield, repair, cloak | 18 | PoweredSubsystem `POWER_MODE`, `DRAWS_DIRECT_FROM_MAIN`, `_is_on`, `_normal_power`, `_power_percentage_wanted`; Sensor `_base_sensor_range`, `_probe_ids`, `_known_objects`; Impulse `_max_speed`, `_max_accel`, `_max_angular_velocity`, `_max_angular_accel`; Shield `_max_shields`, `_charge_per_second`; Repair `_queue`; Cloak `_transition_duration`, `POWER_MODE`, `CLOAK_RESERVE_DRAIN_PER_SECOND` |
| B6 weapon config | 22 | `weapon_subsystems.py`: energy mixin `_max_charge`, `_min_firing_charge`, `_normal_discharge_rate`, `_power_setting`, `_recharge_rate`; WeaponSystem `_firing_chain_mode`, `_single_fire`; Ammo `_unlimited`, `_max_torpedoes`; TorpedoSystem `_selected_slot`, `_ammo_by_slot`; Phaser `_power_level`; Tractor `DRAWS_DIRECT_FROM_MAIN`, `_mode`; Pulse `_cooldown_time`, `_watch_checks`, `_damage_radius_factor`; Tube `_max_ready`, `_immediate_delay`, `_skew_fire`, `_reload_delay`, `_damage_radius_factor` |
| B7 torpedo config | 8 | `projectiles.py:111-122` Torpedo (its K3 **table** row): `_ttl`, `_guidance_lifetime`, `_guidance_initial`, `_max_angular_accel`, `_target_ship`, `_target_offset`, `_damage`, `_damage_radius_factor` |
| B8 MetaNebula | 4 | `nebula.py:22-27`: `_spheres`, `_fbm`, `_seed`, `_damage` |

Total: 27 + 4 + 14 + 7 + 18 + 22 + 8 + 4 = 104. Two corrections to the
recon: B1 has **11** beam visuals, not 12; and Tractor
`DRAWS_DIRECT_FROM_MAIN` is counted in B6 (its declaring module), not B5.

## 3. Read paths first (Q5)

### 3.1 The two options (our design)

**A. C base type.** `_dauntless_host` exports a descriptor base type,
`OwnedDescr`, whose `tp_descr_get` is C. `OwnedField` becomes
`class OwnedField(NativeField, _h.OwnedDescr)`. `NativeField` itself must
not take the base: the mirrored fields that remain need
`tp_descr_get == NULL`.

The C get serves only the **row path**:
- the instance dict is built and str-keyed only (`str_keys_only`);
- `_nslot` is an exact int;
- the row read succeeds.

Then it returns what the Python body would: a scalar, a fresh TGPoint3, a
ref resolved through 7e's native weak table, or None for -1. Every other
case calls the class's Python slow body. That covers row-less, stale,
never-set, -2, and any shape the base does not serve. The slow body is
today's `__get__`, renamed `_get_slow`. So exactness holds by construction:
the C side makes the same mirror read that `combat_get_scalar` /
`combat_get_ref` / `combat_get_point` make, under the same read discipline
(copy it, never reinvent it), and the Python side is today's code.

A subclass that defines its own Python `__get__` keeps it. That covers
`OwnedRefList`, `OwnedOptView`, `AngularSpaceField` and the memo kinds.

Platform note: a heap subclass that does not define `__get__` inherits the
C slot. CPython's `update_one_slot` keeps the C function when the resolved
`__get__` is the base's slot wrapper. Task 1 pins this with a test, because
the whole option depends on it.

With A, every generic reader becomes C-speed with **no rewrite**:
- C getters whose `FieldRef` falls to state 2;
- slot getters (`GetHull`, `GetShields`, `GetCloakingSubsystem`);
- the startfire glue's `attr()` reads (`hb` ~15226-15280: 12 slots,
  `_parent_ship`, `_parent_subsystem`);
- the K0 glue (`attr(sys, "_is_on")`, `lookup_attr(ammo, "_unlimited")`);
- the beam glue (`read_attr_point(sub, "_position")`).

The 3a-3e owned fields get faster too (e.g. `_condition`, 237 reads a tick,
SIG-237).

**B. Per-getter C replicas** (the 4b way, `getters_owned.cc`): a new
`kRef` FieldKind and a row-read slot-getter kind. Each hot reader in §3.3
then gets its own replica.

### 3.2 Task 1 microbenchmark and the decision rule

`tools/bench/owned_read_bench.py` boots nothing: no game, no mission; it calls
`configure()` in a bare process after `import App` (7a). It builds a
registered test object with:
- (d) a mirrored `NativeField(float)`, today's dict read;
- (p) today's `OwnedScalar` with its Python `__get__`;
- (c) the prototype `OwnedDescr` scalar.

It also builds (p_ref) and (c_ref), an `OwnedRef` resolved through the 7e
table.

Each is read 10⁶ times, median of 7 runs, two ways:
- from Python bytecode (`obj.f` in a loop);
- from C, through a `PyObject_GetAttr` loop. This is a test-only binding,
  `_h._bench_getattr(obj, name, n)`; `combat_test_contains` is the
  precedent for test-only bindings.

The script prints ns/read and the build type. It runs on the build in
`build/`; never reconfigure.

**Rule. Take A for every kind it serves when all of these hold:**
1. A C-base scalar read costs at most 1.5× today's dict read (d), from
   Python and from C.
2. It is at least 3× faster than today's Python `__get__` (p).
3. A C-base ref read (c_ref) costs at most 2× (d).
4. Exactness. With every existing `OwnedScalar` / `OwnedPoint` / `OwnedRef`
   (3a-3e's included) moved onto the base, the non-launch owned and getter
   tests pass with **no edit** (plan Task 1 list).

**Fallbacks:**
- If 1-3 fail, take B.
- If 4 fails for one kind, that kind keeps its Python `__get__` and the
  others take the base.

The numbers go in this spec's Outcome. The rule decides, and no ruling is
needed. Either way, the reads in §3.3 are rewritten.

**Outcome (Task 1, 2026-11-18, measured; Debug build, Python 3.11.15, this
Mac, shared with another worktree's launch batch).** ns per read, 10⁶ reads,
median of 7; "py" includes the loop (≈11-13 ns), "C" is the
`_bench_getattr` loop:

| Run | d py / C | p py / C | c py / C | p_ref py / C | c_ref py / C |
|---|---|---|---|---|---|
| 1 | 16.5 / 9.7 | 116.6 / 102.5 | 30.2 / 19.7 | 154.0 / 141.3 | 40.5 / 29.2 |
| 2 | 22.4 / 11.3 | 155.8 / 130.6 | 41.0 / 31.3 | 208.8 / 206.3 | 63.0 / 43.3 |
| 3, engine on the base | 16.9 / 8.5 | 112.5 / 100.9 | 30.3 / 20.1 | 155.4 / 145.7 | 40.4 / 29.4 |

(Runs 1-2: c / c_ref are the prototype; run 3: the engine's own
OwnedScalar / OwnedRef on the base, p / p_ref their Python body set back as
`__get__`.)

- Rule 1 fails both ways (run 1: c 30.2 vs 1.5 × d = 24.7 from Python, 19.7
  vs 14.6 from C). Rule 2 holds (3.9× / 5.2×). Rule 3 fails (c_ref 40.5 vs
  33.0, 29.2 vs 19.4). By the rule as written: B (per-getter C replicas).
- **Ruling (controller 2026-11-18): A** — the rule's fallback regresses
  Python reads more than A (B = p ≈ 117 ns vs A ≈ 30 ns vs today's d ≈ 16
  ns); bounds 1/3 unreachable by any allocating C read (measured floor).
  Per-kind exactness (rule 4) governs.
- **Kinds on the base (rule 4 held for each):** OwnedField / OwnedScalar
  (PreprocessStatusField included), OwnedClassDefault, OwnedPoint
  (TurnGoalSetpoint included), OwnedRef / OwnedMountRef. Kinds that keep a
  Python `__get__` are the ones the base never served: the aggregates
  (OwnedFloatList, OwnedRampField, OwnedNotifiedSet, OwnedOffset,
  OwnedOptTuple / View / Float, OwnedPoseMap, EngageStateField, the memos,
  RootNodeList, OwnedVecTuple, OwnedIds, OwnedSlotMap, OwnedHullBox,
  OwnedSpheres), OwnedRefList and AngularSpaceField. The plan's Task 1
  list and every other non-launch owned / getter / stage test ran with no
  edit but one host-call pin, `test_ai_tree_construction_calls.py`: 72 of
  its 74 recorded `combat_get_scalar` reads are now the C get's (not seen
  by its `_h` recorder); proved that with every read dropped and handles
  renumbered the old and new call sequences are identical (2438 calls), and
  re-pinned.
- `kRef` (getters_owned.cc, built under the B reading) stays: C getters may
  use it.
- Floor, measured: with the mirror read stubbed out the C scalar read still
  costs 15.1 ns from C against 1.5 × d = 12.8; the rest is the `_nslot`
  lookup and the new float. So the bound is out of reach for any C read
  that allocates its result, B's replicas included (inferred: they make the
  same reads).
- **The torpedo table (Task 5 review M1, controller ruling, consistent
  with A):** the `_OwnedTorp` kinds take the base too, armed for a
  torpedo-table read shape (`_k3_row`; a float, a point, a ref; the
  offset's unset row and a -2 ref are the slow body's; `_mount_key`
  never), and `Torpedo.GetDamage` (slot getter) / `GetTargetID` (fixed
  getter) are C method descriptors (the native weapon_too_dangerous loop
  calls them per torpedo). Measured (`owned_read_bench.py --torpedo`,
  Debug, ns, py / C): t_c 26.9 / 16.5 vs its Python body 932 / 914;
  t_ref_c 37.7 / 27.1 vs 964 / 950; GetDamage() 37.3 vs 966 and
  GetTargetID() 61.9 vs 1016 before (Python bodies over Python reads);
  d 17.5 / 8.2. §10's bound holds for each but t_ref_c from C (27.1 >
  2.5 × 8.2), as for every ref read (c_ref 29.5 from C, the row object
  table's lookup).
- Since the ruling the prototype is the engine's read: `owned_descr.cc`
  (`_h.OwnedDescr`) is `OwnedField`'s second base, the eight kinds listed
  above read through it, and `_get_slow` is each kind's Python body (the
  slow path and the reference). The prototype helper module is deleted;
  `tests/unit/test_owned_descr_base.py` pins which kinds take the base,
  exactness against `_get_slow` and the CPython slot-inheritance rule.

### 3.3 Readers rewritten whatever the choice

These readers build a container per read or test `tp_descr_get == NULL`.
Owned, each would be slow or would silently fall back:

| Reader | Today | After |
|---|---|---|
| `prox.near` / `ai.avoid` `fast_radius` (`hb` ~10450-10480, `:7475`), ≈1,000 reads/tick | tests `tp_descr_get == nullptr`, then reads two dict floats | reads the Object row's radius and scale through `_nslot`: no PyFloat, no getattr. Its `GetRadius` arithmetic is unchanged |
| `GetNumChildSubsystems` / `GetChildSubsystem` (`subsystems.py:1253-1268`), 163/t | two list reads | **C fixed getters** (4b `install_fixed_getter`) over the row's ids. The int-argument path is in C; a name argument runs the Python body |
| `impulse_output_fraction` (`:235`), WeaponSystem `:1413-1440` | `self._children` 1-3× per call | read once per call |
| `IsObjectKnown` (`:1619`), 17/t | `in` over a set | `_h.combat_ids_contains(h, fid, id)`: no frozenset is built |
| `GetPositionTG` (`:966`), emit-direction body (`:1136-1138`) | three point reads | read once |
| `GetAmmoType` / `GetCurrentAmmoType` (`weapon_subsystems.py:1887, 1899`), 39/t | dict `.get` | the slot map's `_lookup(obj, slot)`: one binding call, no dict built |
| `getters_rows.cc` `g_radius`, `g_scale`, `g_cloaking_subsystem`, `g_property`; `getters_rosters.cc` `g_hidden` (`kDict`) | dict | the owned-read replicas: `kRef` for a ref (`g_property`, Task 2; `g_cloaking_subsystem`, Task 3), `kScalar` for a scalar (`g_radius`, `g_scale`, `g_hidden`, Task 3). **Ruled (controller, 2026-11-18, Task 2 review L2): no `kGeneric`.** Reason: kGeneric would run the descriptor's Python slow body for a row-less or pre-configure object, which breaks the 4b pin that the C getters run no Python (`test_stage4b_condition_getters.py::test_the_getters_run_no_python`); the replicas read the row and a row-less dict in C |

`GetSubsystems` (12 slots, 6.9/t) gets a C getter over the mount order only
under B. (Ruled A, §3.2 Outcome: the "with B" / "under B" items are
dropped; the readers above are still rewritten.)

## 4. Conversion pattern per group (our design)

Every converted field follows the 3a-3e pattern:
- the row is the only copy;
- the setter validates, then pushes, and stores nothing in `__dict__`;
- a row-less object uses the dict path;
- `_hand_back` / `_release` serve `forget_rows` and registration;
- an off-main write is queued with its value.

| Today's descriptor | Becomes | Fields |
|---|---|---|
| `NativeField(float/int/bool)` | `OwnedScalar` (exists) | B1 scalars, B4, most of B5/B6 |
| `PartKeyField` (VEC3) | `OwnedPoint` + `bump_part_gen` | `_position` |
| `NativeField(VEC3)` holding a TGPoint3 | `OwnedPoint` (exists) | `_direction`, `_up`, `_right` |
| `NativeField(VEC3)` holding a 3-tuple | **`OwnedVecTuple(n, optional)`**, a float tuple over a Vec3/Vec4 row field | `_fbm` (n=3), `_seed` (n=3, optional: None = not derived) |
| `NativeField(RGBA)` | `OwnedVecTuple(4)` | `_outer_shell_color`, `_inner_core_color` |
| `NativeRefField` | `OwnedRef` (exists) | `_parent_subsystem`, `_parent_ship` |
| `PartKeyRefField` (lazy) | `OwnedRef(lazy=True)` + `bump_part_gen` | `_property` |
| `NativeMountRefField` / `WarpSlotField` | **`OwnedMountRef`** (pushes `push_mount_order` on an identity change; the warp slot also pushes `push_arriving`) | the 12 slots |
| `NativeRefList` | `OwnedRefList` (exists); `_children` writes bump `_children_gen` | `_children`, `_powered_consumers`, `_queue` |
| `NativeField(list/set ids)` | **`OwnedIds(list/set)`**: reads a tuple or frozenset; `contains` | `_probe_ids`, `_known_objects` |
| `NativeFloatList` | `OwnedFloatList` (exists; `set_at`) | `_max_shields`, `_charge_per_second` |
| `NativeClassDefault` | **`OwnedClassDefault`** | the 5 class constants. The class read is the constant; registration pushes it; an instance write writes the row; `del` pushes the default again |
| `NativeSlotMap` | **`OwnedSlotMap`**: reads a fresh `{slot: ammo}`; `_lookup` | `_ammo_by_slot` |
| `MaxReadyField` | `OwnedScalar(int)` subclass that resizes with the **written value** (§6.3) | `_max_ready` |
| `HullBoxField` | **`OwnedHullBox`** over the two Vec3 and `hull_box_set`: reads None or `((cx,cy,cz),(hx,hy,hz))` floats | `_shield_hull_box` |
| `NativeField(SPHERES)` | **`OwnedSpheres`**: reads a tuple of 4-tuples | `_spheres` |
| `NebulaDamageField` | `OwnedOptTuple(2)` (exists) | `_damage` |
| `TorpedoField` | `OwnedTorpFloat` (exists), **`OwnedTorpRef`**, **`OwnedTorpOffset`** | B7 |

New read bindings, only where none exists: `combat_get_vec` (a Vec3/Vec4 as
a tuple), `combat_get_spheres`, `combat_ids_contains`, and a torpedo ref
read if `_OwnedTorp`'s does not cover it. Each new kind is an `OwnedField`
subclass, so `_owned_fields_of`, `hand_back_owned` and `_row_state` see it.
The torpedo kinds are `_OwnedTorp`, as today.

## 5. Rules

**5.1 The keep (Q1).** While an object has a row, the row is the truth for
a reference's presence and identity. The Python object sits in
`<name>_keep`, which is never read for the value except at a -2
(unnameable) entry. In 7b this covers:
- every ref and mount (liveness keep, as 3b);
- a -2 referent;
- an `OwnedRefList`'s -2 members (`<name>_unnamed`);
- `_ammo_by_slot`'s -2 ammo (`_ammo_by_slot_unnamed`);
- a torpedo's unnameable `_target_ship` or non-TGPoint3 `_target_offset`,
  which stays representable, as today's `combat_torp_set_unrepresentable`
  does. The target is SDK-forced: `Torpedo.GetTargetID`
  (`AI/Preprocessors.py:707`) needs the target object back even when it
  has no row (SWIG's Torpedo has a SetTarget and no GetTarget). The
  offset's keep is our design: no SDK script reads a torpedo's offset.

Task 1 also moves `OwnedRef`'s -2 referent out of `__dict__[name]` into the
keep. **Invariant, testable:** while a row lives, no owned field's own name
is a key of the object's `__dict__`.

**5.2 Refuse at the setter, counted (Q4; the Stage 3e rule).** A value the
row cannot hold raises `TypeError` and changes nothing. One counter,
`setter_refusals()`, keyed by field name, is incremented inside
`_cannot_hold`. The validating kinds' own TypeErrors move to that helper.
It reads 0 in stock.

These "every value is representable" sentinels go:
- `HullBoxField`'s "malformed reads unset";
- RGBA's `[]`;
- `NativeField(float)` taking a numeric **string**;
- `NativeField(int)` taking a non-integral float (it stored the float and
  pushed `int()`).

Kept as values, not refusals: the torpedo's unrepresentable target (§5.1).

**5.3 Writers stay total (our design).** Engine code that copies hardpoint
or SDK values must never reach a refusal at load:
- SDK-facing setters keep or add today's coercion (`float(v)`, `int(v)`),
  so the row gets what it got before;
- `ShipSubsystem.SetProperty`'s colour gate (`subsystems.py:~657`) calls the
  setter inside `try/except TypeError`: a malformed mod colour keeps the
  default, counted;
- each task lists the setters it checked.

**5.4 In-place mutation becomes a whole write.** An owned container reads
an immutable fresh value. Each of these sites becomes an assignment, and
its `push_field` / `push_ids` call goes:
- `_children.append` `subsystems.py:1272`;
- `_powered_consumers.append` `ships.py:1360`;
- `_queue` `.append` `:2951, :3013`, `.insert(0)` `:3015`, `.clear`
  `:3499`; the deferred `push_field` is at `:2765`;
- `_known_objects` `.add` `:1626`, `.discard` `:1634`, `.clear`
  `sensor_contacts.py:506`;
- `_probe_ids.append` `:1585`;
- `_max_shields[i] =` `:2272` and `_charge_per_second[i] =` `:2407`, via
  `set_at`;
- `_ammo_by_slot[k] =` `weapon_subsystems.py:1824`;
- `_spheres.append` `nebula.py:43`.

**Read-your-writes off the main thread (controller ruling, Task 2 review
L1; our design).** A whole write built from a read must never lose an
earlier queued write: off the main thread an owned write is queued, so the
row does not hold it until the drain. The rule: an off-main read of an
owned field sees that object's latest queued writes of that field. Every
owned read body (and the C get and the C getters' owned replicas, which
then defer to it) tests one flag first, `native_combat._owned_pending`
(mirrored to C by `owned_set_pending`). The flag is set by the first queued
owned write and cleared when a drain empties the queue. Only when it is
set, the object has a row and the thread is not the main one, does the
read run on `_queued_view`: a row-less shadow of the object holding the
row's value (the field's `_hand_back`) with the queued writes applied in
order by the drain's own functions (whole write, `set_at`, `del`, memo
store), on their row-less path, over COPIES of queued lists, dicts, sets
and points (a read never hands out, or edits, a caller's object). So the
value has the kind's ROW-LESS shape (a ref list reads a list, a scalar as
given), not the row's normalised one. The drain applies each entry BEFORE
popping it, so a worker read overlapping it finds the entry in the queue
or the row; every owned entry is an absolute write, so replaying one the
row already holds gives the same value. The Python and C flags are set
together, by a writer after its append; the clearer re-checks the queue
after clearing, and an empty drain clears a flag left set. Still open for
the threading stage (no GIL): the flags are plain globals, and a
multi-call row write (OwnedRefList ids then its side list) can be seen
torn. The main thread is never overlaid: it reads the row until the drain,
which keeps its recorded order. Main-thread cost: one false global test
(Python bodies) or one false C bool (C get, replicas). Pinned by
`test_owned_kinds_7b.py` (scalar, ref, point, set_at + del, the flag) and
`test_stage7b_subsystem_fields.py` (two off-main AddChildSubsystem keep
both). The torpedo table's `_OwnedTorp` kinds (Task 5) test the same flag
and read the object's LATEST queued write of the field itself (every
torpedo write is a whole value; a point is handed out as a copy), never a
shadow; an attributed `_mount_key` still names the ROW's target (the row
attributed it against that one). Pinned by
`test_stage7b_torpedo_nebula_fields.py`.

A new guard (plan Task 1, `test_owned_container_inplace_guard.py`) fails on
any in-place mutator call or subscript store through an owned container
name in `engine/appc/{subsystems,weapon_subsystems,ships,nebula,
sensor_contacts,bridge_set}.py` and `tests/helpers/`. Its blind spots are
stated there: every other file (these names collide with UI and speech
classes), aliases, `getattr`, `setattr`.

## 6. Traps

1. **`_damage_radius_factor` is declared three times:** ShipSubsystem
   `:406`, PulseWeapon `weapon_subsystems.py:2470`, TorpedoTube `:2717`.
   They have the same key and type, and `_fields_of` dedups by name, so the
   subclass copies only shadow the base. Our design: delete the two
   copies, then convert one. A test asserts every class resolves the same
   descriptor. Two other names are unrelated and stay apart: Torpedo's own
   (B7, table row) and the Property bag's plain attribute
   (`properties.py:531`).
2. **Side effects move into the owned `_write`.** One queued closure off
   the main thread carries each of these:
   - `bump_part_gen` on `_position` and `_property` writes
     (`nc` ~3571-3590);
   - `push_mount_order` when a slot's identity changes;
   - `push_arriving` on the warp slot (`nc` ~3608-3632);
   - the `_children_gen` bump (`nc` ~2214);
   - `_property`'s lazy Property registration (`NativeRefField._ref`,
     `lazy`).
3. **`_max_ready` resize.** `_resize_slots` reads `self._max_ready` back
   (`weapon_subsystems.py:2749`). Off the main thread an owned write is
   queued, so the read would see the old row value. The resize therefore
   takes the written value and runs in the same main-thread block or the
   same queued item. K0's `slot_heal` refusal must stay 0.
4. **Fresh values, not live objects.** These reads return new objects:
   - `_children`, `_queue` and `_powered_consumers` read tuples;
   - `_known_objects` reads a frozenset;
   - `_ammo_by_slot` reads a dict copy;
   - points read a new TGPoint3;
   - the radius reads a float.

   Code that mutates what it read is a silent no-op. That is the §5.4 guard
   plus `test_owned_point_inplace_guard.py`. Two cases need care:
   - A mutation inside a broad `except Exception` swallows the new
     AttributeError. `AddKnownObject` / `RemoveKnownObject` wrap theirs in
     `dev_mode.log_swallowed`, so the rewrite must not leave one.
   - `SensorSubsystem.probes()` rebinds `_probe_ids` on every call (a
     per-frame hot path), so it writes only when the list changed.
5. **`_row_state` pickling.** It drops `_nslot` and `*_keep`. It must also
   drop `*_unnamed`: a pickled side list would be set back as a plain
   attribute and mis-drawn by the next read. Only AI nodes and TGConditions
   pickle (7c's `_conditions` is the first owned ref list there), and the
   engine has no ship save, so this is fixed now as preparation. 7e's
   token is skipped too.
6. **The guard is keyed by name.** `test_owned_field_guard.py`
   `OWNED_NAMES` gains the 104 names (`_target_offset` is already there).
   - Collisions are UI `_children`: `windows.py:89`, `dash_helm.py:132,
     159`, `warp.py:1629`, `weapon_tactical_commands.py:239`,
     `foundation/quickbattle.py:279`, and tests such as
     `test_dash_heading.py`. These take per-line
     `# owned-guard: UI widget, not a subsystem` escapes. Not a receiver
     heuristic: a heuristic is a blind spot.
   - Real hits are rewritten to attribute reads:
     - `golden_fight.py:238` reads `repair.__dict__.get("_queue")`. Left
       as is, the golden A/B reads `()` on head;
     - `weapon_subsystems.py:488` reads `_property`;
     - plus the test injections listed in the plan.
   - The guard does not see **C++** dict reads. A new ratchet lists every
     string literal of an owned name in `native/src/host/`, with a reason,
     and fails on a new one.
7. **Fast paths keyed on `tp_descr_get == NULL`** (`fast_radius`,
   `resolve_field`'s `kDict`, the 4a `decide`) silently fall to the generic
   read once a field is owned. That is correct but slower, so §3.3 handles
   each one.
8. **Startfire's `set_target_subsystem` / `stock_descr`** (`hb`
   ~15302-15360) type-check `_target_subsystem`'s descriptor `is
   NativeRefField` exactly. That field is 7c's. 7b must not change
   `NativeRefField` or that declaration, and Task 6 must not delete
   `NativeRefField`. Otherwise the C store silently takes `setattr`. 7b's
   startfire reads (12 slots, `_parent_*`) go through `attr()` and stay
   correct (§3.1).
9. **The Torpedo shadows `_radius`** with a property (`projectiles.py:303`).
   `OwnedScalar` is a `NativeField`, so `_hidden_fields` still marks
   Torpedo row-less by design, and a test pins it. B7 lives in the K3
   table row (`_k3_row`), never the Object row.
10. **Class defaults.** `PoweredSubsystem.POWER_MODE` read on the class
    stays the constant. Six tests write instance overrides
    (`test_power_consumer_draws.py:77`, `test_cloak_reserve_depletion.py:28`,
    `test_cloak_power_starvation.py:81`,
    `test_native_subsystems_power.py:230`, …). They keep working: an
    instance write writes the row, and `del` pushes the default again.
11. **7e interplay.** `_nslot` stays the int. The C ref read resolves
    through 7e's native weak table: `_registry` is gone, and the recon's
    "`_registry.data`" is stale. 7b branches off 7e.

## 7. Oracles and tests

No frozen oracle is forced to port in 7b. Each one reads these fields by
attribute (code-read: `oracle_k0`, `oracle_k3`, `start_firing_oracle`,
`render_feed_oracle`, `fire_diff`, `oracle_app_getters`,
`oracle_slot_getters`). So none is retired.

`oracle_app_getters`' frozen `GetRadius` returns the row's float where the
dict held an int. The vectors that injected an int through `__dict__`
(`test_stage4b_row_getters.py:355-427`) are rewritten to write through the
setter. `test_stage4b_condition_getters.py:227-473` injects `_property` and
is rewritten the same way.

The tests rewritten in this stage are the dict-access sites the extended
guard names, plus the launch-tier files the plan lists, which are edited
but not run until the end of the stage.

## 8. Behaviour changes (none changes a stock fight; golden A/B must stay identical)

1. Reads are normalised: the radius is a float, bool fields read as bool,
   colours and `_fbm` / `_seed` read float tuples, and containers are
   immutable copies. The SDK never reads an underscore field (programme
   §3.2), so the visible effect is through the getters: `GetRadius` on an
   int-radius object returns a float, and `GetOuterShellColor` returns
   floats.
2. A malformed direct write raises and is counted (§5.2). Engine writers
   never reach this (§5.3).
3. A malformed mod colour keeps the default instead of an unset row (the
   beam feed already drew a default for an unset one).
4. `hasattr(ship, "_shield_hull_box")` is always true, and reads None when
   unset (the one reader, `combat._hull_box_for`, uses
   `getattr(…, None)`). `del` writes None.
5. A default pickle of a ship or subsystem `__dict__` loses its config.
   That is no change: 3a-3e state was already lost there, and the engine
   pickles neither.
6. An OwnedRef holding a -2 referent read through a STALE handle raises
   AttributeError (Task 1): the referent now sits in `<name>_keep`, never
   `__dict__[name]`, and the stale path reads only the dict copy. Before 7b
   it returned the referent. A stale `_nslot` left in place happens only by
   a test bug (a `combat_unregister` or clear without `forget_rows`), so
   stock play is unchanged.
7. An owned write made OFF the main thread is queued with its value, so a
   later MAIN-thread write of the same field is overwritten by it at the
   drain (the older value wins: a lost update). Before 7b a mirrored field
   kept the main thread's later write (the drain re-pushed what the object
   held then). It is the owned rule since 3a, met by every 7b field (first
   by `_radius`, Task 3). No engine Python thread writes these fields today
   (only `log_tee` runs a thread), so stock play is unchanged; the
   threading stage owns it (with the Task 2 R6 items).
8. Task 4 (B5 + B6): the id containers read a tuple (`_probe_ids`) or a
   frozenset (`_known_objects`), the repair queue a tuple, the ammo map a
   fresh dict; `_is_on`, `_unlimited`, `_skew_fire` read bool. An int
   field takes an integral float as its int (`_power_level = 2.0` stored 2;
   INDEX refused it: the row's int always indexes now). The selected ammo
   slot refuses -1 (the row's None), counted; no engine writer reaches it
   (slots are AddAmmoType's keys, never negative). `AddKnownObject` with an
   id the row cannot hold (not an int) raises instead of being swallowed
   half-applied. `_max_shields` / `_charge_per_second` now take a tuple as
   well as a list (OwnedFloatList; NativeFloatList refused one); no SDK
   caller writes them directly.
9. Task 5 (B7 + B8): a torpedo's config floats read as floats from the
   row (a row-less torpedo keeps what was written); a write the row cannot
   hold (a string, None, an int past a double) is refused and counted
   where the old TorpedoField stored it and set the row's
   "unrepresentable" bit (the kernel then refused the torpedo); the SDK
   setters coerce with `float()`, so no engine writer reaches it. The
   Stage 3c torpedo kinds' refusals are counted now too. `_target_offset`
   reads a fresh TGPoint3 (an edit of the one read changes nothing); one
   that is no TGPoint3 is kept and reads back as itself (§5.1), and a
   TGPoint3 holding a non-number is refused. `_target_ship` reads back
   what was written, through the row (§5.1). MetaNebula: `_spheres` reads
   a tuple of float tuples (`GetNebulaSpheres` still a list), `_fbm` /
   `_seed` float tuples, `_damage` a float pair; `_damage = None` is now
   accepted (OwnedOptTuple; NebulaDamageField refused it): the native
   tracker refuses such a nebula, counted (`DAMAGE`), and no engine writer
   writes None (SetupDamage always writes a pair). `forget_rows` hands the
   torpedo table back BEFORE clearing the row object table, so an owned
   torpedo ref (`_target_ship`, a `_mount_key`'s) reads its object, not
   None. Item 7's rule now covers the torpedo config too: an off-main
   write carries its value to the drain (the TorpedoField re-pushed what
   the torpedo held then); `test_stage3e_offmain.py` pins it. A
   torpedo whose new row meets a stale referent while its values move in
   (a test bug, item 6) drops that row before `_StaleReferent` escapes: it
   stays row-less (review L2), and the table's rebuilds do not put it again
   until the table is cleared (`_k3_refused`, Task 6: so `_StaleReferent`
   is raised once, not at every rebuild). The host's hull discharge reads
   a nebula with `_damage` None as no damage (review L1).

Cost if wrong: an invisible mis-read shows up in the golden A/B and the
stock counters.

## 9. Out of scope

- 7c's 26 fields.
- The 6 watcher adoption slots (Q3; their values are already row-owned).
- `_articulation_leaf` (Q3).
- `_containing_set` (7d).
- Unmirrored plain attributes: `_inner_shell_color`, `_outer_core_color`,
  `_texture_name`, `_width`, the icon fields, hardpoint Property data bags.
- `NativeRefField` and the other kinds 7c still uses.
- `PythonTorpedoScan`.
- The AI oracle retirement (7c).

## 10. Verification

- **Per task:** focused non-launch tests and the tree guards
  (`tests/docs`, `test_path_indirection`, `test_install_write_guard`,
  `test_gate_tiers`, `test_owned_field_guard`).
- **End of Task 1:** the microbenchmark (it boots nothing), and the rule of
  §3.2 applied.
- **End of 7b (standing consent):**
  - a headless golden A/B against the 7e tip, expected zero diff;
  - 7b's own launch-tier tests (plan, Final);
  - the microbenchmark re-run over the real hot names
    (`--fields _radius,_children,…`): no 7b field read from Python or C
    slower than 2.5 × (d) on the bench (A measured ≈ 1.8-1.9×), and every
    owned read at least 3× faster than today's Python `__get__` (p).
  - **Ruling (controller, 2026-11-18, Task 5 re-review; our design): a
    REF read** (OwnedRef, OwnedMountRef, the torpedo refs) must be ≥ 3×
    faster than today's Python `__get__` (p) and ≤ **4 ×** (d). A ref read
    resolves its handle through the row object table (7e), which the
    scalar read does not: c_ref measured 30.1 / 8.4 = 3.6× (d) from C,
    t_ref_c 27.1 / 8.4 = 3.2×. **Every other kind keeps ≤ 2.5 × (d)** and
    ≥ 3× faster than (p). Results: §11.3.
  - **Ruling (controller, 2026-11-18, after the Task 6 bench; our
    design):**
    - **A POINT read** (OwnedPoint, OwnedOffset) must allocate a fresh
      TGPoint3 per read (programme §5.4), so it is exempt from 2.5 × (d):
      ≥ 3× faster than (p) and ≤ **5 ×** (d) from Python. It measured 4.0×.
    - **An AGGREGATE read** (a container kind: OwnedFloatList,
      OwnedRampField, OwnedNotifiedSet, OwnedRefList, OwnedOptTuple,
      OwnedVecTuple, OwnedIds, OwnedSlotMap, OwnedHullBox, OwnedSpheres)
      must be ≤ **8 ×** (d) from Python and
      ≥ 3× faster than today's Python `__get__`, and EXACT against
      `_get_slow` in every state (row-less, -2 / keep, stale, off-main with
      a write queued). Their ≈ 1.1-1.3 µs Python read over pybind11 was a
      regression (hot: `_ammo_by_slot` ≈ 39 a tick, `_max_shields` ≈ 14).
      Task 6b: the read bindings are raw C-API, and the kinds take the C
      base, the container built in C (§11.3).
- **End of stage 7 (Mark):**
  - a C-605-style census: converted names off the Python read list,
    `setter_refusals` 0;
  - a Release `combat_stress` at 128 ships against SIG-248 (`prox.near`,
    `ai.avoid`, `gl.ai`, `sim` not worse);
  - the merge gate;
  - Mark's live check: E1M1 boot; a Quick Battle with phasers, torpedoes,
    tractor, cloak and repair; Vesuvi; the SPV.
- **Exit:**
  - the mirrored-field ledger test lists exactly 34: 7c's 26 plus the 8 of
    §9;
  - `MaxReadyField`, `HullBoxField`, `NebulaDamageField`, `NativeSlotMap`,
    `PartKeyField`, `PartKeyRefField`, `NativeMountRefField`,
    `WarpSlotField`, `MountSlotField` (already unused), `TorpedoField`,
    `NativeFloatList` and `NativeClassDefault` are deleted;
  - `audit_mirror` keeps only what remains mirrored.
  - Met (Task 6, §11.1): the ledger lists 34, every class above is deleted,
    and `audit_mirror` lost its optional-field and torpedo
    "unrepresentable" branches.

## 11. Outcome (2026-11-18)

### 11.1 Tasks and commits

Base `a2a6ca2d9` (the 7e tip). "Ledger" is the mirrored-field ledger
(`tests/unit/test_mirrored_field_ledger.py`).

| Task | What | Commits | Ledger |
|---|---|---|---|
| 1 | Q5 microbenchmark; the C read base (`OwnedDescr`, ruled A); kRef; the 7b owned kinds; `setter_refusals`; the guards | `7cee03451`, `04318ba22`, `1431d8bf0`, `96f263dfa` | 138 |
| 2 | B1 + B2, subsystem geometry, visuals and structure (31 fields); read-your-writes off the main thread | `13e019083`, `e6c56c781`, `8743bc48c`, `3925444c4`, `7b543d443` | 105 |
| 3 | B3 + B4, ship mounts and object core (21 fields); a Task 2 regression fixed (an AI row's registration looked up the Subsystem kind) | `53c51935c`, `5ccbeeb1f`, `eb4de2006`, `14c20f18d` | 84 |
| 4 | B5 + B6, power, sensor, impulse, shield, repair, cloak and weapon config (38 fields); two launch tests' `__dict__` reads fixed | `790f706d8`, `be1205d0a`, `b2af99af9`, `b552c64ea` | 46 |
| 5 | B7 + B8, torpedo and MetaNebula config (12 fields); the order-dependent AI construction pin; torpedo reads in C | `ab9ea724f`, `75dd2635c`, `d43009942`, `9acbb816b` | 34 |
| 6 | Close: dead code, nits, docs, the exit bench | `e5ab8ffdb`, `d186adfd9`, `784dc8a7c` | 34 |
| 6b | The aggregate reads in C (raw read bindings, the container kinds on the C base); the bench's `--fields`; the unused import | `79bfd117b`, this docs commit | 34 |

104 fields converted (§2). The ledger lists **34** mirrored fields: 7c's 26
(9 control inputs, `ShipClass._ai`, 16 AI-node fields) and the 8 of §9 (the
6 watcher slots, `_articulation_leaf`, `_containing_set`).

### 11.2 Rulings (controller, 2026-11-18; all our design)

- **Q5 = A** (§3.2 Outcome): one C read base for the scalar, point and ref
  kinds, against the rule's B. Per-kind exactness (rule 4) governs.
- **kRef / kScalar, no kGeneric** (§3.3, Task 2 review L2).
- **Read-your-writes off the main thread** (§5.4, Task 2 review L1).
- **7c Task 2 and 7d Task 5 start on the 7b tip after Task 2.** Ledger
  conflicts are resolved at the merge. 7c and 7d carry `14c20f18d` until
  their next 7b merge.
- **The torpedo kinds read in C** (§3.2 Outcome, Task 5 review M1).
  `Torpedo.GetDamage` / `GetTargetID` are C method descriptors.
- **The REF-read exit bound** (§10): ≥ 3× (p) and ≤ 4× (d).

### 11.3 The exit bench

`tools/bench/owned_read_bench.py --torpedo`. It boots nothing. Debug build,
Python 3.11.15, this Mac, shared (load ≈ 2). ns per read, 10⁶ reads, median
of 7, two runs. "py" includes the Python loop (≈ 11 ns).

| Read | Kind | Run 1 py / C | Run 2 py / C | Bound (py / C) | Held |
|---|---|---|---|---|---|
| d (dict) | baseline | 16.4 / 8.5 | 16.2 / 8.8 | | |
| p (Python body) | baseline | 116.0 / 104.4 | 114.5 / 102.8 | | |
| c | OwnedScalar | 31.7 / 21.2 | 30.8 / 20.9 | ≤ 2.5 d: 41.0 / 21.25, 40.5 / 22.0 | yes (C in run 1 by 0.05 ns) |
| p_ref | baseline | 153.7 / 144.3 | 152.0 / 141.2 | | |
| c_ref | OwnedRef | 40.8 / 30.3 | 40.1 / 29.9 | ≤ 4 d: 65.6 / 34.0, 64.8 / 35.2 | yes |
| t_c | OwnedTorpFloat | 26.8 / 16.5 | 26.3 / 16.3 | ≤ 2.5 d | yes |
| t_ref_c | OwnedTorpRef | 36.8 / 26.5 | 36.1 / 26.0 | ≤ 4 d | yes |
| GetDamage() | C method | 36.6 | 35.9 | ≥ 3× its body (929-932) | yes, 25× |
| GetTargetID() | C method | 60.3 | 59.3 | ≥ 3× its body (983-985) | yes, 16× |

"≥ 3× faster than (p)" holds for every row: c 3.7× / 4.9×, c_ref 3.8× /
4.8×, t_c 35× / 55×, t_ref_c 26× / 35×. Two calls are no field reads, and
the (d) bound is not theirs: GetDamage() 36.6 is within 2.5 d anyway, and
GetTargetID() 60.3 is a ref read plus a `GetObjID()` call.

**Before Task 6b (measured, a scratch script).** The bench read test-only
fields, so a scratch run read real 7b names on real engine objects (3 ×
10⁵ reads, median of 5, d = 17.2 / 8.9). Two kinds missed §10: OwnedPoint
(4.0× / 6.4× d: a TGPoint3 per read) and the aggregates, 1128-1337 ns from
Python (65-78× d: `_children` 1337, `_outer_shell_color` 1154, `_max_shields`
1289, `_known_objects` 1180, `_ammo_by_slot` 1128, nebula `_damage` 1141).
Their Python `__get__` called a pybind11 binding: `combat_get_ids` alone
measured 911 ns a call, `combat_get_scalar` (a raw fast call) 40 ns. Ruled a
regression (§10), fixed by Task 6b.

**Task 6b, the fix (our design).**

- The read bindings `combat_get_floats`, `combat_get_ids`,
  `combat_ids_contains`, `combat_get_vec` and `combat_get_spheres` are raw
  C-API functions (owned_descr.cc, registered by `m.add_object` as
  `combat_row_object` is).
- The container kinds take the C base, armed by a `_c_shape` of their own
  only while their read is exactly the replicated one:
  - OwnedFloatList and OwnedOptTuple: a float tuple, or None;
  - OwnedIds and OwnedNotifiedSet: a tuple or a frozenset;
  - OwnedVecTuple: a float tuple;
  - OwnedRefList (`_RepairQueueField` too): a tuple of row objects;
  - OwnedSlotMap: a fresh dict;
  - OwnedSpheres, OwnedHullBox and OwnedRampField;
  - OwnedOffset, which reads as an optional point.
- The C side builds the container on the row path and hands every other
  case to `_get_slow`:
  - row-less;
  - a stale handle;
  - a -2 member, or ammo the mirror cannot name;
  - a side list or keep the slow body would tidy;
  - off the main thread with a write queued;
  - a non-str-keyed dict.
- OwnedOptView keeps its own `__get__`, which calls this read.
  OwnedOptFloat inherits the slot but is never armed: its `_read` is its
  own.
- The memos, the root list, the pose map, the engage state and
  AngularSpaceField keep their Python read.
- Exactness: `tests/unit/test_owned_aggregate_c_reads.py` compares the C
  read with `_get_slow`:
  - in value, type and member identity;
  - in every state (row-less never set and set; the row never set, set,
    and after a C++ write; -2 members; a freed member; stale;
    off-main-pending; a non-str key);
  - plus "the row path runs no Python" and "the bindings are raw".

  Two C gates were mutation-checked and each failed a test: the ref
  list's keep gate and the slot map's -2 gate.

**The `--fields` bench, final (measured).**
`owned_read_bench.py --torpedo --fields`: Debug, 10⁶ reads, median of 7,
load ≈ 2.5. This run's d = 16.7 from Python, 6.8 from C; C's d was
8.2-8.9 in the earlier runs. "Body" is the field's `_get_slow` from a
Python loop as it is NOW, over the raw bindings. "Before" is the Python
read before Task 6b.

| Field | Kind | py / C ns | × d py / C | Body now | Before | §10 |
|---|---|---|---|---|---|---|
| ship `_radius` | scalar | 29.3 / 17.8 | 1.76 / 2.63 | 98.0 | (p 113.5) | py yes; C 2.63 > 2.5 (this run's d) |
| ship `_scale` | scalar | 28.5 / 17.6 | 1.71 / 2.60 | 98.2 | | py yes; C as above |
| subsystem `_radius` | scalar | 32.4 / 21.1 | 1.94 / 3.13 | 105.5 | | py yes; C as above |
| shield `_is_on` | scalar | 31.0 / 19.3 | 1.86 / 2.86 | 107.2 | | py yes; C as above |
| shield `POWER_MODE` | class default | 31.9 / 20.1 | 1.91 / 2.98 | 129.9 | | py yes; C as above |
| hull `_position` | point | 68.0 / 57.0 | 4.08 / 8.44 | 239.0 | | yes (≤ 5 d py, 3.5× body) |
| bank `_target_offset` | point (OwnedOffset) | 68.9 / 57.3 | 4.13 / 8.48 | 315.8 | | yes |
| kid `_parent_subsystem` | ref | 41.0 / 29.2 | 2.45 / 4.33 | 156.5 | (p_ref 157) | py yes; C 4.33 > 4 (this run's d) |
| ship `_hull` | mount ref | 40.0 / 28.5 | 2.40 / 4.22 | 156.2 | | py yes; C as above |
| hull `_children` | ref list | 58.4 / 47.7 | 3.50 / 7.07 | 441.5 | 1337 | yes (23×) |
| repair `_queue` | ref list | 55.0 / 43.9 | 3.29 / 6.51 | 437.2 | | yes |
| hull `_outer_shell_color` | vec | 62.9 / 51.7 | 3.77 / 7.65 | 152.6 | 1154 | yes (18×; 2.4× body now) |
| shield `_max_shields` | float list | 74.6 / 62.2 | 4.47 / 9.22 | 182.2 | 1289 | yes (17×; 2.4× body now) |
| shield `_ramp_fraction` | ramp | 95.9 / 84.8 | 5.75 / 12.57 | 530.0 | | yes |
| tube `_reload_timers` | float list | 33.5 / 22.1 | 2.01 / 3.28 | 136.5 | | yes |
| sensor `_known_objects` | id set | 93.1 / 80.8 | 5.58 / 11.96 | 214.5 | 1180 | yes (13×; 2.3× body now) |
| sensor `_probe_ids` | id list | 54.4 / 43.3 | 3.26 / 6.41 | 150.7 | | yes (2.8× body now) |
| repair `_cannot_complete_notified` | id set | 54.5 / 43.5 | 3.26 / 6.44 | 166.3 | | yes |
| torpedo system `_ammo_by_slot` | slot map | 34.6 / 23.3 | 2.07 / 3.46 | 286.9 | 1128 | yes (33×) |
| ship `_shield_hull_box` | hull box | 112.0 / 101.5 | 6.72 / 15.03 | 345.2 | | yes |
| nebula `_damage` | opt tuple | 53.3 / 43.3 | 3.19 / 6.41 | 136.4 | 1141 | yes (21×; 2.6× body now) |
| nebula `_spheres` | spheres (4) | 109.1 / 99.4 | 6.54 / 14.73 | 187.2 | | yes (1.7× body now) |
| nebula `_fbm` | vec | 57.6 / 46.8 | 3.45 / 6.93 | 142.7 | | yes (2.5× body now) |

- **Aggregates: every field holds** ≤ 8 × d from Python (the highest is
  the hull box, 6.72×).
- **"≥ 3× faster than today's `__get__`".**
  - Measured where a "Before" figure exists: 13-33×.
  - Inferred for the other fields: every one of their old bodies made at
    least one pybind11 read call (≈ 870 ns over a raw one, measured on
    `combat_get_ids`), so the old cost was ≥ body now + 870 ns, and the
    bound holds.
  - Against the slow body as it is NOW (stricter: that body already uses
    the raw bindings), seven aggregates read 1.7-2.8× faster, not 3×.
    The tool prints those as "NO".
- **Points hold** (4.1× d from Python).
- **Scalars and refs hold from Python.** This run, from C, they read
  2.6-3.1× / 4.2-4.3× of a low d (6.8, against 8.2-8.9 in the earlier
  runs). Their C reads (17.6-21.1 / 28.5-29.2 ns) are unchanged from
  those runs, which held (§11.3 table above). Task 6b changed neither
  read. So this is the (d) baseline's noise on a shared Debug machine,
  not a regression. A Release run should settle it.

### 11.4 Behaviour changes

§8 lists them all (items 1-9), and none changes a stock fight. In short:

- reads are normalised: floats, bools, tuples, frozensets and fresh points;
- a write the row cannot hold is refused at the setter and counted
  (`setter_refusals`, 0 in stock);
- a malformed mod colour keeps the default;
- `_shield_hull_box` is always present (None when unset);
- the -2 referent sits in the keep, so a stale handle raises
  AttributeError;
- an off-main owned write beats a later main-thread write at the drain;
- Tasks 4 and 5 have their own items (8, 9).

Task 6 adds two, both on test-bug paths only:

- a torpedo whose put met a stale referent is put again only after the
  table is cleared (`_k3_refused`, §8 item 9);
- an encoder `_Unrepresentable` in `_torp_push` is now a bug that escapes
  (the setters validate every value), where it used to set the row's
  "unrepresentable" bit. The kernel's rule for that bit stays.

Task 6b adds one, for a caller's misuse only: the raw read bindings take
positional arguments only (pybind11 also took `handle=`, `field=`; no
caller passed them), and a wrong argument count raises TypeError, as
pybind11's did.

### 11.5 Inputs for the threading stage (stage T)

The off-main machinery is correct only **under the GIL**, with one caveat
that holds under the GIL too (final review L2):

- **A multi-call row write can be seen torn at an eval breaker, GIL or
  not.** The drain applies an `OwnedRefList` write as `combat_set_ids`,
  then builds and stores the side list; `OwnedRampField` writes two lists,
  `OwnedHullBox` three calls. A worker overlaying that field in the gap
  hands back the new ids next to the old side list: a spurious
  `owned_ref_counts()["ref_list_mismatch"]` and one log line, the replayed
  entry then gives the right value. Reachable only by an off-main reader
  racing a drain of the same field; stock never does. Stage T: make the
  row write one call or count nothing on the shadow path.

- The flags are plain globals: `_owned_pending`, C's `detail::g_pending`
  and `g_main_ident`. They need atomics: release after the append, acquire
  before the scan. `g_main_ident` should be set once, at configure.
- `tuple(_pending_pushes)` races the drain's `popleft`. Free-threaded, a
  deque iterator raises.
- The `_queued_view` shadow copies `obj.__dict__` while the drain's
  `_write` updates it.
- Multi-call row writes can be seen torn (Task 2 re-review R6; see the
  caveat above): `OwnedRefList`, `OwnedRampField`, `OwnedHullBox` and
  `_OwnedMemo`.
- Nothing to add for the C reads on a free-threaded build: `owned_descr.cc
  row_read` and `getters_owned.cc fast_dict` already return to the Python
  body under `Py_GIL_DISABLED`, so the flag needs no branch there. The
  real item is the Python bodies' plain `_owned_pending` global (the
  atomics item above). The Python and C flags are set in ONE binding call
  (`owned_set_pending(on, ident, globals())`, final review N1).
- An off-main owned write beats a later main-thread write (§8 item 7).
- An off-main read of `_max_ready` sees the old-length slot lists: the
  resize is a drain side effect, not a queued write.

### 11.6 Owed at the end of 7b, and parked findings

**Owed** (plan Final; standing consent for the first two):

- the golden A/B against the 7e tip, zero diff expected;
- 7b's launch tier (plan Final §3), including the two launch tests Task 4
  fixed (`test_native_off_lock_stress`,
  `test_native_combat_weapons_mirror`) and the one it edited
  (`test_native_motion_mirror`);
- the bench over the real hot names: done (Task 6b, §11.3); a Release
  run is still owed, because this machine's Debug (d) baseline moved
  6.8-8.9 ns from C between runs;
- at the end of stage 7: the census, the Release perf at 128 ships, the
  merge gate and Mark's live check (§10).

**Parked** (recorded, not fixed):

- **Part-key bumps at the drain.** OwnedPoint and OwnedRef with
  `part_key` do not bump the part generation on the drain's row-less
  branch (`_store_rowless`). That branch is unreachable: forget_rows
  discards the queue.
- **7c and the audit tests.** `test_native_combat_mirror`'s audit-bypass
  tests use the mirrored `ShipClass._stationary`. 7c converts it, so 7c
  must pick another stand-in (Task 4 review N4).
- **Unused import.** `subsystems.py`'s `NativeRefField` import:
  removed in Task 6b.
- **The torpedo "unrepresentable" bit stays native.** The binding
  `combat_torp_set_unrepresentable` and the kernel's rule for the bit are
  kept: `test_native_projectile_geometry` pins the rule, and Python no
  longer sets the bit.
- **Kept on purpose.** `NativeRefField` (ai.py,
  `ShipClass._target_subsystem`, `ObjectClass._containing_set`; §6.8:
  startfire type-checks it), `NativeRefList` (`ConditionalAI._conditions`)
  (7c's or 7d's). `NotifiedSetField` is gone: it had no field since 3a, and
  its encoder is now the module function `_notify_ids`, used by
  `OwnedNotifiedSet` (final review N3).
