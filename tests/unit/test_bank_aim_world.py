"""Bug F regression: arc gate aim origin is the bank's mount Position,
NOT the ship's centre and NOT the strip emit point.

Prior to this fix two call sites disagreed:

  Site                                       aim_world origin
  ------------------------------------------ ---------------------
  PhaserSystem.StartFiring                   ship_pos → target
  host_loop per-tick re-check                emit_pos → target

At close range these can disagree dramatically -- a bank could pass
StartFiring then immediately fail the per-tick re-check, or its
visible beam could fire in the wrong direction because the emit
point sat past the target on the strip.

See ``docs/reference/instrumented_experiments/hardpoint_handling_research.md``
section "Bug F" for the full investigation.
"""
from tests.helpers import sub_members as _sm
import math

from engine.appc.math import TGMatrix3, TGPoint3
from engine.appc.properties import PhaserProperty
from engine.appc.subsystems import PhaserBank
import _dauntless_host as _h
import pytest

# The production answer (T20 slice 20-Xb X-1a: the deleted
# weapon_subsystems._resolve_bank_aim_world is C, weapons_native.cc
# geom::bank_aim_world).
_resolve_bank_aim_world = _h.weapon_bank_aim_world
from tests.helpers.art_ship import ArtShip

from tests.helpers import contract_vectors as _cv

# Renamed tests replay the cases stored under their old names (no
# re-record).
_cv.replays_old_names({
    "test_bank_aim_world.py::"
    "test_a_bank_with_no_native_row_is_answered_through_its_mount":
        "test_bank_aim_world.py::"
        "test_a_bank_with_no_native_row_is_answered_as_the_python_answered",
    "test_bank_aim_world.py::test_the_aim_length_is_a_power_not_a_sqrt":
        "test_bank_aim_world.py::"
        "test_the_aim_length_is_the_pythons_power_not_a_sqrt",
    "test_bank_aim_world.py::"
    "test_the_production_aim_is_the_recorded_aim_bit_for_bit":
        "test_bank_aim_world.py::"
        "test_the_production_aim_is_the_deleted_pythons_bit_for_bit",
})

# ── The frozen oracle's answers, recorded (hygiene slice 2.5) ──────────────
# Each `_want("<name>")` is the deleted frozen oracle's answer to that call,
# recorded (92038ae6f, at 31ce25623): the next one this test's case of
# tests/fixtures/weapon_geometry_vectors.json.gz holds (tests/helpers/beam_vectors.py
# Wants); the C answer is held to it by the test's own assertion.

_WANTS = []


@pytest.fixture(autouse=True)
def _oracle_answers(request):
    from tests.helpers import beam_vectors as bv
    from tests.helpers import contract_vectors as cv
    # Closed only if the test passed (a failed one said why: one
    # report; a skipped or xfailed one asked an unknown part).
    yield from cv.stream(request, _WANTS, bv.Wants("weapon_geometry"))


def _want(label, fn=None):
    return _WANTS[-1](label, fn)



class _StubTarget:
    def __init__(self, x, y, z):
        self._p = TGPoint3(x, y, z)
    def GetWorldLocation(self):
        return self._p


class _StubShip(ArtShip):
    def __init__(self, x, y, z):
        super().__init__()
        self._loc = TGPoint3(x, y, z)
        self._rot = TGMatrix3()  # identity
    def GetWorldLocation(self): return self._loc
    def GetWorldRotation(self): return self._rot
    def GetParentSubsystem(self): return None
    def GetParentShip(self): return self


def _galaxy_dorsal1_bank(ship_loc=(0.0, 0.0, 0.0)):
    bank = PhaserBank("DorsalPhaser1")
    prop = PhaserProperty("DorsalPhaser1")
    prop.SetPosition(0.0, 1.27, 0.5)
    prop.SetOrientation(TGPoint3(-1.0, 0.0, 0.0), TGPoint3(0.0, 0.0, 1.0))
    prop.SetLength(1.69)
    prop.SetArcWidthAngles(-0.872665, 0.872665)
    prop.SetArcHeightAngles(-0.052360, 1.047198)
    bank.SetProperty(prop)
    _sm.put(bank, _parent_ship=_StubShip(*ship_loc))
    return bank


