"""What a fight leaves in flight: the module-level accumulator lists that
production drains per mission tick.

ONE list, shared by tests/conftest.py's `_reset_leakable_engine_globals`
(cleared between tests) and tests/helpers/headless_mission.py's
`clear_in_flight` (cleared between the arms of a test that loads a mission
twice). Each entry is (module name, attribute); the attribute has `.clear()`.

Not a list, so not here: the combat effect queue's held entries (a condition
write's or a hit's effects awaiting the tick boundary, the death check among
them). tests/conftest.py drops them through native_combat.reset();
headless_mission.clear_in_flight through effect_queue.reset(). Nor the
native VFX tables (Stage 9+10 Task D2: hit VFX, shockwaves, explosion
lights), the ship death walk (C1), the subsystem cascade and the lifetime
countdown (C2), the damage-system queues and their test observer (C3), the
presentation observer (E1), the effect drain's test body (D4): both clear
them through :data:`IN_FLIGHT_RESETS`. Not the warp-in flash table (D2): it
was never in either list; conftest resets it on its own, with the "warp in"
dials (warp_in_flash.reset), and clear_in_flight leaves it, as before (D2
review Nit-1). Not the particle registry (D3): it was never in either list;
conftest clears it through host_loop.reset_mission_state (particles.reset),
as it cleared the Python list.
"""

IN_FLIGHT = (
    ("engine.appc.projectiles", "_active"),
    ("engine.audio.hum_allocator", "_humming"),
)

# The native tables in flight: (module name, function) each called with no
# arguments, by the same two users as IN_FLIGHT.
IN_FLIGHT_RESETS = (
    # Every TEST-ONLY seam, first: no test's observer runs inside a table's
    # reset (checkpoint A sweep A8b END-1a; Rulings CPA-3 D4, CPA-8 OD8).
    # One list (TEST_SEAMS below), so the per-test reset and the reset
    # between a test's arms clear the same seams by construction. So a seam
    # armed BEFORE a scene build that calls clear_in_flight is lost: arm a
    # recorder or an observer after the build.
    ("tests.helpers.in_flight", "clear_test_seams"),
    # The setter refusal counter (C state since T20 slice 20-G1, refusals.h
    # THE COUNTER): a refusal one test counts is no later test's.
    ("_dauntless_host", "setter_refusals_clear"),
    ("engine.appc.ship_death", "reset"),
    # The per-ship breakup throttle, its pending and awaiting ships, the
    # split guard and the part labels (C-held since C runtime phase 2 Task
    # 12 slice 3d, breakup_native.h): a stale pending entry re-runs a split
    # on a ship that no longer exists. (The detached hull chunks are a
    # native table since Stage 11+12 Task C2: debris_chunk.)
    ("engine.appc.hull_breakup", "reset"),
    # A hull-0 ship's pending subsystem cascade: left queued, it destroys
    # the dead arm's ship's subsystems in the next arm (or test), posting
    # ET_SUBSYSTEM_DESTROYED there. Native since Stage 9+10 Task C2, with
    # the lifetime countdown.
    ("engine.appc.subsystem_cascade", "reset"),
    ("engine.appc.object_lifetime", "reset"),
    ("engine.appc.hit_vfx", "reset"),
    ("engine.appc.shockwaves", "reset"),
    ("engine.appc.explosion_lights", "reset"),
    # The damage-system queues (native since Stage 9+10 Task C3). The
    # breach's single-fire queue + set: a ship armed or breached by one test
    # would never detonate (or detonate) in a later one.
    ("engine.appc.warp_core_breach", "reset"),
    ("engine.appc.visible_damage", "reset"),
    ("engine.appc.internal_blast", "reset"),
    # The transform store's off-main queue (native App layer Stage 11+12
    # Task A2, store_offmain.h): a write or free another thread queued and
    # no drain applied would land on a later test's (recycled) slot.
    ("_dauntless_host", "transform_offmain_clear"),
    # THE OFF-MAIN QUEUE (offmain_queue.h; T20 slice 20-F1): a record
    # another thread made and no drain applied would be applied in a later
    # test (or arm), to its rebuilt mirror.
    ("_dauntless_host", "offmain_queue_clear"),
    # The proximity pass's pair table (Stage 11+12 Task B3,
    # proximity_pass.h): it holds the last build's sets, checks and watched
    # objects; left held, a finished arm's (or test's) objects stay alive
    # until the next door.
    ("_dauntless_host", "proximity_table_clear"),
    # The step scan's held Ships roster read (Stage 11+12 Task B2,
    # step_scan.h; fix round 1 B-m2): Object row handles of the last tick;
    # left held, a later step could read an old arm's (or test's) handles.
    ("_dauntless_host", "combat_step_reset"),
    # The debris chunk table (Stage 11+12 Task C2, debris_chunks.h): the
    # chunk objects and their records. A chunk left live by one test is
    # yielded by tests/helpers/collision_diff.iter_collidables() in every later test.
    # (`chunks_clear()`, no argument: nothing drawn, nothing destroyed.)
    ("_dauntless_host", "chunks_clear"),
    # The rock ghost pair table (Stage 11+12 Task C3, rock_ghosts.h): each
    # pair's two objects. Left held, a later test's advance would unmask an
    # old test's pieces (and keep them alive).
    ("_dauntless_host", "ghosts_clear"),
    # The render roster (Stage 11+12 Task D1, render_roster.h): each entry
    # holds its ship and render instance; left held, an old arm's (or
    # test's) ships stay alive and a later frame's feeds would walk them.
    # With it the frame's force-python set and the render-feed counts.
    ("_dauntless_host", "render_roster_reset"),
    # The attached-source table (Stage 11+12 Task E1, audio_attach.h): each
    # record holds its node; left held, an old arm's (or test's) sounds
    # would be pumped (and their nodes kept alive) in the next one. (Not in
    # reset_mission_state: the table survives a mission swap, as the
    # Python dict did.)
    ("_dauntless_host", "audio_attach_clear"),
    # The rock dying table and THE DEATH VFX RING (rocks_native.h; T20 slice
    # 20-R3b): a dying rock or a queued spec one arm (or test) left would
    # be advanced or drained in the next. (20-R3b review Y: between tests
    # death.reset ran it, through reset_mission_state; between a test's
    # arms nothing did. T20 slice 20-Xb.)
    ("_dauntless_host", "rock_death_reset"),
)


