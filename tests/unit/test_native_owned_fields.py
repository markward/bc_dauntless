"""The fields the native pieces and kernels write are the objects' native
records' (native App layer Stages 3a / 3b; records since C runtime phase 2
Tasks 9-11): no instance dict copy while the row lives, a Python read is
the record's, the mirror's read bindings answer the row, and a reference
keeps its referent alive.

(This file also tested the owned descriptor classes themselves, on
test-only classes carrying one: those tests went with the classes in T20
slice 20-G1. Their behaviour on the engine's own members is
tests/unit/test_record_member_reads.py, test_subsystems_native.py and
test_weapons_native.py.)"""
from tests.helpers import watcher_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402



@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _row(obj):
    return handle_of(obj)


def test_get_scalar_raises_on_a_stale_handle():
    o = ShipSubsystem("Stale")
    h = _row(o)
    assert h is not None
    fid, code = nc._fid("_charge_accum"), nc._push_code("PUSH_FLOAT")
    assert _h.combat_get_scalar(h, fid, code) == 0.0
    nc.forget_rows()
    _h.combat_clear()
    with pytest.raises(ValueError):
        _h.combat_get_scalar(h, fid, code)


def test_get_scalar_is_a_required_binding():
    """A .so older than the module must fail configure(), not the first read."""
    assert "combat_get_scalar" in nc._REQUIRED_BINDINGS


# ── Task 2: owned lists, sets and watcher values ──────────────────────────

def _fl(key):
    return nc._fid(key)


def test_new_bindings_are_required():
    for name in ("combat_get_floats", "combat_push_float_at",
                 "combat_get_ids"):
        assert name in nc._REQUIRED_BINDINGS


def test_get_floats_and_push_float_at_bindings():
    from engine.appc.weapon_subsystems import TorpedoTube
    o = TorpedoTube("Tube")
    fid = _fl("_reload_timers")
    _h.combat_set_floats(_row(o), fid, [1.0, 2.0])
    assert _h.combat_get_floats(_row(o), fid) == (1.0, 2.0)
    _h.combat_push_float_at(_row(o), fid, 1, 7.0)
    assert _h.combat_get_floats(_row(o), fid) == (1.0, 7.0)
    with pytest.raises(IndexError):
        _h.combat_push_float_at(_row(o), fid, 5, 7.0)


def _shield():
    from engine.appc.subsystems import ShieldSubsystem
    s = ShieldSubsystem("Shields")
    if handle_of(s) is None:
        nc.register(s, "Subsystem")
    return s


def test_adopted_watcher_value_reads_owner_row():
    s = _shield()
    w = s.GetShieldWatcher(1)
    assert watcher_members.get(w)["watch_owner"] is s
    assert not watcher_members.get(w)["has_value"]
    _h.combat_push_float_at(_row(s), _fl("shield_watch_values"), 1, 0.375)
    assert w.GetWatchedVariable() == 0.375


def test_adopted_watcher_write_goes_to_the_owner_row():
    s = _shield()
    w = s.GetShieldWatcher(2)
    w._update(0.25)
    assert not watcher_members.get(w)["has_value"]
    assert _h.combat_get_floats(
        _row(s), _fl("shield_watch_values"))[2] == 0.25
    assert w.GetWatchedVariable() == 0.25


def test_adopted_watcher_value_survives_forget_rows():
    """The parked record keeps an adopted watcher's value (C runtime phase 2
    Task 10 fix round 1: nothing is handed back into its dict)."""
    s = _shield()
    w = s.GetShieldWatcher(3)
    w._update(0.5)
    nc.forget_rows()
    assert not watcher_members.get(w)["has_value"]
    assert w.GetWatchedVariable() == 0.5

def test_released_watcher_keeps_its_value():
    s = _shield()
    w = s.GetShieldWatcher(0)
    _h.combat_push_float_at(_row(s), _fl("shield_watch_values"), 0, 0.125)
    s._shield_watchers = [w] + [type(w)() for _ in range(6)]
    w2 = s.GetShieldWatcher(4)
    s._shield_watchers = [type(w)() for _ in range(7)]
    assert watcher_members.get(w2)["watch_owner"] is not s
    assert w.GetWatchedVariable() == 0.125


def test_unadopted_watcher_keeps_its_own_value():
    from engine.appc.float_range_watcher import FloatRangeWatcher
    w = FloatRangeWatcher()
    w._update(0.3)
    assert w.GetWatchedVariable() == 0.3
    assert watcher_members.get(w)["value"] == 0.3


