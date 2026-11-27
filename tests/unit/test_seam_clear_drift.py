"""Every stateful TEST-ONLY seam _dauntless_host has is cleared between
tests AND between a test's arms (checkpoint A sweep A8b END-1a; Rulings
END-1, CPA-3 D4, CPA-8 OD8).

ONE list: tests/helpers/in_flight.py TEST_SEAMS (a setter and its "off"
arguments) and HELPER_SEAMS (a setter its helper's clear() turns off, slot
and all), cleared by ``clear_test_seams``, which IN_FLIGHT_RESETS runs: so
tests/conftest.py's per-test reset and headless_mission.clear_in_flight
clear the same seams by construction.

The drift check: a binding whose NAME says it is a seam (``_PATTERN``) is in
that list or in ``ALLOWLIST`` with the reason it needs no clear. A new seam
setter (a ``*_set_*observer``, a fault, a forced flag, a test stream ...) is
therefore listed the day it is added, or this test fails naming it. No
binding is called by the drift checks (``dir()`` only); the last test sets
the seams that have a readback and proves one clear_in_flight turns them
off.
"""
import re

import _dauntless_host as _h

from tests.helpers import in_flight

# (T20 slice 20-F2 fix round 1, review Y I-2: a bare `test_` prefix too --
# the TEST-ONLY setters the T20 slices add, test_set_main_ident,
# test_set_pending_frees_warn, were invisible to the drift check.)
_PATTERN = re.compile(
    r"observer|_fault|^_test_|_test_|^test_|_script$|_set_log$|stub_|force_|"
    r"phase_key|set_next|outage_timing|_set_rng$|gil_probe|_spy$|_stream$")

