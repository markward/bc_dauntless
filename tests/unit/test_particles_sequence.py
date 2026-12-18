"""Tests for TGSequence timed-action engine + EffectController + CreateWeaponExplosion.

Step 3 of feat/particle-backend-a2-explosion-plume.
"""
import _dauntless_host as _h
import pytest
from engine.appc import particles as P
from engine.appc.particles import EffectAction_Create, AnimTSParticleController


@pytest.fixture(autouse=True)
def _clean_timer_manager():
    """Tests here advance App.g_kTimerManager to fire delayed sequence
    children. The timer manager is a process-global shared with every other
    test module, so stale pending timers left by earlier tests would fire
    during our tick loop and inflate the active-controller count. Clear it
    (and the accumulated game-time) before and after each test so the tick
    loop only ever sees timers this test created. Mirrors test_loop.py."""
    import App
    App.g_kTimerManager._timers.clear()
    App.g_kTimerManager._time = 0.0
    yield
    App.g_kTimerManager._timers.clear()
    App.g_kTimerManager._time = 0.0


def _ctrl():
    c = AnimTSParticleController()
    c.CreateTarget("data/Textures/Effects/ExplosionA.tga")
    c.AddSizeKey(0.0, 1.0)
    return c


def test_sequence_starts_immediate_children_on_start():
    P.reset()
    # TGSequence_Create comes from App (actions.py) via the normal import path.
    import App
    seq = App.TGSequence_Create()
    seq.AddAction(EffectAction_Create(_ctrl()))
    seq.AddAction(EffectAction_Create(_ctrl()))
    assert _h.particles_active_count() == 0
    seq.Start()
    assert _h.particles_active_count() == 2   # both delay-0 children started


def test_sequence_fires_delayed_child_after_delay():
    """A child added with a delay does NOT start until the delay elapses on
    the game-time timer manager; the immediate child starts at once."""
    P.reset()
    import App
    seq = App.TGSequence_Create()
    seq.AddAction(EffectAction_Create(_ctrl()))                          # t=0
    seq.AddAction(EffectAction_Create(_ctrl()),
                  App.TGAction_CreateNull(), 0.5)                        # t=0.5
    seq.Start()
    assert _h.particles_active_count() == 1  # only the immediate child started
    for _ in range(int(round(0.6 / (1.0 / 60.0)))):
        App.g_kTimerManager.tick(1.0 / 60.0)
    assert _h.particles_active_count() == 2  # delayed child started after 0.5s


def test_effect_controller_high():
    assert P.EffectController_GetEffectLevel() == P.EffectController.HIGH


def test_effect_controller_constants():
    # Task 8: BC measured values (q13 dump), not the old sequential 0/1/2.
    assert P.EffectController.LOW == 1
    assert P.EffectController.MEDIUM == 2
    assert P.EffectController.HIGH == 3
    assert P.EffectController.HIGH > P.EffectController.MEDIUM
    assert P.EffectController.MEDIUM > P.EffectController.LOW


def test_app_effect_controller_bindings():
    """App.EffectController and App.EffectController_GetEffectLevel must exist."""
    import App
    assert App.EffectController.HIGH == 3
    assert App.EffectController_GetEffectLevel() == App.EffectController.HIGH


def test_create_weapon_explosion_runs_unmodified():
    """Effects.CreateWeaponExplosion must run unmodified and register >=1 real
    controller, with no stub rows for the infra we made real."""
    import App
    import Effects
    App._stub_tracker.clear()
    App._stub_tracker.set_mission("test_create_weapon_explosion")
    P.reset()

    class FakeNode:
        pass

    class FakeTarget:
        def GetNode(self):
            return FakeNode()

    class FakeEvent:
        def GetTargetObject(self):
            return FakeTarget()

        def GetObjectHitPoint(self):
            return (0.0, 0.0, 0.0)

        def GetObjectHitNormal(self):
            return (0.0, 1.0, 0.0)

    action = Effects.CreateWeaponExplosion(1.0, 1.0, FakeEvent())
    action.Start()

    # At least one real explosion controller is now live
    assert _h.particles_active_count() >= 1, (
        "Expected >=1 active controllers after Start(), got "
        f"{_h.particles_active_count()}"
    )

    # The infra we implemented must NOT appear as stubs
    names = {row[0] for row in App._stub_tracker.report()}
    assert "TGSequence_Create" not in names, (
        "TGSequence_Create still hitting stub tracker — it should be real"
    )
    assert "AnimTSParticleController_Create" not in names, (
        "AnimTSParticleController_Create still hitting stub tracker"
    )
    assert "EffectController_GetEffectLevel" not in names, (
        "EffectController_GetEffectLevel still hitting stub tracker"
    )
    assert "ExplosionPlumeController_Create" not in names, (
        "ExplosionPlumeController_Create still hitting stub tracker"
    )
    assert "EffectAction_Create" not in names, (
        "EffectAction_Create still hitting stub tracker"
    )


def test_explosion_sheet_autodetected_for_all_effects_callers():
    """Every emitter targeting the stock ExplosionA/B sheets must carry the
    8x8 atlas grid automatically — SDK Effects callers (weapon hits, smoke)
    never declare it, and a 1x1 grid billboards the whole 64-cell sheet."""
    import Effects
    P.reset()

    class FakeNode:
        pass

    class FakeTarget:
        def GetNode(self):
            return FakeNode()

    class FakeEvent:
        def GetTargetObject(self):
            return FakeTarget()

        def GetObjectHitPoint(self):
            return (0.0, 0.0, 0.0)

        def GetObjectHitNormal(self):
            return (0.0, 1.0, 0.0)

    action = Effects.CreateWeaponExplosion(1.0, 1.0, FakeEvent())
    action.Start()

    sheet_descs = [d for d in _h.particles_snapshot()
                   if "Explosion" in d.get("texture_path", "")]
    assert sheet_descs, "weapon explosion registered no Explosion* emitters"
    for d in sheet_descs:
        assert (d["atlas_cols"], d["atlas_rows"]) == (8, 8), (
            f"{d['texture_path']} billboarding the full sheet "
            f"(grid {d['atlas_cols']}x{d['atlas_rows']})"
        )
    P.reset()
