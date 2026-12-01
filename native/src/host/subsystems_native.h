// native/src/host/subsystems_native.h
//
// SUBSYSTEMS ARE NATIVE (C runtime phase 2 Task 9, Track 2; spec
// docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.1, §5.2, §5.3, §10; recon r2-subsystems-weapons.md §1).
//
// engine/appc/subsystems.py's ShipSubsystem, PoweredSubsystem,
// HullSubsystem, SensorSubsystem, ImpulseEngineSubsystem, ShieldSubsystem,
// PowerSubsystem and CloakingSubsystem (and the warp engine's and repair
// bay's power state) are shadows over native state:
//
//   THE NATIVE SUBSYSTEM RECORD. A subsystem's state is its combat-mirror
//   Subsystem row (dauntless/combat/mirror.h SubsystemRow): the values a
//   kernel reads are the row's own fields (the condition family, the mount
//   and arcs, the beam visuals, the power consumer's demand and receipt,
//   the impulse limits, the shield faces, the plant's pools, the cloak's
//   clock, ...), the per-kind rest its `members` (dauntless/combat/
//   subsystem_members.h). The family's C methods (methods/subsystem.def)
//   read and write them; no Python descriptor or instance attribute holds
//   them, so a write is what the kernels see at once (no push), and a
//   native reader reads the record, never a patched or overridden Python
//   method (programme spec §3.2).
//
//   THE PARKED RECORD (Task 8's rule, our design). A subsystem has a row
//   only while the mirror is live: built before configure() it waits; a
//   test's forget_rows / a taken-back row leaves it row-less. Its record
//   then lives in the same struct parked on its native base
//   (native_base::Object::sub_parked): drop_handle moves it out of the row
//   (park), bind moves it into the new row (unpark). A reference's handle
//   cannot outlive the rows (a reset frees them), so a parked reference is
//   -1 (None) or -2 (its kept referent answers), and unpark re-derives the
//   handle from the kept referent.
//
//   PYTHON-OBJECT SLOTS (spec §10 "Native base type"): what is held as a
//   Python object stays in the instance dict, read and written there by
//   the C methods: `_name`, `_inner_shell_color`, `_outer_core_color`,
//   `_texture_name`, `_power_source`, and each reference's referent
//   (`_parent_subsystem_keep`, `_parent_ship_keep`, `_property_keep`,
//   `_children_keep`: the row holds the handles, -2 for a referent with no
//   row of the field's kind, which the keep then answers). The watchers
//   (`_condition_watcher`, ..., FloatRangeWatcher objects handed to SDK
//   handlers) are slots; each watcher's adoption is its own native struct's
//   (watcher_native.h; THE WATCHERS in subsystems_native.cc).
//
// SDK-forced and engine Python called out, each by name at call time as the
// deleted body made it: the event posts (`self._fire(...)`, the cloak's
// begin effects: Task 10's deliveries), the condition chain's driver
// (native_combat.set_condition / set_max_condition: the damage queue's
// off-main deferral and the applier context), FloatRangeWatcher, the mount
// helper (subsystems.subsystem_world_position),
// subsystem_types.ct_for_subsystem (the mount order's push is C: part_slots.h
// push_mount_order_c). The live
// impulse limits read impulse.cc's walk (cb::impulse_fractions) directly.
//
// THREADS. Every record write is refused off the main thread, FIRST, before
// anything is converted or written (RuntimeError naming the method; the
// Stage 11+12 A2-1 / AB-2 pattern, as the property templates' since Task 7's
// fix): nothing is written. A row write also refuses while a released
// compute runs (THE COMPUTE TRIPWIRE, mirror.h). The condition chain's
// SetCondition / SetConditionPercentage / Repair / SetMaxCondition keep the
// damage queue's contract instead: deferred to the main thread's drain
// (native_combat._dmg_defer; Stage 3d). Reads are any thread's (the GIL).
#pragma once

#include <Python.h>

#include <cstdint>
#include <initializer_list>

#include "dauntless/combat/mirror.h"