def test_power_battery_watcher_reads_owner_row():
    from engine.appc.subsystems import PowerSubsystem
    p = PowerSubsystem("Warp Core")
    if handle_of(p) is None:
        nc.register(p, "Subsystem")
    w = p._backup_battery_watcher
    assert watcher_members.get(w)["watch_owner"] is p and watcher_members.get(w)["watch_index"] == 1
    assert not watcher_members.get(w)["has_value"]
    _h.combat_push_float_at(_row(p), _fl("power_watch_values"), 1, 0.625)
    assert w.GetWatchedVariable() == 0.625


# ── The stage's fields (Task 3): owned by C++, no copy-back ─────────────────
# The spec list (2026-11-13-native-app-stage3a-power-shields-design.md §3.1).
# C runtime phase 2 Task 9 moved every one but the repair bay's notified set
# into the subsystem's native record (no descriptor, never in the instance
# dict): tests/unit/test_subsystems_native.py pins them there.
MOVED = {"_power_wanted", "_power_received", "_efficiency", "_power_factor",
         "_current_shields", "_ramp_fraction", "_charge_accum",
         "_available_power", "_main_battery_power", "_backup_battery_power",
         "_main_conduit_current", "_backup_conduit_current",
         "_interval_elapsed", "_power_dispensed", "_power_wanted_total",
         "_breach_fired", "_cloak_state", "_transition_elapsed",
         "_backup_reserve",
         # The repair queue (C runtime phase 2 Task 10): record members.
         "_queue", "_cannot_complete_notified", "_in_repair_queue"}
#: (The repair bay's notified set was the last owned subsystem field: a
#: record member since Task 10, in MOVED above.)
OWNED = {}
_OWNED_NAMES = {n for names in OWNED.values() for n in names}
_STAGE_WATCHERS = ("_main_battery_watcher", "_backup_battery_watcher")


def _stage_world(mp):
    """The power test's scene: combat_stress, the player and two ships."""
    import random

    import App
    from engine.appc.ship_iter import iter_non_rock_ships
    from tests.helpers import bc_assets, headless_mission
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    mp.setenv("DAUNTLESS_COMBAT_SHIPS", "2")
    App.g_kTimerManager._time = 0.0
    random.seed(0)
    headless_mission.clear_in_flight()
    headless_mission.load("engine.dev_missions.combat_stress")
    nc.configure({})
    return list(iter_non_rock_ships())


def _stage_tick():
    import App
    from engine.core import loop as game_loop
    App.g_kTimerManager._time += game_loop.TICK_DELTA
    game_loop._update_ship_subsystems()


def test_registered_subsystem_dict_has_no_owned_keys():
    from engine.appc.subsystems import iter_subsystems
    with pytest.MonkeyPatch.context() as mp:
        ships = _stage_world(mp)
        _stage_tick()
        seen = set()
        for ship in ships:
            for sub in iter_subsystems(ship):
                d = sub.__dict__
                assert handle_of(sub) is not None
                assert not (_OWNED_NAMES & set(d)), (
                    type(sub).__name__, sorted(_OWNED_NAMES & set(d)))
                assert not (MOVED & set(d)), type(sub).__name__
                for n in _OWNED_NAMES:
                    if hasattr(type(sub), n):
                        getattr(sub, n)     # reads back from the row
                        seen.add(n)
                watchers = list(d.get("_shield_watchers") or ())
                watchers += [d[n] for n in _STAGE_WATCHERS if n in d]
                for w in watchers:
                    assert not watcher_members.get(w)["has_value"], type(sub).__name__
    # Every owned name was read back.
    assert seen >= _OWNED_NAMES, sorted(seen)


def test_stage_writes_are_read_back():
    with pytest.MonkeyPatch.context() as mp:
        ships = _stage_world(mp)
        plant = ships[1].GetPowerSubsystem()
        plant.SetMainBatteryPower(plant.GetMainBatteryPower() * 0.5)
        before = after = plant.GetMainBatteryPower()
        # The battery moves at the plant's interval (1 s: a recharge into
        # the half-empty battery), so tick until the stage writes it.
        for _ in range(2 * 60):
            _stage_tick()
            after = plant.GetMainBatteryPower()
            if after != before:
                break
        row = _h.combat_dump(_row(plant))
    assert "_main_battery_power" not in plant.__dict__
    assert after == row["_main_battery_power"]
    assert after != before


