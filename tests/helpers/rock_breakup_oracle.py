"""Frozen oracle: the deleted Python rock break-up (engine/rocks/death.py
_is_immovable, _killer_centre, _game_time, _break_up, _set_pairs, _ghost,
copied verbatim from 6342547f9), the specification the C bodies
(native/src/host/rocks_native.h THE BREAK-UP, rock_ghosts.h THE GHOSTING)
are diffed against (tests/unit/test_rock_breakup_native.py). Never imported
by engine/.

What it reads off engine.rocks.death (the dataclass, the C plan / debris /
strip names) is imported from there. Since 20-R3b the rock's family and
generation are its record's (rocks_native.h THE ROCK MEMBERS) and the VFX
queue is the C ring (THE DEATH VFX RING): the oracle's reads and writes of
them go through their bindings, the logic unchanged.
"""
import _dauntless_host as _h

import engine.dev_mode as dev_mode
from engine.appc.math import TGPoint3
from engine.rocks import breakup, stats
from engine.rocks.death import (  # noqa: F401 (the names it reads)
    DeathVfxSpec, _strip_inward, debris_specs)


def _is_immovable(obj) -> bool:
    """A Planet (moons and suns included), or anything whose class says it is
    immobile (SetStatic / SetStationary ships). Class-level lookup, not
    getattr on the instance: the class answers what it implements."""
    from engine.appc.planet import Planet
    if isinstance(obj, Planet):
        return True
    fn = getattr(type(obj), "IsImmobile", None)
    if fn is None:
        return False
    try:
        return bool(fn(obj))
    except Exception as e:
        dev_mode.log_swallowed("rock killer IsImmobile", e)
        return False


def _killer_centre(killer, pSet):
    """The killer's centre in `pSet`'s coordinates, or None when its frame is
    not comparable (it has left, or sits in an unrelated set)."""
    from engine.systems import frames
    try:
        k_set = frames.containing_set(killer)
        off = frames.offset_between(pSet, k_set)
        if off is None:
            return None
        c = killer.GetWorldLocation()
        return (c.x + off[0], c.y + off[1], c.z + off[2])
    except Exception as e:
        dev_mode.log_swallowed("rock killer centre", e)
        return None


def _game_time() -> float:
    import App
    return float(App.g_kUtopiaModule.GetGameTime())


