"""The breakup and the severance are C (C runtime phase 2 Task 12 slice 3d;
native/src/host/breakup_native.h THE BREAKUP / THE SEVERANCE).

Pins: the module names are the C bindings (no Python body left in
engine/); under --developer a part's progress is reported once per quarter
and reset_ship forgets the quarters; _mounted_subsystems keeps a raising
GetPosition only when asked; the state readback empties on reset. The rest
of the behaviour is pinned where it always was (test_part_severance,
test_hull_breakup*, test_severed_structure_part_lights, the p2_hull_breakup
replay)."""
import _dauntless_host as _h
import pytest

import engine.dev_mode as dev_mode
from engine.appc import hull_breakup, part_severance as ps
from tests.helpers import art_members
from tests.helpers.art_ship import ArtShip, give_hull

LEAF = "birdofprey"
WING_HIT_MODEL = (80.0, 0.0, -40.0)     # the starboard wing, MODEL units


class _Ship(ArtShip):
    def __init__(self, subs=()):
        super().__init__()
        self._subs = list(subs)
        art_members.set_leaf(self, LEAF)
        art_members.put(self, poses={})
        give_hull(self, 4000.0)

    def _iter_subsystems(self):
        return list(self._subs)


@pytest.fixture(autouse=True)
def _clean():
    hull_breakup.reset()
    yield
    hull_breakup.reset()


def test_the_names_are_the_c_bindings():
    assert hull_breakup.after_wear is _h.breakup_after_wear
    assert hull_breakup.drain is _h.breakup_drain
    assert hull_breakup.reset is _h.breakup_reset
    assert hull_breakup.forget_instance is _h.breakup_forget_instance
    assert hull_breakup.part_at_rest_point is _h.breakup_part_at_rest_point
    assert hull_breakup.severed_mask is _h.breakup_severed_mask
    assert hull_breakup.on_severed_part is _h.breakup_on_severed_part
    assert hull_breakup.kBreakupCheckInterval == 0.5
    assert ps.record_hit is _h.severance_record_hit
    assert ps.sever is _h.severance_sever
    assert ps.damage_on is _h.severance_damage_on
    assert ps._mounted_subsystems is _h.severance_mounted_subsystems
    assert ps.authored_mount_subsystem is \
        _h.severance_authored_mount_subsystem
    assert ps.is_authored_mount is _h.severance_is_authored_mount
    assert ps._destroy_subsystems_on_part is \
        _h.severance_destroy_subsystems_on_part
    assert ps.reset_ship is _h.severance_reset_ship
    assert ps.MODEL_TO_SHIP == 0.01
    for mod in (hull_breakup, ps):
        assert not [n for n, v in vars(mod).items()
                    if callable(v) and getattr(v, "__module__", None)
                    == mod.__name__], mod.__name__


def test_progress_is_reported_once_a_quarter_under_developer(
        monkeypatch, capsys):
    # The --developer flag itself (the C read, dev_log.h; Ruling OVR-1
    # slice 4f): what dev_mode.is_enabled reads too.
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    # Option A: a patch of dev_mode.is_enabled is not consulted.
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: False)
    ship = _Ship()
    # The wing shears at 20% of 4000 = 800: 200 a quarter.
    for amount in (150.0, 60.0, 30.0, 200.0):
        assert ps.record_hit(ship, None, WING_HIT_MODEL, amount) is None
    assert capsys.readouterr().out.splitlines() == [
        "[severance] left wing01: 210/800 (26%)",
        "[severance] left wing01: 440/800 (55%)"]
    ps.reset_ship(ship)
    assert not [k for k in _h.breakup_state()["announced"]
                if k[0] == id(ship)]
    ps.record_hit(ship, None, WING_HIT_MODEL, 210.0)
    assert capsys.readouterr().out == \
        "[severance] left wing01: 210/800 (26%)\n"
    ps.reset_ship(ship)


def test_progress_is_silent_in_production(monkeypatch, capsys):
    monkeypatch.setattr(_h, "developer_mode", False, raising=False)
    # Option A: a patch of dev_mode.is_enabled is not consulted.
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    ship = _Ship()
    ps.record_hit(ship, None, WING_HIT_MODEL, 700.0)
    assert capsys.readouterr().out == ""
    assert ps.damage_on(ship, "left wing01") == 700.0
    ps.reset_ship(ship)


class _Raising:
    def GetPosition(self):
        raise RuntimeError("no mount")


class _Mounted:
    class _P:
        def GetX(self): return 1.0
        def GetY(self): return 2.0
        def GetZ(self): return 3.0

    def GetPosition(self):
        return self._P()


def test_a_raising_mount_is_kept_only_when_asked():
    bad, good = _Raising(), _Mounted()
    ship = _Ship(subs=(bad, object(), good))
    assert ps._mounted_subsystems(ship) == [(good, (1.0, 2.0, 3.0))]
    assert ps._mounted_subsystems(ship, keep_raising=True) == [
        (bad, None), (good, (1.0, 2.0, 3.0))]
    assert ps.authored_mount_subsystem(ship, (1.0, 2.0, 3.000001)) is good
    assert ps.authored_mount_subsystem(ship, (1.0, 2.0, 3.1)) is None
    assert ps.is_authored_mount(ship, (1.0, 2.0, 3.0)) is True


def test_the_state_readback_empties_on_reset(monkeypatch):
    from engine import host_io
    monkeypatch.setattr(host_io, "structure_part_at", lambda iid, p: 3)
    assert hull_breakup.on_severed_part(object(), 5, (0.0, 0.0, 0.0),
                                        mask=1 << 3) is True
    assert _h.breakup_state()["part_labels"] == {
        5: (8, {(0.0, 0.0, 0.0, 1.0): 3})}
    hull_breakup.forget_instance(5)
    assert _h.breakup_state()["part_labels"] == {}
    hull_breakup.on_severed_part(object(), 6, (0.0, 0.0, 0.0), mask=8)
    hull_breakup.reset()
    assert all(v == {} for k, v in _h.breakup_state().items()
               if k != "announced")
