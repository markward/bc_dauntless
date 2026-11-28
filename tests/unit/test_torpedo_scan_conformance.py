"""The incoming-torpedo table: its contract, and the answer of the Python walk
it replaced.

App.AIScriptAssist_GetIncomingTorpIDsInSet used to walk projectiles._active
in Python, calling _closing_time per torpedo -- over half of all AI time in a
64-ship fight. It now asks a table (engine/appc/torpedo_scan.py, native). This file proves three things:

  * the table obeys its contract;
  * the table's answer is the reference walk's, id for id and in order, over
    randomised fights -- including borderline thresholds, which is where a
    fused multiply-add in the native kernel would show;
  * projectiles keeps the table in step with every way the torpedo list and a
    torpedo's own velocity, source and set change.
"""
from tests.helpers import sub_members as _sm
import math
import random

import pytest

import App
from engine.appc import projectiles, torpedo_scan
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import HullSubsystem
from engine.appc.transform_store import NativeTransformStore
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import ship_members
from tests.helpers import beam_vectors as bv
from tests.helpers import oracle_incoming

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

_HAS_NATIVE = _h is not None and hasattr(_h, "torpedo_scan_add")

SET = 7

# ── The deleted Python's answers, recorded (hygiene slice 2.6) ─────────────
# Each `_want("<name>", ...)` is the frozen reference's answer
# (tests/helpers/oracle_incoming.py) to that call: recorded from it while it
# lived, the next one this test's case of
# tests/fixtures/incoming_torpedo_vectors.json.gz holds
# (tests/helpers/beam_vectors.py Wants); the C answer is held to it by the
# test's own assertion. A torpedo is stored by its place in
# projectiles._active, never its ObjID (process history).

_WANTS = []


@pytest.fixture(autouse=True)
def _oracle_answers(request):
    _WANTS.append(bv.Wants("incoming_torpedo"))
    failed = request.session.testsfailed
    try:
        yield
    finally:
        wants = _WANTS.pop()
        # A test that failed already said why (one report, not two).
        if request.session.testsfailed == failed:
            wants.close()


def _want(label, fn=None):
    return _WANTS[-1](label, fn)


def _native_scan():
    scan = torpedo_scan.NativeTorpedoScan(_h)
    scan.clear()
    return scan, NativeTransformStore(_h)


BACKENDS = [
    pytest.param(_native_scan, id="native", marks=pytest.mark.skipif(
        not _HAS_NATIVE, reason="native torpedo_scan bindings not built")),
]


@pytest.fixture(params=BACKENDS)
def backend(request):
    scan, store = request.param()
    handles = []

    def torp(tid, pos, vel, group=SET, source=None):
        h = store.alloc()
        handles.append(h)
        store.set_position(*h, *pos)
        scan.add(tid, h[0], h[1], *vel, source is not None,
                 source or 0, group)
        return h

    yield scan, store, torp
    scan.clear()
    for h in handles:
        try:
            store.free(*h)
        except Exception:
            pass


def _ask(scan, threshold, match=False, firing=0, offsets=((SET, 0, 0, 0),),
         obs=(0.0, 0.0, 0.0), obs_vel=(0.0, 0.0, 0.0)):
    return scan.incoming(obs, obs_vel, threshold, match, firing, list(offsets))


# ── The contract ─────────────────────────────────────────────────────────────

def test_lists_only_torpedoes_closing_within_the_threshold(backend):
    scan, _store, torp = backend
    torp(1, (0, 100, 0), (0, -50, 0))
    torp(2, (0, 100, 0), (0, 50, 0))
    torp(3, (0, 1000, 0), (0, -10, 0))
    assert _ask(scan, 18.0) == [1]


def test_a_group_with_no_offset_is_another_frame(backend):
    scan, _store, torp = backend
    torp(1, (0, 100, 0), (0, -50, 0), group=SET)
    torp(2, (0, 100, 0), (0, -50, 0), group=99)
    assert _ask(scan, 18.0) == [1]
    assert _ask(scan, 18.0, offsets=[(SET, 0, -1000, 0)]) == []


