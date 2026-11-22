"""RepairSubsystem queue/tick + ShipSubsystem repair surface."""
from tests.helpers import sub_members as _sm
import App
from engine.appc import effect_queue
from engine.appc.subsystems import ShipSubsystem


def _sub(name="Phasers", max_condition=1000.0, condition=None,
         complexity=None, disabled_pct=0.25):
    s = ShipSubsystem(name)
    s.SetMaxCondition(max_condition)
    s.SetDisabledPercentage(disabled_pct)
    if condition is not None:
        s.SetCondition(condition)
    if complexity is not None:
        s.SetRepairComplexity(complexity)
    return s


def test_repair_adds_condition_clamped_to_max():
    s = _sub(max_condition=1000.0, condition=400.0)
    s.Repair(100.0)
    assert s.GetCondition() == 500.0
    s.Repair(10000.0)
    assert s.GetCondition() == 1000.0


def test_repair_ignores_none_zero_negative():
    s = _sub(max_condition=1000.0, condition=400.0)
    s.Repair(None)
    s.Repair(0.0)
    s.Repair(-5.0)
    assert s.GetCondition() == 400.0


def test_repair_complexity_default_and_roundtrip():
    s = _sub()
    assert s.GetRepairComplexity() == 1.0
    s.SetRepairComplexity(3.0)
    assert s.GetRepairComplexity() == 3.0


def test_setup_properties_seeds_repair_complexity():
    from engine.appc.ships import ShipClass_Create
    from engine.appc.properties import SensorProperty
    ship = ShipClass_Create("Galaxy")
    prop = SensorProperty("Sensor Array")
    prop.SetMaxCondition(8000.0)
    prop.SetRepairComplexity(4.0)          # data-bag setter, like hardpoints
    ship.GetPropertySet().AddToSet("Scene Root", prop)
    ship.SetupProperties()
    assert ship.GetSensorSubsystem().GetRepairComplexity() == 4.0


# ── Task 4: RepairSubsystem queue core ──────────────────────────────────────

from engine.appc.subsystems import RepairSubsystem
from tests.helpers.subsystem_stage import tick_subsystem


def _bay(points=50.0, teams=3):
    from engine.appc.properties import RepairSubsystemProperty
    bay = RepairSubsystem("Engineering")
    bay.SetMaxCondition(8000.0)
    prop = RepairSubsystemProperty("Engineering")
    prop.SetMaxRepairPoints(points)   # data-bag setters, as hardpoints do
    prop.SetNumRepairTeams(teams)
    bay.SetProperty(prop)
    return bay


def test_bay_is_on_by_default():
    assert RepairSubsystem("Engineering").IsOn() == 1


def test_property_readers_with_and_without_property():
    assert _bay(50.0, 3).GetMaxRepairPoints() == 50.0
    assert _bay(50.0, 3).GetNumRepairTeams() == 3
    bare = RepairSubsystem("Engineering")
    assert bare.GetMaxRepairPoints() == 0.0
    assert bare.GetNumRepairTeams() == 0


def test_add_accepts_damaged_rejects_dup_destroyed_undamaged():
    bay = _bay()
    damaged = _sub(condition=400.0)
    assert bay.AddToRepairList(damaged) == 1
    assert bay.AddToRepairList(damaged) == 0          # duplicate
    assert bay.AddToRepairList(_sub(condition=0.0)) == 0    # destroyed
    assert bay.AddToRepairList(_sub()) == 0           # undamaged (full)
    assert bay.AddToRepairList(None) == 0
    assert len(_sm.get(bay, "_queue")) == 1


def test_add_fires_add_to_repair_list_event(monkeypatch):
    import App
    fired = []
    monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                        lambda evt: fired.append(evt))
    bay = _bay()
    damaged = _sub(condition=400.0)
    bay.AddToRepairList(damaged)
    assert [e.GetEventType() for e in fired] == [App.ET_ADD_TO_REPAIR_LIST]
    assert fired[0].GetSource() is damaged
    assert fired[0].GetObjPtr() is damaged
    assert fired[0].GetDestination() is bay


