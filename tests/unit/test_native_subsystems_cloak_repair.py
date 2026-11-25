"""The native cloak and repair pieces (phase 6 A1, Task 5; subsystem_step.h
THE CLOAK PIECE, THE REPAIR PIECE): the cloak's transition and the repair
bay's tick, native only since Task 8 (there is no Python copy), their SDK
events queued in walk order and delivered after the stage's walks (Stage
3a, spec §2). The goldens pin them bit for bit; these pin the contract one
piece at a time.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random

import App
import pytest

from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from engine.appc.ship_iter import iter_non_rock_ships
from engine.appc.subsystems import iter_subsystems
import _dauntless_host as _h_key
from engine.core import loop as game_loop
from tests.helpers import bc_assets, headless_mission
from tests.helpers import event_posts  # noqa: E402


def _notify_key(sub):
    """The deleted subsystems._notify_key: a member's mirror handle, else
    its id()."""
    h = _h_key.handle_of(sub)
    return id(sub) if h is None else h

SHIPS = 3               # the player and two combat ships
_CLOAK = ("_cloak_state", "_transition_elapsed", "_transition_duration",
          "_backup_reserve")

_HANDLER = {}


def RepairCannotHandler(_dest, evt):
    """ET_REPAIR_CANNOT_BE_COMPLETED, delivered after the walk: the scene's
    queue edit (test_a_handler_editing_the_queue_lands_next_stage)."""
    edit = _HANDLER.get("edit")
    if edit is not None:
        edit(evt)


@pytest.fixture(autouse=True)
def _clean():
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    _HANDLER.clear()
    nc.reset()


def _world(mp):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    nc.configure({})
    ships = list(iter_non_rock_ships())
    assert len(ships) == SHIPS
    return ships


def _events(mp, types):
    """Every AddEvent of one of `types`, in order: (type, source label)."""
    log = []
    mgr = App.g_kEventManager
    orig = mgr.AddEvent

    def add_event(e, _orig=orig):
        if e.GetEventType() in types:
            src = e.GetSource()
            log.append((e.GetEventType(),
                        src.GetName() if hasattr(src, "GetName") else None))
        return _orig(e)
    event_posts.observe(mp, add_event, mgr)
    return log


def _tick(n=1):
    for _ in range(n):
        App.g_kTimerManager._time += game_loop.TICK_DELTA
        game_loop._update_ship_subsystems()
        effect_queue.boundary()


def _hex(v):
    return float(v).hex() if isinstance(v, float) else v


def _repair_state(ships):
    """Every field the repair piece writes: the queue, the notified set
    (by label), every subsystem's condition and threshold state."""
    rows = []
    for ship in ships:
        subs = list(iter_subsystems(ship))
        names = {_notify_key(s): s.GetName() for s in subs}
        bay = ship.GetRepairSubsystem()
        rows.append([s.GetName() for s in _sm.get(bay, "_queue")])
        rows.append(sorted(names.get(k, "?")
                           for k in _sm.get(bay, "_cannot_complete_notified")))
        rows.append([(s.GetName(), _hex(_sm.get(s, '_condition')), _sm.get(s, '_threshold_state'),
                      _sm.get(s, "_in_repair_queue")) for s in subs])
    return rows


def _cloak_state(cloak):
    return [_hex(_sm.get(cloak, n)) for n in _CLOAK]   # the native record


def _no_skips():
    """Every piece ran: none was skipped (subsystem_step.h THE SKIPS)."""
    assert native_subsystems.skip_counts() == {}


def _damage(sub, fraction):
    sub.SetCondition(sub.GetMaxCondition() * fraction)


