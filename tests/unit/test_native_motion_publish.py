"""The published-pose buffer (native motion phase 2, Task 6).

The motion stage's last act (``native_motion.tick_all_ship_motion``, kernel
M's or the frozen oracle's stage) copies every ship row's pose and ``_velocity`` into a native
buffer tagged with the stage's tick number. Nothing reads it in play yet.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App
from tests.helpers import ship_members

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_motion_published"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_motion as nm  # noqa: E402
from engine.appc import native_motion  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.core.game import _set_current_game  # noqa: E402
from tests.helpers import oracle_motion  # noqa: E402
from tests.unit.test_native_motion_driver import (  # noqa: E402
    DT, _drifting, _fly, _set, _ship)
import _dauntless_host as _th  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import obj_members  # noqa: E402


@pytest.fixture(autouse=True)
def _clean():
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    nm.reset()
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def _scene():
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.02, -0.005))
    b = _ship("B", pSet, (0.3, -0.1, 0.05))
    _fly(a)
    _drifting(b)
    return pSet, a, b


def _published():
    tick, rows = _h.combat_motion_published()
    return tick, {h: (p, r, v) for h, p, r, v in rows}


def _expect(ship):
    p = ship.GetTranslate()
    v = ship.GetVelocityTG()
    return ((p.x, p.y, p.z),
            tuple(ship.GetWorldRotation().as_tuple()),
            (v.x, v.y, v.z))


def test_buffer_equals_the_store_after_a_tick():
    _, a, b = _scene()
    native_motion.tick_all_ship_motion(DT)
    tick, buf = _published()
    assert tick == 1
    for s in (a, b):
        got = buf[handle_of(s)]
        want = _expect(s)
        assert [x.hex() for x in got[0]] == [x.hex() for x in want[0]]
        assert [x.hex() for x in got[1]] == [x.hex() for x in want[1]]
        assert [x.hex() for x in got[2]] == [x.hex() for x in want[2]]


def test_tick_tag_advances_once_per_tick():
    _scene()
    for want in (1, 2, 3):
        native_motion.tick_all_ship_motion(DT)
        assert _published()[0] == want


def test_a_later_teleport_does_not_change_the_buffer_until_the_next_stage():
    _, a, _b = _scene()
    native_motion.tick_all_ship_motion(DT)
    h = handle_of(a)
    before = _published()[1][h][0]
    a.SetTranslateXYZ(500.0, 600.0, 700.0)
    assert _published()[1][h][0] == before
    native_motion.tick_all_ship_motion(DT)
    after = _published()[1][h][0]
    assert after[0] > 400.0


def test_ship_with_no_row_is_absent():
    pSet, a, b = _scene()
    forget_row(a)                 # row-less: its owned fields handed back
    native_motion.tick_all_ship_motion(DT)
    _, buf = _published()
    assert len(buf) == 1
    assert handle_of(b) in buf


def test_ship_spawned_mid_tick_appears_after_the_next_motion_stage():
    pSet, a, b = _scene()
    native_motion.tick_all_ship_motion(DT)
    c = _ship("C", pSet, (1.0, 2.0, 3.0))
    _fly(c)
    assert handle_of(c) not in _published()[1]
    native_motion.tick_all_ship_motion(DT)
    assert handle_of(c) in _published()[1]


def _assert_all_fields(ship, buf):
    got = buf[handle_of(ship)]
    p = ship.GetWorldLocation()
    v = ship.GetVelocityTG()
    want = ((p.x, p.y, p.z), tuple(ship.GetWorldRotation().as_tuple()),
            (v.x, v.y, v.z))
    for g, w in zip(got, want):
        assert len(g) == len(w)
        assert [x.hex() for x in g] == [x.hex() for x in w]


def test_published_with_the_oracle_installed_too(monkeypatch):
    _, a, b = _scene()
    nm.reset()
    oracle_motion.install(monkeypatch)
    native_motion.tick_all_ship_motion(DT)
    tick, buf = _published()
    assert tick == 1
    assert nm.counts()["native_calls"] == 0
    assert len(buf) == 2
    for s in (a, b):
        _assert_all_fields(s, buf)


def test_a_warp_row_publishes_its_flight_pose():
    """The warp row's flight (native, travel_native.h) moves the ship in the
    walk: the publish holds the pose and velocity the flight wrote."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.02, -0.005))
    w = _ship("W", pSet, (0.3, -0.1, 0.05))
    c = _ship("C", pSet, (-0.02, 0.01, 0.03))
    for s in (a, w, c):
        _fly(s)
    _th.warp_start_flight(w, _th.warp_make_heading_flight((0.0, 1.0, 0.0),
                                                          0.0, {}))
    native_motion.tick_all_ship_motion(DT)
    assert nm.counts()["motion_warp_rows"] == 1
    _, buf = _published()
    assert len(buf) == 3
    p, v = w.GetTranslate(), w.GetVelocityTG()
    assert buf[handle_of(w)][0] == (p.x, p.y, p.z)
    assert buf[handle_of(w)][2] == (v.x, v.y, v.z) == (0.0, 10000.0, 0.0)
    for s in (a, w, c):
        _assert_all_fields(s, buf)