def test_is_being_repaired_is_first_num_teams_entries():
    bay = _bay(teams=2)
    subs = [_sub(name="s%d" % i, condition=100.0) for i in range(4)]
    for s in subs:
        bay.AddToRepairList(s)
    assert bay.IsBeingRepaired(subs[0]) == 1
    assert bay.IsBeingRepaired(subs[1]) == 1
    assert bay.IsBeingRepaired(subs[2]) == 0    # waiting
    assert bay.IsBeingRepaired(subs[3]) == 0
    assert bay.IsBeingRepaired(_sub(condition=1.0)) == 0  # not queued


def test_add_subsystem_is_the_sdk_alias():
    bay = _bay()
    damaged = _sub(condition=400.0)
    assert bay.AddSubsystem(damaged) == 1
    assert bay.IsBeingRepaired(damaged) == 1


# ── Task 5: auto-enqueue on damage ───────────────────────────────────────────

def _damaged_ship():
    from engine.appc.ships import ShipClass_Create
    from engine.appc.properties import RepairSubsystemProperty
    ship = ShipClass_Create("AutoQ")
    prop = RepairSubsystemProperty("Engineering")
    prop.SetMaxRepairPoints(50.0)
    prop.SetNumRepairTeams(3)
    ship.GetRepairSubsystem().SetProperty(prop)
    ship.GetSensorSubsystem().SetMaxCondition(8000.0)
    return ship


def test_damage_auto_enqueues_subsystem():
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(4000.0)                      # damage
    effect_queue.boundary()             # the tick boundary
    assert ship.GetRepairSubsystem().IsBeingRepaired(sensors) == 1


def test_raise_that_stays_below_max_rejoins_queue():
    # Any condition below max is a damaged subsystem, however it got there
    # (Mark, 2026-10-23), so an increase that stays below max queues it too.
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(4000.0)
    effect_queue.boundary()             # the tick boundary
    _sm.put(ship.GetRepairSubsystem(), _queue=())   # owned: a whole write
    sensors.Repair(100.0)                             # increase only
    effect_queue.boundary()             # the tick boundary
    assert ship.GetRepairSubsystem().IsBeingRepaired(sensors) == 1


def test_raise_from_destroyed_acts_like_damaged():
    # A script raising a destroyed subsystem part way back leaves it simply
    # damaged: it joins the queue and is repaired the rest of the way.
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(0.0)                         # destroyed: not queued
    effect_queue.boundary()             # the tick boundary
    sensors.SetCondition(4000.0)                      # raised to half
    effect_queue.boundary()             # the tick boundary
    assert ship.GetRepairSubsystem().IsBeingRepaired(sensors) == 1


def test_raise_to_max_does_not_enqueue():
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(4000.0)
    effect_queue.boundary()             # the tick boundary
    _sm.put(ship.GetRepairSubsystem(), _queue=())   # owned: a whole write
    sensors.SetCondition(sensors.GetMaxCondition())
    effect_queue.boundary()             # the tick boundary
    assert _sm.get(ship.GetRepairSubsystem(), "_queue") == ()


def test_destroying_hit_does_not_enqueue():
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(0.0)                         # straight to destroyed
    effect_queue.boundary()             # the tick boundary
    assert _sm.get(ship.GetRepairSubsystem(), "_queue") == ()


def test_bay_enqueues_itself_when_damaged():
    ship = _damaged_ship()
    bay = ship.GetRepairSubsystem()
    bay.SetMaxCondition(8000.0)
    bay.SetCondition(4000.0)
    effect_queue.boundary()             # the tick boundary
    assert any(s is bay for s in _sm.get(bay, "_queue"))


def test_orphan_subsystem_damage_is_safe():
    s = _sub(condition=500.0)     # no ship anywhere
    s.SetCondition(100.0)         # must not raise


def test_set_hull_damage_auto_enqueues_hull():
    from engine.appc.subsystems import HullSubsystem
    ship = _damaged_ship()
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(15000.0)
    ship.SetHull(hull)
    hull.SetCondition(7500.0)
    effect_queue.boundary()             # the tick boundary
    assert ship.GetRepairSubsystem().IsBeingRepaired(hull) == 1


