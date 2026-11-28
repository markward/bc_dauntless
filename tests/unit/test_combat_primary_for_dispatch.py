"""The hit's primary subsystem for HIT_PRESENT (damage.cc, the deleted
combat._pick_primary_subsystem_for_dispatch's rule): the subsystem the
splash reached with the highest weight, ties broken by walk order, or None
when it reached none.

Used to give hit_feedback.dispatch a single subsystem + transition even
though splash allocation damages many subsystems per hit.

Each hit goes through combat.apply_hit, THE DAMAGE ENTRY (native), on a
real ship (tests/helpers/hit_ship.py, its subsystems in walk order), the
primary read off the hit's presentation. Hygiene slice 2.7 retired the
frozen helper these used to pin (tests/helpers/oracle_apply_hit.py). The
native tie: damage_test.cc OverlapsAreDamagedInMountOrderAndTheFirstOfATieIsPrimary.
"""
from engine.appc import effect_queue
from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from tests.helpers import hit_ship

_R_SUB = 0.1
_R_HIT = 0.15           # the default phaser splash radius


def _at(weight):
    """The distance from the hit at which a subsystem of radius _R_SUB has
    splash `weight` (0 < weight < 1)."""
    return _R_SUB + _R_HIT - weight * _R_HIT


def _primary(monkeypatch, subsystems):
    """The primary subsystem's name (None: no primary) of one hit at the
    origin on a ship carrying `subsystems` ((name, position) each)."""
    from tests.helpers.hit_present_spy import observe
    calls = observe(monkeypatch)
    ship, _hull, _subs = hit_ship.ship(
        [(name, pos, _R_SUB) for name, pos in subsystems])
    apply_hit(ship, 10.0, TGPoint3(0.0, 0.0, 0.0), source=None)
    effect_queue.boundary()             # the tick boundary
    [kw] = calls.hits
    sub = kw["subsystem"]
    return None if sub is None else sub.GetName()


def test_returns_highest_weight_candidate(monkeypatch):
    allocations = [("sensors", (_at(0.3), 0.0, 0.0)),
                   ("warp_core", (0.0, _at(0.9), 0.0)),
                   ("impulse", (0.0, 0.0, _at(0.5)))]
    assert _primary(monkeypatch, allocations) == "warp_core"


def test_ties_resolved_by_first_in_list(monkeypatch):
    allocations = [("sensors", (_at(0.7), 0.0, 0.0)),
                   ("warp_core", (0.0, _at(0.7), 0.0))]
    assert _primary(monkeypatch, allocations) == "sensors"


def test_empty_allocations_returns_none(monkeypatch):
    assert _primary(monkeypatch, []) is None


def test_all_zero_weights_returns_none(monkeypatch):
    # At the edge of the combined sphere (d = r_sub + r_hit): weight 0, so
    # the splash reaches neither.
    allocations = [("sensors", (_R_SUB + _R_HIT, 0.0, 0.0)),
                   ("warp_core", (0.0, _R_SUB + _R_HIT, 0.0))]
    assert _primary(monkeypatch, allocations) is None
