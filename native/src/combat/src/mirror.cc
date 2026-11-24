#if defined(__clang__)
#pragma clang fp contract(off)
#endif

#include "dauntless/combat/mirror.h"

#include <algorithm>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <string>

namespace dauntless::combat {

namespace {

struct FieldInfo {
    const char* name;
    Kind kind;
    FieldType type;
};

// Indexed by Field.
constexpr FieldInfo kInfo[] = {
    {"xform_index", Kind::Object, FieldType::I},
    {"xform_gen", Kind::Object, FieldType::I},
    {"obj_id", Kind::Object, FieldType::I},
    {"is_rock", Kind::Object, FieldType::I},
    {"is_meta_nebula", Kind::Object, FieldType::I},
    {"_dead", Kind::Object, FieldType::I},
    {"_dying", Kind::Object, FieldType::I},
    {"_hidden", Kind::Object, FieldType::I},
    {"_life_time", Kind::Object, FieldType::F},
    {"_containing_set", Kind::Object, FieldType::Ref},
    {"_radius", Kind::Object, FieldType::F},
    {"_scale", Kind::Object, FieldType::F},
    {"_sensor_subsystem", Kind::Object, FieldType::Ref},
    {"_cloaking_subsystem", Kind::Object, FieldType::Ref},
    {"_hull", Kind::Object, FieldType::Ref},
    {"_fbm", Kind::Object, FieldType::Vec3},
    {"_seed", Kind::Object, FieldType::Vec3},
    {"spheres", Kind::Object, FieldType::Spheres},
    {"has_posed_parts", Kind::Object, FieldType::I},
    {"is_damageable", Kind::Object, FieldType::I},
    {"_velocity", Kind::Object, FieldType::Vec3},
    {"_phaser_system", Kind::Object, FieldType::Ref},
    {"_pulse_weapon_system", Kind::Object, FieldType::Ref},
    {"_tractor_beam_system", Kind::Object, FieldType::Ref},
    {"_torpedo_system", Kind::Object, FieldType::Ref},
    {"is_ship_class", Kind::Object, FieldType::I},
    {"_target_subsystem", Kind::Object, FieldType::Ref},
    {"_use_target_offset", Kind::Object, FieldType::I},
    {"_manual_target_offset", Kind::Object, FieldType::Vec3},
    {"_shield_subsystem", Kind::Object, FieldType::Ref},
    {"_shield_hull_box_center", Kind::Object, FieldType::Vec3},
    {"_shield_hull_box_half", Kind::Object, FieldType::Vec3},
    {"hull_box_set", Kind::Object, FieldType::I},
    {"_condition", Kind::Subsystem, FieldType::F},
    {"_max_condition", Kind::Subsystem, FieldType::F},
    {"_disabled_percentage", Kind::Subsystem, FieldType::F},
    {"_destroyed", Kind::Subsystem, FieldType::I},
    {"_radiation_out", Kind::Subsystem, FieldType::I},
    {"_radius", Kind::Subsystem, FieldType::F},
    {"_parent_subsystem", Kind::Subsystem, FieldType::Ref},
    {"_parent_ship", Kind::Subsystem, FieldType::Ref},
    {"_property", Kind::Subsystem, FieldType::Ref},
    {"_power_factor", Kind::Subsystem, FieldType::F},
    {"_base_sensor_range", Kind::Subsystem, FieldType::F},
    {"_known_objects", Kind::Subsystem, FieldType::Ids},
    {"_probe_ids", Kind::Subsystem, FieldType::Ids},
    {"_cloak_state", Kind::Subsystem, FieldType::I},
    {"weapon_kind", Kind::Subsystem, FieldType::I},
    {"_is_on", Kind::Subsystem, FieldType::I},
    {"_fire_held", Kind::Subsystem, FieldType::I},
    {"_held_target", Kind::Subsystem, FieldType::Ref},
    {"_held_offset", Kind::Subsystem, FieldType::Vec3},
    {"_target_list", Kind::Subsystem, FieldType::Ids},
    {"_force_update", Kind::Subsystem, FieldType::I},
    {"_last_weapon_idx", Kind::Subsystem, FieldType::I},
    {"_last_group_fired", Kind::Subsystem, FieldType::I},
    {"_firing_chain_mode", Kind::Subsystem, FieldType::I},
    {"_group_fire_mode", Kind::Subsystem, FieldType::I},
    {"_single_fire", Kind::Subsystem, FieldType::I},
    {"_children", Kind::Subsystem, FieldType::Ids},
    {"_last_system_fire_time", Kind::Subsystem, FieldType::F},
    {"_selected_slot", Kind::Subsystem, FieldType::I},
    {"_ammo_by_slot", Kind::Subsystem, FieldType::Ids},
    {"_fire_timer", Kind::Subsystem, FieldType::F},
    {"_firing", Kind::Subsystem, FieldType::I},
    {"_charge_level", Kind::Subsystem, FieldType::F},
    {"_max_charge", Kind::Subsystem, FieldType::F},
    {"_min_firing_charge", Kind::Subsystem, FieldType::F},
    {"_depleted", Kind::Subsystem, FieldType::I},
    {"_normal_discharge_rate", Kind::Subsystem, FieldType::F},
    {"_power_setting", Kind::Subsystem, FieldType::I},
    {"_cooldown_remaining", Kind::Subsystem, FieldType::F},
    {"_cooldown_time", Kind::Subsystem, FieldType::F},
    {"_target", Kind::Subsystem, FieldType::Ref},
    {"_target_offset", Kind::Subsystem, FieldType::Vec3},
    {"_num_ready", Kind::Subsystem, FieldType::I},
    {"_max_ready", Kind::Subsystem, FieldType::I},
    {"_last_fire_time", Kind::Subsystem, FieldType::F},
    {"_immediate_delay", Kind::Subsystem, FieldType::F},
    {"_skew_fire", Kind::Subsystem, FieldType::I},
    {"_position", Kind::Subsystem, FieldType::Vec3},
    {"_direction", Kind::Subsystem, FieldType::Vec3},
    {"_up", Kind::Subsystem, FieldType::Vec3},
    {"_right", Kind::Subsystem, FieldType::Vec3},
    {"_arc_width_lo", Kind::Subsystem, FieldType::F},
    {"_arc_width_hi", Kind::Subsystem, FieldType::F},
    {"_arc_height_lo", Kind::Subsystem, FieldType::F},
    {"_arc_height_hi", Kind::Subsystem, FieldType::F},
    {"_arc_set", Kind::Subsystem, FieldType::I},
    {"launch_speed", Kind::Subsystem, FieldType::F},
    {"lifetime", Kind::Subsystem, FieldType::F},
    {"module_ok", Kind::Subsystem, FieldType::I},
    {"_length", Kind::Subsystem, FieldType::F},
    {"_beam_on_countdown", Kind::Subsystem, FieldType::F},
    {"_dwell", Kind::Subsystem, FieldType::F},
    {"has_shields", Kind::Subsystem, FieldType::I},
    {"_length_texture_tile_per_unit", Kind::Subsystem, FieldType::F},
    {"_phaser_width", Kind::Subsystem, FieldType::F},
    {"_main_radius", Kind::Subsystem, FieldType::F},
    {"_core_scale", Kind::Subsystem, FieldType::F},
    {"_taper_radius", Kind::Subsystem, FieldType::F},
    {"_taper_ratio", Kind::Subsystem, FieldType::F},
    {"_taper_min_length", Kind::Subsystem, FieldType::F},
    {"_taper_max_length", Kind::Subsystem, FieldType::F},
    {"_perimeter_tile", Kind::Subsystem, FieldType::F},
    {"_texture_speed", Kind::Subsystem, FieldType::F},
    {"_num_sides", Kind::Subsystem, FieldType::I},
    {"_outer_shell_color", Kind::Subsystem, FieldType::Vec4},
    {"_inner_core_color", Kind::Subsystem, FieldType::Vec4},
    {"_recharge_rate", Kind::Subsystem, FieldType::F},
    {"_reload_delay", Kind::Subsystem, FieldType::F},
    {"_reload_timers", Kind::Subsystem, FieldType::FloatList},
    {"_reload_advanced_at", Kind::Subsystem, FieldType::FloatList},
    {"_watch_checks", Kind::Subsystem, FieldType::I},
    {"_power_level", Kind::Subsystem, FieldType::I},
    {"_watch_value", Kind::Subsystem, FieldType::F},
    {"MaxCondition", Kind::Property, FieldType::F},
    {"MaxCondition_set", Kind::Property, FieldType::I},
    {"_firing_chains", Kind::Property, FieldType::IdLists},
    {"_groups", Kind::Property, FieldType::I},
    {"ships", Kind::Set, FieldType::Ids},
    {"nebulae", Kind::Set, FieldType::Ids},
    {"mapped", Kind::Set, FieldType::I},
    {"profile", Kind::Set, FieldType::Ref},
    {"anchor", Kind::Set, FieldType::Vec3},
    {"star", Kind::Set, FieldType::Vec3},
    {"rows", Kind::Profile, FieldType::Rows},
    {"full_concealment", Kind::Profile, FieldType::F},
    {"_unlimited", Kind::Ammo, FieldType::I},
    {"_available", Kind::Ammo, FieldType::I},
    {"_damage_radius_factor", Kind::Subsystem, FieldType::F},
    {"arriving", Kind::Object, FieldType::I},
    {"_max_torpedoes", Kind::Ammo, FieldType::I},
    {"ammo_launch_state", Kind::Ammo, FieldType::I},
    {"ammo_launch_speed", Kind::Ammo, FieldType::F},
    {"_threshold_state", Kind::Subsystem, FieldType::I},
    {"_invincible", Kind::Subsystem, FieldType::I},
    {"_critical", Kind::Subsystem, FieldType::I},
    {"_in_repair_queue", Kind::Subsystem, FieldType::I},
    {"dmg_class", Kind::Subsystem, FieldType::I},
    {"cond_watch_checks", Kind::Subsystem, FieldType::I},
    {"comb_watch_checks", Kind::Subsystem, FieldType::I},
    {"cond_watch_value", Kind::Subsystem, FieldType::F},
    {"comb_watch_value", Kind::Subsystem, FieldType::F},
    {"_current_shields", Kind::Subsystem, FieldType::FloatList},
    {"_max_shields", Kind::Subsystem, FieldType::FloatList},
    {"_ramp_fraction", Kind::Subsystem, FieldType::FloatList},
    {"_ramp_set", Kind::Subsystem, FieldType::FloatList},
    {"_hurtable", Kind::Object, FieldType::I},
    {"_max_damage", Kind::Subsystem, FieldType::F},
    {"_max_damage_distance", Kind::Subsystem, FieldType::F},
    {"_invincible", Kind::Object, FieldType::I},
    {"_splash_damage", Kind::Object, FieldType::F},
    {"_splash_damage_radius", Kind::Object, FieldType::F},
    {"_mass", Kind::Object, FieldType::F},
    {"_mode", Kind::Subsystem, FieldType::I},
    {"_was_firing", Kind::Subsystem, FieldType::I},
    {"_next_emitter_index", Kind::Subsystem, FieldType::I},
    {"engage_kind", Kind::Subsystem, FieldType::I},
    {"engage_point", Kind::Subsystem, FieldType::Vec3},
    {"_efficiency", Kind::Subsystem, FieldType::F},
    {"_normal_power", Kind::Subsystem, FieldType::F},
    {"slot0_launch_state", Kind::Property, FieldType::I},
    {"slot0_launch_speed", Kind::Property, FieldType::F},
    {"_current_speed", Kind::Object, FieldType::F},
    {"_current_angular_velocity", Kind::Object, FieldType::Vec3},
    {"_drift_velocity", Kind::Object, FieldType::Vec3},
    {"_target_angular_velocity_setpoint", Kind::Object, FieldType::Vec3},
    {"_angular_velocity", Kind::Object, FieldType::Vec3},
    {"_current_angular_velocity_state", Kind::Object, FieldType::I},
    {"_drift_velocity_state", Kind::Object, FieldType::I},
    {"_target_angular_velocity_setpoint_state", Kind::Object, FieldType::I},
    {"_angular_velocity_state", Kind::Object, FieldType::I},
    {"_speed_setpoint", Kind::Object, FieldType::FloatList},
    {"_angular_space", Kind::Object, FieldType::I},
    {"_static", Kind::Object, FieldType::I},
    {"_stationary", Kind::Object, FieldType::I},
    {"_insystem_warp_transit", Kind::Object, FieldType::I},
    {"_impulse_engine_subsystem", Kind::Object, FieldType::Ref},
    {"_power_percentage_wanted", Kind::Subsystem, FieldType::F},
    {"_max_speed", Kind::Subsystem, FieldType::F},
    {"_max_accel", Kind::Subsystem, FieldType::F},
    {"_max_angular_velocity", Kind::Subsystem, FieldType::F},
    {"_max_angular_accel", Kind::Subsystem, FieldType::F},
    {"_velocity_state", Kind::Object, FieldType::I},
    {"_angular_space_set", Kind::Object, FieldType::I},
    {"_charge_per_second", Kind::Subsystem, FieldType::FloatList},
    {"_charge_accum", Kind::Subsystem, FieldType::F},
    {"shield_watch_ok", Kind::Subsystem, FieldType::I},
    {"shield_watch_values", Kind::Subsystem, FieldType::FloatList},
    {"shield_watch_checks", Kind::Subsystem, FieldType::FloatList},
    {"_power_subsystem", Kind::Object, FieldType::Ref},
    {"_powered_consumers", Kind::Object, FieldType::Ids},
    {"_available_power", Kind::Subsystem, FieldType::F},
    {"_main_battery_power", Kind::Subsystem, FieldType::F},
    {"_backup_battery_power", Kind::Subsystem, FieldType::F},
    {"_main_conduit_current", Kind::Subsystem, FieldType::F},
    {"_backup_conduit_current", Kind::Subsystem, FieldType::F},
    {"_interval_elapsed", Kind::Subsystem, FieldType::F},
    {"_power_dispensed", Kind::Subsystem, FieldType::F},
    {"_power_wanted_total", Kind::Subsystem, FieldType::F},
    {"_breach_fired", Kind::Subsystem, FieldType::I},
    {"power_watch_ok", Kind::Subsystem, FieldType::I},
    {"power_watch_values", Kind::Subsystem, FieldType::FloatList},
    {"power_watch_checks", Kind::Subsystem, FieldType::FloatList},
    {"_power_wanted", Kind::Subsystem, FieldType::F},
    {"_power_received", Kind::Subsystem, FieldType::F},
    {"_backup_reserve", Kind::Subsystem, FieldType::F},
    {"POWER_MODE", Kind::Subsystem, FieldType::I},
    {"DRAWS_DIRECT_FROM_MAIN", Kind::Subsystem, FieldType::I},
    {"CLOAK_RESERVE_DRAIN_PER_SECOND", Kind::Subsystem, FieldType::F},
    {"power_kind", Kind::Subsystem, FieldType::I},
    {"PowerOutput", Kind::Property, FieldType::F},
    {"MainBatteryLimit", Kind::Property, FieldType::F},
    {"BackupBatteryLimit", Kind::Property, FieldType::F},
    {"MainConduitCapacity", Kind::Property, FieldType::F},
    {"BackupConduitCapacity", Kind::Property, FieldType::F},
    {"power_props_ok", Kind::Property, FieldType::I},
    {"_repair_subsystem", Kind::Object, FieldType::Ref},
    {"_transition_elapsed", Kind::Subsystem, FieldType::F},
    {"_transition_duration", Kind::Subsystem, FieldType::F},
    {"_repair_complexity", Kind::Subsystem, FieldType::F},
    {"_queue", Kind::Subsystem, FieldType::Ids},
    {"_cannot_complete_notified", Kind::Subsystem, FieldType::Ids},
    {"is_repair_bay", Kind::Subsystem, FieldType::I},
    {"MaxRepairPoints", Kind::Property, FieldType::F},
    {"NumRepairTeams", Kind::Property, FieldType::I},
    {"repair_props_ok", Kind::Property, FieldType::I},
    {"_motion_vel", Kind::Object, FieldType::FloatList},
    {"_target_angular_velocity_fraction", Kind::Object, FieldType::Vec3},
    {"_target_angular_velocity_fraction_state", Kind::Object, FieldType::I},
    {"_turn_goal", Kind::Object, FieldType::FloatList},
    {"_acceleration", Kind::Object, FieldType::FloatList},
    {"_warp_engine_subsystem", Kind::Object, FieldType::Ref},
    {"_warp_state", Kind::Subsystem, FieldType::I},
    {"turn_goal_owns_setpoint", Kind::Object, FieldType::I},
    {"ai_next_walk_due", Kind::Object, FieldType::F},
    {"has_ai", Kind::Object, FieldType::I},
    {"has_target", Kind::Object, FieldType::I},
    {"alert_level", Kind::Object, FieldType::I},
    {"MaxCondition_ok", Kind::Property, FieldType::I},
    {"groups_ok", Kind::Property, FieldType::I},
    {"chains_ok", Kind::Property, FieldType::I},
    {"_damage", Kind::Object, FieldType::FloatList},
    {"nebula_stock", Kind::Object, FieldType::I},
    {"nebula_sensor_saved", Kind::Object, FieldType::I},
    {"nebula_sensor_base", Kind::Object, FieldType::F},
    {"rad_accum", Kind::Object, FieldType::F},
    {"rad_accum_set", Kind::Object, FieldType::I},
    {"warp_lookup_stock", Kind::Object, FieldType::I},
    {"is_warping_stock", Kind::Subsystem, FieldType::I},
    {"def_hiding", Kind::Object, FieldType::I},
    {"def_elapsed", Kind::Object, FieldType::F},
    {"def_cooldown", Kind::Object, FieldType::F},
    {"def_cooldown_set", Kind::Object, FieldType::I},
    {"def_ship_stock", Kind::Object, FieldType::I},
    {"_transition_remaining", Kind::Subsystem, FieldType::FloatList},
    {"_transition_remaining_set", Kind::Subsystem, FieldType::I},
    {"_dewarp_drive", Kind::Subsystem, FieldType::FloatList},
    {"_placement", Kind::Subsystem, FieldType::Ref},
    {"warp_in_kind", Kind::Subsystem, FieldType::I},
    {"warp_hold_stock", Kind::Object, FieldType::I},
    {"ain_kind", Kind::AiNode, FieldType::I},
    {"ain_isa", Kind::AiNode, FieldType::I},
    {"ain_status", Kind::AiNode, FieldType::I},
    {"ain_has_focus", Kind::AiNode, FieldType::I},
    {"ain_got_focus_called", Kind::AiNode, FieldType::I},
    {"ain_next_update_time", Kind::AiNode, FieldType::F},
    {"ain_is_active_in_tree", Kind::AiNode, FieldType::I},
    {"ain_last_preprocess_status", Kind::AiNode, FieldType::I},
    {"ain_current_index", Kind::AiNode, FieldType::I},
    {"ain_loops_remaining", Kind::AiNode, FieldType::I},
    {"ain_interruptable", Kind::AiNode, FieldType::I},
    {"ain_skip_dormant", Kind::AiNode, FieldType::I},
    {"ain_activated", Kind::AiNode, FieldType::I},
    {"ain_activation_failed", Kind::AiNode, FieldType::I},
    {"ain_ship", Kind::AiNode, FieldType::Ref},
    {"ain_contained", Kind::AiNode, FieldType::Ref},
    {"ain_current_child", Kind::AiNode, FieldType::Ref},
    {"ain_ais", Kind::AiNode, FieldType::Ids},
    {"ain_ais_priority", Kind::AiNode, FieldType::Ids},
    {"ain_ais_version", Kind::AiNode, FieldType::I},
    {"ain_conditions", Kind::AiNode, FieldType::Ids},
    {"ain_pre_inst_set", Kind::AiNode, FieldType::I},
    {"ain_pre_inst_addr", Kind::AiNode, FieldType::I},
    {"ain_pre_inst_damage_event", Kind::AiNode, FieldType::I},
    {"ain_pre_method_set", Kind::AiNode, FieldType::I},
    {"ain_pre_method_truth", Kind::AiNode, FieldType::I},
    {"ain_pre_method_id", Kind::AiNode, FieldType::I},
    {"ain_eval_fn_set", Kind::AiNode, FieldType::I},
    {"ain_eval_fn_addr", Kind::AiNode, FieldType::I},
    {"cond_status", Kind::Condition, FieldType::I},
    {"ai_root", Kind::Object, FieldType::Ref},
    {"ain_memo_set", Kind::AiNode, FieldType::I},
    {"ain_memo_fn_addr", Kind::AiNode, FieldType::I},
    {"ain_memo_key", Kind::AiNode, FieldType::Ids},
    {"ain_memo_status", Kind::AiNode, FieldType::I},
    {"ain_arity_set", Kind::AiNode, FieldType::I},
    {"ain_arity_inst_addr", Kind::AiNode, FieldType::I},
    {"ain_arity_method_id", Kind::AiNode, FieldType::I},
    {"ain_arity", Kind::AiNode, FieldType::I},
    {"ain_select_latched", Kind::AiNode, FieldType::I},
    {"ain_focused", Kind::AiNode, FieldType::Ids},
    {"ain_focused_set", Kind::AiNode, FieldType::I},
    {"ain_active", Kind::AiNode, FieldType::Ids},
    {"ain_active_set", Kind::AiNode, FieldType::I},
    {"ship_target", Kind::Object, FieldType::Ref},
    {"obj_iid", Kind::Object, FieldType::I},
    {"obj_deleted", Kind::Object, FieldType::I},
    {"obj_eligible", Kind::Object, FieldType::I},
    {"ain_hook", Kind::AiNode, FieldType::I},
    {"ain_script_inst_set", Kind::AiNode, FieldType::I},
    {"ain_script_inst_addr", Kind::AiNode, FieldType::I},
    {"ain_focus_got", Kind::AiNode, FieldType::I},
    {"ain_focus_lost", Kind::AiNode, FieldType::I},
    {"ain_done_fired", Kind::AiNode, FieldType::I},
    {"ain_done_fired_set", Kind::AiNode, FieldType::I},
    {"ain_memo_verdict_fn_addr", Kind::AiNode, FieldType::I},
    {"ain_memo_verdict", Kind::AiNode, FieldType::I},
    {"cond_hook", Kind::Condition, FieldType::I},
    {"cond_active", Kind::Condition, FieldType::I},
    {"cond_inst_set", Kind::Condition, FieldType::I},
    {"cond_inst_addr", Kind::Condition, FieldType::I},
    {"cond_inst_activate", Kind::Condition, FieldType::I},
    {"cond_inst_deactivate", Kind::Condition, FieldType::I},
    {"set_frame_sys", Kind::Set, FieldType::I},
    {"set_frame_anchor", Kind::Set, FieldType::Vec3},
    {"set_in_manager", Kind::Set, FieldType::I},
};
static_assert(sizeof(kInfo) / sizeof(kInfo[0]) ==
              static_cast<size_t>(Field::kCount));

struct GlobalInfo {
    const char* name;
    bool is_int;
    double Globals::*f;
    int64_t Globals::*i;
};

// Indexed by Global.
constexpr GlobalInfo kGlobals[] = {
    {"sensorless_range_gu", false, &Globals::sensorless_range_gu, nullptr},
    {"cloak_bubble_cap_gu", false, &Globals::cloak_bubble_cap_gu, nullptr},
    {"overboost_threshold", false, &Globals::overboost_threshold, nullptr},
    {"min_blocker_radius_gu", false, &Globals::min_blocker_radius_gu, nullptr},
    {"conceal_cap", false, &Globals::conceal_cap, nullptr},
    {"dev_mode", true, nullptr, &Globals::dev_mode},
    {"occ_enabled", true, nullptr, &Globals::occ_enabled},
    {"enhanced_sensor_contest", true, nullptr,
     &Globals::enhanced_sensor_contest},
    {"CONCEAL_K", false, &Globals::CONCEAL_K, nullptr},
    {"LOCK_BREAK_T", false, &Globals::LOCK_BREAK_T, nullptr},
    {"HYSTERESIS", false, &Globals::HYSTERESIS, nullptr},
    {"PROFILE_CONCEALMENT_CAP", false, &Globals::PROFILE_CONCEALMENT_CAP,
     nullptr},
    {"CLOAK_RANGE_FACTOR", false, &Globals::CLOAK_RANGE_FACTOR, nullptr},
    {"CLOAK_DETECTION_BASE_GU", false, &Globals::CLOAK_DETECTION_BASE_GU,
     nullptr},
    {"TORPEDO_CONE_HALF_ANGLE", false, &Globals::TORPEDO_CONE_HALF_ANGLE,
     nullptr},
    {"PULSE_RANGE_GATE_SECONDS", false, &Globals::PULSE_RANGE_GATE_SECONDS,
     nullptr},
    {"PULSE_COST_SCALE_0", false, &Globals::PULSE_COST_SCALE_0, nullptr},
    {"PULSE_COST_SCALE_1", false, &Globals::PULSE_COST_SCALE_1, nullptr},
    {"PULSE_COST_SCALE_2", false, &Globals::PULSE_COST_SCALE_2, nullptr},
    {"FIRE_TIMER_THRESHOLD", false, &Globals::FIRE_TIMER_THRESHOLD, nullptr},
    {"PHASER_MAX_RANGE_GU", false, &Globals::PHASER_MAX_RANGE_GU, nullptr},
    {"BEAM_DWELL_FLUSH_S", false, &Globals::BEAM_DWELL_FLUSH_S, nullptr},
    {"SHIELD_ELLIPSOID_AXIS_SCALE", false,
     &Globals::SHIELD_ELLIPSOID_AXIS_SCALE, nullptr},
    {"LEAD_ACCEL_K", false, &Globals::LEAD_ACCEL_K, nullptr},
    {"PHASER_DISCHARGE_0", false, &Globals::PHASER_DISCHARGE_0, nullptr},
    {"PHASER_DISCHARGE_1", false, &Globals::PHASER_DISCHARGE_1, nullptr},
    {"PHASER_DISCHARGE_2", false, &Globals::PHASER_DISCHARGE_2, nullptr},
    {"PHASER_DISCHARGE_LEN", true, nullptr, &Globals::PHASER_DISCHARGE_LEN},
    {"BEAM_ON_DELAY_S", false, &Globals::BEAM_ON_DELAY_S, nullptr},
    {"PULSE_DAMAGE_SCALE_0", false, &Globals::PULSE_DAMAGE_SCALE_0, nullptr},
    {"PULSE_DAMAGE_SCALE_1", false, &Globals::PULSE_DAMAGE_SCALE_1, nullptr},
    {"PULSE_DAMAGE_SCALE_2", false, &Globals::PULSE_DAMAGE_SCALE_2, nullptr},
    {"TRACTOR_REFERENCE_MASS", false, &Globals::TRACTOR_REFERENCE_MASS,
     nullptr},
    {"TRACTOR_REFERENCE_SPEED_GUPS", false,
     &Globals::TRACTOR_REFERENCE_SPEED_GUPS, nullptr},
    {"TRACTOR_MAX_SPEED_GUPS", false, &Globals::TRACTOR_MAX_SPEED_GUPS,
     nullptr},
    {"TRACTOR_FALLBACK_MASS", false, &Globals::TRACTOR_FALLBACK_MASS, nullptr},
    {"TRACTOR_TOW_DRAG_FRACTION", false, &Globals::TRACTOR_TOW_DRAG_FRACTION,
     nullptr},
    {"TRACTOR_DOCK_GENTLE_FRACTION", false,
     &Globals::TRACTOR_DOCK_GENTLE_FRACTION, nullptr},
    {"TRACTOR_STANDOFF_MARGIN_GU", false,
     &Globals::TRACTOR_STANDOFF_MARGIN_GU, nullptr},
    {"TRACTOR_EPS", false, &Globals::TRACTOR_EPS, nullptr},
    {"TRACTOR_MAX_RANGE_GU", false, &Globals::TRACTOR_MAX_RANGE_GU, nullptr},
    {"SHIELD_CHARGE_PERIOD_S", false, &Globals::SHIELD_CHARGE_PERIOD_S,
     nullptr},
    {"POWER_INTERVAL", false, &Globals::POWER_INTERVAL, nullptr},
    {"MIN_RESERVE_TO_HOLD_CLOAK", false, &Globals::MIN_RESERVE_TO_HOLD_CLOAK,
     nullptr},
    {"player_handle", true, nullptr, &Globals::player_handle},
    {"art_dev_override", true, nullptr, &Globals::art_dev_override},
    {"RED_ALERT", true, nullptr, &Globals::RED_ALERT},
    {"YELLOW_ALERT", true, nullptr, &Globals::YELLOW_ALERT},
    {"field_unknown_threshold", false, &Globals::field_unknown_threshold,
     nullptr},
    {"nebula_unknown_threshold", false, &Globals::nebula_unknown_threshold,
     nullptr},
};
static_assert(sizeof(kGlobals) / sizeof(kGlobals[0]) ==
              static_cast<size_t>(Global::kCount));

const GlobalInfo& ginfo(Global g) {
    auto i = static_cast<int32_t>(g);
    if (i < 0 || i >= static_cast<int32_t>(Global::kCount))
        throw std::invalid_argument("combat mirror: unknown global " +
                                    std::to_string(i));
    return kGlobals[i];
}

const FieldInfo& info(Field f) {
    auto i = static_cast<int32_t>(f);
    if (i < 0 || i >= static_cast<int32_t>(Field::kCount))
        throw std::invalid_argument("combat mirror: unknown field " +
                                    std::to_string(i));
    return kInfo[i];
}

Kind ref_target_kind(Field f) {
    switch (f) {
        case Field::_containing_set: return Kind::Set;
        case Field::_sensor_subsystem:
        case Field::_cloaking_subsystem:
        case Field::_hull:
        case Field::_parent_subsystem:
        case Field::_phaser_system:
        case Field::_pulse_weapon_system:
        case Field::_tractor_beam_system:
        case Field::_torpedo_system:
        case Field::_target_subsystem:
        case Field::_shield_subsystem:
        case Field::_power_subsystem:
        case Field::_repair_subsystem:
        case Field::_warp_engine_subsystem:
        case Field::_impulse_engine_subsystem: return Kind::Subsystem;
        case Field::_parent_ship:
        case Field::_held_target:
        case Field::_placement:
        case Field::ain_ship:
        case Field::ship_target:
        case Field::_target: return Kind::Object;
        case Field::ain_contained:
        case Field::ain_current_child:
        case Field::ai_root: return Kind::AiNode;
        case Field::_property: return Kind::Property;
        case Field::profile: return Kind::Profile;
        default: return Kind::kCount;
    }
}

// Kernel M's point-or-none vectors: set_fv also sets their <name>_state.
bool point_or_none(Field f) {
    return f == Field::_current_angular_velocity ||
           f == Field::_drift_velocity ||
           f == Field::_target_angular_velocity_setpoint ||
           f == Field::_angular_velocity ||
           f == Field::_target_angular_velocity_fraction;
}

int64_t* point_state(ObjectRow& r, Field f) {
    switch (f) {
        case Field::_current_angular_velocity:
            return &r._current_angular_velocity_state;
        case Field::_drift_velocity: return &r._drift_velocity_state;
        case Field::_target_angular_velocity_setpoint:
            return &r._target_angular_velocity_setpoint_state;
        case Field::_angular_velocity: return &r._angular_velocity_state;
        case Field::_target_angular_velocity_fraction:
            return &r._target_angular_velocity_fraction_state;
        default: return nullptr;
    }
}

bool read_only(Field f) {
    // A point-or-none field's state is written by set_fv with its vector.
    return f == Field::xform_index || f == Field::xform_gen ||
           f == Field::obj_id || f == Field::_current_angular_velocity_state ||
           f == Field::_drift_velocity_state ||
           f == Field::_target_angular_velocity_setpoint_state ||
           f == Field::_angular_velocity_state ||
           f == Field::_target_angular_velocity_fraction_state ||
           f == Field::has_shields ||  // derived from _max_shields
           // The defensive-cloak state: Mirror::set_defensive only (it
           // keeps the tracked list the prune walks).
           f == Field::def_hiding || f == Field::def_elapsed ||
           f == Field::def_cooldown || f == Field::def_cooldown_set;
}

// ShieldSubsystem.HasShields (subsystems.py): `1 if sum(self._max_shields) >
// 0.0 else 0`. CPython 3.11's sum of floats is a plain left-to-right double
// sum from 0 (no compensation), so this is the same value bit for bit
// (platform: a later CPython's compensated sum could differ only where the
// faces cancel). Re-derived on every write of _max_shields (Stage 3e spec
// §2.3; our design: the flag is the row's fact, never a Python call).
template <class R> void derive_after_floats(R&, Field) {}
void derive_after_floats(SubsystemRow& r, Field f) {
    // A write of the owned _transition_remaining, Python's or native, makes
    // it present (Stage 4d Task 5; Field::_transition_remaining_set).
    if (f == Field::_transition_remaining) r.warp_mut()._transition_remaining_set = 1;
    if (f != Field::_max_shields) return;
    SubsystemShields& sh = r.shields_mut();
    double sum = 0.0;
    for (const double v : sh._max_shields) sum += v;
    sh.has_shields = sum > 0.0 ? 1 : 0;
}

// Per-row-type field lookups; the generic overloads find nothing.
template <class R> double* fptr(R&, Field) { return nullptr; }
template <class R> int64_t* iptr(R&, Field) { return nullptr; }
template <class R> int64_t* rptr(R&, Field) { return nullptr; }
template <class R> std::vector<int64_t>* idptr(R&, Field) { return nullptr; }
template <class R> Vec3* vptr(R&, Field) { return nullptr; }
template <class R> std::vector<double>* flptr(R&, Field) { return nullptr; }

// A row for a read: a subsystem row as const (its kind records read their
// defaults, never made), any other row as is.
template <class R>
decltype(auto) rd(R& r) {
    if constexpr (std::is_same_v<std::remove_const_t<R>, SubsystemRow>) return std::as_const(r);
    else return (r);
}

// A kind record of a subsystem row: the writer's (made when the row holds
// none) or the reader's (its defaults when the row does not hold it).
template <bool W, class R, class C, class M>
decltype(auto) kp(R& r, C get, M mut) {
    if constexpr (W) return (r.*mut)();
    else return (r.*get)();
}

double* fptr(ObjectRow& r, Field f) {
    switch (f) {
        case Field::_life_time: return &r._life_time;
        case Field::o_radius: return &r._radius;
        case Field::_scale: return &r._scale;
        case Field::_splash_damage: return &r._splash_damage;
        case Field::_splash_damage_radius: return &r._splash_damage_radius;
        case Field::_mass: return &r._mass;
        case Field::_current_speed: return &r._current_speed;
        case Field::ai_next_walk_due: return &r.ai_next_walk_due;
        case Field::nebula_sensor_base: return &r.nebula_sensor_base;
        case Field::rad_accum: return &r.rad_accum;
        case Field::def_elapsed: return &r.def_elapsed;
        case Field::def_cooldown: return &r.def_cooldown;
        default: return nullptr;
    }
}
int64_t* iptr(ObjectRow& r, Field f) {
    switch (f) {
        case Field::has_posed_parts: return &r.has_posed_parts;
        case Field::is_damageable: return &r.is_damageable;
        case Field::is_ship_class: return &r.is_ship_class;
        case Field::_use_target_offset: return &r._use_target_offset;
        case Field::hull_box_set: return &r.hull_box_set;
        case Field::xform_index: return &r.xform_index;
        case Field::xform_gen: return &r.xform_gen;
        case Field::obj_id: return &r.obj_id;
        case Field::is_rock: return &r.is_rock;
        case Field::is_meta_nebula: return &r.is_meta_nebula;
        case Field::_dead: return &r._dead;
        case Field::_dying: return &r._dying;
        case Field::_hidden: return &r._hidden;
        case Field::arriving: return &r.arriving;
        case Field::_hurtable: return &r._hurtable;
        case Field::o_invincible: return &r._invincible;
        case Field::_current_angular_velocity_state:
            return &r._current_angular_velocity_state;
        case Field::_drift_velocity_state: return &r._drift_velocity_state;
        case Field::_target_angular_velocity_setpoint_state:
            return &r._target_angular_velocity_setpoint_state;
        case Field::_angular_velocity_state:
            return &r._angular_velocity_state;
        case Field::_angular_space: return &r._angular_space;
        case Field::_static: return &r._static;
        case Field::_stationary: return &r._stationary;
        case Field::_insystem_warp_transit: return &r._insystem_warp_transit;
        case Field::_velocity_state: return &r._velocity_state;
        case Field::_angular_space_set: return &r._angular_space_set;
        case Field::_target_angular_velocity_fraction_state:
            return &r._target_angular_velocity_fraction_state;
        case Field::turn_goal_owns_setpoint:
            return &r.turn_goal_owns_setpoint;
        case Field::has_ai: return &r.has_ai;
        case Field::has_target: return &r.has_target;
        case Field::alert_level: return &r.alert_level;
        case Field::nebula_stock: return &r.nebula_stock;
        case Field::nebula_sensor_saved: return &r.nebula_sensor_saved;
        case Field::rad_accum_set: return &r.rad_accum_set;
        case Field::warp_lookup_stock: return &r.warp_lookup_stock;
        case Field::def_hiding: return &r.def_hiding;
        case Field::def_cooldown_set: return &r.def_cooldown_set;
        case Field::def_ship_stock: return &r.def_ship_stock;
        case Field::warp_hold_stock: return &r.warp_hold_stock;
        case Field::obj_iid: return &r.obj_iid;
        case Field::obj_deleted: return &r.obj_deleted;
        case Field::obj_eligible: return &r.obj_eligible;
        default: return nullptr;
    }
}
int64_t* rptr(ObjectRow& r, Field f) {
    switch (f) {
        case Field::_containing_set: return &r._containing_set;
        case Field::_sensor_subsystem: return &r._sensor_subsystem;
        case Field::_cloaking_subsystem: return &r._cloaking_subsystem;
        case Field::_hull: return &r._hull;
        case Field::_phaser_system: return &r._phaser_system;
        case Field::_pulse_weapon_system: return &r._pulse_weapon_system;
        case Field::_tractor_beam_system: return &r._tractor_beam_system;
        case Field::_torpedo_system: return &r._torpedo_system;
        case Field::_target_subsystem: return &r._target_subsystem;
        case Field::_shield_subsystem: return &r._shield_subsystem;
        case Field::_impulse_engine_subsystem:
            return &r._impulse_engine_subsystem;
        case Field::_warp_engine_subsystem:
            return &r._warp_engine_subsystem;
        case Field::_power_subsystem: return &r._power_subsystem;
        case Field::_repair_subsystem: return &r._repair_subsystem;
        case Field::ai_root: return &r.ai_root;
        case Field::ship_target: return &r.ship_target;
        default: return nullptr;
    }
}
Vec3* vptr(ObjectRow& r, Field f) {
    switch (f) {
        case Field::_velocity: return &r._velocity;
        case Field::_manual_target_offset: return &r._manual_target_offset;
        case Field::_shield_hull_box_center: return &r._shield_hull_box_center;
        case Field::_shield_hull_box_half: return &r._shield_hull_box_half;
        case Field::_fbm: return &r._fbm;
        case Field::_seed: return &r._seed;
        case Field::_current_angular_velocity:
            return &r._current_angular_velocity;
        case Field::_drift_velocity: return &r._drift_velocity;
        case Field::_target_angular_velocity_setpoint:
            return &r._target_angular_velocity_setpoint;
        case Field::_angular_velocity: return &r._angular_velocity;
        case Field::_target_angular_velocity_fraction:
            return &r._target_angular_velocity_fraction;
        default: return nullptr;
    }
}
std::vector<double>* flptr(ObjectRow& r, Field f) {
    if (f == Field::_speed_setpoint) return &r._speed_setpoint;
    if (f == Field::_acceleration) return &r._acceleration;
    if (f == Field::_turn_goal) return &r._turn_goal;
    if (f == Field::_damage) return &r._damage;
    return f == Field::_motion_vel ? &r._motion_vel : nullptr;
}
std::vector<int64_t>* idptr(ObjectRow& r, Field f) {
    return f == Field::_powered_consumers ? &r._powered_consumers : nullptr;
}

template <class R, bool W = !std::is_const_v<R>>
auto* fptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, double, const double>;
    Out* none = nullptr;
    switch (f) {
        case Field::_condition: return static_cast<Out*>(&r._condition);
        case Field::_length_texture_tile_per_unit: return static_cast<Out*>(&r._length_texture_tile_per_unit);
        case Field::_phaser_width: return static_cast<Out*>(&r._phaser_width);
        case Field::_main_radius: return static_cast<Out*>(&r._main_radius);
        case Field::_core_scale: return static_cast<Out*>(&r._core_scale);
        case Field::_taper_radius: return static_cast<Out*>(&r._taper_radius);
        case Field::_taper_ratio: return static_cast<Out*>(&r._taper_ratio);
        case Field::_taper_min_length: return static_cast<Out*>(&r._taper_min_length);
        case Field::_taper_max_length: return static_cast<Out*>(&r._taper_max_length);
        case Field::_perimeter_tile: return static_cast<Out*>(&r._perimeter_tile);
        case Field::_texture_speed: return static_cast<Out*>(&r._texture_speed);
        case Field::_max_condition: return static_cast<Out*>(&r._max_condition);
        case Field::_disabled_percentage: return static_cast<Out*>(&r._disabled_percentage);
        case Field::s_radius: return static_cast<Out*>(&r._radius);
        case Field::_power_factor: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._power_factor);
        case Field::_base_sensor_range: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::sensors, &SubsystemRow::sensors_mut)._base_sensor_range);
        case Field::_last_system_fire_time: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::torpedo_system, &SubsystemRow::torpedo_system_mut)._last_system_fire_time);
        case Field::_fire_timer: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::weapon, &SubsystemRow::weapon_mut)._fire_timer);
        case Field::_charge_level: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._charge_level);
        case Field::_max_charge: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._max_charge);
        case Field::_min_firing_charge: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._min_firing_charge);
        case Field::_normal_discharge_rate: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._normal_discharge_rate);
        case Field::_cooldown_remaining: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut)._cooldown_remaining);
        case Field::_cooldown_time: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut)._cooldown_time);
        case Field::_last_fire_time: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._last_fire_time);
        case Field::_immediate_delay: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._immediate_delay);
        case Field::_arc_width_lo: return static_cast<Out*>(&r._arc_width_lo);
        case Field::_arc_width_hi: return static_cast<Out*>(&r._arc_width_hi);
        case Field::_arc_height_lo: return static_cast<Out*>(&r._arc_height_lo);
        case Field::_arc_height_hi: return static_cast<Out*>(&r._arc_height_hi);
        case Field::launch_speed: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut).launch_speed);
        case Field::lifetime: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut).lifetime);
        case Field::_length: return static_cast<Out*>(&r._length);
        case Field::_beam_on_countdown: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._beam_on_countdown);
        case Field::_dwell: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._dwell);
        case Field::_recharge_rate: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._recharge_rate);
        case Field::_reload_delay: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._reload_delay);
        case Field::_watch_value: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut)._watch_value);
        case Field::_damage_radius_factor: return static_cast<Out*>(&r._damage_radius_factor);
        case Field::cond_watch_value: return static_cast<Out*>(&r.cond_watch_value);
        case Field::comb_watch_value: return static_cast<Out*>(&r.comb_watch_value);
        case Field::_max_damage: return static_cast<Out*>(&r._max_damage);
        case Field::_max_damage_distance: return static_cast<Out*>(&r._max_damage_distance);
        case Field::_efficiency: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._efficiency);
        case Field::_normal_power: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._normal_power);
        case Field::_power_percentage_wanted:
            return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._power_percentage_wanted);
        case Field::_max_speed: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::impulse, &SubsystemRow::impulse_mut)._max_speed);
        case Field::_max_accel: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::impulse, &SubsystemRow::impulse_mut)._max_accel);
        case Field::_max_angular_velocity: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::impulse, &SubsystemRow::impulse_mut)._max_angular_velocity);
        case Field::_max_angular_accel: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::impulse, &SubsystemRow::impulse_mut)._max_angular_accel);
        case Field::_charge_accum: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._charge_accum);
        case Field::_available_power: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._available_power);
        case Field::_main_battery_power: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._main_battery_power);
        case Field::_backup_battery_power: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._backup_battery_power);
        case Field::_main_conduit_current: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._main_conduit_current);
        case Field::_backup_conduit_current:
            return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._backup_conduit_current);
        case Field::_interval_elapsed: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._interval_elapsed);
        case Field::_power_dispensed: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._power_dispensed);
        case Field::_power_wanted_total: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._power_wanted_total);
        case Field::_power_wanted: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._power_wanted);
        case Field::_power_received: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._power_received);
        case Field::_backup_reserve: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::cloak, &SubsystemRow::cloak_mut)._backup_reserve);
        case Field::CLOAK_RESERVE_DRAIN_PER_SECOND:
            return static_cast<Out*>(&kp<W>(r, &SubsystemRow::cloak, &SubsystemRow::cloak_mut).CLOAK_RESERVE_DRAIN_PER_SECOND);
        case Field::_transition_elapsed: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::cloak, &SubsystemRow::cloak_mut)._transition_elapsed);
        case Field::_transition_duration: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::cloak, &SubsystemRow::cloak_mut)._transition_duration);
        case Field::_repair_complexity: return static_cast<Out*>(&r._repair_complexity);
        default: return none;
    }
}
double* fptr(SubsystemRow& r, Field f) { return fptr_sub(r, f); }
const double* fptr(const SubsystemRow& r, Field f) { return fptr_sub(r, f); }
template <class R, bool W = !std::is_const_v<R>>
auto* iptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, int64_t, const int64_t>;
    Out* none = nullptr;
    switch (f) {
        case Field::weapon_kind: return static_cast<Out*>(&r.weapon_kind);
        case Field::_num_sides: return static_cast<Out*>(&r._num_sides);
        case Field::_is_on: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut)._is_on);
        case Field::_fire_held: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._fire_held);
        case Field::_force_update: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._force_update);
        case Field::_last_weapon_idx: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._last_weapon_idx);
        case Field::_last_group_fired: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._last_group_fired);
        case Field::_firing_chain_mode: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._firing_chain_mode);
        case Field::_group_fire_mode: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._group_fire_mode);
        case Field::_single_fire: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._single_fire);
        case Field::_selected_slot: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::torpedo_system, &SubsystemRow::torpedo_system_mut)._selected_slot);
        case Field::_firing: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::weapon, &SubsystemRow::weapon_mut)._firing);
        case Field::_depleted: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._depleted);
        case Field::_power_setting: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::energy, &SubsystemRow::energy_mut)._power_setting);
        case Field::_num_ready: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._num_ready);
        case Field::_max_ready: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._max_ready);
        case Field::_skew_fire: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._skew_fire);
        case Field::_arc_set: return static_cast<Out*>(&r._arc_set);
        case Field::module_ok: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut).module_ok);
        case Field::has_shields: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut).has_shields);
        case Field::_destroyed: return static_cast<Out*>(&r._destroyed);
        case Field::_radiation_out: return static_cast<Out*>(&r._radiation_out);
        case Field::_cloak_state: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::cloak, &SubsystemRow::cloak_mut)._cloak_state);
        case Field::_watch_checks: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::pulse, &SubsystemRow::pulse_mut)._watch_checks);
        case Field::_power_level: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::phaser_system, &SubsystemRow::phaser_system_mut)._power_level);
        case Field::_threshold_state: return static_cast<Out*>(&r._threshold_state);
        case Field::_invincible: return static_cast<Out*>(&r._invincible);
        case Field::_critical: return static_cast<Out*>(&r._critical);
        case Field::_in_repair_queue: return static_cast<Out*>(&r._in_repair_queue);
        case Field::dmg_class: return static_cast<Out*>(&r.dmg_class);
        case Field::cond_watch_checks: return static_cast<Out*>(&r.cond_watch_checks);
        case Field::comb_watch_checks: return static_cast<Out*>(&r.comb_watch_checks);
        case Field::_mode: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tractor_system, &SubsystemRow::tractor_system_mut)._mode);
        case Field::_was_firing: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tractor_system, &SubsystemRow::tractor_system_mut)._was_firing);
        case Field::_next_emitter_index: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tractor_system, &SubsystemRow::tractor_system_mut)._next_emitter_index);
        case Field::engage_kind: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tractor_system, &SubsystemRow::tractor_system_mut).engage_kind);
        case Field::shield_watch_ok: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut).shield_watch_ok);
        case Field::_breach_fired: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut)._breach_fired);
        case Field::power_watch_ok: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut).power_watch_ok);
        case Field::POWER_MODE: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut).POWER_MODE);
        case Field::DRAWS_DIRECT_FROM_MAIN: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::powered, &SubsystemRow::powered_mut).DRAWS_DIRECT_FROM_MAIN);
        case Field::power_kind: return static_cast<Out*>(&r.power_kind);
        case Field::is_repair_bay: return static_cast<Out*>(&r.is_repair_bay);
        case Field::is_warping_stock: return static_cast<Out*>(&r.is_warping_stock);
        case Field::_warp_state: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::warp, &SubsystemRow::warp_mut)._warp_state);
        case Field::_transition_remaining_set:
            return static_cast<Out*>(&kp<W>(r, &SubsystemRow::warp, &SubsystemRow::warp_mut)._transition_remaining_set);
        case Field::warp_in_kind: return static_cast<Out*>(&r.warp_in_kind);
        default: return none;
    }
}
int64_t* iptr(SubsystemRow& r, Field f) { return iptr_sub(r, f); }
const int64_t* iptr(const SubsystemRow& r, Field f) { return iptr_sub(r, f); }
template <class R, bool W = !std::is_const_v<R>>
auto* rptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, int64_t, const int64_t>;
    Out* none = nullptr;
    switch (f) {
        case Field::_parent_subsystem: return static_cast<Out*>(&r._parent_subsystem);
        case Field::_parent_ship: return static_cast<Out*>(&r._parent_ship);
        case Field::_property: return static_cast<Out*>(&r._property);
        case Field::_held_target: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._held_target);
        case Field::_target: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::weapon, &SubsystemRow::weapon_mut)._target);
        case Field::_placement: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::warp, &SubsystemRow::warp_mut)._placement);
        default: return none;
    }
}
int64_t* rptr(SubsystemRow& r, Field f) { return rptr_sub(r, f); }
const int64_t* rptr(const SubsystemRow& r, Field f) { return rptr_sub(r, f); }
template <class R, bool W = !std::is_const_v<R>>
auto* idptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, std::vector<int64_t>, const std::vector<int64_t>>;
    Out* none = nullptr;
    switch (f) {
        case Field::_known_objects: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::sensors, &SubsystemRow::sensors_mut)._known_objects);
        case Field::_probe_ids: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::sensors, &SubsystemRow::sensors_mut)._probe_ids);
        case Field::_queue: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::repair, &SubsystemRow::repair_mut)._queue);
        case Field::_cannot_complete_notified:
            return static_cast<Out*>(&kp<W>(r, &SubsystemRow::repair, &SubsystemRow::repair_mut)._cannot_complete_notified);
        case Field::_target_list: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._target_list);
        case Field::_children: return static_cast<Out*>(&r._children);
        case Field::_ammo_by_slot: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::torpedo_system, &SubsystemRow::torpedo_system_mut)._ammo_by_slot);
        default: return none;
    }
}
std::vector<int64_t>* idptr(SubsystemRow& r, Field f) { return idptr_sub(r, f); }
const std::vector<int64_t>* idptr(const SubsystemRow& r, Field f) { return idptr_sub(r, f); }
template <class R, bool W = !std::is_const_v<R>>
auto* flptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, std::vector<double>, const std::vector<double>>;
    Out* none = nullptr;
    switch (f) {
        case Field::_reload_timers: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._reload_timers);
        case Field::_reload_advanced_at: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tube, &SubsystemRow::tube_mut)._reload_advanced_at);
        case Field::_current_shields: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._current_shields);
        case Field::_max_shields: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._max_shields);
        case Field::_ramp_fraction: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._ramp_fraction);
        case Field::_ramp_set: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._ramp_set);
        case Field::_charge_per_second: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut)._charge_per_second);
        case Field::shield_watch_values: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut).shield_watch_values);
        case Field::shield_watch_checks: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::shields, &SubsystemRow::shields_mut).shield_watch_checks);
        case Field::power_watch_values: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut).power_watch_values);
        case Field::power_watch_checks: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::plant, &SubsystemRow::plant_mut).power_watch_checks);
        case Field::_transition_remaining: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::warp, &SubsystemRow::warp_mut)._transition_remaining);
        case Field::_dewarp_drive: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::warp, &SubsystemRow::warp_mut)._dewarp_drive);
        default: return none;
    }
}
std::vector<double>* flptr(SubsystemRow& r, Field f) { return flptr_sub(r, f); }
const std::vector<double>* flptr(const SubsystemRow& r, Field f) { return flptr_sub(r, f); }
template <class R, bool W = !std::is_const_v<R>>
auto* vptr_sub(R& r, Field f) {
    using Out = std::conditional_t<W, Vec3, const Vec3>;
    Out* none = nullptr;
    switch (f) {
        case Field::_held_offset: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::wsys, &SubsystemRow::wsys_mut)._held_offset);
        case Field::_target_offset: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::weapon, &SubsystemRow::weapon_mut)._target_offset);
        case Field::_position: return static_cast<Out*>(&r._position);
        case Field::_direction: return static_cast<Out*>(&r._direction);
        case Field::_up: return static_cast<Out*>(&r._up);
        case Field::_right: return static_cast<Out*>(&r._right);
        case Field::engage_point: return static_cast<Out*>(&kp<W>(r, &SubsystemRow::tractor_system, &SubsystemRow::tractor_system_mut).engage_point);
        default: return none;
    }
}
Vec3* vptr(SubsystemRow& r, Field f) { return vptr_sub(r, f); }
const Vec3* vptr(const SubsystemRow& r, Field f) { return vptr_sub(r, f); }

