"""Stage 7b Task 4: the power, sensor, impulse, shield, repair and cloak
config (B5) and the weapon config (B6) are C++-owned (native App layer
Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5, §8, traps §6.3, §6.4, §6.10; our design).

Pinned here: the 27 fields (38 before C runtime phase 2 Task 9) are owned kinds on their declaring classes; no
owned name sits in the instance dict while the row lives; every §5.4
in-place site is a whole write the row shows (AddProbe, Add/
RemoveKnownObject, the exited-set clear, SetMaxShields,
SetShieldChargePerSecond, the repair queue's add / priority toggle /
completion / clear, AddAmmoType, RemoveAmmoType); IsObjectKnown equals
membership; `probes()` writes only on a change; the class defaults (class
read, instance override, `del`); `_max_ready` resizes both slot lists to the
WRITTEN value, on the main thread at once and off it at the drain; the
ammo lookups equal the dict's `.get`; each SDK int setter takes 2.0 and
stores 2; the repair queue keeps `_in_repair_queue` on every write; the
selected slot reads None from the row and refuses -1 (the row's None);
and the subsystem resync finds the bay's queue through the descriptor.
Boots nothing."""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import effect_queue
from engine.appc import native_combat as nc
from engine.appc import native_subsystems, sensor_contacts
from engine.appc.subsystems import (
    PSM_BACKUP_ONLY, PSM_MAIN_FIRST, CloakingSubsystem,
    ImpulseEngineSubsystem, PoweredSubsystem, RepairSubsystem,
    SensorSubsystem, ShieldSubsystem, ShipSubsystem, repair_ship_fully)
from engine.appc.weapon_subsystems import (
    PhaserSystem, PulseWeapon, TorpedoAmmoType, TorpedoSystem, TorpedoTube,
    TractorBeamSystem, WeaponSystem, _EnergyWeaponFireMixin)

_S = nc.OwnedScalar
#: name -> (declaring class, owned kind, scalar type or None), all 26 (C
#: runtime phase 2 Task 10: the repair queue is the bay's native record,
#: tests/unit/test_subsystem_deliveries_native.py).
KINDS = {
    # B5 (C runtime phase 2 Task 9: B5's scalars and float lists --
    # _is_on, _normal_power, _power_percentage_wanted, _base_sensor_range,
    # the impulse limits, _max_shields, _charge_per_second,
    # _transition_duration -- are subsystem native record members, no
    # owned kind; tests/unit/test_subsystems_native.py pins them.)
    ("POWER_MODE", PoweredSubsystem): (nc.OwnedClassDefault, int),
    ("DRAWS_DIRECT_FROM_MAIN", PoweredSubsystem): (nc.OwnedClassDefault, bool),
    ("_probe_ids", SensorSubsystem): (nc.OwnedIds, list),
    ("_known_objects", SensorSubsystem): (nc.OwnedIds, set),
    ("POWER_MODE", CloakingSubsystem): (nc.OwnedClassDefault, int),
    ("CLOAK_RESERVE_DRAIN_PER_SECOND", CloakingSubsystem):
        (nc.OwnedClassDefault, float),
    # B6
    ("_max_charge", _EnergyWeaponFireMixin): (_S, float),
    ("_min_firing_charge", _EnergyWeaponFireMixin): (_S, float),
    ("_normal_discharge_rate", _EnergyWeaponFireMixin): (_S, float),
    ("_power_setting", _EnergyWeaponFireMixin): (_S, int),
    ("_recharge_rate", _EnergyWeaponFireMixin): (_S, float),
    ("_firing_chain_mode", WeaponSystem): (_S, int),
    ("_single_fire", WeaponSystem): (_S, int),
    ("_unlimited", TorpedoAmmoType): (_S, bool),
    ("_max_torpedoes", TorpedoAmmoType): (_S, int),
    ("_selected_slot", TorpedoSystem): (nc.OwnedOptInt, nc.OPT_INT),
    ("_ammo_by_slot", TorpedoSystem): (nc.OwnedSlotMap, list),
    ("_power_level", PhaserSystem): (_S, int),
    ("DRAWS_DIRECT_FROM_MAIN", TractorBeamSystem): (nc.OwnedClassDefault, bool),
    ("_mode", TractorBeamSystem): (_S, int),
    ("_cooldown_time", PulseWeapon): (_S, float),
    ("_watch_checks", PulseWeapon): (_S, int),
    ("_max_ready", TorpedoTube): (nc.OwnedMaxReady, int),
    ("_immediate_delay", TorpedoTube): (_S, float),
    ("_skew_fire", TorpedoTube): (_S, bool),
    ("_reload_delay", TorpedoTube): (_S, float),
}


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


