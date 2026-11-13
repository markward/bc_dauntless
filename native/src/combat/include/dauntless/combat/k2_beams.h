#pragma once

#include <array>
#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <variant>
#include <vector>

#include "dauntless/combat/beam_block.h"
#include "dauntless/combat/beam_trace.h"
#include "dauntless/combat/damage.h"
#include "dauntless/combat/k1_fire_control.h"
#include "dauntless/combat/mirror.h"

// K2, the native phaser beam kernel (native combat phase 2, Task 4).
//
// A walk of host_loop._advance_combat_step's `cb.phasers` loop
// (engine/host_loop.py, the `with frame_profiler.scope("cb.phasers")` block)
// over the Mirror. docs/reference/engine/native-combat/k2-beams-map.md (K2M)
// section 1.1 is the loop; k2_beams.cc names every cursor state after the
// Python line it stands for. The CURRENT Python is the truth. Every float is
// made by beam_geometry / beam_trace / weapon_geometry / fire_gates /
// sensor_detect, the Python-exact ports of phases 1a, 1b and Tasks 2-3.
//
// ONE RECORD PER SESSION (native App layer Stage 3b, spec
// 2026-11-13-native-app-stage3b-weapons-design.md §4; our design, fire
// control's k1_no_fire precedent). next() runs the whole walk and returns
// DONE. No Python runs while the kernel walks: a question the mirror
// answers is answered natively (NATIVE ANSWERS), anything else is a counted
// refusal with a stated do-nothing outcome (REFUSALS). There is no ASK, no
// CONTACT, no RUN_PYTHON and no SYSTEM_STOP / BANK_STOP record.
//
// THE WRITE LOG (rulings A and P7). The decision path writes the bank's
// `_dwell` (take_dwell / accumulate_dwell). The kernel makes it in the
// mirror and logs it, in the Python's order; DONE carries the writes as its
// `writes`, and the binding applies them (without pushing). An idle bank's
// take_dwell writing +0.0 over a +0.0 dwell is ELIDED (a plain float
// attribute: no side effect to preserve). A write's value is K1's (K1Value:
// None, bool, int, float, a handle list). Since Stage 3b every weapon field
// the walk writes is OWNED by C++ (owned_field.h; the Python attribute reads
// the mirror), so the binding has no weapon write-back to apply; the write
// log is the walk's own record and the oracle's comparison point.
//
// THE OFFLINE STOP (round trips, spec 2026-11-01 §4.5). `sys_.StopFiring()` on
// an offline or off system whose banks are all PhaserBanks (live rows) is
// logged in WeaponSystem.StopFiring's order (WS:1572): the system's
// `_fire_held = False`, `_held_target = None`, `_held_offset = None`,
// `_target_list = []` (a NEW list each time: Python's StopFiring builds one,
// and AddTarget appends in place), `_last_group_fired = -1`; then, in
// GetWeapon order, each bank's _EnergyWeaponFireMixin.StopFiring (WS:920,
// stop_firing.h): `_firing = False`, `_beam_on_countdown = 0.0`, and, for a
// bank that was FIRING, its loop sound's LOOP_STOP entry right after its own
// writes (THE EFFECT QUEUE). Never elided when equal: the list is replaced
// (there is no weapon sleep since Stage 3b, so no wake to preserve). A child
// that is not such a bank, or a row gone: the ship is refused (`system_stop`).
//
// THE EFFECT QUEUE (spec 2026-11-02-combat-fire-events §4.1-4.3). The
// walk's `bank.StopFiring()` on its FIRING bank -- a target None or dead,
// undetectable, in another set, or the arc fail's (after its take_dwell) --
// is logged the same way (stop_firing.h's writes) with its LOOP_STOP(bank)
// entry after them, and the walk goes on (to the next bank; after the arc
// fail, to the partial pulse's trace). The entries are K1Entry (K1's type,
// `at` = the writes logged before it) riding DONE (K2Record::entries); the
// binding appends them to the combat effect queue (combat_effect_queue.h,
// which this library does not link) once DONE's writes are applied,
// delivered by Python at the tick boundary or the session's end. They roll
// back with their writes: a throw, or a refused ship or bank, drops the
// ones its undone writes made.
//
// RESTING CONTACTS (spec 2026-11-02 §4.3). A contact whose Python is
// presentation only -- `flush_dwell <= 0.0`, _phaser_contact's beam_contact
// branch: no damage, no event, no RNG -- is appended to the session's queue
// (rests()), in walk order, as a K2Rest: the contact plus every value its
// presentation could otherwise read later, taken at contact time -- the
// system's `_power_level` (indexing PHASER_INTENSITY_SCALE), the loop's
// shields_block answer ALWAYS carried (with no aim unit the loop never
// evaluated it, so the kernel does, natively, for the entry, and leaves it
// unknown if the mirror cannot answer), the target's instance id (ctx.iids)
// and its set's view offset (ctx.view_offsets). The driver drains the queue
// once, after DONE and before end() (combat_k2_drain, take_rests()):
// presentation has no order inside a tick (spec 2026-11-02 §5, Q1). The
// drain presents a rest itself -- beam_contact's shield splash, through the
// shield pass -- when its shields answer is True and its iid and view
// offset are known (`view_known`), and returns every other one, in queue
// order, for Python's beam_contact (spec 2026-11-02 §4.4); beam_contact,
// _mesh_xyz, host_io.shield_hit and weapon_splash_radius are deliberately
// not watched (ruling Q5: a patch of them is not obeyed for a native
// splash). begin(), end() and abandon() clear the queue: an abandoned step
// presents nothing it queued. The drain is presentation, after the kernel
// (spec §4.7).
//
// THE DAMAGE PULSE (native damage, spec 2026-11-02-native-damage §3 goal 2;
// Stage 3b §3.2). A contact with `flush_dwell > 0.0` is _phaser_contact's
// damage branch, applied IN THE MIRROR in the walk when the context's
// `pulse.ok` holds and the mirror can name its target whole (damage.h
// dmg_target_representable): the damage is `_phaser_damage_for_tick(
// bank._max_damage, bank._max_damage_distance, dist, flush_dwell) *
// PHASER_INTENSITY_SCALE[level]` (level the system's mirrored
// `_power_level`, indexed as Python indexes a 3-tuple), and when it is > 0
// the hit is damage.h's apply_hit(target, damage, impact point, source =
// the ship, the normal, R_hit = the bank's DamageRadiusFactor if > 0 else
// `pulse.default_radius`, damage_hull = level != `pulse.pp_low`, shield
// point = the bubble entry, the phaser codes, `pulse.has_instances`) with
// `pulse.dc`. The step memo is cleared before and after it (combat.
// apply_hit's step_memo.forget, DM H13). The mirror holds the result at
// once, so the next bank on the same target reads it (ruling P1). Its
// writes and entries ride DONE as a K2Hit (`at_entry`: where its entries go
// among the walk's own). THE DAMAGE WRITES ARE APPLIED AFTER THE WALK (spec
// §3.2, our design, as Stage 3a's repair piece): the binding applies DONE's
// weapon writes, then every pulse's writes in one batch, then appends the
// queue entries in walk order (rule F5). A damage of 0 (or NaN) does
// nothing, as Python's `if damage > 0`. The kernel never decides a death
// (M5): a pulse that zeroes a critical subsystem leaves the target alive
// for the rest of the step. A pulse the kernel cannot apply -- the context
// not ok (the player the mirror cannot name, a constant it cannot hold), a
// target the mirror cannot name whole, a level Python would raise on, or
// damage.h falling back -- is refused (`pulse_*`): it is not applied.
// A Python patch of combat.apply_hit (a test's spy, a mod's) is NOT obeyed
// (the Appc contract, spec §4.2): the pulse never reaches it.
//
// THE BLOCKER (beam blocking, spec 2026-11-11-beam-blocking-design.md §5; the
// frozen oracle's _phaser_step_bank, after `bubble_entry`). With an aim unit,
// once the target's contact (impact point, bubble entry) is known, the walk
// asks beam_block.h's first_blocker -- the C++ port of beam_blockers.
// first_blocker -- over the session's ships (Python's `ships_list`, which
// beam_blockers.step_ships() holds, in list order) and the context's
// planets, with the contact distance |bubble - emitter| when the bubble is
// set, else |impact - emitter| (beam_blockers.contact_distance). Its
// NeedPython is the refusal `blocker`: the beam is unblocked (today's drawn
// feed rule). Then:
//   - nothing in the way: the target's contact, as before;
//   - a planet: no contact, no rest, no pulse. The dwell the bank took this
//     tick stays taken (its writes are logged) and is dropped, as the
//     Python's `return`; on to the next bank;
//   - a ship: it takes the contact. The contact's target becomes its
//     handle; dist, impact point, normal and bubble entry become the
//     blocker's; the tier "mesh" when it has a normal, else "sphere" --
//     except that a blocker met at its bubble with no mesh normal has the
//     bubble entry AS its point (first_blocker's `point = b`), so its tier
//     says "bubble" (K2Contact::point_is_bubble; a native pulse's
//     HIT_PRESENT carries shield_point IS point, damage.h H14);
//     shields_block is evaluated again, for the blocker. The damage pulse
//     (dmg_target_representable on the blocker) and the rest then run
//     unchanged on these values. target_pos and aim_unit stay the intended
//     target's: they are the aim ray's, and the bank's own state (K1, the
//     dwell) is judged against the intended target.
// A class overriding what first_blocker reads from the mirror (IsDead,
// IsHidden, GetWorldLocation, GetShields, ...) is not obeyed (the Appc
// contract). A planet's IsHidden is not read from the mirror: the driver
// calls it for every planet row (BeamPlanet::hidden, _k2_planet_rows' last
// field), so a hidden planet is skipped exactly where the Python skips it,
// rowed or not.
//
// NATIVE ANSWERS (spec §4.3; our design, as K1 and the beam feed answer):
//   - `target.IsDead()` on a target with no real IsDead (has_real_is_dead
//     0: a planet a script set as the target) is "dead", as Python's
//     truthy stub answered and as K1 rules;
//   - `combat.shields_block(target)` on a target that is not a ShipClass is
//     False (no shields block), as the beam feed's feed_shields_block and
//     the Python's stub chain answer.
//
// REFUSALS (spec §4.4; our design, the do-nothing outcome k1_no_fire
// chose). Counted by K2Refusal in Counts::refusals; DONE's `refused_new`
// carries the reasons counted for the first time since reset_counts so the
// driver logs one line each. A refused ship or bank has its writes, entries
// and pulses of this tick rolled back. Each repeats every tick while its
// cause lasts.
//   unslotted_ship, not_ship_class, stub_or_unplaced, gate, and a ship's
//     part_stale / stale_row / other: that ship's beam step is skipped this
//     tick;
//   a bank's part_stale / stale_row / other (a child that is not a live
//     PhaserBank of this ship, its target unplaced or unnamed): that bank's
//     step is skipped this tick;
//   system_stop: an offline system with a child the walk cannot stop: the
//     ship is skipped;
//   bank_stop: a firing bank whose stop the walk cannot log: the bank is
//     skipped;
//   can_detect: the native can_detect cannot answer: not detected, the bank
//     stops as for a lost target;
//   aim_point: the aim point cannot be read (an unnameable lock, a Manual
//     Aim pick whose mount the mirror cannot tell): the bank does not fire
//     this tick (skipped);
//   shields_block: a ShipClass target's shield or cloak ref is unnameable:
//     the bank does not fire this tick (skipped);
//   bubble, resolve_hit: the pulse misses (no contact, the dwell taken this
//     tick is dropped);
//   blocker: unblocked;
//   pulse_context, pulse_unrepresentable, pulse_level, pulse_fallback: the
//     pulse is not applied.
//
// PINNING. The kernel holds only handles. The driver resolves a handle
// through its walk's pin set, then the weak registry (_K1Walk.obj / .live):
// the step's ship list keeps the ships alive, the binding's applier pins
// what DONE's writes name, and a drained rest naming an object freed or
// unregistered since it was queued is skipped.
//
// A THROW from next() (a protocol error, or a non-std exception from a
// hook) undoes the field writes it made, in the mirror, and restores the
// session -- cursor and queue -- to the state before the call. The
// mirror's logged fields then still equal Python, so abandon() is safe.
// Caveat: can_detect's memo and lock-break latch writes and the mount memo
// are not undone: they are the writes Python's own calls make at the same
// point (sensor_detect.h, weapon_geometry.h). Once DONE is returned its
// writes are in the mirror and their undo is gone, so the binding applies
// them all before it returns it, and applying a write must not fail
// part-way (the write-apply's quiet setters: plain fields on pinned rows, and
// owned weapon fields). A raise in a drained rest's presentation comes
// after all of the step's writes were applied. abandon() itself only ends
// the session: it undoes nothing.
//
// THE CONTEXT (K2Context): per-step Python state that is not mirrored, set
// whole at begin (nothing changes it mid-session: no Python runs in the
// walk). The one exception is `iids`: it
// outlives the session, and the driver sends it (at begin) only when its
// key -- the map, its version, the drop epoch -- changed since it last did
// (a begin without it keeps the table); a plain mapping's table is sent
// every step.
//
// THE STOOD-IN NAMES. The kernel computes, from the mirror, what
// host_loop's loop body and the functions and methods it calls would
// answer. A module function or class method replaced, overridden or
// patched -- by a mod's subclass, a test, a tool -- is NOT obeyed (the Appc
// contract, spec 2026-11-13 §4.2: BC's engine never saw a Python override
// of an engine method). The names stood in for, by role, as
//   - a STOCK CLASS resolves them (native_combat._K2_ROLES; every
//     SUBSYSTEM role -- the first five -- also watches the subsystem names
//     GetWorldLocation, GetPosition, _climb_to_ship; the override guard
//     test parses this list):
//       PhaserBank: IsFiring, IsBeamOn, take_dwell, accumulate_dwell,
//         _strip_emit_position, _emitter_world_position, GetLength,
//         GetDirection, GetUp, GetArcWidthAngles, GetArcHeightAngles,
//         IsDisabled, IsDestroyed, GetMaxDamage, GetMaxDamageDistance,
//         GetDamageRadiusFactor;
//       PhaserSystem: GetNumWeapons, GetWeapon, GetNumChildSubsystems,
//         GetChildSubsystem, IsOn, IsDisabled, IsDestroyed, GetPowerLevel,
//         PP_LOW;
//       ShieldSubsystem: HasShields, IsOn, IsDisabled, IsDestroyed;
//       CloakingSubsystem: IsCloaking, IsDecloaking;
//       ShipSubsystem: the subsystem names;
//       ShipClass: IsDead, IsHidden, GetWorldLocation, GetWorldRotation,
//         GetContainingSet, GetScale, GetRadius, GetBaseRadius,
//         GetShields, GetPhaserSystem, GetTargetSubsystem,
//         is_using_target_offset, GetTargetOffsetTG, GetCloakingSubsystem;
//       ObjectClass: IsDead, IsHidden, GetWorldLocation, GetWorldRotation,
//         GetContainingSet, GetScale, GetRadius, GetBaseRadius,
//         GetShields;
//   - any class with a row, whatever it overrides, is walked as its stock
//     role (an instance attribute is not looked for either). No ENGINE
//     class may override a stood-in name unless the kernel ports it: the
//     static guard tests/unit/test_native_k2_override_guard.py lists the
//     ported ones. Code that swaps a class under a row must call reclassify
//     (the rocks do: engine/rocks/rock.py): a row keeps its class flags.

