"""tests/helpers/sensor_refusals.py: the guard fails a block in which a
sensor query was not the native kernel's, whatever is reset afterwards, and
fails a block marked as expecting one in which none happened."""
import pytest

import App
from engine.appc import sensor_detection as sd
from engine.appc import sensor_occlusion as occ
from engine.appc.ships import ShipClass
from tests.helpers import sensor_refusals
from tests.helpers.rowless import forget_row
from tests.helpers.sensor_refusals import no_python_sensor_rules  # noqa: F401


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
    with sensor_refusals.watch(monkeypatch) as tally:
        _every_query(a, b)
    assert tally["native"] >= 7                     # they were really asked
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
        with sensor_refusals.watch(monkeypatch):
            query(a, b)
    assert "python_rowless" in str(e.value)


def test_a_forgotten_row_fails_the_block(monkeypatch):
    a, b = _pair()
    forget_row(b)
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(monkeypatch):
            sd.can_detect(a, b)
    assert "python_rowless" in str(e.value)


def test_an_int_argument_fails_the_block(monkeypatch):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(monkeypatch):
            sd.can_detect(a, b, dist_sq_gu=4)
    assert "python_args" in str(e.value)


def test_a_kernel_value_error_fails_the_block(monkeypatch):
    """A sensors object the mirror cannot name: the kernel raises, the
    Python answers."""
    a, b = _pair()

    class _Sensors:
        def IsDisabled(self): return False
        def IsDestroyed(self): return False
        def GetBaseSensorRange(self): return 0.0

    a.SetSensorSubsystem(_Sensors())
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(monkeypatch):
            sd.effective_sensor_range(a)
    assert "fallbacks_valueerror" in str(e.value)


def test_a_reset_of_the_counts_hides_nothing(monkeypatch):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(monkeypatch):
            sd.concealment_at(object())
            sd.reset_counts()
            assert sd.counts()["python_rowless"] == 0
            sd.can_detect(a, b)
    assert "python_rowless" in str(e.value)


def test_an_expected_refusal_passes(monkeypatch):
    with sensor_refusals.watch(monkeypatch, expects_refusal=True) as tally:
        sd.concealment_at(object())
    assert tally.seen["python_rowless"] == 1


def test_an_expected_refusal_that_never_happens_fails(monkeypatch):
    a, b = _pair()
    with pytest.raises(AssertionError) as e:
        with sensor_refusals.watch(monkeypatch, expects_refusal=True):
            sd.can_detect(a, b)
    assert "drop the mark" in str(e.value)


def test_the_counts_are_the_modules_again_afterwards(monkeypatch):
    before = sd._COUNTS
    with monkeypatch.context() as mp:
        with sensor_refusals.watch(mp):
            assert sd._COUNTS is not before
            assert occ._COUNTS is sd._COUNTS
    assert sd._COUNTS is before and occ._COUNTS is before


@pytest.mark.expects_sensor_refusal
def test_the_fixture_reads_the_mark(no_python_sensor_rules):
    sd.concealment_at(object())
    assert no_python_sensor_rules.seen["python_rowless"] == 1
