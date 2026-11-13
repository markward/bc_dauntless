"""THE FROZEN ORACLE of the native eligibility kernel K4 (native App layer
Stage 3b, Task 5; spec docs/superpowers/specs/
2026-11-13-native-app-stage3b-weapons-design.md §5).

A verbatim copy, as it stood when Stage 3b retired the in-engine Python
selection, of ``engine.appc.damage_eligibility.select_eligible`` and its
helper ``_radius``, with the tuning knobs it read (``DEFAULT_MAX_ELIGIBLE``,
``PROX_WEIGHT``, ``SIZE_WEIGHT``). Proximity compares by frame through
``engine.systems.frames.system_distance``, which stays live in the engine.

FROZEN (our design): nothing here is maintained alongside the engine. It is
the reference the K4 differentials compare the native kernel against.
⚠️ A change to K4's behaviour changes this oracle IN THE SAME COMMIT, or the
differential no longer proves anything.
"""

# Total eligible ships, INCLUDING the player.
DEFAULT_MAX_ELIGIBLE = 6

# Score weights: proximity vs size.
PROX_WEIGHT = 1.0
SIZE_WEIGHT = 1.0


def _radius(ship) -> float:
    return float(ship.GetRadius()) if hasattr(ship, "GetRadius") else 0.0


def select_eligible(player, ships, *, max_count: int = DEFAULT_MAX_ELIGIBLE):
    """Return a frozenset of id()s eligible for part-severance damage.

    The player (if not None) always claims a slot. Remaining slots go to the
    highest-scoring other ships. With a player, score = PROX_WEIGHT * prox +
    SIZE_WEIGHT * size; without one, score = size only. Deterministic for
    fixed inputs (ties broken by id()).

    `max_count` is assumed >= 1. Player-always (spec §4) takes precedence over
    the cap: the player's slot is seeded before the cap loop, so a degenerate
    max_count=0 still yields the player rather than dropping it.
    """
    ships = list(ships)
    eligible: set = set()
    if player is not None:
        eligible.add(id(player))

    max_r = max((_radius(s) for s in ships), default=0.0) or 1.0

    def score(s) -> float:
        from engine.systems import frames
        size = _radius(s) / max_r
        if player is None:
            return SIZE_WEIGHT * size
        # frames.system_distance is math.inf across frames, so a ship in
        # another frame (e.g. an unrelated set numerically overlapping the
        # player's) scores zero proximity credit no matter how close its raw
        # local coordinates look. Same-frame pairs get the real distance.
        prox = 1.0 / (1.0 + frames.system_distance(s, player))
        return PROX_WEIGHT * prox + SIZE_WEIGHT * size

    others = [s for s in ships if player is None or id(s) != id(player)]
    others.sort(key=lambda s: (-score(s), id(s)))
    for s in others:
        if len(eligible) >= max_count:
            break
        eligible.add(id(s))
    return frozenset(eligible)


def install(mp) -> None:
    """Run this oracle where the engine runs K4 (`mp` a pytest
    monkeypatch): damage_eligibility.update's native_combat.k4_update
    stores this selection instead."""
    from engine.appc import damage_eligibility, native_combat

    def k4_update(player, ships):
        damage_eligibility.set_current(select_eligible(player, ships))
    mp.setattr(native_combat, "k4_update", k4_update)