def test_the_source_filter(backend):
    scan, _store, torp = backend
    torp(1, (0, 100, 0), (0, -50, 0), source=40)
    torp(2, (0, 100, 0), (0, -50, 0), source=41)
    torp(3, (0, 100, 0), (0, -50, 0))
    assert _ask(scan, 18.0, match=True, firing=40) == [1]
    assert _ask(scan, 18.0) == [1, 2, 3]


def test_order_survives_removal(backend):
    scan, _store, torp = backend
    for i in range(1, 201):
        torp(i, (0, 100, 0), (0, -50, 0))
    for i in range(1, 201, 2):
        assert scan.remove(i) is True
    assert scan.remove(1) is False
    torp(500, (0, 100, 0), (0, -50, 0))
    assert _ask(scan, 18.0) == list(range(2, 201, 2)) + [500]
    assert scan.size() == 101


def test_velocity_reads_the_row(backend):
    """A row's velocity, read back (the K3 kernel's scan write and the
    `_velocity` setter's are compared through it)."""
    scan, _store, torp = backend
    torp(1, (0, 10, 0), (1.0, 2.0, 3.0))
    assert scan.velocity(1) == (1.0, 2.0, 3.0)
    scan.set_velocity(1, 4, 5, 6)
    assert scan.velocity(1) == (4.0, 5.0, 6.0)
    assert scan.velocity(2) is None
    scan.remove(1)
    assert scan.velocity(1) is None


def test_updates_and_live_positions(backend):
    scan, store, torp = backend
    h = torp(1, (0, 1000, 0), (0, 50, 0))
    assert _ask(scan, 18.0) == []
    scan.set_velocity(1, 0, -50, 0)
    assert _ask(scan, 18.0) == []          # ETA 20 s
    store.set_position(*h, 0, 100, 0)
    assert _ask(scan, 18.0) == [1]
    scan.set_group(1, 99)
    assert _ask(scan, 18.0) == []
    scan.set_group(1, SET)
    scan.set_source(1, True, 40)
    assert _ask(scan, 18.0, match=True, firing=41) == []
    scan.set_velocity(5, 1, 1, 1)          # unknown id: ignored
    assert scan.size() == 1


# ── Agreement with the reference walk ───────────────────────────────────────

@pytest.fixture
def space():
    projectiles._active.clear()
    s = App.SetClass_Create()
    yield s
    projectiles._active.clear()


def _ship(space, x, y, z, vel=(0.0, 0.0, 0.0)):
    s = ShipClass()
    ship_members.put(s, _hull=HullSubsystem("H"))
    s.GetHull().SetMaxCondition(1000.0)
    s.SetWorldLocation(TGPoint3(x, y, z))
    s.SetVelocity(TGPoint3(*vel))
    space.AddObjectToSet(s, "Ship%d" % id(s))
    return s


def _torp(space, pos, vel, source=None):
    t = projectiles.Torpedo()
    t.SetTranslateXYZ(*pos)
    obj_members.put(t, _velocity=TGPoint3(*vel))
    _sm.put(t, _source_ship=source)
    projectiles.register(t)
    if t.GetContainingSet() is None:
        space.AddObjectToSet(t, "Torp%d" % t._id)
    return t


def _reference(observer, threshold, firing, match):
    """The reference walk's answer: the ids of the torpedoes in flight the
    deleted Python called incoming, in list order (recorded as places in
    the list)."""
    active = list(projectiles._active)
    at = _want("incoming_ids", lambda: [
        i for i, t in enumerate(active)
        if oracle_incoming.is_incoming(observer, t, threshold, firing,
                                       match)])
    return [active[i].GetObjID() for i in at]


@pytest.mark.parametrize("seed", range(12))
def test_the_table_answers_what_the_walk_answered(space, seed):
    rng = random.Random(seed)
    ships = [_ship(space, *(rng.uniform(-300, 300) for _ in range(3)),
                   vel=tuple(rng.uniform(-10, 10) for _ in range(3)))
             for _ in range(6)]
    for _ in range(300):
        _torp(space, tuple(rng.uniform(-400, 400) for _ in range(3)),
              tuple(rng.uniform(-60, 60) for _ in range(3)),
              source=rng.choice(ships + [None]))
    for observer in ships:
        for threshold in (0.5, 3.0, 18.0, 3600.0):
            for firing, match in ((App.NULL_ID, False),
                                  (ships[0].GetObjID(), True)):
                got = projectiles.incoming_ids(observer, threshold, firing, match)
                assert got == _reference(observer, threshold, firing, match)


