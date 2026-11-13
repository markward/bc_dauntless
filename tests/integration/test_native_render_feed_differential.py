"""The native render feed's items are bit-exact with the frozen Python
(native App layer, Stage 2; spec docs/superpowers/specs/
2026-11-12-native-app-stage2-render-feed-design.md §3 A to D, §4): the
cloak and running-light items (Task 4), the ship render feed (Task 5, the
"ships" scenes below, run by render_feed_diff.run_ships), the subsystem
glow controller (Task 6, the "glow" scenes, run_ships with glow controllers
added by render_feed_diff.add_glow) and the subsystem emitter lights
(Task 7, the "emitters" scenes at the bottom, run by
render_feed_diff.run_emitters through native_combat.torpedo_feed).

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
    _IIDS.clear()
    yield
    nrf.reset_counts()
    nrf.reset_seen()
    _IIDS.clear()


# Real render instance ids, as production hands the items (an InstanceId
# object, compared by identity). Default-constructed: all share index and
# generation, so only identity tells them apart. Scenes name them by an int
# label; `_iid(label)` is the object, `_lab(iid)` the label back.
_IIDS: dict = {}


def _iid(label):
    if label not in _IIDS:
        _IIDS[label] = _h.InstanceId()
    return _IIDS[label]


def _lab(iid):
    for label, obj in _IIDS.items():
        if obj is iid:
            return label
    raise KeyError(iid)


class _Session:
    def __init__(self):
        self.ship_instances = {}
        self.ship_running_lights = {}
        self.ship_running_light_specs = {}
        self.scope_hidden = set()


def _ship(session, name, label, cloak=False, power=True, lit=True,
          phase=None):
    iid = _iid(label)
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
            phase if phase is not None else 37.0 * label + 0.123)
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
    hold the native arm's, one entry per frame, iids as their labels
    (each entry checked to be the scene's own InstanceId object)."""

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
        return [[(_lab(i), v) for i, v in row] for row in self._levels[1::2]]

    @property
    def cloaks(self):
        return [[(_lab(i), v) for i, v in row] for row in self._cloaks[1::2]]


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
    s.scope_hidden.add(_iid(13))
    for c in (warp, scoped, spv):
        c.GetCloakingSubsystem().StartCloaking()

    def hides(_f):
        hull_visibility.hide(_iid(11), "warp")
        hull_visibility.hide(_iid(12), "bridge")
        hull_visibility.hide(_iid(14), "spv")
    _ok(rd.Scene(s, player=spv, hides=hides), 5, expect_python=1)


def test_getter_overriding_cloak_class_runs_python():
    class ModCloak(CloakingSubsystem):
        def GetTransitionFraction(self):
            return 0.25

    s = _Session()
    mod = ShipClass_Create("Mod")
    c = ModCloak("Mod Cloak")
    mod.SetCloakingSubsystem(c)
    s.ship_instances[mod] = _iid(15)
    s.ship_running_lights[_iid(15)] = 1.5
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
    duck = Duck()
    duck.GetName = lambda: "Duck"
    s.ship_instances[duck] = _iid(17)
    s.ship_running_lights[_iid(17)] = 2.0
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

    from engine.appc import ship_death
    from engine.systems import frames

    ships = (called(host_loop._ship_render_python)
             | called(host_loop._emissive_scale_for)
             | called(ship_death._out_of_action)
             | called(frames.containing_set))
    assert ships <= set(nrf.ITEM_GETTERS["ships"]), ships
    assert "GetScale" in ships and "GetContainingSet" in ships
    cloak = called(host_loop._cloak_decision_python)
    running = (called(host_loop._running_level_python)
               | called(running_lights.level_for)
               | called(subsystem_glow.condition_state))
    assert cloak <= set(nrf.ITEM_GETTERS["cloak"]), cloak
    assert running <= set(nrf.ITEM_GETTERS["running_lights"]), running


# ── Item A: the ship render feed (Task 5) ───────────────────────────────────

from engine.appc import native_combat  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.appc.sets import SetClass_Create  # noqa: E402
from engine.systems import frames as _frames  # noqa: E402


@pytest.fixture
def make_iid():
    """Real (model-0) render instances: the native arm applies to them."""
    made = []

    def make():
        iid = _h.create_instance(0)
        made.append(iid)
        return iid
    yield make
    for iid in made:
        _h.render_feed_forget(iid)
        _h.destroy_instance(iid)


class _NativeLog:
    """The native arm's pushes, one {iid key: [op]} per frame."""

    def __init__(self, monkeypatch):
        self.frames = []
        orig = rd._ship_arm

        def spy(scene, frame, native):
            got = orig(scene, frame, native)
            if native:
                self.frames.append(got[0])
            return got
        monkeypatch.setattr(rd, "_ship_arm", spy)

    def ops(self, frame, iid, kind):
        return [op for op in self.frames[frame].get(rd._key(iid), ())
                if op[0] == kind]


def _ships_ok(scene, frames, expect_python=0, glow_python=0):
    diff = rd.run_ships(scene, frames, expect_python=expect_python,
                        glow_python=glow_python)
    assert diff is None, diff


def test_ships_set_scale_mid_run(monkeypatch, make_iid):
    """E1M2's SetScale(3) rocks: a mid-mission scale shows (the sim source
    is re-pushed with the new scale), the player's hull-discharge boost."""
    log = _NativeLog(monkeypatch)
    a, b = ShipClass_Create("A"), ShipClass_Create("B")
    ia, ib = make_iid(), make_iid()
    scene = rd.ShipScene({a: ia, b: ib}, player=a, hd_boost=1.37)

    def beat(f):
        if f == 5:
            b.SetScale(3.0)
        if f == 10:
            a.SetScale(0.25)
    scene.beat = beat
    _ships_ok(scene, 14)
    assert log.ops(0, ia, "emissive") == [("emissive", (1.37).hex())]
    assert log.ops(5, ib, "sim_source")[0][3] == (0.5 * 3.0).hex()
    assert log.ops(10, ia, "sim_source")[0][3] == (0.5 * 0.25).hex()
    assert log.frames[7] == {}, "a steady frame pushes nothing"


def test_ships_dying_and_dead(monkeypatch, make_iid):
    log = _NativeLog(monkeypatch)
    dying, dead, timed = (ShipClass_Create(n)
                          for n in ("Dying", "Dead", "Timed"))
    ids = [make_iid() for _ in range(3)]
    scene = rd.ShipScene(dict(zip((dying, dead, timed), ids)))

    def beat(f):
        if f == 3:
            dying.SetDying(1)
        if f == 6:
            dead.SetDead(1)
        if f == 9:
            timed.SetLifeTime(3.0)
    scene.beat = beat
    _ships_ok(scene, 12)
    for frame, iid in ((3, ids[0]), (6, ids[1]), (9, ids[2])):
        assert log.ops(frame, iid, "emissive") == [
            ("emissive", (0.0).hex())]


def test_ships_disable_glow_alpha_maps(monkeypatch, make_iid):
    log = _NativeLog(monkeypatch)
    a, b = ShipClass_Create("A"), ShipClass_Create("B")
    ia, ib = make_iid(), make_iid()
    scene = rd.ShipScene({a: ia, b: ib})

    def beat(f):
        if f == 2:
            a.DisableGlowAlphaMaps()
        if f == 4:
            glow_maps.enable_object(a)
        if f == 6:
            App.g_kLODModelManager.SetGlowMapsEnabled(0)
        if f == 8:
            App.g_kLODModelManager.SetGlowMapsEnabled(1)
    scene.beat = beat
    try:
        _ships_ok(scene, 10)
    finally:
        App.g_kLODModelManager.SetGlowMapsEnabled(1)
    zero, one = ("emissive", (0.0).hex()), ("emissive", (1.0).hex())
    assert log.ops(2, ia, "emissive") == [zero] and not log.ops(2, ib, "emissive")
    assert log.ops(4, ia, "emissive") == [one]
    assert log.ops(6, ib, "emissive") == [zero]
    assert log.ops(8, ia, "emissive") == [one]


@pytest.fixture
def two_regions(monkeypatch):
    """Two sets of one star system's frame (anchors 1000 GU apart), the
    viewed one switchable: frames.frame_of and viewing_set patched (the
    region maps are BC content)."""
    v = SetClass_Create()
    s = SetClass_Create()
    App.g_kSetManager.AddSet(v, "RfdView")
    App.g_kSetManager.AddSet(s, "RfdSibling")
    anchors = {id(v): (100.0, 0.0, 0.0), id(s): (1100.0, -5.0, 2.5)}
    real_frame_of = _frames.frame_of

    def frame_of(pSet):
        a = anchors.get(id(pSet))
        if a is None:
            return real_frame_of(pSet)
        return _frames.Frame(("system", "Rfd"), a)
    view = [v]
    monkeypatch.setattr(_frames, "frame_of", frame_of)
    monkeypatch.setattr(_frames, "viewing_set", lambda: view[0])
    try:
        yield v, s, view
    finally:
        App.g_kSetManager._sets.pop("RfdView", None)
        App.g_kSetManager._sets.pop("RfdSibling", None)


def test_ships_set_change_moves_the_view_offset(monkeypatch, make_iid,
                                               two_regions):
    log = _NativeLog(monkeypatch)
    v, s, view = two_regions
    here, there = ShipClass_Create("Here"), ShipClass_Create("There")
    v.AddObjectToSet(here, "Here")
    s.AddObjectToSet(there, "There")
    ih, it = make_iid(), make_iid()
    scene = rd.ShipScene({here: ih, there: it}, player=here)

    def beat(f):
        if f == 4:
            s.RemoveObjectFromSet("There")
            v.AddObjectToSet(there, "There")
        if f == 8:
            view[0] = s                     # the viewed set changes
    scene.beat = beat
    _ships_ok(scene, 12)
    off = tuple(x.hex() for x in (1000.0, -5.0, 2.5))
    zero = tuple(x.hex() for x in (0.0, 0.0, 0.0))
    back = tuple(x.hex() for x in (-1000.0, 5.0, -2.5))
    assert log.ops(0, it, "sim_source")[0][4] == off
    assert log.ops(4, it, "sim_source")[0][4] == zero
    assert log.ops(8, ih, "sim_source")[0][4] == back


