"""Stage 7b Task 4: the power, sensor, impulse, shield, repair and cloak
config (B5) and the weapon config (B6) are C++-owned (native App layer
Stage 7b, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§2, §4, §5, §8, traps §6.3, §6.4, §6.10; our design).

Pinned here: no owned field is left on a declaring class (38 before C
runtime phase 2 Task 9, 27 before Task 19 moved the sensors' `_probe_ids`
and `_known_objects`, 15 before Task 11c moved SetupProperties' weapon
writes into the weapon record and the ammo's counts into its record, 5
before T20 slice 20-NC made the power class defaults plain constants over
record members); no owned name sits in the instance dict while the row
lives; every §5.4
in-place site is a whole write the row shows (SetMaxShields,
SetShieldChargePerSecond, the repair queue's add / priority toggle /
completion / clear, AddAmmoType, RemoveAmmoType; the sensors' AddProbe,
Add/RemoveKnownObject, the exited-set clear and probes() are pinned in
tests/unit/test_sensor_known_native.py since Task 19); the class defaults (the
class read and the record's member, 20-NC); the ammo lookups equal the dict's `.get`; each SDK int setter takes 2.0 and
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

#: name -> (declaring class, owned kind, scalar type or None), 5 (C
#: runtime phase 2 Task 10: the repair queue is the bay's native record,
#: tests/unit/test_subsystem_deliveries_native.py; Task 19: the sensors'
#: known set and probe list, tests/unit/test_sensor_known_native.py).
KINDS = {
    # B5 (C runtime phase 2 Task 9: B5's scalars and float lists --
    # _is_on, _normal_power, _power_percentage_wanted, _base_sensor_range,
    # the impulse limits, _max_shields, _charge_per_second,
    # _transition_duration -- are subsystem native record members, no
    # owned kind; tests/unit/test_subsystems_native.py pins them.)
    # (B5's class defaults -- POWER_MODE, DRAWS_DIRECT_FROM_MAIN and the
    # cloak's CLOAK_RESERVE_DRAIN_PER_SECOND -- are plain class constants
    # since T20 slice 20-NC, their instance values the record's members:
    # tests/unit/test_power_class_defaults_native.py.)
    # B6 (C runtime phase 2 Task 11: a weapon's own -- `_power_setting`,
    # `_firing_chain_mode`, `_single_fire`, `_selected_slot`,
    # `_ammo_by_slot`, `_power_level`, `_mode`, `_skew_fire` -- are its
    # native record's members, no owned kind; test_weapons_native pins
    # them; the pulse watcher's `_watch_checks` is the pulse record's,
    # ruling T10-2; Task 11c: SetupProperties' `_max_charge`,
    # `_min_firing_charge`, `_normal_discharge_rate`, `_recharge_rate`,
    # `_cooldown_time`, `_max_ready`, `_immediate_delay` and `_reload_delay`
    # are written into the record from C, test_weapons_native pins them;
    # and the ammo's `_unlimited` / `_max_torpedoes` are its native record's,
    # test_ammo_native pins them.)
    # (The tractor's DRAWS_DIRECT_FROM_MAIN likewise, 20-NC.)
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


# The row reads through the test-only dump (T20 slice 20-G5b: the generic
# field-id reads are gone), the id and float lists as the tuples the
# deleted reads returned.
def _ids(o, key):
    return tuple(_h.combat_dump(_row(o))[key])


def _floats(o, key):
    return tuple(_h.combat_dump(_row(o))[key])


def _int(o, key):
    return _h.combat_dump(_row(o))[key]


def _owned_in_dict(o):
    """The record member names an instance dict holds (none may: a member
    is its record's, and a dict entry of its name is a dead write)."""
    if isinstance(o, TorpedoAmmoType):
        return sorted(set(_h.ammo_member_names()) & set(o.__dict__))
    held = []
    for name in sorted(o.__dict__):
        try:
            _h.subsystem_member(o, name)    # KeyError: not this record's
        except KeyError:
            continue
        held.append(name)
    return held


def _damaged(cond=50.0):
    sub = ShipSubsystem("Damaged")
    sub.SetMaxCondition(100.0)
    sub.SetCondition(cond)
    return sub


# ── the declarations ──────────────────────────────────────────────────────

# (test_the_5_fields_are_owned_kinds retired, T20 slice 20-NC: KINDS is
# empty -- the last five, the power class defaults, are plain constants;
# tests/unit/test_power_class_defaults_native.py::
# test_each_class_default_is_a_plain_constant.)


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


# ── the class defaults (trap §6.10) ───────────────────────────────────────

@pytest.mark.parametrize("cls, name, default", [
    (SensorSubsystem, "POWER_MODE", PSM_MAIN_FIRST),
    (CloakingSubsystem, "POWER_MODE", PSM_BACKUP_ONLY),
    (SensorSubsystem, "DRAWS_DIRECT_FROM_MAIN", False),
    (TractorBeamSystem, "DRAWS_DIRECT_FROM_MAIN", True),
    (CloakingSubsystem, "CLOAK_RESERVE_DRAIN_PER_SECOND", 1000.0)])
def test_class_defaults_class_read_and_record(cls, name, default):
    """T20 slice 20-NC: the class read is the constant, an instance's value
    the record's member, written at init from it (no instance override, no
    `del`: the deleted OwnedClassDefault's)."""
    assert getattr(cls, name) == default
    o = cls()
    assert _sm.get(o, name) == default
    assert name not in o.__dict__
    other = 1 if type(default) is int else (
        not default if type(default) is bool else 0.25)
    _sm.put(o, **{name: other})
    assert _sm.get(o, name) == other
    assert getattr(cls, name) == default        # the class keeps its constant
    assert _sm.get(cls(), name) == default


# ── `_max_ready` and the slot lists (trap §6.3) ─────────────────────────────
# (test_max_ready_resizes_both_lists_on_the_main_thread,
# test_an_off_main_max_ready_resizes_to_the_written_length_at_the_drain and
# test_a_rowless_tube_resizes_at_once left with C runtime phase 2 Task 11c:
# the OwnedMaxReady descriptor whose write resized is deleted. The one
# engine writer of `_max_ready`, SetupProperties, writes the record from C
# and then rebuilds both slot lists to it (the tube's C _resize_slots), so
# no kernel meets lists of another length: test_weapons_native.py::
# test_setup_properties_calls_the_weapons_c_functions_not_a_patch.)


# ── the ammo lookups ──────────────────────────────────────────────────────

def test_the_ammo_lookups_equal_the_dicts_get(monkeypatch):
    ts = TorpedoSystem()
    assert ts.GetCurrentAmmoType() is None
    p = TorpedoAmmoType("Photon", max_torpedoes=4)
    q = TorpedoAmmoType("Quantum", max_torpedoes=2)
    ts.AddAmmoType(p)
    ts.AddAmmoType(q)
    # The slot map is the torpedo system's record (C runtime phase 2 Task
    # 11): the C lookups read it (the deleted OwnedSlotMap._lookup's call
    # count has nothing left to count).
    snapshot = _sm.get(ts, '_ammo_by_slot')
    for slot in (0, 1, 2, -1, 1.0):
        assert ts.GetAmmoType(slot) is snapshot.get(int(slot)), slot
    assert ts.GetCurrentAmmoType() is p
    ts.SetCurrentAmmoSlot(1)
    assert ts.GetCurrentAmmoType() is q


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

def test_the_selected_slot_reads_none_from_the_row():
    """The torpedo system record's `_selected_slot` (C runtime phase 2 Task
    11): -1 in the row reads None. (The descriptor's refusals and its
    hand-back are gone with it: the record member's write converts, and a
    parked record carries it whole.)"""
    ts = TorpedoSystem()
    assert _sm.get(ts, '_selected_slot') is None
    assert _int(ts, "_selected_slot") == -1
    _sm.put(ts, _selected_slot=3)
    assert _sm.get(ts, '_selected_slot') == 3 and _int(ts, "_selected_slot") == 3
    _sm.put(ts, _selected_slot=None)
    assert _sm.get(ts, '_selected_slot') is None


@pytest.mark.parametrize("value, reads", [
    (-1, None), (2.5, 2), ("1", 1), (True, 1), (-2, -2), (3.0, 3)])
def test_the_selected_slot_writer_coerces_with_int(value, reads):
    """The C member writer (weapons_native.cc `_selected_slot`) converts
    with int(): a float truncates, a numeric str parses, -1 is the
    no-selection sentinel and reads None (checkpoint A sweep A4, m6)."""
    ts = TorpedoSystem()
    _sm.put(ts, _selected_slot=value)
    assert _sm.get(ts, '_selected_slot') == reads
    if reads is None:
        assert _sm.get(ts, '_selected_slot') is None
        assert _int(ts, "_selected_slot") == -1


@pytest.mark.parametrize("value, error", [
    ("x", ValueError), (object(), TypeError), (2 ** 70, OverflowError)])
def test_the_selected_slot_writer_refuses_what_int_cannot_hold(value, error):
    """What int() refuses (or a 64-bit row cannot hold) raises, and the row
    keeps its slot (checkpoint A sweep A4, m6)."""
    ts = TorpedoSystem()
    _sm.put(ts, _selected_slot=3)
    with pytest.raises(error):
        _sm.put(ts, _selected_slot=value)
    assert _sm.get(ts, '_selected_slot') == 3 and _int(ts, "_selected_slot") == 3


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


