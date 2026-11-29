"""The subsystem stage's seven queue kinds and their delivery (native App
layer Stage 3a, spec 2026-11-13-native-app-stage3a-power-shields-design.md
2.2-2.3, 4). The first half posts entries directly, in the kernel's shape
(handles as ints), and delivers them through effect_queue; the second half
(THE WALK) runs the real stage: one native call per set runs the whole walk
with no Python call, the events it reports are queued in walk order, and
``step_all`` delivers them once, after every set and its articulation
(the walk's last piece, and its after-walk Python)."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import random
import sys

import App
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_effect_take"),
    reason="combat effect queue bindings not built")

from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.subsystems import (CloakingSubsystem, PowerSubsystem,  # noqa: E402
                                    RepairSubsystem, ShieldSubsystem)
from tests.helpers.subsystem_stage import ship_for  # noqa: E402
from engine.appc import effect_queue  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import native_subsystems  # noqa: E402
from engine.appc.ship_iter import iter_non_rock_ships  # noqa: E402
from engine.appc.subsystems import iter_subsystems  # noqa: E402
from engine.core import loop as game_loop  # noqa: E402
from tests.helpers import bc_assets, headless_mission  # noqa: E402
from tests.helpers import event_posts  # noqa: E402

STAGE_KINDS = ("SHIELD_CROSS", "BATTERY_CROSS", "BREACH", "DECLOAK",
               "CLOAK_DONE", "REPAIR_CANNOT", "REPAIR_DONE")


@pytest.fixture(autouse=True)
def _clean():
    eq.reset()
    yield
    eq.reset()


@pytest.fixture
def events(monkeypatch):
    log = []
    orig = App.g_kEventManager.AddEvent

    def add_event(evt, _orig=orig):
        log.append((evt.GetEventType(), evt.GetSource(),
                    evt.GetDestination()))
        return _orig(evt)

    event_posts.observe(monkeypatch, add_event)
    return log


def _h_of(obj):
    return handle_of(obj)


def _post(kind, *ops):
    """A kernel-shaped entry, typed by the kind's frozen layout."""
    k = getattr(eq, kind)
    _h.combat_effect_post_typed(k, eq.OPERANDS[k], *ops)


def _breach_log(kinds=("BREACH", "ZERO_CROSS")):
    """(kind, subject) per delivered BREACH (its plant) and ZERO_CROSS (its
    subsystem) -- the destroyed-plant trigger's one death path is C
    (death_native.h NOTE_BREACH), seen at delivery (the drain's log; the
    in-flight reset turns it off between tests)."""
    seen = []

    def log(kind, ops):
        if kind in kinds:
            seen.append((kind, ops[0] if kind == "BREACH" else ops[1]))
    _h.effect_drain_set_delivery_log(log)
    return seen


def _float_check(watcher, threshold, direction=FloatRangeWatcher.FRW_BELOW):
    evt = App.TGFloatEvent_Create()
    evt.SetEventType(App.ET_AI_SYSTEM_STATUS_WATCHER)
    watcher.AddRangeCheck(threshold, direction, evt)
    return evt


def _gen():
    gen = ShieldSubsystem("Shield Generator")
    ship = ship_for(gen)
    return gen, ship


def test_kind_tables_agree():
    native = _h.combat_effect_kinds()
    assert native == {n: getattr(eq, n) for n in eq.KIND_NAMES}
    names = eq.KIND_NAMES
    at = names.index("TRACTOR_STOPPED")
    assert names[at + 1:at + 8] == STAGE_KINDS
    # The nebula tracker's four kinds (Stage 4d Task 1), the radiation
    # driver's one (Task 2), then the damage kinds.
    assert names[at + 8:at + 12] == ("NEB_ENTER", "NEB_ENV", "NEB_EXIT",
                                     "NEB_RESTORE")
    assert names[at + 12] == "RAD_ENV"
    # The defensive-cloak controller's three (Task 3).
    assert names[at + 13:at + 16] == ("CLOAK_BEGIN", "DECLOAK_BEGIN",
                                      "DEF_LOG")
    assert names[at + 16] == "COND_WATCH"


