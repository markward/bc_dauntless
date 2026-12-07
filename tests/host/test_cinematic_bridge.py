"""The Python bridge that hands cinematic mode to the native director
(spec docs/superpowers/specs/2026-12-04-cinematic-director-design.md §6).

Each bridge line in engine/host_loop.py, engine/appc/bridge_set.py and the
engine/renderer.py wrappers is temporary: removed when the camera stack goes
native. These tests pin what the bridge does, with the native submodule
stood in by spies on the engine.renderer wrappers (its own behaviour is
tests/unit/test_cinematic_bindings.py):

  - who gets the camera: F9/F1 and script-started cinematic mode resolve
    BC's DropAndWatch to the director when there is a player; a live set
    camera still wins;
  - the director's frame: interactive only for F9/F1, BC's DropAndWatch on a
    frame it cannot serve, stop() once on leaving, held at real_dt 0 under
    pause;
  - F1 again asks for the next shot; slow motion scales the accumulator's
    frame time; the letterbox takes the director's cover; a mission swap
    resets it;
  - in the real host loop, the director's pose reaches the camera push, the
    aim and audio listener, skips the hit shake and the Python DOF, and the
    director steps on the unscaled wall time.
"""
import dataclasses
import types

import pytest

import App
from engine import host_loop as hl
from engine import renderer as r
from engine.appc import top_window
from engine.appc.bridge_set import CameraObjectClass_Create
from engine.appc.camera_modes import DropAndWatchMode
from engine.appc.math import TGPoint3
from tests.helpers import bc_assets

