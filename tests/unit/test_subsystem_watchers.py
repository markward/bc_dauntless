"""Subsystem FloatRangeWatcher getters + per-tick drive (W1.T2).

Three SDK conditions obtain a FloatRangeWatcher from a subsystem getter and
register a threshold check on it:

* Conditions/ConditionPowerBelow.py     -> pPower.GetMainBatteryWatcher() /
                                           pPower.GetBackupBatteryWatcher()
                                           (watched var = battery FRACTION)
* Conditions/ConditionSingleShieldBelow.py -> pShields.GetShieldWatcher(side)
                                           (watched var = single-face FRACTION)
* Conditions/ConditionPulseReady.py     -> pWeapon.GetChargeWatcher()
                                           (watched var = charge FRACTION =
                                            charge / max_charge)

These tests pin (a) stable-identity getters and (b) that the owning subsystem
actually pushes the right quantity into its watcher each tick / on value
change, so the registered crossing event fires.
"""
from tests.helpers import sub_members as _sm
from tests.helpers import event_posts, watcher_members
from engine.appc.float_range_watcher import FloatRangeWatcher
from engine.appc.subsystems import SHIELD_CHARGE_PERIOD_S
from engine.appc.subsystems import HullSubsystem, PowerSubsystem, ShieldSubsystem
from engine.appc.weapon_subsystems import PulseWeapon
from engine.appc.properties import PowerProperty
from engine.appc.ships import ShipClass_Create
from engine.appc import effect_queue
from tests.helpers.subsystem_stage import tick_subsystem


class _RecordingEvent:
    """Minimal pEvent: records SetFloat values and that AddEvent was called.

    Registered with a watcher; we use a per-watcher event_manager that simply
    appends fired events so we can assert the crossing path ran."""
    def __init__(self):
        self.floats = []

    def SetFloat(self, v):
        self.floats.append(float(v))


class _FiringManager:
    """A real TGEventManager (`.em`) whose posts are recorded in `.fired`
    in place of delivery (CPA-80, T20 slice 20-Z2: a crossing posts to an
    App event manager only)."""

    def __init__(self, mp):
        self.fired = []
        self.em = event_posts.recording_manager(mp, self.fired.append)


def _bind_power_property(ps, *, output, main_cap, backup_cap=0.0):
    prop = PowerProperty("WarpCore")
    prop.SetPowerOutput(output)
    prop.SetMainBatteryLimit(main_cap)
    prop.SetBackupBatteryLimit(backup_cap)
    ps.SetProperty(prop)
    return prop


# ── Getter identity ──────────────────────────────────────────────────────────

def test_power_watcher_getters_return_stable_watchers():
    ps = PowerSubsystem("WarpCore")
    main = ps.GetMainBatteryWatcher()
    backup = ps.GetBackupBatteryWatcher()
    assert isinstance(main, FloatRangeWatcher)
    assert isinstance(backup, FloatRangeWatcher)
    assert main is not backup
    assert ps.GetMainBatteryWatcher() is main
    assert ps.GetBackupBatteryWatcher() is backup


def test_shield_watcher_getter_returns_stable_watcher_per_face():
    sh = ShieldSubsystem("Shields")
    front = sh.GetShieldWatcher(ShieldSubsystem.FRONT_SHIELDS)
    rear = sh.GetShieldWatcher(ShieldSubsystem.REAR_SHIELDS)
    assert isinstance(front, FloatRangeWatcher)
    assert front is not rear
    assert sh.GetShieldWatcher(ShieldSubsystem.FRONT_SHIELDS) is front


def test_charge_watcher_getter_returns_stable_watcher():
    pw = PulseWeapon("Pulse")
    w = pw.GetChargeWatcher()
    assert isinstance(w, FloatRangeWatcher)
    assert pw.GetChargeWatcher() is w


# ── Power: Update pushes the battery FRACTION ────────────────────────────────

