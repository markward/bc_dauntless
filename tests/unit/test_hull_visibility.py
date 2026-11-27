"""One rule for every ship-hull hide (Stage 2 spec §7), held natively since
native App layer Stage 11+12 Task D2 (the hide mask, spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2 D2,
ruling 11).

A hull is visible only when no hide reason holds. The reasons are bits on the
render roster's entries (the session map's owner), decided once a frame and
pushed once, so a later writer (the cloak push, formerly) can no longer
re-show a hull an earlier one hid. The flush pushes natively: what it pushed
is read back through `_h.hide_last_flush()` (the renderer's own flag through
`_h.instance_visible`)."""
from tests.helpers import main_thread
from tests.helpers import sub_members as _sm
import pytest

import _dauntless_host as _h

import App  # noqa: F401  (loads the engine shim)
from engine import hull_visibility, host_loop
from engine.appc.subsystems import CloakingSubsystem
from tests.helpers import fake_instances, host_frame_source
from tests.helpers.art_ship import ArtShip


class _R:
    def __init__(self):
        self.calls = []
        self.levels = None

    def set_running_light_levels(self, levels):
        self.levels = list(levels)

    def set_running_light_dials(self, *a):
        pass

    def set_emissive_scale(self, iid, s):
        pass

    def set_world_transform(self, iid, m):
        pass

    def nebula_lightning_enabled(self):
        return False

    def last(self, iid):
        return [v for (i, v) in self.calls if i == iid][-1]


def _flush(r):
    """The frame's one flush, its pushes collected on `r` (the native
    readback of what it pushed, in roster order)."""
    hull_visibility.flush()
    r.calls.extend((i, bool(v)) for i, v in _h.hide_last_flush())


def _roster(*iids):
    """An owning session map with one plain key per instance in `iids`
    (the mask's bits live on the render roster's entries)."""
    return fake_instances.make({object(): i for i in iids})


@pytest.fixture(autouse=True)
def _clean():
    hull_visibility.clear()
    yield
    hull_visibility.clear()


def test_the_reasons_are_the_native_bits():
    assert tuple(_h.hide_reasons()) == hull_visibility.REASONS


def test_any_reason_hides():
    r = _R()
    m = _roster(5)
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "bridge")
    _flush(r)
    assert r.calls == [(5, False)]
    del m


def test_scope_hidden_hides_and_persists_across_frames():
    """The render scope's hide is a persistent bit (begin_frame keeps it;
    the reconcile writes it on a change)."""
    r = _R()
    m = _roster(5)
    _h.hide_set(5, "scope", True)
    hull_visibility.begin_frame()
    _flush(r)
    hull_visibility.begin_frame()
    _flush(r)
    assert r.calls == [(5, False)]
    _h.hide_set(5, "scope", False)
    _flush(r)
    assert r.calls == [(5, False), (5, True)]
    del m


def test_unknown_reason_is_refused():
    m = _roster(5)
    with pytest.raises(ValueError):
        hull_visibility.hide(5, "nonsense")
    del m


def test_a_hide_on_an_instance_outside_the_roster_holds_nothing():
    """The mask is per roster entry: an instance no entry holds is never
    pushed (flush walks the roster), so a hide on it records nothing."""
    m = _roster(5)
    hull_visibility.begin_frame()
    hull_visibility.hide(6, "bridge")
    assert hull_visibility.hidden_iids() == frozenset()
    del m


class _Ship(ArtShip):
    def __init__(self, cloak):
        super().__init__()
        self._cloak = cloak

    def GetCloakingSubsystem(self):
        return self._cloak


class _Session:
    def __init__(self, mapping):
        # The session map's owner (the render items walk its render roster,
        # native App layer Stage 11+12 Task D1; the hide mask is on its
        # entries, Task D2).
        self.ship_instances = fake_instances.make(mapping)
        self.ship_running_lights = {}
        self.ship_running_light_specs = {}


def test_cloak_decloaked_does_not_reshow_a_bridge_hidden_player():
    r = _R()
    player = _Ship(CloakingSubsystem("Cloak"))      # frac 0
    s = _Session({player: 3})
    hull_visibility.begin_frame()
    host_loop._apply_bridge_player_visibility(
        r, 3, is_bridge=True, spv_open=False)
    host_loop._push_cloak_refraction(r, s, player)
    _flush(r)
    assert r.last(3) is False


