"""AvoidObstacles' obstacle scan, native for stock instances (phase 6 AI part
2, Task 2).

The SDK's AvoidObstacles.TestCourseOverride walks GetNearObjects and calls
NeedToAvoid on every object but the ship (AI/Preprocessors.py:1747-1762).
The host's ``combat_ai_avoid_scan`` replaces that loop for a stock instance:
the same objects, in the same order, by identity, as the SDK loop. It reads
the engine's state the App getters return; since Stage 4b no App method is
checked for a Python override or patch (spec 2026-11-15 §2.5).

Pinned here: the native list against the real SDK loop on random scenes, a
patched NeedToAvoid (SDK code) sending the whole call back to the SDK, and
lDontAvoidTypes read from the instance on every call."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random
import sys

import pytest

import App
import AI.Preprocessors as pp

from engine.appc import ai_native
from engine.appc import ai_optimized
from engine.appc.ai import ProximityCheck_Create
from engine.appc.math import TGPoint3
from engine.appc.planet import Planet_Create, Sun_Create, _ProximityIteration
from engine.appc.projectiles import Torpedo
from engine.appc.ships import ShipClass
from tests.helpers import ai_fields

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(_h is None, reason="native host not built")


class _CodeAI:
    def __init__(self, ship):
        self._ship = ship

    def GetShip(self):
        return self._ship


def _inst(ship=None):
    """A real SDK AvoidObstacles, bound the way the engine binds it."""
    node = ai_optimized.optimized_version_of(pp.AvoidObstacles())
    node.pCodeAI = _CodeAI(ship)
    return node


def _sdk_loop(inst, ship, psr, it):
    """The SDK's loop (AI/Preprocessors.py:1748-1761), verbatim but for the
    manager: the handle's own cursor is what GetNextObject advances."""
    out = []
    obj = it.next_object()
    while obj != None:                               # noqa: E711 (SDK spelling)
        if obj.GetObjID() != ship.GetObjID():
            if pp.AvoidObstacles.NeedToAvoid(inst, ship, psr, obj):
                out.append(obj)
        obj = it.next_object()
    return out


def _ship(r=1.0):
    s = ShipClass()
    s.SetRadius(r)
    return s


def _place(obj, rng, spread):
    obj.SetTranslateXYZ(*(rng.choice((float(rng.randint(-spread, spread)),
                                      rng.uniform(-spread, spread)))
                          for _ in range(3)))


def _velocity(obj, rng):
    if rng.random() < 0.15:
        obj.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    else:
        obj.SetVelocity(TGPoint3(*(rng.uniform(-6.0, 6.0) for _ in range(3))))


def _pool():
    """One of every kind of object a near query can hand AvoidObstacles."""
    out = [_ship() for _ in range(18)]
    rock = _ship()
    _h._test_set_rock(rock, True)
    out.append(rock)
    out.append(Planet_Create(6.0, ""))
    out.append(Sun_Create(9.0, 1.0, 0.0, "", ""))
    out.append(App.Debris())
    out.append(Torpedo())
    out.append(App.MetaNebula_Create(1.0, 1.0, 1.0, 0.5, 0.5, "", ""))
    out.append(ProximityCheck_Create())
    out.append(App.AsteroidField())
    return out


def _randomise(pool, rng):
    for obj in pool:
        _place(obj, rng, 12)
        if hasattr(type(obj), "SetVelocity"):
            _velocity(obj, rng)
        if isinstance(obj, ShipClass):
            obj.SetRadius(rng.choice((0.0, rng.uniform(0.0, 4.0), 2.0)))
        roll = rng.random()
        if roll < 0.1:
            obj.SetScale(rng.choice((0.0, -1.0, float("inf"))))
        elif roll < 0.4:
            obj.SetScale(rng.uniform(0.5, 3.0))
        else:
            obj.SetScale(1.0)


@pytest.fixture(params=("memos_on", "memos_off"))
def memos(request):
    """Each exactness test with the host memos on, and forced off (what a
    Python other than 3.11, or a failed memo self-test, runs): the native
    answers must not depend on them."""
    off = request.param == "memos_off"
    _h.ai_memo_force_off(off)
    yield request.param
    _h.ai_memo_force_off(False)


