"""The real host loop, on the busiest dev scene, with native combat on.

A clean run proves the native kernels really ran a whole fight through the
host's own loop (AI, damage, deaths, cloaks, power), each walking its share
of the fight natively and handing nothing back: K1 walked the weapons, K2
its phaser beams with the real instances, K4 every tick's eligibility, K3
every torpedo step, K0 every weapon's charging and reloading.

(The file is named for the mirror audit, deleted in T20 slice 20-A: its
scene is the cover the audit's arm had, now asserted on the counts.)
"""
import pytest

from tests.helpers import bc_assets
from tests.helpers.k3_fight import (check_weapon_state_paths,
                                    posed_branches, posed_fallbacks)


@pytest.fixture(autouse=True)
def _mods_scan_is_hermetic(monkeypatch, tmp_path):
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))


def _run(monkeypatch):
    """combat_stress through hl.run for 120 ticks, native on: the counts."""
    galaxy = (bc_assets.GAME_ROOT / "data" / "Models" / "Ships" / "Galaxy"
              / "Galaxy.nif")
    if not galaxy.is_file():
        pytest.skip("BC assets not available")
    from engine.appc import native_combat
    if not native_combat.available():
        pytest.skip("native combat bindings not built")
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "16")

    from engine import host_loop as hl

    now = [1000.0]

    def clock():
        now[0] += 0.1  # 6 ticks a frame
        return now[0]
    monkeypatch.setattr(hl, "_frame_clock", clock)

    native_combat.reset()
    assert hl.run("engine.dev_missions.combat_stress", max_ticks=120) == 0
    assert native_combat._enabled, "the mirror was not live for this run"
    counts = native_combat.counts()
    print("native-combat scene counts:", counts,
          "posed branches:", posed_branches(counts))
    return counts


def test_combat_stress_walks_beams_natively(monkeypatch):
    counts = _run(monkeypatch)
    # Posed parts: no posed hand-back in the whole fight (posed_ship /
    # posed_target retired, part_stale 0: every slot current when read),
    # while the swinging Birds of Prey were walked natively.
    assert set(posed_fallbacks(counts).values()) == {0}, \
        posed_fallbacks(counts)
    assert counts["k1_posed"]["walks"] > 0, posed_branches(counts)
    # K2 posed lock aims and K3 posed steers are NOT asserted here: in
    # this 120-tick scene they depend on whether a lock or a torpedo meets
    # a Bird of Prey before it swings to red (identity), which varies run
    # to run (lock aims 0-84, steers 0-17 measured, posed parts Task 7) --
    # seeding every RNG did not fix it (the earlier test in the process
    # changes the outcome). The posed differentials carry both branches
    # (thousands per run).
    assert counts["k1_records"] > 0, counts
    # The round trips the plan removed (2026-11-01-native-combat-round-trips)
    # ran in the live loop: K1 walks with no WALK_START record (Task 1), lit
    # beams sustained and idle banks stopped as logged writes (Task 2), K2
    # resting contacts queued for the drain (Task 3; spec 2026-11-02 §4.3)
    # and presented by the drain itself (every one since Stage 9+10 Task
    # E1). NOT asserted: K2's logged offline
    # system stop (nothing switches a phaser system off in this scene:
    # measured 0) and K3's native mount attributions (measured 10 here; like
    # the posed steers below, whether a guided shot at a subsystem flies in
    # 120 ticks varies run to run). The differentials carry both.
    logged = counts["k1_logged"]
    for key in ("walk_start", "beam_sustain", "idle_bank_stop"):
        assert logged[key] > 0, (key, logged)
    assert counts["k2_batched_contacts"] > 0, counts
    assert counts["k2_present_native"] > 0, counts
    # Every rest presented by the drain itself (Stage 9+10 Task E1).
    assert counts["k2_present_native"] == counts["k2_batched_contacts"], \
        counts
    assert counts["k2_present_python"] == 0, counts
    # K2 walked the beams natively, with the session's real instances,
    # refusing nothing.
    assert counts["k2_records"] > 0, counts
    assert not any(counts["k2_refusals"].values()), counts
    # K4 decided every tick's eligibility and K3 every torpedo step, with
    # zero whole-step fallbacks.
    assert counts["k4_runs"] > 0, counts
    assert not any(counts["k4_refusals"].values()), counts
    assert counts["k3_runs"] > 0 and counts["k3_records"] > 0, counts
    assert not any(counts["k3_refusals"].values()), counts
    assert not any(counts["scan_excluded"].values()), counts
    # Native weapon state: K0 charged and reloaded every weapon every tick
    # (never handed a whole step back), its records' writes and K1 / K2's
    # were applied in C, and scalar mirror pushes went through the one-call
    # push.
    check_weapon_state_paths(counts)
    assert not any(counts["k0_refusals"].values()), counts
    assert counts["k0_records"]["DONE"] >= 120, counts
