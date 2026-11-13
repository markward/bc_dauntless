"""The real host loop, on the busiest dev scene, with the sleep audit on.

With DAUNTLESS_PASSIVE_AUDIT=1 every sleeping weapon is also stepped the old
way each tick; any state change the sleep missed is recorded. A clean run that
still slept and woke things proves the watched fields cover a whole fight.

The sleeping walk is the Python weapons walk, which only native combat off
runs now: K0 never puts a weapon to sleep, and since native App layer Stage
3b (spec 2026-11-13 §4.5) the audit no longer stands K0 down. So the run
sets DAUNTLESS_NATIVE_COMBAT=0, as tests/unit/test_passive_weapons.py does,
until Stage 3b Task 6 deletes the switch and the passive walk with it.

The subsystem stage is the native one (phase 6 Task 8 deleted the Python
stage and its power draw program): the run also holds it to skipping
nothing (subsystem_step.h THE SKIPS), the audit treating a skip as a
failure.
"""
import pytest

from tests.helpers import bc_assets


@pytest.fixture(autouse=True)
def _mods_scan_is_hermetic(monkeypatch, tmp_path):
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))


def test_combat_stress_runs_clean_under_the_audit(monkeypatch):
    galaxy = (bc_assets.GAME_ROOT / "data" / "Models" / "Ships" / "Galaxy"
              / "Galaxy.nif")
    if not galaxy.is_file():
        pytest.skip("BC assets not available")
    monkeypatch.delenv("DAUNTLESS_PASSIVE_STATE", raising=False)
    monkeypatch.delenv("DAUNTLESS_PASSIVE_AUDIT", raising=False)
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "16")
    monkeypatch.setenv("DAUNTLESS_PASSIVE_AUDIT", "1")
    monkeypatch.setenv("DAUNTLESS_NATIVE_COMBAT", "0")

    from engine import host_loop as hl
    from engine.appc import native_subsystems, passive_state

    now = [1000.0]

    def clock():
        now[0] += 0.1  # 6 ticks a frame
        return now[0]
    monkeypatch.setattr(hl, "_frame_clock", clock)

    assert hl.run("engine.dev_missions.combat_stress", max_ticks=120) == 0
    assert passive_state.enabled(), "passive state was off for this run"
    assert passive_state.audit_failures() == []
    counts = passive_state.counts()
    assert counts["slept"] > 0, counts
    assert counts["woke"] > 0, counts
    assert native_subsystems.counts()["stages"] > 0
    assert native_subsystems.skip_counts() == {}
