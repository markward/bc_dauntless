from engine.appc import particles as P
from engine.appc.particles import AnimTSParticleController


def test_build_particle_render_data_snapshots_active():
    """The frame's particle feed (host_loop's _build_particle_render_data
    until Stage 9+10 D3; now native_combat.vfx_feed's, read back through
    particles_feed_debug) carries every active controller."""
    from engine.appc import native_combat
    from tests.helpers.viewed_set import viewed_set, release_viewed_set
    P.reset()
    c = AnimTSParticleController()
    c.SetEmitPositionAndDirection((1.0, 0.0, 0.0), (0.0, -1.0, 0.0))
    c.CreateTarget("data/Textures/Effects/ExplosionB.tga")
    c.AddSizeKey(0.0, 1.0)
    # Attached to the viewed set's effect root, as the SDK attaches effects:
    # the world-anchored particle feed carries only the viewed frame.
    c.AttachEffect(viewed_set().GetEffectRoot())
    P.EffectAction_Create(c).Start()
    P.advance(0.1)
    try:
        data = native_combat.particles_feed_debug()
    finally:
        release_viewed_set()
    assert len(data) == 1
    assert data[0]["emit_pos"] == (1.0, 0.0, 0.0)
    assert data[0]["texture_path"].endswith("ExplosionB.tga")


def test_object_exploding_registers_real_debris_sparks():
    """ObjectExploding now routes CreateDebrisSparks through the real
    SparkParticleController_Create (Task 5).  Confirms the A2 death-debris
    gap is closed end-to-end: at least one SparkParticleController is active
    after the full death cascade fires.

    The sparks live in the final-explosion sub-sequence, which the delay-aware
    TGSequence schedules at fTotalLifeLeft - 2.5 s of game time
    (fTotalLifeLeft is randomly 5.0-14.9 s), so the test must advance
    g_kTimerManager past the worst case before asserting."""
    import App
    import Effects
    from engine.appc import particles as P
    from engine.appc.particles import SparkParticleController
    from tests.unit.test_particles_death_probe import FakeObject, _advance_game_time

    P.reset()
    fake = FakeObject()
    Effects.ObjectExploding(fake)
    _advance_game_time(15.0)
    assert any(isinstance(c, SparkParticleController) for c in P.active()), (
        f"Expected at least one SparkParticleController in P.active(), "
        f"got: {[type(c).__name__ for c in P.active()]}"
    )