def test_kind_classes_are_named_not_ranges():
    assert eq.STAGE_KINDS == frozenset(getattr(eq, n) for n in STAGE_KINDS)
    assert not (eq.STAGE_KINDS & eq.DAMAGE_KINDS)
    assert eq.NEBULA_KINDS == frozenset(
        getattr(eq, n) for n in ("NEB_ENTER", "NEB_ENV", "NEB_EXIT",
                                 "NEB_RESTORE"))
    assert not (eq.NEBULA_KINDS & (eq.STAGE_KINDS | eq.DAMAGE_KINDS))
    assert eq.RADIATION_KINDS == frozenset((eq.RAD_ENV,))
    assert not (eq.RADIATION_KINDS & (eq.STAGE_KINDS | eq.DAMAGE_KINDS
                                      | eq.NEBULA_KINDS))
    assert eq.CLOAK_KINDS == frozenset((eq.CLOAK_BEGIN, eq.DECLOAK_BEGIN,
                                        eq.DEF_LOG))
    assert not (eq.CLOAK_KINDS & (eq.STAGE_KINDS | eq.DAMAGE_KINDS
                                  | eq.NEBULA_KINDS | eq.RADIATION_KINDS))
    assert eq.DAMAGE_KINDS == frozenset(
        getattr(eq, n) for n in ("COND_WATCH", "SUBSYS_EVENT", "REPAIR_ADD",
                                 "ZERO_CROSS", "SPLASH", "HIT_PRESENT",
                                 "WEAPON_HIT"))


def test_shield_cross_fires_crossed_check(events):
    gen, ship = _gen()
    w = gen._shield_watchers[2]
    evt = _float_check(w, 0.5)
    _post("SHIELD_CROSS", _h_of(gen), 2, 0.6, 0.4)
    eq.flush(boundary=False)
    fired = [e for e in events if e[0] == App.ET_AI_SYSTEM_STATUS_WATCHER]
    assert len(fired) == 1
    assert evt.GetFloat() == pytest.approx(0.4)


def test_check_added_before_delivery_is_judged(events):
    gen, ship = _gen()
    w = gen._shield_watchers[0]
    _post("SHIELD_CROSS", _h_of(gen), 0, 0.6, 0.4)
    _float_check(w, 0.5)            # after the post, before the flush (E3)
    eq.flush(boundary=False)
    assert len([e for e in events
                if e[0] == App.ET_AI_SYSTEM_STATUS_WATCHER]) == 1


def test_operands_ints_are_not_resolved_as_handles(monkeypatch):
    gen, ship = _gen()
    # The native body's operands, as the drain hands them over (the
    # TEST-ONLY delivery log: SHIELD_CROSS is delivered in C, Task 10).
    from tests.helpers.hit_present_spy import log_deliveries
    log = log_deliveries(monkeypatch)
    # The watcher's walk suppressed (its C walk since T20 slice 20-W: the
    # TEST-ONLY fire observer stands in for it).
    _h.watcher_set_fire_observer(lambda w, old, new, body: None)
    _post("SHIELD_CROSS", _h_of(gen), 3, 0.6, 0.4)
    eq.flush(boundary=False)
    seen = [ops for k, ops in log if k == "SHIELD_CROSS"]
    assert seen == [(gen, 3, 0.6, 0.4)]
    assert type(seen[0][1]) is int


def test_battery_cross_picks_main_or_backup(events):
    plant = PowerSubsystem("Warp Core")
    ship_for(plant)
    e_main = _float_check(plant._main_battery_watcher, 0.5)
    e_back = _float_check(plant._backup_battery_watcher, 0.5)
    _post("BATTERY_CROSS", _h_of(plant), 1, 0.6, 0.4)
    eq.flush(boundary=False)
    assert e_back.GetFloat() == pytest.approx(0.4)
    assert e_main.GetFloat() != pytest.approx(0.4)
    _post("BATTERY_CROSS", _h_of(plant), 0, 0.6, 0.3)
    eq.flush(boundary=False)
    assert e_main.GetFloat() == pytest.approx(0.3)


def test_breach_triggers_the_plant(monkeypatch):
    plant = PowerSubsystem("Warp Core")
    ship_for(plant)
    # The C body (subsystem_deliveries.h) takes the one death path: a
    # crossing ZERO_CROSS for the plant (death_native.h NOTE_BREACH),
    # delivered at the boundary.
    calls = _breach_log()
    _post("BREACH", _h_of(plant))
    eq.flush(boundary=False)
    assert calls == [("BREACH", plant)]
    eq.boundary()
    assert calls == [("BREACH", plant), ("ZERO_CROSS", plant)]


def test_stage_kinds_delivered_on_non_boundary_flush(monkeypatch):
    plant = PowerSubsystem("Warp Core")
    ship = ship_for(plant)
    calls = _breach_log()
    _post("BREACH", _h_of(plant))
    eq.flush(boundary=False)
    assert calls == [("BREACH", plant)]
    assert eq.counts()["damage"] == 0
    # a damage kind is still held by the same flush: the BREACH's own
    # ZERO_CROSS (death_native.h NOTE_BREACH) and the SPLASH
    assert _h.combat_effect_size() == 1
    _post("SPLASH", _h_of(ship))
    eq.flush(boundary=False)
    assert eq.counts()["delivered"] == 1
    assert _h.combat_effect_size() == 2