def test_ships_player_interpolation_toggles(monkeypatch, make_iid):
    """Manually flown (live), a cutscene (interpolated), back, then a helm
    order (GetAI: interpolated)."""
    log = _NativeLog(monkeypatch)
    player, other = ShipClass_Create("P"), ShipClass_Create("O")
    ip, io = make_iid(), make_iid()

    def interpolated(f):
        if f < 3:
            return None
        return f < 6 or f >= 9
    scene = rd.ShipScene({player: ip, other: io}, player=player,
                         interpolated=interpolated)
    _ships_ok(scene, 12)
    assert log.ops(0, ip, "live") == [("live", True)]
    assert log.ops(3, ip, "live") == [("live", False)]
    assert log.ops(6, ip, "live") == [("live", True)]
    assert log.ops(9, ip, "live") == [("live", False)]
    assert not any(log.ops(f, io, "live") for f in range(12))


def test_ships_warp_hide_stays(monkeypatch, make_iid):
    """The warp-transit hide (Task 1) is still recorded for every ship but
    the player in the viewed set."""
    from engine import warp_vfx

    class _Warp:
        def is_active(self):
            return True

        def streak_intensity(self):
            return 1.0
    monkeypatch.setattr(warp_vfx, "get", lambda: _Warp())
    player, other = ShipClass_Create("P"), ShipClass_Create("O")
    ip, io = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, other: io}, player=player)
    _ships_ok(scene, 3)
    assert scene.nat.warp_hidden_iids == {io}


def test_ships_getter_overriding_class_runs_python(make_iid):
    class ModShip(ShipClass):
        def GetScale(self):
            return 2.0

    mod = ModShip()
    stock = ShipClass_Create("Stock")
    scene = rd.ShipScene({mod: make_iid(), stock: make_iid()})
    _ships_ok(scene, 4, expect_python=1)


def test_ships_spv_player_runs_python(make_iid):
    """Spec §6 call 10: the SPV's previewed player takes the Python path."""
    player, other = ShipClass_Create("P"), ShipClass_Create("O")
    ip = make_iid()
    scene = rd.ShipScene({player: ip, other: make_iid()}, player=player,
                         python_iids=(ip,))
    _ships_ok(scene, 4, expect_python=1)


def test_ships_switch_off_runs_python_and_counts_nothing(monkeypatch,
                                                        make_iid):
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "0")
    a = ShipClass_Create("A")
    scene = rd.ShipScene({a: make_iid()}, player=a)
    ref = rd._ship_arm(scene, 0, native=False)
    got = rd._ship_arm(scene, 0, native=True)
    assert ref == got
    assert all(v == 0 for v in nrf.counts()["ships"].values())
    assert _h.render_feed_ships_cached() == 0


class _Renderer:
    def destroy_instance(self, iid):
        _h.destroy_instance(iid)


def test_reused_iid_pushes_first_frame(monkeypatch, make_iid):
    """A ship removed by the production path and a new ship realized on
    the freed instance slot: its emissive scale and sim source are pushed
    on its first frame, and the native cache keeps nothing of the old."""
    log = _NativeLog(monkeypatch)
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "RfdReuse")
    try:
        old = ShipClass_Create("Old")
        pSet.AddObjectToSet(old, "Old")
        i_old = _h.create_instance(0)
        scene = rd.ShipScene({old: i_old})
        rd.ship_pushes(scene, 0)
        assert rd.ship_pushes(scene, 1) == {}
        assert _h.render_feed_ships_cached() == 1
        sess = scene.nat
        sess.ship_glow_controllers = {}
        for name in ("ship_articulation", "ship_emitters",
                     "ship_running_lights", "ship_running_light_specs",
                     "slot_bindings"):
            setattr(sess, name, {})
        sess.scope_hidden = set()
        host_loop.teardown_set_objects(sess, pSet, _Renderer())
        assert old not in scene.ship_instances
        assert _h.render_feed_ships_cached() == 0
        new = ShipClass_Create("New")
        i_new = make_iid()
        assert i_new.index == i_old.index, "premise: the slot is reused"
        scene.ship_instances[new] = i_new
        host_loop._mark_sim_source(sess, new, i_new, 0.5)
        got = rd.ship_pushes(scene, 2)
        ops = [op[0] for op in got[rd._key(i_new)]]
        assert ops[:2] == ["emissive", "sim_source"], ops
    finally:
        App.g_kSetManager._sets.pop("RfdReuse", None)


def test_row_unregister_forgets_cache(monkeypatch, make_iid):
    """A mirror row dropped mid-life (native_combat._drop): the native
    cache forgets its iid at the unregister, the ship takes the Python path
    and, its path having changed, pushes afresh (spec §6 call 8)."""
    log = _NativeLog(monkeypatch)
    a, b = ShipClass_Create("A"), ShipClass_Create("B")
    ia, ib = make_iid(), make_iid()
    scene = rd.ShipScene({a: ia, b: ib})
    rd.ship_pushes(scene, 0)
    assert _h.render_feed_ships_cached() == 2
    native_combat._drop(a)
    assert _h.render_feed_ships_cached() == 1
    got = rd.ship_pushes(scene, 1)
    ops = [op[0] for op in got[rd._key(ia)]]
    # The reset puts the live flag back to the native default; the Python
    # path then pushes everything once.
    assert ops == ["live", "emissive", "sim_source", "track"], ops
    assert rd._key(ib) not in got
    assert nrf.counts()["ships"]["path_changes"] == 1


def test_ships_row_the_binding_keeps_rejecting_resets_once(monkeypatch,
                                                         make_iid,
                                                         two_regions):
    """A ship whose row render_feed_ships rejects every frame (here: its
    set missing from the frames table, FramesUnanswerable). Its first
    native attempt after a Python frame resets it once, counted (spec §6
    call 8); every later rejected frame neither resets nor counts, so the
    Python path pushes nothing on a steady frame."""
    v, s, _view = two_regions
    here, there = ShipClass_Create("Here"), ShipClass_Create("There")
    v.AddObjectToSet(here, "Here")
    s.AddObjectToSet(there, "There")
    ih, it = make_iid(), make_iid()
    scene = rd.ShipScene({here: ih, there: it}, player=here)
    real = native_combat._beam_frames
    lost = native_combat._slot_of(s)
    monkeypatch.setattr(native_combat, "_beam_frames", lambda: {
        k: f for k, f in real().items() if k != lost})
    pushes = [rd.ship_pushes(scene, f) for f in range(6)]
    # Frame 0: first sight, every value pushed once by the Python path.
    assert [op[0] for op in pushes[0][rd._key(it)]][:2] == [
        "emissive", "sim_source"]
    # Frame 1: the one reset (the live default, then everything again).
    assert [op[0] for op in pushes[1][rd._key(it)]] == [
        "live", "emissive", "sim_source", "track"]
    for f in range(2, 6):
        assert rd._key(it) not in pushes[f], (f, pushes[f])
    c = nrf.counts()["ships"]
    assert c["path_changes"] == 1, c
    assert c["python_ships"] == 6 and c["native_ships"] == 6, c


def test_real_instance_ids_keep_identity():
    """Production iids are `_dauntless_host.InstanceId` objects compared by
    identity (hull_visibility, set_cloak_ships, the session dicts key on
    them). With the switch on, both items run natively and hand back the
    caller's ORIGINAL objects. Default-constructed ids all share index and
    generation, so only identity can tell them apart."""
    s = _Session()
    player = _ship(s, "Player", 0, cloak=True)
    enemy = _ship(s, "Enemy", 1, cloak=True)
    _ship(s, "Lit", 2)
    ids = [_iid(0), _iid(1), _iid(2)]
    assert ids[0] is not ids[1] and ids[0].index == ids[1].index
    player.GetCloakingSubsystem().InstantCloak()
    enemy.GetCloakingSubsystem().InstantCloak()
    rec = rd.Recorder()
    calls = {}
    rec.set_cloak_ships = lambda cl: calls.__setitem__("cloak", list(cl))
    rec.set_running_light_levels = \
        lambda lv: calls.__setitem__("levels", list(lv))
    rec.set_running_light_dials = lambda *a: None
    hull_visibility.begin_frame()
    with rd._game_time(5.0):
        fracs = host_loop._push_cloak_refraction(rec, s, player)
        host_loop._push_running_lights(rec, s, cloak_fracs=fracs)
    assert len(calls["cloak"]) == 1 and calls["cloak"][0][0] is ids[0]
    assert calls["cloak"][0][1] == 1.0
    assert set(map(id, hull_visibility.hidden_for("cloak"))) == \
        {id(ids[0]), id(ids[1])}
    assert set(map(id, fracs)) == {id(ids[0]), id(ids[1])}
    got = calls["levels"]
    assert [i for i, _lv in got] == ids and all(
        a is b for (a, _l), b in zip(got, ids))
    assert [lv for _i, lv in got] == [0.0, 0.0, 1.0]
    c = nrf.counts()
    assert c["cloak"] == {"native_ships": 3, "python_ships": 0,
                          "path_changes": 0}
    assert c["running_lights"] == {"native_ships": 3, "python_ships": 0,
                                   "path_changes": 0}


# ── Item B: the subsystem glow controller (Task 6) ──────────────────────────

from engine import dev_light_preview  # noqa: E402
from engine.appc import subsystem_glow  # noqa: E402
from engine.appc import subsystems as _ss  # noqa: E402
from engine.appc import weapon_subsystems as _ws  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402

_SPHERE = {"shape": "Sphere", "position": (0.0, 0.0, 0.0), "radius": (0.5,)}


def _healthy(sub):
    sub.SetMaxCondition(100.0)
    sub.SetCondition(100.0)
    sub.SetDisabledPercentage(0.5)
    return sub


def _glow_ship(name, phasers=False):
    """A ship with an impulse engine (a boost region), two warp nacelles
    (warp regions) and a sensor array; `phasers` adds a phaser system with
    two banks (regions on the system: WeaponSystem's aggregate IsDisabled,
    and on one bank). Every region subsystem at 100 of 100, disabled at
    50%."""
    s = ShipClass_Create(name)
    ies = _healthy(_ss.ImpulseEngineSubsystem("Impulse"))
    ies.SetMaxSpeed(6.0)
    s.SetImpulseEngineSubsystem(ies)
    warp = _ss.WarpEngineSubsystem("Warp")
    s.SetWarpEngineSubsystem(warp)
    for n in ("Port Nacelle", "Star Nacelle"):
        warp.AddChildSubsystem(_healthy(_ss.ShipSubsystem(n)))
    s.SetSensorSubsystem(_healthy(_ss.SensorSubsystem("Sensors")))
    if phasers:
        ph = _healthy(_ws.PhaserSystem("Phasers"))
        s.SetPhaserSystem(ph)
        for n in ("Bank 1", "Bank 2"):
            ph.AddChildSubsystem(_healthy(_ws.PhaserBank(n)))
    return s


