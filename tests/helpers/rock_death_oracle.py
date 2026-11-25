"""Frozen oracle: the deleted Python rocks.death.begin and _life
(engine/rocks/death.py, copied verbatim from 038807827), the specification
the C body (native/src/host/rocks_native.h THE ROCK DEATH) is diffed
against (tests/unit/test_rock_death_native.py). Never imported by engine/.

The one change: the set-less warning's once-flag is this module's own
(`_warned_setless`; reset it with `reset()`).
"""
import _dauntless_host as _h

import engine.dev_mode as dev_mode
from engine.rocks.death import is_dying_rock, kRockDeathLife

_warned_setless = False


def reset():
    global _warned_setless
    _warned_setless = False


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
