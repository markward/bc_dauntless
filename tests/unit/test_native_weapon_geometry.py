"""Native weapon geometry vs the Python it ports (native combat phase 1b, Task 2;
native/src/combat/src/weapon_geometry.cc).

Each test builds real ships with native combat on, randomises poses, mounts,
arcs, velocities and scales (seeded random.Random(20261031), 2,000 cases each)
and compares the `combat_test_*` binding with the Python function of the same
name BY float.hex(): no tolerance anywhere. K1M section 3 (F2, F7, F9-F13) is
the specification. The functions only fire control used (the torpedo aim and
cone, the pulse lead, the emitter forward) were deleted with its Python copy
(fire control native only, M3): they are compared with the answers of the
frozen reference of them (k1_reference.py, deleted in hygiene slice 2.6),
this file's cases of tests/fixtures/k1_reference_vectors.json.gz (the `_ref`
calls). The weapon geometry's frozen
Python (oracle_weapon_geometry.py) is deleted (hygiene slice 2.5): its
answers to these seeded inputs are this file's cases of
tests/fixtures/weapon_geometry_vectors.json.gz (the `_want` calls).
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import math
import random
import sys
import types

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_test_resolve_aim_world"),
    reason="native weapon geometry bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import mount_answers as ma  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.math import TGMatrix3, TGPoint3  # noqa: E402
from engine.core import step_memo  # noqa: E402
from tests.helpers import obj_members  # noqa: E402

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_native_weapon_geometry.py::"
    "test_phaser_bank_can_hit_is_the_recorded_answer":
        "test_native_weapon_geometry.py::"
        "test_phaser_bank_can_hit_matches_the_oracle",
    "test_native_weapon_geometry.py::"
    "test_calculate_rough_direction_is_the_recorded_direction":
        "test_native_weapon_geometry.py::"
        "test_calculate_rough_direction_matches_the_oracle",
    "test_native_weapon_geometry.py::"
    "test_phaser_can_engage_is_the_recorded_answer":
        "test_native_weapon_geometry.py::"
        "test_phaser_can_engage_matches_the_oracle",
})

SEED = 20261031
CASES = 2000
NAN = float("nan")

# ── The frozen oracle's answers, recorded (hygiene slice 2.5) ──────────────
# Each `_want("<name>")` is the deleted frozen oracle's answer to that call,
# recorded (92038ae6f, at 31ce25623): the next one this test's case of
# tests/fixtures/weapon_geometry_vectors.json.gz holds (tests/helpers/beam_vectors.py
# Wants); the C answer is held to it by the test's own assertion.

_WANTS = []

# ── fire control's frozen geometry twins, recorded (hygiene slice 2.6) ─────
# Each `_ref("<name>")` is the deleted frozen reference's answer
# (k1_reference.py) to that call, recorded (c70b36b90, at fa2dd0039): the
# next one this test's case of tests/fixtures/k1_reference_vectors.json.gz
# holds (a second Wants stream); the C answer is held to it by the test's
# own assertion.

_REFS = []

# ── the deleted Python mount, recorded (hygiene slice 2.9) ────────────────
# Each `ma.world(sub, ship)` / `ma.offset(target)` is the deleted
# subsystems.subsystem_world_position's / target_offset_world's answer: the
# next one this test's case of tests/fixtures/subsystem_mount_vectors.json.gz
# holds (a third stream: tests/helpers/mount_answers.py); the C answer is
# held to it by the test's own assertion, and a point a scene is built
# from is that same recorded answer.

@pytest.fixture(autouse=True)
def _oracle_answers(request):
    from tests.helpers import beam_vectors as bv
    _WANTS.append(bv.Wants("weapon_geometry"))
    _REFS.append(bv.Wants("k1_reference"))
    mounts = ma.answers(request)
    next(mounts)
    try:
        yield
    finally:
        from tests.helpers import contract_vectors as cv
        wants = _WANTS.pop()
        refs = _REFS.pop()
        # Each stream is closed only if the test passed (a failed test said
        # why: one report). Whatever any step raises, every step runs (the
        # mount stream's own close pops its entry off mount_answers._STACK
        # last) and the FIRST error is the one re-raised, so a later close
        # cannot mask an earlier one.
        errors, ok = [], []
        steps = (lambda: ok.append(cv.passed(request)),
                 lambda: ok and ok[0] and wants.close(),
                 lambda: ok and ok[0] and refs.close(),
                 lambda: next(mounts, None))    # the mount stream's own
        for step in steps:
            try:
                step()
            except BaseException as e:      # noqa: BLE001 - re-raised below
                errors.append(e)
        if errors:
            raise errors[0]


def _want(label, fn=None):
    return _WANTS[-1](label, fn)


def _ref(label, fn=None):
    return _REFS[-1](label, fn)


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _load_hardpoint(ship, name):
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _ship(name, hardpoint, at=(0.0, 0.0, 0.0)):
    ship = App.ShipClass_Create(name)
    _load_hardpoint(ship, hardpoint)
    ship.SetTranslateXYZ(*at)
    return ship


class World:
    pass


@pytest.fixture
def world():
    nc.configure({})
    assert nc._h.combat_live()
    w = World()
    w.set = App.SetClass_Create()
    App.g_kSetManager.AddSet(w.set, "native_geometry")
    w.other_set = App.SetClass_Create()
    App.g_kSetManager.AddSet(w.other_set, "native_geometry_other")
    w.galaxy = _ship("Galaxy1", "galaxy")
    w.vorcha = _ship("Vorcha1", "vorcha", at=(0.0, 400.0, 0.0))
    w.warbird = _ship("Warbird1", "warbird", at=(0.0, 600.0, 0.0))
    w.far = _ship("Warbird2", "warbird", at=(0.0, 900.0, 0.0))
    for ship in (w.galaxy, w.vorcha, w.warbird):
        w.set.AddObjectToSet(ship, ship.GetName())
    w.other_set.AddObjectToSet(w.far, w.far.GetName())
    w.setless = _ship("Setless1", "warbird")
    w.phasers = list(_sm.get(w.galaxy.GetPhaserSystem(), '_children'))
    w.tubes = list(_sm.get(w.galaxy.GetTorpedoSystem(), '_children'))
    w.tractors = list(_sm.get(w.galaxy.GetTractorBeamSystem(), '_children'))
    w.cannons = list(_sm.get(w.vorcha.GetPulseWeaponSystem(), '_children'))
    assert w.phasers and w.tubes and w.cannons
    try:
        yield w
    finally:
        App.g_kSetManager.DeleteSet("native_geometry")
        App.g_kSetManager.DeleteSet("native_geometry_other")


def _slot(obj):
    return handle_of(obj) if obj is not None else -1


def _hx(p):
    if p is None:
        return None
    if isinstance(p, TGPoint3):
        return (p.x.hex(), p.y.hex(), p.z.hex())
    return tuple(float(c).hex() for c in p)


def _rand_rot(rng):
    m = TGMatrix3()
    if rng.random() < 0.5:
        w, x, y, z = (rng.gauss(0, 1) for _ in range(4))
        n = math.sqrt(w * w + x * x + y * y + z * z)
        w, x, y, z = w / n, x / n, y / n, z / n
        m.set_from_tuple((
            1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
            2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
            2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))
    else:
        m.set_from_tuple([rng.uniform(-2.0, 2.0) for _ in range(9)])
    return m


def _place(rng, ship, spread=1500.0):
    ship.SetTranslateXYZ(*(rng.uniform(-spread, spread) for _ in range(3)))
    ship.SetMatrixRotation(_rand_rot(rng))


def _rand_vec(rng, scale=1.0):
    return TGPoint3(*(rng.uniform(-scale, scale) for _ in range(3)))


def _mount_random(rng, sub):
    _sm.put(sub, _position=_rand_vec(rng, 3.0))
    _sm.put(sub, _direction=_rand_vec(rng, 1.0))
    _sm.put(sub, _up=_rand_vec(rng, 1.0))
    _sm.put(sub, _right=_rand_vec(rng, 1.0))


def _leaves(w):
    return w.phasers + w.tubes + w.tractors


# ── Mount position and the native memo ───────────────────────────────────────

def test_mount_position_matches(world):
    w, rng = world, random.Random(SEED)
    leaves = _leaves(w)
    for _ in range(CASES):
        _place(rng, w.galaxy)
        _place(rng, w.warbird)
        sub = rng.choice(leaves)
        _mount_random(rng, sub)
        arg = rng.choice((None, w.galaxy, w.warbird))
        want = ma.world(sub, arg)
        got = _h.combat_test_subsystem_world_position(
            _slot(sub), _slot(arg), False)
        assert _hx(got) == _hx(want)


def test_mount_position_climbs_the_parent_chain(world):
    w, rng = world, random.Random(SEED + 1)
    for bank in w.phasers:
        _place(rng, w.galaxy)
        saved = _sm.get(bank, '_parent_ship')
        _sm.put(bank, _parent_ship=None)             # reached through the system
        try:
            want = ma.world(bank)
            got = _h.combat_test_subsystem_world_position(
                _slot(bank), -1, False)
            assert _hx(got) == _hx(want)
        finally:
            _sm.put(bank, _parent_ship=saved)
    # No ship at all: the origin.
    bank = w.phasers[0]
    saved_ship, saved_parent = _sm.get(bank, '_parent_ship'), _sm.get(bank, '_parent_subsystem')
    _sm.put(bank, _parent_ship=None)
    _sm.put(bank, _parent_subsystem=None)
    try:
        assert _hx(ma.world(bank)) == _hx((0.0, 0.0, 0.0))
        assert _hx(_h.combat_test_subsystem_world_position(
            _slot(bank), -1, False)) == _hx((0.0, 0.0, 0.0))
    finally:
        _tv = saved_ship, saved_parent; _sm.put(bank, _parent_ship=_tv[0]); _sm.put(bank, _parent_subsystem=_tv[1])


def test_mount_memo_matches_python_staleness(world):
    """Inside a step the answer is reused until forget(), moved ship or not,
    keyed (sub, ship arg); forget() (the step_memo hook) clears the native one."""
    w, rng = world, random.Random(SEED + 2)
    bank = w.phasers[0]
    _h.combat_memo_clear()
    assert _h.combat_test_mount_memo_size() == 0
    with step_memo.combat_step():
        for _ in range(200):
            _place(rng, w.galaxy)
            arg = rng.choice((None, w.galaxy))
            want = ma.world(bank, arg)
            got = _h.combat_test_subsystem_world_position(
                _slot(bank), _slot(arg), True)
            assert _hx(got) == _hx(want)
            if rng.random() < 0.2:
                step_memo.forget()
                assert _h.combat_test_mount_memo_size() == 0
        assert _h.combat_test_mount_memo_size() <= 2
    assert _h.combat_test_mount_memo_size() == 0


def test_memo_is_not_used_when_the_session_has_no_memo(world):
    w = world
    bank = w.phasers[0]
    w.galaxy.SetTranslateXYZ(1.0, 2.0, 3.0)
    _h.combat_test_subsystem_world_position(_slot(bank), -1, False)
    assert _h.combat_test_mount_memo_size() == 0
    first = _h.combat_test_subsystem_world_position(_slot(bank), -1, True)
    w.galaxy.SetTranslateXYZ(9.0, 9.0, 9.0)
    stale = _h.combat_test_subsystem_world_position(_slot(bank), -1, True)
    fresh = _h.combat_test_subsystem_world_position(_slot(bank), -1, False)
    assert stale == first and fresh != first
    _h.combat_memo_clear()


# ── Aim vectors ──────────────────────────────────────────────────────────────

def test_bank_aim_world_matches(world):
    w, rng = world, random.Random(SEED + 3)
    targets = (w.vorcha, w.warbird)
    for i in range(CASES):
        _place(rng, w.galaxy)
        bank = rng.choice(w.phasers)
        _mount_random(rng, bank)
        target = rng.choice(targets)
        _place(rng, target)
        mode = i % 8
        if mode == 1:            # coincident: the length <= 1e-6 fallback
            o = ma.world(bank)
            target.SetTranslateXYZ(o.x, o.y, o.z)
        elif mode == 2:          # a hair away, still under 1e-6
            o = ma.world(bank)
            target.SetTranslateXYZ(o.x + 5e-7, o.y, o.z)
        elif mode == 3:          # degenerate fallback AND zero rotation
            o = ma.world(bank)
            target.SetTranslateXYZ(o.x, o.y, o.z)
            z = TGMatrix3()
            z.set_from_tuple([0.0] * 9)
            w.galaxy.SetMatrixRotation(z)
            # (the mount moved with the rotation: re-coincide)
            o = ma.world(bank)
            target.SetTranslateXYZ(o.x, o.y, o.z)
        elif mode == 4:
            target.SetTranslateXYZ(NAN, 1.0, 2.0)
        want = _want("_resolve_bank_aim_world")
        got = _h.combat_test_resolve_bank_aim_world(
            _slot(bank), _slot(target), False)
        assert _hx(got) == _hx(want), mode
        # The ship-centre form, with and without a target.
        assert _hx(_h.combat_test_resolve_aim_world(
            _slot(w.galaxy), _slot(target))) == _hx(
                _want("_resolve_aim_world"))
        assert _hx(_h.combat_test_resolve_aim_world(
            _slot(w.galaxy), -1)) == _hx(_want("_resolve_aim_world"))
    assert _hx(_h.combat_test_resolve_aim_world(-1, -1)) == _hx(
        _want("_resolve_aim_world"))


def test_bank_aim_world_none_arguments(world):
    w = world
    bank = w.phasers[0]
    assert _hx(_h.combat_test_resolve_bank_aim_world(-1, _slot(w.warbird),
                                                     False)) == _hx(
        _want("_resolve_bank_aim_world"))
    assert _hx(_h.combat_test_resolve_bank_aim_world(_slot(bank), -1,
                                                     False)) == _hx(
        _want("_resolve_bank_aim_world"))


def test_emitter_forward_world_matches(world):
    w, rng = world, random.Random(SEED + 4)
    emitters = w.tubes + w.cannons
    for _ in range(CASES):
        _place(rng, w.galaxy)
        em = rng.choice(emitters)
        _mount_random(rng, em)
        ship = rng.choice((w.galaxy, None))
        assert _hx(_h.combat_test_emitter_forward_world(
            _slot(em), _slot(ship))) == _hx(_ref("_emitter_forward_world"))


# ── Arc gate ─────────────────────────────────────────────────────────────────

def _aim(rng, i):
    if i % 17 == 0:
        return TGPoint3(rng.uniform(-1, 1), rng.uniform(-1, 1), NAN)
    if i % 19 == 0:
        return TGPoint3(0.0, 0.0, 0.0)
    v = _rand_vec(rng, 1.0)
    if i % 2:
        n = max(v.Length(), 1e-3)
        v = TGPoint3(v.x / n, v.y / n, v.z / n)
    return v


def test_emitter_in_arc_matches(world):
    w, rng = world, random.Random(SEED + 5)
    emitters = w.phasers + w.tubes + w.tractors
    seen = {True: 0, False: 0}
    for i in range(CASES):
        _place(rng, w.galaxy)
        em = rng.choice(emitters)
        _mount_random(rng, em)
        _sm.put(em, _arc_set=bool(rng.getrandbits(1)))
        a = rng.uniform(-3.2, 3.2)
        b = rng.uniform(-3.2, 3.2)
        c = rng.uniform(-1.7, 1.7)
        d = rng.uniform(-1.7, 1.7)
        if i % 3 == 0:                       # authored larger-first (reversed)
            a, b = max(a, b), min(a, b)
            c, d = max(c, d), min(c, d)
        if i % 11 == 0:
            a, b = -math.pi, math.pi
            c, d = -math.pi / 2, math.pi / 2
        _tv = a, b; _sm.put(em, _arc_width_lo=_tv[0]); _sm.put(em, _arc_width_hi=_tv[1])
        _tv = c, d; _sm.put(em, _arc_height_lo=_tv[0]); _sm.put(em, _arc_height_hi=_tv[1])
        ship = w.galaxy if i % 13 else None
        aim = _aim(rng, i)
        want = _want("_emitter_in_arc")
        got = _h.combat_test_emitter_in_arc(
            _slot(em), _slot(ship), (aim.x, aim.y, aim.z))
        assert got is want, (i, _sm.get(em, '_arc_set'))
        # The SDK methods' C front-end (weapons_native.cc geom): the same
        # implementation from the emitter's record and GetWorldRotation.
        assert ws._emitter_in_arc(em, ship, aim) is want, i
        if ship is not None:
            got_dir = _hx(ws._emitter_world_direction(em, ship))
            assert got_dir == _hx(_want("_emitter_world_direction")), i
        seen[want] += 1
    assert seen[True] > 100 and seen[False] > 100


def test_emitter_in_arc_nan_up_dot_reads_pitch_half_pi(world):
    """min(1.0, NaN) is 1.0: pitch = asin(1.0), so a NaN up_dot passes any
    pitch band containing pi/2 and nothing else."""
    w = world
    em = w.phasers[0]
    w.galaxy.SetMatrixRotation(TGMatrix3())
    _sm.put(em, _arc_set=True)
    _sm.put(em, _direction=TGPoint3(0.0, 1.0, 0.0))
    _sm.put(em, _up=TGPoint3(0.0, 0.0, NAN))
    _tv = -math.pi, math.pi; _sm.put(em, _arc_width_lo=_tv[0]); _sm.put(em, _arc_width_hi=_tv[1])
    for lo, hi in ((0.0, math.pi / 2), (0.0, 1.0), (math.pi, 0.0)):
        _tv = lo, hi; _sm.put(em, _arc_height_lo=_tv[0]); _sm.put(em, _arc_height_hi=_tv[1])
        want = _want("_emitter_in_arc")
        got = _h.combat_test_emitter_in_arc(
            _slot(em), _slot(w.galaxy), (0.0, 1.0, 0.0))
        assert got is want


def test_emitter_in_arc_pitch_at_the_pole(world):
    """An aim straight along the emitter's up axis (up_dot exactly 1.0, so
    pitch is pi/2) against a pitch band that holds pi/2 but not asin(0.999):
    in the arc only while the clamp is max(-1.0, min(1.0, up_dot)) (a
    narrower clamp reads a lower pitch and fails the band)."""
    w = world
    em = w.phasers[0]
    w.galaxy.SetMatrixRotation(TGMatrix3())
    _sm.put(em, _arc_set=True)
    _sm.put(em, _direction=TGPoint3(0.0, 1.0, 0.0))
    _sm.put(em, _up=TGPoint3(0.0, 0.0, 1.0))
    _sm.put(em, _arc_width_lo=-math.pi)
    _sm.put(em, _arc_width_hi=math.pi)
    _sm.put(em, _arc_height_lo=1.55)
    _sm.put(em, _arc_height_hi=1.6)
    want = _want("_emitter_in_arc")
    got = _h.combat_test_emitter_in_arc(
        _slot(em), _slot(w.galaxy), (0.0, 0.0, 1.0))
    assert want is True and got is want


# ── Torpedo aim point and cone ───────────────────────────────────────────────

def test_torpedo_cone_matches(world):
    w, rng = world, random.Random(SEED + 6)
    seen = {True: 0, False: 0}
    for i in range(CASES):
        _place(rng, w.galaxy)
        tube = rng.choice(w.tubes)
        _mount_random(rng, tube)
        ship = w.galaxy if i % 9 else None
        mount = ma.world(tube)
        if i % 5 == 0:                       # aim inside or near the cone
            d = _sm.get(tube, '_direction')
            r = _sm.get(tube, '_right')
            k = rng.uniform(0.0, 1.0)
            aim = TGPoint3(mount.x + 10 * (d.x + k * r.x),
                           mount.y + 10 * (d.y + k * r.y),
                           mount.z + 10 * (d.z + k * r.z))
        elif i % 23 == 0:
            aim = TGPoint3(mount.x, mount.y, mount.z)   # Length < 1e-6
        elif i % 29 == 0:
            aim = TGPoint3(NAN, 0.0, 1.0)
        else:
            aim = _rand_vec(rng, 800.0)
        want = _ref("_in_torpedo_cone")
        got = _h.combat_test_in_torpedo_cone(
            _slot(tube), _slot(ship), (aim.x, aim.y, aim.z), False)
        assert got is want, i
        seen[want] += 1
    assert seen[True] > 50 and seen[False] > 50


def test_torpedo_cone_boundary_at_exactly_the_literal(world):
    w = world
    tube = w.tubes[0]
    w.galaxy.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.galaxy.SetMatrixRotation(TGMatrix3())
    _sm.put(tube, _position=TGPoint3(0.0, 0.0, 0.0))
    _sm.put(tube, _direction=TGPoint3(0.0, 1.0, 0.0))
    _sm.put(tube, _right=TGPoint3(1.0, 0.0, 0.0))
    c = ws._TORPEDO_CONE_HALF_ANGLE
    x = math.tan(c)
    outcomes = {"yaw": set(), "pitch": set()}
    for axis in ("yaw", "pitch"):         # right is +x, up = dir x right = -z
        for step in range(-6, 7):
            xx = x
            for _ in range(abs(step)):
                xx = math.nextafter(xx, math.inf if step > 0 else -math.inf)
            aim = TGPoint3(xx, 1.0, 0.0) if axis == "yaw" else TGPoint3(
                0.0, 1.0, xx)
            want = _ref("_in_torpedo_cone")
            got = _h.combat_test_in_torpedo_cone(
                _slot(tube), _slot(w.galaxy), (aim.x, aim.y, aim.z), False)
            assert got is want, (axis, step)
            outcomes[axis].add(want)
    # each scan crosses its boundary, and one point sits exactly ON it
    assert outcomes == {"yaw": {True, False}, "pitch": {True, False}}


def test_torpedo_aim_point_matches(world):
    w, rng = world, random.Random(SEED + 7)
    for i in range(CASES):
        _place(rng, w.galaxy)
        _place(rng, w.warbird)
        w.warbird.SetScale(rng.choice((1.0, 3.0, rng.uniform(0.2, 5.0))))
        tube = rng.choice(w.tubes + w.cannons)
        if i % 4 == 0:
            _sm.put(tube, _target_offset=None)
        elif i % 4 == 1:                    # a subsystem mount of the target
            hull = rng.choice(list(_sm.get(w.warbird.GetPhaserSystem(), '_children')))
            _sm.put(tube, _target_offset=hull.GetPosition())
        else:
            _sm.put(tube, _target_offset=_rand_vec(rng, 4.0))
        target = w.warbird if i % 31 else None
        if i % 37 == 0:
            w.warbird.SetDead()
        else:
            obj_members.put(w.warbird, _dead=False)
        want = _ref("_resolve_torpedo_aim_point")
        got = _h.combat_test_resolve_torpedo_aim_point(
            _slot(tube), _slot(target))
        assert _hx(got) == _hx(want), i


def test_target_offset_world_matches(world):
    w, rng = world, random.Random(SEED + 8)
    for i in range(CASES):
        _place(rng, w.warbird)
        w.warbird.SetScale(rng.choice((1.0, 3.0, rng.uniform(0.0, 6.0))))
        if i % 3 == 0:
            sub = rng.choice(list(_sm.get(w.warbird.GetPhaserSystem(), '_children')))
            offset = sub.GetPosition()
        else:
            offset = _rand_vec(rng, 5.0)
        want = ma.offset(w.warbird)
        got = _h.combat_test_target_offset_world(
            _slot(w.warbird), (offset.x, offset.y, offset.z))
        assert _hx(got) == _hx(want)


# ── Pulse lead solve ─────────────────────────────────────────────────────────

def _fake_mod(speed, lifetime):
    return types.SimpleNamespace(GetLaunchSpeed=lambda: speed,
                                 GetLifetime=lambda: lifetime)


def _launch(cannon, ok, speed=0.0, lifetime=0.0):
    """The cannon's launch params (module_ok, launch_speed, lifetime)
    through the launch cache's own push (launch_cache.h push_pulse), its SDK
    resolve (weapon_subsystems._resolve_pulse_module, read by name)
    answering with them: T20 slice 20-G5b deleted the generic combat_set_i /
    combat_set_f writes these tests made."""
    real = ws._resolve_pulse_module
    mod = _fake_mod(speed, lifetime) if ok else None
    ws._resolve_pulse_module = lambda script: (mod, (ok, speed, lifetime))
    try:
        _h.launch_cache_clear()
        _h.launch_push_pulse(cannon)
    finally:
        ws._resolve_pulse_module = real
        _h.launch_cache_clear()
    d = _h.combat_dump(_slot(cannon))
    assert (d["module_ok"], float(d["launch_speed"]).hex(),
            float(d["lifetime"]).hex()) == (
        ok, float(speed).hex(), float(lifetime).hex())


def test_pulse_launch_matches(world):
    w, rng = world, random.Random(SEED + 9)
    outcomes = {"none": 0, "dir": 0}
    for i in range(CASES):
        _place(rng, w.vorcha, spread=300.0)
        _place(rng, w.warbird, spread=300.0)
        w.vorcha.SetVelocity(_rand_vec(rng, 6.0))
        w.warbird.SetVelocity(_rand_vec(rng, 6.0 if i % 5 else 60.0))
        w.warbird.SetScale(rng.choice((1.0, 3.0)))
        cannon = rng.choice(w.cannons)
        _mount_random(rng, cannon)
        if i % 3 == 0:
            _sm.put(cannon, _target_offset=_rand_vec(rng, 2.0))
        else:
            _sm.put(cannon, _target_offset=None)
        speed = rng.choice((0.0, -1.0, rng.uniform(0.5, 30.0), 3.0))
        lifetime = rng.choice((8.0, rng.uniform(0.01, 20.0), 100.0))
        _launch(cannon, 1, speed, lifetime)
        if i % 41 == 0:                      # target on the muzzle: dist < 1e-6
            m = ma.world(cannon)
            w.warbird.SetTranslateXYZ(m.x, m.y, m.z)
            _sm.put(cannon, _target_offset=None)
        want = _ref("_solve_pulse_launch_direction")
        got = _h.combat_test_solve_pulse_launch_direction(
            _slot(cannon), _slot(w.vorcha), _slot(w.warbird), False)
        assert _hx(got) == _hx(want), i
        outcomes["none" if want is None else "dir"] += 1
    assert outcomes["none"] > 100 and outcomes["dir"] > 100


def test_pulse_launch_edges(world):
    """v_eff <= 0, t > lifetime and the 30 x v_eff range gate, each pinned."""
    w = world
    cannon = w.cannons[0]
    w.vorcha.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.vorcha.SetMatrixRotation(TGMatrix3())
    w.vorcha.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    _sm.put(cannon, _position=TGPoint3(0.0, 0.0, 0.0))
    _sm.put(cannon, _target_offset=None)
    w.warbird.SetScale(1.0)
    w.warbird.SetTranslateXYZ(0.0, 100.0, 0.0)
    cases = (
        # (speed, lifetime, target velocity y): v_eff <= 0
        (5.0, 8.0, 5.0),
        (5.0, 8.0, 9.0),
        # t > lifetime: dist 100 / v_eff 5 = 20 s
        (5.0, 8.0, 0.0),
        (5.0, 20.0, 0.0),
        (5.0, 20.5, 0.0),
        # the 30 x v_eff gate: an APPROACHING target (vy -9) the lead pulls in
        (5.0, 1000.0, -9.0),
        (5.0, 1000.0, 4.5),
        (5.0, 1000.0, 4.99),
    )
    kinds = set()
    for speed, lifetime, vy in cases:
        w.warbird.SetVelocity(TGPoint3(0.0, vy, 0.0))
        _launch(cannon, 1, speed, lifetime)
        want = _ref("_solve_pulse_launch_direction")
        got = _h.combat_test_solve_pulse_launch_direction(
            _slot(cannon), _slot(w.vorcha), _slot(w.warbird), False)
        assert _hx(got) == _hx(want), (speed, lifetime, vy)
        kinds.add(want is None)
    assert kinds == {True, False}


def test_pulse_launch_without_a_resolved_module_falls_back(world):
    w = world
    cannon = w.cannons[0]
    _launch(cannon, 0)
    with pytest.raises(ValueError):
        _h.combat_test_solve_pulse_launch_direction(
            _slot(cannon), _slot(w.vorcha), _slot(w.warbird), False)


def test_pulse_launch_no_target_is_none(world):
    w = world
    cannon = w.cannons[0]
    _launch(cannon, 1)
    assert _h.combat_test_solve_pulse_launch_direction(
        _slot(cannon), _slot(w.vorcha), -1, False) is None


# ── Range gate ───────────────────────────────────────────────────────────────

def test_range_gate_matches(world):
    w, rng = world, random.Random(SEED + 10)
    seen = {True: 0, False: 0}
    others = (w.warbird, w.vorcha, w.far, w.setless, None)
    for i in range(CASES):
        _place(rng, w.galaxy, spread=800.0)
        ship = w.galaxy if i % 43 else None
        target = rng.choice(others)
        if target is not None:
            _place(rng, target, spread=800.0)
        limit = 700.0 if i % 2 else 120.0
        if i % 7 == 0 and target is not None and ship is not None:
            # exactly on the boundary along one axis
            p = w.galaxy.GetWorldLocation()
            target.SetTranslateXYZ(p.x + limit, p.y, p.z)
        if i % 53 == 0 and target is not None:
            target.SetTranslateXYZ(NAN, 0.0, 0.0)
        want = _want("_target_within_range_gu")
        got = _h.combat_test_target_within_range_gu(
            _slot(ship), _slot(target), limit)
        assert got is want, i
        assert ws._target_within_range_gu(ship, target, limit) is want, i
        seen[want] += 1
    assert seen[True] > 50 and seen[False] > 50


def test_range_gate_cross_set_and_setless(world):
    w = world
    w.galaxy.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.far.SetTranslateXYZ(0.0, 1.0, 0.0)      # close, but in another set
    assert _want("_target_within_range_gu") is False
    assert ws._target_within_range_gu(w.galaxy, w.far, 700.0) is False
    assert w.galaxy.GetPhaserSystem()._can_engage(w.galaxy, w.far) is False
    assert _h.combat_test_target_within_range_gu(
        _slot(w.galaxy), _slot(w.far), 700.0) is False
    w.setless.SetTranslateXYZ(0.0, 1.0, 0.0)
    assert _h.combat_test_target_within_range_gu(
        _slot(w.setless), _slot(w.setless), 700.0) is False
    assert _h.combat_test_target_within_range_gu(
        _slot(w.setless), _slot(w.galaxy), 700.0) is False


# ── Posed ships fall back ────────────────────────────────────────────────────

def test_posed_ship_throws(world):
    w = world
    from engine.appc import articulation, part_pose
    bank = w.phasers[0]
    # Off identity: at identity a posed ship answers natively (Task 6b).
    hinge = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
    articulation.force_part_pose(w.galaxy, "TestPart", hinge)
    articulation.force_part_pose(w.warbird, "TestPart", hinge)
    try:
        with pytest.raises(ValueError):
            _h.combat_test_subsystem_world_position(_slot(bank), -1, False)
        with pytest.raises(ValueError):
            _h.combat_test_subsystem_world_position(
                _slot(w.phasers[1]), _slot(w.galaxy), True)
        # An offset no mount claims on a posed target is a plain body
        # point, not a throw (fire control native only, M5).
        want = ma.offset(w.warbird)
        got = _h.combat_test_target_offset_world(_slot(w.warbird),
                                                 (1.0, 2.0, 3.0))
        assert _hx(got) == _hx(want)
        with pytest.raises(ValueError):
            _h.combat_test_resolve_bank_aim_world(
                _slot(bank), _slot(w.vorcha), False)
        with pytest.raises(ValueError):
            _h.combat_test_in_torpedo_cone(
                _slot(w.tubes[0]), _slot(w.galaxy), (1.0, 2.0, 3.0), False)
        # A throw leaves nothing in the memo.
        assert _h.combat_test_mount_memo_size() == 0
    finally:
        articulation.force_pose(w.galaxy, None)
        articulation.force_pose(w.warbird, None)
    # Unposed again: it answers.
    _h.combat_test_subsystem_world_position(_slot(bank), -1, False)


def test_stale_handle_throws(world):
    w = world
    with pytest.raises(ValueError):
        _h.combat_test_subsystem_world_position(
            _slot(w.galaxy), -1, False)      # an Object, not a Subsystem
    with pytest.raises(ValueError):
        _h.combat_test_target_within_range_gu(
            _slot(w.phasers[0]), _slot(w.warbird), 700.0)


def test_weapon_constants_are_pushed_from_python(world):
    g = _h.combat_dump_globals()
    assert float(g["TORPEDO_CONE_HALF_ANGLE"]).hex() == float(
        ws._TORPEDO_CONE_HALF_ANGLE).hex()
    assert float(g["PULSE_RANGE_GATE_SECONDS"]).hex() == float(
        ws._PULSE_RANGE_GATE_SECONDS).hex()


# ── Added in fix round 1: mutation-killing cases ─────────────────────────────

def test_pulse_launch_with_no_ship_uses_zero_velocity(world):
    w, rng = world, random.Random(SEED + 11)
    cannon = w.cannons[0]
    _launch(cannon, 1, 7.0, 50.0)
    got_dirs = 0
    for _ in range(200):
        _place(rng, w.vorcha, spread=100.0)
        _place(rng, w.warbird, spread=100.0)
        w.vorcha.SetVelocity(_rand_vec(rng, 6.0))     # must be ignored
        w.warbird.SetVelocity(_rand_vec(rng, 3.0))
        _sm.put(cannon, _target_offset=None)
        want = _ref("_solve_pulse_launch_direction")
        got = _h.combat_test_solve_pulse_launch_direction(
            _slot(cannon), -1, _slot(w.warbird), False)
        assert _hx(got) == _hx(want)
        got_dirs += want is not None
    assert got_dirs > 50


def test_pulse_launch_n_below_epsilon_is_none(world):
    """The predicted intercept lands on the muzzle: n < 1e-6 (dist is large,
    so the earlier dist < 1e-6 gate does not fire)."""
    w = world
    cannon = w.cannons[0]
    w.vorcha.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.vorcha.SetMatrixRotation(TGMatrix3())
    w.vorcha.SetVelocity(TGPoint3(0.0, 0.0, 0.0))
    _sm.put(cannon, _position=TGPoint3(0.0, 0.0, 0.0))
    _sm.put(cannon, _target_offset=None)
    w.warbird.SetScale(1.0)
    w.warbird.SetTranslateXYZ(0.0, 10.0, 0.0)
    # speed 0, target velocity -10 along y: v_eff = 10, t = 1, pred.y =
    # 10 + (-10)(1) = 0 exactly: the muzzle itself.
    kinds = set()
    for speed, vy in ((0.0, -10.0), (0.0, -20.0), (5.0, -10.0), (10.0, -1.0)):
        w.warbird.SetVelocity(TGPoint3(0.0, vy, 0.0))
        _launch(cannon, 1, speed, 100.0)
        want = _ref("_solve_pulse_launch_direction")
        got = _h.combat_test_solve_pulse_launch_direction(
            _slot(cannon), _slot(w.vorcha), _slot(w.warbird), False)
        assert _hx(got) == _hx(want), (speed, vy)
        kinds.add(want is None)
    assert True in kinds and False in kinds


def test_bank_aim_world_with_memo_matches(world):
    w, rng = world, random.Random(SEED + 12)
    _h.combat_memo_clear()
    with step_memo.combat_step():
        for i in range(300):
            _place(rng, w.galaxy)
            _place(rng, w.warbird)
            bank = rng.choice(w.phasers)
            want = _want("_resolve_bank_aim_world")
            got = _h.combat_test_resolve_bank_aim_world(
                _slot(bank), _slot(w.warbird), True)
            assert _hx(got) == _hx(want), i
            if i % 7 == 0:
                step_memo.forget()
    assert _h.combat_test_mount_memo_size() == 0


# ── The SDK methods' C front-ends (C runtime phase 2 Task 11 fix round 1) ──
# CalculateRoughDirection, PhaserBank.CanHit and PhaserSystem._can_engage
# compute through weapon_geometry.h's one implementation (the kernels'),
# reading the emitter's record and GetWorldRotation / GetWorldLocation as
# the deleted Python helpers did: each against the frozen oracle's
# recorded answers.

def test_calculate_rough_direction_is_the_recorded_direction(world):
    w, rng = world, random.Random(SEED + 41)
    for i in range(200):
        _place(rng, w.galaxy)
        em = rng.choice(w.phasers + w.tubes + w.tractors)
        _mount_random(rng, em)
        want = _hx(_want("_emitter_world_direction"))
        assert _hx(em.CalculateRoughDirection()) == want, i


def test_phaser_bank_can_hit_is_the_recorded_answer(world):
    """CanHit(point): in the bank's arc (the oracle's _emitter_in_arc of the
    unit aim from the bank's world mount) and within its max damage
    distance."""
    w, rng = world, random.Random(SEED + 43)
    seen = {0: 0, 1: 0}
    for i in range(300):
        _place(rng, w.galaxy)
        bank = rng.choice(w.phasers)
        o = ma.world(bank, w.galaxy)
        reach = 1.2 * (bank.GetProperty().GetMaxDamageDistance() or 100.0)
        if i % 2:
            # Along the bank's world direction, jittered: in its arc often.
            f = _want("_emitter_world_direction")
            k = rng.uniform(0.05, 1.2) * reach
            j = 0.3 * k
            p = TGPoint3(o.x + f.x * k + rng.uniform(-j, j),
                         o.y + f.y * k + rng.uniform(-j, j),
                         o.z + f.z * k + rng.uniform(-j, j))
        else:
            p = TGPoint3(o.x + rng.uniform(-reach, reach),
                         o.y + rng.uniform(-reach, reach),
                         o.z + rng.uniform(-reach, reach))
        d = TGPoint3(p.x - o.x, p.y - o.y, p.z - o.z)
        dist = math.sqrt(d.x * d.x + d.y * d.y + d.z * d.z)
        rng_max = bank.GetProperty().GetMaxDamageDistance()
        want = int(dist > 0.0 and not (rng_max > 0.0 and dist > rng_max)
                   and _want("_emitter_in_arc"))
        got = bank.CanHit(p)
        assert got == want, i
        seen[got] += 1
    assert seen[0] > 20 and seen[1] > 20


def test_phaser_can_engage_is_the_recorded_answer(world):
    w, rng = world, random.Random(SEED + 47)
    ph = w.galaxy.GetPhaserSystem()
    seen = {True: 0, False: 0}
    for i in range(200):
        target = rng.choice((w.vorcha, w.warbird, w.far, w.setless, None))
        if target is not None:
            _place(rng, target, spread=800.0)
        want = _want("_target_within_range_gu")
        assert ph._can_engage(w.galaxy, target) is want, i
        seen[want] += 1
    assert seen[True] > 20 and seen[False] > 20


def test_a_patched_range_helper_reaches_python_callers_only(world,
                                                           monkeypatch):
    """Option A: a patch of weapon_subsystems._target_within_range_gu is
    seen by a Python caller of the name, never by the C `_can_engage`."""
    w = world
    w.galaxy.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.vorcha.SetTranslateXYZ(0.0, 100.0, 0.0)
    calls = []
    monkeypatch.setattr(ws, "_target_within_range_gu",
                        lambda *a: calls.append(a) or False)
    assert ws._target_within_range_gu(w.galaxy, w.vorcha, 700.0) is False
    assert w.galaxy.GetPhaserSystem()._can_engage(w.galaxy, w.vorcha) is True
    assert len(calls) == 1


# ── THE MOUNT (C runtime phase 2 Task 11 fix round 2; T20 slice 20-Xb X-1b) ─
# PhaserBank.CanHit and ShipSubsystem.GetWorldLocation take their mount from
# THE MOUNT (weapons_native.h): weapon_geometry.h's subsystem_world_position
# (the kernels' twin) for a bank with a row, else THE PORT, the deleted
# subsystems.subsystem_world_position statement for statement in C (a
# row-less bank or ship, a posed ship whose part slot is not current, the
# published-pose READ WINDOW open: ruling T11-R4, the live store). No Python
# function answers it; test_mount_fallbacks() counts the path each answer
# took. The deleted Python's answers are recorded (mount_answers).
# Stock code never calls CanHit inside the window: its one SDK caller,
# ConditionInPhaserFiringArc.PeriodicCheck, is a timer process.

def _paths():
    d = dict(_h.test_mount_fallbacks())
    # A reason never counted is no key: nonzero entries only (final review
    # m4; 20-M review m-1).
    assert 0 not in d.values(), d
    return d


def _grew(before, after):
    return {k: after.get(k, 0) - before.get(k, 0) for k in after
            if after.get(k, 0) != before.get(k, 0)}


def _can_hit_want(bank, ship, o, p):
    """The deleted Python CanHit over the mount `o`."""
    d = TGPoint3(p.x - o.x, p.y - o.y, p.z - o.z)
    dist = math.sqrt(d.x * d.x + d.y * d.y + d.z * d.z)
    rng_max = bank.GetProperty().GetMaxDamageDistance()
    return int(dist > 0.0 and not (rng_max > 0.0 and dist > rng_max)
               and _want("_emitter_in_arc"))


def _ahead(rng, bank, ship, o, frac):
    """A point `frac` of the bank's reach along its world direction from
    `o`, jittered by `rng` (None: exact)."""
    f = _want("_emitter_world_direction")
    k = frac * bank.GetProperty().GetMaxDamageDistance()
    j = 0.0 if rng is None else 0.3 * k
    jit = (lambda: rng.uniform(-j, j)) if rng is not None else (lambda: 0.0)
    return TGPoint3(o.x + f.x * k + jit(), o.y + f.y * k + jit(),
                    o.z + f.z * k + jit())


def test_can_hit_takes_its_mount_from_the_c_twin(world):
    """CanHit on a rowed bank asks the twin: every mount it took is the
    twin's ("native"), bit for bit the oracle's."""
    w, rng = world, random.Random(SEED + 53)
    seen = {0: 0, 1: 0}
    before = _paths()
    for i in range(200):
        _place(rng, w.galaxy)
        bank = rng.choice(w.phasers)
        o = ma.world(bank, w.galaxy)
        p = _ahead(rng, bank, w.galaxy, o, rng.uniform(0.05, 1.3))
        want = _can_hit_want(bank, w.galaxy, o, p)
        assert bank.CanHit(p) == want, i
        seen[want] += 1
    assert _grew(before, _paths()) == {"native": 200}
    assert seen[0] > 20 and seen[1] > 20


def test_can_hit_inside_a_step_uses_the_native_memo(world):
    """Inside step_memo.combat_step() the twin's mount memo answers, keyed
    (bank, ship) as Python's `_mounts` was; forget() empties it; outside a
    step nothing is memoised."""
    w, rng = world, random.Random(SEED + 59)
    bank = w.phasers[0]
    _h.combat_memo_clear()
    with step_memo.combat_step():
        for i in range(100):
            _place(rng, w.galaxy)
            o = ma.world(bank, w.galaxy)   # its own memo
            p = _ahead(rng, bank, w.galaxy, o, rng.uniform(0.05, 1.3))
            assert bank.CanHit(p) == _can_hit_want(bank, w.galaxy, o, p), i
            assert _h.combat_test_mount_memo_size() == 1
            if i % 5 == 4:
                step_memo.forget()
                assert _h.combat_test_mount_memo_size() == 0
    assert _h.combat_test_mount_memo_size() == 0
    bank.CanHit(TGPoint3(1.0, 2.0, 3.0))
    assert _h.combat_test_mount_memo_size() == 0


def test_can_hit_on_a_posed_ship_takes_the_port(world):
    """A posed ship whose part slot is not current: the twin refuses
    (PartStale) and THE PORT answers, the oracle's mount."""
    w, rng = world, random.Random(SEED + 61)
    from engine.appc import articulation, part_pose
    hinge = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
    articulation.force_part_pose(w.galaxy, "TestPart", hinge)
    try:
        bank = w.phasers[0]
        with pytest.raises(ValueError):
            _h.combat_test_subsystem_world_position(
                _slot(bank), _slot(w.galaxy), False)
        before = _paths()
        for i in range(20):
            o = ma.world(bank, w.galaxy)
            p = _ahead(rng, bank, w.galaxy, o, rng.uniform(0.05, 1.3))
            assert bank.CanHit(p) == _can_hit_want(bank, w.galaxy, o, p), i
        assert _grew(before, _paths()) == {"stale_slot": 20}
    finally:
        articulation.force_pose(w.galaxy, None)