# ── Stage 3b Task 7: owned refs, ref lists, offsets, resizable lists ──────
# On a test-only Subsystem-kind class holding existing weapon field ids
# (_target, _parent_subsystem, _target_list, _target_offset and the tube's
# slot lists).

from engine.appc.math import TGPoint3  # noqa: E402


def test_ref_and_offset_read_bindings_are_required():
    for name in ("combat_get_ref", "combat_get_offset"):
        assert name in nc._REQUIRED_BINDINGS


# ── Task 7 fix round 1 ─────────────────────────────────────────────────────

# ── Stage 3b Task 8: the weapon fields are owned; no weapon write-back ─────
# Every field K0, K1 and K2 write (re-derived from their write sites:
# k0_charging.cc Field:: writes, k1_fire_control.cc / k2_beams.cc names),
# by the class that declares it.

OWNED_WEAPON = {
    "_EnergyWeaponFireMixin": ["_charge_level", "_firing", "_depleted",
                               "_beam_on_countdown", "_dwell"],
    "Weapon": ["_firing", "_target", "_target_offset", "_fire_timer"],
    "WeaponSystem": ["_target", "_target_offset", "_fire_timer", "_fire_held",
                     "_held_target", "_held_offset", "_target_list",
                     "_force_update", "_group_fire_mode", "_last_weapon_idx",
                     "_last_group_fired"],
    "PulseWeapon": ["_cooldown_remaining"],
    "TorpedoTube": ["_reload_timers", "_reload_advanced_at", "_num_ready",
                    "_last_fire_time"],
    "TorpedoSystem": ["_last_system_fire_time"],
    "TorpedoAmmoType": ["_available"],
    "TractorBeamSystem": ["_next_emitter_index", "_was_firing",
                          "_engage_state"],
}
# (Every kernel-written weapon field is the weapon's native record member
# since C runtime phase 2 Tasks 11 and 11c; the ammo's `_available` is the
# ammo type's record's, ammo_native.h. No descriptor holds one.)


def test_weapon_fields_are_owned():
    """Each kernel-written weapon field is a member of the weapon's native
    record with no class attribute: the kernels' writes land where the App
    methods read."""
    import inspect
    from engine.appc import weapon_subsystems as ws
    from tests.helpers import sub_members
    for cls_name, names in OWNED_WEAPON.items():
        cls = getattr(ws, cls_name)
        for n in names:
            # The ammo type's counts are its own record's (Task 11c).
            members = (_h.ammo_member_names()
                       if cls_name == "TorpedoAmmoType"
                       else sub_members.names())
            assert n in members, (cls_name, n)
            with pytest.raises(AttributeError):
                inspect.getattr_static(cls, n)


def _fight(mp, ticks, ops=("fire",) * 4 + ("fire_pulse", "player_torps")):
    """A two-ship k1_fight scene (combat_stress) run `ticks` ticks with a
    firing op stream: every kernel native."""
    from tests.helpers import bc_assets, k1_fight
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    scene = k1_fight._Scene(mp, k1_fight.ON, ships="2")
    return scene.run(1, ops, ticks=ticks)


def _weapon_objects(scene):
    out = list(scene.systems) + list(scene.weapons)
    for g in scene.torpedo_systems:
        for slot in range(g.GetNumAmmoTypes()):
            ammo = g.GetAmmoType(slot)
            if ammo is not None:
                out.append(ammo)
    return out


def test_registered_weapon_dict_has_no_owned_keys():
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 10)
        from engine.appc import weapon_subsystems as ws
        seen = set()
        for obj in _weapon_objects(scene):
            d = obj.__dict__
            assert handle_of(obj) is not None, type(obj).__name__
            for cls_name, names in OWNED_WEAPON.items():
                if not isinstance(obj, getattr(ws, cls_name)):
                    continue
                for name in names:
                    # No kernel-written name is in __dict__ (a stray write
                    # would be a dead entry nothing reads): the record
                    # holds it, an unnameable referent in its keep.
                    assert name not in d, (type(obj).__name__, name)
                    seen.add((cls_name, name))
            w = d.get("_charge_watcher")
            if w is not None:
                assert not watcher_members.get(w)["has_value"]
    # The fight has a weapon of every class but the tractor system.
    want = {(c, n) for c, names in OWNED_WEAPON.items() for n in names
            if c != "TractorBeamSystem"}
    assert seen >= want, sorted(want - seen)


