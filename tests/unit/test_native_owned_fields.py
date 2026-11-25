"""OwnedField (engine/appc/native_combat.py): a scalar the C++ mirror row
owns. Python reads it back from the row (combat_get_scalar) and keeps no
__dict__ copy while the row lives. Tested on a test-only ShipSubsystem
subclass (only a ShipSubsystem gets a Subsystem row, Stage 3e) holding one
existing Subsystem float field id, made without ShipSubsystem.__init__ so
each test registers it itself."""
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
from tests.helpers.art_ship import ArtShip  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402



class _Owned(ShipSubsystem):
    x = nc.OwnedField(float, key="_charge_accum")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _row(obj):
    return handle_of(obj)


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


def test_forget_rows_hands_owned_values_back():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 3.0
    nc.forget_rows()
    assert handle_of(o) is None
    assert o.__dict__["x"] == 3.0
    assert o.x == 3.0


def test_non_number_write_raises_and_keeps_row_and_value():
    """Stage 3e: refused at the setter (before it the row dropped)."""
    o = _Owned()
    nc.register(o, "Subsystem")
    h = _row(o)
    o.x = 4.0
    with pytest.raises(TypeError):
        o.x = "bad"
    assert _row(o) == h
    assert o.x == 4.0


def test_forget_rows_before_clear_keeps_values():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 5.0
    nc.forget_rows()
    _h.combat_clear()
    assert o.x == 5.0


def test_before_configure_is_a_plain_attribute():
    """Registered before the first configure(): no row yet (Stage 7a D1),
    so the field is a plain attribute."""
    nc._unconfigure()
    o = _Owned()
    nc.register(o, "Subsystem")
    assert handle_of(o) is None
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

class _OwnedLists(ShipSubsystem):
    faces = nc.OwnedFloatList(key="_reload_timers")
    ramp = nc.OwnedRampField(key="_ramp_fraction")

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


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
    nc.forget_rows()
    assert o.__dict__["faces"] == [1.5, 2.5]
    assert type(o.__dict__["faces"]) is list


def test_bad_float_list_write_raises_and_keeps_row_and_value():
    """Stage 3e: refused at the setter (before it the row dropped)."""
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    h = _row(o)
    o.faces = [1.0, 2.0]
    with pytest.raises(TypeError):
        o.faces = ["bad"]
    assert _row(o) == h
    assert list(o.faces) == [1.0, 2.0]


def test_ramp_reads_floats_and_nones_and_hands_back():
    o = _OwnedLists()
    nc.register(o, "Subsystem")
    o.ramp = [0.5, None, 1.0]
    assert "ramp" not in o.__dict__
    assert o.ramp == (0.5, None, 1.0)
    assert _h.combat_get_floats(_row(o), _fl("_ramp_set")) == (1.0, 0.0, 1.0)
    nc.forget_rows()
    assert o.__dict__["ramp"] == [0.5, None, 1.0]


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


class _Ship(ArtShip):
    """A test-only Object referent. A REAL ship (tests/helpers/art_ship.py):
    registering an Object row asks articulation for its leaf, and that asks
    the object's native record -- an object that is no ObjectClass has none
    and is refused (Ruling CPA-17 OD-A2)."""


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _OwnedRefs(ShipSubsystem):
    t = nc.OwnedRef("Object", key="_target")
    parent = nc.OwnedRef("Subsystem", key="_parent_subsystem")
    tl = nc.OwnedRefList("Object", key="_target_list")
    off = nc.OwnedOffset(key="_target_offset")
    slots = nc.OwnedFloatList(key="_reload_timers", resizable=True)
    adv = nc.OwnedFloatList(key="_reload_advanced_at", resizable=True)

    def __init__(self) -> None:     # no self-registration: the tests do it
        pass


def _object():
    s = _Ship()
    if handle_of(s) is None:        # a ship registers itself when live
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
    """Review Focus 2: a referent the mirror cannot name is kept (in
    `<name>_keep` since Stage 7b) and read back as itself; the row holds
    -2."""
    o, plain = _refs(), _Plain()
    fid = nc._fid("_target")
    o.t = plain
    assert o.t is plain
    assert _h.combat_get_ref(_row(o), fid) == -2
    # Stage 7b Task 1 (spec 2026-11-18 §5.1): the keep holds it, never
    # __dict__[name].
    assert "t" not in o.__dict__
    assert o.__dict__["t_keep"] is plain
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
    # A referent with no row (only a test's forget_rows can make one,
    # Stage 3e) is unnameable, and stays.
    s2 = _object()
    o.t = s2
    forget_row(s2)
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
    # (A member made row-less by a test's forget_rows: the wipe parks this
    # row too, and since C runtime phase 2 Task 11 a row's `_target_list`
    # is the weapon record's, parked and re-derived by C under its own side
    # list -- test_weapons_native's
    # test_a_mirror_wipe_keeps_a_weapons_references -- not this stand-in
    # descriptor's `tl_unnamed`.)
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


