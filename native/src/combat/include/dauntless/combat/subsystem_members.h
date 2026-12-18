// dauntless/combat/subsystem_members.h -- a subsystem's per-kind records (C
// runtime phase 2 Task 9; spec docs/superpowers/specs/2026-11-21-c-runtime-
// phase2-native-objects-design.md §5.1, §5.3 "the omnibus SubsystemRow
// becomes per-kind C++ classes"; ruling T9-2).
//
// A ShipSubsystem is a native object: its record is the combat mirror's
// Subsystem row (mirror.h SubsystemRow), written by the subsystem family's
// C methods (native/src/host/subsystems_native.cc) and read by the kernels
// and stages. The row holds the state EVERY subsystem has; each kind's own
// state is one of the classes below, and a row carries only its own
// kind's:
//
//   SubsystemBase           every ShipSubsystem's members no kernel reads
//                           (the damage flag, the target / primary flags, a
//                           strip's width, the WeaponsDisplay icon
//                           descriptor, the DamageDisplay placement): on
//                           every row (SubsystemRow::members).
//   SubsystemPowered        a PoweredSubsystem's consumer state (the on
//                           flag, the power wanted / received, the
//                           efficiency, the class's power mode): present on
//                           a powered row only (SubsystemRow::powered()),
//                           by construction of the callers: powered_mut()
//                           never refuses, it makes the record on any row.
//   and ONE kind record (SubsystemRow::kind()), none for a hull or a plain
//   subsystem:
//   SubsystemPowerPlant     PowerSubsystem: the battery pools, the conduit
//                           currents, the interval clock, the watchers.
//   SubsystemShields        ShieldSubsystem: the six faces, the ramp, the
//                           charge accumulator, the face watchers.
//   SubsystemSensors        SensorSubsystem: the range, the known objects,
//                           the probes.
//   SubsystemImpulse        ImpulseEngineSubsystem: the four motion limits.
//   SubsystemWarp           WarpEngineSubsystem: the warp state, the
//                           transition, the dewarp slide, the placement.
//   SubsystemRepair         RepairSubsystem: the queue, the notified set.
//   SubsystemCloak          CloakingSubsystem: the cloak state and clock,
//                           the backup reserve, the reserve drain.
//
//   SubsystemEnergyWeapon   PhaserBank / TractorBeam (BC's EnergyWeapon):
//                           the charge, the depleted latch, the power
//                           setting, the beam-on countdown and dwell.
//   SubsystemPulseWeapon    PulseWeapon: an energy weapon's state plus the
//                           cooldown, the charge watcher's value and checks
//                           and the projectile module's launch values.
//   SubsystemTube           TorpedoTube: the ready rounds, the delays, the
//                           reload slots, the skew flag.
//   SubsystemTorpedoSystem  TorpedoSystem: the ship-wide stagger stamp, the
//                           selected slot, the ammo slot table.
//   SubsystemPhaserSystem   PhaserSystem: the power level.
//   SubsystemTractorSystem  TractorBeamSystem: the mode, the firing-edge
//                           latch, the emitter cursor, the engagement.
//
// and, like SubsystemPowered, two weapon parts present on the rows that
// have them (C runtime phase 2 Task 11):
//   SubsystemWeapon         every Weapon or WeaponSystem (ours: the energy
//                           emitters are both): the target, its offset and
//                           the offset's source, the fire timer, the firing
//                           flag (SubsystemRow::weapon()).
//   SubsystemWeaponSystem   a WeaponSystem's (the systems and the energy
//                           emitters): the held trigger, the target list,
//                           the BC tick cursors, the chain and group modes,
//                           single fire (SubsystemRow::wsys()).
// A pulse cannon's record starts as an energy weapon's when an energy field
// is written first (an object no constructor ran on) and is widened to the
// pulse record, its energy state kept, by the first pulse field's write
// (SubsystemRow::pulse_mut): the one widening a row allows. The class tags
// pushed for every subsystem (power_kind, is_repair_bay, dmg_class,
// warp_in_kind, ...) stay on the row: they are how a row says what it is.
//
// One handle kind (Kind::Subsystem) for every kind (ruling T5-5: a kind is
// added only when the split needs one; it does not): a subsystem reference
// (a parent, a mount, a child, a queue entry) names a subsystem of any
// kind, so per-kind handle kinds would make every reference a union.
//
// A kind record is made by the kind's own constructor (subsystem_init) or,
// for an object no constructor ran on (a test's registered stand-in), by
// the first write of one of its fields. A read of a kind the row does not
// hold answers that kind's defaults (the values the omnibus row's unwritten
// fields read), so a kernel reading "this subsystem's shields" off a hull
// sees no shields. A write of another kind's field throws (mirror.h
// SubsystemRow::kind_mut, std::invalid_argument): a row is one kind. Python-free (the combat
// library never includes Python).
#pragma once

#include <array>
#include <cstdint>
#include <limits>
#include <variant>
#include <vector>

