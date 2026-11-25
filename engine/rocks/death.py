"""Rock death (rock-class spec §2): replaces ship_death for rocks.

At 0 HP: death script, ET_OBJECT_EXPLODING at once, pieces out, no splash,
no fireball; ET_OBJECT_DESTROYED fires after kRockDeathLife (or the lifetime a
death script set -- E1M2 sets 0.5 s) and the rock then leaves its set.
Pieces that are majors are real rocks (ShipClass, the rock flag) added to the parent's set
here; the death VFX is queued for the host (render-side), and every smaller
piece plus seeded gravel becomes the debris of the rock's free minor cloud
(engine.rocks.minors, minor-rocks spec §4): its halo detaches and drifts on.

Removal reuses ship_death.retire, so the ordering is exactly the ship one:
SetDead + ET_OBJECT_DESTROYED while still in the set, then target locks
cleared, then set removal, then ET_DELETE_OBJECT_PUBLIC.
"""
from dataclasses import dataclass

import _dauntless_host as _h

import engine.dev_mode as dev_mode
from engine.appc.math import TGPoint3
from engine.rocks import breakup, stats

kRockDeathLife = 0.5
# Cap on the render-side VFX queue. The host drains it every frame; headless
# nothing does, so a long run of rock deaths would grow it for ever. Past
# the cap the OLDEST entries go (a stale burst matters least).
kMaxQueuedSpecs = 256

# The dying rocks are native (native App layer Stage 9+10 Task C2; spec
# docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2 "C2
# countdowns"; native/src/host/countdown_walks.h): a C table of {rock,
# time_left}, appended by begin(), walked by advance() after the ghosts.
# The ghost pairs are native too (Stage 11+12 Task C3; spec
# docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §6.2 C3;
# native/src/host/rock_ghosts.h): a C table of {a, b, time_left}, appended
# by _ghost(), walked first by advance().
_vfx_specs: list = []
_warned_setless = False


@dataclass(frozen=True)
class DeathVfxSpec:
    loc: tuple
    radius_gu: float
    pSet: object


#: `any(e["rock"] is rock for e in <the dying table>)`.
is_dying_rock = _h.rock_death_is_dying
#: The dying table read back: fresh {"rock", "time_left"} dicts, in order.
entries = _h.rock_death_entries
#: The ghost pair table read back: fresh {"a", "b", "time_left"} dicts, in
#: order.
ghost_entries = _h.ghosts_entries


def _life(rock) -> float:
    """kRockDeathLife unless a lifetime was set (below BC's 1e6 "unset"
    sentinel, the boundary death_cascade.roll_duration also uses)."""
    from engine.appc.death_cascade import LIFETIME_UNSET
    try:
        life = float(rock.GetLifeTime())
    except Exception:
        return kRockDeathLife
    return life if life < LIFETIME_UNSET else kRockDeathLife


def begin(rock, killer=None) -> None:
    if rock is None or is_dying_rock(rock) or rock.IsDead():
        return
    rock.SetDying(True)
    pSet = rock.GetContainingSet()
    name = rock.GetName()
    try:
        # In the presentation scope, as a ship's (ship_death.begin; ruling R1).
        from engine.appc import presentation_rng
        with presentation_rng.scope():
            rock.RunDeathScript()
    except Exception as e:
        dev_mode.log_swallowed("rock death script", e)
    from engine.appc import ship_death
    ship_death._broadcast_exploding(rock, killer)
    # The parent stops colliding at once (E1M2's authored death script does
    # the same), so the grind path cannot damage the pieces born inside it.
    rock.SetCollisionsOn(0)
    # Read the lifetime AFTER the death script: that is where E1M2 sets it.
    _h.rock_death_begin(rock, _life(rock))
    if pSet is not None:
        try:
            # Through C (rocks_native.h THE BREAK-UP CALL): its TEST-ONLY
            # observer first, else _break_up by name.
            _h.rock_death_break_up(rock, pSet, name, killer)
        except Exception as e:
            dev_mode.log_swallowed("rock breakup", e)
    else:
        # Pieces need a set to join, so a set-less rock cannot break up, and
        # advance() drops it without a retire. Say so once, not silently.
        global _warned_setless
        if not _warned_setless:
            _warned_setless = True
            dev_mode.log_swallowed("set-less dying rock: no breakup",
                                   RuntimeError(str(name)))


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


#: The deleted Python's _strip_inward (rocks_native.h): `vel` with its
#: component toward `centre` (seen from `at`) removed, `vel` itself when
#: unchanged. A piece born against an immovable killer must not keep flying
#: into it: its next contact would be lethal too.
_strip_inward = _h.rock_strip_inward
#: THE DEBRIS (rocks_native.h; the deleted Python is tests/helpers/
#: oracle_rocks.py debris_specs): `debris_specs(name, pieces, at, loc,
#: parent_v, vels, R, centre=None)` -> the dead rock's free-cloud debris
#: (minor-rocks spec §4): every "chunk" piece, then round(debris_gravel_per_gu
#: x R) gravel pieces from a private C generator seeded by crc32(name +
#: "#gravel"), the largest max_debris_per_death kept, largest first.
debris_specs = _h.rock_debris_specs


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
    family = rock.__dict__.get("_rock_family", "silicate")
    parent_gen = int(rock.__dict__.get("_rock_generation", 0))
    gen = parent_gen + 1
    _enqueue(_vfx_specs, [DeathVfxSpec((loc.x, loc.y, loc.z), radius, pSet)])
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
            piece._rock_generation = gen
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


def _enqueue(queue: list, items: list) -> None:
    """Append to a render-side queue, dropping the oldest past
    kMaxQueuedSpecs."""
    queue.extend(items)
    over = len(queue) - kMaxQueuedSpecs
    if over > 0:
        del queue[:over]


def _set_pairs(objs, on) -> None:
    """EnableCollisionsWith both ways for every pair in `objs`. Raise-safe per
    pair, so a piece that has since left the world cannot stop the rest.

    An object whose class has no EnableCollisionsWith (a Planet is not a
    DamageableObject) is masked from the other side only -- calling it on
    the instance would hit TGObject's silent _Stub. resolve_collisions reads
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


def advance(dt: float) -> None:
    """The ghost pairs (C, rock_ghosts.h THE WALK), then the dying countdown
    (C, countdown_walks.h). retire() dispatches ET_OBJECT_DESTROYED /
    EXITED_SET / ET_DELETE_OBJECT_PUBLIC synchronously, and a handler may
    kill another rock (begin() appends): the countdown walks a SNAPSHOT,
    `time_left -= dt`, each rock at `<= 0.0` dropped and, unless a mission
    removed it first (no containing set) or object_lifetime already retired
    it (dead: a death script's SetLifeTime also registers the rock there),
    ship_death.retire's C body (a direct C call: Ruling OVR-1 slice 4b);
    then only what it processed is removed, by identity."""
    _h.ghosts_advance(dt)
    _h.rock_death_advance(dt)


def drain_death_vfx() -> list:
    out = list(_vfx_specs)
    _vfx_specs.clear()
    return out


def reset() -> None:
    global _warned_setless
    _warned_setless = False
    _h.rock_death_reset()
    _h.ghosts_clear()
    _vfx_specs.clear()