def test_aim_origin_is_bank_position_not_ship_centre():
    """At close range, ship_pos -> target and bank.Position -> target
    point in noticeably different directions.  Confirm the helper
    uses the bank Position."""
    bank = _galaxy_dorsal1_bank(ship_loc=(0.0, 0.0, 0.0))
    target = _StubTarget(0.0, 1.27, 100.0)  # directly above the bank
    aim = _resolve_bank_aim_world(bank, target)
    # Bank Position is (0, 1.27, 0.5); target at (0, 1.27, 100) is
    # exactly +Z from the bank.  Ship-centre to target would have a
    # +Y component (ship at origin, target +Y direction = (0, 1.27/L, 100/L)).
    assert abs(aim.x) < 1e-6
    assert abs(aim.y) < 1e-6
    assert aim.z > 0.99


def test_aim_origin_for_distant_target_approaches_ship_aim():
    """At long range, bank.Position offset becomes negligible and the
    bank-aim should converge with ship-aim."""
    bank = _galaxy_dorsal1_bank()
    target = _StubTarget(-10000.0, 0.0, 0.0)  # very far port
    bank_aim = _resolve_bank_aim_world(bank, target)
    ship_aim = _want("_resolve_aim_world")
    # Within milli-radians.
    assert abs(bank_aim.x - ship_aim.x) < 1e-3
    assert abs(bank_aim.y - ship_aim.y) < 1e-3
    assert abs(bank_aim.z - ship_aim.z) < 1e-3


def test_aim_unit_length():
    bank = _galaxy_dorsal1_bank()
    target = _StubTarget(50.0, 50.0, 50.0)
    aim = _resolve_bank_aim_world(bank, target)
    norm = math.sqrt(aim.x * aim.x + aim.y * aim.y + aim.z * aim.z)
    assert abs(norm - 1.0) < 1e-6


def test_aim_fallback_when_bank_position_equals_target():
    """Degenerate case: target sits at the bank's world Position.
    Helper falls back to ship-forward direction."""
    bank = _galaxy_dorsal1_bank()
    target = _StubTarget(0.0, 1.27, 0.5)  # exactly at bank Position
    aim = _resolve_bank_aim_world(bank, target)
    # Falls back to ship body +Y.
    assert (round(aim.x, 6), round(aim.y, 6), round(aim.z, 6)) == (0.0, 1.0, 0.0)


def test_aim_falls_back_to_ship_aim_when_bank_lacks_parent():
    """A loose PhaserBank with no parent ship still returns a sensible
    aim (delegates to ship-pos logic)."""
    bank = PhaserBank("loose")
    target = _StubTarget(1.0, 0.0, 0.0)
    aim = _resolve_bank_aim_world(bank, target)
    # Without a parent ship, the bank's world Position is (0,0,0) so
    # the aim is the unit vector to target.
    assert abs(aim.x - 1.0) < 1e-6
    assert abs(aim.y) < 1e-6
    assert abs(aim.z) < 1e-6



def _hx(p):
    return (p.x.hex(), p.y.hex(), p.z.hex())


def _placed_bank(loc, rot=None):
    """The Galaxy dorsal bank on a REAL ship posed through its record (C
    reads the record, never an overridden getter: tests/helpers/art_ship.py)."""
    from tests.helpers.art_ship import ArtShip, place
    bank = _galaxy_dorsal1_bank()
    ship = place(ArtShip(), loc, rot)
    _sm.put(bank, _parent_ship=ship)
    return bank, ship


def test_the_production_aim_is_the_recorded_aim_bit_for_bit():
    """weapon_bank_aim_world (weapons_native.cc geom::bank_aim_world) against
    the frozen oracle's recorded answers (tests/fixtures/
    weapon_geometry_vectors.json.gz; the oracle is deleted), distinct
    values per case: ship poses, target points, the degenerate (target on
    the mount) case and a None or location-less side."""
    import random
    rng = random.Random(20251126)
    for i in range(60):
        rot = TGMatrix3()
        rot.MakeRotation(rng.uniform(-3, 3),
                         TGPoint3(rng.uniform(-1, 1), rng.uniform(-1, 1), 1.0))
        bank, _ship = _placed_bank(
            tuple(rng.uniform(-50, 50) for _ in range(3)), rot)
        target = _StubTarget(*(rng.uniform(-80, 80) for _ in range(3)))
        assert _hx(_resolve_bank_aim_world(bank, target)) == _hx(
            _want("_resolve_bank_aim_world")), i
        mount = bank._emitter_world_position()
        coincide = _StubTarget(mount.x, mount.y, mount.z)
        assert _hx(_resolve_bank_aim_world(bank, coincide)) == _hx(
            _want("_resolve_bank_aim_world")), i
    bank, _ship = _placed_bank((1.5, 2.5, -3.5))
    for target in (None, object()):
        assert _hx(_resolve_bank_aim_world(bank, target)) == _hx(
            _want("_resolve_bank_aim_world"))
    assert _hx(_resolve_bank_aim_world(None, _StubTarget(1, 2, 3))) == _hx(
        _want("_resolve_bank_aim_world"))