double* fptr(PropertyRecord& r, Field f) {
    switch (f) {
        case Field::MaxCondition: return &r.MaxCondition;
        case Field::slot0_launch_speed: return &r.slot0_launch_speed;
        case Field::PowerOutput: return &r.PowerOutput;
        case Field::MainBatteryLimit: return &r.MainBatteryLimit;
        case Field::BackupBatteryLimit: return &r.BackupBatteryLimit;
        case Field::MainConduitCapacity: return &r.MainConduitCapacity;
        case Field::BackupConduitCapacity: return &r.BackupConduitCapacity;
        case Field::MaxRepairPoints: return &r.MaxRepairPoints;
        default: return nullptr;
    }
}
int64_t* iptr(PropertyRecord& r, Field f) {
    switch (f) {
        case Field::MaxCondition_set: return &r.MaxCondition_set;
        case Field::_groups: return &r._groups;
        case Field::slot0_launch_state: return &r.slot0_launch_state;
        case Field::power_props_ok: return &r.power_props_ok;
        case Field::NumRepairTeams: return &r.NumRepairTeams;
        case Field::repair_props_ok: return &r.repair_props_ok;
        case Field::MaxCondition_ok: return &r.MaxCondition_ok;
        case Field::groups_ok: return &r.groups_ok;
        case Field::chains_ok: return &r.chains_ok;
        default: return nullptr;
    }
}

