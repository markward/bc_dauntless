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
  * B2: the death walk's remove (death_native.cc) broadcasts the delete
    through objects::broadcast_deleted, never
    ``objects.broadcast_object_deleted``.
  * B3: a torpedo's expiry and the registry's reset (torpedoes_native.cc)
    release its ids through objects::release_ids, never
    ``objects.release_ids``.
  * B4: forgetting a deleted torpedo (objects_native.cc forget_deleted_all)
    takes it out of flight through torpedoes::forget_torpedo, never
    ``projectiles.forget``.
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
from tests.helpers import ship_members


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



# ── B2: objects.broadcast_object_deleted (the death walk's remove) ─────────

_DELETE_SEEN = []


def _delete_handler(pObject, pEvent):
    _DELETE_SEEN.append(pEvent.GetDestination())


def _ship_in_a_set(monkeypatch, name):
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import HullSubsystem
    pset = App.SetClass_Create()
    pset.SetName("A8a")
    monkeypatch.setitem(App.g_kSetManager._sets, "A8a", pset)
    ship = ShipClass()
    ship_members.put(ship, _hull=HullSubsystem("H"))
    ship.GetHull().SetMaxCondition(1000.0)
    pset.AddObjectToSet(ship, name)
    return pset, ship


def test_the_death_remove_broadcasts_through_the_c_body_not_the_module_patch(
        monkeypatch):
    from engine.appc import objects, ship_death
    from engine.appc.ships import ShipClass
    patched = []
    monkeypatch.setattr(objects, "broadcast_object_deleted", patched.append)
    pset, ship = _ship_in_a_set(monkeypatch, "Bart")
    del _DELETE_SEEN[:]
    ship.AddPythonFuncHandlerForInstance(
        App.ET_DELETE_OBJECT_PUBLIC, __name__ + "._delete_handler")
    oid = ship.GetObjID()
    assert App.TGObject_GetTGObjectPtr(oid) is ship
    ship_death._remove(ship)                    # _h.death_remove
    assert patched == []
    # The C body ran: marked gone, its notice delivered once, its id
    # released (forgotten), and out of its set.
    assert _h.object_is_deleted(ship)
    assert _DELETE_SEEN == [ship]
    assert App.TGObject_GetTGObjectPtr(oid) is None
    assert pset.GetObject("Bart") is None
    other = ShipClass()
    objects.broadcast_object_deleted(other)     # a Python caller
    assert patched == [other]
    assert not _h.object_is_deleted(other)


# ── B3: objects.release_ids (a torpedo's expiry, the registry's reset) ─────

def _registered():
    t = Torpedo()
    projectiles.register(t)
    return t, t.GetObjID()


@pytest.mark.parametrize("how", ["expire", "reset"])
def test_a_torpedos_ids_are_released_through_the_c_body_not_the_module_patch(
        monkeypatch, how):
    from engine.appc import objects
    patched = []
    monkeypatch.setattr(objects, "release_ids", patched.append)
    t, oid = _registered()
    assert t in projectiles._active
    assert App.TGObject_GetTGObjectPtr(oid) is t
    if how == "expire":
        projectiles.expire(t)                   # _h.torpedo_expire
    else:
        projectiles.reset()                     # _h.torpedo_reset
    assert patched == []
    assert t not in projectiles._active
    assert App.TGObject_GetTGObjectPtr(oid) is None     # the C body ran
    u, uid = _registered()
    objects.release_ids(u)                      # a Python caller
    assert patched == [u]
    assert App.TGObject_GetTGObjectPtr(uid) is u


# ── B4: projectiles.forget (objects.forget_deleted of a torpedo) ───────────

def test_a_deleted_torpedo_is_forgotten_through_the_c_body_not_the_patch(
        monkeypatch):
    from engine.appc import objects
    patched = []
    monkeypatch.setattr(projectiles, "forget", patched.append)
    t, _oid = _registered()
    assert t in projectiles._active
    objects.forget_deleted(t)                   # _h.object_forget_deleted
    assert patched == []
    assert t not in projectiles._active         # the C body ran
    u, _uid = _registered()
    projectiles.forget(u)                       # a Python caller
    assert patched == [u]
    assert u in projectiles._active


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


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_cxx_exception_in_the_death_removes_broadcast_is_the_bindings_error(
        monkeypatch, kind):
    """The death walk's remove calls broadcast_deleted directly: a throw
    in it is the binding's error, raised out of ship_death._remove."""
    from engine.appc import ship_death
    from engine.appc.ships import ShipClass
    _pset, ship = _ship_in_a_set(monkeypatch, "Bart")
    got = _raises("objects.broadcast_deleted", kind,
                  lambda: ship_death._remove(ship))
    want = _raises("objects.broadcast_deleted", kind,
                   lambda: _h.object_broadcast_deleted(ShipClass()))
    assert want[0] is _ERRORS[kind]
    assert got == want


@pytest.mark.parametrize("kind", sorted(_KINDS))
@pytest.mark.parametrize("how", ["expire", "reset"])
def test_a_cxx_exception_in_a_torpedos_release_ids_is_the_bindings_error(
        how, kind):
    t, _oid = _registered()
    call = projectiles.expire if how == "expire" else (
        lambda _t: projectiles.reset())
    got = _raises("objects.release_ids", kind, lambda: call(t))
    u, _uid = _registered()
    want = _raises("objects.release_ids", kind,
                   lambda: _h.object_release_ids(u))
    assert want[0] is _ERRORS[kind]
    assert got == want


@pytest.mark.parametrize("kind", sorted(_KINDS))
def test_a_cxx_exception_in_a_deleted_torpedos_forget_is_the_bindings_error(
        kind):
    from engine.appc import objects
    t, _oid = _registered()
    got = _raises("torpedo.forget", kind, lambda: objects.forget_deleted(t))
    u, _uid = _registered()
    want = _raises("torpedo.forget", kind, lambda: _h.torpedo_forget(u))
    assert want[0] is _ERRORS[kind]
    assert got == want
