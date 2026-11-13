"""OwnedField (engine/appc/native_combat.py): a scalar the C++ mirror row
owns. Python reads it back from the row (combat_get_scalar) and keeps no
__dict__ copy while the row lives. Tested on a test-only Subsystem-kind class
holding one existing Subsystem float field id."""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402



class _Owned:
    x = nc.OwnedField(float, key="_charge_accum")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _row(obj):
    return obj.__dict__["_nslot"]


def _fc():
    return nc._fid("_charge_accum"), nc._push_code("PUSH_FLOAT")


def test_owned_scalar_reads_the_row_not_the_dict():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 2.5
    assert "x" not in o.__dict__
    assert o.x == 2.5
    fid, code = _fc()
    _h.combat_push_scalar(_row(o), fid, code, 7.0)
    assert o.x == 7.0


def test_value_set_before_registration_survives_it():
    o = _Owned()
    o.x = 1.25
    assert o.__dict__["x"] == 1.25
    nc.register(o, "Subsystem")
    assert "x" not in o.__dict__
    assert o.x == 1.25


def test_drop_hands_owned_values_back():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 3.0
    nc._drop(o)
    assert "_nslot" not in o.__dict__
    assert o.__dict__["x"] == 3.0
    assert o.x == 3.0


def test_non_number_write_drops_and_keeps_last_value():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 4.0
    o.x = "bad"
    assert "_nslot" not in o.__dict__
    assert o.x == 4.0


def test_forget_rows_before_clear_keeps_values():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 5.0
    nc.forget_rows()
    _h.combat_clear()
    assert o.x == 5.0


def test_mirror_disabled_is_a_plain_attribute(monkeypatch):
    o = _Owned()
    nc.register(o, "Subsystem")
    monkeypatch.setattr(nc, "_enabled", False)
    o.x = 6.0
    assert o.__dict__["x"] == 6.0
    assert o.x == 6.0


def test_get_scalar_raises_on_a_stale_handle():
    o = _Owned()
    nc.register(o, "Subsystem")
    h = _row(o)
    fid, code = _fc()
    _h.combat_clear()
    with pytest.raises(ValueError):
        _h.combat_get_scalar(h, fid, code)


def test_get_scalar_is_a_required_binding():
    """A .so older than the module must fail configure(), not the first read."""
    assert "combat_get_scalar" in nc._REQUIRED_BINDINGS


# ── Task 2: owned lists, sets and watcher values ──────────────────────────

class _OwnedLists:
    faces = nc.OwnedFloatList(key="_reload_timers")
    ramp = nc.OwnedRampField(key="_ramp_fraction")
    seen = nc.OwnedNotifiedSet(key="_cannot_complete_notified")


def _fl(key):
    return nc._fid(key)


def test_owned_float_list_reads_a_tuple():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0, 3.0]
    assert isinstance(o.faces, tuple)
    assert o.faces == (1.0, 2.0, 3.0)
    assert "faces" not in o.__dict__


def test_in_place_list_write_raises():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0]
    with pytest.raises(TypeError):
        o.faces[0] = 1.0


def test_set_at_pushes_one_index():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0, 3.0, 4.0]
    type(o).faces.set_at(o, 2, 9.0)
    assert o.faces == (1.0, 2.0, 9.0, 4.0)


def test_set_at_negative_index_writes_from_the_end():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0, 3.0, 4.0]
    type(o).faces.set_at(o, -1, 9.0)
    assert o.faces == (1.0, 2.0, 3.0, 9.0)


def test_set_at_without_a_row_edits_the_plain_list():
    o = _OwnedLists()
    o.faces = [1.0, 2.0, 3.0]
    type(o).faces.set_at(o, 1, 8.0)
    assert o.faces == [1.0, 8.0, 3.0]


def test_float_list_set_before_registration_moves_into_the_row():
    o = _OwnedLists()
    o.faces = [5.0, 6.0]
    nc.register(o, "Subsystem")
    assert "faces" not in o.__dict__
    assert o.faces == (5.0, 6.0)


def test_float_list_hands_back_as_a_list():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.5, 2.5]
    nc._drop(o)
    assert o.__dict__["faces"] == [1.5, 2.5]
    assert type(o.__dict__["faces"]) is list


