"""The K2 beam kernel's bindings (native combat phase 2, Task 4; Stage 3b
Task 3): the one DONE record, the context dict and the queued rests
(combat_k2_rests, TEST-ONLY; the drain presents them: Stage 9+10 Task E1,
tests/unit/test_presentation_observer_rows.py) of combat_k2_* on real ships (k2_beams.h documents every layout). The walk
itself is pinned by the gtests (native/tests/combat/k2_beams_test.cc); the
native-vs-Python differential is tests/unit/test_native_k2_dispatch.py."""
from tests.helpers import ship_members
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k2_next"),
    reason="native K2 bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

DT = 1.0 / 60.0


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    yield
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()
    App.g_kModelPropertyManager.ClearLocalTemplates()


def _ship(pset, name, hardpoint, at):
    ship = App.ShipClass_Create(name)
    mod_name = "ships.Hardpoints." + hardpoint
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetTranslateXYZ(*at)
    pset.AddObjectToSet(ship, name)
    return ship


@pytest.fixture()
def scene():
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "k2_bindings")
    a = _ship(pset, "A", "galaxy", (0.0, 0.0, 0.0))
    b = _ship(pset, "B", "galaxy", (0.0, 60.0, 0.0))
    sys_ = a.GetPhaserSystem()
    sys_.TurnOn()
    assert sys_.IsOn()
    yield pset, a, b, sys_
    App.g_kSetManager.DeleteSet("k2_bindings")


def _kinds():
    k = _h.combat_k2_kinds()
    assert k == {"DONE": 0}
    return k


def _sub(obj):
    """A Subsystem's row handle (nc.slot names Object rows only)."""
    return handle_of(obj)


def _bank_in_arc(sys_, ship, target):
    """A bank of `sys_` whose arc holds `target` (the arc gate passes)."""
    from tests.helpers import oracle_weapon_geometry as _owg
    for i in range(sys_.GetNumWeapons()):
        bank = sys_.GetWeapon(i)
        if _owg._emitter_in_arc(bank, ship,
                              _owg._resolve_bank_aim_world(bank, target)):
            return bank
    raise AssertionError("no bank in arc")


def _set_handle(ship):
    return _h.combat_dump(nc._h.handle_of(ship))["_containing_set"]


def test_done_record_layout(scene):
    pset, a, b, sys_ = scene
    k = _kinds()
    bank = _bank_in_arc(sys_, a, b)
    _sm.put(bank, _firing=True)
    _sm.put(bank, _target=b)
    _sm.put(bank, _beam_on_countdown=0.0)
    # A damage pulse (the dwell past the flush) with no pulse context sent:
    # refused (pulse_context), not applied; DONE carries the reasons refused
    # for the first time and no write (Stage 3b: the kernel writes the row,
    # which owns `_dwell`).
    _sm.put(bank, _dwell=0.6)
    ctx = {"view_offsets": {_set_handle(a): None}, "trace": False}
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, ctx)
    rec = _h.combat_k2_next()
    assert rec == (k["DONE"], ["pulse_context"])
    assert _sm.get(bank, '_dwell') == 0.0
    assert _h.combat_k2_rests() == []
    _h.combat_k2_end()
    # A resting contact: DONE carries the writes and the queue (after DONE,
    # before end; combat_k2_rests reads it, the drain presents it: Stage
    # 9+10 Task E1) holds the contact's fields plus the values taken at
    # contact time (level, iid; the view offset is the instance's, read at
    # presentation: ruling 13, Mark 2026-11-20).
    _sm.put(bank, _dwell=0.125)
    sys_.SetPowerLevel(sys_.PP_LOW)
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, ctx)
    rec = _h.combat_k2_next()
    assert rec[0] == k["DONE"] and len(rec) == 2
    assert rec[1] == []                         # reported once already
    entries = _h.combat_k2_rests()
    assert len(entries) == 1
    (rbank, rtarget, rship, rsys, emitter, target_pos, dist, aim_unit,
     impact, normal, tier, bubble, shields, flush, level, iid) = entries[0]
    assert _h.combat_k2_rests() == entries      # a readback: not taken
    assert level == sys_.PP_LOW and type(level) is int
    assert iid is None                          # no instance
    assert (rbank, rtarget, rship, rsys) == (
        _sub(bank), nc._h.handle_of(b), nc._h.handle_of(a), _sub(sys_))
    assert _sm.get(bank, '_dwell') == 0.125 + DT            # the row's (owned)
    # The geometry is the Task 2 ports' (no lock: the hull centre).
    pos, sub = _h.combat_test_phaser_aim_point(nc._h.handle_of(a), nc._h.handle_of(b), True)
    assert sub == -1 and target_pos == tuple(pos)
    assert emitter == tuple(_h.combat_test_strip_emit_position(
        _sub(bank), pos, True))
    assert isinstance(dist, float) and len(aim_unit) == 3
    # No instance in the table: the fallback point IS target_pos.
    assert tier == "fallback" and impact == target_pos and normal is None
    from engine.appc import combat
    assert shields is bool(combat.shields_block(b)) and flush == 0.0
    assert bubble is None
    _h.combat_k2_end()
    assert not _h.combat_k2_open()
    assert _h.combat_k2_rests() == []           # end() clears the queue
    # The kernel wrote the mirror; Python applies the log.
    assert _h.combat_dump(_sub(bank))["_dwell"] == 0.125 + DT
    counts = _h.combat_k2_counts()
    assert set(counts) == {"k2_records", "k2_refusals", "k2_posed",
                           "k2_batched_contacts", "k2_logged_system_stop",
                           "k2_logged_firing_system_stop",
                           "k2_logged_bank_stop", "k2_entries",
                           "k2_present_native", "k2_present_gone",
                           "k2_present_unpresentable", "k2_native_pulses",
                           "k2_blocked"}
    assert counts["k2_records"] == 2, counts
    assert counts["k2_blocked"] == {"ship": 0, "planet": 0}, counts
    assert set(counts["k2_refusals"]) == {
        "unslotted_ship", "not_ship_class", "part_stale", "stale_row",
        "stub_or_unplaced", "gate", "other", "system_stop", "bank_stop",
        "can_detect", "aim_point", "shields_block", "bubble", "resolve_hit",
        "blocker", "pulse_context", "pulse_unrepresentable", "pulse_level",
        "pulse_fallback"}
    assert {r: n for r, n in counts["k2_refusals"].items() if n} == {
        "pulse_context": 1}
    assert counts["k2_native_pulses"] == 0, counts
    # K1Effect's names (K2 appends only LOOP_STOP; SPAWN and AMMO_CONSUMED
    # are K1's launch entries, launch deferral; TRACTOR_STARTED / _STOPPED
    # its tractor walk's, fire control native only R8).
    assert set(counts["k2_entries"]) == {
        "FIRE_SOUND", "LOOP_STOP", "WEAPON_FIRED", "WEAPON_FIRE_FAILED",
        "SPAWN", "AMMO_CONSUMED", "TRACTOR_STARTED", "TRACTOR_STOPPED"}
    assert counts["k2_batched_contacts"] == 1, counts
    # Never drained: the drain presented none.
    assert counts["k2_present_native"] == 0, counts
    assert counts["k2_present_gone"] == 0, counts
    assert counts["k2_posed"] == {"banks": 0, "lock_aims": 0}