def test_borderline_thresholds_agree_to_the_bit(space):
    # Every torpedo's own ETA, taken as the threshold: the compare sits
    # exactly on the boundary, so any rounding difference between the kernel
    # and _closing_time flips the answer.
    rng = random.Random(99)
    observer = _ship(space, 1.5, -2.25, 3.0, vel=(0.3, -0.7, 1.1))
    torps = [_torp(space, tuple(rng.uniform(-400, 400) for _ in range(3)),
                   tuple(rng.uniform(-60, 60) for _ in range(3)))
             for _ in range(400)]
    for t in torps:
        eta = _want("_closing_time",
                    lambda: oracle_incoming._closing_time(observer, t))
        if eta is None:
            continue
        for threshold in (eta, math.nextafter(eta, -math.inf),
                          math.nextafter(eta, math.inf)):
            got = projectiles.incoming_ids(observer, threshold, App.NULL_ID, False)
            assert got == _reference(observer, threshold, App.NULL_ID, False)


def _one(observer, t, threshold, firing, match):
    """App.AIScriptAssist_TorpIsIncoming's answer for ONE torpedo (the C
    torpedo_is_incoming, which replaced projectiles.is_incoming)."""
    return 1 if _h.torpedo_is_incoming(observer, t, threshold, firing,
                                       match) else 0


@pytest.mark.parametrize("seed", range(6))
def test_the_one_torpedo_test_answers_what_the_deleted_python_answered(space, seed):
    # Distinct values per seed: every torpedo against every observer, every
    # threshold and both filter states, through the SDK entry point.
    rng = random.Random(1000 + seed)
    ships = [_ship(space, *(rng.uniform(-300, 300) for _ in range(3)),
                   vel=tuple(rng.uniform(-10, 10) for _ in range(3)))
             for _ in range(4)]
    torps = [_torp(space, tuple(rng.uniform(-400, 400) for _ in range(3)),
                   tuple(rng.uniform(-60, 60) for _ in range(3)),
                   source=rng.choice(ships + [None]))
             for _ in range(80)]
    seen = {0: 0, 1: 0}
    for observer in ships:
        for t in torps:
            for threshold in (0.5, 3.0, 18.0, 3600.0):
                for firing, match in ((App.NULL_ID, False),
                                      (ships[0].GetObjID(), True)):
                    want = 1 if _want(
                        "is_incoming", lambda: oracle_incoming.is_incoming(
                            observer, t, threshold, firing, match)) else 0
                    got = App.AIScriptAssist_TorpIsIncoming(
                        observer, t, threshold, firing, match)
                    assert got == want
                    seen[got] += 1
    assert seen[0] and seen[1]  # both answers were exercised


def test_the_one_torpedo_test_is_the_python_on_the_boundary(space):
    rng = random.Random(4242)
    observer = _ship(space, -2.75, 1.125, 0.5, vel=(0.9, 0.2, -1.3))
    torps = [_torp(space, tuple(rng.uniform(-400, 400) for _ in range(3)),
                   tuple(rng.uniform(-60, 60) for _ in range(3)))
             for _ in range(200)]
    hits = 0
    for t in torps:
        eta = _want("_closing_time",
                    lambda: oracle_incoming._closing_time(observer, t))
        if eta is None:
            assert _one(observer, t, 1e300, App.NULL_ID, False) == 0
            continue
        for threshold in (eta, math.nextafter(eta, -math.inf),
                          math.nextafter(eta, math.inf)):
            want = 1 if _want(
                "is_incoming", lambda: oracle_incoming.is_incoming(
                    observer, t, threshold, App.NULL_ID, False)) else 0
            assert _one(observer, t, threshold, App.NULL_ID, False) == want
            hits += want
    assert hits