def _off_main(fn):
    err = []

    def run():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - reported below
            err.append(e)
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert not err, err


def _row(o):
    return handle_of(o)


def _ids(o, key):
    return _h.combat_get_ids(_row(o), nc._fid(key))


def _floats(o, key):
    return _h.combat_get_floats(_row(o), nc._fid(key))


def _int(o, key):
    return _h.combat_get_scalar(_row(o), nc._fid(key),
                                nc._push_code("PUSH_INT"))


def _owned_in_dict(o):
    names = {n for n, _f in nc._owned_fields_of(type(o))}
    return sorted(names & set(o.__dict__))


def _damaged(cond=50.0):
    sub = ShipSubsystem("Damaged")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(cond)
    return sub


# ── the declarations ──────────────────────────────────────────────────────

def test_the_26_fields_are_owned_kinds():
    assert len(KINDS) == 26
    for (name, owner), (kind, t) in KINDS.items():
        d = vars(owner)[name]
        assert type(d) is kind or (kind is nc.OwnedRefList
                                   and isinstance(d, kind)), (name, type(d))
        assert d._type is t, (name, d._type)
    assert _sm.get(vars(TorpedoSystem)["_ammo_by_slot"], '_target') == "Ammo"


@pytest.mark.parametrize("make", [
    SensorSubsystem, ImpulseEngineSubsystem, ShieldSubsystem,
    RepairSubsystem, CloakingSubsystem, PhaserSystem, PulseWeapon,
    TorpedoSystem, TorpedoTube, TractorBeamSystem,
    lambda: TorpedoAmmoType("Photon", max_torpedoes=4)])
def test_no_owned_name_in_the_dict_while_the_row_lives(make):
    o = make()
    assert handle_of(o) is not None
    assert _owned_in_dict(o) == []


# ── §5.4: every in-place site is a whole write ────────────────────────────

def test_add_probe_is_a_whole_write():
    s = SensorSubsystem()
    s.AddProbe(7)
    s.AddProbe(9.0)
    assert s._probe_ids == (7, 9)
    assert _ids(s, "_probe_ids") == (7, 9)


def test_known_objects_add_and_remove_are_whole_writes():
    s = SensorSubsystem()
    a, b = App.ShipClass_Create(), App.ShipClass_Create()
    s.AddKnownObject(a)
    s.AddKnownObject(b)
    s.AddKnownObject(a)
    assert sorted(_ids(s, "_known_objects")) == sorted(
        [a.GetObjID(), b.GetObjID()])
    s.RemoveKnownObject(a)
    assert list(_ids(s, "_known_objects")) == [b.GetObjID()]
    assert s._known_objects == frozenset([b.GetObjID()])


def test_known_objects_raising_obj_changes_nothing_and_is_logged(monkeypatch):
    """No mutation sits inside the swallow: an object whose GetObjID
    raises is logged and the row is unchanged."""
    s = SensorSubsystem()
    a = App.ShipClass_Create()
    s.AddKnownObject(a)
    logged = []
    from engine import dev_mode
    monkeypatch.setattr(dev_mode, "log_swallowed",
                        lambda what, e: logged.append(what))

    class _Bad:
        def GetObjID(self):
            raise RuntimeError("no id")
    s.AddKnownObject(_Bad())
    s.RemoveKnownObject(_Bad())
    assert logged == ["AddKnownObject", "RemoveKnownObject"]
    assert list(_ids(s, "_known_objects")) == [a.GetObjID()]


