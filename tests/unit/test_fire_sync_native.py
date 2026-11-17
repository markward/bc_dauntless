"""The FireScript target-subsystem sync is C (native App layer Stage 5b,
Task 7; spec docs/superpowers/specs/2026-11-16-native-app-stage5b-fire-
design.md B8, B4, B5, B9; plan P6).

``ai_driver._sync_fire_script_target_subsystem`` IS the host's
``fire_sync_target_subsystem`` (host_bindings.cc, namespace firesync): the
walk loads the module global by name (5a R8 ii), so it enters C with no
aitree edit. The Python ``def`` and ``_subsystem_belongs_to`` are frozen in
tests/helpers/fire_glue_oracle.py, and every comparison here is by EFFECT
(tests/helpers/fire_diff.py): the ships' rows and ``__dict__``s, the owned
``_target_subsystem`` / ``_target``, events, counters, the RNG streams.

The C body reads, as the Python did: the FireScript markers; ``pCodeAI``'s
``_ship`` for an ``ArtificialIntelligence`` (any other object has
``GetShip()`` called, P6); the id from ``ids._registry`` /
``_weak_registry``, a dead weak entry popped (B4); the target's ``_target``
and the 12 ``GetSubsystems`` slots for a ``ShipClass`` (any other ship has
its methods called); the ``_parent_ship`` / ``_parent_subsystem`` climb;
``subsystems_hidden`` natively (Task 6); and writes ``_target_subsystem``
only on change, as the NativeRefField's main-thread store (``__dict__`` and
the row, B5).

A TEST of our design throughout; the frozen Python body is the reference.
"""
from __future__ import annotations

import importlib
import sys
import weakref

import pytest

import App
from engine.appc import ai_driver
from engine.appc import native_combat as nc
from engine.appc.subsystems import CloakingSubsystem
from engine.core import ids
from engine.rocks import density, far_tier
from tests.helpers import fire_diff, fire_glue_oracle
from tests.helpers.attr_view import AttrView

_h = importlib.import_module("_dauntless_host")

SYNC_KEY = "ai_driver._sync_fire_script_target_subsystem"


@pytest.fixture(autouse=True)
def _reset():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


class _Renderer:
    """far_tier's renderer calls, recorded as nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: 0


class _Holder:
    """fire_diff labels a world's ``fires[i].inst`` (its ``__dict__`` is
    compared)."""

    def __init__(self, inst):
        self.inst = inst


class _NotFireScript:
    """A preprocessor without the FireScript marker."""

    def __init__(self, code_ai, sub_id):
        self.pCodeAI = code_ai
        self.idTargetedSubsystem = sub_id


class _ClassAttrId:
    """The marker, but idTargetedSubsystem only on the class."""
    lWeapons = []
    idTargetedSubsystem = None

    def __init__(self, code_ai):
        self.pCodeAI = code_ai


class _Gone:
    """A weakly referenced object, freed before the sync looks it up."""


def _fire_script(w):
    """The SDK FireScript on the Galaxy aiming at the Vorcha, wrapped and
    bound to its PreprocessingAI as the walk binds it."""
    import AI.Preprocessors as pp
    from engine.appc.ai import PreprocessingAI_Create
    w.node = PreprocessingAI_Create(w.galaxy, "Fire")
    w.node.SetPreprocessingMethod(pp.FireScript("Vorcha"), "Update")
    inst = w.node.GetPreprocessingInstance()
    assert type(inst).__name__ == "FireScript_NonLethal"
    return inst


def _shield(ship):
    return ship.GetShieldSubsystem()


def _lock(ship, sub):
    """The ship's lock, set as the engine sets it (SetTargetSubsystem)."""
    ship.SetTargetSubsystem(sub)


def _dead_id(mp):
    """An id whose weak entry is dead (its referent freed, the entry left:
    a weakref without the registry's cleanup callback)."""
    dead_id = ids.allocate_id()
    obj = _Gone()
    mp.setitem(ids._weak_registry, dead_id, weakref.ref(obj))
    del obj
    assert ids._weak_registry[dead_id]() is None
    return dead_id


def _push_tiles(w, tiles):
    """far_tier's own writer (_push_sources); undone at close."""
    far_tier._push_sources(_Renderer(), None, tiles)
    w.on_close.append(far_tier.reset)


