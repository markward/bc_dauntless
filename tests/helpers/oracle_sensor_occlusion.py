"""FROZEN ORACLE: the deleted Python major-rock occlusion rule (C runtime
phase 2 Task 20, slice 20k-c; Ruling T20k-1, K-7 overridden).

engine/appc/sensor_occlusion.py's `_py_blocked` (here `blocked`),
`_major_rocks`, `_segment_hits`, `_contains`, `_now`, the two per-set caches
and the tick time, copied verbatim at the commit that deleted them. The rule
is C now (native/src/combat/src/sensor_detect.cc `occ_blocked`; the two
geometry pieces also in py_math.cc). The REFERENCE the differentials compare
the C with; never edit it to match the C.

What differs from the deleted text: the dev flag is read from the engine
module (`occ.enabled()`), and `begin_tick` / `reset` write this copy's own
state only.
"""
import weakref

import App
import engine.dev_mode as dev_mode
from engine.appc import sensor_dials
from engine.appc import sensor_occlusion as occ

_pair_cache: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_rock_cache: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_tick_time = None                # last begin_tick() value; None until first call


def begin_tick(now_gt: float) -> None:
    global _tick_time
    _tick_time = float(now_gt)


def reset() -> None:
    global _tick_time
    _pair_cache.clear()
    _rock_cache.clear()
    _tick_time = None


def _now() -> float:
    try:
        return float(App.g_kUtopiaModule.GetGameTime())
    except Exception:
        return 0.0


def _major_rocks(pset, now):
    """(rock, x, y, z, r) for every major rock in *pset*, cached per tick and
    per bucket size."""
    from engine.appc import contact_index
    from engine.appc.subsystems import _get_xyz
    from engine.rocks.rock import effective_radius, is_rock
    ships = contact_index.ships_in(pset)
    min_r = sensor_dials.get("min_blocker_radius_gu")
    sig = (now, _tick_time, len(ships), min_r)
    hit = _rock_cache.get(pset)
    if hit is not None and hit[0] == sig:
        return hit[1]
    rocks = []
    for s in ships:
        if is_rock(s):
            r = effective_radius(s)
            if r >= min_r:
                x, y, z = _get_xyz(s)
                rocks.append((s, x, y, z, r))
    rocks = tuple(rocks)
    _rock_cache[pset] = (sig, rocks)
    return rocks


def _segment_hits(ax, ay, az, bx, by, bz, cx, cy, cz, r) -> bool:
    dx, dy, dz = bx - ax, by - ay, bz - az
    seg2 = dx * dx + dy * dy + dz * dz
    px, py, pz = cx - ax, cy - ay, cz - az
    t = 0.0 if seg2 <= 1e-12 else (px * dx + py * dy + pz * dz) / seg2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    qx, qy, qz = px - t * dx, py - t * dy, pz - t * dz
    return qx * qx + qy * qy + qz * qz < r * r


def _contains(x, y, z, cx, cy, cz, r) -> bool:
    dx, dy, dz = x - cx, y - cy, z - cz
    return dx * dx + dy * dy + dz * dz < r * r


def blocked(observer, target) -> bool:
    if not occ.enabled():
        return False
    try:
        pset = observer.GetContainingSet()
        if pset is None:
            return False
        now = _now()
        rocks = _major_rocks(pset, now)
        if not rocks:
            return False
        key_sig = (now, _tick_time, len(rocks))
        entry = _pair_cache.get(pset)
        if entry is None or entry[0] != key_sig:
            entry = (key_sig, {})
            _pair_cache[pset] = entry
        pairs = entry[1]
        pair = (id(observer), id(target))
        hit = pairs.get(pair)
        if hit is not None:
            return hit
        from engine.appc.subsystems import _get_xyz
        ax, ay, az = _get_xyz(observer)
        bx, by, bz = _get_xyz(target)
        answer = False
        for rock, cx, cy, cz, r in rocks:
            if rock is observer or rock is target:
                continue
            if (_contains(ax, ay, az, cx, cy, cz, r)
                    or _contains(bx, by, bz, cx, cy, cz, r)):
                continue          # beside the rock, not behind it
            if _segment_hits(ax, ay, az, bx, by, bz, cx, cy, cz, r):
                answer = True
                break
        pairs[pair] = answer
        return answer
    except Exception as e:
        dev_mode.log_swallowed("sensor_occlusion.blocked", e)
        return False
