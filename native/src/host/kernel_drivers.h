// native/src/host/kernel_drivers.h
//
// THE KERNEL DRIVERS, natively (C runtime phase 2, T20 slice 20-I1a; Ruling
// T20-6 I1-2; t20-deep-I-F.md "20-I1"): native_combat's K2 driver
// (`k2_phasers`, the `cb.phasers` step) as ONE native call, statement for
// statement with the Python it replaced (CC-5), on the shared session
// pieces of kernel_session.h. native_combat keeps the public name bound to
// the binding (CC-1: `k2_phasers = _h.combat_k2_phasers`), so the engine
// calls it as `_native_combat.k2_phasers(...)` and an oracle installs over
// it.
//
// THE K2 STEP, combat_k2_phasers(ships, dt, ship_instances,
// planet_instances=None) -> True, in this order:
//   0. off the main thread: RuntimeError (store_offmain.h; CPA-53);
//   1. require_configured (native_combat._require_live's RuntimeError);
//   2. THE DRAIN (combat_drain.h; its C since T20 slice 20-F2, no longer
//      native_combat.drain by name), EVERY step (the session-start drain
//      point, ruling R2: its off-main drains run before its early-out);
//   3. engine.host_loop imported when it is not;
//   4. the ships' Object handles (combat_k2_scan_rows: -1 no row);
//   5. THE P6 WINDOW closed while it is open (launch_cache.h
//      refresh_stale, a C call; native_combat.refresh_stale_pulse_params
//      by name until T20 slice 20-I2a);
//   6. native_combat.resolve_stale_part_slots(ships), by name (a step
//      boundary), then the TEST-ONLY hook "k2.after_part_resolve";
//   7. the drain's presentation constants (hit_feedback.shield_impact_
//      intensity("phaser"), combat.PHASER_DEFAULT_DAMAGE_RADIUS, host_loop.
//      PHASER_INTENSITY_SCALE, int(hit_feedback.Severity.HULL), each read by
//      name now) sent when they differ from the last sent;
//   8. `plain`: ship_instances is not None and its type is not
//      engine.core.tracked_instances.TrackedInstances;
//   9. the context (k2_beams.h K2Context) -- "iids" only when the cached
//      table's key differs from the one K2 holds (a TrackedInstances' table
//      cached per (map, version), weakly; None: {} once) -> "npc_shields_off"
//      (engine.dev_combat_cheats.disable_npc_shields_active(), EVERY step)
//      and "player" (App.Game_GetCurrentGame().GetPlayer()'s Object handle,
//      read only while that flag is on, else -1) -> frames.viewing_set() ->
//      "planets" (combat_k2_planets) -> "view_offsets" ({-1: None} and
//      frames.view_offset(set) for every step set, in that order);
//  10. plain: "iids" = the map's table, built now;
//  11. "trace" = engine.host_io._h is not None;
//  12. "pulse" = the damage context (combat_kdmg_ctx("phaser", ...));
//  13. the clocks (kernel_session.h: the weapons' game time, step_memo.
//      active(), the drift clock);
//  14. combat_k2_begin(handles, dt, now, use_memo, drift, ctx);
//  15. plain: K2's sent key UNSENT; else the staged key committed;
//  16. the run, inside the session's own deferral (kernel_session.h
//      session), its compute taken after it, raised or not
//      (native_combat._compute_taken(2)'s body): the applier context
//      (pins, None) installed, the previous kept; combat_k2_next(); when
//      combat_k2_take_hits(), engine.core.step_memo.forget_tables() by name;
//      a record that is not DONE: RuntimeError; its refused_new logged;
//      combat_k2_drain() (the rests presented; their refusals logged);
//      combat_k2_end(). On any exception: abandoned if open, every counted
//      reason logged (k2_present_unpresentable included; the log's own
//      Exception swallowed), re-raised; the previous applier restored.
// Each refusal is ONE line through native_combat._log_once(("k2_refusal",
// name), text), by name until 20-Z moves the once-table (Ruling T20-6 I1-3).
// Every other by-name call is listed above (CC-4; callout.h): a test's patch
// of one is obeyed. No App method is called on a native object. No native
// context is pushed (native_context.h): the Python the drivers call by name
// is attributed to the driver's Python caller, as when the driver was
// Python (tests/unit/test_stage5b_fire_pin.py judges what a native body
// under "engine" enters).
//
// THE K0 STEP, combat_k0_weapons(ships, dt) (native_combat.k0_weapons, its
// alias; Ruling T20-6 D-IF-1): off the main thread RuntimeError; require_
// configured; THE DRAIN (combat_drain.h, its C); `ships` as a list; the clock
// read ONCE, weapon_subsystems._game_time() by name (WSM D5: not the K1
// clocks); combat_k0_begin(ships, dt, now); then inside the session's own
// deferral, its compute taken after it raised or not (_compute_taken(0)):
// the fault point "k0.after_begin" (where `_k0_done()` was looked up,
// cxx_errors.h THE FAULT SEAM), combat_k0_next() (or the hook "k0.next"),
// a record that is not DONE RuntimeError, combat_k0_end(), its
// refused_new logged; on any exception abandoned if open, every counted
// reason logged (the log's own Exception swallowed), re-raised. One line
// per refusal through THE ONCE TABLE (dev_log.h) under ("k0_refusal", name).
//
// THE TRACTOR STEP, combat_tractor_force(ships, dt) (native_combat.
// tractor_force_step, its alias; D-IF-1): off the main thread
// RuntimeError; require_configured; `ships` None: the native roster, else
// each ship's Object handle (`hasattr(ship, "__dict__")` first; a ship with
// none counted row-less only when `getattr(ship, "GetTractorBeamSystem",
// None) is not None` -- an attribute read on a non-row object, kept);
// combat_tractor_force_step(handles, dt), the compute taken after it raised
// or not (site_compute_taken(TIMER_TRACTORS)'s body, TIMER_TRACTORS read
// by name); then THE DRIVER'S NO-FIRES' C (kernel_session.h k1_no_fire;
// the deleted native_combat._k1_no_fire) under "tractor_row" once per
// row-less ship (the driver's and the roster's), and THE ONCE TABLE's line
// "tractor_force_skipped" when a tractor was skipped.
//
// THE IIDS CACHE (Stage 4c fixes §2, moved from native_combat): {Object
// handle: iid} for a TrackedInstances, cached on (a weak reference to the
// map, its version), and the key of the table each holder last took -- K2,
// K3 and the beam feed each keep their own (Ruling T20-6 I1-5). A sent key
// is UNSENT, the None key (no map) or (the cache's weak reference, version).
// combat_iids_forget() empties the cache and marks every key UNSENT
// (native_combat.reset, forget_rows).
//
// THE DRIVER HOOKS (TEST ONLY; t20-deep-I-F.md CC-3, Ruling CPA-3 D4):
// test_set_driver_hook(point, fn) arms `point` with `fn` (None disarms;
// test_set_driver_hook(None) disarms every point). An unarmed point is one
// null check. Two kinds:
//   * notify / supply: "k2.after_part_resolve" calls fn() after step 6;
//     "drain.applied" calls fn() in every drain past its session check,
//     before the frees (combat_drain.h; T20 slice 20-F2);
//     "k2.applier_resolver" calls fn() and installs its result as the
//     applier context's second slot (the resolver) in place of None;
//   * interpose: "k2.begin", "k2.next", "k2.drain", "k2.abandon", "k0.next",
//     the render feeds' "beam.feed", "torpedo.feed", "torpedo.lights"
//     (render_feeds.h), and the K3 driver's "k3.next", "k3.end",
//     "k3.apply_hits" (step_drivers.h; combat_k3_next() -- called with no
//     argument, as the Python driver called it --, combat_k3_end(),
//     combat_k3_apply_hits(pulse)) -- the driver calls fn with the binding's own
//     arguments INSTEAD of the binding's C body (combat_k2_begin(handles,
//     dt, now, use_memo, drift, ctx); combat_k2_next(); combat_k2_drain();
//     combat_k2_abandon(); combat_k0_next(); combat_beam_feed(ships, ctx);
//     combat_torpedo_feed(ctx); set_dynamic_lights_budgeted(emitters,
//     caps)) and
//     reads fn's return as it reads the binding's: a test's spy calls the
//     real binding itself. (These replace the tests' patches of the
//     bindings on _dauntless_host, which the native driver never reads.)
// fn's exception propagates as the binding's would. Cleared per test
// (tests/helpers/in_flight.py TEST_SEAMS).
//
// Bindings (install): combat_k2_phasers, combat_k0_weapons,
// combat_tractor_force, combat_kdmg_ctx(weapon,
// ship_instances) (the damage context dict, as K2 and K3 send it),
// combat_player_handle(), combat_k2_present_forget(), combat_iids_table(m),
// combat_iids_build(m), combat_iids_stage(which, m), combat_iids_commit(
// which), combat_iids_unsend(which), combat_iids_forget(); TEST ONLY:
// test_set_driver_hook, test_kdmg_ctx, test_k2_context(ships,
// ship_instances, planet_instances), test_k2_present_constants(),
// test_k2_session_pin(obj), test_iids_state(set=None),
// test_part_resolve_sites(). Main thread, GIL held, every one (each writer
// checks first).
#pragma once