# ── THE TEST-ONLY SEAMS ─────────────────────────────────────────────────────
#
# Every stateful TEST-ONLY setter _dauntless_host has (checkpoint A sweep
# A8b END-1a; Rulings END-1, CPA-3 D4, CPA-8 OD8): an observer, a stand-in
# body, a fault, a forced flag, a scripted stream. Left set by a finished
# test (or arm), it would stand in for, or watch, every later one.
# clear_test_seams (first in IN_FLIGHT_RESETS) turns each off: per test
# (tests/conftest.py) and between a test's arms
# (headless_mission.clear_in_flight) alike. tests/unit/
# test_seam_clear_drift.py fails on a setter that matches its pattern and
# is in neither this list, HELPER_SEAMS nor its allowlist.
#
# (setter, how it goes off): the arguments to call it with, or a function
# of no arguments returning them.


def _fresh_stream():
    """A new entropy-seeded stream, what the shuttle service starts with
    (shuttle_native.cc g_rng) and what no test asked for."""
    import random
    return (random.Random(),)


def _outage_timing():
    """The radiation outage timing as the session started (kOutage*)."""
    return _OUTAGE_TIMING


TEST_SEAMS = (
    # The main thread's ident (store_offmain.h; tests/helpers/main_thread.py):
    # None restores the one captured at the module's init.
    ("test_set_main_ident", (None,)),
    # The AI walk (aitree.cc): the phase-key hook (k1_fight.
    # _deterministic_loop), the walk observer (the walk differential), the
    # lost-focus body's observer (the detach differential).
    ("aitree_set_phase_key_fn", (None,)),
    ("aitree_set_walk_observer", (None,)),
    ("aitree_set_lost_focus_observer", (None,)),
    # The AI objects' observers (ai_native_objects.cc; the AI walk recorder).
    ("ai_set_fire_ai_done_observer", (None,)),
    ("ai_set_ensure_select_observer", (None,)),
    ("ai_set_get_ship_observer", (None,)),
    # The C release_tree's (ai_teardown_native.h; the death-schedule
    # recorder, the teardown tests).
    ("ai_set_release_tree_observer", ()),
    # The FireScript sync's (fire_script_bindings.cc; METH_O).
    ("fire_sync_set_observer", (None,)),
    # The native App-call observer (method_table::call_native).
    ("method_table_set_call_observer", (None,)),
    # FloatRangeWatcher's crossing walk (watcher_native.h; T20 slice 20-W:
    # the five tests that patched the deleted `_fire_crossed`, effect_split).
    ("watcher_set_fire_observer", (None,)),
    # AddEvent's post observer (tests/helpers/event_posts.py: its spies go
    # with it, below).
    ("event_set_post_observer", (None,)),
    # The death bodies (death_native.h): the spy, the stream, the final
    # barrage's observer.
    ("_test_death_spy", ()),
    ("_test_death_stream", ()),
    ("death_set_final_observer", ()),
    # The damage queues (damage_queues.h): the record observer, the breach
    # drain's detonate seam, the internal blast's exit-flash seam.
    ("dq_set_observer", ()),
    ("dq_set_detonate_observer", (None,)),
    ("dq_set_hit_vfx_observer", (None,)),
    # The presentation feed's (k2_present.cc).
    ("presentation_set_observer", ()),
    # The presentation generator's script and draw log (presentation_rng.cc;
    # METH_O).
    ("presrng_script", (None,)),
    ("presrng_set_log", (None,)),
    # The effect drain's test body, delivery log and delivery stub
    # (effect_drain.cc).
    ("effect_drain_set_test_body", ()),
    ("effect_drain_set_delivery_log", ()),
    ("effect_drain_stub_deliveries", ()),
    # The debris chunks' render observer (debris_chunks.cc).
    ("chunks_set_render_observer", ()),
    # The shuttle service's step observer (shuttle_native.h; tests/helpers/
    # shuttle_steps.py: its spies go with it, below) and its stream, which
    # nothing else resets (reset() keeps it): back to entropy.
    ("shuttle_set_step_observer", ()),
    ("shuttle_set_rng", _fresh_stream),
    # The C++ fault seam (cxx_errors.h THE FAULT SEAM).
    ("cxx_set_fault", (None,)),
    # THE DRAIN's bound (combat_drain.h; T20 slice 20-F2, F-8): None
    # restores PENDING_FREES_WARN.
    ("test_set_pending_frees_warn", (None,)),
    # THE OFF-MAIN QUEUE's apply observer (offmain_queue.h; T20 slice 20-J).
    ("offmain_set_apply_observer", (None,)),
    # THE ONCE TABLE's observer (dev_log.h; T20 slice 20-Z).
    ("log_once_set_observer", (None,)),
    # THE PUSH's observer (row_register.h; T20 slice 20-Z).
    ("register_set_push_observer", (None,)),
    # The native kernel drivers' hook points (kernel_drivers.h THE DRIVER
    # HOOKS; T20 slice 20-I1a): no point named disarms every one.
    ("test_set_driver_hook", (None,)),
    # THE PART STATE's TEST-ONLY setters (part_slots.h; T20 slice 20-I3a):
    # the handles they named (slot names, pending entries) forgotten.
    # (positional: set_slot_names, add_pending, discard_pending,
    # clear_resolved, forget_test_writes)
    ("test_part_state", (None, None, None, False, True)),
    # The forced flags: type_tag's probe failure (method_getters.cc), the
    # AI memos' "ask Python" (ai_memo_bindings.cc), the GIL probe (armed,
    # holds, throw site: off clears all three).
    ("_type_tag_force_fail", (False,)),
    ("ai_memo_force_off", (False,)),
    ("combat_gil_probe_arm", (False,)),
    # The radiation outage roll's timing (radiation_chunk.cc), back to the
    # session's.
    ("radiation_chunk_set_outage_timing", _outage_timing),
    # The sensor kernel's local-concealment values and its answer counts
    # (sensor_kernel_bindings.cc; sensor_test_set_local_concealment's off).
    ("sensor_test_clear", ()),
)

