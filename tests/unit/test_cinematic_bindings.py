"""The cinematic director's host adapter: `_dauntless_host.cinematic`
(native/src/host/cinematic_bindings.cc; spec docs/superpowers/specs/
2026-12-04-cinematic-director-design.md §5.4-5.5).

`frame()` fills the director's scene from the native stores (render roster,
mirror rows, K3 torpedo table, interp drawn poses), steps it, and while it
runs overrides the renderer's DOF, motion blur (off on a cut frame), star
scale and near-field bleed; `stop()`, `reset()` and the next `frame` that
returns None put back what it saved on its first running frame.

The scene is tests/helpers/k1_fight's combat_stress, each ship given a real
(model 0) render instance tracked by the interpolation buffer and entered in
the render roster, as the host's session map does.
"""
import math

import pytest

try:
    import _dauntless_host as _h
except ImportError:                               # pragma: no cover
    _h = None

pytestmark = pytest.mark.skipif(_h is None, reason="needs the native host module")

SHOTS = {"flyby", "underpass", "chase", "glide", "orbit", "ots", "reverse",
         "gunner", "torpedo", "kill", "drone", "crossfire", "bystander",
         "near_miss", "establishing"}
DT = 1.0 / 60.0
FB = (1920, 1080)
FAR_GU = 2000.0     # past the director's nearby radius (kNearbyGu, 900 GU)


def _iid_code(iid):
    return (iid.index << 32) | iid.generation


@pytest.fixture
def scene(monkeypatch):
    """combat_stress with every ship rendered, interp-tracked and in the
    render roster; the director reset and the renderer flags put back."""
    from tests.helpers import k1_fight as k1d
    dof0, blur0 = _h.dof_enabled(), _h.motion_blur_enabled()
    iids = []
    with monkeypatch.context() as mp:
        sc = k1d._Scene(mp, k1d.ON)
        _h.cinematic.reset()
        _h.render_roster_reset()
        sc.iid = {}
        for ship in sc.ships:
            iid = _h.create_instance(0)
            iids.append(iid)
            _h.set_instance_sim_source(iid, *ship._xform, 1.0, (0.0, 0.0, 0.0))
            _h.interp_track(iid, True, True)
            _h.render_roster_set(ship, iid, _h.handle_of(ship), _iid_code(iid))
            sc.iid[id(ship)] = iid
        try:
            yield sc
        finally:
            _h.cinematic.reset()
            _h.render_roster_reset()
            for iid in iids:
                _h.interp_track(iid, False, False)
                _h.destroy_instance(iid)
            _h.dof_set_enabled(dof0)
            _h.motion_blur_set_enabled(blur0)


def _frame(sc, dt=DT, fb=FB, interactive=True):
    return _h.cinematic.frame(sc.player, dt, 1.0, interactive, fb[0], fb[1])


def _renderer():
    return (_h.dof_enabled(), _h.motion_blur_enabled(),
            _h.procedural_sky_star_scale(), _h.dof_near_bleed())


def _move(sc, ship, offset):
    """Put `ship` at the player's position plus `offset` (sim and drawn)."""
    p = sc.player.GetWorldLocation()
    ship.SetTranslateXYZ(p.x + offset[0], p.y + offset[1], p.z + offset[2])
    _h.interp_snap(sc.iid[id(ship)])


def _others(sc):
    return [s for s in sc.ships if s is not sc.player]


def test_frame_returns_pose_and_overrides_dof(scene):
    _h.dof_set_enabled(False)
    pose = _frame(scene)
    assert pose is not None and len(pose) == 4
    eye, look, up, fov = pose
    for v in (eye, look, up):
        assert len(v) == 3 and all(math.isfinite(c) for c in v)
    assert 0.0 < fov < math.pi
    assert _h.dof_enabled() is True
    assert _h.dof_near_bleed() is True
    assert _h.cinematic.current_shot() in SHOTS


def test_frame_star_scale_follows_the_lens(scene):
    _eye, _look, _up, fov = _frame(scene)
    assert _h.procedural_sky_star_scale() == pytest.approx(
        min(1.0, math.degrees(fov) / 30.0), abs=1e-6)