def test_forget_rows_hands_back_refs_lists_offsets():
    o, s, a = _refs(), _object(), _object()
    b = _Plain()
    o.t = s
    o.parent = None
    o.tl = [a, b]
    o.off = TGPoint3(4.0, 5.0, 6.0)
    o.slots = [1.0, 2.0]
    # An unnameable ref hands back as itself; a ref the kernel rewrote
    # from -2 to a handle hands back as that handle's object.
    o2, plain = _refs(), _Plain()
    o2.t = plain
    o3 = _refs()
    o3.t = plain
    _h.combat_set_ref(_row(o3), nc._fid("_target"), _row(s))
    nc.forget_rows()
    d = o.__dict__
    assert d["t"] is s
    assert d["parent"] is None
    assert type(d["tl"]) is list and len(d["tl"]) == 2
    assert d["tl"][0] is a and d["tl"][1] is b
    assert isinstance(d["off"], TGPoint3) and _xyz(d["off"]) == (4.0, 5.0, 6.0)
    assert d["slots"] == [1.0, 2.0]
    assert [k for k in d if k.startswith("tl") and k != "tl"] == []
    assert o.t is s and o.tl == d["tl"]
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
    from engine.core import ids
    o = _refs()
    s, a = _object(), _object()
    # A real App object is also held by the object-id table: held weakly
    # there (the engine's own hold for objects the SDK drops freely), so
    # the owned ref is the ONLY thing keeping each alive below.
    ids.hold_weakly(s)
    ids.hold_weakly(a)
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
#: C runtime phase 2 Task 11: every kernel-written weapon field is the
#: weapon's native record member but these, still owned descriptors
#: (SetupProperties' `_charge_level` / `_num_ready` until Task 13; the
#: ammo type, which has no record).
STILL_DESCRIPTOR = set()
# (The energy weapon's `_charge_level` and the tube's `_num_ready` left this
# set with C runtime phase 2 Task 11c: SetupProperties writes them into the
# weapon record from C, no descriptor; and the ammo's `_available` with it:
# the ammo type's native record, ammo_native.h.)
_OWNED_WEAPON_NAMES = {n for c, names in OWNED_WEAPON.items() for n in names
                       if (c, n) in STILL_DESCRIPTOR}


def test_weapon_fields_are_owned():
    """Each kernel-written weapon field is an owned descriptor or, since
    Task 11, a member of the weapon's native record with no class
    attribute: the kernels' writes land where the App methods read."""
    import inspect
    from engine.appc import weapon_subsystems as ws
    from tests.helpers import sub_members
    for cls_name, names in OWNED_WEAPON.items():
        cls = getattr(ws, cls_name)
        for n in names:
            if (cls_name, n) in STILL_DESCRIPTOR:
                assert isinstance(inspect.getattr_static(cls, n),
                                  nc.OwnedField), (cls_name, n)
            else:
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
        seen = set()
        for obj in _weapon_objects(scene):
            d = obj.__dict__
            assert handle_of(obj) is not None, type(obj).__name__
            for name, _field in nc._owned_fields_of(type(obj)):
                # No owned name is in __dict__ while the row lives, an
                # unnameable referent's included: it sits in the keep
                # (Stage 7b spec 2026-11-18 §5.1).
                assert name not in d, (type(obj).__name__, name)
                getattr(obj, name)          # reads back from the row
                if name in _OWNED_WEAPON_NAMES:
                    seen.add(name)
            w = d.get("_charge_watcher")
            if w is not None:
                assert not watcher_members.get(w)["has_value"]
    assert seen == _OWNED_WEAPON_NAMES, sorted(_OWNED_WEAPON_NAMES - seen)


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
        assert nc.owned_ref_counts()["ref_list_mismatch"] == 0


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


def test_kernel_clear_of_a_ref_list_releases_its_referents():
    """Review fix: a kernel's clear (K1/K2 StopFiring writes []) leaves the
    side list and the keep naming objects nothing lists any more; the next
    read drops them, so they are not kept alive until a Python write."""
    import gc
    import weakref
    o, a = _refs(), _object()
    plain = _Plain()
    o.tl = [a, plain]
    gone = weakref.ref(plain)
    del plain
    before = nc.owned_ref_counts()["ref_list_mismatch"]
    _h.combat_set_ids(_row(o), nc._fid("_target_list"), [])   # the clear
    assert o.tl == ()
    assert nc.owned_ref_counts()["ref_list_mismatch"] == before
    assert "tl_unnamed" not in o.__dict__ and "tl_keep" not in o.__dict__
    gc.collect()
    assert gone() is None