def test_the_players_exit_clears_the_known_set(monkeypatch):
    player = App.ShipClass_Create()
    sensors = player.GetSensorSubsystem()
    other = App.ShipClass_Create()
    sensors.AddKnownObject(other)
    assert _ids(sensors, "_known_objects")
    monkeypatch.setattr(sensor_contacts, "current_player", lambda: player)
    sensor_contacts.on_exited_set(None, player)
    assert _ids(sensors, "_known_objects") == ()
    assert sensors._known_objects == frozenset()


def test_is_object_known_equals_membership():
    s = SensorSubsystem()
    ships = [App.ShipClass_Create() for _ in range(3)]
    s.AddKnownObject(ships[1])
    for o in ships:
        assert s.IsObjectKnown(o) == (1 if o.GetObjID()
                                      in s._known_objects else 0)
    assert s.IsObjectKnown(ships[1]) == 1
    assert s.IsObjectKnown(None) == 0


def test_set_max_shields_and_charge_rate_are_whole_writes():
    sh = ShieldSubsystem()
    sh.SetMaxShields(2, 300.0)
    sh.SetShieldChargePerSecond(4, 7)
    assert _floats(sh, "_max_shields")[2] == 300.0
    assert _floats(sh, "_charge_per_second")[4] == 7.0
    assert sh.GetMaxShields(2) == 300.0
    assert sh.GetShieldChargePerSecond(4) == 7.0
    assert sh.HasShields() == 1
    # the mirror re-derives has_shields from the element write
    assert _int(sh, "has_shields") == 1


def test_the_repair_queue_writes_are_whole_and_mark_membership():
    bay = RepairSubsystem()
    a, b, c = _damaged(), _damaged(), _damaged()
    for s in (a, b, c):
        assert bay.AddToRepairList(s) == 1
    want = [_row(a), _row(b), _row(c)]
    assert list(_ids(bay, "_queue")) == want
    assert _sm.get(bay, "_queue") == (a, b, c)
    assert _sm.get(a, "_in_repair_queue") and _sm.get(b, "_in_repair_queue") and _sm.get(c, "_in_repair_queue")
    assert bay.AddToRepairList(a) == 0          # a duplicate
    # the priority toggle: a waiting entry (no teams: all waiting) to head
    bay.HandleIncreasePriority(c)
    assert _sm.get(bay, "_queue") == (c, a, b)
    assert list(_ids(bay, "_queue")) == [_row(c), _row(a), _row(b)]
    # an active one (one team: the head works) demotes to the tail
    from engine.appc.properties import RepairSubsystemProperty
    prop = RepairSubsystemProperty("Engineering")
    prop.SetNumRepairTeams(1)
    bay.SetProperty(prop)
    bay.HandleIncreasePriority(c)
    assert _sm.get(bay, "_queue") == (a, b, c)
    # completion (the native piece's REPAIR_DONE delivery)
    effect_queue.emit(effect_queue.REPAIR_DONE, bay, b)
    effect_queue.flush(boundary=False)
    assert _sm.get(bay, "_queue") == (a, c)
    assert list(_ids(bay, "_queue")) == [_row(a), _row(c)]
    assert not _sm.get(b, "_in_repair_queue") and _sm.get(a, "_in_repair_queue")
    # a whole write from any caller keeps the marks
    _sm.put(bay, _queue=())
    assert _ids(bay, "_queue") == ()
    assert not _sm.get(a, "_in_repair_queue") and not _sm.get(c, "_in_repair_queue")


