"""Frozen copies of native_combat's SDK fire routes, which T20 slice 20-Z2
(A4, decision Z-4) ports to C (native/src/host/k1_sdk_routes.h): the bodies
weapons_native.cc called by name for Weapon.FireDumb, the energy weapons'
and the tube's Fire and CanFire. VERBATIM from native_combat.py at
2b5fd5942 (the bodies of `_kind`, `_handle_of`, `_sdk_leaf`, `_weapon_ship`,
`k1_dumb_fire`, `k1_fire`, `k1_can_fire`); every module name they read is
bound here (CC-2), each to what native_combat bound it to, so the copies
never reach a native_combat name. `run_k1` and `_k1_entry` are the
bindings native_combat's forwarders called (their bodies were one call).

The conformance test (tests/unit/test_k1_sdk_routes_native.py) runs the C
routes and these copies over twin scenes and compares every answer, count,
row and keep. A TEST helper: nothing in the engine imports it, and its
bodies never change.
"""
import _dauntless_host as _h

from engine.appc.math import TGPoint3

REF_NONE = -1
REF_UNREPRESENTABLE = -2
_KIND_SHIFT = _h.COMBAT_KIND_SHIFT
_kind_ids: dict = {}
_require_live = _h.combat_require_live
_k1_no_fire = _h.combat_k1_no_fire


def _k1_entry(ships) -> tuple:
    return _h.combat_k1_session_entry(ships)


def run_k1(dt, system=None) -> int:
    return _h.combat_k1_session_run(dt, system)


def _kind(name: str) -> int:
    k = _kind_ids.get(name)
    if k is None:
        _kind_ids.update(_h.combat_kinds())
        k = _kind_ids[name]
    return k


def _handle_of(value, target: str) -> int:
    """`value`'s row handle if it is a registered row of kind `target`, else
    REF_UNREPRESENTABLE (ruling R6): the entry keeps its place."""
    t = _h.handle_of(value)
    if t is None or (t >> _KIND_SHIFT) != _kind(target):
        return REF_UNREPRESENTABLE
    return t


def _sdk_leaf(weapon, kinds):
    """`weapon`'s Subsystem handle for its SDK call: a live row of a leaf
    kind in `kinds`. Else None, a no-fire (k1_no_fire no_row, logged once):
    fire control has no other copy (M3). Raises before configure()
    (_require_live)."""
    _require_live()
    h = _h.handle_of(weapon)
    if h is None or (h >> _KIND_SHIFT) != _kind("Subsystem") \
            or _h.weapon_kind_of_class(type(weapon)) not in kinds:
        _k1_no_fire("no_row", "a weapon with no mirror row")
        return None
    return h


def _weapon_ship(weapon):
    ship = weapon._climb_to_ship() if hasattr(weapon, "_climb_to_ship") \
        else None
    return [] if ship is None else [ship]


def k1_dumb_fire(tube) -> None:
    """Weapon.FireDumb(0, 1) as a one-tube native session (M8.1): the
    kernel's dumb fire -- the warp-in hold, the tube's Fire decision with
    no target, the launch logged with its SPAWN. A weapon that is not a
    torpedo tube (the SDK dumb-fires tubes only) is, past the same warp-in
    hold, its own Fire(None, None): native for every fire-control kind, and
    a Weapon subclass that never implemented Fire still raises
    NotImplementedError (loud)."""
    if _h.weapon_kind_of_class(type(tube)) != 8:
        from engine.appc import weapon_subsystems as ws
        if not ws._dewarp_blocks_fire(tube):    # the warp-in hold, as a tube's
            tube.Fire(target=None, offset=None)
        return
    h = _sdk_leaf(tube, (8,))
    if h is None:
        return
    t, use_memo, drift = _k1_entry(_weapon_ship(tube))
    _h.combat_k1_begin_dumb(h, t, use_memo, drift)
    run_k1(0.0)


def k1_fire(weapon, target, offset) -> bool:
    """weapon.Fire(target, offset) as a one-weapon native session (M8.6):
    the decision and its effect. Returns Fire's bool: False for a weapon
    with no row, a target the mirror cannot name, or a decision or launch
    the mirror cannot make (each a counted no-fire, its writes rolled
    back): never Python's Fire, so a shot is never made twice."""
    h = _sdk_leaf(weapon, (5, 6, 7, 8))
    if h is None:
        return False
    th = REF_NONE if target is None else _handle_of(target, "Object")
    if th == REF_UNREPRESENTABLE:
        _k1_no_fire("unnamed_target", "a Fire whose target the mirror "
                    "cannot name")
        return False
    ships = _weapon_ship(weapon)
    if target is not None:
        ships.append(target)
    # The cannon decision's `ship.GetTarget()` fallback (target None, no
    # stamped _target): SDK state the mirror does not hold, read here.
    ship_target = None
    if (target is None and _h.combat_k1_weapon_target(h) == REF_NONE
            and ships and hasattr(ships[0], "GetTarget")):
        st = ships[0].GetTarget()
        ship_target = REF_NONE if st is None else _handle_of(st, "Object")
    t, use_memo, drift = _k1_entry(ships)
    _h.combat_k1_begin_fire(
        h, th, (offset.x, offset.y, offset.z)
        if isinstance(offset, TGPoint3) else None, ship_target,
        t, use_memo, drift)
    fired = bool(run_k1(0.0))
    if target is not None and th >= 0:
        # The kernel wrote `_target = target` in the row only: keep the
        # referent alive as a Python write would (OwnedRef's `_keep`; spec
        # §3.3, the Task 7 ruling). Liveness only, never read.
        try:
            if _h.combat_k1_weapon_target(h) == th:
                weapon.__dict__["_target_keep"] = target
        except ValueError:
            pass
    return fired


def k1_can_fire(weapon) -> int:
    """weapon.CanFire() from the mirror (M8.6): the native rule's answer as
    an int, its `_depleted = False` made in the weapon's row
    (combat_k1_clear_depleted: the main thread only), so the mirror, already
    answering as if it were made, agrees. 0 for a
    weapon with no row or one the mirror cannot answer for (a counted
    no-fire)."""
    h = _sdk_leaf(weapon, (5, 6, 7, 8))
    if h is None:
        return 0
    from engine.appc import weapon_subsystems as ws
    now = ws._game_time() if _h.weapon_kind_of_class(type(weapon)) == 8 \
        else 0.0
    try:
        ok, clear = _h.combat_k1_can_fire(h, now)
    except ValueError:
        _k1_no_fire("sdk_can_fire", "a CanFire the mirror cannot answer")
        return 0
    if clear:
        # The latch clear, in the record (the weapon's C methods' member).
        _h.combat_k1_clear_depleted(h)
    return 1 if ok else 0


#: The routes, by the SDK method each stood behind.
ROUTES = {"FireDumb": k1_dumb_fire, "Fire": k1_fire, "CanFire": k1_can_fire}