namespace dauntless::combat {

// Record kinds, in combat_k2_kinds() order: DONE only (Stage 3b).
enum class K2Kind : int32_t {
    DONE = 0,
    kCount
};
const char* k2_kind_name(K2Kind k);

// Why the kernel refused a ship, a bank or a pulse (REFUSALS above, with
// each one's outcome).
enum class K2Refusal : int32_t {
    // A ship's or a bank's structure: its step skipped this tick.
    unslotted_ship = 0,  // the ship has no mirror row
    not_ship_class,      // not a ShipClass (GetPhaserSystem is a stub)
    part_stale,          // a part slot the walk reads is not current (a
                         // posed ship's bank mount, or its lock's mount)
    stale_row,           // an unnamed (-2) or freed row the walk reads
    stub_or_unplaced,    // an invalid transform
    gate,                // the system gate could not be answered
    other,               // structure: not a phaser system / bank, a bank of
                         // another ship, an unexpected throw
    system_stop,         // an offline system's stop the walk cannot log
    bank_stop,           // a firing bank's stop the walk cannot log
    // A question the mirror cannot answer.
    can_detect,          // not detected: the bank stops
    aim_point,           // the bank skipped
    shields_block,       // the bank skipped
    bubble,              // the pulse misses
    resolve_hit,         // the pulse misses
    blocker,             // unblocked
    // A damage pulse the kernel cannot apply: not applied.
    pulse_context,       // the context's pulse.ok is false
    pulse_unrepresentable,  // the mirror cannot name the target whole
                            // (dmg_target_representable, damage.h)
    pulse_level,         // the power level is not an index of the 3-tuple
    pulse_fallback,      // damage.h fell back (the mirror is as it was)
    kCount
};
const char* k2_refusal_name(K2Refusal r);
static_assert(static_cast<size_t>(K2Refusal::kCount) <= 32,
              "K2Record::refused_new is one bit per K2Refusal");

// One write-log entry: `handle.field = value` -- a bank's "_dwell", or an
// offline stop's fields (THE OFFLINE STOP). The value is K1's encoding.
struct K2Write {
    int64_t handle = -1;
    std::string_view field;  // a static name (write_log.h)
    K1Value value;
};

struct K2Contact {
    int64_t bank = -1, target = -1, ship = -1, system = -1;
    Vec3 emitter{0, 0, 0}, target_pos{0, 0, 0};
    double dist = 0.0;
    std::optional<Vec3> aim_unit;
    ResolvedHit hit;
    std::optional<Vec3> bubble;
    std::optional<bool> shields_block;  // nullopt: not evaluated (no aim_unit)
    double flush_dwell = 0.0;
    // hit.point IS `bubble` (THE BLOCKER: a blocker met at its bubble with
    // no mesh normal); the records' tier string is then "bubble".
    bool point_is_bubble = false;
};

// A damage pulse applied in the walk (THE DAMAGE PULSE): its writes and
// entries. Its entries go after DONE's first `at_entry` entries (walk
// order); its writes are applied with every other pulse's, after DONE's
// own writes (the post-walk batch). `at_write` is where the walk made it
// among DONE's writes (tests). `source` is the Held operands' handle (the
// ship); `bank`, `target` and the trace's `tier` describe the contact
// (combat_k2_last_hits).
struct K2Hit {
    size_t at_write = 0, at_entry = 0;
    int64_t source = -1, bank = -1, target = -1;
    ResolvedHit::Tier tier = ResolvedHit::Tier::Fallback;
    DamageOut out;
};

struct K2Record {
    K2Kind kind = K2Kind::DONE;
    // THE TRACE: the walk's writes when the kernel traces; empty in play.
    std::vector<K2Write> writes;
    // The queue entries of the walk, in walk order (THE EFFECT QUEUE):
    // K1's entry type, LOOP_STOP only.
    std::vector<K1Entry> entries;
    // The damage pulses applied in the walk, in walk order (THE DAMAGE
    // PULSE).
    std::vector<K2Hit> hits;
    // The K2Refusal reasons counted for the first time since reset_counts
    // (bit i: reason i), for the driver's one log line each.
    uint32_t refused_new = 0;
};

// A resting contact queued for the drain (RESTING CONTACTS), with what its
// presentation would otherwise read later, as it was at contact time.
struct K2Rest {
    K2Contact contact;  // shields_block: the native answer; nullopt only
                        // when no aim unit and the mirror cannot answer
    int64_t level = 0;  // the system's `_power_level` (GetPowerLevel)
    std::optional<InstanceId> iid;  // ctx.iids[target]: nullopt when absent
                                    // or not an InstanceId
    bool view_known = false;  // the target's set has a view_offsets entry
    std::optional<Vec3> view_offset;  // that entry (nullopt: None, no shift)
};

// What a damage pulse reads that the mirror does not hold (THE DAMAGE
// PULSE), sent by the driver at begin.
struct K2PulseCtx {
    // The pulse may be applied in the walk this step (false: the driver
    // could not represent the context -- the player, a constant -- and
    // every pulse is refused, pulse_context).
    bool ok = false;
    // The player (always) and the three cheats (damage.h).
    DamageContext dc;
    // host_loop.PHASER_INTENSITY_SCALE (a 3-tuple), combat.
    // PHASER_DEFAULT_DAMAGE_RADIUS and PhaserSystem.PP_LOW.
    std::array<double, 3> intensity{0.0, 0.0, 0.0};
    double default_radius = 0.0;
    int64_t pp_low = 0;
    // The phaser's codes: HIT_PRESENT's weapon (effect_queue's HitWeapon)
    // and WEAPON_HIT's (WeaponHitEvent.PHASER).
    int64_t hit_weapon = 0, weapon_hit_type = 0;
    // ship_instances is not None.
    bool has_instances = false;
};

struct K2Context {
    // dev_combat_cheats.disable_npc_shields_active()
    bool npc_shields_off = false;
    // App.Game_GetCurrentGame().GetPlayer()'s Object handle (-1 None; any
    // other value never equals a target, as an unregistered player).
    int64_t player = -1;
    // frames.view_offset(set) by Set handle: nullopt = None (no shift). A
    // target whose set has no entry is the refusal resolve_hit (and a
    // blocker candidate with an instance, the refusal blocker). The K2
    // driver sends an entry for every set a ship of the step is in, and -1
    // (no set: None).
    std::unordered_map<int64_t, std::optional<Vec3>> view_offsets;
    // ship_instances by target Object handle. Absent (or None) is "no
    // instance": the fallback point. `bad` is a value that is not an
    // InstanceId (pybind would raise inside _resolve_hit_point's try): the
    // sphere tier, as a stale id.
    using Iid = InstanceRef;  // beam_trace.h (beam_block.h needs it too)
    std::unordered_map<int64_t, Iid> iids;
    // The trace: installed_trace_hooks(), or empty when host_io._h is None.
    TraceHooks hooks;
    // THE DAMAGE PULSE.
    K2PulseCtx pulse;
    // THE BLOCKER: every Planet (a Sun included) of the sets the step's
    // ships are in, each set's in its object order (beam_block.h
    // BeamPlanet; native_combat._k2_planet_rows).
    std::vector<BeamPlanet> planets;
};

// THE TRACE (native App layer Stage 3b, spec 2026-11-13 §3.2; our design):
// the kernel writes the mirror rows, which own every field it writes, and
// delivers NO write to Python. A kernel built with `trace` true (the tests';
// the process-wide k2_kernel() never) keeps each write in order as the
// record's `writes`. A hit's own damage writes (K2Hit::out) are not traced:
// they are the post-walk damage batch, applied to Python until Stage 3d.
class K2Kernel {
public:
    explicit K2Kernel(Mirror& m, bool trace = false);

