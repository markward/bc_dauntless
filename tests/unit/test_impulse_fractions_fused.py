"""impulse_fractions fuses two pod walks without fusing their semantics.

The online and output fractions use genuinely different predicates — online
counts pods that are not _is_offline (disabled OR destroyed OR parent out of
action), output weights by condition and treats only IsDisabled as forfeiting
the whole share. Fusing the iteration is safe; fusing the rules would not be.
These pin that the fused walk (impulse.cc's, ``_dauntless_host.
combat_impulse_fractions``) equals calling both separately: each case is a
real engine built through its real setters, and the C walk's answer is held
to the recorded answer of the two separate Python walks
(tests/fixtures/impulse_vectors.json.gz).
"""
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc.subsystems import ImpulseEngineSubsystem, ShipSubsystem
from tests.helpers import beam_vectors as bv
from tests.helpers.impulse_oracle import (impulse_online_fraction,
                                          impulse_output_fraction)


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


class _Pod:
    def __init__(self, disabled=False, destroyed=False, condition=1.0):
        self._disabled = disabled
        _sm.put(self, _destroyed=destroyed)
        _sm.put(self, _condition=condition)

    def IsDisabled(self):            return self._disabled
    def IsDestroyed(self):           return _sm.get(self, '_destroyed')
    def GetConditionPercentage(self): return _sm.get(self, '_condition')


class _Ship:
    """Minimal ship for _is_offline's _out_of_action check."""
    def __init__(self, dying=False, dead=False):
        self._dying, self._dead = dying, dead

    def IsDying(self):  return self._dying
    def IsDead(self):   return self._dead


class _IES:
    """The case as the separate Python walks read it, at record time only
    (an engine set with a parent ship, as every real one has)."""
    def __init__(self, pods=(), on=True, disabled=False, destroyed=False,
                 power=1.0, ship=None):
        self._pods = list(pods)
        self._on = on
        self._disabled = disabled
        _sm.put(self, _destroyed=destroyed)
        self._power = power
        self._ship = ship if ship is not None else _Ship()

    def IsDisabled(self):                 return self._disabled
    def IsDestroyed(self):                return _sm.get(self, '_destroyed')
    def IsOn(self):                       return self._on
    def GetNumChildSubsystems(self):      return len(self._pods)
    def GetChildSubsystem(self, i):       return self._pods[i]
    def GetPowerPercentageWanted(self):   return self._power
    def GetParentShip(self):              return self._ship


def _both(ies):
    return impulse_online_fraction(ies), impulse_output_fraction(ies)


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


def _fake(spec):
    if spec is None:
        return None
    pods, on, disabled, destroyed, power = spec
    return _IES([_Pod(d, x, c) for d, x, c in pods], on=on,
                disabled=disabled, destroyed=destroyed, power=power)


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
    want = None
    if bv.recording("impulse"):
        want = list(_both(_fake(SPECS[label])))
    bv.answers("impulse", bv.case_name(), list(_fused(SPECS[label])), want)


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
