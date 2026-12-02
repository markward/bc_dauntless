"""Twins: the C break-up (native/src/host/rocks_native.h THE BREAK-UP)
holds copies of Python that stays live -- engine/rocks/stats.py size_hull
(REF_HULL, REF_RADIUS_GU) and engine/rocks/rock.py effective_radius
(camera_modes and minors still call it) -- and of the piece hull and mass,
whose Python reference is tests/helpers/rock_stats_twins.py. Change one, change both: each test here answers the Python with what
the C break-up made, so a retune of either side alone fails.
"""
import pytest

import _dauntless_host as _h

import App
from engine.appc.ships import ShipClass_Create
from engine.rocks import breakup, rock as rock_mod, stats
from tests.unit.test_rock_class import _make
from tests.helpers import rock_stats_twins

_SET = "RockTwins"


@pytest.fixture(autouse=True)
def _fresh():
    from engine.rocks import death
    death.reset()
    yield
    death.reset()
    if App.g_kSetManager.GetSet(_SET) is not None:
        App.g_kSetManager.DeleteSet(_SET)


def _in_set(rock, name):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, _SET)
    pSet.AddObjectToSet(rock, name)
    return pSet


def _hull_less(radius, mass=900.0):
    rock = ShipClass_Create("Twin")
    rock_mod.become_rock(rock)
    rock.SetRadius(radius)
    rock.SetMass(mass)
    assert rock.GetHull() is None
    return rock


def _majors(name, radius):
    majors = [p for p in breakup.plan(name, radius) if p.tier == "major"]
    names, i = [], 0
    for p in majors:
        if p.rank == "remnant":
            names.append("%s - Remnant" % name)
        else:
            i += 1
            names.append("%s-%d" % (name, i))
    assert majors
    return list(zip(names, majors))


def _break(rock, name):
    from engine.rocks import death
    pSet = _in_set(rock, name)
    _h.rock_death_break_up_body(rock, pSet, name, None)
    return pSet, death.drain_death_vfx()


@pytest.mark.parametrize("radius", [2.4, 4.0, 7.3])
def test_a_hull_less_rock_pieces_are_stats_size_hull_piece_hull_and_piece_mass(radius):
    rock = _hull_less(radius)
    pSet, _ = _break(rock, "Bare Rock")
    parent_max = stats.size_hull(rock_mod.effective_radius(rock))
    for name, p in _majors("Bare Rock", radius):
        piece = pSet.GetObject(name)
        assert piece is not None, name
        assert piece.GetHull().GetMaxCondition() == rock_stats_twins.piece_hull(parent_max, p.v_ratio)
        assert piece.GetMass() == rock_stats_twins.piece_mass(900.0, p.v_ratio)


def test_a_hulled_rock_pieces_are_stats_piece_hull():
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(4.0)
    rock.GetHull().GetProperty().SetMaxCondition(7300.0)
    pSet, _ = _break(rock, "Hull Rock")
    for name, p in _majors("Hull Rock", 4.0):
        piece = pSet.GetObject(name)
        assert piece.GetHull().GetMaxCondition() == rock_stats_twins.piece_hull(7300.0, p.v_ratio)
        assert piece.GetMass() == rock_stats_twins.piece_mass(rock.GetMass(), p.v_ratio)


def _base_scaled():
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(1.7)
    rock.SetScale(3.0)
    return rock


def _hull_radius_scaled():
    from tests.unit.test_rock_class import _make as make
    rock = make(App.GENUS_ASTEROID)       # base 0: the hull's 0.8
    rock.SetScale(5.5)
    return rock


def _bare():
    return _hull_less(2.2)


@pytest.mark.parametrize("make", [_base_scaled, _hull_radius_scaled, _bare],
                         ids=["base x scale", "hull radius x scale", "no hull"])
def test_the_break_up_radius_is_rock_effective_radius(make):
    rock = make()
    want = rock_mod.effective_radius(rock)
    _, vfx = _break(rock, "Radius Rock")
    assert len(vfx) == 1 and vfx[0].radius_gu == want