def test_a_bank_with_no_native_row_is_answered_through_its_mount():
    """A real bank whose row was taken back (a test's forget_rows) is
    answered as the deleted Python answered it -- through its
    `_emitter_world_position`, THE MOUNT's port -- never refused (T20 slice
    20-Xb fix round 1, Ruling T20-36 item 7: the weapons panel does not
    catch a raise). Distinct poses and targets, bit for bit the oracle's."""
    import random
    import _dauntless_host as _hh
    from tests.helpers.rowless import forget_row
    rng = random.Random(7031)
    before = dict(_hh.test_mount_fallbacks())
    for i in range(20):
        rot = TGMatrix3()
        rot.MakeRotation(rng.uniform(-3, 3),
                         TGPoint3(rng.uniform(-1, 1), 1.0, rng.uniform(-1, 1)))
        bank, _ship = _placed_bank(tuple(rng.uniform(-40, 40) for _ in range(3)),
                                   rot)
        forget_row(bank)
        assert _hh.handle_of(bank) is None
        target = _StubTarget(*(rng.uniform(-80, 80) for _ in range(3)))
        assert _hx(_resolve_bank_aim_world(bank, target)) == _hx(
            _want("_resolve_bank_aim_world")), i
    after = dict(_hh.test_mount_fallbacks())
    assert after.get("rowless_sub", 0) - before.get("rowless_sub", 0) == 20


def test_the_aim_read_holds_nothing_a_collection_can_change():
    """CPA-66: the read called bare with a collection due at its first
    tracked allocation, whose callback runs the same read for ANOTHER bank
    and target (re-entrant): the outer answer is unchanged. The binding
    reads its inputs through their getters, as the deleted Python did, and
    holds no C record or scratch across an allocation."""
    import gc
    bank, _ship = _placed_bank((3.0, -2.0, 1.0))
    target = _StubTarget(40.0, 7.0, -9.0)
    other, _other_ship = _placed_bank((-60.0, 11.0, 4.0))
    other_target = _StubTarget(-5.0, 90.0, 33.0)
    want = _hx(_resolve_bank_aim_world(bank, target))
    other_want = _hx(_resolve_bank_aim_world(other, other_target))
    ran = []

    def read_meanwhile(phase, _info):
        if phase == "start" and not ran:
            ran.append(_hx(_resolve_bank_aim_world(other, other_target)))

    was_enabled, threshold = gc.isenabled(), gc.get_threshold()
    gc.disable()
    try:
        hold = [{i: i} for i in range(5000)]
        gc.callbacks.append(read_meanwhile)
        gc.set_threshold(1)
        gc.enable()
        got = _hx(_resolve_bank_aim_world(bank, target))
    finally:
        gc.disable()
        if read_meanwhile in gc.callbacks:
            gc.callbacks.remove(read_meanwhile)
        gc.set_threshold(*threshold)
        if was_enabled:
            gc.enable()
        del hold
    assert ran == [other_want]
    assert got == want


def test_the_aim_length_is_a_power_not_a_sqrt():
    """The deleted Python normalised by `** 0.5` (libm pow), which is one
    ulp off a sqrt for some lengths: this target is one (found by search
    for the identity-posed Galaxy dorsal mount (0, 1.27, 0.5))."""
    bank, _ship = _placed_bank((0.0, 0.0, 0.0))
    target = _StubTarget(-76.38993151110583, -6.128754192037462,
                         -53.11225937495287)
    want = _want("_resolve_bank_aim_world")
    assert _hx(_resolve_bank_aim_world(bank, target)) == _hx(want)