def test_native_scan_equals_the_sdk_loop_on_random_scenes(memos):
    rng = random.Random(20261107)
    pool = _pool()
    ai_native.reset_stats()
    avoided = walked = predicted = 0
    for scene in range(200):
        _randomise(pool, rng)
        ship = pool[0]
        inst = _inst(ship)
        if scene % 5 == 0:
            inst.fPredictionTime = rng.uniform(1.0, 30.0)
        n = rng.randint(2, 40)
        objs = [rng.choice(pool) for _ in range(n)]
        if rng.random() < 0.5:
            objs.insert(rng.randrange(len(objs) + 1), ship)
        psr = ship.GetRadius() * inst.fPersonalSpace

        want = _sdk_loop(inst, ship, psr, _ProximityIteration(objs))
        it = _ProximityIteration(objs)
        got = _h.combat_ai_avoid_scan(inst, ship, psr, it)

        assert [id(o) for o in got] == [id(o) for o in want], scene
        assert it._cursor == len(it)                  # walked, as the SDK's
        avoided += len(want)
        walked += len(objs)
        sl = ship.GetWorldLocation()
        for o in want:
            d = o.GetWorldLocation()
            d.Subtract(sl)
            predicted += not d.Length() < psr + o.GetRadius()
    # Both answers occur often, and the hit-time branch decides a good share
    # of the avoids: the scenes exercise the formula, not one branch.
    assert walked * 0.1 < avoided < walked * 0.9, (avoided, walked)
    assert predicted > avoided * 0.2, (predicted, avoided)


def _scene_in_a_set():
    pset = App.SetClass_Create()
    pset.SetName("AvoidScan")
    ship = _ship(1.0)
    pset.AddObjectToSet(ship, "Me")
    others = []
    for i, x in enumerate((3.0, 40.0, 6.0)):
        o = _ship(1.0)
        o.SetTranslateXYZ(x, 0.0, 0.0)
        pset.AddObjectToSet(o, "Other%d" % i)
        others.append(o)
    return ship, others


def test_a_patched_needtoavoid_runs_the_sdk_loop(monkeypatch):
    ship, others = _scene_in_a_set()
    inst = _inst(ship)

    calls = []
    original = pp.AvoidObstacles.NeedToAvoid

    def recording(self, pShip, fPersonalSpaceRadius, pObject):
        calls.append(pObject)
        return original(self, pShip, fPersonalSpaceRadius, pObject)

    ai_native.reset_stats()
    inst.TestCourseOverride()
    assert calls == []                           # stock: the scan ran native
    assert ai_native.stats()["avoid"]["native"] == 1

    monkeypatch.setattr(pp.AvoidObstacles, "NeedToAvoid", recording)
    ai_native.reset_stats()
    inst.TestCourseOverride()
    s = ai_native.stats()["avoid"]
    assert s["native"] == 0
    assert s["reasons"] == {"not_stock": 1}
    assert {id(o) for o in calls} == {id(o) for o in others}


def test_lDontAvoidTypes_changed_on_the_instance_is_honoured():
    ship = _ship(1.0)
    inst = _inst(ship)
    torp = Torpedo()
    torp.SetTranslateXYZ(2.0, 0.0, 0.0)          # inside personal space
    planet = Planet_Create(1.0, "")
    planet.SetTranslateXYZ(0.0, 2.0, 0.0)        # inside too
    psr = ship.GetRadius() * inst.fPersonalSpace
    objs = [torp, planet]

    def both():
        want = _sdk_loop(inst, ship, psr, _ProximityIteration(objs))
        got = _h.combat_ai_avoid_scan(inst, ship, psr, _ProximityIteration(objs))
        assert got == want
        return got

    assert both() == [planet]                    # stock list skips torpedoes
    inst.lDontAvoidTypes = [App.CT_PLANET]
    assert both() == [torp]
    inst.lDontAvoidTypes.append(App.CT_TORPEDO)  # mutated in place
    assert both() == []
    inst.lDontAvoidTypes = ()
    assert both() == [torp, planet]


