"""Native App layer Stage 4c Task 5 (spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md section 2.5, R1, R2, R5):
the per-tick warp-state walk visits only CANDIDATE ships, in roster order;
its per-ship bodies stay Python (Stage 4d Task 5 moves them).

- tick_warp_states walks the `warp_active` roster: ships whose warp engine's
  row says a slide (`_dewarp_drive`) or a transition (`_transition_remaining`)
  is pending, tested when the walk reaches each one (the generator's rules).

Counters prove idle ships are never visited. The walk's comparison with
its frozen oracle is tests/unit/test_stage4d_warp_state_step.py since Stage
4d Task 5 froze the bodies (the oracle no longer calls the engine's).

The defensive-cloak walk this file also covered is native whole since Stage
4d Task 3 (no Python runs between its members any more): its differential
against the same oracle is tests/unit/test_stage4d_defensive_cloak.py.
"""
import App
import pytest

import _dauntless_host as _h
from engine.appc import native_combat as nc, warp_state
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
    return _h.combat_dump(sub.__dict__["_nslot"])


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


def test_warp_rows_follow_every_writer():
    """The two warp-engine facts the roster reads (`dewarp_driving`,
    `transition_pending`) follow every writer of `_dewarp_drive` and
    `_transition_remaining`, direct writes included; the audit agrees."""
    keep = []
    s = _warp_ship(keep, "A", "s")
    sub = s.GetWarpEngineSubsystem()
    assert (_sub_row(sub)["dewarp_driving"],
            _sub_row(sub)["transition_pending"]) == (0, 0)
    _start_transition(s, 0.05)
    assert _sub_row(sub)["transition_pending"] == 1
    for _ in range(4):
        sub.tick_transition(DT)
    assert sub._transition_remaining is None
    assert _sub_row(sub)["transition_pending"] == 0
    _start_transition(s, 1.0)
    sub.SetWarpState(W.WES_NOT_WARPING)
    assert _sub_row(sub)["transition_pending"] == 0
    _start_drive(s, 50.0)
    assert (_sub_row(sub)["dewarp_driving"],
            _sub_row(sub)["transition_pending"]) == (1, 1)
    sub._end_dewarp_drive()
    assert _sub_row(sub)["dewarp_driving"] == 0
    sub._dewarp_drive = object()            # a direct write
    assert _sub_row(sub)["dewarp_driving"] == 1
    sub._transition_remaining = None
    assert _sub_row(sub)["transition_pending"] == 0
    nc.audit_mirror()
    assert [f for f in nc.audit_failures()
            if f[1] in ("dewarp_driving", "transition_pending")] == []


def test_warp_walk_visits_only_active_ships(monkeypatch):
    """Idle ships are never visited: `_warp_subsystem` (the body's first
    call) runs once per ACTIVE ship, in roster order."""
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
    seen = []
    real = warp_state._warp_subsystem
    monkeypatch.setattr(warp_state, "_warp_subsystem",
                        lambda ship: seen.append(_label(ship)) or real(ship))
    warp_state.tick_warp_states(DT)
    assert seen == ["drive", "trans"]
    # Both land; then nobody is visited at all.
    for _ in range(130):
        warp_state.tick_warp_states(DT)
    seen.clear()
    warp_state.tick_warp_states(DT)
    assert seen == []