def test_repair_ship_fully_clears_the_bay_queue():
    ship = App.ShipClass_Create()
    bay = ship.GetRepairSubsystem()
    sub = _damaged()
    bay.AddToRepairList(sub)
    assert _ids(bay, "_queue")
    repair_ship_fully(ship)
    assert _ids(bay, "_queue") == ()
    assert not _sm.get(sub, "_in_repair_queue")


def test_an_off_main_queue_write_is_refused():
    """C runtime phase 2 Task 10: the queue is the bay's record, so an
    off-main AddToRepairList is refused first, nothing written (the deleted
    owned descriptor queued it for the drain)."""
    bay = RepairSubsystem()
    a = _damaged()
    err = []

    def run():
        try:
            bay.AddToRepairList(a)
        except RuntimeError as e:
            err.append(str(e))
    th = threading.Thread(target=run)
    th.start()
    th.join()
    assert len(err) == 1 and "nothing was written" in err[0]
    nc.drain()
    assert _ids(bay, "_queue") == ()
    assert not _sm.get(a, "_in_repair_queue")


def test_add_and_remove_ammo_type_are_whole_writes():
    ts = TorpedoSystem()
    p = TorpedoAmmoType("Photon", max_torpedoes=4)
    q = TorpedoAmmoType("Quantum", max_torpedoes=2)
    ts.AddAmmoType(p)
    ts.AddAmmoType(q)
    assert list(_ids(ts, "_ammo_by_slot")) == [0, _row(p), 1, _row(q)]
    assert ts.GetNumAmmoTypes() == 2
    ts.SetCurrentAmmoSlot(1)
    assert _sm.get(ts, '_selected_slot') == 1
    ts.RemoveAmmoType(1)
    assert list(_ids(ts, "_ammo_by_slot")) == [0, _row(p)]
    assert _sm.get(ts, '_selected_slot') is None
    assert _int(ts, "_selected_slot") == -1


# ── probes(): writes only on a change ─────────────────────────────────────

def test_probes_writes_only_when_the_list_changed(monkeypatch):
    s = SensorSubsystem()
    probe = App.ShipClass_Create()
    s.AddProbe(probe.GetObjID())
    s.AddProbe(10 ** 9)                         # resolves to nothing
    field = vars(SensorSubsystem)["_probe_ids"]
    writes = []
    real = field._store
    monkeypatch.setattr(field, "_store",
                        lambda o, v: (writes.append(v), real(o, v)))
    assert s.probes() == [probe]
    assert writes == [(probe.GetObjID(),)]       # the dead id pruned
    writes.clear()
    for _ in range(3):
        assert s.probes() == [probe]
    assert writes == []
    s2 = SensorSubsystem()
    writes.clear()                              # its construction's write
    assert s2.probes() == [] and writes == []


# ── the class defaults (trap §6.10) ───────────────────────────────────────

@pytest.mark.parametrize("cls, name, default", [
    (SensorSubsystem, "POWER_MODE", PSM_MAIN_FIRST),
    (CloakingSubsystem, "POWER_MODE", PSM_BACKUP_ONLY),
    (SensorSubsystem, "DRAWS_DIRECT_FROM_MAIN", False),
    (TractorBeamSystem, "DRAWS_DIRECT_FROM_MAIN", True),
    (CloakingSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 1000.0)])
def test_class_defaults_class_read_override_and_del(cls, name, default):
    assert getattr(cls, name) == default
    o = cls()
    assert getattr(o, name) == default
    assert name not in o.__dict__
    other = 1 if type(default) is int else (
        not default if type(default) is bool else 0.25)
    setattr(o, name, other)
    assert getattr(o, name) == other
    assert getattr(cls, name) == default        # the class keeps its constant
    assert getattr(cls(), name) == default
    delattr(o, name)
    assert getattr(o, name) == default


# ── `_max_ready` resizes with the written value (trap §6.3) ───────────────