def _break_up(rock, pSet, name, killer=None) -> None:
    """Spawn the breakup. `killer` is the body whose hit caused the death (a
    collision's other body, planets included -- collisions passes it to
    apply_hit as `source`, which DamageSystem hands to begin()). It joins
    the ghost set (masked until separated), and when it is immovable every
    piece's velocity toward its centre is removed.

    Called from begin() after the rock joined the dying table: minors'
    register_free_cloud contract (the halo is detached, not re-created)."""
    from engine.rocks import minors
    from engine.rocks.rock import RockClass_Create, effective_radius
    if killer is rock:
        killer = None
    centre = (_killer_centre(killer, pSet)
              if killer is not None and _is_immovable(killer) else None)
    loc = rock.GetWorldLocation()
    R = rock.GetWorldRotation()
    v = rock.GetVelocityTG()
    radius = effective_radius(rock)
    hull = rock.GetHull()
    parent_max = float(hull.GetMaxCondition()) if hull is not None else stats.size_hull(radius)
    parent_mass = float(rock.GetMass())
    family = _h.rock_family(rock)
    parent_gen = int(_h.rock_generation(rock))
    gen = parent_gen + 1
    _h.rock_death_test_push_vfx(DeathVfxSpec((loc.x, loc.y, loc.z), radius, pSet))
    major_i = 0
    pieces = []
    plan = breakup.plan(name, radius, generation=parent_gen)
    ats, vels = [], []
    for p in plan:
        d = TGPoint3(*p.offset)
        d.MultMatrixLeft(R)                  # body -> world
        at = (loc.x + d.x * radius * 0.5, loc.y + d.y * radius * 0.5,
              loc.z + d.z * radius * 0.5)
        sp = breakup.kSeparationSpeedGU
        vel = (v.x + d.x * sp, v.y + d.y * sp, v.z + d.z * sp)
        if centre is not None:
            vel = _strip_inward(vel, at, centre)
        ats.append(at)
        vels.append(vel)
        tr = breakup.kTumbleRate
        ang = (d.y * tr, d.z * tr, d.x * tr)
        if p.tier == "major":
            if p.rank == "remnant":
                piece_name = "%s - Remnant" % name
            else:
                major_i += 1
                piece_name = "%s-%d" % (name, major_i)
            if pSet.GetObject(piece_name) is not None:
                # Should not happen -- one remnant per parent, and a remnant
                # never breaks into majors (kMaxMajorGeneration) -- but don't
                # clobber whatever already holds that name.
                dev_mode.log_swallowed("rock piece name collision",
                                       RuntimeError(piece_name))
                continue
            piece = RockClass_Create(
                p.radius_gu, family=family, seed=piece_name, name=piece_name,
                kind="fragment",
                hull=stats.piece_hull(parent_max, p.v_ratio),
                mass=stats.piece_mass(parent_mass, p.v_ratio))
            _h.rock_test_set_generation(piece, gen)
            for getter, setter in (("IsTargetable", "SetTargetable"),
                                   ("IsScannable", "SetScannable"),
                                   ("IsHailable", "SetHailable")):
                g = getattr(rock, getter, None)
                s = getattr(piece, setter, None)
                if callable(g) and callable(s):
                    s(g())
            # Only the remnant may stay targetable, and only at a BUILT
            # radius (RockClass_Create quantises: planned 1.96 is a 2.0 GU
            # rock, and the player sees the built one) >= the threshold.
            if (p.rank != "remnant" or float(piece.GetRadius())
                    < breakup.kTargetableMinRadiusGU):
                piece.SetTargetable(0)    # still solid: shoot it by aiming
            piece.SetTranslateXYZ(*at)
            piece.SetMatrixRotation(R)
            piece._publish_velocity(TGPoint3(*vel))
            piece.SetAngularVelocity(TGPoint3(*ang))
            pSet.AddObjectToSet(piece, piece_name)
            pieces.append(piece)
    if pieces:
        # Through C (rocks_native.h THE BREAK-UP CALL): its TEST-ONLY
        # observer first, else _ghost by name.
        _h.rock_death_ghost([rock] + pieces + ([killer] if killer is not None else []))
    # Last, so nothing here can cost the majors their ghosting.
    p0, v0 = (loc.x, loc.y, loc.z), (v.x, v.y, v.z)
    minors.register_free_cloud(minors.FreeCloudSpec(
        name, pSet, p0, v0, _game_time(), family,
        debris_specs(name, plan, ats, p0, v0, vels, radius, centre), radius))


def _set_pairs(objs, on) -> None:
    """EnableCollisionsWith both ways for every pair in `objs`. Raise-safe per
    pair, so a piece that has since left the world cannot stop the rest.

    An object whose class has no EnableCollisionsWith (a Planet is not a
    DamageableObject) is masked from the other side only -- calling it on
    the instance would hit TGObject's silent _Stub. The collision step reads
    the mask symmetrically, so one side is enough."""
    for i, a in enumerate(objs):
        for b in objs[i + 1:]:
            for x, y in ((a, b), (b, a)):
                if getattr(type(x), "EnableCollisionsWith", None) is None:
                    continue
                try:
                    x.EnableCollisionsWith(y, 1 if on else 0)
                except Exception as e:
                    dev_mode.log_swallowed("rock piece collision mask", e)


def _ghost(objs) -> None:
    """Mask every pair in `objs`, then ghost each (the native table,
    rock_ghosts.h): unmasked by the walk once its contact spheres are clear,
    or after kGhostMaxTime."""
    _set_pairs(objs, False)
    _h.ghosts_add(objs)
