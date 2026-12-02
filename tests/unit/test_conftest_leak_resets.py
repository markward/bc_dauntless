"""The autouse `_reset_leakable_engine_globals` (tests/conftest.py) clears
module state a test can leave behind. Each pair here is ORDERED: the first
test leaves state, the second (run after it, in file order) must not see it.
"""

import pytest

# The tests below read what an earlier one left: the gate tiers keep this
# file whole (tests/helpers/gate_tiers.is_ordered).
pytestmark = pytest.mark.ordered


def test_a_leaves_an_explosion_light_glowing():
    import _dauntless_host as _h
    from engine.appc import explosion_lights
    explosion_lights.register_at((0.0, 0.0, 0.0), None, size_gu=1.0, life_s=5.0)
    assert _h.explosion_lights_rows()[1]


def test_b_the_explosion_light_did_not_leak():
    import _dauntless_host as _h
    assert _h.explosion_lights_rows() == ([], [])


def test_a2_leaves_hit_vfx_and_a_shockwave_and_a_kick():
    import _dauntless_host as _h
    from engine.appc import camera_shake, hit_vfx, shockwaves
    from engine.appc.math import TGPoint3
    hit_vfx.spawn(TGPoint3(1.0, 2.0, 3.0))
    shockwaves.spawn((0.0, 0.0, 0.0), 4.0, 1.0)
    camera_shake.apply_kick(20.0)
    assert _h.hit_vfx_rows() and _h.shockwaves_rows()
    assert _h.camera_shake_energy() > 0.0


def test_b2_the_native_vfx_tables_did_not_leak():
    import _dauntless_host as _h
    assert _h.hit_vfx_rows() == []
    assert _h.shockwaves_rows() == []
    assert _h.camera_shake_energy() == 0.0


def test_a3_leaves_the_presentation_rng_test_hooks_set():
    """D1 review: P's TEST-ONLY script and draw log are process state."""
    import _dauntless_host as _h
    _h.presrng_script((1, 2, 3))
    _h.presrng_set_log(lambda method, args: None)
    assert _h.presrng_test_hooks()[0] is not None
    assert _h.presrng_test_hooks()[1] is not None


def test_b3_the_presentation_rng_test_hooks_did_not_leak():
    import _dauntless_host as _h
    assert _h.presrng_test_hooks() == (None, None)


def test_c_quickbattle_spawn_provider_leaks():
    from engine.quickbattle import spawn
    spawn.set_provider(lambda: "leaked-plan")
    assert spawn.current_plan() == "leaked-plan"


def test_d_the_quickbattle_spawn_provider_did_not_leak():
    from engine.quickbattle import spawn
    assert spawn.current_plan() is None


def test_e_quickbattle_player_type_resolver_leaks():
    from engine import bridge_selection
    bridge_selection.set_player_type_resolver(lambda qb: "leaked-type")
    assert bridge_selection._player_type_resolver is not None


def test_f_the_quickbattle_player_type_resolver_did_not_leak():
    from engine import bridge_selection
    assert bridge_selection._player_type_resolver is None


class _Ship:
    pass


def test_g_a_warp_core_breach_leaves_armed_and_breached_ships():
    """The native damage queues (Stage 9+10 Task C3) left full: a breached
    ship (no core: detonating it lays nothing), an armed one, a pending
    visible-damage volume and an internal blast."""
    from engine.appc import internal_blast, visible_damage, warp_core_breach
    done = _Ship()
    warp_core_breach.arm(done)
    warp_core_breach.advance(0.0)
    warp_core_breach.arm(_Ship())
    visible_damage.queue_body_volume(_Ship(), 0.0, 0.0, 0.0, 0.1, 300.0)
    import _dauntless_host as _h
    _h.dq_ib_queue(_Ship(), _Ship(), 0.5)
    assert warp_core_breach.armed() and warp_core_breach.breached() == [done]
    assert visible_damage.entries() and internal_blast.entries()