def test_bad_float_list_write_drops_and_keeps_last_value():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.faces = [1.0, 2.0]
    o.faces = ["bad"]
    assert "_nslot" not in o.__dict__
    assert list(o.faces) == [1.0, 2.0]


def test_ramp_reads_floats_and_nones_and_hands_back():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.ramp = [0.5, None, 1.0]
    assert "ramp" not in o.__dict__
    assert o.ramp == (0.5, None, 1.0)
    assert _h.combat_get_floats(_row(o), _fl("_ramp_set")) == (1.0, 0.0, 1.0)
    nc._drop(o)
    assert o.__dict__["ramp"] == [0.5, None, 1.0]


def test_notified_set_reads_a_frozenset():
    a, b, c = _OwnedLists(), _OwnedLists(), _OwnedLists()
    for x in (a, b, c):
        nc.register(x, "Subsystem")
    a.seen = {_row(b), _row(c)}
    assert isinstance(a.seen, frozenset)
    assert a.seen == frozenset({_row(b), _row(c)})
    assert "seen" not in a.__dict__
    nc._drop(a)
    assert a.__dict__["seen"] == {_row(b), _row(c)}


def test_new_bindings_are_required():
    for name in ("combat_get_floats", "combat_push_float_at",
                 "combat_get_ids"):
        assert name in nc._REQUIRED_BINDINGS


def test_get_floats_and_push_float_at_bindings():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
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
    if "_nslot" not in s.__dict__:
        nc.register(s, "Subsystem")
    return s


def test_adopted_watcher_value_reads_owner_row():
    s = _shield()
    w = s.GetShieldWatcher(1)
    assert w._watch_owner is s
    assert "_value" not in w.__dict__
    _h.combat_push_float_at(_row(s), _fl("shield_watch_values"), 1, 0.375)
    assert w.GetWatchedVariable() == 0.375


def test_adopted_watcher_write_goes_to_the_owner_row():
    s = _shield()
    w = s.GetShieldWatcher(2)
    w._update(0.25)
    assert "_value" not in w.__dict__
    assert _h.combat_get_floats(
        _row(s), _fl("shield_watch_values"))[2] == 0.25
    assert w.GetWatchedVariable() == 0.25


def test_adopted_watcher_value_handed_back_on_drop():
    s = _shield()
    w = s.GetShieldWatcher(3)
    _h.combat_push_float_at(_row(s), _fl("shield_watch_values"), 3, 0.5)
    nc._drop(s)
    assert w.__dict__["_value"] == 0.5
    assert w.GetWatchedVariable() == 0.5


def test_released_watcher_keeps_its_value():
    s = _shield()
    w = s.GetShieldWatcher(0)
    _h.combat_push_float_at(_row(s), _fl("shield_watch_values"), 0, 0.125)
    s._shield_watchers = [w] + [type(w)() for _ in range(6)]
    w2 = s.GetShieldWatcher(4)
    s._shield_watchers = [type(w)() for _ in range(7)]
    assert w2._watch_owner is not s
    assert w.GetWatchedVariable() == 0.125


def test_unadopted_watcher_keeps_its_own_value():
    from engine.appc.float_range_watcher import FloatRangeWatcher
    w = FloatRangeWatcher()
    w._update(0.3)
    assert w.GetWatchedVariable() == 0.3
    assert w.__dict__["_value"] == 0.3


def test_watcher_shared_by_two_owners_reads_the_first():
    s1, s2 = _shield(), _shield()
    shared = s1.GetShieldWatcher(0)
    s2._shield_watchers = [shared] + [type(shared)() for _ in range(6)]
    assert shared._watch_owner is s1
    ok2 = _h.combat_get_scalar(_row(s2), _fl("shield_watch_ok"),
                               nc._push_code("PUSH_INT"))
    assert ok2 == 0
    ok1 = _h.combat_get_scalar(_row(s1), _fl("shield_watch_ok"),
                               nc._push_code("PUSH_INT"))
    assert ok1 == 1
    _h.combat_push_float_at(_row(s1), _fl("shield_watch_values"), 0, 0.75)
    assert shared.GetWatchedVariable() == 0.75


def test_power_battery_watcher_reads_owner_row():
    from engine.appc.subsystems import PowerSubsystem
    p = PowerSubsystem("Warp Core")
    if "_nslot" not in p.__dict__:
        nc.register(p, "Subsystem")
    w = p._backup_battery_watcher
    assert w._watch_owner is p and w._watch_index == 1
    assert "_value" not in w.__dict__
    _h.combat_push_float_at(_row(p), _fl("power_watch_values"), 1, 0.625)
    assert w.GetWatchedVariable() == 0.625


