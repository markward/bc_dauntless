"""Headless: a Quick Battle's bridge officers sway when the player is hit."""
import pytest

pytest.importorskip("_dauntless_host")

from tests.integration.test_quickbattle_setup_e2e import (  # noqa: E402
    _do, _go, world,  # noqa: F401  (world is the fixture)
)


class _Hit:
    def __init__(self, target, point, damage):
        self._target, self._point, self._damage = target, point, damage

    def GetTarget(self):
        return self._target

    def GetHitPoint(self):
        return self._point

    def GetDamage(self):
        return self._damage


class _Renderer:
    def __init__(self):
        self.sways = []

    def add_officer_hit_sway(self, *args):
        self.sways.append(args)


def test_quick_battle_officers_sway_on_a_hit(world):
    import App
    from engine import host_loop as hl_mod
    from engine.bridge_hit_reactions import HitReactionHandler
    hl, _c, panel, _QB = world
    _do(panel, "add:Warbird")
    _go(hl, panel)

    def officers():
        bridge = App.g_kSetManager.GetSet("bridge")
        found = list(hl_mod._iter_set_characters(bridge)) if bridge else []
        for ch in found:
            ch._render_instance = 1
        return found

    crew = officers()
    assert crew, "Quick Battle has no bridge officers"
    player = App.Game_GetCurrentGame().GetPlayer()
    loc = player.GetWorldLocation()
    right = player.GetWorldRotation().GetCol(0)
    point = App.TGPoint3()
    point.SetXYZ(loc.x + 10 * right.x, loc.y + 10 * right.y,
                 loc.z + 10 * right.z)
    rend = _Renderer()
    handler = HitReactionHandler(
        None, get_player=lambda: App.Game_GetCurrentGame().GetPlayer(),
        get_characters=officers, anim_mgr=App.g_kAnimationManager,
        renderer=rend)
    handler.on_weapon_hit(_Hit(player, point, 30.0))
    visible = [c for c in crew if not c.IsHidden() and c.GetLocation()]
    assert visible
    assert len(rend.sways) == len(visible)
    for s in rend.sways:
        assert abs(s[1] - (-1.0)) < 1e-6 and abs(s[2]) < 1e-6, s