def test_h_the_warp_core_breach_state_did_not_leak():
    from engine.appc import internal_blast, visible_damage, warp_core_breach
    assert warp_core_breach.armed() == []
    assert warp_core_breach.breached() == []
    assert warp_core_breach.growing() == []
    assert visible_damage.entries() == []
    assert internal_blast.entries() == []


def test_g2_a_damage_queue_observer_is_left_set():
    """C3 review m-2: the TEST-ONLY observer is process state; a test that
    sets it without a finally leaks a Python callback into every later
    native record and mesh query."""
    import _dauntless_host as _h
    _h.dq_set_observer(lambda name, *args: None)
    assert _h.dq_observer() is not None


def test_h2_the_damage_queue_observer_did_not_leak():
    import _dauntless_host as _h
    assert _h.dq_observer() is None


def test_g9_a_shuttle_step_observer_and_spy_are_left_set():
    """T19b S7c: the shuttle service's TEST-ONLY step observer and the
    helper's spies are process state; left set, a finished test's spy would
    stand in for every later shuttle's phase change."""
    import _dauntless_host as _h
    from tests.helpers import shuttle_steps
    _h.shuttle_set_step_observer(lambda step, args, body: body(*args))
    shuttle_steps._SPIES = (("enter", lambda args, _orig: None),)
    assert _h.shuttle_step_observer() is not None


def test_h9_the_shuttle_step_observer_and_spy_did_not_leak():
    import _dauntless_host as _h
    from tests.helpers import shuttle_steps
    assert _h.shuttle_step_observer() is None
    assert shuttle_steps._SPIES == ()


def test_g4_a_presentation_observer_is_left_set():
    """Stage 9+10 Task E1: the TEST-ONLY presentation observer is process
    state too; left set, it would call a dead test's callback on every
    later native presentation."""
    import _dauntless_host as _h
    _h.presentation_set_observer(lambda kind, *args: None)
    assert _h.presentation_observer() is not None


def test_h4_the_presentation_observer_did_not_leak():
    import _dauntless_host as _h
    assert _h.presentation_observer() is None


def test_g3_a_particle_controller_is_left_registered():
    """The native particle registry (Stage 9+10 D3) is NOT in
    IN_FLIGHT_RESETS, as the Python list was not: conftest clears it through
    host_loop.reset_mission_state (particles.reset), as it did the list."""
    from engine.appc import particles
    c = particles.AnimTSParticleController()
    c.SetEffectLifeTime(5.0)
    particles.register(c)
    assert particles.active_count() == 1


def test_h3_the_particle_registry_did_not_leak():
    from engine.appc import particles
    assert particles.active_count() == 0


def test_i_cached_structure_part_labels_leak(monkeypatch):
    # The labels are C-held (Task 12 slice 3d): one is cached through the
    # real lookup, read back through the TEST-ONLY state readback.
    import _dauntless_host as _h
    from engine import host_io
    from engine.appc import hull_breakup
    monkeypatch.setattr(host_io, "structure_part_at", lambda iid, p: 0)
    assert hull_breakup.on_severed_part(object(), 77, (0.0, 0.0, 0.0),
                                        mask=1) is True
    assert 77 in _h.breakup_state()["part_labels"]


def test_j_the_structure_part_labels_did_not_leak():
    import _dauntless_host as _h
    assert _h.breakup_state()["part_labels"] == {}


def test_k_quickbattle_late_arrivals_leak():
    from engine.quickbattle import late_arrivals
    from engine.quickbattle.scenario import SpawnOrder
    order = SpawnOrder("g", "e", "Galor", "Galor", "Galor", None, None, "enemy",
                       "fore", 100.0, 0.5, warp_in_s=60.0)
    late_arrivals._pending[1] = {"orders": [(1, order)], "timer": -1}
    late_arrivals._qb = object()
    late_arrivals.set_rng(None)
    assert late_arrivals.pending_enemy_count() == 1


def test_l_the_quickbattle_late_arrivals_did_not_leak():
    from engine.quickbattle import late_arrivals
    assert late_arrivals.pending_enemy_count() == 0
    assert late_arrivals._qb is None
    assert late_arrivals._rng is not None