def test_can_hit_inside_the_read_window_reads_the_live_pose(world):
    """Ruling T11-R4: inside the published-pose read window the twin would
    read the PUBLISHED pose; the SDK's CanHit read the live store. A ship
    moved after the publish: CanHit answers from where it is now (THE
    PORT, the live getters)."""
    w = world
    bank = w.phasers[0]
    w.galaxy.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.galaxy.SetMatrixRotation(TGMatrix3())
    assert bank.GetProperty().GetMaxDamageDistance() > 0.0
    _h.combat_motion_publish([_slot(w.galaxy)], 1)
    try:
        assert _h.combat_motion_published_open()
        w.galaxy.SetTranslateXYZ(0.0, 5000.0, 0.0)   # live != published
        o = ma.world(bank, w.galaxy)
        p = _ahead(None, bank, w.galaxy, o, 0.5)
        assert _can_hit_want(bank, w.galaxy, o, p) == 1
        # The twin, asked alone, reads the published pose: out of range.
        t = _h.combat_test_subsystem_world_position(
            _slot(bank), _slot(w.galaxy), False)
        assert _can_hit_want(bank, w.galaxy, TGPoint3(*t), p) == 0
        before = _paths()
        assert bank.CanHit(p) == 1
        assert _grew(before, _paths()) == {"window": 1}
    finally:
        _h.combat_motion_published_close()
    assert bank.CanHit(p) == 1        # closed: the twin reads the live store


