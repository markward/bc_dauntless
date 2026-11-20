"""Every stock ship's render items run NATIVELY (native App layer Stage 11+12
Task D1 fix round; spec docs/superpowers/specs/2026-11-20-native-app-
stage11-12-design.md §7.2 D1, ruling 24).

The stock-scale pin the retired render-feed differential held (its 64-ship
lockstep over the stock combat mission, expect_python=0), without the
oracle and without a launch: every stock ship script (``loadspacehelper.CreateShip``, the real
hardpoints, as tests/helpers/subsystem_match_scenes builds them) in one
rendered set around the player, realized and drawn through the render
half's own frame driver (tests/helpers/render_half_scenes.drive_frame: the
reconcile, the sync, the combat feeds, the cloak and running-light pushes,
in production order). Running lights (BlinkingLightProperty) on a spread
of classes, subsystem emitter lights on several (a cloaker among them), a
Bird of Prey and a Warbird cloaking.

Every frame, for every render item, the native count is exactly the ships
the item serves (every roster entry for the ship feed and the cloak, every
ship with a glow controller, every lit ship, every ship with emitters), and
the Python count, the path changes and the refusals are 0. No ship here is
row-less, so no refusal is expected.
"""
import pytest

import App

from tests.helpers import render_half_scenes as scenes
from tests.helpers.subsystem_match_scenes import stock_ship_names

FRAMES = 6
LIT = ("Galaxy", "Akira", "BirdOfPrey", "Warbird", "FedStarbase", "Keldon",
       "Shuttle", "Freighter")
EMITTERS = ("Sovereign", "Warbird", "Nebula", "Galor", "Marauder")
CLOAKING = ("BirdOfPrey", "Warbird")


class _Renderer(scenes.Renderer):
    """The render half's fake renderer, plus the glow-region adds the stock
    hardpoints' ShipGlowController makes (each a new region index), so
    every stock ship gets its glow controller."""

    _next = 0

    def _region(self, *_a, **_k):
        _Renderer._next += 1
        return _Renderer._next

    add_box_region = add_cylinder_region = add_sphere_region = _region


def _light(ship, k):
    from engine.appc.math import TGPoint3
    prop = App.BlinkingLightProperty_Create("Light %d" % k)
    prop.SetPosition(TGPoint3(0.0, 0.5 * k, 0.25))
    prop.SetColor(App.TGColorA(1.0, 0.5, 0.0, 1.0))
    prop.SetRadius(0.25)
    prop.SetPeriod(2.0)
    prop.SetDuration(0.75)
    ship.GetPropertySet().AddToSet("Scene Root", prop)


def _stock_scene(w):
    import loadspacehelper
    s = scenes.make_set("Stock")
    App.g_kSetManager.MakeRenderedSet("Stock")
    player = scenes.add_ship(w, s, "Player", (0.0, 0.0, 0.0),
                             lights=((0.0, 1.0, 0.5),))
    scenes.set_player(w, player)
    by_kind = {}
    for n, kind in enumerate(stock_ship_names()):
        ship = loadspacehelper.CreateShip(kind, s, "%s %d" % (kind, n),
                                          None, 0, 0)
        assert ship is not None and not App.IsNull(ship), kind
        ship.SetTranslateXYZ(60.0 * (n % 7) - 180.0,
                             60.0 * (n // 7) + 60.0, 0.0)
        if kind in LIT:
            _light(ship, n)
        w.ship_label(ship)
        by_kind[kind] = ship

    def beat(w, f):
        if f == 1:
            for kind in EMITTERS:
                scenes.add_emitters(w, by_kind[kind], [
                    scenes.emitter("point", (0.0, -1.0, 0.2)),
                    scenes.emitter("cone", (0.0, 1.5, 0.0), 1.5)])
            for kind in CLOAKING:
                c = by_kind[kind].GetCloakingSubsystem()
                assert c is not None, kind
                c.StartCloaking()
        for kind in CLOAKING:
            scenes.advance_cloak(by_kind[kind])
    return beat


def test_every_stock_ship_runs_every_render_item_natively(monkeypatch):
    seen = []
    real = scenes.drive_frame

    def drive(w, frame, beat):
        row = real(w, frame, beat)
        s = w.session
        roster = list(s.ship_instances.values())
        shown = [i for i in roster if i not in s.scope_hidden]
        seen.append({
            "ships": len(roster),
            "cloak": len(shown),
            "glow": sum(1 for i in roster if i in s.ship_glow_controllers),
            "running_lights": sum(1 for i in shown
                                  if i in s.ship_running_lights),
            "emitters": sum(1 for i in roster if s.ship_emitters.get(i)),
            "counts": row["counts"], "refusals": row["refusals"],
            "swallowed": [c for c in row["calls"] if c[0] == "swallowed"],
        })
        return row
    monkeypatch.setattr(scenes, "drive_frame", drive)
    monkeypatch.setattr(scenes, "Renderer", _Renderer)
    scenes.run(monkeypatch, (_stock_scene, FRAMES))
    n = len(stock_ship_names()) + 1
    for f, got in enumerate(seen):
        assert got["ships"] == n, (f, got["ships"])
        assert got["swallowed"] == [], (f, got["swallowed"])
        for item, refused in got["refusals"].items():
            assert refused == {"no_row": 0, "dropped_ref": 0}, (f, item)
        for item, c in got["counts"].items():
            assert c["python_ships"] == 0, (f, item, c)
            assert c["path_changes"] == 0, (f, item, c)
            assert c["native_ships"] == got[item], (f, item, c, got[item])
    # The scene reaches every item at stock scale.
    last = seen[-1]
    print("stock-native scene:", {k: last[k] for k in (
        "ships", "cloak", "glow", "running_lights", "emitters")})
    assert last["glow"] == n, last["glow"]
    # (Ours, the player's, and any a stock script carries itself.)
    assert last["running_lights"] >= len(LIT) + 1
    # (Ours, and the stock hardpoints' own baked emitters.)
    assert last["emitters"] >= len(EMITTERS)
    assert last["cloak"] == n
