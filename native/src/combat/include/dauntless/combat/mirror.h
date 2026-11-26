#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

#include "dauntless/combat/defensive_cloak_state.h"
#include "dauntless/combat/object_members.h"
#include "dauntless/combat/nebula_density.h"
#include "dauntless/combat/nebula_state.h"
#include "dauntless/combat/radiation_state.h"
#include "dauntless/combat/profile_eval.h"
#include "dauntless/combat/property_members.h"
#include "dauntless/combat/sensor_state.h"
#include "dauntless/combat/subsystem_members.h"
#include "dauntless/combat/torpedo_table.h"
#include "dauntless/transform_store.h"

// The native combat mirror: one row per Python object the sensor-detection
// kernel reads (ObjectClass, Subsystem, SubsystemProperty, Set, radial
// Profile; since Stage 5c also every AI node and TGCondition, the AI walk's
// rows). Python keeps the rows in sync by setter calls; the kernel reads
// them with no Python crossing. Every field is named after the Python
// attribute it mirrors (field_name()).
//
// Handles are int64 (THE HANDLE LAYOUT, C runtime phase 2 Task 5; our
// design):
//
//   bits  0-31  index       the row's slot in its kind's table
//   bits 32-55  generation  24 bits, wrapping (kHandleGenMask)
//   bits 56-62  kind        7 bits: up to 128 kinds (kHandleKindShift)
//   bit  63     sign        0 for every handle; -1 is "none" and
//                           kRefUnrepresentable (-2) a stored marker
//
// As in TransformStore the generation bumps on free AND on reuse, so a stale
// handle fails at once (a slot must be reused 2^23 times before a handle of
// it can come back). A stale or wrong-kind handle throws
// std::invalid_argument (Python ValueError). A reference STORED in a row (a
// ref field, a ship list) is re-checked at read time: a ref to a since-freed
// row reads as none (-1), never as the row that reused its index.
// kRefUnrepresentable (-2) is stored and read back as is.
//
// Until Task 5 the kind was 3 bits at 60 (all 8 used) and the generation 28.
// Every decoder reads the layout through the constants and helpers below
// (handle_kind, handle_is_kind, handle_index): mirror.cc, THE ROW OBJECT
// TABLE (native/src/host/combat_write_apply.h, namespace rowobj) and the
// host's readers; Python reads _dauntless_host.COMBAT_KIND_SHIFT
// (native_combat._KIND_SHIFT). For a non-negative handle `h >> 56` IS its
// kind (bit 63 is 0), so `(h >> kHandleKindShift) == kind` is exact and
// false for every negative value.