def test_can_hit_on_a_rowless_bank_takes_the_port(world):
    """A bank with no row (row-less via forget_rows, 3e Task 6): THE PORT
    answers; the answer is the oracle's."""
    from tests.helpers.rowless import forget_row
    w, rng = world, random.Random(SEED + 67)
    bank = w.phasers[0]
    forget_row(bank)
    assert _h.handle_of(bank) is None
    before = _paths()
    for i in range(20):
        _place(rng, w.galaxy)
        o = ma.world(bank, w.galaxy)
        p = _ahead(rng, bank, w.galaxy, o, rng.uniform(0.05, 1.3))
        assert bank.CanHit(p) == _can_hit_want(bank, w.galaxy, o, p), i
    assert _grew(before, _paths()) == {"rowless_sub": 20}


def test_the_mount_on_an_explicit_rowless_ship_takes_the_port(world):
    """A rowed bank asked on an explicit ship with no row (row-less via
    forget_rows): THE PORT answers, the oracle's mount, counted
    "rowless_ship", never "rowless_sub" (20-M M4; 20-Xb review Y m-3)."""
    from tests.helpers.rowless import forget_row
    w, rng = world, random.Random(SEED + 83)
    bank = w.phasers[0]
    _place(rng, w.galaxy)
    forget_row(w.galaxy)
    assert _h.handle_of(w.galaxy) is None
    assert _h.handle_of(bank) is not None
    before = _paths()
    got = _h.subsystem_world_position(bank, w.galaxy)
    assert _grew(before, _paths()) == {"rowless_ship": 1}
    want = ma.world(bank, w.galaxy)
    assert (got.x.hex(), got.y.hex(), got.z.hex()) == (
        want.x.hex(), want.y.hex(), want.z.hex())