def test_a_row_less_ship_is_refused_and_left_out():
    """A ship with no row (row-less via forget_rows (3e Task 6)) is a
    motion refusal (NoRow, Stage 3e Task 6): it holds still; with no row
    it has no handle to publish, and its neighbours are published as
    ever."""
    pSet = _set("S")
    a = _ship("A", pSet, (0.01, 0.02, -0.005))
    m = _ship("M", pSet, (0.3, -0.1, 0.05))
    _fly(a)
    _drifting(m)
    forget_row(m)
    p0 = m.GetTranslate()
    native_motion.tick_all_ship_motion(DT)
    refusals = nm.counts()["motion_refusals"]
    assert {k: n for k, n in refusals.items() if n} == {"no_row": 1}
    p1 = m.GetTranslate()
    assert (p1.x, p1.y, p1.z) == (p0.x, p0.y, p0.z)     # M held still
    _, buf = _published()
    assert len(buf) == 1
    _assert_all_fields(a, buf)


def test_a_non_tgpoint3_velocity_row_is_skipped():
    """A row whose _velocity is not a TGPoint3 (state 2) has no velocity the
    buffer can hold, so it is left out; its neighbours stay. Python can no
    longer write one (the owned field's setter raises TypeError, Stage 3c),
    so the state is set in the row directly."""
    pSet, a, b = _scene()
    ship_members.put(b, _stationary=True)        # immobile: motion passes it over untouched
    _h.combat_set_i(handle_of(b), nc._fid("_velocity_state"), 2)
    native_motion.tick_all_ship_motion(DT)
    _, buf = _published()
    assert handle_of(b) not in buf
    assert handle_of(a) in buf


def test_reset_clears_the_buffer():
    _scene()
    native_motion.tick_all_ship_motion(DT)
    assert _published()[1]
    nm.reset()
    assert _published() == (0, {})


def test_default_roster_leaves_rocks_out():
    """The publish's default roster (handles None) is the non-rock ships:
    a rock drifting in the same set is not in the buffer (spec 2026-11-14
    section 4.5: the publish excludes rocks)."""
    from engine.rocks.rock import RockClass_Create
    pSet, a, b = _scene()
    rock = RockClass_Create(1.0, name="Rock")
    rock.SetVelocity(TGPoint3(1.0, 0.0, 0.0))
    pSet.AddObjectToSet(rock, "Rock")
    native_motion.tick_all_ship_motion(DT)
    _, buf = _published()
    assert sorted(buf) == sorted([handle_of(a), handle_of(b)])
    assert handle_of(rock) not in buf