# name -> why it needs no clear (stateless, a readback, per-object state, a
# production call, or state another reset owns).
ALLOWLIST = {
    # Readbacks of a seam's state (its setter is listed).
    "dq_observer": "readback of dq_set_observer",
    "presentation_observer": "readback of presentation_set_observer",
    "shuttle_step_observer": "readback of shuttle_set_step_observer",
    "aitree_phase_key_fn": "readback of aitree_set_phase_key_fn",
    "presrng_test_hooks": "readback of presrng_script / presrng_set_log",
    "effect_drain_test_body_calls": "readback of effect_drain_set_test_body",
    "effect_drain_test_owning_ship": "readback of effect_drain_set_test_body",
    "radiation_chunk_outage_timing": "readback of radiation_chunk_set_outage_timing",
    "_test_prox_memo_hits": "a counter readback (TEST ONLY), no setter",
    "_test_radius_row_reads": "a counter readback (TEST ONLY), no setter",
    "test_mount_fallbacks": "a counter readback (TEST ONLY), no setter: THE "
                            "MOUNT's paths, never reset (tests read deltas)",
    "test_pulse_module_script": "a stateless read (TEST ONLY): the launch "
                                "cache's module_script",
    "test_k1_compute": "one-shot (TEST ONLY): its take stand-in is consumed "
                       "within the call; the stack it drives is emptied by "
                       "reset()'s combat_compute_forget",
    "test_k1_compute_stack": "a read (TEST ONLY) of THE K1 COMPUTE STACK",
    # The GIL probe's other entries: combat_gil_probe_arm(False) (listed)
    # clears the holds and the throw site too.
    "combat_gil_probe_hold": "cleared by combat_gil_probe_arm(False)",
    "combat_gil_probe_step": "a churning thread's progress mark: one-shot",
    "combat_gil_probe_take": "reads and zeroes the probe's counts",
    "combat_gil_probe_check": "a read of the probe's counts",
    "sensor_test_set_local_concealment": "cleared by sensor_test_clear",
    # The contact manager's three (sensor_contacts_native.h): they write state
    # sensor_contacts.reset() owns, which tests/conftest.py and the mission
    # swap both call (tests/unit/test_sensor_contacts_native.py proves the
    # reset undoes them and that every test starts empty).
    "sensor_contacts_test_put": "state sensor_contacts.reset() clears",
    "sensor_contacts_test_set_scanned": "state sensor_contacts.reset() clears",
    "sensor_contacts_test_drop_player_ref": "state sensor_contacts.reset() clears",
    # Stateless test entries (pure, or one-shot actions).
    "_test_getter_fast_path": "stateless",
    "_test_method_flags": "stateless",
    "_test_method_id": "stateless (a lookup of the method-name table; never inserts)",
    "_test_method_name": "stateless (a read of the method-name table)",
    "_test_object_by_id": "stateless (the FireScript sync's id lookup)",
    "_test_read_radius": "stateless (the avoidance scan's radius read)",
    "_test_start_firing_kind_of": "stateless (fire::update's kind_of)",
    "_test_death_clear_last_sound": "a one-shot action on the cascades",
    "_test_only_breach_events": "a read",
    "_test_only_damage_decals": "a read",
    "_test_only_handover_blend": "pure",
    "_test_only_hull_damage_constants": "a read",
    "_test_only_hull_damage_records": "a read",
    "_test_only_interp_lerp": "pure",
    "_test_only_posed_owner": "a read",
    "_test_only_sync_instance_transforms": "a one-shot action",
    "_test_only_trace_accel_built": "a read",
    # Per-object / per-record / per-instance writers: the state dies with
    # its object (or the per-test mirror reset).
    "_test_set_rock": "per object",
    # T20 slice 20-R3b (rocks_native.h THE ROCK MEMBERS, THE DEATH VFX RING):
    # tests/unit/test_rock_vfx_ring_native.py proves the reset empties it.
    "rock_test_set_generation": "per object (a record member)",
    "rock_death_test_push_vfx": "state rock_death_reset clears, between tests "
                                "(death.reset) and between a test's arms "
                                "(IN_FLIGHT_RESETS, T20 slice 20-Xb)",
    "explosion_lights_test_set_age": "per record (explosion_lights.reset)",
    "render_feed_test_set_severed": "per instance",
    # Counters production also advances (their tests restore them).
    "ids_set_next": "a counter production advances",
    "torpedo_set_next_id": "a counter production advances",
    # Production calls that match the pattern.
    "property_torpedo_script": "a production read (a property's script)",
    "make_test_course_override": "production: AvoidObstacles' TestCourseOverride",
    "spawn_test_character": "developer-only renderer spawn, per instance",
    "render_roster_force_python": "the frame's force-python set (render_roster_reset)",
    "combat_tractor_force_step": "one tractor force step (pure call)",
    "art_force_pose": "the SPV's forced poses: per ship record",
    "art_force_part_pose": "the SPV's forced poses: per ship record",
    "art_force_state_poses": "the SPV's forced poses: per ship record",
    # The bare `test_` bindings (T20 slice 20-F2 fix round 1, review Y I-2).
    # Reads and pure calls:
    "test_class_facts_counts": "a counter read",
    "test_class_facts_of_class": "a read (the class facts' per-type answers; their "
                                 "memo is a cache, emptied by native_combat.reset())",
    "test_drain_sites": "a counter read",
    "test_feed_ctx": "a read",
    "test_globals_keys": "a read of the static table",
    "test_globals_pushes": "a counter read",
    "test_k2_present_constants": "a read",
    "test_k4_marked": "a read",
    "test_kdmg_ctx": "a read",
    "test_part_leaf_known": "a read",
    "test_part_pose_table": "a read",
    "test_part_resolve_sites": "a counter read",
    "test_part_slot": "pure (the slot of a subsystem in names)",
    "test_pending_rows": "a read",
    "test_profiles": "a read",
    "test_set_frame_counts": "a counter read",
    "test_slot_subsystems": "a read",
    "test_step_state": "a read",
    "test_torpedo_visual_record": "a read",
    "test_tube_launch_params": "pure",
    "test_warp_system_bodies": "a read",
    # Writers of state another reset owns:
    "test_iids_state": "THE IIDS CACHE: native_combat.reset()'s "
                       "combat_iids_forget clears it",
    "test_k2_context": "THE IIDS CACHE (it fills it: k2_delta's stage "
                       "through cached_table, though it sends nothing): "
                       "native_combat.reset()'s combat_iids_forget clears it",
    "test_k2_session_pin": "an open K2 run's pin set: gone with the run "
                           "(native_combat.reset abandons it)",
    "test_k4_mark": "K4's marks: forget_rows' combat_k4_forget_marks "
                    "clears them",
    "test_k4_player_frame": "the held step scan: IN_FLIGHT_RESETS' "
                            "combat_step_reset clears it",
    "test_launch_cache": "THE LAUNCH CACHE: the per-test reset's "
                         "_reset_projectile_module_cache (launch_cache_clear) "
                         "and native_combat.reset's launch_close_window",
    "test_offmain_enqueue": "THE OFF-MAIN QUEUE: IN_FLIGHT_RESETS' "
                            "offmain_queue_clear clears it",
    "test_push_pose_table": "a row's pose table (per row) and the part "
                            "state (native_combat.reset's part_forget)",
    "test_travel_store_flight": "one ship's own flight (its instance dict) "
                                "and its row's transit flag: no process "
                                "state; gone with the ship and its row "
                                "(forget_rows)",
    "test_set_row_put": "one Set row's own members: no process state; gone "
                        "with the set and its row (forget_rows)",
}


