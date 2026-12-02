from tests.helpers import sub_members as _sm
"""The native kernel drivers' own seams (native/src/host/kernel_drivers.h;
T20 slice 20-I1a): THE DRIVER HOOKS' setter, THE IIDS CACHE's state read,
and the driver name native_combat keeps bound (CC-1). The drivers'
behaviour is pinned by the K2 dispatch, refusal and differential tests and
the vectors; this file holds what is the seam's own."""
import gc
import sys
import types

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_phasers"),
    reason="needs the native host module with the kernel drivers")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import once_log
from tests.helpers import driver_hooks  # noqa: E402
from tests.helpers import main_thread  # noqa: E402


def test_the_engine_names_are_the_native_drivers():
    """CC-1: the driver bodies are C; native_combat keeps the names bound
    to them, so host_loop's `_native_combat.k2_phasers(...)` and an oracle's
    install over the name both still work."""
    assert nc.k2_phasers is _h.combat_k2_phasers
    assert nc.k0_weapons is _h.combat_k0_weapons
    assert nc.tractor_force_step is _h.combat_tractor_force
    # The render feeds (render_feeds.h; T20 slice 20-I1b).
    assert nc.beam_feed is _h.combat_beam_feed_frame
    assert nc.beam_feed_counts is _h.combat_beam_feed_counts
    assert nc.reset_beam_feed_counts is _h.combat_beam_feed_reset_counts
    assert nc.torpedo_feed is _h.combat_torpedo_feed_frame
    assert nc.torpedo_feed_counts is _h.combat_torpedo_feed_counts
    assert nc.reset_torpedo_feed_counts is _h.combat_torpedo_feed_reset_counts
    assert nc.vfx_feed is _h.combat_vfx_feed_frame
    assert nc.reset_vfx_feed_counts is _h.combat_vfx_feed_reset_counts
    for gone in ("run_k2", "_run_k2", "_K2PhaserContext", "_K2Walk",
                 "_k2_player_handle", "_k2_send_present_constants",
                 "_k2_present_constants", "_kdmg_ctx", "_K2_ROLES",
                 "k2_snapshot_stock", "run_k0", "_run_k0", "_k0_done",
                 "_K0_REFUSAL_TEXT", "_k0_log_refusals",
                 "_K2Context", "_k2_iids", "_iids_table", "_tracked_instances",
                 "_tracked_cls", "beam_feed_native", "_beam_skips",
                 "_beam_step_memo", "_feed_ready", "_view_handle",
                 "_count_skips", "_vfx_ctx", "vfx_feeds_debug",
                 "particles_feed_debug", "_VFX_SKIPS", "_vfx_skips",
                 "_torp_skips", "torpedo_feed_native", "vfx_feed_native"):
        assert not hasattr(nc, gone), gone


def test_a_hook_setter_returns_the_fn_it_replaced_and_none_disarms_all():
    def a():
        pass

    def b():
        pass
    assert _h.test_set_driver_hook("k2.next", a) is None
    assert _h.test_set_driver_hook("k2.next", b) is a
    assert _h.test_set_driver_hook("k2.drain", a) is None
    _h.test_set_driver_hook(None)
    assert _h.test_set_driver_hook("k2.next", None) is None
    assert _h.test_set_driver_hook("k2.drain", None) is None
    with pytest.raises(ValueError, match="no point named"):
        _h.test_set_driver_hook("k2.nope", a)


def _tracked():
    from engine.core.tracked_instances import TrackedInstances
    return TrackedInstances()


def _noop():
    pass