def test_setup_properties_hull_and_its_children_auto_enqueue():
    # The primary hull and a further HullProperty under it (galaxy.py's
    # "Bridge") both reach the repair queue when damaged.
    from engine.appc.properties import HullProperty
    ship = _damaged_ship()
    for name in ("Hull", "Bridge"):
        prop = HullProperty(name)
        prop.SetMaxCondition(1000.0)
        ship.GetPropertySet().AddToSet("Scene Root", prop)
    ship.SetupProperties()
    hull = ship.GetHull()
    bridge = hull.GetChildSubsystem("Bridge")
    hull.SetCondition(500.0)
    bridge.SetCondition(500.0)
    effect_queue.boundary()             # the tick boundary
    bay = ship.GetRepairSubsystem()
    assert bay.IsBeingRepaired(hull) == 1
    assert bay.IsBeingRepaired(bridge) == 1


# ── Task 6: Update(dt) — RE-verified tick, completion, cannot-complete ──────

def test_tick_formula_matches_re_worked_example():
    # Sovereign: 50 pts, healthy bay, 2 queued, 30fps tick (dt=0.033):
    # raw=1.65, perItem=0.825; phaser c=3.0 -> +0.275; tractor c=7.0 -> +0.118
    bay = _bay(points=50.0, teams=3)
    phaser  = _sub(name="Phasers", max_condition=1000.0, condition=500.0,
                   complexity=3.0)
    tractor = _sub(name="Tractor", max_condition=1000.0, condition=500.0,
                   complexity=7.0)
    bay.AddToRepairList(phaser)
    bay.AddToRepairList(tractor)
    tick_subsystem(bay, 0.033)
    assert abs(phaser.GetCondition()  - 500.275) < 1e-6
    assert abs(tractor.GetCondition() - (500.0 + 0.825 / 7.0)) < 1e-6


def test_bay_health_scales_output():
    bay = _bay(points=50.0, teams=3)
    bay.SetCondition(4000.0)                    # 50% bay health
    target = _sub(condition=500.0, complexity=1.0)
    bay.AddToRepairList(target)
    tick_subsystem(bay, 1.0)
    # raw = 50 * 0.5 * 1.0 = 25, one item -> +25
    assert abs(target.GetCondition() - 525.0) < 1e-6


def test_destroyed_bay_repairs_nothing():
    bay = _bay()
    target = _sub(condition=500.0)
    bay.AddToRepairList(target)
    bay.SetCondition(0.0)
    tick_subsystem(bay, 1.0)
    assert target.GetCondition() == 500.0


def test_team_cap_and_divisor_with_queue_longer_than_teams():
    bay = _bay(points=60.0, teams=2)
    subs = [_sub(name="s%d" % i, condition=100.0, complexity=1.0)
            for i in range(3)]
    for s in subs:
        bay.AddToRepairList(s)
    tick_subsystem(bay, 1.0)
    # raw=60, divisor=min(3,2)=2, perItem=30: first two get +30, third waits
    assert abs(subs[0].GetCondition() - 130.0) < 1e-6
    assert abs(subs[1].GetCondition() - 130.0) < 1e-6
    assert subs[2].GetCondition() == 100.0


def test_completion_removes_and_fires(monkeypatch):
    import App
    fired = []
    monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                        lambda e: fired.append(e))
    bay = _bay(points=50.0, teams=3)
    nearly = _sub(condition=999.9, complexity=1.0)
    bay.AddToRepairList(nearly)
    tick_subsystem(bay, 1.0)
    assert nearly.GetCondition() == 1000.0
    assert not any(s is nearly for s in _sm.get(bay, "_queue"))
    assert App.ET_REPAIR_COMPLETED in [e.GetEventType() for e in fired]


def test_destroyed_while_queued_skipped_notified_once(monkeypatch):
    import App
    fired = []
    monkeypatch.setattr(App.g_kEventManager, "AddEvent",
                        lambda e: fired.append(e))
    bay = _bay(points=50.0, teams=2)
    doomed = _sub(name="doomed", condition=500.0)
    other  = _sub(name="other",  condition=500.0, complexity=1.0)
    bay.AddToRepairList(doomed)
    bay.AddToRepairList(other)
    _sm.put(doomed, _condition=0.0)                     # destroyed in place, bypass hooks
    tick_subsystem(bay, 1.0)
    tick_subsystem(bay, 1.0)
    cannot = [e for e in fired
              if e.GetEventType() == App.ET_REPAIR_CANNOT_BE_COMPLETED]
    assert len(cannot) == 1                     # once, not per tick
    assert cannot[0].GetSource() is doomed
    assert any(s is doomed for s in _sm.get(bay, "_queue"))  # skipped, NOT removed
    # A destroyed item does not slow the others (Mark, 2026-10-23): it holds
    # no team and is left out of the split. raw=50*1*1=50, divisor=min(1,2)=1
    # -> +50/tick, two ticks -> 500 + 50 + 50 = 600.
    assert abs(other.GetCondition() - 600.0) < 1e-6