namespace dauntless::combat {

constexpr int kHandleKindShift = 56;
constexpr std::int64_t kHandleKindMask = 0x7F;
constexpr std::uint32_t kHandleGenMask = 0x00FFFFFFu;
constexpr std::int64_t kHandleIndexMask = 0xFFFFFFFFLL;
constexpr int kHandleKindLimit = 128;

// A handle's kind field (any value: a negative one gives a meaningless
// field, so test `h >= 0` first or use handle_is_kind).
constexpr std::int64_t handle_kind(std::int64_t h) {
    return (h >> kHandleKindShift) & kHandleKindMask;
}
// `h` is a handle (non-negative) whose kind field is `kind`.
constexpr bool handle_is_kind(std::int64_t h, std::int64_t kind) {
    return h >= 0 && (h >> kHandleKindShift) == kind;
}
constexpr std::size_t handle_index(std::int64_t h) {
    return static_cast<std::size_t>(h & kHandleIndexMask);
}

// The row kinds. Object..Condition have tables; Torpedo and Chunk (Task 5:
// named now, their tables come with their tracks, Tasks 11 and 12) have
// none yet, so register_row, valid() and every table visit refuse them.
// Later tracks append per-kind subsystem and property kinds BEFORE kCount
// (the layout has room for 128).
enum class Kind : int32_t {
    Object = 0, Subsystem, Property, Set, Profile, Ammo,
    // Stage 5c (spec R1): one row per ArtificialIntelligence node and per
    // TGCondition (engine/appc/ai.py), registered as the first statement of
    // its constructor (native_combat.register).
    AiNode, Condition,
    // C runtime phase 2 (Task 5): kinds with no table yet.
    Torpedo, Chunk,
    kCount
};
static_assert(static_cast<int>(Kind::kCount) <= kHandleKindLimit,
              "the handle's kind field is 7 bits");

// The kinds that have a table (rows can be registered).
constexpr bool kind_has_table(Kind k) {
    return static_cast<int32_t>(k) >= 0 &&
           static_cast<int32_t>(k) <= static_cast<int32_t>(Kind::Condition);
}

enum class FieldType : int32_t {
    F, I, Ref, Ids, Vec3, Spheres, Rows, IdLists,
    // An ordered list of doubles (a tube's per-slot reload lists).
    FloatList,
    // 4 doubles or unset (a beam's RGBA colour); set_fv / get_fv carry it.
    Vec4
};

enum class Field : int32_t {
    // Object: constructor data (read-only) and class flags (isinstance facts
    // computed at registration, the host's class_facts.h: is_meta_nebula
    // here; is_damageable and is_ship_class below; Stage 3e spec §3; the
    // rock flag is the record's own, rocks_native.h)
    xform_index, xform_gen, obj_id,
    is_rock, is_meta_nebula,
    // Object: mirrored attributes
    _dead, _dying, _hidden, _life_time, _containing_set, o_radius, _scale,
    _sensor_subsystem, _cloaking_subsystem, _hull,
    _fbm, _seed, spheres,
    // Object: weapon-fire inputs (phase 1b K1). has_posed_parts is 1 while
    // a part's current pose is off identity (native_combat._posed_flag);
    // is_damageable is isinstance(obj, DamageableObject): 0 makes a target
    // read dead (`hasattr(x, "IsDead") and x.IsDead()` on a class with no
    // IsDead is TGObject's truthy stub: a Planet or a Sun target);
    // _velocity is rebound on every SetVelocity.
    has_posed_parts, is_damageable, _velocity,
    _phaser_system, _pulse_weapon_system, _tractor_beam_system, _torpedo_system,
    // Object: what the K2 beam kernel reads (phase 2). is_ship_class is
    // isinstance(obj, ShipClass): the getters GetShields,
    // GetSensorSubsystem and GetCloakingSubsystem are ShipClass's alone in
    // the engine (a non-ShipClass's are TGObject's stubs), and the native hit
    // stands in for a ShipClass's only. _manual_target_offset is a TGPoint3
    // or unset. The hull box is _shield_hull_box = ((cx, cy, cz), (hx, hy,
    // hz)); hull_box_set is 1 only for exactly that shape, else 0 and the
    // two vectors read zero.
    is_ship_class, _target_subsystem, _use_target_offset,
    _manual_target_offset, _shield_subsystem, _shield_hull_box_center,
    _shield_hull_box_half, hull_box_set,
    // Subsystem
    _condition, _max_condition, _disabled_percentage,
    _destroyed, _radiation_out, s_radius, _parent_subsystem, _parent_ship,
    _property, _power_factor, _base_sensor_range, _known_objects, _probe_ids,
    _cloak_state,
    // Subsystem: class flags. weapon_kind: 0 none, 1 phaser system, 2 pulse
    // system, 3 tractor system, 4 torpedo system, 5 phaser bank, 6 pulse
    // weapon, 7 tractor beam, 8 torpedo tube.
    weapon_kind,
    // Subsystem: PoweredSubsystem
    _is_on,
    // Subsystem: WeaponSystem held-fire state (_target_list holds Object
    // handles in order, _children Subsystem handles in order, _ammo_by_slot
    // interleaved [slot, Ammo handle, slot, Ammo handle, ...] in dict order)
    _fire_held, _held_target, _held_offset, _target_list, _force_update,
    _last_weapon_idx, _last_group_fired, _firing_chain_mode, _group_fire_mode,
    _single_fire, _children,
    // Subsystem: TorpedoSystem (_selected_slot is -1 for None)
    _last_system_fire_time, _selected_slot, _ammo_by_slot,
    // Subsystem: leaf weapons (banks and tubes)
    _fire_timer, _firing, _charge_level, _max_charge, _min_firing_charge,
    _depleted, _normal_discharge_rate, _power_setting, _cooldown_remaining,
    _cooldown_time, _target, _target_offset, _num_ready, _max_ready,
    _last_fire_time, _immediate_delay, _skew_fire,
    // Subsystem: mount geometry and arcs (every subsystem has them)
    _position, _direction, _up, _right, _arc_width_lo, _arc_width_hi,
    _arc_height_lo, _arc_height_hi, _arc_set,
    // Subsystem: pulse projectile module, resolved by Python (ruling P6)
    launch_speed, lifetime, module_ok,
    // Subsystem: what K2 reads of a phaser bank (_length, _beam_on_countdown,
    // _dwell) and of a ShieldSubsystem (has_shields = sum(_max_shields) > 0,
    // derived by the mirror from _max_shields: read-only, Stage 3e).
    _length, _beam_on_countdown, _dwell, has_shields,
    // Subsystem: a beam emitter's visuals (the native beam feed reads them):
    // ten doubles, the prism side count, and the two RGBA colours the feed
    // uses (Vec4, unset when Python's value is not a 4-tuple of numbers).
    _length_texture_tile_per_unit, _phaser_width, _main_radius, _core_scale,
    _taper_radius, _taper_ratio, _taper_min_length, _taper_max_length,
    _perimeter_tile, _texture_speed, _num_sides, _outer_shell_color,
    _inner_core_color,
    // Subsystem: what the K0 charging kernel reads (native weapon state,
    // Task 3). _recharge_rate (energy weapons); _reload_delay and the per-slot
    // lists _reload_timers / _reload_advanced_at (tubes; written IN PLACE by
    // Python, each writer pushes the whole list after mutating);
    // _watch_checks (a pulse weapon's charge watcher's check count, pushed by
    // every check add/remove); _power_level (a PhaserSystem's, pushed only
    // when it is an index: a float level drops the row); _watch_value (that
    // watcher's `_value`, pushed by every commit of an owned watcher: the
    // old value of K0's WATCH entry, combat fire events Task 4).
    _recharge_rate, _reload_delay, _reload_timers, _reload_advanced_at,
    _watch_checks, _power_level, _watch_value,
    // Property
    MaxCondition, MaxCondition_set, _firing_chains, _groups,
    // Set
    ships, nebulae, mapped, profile, anchor, star,
    // Profile
    rows, full_concealment,
    // Ammo (TorpedoAmmoType)
    _unlimited, _available,
    // The launch deferral (spec 2026-11-02-combat-launch-deferral §4.1):
    // a tube's DamageRadiusFactor (Subsystem; ShipSubsystem's
    // _damage_radius_factor, the launcher's override); whether the ship is
    // sliding onto its warp-in placement (Object; warp_state.is_arriving,
    // FireDumb's hold); the ammo type's capacity (AddAvailable's clamp) and
    // its projectile module's launch as Python resolved it, per script
    // (Ammo; native_combat.push_ammo_launch): ammo_launch_state 0 not
    // cached yet, 1 cached, 2 no module (or no script); ammo_launch_speed
    // its GetLaunchSpeed().
    _damage_radius_factor, arriving, _max_torpedoes, ammo_launch_state,
    ammo_launch_speed,
    // Native damage (spec 2026-11-02-native-damage-design.md §4.1; damage.h
    // reads them). Subsystem: the threshold state machine's state
    // (_threshold_state: 0 operational, 1 disabled, 2 destroyed), the
    // invincible and critical flags, membership of its bay's repair queue
    // (_in_repair_queue, kept by subsystems._RepairQueue), the class's
    // damage rules (dmg_class: native_combat.DMG_*: 0 ShipSubsystem's leaf
    // predicates, 1 WeaponSystem's aggregate ones; every Subsystem row is a
    // ShipSubsystem's, native_combat.register), and each condition watcher's
    // check count (cond_watch_checks for GetConditionWatcher's,
    // comb_watch_checks for GetCombinedPercentageWatcher's: -2 no watcher;
    // the slot holds the watcher its C GetConditionWatcher made and adopted)
    // and committed `_value`. A ShieldSubsystem's faces:
    // _current_shields and _max_shields (written IN PLACE by Python, each
    // writer pushes the whole list) and the ramp fractions (_ramp_fraction,
    // 0.0 where Python holds None, and _ramp_set 1.0 where it holds a
    // float). Object: _hurtable (IsImmuneToDamage is `not _hurtable`); the
    // native chain stands in for the hit of an is_ship_class row only.
    _threshold_state, _invincible, _critical, _in_repair_queue, dmg_class,
    cond_watch_checks, comb_watch_checks, cond_watch_value, comb_watch_value,
    _current_shields, _max_shields, _ramp_fraction, _ramp_set,
    _hurtable,
    // Native damage in the kernels (Task 4): what K2's pulse reads of its
    // phaser bank (_max_damage, _max_damage_distance; its R_hit is
    // _damage_radius_factor above), and the ship's _invincible (o_invincible:
    // a Subsystem field has the name) and death splash (_splash_damage,
    // _splash_damage_radius), mirrored with every other hit input although
    // only Python reads them today (the death check and the splash, at
    // delivery).
    _max_damage, _max_damage_distance, o_invincible, _splash_damage,
    _splash_damage_radius,
    // Tractors native (fire control native only, M4, R7): the force step's
    // ship mass (Object; PhysicsObjectClass._mass, GetMass), a tractor
    // system's mode, firing edge, round-robin cursor and engage state
    // (Subsystem; TractorBeamSystem._mode, _was_firing, _next_emitter_index,
    // and _engage_state as engage_kind 0 None, 1 {"hold_point": p}, 2
    // {"tow_offset": p} with p as engage_point), and a powered system's
    // GetPowerPercentage / GetNormalPowerWanted (Subsystem;
    // PoweredSubsystem._efficiency, _normal_power: K0's holding tractor).
    _mass, _mode, _was_firing, _next_emitter_index, engage_kind, engage_point,
    _efficiency, _normal_power,
    // The SDK weapon routes (fire control native only, M8.2): a torpedo
    // system property's slot-0 script's launch, as an ammo type's
    // (Property; native_combat.push_slot0_launch): the script a tube with no
    // ammo type launches (_spawn_torpedo's `GetTorpedoScript(0)` fallback),
    // 0 not cached yet, 1 cached, 2 no module (or no script); its speed.
    slot0_launch_state, slot0_launch_speed,
    // Kernel M's inputs (native motion phase 2, Task 2). Those kernel M
    // also writes are OWNED by the row since Stage 3c (Python reads them
    // here; native_combat.OwnedField / OwnedPoint): _current_speed,
    // _current_angular_velocity, _drift_velocity,
    // _target_angular_velocity_setpoint; the rest are pushed by Python.
    // Object: ShipClass._current_speed;
    // four TGPoint3-or-None vectors (ShipClass._current_angular_velocity,
    // _drift_velocity, _target_angular_velocity_setpoint and
    // PhysicsObjectClass._angular_velocity), each with its read-only
    // <name>_state beside it (0 None or absent, 1 a TGPoint3, 2 anything
    // else: unrepresentable, kernel M refuses the row; an owned
    // point's setter never writes it), written by set_fv from 0, 3 or 4
    // doubles; _speed_setpoint as a FloatList ([] None, or [speed, dx, dy,
    // dz, frame]; owned since Stage 7c, its setter refuses anything else:
    // native_combat.OwnedSpeedSetpoint);
    // _angular_space (row default 1, DIRECTION_WORLD_SPACE; owned since
    // Stage 4d Task 4, the exact int Python wrote, kernel M reading 0 as
    // MODEL and any other int as WORLD, Python's `== MODEL_SPACE`); _static,
    // _stationary (owned since Stage 7c, an int); _insystem_warp_transit
    // (1 while a flight is set; owned since Stage 7c, the flight itself
    // kept in the ship's `_insystem_warp_transit_keep`:
    // native_combat.OwnedKeptPresence);
    // and _impulse_engine_subsystem. Subsystem:
    // PoweredSubsystem._power_percentage_wanted and ImpulseEngineSubsystem's
    // authored limits. (The motion class flags motion_stock,
    // motion_ies_stock and motion_pod_stock were deleted in Stage 3c: the
    // kernel reads the engine's own state, the Appc contract.)
    _current_speed, _current_angular_velocity, _drift_velocity,
    _target_angular_velocity_setpoint, _angular_velocity,
    _current_angular_velocity_state, _drift_velocity_state,
    _target_angular_velocity_setpoint_state, _angular_velocity_state,
    _speed_setpoint, _angular_space, _static, _stationary,
    _insystem_warp_transit, _impulse_engine_subsystem,
    _power_percentage_wanted, _max_speed, _max_accel, _max_angular_velocity,
    _max_angular_accel,
    // Object: what PhysicsObjectClass._velocity holds, beside its Vec3 (which
    // every kernel reads, unchanged): 0 never pushed, 1 a TGPoint3 (any
    // 3-double set_fv of _velocity sets it), 2 unrepresentable. Owned by the
    // row since Stage 3c (native_combat.OwnedPoint), whose setter takes only
    // a TGPoint3, so only a direct native write makes a 2. Kernel M's drift
    // reads `v.x` only on a 1.
    _velocity_state,
    // Object: whether PhysicsObjectClass._angular_space is SET (1) or
    // absent (0, the row value then 1: DIRECTION_WORLD_SPACE, its reader's
    // getattr default). Owned by the row since Stage 4d Task 4 (our design;
    // native_combat.AngularSpaceField): any set_i of _angular_space sets it
    // (a native write is a write); only Python's `del` clears it, writing
    // _angular_space back to 1 first. No kernel reads it.
    _angular_space_set,
    // Shields native (phase 6 A1, Task 3; subsystem_step.h THE SHIELD
    // PIECE). Subsystem: ShieldSubsystem._charge_per_second (written IN
    // PLACE by SetShieldChargePerSecond, which pushes the whole list) and
    // _charge_accum; its seven FloatRangeWatchers (_shield_watchers, made
    // and adopted by its C __init__; each check added or removed re-encodes
    // them, each value is the record's: subsystems_native.cc THE WATCHERS)
    // as shield_watch_ok
    // (1: seven stock watchers, each adopted by this generator at its index;
    // 0: anything else, the piece is Python's), shield_watch_values (each
    // watcher's `_value`) and shield_watch_checks (per watcher in order: its
    // check count, then (threshold, direction code) per check; code 1 an
    // upward check (FRW_ABOVE), 2 a downward one (FRW_BELOW), 3 either).
    _charge_per_second, _charge_accum, shield_watch_ok, shield_watch_values,
    shield_watch_checks,
    // Power native (phase 6 A1, Task 4; subsystem_step.h THE POWER PIECE).
    // Object: ShipClass._power_subsystem (the plant whose Update the stage
    // runs) and ShipClass._powered_consumers, the pump's consumers in attach
    // order (Subsystem handles; kRefUnrepresentable for one the mirror
    // cannot name; ShipClass._attach_subsystem pushes it after its append).
    // Subsystem, a plant (PowerSubsystem): its pools, conduit budgets,
    // interval clock, dispensed and wanted totals and breach latch, and
    // its two FloatRangeWatchers (_main_battery_watcher, then
    // _backup_battery_watcher) as power_watch_ok / power_watch_values /
    // power_watch_checks, encoded as the shield generator's seven are.
    // Subsystem, a consumer (PoweredSubsystem): its per-tick demand and
    // receipt (_power_wanted, _power_received), the cloak's reserve
    // snapshot (_backup_reserve), and the class values its draw reads
    // (POWER_MODE, DRAWS_DIRECT_FROM_MAIN, the cloak's
    // CLOAK_RESERVE_DRAIN_PER_SECOND; an instance write pushes, an absent
    // one reads the class's: native_combat.OwnedClassDefault). power_kind
    // is a class flag: which power rules the native pump applies to the class
    // (the host's class_facts.h power_kind: 0 PoweredSubsystem's, 1 TractorBeamSystem's
    // _wants_power, 2 CloakingSubsystem's, 3 a plant, -1 none of these).
    // Property: the five PowerProperty values PowerSubsystem._prop_f reads
    // every tick, each `float(value or 0.0)`, and power_props_ok (1: every
    // value converts; 0: the plant's piece refuses, counted). Written by the
    // template's own C setters (C runtime phase 2 Task 7,
    // properties_native.h), so a shared template's write reaches every
    // plant whose _property names it.
    _power_subsystem, _powered_consumers,
    _available_power, _main_battery_power, _backup_battery_power,
    _main_conduit_current, _backup_conduit_current, _interval_elapsed,
    _power_dispensed, _power_wanted_total, _breach_fired,
    power_watch_ok, power_watch_values, power_watch_checks,
    _power_wanted, _power_received, _backup_reserve,
    POWER_MODE, DRAWS_DIRECT_FROM_MAIN, CLOAK_RESERVE_DRAIN_PER_SECOND,
    power_kind,
    PowerOutput, MainBatteryLimit, BackupBatteryLimit, MainConduitCapacity,
    BackupConduitCapacity, power_props_ok,
    // Cloak and repair native (phase 6 A1, Task 5; subsystem_step.h THE
    // CLOAK PIECE, THE REPAIR PIECE). Object: ShipClass._repair_subsystem
    // (the bay whose Update the stage runs). Subsystem, a cloak
    // (CloakingSubsystem): its transition clock and length. Subsystem, every
    // one: ShipSubsystem._repair_complexity (GetRepairComplexity). Subsystem,
    // a bay (RepairSubsystem): its queue in order (_queue, Subsystem handles,
    // kRefUnrepresentable for a member the mirror cannot name; pushed by
    // subsystems._RepairQueue on every change), the members already told
    // ET_REPAIR_CANNOT_BE_COMPLETED (_cannot_complete_notified, a set of
    // Subsystem handles, sorted and unique), and is_repair_bay, a class
    // flag (1: a RepairSubsystem). Property: the RepairSubsystemProperty
    // values RepairSubsystem reads every tick, as GetMaxRepairPoints
    // (`float(v)`) and GetNumRepairTeams (`int(v)`) answer them (0.0 / 0 for
    // None), and repair_props_ok (1: both convert and fit; 0: the bay's
    // piece refuses, counted). Written by the template's own C setters (C
    // runtime phase 2 Task 7), so a shared template's write reaches every
    // bay whose _property names it.
    _repair_subsystem, _transition_elapsed, _transition_duration,
    _repair_complexity, _queue, _cannot_complete_notified, is_repair_bay,
    MaxRepairPoints, NumRepairTeams, repair_props_ok,
    // The motion law (kernel M), pushed by Python. Object: ShipClass.
    // _motion_vel, the velocity vector and the speed it was last stepped to,
    // as a FloatList ([] None, [vx, vy, vz, speed], or 5 zeros:
    // unrepresentable); _target_angular_velocity_fraction, a point-or-none
    // with its _state as the others above (the keyboard turn fraction); and
    // _turn_goal, the stored turn goal's spec (ShipClass._turn_goal,
    // native_combat.OwnedTurnGoal), as a FloatList: [] None; [1, px, py, pz]
    // a "loc" goal; [2, pf(3), pt(3), 0] a "dirs" goal, or [2, pf(3), pt(3),
    // 1, sf(3), st(3)] with its secondaries (Stage 7c: the setter refuses
    // any other goal, so no row holds one). _acceleration, the
    // acceleration the law last commanded (ShipClass._acceleration,
    // GetAccelerationTG), as a FloatList ([] None, [ax, ay, az], or 4
    // zeros: unrepresentable); kernel M writes it only when its new value
    // differs bitwise. _motion_vel, _target_angular_velocity_fraction and
    // _acceleration are OWNED by the row since Stage 3c (the Python setters
    // take only representable values); _turn_goal since Stage 7c.
    _motion_vel, _target_angular_velocity_fraction,
    _target_angular_velocity_fraction_state, _turn_goal, _acceleration,
    // Stage 1 collisions (collision_frames.h). Object: ShipClass's
    // _warp_engine_subsystem, a Subsystem ref (-1 none). Subsystem:
    // WarpEngineSubsystem._warp_state, the WES_* int (0 not warping).
    _warp_engine_subsystem, _warp_state,
    // Stage 3c (kernel M's owned fields). Object: 1 while the stored turn
    // goal owns the angular setpoint -- it steers it, Python's former
    // `_turn_goal[1] is _target_angular_velocity_setpoint` -- else 0.
    // ShipClass._turn_goal_owns_setpoint: set by the goal's steering
    // (ShipClass._steer_turn_goal, and kernel M's steer when it commits),
    // cleared by any other write of the setpoint and by a new goal.
    turn_goal_owns_setpoint,
    // Stage 3c Task 9 (spec 5.1). Object: ShipClass._ai_next_walk_due, the
    // AI roster's due stamp (an absolute game time), OWNED by the row: only
    // aitree.cc and native_combat.OwnedField touch it. NaN = no stamp yet
    // (the ship is walked: `game_time < NaN` is false, exactly the old
    // "no stamp" outcome). An integer written from Python reads back a float.
    ai_next_walk_due,
    // Stage 3c Task 10 (spec 5.2). Object: ShipClass._ai is not None,
    // written by every write of the AI slot (native_combat.OwnedAiRoot since
    // Stage 7c Task 3): the AI
    // roster skips a ship with 0 without a Python GetAI (an overridden GetAI
    // is ignored: the Appc contract).
    has_ai,
    // Stage 3c Task 11 (spec 6.2): what the articulation state rule reads of
    // a ship (articulation_step.cc state_for; the Python
    // articulation.state_for it ports is deleted, frozen in
    // tests/helpers/oracle_articulation.py).
    // Object: has_target, ShipClass._target's
    // truthiness (the NPC rule: "red" if GetTarget() else "cruise"), written
    // with ship_target by every write of `_target` (Stage 7c:
    // native_combat.OwnedTargetRef; Python computes the truth, a referent's
    // `__bool__` included);
    // alert_level, ShipClass._alert_level (the player rule), OWNED by the
    // row since Stage 7c (an OwnedScalar(int)). An overridden GetTarget /
    // GetAlertLevel is not read (the Appc contract).
    has_target, alert_level,
    // Stage 3e Task 3 (spec 2026-11-14 §2.4; our design). Property: one ok
    // flag per hardpoint value a mod script may set to something the row
    // cannot hold, as power_props_ok / repair_props_ok: MaxCondition_ok
    // (float(MaxCondition) converts, or it is unset), groups_ok
    // (int(_groups) fits int64), chains_ok (every chain's ids fit: since C
    // runtime phase 2 Task 7 the C parser keeps single digits, so a
    // template's chains always do; a gtest writes it 0). A value that does
    // not is stored neutral (0.0 / 0 / no chains) with its flag 0, and the
    // row is kept: every native reader of it refuses, counted (the damage
    // chain's `unrepresentable`; the max-condition readers' UnnamedRef;
    // fire control's K1NoFire::PropertyValue). 1 for every stock hardpoint.
    MaxCondition_ok, groups_ok, chains_ok,
    // Stage 4d Task 1 (spec 2026-11-16-native-app-stage4d-main §2.1; the
    // native nebula tracker, nebula_track.h). Object: a MetaNebula's
    // `_damage` (hull, shields), as two doubles (native_combat.
    // OwnedOptTuple; [] until written); nebula_stock, a class fact: 1 for
    // every MetaNebula, else 0 (Ruling OVR-1 retired R5's override check,
    // AUD-3: the tracker's own body, whatever the class overrides; its
    // NOT_STOCK refusal is reached only by a raw test write of 0, and the
    // field goes with Task 20's field ids); and a ship's sensor
    // range a nebula scaled, OWNED by the row (nebula_runtime, ShipClass.
    // _nebula_sensor_saved / _nebula_sensor_base: the tracker's former
    // `_sensor_saved` dict): saved flag and the base range to restore.
    _damage, nebula_stock, nebula_sensor_saved, nebula_sensor_base,
    // Stage 4d Task 2 (spec 2026-11-16-native-app-stage4d-main §2.2; the
    // native radiation driver, radiation_step.h). Object: the ship's 16 Hz
    // accumulator, OWNED by the row (RadiationDriver's former `_accum`
    // dict; rad_accum_set 0 = no entry, read as 0.0), written by the step
    // only; warp_lookup_stock (Object) and is_warping_stock (Subsystem):
    // always 1 since Ruling OVR-1 retired R5's override checks (AUD-3: the
    // step reads the records, whatever a class overrides); their NOT_STOCK
    // refusals are reached only by a raw test write of 0, and the fields go
    // with Task 20's field ids.
    rad_accum, rad_accum_set, warp_lookup_stock, is_warping_stock,
    // Stage 4d Task 3 (spec 2026-11-16-native-app-stage4d-main §2.3; the
    // native defensive cloak, defensive_cloak.h). Object: the controller's
    // per-ship state, OWNED by the row (defensive_cloak's former `_defensive`
    // id set and `_elapsed` / `_cooldown` dicts): def_hiding (1 while the
    // ship hides to repair; the AI roster skips it, aitree.cc), def_elapsed
    // (seconds in the current episode; 0.0 when not hiding, which is
    // `_elapsed.get(sid, 0.0)`), def_cooldown and def_cooldown_set (the
    // re-hide cooldown left; set 0 = no entry). READ-ONLY to the generic
    // setters: written only through Mirror::set_defensive (the step, the
    // reset, a test's write), which keeps the tracked list the prune walks.
    // def_ship_stock: always 1 since Ruling OVR-1 retired R5's ship half
    // (AUD-3: the step reads the record, whatever a class overrides); its
    // refusal is reached only by a raw test write of 0, and the field goes
    // with Task 20's field ids. (The subsystem roles went with C runtime phase 2 Task 10: a
    // subsystem's methods are C, so the step reads its record and checks
    // only its kind, defensive_cloak.h.)
    def_hiding, def_elapsed, def_cooldown, def_cooldown_set, def_ship_stock,
    // Stage 4d Task 5 (spec 2026-11-16-native-app-stage4d-main §2.5; the
    // native warp-state step, warp_in_step.h; our design). Subsystem, OWNED
    // by the row (WarpEngineSubsystem; native_combat.OwnedOptFloat /
    // OwnedOptView / OwnedRef): _transition_remaining as a FloatList ([]
    // None, [seconds]) with _transition_remaining_set beside it (1 once
    // written: any set_floats of the field sets it, so a native write is a
    // write; only Python's `del` clears it, the attribute then ABSENT);
    // _dewarp_drive, the warp-in slide, as a FloatList ([] None, or 16
    // doubles: start x/y/z, end x/y/z, the held rotation's nine entries
    // row-major, elapsed); _placement, the PlacementObject the ship arrives
    // at (an Object ref, -1 None). The `warp_active` roster
    // (warp_state.tick_warp_states) admits a ship whose warp engine has a
    // slide or a transition. warp_in_kind, a class fact: 0 not a
    // WarpEngineSubsystem, 1 one (Ruling OVR-1 retired R5's value 2 for a
    // class overriding a member the step ports, AUD-3: the step runs its C
    // body and constants; 2 is reached only by a raw test write).
    // Object: warp_hold_stock, a class flag: 1 for a ShipClass, else 0
    // (Ruling OVR-3 retired R5's check of the methods the slide's hold and
    // guards stand in for: the step reads the record and writes the store,
    // whatever a class overrides; 0 on a ShipClass only by a raw test
    // write, the field goes with Task 20's field ids).
    _transition_remaining, _transition_remaining_set, _dewarp_drive,
    _placement, warp_in_kind, warp_hold_stock,
    // Native App layer Stage 5c Task 1 (spec R1, plan P5; our design).
    // AiNode: class facts computed at registration (ai_native_objects.cc),
    // read-only to Python after it: ain_kind, the node's handler kind as
    // aitree.cc's kind_of answers its type (0 NotStock, 1 Plain, 2
    // PriorityList, 3 Sequence, 4 Random, 5 Conditional, 6 Preprocessing,
    // 7 Builder); ain_isa, bit k-1 set when the type subclasses the stock
    // class of kind k (a BuilderAI has bits 5 and 6). A `__class__`
    // reassignment after registration is not seen (accepted, as kind_of's
    // once-per-type rule). AI mirror keys are prefixed `ain_` (node) and
    // `cond_` (condition): one field name maps to one kind.
    ain_kind, ain_isa,
    // Native App layer Stage 5c Task 2 (spec §1 row 1, R2; our design): the
    // node scheduling scalars the walk writes, OWNED by the row (the
    // descriptors in engine/appc/ai.py are native_combat.OwnedScalar, so
    // while the row lives it is the only copy): `_status` (int),
    // `_has_focus` (bool), `_got_focus_called` (bool), `_next_update_time`
    // (double), `_is_active_in_tree` (bool), PreprocessingAI's
    // `_last_preprocess_status` (an int 0-4, PreprocessStatusField, plan
    // P17), SequenceAI's `_current_index` and `_loops_remaining` (int). A
    // bool is 0 / 1.
    ain_status, ain_has_focus, ain_got_focus_called, ain_next_update_time,
    ain_is_active_in_tree, ain_last_preprocess_status, ain_current_index,
    ain_loops_remaining,
    // Native App layer Stage 5c Task 3 (spec §1 rows 3-4, R2, R7, R11; plan
    // P10, P14; our design): the node fields only Python writes but the walk
    // reads, MIRRORED: the instance __dict__ stays the truth and every write
    // pushes here (the descriptors in engine/appc/ai.py and ships.py; an
    // in-place list edit calls native_combat.push_field). Until the walk
    // core (Task 5) nothing native reads them.
    // AiNode scalars: ain_interruptable (`_interruptable`'s truth),
    // ain_skip_dormant (`int(_skip_dormant)`), ain_activated /
    // ain_activation_failed (BuilderAI's flags' truth).
    // AiNode refs: ain_ship (`_ship`, an Object), ain_contained
    // (`_contained_ai`) and ain_current_child (RandomAI `_current_child`),
    // both AiNodes; -1 None, -2 an object with no row of that kind.
    // The child list `_ais` (R7; OWNED since Stage 7c Task 3, spec
    // 2026-11-18-native-app-stage7c §5, native_combat.OwnedChildList):
    // ain_ais, one handle per entry in list order (-2 a member with no
    // AiNode row, None included: the descriptor keeps it, in order, in
    // `_ais_unnamed`); ain_ais_priority, a PriorityList's priorities in the
    // same order (empty for a Sequence / Random); ain_ais_version, the
    // list's identity as Python's list object was: a REBIND (an assignment)
    // takes a fresh one (next_ais_version), an EDIT (an in-place AddAI /
    // RemoveAI) keeps it. Every value the row holds is well formed: the
    // setter refuses anything else.
    // ain_conditions: ConditionalAI `_conditions`, Condition handles (-2 a
    // non-condition).
    // The preprocessor (`_preprocessing_instance`): ain_pre_inst_set (not
    // None), ain_pre_inst_addr (`id()`, 0 for None) and
    // ain_pre_inst_damage_event (the SelectTarget gate's DamageEvent test,
    // decided from the instance's class at the write: 0 nothing callable,
    // 1 a class-level plain function or callable, 2 ask Python -- a
    // `__getattr__` / non-object `__getattribute__` or a descriptor
    // DamageEvent; ai_mutators.cc's damage event flag, Task 4. An
    // instance-level DamageEvent is not seen, spec R14). `_preprocessing_method`:
    // ain_pre_method_set (not None; Stage 7c: -1 alone could not tell None
    // from a value that is not an exact str), ain_pre_method_truth (its
    // truth) and ain_pre_method_id (an exact str's id in ai_mutators.cc's
    // append-only method-name table; -1 any other value).
    // The EvalFunc (`_evaluation_function`): ain_eval_fn_set (not None) and
    // ain_eval_fn_addr (`id()`, 0 for None).
    // Since Stage 7c Task 3 the row OWNS all of these (the kept kinds hold
    // the Python objects in `<name>_keep`, spec §4.4).
    ain_interruptable, ain_skip_dormant, ain_activated, ain_activation_failed,
    ain_ship, ain_contained, ain_current_child, ain_ais, ain_ais_priority,
    ain_ais_version, ain_conditions, ain_pre_inst_set,
    ain_pre_inst_addr, ain_pre_inst_damage_event, ain_pre_method_set,
    ain_pre_method_truth, ain_pre_method_id, ain_eval_fn_set, ain_eval_fn_addr,
    // Condition: TGCondition `_status` as cond_status, OWNED by the row
    // (Stage 7c Task 3: OwnedScalar(int), which stores int(value), so the
    // row always holds it; P14's exact flag is gone).
    cond_status,
    // Object (spec R11, plan P10): ShipClass `_ai` as the root node's
    // AiNode handle (-1 None, -2 an AI with no AiNode row, kept in
    // `_ai_keep`), written in the same write as has_ai; OWNED by the row
    // since Stage 7c Task 3 (native_combat.OwnedAiRoot). The AI roster reads
    // ai_root since Task 8 (spec R11); has_ai stays for the defensive-cloak
    // step.
    ai_root,
    // AiNode, Stage 5c Task 4 (spec R8, R14; our design): native only, the
    // row the only copy. The EvalFunc memo (ConditionalAI `_evalfn_cache`,
    // native_combat.EvalMemoField): ain_memo_set (0: no entry),
    // ain_memo_fn_addr (the EvalFunc's `id()`; the function itself is held
    // in the instance's `_evalfn_cache_keep`, so the address is not reused
    // while the entry lives), ain_memo_key (the condition statuses, every
    // one an exact int within int64: any other key stores no entry, plan
    // P14) and ain_memo_status (the pre-fold answer, an int64). The arity
    // cache (PreprocessingAI `_preprocess_arity_cache`,
    // native_combat.ArityCacheField): ain_arity_set, ain_arity_inst_addr
    // (the instance's `id()`, held in `_preprocess_arity_cache_keep`),
    // ain_arity_method_id (the method name's id in the append-only table
    // ain_pre_method_id uses) and ain_arity. ain_select_latched: the walk
    // set it once the SelectTarget init sentinel read true for the current
    // `_preprocessing_instance` (any write of which clears it); while set
    // the walk reads nothing for that gate (spec R14).
    ain_memo_set, ain_memo_fn_addr, ain_memo_key, ain_memo_status,
    ain_arity_set, ain_arity_inst_addr, ain_arity_method_id, ain_arity,
    ain_select_latched,
    // AiNode, Stage 5c Task 8 (spec R10, plan P20; our design): a ROOT's
    // `_focused_preprocessors` (ain_focused) and `_active_nodes`
    // (ain_active) as AiNode handles in list order, OWNED by the row
    // (native_combat.RootNodeList): the walk's root end reads and writes
    // them, and Python reads a fresh list. ain_focused_set / ain_active_set
    // are 0 while the attribute was never set (a read raises AttributeError,
    // so `getattr(root, name, ())` is ()), 1 once written. The members
    // other than the root itself are held strongly by the instance's
    // `<name>_keep` tuple (P20: a root lists itself in `_active_nodes`).
    ain_focused, ain_focused_set, ain_active, ain_active_set,
    // Object, Stage 7c Task 2 (spec 2026-11-18-native-app-stage7c §6; our
    // design): ShipClass `_target` as the referent's Object handle, OWNED
    // by the row (native_combat.OwnedTargetRef): -1 None, -2 a referent the
    // mirror cannot name (kept in the ship's `_target_keep`). The same
    // write sets has_target, the referent's Python truth.
    ship_target,
    // Object, native App layer Stage 9+10 Task A1 (spec
    // 2026-11-19-native-app-stage9-10 §4.2 A1; our design): what native
    // presentation reads of an object instead of three Python tables.
    // obj_iid: the object's render instance in the session map
    // (host_loop's MissionSession.ship_instances), written ONLY by the
    // owning engine.core.tracked_instances.TrackedInstances on every
    // mutating door: -1 no entry (or a None value), an InstanceId as
    // (index << 32) | generation, -2 a value that is not an InstanceId
    // (K2's iids rule: the sphere tier). obj_deleted: 1 once
    // objects._mark_deleted marked the object gone (THE GONE-OBJECT RULE;
    // the `__dict__["_deleted"]` key stays for Python readers).
    // obj_eligible: K4's verdict (native_combat.k4_update), 1 while the
    // object is in damage_eligibility's eligible set.
    obj_iid, obj_deleted, obj_eligible,
    // AiNode and Condition, native App layer Stage 9+10 Task A2 (spec
    // 2026-11-19-native-app-stage9-10 §4.2 A2; our design): what the AI
    // edges read of a node or a condition. Every one an int. The method
    // flags are ai_mutators.cc's method flag values (0 NONE: nothing
    // callable, 1 CLASS: a class-level callable, 2 ASK: Python decides),
    // decided from the instance's CLASS at the write.
    // AiNode: ain_hook, whose `_on_activated` / `_on_deactivated` the type
    // has (0 ArtificialIntelligence's, 1 ConditionalAI's, 2 anything else;
    // 2 until the type's row plan writes it, Task A3). PlainAI
    // `_script_instance`, OWNED (native_combat.OwnedKeptInstance, the object
    // in `_script_instance_keep`): ain_script_inst_set (not None) and
    // ain_script_inst_addr (`id()`, 0 for None). ain_focus_got /
    // ain_focus_lost: GotFocus / LostFocus's flags for the node's FOCUS
    // instance (`_script_instance` when not None, else
    // `_preprocessing_instance`), recomputed on every write of either.
    // ain_done_fired / ain_done_fired_set: `_done_event_fired`'s truth and
    // whether it was ever set (unset reads AttributeError). The EvalFunc
    // verdict memo (Task B3): ain_memo_verdict_fn_addr (the EvalFunc's
    // `id()`, 0 no entry) and ain_memo_verdict.
    ain_hook, ain_script_inst_set, ain_script_inst_addr, ain_focus_got,
    ain_focus_lost, ain_done_fired, ain_done_fired_set,
    ain_memo_verdict_fn_addr, ain_memo_verdict,
    // Condition: cond_hook, whose SetActive / SetInactive the type has (0
    // TGCondition's, 1 ConditionScript's, 2 foreign; 2 until the row plan
    // writes it). cond_active: TGCondition `_active`, OWNED
    // (OwnedScalar(bool)). ConditionScript `_instance`, OWNED
    // (OwnedKeptInstance, the object in the dict's `_instance`): cond_inst_set,
    // cond_inst_addr, and Activate / Deactivate's flags
    // (cond_inst_activate / cond_inst_deactivate).
    cond_hook, cond_active, cond_inst_set, cond_inst_addr,
    cond_inst_activate, cond_inst_deactivate,
    // Set: frames.frame_of(set) on the row (native App layer Stage 11+12
    // Task A3, frames_table.h): set_frame_sys, the frame key's system as a
    // process-interned id (>= 0), kFrameOwn (-1) for the set's own one-set
    // frame, kFrameUnresolved (-2) when frame_of raised at the door; and
    // set_frame_anchor, its anchor_gu (zero unless a system's).
    // set_in_manager: 1 while the set is in App.g_kSetManager (written at the
    // manager's doors, the set order push), else 0: the render feeds and the
    // collision step refuse a set outside the manager, as the deleted
    // per-frame tables (built from the manager's sets) had no entry for it.
    set_frame_sys, set_frame_anchor, set_in_manager,
    kCount
};

// Python attribute name (Object and Subsystem both have a `_radius`).
const char* field_name(Field f);
Kind field_kind(Field f);
FieldType field_type(Field f);

using Vec3 = std::array<double, 3>;
using Vec4 = std::array<double, 4>;

// A ref field's value when the Python referent is not None but the mirror
// cannot name it (an unregistered object: a test fake, a set before it has a
// row). Distinct from -1 (None): a kernel must not read it as "absent";
// each decides what it does instead (kernel M: motion_step.h). Stored and
// read back as is.
constexpr int64_t kRefUnrepresentable = -2;

// SetRow::set_frame_sys's two non-system values (Stage 11+12 Task A3).
constexpr int64_t kFrameOwn = -1;
constexpr int64_t kFrameUnresolved = -2;

// ── Articulation inputs (native App layer Stage 3c, Task 11; spec
// 2026-11-14-native-app-stage3c-motion-design.md §6.2) ───────────────────
// Everything the articulation step reads, pushed by value at the edge where
// it changes (our design). The four states, in articulated_part.STATES order
// (our design: the state names are the rig authoring surface's).
enum class ArtState : int32_t { Cruise = 0, Yellow, Red, Warp, kCount };
constexpr int kArtStates = static_cast<int>(ArtState::kCount);
// "cruise" / "yellow" / "red" / "warp" -> 0..3; -1 for any other name.
int32_t art_state_by_name(const std::string& name);
const char* art_state_name(int32_t state);

// One state pose of a rig part, precomputed by Python (`part.pose_for(state)`,
// the NIF pose -- identity -- for a state its author left unset): r is
// R[i][j] at r[3i+j] (row-major, as PartPose), t the translation; ship units,
// body frame.
struct RigPose {
    double r[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    double t[3] = {0, 0, 0};
};

// One ArticulatedPartProperty of a leaf's rig snapshot, by value: its name
// (the NIF node), anchor (has_anchor false: Python's None, the swing centre
// is the origin), transition_seconds, its four state poses and its full
// swing (articulation._swing_spreads: the largest pairwise rotation angle and
// anchor travel among IDENTITY and its authored poses), unclamped.
struct RigPart {
    std::string name;
    bool has_anchor = false;
    Vec3 anchor{0, 0, 0};
    double transition_seconds = 0.0;
    std::array<RigPose, kArtStates> poses{};
    double rot_spread = 0.0, trans_spread = 0.0;
};
// A leaf's parts in rig order (articulated_part.parts_for_leaf). Empty: no
// rig (an unrigged leaf and an absent one read the same, as in Python).
using Rig = std::vector<RigPart>;

// A ship's articulation state (Stage 3c Task 12, spec 6.1; our design):
// what the Python articulation.tick_ship (deleted, frozen in
// tests/helpers/oracle_articulation.py) kept in
// `ship._articulation_poses` ({name: pose}) and
// `ship._articulation_transitions` ({name: (pose0, state, u, duration)}),
// as two lists in the dicts' insertion order (an update keeps
// its place, a removal closes the gap, a new name goes last: Python dict
// order). Any name, rig or not (the SPV forces poses by name). The native
// articulation step (articulation_step.h) steps it for a ship with a row.
// The ship's native record's member (C runtime phase 2 Task 16; Stage 3c
// Task 13 owned it by the row): native/src/host/articulation_native.h reads
// it (a fresh dict per read) and writes either dict whole (set_art_poses /
// set_art_transitions); a row about to be freed parks it with the record
// (objects_native.h THE PARKED RECORD). KEPT APART from
// ObjectRow::part_poses, the pose table the kernels read, which the step
// derives from it.
struct ArtPoseEntry {
    std::string name;
    RigPose pose;
};
struct ArtTransition {
    std::string name;
    RigPose pose0;
    int32_t state = 0;  // an ArtState
    double u = 0.0, duration = 0.0;
};
struct ArtShipState {
    // Python's attribute is present (not absent, not None): the step
    // creates both dicts on a rigged ship's first step (as the deleted
    // Python tick_ship did).
    bool poses_set = false, transitions_set = false;
    // Set only by a direct native write (combat_set_art_state_unrepresentable):
    // Python's OwnedPoseMap setter raises TypeError for a value it cannot
    // encode, so no Python write makes one (a counted guard, as motion's
    // Unrepresentable). The step refuses the ship (articulation_step.h
    // ArtRefusal::STATE) until a representable write; the lists keep the
    // last representable state.
    bool unrepresentable = false;
    std::vector<ArtPoseEntry> poses;
    std::vector<ArtTransition> transitions;
};

// One entry of a ship's pose table (posed parts, spec 2026-11-01 §4.1): the
// current pose of one name of articulation.posed_part_names(ship), in that
// order. r is Python's R[i][j] at r[3i+j] (row-major, as stored), t the
// translation, ship units, body frame. identity is Python's
// part_pose.is_identity(pose), pushed and never recomputed; detached is
// `name in ship._parts_detached`.
struct PartPose {
    double r[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    double t[3] = {0, 0, 0};
    bool identity = true;
    bool detached = false;
};

struct ObjectRow {
    int64_t xform_index = -1, xform_gen = -1, obj_id = -1;
    // The Python object's id(), written at register and never changed (K3/
    // K4 name objects back to Python by it). Not a Field: read-only, uint64.
    uint64_t py_id = 0;
    int64_t is_rock = 0, is_meta_nebula = 0;
    int64_t _dead = 0, _dying = 0, _hidden = 0;
    double _life_time = 0.0;
    int64_t _containing_set = -1;
    double _radius = 0.0, _scale = 1.0;
    int64_t _sensor_subsystem = -1, _cloaking_subsystem = -1,
            _hull = -1;
    Vec3 _fbm{0, 0, 0}, _seed{0, 0, 0};
    bool fbm_set = false, seed_set = false;
    std::vector<Sphere> spheres;
    int64_t has_posed_parts = 0, is_damageable = 0;
    Vec3 _velocity{0, 0, 0};
    int64_t _phaser_system = -1, _pulse_weapon_system = -1,
            _tractor_beam_system = -1, _torpedo_system = -1;
    int64_t is_ship_class = 0;
    int64_t _target_subsystem = -1, _use_target_offset = 0;
    Vec3 _manual_target_offset{0, 0, 0};
    bool manual_offset_set = false;
    int64_t _shield_subsystem = -1;
    Vec3 _shield_hull_box_center{0, 0, 0}, _shield_hull_box_half{0, 0, 0};
    int64_t hull_box_set = 0;
    int64_t arriving = 0;
    // Native damage (Field comment above).
    int64_t _hurtable = 0;
    int64_t _invincible = 0;
    double _splash_damage = 0.0, _splash_damage_radius = 0.0;
    double _mass = 0.0;  // Tractors native (Field comment above)
    // Kernel M's inputs (Field comment above). A *_state of 0 or 2 leaves
    // its vector zero.
    double _current_speed = 0.0;
    double ai_next_walk_due = std::numeric_limits<double>::quiet_NaN();
    int64_t has_ai = 0;
    int64_t ai_root = -1;  // Stage 5c Task 3 (Field comment above)
    Vec3 _current_angular_velocity{0, 0, 0}, _drift_velocity{0, 0, 0},
        _target_angular_velocity_setpoint{0, 0, 0}, _angular_velocity{0, 0, 0};
    int64_t _current_angular_velocity_state = 0, _drift_velocity_state = 0,
            _target_angular_velocity_setpoint_state = 0,
            _angular_velocity_state = 0;
    std::vector<double> _speed_setpoint;
    int64_t _angular_space = 1, _static = 0, _stationary = 0,
            _insystem_warp_transit = 0;
    int64_t _impulse_engine_subsystem = -1;
    int64_t _warp_engine_subsystem = -1;
    int64_t _velocity_state = 0;
    int64_t _angular_space_set = 0;  // Field comment above
    // The motion law's inputs (Field comment above).
    std::vector<double> _motion_vel;
    Vec3 _target_angular_velocity_fraction{0, 0, 0};
    int64_t _target_angular_velocity_fraction_state = 0;
    std::vector<double> _turn_goal;
    std::vector<double> _acceleration;
    int64_t turn_goal_owns_setpoint = 0;  // (Field comment)
    // Posed parts: the pose table (empty while has_posed_parts is 0) and the
    // ship's subsystems in combat._iter_subsystems order (Subsystem handles;
    // kRefUnrepresentable for one the mirror cannot name). Not Fields: set
    // by set_part_poses / set_mount_order, shown by combat_dump.
    std::vector<PartPose> part_poses;
    std::vector<int64_t> mount_order;
    // Power native (Field comment above).
    int64_t _power_subsystem = -1;
    std::vector<int64_t> _powered_consumers;
    // Cloak and repair native (Field comment above).
    int64_t _repair_subsystem = -1;
    // Articulation inputs (Stage 3c Task 11; Field comment above).
    int64_t has_target = 0, alert_level = 0;
    int64_t ship_target = -1;  // Stage 7c Task 2 (Field comment above)
    // Stage 9+10 Task A1 (Field comment above).
    int64_t obj_iid = -1, obj_deleted = 0, obj_eligible = 0;
    // Not Fields (set by set_art_leaf / set_art_detached, shown by
    // combat_dump): the ship's hardpoint leaf as an interned leaf id
    // (Mirror::leaf_id; -1: not resolved -- ObjectClass._articulation_leaf is
    // None; "" is a resolved leaf with no rig), and the names of its severed
    // parts (part_severance: `ship._parts_detached`), sorted and unique.
    int32_t art_leaf = -1;
    std::vector<std::string> art_detached;
    // The articulation state (Stage 3c Task 12; ArtShipState above).
    ArtShipState art;
    std::vector<double> _damage;  // Stage 4d Task 1 (Field comment)
    int64_t nebula_stock = 0, nebula_sensor_saved = 0;
    double nebula_sensor_base = 0.0;
    double rad_accum = 0.0;  // Stage 4d Task 2 (Field comment)
    int64_t rad_accum_set = 0, warp_lookup_stock = 0;
    // Stage 4d Task 3 (Field comment). def_tracked (not a Field): the row
    // is on DefensiveCloakState::tracked.
    int64_t def_hiding = 0, def_cooldown_set = 0, def_ship_stock = 0;
    int64_t warp_hold_stock = 0;  // Stage 4d Task 5 (Field comment above)
    double def_elapsed = 0.0, def_cooldown = 0.0;
    bool def_tracked = false;
    // THE NATIVE OBJECT RECORD (C runtime phase 2 Task 8): the family
    // members no kernel reads (object_members.h). Not Fields: the object
    // family's C methods (native/src/host/objects_native.cc) read and
    // write them.
    ObjectMembers members;
};

// THE NATIVE SUBSYSTEM RECORD (C runtime phase 2 Task 9; subsystem_members.h,
// native/src/host/subsystems_native.h). A ShipSubsystem's state is this row:
// its own C methods (the method table's subsystem family) write it at the
// call (no push), so a write is what the kernels see at once. The row holds
// what EVERY subsystem has (each field named after its Field); a kind's own
// state is its kind record (subsystem_members.h: the power plant, shields,
// sensors, impulse and warp engines, repair, cloak; a powered consumer's
// state; the weapon kinds' and weapon parts since Task 11), held by that
// kind's rows only.
struct SubsystemRow {
    double _condition = 0.0, _max_condition = 0.0, _disabled_percentage = 0.0;
    int64_t _destroyed = 0, _radiation_out = 0;
    double _radius = 0.0;
    int64_t _parent_subsystem = -1, _parent_ship = -1, _property = -1;
    int64_t weapon_kind = 0;
    std::vector<int64_t> _children;
    Vec3 _position{0, 0, 0}, _direction{0, 0, 0}, _up{0, 0, 0},
        _right{0, 0, 0};
    double _arc_width_lo = 0.0, _arc_width_hi = 0.0, _arc_height_lo = 0.0,
           _arc_height_hi = 0.0;
    int64_t _arc_set = 0;
    double _length = 0.0;
    // Beam visuals (Field comment above). A colour's *_set is false when
    // Python's value was not a 4-tuple of real numbers: unrepresentable.
    double _length_texture_tile_per_unit = 0.0, _phaser_width = 0.0,
           _main_radius = 0.0, _core_scale = 0.0, _taper_radius = 0.0,
           _taper_ratio = 0.0, _taper_min_length = 0.0,
           _taper_max_length = 0.0, _perimeter_tile = 0.0,
           _texture_speed = 0.0;
    int64_t _num_sides = 0;
    Vec4 _outer_shell_color{0, 0, 0, 0}, _inner_core_color{0, 0, 0, 0};
    bool outer_shell_color_set = false, inner_core_color_set = false;
    double _damage_radius_factor = 0.0;
    // Native damage (Field comment above).
    int64_t _threshold_state = 0, _invincible = 0, _critical = 0,
            _in_repair_queue = 0, dmg_class = 0;
    int64_t cond_watch_checks = -2, comb_watch_checks = -2;
    double cond_watch_value = 0.0, comb_watch_value = 0.0;
    double _max_damage = 0.0, _max_damage_distance = 0.0;
    // Posed parts: the index into the owning ship's part_poses of the part
    // Python resolved for this subsystem's own mount (detachment ignored;
    // -1 = no posable part), stamped with the global part_gen at
    // resolution. A stamp != Mirror::part_gen() is stale: not resolved.
    int32_t part_slot = -1;
    uint64_t part_gen = 0;
    // Class tags (Field comments above): what the row is.
    int64_t power_kind = -1;
    double _repair_complexity = 0.0;
    int64_t is_repair_bay = 0;
    int64_t is_warping_stock = 0;  // Stage 4d Task 2 (Field comment)
    int64_t warp_in_kind = 0;      // Stage 4d Task 5 (Field comment)
    // Every subsystem's members no kernel reads (subsystem_members.h). Not
    // Fields: the subsystem family's C methods read and write them.
    SubsystemMembers members;

