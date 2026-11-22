"""The frozen Python reference of the death bodies C runtime phase 2 Task 12
slice 3 moved to C (native/src/host/death_native.h THE THROES), copied
from engine/appc/death_cascade.py, splash_damage.py and combat.py at
f6da71803: the cascade's rolls and plan, and the splash's distance /
weight. tests/unit/test_native_death_throes.py holds the C bodies to it,
draw for draw and bit for bit. Never edited to fit the C side."""
import _dauntless_host as _h

import engine.dev_mode as dev_mode

THROES_MIN = 5.0
LIFETIME_UNSET = 1.0e6
BLAST_SPACING_UNIT = 0.15
BLAST_SPACING_STEPS = 4
MAX_BLASTS = 200


def _rand(n):
    return _h.rng_get_random_number(n)


def BLAST_SIZE_TIERS():
    from engine.appc import death_cascade
    return death_cascade.BLAST_SIZE_TIERS

def roll_duration(ship, rand=None) -> float:
    """The ship's death window, BC's way: honour an already-set lifetime,
    otherwise roll 5-15 s.

    A mission that set one means it (E7M1's doomed freighter uses 4.0), and BC
    keys off the >1e6 sentinel rather than a null check.
    """
    rand = rand or _rand
    try:
        life = float(ship.GetLifeTime())
    except Exception:
        life = LIFETIME_UNSET * 10.0
    if life > LIFETIME_UNSET:
        return float(rand(100)) / 10.0 + THROES_MIN
    return life


def roll_blast_scale(rand) -> float:
    """One blast's size multiplier from BLAST_SIZE_TIERS: two draws of
    `rand`, which the caller chooses. A damaging blast's size scales its
    hole, which feeds hull breakup (part severing, the subsystems inside,
    collidable debris), so `_fire` passes BC's stream (S1); a blast that only
    shows passes the presentation generator."""
    pick = rand(1000) / 1000.0
    acc = 0.0
    for p, lo, hi in BLAST_SIZE_TIERS():
        acc += p
        if pick < acc:
            break
    return lo + (hi - lo) * (rand(1001) / 1000.0)


def plan(duration: float, rand=None) -> list:
    """The blast times for a death window, spaced BC's way.

    Returns offsets in seconds from the start of the throes; the first is
    always 0.0 (BC enters the loop at fExplosionTime = 0).
    """
    rand = rand or _rand
    times = []
    t = 0.0
    while t < duration and len(times) < MAX_BLASTS:
        times.append(t)
        t += rand(BLAST_SPACING_STEPS) * BLAST_SPACING_UNIT
    return times


def _splash_weight(r_sub: float, r_hit: float, d: float) -> float:
    """Linear falloff weight for splash damage attribution.

    `r_sub`  — subsystem catchment radius
    `r_hit`  — weapon splash radius
    `d`      — distance from impact point to subsystem world position

    Returns 1.0 when the impact is inside (or on the surface of) the
    subsystem sphere, decays linearly to 0 at the combined-sphere edge,
    and is exactly 0 at or beyond. A zero `r_hit` degenerate weapon
    returns 0.0 with no division by zero.
    """
    if r_hit <= 0.0:
        return 0.0
    raw = (r_sub + r_hit - d) / r_hit
    if raw <= 0.0:
        return 0.0
    if raw >= 1.0:
        return 1.0
    return raw




def apply(ship, ship_instances=None) -> None:
    """Deal `ship`'s splash damage to every other ship within its splash
    radius. Raise-safe; a no-op when the object carries no splash."""
    if ship is None:
        return
    from engine.rocks.rock import is_rock
    if is_rock(ship):
        return          # rock-class spec §2: a rock's death splashes nothing
    amount = float(ship.GetSplashDamage()) if hasattr(ship, "GetSplashDamage") else 0.0
    radius = float(ship.GetSplashDamageRadius()) if hasattr(ship, "GetSplashDamageRadius") else 0.0
    if amount <= 0.0 or radius <= 0.0:
        return

    from engine.appc import combat
    from engine.appc.math import TGPoint3
    from engine.appc.ship_iter import iter_ships
    from engine.appc.collisions import world_radius
    from engine.systems import frames

    centre_set = frames.containing_set(ship)
    c = ship.GetWorldLocation()
    for target in list(iter_ships()):
        if target is ship or is_rock(target):
            continue    # ...and no death splash lands on a rock
        tgt_set = frames.containing_set(target)
        # Express the blast centre in the TARGET's set-local frame: the hull,
        # the ray trace and the fallback point all live there. None = another
        # frame, which a blast never reaches.
        off = frames.offset_between(tgt_set, centre_set)
        if off is None:
            continue
        centre = TGPoint3(c.x + off[0], c.y + off[1], c.z + off[2])
        loc = target.GetWorldLocation()
        dx = centre.x - loc.x
        dy = centre.y - loc.y
        dz = centre.z - loc.z
        d = (dx * dx + dy * dy + dz * dz) ** 0.5
        r_tgt = world_radius(target) if hasattr(target, "GetRadius") else 0.0   # as drawn
        w = _splash_weight(r_tgt, radius, d)
        if w <= 0.0:
            continue
        point, normal = _impact_point(target, centre, ship_instances)
        try:
            combat.apply_hit(
                target, amount * w, point, source=ship,
                normal=normal, ship_instances=ship_instances,
                weapon_type="torpedo", splash_radius=radius,
                bypass_shields=True,  # explosion: AddDamage primitive, skips shields
            )
        except Exception as _e:
            dev_mode.log_swallowed("splash damage apply_hit", _e)


def _impact_point(target, centre, ship_instances):
    """Return (point, normal) on `target`'s hull, traced from the blast centre
    toward the target centre. Falls back to the sphere-facing point (normal
    None) when no renderer instance is available (headless / tests)."""
    from engine.appc.math import TGPoint3
    from engine.appc.combat import _resolve_hit_point
    from engine.appc.collisions import world_radius
    loc = target.GetWorldLocation()
    dx = loc.x - centre.x
    dy = loc.y - centre.y
    dz = loc.z - centre.z
    dist = (dx * dx + dy * dy + dz * dz) ** 0.5
    r_tgt = world_radius(target) if hasattr(target, "GetRadius") else 0.0   # as drawn
    if dist <= 1e-6:
        return TGPoint3(loc.x, loc.y, loc.z), None
    inv = 1.0 / dist
    direction = TGPoint3(dx * inv, dy * inv, dz * inv)
    origin = TGPoint3(centre.x, centre.y, centre.z)
    fallback = TGPoint3(loc.x - direction.x * r_tgt,
                        loc.y - direction.y * r_tgt,
                        loc.z - direction.z * r_tgt)
    return _resolve_hit_point(ship_instances, target,
                              origin, direction, dist + r_tgt, fallback)
