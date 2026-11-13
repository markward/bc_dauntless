"""The subsystem stage's seven queue kinds and their delivery (native App
layer Stage 3a, spec 2026-11-13-native-app-stage3a-power-shields-design.md
2.2-2.3). The C++ walk appends them in Task 5; here entries are posted
directly, in the kernel's shape (handles as ints), and delivered by
effect_queue."""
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

    monkeypatch.setattr(App.g_kEventManager, "AddEvent", add_event)
    return log


def _h_of(obj):
    return obj.__dict__["_nslot"]


def _post(kind, *ops):
    """A kernel-shaped entry, typed by the kind's frozen layout."""
    k = getattr(eq, kind)
    _h.combat_effect_post_typed(k, eq.OPERANDS[k], *ops)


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
    assert names[at + 8] == "COND_WATCH"


def test_kind_classes_are_named_not_ranges():
    assert eq.STAGE_KINDS == frozenset(getattr(eq, n) for n in STAGE_KINDS)
    assert not (eq.STAGE_KINDS & eq.DAMAGE_KINDS)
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
    seen = []
    monkeypatch.setattr(eq, "_DELIVER", tuple(
        (lambda *ops: seen.append(ops)) if k == eq.SHIELD_CROSS else fn
        for k, fn in enumerate(eq._DELIVER)))
    _post("SHIELD_CROSS", _h_of(gen), 3, 0.6, 0.4)
    eq.flush(boundary=False)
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
    calls = []
    monkeypatch.setattr(PowerSubsystem, "_trigger_breach",
                        lambda self: calls.append(self))
    _post("BREACH", _h_of(plant))
    eq.flush(boundary=False)
    assert calls == [plant]


def test_stage_kinds_delivered_on_non_boundary_flush(monkeypatch):
    plant = PowerSubsystem("Warp Core")
    ship = ship_for(plant)
    calls = []
    monkeypatch.setattr(PowerSubsystem, "_trigger_breach",
                        lambda self: calls.append(self))
    _post("BREACH", _h_of(plant))
    eq.flush(boundary=False)
    assert calls == [plant]
    assert eq.counts()["damage"] == 0
    # a damage kind is still held by the same flush
    _post("SPLASH", _h_of(ship))
    eq.flush(boundary=False)
    assert eq.counts()["delivered"] == 1
    assert _h.combat_effect_size() == 1


def test_entry_for_a_deleted_ship_is_skipped(monkeypatch):
    gen = ShieldSubsystem("Shield Generator")
    plant = PowerSubsystem("Warp Core")
    ship = ShipClass()
    ship.SetShieldSubsystem(gen)
    ship.SetPowerSubsystem(plant)
    calls = []

    def first(self, old, new):
        ship.__dict__["_deleted"] = True
    monkeypatch.setattr(FloatRangeWatcher, "_fire_crossed", first)
    monkeypatch.setattr(PowerSubsystem, "_trigger_breach",
                        lambda self: calls.append(self))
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

    class Q(set):
        def discard(self, x):
            order.append(("discard", x))
            super().discard(x)
    bay._queue = Q([item])
    monkeypatch.setattr(RepairSubsystem, "_fire_repair_event",
                        lambda self, ev, sub, dest=None:
                        order.append((ev, sub)))
    _post("REPAIR_DONE", _h_of(bay), _h_of(item))
    eq.flush(boundary=False)
    assert order == [("discard", item), ("ET_REPAIR_COMPLETED", item)]