#include <Python.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

#include "pyhelp.h"

// The kernel bindings' C bodies (host_bindings.cc, namespace kbind: each
// binding IS its function). The drivers call these, never the binding by
// its Python name.
namespace dauntless::host::kbind {

// combat_k2_scan_rows(ships, _kind("Object"), _KIND_SHIFT): a new list.
PyObject* k2_ship_handles(PyObject* ships);
pybind11::tuple k2_planets(pybind11::handle ships, pybind11::handle planet_instances);
void k2_begin(std::vector<std::int64_t> ships, double dt, double now, bool use_memo,
              double drift_now, const pybind11::dict& ctx);
pybind11::tuple k2_next();
pybind11::list k2_drain();
void k2_end();
void k2_abandon();
bool k2_open();
pybind11::dict k2_counts();
std::int64_t k2_take_hits();
void k0_begin(pybind11::handle ships, double dt, double now);
pybind11::tuple k0_next();
void k0_end();
void k0_abandon();
bool k0_open();
pybind11::dict k0_counts();
pybind11::tuple tractor_force_step(const std::optional<std::vector<std::int64_t>>& handles,
                                   double dt);
// combat_beam_feed(ships, ctx): (n_phasers, n_tractors, {skip reason: n}).
pybind11::tuple beam_feed(pybind11::handle ships, const pybind11::dict& ctx);
// combat_torpedo_feed(ctx): (n_torpedoes, n_torpedo_lights, {skip reason:
// n}); set_dynamic_lights_budgeted(emitters, caps): the feed's length.
pybind11::tuple torpedo_feed(const pybind11::dict& ctx);
std::size_t set_dynamic_lights_budgeted(const pybind11::list& emitters,
                                        const pybind11::tuple& caps);
// set_launch_module(row, module): None drops the row's module; a row no
// longer live is ignored (its caller is the launch cache, launch_cache.h;
// the Python binding combat_set_launch_module is deleted, T20 slice
// 20-G5b).
void set_launch_module(std::int64_t row, PyObject* module);
// The step scan's (step_scan.h; the step drivers, step_drivers.h; T20 slice
// 20-I2b): combat_step_roster() (the tick's Ships roster read, its handles
// held; main thread first), combat_step_scan(obj_kind, kind_shift) ((sets,
// exclusions new); main thread first), combat_step_roster_held(),
// combat_step_serial(), combat_step_reset() (main thread first).
pybind11::list step_roster();
pybind11::tuple step_scan(long long obj_kind, int kind_shift);
bool step_roster_held();
std::uint64_t step_serial();
void step_reset();
// The K3 kernel's (k3_projectiles.h; the K3 driver, step_drivers.h; T20
// slice 20-I2b): combat_k3_begin(dt, (now, drift), use_memo, ctx),
// combat_k3_next(trace) -> (DONE, writes, expired, hits, refused_new),
// combat_k3_end(), combat_k3_apply_hits(pulse) -> (applied, refused_new),
// combat_k3_abandon(), combat_k3_open(), combat_k3_counts().
void k3_begin(double dt, const std::array<double, 2>& clocks, bool use_memo,
              const pybind11::dict& ctx);
pybind11::tuple k3_next(bool trace);
void k3_end();
pybind11::tuple k3_apply_hits(const pybind11::dict& pulse);
void k3_abandon();
bool k3_open();
pybind11::dict k3_counts();
// The K4 kernel's (k4_eligibility.h; the K4 driver, step_drivers.h):
// combat_k4_eligible(player_handle, max_count, prox_w, size_w) ->
// (indices or None, the refusal's name when first counted, or None).
pybind11::object k4_eligible(std::int64_t player, std::int64_t max_count, double prox_w,
                             double size_w);

}  // namespace dauntless::host::kbind

