"""The ArticulatedPartProperty template -- a ship part that moves or comes off.

A BC property template like any other, because a hardpoint file is nothing but
`X = App.Something_Create(name); X.SetAnchor(...); X.SetStatePose(...);
RegisterLocalTemplate(X)`. Choosing that shape means a modded ship can carry
its own rig in its own hardpoint file with no second format, and that
`hardpoint_overrides.py` can carry it for stock ships with no new file. See
spec section 2.2.

`SetAnchor`/`SetTransitionSeconds`/`SetStatePose`/`SetBreakFraction` are the
current authoring surface (spec §3, §6). The legacy `SetPivot`/`SetAxis`/
`SetStateAngle`/`SetDetachFraction` calls are still accepted and read: a
state with a legacy angle but no `SetStatePose` for that state converts
through the hinge at read time.

The template NAME is the NIF node name. One string, and the same key `find()`
already uses. A node named identically to a subsystem would collide in
FindByName; no stock ship does this. Accepted, not designed around.

THE TEMPLATE AND THE STORE ARE C (C runtime phase 2 Task 16;
native/src/host/articulation_native.h THE TEMPLATE, THE RIG STORE): the
class derives `_dauntless_host.ArticulatedPartBase`, whose struct owns the
template's record, and its methods are the method table's C functions
(native/src/host/methods/articulation.def); `anchor`, `transition_seconds`
and `break_fraction` are the base type's reads. The per-leaf snapshots are
C's too, each change pushed to the combat mirror's rig by value, and a
pose-shaping setter of a held template re-pushes every rig holding it.
"""

import _dauntless_host as _h

from engine.appc import c_getters

STATES = ("cruise", "yellow", "red", "warp")


class ArticulatedPartProperty(_h.ArticulatedPartBase):
    """A ship part that moves or comes off (module docstring). Built with
    its name (`ArticulatedPartProperty(name)`): str(name), every default
    (transition 2.0 s, the legacy hinge's axis ship-forward)."""

    # There are deliberately NO legacy readers (`pivot`, `axis`,
    # `angle_for`, `detach_fraction`): the legacy SETTERS still load a
    # hinge-format file, and `anchor` / `pose_for` / `pose6_for` /
    # `break_fraction` convert what they stored. Every reader goes through
    # the pose surface; tests/unit/test_articulated_part.py keeps it so.


c_getters.install(ArticulatedPartProperty)


def ArticulatedPartProperty_Create(name):
    """Factory, matching BC's `App.<Type>_Create` convention."""
    return ArticulatedPartProperty(name)


# ── Per-leaf snapshot ─────────────────────────────────────────────────────
#
# WHY A SNAPSHOT AND NOT A LIVE QUERY: TGModelPropertyManager._local
# (engine/appc/properties.py) is a {name: prop} dict that
# ClearLocalTemplates() wipes on every ship load (called from
# loadspacehelper.CreateShip before each reload). It holds only the MOST
# RECENTLY loaded ship's templates -- a per-tick parts_for_leaf(leaf)
# reading the manager live would silently return whatever ship happened to
# load last. Templates are load-time scaffolding, consumed at construction;
# per-ship data has to be copied out of the manager at the moment it exists,
# which is what snapshot_for_leaf does. The store holds the template
# OBJECTS (strongly, for the process), keyed lowercase.


def snapshot_for_leaf(leaf) -> None:
    """Copy every ArticulatedPartProperty currently registered as a LOCAL
    template into the snapshot kept for `leaf` (lowercased: a mod's
    hardpoint module may be mixed-case, `LCintrepidHP`), counting a
    generation and bumping the part-slot generation.

    Call this immediately after `leaf`'s hardpoint file has finished
    registering its templates -- whether that registration came from
    hardpoint_overrides.apply(leaf) (a stock ship) or the hardpoint file's
    own module body (a modded ship carrying its own rig): both are done by
    the time sdk_overrides.on_sdk_module_exec calls this.

    Reaches TGModelPropertyManager's private `_local` store directly --
    there is no public "list every local template" method (FindByName and
    FindByNameAndType both require already knowing a name). Accepted
    coupling: adding a public enumeration method for this one caller would
    be more surface than the one snapshot site needs.
    """
    import App
    local = getattr(App.g_kModelPropertyManager, "_local", {})
    _h.art_rig_snapshot(leaf, list(local.values()))


#: The articulated parts snapshotted for `leaf`, as a tuple (() for a leaf
#: with no snapshot -- an unrigged ship is the overwhelmingly common case
#: and must cost nothing and never raise).
parts_for_leaf = _h.art_rig_parts

#: {leaf: parts}: a copy of every snapshot (quickbattle.stats keeps one
#: across its ship reloads, restore() puts it back).
snapshot = _h.art_rig_store

#: Put the store back to `snapshot` (a dict snapshot() took), counting a
#: generation like every other writer.
restore = _h.art_rig_restore

#: A count of rig changes (every ship spawn makes one, through the SDK's
#: hardpoint reload); tests read it.
generation = _h.art_rig_generation

#: Clear every snapshot. Called by the test suite's per-test reset
#: (tests/conftest.py) only. NOT on a mission swap (our design, ruled
#: 2026-11-15): the store holds one entry per hardpoint file (per ship
#: class), refreshed whenever a ship of that class is created, because the
#: SDK's loadspacehelper.CreateShip reloads the hardpoint module every time
#: (ClearLocalTemplates + reload; SDK-forced) and
#: sdk_overrides.on_sdk_module_exec re-snapshots it. The player's ship rides
#: a campaign mission change in the "warp" set and is never recreated, so
#: clearing here at a swap would leave it with no rig until another ship of
#: its class was built. The store is bounded by the number of classes, like
#: the module cache it mirrors.
reset = _h.art_rig_reset
