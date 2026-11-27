"""The helm (host_loop._PlayerControl) belongs to the ship it flies.

Live bug (Mark, 2026-11-16): after loading E1M1 from the developer mission
picker, the new player drifted out of the dry dock. ``_PlayerControl`` is one
object for the whole run, and nothing reset it on a mission swap or a player
change, so the old mission's throttle, speed and rates flew the new ship.

Our design (the throttle is our helm's state, not BC's): the helm is reset
on a mission swap (``_run_frame_sim``'s swap block) and whenever the
player OBJECT changes (``_on_player_change``: RecreatePlayer, SetPlayer to
another ship), and on a change it then takes up the new ship as it finds it:
owned by its AI if it has one (no manual-to-AI hand-off writes the old
speed onto it), else resumed from its own motion. A campaign mission change
keeps the same player object and keeps its helm.

Real host frames (host_loop._run_frame_sim, headless,
tests/helpers/host_frame_fight.py) with the helm applied every frame and no
keys held.
"""
import pytest
from tests.helpers import ship_members

pytest.importorskip("_dauntless_host")

import App  # noqa: E402

from engine import host_loop  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.core.loop import GameLoop  # noqa: E402
from engine.systems import system_loader  # noqa: E402
from tests.helpers import headless_mission as hm  # noqa: E402
from tests.helpers import host_frame_fight as hff  # noqa: E402

E1M1 = "Maelstrom.Episode1.E1M1.E1M1"
#: Frames watched after the swap or the change (4 s).
WATCH = 240


class _Scene:
    pass


def _helm(ctx):
    def on_frame(_f, _r):
        p = App.Game_GetCurrentPlayer()
        if p is not None:
            ctx.player_control.apply(p, 1.0 / 60.0, host_loop._NO_INPUT)
    return on_frame


def _pos(o):
    p = o.GetWorldLocation()
    return (p.x, p.y, p.z)


def _flying_e1m1(monkeypatch):
    """E1M1 loaded, its player flown out at throttle 5 for 5 s."""
    system_loader.reset()
    hm.load(E1M1)
    player = App.Game_GetCurrentPlayer()
    scene = _Scene()
    scene.player = player
    ctx = hff.headless_context(monkeypatch, scene, GameLoop(owns_boundary=False))
    hff.drive(ctx, (1,), 30)
    ctx.player_control.impulse_level = 5
    hff.drive(ctx, (1,), 300, on_frame=_helm(ctx))
    assert ctx.player_control._current_speed > 3.0
    return ctx, player


def _watch(ctx, ship):
    start = _pos(ship)
    worst = 0.0
    for _ in range(WATCH):
        hff.drive(ctx, (1,), 1, on_frame=_helm(ctx))
        worst = max(worst, max(abs(a - b) for a, b in zip(_pos(ship), start)))
    return start, worst


def test_a_dev_swap_at_throttle_leaves_the_new_player_in_its_dock(monkeypatch):
    """A developer-picker swap to E1M1 at throttle 5. The swap's session
    names its player at realize (HostController's loader), so no player
    change fires: the swap block resets the helm itself."""
    ctx, old = _flying_e1m1(monkeypatch)
    ctrl = ctx.controller

    def real_swap():
        # _run_frame_sim drains every ticking frame, swap or not.
        if ctrl.pending_swap is None:
            return
        ctrl.pending_swap = None
        from engine.appc import native_combat as nc
        from engine.appc import warp_state
        nc.clear_step()
        host_loop.reset_mission_state(None)
        host_loop.reset_sdk_globals()
        warp_state.end_flythrough()
        nc.drain()
        host_loop._init_mission(E1M1)
        ctrl.session = host_loop.MissionSession(mission_name=E1M1)
        ctrl.session.player = App.Game_GetCurrentPlayer()

    monkeypatch.setattr(ctrl, "_drain_pending_swap", real_swap)
    ctrl.pending_swap = E1M1
    hff.drive(ctx, (1,), 1)
    new = App.Game_GetCurrentPlayer()
    assert new is not old
    start, worst = _watch(ctx, new)
    assert worst < 1e-6, (
        "the new player left its start %r by %.3f GU" % (start, worst))
    assert ctx.player_control.impulse_level == 0


def test_a_new_player_ship_does_not_inherit_the_throttle(monkeypatch):
    """SetPlayer to another ship at rest mid-flight: it stays at rest."""
    import loadspacehelper
    ctx, old = _flying_e1m1(monkeypatch)
    pSet = old.GetContainingSet()
    other = loadspacehelper.CreateShip("Galaxy", pSet, "Other", None, 0, 0)
    other.SetTranslateXYZ(500.0, 500.0, 0.0)
    App.Game_GetCurrentGame().SetPlayer(other)
    start, worst = _watch(ctx, other)
    assert worst < 1e-6, (
        "the new player left %r by %.3f GU" % (start, worst))
    assert ctx.player_control.impulse_level == 0


# ── reset(): the helm's own state ───────────────────────────────────────────

def test_reset_restores_every_initial_value_but_the_input_map():
    pc = host_loop._PlayerControl()
    fresh = dict(vars(host_loop._PlayerControl(pc._input_map)))
    pc.impulse_level = 7
    pc._current_speed = 4.5
    pc._current_pitch_rate = 0.1
    pc._current_yaw_rate = -0.2
    pc._current_roll_rate = 0.3
    pc._drift_velocity = TGPoint3(1.0, 2.0, 3.0)
    pc._warp_speed_override = 9.0
    pc._ai_owned = True
    pc._dash_owned = True
    pc._manual_throttle_nudge = True
    im = pc._input_map
    pc.reset()
    assert pc._input_map is im
    assert vars(pc) == fresh


def test_reset_for_a_ship_its_ai_flies_takes_no_hand_off():
    """The new player has an AI: the helm is AI-owned at once, so the next
    apply() does not run the manual-to-AI hand-off, which would write the
    helm's speed (0) onto the moving ship."""
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship.SetAI(object())
    ship_members.put(ship, _current_speed=3.0)
    pc = host_loop._PlayerControl()
    pc._current_speed = 5.0
    pc.reset(ship)
    assert pc._ai_owned is True
    assert pc._current_speed == 0.0
    pc.apply(ship, 1.0 / 60.0, host_loop._NO_INPUT)
    assert ship_members.get(ship, "_current_speed") == 3.0


def test_reset_for_a_ship_without_an_ai_resumes_its_motion():
    from engine.appc.ships import ShipClass
    ship = ShipClass()
    ship._publish_velocity(TGPoint3(0.0, 2.5, 0.0))    # along its nose (+Y)
    pc = host_loop._PlayerControl()
    pc.impulse_level = 9
    pc._current_speed = 6.0
    pc.reset(ship)
    assert pc._ai_owned is False
    assert pc.impulse_level == 0
    assert pc._current_speed == 2.5