def test_warp_hidden_cloak_capable_npc_stays_hidden(monkeypatch):
    from engine import warp_vfx
    from engine.core.native_transform_buffer import NativeTransformBuffer

    class _Warp:
        def is_active(self): return True
        def streak_intensity(self): return 1.0

    monkeypatch.setattr(warp_vfx, "get", lambda: _Warp())
    monkeypatch.setattr(host_loop, "_warp_hidden", False)
    r = _R()
    npc = App.ShipClass_Create()
    npc.SetName("npc")
    s = host_loop.MissionSession(mission_name="t")
    s.ship_instances[npc] = 8
    monkeypatch.setattr(npc, "GetCloakingSubsystem",
                        lambda: CloakingSubsystem("Cloak"), raising=False)
    hull_visibility.begin_frame()
    host_loop._sync_instance_transforms(
        r, s, None, NativeTransformBuffer(), 1.0,
        game_time=1.0, model_scale=1.0)
    host_loop._push_cloak_refraction(r, s, None)
    _flush(r)
    assert r.last(8) is False


def test_cloaking_ship_is_hidden_by_the_cloak_reason():
    r = _R()
    c = CloakingSubsystem("Cloak")
    c.StartCloaking()
    # A real ShipClass holding the cloak: the cloak item reads its mirror
    # row, and a row-less stand-in is a refusal since native App layer
    # Stage 3e Task 6 (no shell, no hide).
    from tests.helpers.subsystem_stage import ship_for, tick_subsystem
    ship = ship_for(c)
    s = _Session({ship: 4})
    tick_subsystem(c, _sm.get(c, '_transition_duration') * 0.5)
    hull_visibility.begin_frame()
    host_loop._push_cloak_refraction(r, s, None)
    assert hull_visibility.hidden_iids() == frozenset({4})
    _flush(r)
    assert r.last(4) is False


def test_push_only_on_change():
    r = _R()
    m = _roster(5)
    for _ in range(2):
        hull_visibility.begin_frame()
        hull_visibility.hide(5, "warp")
        _flush(r)
    assert r.calls == [(5, False)]
    del m


def test_set_visible_pushed_only_on_change():
    """The flush pushes a real instance's flag to the renderer natively, and
    only when the combined decision changed since its last push (the
    renderer's own flag read back: instance_visible)."""
    iid = _h.create_instance(0)
    try:
        r = _R()
        m = fake_instances.make({object(): iid})
        hull_visibility.begin_frame()
        _flush(r)                                   # first sight: pushed
        assert r.calls == [(iid, True)]
        assert _h.instance_visible(iid) is True
        for _ in range(3):                          # unchanged: nothing
            hull_visibility.begin_frame()
            _flush(r)
        assert r.calls == [(iid, True)]
        hull_visibility.begin_frame()
        hull_visibility.hide(iid, "bridge")
        _flush(r)
        assert r.calls == [(iid, True), (iid, False)]
        assert _h.instance_visible(iid) is False
        hull_visibility.begin_frame()
        hull_visibility.hide(iid, "spv")            # another reason: no push
        _flush(r)
        assert r.calls == [(iid, True), (iid, False)]
        hull_visibility.begin_frame()
        _flush(r)
        assert r.calls == [(iid, True), (iid, False), (iid, True)]
        assert _h.instance_visible(iid) is True
        del m
    finally:
        _h.destroy_instance(iid)


def test_reasons_are_per_frame():
    r = _R()
    m = _roster(5)
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "warp")
    _flush(r)
    hull_visibility.begin_frame()
    _flush(r)
    assert r.calls == [(5, False), (5, True)]
    del m


def test_forgets_dead_iid():
    r = _R()
    k = object()
    m = fake_instances.make({k: 5})
    hull_visibility.begin_frame()
    _flush(r)
    del m[k]
    hull_visibility.begin_frame()
    _flush(r)
    m[k] = 5
    hull_visibility.begin_frame()
    _flush(r)
    assert r.calls == [(5, True), (5, True)]


def test_running_lights_hidden_excludes_cloak():
    m = _roster(5, 6)
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "cloak")
    assert hull_visibility.hidden_iids(exclude=("cloak",)) == frozenset()
    hull_visibility.hide(6, "bridge")
    assert hull_visibility.hidden_iids(exclude=("cloak",)) == frozenset({6})
    del m


# ── The warp hide: one per-frame decision; the frozen frame keeps it ────────

def test_hide_warp_hides_every_entry_but_the_exempt_player():
    r = _R()
    k3, k8, k9 = object(), object(), object()
    m = fake_instances.make({k3: 3, k8: 8, k9: 9})
    hull_visibility.begin_frame()
    _h.hide_warp(True, 3)
    _flush(r)
    assert sorted(r.calls) == [(3, True), (8, False), (9, False)]
    assert hull_visibility.hidden_for("warp") == frozenset({8, 9})
    hull_visibility.begin_frame()                   # the stop frame
    _h.hide_warp(False, None)
    _flush(r)
    assert sorted(r.calls[3:]) == [(8, True), (9, True)]
    assert hull_visibility.hidden_for("warp") == frozenset()
    del m