def test_entry_for_a_deleted_ship_is_skipped(monkeypatch):
    gen = ShieldSubsystem("Shield Generator")
    plant = PowerSubsystem("Warp Core")
    ship = ShipClass()
    ship.SetShieldSubsystem(gen)
    ship.SetPowerSubsystem(plant)
    def first(w, old, new, body):
        from engine.appc import objects
        objects._mark_deleted(ship)     # THE GONE-OBJECT RULE's one marker
    _h.watcher_set_fire_observer(first)    # the watcher's C walk (20-W)
    calls = _breach_log(kinds=("BREACH",))
    _post("SHIELD_CROSS", _h_of(gen), 0, 0.6, 0.4)
    _post("BREACH", _h_of(plant))
    eq.flush(boundary=False)
    assert calls == []
    assert eq.counts()["skipped_gone"] == 1


def test_decloak_fires_only_when_was_cloaked(events, monkeypatch):
    cloak = CloakingSubsystem("Cloaking Device")
    ship_for(cloak)
    from engine.appc import contact_refresh
    dirty = []
    monkeypatch.setattr(contact_refresh, "mark_dirty",
                        lambda what: dirty.append(what))
    _post("DECLOAK", _h_of(cloak), 0)
    eq.flush(boundary=False)
    assert dirty == ["cloak"]
    assert not any(e[0] == App.ET_DECLOAK_COMPLETED for e in events)
    _post("DECLOAK", _h_of(cloak), 1)
    eq.flush(boundary=False)
    assert any(e[0] == App.ET_DECLOAK_COMPLETED for e in events)


def test_cloak_done_fires_the_matching_event(events):
    cloak = CloakingSubsystem("Cloaking Device")
    ship_for(cloak)
    _post("CLOAK_DONE", _h_of(cloak), 1)
    _post("CLOAK_DONE", _h_of(cloak), 0)
    eq.flush(boundary=False)
    types = [e[0] for e in events]
    assert types == [App.ET_CLOAK_COMPLETED, App.ET_DECLOAK_COMPLETED]


def test_repair_cannot_fires_the_event(events):
    bay = RepairSubsystem("Engineering")
    ship = ship_for(bay)
    member = ShieldSubsystem("Shield Generator")
    ship.SetShieldSubsystem(member)
    _post("REPAIR_CANNOT", _h_of(bay), _h_of(member))
    eq.flush(boundary=False)
    assert [(e[0], e[1]) for e in events] == [
        (App.ET_REPAIR_CANNOT_BE_COMPLETED, member)]


def test_repair_done_discards_then_fires(monkeypatch):
    bay = RepairSubsystem("Engineering")
    ship = ship_for(bay)
    item = ShieldSubsystem("Shield Generator")
    ship.SetShieldSubsystem(item)
    order = []
    # The queue is the bay's record and the body C (Task 10): the event's
    # handler sees the item already discarded.
    _sm.put(bay, _queue=(item,))
    event_posts.intercept(
        monkeypatch,
        lambda e: order.append((e.GetEventType(), e.GetSource(),
                                _sm.get(bay, "_queue"))))
    _post("REPAIR_DONE", _h_of(bay), _h_of(item))
    eq.flush(boundary=False)
    assert order == [(App.ET_REPAIR_COMPLETED, item, ())]
    assert _sm.get(bay, "_queue") == ()
    assert _sm.get(item, "_in_repair_queue") is False

# ── THE WALK (Task 5): the real stage, no Python inside it ─────────────────

CHARGE_TICK = 31        # `a = a + 1/60` first reaches 0.5 on tick 31


@pytest.fixture
def _stage():
    """A real stage's tests: the game content, the mirror reset around."""
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    nc.reset()
    yield
    nc.reset()


def _world(mp):
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    nc.configure({})
    ships = list(iter_non_rock_ships())
    assert len(ships) == 3
    return ships


def _tick(n=1):
    for _ in range(n):
        App.g_kTimerManager._time += game_loop.TICK_DELTA
        game_loop._update_ship_subsystems()
        effect_queue.boundary()


def _handles(ships):
    return [-1 if handle_of(s) is None else handle_of(s) for s in ships]


def _run(ships):
    """One raw walk over `ships` (no articulation, no delivery). Its compute
    timer (6) is taken after it, as native_subsystems._step_set does."""
    try:
        return nc._h.combat_subsys_run(_handles(ships), game_loop.TICK_DELTA,
                                       nc._dmg_context())
    finally:
        native_subsystems._compute_taken()