@pytest.mark.parametrize("blur_before", [True, False])
def test_stop_restores_renderer(scene, blur_before):
    _h.dof_set_enabled(False)
    _h.motion_blur_set_enabled(blur_before)
    before = _renderer()
    assert _frame(scene) is not None
    assert _h.motion_blur_enabled() is False     # the first frame is a cut
    _h.cinematic.stop()
    assert _renderer() == before
    assert _h.cinematic.letterbox_cover() == 0.0


def test_reset_restores_renderer(scene):
    _h.dof_set_enabled(False)
    _h.motion_blur_set_enabled(True)
    before = _renderer()
    assert _frame(scene) is not None
    for _ in range(3):
        _frame(scene)
    assert _h.motion_blur_enabled() is True      # no cut: restored after it
    _h.cinematic.reset()
    assert _renderer() == before
    assert _h.cinematic.current_shot() == ""
    assert _frame(scene) is not None
    assert _h.cinematic.current_shot() in SHOTS
    assert _h.motion_blur_enabled() is False     # a fresh shot: a cut frame


def test_none_frame_restores_renderer(scene):
    _h.dof_set_enabled(False)
    _h.motion_blur_set_enabled(True)
    before = _renderer()
    _frame(scene)
    assert _h.cinematic.frame(None, DT, 1.0, True, *FB) is None
    assert _renderer() == before


def test_no_player_returns_none(scene):
    _h.dof_set_enabled(False)
    _h.motion_blur_set_enabled(True)
    before = _renderer()
    assert _h.cinematic.frame(None, DT, 1.0, True, *FB) is None
    assert _renderer() == before
    assert _h.cinematic.current_shot() == ""
    assert _h.cinematic.letterbox_cover() == 0.0


def test_untracked_player_returns_none(scene):
    _h.render_roster_drop(scene.player)
    before = _renderer()
    assert _frame(scene) is None
    assert _renderer() == before


def test_time_scale_one_when_idle(scene):
    assert _h.cinematic.time_scale() == 1.0
    _frame(scene)
    _h.cinematic.stop()
    assert _h.cinematic.time_scale() == 1.0


def test_letterbox_cover(scene):
    assert _h.cinematic.letterbox_cover() == 0.0
    _frame(scene, fb=(3840, 1200))
    assert _h.cinematic.letterbox_cover() == pytest.approx(0.08, abs=1e-6)
    _h.cinematic.stop()
    assert _h.cinematic.letterbox_cover() == 0.0


def test_scene_holds_the_target_at_any_distance(scene):
    target, far = _others(scene)[:2]
    scene.player.SetTarget(target)
    _move(scene, target, (FAR_GU, 0.0, 0.0))
    _move(scene, far, (0.0, FAR_GU, 0.0))
    _frame(scene)
    view = _h.cinematic._test_only_scene()
    assert view["target_id"] == _h.handle_of(target)
    assert _h.handle_of(target) in view["others"]
    assert _h.handle_of(far) not in view["others"]
    assert view["player_id"] == _h.handle_of(scene.player)


def test_scene_carries_the_players_containing_set(scene):
    _frame(scene)
    assert _h.cinematic._test_only_scene()["player_set"] == _h.handle_of(
        scene.player.GetContainingSet())


def test_pushed_fov_keeps_the_signed_off_look(scene):
    ret = _h.cinematic.frame(scene.player, DT, 1.0, True, 3840, 1200)
    band = _h.cinematic._test_only_scene()["director_fov"]
    assert ret[3] == band
    ret = _h.cinematic.frame(scene.player, DT, 1.0, True, 1920, 1080)
    band = _h.cinematic._test_only_scene()["director_fov"]
    cover = _h.cinematic.letterbox_cover()
    assert math.tan(ret[3] / 2) / math.tan(band / 2) == pytest.approx(
        (1 - 0.08) / (1 - cover), abs=1e-9)


def test_scene_skips_hidden_ships(scene):
    hidden = _others(scene)[0]
    _move(scene, hidden, (50.0, 0.0, 0.0))
    hidden.SetHidden(1)
    _frame(scene)
    assert _h.handle_of(hidden) not in _h.cinematic._test_only_scene()["others"]