def test_max_ready_resizes_both_lists_on_the_main_thread():
    t = TorpedoTube()
    t._max_ready = 2
    assert len(_sm.get(t, '_reload_timers')) == 2 and len(_sm.get(t, '_reload_advanced_at')) == 2
    t._max_ready = 3.0
    assert t._max_ready == 3
    assert len(_floats(t, "_reload_timers")) == 3
    assert len(_floats(t, "_reload_advanced_at")) == 3


def test_an_off_main_max_ready_resizes_to_the_written_length_at_the_drain():
    t = TorpedoTube()
    t._max_ready = 2
    _off_main(lambda: setattr(t, "_max_ready", 4))
    assert t._max_ready == 2                     # main reads the row
    assert len(_floats(t, "_reload_timers")) == 2
    nc.drain()
    assert t._max_ready == 4
    assert len(_floats(t, "_reload_timers")) == 4
    assert len(_floats(t, "_reload_advanced_at")) == 4


def test_a_queued_max_ready_whose_row_went_before_the_drain_resizes():
    """Task 4 review L2: the drain item's row-less branch (the object has
    no row when its queued write is applied) stores through the field's
    row-less store, so the resize still runs with the written value."""
    t = TorpedoTube()
    t._max_ready = 2
    _off_main(lambda: setattr(t, "_max_ready", 5))
    nc.hand_back_owned(t)           # the row's values into __dict__ ...
    _popped = handle_of(t)
    native_set_handle(t, -1)
    _h.combat_unregister(_popped)    # ... and no row
    assert len(_sm.get(t, '_reload_timers')) == 2
    nc.drain()
    assert t._max_ready == 5
    assert len(_sm.get(t, '_reload_timers')) == 5 and len(_sm.get(t, '_reload_advanced_at')) == 5


def test_a_rowless_tube_resizes_at_once():
    t = TorpedoTube()
    from tests.helpers.rowless import forget_row
    forget_row(t)
    assert handle_of(t) is None
    t._max_ready = 3
    assert t._max_ready == 3
    assert len(_sm.get(t, '_reload_timers')) == 3 and len(_sm.get(t, '_reload_advanced_at')) == 3


# ── the ammo lookups ──────────────────────────────────────────────────────

def test_the_ammo_lookups_equal_the_dicts_get(monkeypatch):
    ts = TorpedoSystem()
    assert ts.GetCurrentAmmoType() is None
    p = TorpedoAmmoType("Photon", max_torpedoes=4)
    q = TorpedoAmmoType("Quantum", max_torpedoes=2)
    ts.AddAmmoType(p)
    ts.AddAmmoType(q)
    calls = []
    field = vars(TorpedoSystem)["_ammo_by_slot"]
    real = field._lookup
    monkeypatch.setattr(field, "_lookup",
                        lambda o, s: (calls.append(s), real(o, s))[1])
    snapshot = _sm.get(ts, '_ammo_by_slot')
    for slot in (0, 1, 2, -1, 1.0):
        assert ts.GetAmmoType(slot) is snapshot.get(int(slot)), slot
    assert ts.GetCurrentAmmoType() is p
    ts.SetCurrentAmmoSlot(1)
    assert ts.GetCurrentAmmoType() is q
    assert len(calls) == 7


# ── SDK-facing int setters coerce ─────────────────────────────────────────