    // ── The per-kind records (subsystem_members.h) ────────────────────────
    // A read of a record the row does not hold answers its defaults; a
    // write (`*_mut`) makes it when the row holds no kind record yet and
    // throws std::invalid_argument when the row is another kind.
    const SubsystemPowered& powered() const {
        return powered_ ? *powered_ : kind_defaults<SubsystemPowered>();
    }
    SubsystemPowered& powered_mut() {
        if (!powered_) powered_.emplace();
        return *powered_;
    }
    bool is_powered() const { return powered_.has_value(); }
    SubsystemKind kind() const { return static_cast<SubsystemKind>(kind_.index()); }
    template <class P>
    const P& kind_get() const {
        const P* p = std::get_if<P>(&kind_);
        return p != nullptr ? *p : kind_defaults<P>();
    }
    template <class P>
    P& kind_mut() {
        if (std::holds_alternative<std::monostate>(kind_)) kind_.template emplace<P>();
        P* p = std::get_if<P>(&kind_);
        if (p == nullptr) kind_mismatch(kind_of<P>());
        return *p;
    }
    // The constructor's kind (subsystem_init): makes the record (its
    // defaults) unless the row already holds it; throws when another.
    template <class P>
    P& make_kind() { return kind_mut<P>(); }
    const SubsystemPowerPlant& plant() const { return kind_get<SubsystemPowerPlant>(); }
    SubsystemPowerPlant& plant_mut() { return kind_mut<SubsystemPowerPlant>(); }
    const SubsystemShields& shields() const { return kind_get<SubsystemShields>(); }
    SubsystemShields& shields_mut() { return kind_mut<SubsystemShields>(); }
    const SubsystemSensors& sensors() const { return kind_get<SubsystemSensors>(); }
    SubsystemSensors& sensors_mut() { return kind_mut<SubsystemSensors>(); }
    const SubsystemImpulse& impulse() const { return kind_get<SubsystemImpulse>(); }
    SubsystemImpulse& impulse_mut() { return kind_mut<SubsystemImpulse>(); }
    const SubsystemWarp& warp() const { return kind_get<SubsystemWarp>(); }
    SubsystemWarp& warp_mut() { return kind_mut<SubsystemWarp>(); }
    const SubsystemRepair& repair() const { return kind_get<SubsystemRepair>(); }
    SubsystemRepair& repair_mut() { return kind_mut<SubsystemRepair>(); }
    const SubsystemCloak& cloak() const { return kind_get<SubsystemCloak>(); }
    SubsystemCloak& cloak_mut() { return kind_mut<SubsystemCloak>(); }
    // The weapon kinds (C runtime phase 2 Task 11). energy(): a phaser
    // bank's or tractor beam's record, or a pulse cannon's energy part.
    const SubsystemEnergyWeapon& energy() const {
        if (const auto* e = std::get_if<SubsystemEnergyWeapon>(&kind_)) return *e;
        if (const auto* p = std::get_if<SubsystemPulseWeapon>(&kind_)) return *p;
        return kind_defaults<SubsystemEnergyWeapon>();
    }
    SubsystemEnergyWeapon& energy_mut() {
        if (std::holds_alternative<std::monostate>(kind_)) kind_.template emplace<SubsystemEnergyWeapon>();
        if (auto* e = std::get_if<SubsystemEnergyWeapon>(&kind_)) return *e;
        if (auto* p = std::get_if<SubsystemPulseWeapon>(&kind_)) return *p;
        kind_mismatch(SubsystemKind::EnergyWeapon);
    }
    const SubsystemPulseWeapon& pulse() const { return kind_get<SubsystemPulseWeapon>(); }
    // Widens an energy record to the pulse record (its energy state kept):
    // the one widening a row allows (subsystem_members.h).
    SubsystemPulseWeapon& pulse_mut() {
        if (auto* e = std::get_if<SubsystemEnergyWeapon>(&kind_)) {
            SubsystemPulseWeapon p;
            static_cast<SubsystemEnergyWeapon&>(p) = *e;
            kind_ = std::move(p);
        }
        return kind_mut<SubsystemPulseWeapon>();
    }
    const SubsystemTube& tube() const { return kind_get<SubsystemTube>(); }
    SubsystemTube& tube_mut() { return kind_mut<SubsystemTube>(); }
    const SubsystemTorpedoSystem& torpedo_system() const { return kind_get<SubsystemTorpedoSystem>(); }
    SubsystemTorpedoSystem& torpedo_system_mut() { return kind_mut<SubsystemTorpedoSystem>(); }
    const SubsystemPhaserSystem& phaser_system() const { return kind_get<SubsystemPhaserSystem>(); }
    SubsystemPhaserSystem& phaser_system_mut() { return kind_mut<SubsystemPhaserSystem>(); }
    const SubsystemTractorSystem& tractor_system() const { return kind_get<SubsystemTractorSystem>(); }
    SubsystemTractorSystem& tractor_system_mut() { return kind_mut<SubsystemTractorSystem>(); }
    // The two weapon parts (present on the rows that have them).
    const SubsystemWeapon& weapon() const {
        return weapon_ ? *weapon_ : kind_defaults<SubsystemWeapon>();
    }
    SubsystemWeapon& weapon_mut() {
        if (!weapon_) weapon_.emplace();
        return *weapon_;
    }
    bool is_weapon() const { return weapon_.has_value(); }
    const SubsystemWeaponSystem& wsys() const {
        return wsys_ ? *wsys_ : kind_defaults<SubsystemWeaponSystem>();
    }
    SubsystemWeaponSystem& wsys_mut() {
        if (!wsys_) wsys_.emplace();
        return *wsys_;
    }
    bool is_weapon_system_part() const { return wsys_.has_value(); }
    // The whole kind state, for the parked record's moves.
    const std::optional<SubsystemPowered>& powered_record() const { return powered_; }
    const SubsystemKindRecord& kind_record() const { return kind_; }
    const std::optional<SubsystemWeapon>& weapon_record() const { return weapon_; }
    const std::optional<SubsystemWeaponSystem>& wsys_record() const { return wsys_; }
    void set_kind_state(const std::optional<SubsystemPowered>& p,
                        const SubsystemKindRecord& k,
                        const std::optional<SubsystemWeapon>& w,
                        const std::optional<SubsystemWeaponSystem>& ws) {
        powered_ = p;
        kind_ = k;
        weapon_ = w;
        wsys_ = ws;
    }
    // The whole kind state MOVED from `f` (an unpark, which deletes `f`
    // after; checkpoint A sweep 9f-N3): no list is copied.
    void take_kind_state(SubsystemRow& f) {
        powered_ = std::move(f.powered_);
        kind_ = std::move(f.kind_);
        weapon_ = std::move(f.weapon_);
        wsys_ = std::move(f.wsys_);
    }

