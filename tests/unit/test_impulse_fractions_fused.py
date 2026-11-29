"""impulse_fractions fuses two pod walks without fusing their semantics.

The online and output fractions use genuinely different predicates — online
counts pods that are not _is_offline (disabled OR destroyed OR parent out of
action), output weights by condition and treats only IsDisabled as forfeiting
the whole share. Fusing the iteration is safe; fusing the rules would not be.
These pin that the fused walk (impulse.cc's, ``_dauntless_host.
combat_impulse_fractions``) equals calling both separately: each case is a
real engine on real rows (TurnOn / TurnOff, SetPowerPercentageWanted and
AddChildSubsystem are the real setters; each subsystem's condition,
disabled threshold and destroyed flag are put directly, test-only), and the
C walk's answer is held to the recorded answer of the two separate Python
walks on the case's duck-typed twin (the deleted
tests/helpers/impulse_oracle.py's impulse_online_fraction and
impulse_output_fraction; tests/fixtures/impulse_vectors.json.gz, C runtime
phase 2 hygiene slice 2.8). "one destroyed" and "master destroyed" force
the destroyed flag at full condition: a semantics pin of the two rules
(online reads the flag, output the condition), not a state shown to be
reachable in play.
"""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc.subsystems import ImpulseEngineSubsystem, ShipSubsystem
from tests.helpers import beam_vectors as bv


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


#: label -> (pods as (disabled, destroyed, condition), the master's on,
#: disabled, destroyed and slider).
SPECS = {
    "none":               None,
    "no pods":            ((), True, False, False, 1.0),
    "all healthy":        (((False, False, 1.0),) * 3, True, False, False,
                           1.0),
    "one disabled":       (((False, False, 1.0), (True, False, 1.0),
                            (False, False, 1.0)), True, False, False, 1.0),
    "one destroyed":      (((False, False, 1.0), (False, True, 1.0),
                            (False, False, 1.0)), True, False, False, 1.0),
    "partial damage":     (((False, False, 0.5), (False, False, 0.25)), True,
                           False, False, 1.0),
    "all disabled":       (((True, False, 1.0),) * 2, True, False, False,
                           1.0),
    "master off":         (((False, False, 1.0),) * 2, False, False, False,
                           1.0),
    "master disabled":    (((False, False, 1.0),) * 2, True, True, False,
                           1.0),
    "master destroyed":   (((False, False, 1.0),) * 2, True, False, True,
                           1.0),
    "overdriven slider":  (((False, False, 1.0),) * 2, True, False, False,
                           1.25),
    "starved slider":     (((False, False, 1.0),) * 2, True, False, False,
                           0.0),
    "disabled+damaged":   (((True, False, 1.0), (False, False, 0.5)), True,
                           False, False, 1.0),
}


def _subsystem(cls, name, disabled, destroyed, condition):
    """A real subsystem of max condition 100 at `condition` (a fraction):
    disabled by a threshold above its condition (1.1), destroyed by its
    flag (so a destroyed one need not be disabled)."""
    sub = cls(name)
    _sm.put(sub, _max_condition=100.0)
    _sm.put(sub, _condition=100.0 * condition)
    _sm.put(sub, _disabled_percentage=1.1 if disabled else 0.0)
    _sm.put(sub, _destroyed=destroyed)
    return sub


def _real(spec):
    """The case as a real engine on a real ship: its handle (-1: none)."""
    if spec is None:
        return -1
    pods, on, disabled, destroyed, power = spec
    ship = App.ShipClass_Create("Galaxy")
    ies = _subsystem(ImpulseEngineSubsystem, "Impulse", disabled, destroyed,
                     1.0)
    ship.SetImpulseEngineSubsystem(ies)
    if on:
        ies.TurnOn()
    else:
        ies.TurnOff()
    ies.SetPowerPercentageWanted(power)
    for i, (d, x, c) in enumerate(pods):
        ies.AddChildSubsystem(_subsystem(ShipSubsystem, "pod%d" % i, d, x, c))
    _real.held.append(ship)
    return _h.handle_of(ies)


_real.held = []


def _fused(spec):
    try:
        return tuple(_h.combat_impulse_fractions(_real(spec)))
    finally:
        del _real.held[:]


@pytest.mark.parametrize("label", sorted(SPECS))
def test_fused_matches_calling_both(label):
    bv.answers("impulse", bv.case_name(), list(_fused(SPECS[label])))


def test_the_two_predicates_really_do_differ():
    """A destroyed-but-not-disabled pod counts against ONLINE but not against
    OUTPUT. If this ever stops holding, fusing the walks would be fusing the
    rules and the parametrised equality above would be vacuous."""
    online, output = _fused((((False, False, 1.0), (False, True, 1.0)), True,
                             False, False, 1.0))
    assert online == pytest.approx(0.5)
    assert output == pytest.approx(1.0)


def test_a_switched_off_master_still_reports_online_pods():
    """Output is zero when the master is off, but the pods are still there —
    the short-circuit in the separate output call must not leak into online."""
    online, output = _fused((((False, False, 1.0),) * 2, False, False, False,
                             1.0))
    assert online == pytest.approx(1.0)
    assert output == 0.0
