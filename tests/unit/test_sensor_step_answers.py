"""can_detect answers a repeated question once per combat stretch.

In a 64-ship fight the sensor check was ~a fifth of combat time, asked ~100
times a tick, and ~a third of those were repeats: a ship's phaser tick asks
what its held-weapon stop check just asked, and every torpedo it fired at the
same target asks it again. Inside an `engine.core.step_memo` block (the
combat step) a pair is computed once; `step_memo.forget()` (every
combat.apply_hit) drops the answers, because damage can change a sensor's
range or a cloak. Outside a block, every call computes, exactly as before.

Exact only because a repeat of the rule with unchanged inputs returns the
same answer and leaves the lock-break latch where the first call put it;
test_a_repeat_is_idempotent_across_the_latch pins that.
"""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h
from engine.appc import combat, sensor_detection as sd
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass_Create
from engine.appc.subsystems import SensorSubsystem
from engine.core import step_memo
from engine.appc.sensor_detection import can_detect
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401

# Real ships, the native kernel's memo: every query here is answered by it.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")


def _ship(pSet, name, x):
    ship = ShipClass_Create("Galaxy")
    ship.SetTranslateXYZ(float(x), 0.0, 0.0)
    sensors = SensorSubsystem("Sensors")
    _sm.put(sensors, _max_condition=100.0)
    _sm.put(sensors, _condition=100.0)
    sensors.SetBaseSensorRange(2000.0)
    ship.SetSensorSubsystem(sensors)
    pSet.AddObjectToSet(ship, name)
    return ship


class _Computed:
    """How many times the rule itself ran since this was made: each run
    asks its observer's effective sensor range exactly once (no probes
    here), and a repeated answer asks nothing."""

    def __init__(self) -> None:
        self._start = self._ranges()

    @staticmethod
    def _ranges() -> int:
        return _h.sensor_query_counts()["effective_sensor_range"]

    def __len__(self) -> int:
        return self._ranges() - self._start


@pytest.fixture
def computed():
    return _Computed()


def _pair(visible=True):
    """(a, b) in one set, b inside a's 2000 GU of range or far outside."""
    pSet = SetClass()
    return _ship(pSet, "A", 0.0), _ship(pSet, "B",
                                        100.0 if visible else 9000.0)


def test_outside_a_step_every_call_computes(computed):
    a, b = _pair()
    assert can_detect(a, b) and can_detect(a, b)
    assert len(computed) == 2


def test_inside_a_step_each_pair_is_computed_once(computed):
    a, b = _pair(True)
    c = _ship(a.GetContainingSet(), "C", 9000.0)          # out of a's range
    with step_memo.combat_step():
        assert [can_detect(a, b) for _ in range(3)] == [True] * 3
        assert len(computed) == 1
        assert can_detect(a, c) is False and can_detect(a, c) is False
        assert len(computed) == 2
        assert can_detect(b, a) is True
        assert len(computed) == 3
    can_detect(a, b)
    assert len(computed) == 4                 # the step is over


def test_explicit_arguments_always_compute(computed):
    a, b = _pair()
    with step_memo.combat_step():
        can_detect(a, b, dist_sq_gu=4.0)
        can_detect(a, b, dist_sq_gu=4.0)
        can_detect(a, b, concealment=0.0)
        can_detect(a, b, apply_concealment=False)
    assert len(computed) == 4


def test_forget_drops_the_answers(computed):
    a, b = _pair()
    with step_memo.combat_step():
        can_detect(a, b)
        step_memo.forget()
        can_detect(a, b)
    assert len(computed) == 2


def test_a_nested_step_shares_the_answers(computed):
    a, b = _pair()
    with step_memo.combat_step():
        can_detect(a, b)
        with step_memo.combat_step():
            can_detect(a, b)
        can_detect(a, b)
    assert len(computed) == 1


def test_a_repeated_answer_is_the_first_one_even_after_the_world_moved():
    """The memo repeats the ANSWER: inside a step a target that has since
    left range still reads detected; a forget (every hit does one) asks
    again."""
    a, b = _pair()
    with step_memo.combat_step():
        assert can_detect(a, b) is True
        b.SetTranslateXYZ(9000.0, 0.0, 0.0)
        assert can_detect(a, b) is True
        step_memo.forget()
        assert can_detect(a, b) is False


def test_every_hit_forgets_before_and_after(monkeypatch):
    seen = []
    monkeypatch.setattr(step_memo, "forget", lambda: seen.append("forget"))

    def inner(*a, **k):
        seen.append("hit")
        raise RuntimeError("boom")
    from engine.appc import native_combat
    monkeypatch.setattr(native_combat, "apply_hit", inner)   # THE DAMAGE ENTRY
    with pytest.raises(RuntimeError):
        combat.apply_hit(object(), 1.0, None, None)
    assert seen == ["forget", "hit", "forget"]


@pytest.mark.parametrize("latched", [False, True])
@pytest.mark.parametrize("offset", [-0.2, -1e-9, 0.0, 0.5, 1.0, 1.0 + 1e-9,
                                    1.5])
def test_a_repeat_is_idempotent_across_the_latch(latched, offset):
    """The answer and the latch after two identical calls equal those after
    one, for concealment across and around the hysteresis band."""
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import SensorSubsystem
    obs = ShipClass_Create("Galaxy")
    sensors = SensorSubsystem("Sensors")
    _tv = 100.0; _sm.put(sensors, _max_condition=_tv); _sm.put(sensors, _condition=_tv)
    sensors.SetBaseSensorRange(2000.0)
    obs.SetSensorSubsystem(sensors)
    tgt = ShipClass_Create("Galaxy")
    tgt.SetTranslateXYZ(100.0, 0.0, 0.0)
    lo = sd.LOCK_BREAK_T - sd.HYSTERESIS
    conceal = lo + offset * sd.HYSTERESIS
    sd._set_latched(obs, tgt, latched)
    # A given concealment is never memoised: each call runs the rule.
    asked = _h.sensor_query_counts()["effective_sensor_range"]
    first = sd.can_detect(obs, tgt, concealment=conceal)
    after_first = _h.sensor_latched(obs, tgt)
    second = sd.can_detect(obs, tgt, concealment=conceal)
    assert second == first
    assert _h.sensor_latched(obs, tgt) == after_first
    assert _h.sensor_query_counts()["effective_sensor_range"] - asked == 2
    # Not vacuous: the band's two sides answer and latch differently.
    assert first is (conceal < sd.LOCK_BREAK_T
                     - (sd.HYSTERESIS if latched else 0.0))
    assert after_first is (not first)