def _region_subs(ship):
    """{kind: subsystem} of `ship`'s glow regions."""
    warp = ship.GetWarpEngineSubsystem()
    out = {"impulse": ship.GetImpulseEngineSubsystem(),
           "warp": warp.GetChildSubsystem(0),
           "warp2": warp.GetChildSubsystem(1),
           "sensors": ship.GetSensorSubsystem()}
    ph = ship.GetPhaserSystem()
    if ph is not None and ph.GetNumChildSubsystems():
        out["phasers"] = ph
        out["bank"] = ph.GetChildSubsystem(0)
    return out


def _add_glow(scene, ship):
    """The ship's glow controller in both arms: one sphere region on each
    of its region subsystems."""
    subs = {id(s) for s in _region_subs(ship).values()}
    return rd.add_glow(scene, ship,
                       lambda sub: [_SPHERE] if id(sub) in subs else [])


def _glow_ops(log, frame, iid, kind=None):
    return [op for op in log.frames[frame].get((rd._key(iid), "glow"), ())
            if kind is None or op[0] == kind]


def _region_idx(ctrl, sub):
    return [r["idx"] for r in ctrl._regions if r["sub"] is sub][0]


@pytest.mark.parametrize("kind", ["impulse", "warp", "sensors"])
def test_glow_damage_flicker_disabled_destroyed(monkeypatch, make_iid, kind):
    """Each region kind, on the player and on an AI ship: healthy, a hit
    (the damage flicker starts), a second hit inside the window (extends
    it, phase kept), disabled, destroyed."""
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, ai: ia}, player=player)
    cp, ca = _add_glow(scene, player), _add_glow(scene, ai)
    subs = [_region_subs(player)[kind], _region_subs(ai)[kind]]

    def beat(f):
        for sub in subs:
            if f == 5:
                sub.SetCondition(90.0)
            if f == 8:
                sub.SetCondition(85.0)
            if f == 20:
                sub.SetCondition(40.0)
            if f == 30:
                sub.SetCondition(0.0)
    scene.beat = beat
    _ships_ok(scene, 40)
    idx = _region_idx(cp, subs[0])
    t = lambda f: scene.t0 + f * rd.DT  # noqa: E731
    dims = lambda f: [op for op in _glow_ops(log, f, ip, "glow_dim")  # noqa
                      if op[1] == idx]
    assert dims(5) == [("glow_dim", idx, (0.0).hex(), t(5).hex(),
                        (1.0).hex())], "the hit starts the flicker"
    assert dims(8) == [], "a second hit extends it, phase kept"
    assert dims(20) == [("glow_dim", idx, (0.0).hex(), t(20).hex(),
                         (1.0).hex())]
    assert dims(30) == [("glow_dim", idx, (0.0).hex(), t(30).hex(),
                         (0.0).hex())]
    ai_frames = [f for f in range(40) if _glow_ops(log, f, ia, "glow_dim")]
    assert ai_frames and ai_frames[0] == 0 and len(ai_frames) >= 4
    assert subs[1].IsDestroyed()


def test_glow_damage_window_extends_then_ends(monkeypatch, make_iid):
    """Two small hits: the second ADDS its time to what is left, so the
    flicker ends at first hit + both windows (not second hit + its own),
    on the player and an AI ship, every region kind."""
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, ai: ia}, player=player)
    cp = _add_glow(scene, player)
    _add_glow(scene, ai)
    subs = [sub for ship in (player, ai)
            for k, sub in _region_subs(ship).items() if k != "warp2"]

    def beat(f):
        for sub in subs:
            if f == 5:
                sub.SetCondition(99.5)      # 0.5%: 0.5 s
            if f == 20:
                sub.SetCondition(99.0)      # +0.5 s, from the window's end
    scene.beat = beat
    _ships_ok(scene, 80)
    idx = _region_idx(cp, player.GetSensorSubsystem())
    ends = [f for f in range(21, 80)
            for op in _glow_ops(log, f, ip, "glow_dim") if op[1] == idx]
    assert ends and ends[0] in (65, 66), ends
    assert _glow_ops(log, ends[0], ip, "glow_dim")[0][2:] == (
        (1.0).hex(), (-1.0).hex(), (0.0).hex())


def test_glow_power_off_and_radiation_outage(monkeypatch, make_iid):
    """Mark's ruling 2026-11-13 (unpowered subsystems go dark): the
    player's sensor slider at 0.0, the AI's impulse engine at 0.0 (its
    regions on the engine itself) and a radiation outage on the AI's warp
    system (regions on its nacelles: the parent rule) take those regions
    OFFLINE, the destroyed look, natively as in the oracle; a hit while
    offline shows no damage flicker; partial power and the outage cleared
    bring them back. TurnOff alone (IsOn) changes nothing."""
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, ai: ia}, player=player)
    cp = _add_glow(scene, player)
    ca = _add_glow(scene, ai)
    sensors = player.GetSensorSubsystem()
    imp = ai.GetImpulseEngineSubsystem()
    warp = ai.GetWarpEngineSubsystem()
    seen = []

    def beat(f):
        if f == 3:
            sensors.TurnOff()
        if f == 5:
            sensors.SetPowerPercentageWanted(0.0)
            imp.SetPowerPercentageWanted(0.0)
            warp._radiation_out = True
        if f == 7:
            sensors.SetCondition(90.0)      # a hit while offline
            seen.append(subsystem_glow.glow_state(
                _region_subs(ai)["warp"]))
        if f == 12:
            sensors.SetPowerPercentageWanted(1.0)
            imp.SetPowerPercentageWanted(0.5)
            warp._radiation_out = False
    scene.beat = beat
    _ships_ok(scene, 16)
    assert seen == [subsystem_glow.OFFLINE], "the outage reaches the pods"
    idx = _region_idx(cp, sensors)
    t = lambda f: scene.t0 + f * rd.DT  # noqa: E731
    dims = lambda f: [op for op in _glow_ops(log, f, ip, "glow_dim")  # noqa
                      if op[1] == idx]
    assert not any(_glow_ops(log, f, ip) for f in range(1, 5)), \
        "TurnOff alone changes nothing"
    assert dims(5) == [("glow_dim", idx, (0.0).hex(), t(5).hex(),
                        (0.0).hex())], "offline: the destroyed look"
    assert dims(7) == [], "no damage flicker while offline"
    ai_dims = {op[1]: op for f in range(5, 9)
               for op in _glow_ops(log, f, ia, "glow_dim")}
    for kind in ("impulse", "warp", "warp2"):
        op = ai_dims[_region_idx(ca, _region_subs(ai)[kind])]
        assert op[2] == (0.0).hex() and op[4] == (0.0).hex(), kind
    assert any(op[0] == "glow_impulse" and op[5] is False
               for f in range(5, 9) for op in _glow_ops(log, f, ia)), \
        "an offline impulse engine gets no boost"
    back = [op for f in range(12, 16) for op in _glow_ops(log, f, ia,
                                                           "glow_dim")]
    assert {op[2] for op in back} == {(1.0).hex()}, "back on"


def test_glow_phaser_bank_on_an_unpowered_phaser_system(monkeypatch,
                                                       make_iid):
    """A region on a bank and one on its phaser system: the system's
    slider at 0.0, then a radiation outage on it."""
    log = _NativeLog(monkeypatch)
    s = _glow_ship("Phasers", phasers=True)
    iid = make_iid()
    scene = rd.ShipScene({s: iid}, player=s)
    ctrl = _add_glow(scene, s)
    ph = s.GetPhaserSystem()

    def beat(f):
        if f == 3:
            ph.SetPowerPercentageWanted(0.0)
        if f == 6:
            ph.SetPowerPercentageWanted(1.25)
        if f == 9:
            ph._radiation_out = True
        if f == 12:
            ph._radiation_out = False
    scene.beat = beat
    _ships_ok(scene, 15)
    bank = _region_idx(ctrl, ph.GetChildSubsystem(0))
    dims = lambda f: [op[2] for op in _glow_ops(log, f, iid, "glow_dim")  # noqa
                      if op[1] == bank]
    assert dims(3) == [(0.0).hex()] and dims(6) == [(1.0).hex()]
    assert dims(9) == [(0.0).hex()] and dims(12) == [(1.0).hex()]


def test_glow_getter_override_of_power_runs_python(make_iid):
    """A ship whose sensor class overrides GetPowerPercentageWanted takes
    the glow's Python path (the getter gate)."""
    class ModSensors(_ss.SensorSubsystem):
        def GetPowerPercentageWanted(self):
            return 0.0

    mod, stock = _glow_ship("Mod"), _glow_ship("Stock")
    mod.SetSensorSubsystem(_healthy(ModSensors("Mod Sensors")))
    scene = rd.ShipScene({mod: make_iid(), stock: make_iid()}, player=stock)
    _add_glow(scene, mod)
    _add_glow(scene, stock)
    _ships_ok(scene, 4, glow_python=1)


def test_glow_getter_override_of_power_on_a_parent_runs_python(make_iid):
    """The parent rule reads the region subsystem's SYSTEM: a warp system
    class overriding GetPowerPercentageWanted (its nacelles carry the
    regions) takes the glow's Python path too."""
    class ModWarp(_ss.WarpEngineSubsystem):
        def GetPowerPercentageWanted(self):
            return 0.0

    mod, stock = _glow_ship("Mod"), _glow_ship("Stock")
    warp = ModWarp("Mod Warp")
    mod.SetWarpEngineSubsystem(warp)
    for n in ("Port Nacelle", "Star Nacelle"):
        warp.AddChildSubsystem(_healthy(_ss.ShipSubsystem(n)))
    scene = rd.ShipScene({mod: make_iid(), stock: make_iid()}, player=stock)
    _add_glow(scene, mod)
    _add_glow(scene, stock)
    _ships_ok(scene, 4, glow_python=1)


