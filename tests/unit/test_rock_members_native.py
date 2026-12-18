"""A rock's family and generation are members of its native record (T20
slice 20-R3b; native/src/host/rocks_native.h THE ROCK MEMBERS): no
instance attribute holds them, RockClass_Create writes the family, the C
break-up writes each piece's generation, and the parked record carries
both across a lost row.
"""
import pytest

import _dauntless_host as _h

import App
from engine.appc.ships import ShipClass_Create
from tests.helpers import rock_members
from tests.unit.test_rock_class import _make


def _no_attributes(obj):
    return "_rock_family" not in vars(obj) and "_rock_generation" not in vars(obj)


def test_rockclass_create_writes_the_family_into_the_record():
    from engine.rocks.rock import RockClass_Create
    r = RockClass_Create(1.6, family="icy", seed="x", name="Member Rock")
    assert rock_members.family(r) == "icy"
    assert rock_members.generation(r) == 0
    assert _no_attributes(r)


def test_an_object_never_written_reads_the_defaults():
    ship = ShipClass_Create("Plain")
    assert (rock_members.family(ship), rock_members.generation(ship)) == ("silicate", 0)
    assert _no_attributes(ship)


def test_a_write_reads_back_and_leaves_no_attribute():
    rock = _make(App.GENUS_ASTEROID)
    rock_members.set_family(rock, "carbonaceous")
    rock_members.set_generation(rock, 3)
    assert (rock_members.family(rock), rock_members.generation(rock)) == ("carbonaceous", 3)
    assert _no_attributes(rock)


def test_the_break_up_writes_each_piece_generation_into_its_record():
    from engine.rocks import death
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(4.0)
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "MemberBreak")
    try:
        pSet.AddObjectToSet(rock, "Member 5b")
        death.begin(rock)
        remnant = pSet.GetObject("Member 5b - Remnant")
        assert remnant is not None
        assert rock_members.generation(remnant) == 1
        assert _no_attributes(remnant)
    finally:
        death.reset()
        App.g_kSetManager.DeleteSet("MemberBreak")


def test_the_members_park_with_the_record():
    from engine.appc import native_combat
    from tests.helpers.rowless import forget_row
    rock = _make(App.GENUS_ASTEROID)
    rock_members.set_family(rock, "icy")
    rock_members.set_generation(rock, 1)
    forget_row(rock)
    assert _h.handle_of(rock) is None
    assert (rock_members.family(rock), rock_members.generation(rock)) == ("icy", 1)
    rock_members.set_family(rock, "metallic")          # a parked write
    native_combat.register(rock, "Object")
    assert _h.handle_of(rock) is not None
    assert (rock_members.family(rock), rock_members.generation(rock)) == ("metallic", 1)


@pytest.mark.parametrize("name, args", [
    ("rock_set_family", ("icy",)),
    ("rock_test_set_generation", (2,)),
])
def test_the_writers_refuse_off_main_first(monkeypatch, name, args):
    from tests.helpers import main_thread
    rock = _make(App.GENUS_ASTEROID)
    before = (rock_members.family(rock), rock_members.generation(rock))
    with monkeypatch.context() as mp:
        main_thread.off_main(mp)
        with pytest.raises(RuntimeError) as e:
            getattr(_h, name)(rock, *args)
        # The thread first: refused before the arguments are looked at.
        with pytest.raises(RuntimeError):
            getattr(_h, name)(object(), object())
    assert str(e.value).startswith(name + ":"), e.value
    assert "main thread" in str(e.value)
    assert (rock_members.family(rock), rock_members.generation(rock)) == before


@pytest.mark.parametrize("call", [
    lambda o: _h.rock_family(o),
    lambda o: _h.rock_generation(o),
    lambda o: _h.rock_set_family(o, "icy"),
    lambda o: _h.rock_test_set_generation(o, 1),
])
def test_an_object_that_is_no_objectclass_is_refused(call):
    class _Fake:
        _rock_family = "icy"
    with pytest.raises(TypeError):
        call(_Fake())


def test_a_family_that_is_no_str_is_refused():
    rock = _make(App.GENUS_ASTEROID)
    with pytest.raises(TypeError):
        _h.rock_set_family(rock, 7)
    assert rock_members.family(rock) == "silicate"


def test_the_halo_reads_the_record_family():
    from engine.rocks import minor_dials as md
    from engine.rocks import minors
    rock = _make(App.GENUS_ASTEROID)
    rock.SetRadius(4.0)
    rock_members.set_family(rock, "icy")
    spec = minors.halo_spec(rock, iid=1)
    assert spec is not None and spec.family == md.FAMILY_INDEX["icy"]
