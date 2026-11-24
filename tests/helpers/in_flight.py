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
    # Their TEST-ONLY observer (`dq_set_observer()`, no argument: off): a
    # test that sets it without a finally would leak a Python callback into
    # every later native record and mesh query (C3 review m-2).
    ("_dauntless_host", "dq_set_observer"),
    # The death bodies' TEST-ONLY seams (C runtime phase 2 Task 12 slice 3,
    # death_native.h; no argument: off): left set, a finished test's spy
    # would replace every later cascade's DestroySystem / blast AddDamage /
    # splash / plan, its stream every later death's rolls.
    ("_dauntless_host", "_test_death_spy"),
    ("_dauntless_host", "_test_death_stream"),
    # ... and the final barrage's TEST-ONLY observer (Ruling OVR-1 slice
    # 4d, `death_set_final_observer()`, no argument: off): left set, a
    # finished test's observer would replace every later final barrage.
    ("_dauntless_host", "death_set_final_observer"),
    # ... and the C release_tree's (Ruling OVR-1 slice 4e-ii,
    # `ai_set_release_tree_observer()`, no argument: off): left set, a
    # finished test's observer would replace every later tree release.
    ("_dauntless_host", "ai_set_release_tree_observer"),
    # The TEST-ONLY presentation observer (Stage 9+10 Task E1,
    # `presentation_set_observer()`, no argument: off): the same leak.
    ("_dauntless_host", "presentation_set_observer"),
    # The effect drain's TEST-ONLY native body (Stage 9+10 Task D4,
    # `effect_drain_set_test_body()`, no argument: detached): left attached,
    # it would deliver its kind in every later test instead of `_DELIVER`.
    ("_dauntless_host", "effect_drain_set_test_body"),
    # Its TEST-ONLY delivery log (C runtime phase 2 Task 10,
    # `effect_drain_set_delivery_log()`, no argument: off): left on, every
    # later test's deliveries would land in a finished test's list.
    ("_dauntless_host", "effect_drain_set_delivery_log"),
    # ... and its TEST-ONLY delivery stub (`effect_drain_stub_deliveries()`:
    # off): left on, no later test's deliveries would run.
    ("_dauntless_host", "effect_drain_stub_deliveries"),
    # The transform store's off-main queue (native App layer Stage 11+12
    # Task A2, store_offmain.h): a write or free another thread queued and
    # no drain applied would land on a later test's (recycled) slot.
    ("_dauntless_host", "transform_offmain_clear"),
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
    # Its TEST-ONLY render observer (`chunks_set_render_observer()`, no
    # argument: off): left set, it would leak a callback into every later
    # chunk tick.
    ("_dauntless_host", "chunks_set_render_observer"),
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
    # The shuttle service's TEST-ONLY step observer (C runtime phase 2
    # T19b S7c, shuttle_native.h; `shuttle_set_step_observer()`, no
    # argument: off; Ruling CPA-3 D4): left set, a finished test's spy would
    # stand in for every later shuttle's phase change.
    ("_dauntless_host", "shuttle_set_step_observer"),
    # The part check's TEST-ONLY observers (checkpoint A sweep A2,
    # breakup_native.h THE PART-CHECK OBSERVERS; Ruling CPA-3 D4): left
    # set, a finished test's observer would stand in for every later part
    # check and severance a C caller makes. Through the helper that sets
    # them (A2 fix round 1), which clears the C seams AND its slots: a
    # stale slot would be a later install's "old" value, and its undo
    # would re-arm the cleared observer.
    ("tests.helpers.part_check", "clear"),
    # The launch's TEST-ONLY registration observer (checkpoint A sweep A8a,
    # weapons_native.cc THE REGISTER OBSERVER; Ruling CPA-3 D4): left set, a
    # finished arm's spy would stand in for every later launch's
    # registration. Through the helper, which clears the C seam AND its
    # slot (part_check's reason).
    ("tests.helpers.register_spy", "clear"),
    # The travel's TEST-ONLY parts-time observer (checkpoint A sweep A8b,
    # travel_native.cc THE PARTS-TIME OBSERVER; Ruling CPA-3 D4): left set,
    # a finished arm's knob would stand in for every later parts hold.
    # Through the helper, which clears the C seam AND its slot (part_check's
    # reason).
    ("tests.helpers.parts_time", "clear"),
)