def test_glow_throttle_player_and_ai(monkeypatch, make_iid):
    """The player's notch (passed in) and an AI setpoint (from the mirror)
    re-base the impulse ease on each change; a full stop settles."""
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    levels = {0: 0, 4: 3, 10: 9, 20: -2, 30: 0}

    def notch(f):
        return [v for k, v in sorted(levels.items()) if k <= f][-1]
    scene = rd.ShipScene({player: ip, ai: ia}, player=player, throttle=notch)
    cp = _add_glow(scene, player)
    _add_glow(scene, ai)
    fwd = TGPoint3(0.0, 1.0, 0.0)

    def beat(f):
        if f == 2:
            ai.SetSpeed(3.0, fwd, 0)
        if f == 12:
            ai.SetSpeed(-7.5, fwd, 0)
        if f == 25:
            ai._speed_setpoint = None
    scene.beat = beat
    _ships_ok(scene, 40)
    idx = _region_idx(cp, player.GetImpulseEngineSubsystem())
    imp = lambda f, i: _glow_ops(log, f, i, "glow_impulse")  # noqa: E731
    assert imp(4, ip)[0][3] == (3.0 / 9.0).hex() and imp(4, ip)[0][1] == idx
    assert imp(20, ip)[0][3] == (2.0 / 9.0).hex()
    ai_targets = {op[3] for f in range(40) for op in imp(f, ia)}
    assert {(0.5).hex(), (1.0).hex(), (0.0).hex()} <= ai_targets


def test_glow_player_warp_envelope(monkeypatch, make_iid):
    """A cross-system warp on the player: the nacelles take the envelope's
    gain every frame, a blown nacelle drops out, one trailing 1.0 after."""
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, ai: ia}, player=player)
    cp = _add_glow(scene, player)
    _add_glow(scene, ai)
    frame = [0]

    def envelope(ship):
        f = frame[0]
        if ship is not player or not 3 <= f < 15:
            return None
        return (min(1.0, (f - 3) / 6.0), 1.0 if f == 12 else 0.0)
    monkeypatch.setattr(host_loop, "_warp_glow_envelope", envelope)
    star = _region_subs(player)["warp2"]

    def beat(f):
        frame[0] = f
        if f == 8:
            star.SetCondition(0.0)
    scene.beat = beat
    _ships_ok(scene, 20)
    port = _region_idx(cp, _region_subs(player)["warp"])
    gains = lambda f: [op for op in _glow_ops(log, f, ip, "glow_gain")  # noqa
                       if op[1] == port]
    assert gains(3) == [], "drive 0, burst 0: neutral, nothing pushed"
    assert all(gains(f) for f in range(4, 15))
    assert abs(float.fromhex(gains(12)[0][2]) - 10.0) < 1e-9, \
        "the burst reaches the ceiling"
    assert gains(15) == [("glow_gain", port, (1.0).hex(),
                          ((0.0).hex(),) * 3)], "one trailing 1.0"
    assert not any(gains(f) for f in range(16, 20))
    assert not any(_glow_ops(log, f, ia, "glow_gain") for f in range(20))


def test_glow_ai_stagger_lands_on_the_oracles_frames(monkeypatch, make_iid):
    """AI ships poll at 20 Hz staggered by instance index; with a condition
    falling every frame the native pushes land on exactly the oracle's
    frames (the differential), every ~3rd frame, at several phases."""
    log = _NativeLog(monkeypatch)
    ships = [_glow_ship("AI %d" % n) for n in range(4)]
    ids = []
    while len(ids) < 4:             # one instance per poll phase
        i = make_iid()
        if i.index % 4 not in {x.index % 4 for x in ids}:
            ids.append(i)
    scene = rd.ShipScene(dict(zip(ships, ids)))
    for s in ships:
        _add_glow(scene, s)
    fwd = TGPoint3(0.0, 1.0, 0.0)

    def beat(f):
        # A new setpoint every frame: every poll re-bases the impulse ease.
        for s in ships:
            s.SetSpeed(0.1 * f, fwd, 0)
    scene.beat = beat
    _ships_ok(scene, 30)
    phases = set()
    for iid in ids:
        frames = [f for f in range(1, 30) if _glow_ops(log, f, iid)]
        assert 8 <= len(frames) <= 11, frames
        phases.add(tuple(frames[:2]))
    assert len(phases) > 1, "the ships poll at different phases"


def test_glow_phaser_system_aggregate(monkeypatch, make_iid):
    """A region on a phaser system (WeaponSystem's IsDisabled: every bank
    disabled) and on one of its banks."""
    log = _NativeLog(monkeypatch)
    s = _glow_ship("Phasers", phasers=True)
    iid = make_iid()
    scene = rd.ShipScene({s: iid}, player=s)
    ctrl = _add_glow(scene, s)
    ph = s.GetPhaserSystem()
    b1, b2 = ph.GetChildSubsystem(0), ph.GetChildSubsystem(1)

    def beat(f):
        if f == 3:
            b1.SetCondition(40.0)
        if f == 6:
            b2.SetCondition(40.0)
        if f == 9:
            b1.SetCondition(0.0)
            b2.SetCondition(0.0)
    scene.beat = beat
    _ships_ok(scene, 12)
    sys_idx = _region_idx(ctrl, ph)
    dims = lambda f: [op for op in _glow_ops(log, f, iid, "glow_dim")  # noqa
                      if op[1] == sys_idx]
    assert dims(3) == [] and dims(6)[0][4] == (1.0).hex()
    assert dims(9)[0][4] == (0.0).hex() and ph.IsDestroyed()


def test_glow_late_mod_child_under_an_aggregate_runs_python(monkeypatch,
                                                            make_iid):
    """A mod bank class overriding IsDisabled, added under a glow region's
    phaser system AFTER the native item registered the region (a runtime
    AddChildSubsystem). render_feed.cc walks the aggregate's live children
    with the stock rule, so the controller must be class-checked again:
    from then on that ship's glow is Python, and the mod's IsDisabled is
    what dims the system (both stock banks disabled by condition, the mod
    bank healthy by condition but disabled by its override)."""
    class ModBank(_ws.PhaserBank):
        def IsDisabled(self):
            return 1

    log = _NativeLog(monkeypatch)
    s, other = _glow_ship("S", phasers=True), _glow_ship("O")
    iid, io = make_iid(), make_iid()
    scene = rd.ShipScene({s: iid, other: io}, player=s)
    ctrl = _add_glow(scene, s)
    _add_glow(scene, other)
    ph = s.GetPhaserSystem()
    _ships_ok(scene, 3)
    assert ctrl._native_reg is True
    ph.AddChildSubsystem(_healthy(ModBank("Mod Bank")))
    assert native_combat._slot_of(ph.GetChildSubsystem(2)) is not None, \
        "premise: the late child has a mirror row (else the walk falls back)"
    counts = []
    for f in range(3, 9):
        if f == 5:
            for i in range(2):
                ph.GetChildSubsystem(i).SetCondition(40.0)
        ref = rd._ship_arm(scene, f, native=False)
        nrf.reset_counts(keep_paths=True)
        got = rd._ship_arm(scene, f, native=True)
        g = nrf.counts()["glow"]
        counts.append((g["native_ships"], g["python_ships"],
                       g["path_changes"]))
        if f == 3:
            # The one path change (spec §6 call 8): a fresh Python state,
            # every region pushed once; the oracle pushes nothing.
            assert len(_glow_ops(log, f, iid, "glow_dim")) == \
                len(ctrl._regions)
            continue
        assert ref == got, "frame %d differs:\n  ref %r\n  got %r" % (
            f, ref[0], got[0])
    assert counts == [(1, 1, 1)] + [(1, 1, 0)] * 5, counts
    assert ctrl._native_reg is False
    sys_idx = _region_idx(ctrl, ph)
    assert [op for op in _glow_ops(log, 5, iid, "glow_dim")
            if op[1] == sys_idx][0][4] == (1.0).hex(), \
        "the mod's IsDisabled dims the system"


def test_glow_bare_weapon_system_runs_python(monkeypatch, make_iid):
    """A region on a bare WeaponSystem (weapon_kind 0, yet WeaponSystem's
    aggregate IsDisabled): render_feed.cc dispatches the aggregate on
    weapon_kind, so the registration check keeps that controller on the
    Python path, where all banks disabled disables it."""
    log = _NativeLog(monkeypatch)
    s, other = _glow_ship("S"), _glow_ship("O")
    generic = _healthy(_ws.WeaponSystem("Generic"))
    s.SetPhaserSystem(generic)
    for n in ("Bank 1", "Bank 2"):
        generic.AddChildSubsystem(_healthy(_ws.PhaserBank(n)))
    iid = make_iid()
    scene = rd.ShipScene({s: iid, other: make_iid()}, player=s)
    ctrl = rd.add_glow(scene, s, lambda sub: [_SPHERE] if sub is generic
                       else [])
    _add_glow(scene, other)

    def beat(f):
        if f == 2:
            for i in range(2):
                generic.GetChildSubsystem(i).SetCondition(40.0)
    scene.beat = beat
    _ships_ok(scene, 4, glow_python=1)
    assert ctrl._native_reg is False and generic.IsDisabled()
    assert _glow_ops(log, 2, iid, "glow_dim")[0][4] == (1.0).hex()


def test_glow_spv_refresh_reregisters(monkeypatch, make_iid):
    """The Ship Property Viewer's Save: refresh_ship_glow clears the
    instance's regions and builds a fresh controller; the native item
    registers the new regions and pushes them on the next frame."""
    log = _NativeLog(monkeypatch)
    s, other = _glow_ship("S"), _glow_ship("O")
    iid, io = make_iid(), make_iid()
    scene = rd.ShipScene({s: iid, other: io}, player=s)
    _add_glow(scene, s)
    _add_glow(scene, other)
    sensors = s.GetSensorSubsystem()
    refreshed = []

    def beat(f):
        if f == 4:
            sensors.SetCondition(40.0)
        if f == 6:
            # Only the sensor region, now two of them.
            host_loop.refresh_ship_glow(
                scene.nat, s, {id(sensors): [_SPHERE, _SPHERE]})
            live = scene.nat.ship_glow_controllers[iid]
            refreshed.append(live)
            from tests.helpers import render_feed_oracle as orc
            scene.ref.ship_glow_controllers[iid] = \
                orc.GlowController.from_live(live)
    scene.beat = beat
    _ships_ok(scene, 10)
    new = refreshed[0]
    assert [r["sub"] for r in new._regions] == [sensors, sensors]
    got = _glow_ops(log, 6, iid, "glow_dim")
    assert [op[1] for op in got] == [r["idx"] for r in new._regions]
    assert all(op[3] == (scene.t0 + 6 * rd.DT).hex() for op in got)
    assert nrf.counts()["glow"]["path_changes"] == 0