def _course(result):
    """(direction, speed) as exact floats, for comparing two answers."""
    direction, speed = result
    if direction is None:
        return (None, speed)
    return ((direction.x.hex(), direction.y.hex(), direction.z.hex()),
            float(speed).hex())


def test_native_test_course_override_equals_the_sdk_method(memos):
    """The whole engine TestCourseOverride (the SDK body around the native
    loop, then the SDK's AvoidObjects) against the SDK method itself, from the
    same unit-vector RNG state, on crowded scenes where avoidance fires. The
    A/B fights never put an obstacle on a collision course, so this is where
    a non-empty avoid list is compared end to end."""
    from engine.appc import math as appc_math
    rng = random.Random(1107)
    pset = App.SetClass_Create()
    pset.SetName("AvoidCrowd")
    ship = _ship(2.0)
    pset.AddObjectToSet(ship, "Me")
    others = []
    for i in range(16):
        o = _ship(1.0)
        pset.AddObjectToSet(o, "Other%d" % i)
        others.append(o)
    planet = Planet_Create(5.0, "")
    pset.AddObjectToSet(planet, "Rock")
    others.append(planet)

    ai_native.reset_stats()
    fired = 0
    trials = 60
    for _ in range(trials):
        ship.SetTranslateXYZ(0.0, 0.0, 0.0)
        _velocity(ship, rng)
        for o in others:
            _place(o, rng, 25)
            if isinstance(o, ShipClass):
                _velocity(o, rng)
                o.SetRadius(rng.uniform(0.5, 3.0))
        inst = _inst(ship)
        state = appc_math._unit_vector_rng.getstate()
        want = pp.AvoidObstacles.TestCourseOverride(inst)
        after = appc_math._unit_vector_rng.getstate()
        appc_math._unit_vector_rng.setstate(state)
        got = inst.TestCourseOverride()
        assert _course(got) == _course(want)
        assert appc_math._unit_vector_rng.getstate() == after
        fired += want[0] is not None
    assert fired > trials // 4, fired
    s = ai_native.stats()["avoid"]
    assert s["native"] == trials and s["python"] == 0, s
    assert s["counts"]["avoided"] > 0, s


def _scan_both(inst, ship, objs):
    psr = ship.GetRadius() * inst.fPersonalSpace
    want = _sdk_loop(inst, ship, psr, _ProximityIteration(objs))
    got = _h.combat_ai_avoid_scan(inst, ship, psr, _ProximityIteration(objs))
    assert [id(o) for o in got] == [id(o) for o in want]
    return got


def test_a_type_with_no_dict_attribute_is_read_natively():
    """The scan reads each object's instance dict from its slot, never
    through its `__dict__` attribute: one whose `__dict__` attribute is
    missing is read as any other."""
    from tests.unit.test_ai_native_gate import _NoDictShip
    ship = _ship(1.0)
    inst = _inst(ship)
    a, b = _NoDictShip(), _NoDictShip()
    for o, x in ((a, 3.0), (b, 30.0)):
        o.SetRadius(1.0)
        o.SetTranslateXYZ(x, 0.0, 0.0)
    psr = ship.GetRadius() * inst.fPersonalSpace
    # The SDK answer is taken with `__dict__` visible: since Stage 3c the
    # SDK's GetVelocityTG reads an owned descriptor, which goes through
    # `obj.__dict__`, so with it hidden the SDK loop itself raises. Only the
    # native scan is under test with it hidden.
    want = _sdk_loop(inst, ship, psr, _ProximityIteration([a, b]))
    assert want == [a]
    ai_native.reset_stats()
    _NoDictShip.hidden = True
    try:
        got = _h.combat_ai_avoid_scan(inst, ship, psr,
                                      _ProximityIteration([a, b]))
    finally:
        _NoDictShip.hidden = False
    assert [id(o) for o in got] == [id(o) for o in want]