def test_ramp_reads_a_tuple_and_in_place_write_raises():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.ramp = [0.5, None, 1.0]
    assert isinstance(o.ramp, tuple)
    assert o.ramp == (0.5, None, 1.0)
    with pytest.raises(TypeError):
        o.ramp[0] = 0.1


def test_ramp_set_at_pushes_one_index_value_and_none():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.ramp = [0.5, None, 1.0]
    type(o).ramp.set_at(o, 1, 0.25)
    assert o.ramp == (0.5, 0.25, 1.0)
    type(o).ramp.set_at(o, 0, None)
    assert o.ramp == (None, 0.25, 1.0)


# ── The stage's fields (Task 3): owned by C++, no copy-back ─────────────────
# The spec list (2026-11-13-native-app-stage3a-power-shields-design.md §3.1),
# verbatim; the watchers' values are FloatRangeWatcher._value (Task 2).
OWNED = {
    "PoweredSubsystem": ["_power_wanted", "_power_received", "_efficiency",
                         "_power_factor"],
    "ShieldSubsystem": ["_current_shields", "_ramp_fraction",
                        "_charge_accum"],
    "PowerSubsystem": ["_available_power", "_main_battery_power",
                       "_backup_battery_power", "_main_conduit_current",
                       "_backup_conduit_current", "_interval_elapsed",
                       "_power_dispensed", "_power_wanted_total",
                       "_breach_fired"],
    "CloakingSubsystem": ["_cloak_state", "_transition_elapsed",
                          "_backup_reserve"],
    "RepairSubsystem": ["_cannot_complete_notified"],
}
_OWNED_NAMES = {n for names in OWNED.values() for n in names}
_STAGE_WATCHERS = ("_main_battery_watcher", "_backup_battery_watcher")


def test_stage_fields_are_owned():
    from engine.appc import subsystems as S
    for cls_name, names in OWNED.items():
        cls = getattr(S, cls_name)
        for n in names:
            assert isinstance(cls.__dict__.get(n), nc.OwnedField), (
                cls_name, n)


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
                assert "_nslot" in d
                assert not (_OWNED_NAMES & set(d)), (
                    type(sub).__name__, sorted(_OWNED_NAMES & set(d)))
                for n in _OWNED_NAMES:
                    if hasattr(type(sub), n):
                        getattr(sub, n)     # reads back from the row
                        seen.add(n)
                watchers = list(d.get("_shield_watchers") or ())
                watchers += [d[n] for n in _STAGE_WATCHERS if n in d]
                for w in watchers:
                    assert "_value" not in w.__dict__, type(sub).__name__
    # combat_stress has no cloak: every other owned name was read back.
    assert seen >= _OWNED_NAMES - {"_cloak_state", "_transition_elapsed",
                                   "_backup_reserve"}, sorted(seen)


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


class _Ship:
    """A test-only Object referent: an Object row needs only GetObjID."""

    def GetObjID(self):
        return 1


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _OwnedRefs:
    t = nc.OwnedRef("Object", key="_target")
    parent = nc.OwnedRef("Subsystem", key="_parent_subsystem")
    tl = nc.OwnedRefList("Object", key="_target_list")
    off = nc.OwnedOffset(key="_target_offset")
    slots = nc.OwnedFloatList(key="_reload_timers", resizable=True)
    adv = nc.OwnedFloatList(key="_reload_advanced_at", resizable=True)


def _object():
    s = _Ship()
    nc.register(s, "Object")
    return s


def _refs():
    o = _OwnedRefs()
    nc.register(o, "Subsystem")
    return o


def _xyz(p):
    return (p.x, p.y, p.z)


def test_owned_ref_reads_the_registry_object():
    o, s, s2 = _refs(), _object(), _object()
    fid = nc._fid("_target")
    o.t = s
    assert o.t is s
    assert "t" not in o.__dict__
    assert _h.combat_get_ref(_row(o), fid) == _row(s)
    _h.combat_set_ref(_row(o), fid, _row(s2))       # a C++ write
    assert o.t is s2
    o.t = None
    assert o.t is None
    assert _h.combat_get_ref(_row(o), fid) == -1
    p = _refs()
    o.parent = p
    assert o.parent is p
    assert _h.combat_get_ref(_row(o), nc._fid("_parent_subsystem")) == _row(p)