def test_forced_preview_runs_python(monkeypatch, make_iid):
    """Spec §6 call 10: the dev forced glow preview sends every ship's glow
    (and render feed) down the Python path while it is on; turning it off,
    then on again, is one counted path change per ship each way, each
    starting the new path from a fresh state."""
    from engine import dev_mode
    log = _NativeLog(monkeypatch)
    player, ai = _glow_ship("Player"), _glow_ship("AI")
    ip, ia = make_iid(), make_iid()
    scene = rd.ShipScene({player: ip, ai: ia}, player=player)
    _add_glow(scene, player)
    _add_glow(scene, ai)
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    try:
        dev_light_preview.set_systems_damaged(True)
        assert subsystem_glow.glow_state(None) == subsystem_glow.DISABLED
        _ships_ok(scene, 3, expect_python=2, glow_python=2)
        assert _glow_ops(log, 0, ip, "glow_dim")[0][4] == (1.0).hex(), \
            "forced: the disabled flicker"
    finally:
        dev_light_preview.reset()
    # Off: back to native, each ship's glow state reset once (fresh native
    # state: every region pushed healthy) and counted once.
    ctrl = scene.nat.ship_glow_controllers[ip]
    for f in range(3, 6):
        nrf.reset_counts(keep_paths=True)
        got = rd.ship_pushes(scene, f)
        c = nrf.counts()["glow"]
        assert (c["native_ships"], c["python_ships"]) == (2, 0)
        assert c["path_changes"] == (2 if f == 3 else 0)
        dims = [op for op in got.get((rd._key(ip), "glow"), ())
                if op[0] == "glow_dim"]
        if f == 3:
            assert len(dims) == len(ctrl._regions)
            assert all(op[2:] == ((1.0).hex(), (-1.0).hex(), (0.0).hex())
                       for op in dims)
        else:
            assert dims == []
    # On again: native -> Python resets the Python state (it still holds
    # frame 2's "disabled" as last pushed, which the renderer no longer
    # shows): every region is pushed again, once.
    try:
        dev_light_preview.set_systems_damaged(True)
        for f in range(6, 8):
            nrf.reset_counts(keep_paths=True)
            got = rd.ship_pushes(scene, f)
            c = nrf.counts()["glow"]
            assert (c["native_ships"], c["python_ships"]) == (0, 2)
            assert c["path_changes"] == (2 if f == 6 else 0)
            dims = [op for op in got.get((rd._key(ip), "glow"), ())
                    if op[0] == "glow_dim"]
            assert len(dims) == (len(ctrl._regions) if f == 6 else 0)
    finally:
        dev_light_preview.reset()


def test_glow_getter_override_runs_python(make_iid):
    """A ship whose sensor class overrides IsDisabled takes the glow's
    Python path (the getter gate over the region subsystems)."""
    class ModSensors(_ss.SensorSubsystem):
        def IsDisabled(self):
            return 1

    mod, stock = _glow_ship("Mod"), _glow_ship("Stock")
    mod.SetSensorSubsystem(_healthy(ModSensors("Mod Sensors")))
    scene = rd.ShipScene({mod: make_iid(), stock: make_iid()}, player=stock)
    _add_glow(scene, mod)
    _add_glow(scene, stock)
    _ships_ok(scene, 4, glow_python=1)


def test_glow_region_class_patched_after_first_sight(monkeypatch,
                                                     make_iid):
    """A region subsystem's class patched after the native item registered
    it (spec §6 call 8: "a class patched after first sight"): every ship
    with such a region changes path once, to Python, and the patched method
    is what decides its glow."""
    log = _NativeLog(monkeypatch)
    a, b = _glow_ship("A"), _glow_ship("B")
    ia, ib = make_iid(), make_iid()
    scene = rd.ShipScene({a: ia, b: ib}, player=a)
    _add_glow(scene, a)
    _add_glow(scene, b)
    _ships_ok(scene, 3)
    monkeypatch.setattr(_ss.SensorSubsystem, "IsDisabled",
                        lambda self: 1)
    for f in range(3, 6):
        nrf.reset_counts(keep_paths=True)
        got = rd.ship_pushes(scene, f)
        c = nrf.counts()["glow"]
        assert (c["native_ships"], c["python_ships"]) == (0, 2)
        assert c["path_changes"] == (2 if f == 3 else 0)
        if f == 3:
            sensors = _region_idx(scene.nat.ship_glow_controllers[ia],
                                  a.GetSensorSubsystem())
            assert [op for op in got[(rd._key(ia), "glow")]
                    if op[1] == sensors][0][2:5] == (
                (0.0).hex(), (scene.t0 + 3 * rd.DT).hex(), (1.0).hex())


def test_glow_row_unregister_resets_once(monkeypatch, make_iid):
    """A region subsystem's mirror row dropped mid-life: the native state
    forgets it, the ship's glow takes the Python path with a fresh
    controller state (one counted path change, everything pushed once), and
    no frame after resets it again."""
    log = _NativeLog(monkeypatch)
    s, other = _glow_ship("S"), _glow_ship("O")
    iid, io = make_iid(), make_iid()
    scene = rd.ShipScene({s: iid, other: io}, player=s)
    ctrl = _add_glow(scene, s)
    _add_glow(scene, other)
    before = _h.render_feed_glow_cached()
    for f in range(3):
        rd.ship_pushes(scene, f)
    assert _h.render_feed_glow_cached() == before + 2
    native_combat._drop(s.GetSensorSubsystem())
    assert _h.render_feed_glow_cached() == before + 1
    got = rd.ship_pushes(scene, 3)
    dims = [op for op in got[(rd._key(iid), "glow")] if op[0] == "glow_dim"]
    assert len(dims) == len(ctrl._regions), "fresh state: every region"
    assert (rd._key(io), "glow") not in got
    for f in range(4, 8):
        assert (rd._key(iid), "glow") not in rd.ship_pushes(scene, f)
    c = nrf.counts()["glow"]
    assert c["path_changes"] == 1


def test_glow_rejected_row_registers_once(monkeypatch, make_iid):
    """A row the binding keeps rejecting is registered natively once (the
    Python -> native reset, counted once), not every frame; the caller
    still gets it for the Python body."""
    s = _glow_ship("S")
    iid = make_iid()
    scene = rd.ShipScene({s: iid}, player=s)
    ctrl = _add_glow(scene, s)
    nrf.glow([(s, iid)], {iid: ctrl}, s, 0.0, 0.0, None)      # first sight
    nrf._path[(id(s), "glow")] = False                       # Python frame
    calls = []
    real = _h.render_feed_glow_register
    monkeypatch.setattr(
        _h, "render_feed_glow_register",
        lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(_h, "render_feed_glow_update",
                        lambda rows, *a, **k: list(range(len(rows))))
    for f in range(5):
        got = nrf.glow([(s, iid)], {iid: ctrl}, s, 0.1 * f, 0.0, None)
        assert [g[:2] for g in got] == [(s, iid)], "Python still renders it"
    assert len(calls) == 1
    assert nrf.counts()["glow"]["path_changes"] == 1


def test_glow_switch_off_counts_nothing(monkeypatch, make_iid):
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "0")
    s = _glow_ship("S")
    scene = rd.ShipScene({s: make_iid()}, player=s)
    _add_glow(scene, s)
    before = _h.render_feed_glow_cached()
    ref = rd._ship_arm(scene, 0, native=False)
    got = rd._ship_arm(scene, 0, native=True)
    assert ref == got and ref[0]
    assert all(v == 0 for v in nrf.counts()["glow"].values())
    assert _h.render_feed_glow_cached() == before


def test_glow_removed_instance_forgets(monkeypatch, make_iid):
    """The production removal path forgets the instance's native glow
    state (a reused slot must not inherit it)."""
    pSet = SetClass_Create()
    App.g_kSetManager.AddSet(pSet, "RfdGlowReuse")
    try:
        old = _glow_ship("Old")
        pSet.AddObjectToSet(old, "Old")
        i_old = _h.create_instance(0)
        scene = rd.ShipScene({old: i_old}, player=old)
        _add_glow(scene, old)
        before = _h.render_feed_glow_cached()
        rd.ship_pushes(scene, 0)
        assert _h.render_feed_glow_cached() == before + 1
        sess = scene.nat
        for name in ("ship_articulation", "ship_emitters",
                     "ship_running_lights", "ship_running_light_specs",
                     "slot_bindings"):
            setattr(sess, name, {})
        sess.scope_hidden = set()
        host_loop.teardown_set_objects(sess, pSet, _Renderer())
        assert _h.render_feed_glow_cached() == before
    finally:
        App.g_kSetManager._sets.pop("RfdGlowReuse", None)


def test_glow_item_getters_cover_the_python_body():
    """Spec §6 call 9 for item B: every method the controller's update and
    its helpers call, on the ship and on a subsystem, is in the list."""
    import ast
    import inspect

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
                    node.func.id in ("getattr", "hasattr",
                                     "implements") and \
                    isinstance(node.args[1], ast.Constant) and \
                    node.args[1].value[:1].isupper():
                # A method name; a field read (_radiation_out,
                # _parent_subsystem) is mirrored, not gated.
                out.add(node.args[1].value)
        return out

    sg = subsystem_glow
    glow = (called(sg.ShipGlowController.update)
            | called(sg.commanded_impulse_frac) | called(sg.glow_state)
            | called(sg.unpowered) | called(sg._power_off)
            | called(sg._condition_frac)
            | called(_ss.ShipSubsystem.GetConditionPercentage))
    assert glow <= set(nrf.ITEM_GETTERS["glow"]), glow
    assert {"GetSpeedSetpoint", "GetAuthoredMaxSpeed", "IsDisabled",
            "GetConditionPercentage", "GetMaxCondition",
            "GetPowerPercentageWanted"} <= glow


def test_glow_int_iid_takes_python():
    """A ship whose iid is not an InstanceId (a test's int) takes the
    glow's Python path rather than reaching the binding."""
    class _Rec:
        def add_sphere_region(self, iid, c, r):
            return 0

    s = _glow_ship("S")
    ctrl = subsystem_glow.ShipGlowController(
        _Rec(), 7, s, regions_of=lambda sub: [_SPHERE]
        if sub is s.GetSensorSubsystem() else [])
    assert nrf.glow([(s, 7)], {7: ctrl}, None, 1.0, None, None) == \
        [(s, 7, ctrl)]
    assert ctrl._native_reg is None



