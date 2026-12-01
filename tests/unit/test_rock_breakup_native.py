"""The rock break-up and its ghosting are C (T20 slice 20-R3a;
native/src/host/rocks_native.h THE BREAK-UP, rock_ghosts.h THE GHOSTING):
the deleted Python (tests/helpers/rock_breakup_oracle.py, frozen, deleted
since) is the specification: its scenes, everything the break-up made,
were recorded as tests/fixtures/rock_plan_vectors.json.gz (one stream per
test, tests/helpers/answer_stream.py; C runtime phase 2 hygiene slice
2.12), and
the C break-up is held to them scene for scene.
"""
import pytest

import _dauntless_host as _h

import App
from engine.appc import collision_state
from engine.appc.math import TGMatrix3, TGPoint3
from tests.helpers import answer_stream as ans
from tests.helpers import rock_members
from tests.helpers import swallow_observer
from tests.unit.test_rock_class import _make

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_rock_breakup_native.py::"
    "test_break_up_is_the_recorded_break_up_scene_for_scene":
        "test_rock_breakup_native.py::"
        "test_break_up_is_the_deleted_python_scene_for_scene",
    "test_rock_breakup_native.py::test_the_ghosting_is_the_recorded_ghosting":
        "test_rock_breakup_native.py::"
        "test_the_ghosting_is_the_deleted_python",
})

_SET = "RockBreakNative"


@pytest.fixture(autouse=True)
def _stream(request):
    yield from ans.stream(request, "rock_plan", "break-up")


@pytest.fixture(autouse=True)
def _fresh():
    from engine.rocks import death
    death.reset()
    yield
    death.reset()
    _drop_set()


def _drop_set():
    for name in (_SET, _SET + " B"):
        if App.g_kSetManager.GetSet(name) is not None:
            App.g_kSetManager.DeleteSet(name)


def _set(name=_SET):
    pSet = App.g_kSetManager.GetSet(name)
    if pSet is None:
        pSet = App.SetClass_Create()
        App.g_kSetManager.AddSet(pSet, name)
    return pSet


def _rock(radius=1.6, name="Rock 5b", vel=(5.0, 0.0, 0.0), scale=None,
          loc=(0.0, 0.0, 0.0), rot=0.0, pset=None):
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(radius)
    if scale is not None:
        rock.SetScale(scale)
    rock.SetTranslateXYZ(*loc)
    if rot:
        m = TGMatrix3()
        m.MakeRotation(rot, TGPoint3(0.3, 0.4, 0.866))
        rock.SetMatrixRotation(m)
    pSet = pset or _set()
    pSet.AddObjectToSet(rock, name)
    rock.SetVelocity(TGPoint3(*vel))
    return rock, pSet


def _h3(p):
    return (p.x.hex(), p.y.hex(), p.z.hex())


def _hex(v):
    if isinstance(v, float):
        return v.hex()
    if isinstance(v, (tuple, list)):
        return tuple(_hex(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, _hex(x)) for k, x in v.items()))
    return v


def _trace(monkeypatch, scene):
    """The C break-up of `scene()`'s rock: everything it made, in order."""
    from engine.rocks import death, minors
    rows = []
    with monkeypatch.context() as mp:
        swallow_observer.intercept(
            mp, lambda ctx, e: rows.append(("swallow", ctx, type(e).__name__)))
        free0 = len(minors._pending_free)
        death.drain_death_vfx()
        rock, pSet, name, killer = scene()
        before = {id(o) for o in pSet.GetObjectList()}
        _h.rock_death_break_up(rock, pSet, name, killer)
    made = [o for o in pSet.GetObjectList() if id(o) not in before]
    labels = {id(rock): "rock", id(killer): "killer"}
    for i, p in enumerate(made):
        labels[id(p)] = "piece%d" % i
        rows.append(("piece", p.GetName(), type(p).__name__,
                     p.GetRadius().hex(), _h3(p.GetWorldLocation()),
                     _h3(p.GetVelocityTG()), _h3(p.GetAngularVelocityTG()),
                     p.GetWorldRotation().as_tuple(),
                     p.IsTargetable(), p.IsScannable(), p.IsHailable(),
                     rock_members.generation(p), rock_members.family(p),
                     "_rock_generation" in vars(p), "_rock_family" in vars(p),
                     p.GetMass().hex(), p.GetHull().GetMaxCondition().hex()))
    everyone = [rock] + made + ([killer] if killer is not None else [])
    ids = {o.GetObjID(): labels.get(id(o), "?") for o in everyone}
    for o in everyone:
        rows.append(("mask", labels[id(o)],
                     sorted(ids.get(i, i) for i in
                            collision_state.disabled_ids(o))))
    rows.append(("ghosts", [(labels.get(id(e["a"])), labels.get(id(e["b"])),
                             e["time_left"].hex())
                            for e in death.ghost_entries()]))
    for s in minors._pending_free[free0:]:
        rows.append(("cloud", s.rock_name, s.pSet is pSet, _hex(s.p0),
                     _hex(s.velocity), s.t0.hex(), s.family,
                     _hex(s.halo_radius_gu), [_hex(d) for d in s.debris]))
    for v in death.drain_death_vfx():
        rows.append(("vfx", _hex(v.loc), v.radius_gu.hex(), v.pSet is pSet))
    return rows


