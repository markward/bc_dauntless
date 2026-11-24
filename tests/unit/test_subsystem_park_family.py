"""A subsystem's parked record keeps every field its row holds
(checkpoint A sweep A5a, R-t9-4).

subsystems_native.cc `copy_family` is a hand-kept list of the row's fields
(the kind records are copied whole). `park` copies the row into the parked
record when the row goes (a reset's forget_rows / combat_clear), `unpark`
copies it back into the next row. This walks EVERY Subsystem field id the
mirror names (combat_field_names), writes each a value it does not hold,
round-trips the row, and compares: a field added to the row but not to
copy_family comes back at its default and fails here, unless it is one of
the named re-derived fields below.

The field-id walk writes numbers and float lists only. The record's
REFERENCES and its other lists (the parent ship and subsystem, the
property, the children, a bay's queue, a sensor's probe ids and known
objects, a weapon's targets, offsets, slot table and reload timers) are
walked by the second test, through the record's member read
(``subsystem_members``): each is written a referent or a value it does not
hold, the row round-trips, and every member must read the same after.
"""
import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import subsystems as ss
from engine.appc import weapon_subsystems as ws
from engine.appc.math import TGPoint3
from engine.appc.ships import ShipClass
from tests.helpers import sub_members as _sm

#: One class per subsystem kind and weapon part.
CLASSES = (ss.HullSubsystem, ss.ShieldSubsystem, ss.PowerSubsystem,
           ss.SensorSubsystem, ss.ImpulseEngineSubsystem,
           ss.WarpEngineSubsystem, ss.RepairSubsystem, ss.CloakingSubsystem,
           ws.PhaserBank, ws.PulseWeapon, ws.TractorBeam, ws.TorpedoTube,
           ws.TorpedoSystem, ws.PhaserSystem, ws.TractorBeamSystem)

#: Not the parked record's to keep: each is written again when the row is
#: registered, from the class or the instance, never copied. A NEW field
#: that is re-written at registration must be added here with its reason;
#: any other new row field belongs in copy_family.
REDERIVED = {
    # Class facts (native_combat's registration flags).
    "dmg_class": "the damage rules' class flag",
    "is_repair_bay": "a class flag",
    "is_warping_stock": "a class flag (the stock IsWarping)",
    "power_kind": "the power rules' class flag",
    "warp_in_kind": "a class flag",
    "weapon_kind": "the weapon class tag",
    # A pulse cannon's projectile module (ruling P6): push_pulse_params
    # re-reads it at registration.
    "launch_speed": "push_pulse_params at registration",
    "lifetime": "push_pulse_params at registration",
    "module_ok": "push_pulse_params at registration",
}

#: The row-only entries combat_dump adds (no Field id).
_NOT_FIELDS = {"part_slot", "part_gen"}


def _fid(names, key):
    if key == "_radius":
        return names["Subsystem._radius"]
    return names[key]


def _other(cur, i):
    """A value of `cur`'s shape that `cur` is not, and the writer for it."""
    if isinstance(cur, int):
        return (0 if cur else 1), _h.combat_set_i
    if isinstance(cur, float):
        return cur + 1000.25 + i, _h.combat_set_f
    if isinstance(cur, tuple):
        return [c + 10.5 + i for c in cur], _h.combat_set_fv
    if isinstance(cur, list) and all(isinstance(c, float) for c in cur):
        return [c + 20.5 + i for c in cur] or [20.5 + i], _h.combat_set_floats
    return None, None          # a reference or a reference list: re-derived


def _write_every_field(h):
    """Every Subsystem field this row takes a write of, written; the
    written names. A reference, a read-only field or one of another kind's
    record refuses the write and is skipped."""
    names = _h.combat_field_names()
    written = []
    for i, (key, cur) in enumerate(sorted(_h.combat_dump(h).items())):
        if key in _NOT_FIELDS:
            continue
        value, writer = _other(cur, i)
        if writer is None:
            continue
        try:
            writer(h, _fid(names, key), value)
        except (ValueError, TypeError, IndexError):
            continue
        if _h.combat_dump(h)[key] != cur:
            written.append(key)
    return written


@pytest.mark.parametrize("cls", CLASSES, ids=lambda c: c.__name__)
def test_a_parked_and_unparked_row_keeps_every_field(cls):
    sub = cls("ParkFamily")
    h = _h.handle_of(sub)
    written = _write_every_field(h)
    # Not vacuous: most of the row took a write, the family's core included.
    assert len(written) >= 60, written
    assert {"_condition", "_max_condition", "_critical", "_position",
            "_threshold_state"} <= set(written)
    before = _h.combat_dump(h)
    # The reset: the row parked, the mirror cleared; then a fresh row.
    nc.forget_rows()
    _h.combat_clear()
    nc.configure()
    assert _h.handle_of(sub) is None
    nc.register(sub, "Subsystem")
    after = _h.combat_dump(_h.handle_of(sub))
    lost = {k: (before[k], after[k]) for k in written
            if k not in REDERIVED and after[k] != before[k]}
    assert lost == {}, lost