def test_destroyed_head_holds_no_team():
    # One team, a destroyed item at the head: the team goes to the next item,
    # and "being repaired" says so too (matches the repair pane's REPAIR list).
    bay = _bay(points=50.0, teams=1)
    doomed = _sub(name="doomed", condition=500.0)
    other = _sub(name="other", condition=500.0, complexity=1.0)
    bay.AddToRepairList(doomed)
    bay.AddToRepairList(other)
    _sm.put(doomed, _condition=0.0)                     # destroyed in place, bypass hooks
    assert bay.IsBeingRepaired(doomed) == 0
    assert bay.IsBeingRepaired(other) == 1
    tick_subsystem(bay, 1.0)
    assert abs(other.GetCondition() - 550.0) < 1e-6


def test_toggle_counts_teams_past_destroyed_items():
    # The item actually being repaired behind a destroyed head is active, so
    # a click demotes it rather than promoting it.
    bay = _bay(teams=1)
    doomed = _sub(name="doomed", condition=100.0)
    working = _sub(name="working", condition=100.0)
    waiting = _sub(name="waiting", condition=100.0)
    for s in (doomed, working, waiting):
        bay.AddToRepairList(s)
    _sm.put(doomed, _condition=0.0)
    bay.HandleIncreasePriority(working)
    assert _sm.get(bay, "_queue")[-1] is working
    assert bay.IsBeingRepaired(waiting) == 1


def test_self_repair_bay_queued_on_itself():
    bay = _bay(points=50.0, teams=3)
    bay.SetCondition(4000.0)                    # auto-enqueue needs a ship; add manually
    bay.AddToRepairList(bay)
    before = bay.GetCondition()
    tick_subsystem(bay, 1.0)
    assert bay.GetCondition() > before


def _queued_bay(teams=2, n=4):
    bay = _bay(teams=teams)
    subs = [_sub(name="s%d" % i, condition=100.0) for i in range(n)]
    for s in subs:
        bay.AddToRepairList(s)
    return bay, subs


def test_toggle_demotes_active_to_tail():
    bay, subs = _queued_bay()
    bay.HandleIncreasePriority(subs[0])          # active (idx 0 < teams 2)
    assert _sm.get(bay, "_queue")[-1] is subs[0]
    assert bay.IsBeingRepaired(subs[0]) == 0


def test_toggle_promotes_waiting_to_head():
    bay, subs = _queued_bay()
    bay.HandleIncreasePriority(subs[3])          # waiting
    assert _sm.get(bay, "_queue")[0] is subs[3]
    assert bay.IsBeingRepaired(subs[3]) == 1


def test_toggle_unqueued_is_noop():
    bay, subs = _queued_bay()
    before = tuple(_sm.get(bay, "_queue"))
    bay.HandleIncreasePriority(_sub(condition=1.0))
    assert _sm.get(bay, "_queue") == before


def test_priority_event_routes_to_toggle():
    import App
    bay, subs = _queued_bay()
    evt = App.TGObjPtrEvent_Create()
    evt.SetEventType(App.ET_REPAIR_INCREASE_PRIORITY)
    evt.SetDestination(bay)
    evt.SetObjPtr(subs[3])
    App.g_kEventManager.AddEvent(evt)
    assert _sm.get(bay, "_queue")[0] is subs[3]


# ── Task 9: dev quick-repair helper ─────────────────────────────────────────

def test_repair_ship_fully_restores_everything_and_clears_queue():
    from engine.appc.subsystems import repair_ship_fully
    ship = _damaged_ship()
    sensors = ship.GetSensorSubsystem()
    sensors.SetCondition(100.0)              # damaged + auto-enqueued
    effect_queue.boundary()             # the tick boundary
    bay = ship.GetRepairSubsystem()
    assert _sm.get(bay, "_queue")
    repair_ship_fully(ship)
    assert sensors.GetCondition() == sensors.GetMaxCondition()
    assert _sm.get(bay, "_queue") == ()
    repair_ship_fully(None)                  # must not raise