def test_scope_is_not_a_per_frame_hide():
    """P-13: `hide()` is the PER-FRAME writer; the persistent scope bit has
    its own writers, so `hide(iid, "scope")` is refused."""
    m = _roster(5)
    with pytest.raises(ValueError):
        hull_visibility.hide(5, "scope")
    assert hull_visibility.hidden_for("scope") == frozenset()
    del m


def test_frozen_restore_is_or_only_no_reclear():
    """P-12: the frozen branch only ORs the held warp back (the deleted
    record_warp_hide); a per-frame hide written between the top begin_frame
    and the frozen branch survives it (the old native re-cleared it)."""
    m = _roster(3, 8)
    hull_visibility.begin_frame()
    _h.hide_warp(True, 3)
    hull_visibility.begin_frame()                 # a frozen frame's top
    hull_visibility.hide(3, "bridge")
    hull_visibility.hide(8, "cloak")
    hull_visibility.begin_frame(frozen=True)
    assert hull_visibility.hidden_for("bridge") == frozenset({3})
    assert hull_visibility.hidden_for("cloak") == frozenset({8})
    assert hull_visibility.hidden_for("warp") == frozenset({8})
    del m


def test_hide_mask_frozen_frame_keeps_warp_bit():
    """Review Focus 2 (ruling 11): a paused warp transit (a frozen frame:
    no sync, so no warp decision) keeps the scene hidden. The frame's top
    begin_frame clears the per-frame bits; the frozen branch's
    begin_frame(frozen=True) puts back the last live sync's warp decision,
    so the warp bit survives the frozen frame (as the deleted re-record from
    session.warp_hidden_iids did). An entry realized during the frozen frame
    was never decided: not hidden. A live frame decides afresh."""
    r = _R()
    k3, k8 = object(), object()
    m = fake_instances.make({k3: 3, k8: 8})
    # Live frame: the streak hides 8 (3 is the exempt player).
    hull_visibility.begin_frame()
    _h.hide_warp(True, 3)
    _flush(r)
    assert sorted(r.calls) == [(3, True), (8, False)]
    for _ in range(2):
        # Frozen frames: the top begin_frame, a ship realized by the frozen
        # reconcile, then the frozen branch's begin_frame(frozen=True).
        hull_visibility.begin_frame()
        k9 = object()
        m[k9] = 9
        hull_visibility.begin_frame(frozen=True)
        assert hull_visibility.hidden_for("warp") == frozenset({8})
        _flush(r)
        del m[k9]
    assert (8, True) not in r.calls, "the frozen frame re-showed the scene"
    assert r.calls.count((9, True)) == 2 and (9, False) not in r.calls
    # begin_frame(frozen=True) alone keeps it too.
    hull_visibility.begin_frame(frozen=True)
    assert hull_visibility.hidden_for("warp") == frozenset({8})
    # The next live frame decides: the transit is over.
    hull_visibility.begin_frame()
    _h.hide_warp(False, None)
    _flush(r)
    assert r.calls[-1] == (8, True)
    # ... and a frozen frame after it keeps the scene shown.
    hull_visibility.begin_frame()
    hull_visibility.begin_frame(frozen=True)
    assert hull_visibility.hidden_for("warp") == frozenset()
    del m


# ── Running lights read the mask (CLAUDE.md "Ship running lights") ──────────

def test_running_lights_of_a_cloaking_ship_follow_the_fraction():
    from tests.unit.test_running_lights_host_push import _Ship as _LitShip
    from tests.helpers.subsystem_stage import tick_subsystem
    c = CloakingSubsystem("Cloak")
    c.StartCloaking()
    tick_subsystem(c, _sm.get(c, '_transition_duration') * 0.5)
    frac = c.GetTransitionFraction()
    r = _R()
    ship = _LitShip(2, cloak=c)
    s = _Session({ship: 4})
    s.ship_running_lights = {}
    host_loop._register_running_lights(_RL(), s, ship, 4)
    hull_visibility.begin_frame()
    host_loop._push_cloak_refraction(r, s, None)     # hides 4 for "cloak"
    host_loop._push_running_lights(r, s)
    assert r.levels[0][1] == pytest.approx(1.0 - frac)
    assert r.levels[0][1] > 0.0


class _RL:
    def set_running_lights(self, *a):
        pass


def test_spv_hull_hide_keeps_the_preview_lights():
    """OUR design: the SPV hides the solid hull for the hologram but its
    running-light preview must stay lit."""
    from tests.unit.test_running_lights_host_push import _Ship as _LitShip
    r = _R()
    ship = _LitShip(2)
    s = _Session({ship: 3})
    host_loop._register_running_lights(_RL(), s, ship, 3)
    hull_visibility.begin_frame()
    hull_visibility.hide(3, "spv")
    host_loop._push_running_lights(r, s)
    assert r.levels == [(3, 1.0)]


