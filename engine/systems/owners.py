"""Owner tags: which engine module made a world object, and under what key.

A module that places objects of its own into BC's world (home stations today)
registers an `Owner` here and tags each object it builds with
`(owner name, key)`. Anything that later has to rebuild the world -- a battle
restore -- asks `owner_of(obj)` and hands the object back to its maker instead
of guessing how it was made.

An owner that restores its own objects after a battle (the Tau Ceti
shuttles: a battle-damaged shuttle goes back DOCKED, out of the world) sets
`restores_after_battle = True`; the battle restore then neither records nor
rebuilds those objects, it only keeps them out of BC's end-of-battle sweep.

The tag lives in the object's `__dict__` and is only ever read from there
(written when TGObject's catch-all `__getattr__`, removed in Stage 4d,
answered unknown names with a truthy stub that made an untagged object look
owned).
"""
from __future__ import annotations

from typing import Protocol

_TAG_ATTR = "_dauntless_owner"

_owners: dict = {}


class Owner(Protocol):
    name: str

    def rebuild(self, old, record) -> object | None:
        """Build a replacement for `old` from `record`; the new object, or
        None when there is nothing to build."""

    def after_rebuild(self, new, record) -> None:
        """Called once `new` has replaced the old object."""


def register(owner) -> None:
    """Register `owner` under `owner.name`; the same name again replaces the
    entry, so a module reload is safe."""
    _owners[owner.name] = owner


def get(name: str):
    return _owners.get(name)


def tag(obj, owner_name: str, key) -> None:
    """The only writer of the tag."""
    obj.__dict__[_TAG_ATTR] = (owner_name, key)


def restores_after_battle(obj) -> bool:
    """`obj` is owned, and its owner restores it after a battle itself."""
    owned = owner_of(obj)
    return owned is not None and \
        getattr(owned[0], "restores_after_battle", False) is True


def owner_of(obj):
    """`(owner, key)` for a tagged object whose owner is registered, else None."""
    tagged = obj.__dict__.get(_TAG_ATTR)
    if tagged is None:
        return None
    owner_name, key = tagged
    owner = _owners.get(owner_name)
    if owner is None:
        return None
    return owner, key
