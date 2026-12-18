"""Headless (#43): a Quick Battle enemy follows the player through a warp.

QuickBattleAI builds BasicAttack with FollowTargetThroughWarp=1, so an
enemy whose target leaves the set runs SDK AI/PlainAI/FollowThroughWarp
(Update every ~10 s). SetupWarpParameters has two routes:

* target IN TRANSIT (containing set "warp"): the destination set is read off
  the target's WarpSequence.GetDestinationSet(), and the arrival point off
  that set's placement (FollowThroughWarp.py:119-160);
* target ARRIVED (any other set): the destination is that set's region
  module, and the arrival point the target's own position, reached by
  raising and catching the Python 1.5 STRING exception NoPlacementException
  (FollowThroughWarp.py:145-161).
"""
import pytest

pytest.importorskip("_dauntless_host")

from tests.integration.test_quickbattle_setup_e2e import (  # noqa: E402
    _do, _go, _ships, world,  # noqa: F401  (world is a fixture)
)

DEST_MODULE = "Systems.Belaruz.Belaruz1"
DEST_SET = "Belaruz1"
# FollowThroughWarp re-decides every 10 +/- 2 s; its warp takes 13 s.
BOUND_S = 90.0


def _start_battle(hl, panel, QB):
    import App
    _do(panel, "add:Galor")
    _go(hl, panel)
    player = App.Game_GetCurrentGame().GetPlayer()
    galor = _ships(QB)["Galor-1"]
    assert player.GetContainingSet() is galor.GetContainingSet()
    return player, galor


def _tick_until_in(ship, set_name):
    """Game seconds until `ship` is in set `set_name`, or None."""
    import App
    from engine.core.loop import GameLoop, TICK_DELTA
    loop = GameLoop()
    for i in range(int(round(BOUND_S / TICK_DELTA))):
        loop.tick()
        dest = App.g_kSetManager.GetSet(set_name)
        if dest is not None and dest.GetObject(ship.GetName()) is ship:
            return (i + 1) * TICK_DELTA
    return None


def _assert_no_logged_failures(capfd):
    out, err = capfd.readouterr()
    for marker in ("Traceback", "[events] broadcast handler",
                   "[actions] script action"):
        assert marker not in out + err, (out + err)[-4000:]


def test_an_enemy_follows_a_player_in_transit_to_the_destination(world, capfd):
    """The in-transit route, which reads GetDestinationSet. The player is
    held in the "warp" set with its warp sequence attached and the
    destination already loaded (a system visited before: sets stand), as
    in the live tunnel. Before the fix GetDestinationSet answered a truthy
    _Stub and the follower never left."""
    hl, _c, panel, QB = world
    import App
    import importlib
    player, galor = _start_battle(hl, panel, QB)
    importlib.import_module(DEST_MODULE).Initialize()
    dest = App.g_kSetManager.GetSet(DEST_SET)
    assert dest is not None

    seq = App.WarpSequence_Create(player, DEST_MODULE, 3.0, "Player Start")
    player.GetContainingSet().RemoveObjectFromSet(player.GetName())
    App.WarpSequence_GetWarpSet().AddObjectToSet(player, player.GetName())
    player.GetWarpEngineSubsystem().SetWarpSequence(seq)

    assert _tick_until_in(galor, DEST_SET) is not None, (
        "Galor-1 is still in %r" % galor.GetContainingSet().GetName())
    # It arrived on its own temporary placement behind "Player Start".
    assert dest.GetObject("WarpIn(%s,%s)" % (galor.GetName(),
                                             player.GetName())) is not None
    _assert_no_logged_failures(capfd)


@pytest.mark.xfail(strict=True, reason=(
    "#43 follow-up: SDK FollowThroughWarp.py:145-161 raises and catches a "
    "Python 1.5 string exception (NoPlacementException), a TypeError under "
    "Python 3; the SDK loaders have no transform for it"))
def test_an_enemy_follows_the_player_after_it_arrives(world, capfd):
    """The arrived route: a headless warp is a hard cut, so the player is
    already in the destination when the follower next decides."""
    hl, _c, panel, QB = world
    import App
    player, galor = _start_battle(hl, panel, QB)
    App.WarpSequence_Create(player, DEST_MODULE, 3.0, "Player Start").Play()
    assert _tick_until_in(galor, DEST_SET) is not None
    assert player.GetContainingSet().GetName() == DEST_SET
    _assert_no_logged_failures(capfd)
