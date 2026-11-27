"""CPU budget for sub-project 3's beyond-range branch (spec: Performance).

Measures can_detect for out-of-range KNOWN contacts (the new branch, worst
case: set compare + power read + IsObjectKnown + jam scan over 3 nebulae)
against in-range contacts (the old path) with time.process_time, as
test_sensor_occlusion_bench.py does -- wall clock is too noisy on a shared
machine. Budget: the new branch costs at most 3x the in-range call. The
probe walk (sub-project 4) is budgeted per probe: 1.5x (1 + n_probes)."""
import time

import App
from engine.appc import sensor_detection as sd
from tests.unit.test_sensor_reach import _observer_in_set, _ship_at
import pytest  # noqa: E402
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: E402,F401

# Every sensor query here is answered by the native kernel
# (tests/helpers/sensor_refusals.py); a test whose subject is a query it
# does not answer is marked expects_sensor_refusal.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")


def _far_nebulae(pSet, n=3):
    """`n` real MetaNebulae in `pSet`, each one sphere far from every ship:
    the jam scan the beyond-range branch pays for walks them all and finds
    nobody inside. (Real objects: a fake fed through contact_index is
    invisible to the native kernel, which reads the set's own nebula list.)"""
    for i in range(n):
        neb = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga",
                                    "e.tga")
        neb.SetupDamage(0.0, 0.0)
        neb.AddNebulaSphere(1.0e6 * (i + 1), 1.0e6, 0.0, 50.0)
        pSet.AddObjectToSet(neb, "far neb %d" % i)


def _per_call(obs, ships, reps):
    t0 = time.process_time()
    for _ in range(reps):
        for s in ships:
            sd.can_detect(obs, s)
    return (time.process_time() - t0) / (reps * len(ships))


def test_beyond_range_branch_stays_within_budget():
    s, obs, sensors = _observer_in_set(2000.0)
    _far_nebulae(s)
    near = [_ship_at(s, "n%d" % i, 100.0 + i) for i in range(40)]
    far = [_ship_at(s, "f%d" % i, 5000.0 + i) for i in range(40)]
    for ship in far:
        sensors.AddKnownObject(ship)
    assert all(sd.can_detect(obs, x) for x in far)
    # The scan is really made over the three: one of them moved onto a far
    # contact jams it (memory cancelled), and it is detected again without.
    jammer = App.MetaNebula_Create(0.5, 0.5, 0.7, 145.0, 1.0, "i.tga", "e.tga")
    jammer.SetupDamage(0.0, 0.0)
    p = far[0].GetWorldLocation()
    jammer.AddNebulaSphere(p.x, p.y, p.z, 0.25)
    s.AddObjectToSet(jammer, "jammer")
    assert sd.can_detect(obs, far[0]) is False
    s.RemoveObjectFromSet("jammer")
    assert sd.can_detect(obs, far[0]) is True
    _per_call(obs, near + far, 20)                    # warm caches
    in_range = min(_per_call(obs, near, 200) for _ in range(3))
    beyond = min(_per_call(obs, far, 200) for _ in range(3))
    assert beyond <= 3.0 * in_range, (beyond, in_range)


def test_probe_branch_stays_within_budget():
    from tests.unit.test_sensor_probes import _probe_at
    s, obs, sensors = _observer_in_set(2000.0)
    for x in (3000.0, 6000.0, 9000.0):
        _probe_at(s, sensors, x)
    near = [_ship_at(s, "n%d" % i, 100.0 + i) for i in range(40)]
    far = [_ship_at(s, "f%d" % i, 9300.0 + i) for i in range(40)]  # reached by the 3rd probe only
    assert all(sd.can_detect(obs, x) for x in far)
    _per_call(obs, near + far, 20)
    in_range = min(_per_call(obs, near, 200) for _ in range(3))
    via_probe = min(_per_call(obs, far, 200) for _ in range(3))
    # Per-probe budget: the walk runs one full can_detect per probe it visits
    # (here all three), so its cost is the observer's call plus n_probes probe
    # calls. A flat 5x budget sat at the measured cost (~5.0x) and flaked.
    n_probes = 3
    assert via_probe <= 1.5 * (1 + n_probes) * in_range, (via_probe, in_range)
