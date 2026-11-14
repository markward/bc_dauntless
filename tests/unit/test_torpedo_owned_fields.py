"""Torpedo fields the K3 torpedo table OWNS (native App layer Stage 3c,
Task 2; spec docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-
design.md §3.1-§3.2).

`_age`, `_velocity`, `_last_seen_target_pos` and `_last_target_vel` live in
the torpedo's table row while it has one (`_k3_row`): a read is a fresh
value built at the getter, a write pushes and stores nothing in the
torpedo's __dict__. A reshape of `_active` REORDERS the table (rows and
their values kept); `forget_rows` hands the owned values back to __dict__
before the mirror is cleared. Floats compare by .hex().
"""
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k3_begin"),
    reason="native K3 bindings not built")

import engine.host_loop as host_loop  # noqa: E402,F401  (K2's class snapshot)
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import projectiles  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.projectiles import Torpedo  # noqa: E402
from engine.appc.sets import SetClass  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402

DT = 1.0 / 60.0
SET = "TorpOwnedSet"


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._enabled
    nc.torpedo_table_rebuild(projectiles._active)
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    for t in list(projectiles._active):
        projectiles.expire(t)
    App.g_kSetManager._sets.pop(SET, None)
    nc.reset()


@pytest.fixture
def src():
    s = SetClass()
    s.SetName(SET)
    App.g_kSetManager._sets[SET] = s
    ship = ShipClass()
    ship.SetName("TorpOwnedSrc")
    ship.SetTranslateXYZ(500.0, 0.0, 0.0)
    ship.SetRadius(2.0)
    s.AddObjectToSet(ship, "TorpOwnedSrc")
    return ship


def _fire(src, vel=(0.0, 10.0, 0.0)):
    t = Torpedo()
    t._source_ship = src
    t.SetTranslateXYZ(0.0, 0.0, 0.0)
    t._velocity = TGPoint3(*vel)
    projectiles.register(t)
    return t


def _step():
    projectiles.update_all(DT, [], ship_instances=None)


def _hex(v):
    if isinstance(v, TGPoint3):
        return tuple(float(c).hex() for c in (v.x, v.y, v.z))
    return float(v).hex()


def _fid(name):
    return _h.combat_torp_field_names()[name]


def test_age_reads_row(src):
    t = _fire(src)
    _step()
    assert _hex(t._age) == _hex(DT)
    assert "_age" not in t.__dict__


def test_guide_points_fresh_copies(src):
    t = _fire(src)
    t._last_seen_target_pos = TGPoint3(1.0, 2.0, 3.0)
    a = t._last_seen_target_pos
    b = t._last_seen_target_pos
    assert _hex(a) == _hex(b) == _hex(TGPoint3(1.0, 2.0, 3.0))
    assert a is not b
    assert "_last_seen_target_pos" not in t.__dict__
    # Editing a copy changes nothing.
    a.x = 99.0
    assert _hex(t._last_seen_target_pos) == _hex(TGPoint3(1.0, 2.0, 3.0))


def test_reshape_keeps_owned_values(src):
    torps = [_fire(src, (0.0, 10.0 + i, 0.0)) for i in range(3)]
    _step()
    a, b, c = torps
    # Values that exist only in the rows (as the kernel writes them).
    for i, t in enumerate((b, c)):
        h = t.__dict__["_k3_row"]
        _h.combat_torp_set_f(h, _fid("_age"), 2.5 + i)
        _h.combat_torp_set_v(h, _fid("_velocity"), True, 1.0, 2.0 + i, 3.0)
    handles = {id(t): t.__dict__["_k3_row"] for t in (b, c)}
    before = {id(t): (_hex(t._age), _hex(t._velocity)) for t in (b, c)}
    del projectiles._active[0]          # a reshape: the table goes dirty
    assert nc._k3_dirty
    nc._k3_table_current()
    assert not nc._k3_dirty
    for t in (b, c):
        assert t.__dict__["_k3_row"] == handles[id(t)]    # the row kept
        assert (_hex(t._age), _hex(t._velocity)) == before[id(t)]
        assert "_age" not in t.__dict__ and "_velocity" not in t.__dict__
    assert list(_h.combat_torp_handles()) == [handles[id(b)], handles[id(c)]]
    # The torpedo that left the list has no row and kept its values.
    assert "_k3_row" not in a.__dict__
    assert _hex(a._age) == _hex(DT)
    assert _hex(a.__dict__["_age"]) == _hex(DT)


def test_forget_rows_hands_back(src):
    t = _fire(src, (0.0, 4.0, 0.0))
    _step()
    h = t.__dict__["_k3_row"]
    _h.combat_torp_set_f(h, _fid("_age"), 4.5)      # the row's last value
    t._last_target_vel = TGPoint3(0.5, 0.25, 0.125)
    nc.forget_rows()
    _h.combat_clear()
    assert "_k3_row" not in t.__dict__
    assert _hex(t.__dict__["_age"]) == _hex(4.5)
    assert _hex(t.__dict__["_velocity"]) == _hex(TGPoint3(0.0, 4.0, 0.0))
    assert _hex(t.__dict__["_last_target_vel"]) == _hex(
        TGPoint3(0.5, 0.25, 0.125))
    assert t.__dict__["_last_seen_target_pos"] is None
    assert _hex(t._age) == _hex(4.5)


def test_unrepresentable_guide_point_raises(src):
    t = _fire(src)
    with pytest.raises(TypeError):
        t._last_seen_target_pos = 3
    with pytest.raises(TypeError):
        t._last_target_vel = (1.0, 2.0, 3.0)
    with pytest.raises(TypeError):
        t._velocity = None
    with pytest.raises(TypeError):
        t._age = "old"
    # The rejected writes changed nothing.
    assert t._last_seen_target_pos is None
    assert _hex(t._velocity) == _hex(TGPoint3(0.0, 10.0, 0.0))
    assert _hex(t._age) == _hex(0.0)


def test_off_main_write_is_queued_until_the_drain(src, monkeypatch):
    """As 3b's OwnedField: a write off the main thread only queues (a K3
    walk may hold the row with the GIL released); the drain pushes it."""
    t = _fire(src)
    monkeypatch.setattr(nc, "_get_ident", lambda: -1)
    t._age = 3.25
    t._last_target_vel = TGPoint3(1.0, 0.0, 0.0)
    monkeypatch.undo()
    assert _hex(t._age) == _hex(0.0)
    assert t._last_target_vel is None
    nc.drain()
    assert _hex(t._age) == _hex(3.25)
    assert _hex(t._last_target_vel) == _hex(TGPoint3(1.0, 0.0, 0.0))
    assert "_age" not in t.__dict__