# ── Item E: the subsystem emitter lights (Task 7) ───────────────────────────

from engine import host_io  # noqa: E402
from engine.appc import articulation, hull_breakup  # noqa: E402
from engine.appc import light_emitters, part_pose  # noqa: E402
from engine.appc import part_severance  # noqa: E402
from tests.helpers.viewed_set import (  # noqa: E402
    release_viewed_set, viewed_set)

STAR_TIP = (1.0, 0.45, -0.67)   # on the Bird of Prey's 'left wing01', rest
WING = "left wing01"


@pytest.fixture
def viewed():
    pSet = viewed_set()
    yield pSet
    release_viewed_set()


def _spec(kind, position, intensity=2.0):
    s = light_emitters.default_emitter_spec(kind)
    s["position"] = position
    s["intensity"] = intensity
    s["color"] = (0.25, 0.5, 1.0)
    if kind == "strip":
        s["length"] = 1.5
        s["axis"] = (1.0, 0.0, 0.0)
    if kind == "cone":
        s["length"] = 3.0
        s["radius_y"] = 0.5
        s["up"] = (0.0, 0.3, 1.0)
    return s


def _emit_ship(name, pSet, specs_of=None):
    """A _glow_ship in `pSet` with emitter lights on its impulse engine (a
    point), its port nacelle (a strip and a cone: warp pods) and its
    sensors (a cone), through the production _build_ship_emitter_cache.
    Returns (ship, entries)."""
    s = _glow_ship(name)
    pSet.AddObjectToSet(s, name)
    subs = _region_subs(s)
    if specs_of is None:
        specs = {id(subs["impulse"]): [_spec("point", (0.0, -2.0, 0.1))],
                 id(subs["warp"]): [_spec("strip", (1.5, -1.0, 0.0)),
                                    _spec("cone", (1.5, 0.5, 0.2), 3.0)],
                 id(subs["sensors"]): [_spec("cone", (0.0, 2.5, 0.0),
                                             1.25)]}
        specs_of = lambda sub: specs.get(id(sub), [])  # noqa: E731
    entries = host_loop._build_ship_emitter_cache(s, specs_of=specs_of)
    return s, entries


def _emit_scene(make_iid, viewed, names, player=0, **kw):
    ships, emitters = {}, {}
    for n in names:
        s, entries = _emit_ship(n, viewed)
        iid = make_iid()
        ships[s] = iid
        emitters[iid] = entries
    first = list(ships)[player] if player is not None else None
    return rd.EmitterScene(ships, emitters, player=first, **kw)


def _emit_ok(scene, frames, expect_python=0, lights=None):
    diff = rd.run_emitters(scene, frames, expect_python=expect_python,
                           lights=lights)
    assert diff is None, diff


def _of(lights, frame, ship_iid):
    return [d for d in lights[frame] if d["instance_id"] is ship_iid]


def _at(lights, frame, ship_iid, position):
    """The intensity of `ship_iid`'s light authored at `position` (a point
    or a cone: its position is the spec's), None when it is not lit."""
    got = [d["intensity"] for d in _of(lights, frame, ship_iid)
           if d["position"] == position]
    return got[0] if got else None


def test_emitters_health_and_throttle(make_iid, viewed):
    """Point, strip and cone lights on a player and an AI ship: impulse
    brightening from the setpoint (no notch override, the player too), a
    disabled parent's flicker and a destroyed parent's dark."""
    scene = _emit_scene(make_iid, viewed, ("Player", "AI"))
    player, ai = list(scene.ship_instances)
    assert any(e[1] for e in scene.ship_emitters[scene.ship_instances[ai]])
    assert any(e[2] for e in scene.ship_emitters[scene.ship_instances[ai]])
    fwd = TGPoint3(0.0, 1.0, 0.0)
    subs = _region_subs(ai)

    def beat(f):
        if f == 2:
            ai.SetSpeed(3.0, fwd, 0)
            player.SetSpeed(-6.0, fwd, 0)
        if f == 10:
            subs["warp"].SetCondition(10.0)       # disabled: flicker
        if f == 20:
            subs["impulse"].SetCondition(0.0)     # destroyed: dark
    scene.beat = beat
    lights = []
    _emit_ok(scene, 30, lights=lights)
    ia = scene.ship_instances[ai]
    assert len(_of(lights, 0, ia)) == 4
    assert {tuple(d) for d in _of(lights, 0, ia)} >= {
        ("position", "color", "radius", "intensity", "position_b",
         "instance_id"),
        ("position", "color", "radius", "intensity", "direction", "up",
         "spot_tan_x", "spot_tan_y", "instance_id")}
    flick = {_of(lights, f, ia)[1]["intensity"] for f in range(10, 20)}
    assert len(flick) > 3, "the disabled nacelle flickers"
    assert len(_of(lights, 25, ia)) == 3, "the destroyed engine is dark"


def test_emitters_unpowered_and_radiation_outage(make_iid, viewed):
    """Mark's ruling 2026-11-13: an unpowered subsystem's emitter lights go
    off, natively as in the oracle -- the sensors' slider at 0.0, a
    radiation outage on the warp system (the nacelle's lights: the parent
    rule), the impulse engine at 0.0; partial power and the outage cleared
    bring them back."""
    scene = _emit_scene(make_iid, viewed, ("Player", "AI"))
    _player, ai = list(scene.ship_instances)
    sensors = ai.GetSensorSubsystem()
    warp = ai.GetWarpEngineSubsystem()
    imp = ai.GetImpulseEngineSubsystem()

    def beat(f):
        if f == 3:
            sensors.SetPowerPercentageWanted(0.0)
        if f == 6:
            warp._radiation_out = True
        if f == 9:
            imp.SetPowerPercentageWanted(0.0)
        if f == 12:
            sensors.SetPowerPercentageWanted(0.5)
            warp._radiation_out = False
            imp.SetPowerPercentageWanted(1.0)
    scene.beat = beat
    lights = []
    _emit_ok(scene, 15, lights=lights)
    ia = scene.ship_instances[ai]
    assert [len(_of(lights, f, ia)) for f in (0, 4, 7, 10, 13)] == \
        [4, 3, 1, 0, 4]


def test_emitters_getter_override_of_power_runs_python(make_iid, viewed):
    """A subsystem class overriding GetPowerPercentageWanted takes the
    emitters' Python path (the getter gate)."""
    class ModSensors(_ss.SensorSubsystem):
        def GetPowerPercentageWanted(self):
            return 0.0

    scene = _emit_scene(make_iid, viewed, ("Stock", "ModSub"))
    mod_sub = list(scene.ship_instances)[1]
    sensors = _healthy(ModSensors("Mod Sensors"))
    mod_sub.SetSensorSubsystem(sensors)
    iid = scene.ship_instances[mod_sub]
    scene.ship_emitters[iid] = host_loop._build_ship_emitter_cache(
        mod_sub, specs_of=lambda sub: [_spec("point", (0.0, 1.0, 0.0))]
        if sub is sensors else [])
    lights = []
    _emit_ok(scene, 3, expect_python=1, lights=lights)
    assert _of(lights, 0, iid) == [], "slider 0.0: dark"


def test_emitters_cross_the_cull_edge(make_iid, viewed, monkeypatch):
    """A ship flying out through the fade band and past the ~86 GU cull."""
    scene = _emit_scene(make_iid, viewed, ("Far", "Near"))
    far, near = list(scene.ship_instances)
    monkeypatch.setattr(host_loop, "_last_camera_eye", (0.0, 0.0, 0.0))

    def beat(f):
        far.SetTranslateXYZ(70.0 + f * 1.0, 3.0, -2.0)
    scene.beat = beat
    lights = []
    _emit_ok(scene, 25, lights=lights)
    i_far = scene.ship_instances[far]
    engine = (0.0, -2.0, 0.1)
    assert _at(lights, 0, i_far, engine) == 2.0
    banded = [_at(lights, f, i_far, engine) for f in range(6, 14)]
    assert all(0.0 < v < 2.0 for v in banded), banded
    assert _of(lights, 24, i_far) == []
    assert len(_of(lights, 24, scene.ship_instances[near])) == 4


def test_emitters_player_warp_envelope(make_iid, viewed, monkeypatch):
    """The player's nacelle lights take the warp envelope; the AI's not."""
    scene = _emit_scene(make_iid, viewed, ("Player", "AI"))
    frame = [0]

    def envelope(ship):
        f = frame[0]
        if ship is not scene.player or not 3 <= f < 12:
            return None
        return (min(1.0, (f - 3) / 6.0), 1.0 if f == 10 else 0.0)
    monkeypatch.setattr(host_loop, "_warp_glow_envelope", envelope)
    scene.beat = lambda f: frame.__setitem__(0, f)
    lights = []
    _emit_ok(scene, 14, lights=lights)
    ip = scene.ship_instances[scene.player]
    ia = [i for s, i in scene.ship_instances.items()
          if s is not scene.player][0]
    cone = (1.5, 0.5, 0.2)          # the port nacelle's cone, base 3.0
    assert _at(lights, 10, ip, cone) > 10.0 * 3.0 * 0.9, "the burst"
    assert _at(lights, 10, ia, cone) == 3.0
    assert _at(lights, 2, ip, cone) == 3.0


def _bop(name, pSet, iid_maker):
    """A ship rigged as the stock Bird of Prey, with a cone light on the
    starboard wingtip and a point light on the body, both on its (healthy)
    sensors, after one step boundary."""
    s = _glow_ship(name)
    pSet.AddObjectToSet(s, name)
    s._articulation_leaf = "birdofprey"
    sensors = s.GetSensorSubsystem()
    specs = [_spec("cone", STAR_TIP), _spec("point", (0.0, -0.33, 0.0))]
    entries = host_loop._build_ship_emitter_cache(
        s, specs_of=lambda sub: specs if sub is sensors else [])
    iid = iid_maker()
    assert part_severance.part_for_mount("birdofprey", STAR_TIP, iid) == WING
    # A step boundary: the part slots resolved, the pose table pushed in
    # posed_part_names' order (production runs this every step).
    native_combat.resolve_stale_part_slots([s])
    return s, iid, entries


def _wing_pose(deg):
    return part_pose.hinge_pose((0.3, 0.0, 0.0), (0.0, 1.0, 0.3), deg)