# Every C writer kernel_drivers.cc adds, and the three drivers: (door, call).
# CPA-53 (T20 slice 20-I1a fix round 1, review X I-2): each refuses off the
# main thread FIRST, naming its door, before any write.
_DT = 1.0 / 60.0
OFF_MAIN = [
    ("combat_k2_phasers", lambda: _h.combat_k2_phasers([], _DT, None)),
    ("combat_k0_weapons", lambda: _h.combat_k0_weapons([], _DT)),
    ("combat_tractor_force", lambda: _h.combat_tractor_force([], _DT)),
    ("combat_iids_table", lambda: _h.combat_iids_table(_tracked())),
    ("combat_iids_stage", lambda: _h.combat_iids_stage(0, _tracked())),
    ("combat_iids_commit", lambda: _h.combat_iids_commit(0)),
    ("combat_iids_unsend", lambda: _h.combat_iids_unsend(0)),
    ("combat_iids_forget", lambda: _h.combat_iids_forget()),
    ("combat_k2_present_forget", lambda: _h.combat_k2_present_forget()),
    ("test_set_driver_hook", lambda: _h.test_set_driver_hook("k2.next", None)),
    ("test_k2_session_pin", lambda: _h.test_k2_session_pin(object())),
    ("test_iids_state", lambda: _h.test_iids_state(
        set={"cache_version": 9, "k2_sent": None, "k3_sent": None,
             "beam_sent": None})),
    ("test_k2_context", lambda: _h.test_k2_context([], _tracked(), None)),
    # The render feeds and their tallies (render_feeds.h; T20 slice 20-I1b).
    ("combat_beam_feed_frame", lambda: _h.combat_beam_feed_frame([], None)),
    ("combat_beam_feed_reset_counts",
     lambda: _h.combat_beam_feed_reset_counts()),
    ("combat_torpedo_feed_frame",
     lambda: _h.combat_torpedo_feed_frame(None, {}, None)),
    ("combat_torpedo_feed_reset_counts",
     lambda: _h.combat_torpedo_feed_reset_counts()),
    ("combat_vfx_feed_frame", lambda: _h.combat_vfx_feed_frame()),
    ("combat_vfx_feed_reset_counts",
     lambda: _h.combat_vfx_feed_reset_counts()),
    # The four raw feed bindings the frame entries call (T20 slice 20-Xa P4;
    # 20-I1b review X M-4, the CPA-53 sweep): each refuses before it reads
    # its arguments (ships that are no list, a ctx missing every key), and
    # the torpedo feed's held lights stay held (_armed_torpedo_lights).
    ("combat_beam_feed", lambda: _h.combat_beam_feed(object(), {})),
    ("combat_torpedo_feed", lambda: _h.combat_torpedo_feed({})),
    ("set_dynamic_lights_budgeted",
     lambda: _h.set_dynamic_lights_budgeted([], (1, 1, 1, 1))),
    ("vfx_feed", lambda: _h.vfx_feed({})),
    ("vfx_take_explosion_skips", lambda: _h.vfx_take_explosion_skips()),
    # THE LAUNCH CACHE's doors and its TEST-ONLY setter (launch_cache.h;
    # T20 slice 20-I2a).
    ("launch_push_pulse", lambda: _h.launch_push_pulse(object())),
    ("launch_push_ammo", lambda: _h.launch_push_ammo(object())),
    ("launch_push_slot0", lambda: _h.launch_push_slot0(object())),
    ("launch_mark_stale", lambda: _h.launch_mark_stale()),
    ("launch_refresh_stale", lambda: _h.launch_refresh_stale()),
    ("launch_refresh_stale_launches",
     lambda: _h.launch_refresh_stale_launches()),
    ("launch_close_window", lambda: _h.launch_close_window()),
    ("launch_cache_clear", lambda: _h.launch_cache_clear()),
    ("test_launch_cache", lambda: _h.test_launch_cache(set=_launch_state(
        False))),
    # THE STEP STATE's doors (step_drivers.h; T20 slice 20-I2b).
    ("combat_tick_ships", lambda: _h.combat_tick_ships()),
    ("combat_take_step_scan", lambda: _h.combat_take_step_scan()),
    ("combat_clear_step", lambda: _h.combat_clear_step()),
    ("combat_step_drivers_reset", lambda: _h.combat_step_drivers_reset()),
    # The K3 and K4 drivers and K4's marks (step_drivers.h; T20 slice
    # 20-I2b).
    ("combat_k3_run", lambda: _h.combat_k3_run(_DT, [], None)),
    ("combat_k4_update", lambda: _h.combat_k4_update(None, [])),
    ("combat_k4_clear_marks", lambda: _h.combat_k4_clear_marks()),
    ("combat_k4_forget_marks", lambda: _h.combat_k4_forget_marks()),
    ("test_k4_mark", lambda: _h.test_k4_mark([])),
    ("test_k4_player_frame",
     lambda: _h.test_k4_player_frame(_unscanned_player.player)),
    # THE PART STATE (part_slots.h; T20 slice 20-I3a): its writers.
    ("bump_part_gen", lambda: _h.part_bump_gen()),
    ("part_forget", lambda: _h.part_forget()),
    ("part_forget", lambda: _h.part_forget(_armed_parts.h)),
    ("part_forget_rows", lambda: _h.part_forget_rows()),
    ("part_leaf_written", lambda: _h.part_leaf_written(_armed_parts.ship)),
    ("test_part_state", lambda: _h.test_part_state(clear_resolved=True)),
    # (commit C3: the sweep.)
    ("resolve_stale_part_slots",
     lambda: _h.part_resolve_stale([_armed_parts.ship])),
    # (C2: the pose table, the resolution, the mount order, the after-step.)
    ("push_posed_parts", lambda: _h.part_push_posed(_armed_parts.ship)),
    ("part_push_pose_table",
     lambda: _h.part_push_pose_table(_armed_parts.ship, _armed_parts.h, 0)),
    ("test_push_pose_table",
     lambda: _h.test_push_pose_table(_armed_parts.ship, _armed_parts.h, 0, ("y",))),
    ("resolve_part_slots", lambda: _h.part_resolve(_armed_parts.ship)),
    ("push_mount_order", lambda: _h.part_push_mount_order(_armed_parts.ship)),
    ("part_after_step",
     lambda: _h.part_after_step(_armed_parts.ship, _armed_parts.h, True)),
    # THE SET FRAMES AND THE PROFILE TABLE (set_frames.h; T20 slice
    # 20-I3b): the re-push and the tables' clear. (push_set_frame itself is
    # QUEUED off the main thread, not refused -- Ruling CPA-82 --
    # tests/unit/test_stage3e_offmain.py.)
    ("repush_set_frames", lambda: _h.set_frames_repush()),
    ("set_frames_forget", lambda: _h.set_frames_forget()),
    # THE GLOBALS TABLE (mirror_globals.h; T20 slice 20-I3b commit C5).
    ("push_globals", lambda: _h.globals_push()),
    # The player and the severed names (T20 slice 20-I3b commit C6).
    ("push_player", lambda: _h.player_push()),
    ("push_art_detached", lambda: _h.part_push_art_detached(_armed_parts.ship)),
    # THE DRAIN's clear and its bound's TEST-ONLY setter (combat_drain.h;
    # T20 slice 20-F2). (The drain itself is no refusal: off the main thread
    # it returns, nothing run -- tests/unit/test_combat_drain_native.py.)
    ("combat_discard_pending_rows", lambda: _h.combat_discard_pending_rows()),
    ("test_set_pending_frees_warn", lambda: _h.test_set_pending_frees_warn(0)),
    # THE CLASS FACTS (class_facts.h; T20 slice 20-G5a): the row write and
    # the memo's clear.
    ("class_facts_write",
     lambda: _h.class_facts_write(_armed_facts.sub, _h.handle_of(_armed_facts.sub))),
    ("class_facts_forget", lambda: _h.class_facts_forget()),
    # (T20 slice 20-G5a commit C2) the row iid's family setter, and the
    # TEST-ONLY flight store.
    ("object_set_iid", lambda: _h.object_set_iid(_armed_facts.ship, 5)),
    ("test_travel_store_flight",
     lambda: _h.test_travel_store_flight(_armed_facts.ship, None)),
    # (T20 slice 20-G5b) the Set rows' TEST-ONLY family put, and the SDK
    # fire routes' latch clear.
    ("test_set_row_put",
     lambda: _h.test_set_row_put(_armed_profiles.set, set_in_manager=7)),
    ("combat_k1_clear_depleted",
     lambda: _h.combat_k1_clear_depleted(_h.handle_of(_armed_facts.bank))),
    # (Task 5 slice 5H: the twin in test_sub_members_refusals.py, folded in
    # now that its refusal has the one shape) the subsystem record's
    # TEST-ONLY raw writer, its door the record's <Type>.<method>: the
    # armed latch (_facts_read) would read False.
    ("PhaserBank.subsystem_set_members",
     lambda: _h.subsystem_set_members(_armed_facts.bank, _depleted=False)),
    # (T20 slice 20-J) the collision step's refusal counters' reset, and
    # THE OFF-MAIN QUEUE's TEST-ONLY apply observer.
    ("combat_coll_reset_refusals", lambda: _h.combat_coll_reset_refusals()),
    ("offmain_set_apply_observer",
     lambda: _h.offmain_set_apply_observer(None)),
    # (T20 slice 20-Z) THE LIVE FLAG's setter (row_register.h) and THE ONCE
    # TABLE's clear (dev_log.h): each refuses before it writes.
    ("combat_live_write", lambda: _h.combat_live_write(False)),
    ("combat_log_once_clear", lambda: _h.combat_log_once_clear()),
    # (T20 slice 20-Z) THE K1 COMPUTE STACK's reset (kernel_session.h).
    ("combat_compute_forget", lambda: _h.combat_compute_forget()),
    # (T20 slice 20-Z fix round 1, review X I-1) the K1 compute stack's
    # TEST-ONLY driver, the two TEST-ONLY observers and the driver-side
    # no-fire counter.
    ("test_k1_compute", lambda: _h.test_k1_compute(True, (5.0, 3))),
    ("log_once_set_observer", lambda: _h.log_once_set_observer(None)),
    ("register_set_push_observer",
     lambda: _h.register_set_push_observer(None)),
    ("combat_k1_no_fire", lambda: _h.combat_k1_no_fire("no_row", "door")),
    # (T20 slice 20-Z2 A3) THE WALK COUNTS' reset (collision_stops.h).
    ("collisions_reset_counts", lambda: _h.collisions_reset_counts()),
    # (T20 slice 20-Z2 B2) THE KEYLESS REFUSALS' writer and reset
    # (collision_doors.h).
    ("coll_refuse_keyless",
     lambda: _h.coll_refuse_keyless(object(), "door")),
    ("coll_reset_keyless", lambda: _h.coll_reset_keyless()),
    # (T20 slice 20-Z2 fix round 1, Ruling T20-41) THE SDK ROUTES
    # (k1_sdk_routes.h): each refuses before the kernel counts anything.
    ("combat_k1_sdk_fire",
     lambda: _h.combat_k1_sdk_fire(_armed_facts.bank, None, None)),
    ("combat_k1_sdk_can_fire",
     lambda: _h.combat_k1_sdk_can_fire(_armed_facts.bank)),
    ("combat_k1_sdk_dumb_fire",
     lambda: _h.combat_k1_sdk_dumb_fire(_armed_facts.bank)),
    # (Final review I1, CPA-53) the internal writers the whole-branch review
    # found running off the main thread: each refuses before it writes, its
    # write armed below (_armed_writers) so one would show.
    ("combat_clear", lambda: _h.combat_clear()),
    ("combat_rows_clear", lambda: _h.combat_rows_clear()),
    ("combat_row_forget",
     lambda: _h.combat_row_forget(_h.handle_of(_armed_facts.ship))),
    ("combat_push_part_gen",
     lambda: _h.combat_push_part_gen(_h.combat_part_gen() + 1000)),
    ("set_index_set_handle",
     lambda: _h.set_index_set_handle(_unscanned_player.player, -1)),
    ("set_index_clear_handles", lambda: _h.set_index_clear_handles()),
    ("proximity_table_clear", lambda: _h.proximity_table_clear()),
    ("transform_offmain_clear", lambda: _h.transform_offmain_clear()),
    ("frame_view_set", lambda: _h.frame_view_set(_armed_profiles.set)),
    ("ship_refresh_refs", lambda: _h.ship_refresh_refs(_armed_facts.ship)),
    ("subsystem_refresh_refs",
     lambda: _h.subsystem_refresh_refs(_armed_facts.sub)),
    ("sensor_kernel_occ_begin_tick",
     lambda: _h.sensor_kernel_occ_begin_tick(99.0)),
    ("sensor_kernel_occ_reset", lambda: _h.sensor_kernel_occ_reset()),
    ("sensor_kernel_latch_reset", lambda: _h.sensor_kernel_latch_reset()),
    ("combat_k1_session_system",
     lambda: _h.combat_k1_session_system(object(), _DT)),
    ("combat_site_compute_taken",
     lambda: _h.combat_site_compute_taken(_h.TIMER_TRACTORS)),
    ("fire_fallback_reset", lambda: _h.fire_fallback_reset()),
    ("tickq_drain", lambda: _h.tickq_drain()),
    # (Final review m2) the bindings that run a released compute, or open
    # the session one runs: tests' seams and the environment stages.
    ("combat_k0_next", lambda: _h.combat_k0_next()),
    ("combat_k1_next", lambda: _h.combat_k1_next()),
    ("combat_k2_next", lambda: _h.combat_k2_next()),
    ("combat_k3_begin",
     lambda: _h.combat_k3_begin(_DT, (0.0, 0.0), False, {"n_active": 0})),
    ("combat_k3_next", lambda: _h.combat_k3_next()),
    ("combat_k3_apply_hits", lambda: _h.combat_k3_apply_hits({})),
    ("combat_k4_eligible", lambda: _h.combat_k4_eligible(-1, 0, 0.0, 0.0)),
    ("combat_tractor_force_step",
     lambda: _h.combat_tractor_force_step([], _DT)),
    ("combat_coll_begin",
     lambda: _h.combat_coll_begin(_DT, False, False, -1)),
    ("combat_coll_next", lambda: _h.combat_coll_next()),
    ("collisions_run", lambda: _h.collisions_run(_DT, {}, [])),
    ("combat_motion_step", lambda: _h.combat_motion_step(lambda: -1, _DT)),
    ("combat_motion_step_rows",
     lambda: _h.combat_motion_step_rows([], -1, _DT, 0, False)),
    ("combat_rock_drift_step", lambda: _h.combat_rock_drift_step(_DT, 0)),
    ("combat_defensive_cloak_step",
     lambda: _h.combat_defensive_cloak_step(_DT, False)),
    ("combat_warp_states_step", lambda: _h.combat_warp_states_step(_DT)),
    ("combat_subsys_run", lambda: _h.combat_subsys_run([], _DT, None)),
    ("combat_nebula_step",
     lambda: _h.combat_nebula_step(_armed_profiles.set, _DT)),
    ("combat_radiation_step",
     lambda: _h.combat_radiation_step(_armed_profiles.set, _DT, 1.0)),
    ("proximity_pass", lambda: _h.proximity_pass()),
    # (Ruling T20-48, the fix wave's re-review I-1 / I-2) the incoming-
    # torpedo table's writers (the released K3 walk writes it) and the K1
    # session's run (a released compute): the armed scan row and the open
    # K1 session below show a write.
    ("torpedo_scan_add",
     lambda: _h.torpedo_scan_add(_ARMED_TORP + 1, 0, 0, 0.0, 0.0, 0.0,
                                 False, 0, 0)),
    ("torpedo_scan_remove", lambda: _h.torpedo_scan_remove(_ARMED_TORP)),
    ("torpedo_scan_set_velocity",
     lambda: _h.torpedo_scan_set_velocity(_ARMED_TORP, 7.0, 8.0, 9.0)),
    ("torpedo_scan_set_source",
     lambda: _h.torpedo_scan_set_source(_ARMED_TORP, True, 99)),
    ("torpedo_scan_set_group",
     lambda: _h.torpedo_scan_set_group(_ARMED_TORP, 98)),
    ("torpedo_scan_clear", lambda: _h.torpedo_scan_clear()),
    ("combat_k1_session_run", lambda: _h.combat_k1_session_run(0.0)),
    # (The hygiene phase's slice 1.1, CPA-53) THE GAME RNG's doors
    # (game_rng.h; GetRandomNumber and SetRandomSeed are App.py's): the
    # armed stream (_armed_writers) shows a draw, a seed or a restore.
    ("rng_get_random_number", lambda: _h.rng_get_random_number(10)),
    ("rng_seed", lambda: _h.rng_seed(7)),
    ("rng_setstate", lambda: _h.rng_setstate(_armed_writers.rng_other)),
    ("rng_randrange", lambda: _h.rng_randrange(10)),
    ("rng_uniform", lambda: _h.rng_uniform(0.0, 1.0)),
    ("rng_gauss", lambda: _h.rng_gauss(0.0, 1.0)),
    ("rng_choice_index", lambda: _h.rng_choice_index(10)),
    # (Slice 1.1) P's reseed (presentation_rng.h): P armed off its seed.
    ("presrng_reset", lambda: _h.presrng_reset()),
    # (Slice 1.1) THE KERNEL SESSIONS' doors: a begin would open (K0, K2)
    # or push (K1) a session; an end or abandon would close the one
    # _SESSION_ARMS opens and runs to DONE (K1's: the armed pump session);
    # the tractor door's first write is the armed tractor's intent.
    ("combat_k0_begin", lambda: _h.combat_k0_begin([], _DT, 0.0)),
    ("combat_k0_end", lambda: _h.combat_k0_end()),
    ("combat_k0_abandon", lambda: _h.combat_k0_abandon()),
    ("combat_k1_begin_pump",
     lambda: _h.combat_k1_begin_pump([], 0.0, 0.0, False, 0.0)),
    ("combat_k1_begin_system",
     lambda: _h.combat_k1_begin_system(-1, 0.0, 0.0, False, 0.0)),
    ("combat_k1_begin_tractor",
     lambda: _h.combat_k1_begin_tractor(-1, -1, None, 0.0, False, 0.0)),
    ("combat_k1_begin_dumb",
     lambda: _h.combat_k1_begin_dumb(-1, 0.0, False, 0.0)),
    ("combat_k1_begin_fire",
     lambda: _h.combat_k1_begin_fire(-1, -1, None, None, 0.0, False, 0.0)),
    ("combat_k1_end", lambda: _h.combat_k1_end()),
    ("combat_k1_abandon", lambda: _h.combat_k1_abandon()),
    ("combat_k1_session_tractor",
     lambda: _h.combat_k1_session_tractor(_armed_facts.tractor,
                                          _armed_facts.ship, None)),
    ("combat_k2_begin",
     lambda: _h.combat_k2_begin([], _DT, 0.0, False, 0.0, {"trace": False})),
    ("combat_k2_end", lambda: _h.combat_k2_end()),
    ("combat_k2_abandon", lambda: _h.combat_k2_abandon()),
    ("combat_k2_drain", lambda: _h.combat_k2_drain()),
    ("combat_k2_take_hits", lambda: _h.combat_k2_take_hits()),
    ("combat_k3_end", lambda: _h.combat_k3_end()),
    ("combat_k3_abandon", lambda: _h.combat_k3_abandon()),
    # (The hygiene phase's slice 1.2, CPA-53) THE COLLISION STORE's writers
    # (the armed key's state and pieces) and the held roster (none held:
    # the roster door would hold one). Not armed, so held by the
    # source-order guard (test_native_k1_holds_gil.py) and the door-named
    # refusal alone: the frame skips' reset and the step's end.
    ("combat_coll_set_overlay",
     lambda: _h.combat_coll_set_overlay(0, _ARMED_COLL, False, 0.0, 0.0, 0.0)),
    ("combat_coll_add_overlay",
     lambda: _h.combat_coll_add_overlay(0, _ARMED_COLL, 1.0, 1.0, 1.0)),
    ("combat_coll_set_on", lambda: _h.combat_coll_set_on(0, _ARMED_COLL, True)),
    ("combat_coll_set_disabled",
     lambda: _h.combat_coll_set_disabled(0, _ARMED_COLL, [])),
    ("combat_coll_forget", lambda: _h.combat_coll_forget(0, _ARMED_COLL)),
    ("combat_coll_clear", lambda: _h.combat_coll_clear()),
    ("combat_coll_set_pieces",
     lambda: _h.combat_coll_set_pieces(_ARMED_COLL, [], False)),
    ("combat_coll_reset_frame_skips",
     lambda: _h.combat_coll_reset_frame_skips()),
    ("combat_coll_roster", lambda: _h.combat_coll_roster()),
    ("combat_coll_end", lambda: _h.combat_coll_end()),
    # (Slice 1.2) the compute timers' take (the armed tractor timer's one
    # call), and the fast damage entries (the armed subsystem's condition
    # and max).
    ("combat_compute_take",
     lambda: _h.combat_compute_take(_h.TIMER_TRACTORS)),
    ("combat_dmg_set_condition",
     lambda: _h.combat_dmg_set_condition(
         _armed_facts.sub, 0.5, None, _armed_facts.ship, nc._dmg_context())),
    ("combat_dmg_damage_system",
     lambda: _h.combat_dmg_damage_system(
         _armed_facts.ship, _armed_facts.sub, 0.25, None, nc._dmg_context(),
         _ship_subsystem())),
    ("combat_dmg_set_max_condition",
     lambda: _h.combat_dmg_set_max_condition(_armed_facts.sub, 2.0,
                                             nc._dmg_context())),
    # (Slice 1.2) THE EFFECT QUEUE (one armed entry).
    ("combat_effect_post",
     lambda: _h.combat_effect_post(_fire_sound(), object())),
    ("combat_effect_post_native",
     lambda: _h.combat_effect_post_native(_fire_sound(), object())),
    ("combat_effect_post_typed",
     lambda: _h.combat_effect_post_typed(_fire_sound(), "H", object())),
    ("combat_effect_take", lambda: _h.combat_effect_take()),
    ("combat_effect_clear", lambda: _h.combat_effect_clear()),
    # (Slice 1.2) THE COUNTER RESETS: K0-K4's counts (_RESET_ARMS counts
    # one run of the door's kernel; K1's are the test's armed no-fire and
    # logged counts). Not armed (the source-order guard): the stages'
    # counts.
    ("combat_k0_reset_counts", lambda: _h.combat_k0_reset_counts()),
    ("combat_k1_reset_counts", lambda: _h.combat_k1_reset_counts()),
    ("combat_k2_reset_counts", lambda: _h.combat_k2_reset_counts()),
    ("combat_k3_reset_counts", lambda: _h.combat_k3_reset_counts()),
    ("combat_k4_reset_counts", lambda: _h.combat_k4_reset_counts()),
    ("combat_field_reset_counts", lambda: _h.combat_field_reset_counts()),
    ("combat_sensor_reset_skip_counts",
     lambda: _h.combat_sensor_reset_skip_counts()),
    ("combat_step_reset_counts", lambda: _h.combat_step_reset_counts()),
    ("combat_subsys_skip_counts_reset",
     lambda: _h.combat_subsys_skip_counts_reset()),
    # (Slice 1.2) K2's presentation constants (k2_present.cc; not armed:
    # the source-order guard).
    ("combat_k2_present_constants",
     lambda: _h.combat_k2_present_constants(0.0, 0.0, (0.0, 0.0, 0.0), 1)),
    # (Slice 1.2) THE PUBLISHED POSES (armed: tick 77, the window open).
    ("combat_motion_publish", lambda: _h.combat_motion_publish(None, 0)),
    ("combat_motion_published_clear",
     lambda: _h.combat_motion_published_clear()),
    ("combat_motion_published_close",
     lambda: _h.combat_motion_published_close()),
    # (Slice 1.2) THE MIRROR's registration (the epoch) and row table (the
    # armed row: live, no object); the subsystem stage's roster cursor (not
    # armed: the source-order guard).
    ("combat_register", lambda: _h.combat_register(nc._kind("Object"))),
    ("combat_unregister", lambda: _h.combat_unregister(_armed_writers.row)),
    ("combat_row_bind",
     lambda: _h.combat_row_bind(_armed_writers.row, _armed_writers.bind_obj)),
    ("combat_subsys_roster", lambda: _h.combat_subsys_roster(0)),
    # (Slice 1.2) THE TORPEDO TABLE (one armed row; its visual not armed:
    # the source-order guard).
    ("combat_torp_add",
     lambda: _h.combat_torp_add(*_h.native_xform_of(_armed_parts.ship)[:2])),
    ("combat_torp_drop", lambda: _h.combat_torp_drop(_armed_writers.torp)),
    ("combat_torp_clear", lambda: _h.combat_torp_clear()),
    ("combat_torp_reorder", lambda: _h.combat_torp_reorder([])),
    ("combat_torp_set_visual",
     lambda: _h.combat_torp_set_visual(_armed_writers.torp, None)),
    # (Slice 1.2) THE FIRESCRIPT SYNC (not armed: the source-order guard).
    ("fire_sync_target_subsystem",
     lambda: _h.fire_sync_target_subsystem(None)),
    # (Slice 1.2) THE SENSOR KERNEL: the armed latch, and the queries a
    # can_detect or a blocked counts.
    ("sensor_kernel_set_latched",
     lambda: _h.sensor_kernel_set_latched(*_armed_writers.latch, False)),
    ("sensor_kernel_latch_restore",
     lambda: _h.sensor_kernel_latch_restore(_armed_writers.latch[1], [])),
    ("sensor_kernel_can_detect",
     lambda: _h.sensor_kernel_can_detect(*_armed_writers.latch, 12.5, True)),
    ("sensor_kernel_occ_blocked",
     lambda: _h.sensor_kernel_occ_blocked(*_armed_writers.latch, 12.5)),
    # (Slice 1.2) THE SET INDEX (the unscanned player's set, tracked; a
    # contact write moves the epoch).
    ("set_index_forget_set",
     lambda: _h.set_index_forget_set(_unscanned_player.set)),
    ("set_index_reset", lambda: _h.set_index_reset()),
    ("set_index_set_delete_me",
     lambda: _h.set_index_set_delete_me(_unscanned_player.player, True)),
    ("set_index_write_contacts",
     lambda: _h.set_index_write_contacts(_unscanned_player.set)),
    # (Slice 1.3, Ruling H-4) THE STEP MEMO's native clear: the armed mount
    # answer (the clear would drop it).
    ("combat_memo_clear", lambda: _h.combat_memo_clear()),
]


