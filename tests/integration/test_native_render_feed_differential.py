"""The native render feed's cloak and running-light items are bit-exact with
the frozen Python (native App layer, Stage 2, Task 4; spec docs/superpowers/
specs/2026-11-12-native-app-stage2-render-feed-design.md §3 C and D, §4).

Each test builds one scene and runs it in lockstep
(tests/helpers/render_feed_diff.py): per frame the frozen oracle
(tests/helpers/render_feed_oracle.py) and the host loop's items run on the
same world; every renderer call and hull_visibility reason is compared
bitwise, and the native arm must have run natively for every ship the scene
does not route to Python. Each test also checks its scene did what it is
for (a flicker, a fade, a hide), so a scene cannot pass vacuously.

A mismatch is an operand-order or read difference in render_feed.cc: find
it, never loosen the comparison.
"""
import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine import host_loop, hull_visibility  # noqa: E402
from engine.appc import glow_maps, native_render_feed as nrf  # noqa: E402
from engine.appc.ships import ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (  # noqa: E402
    CloakingSubsystem, PowerSubsystem)
from tests.helpers import render_feed_diff as rd  # noqa: E402
from tests.helpers import render_feed_oracle as oracle  # noqa: E402

DT = rd.DT
DURATION = 0.5          # a short cloak transition: 30 frames


@pytest.fixture(autouse=True)
def _native_on(monkeypatch):
    """These tests are about the native path: the switch on whatever the
    environment says (the =0 run of this file still proves the native
    items)."""
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "1")
    nrf.reset_counts()
    nrf.reset_seen()
    yield
    nrf.reset_counts()
    nrf.reset_seen()


class _Session:
    def __init__(self):
        self.ship_instances = {}
        self.ship_running_lights = {}
        self.ship_running_light_specs = {}
        self.scope_hidden = set()


def _ship(session, name, iid, cloak=False, power=True, lit=True,
          phase=None):
    s = ShipClass_Create(name)
    if cloak:
        c = CloakingSubsystem("Cloak")
        c._transition_duration = DURATION
        s.SetCloakingSubsystem(c)
    if power:
        p = PowerSubsystem("Power Plant")
        p.SetMaxCondition(1000.0)
        p.SetCondition(1000.0)
        p.SetDisabledPercentage(0.5)
        s.SetPowerSubsystem(p)
    session.ship_instances[s] = iid
    if lit:
        session.ship_running_lights[iid] = (
            phase if phase is not None else 37.0 * iid + 0.123)
    return s


def _advance(cloak):
    """The subsystem stage's transition clock, by hand: one frame, then the
    snap at the end of a transition."""
    if cloak.IsCloaking() or cloak.IsDecloaking():
        cloak._transition_elapsed = cloak._transition_elapsed + DT
        if cloak._transition_elapsed >= cloak._transition_duration:
            if cloak.IsCloaking():
                cloak._cloak_state = cloak.CLOAK_CLOAKED
            else:
                cloak._cloak_state = cloak.CLOAK_DECLOAKED
            cloak._transition_elapsed = 0.0


def _ok(scene, frames, expect_python=0):
    diff = rd.run(scene, frames, expect_python=expect_python)
    assert diff is None, diff


class _Watch:
    """Records what the renderer received, to prove a scene exercised what
    it is for. Both arms call it (reference first): `levels` / `cloaks`
    hold the native arm's, one entry per frame."""

    def __init__(self, monkeypatch):
        self._levels = []
        self._cloaks = []
        orig = rd.Recorder.__getattr__

        def spy(rec, name):
            f = orig(rec, name)
            if name == "set_running_light_levels":
                return lambda lv: (self._levels.append(list(lv)), f(lv))
            if name == "set_cloak_ships":
                return lambda cl: (self._cloaks.append(list(cl)), f(cl))
            return f
        monkeypatch.setattr(rd.Recorder, "__getattr__", spy)

    @property
    def levels(self):
        return self._levels[1::2]

    @property
    def cloaks(self):
        return self._cloaks[1::2]


