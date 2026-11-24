"""Checkpoint A sweep A8a (Ruling OVR-1 option A, OVR-20: "no module-
attribute lookup of a function that is C"): native callers that looked a C
function up by name now call it directly; a patch of the module attribute
changes Python callers only.

Covered here (each pin: the patch is NOT called, the C body DID run, and a
Python caller reaches the patch):
  * B1: the launch (SPAWN's delivery, weapons_native.cc) registers through
    torpedoes::register_torpedo, never ``projectiles.register``. (A test
    that watches the launch's registrations sets its observer:
    tests/helpers/register_spy.py.)
"""
import pytest

import App
import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import projectiles
from engine.appc.projectiles import Torpedo
from tests.helpers import event_posts
from tests.helpers import k0_fight
from tests.helpers.p2_weapon_scenes import DUEL


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


@pytest.fixture
def world(monkeypatch):
    w = k0_fight.World(monkeypatch, True, "checkpoint_a_c_lookups", DUEL)
    try:
        yield w
    finally:
        w.close()


# ── B1: projectiles.register ────────────────────────────────────────────────

def test_the_spawn_registers_through_the_c_body_not_the_module_patch(
        world, monkeypatch):
    patched = []
    monkeypatch.setattr(projectiles, "register",
                        lambda *a, **k: patched.append(a))
    entered, fired = [], []

    def add_event(evt, _orig):
        t = evt.GetEventType()
        if t == App.ET_TORPEDO_ENTERED_SET:
            entered.append(evt.GetDestination())
        elif t == App.ET_TORPEDO_FIRED and isinstance(evt.GetSource(),
                                                      Torpedo):
            fired.append(evt.GetSource())
        return _orig(evt)
    event_posts.observe(monkeypatch, add_event)
    galaxy = world.ships["Galaxy"]
    galaxy.GetTorpedoSystem().StartFiring(world.ships["Vorcha"])
    for _t in range(60):
        if fired:
            break
        world.tick()
    assert fired, "no tube launch"
    assert patched == []
    for torp in fired:
        # The C body ran: in flight, named by its id, in its source's set,
        # its ENTERED_SET posted.
        assert torp in projectiles._active
        assert torp.GetName() == "Torpedo %d" % torp._id
        assert torp.GetContainingSet() is galaxy.GetContainingSet()
        assert any(e is torp for e in entered)
    t = Torpedo()
    projectiles.register(t)                     # a Python caller
    assert patched == [(t,)]
    assert t not in projectiles._active


# ── OD-9: a C++ exception inside a direct call ──────────────────────────────
#
# No binding boundary (THE GUARD, cxx_errors.h) stands between a C++ throw
# in a C body and its direct C caller; cxx_errors::call_direct translates
# it as that boundary does. A fault point at the top of each body throws
# inside the direct call: the caller raises what the binding raises for the
# same fault.

_KINDS = {"bad_alloc": (), "out_of_range": ("an OD-9 probe", "out_of_range")}
_ERRORS = {"bad_alloc": MemoryError, "out_of_range": IndexError}


def _raises(name, kind, call):
    """(type, str) of what ``call`` raises with ``name`` armed."""
    _h.cxx_set_fault(name, *_KINDS[kind])
    try:
        with pytest.raises(Exception) as e:
            call()
    finally:
        _h.cxx_set_fault(None)
    return type(e.value), str(e.value)


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_cxx_exception_in_the_launchs_registration_is_the_bindings_error(
        world, kind):
    """SPAWN's direct register_torpedo throws: the launch raises the
    binding's error, out of the tick that delivers it."""
    torps = world.ships["Galaxy"].GetTorpedoSystem()

    def launch():
        torps.StartFiring(world.ships["Vorcha"])
        for _t in range(60):
            world.tick()
    got = _raises("torpedo.register", kind, launch)
    want = _raises("torpedo.register", kind,
                   lambda: _h.torpedo_register(Torpedo()))
    assert want[0] is _ERRORS[kind]
    assert got == want
