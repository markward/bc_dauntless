"""Physical parents: the single answer to "which mesh part is this authored
property on".

A property may carry an explicit `SetPhysicalParent(name)`. When it does and
the model has that part, that wins; otherwise the geometric rule
(`part_severance.part_for_mount`) answers. Spec section 5.

The preview overlay lets the Ship Property Viewer show an unsaved choice
live: `(leaf, property name) -> name | None` (None means Auto).

THE RULE IS C (C runtime phase 2 Task 16; native/src/host/
articulation_native.h THE ATTRIBUTION TABLE): explicit_parent, is_missing,
part_for_property, source_for and the preview overlay (with the
missing-part warning, once per (leaf, part)) are bound to their C functions.
A native property's name and physical parent are read from its record,
never a patch of GetName / GetPhysicalParent. Every change of the overlay
bumps the part-slot generation (native_combat).
"""
from typing import NamedTuple, Optional

import _dauntless_host as _h


class PropRef(NamedTuple):
    """A name plus baked physical parent, where no property object is in hand."""
    name: str
    baked: Optional[str]

    def GetName(self):
        return self.name

    def GetPhysicalParent(self):
        return self.baked


def _has_parent_api(obj):
    # type(), not hasattr on the instance: the class answers whether the
    # API is there (before Stage 4d a catch-all made hasattr vacuously true).
    return hasattr(type(obj), "GetPhysicalParent")


def property_of(obj):
    """The property object carrying `obj`'s physical parent, or None when it
    has none to give (a test double, a subsystem with no property): None
    takes the geometric rule unchanged."""
    getter = getattr(obj, "GetProperty", None)
    if getter is not None:
        prop = getter()
        if prop is not None:
            return prop if _has_parent_api(prop) else None
    return obj if _has_parent_api(obj) else None


#: The overlay's choice for `prop`'s name, else `prop.GetPhysicalParent()`.
explicit_parent = _h.art_explicit_parent
#: The leaf has derived part boxes and `name` is none of them.
is_missing = _h.art_is_missing
#: (leaf, prop, point, iid=None): `prop`'s SET physical parent when the
#: model has it, else the geometric rule (part_severance.part_for_mount);
#: prop None is that rule.
part_for_property = _h.art_part_for_property
#: "auto" (no parent), "set", or "missing" (a parent the model lacks).
source_for = _h.art_source_for
#: The SPV's overlay for a leaf: {property name: part name | None}.
set_preview = _h.art_set_preview


def clear_preview(leaf=None):
    """Drop the overlay for `leaf`, or every leaf's (None)."""
    _h.art_clear_preview(leaf)


#: The overlay and the warned set gone (tests/conftest.py's per-test reset).
reset = _h.art_parents_reset