def _sphere(centre, radius):
    return density.DiscSource(
        id=1, frame="t", centre_gu=tuple(centre), normal=(0.0, 0.0, 1.0),
        table=[], outer_fade_gu=0.0, scale_height_frac=0.0,
        scale_height_min_gu=0.0, families={"silicate": 1.0}, seed=1,
        shape="sphere", procedural=False, view_space=True,
        sphere_radius_gu=radius, sphere_edge_frac=0.2)


def _cloak(ship):
    cloak = ship.GetCloakingSubsystem()
    if cloak is None:
        cloak = CloakingSubsystem("Cloak")
        ship._cloaking_subsystem = cloak
    cloak._cloak_state = CloakingSubsystem.CLOAK_CLOAKED


def _row_target_subsystem(ship):
    """The ship row's `_target_subsystem`: REF_NONE / REF_UNREPRESENTABLE as
    the int, a handle as the object it names (labels compare by what it
    is)."""
    h = _h.combat_dump(ship.__dict__["_nslot"])["_target_subsystem"]
    return h if h < 0 else nc._registry.get(h)


#: scene -> (setup(w, mp) -> the inst to sync, expected lock label after).
def _scene_setup(scene, w, mp):
    w.galaxy.SetTarget("Vorcha")
    mp.setattr(App.g_kSetManager, "_rendered_set_name", w.tag)
    inst = _fire_script(w)
    shield = _shield(w.vorcha)
    if scene == "chosen":
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "stale_id":
        # An id naming no subsystem (the target ship itself).
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = w.vorcha.GetObjID()
    elif scene == "dead_id":
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = _dead_id(mp)
    elif scene == "never_registered_id":
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = 999999999
    elif scene == "other_ships_subsystem":
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = _shield(w.galaxy).GetObjID()
    elif scene == "no_back_link":
        # In the target's GetSubsystems, with no parent link to climb.
        shield._parent_ship = None
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "child_subsystem":
        # A phaser bank: its ship is found by the parent-subsystem climb.
        bank = w.vorcha.GetPhaserSystem().GetChildSubsystem(0)
        assert bank.__dict__.get("_parent_ship") is None
        inst.idTargetedSubsystem = bank.GetObjID()
    elif scene == "no_target":
        _lock(w.galaxy, shield)
        w.galaxy.SetTarget(None)
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "no_id":
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = None
    elif scene == "cloaked_target":
        _cloak(w.vorcha)
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "cloaked_target_no_id":
        _lock(w.galaxy, shield)
        _cloak(w.vorcha)
        inst.idTargetedSubsystem = None
    elif scene == "medium_hidden_target":
        loc = w.vorcha.GetWorldLocation()
        _push_tiles(w, [_sphere((loc.x, loc.y, loc.z), 100.0)])
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "nebula_hidden_target":
        loc = w.vorcha.GetWorldLocation()
        fire_diff.add_nebula(w, (loc.x, loc.y, loc.z))
        inst.idTargetedSubsystem = shield.GetObjID()
    elif scene == "no_change":
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = shield.GetObjID()
        # The row told something else than __dict__: a write would put the
        # shield back into it, so the row shows whether one was made.
        _h.combat_set_ref(w.galaxy.__dict__["_nslot"],
                          nc._fid("_target_subsystem"), nc.REF_NONE)
    elif scene == "not_a_firescript":
        _lock(w.galaxy, shield)
        inst = _NotFireScript(w.node, None)
    elif scene == "id_not_in_dict":
        _lock(w.galaxy, shield)
        inst = _ClassAttrId(w.node)
    else:
        raise AssertionError(scene)
    w.fires = [_Holder(inst)]
    return inst


def _build(scene):
    def build(mp):
        w = fire_diff.World(mp)
        w.sync_inst = _scene_setup(scene, w, mp)
        return w
    return build


def _sync_act(w, mp):
    ai_driver._sync_fire_script_target_subsystem(w.sync_inst)
    d = AttrView(w.galaxy)
    sub_id = getattr(w.sync_inst, "idTargetedSubsystem", None)
    return (d.get("_target_subsystem"), _row_target_subsystem(w.galaxy),
            sub_id in ids._weak_registry)


def _both(build, act, mutations=None):
    engine = fire_diff.run("engine", build, act)
    oracle = fire_diff.run("oracle", build, act, mutations=mutations)
    return engine, oracle


SCENES = ["chosen", "stale_id", "dead_id", "never_registered_id",
          "other_ships_subsystem", "no_back_link", "child_subsystem",
          "no_target", "no_id", "cloaked_target", "cloaked_target_no_id",
          "medium_hidden_target", "nebula_hidden_target", "no_change",
          "not_a_firescript", "id_not_in_dict"]