def test_emitters_ride_a_moving_part(make_iid, viewed):
    s, iid, entries = _bop("BoP", viewed, make_iid)
    other, oi = _emit_ship("Other", viewed)[0], make_iid()
    scene = rd.EmitterScene({s: iid, other: oi},
                            {iid: entries,
                             oi: _emit_ship("Other2", viewed)[1]})

    def beat(f):
        s._articulation_poses = ({WING: _wing_pose(3.0 * f)} if f
                                 else {})
    scene.beat = beat
    lights = []
    _emit_ok(scene, 12, lights=lights)
    tip = [_of(lights, f, iid)[0]["position"] for f in range(12)]
    assert tip[0] == STAR_TIP
    assert len(set(tip)) == 12, "the light follows the swinging wing"
    assert _of(lights, 11, iid)[0]["direction"] != (0.0, -1.0, 0.0)
    assert _of(lights, 11, iid)[1]["position"] == (0.0, -0.33, 0.0)


def test_emitters_part_severed(make_iid, viewed):
    """The wing shot off while posed: its light goes (natively, the pose
    table's detached bit); back at the NIF pose the mirror cannot see the
    detached part, so that ship takes the Python path."""
    s, iid, entries = _bop("BoP", viewed, make_iid)
    scene = rd.EmitterScene({s: iid}, {iid: entries})

    def beat(f):
        if f == 0:
            s._articulation_poses = {WING: _wing_pose(20.0)}
        if f == 3:
            part_severance.detached_parts(s).add(WING)
            native_combat.push_posed_parts(s)
        if f == 6:
            s._articulation_poses = {}
    scene.beat = beat
    lights = []
    _emit_ok(scene, 9, lights=lights,
             expect_python=lambda f: 1 if f >= 6 else 0)
    assert len(_of(lights, 2, iid)) == 2
    assert len(_of(lights, 4, iid)) == 1, "the wing light is gone"
    assert len(_of(lights, 7, iid)) == 1


def test_emitters_rig_table_out_of_order_is_quiet(
        make_iid, viewed, capsys, monkeypatch):
    """A rig whose mirror pose table is not in its registration's order
    (here: no recorded names; live, a rig snapshot/restore/reset before the
    next step boundary) takes the Python path routinely: no log line, no
    counted path change, and none when it turns native."""
    s, iid, entries = _bop("BoP", viewed, make_iid)
    # The Python path's first detached-set read re-pushes (and records) the
    # table: spend it, so nothing heals the record behind the test.
    from engine.appc import part_severance
    part_severance.detached_parts(s)
    capsys.readouterr()
    nrf.reset_counts()
    real = dict(native_combat._slot_names)
    monkeypatch.setattr(native_combat, "_slot_names", {})
    for _ in range(2):
        nrf.emitter_lights({s: iid}, {iid: entries}, None)
    monkeypatch.setattr(native_combat, "_slot_names", real)
    nrf.emitter_lights({s: iid}, {iid: entries}, None)
    c = nrf.counts()["emitters"]
    assert c["python_ships"] == 2 and c["native_ships"] == 1
    assert c["path_changes"] == 0
    assert "[native-render-feed]" not in capsys.readouterr().err


def test_emitters_non_routine_binding_fallback_is_loud(
        make_iid, viewed, capsys, monkeypatch):
    """A binding fallback that is not a routine transient logs once with
    the binding's reason and counts once (the binding is wrapped to report
    the reason C++ gives for a gone subsystem)."""
    s, entries = _emit_ship("S", viewed)
    iid = make_iid()
    ships, emit = {s: iid}, {iid: entries}
    nrf.emitter_lights(ships, emit, None)
    assert nrf.counts()["emitters"]["native_ships"] == 1
    capsys.readouterr()
    real = _h.render_feed_emitter_lights

    def fallback(rows, *a, **k):
        real(rows, *a, **k)
        return [None] * len(rows), [], {0: "subsystem is gone"}
    monkeypatch.setattr(_h, "render_feed_emitter_lights", fallback)
    for _ in range(3):
        nrf.emitter_lights(ships, emit, None)
    err = capsys.readouterr().err
    assert err.count("Python path for") == 1
    assert "(subsystem is gone)" in err
    assert nrf.counts()["emitters"]["path_changes"] == 1


def test_emitters_structure_part_severed_runs_python(make_iid, viewed,
                                                      monkeypatch):
    """A structure part broken off an unrigged hull (the instance's severed
    mask): that ship's lights take the Python path, which labels each
    light's point; the lights on the lost part go out."""
    scene = _emit_scene(make_iid, viewed, ("Hull", "Other"))
    hull = list(scene.ship_instances)[0]
    ih = scene.ship_instances[hull]

    def part_at(iid, p):
        return 2 if p[0] > 1.0 else 0
    monkeypatch.setattr(host_io, "structure_part_at", part_at)

    def beat(f):
        if f == 3:
            _h.render_feed_test_set_severed(ih, 1 << 2)
    scene.beat = beat
    lights = []
    try:
        _emit_ok(scene, 6, lights=lights,
                 expect_python=lambda f: 1 if f >= 3 else 0)
    finally:
        hull_breakup.forget_instance(ih)
    assert len(_of(lights, 2, ih)) == 4
    assert len(_of(lights, 4, ih)) == 2, "the nacelle's two lights went"


def test_emitters_dark_ship(make_iid, viewed):
    scene = _emit_scene(make_iid, viewed, ("Dark", "Lit"))
    dark = list(scene.ship_instances)[0]

    def beat(f):
        if f == 2:
            glow_maps.disable_object(dark)
        if f == 4:
            glow_maps.enable_object(dark)
    scene.beat = beat
    lights = []
    try:
        _emit_ok(scene, 6, lights=lights)
    finally:
        glow_maps.enable_object(dark)
    assert _of(lights, 3, scene.ship_instances[dark]) == []
    assert len(_of(lights, 5, scene.ship_instances[dark])) == 4


def test_emitters_getter_override_runs_python(make_iid, viewed):
    class ModSensors(_ss.SensorSubsystem):
        def IsDisabled(self):
            return 1

    class ModShip(ShipClass):
        def GetWorldLocation(self):
            return ShipClass.GetWorldLocation(self)

    scene = _emit_scene(make_iid, viewed, ("Stock", "ModSub"))
    mod_sub = list(scene.ship_instances)[1]
    sensors = _healthy(ModSensors("Mod Sensors"))
    mod_sub.SetSensorSubsystem(sensors)
    iid = scene.ship_instances[mod_sub]
    scene.ship_emitters[iid] = host_loop._build_ship_emitter_cache(
        mod_sub, specs_of=lambda sub: [_spec("point", (0.0, 1.0, 0.0))]
        if sub is sensors else [])
    mod = ModShip()
    viewed.AddObjectToSet(mod, "Mod")
    ies = _healthy(_ss.ImpulseEngineSubsystem("Impulse"))
    mod.SetImpulseEngineSubsystem(ies)
    im = make_iid()
    scene.ship_instances[mod] = im
    scene.ship_emitters[im] = host_loop._build_ship_emitter_cache(
        mod, specs_of=lambda sub: [_spec("point", (0.0, 0.0, 1.0))]
        if sub is ies else [])
    lights = []
    _emit_ok(scene, 3, expect_python=2, lights=lights)
    assert len(_of(lights, 0, iid)) == 1, "IsDisabled 1: a flicker, lit"


def test_emitters_forced_preview_runs_python(make_iid, viewed, monkeypatch):
    from engine import dev_mode
    scene = _emit_scene(make_iid, viewed, ("A", "B"))
    monkeypatch.setattr(dev_mode, "is_enabled", lambda: True)
    try:
        dev_light_preview.set_systems_damaged(True)
        _emit_ok(scene, 2, expect_python=2)
    finally:
        dev_light_preview.reset()
    _emit_ok(scene, 1)
    assert nrf.counts()["emitters"]["path_changes"] == 2, "counted, once"
    _emit_ok(scene, 1)
    assert nrf.counts()["emitters"]["path_changes"] == 0


def test_emitters_follow_a_new_list_and_a_dropped_row(make_iid, viewed):
    """A new session list (the SPV's refresh_ship_emitters, any assignment)
    registers afresh; a subsystem row dropped makes the store forget the
    instance, which then registers again and, its subsystem row-less, runs
    Python."""
    scene = _emit_scene(make_iid, viewed, ("A", "B"))
    a = list(scene.ship_instances)[0]
    ia = scene.ship_instances[a]
    base = _h.render_feed_emitters_cached()
    _emit_ok(scene, 2)
    assert _h.render_feed_emitters_cached() == base + 2
    new = _spec("point", (0.0, 0.0, 2.0), 5.0)
    sensors = a.GetSensorSubsystem()
    host_loop.refresh_ship_emitters(
        _EmitSession(scene), a, {id(sensors): [new]})
    assert scene.ship_emitters[ia] is not None
    lights = []
    _emit_ok(scene, 2, lights=lights)
    assert [d["intensity"] for d in _of(lights, 0, ia)] == [5.0]
    native_combat._drop(sensors)
    assert _h.render_feed_emitters_cached() == base + 1
    _emit_ok(scene, 3, expect_python=1)


class _EmitSession:
    def __init__(self, scene):
        self.ship_instances = scene.ship_instances
        self.ship_emitters = scene.ship_emitters


def test_emitters_part_generation_reresolves(make_iid, viewed):
    """A part-map input changed (the generation moved): the next frame
    re-resolves each light's part and stays native."""
    s, iid, entries = _bop("BoP", viewed, make_iid)
    scene = rd.EmitterScene({s: iid}, {iid: entries})
    s._articulation_poses = {WING: _wing_pose(15.0)}
    _emit_ok(scene, 2)
    native_combat.bump_part_gen()
    _emit_ok(scene, 2)


def test_emitters_switch_off_counts_nothing(monkeypatch, make_iid, viewed):
    monkeypatch.setenv("DAUNTLESS_NATIVE_RENDER_FEED", "0")
    scene = _emit_scene(make_iid, viewed, ("A",))
    base = _h.render_feed_emitters_cached()
    got = rd._emitter_native_arm(scene)
    assert len(got) == 4
    assert all(v == 0 for v in nrf.counts()["emitters"].values())
    assert _h.render_feed_emitters_cached() == base


def test_emitters_int_iid_takes_python(viewed):
    s, entries = _emit_ship("S", viewed)
    got = nrf.emitter_lights({s: 7}, {7: entries}, None)
    assert len(got) == 4 and all(d["instance_id"] == 7 for d in got)
    assert nrf.counts()["emitters"]["python_ships"] == 1


