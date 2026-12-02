# tests/unit/test_particles_registry.py
import _dauntless_host as _h
from engine.appc import particles as P
from engine.appc.particles import AnimTSParticleController


def _smoke(life=1.0, freq=0.05, eff=100.0):
    c = AnimTSParticleController()
    c.SetEmitLife(life); c.SetEmitFrequency(freq); c.SetEffectLifeTime(eff)
    c.CreateTarget("data/Textures/Effects/ExplosionB.tga")
    c.AddSizeKey(0.0, 1.0); c.AddAlphaKey(0.0, 0.5)
    return c


def test_effect_action_start_registers_stop_deregisters():
    P.reset()
    c = _smoke()
    action = P.EffectAction_Create(c)
    assert _h.particles_active_count() == 0
    action.Start()
    assert _h.particles_active_count() == 1
    action.Stop()
    assert _h.particles_active_count() == 0


def test_advance_ages_and_prunes_after_lifetime_and_death():
    P.reset()
    c = _smoke(life=1.0, eff=2.0)
    P.EffectAction_Create(c).Start()
    P.advance(1.0)
    assert _h.particles_active_count() == 1 and c._effect_age == 1.0
    P.advance(1.5)   # age 2.5 > EffectLifeTime 2.0 but particles live to 3.0
    assert _h.particles_active_count() == 1
    P.advance(1.0)   # age 3.5 > 3.0 => pruned
    assert _h.particles_active_count() == 0


def test_snapshot_unattached_emits_world_descriptor():
    P.reset()
    c = _smoke()
    c.SetEmitPositionAndDirection((1.0, 2.0, 3.0), (0.0, -1.0, 0.0))
    P.EffectAction_Create(c).Start()
    P.advance(0.1)
    descs = _h.particles_snapshot()
    assert len(descs) == 1
    d = descs[0]
    assert d["instance_id"] is None
    assert d["emit_pos"] == (1.0, 2.0, 3.0)
    assert d["emit_vel_world"] == (0.0, 0.0, 0.0)
    assert d["texture_path"].endswith("ExplosionB.tga")
    assert d["size_keys"] == [(0.0, 1.0)]
    assert d["effect_age"] == 0.1


def test_snapshot_attached_uses_resolver():
    """An emitter on a rendered ship is attached through the ship row's
    render instance (the session map's; Stage 9+10 D3), carrying the row's
    velocity; its emit position stays body-frame."""
    import App
    import _dauntless_host as _h
    from engine.appc.math import TGPoint3
    from tests.helpers import fake_instances
    P.reset()
    c = _smoke()
    pSet = App.SetClass_Create()
    ship = App.ShipClass_Create()
    pSet.AddObjectToSet(ship, "Carrier")
    ship.SetVelocity(TGPoint3(5.0, 0.0, 0.0))
    iid = _h.create_instance(0)
    try:
        fake_instances.make({ship: iid})
        c.SetEmitFromObject(ship)
        c.SetEmitPositionAndDirection((0.0, 1.0, 0.0), (0.0, -1.0, 0.0))
        P.EffectAction_Create(c).Start()
        P.advance(0.1)
        d = _h.particles_snapshot()[0]
    finally:
        P.reset()
        fake_instances.make({})
        _h.destroy_instance(iid)
    assert (d["instance_id"].index, d["instance_id"].generation) == \
        (iid.index, iid.generation)
    assert d["emit_vel_world"] == (5.0, 0.0, 0.0)
    assert d["emit_pos"] == (0.0, 1.0, 0.0)   # body-frame, resolved in the pass


def test_explosion_a_color_keys_get_brightness_boost():
    P.reset()
    c = _smoke()
    c.CreateTarget("data/Textures/Effects/ExplosionA.tga")
    c.AddColorKey(0.0, 1.0, 0.5, 0.25)
    P.EffectAction_Create(c).Start()
    d = _h.particles_snapshot()[0]
    assert d["color_keys"] == [(0.0, 2.0, 1.0, 0.5)]
    assert c._color_keys == [(0.0, 1.0, 0.5, 0.25)]  # stored keys untouched


def test_non_boosted_texture_color_keys_pass_through():
    P.reset()
    c = _smoke()   # ExplosionB — not in the brightness table
    c.AddColorKey(0.0, 1.0, 0.5, 0.25)
    P.EffectAction_Create(c).Start()
    d = _h.particles_snapshot()[0]
    assert d["color_keys"] == [(0.0, 1.0, 0.5, 0.25)]


def test_reset_clears_active():
    P.reset()
    P.EffectAction_Create(_smoke()).Start()
    assert _h.particles_active_count() == 1
    P.reset()
    assert _h.particles_active_count() == 0