#: What each scene leaves as the Galaxy's lock (None: centre of hull).
_WANT = {"chosen": "shield", "no_back_link": "shield", "no_change": "shield",
         "not_a_firescript": "shield", "id_not_in_dict": "shield",
         "child_subsystem": "bank"}


@pytest.mark.parametrize("scene", SCENES)
def test_sync_effects_match_the_oracle(scene):
    engine, oracle = _both(_build(scene), _sync_act)
    assert engine == oracle, fire_diff.first_difference(engine, oracle)
    want = _WANT.get(scene)
    lock = engine["outcome"][1][0]
    if want is None:
        assert lock == ("NoneType", None), lock
    else:
        # (no_back_link's shield has no link: its label names no ship)
        ship = None if scene == "no_back_link" else "Vorcha"
        assert lock[0] == "sub" and lock[1] == ship, lock
        assert (lock[2] == "ShieldSubsystem") == (want == "shield"), lock
    if scene == "no_change":
        # No write: the row keeps what the scene put there.
        assert engine["outcome"][1][1] == ("int", nc.REF_NONE)


def test_the_dead_weak_entry_is_popped_like_python():
    engine, oracle = _both(_build("dead_id"), _sync_act)
    assert engine["outcome"] == oracle["outcome"]
    assert engine["outcome"][1][2] == ("bool", False)    # popped


def _missing_link(case):
    def build(mp):
        w = fire_diff.World(mp)
        w.galaxy.SetTarget("Vorcha")
        inst = _fire_script(w)
        shield = _shield(w.vorcha)
        _lock(w.galaxy, shield)
        inst.idTargetedSubsystem = shield.GetObjID()
        if case == "no_code_ai":
            inst.pCodeAI = None
        elif case == "ship_gone":
            # The AI's ship deleted between ticks: the node no longer has
            # one.
            w.node._ship = None
        elif case == "ship_left_its_set":
            w.set.RemoveObjectFromSet("Galaxy")
        elif case == "target_left_its_set":
            w.set.RemoveObjectFromSet("Vorcha")
        elif case == "freed_id":
            inst.idTargetedSubsystem = _dead_id(mp)
        else:
            raise AssertionError(case)
        w.fires = [_Holder(inst)]
        w.sync_inst = inst
        return w
    return build


@pytest.mark.parametrize("case", ["no_code_ai", "ship_gone",
                                  "ship_left_its_set", "target_left_its_set",
                                  "freed_id"])
def test_sync_with_missing_code_ai_or_freed_id_matches(case):
    """Review Focus 5: a missing pCodeAI or ship returns before any write;
    a freed id clears the lock (its dead weak entry popped)."""
    engine, oracle = _both(_missing_link(case), _sync_act)
    assert engine == oracle, fire_diff.first_difference(engine, oracle)
    lock = engine["outcome"][1][0]
    if case in ("no_code_ai", "ship_gone"):
        assert lock[0] == "sub", lock               # untouched
    if case == "freed_id":
        assert lock == ("NoneType", None)
        assert engine["outcome"][1][2] == ("bool", False)


# ── P6: foreign objects have their methods called ──────────────────────────

class _ForeignShip:
    """Not a ShipClass: the sync calls its methods (P6), logged."""

    def __init__(self, log, target, current):
        self.log, self.target, self.current = log, target, current

    def GetTarget(self):
        self.log.append("GetTarget")
        return self.target

    def GetTargetSubsystem(self):
        self.log.append("GetTargetSubsystem")
        return self.current

    def SetTargetSubsystem(self, s):
        self.log.append(("SetTargetSubsystem", s))
        self.current = s


class _ForeignTarget:
    """Not a ShipClass: its GetSubsystems is called."""

    def __init__(self, log, subs):
        self.log, self.subs = log, subs

    def GetSubsystems(self):
        self.log.append("GetSubsystems")
        return list(self.subs)


class _ForeignCodeAI:
    """Not an ArtificialIntelligence: GetShip() is called."""

    def __init__(self, log, ship):
        self.log, self.ship = log, ship

    def GetShip(self):
        self.log.append("GetShip")
        return self.ship


