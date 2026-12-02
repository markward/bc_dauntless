"""Due-time tree walking: a ship's AI tree is skipped while nothing is due.

Measured at 100 ships: 100 trees walked per tick, 87% executing nothing. A tree
now records the earliest _next_update_time it saw while being walked and is not
walked again until then, capped at AI_MAX_SLEEP_TICKS.

What these tests protect is the SCHEDULING CONTRACT, not the speed:

  - a node that is due must still run on the tick it is due
  - a tree containing an every-tick node must never sleep
  - the cap must actually cap, because a due time is only trustworthy for the
    nodes the walk reached (an inactive branch's conditions are silent by
    design), and the cap is what bounds that blindness
  - the escape hatch must restore exact per-tick walking

A blanket every-N-ticks stride was tried first and rejected: it was faster but
delayed nodes that WERE due, which measurably changed combat. The last test
here is the shape of that regression.
"""
import _dauntless_host as _h
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

from engine.appc import ai_driver
from engine.appc.ai import ArtificialIntelligence
from tests.helpers.ai_rows import roster_sets
from engine.appc.ai_driver import tick_all_ai, US_ACTIVE
from engine.appc.ships import ShipClass
from tests.helpers.rowless import forget_row
from tests.helpers import ai_fields
from tests.helpers import ship_members


class _Ship(ShipClass):
    """A real ShipClass (the native roster reads the set index, whose ship
    flag is isinstance ShipClass) carrying a test node as its AI."""

    def __init__(self, name, ai):
        super().__init__()
        self.SetName(name)
        ship_members.put(self, _ai=ai)


class _Node(ArtificialIntelligence):
    """AI node with an explicit cadence, counting the ticks it is WALKED: a
    NotStock ArtificialIntelligence (Stage 5c P7: every node the walk
    reaches has a row), dispatched through _DISPATCH_BY_TYPE."""

    def __init__(self, interval):
        super().__init__()
        self._interval = interval
        ai_fields.set(self, "_contained_ai", None)
        self.walks = 0
        self.runs = 0


def _handler(ai, game_time):
    """Stands in for _tick_plain: reports its due time, runs only when due."""
    ai.walks += 1
    ai_driver._note_due(ai_fields.attr(ai, "_next_update_time"))
    if game_time < ai_fields.attr(ai, "_next_update_time"):
        return US_ACTIVE
    ai.runs += 1
    ai_fields.set(ai, "_next_update_time", game_time + ai._interval)
    ai_driver._note_due(ai_fields.attr(ai, "_next_update_time"))
    return US_ACTIVE


@pytest.fixture
def scene(monkeypatch):
    """One ship, one node, driven through the real tick_all_ai (the native
    roster; phase 6 AI part 4: it keeps every contract)."""
    made = {}

    def build(interval, max_sleep=4):
        node = _Node(interval)
        ship = _Ship("S", node)
        ai_fields.set(node, "_ship", ship)
        monkeypatch.setattr(ai_driver, "AI_MAX_SLEEP_TICKS", max_sleep)
        ai_driver._DISPATCH_BY_TYPE[_Node] = _handler
        # The roster is the real sets (read through the set index).
        roster_sets(monkeypatch, [("S", [ship])])
        made["node"] = node
        made["ship"] = ship
        return node, ship

    yield build
    ai_driver._DISPATCH_BY_TYPE.pop(_Node, None)


def _run(ticks, dt=1.0 / 60.0, start=0.0):
    t = start
    for _ in range(ticks):
        t += dt
        tick_all_ai(game_time=t)
    return t


def test_an_every_tick_node_is_never_slept_through(scene):
    """interval 0.0 means due every tick. Such a tree must be walked every
    tick -- this is the PlainAI steering case the blanket stride broke."""
    node, _ = scene(interval=0.0)
    _run(30)
    assert node.walks == 30, "an every-tick node was slept through"
    assert node.runs == 30


def test_a_long_cadence_node_sleeps_but_only_to_the_cap(scene):
    """A 10-second cadence would allow a 600-tick sleep; the cap holds it to 4
    so an unnoticed condition change cannot go unseen for ten seconds."""
    node, _ = scene(interval=10.0, max_sleep=4)
    _run(60)
    # 60 ticks, walked at most every 4th -> ~15 walks, and certainly not 60.
    assert node.walks <= 16, "the cap did not cap: %d walks" % node.walks
    assert node.walks >= 12, "slept far past the cap: %d walks" % node.walks
    assert node.runs == 1, "a 10 s cadence node ran %d times in 1 s" % node.runs


def test_a_due_node_still_runs_on_the_tick_it_is_due(scene):
    """The contract that matters: sleeping must not DELAY anything.

    A 0.1 s cadence is 6 ticks, longer than the 4-tick cap, so the tree sleeps
    between runs -- and must still fire on schedule."""
    node, _ = scene(interval=0.1, max_sleep=4)
    _run(60)                      # one simulated second
    assert node.runs == 10, (
        "a 0.1 s cadence node ran %d times in 1 s -- sleeping delayed it"
        % node.runs)


def test_max_sleep_zero_restores_exact_per_tick_walking(scene):
    """The documented escape hatch. If this stops working, the 'set 0 to
    restore' comment is a claim nobody checked."""
    node, _ = scene(interval=10.0, max_sleep=0)
    _run(30)
    assert node.walks == 30


def test_a_ship_seen_for_the_first_time_is_walked_immediately(scene):
    """No stale due time may keep a freshly-spawned ship inert -- a mission
    dropping a wave mid-fight would show it as a visible hitch."""
    node, _ = scene(interval=10.0, max_sleep=4)
    _run(1)
    assert node.walks == 1
    assert node.runs == 1


