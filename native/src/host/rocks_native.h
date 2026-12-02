// native/src/host/rocks_native.h
//
// A ROCK IS A FLAG (C runtime phase 2 Task 12 slice 4; spec docs/superpowers/
// specs/2026-11-21-c-runtime-phase2-native-objects-design.md §5.1 "Engine-
// defined subclasses become native kinds"). The deleted RockClass shadow and
// its `__class__` swap (engine/rocks/rock.py) are the specification,
// statement for statement, in its order:
//
//   THE FLAG: the Object record's `is_rock` (its row, else its parked record:
//     copy_family carries it), the one copy the kernels, the set index and
//     every engine reader read. A rock stays a ShipClass (the SDK's
//     ShipClass_Cast passes; the SDK never names RockClass). is_rock(o) is 0
//     for an object with no record (no ObjectClass: a debris chunk, a test
//     double). set_rock(o, flag) writes it as the deleted `__class__` swap
//     and its class re-push did for a flag change: the record (THE
//     MAIN-THREAD RULE; a row's write bumps the mirror's epoch), the set
//     index's flag (index_set_rock, a C call), proximity_cache.bump().
//   BECOME (the deleted RockClass._become_rock, run on every rock-making):
//     `_model_override` None (an instance-dict setdefault: a re-run keeps
//     it), the spin's frame (object_init "rock": DIRECTION_WORLD_SPACE
//     unless one was set), the AI root detached (ships_native.h detach_ai:
//     no retirement, no ET_AI_DONE), every shield face's max and current
//     zeroed (GetShields() None: no faces). The deleted `_rock_family`
//     "silicate" / `_rock_generation` 0 setdefaults are THE ROCK MEMBERS'
//     defaults: nothing is written, so a re-run keeps them.
//   THE ROCK MEMBERS (T20 slice 20-R3b; the deleted `_rock_family` /
//     `_rock_generation` instance-dict state): the Object record's
//     members.rock_family (a str's UTF-8, "silicate" until written) and
//     members.rock_generation (0 until written), on its row or its parked
//     record (copy_family carries them). rock_family(obj) /
//     rock_generation(obj) read them; rock_set_family(obj, family)
//     (RockClass_Create's write) and the TEST-ONLY
//     rock_test_set_generation(obj, gen) write them, THE MAIN-THREAD RULE
//     first; an object that is no ObjectClass by its REAL type is
//     TypeError, as a family that is no str. The break-up reads the rock's
//     and writes each major piece's generation (the parent's + 1) directly.
//   MAYBE BECOME (the deleted maybe_become_rock, from SetupProperties): a
//     rock already becomes again (1); a ship whose type is not exactly
//     ShipClass never does (0); a GetGenus() that raises an Exception is 0
//     (swallowed, as the deleted body); genus App.GENUS_ASTEROID: the flag,
//     then BECOME (1).
//   THE ROCK METHODS (the deleted RockClass.SetAI / ClearAI, branched in
//     ships_native.cc's C SetAI / ClearAI on the flag): SetAI of a rock
//     installs nothing and, for a non-None AI, logs
//     dev_mode.log_swallowed("SetAI on a rock ignored",
//     RuntimeError(str(GetName()))); ClearAI of a rock only detaches the
//     root (no retirement, no ET_AI_DONE, no warp end); both take any
//     positional arguments and, as the deleted Python, run before THE
//     MAIN-THREAD RULE's check (a rock's SetAI writes nothing). The
//     deleted RockClass.SetAngularVelocity made PhysicsObjectClass's own
//     writes: a rock's is now that method.
//
//   THE PLAN (the deleted breakup.plan and its helpers; their answers are
//     recorded test vectors, tests/fixtures/rock_plan_vectors.json.gz):
//     seeded by crc32(str(parent_name)) in a private
//     generator, CPython's random.Random for that seed (MT19937,
//     init_by_array of the one word; random() and uniform() as CPython's),
//     the remnant then the small rocks, a major's direction the best of 64
//     candidates by math.dist (CPython 3.11's vector_norm, exactly); the
//     generation cap. Returns breakup.PieceSpec (the dataclass stays).
//   THE DEBRIS (the deleted death.debris_specs): every chunk piece (offset
//     and v0 relative to the parent, seed crc32("<name>#<i>")), then the
//     gravel from a private generator seeded crc32("<name>#gravel"), the
//     minor dials read at use (minor_dials.get), sorted largest first
//     (stable), sliced to max_debris_per_death as Python slices. The inward
//     strip (rock_strip_inward) is shared with THE BREAK-UP (below).
//     libm's sin and cos are called apart (Darwin's fused sincos differs in
//     the last bit). The constants' home is here (_h.ROCK_BREAKUP).
//
// THE RULE (method_table.h): GetGenus, GetShields, GetName, SetMaxShields
// and SetCurrentShields are the C functions the method table installed.
// Python called out by name (callout.h mod_attr, read at each use):
// proximity_cache.bump, App.GENUS_ASTEROID and App.g_kUtopiaModule,
// engine.appc.ships.ShipClass, engine.appc.math.TGPoint3,
// engine.appc.planet.Planet, frames.containing_set, breakup.PieceSpec and
// its kSeparationSpeedGU / kTumbleRate / kTargetableMinRadiusGU,
// minor_dials.get, rocks.death's kMaxQueuedSpecs and DeathVfxSpec,
// rocks.rock.RockClass_Create, rocks.minors' register_free_cloud and
// FreeCloudSpec, builtins.round. The SetAI log is the C log_swallowed (dev_log.h; Ruling
// OVR-1 slice 4f: no lookup).
//
// Main thread, the GIL held.
#pragma once

