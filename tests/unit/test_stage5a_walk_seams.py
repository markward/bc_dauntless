"""Stage 5a Task 6a: the AI walk's seams are native; dispatch is by type.

Spec docs/superpowers/specs/2026-11-16-native-app-stage5a-walk-glue-design.md
R1, R8 (class i), R9. Our design: the SDK sees none of this.

The native walk (native/src/host/aitree.cc) runs the bodies of ai_driver's
walk forwarders (``tick_ai``, ``_dispatch_ai``, the ``_tick_*`` handlers, the
focus helpers, the reconcilers, the S2 names, ``_note_due`` /
``_note_due_ret``) directly, with no module-global lookup, so a patch of one
of those names is not seen by the walk. A node's handler kind is the first of
BuilderAI, PreprocessingAI, ConditionalAI, PriorityListAI, SequenceAI,
RandomAI, PlainAI its type subclasses (``_resolve_dispatch``'s order),
decided once per type; ``_DISPATCH_BY_TYPE`` / ``_resolve_dispatch`` are
consulted only for a type that subclasses none of them (a test type).
"""
import pytest

import _dauntless_host as _h

from engine.appc import ai_driver
from engine.appc.ai import (
    ArtificialIntelligence, BuilderAI, ConditionalAI, PlainAI,
    PreprocessingAI, PriorityListAI, RandomAI, SequenceAI)
from tests.helpers import ai_walk_spy
from tests.helpers.ai_rows import roster_sets
from tests.helpers import ai_fields

US_ACTIVE = ai_driver.US_ACTIVE
US_DONE = ai_driver.US_DONE

#: aitree_walk_counts()' kind order (aitree.cc `enum Kind`): index into the
#: count tuple, after the walks-started entry.
_KIND_INDEX = {
    "_tick_plain": 1, "_tick_priority_list": 2, "_tick_sequence": 3,
    "_tick_random": 4, "_tick_conditional": 5, "_tick_preprocessing": 6,
    "_tick_builder": 7,
}


class _Script:
    """A leaf script counting its Updates; `on_update` runs inside each."""

    def __init__(self, on_update=None, status=US_ACTIVE):
        self.runs = 0
        self._on_update = on_update
        ai_fields.set(self, "_status", status)

    def Update(self):
        self.runs += 1
        if self._on_update is not None:
            self._on_update()
        return self._status

    def GetNextUpdateTime(self):
        return 0.0


def _ship(name, ai):
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetName(name)
    ai_fields.set(ai, "_ship", ship)
    ship.SetAI(ai)
    return ship


def _leaf(script):
    ai = PlainAI()
    ai_fields.set(ai, "_script_instance", script)
    return ai


def _counts():
    return tuple(_h.aitree_walk_counts())


def _delta(before):
    return tuple(a - b for a, b in zip(_counts(), before))


def test_a_patched_tick_ai_is_not_called_by_the_roster(monkeypatch):
    """The roster walks each tree natively; ``ai_driver.tick_ai`` is the
    Python entry point into the walk, not a seam of it (R1, R8)."""
    script = _Script()
    ship = _ship("S", _leaf(script))
    roster_sets(monkeypatch, [("S", [ship])])
    entered = []
    real = ai_driver.tick_ai
    monkeypatch.setattr(ai_driver, "tick_ai",
                        lambda ai, t: entered.append(ai) or real(ai, t))
    walks = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [ship], walks.append)
    before = _counts()
    ai_driver.tick_all_ai(1.0)
    assert walks == [ship]
    assert script.runs == 1
    assert _delta(before)[0] == 1          # one native walk
    assert entered == [], "the roster called a patched tick_ai"


def test_a_handler_for_a_stock_type_in_dispatch_by_type_is_ignored(
        monkeypatch):
    """R9: a stock node class is dispatched by its kind; a handler put in
    ``_DISPATCH_BY_TYPE`` for it is not looked at."""
    called = []
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, PlainAI,
                        lambda ai, t: called.append(ai) or US_DONE)
    script = _Script()
    node = _leaf(script)
    before = _counts()
    status = ai_driver.tick_ai(node, 1.0)
    assert called == []
    assert status == US_ACTIVE and script.runs == 1
    assert _delta(before)[_KIND_INDEX["_tick_plain"]] == 1


class _Foreign(ArtificialIntelligence):
    """A node type outside the stock classes (a test type): an
    ArtificialIntelligence subclass of no stock kind (NotStock; Stage 5c
    P7: every node the walk reaches has a row)."""

    def __init__(self):
        super().__init__()
        ai_fields.set(self, "_contained_ai", None)


