"""The contact distance refresh is C (native App layer Stage 11+12 Task E2;
spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §8
E2 and §9 R5).

``_h.contacts_refresh(contacts, observer)`` re-measures every record's
``surface_gu`` from the transform store and builds each new record the way
``dataclasses.replace`` would. These pin what the native builder rests on
(``Contact``'s shape), and what it returns: an absent ship's record is the
SAME object, a planet's record is KEPT (today's ``ship_positions_in`` lists
ships only; Mark ruling M1), a measured record equals ``replace``'s in every
field and type.
"""
from __future__ import annotations

import dataclasses

import _dauntless_host as _h
import pytest

import App

from engine.appc.perception import Contact
from tests.helpers import contact_refresh_scenes as scenes

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_contacts_refresh_native.py::"
    "test_a_split_distance_refresh_takes_pow_not_sqrt":
        "test_contacts_refresh_native.py::"
        "test_a_split_distance_refresh_is_the_deleted_pythons",
})


def _scene():
    w = scenes.World()
    a = scenes.make_set("A")
    b = scenes.make_set("B")
    obs = scenes.ship(w, a, "Player", (0.0, 0.0, 0.0), radius=2.0)
    alpha = scenes.ship(w, a, "Alpha", (10.0, 0.0, 0.0), radius=1.0)
    big = scenes.ship(w, a, "Big", (30.0, 4.0, 0.0), radius=80.0)
    haven = scenes.planet(w, a, "Haven", (500.0, 0.0, 0.0), 120.0)
    other = scenes.ship(w, b, "Elsewhere", (5.0, 0.0, 0.0), radius=1.0)
    w.observer = obs
    w.contacts = tuple(scenes.contact(o, k) for k, o in enumerate(
        (alpha, big, haven, other)))
    return w, (alpha, big, haven, other)


def _end():
    App.g_kSetManager.ClearRenderedSet()
    App.g_kSetManager.DeleteAllSets()


def test_contact_shape_allows_copy():
    """The native builder copies a record's fields instead of calling
    ``replace``: sound only for a frozen dataclass with no ``__post_init__``,
    no ``InitVar`` and every field ``init=True``."""
    assert dataclasses.is_dataclass(Contact)
    assert Contact.__dataclass_params__.frozen
    assert not hasattr(Contact, "__post_init__")
    fields = dataclasses.fields(Contact)
    assert fields and all(f.init for f in fields)
    assert not [f for f in fields if f._field_type is not dataclasses._FIELD]
    assert not hasattr(Contact, "__slots__")


def test_absent_ship_keeps_same_record_object():
    try:
        w, (alpha, big, haven, other) = _scene()
        alpha.GetContainingSet().RemoveObjectFromSet("Alpha")
        got = _h.contacts_refresh(w.contacts, w.observer)
        assert got is not w.contacts
        assert got[0] is w.contacts[0]
        assert got[1] is not w.contacts[1]
    finally:
        _end()


def test_planet_record_kept():
    """A planet is in no ship list: its record object comes back
    unchanged (M1: today's behaviour, not a re-measure)."""
    try:
        w, (alpha, big, haven, other) = _scene()
        got = _h.contacts_refresh(w.contacts, w.observer)
        assert got[2] is w.contacts[2]
        assert got[2].surface_gu == 1002.0
        assert got[3] is w.contacts[3]  # another set's ship
    finally:
        _end()


def test_records_equal_dataclasses_replace():
    try:
        w, (alpha, big, haven, other) = _scene()
        got = _h.contacts_refresh(w.contacts, w.observer)
        expect = {
            alpha: 10.0 - 1.0,
            big: 0.0,  # inside its own radius
        }
        for k, ship in ((0, alpha), (1, big)):
            old = w.contacts[k]
            want = dataclasses.replace(old, surface_gu=expect[ship])
            assert got[k] == want
            assert type(got[k]) is Contact
            for f in dataclasses.fields(Contact):
                a, b = getattr(got[k], f.name), getattr(want, f.name)
                assert type(a) is type(b), f.name
            assert got[k].__dict__.keys() == want.__dict__.keys()
            with pytest.raises(dataclasses.FrozenInstanceError):
                got[k].surface_gu = 1.0
        assert isinstance(got, tuple)
    finally:
        _end()