def test_power_update_drives_main_battery_fraction_into_watcher(monkeypatch):
    """Draining the main battery below a registered fraction fires the
    crossing event with the fraction (matches ConditionPowerBelow).

    Task 3 note: idle drain is not active yet (Task 4); we use StealPower
    to lower the battery directly, then call Update to push the new fraction
    into the watcher.
    """
    ship = ShipClass_Create("Test")
    ps = ship.GetPowerSubsystem()
    _bind_power_property(ps, output=0.0, main_cap=1000.0)
    ps.SetMainBatteryPower(1000.0)
    # Seed the watcher's prior value at the full fraction (1.0).
    tick_subsystem(ps, 1.0)
    assert ps.GetMainBatteryWatcher().GetWatchedVariable() == 1.0

    mgr = _FiringManager(monkeypatch)
    w = ps.GetMainBatteryWatcher()
    watcher_members.put(w, event_manager=mgr.em)
    ev = _RecordingEvent()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)

    # Drain directly to 200 so fraction becomes 0.2 < 0.5.
    ps.StealPower(800.0)
    assert ps.GetMainBatteryPower() == 200.0
    tick_subsystem(ps, 1.0)  # pushes fraction 0.2 into watcher

    assert ps.GetMainBatteryWatcher().GetWatchedVariable() == 0.2
    assert mgr.fired, "main battery watcher did not fire on downward crossing"
    assert ev.floats[-1] == 0.2


def test_power_update_zero_main_cap_pushes_zero_fraction():
    """No divide-by-zero: a zero main-battery cap yields fraction 0.0."""
    ship = ShipClass_Create("Test")
    ps = ship.GetPowerSubsystem()
    _bind_power_property(ps, output=0.0, main_cap=0.0)
    tick_subsystem(ps, 1.0)
    assert ps.GetMainBatteryWatcher().GetWatchedVariable() == 0.0


def test_power_update_drives_backup_battery_fraction_into_watcher():
    ship = ShipClass_Create("Test")
    ps = ship.GetPowerSubsystem()
    _bind_power_property(ps, output=0.0, main_cap=1000.0, backup_cap=2000.0)
    ps.SetBackupBatteryPower(2000.0)
    tick_subsystem(ps, 1.0)
    assert ps.GetBackupBatteryWatcher().GetWatchedVariable() == 1.0


# ── Shield: drive single-face fraction ───────────────────────────────────────

def test_shield_update_drives_face_fraction_into_watcher(monkeypatch):
    sh = ShieldSubsystem("Shields")
    sh.SetMaxShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.TurnOn()
    # Seed prior value (fraction 1.0).
    tick_subsystem(sh, 0.0)
    w = sh.GetShieldWatcher(ShieldSubsystem.FRONT_SHIELDS)
    assert w.GetWatchedVariable() == 1.0

    mgr = _FiringManager(monkeypatch)
    watcher_members.put(w, event_manager=mgr.em)
    ev = _RecordingEvent()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)

    sh.SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 30.0)
    tick_subsystem(sh, 0.0)  # fraction 0.3 < 0.5

    assert w.GetWatchedVariable() == 0.3
    assert mgr.fired, "shield watcher did not fire on downward crossing"


# ── Shield: combined watcher (index 6 / NUM_SHIELDS) ─────────────────────────
# Bridge/Characters/Brex.py:107 and EngineerCharacterHandlers.py both call
# pShip.GetShields().GetShieldWatcher(6) — BC's COMBINED/overall shields
# watcher — and register FRW_BELOW checks at 5%..75% on it.

def test_shield_watcher_index_6_is_combined_watcher():
    sh = ShieldSubsystem("Shields")
    combined = sh.GetShieldWatcher(ShieldSubsystem.NUM_SHIELDS)
    assert isinstance(combined, FloatRangeWatcher)
    assert sh.GetShieldWatcher(ShieldSubsystem.NUM_SHIELDS) is combined
    for face in range(ShieldSubsystem.NUM_SHIELDS):
        assert combined is not sh.GetShieldWatcher(face)


def test_shield_combined_percentage_watcher_is_watcher_6():
    sh = ShieldSubsystem("Shields")
    assert sh.GetCombinedPercentageWatcher() is sh.GetShieldWatcher(
        ShieldSubsystem.NUM_SHIELDS)


def test_combined_shield_watcher_fires_on_downward_crossing(monkeypatch):
    """SetCurrentShields drives the combined FRACTION (total cur / total max)
    into watcher 6, firing a registered FRW_BELOW check when it crosses —
    the Brex.ConfigureForShip pattern (TGFloatEvent at fRange thresholds)."""
    sh = ShieldSubsystem("Shields")
    sh.SetMaxShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.SetMaxShields(ShieldSubsystem.REAR_SHIELDS, 100.0)
    sh.SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.SetCurrentShields(ShieldSubsystem.REAR_SHIELDS, 100.0)
    w = sh.GetShieldWatcher(ShieldSubsystem.NUM_SHIELDS)
    assert w.GetWatchedVariable() == 1.0

    mgr = _FiringManager(monkeypatch)
    watcher_members.put(w, event_manager=mgr.em)
    ev = _RecordingEvent()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)

    # Combined -> 100/200 = 0.5: touches but does not cross below.
    sh.SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 0.0)
    assert w.GetWatchedVariable() == 0.5
    assert not mgr.fired

    # Combined -> 60/200 = 0.3: crosses below 0.5, fires with the fraction.
    sh.SetCurrentShields(ShieldSubsystem.REAR_SHIELDS, 60.0)
    assert w.GetWatchedVariable() == 0.3
    assert mgr.fired, "combined shield watcher did not fire on crossing"
    assert ev.floats[-1] == 0.3