def _port_in_the_window(sub, ship):
    """THE PORT's mount of (sub, ship): asked inside the published-pose
    read window, where the twin never answers (counted "window")."""
    _h.combat_motion_publish([_slot(ship)] if ship is not None else [], 1)
    try:
        before = _paths()
        got = _h.subsystem_world_position(sub, ship)
        assert _grew(before, _paths()) == {"window": 1}
    finally:
        _h.combat_motion_published_close()
    return got


def test_the_mount_on_another_posed_ship_takes_the_port_stale_owner(world):
    """A rowed bank asked on an explicit posed ship that is not its own:
    the twin's slot-owner check refuses (PartStale), counted "stale_owner",
    never "stale_slot", and THE PORT answers, as it does inside the read
    window (hygiene 5.1; 20-M review m-2)."""
    from engine.appc import articulation, part_pose
    w, rng = world, random.Random(SEED + 89)
    bank = w.phasers[0]
    _place(rng, w.galaxy)
    _place(rng, w.vorcha)
    hinge = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
    articulation.force_part_pose(w.vorcha, "TestPart", hinge)
    try:
        before = _paths()
        got = _h.subsystem_world_position(bank, w.vorcha)
        assert _grew(before, _paths()) == {"stale_owner": 1}
        assert _hexes(got) == _hexes(_port_in_the_window(bank, w.vorcha))
    finally:
        articulation.force_pose(w.vorcha, None)


