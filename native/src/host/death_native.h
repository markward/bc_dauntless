// native/src/host/death_native.h
//
// THE DEATH AND DAMAGE BODIES ARE C (C runtime phase 2 Task 12 slice 3;
// spec docs/superpowers/specs/2026-11-21-c-runtime-phase2-native-objects-
// design.md §5.3 track 4, §10). The deleted Python is the specification,
// statement for statement, in its order:
//
//   THE CONDITION WRITE (the deleted objects.write_condition): a
//     ShipSubsystem through its native chain (subsystems_native.h
//     set_condition_chain), which reports its own crossing; anything else
//     (a test double) `before = sub.GetCondition()`, `sub.SetCondition(v)`,
//     then NOTE_WRITE.
//   NOTE_WRITE (the deleted death_check.note_write): nothing for a None ship
//     or subsystem or a condition still > 0 after the write; else ZERO_CROSS
//     (ship, sub, crossed, killer) appended to the effect queue when the
//     write crossed > 0 -> 0 or left a critical subsystem at 0.
//   NOTE_BREACH (the deleted death_check.note_breach): the destroyed-plant
//     trigger (the BREACH delivery) appends a crossing ZERO_CROSS for the
//     plant, so there is ONE death path (ruling R9).
//   THE CHECK (the deleted death_check._check; ZERO_CROSS's delivery, at
//     the tick boundary, rulings M3, M5, R4, R5, I1): an invincible ship
//     NOW (`implements(ship, "IsInvincible") and ship.IsInvincible()`)
//     does nothing; a subsystem no longer at 0 does nothing; else the
//     crossing is routed -- a crossing of a TARGETABLE power plant arms the
//     warp-core breach (damage_queues.h breach_arm), of the hull schedules
//     the subsystem cascade (countdown_walks.h cascade_schedule) -- and,
//     unless the ship is dying or dead, a critical subsystem, or the ship's
//     targetable power plant destroyed, begins the death through the one
//     death entry: THE ROCK DEATH (rocks_native.h rocks::begin, called
//     directly since T20 slice 20-R2) for a rock (rocks_native.h's flag),
//     else `ship_death.begin(ship, killer=)`.
//   DamageableObject.DamageSystem(subsystem, amount, source=None) and
//     DestroySystem(subsystem): the methods (methods/object.def).
//     DamageSystem: None and `float(amount) <= 0` return; the native entry
//     (native_combat.damage_system, by name: the bridge's glue until Task
//     20) takes a ShipSubsystem; a refusal writes `max(0.0, cur - amt)`
//     through THE CONDITION WRITE with `source` the killer. DestroySystem:
//     None returns; THE CONDITION WRITE of 0.0, then `sub.SetDestroyed(
//     True)` when it has one.
//
//   THE BLAST QUEUE (the deleted internal_blast.queue): a subsystem's
//     transition to DESTROYED (the SUBSYS_EVENT body) queues its internal
//     blast: nothing without a ship (`sub._climb_to_ship()` when it has
//     one), for the ship's hull, or a ship that is dying; the radius
//     `float(sub.GetRadius()) * RADIUS_SCALE` (an Exception there: nothing),
//     nothing at <= 0; else damage_queues.h ib_push.
//   THE DETACHED PARTS (part_severance.detached_parts / is_detached; carry
//     T16): the ship's `_parts_detached` set (a Python-object slot), made on
//     first use with the bridge's two pushes (native_combat.push_posed_parts
//     / push_art_detached); a ship refusing the write answers a fresh set.
//     articulation_native.cc asks is_detached directly (no lookup by name).
//
//   THE THROES (the deleted ship_death.begin / deliver_splash / _remove /
//     retire / _out_of_action / _broadcast_exploding / _broadcast_destroyed,
//     death_cascade.roll_duration / roll_blast_scale / plan / begin /
//     _fire_blast, splash_damage.apply / _impact_point, the splash falloff
//     (death_splash_weight: dauntless/combat/damage.h splash_falloff, no
//     engine Python name), visible_damage.queue_* and
//     its hole scale, DamageableObject.AddDamage and AddObjectDamageVolume).
//     begin: nothing for None or a ship out of action; SetDying(True); the
//     window (roll_duration on BC's stream: a set lifetime <= 1e6 honoured,
//     else rand(100) / 10 + 5) and the plan against it (rand(4) x 0.15
//     spacing, <= 200 blasts) into the death walk's entry (death_walk.h
//     begin_entry); the death script (RunDeathScript) in the presentation
//     scope, swallowed; ET_OBJECT_EXPLODING with the killer's id; SPLASH
//     queued. A blast (the walk's _fire_blast, raise-safe): the damage roll
//     rand(10) < 3 FIRST; the point on the model (in the presentation scope
//     when it only shows); the size multiplier from the dial's tiers
//     (death_cascade.BLAST_SIZE_TIERS, read at use) on the blast's stream if
//     it damages, else P; a damaging blast's AddDamage(point, radius / 4,
//     600) under that hole scale; then the presentation callouts
//     death_cascade._debris_explosion / _light / _death_sound (SDK Effects
//     and sounds in the presentation scope: Python, by name at each call).
//     The splash: every other non-rock ship (ship_iter.iter_ships) in the
//     source's frame (frames.containing_set / offset_between) within the
//     authored radius takes `amount x splash_falloff(world_radius, radius,
//     d)` at its traced hull point (combat._resolve_hit_point), shields
//     bypassed, through combat.apply_hit (the bridge's glue, by name); each
//     hit's Exception swallowed. The frame profiler's casc.* sub-scopes are
//     gone (a C body opens no Python scope); their time is the walk's.
//
// THE RULE (method_table.h): an App method these bodies ask is the C
// function the method table installed (a patch or an instance attribute is
// never called: programme spec §3.2); a test double is asked by attribute.
// `implements(obj, name)` is the C type-MRO lookup standing for
// engine.core.ids.implements (no Python call; it does not test for an
// app_surface stub). The bodies call each other directly (ship_begin,
// deliver_splash, check, ...: no lookup by name). Python called out, by name
// at each call (the bridge's glue and the SDK-facing callouts):
//   native_combat.damage_system / push_posed_parts / push_art_detached,
//   rocks.death.begin, combat.apply_hit / _resolve_hit_point,
//   collisions.world_radius, frames.containing_set / offset_between,
//   ship_iter.iter_ships,
//   death_cascade._debris_explosion / _tune / _light / _death_sound (in
//   the presentation scope);
// (objects.broadcast_object_deleted is its C body, called directly:
// objects_native.h broadcast_deleted; checkpoint A sweep A8a);
// and module attributes read at use: death_cascade.BLAST_SIZE_TIERS,
// ships.ShipClass, math.TGPoint3. A swallow logs through the C
// log_swallowed (dev_log.h; Ruling OVR-1 slice 4c: no lookup).
//
// THE RECORDER'S SEAM (TEST ONLY): `_test_death_spy(fn)` (None clears):
// while set, the hull cascade's fire calls `fn("DestroySystem", ship, sub)`
// in place of the ship's DestroySystem, a damaging blast `fn("AddDamage",
// ship, point, radius, strength)` in place of AddDamage, the SPLASH body
// `fn("splash", ship)` in place of the splash, and begin `fn("duration",
// ship)` / `fn("plan", duration)` (the answer is the window / the plan);
// an answer of NotImplemented runs the real call (the lifetime EXPIRY's
// splash asks the same "splash" kind) -- the death-schedule recorder
// (tests/helpers/death_schedule_diff.py) records the cascade's walk there,
// as its per-ship wrap of the deleted Python method did.
// `_test_death_stream(fn)`: while set, BC's stream in these bodies (the
// window, the plan, a blast with no stream of its own) is `fn(n)`: the
// deleted `death_cascade._rand` a test patched. One global null check each
// on the production path.
//
// Main thread, the GIL held. THREADS (AB-2; checkpoint A sweep A10):
// off the main thread (native_combat._MAIN_IDENT) every module binding
// here that writes refuses FIRST, before its arguments are bound or a draw
// is made (death_queue_*, the throes' begin / blast / final barrage and its
// observer body fire_final_body / splash / broadcasts / remove, and the
// rolls: a draw is a write of its stream), RuntimeError naming the entry;
// AddObjectDamageVolume refuses as an object method (objects::main_only).
// death_hole_scale is checked too (it writes the hole scale). The reads
// and the TEST-ONLY seams are not checked; death_detached_parts' lazy
// `ship._parts_detached` write is a Python attribute, not C state: left.
// Two methods QUEUE instead (the F-5 paths, Ruling T20-3; Ruling CPA-17
// OD-T1): off the main thread DestroySystem (past its None return) and
// AddDamage (past its argument binding; its point copied as it is then)
// raise before configure() as DamageSystem does, else hand the WHOLE call
// to native_combat._dmg_defer (_replay_destroy_system keyed on the subsystem,
// _replay_add_damage on the object), so the condition write and the
// destroyed flag, or the hole and the hit, land together at the drain, in
// order. DamageSystem queues as before (native_combat.damage_system).
#pragma once

