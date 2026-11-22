"""The native death walk's _mark_dead lifetime and lock scan (native App
layer Stage 9+10 Task C1 review M1 / M3, folded into Task C2; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2 C1
"As built"): native/src/host/death_walk.cc.

- M1: the deleted `_mark_dead` held its `ai` local to the end of the
  sequence, so a tree whose last reference it was is freed AFTER the warp
  abort and ET_OBJECT_DESTROYED's handlers, not before.
- M3: the lock scan in iter_ships()'s order across several sets, and with a
  SetTarget(None) handler mutating the sets mid-scan (iter_ships snapshots
  each set when it reaches it), checked against the deleted Python body
  (the ORACLE below, copied from 10d33017b) on an identical world."""
import pytest

import _dauntless_host as _h
import App
from engine.appc import ai_teardown, ship_death
from engine.core.ids import implements


@pytest.fixture(autouse=True)
def _clean():
    ship_death.reset()
    App.g_kSetManager._sets.clear()
    yield
    ship_death.reset()
    App.g_kSetManager._sets.clear()


# ── M1: the AI root lives to the end of _mark_dead ──────────────────────────

class _Root:
    def __init__(self, log):
        self.log = log

    def __del__(self):
        self.log.append("root freed")


class _Ship:
    # (No in-system warp: its end is travel's C function since C runtime
    # phase 2 Task 15, called on a real flight only; death ending a flight
    # is pinned by tests/unit/test_in_system_warp_parts_hold.py's
    # _abort_death.)
    def __init__(self, log):
        self.log = log

    def SetDead(self):
        self.log.append("SetDead")


def test_the_ai_root_is_freed_after_the_destroyed_broadcast(monkeypatch):
    log = []
    monkeypatch.setattr(ai_teardown, "release_tree",
                        lambda root, spare=None: log.append("release"))
    # ET_OBJECT_DESTROYED is the C broadcast (Task 12 slice 3d): seen at
    # the event manager it posts to.
    add = App.g_kEventManager.AddEvent

    def post(evt):
        if evt.GetEventType() == App.ET_OBJECT_DESTROYED:
            log.append("destroyed")
        return add(evt)
    monkeypatch.setattr(App.g_kEventManager, "AddEvent", post)
    from engine import dev_mode
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda ctx, e=None, *a, **k: log.append("swallowed"))
    ship = _Ship(log)
    ship._ai = _Root(log)
    ship_death._mark_dead(ship)
    assert ship._ai is None
    assert [x for x in log if x != "swallowed"] == [
        "SetDead", "release", "destroyed", "root freed"]


# ── M3: the lock scan across sets and under mid-scan mutation ───────────────

def _oracle_clear_target_locks(dying) -> None:
    """ship_death._clear_target_locks as deleted (10d33017b)."""
    from engine import dev_mode
    try:
        from engine.appc.ship_iter import iter_ships
        for other in iter_ships():
            if other is dying:
                continue
            if not implements(other, "GetTarget") or \
                    other.GetTarget() is not dying:
                continue
            other.SetTarget(None)
            if implements(other, "SetTargetSubsystem"):
                other.SetTargetSubsystem(None)
    except Exception as _e:
        dev_mode.log_swallowed("clear target locks on dying ship", _e)


def _world(log, mutate):
    """Sets A, B, C; ships a1 a2 (A), d b1 (B), c1 (C); every ship but d
    locked on d. With `mutate`, a1's SetTarget(None) removes a2
    from A (already reached: still scanned), removes c1 from C and adds a
    new ship n, locked on d, to C (not yet reached: c1 is not scanned, n
    is)."""
    from tests.helpers.sdk_ai_world import _equipped_ship
    sets = {}
    for name in ("A", "B", "C"):
        s = App.SetClass_Create()
        s.SetName(name)
        App.g_kSetManager._sets[name] = s
        sets[name] = s
    ships = {}

    def add(label, set_name):
        ship = _equipped_ship(10.0 * len(ships), 0.0)
        ships[label] = ship
        sets[set_name].AddObjectToSet(ship, label)
        set_target = ship.SetTarget

        def spy(t, label=label, set_target=set_target):
            log.append(("SetTarget", label, t is None))
            r = set_target(t)
            if mutate and label == "a1" and t is None:
                sets["A"].RemoveObjectFromSet("a2")
                sets["C"].RemoveObjectFromSet("c1")
                add("n", "C").SetTarget(ships["d"])
            return r
        ship.SetTarget = spy
        return ship

    for label, set_name in (("a1", "A"), ("a2", "A"), ("d", "B"),
                            ("b1", "B"), ("c1", "C")):
        add(label, set_name)
    for label in ("a1", "a2", "b1", "c1"):
        ships[label].SetTarget(ships["d"])
    del log[:]
    return ships


def _scan(clear, mutate):
    log = []
    ships = _world(log, mutate)
    clear(ships["d"])
    locks = sorted(label for label, s in ships.items()
                   if s.GetTarget() is ships["d"])
    return log, locks


@pytest.mark.parametrize("mutate", [False, True], ids=["static", "mutated"])
def test_the_scan_matches_the_deleted_body_across_sets(mutate):
    native = _scan(ship_death._clear_target_locks, mutate)
    App.g_kSetManager._sets.clear()
    oracle = _scan(_oracle_clear_target_locks, mutate)
    assert native == oracle
    cleared = [e[1] for e in native[0] if e[2]]
    assert cleared == (["a1", "a2", "b1", "n"] if mutate
                       else ["a1", "a2", "b1", "c1"])
    assert native[1] == (["c1"] if mutate else [])


# ── M3: a reset mid-walk (the survivors write) ──────────────────────────────

class _Dying:
    def __init__(self, on_dead=None):
        self.on_dead = on_dead

    def SetDead(self):
        if self.on_dead is not None:
            self.on_dead()


def test_a_reset_mid_walk_ends_it_and_the_survivors_come_back(monkeypatch):
    from engine.appc import death_cascade
    monkeypatch.setattr(death_cascade, "_fire_final", lambda *a: None)
    keep, dies, after = _Dying(), _Dying(ship_death.reset), _Dying()
    for ship, d in ((keep, 5.0), (dies, 0.25), (after, 0.25)):
        _h.death_begin(ship, d, [], None)
    ship_death.advance(0.25)
    # `_active.clear()` from dies' SetDead: dies still finishes its throes
    # end (a hulk, kept), the loop then ends (after is never walked), and
    # `_active[:] = survivors` puts keep and dies back.
    rows = [(e["ship"], e["phase"], e["time_left"])
            for e in ship_death.entries()]
    assert rows == [(keep, "throes", 4.75), (dies, "hulk", 0.0)]