def test_every_rederived_name_is_a_subsystem_field():
    names = _h.combat_field_names()
    for key in REDERIVED:
        assert key in names, key


# ── The reference half: members the field-id walk cannot write ──────────────

#: Written on every kind.
_CORE_REFS = ("_parent_ship", "_parent_subsystem", "_property", "_children")

#: Written on the kinds whose record holds them (another kind refuses the
#: write: a row is one kind).
_KIND_REFS = {
    ss.SensorSubsystem: ("_known_objects", "_probe_ids"),
    ss.RepairSubsystem: ("_queue", "_cannot_complete_notified"),
    ws.PhaserBank: ("_target", "_held_target", "_target_list",
                    "_target_offset", "_held_offset"),
    ws.PulseWeapon: ("_target", "_held_target", "_target_list",
                     "_target_offset", "_held_offset"),
    ws.TractorBeam: ("_target", "_held_target", "_target_list",
                     "_target_offset", "_held_offset"),
    ws.TorpedoTube: ("_target", "_target_offset", "_reload_timers",
                     "_reload_advanced_at"),
    ws.TorpedoSystem: ("_target", "_held_target", "_target_list",
                       "_target_offset", "_held_offset", "_ammo_by_slot",
                       "_selected_slot"),
    ws.PhaserSystem: ("_target", "_held_target", "_target_list",
                      "_target_offset", "_held_offset"),
    ws.TractorBeamSystem: ("_target", "_held_target", "_target_list",
                           "_target_offset", "_held_offset", "_engage_state"),
}

#: A bay's notified set names queue members by their ROW HANDLE. A parked
#: bay holds no live handle (its queue entries are unnamed, the set kept as
#: queue positions) and unpark re-derives the handles, so this member is
#: compared by the OBJECTS its handles name, and only while the bay has a
#: row.
_BY_HANDLE = {"_cannot_complete_notified"}


def _norm(v):
    """A member's value, comparable: a point by its components (inside a
    dict too: the tractor's engage state), anything else as it is (an
    object compares by identity)."""
    if isinstance(v, TGPoint3):
        return ("point", v.x, v.y, v.z)
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    return v


def _members(sub):
    out = {k: _norm(v) for k, v in _h.subsystem_members(sub).items()}
    for name in _BY_HANDLE & set(out):
        out[name] = [_h.combat_row_object(h) for h in out[name]]
    return out


@pytest.mark.parametrize("cls", CLASSES, ids=lambda c: c.__name__)
def test_a_parked_and_unparked_row_keeps_every_reference_and_list(cls):
    sub = cls("ParkRefs")
    ship = ShipClass()
    target = ShipClass()
    owner = ss.ShipSubsystem("Owner")
    kid = ss.ShipSubsystem("Kid")
    prop = object()
    values = {
        "_parent_ship": ship, "_parent_subsystem": owner, "_property": prop,
        "_children": (kid,), "_queue": (kid,),
        "_known_objects": (5, 11), "_probe_ids": (7, 9),
        "_target": target, "_held_target": target, "_target_list": (target,),
        "_target_offset": TGPoint3(1.0, 2.0, 3.0),
        "_held_offset": TGPoint3(4.0, 5.0, 6.0),
        "_ammo_by_slot": {0: kid}, "_selected_slot": 1,
        "_reload_timers": (1.5,), "_reload_advanced_at": (2.5,),
        "_cannot_complete_notified": [_h.handle_of(kid)],
        "_engage_state": {"tow_offset": TGPoint3(7.0, 8.0, 9.0)},
    }
    fresh = _members(sub)
    names = _CORE_REFS + _KIND_REFS.get(cls, ())
    for name in names:
        _sm.put(sub, **{name: values[name]})
    before = _members(sub)
    # Not vacuous: every named member took its write.
    assert [n for n in names if before[n] == fresh[n]] == []
    assert before["_parent_ship"] is ship
    assert before["_children"] == (kid,)
    nc.forget_rows()
    _h.combat_clear()
    nc.configure()
    assert _h.handle_of(sub) is None
    # Parked, each still answers (its keep, or the parked record's value).
    parked = _members(sub)
    assert {k: v for k, v in parked.items() if k not in _BY_HANDLE} == \
        {k: v for k, v in before.items() if k not in _BY_HANDLE}
    if _BY_HANDLE & set(names):
        nc.register(kid, "Subsystem")   # the handle unpark re-derives
    nc.register(sub, "Subsystem")
    after = _members(sub)
    lost = {k: (before[k], after[k]) for k in before if after[k] != before[k]}
    assert lost == {}, lost
