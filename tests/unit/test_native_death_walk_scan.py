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
from engine.appc import ship_death
from engine.core.ids import implements
from tests.helpers import event_posts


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


@pytest.fixture
def _release_stub():
    """The walk's release_tree is C (Ruling OVR-1 slice 4e-ii): stubbed at
    its TEST-ONLY observer, which replaces the body for these doubles (as
    the module patch did), then cleared."""
    def install(fn):
        _h.ai_set_release_tree_observer(lambda root, spare, body: fn())
    yield install
    _h.ai_set_release_tree_observer(None)


def test_the_ai_root_is_freed_after_the_destroyed_broadcast(
        monkeypatch, _release_stub):
    log = []
    _release_stub(lambda: log.append("release"))
    # ET_OBJECT_DESTROYED is the C broadcast (Task 12 slice 3d): seen at
    # the event manager it posts to.

    def post(evt, _orig):
        if evt.GetEventType() == App.ET_OBJECT_DESTROYED:
            log.append("destroyed")
        return _orig(evt)
    event_posts.observe(monkeypatch, post)
    # The walk's swallow is the C log_swallowed (Ruling OVR-1 slice 4c):
    # seen at its TEST-ONLY observer.
    _h.dev_set_swallow_observer(
        lambda ctx, e, body: log.append("swallowed"))
    ship = _Ship(log)
    ship._ai = _Root(log)
    ship_death._mark_dead(ship)
    assert ship._ai is None
    assert [x for x in log if x != "swallowed"] == [
        "SetDead", "release", "destroyed", "root freed"]


@pytest.fixture
def _swallows():
    """The walk's swallows as (context, exception type), at the C
    log_swallowed's TEST-ONLY observer (Ruling OVR-1 slice 4c: the walk
    calls it directly; a patch of dev_mode.log_swallowed is not called)."""
    seen = []
    _h.dev_set_swallow_observer(
        lambda ctx, e, body: seen.append((ctx, type(e).__name__)))
    yield seen
    _h.dev_set_swallow_observer(None)


class _RaisingRoot(_Root):
    def GetAllAIsInTree(self):
        raise RuntimeError("tree")


def test_a_raising_deactivate_is_swallowed_and_the_teardown_goes_on(
        monkeypatch, _swallows, _release_stub):
    from engine import dev_mode
    patched = []
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda ctx, e: patched.append(ctx))
    log = []
    _release_stub(lambda: log.append("release"))
    ship = _Ship(log)
    ship._ai = _RaisingRoot(log)
    ship_death._mark_dead(ship)
    assert _swallows == [("deactivate AI tree on death", "RuntimeError")]
    assert patched == []                 # option A: the walk calls C
    assert log == ["SetDead", "release", "root freed"]
    assert ship._ai is None


def test_a_raising_lock_clear_is_swallowed_as_clear_target_locks(
        _swallows, monkeypatch):
    log = []
    ships = _world(log, False)
    for label in ("a1", "a2", "b1", "c1"):
        ships[label].SetTargetSubsystem(ships["d"].GetSensorSubsystem())
    # The raise: a2's C SetTarget(None) builds its ET_TARGET_WAS_CHANGED
    # event after its write (engine Python, by attribute: TGEvent.SetSource)
    # and before its post; it raises there for a2 only. (The walk calls the
    # C SetTarget, Ruling OVR-1 slice 4g: an instance SetTarget patch is no
    # longer reached; its set index write is C since checkpoint A sweep
    # A8c-3.)
    from engine.appc.events import TGEvent
    set_source = TGEvent.SetSource

    def boom(evt, src):
        if src is ships["a2"]:
            raise RuntimeError("lock")
        return set_source(evt, src)
    monkeypatch.setattr(TGEvent, "SetSource", boom)
    ship_death._clear_target_locks(ships["d"])
    assert _swallows == [("clear target locks on dying ship",
                          "RuntimeError")]
    # The scan stops at the raise: a1 cleared (both halves), a2's
    # SetTarget raised (its target written before the raise, its subsystem
    # lock never reached), b1 and c1 never called and kept.
    assert [e[1] for e in log if e[2]] == ["a1", "a2"]
    assert sorted(label for label, s in ships.items()
                  if s.GetTarget() is ships["d"]) == ["b1", "c1"]
    assert sorted(label for label, s in ships.items()
                  if s.GetTargetSubsystem() is not None) == ["a2", "b1", "c1"]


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
    is).

    Each ship's SetTarget spy is reached by a Python caller (the oracle,
    the set-up) through the instance attribute, and by native code (the
    walk's lock scan calls the C SetTarget: Ruling OVR-1 slice 4g) through
    the TEST-ONLY App-call observer (method_table.h; the conftest per-test
    reset clears it)."""
    from tests.helpers.sdk_ai_world import _equipped_ship
    sets = {}
    for name in ("A", "B", "C"):
        s = App.SetClass_Create()
        s.SetName(name)
        App.g_kSetManager._sets[name] = s
        sets[name] = s
    ships = {}
    spied = {}

    def spy(label, body, t):
        log.append(("SetTarget", label, t is None))
        r = body(t)
        if mutate and label == "a1" and t is None:
            sets["A"].RemoveObjectFromSet("a2")
            sets["C"].RemoveObjectFromSet("c1")
            add("n", "C").SetTarget(ships["d"])
        return r

    def observe(obj, name, args, body):
        got = spied.get(id(obj))
        if name == "SetTarget" and got is not None and got[0] is obj:
            return spy(got[1], lambda t: body(obj, t), *args)
        return body(obj, *args)
    _h.method_table_set_call_observer(observe)

    def add(label, set_name):
        ship = _equipped_ship(10.0 * len(ships), 0.0)
        ships[label] = ship
        sets[set_name].AddObjectToSet(ship, label)
        spied[id(ship)] = (ship, label)
        set_target = ship.SetTarget
        ship.SetTarget = lambda t, label=label, set_target=set_target: \
            spy(label, set_target, t)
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
    # The C final barrage's TEST-ONLY observer (Ruling OVR-1 slice 4d).
    _h.death_set_final_observer(lambda ship, body: None)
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