int64_t* iptr(AmmoRow& r, Field f) {
    switch (f) {
        case Field::_unlimited: return &r._unlimited;
        case Field::_available: return &r._available;
        case Field::_max_torpedoes: return &r._max_torpedoes;
        case Field::ammo_launch_state: return &r.ammo_launch_state;
        default: return nullptr;
    }
}
double* fptr(AmmoRow& r, Field f) {
    return f == Field::ammo_launch_speed ? &r.ammo_launch_speed : nullptr;
}

int64_t* iptr(AiNodeRow& r, Field f) {
    switch (f) {
        case Field::ain_kind: return &r.ain_kind;
        case Field::ain_isa: return &r.ain_isa;
        case Field::ain_status: return &r.ain_status;
        case Field::ain_has_focus: return &r.ain_has_focus;
        case Field::ain_got_focus_called: return &r.ain_got_focus_called;
        case Field::ain_is_active_in_tree: return &r.ain_is_active_in_tree;
        case Field::ain_last_preprocess_status: return &r.ain_last_preprocess_status;
        case Field::ain_current_index: return &r.ain_current_index;
        case Field::ain_loops_remaining: return &r.ain_loops_remaining;
        case Field::ain_interruptable: return &r.ain_interruptable;
        case Field::ain_skip_dormant: return &r.ain_skip_dormant;
        case Field::ain_activated: return &r.ain_activated;
        case Field::ain_activation_failed: return &r.ain_activation_failed;
        case Field::ain_ais_version: return &r.ain_ais_version;
        case Field::ain_pre_inst_set: return &r.ain_pre_inst_set;
        case Field::ain_pre_inst_addr: return &r.ain_pre_inst_addr;
        case Field::ain_pre_inst_damage_event: return &r.ain_pre_inst_damage_event;
        case Field::ain_pre_method_set: return &r.ain_pre_method_set;
        case Field::ain_pre_method_truth: return &r.ain_pre_method_truth;
        case Field::ain_pre_method_id: return &r.ain_pre_method_id;
        case Field::ain_eval_fn_set: return &r.ain_eval_fn_set;
        case Field::ain_eval_fn_addr: return &r.ain_eval_fn_addr;
        case Field::ain_memo_set: return &r.ain_memo_set;
        case Field::ain_memo_fn_addr: return &r.ain_memo_fn_addr;
        case Field::ain_memo_status: return &r.ain_memo_status;
        case Field::ain_arity_set: return &r.ain_arity_set;
        case Field::ain_arity_inst_addr: return &r.ain_arity_inst_addr;
        case Field::ain_arity_method_id: return &r.ain_arity_method_id;
        case Field::ain_arity: return &r.ain_arity;
        case Field::ain_select_latched: return &r.ain_select_latched;
        case Field::ain_focused_set: return &r.ain_focused_set;
        case Field::ain_active_set: return &r.ain_active_set;
        case Field::ain_hook: return &r.ain_hook;
        case Field::ain_script_inst_set: return &r.ain_script_inst_set;
        case Field::ain_script_inst_addr: return &r.ain_script_inst_addr;
        case Field::ain_focus_got: return &r.ain_focus_got;
        case Field::ain_focus_lost: return &r.ain_focus_lost;
        case Field::ain_done_fired: return &r.ain_done_fired;
        case Field::ain_done_fired_set: return &r.ain_done_fired_set;
        case Field::ain_memo_verdict_fn_addr: return &r.ain_memo_verdict_fn_addr;
        case Field::ain_memo_verdict: return &r.ain_memo_verdict;
        default: return nullptr;
    }
}