def test_unnameable_ref_survives_in_dict():
    """Review Focus 2: a referent the mirror cannot name is kept in
    __dict__ and read back as itself; the row holds -2."""
    o, plain = _refs(), _Plain()
    fid = nc._fid("_target")
    o.t = plain
    assert o.t is plain
    assert _h.combat_get_ref(_row(o), fid) == -2
    assert o.__dict__["t"] is plain     # owned-guard: the descriptor's copy
    s = _object()
    o.t = s                              # nameable again: no dict copy
    assert o.t is s
    assert "t" not in o.__dict__
    sub = _refs()                        # a row of the wrong kind
    o.t = sub
    assert o.t is sub
    assert _h.combat_get_ref(_row(o), fid) == -2
    # Set before the row existed: registration keeps it.
    o2 = _OwnedRefs()
    o2.t = plain
    nc.register(o2, "Subsystem")
    assert o2.t is plain
    assert _h.combat_get_ref(_row(o2), fid) == -2
    # A referent whose row is dropped becomes unnameable, and stays.
    s2 = _object()
    o.t = s2
    nc._drop(s2)
    assert o.t is s2
    assert _h.combat_get_ref(_row(o), fid) == -2


def test_owned_ref_list_reads_a_tuple_of_objects():
    o, a, c = _refs(), _object(), _object()
    b = _Plain()
    fid = nc._fid("_target_list")
    o.tl = [a, b, c]
    got = o.tl
    assert isinstance(got, tuple)
    assert len(got) == 3 and got[0] is a and got[1] is b and got[2] is c
    assert _h.combat_get_ids(_row(o), fid) == (_row(a), -2, _row(c))
    assert "tl" not in o.__dict__
    # A C++ write that removes a named member keeps the order.
    _h.combat_set_ids(_row(o), fid, [-2, _row(c)])
    got = o.tl
    assert len(got) == 2 and got[0] is b and got[1] is c
    # A member whose row is dropped keeps its place, now -2.
    o.tl = [a, b, c]
    nc._drop(a)
    got = o.tl
    assert len(got) == 3 and got[0] is a and got[1] is b and got[2] is c
    assert _h.combat_get_ids(_row(o), fid) == (-2, -2, _row(c))
    o.tl = []
    assert o.tl == ()


def test_owned_offset_reads_a_fresh_point():
    o = _refs()
    fid = nc._fid("_target_offset")
    p = TGPoint3(1.0, 2.0, 3.0)
    o.off = p
    a, b = o.off, o.off
    assert isinstance(a, TGPoint3)
    assert _xyz(a) == _xyz(b) == (1.0, 2.0, 3.0)
    assert a is not b and a is not p
    a.x = 9.0                            # a fresh copy: the row is unchanged
    assert o.off.x == 1.0
    assert "off" not in o.__dict__
    assert _h.combat_get_offset(_row(o), fid) == (1.0, 2.0, 3.0)
    o.off = None
    assert o.off is None
    assert _h.combat_get_offset(_row(o), fid) is None
    o.off = (1.0, 2.0, 3.0)              # not a TGPoint3: unset (OFFSET)
    assert o.off is None


def test_resizable_list_resizes_the_row():
    """Review Focus 1: a tube's capacity changes 3 -> 5 slots; the row's
    lists, which the kernel reads, are 5 long."""
    o = _refs()
    o.slots = [-1.0] * 3
    o.adv = [0.0] * 3
    o.slots = [-1.0] * 5
    o.adv = [0.0] * 5
    row = _h.combat_dump(_row(o))
    assert len(row["_reload_timers"]) == 5
    assert len(row["_reload_advanced_at"]) == 5
    assert o.slots == (-1.0,) * 5
    # resize keeps the values it can and fills the rest.
    type(o).slots.set_at(o, 0, 2.5)
    type(o).slots.resize(o, 6, -1.0)
    assert o.slots == (2.5, -1.0, -1.0, -1.0, -1.0, -1.0)
    type(o).slots.resize(o, 2, -1.0)
    assert o.slots == (2.5, -1.0)
    assert len(_h.combat_dump(_row(o))["_reload_timers"]) == 2
    # With no row it resizes the plain list.
    bare = _OwnedRefs()
    bare.slots = [1.0]
    type(bare).slots.resize(bare, 3, 0.0)
    assert bare.slots == [1.0, 0.0, 0.0]
    # A fixed-shape list (shield faces) has no resize.
    with pytest.raises(TypeError):
        _OwnedLists.faces.resize(_OwnedLists(), 2, 0.0)