def test_combined_shield_watcher_catches_up_on_update_after_a_hit():
    """A hit drains a face directly without touching the watchers (per-face
    behaviour; the ramp is damage.h's since C runtime phase 2 Task 12
    deleted ShieldSubsystem.ApplyDamage); the combined watcher catches up on
    the next Update, exactly like the per-face ones."""
    from engine.appc import effect_queue as eq
    from engine.appc.combat import apply_hit
    from engine.appc.math import TGPoint3
    from engine.appc.ships import ShipClass_Create
    from engine.appc.subsystems import HullSubsystem
    ship = ShipClass_Create("Watched")
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1.0e6)
    ship.SetHull(hull)
    sh = ShieldSubsystem("Shields")
    sh.SetMaxCondition(100.0)
    sh.SetMaxShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.SetMaxShields(ShieldSubsystem.REAR_SHIELDS, 100.0)
    sh.SetCurrentShields(ShieldSubsystem.FRONT_SHIELDS, 100.0)
    sh.SetCurrentShields(ShieldSubsystem.REAR_SHIELDS, 100.0)
    sh.TurnOn()
    ship.SetShieldSubsystem(sh)
    w = sh.GetShieldWatcher(ShieldSubsystem.NUM_SHIELDS)
    assert w.GetWatchedVariable() == 1.0

    apply_hit(ship, 100.0, TGPoint3(0.0, 10.0, 0.0), None)   # the front
    eq.reset()
    assert sh.GetCurrentShields(ShieldSubsystem.FRONT_SHIELDS) == 0.0
    assert w.GetWatchedVariable() == 1.0  # stale until Update, like per-face
    # BC steps the watchers inside the 0.5 s charge block (spec
    # ShieldFacingDamage.md section 6.1 step 4.3), so an Update that does not
    # cross the accumulator threshold leaves the watcher stale by design.
    tick_subsystem(sh, 0.0)
    assert w.GetWatchedVariable() == 1.0
    tick_subsystem(sh, SHIELD_CHARGE_PERIOD_S)
    assert w.GetWatchedVariable() == 0.5


# ── Hull / base subsystem: GetCombinedPercentageWatcher ──────────────────────
# Bridge/Characters/Brex.py:108 calls pShip.GetHull().
# GetCombinedPercentageWatcher() and registers FRW_BELOW checks on it. The
# watcher is lazily created on the base subsystem (any subsystem the SDK
# asks) and tracks GetConditionPercentage(). All _condition mutations route
# through SetCondition / SetMaxCondition (combat damage at
# engine/appc/objects.py:693,709 calls SetCondition), so driving those two
# covers the combat path.

def test_combined_percentage_watcher_lazy_and_stable():
    hull = HullSubsystem("Hull")
    w = hull.GetCombinedPercentageWatcher()
    assert isinstance(w, FloatRangeWatcher)
    assert hull.GetCombinedPercentageWatcher() is w


def test_combined_percentage_watcher_seeded_with_condition_percentage():
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(100.0)   # seeds current to 100 (SDK App.py:5601)
    hull.SetCondition(40.0)
    w = hull.GetCombinedPercentageWatcher()
    assert w.GetWatchedVariable() == 0.4


def test_set_condition_drives_combined_percentage_watcher(monkeypatch):
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(100.0)
    w = hull.GetCombinedPercentageWatcher()
    assert w.GetWatchedVariable() == 1.0

    mgr = _FiringManager(monkeypatch)
    watcher_members.put(w, event_manager=mgr.em)
    ev = _RecordingEvent()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)

    hull.SetCondition(30.0)   # 0.3 < 0.5: downward crossing
    effect_queue.boundary()             # the tick boundary
    assert w.GetWatchedVariable() == 0.3
    assert mgr.fired, "hull combined watcher did not fire on crossing"
    assert ev.floats[-1] == 0.3


