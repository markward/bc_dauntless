# Native App layer Stage 3e: close Stage 3 (no row-less objects, no `_drop`)

**Status:** built (Task 9, 2026-11-15); closed pending Mark's live checks and
the launches in §9. Design. Mark, 2026-11-14: "Onto stage e"; like-for-like Stage 3
parts need no spec or plan approval. Branch `ws/native-app-stage3e-close`
from `project/native-app-layer` 6958afe53 (release/0.4 + stages 0-2 + 3a-3d;
worktree `.claude/worktrees/native-app-stage0`). 3a-3d are built and
reviewed, not live-checked.

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 3:
"Stage 3 does not close until" `native_combat._drop` is deleted together
with every path that exists only for an object with no mirror row
(collisions `_tick_python`, the render feed's per-ship Python, 3c's motion
`no_row`/`dropped_ref` rows, row-less articulation and AI stamp) and 3d's
additions (`damage_python_calls()["no_row"]`, the roster handle-at-add item,
`combat_register` off the main thread).

Labels: **SDK-forced**, **our design**, **platform**. Recon 2026-11-14:
`.superpowers/sdd/3e-recon/report.md` (file:line for every claim) and 3d's
`sets_and_drop.md` / `census.md`. "nc" = `engine/appc/native_combat.py`,
"hb" = `native/src/host/host_bindings.cc`.

## 1. Why, and the inherited rules

Every Python fallback for a row-less object exists because the mirror can
lose a row (`_drop`) while Python keeps the object. The recon found no
`_drop` cause reachable in stock play: each is a stale handle (only a test's
`combat_clear` without `forget_rows` makes one) or a value a validating
setter would have refused. So 3e makes every cause impossible, then deletes
`_drop` and the fallbacks. Like for like: no stock behaviour changes except
§8; a moved golden or A/B expectation stops the task. Appc contract: a gate
honouring a Python override is deleted. Refusals are counted, logged once,
at the smallest unit, and read 0 in stock.

## 2. Make every `_drop` cause impossible (our design)

