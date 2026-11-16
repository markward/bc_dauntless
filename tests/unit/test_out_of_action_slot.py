"""The AI walk's out-of-action check and its single-slot cache.

A dying or dead ship issues no new orders: `_dispatch_ai` returns US_DONE
for any node whose ship is out of action, without running it. The fact is
per SHIP per root tick, so it is cached in a single slot keyed on ship
identity (the oracle's `ai_driver._ooa_cache`; since Stage 5a Task 6b a
field of the native walk state, aitree.cc `WalkState`) and reset at each
root tick. What the slot holds is pinned by its effect: a later node of the
same root walk on the slot's ship is served from it (no new computation).

Since native App layer Stage 5a Task 1 the walk decides the fact in C (our
design; the SDK cannot see the call): a ship that is a `DamageableObject` is
out of action when `IsDying()` or `IsDead()` (the C getters, both read, in
that order); anything else (a Waypoint, a Planet's placement, a test fake)
is walked as alive, because IsDying / IsDead are DamageableObject surface
only (SDK App.py). `ship_death._out_of_action` keeps its Python body for its
other callers (spec R2) and is never called by the walk.

What is pinned here is the scoping (a ship that dies between root ticks is
seen on the next one, two ships in the same tick do not share an answer, a
grafted subtree of another ship gets its own verdict) and that the cache is
consulted (one native computation per ship per root tick).
"""
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver, objects, ship_death
from engine.appc.ai_driver import tick_ai, US_DONE, US_ACTIVE


def _ship(name="S"):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    return ship


class _Node:
    """Minimal AI node: reports which ship it belongs to and counts ticks."""
    _status = US_ACTIVE
    _has_focus = False

    def __init__(self, ship):
        self._ship = ship
        self.ticks = 0
        self._contained_ai = None
        self._next_update_time = 0.0

    def GetShip(self):
        return self._ship

    def IsInterruptable(self):
        return True

    # Root reconciliation calls these on every node it reached; a bare double
    # without them fails in _reconcile_active, not in the gate under test.
    def SetActive(self, *a):
        self._active = True

    def SetInactive(self, *a):
        self._active = False

    def GetContainedAI(self):
        return self._contained_ai


def _handler(ai, game_time):
    """Counts, then walks the contained node and then each node in `_then`
    (non-root tick_ai calls), so the test observes exactly whether the gate
    let each node run."""
    ai.ticks += 1
    if ai._contained_ai is not None:
        tick_ai(ai._contained_ai, game_time)
    for node in getattr(ai, "_then", ()):
        tick_ai(node, game_time)
    return US_ACTIVE


@pytest.fixture(autouse=True)
def _install_handler():
    ai_driver._DISPATCH_BY_TYPE[_Node] = _handler
    yield
    ai_driver._DISPATCH_BY_TYPE.pop(_Node, None)


def test_a_live_ship_ticks_and_a_dying_one_does_not():
    live = _Node(_ship("Live"))
    dying_ship = _ship("Dying")
    dying_ship.SetDying(1)
    dying = _Node(dying_ship)
    assert tick_ai(live, 0.0) == US_ACTIVE
    assert live.ticks == 1
    assert tick_ai(dying, 0.0) == US_DONE
    assert dying.ticks == 0


def test_a_dead_ship_is_out_of_action():
    ship = _ship("Dead")
    ship.SetDead()
    node = _Node(ship)
    assert tick_ai(node, 0.0) == US_DONE
    assert node.ticks == 0


def test_a_life_time_below_the_threshold_is_dying(monkeypatch):
    """IsDying reads objects.DYING_THRESHOLD at call time, so the walk does
    too: no copy of the threshold is taken anywhere."""
    ship = _ship("Short")
    ship.SetLifeTime(5.0)
    node = _Node(ship)
    assert tick_ai(node, 0.0) == US_DONE
    monkeypatch.setattr(objects, "DYING_THRESHOLD", 1.0)
    assert tick_ai(node, 0.0) == US_ACTIVE
    assert node.ticks == 1


def test_two_ships_in_the_same_tick_do_not_share_the_slot():
    """The slot holds one ship. Ship B must not inherit ship A's answer just
    because A was asked first -- which is what a slot reset only at frame
    boundaries would do."""
    ship_a = _ship("A")
    ship_b = _ship("B")
    ship_b.SetDying(1)
    a, b = _Node(ship_a), _Node(ship_b)

    for _ in range(5):
        assert tick_ai(a, 0.0) == US_ACTIVE
        assert tick_ai(b, 0.0) == US_DONE
    assert a.ticks == 5
    assert b.ticks == 0


