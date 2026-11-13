# Native App layer Stage 3b: weapons, owned by C++, no Python mid-kernel

**Status:** design, for Mark's approval. Branch `ws/native-app-stage3b-weapons`
(from the Stage 3a tip 40168cc02, worktree `.claude/worktrees/native-app-stage0`;
3a is built and reviewed, not yet live-checked or merged). Merges into the
project branch after 3a, after Mark's live check.

**Programme:** `2026-11-11-native-app-layer-programme-design.md` §4 item 3.
**Pattern:** `2026-11-13-native-app-stage3a-power-shields-design.md` (owned
fields, queued events).

Labels: **SDK-forced**, **our design**, **platform**.

## 1. Why, and Mark's two rulings

Stage 3 moves state out of Python so the sim can later be threaded. A part is
judged by **what still needs Python, or the GIL, while a native kernel runs**,
not by its saving now.

Mark's rulings, 2026-11-13:

1. **Delete the `DAUNTLESS_NATIVE_COMBAT=0` switch.** The in-game Python
   copies of the weapon kernels go; they survive only as frozen test oracles.
   Weapon "sleep" (`passive_weapons`) goes with them.
2. **Everything in 3b:** weapon field ownership, no Python in the charging
   and fire-control write-back, and no mid-kernel Python stop in beams or
   torpedoes either.

Standing contract (Mark, 2026-11-13): the **original Appc** is what we abide
by. A Python override or patch of an engine method was never seen by BC's
engine, so a native path that ignores one is the faithful path. No gate or
hand-back survives only to honour an override.

## 2. Where the weapon kernels need Python today

Recon 2026-11-13 (file:line in the two recon reports; the summary here is
what the design acts on).

| Kernel | Python inside or around it today | Stock play reaches it? |
|---|---|---|
| **K0** charging / reloading | (a) **Write-back**: every charge, cooldown, reload slot, ready count, depleted and firing write is applied into `__dict__` by `combat_write_apply.cc`, and a `WakeField` write wakes a sleeping weapon (`passive_state.wake` → `passive_weapons.on_wake`). (b) **RUN_PYTHON** hands a weapon or a whole ship to `UpdateCharge` / `UpdateReload` / `passive_weapons.advance` for nine reasons. (c) **Stand-downs** run the whole Python walk: `off` (the switch), `audit`, `nested` | (a) yes, every tick. (b), (c): 0 in every measured stock fight (SIG-173, C-259) |
| **K1** fire control | **Write-back** of every leaf and system field (fire timer, depleted, firing, targets, held target, target list, group-fire state, tube launch slots, ammo), plus `walk.materialise` building a `TGPoint3` per walk during the apply. No Python copy (native only already) | yes, every tick |
| **K2** beams | (a) **Write-back** of dwell, stops, the offline system stop. (b) **ASK** records: `is_dead`, `can_detect`, `aim_point`, `shields_block`, `bubble`, `resolve_hit`, `bank_step`, `blocker` (Python answers mid-walk, then `_heal_part_slots` and a context resend). (c) **CONTACT** (a pulse the native damage path refused → Python `apply_hit`). (d) **SYSTEM_STOP / BANK_STOP / RUN_PYTHON** (a ship or bank stepped in Python) | (a) yes. (b)-(d): 0 in every measured stock fight; `blocker` never measured |
| **K3** torpedoes | **ASK** records: `frame`, `steer_point`, `guide`, `shields_block`, `bubble`, `resolve_hit`; a **hit hand-back** to Python `apply_hit`; whole-step fallbacks | 0 measured (the last stock ASK, `steer_point unattributed`, went native in round trips). `resolve_hit` and `guide target_not_in_scan` are plausibly reachable (§4.3) |
| **K4** eligibility | whole-call fallback to `damage_eligibility.select_eligible` | 0 measured |

So in stock play the kernels already decide alone. What blocks threading is
the **write-back** (every tick) and the **existence** of the hand-back
protocols (each needs Python and the GIL available mid-kernel, even when
unused).