def test_emitters_removed_instance_forgets(make_iid, viewed):
    scene = _emit_scene(make_iid, viewed, ("A",))
    base = _h.render_feed_emitters_cached()
    _emit_ok(scene, 1)
    assert _h.render_feed_emitters_cached() == base + 1
    nrf.forget_iid(list(scene.ship_instances.values())[0])
    assert _h.render_feed_emitters_cached() == base
    assert not nrf._emit_reg


def test_emitters_item_getters_cover_the_python_body():
    """Spec §6 call 9 for item E: every method the emitter body and its
    helpers call on a ship or a subsystem is in the list."""
    import ast
    import inspect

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
                    node.func.id in ("getattr", "hasattr",
                                     "implements") and \
                    isinstance(node.args[1], ast.Constant) and \
                    node.args[1].value[:1].isupper():
                # A method name; a field read (_radiation_out,
                # _parent_subsystem) is mirrored, not gated.
                out.add(node.args[1].value)
        return out

    from engine.systems import frames
    body = (called(host_loop._build_emitter_light_render_data)
            | called(subsystem_glow.commanded_impulse_frac)
            | called(subsystem_glow.glow_state)
            | called(subsystem_glow.unpowered)
            | called(subsystem_glow._power_off)
            | called(light_emitters.resolve_emitter_intensity)
            | called(host_loop._articulate_emitter_light)
            | called(host_loop._part_pose_at)
            | called(hull_breakup._ship_scale)
            | called(frames.containing_set))
    # Not a ship's or a subsystem's: the game clock.
    body -= {"GetGameTime"}
    assert body <= set(nrf.ITEM_GETTERS["emitters"]), body
    assert {"GetWorldLocation", "GetSpeedSetpoint", "GetAuthoredMaxSpeed",
            "IsDestroyed", "IsDisabled", "GetContainingSet",
            "GetPowerPercentageWanted"} <= body


def _posed_before_leaf(make_iid, viewed):
    """(scene, ship, iid): a Bird of Prey posed BEFORE its leaf was known
    (its pose table pushed in sorted(poses) order, not posed_part_names'),
    one cone light on its sensors at the starboard wing tip."""
    s = _glow_ship("BoP")
    viewed.AddObjectToSet(s, "BoP")
    s._articulation_poses = {"left wing": _wing_pose(10.0),
                             WING: _wing_pose(25.0),
                             "aaa": _wing_pose(40.0)}   # an SPV-forced name
    s._articulation_leaf = "birdofprey"
    assert articulation.posed_part_names(s) == ("left wing", WING, "aaa")
    sensors = s.GetSensorSubsystem()
    specs = [_spec("cone", STAR_TIP)]
    entries = host_loop._build_ship_emitter_cache(
        s, specs_of=lambda sub: specs if sub is sensors else [])
    iid = make_iid()
    return rd.EmitterScene({s: iid}, {iid: entries}), s, iid


def test_emitters_native_as_soon_as_the_leaf_is_known(make_iid, viewed):
    """A ship posed BEFORE its leaf was known had its pose table pushed in
    sorted(poses) order, not posed_part_names' (rig order, then the
    extras). Learning the leaf re-pushes it in that order at once, so its
    lights are native on the very next frame, with no step boundary in
    between, and agree with the oracle."""
    scene, s, iid = _posed_before_leaf(make_iid, viewed)
    # The production arm FIRST: the oracle's is_detached would re-push the
    # table (detached_parts' first call), hiding the order.
    labels = {id(iid): "BoP"}
    with rd._game_time(10.0):
        got = rd._emitter_native_arm(scene)
        ref = oracle.build_emitter_light_render_data(
            scene.ship_instances, scene.ship_emitters, None)
    assert [rd._enc_light(d, labels) for d in got] == \
        [rd._enc_light(d, labels) for d in ref]
    c = nrf.counts()["emitters"]
    assert c["native_ships"] == 1 and c["python_ships"] == 0
    lights = []
    _emit_ok(scene, 2, lights=lights)
    assert _of(lights, 0, iid)[0]["position"] != STAR_TIP


def test_run_emitters_runs_the_native_arm_first(monkeypatch, make_iid,
                                               viewed):
    """render_feed_diff.run_emitters runs the production arm BEFORE the
    frozen oracle, so the oracle cannot repair the native state it is
    compared against: its is_detached -> detached_parts() re-pushes the
    pose table in posed_part_names order on its first call, which hid
    Task 7's table-order bug. Here the mirror's table is put back in
    sorted(poses) order behind the record's back: the native item then
    reads the wrong part's pose, and run_emitters must say so."""
    scene, s, _iid = _posed_before_leaf(make_iid, viewed)
    wrong = tuple(sorted(articulation.posed_part_names(s)))
    native_combat._h.combat_set_part_poses(
        native_combat.slot(s), native_combat._pose_table(s, wrong))
    diff = rd.run_emitters(scene, 1)
    assert diff is not None and "frame 0 light 0 differs" in diff, diff


def test_emitters_unrigged_ship_with_a_detached_part_runs_python(make_iid,
                                                                 viewed):
    """A ship registered with no part names that later has a part shot off
    (names it gained since, at the NIF pose: nothing the mirror shows)."""
    scene = _emit_scene(make_iid, viewed, ("Plain", "Other"))
    plain = list(scene.ship_instances)[0]

    def beat(f):
        if f == 2:
            part_severance.detached_parts(plain).add("somepart")
    scene.beat = beat
    _emit_ok(scene, 4, expect_python=lambda f: 1 if f >= 2 else 0)


# ── The whole-scene lockstep (Task 8) ───────────────────────────────────────


FRAMES = 300
HULL_FRACTION = 0.05


def test_combat_stress_64_lockstep(monkeypatch, tmp_path, make_iid):
    """combat_stress at 64 AI ships, headless through the mission harness
    (headless_mission.load), 300 frames: per frame one GameLoop tick (AI,
    motion, subsystems, combat), then EVERY render-feed item at its real
    host-loop site, native first, each compared bitwise with its frozen
    oracle (render_feed_diff.run_lockstep). Every ship is in the cloak
    item's roster and has running lights, glow regions (impulse engine,
    warp nacelles, sensors, phasers) and emitter lights, so the fight's
    damage and dying ships reach all five items. The combat stage runs as
    the host runs it (k1_fight's _loop_arm: every ship near death, shields
    down), so hits land within the run.

    Asserted every frame: no difference; each item ran natively for every
    ship it served (cloak, running lights, ships and glow: the whole roster;
    emitters: every ship with lights), none on the Python path, no path
    change. And that the fight reached the items (see the end)."""
    from engine.appc.ship_iter import iter_ships
    from engine.core import step_memo
    from engine.core.loop import GameLoop
    from tests.helpers import bc_assets, headless_mission
    from tests.helpers.fight_audio import isolate_fight_audio
    from tests.helpers.k1_fight import (
        TICK_DELTA, _deterministic_loop, _seed_every_rng)
    bc_assets.require_game_dir("data/Models/Ships/Galaxy")
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_COMBAT_SHIPS", "64")
    _deterministic_loop(monkeypatch)
    native_combat.reset()
    native_combat.configure()
    App.g_kTimerManager._time = 0.0
    _seed_every_rng(1234)
    isolate_fight_audio(monkeypatch)
    headless_mission.load("engine.dev_missions.combat_stress")
    host_loop._reset_sensor_state()
    step_memo.forget()
    loop = GameLoop()
    ships = list(iter_ships())
    assert len(ships) >= 64
    player = App.Game_GetCurrentPlayer()
    assert player in ships

    def region_subs(ship):
        out = [ship.GetImpulseEngineSubsystem(), ship.GetSensorSubsystem(),
               ship.GetPhaserSystem()]
        warp = ship.GetWarpEngineSubsystem()
        if warp is not None:
            out.extend(warp.GetChildSubsystem(i)
                       for i in range(warp.GetNumChildSubsystems()))
        return {id(s) for s in out if s is not None}
    regions = {id(s): region_subs(s) for s in ships}
    by_sub = {sid: sh for sh in ships for sid in regions[id(sh)]}

    def regions_of(sub):
        return [_SPHERE] if id(sub) in by_sub else []

    def specs_of(sub):
        ship = by_sub.get(id(sub))
        if ship is None:
            return []
        if sub is ship.GetImpulseEngineSubsystem():
            return [_spec("point", (0.0, -2.0, 0.1))]
        if sub is ship.GetSensorSubsystem():
            return [_spec("cone", (0.0, 2.5, 0.0), 1.25)]
        if sub is ship.GetPhaserSystem():
            return []
        return [_spec("strip", (1.5, -1.0, 0.0))]

    # k1_fight's host-way fight (_loop_arm): every ship near death with its
    # shields down, so hits, subsystem damage, dying and deaths come within
    # the run.
    for ship in ships:
        hull = ship.GetHull()
        hull.SetCondition(hull.GetMaxCondition() * HULL_FRACTION)
        shields = ship.GetShields()
        if shields is not None:
            for face in range(6):
                shields.SetCurShields(face, 0.0)

    def beat(_f):
        # One host tick: GameLoop.tick (timers, AI, motion, subsystems),
        # then the combat stage as the host runs it. Its step scan
        # (cb.eligibility -> native_combat.step_scan) is the step boundary
        # that resolves a rig's part slots before the emitter lights are
        # built (without it a Bird of Prey's lights would wait on the
        # Python path: native_render_feed._emit_split's table-order guard).
        loop.tick()
        live = list(iter_ships())
        with host_loop._combat_effect_scope():
            host_loop._advance_weapons(live, TICK_DELTA)
            host_loop._advance_combat(live, TICK_DELTA, player=player,
                                      push_render_data=False)
        host_loop._combat_tick_boundary()
    diff = rd.run_lockstep(ships, player, beat, FRAMES, make_iid,
                           regions_of, specs_of)
    assert diff is None, diff
    got = rd.LOCKSTEP
    for item, c in got["counts"].items():
        assert c["native_ships"] > 0 and c["python_ships"] == 0 \
            and c["path_changes"] == 0, (item, got["counts"])
    # The fight reached the items after the first frame's full push: a
    # damaged region dimmed (glow), a dying hull went dark (ships), and
    # dying ships' emitter lights went out.
    assert got["later_ops"]["glow_dim"] > 0, got["later_ops"]
    assert got["later_ops"]["emissive"] > 0, got["later_ops"]
    assert got["lights"][-1] < got["lights"][0], got["lights"][::30]
