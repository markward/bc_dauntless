"""A subsystem's parked record keeps every field its row holds
(checkpoint A sweep A5a, R-t9-4).

subsystems_native.cc `copy_family` is a hand-kept list of the row's fields
(the kind records are copied whole). `park` copies the row into the parked
record when the row goes (a reset's forget_rows / combat_clear), `unpark`
copies it back into the next row. This walks every record member the
family put writes (`subsystem_member_names`, through
tests/helpers/sub_members.py: T20 slice 20-G5b deleted the generic field-id
writers the walk used) and the two condition watchers' row state through
their engine writers (the watchers' `_update` and AddRangeCheck: the
row-only fields cond_watch_* / comb_watch_*, fix round 1, review X I-1),
writes each a value it does not hold, round-trips the row, and compares the
WHOLE row dump: a field added to the row but not to copy_family comes back
at its default and fails here, unless it is one of the named re-derived
fields below. test_every_row_field_is_walked_or_named keeps the walk whole:
every Subsystem row field must take a write in some class's walk, or be
named below with its reason (a re-derived fact, a kind record's field
copied whole, a reference the second test walks), so a NEW row field fails
until it is classified.

The member walk writes numbers, points and float lists only. The record's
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

#: Fields of the KIND RECORDS (subsystem_members.h), which copy_family
#: copies whole (take_kind_state / set_kind_state): no hand-kept line can
#: drop one. Named so the completeness test can tell them from a family
#: field the walk misses.
KIND_RECORD = {
    "_backup_reserve": "the power plant's record",
    "power_watch_checks": "the power plant's record (its battery watchers)",
    "power_watch_ok": "the power plant's record",
    "power_watch_values": "the power plant's record",
    "_ramp_fraction": "the shield generator's record",
    "_ramp_set": "the shield generator's record",
    "shield_watch_ok": "the shield generator's record",
    "_transition_remaining": "the warp engine's record",
    "_transition_remaining_set": "the warp engine's record",
    "_dewarp_drive": "the warp engine's record",
    "_placement": "the warp engine's record (a reference)",
    "engage_kind": "the tractor system's record",
    "engage_point": "the tractor system's record",
}


def _other(cur, i):
    """A value of `cur`'s shape that `cur` is not, or None for a reference
    or a reference list (the second test's)."""
    if isinstance(cur, bool):
        return not cur
    if isinstance(cur, int):
        return 0 if cur else 1
    if isinstance(cur, float):
        return cur + 1000.25 + i
    if isinstance(cur, TGPoint3):
        return TGPoint3(cur.x + 10.5 + i, cur.y + 10.5, cur.z + 10.5)
    if isinstance(cur, tuple) and all(type(c) is float for c in cur):
        return tuple(c + 20.5 + i for c in cur) or (20.5 + i,)
    return None


def _write_every_member(sub):
    """Every record member of a number, point or float-list shape this
    record takes a raw write of (the family put), written; the written
    names. A member of another kind's record, a read-only one or a value
    the record refuses is skipped."""
    h = _h.handle_of(sub)
    written = []
    for i, name in enumerate(sorted(_sm.names())):
        try:
            cur = _h.subsystem_member(sub, name)
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
        value = _other(cur, i)
        if value is None:
            continue
        before = _h.combat_dump(h)
        try:
            _sm.put(sub, **{name: value})
        except (ValueError, TypeError, IndexError, AttributeError, KeyError,
                OverflowError):
            continue
        if _h.combat_dump(h) != before:
            written.append(name)
    # The two condition watchers' row state (cond_watch_* / comb_watch_*;
    # a shield generator's combined watcher is its shield watcher 6), each
    # through its engine writers: the value first, then a check it does
    # not cross (no event to post).
    from engine.appc.float_range_watcher import FloatRangeWatcher
    for name, w, v in (("cond_watch", sub.GetConditionWatcher(), 0.37),
                       ("comb_watch", sub.GetCombinedPercentageWatcher(),
                        0.61)):
        before = _h.combat_dump(h)
        w._update(v)
        w.AddRangeCheck(0.05, FloatRangeWatcher.FRW_BOTH, None)
        if _h.combat_dump(h) != before:
            written.append(name)
    return written


@pytest.mark.parametrize("cls", CLASSES, ids=lambda c: c.__name__)
def test_a_parked_and_unparked_row_keeps_every_field(cls):
    sub = cls("ParkFamily")
    h = _h.handle_of(sub)
    written = _write_every_member(sub)
    # Not vacuous: most of the record took a write, the family's core
    # included.
    assert len(written) >= 45, written
    assert {"_condition", "_max_condition", "_critical", "_position",
            "_threshold_state", "cond_watch", "comb_watch"} <= set(written)
    before = _h.combat_dump(h)
    # The reset: the row parked, the mirror cleared; then a fresh row.
    nc.forget_rows()
    _h.combat_clear()
    nc.configure()
    assert _h.handle_of(sub) is None
    nc.register(sub, "Subsystem")
    after = _h.combat_dump(_h.handle_of(sub))
    lost = {k: (before[k], after[k]) for k in before
            if k not in REDERIVED and k not in _NOT_FIELDS
            and after[k] != before[k]}
    assert lost == {}, lost


def test_every_row_field_is_walked_or_named():
    """R-t9-4's promise kept whole (fix round 1, review X I-1): every
    Subsystem row field takes a write in some class's walk (and so is
    compared after the park), or is named with its reason: re-derived at
    registration, a kind record's field (copied whole), or a reference /
    list the second test walks. A new row field in neither place fails
    here until copy_family (or one of those lists) takes it."""
    seen, changed = set(), set()
    for cls in CLASSES:
        sub = cls("Completeness")
        h = _h.handle_of(sub)
        before = _h.combat_dump(h)
        _write_every_member(sub)
        after = _h.combat_dump(h)
        seen |= set(before)
        changed |= {k for k in before if after[k] != before[k]}
    refs = set(_CORE_REFS).union(*_KIND_REFS.values())
    left = seen - changed - set(REDERIVED) - _NOT_FIELDS - set(KIND_RECORD) \
        - refs
    assert left == set(), sorted(left)
    # And no kind-record name is listed for nothing. (The reference names
    # are member names; `_engage_state` reads the record's engage_kind /
    # engage_point.)
    assert set(KIND_RECORD) <= seen


_ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]