#include <Python.h>

namespace dauntless::host::rocks {

// Adds the module functions (object_is_rock, ship_become_rock,
// ship_maybe_become_rock, _test_set_rock, rock_breakup_plan,
// rock_debris_specs, rock_strip_inward) and ROCK_BREAKUP. 0, or -1.
int install(PyObject* module);

// THE FLAG: true when `o`'s record carries it. No error, no Python.
bool is_rock(PyObject* o);
// THE FLAG written. 0, or -1 with the error (TypeError for an object with no
// record; off the main thread).
int set_rock(PyObject* o, bool flag);
// The set index's copy of the flag (set_rock's push; a no-op when no set
// holds `o`, the door reads the flag at add). Defined in
// set_index_bindings.cc beside the set index (namespace si), as
// set_iteration.h's getters are.
// No error, no Python.
void index_set_rock(PyObject* o, bool is_rock);
// The flag, then BECOME. 0, or -1.
int become_rock(PyObject* ship);
// MAYBE BECOME: 1 / 0, or -1.
int maybe_become_rock(PyObject* ship);
// THE ROCK METHODS' log (SetAI of a rock with a non-None AI). 0, or -1.
int log_set_ai_ignored(PyObject* rock);

// THE ROCK DEATH (the deleted rocks.death.begin and _life; T20 slice
// 20-R2; the frozen Python's scenes are recorded test vectors,
// tests/fixtures/rock_plan_vectors.json.gz; the
// binding rock_death_begin_entry is engine.rocks.death.begin): the thread
// first (RuntimeError off the main thread, nothing written); None: nothing;
// a rock that is no ObjectClass (by its real type) TypeError. Then, in the
// deleted Python's order: a rock already in the dying table
// (countdown_walks.h) or IsDead(): nothing; SetDying(True); its
// GetContainingSet and GetName; RunDeathScript in the presentation scope
// (presentation_rng.h; an Exception swallowed "rock death script"); the
// ET_OBJECT_EXPLODING broadcast (death_native.h); SetCollisionsOn(0); the
// lifetime READ AFTER the script (GetLifeTime below 1e6, else, or on an
// Exception, kRockDeathLife 0.5) into the dying table; then THE BREAK-UP
// CALL (an Exception swallowed "rock breakup"), or for a set-less rock the
// warning "set-less dying rock: no breakup" once until
// rock_death_reset (reset_setless_warning). Every App method is its C
// function (call_fixed: an override is never asked, and the App-call
// observer never saw these calls). No row pointer is held: the death
// script and the broadcast run Python. 0, or -1 with the error.
int begin(PyObject* rock, PyObject* killer);
void reset_setless_warning();

// THE MAIN-THREAD RULE for a rock-death writer outside this file
// (countdown_walks.cc's rock_death_reset): 0 on the main thread, else -1
// with RuntimeError "<entry>: off the main thread ...; nothing was written".
int refuse_off_main(const char* entry);

// THE DEATH VFX RING (the deleted rocks.death._vfx_specs / _enqueue /
// drain_death_vfx; T20 slice 20-R3b): the render-side queue of death VFX
// specs, oldest first, strong references. The break-up pushes the spec it
// builds through engine.rocks.death.DeathVfxSpec (a Python dataclass, read
// at the call); each push appends, then reads engine.rocks.death.
// kMaxQueuedSpecs (at use) and drops the oldest past it (`del
// queue[:len - cap]`). rock_death_drain_vfx (engine.rocks.death.
// drain_death_vfx) answers them and empties the ring; the TEST-ONLY
// rock_death_test_push_vfx(spec) pushes as the break-up does;
// rock_death_reset empties it (clear_death_vfx, the references dropped
// after the ring is emptied). Every entry checks the thread first.
void clear_death_vfx();

// THE BREAK-UP CALL (T20 slices 20-R0, 20-R3a): the rock death's break-up
// and the break-up's ghosting as their callers make them. Each asks its
// TEST-ONLY observer first (THE ROCK-DEATH OBSERVERS:
// rock_death_set_breakup_observer fn(rock, pSet, name, killer, body),
// rock_death_set_ghost_observer fn(objs, body); null in production;
// tests/helpers/rock_breakup_seam.py), which stands in for the body and is
// handed its binding (rock_death_break_up_body / rock_death_ghost_body);
// else the C body, called directly: THE BREAK-UP (below) / rock_ghosts.h THE
// GHOSTING. Main thread first. 0, or -1 with the error.
//
// THE BREAK-UP (the deleted rocks.death._break_up, _is_immovable,
// _killer_centre; T20 slice 20-R3a; the frozen Python's scenes are
// recorded test vectors, tests/fixtures/rock_plan_vectors.json.gz), in the
// deleted order: the killer (none when it
// is the rock); an immovable one (a Planet by its REAL type, else its C
// IsImmobile, a type no App class declares it on probed on its type; an
// Exception swallowed "rock killer IsImmobile") gives its centre in pSet's
// frame (its containing set, frames_rows offset_between_sets, its
// GetWorldLocation; None when not comparable; an Exception swallowed "rock
// killer centre"). The rock's GetWorldLocation / GetWorldRotation /
// GetVelocityTG, its effective radius (GetBaseRadius, else the hull's
// GetRadius, x GetScale), the hull's GetMaxCondition (no hull:
// stats.size_hull), GetMass, its family and generation (THE ROCK MEMBERS);
// the death VFX (death.DeathVfxSpec pushed onto THE DEATH VFX RING); the plan
// (the C plan, or the TEST-ONLY rock_death_set_plan_observer fn(name,
// radius, generation, body)); per piece d = R . offset, at = loc + d x
// radius x 0.5, vel = v + d x breakup.kSeparationSpeedGU (read at use),
// stripped inward against the centre, ang = (d.y, d.z, d.x) x
// breakup.kTumbleRate; a major: its name ("<name> - Remnant" or
// "<name>-<i>"), skipped and logged "rock piece name collision" when the
// set holds it, engine.rocks.rock.RockClass_Create (a Python callee read
// at the call) with the piece hull and mass (tests/helpers/rock_stats_twins.py
// in C), its generation (the parent's + 1, THE ROCK MEMBERS), the
// IsTargetable / IsScannable / IsHailable
// copies, SetTargetable(0) unless the remnant's BUILT radius reaches
// breakup.kTargetableMinRadiusGU, SetTranslateXYZ, SetMatrixRotation,
// _publish_velocity, SetAngularVelocity, pSet.AddObjectToSet. Then the
// ghosting of [rock] + pieces + [killer] (when a piece was made), and last
// minors.register_free_cloud(minors.FreeCloudSpec(...)) (Python callees)
// with App.g_kUtopiaModule.GetGameTime() and THE DEBRIS. Every App method
// on the rock and its pieces is its C function (call_fixed). No row
// pointer is held: the factory, AddObjectToSet and the cloud run Python.
int call_break_up(PyObject* rock, PyObject* pset, PyObject* name, PyObject* killer);
int call_ghost(PyObject* objs);

}  // namespace dauntless::host::rocks