double* fptr(AiNodeRow& r, Field f) {
    return f == Field::ain_next_update_time ? &r.ain_next_update_time : nullptr;
}

int64_t* rptr(AiNodeRow& r, Field f) {
    switch (f) {
        case Field::ain_ship: return &r.ain_ship;
        case Field::ain_contained: return &r.ain_contained;
        case Field::ain_current_child: return &r.ain_current_child;
        default: return nullptr;
    }
}

std::vector<int64_t>* idptr(AiNodeRow& r, Field f) {
    switch (f) {
        case Field::ain_ais: return &r.ain_ais;
        case Field::ain_ais_priority: return &r.ain_ais_priority;
        case Field::ain_conditions: return &r.ain_conditions;
        case Field::ain_memo_key: return &r.ain_memo_key;
        case Field::ain_focused: return &r.ain_focused;
        case Field::ain_active: return &r.ain_active;
        default: return nullptr;
    }
}

int64_t* iptr(ConditionRow& r, Field f) {
    switch (f) {
        case Field::cond_status: return &r.cond_status;
        case Field::cond_hook: return &r.cond_hook;
        case Field::cond_active: return &r.cond_active;
        case Field::cond_inst_set: return &r.cond_inst_set;
        case Field::cond_inst_addr: return &r.cond_inst_addr;
        case Field::cond_inst_activate: return &r.cond_inst_activate;
        case Field::cond_inst_deactivate: return &r.cond_inst_deactivate;
        default: return nullptr;
    }
}

