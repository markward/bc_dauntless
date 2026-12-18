"""The hit's subsystem transition (HIT_PRESENT's sub_transition; damage.cc
diff_state, the deleted combat._subsystem_state_flags + _diff_state's rule).

Worst-new-flag priority: destroyed > disabled > None.
A flag transitioning False→True counts; True→True does not.
IsDamaged transitions are excluded: IsDamaged flips on every subsystem's
first damage, which would promote every first hit to CRITICAL.

Each case is one hit through combat.apply_hit, THE DAMAGE ENTRY (native),
on a real subsystem (tests/helpers/hit_ship.py: max 100, disabled at half)
brought to the `before` flags, the hit taking it to the `after` flags (an
invincible subsystem when they are the same and the subsystem undamaged).
Hygiene slice 2.7 retired the frozen helpers these used to pin
(tests/helpers/oracle_apply_hit.py). Their rule that a duck-typed fake's
missing methods read False has no subject left: the entry refuses a
row-less fake (damage_refusals ``no_row``;
tests/unit/test_stage3e_rowless_refusals.py
test_forgotten_ship_is_refused_everywhere).
"""
import pytest

from engine.appc import effect_queue
from engine.appc.combat import apply_hit
from engine.appc.math import TGPoint3
from tests.helpers import hit_ship

#: (IsDamaged, IsDisabled, IsDestroyed) -> a condition of 100 with them.
_CONDITION = {
    (False, False, False): 100.0,
    (True, False, False): 80.0,
    (True, True, False): 40.0,
    (True, True, True): 0.0,
}


def _transition(monkeypatch, before, after):
    from tests.helpers.hit_present_spy import observe
    ship, _hull, (sub,) = hit_ship.ship([("Sensors", (0.0, 1.0, 0.0), 1.0,
                                          100.0)])
    sub.SetDisabledPercentage(0.5)
    sub.SetCondition(_CONDITION[before])
    effect_queue.boundary()             # the scripted write's entries
    damage = _CONDITION[before] - _CONDITION[after]
    if damage == 0.0:
        damage = 10.0
        if before == after and _CONDITION[before] > 0.0:
            sub.SetInvincible(1)        # struck, its condition kept
    # Each state's flags, as the subsystem reads them (IsDamaged reads 0 at
    # zero condition; the rule never reads it).
    flags = (bool(sub.IsDisabled()), bool(sub.IsDestroyed()))
    assert flags == before[1:]
    if sub.GetCondition() > 0.0:        # IsDamaged shows only above zero
        assert bool(sub.IsDamaged()) == before[0]
    calls = observe(monkeypatch)
    apply_hit(ship, damage, TGPoint3(0.0, 1.0, 0.0), source=None)
    effect_queue.boundary()             # the tick boundary
    assert (bool(sub.IsDisabled()), bool(sub.IsDestroyed())) == after[1:]
    if sub.GetCondition() > 0.0:
        assert bool(sub.IsDamaged()) == after[0]
    [kw] = calls.hits
    assert kw["subsystem"] is sub
    return kw["sub_transition"]


@pytest.mark.parametrize(
    "before,after,expected",
    [
        # No change.
        ((False, False, False), (False, False, False), None),
        ((True,  False, False), (True,  False, False), None),
        # Healthy → damaged. Now None — IsDamaged is no longer a CRITICAL trigger.
        ((False, False, False), (True,  False, False), None),
        # Damaged → disabled (damaged stays True).
        ((True,  False, False), (True,  True,  False), "disabled"),
        # Disabled → destroyed.
        ((True,  True,  False), (True,  True,  True),  "destroyed"),
        # Multiple flags flipping at once — pick the worst NEW one.
        ((False, False, False), (True,  True,  False), "disabled"),
        ((False, False, False), (True,  True,  True),  "destroyed"),
        # Pre-existing damaged, jump straight to destroyed in one tick.
        ((True,  False, False), (True,  True,  True),  "destroyed"),
        # Already destroyed, no further transition possible.
        ((True,  True,  True),  (True,  True,  True),  None),
    ],
)
def test_diff_state_priority(monkeypatch, before, after, expected):
    assert _transition(monkeypatch, before, after) == expected
