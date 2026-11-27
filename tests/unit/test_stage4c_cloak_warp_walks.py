"""Native App layer Stage 4c Task 5 (spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md section 2.5, R1, R2, R5):
the per-tick warp-state walk visits only CANDIDATE ships, in roster order;
its per-ship bodies are native since Stage 4d Task 5.

- tick_warp_states walks the `warp_active` roster: ships whose warp engine's
  row holds a slide (`_dewarp_drive`) or a transition (`_transition_remaining`),
  both owned by the row since Stage 4d Task 5.

The roster proves idle ships are never admitted. The walk's comparison with
its frozen oracle is tests/unit/test_stage4d_warp_state_step.py since Stage
4d Task 5 froze the bodies (the oracle no longer calls the engine's).

The defensive-cloak walk this file also covered is native whole since Stage
4d Task 3 (no Python runs between its members any more): its differential
against the same oracle is tests/unit/test_stage4d_defensive_cloak.py.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import App
import pytest
from tests.helpers import sub_members as _sm

import _dauntless_host as _h
from engine.appc import warp_state
from engine.appc.placement import PlacementObject
from engine.appc.sets import SetClass_Create
from engine.appc.ships import ShipClass
from engine.appc.subsystems import WarpEngineSubsystem

W = WarpEngineSubsystem
DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _isolate():
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    yield
    App.g_kSetManager._sets.clear()
    warp_state.reset()


def _set(name):
    s = App.g_kSetManager.GetSet(name)
    if s is None:
        s = SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
    return s


def _sub_row(sub):
    return _h.combat_dump(handle_of(sub))


# ── Warp states ─────────────────────────────────────────────────────────────

# Labels by id: a second identifier renames a ship (AddObjectToSet's
# SetName), so the spies name ships by the label they were built with.
_LABEL = {}


def _label(ship):
    return _LABEL[id(ship)]


def _warp_ship(keep, set_name, name, *, warp=True):
    s = ShipClass()
    _LABEL[id(s)] = name
    s.SetName(name)
    if warp:
        s.SetWarpEngineSubsystem(WarpEngineSubsystem("Warp " + name))
    _set(set_name).AddObjectToSet(s, name)
    keep.append(s)
    return s


def _start_drive(s, x):
    sub = s.GetWarpEngineSubsystem()
    p = PlacementObject()
    p.SetTranslateXYZ(x, 0.0, 0.0)
    sub.SetPlacement(p)
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)


def _start_transition(s, t):
    sub = s.GetWarpEngineSubsystem()
    sub.SetWarpEffectTime(t)
    sub.TransitionToState(W.WES_DEWARP_BEGINNING)


def _admitted():
    return [_label(o) for o, _h_ in _h.combat_roster_iter("warp_active")]


def test_warp_rows_follow_every_writer():
    """What the roster reads, the warp engine's OWNED slide and transition
    (Stage 4d Task 5: `_dewarp_drive`, `_transition_remaining` in the row),
    follows every writer, direct writes included."""
    keep = []
    s = _warp_ship(keep, "A", "s")
    sub = s.GetWarpEngineSubsystem()
    assert (_sub_row(sub)["_dewarp_drive"],
            _sub_row(sub)["_transition_remaining"]) == ([], [])
    _start_transition(s, 0.05)
    assert _sub_row(sub)["_transition_remaining"] == [0.05]
    for _ in range(4):
        sub.tick_transition(DT)
    assert _sm.get(sub, "_transition_remaining") is None
    assert _sub_row(sub)["_transition_remaining"] == []
    _start_transition(s, 1.0)
    sub.SetWarpState(W.WES_NOT_WARPING)
    assert _sub_row(sub)["_transition_remaining"] == []
    _start_drive(s, 50.0)
    assert len(_sub_row(sub)["_dewarp_drive"]) == 16
    assert _sub_row(sub)["_transition_remaining"] == [1.0]  # its effect time
    sub._end_dewarp_drive()
    assert _sub_row(sub)["_dewarp_drive"] == []
    _sm.put(sub, _dewarp_drive=(0.0,) * 6 + (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
            + (0.0,))                               # a direct write
    assert len(_sub_row(sub)["_dewarp_drive"]) == 16
    _sm.put(sub, _transition_remaining=None)
    assert _sub_row(sub)["_transition_remaining"] == []


def test_warp_walk_visits_only_active_ships():
    """Idle ships are never admitted: the warp_active roster yields only
    the ACTIVE ships, in roster order, until they land."""
    keep = []
    for i in range(5):
        _warp_ship(keep, "A", "idleA%d" % i)
    drive = _warp_ship(keep, "A", "drive")
    _warp_ship(keep, "B", "nowarp", warp=False)
    trans = _warp_ship(keep, "B", "trans")
    for i in range(4):
        _warp_ship(keep, "B", "idleB%d" % i)
    _start_drive(drive, 80.0)
    _start_transition(trans, 1.0)
    assert _admitted() == ["drive", "trans"]
    # Both land; then nobody is admitted at all.
    for _ in range(130):
        warp_state.tick_warp_states(DT)
    assert _admitted() == []


def test_the_drive_end_drops_the_placement_it_kept():
    """_end_dewarp_drive writes `_placement = None` as the deleted body did:
    the handle AND its keep go, so the placement the slide ended on is no
    longer kept alive by the engine (T20 slice 20-Xa; 20-WE review X m1:
    the keep stayed until the next SetPlacement)."""
    keep = []
    s = _warp_ship(keep, "A", "s")
    sub = s.GetWarpEngineSubsystem()
    _start_drive(s, 50.0)
    assert sub.GetPlacement() is not None and "_placement_keep" in vars(sub)
    sub._end_dewarp_drive()
    assert sub.GetPlacement() is None
    assert "_placement_keep" not in vars(sub)


def test_a_slide_the_native_step_ends_drops_the_placement_it_kept():
    """The game's own slide end (warp_state.tick_warp_states ->
    combat_warp_states_step -> warp_in_step's commit, `_placement` -1)
    drops the keep too, as the deleted `_end_dewarp_drive`'s
    `self._placement = None` did (T20 slice 20-Xa fix round 1; 20-Xa
    review Y I-2: only the Python-callable end dropped it)."""
    keep = []
    s = _warp_ship(keep, "A", "native-end")
    sub = s.GetWarpEngineSubsystem()
    _start_drive(s, 50.0)
    assert "_placement_keep" in vars(sub)
    for _ in range(200):
        warp_state.tick_warp_states(DT)
    assert not sub.is_dewarp_driving()
    assert sub.GetPlacement() is None
    assert "_placement_keep" not in vars(sub)


def test_a_slide_still_running_keeps_its_placement_keep(monkeypatch):
    """20-Xa re-review minor: the native step drops a warp engine's
    `_placement_keep` only when its record's placement is -1 (the slide
    it ended). A slide still running keeps it: its placement a live
    referent (a handle) or one the mirror cannot name (-2: a placement
    built with no row), after a step that did not end it (T20 slice 20-Xb)."""
    from engine.appc import native_combat as nc
    keep = []
    rowed = _warp_ship(keep, "A", "rowed-placement")
    _start_drive(rowed, 5000.0)                  # far: not ended in a step
    ghost_ship = _warp_ship(keep, "A", "unnamed-placement")
    sub = ghost_ship.GetWarpEngineSubsystem()
    with monkeypatch.context() as m:
        m.setattr(nc, "register", lambda *a, **k: None)
        ghost = PlacementObject()               # no row: a -2 referent
    assert handle_of(ghost) is None
    ghost.SetTranslateXYZ(5000.0, 0.0, 0.0)
    sub.SetPlacement(ghost)
    sub.SetWarpState(W.WES_WARPING)
    sub.TransitionToState(W.WES_DEWARP_INITIATED)
    assert _h.combat_dump(handle_of(sub))["_placement"] == -2
    for s in (rowed, ghost_ship):
        assert "_placement_keep" in vars(s.GetWarpEngineSubsystem())
    warp_state.tick_warp_states(DT)
    assert rowed.GetWarpEngineSubsystem().is_dewarp_driving()
    for s in (rowed, ghost_ship):
        w = s.GetWarpEngineSubsystem()
        assert _h.combat_dump(handle_of(w))["_placement"] != -1
        assert "_placement_keep" in vars(w), _label(s)
    assert sub.GetPlacement() is ghost
