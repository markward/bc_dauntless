"""C runtime phase 2 Task 11: the tube slots, the power level and the
charge inputs are the weapon's native record (weapons_native.h): there is
no Python value to push, so the descriptor-era push tests are deleted
(each writer's behaviour is pinned by p2_weapon_surface / p2_k0_per_weapon
and the K0 differentials); the watcher-count and discharge-table pins
stay.

The charging kernel's inputs, mirrored (native weapon state, Task 3; spec
docs/superpowers/specs/2026-11-02-native-weapon-state-design.md §4.3).

K0 steps weapon charging and torpedo reloading in C++ from the mirror, so
every field it reads must equal the Python after EVERY writer: `_recharge_rate`
(energy weapons), `_reload_delay` and the two per-slot float lists
`_reload_timers` / `_reload_advanced_at` (tubes, a new FloatList field type),
the pulse watcher's check count `_watch_checks`, the phaser system's
`_power_level`, and the discharge-by-power-level table (a global). The slot
lists are mostly written IN PLACE (`list[i] = v`), which no descriptor sees:
each such writer pushes after mutating (the `_add_target` + `push_field`
precedent). Floats compare by float.hex(), -0.0 included.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402
from tests.helpers import oracle_k0  # noqa: E402
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    PhaserBank, PhaserSystem, PulseWeapon, PulseWeaponSystem, TorpedoSystem,
    TorpedoTube,
)

SLOT_FIELDS = ("_reload_timers", "_reload_advanced_at")


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()


@pytest.fixture
def clock():
    """The game clock UpdateReload reads (App.g_kTimerManager._time)."""
    App.g_kTimerManager._time = 0.0

    def _set(t: float) -> None:
        App.g_kTimerManager._time = float(t)

    yield _set
    App.g_kTimerManager._time = 0.0


def _tube(max_ready: int = 2, reload_delay: float = 40.0) -> TorpedoTube:
    from tests.helpers.torpedo_fixtures import arm
    system = TorpedoSystem("Torpedoes")
    arm(system)     # a ship and a slot-0 script: the tube's Fire launches
    system.TurnOn()
    tube = TorpedoTube("Forward Torpedo 1")
    _sm.put(tube, _reload_delay=reload_delay)
    _sm.put(tube, _max_ready=max_ready)
    _sm.put(tube, _num_ready=max_ready)
    tube._resize_slots()
    system.AddChildSubsystem(tube)
    return tube


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


def _hexes(values):
    return [float(v).hex() for v in values]


def _assert_lists(tube):
    row = _dump(tube)
    for f in SLOT_FIELDS:
        got = row.get(f)
        want = getattr(tube, f)
        assert got is not None and _hexes(got) == _hexes(want), (
            f"{f}: mirror {got!r} != python {want!r}")


def _assert_scalar(obj, field):
    got = _dump(obj).get(field)
    want = getattr(obj, field)
    if isinstance(want, float):
        assert got is not None and float(got).hex() == want.hex(), (
            field, got, want)
    else:
        assert got == want, (field, got, want)


def _failures_for(name, field):
    return [f for f in nc.audit_failures() if f == (name, field)]


# ── The slot-list writers ────────────────────────────────────────────────────

def _cool_both(tube, clock):
    clock(1.0)
    tube.SetNumReady(0)             # both slots cooling from t = 1


def _setup_loaded(tube, clock):
    clock(0.5)


def _setup_cooling_progress(tube, clock):
    _cool_both(tube, clock)
    clock(6.0)
    # 5 s banked, nothing reloads (delay 40): the reload step as K0's
    # frozen oracle runs it (TorpedoTube.UpdateReload left the engine in
    # Stage 3b; K0 is the reload step's only engine writer, in the mirror).
    oracle_k0.update_reload(tube, 0.0)


def _setup_capacity(tube, clock):
    # A capacity change resizes both lists in the setter (Stage 3b,
    # OwnedMaxReady since 7b: never a desynced length), all loaded; one
    # then cools.
    _sm.put(tube, _max_ready=3)
    assert len(_sm.get(tube, '_reload_timers')) == len(_sm.get(tube, '_reload_advanced_at')) == 3
    tube._set_slot(2, 1.5, 4.0)


# (id, setup(tube, clock), write(tube, clock))
WRITERS = [
    ("_start_slot_cooldown", _setup_loaded,
     lambda t, c: t._start_slot_cooldown(12.5)),
    # (Fire is no Python writer of the lists any more: the kernel's launch
    # writes them in the mirror and logs them -- fire control native only,
    # M3; K1Launch.TubeLaunchIsLoggedWritesAndASpawnEntry and the dispatch
    # recording test_last_round_debits_like_python.)
    ("_sync_slots_to_num_ready demote", _setup_loaded,
     lambda t, c: (c(3.25), t.SetNumReady(0))),
    ("_sync_slots_to_num_ready promote", _setup_cooling_progress,
     lambda t, c: t.SetNumReady(1)),
    ("DecNumReady", _setup_loaded,
     lambda t, c: (c(4.75), t.DecNumReady())),
    ("_resize_slots", _setup_capacity,
     lambda t, c: t._resize_slots()),
    ("ReloadTorpedo", _setup_cooling_progress,
     lambda t, c: t.ReloadTorpedo()),
    ("UnloadTorpedo", _setup_loaded,
     lambda t, c: (c(9.5), t.UnloadTorpedo())),
]










# ── Review Focus 5: the mirror made live after in-place writes ───────────────



# ── The audit sees a missed push ─────────────────────────────────────────────





# ── The pulse watcher's check count ──────────────────────────────────────────

def test_watch_checks_follows_add_remove():
    nc.configure({})
    system = PulseWeaponSystem("Disruptors")
    weapon = PulseWeapon("Disruptor 1")
    system.AddChildSubsystem(weapon)
    watcher = weapon.GetChargeWatcher()
    assert _dump(weapon)["_watch_checks"] == 0
    ev = App.TGFloatEvent_Create()
    a = watcher.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, ev)
    assert _dump(weapon)["_watch_checks"] == 1
    b = watcher.AddRangeCheck(0.9, FloatRangeWatcher.FRW_ABOVE, ev)
    assert _dump(weapon)["_watch_checks"] == 2
    watcher.RemoveRangeCheck(a)
    assert _dump(weapon)["_watch_checks"] == 1
    watcher.RemoveRangeCheck(a)                 # already gone: no-op
    assert _dump(weapon)["_watch_checks"] == 1
    watcher.RemoveRangeCheck(b)
    assert _dump(weapon)["_watch_checks"] == 0
    nc.audit_mirror()
    assert not _failures_for("PulseWeapon", "_watch_checks")
    # A check added behind the watcher's back is caught by the audit.
    watcher._checks[99] = (0.25, FloatRangeWatcher.FRW_BOTH, ev)
    nc.audit_mirror()
    assert _failures_for("PulseWeapon", "_watch_checks")


def test_watcher_without_owner_unchanged():
    w = FloatRangeWatcher(0.5)
    assert "_owner" not in vars(w)
    i = w.AddRangeCheck(0.25, FloatRangeWatcher.FRW_BOTH,
                        App.TGFloatEvent_Create())
    w.RemoveRangeCheck(i)
    assert w._checks == {}




# ── The discharge table ──────────────────────────────────────────────────────

def test_discharge_table_global(monkeypatch):
    nc.configure({})
    g = _h.combat_dump_globals()
    table = ws.PHASER_DISCHARGE_BY_POWER_LEVEL
    assert g["PHASER_DISCHARGE_LEN"] == len(table) == 3
    for i, v in enumerate(table):
        assert float(g["PHASER_DISCHARGE_%d" % i]).hex() == float(v).hex()
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL",
                        (0.5, -0.0, 2.0, 4.0))
    nc._audit_globals()
    assert ("globals", "PHASER_DISCHARGE_0") in nc.audit_failures()
    assert ("globals", "PHASER_DISCHARGE_LEN") in nc.audit_failures()
    nc.audit_failures().clear()
    nc.push_globals()
    g = _h.combat_dump_globals()
    assert g["PHASER_DISCHARGE_LEN"] == 4
    assert float(g["PHASER_DISCHARGE_1"]).hex() == (-0.0).hex()
    nc._audit_globals()
    assert not nc.audit_failures()
    # A short table: the missing entries read 0.0, the length says so.
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL", (0.75,))
    nc.push_globals()
    g = _h.combat_dump_globals()
    assert g["PHASER_DISCHARGE_LEN"] == 1
    assert g["PHASER_DISCHARGE_2"] == 0.0