int64_t* iptr(SetRow& r, Field f) {
    switch (f) {
        case Field::mapped: return &r.mapped;
        case Field::set_frame_sys: return &r.set_frame_sys;
        case Field::set_in_manager: return &r.set_in_manager;
        default: return nullptr;
    }
}
int64_t* rptr(SetRow& r, Field f) {
    return f == Field::profile ? &r.profile : nullptr;
}
std::vector<int64_t>* idptr(SetRow& r, Field f) {
    switch (f) {
        case Field::ships: return &r.ships;
        case Field::nebulae: return &r.nebulae;
        default: return nullptr;
    }
}
Vec3* vptr(SetRow& r, Field f) {
    switch (f) {
        case Field::anchor: return &r.anchor;
        case Field::star: return &r.star;
        case Field::set_frame_anchor: return &r.set_frame_anchor;
        default: return nullptr;
    }
}

double* fptr(ProfileRowSet& r, Field f) {
    return f == Field::full_concealment ? &r.full_concealment : nullptr;
}

[[noreturn]] void bad(const char* what, Field f) {
    throw std::invalid_argument(std::string("combat mirror: ") + what +
                                " (field " + info(f).name + ")");
}

// THE HANDLE LAYOUT (mirror.h).
constexpr int64_t kIndexMask = kHandleIndexMask;
constexpr uint32_t kGenMask = kHandleGenMask;

int64_t make_handle(uint32_t index, uint32_t gen, Kind kind) {
    return static_cast<int64_t>(index) |
           (static_cast<int64_t>(gen & kGenMask) << 32) |
           (static_cast<int64_t>(kind) << kHandleKindShift);
}

}  // namespace

const char* field_name(Field f) { return info(f).name; }
const char* global_name(Global g) { return ginfo(g).name; }
bool global_is_int(Global g) { return ginfo(g).is_int; }
Global global_by_name(const std::string& name) {
    for (int i = 0; i < static_cast<int>(Global::kCount); ++i)
        if (name == kGlobals[i].name) return static_cast<Global>(i);
    throw std::invalid_argument("combat mirror: unknown global '" + name + "'");
}
Kind field_kind(Field f) { return info(f).kind; }
FieldType field_type(Field f) { return info(f).type; }

Kind Mirror::kind_of(int64_t h) {
    if (h < 0) throw std::invalid_argument("combat mirror: bad handle");
    auto k = static_cast<int32_t>(handle_kind(h));
    if (!kind_has_table(static_cast<Kind>(k)) ||
        k >= static_cast<int32_t>(Kind::kCount))
        throw std::invalid_argument("combat mirror: bad handle kind");
    return static_cast<Kind>(k);
}

template <class T>
const T* Mirror::find(const Table<T>& t, int64_t h, Kind want) const {
    if (!handle_is_kind(h, static_cast<int64_t>(want))) return nullptr;
    auto index = static_cast<size_t>(h & kIndexMask);
    if (index >= t.rows.size() || !t.live[index]) return nullptr;
    if ((t.gen[index] & kGenMask) != static_cast<uint32_t>((h >> 32) & kGenMask))
        return nullptr;
    return &t.rows[index];
}

template <class T>
T& Mirror::checked(Table<T>& t, int64_t h, Kind want) {
    const T* p = find(t, h, want);
    if (!p)
        throw std::invalid_argument(
            "combat mirror: stale, freed or wrong-kind handle " +
            std::to_string(h));
    return const_cast<T&>(*p);
}

template <class T>
int64_t Mirror::alloc(Table<T>& t, Kind kind) {
    uint32_t index;
    if (!t.free.empty()) {
        index = t.free.back();
        t.free.pop_back();
        t.rows[index] = T{};
        t.gen[index] += 1;  // bump on reuse as well as on free
        t.live[index] = 1;
    } else {
        index = static_cast<uint32_t>(t.rows.size());
        t.rows.emplace_back();
        t.gen.push_back(0);
        t.live.push_back(1);
    }
    return make_handle(index, t.gen[index], kind);
}

template <class T>
void Mirror::release(Table<T>& t, int64_t h) {
    auto index = static_cast<uint32_t>(h & kIndexMask);
    t.rows[index] = T{};
    t.live[index] = 0;
    t.gen[index] += 1;
    t.free.push_back(index);
}

template <class T>
void Mirror::clear_table(Table<T>& t) {
    t.free.clear();
    for (size_t i = 0; i < t.rows.size(); ++i) {
        if (t.live[i]) {
            t.rows[i] = T{};
            t.live[i] = 0;
            t.gen[i] += 1;
        }
        t.free.push_back(static_cast<uint32_t>(i));
    }
}

template <class Fn>
decltype(auto) Mirror::visit(int64_t h, Kind want, Fn&& fn) {
    switch (want) {
        case Kind::Object: return fn(checked(objects_, h, want));
        case Kind::Subsystem: return fn(checked(subsystems_, h, want));
        case Kind::Property: return fn(checked(properties_, h, want));
        case Kind::Set: return fn(checked(sets_, h, want));
        case Kind::Ammo: return fn(checked(ammo_, h, want));
        case Kind::AiNode: return fn(checked(ai_nodes_, h, want));
        case Kind::Condition: return fn(checked(conditions_, h, want));
        case Kind::Profile: return fn(checked(profiles_, h, want));
        default:
            // A kind with no table yet (Torpedo, Chunk: mirror.h).
            throw std::invalid_argument("combat mirror: bad handle kind");
    }
}
template <class Fn>
decltype(auto) Mirror::visit(int64_t h, Kind want, Fn&& fn) const {
    return const_cast<Mirror*>(this)->visit(h, want, std::forward<Fn>(fn));
}

