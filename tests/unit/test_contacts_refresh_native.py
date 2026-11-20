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