def _k0_done():
    _h.combat_k0_begin([], _DT, 0.0)
    assert _h.combat_k0_next()[0] == _h.combat_k0_kinds()["DONE"]


def _k2_done():
    _h.combat_k2_begin([], _DT, 0.0, False, 0.0, {"trace": False})
    assert _h.combat_k2_next()[0] == _h.combat_k2_kinds()["DONE"]


def _k3_done():
    _h.combat_k3_begin(_DT, (0.0, 0.0), False, {"n_active": 0})
    assert _h.combat_k3_next()[0] == _h.combat_k3_kinds()["DONE"]


# (Slice 1.1) door -> the session it closes, opened and run to DONE on the
# main thread by _armed_writers (an end refuses a session not DONE).
_SESSION_ARMS = {
    "combat_k0_end": _k0_done, "combat_k0_abandon": _k0_done,
    "combat_k1_end": lambda: _h.combat_k1_next(),
    "combat_k2_end": _k2_done, "combat_k2_abandon": _k2_done,
    "combat_k2_drain": _k2_done,
    "combat_k3_end": _k3_done, "combat_k3_abandon": _k3_done,
}

# (Slice 1.2) door -> its kernel run once, on the main thread, by
# _armed_writers: the counts the reset door zeroes (the session closed).
_RESET_ARMS = {
    "combat_k0_reset_counts": lambda: (_k0_done(), _h.combat_k0_abandon()),
    "combat_k2_reset_counts": lambda: (_k2_done(), _h.combat_k2_abandon()),
    "combat_k3_reset_counts": lambda: (_k3_done(), _h.combat_k3_abandon()),
    "combat_k4_reset_counts":
        lambda: _h.combat_k4_eligible(-1, 0, 0.0, 0.0),
}