namespace dauntless::host::subsystems {

// Interns names and adds the module surface (subsystem_install,
// subsystem_init, subsystem_set_condition, subsystem_children, the test-only
// subsystem_members / subsystem_set_members). 0, or -1 with a Python error.
int install(PyObject* module);

// THE PARKED RECORD's moves (native_base.cc, combat_write_apply.cc rowobj),
// as objects::park / unpark. No-ops for a handle of another kind or an
// object that is no ShipSubsystem. Neither runs Python code.
void park(PyObject* o, std::int64_t h) noexcept;
void unpark(PyObject* o, std::int64_t h) noexcept;

// `o`'s record for a native reader (its row, else its parked record), or
// nullptr: `o` is no ShipSubsystem, or has neither. No error set.
const dauntless::combat::SubsystemRow* record_of(PyObject* o);

// A warp engine's placement (T20 slice 20-WE; the kind record's
// `_placement`, an Object reference kept in `_placement_keep`): the read
// (a row handle's live shadow, None for -1 or a collected referent, the
// keep for -2), NEW or nullptr; the write `sub._placement = value` (THE
// MAIN-THREAD RULE first naming `method`; a stale referent ValueError,
// nothing written; the handle, then the keep), 0 or -1. No side effect.
PyObject* we_placement(PyObject* sub);
int we_write_placement(PyObject* sub, const char* method, PyObject* value);
// The placement's keep dropped (`_placement_keep` out of the instance), for
// a writer that has already written the handle -1 into the record (T20
// slice 20-Xa: _end_dewarp_drive). 0, or -1.
int we_drop_placement_keep(PyObject* sub);

// `o` is a ShipSubsystem / a CloakingSubsystem (a type check against the
// installed class): 1, 0.
int is_subsystem(PyObject* o);
int is_cloaking_subsystem(PyObject* o);

// The reference fields as their C methods answer them, NEW references (None
// for none), or nullptr with an error: `sub._parent_ship`,
// `sub._parent_subsystem` (the raw fields, no climb). For an object that is
// no ShipSubsystem (a test double), its attribute (None when it has none).
PyObject* parent_ship_of(PyObject* sub);
PyObject* parent_subsystem_of(PyObject* sub);

// subsystems._get_xyz(o) for an ObjectClass (the caller has checked the
// type): its GetTranslate, then its GetWorldLocation (the C getters), an
// Exception from either swallowed and logged under the Python's context
// ("ship position via GetTranslate" / "... via GetWorldLocation"); the
// origin when both raised. 0, or -1 (a BaseException, or the log's own
// error). What the band methods measure from, and perception's verdicts
// (perception_native.cc).
int object_xyz(PyObject* o, double out[3]);

// ── The method table's C functions (methods/subsystem.def) ─────────────────
// Calling conventions: METH_NOARGS (self, nullptr), METH_O (self, value),
// METH_FASTCALL | METH_KEYWORDS (self, args, nargs, kwnames). The member
// accessors are templates (subsystems_native_fns.h).

// ShipSubsystem
PyObject* get_name(PyObject* self, PyObject*);
PyObject* set_name(PyObject* self, PyObject* name);
PyObject* get_property(PyObject* self, PyObject*);
PyObject* set_property(PyObject* self, PyObject* prop);
PyObject* is_type_of(PyObject* self, PyObject* cls);
PyObject* get_obj_type(PyObject* self, PyObject*);
PyObject* get_parent_ship(PyObject* self, PyObject*);
PyObject* set_parent_ship(PyObject* self, PyObject* ship);
PyObject* get_parent_subsystem(PyObject* self, PyObject*);
PyObject* climb_to_ship(PyObject* self, PyObject*);
PyObject* owning_ship(PyObject* self, PyObject*);
PyObject* get_condition(PyObject* self, PyObject*);
PyObject* set_condition(PyObject* self, PyObject* value);
PyObject* set_condition_percentage(PyObject* self, PyObject* fraction);
PyObject* set_max_condition(PyObject* self, PyObject* value);
PyObject* get_max_condition(PyObject* self, PyObject*);
PyObject* get_condition_percentage(PyObject* self, PyObject*);
PyObject* is_disabled(PyObject* self, PyObject*);
PyObject* get_damage(PyObject* self, PyObject*);
PyObject* get_repair_points_needed(PyObject* self, PyObject*);
PyObject* repair(PyObject* self, PyObject* points);
PyObject* get_position(PyObject* self, PyObject*);
PyObject* get_direction(PyObject* self, PyObject*);
PyObject* set_direction(PyObject* self, PyObject* v);
PyObject* get_right(PyObject* self, PyObject*);
PyObject* set_right(PyObject* self, PyObject* v);
PyObject* get_up(PyObject* self, PyObject*);
PyObject* set_up(PyObject* self, PyObject* v);
PyObject* get_arc_width_angles(PyObject* self, PyObject*);
PyObject* get_arc_height_angles(PyObject* self, PyObject*);
PyObject* get_position_2d(PyObject* self, PyObject*);
PyObject* get_outer_shell_color(PyObject* self, PyObject*);
PyObject* get_inner_shell_color(PyObject* self, PyObject*);
PyObject* get_outer_core_color(PyObject* self, PyObject*);
PyObject* get_inner_core_color(PyObject* self, PyObject*);
PyObject* get_texture_name(PyObject* self, PyObject*);
PyObject* get_world_location(PyObject* self, PyObject*);
PyObject* none_(PyObject* self, PyObject*);
PyObject* get_condition_watcher(PyObject* self, PyObject*);
PyObject* get_combined_percentage_watcher(PyObject* self, PyObject*);
PyObject* add_child_subsystem(PyObject* self, PyObject* sub);
PyObject* get_num_child_subsystems(PyObject* self, PyObject*);
PyObject* get_child_subsystem(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                              PyObject* kwnames);
PyObject* get_critical(PyObject* self, PyObject*);
PyObject* set_critical(PyObject* self, PyObject* v);
PyObject* is_targetable(PyObject* self, PyObject*);
PyObject* set_repair_complexity(PyObject* self, PyObject* v);
PyObject* is_damaged(PyObject* self, PyObject*);
PyObject* is_destroyed(PyObject* self, PyObject*);
PyObject* is_hittable_from_location(PyObject* self, PyObject* loc);
PyObject* has_arc(PyObject* self, PyObject*);

// WeaponSystem (its aggregate predicates over the children)
PyObject* ws_is_damaged(PyObject* self, PyObject*);
PyObject* ws_is_disabled(PyObject* self, PyObject*);
PyObject* ws_is_destroyed(PyObject* self, PyObject*);

// PoweredSubsystem
PyObject* turn_on(PyObject* self, PyObject*);
PyObject* turn_off(PyObject* self, PyObject*);
PyObject* turn(PyObject* self, PyObject* on);
PyObject* set_power_percentage_wanted(PyObject* self, PyObject* pct);
PyObject* set_power_source(PyObject* self, PyObject* src);

// ImpulseEngineSubsystem
PyObject* ie_get_max_speed(PyObject* self, PyObject*);
PyObject* ie_get_max_accel(PyObject* self, PyObject*);
PyObject* ie_get_max_angular_velocity(PyObject* self, PyObject*);
PyObject* ie_get_max_angular_accel(PyObject* self, PyObject*);

// ShieldSubsystem
PyObject* sh_get_shield_watcher(PyObject* self, PyObject* face);
PyObject* sh_get_combined_percentage_watcher(PyObject* self, PyObject*);
PyObject* sh_has_shields(PyObject* self, PyObject*);
PyObject* sh_get_max_shields(PyObject* self, PyObject* face);
PyObject* sh_set_max_shields(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                             PyObject* kwnames);
PyObject* sh_get_current_shields(PyObject* self, PyObject* face);
PyObject* sh_set_current_shields(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                 PyObject* kwnames);
PyObject* sh_get_num_shields(PyObject* self, PyObject*);
PyObject* sh_get_single_shield_percentage(PyObject* self, PyObject* face);
PyObject* sh_get_shield_percentage(PyObject* self, PyObject*);
PyObject* sh_get_charge_per_second(PyObject* self, PyObject* face);
PyObject* sh_set_charge_per_second(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kwnames);
// PowerSubsystem
PyObject* pw_set_property(PyObject* self, PyObject* prop);
PyObject* pw_get_main_battery_limit(PyObject* self, PyObject*);
PyObject* pw_get_backup_battery_limit(PyObject* self, PyObject*);
PyObject* pw_get_power_output(PyObject* self, PyObject*);
PyObject* pw_get_max_main_conduit_capacity(PyObject* self, PyObject*);
PyObject* pw_get_main_conduit_capacity(PyObject* self, PyObject*);
PyObject* pw_get_backup_conduit_capacity(PyObject* self, PyObject*);
PyObject* pw_get_main_battery_watcher(PyObject* self, PyObject*);
PyObject* pw_get_backup_battery_watcher(PyObject* self, PyObject*);
PyObject* pw_add_power(PyObject* self, PyObject* amount);
PyObject* pw_deduct_power(PyObject* self, PyObject* amount);
PyObject* pw_steal_power(PyObject* self, PyObject* amount);
PyObject* pw_steal_power_from_reserve(PyObject* self, PyObject* amount);

// RepairSubsystem (the property readers; the queue is Task 10's)
PyObject* rp_get_max_repair_points(PyObject* self, PyObject*);
PyObject* rp_get_num_repair_teams(PyObject* self, PyObject*);
// The repair queue (Task 10): AddToRepairList / AddSubsystem, IsBeingRepaired,
// HandleIncreasePriority, the queue read and clear (EXTENSIONs), the
// REPAIR_DONE delivery's discard (rp_discard: 0, or -1), and the bay's
// ET_REPAIR_INCREASE_PRIORITY instance handler (HandleRepairPriorityEvent).
PyObject* rp_add_to_repair_list(PyObject* self, PyObject* sub);
PyObject* rp_is_being_repaired(PyObject* self, PyObject* sub);
PyObject* rp_handle_increase_priority(PyObject* self, PyObject* sub);
PyObject* rp_repair_queue(PyObject* self, PyObject*);
PyObject* rp_clear_repair_queue(PyObject* self, PyObject*);
int rp_discard(PyObject* bay, PyObject* sub);
PyObject* rp_priority_event(PyObject*, PyObject* const* args, Py_ssize_t nargs);
// `obj.<name>()` as native code calls it: the C function the method table
// installed on the first App class of obj's MRO declaring `name`, else the
// attribute (a test double, a not-yet-native method). 1 with *out (NEW), 0
// no such attribute, -1 an error.
int native_call0(PyObject* obj, const char* name, PyObject** out);

// THE SUBSYSTEM WALK (the deleted combat._iter_subsystems; C runtime phase 2
// Task 12): `ship`'s leaf subsystems, the hull excluded, a NEW list (or
// nullptr). Python: combat._iter_subsystems is this function.
PyObject* iter_subsystems(PyObject* ship);

// THE CONDITION WRITE of a ShipSubsystem (subsystem_set_condition's body:
// the native chain, `killer` the firing ship, `ship` who it is charged to):
// None, or nullptr. The death check's write_condition (death_native.h).
PyObject* set_condition_chain(PyObject* sub, PyObject* value, PyObject* killer, PyObject* ship);

// SensorSubsystem: the known set and the probe list (Task 19)
PyObject* sn_add_probe(PyObject* self, PyObject* obj_id);
PyObject* sn_probes(PyObject* self, PyObject*);
PyObject* sn_is_object_known(PyObject* self, PyObject* obj);
PyObject* sn_add_known_object(PyObject* self, PyObject* obj);
PyObject* sn_remove_known_object(PyObject* self, PyObject* obj);
PyObject* sn_forget_known_objects(PyObject* self, PyObject*);
// SensorSubsystem: the range bands and IsObjectVisible (T19b part B S1)
PyObject* sn_get_identification_time(PyObject* self, PyObject*);
PyObject* sn_get_sensor_range(PyObject* self, PyObject*);
PyObject* sn_is_object_near(PyObject* self, PyObject* obj);
PyObject* sn_is_object_far(PyObject* self, PyObject* obj);
PyObject* sn_is_object_visible(PyObject* self, PyObject* obj);
// SensorSubsystem: the SDK's scan entries (T19b part B S2)
PyObject* sn_scan_all_objects(PyObject* self, PyObject*);
PyObject* sn_identify_object(PyObject* self, PyObject* target);
PyObject* sn_force_object_identified(PyObject* self, PyObject* target);

// ShipSubsystem: the radiation outage flag (Task 19)
PyObject* radiation_outage(PyObject* self, PyObject*);

// CloakingSubsystem
PyObject* cl_start_cloaking(PyObject* self, PyObject*);
PyObject* cl_stop_cloaking(PyObject* self, PyObject*);
PyObject* cl_instant_cloak(PyObject* self, PyObject*);
PyObject* cl_instant_decloak(PyObject* self, PyObject*);
PyObject* cl_is_cloaked(PyObject* self, PyObject*);
PyObject* cl_is_cloaking(PyObject* self, PyObject*);
PyObject* cl_is_decloaking(PyObject* self, PyObject*);
PyObject* cl_is_trying_to_cloak(PyObject* self, PyObject*);
PyObject* cl_get_transition_fraction(PyObject* self, PyObject*);
PyObject* cl_force_decloak(PyObject* self, PyObject*);
PyObject* cl_set_transition_duration(PyObject* self, PyObject* v);

// ── An adopted FloatRangeWatcher's record (THE WATCHERS; T20 slice 20-W:
// watcher_native.cc's calls) ─────────────────────────────────────────────
// The record's value of an adopted watcher: 1 with *out, 0 none to read
// (no subsystem adopted it), -1.
int watcher_record_value(PyObject* w, double* out);
// `w._value = v` for an adopted watcher: 1 the record took it (the
// watcher's own copy dropped; THE MAIN-THREAD RULE first), 0 no subsystem
// record takes it (its own struct keeps it), -1.
int watcher_record_write(PyObject* w, double v);
// A check added or removed: an adopted watcher's owner state re-encoded
// (nothing for any other). 0, or -1.
int watcher_changed(PyObject* w);

// ── Shared with the weapon family (weapons_native.cc; C runtime phase 2
// Task 11): the rules above, exported. ─────────────────────────────────────
namespace shared {
int main_only(PyObject* self, const char* method);
// The instance dict's `name`, BORROWED, or nullptr (absent, no error).
PyObject* slot_get(PyObject* self, PyObject* name);
// `self.<name> = v` into the instance dict; nullptr deletes. 0, or -1.
int slot_set(PyObject* self, PyObject* name, PyObject* v);
// A ref field's referent (NEW): a live handle's shadow, None, or the keep.
PyObject* ref_read(PyObject* self, std::int64_t h, PyObject* keep);
// The handle a ref field holds for `value` of `kind` (-1 None, -2 unnamed).
std::int64_t ref_handle(PyObject* value, int kind);
bool ref_live(std::int64_t h, int kind);
// `obj.<name>()` as native code calls it (NEW; AttributeError when none).
PyObject* c_call0(PyObject* obj, PyObject* name);
// The property call rule: 1 with *out NEW, 0 no such attribute, -1.
int prop_call(PyObject* prop, PyObject* name, PyObject** out);
// GetConditionPercentage's value (its C body): 0, or -1.
int condition_percentage(PyObject* self, double* out);
// `module.attr` / `module.fn(*args)`, NEW.
PyObject* mod_attr(const char* module, const char* attr);
PyObject* call_mod(const char* module, const char* fn, std::initializer_list<PyObject*> args);
// The children as a tuple (NEW).
PyObject* children_tuple(PyObject* self);
// A ShipSubsystem by its real type (PyObject_TypeCheck): 1 / 0.
int is_subsystem(PyObject* o);
}  // namespace shared

// The object_refresh_containing_set / ship_refresh_refs /
// subsystem_refresh_refs binding's body: 0, or -1 with the error.
int refresh_refs_c(PyObject* o);

}  // namespace dauntless::host::subsystems
