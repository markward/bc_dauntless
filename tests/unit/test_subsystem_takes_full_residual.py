"""Every overlapping subsystem takes the FULL post-shield damage, not a share.

BC offers each subsystem inside the splash the full damage and sums the
residuals; we applied a distance-weighted share instead. Named as a real
divergence, deliberately deferred, in
``docs/superpowers/specs/2026-08-16-shield-system-redesign-design.md`` 12.

⚠️ **Evidence grade.** The BC side is a `reviewed-not-tested` binary reading —
the routine was read, never executed — and that same spec records that our own
probe q05 data is **non-discriminating** between the two models. What tips it
is Mark's live observation (2026-08-20) that Dauntless shows less subsystem
damage than it should. Do not cite this as measured BC behaviour.

**Measured before changing anything**, sampling 200k hull hits against the real
Galaxy hardpoint (34 subsystems carrying both a position and a radius):

    hits overlapping NO subsystem   58.2%   (phaser r_hit = 0.15 GU)
    mean subsystems overlapped      0.64
    of overlaps, already weight 1.0 62%
    full-damage model vs current    1.26x

So the weighted share was never the main reason subsystem damage is scarce:
the weight is clamped to 1.0 for any hit inside the subsystem's own radius, and
only falls off in the thin shell between ``r_sub`` and ``r_sub + r_hit``. The
dominant factor is the ~59% of hits that overlap nothing at all, because the
catchment is tiny against the hull. This change is a fidelity fix worth ~25%,
not a fix for the scarcity.
"""
import pytest

# Every hit goes through combat.apply_hit, THE DAMAGE ENTRY (native,
# damage.h), on a real ship (tests/helpers/hit_ship.py: a bare ShipClass,
# never ShipClass_Create, which pre-populates ten subsystems at the origin
# with radius 0, every one of which overlaps a splash centred there -- which
# silently made an earlier draft of these tests measure ten subsystems
# instead of the two under test). Hygiene slice 2.7 retired the frozen
# Python reference these used to pin on duck-typed fakes
# (tests/helpers/oracle_apply_hit.py).
from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from engine.appc import effect_queue
from tests.helpers import hit_ship

_CONDITION = 100000.0


def _ship_with(subs):
    """A ship with a hull and one subsystem per (name, position, radius),
    each of condition 100000, unshielded: damage reaches the subsystems."""
    ship, _hull, _subs = hit_ship.ship(
        [(n, p, r, _CONDITION) for n, p, r in subs], hull_max=_CONDITION)
    return ship


def _hit(ship, *args, **kw):
    """Every (subsystem_name, amount) the hit dealt, by condition."""
    before = hit_ship.conditions(ship)
    apply_hit(ship, *args, **kw)
    return list(hit_ship.taken(before, hit_ship.conditions(ship)).items())


def test_two_overlapping_subsystems_each_take_the_full_damage():
    """Not half each. BC offers the full damage to every subsystem in the
    splash and sums the residuals."""
    ship = _ship_with([("Alpha", (0.0, 0.0, 0.0), 0.25),
                       ("Beta", (0.05, 0.0, 0.0), 0.25)])

    calls = _hit(ship, 400.0, TGPoint3(0.0, 0.0, 0.0), source=None,
                 splash_radius=0.15)

    got = {n: amt for n, amt in calls if n in ("Alpha", "Beta")}
    assert got == {"Alpha": pytest.approx(400.0), "Beta": pytest.approx(400.0)}


def test_a_subsystem_in_the_falloff_shell_also_takes_the_full_damage():
    """The actual behaviour change. Inside its own radius a subsystem already
    got weight 1.0; it is the outer shell (r_sub .. r_sub + r_hit) that was
    scaled down, and 38% of real overlaps land there."""
    r_sub, r_hit = 0.25, 0.15
    d = r_sub + 0.5 * r_hit          # weight was (r_sub + r_hit - d)/r_hit = 0.5
    ship = _ship_with([("Far", (d, 0.0, 0.0), r_sub)])

    calls = _hit(ship, 400.0, TGPoint3(0.0, 0.0, 0.0), source=None,
                 splash_radius=r_hit)

    assert [amt for n, amt in calls if n == "Far"] == [pytest.approx(400.0)]


def test_a_subsystem_outside_the_splash_still_takes_nothing():
    """The overlap test is unchanged — only the AMOUNT moved. This is the
    guard that the change did not turn into 'everything takes everything'."""
    ship = _ship_with([("Near", (0.0, 0.0, 0.0), 0.25),
                       ("Outside", (0.45, 0.0, 0.0), 0.25)])  # d > r_sub + r_hit

    calls = _hit(ship, 400.0, TGPoint3(0.0, 0.0, 0.0), source=None,
                 splash_radius=0.15)

    assert [n for n, _ in calls if n == "Outside"] == []
    assert [n for n, _ in calls if n == "Near"] == ["Near"]


def test_the_vfx_primary_subsystem_is_still_the_closest_one(monkeypatch):
    """The hit's primary subsystem (damage.cc: the highest splash weight,
    the first of a tie) ranks on the splash WEIGHT, which still varies with
    distance even though the damage no longer does. If the
    weight stopped being recorded, the impact VFX would start naming an
    arbitrary subsystem."""
    from tests.helpers.hit_present_spy import observe
    calls = observe(monkeypatch)      # HIT_PRESENT's inputs (native, D5)

    ship = _ship_with([("Edge", (0.35, 0.0, 0.0), 0.25),    # deliberately
                       ("Close", (0.0, 0.0, 0.0), 0.25)])   # not in distance order

    apply_hit(ship, 400.0, TGPoint3(0.0, 0.0, 0.0), source=None,
              splash_radius=0.15)
    effect_queue.boundary()             # the tick boundary

    [kw] = calls.hits
    assert kw["subsystem"] is not None
    assert kw["subsystem"].GetName() == "Close"


def test_absorbed_subsystem_total_sums_the_full_amounts(monkeypatch):
    """What hit_feedback receives, and what severity classification reads."""
    from tests.helpers.hit_present_spy import observe
    calls = observe(monkeypatch)      # HIT_PRESENT's inputs (native, D5)

    ship = _ship_with([(f"S{i}", (0.02 * i, 0.0, 0.0), 0.25)
                       for i in range(3)])

    apply_hit(ship, 400.0, TGPoint3(0.0, 0.0, 0.0), source=None,
              splash_radius=0.15)
    effect_queue.boundary()             # the tick boundary

    [kw] = calls.hits
    assert kw["absorbed_subsystem"] == pytest.approx(3 * 400.0)
