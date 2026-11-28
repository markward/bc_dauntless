"""Per-frame hull-damage eligibility.

Only a bounded set of ships records part-severance damage: the player
(always) plus the N highest-scoring others, where score combines proximity
to the player and ship size (spec §4). The selection result is stored as a
module-level set of object ids that engine.appc.hit_feedback reads before
attributing a hit to a part (part_severance).

The selection is the native K4 kernel's (native_combat.k4_update since
native App layer Stage 3b; its frozen Python oracle, select_eligible, is
recorded as tests/fixtures/k4_eligibility_vectors.json.gz and deleted in
C runtime phase 2 hygiene slice 2.6); update() is the impure glue that resolves the
current player via App and refreshes the stored set once per combat tick
(called from engine.host_loop._advance_combat). K4 reads the cap and the
weights below at each call.

Proximity (Plan 2, system-frames spec §1) compares by FRAME, not raw
world-space numbers: a ship in another frame (a different set unrelated to
the player's) scores zero proximity credit no matter how close its raw local
coordinates look, since 1.0 / (1.0 + inf) == 0.0. Same-frame pairs get the
real distance.
"""

# Total eligible ships, INCLUDING the player. Tuning knob.
DEFAULT_MAX_ELIGIBLE = 6

# Score weights: proximity vs size. Tuning knobs.
PROX_WEIGHT = 1.0
SIZE_WEIGHT = 1.0

_current: frozenset = frozenset()


def set_current(ids) -> None:
    """Replace the stored eligible-id set."""
    global _current
    _current = frozenset(ids)


def current() -> frozenset:
    """The current eligible-id set."""
    return _current


def is_eligible(ship) -> bool:
    """True iff `ship` is in the current eligible set."""
    return id(ship) in _current


def reset() -> None:
    """Clear eligibility (tests, mission swaps, view-mode transitions): the
    stored set, and the rows K4 marked (obj_eligible, Stage 9+10 Task A1)."""
    set_current(frozenset())
    _native_combat.k4_clear_marks()


def update(ships) -> None:
    """Resolve the current player via App and refresh the eligible set.

    Called once per combat tick before hits are processed. Safe when no game
    / player is available (size-only selection). The K4 kernel decides the
    set (native_combat.k4_update; a refusal leaves no ship eligible, hull
    only).
    """
    try:
        import App
        game = App.Game_GetCurrentGame() if hasattr(App, "Game_GetCurrentGame") else None
        player = game.GetPlayer() if game is not None and hasattr(game, "GetPlayer") else None
    except Exception:
        player = None
    _native_combat.k4_update(player, ships)


# K4 (native_combat.k4_update, C since T20 slice 20-I2b) reads
# DEFAULT_MAX_ELIGIBLE and the weights from this module by name at each
# call, and stores its verdict through set_current.
from engine.appc import native_combat as _native_combat  # noqa: E402
