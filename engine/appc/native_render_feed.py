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

# Every method name an item's Python body calls on a ship or a subsystem
# (spec §6 call 9; pinned against the bodies by
# tests/integration/test_native_render_feed_differential.py). Each later
# task fills in its own entry.
ITEM_GETTERS: dict = {
    # host_loop._cloak_decision_python
    "cloak": ("GetCloakingSubsystem", "GetTransitionFraction", "IsCloaked"),
    # host_loop._running_level_python + running_lights.level_for +
    # subsystem_glow.glow_state
    "running_lights": ("GetCloakingSubsystem", "GetTransitionFraction",
                       "IsDying", "IsDead", "GetPowerSubsystem",
                       "IsDestroyed", "IsDisabled"),
    "ships": (),                # Task 5 fills this
    "glow": (),                 # Task 6 fills this
    "emitters": (),             # Task 7 fills this
}

# Our design: where an item's getters live. "ship" is the ship's own class;
# a name here is a ship method returning the subsystem whose class is read.
ITEM_SUBSYSTEM_READERS: dict = {
    "cloak": ("GetCloakingSubsystem",),
    "running_lights": ("GetCloakingSubsystem", "GetPowerSubsystem"),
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


def forget(ship) -> None:
    """`ship` left the render roster: drop its last paths, so an object
    that later reuses its id() starts as a first sighting."""
    k = id(ship)
    for item in ITEMS:
        _path.pop((k, item), None)
        _logged.discard((k, item))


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


# ── Items C and D: cloak visibility and running-light levels (Task 4) ───────
#
# Neither item keeps per-ship state across frames (the cloak hide is a
# per-frame hull_visibility reason; a level is a pure read), so a path
# change needs no reset: note_path only counts it (spec §6 call 8).


def _live() -> bool:
    """The mirror is live (native_combat._enabled: every row pushed) and
    the bindings are current."""
    return (native_combat._enabled and native_combat._h is not None
            and hasattr(native_combat._h, "render_feed_cloak"))


def _split(item, pairs, force_python=()):
    """`pairs` [(ship, iid)] -> (rows [(handle, iid)], python [(ship, iid)]),
    each in `pairs` order. Row-less ships, ships the getter gate sends to
    Python and iids in `force_python` are Python."""
    slot = native_combat.slot
    rows, python, rowed = [], [], []
    for ship, iid in pairs:
        h = slot(ship) if iid not in force_python else None
        if h is None:
            python.append((ship, iid))
        else:
            rowed.append((ship, iid, h))
    gated = python_ships(item, [s for s, _i, _h in rowed]) if rowed else ()
    for ship, iid, h in rowed:
        if ship in gated:
            python.append((ship, iid))
        else:
            rows.append((h, iid))
    return rows, python


def cloak(pairs, player):
    """Item C over `pairs` [(ship, iid)] (roster order, scope-hidden ships
    already left out). Returns None when the native path is off (the caller
    runs the Python body for every ship), else (decided, python): `decided`
    {iid: (frac, pushed)} for every natively answered ship whose cloak is
    engaged (frac > 0), and `python` the [(ship, iid)] the caller must run
    the Python body for."""
    if not enabled():
        return None
    if not _live():
        for ship, _iid in pairs:
            note_path(ship, "cloak", False)
        return {}, list(pairs)
    rows, python = _split("cloak", pairs)
    ph = native_combat.slot(player) if player is not None else None
    push, hide, fallback = native_combat._h.render_feed_cloak(
        rows, -1 if ph is None else ph)
    decided = {iid: (frac, True) for iid, frac in push}
    for iid in hide:
        if iid not in decided:
            # Hidden and not pushed: a fully cloaked non-player, whose
            # GetTransitionFraction is exactly 1.0 (CLOAKED).
            decided[iid] = (1.0, False)
    native = {iid for _h, iid in rows}
    if fallback:
        native.difference_update(fallback)
        by_iid = {iid: ship for ship, iid in pairs}
        python.extend((by_iid[i], i) for i in fallback)
    for ship, iid in pairs:
        note_path(ship, "cloak", iid in native)
    return decided, python


def running_levels(pending, cloak_fracs, now, force_python=()):
    """Item D over `pending` [(ship, iid, phase)]. Returns None when the
    native path is off, else (levels, python): `levels` {iid: level} for
    the natively answered ships, `python` the [(ship, iid, phase)] the
    caller must run the Python body for. Every ship runs Python when
    `cloak_fracs` is None (the native item needs this frame's cloak item
    fractions) or the dev-only forced glow preview is on (OUR design: that
    preview is subsystem_glow.glow_state's, read in Python)."""
    if not enabled():
        return None
    from engine import dev_light_preview
    if (cloak_fracs is None or not _live()
            or dev_light_preview.forced_glow_state() is not None):
        for ship, _iid, _ph in pending:
            note_path(ship, "running_lights", False)
        return {}, list(pending)
    phase_of = {iid: (ship, ph) for ship, iid, ph in pending}
    rows, python = _split("running_lights",
                          [(ship, iid) for ship, iid, _ph in pending],
                          force_python)
    levels, fallback = native_combat._h.render_feed_running_levels(
        [(h, iid, phase_of[iid][1]) for h, iid in rows], cloak_fracs, now)
    out = dict(levels)
    py = [(ship, iid, phase_of[iid][1]) for ship, iid in python]
    py.extend((phase_of[i][0], i, phase_of[i][1]) for i in fallback)
    for ship, iid, _ph in pending:
        note_path(ship, "running_lights", iid in out)
    return out, py