def test_mission_set_max_repair_points_reaches_the_native_step():
    """Review Focus 2, the E2M0 shape (DamageSovereign: ``pRepair =
    pShip.GetRepairSubsystem(); pProp = pRepair.GetProperty();
    pProp.SetMaxRepairPoints(0.0)``, later 50.0): a SHARED
    RepairSubsystemProperty template changed at runtime is what the next
    native repair tick reads, for every bay using it -- the setter pushes
    the template's one mirror row."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        a, b = (s.GetRepairSubsystem() for s in ships[1:])
        prop = a.GetProperty()
        b.SetProperty(prop)             # the two now share a template
        for ship in ships[1:]:
            for sub in list(iter_subsystems(ship))[2:5]:
                _damage(sub, 0.4)
        _tick(1)                        # REPAIR_ADD delivered: queued
        native_subsystems.reset_counts()
        before = _repair_state(ships)
        _tick(30)
        moving = _repair_state(ships)
        prop.SetMaxRepairPoints(0.0)    # E2M0:754, the template once
        _tick(1)
        frozen = _repair_state(ships)
        _tick(30)
        still = _repair_state(ships)
        prop.SetMaxRepairPoints(50.0)   # E2M0:2935
        _tick(60)
        row = nc._h.combat_dump(handle_of(prop))
        after = _repair_state(ships)
        counts = native_subsystems.counts()
    assert moving != before, "nothing was repaired before the change"
    # Repair stopped for both bays the tick after the template went to 0.
    assert frozen == still
    assert row["MaxRepairPoints"] == 50.0 and row["repair_props_ok"] == 1
    assert after != still, "the restored points repaired nothing"
    assert counts["stages"] == 121
    _no_skips()


def test_a_handler_editing_the_queue_lands_next_stage():
    """Spec §2.3: ET_REPAIR_CANNOT_BE_COMPLETED is delivered after the walk
    (queued, not posted mid-walk), so its handler's queue edit -- removing
    a damaged member -- applies from the next stage: the walk that told x
    worked the queue as it was, and y is never repaired again after the
    edit. (Stock SDK handlers of this event edit no queue: Stage 3a Task 5
    read every one.)"""
    def run():
        with pytest.MonkeyPatch.context() as mp:
            ships = _world(mp)
            ship = ships[1]
            bay = ship.GetRepairSubsystem()
            subs = [s for s in iter_subsystems(ship)
                    if s is not bay and s is not ship.GetHull()
                    and s is not ship.GetPowerSubsystem()]
            x, y, z, w = subs[:4]
            log = _events(mp, (App.ET_REPAIR_CANNOT_BE_COMPLETED,
                               App.ET_REPAIR_COMPLETED))

            def edit(evt):
                if evt.GetObjPtr() is x and any(s is y for s in _sm.get(bay, "_queue")):
                    # Owned (Stage 7b): a whole write without y.
                    _sm.put(bay, _queue=tuple(s for s in _sm.get(bay, "_queue") if s is not y))
            _HANDLER["edit"] = edit
            App.g_kEventManager.AddBroadcastPythonFuncHandler(
                App.ET_REPAIR_CANNOT_BE_COMPLETED, ship,
                __name__ + ".RepairCannotHandler")
            _sm.put(bay, _queue=tuple(_sm.get(bay, "_queue")) + (x, y, z, w))
            x.SetCondition(0.0)
            _damage(y, 0.5)
            _damage(z, 0.9995)          # completes within the run
            _damage(w, 0.5)
            effect_queue.boundary()
            native_subsystems.reset_counts()
            _tick(1)                    # x told; the edit lands after
            y_after_edit = _sm.get(y, '_condition')
            assert not any(s is y for s in _sm.get(bay, "_queue"))
            for _ in range(89):
                _tick(1)
            App.g_kEventManager.RemoveBroadcastHandler(
                App.ET_REPAIR_CANNOT_BE_COMPLETED, ship,
                __name__ + ".RepairCannotHandler")
            assert _sm.get(y, '_condition') == y_after_edit     # never repaired since
            return (list(log), native_subsystems.counts(),
                    native_subsystems.event_counts())

    log, counts, events = run()
    # CANNOT once (x is told once), then the completion of z.
    assert [t for t, _ in log].count(App.ET_REPAIR_CANNOT_BE_COMPLETED) == 1
    assert any(t == App.ET_REPAIR_COMPLETED for t, _ in log)
    assert events.get("REPAIR_CANNOT", 0) >= 1, events
    assert events.get("REPAIR_DONE", 0) >= 1, events
    _no_skips()


def test_cloak_completion_and_forced_decloak():
    """The cloak's transition completes natively (CLOAK_DONE: the state
    written, then the delivered _fire), and a dry reserve forces it off
    (DECLOAK: the state snapped natively, ET_DECLOAK_COMPLETED delivered),
    in that order."""
    def run():
        with pytest.MonkeyPatch.context() as mp:
            ships = _world(mp)
            ship = next(s for s in ships
                        if s.GetCloakingSubsystem() is not None)
            cloak = ship.GetCloakingSubsystem()
            log = _events(mp, (App.ET_CLOAK_COMPLETED,
                               App.ET_DECLOAK_COMPLETED))
            native_subsystems.reset_counts()
            states = []
            _tick(5)
            cloak.StartCloaking()
            for _ in range(300):
                _tick(1)
                states.append(_cloak_state(cloak))
            ship.GetPowerSubsystem().SetBackupBatteryPower(0.0)
            for _ in range(30):
                _tick(1)
                states.append(_cloak_state(cloak))
            cloak.StartCloaking()
            for _ in range(10):
                _tick(1)
                states.append(_cloak_state(cloak))
            return (states, list(log), native_subsystems.counts(),
                    native_subsystems.event_counts(), cloak)

    states, log, counts, events, cloak = run()
    assert [t for t, _ in log] == [App.ET_CLOAK_COMPLETED,
                                   App.ET_DECLOAK_COMPLETED]
    assert events.get("CLOAK_DONE", 0) == 1, events
    assert events.get("DECLOAK", 0) >= 1, events
    # Cloaked, then forced off by the dry reserve, then held off by it.
    assert [cloak.CLOAK_CLOAKED] in [[st[0]] for st in states[:300]]
    assert states[-1][0] == cloak.CLOAK_DECLOAKED
    _no_skips()


def test_native_repairs_cloaks_and_a_reorder_land_in_the_records():
    """What the two pieces wrote back -- the cloak's state, the items'
    conditions -- and a queue reorder are the records' (their oracle was
    the deleted mirror audit, T20 slice 20-A; ruling T20-1 D6: the records
    read instead)."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        damaged, cloaks = [], []
        for ship in ships[1:]:
            subs = list(iter_subsystems(ship))[2:6]
            for sub in subs:
                _damage(sub, 0.4)
                damaged.append((sub, sub.GetCondition()))
            subs[0].SetCondition(0.0)
            cl = ship.GetCloakingSubsystem()
            if cl is not None:
                cl.StartCloaking()
                cloaks.append(cl)
        _tick(120)
        assert any(sub.GetCondition() > was for sub, was in damaged[1:]
                   if sub is not damaged[0][0])
        for cl in cloaks:
            assert _sm.get(cl, "_cloak_state") != 0, cl
        bay = ships[1].GetRepairSubsystem()
        queue = _sm.get(bay, "_queue")
        assert len(queue) >= 2, queue
        # One whose toggle moves it: a waiting one (to the head), else the
        # head, holding a team (to the tail).
        waiting = [s for s in queue if not bay.IsBeingRepaired(s)]
        moved = waiting[-1] if waiting else queue[0]
        rest = tuple(s for s in queue if s is not moved)
        # Stock's toggle: one holding a team demotes to the tail, a waiting
        # one promotes to the head.
        want = (rest + (moved,) if bay.IsBeingRepaired(moved)
                else (moved,) + rest)
        assert want != tuple(queue)
        bay.HandleIncreasePriority(moved)
        assert tuple(_sm.get(bay, "_queue")) == want
        _tick(5)


