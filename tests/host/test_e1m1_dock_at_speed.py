"""E1M1's first dock at Starbase 12, pressed at speed, flies down the bay.

Live bug (Mark, 2026-11-16): the first dock slid to the right, then flew
through the station's wall. The SDK's DockWithStarbase.SetupDockPositions
hard-stops the ship (``SetVelocity(0)``) and places it facing the bay
(``PlaceObjectByName("Docking Entry")``), but the motion law kept flying
its stored pre-dock vector, sideways to the new nose
(tests/unit/test_set_velocity_reseeds_law.py pins the unit contract).

The real flow through real host frames (host_loop._run_frame_sim, headless,
tests/helpers/host_frame_fight.py) with the player's helm applied every
frame and no keys held: load E1M1, Set Course to Starbase 12 (the dash),
fly in at full impulse, press Dock (Starbase12_S.DockStarbase). From the
frame the ship stands at the Docking Entry it must fly the same path as a
dock pressed from rest (FollowWaypoints' own path: it dips 0.12 GU below
the entry's axis in 3 s either way), with no sideways slide.
"""
import pytest

pytest.importorskip("_dauntless_host")

import App  # noqa: E402

from engine import host_loop  # noqa: E402
from engine.appc import warp_button  # noqa: E402
from engine.core.loop import GameLoop  # noqa: E402
from engine.systems import system_loader  # noqa: E402
from tests.helpers import headless_mission as hm  # noqa: E402
from tests.helpers import host_frame_fight as hff  # noqa: E402

E1M1 = "Maelstrom.Episode1.E1M1.E1M1"
#: Frames watched once the ship stands at the Docking Entry (3 s).
WATCH = 180
#: How far the at-speed dock may stray from the from-rest dock's path, GU.
#: The two are identical to print precision; the slide reached 2.0 GU off
#: it by frame 30 and 9.0 GU by frame 180.
PATH_GU = 1e-6


class _Scene:
    pass


def _helm(ctx):
    def on_frame(_f, _r):
        p = App.Game_GetCurrentPlayer()
        if p is not None:
            ctx.player_control.apply(p, 1.0 / 60.0, host_loop._NO_INPUT)
    return on_frame


def _entry_frame_offset(player, entry):
    """The player's offset from the Docking Entry in the entry's frame:
    (right, forward, up)."""
    p, e = player.GetWorldLocation(), entry.GetWorldLocation()
    d = (p.x - e.x, p.y - e.y, p.z - e.z)
    R = entry.GetWorldRotation()
    out = []
    for i in range(3):
        c = R.GetCol(i)
        out.append(d[0] * c.x + d[1] * c.y + d[2] * c.z)
    return tuple(out)


def _dock_path(monkeypatch, impulse):
    """Dash to Starbase 12, fly 10 s at `impulse`, press Dock: the
    player's entry-frame offsets for WATCH frames from the frame it stands
    at the Docking Entry, and the helm's speed when Dock was pressed."""
    system_loader.reset()
    hm.load(E1M1)
    player = App.Game_GetCurrentPlayer()
    scene = _Scene()
    scene.player = player
    ctx = hff.headless_context(monkeypatch, scene, GameLoop(owns_boundary=False))
    on_frame = _helm(ctx)
    hff.drive(ctx, (1,), 30, on_frame=on_frame)
    button = App.SortedRegionMenu_GetWarpButton()
    hm.plot_course(button, "Systems.Starbase12.Starbase12")
    warp_button.press(button)
    n = 0
    while warp_button.is_warp_active(player) and n < 4000:
        hff.drive(ctx, (1,), 1, on_frame=on_frame)
        n += 1
    assert player.GetContainingSet().GetName() == "Starbase12"
    ctx.player_control.impulse_level = impulse
    hff.drive(ctx, (1,), 600, on_frame=on_frame)
    speed = ctx.player_control._current_speed

    import Systems.Starbase12.Starbase12_S as sb12
    sb12.DockStarbase()
    entry = None
    for _ in range(120):
        hff.drive(ctx, (1,), 1, on_frame=on_frame)
        # The dock AI makes its waypoints on its first update.
        entry = App.PlacementObject_GetObject(
            App.g_kSetManager.GetSet("Starbase12"), "Docking Entry")
        if entry is not None and max(
                abs(c) for c in _entry_frame_offset(player, entry)) < 1e-3:
            break
    else:
        raise AssertionError("never placed at the Docking Entry")
    path = []
    for _ in range(WATCH):
        hff.drive(ctx, (1,), 1, on_frame=on_frame)
        path.append(_entry_frame_offset(player, entry))
    return path, speed


def test_dock_pressed_at_full_impulse_flies_the_from_rest_path(monkeypatch):
    rest, rest_speed = _dock_path(monkeypatch, 0)
    fast, fast_speed = _dock_path(monkeypatch, 9)
    assert rest_speed == 0.0
    assert fast_speed > 5.0, "not flying in at speed: %r" % fast_speed
    assert rest[-1][1] > 4.0, "the from-rest dock did not fly down the bay"
    worst, at = 0.0, 0
    for i, (a, b) in enumerate(zip(fast, rest)):
        d = max(abs(a[k] - b[k]) for k in range(3))
        if d > worst:
            worst, at = d, i
    assert worst < PATH_GU, (
        "the at-speed dock left the from-rest path by %.4f GU at frame %d: "
        "%r vs %r" % (worst, at, fast[at], rest[at]))
