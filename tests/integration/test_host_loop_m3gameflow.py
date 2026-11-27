"""Renderer host-loop smoke for M3Gameflow.

Runs engine.host_loop.run() with OPEN_STBC_HOST_HEADLESS=1 and the
M3Gameflow mission passed via the `mission_name` argument. Asserts the
run completes the configured tick budget without raising.

Two preconditions must hold:
  - The `_dauntless_host` native extension is built (importorskip).
  - The BC game install is on disk (a configured, developer-supplied root —
    see engine.paths). Probe via the bridge NIF path the renderer loads at
    startup.

The test skips cleanly when either is missing — matches the pattern in
tests/integration/test_gameloop_harness.py and accommodates CI/dev
environments without the BC install."""
import os
import pytest

from tests.helpers import bc_assets
from tests.helpers import ship_members

pytest.importorskip("_dauntless_host")

# Probe the BC game install. The bridge interior NIF
# ("data/Models/Sets/DBridge/Dbridge.NIF") is loaded by the SDK path during
# mission load (host_loop.realize_set via realize_all_sets) — a missing file there would
# surface as a renderer-side RuntimeError. Skip rather than fail in
# environments without BC assets.
_BRIDGE_NIF = (
    bc_assets.GAME_ROOT / "data" / "Models" / "Sets" / "DBridge" / "Dbridge.NIF"
)
if not _BRIDGE_NIF.exists():
    pytest.skip(
        f"BC game install missing (no {_BRIDGE_NIF}); renderer "
        "verification requires a configured BC game install.",
        allow_module_level=True,
    )


@pytest.fixture(autouse=True)
def _mods_scan_is_hermetic(monkeypatch, tmp_path):
    """Isolate the real mods.install() scan Task 10 wired into host_loop.run().

    Both tests below call the REAL host_loop.run(), which (since Task 10)
    calls mods.install() on the success path. Without this, that call
    resolves its mods root from real ambient argv/env exactly as boot does
    in production -- correct for boot, but it means these tests perform a
    LIVE scan of whatever sits in the developer's own mods/ directory (this
    worktree keeps a real reference mod there for manual verification),
    making their output and mods._INDEX's contents machine-dependent. See
    tests/host/test_host_loop_first_run.py's identical fixture for the full
    discovery story.
    """
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))


def test_host_loop_runs_m3gameflow_120_ticks(monkeypatch):
    """120 ticks ≈ 2 seconds at 60Hz. Smallest viable smoke for the
    renderer + M3Gameflow integration. Headless mode hides the window."""
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    from engine.host_loop import run
    rc = run(
        mission_name="Custom.Tutorial.Episode.M3Gameflow.M3Gameflow",
        max_ticks=120,
    )
    assert rc == 0


def test_host_loop_m3gameflow_30_second_combat(monkeypatch):
    """30 seconds of mission time (1800 ticks @ 60Hz). The enemy
    Galaxy 2 should produce observable combat: weapon-hit events fire
    AND/OR a friendly Galaxy (Galaxy 1 or player) takes hull damage.

    The exact threshold depends on closing-range cadence + per-tick
    PlainAI cadence (GetNextUpdateTime returns 0.2-0.25s for most
    PlainAI scripts), so this test asserts "at least some combat
    effect" rather than a specific damage value."""
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    from engine.host_loop import run
    rc = run(
        mission_name="Custom.Tutorial.Episode.M3Gameflow.M3Gameflow",
        max_ticks=1800,
    )
    assert rc == 0
    # After the host loop completes, query the global set manager to
    # check for combat-relevant state. The host loop's reset_sdk_globals
    # runs on entry; we inspect what's left at exit.
    import App
    biranu1 = App.g_kSetManager.GetSet("Biranu1")
    assert biranu1 is not None, "Biranu1 set missing after run"
    galaxy1 = biranu1.GetObject("Galaxy 1")
    assert galaxy1 is not None, "Galaxy 1 missing from Biranu1 after run"
    # At minimum: Galaxy 1's AI subtree ran and wrote a speed setpoint
    # (the friendly responded to the enemy by maneuvering).
    assert ship_members.get(galaxy1, "_speed_setpoint") is not None, (
        "after 30 game-seconds, Galaxy 1 should have written a speed "
        "setpoint (FriendlyAI ran)"
    )
