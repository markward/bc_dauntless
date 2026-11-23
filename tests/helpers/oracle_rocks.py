"""Frozen oracle: the deleted Python rock breakup plan and debris specs
(engine/rocks/breakup.py plan and its helpers, engine/rocks/death.py
_strip_inward / _sub / _crc / debris_specs, copied from 5604e1ec8), the
specification the C bodies (native/src/host/rocks_native.h THE PLAN, THE
DEBRIS) are diffed against. Never imported by engine/.
"""
import math
import random
import zlib
from dataclasses import replace

from engine.rocks import breakup
from engine.rocks.breakup import (  # noqa: F401 (the constants it reads)
    PieceSpec, kChunkMinRadiusGU, kMajorMinRadiusGU, kMaxMajorGeneration,
    kRemnantFrac, kSmallMaxCount, kSmallMaxDraws, kSmallRadiusMaxGU,
    kSmallRadiusMinGU, kSmallVolumeFrac, kSpreadCandidates,
    kTinySmallRadiusMaxFrac, kTinySmallRadiusMinFrac)


def _rng(name: str) -> random.Random:
    return random.Random(zlib.crc32(name.encode("utf-8")))


def _tier(r: float) -> str:
    if r < kChunkMinRadiusGU:
        return "dust"
    if r >= kMajorMinRadiusGU:
        return "major"
    return "chunk"


def _small_radii(rng, parent_r: float, remnant_r: float) -> list:
    if remnant_r < kSmallRadiusMinGU:
        lo = kTinySmallRadiusMinFrac * remnant_r
        hi = kTinySmallRadiusMaxFrac * remnant_r
    else:
        lo, hi = kSmallRadiusMinGU, kSmallRadiusMaxGU
    out = []
    took = 0.0
    for _ in range(kSmallMaxDraws):
        if len(out) >= kSmallMaxCount:
            break
        r = min(rng.uniform(lo, hi), remnant_r)
        v = (r / parent_r) ** 3
        if took + v > kSmallVolumeFrac:
            continue
        took += v
        out.append(r)
    return out


def _unit(rng) -> tuple:
    z = rng.uniform(-1.0, 1.0)
    t = rng.uniform(0.0, 2.0 * math.pi)
    s = math.sqrt(max(0.0, 1.0 - z * z))
    return (s * math.cos(t), s * math.sin(t), z)


def _spread_unit(rng, placed: list) -> tuple:
    """Best-candidate sampling: the seeded unit vector, of kSpreadCandidates,
    whose nearest already-placed direction is farthest away."""
    if not placed:
        return _unit(rng)
    return max((_unit(rng) for _ in range(kSpreadCandidates)),
               key=lambda c: min(math.dist(c, o) for o in placed))


def plan(parent_name: str, parent_radius_gu: float, generation: int = 0) -> list:
    """`generation` is the PARENT's _rock_generation (0 for a mission rock).
    Plan order: the remnant first, then the small rocks."""
    rng = _rng(str(parent_name))
    R = float(parent_radius_gu)
    remnant_r = R * kRemnantFrac ** (1.0 / 3.0)
    sized = [("remnant", remnant_r, kRemnantFrac)]
    if R > 0.0:
        sized += [("small", r, (r / R) ** 3)
                  for r in _small_radii(rng, R, remnant_r)]
    out = []
    spread = []
    for rank, r, v in sized:
        tier = _tier(r)
        if tier == "major":
            offset = _spread_unit(rng, spread)
            spread.append(offset)
        else:
            offset = _unit(rng)
        out.append(PieceSpec(radius_gu=r, offset=offset, v_ratio=v,
                             tier=tier, rank=rank))
    if generation >= kMaxMajorGeneration:
        out = [replace(p, tier="chunk") if p.tier == "major" else p for p in out]
    return out


def _strip_inward(vel, at, centre) -> tuple:
    """`vel` with its component toward `centre` (seen from `at`) removed. A
    piece born against an immovable killer must not keep flying into it: its
    next contact would be lethal too, and the breakup would cascade."""
    dx, dy, dz = centre[0] - at[0], centre[1] - at[1], centre[2] - at[2]
    n = (dx * dx + dy * dy + dz * dz) ** 0.5
    if n < 1e-9:
        return vel
    dx, dy, dz = dx / n, dy / n, dz / n
    vn = vel[0] * dx + vel[1] * dy + vel[2] * dz
    if vn <= 0.0:
        return vel
    return (vel[0] - vn * dx, vel[1] - vn * dy, vel[2] - vn * dz)


def _sub(a, b) -> tuple:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _crc(s: str) -> int:
    return zlib.crc32(s.encode("utf-8"))


def debris_specs(name, pieces, at, loc, parent_v, vels, R, centre=None) -> tuple:
    """The debris of a dead rock's free minor cloud (minor-rocks spec §4).

    `pieces` is the breakup plan; `at[i]` / `vels[i]` are piece i's world
    position and velocity (aligned with `pieces`). Every "chunk" piece --
    a would-be major demoted by the generation cap included -- joins,
    relative to the parent's centre `loc` and velocity `parent_v`; then
    round(debris_gravel_per_gu x R) seeded gravel pieces. The largest
    max_debris_per_death are kept, largest first. Pure and deterministic.

    `centre` is an immovable killer's centre (or None): chunk `vels` arrive
    already stripped; gravel gets the same _strip_inward on its world
    velocity, so no debris keeps flying into the body that killed the rock."""
    from engine.rocks import minor_dials as md
    name = str(name)
    out = []
    for i, p in enumerate(pieces):
        if p.tier != "chunk":
            continue
        out.append({"offset": _sub(at[i], loc), "v0": _sub(vels[i], parent_v),
                    "radius": p.radius_gu, "seed": _crc("%s#%d" % (name, i))})
    R = float(R)
    rng = random.Random(_crc(name + "#gravel"))
    lo = float(md.get("debris_gravel_r_min_gu"))
    hi = float(md.get("debris_gravel_r_max_gu"))
    for j in range(int(round(md.get("debris_gravel_per_gu") * R))):
        r = rng.uniform(lo, hi)
        u = _unit(rng)
        reach = R * 0.5 * rng.random()
        speed = breakup.kSeparationSpeedGU * rng.uniform(0.5, 1.0)
        offset = (u[0] * reach, u[1] * reach, u[2] * reach)
        v0 = (u[0] * speed, u[1] * speed, u[2] * speed)
        if centre is not None:
            at_w = (loc[0] + offset[0], loc[1] + offset[1], loc[2] + offset[2])
            vel = (parent_v[0] + v0[0], parent_v[1] + v0[1], parent_v[2] + v0[2])
            v0 = _sub(_strip_inward(vel, at_w, centre), parent_v)
        out.append({"offset": offset, "v0": v0,
                    "radius": r, "seed": _crc("%s#g%d" % (name, j))})
    out.sort(key=lambda d: -d["radius"])      # stable: ties keep plan order
    return tuple(out[:int(md.get("max_debris_per_death"))])


