"""The native render feed's items are bit-exact with the frozen Python
(native App layer, Stage 2; spec docs/superpowers/specs/
2026-11-12-native-app-stage2-render-feed-design.md §3 A, C and D, §4): the
cloak and running-light items (Task 4) and the ship render feed (Task 5,
the "ships" scenes below, run by render_feed_diff.run_ships).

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
               | called(subsystem_glow.glow_state))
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


def _ships_ok(scene, frames, expect_python=0):
    diff = rd.run_ships(scene, frames, expect_python=expect_python)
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
