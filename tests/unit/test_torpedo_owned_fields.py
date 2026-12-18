"""Torpedo fields the K3 torpedo table OWNS (native App layer Stage 3c,
Task 2; spec docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-
design.md §3.1-§3.2).

`_age`, `_velocity`, `_last_seen_target_pos` and `_last_target_vel` live in
the torpedo's table row while it has one (`_k3_row`): a read is a fresh
value built at the getter, a write stores nothing in the torpedo's
__dict__. A reshape of `_active` REORDERS the table (rows and their values
kept); `forget_rows` parks the values (the torpedo's record, C runtime
phase 2 Task 11c: torpedoes_native.h) before the mirror is cleared. Floats
compare by .hex().
"""
from tests.helpers import sub_members as _sm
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
from tests.helpers import obj_members  # noqa: E402

DT = 1.0 / 60.0
SET = "TorpOwnedSet"


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    _h.torpedo_table_rebuild(projectiles._active)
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
    _sm.put(t, _source_ship=src)
    t.SetTranslateXYZ(0.0, 0.0, 0.0)
    obj_members.put(t, _velocity=TGPoint3(*vel))
    projectiles.register(t)
    return t


def _step():
    projectiles.update_all(DT, [], ship_instances=None)


def _hex(v):
    if isinstance(v, TGPoint3):
        return tuple(float(c).hex() for c in (v.x, v.y, v.z))
    return float(v).hex()


def test_age_reads_row(src):
    t = _fire(src)
    _step()
    assert _hex(_sm.get(t, '_age')) == _hex(DT)
    assert "_age" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)


def test_guide_points_fresh_copies(src):
    t = _fire(src)
    _sm.put(t, _last_seen_target_pos=TGPoint3(1.0, 2.0, 3.0))
    a = _sm.get(t, '_last_seen_target_pos')
    b = _sm.get(t, '_last_seen_target_pos')
    assert _hex(a) == _hex(b) == _hex(TGPoint3(1.0, 2.0, 3.0))
    assert a is not b
    assert "_last_seen_target_pos" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    # Editing a copy changes nothing.
    a.x = 99.0
    assert _hex(_sm.get(t, '_last_seen_target_pos')) == _hex(TGPoint3(1.0, 2.0, 3.0))


def test_reshape_keeps_owned_values(src):
    torps = [_fire(src, (0.0, 10.0 + i, 0.0)) for i in range(3)]
    _step()
    a, b, c = torps
    # Values that exist only in the rows (as the kernel writes them),
    # written by the record's raw member write (T20 slice 20-G5b: the
    # torpedo table's field-id writers are gone).
    for i, t in enumerate((b, c)):
        _sm.put(t, _age=2.5 + i, _velocity=TGPoint3(1.0, 2.0 + i, 3.0))
        row = _h.combat_torp_dump(t.__dict__["_k3_row"])
        assert float(row["age"]).hex() == float(2.5 + i).hex(), row
    handles = {id(t): t.__dict__["_k3_row"] for t in (b, c)}
    before = {id(t): (_hex(_sm.get(t, '_age')), _hex(_sm.get(t, '_velocity'))) for t in (b, c)}
    del projectiles._active[0]          # a reshape: the table goes dirty
    assert nc._h.torpedo_table_is_dirty()
    _h.torpedo_table_current()
    assert not nc._h.torpedo_table_is_dirty()
    for t in (b, c):
        assert t.__dict__["_k3_row"] == handles[id(t)]    # the row kept
        assert (_hex(_sm.get(t, '_age')), _hex(_sm.get(t, '_velocity'))) == before[id(t)]
        assert "_age" not in t.__dict__ and "_velocity" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    assert list(_h.combat_torp_handles()) == [handles[id(b)], handles[id(c)]]
    # The torpedo that left the list has no row and kept its values.
    assert "_k3_row" not in a.__dict__
    assert _hex(_sm.get(a, '_age')) == _hex(DT)    # the parked record
    assert "_age" not in a.__dict__  # owned-guard: no dict copy