  private:
    [[noreturn]] void kind_mismatch(SubsystemKind want) const;
    std::optional<SubsystemPowered> powered_;
    SubsystemKindRecord kind_;
    std::optional<SubsystemWeapon> weapon_;
    std::optional<SubsystemWeaponSystem> wsys_;
};

// THE NATIVE PROPERTY OBJECT (C runtime phase 2 Task 7; property_members.h).
// A property template's record: made when the template is (its __init__,
// native/src/host/properties_native.cc), carried on its native base and
// freed with its shadow. It is NOT a mirror of Python state: every field is
// written by the template's own C setters at the call (no push), and
// Mirror::clear() (a test's combat_clear) leaves the property table alone
// -- a template outlives the per-test mirror reset, as a global template
// lives for the whole session. The fields below are the ones a kernel reads
// (each named after its Field, the generic surface combat_dump and the
// gtests use); `members` holds every other typed member.
struct PropertyRecord {
    // GetMaxCondition's value converted: MaxCondition_set 0 for None (or
    // unset), MaxCondition_ok 0 for a value float() refuses (stored 0.0).
    double MaxCondition = 0.0;
    int64_t MaxCondition_set = 0;
    // One group list per chain, in chain (mode) order (the labels are
    // members.chain_labels). Empty for a property with no chains.
    std::vector<std::vector<int64_t>> _firing_chains;
    // GetGroups, int64; a wide value reads 0 with groups_ok 0.
    int64_t _groups = 0;
    // The slot-0 script's launch (0 not cached, 1 cached, 2 no script / no
    // module): native_combat.push_slot0_launch writes it, the callout of
    // SetTorpedoScript(0) (it imports the SDK projectile module).
    int64_t slot0_launch_state = 0;
    double slot0_launch_speed = 0.0;
    // The five PowerProperty values as `float(value or 0.0)`, power_props_ok
    // 0 when one does not convert (each then 0.0).
    double PowerOutput = 0.0, MainBatteryLimit = 0.0, BackupBatteryLimit = 0.0,
           MainConduitCapacity = 0.0, BackupConduitCapacity = 0.0;
    int64_t power_props_ok = 0;
    // The two RepairSubsystemProperty values as float(v) / int(v) (0.0 / 0
    // for None), repair_props_ok 0 when one does not convert or fit.
    double MaxRepairPoints = 0.0;
    int64_t NumRepairTeams = 0, repair_props_ok = 0;
    // Stage 3e Task 3 (Field comment above). 0 in a record default-built
    // (a gtest's register_row: it refuses until written); a template's
    // record starts with all three 1 (properties_native.cc: nothing set
    // reads neutral).
    int64_t MaxCondition_ok = 0, groups_ok = 0, chains_ok = 0;
    // Every other typed member (no kernel reads them).
    PropertyMembers members;
};

struct AmmoRow {
    int64_t _unlimited = 0, _available = 0;
    int64_t _max_torpedoes = 0;
    int64_t ammo_launch_state = 0;
    double ammo_launch_speed = 0.0;
};

// THE NATIVE AI NODE OBJECT (C runtime phase 2 Task 17; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-design.md
// §5.1, §10): an ArtificialIntelligence node's record. It is made with the
// node (its C __init__, native/src/host/ai_native_objects.h) and freed with
// it (the drain); the per-test Mirror::clear() leaves it alone, as a
// property template's record (a node is a native object, not a mirror row).
// Every App method of the node is C over these members; the Python objects a
// node holds (its script instance, the SDK's mapping dicts, ...) are slots in
// its instance dict (ai_native_objects.h THE SLOTS).
struct AiNodeRow {
    int64_t ain_kind = 0, ain_isa = 0;
    // The owned scheduling scalars (Task 2; the Field comment above). Every
    // constructor writes them through its descriptors, so the defaults are
    // read only by an instance whose __init__ never ran (cls.__new__).
    int64_t ain_status = 0, ain_has_focus = 0, ain_got_focus_called = 0;
    double ain_next_update_time = 0.0;
    int64_t ain_is_active_in_tree = 0, ain_last_preprocess_status = 0;
    int64_t ain_current_index = 0, ain_loops_remaining = 1;
    // The mirrored fields (Task 3; the Field comment above). Every
    // constructor writes them through its descriptors, so the defaults are
    // read only by an instance whose __init__ never ran.
    int64_t ain_interruptable = 0, ain_skip_dormant = 0, ain_activated = 0,
            ain_activation_failed = 0;
    int64_t ain_ship = -1, ain_contained = -1, ain_current_child = -1;
    std::vector<int64_t> ain_ais, ain_ais_priority, ain_conditions;
    // Never 0: register_row gives every AiNode row a fresh version.
    int64_t ain_ais_version = 0;
    int64_t ain_pre_inst_set = 0, ain_pre_inst_addr = 0,
            ain_pre_inst_damage_event = 0;
    int64_t ain_pre_method_set = 0, ain_pre_method_truth = 0,
            ain_pre_method_id = -1;
    int64_t ain_eval_fn_set = 0, ain_eval_fn_addr = 0;
    // The native memos and the latch (Task 4; the Field comment above).
    int64_t ain_memo_set = 0, ain_memo_fn_addr = 0, ain_memo_status = 0;
    std::vector<int64_t> ain_memo_key;
    int64_t ain_arity_set = 0, ain_arity_inst_addr = 0,
            ain_arity_method_id = -1, ain_arity = 0;
    int64_t ain_select_latched = 0;
    // A root's lists (Task 8; the Field comment above).
    std::vector<int64_t> ain_focused, ain_active;
    int64_t ain_focused_set = 0, ain_active_set = 0;
    // The edge fields (Stage 9+10 Task A2; the Field comment above).
    int64_t ain_hook = 2, ain_script_inst_set = 0, ain_script_inst_addr = 0,
            ain_focus_got = 0, ain_focus_lost = 0, ain_done_fired = 0,
            ain_done_fired_set = 0, ain_memo_verdict_fn_addr = 0,
            ain_memo_verdict = 0;
    // C runtime phase 2 Task 17: the members that were plain instance
    // attributes. `ain_name` is GetName's (str(name)); `ain_paused` Pause /
    // Unpause's; `ain_untried` a RandomAI's children not drawn this cycle
    // (handles, the walk's draw pool); a SequenceAI's GetLoopCount and its
    // two stored-unused flags.
    std::string ain_name;
    int64_t ain_paused = 0;
    std::vector<int64_t> ain_untried;
    int64_t ain_loop_count = 1, ain_reset_if_interrupted = 0,
            ain_double_check_all_done = 0;
};

// A TGCondition's row (the Field comment above).
struct ConditionRow {
    int64_t cond_status = 0;
    // Stage 9+10 Task A2 (the Field comment above).
    int64_t cond_hook = 2, cond_active = 0, cond_inst_set = 0,
            cond_inst_addr = 0, cond_inst_activate = 0,
            cond_inst_deactivate = 0;
};

struct SetRow {
    // Object handles in contact_index order. An entry Python cannot name
    // (a dropped row) is kRefUnrepresentable, keeping its place.
    std::vector<int64_t> ships, nebulae;
    // The RESOLVED profile frame (CDM §9.15): mapped == (profile >= 0).
    // profile is -1 for an unmapped / unresolvable set, kRefUnrepresentable
    // when resolving it raised in Python.
    int64_t mapped = 0;
    int64_t profile = -1;
    Vec3 anchor{0, 0, 0}, star{0, 0, 0};
    // frames.frame_of(set) for EVERY set (Stage 11+12 Task A3; the Field
    // comment above): written with the profile frame by the same door
    // (native_combat.push_set_frame). A row before its first push is its
    // own frame, which is what frame_of answers for a set never mapped.
    int64_t set_frame_sys = -1;
    Vec3 set_frame_anchor{0, 0, 0};
    // In App.g_kSetManager (the Field comment above); 0 until a door says.
    int64_t set_in_manager = 0;
};

// The scalar dials, flags and module constants can_detect reads, keyed by
// their Python names (engine/appc/native_combat.py push_globals). Python
// pushes every value -- the constants too -- so no number is re-typed here.
enum class Global : int32_t {
    // sensor_dials / dev_nebula_dials (developer dials)
    sensorless_range_gu, cloak_bubble_cap_gu, overboost_threshold,
    min_blocker_radius_gu, conceal_cap,
    // flags (0/1): dev_mode.is_enabled(), sensor_occlusion.enabled(),
    // sensor_detection.ENHANCED_SENSOR_CONTEST
    dev_mode, occ_enabled, enhanced_sensor_contest,
    // sensor_detection module constants (CDM §3 #2)
    CONCEAL_K, LOCK_BREAK_T, HYSTERESIS, PROFILE_CONCEALMENT_CAP,
    CLOAK_RANGE_FACTOR, CLOAK_DETECTION_BASE_GU,
    // weapon_subsystems module constants (phase 1b K1 geometry), pushed from
    // _TORPEDO_CONE_HALF_ANGLE and _PULSE_RANGE_GATE_SECONDS
    TORPEDO_CONE_HALF_ANGLE, PULSE_RANGE_GATE_SECONDS,
    // PULSE_COST_SCALE_BY_POWER_SETTING[0..2] (Task 3, the pulse charge gate)
    PULSE_COST_SCALE_0, PULSE_COST_SCALE_1, PULSE_COST_SCALE_2,
    // The K1 kernel (Task 4): WeaponSystem.FIRE_TIMER_THRESHOLD and the
    // weapon_subsystems module constant PHASER_MAX_RANGE_GU
    FIRE_TIMER_THRESHOLD, PHASER_MAX_RANGE_GU,
    // The K2 kernel (phase 2): weapon_subsystems.BEAM_DWELL_FLUSH_S and
    // combat.SHIELD_ELLIPSOID_AXIS_SCALE
    BEAM_DWELL_FLUSH_S, SHIELD_ELLIPSOID_AXIS_SCALE,
    // The K3 kernel: projectiles._LEAD_ACCEL_K (the guidance lead term)
    LEAD_ACCEL_K,
    // The K0 kernel: weapon_subsystems.PHASER_DISCHARGE_BY_POWER_LEVEL, the
    // phaser bank's drain indexed by its PhaserSystem's power level. Entries
    // 0..2 (0.0 past the table's end) and the table's length, so a kernel
    // can tell an index Python would answer from one it would not.
    PHASER_DISCHARGE_0, PHASER_DISCHARGE_1, PHASER_DISCHARGE_2,
    PHASER_DISCHARGE_LEN,
    // The K1 kernel's beam edge (spec 2026-11-02-combat-fire-events §4.3):
    // weapon_subsystems.BEAM_ON_DELAY_S, the lit bank's beam-on countdown
    BEAM_ON_DELAY_S,
    // A cannon's launch (launch deferral, Task 3): PULSE_DAMAGE_SCALE_BY_
    // POWER_SETTING[0..2] (PulseWeapon.GetDamageScale).
    PULSE_DAMAGE_SCALE_0, PULSE_DAMAGE_SCALE_1, PULSE_DAMAGE_SCALE_2,
    // Tractors native (fire control native only, R7): engine/appc/tractor.py's
    // force constants (TRACTOR_EPS is its _EPS) and weapon_subsystems.
    // TRACTOR_MAX_RANGE_GU, K1's engage range. Python is their one home.
    TRACTOR_REFERENCE_MASS, TRACTOR_REFERENCE_SPEED_GUPS,
    TRACTOR_MAX_SPEED_GUPS, TRACTOR_FALLBACK_MASS, TRACTOR_TOW_DRAG_FRACTION,
    TRACTOR_DOCK_GENTLE_FRACTION, TRACTOR_STANDOFF_MARGIN_GU, TRACTOR_EPS,
    TRACTOR_MAX_RANGE_GU,
    // Shields native (phase 6 A1, Task 3): subsystems.SHIELD_CHARGE_PERIOD_S,
    // the 0.5 s charge cadence.
    SHIELD_CHARGE_PERIOD_S,
    // Power native (phase 6 A1, Task 4): PowerSubsystem.POWER_INTERVAL, the
    // plant's 1.0 s recharge interval.
    POWER_INTERVAL,
    // Cloak native (phase 6 A1, Task 5): CloakingSubsystem.
    // MIN_RESERVE_TO_HOLD_CLOAK, the reserve at or below which a cloak
    // trying to cloak is forced off.
    MIN_RESERVE_TO_HOLD_CLOAK,
    // Articulation inputs (Stage 3c Task 11, spec 6.2): the current game's
    // player (engine.core.game: `_current_game._player`) as its Object
    // handle, -1 for none or a row-less player (read through
    // Mirror::player(), which re-checks it); the dev override
    // (articulation._dev_override) as an ArtState, -1 for none; and the two
    // alert levels state_for compares the player's against (ShipClass.
    // RED_ALERT, YELLOW_ALERT), pushed like every constant.
    player_handle, art_dev_override, RED_ALERT, YELLOW_ALERT,
    // sensor_media's two identity thresholds (sensor_dials, pushed on change;
    // native App layer Stage 5b, spec B9): subsystems_hidden's
    // `field_strength_at(obj) >= field_unknown_threshold` and
    // `concealment >= nebula_unknown_threshold`.
    field_unknown_threshold, nebula_unknown_threshold,
    kCount
};

const char* global_name(Global g);
bool global_is_int(Global g);
// Throws std::invalid_argument (Python ValueError) for an unknown name.
Global global_by_name(const std::string& name);

// Zero until Python first pushes (a cleared mirror reads zero too), except
// player_handle and art_dev_override, which read -1 (none).
struct Globals {
    double sensorless_range_gu = 0.0, cloak_bubble_cap_gu = 0.0,
           overboost_threshold = 0.0, min_blocker_radius_gu = 0.0,
           conceal_cap = 0.0;
    int64_t dev_mode = 0, occ_enabled = 0, enhanced_sensor_contest = 0;
    int64_t player_handle = -1, art_dev_override = -1, RED_ALERT = 0,
            YELLOW_ALERT = 0;
    double CONCEAL_K = 0.0, LOCK_BREAK_T = 0.0, HYSTERESIS = 0.0,
           PROFILE_CONCEALMENT_CAP = 0.0, CLOAK_RANGE_FACTOR = 0.0,
           CLOAK_DETECTION_BASE_GU = 0.0;
    double TORPEDO_CONE_HALF_ANGLE = 0.0, PULSE_RANGE_GATE_SECONDS = 0.0;
    double PULSE_COST_SCALE_0 = 0.0, PULSE_COST_SCALE_1 = 0.0,
           PULSE_COST_SCALE_2 = 0.0;
    double FIRE_TIMER_THRESHOLD = 0.0, PHASER_MAX_RANGE_GU = 0.0;
    double BEAM_DWELL_FLUSH_S = 0.0, SHIELD_ELLIPSOID_AXIS_SCALE = 0.0;
    double LEAD_ACCEL_K = 0.0;
    double PHASER_DISCHARGE_0 = 0.0, PHASER_DISCHARGE_1 = 0.0,
           PHASER_DISCHARGE_2 = 0.0;
    int64_t PHASER_DISCHARGE_LEN = 0;
    double BEAM_ON_DELAY_S = 0.0;
    double PULSE_DAMAGE_SCALE_0 = 0.0, PULSE_DAMAGE_SCALE_1 = 0.0,
           PULSE_DAMAGE_SCALE_2 = 0.0;
    double TRACTOR_REFERENCE_MASS = 0.0, TRACTOR_REFERENCE_SPEED_GUPS = 0.0,
           TRACTOR_MAX_SPEED_GUPS = 0.0, TRACTOR_FALLBACK_MASS = 0.0,
           TRACTOR_TOW_DRAG_FRACTION = 0.0, TRACTOR_DOCK_GENTLE_FRACTION = 0.0,
           TRACTOR_STANDOFF_MARGIN_GU = 0.0, TRACTOR_EPS = 0.0,
           TRACTOR_MAX_RANGE_GU = 0.0;
    double SHIELD_CHARGE_PERIOD_S = 0.0;
    double POWER_INTERVAL = 0.0;
    double MIN_RESERVE_TO_HOLD_CLOAK = 0.0;
    double field_unknown_threshold = 0.0, nebula_unknown_threshold = 0.0;
};

// THE COMPUTE TRIPWIRE (native App layer Stage 3e, spec
// 2026-11-14-native-app-stage3e-close-design.md §2.5; our design): how many
// kernel computes are running with the GIL released (host_bindings.cc's
// released_compute counts itself in and out, unwinding included). A
// released compute holds row references across the release, so while this
// is > 0 Mirror::register_row and unregister_row throw std::logic_error
// instead of growing or shrinking a row table under them. The main thread is
// inside the compute then, so a hit is always another thread's call (Python
// guards register on the main thread already; this catches what it misses).
std::atomic<int>& compute_depth();
// Throws std::logic_error naming `what` while compute_depth() > 0.
void refuse_during_compute(const char* what);

struct ProfileRowSet {
    std::vector<ProfileRow> rows;
    double full_concealment = 0.0;
};

class Mirror {
public:
    explicit Mirror(const TransformStore& store) : store_(store) {}