def test_a_foreign_type_still_dispatches_through_dispatch_by_type(
        monkeypatch):
    called = []
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Foreign,
                        lambda ai, t: called.append((ai, t)) or 7)
    node = _Foreign()
    before = _counts()
    assert ai_driver.tick_ai(node, 2.0) == 7
    assert called == [(node, 2.0)]
    assert _delta(before)[1:] == (0,) * 7


def _subclass(base):
    return type("My" + base.__name__, (base,), {})


class _Both(BuilderAI, PreprocessingAI):
    pass


_STOCK = (BuilderAI, PreprocessingAI, ConditionalAI, PriorityListAI,
          SequenceAI, RandomAI, PlainAI)


@pytest.mark.parametrize(
    "cls", list(_STOCK) + [_subclass(c) for c in _STOCK] + [_Both],
    ids=lambda c: c.__name__)
def test_the_native_kind_follows_resolve_dispatch(cls, monkeypatch):
    """The kind the walk runs for a node of `cls` is the one
    ``_resolve_dispatch(cls)`` names, with ``_DISPATCH_BY_TYPE`` empty (so
    nothing but the type decides)."""
    monkeypatch.setattr(ai_driver, "_DISPATCH_BY_TYPE", {})
    expected = _KIND_INDEX[ai_driver._resolve_dispatch(cls).__name__]
    node = cls()
    before = _counts()
    ai_driver.tick_ai(node, 1.0)
    delta = _delta(before)
    assert delta[0] == 1 and delta[expected] == 1, delta
    # A builder whose activation succeeded goes on into the preprocessing
    # body (`return _tick_preprocessing(ai, game_time)`); no other kind runs.
    others = [k for k in range(1, 8) if k != expected and delta[k]]
    allowed = [_KIND_INDEX["_tick_preprocessing"]] \
        if expected == _KIND_INDEX["_tick_builder"] else []
    assert all(k in allowed for k in others), delta
    assert ai_driver._DISPATCH_BY_TYPE == {}, "a stock type was cached there"


def test_the_breakdown_hands_timed_dispatch_the_c_handler(monkeypatch):
    """With ``_AI_BREAKDOWN`` set, ``_timed_dispatch`` (the Python profiler
    whose table the breakdown report reads) gets, for a stock type, the
    kind's C handler (OVR-1 fix round 2 F4g: no ``_tick_<kind>`` global is
    read, so a patch of one is not handed; a stock type's
    ``_DISPATCH_BY_TYPE`` entry is not read either), or a foreign type's
    handler. The C handler runs the kind's native body; a Python caller of
    ``_tick_plain`` still reaches the patch."""
    seen = []
    monkeypatch.setattr(ai_driver, "_AI_BREAKDOWN", {})
    monkeypatch.setattr(ai_driver, "_timed_dispatch",
                        lambda h, ai, t: seen.append((h, ai)) or US_ACTIVE)
    patched = []

    def by_name(ai, t):
        patched.append(ai)
        return US_ACTIVE
    monkeypatch.setattr(ai_driver, "_tick_plain", by_name)
    stock_entry = lambda ai, t: US_DONE  # noqa: E731
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, PlainAI, stock_entry)

    def foreign(ai, t):
        return US_ACTIVE
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Foreign, foreign)
    node = _leaf(_Script())
    other = _Foreign()
    ai_driver.tick_ai(node, 1.0)
    ai_driver.tick_ai(other, 1.0)
    assert [ai for _, ai in seen] == [node, other]
    handler = seen[0][0]
    assert handler is not by_name and handler is not stock_entry
    assert seen[1][0] is foreign
    before = _counts()
    assert handler(node, 2.0) == US_ACTIVE
    assert _delta(before)[_KIND_INDEX["_tick_plain"]] == 1
    assert patched == []
    ai_driver._tick_plain(node, 3.0)
    assert patched == [node]