namespace dauntless::combat {

struct SubsystemBase {
    int64_t damaged = 0;     // SetDamaged: bool(v)
    int64_t targetable = 1;  // SetTargetable: int(v)
    int64_t primary = 0;     // SetPrimary: int(v)
    double width = 0.0;      // a phaser strip's lateral size (SetProperty)
    // The WeaponsDisplay icon descriptor (SetProperty from the property's).
    int64_t icon_num = 0;
    double icon_position_x_px = 0.0, icon_position_y_px = 0.0;
    int64_t icon_above_ship = 0;
    int64_t indicator_icon_num = 0;
    double indicator_icon_position_x_px = 0.0, indicator_icon_position_y_px = 0.0;
    // The DamageDisplay placement (SetProperty from GetPosition2D).
    double position_2d[2] = {0.0, 0.0};
};

// The row's members no kernel reads (SubsystemRow::members).
struct SubsystemMembers {
    SubsystemBase base;
};

// Every field below keeps its mirror Field id (mirror.h Field): the generic
// surface, combat_dump and the gtests name it.

struct SubsystemPowered {
    int64_t _is_on = 0;
    double _power_factor = 0.0, _efficiency = 0.0, _normal_power = 0.0;
    double _power_wanted = 0.0, _power_received = 0.0;
    double _power_percentage_wanted = 0.0;
    int64_t POWER_MODE = 0, DRAWS_DIRECT_FROM_MAIN = 0;
    double current_power = 0.0;  // SetPowerPerSecond: float(v) (no Field)
};

struct SubsystemPowerPlant {
    double _available_power = 0.0, _main_battery_power = 0.0,
           _backup_battery_power = 0.0, _main_conduit_current = 0.0,
           _backup_conduit_current = 0.0, _interval_elapsed = 0.0,
           _power_dispensed = 0.0, _power_wanted_total = 0.0;
    int64_t _breach_fired = 0;
    int64_t power_watch_ok = 0;
    std::vector<double> power_watch_values, power_watch_checks;
};

struct SubsystemShields {
    std::vector<double> _current_shields, _max_shields, _ramp_fraction,
        _ramp_set;
    // sum(_max_shields) > 0.0, derived by the mirror on every write of
    // _max_shields (mirror.cc derive_after_floats). Read-only.
    int64_t has_shields = 0;
    std::vector<double> _charge_per_second, shield_watch_values,
        shield_watch_checks;
    double _charge_accum = 0.0;
    int64_t shield_watch_ok = 0;
};

struct SubsystemSensors {
    double _base_sensor_range = 0.0;
    std::vector<int64_t> _known_objects;  // sorted, unique (set semantics)
    std::vector<int64_t> _probe_ids;      // list order
    int64_t max_probes = 0;  // SetMaxProbes: int(v) (no Field)
    int64_t num_probes = 0;  // SetNumProbes: int(v) (no Field)
};

struct SubsystemImpulse {
    double _max_speed = 0.0, _max_accel = 0.0, _max_angular_velocity = 0.0,
           _max_angular_accel = 0.0;
};

struct SubsystemWarp {
    int64_t _warp_state = 0;
    std::vector<double> _transition_remaining, _dewarp_drive;
    int64_t _transition_remaining_set = 0, _placement = -1;
};

// A bay's queue (subsystem handles in order; -2 for a member the mirror
// cannot name, kept by the shadow's `_queue_keep`) and the members already
// told ET_REPAIR_CANNOT_BE_COMPLETED (handles, sorted). C runtime phase 2
// Task 10: the queue's writers are the bay's C methods
// (native/src/host/subsystems_native.cc) and the native repair piece. A
// PARKED record holds no live handle: parking turns every queue entry into
// -2 (its keep answers) and the notified set into the queue POSITIONS it
// named (parked_notified), and unparking re-derives both from the keeps,
// so a stale handle never survives a reset.
struct SubsystemRepair {
    std::vector<int64_t> _queue, _cannot_complete_notified;
    std::vector<int64_t> parked_notified;  // queue positions, parked only
};

struct SubsystemCloak {
    int64_t _cloak_state = 0;
    double _transition_elapsed = 0.0, _transition_duration = 0.0;
    double _backup_reserve = 0.0;
    double CLOAK_RESERVE_DRAIN_PER_SECOND = 0.0;
};

// ── The weapon kinds (C runtime phase 2 Task 11) ────────────────────────────

using WeaponVec3 = std::array<double, 3>;

// Every Weapon / WeaponSystem's. THE OFFSET SOURCE (phase 6 A3;
// k1_fire_control.h, THE WALK OFFSET): target_offset_src / _stamp name the
// system whose `_held_offset` OBJECT this `_target_offset` holds (-1 not
// known); every set of `_target_offset` makes it -1 first.
struct SubsystemWeapon {
    int64_t _target = -1;
    WeaponVec3 _target_offset{0, 0, 0};
    bool target_offset_set = false;
    int64_t target_offset_src = -1;
    uint64_t target_offset_src_stamp = 0;
    double _fire_timer = 0.0;
    int64_t _firing = 0;
};

// A WeaponSystem's. held_offset_stamp: a mirror-wide stamp, new on EVERY
// set of `_held_offset` (0: never set since the row was made).
struct SubsystemWeaponSystem {
    int64_t _fire_held = 0, _held_target = -1;
    WeaponVec3 _held_offset{0, 0, 0};
    bool held_offset_set = false;
    uint64_t held_offset_stamp = 0;
    std::vector<int64_t> _target_list;
    int64_t _force_update = 0, _last_weapon_idx = 0, _last_group_fired = 0,
            _firing_chain_mode = 0, _group_fire_mode = 0, _single_fire = 0;
};

struct SubsystemEnergyWeapon {
    double _charge_level = 0.0, _max_charge = 0.0, _min_firing_charge = 0.0;
    int64_t _depleted = 0;
    double _normal_discharge_rate = 0.0;
    int64_t _power_setting = 0;
    double _beam_on_countdown = 0.0, _dwell = 0.0, _recharge_rate = 0.0;
};

struct SubsystemPulseWeapon : SubsystemEnergyWeapon {
    double _cooldown_remaining = 0.0, _cooldown_time = 0.0;
    int64_t _watch_checks = 0;
    double _watch_value = 0.0;
    // The projectile module's (the launch cache's push_pulse, launch_cache.h).
    double launch_speed = 0.0, lifetime = 0.0;
    int64_t module_ok = 0;
};

struct SubsystemTube {
    int64_t _num_ready = 0, _max_ready = 0;
    double _last_fire_time = 0.0, _immediate_delay = 0.0;
    int64_t _skew_fire = 0;
    double _reload_delay = 0.0;
    std::vector<double> _reload_timers, _reload_advanced_at;
};

struct SubsystemTorpedoSystem {
    double _last_system_fire_time = 0.0;
    int64_t _selected_slot = -1;
    std::vector<int64_t> _ammo_by_slot;
};

struct SubsystemPhaserSystem {
    int64_t _power_level = 0;
};

struct SubsystemTractorSystem {
    int64_t _mode = 0, _was_firing = 0, _next_emitter_index = 0,
            engage_kind = 0;
    WeaponVec3 engage_point{0, 0, 0};
};

// Which kind record a row holds (the variant's index).
enum class SubsystemKind : int32_t {
    None = 0, PowerPlant, Shields, Sensors, Impulse, Warp, Repair, Cloak,
    EnergyWeapon, PulseWeapon, Tube, TorpedoSystem, PhaserSystem,
    TractorSystem
};

using SubsystemKindRecord =
    std::variant<std::monostate, SubsystemPowerPlant, SubsystemShields,
                 SubsystemSensors, SubsystemImpulse, SubsystemWarp,
                 SubsystemRepair, SubsystemCloak, SubsystemEnergyWeapon,
                 SubsystemPulseWeapon, SubsystemTube, SubsystemTorpedoSystem,
                 SubsystemPhaserSystem, SubsystemTractorSystem>;

// The kind of record type P (its variant index).
template <class P> constexpr SubsystemKind kind_of();
template <> constexpr SubsystemKind kind_of<SubsystemPowerPlant>() { return SubsystemKind::PowerPlant; }
template <> constexpr SubsystemKind kind_of<SubsystemShields>() { return SubsystemKind::Shields; }
template <> constexpr SubsystemKind kind_of<SubsystemSensors>() { return SubsystemKind::Sensors; }
template <> constexpr SubsystemKind kind_of<SubsystemImpulse>() { return SubsystemKind::Impulse; }
template <> constexpr SubsystemKind kind_of<SubsystemWarp>() { return SubsystemKind::Warp; }
template <> constexpr SubsystemKind kind_of<SubsystemRepair>() { return SubsystemKind::Repair; }
template <> constexpr SubsystemKind kind_of<SubsystemCloak>() { return SubsystemKind::Cloak; }
template <> constexpr SubsystemKind kind_of<SubsystemEnergyWeapon>() { return SubsystemKind::EnergyWeapon; }
template <> constexpr SubsystemKind kind_of<SubsystemPulseWeapon>() { return SubsystemKind::PulseWeapon; }
template <> constexpr SubsystemKind kind_of<SubsystemTube>() { return SubsystemKind::Tube; }
template <> constexpr SubsystemKind kind_of<SubsystemTorpedoSystem>() { return SubsystemKind::TorpedoSystem; }
template <> constexpr SubsystemKind kind_of<SubsystemPhaserSystem>() { return SubsystemKind::PhaserSystem; }
template <> constexpr SubsystemKind kind_of<SubsystemTractorSystem>() { return SubsystemKind::TractorSystem; }

const char* subsystem_kind_name(SubsystemKind k);

// The defaults a row that does not hold P reads.
template <class P>
const P& kind_defaults() {
    static const P d{};
    return d;
}

}  // namespace dauntless::combat
