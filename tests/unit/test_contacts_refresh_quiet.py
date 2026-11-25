"""A contact refresh over stock ships enters no Python frame (native App
layer Stage 11+12 Task E2; spec docs/superpowers/specs/2026-11-20-native-
app-stage11-12-design.md §8 E2, §12; checkpoint A sweep R1).

``_h.contacts_refresh`` reads the observer's position and each ship's from
the transform store, each radius from the ship's record and the observer's
set from its record. ``sys.setprofile`` sees every Python frame entered
while it runs: none, even for a record type it has never seen (the field
names come from the type's ``__dataclass_fields__``, read in C). An
instance ``GetTranslate``, ``GetRadius`` or ``GetContainingSet`` changes
Python callers only: native reads the store and the record (the
``GetTranslate`` honour left method_table.h's list at T19b part B slice S5).
The control: an observer that is no ObjectClass has no record, so its
position is ``subsystems._get_xyz``'s, which the profile sees, and counted
(``contacts_refresh_counts``).
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from typing import ClassVar

import _dauntless_host as _h
import App

from engine.appc.math import TGPoint3
from engine.appc.perception import Contact
from tests.helpers import contact_refresh_scenes as scenes


def _entered(contacts, observer):
    fn = _h.contacts_refresh
    inside = [False]
    entered = []

    def profile(frame, event, arg):
        if event == "c_call" and arg is fn:
            inside[0] = True
        elif event in ("c_return", "c_exception") and arg is fn:
            inside[0] = False
        elif event == "call" and inside[0]:
            entered.append(frame.f_code.co_name)

    sys.setprofile(profile)
    try:
        out = fn(contacts, observer)
    finally:
        sys.setprofile(None)
    return entered, out


class _Observer:
    """An observer that is no ObjectClass: a set and a position, in Python."""

    def __init__(self, pset):
        self._set = pset

    def GetContainingSet(self):
        return self._set

    def GetTranslate(self):
        return TGPoint3(1.0, 0.0, 0.0)


def _fleet(w):
    a = scenes.make_set("A")
    obs = scenes.ship(w, a, "Player", (0.0, 0.0, 0.0), radius=2.0)
    ships = [scenes.ship(w, a, "S%d" % k, (10.0 + k, 3.0, 0.0),
                         radius=1.0 + k) for k in range(4)]
    return obs, ships


def test_stock_ships_enter_no_python_frame_and_an_override_is_counted():
    w = scenes.World()
    try:
        obs, ships = _fleet(w)
        contacts = tuple(scenes.contact(s, k) for k, s in enumerate(ships))
        _h.contacts_refresh_reset_counts()
        entered, out = _entered(contacts, obs)
        assert entered == []
        assert all(o is not c for o, c in zip(out, contacts))
        assert _h.contacts_refresh_counts() == {"python_positions": 0}

        # An observer with its own GetTranslate: native reads the store's
        # position (the origin, not the patch's); a Python caller sees the
        # patch.
        obs.GetTranslate = lambda: TGPoint3(500.0, 0.0, 0.0)
        entered, out = _entered(contacts, obs)
        assert entered == []
        assert out[0].surface_gu.hex() == (math.sqrt(109.0) - 1.0).hex()
        assert obs.GetTranslate().x == 500.0
        assert _h.contacts_refresh_counts() == {"python_positions": 0}

        # The control: an observer that is no ObjectClass (no record) is
        # read through subsystems._get_xyz, in Python, counted.
        double = _Observer(obs.GetContainingSet())
        entered, out = _entered(contacts, double)
        assert "_get_xyz" in entered and "GetTranslate" in entered
        assert _h.contacts_refresh_counts() == {"python_positions": 1}
        assert out[0].surface_gu.hex() == (math.sqrt(9.0 * 9.0 + 9.0) - 1.0).hex()

        # A ship with its own GetRadius: native reads the record's radius
        # (1.0, not the patch's 99.0); a Python caller sees the patch.
        del obs.GetTranslate
        ships[0].GetRadius = lambda: 99.0
        entered, out = _entered(contacts, obs)
        assert "<lambda>" not in entered
        assert entered == []
        assert out[0].surface_gu.hex() == (math.sqrt(109.0) - 1.0).hex()
        assert ships[0].GetRadius() == 99.0
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


@dataclass(frozen=True)
class _FreshContact(Contact):
    """A record type no refresh has seen (so the field-name cache is cold
    by construction), with a ClassVar pseudo-field fields() leaves out."""
    tag: ClassVar[int] = 7


def test_a_record_type_never_seen_enters_no_python_frame():
    w = scenes.World()
    try:
        obs, ships = _fleet(w)
        contacts = tuple(
            _FreshContact(ship=s, surface_gu=1000.0 + k, perceivable=True,
                          targetable=bool(k % 2), subsystems_targetable=True,
                          identified=bool(k % 3))
            for k, s in enumerate(ships))
        entered, out = _entered(contacts, obs)
        assert entered == []
        assert all(type(o) is _FreshContact for o in out)
        assert all(o is not c for o, c in zip(out, contacts))
        assert [o.targetable for o in out] == [c.targetable for c in contacts]
        assert [o.identified for o in out] == [c.identified for c in contacts]
        assert out[0].surface_gu.hex() == (math.sqrt(109.0) - 1.0).hex()
        assert all("tag" not in vars(o) for o in out)
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


def test_an_observer_with_its_own_get_containing_set_is_read_by_record():
    w = scenes.World()
    try:
        obs, ships = _fleet(w)
        contacts = tuple(scenes.contact(s, k) for k, s in enumerate(ships))
        obs.GetContainingSet = lambda: None
        entered, out = _entered(contacts, obs)
        assert "<lambda>" not in entered
        assert out[0] is not contacts[0]
        assert out[0].surface_gu.hex() == (math.sqrt(109.0) - 1.0).hex()
        assert obs.GetContainingSet() is None
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
