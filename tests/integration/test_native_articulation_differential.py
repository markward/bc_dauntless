"""The native articulation step, bit-exact against its frozen oracle (native
App layer Stage 3c, Task 12; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md sections 6.1, 6.5, 6.6).

Two fresh loads of the posed fight (tests/helpers/posed_fight.py): the
reference arm (posed_fight.ORACLE) runs
``tests/helpers/oracle_articulation.py`` (the Python ``tick_ship`` as it
stood, installed in place of the native piece), the native arm runs the
articulation piece at the end of ``subsystems::run``. The scene carries:

* a Bird of Prey whose target is taken away and given back every
  ``TOGGLE_EVERY`` ticks (its wings always on the way somewhere), and one
  settled in cruise (posed_fight);
* the player (a Sovereign) given a one-part rig (an anchor off the axis,
  distinct cruise, yellow and red poses, translation too), its alert level
  stepped red -> yellow -> green -> red, so the player rule picks every state;
* the dev override applied mid-run ("warp") and released.

After every tick, every ship's articulation state must be the same bits in
both arms: each part's current pose and its transition (pose0, state, u,
duration), read from the Python dicts in the reference arm and from the C++
state in the native arm (whose Python dicts, the temporary read-back until
Task 13, must equal it too), and the mirror's derived ``has_posed_parts``
and pose table. Everything posed_fight records is compared as well.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

import App

from engine.appc import articulated_part, articulation
from engine.appc import native_combat as nc
from engine.appc import native_subsystems
from tests.helpers import bc_assets, oracle_articulation
from tests.helpers import fight_vectors as fv
from tests.helpers.k3_fight import trace as k3_trace
from tests.helpers.posed_fight import ON, ORACLE, PosedFight
from tests.helpers import art_members

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_art_state"),
    reason="native articulation step not built")

SEED = 20261114
TICKS = 600
PLAYER_PART = "test spine"
#: tick -> the player's alert level from that tick on
ALERTS = {1: "GREEN_ALERT", 100: "RED_ALERT", 220: "YELLOW_ALERT",
          330: "GREEN_ALERT", 470: "RED_ALERT"}
OVERRIDE_AT, OVERRIDE_TO = 280, 400


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    bc_assets.require_game_dir("data/Models/Ships/BirdOfPrey")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    nc.reset()
    snap = articulated_part.snapshot()
    yield
    articulation.set_dev_override(None)
    articulated_part.restore(snap)
    if _h.combat_k3_open():
        _h.combat_k3_abandon()
    if _h.combat_k2_open():
        _h.combat_k2_abandon()
    nc.reset()


def _player_part():
    part = articulated_part.ArticulatedPartProperty_Create(PLAYER_PART)
    part.SetAnchor(0.3, -1.2, 0.4)
    part.SetTransitionSeconds(1.5)
    part.SetStatePose("cruise", 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    part.SetStatePose("yellow", 0.01, 0.02, 0.0, 10.0, 0.0, 5.0)
    part.SetStatePose("red", -0.02, 0.0, 0.03, 35.0, -20.0, 0.0)
    part.SetStatePose("warp", 0.0, 0.05, 0.0, 0.0, 60.0, 0.0)
    return part


def _hex_pose(pose):
    R, t = pose
    return (tuple(float(c).hex() for row in R for c in row),
            tuple(float(c).hex() for c in t))


def _python_state(ship):
    """(poses, transitions) as Python's readers see them (the getters: the
    owned state's fresh read for a ship with a row, its __dict__ value for
    one without), every float by .hex(), in dict order."""
    poses = art_members.poses(ship)
    trs = art_members.transitions(ship)
    return (None if poses is None else
            [(n, _hex_pose(p)) for n, p in poses.items()],
            None if trs is None else
            [(n, _hex_pose(tr[0]), tr[1], float(tr[2]).hex(),
              float(tr[3]).hex()) for n, tr in trs.items()])


def _native_state(ship):
    """The same, read from the C++ state."""
    poses_set, trs_set, _bad, poses, trs = _h.combat_art_state(
        handle_of(ship))

    def pose(r9, t3):
        return (tuple(c.hex() for c in r9), tuple(c.hex() for c in t3))
    return (None if not poses_set else
            [(n, pose(r, t)) for n, r, t in poses],
            None if not trs_set else
            [(n, pose(r, t), st, u.hex(), dur.hex())
             for n, r, t, st, u, dur in trs])


def _table(ship):
    row = _h.combat_dump(handle_of(ship))
    return (row["has_posed_parts"],
            [(tuple(c.hex() for c in r), tuple(c.hex() for c in t),
              bool(i), bool(dt)) for r, t, i, dt in row["part_poses"]])


class _Arm:
    def __init__(self, env):
        self.env = env
        self.rows = []
        self.stats = {"player_states": set(), "override_ticks": 0,
                      "player_moving": 0}

    def setup(self, scene, mp):
        player = scene.player
        leaf = articulation.leaf_for(player)
        assert leaf and not articulation.rig_for(leaf), leaf
        articulated_part.restore({**articulated_part.snapshot(),
                                  leaf: (_player_part(),)})
        player.SetAlertLevel(App.ShipClass.GREEN_ALERT)
        # posed_fight's ORACLE arm installs oracle_articulation itself.

    def before_tick(self, scene):
        tick = scene.tick
        if tick in ALERTS:
            scene.player.SetAlertLevel(getattr(App.ShipClass, ALERTS[tick]))
        if tick == OVERRIDE_AT:
            articulation.set_dev_override("warp")
        elif tick == OVERRIDE_TO:
            articulation.set_dev_override(None)
        # The state the stage just left (this tick's stage ran first).
        self.stats["override_ticks"] += articulation.dev_override() \
            is not None
        self.stats["player_states"].add(
            articulation.dev_override()
            or oracle_articulation.state_for(scene.player))
        self.stats["player_moving"] += bool(
            articulation.transitions_of(scene.player))
        row = []
        for ship in scene.ships:
            state = _python_state(ship)
            if self.env is ON and handle_of(ship) is not None:
                # Getter consistency only: the row owns the state (Stage 3c
                # Task 13), so the Python reads ARE the row's values. What
                # pins the native step is the arm-against-oracle compare
                # below, not this.
                native = _native_state(ship)
                assert native == state, (tick, ship.GetName(), native, state)
            row.append((ship.GetName(), state, _table(ship)))
        self.rows.append(row)


def _run(monkeypatch, env):
    arm = _Arm(env)
    with monkeypatch.context() as mp:
        scene = PosedFight(mp, env, SEED, setup=arm.setup)
        arm.rigged = sum(1 for s in scene.ships if articulation.rig_for(
            articulation.leaf_for(s)))
        try:
            scene.run(1, ticks=TICKS, before_tick=arm.before_tick)
        finally:
            scene.close()
            articulation.set_dev_override(None)
    arm.scene = scene
    arm.counts = native_subsystems.counts()
    arm.refusals = native_subsystems.articulation_refusals()
    return arm


def _trace(arm):
    """What the comparison compared of one arm, as a fight_vectors.Trace:
    k3_fight's record of the posed fight, every ship's articulation state
    per tick, the scene's stats."""
    tr = k3_trace(arm.scene.rec)
    tr.per_tick("articulation", arm.rows)
    tr.at_end("stats", arm.stats)
    return tr