@pytest.mark.parametrize("target_kind", ["foreign", "ship"])
def test_foreign_code_ai_and_ship_have_their_methods_called(target_kind):
    def build(mp):
        w = fire_diff.World(mp)
        w.log = []
        shield = _shield(w.vorcha)
        shield._parent_ship = None             # found through GetSubsystems
        target = (_ForeignTarget(w.log, [shield]) if target_kind == "foreign"
                  else w.vorcha)
        ship = _ForeignShip(w.log, target, None)
        inst = _fire_script(w)
        inst.pCodeAI = _ForeignCodeAI(w.log, ship)
        inst.idTargetedSubsystem = shield.GetObjID()
        w.fires = [_Holder(inst)]
        w.sync_inst = inst
        w.ship = ship
        return w

    def act(w, mp):
        ai_driver._sync_fire_script_target_subsystem(w.sync_inst)
        return list(w.log), w.ship.current

    engine, oracle = _both(build, act)
    assert engine == oracle, fire_diff.first_difference(engine, oracle)
    calls, current = engine["outcome"][1]
    assert calls[0] == ("str", "GetShip")
    assert current[0] == "sub"


# ── The port ────────────────────────────────────────────────────────────────

def test_sync_is_a_builtin_under_its_name():
    assert ai_driver._sync_fire_script_target_subsystem is \
        _h.fire_sync_target_subsystem
    assert not hasattr(ai_driver, "_subsystem_belongs_to")
    assert SYNC_KEY in fire_glue_oracle.PORTED
    assert "ai_driver._subsystem_belongs_to" in fire_glue_oracle.PORTED
    assert "fire_sync_target_subsystem" in nc._REQUIRED_BINDINGS


def test_the_differential_catches_a_mutated_sync():
    """The oracle side runs the frozen body: a wrong one is seen."""
    mutation = {SYNC_KEY: [
        ("    if ship.GetTargetSubsystem() is not chosen:\n"
         "        ship.SetTargetSubsystem(chosen)\n",
         "    if ship.GetTargetSubsystem() is not chosen:\n"
         "        ship.SetTargetSubsystem(None)\n")]}
    engine, oracle = _both(_build("chosen"), _sync_act, mutations=mutation)
    assert engine != oracle


def test_sync_enters_no_python_frame_on_a_stock_ship():
    """A stock FireScript, its AI, a ShipClass firer and target, every row:
    the sync (a lock chosen, then a cloaked target clearing it) makes no
    Python call at all, and pushes the engine context (B11)."""
    seen = []

    def profiled_sync(w):
        def prof(frame, event, arg):
            if event == "call":
                seen.append((frame.f_code.co_filename, frame.f_code.co_name))
        sys.setprofile(prof)
        try:
            ai_driver._sync_fire_script_target_subsystem(w.sync_inst)
        finally:
            sys.setprofile(None)

    def act(w, mp):
        profiled_sync(w)
        first = AttrView(w.galaxy).get("_target_subsystem")
        _cloak(w.vorcha)
        profiled_sync(w)
        return (first, AttrView(w.galaxy).get("_target_subsystem"),
                [_h.native_context()])

    run = fire_diff.run("engine", _build("chosen"), act)
    first, after, contexts = run["outcome"][1]
    assert first[0] == "sub" and after == ("NoneType", None)
    assert seen == []
    assert contexts == [("NoneType", None)]       # popped on return
    assert nc.counts()["fire_fallbacks"] == dict.fromkeys(
        nc.counts()["fire_fallbacks"], 0)


def test_the_sync_pushes_the_engine_context():
    """Inside the sync, a Python call it makes (a foreign ship's method)
    sees native_context() == "engine" (B11)."""
    def build(mp):
        w = fire_diff.World(mp)
        inst = _fire_script(w)
        w.contexts = []

        class Ship(_ForeignShip):
            def GetTarget(self):
                w.contexts.append(_h.native_context())
                return None
        inst.pCodeAI = _ForeignCodeAI([], Ship([], None, None))
        inst.idTargetedSubsystem = None
        w.fires = [_Holder(inst)]
        w.sync_inst = inst
        return w

    def act(w, mp):
        ai_driver._sync_fire_script_target_subsystem(w.sync_inst)
        return list(w.contexts)

    run = fire_diff.run("engine", build, act)
    assert run["outcome"][1] == [("str", "engine")]


def test_the_fire_scene_takes_no_hidden_fallback():
    """The seeded fire scenes push far_tier's tiles through its own writer,
    so the sync's native subsystems_hidden answers every call (B13; Task 6
    review, j0)."""
    for seed in range(6):
        fire_diff.run("engine", fire_diff.fire_scene(seed),
                      fire_diff.fire_scene_steps(4))
        fallbacks = nc.counts()["fire_fallbacks"]
        hidden = {k: n for k, n in fallbacks.items() if k.startswith("hidden_")}
        assert hidden == dict.fromkeys(hidden, 0), (seed, hidden)