def _plain(**kw):
    def scene():
        rock, pSet = _rock(**kw)
        return rock, pSet, rock.GetName(), None
    return scene


def _planet_killer():
    from engine.appc.planet import Planet
    rock, pSet = _rock()
    p = Planet(50.0)
    p.SetTranslateXYZ(60.0, 0.0, 0.0)
    pSet.AddObjectToSet(p, "Killer Planet")
    return rock, pSet, rock.GetName(), p


def _ship_killer(static):
    def scene():
        rock, pSet = _rock()
        ship = _make(App.GENUS_SHIP)
        if static:
            ship.SetStatic(1)
        ship.SetTranslateXYZ(60.0, 1.0, -2.0)
        pSet.AddObjectToSet(ship, "Killer Ship")
        return rock, pSet, rock.GetName(), ship
    return scene


def _killer_elsewhere():
    """An immovable killer in no set: its frame is not comparable."""
    rock, pSet = _rock()
    ship = _make(App.GENUS_SHIP)
    ship.SetStatic(1)
    return rock, pSet, rock.GetName(), ship


def _self_killer():
    rock, pSet = _rock()
    return rock, pSet, rock.GetName(), rock


def _name_taken():
    rock, pSet = _rock(radius=4.0)
    pSet.AddObjectToSet(_make(App.GENUS_SHIP), rock.GetName() + " - Remnant")
    return rock, pSet, rock.GetName(), None


def _generation_one():
    rock, pSet = _rock(radius=3.0)
    rock_members.set_generation(rock, 1)
    rock_members.set_family(rock, "carbonaceous")
    return rock, pSet, rock.GetName(), None


def _untargetable():
    rock, pSet = _rock(radius=8.0)
    rock.SetTargetable(0)
    rock.SetScannable(0)
    return rock, pSet, rock.GetName(), None


_SCENES = {
    "big": _plain(radius=1.6),
    "large": _plain(radius=8.0, rot=0.7, loc=(10.0, -3.0, 2.5)),
    "small": _plain(radius=0.6),
    "scaled": _plain(radius=0.8, scale=5.0),
    "resting": _plain(radius=2.5, vel=(0.0, 0.0, 0.0)),
    "planet killer": _planet_killer,
    "static ship killer": _ship_killer(True),
    "moving ship killer": _ship_killer(False),
    "killer elsewhere": _killer_elsewhere,
    "self killer": _self_killer,
    "name taken": _name_taken,
    "generation one": _generation_one,
    "untargetable": _untargetable,
}


@pytest.mark.parametrize("scene", sorted(_SCENES))
def test_break_up_is_the_recorded_break_up_scene_for_scene(monkeypatch, scene):
    got = _trace(monkeypatch, _SCENES[scene])
    ans.hold("trace", got)


def _ghost_trace(make):
    """death._ghost (the C body) over `make()`'s objects: the masks and
    the ghost table."""
    from engine.rocks import death
    objs = make()
    death._ghost(objs)
    labels = {id(o): "o%d" % i for i, o in enumerate(objs)}
    ids = {o.GetObjID(): labels[id(o)] for o in objs if hasattr(o, "GetObjID")}
    rows = [sorted(ids.get(i, i) for i in collision_state.disabled_ids(o))
            for o in objs if collision_state.key_of(o) is not None]
    rows.append([(labels[id(e["a"])], labels[id(e["b"])], e["time_left"].hex())
                 for e in death.ghost_entries()])
    return rows


def _ghost_objs():
    from engine.appc.planet import Planet
    rocks = [_rock(name="G%d" % i)[0] for i in range(3)]
    return rocks + [Planet(10.0)]


def test_the_ghosting_is_the_recorded_ghosting():
    got = _ghost_trace(_ghost_objs)
    ans.hold("trace", got)


def test_the_names_are_the_c_entries():
    from engine.rocks import death
    assert death._ghost is _h.rock_death_ghost_body
    for gone in ("_break_up", "_set_pairs", "_is_immovable", "_killer_centre",
                 "_game_time"):
        assert gone not in vars(death), gone


