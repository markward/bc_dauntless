"""Ship-level warp-state facade over WarpEngineSubsystem's WES_* machine.

BC's canonical "is this ship warping?" test is
`GetWarpEngineSubsystem().GetWarpState() != WES_NOT_WARPING` — the same test
its own scripts make (WarpSequence.py:638, HelmMenuHandlers.py:2465,
ConditionInRange.py:209). Every engine read/write of that state goes through
this module so the stub guards live in one place.

THE GUARD THAT MATTERS: is_ship_warping() is isinstance(ShipClass)-checked.
A Planet has no GetWarpEngineSubsystem of its own, but it is a BC name, so
the class carries an explicit stub (engine/core/app_surface.py, Stage 4d)
that returns a truthy _Stub when called, and `_Stub != WES_NOT_WARPING` is
True (App.py:1955) — duck-typing here would mark every planet, moon and sun in
the game as warping, and (via collisions._collisions_enabled) make them all
non-collidable.

Spec: docs/superpowers/specs/2026-07-13-warp-collision-suppression-design.md
"""

from engine.appc.subsystems import WarpEngineSubsystem
from engine.appc.ships import ShipClass

# The native rosters (the engine needs the host module: CLAUDE.md, Build
# layout); a missing one fails at the first walk, never at import.
try:
    import _dauntless_host as _host
except ImportError:  # pragma: no cover - the engine needs the host module
    _host = None

# Ships the timed flythrough warp is currently flying (engine/appc/warp.py).
# A LIST, not a single slot: the SDK's Warp AI/action can warp an NPC out
# through the same entry point while the player's own flythrough is still
# mid-align (WarpSequence_Create takes the flythrough branch for any ship,
# with no player check), so more than one ship can be registered at once. A
# single global here would let the second registration silently overwrite
# the first, orphaning that ship at a non-WES_NOT_WARPING state forever (see
# C-1 in docs/superpowers/sdd/final-review-findings.md). Ordered list, not a
# set: TGObject defines no __hash__ contract to rely on. Only used to
# guarantee the flythrough's warp state cannot leak: the host loop syncs it
# to WES_NOT_WARPING once the warp animator goes inactive.
_flythrough_ships = []


# Warp-in slide distance is scaled by ship radius, but ships report
# GetRadius() == 0 until realised. The host installs a seeder that loads the
# model; tests/headless fall back to the "fallback_radius_gu" dial.
_radius_seeder = None


def set_radius_seeder(fn) -> None:
    global _radius_seeder
    _radius_seeder = fn


def warp_in_radius(ship) -> float:
    r = ship.GetRadius()
    if r > 0.0:
        return r
    if _radius_seeder is not None:
        try:
            _radius_seeder(ship)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("warp-in radius seeder failed")
        r = ship.GetRadius()
        if r > 0.0:
            return r
    from engine.appc import warp_in_dials
    return warp_in_dials.get("fallback_radius_gu")


def _warp_subsystem(ship):
    """The ship's WarpEngineSubsystem, or None. Ships can legitimately be built
    without one, and GetWarpEngineSubsystem() then returns a real None."""
    sub = ship.GetWarpEngineSubsystem()
    return sub if isinstance(sub, WarpEngineSubsystem) else None


def get_state(ship) -> int:
    """The ship's warp state; WES_NOT_WARPING when it has no warp subsystem."""
    sub = _warp_subsystem(ship)
    if sub is None:
        return WarpEngineSubsystem.WES_NOT_WARPING
    return sub.GetWarpState()


def set_state(ship, state) -> None:
    """Set the ship's warp state. No-op when it has no warp subsystem."""
    sub = _warp_subsystem(ship)
    if sub is not None:
        sub.SetWarpState(state)


def is_ship_warping(obj) -> bool:
    """True only for a ShipClass whose warp state is not WES_NOT_WARPING.

    isinstance-guarded on purpose — see the module docstring. Never rewrite
    this as a hasattr/getattr probe."""
    if not isinstance(obj, ShipClass):
        return False
    sub = _warp_subsystem(obj)
    return False if sub is None else sub.IsWarping()