def test_each_sdk_int_setter_takes_a_float():
    ph = PhaserSystem()
    ph.SetPowerLevel(1.0)
    assert ph.GetPowerLevel() == 1 and type(_sm.get(ph, '_power_level')) is int
    pw = PulseWeapon()
    pw.SetPowerSetting(2.0)
    assert pw.GetPowerSetting() == 2
    ws = TorpedoSystem()
    ws.SetSingleFire(2.0)
    assert ws.GetSingleFire() == 2 and type(_sm.get(ws, '_single_fire')) is int
    ws.SetFiringChainMode(0.0)
    assert ws.GetFiringChainMode() == 0
    tr = TractorBeamSystem()
    tr.SetMode(2.0)
    assert tr.GetMode() == 2 and type(_sm.get(tr, '_mode')) is int
    tr.SetMode(3.7)
    assert tr.GetMode() == 3
    ammo = TorpedoAmmoType("Photon", max_torpedoes=4)
    ammo.SetMaxTorpedoes(2.0)
    assert ammo.GetMaxTorpedoes() == 2
    ammo.SetMaxTorpedoes(3.9)
    assert ammo.GetMaxTorpedoes() == 3
    ts = TorpedoSystem()
    ts.AddAmmoType(ammo)
    ts.AddAmmoType(TorpedoAmmoType("Quantum", max_torpedoes=2))
    ts.SetCurrentAmmoSlot(1.0)
    assert _sm.get(ts, '_selected_slot') == 1 and type(_sm.get(ts, '_selected_slot')) is int
    tube = TorpedoTube()
    tube.SetSkewFire(1)
    assert _sm.get(tube, '_skew_fire') is True and tube.IsSkewFire() == 1
    assert nc.setter_refusals() == {}


# ── the selected slot (an owned int or None) ──────────────────────────────

def test_the_selected_slot_reads_none_from_the_row_and_refuses_minus_one():
    ts = TorpedoSystem()
    assert _sm.get(ts, '_selected_slot') is None
    assert _int(ts, "_selected_slot") == -1
    _sm.put(ts, _selected_slot=3)
    assert _sm.get(ts, '_selected_slot') == 3 and _int(ts, "_selected_slot") == 3
    for bad in (-1, 2.5, "1"):
        with pytest.raises(TypeError):
            _sm.put(ts, _selected_slot=bad)
    assert _sm.get(ts, '_selected_slot') == 3
    assert nc.setter_refusals() == {"_selected_slot": 3}
    _sm.put(ts, _selected_slot=None)
    assert _sm.get(ts, '_selected_slot') is None


def test_the_selected_slot_hand_back_round_trip():
    ts = TorpedoSystem()
    _sm.put(ts, _selected_slot=2)
    nc.hand_back_owned(ts)
    assert ts.__dict__["_selected_slot"] == 2  # owned-guard: handed back
    ts2 = TorpedoSystem()
    nc.hand_back_owned(ts2)
    assert ts2.__dict__["_selected_slot"] is None  # owned-guard: handed back


# ── a power slider and the switch ─────────────────────────────────────────

def test_turn_on_and_off_and_the_slider_write_the_row():
    s = SensorSubsystem()
    s.TurnOff()
    assert _int(s, "_is_on") == 0 and s.IsOn() == 0
    s.TurnOn()
    assert _int(s, "_is_on") == 1 and s.IsOn() == 1
    s.SetPowerPercentageWanted(0.5)
    assert s.GetPowerPercentageWanted() == 0.5


# ── the resync reads the bay's queue through the descriptor ───────────────

def test_the_subsystem_resync_finds_the_queued_items(monkeypatch):
    ship = App.ShipClass_Create()
    bay = ship.GetRepairSubsystem()
    sub = _damaged()
    bay.AddToRepairList(sub)
    pushed = []
    monkeypatch.setattr(nc, "_push_all",
                        lambda o, h, owned=True: pushed.append(o))
    native_subsystems._resync([_row(ship)])
    assert sub in pushed


# ── the audit still checks a pulse weapon's watcher count ─────────────────

def test_the_audit_checks_a_pulse_weapons_watch_checks():
    pw = PulseWeapon()
    nc._failures.clear()
    nc.audit_mirror()
    assert not [f for f in nc.audit_failures() if f[1] == "_watch_checks"]
    pw._charge_watcher._checks[99] = (0.5, 1, None)   # behind its methods
    nc.audit_mirror()
    assert ("PulseWeapon", "_watch_checks") in nc.audit_failures()
    nc._failures.clear()
