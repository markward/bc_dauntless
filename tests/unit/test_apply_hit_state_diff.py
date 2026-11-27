"""_subsystem_state_flags + _diff_state.

Worst-new-flag priority: destroyed > disabled > None.
A flag transitioning False→True counts; True→True does not.
IsDamaged transitions are excluded from _diff_state — see combat.py for WHY.
"""
import pytest

# The deleted combat helpers, frozen with the hit they served (C runtime
# phase 2 Task 12): tests/helpers/oracle_apply_hit.py; the native hit's
# transition is held to them by tests/integration/test_native_damage_differential.py.
from tests.helpers.oracle_apply_hit import _subsystem_state_flags, _diff_state


class _Sub:
    """Configurable subsystem stub."""
    def __init__(self, damaged=False, disabled=False, destroyed=False):
        self._d = damaged
        self._x = disabled
        self._z = destroyed
    def IsDamaged(self):   return self._d
    def IsDisabled(self):  return self._x
    def IsDestroyed(self): return self._z


def test_flags_reads_all_three_methods():
    sub = _Sub(damaged=True, disabled=False, destroyed=True)
    assert _subsystem_state_flags(sub) == (True, False, True)


def test_flags_missing_methods_default_false():
    class Bare: pass
    assert _subsystem_state_flags(Bare()) == (False, False, False)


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
def test_diff_state_priority(before, after, expected):
    assert _diff_state(before, after) == expected