def test_forget_rows_hands_back(src):
    t = _fire(src, (0.0, 4.0, 0.0))
    _step()
    _sm.put(t, _age=4.5)                            # the row's last value
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["age"] == 4.5
    _sm.put(t, _last_target_vel=TGPoint3(0.5, 0.25, 0.125))
    nc.forget_rows()
    _h.combat_clear()
    assert "_k3_row" not in t.__dict__
    # The parked record (Task 11c): the row's values, no dict copy.
    assert _hex(_sm.get(t, "_velocity")) == _hex(TGPoint3(0.0, 4.0, 0.0))
    assert _hex(_sm.get(t, "_last_target_vel")) == _hex(
        TGPoint3(0.5, 0.25, 0.125))
    assert _sm.get(t, "_last_seen_target_pos") is None
    assert _hex(_sm.get(t, '_age')) == _hex(4.5)
    for name in ("_age", "_velocity", "_last_target_vel",
                 "_last_seen_target_pos"):
        assert name not in t.__dict__, name  # owned-guard: no dict copy


def test_unrepresentable_guide_point_raises(src):
    t = _fire(src)
    with pytest.raises(TypeError):
        _sm.put(t, _last_seen_target_pos=3)
    with pytest.raises(TypeError):
        _sm.put(t, _last_target_vel=(1.0, 2.0, 3.0))
    with pytest.raises(TypeError):
        obj_members.put(t, _velocity=None)
    with pytest.raises(TypeError):
        _sm.put(t, _age="old")
    # The rejected writes changed nothing.
    assert _sm.get(t, '_last_seen_target_pos') is None
    assert _hex(_sm.get(t, '_velocity')) == _hex(TGPoint3(0.0, 10.0, 0.0))
    assert _hex(_sm.get(t, '_age')) == _hex(0.0)


# (test_off_main_write_is_queued_until_the_drain retired, C runtime phase 2
# Task 11c: an off-main torpedo write is refused, nothing queued --
# test_torpedoes_native.py::test_an_off_main_torpedo_write_is_refused_first.)


# ── Task 3: `_mount_key` owned, the scan velocity native ────────────────────

def _guided(src, at=(0.0, 100.0, 50.0), name="TorpOwnedTarget"):
    """A torpedo at the origin aimed at a target-local offset of a ship in
    the source's set (K3 attributes the offset's mount natively)."""
    target = App.ShipClass_Create(name)
    App.g_kSetManager._sets[SET].AddObjectToSet(target, name)
    target.SetTranslateXYZ(*at)
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    obj_members.put(t, _velocity=TGPoint3(0.0, 10.0, 0.0))
    _sm.put(t, _target_ship=target)
    t.SetTargetOffset(TGPoint3(0.5, 1.0, -0.25))
    projectiles.register(t)
    return t, target


def test_mount_key_owned(src):
    t, target = _guided(src)
    assert _sm.get(t, '_mount_key') is None
    _step()
    key = _sm.get(t, '_mount_key')
    assert key is not None and key[0] is target
    assert tuple(float(c).hex() for c in key[1:4]) == (
        (0.5).hex(), (1.0).hex(), (-0.25).hex())
    assert "_mount_key" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    # A Python write is owned too, and an object the mirror cannot name
    # reads back as itself.
    stranger = object()
    _sm.put(t, _mount_key=(stranger, 1, 2.5, 3, None))
    assert "_mount_key" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    key = _sm.get(t, '_mount_key')
    assert key[0] is stranger and key[4] is None
    assert tuple(float(c).hex() for c in key[1:4]) == (
        (1.0).hex(), (2.5).hex(), (3.0).hex())
    # Expiry parks the row's key (the torpedo's record, Task 11c).
    _sm.put(t, _mount_key=(target, 0.5, 1.0, -0.25, None))
    projectiles.expire(t)
    assert "_k3_row" not in t.__dict__
    assert _sm.get(t, "_mount_key")[0] is target
    assert "_mount_key" not in t.__dict__  # owned-guard: no dict copy


def test_mount_key_rejects_a_malformed_key(src):
    t, _target = _guided(src)
    for bad in ((1, 2), "key", (None, "x", 0.0, 0.0, None)):
        with pytest.raises(TypeError):
            _sm.put(t, _mount_key=bad)
    assert _sm.get(t, '_mount_key') is None