# Seams set and cleared through the test helper that holds them in a slot
# (setter -> the helper module, whose clear() turns the C seam off AND
# empties its slot: a slot left naming a cleared observer would be a later
# MonkeyPatch's "old" value, re-armed by its undo).
HELPER_SEAMS = {
    "dev_set_swallow_observer": "tests.helpers.swallow_observer",
    "breakup_set_after_wear_observer": "tests.helpers.part_check",
    "severance_set_record_hit_observer": "tests.helpers.part_check",
    "spawn_set_register_observer": "tests.helpers.register_spy",
    "travel_set_parts_time_observer": "tests.helpers.parts_time",
    "rock_death_set_breakup_observer": "tests.helpers.rock_breakup_seam",
    "rock_death_set_ghost_observer": "tests.helpers.rock_breakup_seam",
    "rock_death_set_plan_observer": "tests.helpers.rock_breakup_seam",
    "breakup_set_chunk_spawn_observer": "tests.helpers.chunk_spawn",
}

# The Python spy lists whose C hook is a TEST_SEAMS entry: emptied with it.
_SPY_LISTS = ("tests.helpers.event_posts", "tests.helpers.shuttle_steps")

import _dauntless_host as _h  # noqa: E402

# Read once, when this module is first imported: at collection, or at the
# first test's reset (tests/conftest.py), before any test has run. It is
# whatever the timing was THEN, not the build's constants: something that
# set the timing before this import would be what every reset restores.
_OUTAGE_TIMING = tuple(_h.radiation_chunk_outage_timing())


def clear_test_seams():
    """Every TEST_SEAMS and HELPER_SEAMS seam off. Each is tried; the first
    failure is raised after the rest have been cleared."""
    import importlib
    import sys
    first = None
    for name, how in TEST_SEAMS:
        setter = getattr(_h, name, None)
        if setter is None:
            continue
        try:
            setter(*(how() if callable(how) else how))
        except Exception as e:  # noqa: BLE001 -- re-raised below
            first = first or e
    for module in dict.fromkeys(HELPER_SEAMS.values()):
        try:
            importlib.import_module(module).clear()
        except Exception as e:  # noqa: BLE001 -- re-raised below
            first = first or e
    for module in _SPY_LISTS:
        m = sys.modules.get(module)
        if m is not None:
            m._SPIES = ()
    if first is not None:
        raise first