def test_native_counts_only_calls_that_ran_the_native_scan(monkeypatch):
    """An early return counts nothing. A patched GetNextObject (an App
    method) is not seen: the scan walks the engine's handle natively (the
    new rule, spec 2026-11-15 §2.5)."""
    ship, others = _scene_in_a_set()
    inst = _inst(_ship(1.0))                  # this ship is in no set
    ai_native.reset_stats()
    assert inst.TestCourseOverride() == (None, None)
    s = ai_native.stats()["avoid"]
    assert (s["native"], s["python"]) == (0, 0), s

    inst = _inst(ship)
    pm = ship.GetContainingSet().GetProximityManager()
    walked = []
    real_next = type(pm).GetNextObject

    def next_object(it=None):
        obj = real_next(pm, it)
        walked.append(obj)
        return obj
    monkeypatch.setitem(pm.__dict__, "GetNextObject", next_object)
    ai_native.reset_stats()
    inst.TestCourseOverride()
    s = ai_native.stats()["avoid"]
    assert (s["native"], s["python"], s["reasons"]) == (1, 0, {}), s
    assert walked == []


def test_physics_class_is_read_at_use(monkeypatch):
    """PhysicsObjectClass_Cast reads engine.appc.objects.PhysicsObjectClass
    when it is called, so the scan does too: rebound, a closing ship is not a
    physics object and its velocity is ignored, on both sides."""
    from engine.appc import objects
    ship = _ship(1.0)
    inst = _inst(ship)
    other = _ship(1.0)
    other.SetTranslateXYZ(20.0, 0.0, 0.0)
    other.SetVelocity(TGPoint3(-5.0, 0.0, 0.0))
    assert _scan_both(inst, ship, [other]) == [other]

    class NotPhysics:
        pass
    monkeypatch.setattr(objects, "PhysicsObjectClass", NotPhysics)
    assert _scan_both(inst, ship, [other]) == []


def test_a_replaced_get_store_in_objects_is_not_followed(monkeypatch):
    """The scan reads the native transform store, as GetWorldLocation does
    since Stage 4b (spec 2026-11-15 §2.3): a replaced objects.get_store
    steers neither, and the scan runs native."""
    from engine.appc import objects
    ship, _others = _scene_in_a_set()
    inst = _inst(ship)
    real = objects.get_store
    monkeypatch.setattr(objects, "get_store", lambda: real())
    ai_native.reset_stats()
    inst.TestCourseOverride()
    s = ai_native.stats()["avoid"]
    assert (s["native"], s["python"]) == (1, 0), s


def test_a_node_the_scan_cannot_read_runs_the_sdk_loop_counted_no_mirror():
    """The node's parameters are not native reads (an fPredictionTime int
    beyond 2**53, which no double holds exactly): the binding hands the
    whole loop back before walking anything, and the caller runs the SDK
    loop, counted python / no_mirror -- not each object through Python with
    every read taken again after it."""
    ship, others = _scene_in_a_set()
    inst = _inst(ship)
    inst.fPredictionTime = 2 ** 60 + 1
    psr = ship.GetRadius() * inst.fPersonalSpace
    it = _ProximityIteration([ship] + others)
    assert _h.combat_ai_avoid_scan(inst, ship, psr, it) is None
    assert it._cursor == 0                      # nothing walked

    ai_native.reset_stats()
    inst.TestCourseOverride()
    s = ai_native.stats()["avoid"]
    assert (s["native"], s["python"], s["reasons"]) \
        == (0, 1, {"no_mirror": 1}), s


