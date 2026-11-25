"""Stage 7c Task 2: a ship's 9 control inputs are C++-owned (native App
layer Stage 7c, spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§2 rows 1-9, §4.2-4.4, §6, §8, §10.4; our design).

Pinned here: the 9 fields are the ship's native record's (the last two
owned kinds, the speed setpoint and the turn goal, left with T20 slice
20-M1), no class attribute, and none sits in the instance dict while the
row lives; each field written with a
NON-default value reads it back (the five the recorded AI-walk vectors never
vary: `_target_subsystem`, `_use_target_offset`, `_manual_target_offset`,
`_stationary`, `_alert_level`); SetTarget writes the new `ship_target` row
field and `has_target` together (a registered referent, None, an unnameable
one kept), and ET_TARGET_WAS_CHANGED fires only on a resolved change; the
values the row cannot hold (spec §10.4's dropped `oracle_motion` cases among
them) raise TypeError at the record's raw write and leave the row
unchanged; the engine writers never refuse; the speed and turn-goal views'
shapes; a turn-goal write clears the owns bit; the kept transit; IsStationary
returns an int; forget_rows' park and re-registration round trip; an
off-main write is refused, nothing queued. Boots nothing."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import threading

import pytest

import _dauntless_host as _h

import App
from engine.appc import native_combat as nc
from engine.appc import set_index
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from engine.appc.subsystems import ShipSubsystem
from tests.helpers.rowless import forget_row
from tests.helpers import ship_members

#: Kernel M's two inputs, owned kinds until T20 slice 20-M1 deleted their
#: descriptors (OwnedSpeedSetpoint, OwnedTurnGoal): the ship's native record
#: (row, else parked), read and written by tests by name through
#: tests/helpers/ship_members.py.
KINDS = ("_speed_setpoint", "_turn_goal")
#: The control fields whose App methods are C since C runtime phase 2 Task
#: 13 (ships_native.h): the ship's native record (row, else parked), read
#: and written by tests by name through tests/helpers/ship_members.py
#: (the test-only raw read and write; ruling T13-1).
C_FIELDS = ("_target_subsystem", "_use_target_offset",
            "_manual_target_offset", "_stationary", "_target", "_alert_level")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.drain()
    nc.reset()


class _Plain:
    """A referent the mirror cannot name: it never has a row."""


class _Falsy:
    """An unnameable referent whose truth is False."""

    def __bool__(self):
        return False


def _ship(name="Ship"):
    s = ShipClass()
    s.SetName(name)
    assert handle_of(s) is not None
    return s


def _row(o):
    return handle_of(o)


def _dump(o):
    return _h.combat_dump(_row(o))


def _hex(values):
    return [float(v).hex() for v in values]


def _no_owned_name_in_dict(o):
    assert handle_of(o) is not None
    leaked = (set(KINDS) | set(C_FIELDS)) & set(o.__dict__)
    assert not leaked, sorted(leaked)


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


def _state(o, name):
    return ("ok", repr(ship_members.get(o, name)))


def _refused(o, name, bad):
    """Writing `bad` (the record's raw write, ship_members) raises TypeError
    and changes nothing (the read and the row). The deleted descriptor's
    refusal counter (setter_refusals) is no production path any more: the
    test-only write counts nothing (T20 slice 20-M1)."""
    before = dict(nc.setter_refusals())
    was, row = _state(o, name), _dump(o)
    with pytest.raises(TypeError):
        ship_members.put(o, **{name: bad})
    assert nc.setter_refusals() == before, (name, bad)
    assert _state(o, name) == was, (name, bad)
    assert repr(_dump(o)) == repr(row), (name, bad)


# ── the declarations ──────────────────────────────────────────────────────

def test_the_fields_are_owned_kinds_or_the_native_record():
    for name in KINDS + C_FIELDS:
        # The native record's: no class attribute (T20 slice 20-S deleted
        # the test-only bridge).
        assert name in ship_members.NAMES, name
        assert all(name not in vars(c) for c in ShipClass.__mro__), name


def test_no_owned_name_in_the_dict_while_the_row_lives():
    ship, target = _ship(), _ship("Target")
    sub = ShipSubsystem("Lock")
    ship.SetTarget(target)
    ship.SetTargetSubsystem(sub)
    ship.set_manual_target_offset(TGPoint3(1.0, 2.0, 3.0))
    ship.SetSpeed(2.5, TGPoint3(0.0, 1.0, 0.0), 0)
    ship.TurnTowardLocation(TGPoint3(10.0, 0.0, 0.0))
    ship.SetStationary(1)
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    _no_owned_name_in_dict(ship)
    ship_members.put(ship, _target=_Plain())                 # a -2 referent: kept, not named
    _no_owned_name_in_dict(ship)


# ── each field written with a non-default value reads it back ─────────────

def test_target_subsystem_reads_back_and_is_the_row_ref():
    ship, sub = _ship(), ShipSubsystem("Lock")
    assert ship.GetTargetSubsystem() is None
    ship.SetTargetSubsystem(sub)
    assert ship.GetTargetSubsystem() is sub
    assert _dump(ship)["_target_subsystem"] == _row(sub)
    assert ship.__dict__["_target_subsystem_keep"] is sub  # owned-guard: the keep
    ship.SetTargetSubsystem(None)
    assert ship.GetTargetSubsystem() is None
    assert _dump(ship)["_target_subsystem"] == -1


def test_manual_target_offset_and_its_use_flag_read_back():
    ship = _ship()
    assert ship_members.get(ship, "_use_target_offset") is False
    assert ship_members.get(ship, "_manual_target_offset") is None
    ship.set_manual_target_offset(TGPoint3(1.5, -2.0, 3.25))
    assert ship_members.get(ship, "_use_target_offset") is True
    assert ship.is_using_target_offset() is True
    got = ship.GetTargetOffsetTG()
    assert (got.x, got.y, got.z) == (1.5, -2.0, 3.25)
    m = ship_members.get(ship, "_manual_target_offset")
    assert type(m) is TGPoint3 and (m.x, m.y, m.z) == (1.5, -2.0, 3.25)
    assert ship_members.get(ship, "_manual_target_offset") is not m      # a fresh point per read
    row = _dump(ship)
    assert row["_use_target_offset"] == 1
    assert _hex(row["_manual_target_offset"]) == _hex((1.5, -2.0, 3.25))
    ship.UseTargetOffsetTG(0)
    assert ship_members.get(ship, "_use_target_offset") is False
    assert ship_members.get(ship, "_manual_target_offset") is None
    assert _dump(ship)["_use_target_offset"] == 0


def test_stationary_reads_back_an_int():
    ship = _ship()
    assert ship.IsStationary() == 0 and type(ship.IsStationary()) is int
    ship.SetStationary(True)
    assert ship.IsStationary() == 1 and type(ship.IsStationary()) is int
    ship.SetStationary(5)
    assert ship.IsStationary() == 5 and type(ship.IsStationary()) is int
    assert _dump(ship)["_stationary"] == 5
    assert ship.IsImmobile()


def test_alert_level_reads_back_an_int():
    ship = _ship()
    assert ship.GetAlertLevel() == ShipClass.RED_ALERT
    ship.SetAlertLevel(ShipClass.GREEN_ALERT)
    assert ship.GetAlertLevel() == ShipClass.GREEN_ALERT
    assert type(ship.GetAlertLevel()) is int
    assert _dump(ship)["alert_level"] == ShipClass.GREEN_ALERT
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    assert _dump(ship)["alert_level"] == ShipClass.YELLOW_ALERT


# ── SetTarget: ship_target and has_target in one write (spec §6) ──────────

def test_a_registered_target_writes_ship_target_and_has_target():
    ship, target = _ship(), _ship("Target")
    ship.SetTarget(target)
    row = _dump(ship)
    assert row["ship_target"] == _row(target)
    assert row["has_target"] == 1
    assert ship.GetTarget() is target
    assert ship_members.get(ship, "_target") is target


def test_none_writes_minus_one_and_zero_and_drops_the_keep():
    ship, target = _ship(), _ship("Target")
    ship.SetTarget(target)
    ship.SetTarget(None)
    row = _dump(ship)
    assert row["ship_target"] == -1 and row["has_target"] == 0
    assert ship.GetTarget() is None
    assert "_target_keep" not in ship.__dict__


@pytest.mark.parametrize("cls, truth", [(_Plain, 1), (_Falsy, 0)])
def test_an_unnameable_target_reads_back_as_itself(cls, truth):
    ship = _ship()
    obj = cls()
    ship.SetTarget(obj)
    row = _dump(ship)
    assert row["ship_target"] == -2
    assert row["has_target"] == truth
    assert ship.GetTarget() is obj
    assert ship.__dict__["_target_keep"] is obj
    _no_owned_name_in_dict(ship)


def _record_change(pShip, pEvent):
    _CHANGES.append(pEvent.GetDestination())


_CHANGES = []


@pytest.fixture
def changes():
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)
    del _CHANGES[:]
    yield _CHANGES
    del _CHANGES[:]
    App.g_kEventManager.RemoveAllBroadcastHandlers(funcs=False)


def test_target_was_changed_fires_only_on_a_resolved_change(changes):
    ship, target, plain = _ship(), _ship("Target"), _Plain()
    ship.AddPythonFuncHandlerForInstance(
        App.ET_TARGET_WAS_CHANGED, __name__ + "._record_change")
    ship.SetTarget(target)
    ship.SetTarget(target)          # the same referent: no event
    ship.SetTarget(plain)
    ship.SetTarget(plain)           # the same kept referent: no event
    ship.SetTarget(None)
    ship.SetTarget(None)
    assert changes == [ship, ship, ship]


def test_a_target_change_clears_the_manual_offset():
    ship, target = _ship(), _ship("Target")
    ship.set_manual_target_offset(TGPoint3(1.0, 1.0, 1.0))
    ship.SetTarget(target)
    assert ship_members.get(ship, "_manual_target_offset") is None
    assert ship_members.get(ship, "_use_target_offset") is False


def test_set_target_tells_the_set_index_once_per_change():
    """The C SetTarget writes the set index's targeter key itself (the
    deleted set_index.on_target_changed; checkpoint A sweep A8c-3), once per
    change: a repeat of the same target writes nothing."""
    pset = App.SetClass_Create()
    ship, target = _ship(), _ship("Target")
    pset.AddObjectToSet(ship, "Ship")
    pset.AddObjectToSet(target, "Target")
    tid = target.GetObjID()
    assert set_index.targeted_by_count(pset, target) == 0
    ship.SetTarget(target)
    assert set_index.targeted_by_count(pset, target) == 1
    # A Python write of the key, then the same target again: no write.
    _h.set_index_set_target(ship, -1)
    assert _h.set_index_targeted_by(pset, tid) == 0
    ship.SetTarget(target)
    assert _h.set_index_targeted_by(pset, tid) == 0
    ship.SetTarget(None)
    ship.SetTarget(target)
    assert _h.set_index_targeted_by(pset, tid) == 1


def test_a_target_with_no_truth_value_is_refused():
    """SetTarget takes the referent's truth first: none is TypeError,
    counted under `_target`, nothing written. (The test-only raw write
    raises the truth's own error, nothing written.)"""
    class Bad:
        def __bool__(self):
            raise ValueError("no truth")
    ship, target = _ship(), _ship("Target")
    ship.SetTarget(target)
    before = nc.setter_refusals().get("_target", 0)
    with pytest.raises(TypeError, match="no truth value"):
        ship.SetTarget(Bad())
    assert nc.setter_refusals().get("_target", 0) == before + 1
    assert ship_members.get(ship, "_target") is target
    assert _dump(ship)["ship_target"] == _row(target)
    assert _dump(ship)["has_target"] == 1
    with pytest.raises(ValueError, match="no truth"):
        ship_members.put(ship, _target=Bad())
    assert ship_members.get(ship, "_target") is target
    assert _dump(ship)["ship_target"] == _row(target)
    assert _dump(ship)["has_target"] == 1


# ── refused at the setter, counted (spec §8.2, §10.4) ─────────────────────

_FWD = TGPoint3(0.0, 1.0, 0.0)

#: The speed setpoints the row cannot hold. The first four are spec §10.4's
#: dropped `oracle_motion` cases (`frame_string_0`, `speed_int`, `speed_bool`
#: and `test_a_string_speed_is_refused`'s); before 7c each was `[0]*6` and
#: kernel M refused the row.
_BAD_SPEEDS = [
    (1.0, _FWD, "0"),
    (6, _FWD, 0),
    (True, _FWD, 0),
    ("1.0", _FWD, 0),
    "garbage", 7, (1.0, 2.0), (1.0, (0.0, 1.0, 0.0), 0),
    (1.0, _FWD, "model"), (1.0, _FWD, 0.5), (1.0, _FWD, float("nan")),
    (1.0, _FWD, 2 ** 60 + 1), (1.0, _FWD, None), (1.0, _FWD, 0, 0),
]


@pytest.mark.parametrize("bad", _BAD_SPEEDS, ids=repr)
def test_a_speed_setpoint_the_row_cannot_hold_is_refused(bad):
    ship = _ship()
    ship.SetSpeed(2.0, TGPoint3(0.0, 1.0, 0.0), 1)
    _refused(ship, "_speed_setpoint", bad)


def _int_point():
    p = TGPoint3(1.0, 2.0, 3.0)
    p.x = 1                         # an int component (kernel M reads floats)
    return p


def _bad_goals():
    p = TGPoint3(1.0, 2.0, 3.0)
    return [
        "x", 7, [("loc", "not a point"), None],
        (("loc", p), None),                         # a tuple, not a list
        [("loc", p)], [("loc", p), None, None],     # not two
        [("loc", p), "owned"],                      # slot 1 not None
        [["loc", p], None],                         # the spec not a tuple
        [("aim", p), None], [("loc", p, p), None],
        [("loc", _int_point()), None],
        [("dirs", p, p, p, None), None],            # one secondary
        [("dirs", p, p), None],
        [("dirs", p, (1.0, 2.0, 3.0), None, None), None],
    ]


@pytest.mark.parametrize("i", range(len(_bad_goals())))
def test_a_turn_goal_the_row_cannot_hold_is_refused(i):
    ship = _ship()
    ship.TurnTowardLocation(TGPoint3(10.0, 0.0, 0.0))
    ship_members.put(ship, _turn_goal_owns_setpoint=True)
    _refused(ship, "_turn_goal", _bad_goals()[i])
    assert ship_members.get(ship, "_turn_goal_owns_setpoint") is True     # a refusal clears nothing


@pytest.mark.parametrize("setter, name, bad, err, counted, raw_err", [
    ("SetStationary", "_stationary", "x", ValueError, 0, ValueError),
    ("SetStationary", "_stationary", 2 ** 63, TypeError, 1, OverflowError),
    ("SetAlertLevel", "_alert_level", "x", ValueError, 0, ValueError),
    ("SetAlertLevel", "_alert_level", None, TypeError, 0, TypeError),
])
def test_an_int_field_refuses_what_int_refuses(setter, name, bad, err,
                                               counted, raw_err):
    """The App setter takes int(v): int()'s own error, uncounted; an int
    past the record's int64 is the deleted descriptor's TypeError, counted
    under the field; nothing written either way. (The test-only raw write:
    int()'s error, or OverflowError past int64; nothing written.)"""
    ship = _ship()
    was, row = ship_members.get(ship, name), _dump(ship)
    before = nc.setter_refusals().get(name, 0)
    with pytest.raises(err):
        getattr(ship, setter)(bad)
    assert nc.setter_refusals().get(name, 0) == before + counted
    assert ship_members.get(ship, name) == was
    assert repr(_dump(ship)) == repr(row)
    with pytest.raises(raw_err):
        ship_members.put(ship, **{name: bad})
    assert ship_members.get(ship, name) == was
    assert repr(_dump(ship)) == repr(row)


def test_the_use_flag_holds_any_truth_as_a_bool():
    """UseTargetOffsetTG holds int(v)'s truth, read back as a bool (the
    test-only raw write holds any truth)."""
    ship = _ship()
    ship.UseTargetOffsetTG(2)
    assert ship_members.get(ship, "_use_target_offset") is True
    assert _dump(ship)["_use_target_offset"] == 1
    ship.UseTargetOffsetTG(0)
    assert ship_members.get(ship, "_use_target_offset") is False
    assert _dump(ship)["_use_target_offset"] == 0
    ship_members.put(ship, _use_target_offset=[0])
    assert ship_members.get(ship, "_use_target_offset") is True
    ship_members.put(ship, _use_target_offset="")
    assert ship_members.get(ship, "_use_target_offset") is False


def test_an_offset_whose_components_float_refuses_is_refused():
    """set_manual_target_offset (Manual Aim's write) floats every component
    before it writes: float()'s error, nothing written. (The test-only raw
    write likewise.)"""
    ship = _ship()
    ship.set_manual_target_offset(TGPoint3(1.0, 2.0, 3.0))
    bad = TGPoint3(0.0, 0.0, 0.0)
    bad.x = "not a number"
    row = _dump(ship)
    with pytest.raises(ValueError):
        ship.set_manual_target_offset(bad)
    m = ship_members.get(ship, "_manual_target_offset")
    assert (m.x, m.y, m.z) == (1.0, 2.0, 3.0)
    assert ship_members.get(ship, "_use_target_offset") is True
    assert repr(_dump(ship)) == repr(row)    # nothing written (A4, m17)
    with pytest.raises(ValueError):
        ship_members.put(ship, _manual_target_offset=bad)
    m = ship_members.get(ship, "_manual_target_offset")
    assert (m.x, m.y, m.z) == (1.0, 2.0, 3.0)
    assert repr(_dump(ship)) == repr(row)


def test_the_engine_writers_never_refuse():
    ship = _ship()
    ship.SetSpeed(3, TGPoint3(0, 1, 0), 0)
    ship.SetSpeed(True, TGPoint3(0, 1, 0), 1.0)
    ship.SetSpeed(-1.5, TGPoint3(1, 0, 0), True)
    ship.SetImpulse(0.5, TGPoint3(0, 1, 0), 0)
    ship.CompleteStop()
    ship.TurnTowardLocation(TGPoint3(10, 0, 0))
    ship.TurnDirectionsToDirections(TGPoint3(0, 1, 0), TGPoint3(1, 0, 0))
    ship.TurnDirectionsToDirections(TGPoint3(0, 1, 0), TGPoint3(1, 0, 0),
                                    TGPoint3(0, 0, 1), TGPoint3(0, 0, 1))
    ship.SetTargetAngularVelocityDirect(TGPoint3(0, 0, 1))
    ship.SetStationary(1)
    ship.SetStationary(False)
    ship.SetAlertLevel(1)
    ship.SetAlertLevel(True)
    ship.UseTargetOffsetTG(1)
    ship.set_manual_target_offset(TGPoint3(1, 2, 3))
    assert nc.setter_refusals() == {}


def test_a_str_speed_still_raises_in_set_speed():
    """SetSpeed's own float() raises for a str, as before 7c (spec §8.3):
    a ValueError, never a setter refusal."""
    ship = _ship()
    with pytest.raises(ValueError):
        ship.SetSpeed("fast", TGPoint3(0, 1, 0), 0)
    assert nc.setter_refusals() == {}


# ── the views' shapes (spec §4.2-4.3) ─────────────────────────────────────

def test_the_speed_setpoint_reads_a_fresh_float_point_int():
    ship = _ship()
    assert ship_members.get(ship, "_speed_setpoint") is None
    assert ship.GetSpeedSetpoint() is None
    ship.SetSpeed(2, TGPoint3(0.0, 1.0, 0.0), 1.0)
    sp = ship_members.get(ship, "_speed_setpoint")
    assert type(sp) is tuple and len(sp) == 3
    assert (type(sp[0]), type(sp[1]), type(sp[2])) == (float, TGPoint3, int)
    assert sp[0] == 2.0 and sp[2] == 1
    assert (sp[1].x, sp[1].y, sp[1].z) == (0.0, 1.0, 0.0)
    again = ship_members.get(ship, "_speed_setpoint")
    assert again is not sp and again[1] is not sp[1]
    assert _hex(_dump(ship)["_speed_setpoint"]) == _hex(
        (2.0, 0.0, 1.0, 0.0, 1.0))
    ship_members.put(ship, _speed_setpoint=None)
    assert ship_members.get(ship, "_speed_setpoint") is None
    assert _dump(ship)["_speed_setpoint"] == []


def _points(spec):
    return [(p.x, p.y, p.z) if p is not None else None for p in spec[1:]]


def test_a_loc_goal_reads_a_fresh_spec_and_none():
    ship = _ship()
    assert ship_members.get(ship, "_turn_goal") is None
    ship.TurnTowardLocation(TGPoint3(10.0, -2.0, 0.5))
    goal = ship_members.get(ship, "_turn_goal")
    assert type(goal) is list and len(goal) == 2 and goal[1] is None
    spec = goal[0]
    assert type(spec) is tuple and spec[0] == "loc" and len(spec) == 2
    assert type(spec[1]) is TGPoint3
    assert _points(spec) == [(10.0, -2.0, 0.5)]
    again = ship_members.get(ship, "_turn_goal")
    assert again is not goal and again[0][1] is not spec[1]
    assert _dump(ship)["_turn_goal"] == [1.0, 10.0, -2.0, 0.5]


@pytest.mark.parametrize("secondary", [False, True])
def test_a_dirs_goal_reads_its_spec(secondary):
    ship = _ship()
    pf, pt = TGPoint3(0.0, 1.0, 0.0), TGPoint3(1.0, 0.0, 0.0)
    sf = st = None
    if secondary:
        sf, st = TGPoint3(0.0, 0.0, 1.0), TGPoint3(0.0, 0.0, 1.0)
        written = [("dirs", pf, pt, sf, st), None]
    else:
        written = [("dirs", pf, pt, None, None), None]
    ship_members.put(ship, _turn_goal=written)
    goal = ship_members.get(ship, "_turn_goal")
    assert goal is not written and goal[1] is None
    spec = goal[0]
    assert spec[0] == "dirs" and len(spec) == 5
    assert _points(spec) == _points(written[0])
    assert all(p is None or type(p) is TGPoint3 for p in spec[1:])
    assert spec[1] is not pf


def test_a_turn_goal_write_clears_the_owns_bit():
    ship = _ship()
    for goal in ([("loc", TGPoint3(1.0, 2.0, 3.0)), None], None):
        ship_members.put(ship, _turn_goal_owns_setpoint=True)
        assert _dump(ship)["turn_goal_owns_setpoint"] == 1   # put wrote it
        ship_members.put(ship, _turn_goal=goal)
        assert ship_members.get(ship, "_turn_goal_owns_setpoint") is False
        assert _dump(ship)["turn_goal_owns_setpoint"] == 0


# (The kept transit, OwnedKeptPresence, is gone: the in-system warp flight
# is native since C runtime phase 2 Task 15, its representation pinned by
# tests/unit/test_warp_flight_native.py.)


# ── hand back and re-registration (forget_rows) ───────────────────────────

def test_hand_back_and_re_registration_round_trip():
    ship, target = _ship(), _ship("Target")
    sub = ShipSubsystem("Lock")
    ship.SetTarget(target)
    ship.SetTargetSubsystem(sub)
    ship.SetSpeed(2.5, TGPoint3(0.0, 1.0, 0.0), 1)
    ship.TurnDirectionsToDirections(TGPoint3(0, 1, 0), TGPoint3(1, 0, 0),
                                    TGPoint3(0, 0, 1), TGPoint3(0, 0, 1))
    ship.SetStationary(3)
    ship.SetAlertLevel(ShipClass.GREEN_ALERT)
    ship.set_manual_target_offset(TGPoint3(4.0, 5.0, 6.0))

    def values():
        return (ship_members.get(ship, "_target"), ship_members.get(ship, "_target_subsystem"),
                repr(ship_members.get(ship, "_speed_setpoint")), repr(ship_members.get(ship, "_turn_goal")),
                ship_members.get(ship, "_stationary"),
                ship_members.get(ship, "_alert_level"), repr(ship_members.get(ship, "_manual_target_offset")),
                ship_members.get(ship, "_use_target_offset"))
    before = values()
    forget_row(ship)
    d = ship.__dict__
    assert handle_of(ship) is None
    # The fields park with the record (Task 13 fix round 1; the two motion
    # inputs since T20 slice 20-M1, objects_native.cc copy_family): nothing
    # in the dict but the keeps.
    for name in KINDS + C_FIELDS:
        assert name not in d, name
    for keep in ("_target_keep", "_target_subsystem_keep"):
        assert keep in d, keep
    assert values() == before
    nc.register(ship, "Object")
    _no_owned_name_in_dict(ship)
    assert values() == before
    row = _dump(ship)
    assert row["ship_target"] == _row(target) and row["has_target"] == 1
    assert row["_stationary"] == 3 and row["alert_level"] == 0


def test_an_unnameable_target_round_trips():
    ship, plain = _ship(), _Falsy()
    ship.SetTarget(plain)
    forget_row(ship)
    assert ship.GetTarget() is plain              # the parked record's keep
    nc.register(ship, "Object")
    assert ship.GetTarget() is plain
    assert _dump(ship)["ship_target"] == -2
    assert _dump(ship)["has_target"] == 0
    _no_owned_name_in_dict(ship)


# ── off the main thread: refused, nothing queued ──────────────────────────

@pytest.mark.parametrize("name,value", [
    ("_speed_setpoint", (2.0, TGPoint3(0.0, 1.0, 0.0), 0)),
    ("_turn_goal", [("loc", TGPoint3(1.0, 2.0, 3.0)), None]),
    ("_target", "TARGET"),
])
def test_an_off_main_write_refuses_and_queues_nothing(name, value):
    """The record's fields refuse off the main thread, nothing queued (Task
    13; the two motion inputs since T20 slice 20-M1, whose deleted
    descriptors queued the write: Ruling T20-3 refuses every off-main write
    but the F-5 queues)."""
    ship, target = _ship(), _ship("Target")
    if value == "TARGET":
        value = target
    err = []
    t = threading.Thread(target=lambda: err.append(
        pytest.raises(RuntimeError, ship_members.put, ship, **{name: value})))
    t.start()
    t.join()
    assert len(err) == 1 and "main thread only" in str(err[0].value)
    nc.drain()
    assert ship_members.get(ship, name) is None
    if name == "_target":
        assert _dump(ship)["has_target"] == 0
    _no_owned_name_in_dict(ship)