def is_arriving(ship) -> bool:
    """True while `ship`'s warp engine is sliding it onto its warp-in
    placement (WarpEngineSubsystem.is_dewarp_driving). isinstance-guarded for
    the same reason as is_ship_warping."""
    if not isinstance(ship, ShipClass):
        return False
    sub = _warp_subsystem(ship)
    return False if sub is None else sub.is_dewarp_driving()


def tick_warp_states(dt: float) -> None:
    """Advance every ship's warp-in slide, then its pending dewarp transition
    (see WarpEngineSubsystem.TransitionToState). Runs on GAME time inside
    GameLoop.tick, before ship motion -- so it is frozen under pause, the
    headless harness drives it too, and (the host runs the sim ticks before
    collisions.tick_collisions) a dewarp that completes this frame is
    collidable this frame rather than next.

    Only CANDIDATES are visited (native App layer Stage 4c Task 5, spec
    2026-11-15-native-app-stage4c-rosters section 2.5; our design): the
    native `warp_active` roster yields, in iter_ships' order and with the
    generator's rules (each set read when the walk reaches it, each member
    tested when reached), the ships whose warp engine's mirror row has a
    slide or a transition pending (WarpEngineSubsystem._dewarp_drive /
    _transition_remaining, pushed by every write). Every other ship's body
    was a no-op. The frozen walk: tests/helpers/cloak_warp_oracle.py. The
    body moves to kernel M in Stage 4d (spec R5)."""
    for ship, _handle in _host.combat_roster_iter("warp_active"):
        sub = _warp_subsystem(ship)
        if sub is not None:
            sub.step_dewarp_drive(dt)
            sub.tick_transition(dt)


def begin_flythrough(ship) -> None:
    """Register a ship the timed flythrough warp is flying. Identity-checked
    (`is`) append: registering the same ship twice is a no-op, and registering
    a second, different ship does NOT evict the first — both stay tracked
    until each is individually released (see the module-level comment on
    _flythrough_ships)."""
    for existing in _flythrough_ships:
        if existing is ship:
            return
    _flythrough_ships.append(ship)


def flythrough_ship():
    """The most-recently-registered flythrough ship, or None. Kept for
    existing single-ship callers; prefer flythrough_ships() for anything that
    must see every registered ship."""
    return _flythrough_ships[-1] if _flythrough_ships else None


def flythrough_ships():
    """Every ship currently registered as flying a flythrough warp."""
    return list(_flythrough_ships)


def is_flythrough(ship) -> bool:
    """True iff `ship` is currently registered (identity, not just 'is a ship
    flying a flythrough at all' — use this, not `flythrough_ship() is ship`,
    when more than one ship may be registered)."""
    for existing in _flythrough_ships:
        if existing is ship:
            return True
    return False


def end_flythrough(ship=None) -> None:
    """Clear a flythrough ship's warp state and drop its registration.

    With a ship: release only that ship. With no argument: release EVERY
    registered ship (the warp animator is a singleton, so 'no warp active'
    means nobody is flying a flythrough — see sync_flythrough)."""
    if ship is None:
        ships = list(_flythrough_ships)
        _flythrough_ships.clear()
        for s in ships:
            set_state(s, WarpEngineSubsystem.WES_NOT_WARPING)
        return
    for i, existing in enumerate(_flythrough_ships):
        if existing is ship:
            del _flythrough_ships[i]
            break
    set_state(ship, WarpEngineSubsystem.WES_NOT_WARPING)


def sync_flythrough(warp_active: bool) -> None:
    """Leak guard: once the warp animator is no longer active, NO registered
    ship must still read as warping — otherwise an aborted warp would leave it
    non-collidable forever. The animator is a singleton, so this releases
    every registered ship, not just the most recent."""
    if not warp_active and _flythrough_ships:
        end_flythrough()


def reset() -> None:
    """Drop every flythrough registration without touching any ship (the
    ship(s) are being destroyed — mission swap)."""
    _flythrough_ships.clear()