def test_the_one_torpedo_test_takes_a_torpedo_not_in_flight(space):
    # The deleted Python asked any Torpedo, in the table or not.
    observer = _ship(space, 0, 0, 0)
    t = projectiles.Torpedo()
    t.SetTranslateXYZ(0, 100, 0)
    obj_members.put(t, _velocity=TGPoint3(0, -50, 0))
    space.AddObjectToSet(t, "Loose%d" % id(t))
    assert t not in projectiles._active
    assert _want("is_incoming", lambda: oracle_incoming.is_incoming(
        observer, t, 18.0, App.NULL_ID, False))
    assert _one(observer, t, 18.0, App.NULL_ID, False) == 1
    assert _one(observer, t, 1.5, App.NULL_ID, False) == 0
    assert _one(observer, observer, 18.0, App.NULL_ID, False) == 0


# ── projectiles keeps the table in step ─────────────────────────────────────

def _ids(observer):
    return projectiles.incoming_ids(observer, 18.0, App.NULL_ID, False)


def test_a_velocity_change_after_launch_is_seen(space):
    ship = _ship(space, 0, 0, 0)
    t = _torp(space, (0, 100, 0), (0, 50, 0))
    assert _ids(ship) == []
    obj_members.put(t, _velocity=TGPoint3(0, -50, 0))
    assert _ids(ship) == [t.GetObjID()]


def test_a_source_change_after_launch_is_seen(space):
    ship = _ship(space, 0, 0, 0)
    shooter = _ship(space, 0, 500, 0)
    t = _torp(space, (0, 100, 0), (0, -50, 0))
    assert projectiles.incoming_ids(ship, 18.0, shooter.GetObjID(), True) == []
    _sm.put(t, _source_ship=shooter)
    assert projectiles.incoming_ids(
        ship, 18.0, shooter.GetObjID(), True) == [t.GetObjID()]


def test_leaving_the_set_is_seen(space):
    ship = _ship(space, 0, 0, 0)
    t = _torp(space, (0, 100, 0), (0, -50, 0))
    assert _ids(ship) == [t.GetObjID()]
    space.RemoveObjectFromSet(t.GetName())
    assert _ids(ship) == []
    space.AddObjectToSet(t, "Torp back")
    assert _ids(ship) == [t.GetObjID()]


def test_expire_and_every_list_mutation_are_seen(space):
    ship = _ship(space, 0, 0, 0)
    a = _torp(space, (0, 100, 0), (0, -50, 0))
    b = _torp(space, (0, 100, 0), (0, -50, 0))
    projectiles.expire(a)
    assert _ids(ship) == [b.GetObjID()]
    projectiles._active.clear()
    assert _ids(ship) == []
    space.AddObjectToSet(a, "Torp a again")   # expire took it out of the set
    # Fixtures put torpedoes on the list by hand, without register().
    projectiles._active.append(b)
    assert _ids(ship) == [b.GetObjID()]
    projectiles._active.insert(0, a)
    assert _ids(ship) == [a.GetObjID(), b.GetObjID()]
    projectiles._active.remove(a)
    assert _ids(ship) == [b.GetObjID()]
    projectiles._active[:] = [a, b]
    assert _ids(ship) == [a.GetObjID(), b.GetObjID()]
    del projectiles._active[0]
    assert _ids(ship) == [b.GetObjID()]
    assert projectiles._active.pop() is b
    assert _ids(ship) == []


def test_a_replaced_list_rebuilds_the_table(space, monkeypatch):
    """`_active` replaced by a plain list: nothing keeps the table in step,
    so every query rebuilds it from the list (native App layer Stage 3c
    §3.4: no Python walk answers instead)."""
    ship = _ship(space, 0, 0, 0)
    t = projectiles.Torpedo()
    t.SetTranslateXYZ(0, 100, 0)
    obj_members.put(t, _velocity=TGPoint3(0, -50, 0))
    space.AddObjectToSet(t, "Loose")
    monkeypatch.setattr(projectiles, "_active", [t])
    assert _ids(ship) == [t.GetObjID()]
    # A change no hook sees (the list is plain) is still answered.
    u = projectiles.Torpedo()
    u.SetTranslateXYZ(0, -100, 0)
    obj_members.put(u, _velocity=TGPoint3(0, 50, 0))
    space.AddObjectToSet(u, "Loose2")
    projectiles._active[:] = [u]           # same length: no size mismatch
    assert _ids(ship) == [u.GetObjID()]
    assert not hasattr(projectiles, "_walk_incoming_ids")


