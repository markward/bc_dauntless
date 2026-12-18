"""The radial profile's concealment term in ``concealment_at``:
``max(local, min(sensors(r) * full_concealment, cap))``
(docs/superpowers/specs/2026-09-23-radial-system-profile-design.md).

Answered by the native kernel for a REAL ship in a REAL mapped region:
Vesuvi 4, built by its own SDK module, whose set the system map anchors
122000 GU from the star -- the kernel reads the profile from the set's
pushed frame, so nothing here patches ``profile.locate``. The ship's LOCAL
MetaNebula density (Vesuvi 4 has a real cloud) is pinned through the
kernel's test seam (tests/helpers/sensor_scene.py set_local_density), so
each test isolates the profile term or sets the two against each other.

The combine's arithmetic on a hand-built profile (a term under the cap, the
larger of local and profile, an unmapped set, full sensors at any
full_concealment) is the kernel's own gtest:
native/tests/combat/sensor_detect_test.cc
SensorDetect.ConcealmentCombinesTheTestLocalValueWithTheProfileTerm and
SensorDetect.ProfileTermClippedByCap.
"""
import _dauntless_host as _h
import pytest

from engine.appc import sensor_detection as sd
from engine.appc.sets import SetClass
from engine.appc.ships import ShipClass
from engine.systems import profile as P
from tests.helpers.native_push import setattr_pushed
from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
from tests.helpers.sensor_scene import set_local_density

# Every sensor query here is answered by the native kernel.
pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

# E3M2_Vesuvi4_P.py places the "Berkeley Start" waypoint at this set-local
# offset; Vesuvi 4's region anchor sits at (0, 122000, 0) from the star.
_BERKELEY_START_LOCAL = (-17.990969, -52.041687, -11.675355)


def _vesuvi4():
    import Systems.Vesuvi.Vesuvi4 as vesuvi4
    vesuvi4.Initialize()
    return vesuvi4.GetSet()


def _ship_in(pSet, name, at):
    ship = ShipClass()
    ship.SetName(name)
    ship.SetTranslateXYZ(*at)
    pSet.AddObjectToSet(ship, name)
    return ship


def _term(ship) -> float:
    """The UNCAPPED profile term where `ship` is: the Python's own reading
    of the map (profile.locate), which the kernel must agree with."""
    found = P.locate(ship)
    assert found is not None and found[0] is not None, "not a mapped region"
    prof, r = found
    return P.evaluate(prof, r).sensors * prof.full_concealment


@pytest.fixture
def berkeley():
    """A real ship at E3M2's Berkeley Start, its local density pinned 0."""
    ship = _ship_in(_vesuvi4(), "Berkeley", _BERKELEY_START_LOCAL)
    set_local_density(ship, 0.0)
    return ship


def _below_the_cap(pSet):
    """A real ship in `pSet` where the profile term is well inside
    (0, cap): found along the region's radial axis, not assumed."""
    ship = _ship_in(pSet, "Probe", (0.0, 0.0, 0.0))
    cap = sd.PROFILE_CONCEALMENT_CAP
    for k in range(-400, 401):
        ship.SetTranslateXYZ(3.5, 250.0 * k, -1.25)
        if 0.02 < _term(ship) < cap - 0.02:
            set_local_density(ship, 0.0)
            return ship
    pytest.fail("no point of Vesuvi 4's radial axis has a profile term "
                "inside (0, cap)")


def test_profile_concealment_applies_with_no_local_nebula():
    ship = _below_the_cap(_vesuvi4())
    term = _term(ship)
    assert 0.0 < term < sd.PROFILE_CONCEALMENT_CAP          # under the cap
    assert sd.concealment_at(ship).hex() == term.hex()


def test_the_larger_of_local_and_profile_wins():
    ship = _below_the_cap(_vesuvi4())
    term = _term(ship)
    set_local_density(ship, term + 0.1)
    assert sd.concealment_at(ship).hex() == (term + 0.1).hex()
    set_local_density(ship, term / 2.0)
    assert sd.concealment_at(ship).hex() == term.hex()


def test_unmapped_object_gets_no_profile_concealment():
    ship = _ship_in(SetClass(), "Nowhere", (0.0, 122000.0, 0.0))
    assert P.locate(ship) is None
    assert sd.concealment_at(ship) == 0.0
    set_local_density(ship, 0.3)
    assert sd.concealment_at(ship) == 0.3                   # local alone


def test_profile_alone_never_breaks_lock_at_e3m2_berkeley_start(berkeley):
    # Final review #1: sensors(r) * C_V reached >= LOCK_BREAK_T across the
    # Vesuvi cloud band, making E3M2's ships and the player mutually blind.
    assert _term(berkeley) >= sd.LOCK_BREAK_T   # the uncapped term would break lock
    conceal = sd.concealment_at(berkeley)
    assert conceal == sd.PROFILE_CONCEALMENT_CAP
    assert conceal < sd.LOCK_BREAK_T
    # ... so a ship beside it still sees it, and no lock is broken.
    watcher = _ship_in(berkeley.GetContainingSet(), "Watcher",
                       (-17.0, -42.0, -11.0))
    assert sd.can_detect(watcher, berkeley) is True
    assert _h.sensor_latched(watcher, berkeley) is False


def test_local_fbm_at_lock_break_still_wins_over_the_capped_profile(berkeley):
    local = sd.LOCK_BREAK_T + 0.05
    set_local_density(berkeley, local)
    assert sd.concealment_at(berkeley).hex() == local.hex()
    watcher = _ship_in(berkeley.GetContainingSet(), "Watcher",
                       (-17.0, -42.0, -11.0))
    assert sd.can_detect(watcher, berkeley) is False        # the cloud hides
    assert _h.sensor_latched(watcher, berkeley) is True


def test_developer_conceal_cap_dial_overrides_the_constant(monkeypatch,
                                                           berkeley):
    import _dauntless_host as _h
    from engine import dev_nebula_dials
    assert _term(berkeley) > sd.PROFILE_CONCEALMENT_CAP > 0.15
    monkeypatch.setattr(_h, "developer_mode", False, raising=False)
    setattr_pushed(monkeypatch, dev_nebula_dials, "_dials",
                   dict(dev_nebula_dials.DEFAULTS, conceal_cap=0.15))
    # The dial is read only under --developer: the C flag
    # (_dauntless_host.developer_mode), which the globals table reads.
    assert sd.concealment_at(berkeley) == sd.PROFILE_CONCEALMENT_CAP
    setattr_pushed(monkeypatch, _h, "developer_mode", True)
    assert sd.concealment_at(berkeley) == 0.15
    setattr_pushed(monkeypatch, _h, "developer_mode", False)
    assert sd.concealment_at(berkeley) == sd.PROFILE_CONCEALMENT_CAP