def test_scene_others_are_drawn_poses(scene):
    other = _others(scene)[0]
    _move(scene, other, (40.0, 5.0, -3.0))
    _frame(scene)
    pos = _h.cinematic._test_only_scene()["others"][_h.handle_of(other)]
    assert pos == pytest.approx(_h.interp_sample(scene.iid[id(other)], 1.0)[0])


def test_scene_sees_the_player_firing(scene):
    from tests.helpers import sub_members as _sm
    _frame(scene)
    assert _h.cinematic._test_only_scene()["player_firing"] is False
    bank = scene.player.GetPhaserSystem().GetWeapon(0)
    _sm.put(bank, _firing=True)
    try:
        _frame(scene)
        assert _h.cinematic._test_only_scene()["player_firing"] is True
    finally:
        _sm.put(bank, _firing=False)


def test_scene_holds_only_the_players_torpedoes(scene):
    from tests.helpers import k3_fight
    other = _others(scene)[0]
    here = scene.player.GetWorldLocation()
    k3_fight.fire(scene.player, (here.x, here.y + 30.0, here.z), (0.0, 20.0, 0.0),
                  target=other)
    k3_fight.fire(other, (here.x, here.y - 30.0, here.z), (0.0, -20.0, 0.0),
                  target=scene.player)
    _h.torpedo_table_current()           # as K3 brings it current each tick
    _frame(scene)
    torps = _h.cinematic._test_only_scene()["player_torps"]
    assert len(torps) == 1
    assert torps[0] & (1 << 62)          # never an Object handle


@pytest.mark.parametrize("bad", [0.0, -2.0, math.nan, math.inf, -math.inf])
def test_scene_radius_ignores_a_bad_scale(scene, bad):
    """GetRadius's guard (getters_rows.cc radius_reads): a bad scale is
    ignored, so no NaN radius reaches the director."""
    scene.player.SetScale(bad)
    _frame(scene)
    radius = _h.cinematic._test_only_scene()["player_radius"]
    assert math.isfinite(radius)
    assert radius == pytest.approx(scene.player.GetRadius())


def test_scene_player_rotation_is_the_drawn_columns(scene):
    from engine.appc.math import TGMatrix3
    m = TGMatrix3()
    m.MakeZRotation(0.7)
    scene.player.SetMatrixRotation(m)
    _h.interp_snap(scene.iid[id(scene.player)])
    _frame(scene)
    rot = _h.interp_sample(scene.iid[id(scene.player)], 1.0)[1]
    cols = _h.cinematic._test_only_scene()["player_rot"]
    for j in range(3):
        assert cols[j] == pytest.approx((rot[j], rot[3 + j], rot[6 + j]))
    assert cols[0] != pytest.approx((1.0, 0.0, 0.0))    # really turned


def test_motion_blur_changed_mid_cinematic_survives_stop(scene):
    """The player turns Motion Blur off while the director runs: stop()
    restores the player's new choice, not the value saved on entry."""
    _h.motion_blur_set_enabled(True)
    for _ in range(4):
        _frame(scene)
    assert _h.motion_blur_enabled() is True      # past the cut frame
    _h.motion_blur_set_enabled(False)            # the player, mid-cinematic
    _frame(scene)
    assert _h.motion_blur_enabled() is False     # and the director keeps it
    _h.cinematic.stop()
    assert _h.motion_blur_enabled() is False


def test_motion_blur_changed_just_before_stop_survives(scene):
    _h.motion_blur_set_enabled(True)
    for _ in range(4):
        _frame(scene)
    _h.motion_blur_set_enabled(False)
    _h.cinematic.stop()
    assert _h.motion_blur_enabled() is False


def test_dof_turned_off_mid_cinematic_survives_stop(scene):
    _h.dof_set_enabled(True)
    _frame(scene)
    _h.dof_set_enabled(False)                    # Camera Realism off
    _frame(scene)
    _h.cinematic.stop()
    assert _h.dof_enabled() is False