namespace dauntless::host::kernel_session {
struct Host;
}  // namespace dauntless::host::kernel_session

namespace dauntless::host::kernel_drivers {

void install(pybind11::module_& m);

// ── Shared with the render feeds (render_feeds.h; T20 slice 20-I1b) ────────

// THE DRIVER HOOKS' points (their names: kernel_drivers.cc kHookNames, in
// this order). "beam.feed" interposes combat_beam_feed(ships, ctx) in the
// beam feed, "torpedo.feed" combat_torpedo_feed(ctx) and "torpedo.lights"
// set_dynamic_lights_budgeted(emitters, caps) in the torpedo feed
// (render_feeds.h).
enum class Hook : int {
    K2AfterPartResolve,
    K2ApplierResolver,
    K2Begin,
    K2Next,
    K2Drain,
    K2Abandon,
    K0Next,
    BeamFeed,
    TorpedoFeed,
    TorpedoLights,
    K3Next,
    K3End,
    K3ApplyHits,
    // THE PART STATE's interpose points (part_slots.h; T20 slice 20-I3a):
    // a driver's step-boundary sweep, fn(ships) in place of the C sweep
    // (resolve_stale_parts below); the sweep's resolution of one candidate,
    // fn(ship) in place of the C resolution.
    PartsResolveStale,
    PartsResolve,
    // THE DRAIN's notify point (combat_drain.h; T20 slice 20-F2, CC-3):
    // fn() at the start of every drain past its session check, before the
    // frees.
    DrainApplied,
    kCount
};

// The fn armed at `p` (a held reference: the hook may disarm itself), or a
// null Ref. One null check unarmed.
pyhelp::Ref armed(Hook p);

// ── Shared with the step drivers (step_drivers.h; T20 slice 20-I2b) ──────

// The kernels' damage context for a `weapon` ("phaser" / "torpedo") step
// (combat_kdmg_ctx's dict), computed now.
pyhelp::Ref damage_ctx(PyObject* weapon, PyObject* ship_instances);

// _compute_taken(k): kernel k's compute since the last take, to the scope
// open around it (native_combat._compute_record, by name).
void report_compute(dauntless::host::kernel_session::Host& h, int k);

// THE CONTEXT HEAD, the part K2's, K3's and the beam feed's contexts share
// (k2_beams.h K2Context; the fold of the three, Ruling T20-10 / I2b): a new
// dict with "iids" for holder `which` when its key differs (`cx_si` a
// TrackedInstances whose version is not -1: its cached table, the key
// staged; None: {} once), then "npc_shields_off" (engine.dev_combat_cheats.
// disable_npc_shields_active(), by name) and "player" (the player's Object
// handle while that flag is on, else -1). `table`, when not null, gets the
// TrackedInstances' table (the context's `iids`: left null for None or a
// version of -1). `do_stage` false: no key staged (test_k2_context).
pyhelp::Ref context_head(int which, PyObject* cx_si, pyhelp::Ref* table, bool do_stage);

// THE IIDS CACHE's holders.
enum IidsHolder : int { kIidsK2 = 0, kIidsK3 = 1, kIidsBeam = 2 };

// The iids part of a context for holder `which` (_K2Context.delta's): (the
// table or None, send), the key to commit staged. Main thread.
std::pair<pyhelp::Ref, bool> iids_stage(int which, PyObject* ship_instances);
void iids_commit(int which);
void iids_unsend(int which);
// {Object handle: iid} for any mapping of ship -> iid, built now.
pyhelp::Ref iids_build(PyObject* ship_instances);

// combat_player_handle(): the player's Object handle, -1 for none.
std::int64_t player_handle();

// A native driver's step-boundary part resolve (test_part_resolve_sites'
// counts): the site counted, then the interpose hook "parts.resolve_stale"
// when one is armed (fn(ships)), else the C sweep (part_slots.h
// resolve_stale_parts; T20 slice 20-I3a: no longer native_combat.
// resolve_stale_part_slots by name).
enum class ResolveSite { K2, BeamFeed, StepScan, K1Entry };
void resolve_stale_parts(ResolveSite site, PyObject* ships);

// A refusal's (or an exclusion's) one log line: what `name` means.
struct Text {
    const char* name;
    const char* text;
};
// `table.get(name, name)` as a new str (str(name) when `name` is not a
// str, or not in the table).
pyhelp::Ref text_of(const Text* table, std::size_t n, PyObject* name);

}  // namespace dauntless::host::kernel_drivers