def test_every_queue_reordering_pushes_the_mirrored_order():
    """The mirror holds the queue's ORDER (the native walk's). Owned by the
    row since Stage 7b (a read is a tuple): every reordering is a whole
    write -- reversed, sorted, repeated, emptied -- the row holds its order,
    and each member's _in_repair_queue follows membership."""
    from engine.appc.subsystems import RepairSubsystem, ShipSubsystem
    nc.configure({})
    bay = RepairSubsystem("Repair")
    subs = [ShipSubsystem("S%d" % i) for i in range(3)]
    _sm.put(bay, _queue=subs)

    def mirrored():
        return nc._h.combat_dump(handle_of(bay))["_queue"]

    def handles():
        return [handle_of(s) for s in _sm.get(bay, "_queue")]
    _sm.put(bay, _queue=tuple(reversed(_sm.get(bay, "_queue"))))
    assert mirrored() == handles() == [handle_of(s)
                                       for s in reversed(subs)]
    _sm.put(bay, _queue=sorted(_sm.get(bay, "_queue"), key=lambda s: s.GetName()))
    assert mirrored() == handles() == [handle_of(s) for s in subs]
    _sm.put(bay, _queue=_sm.get(bay, "_queue") * 2)
    assert mirrored() == handles() and len(handles()) == 6
    assert all(_sm.get(s, "_in_repair_queue") for s in subs)
    _sm.put(bay, _queue=())
    assert mirrored() == [] and not any(_sm.get(s, "_in_repair_queue") for s in subs)