def test_the_mount_of_a_bank_whose_ship_lost_its_row_takes_the_port_invalid(
        world):
    """THE MOUNT asked with no ship (the binding's None, the bank's
    _emitter_world_position) climbs to the bank's own ship; that ship
    row-less (via forget_rows, 3e Task 6), the twin's climb refuses
    (std::invalid_argument, no PartStale), counted "invalid", and THE PORT
    answers, as it does inside the read window (hygiene 5.1; 20-M review
    m-2)."""
    from tests.helpers.rowless import forget_row
    w, rng = world, random.Random(SEED + 97)
    bank = w.phasers[0]
    _place(rng, w.galaxy)
    forget_row(w.galaxy)
    assert _h.handle_of(w.galaxy) is None
    assert _h.handle_of(bank) is not None
    before = _paths()
    got = _h.subsystem_world_position(bank, None)
    assert _grew(before, _paths()) == {"invalid": 1}
    assert _hexes(got) == _hexes(_port_in_the_window(bank, None))
    before = _paths()
    assert _hexes(bank._emitter_world_position()) == _hexes(got)
    assert _grew(before, _paths()) == {"invalid": 1}


# ShipSubsystem.GetWorldLocation takes its mount from THE MOUNT too
# (checkpoint A sweep A5a, m11; T20 slice 20-Xb X-1b).