    // The `cb.phasers` loop over `ships` (Object handles in list order, -1
    // for a ship with no row). `now` is the occlusion clock and `drift_now`
    // the nebula drift clock, exactly as K1 passes them to can_detect
    // (weapon_subsystems._game_time() / native_combat.now()); `use_memo` is
    // step_memo.active(). Throws std::logic_error if a session is open.
    // `keep_iids`: ctx.iids is replaced by the previous context's table (the
    // driver sends the table only when its key changed since it last did).
    void begin(std::vector<int64_t> ships, double dt, double now,
               bool use_memo, double drift_now, K2Context ctx,
               bool keep_iids = false);
    const K2Context& context() const { return ctx_; }

    // The whole walk: DONE. Throws std::logic_error when no session is
    // open or it already returned DONE.
    K2Record next();

    // The resting contacts queued for the drain this session, in walk
    // order (empty when no session is open). take_rests() hands them over
    // and leaves the queue empty (combat_k2_drain); it throws
    // std::logic_error while the session has not returned DONE.
    const std::vector<K2Rest>& rests() const;
    std::vector<K2Rest> take_rests();

    // Ends the session, which must have returned DONE.
    void end();
    // Ends the session whatever its state (an exception unwound Python).
    void abandon();
    bool open() const { return static_cast<bool>(session_); }
    void clear();

