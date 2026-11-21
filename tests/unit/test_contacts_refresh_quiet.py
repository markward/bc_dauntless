"""A contact refresh over stock ships enters no Python frame (native App
layer Stage 11+12 Task E2; spec docs/superpowers/specs/2026-11-20-native-
app-stage11-12-design.md §8 E2, §12).

``_h.contacts_refresh`` reads the observer's position and each ship's from
the transform store and each radius from the stock ``GetRadius`` body.
``sys.setprofile`` sees every Python frame entered while it runs: none. The
control: an observer with its own ``GetTranslate`` is read through it, which
the profile sees, and counted (``contacts_refresh_counts``).
"""
from __future__ import annotations

import sys

import _dauntless_host as _h
import App

from engine.appc.math import TGPoint3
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


def test_stock_ships_enter_no_python_frame_and_an_override_is_counted():
    w = scenes.World()
    try:
        a = scenes.make_set("A")
        obs = scenes.ship(w, a, "Player", (0.0, 0.0, 0.0), radius=2.0)
        ships = [scenes.ship(w, a, "S%d" % k, (10.0 + k, 3.0, 0.0),
                             radius=1.0 + k) for k in range(4)]
        contacts = tuple(scenes.contact(s, k) for k, s in enumerate(ships))
        _h.contacts_refresh_reset_counts()
        entered, out = _entered(contacts, obs)
        assert entered == []
        assert all(o is not c for o, c in zip(out, contacts))
        assert _h.contacts_refresh_counts() == {
            "python_positions": 0, "python_radii": 0}

        # The control: an observer with its own GetTranslate.
        obs.GetTranslate = lambda: TGPoint3(0.0, 0.0, 0.0)
        entered, out = _entered(contacts, obs)
        assert "<lambda>" in entered
        assert _h.contacts_refresh_counts()["python_positions"] == 1

        # A ship with its own GetRadius is called and counted.
        del obs.GetTranslate
        ships[0].GetRadius = lambda: 1.0
        entered, out = _entered(contacts, obs)
        assert "<lambda>" in entered
        assert _h.contacts_refresh_counts()["python_radii"] == 1
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
