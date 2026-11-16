"""Native App layer Stage 4c Task 5 (spec docs/superpowers/specs/
2026-11-15-native-app-stage4c-rosters-design.md section 2.5, R1, R2, R5):
the per-tick warp-state walk visits only CANDIDATE ships, in roster order;
its per-ship bodies stay Python (Stage 4d Task 5 moves them).

- tick_warp_states walks the `warp_active` roster: ships whose warp engine's
  row says a slide (`_dewarp_drive`) or a transition (`_transition_remaining`)
  is pending, tested when the walk reaches each one (the generator's rules).

The walk is compared with its frozen oracle (tests/helpers/
cloak_warp_oracle.py) on the same scene, with Python mutating the scene
between members; counters prove idle ships are never visited.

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
from tests.helpers import cloak_warp_oracle as oracle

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


def _warp_trace_scene(walk, monkeypatch):
    """One scene, `walk` ticked over it, Python mutating the scene between
    members; returns (effective step order, per-tick state)."""
    keep = []
    a = {n: _warp_ship(keep, "A", n) for n in
         ("idle1", "drive1", "trans1", "idle2", "twice", "idle3")}
    _warp_ship(keep, "A", "nowarp", warp=False)
    _set("A").AddObjectToSet(a["twice"], "twice2")   # listed twice
    b = {n: _warp_ship(keep, "B", n) for n in ("drive2", "idle4", "trans2")}
    _start_drive(a["drive1"], 60.0)
    _start_drive(b["drive2"], -40.0)
    _start_transition(a["trans1"], 0.4)
    _start_transition(a["twice"], 0.7)
    _start_transition(b["trans2"], 1.3)
    every = {}
    every.update(a)
    every.update(b)
    tick = [0]
    steps = []

    def mid_walk(name):
        # Python between members (the generator's rules, R1), at tick 3,
        # while the walk is at drive1 in set A.
        if tick[0] != 3 or name != "drive1":
            return
        _start_transition(a["idle2"], 0.5)          # a later member wakes
        b["trans2"].GetWarpEngineSubsystem().SetWarpState(W.WES_NOT_WARPING)
        late = _warp_ship(keep, "B", "late")        # an unreached set gains
        _start_transition(late, 0.3)
        every["late"] = late
        _set("A").RemoveObjectFromSet("trans1")      # left every set, later
        _set("B").RemoveObjectFromSet("drive2")      # an unreached set loses
        early = _warp_ship(keep, "A", "early")       # the walked set gains
        _start_transition(early, 0.3)
        every["early"] = early

    step_drive = W.step_dewarp_drive
    tick_trans = W.tick_transition

    def spy_drive(self, dt):
        name = _label(self.GetParentShip())
        if self._dewarp_drive is not None:
            steps.append((tick[0], name, "drive"))
        mid_walk(name)
        return step_drive(self, dt)

    def spy_trans(self, dt):
        if self._transition_remaining is not None:
            steps.append((tick[0], _label(self.GetParentShip()), "trans"))
        return tick_trans(self, dt)

    monkeypatch.setattr(W, "step_dewarp_drive", spy_drive)
    monkeypatch.setattr(W, "tick_transition", spy_trans)
    states = []
    for t in range(150):
        tick[0] = t
        walk(DT)
        row = []
        for name in sorted(every):
            s = every[name]
            sub = s.GetWarpEngineSubsystem()
            drive = sub._dewarp_drive
            loc = s.GetWorldLocation()
            row.append((name, sub.GetWarpState(), sub._transition_remaining,
                        None if drive is None else drive.elapsed,
                        (loc.x, loc.y, loc.z)))
        states.append(row)
    monkeypatch.undo()
    return steps, states


def test_warp_walk_equals_the_generator(monkeypatch):
    """The roster walk and the frozen generator give the same effective
    steps, in the same order, and the same states, with Python waking,
    clearing, adding and removing ships between members."""
    new = _warp_trace_scene(warp_state.tick_warp_states, monkeypatch)
    App.g_kSetManager._sets.clear()
    warp_state.reset()
    old = _warp_trace_scene(oracle.tick_warp_states, monkeypatch)
    assert new[0] == old[0]
    assert new[1] == old[1]
    names = {n for _, n, _ in old[0]}
    # Every case ran: the late waker, the unreached set's newcomer, the
    # member that left every set, the doubly listed ship.
    assert {"idle2", "late", "trans1", "twice", "drive1", "drive2"} <= names
    assert "early" in {n for t, n, _ in old[0] if t > 3}
    assert not any(n == "early" for t, n, _ in old[0] if t == 3)
    assert sum(1 for t, n, k in old[0] if t == 0 and n == "twice") == 2
    assert any(n == "drive2" for t, n, _ in old[0] if t < 3)
    assert not any(n == "drive2" for t, n, _ in old[0] if t >= 3)
    assert any(n == "trans1" for t, n, _ in old[0] if t == 3)
