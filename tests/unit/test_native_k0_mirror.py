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
from tests.helpers import watcher_members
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
from engine.appc import weapon_subsystems as ws  # noqa: E402
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    PulseWeapon, PulseWeaponSystem,
)


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    nc.reset()


def _slot(obj):
    return handle_of(obj)


def _dump(obj):
    return _h.combat_dump(_slot(obj))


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
    assert _dump(weapon)["_watch_checks"] == 0 == len(
        watcher_members.get(watcher)["checks"])


def test_watcher_without_owner_unchanged():
    w = FloatRangeWatcher(0.5)
    assert watcher_members.get(w)["owner"] is None
    i = w.AddRangeCheck(0.25, FloatRangeWatcher.FRW_BOTH,
                        App.TGFloatEvent_Create())
    w.RemoveRangeCheck(i)
    assert watcher_members.get(w)["checks"] == {}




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
    # Not pushed yet: the globals keep the table they had.
    assert _h.combat_dump_globals()["PHASER_DISCHARGE_LEN"] == 3
    nc.push_globals()
    g = _h.combat_dump_globals()
    assert g["PHASER_DISCHARGE_LEN"] == 4
    for i, v in enumerate((0.5, -0.0, 2.0)):      # the globals' 3 slots
        assert float(g["PHASER_DISCHARGE_%d" % i]).hex() == float(v).hex()
    # A short table: the missing entries read 0.0, the length says so.
    monkeypatch.setattr(ws, "PHASER_DISCHARGE_BY_POWER_LEVEL", (0.75,))
    nc.push_globals()
    g = _h.combat_dump_globals()
    assert g["PHASER_DISCHARGE_LEN"] == 1
    assert g["PHASER_DISCHARGE_2"] == 0.0