def _subsystem_field_storage():
    """mirror.cc's Subsystem field accessors (`*_sub`), parsed: the Field
    names read through a KIND RECORD (`&kp<W>(r, ...).<member>`), and the
    direct row members (`&r.<member>`, Field -> member)."""
    import re
    src = (_ROOT / "native/src/combat/src/mirror.cc").read_text()
    bodies = re.findall(
        r"\n[^\n]*?\b\w+_sub\((?:R& r|const SubsystemRow& r|SubsystemRow& r),"
        r" Field f\) \{(.*?)\n\}\n", src, re.S)
    # Exactly the declared accessors (fix round 1, 20-Xa review Y m-7): a
    # signature drifting out of the pattern would drop its fields silently.
    declared = len(re.findall(r"auto\* \w+_sub\(R& r, Field f\)", src))
    assert declared == 6 and len(bodies) == declared, (declared, len(bodies))
    kind, direct = set(), {}
    for body in bodies:
        for m in re.finditer(r"case Field::(\w+):\s*return\s+([^;]*);",
                             body, re.S):
            field, expr = m.groups()
            if "kp<" in expr:
                kind.add(field)
            else:
                member = re.search(r"&r\.(\w+)", expr)
                assert member, (field, expr)
                direct[field] = member.group(1)
    return kind, direct


def test_the_kind_record_list_and_the_family_lines_match_the_storage():
    """KIND_RECORD names only kind-record fields, and every direct row
    member mirror.cc reads is a copy_family line (subsystems_native.cc
    DAUNTLESS_FAMILY) or REDERIVED: a wrong KIND_RECORD entry, or a family
    line dropped for a field no walk can write, fails here (T20 slice 20-Xa;
    20-G5b re-review concern 2). A structural parse of the sources, as the
    drift tests do."""
    import re
    kind, direct = _subsystem_field_storage()
    assert set(KIND_RECORD) <= kind, set(KIND_RECORD) - kind
    family = set(re.findall(
        r"DAUNTLESS_FAMILY\((\w+)\);",
        (_ROOT / "native/src/host/subsystems_native.cc").read_text()))
    left = {f: m for f, m in direct.items()
            if m not in family and f not in REDERIVED and m not in REDERIVED}
    assert left == {}, left


def test_every_rederived_name_is_a_subsystem_field():
    row = _h.combat_dump(_h.handle_of(ss.HullSubsystem("Rederived")))
    for key in REDERIVED:
        assert key in row, key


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