def _lit_ship(name):
    """A real ShipClass with one running light (the native item D reads
    its mirror row)."""
    from engine.appc.math import TGPoint3
    ship = App.ShipClass_Create()
    ship.SetName(name)
    p = App.BlinkingLightProperty_Create("L0")
    pt = TGPoint3()
    pt.SetXYZ(0.0, 1.0, 0.0)
    p.SetPosition(pt)
    ship.GetPropertySet().AddToSet("Scene Root", p)
    return ship


@pytest.mark.parametrize("native", [False, True], ids=["python", "native"])
@pytest.mark.parametrize("reason", hull_visibility.REASONS)
def test_running_lights_zero_for_every_reason_but_cloak_and_spv(
        reason, native):
    """The running-light pass ignores the instance's visible flag, so every
    hull hide must darken the lights: item D reads the mask with the
    constant exclusion (cloak: the lights fade as 1 - frac instead; the
    SPV: its hologram previews them), so a reason is darkened by
    construction. On both of item D's paths (the native kernel, and every
    ship's Python body when the cloak item did not run)."""
    r = _R()
    lit, other = _lit_ship("Lit"), _lit_ship("Other")
    s = _Session({lit: 3, other: 4})
    host_loop._register_running_lights(_RL(), s, lit, 3)
    host_loop._register_running_lights(_RL(), s, other, 4)

    def frame(hide):
        hull_visibility.begin_frame()
        if hide:
            if reason == "scope":
                _h.hide_set(3, "scope", True)   # persistent: not hide()'s
            else:
                hull_visibility.hide(3, reason)
        ran = host_loop._push_cloak_refraction(r, s, None) if native else None
        host_loop._push_running_lights(r, s, cloak_ran=ran)
        return dict(r.levels)
    base = frame(False)
    assert base[3] > 0.0 and base[4] > 0.0
    got = frame(True)
    want = base[3] if reason in ("cloak", "spv") else 0.0
    assert got[3] == want, (reason, got)
    assert got[4] == base[4]
    _h.hide_set(3, "scope", False)


def test_flush_runs_every_rendered_frame():
    src = host_frame_source.run_source()
    flush = src.find("hull_visibility.flush(")
    mark = src.find('frame_profiler.mark("r.frame")')
    assert 0 <= flush < mark
    # Outside any sim_frozen / pause conditional: same indent as the mark.
    line = src[src.rfind("\n", 0, flush) + 1:flush]
    mline = src[src.rfind("\n", 0, mark) + 1:mark]
    assert len(line) == len(mline)
    import inspect
    sim = inspect.getsource(host_loop._run_frame_sim)
    assert "hull_visibility.begin_frame()" in sim
    # The frozen branch keeps the last sync's warp decision (Task D2).
    assert sim.index("hull_visibility.begin_frame()") < sim.index(
        "hull_visibility.begin_frame(frozen=True)")
    assert "warp_hidden_iids" not in sim


def test_reset_mission_state_clears_hull_visibility():
    r = _R()
    k = object()
    m = fake_instances.make({k: 5})
    hull_visibility.begin_frame()
    hull_visibility.hide(5, "warp")
    _flush(r)
    host_loop.reset_mission_state()
    assert hull_visibility.hidden_iids() == frozenset()
    assert _h.hide_last_flush() == []
    m[k] = 5                                        # back through the door
    hull_visibility.begin_frame()
    _flush(r)
    assert r.calls == [(5, False), (5, True)]    # last-pushed was forgotten


def test_the_mask_doors_refuse_off_the_main_thread(monkeypatch):
    """AB-2: the hide mask is the flush's, the cloak item's and the running
    lights' input; no real off-main writer exists (the host frame, the
    bridge and SPV hides, the scene reconcile), so every writer door
    refuses off the main thread."""
    from engine.appc import native_combat as nc
    m = _roster(5)
    main_thread.name_main(monkeypatch, -1)
    doors = (lambda: hull_visibility.begin_frame(),
             lambda: hull_visibility.begin_frame(frozen=True),
             lambda: hull_visibility.hide(5, "bridge"),
             lambda: _h.hide_set(5, "scope", True),
             lambda: _h.hide_warp(True, None),
             hull_visibility.flush, hull_visibility.clear)
    for door in doors:
        with pytest.raises(RuntimeError, match="main thread"):
            door()
    monkeypatch.undo()
    assert hull_visibility.hidden_iids() == frozenset()
    del m