def _cross_on_charge(ship, et, face=0):
    """A FRW_ABOVE check at 0.5 on watcher `face` of `ship`'s generator,
    every face set just under it: the regen crosses it on CHARGE_TICK."""
    shields = ship.GetShields()
    for f in range(6):
        shields.SetCurShields(f, shields.GetMaxShields(f) * 0.4999)
    evt = App.TGFloatEvent_Create()
    evt.SetEventType(et)
    evt.SetSource(shields)
    shields.GetShieldWatcher(face).AddRangeCheck(
        0.5, App.FloatRangeWatcher.FRW_ABOVE, evt)


def _spy_events(mp, types, log, label):
    mgr = App.g_kEventManager
    orig = mgr.AddEvent

    def add_event(e, _orig=orig):
        if e.GetEventType() in types:
            log.append(label(e))
        return _orig(e)
    event_posts.observe(mp, add_event, mgr)


def _spy_walk(mp, log):
    """Every per-set walk, marked in `log` as it begins and returns."""
    real = nc._h.combat_subsys_run

    def run(*args, _real=real):
        log.append("walk")
        out = _real(*args)
        log.append("walked")
        return out
    mp.setattr(nc._h, "combat_subsys_run", run)


def _spy_walk_handles(mp, log):
    """Every per-set walk's ships (handles, walk order) appended to `log`:
    the ones it was given, or (the stage's own call, Stage 3e Task 8) the
    native roster's, which the session holds."""
    real = nc._h.combat_subsys_run

    def run(*args, _real=real, **kw):
        out = _real(*args, **kw)
        log.append(list(args[0]) if args[0] is not None else list(out.ships))
        return out
    mp.setattr(nc._h, "combat_subsys_run", run)


@pytest.mark.usefixtures("_stage")
def test_walk_makes_no_python_call():
    """The walk is C++ start to finish: a profile hook around the per-set
    call sees no Python frame, though the walk crossed a shield check (an
    SDK event, queued)."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        _cross_on_charge(ships[0], App.Game_GetNextEventType())
        effect_queue.boundary()
        calls = []

        def hook(frame, event, arg):
            if event == "call":
                calls.append(frame.f_code.co_name)
        queued = 0
        run = nc._h.combat_subsys_run
        handles = _handles(ships)
        for _ in range(CHARGE_TICK):
            before = nc._h.combat_effect_size()
            ctx = nc._dmg_context()
            sys.setprofile(hook)
            try:
                run(handles, game_loop.TICK_DELTA, ctx)
            finally:
                sys.setprofile(None)
            queued += nc._h.combat_effect_size() - before
        effect_queue.flush(boundary=False)
    assert calls == [], calls
    assert queued >= 1


@pytest.mark.usefixtures("_stage")
def test_events_delivered_after_the_walk_in_order():
    """Two ships cross shield checks on the same tick: their handlers run
    after the walk returned, in walk (roster) order."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        et = App.Game_GetNextEventType()
        for ship in ships[:2]:
            _cross_on_charge(ship, et)
        effect_queue.boundary()
        log = []
        _spy_walk(mp, log)
        _spy_events(mp, (et,), log,
                    lambda e: e.GetSource().GetParentShip().GetName())
        _tick(CHARGE_TICK)
    names = [s.GetName() for s in ships[:2]]
    crossed = [x for x in log if x not in ("walk", "walked")]
    assert crossed == names, log
    # Both after the last walk of their stage returned.
    first = log.index(names[0])
    assert log[first - 1] == "walked", log
    assert log[first + 1] == names[1], log


@pytest.mark.usefixtures("_stage")
def test_handler_change_does_not_reach_a_later_ship_this_stage():
    """Ship A's crossing handler sets ship B's sensor slider: B's power
    piece this stage drew with the old slider (spec §2.3); the next stage
    draws with the new one. (What it received, not what it wants: the
    setter rescales `_power_wanted` itself, BC FUN_00562430.)"""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        a, b = ships[0], ships[1]
        sensors = b.GetSensorSubsystem()
        old = sensors.GetPowerPercentageWanted()
        new = 0.5 if old != 0.5 else 0.25
        _tick(70)               # past the first interval: budgets seeded
        et = App.Game_GetNextEventType()
        _cross_on_charge(a, et)
        effect_queue.boundary()
        fired = []

        def on_cross(e):
            sensors.SetPowerPercentageWanted(new)
            return "crossed"
        _spy_events(mp, (et,), fired, on_cross)
        for _ in range(2 * CHARGE_TICK):
            _tick(1)
            if fired:
                break
        assert fired == ["crossed"]
        got_then = _sm.get(sensors, '_power_received')
        _tick(1)
        got_next = _sm.get(sensors, '_power_received')
        dt = game_loop.TICK_DELTA
        normal = _sm.get(sensors, '_normal_power')
    assert normal > 0.0
    assert got_then == (normal * dt) * old
    assert got_next == (normal * dt) * new