    struct Counts {
        int64_t records = 0;
        // REFUSALS, by reason; and the reasons already reported in a
        // DONE's refused_new (bit i).
        std::array<int64_t, static_cast<size_t>(K2Refusal::kCount)>
            refusals{};
        uint32_t refusals_reported = 0;
        // Posed parts walked natively: banks whose strip centre was posed
        // (their ship is posed), and aim points at a lock on a posed ship.
        int64_t posed_banks = 0, posed_lock_aims = 0;
        // Round trips (spec 2026-11-01 §4.4-4.5): resting contacts queued
        // for the drain (no record of their own) and offline stops logged
        // (no SYSTEM_STOP record).
        int64_t batched_contacts = 0, logged_system_stop = 0;
        // Combat fire events (THE EFFECT QUEUE): of the logged system
        // stops, those that stopped a firing bank, and firing banks'
        // StopFirings logged instead of a BANK_STOP record; the queue
        // entries produced, by K1Effect (LOOP_STOP only).
        int64_t logged_firing_system_stop = 0, logged_bank_stop = 0;
        std::array<int64_t, static_cast<size_t>(K1Effect::kCount)> entries{};
        // THE DAMAGE PULSE: pulses applied in the walk (counted when made:
        // a throw, or a refused bank, that undoes one can overcount).
        int64_t native_pulses = 0;
        // THE BLOCKER: contacts taken by a ship in the way, and banks
        // stopped by a planet.
        int64_t blocked_ship = 0, blocked_planet = 0;
    };
    const Counts& counts() const { return counts_; }
    void reset_counts() { counts_ = Counts{}; }
    // The damage pulses DONE records returned since the last call carried
    // (the driver forgets the step memo's Python tables when it is > 0).
    int64_t take_hits() { return std::exchange(hits_returned_, 0); }

    struct Session;  // the cursor (k2_beams.cc)

private:
    Mirror& m_;
    bool trace_ = false;
    K2Context ctx_;
    std::unique_ptr<Session> session_;
    Counts counts_;
    int64_t hits_returned_ = 0;

public:
    ~K2Kernel();
    K2Kernel(const K2Kernel&) = delete;
    K2Kernel& operator=(const K2Kernel&) = delete;
};

// The process-wide kernel over mirror().
K2Kernel& k2_kernel();

}  // namespace dauntless::combat