def test_the_python_callees_are_read_at_the_call(monkeypatch):
    """RockClass_Create, register_free_cloud, FreeCloudSpec, DeathVfxSpec
    and the clock stay Python callees named at the call: a patch of each is
    the one called."""
    from engine.rocks import death, minors, rock as rock_mod
    import App as app
    made, clouds, cloud_specs, vfx_specs = [], [], [], []
    real_create = rock_mod.RockClass_Create
    real_cloud_spec = minors.FreeCloudSpec
    real_vfx_spec = death.DeathVfxSpec

    def create(*a, **k):
        made.append(k["name"])
        return real_create(*a, **k)

    def cloud_spec(*a):
        cloud_specs.append(real_cloud_spec(*a))
        return cloud_specs[-1]

    def vfx_spec(*a):
        vfx_specs.append(real_vfx_spec(*a))
        return vfx_specs[-1]
    monkeypatch.setattr(rock_mod, "RockClass_Create", create)
    monkeypatch.setattr(minors, "register_free_cloud", clouds.append)
    monkeypatch.setattr(minors, "FreeCloudSpec", cloud_spec)
    monkeypatch.setattr(death, "DeathVfxSpec", vfx_spec)
    monkeypatch.setattr(app.g_kUtopiaModule, "GetGameTime", lambda: 123.5)
    rock, pSet = _rock(radius=4.0, name="Callee Rock")
    _h.rock_death_break_up(rock, pSet, "Callee Rock", None)
    assert made and made[0] == "Callee Rock - Remnant"
    assert len(clouds) == 1 and clouds[0].t0 == 123.5
    assert len(cloud_specs) == 1 and clouds[0] is cloud_specs[0]
    drained = death.drain_death_vfx()
    assert len(vfx_specs) == 1 and len(drained) == 1 and drained[0] is vfx_specs[0]


def test_an_override_on_the_rock_is_not_asked():
    from engine.appc.ships import ShipClass
    rock, pSet = _rock(radius=4.0, name="Loud Rock")

    class _Loud(ShipClass):
        pass

    def loud(self, *a, **k):
        raise AssertionError("override asked")
    rock.__class__ = _Loud
    for name in ("GetWorldLocation", "GetWorldRotation", "GetVelocityTG",
                 "GetHull", "GetMass", "GetScale", "GetBaseRadius",
                 "IsTargetable", "IsScannable", "IsHailable"):
        setattr(_Loud, name, loud)
    _h.rock_death_break_up(rock, pSet, "Loud Rock", None)
    assert pSet.GetObject("Loud Rock - Remnant") is not None


def test_break_up_refuses_off_main(monkeypatch):
    """The thread first, in each entry, before anything is read or made."""
    from engine.rocks import death, minors
    from tests.helpers import main_thread
    rock, pSet = _rock(radius=4.0, name="Off Rock")
    clouds = len(minors._pending_free)
    assert death.drain_death_vfx() == []
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        for call, entry in (
                (lambda: _h.rock_death_break_up(rock, pSet, "Off Rock", None),
                 "rock death break-up"),
                (lambda: _h.rock_death_break_up_body(rock, pSet, "Off Rock",
                                                     None),
                 "rock_death_break_up_body"),
                (lambda: _h.rock_death_ghost([rock]), "rock death ghost"),
                (lambda: _h.rock_death_ghost_body([rock]),
                 "rock_death_ghost_body")):
            with pytest.raises(RuntimeError) as e:
                call()
            assert str(e.value).startswith(entry + ":"), e.value
            assert "main thread" in str(e.value)
    assert pSet.GetObject("Off Rock - Remnant") is None
    assert _h.ghosts_entries() == []
    assert (death.drain_death_vfx(), len(minors._pending_free)) == ([], clouds)


def test_a_piece_factory_that_moves_the_rock_row_lands_every_read(monkeypatch):
    """RockClass_Create is Python that grows the Object table: the break-up
    reads the rock again after it (the second piece copies the moved
    row's flags)."""
    from engine.appc.objects import DamageableObject
    from engine.rocks import rock as rock_mod
    from tests.helpers import row_growth
    rock, pSet = _rock(radius=8.0, name="Grow Rock")
    rock.SetScannable(0)
    mover = row_growth.Mover(0, _h.handle_of(rock), DamageableObject)
    real_create = rock_mod.RockClass_Create

    def create(*a, **k):
        if not mover.moved:
            mover._move()
        return real_create(*a, **k)
    monkeypatch.setattr(rock_mod, "RockClass_Create", create)
    _h.rock_death_break_up(rock, pSet, "Grow Rock", None)
    assert mover.moved
    pieces = [o for o in pSet.GetObjectList() if o is not rock]
    assert len(pieces) > 1
    assert all(p.IsScannable() == 0 for p in pieces)
