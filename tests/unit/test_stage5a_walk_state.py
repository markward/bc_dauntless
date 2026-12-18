"""Stage 5a Task 6b: the AI walk's scratch state is C++ (spec R10, §2 item 6).
Our design: the SDK sees none of this.

The walk state (the depth counter, the one-slot out-of-action cache, the
reached / reached-all / reached-ids / pending-GotFocus lists) was six module
globals of ai_driver. It is now one process-wide record in
native/src/host/aitree.cc:

* reset field by field when each ROOT walk starts, in Python's order, so a
  root walk's lists live until the next root walk starts (P3: the lifetime
  the differential's lifetime scenes pin against the frozen oracle);
* dropped when ``aitree_tick_all`` returns (where the game loop called
  ``release_root_scratch()``) and by ``aitree_release_walk_state()`` (the
  test reset), never inside a walk;
* a root walk nested in another replaces it, and the outer root adopts the
  inner walk's lists (R10; pinned by the walk differential's
  ``test_a_nested_root_walk_from_the_root_end``).

The finaliser probes are a foreign node type (dispatched through
``_DISPATCH_BY_TYPE``); a root's own lists hold no reference to it (its row
holds its handle, its keep leaves it out: Stage 5c P20), so nothing but the
walk state and the caller's locals holds one after its walk.
"""
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai import ArtificialIntelligence, PlainAI
from engine.appc.ai_driver import tick_ai, tick_all_ai
from tests.helpers.ai_rows import roster_sets
from tests.helpers import ai_fields
from tests.helpers import ship_members

US_ACTIVE = ai_driver.US_ACTIVE


class _Probe(ArtificialIntelligence):
    """A foreign node (an ArtificialIntelligence of no stock kind, NotStock;
    Stage 5c P7): its handler records the finaliser log at each dispatch and
    runs `then`; its `__del__` appends its name to the log. The root-end
    reconcilers store `_focused_preprocessors` / `_active_nodes` in the
    root's row (Stage 5c Task 8, R10), whose keep tuple leaves the root
    itself out (P20), so a root does not hold itself."""

    def __init__(self, name, log, then=None):
        super().__init__()
        self.name = name
        self.log = log
        self.then = then
        self.seen = []

    def __del__(self):
        self.log.append(self.name)


def _handler(ai, game_time):
    ai.seen.append(list(ai.log))
    if ai.then is not None:
        ai.then(ai)
    return US_ACTIVE


@pytest.fixture(autouse=True)
def _probe_handler(monkeypatch):
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Probe, _handler)
    _h.aitree_release_walk_state()


def test_the_walk_state_is_not_a_module_global():
    for name in ("_focus_depth", "_ooa_cache", "_reached_this_tick",
                 "_reached_this_tick_all", "_reached_this_tick_all_ids",
                 "_pending_got_focus", "release_root_scratch"):
        assert not hasattr(ai_driver, name), name


def test_focus_depth_is_zero_between_walks_and_after_an_escape():
    log = []
    depths = []

    def inner_then(ai):
        depths.append(_h.aitree_focus_depth())

    inner = _Probe("inner", log, inner_then)

    def outer_then(ai):
        depths.append(_h.aitree_focus_depth())
        tick_ai(inner, 0.0)                       # a non-root walk

    outer = _Probe("outer", log, outer_then)
    assert _h.aitree_focus_depth() == 0
    assert tick_ai(outer, 0.0) == US_ACTIVE
    assert depths == [1, 2]
    assert _h.aitree_focus_depth() == 0

    def boom(ai):
        raise ValueError("escape")
    raising = _Probe("raising", log, boom)
    with pytest.raises(ValueError, match="escape"):
        tick_ai(raising, 0.0)
    assert _h.aitree_focus_depth() == 0


def test_a_direct_root_walk_keeps_its_state_until_the_next_root_walk():
    log = []
    probe = _Probe("P", log)
    assert tick_ai(probe, 0.0) == US_ACTIVE
    del probe
    assert log == [], "the root walk's state let its node go at its end"
    other = _Probe("Q", log)
    assert tick_ai(other, 0.0) == US_ACTIVE
    # Released when the next root walk started: before Q's handler ran.
    assert other.seen == [["P"]], other.seen


def test_the_roster_drops_the_state_when_it_returns(monkeypatch):
    from engine.appc.ships import ShipClass
    log = []

    def detach(ai):
        ship_members.put(ship, _ai=None)                           # leaves the tree

    ship = ShipClass()
    ship.SetName("S")
    ship_members.put(ship, _ai=_Probe("P", log, detach))
    roster_sets(monkeypatch, [("S", [ship])])
    tick_all_ai(game_time=1.0 / 60.0)
    assert log == ["P"], "the roster returned with the walk state held"


def test_release_walk_state_refuses_inside_a_walk():
    got = []

    class _Script:
        def Update(self):
            got.append(_h.aitree_release_walk_state())
            return US_ACTIVE

        def GetNextUpdateTime(self):
            return 0.0

    ai = PlainAI()
    ai_fields.set(ai, "_script_instance", _Script())
    tick_ai(ai, 0.0)
    assert got == [False]
    # The state survived the refused release: the root walk's own state is
    # still there to drop.
    assert _h.aitree_release_walk_state() is True


def test_release_walk_state_reports_what_it_dropped():
    log = []
    assert _h.aitree_release_walk_state() is False     # nothing held
    probe = _Probe("P", log)
    tick_ai(probe, 0.0)
    del probe
    assert log == []
    assert _h.aitree_release_walk_state() is True
    assert log == ["P"]
    assert _h.aitree_release_walk_state() is False