@pytest.mark.usefixtures("_stage")
def test_flush_is_once_per_stage_not_per_set():
    """Two sets: ship A (set 1) crosses a check whose handler sets ship B's
    (set 2) sensor slider. One flush per STAGE (spec section 4) means B's
    walk this stage still drew with the old slider; a flush per set would
    have delivered the handler before set 2's walk."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        a, b = ships[0], ships[1]
        sensors = b.GetSensorSubsystem()
        old = sensors.GetPowerPercentageWanted()
        new = 0.5 if old != 0.5 else 0.25
        _tick(70)
        et = App.Game_GetNextEventType()
        _cross_on_charge(a, et)
        effect_queue.boundary()
        # Two real sets: A alone in the first, B and the rest in a second
        # one after it (the stage walks the native roster, Stage 3e Task 8:
        # patching an iterator to split the set would change nothing).
        first = a.GetContainingSet()
        second = App.SetClass_Create()
        second.SetName("Second Set")
        App.g_kSetManager._sets["Second Set"] = second
        for ship in [b] + ships[2:]:
            first.RemoveObjectFromSet(ship.GetName())
            second.AddObjectToSet(ship, ship.GetName())
        log = []
        _spy_walk_handles(mp, log)
        fired = []

        def on_cross(e):
            sensors.SetPowerPercentageWanted(new)
            return "crossed"
        _spy_events(mp, (et,), fired, on_cross)
        for _ in range(2 * CHARGE_TICK):
            _tick(1)
            if fired:
                break
        assert fired == ["crossed"]
        got_then = _sm.get(sensors, '_power_received')
        normal = _sm.get(sensors, '_normal_power')
    assert log[-2:] == [_handles([a]), _handles([b] + ships[2:])], log[-2:]
    assert normal > 0.0
    assert got_then == (normal * game_loop.TICK_DELTA) * old


@pytest.mark.usefixtures("_stage")
def test_flush_error_does_not_mask_the_walk_error():
    """A set's walk raises and the closing flush raises too: the caller
    sees the WALK's error (the flush's is logged, not raised over it)."""
    with pytest.MonkeyPatch.context() as mp:
        _world(mp)

        def bad_step(handles, dt, **kw):
            raise ValueError("walk")

        def bad_flush(*a, **k):
            raise KeyError("flush")
        mp.setattr(native_subsystems, "_step_set", bad_step)
        mp.setattr(effect_queue, "flush", bad_flush)
        with pytest.raises(ValueError, match="walk"):
            native_subsystems.step_all(game_loop.TICK_DELTA)


@pytest.mark.usefixtures("_stage")
def test_forced_decloak_state_is_native():
    """A cloaked ship's reserve runs dry: the walk itself snaps the cloak
    DECLOAKED (IsCloaked() is False right after it, before any delivery);
    ET_DECLOAK_COMPLETED arrives at the flush."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        ship = next(s for s in ships if s.GetCloakingSubsystem() is not None)
        cloak = ship.GetCloakingSubsystem()
        _tick(5)
        cloak.StartCloaking()
        _tick(300)
        assert cloak.IsCloaked()
        log = []
        _spy_events(mp, (App.ET_DECLOAK_COMPLETED,), log,
                    lambda e: "decloaked")
        ship.GetPowerSubsystem().SetBackupBatteryPower(0.0)
        effect_queue.flush()
        for _ in range(60):
            _run(ships)
            if not cloak.IsCloaked():
                break
            effect_queue.flush(boundary=False)
        assert not cloak.IsCloaked()
        # _run took its walks' compute timer (final review M10).
        assert nc._h.combat_compute_take(
            native_subsystems._KERNEL_SUBSYSTEMS)[1] == 0
        assert _sm.get(cloak, '_cloak_state') == cloak.CLOAK_DECLOAKED
        assert _sm.get(cloak, '_transition_elapsed') == 0.0
        assert log == []                # queued, not yet delivered
        effect_queue.flush(boundary=False)
        assert log == ["decloaked"]
    assert native_subsystems.skip_counts() == {}