1. **Validate at the setter, raise `TypeError`, change nothing.** The 37
   remaining 3a/3b `OwnedField(...)` declarations become `OwnedScalar(...)`
   (3c/3d's validating kind). `NativeField.__set__`, `_OwnedAggregate.__set__`
   (OwnedFloatList, OwnedRampField, OwnedNotifiedSet, OwnedRef, OwnedRefList,
   OwnedOffset, EngageStateField), `NativeRefList` (incl. `NativeSlotMap`,
   whose AttributeError escapes today) and `NativeFloatList` (a tuple drops
   today) validate before any write, as `_OwnedValue.__set__` does. The two
   `set_at`s call `float()` before their `try`. `RampField` (dead: only its
   `_encode` is used) is deleted, its encoder moved to `OwnedRampField`.
2. **A stale handle raises.** `_call` and every `except ValueError: _drop`
   let the binding's `ValueError` propagate: a stale handle is a test bug
   (tests call `forget_rows` before `combat_clear`, as conftest does).
3. **`has_shields` is derived in C++** from the row's `_max_shields`
   (`sum > 0`, the expression of `subsystems.py:2244`), not from a Python
   `HasShields()` call (Appc contract: a patched `HasShields` no longer
   moves the native flag).
4. **Property rows get ok flags** for `MaxCondition`, groups and firing
   chains, as `power_props_ok` / `repair_props_ok` already do: a mod's bad
   hardpoint value is a counted refusal, not a dropped row. A subsystem whose
   Property has `MaxCondition_ok = 0` makes the damage chain refuse
   (`unrepresentable`, the Python body runs), since 3d's native
   `max_condition` reads it.
5. **Off-main `register` raises `RuntimeError`.** Queueing would leak the
   row (the finalizer captures `_nslot` at construction) and open a row-less
   window; no stock path registers off the main thread. A C++ tripwire
   (`compute_depth` atomic set by `released_compute`) makes
   `register_row`/`unregister_row` throw `std::logic_error` while a compute
   is released.
6. **Every unguarded off-main mirror write is queued** through one
   decorator (`_main_or_queue(label)`): `push_mount_order`, `push_arriving`,
   `push_set_members`, `push_set_frame`, `push_property`, `push_ids`,
   `push_field`, `reclassify`, `push_posed_parts`, `push_pulse_params`,
   `resolve_part_slots`, `push_globals` (recon §5). THE GIL RELEASE
   checklist (hb ~4449-4481) is corrected: it ticks `push_mount_order` as
   queued, which is false today.
7. **`COND_WATCH_FOREIGN` goes:** assigning anything but a plain
   `FloatRangeWatcher` (or None) to `_condition_watcher` /
   `_combined_watcher` raises `TypeError`. Stock only creates adopted
   watchers (`subsystems.py:1222-1250`); the SDK has no setter.

## 3. Class flags are class facts (our design; Appc contract)

The per-class `_flags` (nc ~3946-3986) are computed by `implements()`, an
MRO lookup that only tells a real method from the `TGObject.__getattr__`
stub; in stock they reduce to isinstance facts (recon §2, class scan):

| Flag | Becomes |
|---|---|
| `has_sensor_getter`, `has_cloak_getter`, `has_real_get_shields`, `dmg_ship` | `is_ship_class` (delete the flags and the now-unreachable "non-ShipClass with a real getter" branches) |
| `has_real_is_dead` | `is_damageable` = `isinstance(obj, DamageableObject)` at register (load-bearing: a Planet/Sun target reads dead, as the Python stub's truthy answer) |
| `has_parent_ship_getter` | deleted (1 for every subsystem) |
| `dmg_class == DMG_PYTHON` | impossible: `register` raises for a "Subsystem" row whose class is not a `ShipSubsystem` |
| `has_shields` | derived in C++ (§2.3) |
| `power_kind`, `is_repair_bay`, `weapon_kind`, `is_rock`, `is_meta_nebula`, `is_ship_class`, `has_posed_parts`, `arriving` | kept |

`_hidden_fields`: `Torpedo` is the one class with no row, by design (its own
torpedo table). `register` special-cases it; any other class hiding a
mirrored field raises `TypeError` at registration instead of silently
getting no row.

## 4. Delete `_drop` and every row-less fallback (our design)

With §2-§3 done, `_drop` has no caller. Deleted with it: `_drop_queued`,
`_hand_latch_to_python` (+ `sensor_detection._py_set_latched`),
`_hand_collision_state_to_python` (+ collision_state's keyless `__dict__`
names), `_repush_referrers`, `_unname_owned_referrers` and the `_unname`
methods, `_k2_drop_epoch`, `combat_effect_rebind`, `push_player`'s -1 for a
row-less player, `k1_no_fire["dropped"]`. `hand_back_owned` stays
(`forget_rows`).

Row-less consumers deleted:

| Consumer | Today | After |
|---|---|---|
| Collisions | no-key branch → `collisions._tick_python`, `python_frames` | deleted (snapshot-refusal path kept); oracle `tests/helpers/collision_oracle.py` and per-pair helpers kept |
| Render feed | `_split_rowed` sends row-less ships to the per-ship Python bodies | deleted from each split; `force_python` kept for the SPV preview and forced glow; `_live()` kept (§6) |
| Motion | PYTHON_ROW `NoRow`/`DroppedRef` → `_step_ship_motion`; row-less rock → `drift.step` | counted refusals (`motion_refusals["no_row"]`, `["dropped_ref"]`: the ship holds still that tick); `motion_python_rows` deleted; `_step_ship_motion` / `drift.step` live use goes (oracles kept) |
| Articulation | row-less → `articulation.tick_ship`, `articulation_python_ticks` | a counted refusal (`articulation_refusals["no_row"]`) |
| AI stamp | row-less ship walked every tick, `roster_refusals()["no_row"]` | kept as a counted refusal (the AI walk needs Python anyway; a row-less ship's tree is not walked) |
| Damage | `damage_python_calls()["no_row"]` → Python body | deleted key; a row-less target is a counted refusal (`damage_refusals["no_row"]`), the call does nothing (only `forget_rows` or a test fake can reach it); a type row-less by design (Torpedo, DebrisChunk) runs the Python body, counted `by_design` (§6) |
| K1 | `k1_no_fire["no_row"/"tractor_row"/"dropped"]` | `dropped` deleted; `no_row`/`tractor_row` stay counted refusals |
| Tractor | `row_less` count | stays a counted refusal |

The damage Python bodies stay: they serve `class`, `unrepresentable`,
`reentrant` and every pre-configure call (§6). The sensor `_py_*` bodies
stay (every kernel `fall_back`). The kernels' `kRefUnrepresentable` and
"no row" refusal counters stay as defensive refusals (after 3e a -2 means a
never-registered test fake).

## 5. Rosters without Python objects (our design)

The native rosters INCREF every member of every reached set and read
`__dict__["_nslot"]` per row per stage per tick (hb ~6309-6527). 3e makes
the handle index data:

1. `si::ObjInfo` gains `int64_t handle = -1`; the facade's `on_added`
   passes `_nslot` (or -1); a new `set_index_set_handle(obj, h)` binding is
   called by `register` after the row exists (a no-op when no set holds the
   object); `forget_rows` calls `set_index_clear_handles()`. Under
   `DAUNTLESS_SET_INDEX_AUDIT` the index handle is asserted equal to
   `_nslot`.
2. A roster member is plain data (`Member{key, handle, ship, rock}`), no
   INCREF. Motion, drift, tractors and publish touch no PyObject.
3. A motion stop that needs the object (`WARP_ROW`, refusal logging)
   resolves the handle through the weak `native_combat._registry` in Python.
   Ruling: a ship collected mid-walk is still stepped natively (its row lives
   until the next drain; frees are deferred and no drain runs inside a
   stage); only its Python hand-off is lost. Cost if wrong: such a ship's
   in-system warp step is skipped one tick.
4. The AI roster INCREFs lazily, only admitted rows, inside `next()`, taking
   the handle from the index (replacing `ship_row`'s three dict reads).
5. The subsystem stage's roster moves to the native handle roster; the
   Python `iter_non_rock_ship_sets` + `_handle` path and its patch gate
   `_roster_is_stock` are deleted (Appc contract).

Rules kept (SDK-forced or today's): set order = `g_kSetManager._sets`
copied at walk start; dict slot order with multiplicity, snapshotted when
the walk reaches the set; flags and handles read when the row is scanned;
after a stop rows [0, stop] stay and the rest of the set is rescanned; a
LEAVING entry is a member until the pop.

## 6. What stays, and why "Stage 3 closed" still holds

- **The pre-configure mode** (the first mission load runs before
  `configure()`): descriptors write `__dict__`, damage runs the Python
  bodies uncounted, the render feed's `_live()` is False. Ruling: accepted
  and documented, not changed in 3e: moving `configure()` earlier changes
  the load path and needs a measurement and Mark's ruling. Cost if wrong: a
  later lifecycle change.
  **Status (2026-11-18): retired by Stage 7a**
  (`2026-11-17-native-app-stage7a-configure-first-design.md`). Mark ruled
  on 2026-11-17 that `configure()` moves before the first load: it now
  runs in `setup_sdk`. Every descriptor reads its row, and every native
  entry raises before `configure()`. The render feed's `_live()` is
  deleted. The first-load timing A/B and the launch batch are owed at the
  end of 7a.
- **`forget_rows`** (tests only) is the one remaining producer of a LOST
  row; after 3e a leaked object hits a counted refusal or raises, which is
  the right signal.
- **Row-less by design: Torpedo and DebrisChunk** (corrected in the final
  fix wave, final review I1). A Torpedo has no Object row (§3: its own
  torpedo table mirrors it); a `debris_chunk.DebrisChunk` (a severed hull
  part's collision body) is no `ObjectClass`, so it never registers. Both
  are named in one place, `native_combat._rowless_by_design`, an
  isinstance class fact (never a check for a Python override: the Appc
  contract). A damage call on one is not a lost row: it runs the kept
  Python body, counted `damage_python_calls()["by_design"]`, as before 3e.
  A chunk struck in a collision reaches this in stock play whenever
  layered hull damage severs a part (its `_apply_hit` presents the impact
  and posts `ET_WEAPON_HIT`; its hull damage is a no-op).
- Stage 3's exit criterion is met when `_drop` and the §4 consumers are
  gone; the programme spec §4 item 3 records Stage 3 as closed (pending
  Mark's live checks of 3a-3e).

## 7. Tests

- Tests calling `_drop` directly (86 calls in 33 files) are rewritten to
  the new contract: a bad write raises (assert `TypeError`), a stale handle
  raises (`ValueError`), a row-less object is made with `forget_rows` and
  meets a counted refusal.
- Pin first, then delete: the stock-counter tests gain `python_frames`
  (collisions) and the render feed's Python-ship count at 0, and every new
  refusal key at 0.
- New: setter validation per kind; `has_shields` native vs the Python
  answer; Property ok flags; off-main `register` raises and the tripwire
  throws; each decorated push queues off-main; the roster yields handles
  with no INCREF (refcount unchanged across a walk) and the same order as
  today (A/B on the stock scenes); the subsystem stage's native roster
  order equals the Python one.
- Kept: every frozen oracle; collision, motion, articulation and render
  differentials (their Python arms run the oracles).

## 8. Behaviour changes (none reachable in stock play)

1. A bad write to any mirrored field raises `TypeError` and changes nothing,
   instead of dropping the object's row.
2. A stale handle raises `ValueError` instead of dropping the row.
3. A row-less ship (only via `forget_rows` or a test fake) holds still /
   is not articulated / takes no damage, counted, instead of running Python.
   A target row-less BY DESIGN (Torpedo, DebrisChunk: §6) is unchanged: its
   damage call runs the Python body (counted `by_design`), so a severed
   chunk's collision hit keeps its impact feedback and `ET_WEAPON_HIT`.
4. A patched `HasShields` no longer moves the native shield flag.
5. Assigning a foreign condition watcher raises `TypeError`.
6. A class other than Torpedo that hides a mirrored field raises at
   registration.
7. Off-main `register` raises `RuntimeError`.
8. A mod Property with a non-numeric `MaxCondition` / groups / chains is a
   counted refusal instead of a dropped row.

## 9. Exit criteria

- `native_combat._drop` is gone: `grep -n "def _drop(" engine/appc/native_combat.py`
  finds nothing (a bare `"_drop("` grep also matches the unrelated
  `torpedo_row_drop`, `projectiles._scan_drop` and `camera_modes`'
  `_needs_drop` / `_compute_drop`); no lost-row fallback calls Python (a
  type row-less by design runs its Python body, counted `by_design`: §6);
  every refusal counter reads 0 in the stock scenes, and so does
  `by_design`, only because no golden scene severs a part; no golden or
  A/B expectation moved.
- Owed to Mark (launches): `tests/host` files touched, a headless stock
  fight with the counters, `tools/golden_ab.py` base 6958afe53 vs head, one
  Release measurement at 128 ships against SIG-230 (the roster INCREF
  removal and 3d's owned getter reads), his live check of 3a-3e.
