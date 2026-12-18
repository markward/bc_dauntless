"""The launch's TEST-ONLY registration observer (checkpoint A sweep A8a;
native/src/host/weapons_native.cc THE REGISTER OBSERVER).

``projectiles.register`` is C (torpedoes_native.h register_torpedo). Its one
C caller, the launch (SPAWN's delivery, a tube's torpedo or a pulse
cannon's bolt), asks ``spawn_set_register_observer``'s observer first. With
one set, the registration is ``observer(args, body)`` INSTEAD: ``args`` the
``(torpedo, kset)`` SPAWN registers with, ``body`` the binding. Pinned here,
per launch kind: one call per launch with those arguments, the module
attribute not consulted, the body registering the torpedo (in flight, named,
in its source's set) when the observer calls it, and nothing of it when the
observer does not.
"""
import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.projectiles import Torpedo
from tests.helpers import event_posts
from tests.helpers import k0_fight
from tests.helpers import register_spy
from tests.helpers.p2_weapon_scenes import DUEL


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def world(monkeypatch):
    w = k0_fight.World(monkeypatch, True, "spawn_register_seam", DUEL)
    try:
        yield w
    finally:
        w.close()


def _launched(mp):
    """The launches' own events, in post order: a tube's ET_TORPEDO_FIRED
    (source: the torpedo), a pulse shot's ET_WEAPON_FIRED (source: the
    cannon)."""
    out = []

    def add_event(evt, _orig):
        t = evt.GetEventType()
        if t == App.ET_TORPEDO_FIRED and isinstance(evt.GetSource(), Torpedo):
            out.append(("tube", evt.GetSource()))
        elif t == App.ET_WEAPON_FIRED and evt.GetSource() is not None and \
                type(evt.GetSource()).__name__ == "PulseWeapon":
            out.append(("pulse", evt.GetSource()))
        return _orig(evt)
    event_posts.observe(mp, add_event)
    return out


def _fire(world, kind):
    if kind == "tube":
        world.ships["Galaxy"].GetTorpedoSystem().StartFiring(
            world.ships["Vorcha"])
    else:
        world.ships["Vorcha"].GetPulseWeaponSystem().StartFiring(
            world.ships["Galaxy"])


@pytest.mark.parametrize("call_through", [True, False])
@pytest.mark.parametrize("kind", ["tube", "pulse"])
def test_the_register_observer_stands_in_for_each_spawn(
        world, monkeypatch, kind, call_through):
    patched = []
    monkeypatch.setattr(projectiles, "register",
                        lambda *a, **k: patched.append(a))
    seen, bodies = [], []

    def observer(args, body):
        # Records only: an assertion in here would raise inside the
        # launch. The test asserts on ``seen`` / ``bodies`` after.
        seen.append(args)
        bodies.append(body)
        if call_through:
            body(*args)
    launched = _launched(monkeypatch)
    register_spy.install(monkeypatch, observer)
    _fire(world, kind)
    for _t in range(60):
        if launched:
            break
        world.tick()
    assert launched and {k for k, _ in launched} == {kind}, launched
    assert len(seen) == len(launched), (seen, launched)
    assert patched == []
    assert all(b is _h.torpedo_register for b in bodies)
    ship = world.ships["Galaxy" if kind == "tube" else "Vorcha"]
    for (torp, kset), (_k, src) in zip(seen, launched):
        assert type(torp) is Torpedo
        # The fire-time set K1 held for the launch: the source ship's.
        assert kset is ship.GetContainingSet() and kset is not None
        if kind == "tube":
            assert torp is src
        if call_through:
            assert torp in projectiles._active
            assert torp.GetName() == "Torpedo %d" % torp._id
            assert torp.GetContainingSet() is ship.GetContainingSet()
        else:
            assert torp not in projectiles._active
            assert torp.GetContainingSet() is None


def test_the_seam_clears_with_no_argument_or_none(world, monkeypatch):
    """``spawn_set_register_observer()`` and ``(None)`` turn the seam off:
    the next launch registers through the C body, not the observer."""
    seen = []
    launched = _launched(monkeypatch)
    try:
        _h.spawn_set_register_observer(
            lambda args, body: (seen.append(args), body(*args)))
        _h.spawn_set_register_observer()
        _h.spawn_set_register_observer(
            lambda args, body: (seen.append(args), body(*args)))
        _h.spawn_set_register_observer(None)
        _fire(world, "tube")
        for _t in range(60):
            if launched:
                break
            world.tick()
    finally:
        _h.spawn_set_register_observer(None)
    assert launched
    assert seen == []
    assert all(t in projectiles._active for _k, t in launched)


def test_a_non_callable_observer_is_refused():
    with pytest.raises(TypeError):
        _h.spawn_set_register_observer(3)


def test_the_helper_reaches_python_callers_and_is_undone(world):
    """register_spy.before / after: the seam AND the module attribute, in
    order around the real registration; ``mp.undo()`` takes both away."""
    order = []
    mp = pytest.MonkeyPatch()
    try:
        register_spy.before(mp, lambda t, *a: order.append(
            ("before", t in projectiles._active)))
        register_spy.after(mp, lambda t, *a: order.append(
            ("after", t in projectiles._active)))
        t = Torpedo()
        projectiles.register(t)                 # a Python caller
        assert order == [("before", False), ("after", True)]
        del order[:]
        launched = _launched(mp)
        _fire(world, "tube")
        for _t in range(60):
            if launched:
                break
            world.tick()
        assert launched
        assert order[:2] == [("before", False), ("after", True)], order
        assert len(order) == 2 * len(launched)
    finally:
        mp.undo()
    assert projectiles.register is _h.torpedo_register
    del order[:]
    projectiles.register(Torpedo())
    assert order == []


def test_clear_in_flight_clears_the_seam_and_the_helpers_slot(monkeypatch):
    """tests/helpers/in_flight.py IN_FLIGHT_RESETS turns the seam off AND
    the helper's slot: a later install on the same MonkeyPatch, undone,
    leaves no observer."""
    from tests.helpers import headless_mission
    inner = pytest.MonkeyPatch()
    try:
        register_spy.install(inner, lambda args, body: body(*args))
        headless_mission.clear_in_flight()
        assert register_spy._REGISTER.fn is None
        register_spy.install(inner, lambda args, body: body(*args))
    finally:
        inner.undo()
    assert register_spy._REGISTER.fn is None