def _seam_names():
    return sorted(n for n in dir(_h) if _PATTERN.search(n))


def _listed():
    names = {name for name, _how in in_flight.TEST_SEAMS}
    return names | set(in_flight.HELPER_SEAMS)


def _combat_test_names():
    # Every combat_test_*: pure, or mirror-row state the per-test mirror
    # reset owns (accumulate_dwell / take_dwell).
    return {n for n in dir(_h) if n.startswith("combat_test_")}


def test_every_seam_setter_is_cleared_or_allowlisted():
    missing = [n for n in _seam_names()
               if n not in _listed() and n not in ALLOWLIST
               and n not in _combat_test_names()]
    assert missing == [], (
        "TEST-ONLY seam(s) cleared nowhere: add each to tests/helpers/"
        "in_flight.py TEST_SEAMS (or HELPER_SEAMS), or to ALLOWLIST here "
        "with the reason it needs no clear: %r" % missing)


def test_no_entry_is_stale():
    names = set(dir(_h))
    stale = sorted((_listed() | set(ALLOWLIST)) - names)
    assert stale == []


def test_no_entry_is_both_cleared_and_allowlisted():
    assert sorted(_listed() & set(ALLOWLIST)) == []


def test_the_seams_are_cleared_through_in_flight_resets_first():
    assert in_flight.IN_FLIGHT_RESETS[0] == (
        "tests.helpers.in_flight", "clear_test_seams")


def test_in_flight_resets_names_no_seam_of_its_own():
    """One list: a seam setter is a TEST_SEAMS entry, never a row of its
    own beside the table resets."""
    rows = [fn for mod, fn in in_flight.IN_FLIGHT_RESETS
            if mod == "_dauntless_host" and _PATTERN.search(fn)]
    assert rows == []


def test_every_helper_seam_names_a_helper_with_a_clear():
    import importlib
    for setter, module in in_flight.HELPER_SEAMS.items():
        assert callable(importlib.import_module(module).clear), setter


def test_clear_in_flight_turns_the_readable_seams_off():
    """Between a test's arms too (CPA-3 D4): each seam with a readback is
    set, then one headless_mission.clear_in_flight turns it off."""
    import random
    from tests.helpers.headless_mission import clear_in_flight

    def fn(*a, **k):
        return None
    timing = _h.radiation_chunk_outage_timing()
    _h.dq_set_observer(fn)
    _h.presentation_set_observer(fn)
    _h.shuttle_set_step_observer(fn)
    _h.aitree_set_phase_key_fn(fn)
    _h.presrng_script((1, 2, 3))
    _h.presrng_set_log(fn)
    _h.radiation_chunk_set_outage_timing(0.08, 0.05, 0.6)
    _h.cxx_set_fault("articulation.time_to_reach")
    # The sensor kernel's local density at a real ship (read back through
    # concealment_at) and its answer counts.
    import App
    from engine.appc import sensor_detection
    from engine.appc.ships import ShipClass_Create
    pSet = App.SetClass_Create()
    ship = ShipClass_Create("Galaxy")
    pSet.AddObjectToSet(ship, "Seam")
    _h.sensor_test_set_local_concealment(ship, 0.5)
    try:
        assert _h.dq_observer() is fn
        assert sensor_detection.concealment_at(ship) == 0.5
        assert _h.sensor_query_counts()["concealment_at"] >= 1
        clear_in_flight()
        assert sensor_detection.concealment_at(ship) == 0.0
        assert _h.sensor_query_counts()["concealment_at"] == 1
        assert _h.dq_observer() is None
        assert _h.presentation_observer() is None
        assert _h.shuttle_step_observer() is None
        assert _h.aitree_phase_key_fn() is None
        assert _h.presrng_test_hooks() == (None, None)
        assert tuple(_h.radiation_chunk_outage_timing()) == tuple(timing)
        # The fault is disarmed: the C time_to_reach answers.
        from engine.appc.ships import ShipClass
        assert _h.art_time_to_reach(ShipClass(), "warp") == 0.0
        # The shuttle stream is a fresh one: a test's seed does not survive
        # (the same seed's draws, with a clear between, differ).
        _h.shuttle_set_rng(random.Random(5))
        a = [_h.shuttle_rng_choice_index(1000) for _ in range(4)]
        _h.shuttle_set_rng(random.Random(5))
        clear_in_flight()
        b = [_h.shuttle_rng_choice_index(1000) for _ in range(4)]
        assert a != b
    finally:
        _h.cxx_set_fault(None)
        _h.radiation_chunk_set_outage_timing(*timing)
        _h.sensor_test_clear()