bool Mirror::ref_live(int64_t h, Kind want) const {
    switch (want) {
        case Kind::Object: return find(objects_, h, want) != nullptr;
        case Kind::Subsystem: return find(subsystems_, h, want) != nullptr;
        case Kind::Property: return find(properties_, h, want) != nullptr;
        case Kind::Set: return find(sets_, h, want) != nullptr;
        case Kind::Ammo: return find(ammo_, h, want) != nullptr;
        case Kind::AiNode: return find(ai_nodes_, h, want) != nullptr;
        case Kind::Condition: return find(conditions_, h, want) != nullptr;
        case Kind::Profile: return find(profiles_, h, want) != nullptr;
        default: return false;  // a kind with no table yet (mirror.h)
    }
}

bool Mirror::valid(int64_t h) const {
    if (h < 0) return false;
    auto k = static_cast<int32_t>(handle_kind(h));
    if (k >= static_cast<int32_t>(Kind::kCount) || !kind_has_table(static_cast<Kind>(k)))
        return false;
    return ref_live(h, static_cast<Kind>(k));
}

std::atomic<int>& compute_depth() {
    static std::atomic<int> depth{0};
    return depth;
}

void refuse_during_compute(const char* what) {
    if (compute_depth().load(std::memory_order_acquire) > 0)
        throw std::logic_error(
            std::string("combat mirror: ") + what +
            " while a released compute holds row references (another "
            "thread's call; mirror rows are built and freed on the main "
            "thread)");
}

int64_t Mirror::register_row(Kind kind, int64_t xform_index, int64_t xform_gen,
                             int64_t obj_id, uint64_t py_id) {
    refuse_during_compute("register_row");
    int64_t h;
    switch (kind) {
        case Kind::Object: {
            h = alloc(objects_, kind);
            ObjectRow& r = objects_.rows[h & kIndexMask];
            r.xform_index = xform_index;
            r.xform_gen = xform_gen;
            r.obj_id = obj_id;
            r.py_id = py_id;
            if (obj_id >= 0) by_obj_id_[obj_id] = h;
            break;
        }
        case Kind::Subsystem: h = alloc(subsystems_, kind); break;
        case Kind::Property: h = alloc(properties_, kind); break;
        case Kind::Set: h = alloc(sets_, kind); break;
        case Kind::Profile: h = alloc(profiles_, kind); break;
        case Kind::Ammo: h = alloc(ammo_, kind); break;
        case Kind::AiNode:
            h = alloc(ai_nodes_, kind);
            // Its `_ais` identity from birth (Stage 7c §5.2): never 0, so a
            // list pin (PinRef.version != 0) is never a node pin.
            ai_nodes_.rows[h & kIndexMask].ain_ais_version = next_ais_version();
            break;
        case Kind::Condition: h = alloc(conditions_, kind); break;
        default: throw std::invalid_argument("combat mirror: bad kind");
    }
    ++epoch_;
    return h;
}

int64_t Mirror::next_ais_version() {
    // Main thread only (rows are built and written there); process-wide
    // and never reset, so no version is ever reused (no ABA).
    static int64_t last = 0;
    return ++last;
}

int64_t Mirror::set_ai_children(int64_t h, std::vector<int64_t> ids,
                                std::vector<int64_t> prios, bool rebind) {
    refuse_during_compute("set_ai_children");
    for (int64_t x : ids)
        if (x != kRefUnrepresentable &&
            !handle_is_kind(x, static_cast<int64_t>(Kind::AiNode)))
            throw std::invalid_argument(
                "combat mirror: ain_ais: list entry is not an AiNode handle");
    if (!prios.empty() && prios.size() != ids.size())
        throw std::invalid_argument(
            "combat mirror: ain_ais_priority: one priority per entry, or none");
    AiNodeRow& r = checked(ai_nodes_, h, Kind::AiNode);
    const int64_t old = r.ain_ais_version;
    r.ain_ais = std::move(ids);
    r.ain_ais_priority = std::move(prios);
    if (rebind) r.ain_ais_version = next_ais_version();
    ++epoch_;
    return old;
}

void Mirror::unregister_row(int64_t h) {
    refuse_during_compute("unregister_row");
    Kind kind = kind_of(h);
    switch (kind) {
        case Kind::Object: {
            const ObjectRow& r = checked(objects_, h, kind);
            auto it = by_obj_id_.find(r.obj_id);
            if (it != by_obj_id_.end() && it->second == h) by_obj_id_.erase(it);
            release(objects_, h);
            sensor_.drop_object(h);
            nebula_.drop_object(h);
            break;
        }
        case Kind::Subsystem:
            checked(subsystems_, h, kind);
            release(subsystems_, h);
            sensor_.drop_mounts_of(h);
            break;
        case Kind::Property: checked(properties_, h, kind); release(properties_, h); break;
        case Kind::Set:
            checked(sets_, h, kind);
            release(sets_, h);
            sensor_.drop_set(h);
            break;
        case Kind::Ammo: checked(ammo_, h, kind); release(ammo_, h); break;
        case Kind::AiNode:
            checked(ai_nodes_, h, kind);
            release(ai_nodes_, h);
            break;
        case Kind::Condition:
            checked(conditions_, h, kind);
            release(conditions_, h);
            break;
        default: checked(profiles_, h, kind); release(profiles_, h); break;
    }
    ++epoch_;
}

void Mirror::clear() {
    // The property, AI node and condition tables are NOT cleared: a
    // property template's record and an AI node's or condition's are native
    // objects their shadows own, not mirror rows (mirror.h THE NATIVE
    // PROPERTY OBJECT, THE NATIVE AI NODE OBJECT). They outlive this (a
    // test's combat_clear); each record goes with its shadow (unregister_row
    // at the drain).
    clear_table(objects_);
    clear_table(subsystems_);
    clear_table(sets_);
    clear_table(profiles_);
    clear_table(ammo_);
    by_obj_id_.clear();
    torpedoes_.clear();
    globals_ = Globals{};
    part_gen_ = 1;
    leaf_names_.clear();
    leaf_ids_.clear();
    rigs_.clear();
    rig_bad_.clear();
    clear_owned_state();
    ++epoch_;
}

void Mirror::set_defensive(int64_t h, int64_t hiding, double elapsed,
                           int64_t cooldown_set, double cooldown) {
    ObjectRow& r = checked(objects_, h, Kind::Object);
    r.def_hiding = hiding;
    r.def_elapsed = elapsed;
    r.def_cooldown_set = cooldown_set;
    r.def_cooldown = cooldown;
    if (!r.def_tracked && (hiding != 0 || elapsed != 0.0 ||
                           cooldown_set != 0)) {
        r.def_tracked = true;
        defensive_.tracked.push_back(h);
    }
    ++epoch_;
}

void Mirror::prune_defensive(const std::vector<int64_t>& keep_sorted) {
    std::vector<int64_t> kept;
    kept.reserve(defensive_.tracked.size());
    for (const int64_t h : defensive_.tracked) {
        const ObjectRow* r = find(objects_, h, Kind::Object);
        if (r == nullptr) continue;  // freed: its state went with it
        ObjectRow& row = checked(objects_, h, Kind::Object);
        if (!std::binary_search(keep_sorted.begin(), keep_sorted.end(), h)) {
            row.def_hiding = 0;
            row.def_elapsed = 0.0;
            row.def_cooldown_set = 0;
            row.def_cooldown = 0.0;
        }
        if (row.def_hiding != 0 || row.def_elapsed != 0.0 ||
            row.def_cooldown_set != 0) {
            kept.push_back(h);
        } else {
            row.def_tracked = false;
        }
    }
    defensive_.tracked.swap(kept);
    ++epoch_;
}

void Mirror::clear_defensive() {
    for (const int64_t h : defensive_.tracked) {
        if (find(objects_, h, Kind::Object) == nullptr) continue;
        ObjectRow& row = checked(objects_, h, Kind::Object);
        row.def_hiding = 0;
        row.def_elapsed = 0.0;
        row.def_cooldown_set = 0;
        row.def_cooldown = 0.0;
        row.def_tracked = false;
    }
    defensive_.tracked.clear();
    ++epoch_;
}

void Mirror::clear_nebula_sensor_saved() {
    for (size_t i = 0; i < objects_.rows.size(); ++i)
        if (objects_.live[i]) objects_.rows[i].nebula_sensor_saved = 0;
    ++epoch_;
}

int64_t Mirror::find_by_obj_id(int64_t obj_id) const {
    auto it = by_obj_id_.find(obj_id);
    if (it == by_obj_id_.end()) return -1;
    return find(objects_, it->second, Kind::Object) ? it->second : -1;
}

void Mirror::set_obj_id_findable(int64_t h, bool findable) {
    if (kind_of(h) != Kind::Object)
        throw std::invalid_argument("combat mirror: not an Object row");
    const ObjectRow& r = checked(objects_, h, Kind::Object);
    if (r.obj_id < 0) return;
    if (findable) {
        by_obj_id_[r.obj_id] = h;
    } else {
        auto it = by_obj_id_.find(r.obj_id);
        if (it != by_obj_id_.end() && it->second == h) by_obj_id_.erase(it);
    }
    ++epoch_;
}

void Mirror::set_f(int64_t h, Field f, double v) {
    if (info(f).type != FieldType::F) bad("not a double field", f);
    if (read_only(f)) bad("read-only (constructor data or derived)", f);
    visit(h, info(f).kind, [&](auto& row) {
        double* p = fptr(row, f);
        if (!p) bad("field not on this row", f);
        *p = v;
    });
    ++epoch_;
}

// The records a weapon class tag implies (mirror.h weapon_kind; kinds
// 1-4 the phaser, pulse, tractor and torpedo systems, 5-8 the phaser bank,
// pulse cannon, tractor beam and tube; k0_charging.cc's constants).
static void make_weapon_kind(SubsystemRow& r) {
    const int64_t k = r.weapon_kind;
    if (k < 1 || k > 8) return;
    r.weapon_mut();
    if (k <= 7) r.wsys_mut();
    // A row that already holds a kind keeps it (a re-tag makes nothing; the
    // kernels refuse a tag whose record the row does not hold).
    if (r.kind() != SubsystemKind::None) return;
    switch (k) {
        case 1: r.phaser_system_mut(); break;
        case 3: r.tractor_system_mut(); break;
        case 4: r.torpedo_system_mut(); break;
        case 5: case 7: r.energy_mut(); break;
        case 6: r.pulse_mut(); break;
        case 8: r.tube_mut(); break;
        default: break;
    }
}

void Mirror::set_i(int64_t h, Field f, int64_t v) {
    if (info(f).type != FieldType::I) bad("not an int field", f);
    if (read_only(f)) bad("read-only (constructor data or derived)", f);
    visit(h, info(f).kind, [&](auto& row) {
        int64_t* p = iptr(row, f);
        if (!p) bad("field not on this row", f);
        *p = v;
        // A write of the owned _angular_space, Python's or native, makes it
        // present (Stage 4d Task 4; Field::_angular_space_set).
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, ObjectRow>)
            if (f == Field::_angular_space) row._angular_space_set = 1;
        // The weapon class tag says what the row is (C runtime phase 2 Task
        // 11): its kind record and weapon parts are made with it (a row
        // that already holds a kind keeps it).
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, SubsystemRow>)
            if (f == Field::weapon_kind) make_weapon_kind(row);
        // The EvalFunc memo verdict is the kept EvalFunc's (Stage 9+10 Task
        // B3): rebound to another address, the old function may die and its
        // address be reused, so the verdict is dropped with it.
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, AiNodeRow>)
            if (f == Field::ain_eval_fn_addr && row.ain_memo_verdict_fn_addr != v) {
                row.ain_memo_verdict_fn_addr = 0;
                row.ain_memo_verdict = 0;
            }
    });
    ++epoch_;
}

void Mirror::set_ref(int64_t h, Field f, int64_t target) {
    if (info(f).type != FieldType::Ref) bad("not a ref field", f);
    if (target != -1 && target != kRefUnrepresentable) {
        Kind tk = ref_target_kind(f);
        if (!ref_live(target, tk)) bad("ref target stale or wrong kind", f);
    }
    visit(h, info(f).kind, [&](auto& row) {
        int64_t* p = rptr(row, f);
        if (!p) bad("field not on this row", f);
        *p = target;
    });
    ++epoch_;
}