def test_the_breakdown_path_reads_no_tick_global(monkeypatch):
    """OVR-1 fix round 2 F4g (Mark: "remove the python callbacks"): with the
    breakdown on, a walk over several stock kinds times each node's C
    handler through the real ``_timed_dispatch`` and never calls an
    ai_driver ``_tick_<kind>`` global; the breakdown table fills by node
    class as before."""
    monkeypatch.setattr(ai_driver, "_AI_BREAKDOWN", {})
    called = []
    for name in _KIND_INDEX:
        monkeypatch.setattr(ai_driver, name,
                            lambda ai, t, _n=name: called.append(_n))
    from engine.appc.ai import PriorityListAI_Create, SequenceAI_Create
    seq = SequenceAI_Create(None, "seq")
    seq.AddAI(_leaf(_Script()))
    root = PriorityListAI_Create(None, "root")
    root.AddAI(seq, 0)
    before = _counts()
    assert ai_driver.tick_ai(root, 1.0) == US_ACTIVE
    delta = _delta(before)
    assert called == []
    for kind in ("_tick_priority_list", "_tick_sequence", "_tick_plain"):
        assert delta[_KIND_INDEX[kind]] >= 1, (kind, delta)
    assert {"PriorityListAI", "SequenceAI", "PlainAI"} <= set(
        ai_driver._AI_BREAKDOWN), ai_driver._AI_BREAKDOWN


def test_the_roster_spy_sees_each_roster_walk_once_and_no_script_getai(
        monkeypatch):
    """P8's spy: one report per root walk. A script's own ``GetAI`` call is
    not a walk, nor is the roster's still-installed check of a tree that
    ends ``US_DONE`` (the same ship, right after its walk)."""
    calls = {"script": 0}

    def script_reads_getai():
        calls["script"] += 1
        a.GetAI()                     # a script frame: not a walk
    a = _ship("A", _leaf(_Script(script_reads_getai)))
    b = _ship("B", _leaf(_Script(status=US_DONE)))
    c = _ship("C", _leaf(_Script()))
    roster_sets(monkeypatch, [("S", [a, b, c])])
    walks = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [a, b, c], walks.append)
    ai_walk_spy.watch_roster_walks(monkeypatch, [a, b, c], walks.append)
    for i in range(3):
        ai_driver.tick_all_ai(1.0 + i)
    # B's tree ends at its first walk and is ClearAI'd by the roster.
    assert [s.GetName() for s in walks] == ["A", "B", "C", "A", "C", "A", "C"]
    assert calls["script"] == 3


# ── the roster-walk spy's contract ──────────────────────────────────────

class _Probe(ArtificialIntelligence):
    """A foreign root (a NotStock ArtificialIntelligence; Stage 5c P7) whose
    `_DISPATCH_BY_TYPE` handler (below) counts its walks; with `successor`,
    its first walk installs that root on its ship and ends US_DONE (the
    not-still-installed path of the roster's post-walk check)."""

    def __init__(self, ship, successor=None):
        super().__init__()
        ai_fields.set(self, "_contained_ai", None)
        self._ship_ref = ship
        self._successor = successor
        self.walks = 0


def _probe_handler(ai, game_time):
    ai.walks += 1
    if ai._successor is not None:
        ship, nxt = ai._ship_ref, ai._successor
        ai._successor = ai._ship_ref = None
        ship.SetAI(nxt)
        return US_DONE
    return US_ACTIVE


def test_the_spy_does_not_report_the_post_walk_check_after_a_successor(
        monkeypatch):
    """A tree that ends US_DONE after installing a successor: the roster
    sets `_done_event_fired` on the WALKED root, then makes the
    still-installed check on the ship row (Stage 9+10 Task B4: no GetAI
    call), which names the successor (its flag still False). The check is
    not a walk."""
    from engine.appc.ships import ShipClass
    monkeypatch.setitem(ai_driver._DISPATCH_BY_TYPE, _Probe, _probe_handler)
    ship = ShipClass()
    ship.SetName("S")
    successor = _Probe(ship)
    first = _Probe(ship, successor)
    ship.SetAI(first)
    roster_sets(monkeypatch, [("S", [ship])])
    walks = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [ship], walks.append)
    ai_driver.tick_all_ai(1.0)
    assert (first.walks, successor.walks) == (1, 0)
    assert walks == [ship]
    ai_driver.tick_all_ai(2.0)
    assert (first.walks, successor.walks) == (1, 1)
    assert walks == [ship, ship]


def test_the_spy_does_not_report_an_ai_less_ship(monkeypatch):
    """An AI-less ship is never walked (the native roster skips it from its
    row)."""
    a = _ship("A", _leaf(_Script()))
    from engine.appc.ships import ShipClass
    b = ShipClass()
    b.SetName("B")
    roster_sets(monkeypatch, [("S", [a, b])])
    walks = []
    ai_walk_spy.watch_roster_walks(monkeypatch, [a, b], walks.append)
    for i in range(2):
        ai_driver.tick_all_ai(1.0 + i)
    assert walks == [a, a]