# ── Scenes ───────────────────────────────────────────────────────────────────

def test_cloak_decloak_instant_decloak_player_and_enemy(monkeypatch):
    w = _Watch(monkeypatch)
    s = _Session()
    player = _ship(s, "Player", 1, cloak=True)
    enemy = _ship(s, "Enemy", 2, cloak=True)
    _ship(s, "Plain", 3)
    cloaks = [player.GetCloakingSubsystem(), enemy.GetCloakingSubsystem()]

    def beat(f):
        for c in cloaks:
            _advance(c)
        if f == 2:
            for c in cloaks:
                c.StartCloaking()
        if f == 45:
            for c in cloaks:
                c.StopCloaking()
        if f == 55:                        # mid-decloak
            for c in cloaks:
                c.InstantDecloak()
        if f == 60:
            enemy.GetCloakingSubsystem().InstantCloak()
    _ok(rd.Scene(s, player=player, beat=beat), 70)
    # The fade ran (a fractional shell and a dimmed light); fully cloaked,
    # the player keeps its shell and the enemy is not pushed.
    assert any(0.0 < fr < 1.0 for cl in w.cloaks for _i, fr in cl)
    assert w.cloaks[40] == [(1, 1.0)]
    assert any(0.0 < lv < 1.0 for row in w.levels for i, lv in row if i == 1)


def test_running_lights_through_power_disable_and_destroy(monkeypatch):
    w = _Watch(monkeypatch)
    s = _Session()
    ship = _ship(s, "Lit", 4)
    power = ship.GetPowerSubsystem()

    def beat(f):
        if f == 10:
            power.SetCondition(100.0)       # disabled: the flicker
        if f == 30:
            power.SetCondition(0.0)         # destroyed: dark
    _ok(rd.Scene(s, beat=beat), 40)
    lv = [row[0][1] for row in w.levels]
    assert lv[0] == 1.0 and lv[-1] == 0.0
    assert any(0.0 < x < 1.0 for x in lv[10:30])


def test_cloak_fade_on_a_lit_ship(monkeypatch):
    w = _Watch(monkeypatch)
    s = _Session()
    ship = _ship(s, "Fader", 5, cloak=True)
    ship.GetPowerSubsystem().SetCondition(100.0)    # flicker AND fade
    c = ship.GetCloakingSubsystem()

    def beat(f):
        _advance(c)
        if f == 1:
            c.StartCloaking()
    _ok(rd.Scene(s, beat=beat), 36)
    assert any(0.0 < row[0][1] < 0.5 for row in w.levels)


def test_disable_glow_alpha_maps_one_ship_then_global(monkeypatch):
    w = _Watch(monkeypatch)
    s = _Session()
    a = _ship(s, "A", 6)
    _ship(s, "B", 7)

    def beat(f):
        if f == 5:
            a.DisableGlowAlphaMaps()
        if f == 10:
            glow_maps.enable_object(a)
        if f == 15:
            a.DisableGlowAlphaMaps()
        if f == 20:
            App.g_kLODModelManager.SetGlowMapsEnabled(0)
        if f == 25:
            App.g_kLODModelManager.SetGlowMapsEnabled(1)   # clears A's too
    try:
        _ok(rd.Scene(s, beat=beat), 30)
    finally:
        App.g_kLODModelManager.SetGlowMapsEnabled(1)
    by_frame = [dict(row) for row in w.levels]
    assert by_frame[6] == {6: 0.0, 7: 1.0}
    assert by_frame[11] == {6: 1.0, 7: 1.0}
    assert by_frame[21] == {6: 0.0, 7: 0.0}
    assert by_frame[26] == {6: 1.0, 7: 1.0}


def test_dying_and_dead_ships(monkeypatch):
    w = _Watch(monkeypatch)
    s = _Session()
    dying = _ship(s, "Dying", 8, cloak=True)
    dead = _ship(s, "Dead", 9)
    timed = _ship(s, "Timed", 10)

    def beat(f):
        if f == 3:
            dying.SetDying(1)
        if f == 6:
            dead.SetDead(1)
        if f == 9:
            timed.SetLifeTime(3.0)
    _ok(rd.Scene(s, beat=beat), 12)
    assert dict(w.levels[-1]) == {8: 0.0, 9: 0.0, 10: 0.0}