POSE = ((100.0, 200.0, 300.0), (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 0.5)


@pytest.fixture(autouse=True)
def _fresh_top_window():
    top_window.reset_for_tests()
    yield
    top_window.reset_for_tests()


class _Spy:
    """A stand-in for one engine.renderer cinematic wrapper."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


@pytest.fixture
def spies(monkeypatch):
    s = types.SimpleNamespace(
        frame=_Spy(POSE), stop=_Spy(), reset=_Spy(), next_shot=_Spy(),
        time_scale=_Spy(1.0), cover=_Spy(0.1))
    monkeypatch.setattr(r, "cinematic_frame", s.frame)
    monkeypatch.setattr(r, "cinematic_stop", s.stop)
    monkeypatch.setattr(r, "cinematic_reset", s.reset)
    monkeypatch.setattr(r, "cinematic_next_shot", s.next_shot)
    monkeypatch.setattr(r, "cinematic_time_scale", s.time_scale)
    monkeypatch.setattr(r, "cinematic_letterbox_cover", s.cover)
    monkeypatch.setattr(hl.host_io, "framebuffer_size", lambda: (1920, 1080))
    yield s
    hl._cine_cc, hl._cine_stopped = None, False


def _current_game():
    game = App.Game_GetCurrentGame()
    if game is None:
        from engine.core.game import Game, _set_current_game
        game = Game()
        _set_current_game(game)
    return game


def _f9_with_player():
    """A player, then F9: the default InvalidCinematic -> DropAndWatch edge."""
    tw = top_window.TopWindow_GetTopWindow()
    game = _current_game()
    ship = App.ShipClass_Create("CineBridgePlayer")
    game.SetPlayer(ship)
    tw.ToggleCinematicWindow()
    return tw, game, ship


def _step(cc, player, real_dt=1.0 / 60.0, frozen=False):
    return hl._cinematic_director_step(cc, player, real_dt, 0.5, frozen=frozen)


# ── who gets the camera ──────────────────────────────────────────────────────

def test_f9_selects_director(spies):
    tw, game, ship = _f9_with_player()
    assert isinstance(game.GetPlayerCamera().GetCurrentCameraMode(),
                      DropAndWatchMode)
    got = hl._active_cutscene_camera()
    assert got is not None
    assert got[0] is game.GetPlayerCamera()
    assert got[1] is hl._CINE
    _step(got, ship)
    assert spies.frame.calls[-1][3] is True          # F9 is interactive


def test_set_camera_wins(spies):
    rival = App.ShipClass_Create("CineBridgeRival")
    rival.SetTranslate(TGPoint3(10.0, 0.0, 0.0))
    s = App.SetClass_Create()
    App.g_kSetManager.AddSet(s, "cine_bridge_set")
    cam = CameraObjectClass_Create(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0,
                                   "CutsceneCam")
    s.AddCameraToSet(cam, "CutsceneCam")
    s.SetActiveCamera("CutsceneCam")
    mode = cam.GetNamedCameraMode("Chase")
    mode.SetAttrIDObject("Target", rival)
    cam.PushCameraMode(mode)
    App.g_kSetManager.MakeRenderedSet("cine_bridge_set")
    try:
        _f9_with_player()
        got = hl._active_cutscene_camera()
    finally:
        App.g_kSetManager.DeleteSet("cine_bridge_set")
    assert got is not None
    assert got[0] is cam and got[1] is mode


def test_no_player_keeps_dropandwatch(spies):
    tw = top_window.TopWindow_GetTopWindow()
    game = _current_game()
    pcam = game.GetPlayerCamera()
    other = App.ShipClass_Create("CineBridgeWatched")
    tw.ToggleCinematicWindow()
    daw = pcam.GetNamedCameraMode("DropAndWatch")
    daw.SetAttrIDObject("Target", other)             # valid without a player
    assert game.GetPlayer() is None
    got = hl._active_cutscene_camera()
    assert got is not None
    assert got[1] is daw and got[1] is not hl._CINE


def test_script_started_cinematic_gets_director_non_interactive(spies):
    import Actions.CameraScriptActions as CSA
    game = _current_game()
    ship = App.ShipClass_Create("CineBridgeScripted")
    game.SetPlayer(ship)
    CSA.StartCinematicMode(None, 0)
    got = hl._active_cutscene_camera()
    assert got is not None and got[1] is hl._CINE
    cc, pose = _step(got, ship)
    assert pose == POSE
    player, _dt, _alpha, interactive, _w, _h = spies.frame.calls[-1]
    assert player is ship
    assert interactive is False


# ── the director's frame ─────────────────────────────────────────────────────

def test_leaving_cinematic_stops(spies):
    tw, game, ship = _f9_with_player()
    cc = hl._active_cutscene_camera()
    _step(cc, ship)
    assert spies.stop.calls == []
    _step(None, ship)
    _step(None, ship)
    assert len(spies.stop.calls) == 1


def test_none_frame_falls_back_to_dropandwatch(spies):
    tw, game, ship = _f9_with_player()
    cc = hl._active_cutscene_camera()
    _step(cc, ship)
    spies.frame.result = None                        # the director can't serve
    cc2, pose = _step(cc, ship)
    assert pose is None
    resolved = game.GetPlayerCamera().GetCurrentCameraMode()
    if resolved.IsValid():
        assert cc2 == (cc[0], resolved)
    else:
        assert cc2 is None
    assert len(spies.stop.calls) == 1


def test_pause_holds_the_director(spies):
    tw, game, ship = _f9_with_player()
    cc = hl._active_cutscene_camera()
    _step(cc, ship)
    # Paused: run() resolves no cutscene camera, the director holds its shot.
    cc2, pose = _step(None, ship, real_dt=0.25, frozen=True)
    assert cc2 is cc and pose == POSE
    assert spies.frame.calls[-1][1] == 0.0           # real_dt 0 while frozen
    assert spies.stop.calls == []


def test_f1_again_requests_next_shot(spies):
    game = _current_game()
    pcam = game.GetPlayerCamera()
    pcam.AddModeHierarchy("InvalidCinematic", "Chase")
    pcam.AddModeHierarchy("InvalidCinematic", "DropAndWatch")
    assert spies.next_shot.calls == []
    pcam.AddModeHierarchy("InvalidCinematic", "DropAndWatch")
    assert len(spies.next_shot.calls) == 1


class _Stop(Exception):
    pass


def test_time_scale_scales_frame_dt(spies, monkeypatch):
    """Slow motion: the accumulator receives the frame's wall time times the
    director's time scale. The frame stops right there (a sentinel raise)."""
    from engine.core import timestep
    spies.time_scale.result = 0.5
    seen = []

    def step_accumulator(acc, frame_dt, tick_dt, max_dt):
        seen.append(frame_dt)
        raise _Stop()
    monkeypatch.setattr(timestep, "step_accumulator", step_accumulator)
    now = [1000.0]
    monkeypatch.setattr(hl, "_frame_clock", lambda: now[0])
    ctx = types.SimpleNamespace(
        **{f.name: None for f in dataclasses.fields(hl.FrameSimContext)})
    ctx.pause = hl._PauseMenuController()
    ctx.previous_real_time = 1000.0 - 0.04
    ctx.accumulator = 0.0
    with pytest.raises(_Stop):
        hl._run_frame_sim(ctx, mx=0.0, my=0.0, cursor_in_panel=False)
    assert seen == [pytest.approx(0.02)]


def test_letterbox_takes_the_director_cover(spies):
    from engine.ui.letterbox import LetterboxAnimator

    class _R:
        def __init__(self):
            self.pushed = []

        def letterbox_set(self, covered):
            self.pushed.append(covered)
    tw, game, ship = _f9_with_player()
    _step(hl._active_cutscene_camera(), ship)
    rr, anim = _R(), LetterboxAnimator()
    hl._pump_letterbox(rr, anim, 99.0)
    assert rr.pushed[-1] == pytest.approx(0.1)
    _step(None, ship)                                # left: BC's state again
    hl._pump_letterbox(rr, anim, 99.0)
    assert rr.pushed[-1] == 0.0


class _RecordingAnimator:
    """A LetterboxAnimator that keeps every snapshot it is handed."""

    def __init__(self):
        from engine.ui.letterbox import LetterboxAnimator
        self.inner = LetterboxAnimator()
        self.snaps = []

    def update(self, dt, snap):
        self.snaps.append(dict(snap))
        return self.inner.update(dt, snap)


class _LetterboxR:
    def __init__(self):
        self.pushed = []

    def letterbox_set(self, covered):
        self.pushed.append(covered)


@pytest.mark.parametrize("script, director, want", [
    (0.125, 0.1, 0.125),          # MissionLib.GameOver's bars, larger: kept
    (0.125, 0.2, 0.2),            # the director's, larger: its own
])
def test_letterbox_with_a_script_cutscene_takes_the_larger_cover(
        spies, script, director, want):
    tw, game, ship = _f9_with_player()
    tw.StartCutscene(1.0, script, 1)
    spies.cover.result = director
    _step(hl._active_cutscene_camera(), ship)
    rr, anim = _LetterboxR(), _RecordingAnimator()
    hl._pump_letterbox(rr, anim, 99.0)
    assert anim.snaps[-1]["visible"] is True
    assert anim.snaps[-1]["transition_s"] == 0.8
    assert rr.pushed[-1] == pytest.approx(want)


def test_leaving_slides_the_bars_out(spies):
    """Exit (spec §4.5): the bars slide out over 0.8 s, not BC's 0.0 snap."""
    tw, game, ship = _f9_with_player()
    _step(hl._active_cutscene_camera(), ship)
    rr, anim = _LetterboxR(), _RecordingAnimator()
    hl._pump_letterbox(rr, anim, 99.0)
    _step(None, ship)                                # the exit frame
    hl._pump_letterbox(rr, anim, 0.4)
    exit_snap = anim.snaps[-1]
    assert exit_snap["visible"] is False
    assert exit_snap["transition_s"] == 0.8
    assert 0.0 < rr.pushed[-1] < 0.1                 # mid-slide
    _step(None, ship)                                # after it: BC's snapshot
    hl._pump_letterbox(rr, anim, 0.4)
    assert anim.snaps[-1] == tw.letterbox_snapshot()
    hl._pump_letterbox(rr, anim, 0.4)
    assert rr.pushed[-1] == 0.0                      # slid all the way out


def test_leaving_under_a_script_cutscene_keeps_its_bars(spies):
    tw, game, ship = _f9_with_player()
    tw.StartCutscene(1.0, 0.125, 1)
    _step(hl._active_cutscene_camera(), ship)
    rr, anim = _LetterboxR(), _RecordingAnimator()
    hl._pump_letterbox(rr, anim, 99.0)
    _step(None, ship)
    hl._pump_letterbox(rr, anim, 99.0)
    assert anim.snaps[-1] == tw.letterbox_snapshot()
    assert rr.pushed[-1] == pytest.approx(0.125)


def test_mission_swap_resets_director(spies):
    tw, game, ship = _f9_with_player()
    _step(hl._active_cutscene_camera(), ship)
    hl.reset_mission_state()
    assert len(spies.reset.calls) == 1
    assert hl._cine_cc is None


# ── the real host loop ───────────────────────────────────────────────────────

_MISSION = "Custom.Tutorial.Episode.M1Basic.M1Basic"
_FRAME_DT = 1.0 / 30.0


def _run_cinematic(monkeypatch, spies, frames=20):
    """Run the real host loop with the director owning every frame (the
    selection stood in: a (camera, _CINE) pair). Returns the recorded
    calls."""
    galaxy = (bc_assets.GAME_ROOT / "data" / "Models" / "Ships" / "Galaxy"
              / "Galaxy.nif")
    if not galaxy.is_file():
        pytest.skip("BC assets not available")
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    from engine import manual_aim
    from engine.appc import camera_shake as camera_shake_mod

    now = [1000.0]

    def clock():
        now[0] += _FRAME_DT
        return now[0]
    monkeypatch.setattr(hl, "_frame_clock", clock)
    monkeypatch.setattr(hl, "_active_cutscene_camera",
                        lambda: (object(), hl._CINE))
    got = types.SimpleNamespace(aim=[], audio=[], camera=[], dof=0,
                                light_eye=[])
    real_aim, real_audio = manual_aim.note_camera, hl.tick_audio
    real_set_camera, real_dof = r.set_camera, r.set_dof_params
    real_note_eye = hl._note_camera_eye

    def aim(eye, target, up, fov, *a, **k):
        got.aim.append((tuple(eye), tuple(target), tuple(up), fov))
        return real_aim(eye, target, up, fov, *a, **k)

    def audio(*, camera_position, **k):
        got.audio.append(tuple(camera_position))
        return real_audio(camera_position=camera_position, **k)

    def set_camera(**k):
        got.camera.append(k["fov_y_rad"])
        return real_set_camera(**k)

    def note_eye(eye):
        if eye is not None:
            got.light_eye.append(tuple(eye))
        return real_note_eye(eye)

    def dof(*a, **k):
        got.dof += 1
        return real_dof(*a, **k)

    def perturb(eye, target, up):
        # A visible shake: an exterior pose that went through it moves.
        return (eye[0] + 7.0, eye[1], eye[2]), target, up
    monkeypatch.setattr(manual_aim, "note_camera", aim)
    monkeypatch.setattr(hl, "tick_audio", audio)
    monkeypatch.setattr(hl, "_note_camera_eye", note_eye)
    monkeypatch.setattr(r, "set_camera", set_camera)
    monkeypatch.setattr(r, "set_dof_params", dof)
    monkeypatch.setattr(camera_shake_mod, "perturb", perturb)
    assert hl.run(_MISSION, max_ticks=frames) == 0
    return got


@pytest.fixture
def _hermetic_mods(monkeypatch, tmp_path):
    monkeypatch.setenv("DAUNTLESS_MODS_DIR", str(tmp_path / "empty_mods"))


def test_pose_feeds_audio_and_aim(monkeypatch, spies, _hermetic_mods):
    got = _run_cinematic(monkeypatch, spies)
    eye, look, up, fov = POSE
    assert spies.frame.calls, "the director never ran"
    assert got.aim and all(a == (eye, look, up, fov) for a in got.aim)
    assert got.audio and all(p == eye for p in got.audio)
    assert got.light_eye and all(p == eye for p in got.light_eye)
    assert got.camera and all(f == fov for f in got.camera)
    assert got.dof == 0                     # the director owns DOF
    # (and the eyes above are unshaken: the stand-in shake moves an eye)


def test_director_steps_on_unscaled_wall_time(monkeypatch, spies,
                                              _hermetic_mods):
    spies.time_scale.result = 0.5           # the kill shot's slow motion
    _run_cinematic(monkeypatch, spies)
    dts = [c[1] for c in spies.frame.calls[1:]]
    assert dts and all(dt == pytest.approx(_FRAME_DT) for dt in dts)
