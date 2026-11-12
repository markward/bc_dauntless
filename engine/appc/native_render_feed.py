"""Python side of the native render feed (native App layer, Stage 2; spec
docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md).

This module holds the scaffolding every per-ship render item shares: the
A/B switch, the getter gate that decides which ships a native item may
serve, and the per-item counts. The items themselves are filled in by
later tasks.

THE GETTER GATE (``python_ships``). Our design: an item runs natively for
a ship unless the Python body it replaces would call a method that the
ship's class (or the class of a subsystem the item reads) resolves from
OUTSIDE the engine package (a mod's subclass, a test's or tool's patch), or
that resolves to something other than what it did when the gate first saw
that class (patched since). Such a ship takes the item's Python path. It
reuses K2's helpers (native_combat._k2_foreign / _k2_resolution / _k2_same)
so "foreign" and "patched" mean the same thing in both places.
"""
from __future__ import annotations

import os
import sys

from engine.appc import native_combat

ITEMS = ("cloak", "running_lights", "ships", "glow", "emitters")

# Every method name an item's Python body calls on a ship or a subsystem.
# Each later task fills in its own entry.
ITEM_GETTERS: dict = {
    "cloak": ("GetTransitionFraction",),
    "running_lights": (),       # Task 4 fills this
    "ships": (),                # Task 5 fills this
    "glow": (),                 # Task 6 fills this
    "emitters": (),             # Task 7 fills this
}

# Our design: where an item's getters live. "ship" is the ship's own class;
# a name here is a ship method returning the subsystem whose class is read.
ITEM_SUBSYSTEM_READERS: dict = {
    "cloak": ("GetCloakingSubsystem",),
    "running_lights": (),
    "ships": (),
    "glow": (),
    "emitters": (),
}

_COUNT_KEYS = ("native_ships", "python_ships", "path_changes")
_counts: dict = {i: {k: 0 for k in _COUNT_KEYS} for i in ITEMS}
_path: dict = {}            # (id(ship), item) -> last path was native
_logged: set = set()
_seen: dict = {}            # (item, cls) -> (foreign, resolution)


def enabled() -> bool:
    """Our design: the A/B switch; on unless DAUNTLESS_NATIVE_RENDER_FEED=0."""
    return os.environ.get("DAUNTLESS_NATIVE_RENDER_FEED") != "0"


def _class_is_python(item: str, cls) -> bool:
    names = ITEM_GETTERS[item]
    if not names:
        return False
    hit = _seen.get((item, cls))
    if hit is None:
        foreign = any(native_combat._k2_foreign(getattr(cls, n, None))
                      for n in names)
        hit = _seen[(item, cls)] = (
            foreign, native_combat._k2_resolution(cls, names))
        return foreign
    if hit[0]:
        return True
    return not native_combat._k2_same(cls, hit[1])


def python_ships(item: str, ships) -> set:
    """The ships of `ships` that must take `item`'s Python path (see the
    module docstring)."""
    out = set()
    if not ITEM_GETTERS[item]:
        return out
    readers = ITEM_SUBSYSTEM_READERS[item]
    for ship in ships:
        if _class_is_python(item, type(ship)):
            out.add(ship)
            continue
        for r in readers:
            get = getattr(ship, r, None)
            sub = get() if get is not None else None
            if sub is not None and _class_is_python(item, type(sub)):
                out.add(ship)
                break
    return out


def note_path(ship, item: str, native: bool) -> bool:
    """Record which path `item` took for `ship` this frame. True on a
    change from the last frame's path (the caller resets that item's
    state); the first sighting is not a change. Counts the change; logs
    once per ship when a ship is on the Python path."""
    key = (id(ship), item)
    prev = _path.get(key)
    _path[key] = native
    c = _counts[item]
    c["native_ships" if native else "python_ships"] += 1
    if not native and key not in _logged:
        _logged.add(key)
        sys.stderr.write("[native-render-feed] %s: Python path for %r\n"
                         % (item, ship))
    if prev is None or prev == native:
        return False
    c["path_changes"] += 1
    return True


def counts() -> dict:
    return {i: dict(c) for i, c in _counts.items()}


def reset_counts() -> None:
    for c in _counts.values():
        for k in _COUNT_KEYS:
            c[k] = 0
    _path.clear()
    _logged.clear()


def reset_seen() -> None:
    """Forget the classes first seen (test isolation)."""
    _seen.clear()