# The armed incoming-torpedo row's id (_armed_writers), its source and group.
_ARMED_TORP, _ARMED_TORP_SOURCE, _ARMED_TORP_GROUP = 770001, 41, 42
# (Slice 1.2) the collision store's armed key: an Object key no row has.
_ARMED_COLL = 9000001


def _fire_sound():
    return _h.combat_effect_kinds()["FIRE_SOUND"]


def _ship_subsystem():
    from engine.appc.subsystems import ShipSubsystem
    return ShipSubsystem


def _armed_writers(door=None):
    """The final review I1 writers' state armed so each door's write would
    show (CPA-53; the brief's armed, distinct pre-values): a row-less
    system's session counted (fire_native_counts' system_session: the
    session door's first write, fire_fallback_reset's zero), a held
    proximity table (the clear drops it: None), one queued off-main
    transform write (the clear applies or drops it), a queued group (the
    drain delivers it), the occlusion tick time (the begin and the reset
    move it), a sensor latch (the reset drops it), the viewed set -1 (its
    door would push a Set row's handle), the tractor compute timer at one
    call (the site take zeroes it; a tractor step would count another),
    an open K1 session (the mirror clear's first write empties the
    sessions; combat_k1_next would step it). Returns the readback.

    (The hygiene phase, Ruling H-7) Each armed value is asserted against
    what it was just before the arming, never against a global zero or an
    empty table: an earlier test may leave entries in the process-wide
    tables (a mission's pending deletes in the set index, say). The door's
    write still shows: the test compares the whole readback after the door
    with this one."""
    from engine.appc.objects import ObjectGroup
    # What the process-wide tables held before the arming.
    pre = {"pending_xform": _h.transform_offmain_pending(),
           "k1_depth": _h.combat_k1_depth(),
           "groups": list(_h.tickq_snapshot("groups")),
           "torps": list(_h.combat_torp_handles()),
           "delete_me": _h.set_index_delete_me_pending()}
    _armed_writers.group = ObjectGroup()      # released at the test's end
    _h.tickq_post_group(_armed_writers.group)
    _h.proximity_pass()
    assert _h.proximity_table_rows() is not None
    xf = _h.native_xform_of(_armed_parts.ship)
    with pytest.MonkeyPatch.context() as mp:   # queued, not written
        main_thread.off_main(mp)
        _h.transform_set_position(xf[0], xf[1], 1.0, 2.0, 3.0)
    _h.sensor_kernel_occ_begin_tick(12.5)
    a, b = _h.handle_of(_armed_facts.ship), _h.handle_of(_armed_marks.ship)
    _armed_writers.latch = (a, b)
    _h.sensor_kernel_set_latched(a, b, True)
    _h.frame_view_set(None)
    _h.combat_compute_take(_h.TIMER_TRACTORS)  # drained: one call below
    _h.combat_tractor_force_step([], _DT)
    _h.combat_k1_begin_pump([], 0.0, 0.0, False, 0.0)
    # (Ruling T20-48) one incoming-torpedo row on the armed ship's slot,
    # moving (1, 2, 3), its source and group armed: incoming() at its own
    # position, matching both, answers it; every scan writer would change
    # the size, the velocity or that answer.
    _h.torpedo_scan_add(_ARMED_TORP, xf[0], xf[1], 1.0, 2.0, 3.0, True,
                        _ARMED_TORP_SOURCE, _ARMED_TORP_GROUP)
    # (Slice 1.1) THE GAME RNG seeded and drawn once: no seed's state (7's
    # included) and not `rng_other`, the snapshot before the draw, which
    # the restore door would put back; every draw moves it.
    _armed_writers.rng_saved = _h.rng_state()  # _rng_restored puts it back
    _h.rng_seed(4242)
    _armed_writers.rng_other = _h.rng_state()
    _h.rng_randrange(10)
    # P drawn once: no reseed leaves it there (conftest reseeds it per test).
    _h.presrng_reset()
    _armed_writers.presrng_seeded = _h.presrng_state()
    _h.presrng_rand(10)
    # (Slice 1.2) the counts the door would zero, before its own session.
    _RESET_ARMS.get(door, lambda: None)()
    # (Slice 1.1) the door's own session.
    _SESSION_ARMS.get(door, lambda: None)()
    # (Slice 1.2) THE COLLISION STORE: a state and pieces under the armed
    # key (each writer changes or drops one); no roster held (the roster
    # door would hold one).
    _h.combat_coll_set_overlay(0, _ARMED_COLL, True, 1.0, 2.0, 3.0)
    _h.combat_coll_set_on(0, _ARMED_COLL, False)
    _h.combat_coll_set_disabled(0, _ARMED_COLL, [5, 6])
    _h.combat_coll_set_pieces(_ARMED_COLL, [(0.0, 0.0, 0.0, 1.0, -1)], True)
    # THE EFFECT QUEUE: one entry (a post adds one, a take or clear drops it).
    _armed_writers.effect_obj = object()
    _h.combat_effect_post(_fire_sound(), _armed_writers.effect_obj)
    # THE PUBLISHED POSES: tick 77, the window open (a publish retags it, the
    # clear and the close close it).
    _h.combat_motion_publish([_h.handle_of(_armed_facts.ship)], 77)
    # THE MIRROR: a live row with no object (the unregister frees it, the
    # bind gives it `bind_obj`).
    _armed_writers.row = _h.combat_register(nc._kind("Object"))
    from engine.appc.objects import ObjectGroup
    _armed_writers.bind_obj = ObjectGroup()
    # THE TORPEDO TABLE: one row (an add appends one; a drop, a clear or an
    # empty reorder drops it).
    _armed_writers.torp = _h.combat_torp_add(*xf[:2])
    # (Slice 1.3) THE STEP MEMO: one mount answer (combat_memo_clear's write
    # empties it).
    _h.combat_test_subsystem_world_position(
        _h.handle_of(_armed_facts.bank), -1, True)
    got = _writers_read()
    assert got["presrng"] != _armed_writers.presrng_seeded
    assert got["tractor"] == (False, 0)
    assert got["k0_open"] is (door in ("combat_k0_end", "combat_k0_abandon"))
    assert got["k2_open"] is (door in ("combat_k2_end", "combat_k2_abandon",
                                       "combat_k2_drain"))
    assert got["k3_open"] is (door in ("combat_k3_end", "combat_k3_abandon"))
    assert got["rng"] != _armed_writers.rng_other
    assert got["torp"][1] == (1.0, 2.0, 3.0)
    assert _ARMED_TORP in got["torp"][2]
    assert got["pending_xform"] == pre["pending_xform"] + 1
    assert got["k1_depth"] == pre["k1_depth"] + 1
    assert got["groups"] == pre["groups"] + [_armed_writers.group]
    assert got["occ"]["tick_time"] == 12.5 and got["latch"] == [a]
    assert got["view"] == -1 and got["fire"]["system_session"] >= 1
    assert got["coll"] == ((True, 1.0, 2.0, 3.0, False, (5, 6)),
                           [(0.0, 0.0, 0.0, 1.0, -1)])
    assert got["coll_roster"] is None
    assert got["effects"] >= 1
    assert got["published"] == (77, 1, True)
    assert got["row"] == (True, None)
    assert got["torps"] == pre["torps"] + [_armed_writers.torp]
    assert got["dmg"] == (1.0, 1.0)
    assert got["set_index"][0]["sets"] >= 1 and got["set_index"][1]
    assert got["set_index"][2] == pre["delete_me"]   # nothing armed adds one
    assert got["mount_memo"] >= 1
    return got