## 3. Weapon fields: owned by C++

### 3.1 Which fields

Every weapon field a kernel writes (K0, K1, K2; K3 writes only torpedo
fields, K4 nothing):

- **Energy weapons** (PhaserBank, PulseWeapon, TractorBeam): `_charge_level`,
  `_beam_on_countdown`, `_depleted`, `_firing`, `_fire_timer`, `_dwell`,
  `_target`, `_target_offset`; PulseWeapon `_cooldown_remaining` and its
  charge watcher's value.
- **TorpedoTube:** `_reload_timers`, `_reload_advanced_at`, `_num_ready`,
  `_firing`, `_last_fire_time`, `_fire_timer`, `_depleted`, `_target`,
  `_target_offset`.
- **TorpedoSystem:** `_last_system_fire_time`. **TorpedoAmmoType:**
  `_available`.
- **WeaponSystem** and subclasses: `_target_list`, `_held_target`,
  `_held_offset`, `_fire_held`, `_force_update`, `_group_fire_mode`,
  `_last_weapon_idx`, `_last_group_fired`. **TractorBeamSystem:**
  `_next_emitter_index`, `_was_firing`, `_engage_state`.

The plan's first task re-derives this list from the kernels' write logs
(`k0_field`, the K1 and K2 write names) and adds any it missed.

### 3.2 How (our design)

3a's `OwnedField` family, extended:

- **Refs** (`_target`, `_held_target`): an `OwnedRef` reads the row's
  handle and returns the object from `native_combat._registry` (`None` for
  -1). **Ref lists** (`_target_list`): an `OwnedRefList` reads a **tuple** of
  objects. SDK readers (`IsInTargetList`, `GetNumTargets`) only read.
- **Offsets** (`_target_offset`, `_held_offset`): read back as a fresh
  `TGPoint3` or `None`, built at the getter (programme §5.4: points stay
  Python values, C++ builds them when a getter returns one). This deletes
  `walk.materialise` from the apply.
- **Slot lists** (`_reload_timers`, `_reload_advanced_at`): `OwnedFloatList`
  (tuple reads, `set_at`).
- **The pulse charge watcher:** adopted like 3a's shield watchers, its value
  owned by the weapon's row (today it is adopted through `_owner` and
  mirrored as `_watch_value`).
- **Property-copy writes at ship build** (`ships.py:1715-1742`) go through
  the descriptors, as 3a's pre-registration rule already allows.

Then the write-back goes: K0, K1 and K2 write the mirror only.
`combat_write_apply.{h,cc}`, the Python reference `apply_writes`, the
`_ApplyKinds` / `_quiet_setter` machinery and the lean K0 apply are deleted
once nothing writes a Python field. The K1 / K2 / K0 queue entries
(FIRE_SOUND, WEAPON_FIRED, LOOP_STOP, TORPEDO_RELOAD, WATCH, ...) are
unchanged: they are already delivered after the kernels.

**Exception: damage writes (our design, as 3a §3.4).** A K2 pulse and a K3
hit run the native damage chain, whose writes are `_condition`,
`_threshold_state` and condition-watcher values: plain `NativeField`s, much-read
state that Stage 3d owns. Today K2 applies them mid-walk inside
`combat_k2_next`. In 3b they are **collected and applied in one batch after
the kernel**, then their queue entries appended (rule F5), exactly as 3a does
for the repair piece. No kernel reads them back from Python (the walk reads
the mirror). So `combat_write_apply` survives, for damage writes only, until
3d; the non-kernel damage calls (`_dmg_call`) keep using it too.

**3a's hazard, fixed by deleting it:** `_quiet_setter` treats an owned field
as a plain `__dict__` store, which would write shadow copies an owned getter
never reads. With the applier gone there is no such store.

### 3.3 Refs to an object the mirror cannot name (our design)