def _has_materialised_dict(obj) -> bool:
    """True when *obj*'s attributes live in a real instance dict rather than
    CPython's inline values. The collector visits a materialised dict as one
    referent and inline values one by one, so this reads the layout without
    touching ``__dict__`` (which would itself materialise the dict)."""
    import gc
    return any(isinstance(r, dict) for r in gc.get_referents(obj))


def test_measured_records_keep_inline_attribute_values():
    """A refreshed record is built the way ``dataclasses.replace`` builds one,
    down to the attribute layout: its fields stay CPython's inline values,
    never a materialised instance dict. A dict-backed record loses 3.11's
    inline-value attribute reads; every reader of the contact list (the
    target menu rows, the sensors panel) paid ~1.7x per field read
    (perf-register SIG-258)."""
    try:
        w, (alpha, big, haven, other) = _scene()
        want = dataclasses.replace(w.contacts[0], surface_gu=1.0)
        assert not _has_materialised_dict(want)  # the reference layout
        got = _h.contacts_refresh(w.contacts, w.observer)
        for k in (0, 1):
            assert got[k] is not w.contacts[k]  # measured, newly built
            assert not _has_materialised_dict(got[k]), k
    finally:
        _end()


def test_early_returns_hand_back_the_tuple():
    try:
        w, _ = _scene()
        assert _h.contacts_refresh(w.contacts, None) is w.contacts
        assert _h.contacts_refresh((), w.observer) == ()
    finally:
        _end()


def test_extra_attribute_is_dropped_like_replace():
    """P-21: the record is built from the dataclass FIELDS, so a non-field
    attribute on the old record is dropped exactly as
    ``dataclasses.replace`` drops it."""
    try:
        w, (alpha, big, haven, other) = _scene()
        c = w.contacts[0]
        object.__setattr__(c, "stray", 7)
        got = _h.contacts_refresh((c,), w.observer)[0]
        want = dataclasses.replace(c, surface_gu=got.surface_gu)
        assert not hasattr(want, "stray")
        assert not hasattr(got, "stray")
        assert got == want and vars(got) == vars(want)
    finally:
        _end()


def _frozen_refresh(contacts, observer):
    """A frozen copy of the deleted perception.refresh_distances body
    (ca70fd81b): _surface_gu + dataclasses.replace, positions read from the
    ships' world locations (the transform store's doubles)."""
    ox, oy, oz = observer.GetWorldLocation().x, observer.GetWorldLocation().y, \
        observer.GetWorldLocation().z
    out = []
    for c in contacts:
        p = c.ship.GetWorldLocation()
        dx, dy, dz = p.x - ox, p.y - oy, p.z - oz
        d = (dx * dx + dy * dy + dz * dz) ** 0.5
        r = c.ship.GetRadius()
        out.append(dataclasses.replace(
            c, surface_gu=d - r if d > r else 0.0))
    return tuple(out)


def _hexrow(rec):
    return tuple(v.hex() if isinstance(v, float) else v
                 for v in (getattr(rec, f.name)
                           for f in dataclasses.fields(rec)))


def test_randomized_differential_against_the_deleted_body_hex():
    """F-1: seeded random positions and radii (tiny, huge, d == r exactly,
    zero) against a frozen copy of the deleted Python body; every field of
    every record equal, floats by .hex()."""
    import random
    rng = random.Random(1112)
    try:
        w = scenes.World()
        a = scenes.make_set("A")
        obs = scenes.ship(w, a, "Player", (1.5, -2.25, 0.125), radius=2.0)
        ships = []
        mags = (1e-9, 1e-3, 1.0, 37.5, 1e4, 1e7, 1e12)
        for k in range(60):
            m = rng.choice(mags)
            pos = tuple(rng.uniform(-m, m) for _ in range(3))
            r = rng.choice((0.0, 1e-9, rng.uniform(0, m), 5.0, 1e9))
            ships.append(scenes.ship(w, a, "S%d" % k, pos, radius=r))
        # d == r exactly: a 3-4-5 offset from the observer, radius 5.
        ships.append(scenes.ship(w, a, "Edge", (4.5, 1.75, 0.125), radius=5.0))
        # d just inside / outside, and exactly on the observer.
        ships.append(scenes.ship(w, a, "On", (1.5, -2.25, 0.125), radius=0.0))
        contacts = tuple(scenes.contact(s, k) for k, s in enumerate(ships))
        got = _h.contacts_refresh(contacts, obs)
        want = _frozen_refresh(contacts, obs)
        assert len(got) == len(want) == len(contacts)
        for g, x in zip(got, want):
            assert type(g) is type(x)
            assert _hexrow(g) == _hexrow(x)
    finally:
        _end()