def test_due_stamp_owned(scene):
    """Stage 3c Task 9 (spec 5.1; our design): the due stamp lives in the
    ship's mirror row, never in its __dict__, and reads back as the slot's
    minimum (the handler notes the node's due time 0.0 before it runs)."""
    node, ship = scene(interval=10.0, max_sleep=4)
    _run(1)
    assert "_ai_next_walk_due" not in ship.__dict__  # owned-guard: asserts the row owns it (absent from __dict__)
    assert ship_members.get(ship, '_ai_next_walk_due') == 0.0


def test_a_row_less_ship_is_refused_and_counted(scene):
    """Stage 3e Task 6 (spec §4; our design): the roster (native under
    both walkers) refuses a ship with no mirror row: its tree is not
    walked, counted every tick (ai_roster_refusals no_row; stock = 0).
    Before, it was walked every tick with no stamp kept."""
    node, ship = scene(interval=10.0, max_sleep=4)
    forget_row(ship)            # row-less via forget_rows (3e Task 6)
    assert handle_of(ship) is None
    before = ai_driver.roster_refusals()["no_row"]
    _run(30)
    assert node.walks == 0, "a row-less ship was walked"
    assert ai_driver.roster_refusals()["no_row"] - before == 30


def test_sleeping_actually_skips_walks(scene):
    """Guard on the saving itself. Every test above passes if sleeping never
    engages -- the correctness properties are all satisfied by walking always.
    This one fails if the optimisation quietly stops optimising."""
    node, _ = scene(interval=10.0, max_sleep=4)
    _run(40)
    assert node.walks < 40, "nothing slept; the scheduler is a no-op"


def test_a_due_stamp_from_a_previous_mission_cannot_freeze_a_ship(scene):
    """_ai_next_walk_due is an ABSOLUTE game time, and the engine zeroes game
    time on mission (re)load -- host_loop.reset_sdk_globals sets
    g_kTimerManager._time = 0.0.

    A ship object surviving that reset carries a due stamp from the old epoch,
    now unreachably far in the future. The gate is a bare `game_time < due`, so
    the ship's entire AI tree is skipped forever: it stops steering, stops
    firing, stops reacting, and nothing logs anything.

    The clamp belongs on the READ rather than the write -- that makes "no ship
    sleeps longer than the cap" an invariant of the scheduler itself instead of
    something every future write site has to remember.
    """
    node, ship = scene(interval=0.1, max_sleep=4)

    # Run out at a late epoch so a real due stamp is written.
    _run(60, start=300.0)
    stale = ship_members.get(ship, '_ai_next_walk_due')
    assert stale is not None and stale > 100.0, (
        f"expected a due stamp in the old epoch, got {stale!r}")

    # The mission reload: the clock restarts, this ship object survives.
    walks_before = node.walks
    _run(600, start=0.0)      # ten seconds of game time, far past any cap

    assert node.walks > walks_before, (
        "the AI tree was never walked again after the clock was zeroed "
        f"(stale due={stale!r}); the ship is frozen for the rest of the session")


def _has_ai(ship):
    import _dauntless_host as h
    return h.combat_dump(handle_of(ship))["has_ai"]


def test_the_has_ai_row_flag_follows_every_ai_writer():
    """Stage 3c Task 10 (spec 5.2; our design): the native roster skips a ship
    with no AI from its row's has_ai flag, so every writer of the AI slot
    pushes it: SetAI, ClearAI, the death teardown, the delete teardown, a
    rock's conversion, and a row registered after the slot was written."""
    from engine.appc import ai_teardown, native_combat, ship_death
    from engine.appc.ai import PlainAI
    from engine.appc.ships import ShipClass
    from engine.rocks.rock import become_rock
    ship = ShipClass()
    assert _has_ai(ship) == 0
    ship.SetAI(PlainAI())
    assert _has_ai(ship) == 1
    ship.ClearAI()
    assert _has_ai(ship) == 0
    ship.SetAI(PlainAI())
    ai_teardown.tear_down(ship)
    assert ship.GetAI() is None and _has_ai(ship) == 0
    ship.SetAI(PlainAI())
    _h.death_mark_dead(ship)
    assert ship.GetAI() is None and _has_ai(ship) == 0
    ship.SetAI(PlainAI())
    forget_row(ship)
    native_combat.register(ship, "Object")
    assert _has_ai(ship) == 1
    rock = ShipClass()
    rock.SetAI(PlainAI())
    become_rock(rock)
    assert _has_ai(rock) == 0


def test_has_ai_is_pushed_when_the_mirror_goes_live():
    """Ships built before the first configure() have no rows (Stage 7a
    D1); configure() gives them rows and pushes has_ai from their
    __dict__, so the roster never skips a ship that got its AI before it
    (nor walks one that lost it)."""
    from engine.appc import native_combat
    from engine.appc.ai import PlainAI
    from engine.appc.ships import ShipClass
    native_combat._unconfigure()
    got, lost = ShipClass(), ShipClass()
    # SetAI / ClearAI refuse a ship with no native record (C runtime phase 2
    # Task 13, ruling T14-1): the root is written through the bridge's owned
    # descriptor, whose deferred push this pins (Task 20 deletes both).
    ship_members.put(lost, _ai=PlainAI())
    ship_members.put(got, _ai=PlainAI())
    ship_members.put(lost, _ai=None)
    assert handle_of(got) is None and handle_of(lost) is None
    native_combat.configure({})
    assert (_has_ai(got), _has_ai(lost)) == (1, 0)