#include <Python.h>

namespace dauntless::host::death {

// Adds the module functions (death_is_targetable, _test_death_spy). 0, or
// -1 with a Python error.
int install(PyObject* module);

// ZERO_CROSS's delivery (THE CHECK). 0, or -1 with a Python error.
int check(PyObject* ship, PyObject* sub, bool crossed, PyObject* killer);
// THE BREACH trigger (NOTE_BREACH). 0, or -1.
int note_breach(PyObject* ship, PyObject* plant);
// The hull cascade's destroy of one subsystem: the seam when set, else the
// ship's DestroySystem as native code calls it. 0, or -1.
int cascade_destroy(PyObject* ship, PyObject* sub);

// THE BLAST QUEUE. 0, or -1 (a BaseException, a non-Exception error).
int queue_blast(PyObject* sub);
// THE DETACHED PARTS: the set (NEW), or nullptr; is_detached 1 / 0 / -1.
PyObject* detached_parts(PyObject* ship);
int is_detached(PyObject* ship, PyObject* part_name);

// ship_death._out_of_action(ship): `ship` is dying or dead (IsDying /
// IsDead asked only when its class implements them; None: 0). 1 / 0 / -1.
// The shuttle service's _step calls it directly (T19b S7d).
int out_of_action(PyObject* ship);

// objects._is_targetable: `sub is None or not hasattr(sub, "IsTargetable")`
// -> 1, else bool(sub.IsTargetable()). 1 / 0 / -1.
int is_targetable(PyObject* sub);

// THE THROES. ship_death.begin(ship, killer): 0, or -1. SPLASH's body
// (ship_death.deliver_splash, raise-safe): 0, or -1 (a BaseException).
int ship_begin(PyObject* ship, PyObject* killer);
// _broadcast_exploding(ship, killer) for the C rock death (rocks_native.h
// THE ROCK DEATH; T20 slice 20-R2): the binding death_broadcast_exploding's
// body, raise-safe as it is. 0, or -1 with a BaseException.
int broadcast_exploding_entry(PyObject* ship, PyObject* killer);
// death_cascade.LIFETIME_UNSET (DEATH_LIFETIME_UNSET): BC's 1e6 "lifetime
// has not been set" sentinel.
double lifetime_unset();
int deliver_splash(PyObject* ship);
// The death walk's three C calls (death_walk.cc; Task 12 slice 3d: no
// lookup by name): death_cascade._fire_blast (raise-safe: an Exception is
// swallowed as "death cascade blast"; `rand` None is BC's stream),
// ship_death._broadcast_destroyed and ship_death._remove. 0, or -1.
int fire_blast(PyObject* ship, bool sound_ok, PyObject* rand);
// THE FINAL BARRAGE (the deleted death_cascade._fire_final; Ruling OVR-1
// slice 4d), the death walk's direct call (no lookup by name) and the
// `death_cascade._fire_final` binding's, raise-safe: float(GetRadius()),
// `import App`, `import Effects` (sys.modules at each call), the set's
// GetEffectRoot (None set-less), 4 explosions at
// App.EffectController_GetEffectLevel() >= App.EffectController.MEDIUM else
// 2; in the presentation scope the point, Effects.CreateDebrisSparks(1.0,
// point, 0, root), then per explosion a fresh point and
// Effects.CreateDebrisExplosion(radius, 1.5, point, 1, root); outside it
// death_cascade._tune(action, PUFFS_MAX) per explosion, every action's Play()
// in list order, death_cascade._light(ship, radius) and _death_sound(ship)
// (by name, as the blast's). An Exception anywhere: ONE
// `log_swallowed("death cascade final barrage", _e)`, the frame's locals
// alive through the log and released after it in the deleted frame's slot
// order. 0, or -1 (a BaseException, or the log's error).
// THE FINAL OBSERVER (TEST ONLY): `death_set_final_observer(fn)` (None or
// no argument clears): every call is `fn(ship, body)` in place of the
// barrage; `body(ship)` runs the real one.
int fire_final(PyObject* ship);
int broadcast_destroyed_ship(PyObject* ship);
int remove_ship(PyObject* ship);

// ship_death.retire(ship): nothing for None; the death walk's _mark_dead
// (death_walk.h mark_dead_ship), then _remove. 0, or -1. The rock walk calls
// it directly (countdown_walks.h; Ruling OVR-1 slice 4b: no callout).
int retire(PyObject* ship);
// THE EXPIRY (the deleted object_lifetime._expire; Ruling OVR-1 slice 4b),
// the lifetime walk's call for an object whose life ran out, raise-safe:
// `hasattr(obj, "IsDead") and obj.IsDead()` (the C IsDead: THE RULE) ->
// nothing; else the splash -- the seam's `fn("splash", obj)`, else
// splash_damage.apply(obj) (splash_apply(obj, None): never deliver_splash,
// whose swallow is SPLASH's) -- then retire(obj); an Exception anywhere in
// it ONE `log_swallowed("expire lifetime object", _e)`. 0, or -1 (a
// BaseException, or the log's error).
int expire(PyObject* obj);

// The methods (methods/object.def).
PyObject* add_damage_method(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                            PyObject* kwnames);
PyObject* add_object_damage_volume(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                                   PyObject* kwnames);
PyObject* damage_system(PyObject* self, PyObject* const* args, Py_ssize_t nargs,
                        PyObject* kwnames);
PyObject* destroy_system(PyObject* self, PyObject* sub);

}  // namespace dauntless::host::death