def _row_read():
    """The armed row: (live, its object)."""
    try:
        _h.combat_dump(_armed_writers.row)
    except ValueError:
        return False, _h.combat_row_object(_armed_writers.row)
    return True, _h.combat_row_object(_armed_writers.row)


def _writers_read():
    """The I1 writers' readback (no compute timer: a take zeroes it)."""
    return {"pending_xform": _h.transform_offmain_pending(),
            "groups": _h.tickq_snapshot("groups"),
            "prox": _h.proximity_table_rows(),
            "occ": _h.sensor_occ_state(),
            "latch": _h.sensor_kernel_latch_snapshot(_armed_writers.latch[1]),
            "view": _h.frame_view_handle(),
            "fire": _h.fire_native_counts(),
            "fallbacks": _h.fire_fallback_counts(),
            "k1_depth": _h.combat_k1_depth(),
            "k1_counts": _h.combat_k1_counts(),
            "k3_open": _h.combat_k3_open(),
            "epoch": _h.combat_epoch(),
            "part_gen": _h.combat_part_gen(),
            "handles": _h.set_index_handles(_unscanned_player.set),
            "torp": _torp_read(),
            "rng": _h.rng_state(),
            "presrng": _h.presrng_state(),
            "k0_open": _h.combat_k0_open(),
            "k2_open": _h.combat_k2_open(),
            "tractor": _tractor_read(),
            # (Slice 1.2)
            "coll": (_h.combat_coll_get(0, _ARMED_COLL),
                     _h.combat_test_coll_pieces(_ARMED_COLL)),
            "coll_roster": _h.combat_coll_roster_held(),
            "effects": _h.combat_effect_size(),
            "published": _published_read(),
            "row": _row_read(),
            "torps": _h.combat_torp_handles(),
            "dmg": (_armed_facts.sub.GetCondition(),
                    _armed_facts.sub.GetMaxCondition()),
            "sensor_counts": (_h.sensor_query_counts(), _h.sensor_counts()),
            "set_index": (_h.set_index_tracked(),
                          _h.set_index_handles(_unscanned_player.set),
                          _h.set_index_delete_me_pending()),
            # (Slice 1.3)
            "mount_memo": _h.combat_test_mount_memo_size()}


def _published_read():
    """THE PUBLISHED POSES: (tick, rows, the window open)."""
    tick, rows = _h.combat_motion_published()
    return tick, len(rows), _h.combat_motion_published_open()


def _tractor_read():
    """The armed tractor's engage intent: (_fire_held, its target count)."""
    from tests.helpers import sub_members
    t = _armed_facts.tractor
    return sub_members.get(t, "_fire_held"), t.GetNumTargets()


def _torp_read():
    """The incoming-torpedo table as the armed row shows it: its size, the
    row's velocity, and incoming() at the row's own position for its source
    and group."""
    xf = _h.native_xform_of(_armed_parts.ship)
    at = list(_h.transform_get_position(xf[0], xf[1]))
    return (_h.torpedo_scan_size(), _h.torpedo_scan_velocity(_ARMED_TORP),
            _h.torpedo_scan_incoming(at, [0.0, 0.0, 0.0], 1.0, True,
                                     _ARMED_TORP_SOURCE,
                                     [(_ARMED_TORP_GROUP, 0.0, 0.0, 0.0)]))


def _armed_once_observer(key, message):
    """THE ONCE TABLE's observer as the multi-door test arms it."""


def _armed_push_observer(obj, h):
    """THE PUSH's observer as the multi-door test arms it."""


def _armed_observer(label, owner, landed):
    """THE OFF-MAIN QUEUE's apply observer as the multi-door test arms it."""


def _launch_state(stale):
    """A launch cache state no door leaves as it found it: an entry in each
    cache (a cleared one is empty), and the window as `stale` (the open
    door sets it True, the closing doors False)."""
    return {"tube": {"door.tube": (1, 2.5)},
            "pulse_params": {"door.pulse": (1, 3.0, 8.0)},
            "pulse_modules": {"door.pulse": sys},
            "stale": stale}


class _Owner:
    pass


# THE DRAIN's armed state: the queued record's owner (the queue holds it
# weakly), released at the test's end.
_armed_drain = types.SimpleNamespace(owner=None)


def _armed_facts():
    """THE CLASS FACTS armed so neither door leaves them as it found them: a
    HullSubsystem's row whose object is now a PhaserSystem (the write would
    change every fact the swap moves), and an answer the memo holds (the
    forget would drop it: the next ask decides again). Returns (the row's
    facts, the decisions count after a remembered ask)."""
    from engine.appc.subsystems import HullSubsystem
    from engine.appc.weapon_subsystems import PhaserSystem
    sub = HullSubsystem("Armed facts")
    sub.__class__ = PhaserSystem
    _armed_facts.sub = sub            # released at the test's end
    _h.weapon_kind_of_class(PhaserSystem)
    # (Commit C2) a ship with an iid and a live flight no door may change.
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    _armed_facts.ship = ship          # released at the test's end
    _h.object_set_iid(ship, 41)
    _h.test_travel_store_flight(
        ship, _h.warp_make_heading_flight((0.0, 1.0, 0.0), 0.0, {}))
    # (T20 slice 20-G5b fix round 1, X m-3) a latched weapon the latch
    # clear would unlatch.
    from engine.appc.weapon_subsystems import PhaserBank
    from tests.helpers import sub_members
    bank = PhaserBank("Armed latch")
    sub_members.put(bank, _depleted=True)
    _armed_facts.bank = bank          # released at the test's end
    # (Slice 1.1) a bare tractor system, no intent recorded (the session
    # door's first write records one; _writers_read reads it).
    from engine.appc.weapon_subsystems import TractorBeamSystem
    _armed_facts.tractor = TractorBeamSystem("Armed tractor")
    return _facts_read()


def _facts_read():
    from engine.appc.weapon_subsystems import PhaserSystem
    row = _h.combat_dump(_h.handle_of(_armed_facts.sub))
    _h.weapon_kind_of_class(PhaserSystem)       # remembered: no decision
    ship = _h.combat_dump(_h.handle_of(_armed_facts.ship))
    return ({k: row[k] for k in ("weapon_kind", "dmg_class", "power_kind",
                                 "is_repair_bay", "warp_in_kind")},
            _h.test_class_facts_counts()["decided"],
            ship["obj_iid"], ship["_insystem_warp_transit"],
            "_insystem_warp_flight" in _armed_facts.ship.__dict__,
            _h.combat_dump(_h.handle_of(_armed_facts.bank))["_depleted"])


