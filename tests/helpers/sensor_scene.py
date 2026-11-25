"""Real nebulae for sensor tests (C runtime phase 2 Task 20, slice 20k-a).

The native sensor kernel reads the mirror, so a double only Python can see
-- a fake nebula fed through ``contact_index.nebulae_in``, a patched
``sensor_detection.concealment_at`` -- changes no answer of it. These build
the real thing instead.

A nebula does two separate things to sensors (engine/appc/sensor_detection.py):

* its DENSITY at the target conceals (``concealment_at``; the lock-break
  latch, the range scaling). ``set_local_density`` pins that one number for
  one object through the kernel's test seam
  (``_h.sensor_test_set_local_concealment``); every rule after the sample
  runs for real.
* being INSIDE one jams the two out-of-range ways in (``jammed``: memory
  and over-boost). ``jam_nebula`` is a real MetaNebula around the given
  objects, with their local density pinned to 0.0 so the density gate
  cannot answer in the jam's place.

Both are keyed by the object's row handle: call them after any
``forget_row``. The conftest's per-test reset clears them (in_flight
TEST_SEAMS, ``sensor_test_clear``).

Also here, ``observe_game_reads``: seeing native code read the current game
(Ruling CPA-59). The C contact manager reads the current player as two
FIELDS: the module global ``engine.core.game._current_game`` (the module
found in sys.modules and the attribute read at each call:
native/src/host/callout.h), then that game's ``_player``. No Python function
is called, so a patch of ``Game_GetCurrentGame`` or of ``Game.GetPlayer``
sees nothing. What a test can still see is the module attribute read.
"""
import sys

import _dauntless_host as _h

import App
from engine.core import game as _game

#: Radius of each jam sphere: far smaller than the gaps between the ships of
#: the scenes that use it.
JAM_RADIUS_GU = 50.0


def set_local_density(obj, value) -> None:
    """The local MetaNebula density the kernel reads at `obj` is `value`
    (None: the real field again)."""
    _h.sensor_test_set_local_concealment(obj, value)


def jam_nebula(pSet, *inside, name="JamNebula", radius=JAM_RADIUS_GU):
    """A real MetaNebula in `pSet` with one sphere of `radius` centred on
    each of `inside` (where each is NOW), and each one's local density
    pinned to 0.0. Returns the nebula."""
    neb = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    neb.SetupDamage(0.0, 0.0)
    for obj in inside:
        p = obj.GetWorldLocation()
        neb.AddNebulaSphere(p.x, p.y, p.z, radius)
    pSet.AddObjectToSet(neb, name)
    for obj in inside:
        set_local_density(obj, 0.0)
    return neb


class _GameModuleSpy:
    """Stands in for engine.core.game in sys.modules: reports each read of
    ``_current_game`` and answers (and writes) everything on the real
    module."""

    def __init__(self, on_read):
        self.__dict__["_on_read"] = on_read

    def __getattr__(self, name):
        if name == "_current_game":
            self.__dict__["_on_read"]()
        return getattr(_game, name)

    def __setattr__(self, name, value):
        setattr(_game, name, value)


def observe_game_reads(monkeypatch, on_read) -> None:
    """Until the patch is undone, ``on_read()`` runs at each read of the
    current game through the module's name."""
    monkeypatch.setitem(sys.modules, "engine.core.game", _GameModuleSpy(on_read))