def _hexes(p):
    return (p.x.hex(), p.y.hex(), p.z.hex())


def _galaxy_subsystems(w):
    subs = [s for s in w.galaxy.GetSubsystems() if s is not None]
    return subs + w.phasers + w.tubes + w.tractors


def test_get_world_location_takes_its_mount_from_the_c_twin(world):
    """GetWorldLocation on a rowed subsystem answers the twin, bit for bit
    the deleted Python's answer."""
    w, rng = world, random.Random(SEED + 71)
    subs = _galaxy_subsystems(w)
    assert len(subs) > 10
    before = _paths()
    for i in range(200):
        _place(rng, w.galaxy)
        sub = rng.choice(subs)
        assert _hexes(sub.GetWorldLocation()) == _hexes(
            ma.world(sub, w.galaxy)), i
    assert _grew(before, _paths()) == {"native": 200}


def test_get_world_location_inside_a_step_uses_the_native_memo(world):
    w, rng = world, random.Random(SEED + 73)
    sub = w.phasers[0]
    _h.combat_memo_clear()
    with step_memo.combat_step():
        for i in range(20):
            _place(rng, w.galaxy)
            want = ma.world(sub, w.galaxy)  # its own memo
            assert _hexes(sub.GetWorldLocation()) == _hexes(want), i
            assert _h.combat_test_mount_memo_size() == 1
            step_memo.forget()
    assert _h.combat_test_mount_memo_size() == 0