@pytest.mark.usefixtures("_stage")
def test_unfinishable_repair_item_is_skipped():
    """A worked item whose condition write the native chain cannot finish
    (its row names a property template the mirror cannot: a foreign
    condition watcher, the old trigger, raises at its assignment since
    Stage 3e) is passed over and counted, a REPAIR_ITEM skip (the Appc
    contract: no Python hand-back); the items before and after it are
    repaired with the same share."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        ship = ships[1]
        bay = ship.GetRepairSubsystem()
        subs = [s for s in iter_subsystems(ship)
                if s is not bay and s is not ship.GetHull()
                and s is not ship.GetPowerSubsystem()]
        a, b, c = subs[:3]
        for sub in (a, b, c):
            sub.SetCondition(sub.GetMaxCondition() * 0.5)
        # A `_property` that is no property template (a mod's object):
        # the record's raw member write (T20 slice 20-G5b: the generic
        # combat_set_ref is gone) names it -2.
        _sm.put(b, _property=object())
        assert nc._h.combat_dump(handle_of(b))["_property"] == \
            nc.REF_UNREPRESENTABLE
        effect_queue.boundary()
        _sm.put(bay, _queue=(a, b, c))          # owned (Stage 7b): a whole write
        bay.GetProperty().SetNumRepairTeams(3)
        before = [_sm.get(s, '_condition') for s in (a, b, c)]
        native_subsystems.reset()
        _tick(1)
        after = [_sm.get(s, '_condition') for s in (a, b, c)]
        skips = native_subsystems.skip_counts()
    assert skips == {("REPAIR", "REPAIR_ITEM"): 1}, skips
    assert after[1] == before[1]
    shares = [(y - x) * s.GetRepairComplexity()
              for x, y, s in zip(before, after, (a, b, c))]
    assert shares[0] > 0.0
    assert shares[2] == pytest.approx(shares[0])


@pytest.mark.usefixtures("_stage")
def test_articulation_side_effects_run_after_the_walk():
    """Each set's articulation is the walk's last piece (native, Stage 3c
    Task 12); what is left to Python of it -- the render push of a ship
    whose parts moved (pose_sink) -- runs after the walk returned, for every
    rigged ship in roster order (there is no Python tick_ship: Stage 3e
    Task 11)."""
    from tests.helpers.rig_all_ships import rig_all_ships
    from engine.appc import articulated_part, pose_sink
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        rig_all_ships()
        try:
            log = []
            _spy_walk(mp, log)
            pose_sink.set(lambda ship: log.append(ship.GetName()))
            _tick(1)
        finally:
            pose_sink.reset()
            articulated_part.reset()
    assert log == ["walk", "walked"] + [s.GetName() for s in ships], log


@pytest.mark.usefixtures("_stage")
def test_breach_event_queued_once():
    """A destroyed plant: the walk latches _breach_fired and queues BREACH
    once; _trigger_breach runs at delivery, after the walk, once."""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        plant = ships[2].GetPowerSubsystem()
        log = []
        _spy_walk(mp, log)
        _h.effect_drain_set_delivery_log(
            lambda kind, ops: log.append(
                ("breach", ops[0].GetParentShip().GetName()))
            if kind == "BREACH" else None)
        _tick(3)
        plant.SetCondition(0.0)
        effect_queue.boundary()
        native_subsystems.reset_counts()
        del log[:]
        _tick(5)
        entries = native_subsystems.event_counts()
    assert entries.get("BREACH") == 1, entries
    breaches = [x for x in log if isinstance(x, tuple)]
    assert breaches == [("breach", ships[2].GetName())]
    # Delivered after the walk that queued it returned.
    at = log.index(breaches[0])
    assert log[at - 1] == "walked", log
    assert _sm.get(plant, '_breach_fired') is True


# ── THE ROSTER (Stage 3e Task 8): the native one, whatever Python patches ──

@pytest.fixture
def _sets():
    """Sets of the test's own, the mirror live."""
    from engine.core.game import _set_current_game
    _set_current_game(None)
    App.g_kSetManager._sets.clear()
    nc.reset()
    nc.configure({})
    yield
    App.g_kSetManager._sets.clear()
    nc.reset()
    _set_current_game(None)


def _new_set(name):
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    App.g_kSetManager._sets[name] = pSet
    return pSet


def _bare_ship(name, pSet, ident=None):
    ship = ShipClass()
    ship.SetName(name)
    pSet.AddObjectToSet(ship, ident or name)
    return ship


def _python_roster_handles():
    """The roster the stage walked before Stage 3e Task 8 (a copy of the
    deleted ship_iter.iter_non_rock_ship_sets), as handles per set."""
    from engine.rocks.rock import is_rock
    out = []
    for _name, pSet in list(App.g_kSetManager._sets.items()):
        ships = [o for o in list(pSet._objects.values())
                 if isinstance(o, ShipClass) and not is_rock(o)]
        if ships:
            out.append(_handles(ships))
    return out