Today a ref field stores -2 in the row for a referent the mirror cannot name
and keeps the real object in `__dict__`. An owned ref keeps that behaviour:
when the row holds -2, the object stays in `__dict__` and the getter returns
it; otherwise the getter resolves the handle. So `GetTarget`,
`IsInTargetList` and `GetNumTargets` see exactly what they see today
(SDK-forced). A ref list stores its unnameable members the same way.

A **dropped row** (`_drop`) stays as today until 3e deletes `_drop`: the
object keeps its last values in `__dict__` (3a's hand-back), and the kernels
treat it as row-less. For a weapon that means it is not charged or fired
**until it has a row again**, which is K1's behaviour already
(`k1_no_fire stale_row`). §4.4's "this tick" outcomes repeat each tick while
the cause lasts.

### 3.4 Weapon sleep goes (Mark's ruling 1)

Sleep is decided only by Python; K0 never puts a weapon to sleep and charges
every weapon each tick. With the switch gone, nothing live puts a weapon to
sleep. Deleted: `engine/appc/passive_weapons.py`, `engine/appc/passive_state.py`
(weapons are its only user), `WakeField` / `NativeWakeField`,
`_passive_asleep`, `_passive_at_rest`, `_passive_on_wake/_sleep`, the
per-ship `_passive_weapons` registry, `DAUNTLESS_PASSIVE_STATE` and
`DAUNTLESS_PASSIVE_AUDIT`. CLAUDE.md's "Passive subsystem state" row is
rewritten or removed.

## 4. No Python mid-kernel

### 4.1 The rule (our design; K1's precedent)

Fire control already did this: its former hand-backs became the counted
no-fire `k1_no_fire`, logged once. 3b applies the same rule to every K0, K2,
K3 and K4 hand-back:

> A case the kernel cannot decide is a **counted refusal** with a **stated
> native outcome**, logged once per reason. It never hands work to Python.

Each reason keeps its counter (the existing `k0_python_reasons`,
`k2_ask_queries`, ... renamed to `*_refusals`), so a regression shows in
the profiler report and the tests, as `k1_no_fire` does.

### 4.2 Override-only gates: deleted

Deleted outright, with their driver code (they honour Python overrides,
which the Appc contract does not):

- K2 `python_candidates` / `_k2_python_candidates` (blocker, BB:122-123);
  `python_ships` / `_k2_python_ship` (`Overridden`); the `not_ok` CONTACT
  gate that exists for `combat.apply_hit` spies (`_kdmg_apply_hit_stock`).
- Damage fallbacks for a non-stock `_DMG_SHIP_NAMES` (`dmg_ship==0`) and
  subsystem class overrides (`DMG_PYTHON`, `_dmg_class_of`).
- K3 `target_not_in_scan`'s class check (§4.3).
- The dead K0 `override` / `audit` reasons.

Tests that relied on spying `combat.apply_hit` observe the queued
`HIT_PRESENT` / `WEAPON_HIT` entries instead.

### 4.3 Stock-reachable cases: answered natively

- **K2 `is_dead` on an object with no real `IsDead`** (a planet as a
  script-set target): native answer "dead", as K1 already rules (K1C:87-92)
  and as Python's truthy stub answered.
- **K2 `shields_block` on a non-ship target:** native "no shields block",
  as `feed_shields_block` already answers (BF:107-113).
- **K3 `resolve_hit` for a hit outside the viewing set:** the K3 context
  sends every scan set's view offset, as `_K2PhaserContext` already does
  (NC:6543-6547). Data, no ask.
- **K3 `guide` for a target outside the scan:** read the target's row
  (transform, dead flag, velocity, `has_real_is_dead`) directly; no class
  check.

### 4.4 Representability cases: refusals with an outcome

The rest are cases the mirror cannot represent: a row that is gone or
unnamed, a malformed list, a zero semi-axis, an unknown weapon kind. None is
reached in stock play (every one measured 0). Each becomes a counted refusal
with this outcome (our design; the outcome is the do-nothing one, as
`k1_no_fire` chose):

| Kernel | Case | Outcome |
|---|---|---|
| K0 | any RUN_PYTHON reason (`no_row`, `not_weapon_system`, `stale_row`, `slot_heal`, `power_level`, `parent`, `unrepresentable`, `unknown_kind`, `watcher`) | that weapon (or ship) is not charged or reloaded this tick |
| K2 | `can_detect` unanswerable | treated as not detected: the bank stops as for a lost target |
| K2 | `aim_point` unanswerable | the bank does not fire this tick |
| K2 | `bubble`, `resolve_hit` unanswerable | the pulse misses |
| K2 | `blocker` unanswerable (`NeedPython`) | the beam is treated as unblocked (today's drawn-feed rule) |
| K2 | CONTACT (pulse refused by the damage path) | the pulse is not applied |
| K2 | SYSTEM_STOP / BANK_STOP / RUN_PYTHON / `bank_step` | that ship's or bank's beam step is skipped this tick |
| K3 | `frame`, `steer_point`, `guide`, `shields_block`, `bubble` unanswerable | the torpedo flies on its current velocity this tick, no hit test |
| K3 | hit hand-back | the hit is not applied; the torpedo is spent |
| K4 | whole-call fallback | no subsystem is eligible for that hit (hull only) |

`slot_heal` deserves a note: it fires when a script changes a tube's
`MaxReady`. With owned slot lists, `SetMaxReady` resizes the row's lists in
the setter, so the kernel never meets a mismatched list and the reason
should never fire.

### 4.5 Stand-downs and the switch

- `off` goes with the switch (Mark's ruling 1). `DAUNTLESS_NATIVE_COMBAT`,
  `_switch` and every branch on it are deleted, wherever they are: the
  weapon files (`host_loop.py`, `projectiles.py`, `damage_eligibility.py`,
  `combat.py`) and also the sensor queries (`sensor_detection.py`,
  `sensor_occlusion.py`), `subsystems.py` and `objects.py`. Those become
  always-native, as fire control already is.
- **Damage for non-kernel callers is not changed in 3b** beyond the deleted
  override gates (§4.2). The SDK's `SetCondition` / `DamageSystem`,
  collisions, `AddDamage` and the death splash keep their Python path
  (`combat._apply_hit`, the `_set_condition` and `DamageSystem` bodies) for a
  call the native chain refuses for representability, so an SDK-forced call
  never becomes a silent no-op. That path is condition state, owned in 3d.
- `audit`: `DAUNTLESS_NATIVE_AUDIT=1` stops standing the kernels down; it
  keeps auditing the mirror fields that still have a Python copy (3a's
  rule: owned fields leave the audit).
- `nested`: cannot happen with no RUN_PYTHON; deleted.

### 4.6 Whole-step stand-downs and the step scan (our design)

K3 and K4 read the step scan (`step_scan_ships`), and today one ship the
scan cannot represent makes the whole scan fall back, so the whole K3 or K2
step runs in Python. With no Python step, "skip the whole step" would let
one bad ship stop every torpedo in the scene. So:

- The scan's **override reasons go** (`unseen`, `instance_patch`,
  `_STEP_SHIP_PATCHES`), under the Appc contract.
- A ship the scan cannot represent is **left out of the scan, counted**:
  per ship, not per step. Torpedoes aimed at it fly on their current velocity
  and hit-test nothing on it, as §4.4 says for a K3 refusal. This is C++ work
  in `step_scan` and K3/K4.
- The other whole-step stand-downs (K2 `nested`, `instances`, `audit`; K3
  `plain_active`, `instances`, `scan`, `row`, `patched`) are deleted: they
  exist for tests, tools, the audit or patches. Tests and tools that need a
  scene build a real one.

### 4.7 What still runs in Python, all after the kernels

- Delivery of the queued entries (sounds, SDK events, spawns, damage
  reports, hit presentation), as today.
- K2's resting-contact presentation (`_k2_present_batch` →
  `hit_feedback.beam_contact`): post-walk, presentation only. Stays Python in
  3b; it could become a queue kind later.
- `_kernel_hits_landed` bookkeeping between kernels.
- The damage-write batch after K2 and K3 (§3.2), until 3d.
- **K3's torpedo write-back** after DONE (`_k3_apply`: `_age`, `_vel`,
  `_last_seen_target_pos`, `_last_target_vel`, `_mount_key`, the scan-table
  velocity; `_bubble_entry` in `_k3_walk`). Torpedo fields are motion-like
  and have their own readers (the torpedo feed, AI evasion), so they move
  with motion in **3c**, not 3b. It is post-kernel, so it does not stop the
  kernel.