    const TransformStore& store() const { return store_; }

    int64_t register_row(Kind kind, int64_t xform_index = -1,
                         int64_t xform_gen = -1, int64_t obj_id = -1,
                         uint64_t py_id = 0);
    void unregister_row(int64_t handle);
    // Every row, the torpedo table and the globals, plus the native-owned
    // SensorState.
    void clear();
    uint64_t epoch() const { return epoch_; }

    // The detection kernel's own state (latch, memo, occlusion caches, probe
    // guard): sensor_detect.h reads and writes it. Not a mirror of Python.
    SensorState& sensor_state() { return sensor_; }
    const SensorState& sensor_state() const { return sensor_; }

    // The native nebula tracker's state (nebula_state.h), cleared with the
    // mirror; and every Object row's nebula_sensor_saved back to 0 (the
    // tracker's reset).
    NebulaTrackerState& nebula_tracker() { return nebula_; }
    const NebulaTrackerState& nebula_tracker() const { return nebula_; }
    void clear_nebula_sensor_saved();

    // The native radiation driver's state (radiation_state.h), cleared with
    // the mirror.
    RadiationState& radiation_state() { return radiation_; }
    const RadiationState& radiation_state() const { return radiation_; }

    // The defensive-cloak controller's per-ship state (Stage 4d Task 3;
    // defensive_cloak.h): the ONE writer of an Object row's def_hiding,
    // def_elapsed, def_cooldown_set and def_cooldown (the generic setters
    // refuse them). A row with any of them set goes on the tracked list
    // (defensive_tracked(), in first-set order; a freed or since-cleared row
    // may linger there until prune_defensive). Throws std::invalid_argument
    // for a stale or non-Object handle.
    void set_defensive(int64_t object, int64_t hiding, double elapsed,
                       int64_t cooldown_set, double cooldown);
    const std::vector<int64_t>& defensive_tracked() const {
        return defensive_.tracked;
    }
    // The prune (tick_defensive_cloak's): every tracked row NOT in `keep`
    // (sorted ascending) cleared, and the list left holding only live rows
    // with state. clear_defensive: every tracked row cleared, the list
    // emptied (reset_defensive_cloak_state).
    void prune_defensive(const std::vector<int64_t>& keep_sorted);
    void clear_defensive();

