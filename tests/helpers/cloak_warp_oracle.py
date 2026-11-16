"""THE FROZEN ORACLES of the defensive-cloak and warp-state walks (native App
layer Stage 4c Task 5; spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md sections 2.5 and R5).

Verbatim copies of the two per-tick WALKS as they stood when native rosters
replaced them: ``engine.appc.defensive_cloak.tick_defensive_cloak`` (a
snapshot ``list(iter_ships())``, every ship's ``_update_ship``, then the
state pruned against the ids of that list) and
``engine.appc.warp_state.tick_warp_states`` (the ``iter_ships()`` GENERATOR,
Python running between members). The per-ship BODIES are NOT copied: they
are imported from the engine, where they stay until Stage 4d moves them
(spec R5: "native defensive cloak", "warp-state step in kernel M").

FROZEN: nothing here is maintained alongside the engine. It is the reference
tests/unit/test_stage4c_cloak_warp_walks.py compares the roster walks
against. ⚠️ A change to either walk's behaviour changes this oracle IN THE
SAME COMMIT, or the differential no longer proves anything.
"""
from engine.appc import defensive_cloak as _dc
from engine.appc import warp_state as _ws
from engine.appc.ship_iter import iter_ships


def tick_defensive_cloak(dt: float) -> None:
    """Per-frame controller. Runs BEFORE tick_all_ai each frame; ships it marks
    DEFENSIVE have their SDK AI suppressed by tick_all_ai this frame."""
    ships = list(iter_ships())
    for ship in ships:
        _dc._update_ship(ship, dt)

    # Drop state for ships that left play so the dicts can't grow unbounded
    # (mirrors collision_avoidance.tick_collision_avoidance).
    live = {id(s) for s in ships}
    _dc._defensive.intersection_update(live)
    for d in (_dc._elapsed, _dc._cooldown):
        for sid in [k for k in d if k not in live]:
            del d[sid]


def tick_warp_states(dt: float) -> None:
    """Advance every ship's warp-in slide, then its pending dewarp transition
    (see WarpEngineSubsystem.TransitionToState)."""
    for ship in iter_ships():
        sub = _ws._warp_subsystem(ship)
        if sub is not None:
            sub.step_dewarp_drive(dt)
            sub.tick_transition(dt)
