"""THE FROZEN ORACLE of K2's planet rows (native App layer Stage 4c Task 4;
spec docs/superpowers/specs/2026-11-15-native-app-stage4c-rosters-design.md
section 2.4, R1, R4).

Verbatim copies, as they stood when Stage 4c moved the walk into C++
(`_dauntless_host.combat_k2_planets`), of native_combat's ``_k2_step_sets``
and ``_k2_planet_rows``: the Python walk K2's per-step context and the
beam feed built THE BLOCKER's planets with, every K2 step and every frame.
The native read must give the same (sets, rows) in order, contents and
float values for every state (R1).

What they call stays live in the engine (our design): native_combat's
``_kind`` / ``_slot_of`` / ``_frames``, ``collisions.world_radius``,
``frames.containing_set`` and the objects' own methods.

FROZEN (our design): nothing here is maintained alongside the engine. A
change to the native read's behaviour changes this oracle IN THE SAME
COMMIT, or the differential no longer proves anything.
"""
from engine.appc.native_combat import (
    REF_NONE, _KIND_SHIFT, _frames, _kind, _slot_of,
)


def _k2_step_sets(ships) -> list:
    """[(Set handle, set), ...]: every set a ship of the step is in
    (`_containing_set`, what ObjectClass.GetContainingSet returns), once,
    in first-seen order; a set with no Set row is left out (a ship in it
    reads -2 there, and the kernel never walks it)."""
    set_kind = _kind("Set")
    seen = {}
    for ship in ships:
        d = getattr(ship, "__dict__", None)
        pSet = d.get("_containing_set") if d is not None else None
        if pSet is None or id(pSet) in seen:
            continue
        h = _slot_of(pSet)
        seen[id(pSet)] = (h, pSet) if (
            type(h) is int and (h >> _KIND_SHIFT) == set_kind) else None
    return [e for e in seen.values() if e is not None]


def _k2_planet_rows(ships, planet_instances, sets=None) -> list:
    """THE BLOCKER's planets (k2_beams.h; beam_block.h BeamPlanet): for each
    set a ship of the step is in, its Planets (a Sun included) in the set's
    object order -- beam_blockers.planet_rows' order -- each only when its
    containing set IS that set (first_blocker's own check), as (set handle,
    Object handle or -1, cx, cy, cz, collisions.world_radius(planet),
    planet_instances.get(planet), bool(planet.IsHidden())). The hidden flag
    is called here for every planet, rowed or not: a planet with no Object
    row has no mirror `_hidden` to read."""
    from engine.appc.collisions import world_radius
    from engine.appc.planet import Planet
    frames = _frames()
    pi = planet_instances or {}
    obj_kind = _kind("Object")
    rows = []
    for h, pSet in (_k2_step_sets(ships) if sets is None else sets):
        for obj in pSet._objects.values():
            if not isinstance(obj, Planet):
                continue
            if frames.containing_set(obj) is not pSet:
                continue
            ph = _slot_of(obj)
            if type(ph) is not int or (ph >> _KIND_SHIFT) != obj_kind:
                ph = REF_NONE
            c = obj.GetWorldLocation()
            rows.append((h, ph, c.x, c.y, c.z, world_radius(obj),
                         pi.get(obj), bool(obj.IsHidden())))
    return rows