def test_the_scan_reads_velocity_from_the_row_not_through_python():
    """Stage 3c final review I-1: `_velocity` is an OwnedPoint, so a getattr
    runs its Python `__get__` (two frames and a TGPoint3 per object). The
    scan reads each ship's mirror row instead, as read_acceleration does,
    with no Python call for `_velocity`, and decides as the SDK loop does
    with the descriptor's values."""
    import sys
    from engine.appc import native_combat as nc
    rng = random.Random(20261114)
    ship = _ship(1.0)
    others = []
    for _ in range(24):
        o = _ship(rng.uniform(0.5, 2.0))
        _place(o, rng, 12)
        o.SetVelocity(TGPoint3(*(rng.uniform(-6.0, 6.0) for _ in range(3))))
        others.append(o)
    ship.SetVelocity(TGPoint3(1.5, -2.0, 0.25))
    for o in [ship] + others:
        assert handle_of(o) is not None           # every ship has its row
    inst = _inst(ship)
    psr = ship.GetRadius() * inst.fPersonalSpace
    want = _sdk_loop(inst, ship, psr, _ProximityIteration([ship] + others))
    assert 0 < len(want) < len(others)

    get_code = nc._OwnedAggregate.__get__.__code__
    reads = []

    def spy(frame, event, arg):
        if event == "call" and frame.f_code is get_code \
                and ai_fields.attr(frame.f_locals["self"], "_name") == "_velocity":
            reads.append(frame.f_locals["obj"])

    it = _ProximityIteration([ship] + others)
    sys.setprofile(spy)
    try:
        got = _h.combat_ai_avoid_scan(inst, ship, psr, it)
    finally:
        sys.setprofile(None)
    assert [id(o) for o in got] == [id(o) for o in want]
    assert reads == []


# ── Stage 4b Task 7: no reader contracts ────────────────────────────────────
#
# The scan no longer asks whether an object's class resolves the App methods
# it reads to the engine's bodies (spec 2026-11-15 §2.5; programme §3.2, our
# design): it reads the engine's state. The one engine override of a value it
# reads, ProximityCheck.GetRadius, never reaches it: GetNearObjects never
# yields a check (test_native_near_objects.py).

def _python_calls(fn, *codes):
    """Run `fn()` with a profiler counting calls of the given code objects."""
    seen = []
    wanted = set(codes)

    def prof(frame, event, _arg):
        if event == "call" and frame.f_code in wanted:
            seen.append(frame.f_code.co_name)
    sys.setprofile(prof)
    try:
        out = fn()
    finally:
        sys.setprofile(None)
    return out, seen


def test_a_rock_is_read_natively_and_a_patched_getradius_is_not_seen(
        monkeypatch):
    """A rock (the flag; a ShipClass) has no GetRadius of its own: the scan
    reads its radius as for any ship. A patch of ShipClass.GetRadius (an
    App method) is not seen by the native scan (the Appc contract), though
    the SDK loop sees it."""
    ship = _ship(1.0)
    inst = _inst(ship)
    rock = _ship(0.5)
    _h._test_set_rock(rock, True)
    rock.SetTranslateXYZ(0.0, 8.0, 0.0)
    psr = ship.GetRadius() * inst.fPersonalSpace
    assert _scan_both(inst, ship, [rock]) == []
    monkeypatch.setattr(ShipClass, "GetRadius",
                        lambda self: 10.0 if self is rock else 1.0)
    assert _sdk_loop(inst, ship, psr, _ProximityIteration([rock])) == [rock]
    got, calls = _python_calls(
        lambda: _h.combat_ai_avoid_scan(inst, ship, psr,
                                        _ProximityIteration([rock])),
        pp.AvoidObstacles.NeedToAvoid.__code__)
    assert got == [] and calls == []


@pytest.mark.parametrize("name", ["GetRadius", "GetWorldLocation"])
def test_a_patched_shipclass_reader_is_not_seen(name, monkeypatch):
    """The new rule (programme §3.2): patching an App getter no longer
    steers the native stand-in for the SDK loop."""
    ship = _ship(1.0)
    inst = _inst(ship)
    other = _ship(0.5)
    other.SetTranslateXYZ(30.0, 0.0, 0.0)
    psr = ship.GetRadius() * inst.fPersonalSpace
    before = _h.combat_ai_avoid_scan(inst, ship, psr,
                                     _ProximityIteration([other]))
    assert before == []
    patch = {"GetRadius": lambda self: 50.0,
             "GetWorldLocation": lambda self: TGPoint3(1.0, 0.0, 0.0)}[name]
    monkeypatch.setattr(ShipClass, name, patch)
    assert _sdk_loop(inst, ship, psr, _ProximityIteration([other])) != []
    assert _h.combat_ai_avoid_scan(inst, ship, psr,
                                   _ProximityIteration([other])) == []


