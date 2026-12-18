"""The rock death's VFX queue is a C ring (T20 slice 20-R3b; native/src/
host/rocks_native.h THE DEATH VFX RING): the break-up pushes the spec it
builds through death.DeathVfxSpec (read at the call), the cap
death.kMaxQueuedSpecs is read at each push (the oldest dropped past it),
death.drain_death_vfx is the C drain, and rock_death_reset empties it.
"""
import pytest

import _dauntless_host as _h

import App
from tests.unit.test_rock_class import _make


@pytest.fixture(autouse=True)
def _fresh():
    from engine.rocks import death
    death.reset()
    yield
    death.reset()


def test_the_queue_names_are_the_c_ring():
    from engine.rocks import death
    assert death.drain_death_vfx is _h.rock_death_drain_vfx
    for gone in ("_vfx_specs", "_enqueue"):
        assert gone not in vars(death), gone


def test_a_rock_death_pushes_the_spec_it_builds_at_the_call(monkeypatch):
    from engine.rocks import death
    made = []
    real = death.DeathVfxSpec

    def spec(*a):
        made.append(real(*a))
        return made[-1]
    monkeypatch.setattr(death, "DeathVfxSpec", spec)
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(0.8)
    rock.SetTranslateXYZ(1.0, 2.0, 3.0)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "VfxRing")
    try:
        pSet.AddObjectToSet(rock, "Ring Rock")
        death.begin(rock)
        got = death.drain_death_vfx()
        assert len(made) == 1 and len(got) == 1 and got[0] is made[0]
        assert got[0].loc == (1.0, 2.0, 3.0) and got[0].pSet is pSet
        assert death.drain_death_vfx() == []
    finally:
        App.g_kSetManager.DeleteSet("VfxRing")


def test_a_pushed_spec_is_drained_as_pushed_in_order():
    a, b = object(), object()
    _h.rock_death_test_push_vfx(a)
    _h.rock_death_test_push_vfx(b)
    got = _h.rock_death_drain_vfx()
    assert len(got) == 2 and got[0] is a and got[1] is b
    assert _h.rock_death_drain_vfx() == []


@pytest.mark.parametrize("cap, kept", [(2, [1, 2]), (0, []), (-1, [])])
def test_the_cap_is_read_at_each_push_and_the_oldest_go(monkeypatch, cap, kept):
    from engine.rocks import death
    specs = [object() for _ in range(3)]
    monkeypatch.setattr(death, "kMaxQueuedSpecs", cap)
    for s in specs:
        _h.rock_death_test_push_vfx(s)
    got = death.drain_death_vfx()
    assert [specs.index(g) for g in got] == kept


def test_a_raised_cap_keeps_what_a_lower_one_left(monkeypatch):
    from engine.rocks import death
    specs = [object() for _ in range(3)]
    monkeypatch.setattr(death, "kMaxQueuedSpecs", 1)
    _h.rock_death_test_push_vfx(specs[0])
    _h.rock_death_test_push_vfx(specs[1])
    monkeypatch.setattr(death, "kMaxQueuedSpecs", 5)
    _h.rock_death_test_push_vfx(specs[2])
    assert [specs.index(g) for g in death.drain_death_vfx()] == [1, 2]


def test_rock_death_reset_empties_the_ring():
    from engine.rocks import death
    _h.rock_death_test_push_vfx(object())
    _h.rock_death_reset()
    assert death.drain_death_vfx() == []
    _h.rock_death_test_push_vfx(object())
    death.reset()
    assert death.drain_death_vfx() == []


@pytest.mark.parametrize("name, args", [
    ("rock_death_test_push_vfx", (object(),)),
    ("rock_death_drain_vfx", ()),
    ("rock_death_reset", ()),
])
def test_the_ring_refuses_off_main_first(monkeypatch, name, args):
    from tests.helpers import main_thread
    held = object()
    _h.rock_death_test_push_vfx(held)
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError) as e:
            getattr(_h, name)(*args)
    assert str(e.value).startswith(name + ":"), e.value
    assert "main thread" in str(e.value)
    got = _h.rock_death_drain_vfx()
    assert len(got) == 1 and got[0] is held


def test_a_spec_one_arm_left_is_gone_after_the_arms_clear():
    """20-R3b review Y (T20 slice 20-Xb): THE DEATH VFX RING is cleared
    between a test's arms too (in_flight.IN_FLIGHT_RESETS, which
    headless_mission.clear_in_flight runs), not only between tests."""
    from tests.helpers import headless_mission
    left = object()
    _h.rock_death_test_push_vfx(left)
    headless_mission.clear_in_flight()
    assert _h.rock_death_drain_vfx() == []