def test_a_ship_that_dies_between_root_ticks_is_seen_on_the_next_one():
    """The reason the slot is reset per ROOT tick rather than held longer."""
    ship = _ship()
    node = _Node(ship)

    assert tick_ai(node, 0.0) == US_ACTIVE
    assert node.ticks == 1

    ship.SetDying(1)
    assert tick_ai(node, 0.0) == US_DONE, (
        "the slot outlived its root tick and served a stale 'alive'")
    assert node.ticks == 1


def test_a_ship_that_revives_between_root_ticks_is_also_seen():
    """Symmetric case -- a cached True must not latch either. Reviving is not
    a real game transition, but a cache that cannot go both ways is a cache
    with a hidden direction."""
    ship = _ship()
    ship.SetDying(1)
    node = _Node(ship)

    assert tick_ai(node, 0.0) == US_DONE
    ship.SetDying(0)
    assert tick_ai(node, 0.0) == US_ACTIVE
    assert node.ticks == 1


def test_one_death_check_per_ship_per_root_tick():
    """Guard against the saving quietly disappearing: within one root tick
    the ship is decided ONCE however many nodes are visited."""
    ship = _ship()
    parent = _Node(ship)
    child = _Node(ship)
    parent._contained_ai = child

    before = _h.aitree_death_checks()
    tick_ai(parent, 0.0)
    assert parent.ticks == 1 and child.ticks == 1, "the child never ran"
    assert _h.aitree_death_checks() - before == 1    # (ship, alive) served


def test_a_grafted_subtree_of_another_ship_uses_its_own_verdict():
    """HelmMenuHandlers.OverrideAIInternal grafts a tree driving another
    ship: within one root walk each ship gets its own verdict."""
    live = _ship("A")
    dying = _ship("B")
    dying.SetDying(1)
    parent = _Node(live)
    grafted = _Node(dying)
    again = _Node(dying)
    parent._contained_ai = grafted
    parent._then = [again]

    before = _h.aitree_death_checks()
    assert tick_ai(parent, 0.0) == US_ACTIVE
    assert parent.ticks == 1 and grafted.ticks == 0
    # B's second node is served (B, dead) from the slot: no third decision.
    assert again.ticks == 0
    assert _h.aitree_death_checks() - before == 2


def test_back_on_the_first_ship_after_a_grafted_dying_one():
    """The B -> A direction: after a node on dying B moved the slot to
    (B, dead), the next node on live A re-decides and runs. A slot that
    served B's verdict to A (a dead verdict latched for the rest of the
    root walk) would leave A's second node US_DONE."""
    a = _ship("A")
    b = _ship("B")
    b.SetDying(1)
    parent = _Node(a)
    grafted = _Node(b)
    second = _Node(a)
    third = _Node(a)
    parent._then = [grafted, second, third]

    before = _h.aitree_death_checks()
    assert tick_ai(parent, 0.0) == US_ACTIVE
    assert grafted.ticks == 0
    assert parent.ticks == 1 and second.ticks == 1
    assert third.ticks == 1                              # (A, alive) served
    assert _h.aitree_death_checks() - before == 3        # A, B, A again


def test_a_non_damageable_ship_is_walked_as_alive():
    """IsDying / IsDead are DamageableObject surface. A Waypoint has
    neither, so it reads alive under any check (a regression guard only);
    `_NotDamageable` is the case that exercises the type test: it defines
    IsDying / IsDead returning True and is still alive, because the walk
    tests the type, not the methods."""
    from engine.appc.placement import Waypoint

    class _NotDamageable:
        def IsDying(self):
            return True

        def IsDead(self):
            return True

    for ship in (Waypoint(), _NotDamageable()):
        node = _Node(ship)
        assert tick_ai(node, 0.0) == US_ACTIVE, ship
        assert node.ticks == 1


def test_the_walk_never_calls_out_of_action(monkeypatch):
    def _raise(ship):
        raise AssertionError("the walk called ship_death._out_of_action")
    monkeypatch.setattr(ship_death, "_out_of_action", _raise)
    node = _Node(_ship())
    assert tick_ai(node, 0.0) == US_ACTIVE
    assert node.ticks == 1