# ── The scan's radius read: the Object row (Stage 7b Task 3; Task 4 pins it,
# the Task 3 review's L3) ─────────────────────────────────────────────────

def test_the_scan_reads_a_rowed_ships_radius_from_the_row():
    """combat_ai_avoid_scan sizes a rowed ship from its Object row (avoid::
    row_radius_dict, counted by the test hook), not through Python."""
    ship = _ship(1.0)
    inst = _inst(ship)
    others = [_ship(0.5) for _ in range(3)]
    for i, o in enumerate(others):
        o.SetTranslateXYZ(4.0 * (i + 1), 0.0, 0.0)
        assert handle_of(o) is not None
    psr = ship.GetRadius() * inst.fPersonalSpace
    before = _h._test_radius_row_reads()
    got = _h.combat_ai_avoid_scan(inst, ship, psr,
                                  _ProximityIteration(others))
    assert _h._test_radius_row_reads() - before == len(others)
    assert got == _sdk_loop(inst, ship, psr, _ProximityIteration(others))


@pytest.mark.parametrize("radius, scale", [
    (0.1, 3.0), (0.7, 1.1), (1.0 / 3.0, 0.3), (0.1, 0.0), (0.1, -2.0),
    (0.1, float("nan")), (0.1, float("inf")), (2.0, 1.0)])
def test_the_scan_radius_is_get_radius_bit_for_bit(radius, scale):
    """The scan's radius read (avoid::read_radius: its type memo, then the
    row) equals GetRadius to the bit, for values no float sum represents
    exactly and every scale its guard tells apart: no tolerance. The
    independent oracle is GetRadius' PYTHON arithmetic (the frozen
    oracle_app_getters body over the fields as read), since GetRadius
    itself is a C getter (Stage 7b Task 4 review N1)."""
    from tests.helpers.oracle_app_getters import ObjectClass_GetRadius
    a = _ship(radius)
    a.SetScale(scale)
    want = ObjectClass_GetRadius(a)
    assert want.hex() == a.GetRadius().hex()
    before = _h._test_radius_row_reads()
    got = _h._test_read_radius(a)
    assert _h._test_radius_row_reads() == before + 1     # the row path
    assert type(got) is float and got.hex() == want.hex(), (got, want)


def test_the_scan_radius_memo_re_decides_when_the_type_changes():
    """The memo is per type and version tag: a ship of another class, and
    a class attribute patched in and out, are each re-decided -- and every
    answer is the native record's (C runtime phase 2 Task 8: a class
    attribute named `_radius` is not read), GetRadius' to the bit."""

    class _Shadowing(ShipClass):
        pass

    plain, odd = _ship(0.1), _Shadowing()
    odd.SetRadius(0.7)
    odd.SetScale(3.0)
    for obj in (plain, odd, plain, odd):        # alternate: re-decide
        before = _h._test_radius_row_reads()
        assert _h._test_read_radius(obj).hex() == obj.GetRadius().hex()
        assert _h._test_radius_row_reads() == before + 1
    _sm.put(_Shadowing, _radius=property(lambda self: 0.3))     # the tag moves
    try:
        # C runtime phase 2 Task 8: the radius is the native record's, so a
        # class attribute of that name is read by neither (the record again).
        before = _h._test_radius_row_reads()
        got = _h._test_read_radius(odd)
        assert _h._test_radius_row_reads() == before + 1
        assert got.hex() == (0.7 * 3.0).hex() == odd.GetRadius().hex()
    finally:
        del _Shadowing._radius
    before = _h._test_radius_row_reads()
    assert _h._test_read_radius(odd).hex() == odd.GetRadius().hex()
    assert _h._test_radius_row_reads() == before + 1     # the row again