def test_get_world_location_on_a_rowless_subsystem_takes_the_port(world):
    from tests.helpers.rowless import forget_row
    w, rng = world, random.Random(SEED + 79)
    sub = w.phasers[0]
    _place(rng, w.galaxy)
    forget_row(sub)
    assert _h.handle_of(sub) is None
    before = _paths()
    assert _hexes(sub.GetWorldLocation()) == _hexes(
        ma.world(sub, w.galaxy))
    assert _grew(before, _paths()) == {"rowless_sub": 1}


def test_get_world_location_on_a_posed_ship_takes_the_port(world):
    """A posed ship whose part slot is not current: the twin refuses
    (PartStale) and THE PORT answers, the oracle's mount."""
    from engine.appc import articulation, part_pose
    w = world
    hinge = part_pose.hinge_pose((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 15.0)
    articulation.force_part_pose(w.galaxy, "TestPart", hinge)
    try:
        bank = w.phasers[0]
        with pytest.raises(ValueError):
            _h.combat_test_subsystem_world_position(
                _slot(bank), _slot(w.galaxy), False)
        before = _paths()
        assert _hexes(bank.GetWorldLocation()) == _hexes(
            ma.world(bank, w.galaxy))
        assert _grew(before, _paths()) == {"stale_slot": 1}
    finally:
        articulation.force_pose(w.galaxy, None)


def test_get_world_location_inside_the_read_window_reads_the_live_pose(
        world):
    """Ruling T11-R4, as CanHit: inside the published-pose read window the
    live store answers (THE PORT), not the published pose."""
    w = world
    bank = w.phasers[0]
    w.galaxy.SetTranslateXYZ(0.0, 0.0, 0.0)
    w.galaxy.SetMatrixRotation(TGMatrix3())
    _h.combat_motion_publish([_slot(w.galaxy)], 1)
    try:
        assert _h.combat_motion_published_open()
        w.galaxy.SetTranslateXYZ(0.0, 5000.0, 0.0)   # live != published
        live = ma.world(bank, w.galaxy)
        t = _h.combat_test_subsystem_world_position(
            _slot(bank), _slot(w.galaxy), False)
        assert _hexes(TGPoint3(*t)) != _hexes(live)
        assert _hexes(bank.GetWorldLocation()) == _hexes(live)
    finally:
        _h.combat_motion_published_close()