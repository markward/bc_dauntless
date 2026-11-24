"""tests/helpers/sensor_refusals.py: the guard fails a block in which a
sensor query was refused (whoever asked: a public Python name, or a native
caller that shares the entry's C body), whatever is reset afterwards, and
fails a block marked as expecting one in which none happened."""
import pytest

import App
from engine.appc import sensor_detection as sd
from engine.appc import sensor_occlusion as occ
from engine.appc.ships import ShipClass
from tests.helpers import sensor_refusals
from tests.helpers.rowless import forget_row
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401


def _pair():
    s = App.SetClass_Create()
    ships = []
    for name, x in (("A", 0.0), ("B", 100.0)):
        ship = ShipClass()
        ship.SetName(name)
        ship.SetTranslateXYZ(x, 0.0, 0.0)
        s.AddObjectToSet(ship, name)
        ships.append(ship)
    return ships


def _every_query(a, b):
    sd.can_detect(a, b)
    sd.in_reach(a, b)
    sd.jammed(a, b)
    sd.concealment_at(b)
    sd.effective_sensor_range(a)
    sd.is_hidden_by_cloak(b)
    occ.blocked(a, b)


def test_native_queries_pass(monkeypatch):
    a, b = _pair()
    before = sd.counts()["native"]
    with sensor_refusals.watch() as tally:
        _every_query(a, b)
    assert sd.counts()["native"] - before == 7      # they were really asked
    assert set(tally.seen.values()) == {0}


@pytest.mark.parametrize("query", (
    lambda a, b: sd.can_detect(a, object()),
    lambda a, b: sd.in_reach(object(), b),
    lambda a, b: sd.jammed(a, object()),
    lambda a, b: sd.concealment_at(object()),
    lambda a, b: sd.effective_sensor_range(None),
    lambda a, b: sd.is_hidden_by_cloak(object()),
    lambda a, b: occ.blocked(a, object()),
))
def test_a_rowless_query_fails_the_block(monkeypatch, query):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            query(a, b)
    assert "python_rowless" in str(e.value)


def test_a_forgotten_row_fails_the_block(monkeypatch):
    a, b = _pair()
    forget_row(b)
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            sd.can_detect(a, b)
    assert "python_rowless" in str(e.value)


def test_an_int_argument_is_answered_natively(monkeypatch):
    """An int / bool optional number is the kernel's too (Python's exact int
    / float compare, in C): not a refusal."""
    a, b = _pair()
    with sensor_refusals.watch() as tally:
        assert sd.can_detect(a, b, dist_sq_gu=4) is True
    assert set(tally.seen.values()) == {0}


def test_a_kernel_value_error_fails_the_block(monkeypatch):
    """A sensors object the mirror cannot name: the kernel refuses."""
    a, b = _pair()

    class _Sensors:
        def IsDisabled(self): return False
        def IsDestroyed(self): return False
        def GetBaseSensorRange(self): return 0.0

    a.SetSensorSubsystem(_Sensors())
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            assert sd.effective_sensor_range(a) == 0.0
    assert "refused" in str(e.value)


def test_a_reset_of_the_counts_hides_nothing(monkeypatch):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            sd.concealment_at(object())
            sd.reset_counts()
            assert sd.counts()["python_rowless"] == 0
            sd.can_detect(a, b)
    assert "python_rowless" in str(e.value)


def test_an_expected_refusal_passes(monkeypatch):
    with sensor_refusals.watch(expects_refusal=True) as tally:
        sd.concealment_at(object())
    assert tally.seen["python_rowless"] == 1


def test_an_expected_refusal_that_never_happens_fails(monkeypatch):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(expects_refusal=True):
            sd.can_detect(a, b)
    assert "drop the mark" in str(e.value)


def test_a_native_reset_of_the_counts_hides_nothing():
    """native_combat.reset() zeroes the same C counts."""
    from engine.appc import native_combat as nc
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            sd.concealment_at(object())
            nc.reset()
            assert sd.counts()["python_rowless"] == 0
    assert "python_rowless" in str(e.value)


@pytest.mark.expects_sensor_refusal
def test_the_fixture_reads_the_mark(no_sensor_refusals):
    sd.concealment_at(object())
    assert no_sensor_refusals.seen["python_rowless"] == 1


def _firing_pair():
    """A real firer with sensors and a powered phaser system, and a real
    target in range (tests/unit/test_phaser_cloaked_target_no_fire.py)."""
    from tests.unit.test_phaser_cloaked_target_no_fire import _phasers, _ship
    s = App.SetClass_Create()
    firer = _ship(s, "firer", 0.0, sensors=True)
    target = _ship(s, "target", 30.0)
    return firer, target, _phasers(firer)


class _PlainProperty:
    """A sensors property the mirror cannot name: the kernel refuses any
    query that reaches it."""

    def GetMaxCondition(self):
        return 100.0


def test_a_refusal_inside_a_native_caller_fails_the_block():
    """StartFiring's detect gate asks the rule from C (no Python name is
    called): its refusal is seen too, because the tally is the C entries'
    own. (Review of slice 20k-a, Minor 1: the Python-side tally was blind
    to the C sites.)"""
    from tests.helpers import sub_members as _sm
    firer, target, system = _firing_pair()
    with sensor_refusals.watch():                       # the twin: it fires
        system.StartFiring(target=target)
    assert _sm.get(system, "_fire_held") is True
    system.StopFiring()
    firer.GetSensorSubsystem().SetProperty(_PlainProperty())
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch():
            system.StartFiring(target=target)
    assert "refused" in str(e.value)
    assert _sm.get(system, "_fire_held") is False       # refused: no fire

