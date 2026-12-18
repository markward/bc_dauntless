"""WeaponSystem parents aggregate their children's damage state.

Locked semantics (combat damage pipeline roadmap):
  IsDamaged   = self._damaged or any(c.IsDamaged() or c.IsDestroyed() for c in children)
  IsDisabled  = bool(children) and all(child.IsDisabled()  for child in children)
  IsDestroyed = self._destroyed or (bool(children) and all(c.IsDestroyed() for c in children))

The destroyed-implies-damaged term is required because
ShipSubsystem.IsDamaged returns 0 at condition=0 (its check is
0 < condition < max). The explicit-flag overrides on _damaged /
_destroyed preserve the ShipSubsystem.SetDamaged/SetDestroyed
contract.

Empty-children parents report all zeros (no hardpoints == no row).
Run for all four WeaponSystem subclasses to confirm the override on the
base class flows through every concrete weapon system.
"""
from tests.helpers import sub_members as _sm
import pytest

from engine.appc.subsystems import (
    PhaserBank, PhaserSystem, PulseWeapon, PulseWeaponSystem,
    TorpedoSystem, TorpedoTube, TractorBeam, TractorBeamSystem,
)


# (parent_cls, child_cls) pairs covering every WeaponSystem subclass.
WEAPON_FAMILIES = [
    (PhaserSystem, PhaserBank),
    (TorpedoSystem, TorpedoTube),
    (PulseWeaponSystem, PulseWeapon),
    (TractorBeamSystem, TractorBeam),
]


def _make_child(cls, name, max_condition=100.0, condition=None,
                disabled_percentage=0.25):
    child = cls(name)
    _sm.put(child, _max_condition=float(max_condition))
    _sm.put(child, _condition=float(condition if condition is not None
                             else max_condition))
    _sm.put(child, _disabled_percentage=float(disabled_percentage))
    return child


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_empty_children_all_zero(parent_cls, child_cls):
    parent = parent_cls("Parent")
    assert parent.IsDamaged() == 0
    assert parent.IsDisabled() == 0
    assert parent.IsDestroyed() == 0


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_any_damaged_child_makes_parent_damaged(parent_cls, child_cls):
    parent = parent_cls("Parent")
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=50.0))
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=100.0))
    assert parent.IsDamaged() == 1
    assert parent.IsDisabled() == 0
    assert parent.IsDestroyed() == 0


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_all_disabled_children_make_parent_disabled(parent_cls, child_cls):
    parent = parent_cls("Parent")
    # disabled_percentage 0.25 means condition <= 25.0 == disabled.
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=10.0))
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=20.0))
    assert parent.IsDisabled() == 1
    assert parent.IsDamaged() == 1
    assert parent.IsDestroyed() == 0
    # Add a healthy sibling: parent flips back to not-disabled.
    parent.AddChildSubsystem(_make_child(child_cls, "C", condition=100.0))
    assert parent.IsDisabled() == 0


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_all_destroyed_children_make_parent_destroyed(parent_cls, child_cls):
    parent = parent_cls("Parent")
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=0.0))
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=0.0))
    assert parent.IsDestroyed() == 1
    assert parent.IsDisabled() == 1
    assert parent.IsDamaged() == 1
    # Add a healthy sibling: parent flips back to not-destroyed.
    parent.AddChildSubsystem(_make_child(child_cls, "C", condition=100.0))
    assert parent.IsDestroyed() == 0


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_mixed_damaged_and_destroyed(parent_cls, child_cls):
    parent = parent_cls("Parent")
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=50.0))  # damaged
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=0.0))   # destroyed
    assert parent.IsDamaged() == 1
    assert parent.IsDestroyed() == 0   # not ALL destroyed
    assert parent.IsDisabled() == 0    # not ALL disabled


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_set_damaged_overrides_healthy_children(parent_cls, child_cls):
    """SetDamaged(True) on the parent must take effect even when every
    child is healthy. Preserves the ShipSubsystem.SetDamaged contract
    (an explicit flag the engine / tests / mission scripts can force)."""
    parent = parent_cls("Parent")
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=100.0))
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=100.0))
    assert parent.IsDamaged() == 0
    parent.SetDamaged(True)
    assert parent.IsDamaged() == 1
    parent.SetDamaged(False)
    assert parent.IsDamaged() == 0


@pytest.mark.parametrize("parent_cls,child_cls", WEAPON_FAMILIES)
def test_set_destroyed_overrides_healthy_children(parent_cls, child_cls):
    """SetDestroyed(True) on the parent must take effect even when every
    child is healthy. Preserves the ShipSubsystem.SetDestroyed contract."""
    parent = parent_cls("Parent")
    parent.AddChildSubsystem(_make_child(child_cls, "A", condition=100.0))
    parent.AddChildSubsystem(_make_child(child_cls, "B", condition=100.0))
    assert parent.IsDestroyed() == 0
    parent.SetDestroyed(True)
    assert parent.IsDestroyed() == 1
    parent.SetDestroyed(False)
    assert parent.IsDestroyed() == 0
