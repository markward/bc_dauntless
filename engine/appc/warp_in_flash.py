"""Warp-in flash records (warp-in spec).

WarpFlash_Create / WarpFlash_CreateWithoutShip are the SDK's flash calls.
Each makes a plain game-time record (not a set object, not targetable); the
renderer draws it from the native render feed (native_combat.vfx_feed).
`advance(dt)` is run by GameLoop.tick.

The table is NATIVE (native/src/host/vfx_tables.h, vfx_bindings.h; native
App layer Stage 9+10 Task D2): ``advance``, ``reset`` and
``spawned_count`` ARE the C bindings. A record holds its set by row handle
(and the set's name at spawn); ``spawn`` returns a WarpInFlash VALUE (the
record as made; the SDK discards it, Actions/EffectScriptActions.py) and
``active()`` reads the table back as values.
"""
from dataclasses import dataclass

import _dauntless_host as _h


@dataclass
class WarpInFlash:
    set_name: str
    center: tuple      # set-local GU
    forward: tuple     # unit vector
    radius: float
    age: float
    lifetime: float


def _default_lifetime():
    from engine.appc import warp_in_dials
    from engine.appc.subsystems import WarpEngineSubsystem_GetWarpEffectTime
    return WarpEngineSubsystem_GetWarpEffectTime() * warp_in_dials.get("life_frac")


def spawn(pSet, center, forward, radius, lifetime=None) -> WarpInFlash:
    name = pSet.GetName() if pSet is not None else ""
    life = _default_lifetime() if lifetime is None else lifetime
    return _value(_h.warp_in_flash_spawn(pSet, name, center, forward, radius,
                                         life))


def _value(row) -> WarpInFlash:
    name, _set, center, forward, radius, age, life = row
    return WarpInFlash(set_name=name, center=center, forward=forward,
                       radius=radius, age=age, lifetime=life)


#: ``advance(dt)``: age every flash (nothing for dt <= 0); retire those at
#: their lifetime, with a 1e-9 slack (90 ticks of 1/60 sum to
#: 1.4999999999999996, not 1.5).
advance = _h.warp_in_flash_advance
spawned_count = _h.warp_in_flash_spawned_count
#: ``reset()``: drop every flash and zero the spawned count.
reset = _h.warp_in_flash_reset


def active() -> list:
    """The live flashes as WarpInFlash values, in order (a readback)."""
    return [_value(row) for row in _h.warp_in_flash_rows()]


def WarpFlash_CreateWithoutShip(pSet, pLocation, pRotation, fRadius, fTime=None):
    if pSet is None:
        return None
    radius = float(fRadius)
    if radius <= 0.0:
        from engine.appc import warp_in_dials
        radius = warp_in_dials.get("fallback_radius_gu")
    return spawn(pSet, pLocation, pRotation.GetCol(1), radius, fTime)


def WarpFlash_Create(pShip, fTime=None):
    if pShip is None:
        return None
    pSet = pShip.GetContainingSet()
    if pSet is None:
        return None
    from engine.appc import warp_state
    return spawn(pSet, pShip.GetWorldLocation(),
                 pShip.GetWorldRotation().GetCol(1),
                 warp_state.warp_in_radius(pShip), fTime)