def _mixed_sets():
    """Three sets: the first with a ship under two identifiers, a rock, a
    non-ship and a second ship; an empty one; a third with two ships."""
    from engine.appc.objects import PhysicsObjectClass
    from engine.rocks.rock import RockClass_Create
    s1, _s2, s3 = _new_set("S1"), _new_set("S2"), _new_set("S3")
    a = _bare_ship("A", s1)
    rock = RockClass_Create(1.0, name="Rock")
    s1.AddObjectToSet(rock, "Rock")
    s1.AddObjectToSet(PhysicsObjectClass(), "Thing")
    s1.AddObjectToSet(a, "A again")
    b = _bare_ship("B", s1)
    c = _bare_ship("C", s3)
    d = _bare_ship("D", s3)
    return (s1, s3), (a, b, c, d)


@pytest.mark.usefixtures("_sets")
def test_the_stage_walks_the_python_rosters_sets():
    """One walk per set with ships, in g_kSetManager._sets order, each
    set's ships in slot order with multiplicity, rocks and non-ships left
    out: exactly the Python roster's sets (recorded equal on HEAD 35e3ff2b8,
    where Python built it)."""
    (_s1, _s3), (a, b, c, d) = _mixed_sets()
    want = _python_roster_handles()
    assert want == [_handles([a, a, b]), _handles([c, d])], want
    log = []
    with pytest.MonkeyPatch.context() as mp:
        _spy_walk_handles(mp, log)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    assert log == want
    assert native_subsystems.skip_counts() == {}


@pytest.mark.usefixtures("_sets")
def test_a_later_set_is_read_when_the_stage_reaches_it():
    """A set's snapshot is taken when the stage reaches it: what the
    Python after the first set's walk does to the later set (a ship added,
    one removed) is what that set's walk sees (as the generator saw it)."""
    (s1, s3), (a, b, c, d) = _mixed_sets()
    e = ShipClass()
    e.SetName("E")
    log = []
    with pytest.MonkeyPatch.context() as mp:
        _spy_walk_handles(mp, log)
        real = native_subsystems._compute_taken
        done = []

        def after_set(_real=real):
            _real()
            if not done:
                done.append(1)
                s3.RemoveObjectFromSet("C")
                s3.AddObjectToSet(e, "E")
        mp.setattr(native_subsystems, "_compute_taken", after_set)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    assert log == [_handles([a, a, b]), _handles([d, e])], log


@pytest.mark.usefixtures("_sets")
def test_a_row_less_ship_is_walked_as_a_no_row_skip(capsys):
    """A ship with no row (forget_rows, 3e Task 6) is in the roster with
    no handle: its pieces are NO_ROW skips and its articulation a no_row
    refusal, counted and logged once; the other ships are walked."""
    from tests.helpers.rowless import forget_row
    (_s1, _s3), (a, b, c, d) = _mixed_sets()
    forget_row(c)
    log = []
    native_subsystems.reset()
    with pytest.MonkeyPatch.context() as mp:
        _spy_walk_handles(mp, log)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    assert log == _python_roster_handles()
    assert log[1] == [-1, _handles([d])[0]], log
    skips = native_subsystems.skip_counts()
    assert skips == {(p, "NO_ROW"): 1
                     for p in ("SHIELD", "POWER", "CLOAK", "REPAIR")}, skips
    assert native_subsystems.articulation_refusals()["no_row"] == 1
    err = capsys.readouterr().err
    assert err.count("skip NO_ROW)") == 4, err


_ROSTER_TARGETS = (
    "engine.appc.ship_iter.iter_ships",
    "engine.appc.ship_iter.iter_non_rock_ships",
    "engine.appc.ship_iter.iter_set_objects",
    "engine.appc.ship_iter.iter_non_rock_ship_sets",
    "engine.core.loop.iter_non_rock_ships",
)


@pytest.mark.usefixtures("_sets")
def test_patching_the_python_rosters_changes_nothing(monkeypatch):
    """The Appc contract (engine stages never check for patches): the stage
    walks the native roster, so patching any Python roster iterator --
    ship_iter's or the loop's -- neither raises nor changes a walk: the
    same ships, the same sets, the same order. (Before Stage 3e Task 8 a
    patch gate, `_roster_is_stock`, raised here.)"""
    (_s1, _s3), ships = _mixed_sets()
    stock = []
    with pytest.MonkeyPatch.context() as mp:
        _spy_walk_handles(mp, stock)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    stray = ShipClass()
    stray.SetName("Stray")

    def fake(*_a, **_k):
        return iter([stray])
    for target in _ROSTER_TARGETS:
        monkeypatch.setattr(target, fake, raising=False)
    patched = []
    native_subsystems.reset_counts()
    with pytest.MonkeyPatch.context() as mp:
        _spy_walk_handles(mp, patched)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    assert patched == stock == _python_roster_handles()
    assert native_subsystems.counts()["stages"] == 1
    assert not hasattr(native_subsystems, "_roster_is_stock")