    // The live Object handle for a Python object id, or -1.
    int64_t find_by_obj_id(int64_t obj_id) const;
    // Whether find_by_obj_id finds Object row `handle` by its obj_id: off
    // while its Python id is unregistered (ids.unregister; the row may wait
    // for a deferred free), on again at ids.register. Throws
    // std::invalid_argument for a stale or non-Object handle.
    void set_obj_id_findable(int64_t handle, bool findable);

    bool valid(int64_t handle) const;  // live and of any kind
    static Kind kind_of(int64_t handle);

    void set_f(int64_t handle, Field f, double v);
    void set_i(int64_t handle, Field f, int64_t v);
    void set_ref(int64_t handle, Field f, int64_t target_or_minus1);
    void set_ids(int64_t handle, Field f, const std::vector<int64_t>& ids);
    // A container node's `_ais` in ONE write (Stage 7c Task 3, spec §5.2):
    // `ids` (AiNode handles or kRefUnrepresentable) and `prios` (one per
    // entry for a PriorityList, else empty: invalid_argument for any other
    // size). `rebind`: an assignment, the row takes a fresh version
    // (next_ais_version); else an in-place edit, the version is kept.
    // Returns the version the row held BEFORE the write.
    int64_t set_ai_children(int64_t handle, std::vector<int64_t> ids,
                            std::vector<int64_t> prios, bool rebind);
    // The process-wide `_ais` version counter: never 0, never reused (not
    // reset by clear()), so two nodes or two generations never collide.
    static int64_t next_ais_version();
    // 3 doubles; an empty vector clears _fbm / _seed / _held_offset /
    // _target_offset to "unset". A point-or-none field (kernel M's four
    // vectors) takes 0 (state 0), 3 (state 1) or 4 (state 2, the vector
    // reads zero) doubles and sets its <name>_state.
    void set_fv(int64_t handle, Field f, const std::vector<double>& v);
    // THE OFFSET SOURCE (SubsystemRow): `bank`'s _target_offset now holds
    // system `sys`'s _held_offset object as of `stamp`. Throws
    // std::invalid_argument for a stale or non-Subsystem `bank`.
    void set_target_offset_source(int64_t bank, int64_t sys, uint64_t stamp);
    // Every row's source forgotten (-1): Python may not hold what a kernel
    // stamped (a K1 apply that raised).
    void forget_offset_sources();
    void set_id_lists(int64_t handle, Field f,
                      const std::vector<std::vector<int64_t>>& lists);
    // A FloatList field: the whole list, every bit kept.
    void set_floats(int64_t handle, Field f, const std::vector<double>& v);
    // One element of a FloatList field, in place (the list keeps its
    // storage). std::out_of_range for an index past its end.
    void set_float_at(int64_t handle, Field f, size_t index, double v);
    void set_spheres(int64_t handle, std::vector<Sphere> spheres);
    void set_profile_rows(int64_t handle, std::vector<ProfileRow> rows,
                          double full_concealment);
    // A set's resolved frame. `profile`: a live Profile handle (mapped), -1
    // (unmapped) or kRefUnrepresentable; sets `mapped` = profile >= 0.
    void set_frame(int64_t set_handle, int64_t profile, const Vec3& anchor,
                   const Vec3& star);
    // A set's frames.frame_of (Stage 11+12 Task A3): `sys` an interned
    // system id (>= 0), kFrameOwn or kFrameUnresolved; `anchor` its
    // anchor_gu. std::invalid_argument for a stale handle or a `sys` below
    // kFrameUnresolved.
    void set_system_frame(int64_t set_handle, int64_t sys, const Vec3& anchor);
    // Every live Set row's handle, in table order.
    std::vector<int64_t> live_sets() const;