def test_a_blocker_the_mirror_cannot_decide_is_unblocked(scene):
    """THE BLOCKER (k2_beams.h): a session ship with no row (-1) is refused
    itself (unslotted_ship), and the blocker question it is a candidate of
    cannot be answered from the mirror: the beam is unblocked (refusal
    blocker) and the target keeps its contact. Every ship with a row: no
    refusal, and a ship in the line takes the contact."""
    pset, a, b, sys_ = scene
    k = _kinds()
    c = _ship(pset, "C", "galaxy", (0.0, 30.0, 0.0))
    ship_members.put(c, _shield_hull_box=((0.0, 0.0, 0.0), (4.0, 4.0, 4.0)))
    bank = _bank_in_arc(sys_, a, b)

    def walk(ships):
        _sm.put(bank, _firing=True)
        _sm.put(bank, _target=b)
        _sm.put(bank, _beam_on_countdown=0.0)
        _sm.put(bank, _dwell=0.125)
        ctx = {"view_offsets": {_set_handle(a): None, -1: None},
               "trace": False}
        _h.combat_k2_begin(ships, DT, 100.0, True, 0.0, ctx)
        rec = _h.combat_k2_next()
        assert rec[0] == k["DONE"]
        entries = _h.combat_k2_rests()
        _h.combat_k2_end()
        return rec, entries

    rec, (entry,) = walk([nc._h.handle_of(a), -1, nc._h.handle_of(b)])
    assert entry[1] == nc._h.handle_of(b)
    assert sorted(rec[1]) == ["blocker", "unslotted_ship"]
    rec, entries = walk([nc._h.handle_of(a), nc._h.handle_of(c), nc._h.handle_of(b)])
    assert rec[1] == []
    assert [e[1] for e in entries] == [nc._h.handle_of(c)], entries
    counts = _h.combat_k2_counts()
    assert counts["k2_refusals"]["blocker"] == 1, counts
    assert counts["k2_blocked"]["ship"] == 1, counts