def test_other_hides_scope_and_spv(monkeypatch):
    """Warp and bridge hides darken the lights; a scope-hidden ship is
    neither cloaked nor lit; the SPV-previewed ship takes the Python path
    for its running lights (spec §6 call 10), every other ship native."""
    s = _Session()
    warp = _ship(s, "Warp", 11, cloak=True)
    _ship(s, "Bridge", 12)
    scoped = _ship(s, "Scoped", 13, cloak=True)
    spv = _ship(s, "Previewed", 14, cloak=True)
    s.scope_hidden.add(13)
    for c in (warp, scoped, spv):
        c.GetCloakingSubsystem().StartCloaking()

    def hides(_f):
        hull_visibility.hide(11, "warp")
        hull_visibility.hide(12, "bridge")
        hull_visibility.hide(14, "spv")
    _ok(rd.Scene(s, player=spv, hides=hides), 5, expect_python=1)


def test_getter_overriding_cloak_class_runs_python():
    class ModCloak(CloakingSubsystem):
        def GetTransitionFraction(self):
            return 0.25

    s = _Session()
    mod = ShipClass_Create("Mod")
    c = ModCloak("Mod Cloak")
    mod.SetCloakingSubsystem(c)
    s.ship_instances[mod] = 15
    s.ship_running_lights[15] = 1.5
    _ship(s, "Stock", 16, cloak=True)
    # The mod ship: Python for both items; the stock ship native.
    _ok(rd.Scene(s), 4, expect_python=2)


def test_rowless_ship_runs_python():
    class Duck:
        def GetCloakingSubsystem(self):
            return None

        def GetPowerSubsystem(self):
            return None

        def IsDying(self):
            return 0

        def IsDead(self):
            return 0

    s = _Session()
    s.ship_instances[Duck()] = 17
    s.ship_running_lights[17] = 2.0
    _ship(s, "Stock", 18)
    _ok(rd.Scene(s), 3, expect_python=2)


def test_switch_off_runs_python_and_counts_nothing(monkeypatch):
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "0")
    s = _Session()
    ship = _ship(s, "Off", 19, cloak=True)
    ship.GetCloakingSubsystem().StartCloaking()
    rec = rd.Recorder()
    hull_visibility.begin_frame()
    with rd._game_time(1.0):
        fr = host_loop._push_cloak_refraction(rec, s, None)
        host_loop._push_running_lights(rec, s, cloak_fracs=fr)
    ref = rd.Recorder()
    hull_visibility.begin_frame()
    with rd._game_time(1.0):
        oracle.push_cloak_refraction(ref, s, None)
        oracle.push_running_lights(ref, s)
    assert rec.calls == ref.calls
    assert all(v == 0 for c in nrf.counts().values() for v in c.values())


def test_item_getters_cover_the_python_bodies():
    """Spec §6 call 9: every method an item's Python body calls is in its
    getter list (parsed from the bodies, not remembered)."""
    import ast
    import inspect

    from engine.appc import running_lights, subsystem_glow

    def called(fn):
        tree = ast.parse(inspect.getsource(fn).lstrip())
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and \
                    isinstance(node.func, ast.Attribute) and \
                    node.func.attr[:1].isupper():
                out.add(node.func.attr)
            if isinstance(node, ast.Call) and \
                    isinstance(node.func, ast.Name) and \
                    node.func.id == "getattr" and \
                    isinstance(node.args[1], ast.Constant):
                out.add(node.args[1].value)
        return out

    cloak = called(host_loop._cloak_decision_python)
    running = (called(host_loop._running_level_python)
               | called(running_lights.level_for)
               | called(subsystem_glow.glow_state))
    assert cloak <= set(nrf.ITEM_GETTERS["cloak"]), cloak
    assert running <= set(nrf.ITEM_GETTERS["running_lights"]), running
