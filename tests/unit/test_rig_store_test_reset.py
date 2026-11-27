"""The per-test reset (tests/conftest.py) clears articulated_part._BY_LEAF
before re-seeding the Bird of Prey fixture rig, so a leaf one test seeds
never reaches the next. The two tests run in file order: the first leaves a
leaf behind on purpose, the second must not see it."""
from engine.appc import articulated_part

import pytest
from tests.helpers import art_members

# The tests below read what an earlier one left: the gate tiers keep this
# file whole (tests/helpers/gate_tiers.is_ordered).
pytestmark = pytest.mark.ordered


def test_a_test_may_leave_a_leaf_behind():
    art_members.set_rig("zz_reset_probe", ())
    assert "zz_reset_probe" in articulated_part.snapshot()


def test_the_next_test_starts_without_it():
    assert "zz_reset_probe" not in articulated_part.snapshot()
    assert "birdofprey" in articulated_part.snapshot()   # fixture re-seeded