def test_charge_drains_and_refills_through_the_row():
    from engine.appc import weapon_subsystems as ws
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        banks = [w for w in scene.weapons if isinstance(w, ws.PhaserBank)]
        trace = {id(b): [] for b in banks}

        def record(sc):
            for b in banks:
                assert "_charge_level" not in b.__dict__
                level = b.GetChargeLevel()
                assert level == _h.combat_dump(_row(b))["_charge_level"]
                trace[id(b)].append(level)

        scene.run(1, ("fire",) * 6 + ("stop",), ticks=240,
                  before_frame=record)
    assert any(any(b < a for a, b in zip(t, t[1:])) for t in trace.values())
    assert any(any(b > a for a, b in zip(t, t[1:])) for t in trace.values())


def _player_phasers_and_foe(scene):
    player = scene.player
    system = player.GetPhaserSystem()
    foe = scene._foes(player)[0]
    return system, foe


def test_target_list_and_held_target_read_back():
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        system, foe = _player_phasers_and_foe(scene)
        system.StopFiring()
        system.StartFiring(foe)
        assert system.IsInTargetList(foe)
        assert system.GetNumTargets() == 1
        assert _sm.get(system, '_held_target') is foe
        assert type(_sm.get(system, '_target_list')) is tuple
        d = system.__dict__
        assert not ({"_target_list", "_held_target", "_fire_held"} & set(d))


class _Unnamed:
    """A script-made target the mirror cannot name (no row)."""

    def IsDead(self):
        return 0


def test_unnameable_target_reads_back_on_the_real_classes():
    """Review Focus 2 on WeaponSystem / Weapon: a target with no mirror row,
    set by SetTarget or added to the target list, reads back as itself."""
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        system, foe = _player_phasers_and_foe(scene)
        bank = system.GetWeapon(0)
        ghost = _Unnamed()
        bank.SetTarget(ghost)
        assert bank.GetTarget() is ghost
        system.SetTarget(ghost)
        assert system.GetTarget() is ghost
        system.StopFiring()
        system._add_target(foe)
        system._add_target(ghost)
        assert system.GetNumTargets() == 2
        assert system.IsInTargetList(ghost) and system.IsInTargetList(foe)
        assert _sm.get(system, '_target_list') == (foe, ghost)
        assert _h.combat_get_ids(_row(system), nc._fid("_target_list")) \
            == (_row(foe), nc.REF_UNREPRESENTABLE)
        # A tick of the pump: the walk cannot name the ghost, so it does not
        # fire (a counted no-fire) and never rewrites the list.
        from engine import host_loop
        from engine.core.loop import TICK_DELTA
        _sm.put(system, _fire_held=True)
        host_loop._pump_held_weapons(list(scene.ships), TICK_DELTA)
        assert _sm.get(system, '_target_list') == (foe, ghost)


def test_kernels_log_no_weapon_write():
    """Over a fight the kernels' records carry no write (Stage 3b), and
    nothing is left to apply one: since Stage 3d the binding has no write
    applier at all (combat_write_apply.h resolves entries only)."""
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 60)
        c = scene.counts
    assert not hasattr(nc, "_quiet_setter")
    assert not hasattr(_h, "combat_apply_log")
    assert c["k0_logged_writes"] == 0
    assert c["k1_records"] > 0 and c["k0_records"]["DONE"] > 0


def test_rowless_weapon_does_not_fire_until_its_row_returns():
    """Spec §3.3: a weapon with no row keeps its last values readable and
    is neither charged nor fired while it has no row (row-less via
    forget_rows (3e Task 6): no engine path takes a row away)."""
    from engine import host_loop
    from engine.core.loop import TICK_DELTA
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        system, foe = _player_phasers_and_foe(scene)
        bank = system.GetWeapon(0)
        bank.SetChargeLevel(bank.GetMaxCharge() * 0.25)
        # The scene's queued entries are skipped as gone: not pinned here.
        forget_row(bank, pending_ok=True)
        assert handle_of(bank) is None
        level = bank.GetChargeLevel()
        # The parked record's (Task 11c: no descriptor, no dict copy).
        assert level == _sm.get(bank, "_charge_level")
        assert "_charge_level" not in bank.__dict__
        system.StartFiring(foe)
        before = nc.counts()["k1_no_fire"].get("stale_row", 0)
        ships = list(scene.ships)
        for _ in range(5):
            host_loop._advance_weapons(ships, TICK_DELTA)
            host_loop._pump_held_weapons(ships, TICK_DELTA)
        assert bank.GetChargeLevel() == level           # not charged
        assert not bank.IsFiring()                      # not fired
        assert nc.counts()["k1_no_fire"].get("stale_row", 0) > before
        # Its row back: charged again.
        nc.register(bank, "Subsystem")
        # Re-push the system's list whole (owned since Stage 7b): the bank
        # read from its side list (-2) now has a handle.
        _sm.put(system, _children=list(_sm.get(system, '_children')))
        system.StopFiring()
        host_loop._advance_weapons(ships, TICK_DELTA)
        assert bank.GetChargeLevel() > level
        assert "_charge_level" not in bank.__dict__


