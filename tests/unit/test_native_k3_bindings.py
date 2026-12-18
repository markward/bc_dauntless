"""The K3 torpedo kernel's Python bindings (native combat phase 3, Task 4;
native/src/combat/include/dauntless/combat/k3_projectiles.h).

Real ships and torpedoes with native combat on, driven through
combat_k3_begin / next / end by hand: the DONE record the driver consumes
(the walk is one next() call since Stage 3b: no ASK), the store and row
writes made at DONE, the refusals it counts (per torpedo, never the step)
and begin's protocol errors. The kernel's
walk itself is pinned by native/tests/combat/k3_projectiles_test.cc; the
native-vs-Python differential is Task 5's. Floats compare by .hex().
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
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
SET = "K3BindSet"
SET2 = "K3BindSet2"


@pytest.fixture(autouse=True)
def _switch():
    # The step scan reads the Ships roster, every set in the manager (Stage
    # 11+12 Task B2): only this file's sets while a test runs.
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    _h.torpedo_table_rebuild(projectiles._active)
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    _h.combat_k3_reset_counts()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    for t in list(projectiles._active):
        projectiles.expire(t)
    App.g_kSetManager._sets.pop(SET, None)
    nc.reset()
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets.update(others)


class World:
    pass


def _ship(pSet, name, at, radius=2.0):
    s = ShipClass()
    s.SetName(name)
    s.SetTranslateXYZ(*at)
    s.SetRadius(radius)
    pSet.AddObjectToSet(s, name)
    return s


@pytest.fixture
def world():
    w = World()
    w.set = SetClass()
    w.set.SetName(SET)
    App.g_kSetManager._sets[SET] = w.set
    w.x = _ship(w.set, "K3BindX", (0.0, 50.0, 0.0))
    w.src = _ship(w.set, "K3BindSrc", (500.0, 0.0, 0.0))
    w.ships = [w.x, w.src]
    return w


def _fire(w, at, vel, target=None):
    t = Torpedo()
    _sm.put(t, _source_ship=w.src)
    t.SetTranslateXYZ(*at)
    obj_members.put(t, _velocity=TGPoint3(*vel))
    if target is not None:
        _sm.put(t, _target_ship=target)
    projectiles.register(t)          # joins the source's set; a table row
    assert "_k3_row" in t.__dict__
    return t


def _row(t):
    return t.__dict__["_k3_row"]


def _slot(obj):
    return handle_of(obj)


def _hx(xyz):
    return tuple(float(c).hex() for c in xyz)


def _begin(n_active=None, use_memo=False):
    if n_active is None:
        n_active = len(projectiles._active)
    return _h.combat_k3_begin(DT, (0.0, 0.0), use_memo,
                              {"n_active": n_active})


def test_done_layout_writes_and_expiry_order(world):
    w = world
    kinds = _h.combat_k3_kinds()
    assert kinds == {"DONE": 0}
    hit = _fire(w, (0.0, 40.0, 0.0), (0.0, 600.0, 0.0))
    ttl = _fire(w, (0.0, -500.0, 0.0), (0.0, 600.0, 0.0))
    _sm.put(ttl, _age=59.99)
    st = nc.step_scan()
    assert st.ok
    assert _begin() is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[0] == kinds["DONE"] and len(rec) == 5
    _, writes, expired, hits, fresh = rec
    assert fresh == []
    # TTL expiries first, then hits.
    assert expired == [_row(ttl), _row(hit)]
    assert hits == [(_row(hit), _slot(w.x), (0.0, 50.0, 0.0), "fallback",
                     None, None, False)]
    by = {wr[0]: wr for wr in writes}
    assert [wr[0] for wr in writes] == [_row(hit), _row(ttl)]
    assert by[_row(hit)][1].hex() == (0.0 + DT).hex()
    assert by[_row(ttl)][1].hex() == (59.99 + DT).hex()
    assert by[_row(hit)][2:] == (None,) * 4   # not guided, no attribution
    # The kernel wrote the store at DONE: Python reads it back.
    p = hit.GetTranslate()
    assert _hx((p.x, p.y, p.z)) == _hx((0.0, 50.0, 0.0))
    q = ttl.GetTranslate()
    assert _hx((q.x, q.y, q.z)) == _hx((0.0, -500.0 + 600.0 * DT, 0.0))
    # ... and the row (Python copies the log without pushing).
    assert float(_h.combat_torp_dump(_row(ttl))["age"]).hex() == \
        (59.99 + DT).hex()
    _h.combat_k3_end()
    c = _h.combat_k3_counts()
    assert c["k3_runs"] == 1 and c["k3_records"] == 1
    assert set(c["k3_refusals"]) == {
        "table", "unrepresentable", "stale_ref", "torpedo_xform",
        "ship_cache", "frame", "steer_point", "guide", "shields_block",
        "bubble", "resolve_hit", "hit_context", "hit_unrepresentable",
        "hit_fallback"}
    assert not any(c["k3_refusals"].values())
    for gone in ("k3_asks", "k3_python_reasons", "k3_python_steps",
                 "k3_hit_python", "k3_hit_python_reasons"):
        assert gone not in c, gone


def test_untraced_done_builds_no_write_log(world):
    """Production calls combat_k3_next untraced (native_combat._k3_walk
    reads no write log): the record's writes are None, not the log as
    Python objects, while the kernel still commits every write at DONE (the
    row and the store hold them). Final fix wave (Task 3 final-wave item;
    kernel M's `trace` pattern)."""
    w = world
    ttl = _fire(w, (0.0, -500.0, 0.0), (0.0, 600.0, 0.0))
    _sm.put(ttl, _age=1.5)
    assert nc.step_scan().ok
    assert _begin() is None
    rec = _h.combat_k3_next()
    assert rec[0] == 0 and len(rec) == 5
    assert rec[1] is None
    _h.combat_k3_end()
    assert float(_h.combat_torp_dump(_row(ttl))["age"]).hex() == \
        (1.5 + DT).hex()
    q = ttl.GetTranslate()
    assert _hx((q.x, q.y, q.z)) == _hx((0.0, -500.0 + 600.0 * DT, 0.0))


def test_native_attribution_rides_on_done(world):
    """An unattributed mount the kernel can attribute itself (round trips,
    Task 4): no ASK; DONE's write carries (target, offset, sub) -- here no
    mount claims the offset, sub -1 -- and the row holds the key; the next
    tick attributes nothing."""
    w = world
    t = _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0), target=w.x)
    t.SetTargetOffset(TGPoint3(1.0, 0.25, -0.5))
    assert nc.step_scan().ok
    assert _begin() is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[0] == 0
    (wr,) = rec[1]
    assert len(wr) == 6 and wr[5] == (_slot(w.x), (1.0, 0.25, -0.5), -1)
    _h.combat_k3_end()
    row = _h.combat_torp_dump(_row(t))
    assert (row["mount_attributed"], row["mount_sub"],
            tuple(row["mount_offset"])) == (1, -1, (1.0, 0.25, -0.5))
    assert nc.step_scan().ok
    assert _begin() is None
    assert _h.combat_k3_next(trace=True)[1][0][5] is None
    _h.combat_k3_end()
    c = _h.combat_k3_counts()
    assert c["k3_native_attributions"] == 1
    assert c["k3_refusals"]["steer_point"] == 0