void Mirror::set_ids(int64_t h, Field f, const std::vector<int64_t>& ids) {
    if (info(f).type != FieldType::Ids) bad("not an id-list field", f);
    std::vector<int64_t> v = ids;
    auto entries_are = [&](Kind want) {
        for (int64_t x : v)
            if (x != kRefUnrepresentable &&
                !handle_is_kind(x, static_cast<int64_t>(want)))
                bad("list entry is not a handle of the field's kind", f);
    };
    if (f == Field::ships || f == Field::nebulae || f == Field::_target_list) {
        entries_are(Kind::Object);
    } else if (f == Field::_children || f == Field::_powered_consumers ||
               f == Field::_queue) {
        entries_are(Kind::Subsystem);
    } else if (f == Field::_ammo_by_slot) {
        // [slot, Ammo handle] pairs, in dict order; -1 is a slot holding
        // None.
        if (v.size() % 2 != 0) bad("expected [slot, handle] pairs", f);
        for (size_t i = 1; i < v.size(); i += 2)
            if (v[i] != kRefUnrepresentable && v[i] != -1 &&
                !handle_is_kind(v[i], static_cast<int64_t>(Kind::Ammo)))
                bad("list entry is not an Ammo handle", f);
    } else if (f == Field::ain_ais || f == Field::ain_focused ||
               f == Field::ain_active) {
        entries_are(Kind::AiNode);
    } else if (f == Field::ain_conditions) {
        entries_are(Kind::Condition);
    } else if (f == Field::_cannot_complete_notified) {
        entries_are(Kind::Subsystem);
        std::sort(v.begin(), v.end());
        v.erase(std::unique(v.begin(), v.end()), v.end());
    } else if (f == Field::_known_objects) {
        std::sort(v.begin(), v.end());
        v.erase(std::unique(v.begin(), v.end()), v.end());
    }
    visit(h, info(f).kind, [&](auto& row) {
        auto* p = idptr(row, f);
        if (!p) bad("field not on this row", f);
        *p = std::move(v);
    });
    ++epoch_;
}

namespace {
// A Vec4 field's storage and set-flag (SubsystemRow only).
Vec4* v4ptr(SubsystemRow& r, Field f, bool** set) {
    switch (f) {
        case Field::_outer_shell_color:
            *set = &r.outer_shell_color_set;
            return &r._outer_shell_color;
        case Field::_inner_core_color:
            *set = &r.inner_core_color_set;
            return &r._inner_core_color;
        default: return nullptr;
    }
}
}  // namespace

void Mirror::set_fv(int64_t h, Field f, const std::vector<double>& v) {
    if (info(f).type == FieldType::Vec4) {
        // 0 doubles: unset; 4: the colour. Nothing else.
        if (!(v.empty() || v.size() == 4)) bad("expected 0 or 4 doubles", f);
        SubsystemRow& row = checked(subsystems_, h, Kind::Subsystem);
        bool* set = nullptr;
        Vec4* p = v4ptr(row, f, &set);
        if (!p) bad("field not on this row", f);
        *p = v.empty() ? Vec4{0, 0, 0, 0} : Vec4{v[0], v[1], v[2], v[3]};
        *set = !v.empty();
        ++epoch_;
        return;
    }
    if (info(f).type != FieldType::Vec3) bad("not a 3-vector field", f);
    bool nullable = (f == Field::_fbm || f == Field::_seed ||
                     f == Field::_held_offset || f == Field::_target_offset ||
                     f == Field::_manual_target_offset);
    if (point_or_none(f)) {
        // 0 doubles: None (state 0); 3: a TGPoint3 (1); 4: unrepresentable
        // (2), the vector reads zero.
        if (!(v.empty() || v.size() == 3 || v.size() == 4))
            bad("expected 0, 3 or 4 doubles", f);
        ObjectRow& row = checked(objects_, h, Kind::Object);
        Vec3* p = vptr(row, f);
        *p = v.size() == 3 ? Vec3{v[0], v[1], v[2]} : Vec3{0, 0, 0};
        *point_state(row, f) = v.empty() ? 0 : (v.size() == 3 ? 1 : 2);
        ++epoch_;
        return;
    }
    if (!(v.size() == 3 || (nullable && v.empty())))
        bad("expected 3 doubles", f);
    visit(h, info(f).kind, [&](auto& row) {
        Vec3* p = vptr(row, f);
        if (!p) bad("field not on this row", f);
        if (!v.empty()) *p = {v[0], v[1], v[2]};
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, ObjectRow>) {
            if (f == Field::_fbm) row.fbm_set = !v.empty();
            if (f == Field::_seed) row.seed_set = !v.empty();
            if (f == Field::_manual_target_offset)
                row.manual_offset_set = !v.empty();
            // A TGPoint3 is what every writer stores (the owned field's
            // setter refuses anything else, Stage 3c).
            if (f == Field::_velocity) row._velocity_state = 1;
        }
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, SubsystemRow>) {
            if (f == Field::_held_offset) {
                row.wsys_mut().held_offset_set = !v.empty();
                row.wsys_mut().held_offset_stamp = ++offset_stamp_;  // a new object
            }
            if (f == Field::_target_offset) {
                row.weapon_mut().target_offset_set = !v.empty();
                row.weapon_mut().target_offset_src = -1;  // its object no longer known
            }
        }
    });
    ++epoch_;
}

void Mirror::set_target_offset_source(int64_t bank, int64_t sys,
                                      uint64_t stamp) {
    SubsystemRow& row = checked(subsystems_, bank, Kind::Subsystem);
    row.weapon_mut().target_offset_src = sys;
    row.weapon_mut().target_offset_src_stamp = stamp;
}

void Mirror::forget_offset_sources() {
    for (SubsystemRow& row : subsystems_.rows)
        if (row.is_weapon()) row.weapon_mut().target_offset_src = -1;
}

void Mirror::set_id_lists(int64_t h, Field f,
                          const std::vector<std::vector<int64_t>>& lists) {
    if (info(f).type != FieldType::IdLists) bad("not an id-lists field", f);
    PropertyRecord& row = checked(properties_, h, Kind::Property);
    if (f != Field::_firing_chains) bad("field not on this row", f);
    row._firing_chains = lists;
    ++epoch_;
}

std::vector<std::vector<int64_t>> Mirror::get_id_lists(int64_t h,
                                                       Field f) const {
    if (info(f).type != FieldType::IdLists) bad("not an id-lists field", f);
    const PropertyRecord* row = find(properties_, h, Kind::Property);
    if (!row)
        throw std::invalid_argument(
            "combat mirror: stale, freed or wrong-kind handle " +
            std::to_string(h));
    if (f != Field::_firing_chains) bad("field not on this row", f);
    return row->_firing_chains;
}

void Mirror::set_floats(int64_t h, Field f, const std::vector<double>& v) {
    if (info(f).type != FieldType::FloatList) bad("not a float-list field", f);
    visit(h, info(f).kind, [&](auto& row) {
        auto* p = flptr(row, f);
        if (!p) bad("field not on this row", f);
        *p = v;
        derive_after_floats(row, f);
    });
    ++epoch_;
}

void Mirror::set_float_at(int64_t h, Field f, size_t index, double v) {
    if (info(f).type != FieldType::FloatList) bad("not a float-list field", f);
    visit(h, info(f).kind, [&](auto& row) {
        // The range on the read first: the writer's pointer makes a kind
        // record, so a failed write would type a kind-less row.
        const auto* cp = flptr(rd(row), f);
        if (!cp) bad("field not on this row", f);
        if (index >= cp->size())
            throw std::out_of_range("combat mirror: float-list index " + std::to_string(index) +
                                    " past the list's " + std::to_string(cp->size()));
        auto* p = flptr(row, f);
        (*p)[index] = v;
        derive_after_floats(row, f);
    });
    ++epoch_;
}

std::vector<double> Mirror::get_floats(int64_t h, Field f) const {
    if (info(f).type != FieldType::FloatList) bad("not a float-list field", f);
    return visit(h, info(f).kind, [&](auto& row) {
        auto* p = flptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        return *p;
    });
}

void Mirror::set_spheres(int64_t h, std::vector<Sphere> spheres) {
    checked(objects_, h, Kind::Object).spheres = std::move(spheres);
    ++epoch_;
}

void Mirror::set_profile_rows(int64_t h, std::vector<ProfileRow> rows,
                              double full_concealment) {
    ProfileRowSet& p = checked(profiles_, h, Kind::Profile);
    p.rows = std::move(rows);
    p.full_concealment = full_concealment;
    ++epoch_;
}

void Mirror::set_frame(int64_t h, int64_t profile, const Vec3& anchor,
                       const Vec3& star) {
    SetRow& r = checked(sets_, h, Kind::Set);
    if (profile != -1 && profile != kRefUnrepresentable &&
        !ref_live(profile, Kind::Profile))
        bad("ref target stale or wrong kind", Field::profile);
    r.profile = profile;
    r.mapped = profile >= 0 ? 1 : 0;
    r.anchor = anchor;
    r.star = star;
    ++epoch_;
}

void Mirror::set_system_frame(int64_t h, int64_t sys, const Vec3& anchor) {
    SetRow& r = checked(sets_, h, Kind::Set);
    if (sys < kFrameUnresolved)
        bad("frame system id below -2", Field::set_frame_sys);
    r.set_frame_sys = sys;
    r.set_frame_anchor = anchor;
    ++epoch_;
}

std::vector<int64_t> Mirror::live_sets() const {
    std::vector<int64_t> out;
    for (size_t i = 0; i < sets_.rows.size(); ++i)
        if (sets_.live[i])
            out.push_back(make_handle(static_cast<uint32_t>(i), sets_.gen[i],
                                      Kind::Set));
    return out;
}

void Mirror::set_part_poses(int64_t h, std::vector<PartPose> poses) {
    checked(objects_, h, Kind::Object).part_poses = std::move(poses);
    ++epoch_;
}

void Mirror::set_part_slot(int64_t h, int32_t slot, uint64_t gen) {
    if (slot < -1)
        throw std::invalid_argument("combat mirror: part slot below -1");
    SubsystemRow& r = checked(subsystems_, h, Kind::Subsystem);
    r.part_slot = slot;
    r.part_gen = gen;
    ++epoch_;
}

void Mirror::set_mount_order(int64_t h, const std::vector<int64_t>& order) {
    for (int64_t x : order)
        if (x != kRefUnrepresentable &&
            !handle_is_kind(x, static_cast<int64_t>(Kind::Subsystem)))
            throw std::invalid_argument(
                "combat mirror: mount order entry is not a Subsystem handle");
    checked(objects_, h, Kind::Object).mount_order = order;
    ++epoch_;
}

void Mirror::set_part_gen(uint64_t gen) {
    part_gen_ = gen;
    ++epoch_;
}

// ── Articulation inputs (Stage 3c Task 11) ───────────────────────────────

namespace {
constexpr const char* kArtStateNames[kArtStates] = {"cruise", "yellow", "red",
                                                    "warp"};
}  // namespace

int32_t art_state_by_name(const std::string& name) {
    for (int32_t i = 0; i < kArtStates; ++i)
        if (name == kArtStateNames[i]) return i;
    return -1;
}

const char* art_state_name(int32_t state) {
    if (state < 0 || state >= kArtStates)
        throw std::invalid_argument("combat mirror: unknown articulation "
                                    "state " + std::to_string(state));
    return kArtStateNames[state];
}

int32_t Mirror::leaf_id(const std::string& leaf) {
    auto it = leaf_ids_.find(leaf);
    if (it != leaf_ids_.end()) return it->second;
    const auto id = static_cast<int32_t>(leaf_names_.size());
    leaf_names_.push_back(leaf);
    leaf_ids_.emplace(leaf, id);
    rigs_.emplace_back();
    return id;
}

const std::string* Mirror::leaf_name(int32_t id) const {
    if (id < 0 || static_cast<size_t>(id) >= leaf_names_.size())
        return nullptr;
    return &leaf_names_[static_cast<size_t>(id)];
}

void Mirror::set_rig(const std::string& leaf, Rig parts) {
    const auto id = static_cast<size_t>(leaf_id(leaf));
    rigs_[id] = std::move(parts);
    if (id < rig_bad_.size()) rig_bad_[id] = 0;
    ++epoch_;
}

void Mirror::set_rig_unrepresentable(const std::string& leaf) {
    const auto id = static_cast<size_t>(leaf_id(leaf));
    rigs_[id].clear();
    if (rig_bad_.size() <= id) rig_bad_.resize(id + 1, 0);
    rig_bad_[id] = 1;
    ++epoch_;
}

bool Mirror::rig_unrepresentable(int32_t id) const {
    return id >= 0 && static_cast<size_t>(id) < rig_bad_.size() &&
           rig_bad_[static_cast<size_t>(id)] != 0;
}

bool Mirror::rig_unrepresentable(const std::string& leaf) const {
    auto it = leaf_ids_.find(leaf);
    return it != leaf_ids_.end() && rig_unrepresentable(it->second);
}

std::vector<std::string> Mirror::rig_leaves() const {
    std::vector<std::string> out;
    for (size_t i = 0; i < leaf_names_.size(); ++i)
        if (!rigs_[i].empty() ||
            rig_unrepresentable(static_cast<int32_t>(i)))
            out.push_back(leaf_names_[i]);
    return out;
}

void Mirror::set_art_state(int64_t h, ArtShipState state) {
    checked(objects_, h, Kind::Object).art = std::move(state);
    ++epoch_;
}

void Mirror::set_art_poses(int64_t h, bool set,
                           std::vector<ArtPoseEntry> poses) {
    ArtShipState& st = checked(objects_, h, Kind::Object).art;
    st.poses_set = set;
    st.poses = std::move(poses);
    st.unrepresentable = false;
    ++epoch_;
}

