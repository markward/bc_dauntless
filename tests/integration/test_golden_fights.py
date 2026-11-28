"""Golden-fight scenes: the reference fights fire control is exercised by
(fire control native only, Task 1; spec
docs/superpowers/specs/2026-11-03-fire-control-native-only-design.md §4.2,
M7, R10; the scenes and rows are KRM §5.5,
docs/reference/engine/native-combat/k1-retirement-map.md).

One test per scene (tests/helpers/golden_fight.py SCENES): it runs the
scene's arm and asserts the invariants that must hold on any commit and
platform: one row per tick (plus tick 0), no no-fire and no dropped row
(k1_no_fire all zero: ruling R3), no ``TurnGoal`` hand-back to Python and no
skipped subsystem-stage piece.

The scenes are code; nothing is recorded. tools/golden_ab.py compares a
scene's rows across commits (on demand, never in a gate), and ``test_motion_branches_python_motion_arm``
compares the native motion arm with the Python motion arm live, in one
process.

Convention (spec §5): a commit that changes gameplay describes its change in
the commit message (the first divergent tick and what differs), optionally
pasted from a golden A/B report.
"""

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import native_combat as nc
from engine.appc import native_motion, native_subsystems
from tests.helpers import bc_assets
from tests.helpers import beam_vectors, fight_vectors
from tests.helpers import golden_fight, golden_rows

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native K1 bindings not built")


@pytest.fixture(autouse=True)
def _needs_assets_and_hermetic_mods(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    yield
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()


def _invariants(name):
    rows = golden_fight.run_scene(name, golden_fight.SCENES[name].arm)
    assert len(rows) == golden_fight.SCENES[name].ticks + 1, (
        name, len(rows))
    _no_turn_goal_hand_backs()
    _no_subsystem_skips()


def _no_turn_goal_hand_backs():
    """Kernel M steers every stored turn goal itself (PR #14 finish, Task 2;
    a refusal from Stage 3c). Since Stage 7c Task 2 no row can hold a goal
    it cannot steer (native_combat.OwnedTurnGoal refuses one at the setter),
    so the turn_goal refusal reason is gone: this checks it stays gone."""
    refused = native_motion.counts()["motion_refusals"]
    assert "turn_goal" not in refused, refused


def _no_subsystem_skips():
    """The native subsystem stage ran every piece of the scene: nothing was
    skipped (subsystem_step.h THE SKIPS; Task 8 ruling R8-1)."""
    assert native_subsystems.counts()["stages"] > 0
    assert native_subsystems.skip_counts() == {}


def test_k1_ops_tpf1():
    _invariants("k1_ops_tpf1")


def test_k1_ops_tpf6():
    _invariants("k1_ops_tpf6")


def test_k1_gameloop_ai():
    _invariants("k1_gameloop_ai")


def test_k1_midwalk_handler():
    _invariants("k1_midwalk_handler")


def test_posed_fight():
    _invariants("posed_fight")


def test_tractor_modes():
    _invariants("tractor_modes")


def test_sdk_dumb_fire():
    _invariants("sdk_dumb_fire")


def test_host_frames():
    """Real host frames (host_loop._run_frame_sim, headless) in whole
    ticks (ruling 2): each GameLoop tick, then its combat tick and boundary;
    the op stream through the patched _poll_fire_keys at frame start (native
    motion phase 4)."""
    _invariants("host_frames")


def test_host_frames_tpf1():
    """The same frame path at one tick per frame, no ops."""
    _invariants("host_frames_tpf1")


# ── The arms, and no recordings ──────────────────────────────────────────────

def test_golden_arm_is_native_only():
    """Fire control is native in every arm (fire control native only, M3):
    asking for "python" fails loudly instead of running native rows as
    Python's. The one
    other arm is the native arm with the motion stage in Python: the frozen
    motion oracle installed (native App layer Stage 3c)."""
    on = golden_fight.k1d.ON
    assert golden_fight.ARMS == {"native": on, "python_motion": on}
    assert golden_fight.ORACLES == {
        "python_motion": golden_fight.oracle_motion.install}
    with pytest.raises(ValueError, match="native only"):
        golden_fight.run_scene("k1_ops_tpf1", "python")


def test_motion_branches():
    """Kernel M flew the stage; no row went to Python and none was
    refused."""
    _invariants("motion_branches")
    counts = native_motion.counts()
    assert counts["native_calls"] > 0, counts
    assert "motion_python_rows" not in counts, counts      # 3e Task 6
    assert not any(counts["motion_refusals"].values()), counts


def _rows_trace(rows):
    """A scene's canonical per-tick rows as a vector trace (tick 0 first)."""
    trace = fight_vectors.Trace()
    trace.per_tick("row", rows, first=0)
    return trace


def test_motion_branches_python_motion_arm():
    """The native motion arm held to the recorded rows of the same scene
    with the motion stage in Python (tests/fixtures/
    golden_motion_branches_vectors.json.gz, per-tick digests): kernel M is
    bit-exact with the Python reference (native motion phase 2, Task 5;
    native App layer Stage 3c). Recording (the frozen oracle live), the
    python_motion arm runs too and must equal the native arm row for row."""
    nat = golden_fight.run_scene("motion_branches", "native")
    _no_subsystem_skips()
    reference = None
    if beam_vectors.recording("golden_motion_branches"):
        py = golden_fight.run_scene("motion_branches", "python_motion")
        assert native_motion.counts()["native_calls"] == 0
        assert len(nat) == len(py)
        for t in range(len(nat)):
            msg = golden_rows.row_difference(t, nat[t], py[t])
            assert msg is None, msg
        _no_subsystem_skips()
        reference = lambda: _rows_trace(py)  # noqa: E731
    beam_vectors.hold("golden_motion_branches", "motion_branches",
                      lambda: _rows_trace(nat), reference, digested=True)
