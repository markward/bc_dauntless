"""The impulse online fraction: the online-pod ratio that drives flight
degradation.

The engine's walk is impulse.cc's (the motion stage, the ShipClass motion
API and ``_dauntless_host.combat_impulse_fractions`` all call it). Each
case here reads the C value and checks it against the expected ratio; the
Python body (tests/helpers/impulse_oracle.py, the frozen oracle; checkpoint
A sweep, AUD-1) must agree with it bit for bit, so neither is checked
against itself (OD-R9)."""
import _dauntless_host as _h

from engine.appc.subsystems import ImpulseEngineSubsystem, ShipSubsystem
from tests.helpers import beam_vectors as bv
from tests.helpers import impulse_oracle


def impulse_online_fraction(ies):
    """The C walk's online fraction for `ies` (None: a ship with no impulse
    engines, handle -1), the frozen walk's recorded answer agreeing
    (tests/fixtures/impulse_vectors.json.gz)."""
    handle = -1 if ies is None else _h.handle_of(ies)
    assert handle is not None
    online = _h.combat_impulse_fractions(handle)[0]
    want = None
    if bv.recording("impulse"):
        want = [impulse_oracle.impulse_online_fraction(ies)]
    bv.answers("impulse", bv.case_name(), [online], want)
    return online


def _pod(name, max_condition=100.0, disabled_pct=0.5):
    p = ShipSubsystem(name)
    p.SetMaxCondition(max_condition)
    p.SetDisabledPercentage(disabled_pct)
    p.SetCondition(max_condition)
    return p


def _master_with_pods(n):
    ies = ImpulseEngineSubsystem("Impulse Engines")
    ies.SetMaxCondition(100.0)
    ies.SetDisabledPercentage(0.5)
    ies.SetCondition(100.0)
    for i in range(n):
        ies.AddChildSubsystem(_pod("pod%d" % i))
    return ies


def test_none_ies_returns_full():
    assert impulse_online_fraction(None) == 1.0


def test_no_pods_returns_full():
    assert impulse_online_fraction(_master_with_pods(0)) == 1.0


def test_all_pods_online_returns_full():
    assert impulse_online_fraction(_master_with_pods(4)) == 1.0


def test_three_of_four_offline_returns_quarter():
    ies = _master_with_pods(4)
    for i in range(3):
        ies.GetChildSubsystem(i).SetCondition(0.0)
    assert impulse_online_fraction(ies) == 0.25


def test_all_pods_offline_returns_zero():
    ies = _master_with_pods(3)
    for i in range(3):
        ies.GetChildSubsystem(i).SetCondition(0.0)
    assert impulse_online_fraction(ies) == 0.0


def test_master_destroyed_forces_zero_even_with_online_pods():
    ies = _master_with_pods(4)        # all pods healthy
    ies.SetCondition(0.0)             # master destroyed (IsDestroyed → _is_offline → 0.0)
    assert impulse_online_fraction(ies) == 0.0


def test_master_disabled_not_destroyed_forces_zero():
    # Condition below the disabled threshold (50% of 100) but above zero:
    # master IsDisabled (not IsDestroyed). _is_offline still folds it to 0.0.
    ies = _master_with_pods(4)        # all pods healthy
    ies.SetCondition(30.0)
    assert impulse_online_fraction(ies) == 0.0