def test_pulse_watcher_value_reads_the_row():
    from engine.appc import weapon_subsystems as ws
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        cannon = next(w for w in scene.weapons
                      if isinstance(w, ws.PulseWeapon))
        w = cannon._charge_watcher
        assert watcher_members.get(w)["owner"] is cannon
        assert not watcher_members.get(w)["has_value"]
        fid = nc._fid("_watch_value")
        _h.combat_set_f(_row(cannon), fid, 0.375)
        assert w.GetWatchedVariable() == 0.375
        w._update(0.5)
        assert not watcher_members.get(w)["has_value"]
        assert _h.combat_dump(_row(cannon))["_watch_value"] == 0.5
        nc.forget_rows()
        # The parked record answers (ruling T10-2: the value is the pulse
        # record's, parked whole; nothing is handed back to the watcher).
        assert not watcher_members.get(w)["has_value"]
        assert w.GetWatchedVariable() == 0.5


def test_tube_capacity_change_mid_fight_resizes_both_lists():
    """Review Focus 1 on a real TorpedoTube: a capacity change resizes both
    slot lists with `_max_ready`, so K0 never meets a mismatch (no
    slot_heal refusal) and the tube reloads."""
    from engine import host_loop
    from engine.appc import weapon_subsystems as ws
    from engine.core.loop import TICK_DELTA
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 20)
        tube = next(w for w in scene.weapons
                    if isinstance(w, ws.TorpedoTube))
        n = tube.GetMaxReady() + 2
        # The capacity change: `_max_ready`, then both slot lists rebuilt to
        # it (C runtime phase 2 Task 11c: the deleted OwnedMaxReady did the
        # second in its setter; the engine's one writer, SetupProperties,
        # calls the tube's _resize_slots).
        _sm.put(tube, _max_ready=n)
        tube._resize_slots(n)
        row = _h.combat_dump(_row(tube))
        assert len(row["_reload_timers"]) == n
        assert len(row["_reload_advanced_at"]) == n
        assert len(_sm.get(tube, '_reload_timers')) == len(_sm.get(tube, '_reload_advanced_at')) == n
        tube.SetNumReady(0)                 # every slot cooling from now
        _sm.put(tube, _reload_delay=1.0)            # a short reload, for the test
        ships = list(scene.ships)
        ready = tube.GetNumReady()
        import App
        from engine.core import loop as game_loop
        for _ in range(4 * 60):
            App.g_kTimerManager._time += TICK_DELTA
            game_loop._update_ship_subsystems()     # power: the reload rate
            host_loop._advance_weapons(ships, TICK_DELTA)
            if tube.GetNumReady() > ready:
                break
        refusals = nc.counts()["k0_refusals"]
    assert refusals["slot_heal"] == 0, refusals
    assert tube.GetNumReady() > ready


def test_a_kernel_written_target_is_kept_alive():
    """Task 7 ruling (spec §3.3): an owned ref keeps what it names alive. A
    Fire's target is written by the kernel in the row only, so the driver
    keeps it in the weapon's `_target_keep` as a Python write would."""
    with pytest.MonkeyPatch.context() as mp:
        scene = _fight(mp, 0)
        system, foe = _player_phasers_and_foe(scene)
        fired = [b for b in (system.GetWeapon(i)
                             for i in range(system.GetNumWeapons()))
                 if b.Fire(foe, None)]
        assert fired, "no bank could fire at the foe"
        for bank in fired:
            assert _sm.get(bank, '_target') is foe
            assert bank.__dict__.get("_target_keep") is foe


# (test_charge_watcher_assigned_off_main_keeps_its_value left with ruling
# T10-2: it pinned ChargeWatcherField's assignment of a watcher by hand. The
# watcher is made and adopted by the C weapon_init, no SDK setter replaces
# it, and an off-main watcher write is refused first --
# test_weapons_native's test_an_off_main_watcher_write_is_refused_first.)