def test_drop_hands_back_refs_lists_offsets():
    o, s, a = _refs(), _object(), _object()
    b = _Plain()
    o.t = s
    o.parent = None
    o.tl = [a, b]
    o.off = TGPoint3(4.0, 5.0, 6.0)
    o.slots = [1.0, 2.0]
    nc._drop(o)
    d = o.__dict__
    assert d["t"] is s
    assert d["parent"] is None
    assert type(d["tl"]) is list and len(d["tl"]) == 2
    assert d["tl"][0] is a and d["tl"][1] is b
    assert isinstance(d["off"], TGPoint3) and _xyz(d["off"]) == (4.0, 5.0, 6.0)
    assert d["slots"] == [1.0, 2.0]
    assert [k for k in d if k.startswith("tl") and k != "tl"] == []
    assert o.t is s and o.tl == d["tl"]
    # An unnameable ref hands back as itself; a ref the kernel rewrote
    # from -2 to a handle hands back as that handle's object.
    o2, plain = _refs(), _Plain()
    o2.t = plain
    o3 = _refs()
    o3.t = plain
    _h.combat_set_ref(_row(o3), nc._fid("_target"), _row(s))
    nc._drop(o2)
    nc._drop(o3)
    assert o2.__dict__["t"] is plain
    assert o3.__dict__["t"] is s


def test_forget_rows_before_clear_keeps_refs():
    o, s = _refs(), _object()
    plain = _Plain()
    o.t = s
    o.tl = [s, plain]
    o.off = TGPoint3(7.0, 8.0, 9.0)
    nc.forget_rows()
    _h.combat_clear()
    assert o.t is s
    assert len(o.tl) == 2 and o.tl[0] is s and o.tl[1] is plain
    assert _xyz(o.off) == (7.0, 8.0, 9.0)


def test_ref_and_offset_read_bindings_are_required():
    for name in ("combat_get_ref", "combat_get_offset"):
        assert name in nc._REQUIRED_BINDINGS


# ── Task 7 fix round 1 ─────────────────────────────────────────────────────

def test_owned_refs_keep_their_referents_alive():
    """Controller ruling (SDK-forced, spec §3.3): an owned ref keeps the
    object it was given alive, as the __dict__ copy did before 3b. The
    target's only other reference goes and a collection runs: GetTarget
    and the target list still read the same objects."""
    import gc
    import weakref
    o = _refs()
    s, a = _object(), _object()
    ws, wa = weakref.ref(s), weakref.ref(a)
    o.t = s
    o.tl = [a]
    del s, a
    gc.collect()
    assert ws() is not None and wa() is not None
    assert o.t is ws()
    assert len(o.tl) == 1 and o.tl[0] is wa()
    o.t = None                      # the next write lets it go
    o.tl = []
    gc.collect()
    assert ws() is None and wa() is None


def test_ref_list_side_list_mismatch_is_counted_not_misassigned():
    o, a = _refs(), _object()
    b, c = _Plain(), _Plain()
    fid = nc._fid("_target_list")
    o.tl = [b, a, c]
    before = nc.owned_ref_counts()["ref_list_mismatch"]
    # A C++ write that removes a -2 entry: the side list no longer matches.
    _h.combat_set_ids(_row(o), fid, [_row(a), -2])
    got = o.tl
    assert len(got) == 1 and got[0] is a    # no -2 member is guessed
    assert nc.owned_ref_counts()["ref_list_mismatch"] == before + 1


def test_none_member_round_trips_in_a_ref_list():
    o, a = _refs(), _object()
    o.tl = [a, None]
    got = o.tl
    assert len(got) == 2 and got[0] is a and got[1] is None


def test_mirror_off_ref_write_survives_hand_back(monkeypatch):
    o, s, s2 = _refs(), _object(), _object()
    o.t = s
    monkeypatch.setattr(nc, "_enabled", False)
    o.t = s2                        # mirror off: a plain __dict__ store
    nc._drop(o)
    assert o.__dict__["t"] is s2