def test_retarget_clears_attribution(src):
    t, target = _guided(src)
    other = App.ShipClass_Create("TorpOwnedOther")
    App.g_kSetManager._sets[SET].AddObjectToSet(other, "TorpOwnedOther")
    other.SetTranslateXYZ(0.0, 100.0, -50.0)
    _step()
    assert _sm.get(t, '_mount_key')[0] is target
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["mount_attributed"] == 1
    _sm.put(t, _target_ship=other)
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["mount_attributed"] == 0
    assert _sm.get(t, '_mount_key')[0] is target            # the key itself is kept
    _step()
    assert _sm.get(t, '_mount_key')[0] is other             # re-attributed
    assert "_mount_key" not in t.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    # The flag follows `_target_ship` writes, decided by the row alone.
    _sm.put(t, _target_ship=target)
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["mount_attributed"] == 0
    _sm.put(t, _target_ship=other)
    assert _h.combat_torp_dump(t.__dict__["_k3_row"])["mount_attributed"] == 1


def test_scan_velocity_written_natively(src, monkeypatch):
    """K3 steers a torpedo flying across an observer onto it; the incoming
    query sees the new heading the tick after, with no rebuild of the scan
    (K3 writes the scan row itself: the row holds the record's velocity
    before any query, and the scan's generation does not move)."""
    observer = App.ShipClass_Create("TorpOwnedObserver")
    App.g_kSetManager._sets[SET].AddObjectToSet(observer, "TorpOwnedObserver")
    observer.SetTranslateXYZ(0.0, 0.0, 0.0)
    t = Torpedo()
    _sm.put(t, _source_ship=src)
    t.SetTranslateXYZ(0.0, 100.0, 0.0)
    obj_members.put(t, _velocity=TGPoint3(10.0, 0.0, 0.0))  # across, not closing
    _sm.put(t, _target_ship=observer)
    t.SetMaxAngularAccel(10.0)
    projectiles.register(t)
    ask = lambda: App.AIScriptAssist_GetIncomingTorpIDsInSet(  # noqa: E731
        observer, None, 1.0e6, 0, 0)
    assert ask() == []                          # the scan is live from here
    gen = nc._h.torpedo_registry_probe()["scan_gen"]
    _step()
    v = _sm.get(t, '_velocity')
    assert v.y < 0.0                                        # K3 turned it inward
    scan = __import__("engine.appc.torpedo_scan", fromlist=["x"]).get_scan()
    assert tuple(scan.velocity(t.GetObjID())) == (v.x, v.y, v.z)
    assert ask() == [t.GetObjID()]
    assert nc._h.torpedo_registry_probe()["scan_gen"] == gen    # no rebuild


def test_python_velocity_write_reaches_the_scan_at_once(src, monkeypatch):
    """The K3 row and the scan row take a Python `_velocity` write at the
    same moment (the record's write, then projectiles._scan_follow: C
    runtime phase 2 Task 11c). Off the main thread the write is refused
    (the retired test_python_velocity_write_off_main_reaches_the_scan_at_
    the_drain queued it): test_torpedoes_native.py."""
    t = _fire(src)
    projectiles.incoming_ids(src, 1.0, 0, False)     # the scan live
    gen = nc._h.torpedo_registry_probe()["scan_gen"]
    obj_members.put(t, _velocity=TGPoint3(0.0, 0.0, 5.0))
    assert _hex(_sm.get(t, '_velocity')) == _hex(TGPoint3(0.0, 0.0, 5.0))
    scan = __import__("engine.appc.torpedo_scan", fromlist=["x"]).get_scan()
    assert tuple(scan.velocity(t.GetObjID())) == (0.0, 0.0, 5.0)
    # The follow-up wrote the row (the registry's scan_follow), not a rebuild.
    assert nc._h.torpedo_registry_probe()["scan_gen"] == gen


def test_no_bubble_entry():
    assert not hasattr(Torpedo, "_bubble_entry")
    assert not hasattr(Torpedo(), "_bubble_entry")