def test_an_unattributable_steer_point_is_refused(world):
    """A steer point the kernel cannot decide (the target's mount order
    opens with an entry the mirror cannot name, so it cannot attribute the
    offset -- unattributed): refused (steer_point), named once in DONE's
    refused_new; the torpedo flies on its own velocity with no guide write
    and no `_mount_key`."""
    # The entry: a mounted subsystem with no row (row-less via forget_rows,
    # 3e Task 6), pushed by the engine's own mount-order push (T20 slice
    # 20-G5b: the generic combat_set_mount_order is gone).
    from engine.appc.subsystems import SensorSubsystem
    from tests.helpers.rowless import forget_row
    w = world
    sensor = SensorSubsystem("Unnamed")
    w.x.SetSensorSubsystem(sensor)
    forget_row(sensor)
    _h.part_push_mount_order(w.x)
    assert _h.combat_dump(_slot(w.x))["mount_order"][0] == \
        nc.REF_UNREPRESENTABLE
    t = _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0), target=w.x)
    t.SetTargetOffset(TGPoint3(1.0, 0.0, 0.0))
    assert nc.step_scan().ok
    assert _begin() is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[0] == 0 and rec[4] == ["steer_point"]
    (wr,) = rec[1]
    assert wr[0] == _row(t) and wr[2:] == (None,) * 4
    _h.combat_k3_end()
    p = t.GetTranslate()
    assert _hx((p.x, p.y, p.z)) == _hx((0.0, -100.0 + 60.0 * DT, 0.0))
    c = _h.combat_k3_counts()
    assert c["k3_refusals"]["steer_point"] == 1
    assert c["k3_steer_reasons"]["unattributed"] == 1
    # Reported once.
    assert nc.step_scan().ok
    _begin()
    assert _h.combat_k3_next()[4] == []
    _h.combat_k3_end()