def test_articulation_bit_exact(monkeypatch):
    got = {}

    def live():
        got["nat"] = _run(monkeypatch, ON)
        return _trace(got["nat"])

    def reference():
        ref = _run(monkeypatch, ORACLE)
        # The oracle's own tick_ship ran in the reference: no articulation
        # count (its oracle stepped), nothing refused.
        assert ref.counts["articulation"] == 0, ref.counts
        assert not any(ref.refusals.values()), ref.refusals
        return _trace(ref)

    # tests/fixtures/fight_articulation_vectors.json.gz: the reference
    # arm's fight (posed_fight.ORACLE, the articulation step's frozen
    # oracle among them) recorded while the two agreed
    # (tests/helpers/fight_vectors.py).
    fv.hold("articulation", "bit_exact", live, reference)
    nat = got["nat"]
    nat_counts, nat_refusals = nat.counts, nat.refusals
    assert len(nat.rows) == TICKS
    # The native piece ran (no row-less ship; the engine has no Python
    # step since Stage 3e Task 11).
    assert "articulation_python_ticks" not in nat_counts, nat_counts
    assert not any(nat_refusals.values()), nat_refusals
    # The articulation count is the native step's: every rigged ship (both
    # Birds of Prey, the player and every other ship on the player's leaf)
    # every tick.
    assert nat.rigged >= 3, nat.rigged
    assert nat_counts["articulation"] == nat.rigged * TICKS, \
        (nat_counts, nat.rigged)
    # The scene was what it claims.
    s = nat.stats
    assert s["player_states"] == {"cruise", "yellow", "red", "warp"}, s
    assert s["override_ticks"] == OVERRIDE_TO - OVERRIDE_AT, s
    assert s["player_moving"] > 100, s
    assert nat.scene.stats["swing_moving"] > 0.3 * TICKS, nat.scene.stats