After 3b no weapon kernel calls Python, or writes a Python object, while it
runs. What remains is after the kernels (the list above).

## 5. The oracles (Mark's ruling 1)

The Python copies move to `tests/helpers/` as frozen oracles, as Stage 2 did
with the render feed: the K0 walk (`UpdateCharge`, `UpdateReload`,
`ReloadTorpedo` and the passive walk as they are now), the K2 phaser step
(`_phaser_step_ship`, `_phaser_step_bank`, `_phaser_contact`,
`_phaser_aim_point`), the K3 `projectiles.update_all` body and K4's
`select_eligible`. The damage Python path is not frozen in 3b (§4.5): it is
still live for non-kernel callers. The kernel differentials keep comparing
against it as they do now. The differential tests (`test_native_k0_differential`,
`test_native_k2_differential`, `test_native_k3_differential`,
`test_native_k4_eligibility`, `test_native_damage_differential`,
`test_passive_weapons_differential`, ...) compare the kernels against the
oracles instead of against `=0`.

**The SDK-surface methods stay**, on the weapon classes: `GetChargeLevel`,
`SetChargeLevel`, `GetNumReady`, `IsFiring`, `IsInTargetList` and the rest
(SDK-forced). Only the per-tick Python step methods that no SDK script calls
(`UpdateCharge`, `UpdateReload`, `ReloadTorpedo`: 0 SDK callers) move to the
oracle. If the plan finds a non-SDK engine caller of one, that caller moves to
the native path or the oracle, whichever its purpose is.