@pytest.fixture
def two_sets(world):
    """A target in a SECOND set: the guide's offset_between must resolve
    both sets' frames (one set short-circuits to zeros, frames unread)."""
    w = world
    w.other = SetClass()
    w.other.SetName(SET2)
    App.g_kSetManager._sets[SET2] = w.other
    w.y = _ship(w.other, "K3BindY", (0.0, 100.0, 0.0))
    w.ships = [w.x, w.src, w.y]
    yield w
    App.g_kSetManager._sets.pop(SET2, None)


def test_an_unresolved_frame_is_refused(two_sets, monkeypatch):
    """A set whose row frame is unresolved (frames.frame_of raised at its
    door, Stage 11+12 Task A3): refused (frame); the shot flies on, no
    guide write."""
    from tests.helpers.unresolved_frame import unresolve_frame
    w = two_sets
    t = _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0), target=w.y)
    assert nc.step_scan().ok
    unresolve_frame(monkeypatch, w.other)
    assert _begin() is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[0] == 0 and rec[4] == ["frame"]
    (wr,) = rec[1]
    assert wr[0] == _row(t) and wr[2:] == (None,) * 4
    _h.combat_k3_end()
    assert _h.combat_k3_counts()["k3_refusals"]["frame"] == 1


def test_the_scan_frames_a_target_outside_it(two_sets):
    """A target outside the scan in a set no scanned ship is in: the step
    scan frames its set too (step_scan.h), so the guide decides natively
    -- two plain sets are two frames, the shot goes ballistic -- with no
    refusal. Out of the scan is out of the Ships roster (Stage 11+12 Task
    B2): SET2 outside the set manager."""
    w = two_sets
    App.g_kSetManager._sets.pop(SET2)    # w.y is not in the roster
    t = _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0), target=w.y)
    st = nc.step_scan()
    assert [id(s) for s in st.ships] == [id(w.x), id(w.src)]
    assert _slot(w.other) in st.sets
    assert _begin() is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[4] == []
    (wr,) = rec[1]
    assert wr[0] == _row(t) and wr[2:] == (None,) * 4
    _h.combat_k3_end()


def test_begin_protocol_errors_and_per_torpedo_refusals(world):
    """No scan taken this step is a protocol error (the driver always takes
    one); an `_active` entry with no row is refused alone (table), the
    other torpedo stepped."""
    w = world
    t = _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0))
    _h.combat_step_reset()           # no scan this step
    with pytest.raises(RuntimeError, match="no step scan"):
        _begin()
    assert not _h.combat_k3_open()
    assert nc.step_scan().ok
    assert _begin(n_active=len(projectiles._active) + 1) is None
    rec = _h.combat_k3_next(trace=True)
    assert rec[4] == ["table"]
    assert [wr[0] for wr in rec[1]] == [_row(t)]
    _h.combat_k3_end()
    c = _h.combat_k3_counts()
    assert c["k3_refusals"]["table"] == 1
    with pytest.raises(ValueError):
        _h.combat_k3_begin(DT, (0.0, 0.0), False, {})   # no n_active


def test_protocol_errors_raise(world):
    w = world
    _fire(w, (0.0, -100.0, 0.0), (0.0, 60.0, 0.0), target=w.x)
    with pytest.raises(RuntimeError):
        _h.combat_k3_next()          # no session
    assert nc.step_scan().ok
    assert _begin() is None
    with pytest.raises(RuntimeError):
        _begin()                     # a session is open
    with pytest.raises(RuntimeError):
        _h.combat_k3_end()           # not DONE
    _h.combat_k3_abandon()
    assert not _h.combat_k3_open()


def test_a_hit_with_no_view_offset_is_refused(world):
    """The target has an instance but its set no view offset in the
    context (the driver sends one for every scan set; here none): refused
    (resolve_hit), the torpedo flies on -- no hit, not expired."""
    w = world
    t = _fire(w, (0.0, 40.0, 0.0), (0.0, 600.0, 0.0))
    assert nc.step_scan().ok
    assert _h.combat_k3_begin(
        DT, (0.0, 0.0), False,
        {"n_active": len(projectiles._active), "iids": {_slot(w.x): 1},
         "view_offsets": {}}) is None
    rec = _h.combat_k3_next()
    assert rec[0] == 0 and rec[3] == [] and rec[2] == []
    assert rec[4] == ["resolve_hit"]
    _h.combat_k3_end()
    p = t.GetTranslate()
    assert _hx((p.x, p.y, p.z)) == _hx((0.0, 40.0 + 600.0 * DT, 0.0))
