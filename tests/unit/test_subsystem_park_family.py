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
"""
import pytest

import _dauntless_host as _h

from engine.appc import native_combat as nc
from engine.appc import subsystems as ss
from engine.appc import weapon_subsystems as ws

#: One class per subsystem kind and weapon part.
CLASSES = (ss.HullSubsystem, ss.ShieldSubsystem, ss.PowerSubsystem,
           ss.SensorSubsystem, ss.ImpulseEngineSubsystem,
           ss.WarpEngineSubsystem, ss.RepairSubsystem, ss.CloakingSubsystem,
           ws.PhaserBank, ws.PulseWeapon, ws.TractorBeam, ws.TorpedoTube,
           ws.TorpedoSystem, ws.PhaserSystem)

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
    # A class value an instance write pushes (OwnedClassDefault): pushed
    # again at registration from the instance or the class.
    "DRAWS_DIRECT_FROM_MAIN": "the class value, re-pushed at registration",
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