def test_a_field_entry_is_held_across_its_kind_read():
    """The record builder reads each field's kind (`_field_type`), which
    can run Python for a record type that is not a real dataclass; that
    read may empty the fields dict. The entry being read is held across it
    (checkpoint A sweep A9a item 4): its key is alive and is the field."""
    import gc
    import weakref

    class Key(str):
        pass

    seen = {}

    class Field:
        @property
        def _field_type(self):
            Record.__dataclass_fields__.clear()
            gc.collect()
            seen["alive"] = seen["key"]() is not None
            return dataclasses._FIELD

    class Record:
        __dataclass_fields__ = {}

        def __init__(self, ship):
            self.ship = ship
            self.surface_gu = 0.0

    key = Key("surface_gu")
    seen["key"] = weakref.ref(key)
    Record.__dataclass_fields__[key] = Field()
    del key
    try:
        w, (alpha, big, haven, other) = _scene()
        got = _h.contacts_refresh((Record(alpha),), w.observer)[0]
        assert seen["alive"] is True
        assert type(got) is Record and got.surface_gu == 10.0 - 1.0
    finally:
        _end()


def test_a_split_distance_refresh_takes_pow_not_sqrt():
    """The clean-frame refresh's surface distance (contacts_refresh.cc
    surface_gu) is `dist_sq ** 0.5` as the deleted Python's `_surface_gu`
    (cb::py_pow), never a sqrt fold: at a point whose squared length splits
    libm pow and sqrt (150.00051679996932, 3, 0) the refreshed distance is
    the Python's bit for bit (T20 slice 20-Xa fix round 1; 20-Xa reviews
    X I-2 / Y I-4, Y's probe)."""
    import math
    from engine import host_loop
    from engine.appc import contact_index
    from engine.appc.sets import SetClass
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem
    from engine.core.game import Game, _set_current_game
    from tests.helpers import beam_vectors as bv
    from tests.helpers import sub_members as _sm
    contact_index.reset()
    App._reset_target_menu_singleton()
    menu = App.STTargetMenu_CreateW("Targets")
    pset = SetClass()
    player = ShipClass_Create("Galaxy")
    player.SetName("player")
    player.SetTranslateXYZ(0.0, 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    player.SetSensorSubsystem(sensors)
    pset.AddObjectToSet(player, "player")
    alpha = ShipClass_Create("Galaxy")
    alpha.SetName("Alpha")
    alpha.SetTranslateXYZ(100.0, 0.0, 0.0)
    pset.AddObjectToSet(alpha, "Alpha")
    game = Game()
    game.SetPlayer(player)
    _set_current_game(game)
    try:
        host_loop._pump_contacts(menu, player)
        host_loop._pump_contacts(menu, player)
        pt = (150.00051679996932, 3.0, 0.0)
        d2 = pt[0] * pt[0] + pt[1] * pt[1]
        assert d2 ** 0.5 != math.sqrt(d2)           # the input splits
        alpha.SetTranslateXYZ(*pt)
        host_loop._pump_contacts(menu, player)
        got = menu.surface_gu_to(alpha, player)
        # Held to the frozen Python's _surface_gu (recorded in
        # tests/fixtures/sensor_vectors.json.gz).
        bv.answers("sensor", bv.case_name(), [float(got).hex()])
    finally:
        _set_current_game(None)