def _armed_marks():
    """K4's marks set to one live Object row (a ship made for it), so a
    door that clears or rewrites them is seen."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    _armed_marks.ship = ship          # released at the test's end
    _h.test_k4_mark([nc._h.handle_of(ship)])
    return _h.test_k4_marked()


def _armed_parts():
    """THE PART STATE armed so no part door leaves it as it found it: a
    leafed ship (its leaf written: pending, leafed), then stamped at the
    generation, its names recorded, and the generation swept (a sweep's
    end): every writer moves one of them."""
    from engine.appc.ships import ShipClass
    from tests.helpers import art_members
    ship = ShipClass()
    art_members.set_leaf(ship, "birdofprey")
    h = nc._h.handle_of(ship)
    _armed_parts.ship, _armed_parts.h = ship, h   # released at the test's end
    _h.part_resolve_stale([ship])                 # stamped, swept
    _h.test_part_state(set_slot_names={h: ("armed",)}, add_pending=h)
    st = _h.test_part_state()
    assert h in st["pending"] and st["leafed"][h] is ship
    assert st["resolved"][h] == st["gen"] == st["swept"]
    assert st["slot_names"][h] == ("armed",)
    return st


def _armed_profiles():
    """THE PROFILE TABLE armed (set_frames.h): a mapped set, so its
    system's Profile row and set list are there for a door to drop."""
    from engine.appc.sets import SetClass
    from engine.systems import region_hooks
    pset = SetClass()
    pset.SetName("Vesuvi4")
    region_hooks.mark_mapped(pset)
    _armed_profiles.set = pset        # released at the test's end
    got = _profiles_read()
    assert got[0]["Vesuvi"][1] >= 0 and pset in got[1]["Vesuvi"]
    assert got[2] == 0
    return got


def _profiles_read():
    """The profile table, and the armed set's own row (its set_in_manager:
    0, which test_set_row_put's door would write 7; fix round 1, X m-3)."""
    got = _h.test_profiles(True)
    row = _h.combat_dump(_h.handle_of(_armed_profiles.set))
    return (got["profiles"], {k: tuple(v) for k, v in got["sets"].items()},
            row["set_in_manager"])


def _unscanned_player():
    """A ship in a set the held scan never met (outside the set manager,
    its frame its own): test_k4_player_frame on the main thread would add
    that set to the scan's sets."""
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass
    pset = SetClass()
    pset.SetName("OffMainUnscanned")
    ship = ShipClass()
    pset.AddObjectToSet(ship, "OffMainPlayer")
    _unscanned_player.player = ship   # released at the test's end
    _unscanned_player.set = pset
    assert nc._h.handle_of(pset) not in _h.test_step_state()["step"].sets


def _armed_explosion_skip(monkeypatch):
    """THE EXPLOSION TALLY armed (vfx_bindings.h): one blast in a set whose
    row frame is unresolved, built by the raw torpedo feed viewing another
    set, counts one `explosion_frames` skip, so a door that zeroes the
    tally is seen (T20 slice 20-Xa fix round 1; 20-Xa reviews X I-4 / Y I-3
    (a))."""
    import App
    from engine.appc import explosion_lights
    from engine.appc.sets import SetClass
    from tests.helpers.unresolved_frame import unresolve_frame
    view = SetClass()
    view.SetName("ArmedExplosionView")
    App.g_kSetManager.AddSet(view, "ArmedExplosionView")
    lost = SetClass()
    lost.SetName("ArmedExplosionLost")
    App.g_kSetManager.AddSet(lost, "ArmedExplosionLost")
    unresolve_frame(monkeypatch, lost)
    explosion_lights.register_at((1.0, 0.0, 0.0), lost, size_gu=1.0,
                                 life_s=5.0)
    explosion_lights.advance(1.0 / 60.0)
    _h.vfx_take_explosion_skips()
    got = _h.combat_torpedo_feed({
        "view": nc._h.handle_of(view), "origin": (0.0, 0.0, 0.0),
        "brightness": 1.0, "light_radius_scale": 1.0, "light_intensity": 1.0,
        "fade_start": 1.0, "cull": 2.0, "eye": None, "expected_rows": 0})
    assert got[:2] == (0, 0), got


def _armed_torpedo_lights():
    """THE TORPEDO FEED's lights held for the budget (the raw feed run on
    the main thread with a view of no set), so a door that drops the held
    flag is seen."""
    got = _h.combat_torpedo_feed({
        "view": -1, "origin": (0.0, 0.0, 0.0), "brightness": 1.0,
        "light_radius_scale": 1.0, "light_intensity": 1.0,
        "fade_start": 1.0, "cull": 2.0, "eye": None, "expected_rows": 0})
    assert got[:2] == (0, 0), got


def _launch_read():
    got = _h.test_launch_cache()
    return {k: got[k] for k in ("tube", "pulse_params", "pulse_modules",
                                "stale", "resolves", "sites")}


def _feed_counts():
    return (nc.beam_feed_counts(), nc.torpedo_feed_counts(),
            _h.combat_vfx_feed_counts())


def _count_a_skip():
    """One frame of each feed viewing a set with no Set row: each counts
    "view_row" once, so no tally is all zeros."""
    from engine.systems import frames
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(frames, "viewing_set", object)
        assert nc.beam_feed([], None) is True
        assert nc.torpedo_feed(None, {}, None) is True
        assert nc.vfx_feed() is True


_IDS = ["%s-%d" % (d, i) for i, (d, _c) in enumerate(OFF_MAIN)]


@pytest.fixture
def _rng_restored():
    """THE GAME RNG as _armed_writers found it, put back however the test
    ends (conftest does not reseed it per test)."""
    _armed_writers.rng_saved = None
    yield
    if _armed_writers.rng_saved is not None:
        _h.rng_setstate(_armed_writers.rng_saved)
        _armed_writers.rng_saved = None