    // Posed parts (spec 2026-11-01 §4.1). Each throws std::invalid_argument
    // for a stale or wrong-kind handle. A mount-order entry must be a
    // Subsystem handle or kRefUnrepresentable; a slot is >= -1.
    void set_part_poses(int64_t object, std::vector<PartPose> poses);
    void set_part_slot(int64_t subsystem, int32_t slot, uint64_t gen);
    void set_mount_order(int64_t object, const std::vector<int64_t>& order);
    // The global part-map generation, bumped by Python at every input of the
    // slot resolution. Starts (and clears) at 1, so a never-resolved slot
    // (part_gen 0) reads stale.
    void set_part_gen(uint64_t gen);
    uint64_t part_gen() const { return part_gen_; }

    // Articulation inputs (Stage 3c Task 11). A leaf is interned once per
    // mirror (leaf_id: its id, new on first sight); clear() forgets them.
    // set_rig replaces the leaf's rig (empty: none); rig() reads it, nullptr
    // for none. set_art_leaf: an Object row's leaf (nullptr: not resolved).
    // set_art_detached: its severed part names (sorted, unique on store).
    // player(): the player_handle global if it names a live Object row, else
    // -1. Each throws std::invalid_argument for a stale or wrong-kind handle.
    int32_t leaf_id(const std::string& leaf);
    const std::string* leaf_name(int32_t id) const;
    void set_rig(const std::string& leaf, Rig parts);
    const Rig* rig(int32_t leaf_id) const;
    const Rig* rig(const std::string& leaf) const;
    void set_art_leaf(int64_t object, const std::string* leaf);
    void set_art_detached(int64_t object, std::vector<std::string> names);
    int64_t player() const;
    // A leaf whose rig Python could not encode (Stage 3c Task 12: its pose
    // math raised): rig() reads none for it and rig_unrepresentable() true,
    // so the step refuses its ships (ArtRefusal::RIG) instead of reading
    // them rigless. set_rig clears the mark.
    void set_rig_unrepresentable(const std::string& leaf);
    bool rig_unrepresentable(int32_t leaf_id) const;
    // By name, read-only: a leaf never seen is not interned (false).
    bool rig_unrepresentable(const std::string& leaf) const;
    // Every leaf with a stored rig or an unrepresentable mark (the audit).
    std::vector<std::string> rig_leaves() const;
    // The articulation state (Stage 3c Tasks 12-13): a whole-state write
    // (set_art_state), Python's whole-value write of one of its two dicts
    // (set_art_poses / set_art_transitions; `set` false: the attribute is
    // absent), each clearing the unrepresentable mark; the step's own access
    // (art_state_mut, no epoch bump: only the step and its dump read it) and
    // a read. Each throws std::invalid_argument for a stale or wrong-kind
    // handle.
    void set_art_state(int64_t object, ArtShipState state);
    void set_art_poses(int64_t object, bool set,
                       std::vector<ArtPoseEntry> poses);
    void set_art_transitions(int64_t object, bool set,
                             std::vector<ArtTransition> transitions);
    const ArtShipState& art_state(int64_t object) const;
    ArtShipState& art_state_mut(int64_t object);