def test_set_max_condition_drives_combined_percentage_watcher():
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(100.0)
    hull.SetCondition(80.0)
    w = hull.GetCombinedPercentageWatcher()
    assert w.GetWatchedVariable() == 0.8
    hull.SetMaxCondition(200.0)   # condition stays 80 -> fraction 0.4
    assert w.GetWatchedVariable() == 0.4


# ── Pulse: drive charge fraction ─────────────────────────────────────────────

def test_pulse_update_drives_charge_fraction_into_watcher(monkeypatch):
    pw = PulseWeapon("Pulse")
    _sm.put(pw, _max_charge=10.0)
    _sm.put(pw, _recharge_rate=0.0)
    pw.SetChargeLevel(10.0)
    pw.UpdateCharge(0.0)
    w = pw.GetChargeWatcher()
    assert w.GetWatchedVariable() == 1.0

    mgr = _FiringManager(monkeypatch)
    watcher_members.put(w, event_manager=mgr.em)
    ev = _RecordingEvent()
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, ev)

    pw.SetChargeLevel(2.0)
    pw.UpdateCharge(0.0)  # fraction 0.2 < 0.5

    assert w.GetWatchedVariable() == 0.2
    assert mgr.fired, "charge watcher did not fire on downward crossing"



def test_pulse_record_watch_checks_follow_the_charge_watchers_checks():
    """A pulse cannon's record `_watch_checks` is its adopted charge
    watcher's check count (ruling T10-2), followed through the SDK's
    Add/RemoveRangeCheck; the watcher's value is the record's, so after a
    K0 step it keeps no `_value` of its own (what the deleted mirror audit
    checked, T20 slice 20-A; the checks and the own-value flag are the
    watcher's C struct since 20-W: tests/helpers/watcher_members)."""
    pw = PulseWeapon("Pulse")
    w = pw.GetChargeWatcher()

    def count():
        return _sm.get(pw, "_watch_checks")

    assert count() == len(watcher_members.get(w)["checks"]) == 0
    first = w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW,
                            _RecordingEvent())
    assert count() == len(watcher_members.get(w)["checks"]) == 1
    second = w.AddRangeCheck(0.25, FloatRangeWatcher.FRW_ABOVE,
                             _RecordingEvent())
    assert count() == len(watcher_members.get(w)["checks"]) == 2
    w.RemoveRangeCheck(first)
    assert count() == len(watcher_members.get(w)["checks"]) == 1
    w.RemoveRangeCheck(second)
    assert count() == len(watcher_members.get(w)["checks"]) == 0
    w.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BELOW, _RecordingEvent())
    _sm.put(pw, _max_charge=10.0)
    _sm.put(pw, _recharge_rate=1.0)
    pw.SetChargeLevel(2.0)
    pw.UpdateCharge(0.5)                # the K0 step
    assert w.GetWatchedVariable() > 0.2
    assert count() == len(watcher_members.get(w)["checks"]) == 1
    assert not watcher_members.get(w)["has_value"]

# ── Integration: ConditionPowerBelow flips on a real drain ───────────────────

def test_condition_power_below_flips_status_on_drain():
    """End-to-end: a real ConditionPowerBelow against a ship's PowerSubsystem
    starts at status 0 (full battery) and flips to 1 once battery falls
    below the fraction.

    Task 3 note: idle drain is not active yet (Task 4); we use StealPower
    to lower the battery, then call Update to push the watcher crossing.
    """
    from engine.appc.ai import ConditionScript_Create

    ship = ShipClass_Create("PowerTarget")
    ps = ship.GetPowerSubsystem()
    _bind_power_property(ps, output=0.0, main_cap=1000.0)
    ps.SetMainBatteryPower(1000.0)
    tick_subsystem(ps, 1.0)  # seed watcher at fraction 1.0

    # ConditionPowerBelow(pCodeCondition, pObject, bReserveOnly, fPowerFraction)
    cs = ConditionScript_Create(
        "Conditions.ConditionPowerBelow", "ConditionPowerBelow",
        ship, 0, 0.5,
    )
    assert cs._instance is not None, cs._init_error
    assert cs.GetStatus() == 0  # battery full, above fraction

    # Drain directly to 200 (fraction 0.2 < 0.5) then let Update push the watcher.
    ps.StealPower(800.0)
    tick_subsystem(ps, 1.0)  # fraction -> 0.2, crosses below 0.5

    assert cs.GetStatus() == 1
