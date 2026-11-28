"""Native impulse_fractions (impulse.cc) against the Python fused walk.

The C++ is a line-for-line port of ``subsystems.impulse_fractions``, now the
frozen oracle tests/helpers/impulse_oracle.py (checkpoint A sweep, AUD-1); every
float compares by ``.hex()``, never a tolerance. Real engine objects are
built through their real setters so the mirror sees every change as it would
in play.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_impulse_fractions"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import subsystems  # noqa: E402
from engine.appc.properties import SensorProperty  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    ImpulseEngineSubsystem, ShipSubsystem)
from tests.helpers.impulse_oracle import (  # noqa: E402
    impulse_fractions, impulse_online_fraction)
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    yield
    nc.reset()


def _slot(obj):
    return handle_of(obj)


def _hexes(pair):
    return tuple(float(v).hex() for v in pair)


def _pod(ies, cond, mx, dis, destroyed=False, prop_max=None):
    pod = ShipSubsystem("Pod")
    _sm.put(pod, _max_condition=mx)
    _sm.put(pod, _condition=cond)
    _sm.put(pod, _disabled_percentage=dis)
    _sm.put(pod, _destroyed=destroyed)
    if prop_max is not None:
        prop = SensorProperty("Pod")
        prop.SetMaxCondition(prop_max)
        pod.SetProperty(prop)
    ies.AddChildSubsystem(pod)
    return pod


def _engine(rng):
    ship = App.ShipClass_Create("Galaxy")
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    _sm.put(ies, _max_condition=rng.choice([0.0, 100.0, 250.0]))
    _sm.put(ies, _condition=rng.choice([0.0, _sm.get(ies, '_max_condition'),
                                 _sm.get(ies, '_max_condition') * 0.3]))
    _sm.put(ies, _disabled_percentage=rng.choice([0.0, 0.25, 0.5]))
    _sm.put(ies, _destroyed=rng.random() < 0.1)
    if rng.random() < 0.5:
        ies.TurnOn()
    else:
        ies.TurnOff()
    ies.SetPowerPercentageWanted(rng.choice(
        [0.0, 0.3, 0.5, 1.0, 1.25, rng.random() * 1.25]))
    _sm.put(ies, _radiation_out=rng.random() < 0.1)
    for _ in range(rng.randrange(0, 5)):
        mx = rng.choice([0.0, 100.0, 300.0])
        _pod(ies, rng.choice([0.0, mx, mx * rng.random(), mx * 0.7]), mx,
             rng.choice([0.0, 0.25, 0.5, 0.75]),
             destroyed=rng.random() < 0.1,
             prop_max=rng.choice([None, None, 0.0, 150.0, 400.0]))
    r = rng.random()
    if r < 0.1:
        obj_members.put(ship, _dying=True)
    elif r < 0.2:
        obj_members.put(ship, _dead=True)
    return ship, ies


def test_native_matches_the_fused_walk_on_random_engines():
    """500 seeded random engines (a fixed set: one seed), each walk held to
    the recorded fused walk's answer (tests/fixtures/
    impulse_vectors.json.gz)."""
    recording = bv.recording("impulse")
    rng = random.Random(20261104)
    got, want = [], []
    for case in range(500):
        ship, ies = _engine(rng)
        if recording:
            want.append(_hexes(impulse_fractions(ies)))
        got.append(_hexes(_h.combat_impulse_fractions(_slot(ies))))
    bv.answers("impulse", bv.case_name(), got, want if recording else None)


def test_no_ies_is_one_one():
    assert _hexes(_h.combat_impulse_fractions(-1)) == _hexes((1.0, 1.0))


def test_pod_radiation_out_follows_the_fused_walk():
    """The latent gap, pinned. A pod with ``_radiation_out`` True counts as
    online in the FUSED walk (past ``_is_offline(ies)`` the ship is known
    good, and only IsDisabled/IsDestroyed are asked of a pod), while the
    separate ``impulse_online_fraction`` runs the full ``_is_offline(pod)``
    and counts it offline. The difference is deliberate today
    (open-questions-by-reading Q1): native must reproduce the fused walk,
    not the separate one, because the fused walk is what motion runs."""
    ship = App.ShipClass_Create("Galaxy")
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    a = _pod(ies, 100.0, 100.0, 0.25)
    _pod(ies, 100.0, 100.0, 0.25)
    _sm.put(a, _radiation_out=True)
    wants = bv.Wants("impulse")
    fused = wants("fused", lambda: impulse_fractions(ies))
    separate = wants("separate_online", lambda: impulse_online_fraction(ies))
    wants.close()
    assert fused[0] != separate
    assert _hexes(_h.combat_impulse_fractions(_slot(ies))) == _hexes(fused)


def test_unrepresentable_child_raises():
    ship = App.ShipClass_Create("Galaxy")
    ies = ImpulseEngineSubsystem("Impulse")
    ship.SetImpulseEngineSubsystem(ies)
    class _Alien:                       # the mirror cannot name it (-2)
        pass
    ies.AddChildSubsystem(_Alien())
    with pytest.raises(ValueError):
        _h.combat_impulse_fractions(_slot(ies))


def test_the_engine_keeps_no_python_copy():
    """Checkpoint A sweep (AUD-1, anti-goal 3; A8b B6, Ruling CPA-4): the
    online fraction, the fused walk and the output fraction are impulse.cc's;
    their Python bodies are the frozen oracle in tests/helpers/
    impulse_oracle.py, not engine names."""
    for name in ("impulse_online_fraction", "impulse_fractions",
                 "impulse_output_fraction"):
        assert not hasattr(subsystems, name), name
