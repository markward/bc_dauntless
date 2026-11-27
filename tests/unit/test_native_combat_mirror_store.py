"""The native combat mirror store's Python surface (native/src/combat/mirror.cc).

Rows are registered and written from Python, read back with combat_dump, and
a stale handle is a ValueError.
"""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

_KINDS = _h.combat_kinds() if _h is not None and hasattr(
    _h, "combat_kinds") else {}
OBJECT = _KINDS.get("Object")
SUBSYSTEM = _KINDS.get("Subsystem")
PROPERTY = _KINDS.get("Property")
SET = _KINDS.get("Set")
PROFILE = _KINDS.get("Profile")


@pytest.fixture(autouse=True)
def _clean():
    _h.combat_clear()
    yield
    _h.combat_clear()


def test_kinds_name_every_row_kind():
    kinds = _h.combat_kinds()
    # Torpedo and Chunk are named with no table yet (C runtime phase 2
    # Task 5; their tracks give them one).
    assert sorted(kinds) == ["AiNode", "Ammo", "Chunk", "Condition", "Object",
                             "Profile", "Property", "Set", "Subsystem",
                             "Torpedo"]
    assert sorted(kinds.values()) == list(range(len(kinds)))


# (T20 slice 20-G5b retired the generic field-id cases here with the
# bindings they tested -- combat_field_names / combat_set_f / _i / _ref /
# _fv / _ids / combat_set_spheres / combat_set_profile_rows: no binding
# takes a field id any more (tests/unit/test_p2_exit.py clause 2). Each
# member's write and read back is its family's: test_objects_native.py
# (the Object members, their epoch bump: test_a_member_write_bumps_the_
# epoch_once), test_subsystems_native.py / test_record_member_reads.py
# (the Subsystem members, the id lists), test_native_combat_world.py (the
# Profile rows and full_concealment the engine pushes, read back by
# combat_dump). The wrong-kind write's refusal is unreachable: no writer
# takes a field of another kind.)

def test_dump_reads_a_registered_row():
    o = _h.combat_register(OBJECT, 3, 4, 99)
    s = _h.combat_register(SUBSYSTEM)
    st = _h.combat_register(SET)
    d = _h.combat_dump(o)
    assert d["obj_id"] == 99 and d["xform_index"] == 3 and d["xform_gen"] == 4
    assert d["_sensor_subsystem"] == -1 and d["_cloaking_subsystem"] == -1
    assert d["_fbm"] is None
    assert d["spheres"] == []
    sd = _h.combat_dump(s)
    assert sd["_known_objects"] == [] and sd["_probe_ids"] == []
    assert _h.combat_dump(st)["ships"] == []
    assert _h.combat_find_by_obj_id(99) == o
    pd = _h.combat_dump(_h.combat_register(PROFILE))
    assert pd["rows"] == []


def test_epoch_rises():
    e = _h.combat_epoch()
    _h.combat_register(SUBSYSTEM)
    assert _h.combat_epoch() > e


def test_unregister_then_stale_handle_raises_value_error():
    s = _h.combat_register(SUBSYSTEM)
    _h.combat_unregister(s)
    with pytest.raises(ValueError):
        _h.combat_dump(s)
    assert _h.combat_find_by_obj_id(12345) == -1


def test_detect_bindings_answer_from_rows():
    """The detection kernel's bindings (sensor_detect.h): their keyword
    defaults, the latch and caches they own, and ValueError as "ask the
    Python" (a -2 ref the query reaches, a row with no transform). The
    native-vs-Python answers are compared in Task 6/7."""
    # The globals the answers below rest on, as the engine pushes them (the
    # dial defaults; the deleted combat_set_globals stored the same values).
    from engine.appc import native_combat as nc
    nc.reset()
    nc.configure({})
    g = _h.combat_dump_globals()
    assert (g["sensorless_range_gu"], g["occ_enabled"],
            g["enhanced_sensor_contest"], g["CONCEAL_K"], g["LOCK_BREAK_T"],
            g["HYSTERESIS"]) == (2000.0, 1, 1, 0.9, 0.28, 0.08)
    o = _h.combat_register(OBJECT, -1, -1, 1)
    t = _h.combat_register(OBJECT, -1, -1, 2)
    assert _h.sensor_kernel_effective_sensor_range(o) == 2000.0
    assert _h.sensor_kernel_concealment_at(o, 1.0) == 0.0       # in no set
    assert _h.sensor_kernel_is_hidden_by_cloak(t) is False
    assert _h.sensor_kernel_jammed(o, t) is False
    assert _h.sensor_kernel_occ_blocked(o, t, 1.0) is False
    # A caller-supplied squared distance means no position is read.
    assert _h.sensor_kernel_can_detect(o, t, 1.0, False, dist_sq=1.0,
                                apply_concealment=False) is True
    assert _h.sensor_kernel_can_detect(o, t, 1.0, False, dist_sq=4.0e6 + 1.0,
                                apply_concealment=False) is False
    # The lock-break latch is native-owned.
    assert _h.sensor_kernel_can_detect(o, t, 1.0, False, concealment=0.5) is False
    assert _h.sensor_kernel_latched(o, t) is True
    _h.sensor_kernel_latch_reset()
    assert _h.sensor_kernel_latched(o, t) is False
    _h.sensor_kernel_occ_begin_tick(2.0)
    _h.sensor_kernel_occ_reset()
    _h.combat_memo_clear()
    # Positions come from the TransformStore: none here, so Python answers.
    with pytest.raises(ValueError):
        _h.sensor_kernel_in_reach(o, t)


def test_an_unrepresentable_sensor_ref_is_never_read_as_none():
    """A ship whose sensor slot names a subsystem the mirror cannot name
    (-2: the subsystem is row-less, via forget_rows) is refused, never read
    as no sensor (re-anchored on a real ship by T20 slice 20-G5b; the raw
    row writes it used went with the generic bindings)."""
    from engine.appc import native_combat as nc
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import SensorSubsystem
    from tests.helpers import ship_members
    from tests.helpers.rowless import forget_row
    nc.reset()
    nc.configure({})
    ship = ShipClass()
    ship.SetName("Sensed")
    sensor = SensorSubsystem("Sensors")
    forget_row(sensor)
    ship_members.put(ship, _sensor_subsystem=sensor)
    h = _h.handle_of(ship)
    assert _h.combat_dump(h)["_sensor_subsystem"] == -2
    t = _h.combat_register(OBJECT, -1, -1, 2)
    with pytest.raises(ValueError):
        _h.sensor_kernel_effective_sensor_range(h)
    with pytest.raises(ValueError):
        _h.sensor_kernel_can_detect(h, t, 1.0, True)
