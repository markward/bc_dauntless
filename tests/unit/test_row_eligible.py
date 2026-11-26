"""The Object row's `obj_eligible` (native App layer Stage 9+10 Task A1; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §4.2 A1;
our design).

K4's binding (``native_combat.k4_update``) writes ``obj_eligible`` with its
verdict: 1 on the row of every ship it stores in ``damage_eligibility``'s
eligible set (the player included), 0 on every row it marked before and
does not mark now; a refusal (hull only) stores the empty set and clears
every mark. ``damage_eligibility.reset()`` (the mission swap) clears them
too. The frozenset stays for the Python readers, so after each of these the
rows equal ``damage_eligibility.current()``. A marked row freed since (its
ship collected) is skipped at the next clear. Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc
import math

import pytest

import _dauntless_host as _h

import App
from engine.appc import damage_eligibility as de
from engine.appc import native_combat as nc
from tests.helpers.row_read import get_i as _get_i
from engine.appc import objects
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass

SET_NAME = "A1EligibleSet"


@pytest.fixture(autouse=True)
def _live():
    # K4 scans the Ships roster, every set in the manager (native App layer
    # Stage 11+12 Task B2): only this file's set while a test runs, so
    # another file's ships never compete for its slots.
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.pop(SET_NAME, None)
    de.reset()
    nc.drain()
    nc.reset()
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets.update(others)


@pytest.fixture
def ships():
    s = SetClass()
    s.SetName(SET_NAME)
    App.g_kSetManager._sets[SET_NAME] = s
    out = []
    for i in range(9):
        ship = ShipClass()
        ship.SetName("E%d" % i)
        ship.SetTranslateXYZ(float(i), 0.0, 0.0)
        ship.SetRadius(1.0)
        s.AddObjectToSet(ship, ship.GetName())
        out.append(ship)
    return out


def _bit(obj) -> int:
    return _get_i(handle_of(obj), nc._fid("obj_eligible"))


def _rows_equal_the_set(objs) -> set:
    """Every row's bit equals membership of the stored set; returns the
    marked ones."""
    current = de.current()
    marked = set()
    for o in objs:
        assert _bit(o) == (1 if id(o) in current else 0), o.GetName()
        if _bit(o):
            marked.add(o)
    return marked


def test_k4_marks_its_verdict_on_the_rows(ships):
    player = ships[0]
    nc.k4_update(player, ships)
    marked = _rows_equal_the_set(ships)
    assert player in marked
    assert len(marked) == de.DEFAULT_MAX_ELIGIBLE


def test_a_ship_k4_drops_is_unmarked(ships):
    player = ships[0]
    nc.k4_update(player, ships)
    before = _rows_equal_the_set(ships)
    # Move the nearest non-player far away: the next verdict drops it.
    near = ships[1]
    assert near in before
    near.SetTranslateXYZ(5000.0, 0.0, 0.0)
    nc.k4_update(player, ships)
    after = _rows_equal_the_set(ships)
    assert near not in after and _bit(near) == 0


def test_no_player_size_only_marks_without_a_player(ships):
    nc.k4_update(None, ships)
    assert len(_rows_equal_the_set(ships)) == de.DEFAULT_MAX_ELIGIBLE


def test_a_kernel_refusal_clears_every_mark(ships):
    player = ships[0]
    nc.k4_update(player, ships)
    assert _rows_equal_the_set(ships)
    ships[3].SetRadius(math.nan)            # nonfinite: refused, hull only
    nc.k4_update(player, ships)
    assert de.current() == frozenset()
    assert _rows_equal_the_set(ships) == set()


def test_a_driver_refusal_clears_every_mark(ships):
    player = ships[0]
    nc.k4_update(player, ships)
    assert _rows_equal_the_set(ships)

    class _Fake:                            # a player with no row
        def GetRadius(self):
            return 1.0

    nc.k4_update(_Fake(), ships)
    assert de.current() == frozenset()
    assert _rows_equal_the_set(ships) == set()


def test_reset_clears_every_mark(ships):
    nc.k4_update(ships[0], ships)
    assert _rows_equal_the_set(ships)
    de.reset()
    assert _rows_equal_the_set(ships) == set()


def test_a_marked_row_freed_since_is_skipped(ships):
    player = ships[0]
    nc.k4_update(player, ships)
    gone = ships.pop(1)
    assert _bit(gone) == 1
    h = handle_of(gone)
    App.g_kSetManager._sets[SET_NAME].RemoveObjectFromSet(gone.GetName())
    objects.forget_deleted_all((gone,))     # its ids released
    del gone
    nc.reset()                              # the step scan's list goes too
    nc.configure({})
    gc.collect()
    nc.drain()                              # its row is freed here
    with pytest.raises(ValueError):
        _get_i(h, nc._fid("obj_eligible"))
    assert h in _h.test_k4_marked()
    nc.k4_update(player, ships)             # the stale mark: no raise
    assert h not in _h.test_k4_marked()
    _rows_equal_the_set(ships)
