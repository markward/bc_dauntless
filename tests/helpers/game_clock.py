"""The game clock, for tests that steer a weapon or K1 session's time
(native App layer Stage 5b, plan ruling P2).

The K1 session reads the weapons' clock in C as
``float(App.g_kUtopiaModule.GetGameTime())``, a C chain ending in
``App.g_kTimerManager._time`` (engine/appc/c_getters.py). A patch of
``weapon_subsystems._game_time`` is therefore no longer seen (spec B3: engine
internals are not patchable), so a test drives the REAL clock instead:

* :func:`pin` sets ``App.g_kTimerManager._time`` through `monkeypatch` (put
  back when the test ends) and returns a :class:`Clock` view;
* :func:`set_time` moves it (inside a pinned test);
* ``clock[0]`` on the view reads and writes it, so a helper that kept its
  clock as a one-element list (``self.clock[0] += DT``) keeps that shape.

A TEST helper. Our design.
"""
from __future__ import annotations

import App


class Clock:
    """``clock[0]``: ``App.g_kTimerManager._time``, read and written."""

    __slots__ = ()

    def __getitem__(self, index):
        _only_zero(index)
        return App.g_kTimerManager._time

    def __setitem__(self, index, value):
        _only_zero(index)
        set_time(value)


def _only_zero(index) -> None:
    if index != 0:
        raise IndexError("the game clock has one entry, [0]")


def pin(mp, value: float) -> Clock:
    """Set the game clock to `value` for the rest of the test (`mp`, a
    pytest MonkeyPatch, puts the old value back)."""
    mp.setattr(App.g_kTimerManager, "_time", float(value))
    return Clock()


def set_time(value: float) -> None:
    """Move the game clock to `value` (call :func:`pin` first, so the test's
    monkeypatch puts the old value back)."""
    App.g_kTimerManager._time = float(value)