@pytest.mark.parametrize("door, call", OFF_MAIN, ids=_IDS)
def test_every_writer_and_driver_refuses_off_the_main_thread_first(
        door, call, monkeypatch, _rng_restored):
    """CPA-53: off the main thread each refuses with ITS door's RuntimeError
    before anything is written or run: THE IIDS CACHE and every sent key
    unchanged, the armed hook still armed, the drivers' first call (THE
    DRAIN, C since T20 slice 20-F2: its site counters) never reached, no
    session counted, THE LAUNCH CACHE (its caches, its window, its counts)
    as armed, THE STEP STATE (its scan, its roster read, the native serial)
    as held, THE DRAIN's pending free, queued record and bound as armed."""
    # THE COLLISION REFUSALS armed first (a real refused pair and a frame
    # that left a body out; the reset door would zero both; T20 slice
    # 20-J). Its scene's set is deleted before anything below is armed.
    from tests.helpers import collision_refusal_scene
    collision_refusal_scene.refuse(pair_frames=1, snapshot_frames=1)
    # What the scene (and anything collected meanwhile) left pending is
    # applied now, before THE DRAIN is armed below.
    gc.collect()
    nc.drain()
    refusals = _h.combat_coll_refusals()
    assert refusals == (1, {collision_refusal_scene.DUCK_WHY: 1})
    # THE WALK COUNTS armed by the same scene (its pair-refused frame took
    # every body: a native frame; the reset door would zero it; 20-Z2 A3).
    walk = _h.collisions_counts()
    assert walk["native_frames"] >= 1
    # THE KEYLESS REFUSALS armed: one counted (each door would count again
    # or zero it; 20-Z2 B2).
    _h.coll_refuse_keyless(object(), "armed")
    keyless = _h.coll_keyless_refusals()
    assert keyless >= 1
    # THE APPLY OBSERVER armed (its door would replace it).
    _h.offmain_set_apply_observer(_armed_observer)
    armed = {"cache_version": 3, "k2_sent": 1, "k3_sent": None,
             "beam_sent": 4}
    _h.test_iids_state(set=armed)
    _h.test_set_driver_hook("k2.next", _noop)
    # THE STEP STATE held: a roster read and a scan (every step door would
    # drop, replace or re-take one).
    nc.tick_ships()
    nc.step_scan()
    step = _h.test_step_state()
    sets = list(step["step"].sets)
    _unscanned_player()
    # K4's marks held (a mark no door may clear): a live row of the scene's.
    marked = _armed_marks()
    _count_a_skip()
    feeds = _feed_counts()
    resolved = _h.test_part_resolve_sites()
    _h.test_launch_cache(set=_launch_state(door != "launch_mark_stale"))
    launch = _launch_read()
    # THE PROFILE TABLE armed: a mapped set (its system's Profile row and
    # its set list).
    profiles = _armed_profiles()
    # The mirror's globals armed: one no push leaves as it found it; the
    # player global -1 while the current game's player has an Object row,
    # so push_player's write would show (fix round 1, review Y M-4).
    # (Armed through the engine's own push, T20 slice 20-G5b: the generic
    # combat_set_globals is gone. The push reads the player while the game
    # has none (-1); the player is given after it, unpushed.)
    from engine.appc import weapon_subsystems as ws
    from engine.appc.ships import ShipClass
    from engine.core import game
    game_now = game.Game()
    monkeypatch.setattr(game, "_current_game", game_now)
    monkeypatch.setattr(ws, "PHASER_MAX_RANGE_GU", 98765.0)
    nc.push_globals()
    game_now.__dict__["_player"] = ShipClass()
    globals_ = _h.combat_dump_globals()
    assert globals_["PHASER_MAX_RANGE_GU"] == 98765.0
    assert globals_["player_handle"] == -1
    # THE CLASS FACTS armed (a subsystem's registration bumps the part
    # generation: before the part state).
    facts = _armed_facts()
    assert facts[0]["weapon_kind"] == 0     # the HullSubsystem's, not 1
    assert facts[2:] == (41, 1, True, 1)
    # THE PART STATE armed last (a feed's sweep above would trim it); its
    # ship's severed names armed in its row (no door may rewrite them).
    parts = _armed_parts()
    # (The row's names armed through the engine's own push, T20 slice
    # 20-G5b: the generic combat_set_art_detached is gone.)
    _armed_parts.ship.__dict__["_parts_detached"] = {"stale"}
    _h.part_push_art_detached(_armed_parts.ship)
    _armed_parts.ship.__dict__["_parts_detached"] = {"armed wing"}
    assert _h.combat_dump(_armed_parts.h)["art_detached"] == ["stale"]
    parts = _h.test_part_state()            # the arming push counted
    # THE DRAIN armed (combat_drain.h): a pending free and a queued record
    # (the discard would drop both), and the bound at 1000 (the setter's
    # door writes 0, which would log the next free).
    _armed_drain.owner = _Owner()
    _h.offmain_defer_call(_armed_drain.owner, lambda o, a: None, None,
                            "armed")
    _h.test_set_pending_frees_warn(1000)
    nc.defer_free()
    frees, pushes = _h.combat_pending_frees(), _h.offmain_pending()
    assert frees and pushes and len(frees) < 999
    drains = _h.test_drain_sites()
    # (After _count_a_skip and its feed counts: the torpedo frame entry
    # takes the explosion tally into the VFX feed's.)
    _armed_explosion_skip(monkeypatch)
    _armed_torpedo_lights()
    # THE ONCE TABLE armed: a key the clear would drop (T20 slice 20-Z); THE
    # LIVE FLAG up (the setter's door writes False).
    _h.combat_log_once(("armed once",), "an armed once-line")
    # THE K1 COMPUTE STACK armed: one open entry (the forget would empty it).
    k1c = len(_h.test_k1_compute_stack())
    _h.test_k1_compute(True)
    assert len(_h.test_k1_compute_stack()) == k1c + 1
    # The two observers armed (each door would replace one), and the
    # driver-side no-fire counted once (its door would count again).
    _h.log_once_set_observer(_armed_once_observer)
    _h.register_set_push_observer(_armed_push_observer)
    _h.combat_k1_no_fire("no_row", "armed")
    # A row-less system's session counted (final review I1: its door's
    # first write is that count, then the no-fire).
    _h.combat_k1_session_system(object(), _DT)
    no_row = nc.counts()["k1_no_fire"]["no_row"]
    # The kernel's logged counts armed: an SDK CanFire counted (a route
    # door would count another, 20-Z2 fix round 1).
    _h.combat_k1_sdk_can_fire(_armed_facts.bank)
    k1_logged = dict(nc.counts()["k1_logged"])
    assert k1_logged.get("sdk_can_fire", 0) >= 1
    assert no_row >= 1
    assert ("armed once",) in _h.combat_logged_once()
    assert _h.combat_live() is True
    # The final review I1 writers armed last (the K1 session open, the
    # tractor timer at one call).
    writers = _armed_writers(door)
    # (After the door's own session ran to DONE: slice 1.1.)
    counts = nc.counts()
    before = (counts["k2_records"], counts["k0_records"]["DONE"],
              counts["k3_runs"], counts["k4_runs"])
    with pytest.MonkeyPatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError,
                           match=main_thread.refusal(door)):
            call()
    after_writers = _writers_read()
    tractor_calls = _h.combat_compute_take(_h.TIMER_TRACTORS)[1]
    # (Slice 1.2) the window closed, the armed effect entry, row, torpedo
    # row and collision key dropped.
    _h.combat_motion_published_clear()
    _h.combat_effect_take()
    _h.combat_torp_drop(_armed_writers.torp)
    _h.combat_unregister(_armed_writers.row)
    _h.combat_coll_forget(0, _ARMED_COLL)
    _h.combat_coll_set_pieces(_ARMED_COLL, [], False)
    _h.combat_memo_clear()
    while _h.combat_k1_depth():
        _h.combat_k1_abandon()
    for is_open, abandon in ((_h.combat_k0_open, _h.combat_k0_abandon),
                             (_h.combat_k2_open, _h.combat_k2_abandon),
                             (_h.combat_k3_open, _h.combat_k3_abandon)):
        if is_open():
            abandon()
    assert after_writers == writers
    assert tractor_calls == 1
    # The torpedo feed's lights still held (combat_torpedo_feed's and
    # set_dynamic_lights_budgeted's first write is the held flag): the
    # budget takes them, and then holds none.
    assert _h.set_dynamic_lights_budgeted([], (1, 1, 1, 1)) == 0
    with pytest.raises(ValueError, match="no torpedo feed pending"):
        _h.set_dynamic_lights_budgeted([], (1, 1, 1, 1))
    # The explosion tally still holds its armed skip.
    assert _h.vfx_take_explosion_skips() == {"explosion_frames": 1}
    assert ("armed once",) in _h.combat_logged_once()
    assert _h.combat_live() is True
    assert len(_h.test_k1_compute_stack()) == k1c + 1
    assert _h.test_k1_compute_stack()[k1c][1:] == (0.0, 0)
    assert _h.log_once_set_observer(None) is _armed_once_observer
    assert _h.register_set_push_observer(None) is _armed_push_observer
    assert nc.counts()["k1_no_fire"]["no_row"] == no_row
    assert dict(nc.counts()["k1_logged"]) == k1_logged
    _h.combat_compute_forget()
    assert _h.test_iids_state() == armed
    assert _h.test_set_driver_hook("k2.next", None) is _noop
    assert _h.test_drain_sites() == drains
    # (A collection meanwhile may record more frees: behind these.)
    assert _h.combat_pending_frees()[:len(frees)] == frees
    assert _h.offmain_pending() == pushes
    logged = []
    once_log.observe(monkeypatch, lambda k, m: logged.append(k))
    nc.defer_free()                         # the bound still 1000
    assert logged == []
    counts = nc.counts()
    assert (counts["k2_records"], counts["k0_records"]["DONE"],
            counts["k3_runs"], counts["k4_runs"]) == before
    assert _feed_counts() == feeds
    assert _h.test_part_resolve_sites() == resolved
    assert _launch_read() == launch
    after = _h.test_step_state()
    assert after["step"] is step["step"] and after["ships"] is step["ships"]
    assert after == step
    assert list(after["step"].sets) == sets
    assert _h.test_k4_marked() == marked
    assert _h.test_part_state() == parts
    assert _profiles_read() == profiles
    assert _h.combat_dump_globals() == globals_
    assert _h.combat_dump(_armed_parts.h)["art_detached"] == ["stale"]
    assert _facts_read() == facts
    assert _h.combat_coll_refusals() == refusals
    assert _h.collisions_counts() == walk
    assert _h.coll_keyless_refusals() == keyless
    _h.combat_coll_reset_refusals()
    _h.collisions_reset_counts()
    assert _h.offmain_set_apply_observer(None) is _armed_observer
    _h.test_k4_mark([])
    _h.test_part_state(forget_test_writes=True)
    _armed_parts.ship = None
    _armed_profiles.set = None
    _armed_marks.ship = None
    _unscanned_player.player = _unscanned_player.set = None
    nc.clear_step()
    _h.combat_iids_forget()
    _h.test_launch_cache(set=_launch_state(False) | {
        "tube": {}, "pulse_params": {}, "pulse_modules": {}})
    _h.test_set_pending_frees_warn(None)
    _h.offmain_queue_clear()
    _armed_drain.owner = None
    _h.tickq_clear("groups")
    _h.torpedo_scan_remove(_ARMED_TORP)
    _h.transform_offmain_clear()
    _h.sensor_kernel_set_latched(*_armed_writers.latch, False)
    _armed_writers.group = _armed_writers.latch = None
    _armed_writers.effect_obj = _armed_writers.bind_obj = None
    _armed_facts.sub = _armed_facts.ship = _armed_facts.bank = None
    _armed_facts.tractor = None


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
def test_a_read_is_the_record_before_any_python_runs():
    """CPA-66: test_iids_state copies THE IIDS CACHE's state before it
    allocates; a collection's callback that writes the state meanwhile
    does not reach the answer, which is the state as the read began."""
    was = {"cache_version": 3, "k2_sent": 1, "k3_sent": 2, "beam_sent": 4}
    now = {"cache_version": 9, "k2_sent": None, "k3_sent": None,
           "beam_sent": None}
    _h.test_iids_state(set=was)
    ran = []

    def write_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            _h.test_iids_state(set=now)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(write_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _h.test_iids_state()
    finally:
        gc.disable()
        if write_meanwhile in gc.callbacks:
            gc.callbacks.remove(write_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got == was
    assert _h.test_iids_state() == now
    _h.combat_iids_forget()


def test_k0_reads_the_weapons_clock_once_by_name(monkeypatch):
    """THE K0 STEP (kernel_drivers.h): the clock every tube of the step
    reads is weapon_subsystems._game_time(), called ONCE a step and by name
    (WSM D5; not the K1 clocks' replica), so a patch of it is obeyed."""
    from engine.appc import weapon_subsystems as ws
    from tests.helpers import game_clock
    # The Utopia game time readable (K1's replica would read it and never
    # call the patch below).
    game_clock.pin(monkeypatch, 100.0)
    calls = []

    def clock():
        calls.append(1)
        return 7.0
    monkeypatch.setattr(ws, "_game_time", clock)
    nc.k0_weapons([], 1.0 / 60.0)
    assert calls == [1]
    assert not _h.combat_k0_open()


def test_k0_reloads_by_the_patched_clock_it_read(monkeypatch):
    """The K0 clock's USE (20-I1a review Y M2; T20 slice 20-Xb): a reloading
    tube on a real ship, the Utopia game time pinned, and
    weapon_subsystems._game_time patched far ahead -- one K0 step reloads
    by the PATCHED clock (the step's `now`), where the K1 clocks' replica
    (the Utopia time, the tube's own cooling stamp) would leave it empty."""
    from engine.appc import weapon_subsystems as ws
    from tests.helpers import k0_fight
    TORPEDO = 3
    with monkeypatch.context() as mp:
        w = k0_fight.World(mp, True, "k0_clock_use")
        try:
            tube = w.weapons("Galaxy", TORPEDO)[0]
            _sm.put(tube, _reload_delay=0.4)
            tube.SetNumReady(0)              # stamped cooling at Utopia 100.0
            ready = tube.GetNumReady()
            assert ready == 0
            nc.k0_weapons(list(w.order), 1.0 / 60.0)
            assert tube.GetNumReady() == 0   # the patch not yet in: no reload
            mp.setattr(ws, "_game_time", lambda: 1000.0)
            nc.k0_weapons(list(w.order), 1.0 / 60.0)
            assert tube.GetNumReady() > 0    # by the clock the step read
            assert not _h.combat_k0_open()
        finally:
            w.close()


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
@pytest.mark.parametrize("feed", ["beam", "torpedo", "vfx"])
def test_a_feed_tally_read_is_the_record_before_any_python_runs(feed):
    """CPA-66: a feed's counts read copies its tally before it allocates; a
    collection's callback that resets the tally meanwhile does not reach
    the answer, which is the tally as the read began."""
    read = getattr(_h, "combat_%s_feed_counts" % feed)
    reset = getattr(nc, "reset_%s_feed_counts" % feed)
    reset()
    _count_a_skip()
    was = read()
    assert was["native"] == 1 and any(was["skips"].values()), was
    ran = []

    def reset_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            reset()

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        hold_ints = [10 ** 20 + i for i in range(5000)]
        gc.callbacks.append(reset_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = read()
    finally:
        gc.disable()
        if reset_meanwhile in gc.callbacks:
            gc.callbacks.remove(reset_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_ints
    assert ran == ["start"]
    assert got == was
    assert read()["native"] == 0


@pytest.mark.skipif(sys.version_info >= (3, 12),
                    reason="3.12+ runs a collection at the eval breaker, "
                           "never inside an allocation")
@pytest.mark.parametrize("feed", ["beam", "torpedo"])
def test_a_skip_names_read_is_the_record_before_any_python_runs(
        feed, monkeypatch):
    """CPA-66 (T20 slice 20-Xa; 20-I1b review Y M5 / X M-6): a feed's
    skip-name read with a collection due inside its list's allocation,
    whose callback runs the feed and counts one of the tally's OWN reasons
    meanwhile: the answer is the names as the read began. A REGRESSION
    PIN, not a mutation-provable one: names_of copies only the fixed names,
    which no count changes, and no Python runs in its loop, so removing
    the copy cannot change the answer (20-Xa review Y m-2: N1 / N2
    survive by construction). The reason is a fixed one (fix round 1,
    review X I-1: a novel reason grew the process-static tally past every
    reset and failed a later exact-count test); the counts are reset after.
    Called bare."""
    read = getattr(_h, "combat_%s_skip_names" % feed)
    want = read()
    reason = want[0]
    point = "beam.feed" if feed == "beam" else "torpedo.feed"
    if feed == "beam":
        driver_hooks.hook(monkeypatch, point,
                          lambda ships, ctx: (0, 0, {reason: 1}))
    else:
        driver_hooks.hook(monkeypatch, point, lambda ctx: (0, 0, {reason: 1}))
        driver_hooks.hook(monkeypatch, "torpedo.lights", lambda e, c: None)
    reset = getattr(nc, "reset_%s_feed_counts" % feed)
    counts = getattr(nc, "%s_feed_counts" % feed)
    reset()
    ran = []

    def run_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(phase)
            if feed == "beam":
                nc.beam_feed([], {})
            else:
                nc.torpedo_feed({}, {}, None)

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        # The list free list emptied first: the read's list is a fresh
        # (tracked) allocation, so the collection runs inside it.
        hold_lists = [[] for _ in range(200)]
        gc.callbacks.append(run_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = read()
    finally:
        gc.disable()
        if run_meanwhile in gc.callbacks:
            gc.callbacks.remove(run_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold, hold_lists
    try:
        assert ran == ["start"]
        assert got == want
        assert counts()["skips"][reason] == 1                  # it counted
        assert set(counts()["skips"]) == set(want)             # no growth
    finally:
        reset()


def test_the_beam_feed_requires_configure_before_any_callout(monkeypatch):
    """THE FEED CONTEXT (render_feeds.h): before configure() the beam feed
    raises naming configure() before its first by-name callout (the part
    resolve)."""
    called = []
    driver_hooks.hook(monkeypatch, "parts.resolve_stale",
                      lambda ships: called.append(ships))
    nc._unconfigure()
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        nc.beam_feed([], None)
    assert called == []


_RAW_FEED_DOORS = ("combat_beam_feed", "combat_torpedo_feed",
                   "set_dynamic_lights_budgeted", "vfx_feed",
                   "vfx_take_explosion_skips")
#: The `*_frame` feed doors (each checks configure()) and the raw ones. The
#: `*_reset_counts` doors are left out: they have no configure check, so
#: for them this would only repeat the every-door off-main test.
FEED_DOORS = [d for d in OFF_MAIN if (d[0].startswith("combat_")
              and d[0].endswith("_feed_frame")) or d[0] in _RAW_FEED_DOORS]


@pytest.mark.parametrize("door, call", FEED_DOORS,
                         ids=[d for d, _c in FEED_DOORS])
def test_a_feed_door_checks_the_thread_before_configure(door, call):
    """CPA-53: the main-thread check is the FIRST thing a feed door does,
    before even the configure check (render_feeds.h THE FEED CONTEXT):
    off the main thread and unconfigured, it is the thread it names."""
    nc._unconfigure()
    with pytest.MonkeyPatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError,
                           match=main_thread.refusal(door)):
            call()


def test_the_debug_readers_take_this_frames_view_and_count_nothing(
        monkeypatch, capsys):
    """vfx_feeds_debug() / particles_feed_debug() with no ctx read this
    frame's view as the VFX feed does (render_feeds.h debug_ctx): a view
    with no Set row is logged once as the VFX feed's, never counted; and,
    as the Python readers' _require_live did, they need configure()."""
    from engine.systems import frames
    monkeypatch.setattr(frames, "viewing_set", object)
    once_log.forget()
    nc.reset_vfx_feed_counts()
    assert _h.test_feed_ctx()["view"] == -1
    assert _h.vfx_feeds_debug()[0] == []
    assert _h.particles_feed_debug() == []
    assert not any(_h.combat_vfx_feed_counts()["skips"].values())
    assert ("vfx feed", "view_row") in once_log.keys()
    assert capsys.readouterr().err.count(
        "vfx feed: an item the mirror cannot answer was skipped "
        "(view_row)") == 1
    nc._unconfigure()
    for read in (_h.vfx_feeds_debug, _h.particles_feed_debug):
        with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
            read()


def test_the_iids_cache_reread_sees_a_forget_the_version_compare_ran():
    """CPA-66 (20-I1a review Y M5; T20 slice 20-Xb): THE IIDS CACHE's hit
    test compares the map's `version` with RichCompare, which may run
    Python; a `version` whose __eq__ forgets the cache meanwhile makes the
    read re-check the state (cached_table's re-read) and rebuild, never
    hand back the table the forget released. The answer is the map's.
    (A regression pin: iids() is one static record, so the re-read and a
    reference taken before the compare name the same state; not
    mutation-provable.)"""
    from engine.core.tracked_instances import TrackedInstances
    _h.combat_iids_forget()
    si = TrackedInstances()
    first = dict(_h.combat_iids_table(si))
    ran = []

    class _ForgetsOnCompare(int):
        def __eq__(self, other):
            ran.append(1)
            _h.combat_iids_forget()
            return int.__eq__(self, other)
        __hash__ = int.__hash__

    si.version = _ForgetsOnCompare(si.version)
    try:
        got = dict(_h.combat_iids_table(si))
        assert ran, "the compare ran no Python"
        assert got == first
        assert _h.test_iids_state()["cache_version"] == int(si.version)
    finally:
        _h.combat_iids_forget()