def test_context_and_view_offsets(scene):
    pset, a, b, sys_ = scene
    k = _kinds()
    bank = _bank_in_arc(sys_, a, b)
    _sm.put(bank, _firing=True)
    _sm.put(bank, _target=b)
    _sm.put(bank, _beam_on_countdown=0.0)
    # An instance but no view offset for the set: the hit point cannot be
    # traced, the pulse misses (refusal resolve_hit): nothing to drain. A
    # value that is not an InstanceId is accepted.
    ctx = {"iids": {nc._h.handle_of(b): "not an id", nc._h.handle_of(a): None},
           "trace": False}
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, ctx)
    rec = _h.combat_k2_next()
    assert rec[0] == k["DONE"] and rec[1] == ["resolve_hit"]
    assert _h.combat_k2_rests() == []
    _h.combat_k2_end()

    # With the set's view offset in the context, the bad iid takes the
    # sphere tier natively.
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0,
                       dict(ctx, view_offsets={_set_handle(a): None}))
    rec = _h.combat_k2_next()
    assert rec[0] == k["DONE"]
    assert _h.combat_k2_rests()[0][10] in ("sphere", "fallback", "origin")
    _h.combat_k2_end()

    # An InstanceId rides the entry; a shifted set shifts the TRACE only (the
    # drain shifts by the instance's own sim_view_offset: ruling 13).
    iid = _h.InstanceId()
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0,
                       {"iids": {nc._h.handle_of(b): iid},
                        "view_offsets": {_set_handle(a): (1.0, 2.0, 3.0)},
                        "trace": False})
    assert _h.combat_k2_next()[0] == k["DONE"]
    (entry,) = _h.combat_k2_rests()
    got = entry[15]
    assert isinstance(got, _h.InstanceId)
    assert (got.index, got.generation) == (iid.index, iid.generation)
    assert len(entry) == 16                     # no view offset at contact
    _h.combat_k2_end()
    assert _h.combat_k2_counts()["k2_refusals"]["resolve_hit"] == 1


def test_protocol_errors_raise(scene):
    assert not hasattr(_h, "combat_k2_answer")
    with pytest.raises(RuntimeError):
        _h.combat_k2_next()             # no session
    _, a, _b, _sys = scene
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, {})
    with pytest.raises(RuntimeError):
        _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, {})
    with pytest.raises(RuntimeError):
        _h.combat_k2_drain()            # before DONE
    _h.combat_k2_next()
    with pytest.raises(RuntimeError):
        _h.combat_k2_next()             # already DONE
    _h.combat_k2_abandon()
    assert not _h.combat_k2_open()
    assert _h.combat_k2_rests() == []   # no session: nothing queued
    assert _h.combat_k2_drain() == []  # nothing to present, nothing new


def test_offline_stop_and_a_refused_ship(scene):
    _, a, b, sys_ = scene
    k = _kinds()
    sys_.TurnOff()
    # A bank firing: logged too, its loop sound's LOOP_STOP queued after its
    # writes (combat fire events Task 4), appended once DONE's writes are
    # delivered. The rowless ship is refused (unslotted_ship).
    _sm.put(sys_.GetWeapon(0), _firing=True)
    _h.combat_effect_clear()
    _h.combat_k2_begin([nc._h.handle_of(a), -1], DT, 100.0, True, 0.0, {})
    rec = _h.combat_k2_next()
    assert rec[0] == k["DONE"] and rec[1] == ["unslotted_ship"]
    assert _sm.get(sys_.GetWeapon(0), '_firing') is False       # the rows own them
    assert _sm.get(sys_.GetWeapon(0), '_beam_on_countdown') == 0.0
    kinds = _h.combat_effect_kinds()
    assert _h.combat_effect_take() == [
        (kinds["LOOP_STOP"], True, (_sub(sys_.GetWeapon(0)),))]
    _h.combat_k2_end()
    assert _h.combat_k2_counts()["k2_logged_firing_system_stop"] == 1
    # Every bank idle: the stop's writes are made in the rows (Stage 3b:
    # they own them), the system's five then each bank's two.
    _sm.put(sys_.GetWeapon(0), _firing=False)
    _sm.put(sys_, _fire_held=True)
    _sm.put(sys_, _last_group_fired=2)
    _h.combat_k2_begin([nc._h.handle_of(a)], DT, 100.0, True, 0.0, {})
    rec = _h.combat_k2_next()
    assert rec[0] == k["DONE"] and len(rec) == 2
    assert _sm.get(sys_, '_fire_held') is False and _sm.get(sys_, '_held_target') is None
    assert _sm.get(sys_, '_held_offset') is None and _sm.get(sys_, '_target_list') == ()
    assert _sm.get(sys_, '_last_group_fired') == -1
    assert type(_sm.get(sys_, '_last_group_fired')) is int
    for i in range(sys_.GetNumWeapons()):
        bank = sys_.GetWeapon(i)
        assert _sm.get(bank, '_firing') is False and _sm.get(bank, '_beam_on_countdown') == 0.0
    _h.combat_k2_end()
    assert _h.combat_k2_counts()["k2_logged_system_stop"] == 2
    assert _h.combat_k2_counts()["k2_refusals"]["unslotted_ship"] == 1


def test_a_build_without_the_mirror_scan_is_stale():
    """K2's ship scan is answered from the mirror (phase 6 follow-up 3b):
    combat_k2_scan_rows replaced combat_k2_scan_ships and its version
    marker, and its name is the stale-build marker: configure names a .so
    without it (M10)."""
    assert "combat_k2_scan_rows" in nc._REQUIRED_BINDINGS
    assert "combat_k2_scan_version" not in nc._REQUIRED_BINDINGS
    assert hasattr(_h, "combat_k2_scan_rows")
    assert not hasattr(_h, "combat_k2_scan_ships")
    assert not hasattr(_h, "combat_k2_scan_version")