def test_g5_an_effect_drain_test_body_is_left_attached():
    """The effect drain's TEST-ONLY native body (Stage 9+10 Task D4,
    `effect_drain_set_test_body(kind)`), attached and never detached: left
    in place, it would swallow every later SPLASH."""
    import _dauntless_host as _h
    from engine.appc import effect_queue
    _h.effect_drain_set_test_body(effect_queue.SPLASH)
    assert _h.effect_drain_test_body_calls() == []


def test_h5_the_effect_drain_test_body_did_not_leak():
    import _dauntless_host as _h
    assert _h.effect_drain_test_body_calls() is None


def test_g6_hit_present_leaves_pending_wear_and_stamps():
    """HIT_PRESENT's native state (Stage 9+10 Task D5): a held phaser wear
    entry (holding its ship) and the three throttles' stamps; left behind,
    a later test's first hit would be throttled or flushed into a dead
    ship's entry."""
    import _dauntless_host as _h
    from engine.appc import effect_queue as eq
    from tests.helpers.sdk_ai_world import _equipped_ship
    from tests.helpers.effect_operands import hit_present_operands
    from engine.appc.math import TGPoint3
    ship = _equipped_ship(0.0, 0.0)
    _h.combat_effect_post(eq.HIT_PRESENT, *hit_present_operands(
        ship=ship, source=None, point=TGPoint3(0.0, 0.0, 0.0),
        normal=TGPoint3(0.0, 0.0, 1.0), damage=1.0, subsystem=None,
        absorbed_shields=0.0, absorbed_subsystem=0.0, absorbed_hull=1.0,
        sub_transition=None, has_instances=False, weapon_type="phaser",
        radius=0.15, persist_decal=True, allow_structural_wear=True,
        shield_point=None, tangent=None, decal_radius=None, decal_dent=0.0,
        single_impact=False, shield_radius=None))
    eq.boundary()
    th = _h.hit_present_throttles()
    assert th["audio"] and th["smoke"]


def test_h6_hit_present_state_did_not_leak():
    import _dauntless_host as _h
    assert _h.hit_present_throttles() == {"audio": {}, "decal": {},
                                          "smoke": {}}
    assert _h.hull_wear_pending() == []


def test_g7_leaves_hit_present_constants_pushed_from_a_patch(monkeypatch):
    """HIT_PRESENT's constants are pushed into C by hit_feedback.
    _install_native (Track D+E review Minor 6). A test that re-installs
    under a monkeypatch and never re-installs after (or fails before its
    `finally`) leaves C holding its values once the patch is undone."""
    from engine.appc import hit_feedback, hull_hit_smoke
    monkeypatch.setattr(hit_feedback, "SHIELD_IMPACT_INTENSITY", 9.5)
    monkeypatch.setattr(hull_hit_smoke, "SMOKE_EMIT_INTERVAL", 123.0)
    hit_feedback._install_native()
    assert hit_feedback.shield_impact_intensity("phaser") == 9.5


def test_h7_hit_present_constants_did_not_leak():
    from engine.appc import hit_feedback
    assert hit_feedback.shield_impact_intensity("phaser") == \
        hit_feedback.SHIELD_IMPACT_INTENSITY == 0.325


def test_g8_a_world_leaves_its_waypoint_registered():
    """Task 17 fix round 1: placement._waypoint_registry is cleared by
    host_loop.reset_sdk_globals (the mission swap), which the per-test
    reset never ran, so tests/helpers/sdk_ai_world's WP1 outlived its test
    and, through its containing set (the object record's keep, Task 8),
    pinned the set's ships and their AI trees -- conditions included --
    into the next test (test_native_combat_mirror's forget_rows case saw
    them after test_ai_native_objects' Defend walk)."""
    from engine.appc import placement
    from tests.helpers import sdk_ai_world
    sdk_ai_world.retire_previous_side()
    sdk_ai_world.world()
    assert "WP1" in placement._waypoint_registry


def test_h8_the_waypoint_registry_did_not_leak():
    from engine.appc import placement
    assert placement._waypoint_registry == {}