@pytest.mark.usefixtures("_sets")
def test_the_stage_hands_the_walk_no_ship_list():
    """The stage's every walk reads the set the native roster reached
    (combat_subsys_run(None, ...)): no ship list is built in Python, and
    the session names the ships it walked."""
    (_s1, _s3), _ships = _mixed_sets()
    given = []
    with pytest.MonkeyPatch.context() as mp:
        real = nc._h.combat_subsys_run

        def run(*args, _real=real, **kw):
            out = _real(*args, **kw)
            given.append((args[0], list(out.ships)))
            return out
        mp.setattr(nc._h, "combat_subsys_run", run)
        native_subsystems.step_all(game_loop.TICK_DELTA)
    assert given == [(None, h) for h in _python_roster_handles()], given


@pytest.mark.usefixtures("_sets")
def test_the_native_roster_binding_reaches_one_set_at_a_time():
    """combat_subsys_roster: START reaches the first set with ships, NEXT
    the next, None when none is left; a walk of None needs a reached set;
    END drops a walk a raise left behind."""
    _mixed_sets()
    want = _python_roster_handles()
    roster = nc._h.combat_subsys_roster
    start, nxt, end = (native_subsystems._START, native_subsystems._NEXT,
                       native_subsystems._END)
    assert roster(start) == want[0]
    assert roster(nxt) == want[1]
    assert roster(nxt) is None
    with pytest.raises(RuntimeError, match="no set reached"):
        nc._h.combat_subsys_run(None, game_loop.TICK_DELTA,
                                nc._dmg_context())
    with pytest.raises(RuntimeError, match="no walk"):
        roster(nxt)
    assert roster(start) == want[0]
    assert roster(end) is None
    with pytest.raises(RuntimeError, match="no set reached"):
        nc._h.combat_subsys_run(None, game_loop.TICK_DELTA,
                                nc._dmg_context())
    with pytest.raises(ValueError, match="mode"):
        roster(7)


@pytest.mark.usefixtures("_stage")
def test_a_raise_out_of_the_walk_leaves_every_row_its_record():
    """T20 slice 20-Xb X-5: a raise out of combat_subsys_run (forced here,
    after the real walk wrote its rows) re-syncs nothing, and nothing is
    left to re-sync: every subsystem row of the stage's ships reads its
    record (combat_dump against the C getters), and a re-push of each row
    (what the deleted native_subsystems._resync did with the deleted
    nc._push_all: THE PUSH, C since T20 slice 20-Z, run here through
    combat_push_pending, row_register.h) changes no dumped field. (This is the cover of the three retired _resync
    tests: test_ovr1_native_reads' slots, test_stage7b_power_weapon_fields'
    queued items, test_stage7b_ship_object_fields' consumers.)"""
    with pytest.MonkeyPatch.context() as mp:
        ships = _world(mp)
        for s in ships:
            s.GetPowerSubsystem().SetCondition(
                s.GetPowerSubsystem().GetMaxCondition() * 0.5)
        _tick(CHARGE_TICK)
        real = nc._h.combat_subsys_run
        ran = []

        def run(*a, _real=real, **k):
            _real(*a, **k)
            ran.append(1)
            raise RuntimeError("forced raise out of the walk")
        mp.setattr(nc._h, "combat_subsys_run", run)
        with pytest.raises(RuntimeError, match="forced raise"):
            game_loop._update_ship_subsystems()
        assert ran
        mp.undo()
        checked = 0
        pushed = []
        previous = _h.register_set_push_observer(
            lambda obj, h: pushed.append(h))
        try:
            for ship in ships:
                for sub in iter_subsystems(ship):
                    h = handle_of(sub)
                    if h is None:
                        continue
                    before = nc._h.combat_dump(h)
                    assert before["_condition"] == sub.GetCondition()
                    assert before["_max_condition"] == sub.GetMaxCondition()
                    _h.combat_push_pending([(h, sub)])
                    assert pushed[-1:] == [h]        # THE PUSH ran on it
                    assert nc._h.combat_dump(h) == before, \
                        type(sub).__name__
                    checked += 1
        finally:
            _h.register_set_push_observer(previous)
        assert checked > 10 and len(pushed) == checked
    effect_queue.flush(boundary=False)