    // Globals: throw std::invalid_argument on a type mismatch.
    void set_global_f(Global g, double v);
    void set_global_i(Global g, int64_t v);
    double get_global_f(Global g) const;
    int64_t get_global_i(Global g) const;
    const Globals& globals() const { return globals_; }

    // Generic readers (checked handle). Refs are re-checked: stale reads -1;
    // ship / nebula lists drop stale handles and keep kRefUnrepresentable.
    double get_f(int64_t handle, Field f) const;
    int64_t get_i(int64_t handle, Field f) const;
    int64_t get_ref(int64_t handle, Field f) const;
    std::vector<int64_t> get_ids(int64_t handle, Field f) const;
    // Empty for an unset _fbm / _seed. A point-or-none field reads by its
    // state: empty (0), its 3 doubles (1), or 4 zeros (2) -- what was set.
    std::vector<double> get_fv(int64_t handle, Field f) const;
    std::vector<std::vector<int64_t>> get_id_lists(int64_t handle,
                                                   Field f) const;
    std::vector<double> get_floats(int64_t handle, Field f) const;

    // Typed row access for the kernel: nullptr when the handle is stale,
    // freed or of another kind.
    // TEST ONLY (tests/helpers/row_growth.py; checkpoint A sweep A9d). The
    // row vector `h`'s kind names (Object, Subsystem, AiNode, Condition):
    // its size, its capacity and its count of free slots. False for another
    // kind. Stateless.
    struct RowTableStats {
        size_t size = 0;
        size_t capacity = 0;
        size_t free = 0;
    };
    bool row_table_stats(int64_t h, RowTableStats* out) const;
    // TEST ONLY: gives that vector's spare capacity back (every row moves),
    // so the next row past its free slots reallocates it. A vector doubles
    // when it grows: without this each test that grows the table to move a
    // row pays twice the rows of the one before. False for another kind.
    // Throws std::logic_error while a released compute holds row references
    // (refuse_during_compute, as register_row).
    bool shrink_row_table(int64_t h);

    const ObjectRow* object(int64_t h) const;
    const SubsystemRow* subsystem(int64_t h) const;
    const PropertyRecord* property(int64_t h) const;
    // A property template's record for its C methods to write
    // (properties_native.cc), or nullptr. A write of a field a kernel reads
    // (the PropertyRecord fields, not its members) is followed by
    // bump_epoch(), as every generic setter bumps it.
    PropertyRecord* property_mut(int64_t h);
    // An ObjectClass's record for its C methods to write (objects_native.cc),
    // or nullptr; a write of a field a kernel reads is followed by
    // bump_epoch(), as every generic setter bumps it.
    ObjectRow* object_mut(int64_t h);
    // A ShipSubsystem's record for its C methods to write
    // (subsystems_native.cc), or nullptr; a write of a field a kernel reads
    // is followed by bump_epoch(), as every generic setter bumps it.
    SubsystemRow* subsystem_mut(int64_t h);
    void bump_epoch() { ++epoch_; }
    const SetRow* set(int64_t h) const;
    const ProfileRowSet* profile(int64_t h) const;
    const AmmoRow* ammo(int64_t h) const;
    const AiNodeRow* ai_node(int64_t h) const;
    const ConditionRow* condition(int64_t h) const;
    // An AI node's / condition's record for its C methods to write
    // (ai_native_objects.cc), or nullptr. Each write is followed by
    // bump_epoch(), as every generic setter bumps it.
    AiNodeRow* ai_node_mut(int64_t h);
    ConditionRow* condition_mut(int64_t h);

    // The K3 torpedo table (torpedo_table.h). Its writes do not bump the
    // epoch: no K1/K2 answer reads a torpedo row.
    TorpedoTable& torpedoes() { return torpedoes_; }
    const TorpedoTable& torpedoes() const { return torpedoes_; }
    // A torpedo ref field (_target_ship / _source_ship: Object,
    // _containing_set: Set). Throws std::invalid_argument for a stale
    // torpedo handle or a live ref of the wrong kind / a stale ref.
    void set_torpedo_ref(int64_t torp, TorpField f, int64_t ref);
    // `_mount_key` (`set` false: None): `target` an Object handle and
    // `sub` a Subsystem handle, each -1 or kRefUnrepresentable too. The
    // row recomputes its attributed flag (torpedo_table.h).
    void set_torpedo_mount(int64_t torp, bool set, int64_t target,
                           int64_t sub, const Vec3& offset);
    // The key's target, re-checked as torpedo_ref (a since-freed row reads
    // kRefUnrepresentable).
    int64_t torpedo_mount_target(const TorpedoRow& row) const;
    // A torpedo row's ref (the three refs and _mount_key's subsystem),
    // re-checked: a since-freed row reads kRefUnrepresentable (-2), NOT -1
    // as get_ref does -- the torpedo holds its referents strongly, so a dead
    // handle means the referent's row was dropped, not that it is gone.
    int64_t torpedo_ref(const TorpedoRow& row, TorpField f) const;

private:
    template <class T>
    struct Table {
        std::vector<T> rows;
        std::vector<uint32_t> gen;
        std::vector<uint8_t> live;
        std::vector<uint32_t> free;
    };

    template <class T>
    const T* find(const Table<T>& t, int64_t h, Kind want) const;
    // Throws std::invalid_argument unless `h` is a live handle of `want`.
    template <class T>
    T& checked(Table<T>& t, int64_t h, Kind want);
    template <class T>
    int64_t alloc(Table<T>& t, Kind kind);
    template <class T>
    void release(Table<T>& t, int64_t h);
    template <class T>
    void clear_table(Table<T>& t);
    bool ref_live(int64_t h, Kind want) const;
    // Runs fn(row) on the row `h` names, which must be of kind `want`.
    template <class Fn>
    decltype(auto) visit(int64_t h, Kind want, Fn&& fn);
    template <class Fn>
    decltype(auto) visit(int64_t h, Kind want, Fn&& fn) const;

    void clear_owned_state() {
        sensor_.clear();
        nebula_.clear();
        radiation_.clear();
        defensive_.clear();
    }

    const TransformStore& store_;
    Table<ObjectRow> objects_;
    Table<SubsystemRow> subsystems_;
    Table<PropertyRecord> properties_;
    Table<SetRow> sets_;
    Table<ProfileRowSet> profiles_;
    Table<AmmoRow> ammo_;
    Table<AiNodeRow> ai_nodes_;
    Table<ConditionRow> conditions_;
    std::unordered_map<int64_t, int64_t> by_obj_id_;
    TorpedoTable torpedoes_;
    Globals globals_;
    SensorState sensor_;
    NebulaTrackerState nebula_;
    RadiationState radiation_;
    DefensiveCloakState defensive_;
    uint64_t epoch_ = 0;
    uint64_t part_gen_ = 1;
    // SubsystemRow::held_offset_stamp's source: never reused, clear()
    // included.
    uint64_t offset_stamp_ = 0;
    // Articulation inputs: the interned leaves and each one's rig (by id).
    std::vector<std::string> leaf_names_;
    std::unordered_map<std::string, int32_t> leaf_ids_;
    std::vector<Rig> rigs_;
    std::vector<uint8_t> rig_bad_;  // by leaf id: set_rig_unrepresentable
};

Mirror& mirror();  // process-wide; reads positions from transform_store()

}  // namespace dauntless::combat