void Mirror::set_art_transitions(int64_t h, bool set,
                                 std::vector<ArtTransition> transitions) {
    ArtShipState& st = checked(objects_, h, Kind::Object).art;
    st.transitions_set = set;
    st.transitions = std::move(transitions);
    st.unrepresentable = false;
    ++epoch_;
}

const ArtShipState& Mirror::art_state(int64_t h) const {
    const ObjectRow* r = find(objects_, h, Kind::Object);
    if (!r)
        throw std::invalid_argument(
            "combat mirror: articulation state of a stale or non-Object "
            "handle");
    return r->art;
}

ArtShipState& Mirror::art_state_mut(int64_t h) {
    return checked(objects_, h, Kind::Object).art;
}

const Rig* Mirror::rig(int32_t id) const {
    if (id < 0 || static_cast<size_t>(id) >= rigs_.size()) return nullptr;
    const Rig& r = rigs_[static_cast<size_t>(id)];
    return r.empty() ? nullptr : &r;
}

const Rig* Mirror::rig(const std::string& leaf) const {
    auto it = leaf_ids_.find(leaf);
    return it == leaf_ids_.end() ? nullptr : rig(it->second);
}

void Mirror::set_art_leaf(int64_t h, const std::string* leaf) {
    ObjectRow& r = checked(objects_, h, Kind::Object);
    r.art_leaf = leaf ? leaf_id(*leaf) : -1;
    ++epoch_;
}

void Mirror::set_art_detached(int64_t h, std::vector<std::string> names) {
    ObjectRow& r = checked(objects_, h, Kind::Object);
    std::sort(names.begin(), names.end());
    names.erase(std::unique(names.begin(), names.end()), names.end());
    r.art_detached = std::move(names);
    ++epoch_;
}

int64_t Mirror::player() const {
    const int64_t h = globals_.player_handle;
    return find(objects_, h, Kind::Object) ? h : -1;
}

void Mirror::set_global_f(Global g, double v) {
    const GlobalInfo& gi = ginfo(g);
    if (gi.is_int)
        throw std::invalid_argument(std::string("combat mirror: global ") +
                                    gi.name + " is an int");
    globals_.*(gi.f) = v;
    ++epoch_;
}

void Mirror::set_global_i(Global g, int64_t v) {
    const GlobalInfo& gi = ginfo(g);
    if (!gi.is_int)
        throw std::invalid_argument(std::string("combat mirror: global ") +
                                    gi.name + " is a double");
    globals_.*(gi.i) = v;
    ++epoch_;
}

double Mirror::get_global_f(Global g) const {
    const GlobalInfo& gi = ginfo(g);
    if (gi.is_int)
        throw std::invalid_argument(std::string("combat mirror: global ") +
                                    gi.name + " is an int");
    return globals_.*(gi.f);
}

int64_t Mirror::get_global_i(Global g) const {
    const GlobalInfo& gi = ginfo(g);
    if (!gi.is_int)
        throw std::invalid_argument(std::string("combat mirror: global ") +
                                    gi.name + " is a double");
    return globals_.*(gi.i);
}

double Mirror::get_f(int64_t h, Field f) const {
    if (info(f).type != FieldType::F) bad("not a double field", f);
    return visit(h, info(f).kind, [&](auto& row) {
        auto* p = fptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        return *p;
    });
}

int64_t Mirror::get_i(int64_t h, Field f) const {
    if (info(f).type != FieldType::I) bad("not an int field", f);
    return visit(h, info(f).kind, [&](auto& row) {
        auto* p = iptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        return *p;
    });
}

int64_t Mirror::get_ref(int64_t h, Field f) const {
    if (info(f).type != FieldType::Ref) bad("not a ref field", f);
    int64_t t = visit(h, info(f).kind, [&](auto& row) {
        auto* p = rptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        return *p;
    });
    if (t == kRefUnrepresentable) return t;
    return (t >= 0 && ref_live(t, ref_target_kind(f))) ? t : -1;
}

std::vector<int64_t> Mirror::get_ids(int64_t h, Field f) const {
    if (info(f).type != FieldType::Ids) bad("not an id-list field", f);
    std::vector<int64_t> v = visit(h, info(f).kind, [&](auto& row) {
        auto* p = idptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        return *p;
    });
    // A list entry whose row was since freed is dropped, as a stale ref reads
    // none; an unrepresentable (-2) entry keeps its place.
    Kind entry = Kind::kCount;
    if (f == Field::ships || f == Field::nebulae || f == Field::_target_list)
        entry = Kind::Object;
    else if (f == Field::_children)
        entry = Kind::Subsystem;
    if (entry != Kind::kCount)
        v.erase(std::remove_if(v.begin(), v.end(),
                               [&](int64_t x) {
                                   return x != kRefUnrepresentable &&
                                          !ref_live(x, entry);
                               }),
                v.end());
    return v;
}

std::vector<double> Mirror::get_fv(int64_t h, Field f) const {
    if (info(f).type == FieldType::Vec4) {
        return visit(h, info(f).kind, [&](auto& row) -> std::vector<double> {
            if constexpr (std::is_same_v<std::decay_t<decltype(row)>,
                                         SubsystemRow>) {
                bool* set = nullptr;
                Vec4* p = v4ptr(row, f, &set);
                if (p && *set) return {(*p)[0], (*p)[1], (*p)[2], (*p)[3]};
                if (p) return {};
            }
            bad("field not on this row", f);
            return {};
        });
    }
    if (info(f).type != FieldType::Vec3) bad("not a 3-vector field", f);
    return visit(h, info(f).kind, [&](auto& row) -> std::vector<double> {
        auto* p = vptr(rd(row), f);
        if (!p) bad("field not on this row", f);
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, ObjectRow>) {
            if ((f == Field::_fbm && !row.fbm_set) ||
                (f == Field::_seed && !row.seed_set) ||
                (f == Field::_manual_target_offset && !row.manual_offset_set))
                return {};
            if (point_or_none(f)) {
                int64_t state = *point_state(row, f);
                if (state == 0) return {};
                if (state == 2) return {0.0, 0.0, 0.0, 0.0};
            }
        }
        if constexpr (std::is_same_v<std::decay_t<decltype(row)>, SubsystemRow>) {
            if ((f == Field::_held_offset && !row.wsys().held_offset_set) ||
                (f == Field::_target_offset && !row.weapon().target_offset_set))
                return {};
        }
        return {(*p)[0], (*p)[1], (*p)[2]};
    });
}

const ObjectRow* Mirror::object(int64_t h) const { return find(objects_, h, Kind::Object); }
bool Mirror::row_table_stats(int64_t h, RowTableStats* out) const {
    const auto fill = [out](const auto& t) {
        *out = RowTableStats{t.rows.size(), t.rows.capacity(), t.free.size()};
        return true;
    };
    if (h < 0) return false;
    if (handle_is_kind(h, static_cast<int64_t>(Kind::Object))) return fill(objects_);
    if (handle_is_kind(h, static_cast<int64_t>(Kind::Subsystem))) return fill(subsystems_);
    if (handle_is_kind(h, static_cast<int64_t>(Kind::AiNode))) return fill(ai_nodes_);
    if (handle_is_kind(h, static_cast<int64_t>(Kind::Condition))) return fill(conditions_);
    return false;
}
bool Mirror::shrink_row_table(int64_t h) {
    refuse_during_compute("shrink_row_table");  // it moves every row
    if (h < 0) return false;
    if (handle_is_kind(h, static_cast<int64_t>(Kind::Object))) objects_.rows.shrink_to_fit();
    else if (handle_is_kind(h, static_cast<int64_t>(Kind::Subsystem))) subsystems_.rows.shrink_to_fit();
    else if (handle_is_kind(h, static_cast<int64_t>(Kind::AiNode))) ai_nodes_.rows.shrink_to_fit();
    else if (handle_is_kind(h, static_cast<int64_t>(Kind::Condition))) conditions_.rows.shrink_to_fit();
    else return false;
    return true;
}
const char* subsystem_kind_name(SubsystemKind k) {
    switch (k) {
        case SubsystemKind::None: return "no kind";
        case SubsystemKind::PowerPlant: return "power plant";
        case SubsystemKind::Shields: return "shields";
        case SubsystemKind::Sensors: return "sensors";
        case SubsystemKind::Impulse: return "impulse engine";
        case SubsystemKind::Warp: return "warp engine";
        case SubsystemKind::Repair: return "repair";
        case SubsystemKind::Cloak: return "cloak";
        case SubsystemKind::EnergyWeapon: return "energy weapon";
        case SubsystemKind::PulseWeapon: return "pulse weapon";
        case SubsystemKind::Tube: return "torpedo tube";
        case SubsystemKind::TorpedoSystem: return "torpedo system";
        case SubsystemKind::PhaserSystem: return "phaser system";
        case SubsystemKind::TractorSystem: return "tractor system";
    }
    return "?";
}

void SubsystemRow::kind_mismatch(SubsystemKind want) const {
    throw std::invalid_argument(std::string("combat mirror: a ") + subsystem_kind_name(want) +
                           " field written on a " + subsystem_kind_name(kind()) +
                           " subsystem (a row is one kind)");
}

const SubsystemRow* Mirror::subsystem(int64_t h) const { return find(subsystems_, h, Kind::Subsystem); }
const PropertyRecord* Mirror::property(int64_t h) const { return find(properties_, h, Kind::Property); }
PropertyRecord* Mirror::property_mut(int64_t h) {
    return const_cast<PropertyRecord*>(find(properties_, h, Kind::Property));
}
ObjectRow* Mirror::object_mut(int64_t h) {
    return const_cast<ObjectRow*>(find(objects_, h, Kind::Object));
}
SubsystemRow* Mirror::subsystem_mut(int64_t h) {
    return const_cast<SubsystemRow*>(find(subsystems_, h, Kind::Subsystem));
}
const SetRow* Mirror::set(int64_t h) const { return find(sets_, h, Kind::Set); }
const ProfileRowSet* Mirror::profile(int64_t h) const { return find(profiles_, h, Kind::Profile); }
const AmmoRow* Mirror::ammo(int64_t h) const { return find(ammo_, h, Kind::Ammo); }
const AiNodeRow* Mirror::ai_node(int64_t h) const { return find(ai_nodes_, h, Kind::AiNode); }
const ConditionRow* Mirror::condition(int64_t h) const { return find(conditions_, h, Kind::Condition); }
AiNodeRow* Mirror::ai_node_mut(int64_t h) {
    return const_cast<AiNodeRow*>(find(ai_nodes_, h, Kind::AiNode));
}
ConditionRow* Mirror::condition_mut(int64_t h) {
    return const_cast<ConditionRow*>(find(conditions_, h, Kind::Condition));
}

namespace {

Kind torpedo_ref_kind(TorpField f) {
    switch (f) {
        case TorpField::_target_ship:
        case TorpField::_source_ship: return Kind::Object;
        case TorpField::_containing_set: return Kind::Set;
        case TorpField::_mount_key: return Kind::Subsystem;
        default:
            throw std::invalid_argument(
                std::string("torpedo table: not a ref field (field ") +
                torp_field_name(f) + ")");
    }
}

}  // namespace

void Mirror::set_torpedo_ref(int64_t torp, TorpField f, int64_t ref) {
    Kind want = torpedo_ref_kind(f);
    if (f == TorpField::_mount_key)
        throw std::invalid_argument(
            "torpedo table: _mount_key is set by set_torpedo_mount");
    if (ref != -1 && ref != kRefUnrepresentable && !ref_live(ref, want))
        throw std::invalid_argument(
            std::string("torpedo table: ref target stale or wrong kind "
                        "(field ") + torp_field_name(f) + ")");
    torpedoes_.set_ref(torp, f, ref);
}

void Mirror::set_torpedo_mount(int64_t torp, bool set, int64_t target,
                               int64_t sub, const Vec3& offset) {
    if (set) {
        auto bad_ref = [this](int64_t ref, Kind want) {
            return ref != -1 && ref != kRefUnrepresentable &&
                   !ref_live(ref, want);
        };
        if (bad_ref(target, Kind::Object) || bad_ref(sub, Kind::Subsystem))
            throw std::invalid_argument(
                "torpedo table: ref target stale or wrong kind (field "
                "_mount_key)");
    }
    torpedoes_.set_mount(torp, set, target, sub, offset);
}

int64_t Mirror::torpedo_mount_target(const TorpedoRow& row) const {
    const int64_t t = row.mount_target;
    if (t >= 0 && !ref_live(t, Kind::Object)) return kRefUnrepresentable;
    return t;
}

int64_t Mirror::torpedo_ref(const TorpedoRow& row, TorpField f) const {
    Kind want = torpedo_ref_kind(f);
    int64_t t;
    switch (f) {
        case TorpField::_target_ship: t = row.target; break;
        case TorpField::_source_ship: t = row.source; break;
        case TorpField::_containing_set: t = row.cset; break;
        default: t = row.mount_sub; break;
    }
    // Unlike get_ref: the torpedo holds its referents strongly, so a stored
    // handle whose row is gone means the row was DROPPED (the object took the
    // Python path), never that the object is gone -- it must not read None.
    if (t >= 0 && !ref_live(t, want)) return kRefUnrepresentable;
    return t;
}

Mirror& mirror() {
    static Mirror m(transform_store());
    return m;
}

}  // namespace dauntless::combat