Test burden: 42 test files set `DAUNTLESS_NATIVE_COMBAT=0`; each is rewritten
against an oracle or deleted where it only tested the switch.

## 6. Behaviour changes

- **Stock play: none expected.** Every hand-back the design removes was
  measured at 0 in stock fights, and the stock-reachable answers in §4.3
  match today's Python answers.
- **Not measured: K2 `blocker`** (beam blocking is newer than every
  measurement). The plan measures its refusal count in a headless stock
  fight before deleting the hand-back. If it is not 0, stop and bring it to
  Mark.
- **Dev only:** `DAUNTLESS_NATIVE_COMBAT=0`, `DAUNTLESS_PASSIVE_STATE=0` and
  `DAUNTLESS_PASSIVE_AUDIT` stop existing.
- **Mods:** a weapon subclass that overrides an engine method (`UpdateCharge`,
  `IsDead`, ...) is not honoured, as in BC.

## 7. Exit and verification

- Focused tests, the differential tests against the oracles, the tree guards
  and `ctest -R combat_` pass. The owned-field guard (3a) covers the new
  names.
- **Mark's live check:** a big Quick Battle; phasers charge, fire, drain and
  recharge (the weapons panel); pulse weapons fire on cooldown; torpedoes
  reload, fire and home, including across regions of a system; tractor
  beams engage; Manual Aim; beams blocked by a ship or rock between.
- A headless stock fight with the refusal counters printed (all 0), and the
  golden A/B: both are launches, so Mark's go-ahead first.
- One Release measurement at 128 ships, for the record.

## 8. Left to the builder

Task split and order (field ownership by kernel is a natural split: K0, then
K1, then K2, then K3/K4 asks, then the switch and oracles); the names of the
new descriptors and counters; how `OwnedRef` / `OwnedRefList` share code with
3a's descriptors.