def test_the_backend_follows_the_transform_store():
    # Rows hold transform handles, so the table must index the same store
    # every ObjectClass allocates from.
    scan = torpedo_scan.get_scan()
    assert isinstance(scan, torpedo_scan.NativeTorpedoScan)


# ── The one-torpedo test's own branches (T20 slice 20-Xb fix round 1,
# Ruling T20-36 item 4; review Y I-1): each a distinct-value case against
# the frozen oracle, so the branch's mutant fails. ──────────────────────────

def _both(observer, t, threshold):
    want = 1 if _want("is_incoming", lambda: oracle_incoming.is_incoming(
        observer, t, threshold, App.NULL_ID, False)) else 0
    return want, _one(observer, t, threshold, App.NULL_ID, False)


def test_a_torpedo_in_another_frame_or_no_set_is_never_incoming(space):
    """local_in None: a torpedo in another plain set (its own frame) and
    one in no set at all, both closing fast and close: never incoming."""
    observer = _ship(space, 0, 0, 0)
    other = App.SetClass_Create()
    App.g_kSetManager.AddSet(other, "OtherFrame%d" % id(other))
    try:
        far = projectiles.Torpedo()
        far.SetTranslateXYZ(0, 10, 0)
        obj_members.put(far, _velocity=TGPoint3(0, -50, 0))
        other.AddObjectToSet(far, "Far%d" % id(far))
        loose = projectiles.Torpedo()
        loose.SetTranslateXYZ(0, 10, 0)
        obj_members.put(loose, _velocity=TGPoint3(0, -50, 0))
        assert loose.GetContainingSet() is None
        for t in (far, loose):
            assert _both(observer, t, 3600.0) == (0, 0)
    finally:
        App.g_kSetManager.DeleteSet("OtherFrame%d" % id(other))


def test_a_torpedo_on_top_of_the_observer_is_incoming_at_once(space):
    """dist < 1e-6: the closing time is 0 (whatever the velocities): within
    any threshold >= 0, even one with the torpedo receding."""
    observer = _ship(space, 4.0, -2.0, 1.0)
    t = _torp(space, (4.0, -2.0, 1.0 + 5e-7), (0.0, 0.0, 30.0))
    assert _both(observer, t, 0.0) == (1, 1)


def test_a_torpedo_closing_slower_than_the_floor_is_not_approaching(space):
    """closing <= 1e-6 is not approaching: a torpedo 100 GU out closing at
    5e-7 GU/s is never incoming, even with an unbounded threshold (an ETA of
    2e8 s would be within it)."""
    observer = _ship(space, 0, 0, 0)
    t = _torp(space, (0.0, 100.0, 0.0), (0.0, -5e-7, 0.0))
    assert _both(observer, t, 1e300) == (0, 0)
    quick = _torp(space, (0.0, 100.0, 0.0), (0.0, -2e-6, 0.0))
    assert _both(observer, quick, 1e300) == (1, 1)


def test_the_distance_is_a_sqrt_not_a_power(space):
    """TGPoint3.Length is math.sqrt: for this offset (found by search)
    `** 0.5` is one ulp off it, and with the threshold AT the oracle's ETA
    the power's longer distance would put the torpedo just outside it."""
    import math as _m
    p = (-35.14638433594217, 56.26624848900212, 183.3944831854285)
    s2 = p[0] * p[0] + p[1] * p[1] + p[2] * p[2]
    assert _m.sqrt(s2) != s2 ** 0.5
    observer = _ship(space, 0, 0, 0)
    t = _torp(space, p, (3.5146384335942176, -5.626624848900213,
                         -18.33944831854285))
    eta = _want("_closing_time",
                lambda: oracle_incoming._closing_time(observer, t))
    assert eta.hex() == "0x1.3ffffffffffffp+3"
    assert _both(observer, t, eta) == (1, 1)

