"""Bridge Phase 1 mission init/tick to the renderer host.

The constants below are placeholders pinned in Task 25 from the
pick_simplest_mission.py / pick_default_skybox.py scan results.
"""
from __future__ import annotations

import contextlib
import importlib
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, NamedTuple, Optional

import os as _os_mod

from engine import renderer as r
from engine import host_io
from engine import hull_visibility
from engine import paths as _paths
from engine import mods as _mods
from engine.appc.ship_iter import (
    iter_set_objects as _iter_set_objects,
    iter_active_ships as _iter_active_ships,
)
import _dauntless_host as _native_host  # required (native App layer 4a)
import engine.dev_keybindings as dev_keybindings
import engine.dev_mode as dev_mode
import engine.dev_nebula_dials as dev_nebula_dials
from engine.core import case_paths as _case_paths
from engine.core import frame_profiler
from engine.core import gc_freeze
from engine.core.tracked_instances import TrackedInstances
from engine.dev_mission_picker import MissionPicker
import engine.missions as _missions
from engine.ui.target_reticle import build_target_reticle
from engine.ui.viewscreen_bars import build_viewscreen_bars
from engine.ui.reticle_text import build_reticle_text, _ReticleCam
from engine import manual_aim
from engine import bridge_lighting as _bridge_lighting
from engine.rocks import far_tier as _far_tier
from engine.appc.windows import TacticalControlWindow
from engine.ui.letterbox import LetterboxAnimator
from engine.appc.character_position_zoom import (
    POSITION_ZOOM_SENTINEL,
    VIEWSCREEN_ZOOM_FALLBACK as _VIEWSCREEN_ZOOM_FALLBACK,
)

import math as _math

# ── Scene frustum ────────────────────────────────────────────────────────────
# The exterior scene camera and the bridge viewscreen share one frustum.
# Re-exported, not defined here: engine/cameras owns the pair because
# cameras/dof.py's MAX_FOCUS_GU is derived from the far plane, and the rest of
# the rationale (how the far plane is derived, and why the bridge/SPV/comm
# cameras keep their own) lives beside the definition in engine/cameras.
from engine.cameras import SCENE_NEAR_GU, SCENE_FAR_GU  # noqa: E402,F401

# ── Audio integration ────────────────────────────────────────────────────────
try:
    import _dauntless_host as _host_mod
    _audio_mod = _host_mod.audio
except (ImportError, AttributeError):
    _audio_mod = None

from engine.audio.engine_rumble import install_engine_rumble_listener
# Engine-rumble names come from LoadTacticalSounds.LoadSounds(); bridge/alert
# names from the real LoadBridge.LoadSounds() at mission load (against a live
# backend, since init_audio_backend() runs before the mission loads).
from engine.audio.tg_sound import TGSoundManager  # noqa: F401

# ── Per-frame imports (hoisted from function bodies; cleanup issue #2) ─────────
# These names are used on the 60 Hz tick/render path. They were originally
# imported inside their functions; hoisting is code-hygiene (a per-tick
# sys.modules dict hit removed). None of these modules import host_loop at load
# time, so there is no circular-import back-edge.
# NOTE: `import App` is intentionally NOT hoisted here. Importing the App
# shim at host_loop module-load time perturbs sound-manager init order so
# AmbBridge loads early during LoadBridge.Load (breaks a bridge-load test).
# Kept deferred inside _poll_mouse_buttons / _poll_function_keys.
from engine.audio.engine_rumble import set_muted as _rumble_set_muted
from engine.audio.bridge_ambient import set_active as _bridge_ambient_set
from engine.ui import crew_menu_hotkeys
from engine.ui import bridge_officer_picking
from engine.core.game import Game_GetCurrentGame
from engine.appc import (
    articulation,
    projectiles,
    hit_vfx,
    particles,
    ship_death,
    camera_shake,
    hit_feedback,
    combat,
    damage_eligibility,
    weapon_tactical_commands,
    render_instances,
)
from engine.appc import effect_queue as _effect_queue
from engine.appc import explosion_lights as _explosion_lights
from engine.appc import native_combat as _native_combat
from engine.appc import native_motion as _native_motion
from engine.appc import target_menu as _target_menu_mod
from engine.appc import viewscreen_static as _vss
from engine.appc import bridge_set as _bridge_set
from engine.appc import contact_refresh
from engine.appc import perception
from engine.audio import attached_sources, hum_allocator, hum_diagnostic, scene_scope
from engine.core import ids as _ids_mod
from engine import warp_vfx as _warp_vfx_mod
import time as _time_mod
# combat is imported as a module (not `from combat import apply_hit`) so call
# sites read combat.apply_hit at call time — tests monkeypatch that attribute.
from engine.core import step_memo
from engine.appc.sensor_detection import clear_undetectable_player_lock
from engine import units as _units
from engine.systems import frames as _frames
from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.ships import ShipClass
from engine.appc.ship_death import _out_of_action as _oa
from engine.appc import native_render_feed as _nrf
from engine.appc import glow_maps as _glow_maps
from engine.appc.ship_motion import _effective_motion, _cap_keep, step_vector_velocity, law_step_vector, _no_thrust
from engine.appc.subsystems import impulse_online_fraction


def _project_root_for_cef():
    """Return the project root path for resolving native/assets/ui-cef/ files."""
    from pathlib import Path
    return Path(__file__).resolve().parent.parent


_audio_backend_ready = False


def init_audio_backend() -> None:
    """Boot the audio backend (idempotent).

    Must run before the SDK's LoadBridge.Load -> LoadSounds() at mission load
    so bridge SFX load into a live backend. Null backend if OPEN_STBC_AUDIO=0.
    """
    global _audio_backend_ready
    if _audio_mod is None or _audio_backend_ready:
        return
    backend = "null" if _os_mod.environ.get("OPEN_STBC_AUDIO") == "0" else "openal"
    _audio_mod.init(backend=backend)
    _audio_backend_ready = True
    # A fresh backend starts at full gain with Doppler on: hand it the
    # player's Audio tab levels (engine.audio.volume owns the gains).
    from engine.audio import volume
    volume.attach(_audio_mod)


def init_audio() -> None:
    """Finish audio setup: backend (if not already up) + event listeners."""
    if _audio_mod is None:
        return
    init_audio_backend()
    install_engine_rumble_listener()


def shutdown_audio() -> None:
    global _audio_backend_ready
    if _audio_mod is None:
        return
    _audio_mod.shutdown()
    _audio_backend_ready = False


_music_player = None


def _music_sound_adapter(path, looping=True):
    """Adapt a loaded TGSound + its playing handle to the surface MusicPlayer
    wants: SetVolume(gain) / Stop() / .playing.

    ⚠️ MUST go through TGSoundManager.LoadSound. Constructing `TGSound(path,
    False)` directly does NOT work and fails SILENTLY: the ctor only asks the
    audio system whether a sound of that NAME is already registered
    (`_loaded = _audio.get_sound(name) != 0`, tg_sound.py) — it never reads the
    file. LoadSound is what resolves the path, reads the bytes and calls
    `_audio.load_sound(...)` before constructing the handle.

    That was the live bug behind "music not playing" (2026-08-10): every symbol
    DynamicMusic needed was implemented and reached — g_kMusicManager stopped
    appearing in the stub telemetry entirely — but each track was an unloaded
    TGSound whose Play() did nothing. No error, no log, just silence.
    tests/audio/test_music_adapter.py pins the LoadSound route so a future edit
    cannot quietly regress to direct construction.

    `looping` must reach the sound too: DynamicMusic passes bLooping through
    StartMusic, and an ambient bed that plays once and stops is not the same
    thing as one that loops.
    """
    from engine.audio.tg_sound import TGSound, TGSoundManager

    # LS_STREAMED, not LS_3D: music is 2D. `positional` is derived from the
    # loadspec inside LoadSound (positional = loadspec == LS_3D).
    snd = TGSoundManager.instance().LoadSound(path, path, TGSound.LS_STREAMED)
    if snd is None:
        return None                     # unreadable file / no audio backend

    class _MusicSound:
        def __init__(self, s, loop):
            self._snd = s
            if hasattr(s, "SetLooping"):
                s.SetLooping(1 if loop else 0)
            # Before Play: the channel is fixed when the stream starts, and
            # the Audio tab's Music slider is the Music channel.
            if hasattr(s, "SetMusic"):
                s.SetMusic()
            self._handle = s.Play()
        def SetVolume(self, gain):
            # The PLAYING stream's gain, never the shared TGSound's.
            # TGSound.SetVolume is the gain the NEXT Play() launches at
            # (minor_contact relies on that), so ramping through it made
            # every crossfade inaudible, and a track faded out to 0 launched
            # silent the next time the state machine came back to it.
            # SetGain keeps the Music category volume (native set_gain
            # multiplies it in).
            h = self._handle
            if h is not None:
                h.SetGain(gain)
        def Stop(self):
            self._snd.Stop()
        @property
        def playing(self):
            h = self._handle
            return bool(h.is_live()) if h is not None else False

    return _MusicSound(snd, looping)


def _pump_music(dt) -> None:
    """Drive the music player and advance DynamicMusic's queue.

    Without this, MusicManager and MusicPlayer are two halves that never meet:
    nothing injects the backend, nothing ramps the volume, and nothing tells
    the SDK a track ended. Lazily wired on first tick so audio boot ordering
    is untouched.
    """
    global _music_player
    import App
    mgr = getattr(App, "g_kMusicManager", None)
    if mgr is None:
        return
    if _music_player is None:
        from engine.audio.music import MusicPlayer
        _music_player = MusicPlayer(sound_factory=_music_sound_adapter)
        mgr.set_backend(_music_player)
    _music_player.update(dt)
    # A finished non-looping track advances the SDK queue. MusicPlayer.finished()
    # is False for looping tracks, so this cannot fire every frame.
    if _music_player.finished():
        mgr.notify_track_finished()


def _frame_clock() -> float:
    """The wall clock run() measures each frame's length with. A function so
    a test can drive the loop at a chosen frame rate
    (tests/host/test_frame_rate_independence.py)."""
    import time
    return time.monotonic()


def tick_audio(*, camera_position, camera_forward, camera_up, dt, player,
               source_dt=None) -> None:
    """`dt` is the frame's real elapsed time (0 under pause): the listener
    rides the camera, which moves every drawn frame, and music ramps on it.
    `source_dt` (default `dt`) is the GAME time the frame covered: attached
    sources sit on game objects, which only move when a tick runs, so their
    velocity is that movement over that time."""
    if _audio_mod is None:
        return
    # Guide §11: only the viewed FRAME is audible — stop every other frame's
    # sources before anything else touches this tick's audio state.
    # frames.viewing_set() is NOT App.g_kSetManager.GetRenderedSet() — it
    # falls back to the player's own containing (space) set whenever the
    # explicit rendered set isn't a space scene, so it does not change on a
    # bridge<->space camera toggle. See scene_scope's module docstring
    # ("Current wiring note") for what this gate does and does not cover.
    viewed = _frames.viewing_set()
    scene_scope.set_active_frame(_frames.frame_of(viewed).key if viewed is not None else None)
    # Guide §9, in order: (1) attached emitters from their nodes,
    # (2) the nearest-≤4 hum allocator, (3) the listener from the active camera.
    attached_sources.pump(dt if source_dt is None else source_dt)
    hum_allocator.maybe_update(camera_position, _time_mod.monotonic())
    # Dev-only diagnostic (F8-toggled, --developer only): a single boolean
    # short-circuit inside maybe_report keeps this out of the 60 Hz hot path
    # both in production and, by default, under --developer too -- see
    # engine.audio.hum_diagnostic's module docstring.
    hum_diagnostic.maybe_report(listener_pos=camera_position, player=player, dt=dt)
    px, py, pz = camera_position
    fx, fy, fz = camera_forward
    ux, uy, uz = camera_up
    _audio_mod.update(px, py, pz, fx, fy, fz, ux, uy, uz, dt)
    # Music ramps on the same dt as the rest of the audio layer. Under pause
    # this function is skipped and run() calls _pump_music_paused instead.
    _pump_music(dt)


def _pump_music_paused(dt) -> None:
    """Drive the music on real time while the sim is frozen.

    BC's music plays on through a pause (stbc-oracle music probe Q3,
    UtopiaModule.Pause for 20 s mid-fight): the combat track that ends during
    the pause is followed by the next one, and the one after that comes 30 s
    of real time later. The streams already play on in OpenAL; this keeps the
    track-done event and the fades moving with them, so a track that ends
    under pause is not followed by silence until the game resumes. `dt` is
    the frame's real elapsed time, clamped as run() clamps it."""
    _pump_music(dt)


def _bootstrap_firing_pipeline() -> None:
    """Bring up the SDK-faithful input chain + tactical-control window
    after audio is alive.  Registers default keybindings, installs
    TacticalInterfaceHandlers on the TCW, loads weapon SFX names.

    Idempotent against re-entry — DefaultKeyboardBinding ends up
    registering the same WC entries / bindings each call, which is fine
    because the registration tables are dicts keyed by (WC, KS).

    All SDK imports are guarded: any missing shim surface is logged as a
    warning but never crashes the host loop.
    """
    # Install the sensor-damage AI gate first so it is live regardless of
    # whether any later pipeline step short-circuits. Idempotent.
    from engine.appc.ai_sensor_gate import install_ai_sensor_gate
    install_ai_sensor_gate()

    from engine.appc import science_scan_labels
    science_scan_labels.install()

    # Helm's delayed AddHailButton re-check (sensor continuity spec, Guards).
    # Safe at boot: E5M2 is simply absent from sys.modules yet, so only the
    # Helm half installs here -- the E5M2 half installs once that module is
    # imported (see _init_mission).
    from engine.appc import sensor_mission_guards
    sensor_mission_guards.install()

    # Helm "Orbit": scale BC's orbit altitude with the planet radius (Mark,
    # 2026-10-07, option C). Wraps AI.Player.OrbitPlanet.CreateAI, which
    # HelmMenuHandlers.OrbitPlanet resolves by module attribute at click time.
    # Idempotent; never raises.
    from engine import orbit_altitude
    orbit_altitude.install()

    import App

    # Default destination for fire events.
    tcw = App.TacticalControlWindow_GetTacticalControlWindow()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)

    # Register WC_* unicode keys with the input manager.  Without this,
    # OnKeyDown(WC_RBUTTON) etc. silently no-op because the key isn't in
    # g_kInputManager._registered.  KeyConfig.MapScancodes registers
    # every keyboard scancode plus mouse buttons (WC_LBUTTON / WC_RBUTTON
    # / WC_MBUTTON) the SDK knows about.
    try:
        import KeyConfig
        KeyConfig.MapScancodes()
    except Exception as _e:
        print(f"[host_loop] WARNING: KeyConfig.MapScancodes() failed: {_e}",
              flush=True)

    # Register the canonical key + binding tables (SDK script).
    try:
        import DefaultKeyboardBinding
        DefaultKeyboardBinding.Initialize()
    except Exception as _e:
        print(f"[host_loop] WARNING: DefaultKeyboardBinding.Initialize() failed: {_e}",
              flush=True)

    # NOTE: TacticalInterfaceHandlers.Initialize (fire / targeting / camera /
    # turn handlers on the TCW) is deliberately NOT called here. The TCW
    # singleton is recreated by reset_sdk_globals on every mission (re)load,
    # which orphans any handlers registered on the boot instance; so that
    # function is the sole registrar, re-wiring the fresh TCW each load. Doing
    # it here too would double-register on the boot mission (double fire per
    # keypress).

    # Load weapon SFX via the SDK's canonical sound script — no hard-coded
    # names anywhere in the engine.  "Galaxy Phaser Start"/"Loop", "Photon
    # Torpedo", "Tractor Beam", etc. get registered with file paths the
    # SDK script encodes.
    try:
        import LoadTacticalSounds
        LoadTacticalSounds.LoadSounds()
    except Exception as _e:
        print(f"[host_loop] WARNING: LoadTacticalSounds.LoadSounds() failed: {_e}",
              flush=True)

    # Damage-impact sounds — Shield Hit + Subsystem Critical pool.
    # Depends on LoadTacticalSounds having loaded first (rebinds
    # GetRandomSound from there).
    try:
        import LoadDamageHitSounds
        LoadDamageHitSounds.LoadSounds()
    except Exception as _e:
        print(f"[host_loop] WARNING: LoadDamageHitSounds.LoadSounds() failed: {_e}",
              flush=True)

    # NOTE: MissionLib.FriendlyFireHandler registration is deliberately
    # NOT done here.  The SDK script (sdk/.../MissionLib.py:3699) calls
    # pObject.CallNextHandler(pEvent) — pObject is the broadcast `dest`
    # field, which mission setup populates with the running mission via
    # AddBroadcastPythonFuncHandler(ET_WEAPON_HIT, pMission, ...).  We
    # don't have a mission to bind at bootstrap time, so we leave the
    # registration to whatever mission script wants it.  Per-ship hit
    # events still flow via SetDestination(target) in combat.apply_hit.


def _poll_mouse_buttons(host) -> None:
    """Forward host-side mouse rising/falling edges into g_kInputManager.

    `host` supplies the `keys` constant submodule (button codes). The
    button-edge queries route through host_io, which no-ops safely when the
    native module is absent (e.g. headless test setup without a window).
    No-op when host lacks the `keys` submodule.
    """
    if host is None or not hasattr(host, "keys"):
        return
    import App  # deferred: module-top import reorders sound-manager init
    # Left-click → phasers (primary), right-click → torpedoes (secondary),
    # middle-click → disruptors/pulse weapons (tertiary).  Matches the SDK's
    # DefaultKeyboardBinding mouse bindings (WC_LBUTTON/RBUTTON/MBUTTON).
    for glfw_btn, wc in (
        (host.keys.MOUSE_BUTTON_LEFT,   App.WC_LBUTTON),
        (host.keys.MOUSE_BUTTON_RIGHT,  App.WC_RBUTTON),
        (host.keys.MOUSE_BUTTON_MIDDLE, App.WC_MBUTTON),
    ):
        if host_io.mouse_button_pressed(glfw_btn):
            App.g_kInputManager.OnKeyDown(wc)
        if host_io.mouse_button_released(glfw_btn):
            App.g_kInputManager.OnKeyUp(wc)


# Previous-frame F-key levels for edge detection (host has key_pressed for
# rising edges but no key_released; deriving both edges from key_state keeps
# the pair symmetric). Module-level so tests can reset it.
_fn_key_prev: dict = {}


def _poll_key_table(keymap, suppress: bool = False,
                    raw_only: bool = False) -> None:
    """Edge-detect each (glfw_key, WC_code) in `keymap` and forward rising/
    falling edges to g_kInputManager.OnKeyDown/OnKeyUp.  Shares the module
    _fn_key_prev level cache so every polled key derives both edges from
    host_io.key_state (the host exposes key_pressed for rising edges but no
    key_released).

    While `suppress` is true (ALT/CTRL held) every key in the table reads as
    UP: the chord poller owns modified keys, and a held base key (e.g. fire)
    gets a clean falling edge.

    `raw_only` routes the edges to OnRawKeyDown/OnRawKeyUp instead — BC's raw
    ET_KEYBOARD window event WITHOUT the ET_INPUT_* binding translation.  See
    TGInputManager._emit_raw for why the general key stream takes that half
    only.  Because every caller shares _fn_key_prev, no glfw key may appear in
    two tables; _poll_raw_keyboard excludes the keys the other pollers own.
    """
    import App  # deferred: module-top import reorders sound-manager init
    down_name, up_name = (("OnRawKeyDown", "OnRawKeyUp") if raw_only
                          else ("OnKeyDown", "OnKeyUp"))
    for glfw_key, wc in keymap:
        down = (not suppress) and bool(host_io.key_state(glfw_key))
        was_down = _fn_key_prev.get(glfw_key, False)
        if down and not was_down:
            getattr(App.g_kInputManager, down_name)(wc)
        elif was_down and not down:
            getattr(App.g_kInputManager, up_name)(wc)
        _fn_key_prev[glfw_key] = down


# Previous-frame chord levels, keyed by WC chord code. Module-level so
# tests can reset it (mirrors _fn_key_prev).
_chord_prev: dict = {}


def _modifier_state(host):
    """(alt, ctrl, shift) held-state off the raw host key levels.  Safe on
    a stale binary whose keys submodule predates the modifier exports."""
    keys = getattr(host, "keys", None) if host is not None else None
    if keys is None or not hasattr(keys, "KEY_LEFT_ALT"):
        return (False, False, False)

    def _held(*names):
        return any(
            bool(host_io.key_state(getattr(keys, n)))
            for n in names if hasattr(keys, n)
        )

    return (
        _held("KEY_LEFT_ALT", "KEY_RIGHT_ALT"),
        _held("KEY_LEFT_CONTROL", "KEY_RIGHT_CONTROL"),
        _held("KEY_LEFT_SHIFT", "KEY_RIGHT_SHIFT"),
    )


def _dev_gated_chords():
    """SDK binds these debug cheats unconditionally (retail BC shipped them
    live); dauntless keeps production cheat-free per the dev_combat_cheats
    convention — Mark's call, 2026-07-16 spec."""
    import App  # deferred: module-top import reorders sound-manager init
    return {App.WC_CAPS_K, App.WC_CAPS_R, App.WC_CAPS_G, App.WC_CTRL_Q}


def _chord_overrides():
    """Chords that drive a live-verified direct action instead of the WC
    event pipeline: the SDK ToggleTractorBeam chain (window handler
    resolution + CallNextHandler + event re-fire) does not reliably reach
    the TacWeaponsCtrl in our engine — see App.ToggleTractorFromInput."""
    import App  # deferred: module-top import reorders sound-manager init
    return {
        App.WC_ALT_T: App.ToggleTractorFromInput,
        App.WC_ALT_C: App.ToggleCloakFromInput,
    }


def _poll_modifier_chords(host) -> None:
    """Edge-detect every modifier+key chord the SDK can bind (ALT/CTRL/
    Shift × letters, digits, F-keys) and feed rising edges to
    g_kInputManager.OnChordDown (KS_KEYDOWN + KS_NORMAL — the SDK binds
    each chord under exactly one state) and falling edges to OnKeyUp.
    CAPS_ chords are Shift+key: KeyConfig registers them with KY_SHIFT.
    Replaces the bespoke _poll_tractor_toggle/_poll_cloak_toggle pair."""
    keys = getattr(host, "keys", None) if host is not None else None
    if keys is None or not hasattr(keys, "KEY_LEFT_ALT"):
        return
    alt, ctrl, shift = _modifier_state(host)
    if not (alt or ctrl or shift) and not _chord_prev:
        return
    import App  # deferred: module-top import reorders sound-manager init
    import engine.dev_mode as dev_mode
    from engine.appc.input import MODIFIER_CHORDS
    mod_held = {"ALT": alt, "CTRL": ctrl, "CAPS": shift}
    gated = _dev_gated_chords()
    overrides = _chord_overrides()
    for mod, base_name, wc in MODIFIER_CHORDS:
        glfw_key = getattr(keys, "KEY_" + base_name, None)
        if glfw_key is None:
            continue
        down = mod_held[mod] and bool(host_io.key_state(glfw_key))
        was_down = _chord_prev.get(wc, False)
        if down and not was_down:
            if wc in gated and not dev_mode.is_enabled():
                pass
            elif wc in overrides:
                overrides[wc]()
            else:
                App.g_kInputManager.OnChordDown(wc)
        elif was_down and not down:
            if wc not in overrides and (
                    wc not in gated or dev_mode.is_enabled()):
                App.g_kInputManager.OnKeyUp(wc)
        if down:
            _chord_prev[wc] = True
        else:
            _chord_prev.pop(wc, None)


def _poll_function_keys(host, input_map) -> None:
    """Forward the crew-talk keys (F1-F5 by default) plus the fixed cinematic
    keys (F6, F9) into g_kInputManager.

    The physical key for each crew-talk action comes from `input_map`; the
    WC_F1..F5 code feeding the BC binding stays fixed, so DefaultKeyboardBinding's
    WC_F1→ET_INPUT_TALK_TO_* mapping is unchanged — only which key drives each
    WC slot is remappable.  See docs/superpowers/specs/2026-06-12-bridge-menu-hotkeys-design.md.

    `host` supplies the modifier key levels via `_modifier_state`, used only
    to suppress these bindings while ALT/CTRL is held (a chord poller owns
    those combinations instead); kept in the signature for callsite symmetry
    with the other pollers.
    """
    import App  # deferred: module-top import reorders sound-manager init
    alt, ctrl, _shift = _modifier_state(host)
    suppress = alt or ctrl
    _keys = getattr(host_io._h, "keys", None)
    _table = [
        (input_map.code("talk_helm"),        App.WC_F1),
        (input_map.code("talk_tactical"),    App.WC_F2),
        (input_map.code("talk_xo"),          App.WC_F3),
        (input_map.code("talk_science"),     App.WC_F4),
        (input_map.code("talk_engineering"), App.WC_F5),
    ]
    # Cinematic mode: F9 toggles it, F6 selects FreeOrbit. Fixed keys, not
    # input_map actions. F7/F8 are deliberately absent — dev keybindings own
    # those (engine/dev_keybindings.py).
    # F9 listed ahead of F6: test_f9_and_f6_edges_are_forwarded exercises a
    # frame where F9 releases and F6 presses simultaneously, and
    # _poll_key_table appends edges in table order — F9's "up" must land
    # before F6's "down" to match g_kInputManager's expected call order.
    if _keys is not None:
        _table.append((getattr(_keys, "KEY_F9", -1), App.WC_F9))
        _table.append((getattr(_keys, "KEY_F6", -1), App.WC_F6))
    _poll_key_table(tuple(_table), suppress=suppress)


def _poll_fire_keys(host, input_map) -> None:
    """Forward the weapon-fire keys (F/X/G by default) into g_kInputManager.

    Primary → ET_INPUT_FIRE_PRIMARY (phasers), Secondary → SECONDARY (torpedoes),
    Tertiary → TERTIARY (disruptors/pulse weapons).  The physical key for each
    comes from `input_map`; the WC_F/WC_X/WC_G codes feeding the BC binding stay
    fixed (DefaultKeyboardBinding.py:96-103 maps them to the fire events, and
    TacticalInterfaceHandlers routes those to FireWeapons → StartFiring with
    keydown=1/keyup=0).

    Firing still requires a selected target — FireWeapons no-ops when
    pShip.GetTarget() is None.

    `host` supplies the modifier key levels via `_modifier_state`, used only
    to suppress these bindings while ALT/CTRL is held (a chord poller owns
    those combinations instead); kept in the signature for callsite symmetry
    with the other pollers.
    """
    import App  # deferred: module-top import reorders sound-manager init
    alt, ctrl, _shift = _modifier_state(host)
    suppress = alt or ctrl
    _poll_key_table((
        (input_map.code("fire_primary"),   App.WC_F),
        (input_map.code("fire_secondary"), App.WC_X),
        (input_map.code("fire_tertiary"),  App.WC_G),
        # Manual Aim toggle: WC_H -> ET_INPUT_TOGGLE_PICK_FIRE
        # (DefaultKeyboardBinding.py:154) -> TacticalControlHandlers.
        # TogglePickFire, registered on the TCW by manual_aim.
        # register_toggle_handler. Binding path (not raw) on purpose: this
        # key's ET_INPUT_* consumer is live and wanted.
        (input_map.code("manual_aim"),     App.WC_H),
    ), suppress=suppress)


# Keys the general raw poller must never claim: bare modifiers (the chord
# poller owns modified presses, and BC has no WC entry for a lone Alt/Ctrl/
# Shift/Super anyway).  Everything else the host exposes that our WC table also
# names is forwarded — see _raw_key_pairs.
_RAW_KEY_EXCLUDE_NAMES: frozenset = frozenset((
    "LEFT_ALT", "RIGHT_ALT", "LEFT_CONTROL", "RIGHT_CONTROL",
    "LEFT_SHIFT", "RIGHT_SHIFT", "LEFT_SUPER", "RIGHT_SUPER",
))

# Cache of the (glfw_key, WC_code) scan, keyed by the host `keys` submodule
# object (constant for a process, but tests swap fakes in). Module-level so
# tests can invalidate it.
_raw_key_pairs_cache: tuple = ()
_raw_key_pairs_host = None


def _raw_key_pairs(host) -> tuple:
    """[(glfw_key, WC_code)] for every key the host exposes that BC also names.

    Derived, not hand-listed, so the day host_bindings.cc exports another key
    it becomes available to SDK ET_KEYBOARD handlers with no second edit here.
    The WC lookup goes to engine.appc.input's real module globals rather than
    App.<name>: App's module __getattr__ hands back a _NamedStub for undefined
    WC_ names, whose int() is 0, which would silently map several host keys
    onto slot 0.
    """
    global _raw_key_pairs_cache, _raw_key_pairs_host
    keys = getattr(host, "keys", None) if host is not None else None
    if keys is None:
        return ()
    if _raw_key_pairs_host is keys:
        return _raw_key_pairs_cache
    from engine.appc import input as _input_mod
    pairs = []
    for attr in sorted(dir(keys)):
        if not attr.startswith("KEY_"):
            continue
        name = attr[len("KEY_"):]
        if name in _RAW_KEY_EXCLUDE_NAMES:
            continue
        glfw_key = getattr(keys, attr, None)
        wc = getattr(_input_mod, "WC_" + name, None)
        if isinstance(glfw_key, int) and isinstance(wc, int):
            pairs.append((glfw_key, wc))
    _raw_key_pairs_cache = tuple(pairs)
    _raw_key_pairs_host = keys
    return _raw_key_pairs_cache


def _owned_glfw_keys(input_map) -> set:
    """GLFW codes already forwarded by _poll_fire_keys / _poll_function_keys.

    Those two pollers go through _emit, which ALREADY raw-dispatches, and they
    share _fn_key_prev with us — forwarding their keys here would both
    double-deliver the keystroke and corrupt the shared edge cache.

    F6/F9 are fixed cinematic keys (not input_map actions) that
    _poll_function_keys also owns; read defensively via host_io._h since the
    native host may be absent (headless).
    """
    owned = {input_map.code(a) for a in (
        "fire_primary", "fire_secondary", "fire_tertiary", "manual_aim",
        "talk_helm", "talk_tactical", "talk_xo",
        "talk_science", "talk_engineering",
    )}
    _keys = getattr(host_io._h, "keys", None)
    if _keys is not None:
        owned.add(getattr(_keys, "KEY_F6", -1))
        owned.add(getattr(_keys, "KEY_F9", -1))
    return owned


def _poll_raw_keyboard(host, input_map) -> None:
    """Forward the general key stream as BC's raw ET_KEYBOARD window event.

    BC delivers every keystroke to the window chain as ET_KEYBOARD *in
    addition* to whatever ET_INPUT_* action the binding table produces; SDK
    scripts hook it with AddPythonFuncHandlerForInstance(App.ET_KEYBOARD, ...)
    — E1M1.CrewIntros:1971 registers SkipOpeningSequence that way, which is
    what makes "Press 's' to skip introduction" work.  Without this poller the
    only keys that ever reached g_kInputManager were mouse buttons, the
    crew-talk F-keys, the fire keys and the ALT/CTRL/CAPS chords, so no such
    handler ever fired.

    Raw half only (OnRawKeyDown/Up) — see TGInputManager._emit_raw: the
    ET_INPUT_* half of these keys has live consumers that would fight our
    host-side flight controls.

    Suppressed on ALT, CTRL, *and* Shift — stricter than _poll_fire_keys /
    _poll_crew_talk_keys, which deliberately keep firing under Shift.  Those
    two map a physical key to a FIXED WC slot (the key that fires phasers is
    still "fire", shifted or not), so there is nothing for Shift to change.
    This poller's whole job is different: it reports WHICH CHARACTER the SDK
    should see, and BC registers the shifted variant of every letter as a
    distinct WC code with its own label (KeyConfig.py: WC_S -> "s",
    WC_CAPS_S -> "S"). The chord poller already owns shifted presses and
    emits that correct WC_CAPS_* code via OnChordDown -> _emit, which raw-
    dispatches too — so suppressing the bare key here does not silence
    Shift+<letter>, it just stops this poller from ALSO reporting the wrong
    (unshifted) character underneath it.  Without this, Shift+S made E1M1's
    skip prompt fire on the bare WC_S label ("s") even though BC's own
    WC_CAPS_S carries the distinct label "S", which fails BC's comparison.
    """
    pairs = _raw_key_pairs(host)
    if not pairs:
        return
    owned = _owned_glfw_keys(input_map)
    alt, ctrl, shift = _modifier_state(host)
    _poll_key_table(
        tuple(p for p in pairs if p[0] not in owned),
        suppress=(alt or ctrl or shift), raw_only=True)


_fullscreen_chord_prev: bool = False


def _poll_fullscreen_chord(host, panel) -> None:
    """Alt+Enter toggles full screen — production, not a dev keybinding.

    Routed through the Configuration panel's own `toggle:fullscreen` branch
    rather than calling the renderer directly, so one code path moves all
    three pieces of state together: the window, the row the player sees, and
    the persisted value.  A hotkey that changed the window without the other
    two would leave the panel claiming "Off" over a full-screen window, and
    the next launch would disagree with the screen the player left.

    NOT a BC binding and not in MODIFIER_CHORDS (which covers ALT/CTRL/Shift
    × letters, digits and F-keys only), so Enter carries no WC_ALT_ENTER code
    to collide with.  _poll_raw_keyboard suppresses itself while Alt is held,
    so this press never also reaches SDK ET_KEYBOARD handlers.

    Enter's code comes from engine.input_map's table, NOT from `host.keys`:
    the native keys submodule does not export KEY_ENTER (67 names, Enter not
    among them), so reading it from there is a guaranteed silent no-op — as
    the first live test of this hotkey proved.  input_map already carries
    "Enter": 257, host_io.verify_keys pins that table against the host's, and
    _handle_controls_capture reads its codes the same way.

    Own rising edge off `key_state`, deliberately not `host.key_pressed`:
    that edge cache is only correct for a key polled every frame, and this
    one is read only while Alt is down.  The first poll after Alt went down
    would otherwise report an Enter pressed long before it.

    Two things suppress it, both of which would be stolen keystrokes:
    _handle_controls_capture is documented as the SOLE consumer of a press
    while the Controls tab awaits a key, and KeyGate already makes every
    key_state read False while a CEF text field holds the keyboard.

    A suppressed frame still RECORDS the level.  Clearing it instead would
    make a chord held across the end of a capture fire the instant capture
    ended, so one keystroke would both bind a key and toggle the window —
    the player released nothing, so there is no second press to honour.
    """
    global _fullscreen_chord_prev
    from engine.input_map import GLFW_KEYS
    enter = GLFW_KEYS["Enter"]
    alt, _ctrl, _shift = _modifier_state(host)
    down = alt and bool(host_io.key_state(enter))
    suppressed = (panel is None
                  or getattr(panel, "capturing_action", None) is not None)
    if down and not _fullscreen_chord_prev and not suppressed:
        panel.dispatch_event("toggle:fullscreen")
    _fullscreen_chord_prev = down


_skip_dialogue_prev: bool = False


def _poll_skip_dialogue(host, input_map) -> None:
    """Backspace (remappable: skip_dialogue) skips the current dialogue line.

    BC binds WC_BACKSPACE → ET_INPUT_SKIP_EVENTS (DefaultKeyboardBinding.py:120)
    and every interface handler routes that to TacticalInterfaceHandlers.SkipEvents,
    which calls App.TGActionManager_SkipEvents().  Our engine doesn't run the SDK
    keyboard-binding path, so poll the physical key here: broadcast the SDK event
    (any mission-registered ET_INPUT_SKIP_EVENTS handler still hears it) and call
    the Appc endpoint directly.  A double SkipEvents from both paths is harmless —
    the second call finds nothing left to skip.

    Rising-edge only.  The callsite sits inside the `not pause.sim_frozen` sim
    block, so Backspace typed into pause-menu panels (Controls remap capture,
    config fields) never skips dialogue.
    """
    global _skip_dialogue_prev
    del host  # noqa: F841 — key reads go through host_io, not this handle.
    down = bool(host_io.key_state(input_map.code("skip_dialogue")))
    if down and not _skip_dialogue_prev:
        import App  # deferred: module-top import reorders sound-manager init
        ev = App.TGEvent_Create()
        ev.SetEventType(App.ET_INPUT_SKIP_EVENTS)
        App.g_kEventManager.AddEvent(ev)
        App.TGActionManager_SkipEvents()
    _skip_dialogue_prev = down


def _articulated_running_lights(ship, iid, specs, severed_mask=None) -> tuple:
    """The 9-tuples to send for `specs` (rest positions), each light carried
    by the articulated part it sits on and dropped if that part was severed
    (`_part_pose_at`) -- a rig part, or a structure part in `severed_mask`
    (read here when None). The part is the light's explicit physical parent
    when set, else the geometric `part_for_mount` rule, via
    `physical_parents.part_for_property`."""
    from engine.appc import part_pose
    from engine.appc.physical_parents import PropRef
    out = []
    for s in specs:
        t = s.as_tuple()
        # The live property when the spec carries one, so a Save in the SPV
        # reaches these spawn-time specs without a respawn.
        prop = s.prop if s.prop is not None else PropRef(s.name,
                                                         s.physical_parent)
        pose = _part_pose_at(ship, iid, s.pos, prop=prop,
                             severed_mask=severed_mask)
        if pose is _PART_SEVERED:
            continue
        if pose is not None:
            t = part_pose.apply(pose, s.pos) + t[3:]
        out.append(t)
    return tuple(out)


def _register_running_lights(r, session, ship, iid) -> None:
    """Send a ship's BlinkingLightProperty running lights to native at spawn
    (running-lights spec §4.3). Unlit ships send nothing. The rest specs and
    the sent list are kept so `_push_running_lights` can re-send when an
    articulated part moves or a structure part breaks off."""
    from engine.appc import hull_breakup, running_lights
    specs = running_lights.lights_for(ship)
    if not specs:
        return
    phase = running_lights.phase_for(ship)
    session.ship_running_lights[iid] = phase
    mask = hull_breakup.severed_mask(iid)
    sent = _articulated_running_lights(ship, iid, specs, severed_mask=mask)
    session.ship_running_light_specs[iid] = (tuple(specs), sent, mask)
    r.set_running_lights(iid, list(sent), phase)


def _restore_running_lights(r, session, ship, iid) -> None:
    """The SPV closed over `iid` (SPV running-lights spec §3.5): put back
    what spawn sent -- the last sent list with its phase -- or, for a ship
    unlit at spawn, remove the preview so no orphan lights stay in native."""
    if session is not None and iid in session.ship_running_lights:
        sent = session.ship_running_light_specs[iid][1]
        r.set_running_lights(iid, list(sent), session.ship_running_lights[iid])
    else:
        r.set_running_lights(iid, [], 0.0)


def _resend_articulated_running_lights(r, session, ship, iid, phase) -> None:
    """Re-send `ship`'s lights when an articulated part has moved them, or a
    structure part has broken off, since the last send. Native caches
    positions at send time and places them only through the hull's own
    matrix, so a part's pose -- or its loss -- reaches the lights ONLY
    through here. An unrigged ship costs one rig lookup and one severed-mask
    read, and is re-labelled only when that mask has changed."""
    record = session.ship_running_light_specs.get(iid)
    if record is None:
        return
    from engine.appc import articulation, hull_breakup
    specs, last, last_mask = record
    mask = hull_breakup.severed_mask(iid)
    if mask == last_mask and not articulation.posed_part_names(ship):
        return
    sent = _articulated_running_lights(ship, iid, specs, severed_mask=mask)
    session.ship_running_light_specs[iid] = (specs, sent, mask)
    if sent != last:
        r.set_running_lights(iid, list(sent), phase)


def _push_running_lights(r, session, preview_iids=(), cloak_fracs=None) -> None:
    """Per-frame running-light brightness + dials (spec §4.3). Level folds in
    death, power-plant state and the live cloak fraction; a vanished ship, or
    one whose hull the host loop hides, is sent 0. No lit ships => no calls.

    The pass ignores the instance's visible flag on purpose (a cloaking hull
    is hidden while its lights fade), so every OTHER hull hide must be
    mirrored here or the lights float on their own: `session.scope_hidden`
    and every `engine.hull_visibility` reason except two. Cloak is left out
    because the lights fade as 1 - frac instead (`running_lights.level_for`);
    the Ship Property Viewer is left out because its hologram previews the
    lights (OUR design). Everything else, warp transit and bridge view
    included, darkens them.

    `preview_iids` are the instances the open Ship Property Viewer is
    previewing lights on (SPV running-lights spec §3.5): their articulated
    re-send is skipped, or the SPV's own pose forcing would overwrite the
    preview with the spawn lights. Closing the SPV restores them
    (`_restore_running_lights`). Empty outside the SPV.

    `cloak_fracs` is this frame's {iid: GetTransitionFraction} from
    `_push_cloak_refraction`. The native item D (engine/appc/
    native_render_feed.py, native App layer Stage 2) reads the level from
    the combat mirror and takes the fraction from it; without it (None)
    every ship runs `_running_level_python`, as do gated and SPV-previewed
    ships (a row-less one is refused: level 0.0; Stage 3e Task 6).
    """
    lit = getattr(session, "ship_running_lights", None)
    if not lit:
        return
    import App  # deferred, as elsewhere in this module (sound-manager init order)
    from engine.appc import running_light_dials
    from engine.appc import native_render_feed as _nrf
    now = App.g_kUtopiaModule.GetGameTime()
    by_iid = {iid: ship for ship, iid in session.ship_instances.items()}
    hidden = (set(getattr(session, "scope_hidden", ()))
              | hull_visibility.hidden_iids(exclude=("cloak", "spv")))
    levels = []
    pending = []
    for iid, phase in lit.items():
        ship = by_iid.get(iid)
        if ship is None or iid in hidden:
            levels.append((iid, 0.0))
            continue
        if iid not in preview_iids:
            try:
                _resend_articulated_running_lights(r, session, ship, iid, phase)
            except Exception as _e:
                dev_mode.log_swallowed("running light articulation", _e)
        levels.append(None)             # filled below, in roster order
        pending.append((ship, iid, phase))
    if pending:
        # The Ship Property Viewer's previewed ship runs the Python body
        # (spec §6 call 10, our design): its lights preview and live edits.
        native = _nrf.running_levels(
            pending, cloak_fracs, now,
            force_python=set(preview_iids) | hull_visibility.hidden_for("spv"))
        got, python = native
        for ship, iid, phase in python:
            got[iid] = _running_level_python(ship, iid, phase, now)
        it = iter(pending)
        for i, v in enumerate(levels):
            if v is None:
                iid = next(it)[1]
                levels[i] = (iid, got[iid])
    r.set_running_light_levels(levels)
    d = running_light_dials.current()
    r.set_running_light_dials(d["size_gu_per_radius"], d["min_px"], d["intensity"])


def _running_level_python(ship, iid, phase, now) -> float:
    """One ship's running-light level, in Python: the per-ship fallback of
    the native item D (a gated or SPV-previewed ship) and, with
    the native render feed off, every ship."""
    from engine.appc import running_lights
    frac = 0.0
    get_cloak = getattr(ship, "GetCloakingSubsystem", None)
    cloak = get_cloak() if get_cloak is not None else None
    if cloak is not None:
        frac = float(cloak.GetTransitionFraction())
    try:
        return running_lights.level_for(ship, frac, now, phase)
    except Exception as _e:
        dev_mode.log_swallowed("running light level", _e)
        return 0.0


def _push_cloak_refraction(r, session, player) -> None:
    """Per-frame cloak VFX wiring.

    For each cloak-capable ship: hide the opaque hull the moment cloaking
    *begins* (``frac > 0``) and hand the hull over to the cloak pass, which
    re-draws it as a translucent, glow-keyed, refracting shell.  Because the
    shell owns the hull for the whole transition, its opacity fades gradually
    (no instant pop at ``frac == 1``) and it shimmers/wobbles as it engages.

    Push list:
      * ``frac <= 0`` — fully decloaked: hull visible, not pushed.
      * ``0 < frac < 1`` — transition (any ship): hull hidden, pushed so it
        shimmers and fades out.
      * ``frac >= 1`` **player** — pushed at ``1.0`` (the player keeps a faint,
        glow-keyed textured hull so the pilot can place the ship).
      * ``frac >= 1`` **enemy** — hidden and NOT pushed: truly invisible,
        preserving BC stealth gameplay.

    The hide is a `hull_visibility` reason recomputed from the live cloak
    state every frame, so any decloak — including an InstantDecloak that skips
    the DECLOAKING state — drops it with no leaked bookkeeping, and a decloaked
    ship is no longer re-shown over a warp / bridge / SPV hide.

    The decision per ship is native (item C, engine/appc/native_render_feed
    .py, native App layer Stage 2: read from the combat mirror's cloak row);
    `_cloak_decision_python` is the per-ship fallback (gated ships; a
    row-less one is refused, Stage 3e Task 6) and, with the native render feed off, every ship's.

    Returns {iid: frac} for every ship whose cloak is engaged this frame
    (frac > 0), pushed or hidden: `_push_running_lights`'s cloak_fracs."""
    if session is None:
        return {}
    ships = getattr(session, "ship_instances", None)
    if not ships:
        r.set_cloak_ships([])
        return {}
    from engine.appc import native_render_feed as _nrf
    scope_hidden = getattr(session, "scope_hidden", ())
    # Hidden by the render scope: no hull, no shell.
    pairs = [(ship, iid) for ship, iid in list(ships.items())
             if iid not in scope_hidden]
    decided, python = _nrf.cloak(pairs, player)
    for ship, iid in python:
        d = _cloak_decision_python(ship, player)
        if d is not None:
            decided[iid] = d
    cloak_list = []
    fracs = {}
    for _ship, iid in pairs:
        d = decided.get(iid)
        if d is None:
            continue                          # no cloak, or fully decloaked
        frac, pushed = d
        fracs[iid] = frac
        # Hull leaves the opaque pass as soon as cloaking begins; the cloak
        # shell renders it (translucent, fading) for the whole frac > 0 range.
        # A reason, not a write: hull_visibility.flush decides once a frame.
        hull_visibility.hide(iid, "cloak")
        if pushed:
            cloak_list.append((iid, frac))
    r.set_cloak_ships(cloak_list)
    return fracs


def _cloak_decision_python(ship, player):
    """One ship's cloak decision, in Python: None (no cloak, or fully
    decloaked), else (frac, pushed) -- the hull is hidden, and pushed to the
    cloak pass unless it is a fully cloaked non-player (BC stealth)."""
    getter = getattr(ship, "GetCloakingSubsystem", None)
    if getter is None:
        return None
    cloak = getter()
    if cloak is None:
        return None
    frac = cloak.GetTransitionFraction()
    if frac <= 0.0:
        return None                           # fully decloaked: no shell
    return (frac, not (bool(cloak.IsCloaked()) and ship is not player))


def _advance_weapons(ships, dt: float) -> None:
    """Per-tick charge / reload advancement for every weapon emitter of
    every ship, AI ships included (their AI scripts call StartFiring
    expecting charged emitters): the native charging kernel K0 steps every
    weapon from the mirror (native_combat.k0_weapons; the per-tick model,
    spec 2026-11-02-native-weapon-state-design.md §4.3), with no Python
    mid-kernel: a weapon or ship it cannot represent is a counted refusal,
    not charged that tick (k0_refusals; Stage 3b spec 2026-11-13 §4.4).
    There is no Python walk in the engine (its frozen oracle is
    tests/helpers/oracle_k0.py).
    """
    _native_combat.k0_weapons(ships, dt)


def _combat_effect_scope():
    """The tick's deferral scope around sim.weapons and sim.combat: every
    weapon event and weapon sound they produce is queued and delivered, in
    order, when it closes -- the tick boundary (engine/appc/effect_queue.py,
    spec 2026-11-02-combat-fire-events §4.1). A caller running
    _advance_weapons / _advance_combat by itself (a test, a tool) gets no
    scope unless it opens this. The delivery at its close is its own
    frame-profiler row, "sim.effects" (under "sim" in the host loop)."""
    return _effect_queue.scope(profile="sim.effects")


def _combat_tick_boundary():
    """The tick boundary: right after the tick's effect-queue scope has
    flushed, every effect a condition write or a hit reported since the
    last boundary is delivered -- its events, its watcher crossings, the
    repair list, the death check (zero crossings and deaths, unless the
    ship is invincible by now) and the death splash (effect_queue.boundary;
    native damage M2, M5, R8). Writes made outside the combat step wait for
    a boundary: a GameLoop tick's (a script) for this one, the frame's
    post-step pass's (radiation, collisions, scenery, hull breakup) for the
    frame-end one. Not timed: the scope's exit flush already reported the
    tick's delivery as "sim.effects" (ruling I2).

    Then the mirror's pending frees and off-main pushes are applied
    (native_combat.drain; spec 2026-11-03 ruling R2)."""
    _effect_queue.boundary()
    _native_combat.drain(boundary=True)


# Beam damage per second is MaxDamage × this, by the phaser system's power
# level (PP_LOW, PP_MEDIUM, PP_HIGH). Measured on the original exe: a Kessok
# Heavy's four MaxDamage-400 beams deliver 825/s at HIGH, 849/s at MED and
# 408/s at LOW (stbc-oracle bible §2.1, `phaser_{high,med,low}_front_57`) —
# MED and HIGH share the scale; only LOW halves it. Without this the engine
# dealt MaxDamage per second flat: 2× BC at HIGH/MED, 4× at LOW.
PHASER_INTENSITY_SCALE = (0.25, 0.5, 0.5)


def _phaser_damage_for_tick(max_damage: float,
                             max_damage_distance: float,
                             dist: float,
                             dt: float) -> float:
    """Phaser damage: plateau within MaxDamageDistance, then R/d decay.

    Verified against the real BC engine via dev-console instrumentation
    (docs/reference/instrumented_experiments/2026-06-29-weapon-exchange-console-probe.md,
    probe q09). Damage is FULL while `dist <= MaxDamageDistance` (R), then
    decays inverse-linearly as `MaxDamage * (R / dist)` beyond R — so a shot
    still deals ~30% at ~2.9*R. The curve is continuous at dist=R (both
    branches give `MaxDamage * dt`). Returns 0 if MaxDamageDistance is 0
    (uninitialized property).

    This replaced the earlier inverse-square `MaxDamage/(1+(dist/R)**2)`
    guess, which under-damaged at every range beyond ~0.5*R.

    No hard distance cutoff here — the system-level fire gate
    (PhaserSystem at PHASER_MAX_RANGE_GU = 700 GU ≈ 122.5 km) prevents
    fire on out-of-range targets, so this function only runs for shots
    the engine already decided to take."""
    if max_damage_distance <= 0.0:
        return 0.0
    if dist <= max_damage_distance:
        return max_damage * dt                       # plateau within R
    return max_damage * (max_damage_distance / dist) * dt   # R/d beyond


def _pump_held_weapons(ships_list, dt: float) -> None:
    """BC WeaponSystem tick (weapon-firing-mechanics.md §3.2): every ARMED
    weapon system of every ship walked once per frame by the native K1
    kernel (native_combat.k1_pump; fire control's one copy, fire control
    native only, M3) -- the stop gates (offline/powered-down, the held
    target dead or undetectable, the per-class range gate), then the walk.
    Python runs only the effects the walk queued. A TractorBeamSystem's tick
    is the kernel's too (k1_fire_control.h, THE TRACTOR WALK). Whatever the
    mirror cannot answer does not fire that tick (k1_no_fire, logged
    once).
    """
    ships = ships_list if isinstance(ships_list, list) else list(ships_list)
    _native_combat.k1_pump(ships, dt)


# Continuous phaser damage tick (`cb.phasers`): the native K2 kernel
# (engine.appc.native_combat.k2_phasers) walks every ship's phaser banks over
# the mirror and hands nothing back mid-walk (Stage 3b: what it cannot answer
# is a refusal). Its frozen Python oracle, the former loop body, is
# tests/helpers/oracle_k2.py. After its walk the drained resting contacts are
# presented through _phaser_contact. A damage pulse never reaches it: the
# kernel applies pulses natively (the oracle keeps its own damage branch).

_EVALUATE = object()


def _phaser_contact(ship, bank, target, dist: float, dt: float, level,
                    impact_point, impact_normal, bubble_entry,
                    ship_instances, shields_block=_EVALUATE) -> None:
    """One bank's resting contact on a tick with no damage pulse: the beam
    is still resting on the target, so it still glows and throws sparks
    there. The spark threshold reads this frame's slice of the beam, so the
    burst behaves as it did when damage was per-tick. `shields_block` is
    the kernel's own answer when it has one that nothing has run since (K2's
    drain); by default beam_contact evaluates its own."""
    given = {} if shields_block is _EVALUATE \
        else {"shields_block": shields_block}
    hit_feedback.beam_contact(
        ship=target, source=ship,
        point=impact_point, normal=impact_normal,
        shield_point=bubble_entry,
        tick_damage=_phaser_damage_for_tick(
            max_damage=bank.GetMaxDamage(),
            max_damage_distance=bank.GetMaxDamageDistance(),
            dist=dist, dt=dt,
        ) * PHASER_INTENSITY_SCALE[level],
        ship_instances=ship_instances,
        weapon_type="phaser",
        radius=combat.weapon_splash_radius(bank, None),
        **given,
    )


# K2 stands in for this loop body's helpers: snapshot them now, before any
# test, tool or mod can replace one (native_combat.k2_snapshot_stock).
_native_combat.k2_snapshot_stock(sys.modules[__name__])
# ... and the functions and classes K3 (cb.projectiles) stands in for.
_native_combat.k3_snapshot_stock()
# ... and those the native hit and condition chain stand in for (damage).
_native_combat.damage_snapshot_stock()


def _advance_combat(*args, **kwargs) -> None:
    """One combat step; see _advance_combat_step.

    Runs inside an engine.core.step_memo block: a repeated question -- a
    can_detect pair (a ship's phaser tick after its held-weapon check, every
    torpedo it fired at that target), a mount's world position -- is answered
    once. The answers are dropped wherever an input can change: every hit
    (combat.apply_hit), and around deaths and subsystem damage.

    The tractor force is not here: it runs in the motion stage
    (ship_motion.tick_tractors, Mark 2026-11-04), so the beam the held-weapon
    pump grips here first pulls in the next tick's motion stage.

    The kernels read the poses the tick's motion stage published (the READ
    WINDOW, opened by native_motion.publish); it closes when this returns,
    so the effect delivery at the scope's exit, the boundary and everything
    until the next publish read the live store.
    """
    try:
        with step_memo.combat_step():
            _advance_combat_step(*args, **kwargs)
    finally:
        _native_motion.close_published()


def _advance_combat_step(ships, dt: float, ship_instances=None,
                         ship_emitters=None, player=None,
                         push_render_data: bool = True,
                         planet_instances=None) -> None:
    """Per-frame torpedo motion + collision + damage + renderer push.

    `push_render_data=False` leaves the renderer push to the caller
    (_push_combat_render_data): run() makes it after the camera is solved
    and the render origin set, so the feeds are built in this frame's
    render space. Standalone callers (tests, tools) keep the push here.

    Walks the active torpedo registry, advances motion, routes hits
    through combat.apply_hit (which calls hit_feedback.dispatch and
    broadcasts WeaponHitEvent), ages out expired VFX, and pushes current
    torpedo + hit-VFX lists to the renderer.

    All hit/damage/VFX native touches route through the engine.host_io
    façade (which no-ops when headless), so no raw host module is needed.

    `ship_instances` maps ship → renderer instance id; passed through to
    apply_hit so hit_feedback.dispatch can fire the shield flash (via
    host_io.shield_hit) on the SHIELD severity path. `ship_emitters` is
    `session.ship_emitters` (render instance id -> cached body-frame
    subsystem light-emitter list); combined with `ship_instances` to feed
    `_build_emitter_light_render_data`, which emits each light body-frame and
    tagged with `instance_id` (the renderer resolves it to world through the
    hull's own matrix) alongside the torpedo lights.
    `player` is passed through to that same producer, which needs it to decide
    whether the warp-nacelle brightening applies this frame (player-only).
    """
    ships_list = list(ships)

    # Refresh damage eligibility (part severance) for this tick before any
    # hits are processed: player always + capped nearest/largest ships.
    # See engine.appc.damage_eligibility.
    try:
        with frame_profiler.scope("cb.eligibility"):
            # The step scan K4 (here) and K3 (cb.projectiles) share: once a
            # step.
            _native_combat.step_scan(ships_list)
            damage_eligibility.update(ships_list)

        # K3 applies its own hits after its expiries (native damage Task 4;
        # native_combat._k3_apply_hits).
        with frame_profiler.scope("cb.projectiles"):
            projectiles.update_all(
                dt, ships_list,
                ship_instances=ship_instances,
            )
    finally:
        # K3 was the scan's last reader: it must not outlive the step (it
        # holds ships_list), and no later update_all may read it as current.
        if _native_combat._step is not None:
            _native_combat.clear_step()

    with frame_profiler.scope("cb.vfx"):
        hit_vfx.update_ages(dt)
        from engine.appc import shockwaves
        shockwaves.advance(dt)
        particles.advance(dt)
    # Deaths and subsystem damage change what sensors see and
    # where mounts are; every hit forgets on its own (combat.apply_hit).
    # See _advance_combat.
    step_memo.forget()
    with frame_profiler.scope("cb.death"):
        with frame_profiler.scope("death.ship"):
            ship_death.advance(dt)
        # Fireball lights age on the same clock as the death sequence that
        # scheduled them.
        with frame_profiler.scope("death.lights"):
            _explosion_lights.advance(dt)
        from engine.appc import object_lifetime
        with frame_profiler.scope("death.lifetime"):
            object_lifetime.advance(dt)
    step_memo.forget()
    with frame_profiler.scope("cb.damage_sys"):
        from engine.appc import subsystem_cascade, warp_core_breach
        with frame_profiler.scope("dmg.cascade"):
            subsystem_cascade.advance(dt)
        with frame_profiler.scope("dmg.core_breach"):
            warp_core_breach.advance(dt, ship_instances=ship_instances)
        from engine.appc import visible_damage
        with frame_profiler.scope("dmg.visible"):
            visible_damage.advance(dt, ship_instances=ship_instances)
        from engine.appc import internal_blast            # SPIKE (damage redesign)
        with frame_profiler.scope("dmg.internal_blast"):
            internal_blast.advance(dt, ship_instances=ship_instances)
        camera_shake.update(dt)

    # BC WeaponSystem tick: native fire control's walk of every armed
    # system, once per tick (native_combat.k1_pump).
    step_memo.forget()
    with frame_profiler.scope("cb.held_weapons"):
        _pump_held_weapons(ships_list, dt)

    # Continuous phaser damage tick.  Each ship's PhaserSystem has banks
    # set firing by the weapon tick above; advance them here: re-check arc
    # (auto-stop drifters), compute distance falloff, and route damage through
    # apply_hit (which routes shields → subsystem → hull, calls
    # hit_feedback.dispatch, and broadcasts WeaponHitEvent).
    with frame_profiler.scope("cb.phasers"):
        _native_combat.k2_phasers(ships_list, dt, ship_instances,
                                  planet_instances)

    if push_render_data:
        _push_combat_render_data(ships_list, ship_instances=ship_instances,
                                 ship_emitters=ship_emitters, player=player,
                                 planet_instances=planet_instances)


def _push_combat_render_data(ships_list, *, ship_instances=None,
                             ship_emitters=None, player=None,
                             planet_instances=None) -> None:
    """Build and push the per-frame combat VFX feeds (torpedoes, dynamic
    lights, shockwaves, hit VFX, particles, phaser and tractor beams), every
    world position in RENDER space (frames.to_render) -- so it runs after
    the render origin is set for the frame (_apply_render_origin).
    `planet_instances` (session.planet_instances) lets a drawn phaser beam
    end on a planet's mesh, as the damage step's beam_blockers does."""
    # Per-frame VFX descriptor lists route through the host_io façade, which
    # no-ops when the native module is absent (headless). The hit/damage
    # bindings (ray_trace_mesh, shield_hit, world_to_body, …) inside the
    # _build_* helpers and the combat/damage advances now route through
    # host_io too, so nothing below consumes the raw `host` module.
    with frame_profiler.scope("cb.render_data"):
        # The torpedoes and the torpedo lights natively from the torpedo
        # table, blended with the explosion and emitter lights
        # (native_combat.torpedo_feed). No Python fallback: an item the
        # table cannot answer is skipped and counted, and with no native
        # module there is nothing to draw into.
        # One frames table a frame, shared by both feeds.
        frames_table = (_native_combat._beam_frames()
                        if _native_combat._feed_ready() is not None
                        else None)
        _native_combat.torpedo_feed(ship_instances, ship_emitters, player,
                                    frames=frames_table)
        host_io.set_shockwaves(_build_shockwave_render_data())
        host_io.set_warp_in_flashes(_build_warp_in_flash_render_data())
        host_io.set_warp_in_flash_params(_warp_in_flash_params())
        host_io.set_hit_vfx(_build_hit_vfx_render_data())
        host_io.set_particle_emitters(_build_particle_render_data(ship_instances))
        # Both beam feeds natively from the mirror (native_combat.
        # beam_feed), as the torpedoes: no Python fallback. A phaser beam
        # ends on the first object in its path, where the damage lands.
        _native_combat.beam_feed(ships_list, ship_instances,
                                 planet_instances=planet_instances,
                                 frames=frames_table)


def _build_ship_emitter_cache(ship, specs_of=None):
    """Body-frame light-emitter cache for one ship, built once at spawn.

    Returns a list of `(sub, is_impulse, is_warp, phase, spec, struct)` tuples
    — one per baked LightEmitter* entry found on any SPV-visible subsystem
    (`ship_property_viewer._iter_subsystems`, the canonical walker: emitters
    can only be authored on subsystems the Ship Property Viewer can show).
    `is_impulse` marks membership in the ship's impulse-engine pod set
    (`subsystem_glow.impulse_engines`) so the per-frame producer can apply
    the commanded-throttle brightening; `is_warp` likewise marks the warp pods
    (`subsystem_glow.warp_pods`) so a nacelle's cast light spools up and
    bursts with its glow volume during a cross-system warp; `phase`
    (`j * 1.7 + subsystem_index`) desyncs the disabled-state flicker between
    emitters. `struct` is `light_emitters.emitter_spec_to_struct(spec)`, the
    body-frame render dict, built here so SPV Save (`refresh_ship_emitters`)
    refreshes it along with the spec.
    Best-effort by construction (callers wrap in try/except); a
    subsystem with no
    `GetProperty` or no baked emitters is simply skipped.

    `specs_of`, if given, is called as `specs_of(sub)` to obtain the spec
    list for each subsystem instead of reading `sub.GetProperty()` — used by
    `refresh_ship_emitters` to rebuild the cache from SPV's in-memory
    effective specs (edited but not yet persisted) without a mission reload.
    Default (`None`) reproduces the property-read path unchanged.

    The native render feed (item E, engine/appc/native_render_feed) hands
    the list it returns to C++ the first time the ship's lights run
    natively, and again whenever session.ship_emitters holds another list
    for the instance, so a rebuild here (spawn, refresh_ship_emitters)
    reaches the native store with no call of its own.
    """
    from engine.appc import light_emitters
    from engine.appc.subsystem_glow import impulse_engines, warp_pods
    from engine.ui.ship_property_viewer import _iter_subsystems

    impulse_ids = set()
    try:
        ies = (ship.GetImpulseEngineSubsystem()
               if hasattr(ship, "GetImpulseEngineSubsystem") else None)
        for pod in impulse_engines(ies):
            impulse_ids.add(id(pod))
    except Exception:
        pass   # impulse membership is a brightening nicety, not a hard need

    warp_ids = set()
    try:
        wes = (ship.GetWarpEngineSubsystem()
               if hasattr(ship, "GetWarpEngineSubsystem") else None)
        for pod in warp_pods(wes):
            warp_ids.add(id(pod))
    except Exception:
        pass   # ditto: no warp membership just means no warp brightening

    entries = []
    for si, sub in enumerate(_iter_subsystems(ship)):
        if specs_of is None:
            prop = sub.GetProperty() if hasattr(sub, "GetProperty") else None
            specs = light_emitters.baked_emitters(prop) if prop is not None else []
        else:
            specs = specs_of(sub) or []
        if not specs:
            continue
        is_impulse = id(sub) in impulse_ids
        is_warp = id(sub) in warp_ids
        for j, spec in enumerate(specs):
            # The static body-frame geometry (positions, cone tangents, colour,
            # radius) is converted ONCE here; the per-frame producer only copies
            # it and sets intensity + instance_id. The renderer resolves it to
            # world through the hull's own matrix (resolve_attached_dynamic_lights).
            struct = light_emitters.emitter_spec_to_struct(spec)
            entries.append((sub, is_impulse, is_warp, j * 1.7 + si, spec, struct))
    return entries


def refresh_ship_emitters(session, ship, specs_by_sub_id):
    """Rebuild session.ship_emitters for `ship` from SPV effective specs.
    `specs_by_sub_id` maps id(subsystem) -> list[spec]. No-op if the ship has
    no live render instance. Best-effort (never raises)."""
    if session is None or ship is None:
        return
    instances = getattr(session, "ship_instances", None)
    iid = instances.get(ship) if instances else None
    if iid is None:
        return
    try:
        session.ship_emitters[iid] = _build_ship_emitter_cache(
            ship, specs_of=lambda sub: specs_by_sub_id.get(id(sub), []))
    except Exception as e:
        dev_mode.log_swallowed("spv live emitter refresh", e)


def refresh_ship_glow(session, ship, regions_by_sub_id):
    """Re-register `ship`'s glow regions from SPV effective region specs.

    Regions used to register once, at spawn, so a region authored in the
    Ship Property Viewer did not show until the ship was rebuilt. Clears the
    instance's regions, then builds a fresh ShipGlowController fed the SPV's
    specs -- saved specs have not reached the live property yet (they do on
    the next ship build), the same reason refresh_ship_emitters takes specs.

    `regions_by_sub_id` maps id(subsystem) -> list of baked-shaped region
    dicts; a subsystem absent from it gets none. No-op without a live render
    instance. Best-effort: never raises, so it can never break Save.
    """
    if session is None or ship is None:
        return
    instances = getattr(session, "ship_instances", None)
    iid = instances.get(ship) if instances else None
    if iid is None:
        return
    try:
        from engine.appc.subsystem_glow import ShipGlowController
        r.clear_glow_regions(iid)
        session.ship_glow_controllers[iid] = ShipGlowController(
            r, iid, ship,
            regions_of=lambda sub: regions_by_sub_id.get(id(sub), []))
    except Exception as e:
        dev_mode.log_swallowed("spv live glow-region refresh", e)


def _warp_glow_envelope(ship):
    """`(drive, burst)` warp-nacelle glow envelope for `ship`, else None.

    Two sources, checked in order:

    * a player dash (engine/appc/dash.py) in progress, gated on
      `warp._is_current_player` like every other player-scene warp effect:
      the dash clock (engine/dash_vfx) is the player's, so a ship swapped
      away from mid-dash must not read it for the frame before its dash is
      ended (`dash.abandon`, from `_sync_player_identity`);
    * the cross-system warp tunnel, gated the way it always was: the warp
      animator must be running AND `ship` must be the ship registered as
      flying that warp. `WarpVFX` is a singleton and `WarpSequence_Create`
      takes the flythrough branch for ANY ship with no player check (see
      engine/appc/warp_state.py), so "a warp is happening" is not "this ship
      is warping" — without the registration test an NPC warping out would
      light up the player's nacelles.

    Read (not latched) by both consumers — the glow volumes via
    `ShipGlowController.update` and the emitter lights via
    `_build_emitter_light_render_data` — so the two always agree within a frame.
    """
    if ship is None:
        return None
    from engine.appc import dash, warp
    if dash.is_dashing(ship) and warp._is_current_player(ship):
        from engine import dash_vfx
        return dash_vfx.get().engine_glow()
    from engine import warp_vfx
    from engine.appc import warp_state
    w = warp_vfx.get()
    if not w.is_active() or not warp_state.is_flythrough(ship):
        return None
    return w.engine_glow()


def _combined_flash_intensity(tunnel_flash: float, dash_flash: float) -> float:
    """Neither the tunnel's screen flash nor the dash's should zero the
    other -- the two never overlap in play, but a flat `set_warp_flash_
    intensity(0.0)` push from whichever isn't running would stomp the other's
    value if it ran second. Use whichever is brighter this frame (spec §4)."""
    return max(tunnel_flash, dash_flash)


# ── Dynamic-light budget ─────────────────────────────────────────────────
# set_dynamic_lights hard-clamps to the native per-frame cap by TRUNCATING --
# it keeps the first N and silently drops the rest. Plain concatenation
# therefore starves whichever category comes last, and in a large engagement
# subsystem emitters alone exceed the cap, so explosions vanished exactly when
# the scene was busiest.
#
# Each category instead gets a guaranteed share. The shares deliberately sum to
# less than the cap, and the leftover is then spilled in priority order, so a
# quiet frame still gets every emitter it asks for rather than being capped at
# its guarantee -- a strict per-category cap would make ordinary scenes WORSE
# than the plain truncation it replaces.
#
# The blend is native (native_combat.torpedo_feed -> set_dynamic_lights_
# budgeted; torpedo_feed.h budget_lights), and reads these knobs per frame.
_LIGHT_CAP = 64            # MUST match renderer::kMaxDynamicLightsPerFrame
_LIGHT_BUDGET_EXPLOSIONS = 10
_LIGHT_BUDGET_TORPEDOES = 10
_LIGHT_BUDGET_EMITTERS = 40


def _build_explosion_light_render_data():
    """One point light per live death-explosion blast.

    BC's death fireball is sprite-only -- it reads bright but casts nothing --
    so this is the light that makes it fall on neighbouring hulls. The blasts
    and their bloom-and-fade envelope come from engine.appc.explosion_lights,
    which owns every tunable; this function only applies the same
    camera-distance fade the torpedo lights use, so a distant battle does not
    fill the light list with entries no hull on screen can see.
    """
    # DELIBERATELY NOT camera-distance culled, unlike the torpedo lights (the
    # native torpedo feed's) and the emitter lights (below).
    #
    # _camera_distance_fade drops anything past DYN_LIGHT_CULL_GU (~86 GU,
    # 15 km). That is right for a hull-local light -- a torpedo glow or a
    # subsystem emitter genuinely cannot matter to anything once the camera is
    # that far away. An explosion light has a radius of 110+ GU and exists to
    # light the ships AROUND it, so how far the CAMERA is from it says nothing
    # about whether it matters: combat routinely happens beyond 15 km, and the
    # cull silently discarded every fireball light before it was ever built.
    # That, not intensity or radius, is why the effect could not be seen.
    #
    # Nothing is lost by skipping the cull here. The category budget caps
    # explosions at 10 entries, and the renderer already scores every light
    # per instance (select_dynamic_lights) -- a genuinely irrelevant one
    # scores ~0 and is never selected. The camera distance was the wrong
    # question to ask of this light.
    #
    # Each entry carries the set its blast was born in ("set"): it is dropped
    # outside the viewed frame, converted into the viewed set's coordinates
    # inside it, and the key itself never reaches the renderer.
    out = []
    view = _frames.viewing_set()
    if view is None:
        return out
    for entry in _explosion_lights.render_data():
        pos = _frames.to_render(view, entry["set"], *entry["position"])
        if pos is None:
            continue
        d = {k: v for k, v in entry.items() if k != "set"}
        d["position"] = pos
        out.append(d)
    return out


_PART_SEVERED = object()


def _forget_part_labels(iid) -> None:
    """Drop a destroyed instance's cached structure-part light labels
    (`hull_breakup.forget_instance`) so a recycled iid starts clean."""
    from engine.appc import hull_breakup
    hull_breakup.forget_instance(iid)


def _part_pose_at(ship, iid, position, prop=None, severed_mask=None):
    """The live pose of the articulated part a hull-attached point sits on.

    `position` is the point's authored rest position (body frame, ship
    units). With `prop` (a running light's property) the part is resolved by
    `physical_parents.part_for_property` -- the explicit physical parent, else
    `part_severance.part_for_mount`, the rule hardpoint mounts and severance
    share. Without `prop` (the subsystem emitter lights, deliberately) it is
    `part_for_mount` on the point's own position. Returns the part's pose
    (R, t), None when the point does not move (unrigged ship, no part, a part
    at its identity pose), or `_PART_SEVERED` when its part has been shot
    off. Shared by every per-frame attached effect -- the subsystem emitter
    lights and the running lights -- so they follow exactly the pose
    `_sync_ship_articulation` has pushed to the renderer.

    A STRUCTURE part (unrigged hulls, `hull_breakup`) that has broken off
    also answers `_PART_SEVERED`: the point's `structure_part_at` label has
    its bit set in the instance's severed mask (`severed_mask`, the caller's
    once-per-ship read, or read here when None). Checked first, because
    that is exactly the hull with no rig."""
    from engine.appc import articulation, hull_breakup
    if hull_breakup.on_severed_part(ship, iid, position, severed_mask):
        return _PART_SEVERED
    names = articulation.posed_part_names(ship)
    if not names:
        return None
    leaf = articulation.leaf_for(ship)
    from engine.appc.part_severance import part_for_mount, is_detached
    if prop is None:
        name = part_for_mount(leaf, tuple(position), iid)
    else:
        from engine.appc import physical_parents
        name = physical_parents.part_for_property(
            leaf, prop, tuple(position), iid)
    if name is None:
        return None
    if is_detached(ship, name):
        return _PART_SEVERED
    if name not in names:
        return None
    from engine.appc import part_pose
    pose = articulation.pose_for_part(ship, name)
    if part_pose.is_identity(pose):
        return None
    return pose


def _articulate_emitter_light(ship, iid, spec, d, severed_mask=None):
    """Carry body-frame light dict `d` with the articulated part it sits on,
    or return None when that part has been severed.

    The part is decided from the LIGHT's own authored position (rest frame,
    ship units -- the same frame as the derived part boxes), never from its
    parent subsystem's mount: a light authored on a wing but parented to a
    body subsystem must still ride, and die with, the wing. Severance
    destroying the parent was the only thing that used to darken one.

    Still body frame out: the renderer places it through the hull's matrix
    as before. The pose is the same `_articulation_poses` value
    `_sync_ship_articulation` has pushed to the renderer, so the light
    and the drawn part cannot disagree. Decided per frame rather than cached
    at spawn: the boxes derive from `model_nodes(iid)`, which a spawn-time
    tag could run before, silently tagging every light None forever.

    Identity -- the same dict, untouched -- for an unrigged ship, a light on
    no part, or a part at its identity pose. `severed_mask` is the ship's
    structure-part severed mask when the caller read it (`_part_pose_at`).
    """
    pose = _part_pose_at(ship, iid, spec["position"],
                         severed_mask=severed_mask)
    if pose is _PART_SEVERED:
        return None
    if pose is None:
        return d
    from engine.appc import part_pose
    for key in ("position", "position_b"):
        if key in d:
            d[key] = part_pose.apply(pose, d[key])
    for key in ("direction", "up"):
        if key in d:
            d[key] = part_pose.apply_vector(pose, d[key])
    return d


def _build_emitter_light_render_data(ship_instances, ship_emitters,
                                     player=None):
    """Body-frame dynamic lights from subsystem-attached light emitters,
    tagged with each ship's render `instance_id`.

    `ship_instances` is the ship->render-instance-id dict (same one passed to
    `_build_particle_render_data`); `ship_emitters` is `session.ship_emitters`
    (instance id -> the `_build_ship_emitter_cache` list, cached at spawn).
    Body-frame structs (cached at spawn by `_build_ship_emitter_cache`) are
    emitted as-is, tagged with the ship's render `instance_id`; the renderer
    resolves them to world through the hull's own matrix after the transform
    sweep, so the cast light is locked to the hull on any refresh rate.
    Health-gated through `light_emitters.resolve_emitter_intensity` (flicker
    while disabled, off while destroyed), and impulse emitters brighten with
    commanded throttle. Blended with the explosion lights and the native
    torpedo lights by `set_dynamic_lights_budgeted` (native_combat.
    torpedo_feed), whose per-category budget caps the list at _LIGHT_CAP, so
    no cap is needed here.

    Best-effort VFX: any failure producing one ship's or one emitter's light
    is swallowed (logged under --developer) rather than dropping the whole
    frame's lighting or, worse, raising out of the render tick.

    The native render feed's item E (engine/appc/native_render_feed.
    emitter_lights, native App layer Stage 2) builds these lights natively
    for every ship it can and calls this for the rest, one ship at a time
    (a ship the mirror cannot answer, a severed structure part): this body is the per-ship Python path, and the whole frame's
    while the forced glow preview is on or the switch is off. Its frozen
    oracle is tests/helpers/render_feed_oracle.
    build_emitter_light_render_data."""
    out = []
    if not ship_instances or not ship_emitters:
        return out
    import App
    from engine.appc import hull_breakup, light_emitters
    if not light_emitters.enabled():
        return out          # Cinematic Lighting off — cast no emitter lights.
    from engine.appc.subsystem_glow import commanded_impulse_frac

    view = _frames.viewing_set()
    if view is None:
        return out
    now = App.g_kUtopiaModule.GetGameTime()
    # Warp-nacelle brightening is player-only and only during a cross-system
    # warp; computed once per frame rather than per ship.
    warp_glow = _warp_glow_envelope(player)
    for ship, iid in ship_instances.items():
        entries = ship_emitters.get(iid)
        if not entries:
            continue
        if _glow_maps.is_dark(ship):
            continue    # DisableGlowAlphaMaps / global glow off: lights too.
        try:
            loc = ship.GetWorldLocation()
            frac = commanded_impulse_frac(ship)
        except Exception as _e:
            dev_mode.log_swallowed("emitter light ship loc/throttle", _e)
            continue
        # Camera-distance gate, per SHIP rather than per emitter: emitters sit
        # within a couple of GU of hull centre, so hull-centre distance decides
        # the whole ship's emitters at once — one test instead of N, and no
        # chance of one nacelle fading a frame before the other. The early-out
        # is the point: a gated-out ship skips every emitter below. The LIVE
        # location is fine here: a one-tick error on the ~86 GU cull band is
        # invisible, and it is the only pose read left in this producer.
        # The eye is in the viewed set's coordinates, so the hull position is
        # converted into them first; a ship outside the viewed frame casts
        # nothing into the scene.
        hull = _frames.in_view(view, _frames.containing_set(ship),
                               loc.x, loc.y, loc.z)
        if hull is None:
            continue
        fade = _camera_distance_fade(hull)
        if fade is None:
            continue
        _wg = warp_glow if ship is player else None
        severed = hull_breakup.severed_mask(iid)    # once per ship per frame
        for (sub, is_impulse, is_warp, phase, spec, struct) in entries:
            try:
                inten = light_emitters.resolve_emitter_intensity(
                    spec, sub, now, throttle_frac=frac, is_impulse=is_impulse,
                    powered=True, phase=phase, is_warp=is_warp, warp_glow=_wg)
                if inten is None:
                    continue
                # BODY-frame geometry, straight from the cache. No transform
                # here: the renderer resolves it through the hull's own
                # inst->world after the store sweep (resolve_attached_dynamic_
                # lights), so the light and the hull share one pose per frame
                # — interpolated, live or mid-handover alike. Shallow copy is
                # enough: every value in `struct` is an immutable tuple/float.
                d = _articulate_emitter_light(ship, iid, spec, dict(struct),
                                              severed_mask=severed)
                if d is None:
                    continue    # its part has been shot off
                d["intensity"] = inten * fade
                d["instance_id"] = iid
                out.append(d)
            except Exception as _e:
                dev_mode.log_swallowed("emitter light produce", _e)
                continue
    return out


def _build_shockwave_render_data():
    """Warp-core breach shockwaves in the viewed frame, centred in the viewed
    set's coordinates. A breach in a left-behind set stays out of the scene;
    the birth set ("set") never reaches the renderer."""
    from engine.appc import shockwaves as _shockwaves
    out = []
    view = _frames.viewing_set()
    if view is None:
        return out
    for entry in _shockwaves.render_data():
        pos = _frames.to_render(view, entry["set"], *entry["world_center"])
        if pos is None:
            continue
        d = {k: v for k, v in entry.items() if k != "set"}
        d["world_center"] = pos
        out.append(d)
    return out


def _build_warp_in_flash_render_data():
    """Warp-in flashes (warp-in spec 6.3) in the viewed frame: the centre in
    RENDER space, the forward axis unshifted (a direction). A flash whose set
    is outside the viewed frame (or gone) stays out of the scene."""
    import App  # deferred, as elsewhere in this module
    from engine.appc import warp_in_flash as _warp_in_flash
    out = []
    view = _frames.viewing_set()
    if view is None:
        return out
    for f in _warp_in_flash.active():
        pSet = App.g_kSetManager.GetSet(f.set_name)
        if pSet is None:
            continue
        pos = _frames.to_render(view, pSet, *f.center)
        if pos is None:
            continue
        out.append({
            "world_center": pos,
            "forward": f.forward,
            "radius": f.radius,
            "age": f.age,
            "lifetime": f.lifetime,
        })
    return out


def _warp_in_flash_params() -> dict:
    """The "warp in" dials as the native set_warp_in_flash_params dict."""
    from engine.appc import warp_in_dials
    d = warp_in_dials.current()
    return {
        "core_radii": d["core_radii"],
        "streak_radii": d["streak_radii"],
        "ring_radii": d["ring_radii"],
        "intensity": d["intensity"],
        "streak_end": d["streak_end"],
        "ring_rise": d["ring_rise"],
        "tint": (d["tint_r"], d["tint_g"], d["tint_b"]),
    }


def _build_hit_vfx_render_data():
    """Impact flashes/sparks in the viewed frame, their world position in the
    viewed set's coordinates. Off-screen combat in a left-behind set spawns
    these too; they carry their ship's set ("set") so they can be dropped.
    The body-frame spark anchor needs no conversion: it resolves through the
    instance's own transform in C++."""
    out = []
    view = _frames.viewing_set()
    if view is None:
        return out
    for entry in hit_vfx.snapshot():
        p = entry["position"]
        pos = _frames.to_render(view, entry.get("set"), p.x, p.y, p.z)
        if pos is None:
            continue
        n = entry["normal"]
        out.append({
            "position":    pos,
            "normal":      (n.x, n.y, n.z) if n is not None else (0.0, 0.0, 0.0),
            "severity":    entry["severity"],
            "age":         entry["age"],
            "instance_id": entry.get("instance_id"),
            "body_point":  entry.get("body_point"),
            "body_normal": entry.get("body_normal"),
            "weapon_kind": entry.get("weapon_kind", 1),
            "spark_count": entry.get("spark_count", 0),
        })
    return out


def _emit_from_instance_id(emit_from, ship_instances):
    """Map an emit-from object to its renderer instance id.

    Reuses the session.ship_instances dict passed through from
    _advance_combat (the same map used by set_hit_vfx). Returns None
    when the object isn't a known live ship or when ship_instances is
    unavailable.
    """
    if ship_instances is None or emit_from is None:
        return None
    return ship_instances.get(emit_from)


def _build_particle_render_data(ship_instances=None):
    """Build one render descriptor per active particle controller.

    `ship_instances` is the session's ship→instance-id map (same dict
    used by set_hit_vfx). When None, emitters render unattached at their
    world emit_pos (instance_id will be None in every descriptor).

    World-anchored descriptors (no instance) are frame-scoped: kept only in
    the viewed frame, their emit_pos in the viewed set's coordinates -- an
    effect on a left-behind set's (unrealized) ship stays out of the scene.
    Instance-attached ones are body-frame; the pass resolves them through
    inst->world. No viewed set: nothing is sent.
    """
    view = _frames.viewing_set()
    if view is None:
        return []

    def _resolve_emit_attach(emit_from):
        """Map a controller's emit-from object to its renderer instance id +
        world velocity. Returns None when the object isn't a live attachable
        ship. Exception-safe: any failure yields None rather than aborting
        the frame."""
        try:
            inst = _emit_from_instance_id(emit_from, ship_instances)
            if inst is None:
                return None
            vel = (0.0, 0.0, 0.0)
            if hasattr(emit_from, "GetVelocity"):
                v = emit_from.GetVelocity()
                vel = (v.x, v.y, v.z)
            return {"instance_id": inst, "velocity": vel}
        except Exception:
            return None

    return particles.snapshot_descriptors(
        resolve_attach=_resolve_emit_attach,
        to_view=lambda pSet, p: _frames.to_render(view, pSet, *p))


# Tunable scale applied to SDK-declared beam radii (PhaserWidth /
# MainRadius / TaperRadius).  The instrumentation pass confirmed
# SetPosition is in world units, but the beam-radius family was never
# directly verified — the SDK's 0.30 / 0.15 read as much smaller than
# BC's visible beam at typical Galaxy framing.  3× is a feel-tuned
# nominal; the right long-term fix is a focused instrumentation pass
# that reads back beam render geometry from the live engine.
PHASER_BEAM_WIDTH_MUTATOR = 3.0

# Brightness scale on phaser beam colours (additive blend) — dims the beam
# without touching the hardpoint hue. Mirrors TRACTOR_BEAM_BRIGHTNESS below.
PHASER_BEAM_BRIGHTNESS = 0.6

# Brightness scale on torpedo quad layer colours (core, glow, flares) — a
# visual-calibration knob, not an authenticity one. Colors themselves are now
# audit-authentic (weapon-firing-mechanics.md); the glow layer draws at
# additive alpha 1.2 (BC's two emissive passes, 0.8 + 0.4), so start at 1.0
# and dial by eye in QuickBattle if the HDR pipeline reads too hot. Dialled to
# 0.5 (half of the audit-authentic colours) — they read too hot on screen.
# Halved again to 0.25 on 2026-08-16. Quad layers only (core/glow/flares);
# disruptor bolt colours and the dynamic light a torpedo casts are deliberately
# NOT scaled by this.
TORPEDO_BRIGHTNESS = 0.25

# BC's firing-ship attach gate is light.radius × 100 (weapon-firing-mechanics
# audit §5.5); we fold it into the emitted radius because our light
# attenuates with distance (BC's did not — its radius only gated
# attachment). Halved to 50 after Mark's live pass — the ×100 range read too
# far (and above the radius-relative ship ceiling it flattens, extending the
# glow further still). Halving the scale halves the reach. Tune live in QuickBattle.
_TORPEDO_LIGHT_RADIUS_SCALE = 50.0

# Scalar on the torpedo dynamic-light color; calibration knob (VFX
# convention: start strong, dial back). Linear in the final cast brightness
# (multiplies the light colour in set_dynamic_lights). A torpedo's radius is
# _TORPEDO_LIGHT_RADIUS_SCALE × glow_size, which for real torpedoes exceeds
# the ship-scale ceiling (kDynLightShipCeilingGU=40) — so the radius-relative
# falloff (see project_dynamic_light_radius_relative_falloff) FLATTENS the
# curve and the old 20.0 read WAY over the top. Dialed to 1.0 (~5% of the
# pre-falloff 20.0) after Mark's live pass. Tune live in QuickBattle.
_TORPEDO_LIGHT_INTENSITY = 1.0


# --- Camera-distance gate on dynamic lights ---------------------------------
#
# Authored in km for legibility, stored in GU (CLAUDE.md: engine-internal
# distance is always *_gu). Inside the fade start a light is untouched; across
# the band its intensity ramps 1 -> 0 on a smoothstep; at or beyond the cull
# distance it is never built at all. Both thresholds sit outside the 60 GU
# (10.5 km) phaser envelope, so nothing dims while it could matter tactically
# — keep them there if you re-tune.
#
# What this saves is Python work: a gated-out ship skips its whole per-emitter
# transform loop, and a gated-out light never reaches native's 64-light
# per-frame clamp. What it costs visually is close to nothing — at 13 km+ the
# cast light contributes far less on screen than the glow billboard, which
# this does not touch.
DYN_LIGHT_FADE_START_GU = 13.0 / _units.GU_TO_KM   # 74.29 GU
DYN_LIGHT_CULL_GU       = 15.0 / _units.GU_TO_KM   # 85.71 GU

# Last camera eye handed to the renderer, in world game units, or None before
# the first frame solves one. Deliberately one frame stale: the light push
# runs in _advance_combat, which is upstream of the camera solve, and a frame
# of latency on a 13 km threshold is imperceptible. Only the main space camera
# writes here — see _note_camera_eye.
_last_camera_eye = None
# The set that was VIEWED when _last_camera_eye was noted: the eye is in that
# set's coordinates, so it means nothing under another view (_cull_centre).
_last_camera_eye_view = None


def _note_camera_eye(eye) -> None:
    """Record the camera eye for this frame's dynamic-light distance gate.

    Called next to the main `r.set_camera`. NOT called for the Ship Property
    Viewer's orbit camera: the SPV takes over the frame in hologram-only mode
    where no space scene (and so no dynamic light) is drawn, and its camera
    sits in a completely different framing — letting it write here would gate
    the next real frame's lights against a camera that was never looking at
    the scene.
    """
    global _last_camera_eye, _last_camera_eye_view
    _last_camera_eye = tuple(eye) if eye is not None else None
    _last_camera_eye_view = (_frames.viewing_set()
                             if _last_camera_eye is not None else None)


def _apply_render_origin(r, eye) -> None:
    """Set this frame's floating render origin: the exterior camera eye, in
    the VIEWED set's coordinates (system-frames spec §5). Called once per
    running frame, right after the camera is solved and BEFORE any
    Space-pass feed is built, so every feed below subtracts the same origin
    native subtracts from the instances at the next frame(). A frozen frame
    (pause, the Ship Property Viewer) keeps the last origin: the feeds pushed
    under it stay valid, and the frozen camera is pushed relative to it."""
    _frames.set_render_origin(eye)
    r.set_render_origin(*_frames.render_origin())


def _push_space_camera(r, eye, target, up, fov_y_rad, near, far) -> None:
    """Push a SPACE-pass camera (exterior, Ship Property Viewer) given in
    VIEW coordinates: eye and target minus the render origin. `up` is a
    direction. The bridge interior camera, the comm feed and the star map
    are not Space and never come through here."""
    r.set_camera(eye=_frames.view_to_render(tuple(eye)),
                 target=_frames.view_to_render(tuple(target)),
                 up=tuple(up), fov_y_rad=fov_y_rad, near=near, far=far)


def _view_pose_of(pose_of, view):
    """A camera pose provider whose locations are in `view`'s coordinates.

    The camera is solved in the VIEWED set's coordinates, like the scene it
    looks at: a subject in another set of the viewed frame (the player
    followed through a sibling-region cutscene) is moved by
    offset_between(view, its set) before the camera math sees it. Same set,
    no view, no set, another frame: the pose `pose_of` (or the live pose)
    returns, untouched."""
    def _pose(obj):
        if pose_of is not None:
            loc, rot = pose_of(obj)
        else:
            loc, rot = obj.GetWorldLocation(), obj.GetWorldRotation()
        if view is None:
            return loc, rot
        pSet = _frames.containing_set(obj)
        off = _frames.offset_between(view, pSet) if pSet is not None else None
        return _frames.shifted(loc, off), rot
    return _pose


def _camera_distance_fade(position):
    """Intensity scale for a dynamic light at world `position`.

    Returns 1.0 inside DYN_LIGHT_FADE_START_GU, a smoothstep ramp down to 0
    across the band, and None at or beyond DYN_LIGHT_CULL_GU — None being the
    caller's signal to skip building the light entirely, which is where the
    saving actually is.

    Returns 1.0 when no camera eye is known yet (first frame of a mission, or
    headless), so the gate can only ever dim lights it has a camera to judge
    against — never blank a frame it cannot measure.

    Compares squared distances first: the sqrt runs only for the handful of
    lights actually inside the fade band, never for the common near or far
    cases.

    Used here by the emitter lights' Python path. Its C++ twin is
    `dyn_light_camera_fade` in native/src/combat/src/torpedo_feed.cc (the
    torpedo lights and the native emitter lights, the same knobs passed per
    frame): change both.
    """
    eye = _last_camera_eye
    if eye is None:
        return 1.0
    dx = position[0] - eye[0]
    dy = position[1] - eye[1]
    dz = position[2] - eye[2]
    d2 = dx * dx + dy * dy + dz * dz
    if d2 >= DYN_LIGHT_CULL_GU * DYN_LIGHT_CULL_GU:
        return None
    if d2 <= DYN_LIGHT_FADE_START_GU * DYN_LIGHT_FADE_START_GU:
        return 1.0
    t = ((_math.sqrt(d2) - DYN_LIGHT_FADE_START_GU)
         / (DYN_LIGHT_CULL_GU - DYN_LIGHT_FADE_START_GU))
    return 1.0 - t * t * (3.0 - 2.0 * t)   # 1 - smoothstep(t)


# Tractor beam funnels OUT toward the captured target — the target end flares to
# this multiple of the body radius (the shader widens the target-end taper
# instead of pinching it).
TRACTOR_BEAM_END_WIDTH_SCALE = 1.25

# Brightness scale on the tractor beam colour (additive blend) — dims the beam
# without touching the hardpoint hue.
TRACTOR_BEAM_BRIGHTNESS = 0.5


def _all_ships_for_tick() -> list:
    """Every ship the tick's weapons and combat advance (sim.ship_list), as
    a new list: the native Ships roster (host_bindings.cc
    ``combat_roster_objects``; native App layer Stage 4c Task 2, spec
    2026-11-15-native-app-stage4c-rosters R1). It equals
    ``list(ship_iter.iter_ships())`` -- every set in ``_sets`` order, each
    set's ``_objects`` in slot order, ShipClass members (rocks included)
    once per identifier -- which stays as its frozen oracle (R4). Its order
    reaches SDK handlers through the combat effect queue [ours,
    SDK-visible]. A snapshot: no Python runs while it is read. A ship with
    no mirror row is listed, as iter_ships lists it (R3); the kernels
    refuse it as before. An error propagates, as the old generator's did
    at the caller's list(). The list is built in C
    (``combat_roster_object_list``: the same read, objects only; Stage 4d
    Task 8), so no Python runs per ship."""
    return _native_host.combat_roster_object_list("ships")


def _extract_ypr(R) -> tuple:
    """Yaw/pitch/roll in degrees from a BC column-vector TGMatrix3
    (see CLAUDE.md ↦ "Rotation matrix convention").

    BC convention: Col 0 = right, Col 1 = forward (Y), Col 2 = up (Z).

    Sign convention for the displayed numbers (chosen to preserve the
    HUD readings the user had before the row/column unification):
      Yaw +θ = MakeZRotation(+θ).  Pitch +θ = MakeXRotation(-θ).
      Roll +θ = MakeYRotation(-θ).
    Under right-hand rule with col-vector matrices these are the
    "inverse" rotations, so the formulas negate the relevant signs.
    """
    fwd = R.GetCol(1)
    up  = R.GetCol(2)
    rgt = R.GetCol(0)
    yaw_deg   = _math.degrees(_math.atan2(-fwd.x, fwd.y))
    pitch_deg = _math.degrees(_math.asin(max(-1.0, min(1.0, -fwd.z))))
    roll_deg  = _math.degrees(_math.atan2(rgt.z, up.z))
    return yaw_deg, pitch_deg, roll_deg


_ALERT_LEVEL_NAMES = {0: "Green", 1: "Yellow", 2: "Red"}


def _format_alert_level(level: int) -> str:
    """Map ShipClass.{GREEN,YELLOW,RED}_ALERT to a display string."""
    return _ALERT_LEVEL_NAMES.get(int(level), "---")


def _shift_held(h) -> bool:
    """True if either shift key is held. Tolerates older bindings that
    didn't expose the shift keys — returns False there so the alert
    handler is a no-op until the C++ host is rebuilt."""
    ks = getattr(h, "keys", None)
    if ks is None:
        return False
    l = getattr(ks, "KEY_LEFT_SHIFT", None)
    r = getattr(ks, "KEY_RIGHT_SHIFT", None)
    if l is not None and h.key_state(l):
        return True
    if r is not None and h.key_state(r):
        return True
    return False


def _alt_held(h) -> bool:
    """True if either alt key is held. Same tolerance contract as
    _shift_held. Deliberately reads `h.key_state` directly (the duck-typed
    key reader passed into _PlayerControl.apply), NOT engine.host_io /
    _modifier_state's module-level host_io.key_state — those two handles
    are the same object only in production (both resolve to the live
    _dauntless_host module); a unit test's fake key reader would be
    silently bypassed if this went through host_io instead."""
    ks = getattr(h, "keys", None)
    if ks is None:
        return False
    l = getattr(ks, "KEY_LEFT_ALT", None)
    r = getattr(ks, "KEY_RIGHT_ALT", None)
    if l is not None and h.key_state(l):
        return True
    if r is not None and h.key_state(r):
        return True
    return False


def _ctrl_held_either(h) -> bool:
    """True if either ctrl key is held. See _alt_held's note on why this
    reads `h.key_state` and not host_io/_modifier_state."""
    ks = getattr(h, "keys", None)
    if ks is None:
        return False
    l = getattr(ks, "KEY_LEFT_CONTROL", None)
    r = getattr(ks, "KEY_RIGHT_CONTROL", None)
    if l is not None and h.key_state(l):
        return True
    if r is not None and h.key_state(r):
        return True
    return False


def _apply_alert_keys(h, player) -> None:
    """Shift+1/2/3 → GREEN/YELLOW/RED alert on the player ship.

    Mirrors BC's DefaultKeyboardBinding: !/@/# → ET_SET_ALERT_LEVEL with
    EST_ALERT_{GREEN,YELLOW,RED}. Called once per tick before the throttle
    handler — the same digit keys are reused by _PlayerControl for impulse
    level, so the throttle handler ignores digits while shift is held.
    """
    if player is None or not _shift_held(h):
        return
    # RemoveControl (AllowKeyboardInput(0)) blocks BC's binding like every
    # non-crew-menu key -- see engine/appc/input._OnKeyboardEvent_Dispatch.
    from engine.appc.top_window import keyboard_input_enabled
    if not keyboard_input_enabled():
        return
    import App
    keys = h.keys
    if h.key_pressed(keys.KEY_1):
        _request_alert(player, App.CharacterClass.EST_ALERT_GREEN,
                       ShipClass.GREEN_ALERT)
    elif h.key_pressed(keys.KEY_2):
        _request_alert(player, App.CharacterClass.EST_ALERT_YELLOW,
                       ShipClass.YELLOW_ALERT)
    elif h.key_pressed(keys.KEY_3):
        _request_alert(player, App.CharacterClass.EST_ALERT_RED,
                       ShipClass.RED_ALERT)


def _request_alert(player, est, level) -> None:
    """BC's alert binding: BridgeHandlers.SetAlertLevel forwards the EST_* event
    to the XO's menu, where XOCharacterHandlers speaks her line and
    XOMenuHandlers plays the klaxon and posts the level to the ship
    (ShipClass.ProcessEvent applies it). The engine plays no klaxon of its own.

    No bridge XO whose menu handles the event (no bridge loaded, a bare menu):
    set the level directly, silently — the event would otherwise be swallowed.
    """
    import App
    from engine.appc.characters import CharacterClass_GetObjectStrict
    xo = CharacterClass_GetObjectStrict(App.g_kSetManager.GetSet("bridge"), "XO")
    menu = xo.GetMenu() if xo is not None else None
    from engine.appc.events import instance_handlers
    if menu is None or not instance_handlers(menu, App.ET_SET_ALERT_LEVEL):
        player.SetAlertLevel(level)
        return
    evt = App.TGIntEvent_Create()
    evt.SetEventType(App.ET_SET_ALERT_LEVEL)
    evt.SetDestination(menu)
    evt.SetInt(est)
    # SDK handlers on the menu can raise (XOCharacterHandlers reads
    # pShields.IsOn() unguarded -- a shieldless ship). Swallow and log like a
    # button click (STButton.SendActivationEvent); BC printed and kept going.
    try:
        App.g_kEventManager.AddEvent(evt)
    except Exception as _e:
        dev_mode.log_swallowed("alert key ET_SET_ALERT_LEVEL", _e)


PROJECT_ROOT = Path(__file__).resolve().parent.parent


_NIF_EXTENSIONS = ("nif",)          # lower-cased; the shipped tree has .nif AND .NIF
_ASSET_PATH_CACHE: dict = {}        # (root, rel path) -> resolved absolute path


def _resolve_asset_path(rel_path, root):
    """Absolute path for a game-relative asset, probing for a MISSING extension.

    BC content registers some animation clips with no file extension at all:
    Bridge/Characters/CommonAnimations.py:647,655 (the console-gesture
    builders) build the path by string concatenation --

        kAM.LoadAnimation("data/animations/" + pcAnimName, pcAnimName)

    -- yielding e.g. "data/animations/DB_E_pushing_buttons_A" while the file on
    disk is "DB_E_pushing_buttons_A.NIF". BC's own file loader resolves the
    extension, so ours must too, and this (the single choke point feeding both
    _clip_duration and every bridge controller's asset_resolver) is where.

    Do NOT instead sanitise the registry: g_kAnimationManager is last-write-wins
    on purpose, because BC re-registers names to CORRECT typos - see
    engine/appc/animation_manager.py::LoadAnimation.

    The probe is case-INSENSITIVE (the shipped assets use both ".nif" and
    ".NIF"; synthesising a lowercase ".nif" would work on macOS's
    case-insensitive filesystem and silently break on Linux), and its result is
    cached - this runs per clip load.
    """
    if not rel_path:
        return None
    key = (str(root), str(rel_path))
    cached = _ASSET_PATH_CACHE.get(key)
    if cached is not None:
        return cached
    base = Path(root)
    candidate = _case_paths.resolve(base, str(rel_path)) or base / rel_path
    resolved = str(candidate)
    if not candidate.suffix and not candidate.exists():
        want = candidate.name.lower()
        # The directory may be spelled in a different case too.
        parent = (_case_paths.resolve(base, str(Path(rel_path).parent))
                  or candidate.parent)
        try:
            entries = list(parent.iterdir())
        except OSError:
            entries = []                      # no such directory: degrade, never raise
        for entry in entries:
            stem, dot, ext = entry.name.rpartition(".")
            if dot and ext.lower() in _NIF_EXTENSIONS and stem.lower() == want:
                resolved = str(entry)
                break
    _ASSET_PATH_CACHE[key] = resolved
    return resolved


def _game_asset_path(p):
    """Resolve a game-relative asset path to an absolute path string.
    Mirrors _place_one_character's local _abs helper; defined here so it can
    be passed to BridgeCharacterAnimController as the asset_resolver."""
    return _resolve_asset_path(p, _paths.game_root())


def _clip_duration(renderer, rel_path) -> float:
    """Max keyframe time across a clip's tracks - the clip's real length.

    Feeds App.g_kAnimationManager.set_duration_provider so
    GetAnimationLength("db_PtoL1_P") returns the real walk-clip duration
    instead of 0.0 (PicardAnimations.py:145 schedules the lift door at
    GetAnimationLength(walk) - 1.25). Any failure degrades to 0.0 rather
    than raising, so a missing/broken clip can never stall a TGSequence.
    """
    try:
        clips = renderer.load_animation_clips(_game_asset_path(rel_path))
    except Exception:
        return 0.0
    if not clips:
        return 0.0
    longest = 0.0
    for track in clips[0].get("tracks", []):
        for channel in ("translation", "rotation"):
            keys = track.get(channel) or []
            if keys:
                longest = max(longest, float(keys[-1][0]))
    return longest


# v1 ship-gate selections — Task 25 pins these from the pick_*.py scan results.
SHIP_GATE_MISSION = "Custom.Tutorial.Episode.M2Objects.M2Objects"
DEFAULT_TEXTURE_SEARCH = "data/Models/SharedTextures/FedShips/High"
DEFAULT_PLANET_TEXTURE_SEARCH = "data/Models/Environment"

# Bridge geometry (PoC: hardcoded DBridge for all ships).
# On-disk casing is "Dbridge.NIF" — MissionLib references it as
# "DBridge.nif" but most modern filesystems are case-insensitive; we
# match the on-disk casing so this works on case-sensitive volumes too.
DBRIDGE_NIF_REL = "data/Models/Sets/DBridge/Dbridge.NIF"
DBRIDGE_TEX_REL = "data/Models/Sets/DBridge/High"
EBRIDGE_NIF_REL = "data/Models/Sets/EBridge/EBridge.nif"
EBRIDGE_TEX_REL = "data/Models/Sets/EBridge/High"

# Bridge geometry renders at world identity: the bridge pass camera works in
# bridge-local frame, so the bridge's world position is irrelevant.
IDENTITY_MAT4 = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]

# Officer instance world transform — IDENTITY (bridge-set space, the same frame
# as the bridge mesh, which realize_set also places at identity).
#
# Why NOT the negate-X-basis flip the replaced placement layer assumed: in this
# renderer u_model multiplies the whole posed vertex (gl_Position =
# proj·view·u_model·skin·v in skinned_bridge.vert), and the placement clip's
# root track bakes the STATION translation into `skin`. An X-flip u_model
# therefore mirrors not just the body geometry but the station position across
# the bridge centerline, dropping laterally-offset officers (the Commander/XO)
# into their mirror-image seat (the guest chair) — the symptom seen in live
# verify. Ships avoid this because their world translation rides in the matrix's
# 4th column (unflipped); an officer's station translation does not — it is
# inside the palette. The skinned bridge sub-pass disables back-face culling
# (bridge_pass.cc) and bridge.frag does no normal-based lighting, so identity
# does NOT render officers inside-out/dark — the flip's only effects here were
# the (buggy) position mirror plus a left/right body-geometry mirror.
#
# Live-tuning anchor: keeping the body's authored handedness AND the station
# position both correct needs the station translation pulled out of the bone
# palette into u_model's 4th column (ship-style) — a renderer-side follow-up.
# Until then identity prioritises correct seating. Row-major.
OFFICER_TRANSFORM = list(IDENTITY_MAT4)

# Captain's-chair eye position + zoom params, taken from the SDK
# ZoomCameraObjectClass ("maincamera") at mission load (see
# _after_mission_loaded). Defaults are GalaxyBridge's create-time values; the
# host overwrites them per bridge — config-driven for every bridge.
# The zoom params are FOV multipliers + seconds consumed by _BridgeCamera's
# zoom state machine.
_BRIDGE_CAMERA_EYE: tuple = (0.683736, 86.978439, 50.0)
# Captain camera-mode "place by direction" movement, harvested from the SDK
# GalaxyBridgeCaptain mode (CameraModes.py): ((mx, my, mz), start_rad, end_rad)
# or None. Applied by _eye_offset as a gradual lift as the view turns off
# bridge-forward: the eye eases out (forward -Y + up +Z) over the SDK angle band
# — matching the original's rise on turn. None → no movement (e.g. Sovereign).
_BRIDGE_CAMERA_MOVE: tuple = None
# Feel knob over the SDK movement magnitude (SDK = 1.0). Tune to taste.
_BRIDGE_CAMERA_MOVE_SCALE: float = 1.0
_BRIDGE_ZOOM_MIN: float = 1.0     # SDK GetMinZoom — zoomed-in FOV factor
_BRIDGE_ZOOM_MAX: float = 1.0     # SDK GetMaxZoom — captain FOV factor
_BRIDGE_ZOOM_TIME: float = 0.0    # SDK GetZoomTime — ease duration (seconds)
_BRIDGE_ZOOM_CAM = None            # bridge "maincamera" ZoomCameraObjectClass (harvested at load)
_VIEWSCREEN_LOOK_PITCH = 0.0       # extra downward pitch to centre the screen (tunable)

# Lighting defaults — used by both the per-tick fallback (when no active set
# has lights) and as the conceptual source of truth that the C++
# host_bindings.cc default-constructed Lighting struct mirrors.
DEFAULT_AMBIENT: tuple[float, float, float] = (0.1, 0.1, 0.1)
DEFAULT_DIRECTIONALS: list = [
    # Single top-down directional matching frame.cc's pre-Phase-1 default.
    # ((dx, dy, dz) toward light, (r, g, b))
    ((0.3, 1.0, 0.2), (1.0, 1.0, 1.0)),
]

# In-warp lighting (streak phase). The system the player left has its render
# instances torn down (the set itself stands), so its sun no longer lights the
# scene; the only light is the warp tunnel rushing toward the ship.
# A bright cool key from AHEAD (down travel_dir) lights the front of the hull as
# if by the tunnel, with a dim cool back-fill so the rear isn't black, over a low
# cool ambient. Direction is a deliberate cinematic vector (the warp heading),
# not a world-up reference. Biased strong for first-look calibration — dial down
# to taste (calibrate up, then down). All three scale by streak_intensity so the
# warp look fades in at the burst and out at the exit.
_WARP_LIGHT_KEY: tuple = (0.7, 0.9, 1.6)      # cool blue-white, from ahead
_WARP_LIGHT_FILL: tuple = (0.12, 0.16, 0.30)  # dim cool, from behind
_WARP_LIGHT_AMBIENT: tuple = (0.05, 0.07, 0.13)

# Ship Property Viewer fill light (dev-only). In hull-texture mode the side of
# the ship facing away from the system's sun was near black: only ambient
# reaches it, and the directional-ambient gradient (0.8) leaves that face 20%
# of ambient. While the SPV is open, a fill directional is added from the
# ANTI-key direction at this fraction of the brightest key's colour (the warp
# rig's key + back-fill pattern). A fill rather than a bigger ambient because
# the gradient multiplies ambient too: an ambient big enough to read the dark
# face would blow out the lit one. The fill also halves the gradient's
# coherence, softening it only while the SPV is up. Mark tunes this live.
SPV_FILL_STRENGTH: float = 0.45


def _spv_frame_lighting(ambient, directionals, spv_open):
    """(ambient, directionals) for this frame. Closed: the inputs, returned
    as they are, so in-game lighting is untouched. Open: plus a fill from
    the anti-key direction (see SPV_FILL_STRENGTH), within the 4-light cap."""
    if not spv_open or not directionals:
        return ambient, directionals

    def _lum(c):
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    (kx, ky, kz), kcol = max(directionals, key=lambda d: _lum(d[1]))
    m = (kx * kx + ky * ky + kz * kz) ** 0.5
    if m < 1e-9:
        return ambient, directionals
    fill = ((-kx / m, -ky / m, -kz / m),
            tuple(SPV_FILL_STRENGTH * c for c in kcol))
    return ambient, list(directionals)[:3] + [fill]


# Galaxy-map units/sec the procedural-sky vantage flies forward during transit.
# Galaxy systems sit ~50-260 units apart, so ~15 u/s over a 10-20s transit
# covers a full inter-system hop — clear cluster/nebula parallax. Tunable.
_WARP_SKY_RATE: float = 15.0


# Last authored starbox seen while NOT in warp transit, kept so a transit with
# the procedural sky off has something to draw. The source set STANDS at burst
# (warp._WarpDepartAction drops only its render instances) -- but the player
# has been moved into BC's persistent "warp" set (spec §1b), which becomes
# both the explicit rendered set and the set containing the player, so
# `_resolve_active_set` resolves to it. That set has no authored backdrops of
# its own (a mission may park ships there, but never lighting/backdrop data),
# so by transit time there is nothing left to aggregate from -- without this
# the transit renders black. Reset by tests/conftest.py.
_last_static_backdrops: list = []


def _note_static_backdrops(backdrops) -> None:
    """Remember the stock-BC starbox currently on screen (procedural sky off).

    Called from the render tick on non-transit frames, where `backdrops` is
    already `_authored_backdrops(active_set)` -- so this costs a list copy and
    no extra aggregation."""
    global _last_static_backdrops
    _last_static_backdrops = list(backdrops)


def _warp_transit_backdrops(wvfx):
    """Sky to draw during a set-to-set warp transit.

    Procedural sky ON -> project from the warp manager's advancing vantage, so
    the distant clusters/nebulae stream past ("moving through the galaxy").
    Procedural sky OFF -> hold the last authored starbox STATIC: stock BC has
    no galaxy model to fly through, so the starfield stays put while the
    streaks carry the sense of motion.

    Blacked-out ([]) only when there is genuinely nothing to draw -- the source
    was never galaxy-mapped (sky on), or the set had no authored backdrops at
    all (sky off). The latter is the pre-existing behaviour for mission sets
    that ship without a starbox, not a regression."""
    if not r.procedural_sky_enabled():
        return list(_last_static_backdrops)
    vantage = wvfx.sky_vantage(_WARP_SKY_RATE)
    if vantage is None:
        return []
    from engine.appc import sky_projection as sp
    return sp.project_sky(vantage, sp.load_sector_model())


def _warp_transit_lighting(travel, streak):
    """(ambient, directionals) for the in-warp scene.

    `travel` is the world-space warp heading; `streak` (0..1) fades the whole
    rig in/out. The key light points TOWARD the travel direction (lit from where
    the ship is flying into); the fill comes from directly behind.
    """
    tx, ty, tz = travel
    m = (tx * tx + ty * ty + tz * tz) ** 0.5
    fwd = (0.0, 1.0, 0.0) if m < 1e-6 else (tx / m, ty / m, tz / m)
    back = (-fwd[0], -fwd[1], -fwd[2])
    s = 0.0 if streak < 0.0 else (1.0 if streak > 1.0 else streak)
    key = tuple(c * s for c in _WARP_LIGHT_KEY)
    fill = tuple(c * s for c in _WARP_LIGHT_FILL)
    amb = tuple(c * s for c in _WARP_LIGHT_AMBIENT)
    return amb, [(fwd, key), (back, fill)]

from engine.cameras import (
    CAM_BACK_RADII, CAM_UP_RADII, CAM_MIN_RADII, CAM_MAX_RADII,
    CameraMode,
)
from engine.cameras.dof import FocusSolver as _DofFocusSolver

# Depth-of-field focus. Module-level so the dev keybindings can nudge the
# live lens strengths without threading a reference through the loop.
_focus_solver = _DofFocusSolver()


def _drop_motion_vel(ship) -> None:
    """Drop the motion law's velocity vector (``_motion_vel``) of a ship
    something other than the law is moving, so the law re-seeds it along the
    nose when it next flies the ship. Through the descriptor, so kernel M's
    mirror drops it too; written only when one stands, so a long warp burst
    or dash pushes once."""
    if getattr(ship, "_motion_vel", None) is not None:
        ship._motion_vel = None


class _PlayerControl:
    """Keyboard-driven ship-transform integrator.

    Throttle:
        1-9 → target speed = (level/9) × MaxSpeed
        0   → target = 0
        R   → target = -0.25 × MaxSpeed (BC's "reverse 1/4 impulse" idiom)

    Speed ramps from current toward target at MaxAccel rate (units/s²).
    Held W/S/A/D/Q/E turns at MaxAngularVelocity (no angular ramp in v1).

    When the ship has no ImpulseEngineSubsystem with non-zero MaxSpeed,
    falls back to legacy IMPULSE_UNIT × level so fake-ship tests and
    ships before SetupProperties has run still work.
    """

    # Legacy fallbacks — used when the live impulse subsystem isn't populated.
    TURN_RATE_RAD_PER_S = 1.5    # ~86°/s
    IMPULSE_UNIT        = 50.0   # BC units/s per level
    FALLBACK_MAX_ACCEL  = 1.0e9  # effectively instant — preserves legacy semantics
    REVERSE_LEVEL       = -2

    # Reverse magnitude as a fraction of MaxSpeed: 2/9 -- the reverse key is
    # impulse level 2 of 9 backwards (measured on stbc.exe, stbc-oracle
    # mechanics reference, Movement / Throttle).
    REVERSE_FRACTION = 2.0 / 9.0

    def __init__(self, input_map=None):
        # Single source of truth for action → physical key.  Defaults to a
        # fresh InputMap (stock keys, no file) so headless tests that build
        # _PlayerControl() keep the W/S/A/D/Q/E/R/0 defaults.
        if input_map is None:
            from engine.input_map import InputMap
            input_map = InputMap()
        self._input_map = input_map
        self._reset_state()

    def reset(self, player=None) -> None:
        """Forget the ship this helm was flying (our design: the throttle,
        speed and rates are our helm's state, one object for the whole run,
        not BC's). Called on a mission swap (_run_frame_sim's swap block)
        and when the player OBJECT changes (_on_player_change:
        RecreatePlayer, SetPlayer to another ship), so the old ship's
        throttle never flies the new one out of its start. Every
        __init__ value is restored except the input map.

        With `player`, the helm then takes it up as it finds it: owned by
        its AI if it has one (so the next apply() runs no manual-to-AI
        hand-off, which would write this helm's zero speed onto it), else
        resumed from its own motion (_sync_control_from_ship), at throttle
        0."""
        self._reset_state()
        if player is None:
            return
        ai = player.GetAI() if hasattr(player, "GetAI") else None
        if ai is not None:
            self._ai_owned = True
        else:
            self._sync_control_from_ship(player)

    def _reset_state(self) -> None:
        self.impulse_level = 0  # signed: -2..9; 0 = stop
        self._current_speed = 0.0
        self._current_pitch_rate = 0.0
        self._current_yaw_rate   = 0.0
        self._current_roll_rate  = 0.0
        self._drift_velocity = None   # TGPoint3 while drifting (f==0), else None
        # Set by the warp sequence (host) during a warp: forces the ship's speed
        # (0 = hold during align, >0 = burst forward during transit) along its
        # current warp-aligned heading, ignoring throttle/input. None = normal
        # player control. The camera follows, so the dust velocity-smear adds to
        # the warp streak.
        self._warp_speed_override = None
        # True while a helm AI (player.GetAI() non-None) owns ship motion —
        # apply() then skips the whole ship-motion path (translation AND
        # rotation) and the AI setpoints + kernel M's motion row integrate the
        # transform instead. Tracked so both handoff edges can re-sync state
        # (manual→AI: seed the ship-side integrator; AI→manual: resume from
        # the ship's actual motion with no velocity snap).
        self._ai_owned = False
        # True while a dash owns the ship (see apply()); the first apply()
        # after its drop-out re-syncs from the ship.
        self._dash_owned = False
        # Scroll-wheel throttle nudges arrive outside apply() (see
        # _route_scroll_wheel); latch them so a nudge while an AI owns the
        # ship counts as manual input and cancels the AI next apply().
        self._manual_throttle_nudge = False

    def nudge_throttle(self, notches: int) -> None:
        """Step the discrete impulse throttle one notch per detent.

        Level set: REVERSE_LEVEL (-2), 0 (stop), 1..9 (impulse). There is
        no -1: down from 0 jumps to reverse, up from reverse returns to 0.
        Forward caps at 9; reverse floors at REVERSE_LEVEL.
        """
        for _ in range(abs(int(notches))):
            if notches > 0:
                if self.impulse_level < 0:
                    self.impulse_level = 0
                elif self.impulse_level < 9:
                    self.impulse_level += 1
            elif notches < 0:
                if self.impulse_level <= 0:
                    self.impulse_level = self.REVERSE_LEVEL
                else:
                    self.impulse_level -= 1
        if notches:
            self._manual_throttle_nudge = True

    # ── Hardpoint accessors ──────────────────────────────────────────────────

    @staticmethod
    def _get_ies(player):
        getter = getattr(player, "GetImpulseEngineSubsystem", None)
        return getter() if getter else None

    def GetTargetSpeed(self, player) -> float:
        """Convert impulse_level into the throttle-commanded target speed.

        Throttle is a fraction of the engine's LIVE max speed — GetMaxSpeed()
        already carries BC's derating (damaged pods x the engine power slider,
        subsystems.impulse_output_fraction), so it must NOT be scaled again
        here. At the slider's 125 % ceiling full throttle targets 1.25 x the
        authored MaxSpeed; with a pod shot out it targets correspondingly less,
        which is exactly the cap _effective_motion enforces, so command and cap
        agree by construction.
        """
        ies = self._get_ies(player)
        # The AUTHORED value decides whether this ship has real limits at all;
        # the live one can legitimately be 0 (engines out) without meaning
        # "fallback ship".
        authored_max = ies.GetAuthoredMaxSpeed() if ies is not None else 0.0
        effective_max = ies.GetMaxSpeed() if ies is not None else 0.0
        if authored_max > 0.0:
            if self.impulse_level >= 0:
                return (self.impulse_level / 9.0) * effective_max
            return -self.REVERSE_FRACTION * effective_max
        if self.impulse_level >= 0:
            return self.impulse_level * self.IMPULSE_UNIT
        return self.impulse_level * self.IMPULSE_UNIT

    def GetCurrentSpeed(self) -> float:
        return self._current_speed

    def GetCurrentPitchRate(self) -> float: return self._current_pitch_rate
    def GetCurrentYawRate(self)   -> float: return self._current_yaw_rate
    def GetCurrentRollRate(self)  -> float: return self._current_roll_rate

    @staticmethod
    def _ramp_toward(current: float, target: float, step: float) -> float:
        delta = target - current
        if abs(delta) <= step:
            return target
        return current + (step if delta > 0 else -step)

    @staticmethod
    def _apply_body_rotation(player, pitch_rate: float, yaw_rate: float,
                             roll_rate: float, dt: float) -> None:
        """Integrate body-frame pitch/yaw/roll rates into the player's world
        rotation for one tick. Column-vector matrices, body-frame delta
        POST-multiplies (R · D); pitch (X) → yaw (Z) → roll (Y) Euler order.
        See CLAUDE.md ↦ 'Rotation matrix convention'. No-op when all rates
        are zero.

        Yaw (about Z) and roll (about Y) are negated relative to the input
        rates: the 2026-06-18 un-mirror made the ship frame right-handed
        (AlignToVectors builds forward × up, so GetCol(0) flipped sign). The
        body-frame yaw/roll deltas move forward/up toward body ±X, which maps
        to world through that flipped GetCol(0) — so the on-screen swing
        reversed for yaw and roll, while pitch (toward body +Z = unchanged
        GetCol(2)) stayed put. Negating restores "press right → turn right /
        roll right". See docs/superpowers/plans/2026-06-18-render-handedness-
        unmirror.md."""
        # Publish the body-frame angular velocity the collision model reads
        # (collisions._resolve_body: contact-point velocity = v_cm + omega x r).
        # Same mapping as the AI handoff (_sync_ship_integrator_from_control):
        # pitch = cav.x, yaw = -cav.z, roll = -cav.y. Written EVERY tick, zero
        # included, so a released key stops the ship "spinning" against a
        # neighbour. Live 2026-09-21: without this the player could pitch the
        # saucer 180 degrees through a Warbird with no contact -- rotation had
        # zero slip, so no grind, no impulse, no scuff -- while the first bit
        # of thrust (v_cm != 0) collided at once.
        # A whole value: the field is owned by the C++ row, and a read is a
        # fresh copy, so an in-place edit would be lost (Stage 3c).
        if getattr(player, "_current_angular_velocity", None) is not None:
            player._current_angular_velocity = TGPoint3(
                pitch_rate, -roll_rate, -yaw_rate)
        if not (pitch_rate or yaw_rate or roll_rate):
            return
        R = player.GetWorldRotation()
        R_pitch = TGMatrix3(); R_pitch.MakeRotation( pitch_rate * dt, TGPoint3(1.0, 0.0, 0.0))
        R_yaw   = TGMatrix3(); R_yaw.MakeRotation(  -yaw_rate  * dt, TGPoint3(0.0, 0.0, 1.0))
        R_roll  = TGMatrix3(); R_roll.MakeRotation( -roll_rate * dt, TGPoint3(0.0, 1.0, 0.0))
        delta = R_pitch.MultMatrix(R_yaw).MultMatrix(R_roll)
        player.SetMatrixRotation(R.MultMatrix(delta))

    # ── Helm-AI ownership handoff ────────────────────────────────────────────
    #
    # When a helm AI is installed on the player (MissionLib.SetPlayerAI —
    # Orbit Planet, All Stop/Stay, Intercept...), the AI's setpoints +
    # kernel M's motion row (native_motion; motion_step.cc) own BOTH translation and
    # rotation; apply() must not run its ship-motion path or it clobbers the
    # integrator (the unconditional velocity publish at the bottom of apply() zeroes
    # the AI-set velocity; _apply_body_rotation fights the AI's angular
    # setpoints). The rate mapping between the two integrators: ship
    # ._current_angular_velocity applies (x, z, y) about (X, Z, Y) with no
    # negation (kernel M's rotation integration), while _apply_body_rotation negates yaw
    # and roll — so pitch ≡ cav.x, yaw ≡ −cav.z, roll ≡ −cav.y.

    def _detect_manual_flight_input(self, h) -> bool:
        """True when the player is actively flying this tick: a throttle edge
        (reverse / full stop / digit, honoring the same modifier guards as
        the normal throttle path) or any held rotation key. Used only while
        an AI owns the ship — BC semantics: a manual helm input overrides
        the current order."""
        im = self._input_map
        keys = getattr(h, "keys", None)
        _super_held = (
            h.key_state(keys.KEY_LEFT_SUPER)
            if keys is not None and hasattr(keys, "KEY_LEFT_SUPER") else False
        )
        _ctrl_held = _ctrl_held_either(h)
        if h.key_pressed(im.code("reverse")) and not (_super_held or _ctrl_held):
            return True
        if h.key_pressed(im.code("full_stop")):
            return True
        # ALT/CTRL digit chords (power presets, maneuver orders) must not
        # also be read as a manual throttle edge — same suppression as the
        # normal throttle path below (Finding 3).
        if keys is not None and not _shift_held(h) and not (_alt_held(h) or _ctrl_held):
            digit_codes = (
                keys.KEY_1, keys.KEY_2, keys.KEY_3, keys.KEY_4, keys.KEY_5,
                keys.KEY_6, keys.KEY_7, keys.KEY_8, keys.KEY_9,
            )
            for code in digit_codes:
                if h.key_pressed(code):
                    return True
        for action in ("pitch_down", "pitch_up", "yaw_left", "yaw_right",
                       "roll_left", "roll_right"):
            if h.key_state(im.code(action)):
                return True
        return False

    def _sync_ship_integrator_from_control(self, player) -> None:
        """Manual → AI handoff: seed the ship-side integrator state
        (ship._current_speed / ._current_angular_velocity) from the
        player-control state so the AI ramp starts from the ship's actual
        motion instead of a stale value from a previous AI period."""
        player._current_speed = self._current_speed
        # A whole value (the field is owned by the C++ row; a read is a copy).
        if getattr(player, "_current_angular_velocity", None) is not None:
            player._current_angular_velocity = TGPoint3(
                self._current_pitch_rate, -self._current_roll_rate,
                -self._current_yaw_rate)

    def _sync_control_from_ship(self, player) -> None:
        """AI → manual handoff: resume player control from the ship's actual
        motion so there is no velocity/rotation snap. Speed is the published
        velocity projected onto ship-forward (manual flight is always along
        facing); angular rates map through the yaw/roll negation (see the
        section comment above). The AI's setpoints are cleared so
        kernel M's setpoint flight disengages and stops double-driving the ship.

        While the motion law's vector (``_motion_vel``) stands, the speed is
        ITS speed, ``[3]``, so the helm's next step_vector_velocity trusts
        the vector (the re-seed contract): a ship taken over mid-turn keeps
        its course lag instead of snapping onto the nose at |v| cos(lag).
        With no vector (never stepped, or dropped by a warp or a dash) it is
        the published velocity on the nose, as before the motion law."""
        mv = getattr(player, "_motion_vel", None)
        if type(mv) is tuple and len(mv) == 4:
            self._current_speed = mv[3]
        else:
            fwd = player.GetWorldRotation().GetCol(1)
            v = player.GetVelocity()
            self._current_speed = v.x * fwd.x + v.y * fwd.y + v.z * fwd.z
        cav = getattr(player, "_current_angular_velocity", None)
        if cav is not None:
            self._current_pitch_rate = cav.x
            self._current_yaw_rate   = -cav.z
            self._current_roll_rate  = -cav.y
        player._speed_setpoint = None
        player._target_angular_velocity_setpoint = None
        # Taking the conn also aborts any AI-initiated in-system-warp
        # transit (BC: touching the helm cancels the autopilot's warp).
        # Through _end_in_system_warp so the end is announced (ruling R10).
        if getattr(player, "_insystem_warp_transit", None) is not None:
            player._end_in_system_warp("aborted")

    def _cancel_player_ai(self, player) -> None:
        """Clear the player's helm AI (BC: manual input overrides the current
        order). Mirrors the SDK cancel path — MissionLib.SetPlayerAI(ctrl,
        None) → pPlayer.ClearAI() + g_sPlayerShipController update — without
        importing MissionLib from the engine: clear the AI directly and
        best-effort sync the SDK-visible controller global when the module
        is already loaded (TacticalInterfaceHandlers / BridgeHandlers gate
        manual-fire paths on it being None/'Captain')."""
        player.ClearAI()
        ml = sys.modules.get("MissionLib")
        if ml is not None and hasattr(ml, "g_sPlayerShipController"):
            try:
                ml.g_sPlayerShipController = None
            except Exception as _e:
                dev_mode.log_swallowed("sync g_sPlayerShipController", _e)

    # ── Per-tick step ────────────────────────────────────────────────────────

    def apply(self, player, dt: float, h) -> None:
        """Read keys, update player transform.

        `h` is the _dauntless_host bindings module (or any object with
        key_state, key_pressed, and `keys.KEY_*` attributes).
        """
        # Warp override: while warping the WarpVFX manager owns the ship (the
        # turn is applied by _warp_apply_turn). Burst forward at the override
        # speed (or hold at 0 during align) along the current warp-aligned
        # heading, ignoring throttle/input so the ship can't be steered mid-warp
        # and there's a single motion path (no double-translate).
        #
        # Every exit below that moves (or leaves) the player without the
        # motion law (step_vector_velocity) records no thrust
        # (ship_motion._no_thrust): the motion stage writes nothing for the
        # setpoint-less player, so the helm's last law step would otherwise
        # stand in GetAccelerationTG (FireScript's 0.5*a*t^2 lead).
        #
        # The same exits drop the law's velocity vector (_drop_motion_vel):
        # the warp burst and a dash move the ship on their own, so the vector
        # would still hold the course flown before them, at a speed nothing
        # rewrote (the re-seed contract, ship_motion.step_vector_velocity).
        if self._warp_speed_override is not None:
            _no_thrust(player)
            _drop_motion_vel(player)
            s = float(self._warp_speed_override)
            self._current_speed = s
            if s != 0.0:
                fwd = player.GetWorldRotation().GetCol(1)
                p = player.GetTranslate()
                player.SetTranslateXYZ(p.x + fwd.x * s * dt,
                                       p.y + fwd.y * s * dt,
                                       p.z + fwd.z * s * dt)
                player._publish_velocity(TGPoint3(fwd.x * s, fwd.y * s, fwd.z * s))
            return
        # A dash (engine/appc/dash.py) owns the ship from the press to the
        # drop-out: steering, throttle and every other key are inert, read
        # nothing -- except full stop, which drops out at rest.
        from engine.appc import dash
        if dash.is_dashing(player):
            _no_thrust(player)
            _drop_motion_vel(player)
            self._dash_owned = True
            self._manual_throttle_nudge = False
            if h.key_pressed(self._input_map.code("full_stop")):
                dash.drop_out(player, "stopped")
            return
        if self._dash_owned:
            # Dropped out: resume from the ship's actual motion (at rest, or
            # the speed the dash left it with), not the pre-dash throttle.
            self._dash_owned = False
            self._ai_owned = False
            self._sync_control_from_ship(player)
            if self._current_speed == 0.0:
                self.impulse_level = 0
        # A Set Course arrival turn (dash.py, Mark 2026-09-27) swings the ship
        # onto its placement from dash.tick, which runs after this each frame;
        # any steering or throttle input takes the conn back first, and this
        # same tick's input then registers as normal.
        if dash.is_arrival_turning(player) and (
                self._manual_throttle_nudge
                or self._detect_manual_flight_input(h)):
            dash.cancel_arrival_turn(player)
        # Helm-AI ownership arbitration (see section comment above apply()).
        nudged = self._manual_throttle_nudge
        self._manual_throttle_nudge = False
        ai = player.GetAI() if hasattr(player, "GetAI") else None
        if ai is not None:
            if nudged or self._detect_manual_flight_input(h):
                # BC: a manual helm input overrides the current order —
                # cancel the AI, resume from the ship's actual motion, and
                # fall through so this same tick's input registers.
                was_warping = getattr(player, "_insystem_warp_transit", None) is not None
                self._cancel_player_ai(player)
                self._sync_control_from_ship(player)
                if was_warping:
                    # Mark's ruling: taking the helm mid in-system-warp
                    # resumes at FULL IMPULSE — the live max-impulse speed —
                    # not at the zeroed velocity _end_in_system_warp (run by
                    # ClearAI, above) just published, and not at the warp's
                    # own cruise speed. Same source the throttle ramp's cap
                    # uses (_get_ies → GetMaxSpeed, already derated for
                    # damage and power). Only this path: every other
                    # takeover keeps _sync_control_from_ship's real-velocity
                    # resume untouched.
                    ies = self._get_ies(player)
                    full_impulse = ies.GetMaxSpeed() if ies is not None else 0.0
                    if full_impulse > 0.0:
                        fwd = player.GetWorldRotation().GetCol(1)
                        self._current_speed = full_impulse
                        player._publish_velocity(TGPoint3(fwd.x * full_impulse,
                                                     fwd.y * full_impulse,
                                                     fwd.z * full_impulse))
                self._ai_owned = False
            else:
                # AI owns ship motion — skip the entire ship-motion path
                # (the camera update lives in _apply_input and still runs).
                if not self._ai_owned:
                    self._ai_owned = True
                    self._sync_ship_integrator_from_control(player)
                return
        elif self._ai_owned:
            # AI released the conn (order finished / cleared) — resume
            # manual control from the ship's actual motion, no snap.
            self._sync_control_from_ship(player)
            self._ai_owned = False
        # 1. Throttle (one-shot edges).  R is checked before digits.
        # Shift+digit is reserved for alert-level binding (Shift+1/2/3 →
        # SetAlertLevel); ALT/CTRL+digit are the power-preset (ET_MANAGE_POWER)
        # and maneuver-order (ET_MANEUVER) chords — suppress digit throttle
        # while shift OR alt OR ctrl is held so none of these bindings fire
        # together (Finding 3).
        # Cmd+R / Ctrl+R is the CEF reload hotkey and must not also
        # trigger reverse-thrust; suppress when either modifier is held.
        _super_held = h.key_state(h.keys.KEY_LEFT_SUPER) if hasattr(h.keys, "KEY_LEFT_SUPER") else False
        _ctrl_held = _ctrl_held_either(h)
        _alt_is_held = _alt_held(h)
        if h.key_pressed(self._input_map.code("reverse")) and not (_super_held or _ctrl_held):
            self.impulse_level = self.REVERSE_LEVEL
        elif h.key_pressed(self._input_map.code("full_stop")):
            self.impulse_level = 0
        elif not _shift_held(h) and not (_alt_is_held or _ctrl_held):
            digit_codes = [
                h.keys.KEY_1, h.keys.KEY_2, h.keys.KEY_3, h.keys.KEY_4,
                h.keys.KEY_5, h.keys.KEY_6, h.keys.KEY_7, h.keys.KEY_8,
                h.keys.KEY_9,
            ]
            for level, code in enumerate(digit_codes, start=1):
                if h.key_pressed(code):
                    self.impulse_level = level
                    break

        # ── Engine effectiveness for this tick (spec 2026-06-10) ─────────
        ies = self._get_ies(player)
        f = impulse_online_fraction(ies)

        # ── Total loss → inertial drift ─────────────────────────────────
        if f <= 0.0:
            if self._drift_velocity is None:
                fwd = player.GetWorldRotation().GetCol(1)
                self._drift_velocity = TGPoint3(
                    fwd.x * self._current_speed,
                    fwd.y * self._current_speed,
                    fwd.z * self._current_speed,
                )
            # residual rotation: held rates, no thrust, no decay
            self._apply_body_rotation(
                player, self._current_pitch_rate, self._current_yaw_rate,
                self._current_roll_rate, dt,
            )
            d = self._drift_velocity
            p = player.GetTranslate()
            player.SetTranslateXYZ(p.x + d.x * dt, p.y + d.y * dt, p.z + d.z * dt)
            player._publish_velocity(TGPoint3(d.x, d.y, d.z))
            player._current_speed = self._current_speed    # (as below)
            _no_thrust(player)
            return

        # ── Powered flight: clear drift, re-seed speed ──────────────────
        if self._drift_velocity is not None:
            self._current_speed = self._drift_velocity.Length()
            self._drift_velocity = None

        em = _effective_motion(player)

        # Linear target (capped); integrated below on the velocity vector.
        commanded = self.GetTargetSpeed(player)
        if em.has_linear:
            target_speed = _cap_keep(commanded, self._current_speed, em.max_speed)
            accel = em.max_accel if em.max_accel > 0.0 else self.FALLBACK_MAX_ACCEL
        else:
            target_speed = commanded
            accel = self.FALLBACK_MAX_ACCEL

        # Angular: held keys → per-axis target rate, capped + ramped.
        # W=nose DOWN S=nose UP A=yaw LEFT D=yaw RIGHT Q=roll LEFT E=roll RIGHT
        if em.has_angular:
            ang_rate = em.max_ang_vel
            aa = em.max_ang_accel if em.max_ang_accel > 0.0 else self.FALLBACK_MAX_ACCEL
        else:
            ang_rate = self.TURN_RATE_RAD_PER_S
            aa = self.FALLBACK_MAX_ACCEL
        pitch_target = 0.0; yaw_target = 0.0; roll_target = 0.0
        im = self._input_map
        if h.key_state(im.code("pitch_down")): pitch_target -= ang_rate
        if h.key_state(im.code("pitch_up")):   pitch_target += ang_rate
        if h.key_state(im.code("yaw_left")):   yaw_target   -= ang_rate
        if h.key_state(im.code("yaw_right")):  yaw_target   += ang_rate
        if h.key_state(im.code("roll_left")):  roll_target  += ang_rate
        if h.key_state(im.code("roll_right")): roll_target  -= ang_rate
        # BC's TurnShip (TacticalInterfaceHandlers) unitizes the sum of the
        # held keys' axes before SetTargetAngularVelocityFraction: two keys at
        # once (a diagonal) turn at 1/sqrt(2) of the rate on each axis, three
        # at 1/sqrt(3) -- the turn's total rate is the ship's max either way.
        _mag = _math.sqrt(pitch_target * pitch_target + yaw_target * yaw_target
                         + roll_target * roll_target)
        if _mag > ang_rate > 0.0:
            _k = ang_rate / _mag
            pitch_target *= _k; yaw_target *= _k; roll_target *= _k
        if em.has_angular:
            pitch_target = _cap_keep(pitch_target, self._current_pitch_rate, em.max_ang_vel)
            yaw_target   = _cap_keep(yaw_target,   self._current_yaw_rate,   em.max_ang_vel)
            roll_target  = _cap_keep(roll_target,  self._current_roll_rate,  em.max_ang_vel)
        # BC eases into and out of turns with the impulse law (capped at
        # MaxAngularAccel, then tau = 1 s) -- ship_motion's angular ramp. A
        # ship with no authored limits keeps the legacy instant response.
        # The law acts on the rate VECTOR: a diagonal's total rate eases in
        # like a single axis (measured, motion3).
        (self._current_pitch_rate, self._current_yaw_rate,
         self._current_roll_rate) = law_step_vector(
            (self._current_pitch_rate, self._current_yaw_rate, self._current_roll_rate),
            (pitch_target, yaw_target, roll_target),
            aa if em.has_angular else self.FALLBACK_MAX_ACCEL, dt)
        # Rotation integration (R · D body-frame delta; see CLAUDE.md).
        self._apply_body_rotation(
            player, self._current_pitch_rate, self._current_yaw_rate,
            self._current_roll_rate, dt,
        )

        # Position integration: BC's impulse law on the velocity VECTOR
        # (ship_motion.step_vector_velocity), so the course lags the nose in
        # a turn and the speed bleeds, as measured. Publish world velocity
        # unconditionally so GetVelocity() is authoritative for the
        # collision system (zero when stationary).
        forward = player.GetWorldRotation().GetCol(1)
        vx, vy, vz, self._current_speed = step_vector_velocity(
            player, forward, self._current_speed, target_speed, accel, dt,
            snap=not em.has_linear)
        player._publish_velocity(TGPoint3(vx, vy, vz))
        # The ship's speed record is the law's vector speed, as kernel M
        # keeps it for every ship it flies (our design): the SDK's
        # SetVelocity trusts the vector against it (ShipClass.SetVelocity),
        # so a hard stop or push lands whatever the frame order, and the
        # SDK's GetImpulse / IsReverse read the hand-flown player live.
        player._current_speed = self._current_speed
        if vx or vy or vz:
            p = player.GetTranslate()
            player.SetTranslateXYZ(p.x + vx * dt, p.y + vy * dt, p.z + vz * dt)


from engine.cameras.chase import _ChaseCamera as _CameraControl


class _ViewModeController:
    """Bridge/exterior view modality — a stateless facade over the SDK
    TopWindow flags (engine/appc/top_window.py), which are the single
    source of truth (pull model; spec
    docs/superpowers/specs/2026-07-05-mission-view-camera-input-locks-design.md §1).

    SPACE dispatches ET_INPUT_TOGGLE_BRIDGE_AND_TACTICAL through
    TopWindow's instance-handler chain so missions can swallow the toggle
    (E1M1/E1M2 TacticalToggleHandler); the bottom-of-chain default
    performs the flag flip synchronously during dispatch. SDK calls like
    ForceBridgeVisible are plain flag writes the next frame's read picks
    up — no listeners, nothing to re-wire on mission swap.
    """

    @property
    def is_bridge(self) -> bool:
        from engine.appc.top_window import bridge_flag
        return bridge_flag()

    @property
    def is_exterior(self) -> bool:
        return not self.is_bridge

    def toggle(self) -> None:
        from engine.appc.top_window import TopWindow_GetTopWindow
        TopWindow_GetTopWindow().ToggleBridgeAndTactical()

    def set_bridge(self) -> None:
        """Force bridge view (used to start a bridge cutscene)."""
        from engine.appc.top_window import TopWindow_GetTopWindow
        TopWindow_GetTopWindow().ForceBridgeVisible()

    def apply(self, h) -> None:
        """Poll space-pressed; on edge, route through the SDK chain.

        The bridge/tactical toggle is suppressed during a cutscene:

        * MissionLib cutscene mode (StartCutscene .. EndCutscene). BC blocks
          the view toggle while a cutscene plays and re-enables it at
          EndCutscene — E1M1's "Captain, the bridge is yours" beat. This is
          independent of RemoveControl/AllowKeyboardInput, which gates *ship*
          control (helm, fire) and is NOT returned at that beat, yet the view
          toggle works there.
        * A bridge-cutscene camera path is queued or playing. Such a path
          forces the view to bridge every frame (_compute_camera's set_bridge),
          so a toggle would flip to exterior for a single frame before being
          reverted — a visible flash. Suppress the toggle outright instead.
        """
        if h.key_pressed(h.keys.KEY_SPACE):
            from engine.appc.top_window import (
                TopWindow_GetTopWindow,
                dispatch_toggle_bridge_and_tactical,
            )
            if TopWindow_GetTopWindow().IsCutsceneMode():
                return
            from engine.bridge_cutscene import get_controller
            ctrl = get_controller()
            if ctrl is not None and ctrl.has_pending_camera():
                return
            dispatch_toggle_bridge_and_tactical()


def _tactical_hud_visible(*, is_exterior: bool, spv_open: bool,
                          cutscene_active: bool,
                          bridge_tactical_active: bool = False,
                          cinematic_active: bool = False) -> bool:
    """Whether the tactical HUD (ship displays, sensors, target list,
    weapons) should show this frame. It is an exterior-view element, but is
    ALSO shown on the bridge while the player is in bridge-tactical mode
    (the Tactical officer's menu is open, BC's g_bIsInBridgeTactical). Hidden
    while the Ship Property Viewer owns the frame, and during a cutscene so the
    letterbox frame stays cinematic (BC hides the tactical UI during
    StartCutscene..EndCutscene).

    Also hidden in BC's cinematic mode (F9), which is a clean camera view.
    Unlike a cutscene it applies no letterbox — only the HUD goes."""
    return (is_exterior or bridge_tactical_active) and not spv_open \
        and not cutscene_active and not cinematic_active


def _tactical_orders_visible(*, tactical_menu_open: bool, spv_open: bool,
                             cutscene_active: bool,
                             cinematic_active: bool = False) -> bool:
    """Whether the Orders/Tactics/Maneuvers command panes should show this
    frame. Shown whenever the Tactical crew menu is open, in EITHER view
    (matches SetupBridgeTactical + SetupTacticalTactical) — a broader gate
    than _tactical_hud_visible's bridge_tactical_active, which is
    bridge-view-only. Hidden under SPV and during a cutscene.

    Also hidden in BC's cinematic mode (F9), a clean camera view — the panel
    would otherwise stay on screen if the Tactical menu was open when the
    user pressed F9. cinematic_active carries that gate, mirroring
    _tactical_hud_visible/_reticle_visible."""
    return (tactical_menu_open and not spv_open and not cutscene_active
            and not cinematic_active)


def _reticle_visible(*, is_exterior: bool, has_player: bool,
                     reticle_hidden: bool,
                     cinematic_active: bool = False) -> bool:
    """Whether the target reticle + its captions should show this frame.
    Exterior-view element only (on the bridge it would draw over the bridge
    scene), needs a player to target from, and hides during a cutscene
    started with bHideReticle — reticle_hidden folds in the bHideReticle arg
    so E1M2's bHideReticle=FALSE cutscenes keep it.

    Also hidden in BC's cinematic mode (F9), a clean camera view that is NOT
    a cutscene (no letterbox, reticle_hidden stays False) — cinematic_active
    carries that gate, mirroring _tactical_hud_visible."""
    return (is_exterior and has_player and not reticle_hidden
            and not cinematic_active)


def _bridge_freelook_suppressed(*, crew_menu_open: bool,
                                cutscene_active: bool,
                                bridge_cutscene_pending: bool = False) -> bool:
    """Whether the bridge camera's mouse free-look is suppressed this frame.
    Suppressed while a crew menu is open (the cursor is freed to click it),
    during a cutscene (the letterbox pins the view — no free-look), and while a
    bridge cutscene camera is pending/active (the walk-on hand-off gap where the
    mission owns the view before StartCutscene sets cutscene_active; this is the
    yaw-drift window that froze the E1M1 view on the empty XO chair).

    NOT suppressed merely because the mission removed *ship* control
    (MissionLib.RemoveControl -> AllowKeyboardInput(0)/AllowMouseInput(0)): BC's
    RemoveControl disables helm/tactical control, not bridge interaction. E1M1's
    character-selection tutorial runs with ship control removed for the whole
    beat, yet the player MUST look around to aim at and select officers. Gating
    free-look on IsMouseInputAllowed() (the earlier walk-on-gap fix, 6d5f38db)
    broke that — the entire bridge locked up post-undock. The gap is covered
    instead by bridge_cutscene_pending, which is False during char-selection."""
    return crew_menu_open or cutscene_active or bridge_cutscene_pending


def _pump_walk_controller(walk_ctrl, renderer, dt, *, paused: bool) -> None:
    """Advance the CharacterAction AT_MOVE walk lifecycle for one frame.

    Runs every UNPAUSED frame regardless of view mode. This is deliberately NOT
    gated on ``view_mode.is_bridge`` like the purely-visual bridge-character
    pumps (idle gestures, gesture/turn anim, lip-sync, node anim): a walk's
    SETTLE fires the CharacterAction's Completed(), which advances the mission
    TGSequence. E1M1's UndockCutscene chains Picard's ``AT_MOVE "P"``
    (walk-to-chair) -> Inspection (enables the crew menus) -> collision re-enable
    right AFTER an exterior drydock cutscene, so the active view is not the
    bridge when the AT_MOVE fires. Gating this pump on bridge view left that
    walk unpumped -> never settled -> Completed() never fired -> the sequence
    jammed before Inspection (crew menus never enabled, control never restored:
    freelook + F1-F5 dead). The intro walk-on runs in bridge view, so it never
    hit this. Keep this view-independent. Idle when no move is pending/active
    (walk_ctrl.update early-returns), so the always-on pump is free."""
    if paused:
        return
    walk_ctrl.update(dt, renderer=renderer)


def _pump_bridge_doors(cutscene, renderer, *, paused: bool) -> None:
    """Drain queued lift-door TGAnimActions every unpaused frame, regardless
    of view mode.

    cutscene.update() (the CAMERA half of the per-tick bridge pump) only runs
    inside ``if view_mode.is_bridge:`` -- appropriate for the camera, which
    has nothing to drive outside that view. But LiftDoorAction's own
    TGSoundAction plays view-independently the instant its builder sequence
    fires (see PicardAnimations.MoveFromL1ToP1's 0.125s-delayed door step),
    so an AT_MOVE fired from EXTERIOR view (the same E1M1 UndockCutscene beat
    documented on _pump_walk_controller) played the door SOUND on time but
    left the door draw queued until the player next entered bridge view --
    where it swung open with nobody there. Keep this view-independent; the
    camera half of cutscene.update() stays view-gated where it already is."""
    if paused:
        return
    import App as _App
    cutscene._update_doors(renderer, _App.g_kAnimationManager)


def _pump_character_queues(characters) -> None:
    """Drive each active bridge officer's CharacterClass animation queue one step.

    UpdateAnimationQueue() plays the next queued record via the clip-player seam
    (appending to the controller's pending lists) and fires on_complete for any
    record that settles or drops -- which is a CharacterAction's Completed(),
    advancing the mission TGSequence. MUST run before char_anim.update() drains
    those pending lists. Never raises (a bad character must not stall the loop)."""
    for ch in characters:
        fn = getattr(ch, "UpdateAnimationQueue", None)
        if fn is None:
            continue
        try:
            fn()
        except Exception:
            pass


def _pump_char_anim(char_anim, renderer, dt, *, paused: bool) -> None:
    """Advance the bridge character transient-animation controller every
    unpaused frame, regardless of view mode.

    Like _pump_walk_controller and _pump_bridge_doors, this is deliberately NOT
    gated on ``view_mode.is_bridge``. BridgeCharacterAnimController.update() is
    not merely visual: it DRAINS the pending turn/glance/default queues and
    fires each settled _Action's on_complete — which is a CharacterAction's
    Completed(), which advances the mission TGSequence.

    AT_SAY_LINE_AFTER_TURN (the awaited-turn sibling of AT_SAY_LINE, the SDK's
    workhorse with ~1,600 sites carrying a turn target) defers the SPEECH
    ITSELF behind request_turn_to(on_complete=_speak), and request_turn_to
    only QUEUES. With the update() call living inside the bridge render
    block, any AT_SAY_LINE_AFTER_TURN fired while the player was in
    tactical/exterior view never drained -> the line was never spoken and the
    owning sequence hung until the player happened to look at the bridge.
    (Plain AT_SAY_LINE does not defer: it fires the turn fire-and-forget and
    speaks immediately, overlapping the turn animation -- but that turn
    animation itself still needs this same always-on drain to play out.)

    Playing clips into the renderer off-view is harmless and already the
    established pattern (the walk controller does exactly that): the instance
    keeps correct pose state, so the bridge is right the moment it is drawn
    again. Idle gestures stay in the bridge render block — those ARE purely
    visual. Idle when nothing is queued/active, so the always-on pump is free.

    Also drives _pump_character_queues() over the live bridge officers, BEFORE
    draining char_anim's own pending lists: CharacterClass.UpdateAnimationQueue()
    is what actually plays an AT_TURN record queued by CharacterAction and fires
    its on_complete. Without this, e.g. E1M1's Picard AT_WATCH_ME -> AT_TURN
    "Captain" -> AT_STOP_WATCHING_ME sequence stalls before AT_STOP_WATCHING_ME —
    the turn never plays and the camera stays locked on Picard forever."""
    if paused:
        return
    import App as _App
    _pump_character_queues(_live_bridge_characters())
    char_anim.update(dt, renderer=renderer, anim_mgr=_App.g_kAnimationManager)


def _pump_letterbox(renderer, animator, dt: float) -> float:
    """Drive the GL cutscene letterbox from TopWindow's cutscene state.

    The bars are a renderer pass, not CEF DOM, so the whole UI overlay draws on
    top of them by construction (they used to be a z-index:5 div that swallowed
    every HUD root without a z-index of its own — that is how E1M1's XO menu
    went invisible). Nothing else animates them now, so the ease lives in
    LetterboxAnimator and is ticked here.

    Unconditional — NOT view-gated. BC letterboxes bridge cutscenes as well as
    exterior ones. `dt` is _player_dt, which is 0 while the sim is frozen, so
    the bars hold still under the pause menu instead of sliding on wall-clock.

    Spec: docs/superpowers/specs/2026-07-13-letterbox-renderer-pass-design.md
    """
    from engine.appc.top_window import TopWindow_GetTopWindow
    covered = animator.update(dt, TopWindow_GetTopWindow().letterbox_snapshot())
    renderer.letterbox_set(covered)
    return covered


def _devtools_frozen(h) -> bool:
    """True while the CEF DevTools window (F12) is open.

    Editing the overlay's DOM/CSS in DevTools is useless if the world keeps
    running underneath — the UI state you are inspecting scrolls away and
    per-frame panel pushes overwrite your edits. So DevTools freezes the sim
    exactly like the pause menu, minus the menu itself (see
    _PauseMenuController.sim_frozen).

    Reads the live window state, not an F12 latch, so closing DevTools via its
    own close button also unfreezes. The AttributeError fallback is for fake
    hosts in tests: the real binary can't be missing this binding —
    renderer._REQUIRED_BINDINGS hard-fails at boot if it is.
    """
    if h is None:
        return False
    try:
        return bool(h.cef_devtools_open())
    except AttributeError:
        return False


class _PauseMenuController:
    """ESC-toggled pause-menu overlay.

    Edge-triggered on KEY_ESCAPE. Owns the single boolean that the host
    loop reads to decide whether to advance the simulation this tick —
    see the tick body in host_loop.run(). When open, the world keeps
    rendering (frozen) and the CEF overlay paints a placeholder; AI,
    physics, weapons, combat, ship/camera input, and audio tick all
    skip.

    Two distinct questions, deliberately separate properties:
      is_open    — is the MENU up? Drives menu visibility, cursor unlock,
                   pause-menu input routing, mouse forwarding to CEF.
      sim_frozen — must the WORLD hold still? is_open, OR an external freeze
                   (today: the DevTools window). The host loop gates the
                   simulation on this one, so DevTools can stop the world
                   without raising a menu over the UI being inspected.
    """

    def __init__(self):
        self._open = False
        self._quit_requested = False
        self._external_freeze = False

    @property
    def is_open(self) -> bool: return self._open

    @property
    def sim_frozen(self) -> bool:
        return self._open or self._external_freeze

    def set_external_freeze(self, frozen: bool) -> None:
        """Freeze the sim without opening the menu. Host loop calls this once
        per frame from _devtools_frozen()."""
        self._external_freeze = bool(frozen)

    @property
    def quit_requested(self) -> bool: return self._quit_requested

    def toggle(self) -> None:
        self._open = not self._open

    def close(self) -> None:
        self._open = False

    def request_quit(self) -> None:
        """Pause-menu handler for 'Exit Program'. Sets a flag the host
        loop checks once per tick to break out of the main loop and
        fall through into the existing GL/CEF teardown."""
        self._quit_requested = True

    def apply(self, h) -> None:
        """Poll escape-pressed and toggle on edge."""
        if h.key_pressed(h.keys.KEY_ESCAPE):
            self.toggle()


def _apply_view_mode_side_effects(view_mode: "_ViewModeController", h) -> None:
    """Mirror the view-mode flag into renderer-side state (cursor lock,
    engine-rumble mute, bridge ambient). Idempotent — only fires when the mode
    has changed since the last call. The bridge render PASS is driven
    separately by _apply_bridge_pass_state (it also folds in the cutscene
    override). `h` is the bindings module (or fake) exposing set_cursor_locked.
    """
    target = view_mode.is_bridge
    last = getattr(view_mode, "_last_synced_is_bridge", None)
    if last == target:
        return
    h.set_cursor_locked(target)
    # Engine rumble is direct radiation from each ship — silenced when
    # the player is inside the bridge.
    _rumble_set_muted(target)
    # Bridge ambient hum (AmbBridge): start when entering, stop when
    # leaving. Mirrors LoadBridge.py:213-217's play-at-load behaviour
    # but gated on view mode so it only sounds when the player is
    # actually on the bridge.
    _bridge_ambient_set(target)
    # View-mode change — drop any leftover camera-shake energy so
    # the new view doesn't inherit a rumble from the old one.
    camera_shake.reset()
    hit_feedback.reset_audio_throttle()
    if not target:
        # SP4: leaving the bridge drops any tooltip owner, so the crew tooltip
        # box (whose owner-selection tick only runs in bridge view) doesn't stay
        # stuck over the tactical HUD showing stale status. Edge-triggered like
        # the rest of this function.
        from engine.appc.characters import DropCharacterToolTips
        DropCharacterToolTips()
    view_mode._last_synced_is_bridge = target


def _apply_bridge_pass_state(effective_bridge, h, latch_owner):
    """Drive bridge_pass_set_enabled from the EFFECTIVE bridge-render state
    (view_mode.is_bridge AND no in-space cutscene camera owns the frame).
    Idempotent/latched on latch_owner._last_synced_bridge_pass.

    Split out of _apply_view_mode_side_effects so the bridge render PASS can
    turn off for an in-space cutscene while cursor lock / engine-rumble mute /
    bridge ambient stay keyed on the raw bridge flag — the player is still on
    the bridge in state; only what they SEE changes."""
    if h is None:
        return
    last = getattr(latch_owner, "_last_synced_bridge_pass", None)
    if last == effective_bridge:
        return
    h.bridge_pass_set_enabled(effective_bridge)
    latch_owner._last_synced_bridge_pass = effective_bridge


class _NullPicker:
    """Stand-in used when dev_mode is disabled (no MissionPicker
    constructed). Always reports closed so the pause-menu side-effects
    predicate degrades to its original behaviour."""
    def is_open(self) -> bool:
        return False


_NULL_PICKER = _NullPicker()


def _developer_family_entry():
    """The synthetic "Developer" mission-picker family: in-repo preview
    missions that aren't stock scripts. Split out of _get_mission_registry
    so tests can assert a mission is registered without booting main()."""
    from engine.missions import FamilyEntry, EpisodeEntry, MissionEntry
    return FamilyEntry(
        dir_name="Developer", display_name="Developer",
        episodes=[EpisodeEntry(
            dir_name=".", display_name="Developer",
            missions=[MissionEntry(
                module_name="engine.dev_missions.damage_preview",
                dir_name="Damage Preview",
                display_name="Damage Preview",
            ), MissionEntry(
                module_name="engine.dev_missions.combat_stress",
                dir_name="Combat Stress",
                display_name="Combat Stress",
            ), MissionEntry(
                module_name="engine.dev_missions.collision_sim",
                dir_name="Collision Sim",
                display_name="Collision Sim",
            ), MissionEntry(
                module_name="engine.dev_missions.system_preview",
                dir_name="System Preview",
                display_name="System Preview",
            ), MissionEntry(
                module_name="engine.dev_missions.far_tier_field",
                dir_name="Far Tier Field",
                display_name="Far Tier: Beol 4 field",
            ), MissionEntry(
                module_name="engine.dev_missions.far_tier_belt",
                dir_name="Far Tier Belt",
                display_name="Far Tier: Vesuvi belt",
            ), MissionEntry(
                module_name="engine.dev_missions.rock_fields_inside",
                dir_name="Rock Fields Inside",
                display_name="Rock Fields: inside Beol 4",
            ), MissionEntry(
                module_name="engine.dev_missions.felix_destroy",
                dir_name="Felix Destroy",
                display_name="Felix: Destroy (B2 baseline)",
            ), MissionEntry(
                module_name="engine.dev_missions.vesuvi_dust_cloud",
                dir_name="Vesuvi Dust Cloud",
                display_name="Vesuvi Dust Cloud (B3 baseline)",
            )],
        )],
    )


def _register_ai_inspector(registry):
    """Register the dev-only AI Inspector panel + its pause-menu row.

    Mirrors the inline DeveloperOptionsPanel / ShipPropertyViewerPanel
    registration: the panel is only constructed under the developer flag, so
    production never builds it and the render path stays byte-identical. When
    dev mode is off this is a no-op that returns the shared _NULL_PICKER stub
    (is_open() -> False) so the modal-blocker list degrades cleanly.

    Returns the panel (real AIInspectorPanel under --developer, else
    _NULL_PICKER) so the caller can add it to _modal_blockers for ESC routing.
    """
    if not dev_mode.is_enabled():
        return _NULL_PICKER
    from engine.ui.ai_inspector_panel import AIInspectorPanel
    panel = AIInspectorPanel()
    registry.register(panel)
    dev_mode.register_dev_pause_menu_entry("AI Inspector…", panel.open)
    return panel


def _register_bridge_emitters(registry, bridge_camera, controller, view_mode,
                              runtime=None, alert_provider=None):
    """Developer-only Bridge Editor (docs/superpowers/specs/2026-10-08-bridge-emitters-spike-design.md §4): a pause-menu row and a panel that joins
    the modal blockers. Returns _NULL_PICKER without --developer.

    `runtime` is the production BridgeRuntime (engine.bridge_editor.runtime) --
    the panel re-pushes the live document through it after every edit
    (material edit/clear, light add/remove/place/aim/field, undo, revert),
    so the result is visible the same frame the bridge still draws while the
    editor is paused."""
    if not dev_mode.is_enabled():
        return _NULL_PICKER
    from engine.ui.bridge_emitters_panel import BridgeEmittersPanel
    panel = BridgeEmittersPanel(
        pose_provider=bridge_camera.compute_camera,
        instance_provider=lambda: controller.bridge_instance,
        in_bridge_provider=lambda: bool(view_mode.is_bridge),
        runtime=runtime, alert_provider=alert_provider)
    registry.register(panel)
    dev_mode.register_dev_pause_menu_entry("Bridge Editor…", panel.open)
    return panel


def _bridge_effective_alert(player_level, editor):
    """The alert level the bridge draws: the Bridge Editor's preview tab
    while it is open (spec 2026-10-08-bridge-emitters §12.2), else the
    player's. `editor` may be _NULL_PICKER (no preview methods)."""
    fn = getattr(editor, "preview_alert", None)
    preview = fn() if fn is not None else None
    return player_level if preview is None else preview


def _bridge_clock_dt(editor, player_dt, frame_dt):
    """The bridge clock's dt (§11.3, §12.2): the editor's preview clock while
    it is open, else the paused-aware player dt."""
    fn = getattr(editor, "preview_dt", None)
    return player_dt if fn is None else fn(player_dt, frame_dt)


def _bridge_texture_time(offset, game_time, editor, bridge_dt):
    """The clock bridge textures play on (flipbooks and Lottie panels): game
    time, plus every preview-clock step taken while the Bridge Editor was
    open. The editor freezes the sim, so game time alone would stop every
    panel the moment it opens; its preview clock (0 when paused) keeps them
    playing. `offset` is a one-element box that only grows, so closing the
    editor never steps the clock back. Never opened: exactly game time."""
    fn = getattr(editor, "preview_alert", None)
    if fn is not None and fn() is not None:
        offset[0] += bridge_dt
    return game_time + offset[0]


def _bridge_camera_pose(editor, bridge_camera, shake):
    """The bridge camera to draw: the editor's fly camera while it has one
    (unshaken -- you are aiming at shapes), else the captain camera shaken."""
    pose = getattr(editor, "camera_pose", lambda: None)()
    if pose is not None:
        return pose
    eye, target, up, fov = bridge_camera.compute_camera()
    eye, target, up = shake(eye, target, up)
    return eye, target, up, fov


def _any_blocker_open(blockers) -> bool:
    """True if any of the supplied panel-like objects (each exposing
    is_open()) is currently visible. Used to gate the pause-menu
    visibility — the menu must hide whenever a modal overlays it."""
    return any(b.is_open() for b in blockers)


def _apply_pause_menu_side_effects(pause: "_PauseMenuController",
                                   view_mode: "_ViewModeController",
                                   h,
                                   blockers) -> None:
    """Mirror the pause flag into renderer state: show/hide the CEF
    pause-menu div and unlock the cursor while paused so the player can
    interact with the overlay. Idempotent — only fires when the
    effective visibility has changed since the last call. `h` is the
    bindings module (or fake) exposing cef_execute_javascript and
    set_cursor_locked. `blockers` is an iterable of objects with an
    is_open() method (today: mission picker + developer options panel +
    ship property viewer + configuration panel); when any is open, the pause-menu must hide regardless of
    pause.is_open so the blocker isn't occluded.

    On close, the view-mode sync latch is invalidated so the next
    _apply_view_mode_side_effects call re-applies cursor lock from
    whatever view mode is current. (The bridge render pass is driven
    separately by _apply_bridge_pass_state, which self-heals every frame,
    so it needs no latch invalidation here.)
    """
    target = pause.is_open and not _any_blocker_open(blockers)
    last = getattr(pause, "_last_synced_is_open", None)
    if last == target:
        return
    display = "'flex'" if target else "'none'"
    h.cef_execute_javascript(
        "document.getElementById('pause-menu').style.display = " + display + ";"
    )
    if target:
        h.set_cursor_locked(False)
    else:
        view_mode._last_synced_is_bridge = None
    pause._last_synced_is_open = target


def _apply_crew_menu_side_effects(crew_menu_panel, view_mode, pause, h,
                                  quick_battle_setup_panel=None,
                                  star_map_panel=None) -> None:
    """Free the mouse cursor while a crew menu (F1-F5) is open on the
    bridge, then re-lock on close.

    On the bridge the cursor is held in mouse-look mode
    (set_cursor_locked(True)); a crew menu is a CEF overlay the player must
    click, so it needs a real cursor. Unlike the pause menu this does NOT
    freeze the simulation — stock BC keeps the world running under a crew
    menu — only the cursor lock (here) and the camera mouse-look (in the
    bridge render block) change.

    Idempotent and latched on crew_menu_panel._last_synced_cursor_free.
    Mirrors _apply_pause_menu_side_effects: on close it invalidates the
    view-mode latch so the next _apply_view_mode_side_effects call re-locks
    the cursor from the current view mode. Gated on `not pause.is_open` so
    the pause applier remains the sole cursor writer while paused (ESC
    closes an open crew menu before the pause menu can open, so the two
    don't normally coincide).
    """
    # The Set Course modal is a centred CEF overlay opened from the (bridge)
    # Helm crew menu; it needs a real cursor too. Clicking Set Course ->
    # Stellar Cartography does NOT clear the crew menu: crew_menu_panel
    # deliberately leaves _open_menu_id set (see the cartography branch in
    # crew_menu_panel.dispatch_event), and
    # has_open_menu() therefore stays True for as long as the modal is up.
    #
    # That retained menu state is load-bearing, not incidental: it is what
    # keeps _bridge_freelook_suppressed(crew_menu_open=...) True, so dragging
    # the star map does not also swing the bridge view.
    #
    # So the modal terms below are NOT cover for a menu that was cleared (the
    # old premise). They are what makes the cursor-free state independent of
    # the crew menu and of the view mode: each modal asserts its own need for
    # a cursor, and stays covered if the menu behind it ever does close, or if
    # a modal is opened from somewhere with no crew menu at all.
    # The Quick Battle Setup panel is the same kind of centred CEF modal and
    # also needs a real cursor while it is open.
    # The star map (opened from Set Course -> Stellar Cartography) is a
    # centred modal too, and is unusable without a cursor — it is dragged and
    # clicked, not just clicked.
    modal_open = (
        (quick_battle_setup_panel is not None
         and quick_battle_setup_panel.is_open())
        or (star_map_panel is not None and star_map_panel.is_open())
    )
    target = (((view_mode.is_bridge and crew_menu_panel.has_open_menu())
               or modal_open)
              and not pause.is_open)
    last = getattr(crew_menu_panel, "_last_synced_cursor_free", None)
    if last == target:
        return
    if target:
        h.set_cursor_locked(False)
    else:
        # Re-lock on close by letting the view-mode applier re-sync.
        view_mode._last_synced_is_bridge = None
    crew_menu_panel._last_synced_cursor_free = target


def _dispatch_modal_esc(blockers, crew_menu_panel, pause, h) -> None:
    """ESC routing across the modal stack, in priority order.

    The first open blocker (each a CEF panel exposing is_open() +
    handle_key_esc()) consumes ESC; otherwise the crew menu closes its
    open submenu; otherwise ESC falls through to the pause-menu toggle
    via pause.apply(h).

    key_pressed(KEY_ESCAPE) is read inside the taken branch only — never
    before pause.apply — so the ESC edge isn't consumed out from under
    the pause toggle. Mirrors the original elif ladder exactly: at most
    one key_pressed(KEY_ESCAPE) call per frame, and zero at this site
    when the fall-through to pause.apply runs.
    """
    for b in blockers:
        if b.is_open():
            if h.key_pressed(h.keys.KEY_ESCAPE):
                b.handle_key_esc()
            return
    if crew_menu_panel.has_open_menu():
        if h.key_pressed(h.keys.KEY_ESCAPE):
            crew_menu_panel.close_open_menu()
        return
    pause.apply(h)


def _dispatch_modal_pause_input(blockers, pause_menu, h) -> None:
    """Keyboard-input routing while the pause menu is open, in priority
    order.

    The first open blocker that owns keyboard input (exposes
    handle_input) consumes this frame's input. A blocker that is open
    but click-only (the mission picker — CEF events, no handle_input)
    blocks the pause menu without consuming input itself. When no
    blocker is open the pause menu navigates and re-emits its row
    payload. This reproduces the original ladder's
    ``elif not mission_picker.is_open()`` guard as "an open click-only
    blocker suppresses pause_menu.handle_input".
    """
    for b in blockers:
        if b.is_open():
            handler = getattr(b, "handle_input", None)
            if handler is not None:
                handler(h)
            return
    pause_menu.handle_input(h)
    _script = pause_menu.render_payload()
    if _script is not None:
        h.cef_execute_javascript(_script)


def _handle_controls_capture(panel, h) -> None:
    """Owns the keyboard while the Controls tab is capturing a key.

    Scans the bindable GLFW codes and forwards the first press as
    configuration/bind:<action>:<KEY>; Esc sends capture_cancel.  The panel's
    handle_input early-returns during capture, and the caller skips the modal
    ESC/close dispatch, so this is the sole consumer of the press.
    """
    action_id = getattr(panel, "capturing_action", None)
    if action_id is None or h is None:
        return
    keys = getattr(h, "keys", None)
    esc = getattr(keys, "KEY_ESCAPE", None) if keys is not None else None
    if esc is not None and h.key_pressed(esc):
        panel.dispatch_event("capture_cancel")
        return
    from engine.input_map import GLFW_KEYS
    for name, code in GLFW_KEYS.items():
        try:
            if h.key_pressed(code):
                panel.dispatch_event("bind:%s:%s" % (action_id, name))
                return
        except Exception:
            continue


def _forward_mouse_to_cef(h, send_mouse_move, view_w, view_h) -> tuple:
    """Scale the framebuffer-pixel cursor into CEF OSR view space, send
    it as a mouse-move, and return the (mx, my) view-space coords for
    any follow-up click forwarding.

    cursor_pos() returns FRAMEBUFFER (physical) pixels — see
    renderer/window.cc:173-182 — but the CEF OSR view was initialised in
    logical pixels (view_w x view_h, the dims passed to cef_initialize).
    On Retina the two spaces differ by the device-pixel ratio, so scale
    framebuffer → view-space here. mouse_move forwarding is
    unconditional because it doesn't touch the mouse-button edge state.
    Extracted so a future Retina fix touches one place (was copy-pasted
    in the paused + unpaused mouse-forwarding paths).
    """
    mx_fb, my_fb = h.cursor_pos()
    fb_w, fb_h = h.framebuffer_size()
    sx = (view_w / fb_w) if fb_w > 0 else 1.0
    sy = (view_h / fb_h) if fb_h > 0 else 1.0
    mx = int(mx_fb * sx)
    my = int(my_fb * sy)
    send_mouse_move(mx, my)
    return mx, my


def _compute_cef_resize(fb_w, fb_h, win_w, win_h,
                        cur_view_w, cur_view_h, cur_dsf):
    """Decide whether the windowless CEF browser must be resized to track
    the host window, and to what logical size + device-scale-factor.

    CEF lays out HTML/CSS in *logical* pixels (window points) and
    rasterises at logical x dsf device pixels. To keep the overlay 1:1
    with the framebuffer — no bilinear stretch, DPI-correct text — the
    logical view must equal the window size in **points** (NOT the
    framebuffer pixels, which would re-introduce the 2x stretch on
    Retina) and dsf must equal framebuffer/window.

    Returns (new_view_w, new_view_h, new_dsf) when a change is needed,
    else None. A zero-size window (minimised) is ignored.
    """
    if win_w <= 0 or win_h <= 0:
        return None
    new_dsf = (float(fb_w) / float(win_w)) if fb_w > 0 else cur_dsf
    unchanged = (
        win_w == cur_view_w
        and win_h == cur_view_h
        and abs(new_dsf - cur_dsf) < 1e-3
    )
    if unchanged:
        return None
    return (win_w, win_h, new_dsf)


class _BridgeCamera:
    """First-person bridge camera with mouse-look.

    The bridge interior is rendered as a standalone scene at world
    origin — its scene is independent of the space scene's world frame
    while the viewscreen-as-RTT path (deferred work item #26) is off.
    So the camera lives in bridge-local space, with no coupling to the
    player ship's world transform.

    Eye sits at the MissionLib-pinned DBridge captain's-chair offset
    (sdk/Build/scripts/MissionLib.py:1475-1483). Default forward is
    +Y (into bridge interior, toward the viewscreen); default up is
    +Z. Mouse motion accumulates yaw (around bridge-up = +Z) and pitch
    (around the local right axis). Yaw wraps freely; pitch clamps at
    ±85° to avoid pole flip.

    The MissionLib pose also specifies a rotation (axis-angle
    -1.55 rad around +Z). The Gamebryo-side default forward and what
    that rotation actually composes with isn't pinned down in this
    cleanroom yet, so we leave the initial pose at "forward = +Y" and
    let mouse-look + visual iteration discover the right default.
    """

    # PoC starting values; tuned by feel during visual verification.
    NEAR              = 1.0
    FAR               = 800.0
    FOV_Y_RAD         = _math.radians(45.0)   # tuned to the original bridge feel
    MOUSE_SENSITIVITY = 0.0015          # rad per pixel
    PITCH_LIMIT_RAD   = _math.radians(85)

    # Initial yaw flips the default +Y forward to -Y, which visually
    # corresponds to "looking into the bridge interior" with the
    # DBridge mesh as authored — the +Y direction lands the camera
    # facing the rear wall.
    INITIAL_YAW_RAD = _math.pi

    def __init__(self):
        self.yaw_rad   = self.INITIAL_YAW_RAD
        self.pitch_rad = 0.0
        # Zoom state now lives on the bridge "maincamera" ZoomCameraObjectClass
        # (hl._BRIDGE_ZOOM_CAM), driven by CharacterClass.MenuEventHandler. This
        # camera reads it each frame; it holds no zoom state of its own.
        # Cutscene animation override: when set, compute_camera returns this
        # (eye, target, up) verbatim and mouse-look is frozen. Driven by
        # BridgeCutsceneController.update (engine/bridge_cutscene.py).
        self._anim_pose = None
        # Persistent post-animation pose. A completed bridge camera clip latches
        # its final pose here (hold_anim_pose); compute_camera returns it while
        # the seated captain mode is popped off the maincamera stack, and drops
        # it when ResetBridgeCamera re-pushes that mode. See
        # docs/superpowers/specs/2026-07-25-bridge-camera-stand-persistence-design.md.
        self._held_pose = None
        # Bridge cutscene SHOT: the pose of a live PlacementMode on the bridge
        # set's active camera (PlacementWatch "bridge"), fed every frame by
        # host_loop._sync_bridge_mode_pose. Ranks below a walk-on camera clip
        # (_anim_pose) and above the held/captain view; never latched by
        # hold_anim_pose. Spec 2026-10-13-bridge-cutscene-camera-design.
        self._mode_pose = None

    def _eye_offset(self, horiz=None) -> tuple:
        """Captain's-chair eye for a horizontal facing. Base is the
        SDK GalaxyBridgeCaptain mode's BasePosition (= GetBaseCameraPosition,
        z=50), harvested at mission load into _BRIDGE_CAMERA_EYE.

        `horiz` is the bearing off bridge-forward, in [0, pi]; None derives it
        from the mouse-look yaw. compute_camera passes the bearing of the EASED
        AIM while a look-at zoom is running, because the mode is BC's *place by
        direction* — see the call site.

        Applies the SDK PlaceByDirection Movement as a gradual lift as the view
        turns away from forward: eye = base + Movement * frac, where frac
        smoothsteps over [StartMoveAngle, EndMoveAngle] by the horizontal angle
        of the look direction off bridge-forward (-Y), scaled by the feel knob
        _BRIDGE_CAMERA_MOVE_SCALE. Facing the viewscreen (angle 0) → no lift;
        turning toward the rear eases the eye up (+Z) and forward (-Y). Matches
        the original's gradual rise on turn. None movement → static base."""
        base = _BRIDGE_CAMERA_EYE
        move = _BRIDGE_CAMERA_MOVE
        if move is None:
            return base
        (mx, my, mz), start, end = move
        if horiz is None:
            # Horizontal angle from forward: forward (toward viewscreen) is
            # bridge-local -Y; our forward at yaw is (-sin yaw, cos yaw, 0), so
            # the deviation from facing-forward is |wrap_to_pi(yaw - pi)| in
            # [0, pi] (= 0 at yaw=pi facing the viewscreen, = pi at yaw=0
            # facing the rear).
            horiz = abs(self.yaw_rad % (2.0 * _math.pi) - _math.pi)
        if horiz <= start:
            band = 0.0
        elif end > start and horiz >= end:
            band = 1.0
        elif end > start:
            band = 0.5 - 0.5 * _math.cos(_math.pi * (horiz - start) / (end - start))
        else:
            band = 1.0 if horiz > start else 0.0
        frac = band * _BRIDGE_CAMERA_MOVE_SCALE
        return (base[0] + mx * frac, base[1] + my * frac, base[2] + mz * frac)

    @staticmethod
    def _horiz_off_forward(fwd) -> float:
        """Bearing of a look direction off bridge-forward (-Y), in [0, pi] — the
        same quantity _eye_offset derives from yaw, for an arbitrary direction.
        A straight up/down look has no bearing; read it as facing forward."""
        hx, hy = fwd[0], fwd[1]
        n = _math.sqrt(hx*hx + hy*hy)
        if n < 1e-9:
            return 0.0
        return _math.acos(max(-1.0, min(1.0, -hy / n)))

    def _ease_toward(self, eye, fwd, target_world, e):
        """Unit forward eased fraction `e` from `fwd` toward the direction
        eye -> target_world. None when either end is degenerate."""
        dx = target_world[0] - eye[0]
        dy = target_world[1] - eye[1]
        dz = target_world[2] - eye[2]
        dl = _math.sqrt(dx*dx + dy*dy + dz*dz)
        if dl <= 1e-6:
            return None
        bx = self._lerp(fwd[0], dx/dl, e)
        by = self._lerp(fwd[1], dy/dl, e)
        bz = self._lerp(fwd[2], dz/dl, e)
        bl = _math.sqrt(bx*bx + by*by + bz*bz)
        if bl <= 1e-6:
            return None
        return (bx/bl, by/bl, bz/bl)

    @staticmethod
    def _smoothstep(t: float) -> float:
        return t * t * (3.0 - 2.0 * t)

    @staticmethod
    def _lerp(a: float, b: float, t: float) -> float:
        return a + (b - a) * t

    @staticmethod
    def _zoom_cam():
        return _BRIDGE_ZOOM_CAM

    def _zoom_state(self):
        """(_zoom_t, active_factor, look_at) from the maincamera, or the neutral
        captain view when there is no camera / no zoom."""
        cam = self._zoom_cam()
        if cam is None:
            return 0.0, _BRIDGE_ZOOM_MAX, None
        return cam.zoom_progress(), cam.active_factor, cam.look_at

    def set_anim_pose(self, eye, target, up) -> None:
        """Override the camera with a cutscene-sampled pose (bridge-local)."""
        self._anim_pose = (tuple(eye), tuple(target), tuple(up))

    def clear_anim_pose(self) -> None:
        self._anim_pose = None

    def set_mode_pose(self, eye, target, up) -> None:
        """Override the camera with a bridge cutscene shot (bridge-local)."""
        self._mode_pose = (tuple(eye), tuple(target), tuple(up))

    def clear_mode_pose(self) -> None:
        self._mode_pose = None

    def reset_cutscene_pose(self) -> None:
        """Drop any active/held cutscene pose. Called on mission swap so a stand
        (or other held camera pose) from the prior mission cannot leak into the
        next bridge (which may push no seated mode of its own)."""
        self._anim_pose = None
        self._held_pose = None
        self._mode_pose = None

    def hold_anim_pose(self) -> None:
        """Latch the current (final) cutscene pose as the persistent held pose
        and end the active override. Called by BridgeCutsceneController when a
        bridge camera clip completes: the pose survives (via compute_camera)
        until the SDK re-pushes the seated captain mode (ResetBridgeCamera)."""
        self._held_pose = self._anim_pose
        self._anim_pose = None

    def _seated_mode_active(self) -> bool:
        """True when the live maincamera's top-of-stack mode is the seated
        captain mode (a PlaceByDirectionMode). BC pops it (PopCameraMode) before
        a stand and re-pushes it (ResetBridgeCamera) to re-seat; while it is
        absent, a completed camera animation's held pose governs the view."""
        cam = self._zoom_cam()
        get = getattr(cam, "GetCurrentCameraMode", None)
        if not callable(get):
            return False
        from engine.appc.camera_modes import PlaceByDirectionMode
        return isinstance(get(), PlaceByDirectionMode)

    def apply(self, mouse_dx: float, mouse_dy: float) -> None:
        """Accumulate mouse delta into yaw/pitch with sign conventions:
        right-mouse (+dx) → look-right (-yaw); up-mouse (-dy in screen
        coords) → look-up (+pitch). Pitch clamps; yaw wraps freely."""
        if self._anim_pose is not None or self._mode_pose is not None:
            return
        # A held cutscene pose (seated mode popped) is a static transform: freeze
        # mouse-look so accumulated yaw/pitch cannot snap the view when the held
        # pose is later dropped and the seated eye returns.
        if self._held_pose is not None and not self._seated_mode_active():
            return
        # Mouse-look is frozen while a zoom is in progress — the camera is framing
        # the officer/viewscreen; it resumes only at the full captain view.
        cam = self._zoom_cam()
        if cam is not None and (cam.zoom_progress() > 0.0 or cam.IsZoomed()):
            return
        self.yaw_rad   -= mouse_dx * self.MOUSE_SENSITIVITY
        self.pitch_rad -= mouse_dy * self.MOUSE_SENSITIVITY
        if self.pitch_rad >  self.PITCH_LIMIT_RAD: self.pitch_rad =  self.PITCH_LIMIT_RAD
        if self.pitch_rad < -self.PITCH_LIMIT_RAD: self.pitch_rad = -self.PITCH_LIMIT_RAD

    def compute_camera(self) -> tuple:
        """Return (eye, target, up, fov_y_rad). Captain view is mouse-look at
        the SDK eye (which lifts gradually as the view turns off-forward, see
        _eye_offset) + base FOV. When an officer is selected the look direction
        eases toward that officer's world position and the FOV narrows toward
        FOV_Y_RAD * min_zoom, both over the SDK zoom time."""
        if self._anim_pose is not None:
            eye, target, up = self._anim_pose
            return eye, target, up, self.FOV_Y_RAD * _BRIDGE_ZOOM_MAX
        if self._mode_pose is not None:
            eye, target, up = self._mode_pose
            return eye, target, up, self.FOV_Y_RAD * _BRIDGE_ZOOM_MAX
        held = None
        if self._held_pose is not None:
            if self._seated_mode_active():
                self._held_pose = None          # seated mode restored: drop the latch
            else:
                held = self._held_pose

        if held is not None:
            # Held (e.g. captain "stand up") pose: the EYE is anchored at the
            # clip's final position, but the look direction stays live through
            # the watch/zoom block below so AT_WATCH_ME can still turn the camera
            # to follow a character (Picard/Saffi walking on). The held target/up
            # are the RESTING look the zoom eases back to when nothing is watched
            # (mouse-look is frozen while held — see apply()).
            eye = held[0]
            ht, hu = held[1], held[2]
            fx, fy, fz = ht[0] - eye[0], ht[1] - eye[1], ht[2] - eye[2]
            fl = _math.sqrt(fx*fx + fy*fy + fz*fz)
            local_fwd = (fx/fl, fy/fl, fz/fl) if fl > 1e-6 else (0.0, 1.0, 0.0)
            local_up = hu
        else:
            local_fwd = (0.0, 1.0, 0.0)   # bridge-local +Y
            local_up  = (0.0, 0.0, 1.0)   # bridge-local +Z

            local_fwd = _rot_around(local_fwd, (0.0, 0.0, 1.0), self.yaw_rad)
            right = (
                local_fwd[1]*local_up[2] - local_fwd[2]*local_up[1],
                local_fwd[2]*local_up[0] - local_fwd[0]*local_up[2],
                local_fwd[0]*local_up[1] - local_fwd[1]*local_up[0],
            )
            rlen = _math.sqrt(right[0]**2 + right[1]**2 + right[2]**2)
            if rlen > 1e-6:
                right = (right[0]/rlen, right[1]/rlen, right[2]/rlen)
                local_fwd = _rot_around(local_fwd, right, self.pitch_rad)
                local_up  = _rot_around(local_up,  right, self.pitch_rad)

            eye = self._eye_offset()
        fov = self.FOV_Y_RAD * _BRIDGE_ZOOM_MAX

        zoom_t, factor, target_world = self._zoom_state()
        if zoom_t > 0.0 and target_world is not None:
            e = self._smoothstep(zoom_t)
            aimed = self._ease_toward(eye, local_fwd, target_world, e)
            if aimed is not None and held is None:
                # BC's captain mode is PLACE BY DIRECTION: the eye is a function
                # of where the camera looks, whatever turned it. An officer
                # engagement (crew menu, AT_WATCH_ME, every E1M1 crew intro)
                # turns the camera through this look-at WITHOUT touching
                # yaw_rad — mouse-look is frozen for the whole cutscene — so
                # placing from yaw alone left the eye seated through the entire
                # automatic turn and the aft science/engineering shot looked
                # into the raised platform and the arch. Re-place from the eased
                # aim, then re-derive the aim from the moved eye so the officer
                # stays centred (the eye travels up to 15 units). One iteration:
                # the movement band is saturated at the aft stations, so this is
                # already the fixed point. Skipped under a held stand-up pose,
                # which owns its (already elevated) eye outright.
                eye = self._eye_offset(self._horiz_off_forward(aimed))
                aimed = self._ease_toward(eye, local_fwd, target_world, e)
            if aimed is not None:
                local_fwd = aimed
                # Re-derive a roll-free up for the eased forward. Easing only
                # the forward leaves local_up frozen at its pre-zoom (yawed/
                # pitched) orientation, so it no longer lies in the new
                # forward's vertical plane and the camera rolls. Rebuilding up
                # from forward against bridge-up (+Z) keeps the horizon level
                # throughout the zoom and at the station, matching free-look.
                zr = (
                    local_fwd[1]*1.0 - local_fwd[2]*0.0,
                    local_fwd[2]*0.0 - local_fwd[0]*1.0,
                    local_fwd[0]*0.0 - local_fwd[1]*0.0,
                )
                zrl = _math.sqrt(zr[0]**2 + zr[1]**2 + zr[2]**2)
                if zrl > 1e-6:
                    zr = (zr[0]/zrl, zr[1]/zrl, zr[2]/zrl)
                    local_up = (
                        zr[1]*local_fwd[2] - zr[2]*local_fwd[1],
                        zr[2]*local_fwd[0] - zr[0]*local_fwd[2],
                        zr[0]*local_fwd[1] - zr[1]*local_fwd[0],
                    )
            fov = self.FOV_Y_RAD * self._lerp(_BRIDGE_ZOOM_MAX, factor, e)
        elif zoom_t > 0.0:
            # Viewscreen-forward zoom (look_at is None): ease the aim toward the
            # captain's BASE forward (recentre on the screen, BC LookForward) and
            # narrow FOV. Base forward = local +Y rotated by INITIAL_YAW, pitched
            # down by _VIEWSCREEN_LOOK_PITCH.
            e = self._smoothstep(zoom_t)
            bf = _rot_around((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), self.INITIAL_YAW_RAD)
            if _VIEWSCREEN_LOOK_PITCH:
                _bright = _rot_around(bf, (0.0, 0.0, 1.0), -_math.pi / 2)
                bf = _rot_around(bf, _bright, _VIEWSCREEN_LOOK_PITCH)
            bx = self._lerp(local_fwd[0], bf[0], e)
            by = self._lerp(local_fwd[1], bf[1], e)
            bz = self._lerp(local_fwd[2], bf[2], e)
            bl = _math.sqrt(bx*bx + by*by + bz*bz)
            if bl > 1e-6:
                local_fwd = (bx/bl, by/bl, bz/bl)
                zr = (local_fwd[1], -local_fwd[0], 0.0)
                zrl = _math.sqrt(zr[0]**2 + zr[1]**2 + zr[2]**2)
                if zrl > 1e-6:
                    zr = (zr[0]/zrl, zr[1]/zrl, zr[2]/zrl)
                    local_up = (
                        zr[1]*local_fwd[2] - zr[2]*local_fwd[1],
                        zr[2]*local_fwd[0] - zr[0]*local_fwd[2],
                        zr[0]*local_fwd[1] - zr[1]*local_fwd[0],
                    )
            fov = self.FOV_Y_RAD * self._lerp(_BRIDGE_ZOOM_MAX, factor, e)

        target = (eye[0] + local_fwd[0], eye[1] + local_fwd[1], eye[2] + local_fwd[2])
        return eye, target, local_up, fov


def _rot_around(v, axis_xyz, angle_rad):
    """Rotate v=(x,y,z) around the given unit axis using Rodrigues' formula."""
    ax, ay, az = axis_xyz
    ca = _math.cos(angle_rad)
    sa = _math.sin(angle_rad)
    vx, vy, vz = v
    dot = vx*ax + vy*ay + vz*az
    cross = (ay*vz - az*vy, az*vx - ax*vz, ax*vy - ay*vx)
    return (
        vx*ca + cross[0]*sa + ax*dot*(1.0 - ca),
        vy*ca + cross[1]*sa + ay*dot*(1.0 - ca),
        vz*ca + cross[2]*sa + az*dot*(1.0 - ca),
    )


def _active_zoom_officer(crew_menu_panel, r):
    """(world-centre, officer) of the officer whose crew menu is open, or
    (None, None). Resolves the open menu's label -> bridge CharacterClass (via
    crew_menu_hotkeys.resolve_character) -> its step-4 render instance ->
    get_instance_head_center. Any missing hop -> (None, None) (captain view,
    no zoom).

    Uses the posed HEAD centre, NOT get_instance_bounds: officers sit at an
    identity instance transform with their station offset baked into the bone
    palette, so the static-AABB bounds collapse every officer to ~the model
    origin (which made all crew zoom to the same low spot far off the captain's
    forward); the body centre reads too low, so the look-at targets the head."""
    if crew_menu_panel is None:
        return None, None
    label = crew_menu_panel.open_menu_label()
    if not label:
        return None, None
    off = crew_menu_hotkeys.resolve_character(label)
    if off is None:
        return None, None
    iid = getattr(off, "_render_instance", None)
    if iid is None:
        return None, None
    center = r.get_instance_head_center(iid)
    if not center:
        return None, None
    return (center[0], center[1], center[2]), off


def _pick_bridge_engagement(*, watch_world, watch_holds, watch_char,
                            menu_world, menu_char, menu_zoom, hail):
    """Choose the single bridge-camera engagement for this frame.

    Precedence, highest first:
      1. AT_WATCH_ME  — an active character follow. BC releases it with
         AT_STOP_WATCHING_ME before raising a menu, so it wins outright.
      2. an open crew menu — the station the scene is pointing at.
      3. AT_LOOK_AT_ME[_NOW] — the resting aim, which BC never releases and
         always expects the next beat to supersede. Ranking it above (2) is
         what held E1M1's camera on Picard's face through every crew intro
         instead of framing engineering/science.
      4. a viewscreen hail (look_at None = viewscreen-forward).

    Returns (engaged, look_at, zoom_factor, character); look_at None with
    engaged True means "aim at the viewscreen"."""
    if watch_world is not None and watch_holds:
        return True, watch_world, _BRIDGE_ZOOM_MIN, watch_char
    if menu_world is not None:
        return True, menu_world, menu_zoom, menu_char
    if watch_world is not None:
        return True, watch_world, _BRIDGE_ZOOM_MIN, watch_char
    if hail is not None:
        hail_char, hail_zoom = hail
        return True, None, hail_zoom, hail_char
    return False, None, _BRIDGE_ZOOM_MIN, None


def _officer_zoom_factor(officer):
    """officer.GetPositionZoom(officer.GetLocation()) -> per-station FOV
    factor (SP4), or POSITION_ZOOM_SENTINEL when the station has no authored
    zoom (or officer is None, or the lookup raises)."""
    from engine.appc.character_position_zoom import POSITION_ZOOM_SENTINEL
    if officer is None:
        return POSITION_ZOOM_SENTINEL
    try:
        loc = officer.GetLocation()
        return officer.GetPositionZoom(loc)
    except Exception:
        return POSITION_ZOOM_SENTINEL


# SP4: throttle state for the per-bridge-frame UpdateToolTip dispatch tick
# (tooltip_dispatch.run_update_tooltip) — {"last": <game time of last call>}.
_tooltip_dispatch_state = {"last": -1e9}


# SDK modules imported at boot so their first import (lift + AST transforms
# + compile, once per process, engine/sdk_code_cache.py is in-memory) does
# not land mid-combat.
#   Effects: only five SDK missions import it themselves, so the first death
#   cascade blast or hull-hit smoke paid 15.8 ms of a dying Sovereign's
#   death frame in Debug (perf-register P-4). Its body is `import App` and
#   three constants.
#   The stock combat AI scripts (SIG-243): BuilderAI activation imports the
#   compounds' parts, PlainAI scripts and Conditions on first use, which
#   showed as 118 ms and 59 ms spikes mid-battle. Listed in dependency order
#   (Preprocessors, BaseAI, PlainAI, Conditions, Parts, Compounds).
# EXCLUDED, by rule: any module whose import allocates an event type
# (UtopiaModule_GetNextEventType), directly or through a module-level
# import: AI.PlainAI.Warp, Conditions.ConditionPulseReady, and the scripts
# importing Warp at module level (AI.PlainAI.FollowThroughWarp,
# AI.Compound.FollowThroughWarp, AI.Compound.Parts.WarpBeforeDeath).
# Since the event-type counter is never reset at mission start, this
# exclusion is no longer needed for safety (a number taken at boot is never
# issued again); it is kept until a separate follow-up lifts it.
# tests/unit/test_ai_script_prewarm.py pins the rule. The exclusion covers the
# STOCK files only, so a name a mod overrides (or Dauntless claims) is not
# prewarmed: the loader's own resolution must land on the stock file. It then
# imports lazily, as before, as do campaign-only compounds.
_PREWARM_SDK_MODULES = (
    "Effects",
    "AI.Preprocessors",
    "AI.PlainAI.BaseAI",
    "AI.PlainAI.CircleObject",
    "AI.PlainAI.EvadeTorps",
    "AI.PlainAI.Flee",
    "AI.PlainAI.FollowObject",
    "AI.PlainAI.Intercept",
    "AI.PlainAI.IntelligentCircleObject",
    "AI.PlainAI.ManeuverLoop",
    "AI.PlainAI.PhaserSweep",
    "AI.PlainAI.StarbaseAttack",
    "AI.PlainAI.StationaryAttack",
    "AI.PlainAI.Stay",
    "AI.PlainAI.TorpedoRun",
    "AI.PlainAI.TurnToOrientation",
    "Conditions.ConditionAnyInSameSet",
    "Conditions.ConditionCriticalSystemBelow",
    "Conditions.ConditionExists",
    "Conditions.ConditionFacingToward",
    "Conditions.ConditionFlagSet",
    "Conditions.ConditionInPhaserFiringArc",
    "Conditions.ConditionInRange",
    "Conditions.ConditionInSet",
    "Conditions.ConditionIncomingTorps",
    "Conditions.ConditionPowerBelow",
    "Conditions.ConditionSingleShieldBelow",
    "Conditions.ConditionSystemBelow",
    "Conditions.ConditionSystemDisabled",
    "Conditions.ConditionTimer",
    "Conditions.ConditionTorpsReady",
    "Conditions.ConditionUsingWeapon",
    "Conditions.ConditionWarpingToMission",
    "Conditions.ConditionWarpingToSet",
    "AI.Compound.Parts.EvadeTorps",
    "AI.Compound.Parts.ICOMove",
    "AI.Compound.Parts.NoSensorsEvasive",
    "AI.Compound.Parts.SweepPhasers",
    "AI.Compound.FedAttack",
    "AI.Compound.NonFedAttack",
    "AI.Compound.CloakAttack",
    "AI.Compound.CloakAttackWrapper",
    "AI.Compound.BasicAttack",
    "AI.Compound.StarbaseAttack",
)


def _prewarm_sdk_modules() -> None:
    """Import _PREWARM_SDK_MODULES at boot, after _setup_sdk. Best effort:
    a module that fails here still imports on first use, as before."""
    import importlib
    import importlib.util
    from engine import stock_scripts
    for name in _PREWARM_SDK_MODULES:
        try:
            spec = importlib.util.find_spec(name)
            if spec is None or not spec.origin or not stock_scripts.owns(
                    spec.origin):
                continue    # a mod override: its imports stay lazy
            importlib.import_module(name)
        except Exception as _e:  # noqa: BLE001 - never block boot
            dev_mode.log_swallowed("prewarm SDK module %s" % name, _e)


def _setup_sdk() -> None:
    """Install SDK finder + AST transforms so SDK script imports work.

    setup_sdk() also makes the native combat mirror live (Stage 7a), so the
    boot runs Foundation plugins, the prewarm and the first mission load
    configured; GameLoop's later configure() is a no-op."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from tools import mission_harness
    mission_harness.setup_sdk()


def reset_sdk_globals() -> None:
    """Clear the SDK globals that a mission populates.

    Called once at start-of-mission and again on every in-process swap.
    Keep this list in lockstep with what the SDK actually mutates.

    After clearing the broadcast handlers the engine's own keyboard-dispatch
    handler is immediately re-registered so that the input pipeline stays
    functional across mission swaps.  _next_event_type_id is NOT reset: SDK
    modules stay imported across a swap, so a number one took at import must
    never be issued again (the allocator skips Dauntless's fixed ints).
    """
    import App
    from engine.appc.placement import _waypoint_registry
    from engine.appc.input import register_input_handlers
    from engine.appc import top_window

    App.g_kTimerManager._time = 0.0
    App.g_kRealtimeTimerManager._time = 0.0
    _reset_timers()
    # The timers just dropped include any mid-tunnel warp's, so its
    # WarpSequence never reaches Completed/Abort: end its preload here, or
    # the old mission's loads keep stepping into the new one.
    from engine import warp_preload as _warp_preload
    from engine.appc import warp as _warp
    _warp_preload.end()
    _warp.reset_preload_state()
    # Drop the object→render-instance mirror; the instances themselves are
    # torn down with the set, and the next mission's realize loops repopulate.
    render_instances.reset()
    # Clear the event manager's handler tables so stale handlers from the
    # prior mission don't fire against the new mission's state. SDK
    # conditions register handlers on g_kEventManager during mission init.
    App.g_kEventManager.RemoveAllBroadcastHandlers()
    register_input_handlers(App.g_kEventManager)
    # Queued ET_SET_ALERT_LEVEL levels belong to the outgoing mission's ships
    # (the native tick queues, Stage 8d).
    _native_host.tickq_clear("alerts")
    # Reset the TopWindow shim so cutscene/fade/view/input flags don't
    # bleed across missions or in-process swaps. See
    # docs/superpowers/specs/2026-06-03-top-window-shim-design.md.
    top_window.reset_for_tests()
    # (The target menu needs no unhooking on swap: membership is derived
    # every frame from the player's containing set, so there is no
    # subscription that could dangle on a recreated set.)
    #
    # Drop the contact buckets, though. They key on the SetClass object, so a
    # stale bucket is never wrong — the incoming mission builds new sets and
    # gets fresh buckets. It is a leak: without this, every set and every ship
    # from every mission played this session stays referenced for the life of
    # the process.
    from engine.appc import contact_index
    contact_index.reset()
    _reset_session_scratch()
    # Drop the resolved projectile-module cache. It memoises import FAILURES
    # too (so an unimportable mod projectile is not retried every shot), and a
    # swap reloads the SDK tree — a failure cached against the old tree must
    # not decide the next mission's torpedoes.
    from engine.appc.weapon_subsystems import _reset_projectile_module_cache
    _reset_projectile_module_cache()
    # MissionLib's viewscreen flag + master sequence; before DeleteAllSets()
    # (see the helper).
    _reset_missionlib_state()
    # Re-apply the identifier-centric ShowPointerArrow/HidePointerArrows
    # override (engine/ui/ui_attention.py). MissionLib the module is never
    # reloaded/re-imported by a mission swap — it stays cached in
    # sys.modules and its globals persist (see the "MissionLib globals leak
    # across swaps" gotcha) — so this call is a no-op after the first, but it
    # lives right here, alongside the other MissionLib re-touches this
    # function already makes per load, so a future change to how MissionLib
    # is (re)acquired can't silently drop the override.
    try:
        from engine.ui import ui_attention
        ui_attention.install()
    except Exception as _e:
        dev_mode.log_swallowed("ui_attention.install on swap", _e)
    # Every set goes, and every object in it (SetManager.DeleteAllSets
    # releases them, as a campaign change's DeleteSet does).
    App.g_kSetManager.DeleteAllSets()
    _reset_system_loader_state()
    # A new mission starts at render origin zero, both halves: the first
    # frame may be frozen (no _apply_render_origin), and its camera is then
    # pushed relative to Python's origin -- native must agree.
    _frames.reset_render_origin()
    try:
        r.reset_render_origin()
    except Exception as _e:
        dev_mode.log_swallowed("reset_render_origin on swap", _e)
    _waypoint_registry.clear()
    App._reset_target_menu_singleton()
    # Reset the TacticalControlWindow singleton so a TCW built for the prior
    # mission doesn't carry its menu list into the next mission's
    # LoadBridge.Load() call. The SDK LoadBridge rebuilds its menus per Load,
    # so no LoadBridge-side reset is needed.
    try:
        from engine.appc.windows import TacticalControlWindow as _TCW
        _TCW._instance = None
        # Manual Aim: the noted camera belongs to the outgoing mission.
        manual_aim.reset()
        # Warp-button / sorted-region registry must not leak across missions.
        from engine.appc.tg_ui import st_widgets
        st_widgets._reset_module_state()
        # Re-arm the per-bridge ShipDisplay slots (player + target) —
        # ShipDisplay_Create raises on the 3rd call per bridge load.
        from engine.sdk_ui.widgets import ship_display
        ship_display._reset_for_bridge_teardown()
        # Re-point keyboard dispatch at the fresh singleton — the old
        # instance was just orphaned and still held the default destination.
        _fresh_tcw = _TCW.GetInstance()
        App.g_kKeyboardBinding.SetDefaultDestination(_fresh_tcw)
        # Re-register the tactical input handlers (fire / targeting / camera /
        # turn) on the fresh TCW. BC's native engine wires these when it
        # creates the tactical window; we recreate the window singleton on
        # every mission (re)load just above, so the handlers must be re-applied
        # here or every TCW-routed keyboard control silently dies after the
        # load — most visibly weapon fire (ET_INPUT_FIRE_PRIMARY -> FireWeapons).
        # That is exactly why firing worked in the boot QuickBattle but not in
        # any mission swapped in afterward; the direct host-loop pollers (ship
        # turn, camera, Shift+alert) kept working, which masked the gap. This is
        # now the SOLE registrar — _bootstrap_firing_pipeline no longer calls
        # Initialize — so handlers register exactly once per TCW (no double
        # dispatch).
        try:
            import TacticalInterfaceHandlers
            TacticalInterfaceHandlers.Initialize(_fresh_tcw)
        except Exception as _e_tih:
            dev_mode.log_swallowed(
                "TacticalInterfaceHandlers.Initialize after TCW reset", _e_tih)
        # Manual Aim's H toggle. BC's C++ binds it through
        # TacticalControlHandlers.Initialize, which we never call (its fire
        # trio would double-dispatch F/X/G on this same TCW). Own try/except:
        # this sits ahead of crew_menu_hotkeys.rewire() below, and a raise
        # here must not skip that call the way a raise inside the enclosing
        # try would.
        try:
            manual_aim.register_toggle_handler(_fresh_tcw)
        except Exception as _e:
            dev_mode.log_swallowed(
                "manual_aim.register_toggle_handler after TCW reset", _e)
        # ORDERING IS LOAD-BEARING: TacticalInterfaceHandlers.Initialize (just
        # above) registers the SDK's own BridgeHandlers.TalkTo* handlers on this
        # same TCW for the same ET_INPUT_TALK_TO_* events that
        # crew_menu_hotkeys.rewire() (just below) also registers _on_talk_to
        # for. Event dispatch is LIFO, so rewire() running SECOND puts our
        # handler on top, and _on_talk_to does not call CallNextHandler — that
        # is what stops the chain before the SDK handler runs. Swap this
        # ordering (or make _on_talk_to forward) and F1-F5 fire TWO MenuUp()s
        # per press: ours, then the SDK's bridge-character-menu path, doubling
        # the "Yes sir" acknowledgement.
        from engine.ui import crew_menu_hotkeys
        crew_menu_hotkeys.rewire()
    except Exception as _e:
        dev_mode.log_swallowed("crew_menu_hotkeys.rewire after TCW reset", _e)
    _reset_sensor_state()
    # Drop the named-action registry. g_kTGActionManager is a process-lifetime
    # singleton (App.py) and RegisterAction appends to a per-name LIST, so
    # without this every action ever registered is retained forever — and the
    # no-argument KillActions() form (E6M1.py:894, E6M2.py:1043, ...) would
    # Abort() a previous mission's actions, which is not inert (TGSequence.Abort
    # unregisters the object id, TGSoundAction.Abort stops audio). Clear only:
    # the LIST semantics are correct (E1M1 registers six sequences under
    # "CharacterIntros" and the skip must kill all six) — only the lifetime was
    # wrong, and pruning on registration would drop the not-yet-started
    # sequences this feature exists to kill.
    _reset_action_registry()
    # Re-apply the dev-only PlayedTutorial force after the clear. This function
    # runs once at start-of-mission and again on every swap, so it is the one
    # seam that covers every load path: _init_mission,
    # MissionController._drain_pending_swap and MissionController.load_quickbattle
    # all route through reset_sdk_globals(). (mission_change's carry-over
    # re-applies it too.)
    from engine import dev_tutorial_flag
    dev_tutorial_flag.apply_played_tutorial_flag()


# ── Shared resets ────────────────────────────────────────────────────────────
# Called by reset_sdk_globals (dev swap / boot: everything goes) and by
# engine.core.mission_change (a warp's carry-over change: the Game, the player,
# the bridge and the warp set stay -- spec §2's keep/reset table). One body
# each, so the two paths cannot drift.

def _reset_timers(keep=None) -> None:
    """Drop the game- and realtime-manager timers and the deferred-playing
    registry. `keep` (a set of object ids) spares every timer whose event is
    addressed to one of those objects -- TGTimer records no owner; its event's
    destination IS the owner (a TGSequence for its step delays, the action
    itself for a _complete_after deferral). None drops everything. Clocks are
    the caller's business."""
    import App
    for mgr in (App.g_kTimerManager, App.g_kRealtimeTimerManager):
        if keep is None:
            mgr._timers.clear()
            continue
        # The keys copied (no allocation while it walks), and a timer gone
        # before it is reached skipped: a timer cyclic GC deletes mid-walk
        # (SDK ConditionTimer.__del__ -> DeleteTimer) must not break the walk.
        # `_timers` is a read view of the manager's native table (Stage 8a):
        # a timer leaves it through DeleteTimer.
        timers = mgr._timers
        for obj_id in list(timers):
            timer = timers.get(obj_id)
            if timer is None:
                continue
            ev = timer.GetEvent()
            dest = ev.GetDestination() if ev is not None else None
            if dest is None or id(dest) not in keep:
                mgr.DeleteTimer(obj_id)
    # Deferred-completion timers just died with the managers above; drop the
    # matching skip-candidate registry so Backspace can't "skip" stale actions
    # from the prior mission.
    from engine.appc import actions as _appc_actions
    _appc_actions.reset_launched_sequences(keep)
    if keep is None:
        _appc_actions.reset_deferred_playing()
    else:
        for action in list(_appc_actions._deferred_playing):
            if id(action) not in keep:
                _appc_actions._deferred_playing.discard(action)
    _stop_orphaned_actions(keep)


def _stop_orphaned_actions(keep=None) -> None:
    """The actions still playing whose timers just died (all, or all but the
    ids in `keep`) can never complete: they read not-playing and leave the
    id registry, as a finished action does (TGAction.Completed). Left
    registered, a sequence playing at a swap -- an NPC's warp, a cutscene --
    kept its ship and everything else it holds alive for the session, after
    the swap had released them (Stage 4c fixes, final review). Nothing is
    posted: no completion event, no Abort (our design; the swap drops every
    handler and timer of the old mission the same way).

    The steps of a stopped sequence go with it, nested sequences included
    (the walk mission_change._survivor_ids makes): every action is
    registered when built, and one never reached -- an NPC warp's
    _WarpDepartAction -- holds its ship too."""
    from engine.appc import warp_state
    from engine.appc.actions import TGAction, TGSequence
    from engine.appc.warp import WarpSequence
    from engine.core import ids
    stack = [o for o in ids._registry.copy().values()
             if isinstance(o, TGAction) and o.__dict__.get("_playing") is True
             and (keep is None or id(o) not in keep)]
    seen = set()
    while stack:
        action = stack.pop()
        if (not isinstance(action, TGAction) or id(action) in seen
                or (keep is not None and id(action) in keep)):
            continue
        seen.add(id(action))
        action._playing = False
        obj_id = getattr(action, "_obj_id", None)
        if obj_id is not None and ids._registry.get(obj_id) is action:
            ids.unregister(obj_id)
        if isinstance(action, WarpSequence):
            # Its ship is no longer flying the flythrough: drop it from the
            # registry the host's animator sync would only clear once every
            # warp (the player's carried one included) had ended.
            ship = action.__dict__.get("_ship")  # owned-guard: WarpSequence's
            if ship is not None and warp_state.is_flythrough(ship):
                warp_state.end_flythrough(ship)
        if isinstance(action, TGSequence):
            for step in action._steps:
                stack.append(step.action)
                stack.append(step.dependency)


def _reset_action_registry(keep=None) -> None:
    """Drop g_kTGActionManager's named actions (all, or all but the actions
    whose id is in `keep`; a name left with none is dropped)."""
    import App
    _action_mgr = getattr(App, "g_kTGActionManager", None)
    registered = getattr(_action_mgr, "_registered", None)
    if not isinstance(registered, dict):
        return
    if keep is None:
        registered.clear()
        return
    for name, actions in list(registered.items()):
        kept = [a for a in actions if id(a) in keep]
        if kept:
            registered[name] = kept
        else:
            del registered[name]


def _reset_session_scratch() -> None:
    """The crew-speech channel, live ObjectGroups, the tooltip and hit-sound
    throttles and the presentation generator."""
    # Clear the global crew-speech channel so a line still "live" at swap
    # time can't suppress the next mission's first SpeakLine. The subtitle
    # crew slot itself is cleared transitively by reset_for_tests (it
    # rebuilds _SubtitleWindow).
    from engine.appc import crew_speech
    crew_speech.bus().reset()
    # ObjectGroup._live: clear for parity with the per-test reset
    # (tests/conftest.py). Game.GetPlayerGroup() returns None in this engine
    # (engine/core/game.py:~446) -- there is no persistent Game-level player
    # group surviving a swap to justify leaving a prior mission's groups
    # registered -- so a stale group with an SDK instance handler must not go
    # on hearing the next mission's set adds. Registration is self-healing:
    # ObjectGroup.SetEventFlag re-adds `self` to `_live`, so any group that
    # re-arms its flags after this reset (AddFleetCommandHandlers does, at
    # registration) is live again.
    from engine.appc.objects import ObjectGroup
    ObjectGroup._live.clear()
    # Reset the UpdateToolTip throttle and clear the tooltip owner. Without
    # this, _tooltip_dispatch_state["last"] keeps the PRIOR mission's game
    # time (which can be minutes) while the new mission's clock restarts at
    # 0.0 above -- run_update_tooltip's `now - last < period` throttle then
    # reads as deeply negative and stays "not yet due" for however long it
    # takes real game time to climb back past the old value, silently
    # freezing the Helm/XO tooltip rows for the whole stretch. Clearing the
    # owner too so a stale reference from the old mission's crew menu can't
    # be mistaken for the new mission's focused officer.
    _tooltip_dispatch_state["last"] = -1e9
    from engine.appc.characters import CharacterClass_SetCurrentToolTipOwner
    CharacterClass_SetCurrentToolTipOwner(None)
    # The hit-sound edge stamps: the same game-time hazard (they compare the
    # new clock against the old mission's stamps) and the recycled-id() one
    # (a new ship at a dead one's address inherits its stamp): either would
    # silence a new ship's first hits.
    hit_feedback.reset_audio_throttle()
    # The presentation generator starts every mission alike (ruling R3), so
    # a capture of a mission looks the same whatever ran before it.
    from engine.appc import presentation_rng
    presentation_rng.reset()


def _reset_missionlib_state() -> None:
    """MissionLib's viewscreen-in-use flag and master action sequence."""
    import App
    # Clear MissionLib's "viewscreen in use" flag. If a mission is swapped
    # away mid-briefing (while its bridge viewscreen shows a comm character),
    # g_bViewscreenOn is left at 1. On the next mission's load, the briefing's
    # ViewscreenOn() then sees the viewscreen as already in use and enters a
    # 2-second retry loop that never completes — the comm character (e.g. Liu
    # in E1M1) never speaks or renders. ResetViewscreen() clears the flag
    # (first thing it does) and re-enables the Hail/Contact menus; call it
    # before DeleteAllSets() so its CallWaiting() still sees the live bridge.
    # Best-effort, matching the surrounding reset discipline.
    try:
        import MissionLib
        MissionLib.ResetViewscreen()
        # Drop any master action sequence carried over from the previous
        # mission. QueueActionToPlay stores the master's id in
        # g_idMasterSequenceObj and appends every subsequent queued action onto
        # it; a stalled/leftover master from the prior mission would otherwise
        # swallow the next mission's queued cutscene/comm sequences. Completed
        # masters already invalidate their id (TGSequence.Completed), so this is
        # a belt-and-suspenders reset for a master left mid-play at swap time.
        MissionLib.g_idMasterSequenceObj = App.NULL_ID
    except Exception as _e:
        dev_mode.log_swallowed("MissionLib.ResetViewscreen on swap", _e)


def _reset_system_loader_state() -> None:
    """The loaded-star-system latch and the unmapped-body warnings."""
    try:
        from engine.systems import system_loader
        system_loader.reset()
    except Exception as _e:
        dev_mode.log_swallowed("system_loader.reset on swap", _e)
    # A home station destroyed in the old mission stands again in the new one.
    try:
        from engine.systems import home_stations
        home_stations.reset()
    except Exception as _e:
        dev_mode.log_swallowed("home_stations.reset on swap", _e)
    try:
        from engine.systems import shuttle_service
        shuttle_service.reset()
    except Exception as _e:
        dev_mode.log_swallowed("shuttle_service.reset on swap", _e)
    # Hostility (and the hit counts behind it) belongs to the old mission.
    try:
        from engine.systems import station_hostility
        station_hostility.reset()
    except Exception as _e:
        dev_mode.log_swallowed("station_hostility.reset on swap", _e)
    _mapped_body_warned.clear()


def _reset_sensor_state() -> None:
    """Nebula trackers, concealment latches, the contact manager."""
    global _radiation_driver, _system_nebula_pushed_for
    # Clear the nebula tracker so stale membership state from the prior set
    # (or mission) doesn't suppress enter-events in the next mission.
    if _nebula_tracker is not None:
        _nebula_tracker.reset()
    if _nebula_thunder is not None:
        _nebula_thunder.reset()
    if _hull_discharge is not None:
        _hull_discharge.reset()
    if _nebula_wake is not None:
        _nebula_wake.reset()
    if _radiation_driver is not None:
        _radiation_driver.reset()
    if _crew_hazard_prompts is not None:
        _crew_hazard_prompts.reset()
    # The native pass keeps its old far-field table across a mission swap --
    # mark our latch UNKNOWN (not None) so the next _push_system_nebula call
    # is forced to either clear it (unmapped/gate-closed) or rebuild it fresh
    # (mapped, even into the same system name as before the swap). A latch
    # already None means the pass holds nothing (never fed, or cleared), and
    # a swap does not change that: leave it, so a closed setting pushes nothing.
    if _system_nebula_pushed_for is not None:
        _system_nebula_pushed_for = _SYSTEM_NEBULA_UNKNOWN
    # Clear concealment lock-break latches so a new mission's ships don't
    # inherit stale id()-keyed latches from the prior mission.
    from engine.appc.sensor_detection import reset_concealment_state
    reset_concealment_state()
    # Clear the player-only contact manager's bands/pending identifications and
    # the unknown-contact label cache so a new mission's ships don't inherit
    # stale state from the prior mission.
    from engine.appc import sensor_contacts, sensor_occlusion, unknown_labels
    sensor_contacts.reset()
    unknown_labels.reset()
    # Occlusion's per-set pair/rock caches and its recorded tick time go with
    # every other sensor cache on a swap.
    sensor_occlusion.reset()
    # Re-apply the Science Scan Object unknown-label wrap. The SDK module may
    # be re-imported across a mission swap; install() is idempotent (checks
    # the _unknown_labelled flag before wrapping).
    from engine.appc import science_scan_labels
    science_scan_labels.install()
    # Mission re-identification guards (sensor continuity spec, Guards): the
    # Outpost first-identification latch must go stale together with E5M2's
    # own mission-state globals, which Initialize() resets on every (re)load.
    # install() here only re-applies the Helm half -- this runs BEFORE
    # _init_mission imports the mission module below, so E5M2 is not yet in
    # sys.modules on a FIRST load of it; _init_mission calls install() again
    # right after importing the mission module, which is what actually wraps
    # E5M2.ShipIdentified.
    from engine.appc import sensor_mission_guards
    sensor_mission_guards.install()
    sensor_mission_guards.reset()


def _episode_tgl_path(mission_module_name: str) -> Optional[str]:
    """Derive the episode-level TGL path from a mission module name, matching the
    string the episode's own SetDatabase uses. e.g.
    ``Maelstrom.Episode1.E1M2.E1M2`` -> ``data/TGL/Maelstrom/Episode 1/Episode1.tgl``
    (package ``Episode1`` -> display ``Episode 1``, keeping the file name
    ``Episode1.tgl``). Returns None for module names too short to carry a
    family+episode."""
    import re
    parts = mission_module_name.split(".")
    if len(parts) < 3:
        return None
    family, episode_pkg = parts[0], parts[1]
    display = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", episode_pkg)   # Episode1 -> Episode 1
    return "data/TGL/%s/%s/%s.tgl" % (family, display, episode_pkg)


def _campaign_tgl_path(mission_module_name: str) -> Optional[str]:
    """Derive the campaign-level TGL path from a mission module name, matching
    the string the campaign's own SetDatabase uses (Maelstrom.py:40 does
    ``pGame.SetDatabase("data/TGL/Maelstrom/Maelstrom.tgl")``). e.g.
    ``Maelstrom.Episode1.E1M2.E1M2`` -> ``data/TGL/Maelstrom/Maelstrom.tgl``.
    This DB holds cross-episode object display names (Haven, Facility, Moon).
    Returns None for module names too short to carry a family."""
    parts = mission_module_name.split(".")
    if len(parts) < 2:
        return None
    family = parts[0]
    return "data/TGL/%s/%s.tgl" % (family, family)


def _init_campaign_context(game, mission_module_name: str) -> None:
    """Set the campaign-level (game) TGL so object display names resolve.

    BC boots the campaign via Game.LoadEpisode, whose campaign module Initialize
    calls ``pGame.SetDatabase(<campaign tgl>)``. The dev picker skips that
    cascade, so the game DB is never set and object display names (Haven ->
    "Vesuvi 6 - Haven", Facility -> "Haven Facility") fall back to raw names.
    Mirrors _init_episode_context: derive + load the DB only, no campaign
    Initialize side effects. Best-effort."""
    path = _campaign_tgl_path(mission_module_name)
    if path is None:
        return
    try:
        import App
        db = App.g_kLocalizationManager.Load(path)
        if db is not None:
            game.SetDatabase(db)
    except Exception as e:
        dev_mode.log_swallowed("campaign DB init", e)


def _init_episode_context(episode, mission_module_name: str) -> None:
    """Set the episode-level TGL so goals resolve to localized text.

    BC boots an episode via Game.LoadEpisode -> Episode.Initialize, which calls
    ``pEpisode.SetDatabase(<episode tgl>)`` before loading the default mission.
    The dev picker loads a specific mission directly and skips that cascade, so
    the episode DB is never set and goals fall back to raw string ids
    (``E1DestroyDebrisGoal`` instead of ``Clear Debris``). We restore just the DB
    by deriving its path (see _episode_tgl_path) and loading it — no episode
    Initialize, so none of its side effects (sound, event-handler,
    real-bridge-module imports) leak into the process; its music alone is
    set up, by _init_campaign_music. Best-effort: a missing or
    unreadable TGL leaves goals labelled by raw id and never blocks the load."""
    path = _episode_tgl_path(mission_module_name)
    if path is None:
        return
    try:
        import App
        db = App.g_kLocalizationManager.Load(path)
        if db is not None:
            episode.SetDatabase(db)
    except Exception as e:
        dev_mode.log_swallowed("episode DB init", e)


def _init_campaign_music(game, mission_module_name: str) -> None:
    """Start the campaign's music for a mission loaded directly.

    BC's Game.LoadEpisode runs the campaign module's Initialize, whose
    SetupMusic(pGame) is DynamicMusic.Initialize (the track list, the music
    state machine and its game event hooks), then the episode's Initialize,
    whose SetupMusic() swaps in that episode's tracks. Both run before the
    mission's Initialize, which may already steer the music. The dev loader
    skips that cascade (see _init_episode_context), which left every mission
    started from the picker or DAUNTLESS_MISSION silent. Only the two
    SetupMusic calls run here, not either Initialize: the campaign's through
    mission_change._ensure_campaign_music (a no-op once DynamicMusic is
    initialized), then the episode's. Best-effort."""
    from engine.core import mission_change
    episode_name = mission_change.episode_module_for(mission_module_name)
    if episode_name is None:
        return
    import importlib
    try:
        mission_change._ensure_campaign_music(game, episode_name)
        episode = importlib.import_module(episode_name)
        if hasattr(episode, "SetupMusic"):
            episode.SetupMusic()
    except Exception as e:
        dev_mode.log_swallowed("campaign music init", e)


def release_previous_game() -> None:
    """The dev loader (the mission picker's swap, the headless harness)
    builds a new Game, Episode and Mission; the old ones go. Each is a
    TGObject, registered strongly when built (engine/core/ids.py), and
    nothing unregistered them: the old Game still held its player, and
    through the player's dead set the whole old world lived on after every
    dev swap (Stage 4c fixes, final re-review). Their ids are released and
    the old Game drops its player -- the field, no ET_SET_PLAYER: the old
    mission's handlers are gone and the new one's not yet registered (our
    design). A campaign change keeps its Game (mission_change)."""
    from engine.core import ids
    from engine.core.game import Game_GetCurrentGame, _set_current_game
    game = Game_GetCurrentGame()
    if game is None:
        return
    episode = game.GetCurrentEpisode()
    mission = episode.GetCurrentMission() if episode is not None else None
    for o in (mission, episode, game):
        obj_id = getattr(o, "_obj_id", None) if o is not None else None
        if obj_id is not None and ids._registry.get(obj_id) is o:
            ids.unregister(obj_id)
    game.__dict__["_player"] = None
    _set_current_game(None)


def _init_mission(mission_module_name: str):
    """Initialize a mission via the same path gameloop_harness uses.

    Returns (mission, episode, game, mod) for the caller to use.
    """
    from engine.core.game import Game, Episode, Mission, _set_current_game
    from engine.appc.events import TGEvent
    import App

    reset_sdk_globals()
    release_previous_game()

    mission = Mission()
    episode = Episode()
    # The dev loader skips the Game -> Episode cascade, so the episode's module
    # is derived from the mission's (None -> "": no episode to change from).
    from engine.core import mission_change
    mission._module_name = mission_module_name
    episode._module_name = mission_change.episode_module_for(mission_module_name) or ""
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    _set_current_game(game)

    # Establish episode-level context (esp. the episode TGL) BEFORE the mission's
    # Initialize, so goals registered during the opening cutscene resolve to
    # their localized text ("Clear Debris") rather than the raw string id
    # ("E1DestroyDebrisGoal"). The dev picker loads a mission directly, skipping
    # the episode cascade that BC's Game.LoadEpisode would run.
    _init_campaign_context(game, mission_module_name)
    _init_episode_context(episode, mission_module_name)
    _init_campaign_music(game, mission_module_name)

    # Import through sensor_mission_guards.install_after_import, not a raw
    # importlib.import_module: reset_sdk_globals's call (above, via
    # _reset_sensor_state) ran BEFORE this import, so on a mission's FIRST
    # load that call found nothing to wrap yet. Initialize() below
    # (specifically SetupEventHandlers) is what registers E5M2's
    # ShipIdentified as a broadcast handler, so the guard must be in place
    # before it runs. This is one of TWO mission-load paths that must do
    # this identically -- the other is
    # engine.core.game.Episode._load_mission_raw -- see
    # install_after_import's docstring for why they share the one helper.
    from engine.appc import sensor_mission_guards
    mod = sensor_mission_guards.install_after_import(mission_module_name)
    if hasattr(mod, "PreLoadAssets"):
        mod.PreLoadAssets(mission)
    mod.Initialize(mission)

    # Register localized object display names now that the mission's objects
    # exist and the campaign/episode/mission TGLs are loaded — before the
    # per-tick sensor identification builds Hail buttons / target rows off
    # GetDisplayName().
    from engine.appc import display_names
    display_names.apply_display_names()

    start_evt = TGEvent()
    start_evt.SetEventType(App.ET_MISSION_START)
    start_evt.SetDestination(episode)
    App.g_kEventManager.AddEvent(start_evt)

    _post_dev_player_arrival()

    return mission, episode, game, mod


def _post_dev_player_arrival() -> None:
    """Announce the player into its starting set, as arriving by warp would.

    BC starts most missions by warping you in: the mission initializes, the
    warp then places the player into the starting set, and THAT entry fires
    the ET_ENTERED_SET handlers the mission registered moments earlier. 24
    Maelstrom missions hang opening beats off it.

    A direct load has no warp, and a mission cannot fire its own arrival: it
    places the player before it starts listening. E3M2 calls CreateShips()
    (:155) then SetupEventHandlers() (:157), so nothing is registered when
    the placement broadcasts — its Warbird scene, and the SetCourseForDustCloud
    that ends it, never run. The symptom is "the mission loads but its opening
    never happens", which reads as a broken mission rather than a missing
    arrival.

    Posted AFTER ET_MISSION_START so the order matches a warp-in. Missions
    guard these handlers with their own arrival flags (E3M2's
    g_bVesuvi6Arrive), so a mission that did somehow already see the entry
    takes this as a no-op rather than replaying its opening.

    Developer builds only — this is compensation for the dev loader, in the
    same spirit as the campaign/episode context above, and must never inject
    an event into a normally-played campaign.
    """
    if not dev_mode.is_enabled():
        return
    try:
        import App
        player = App.Game_GetCurrentPlayer()
        if player is None:
            return
        pSet = player.GetContainingSet()
        if pSet is None:
            return
        evt = App.TGEvent_Create()
        evt.SetEventType(App.ET_ENTERED_SET)
        evt.SetDestination(player)
        App.g_kEventManager.AddEvent(evt)
    except Exception as e:
        dev_mode.log_swallowed("dev player arrival", e)


def _live_sets() -> list:
    """The set whose astro bodies belong in the world scene: the VIEWED set
    (frames.viewing_set() -- an in-space cutscene's rendered set, else the
    player's), or nothing when no set is viewed.

    Exactly one set, never its siblings: every loaded region of a star system
    has its own Sun object, and apply_map puts each one at the SAME map star.
    Drawing the whole viewed frame's suns would draw that star once per loaded
    region, coincident. Ships and the dust feed take the whole frame; suns,
    flares and a set's own (unmapped) planets take only this."""
    view = _frames.viewing_set()
    return [view] if view is not None else []


def _iter_planets(*, verbose: bool = False) -> Iterable:
    """Walk every Planet (non-Sun) the world scene realizes as an instance:
    those of the viewed set (see _live_sets) when that set is NOT mapped. A
    mapped set's planets are drawn from the system map (celestial.draw_list),
    never as instances of their Planet objects."""
    from engine.appc.planet import Planet, Sun
    from engine.systems import region_hooks
    for pSet in _live_sets():
        if region_hooks.is_mapped(pSet):
            continue
        for obj in _iter_set_objects(pSet):
            if isinstance(obj, Planet) and not isinstance(obj, Sun):
                yield obj


def _iter_suns() -> Iterable:
    """Walk every Sun in the viewed set (see _live_sets)."""
    from engine.appc.planet import Sun
    for pSet in _live_sets():
        for obj in _iter_set_objects(pSet):
            if isinstance(obj, Sun):
                yield obj


def _aggregate_suns() -> list:
    """Collect sun render descriptors in BC native world units."""
    from engine.appc.planet import aggregate_suns_for_renderer
    return aggregate_suns_for_renderer(_paths.game_root(), _live_sets())


# ── Warp-VFX (Stage 2) host helpers: sun dim + cinematic ship turn ──────────

# Fraction of a sun's radius removed at peak streak (streak_intensity == 1.0).
# 0.7 -> suns shrink to 30% radius at the tunnel's brightest. Tunable.
_WARP_SUN_DIM = 0.7

# Warp ship-speed profile (see engine/warp_vfx.ship_speed for the envelope):
#   * cruise at impulse level _WARP_ALIGN_IMPULSE_LEVEL while aligning,
#   * ramp up to in-system warp (impulse max speed × _WARP_IN_SYSTEM_FACTOR) in
#     the last second before the burst flash,
#   * glide back to 0 over the 2s after arrival.
# Both speeds are derived per-ship from the impulse engine's max speed. Tunable.
_WARP_ALIGN_IMPULSE_LEVEL = 5.0   # of 9 throttle notches -> cruise while aligning
_WARP_IN_SYSTEM_FACTOR = 100.0    # × impulse max speed = in-system warp speed
_WARP_MAX_SPEED_FALLBACK = 6.3    # GU/s (Galaxy) when the IES can't be read


def _warp_phase_speeds(player):
    """(nominal_cruise, in_system_warp) GU/s for the warp speed profile, derived
    from the player's impulse-engine max speed. Fail-soft to the Galaxy default
    so the profile always has sane magnitudes."""
    ms = 0.0
    try:
        ies = player.GetImpulseEngineSubsystem()
        if ies is not None:
            # Nominal (authored) figure: the warp-align profile shouldn't
            # shrink because a pod is damaged or the power slider is down.
            ms = ies.GetAuthoredMaxSpeed()
    except Exception:
        ms = 0.0
    if ms <= 0.0:
        ms = _WARP_MAX_SPEED_FALLBACK
    nominal = ms * (_WARP_ALIGN_IMPULSE_LEVEL / 9.0)
    return nominal, ms * _WARP_IN_SYSTEM_FACTOR

# Player rotation captured at align start; the slerp target is anchored to it so
# the turn is stable across frames (cleared when the warp ends).
_warp_turn_start_R = None

# True while the local scene is hidden for the warp tunnel (streak > 0). Tracked
# so visibility is restored on the frame the streak ends.
_warp_hidden = False

# Nebula membership tracker — lazy-init on first sim tick so that importing
# this module does NOT trigger `import App` at module-load time (nebula_runtime
# has a top-level `import App`; importing it here would perturb sound-manager
# init order — same constraint as the other hoisted imports above).  The
# tracker is a pure-Python singleton: cheap to construct, stateless until the
# first tick that contains a nebula.
_nebula_tracker = None  # NebulaTracker | None
_nebula_thunder = None  # NebulaThunderDriver | None
_radiation_driver = None  # RadiationDriver | None
_crew_hazard_prompts = None  # CrewHazardPrompts | None
# Sentinel meaning "native pass state is unknown" -- distinct from None (which
# means "we know the native pass holds nothing, e.g. after we pushed a clear").
# Used by _reset_sensor_state on mission swap: the native SystemNebulaPass
# retains its table across a swap, so simply forgetting our own latch to None
# would suppress the very clear push a subsequent unmapped/gate-closed frame
# is meant to send (`if _system_nebula_pushed_for is not None` would already
# be false). The sentinel is `is not None` (forces one clear push if the next
# mapped system doesn't resolve) and never `==` any system name (forces a
# fresh profile push even into the SAME system name as before the swap).
_SYSTEM_NEBULA_UNKNOWN = object()

# System name whose radial-profile table the SystemNebulaPass currently holds,
# or None once we know it holds nothing, or _SYSTEM_NEBULA_UNKNOWN right after
# a mission swap (_reset_sensor_state) that found a table held, until the next
# _push_system_nebula call resolves it one way or the other. Also reset to None whenever the
# developer/volumetric gate closes, so re-opening it re-pushes.
_system_nebula_pushed_for = None  # str | None | _SYSTEM_NEBULA_UNKNOWN
# The veil (engine.dev_nebula_dials) the held profile's k_sys was solved
# for: a veil-dial change re-solves k_sys and forces a re-push.
_system_nebula_pushed_veil = None  # float | None
_hull_discharge = None  # HullDischargeDriver | None
_nebula_wake = None     # NebulaWakeTracker | None


def _nebula_clump_rate(neb) -> float:
    """The hull-discharge rate input of nebula `neb`: its hull damage
    (GetDamage()[0]), or 0.0 for a nebula whose damage is None (MetaNebula
    `_damage` accepts None since Stage 7b Task 5; the native tracker refuses
    such a nebula, counted, so it does no damage; review L1)."""
    damage = neb.GetDamage()
    return 0.0 if damage is None else damage[0]


def _dim_suns(suns, streak):
    """Shrink sun radius/corona_radius by (1 - DIM*streak) for the warp dim.

    The sun render descriptor (engine/appc/planet.aggregate_suns_for_renderer)
    carries no brightness field; sun_pass scales apparent brightness with the
    on-screen radius, so radius is the only available dim lever. Returns new
    dicts (never mutates the aggregated descriptors)."""
    scale = 1.0 - _WARP_SUN_DIM * float(streak)
    if scale < 0.0:
        scale = 0.0
    out = []
    for s in suns:
        d = dict(s)
        if "radius" in d:
            d["radius"] = d["radius"] * scale
        if "corona_radius" in d:
            d["corona_radius"] = d["corona_radius"] * scale
        out.append(d)
    return out


def _warp_apply_turn(player, frac, heading):
    """Slerp the player's rotation toward the warp heading by `frac` (0..1).

    Builds the target rotation by keeping the captured UP (col 2) and setting
    forward (col 1) = heading, deriving right (col 0) = forward x up — the
    right-handed AlignToVectors construction (CLAUDE.md), replicated here on a
    bare TGMatrix3 because AlignToVectors is an ObjectClass method, not a
    matrix method. nlerp_rotation blends col-by-col then re-orthonormalizes."""
    global _warp_turn_start_R
    from engine.appc.math import TGPoint3, TGMatrix3
    from engine.core.interpolate import nlerp_rotation

    R0 = player.GetWorldRotation()
    if _warp_turn_start_R is None:
        _warp_turn_start_R = R0
    start_R = _warp_turn_start_R

    up = start_R.GetCol(2)
    fwd = TGPoint3(heading[0], heading[1], heading[2])
    fwd.Unitize()
    # Orthogonalize up against forward, then right = forward x up (det = +1).
    dot = fwd.Dot(up)
    u = TGPoint3(up.x - dot * fwd.x, up.y - dot * fwd.y, up.z - dot * fwd.z)
    u.Unitize()
    right = fwd.Cross(u)
    right.Unitize()
    target = TGMatrix3()
    target.SetCol(0, right)
    target.SetCol(1, fwd)
    target.SetCol(2, u)

    player.SetMatrixRotation(nlerp_rotation(start_R, target, frac))


def _warp_clear_turn():
    global _warp_turn_start_R
    _warp_turn_start_R = None


def _aggregate_planets(pSets, *, view=_frames.UNSCOPED):
    """Return list[dict] {position, radius} for Planet objects across pSets,
    feeding the dust pass's proximity density scaling. Planets with
    radius <= 0 are dropped (they cannot define an influence sphere).

    With `view` (the render call site passes frames.viewing_set()), only
    planets in the viewed frame are kept, positioned in the viewed set's
    coordinates; view=None means nothing is viewed, so nothing is kept."""
    from engine.appc.planet import Planet, Sun
    out = []
    if view is None:
        return out
    scoped = view is not _frames.UNSCOPED
    for pSet in pSets:
        if scoped and _frames.offset_between(view, pSet) is None:
            continue
        for obj in getattr(pSet, "_objects", {}).values():
            # Sun subclasses Planet; suns are fed via the separate sun list,
            # so exclude them here (planets are density-only).
            if not isinstance(obj, Planet) or isinstance(obj, Sun):
                continue
            radius = obj.GetRadius()
            if radius <= 0:
                continue
            loc = obj.GetWorldLocation()
            pos = (loc.x, loc.y, loc.z)
            if scoped:
                pos = _frames.in_view(view, pSet, *pos)
            out.append({
                "position": pos,
                "radius": float(radius),
            })
    return out


def _aggregate_nebulae(pSet):
    """Render descriptors for MetaNebula volumes in pSet (world-space GU).

    Returns [] for sets without a nebula (renderer early-outs → stock BC).
    """
    import App
    if pSet is None:
        return []
    out = []
    for obj in pSet.GetClassObjectList(App.CT_NEBULA):
        neb = App.MetaNebula_Cast(obj)
        if neb is None:
            continue
        spheres = [tuple(s) for s in neb.GetNebulaSpheres()]
        if not spheres:
            continue
        out.append({
            "spheres": spheres,
            "rgb": neb.GetTintRGB(),
            "visibility": neb.GetVisibility(),
            "external_tex": neb.GetExternalTexture(),
            "internal_tex": neb.GetInternalTexture(),
            "fbm": neb.GetFbmDials(),
            "seed": neb.GetSeed(),
        })
    return out


def _aggregate_lens_flares() -> list:
    """Collect lens-flare descriptors in BC native world units.

    Only the viewed set's flares, like the suns (_live_sets): every loaded
    region's flare is sourced on its own Sun, and every one of those Suns sits
    at the same map star, so taking the whole viewed frame would draw one
    coincident flare per loaded region."""
    from engine.appc.lens_flare import aggregate_lens_flares_for_renderer
    return aggregate_lens_flares_for_renderer(
        _paths.game_root(), _live_sets(), view=_frames.viewing_set())


def _aggregate_dust_planets(view) -> list:
    """The dust pass's planet feed ({position, radius}, view coordinates).

    A MAPPED viewed frame takes the system map's bodies (celestial.draw_list):
    its sets' Planet objects are never realized, the map is what is drawn, and
    it holds every body of the system -- not only those of loaded regions. An
    unmapped frame is unchanged: its sets' Planet objects (_aggregate_planets).
    """
    from engine.systems import celestial, region_hooks
    if view is not None and region_hooks.is_mapped(view):
        return [{"position": b.position, "radius": float(b.radius_gu)}
                for b in celestial.draw_list(view) if b.radius_gu > 0]
    import App
    return _aggregate_planets(list(App.g_kSetManager._sets.values()),
                              view=view)


def _with_render_positions(descs, key, to_render):
    """Copies of `descs` with `key` moved into render space by `to_render`
    (point -> point | None); a descriptor whose point is None is dropped.
    Every other field rides through untouched."""
    out = []
    for d in descs:
        p = to_render(d[key])
        if p is None:
            continue
        d = dict(d)
        d[key] = p
        out.append(d)
    return out


def _render_nebulae(nebulae, view, pSet):
    """_aggregate_nebulae's descriptors with every sphere centre in render
    space (the radius rides along); a sphere outside the viewed frame is
    dropped, and a nebula left with none is not drawn."""
    out = []
    for d in nebulae:
        spheres = []
        for (x, y, z, radius) in d["spheres"]:
            c = _frames.to_render(view, pSet, x, y, z)
            if c is not None:
                spheres.append((c[0], c[1], c[2], radius))
        if spheres:
            d = dict(d)
            d["spheres"] = spheres
            out.append(d)
    return out


def _push_dust_profile(r, player, warp_streaking) -> None:
    """The radial profile's dust column at the player (the dust volume is
    camera-anchored and the camera stays within a few hundred GU of the
    player; the profile varies over thousands). Zero in the warp tunnel."""
    dust = 0.0
    if player is not None and not warp_streaking:
        from engine.systems import profile as _profile
        dust = _profile.sample_for_object(player).dust
        # Rock fields: x field_dust_mult dust inside a field (Mark, live
        # 2026-10-03); only while the Rock Fields toggle is on.
        try:
            if r.far_enabled():
                dust = _far_tier.dust_profile_in_field(
                    dust, _far_tier.field_strength_at(player))
        except Exception:
            pass
    r.set_dust_profile(dust)


def _system_nebula_gate(r) -> bool:
    """The one gate for everything that feeds or follows the SystemNebulaPass
    (the profile/star push AND the flare veil): the Volumetric Nebulae
    setting (part of Improved Space), matching the native pass's own gate.
    On in production since 2026-10-16; --developer no longer matters."""
    return bool(r.volumetric_nebulae_enabled())


def _push_system_nebula(r, player, suns, warp_streaking) -> None:
    """Feed the SystemNebulaPass: the mapped system's radial
    profile once per system (or veil-dial) change -- the pass builds its
    far-field table from it (measured ~7 s for Vesuvi (15 rows) on the Debug
    build, ~0.2 s for 3-row systems; cached per session and prebuilt during
    the warp tunnel, so a warp arrival is only the upload) -- and, every
    frame the gate is open, the
    star's render position, or None when the viewed set has no sun (the pass
    then lights clumps by the emissive floor only and draws no star-centred
    haze). The pushed profile carries the live dev dials' g/floor (the pass
    syncs its dials from it, so omitting them would revert tuned values) and
    a k_sys solved for the live veil dial.

    Follows the Volumetric Nebulae setting only (no --developer needed);
    closing the setting drops any held profile with a single None push.
    After a mission swap that found a table held, the latch is UNKNOWN, so
    the first frame either clears it (unmapped or setting off) or re-pushes
    it (mapped, even the same system); a swap with nothing held pushes
    nothing."""
    global _system_nebula_pushed_for, _system_nebula_pushed_veil
    if not _system_nebula_gate(r):
        if _system_nebula_pushed_for is not None:
            r.set_system_nebula_profile(None)
            _system_nebula_pushed_for = None
        return
    from engine.systems import frames, resolve
    m = None
    if player is not None and not warp_streaking:
        pos = frames.system_position(player)
        if pos is not None and pos[0][0] == "system":
            m = resolve.map_of(pos[0][1])
    star = (next((b for b in m.bodies if b.orbits is None), None)
            if m is not None else None)
    veil = dev_nebula_dials.veil()
    if m is None or m.profile is None or star is None:
        if _system_nebula_pushed_for is not None:
            r.set_system_nebula_profile(None)
            _system_nebula_pushed_for = None
    elif (_system_nebula_pushed_for != m.system
            or _system_nebula_pushed_veil != veil):
        from engine import system_haze
        r.set_system_nebula_profile(system_haze.profile_dict(
            m, veil=veil, dials=dev_nebula_dials.current(),
            far_gu=SCENE_FAR_GU))
        _system_nebula_pushed_for = m.system
        _system_nebula_pushed_veil = veil
    r.set_system_nebula_star(tuple(suns[0]["position"]) if suns else None)


def _pump_minor_contact(player, session) -> None:
    """Minor-rock contact responses (puff / grit / shield flicker) are
    cosmetic: nothing the pump raises may break the frame."""
    try:
        from engine.rocks import minor_contact
        minor_contact.pump(player, session=session)
    except Exception as e:
        from engine import dev_mode
        dev_mode.log_swallowed("minor contact pump", e)


def _pump_scenery_contact(player, session) -> None:
    """Large scenery-rock touches (rock-fields Task 8): bounce + damage the
    player. Sim side, beside the minor contacts; a raise never breaks the
    frame."""
    try:
        from engine.rocks import scenery_contact
        scenery_contact.pump(player, session=session)
    except Exception as e:
        from engine import dev_mode
        dev_mode.log_swallowed("scenery contact pump", e)


def _pump_rock_promotion(player, session) -> None:
    """Rock promotion (rock-promotion spec §2): the nearest big field rocks
    become real RockClass objects. Sim side -- it adds and removes set
    objects -- beside the scenery contacts; a raise never breaks the frame."""
    try:
        import App
        from engine import renderer
        from engine.rocks import promotion
        from engine.systems import frames
        promotion.tick(player, frames.viewing_set(),
                       float(App.g_kUtopiaModule.GetGameTime()), renderer)
    except Exception as e:
        from engine import dev_mode
        dev_mode.log_swallowed("rock promotion pump", e)


def _veil_flares(r, flares, player):
    """Billboard flares see no fog (their visibility is one depth read), so
    under the system nebula pass they take the exact eye->star transmittance
    (spec 2026-09-29, "The sun and its flares") for the same live veil dial
    the haze's k_sys was solved for. Same gate as the pass itself
    (_system_nebula_gate), so a run with the setting off does not
    dim the flare while no haze is drawn."""
    if not _system_nebula_gate(r) or player is None or not flares:
        return flares
    from engine.systems import profile as _profile
    t = _profile.star_transmittance(player, dev_nebula_dials.veil())
    return [dict(f, brightness=t) for f in flares]


def _push_nebula_godrays(r, player, suns, warp_streaking) -> None:
    """The lightning flashes, to the god-ray pass (as ever) and -- under the
    system-nebula gate -- to SystemNebulaPass, which lights
    the haze and clumps from them (the new pass scatters only the star, so
    without this a flash never lit the gas). The gate closed or a
    warp streak pushes [] there."""
    flashes = []
    if _nebula_thunder is not None and not warp_streaking and r.nebula_lightning_enabled():
        flashes = [{"dir": f.dir, "intensity": f.intensity, "color": f.color}
                   for f in _nebula_thunder.active_flashes()]
    godrays = list(flashes)
    system_open = _system_nebula_gate(r) and not warp_streaking
    r.set_system_nebula_flashes(flashes if system_open else [])
    if system_open and suns and player is not None:
        star = _star_godray(player, suns[0]["position"])
        if star is not None:
            godrays.append(star)
    r.set_nebula_godrays(godrays)


def _star_godray(player, star_render_pos):
    """The star as a steady god-ray source (system-nebula gate):
    toward the star from the render origin (the camera sits at ~0), at
    profile_fx.star_godray_intensity(godray_gain dial, the profile at the
    player, the eye->star transmittance), in the map star's colour, with its
    render-space distance (hulls nearer than the star occlude its shafts and
    never streak their own lights along them). None when there is no light to
    cast (clear space, a fully veiled star) or the star sits on the origin.
    Never a cloud-lighting flash: the haze already forward-scatters the
    star."""
    from engine.systems import profile as _profile
    from engine.systems import profile_fx as _profile_fx
    intensity = _profile_fx.star_godray_intensity(
        dev_nebula_dials.godray_gain(),
        _profile.sample_for_object(player),
        _profile.star_transmittance(player, dev_nebula_dials.veil()))
    x, y, z = star_render_pos
    length = _math.sqrt(x * x + y * y + z * z)
    if intensity <= 0.0 or length <= 1e-6:
        return None
    star = _map_star(player)
    colour = (tuple(star.appearance.color)
              if star is not None and star.appearance.color else (1.0, 1.0, 1.0))
    return {"dir": (x / length, y / length, z / length),
            "intensity": intensity, "color": colour, "distance": length}


def _map_star(player):
    """The mapped system's star body the player is in, or None (unmapped set,
    no system position, a map with no root body)."""
    from engine.systems import frames, resolve
    pos = frames.system_position(player)
    if pos is None or pos[0][0] != "system":
        return None
    m = resolve.map_of(pos[0][1])
    if m is None:
        return None
    return next((b for b in m.bodies if b.orbits is None), None)


def _push_environment_feeds(r, active_set, warp_streaking, player=None):
    """Push the per-frame environment feeds -- suns, dust planets, the
    profile dust density, nebulae, nebula godrays, hull discharges, the
    nebula wake, lens flares -- every world position in RENDER space, so
    after _apply_render_origin. Returns (suns, planets, lens_flares) for the
    tick-0 verbose log.

    Coordinates in: suns, flares and dust planets are the viewed set's (view
    coordinates); nebulae and the wake belong to `active_set` (the player's
    set, where the nebula tracker runs); hull discharges are anchored on the
    player's instance surface points, which the renderer reports in view
    coordinates."""
    view = _frames.viewing_set()
    to_view_render = _frames.view_to_render

    suns = [] if warp_streaking else _aggregate_suns()
    suns = _with_render_positions(suns, "position", to_view_render)
    r.set_suns(suns)
    with frame_profiler.scope("env.system_nebula"):
        _push_system_nebula(r, player, suns, warp_streaking)

    planets = _with_render_positions(_aggregate_dust_planets(view),
                                     "position", to_view_render)
    r.set_dust_planets(planets)
    _push_dust_profile(r, player, warp_streaking)

    nebulae = [] if warp_streaking else _aggregate_nebulae(active_set)
    r.set_nebulae(_render_nebulae(nebulae, view, active_set))

    _push_nebula_godrays(r, player, suns, warp_streaking)

    discharges = []
    if (_hull_discharge is not None
            and r.nebula_lightning_enabled()
            and not warp_streaking):
        discharges = _with_render_positions(
            _hull_discharge.active_discharges(), "world_pos", to_view_render)
    r.set_hull_discharges(discharges)

    wake_pts = []
    if (_nebula_wake is not None and r.volumetric_nebulae_enabled()
            and not warp_streaking):
        wake_pts = _with_render_positions(
            _nebula_wake.trail_points(), "pos",
            lambda p: _frames.to_render(view, active_set, *p))
    r.set_nebula_wake(wake_pts)

    # The image-based Modern Lens Flares and the classic per-sun billboard
    # flares are mutually exclusive: when the modern flare is on, suppress
    # the billboards so only the screen-space flare renders.
    lens_flares = [] if r.hdr_lens_flare_enabled() else _aggregate_lens_flares()
    lens_flares = _with_render_positions(lens_flares, "source_world_pos",
                                         to_view_render)
    lens_flares = _veil_flares(r, lens_flares, player)
    r.set_lens_flares(lens_flares)
    return suns, planets, lens_flares


def _planet_nif_path(planet, *, verbose: bool = False) -> Optional[str]:
    """Return absolute path to the planet's NIF, or None if unavailable."""
    return _planet_model_path(planet.GetModelPath(), verbose=verbose)


def _planet_model_path(rel, *, verbose: bool = False) -> Optional[str]:
    """Absolute path of a planet/moon NIF from its relative game-asset path
    (a Planet's GetModelPath(), a map body's appearance.model), or None when
    it is empty or missing. The ONE resolver for both planet sources."""
    if not rel:
        if verbose:
            print(f"[host_loop]   skip planet: GetModelPath() returned empty", flush=True)
        return None
    abs_path = _paths.game_asset(rel)
    if not abs_path.is_file():
        if verbose:
            print(f"[host_loop]   skip planet: NIF not found at {abs_path}", flush=True)
        return None
    return str(abs_path)


def _load_planet_model(r_, nif_path: str, *, cache=None,
                       verbose: bool = False) -> Optional[tuple]:
    """(handle, extent, sphere_radius) for a planet/moon NIF, or None when
    load_model raises. Shared by every planet realize path: the mission load,
    realize_set_objects, and the map-drawn bodies.

    `cache` is the HostController (its nif_to_handle / nif_to_extent /
    nif_to_sphere_radius survive mission swaps); None loads uncached, as
    realize_set_objects always has.

    Keyed by `(nif_path, geo)` -- the geosphere dev toggle
    (engine.planet_geosphere) read once here -- so a cached plain load and a
    cached geosphere load of the SAME NIF never collapse onto one handle
    when the toggle flips mid-run."""
    from engine import planet_geosphere as _planet_geosphere
    geo = _planet_geosphere.enabled()
    key = (nif_path, geo)
    handle = cache.nif_to_handle.get(key) if cache is not None else None
    if handle is not None:
        extent = cache.nif_to_extent.get(key, 1.0)
        return handle, extent, cache.nif_to_sphere_radius.get(key, extent)
    planet_tex_search = [str(p) for p in
                         _paths.game_asset_dirs(DEFAULT_PLANET_TEXTURE_SEARCH)]
    try:
        with frame_profiler.scope("load.planet_model"):
            handle = r_.load_model(nif_path, planet_tex_search, geosphere=geo)
    except Exception as e:
        if verbose:
            print(f"[host_loop]   skip planet: load_model({nif_path}) raised: "
                  f"{type(e).__name__}: {e}", flush=True)
        return None
    center, half_extents = r_.model_aabb(handle)
    extent = _model_extent_from_aabb(center, half_extents)
    sphere_radius = _model_sphere_radius_from_aabb(center, half_extents)
    if cache is not None:
        cache.nif_to_handle[key] = handle
        cache.nif_to_extent[key] = extent
        cache.nif_to_sphere_radius[key] = sphere_radius
    return handle, extent, sphere_radius


def _apply_planet_surface(r_, iid, set_name: str, obj_name: str,
                          nif_path: str, source: str = "set") -> None:
    """Push this planet instance's surface-detail decision (planet-surface-detail
    spec §7). Called from _apply_planet_atmosphere so all three realize paths
    get it; resolved at USE so a toggle flip or catalogue reload applies to
    planets realized after."""
    from engine import planet_surface as _planet_surface
    from engine.planets import surface as _surface
    if not _planet_surface.enabled():
        r_.set_instance_surface(iid, None)
        return
    r_.set_instance_surface(iid, _surface.to_binding(
        _surface.resolve_surface(set_name, obj_name, nif_path)))
    _surface.record_live(iid, set_name, obj_name, nif_path, source=source)


def _apply_planet_atmosphere(r_, iid, set_name: str, obj_name: str,
                             nif_path: str, source: str = "set") -> None:
    """Push this planet instance's atmosphere decision -- always called,
    right after create_instance, by every realize path (mission load,
    realize_set_objects, _reconcile_celestial_instances), so a toggle-off
    realize explicitly pushes None rather than leaving the instance's
    atmosphere state unset.

    Read at USE: engine.planet_atmosphere's toggle and the catalogue
    (engine.planets.atmosphere) both resolve now, not at import, so a dev
    toggle flip or a catalogue reload applies to planets realized after."""
    _apply_planet_surface(r_, iid, set_name, obj_name, nif_path, source=source)
    from engine import planet_atmosphere as _planet_atmosphere
    from engine.planets import atmosphere as _atmosphere
    if not _planet_atmosphere.enabled():
        r_.set_instance_atmosphere(iid, None)
        return
    key = _atmosphere.resolve_key(set_name, obj_name, nif_path)
    a = _atmosphere.resolve(set_name, obj_name, nif_path)
    r_.set_instance_atmosphere(iid, a)
    _atmosphere.record_live(iid, key, set_name, obj_name, nif_path, source=source)


def _iid_eq(a, b) -> bool:
    """InstanceId equality: pybind's InstanceId has no __eq__, only readonly
    `index`/`generation`, so plain `==` is identity there and would never
    match two Python wrappers of the same engine instance. Plain values
    (the dial group's tests use strings) fall through to `==`. One rule,
    shared with the live registry's forget_live."""
    from engine.planets import atmosphere as _atmosphere
    return _atmosphere.iid_eq(a, b)


def _nearest_live_entry(session, entries, is_valid):
    """The entry in `entries` (an atmosphere.LivePlanet / surface.LiveSurface
    sequence) nearest the player, by SURFACE distance (|p_player - centre| -
    radius), not centre distance -- shared by `_nearest_live_planet` and
    `_nearest_live_surface_planet` (the atmosphere and "surface" dial
    groups' targets, planet-atmosphere spec §7 / planet-surface-detail spec
    §7). None if there is no player, no viewed frame, or nothing resolves.
    `is_valid(entry)` filters out entries with nothing to tune (airless /
    no-detail) -- kept in the registry (reload re-pushes them) but never a
    dial target, so e.g. an airless moon nearer than its atmospheric parent
    can't capture the dials."""
    from engine.appc import sensor_contacts as _sensor_contacts

    player = _sensor_contacts.current_player()
    if player is None:
        return None
    view = _frames.viewing_set()
    loc = player.GetWorldLocation()
    p_player = _frames.in_view(view, _frames.containing_set(player), loc.x, loc.y, loc.z)
    if p_player is None:
        return None

    best = None
    best_dist = None
    for entry in entries:
        if not is_valid(entry):
            continue
        centre = None
        radius = None
        for planet, iid in session.planet_instances.items():
            if _iid_eq(iid, entry.iid):
                ploc = planet.GetWorldLocation()
                centre = _frames.in_view(view, _frames.containing_set(planet),
                                         ploc.x, ploc.y, ploc.z)
                radius = float(planet.GetRadius())
                break
        if centre is None:
            for key, iid in session.celestial_instances.items():
                if _iid_eq(iid, entry.iid):
                    body = session.celestial_placed.get(key)
                    if body is not None:
                        centre = body.position
                        radius = float(body.radius_gu)
                    break
        if centre is None or radius is None:
            continue
        dx, dy, dz = (p_player[i] - centre[i] for i in range(3))
        dist = (dx * dx + dy * dy + dz * dz) ** 0.5 - radius
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best = entry
    return best


def _nearest_live_planet(session):
    """The `atmosphere.live()` entry whose planet is nearest the player, by
    surface distance -- the atmosphere dial group's target (planet-atmosphere
    spec §7). Airless entries (resolve() is None) are skipped."""
    from engine.planets import atmosphere as _atmosphere

    def _has_atmosphere(entry):
        return _atmosphere.resolve(entry.set_name, entry.obj_name, entry.nif_path) is not None

    return _nearest_live_entry(session, _atmosphere.live(), _has_atmosphere)


def _nearest_live_surface_planet(session):
    """The `surface.live()` entry whose planet is nearest the player, by
    surface distance -- the "surface" dial group's catalogue-field target
    (planet-surface-detail spec §7). No-detail entries (resolve_surface() is
    None) are skipped."""
    from engine.planets import surface as _surface

    def _has_surface(entry):
        return _surface.resolve_surface(entry.set_name, entry.obj_name, entry.nif_path) is not None

    return _nearest_live_entry(session, _surface.live(), _has_surface)


def _ship_stats(ship, *, verbose: bool = False) -> Optional[dict]:
    """`ship`'s script's `GetShipStats()` dict, or None on any fault (empty
    script, import failure, missing/non-callable GetShipStats, non-dict
    return). Shared by `_ship_nif_path` (resolves the absolute NIF) and
    `declared_model_dir` (needs only the DECLARED, still-relative path) so
    both use the identical script lookup.

    When verbose is True, prints the specific reason for any None return so
    the host's diagnostic mode can surface why ships aren't getting render
    instances.
    """
    try:
        script_name = ship.GetScript()
    except Exception as e:
        if verbose:
            print(f"[host_loop]   skip: ship.GetScript() raised: {e!r}", flush=True)
        return None
    if not script_name:
        if verbose:
            print(f"[host_loop]   skip: ship.GetScript() returned empty: {script_name!r}", flush=True)
        return None
    try:
        mod = importlib.import_module(script_name)
    except Exception as e:
        if verbose:
            print(f"[host_loop]   skip: import_module({script_name!r}) raised: {type(e).__name__}: {e}", flush=True)
        return None
    try:
        stats = mod.GetShipStats()
    except Exception as e:
        if verbose:
            print(f"[host_loop]   skip: {script_name}.GetShipStats() raised: {type(e).__name__}: {e}", flush=True)
        return None
    if not isinstance(stats, dict):
        if verbose:
            print(f"[host_loop]   skip: {script_name}.GetShipStats() returned non-dict: {type(stats).__name__}", flush=True)
        return None
    return stats


def _ship_nif_path(ship, *, verbose: bool = False) -> Optional[str]:
    """Return absolute path to the ship's high-LOD NIF, or None if not found.

    When verbose is True, prints the specific reason for any None return
    (script lookup, import, stats access, file-not-found) so the host's
    diagnostic mode can surface why ships aren't getting render instances.
    """
    stats = _ship_stats(ship, verbose=verbose)
    if stats is None:
        return None
    rel = stats.get("FilenameHigh")
    if not rel:
        if verbose:
            print(f"[host_loop]   skip: GetShipStats() missing 'FilenameHigh' (keys: {list(stats.keys())})", flush=True)
        return None
    abs_path = _paths.game_asset(rel)
    if not abs_path.is_file():
        if verbose:
            print(f"[host_loop]   skip: NIF file not found at {abs_path}", flush=True)
        return None
    return str(abs_path)


def declared_model_dir(ship) -> Optional[str]:
    """The BC-relative dirname of `ship`'s DECLARED high-LOD model
    (`GetShipStats()["FilenameHigh"]`), e.g.
    "data/Models/Ships/BirdOfPrey/BirdOfPrey.nif" -> "data/Models/Ships/BirdOfPrey".

    Used to resolve a class's `Masks/` folder for hull decals beside the
    path the ship SCRIPT declares, rather than `_ship_nif_path`'s resolved
    absolute path -- a mod-supplied model can resolve outside `game_root()`
    entirely (no `.relative_to(game_root())` is possible for it), but its
    declared `FilenameHigh` string is still BC-relative and posix. Never
    raises; any fault in the script lookup (see `_ship_stats`) or a missing
    'FilenameHigh' returns None.
    """
    rel = declared_model_rel(ship)
    if rel is None:
        return None
    try:
        return PurePosixPath(rel).parent.as_posix()
    except Exception:
        return None


def declared_model_rel(ship) -> Optional[str]:
    """`ship`'s DECLARED high-LOD model file (`GetShipStats()["FilenameHigh"]`)
    as a posix, game-root-relative path, e.g.
    "data/Models/Ships/BirdOfPrey/BirdOfPrey.nif" -- what the SPV Decals pane
    hands `decals_writer.decals_target_path` (which needs the FILE: a mod
    owns a class only if it supplies the model itself). Backslashes (a
    Windows-authored script) become forward slashes. Never raises; None on
    any script-lookup fault or a missing 'FilenameHigh'."""
    stats = _ship_stats(ship)
    if stats is None:
        return None
    rel = stats.get("FilenameHigh")
    if not rel:
        return None
    try:
        return str(rel).replace("\\", "/")
    except Exception:
        return None


# BC texture-detail tier subfolder. The original engine's texture-directory
# composer (FUN_0044f4a0 @ 0x0044f4a0) suffixes every search dir with a tier
# picked from the graphics texture-detail option (DAT_0098061c: 0->Low,
# 1->Medium, 2->High). We have no such option plumbed yet, so we pin the best
# tier; wire this to a real setting when texture-detail is exposed.
_TEXTURE_TIER = "High"


def _ship_texture_share_path(ship) -> str:
    """The ship class's SetTextureSharePath value (relative), or BC's default
    third-arg 'data/Models/SharedTextures' when the ship's script / LOD model
    can't be resolved.

    SetTextureSharePath is recorded on the class's LODModel (keyed by the ship
    stats' "Name"); BC's FUN_0044f4a0 folds it into the texture search set.
    """
    default = "data/Models/SharedTextures"
    try:
        script_name = ship.GetScript()
        if not script_name:
            return default
        mod = importlib.import_module(script_name)
        name = mod.GetShipStats().get("Name")
    except Exception:
        return default
    if not name:
        return default
    import App
    # BC ship scripts record SetTextureSharePath inside their LoadModel(); our
    # engine loads NIFs itself and never calls LoadModel, so the LODModel (and
    # its share path) is usually unregistered at realize time. Trigger the
    # script's own LoadModel once to record it — guarded by Contains(), so it's
    # idempotent, and our LODModel.Load is headless bookkeeping (no NIF I/O).
    if not App.g_kLODModelManager.Contains(name):
        loader = getattr(mod, "LoadModel", None)
        if callable(loader):
            try:
                loader()
            except Exception as e:
                dev_mode.log_swallowed("LoadModel for texture share path", e)
    lod = App.g_kLODModelManager.Get(name)
    share = getattr(lod, "texture_share_path", None) if lod is not None else None
    return share or default


def _ship_texture_search(nif_path, ship) -> list[str]:
    """Texture search dirs for a ship, faithful to BC's FUN_0044f4a0.

    The original composes ``[ <NIFdir>/<tier> , <shareOverride>/<tier> ]``
    where <shareOverride> is the class's SetTextureSharePath value (default
    ``data/Models/SharedTextures``) and <tier> is the graphics texture-detail
    level. Honouring the per-class share path is what makes non-Federation
    hulls render: without it (Cardassian ``CardShips``, Klingon ``KlingShips``,
    …) the native model builder's *primary*-texture ``resolve()`` throws
    ``TextureNotFound`` and the whole ship is skipped — invisible, GetRadius()
    == 0, targeting reticle collapsed to a point.

    The NIF's OWN directory is searched too, immediately after its tiered
    subdirectory. Community ship mods have kept their textures loose beside
    the .NIF for twenty years and stbc.exe loads them, so the bare directory
    is a real search location — our reconstruction of FUN_0044f4a0 simply
    did not capture it, and a reconstruction that omits a fallback is exactly
    what silently breaks content the original handled. Without it such a ship
    resolves nothing: model_build catches the TextureNotFound, substitutes its
    magenta checkerboard, and the hull renders as a blown-out magenta
    silhouette rather than failing loudly.

    Order is load-bearing. ``<NIFdir>/<tier>`` stays FIRST so a properly
    tiered ship still honours the texture-detail setting; the bare directory
    comes next, before the shared dirs, so a ship's own texture wins over a
    same-named file in SharedTextures.

    The legacy Federation shared dirs are appended as harmless trailing
    fallbacks so anything that previously resolved through them still does.
    """
    tier = _TEXTURE_TIER
    share = _ship_texture_share_path(ship)
    # Project replacements for the NIF's own folder must precede it, or the
    # stock file of the same name wins. Only reachable when the NIF sits under
    # the game root; a mod-supplied NIF has no game-relative folder to match.
    from engine import mods as _mods
    nif_dir = Path(nif_path).parent
    try:
        nif_rel = nif_dir.relative_to(_paths.game_root()).as_posix()
    except ValueError:
        nif_rel = None
    own_replacements = [] if nif_rel is None else [
        str(p) for rel in (f"{nif_rel}/{tier}", nif_rel)
        for p in _mods.replacements().dirs_for(rel)]
    return [
        *own_replacements,
        str(Path(nif_path).parent / tier),
        str(Path(nif_path).parent),
        *[str(p) for p in _paths.game_asset_dirs(f"{share}/{tier}")],
        *[str(p) for p in _paths.game_asset_dirs(DEFAULT_TEXTURE_SEARCH)],
        *[str(p) for p in _paths.game_asset_dirs(
            "data/Models/SharedTextures/FedBases/High")],
    ]


def _ship_texture_replacements(ship):
    """BC ReplaceTexture swaps queued for `ship` (Federation registry / hull
    name), as `[(old_substring, new_abs_path), ...]`, or None when none are
    pending. Passed to renderer.load_model to bake a per-registry model variant.
    """
    from engine.appc import registry_texture
    reps = registry_texture.replacements_for(ship)
    return reps or None


# nif_path values already warned about (Exception, not the routine
# unresolvable-declared-model-dir case below) this process lifetime -- a
# ship that keeps reloading every frame must not spam stderr.
_ship_decals_warned: set = set()


def _ship_decals(ship, nif_path, reps):
    """Registry-mask decal list for a ship's model load
    (`hull_decals.decals_for`), or `[]` when `ship`'s declared model path
    can't be resolved (`declared_model_dir`), no registry was queued
    (neither an "ID" swap nor a `decals.json` `default_registry`), or
    anything else about resolving the decal list fails. This must never
    abort `realize_set_objects`' loop over every other ship in the set --
    `hull_decals.decals_for` already catches its own faults (spec S5), but
    this is the backstop for anything it doesn't (a future regression
    inside it, or in `declared_model_dir` / `resolve_registry` here).

    `nif_path` is kept only as the warn-once dedupe key; the decal
    resolution itself uses `declared_model_dir(ship)`, not `nif_path` --
    see that function's docstring for why (mod-model NIFs resolve outside
    `game_root()`, but the ship's DECLARED path is still BC-relative).

    The `decals.json` doc is loaded once here (`hull_decals.load_decals_doc`)
    so `resolve_registry` can see its optional `default_registry` before a
    registry is known; `hull_decals.decals_for` re-reads the same file for
    the placement list. The warn-once ledger means a parse/format fault
    only ever prints once even though the file is read twice.
    """
    from engine.appc import hull_decals
    try:
        nif_rel_dir = declared_model_dir(ship)
        if nif_rel_dir is None:
            return []
        doc = hull_decals.load_decals_doc(nif_rel_dir)
        registry = hull_decals.resolve_registry(reps or [], doc)
        return hull_decals.decals_for(nif_rel_dir, registry)
    except Exception as e:
        if nif_path not in _ship_decals_warned:
            _ship_decals_warned.add(nif_path)
            print(f"[host_loop] _ship_decals({nif_path!r}) raised "
                  f"{type(e).__name__}: {e}; skipping decals", flush=True)
        return []


def _ship_model_source(ship, nif_path: str) -> tuple:
    """(model path, load scale) for a ship: the rock catalogue's pick for a
    stock BC asteroid NIF (engine/rocks/catalogue.py), else (nif_path, 1.0).
    Never blocks spawn -- any catalogue fault falls back to the stock NIF."""
    from engine.rocks import catalogue as rock_catalogue
    try:
        return rock_catalogue.ship_model_source(ship.GetName(), nif_path)
    except Exception as e:
        dev_mode.log_swallowed("rock catalogue redirect", e)
        return nif_path, 1.0


def _rock_model_override(ship):
    """(model path, load scale) for a script-less rock (RockClass_Create /
    DamageableObject_Create, engine/rocks/rock.py), else None -- the ship
    then realises from its script's NIF as before. Never blocks spawn."""
    from engine.rocks.rock import rock_model_override
    try:
        return rock_model_override(ship)
    except Exception as e:
        dev_mode.log_swallowed("rock model override", e)
        return None


_rock_fallback_warned: set = set()


def _warn_rock_fallback(model_path, nif_path, exc: BaseException) -> None:
    """One stderr line per catalogue model path whose load failed; the caller
    then retries the stock NIF (the fallback `_ship_model_source` promises)."""
    if model_path in _rock_fallback_warned:
        return
    _rock_fallback_warned.add(model_path)
    print(f"[host_loop] rock catalogue: load_model({model_path}) raised "
          f"{type(exc).__name__}: {exc}; falling back to stock {nif_path}",
          file=sys.stderr, flush=True)


def _ship_load_key(nif_path, reps, decals=None, scale: float = 1.0):
    """Model-cache key for a ship load. Bare NIF path when no registry swap,
    no decals and no rock-catalogue scale (byte-identical to the legacy key,
    so non-fed ships + planets are unaffected); NIF path + a stable registry
    suffix otherwise, so two hulls of the same class with DIFFERENT
    registries don't collapse onto one handle.

    `scale != 1.0` appends `#s=<scale %.6g>` to the string key before reps
    and decals are folded in -- the same suffix `Model::source` uses on the
    native side (native/src/renderer -- see catalogue.py's `load_scale`), so
    two catalogue rocks picked for stock NIFs of different sizes (e.g.
    asteroid1.nif vs asteroid3.nif) never collapse onto one cached handle
    even when they share the same underlying rock.

    With decals the key becomes a hashable tuple `(str_key, "decals",
    specs)` carrying EVERY element of every spec -- shape, origin, axes,
    normal, depth AND mask path, floats included -- not just the mask.
    `HostController.nif_to_handle` survives mission swaps, so a key blind to
    geometry would hand a ship reloaded after an SPV placement edit + save
    the stale handle with the OLD placement baked in (SPV decal-editing
    spec S3: "on the ship's next load, the baked list matches"). The native
    AssetCache key folds the same geometry in (cache.cc decals_key).
    """
    key = nif_path
    if scale != 1.0:
        key += f"#s={scale:.6g}"
    if reps:
        key += "|" + ";".join(f"{old}={new}" for old, new in reps)
    if decals:
        return (key, "decals",
                tuple(tuple(tuple(e) if isinstance(e, (list, tuple)) else e
                            for e in spec)
                      for spec in decals))
    return key


def _resolve_active_set(player):
    """Return the SetClass whose lights & backdrops apply to the rendered
    scene. Order:
      1. g_kSetManager.get_explicit_rendered_set() — set explicitly via
         MissionLib.MakeRenderedSet during scene transitions.
      2. The set containing the player ship — Phase 1 fallback.
      3. None — caller falls through to per-system defaults
         (lighting only; backdrops simply absent).

    Considers both _lights and _backdrops when deciding whether a set
    is 'live' so backdrop-only sets (rare but legal) are picked up.

    The bridge set is never the answer: this is the EXTERIOR view's set, and
    the bridge's own lighting has its own path (_aggregate_bridge_lights).
    Cutscenes end with ChangeRenderedSet("bridge") (E2M0.py:1924); the bridge
    has a light but no backdrops, so honouring it blanked the space sky and
    lit the ship with the bridge light until the next warp.
    """
    import App
    from engine.appc.bridge_set import BridgeSet
    rendered = App.g_kSetManager.get_explicit_rendered_set()
    if rendered is not None and (
        isinstance(rendered, BridgeSet) or rendered.GetName() == "bridge"
    ):
        rendered = None
    if rendered is not None and (
        getattr(rendered, "_lights", None) or
        getattr(rendered, "_backdrops", None)
    ):
        return rendered
    if player is not None:
        # The sets holding the player come from the set index (its entries
        # mirror every `_objects`, LEAVING ones included), not a walk of
        # every member (native App layer Stage 4c Task 6; our design). Still
        # tested in _sets order: the first holding lit set wins.
        from engine.appc import set_index
        held = set_index.held_sets(player)
        if held:
            for s in App.g_kSetManager._sets.values():
                if any(h is s for h in held):
                    if (getattr(s, "_lights", None) or
                        getattr(s, "_backdrops", None)):
                        return s
    return None


# Back-compat alias — existing lighting tests reference this name.
_resolve_active_lighting_set = _resolve_active_set


def _aggregate_lights(pSet, player=None):
    """Thin wrapper over engine.appc.lights.aggregate_for_renderer that
    plugs in this module's DEFAULT_AMBIENT / DEFAULT_DIRECTIONALS. Kept
    as a private symbol so existing tests and call sites don't have to
    juggle the defaults at every call site.

    With a `player` in a MAPPED region, the key light is re-aimed from the
    system's star and takes the star's colour at BC's authored brightness
    (engine/systems/star_light.py). Recomputed every call, so it stays
    correct anywhere in the system, mid-dash included. Unmapped sets and
    player=None are exactly BC's lights."""
    from engine.appc.lights import aggregate_for_renderer
    from engine.systems import star_light
    ambient, directionals = aggregate_for_renderer(
        pSet, DEFAULT_AMBIENT, DEFAULT_DIRECTIONALS)
    if player is not None and pSet is not None:
        directionals = star_light.for_player(pSet, player, directionals)
    return ambient, directionals


def _aggregate_bridge_lights():
    """Wrapper over aggregate_bridge_for_renderer plugging in this
    module's DEFAULT_AMBIENT / DEFAULT_DIRECTIONALS as the no-bridge-set
    fallback. Mirrors _aggregate_lights's relationship with the space
    aggregator."""
    from engine.appc.lights import aggregate_bridge_for_renderer
    return aggregate_bridge_for_renderer(DEFAULT_AMBIENT, DEFAULT_DIRECTIONALS)


def _authored_backdrops(pSet):
    """Stock-BC backdrops: this set's authored BackdropSphere objects."""
    from engine.appc.backdrops import aggregate_for_renderer
    return aggregate_for_renderer(pSet, _paths.game_root())


def _aggregate_backdrops(pSet):
    """Backdrop descriptors for the active set.

    Procedural toggle ON  -> map-driven sky (the sector model projected from
    this system's vantage), falling back to authored backdrops if the system
    is unmapped. Toggle OFF -> stock BC (authored backdrops).
    """
    name = pSet.GetName() if pSet is not None else None
    if r.procedural_sky_enabled():
        from engine.appc import sky_projection as sp
        model = sp.load_sector_model()
        vantage = sp.vantage_for_set(pSet, model)
        if vantage is not None:
            return sp.project_sky(vantage, model)
    return _authored_backdrops(pSet)


# BC's universal NIF→world scale.  Sourced from BC's ModelPropertyEditor
# preview default (sdk/Tools/ModelPropertyEditor/modelpropertyeditor.reg →
# HKCU\Software\Totally Games\ModelPropertyEditor\Options\ModelScale =
# 0x3C23D70A = 0.01).  Empirical calibration against the Galaxy lands at
# ~0.0102 -- within ~2% of the MPE preview scale, treated as authoring
# noise.  The constant is flat across ship classes: GetRadius() is a
# *gameplay* value (splash damage, AI threat range) and is NOT a
# rendering input.  See research doc Bug E for the prior incorrect
# derivation that this replaces.
BC_MODEL_SCALE = 0.01


def _model_extent_from_aabb(center: tuple, half_extents: tuple) -> float:
    """Outer model-space radius for a NIF: |center| + |half_extents|.
    Conservative upper bound on the maximum vertex distance from origin.
    Used as the divisor in the per-ship natural scale (load-time)."""
    cx, cy, cz = center
    hx, hy, hz = half_extents
    return _math.sqrt(cx*cx + cy*cy + cz*cz) + _math.sqrt(hx*hx + hy*hy + hz*hz)


def _cache_shield_hull_box(ship, center: tuple, half_extents: tuple) -> None:
    """Cache the ship's hull AABB on the ship for shield-face selection.

    `combat._shield_face_from_hit_point` needs the hull's proportions to decide
    which shield face a world hit point belongs to: comparing raw body-frame
    components applies a 45° cone to a hull that is 4-8x longer than it is
    tall, so dorsal/ventral hits get billed to FRONT/REAR/LEFT/RIGHT. It also
    needs the AABB CENTRE, because a model origin that sits off-centre (real
    on the Sovereign and Keldon) inverts the dorsal/ventral call near the
    mid-plane. This is the same AABB the renderer centres the shield bubble on
    (`engine/shields.register_ship_shield` -> `shield_pass.cc`), so the
    gameplay face and the drawn bubble now share one reference frame.

    Stored in world units at `GetScale() == 1` (i.e. NIF units x
    BC_MODEL_SCALE, the flat NIF->world factor `_ship_world_matrix` uses);
    `combat._hull_box_for` re-applies the ship's current `GetScale()`.

    Best-effort: a failure here only costs face-selection accuracy, so it must
    never block spawning the instance.
    """
    s = BC_MODEL_SCALE
    ship._shield_hull_box = (
        (center[0] * s, center[1] * s, center[2] * s),
        (half_extents[0] * s, half_extents[1] * s, half_extents[2] * s),
    )


def _model_sphere_radius_from_aabb(center: tuple, half_extents: tuple) -> float:
    """Bounding-sphere radius of a NIF whose geometry is an origin-centred
    sphere — the largest single-axis half-extent, which equals that sphere's
    radius (and the NIF's authored bound_radius).

    This is the correct divisor for planet/moon render scaling: BC computes
    render_scale = base radius / NIF_bound_radius, so the model draws at
    exactly the base radius in game units (GetBaseRadius(); GetRadius() is
    that times GetScale(), 1 for a planet). `_model_extent_from_aabb` returns the AABB
    *corner* distance instead (|half| = R·√3 for a sphere), which is ~1.73×
    too large and shrinks the planet to its base radius/√3. See
    docs/reference/instrumented_experiments/2026-07-07-planet-render-scale.md.

    All stock planet/moon NIFs are origin-centred spheres, so max-half-extent
    is exact here; it is not a general model radius."""
    hx, hy, hz = half_extents
    return max(abs(hx), abs(hy), abs(hz))


def _seed_ship_radius(ship, extent: float, sphere_radius: float) -> None:
    """Seed a gameplay GetRadius() (model units -> GU at BC_MODEL_SCALE) for a
    ship that lacks one -- camera-follow distance, AI threat range, splash,
    collisions. Leaves an authored (> 0) radius alone.

    A ship gets the AABB corner distance (`extent`): its hull sits well inside
    that, which collisions' COLLISION_RADIUS_SCALE compensates for. A ROCK
    gets its bounding-sphere radius (`sphere_radius`, the planets' divisor,
    _model_sphere_radius_from_aabb): its sphere IS its surface, collisions
    apply no shrink to it, and the corner distance is ~1.7x too big for a
    roughly spherical mesh. Both are written as the BASE radius (SetRadius /
    GetBaseRadius()), at GetScale() == 1; GetRadius() is that times the live
    scale (collisions.world_radius)."""
    if ship.GetBaseRadius() > 0.0:
        return
    from engine.rocks.rock import is_rock
    r = sphere_radius if is_rock(ship) else extent
    try:
        ship.SetRadius(r * BC_MODEL_SCALE)
    except Exception as _e:
        dev_mode.log_swallowed("realize ship.SetRadius fallback", _e)


def _rot_determinant(rot) -> float:
    """3x3 determinant of a row-major BC TGMatrix3."""
    return (rot.m00 * (rot.m11*rot.m22 - rot.m12*rot.m21)
          - rot.m01 * (rot.m10*rot.m22 - rot.m12*rot.m20)
          + rot.m02 * (rot.m10*rot.m21 - rot.m11*rot.m20))


def _world_matrix_from(loc, rot, s: float) -> list:
    """Row-major TRS mat4 from an explicit (loc, rot) and combined scale s.

    Shared by _ship_world_matrix, _apply_live_world_transform's fallback, and
    the render interpolation path. Its C++ twin — the one the renderer uses for
    store-bound instances — is dauntless::compose_world_matrix
    (native/src/transforms/src/transform_store.cc); change one, change both.

    Right-handed convention (post un-mirror, 2026-06-18): the rotation goes to
    the GPU untouched. The previous determinant-normalization X-flip — which
    negated body-X when det(rot) > 0 to force det < 0 under glFrontFace(GL_CW) —
    REFLECTED every ship, the cause of the mirrored hull registry text. It is
    removed in concert with AlignToVectors (now right-handed) and pipeline.cc
    (now glFrontFace(GL_CCW)). See docs/superpowers/plans/2026-06-18-render-
    handedness-unmirror.md.
    """
    return [
        rot.m00*s, rot.m01*s, rot.m02*s, loc.x,
        rot.m10*s, rot.m11*s, rot.m12*s, loc.y,
        rot.m20*s, rot.m21*s, rot.m22*s, loc.z,
        0.0,       0.0,       0.0,       1.0,
    ]


def _rim_strength_for(ship) -> float:
    """Fresnel rim intensity for a ship instance: the hardpoint stats'
    'SpecularCoef' when authored (captured by ShipClass.SetSpecularKs via
    loadspacehelper), else DEFAULT_RIM_STRENGTH."""
    from engine.renderer import DEFAULT_RIM_STRENGTH
    try:
        ks = ship.GetSpecularKs()
        if ks is not None:
            return float(ks)
    except Exception as _e:
        dev_mode.log_swallowed("rim GetSpecularKs probe", _e)
    return DEFAULT_RIM_STRENGTH


def _ship_world_matrix(ship, natural_scale: float) -> list:
    """Row-major TRS mat4 for a ship.

    Two-layer scaling:
      natural_scale  — load-time base radius / NIF_extent, makes the rendered
                       outer radius match the base radius by default.
      ship.GetScale()— per-frame multiplier applied by SDK scripts
                       (DockWithStarbase, asteroid systems, etc.).

    BC's TGMatrix3 is column-vector (cols = body axes in world; see
    CLAUDE.md ↦ "Rotation matrix convention"). The OpenGL shader's
    u_model is also column-vector, so the rotation is sent directly —
    no transpose.

    Right-handed convention (2026-06-18 un-mirror): the rotation is drawn
    directly with NO reflection. AlignToVectors now builds right = forward × up
    (det = +1) and pipeline.cc uses glFrontFace(GL_CCW), so every ship reaches
    the GPU true-handed — the hull is no longer mirror-imaged. The previous
    determinant-normalization X-flip (which forced det < 0 for the old GL_CW
    state) was removed from _world_matrix_from. See docs/superpowers/plans/
    2026-06-18-render-handedness-unmirror.md.
    """
    loc = ship.GetWorldLocation()
    rot = ship.GetWorldRotation()
    try:
        py_scale = float(ship.GetScale())
    except Exception:
        py_scale = 1.0
    s = natural_scale * py_scale
    return _world_matrix_from(loc, rot, s)


def _bind_store_transform(session, obj, iid, scale: float) -> bool:
    """Bind render instance `iid` to `obj`'s transform-store slot at `scale`.

    Returns True when the instance is bound: the renderer then composes its
    world matrix from the store in C++ every frame and the caller must NOT
    push a matrix (the sweep at the top of frame() would overwrite it anyway).
    False means there is no native instance to bind — headless, or a test
    double's plain-int iid — and the caller must fall back to the explicit
    matrix path.

    Re-binds only when the (instance, slot, scale) triple actually changes, so
    the steady state is one dict lookup per object per frame rather than a
    boundary crossing. `GetScale()` is a live Python attribute read, which is
    why scale can be re-checked cheaply.
    """
    handle = getattr(obj, "_xform", None)
    if handle is None:          # not a store-backed ObjectClass
        return False
    want = (iid, handle[0], handle[1], scale)
    if session.slot_bindings.get(obj) == want:
        return True
    if not host_io.set_instance_transform_slot(iid, handle[0], handle[1], scale):
        session.slot_bindings.pop(obj, None)
        return False
    session.slot_bindings[obj] = want
    return True


def _apply_live_world_transform(renderer_, session, obj, iid,
                                natural_scale: float) -> None:
    """Point `iid` at `obj`'s LIVE world transform (no render interpolation).

    Prefers the store binding; falls back to pushing the same matrix
    `_world_matrix_from` would build. Same two-layer scaling as
    `_ship_world_matrix`: load-time natural_scale x the object's per-frame
    GetScale().
    """
    try:
        py_scale = float(obj.GetScale())
    except Exception:
        py_scale = 1.0
    s = natural_scale * py_scale
    if _bind_store_transform(session, obj, iid, s):
        return
    renderer_.set_world_transform(
        iid, _world_matrix_from(obj.GetWorldLocation(),
                                obj.GetWorldRotation(), s))


@dataclass
class MissionSession:
    """Per-mission scene state owned by HostController.

    Tracks the renderer instances created for the current mission so a
    swap can destroy them without re-deriving them from the SDK's set
    manager (which is itself about to be cleared).
    """
    mission_name: str
    # The OWNER of the Object rows' obj_iid (Stage 9+10 Task A1): each
    # mutation here writes the key's row (engine/core/tracked_instances.py),
    # and a new session's map takes over from the previous one.
    ship_instances:   dict[Any, int] = field(
        default_factory=lambda: TrackedInstances(owns_rows=True))
    # Subsystem glow-dimming controllers, keyed by render instance id.
    # Best-effort VFX; ships without the relevant subsystems get fewer regions.
    ship_glow_controllers: dict[int, Any] = field(default_factory=dict)
    # Body-frame light-emitter cache, keyed by render instance id — the
    # `_build_ship_emitter_cache(ship)` list consumed each frame by
    # `_build_emitter_light_render_data`. Best-effort VFX; ships with no
    # baked LightEmitter* fields simply get an empty/absent entry.
    # Running lights registered at spawn: render InstanceId -> blink phase (s).
    # Fed per frame by _push_running_lights (running-lights spec §4.3).
    ship_running_lights: dict[object, float] = field(default_factory=dict)
    # Running lights per render InstanceId: (rest specs, the list last sent,
    # the structure-part severed mask it was sent under), so a moving
    # articulated part -- or a structure severance changing the mask --
    # re-sends them (_resend_articulated_running_lights).
    ship_running_light_specs: dict[object, tuple] = field(default_factory=dict)
    ship_emitters: dict[object, list] = field(default_factory=dict)  # keyed by the renderer InstanceId (not int): the value is passed straight through as each light's instance_id
    planet_instances: dict[Any, int] = field(default_factory=dict)
    # Per-planet natural_scale = base radius (GetBaseRadius()) / NIF_extent,
    # cached at load.
    # Ships share a single flat NIF→world scale (BC_MODEL_SCALE) so they
    # need no per-object cache; planets vary in size class and still use
    # the GetRadius-derived per-object scale.
    planet_natural_scale: dict[Any, float] = field(default_factory=dict)
    # Objects whose render instance is bound to their transform-store slot,
    # keyed by object: obj -> (iid, index, generation, scale). Purely a
    # re-bind guard — the binding itself lives on the native instance — so the
    # per-frame path can skip the boundary crossing when nothing changed.
    slot_bindings: dict[Any, tuple] = field(default_factory=dict)
    # Last self-illumination scale sent per ship instance id -- a re-push
    # guard like slot_bindings, so a steady hull costs no boundary crossing.
    emissive_scales: dict[Any, float] = field(default_factory=dict)
    # Last SIM source sent per ship instance id -- (index, generation, scale,
    # view_offset) -- a re-push guard like slot_bindings (_push_sim_source).
    sim_sources: dict[Any, tuple] = field(default_factory=dict)
    # Ship instance ids tracked + composed by the native interpolation buffer
    # -> whether each is drawn live (the manually flown player) -- a guard
    # like sim_sources (_set_interp_mode).
    interp_modes: dict[Any, bool] = field(default_factory=dict)
    # Last articulation pose PUSHED per render instance id -- a tuple of
    # per-part pose 6-tuples, one per rigged part -- a re-push guard only,
    # exactly like slot_bindings. The authoritative pose lives on the ship
    # (ShipClass._articulation_poses); this just stops a settled hull from
    # re-crossing into C++ every frame.
    ship_articulation: dict[Any, tuple] = field(default_factory=dict)
    # Ship instance ids the render scope has HIDDEN (out of the viewed frame
    # or past the draw distance; _reconcile_runtime_instances). Consulted by
    # every other per-frame visibility writer so none re-shows them.
    scope_hidden: set = field(default_factory=set)
    # Ship instance ids the warp-transit hide hid on the last
    # _sync_instance_transforms run (empty when not warping). Read by
    # _push_running_lights, whose pass ignores the visible flag.
    warp_hidden_iids: set = field(default_factory=set)
    # The system map's planets and moons (system-frames Plan 3 Task 4),
    # diffed each tick against celestial.draw_list(viewing_set()) by
    # _reconcile_celestial_instances. celestial_instances: body key -> iid;
    # celestial_placed: body key -> the CelestialBody last pushed, in
    # draw-list order (a body whose model failed to load is placed with no
    # instance, so it is warned about once per entry into view, not per tick).
    celestial_instances: dict[Any, Any] = field(default_factory=dict)
    celestial_placed: dict[Any, Any] = field(default_factory=dict)
    # key -> natural scale of its instance (radius_gu / model sphere radius),
    # so a reposition re-pushes the matrix without re-reading the model.
    celestial_scale: dict[Any, float] = field(default_factory=dict)
    player: Optional[Any] = None

    def teardown(self, renderer) -> None:
        from engine.planets import atmosphere as _atmosphere
        from engine.planets import surface as _surface
        for iid in list(self.ship_instances.values()):
            renderer.destroy_instance(iid)
            _forget_part_labels(iid)
            _nrf.forget_iid(iid)
        for iid in list(self.planet_instances.values()):
            renderer.destroy_instance(iid)
        for iid in list(self.celestial_instances.values()):
            renderer.destroy_instance(iid)
        _atmosphere.clear_live()
        _atmosphere.clear_requested()
        _surface.clear_live()
        self.celestial_instances.clear()
        self.celestial_placed.clear()
        self.celestial_scale.clear()
        self.ship_instances.clear()
        self.ship_glow_controllers.clear()
        self.ship_emitters.clear()
        self.ship_running_lights.clear()
        self.ship_running_light_specs.clear()
        self.ship_articulation.clear()
        self.scope_hidden.clear()
        self.warp_hidden_iids.clear()
        self.planet_instances.clear()
        self.planet_natural_scale.clear()
        # The bindings themselves died with the instances above; drop the
        # re-bind guard so a recycled object cannot look already-bound.
        self.slot_bindings.clear()
        self.emissive_scales.clear()
        self.sim_sources.clear()
        self.interp_modes.clear()
        self.player = None


def _iter_ships_in_set(pSet) -> Iterable:
    """Walk every ShipClass object held by a single set."""
    from engine.appc.ships import ShipClass
    for obj in _iter_set_objects(pSet):
        if isinstance(obj, ShipClass):
            yield obj


def _iter_planets_in_set(pSet) -> Iterable:
    """Walk every Planet (non-Sun) object held by a single set."""
    from engine.appc.planet import Planet, Sun
    for obj in _iter_set_objects(pSet):
        if isinstance(obj, Planet) and not isinstance(obj, Sun):
            yield obj


def _cache_ship_hull_pieces(ship, handle, r_, iid=None) -> None:
    """Cache the hull's individual pieces on `ship` for shape-aware collision
    and avoidance (engine.appc.hull_bounds). GetRadius() is one sphere round
    the whole model and so cannot express a CONCAVE hull: a ship in a
    starbase's docking bay sits well inside it while touching no structure,
    and a ship with no pieces is shoved off another hull long before the
    meshes can touch.

    `handle` is the MODEL handle (`model_bounds` reads geometry off it);
    `iid`, when given, is the render INSTANCE just created from that model --
    a DIFFERENT, incompatible opaque pybind type (model_nodes(handle) raises
    TypeError, it does not degrade to []). Passed through to
    `cache_hull_bound_spheres` so it can derive this leaf's per-part boxes
    (`articulation.part_boxes_for`) from `host_io.model_nodes(iid)` the first
    time any ship of this class realizes. Both call sites below call
    `create_instance` right after this, so `iid` is threaded in on a second,
    later call once it exists — see each call site.

    ONE helper for BOTH realize sites (realize_set_objects and
    _MissionLoader._realize_session). Live 2026-09-21 the second site had
    never called this: every ship realized through the mission controller
    collided as a 2x-inflated whole-body sphere (hull_piece_count == 0),
    so collision scuffs were zero-energy sphere kisses.

    Called DIRECTLY, not through a getattr guard. model_bounds is in
    engine.renderer's _REQUIRED_BINDINGS, so validate_bindings() already fails
    loudly at boot if it is missing -- an hasattr guard on top of that converts
    the loud failure into a silent one, which is how the feature first shipped
    inert (binding present on _h, absent from the facade's name table).
    """
    try:
        from engine.appc.hull_bounds import cache_hull_bound_spheres
        cache_hull_bound_spheres(ship, r_.model_bounds(handle), iid=iid)
    except Exception as _e:
        dev_mode.log_swallowed("realize hull bound spheres", _e)


def _prewarm_trace_accel(r_, handle) -> None:
    """Build the hull's ray-trace BVH at spawn rather than on its first trace
    in combat (perf-register SIG-039/040: 7.7 ms on a station). ONE helper for
    BOTH realize sites (realize_set_objects and _MissionLoader._realize_session).
    Best-effort: never block spawn."""
    try:
        with frame_profiler.scope("realize.trace_prewarm"):
            r_.prewarm_trace_accel(handle)
    except Exception as _e:
        dev_mode.log_swallowed("prewarm trace accel", _e)


def _prefetch_hull_damage_state(r_, handle) -> None:
    """Start the hull's damage-side worker loads at spawn: the fill volume
    decode (the interior's left-the-ship test), so the first cut never loads
    it synchronously, and the structure-part detection (severance's regions,
    layered damage phase 4 §2.2), so a hull can sever on its first hit. ONE
    helper for BOTH realize sites. Each is best-effort on its own: a renderer
    missing one (a stale .so) never blocks spawn or skips the other."""
    try:
        r_.prefetch_hull_fill(handle)
    except Exception as _e:
        dev_mode.log_swallowed("prefetch hull fill", _e)
    try:
        r_.prefetch_structure_parts(handle)
    except Exception as _e:
        dev_mode.log_swallowed("prefetch structure parts", _e)


def _mark_rigged(r_, iid, ship) -> None:
    """Flag a rigged ship's instance native-side (layered damage phase 4
    §2.1): at the identity pose its node overrides are empty, and the flag is
    what keeps a hit there on the part it struck. ONE helper for BOTH realize
    sites. Unrigged ships are never flagged. Best-effort: never block spawn."""
    try:
        from engine.appc import articulation
        if articulation.parts_for_ship(ship):
            r_.set_instance_rigged(iid, True)
    except Exception as _e:
        dev_mode.log_swallowed("flag rigged instance", _e)


def _push_sim_source(session, ship, iid, scale: float, view_offset) -> None:
    """Give `iid` its SIM source (phase 3a): `ship`'s transform-store slot,
    uniform `scale` (model scale x GetScale()) and VIEW offset (None = the
    viewed set). Gameplay point queries then read the simulation pose, not
    the drawn one. Sent only when the value changes; a ship with no store
    slot, or no native instance (headless, a plain-int iid), sends nothing."""
    handle = getattr(ship, "_xform", None)
    if handle is None:
        return
    off = (0.0, 0.0, 0.0) if view_offset is None else tuple(view_offset)
    want = (handle[0], handle[1], scale, off)
    last = session.sim_sources.get(iid)
    if last == want:
        return
    if host_io.set_instance_sim_source(iid, handle[0], handle[1], scale, off):
        session.sim_sources[iid] = want
        # Snapshots are keyed by iid: a new slot under a tracked iid must not
        # blend across the two objects' poses.
        if (last is not None and last[:2] != want[:2]
                and iid in session.interp_modes):
            host_io.interp_snap(iid)


def _mark_sim_source(session, ship, iid, model_scale: float) -> None:
    """Realize-time sim source for a new ship instance, so its first hit test
    already reads the sim pose. ONE helper for BOTH realize sites, right
    after _mark_rigged. Always pushes: a recycled iid must not look sourced."""
    session.sim_sources.pop(iid, None)
    _nrf.forget_iid(iid)
    try:
        _ps = float(ship.GetScale())
    except Exception:
        _ps = 1.0
    _push_sim_source(session, ship, iid, model_scale * _ps,
                     _frames.view_offset(_frames.containing_set(ship)))


def _runtime_ship_model_source(ship, *, verbose: bool = False):
    """(model_path, nif_path, model_scale) for `ship`, or None when it has no
    NIF. A rock-catalogue redirect's model_path differs from nif_path."""
    _override = _rock_model_override(ship)
    if _override is not None:
        model_path, model_scale = _override
        return model_path, model_path, model_scale
    nif_path = _ship_nif_path(ship, verbose=verbose)
    if nif_path is None:
        return None
    model_path, model_scale = _ship_model_source(ship, nif_path)
    return model_path, nif_path, model_scale


def _load_runtime_ship_model(ship, r_, *, verbose: bool = False):
    """Load `ship`'s model exactly as `realize_set_objects` does:
    `(handle, loaded_path, nif_path, model_scale)`, or None when it has no NIF
    or the load raises. `loaded_path`/`model_scale` are what actually loaded
    (a catalogue rock that fails falls back to its stock NIF at scale 1).

    ONE helper for realize_set_objects AND the Quick Battle radius seeder
    (`_MissionLoader._seed_quickbattle_ship_radius`), so the seeder's call is
    argument-identical to realisation's -- the native load_model dedupes on
    (path, replacements, decals, scale), and the realisation load then returns
    the seeder's handle instead of building the model a second time."""
    src = _runtime_ship_model_source(ship, verbose=verbose)
    if src is None:
        return None
    model_path, nif_path, model_scale = src
    load_kwargs = {"scale": model_scale} if model_scale != 1.0 else {}
    tex_search = _ship_texture_search(nif_path, ship)
    reps = _ship_texture_replacements(ship)
    decals = _ship_decals(ship, nif_path, reps)
    try:
        try:
            handle = r_.load_model(model_path, tex_search, reps,
                                    decals=decals or None, **load_kwargs)
        except Exception as e:
            if model_path == nif_path:
                raise
            # A catalogue rock that fails to load falls back to stock.
            _warn_rock_fallback(model_path, nif_path, e)
            handle = r_.load_model(nif_path, tex_search, reps,
                                    decals=decals or None)
            model_path, model_scale = nif_path, 1.0
    except Exception as e:
        if verbose:
            print(f"[host_loop]   realize: skip ship: load_model({nif_path}) "
                  f"raised: {type(e).__name__}: {e}", flush=True)
        return None
    return handle, model_path, nif_path, model_scale


def _extent_key(model_path: str, nif_path: str, model_scale: float) -> str:
    """HostController.nif_to_extent key: the NIF for a stock load, the picked
    model + its scale for a rock-catalogue redirect (two stock NIFs of
    different sizes can pick the SAME rock)."""
    return nif_path if model_scale == 1.0 else f"{model_path}#s={model_scale:.6g}"


def _warp_preload_deps(controller, r_) -> dict:
    """The `engine.warp_preload.Preload` deps, built when a warp begins its
    preload. Each loader is the SAME call realization makes on arrival, with
    the same arguments, so the arrival hits what the tunnel loaded: the
    native load_model dedupe for ships, controller's nif_to_handle for map
    bodies (`_reconcile_celestial_instances`' key)."""
    import App

    def ships(name):
        # Exactly the ships realize_set_objects would load: in the set, not
        # yet realized. The destination set may not exist until the swap.
        pSet = App.g_kSetManager.GetSet(name)
        if pSet is None:
            return []
        session = controller.session
        realized = session.ship_instances if session is not None else {}
        return [s for s in _iter_ships_in_set(pSet) if s not in realized]

    def load_ship(ship):
        loaded = _load_runtime_ship_model(ship, r_)
        if loaded is not None:
            from engine.appc import hull_volume as _hull_volume
            _hull_volume.prewarm_for_model(loaded[0])

    def planet_models(name):
        from engine.systems import resolve
        found = resolve.for_set(name)
        if found is None:
            return []
        return [b.appearance.model for b in found[0].bodies
                if b.orbits is not None]

    def load_planet(model):
        nif_path = _planet_model_path(model)
        if nif_path is not None:
            _load_planet_model(r_, nif_path, cache=controller)

    return dict(renderer=r_, haze_enabled=lambda: _system_nebula_gate(r_),
                planet_models=planet_models, load_planet=load_planet,
                ships=ships, load_ship=load_ship,
                atlases=bool(r_.far_enabled()))


def _warp_preload_ready() -> bool:
    """warp.py's preload_ready hook: no preload running is ready."""
    from engine import warp_preload
    p = warp_preload.active()
    return True if p is None else bool(p.ready())


def _warp_preload_hooks(controller, r_) -> dict:
    """The preload_* kwargs for warp.configure_warp_hooks."""
    from engine import warp_preload

    def begin(name):
        warp_preload.begin(name, **_warp_preload_deps(controller, r_))

    def replan():
        p = warp_preload.active()
        if p is not None:
            p.replan()

    def pending():
        p = warp_preload.active()
        return [] if p is None else p.pending()

    return dict(preload_begin=begin, preload_ready=_warp_preload_ready,
                preload_replan=replan, preload_end=warp_preload.end,
                preload_pending=pending)


def _step_warp_preload() -> None:
    """One step of the running warp preload, once per frame. A preload
    failure must never take the frame loop down."""
    from engine import warp_preload
    p = warp_preload.active()
    if p is None:
        return
    try:
        p.step()
    except Exception as e:
        dev_mode.log_swallowed("warp preload step", e)


def realize_set_objects(session, pSet, renderer, *, verbose: bool = False,
                        include_planets: bool = True,
                        ships: Optional[Iterable] = None) -> None:
    """Build render instances for ONE set's ships/planets mid-mission.

    `ships`, when given, restricts the ship pass to those ships (all of which
    are in `pSet`): `_reconcile_runtime_instances` passes only the ships inside
    the draw distance, so a far ship is never loaded just to be destroyed.

    A MAPPED set's Planet objects are never realized: the system map draws
    every body of a mapped frame (celestial.draw_list), so an instance of the
    set's own Planet would draw it twice.

    `include_planets=False` realizes the ships only, and skips the unmapped-
    realize alarm with them: the alarm guards the planet-radius cache, which a
    ships-only realize never fills. Used by `_reconcile_runtime_instances`'s
    no-player fallback for every set that is not being viewed.

    Mirrors the ship/planet instance-building loops in `_MissionLoader.load`,
    filtered to a single set and made idempotent: any object already present in
    `session.ship_instances` / `session.planet_instances` is skipped. That
    idempotency is how the warp spine reuses the player's instance (the player
    has been moved into the destination set before this runs) — its instance is
    neither rebuilt nor leaked.

    Texture-search lists and the two-layer scaling are taken directly from the
    loader; do not diverge or the realized instances stop matching load-time
    ones. Note `realize_set_objects` does not consult the controller-level
    nif_to_handle cache (it has no controller here); it loads per object, which
    is correct — the renderer dedupes identical NIFs internally.
    """
    if include_planets:
        from engine.systems import region_hooks
        region_hooks.check_realized(pSet)

    r_ = renderer

    for ship in (_iter_ships_in_set(pSet) if ships is None else ships):
        if ship in session.ship_instances:
            continue
        with frame_profiler.scope("realize.ship_model"):
            loaded = _load_runtime_ship_model(ship, r_, verbose=verbose)
        if loaded is None:
            continue
        handle, model_path, _nif_path, model_scale = loaded
        center, half_extents = r_.model_aabb(handle)
        _seed_ship_radius(ship, _model_extent_from_aabb(center, half_extents),
                          _model_sphere_radius_from_aabb(center, half_extents))
        iid = r_.create_instance(handle)
        # Far tier (far-tier plan Task 10): flag a rock by the model it
        # ACTUALLY loaded -- the stock NIF at 1.0 after a fallback.
        _far_tier.note_model(ship, model_path, model_scale)
        _cache_ship_hull_pieces(ship, handle, r_, iid=iid)
        r_.set_world_transform(iid, _ship_world_matrix(ship, BC_MODEL_SCALE))
        session.ship_instances[ship] = iid
        _prefetch_hull_damage_state(r_, handle)
        _prewarm_trace_accel(r_, handle)
        _mark_rigged(r_, iid, ship)
        _mark_sim_source(session, ship, iid, BC_MODEL_SCALE)
        _sync_ship_articulation(session, ship, iid)
        render_instances.register(ship, iid)
        # Fresnel rim applies to ship hulls only — planets share the opaque
        # shader and must stay rim-free (default ineligible).
        r_.set_rim_eligible(iid, True)
        r_.set_rim_strength(iid, _rim_strength_for(ship))
        from engine.rocks.rock import is_rock
        if is_rock(ship):
            r_.set_surface_rock(iid, True)

        # Subsystem glow dimming (best-effort VFX); never block spawn.
        try:
            from engine.appc.subsystem_glow import ShipGlowController
            session.ship_glow_controllers[iid] = ShipGlowController(r_, iid, ship)
        except Exception as _e:
            dev_mode.log_swallowed("realize ShipGlowController register", _e)

        # Subsystem-attached light emitters (best-effort VFX); never block
        # spawn. Body-frame cache consumed each frame by
        # _build_emitter_light_render_data.
        try:
            session.ship_emitters[iid] = _build_ship_emitter_cache(ship)
        except Exception as _e:
            dev_mode.log_swallowed("realize ship_emitters cache", _e)

        # Running lights (best-effort VFX); never block spawn.
        try:
            _register_running_lights(r_, session, ship, iid)
        except Exception as _e:
            dev_mode.log_swallowed("realize running lights", _e)

        # Shield render state. No-op for ships without a ShieldProperty.
        # The hull box is cached unconditionally (even for unshielded hulls) —
        # it costs nothing and keeps the two call sites symmetric.
        try:
            from engine.shields import register_ship_shield
            _cache_shield_hull_box(ship, center, half_extents)
            register_ship_shield(
                r_, instance_id=iid, ship=ship,
                aabb_center=center, aabb_half_extents=half_extents,
            )
        except Exception as e:
            if verbose:
                print(f"[host_loop]   realize: shield register skipped for ship: "
                      f"{type(e).__name__}: {e}", flush=True)

    if not include_planets:
        return
    from engine.systems import region_hooks
    if region_hooks.is_mapped(pSet):
        return
    for planet in _iter_planets_in_set(pSet):
        if planet in session.planet_instances:
            continue
        nif_path = _planet_nif_path(planet, verbose=verbose)
        if nif_path is None:
            continue
        loaded = _load_planet_model(r_, nif_path, verbose=verbose)
        if loaded is None:
            continue
        handle, extent, sphere_radius = loaded
        if planet.GetBaseRadius() <= 0.0:
            try:
                planet.SetRadius(extent * BC_MODEL_SCALE)
            except Exception as _e:
                dev_mode.log_swallowed("realize planet.SetRadius fallback", _e)
        radius = planet.GetBaseRadius()
        # Divide by the bound-sphere radius (BC's render_scale divisor), not the
        # AABB corner, so the planet draws at exactly its radius in game units.
        natural_scale = (radius / sphere_radius) if sphere_radius > 0.0 else 1.0
        iid = r_.create_instance(handle)
        _apply_planet_atmosphere(r_, iid, pSet.GetName(), planet.GetName(),
                                 nif_path)
        _apply_live_world_transform(r_, session, planet, iid, natural_scale)
        session.planet_instances[planet] = iid
        session.planet_natural_scale[planet] = natural_scale


def _forget_render_feed(ship, iid) -> None:
    """The ship left the render roster: the native render feed forgets its
    per-ship paths (keyed by id(), which a later object may reuse) and its
    instance's native state (item A's "last pushed", item B's glow state)."""
    _nrf.forget(ship)
    _nrf.forget_iid(iid)


def teardown_set_objects(session, pSet, renderer) -> None:
    """Destroy render instances for this set's REMAINING objects and forget them.

    The warp spine moves the player out of the source set before tearing down
    its render instances, so the player is no longer enumerated here and
    survives. Objects outside `pSet` are never touched."""
    for ship in list(_iter_ships_in_set(pSet)):
        iid = session.ship_instances.pop(ship, None)
        if iid is not None:
            renderer.destroy_instance(iid)
            # ship_glow_controllers is keyed by instance id.
            session.ship_glow_controllers.pop(iid, None)
            # Same for the articulation re-push guard: a recycled iid must not
            # look already-posed, or a re-realized BoP would render its wings
            # at the static pose until its deflection next CHANGED.
            session.ship_articulation.pop(iid, None)
            session.scope_hidden.discard(iid)
            # Per-iid light caches (emitter lights, running lights): a
            # recycled iid must not inherit a destroyed hull's lights.
            session.ship_emitters.pop(iid, None)
            session.ship_running_lights.pop(iid, None)
            session.ship_running_light_specs.pop(iid, None)
            _forget_part_labels(iid)
            # The transform-slot binding died with the instance; drop the
            # re-bind guard so a re-realized object binds afresh.
            session.slot_bindings.pop(ship, None)
            _forget_render_feed(ship, iid)
    from engine.planets import atmosphere as _atmosphere
    from engine.planets import surface as _surface
    for planet in list(_iter_planets_in_set(pSet)):
        iid = session.planet_instances.pop(planet, None)
        if iid is not None:
            renderer.destroy_instance(iid)
            _atmosphere.forget_live(iid)
            _surface.forget_live(iid)
            session.planet_natural_scale.pop(planet, None)
            session.slot_bindings.pop(planet, None)
    # clear_live_for_set, NOT clear_live: the warp spine realizes the
    # DESTINATION set before tearing down the SOURCE set
    # (_WarpDepartAction/ChangeRenderedSetAction ordering below), so a
    # blanket clear here would wipe the destination's just-recorded planets.
    # Set-realized entries only: this region's celestial map bodies are
    # still drawn and forget themselves in _reconcile_celestial_instances.
    _atmosphere.clear_live_for_set(pSet.GetName())
    _surface.clear_live_for_set(pSet.GetName())


def _ensure_system_loaded(session) -> None:
    """Ask system_loader to load the CURRENT player's system's regions.

    Reads Game_GetCurrentGame().GetPlayer() -- the same accessor
    _reconcile_runtime_instances uses for its own player-identity check --
    never session.player. On a RecreatePlayer tick (QuickBattle's
    StartSimulation2, a reinforcement spawn that replaces the player)
    session.player is still the OLD ship until _reconcile_runtime_instances
    (which runs right after this call) updates it; reading session.player
    here would resolve last tick's set, one tick late, instead of the set
    the live player is actually in THIS tick.

    Best-effort plumbing, not gameplay logic: no game, no player, and any
    exception from the loader are all silent no-ops so a broken region map
    or missing player never breaks the tick.
    """
    if session is None:
        return
    try:
        game = Game_GetCurrentGame()
        player = game.GetPlayer() if game is not None else None
        if player is not None:
            from engine.systems import system_loader
            system_loader.ensure_loaded(player)
    except Exception as exc:  # noqa: BLE001 - best-effort per-tick plumbing
        dev_mode.log_swallowed("system_loader.ensure_loaded", exc)


def _cull_centre(view, player):
    """Where the ship draw-distance cull is measured from, in `view`'s
    coordinates, or None when there is nothing trustworthy to measure from.

    The camera eye, when it was noted while THIS set was viewed. An eye noted
    under another view is in that set's coordinates (a cutscene cut, a warp
    to another region or system): it is dropped -- reset, so the dynamic-light
    fade does not misjudge it either -- and the player's position in view
    coordinates stands in, as it does on the first tick after a load (no eye
    yet). No usable eye and no player in the viewed frame -> None."""
    global _last_camera_eye, _last_camera_eye_view
    if _last_camera_eye is not None and _last_camera_eye_view is view:
        return _last_camera_eye
    _last_camera_eye = None
    _last_camera_eye_view = None
    if player is None:
        return None
    return _frames.local_in(view, player)


def _set_scope_visible(session, renderer, ship, visible: bool) -> None:
    """Record `ship`'s render-scope visibility in `session.scope_hidden`
    (never calls the renderer). `session.scope_hidden` is the record
    `hull_visibility.flush` reads, so the hull is pushed there, with the other
    reasons, never here."""
    iid = session.ship_instances.get(ship)
    if iid is None:
        return
    hidden = session.scope_hidden
    if visible and iid in hidden:
        hidden.discard(iid)
    elif not visible and iid not in hidden:
        hidden.add(iid)


def _reconcile_runtime_instances(session, renderer, *,
                                 on_player_change=None,
                                 verbose: bool = False) -> None:
    """Reconcile renderer instances against the set's LIVE ship roster.

    Load-time realization (`_MissionLoader.load`) only realizes the ships that
    exist at mission load. Ships created at RUNTIME — QuickBattle's player ship
    (StartSimulation2 -> RecreatePlayer destroys+recreates the player) and
    reinforcement spawns in other missions — never get a render instance, and
    ships removed from the set leak their instance. This pass, run once per tick
    before `_sync_instance_transforms`, closes both gaps with a cheap set-diff
    over the live ship list:

      * ADDITIONS — any ship now in a set but not in `session.ship_instances` is
        realized via `realize_set_objects` (per-set, idempotent: it skips ships
        already realized, so re-running is a no-op and models are not reloaded).
      * REMOVALS — any ship in `session.ship_instances` no longer present in any
        set has its instance destroyed and is dropped from the dict (the same
        teardown `teardown_set_objects` does, but driven by the diff so it works
        for individual despawns, not just whole-set termination).
      * PLAYER/CAMERA — if `Game_GetCurrentGame().GetPlayer()` is a different
        object than `session.player` (identity change, e.g. RecreatePlayer's
        destroy+recreate), `session.player` is updated to the new ship and the
        `on_player_change` callback (if any) fires with the new player so the
        host can retarget the camera. The camera follows `session.player`, so
        updating it is the retarget.

    Steady state (every ship present at load, unchanged player) is a true no-op:
    no additions, no removals, callback not fired. This keeps existing missions
    byte-identical to the pre-reconciliation path.
    """
    import App

    # QuickBattle creates/recreates the player ship LATE (StartSimulation2 ->
    # RecreatePlayer destroy+recreate), so the rendered player often isn't the
    # one load_quickbattle saw. Apply the setup screen's named player ship
    # (registry + display name; BC's Federation "default NCC" when there is no
    # plan) just before the ADD loop realizes it, so its hull reads the chosen
    # name. NOT guarded on has_replacements: BC's MissionLib.CreatePlayerShip
    # itself queues the class's default NCC on every Federation player it
    # (re)creates, so that guard skipped every Fed player and the named ship
    # never applied. apply_player_identity is idempotent (last write wins per
    # texture slot), and runs only while the player is not yet realized.
    if session.mission_name == "QuickBattle":
        from engine.quickbattle import spawn as _qb_spawn
        _g = Game_GetCurrentGame()
        _p = _g.GetPlayer() if _g is not None else None
        if _p is not None and _p not in session.ship_instances:
            _qb_spawn.apply_player_identity(_p)

    # SCOPE (system-frames Plan 3 Task 3, Ruling 4). Entering a star system
    # loads all its regions (system_loader); a ship in Ona2 is as much in the
    # scene as one in Ona1, drawn at its position in the viewed set's
    # coordinates (_sync_instance_transforms). So:
    #   * KEPT: every ship in the PLAYER's frame or the VIEWED frame keeps its
    #     instance. A set in neither (a left-behind system, Starbase 12 once a
    #     cutscene there ends) is torn down below -- that is what keeps other
    #     systems' ships (the Serris2 Cardassians, the Vesuvi6 Facility) out.
    #   * VISIBLE: in the viewed frame AND within SHIP_DRAW_DISTANCE_GU of the
    #     cull centre (_cull_centre), with render_scope's hysteresis. Culling
    #     HIDES, never destroys: a destroyed instance loses its hull carve and
    #     decals. The player is never distance-culled, only hidden while a
    #     cutscene shows another frame.
    #   * REALIZED: a kept ship is realized only once it would be visible, so
    #     loading a system never loads every model in it.
    # With no usable cull centre (no eye for this view and no player in its
    # frame) no visibility decision is made this tick, and only the viewed
    # set's own ships are realized -- never every sibling region's.
    # Planets come only from the viewed set, and only when it is unmapped
    # (realize_set_objects). Idempotent: realize skips realized ships.
    #
    # When no set is viewed at all (no player, no explicit space rendered set)
    # fall back to the legacy all-sets reconcile -- for SHIPS; planets only
    # for the explicit rendered set. Since warp departure stopped deleting the
    # set you left, every left-behind region holds torn-down ships and would
    # otherwise leave ghost planets of unrelated systems in the scene.
    view = _frames.viewing_set()
    if view is not None:
        from engine.systems import render_scope
        game = Game_GetCurrentGame()
        cur_player = game.GetPlayer() if game is not None else None
        p_set = _frames.containing_set(cur_player)
        centre = _cull_centre(view, cur_player)
        hidden = session.scope_hidden
        live_ships = set()
        for pSet in App.g_kSetManager._sets.values():
            v_off = _frames.offset_between(view, pSet)
            in_player_frame = (p_set is not None and
                               _frames.offset_between(p_set, pSet) is not None)
            if v_off is None and not in_player_frame:
                continue
            to_realize = []
            decisions = []          # (ship, visible) to apply after realize
            for ship in _iter_ships_in_set(pSet):
                iid = session.ship_instances.get(ship)
                if ship is cur_player:
                    visible = v_off is not None
                elif v_off is None:
                    visible = False
                elif centre is None:
                    visible = None              # no decision this tick
                else:
                    loc = ship.GetWorldLocation()
                    visible = render_scope.within_draw_distance(
                        (loc.x + v_off[0], loc.y + v_off[1], loc.z + v_off[2]),
                        centre, shown=iid is not None and iid not in hidden)
                if iid is None:
                    if (ship is cur_player or visible
                            or (visible is None and pSet is view)):
                        to_realize.append(ship)
                        if visible is False:    # the player, off-frame
                            decisions.append((ship, False))
                    continue
                live_ships.add(ship)
                if visible is not None:
                    decisions.append((ship, visible))
            if to_realize:
                realize_set_objects(session, pSet, renderer, verbose=verbose,
                                    include_planets=pSet is view,
                                    ships=to_realize)
                live_ships.update(s_ for s_ in to_realize
                                  if s_ in session.ship_instances)
            for ship, visible in decisions:
                _set_scope_visible(session, renderer, ship, visible)
    else:
        viewed = App.g_kSetManager.get_explicit_rendered_set()
        live_ships = set()
        for pSet in App.g_kSetManager._sets.values():
            set_ships = list(_iter_ships_in_set(pSet))
            live_ships.update(set_ships)
            if any(ship not in session.ship_instances for ship in set_ships):
                realize_set_objects(session, pSet, renderer, verbose=verbose,
                                    include_planets=pSet is viewed)

    # REMOVALS: any realized ship not in the live (kept) roster is destroyed
    # and forgotten — covers despawns and ships whose set left both the
    # player's and the viewed frame. A ship merely out of range is HIDDEN
    # above, never removed here.
    for ship in list(session.ship_instances.keys()):
        if ship not in live_ships:
            iid = session.ship_instances.pop(ship, None)
            if iid is not None:
                renderer.destroy_instance(iid)
                # The per-instance records keyed by the dead iid (the same
                # set teardown_set_objects drops): a recycled iid must not
                # inherit them.
                session.ship_glow_controllers.pop(iid, None)
                session.ship_articulation.pop(iid, None)
                session.ship_emitters.pop(iid, None)
                session.ship_running_lights.pop(iid, None)
                session.ship_running_light_specs.pop(iid, None)
                _forget_part_labels(iid)
                session.scope_hidden.discard(iid)
                # The transform-slot binding died with the instance.
                session.slot_bindings.pop(ship, None)
                _forget_render_feed(ship, iid)

    # PLAYER/CAMERA: detect a player identity change (covers RecreatePlayer).
    _sync_player_identity(session, on_player_change)


def _sync_player_identity(session, on_player_change=None) -> None:
    """Point session.player at the game's current player, firing
    `on_player_change` once when the identity changed (RecreatePlayer's
    destroy+recreate). A no-op when unchanged, and when there is no game or no
    player yet.

    The scene reconcile's player tail, split out because the reconcile runs
    AFTER the sim. The host loop also calls it twice before that, in
    _run_frame_sim (system-frames Plan 3, Ruling 11; native motion phase 4,
    ruling 2): at frame start, so a frame-start RecreatePlayer (QuickBattle's
    preload-done spawn) has input, the fire keys and the frame's whole ticks
    drive the new ship rather than the destroyed one; and after the ticks,
    so a RecreatePlayer inside a tick (an SDK timer) reaches the post-tick
    pass (sensor contacts, crew prompts, dash, hand-off) that same frame.
    Inside the ticks combat keeps the frame-start player, which it uses only
    for the render push (the host passes push_render_data=False). Order
    guarded by tests/host/test_scene_reconcile_ordering.py and
    tests/integration/test_whole_ticks.py."""
    game = Game_GetCurrentGame()
    new_player = game.GetPlayer() if game is not None else None
    if new_player is not None and new_player is not session.player:
        if session.player is not None:
            # The ship swapped away from is no longer ticked as the player:
            # end its dash here, or it dashes (and glows) forever.
            from engine.appc import dash
            dash.abandon(session.player)
        session.player = new_player
        if on_player_change is not None:
            on_player_change(new_player)


# _ChaseCamera.set_ship_radius's floor clamp (engine/cameras/chase.py) --
# the value the chase/tracking cameras are left with when seeded from an
# unrealized ship's GetRadius() == 0.
_UNKNOWN_SHIP_RADIUS = 1e-6


def _reconcile_camera_radius(director, player) -> None:
    """Keep the chase/tracking cameras' ship-radius framing in sync with the
    player's actual GetRadius(), once it is known.

    QuickBattle's RecreatePlayer creates the new player ship in the
    preload-done event, before ShipClass realization sets its radius (this
    module's `if ship.GetRadius() <= 0.0: ship.SetRadius(...)`), which runs
    later in the same frame's scene reconcile. _sync_player_identity's
    on_player_change callback (Ruling 11, pre-sim) therefore seeds the
    cameras from a radius of 0, which _ChaseCamera.set_ship_radius clamps to
    _UNKNOWN_SHIP_RADIUS -- putting the eye at the ship's centre, with
    nothing left to correct it once the ship is realized.

    Call every frame, after the scene reconcile: a no-op while the radius is
    still 0 or already matches the cameras' cached value (a ship whose
    radius was already known at the swap is untouched -- no extra snap).
    Once the real radius appears, re-seed both cameras and snap exactly
    once for that identity change (the "was it the unknown floor" check IS
    the once -- a later frame's radius already matches and short-circuits
    above)."""
    if player is None:
        return
    radius = player.GetRadius()
    if radius <= 0.0 or radius == director.chase.ship_radius:
        return
    was_unknown = director.chase.ship_radius <= _UNKNOWN_SHIP_RADIUS
    director.chase.set_ship_radius(radius)
    director.tracking.set_ship_radius(radius)
    if was_unknown:
        director.snap()


def _celestial_matrix(body, natural_scale: float) -> list:
    # Identity rotation: the system map carries no orientation, so a stock
    # planet's scripted rotation is not reproduced on a map body.
    from engine.appc.math import TGMatrix3, TGPoint3
    return _world_matrix_from(TGPoint3(*body.position), TGMatrix3(),
                              natural_scale)


def _reconcile_celestial_instances(session, renderer, *, nif_cache=None,
                                   verbose: bool = False) -> None:
    """Make the celestial render instances equal the draw list of the viewed
    frame (system-frames Plan 3 Task 4). The draw list is the ONLY source of
    a mapped system's planets and moons -- realize_set_objects skips a mapped
    set's Planet objects.

      * new key      -> create (scale radius_gu / model bound-sphere radius)
                        and push its matrix with set_world_transform: a static
                        body, never bound to a transform-store slot,
      * vanished key -> destroy,
      * moved key    -> re-push (the view moved to a sibling region),
      * no change    -> one tuple compare, zero renderer calls.

    A body whose model does not resolve or load is skipped with a warning and
    remembered in celestial_placed, so it is not retried (or re-warned) while
    it stays in the draw list. Once the view leaves the system and comes back
    it is tried again -- and, still failing, warned again: one warning per
    entry into view, not per mission."""
    from engine.systems import celestial
    drawn = celestial.draw_list(_frames.viewing_set())
    placed = session.celestial_placed
    if tuple(placed.values()) == drawn:
        return
    instances = session.celestial_instances
    want = {b.key for b in drawn}
    from engine.planets import atmosphere as _atmosphere
    from engine.planets import surface as _surface
    for key in [k for k in placed if k not in want]:
        session.celestial_scale.pop(key, None)
        iid = instances.pop(key, None)
        if iid is not None:
            renderer.destroy_instance(iid)
            _atmosphere.forget_live(iid)
            _surface.forget_live(iid)
    new_placed = {}
    for body in drawn:
        new_placed[body.key] = body
        old = placed.get(body.key)
        if old == body:
            continue
        iid = instances.get(body.key)
        if iid is not None:
            renderer.set_world_transform(
                iid, _celestial_matrix(body, session.celestial_scale[body.key]))
            continue
        if old is not None:
            continue            # its model failed once; already warned
        nif_path = _planet_model_path(body.model, verbose=verbose)
        loaded = (_load_planet_model(renderer, nif_path, cache=nif_cache,
                                     verbose=verbose)
                  if nif_path is not None else None)
        if loaded is None:
            print(f"[systems] map body not drawn, no model: "
                  f"{'/'.join(str(k) for k in body.key)} ({body.model!r})",
                  flush=True)
            continue
        handle, _extent, sphere_radius = loaded
        # BC's render_scale divisor: the model's bound-sphere radius, so the
        # body draws at exactly radius_gu (as realize_set_objects' planets).
        scale = (body.radius_gu / sphere_radius) if sphere_radius > 0.0 else 1.0
        iid = renderer.create_instance(handle)
        _apply_planet_atmosphere(renderer, iid, body.key[1], body.name,
                                 body.model, source="celestial")
        instances[body.key] = iid
        session.celestial_scale[body.key] = scale
        renderer.set_world_transform(iid, _celestial_matrix(body, scale))
    session.celestial_placed = new_placed


# Mapped bodies a script has moved or resized, already warned about this
# mission: (set name, body name). Cleared on mission swap (and by the test
# suite's autouse reset).
_mapped_body_warned: set = set()


def _check_mapped_bodies_untouched(view) -> None:
    """Warn -- once per body per mission -- when a script has moved or
    resized one of the viewed mapped set's own Planet objects away from its
    map body (spec §4: logged loudly, not arbitrated). Changes nothing: the
    map keeps drawing the body where the map puts it."""
    from engine.systems import region_hooks, resolve
    if view is None or not region_hooks.is_mapped(view):
        return
    set_name = view.GetName()
    system = resolve.system_of(set_name)
    m = resolve.map_of(system) if system is not None else None
    region = m.region(set_name) if m is not None else None
    if region is None:
        return
    from engine.appc.planet import Planet, Sun
    from engine.systems.apply_map import _region_body
    for name in region.body_names:
        if (set_name, name) in _mapped_body_warned:
            continue
        obj = view.GetObject(name)
        if not isinstance(obj, Planet) or isinstance(obj, Sun):
            continue
        body = _region_body(m, name, region.set_name)
        if body is None:
            continue
        want = tuple(p - a for p, a in zip(body.position_gu, region.anchor_gu))
        loc = obj.GetWorldLocation()
        got = (loc.x, loc.y, loc.z)
        radius = float(obj.GetRadius())
        if (max(abs(g - w) for g, w in zip(got, want)) <= 1e-3
                and abs(radius - float(body.radius_gu)) <= 1e-3):
            continue
        _mapped_body_warned.add((set_name, name))
        print(f"[systems] mapped body moved by a script: {set_name}/{name} "
              f"at {got} r={radius:g}, map has {want} r={body.radius_gu:g} "
              f"-- drawn where the map puts it", flush=True)


def _reconcile_scene(session, renderer, *, nif_cache=None,
                     on_player_change=None, verbose: bool = False) -> None:
    """The frame's scene reconcile: load the player's system, then make the
    render instances match the VIEWED frame -- ship scope (keep / cull /
    hide), the map's bodies, and the mapped-body tripwire.

    Every piece reads frames.viewing_set(), so the host loop runs this AFTER
    the frame's sim section (which may warp the player or change the rendered
    set) and immediately before _sync_instance_transforms, the camera and
    _apply_render_origin -- all of which read the same view. Run before the
    sim, a frame that changed the view pushed map bodies in the OLD view's
    coordinates (Ona1 <-> Ona2 is ~50,000 GU) and culled against a stale view
    (system-frames Plan 3 final review I2; order guarded by
    tests/host/test_scene_reconcile_ordering.py).

    Order inside: _ensure_system_loaded first, so a region set it creates is
    realized by the scope reconcile in the same pass. The scope reconcile is
    the FIRST visibility writer of the frame: it only records
    `session.scope_hidden`; the other reasons (warp hide, SPV hull hide,
    bridge-player visibility, cloak) are recorded after it, and
    `hull_visibility.flush` ORs them all and pushes the hull on a change."""
    with frame_profiler.scope("scene.system_load"):
        _ensure_system_loaded(session)
    if session is None:
        return
    with frame_profiler.scope("scene.ships"):
        _reconcile_runtime_instances(
            session, renderer, on_player_change=on_player_change,
            verbose=verbose)
    # Minor-rock clouds for the viewed set (minor-rocks spec §1): reads the
    # rocks the scope reconcile just realised. Never raises.
    from engine.rocks import minors as _minors
    with frame_profiler.scope("scene.minors"):
        _minors.reconcile(session, renderer)
    # Far tier (far-tier plan Task 10): frame, sources and flagged rocks for
    # the same viewed set. Never raises.
    with frame_profiler.scope("scene.far_tier"):
        _far_tier.reconcile(session, renderer)
    with frame_profiler.scope("scene.celestial"):
        _reconcile_celestial_instances(
            session, renderer, nif_cache=nif_cache, verbose=verbose)
    _check_mapped_bodies_untouched(_frames.viewing_set())


def _spike_context(session, warp_streaking) -> str:
    """One line for a spike-log record: what was being viewed, where the
    player was, and whether the warp tunnel was up. Never raises."""
    def _name(obj):
        try:
            return obj.GetName() if obj is not None else "-"
        except Exception:
            return "?"
    view = player_set = "?"
    try:
        view = _name(_frames.viewing_set())
    except Exception:
        pass
    try:
        player = session.player if session is not None else None
        player_set = _name(player.GetContainingSet()) if player else "-"
    except Exception:
        pass
    return ("view=%s player_set=%s warp_streaking=%s"
            % (view, player_set, bool(warp_streaking)))


def _fire_pending_preload_done() -> None:
    """Fire the current game's stored preload-done event once, if pending.

    QuickBattle.StartSimulationAction stores a TGEvent(ET_PRELOAD_DONE,
    destination=mission) via Game.SetPreLoadDoneEvent, trusting the engine to
    fire it once asset preloading finishes. In dauntless asset loading is
    synchronous, so we fire it on the next tick. The event's handler is
    QuickBattle.StartSimulation2, which CREATES the player ship — so the host
    loop calls this BEFORE _reconcile_runtime_instances on the same tick, and
    the reconciliation pass then realizes the freshly-spawned ship.

    Fire-once + re-entrancy safe: the slot is cleared BEFORE the event is
    posted, so a handler that re-enters the loop (or a second call this tick)
    sees no pending event. Everything is guarded — no game and no pending event
    are both silent no-ops.
    """
    import App  # deferred: module-top `import App` is intentionally avoided.

    game = Game_GetCurrentGame()
    if game is None:
        return
    event = getattr(game, "_preload_done_event", None)
    if event is None:
        return
    # Clear before firing: fire-once / re-entrancy safe.
    game._preload_done_event = None
    App.g_kEventManager.AddEvent(event)


def _process_object_deletions() -> None:
    """Remove objects flagged via SetDeleteMe(1) from their set.

    BC's engine deletes delete-me-flagged objects every tick. QuickBattle's
    EndSimulation ("End Combat") flags every non-player ship + torpedo this way
    to clear the battle; without this they linger in the set and on screen.
    After removal the per-tick reconciliation tears down their render instances.
    The flag is the set index's (native App layer Stage 4c Task 6; our
    design): the truth of ``__dict__["_delete_me"]`` (never getattr, the old
    walk's read; no stub can masquerade as a truthy flag), read
    at the set door and pushed by SetDeleteMe, its only writer. Nothing
    flagged is one native read. Otherwise each set's flagged identifiers are
    read WHEN THE PASS REACHES THE SET, in slot order, as the old walk of its
    members did, so an object a handler flags in a set not reached yet goes
    this pass (the frozen oracle: tests/helpers/oracle_host_walks.py)."""
    from engine.appc import set_index
    if not set_index.delete_me_pending():
        return
    import App
    sets = getattr(App.g_kSetManager, "_sets", None)
    if not sets:
        return
    for pSet in list(sets.values()):
        objs = getattr(pSet, "_objects", None)
        if not objs:
            continue
        doomed = set_index.flagged_identifiers(pSet)
        for name in doomed:
            obj = objs.get(name)
            # A flagged ship can still fire before this sweep removes it
            # (after EndSimulation's loop sweep); once out of its set nothing
            # stops its banks, so a loop started now would play forever.
            if obj is not None:
                from engine.appc import warp as _warp
                _warp._silence_ship_weapons(obj)
            # Remove from the set (posts EXITED_SET) BEFORE broadcasting the
            # delete, matching DeleteObjectFromSet / ship_death._remove — an
            # object "leaves the set" before it "leaves the world" (M5,
            # 2026-09-19 NPC AI contract review fix wave). obj stays a valid
            # reference after the pop; only the set's own name->obj entry is
            # gone. broadcast_object_deleted guards its own dispatch, so this
            # is one plain call.
            pSet.RemoveObjectFromSet(name)
            if obj is not None:
                from engine.appc.objects import broadcast_object_deleted
                broadcast_object_deleted(obj)


def _prewarm_quick_battle_panel(panel) -> None:
    """Warm the Quick Battle setup screen's caches during boot. Best effort:
    a failure only moves the cost back to the first open, so it never stops
    boot."""
    try:
        panel.prewarm()
    except Exception as _e:  # noqa: BLE001 - never block boot
        dev_mode.log_swallowed("quick battle panel prewarm", _e)


def _sync_quick_battle_panel(controller) -> None:
    """Mirror the QuickBattle config dialog's open/closed state onto the CEF
    Quick Battle Setup panel.

    QuickBattle.g_bDialogUp is the SDK's "config dialog is up" flag: 0 after
    InitGlobals (boot), 1 once OpenConfigDialog runs (the XO "Quick Battle
    Setup" button fires ET_OPEN_DIALOG), back to 0 on CloseConfigDialog /
    StartQuickBattle. We render our own panel instead of the SDK's g_pPane, so
    the panel follows that flag: boot leaves it closed (the player opens it from
    the XO menu, in cursor mode), and Close/Start close it. Fully guarded — a
    no-op when QuickBattle isn't the active module or the panel is absent."""
    panel = getattr(controller, "quick_battle_setup_panel", None)
    if panel is None:
        return
    try:
        import importlib
        qb = importlib.import_module("QuickBattle.QuickBattle")
        up = bool(getattr(qb, "g_bDialogUp", 0))
    except Exception:
        return
    if up and not panel.is_open():
        panel.open()
    elif not up and panel.is_open():
        panel.close()


# Last (target, subsystem, alert level) the HUD panels were told about.
_hud_change_state: dict = {}


def _mark_hud_due_on_changes(registry, player) -> None:
    """Mark the throttled HUD panels due on a discrete player-state change.

    The radar, crew menu, player ship and weapons panels poll at 10-20 Hz; a
    target change (radar rows, weapons) or an alert-level change (crew menu,
    weapons) must not wait for the next interval. Identity compare, as with
    the target list, so no event subscription can be missed. Uses mark_due,
    never invalidate (four invalidate overrides do not call super).
    """
    try:
        tgt = player.GetTarget() if player is not None else None
        sub = player.GetTargetSubsystem() if player is not None else None
        alert = player.GetAlertLevel() if player is not None else None
    except Exception:
        tgt = sub = alert = None
    target_key = (id(tgt) if tgt is not None else None,
                  id(sub) if sub is not None else None)
    due = []
    if target_key != _hud_change_state.get("target"):
        _hud_change_state["target"] = target_key
        due += ["sensors", "weapons"]
    if alert != _hud_change_state.get("alert"):
        _hud_change_state["alert"] = alert
        due += ["crew-menu", "weapons"]
    for name in due:
        panel = registry.find(name)
        if panel is not None:
            panel.mark_due()


def _install_weapons_due_hook(registry) -> None:
    """Redraw the weapons panel next frame on any weapon_config mutation
    (F2 command rows and the engineering panel bypass the panel's own
    dispatch, so the 10 Hz throttle would otherwise delay them)."""
    from engine.appc import weapon_config

    def _mark():
        panel = registry.find("weapons")
        if panel is not None:
            panel.mark_due()
    weapon_config.on_change = _mark


def reset_mission_state(renderer=None) -> None:
    """Forget the outgoing mission's module-level state: ships, effects,
    damage records, rocks, Quick Battle bookkeeping, camera-derived state.

    ONE list, shared by the mission swap (HostController._drain_pending_swap,
    with the live renderer) and the per-test reset in tests/conftest.py
    (renderer None: nothing is drawn, so only the registries are emptied).
    Before 2026-11-06 the test reset hand-mirrored this list and had
    drifted 15 entries behind it; ship_lifecycle._live and
    registry_texture._pending among them kept every ship any test built
    alive to the end of the run (the full suite peaked at 4.3 GB; see
    docs/reference/architecture/test-suite-memory.md). Add a new
    mission-scoped registry HERE, never in only one of the two callers.
    """
    from engine.appc import ship_lifecycle
    ship_lifecycle.reset()
    hull_visibility.clear()
    from engine.appc import collision_state as _collision_state
    _collision_state.clear()
    from engine.appc import native_collisions as _native_collisions
    _native_collisions.reset_counts()
    from engine.appc import native_render_feed as _native_render_feed
    _native_render_feed.reset_counts()
    # The first pump after a swap is a full contact rebuild.
    contact_refresh.reset()
    _hud_change_state.clear()
    # Hum cadence state: a swap must not wait out the old 10 Hz deadline.
    hum_allocator.mark_dirty()
    from engine.appc import ai_native
    ai_native.reset_stats()
    # Effects held for the tick boundary name the old mission's ships.
    _effect_queue.reset()
    # That reset drops any queued LOOP_STOP, and the old ships go without
    # StopFiring: stop every looping SFX (a bank's phaser loop) so none
    # plays on into the next mission. Hums and the bridge ambient are their
    # owners' (tg_sound.owner_managed).
    from engine.audio import tg_sound as _tg_sound
    _tg_sound.stop_sfx_loops()
    from engine.appc import ship_death
    ship_death.reset()
    # Torpedoes in flight: their sets go with the swap, and so do they (a
    # campaign mission change's DeleteSet releases only the deleted sets'
    # ones, with their other objects).
    projectiles.reset()
    from engine.rocks import death as _rock_death
    _rock_death.reset()
    from engine.appc import debris_chunk as _debris_chunk
    _debris_chunk.clear(renderer)
    from engine.rocks import minors as _minors
    _minors.reset(renderer)
    from engine.rocks import promotion as _promotion
    _promotion.reset(renderer)
    _far_tier.reset(renderer)
    from engine.rocks import minor_contact as _minor_contact
    _minor_contact.reset()
    from engine.rocks import scenery_contact as _scenery_contact
    _scenery_contact.reset()
    from engine.appc import hull_breakup as _hull_breakup
    _hull_breakup.reset()
    _explosion_lights.reset()
    from engine.appc import object_lifetime
    object_lifetime.reset()
    from engine.appc import subsystem_cascade
    subsystem_cascade.reset()
    from engine.appc import warp_core_breach
    warp_core_breach.reset()
    from engine.appc import visible_damage
    visible_damage.reset()
    from engine.appc import internal_blast            # SPIKE (damage redesign)
    internal_blast.reset()
    from engine.appc import registry_texture
    registry_texture.reset()
    from engine.appc import shockwaves
    shockwaves.reset()
    from engine.appc import warp_in_flash as _warp_in_flash
    _warp_in_flash.reset()
    # Quick Battle late arrivals: pending orders and the cached event
    # type (forgetting the type is no longer needed: the counter is never
    # reset at mission start).
    from engine.quickbattle import late_arrivals as _qb_late
    _qb_late.reset()
    # The Objectives buttons' click event type (cached; same note as above).
    from engine.appc import mission_goals as _mission_goals
    _mission_goals.reset()
    # Group changes and condition events queued for the next tick boundary
    # (the native tick queues, Stage 8d): an edit or a condition flip in the
    # old mission's last tick must not be posted into the new mission, nor
    # keep the old groups and events alive.
    _native_host.tickq_clear("groups")
    _native_host.tickq_clear("conditions")
    # Blind-warp parked marks (engine/appc/warp.py): the swap deletes the
    # warp set with every other set.
    from engine.appc import warp as _warp_parked
    _warp_parked.forget_parked_blind()
    # The running battle's real-object snapshot: the swap deletes every
    # region set, so a later EndSimulation must not rebuild them.
    from engine.quickbattle import sim_restore as _qb_sim_restore
    _qb_sim_restore.reset()
    from engine.quickbattle import battle_end as _qb_end
    _qb_end.reset()
    from engine.wings import service as _wing_service
    _wing_service.reset()
    from engine.ui import target_markers as _target_markers
    _target_markers.clear()
    from engine.appc import particles
    particles.reset()
    damage_eligibility.reset()
    # The decal emission throttle is keyed by id(ship), and id() is a
    # RECYCLED address: a dead ship's entry is inherited by whatever lands
    # at that address next, which silently suppresses the new ship's
    # first decal.
    hit_feedback._last_decal_emit.clear()
    from engine.appc import hull_wear
    hull_wear.reset()
    from engine.appc import hull_hit_smoke
    hull_hit_smoke.reset()
    from engine.appc import damage_geometry
    damage_geometry.reset()
    # The dynamic-light distance gate's camera eye belongs to the mission
    # that solved it. The next mission's ships spawn wherever its sets put
    # them, so a carried-over eye can cull their lights on the first frame,
    # before the new camera solves. None reads as "no camera known" — the
    # gate stays inert until the render path writes a real one.
    _note_camera_eye(None)
    # Same hazard, the other camera-derived state: the depth-of-field lens
    # belongs to the mission that racked it. Swap with a target held and
    # blend == 1.0, and if the new mission selects a target on load --
    # common in episode openers -- _inv_focus is still > 0, so the solver
    # eases rather than snaps: the opening frames render at full blend
    # focused at the PREVIOUS mission's distance. reset_focus() drops the
    # rack and the engagement but KEEPS the nudged lens strengths, which
    # are per-session dev tuning rather than mission state.
    _focus_solver.reset_focus()


class HostController:
    """Per-process state for the running renderer + a single mission.

    The nif_to_handle cache lives here (not in MissionSession) so the
    same NIF doesn't re-upload when the next mission reuses it.
    """
    def __init__(self) -> None:
        self.renderer: Any = None
        self.loader: Any = None
        # Keys: a NIF path, or _ship_load_key's tuple for a decaled ship.
        self.nif_to_handle: dict[Any, int] = {}
        # Outer model-space extent per NIF path; survives mission swaps so
        # repeated loads of the same ship don't re-query model_aabb.
        self.nif_to_extent: dict[str, float] = {}
        # Bounding-sphere radius per NIF path — the planet/moon render-scale
        # divisor (see _model_sphere_radius_from_aabb). Cached alongside extent.
        self.nif_to_sphere_radius: dict[str, float] = {}
        self.session: Optional[MissionSession] = None
        self.pending_swap: Optional[str] = None
        self.bridge_instance: Optional[Any] = None  # InstanceId; set by realize_set
        # Pushes the per-bridge lighting document (materials, spots, probe
        # origin/scales) to the renderer on every bridge load. Set by run()
        # before the first mission load; realize_set calls attach/detach on
        # it as bridge_instance is set/cleared. None in bare-controller tests
        # that construct realize_set's fakes directly (guarded with getattr).
        self.bridge_runtime: Any = None
        self.viewscreen_instance: Optional[Any] = None  # InstanceId; set by realize_set
        self.viewscreen_obj: Optional[Any] = None  # set by realize_set
        # NIF path currently bound to bridge_instance. Set by
        # realize_set when the SDK-created bridge object is realized.
        self.current_bridge_nif_abs: Optional[str] = None
        # The SDK BridgeSet.GetConfig() name the bridge was last realised
        # under. _reconcile_bridge_config compares the live value against it
        # each tick: a runtime LoadBridge.Load("<other>") (QuickBattle's
        # RecreatePlayer with a different g_sBridgeType) rebuilds the "bridge"
        # object + viewscreen and this is how the host notices.
        self.realized_bridge_config: str = ""
        # The ship->bridge matrix (engine/bridge_selection.BridgePins). None
        # in harnesses that never load it; load_quickbattle then installs no
        # hook and the SDK's own g_sBridgeType default stands.
        self.bridge_pins: Any = None
        # InstanceIds of placed-and-posed bridge officers. Owned by the
        # controller (like bridge_instance) so it survives mission swaps;
        # repopulated each load by realize_set's character loop, which
        # destroys the prior load's instances first.
        self.officer_instances: list = []
        # InstanceIds of comm-set background geometry, keyed by set name.
        # Populated by realize_set for non-bridge sets; survives mission swaps.
        self.comm_instances_by_set: dict = {}
        # Stable small positive int id per comm set name, allocated at
        # realize_all_sets time (sequential from 1). The renderer tags each
        # comm instance with its set's id (r.set_comm_set_id); the bridge pass
        # renders one tagged set into the viewscreen RTT. _active_comm_feed
        # resolves which (if any) is the live viewscreen feed each frame.
        self.comm_set_ids: dict = {}
        # Invoked once after each successful loader.load(). Stage 2 CEF
        # integration will wire this to rebuild UI state so the panel
        # filters the player ship (Game.SetPlayer runs during loader.load
        # AFTER the ship is added to the set, so the initial publish_added
        # for the player can't filter itself out).
        self.post_load_hook: Optional[Callable[[], None]] = None
        # Set by the host loop after PanelRegistry is constructed so that
        # _drain_pending_swap can invalidate all panel caches on swap.
        self.panel_registry: Any = None
        # Zero-arg callables run at the START of _drain_pending_swap, before
        # the outgoing session (and its renderer instances) is torn down --
        # e.g. the SPV dropping its live decal override while the instance
        # it is keyed on still exists. A raising hook is logged, never fatal.
        self.pre_swap_hooks: list = []

    def swap_mission(self, mission_name: str) -> None:
        self.pending_swap = mission_name

    def _drain_pending_swap(self) -> None:
        if self.pending_swap is None:
            return
        name = self.pending_swap
        self.pending_swap = None
        # Thaw BEFORE any teardown, or the old mission's cycles stay frozen.
        gc_freeze.thaw()
        for hook in list(self.pre_swap_hooks):
            try:
                hook()
            except Exception as e:
                print(f"[host] pre-swap hook {hook!r} raised "
                      f"{type(e).__name__}: {e}", flush=True)
        if self.session is not None:
            self.session.teardown(self.renderer)
        # The native combat step scan holds the old mission's ships_list.
        _native_combat.clear_step()
        reset_mission_state(self.renderer)
        reset_sdk_globals()
        # A mission swap mid-warp would otherwise leak the WarpVFX manager
        # (reset_sdk_globals zeroes the timer manager, cancelling the pending
        # ReturnControl / stop chain). Tear it down explicitly so the next
        # mission starts with no stale streak/flash, no stale ship turn, and
        # control restored.
        try:
            from engine import warp_vfx as _wv
            _wv.get().stop()
        except Exception:
            pass
        # Likewise the in-system dash's VFX clock: a dash torn down by the
        # swap never drops out, so its intensity would hold at 1 (dust smear
        # cap, nacelle glow) into the next mission.
        try:
            from engine import dash_vfx as _dvx
            _dvx.reset()
        except Exception:
            pass
        try:
            # end_flythrough() (no ship) releases EVERY registered ship and
            # sets each back to WES_NOT_WARPING — not warp_state.reset(),
            # which only drops the registration and leaves the ship's own
            # warp state untouched. It is a strict superset of reset() and
            # harmless on a ship about to be destroyed by this same swap.
            from engine.appc import warp_state as _warp_state
            _warp_state.end_flythrough()
        except Exception:
            pass
        try:
            _warp_clear_turn()
        except Exception:
            pass
        try:
            import MissionLib
            MissionLib.ReturnControl()
        except Exception:
            pass
        if self.panel_registry is not None:
            self.panel_registry.invalidate_all()
        # Frees and off-main pushes still pending land now, before the next
        # mission builds a row (spec 2026-11-03 ruling R2). AFTER the resets
        # above, not before: reset_mission_state and reset_sdk_globals drop
        # the old mission's last references, and frees they record would
        # otherwise wait past the swap for the next tick boundary.
        _native_combat.drain()
        assert self.loader is not None, "HostController.loader must be set"
        try:
            self.session = self.loader.load(name)
        except Exception as e:
            import traceback
            print(f"[host] mission swap to {name!r} failed: "
                  f"{type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            self.session = None
            return
        if self.post_load_hook is not None:
            self.post_load_hook()
        gc_freeze.request()


def _after_mission_change(controller, snap_scene, close_star_map) -> None:
    """mission_change's on_changed hook (a warp's in-transit change, or a
    direct LoadEpisode/LoadMission routed through it). Deliberately NOT
    controller.post_load_hook: the carry-over keeps the bridge-officer and
    ET_WEAPON_HIT handlers that hook registers, so re-running it would
    register them twice. Comm sets the new mission creates are realized by
    the per-tick _realize_comm_sets sweep."""
    from engine.core.game import Game_GetCurrentGame
    game = Game_GetCurrentGame()
    ep = game.GetCurrentEpisode() if game is not None else None
    mission = ep.GetCurrentMission() if ep is not None else None
    if controller.session is not None and mission is not None:
        controller.session.mission_name = mission._module_name
    close_star_map()
    if controller.panel_registry is not None:
        controller.panel_registry.invalidate_all()
    snap_scene()


@contextlib.contextmanager
def _options_cfg_from_memory(cfg, active: bool):
    """While active, LoadConfigFile("Options.cfg") on `cfg` returns 1 without
    touching disk.

    For the QuickBattle boot when Options.cfg could not be written: the
    in-memory mapping is exactly what a successful write would have read
    back (SaveConfigFile serialises it, LoadConfigFile merges it back), so
    BuildDialog builds the dialog, Start button included. Scoped to the
    cascade; a later load of the missing file returns 0 again.
    """
    if not active:
        yield
        return
    shadowed = "LoadConfigFile" in vars(cfg)
    real_load = cfg.LoadConfigFile

    def _load(filename):
        return 1 if filename == "Options.cfg" else real_load(filename)
    cfg.LoadConfigFile = _load
    try:
        yield
    finally:
        if shadowed:
            cfg.LoadConfigFile = real_load
        else:
            del cfg.LoadConfigFile


class _MissionLoader:
    """Bundles _init_mission + render-instance construction so HostController
    can call a single .load(name) method.

    Kept inside this module so it can use the existing _iter_active_ships /
    _iter_planets / _ship_nif_path / _planet_nif_path helpers without
    re-exporting them.
    """
    def __init__(self, controller: "HostController", verbose: bool):
        self._c = controller
        self._verbose = verbose

    def load(self, mission_name: str) -> MissionSession:
        _init_mission(mission_name)
        return self._realize_session(MissionSession(mission_name=mission_name))

    def load_quickbattle(self) -> MissionSession:
        """Boot the REAL SDK QuickBattle entry cascade and realize its scene.

        This is the headless-testable half of the no-mission-name boot path:
        it deliberately does NOT touch GLFW/window setup. It mirrors
        _init_mission's current-game wiring (reset_sdk_globals + a fresh
        Game/_set_current_game), then runs QuickBattleGame.Initialize(game),
        which cascades through Game.LoadEpisode ->
        QuickBattleEpisode.Initialize -> Episode.LoadMission ->
        QuickBattle.Initialize (Task 1), building the QuickBattleRegion set,
        the GalaxyBridge, and the initial player ship.

        After the cascade it injects the faithful player-only default state and
        posts ET_START_SIMULATION to the SDK's own g_pXO via the event manager
        — never calling StartSimulation* directly — so the SDK's 2s TGSequence,
        StartSimulationAction/SetPreLoadDoneEvent, _fire_pending_preload_done,
        and StartSimulation2 carry the flow. Finally it runs the same scene
        realization walk load() uses and returns the MissionSession.
        """
        import App
        from engine.core.game import Game, _set_current_game

        reset_sdk_globals()
        game = Game()
        _set_current_game(game)

        # The real game always has an Options.cfg on disk (the launcher/menu
        # writes it). QuickBattle.BuildDialog early-returns — skipping the
        # config-dialog buttons including g_pStartButton — when
        # LoadConfigFile("Options.cfg") returns 0, and StartSimulation later
        # dereferences g_pStartButton unconditionally. We have no launcher,
        # so write the file into paths.config_dir() (matching the real
        # launch invariant) before the cascade builds the dialog. When
        # config_dir() is unwritable the save fails (SaveConfigFile reports
        # it once) and the cascade's load answers from memory instead — see
        # _options_cfg_from_memory — so Quick Battle still starts.
        _cfg = App.g_kConfigMapping
        _options_unsaved = (_cfg.LoadConfigFile("Options.cfg") == 0
                            and _cfg.SaveConfigFile("Options.cfg") == 0)

        # Ship->bridge matrix + home-ship player-type rule: wrap
        # RecreatePlayer before the cascade's Initialize runs it, so even
        # the boot player gets the pinned bridge. The player-type resolver
        # is registered FIRST so install_quickbattle_hook sees it is live
        # even when this controller has no bridge matrix at all (pins=None)
        # -- that is what makes the home-ship rule apply with no pins
        # installed (bridge_selection.install_quickbattle_hook docstring).
        import QuickBattle.QuickBattle as _QB
        from engine import bridge_selection as _bs
        from engine.quickbattle import spawn as _qb_spawn
        _bs.set_player_type_resolver(_qb_spawn.player_type_for_recreate)
        _bs.install_quickbattle_hook(_QB, self._c.bridge_pins)
        # Owned objects (home stations) stay in their own set when BC's
        # ChangeRegion moves the player's ships. Installed BEFORE spawn's
        # hooks so spawn's idempotency marker stays on the outermost wrapper.
        from engine.quickbattle import sim_restore as _qb_sim_restore
        _qb_sim_restore.install(_QB)
        # Stations the player turned hostile go home when a battle starts or
        # ends. Also after sim_restore and before spawn's hooks, so spawn's
        # idempotency marker stays on the outermost wrapper.
        from engine.systems import station_hostility as _station_hostility
        _station_hostility.install(_QB)
        # A player's death in free roam is final: no RecreatePlayer. Before
        # spawn's hooks too.
        from engine.quickbattle import free_roam_death as _free_roam_death
        _free_roam_death.install(_QB)
        # A battle is a simulation for the Tau Ceti shuttles too: what it
        # damaged or destroyed comes back docked. Before spawn's hooks.
        from engine.systems import shuttle_service as _shuttle_service
        _shuttle_service.install(_QB)
        # Free roam docks at Starbase 12 with BC's defaults (repairs on), not
        # whatever the last campaign mission left in the cached Starbase12_S.
        from engine.systems import home_stations as _home_stations
        _home_stations.free_roam_docking_defaults()
        # Our GenerateShips (the setup screen's BattlePlan), plus the radius
        # seeder it runs before placement: nothing is realised at
        # GenerateShips time, so every ship would otherwise report radius 0.
        _qb_spawn.install_generate_ships_hook(_QB)
        # Late groups (warp-in delay): EndSimulation cancels their pending
        # arrivals -- End Combat, Restart and the end-of-battle timer alike.
        _qb_spawn.install_end_simulation_hook(_QB)
        # Battle end (victory spec §4.1): ShipDestroyed and the win/lose
        # sequences, so the Victory and Defeat condition stacks can end the battle.
        from engine.quickbattle import battle_end as _qb_end
        _qb_end.install(_QB)
        _qb_spawn.set_radius_fn(self._seed_quickbattle_ship_radius)

        import QuickBattle.QuickBattleGame as _QBGame
        with _options_cfg_from_memory(_cfg, _options_unsaved):
            _QBGame.Initialize(game)

        # QuickBattle.Initialize (inside the cascade above) has just run
        # BuildDialog(). A Foundation ship registered into the five tables
        # (engine/foundation/quickbattle.py:register) is NOT yet a button
        # anywhere: GenerateShipMenu is a hardcoded per-ship
        # `if (iShipsUnlocked1 & AKIRA)` ladder that never reads those
        # tables. Inject them into the built g_pShipsPane/g_pPlayerPane now,
        # well before the Quick Battle Setup panel's first DFS read of the
        # widget tree (it opens later, off the XO menu — see host_loop's
        # boot sequence). A no-op when nothing is registered. Guarded so one
        # broken mod ship cannot take the whole QuickBattle boot down with
        # it.
        try:
            from engine.foundation import quickbattle as _fq
            _fq.inject_into_menus()
        except Exception as _e:
            dev_mode.log_swallowed("Foundation QuickBattle menu injection", _e)

        # BC gives a Federation player ship a default registry / hull name
        # ("Dauntless" for a Galaxy, etc. — MissionLib's "default NCC"). QuickBattle
        # runs no script ReplaceTexture, so apply the class default here (before
        # realization) so the player's hull reads a name rather than the stock
        # Enterprise registry. Non-Federation players map to nothing and are left
        # unchanged. Queued on the ship, consumed by _realize_session's loader.
        try:
            from engine.appc import registry_texture
            _qb_player = game.GetPlayer()
            if _qb_player is not None:
                registry_texture.apply_class_default(_qb_player)
        except Exception as _e:
            dev_mode.log_swallowed("QB registry default", _e)

        self._inject_quickbattle_player_defaults()
        return self._realize_session(MissionSession(mission_name="QuickBattle"))

    @staticmethod
    def _inject_quickbattle_player_defaults() -> None:
        """Set the player-only QuickBattle defaults and post the faithful
        ET_START_SIMULATION through the SDK's own globals/handlers.

        Galaxy player ship + GalaxyBridge, no pending region change, and empty
        enemy/friend lists (a player-only battle). The event is targeted at
        QuickBattle.g_pXO (the SDK BuildDialog registered StartSimulation there)
        and posted via g_kEventManager so the SDK handler runs unchanged.

        g_sSelectedRegion stays "" — BC's own "no region change requested" value
        (what InitGlobals sets, QuickBattle.py:933), set only when the player
        picks from the Change Combat Region menu. Naming the boot region here
        instead was equivalent while g_pSet was pinned to QuickBattleRegion, but
        breaks once g_pSet follows the player into another system
        (_sync_quickbattle_spawn_set): ChangeRegion's
        `g_sSelectedRegion == g_pSet.GetName()` early-return stops matching and
        it falls through to __import__("Systems." + g_sSelectedRegion[:-1] + …),
        a strip that assumes the name ends in a region digit —
        "Systems.QuickBattleRegio.QuickBattleRegion", ImportError.
        """
        import App
        import QuickBattle.QuickBattle as QB

        QB.g_sPlayerType = "Galaxy"
        QB.g_sBridgeType = "GalaxyBridge"
        QB.g_sSelectedRegion = ""
        QB.g_kEnemyList = []
        QB.g_kFriendList = []

    @staticmethod
    def _sync_quickbattle_spawn_set() -> None:
        """Point QuickBattle.g_pSet at the set the player is in RIGHT NOW.

        g_pSet is the set every simulated ship is spawned into
        (GenerateShips -> CreateShip(sShipType, g_pSet, …), QuickBattle.py:2785),
        cleaned out of (EndSimulation, :3210) and proximity-updated against
        (RecreatePlayer, :2913). The SDK assigns it once at mission init and only
        ever reassigns it from the Change Combat Region menu — which our CEF
        setup panel doesn't expose. Warping (Set Course -> Helm Warp) moves the
        player into the destination set but leaves the global stale, so ships
        spawned after a warp landed back in the boot region, near the player's
        coordinates but in the wrong set — invisible, since the renderer scopes
        to the active set.

        Called from start_quickbattle, the one entry point to the whole
        simulation (the setup panel's Start is wired to it). No-op when there is
        no player or it isn't in a set yet.
        """
        import QuickBattle.QuickBattle as QB
        from engine.core.game import Game_GetCurrentGame

        game = Game_GetCurrentGame()
        player = game.GetPlayer() if game is not None else None
        if player is None:
            return
        player_set = player.GetContainingSet()
        if player_set is not None:
            QB.g_pSet = player_set

    def start_quickbattle(self) -> None:
        """Post ET_START_SIMULATION to g_pXO via the SDK event manager.

        Separated from load_quickbattle so the boot path can stage the menu
        defaults before the player triggers (or the host auto-triggers) the
        battle. Faithful: routes through g_pXO's registered StartSimulation
        handler, never calling StartSimulation directly.
        """
        import App
        import QuickBattle.QuickBattle as QB

        # Spawn into the player's current system, not the booted-into one.
        self._sync_quickbattle_spawn_set()
        from engine.quickbattle import spawn as _qb_spawn
        _qb_spawn.sync_sdk(QB, _qb_spawn.current_plan())

        evt = App.TGEvent_Create()
        evt.SetEventType(QB.ET_START_SIMULATION)
        evt.SetDestination(QB.g_pXO)
        App.g_kEventManager.AddEvent(evt)

    def _seed_quickbattle_ship_radius(self, ship) -> None:
        """Give a just-created Quick Battle ship the GetRadius() realisation
        would seed, BEFORE realisation (spawn.set_radius_fn; GenerateShips
        places by radius). Battle ships and the recreated player are realised
        later by the runtime reconcile (realize_set_objects), so:

          * the class's extent already cached on the controller (any NIF
            _realize_session or an earlier seed loaded) -> no load at all;
          * otherwise load through _load_runtime_ship_model, the helper
            realize_set_objects itself uses, so both calls carry identical
            arguments. What actually prevents a second load is the NATIVE
            load_model dedupe (native/src/host/host_bindings.cc ~660,
            load_model_impl), keyed by nif path + texture replacements +
            decals + scale: realisation's call returns this same handle
            without calling AssetCache::load again. The extent is cached for
            the next ship of the class.

        Rocks take the sphere radius, via _seed_ship_radius's own rule."""
        if ship is None or ship.GetBaseRadius() > 0.0:
            return
        src = _runtime_ship_model_source(ship, verbose=self._verbose)
        if src is None:
            return
        key = _extent_key(*src)
        if key not in self._c.nif_to_extent:
            loaded = _load_runtime_ship_model(ship, self._c.renderer,
                                              verbose=self._verbose)
            if loaded is None:
                return
            handle, model_path, nif_path, model_scale = loaded
            key = _extent_key(model_path, nif_path, model_scale)
            center, half_extents = self._c.renderer.model_aabb(handle)
            self._c.nif_to_extent.setdefault(
                key, _model_extent_from_aabb(center, half_extents))
            self._c.nif_to_sphere_radius.setdefault(
                key, _model_sphere_radius_from_aabb(center, half_extents))
        extent = self._c.nif_to_extent[key]
        _seed_ship_radius(ship, extent,
                          self._c.nif_to_sphere_radius.get(key, extent))

    def _realize_session(self, sess: MissionSession) -> MissionSession:
        import App
        r_ = self._c.renderer

        for ship in _iter_active_ships(verbose=self._verbose):
            _override = _rock_model_override(ship)
            if _override is not None:
                model_path, model_scale = _override
                nif_path = model_path
            else:
                nif_path = _ship_nif_path(ship, verbose=self._verbose)
                if nif_path is None:
                    continue
                model_path, model_scale = _ship_model_source(ship, nif_path)
            load_kwargs = {"scale": model_scale} if model_scale != 1.0 else {}
            # BC ships split textures: a per-ship <NIFdir>/High for hull-specific
            # assets (Sovereign, FedStarbase) plus the class's SetTextureSharePath
            # shared dir (FedShips, CardShips, KlingShips, …). See FUN_0044f4a0.
            tex_search = _ship_texture_search(nif_path, ship)
            # Federation registry / hull-name swaps make the same NIF a distinct
            # model, so the handle cache is keyed by (nif, registry). The extent
            # is pure geometry — identical across registries — so it stays keyed
            # by nif_path (or, for a rock-catalogue redirect, by the picked
            # model path + its scale, since two stock NIFs of different sizes
            # can pick the SAME rock and must not collapse onto one extent).
            reps = _ship_texture_replacements(ship)
            decals = _ship_decals(ship, nif_path, reps)
            load_key = _ship_load_key(model_path, reps, decals, model_scale)
            extent_key = _extent_key(model_path, nif_path, model_scale)
            handle = self._c.nif_to_handle.get(load_key)
            if handle is None:
                try:
                    try:
                        handle = r_.load_model(model_path, tex_search, reps,
                                                decals=decals or None, **load_kwargs)
                    except Exception as e:
                        if model_path == nif_path:
                            raise
                        # A catalogue rock that fails to load falls back to
                        # stock, under the legacy load/extent keys.
                        _warn_rock_fallback(model_path, nif_path, e)
                        model_path, model_scale = nif_path, 1.0
                        load_key = _ship_load_key(nif_path, reps, decals)
                        extent_key = nif_path
                        handle = self._c.nif_to_handle.get(load_key)
                        if handle is None:
                            handle = r_.load_model(nif_path, tex_search, reps,
                                                    decals=decals or None)
                except Exception as e:
                    if self._verbose:
                        print(f"[host_loop]   skip ship: load_model({nif_path}) raised: "
                              f"{type(e).__name__}: {e}", flush=True)
                    continue
                self._c.nif_to_handle[load_key] = handle
                if extent_key not in self._c.nif_to_extent:
                    center, half_extents = r_.model_aabb(handle)
                    self._c.nif_to_extent[extent_key] = _model_extent_from_aabb(center, half_extents)
                    self._c.nif_to_sphere_radius[extent_key] = \
                        _model_sphere_radius_from_aabb(center, half_extents)
            extent = self._c.nif_to_extent.get(extent_key, 1.0)
            # Seed a gameplay GetRadius() for shim ships that lack one, at
            # the same flat NIF->world scale we render with (a rock from its
            # bounding sphere -- see _seed_ship_radius).
            _seed_ship_radius(ship, extent,
                              self._c.nif_to_sphere_radius.get(extent_key, extent))
            iid = r_.create_instance(handle)
            # Far tier: the model ACTUALLY loaded (stock NIF at 1.0 after a
            # fallback -- model_path/model_scale were reset there).
            _far_tier.note_model(ship, model_path, model_scale)
            _cache_ship_hull_pieces(ship, handle, r_, iid=iid)
            r_.set_world_transform(iid, _ship_world_matrix(ship, BC_MODEL_SCALE))
            sess.ship_instances[ship] = iid
            _prefetch_hull_damage_state(r_, handle)
            _prewarm_trace_accel(r_, handle)
            _mark_rigged(r_, iid, ship)
            _mark_sim_source(sess, ship, iid, BC_MODEL_SCALE)
            _sync_ship_articulation(sess, ship, iid)
            render_instances.register(ship, iid)
            # Fresnel rim applies to ship hulls only — planets share the
            # opaque shader and must stay rim-free (default ineligible).
            r_.set_rim_eligible(iid, True)
            r_.set_rim_strength(iid, _rim_strength_for(ship))
            from engine.rocks.rock import is_rock
            if is_rock(ship):
                r_.set_surface_rock(iid, True)

            # Subsystem glow dimming (best-effort VFX). Ships missing a warp /
            # impulse / sensor subsystem simply register fewer regions; any
            # failure must never block spawning the ship instance.
            try:
                from engine.appc.subsystem_glow import ShipGlowController
                sess.ship_glow_controllers[iid] = ShipGlowController(
                    r_, iid, ship)
            except Exception as _e:
                # glow dimming is best-effort VFX; never block spawn
                dev_mode.log_swallowed("ShipGlowController register", _e)

            # Subsystem-attached light emitters (best-effort VFX); never
            # block spawn. Body-frame cache consumed each frame by
            # _build_emitter_light_render_data.
            try:
                sess.ship_emitters[iid] = _build_ship_emitter_cache(ship)
            except Exception as _e:
                dev_mode.log_swallowed("ship_emitters cache", _e)

            # Running lights (best-effort VFX); never block spawn.
            try:
                _register_running_lights(r_, sess, ship, iid)
            except Exception as _e:
                dev_mode.log_swallowed("realize running lights", _e)

            # Register shield render state. Reads ShieldProperty data-bag
            # for glow color, decay, and skin-mode flag. No-op for ships
            # without a ShieldProperty (asteroids, debris).
            try:
                from engine.shields import register_ship_shield
                center, half_extents = r_.model_aabb(handle)
                _cache_shield_hull_box(ship, center, half_extents)
                register_ship_shield(
                    r_, instance_id=iid, ship=ship,
                    aabb_center=center, aabb_half_extents=half_extents,
                )
            except Exception as e:
                if self._verbose:
                    print(f"[host_loop]   shield register skipped for ship: "
                          f"{type(e).__name__}: {e}", flush=True)

        # Alarm for a mapped-frame set realized without the map (spec §2).
        # realize_set_objects (the mid-mission/warp path) checks per-set at
        # its own single-set entry; this is the mission-LOAD path, which has
        # no single pSet argument -- _iter_planets below pulls from
        # _live_sets() internally, so check every distinct set that supplies
        # BEFORE those planets are instanced (once per set, not per object;
        # planet_natural_scale below is exactly the cache apply_to_set's
        # docstring says must not be populated pre-map).
        from engine.systems import region_hooks
        for _pSet in _live_sets():
            region_hooks.check_realized(_pSet)

        for planet in _iter_planets(verbose=self._verbose):
            nif_path = _planet_nif_path(planet, verbose=self._verbose)
            if nif_path is None:
                continue
            loaded = _load_planet_model(r_, nif_path, cache=self._c,
                                        verbose=self._verbose)
            if loaded is None:
                continue
            handle, extent, sphere_radius = loaded
            if planet.GetBaseRadius() <= 0.0:
                try:
                    planet.SetRadius(extent * BC_MODEL_SCALE)
                except Exception as _e:
                    dev_mode.log_swallowed("planet.SetRadius fallback", _e)
            radius = planet.GetBaseRadius()
            # Divide by the bound-sphere radius (BC's render_scale divisor), not
            # the AABB corner, so the planet draws at exactly its base radius in GU.
            natural_scale = (radius / sphere_radius) if sphere_radius > 0.0 else 1.0
            iid = r_.create_instance(handle)
            _apply_planet_atmosphere(r_, iid, planet.GetContainingSetName(),
                                     planet.GetName(), nif_path)
            _apply_live_world_transform(r_, sess, planet, iid, natural_scale)
            sess.planet_instances[planet] = iid
            sess.planet_natural_scale[planet] = natural_scale

        player = None
        for pSet in App.g_kSetManager._sets.values():
            cand = pSet.GetObject("player")
            if cand is not None:
                player = cand
                break
        if player is None and sess.ship_instances:
            player = next(iter(sess.ship_instances.keys()))
        sess.player = player
        return sess


class _NoInputReader:
    """Bindings stub used for _PlayerControl in bridge view.

    _PlayerControl.apply() reads input AND integrates ship state in one
    body. Bridge mode wants the integration to keep running (so engines
    keep coasting and the ship continues moving) but the input keys to
    have no effect. Passing this stub satisfies both: every key check
    returns False, so impulse_level stays put and angular targets are
    zero, while the ramp + integration steps still execute.

    Mirrors the surface of _dauntless_host that _PlayerControl touches.
    Singleton — see _NO_INPUT below — to avoid per-tick allocation.
    """
    class _Keys:
        KEY_R = KEY_0 = KEY_1 = KEY_2 = KEY_3 = KEY_4 = 0
        KEY_5 = KEY_6 = KEY_7 = KEY_8 = KEY_9 = 0
        KEY_W = KEY_S = KEY_A = KEY_D = KEY_Q = KEY_E = 0
    keys = _Keys()
    @staticmethod
    def key_pressed(_): return False
    @staticmethod
    def key_state(_):   return False


_NO_INPUT = _NoInputReader()


# Pixels of CEF scroll per wheel detent (GLFW yoffset == 1.0). Positive
# delta_y scrolls panel content up. Tune to feel; sign confirmed in live
# verify.
_WHEEL_PX_PER_NOTCH = 40


def _route_scroll_wheel(scroll_y, *, route_to_panel, mx, my,
                        send_wheel, player_control, can_throttle) -> None:
    """Route one frame's accumulated mouse-wheel delta.

    route_to_panel True (a pause/config modal is open, or the cursor is over
    a HUD panel) → forward to CEF as a scaled pixel delta. Otherwise, when
    can_throttle (exterior view + a live player), step the ship throttle one
    impulse notch per detent. A no-op when scroll_y is 0.
    """
    if not scroll_y:
        return
    if route_to_panel:
        if send_wheel is not None:
            send_wheel(int(mx), int(my),
                       int(round(scroll_y * _WHEEL_PX_PER_NOTCH)))
        return
    if can_throttle and player_control is not None:
        # Throttle direction: a wheel-up gesture must INCREASE speed. The
        # raw accumulator sign is inverted relative to that on the target
        # platform (confirmed in live verify), so negate it here. The panel
        # path above keeps the raw sign — CEF expects the accumulator's own
        # direction.
        notches = -int(round(scroll_y))
        if notches:
            player_control.nudge_throttle(notches)


def _apply_input(view_mode, player_control, director,
                 *, player, dt, h) -> None:
    """Per-tick input dispatch.

    Exterior mode drives both ship and camera from the keyboard. Bridge
    mode keeps the ship-physics integration running (engines keep
    coasting; angular rates ramp toward zero since no input is held)
    by calling player_control.apply() with a no-input reader, but does
    not advance the orbit camera so its state is preserved for when we
    toggle back to exterior.
    """
    if view_mode.is_exterior:
        player_control.apply(player, dt, h)
        director.chase.apply(dt, h)
    else:
        player_control.apply(player, dt, _NO_INPUT)


def _compute_camera(view_mode, director, *, player, dt, pose_of=None) -> tuple:
    """Per-tick camera dispatch.

    Bridge mode anchors at the ship origin looking along ship-Y
    forward. Exterior mode delegates to the director, which chooses
    between Chase Mode (free orbit) and Tracking Mode (two-angle
    solver). Returns (eye, look_at, up) as 3-tuples in world space.

    `pose_of(obj) -> (loc, rot)` optionally supplies the render-interpolated
    player pose (smooth-motion fix) so the camera anchors on exactly what the
    renderer draws when the player ship is integrated on the 60 Hz sim tick
    (helm-AI / waypoint control). When None, the live pose is read directly.
    """
    if pose_of is not None:
        loc, rot = pose_of(player)
    else:
        loc = player.GetWorldLocation()
        rot = player.GetWorldRotation()
    # Speed-linked FOV, fed in BOTH view modes so the exterior view never
    # opens on a stale boost after time on the bridge. Forward component
    # only: astern narrows, a lateral shove counts for nothing.
    director.set_speed(_player_forward_speed_gups(player, rot))
    try:
        fb_w, fb_h = host_io.framebuffer_size()
        if fb_h > 0:
            director.set_aspect(fb_w / fb_h)
    except Exception as _e:
        # no host / fake host_io: keep the solver's current aspect
        dev_mode.log_swallowed("exterior camera aspect", _e)
    if view_mode.is_bridge:
        fwd = rot.GetCol(1)
        up  = rot.GetCol(2)
        eye    = (loc.x, loc.y, loc.z)
        target = (loc.x + fwd.x, loc.y + fwd.y, loc.z + fwd.z)
        up_vec = (up.x, up.y, up.z)
        return eye, target, up_vec
    return director.compute(player=player, dt=dt, pose_of=pose_of)


def _player_forward_speed_gups(player, rot) -> float:
    """velocity · ship-forward (rot.GetCol(1)) in GU/s — negative astern —
    or 0 when the object has no real velocity surface (an unimplemented
    BC method is an explicit stub, so ask the MRO)."""
    from engine.core.ids import implements
    if player is None or not implements(player, "GetVelocityTG"):
        return 0.0
    try:
        v = player.GetVelocityTG()
        f = rot.GetCol(1)
        return v.x * f.x + v.y * f.y + v.z * f.z
    except Exception:
        return 0.0


# ── ViewscreenZoomTarget (VZT) framing ─────────────────────────────────────────
# The bridge viewscreen auto-focuses the player's current target (BC's
# first-valid-wins viewscreen mode chain), rendering the SAME framing the
# exterior view shows when holding Z (camera_zoom_target): eye placed close
# behind the target on the ship->target axis, looking at the target's
# subsystem aim point, FOV unchanged from the exterior view (never narrowed).
# Lengths in game units.
VS_NEAR: float = SCENE_NEAR_GU
VS_FAR: float = SCENE_FAR_GU
# Viewscreen RTT shape: always 16:9 (renderer/viewscreen_rtt_size.h
# width_for_height); only its size follows the screen footprint.
VS_ASPECT: float = 640.0 / 360.0

from engine.cameras import zoom_fit as _zoom_fit  # noqa: E402
# Eased eye distance for the viewscreen target feed, persistent across frames.
_VS_ZOOM_SMOOTHER = _zoom_fit.DistanceSmoother()


def _viewscreen_feed_target(player):
    """The object the viewscreen target feed is watching, or None.

    The frame-to-frame `_vs_last_player_target` compare stands in for
    Camera.PlayerTargetChanged (we never dispatch ET_TARGET_WAS_CHANGED), so a
    mission's ViewscreenWatchObject persists until the player retargets.
    Idempotent within a frame: a second call finds the memory already current.
    Liveness is the caller's concern."""
    if player is None:
        return None
    game = Game_GetCurrentGame()
    if game is None:
        return None
    cam = game.GetPlayerCamera()
    if cam is None:
        return None
    mode = cam.GetNamedCameraMode("ViewscreenZoomTarget")   # Target holder only
    if mode is None:
        return None
    cur = player.GetTarget()
    if cur is not cam._vs_last_player_target:      # stands in for PlayerTargetChanged
        mode.SetAttrIDObject("Target", cur)
        cam._vs_last_player_target = cur
    return mode.GetAttrIDObject("Target")


def drive_viewscreen_bars(r, player, target) -> None:
    """Push this frame's target-feed readout, or clear it (no target, dead
    target, hail, forward view, bridge off all pass target=None)."""
    bars = build_viewscreen_bars(player, target)
    if bars.get("visible"):
        r.set_viewscreen_bars(bars["name"], bars["detail"], bars["dot_rgb"])
    else:
        r.clear_viewscreen_bars()


def _viewscreen_scene_feed(player, forward_fov, dt=None):
    """Resolve the ViewscreenZoomTarget scene feed: the SAME framing the
    exterior view shows when holding Z (camera_zoom_target), rendered into the
    bridge viewscreen RTT. Returns (eye, target, up, fov_y_rad, near, far) or
    None to leave the plain forward feed.

    BC's viewscreen mode chain is first-valid-wins, so a live Target IS the
    engagement. The frame-to-frame `_vs_last_player_target` compare stands in for
    Camera.PlayerTargetChanged (we never dispatch ET_TARGET_WAS_CHANGED), which
    lets MissionLib.ViewscreenWatchObject(obj) persist until the player retargets.

    Framing reuses engine.cameras.tracking._TrackingCamera in ZoomTarget mode —
    the same fit-to-frame solver the exterior Z zoom uses: the whole target
    fits the viewscreen's aspect (VS_ASPECT), the eye sits behind it on the
    ship->target axis, and the look-at is the target's box centre. The eye
    distance is smoothed across frames by _VS_ZOOM_SMOOTHER (snaps on
    retarget, held while `dt` is 0 under pause); the pose itself is rigid
    (compute dt=None).

    Pull-model: reads SDK state, never writes bridge_flag()/GetRenderedSet()."""
    if player is None:
        _VS_ZOOM_SMOOTHER.reset()
        return None
    from engine.appc.camera_modes import _target_alive
    tgt = _viewscreen_feed_target(player)
    if not _target_alive(tgt):
        _VS_ZOOM_SMOOTHER.reset()
        return None                                  # -> ViewscreenForward

    from engine.cameras.tracking import _TrackingCamera
    tc = _TrackingCamera()
    tc.set_ship_radius(max(player.GetRadius(), 1e-6))
    tc.enter_zoom_target()
    # Solved in the VIEWED set's coordinates, like the exterior camera: the
    # player and the watched object are each moved into them (_view_pose_of).
    pose_of = _view_pose_of(None, _frames.viewing_set())
    tc.v_fov_rad = forward_fov
    tc.aspect = VS_ASPECT
    eye, look_at, up = tc.compute(
        player=player, target=tgt, dt=None, pose_of=pose_of,
        distance_filter=lambda t, d: _VS_ZOOM_SMOOTHER.step(id(t), d, dt))
    return (eye, look_at, up, forward_fov, VS_NEAR, VS_FAR)


def _push_viewscreen_target(r, scene_feed, ship_instances) -> None:
    """Push the render instance id of the ship the viewscreen's scene feed
    frames (its ViewscreenZoomTarget "Target", resolved by
    _viewscreen_scene_feed this frame), or -1 when the viewscreen frames no
    target (`scene_feed` None: forward or comm feed) or that target has no
    render instance. On the viewscreen render only that hull draws decks and
    rooms behind its holes (renderer/hull_interior_policy.h). Pushed every
    frame, so a stale target never lingers."""
    iid = -1
    if scene_feed is not None and ship_instances:
        game = Game_GetCurrentGame()
        cam = game.GetPlayerCamera() if game is not None else None
        mode = (cam.GetNamedCameraMode("ViewscreenZoomTarget")
                if cam is not None else None)
        tgt = mode.GetAttrIDObject("Target") if mode is not None else None
        if tgt is not None:
            iid = ship_instances.get(tgt, -1)
    r.set_viewscreen_target_instance(iid)


def _push_target_reticle(r, player) -> None:
    """Feed the target reticle pass (a SPACE-pass overlay drawn with the
    exterior camera): the payload's target centre and sub-target point in
    render space. A target outside the viewed frame is not drawn."""
    from dataclasses import replace
    payload = build_target_reticle(player)
    if payload.visible:
        view = _frames.viewing_set()
        tset = _frames.containing_set(player.GetTarget())
        centre = _frames.to_render(view, tset, *payload.ship_center)
        if centre is None:
            payload = replace(payload, visible=False)
        else:
            sub = payload.subtarget_pos
            payload = replace(
                payload, ship_center=centre,
                subtarget_pos=(_frames.to_render(view, tset, *sub)
                               if sub is not None else None))
    r.set_target_reticle(payload)


def _select_viewscreen_source(r, comm_feed, scene_feed):
    """Push the viewscreen RTT source for this frame with precedence
    comm hail > VZT scene > forward. `comm_feed` is the tuple already resolved
    by _active_comm_feed (or None); `scene_feed` is _viewscreen_scene_feed's
    return (or None). Exactly one of comm/scene is active at a time; the other
    source is always cleared, so an unset source can never linger.
    Returns "comm" | "scene" | "forward"."""
    if comm_feed is not None:
        # Caller renders the comm source (it owns the set-bounds framing); we
        # only guarantee the scene source is cleared so it can't co-render.
        r.clear_viewscreen_scene_source()
        return "comm"
    r.clear_viewscreen_comm_source()
    if scene_feed is not None:
        # The VZT camera is a SPACE camera: solved in view coordinates
        # (_viewscreen_scene_feed), pushed relative to the render origin.
        eye, look_at, *rest = scene_feed
        r.set_viewscreen_scene_source(_frames.view_to_render(tuple(eye)),
                                      _frames.view_to_render(tuple(look_at)),
                                      *rest)
        return "scene"
    r.clear_viewscreen_scene_source()
    return "forward"


def _active_cutscene_camera():
    """If the rendered set has an active cutscene camera with a live mode,
    return (camera, mode); else None.

    Mission scripts do ChangeRenderedSet(space_set) + CutsceneCameraBegin +
    a camera-mode action (LockedView/ChaseCam/TargetWatch), which pushes a
    CameraMode onto the set's active camera. When that's present we drive the
    exterior view from the mode (see the exterior branch below). Otherwise we
    fall through to the player director, unchanged.

    Gated on a live IsValid() mode so plain comm 'maincamera's, mode-less
    cameras, and dead-target modes all return None and the director resumes.

    Precedence (BC's): the rendered set's live cutscene camera wins; the
    cinematic-mode (F9) branch runs only when that yields nothing; the final
    fallback is the director (None). Evidence for the ordering:
    AI/Compound/DockWithStarbase.py SetupCutscene enters cinematic mode AND
    installs an authored "DockingCam" (CutsceneCameraBegin + Camera.Placement
    + MakeRenderedSet) — in BC the set camera renders the docking sweep even
    though the cinematic window holds focus and the player camera's resolved
    mode is valid. If cinematic focus outranked the set camera, that authored
    sweep would be dead code.

    While cinematic mode is active with no set cutscene camera, the player
    camera's hierarchy-RESOLVED mode drives the exterior view. The default
    InvalidCinematic->DropAndWatch edge now resolves to a real DropAndWatchMode
    (engine/appc/camera_modes.py), so bare F9 gives BC's flyby shot as soon as
    SetPlayer has wired its Target; with no player ship that mode fails
    IsValid() and we fall through as if cinematic mode were off.
    """
    import App as _App
    from engine.core import ids as _ids
    rendered = _App.g_kSetManager.get_explicit_rendered_set()
    if rendered is not None and _is_bridge_set(rendered):
        # A bridge-set camera is a BRIDGE shot, not an exterior one: it is
        # handled by _bridge_cutscene_camera() and drives the bridge camera.
        rendered = None
    if rendered is not None:
        get_active = getattr(rendered, "GetActiveCamera", None)
        cam = get_active() if callable(get_active) else None
        if cam is not None:
            get_mode = getattr(cam, "GetCurrentCameraMode", None)
            mode = get_mode() if callable(get_mode) else None
            if mode is not None and mode.IsValid():
                return (cam, mode)
    _top = _App.TopWindow_GetTopWindow()
    # implements(), not getattr-with-default: a TGObject-derived test double
    # vends a truthy callable _Stub for unknown names, which would wrongly
    # enter this branch (engine/core/ids.py convention; final-review finding).
    if _top is not None and _ids.implements(_top, "is_cinematic_active") \
            and _top.is_cinematic_active():
        _game = _App.Game_GetCurrentGame()
        _pcam = _game.GetPlayerCamera() if _game is not None else None
        if _pcam is not None:
            _mode = _pcam.GetCurrentCameraMode()       # hierarchy-resolved
            if _mode is not None and _mode.IsValid():
                return (_pcam, _mode)
    return None


def _is_bridge_set(pSet) -> bool:
    """The same bridge test _resolve_active_set uses."""
    from engine.appc.bridge_set import BridgeSet
    return isinstance(pSet, BridgeSet) or pSet.GetName() == "bridge"


def _bridge_cutscene_camera():
    """(camera, mode) when the bridge set's active camera holds a live
    PlacementMode, else None.

    Every SDK camera action aimed at the bridge is PlacementWatch or
    PlacementOffsetWatch (223 uses, 18 missions) and both build a
    PlacementMode. Gating on the mode TYPE -- not on the camera or the rendered
    set -- covers shots on a CutsceneCameraBegin camera and on the bridge
    maincamera alike (E4M4 MissionFailDialog), and shots in cutscenes that never
    ChangeRenderedSet("bridge") (E3M2 BerkeleyIntro), while never matching the
    Galaxy seated GalaxyBridgeCaptain mode. Bridge placements are bridge-local
    render coordinates (Player Cam == the maincamera == the captain eye), so the
    pose needs no conversion. Spec 2026-10-13-bridge-cutscene-camera-design."""
    import App as _App
    from engine.appc.camera_modes import PlacementMode
    bridge = _App.g_kSetManager.GetSet("bridge")
    if bridge is None:
        return None
    get_active = getattr(bridge, "GetActiveCamera", None)
    cam = get_active() if callable(get_active) else None
    if cam is None:
        return None
    get_mode = getattr(cam, "GetCurrentCameraMode", None)
    mode = get_mode() if callable(get_mode) else None
    if isinstance(mode, PlacementMode) and mode.IsValid():
        return (cam, mode)
    return None


def _sync_bridge_mode_pose(bridge_camera, dt, *, exterior_active, paused) -> None:
    """Feed a live bridge PlacementWatch shot into the bridge camera's
    mode-pose slot, or clear it. Paused: leave the slot alone so the shot holds.
    An exterior cutscene camera owning the frame clears it (exterior wins)."""
    if paused:
        return
    bcc = None if exterior_active else _bridge_cutscene_camera()
    if bcc is None:
        bridge_camera.clear_mode_pose()
        return
    eye, target, up = _cutscene_pose(bcc[1], dt)
    bridge_camera.set_mode_pose(eye, target, up)


def _cutscene_pose(mode, dt, pose_of=None):
    """Convert a cutscene CameraMode's Update() result — (eye, forward_dir, up)
    in world game units — into the (eye, look_at_point, up) triple the main
    scene camera consumes. Update returns a forward DIRECTION; r.set_camera
    expects a look-at POINT, so add eye. (Fixes the direction-as-point seam the
    merged in-space controller (365207f7) shipped with.)

    `pose_of` is threaded into the mode so a camera locked/chasing a ship
    anchors on the render-interpolated pose (smooth-motion fix) — otherwise the
    camera tracks the ship's 60 Hz-stepped live pose and the whole view judders
    on a high-refresh display."""
    eye, fwd, up = mode.Update(dt, pose_of)
    look_at = (eye[0] + fwd[0], eye[1] + fwd[1], eye[2] + fwd[2])
    return (eye, look_at, up)


def _update_ui_for_tick(player, view_mode, session, active_set) -> None:
    """CEF integration hook — Stage 2 wires this up. Currently a no-op."""
    return


def _bridge_overlay_dirs(tex_rel) -> list:
    """The replacements-overlay dirs holding project-authored PBR maps for a
    stock bridge's textures (spec 2026-10-08-bridge-emitters §9.2). Resolved
    at use; [] when the overlay has nothing there."""
    return [str(d) for d in _mods.replacements().dirs_for(tex_rel)]


def _set_texture_dirs(nif, env, fallback=None) -> list:
    """Texture search dirs for a set's NIF (bridge, viewscreen, comm set).

    The LoadModel env folder first (else `fallback`, else BC's
    <NIF folder>/High), then the NIF's own folder, as for ships
    (_ship_texture_search): bridge packs ship their textures flat beside the
    NIF while the script names a High/ folder (Intrepid Bridge 2.0), and BC
    found them. The stock tier folder stays LAST because the interior sibling
    policy reads the last dir as the stock folder (model_build.cc
    sibling_dirs_for).
    """
    import posixpath as _pp
    nif_dir = _pp.dirname(str(nif).replace("\\", "/"))
    tier = (env or fallback or nif_dir + "/High").replace("\\", "/").rstrip("/")
    tier_dirs = [str(p) for p in _paths.game_asset_dirs(tier)]
    own = [str(p) for p in _paths.game_asset_dirs(nif_dir)] if nif_dir else []
    out = []
    for d in (*tier_dirs[:-1], *own, tier_dirs[-1]):
        if d not in out:
            out.append(d)
    return out


def realize_set(controller, r, set_obj, *, is_bridge: bool,
                comm_set_id: int = None) -> None:
    """Realize any SDK set's renderable content into the renderer.

    Generic replacement for the retired bridge-specific realize functions
    (geometry, viewscreen, officer placement). Honors the SDK calls that
    declared the content:
      - bridge: BridgeObjectClass carrier (set.GetObject("bridge").nif)
      - comm:   set.GetBackgroundModelNIF()  (SetBackgroundModel)
    Idempotent + leak-free: a carrier that already has a render instance is
    reused; a fresh carrier (set rebuild) destroys the prior instance first.

    `comm_set_id` (comm sets only): a small positive int the caller allocated
    for this set; every comm instance created here is tagged via
    r.set_comm_set_id so the bridge pass can render this set into the
    viewscreen RTT.
    """
    import App as _App
    set_name = set_obj.GetName()

    # ── Background geometry ────────────────────────────────────────────────
    if is_bridge:
        carrier = set_obj.GetObject("bridge")
        nif = getattr(carrier, "nif", None) if carrier is not None else None
    else:
        carrier = set_obj
        nif = set_obj.GetBackgroundModelNIF()

    # NOTE: use __dict__, not getattr — the comm carrier is a SetClass, whose
    # catch-all __getattr__ (removed in Stage 4d) returned a truthy
    # _RendererStub for any unknown attribute, so getattr(carrier,
    # "render_instance", None) was NEVER None and the room geometry never
    # realized. __dict__ sees only real attributes.
    if nif and carrier.__dict__.get("render_instance") is None:
        if is_bridge and controller.bridge_instance is not None:
            try:
                r.destroy_instance(controller.bridge_instance)
            except Exception as _e:
                dev_mode.log_swallowed("destroy bridge instance", _e)
            controller.bridge_instance = None
            _bridge_runtime = getattr(controller, "bridge_runtime", None)
            if _bridge_runtime is not None:
                _bridge_runtime.detach()
        elif not is_bridge:
            # Mission swap re-realizes this comm set against a fresh SetClass
            # carrier (reset_sdk_globals cleared g_kSetManager._sets), so this
            # guard is True. Tear down the prior load's comm instances for this
            # set — room geometry AND posed characters share the per-set list —
            # and reset it before re-realizing, or they orphan in the Pass::Comm
            # scenegraph and comm_instances_by_set grows unbounded. Gated by the
            # fresh-carrier geometry guard so a same-carrier re-realize (guard
            # False) skips teardown and recreate together, staying consistent.
            # Mirrors the bridge officer-instance teardown below.
            _prior = controller.comm_instances_by_set.get(set_name, [])
            if _prior and dev_mode.is_enabled():
                print("[host_loop] comm-set %r swap: tearing down %d prior "
                      "instance(s)" % (set_name, len(_prior)), flush=True)
            for _iid in _prior:
                try:
                    r.destroy_instance(_iid)
                except Exception as _e:
                    dev_mode.log_swallowed("destroy comm instance (teardown)", _e)
            controller.comm_instances_by_set[set_name] = []

        nif_abs = str(_paths.game_asset(nif))
        env = _App.g_kModelManager.env_for(nif)
        if env:
            tex_rel = env
        else:
            # No LoadModel-recorded env — comm sets declare geometry via
            # SetBackgroundModel, not LoadModel, so env_for is None. Set
            # textures live in <model_dir>/High by BC convention; use that
            # rather than the DBridge fallback (which holds only DBridge's tgas).
            import posixpath as _pp
            tex_rel = _pp.dirname(nif) + "/High"
        tex_abs = _set_texture_dirs(nif, tex_rel)
        if is_bridge:
            handle = r.load_model(nif_abs, tex_abs, interior=True,
                                  sibling_overlay_dirs=_bridge_overlay_dirs(tex_rel))
            iid = r.create_bridge_instance(handle)
        else:
            # A comm/remote set is non-critical: if its NIF or a texture fails
            # to load, log and skip so one bad set can't abort the whole mission.
            try:
                handle = r.load_model(nif_abs, tex_abs, interior=True)
            except Exception as _e:
                dev_mode.log_swallowed("comm set load_model %r" % set_name, _e)
                handle = None
            iid = r.create_comm_instance(handle) if handle is not None else None
        if iid is not None:
            r.set_world_transform(iid, IDENTITY_MAT4)
            # Unconditional: a comm carrier is a plain SetClass with no
            # render_instance until this line sets it. A hasattr() guard here
            # was only ever True through SetClass's catch-all __getattr__
            # (removed in Stage 4d); without the write, the per-tick
            # _realize_comm_sets sweep rebuilt every comm room each tick.
            carrier.render_instance = iid
            controller.nif_to_handle[nif_abs] = handle
            if is_bridge:
                controller.bridge_instance = iid
                controller.current_bridge_nif_abs = nif_abs
                _bridge_runtime = getattr(controller, "bridge_runtime", None)
                if _bridge_runtime is not None:
                    _bridge_runtime.attach(iid)
            else:
                controller.comm_instances_by_set.setdefault(set_name, []).append(iid)
                _tag_comm_instance(r, iid, comm_set_id)

    # ── Viewscreen (bridge only) ───────────────────────────────────────────
    if is_bridge:
        from engine.appc.bridge_set import ViewScreenObject
        vs = set_obj.GetViewScreen()
        if isinstance(vs, ViewScreenObject) and vs.render_instance is None:
            if controller.viewscreen_instance is not None:
                try:
                    r.destroy_instance(controller.viewscreen_instance)
                except Exception as _e:
                    dev_mode.log_swallowed("destroy viewscreen instance", _e)
                controller.viewscreen_instance = None
            vs_nif_abs = str(_paths.game_asset(vs.nif))
            vs_env = _App.g_kModelManager.env_for(vs.nif)
            vs_tex = _set_texture_dirs(vs.nif, vs_env, fallback=DBRIDGE_TEX_REL)
            vs_handle = r.load_model(vs_nif_abs, vs_tex, interior=True)
            vs_iid = r.create_bridge_instance(vs_handle)
            r.set_world_transform(vs_iid, IDENTITY_MAT4)
            vs.render_instance = vs_iid
            controller.viewscreen_instance = vs_iid
            controller.nif_to_handle[vs_nif_abs] = vs_handle
            r.set_viewscreen_model(vs_handle)
            vs.SetIsOn(1)
            controller.viewscreen_obj = vs

    # ── Characters ─────────────────────────────────────────────────────────
    # Characters: tear down prior officer instances before re-placing (mission
    # swap re-realizes the bridge set; without this the old instances leak).
    if is_bridge:
        # Clear every character's realisation tags BEFORE destroying its
        # instance, or _place_one_character's idempotency guard (_render_
        # instance is not None) skips it forever below. On a mission swap
        # _iter_set_characters(set_obj) enumerates fresh, untagged
        # characters -- nothing here has a tag, so this is a no-op and the
        # mission-swap path stays byte-identical. On a runtime bridge swap
        # (LoadBridge.Load's "set exists, different config" branch) the SAME
        # CharacterClass objects remain in the set with stale tags from the
        # prior realise -- exactly the case this loop must catch.
        from engine.bridge_character_anim import get_controller as _get_anim_ctrl
        _anim_ctrl = _get_anim_ctrl()
        for character in _iter_set_characters(set_obj):
            _iid = getattr(character, "_render_instance", None)
            if _iid is None:
                continue
            if _anim_ctrl is not None:
                try:
                    # stop() evicts the live/pending transient clip (firing
                    # any on_complete so a waiting TGSequence never hangs);
                    # forget_instance() additionally drops the iid's idle/
                    # breathe registration, which stop() deliberately leaves
                    # alone for a still-live character.
                    _anim_ctrl.stop(character)
                    _anim_ctrl.forget_instance(_iid)
                except Exception as _e:
                    dev_mode.log_swallowed(
                        "bridge anim controller teardown", _e)
            try:
                del character._render_instance
            except AttributeError:
                pass
            try:
                del character._placed_location
            except AttributeError:
                pass
        for _iid in controller.officer_instances:
            try:
                r.destroy_instance(_iid)
            except Exception as _e:
                dev_mode.log_swallowed("destroy officer instance (teardown)", _e)
        controller.officer_instances = []
    for character in _iter_set_characters(set_obj):     # same enumeration the
        _place_one_character(controller, r, character,  # old officer loop used
                             set_name, is_bridge, comm_set_id=comm_set_id)


def _realize_bridge(controller, r) -> None:
    """Realise the SDK "bridge" set: its config module's sounds, the
    captain's-chair camera parameters, and the model/viewscreen/officer
    render instances. Called from the post-load hook and again by
    _reconcile_bridge_config whenever the set's config name changes at
    runtime (a QuickBattle RecreatePlayer that loads a different bridge).

    Deliberately NOT here: wire_after_mission_load, resolve_officer_menu_
    layout and the hit-reaction re-registration. LoadBridge.Load on an
    existing set neither rebuilds menus nor recreates characters -- it only
    re-ConfigureCharacters them -- so those stay post-load-only.
    """
    global _BRIDGE_CAMERA_EYE, _BRIDGE_CAMERA_MOVE
    global _BRIDGE_ZOOM_MIN, _BRIDGE_ZOOM_MAX, _BRIDGE_ZOOM_TIME, _BRIDGE_ZOOM_CAM
    import App as _App
    from engine.appc.bridge_set import BridgeSet
    _bridge = _App.g_kSetManager.GetSet("bridge")
    # Documented SDK deviation: LoadBridge.Load never calls the bridge config
    # module's LoadSounds() -- see engine/bridge_sounds.py.
    from engine import bridge_sounds
    bridge_sounds.load_bridge_module_sounds(_bridge)
    _cam = _bridge.GetCamera("maincamera") if _bridge is not None else None
    if _cam is not None and hasattr(_cam, "position"):
        # The seated captain eye is the bridge's pushed camera MODE's
        # BasePosition, NOT the camera's .position (GalaxyBridge pushes a
        # PlaceByDirection mode; Sovereign pushes none).
        _mode = (_cam.GetCurrentCameraMode()
                 if hasattr(_cam, "GetCurrentCameraMode") else None)
        _base = _mode.GetAttrPoint("BasePosition") if _mode is not None else None
        if _base is not None:
            _BRIDGE_CAMERA_EYE = (_base.x, _base.y, _base.z)
            _mov = _mode.GetAttrPoint("Movement")
            if _mov is not None:
                _BRIDGE_CAMERA_MOVE = ((_mov.x, _mov.y, _mov.z),
                                       _mode.GetAttrFloat("StartMoveAngle"),
                                       _mode.GetAttrFloat("EndMoveAngle"))
            else:
                _BRIDGE_CAMERA_MOVE = None
        else:
            _BRIDGE_CAMERA_EYE = getattr(_cam, "base_position", None) or _cam.position
            _BRIDGE_CAMERA_MOVE = None
        _BRIDGE_ZOOM_MIN = _cam.GetMinZoom()
        _BRIDGE_ZOOM_MAX = _cam.GetMaxZoom()
        _BRIDGE_ZOOM_TIME = _cam.GetZoomTime()
        _BRIDGE_ZOOM_CAM = _cam
    if _bridge is not None:
        realize_set(controller, r, _bridge, is_bridge=True)
        controller.realized_bridge_config = (
            _bridge.GetConfig() if isinstance(_bridge, BridgeSet) else "")


def _reconcile_bridge_config(controller, r) -> bool:
    """Per-tick: re-realise the bridge if its SDK config name changed since
    the last realise. Returns True when it did. No-op with no bridge set.

    Gated on isinstance(_bridge, BridgeSet), NOT hasattr(_bridge, "GetConfig")
    -- SetClass carries an explicit stub for every BC renderer name (Stage
    4d), so hasattr is True for those on any set and would not gate.
    """
    import App as _App
    from engine.appc.bridge_set import BridgeSet
    _bridge = _App.g_kSetManager.GetSet("bridge")
    if not isinstance(_bridge, BridgeSet):
        return False
    if _bridge.GetConfig() == controller.realized_bridge_config:
        return False
    _realize_bridge(controller, r)
    return True


def realize_all_sets(controller, r) -> None:
    """Realize every SDK-created set into the renderer after mission load.

    The 'bridge' set is the player bridge; any other set that declared a
    background model or characters is a comm/remote set. Replaces the old
    bridge-specific geometry / viewscreen / officer-placement call sequence —
    the bridge is now just one set realized through the generic realize_set
    path.
    """
    import App as _App
    mgr = _App.g_kSetManager
    for name, s in list(mgr.iter_sets()):          # use the manager's set map
        if name == "bridge":
            realize_set(controller, r, s, is_bridge=True)
    _realize_comm_sets(controller, r)


def _realize_comm_sets(controller, r) -> None:
    """Realize every comm/remote set (one that declares a background model or
    characters) that isn't realized yet, allocating it a stable comm_set_id.

    Runs at load (from _after_mission_loaded) AND once per tick, so a comm set
    created LATE gets realized too. E6M2's FedOutpostSet_Graff is built lazily
    by Systems/Starbase12/Starbase12_S.SetupGraffSet when the player docks —
    long after the one-shot load-time realize pass — so without a per-tick sweep
    its room geometry (fedoutpost.nif) and Graff's model never realize and its
    viewscreen shows a black void (no comm_set_id => _active_comm_feed can't
    resolve the feed either).

    Idempotent + cheap: realize_set skips already-built instances (render_instance
    guard) and a set keeps its existing id, so per-tick this is a dict-vs-
    iter_sets diff over a handful of sets. comm_set_id allocation stays
    monotonic (max existing + 1) so an already-tagged set is never renumbered.
    """
    import App as _App
    mgr = _App.g_kSetManager
    ids = controller.comm_set_ids
    next_id = (max(ids.values()) + 1) if ids else 1
    for name, s in list(mgr.iter_sets()):
        if name == "bridge":
            continue
        _nif = s.GetBackgroundModelNIF()
        _chars = _iter_set_characters(s) or []
        if _nif is None and not _chars:
            continue
        comm_set_id = ids.get(name)
        if comm_set_id is None:
            comm_set_id = next_id
            ids[name] = comm_set_id
            next_id += 1
        # create_comm_instance is a REQUIRED renderer binding (validated at
        # boot), so it is always present.
        realize_set(controller, r, s, is_bridge=False, comm_set_id=comm_set_id)


def _iter_set_characters(set_obj):
    """Enumerate every CharacterClass in a set — the same walk the old
    bridge-officer loop used (GetClassObjectList(CharacterClass))."""
    from engine.appc.characters import CharacterClass
    return set_obj.GetClassObjectList(CharacterClass)


def _live_bridge_characters():
    """Realised, visible bridge officers (each carries _render_instance set by
    _place_one_character). Empty when no bridge set exists."""
    import App as _App
    bridge = _App.g_kSetManager.GetSet("bridge")
    if bridge is None:
        return []
    return [c for c in _iter_set_characters(bridge)
            if getattr(c, "_render_instance", None) is not None and not c.IsHidden()]


def _live_speech_characters(controller):
    """Every realised character lip-sync may need to drive: the player-bridge
    officers PLUS the comm-set characters (a hailing Soams / Admiral on the
    viewscreen). The lip-sync resolver matches the crew-speech speaker by name
    against this list, so a comm speaker omitted here gets subtitles + audio but
    a frozen mouth (its viseme textures are uploaded; only the driver misses it).
    Comm characters are included whenever they carry a render instance —
    visibility is handled by the renderer, and only the named speaker is ever
    driven, so a momentarily-hidden instance is harmless."""
    import App as _App
    chars = list(_live_bridge_characters())
    for set_name in getattr(controller, "comm_set_ids", {}):
        s = _App.g_kSetManager.GetSet(set_name)
        if s is None:
            continue
        chars.extend(c for c in _iter_set_characters(s)
                     if getattr(c, "_render_instance", None) is not None)
    return chars


def _sync_comm_character_visibility(controller, r) -> None:
    """Drive each realized comm-set character's instance visibility from its SDK
    IsHidden() flag.

    Comm characters are assembled up front but start hidden (SetHidden(1) in the
    mission setup). MissionLib.ViewscreenOn un-hides just the hailing character
    (SetHidden(0)) at runtime; this per-frame sync turns that flag into actual
    renderer visibility, so the hailing character appears on the viewscreen and
    the rest of the room's characters stay hidden. Cheap: a handful of
    characters across the mission's comm sets."""
    import App as _App
    for set_name in getattr(controller, "comm_set_ids", {}):
        s = _App.g_kSetManager.GetSet(set_name)
        if s is None:
            continue
        for ch in _iter_set_characters(s):
            iid = getattr(ch, "_render_instance", None)
            if iid is None:
                continue
            try:
                # hull-visibility-guard: bridge/set character, not a hull
                r.set_visible(iid, not ch.IsHidden())
            except Exception as _e:
                dev_mode.log_swallowed("comm char visibility sync", _e)


def _bridge_characters_for_sync(controller):
    """Every realized-or-not bridge CharacterClass (the player bridge set). Split
    out so the visibility sync is unit-testable without a live set manager."""
    import App as _App
    s = _App.g_kSetManager.GetSet("bridge")
    if s is None:
        return []
    return list(_iter_set_characters(s))


def _sync_bridge_character_station(controller, r) -> None:
    """Re-pose any realized bridge character whose SDK location changed since it
    was last placed — the station analogue of _sync_bridge_character_visibility.

    Station placement is otherwise applied to the renderer exactly ONCE per
    bridge load (_realize_character_instance, guarded by _render_instance), and
    the only other runtime re-pose is the AT_MOVE walk controller. But the SDK
    also re-stations officers by hard teleport, with a bare SetLocation and no
    walk — and CharacterClass.SetLocation is a pure data write. The motivating
    case is E1M1's "press s to skip introduction":

        E1M1.PutEveryoneInSeats (E1M1.py:2582/2584)
            g_pSaffi.SetLocation("DBCommander")
            g_pPicard.SetLocation("DBGuest")

    Skip while those two are on their feet and, without this sync, they keep the
    standing pose forever — the SDK thinks they are seated, the renderer does
    not. ~30 further SDK sites do the same (E7M1:2616 pSaalek -> EBL1M,
    E4M4:953/1513, E3M2:1060, Ep2Cutscene:47 …), most of them cutscene teleports
    into or out of the turbolift.

    Cheap: a handful of bridge characters, and the whole body is skipped unless
    a location actually differs. _placed_location is the tag written by every
    path that DOES pose a character (realize + walk settle), so a just-settled
    walk is never re-snapped onto its placement clip.
    """
    from engine.appc.bridge_placement import capture_placement
    _MISSING = object()
    for ch in _bridge_characters_for_sync(controller):
        try:
            iid = getattr(ch, "_render_instance", None)
            if iid is None:
                # Not realized: the walk controller places it when it appears.
                continue
            location = ch.GetLocation()
            if location == getattr(ch, "_placed_location", _MISSING):
                continue
            # Accept the change even when it turns out to be unplaceable, so an
            # unknown location does not re-run the SDK's SetPosition every frame.
            ch._placed_location = location
            placement = capture_placement(ch)
            if not placement:
                continue
            _restation_character(r, ch, placement)
        except Exception as _e:
            dev_mode.log_swallowed("bridge char station sync", _e)


def _restation_character(r, character, placement) -> None:
    """Snap an ALREADY-REALIZED character onto a placement clip's at-station pose
    and resume breathing there.

    The realize path bakes the placement clip into assemble_officer as clip 0;
    here the instance already exists, so the clip is appended with
    load_instance_clip and sampled by the same set_instance_rest_pose call (which
    unbinds every channel, so a stale gesture cannot fight the new pose)."""
    from engine.appc.bridge_placement import capture_breathing
    iid = character._render_instance
    path = str(_paths.game_asset(placement["clip_nif"]))
    idx = r.load_instance_clip(iid, path)
    if idx is None or idx < 0:
        return
    r.set_instance_rest_pose(iid, idx, placement["sample_at_start"])
    breathing = capture_breathing(character)
    if not breathing:
        return
    bidx = r.load_instance_clip(iid, str(_paths.game_asset(breathing["clip_nif"])))
    if bidx is None or bidx < 0:
        return
    r.play_instance_idle(iid, bidx)
    from engine.bridge_character_anim import get_controller
    _ca = get_controller()
    if _ca is not None:
        _ca.set_idle(iid, bidx)


def _sync_bridge_character_visibility(controller, r) -> None:
    """Drive each realized bridge character's instance visibility from its SDK
    IsHidden() flag — the bridge analogue of _sync_comm_character_visibility.

    Bridge walk-on characters (E1M1 Picard/Saffi) are realized on demand and
    revealed by the walk controller's SetHidden(0); this per-frame sync turns any
    IsHidden toggle into actual renderer visibility. Cheap: a handful of bridge
    characters."""
    for ch in _bridge_characters_for_sync(controller):
        iid = getattr(ch, "_render_instance", None)
        if iid is None:
            continue
        try:
            # hull-visibility-guard: bridge character, not a hull
            r.set_visible(iid, not ch.IsHidden())
        except Exception as _e:
            dev_mode.log_swallowed("bridge char visibility sync", _e)


def _tag_comm_instance(r, iid, comm_set_id) -> None:
    """Tag a comm instance with its set's id so the bridge pass can render the
    set into the viewscreen RTT. set_comm_set_id is a REQUIRED renderer binding
    (validated at boot), so it is always present."""
    if comm_set_id is None:
        return
    try:
        r.set_comm_set_id(iid, comm_set_id)
    except Exception as _e:
        dev_mode.log_swallowed("set_comm_set_id", _e)


def _place_one_character(controller, r, character, set_name, is_bridge,
                         *, comm_set_id: int = None) -> None:
    """Pose one SDK CharacterClass at its station and create its skinned
    instance. Delegates the instance-building tail to
    _realize_character_instance; the only change is create_bridge_instance vs
    create_comm_instance and the comm_instances_by_set bookkeeping.

    Leak-free + idempotent: per-character _render_instance tag prevents
    double-placement within a load (a fresh set rebuild enumerates fresh,
    untagged characters).
    """
    from engine.appc.bridge_placement import capture_placement

    if getattr(character, "_render_instance", None) is not None:
        return                                       # already placed this load
    try:
        placement = capture_placement(character)
        if not placement:
            return
        # Bridge officers explicitly hidden (e.g. E1M1 Picard waiting in the
        # turbolift) stay unplaced. Comm-set characters are different: the SDK
        # mission setup hides them at load (SetHidden(1)) and dynamically
        # un-hides just the hailing one at runtime via
        # MissionLib.ViewscreenOn -> SetHidden(0). We must therefore build their
        # skinned instance up front (start it invisible) and drive its
        # visibility from IsHidden() each frame — see
        # _sync_comm_character_visibility. Otherwise the room renders on the
        # viewscreen but the character never does (Soams / Admiral Liu missing).
        if placement["hidden"] and is_bridge:
            return
        _realize_character_instance(
            controller, r, character, set_name, is_bridge,
            comm_set_id=comm_set_id, start_hidden=placement["hidden"])
    except Exception:
        name = ""
        try:
            name = character.GetCharacterName()
        except Exception as _e:
            dev_mode.log_swallowed("character.GetCharacterName in error path", _e)
        import traceback
        print(f"[host_loop] WARNING: failed to place character {name!r}",
              flush=True)
        traceback.print_exc()


def _realize_character_instance(controller, r, character, set_name, is_bridge,
                                *, comm_set_id: int = None,
                                start_hidden: bool = False):
    """Build the skinned instance for a character at its CURRENT placement, tag
    _render_instance, wire breathing, and register it. Returns the iid or None.

    Extracted from _place_one_character so the walk controller can realize a
    hidden bridge character on demand (AT_MOVE reveal). start_hidden hides the
    fresh instance (comm path); the walk controller passes start_hidden=False and
    reveals via SetHidden(0)."""
    from engine.appc.bridge_placement import capture_placement, capture_breathing

    placement = capture_placement(character)
    if not placement:
        return None

    def _abs(p):
        return str(_paths.game_asset(p)) if p else None

    create = r.create_bridge_instance if is_bridge else r.create_comm_instance

    ap = character.appearance()
    if not ap.get("body_nif"):
        return None

    _facial = getattr(character, "_facial_images", {}) or {}
    _slot_of = {"SpeakA": "a", "SpeakE": "e", "SpeakU": "u",
                "Blink0": "blink1", "Blink1": "blink2", "Blink2": "eyesclosed"}
    face_images = {slot: _abs(_facial[k])
                   for k, slot in _slot_of.items() if _facial.get(k)}

    model = r.assemble_officer(
        _abs(ap.get("body_nif")), _abs(ap.get("head_nif")),
        _abs(ap.get("body_tex")), _abs(ap.get("head_tex")),
        _abs(placement["clip_nif"]),
        placement["sample_at_start"],
        face_images=face_images,
    )
    iid = create(model)
    try:
        r.set_world_transform(iid, OFFICER_TRANSFORM)
        r.set_instance_rest_pose(iid, 0, placement["sample_at_start"])
    except Exception:
        try:
            r.destroy_instance(iid)
        except Exception as _e:
            dev_mode.log_swallowed("destroy officer instance (rollback)", _e)
        raise
    character._render_instance = iid
    # The station this pose belongs to. _sync_bridge_character_station compares
    # against it to spot a bare SetLocation teleport (E1M1's skip); every path
    # that poses a character must keep it current or the sync re-snaps them.
    character._placed_location = character.GetLocation()
    if start_hidden:
        try:
            # hull-visibility-guard: character, not a hull
            r.set_visible(iid, False)
        except Exception as _e:
            dev_mode.log_swallowed("char initial hide", _e)
    try:
        breathing = capture_breathing(character)
        if breathing:
            bidx = r.load_instance_clip(iid, _abs(breathing["clip_nif"]))
            if bidx is not None and bidx >= 0:
                r.play_instance_idle(iid, bidx)
                from engine.bridge_character_anim import get_controller
                _ca = get_controller()
                if _ca is not None:
                    _ca.set_idle(iid, bidx)
    except Exception as _e:
        dev_mode.log_swallowed("establish breathing", _e)
    if is_bridge:
        controller.officer_instances.append(iid)
    else:
        controller.comm_instances_by_set.setdefault(set_name, []).append(iid)
        _tag_comm_instance(r, iid, comm_set_id)
    return iid


def _viewscreen_feed_on(viewscreen_obj) -> bool:
    """The viewscreen RTT feed is on iff a realized viewscreen object reports
    IsOn(). Off (or no viewscreen) -> the step-5b blank panel."""
    return bool(viewscreen_obj is not None and viewscreen_obj.IsOn())


class ViewscreenBrightnessRamp:
    """Brightness fade-in that accompanies the ViewOn/ViewOff sounds. The
    viewscreen feed has a "signature" — one of ('off',), ('forward',) or
    ('comm', set_id). Whenever the signature changes (comm appears on
    ViewscreenOn, or reverts to forward on ViewscreenOff), the brightness
    restarts at 0 and ramps linearly to 1 over DURATION_S. The sounds already
    fire via TGSoundAction; this is the matching visual."""

    DURATION_S = 0.3

    def __init__(self):
        self._sig = None
        self._elapsed = 0.0

    def update(self, signature, dt):
        if signature != self._sig:
            self._sig = signature
            self._elapsed = 0.0
        else:
            self._elapsed += dt
        b = self._elapsed / self.DURATION_S
        if b < 0.0:
            return 0.0
        if b > 1.0:
            return 1.0
        return b


def _active_comm_feed(controller):
    """If the bridge viewscreen's remote cam is a comm set's 'maincamera',
    return (comm_set_id, camera); else None (forward-view fallback).

    MissionLib.ViewscreenOn sets the look-at set's "maincamera" as the
    viewscreen's remote cam (SetRemoteCam). We identity-match that camera back
    to the set it belongs to, then look up the set's allocated comm_set_id.
    """
    vs = getattr(controller, "viewscreen_obj", None)
    if vs is None or not vs.IsOn():
        return None
    cam = vs.GetRemoteCam()
    if cam is None:
        return None
    import App as _App
    for name, s in list(_App.g_kSetManager.iter_sets()):
        if s.GetCamera("maincamera") is cam:
            set_id = controller.comm_set_ids.get(name)
            if set_id is not None:
                return (set_id, cam)
            return None
    return None


def _hailed_character(controller):
    """The character currently un-hidden on the viewscreen hail, or None.

    ViewScreenObject does not record the hailed character's name: BC's real
    MissionLib.ViewscreenOn un-hides it with a bare
    ``App.CharacterClass_GetObject(pLookAtSet, pcName).SetHidden(0)`` — no name
    is stored anywhere we can read (and MissionLib.py is vendor SDK script we
    don't modify). HideCharacters(pLookAtSet) hid every character on that set
    first, so exactly the hailed one is left visible; this mirrors the same
    IsHidden()-driven pattern _sync_comm_character_visibility already uses to
    turn that flag into renderer visibility, scanning instead for the one
    realized, un-hidden character in the comm set _active_comm_feed resolved.

    HideCharacters + the SetHidden(0) un-hide are both inside MissionLib's
    ``if (pcName):`` guard, so a ViewscreenOn(None, ...) scene shot (real SDK
    usage, e.g. E4M5/E4M6/E3M1) leaves the set's un-hidden count at whatever it
    already was — zero, or more than one. That is not a single-character hail,
    so this only returns a character when EXACTLY ONE realized character in the
    matched comm set is un-hidden; any other count (ambiguous or none) returns
    None, and _viewscreen_hail_engagement then skips the forward zoom."""
    feed = _active_comm_feed(controller)
    if feed is None:
        return None
    set_id, _cam = feed
    import App as _App
    for set_name, sid in getattr(controller, "comm_set_ids", {}).items():
        if sid != set_id:
            continue
        s = _App.g_kSetManager.GetSet(set_name)
        if s is None:
            return None
        visible = [c for c in _iter_set_characters(s)
                   if getattr(c, "_render_instance", None) is not None
                   and not c.IsHidden()]
        return visible[0] if len(visible) == 1 else None
    return None


def _viewscreen_hail_engagement(controller):
    """(char, zoom_factor) while a hail is on the viewscreen, else None. Factor =
    the hailed char's GetPositionZoom(GetLocation()); a sentinel miss (remote
    location, no AddPositionZoom) -> _VIEWSCREEN_ZOOM_FALLBACK. look_at is always
    None (viewscreen-forward)."""
    if _active_comm_feed(controller) is None:
        return None
    char = _hailed_character(controller)
    if char is None:
        return None
    factor = char.GetPositionZoom(char.GetLocation())
    if factor is None or factor == POSITION_ZOOM_SENTINEL:
        factor = _VIEWSCREEN_ZOOM_FALLBACK
    return char, factor


def _comm_camera_params(cam):
    """Convert a CameraObjectClass into the viewscreen-RTT camera tuple
    (eye, target, up, fov_y_rad, near, far), all in game units.

    CameraObjectClass.orientation is the BC-object convention (col0=right,
    col1=forward, col2=up) for BOTH camera sources: the explicit angle-axis
    D/E coords cameras and the embedded NiCamera sets. Each constructor
    (CameraObjectClass_Create / _CreateFromNiCamera) converts its source frame
    into this convention, so world-forward is GetCol(1) and world-up is
    GetCol(2) here, uniformly.

    fov_y is derived from the _NiFrustum top/bottom + near as
    2*atan(((top-bottom)/2)/near); a degenerate frustum falls back to the bridge
    base FOV.
    """
    eye = tuple(cam.position)
    R = cam.orientation
    fwd = R.GetCol(1)
    up = R.GetCol(2)
    target = (eye[0] + fwd.x, eye[1] + fwd.y, eye[2] + fwd.z)
    up_t = (up.x, up.y, up.z)

    near = cam.GetNearDistance()
    far = cam.GetFarDistance()
    fov = _BridgeCamera.FOV_Y_RAD          # sane default for degenerate frustum
    fr = cam.GetNiFrustum()
    if fr is not None:
        half_h = (fr.m_fTop - fr.m_fBottom) * 0.5
        if half_h > 1e-6 and near > 1e-6:
            fov = 2.0 * _math.atan(half_h / near)
    return eye, target, up_t, fov, near, far


def _comm_feed_view(cam, get_bounds):
    """Resolve the comm viewscreen camera view from the set's authored camera.

    Returns (eye, target, up, fov_y_rad, near, far) in game units, framed by the
    camera's authored orientation (CameraObjectClass.orientation — the faithful
    NiCamera shot for embedded-camera sets, the explicit angle-axis pose for the
    D/E coords-fallback cameras).

    ``get_bounds`` is a 0-arg callable returning the comm room geometry's
    (x, y, z, radius) bounds or None. It is consulted ONLY as a graceful fallback
    when the authored orientation is degenerate (a zero/uninitialised matrix
    yields no view direction), in which case the camera aims at the room centre
    so the set is still framed. This replaced the former unconditional
    aim-at-centre hack, which ignored the authored orientation entirely."""
    eye, target, up, fov, near, far = _comm_camera_params(cam)
    fwd_len = _math.sqrt(sum((target[i] - eye[i]) ** 2 for i in range(3)))
    if fwd_len < 1e-6:                       # degenerate orientation -> aim at centre
        b = get_bounds()
        if b:
            target = (b[0], b[1], b[2])
            up = (0.0, 0.0, 1.0)
    return eye, target, up, fov, near, far


def drive_viewscreen_static_and_brightness(r, controller, ramp, dt,
                                           *, intensity_fn=_vss.static_intensity):
    """Per-frame: push the static overlay + ViewOn/ViewOff brightness fade to
    the renderer from the SDK-driven ViewScreenObject state. Pure w.r.t. the
    renderer/controller it's given, so it's unit-tested with fakes."""
    vs = getattr(controller, "viewscreen_obj", None)

    # Feed signature for the brightness ramp.
    if vs is None or not vs.IsOn():
        signature = ("off",)
    else:
        feed = _active_comm_feed(controller)
        signature = ("comm", feed[0]) if feed is not None else ("forward",)
    r.set_viewscreen_brightness(ramp.update(signature, dt))

    # Static overlay (only when the SDK turned it on with a positive range).
    if (vs is not None and vs.IsStaticOn()
            and getattr(vs, "_static_max", 0.0) > 0.0):
        paths = _vss.static_texture_paths(getattr(vs, "_static_icon_group", None))
        if paths and paths != getattr(controller, "_vs_static_paths_sent", None):
            r.set_viewscreen_static_source(paths)
            controller._vs_static_paths_sent = paths
        fmin = getattr(vs, "_static_min", 0.0)
        fmax = getattr(vs, "_static_max", 0.0)
        r.set_viewscreen_static(True, intensity_fn(fmin, fmax))
    else:
        r.set_viewscreen_static(False, 0.0)

    # Off-screen texture (SDK SetOffTexture; MissionLib.ShowLoadingText points
    # it at ViewscreenLoading.tga while a mission loads). Only consulted by the
    # renderer when the RTT feed is off; pushed on change so the TGA is decoded
    # once, not per frame.
    off_path = _bridge_set.off_texture_abs_path(vs)
    if off_path != getattr(controller, "_vs_off_texture_sent", None):
        r.set_viewscreen_off_texture(off_path)
        controller._vs_off_texture_sent = off_path


def _apply_bridge_player_visibility(r, player_iid, *, is_bridge, spv_open,
                                    scope_hidden=False) -> None:
    """Hide the player ship while in bridge view so it doesn't appear on its
    own viewscreen feed (and the centre-mounted forward cam doesn't clip its
    hull). No-op while the Ship Property Viewer owns the frame (it manages
    visibility itself). Records a "bridge" hull_visibility reason each frame;
    the push happens in `hull_visibility.flush`, which also folds in the render
    scope, so `scope_hidden` and `r` are kept only for the callers' signature.
    The running lights go dark with the hull through the same reason."""
    if spv_open or player_iid is None or not is_bridge:
        return
    hull_visibility.hide(player_iid, "bridge")


def _ensure_target_menu() -> None:
    """Create the target-menu singleton if the mission load cleared it.

    Membership is no longer wired here. It is derived from the player's
    containing set (see the contact push in the host loop: on the sweep and
    on events, engine.appc.contact_refresh), so there is no subscription to
    bind and nothing to rebind on warp — which is exactly the fault this
    replaced: the old wiring bound to one set at mission load and never
    rebound, so ships spawned into a departed system kept getting rows while
    the destination system got none.
    """
    import App as _App
    if _App.STTargetMenu_GetTargetMenu() is None:
        _App.STTargetMenu_CreateW("Targets")


# (id(menu), id(player), id(player's set)) of the last full contact
# re-derivation: a change is a rebuild even with no mark (warp, hand-off, a
# re-created target menu). A recycled id is covered by the marks: a new
# player comes with SetPlayer, a set change with the set door's mark.
_contacts_key: list = [None]


def _pump_contacts(menu, player) -> tuple:
    """Push the player's current system into the target menu.

    Membership and verdicts (which ships have records; perceivable,
    targetable, identified, subsystems_targetable; affiliation colour) are
    re-derived by `_rebuild_contacts` only when engine.appc.contact_refresh is
    marked -- the player's 1 s sensor sweep and the events listed there --
    or when (menu, player, set) changed since the last rebuild. Every other
    frame only refreshes the records' distances from positions, and
    re-checks the player's TARGET: its identified / subsystems_targetable
    are exact every frame, and a flip rebuilds in the same frame (medium
    entry/exit and a scan glimpse expiring post nothing). Anything without an
    event (a range or cloak-bubble crossing, sensor damage, IsTargetable,
    regrouping without ResetAffiliationColors) waits for the sweep, at most
    one sweep period: BC's own cadence.
    See docs/reference/engine/perf-cadences-and-latency.md.

    Membership is still DERIVED from the player's containing set, never
    stored, so it can never be permanently wrong -- which is exactly what the
    set-subscription this replaced was (bound at mission load, never rebound
    on warp, so ships spawned into a departed system kept their rows and the
    destination's ships got none).

    Returns the contacts pushed, so callers and tests can see the answer.

    Specs: docs/superpowers/specs/2026-08-16-contact-index-and-perception-design.md,
    docs/superpowers/specs/2026-11-08-perf-tier1-design.md §2.1.
    """
    dirty = contact_refresh.consume()
    key = (id(menu), id(player), id(player.GetContainingSet()))
    if dirty or key != _contacts_key[0]:
        _contacts_key[0] = key
        return _rebuild_contacts(menu, player)
    with frame_profiler.scope("contacts.distances"):
        contacts = perception.refresh_distances(menu.contacts(), player)
        menu.set_contact_distances(contacts)
        stale = False
        target = (player.GetTarget()
                  if _ids_mod.implements(player, "GetTarget") else None)
        if target is not None:
            rec = menu.contact_for(target)
            stale = rec is not None and perception.target_verdict(
                player, target) != (rec.identified, rec.subsystems_targetable)
    if stale:
        return _rebuild_contacts(menu, player)
    return contacts


def _rebuild_contacts(menu, player) -> tuple:
    """The full re-derivation: `perception.perceived_by` pushed as
    perception.Contact RECORDS, then affiliation.

    The record carries the verdict (perceivable / targetable) and the
    distances, so the menu derives row visibility from the same answer it
    derives membership from. That is what retired
    engine.ui.target_list_visibility, whose separate pass recomputed range
    and cloak under its own rule and ignored death entirely.

    Affiliation is recomputed alongside membership because it is derived from
    the mission's friendly/enemy/neutral groups, which missions reassign
    mid-flight (E2M2, E2M6 both call ResetAffiliationColors after
    regrouping; those calls recolour at once, a regroup without one waits
    for the sweep).
    """
    with frame_profiler.scope("contacts.perceive"):
        contacts = perception.perceived_by(player)
    with frame_profiler.scope("contacts.push"):
        menu.set_contacts(contacts)
    with frame_profiler.scope("contacts.colors"):
        menu.ResetAffiliationColors()
    return contacts


def resolve_officer_menu_layout() -> None:
    """Run the SDK's tactical-control-window layout so the officer-menu window
    resolves an absolute on-screen rect.

    The SDK's Tactical/Interface/TacticalControlWindow positions the officer-menu
    window (InterfacePane.GetNthChild(TACTICAL_MENU)) via ResizeUI (SetMaximumSize)
    + RepositionUI (SetPosition(0,0) then pTacCtrlWindow.Layout()). With
    TacticalControlWindow.Layout() now real, that pass caches the window's
    _abs_rect, so GetScreenOffset returns the RESOLVED absolute rect instead
    of falling back to local placement — unblocking the SDK-driven CEF
    positioning (GetScreenOffset / ResizeUI rects) tasks downstream.

    Two entry paths:
      * campaign / QuickBattle — LoadBridge.Load already ran CreateMenus (which
        builds the interface pane and ends with ResizeUI/RepositionUI). We re-run
        ResizeUI/RepositionUI; it is idempotent and re-drives Layout().
      * dev mission picker — swaps the mission WITHOUT LoadBridge.Load, so the TCW
        exists but has no interface pane. Build the menus once (CreateMenus ends
        with its own ResizeUI/RepositionUI). Never call CreateMenus when the pane
        already exists: the TCW is a singleton and a repeat appends duplicate panes.

    Guarded: a layout hiccup must never take down mission load, so any exception is
    logged with a traceback and swallowed.
    """
    import App as _App
    from engine.appc.windows import INTERFACE_PANE
    try:
        tcw = _App.TacticalControlWindow_GetTacticalControlWindow()
        if tcw is None:
            return
        import Tactical.Interface.TacticalControlWindow as _TCW
        if tcw.GetNthChild(INTERFACE_PANE) is None:
            # Dev-picker path: menus not built yet. CreateMenus ends with its
            # own ResizeUI()/RepositionUI() -> TacticalControlWindow.Layout().
            import Bridge.TacticalMenuHandlers as _TMH
            _TMH.CreateMenus()
        else:
            # Campaign / QB path: interface pane already built. Re-drive the
            # SDK resize+reposition (RepositionUI ends with TCW.Layout()).
            _TCW.ResizeUI()
            _TCW.RepositionUI()
    except Exception:
        import logging
        import traceback
        logging.getLogger(__name__).warning(
            "resolve_officer_menu_layout failed; officer menu may be unpositioned:\n%s",
            traceback.format_exc(),
        )


def _drive_handover_smoother(player_iid, prev_interp, cur_interp,
                             prev_drawn) -> None:
    """Open a smoothing window when the player's render pipeline flips.

    The player is drawn live while manually flown and interpolated while an AI
    or script drives it, and those two pipelines sit a tick apart (see
    engine/core/handover_smoother, the Python twin of the native blend).
    Crossing between them without easing jumps the drawn pose by that offset.
    The native window starts from the pose the compose last drew for the
    player (`interp_handover_begin`), which is what was on screen last frame.
    `prev_drawn` is that frame's drawn pose, or None when there is none to
    continue from (the first frame, a mission swap, a hand-off into another
    set's coordinates).

    A no-op on the first frame (`prev_interp is None`), when nothing flipped,
    or when there is no previous drawn pose to blend out of.
    """
    if prev_interp is None or prev_drawn is None:
        return
    if bool(cur_interp) == bool(prev_interp):
        return
    host_io.interp_handover_begin(player_iid)


def _player_render_interpolated(player, *, sim_frozen,
                                cutscene_active) -> bool:
    """Whether the player is drawn from the 60 Hz interpolation rather than
    its live per-render-frame pose: whenever something other than
    _PlayerControl moves it on the sim tick -- a helm-AI / waypoint order
    (GetAI), an active in-space cutscene (scripted, and a cutscene camera is
    commonly locked onto it), or an in-system dash (engine/appc/dash.py: its
    WarpFlight steps the ship on the tick). Drawn live otherwise."""
    if player is None:
        return False
    from engine.appc import dash
    ai_owned = hasattr(player, "GetAI") and player.GetAI() is not None
    scripted = not sim_frozen and cutscene_active
    return bool(ai_owned or scripted or dash.is_dashing(player))


def _view_rebase_offset(prev_view, cur_view):
    """What to add to a point in `prev_view`'s coordinates to express it in
    `cur_view`'s, when the viewed set changed within one system's frame (a
    hand-off); None when it did not change, either is unknown, or the two
    are in different frames (a tunnel arrival: its own snaps handle that)."""
    if prev_view is None or cur_view is None or prev_view is cur_view:
        return None
    return _frames.offset_between(cur_view, prev_view)


def _rebase_view(r, director, offset) -> None:
    """The viewed set changed within the frame (`_view_rebase_offset`):
    carry the cameras' remembered points into the new coordinates, and drop
    the render-origin history -- the dust pass's eye travel, the volumetric
    nebula's and motion blur's reprojection -- through the same reset a
    mission swap uses, since the world eye jumps by the anchor difference
    in one frame (a ~100k GU dust smear otherwise). Both halves, as at a
    swap; this frame's _apply_render_origin sets the new origin."""
    director.rebase(offset)
    _frames.reset_render_origin()
    try:
        r.reset_render_origin()
    except Exception as _e:
        dev_mode.log_swallowed("reset_render_origin on a view rebase", _e)


def _rebase_player_render(xform_buf, player_iid) -> None:
    """The player changed region set (a dash hand-off): its set-local
    coordinates jumped by the anchor difference. Re-seed its native
    interpolation slot at the live pose and drop any handover window, so no
    frame blends a set-A pose with a set-B one."""
    host_io.interp_handover_cancel()
    if player_iid is not None:
        xform_buf.snap(player_iid)


def _make_render_pose_provider(session, xform_buf, interp_alpha):
    """Build `pose_of(obj) -> (loc, rot)` returning a ship's DRAWN pose so the
    camera and the renderer anchor on identical poses (smooth-motion fix).

    Every tracked ship, the player included, reads the native buffer's
    `sample`: the same pose `interp_compose` draws for it (the lerp for a ship
    on the 60 Hz tick, the live store pose for the manually flown player, then
    the player's handover blend). Any object the buffer does not track, or one
    with nothing to draw, falls back to its live pose."""
    def pose_of(obj):
        iid = session.ship_instances.get(obj)
        sampled = (xform_buf.sample(iid, interp_alpha)
                   if iid is not None and xform_buf.has(iid) else None)
        if sampled is None:
            sampled = (obj.GetWorldLocation(), obj.GetWorldRotation())
        return sampled
    return pose_of


def _set_interp_mode(session, xform_buf, iid, live: bool) -> None:
    """Track `iid` in the native buffer, composed (once), and draw it live
    (from its store pose: the manually flown player) or interpolated. Both
    are guarded in `session.interp_modes` (iid -> live), so a steady ship
    costs one dict lookup."""
    mode = session.interp_modes.get(iid)
    if mode is None:
        xform_buf.track(iid, compose=True)
    if mode is None and not live:
        session.interp_modes[iid] = False   # the native default
        return
    if mode != live:
        host_io.interp_set_live(iid, live)
        session.interp_modes[iid] = live


def _sync_ship_articulation(session, ship, iid) -> None:
    """Push `ship`'s articulated part poses (BoP wings) to its render instance.

    READ-ONLY on game state: each part's pose is advanced on the sim tick by
    the native articulation step (a row-less ship is refused, Stage 3e
    Task 6) and owned by C++ (Stage 3c); it is
    read here via `articulation.pose_for_part`. Called when the pose
    CHANGES (phase 3a):
    articulation notifies `pose_sink`, whose live sink is
    `_push_articulation`, plus once at realize and by the SPV sweep -- never
    per frame from `_sync_instance_transforms`, so the node overrides the
    mesh trace reads are the sim pose, not a frame behind it. Nothing here
    mutates the ship — a game-state mutation in the render path is exactly
    the class of bug that gave the player's phasers a half-second of aiming
    at a destroyed subsystem.

    Guarded on CHANGE: the pose (a TUPLE of (name, 6-tuple), one per posable
    part) is re-pushed only when it actually moved, so a settled ship (which
    is nearly all of them, nearly always) costs one dict lookup and a tuple
    compare rather than a boundary crossing per node.

    Posable = the rig's parts plus any part the Ship Property Viewer has
    posed by NAME (`articulation.posed_part_names`) -- a part authored fresh
    in the SPV has no rig entry yet but must still be drawn posed. The guard
    covers every name it pushed: one released back to the NIF pose is pushed
    once more as identity. An unrigged ship with nothing forced returns
    before any work.

    THERE IS NO "forced pose" ARGUMENT HERE, deliberately. A forced pose --
    the Ship Property Viewer's NIF pose, or a selected {State}
    Transformation node's pose -- is applied to
    `ship._articulation_poses` at the SPV's own event edges by
    `articulation.force_pose`, so it arrives through the line below like
    every other pose. A second, render-side forcing path is what drew a Bird
    of Prey's wings down while every cannon pin floated at its stale raised
    position: the mesh knew about the override and the mounts did not.
    """
    names = articulation.posed_part_names(ship)
    last = session.ship_articulation.get(iid)
    if not names and not last:
        return                       # unrigged, nothing forced, nothing pushed
    # A name pushed last time but gone from the dict now (a part the SPV
    # posed by name, released back to the NIF pose) must still be pushed
    # ONCE more, as identity -- or its node override keeps the old pose.
    if last:
        known = set(names)
        names = names + tuple(n for n, _p6 in last if n not in known)
    from engine.appc import part_pose
    live = [articulation.pose_for_part(ship, name) for name in names]
    pose = tuple((name, part_pose.pose_to6(p)) for name, p in zip(names, live))
    if last is not None and last == pose:
        return
    from engine.appc import part_severance
    for name, part_live in zip(names, live):
        if part_severance.is_detached(ship, name):
            # A severed part is hidden via the SAME node_overrides slot this
            # transform would write (set_instance_node_hidden / _transform
            # share one map). Re-posing it here would overwrite the hide with
            # a live matrix -- the wing would snap back onto the hull and
            # animate with the rest, and a subsequent identity push would
            # erase the hide for good. See part_severance.sever /
            # part_detach_render.
            continue
        # The rig is authored in SHIP units (shared with articulation's
        # derived per-part boxes and subsystem mounts); the binding works in
        # MODEL units. `matrix4_model` is the ONLY place the two meet.
        host_io.set_instance_node_transform(
            iid, name,
            part_pose.matrix4_model(part_live, articulation.MODEL_TO_SHIP))
    # Every pushed name stays in the guard (a released SPV part as identity),
    # so it is compared -- not re-pushed -- on every later frame.
    session.ship_articulation[iid] = pose


def _push_articulation(session, ship) -> None:
    """The live `pose_sink`: push `ship`'s part poses to its render instance
    when articulation reports a change. A ship with no session or no
    instance (not realized yet) is skipped; realize pushes its pose then."""
    iid = session.ship_instances.get(ship) if session is not None else None
    if iid is not None:
        _sync_ship_articulation(session, ship, iid)


def _sync_spv_articulation(session, spv_panel) -> None:
    """Push the Ship Property Viewer's FORCED articulation pose, every frame
    the viewer is open -- INCLUDING the frozen ones, which is all of them.

    This exists as its own sweep, called from `run()` OUTSIDE
    `if not pause.sim_frozen:`. The ordinary articulation push follows the
    sim tick (`pose_sink`), which a frozen sim never runs. Opening the
    SPV opens the pause menu, which sets `sim_frozen` -- so the one state in
    which the forced pose matters was exactly the state in which it never
    ran. The hologram kept drawing whatever pose was last pushed before the
    pause, the anchor pose never took effect, and no forced pose could move
    a wing at all.

    `spv_panel` is the `ShipPropertyViewerPanel` instance (that is what is in
    scope at the call site -- `run()` shadows the module name with it), or
    `_NULL_PICKER` outside --developer.

    Dev-only twice over: `dev_mode.is_enabled()` AND the panel being open.
    Production rendering is byte-identical -- an ordinary paused game takes
    the early return on a bool that is False before anything is iterated.

    It pushes the ship's LIVE poses, exactly like the unfrozen path. It does
    NOT know about the forced state: the SPV writes the forced pose into
    `ship._articulation_poses` at its event edges
    (`articulation.force_pose` / `force_state_poses`, from the panel's open
    and its part-node selection -- `_sync_part_pose`), so by the
    time this runs the live poses ARE the forced ones. That is the whole
    point -- mounts, pins, the derived-box queries and this sweep all read
    one dict, so they cannot disagree. Making this sweep force the pose
    itself is what drew the wings down while the cannon pins stayed up.
    """
    if not (dev_mode.is_enabled() and spv_panel.is_open()):
        return
    for ship, iid in session.ship_instances.items():
        _sync_ship_articulation(session, ship, iid)


def _emissive_scale_for(ship, is_player: bool, hd_boost: float) -> float:
    """Per-ship self-illumination scale: 0 for a dead hulk or a ship whose
    glow maps are disabled (spec 2026-10-16 §6.2), the HDR boost for the
    player, else 1."""
    if _oa(ship) or _glow_maps.is_dark(ship):
        return 0.0
    return hd_boost if is_player else 1.0


def _ship_render_python(r, session, xform_buf, ship, iid, is_player, live,
                        hd_boost, model_scale, view_offset) -> None:
    """One ship's render feed in Python: the emissive scale, the sim source
    and the interpolation mode, each against the session's "last pushed".
    The per-ship fallback of the native item A (engine/appc/
    native_render_feed.py, native App layer Stage 2: an SPV-previewed
    ship, a binding fallback, or every ship while the dev forced-glow
    preview is on; a row-less ship is refused, Stage 3e Task 6) and, with the native render feed off, every ship's.
    `view_offset(ship)` is the sync's memoised _view_offset."""
    # Destroyed (dying/dead) ships lose self-illumination —
    # a dark hulk in space. Hull stays lit by external light.
    _es = _emissive_scale_for(ship, is_player, hd_boost)
    if session.emissive_scales.get(iid) != _es:
        r.set_emissive_scale(iid, _es)
        session.emissive_scales[iid] = _es
    _off = view_offset(ship)
    # NOTE: scale is read live, not interpolated — the buffer only
    # stores loc+rot. Fine for steady scale; a mid-animation GetScale()
    # change applies the current scale to the blended pose
    # (imperceptible).
    try:
        _ps = float(ship.GetScale())
    except Exception:
        _ps = 1.0
    # Every ship, the player included: gameplay point queries read this
    # sim pose whatever is drawn (phase 3a), and the native compose draws
    # from it (phase 3c).
    _push_sim_source(session, ship, iid, model_scale * _ps, _off)
    _set_interp_mode(session, xform_buf, iid, live)


def _reset_ship_render(session, iid) -> None:
    """The ship's render feed changed path (spec §6 call 8): both "last
    pushed" caches forget it and its live flag goes back to the native
    default, so the new path pushes everything once. No state moves
    between the paths."""
    session.emissive_scales.pop(iid, None)
    session.sim_sources.pop(iid, None)
    session.interp_modes.pop(iid, None)
    _nrf.forget_ships_iid(iid)
    host_io.interp_set_live(iid, False)


def _set_player_interp_mode(session, xform_buf, player, iid, live,
                            python_iids=()) -> None:
    """The frame's pre-sync player mode (before the camera samples the
    drawn pose): through the cache that owns the player's render feed, the
    native one while its item runs natively, else `_set_interp_mode`'s.
    One owner per ship, so the sync that follows sends nothing twice (our
    design). `python_iids` is what the sync is given."""
    if not _nrf.player_interp_mode(player, iid, live, xform_buf,
                                   force_python=python_iids):
        _set_interp_mode(session, xform_buf, iid, live)


def _sync_instance_transforms(r, session, player, xform_buf, interp_alpha,
                              game_time, model_scale, player_control=None,
                              player_is_interpolated=None,
                              python_iids=()) -> None:
    """Draw ship + planet world transforms for one frame.

    Ships (phase 3c): no matrix is built or pushed here. Every ship's render
    instance, the player included, is tracked by the NATIVE interpolation
    buffer (`xform_buf`, engine.core.native_transform_buffer) and drawn by ONE
    `host_io.interp_compose(interp_alpha)` after the ship loop, from the
    frame-end capture of the live store (run() captured it before the
    camera): lerp(prev, cur, interp_alpha) x its sim scale + its view offset.
    The player is drawn LIVE (its store pose) while manually flown
    (`player_is_interpolated` False or None: `_PlayerControl` integrates it
    per render frame, already smooth) and interpolated while a helm-AI,
    waypoint order, cutscene or dash moves it on the tick; the native handover
    blend eases the flip, and the camera samples that same drawn pose
    (`_make_render_pose_provider`), so the two cannot disagree. The ship
    objects keep live transforms, so physics/AI/combat are unaffected.

    Planets: rendered at their live pose, so they are bound to the store.

    Also ages each ship's glow controller on `game_time` (the same game
    clock the decal system ages on, engine.appc.damage_decals), drops
    self-illumination for out-of-action hulks, prunes the transform
    buffer + dead glow controllers, and pushes planet transforms.
    `model_scale` is BC_MODEL_SCALE; non-player ships additionally
    multiply by their live GetScale().

    View coordinates (system-frames Plan 3 Task 3): ships of every set in the
    viewed frame are realized, so a ship's pushed position is its set-local
    position plus offset_between(view, its set) -- zero in the viewed set, so
    those numbers are untouched. Every ship, the player included, is drawn
    by the native compose (interp_compose) from its sim source, which
    carries that offset, so a player in a sibling region (a cutscene
    rendered at Ona2 while the player is in Ona1) is drawn in the viewed
    coordinates too.

    Articulation is NOT pushed here (phase 3a): the node overrides follow
    the sim pose per change, through `pose_sink` -> `_push_articulation`.
    `_sync_spv_articulation` is the SPV's unguarded per-frame sweep.

    The emissive scale, the sim source and the interpolation mode are the
    native render feed's item A (engine/appc/native_render_feed.py, native
    App layer Stage 2): one native call decides and pushes them from the
    combat mirror for every ship it can; `_ship_render_python` runs the
    rest. `python_iids` are sent to Python whatever (the SPV's previewed
    player, spec §6 call 10). The glow controllers are item B: one native
    call steps every ship it can and `ShipGlowController.update` runs the
    rest (the same `python_iids` rule). The warp hide stays Python here.
    """
    # player is always set when a session exists, so _player_iid is a
    # real iid (never None) at runtime.
    _player_iid = session.ship_instances.get(player)
    _view = _frames.viewing_set()
    _offsets = {}

    def _view_offset(obj):
        """offset_between(view, obj's set) when non-zero, else None."""
        pSet = _frames.containing_set(obj)
        if pSet not in _offsets:
            off = (_frames.offset_between(_view, pSet)
                   if _view is not None and pSet is not None else None)
            _offsets[pSet] = off if off is not None and any(off) else None
        return _offsets[pSet]
    # Warp blackout: once we jump to lightspeed (streak > 0) the whole local
    # scene is left behind — hide every non-player ship/station + planet so the
    # transit is just the player in the dust tunnel. _apply re-runs while
    # hiding (so objects realised mid-window are caught) plus the single frame
    # we stop (to restore visibility). Off-parity: no calls when not warping.
    global _warp_hidden
    _wh = _warp_vfx_mod.get()
    _warp_hide = _wh.is_active() and _wh.streak_intensity() > 0.0
    _warp_apply_vis = _warp_hide or _warp_hidden
    _warp_hidden = _warp_hide
    # The ships this frame's warp hide hides. A frozen frame skips this sync,
    # so it re-records the reason from here (`_run_frame_sim`).
    _warp_hid_iids = set()
    # Hull-discharge emissive boost for the player: `_hull_discharge` is a
    # module global (HullDischargeDriver | None).  Returns exactly 1.0 when
    # idle / toggle-off / driver-None, so the hull is never left stuck bright.
    _hd_boost = (_hull_discharge.emissive_boost()
                 if (_hull_discharge is not None
                     and r.nebula_lightning_enabled())
                 else 1.0)
    # Player's commanded impulse notch (1-9) as a 0..1 fraction; drives the
    # impulse-glow boost for the player ship (AI ships derive their own from the
    # speed setpoint inside the controller). abs() so reverse still brightens.
    _player_throttle_frac = None
    if player_control is not None:
        _lvl = getattr(player_control, "impulse_level", 0) or 0
        _player_throttle_frac = min(abs(int(_lvl)), 9) / 9.0
    # Warp-nacelle glow envelope for the player, or None when it isn't flying a
    # cross-system warp — which is every frame of normal play, and then the warp
    # regions are never touched at all. Same read the emitter lights make, so
    # volumes and cast light spool up and burst together.
    _player_warp_glow = _warp_glow_envelope(player)
    _pairs = list(session.ship_instances.items())
    _native = _nrf.ships(
        _pairs, _player_iid, player_is_interpolated, _hd_boost, model_scale,
        lambda _s, _i: _reset_ship_render(session, _i),
        force_python=python_iids)
    # The glow controllers (item B): one native call steps every ship it
    # can; ShipGlowController.update runs the rest.
    _glow = _nrf.glow(_pairs, session.ship_glow_controllers, player,
                      game_time, _player_throttle_frac, _player_warp_glow,
                      force_python=python_iids)
    for ship, iid, _wg in _glow:
        # The player polls its glow state every frame; AI ships at 20 Hz
        # (subsystem_glow.AI_GLOW_POLL_S).
        _wg.update(game_time,
                   _player_throttle_frac if ship is player else None,
                   _player_warp_glow if ship is player else None,
                   is_player=ship is player)
    _covered, _python = _native
    if _covered:
        xform_buf.note_tracked(_covered)
    for ship, iid in _python:
        _ship_render_python(
            r, session, xform_buf, ship, iid, ship is player,
            iid == _player_iid and not player_is_interpolated,
            _hd_boost, model_scale, _view_offset)
    _live_ship_iids = [iid for _s, iid in _pairs]
    if _warp_hide:
        for ship, iid in _pairs:
            # The player stays drawn in its own (viewed) set.
            if iid == _player_iid and _view_offset(ship) is None:
                continue
            hull_visibility.hide(iid, "warp")
            _warp_hid_iids.add(iid)
    # One native call draws every tracked ship (contradiction 10: here, not
    # inside frame(), so every reader before frame() sees this frame's pose).
    host_io.interp_compose(interp_alpha)
    xform_buf.prune(_live_ship_iids)
    session.warp_hidden_iids = _warp_hid_iids
    # Drop controllers for instances no longer present.
    _wg_live_iids = set(session.ship_instances.values())
    for _dead in list(session.ship_glow_controllers.keys()):
        if _dead not in _wg_live_iids:
            del session.ship_glow_controllers[_dead]
    for _dead in list(session.emissive_scales.keys()):
        if _dead not in _wg_live_iids:
            del session.emissive_scales[_dead]
    for _dead in list(session.sim_sources.keys()):
        if _dead not in _wg_live_iids:
            del session.sim_sources[_dead]
    for _dead in list(session.interp_modes.keys()):
        if _dead not in _wg_live_iids:
            del session.interp_modes[_dead]
    for planet, iid in session.planet_instances.items():
        ns = session.planet_natural_scale.get(planet, 1.0)
        # Planets render at their live pose (no interpolation), so the store
        # binding covers them: after the first frame this costs a dict lookup
        # instead of two transform reads and a 16-float push.
        _apply_live_world_transform(r, session, planet, iid, ns)
        if _warp_apply_vis:
            # hull-visibility-guard: planet, not a hull
            r.set_visible(iid, not _warp_hide)
    # The map's planets and moons (_reconcile_celestial_instances) take the
    # same warp hide. They have no scope_hidden: nothing else ever hides one,
    # so the stop-frame restore is simply visible.
    if _warp_apply_vis:
        for iid in session.celestial_instances.values():
            # hull-visibility-guard: celestial body, not a hull
            r.set_visible(iid, not _warp_hide)


def _starmap_buffers(scene: dict) -> tuple:
    """Flatten a star_map scene dict into the five tuple-lists the native
    binding unpacks (see engine.host_io.starmap_set_scene):

        discs:      ((x, y, z), (r, g, b), radius_world, fill_alpha, border_alpha,
                     hatch_alpha)
        lines:      ((ax, ay, az), (bx, by, bz), (r, g, b))
        points:     ((x, y, z), (r, g, b), size_px, selected, (r, g, b) core)
        brackets:   ((x, y, z), mark, (r, g, b), size_px)
        starclouds: ((x, y, z), (r, g, b), size_px, opacity)

    Pure re-shaping — no ordering, colour or size decisions. All of those are
    made in engine.ui.star_map.build_scene (size_px arrives already
    selection-scaled; scaling it again here would double-apply).
    """
    return (
        [(d["position"], d["color"], float(d["radius"]),
          float(d["opacity"]), float(d["border_opacity"]),
          float(d["hatch_opacity"]))
         for d in scene["discs"]],
        [(ln["a"], ln["b"], ln["color"]) for ln in scene["lines"]],
        [(p["position"], p["color"], float(p["size_px"]), bool(p["selected"]),
          p["core_color"])
         for p in scene["points"]],
        [(b["position"], int(b["mark"]), b["color"], float(b["size_px"]))
         for b in scene["brackets"]],
        [(g["position"], g["color"], float(g["size_px"]), float(g["opacity"]))
         for g in scene["starclouds"]],
    )


def _player_set_name(player) -> Optional[str]:
    """Name of the set the player is in, or None if it can't be resolved.

    Feeds the star map's camera anchor. None is a legitimate answer (no
    player yet, an unrealized set, a broken handle): star_map.resolve_anchor
    then falls back to the sector centroid and omits the "you are here"
    reticle — a misplaced reticle on a nav map is worse than none.
    """
    try:
        pset = player.GetContainingSet() if player is not None else None
        return (pset.GetName() or None) if pset is not None else None
    except Exception as e:
        dev_mode.log_swallowed("star map set name", e)
        return None


def _drive_star_map(star_map_panel, framebuffer_size, cef_view_h) -> None:
    """Mirror the star map panel's state onto the native starmap pass.

    Called every frame: the pass is disabled unless the panel is open, so a
    closed map costs one boolean and leaves no scissor rect behind.

    The panel's rect is in CEF logical pixels with a TOP-left origin; the GL
    viewport the pass scissors to is BOTTOM-left. Flip Y here — getting it
    wrong draws the map mirrored up the screen.

    The logical->framebuffer scale is read off the height alone because the
    CEF view is kept at the window size in POINTS with dsf = framebuffer /
    window (see _compute_cef_resize), so both axes share one factor: the
    device-scale-factor.
    """
    is_open = star_map_panel.is_open()
    host_io.starmap_set_enabled(is_open)
    if not is_open:
        return
    _fw, _fh = framebuffer_size
    _scale = _fh / float(cef_view_h) if cef_view_h else 1.0
    _rx, _ry, _rw, _rh = star_map_panel.rect
    host_io.starmap_set_viewport(
        int(_rx * _scale),
        int(_fh - (_ry + _rh) * _scale),
        int(_rw * _scale),
        int(_rh * _scale))
    _cam = star_map_panel.cam.camera
    host_io.starmap_set_camera(_cam.eye(), _cam.target, _cam.up(),
                               _cam.fov_y_rad, _cam.near, _cam.far)
    host_io.starmap_set_scene(*_starmap_buffers(star_map_panel.scene))


def engage_warp(button, controller) -> None:
    """Helm "Warp" click -> run the warp spine. Module scope so it is testable.

    Thin wrapper over engine.appc.warp_button.engage — that module is now the
    single body shared by this direct call and the ET_WARP_BUTTON_PRESSED
    engine step (warp_button.engine_warp_step), see spec §1. `controller` is
    unused: the player fallback it used to supply
    (`controller.session.player`) is now `engine.appc.warp._player_hook`,
    configured in `run()` by the same `configure_warp_hooks(current_player=...)`
    call that wires the render hooks — confirmed still wired there.
    """
    from engine.appc import warp_button
    warp_button.engage(button)


def record_course_selection(module) -> None:
    """The player picked a warp point in the star map: record the course.

    Writes through set_player_destination, NOT SetDestination. The two differ
    in one respect that matters: SetDestination is the SDK entry point, and a
    mission calling it (E3M2.py:2124 -> "Systems.Vesuvi.Vesuvi4") latches that
    module as the mission's own target so the star map can point at it. The
    player browsing the map must move the course WITHOUT redefining where the
    mission wanted them to go.

    The player then engages the warp from the Helm "Warp" button.
    """
    import App
    btn = App.SortedRegionMenu_GetWarpButton()
    if btn is not None:
        btn.set_player_destination(module)
        # Carry the mission's arrival placement across with the destination.
        # MissionLib.LinkMenuToPlacement records it on the Set Course menu at
        # mission load (E1M1.py:673 moves the Starbase 12 arrival to
        # "PlayerSpecialStart"); in stock BC the menu's own course button
        # carried it to the warp button, which this modal replaced.
        from engine.appc import warp as _warp
        _warp.set_course_placement(btn, module)
    # Stock BC's SortedRegionMenu course buttons fired ET_SET_COURSE at the
    # Helm menu (Kiska's "ready to warp" ack); the CEF modal replaced that
    # menu, so fire it here.
    try:
        from engine.bridge_officers import announce_course_set
        announce_course_set()
    except Exception as _e:
        dev_mode.log_swallowed("announce course set", _e)


def _run_preboot_panel(panel, view_w=1280, view_h=720):
    """Pump one full-screen CEF panel before the game loop exists, until
    `panel.outcome` is set or the window closes.

    Shared by the first-run picker and the Mods screen. Everything the first
    -run loop learned the hard way applies (tests/host/test_first_run_pump_loop.py
    pins it, and the comments below carry the reasons): the scene pass is
    off, the page-load handler re-invalidates the panel so its first payload
    lands, and mouse moves/edges and the wheel are forwarded because run()'s
    own forwarding only exists inside the game loop. Added here: every key and
    typed character is drained from the window each frame and forwarded to
    CEF in one batch (cef_send_text_events -- native pairs them into real
    KEYDOWN+CHAR/KEYUP), and Escape is also offered to the panel
    (handle_key_esc).
    """
    try:
        import _dauntless_host as _h
    except ImportError:
        _h = None

    _set_handler = getattr(_h, "cef_set_event_handler", None) if _h else None
    if _set_handler is not None:
        prefix = panel.name + "/"

        def _dispatch(event: str) -> None:
            if event.startswith(prefix):
                panel.dispatch_event(event[len(prefix):])
        _set_handler(_dispatch)

    # CreateBrowser is asynchronous (~340ms measured -- see cef_lifecycle.cc's
    # execute_javascript()), and every cef_execute_javascript push is dropped
    # silently until the page's own <script> tags have run. Without this
    # handler the screen's only payload goes out on frame 1, is dropped, and
    # nothing ever pushes again -- render_payload() diffs against its own
    # cache and the snapshot never changes on its own. The load-end handler
    # is what actually gets a payload onto the page: it fires once the
    # browser reports the document loaded, and panel.invalidate() there
    # drops the cache so the very next render_payload() re-emits into a page
    # that can now receive it.
    _set_load_end = getattr(_h, "cef_set_load_end_handler", None) if _h else None
    if _set_load_end is not None:
        _set_load_end(panel.invalidate)

    _cef_send_mouse_move = getattr(_h, "cef_send_mouse_move", None) if _h else None
    _cef_send_mouse_click = getattr(_h, "cef_send_mouse_click", None) if _h else None
    _consume_scroll = getattr(_h, "consume_scroll_y", None) if _h else None
    _cef_send_wheel = getattr(_h, "cef_send_mouse_wheel", None) if _h else None
    _drain_text = getattr(_h, "drain_text_events", None) if _h else None
    _send_text_events = getattr(_h, "cef_send_text_events", None) if _h else None
    _esc_key = getattr(getattr(_h, "keys", None), "KEY_ESCAPE", 256) if _h else 256

    r.set_hologram_only_mode(True, (0.0, 0.0, 0.0))
    try:
        # Also invalidated by the load-end handler above once the page
        # actually loads (which may land before or after this first
        # iteration runs); kept here too since a panel handed in may not be
        # fresh (its diff cache already holding a payload).
        panel.invalidate()
        while not r.should_close() and panel.outcome is None:
            script = panel.render_payload()
            if script is not None and _h is not None:
                _h.cef_execute_javascript(script)
            # Forward mouse move + left-click edges so the panel's buttons
            # are actually clickable: run()'s main loop only ever forwards
            # mouse to CEF from INSIDE the game loop (pause menu, crew
            # menus, ...), and this loop runs before that one exists.
            # Mirrors run()'s pause-menu forwarding block
            # (_forward_mouse_to_cef + the mouse_button_pressed/released
            # edge pair), the only other place this project turns host
            # cursor state into CEF input.
            if _cef_send_mouse_move is not None:
                _mx, _my = _forward_mouse_to_cef(_h, _cef_send_mouse_move, view_w, view_h)
                if _cef_send_mouse_click is not None:
                    if host_io.mouse_button_pressed(_h.keys.MOUSE_BUTTON_LEFT):
                        _cef_send_mouse_click(_mx, _my, 0, True)
                    if host_io.mouse_button_released(_h.keys.MOUSE_BUTTON_LEFT):
                        _cef_send_mouse_click(_mx, _my, 0, False)
                # The wheel too, or a long list (the Mods screen) can't
                # scroll: run()'s wheel routing also lives in the game loop.
                if _consume_scroll is not None and _cef_send_wheel is not None:
                    _wheel = _consume_scroll()
                    if _wheel:
                        _cef_send_wheel(int(_mx), int(_my),
                                        int(round(_wheel * _WHEEL_PX_PER_NOTCH)))
            if _drain_text is not None and _send_text_events is not None:
                events = _drain_text()
                if events:
                    _send_text_events(events)
                for ev in events:
                    # (kind, code, scancode, action, mods): an Escape press.
                    if ev[0] == 1 and ev[1] == _esc_key and ev[3] == 1 \
                            and hasattr(panel, "handle_key_esc"):
                        panel.handle_key_esc()
            r.frame()
    finally:
        # Unguarded deliberately, unlike the JS call below: this only ever
        # assigns two native globals (g_hologram_only_mode, g_hologram_bg),
        # with no browser/CEF state to be torn down or absent -- there is no
        # failure mode for it to swallow.
        r.set_hologram_only_mode(False, (0.0, 0.0, 0.0))
        if _set_load_end is not None:
            # Replace rather than leave bound to this finished panel: run()
            # registers its OWN load-end handler later (once the game loop
            # exists), which would overwrite this anyway, but a bare no-op
            # here means there is no window -- however unlikely -- where a
            # reload could call back into a panel whose screen has ended.
            _set_load_end(lambda: None)
        # None = the panel stays up past this loop (a held boot notice).
        if _h is not None and panel.teardown_script is not None:
            try:
                _h.cef_execute_javascript(panel.teardown_script)
            except Exception as _e:
                dev_mode.log_swallowed("pre-boot panel teardown", _e)


def _run_first_run_screen(resolution, resolver=None, view_w=1280, view_h=720):
    """Draw the "Select Bridge Commander Install" screen until the player
    continues or quits. Returns the best Resolution reached.

    r.frame() already pumps CEF and composites it, so this loop is only:
    emit whatever the panel has to say, forward mouse input, draw, check
    the outcome.

    The 3D scene pass is OFF for the screen's whole lifetime. The game root
    is still unset here, so a scene pass could ask the renderer to resolve
    an asset path against the literal default -- hologram-only mode clears
    to a solid colour and skips the space and bridge passes entirely, which
    makes that impossible rather than unlikely.

    `resolver` is threaded in from _resolve_paths_or_report(), bound to the
    same argv/env/store it used for the resolve() that got us here (and
    through the same stock-scripts install check) -- so every re-resolve
    sees the sources boot saw, rather than whatever FirstRunPanel's own
    default (a fresh sys.argv/os.environ/SettingsStore read) would
    produce. Left None, FirstRunPanel falls back
    to that default itself, which is fine for a caller with no boot
    context (e.g. a test constructing the screen directly).

    `view_w`/`view_h` are the CEF OSR view's logical-pixel dimensions --
    the same _CEF_VIEW_W/_CEF_VIEW_H run() passes to cef_initialize().
    Threaded in rather than re-derived so the mouse-forwarding math below
    matches the view CEF was actually initialised with, the same way
    run()'s own pause-menu mouse-forwarding uses its copies of those two
    locals.

    The loop itself is `_run_preboot_panel`.
    """
    from engine.ui.first_run_panel import FirstRunPanel

    panel = FirstRunPanel(resolution, resolver=resolver)
    _run_preboot_panel(panel, view_w, view_h)
    return panel.resolution


def _boot_notice_wanted(environ, max_ticks, cef_ready, modules=None) -> bool:
    """Whether run() shows the boot notice splash.

    Every interactive launch, the first included. Never headless
    (OPEN_STBC_HOST_HEADLESS), never for a caller bounding the run with
    max_ticks (tests, harnesses), never under pytest, and never without a
    live CEF page to draw it into -- that loop could only ever time out.
    --smoke-check returns before run() is reached.
    """
    if modules is None:
        modules = sys.modules
    if not cef_ready:
        return False
    if environ.get("OPEN_STBC_HOST_HEADLESS"):
        return False
    if max_ticks is not None:
        return False
    return "pytest" not in modules


def _begin_boot_notice(view_w=1280, view_h=720, clock=None):
    """Fade Activision's required notice in (engine/ui/boot_notice_panel.py)
    and hand back with it held at full opacity, so boot can load the game
    behind it. Returns the held panel for _finish_boot_notice, or None when
    there is nothing to finish: the page never acknowledged it (logged), or
    the window closed.

    Between the two calls nothing pumps the window: it keeps presenting the
    last frame, which is the finished fade-in. The loop itself is
    `_run_preboot_panel`.
    """
    import time as _time
    from engine.ui.boot_notice_panel import ACK_TIMEOUT_S, BootNoticePanel

    panel = BootNoticePanel(
        clock=clock if clock is not None else _time.monotonic, hold=True)
    _run_preboot_panel(panel, view_w, view_h)
    outcome = panel.outcome
    if outcome == "unshown":
        print("[boot-notice] the page never showed the notice within "
              "%.0f s -- booting without it" % ACK_TIMEOUT_S, file=sys.stderr)
    return panel if outcome == "holding" else None


def _set_boot_audio_muted(muted: bool) -> None:
    """Silence every sound channel while the game loads behind the boot
    notice. The SDK starts sounds during the load (LoadBridge.py:213 plays
    AmbBridge) and the screen is showing the logo meanwhile. The backend
    re-applies a channel gain to sounds already playing, so a loop started
    under the mute is heard at its own gain once unmuted. The unmute restores
    the player's Audio tab levels, not full volume: engine.audio.volume keeps
    both and is the only caller of set_category_gain
    (test_nothing_else_owns_the_category_gains)."""
    from engine.audio import volume
    try:
        volume.set_muted(muted)
    except Exception as _e:
        dev_mode.log_swallowed("boot notice audio mute", _e)


def _finish_boot_notice(panel, view_w=1280, view_h=720):
    """The load behind the notice is done: play the rest of the 2 s hold (if
    the load was shorter) and the fade-out. Returns the panel's outcome:
    "shown", or None if the window closed.

    Must run BEFORE run() registers its own CEF event and load-end handlers:
    `_run_preboot_panel` installs its own and leaves a no-op load-end
    handler behind.
    """
    panel.release()
    _run_preboot_panel(panel, view_w, view_h)
    return panel.outcome


def _resolve_paths_or_report(view_w=1280, view_h=720, *, cef_ready=True):
    """Resolve the BC game root, asking the player if it is not configured.

    Returns the Resolution on success. Returns None after printing the
    full diagnostic, which means run() should return 1.

    Boot runs the stock-scripts install check here (spec 2026-11-11
    §4.1a): every resolve, the screen's re-resolves included, goes through
    engine.stock_scripts.checked(), so a root whose markers pass but which
    is missing (or cannot lift) a listed stock file comes back unresolved,
    its Validation hint naming the file. That reopens the first-run screen
    on the problem rather than failing mid-game at the module's first
    import. A passing check is memoised, so setup_sdk()'s require_install
    does not hash the install a second time.

    The screen is reachable from here and nowhere else: paths.current() is
    reached lazily by tools/ scripts, pytest and CI, none of which can drive
    a UI. A prompt reachable from the library would hang them, so the
    library never has one.

    argv/env/store are captured ONCE here and threaded explicitly into both
    the initial resolve() and the screen's resolver, rather than letting
    each call re-derive its own defaults (sys.argv[1:] / os.environ / a
    freshly-loaded SettingsStore) -- a `--game-dir` given at launch must
    still be there for every re-resolve the screen does, not just the first.

    `cef_ready` is run()'s own cef_initialize() return value. Every cef_*
    binding is a no-op stub in a `--no-cef` build, and cef_initialize()
    itself returns False when CEF is enabled but failed to come up -- in
    either case there is no live browser to draw the screen into, and
    pumping a loop that can never receive a click or a keypress would spin
    forever on a black window with no way out. Skip straight to the same
    describe_failure() + non-zero return a picker-less platform already
    gets, rather than hand off to a screen that cannot work.
    """
    import os as _os
    import sys as _sys
    from engine import stock_scripts as _stock_scripts
    from engine.settings_store import SettingsStore

    argv = _sys.argv[1:]
    env = _os.environ
    store = SettingsStore()
    store.load()

    resolution = _stock_scripts.checked(
        _paths.resolve(argv=argv, env=env, store=store))
    if not resolution.ok and cef_ready:
        resolution = _run_first_run_screen(
            resolution,
            resolver=lambda picked: _stock_scripts.checked(_paths.resolve(
                argv=argv, env=env, store=store, picked=picked)),
            view_w=view_w, view_h=view_h,
        )
    _paths.configure(resolution)
    # Writes only a valid CLI- or picker-sourced root: a root the boot check
    # refused is unresolved here, so it is never stored.
    _paths.persist(resolution, store=store)
    if not resolution.ok:
        print(_paths.describe_failure(resolution), file=_sys.stderr)
        return None

    # Mods layer over the resolved root, so this must follow both configure()
    # above and the resolution.ok check just above it. The game root is passed
    # EXPLICITLY from the local `resolution` this function just computed,
    # not read back via paths.game_root() -- that reads
    # the global paths._RESOLUTION, which a caller (a test that monkeypatches
    # paths.configure to a no-op, holding its own fake Resolution) may
    # deliberately leave stale or unconfigured. Reading the global here would
    # silently fall through to ambient, real-machine path resolution instead
    # of honouring that isolation. Guarded so a broken mods/ directory
    # (unreadable tree, a bug in a mod's own script triggering an unexpected
    # exception) never blocks boot -- it is reported and the game proceeds
    # modless, same as if mods/ were absent. Same argv/env this function
    # already resolved paths with, so a --mods-dir given at launch is
    # honoured.
    from engine import mods as _mods
    try:
        _mod_index = _mods.install(
            argv=argv, env=env,
            game_root=resolution.game)
    except Exception as _mod_exc:
        import traceback as _traceback
        print(f"[host_loop] mods.install() failed -- booting without mods: "
              f"{_mod_exc!r}\n{_traceback.format_exc()}", file=_sys.stderr)
    else:
        _report = _mods.describe(_mod_index)
        if _report:
            print(_report, file=_sys.stderr)

    return resolution


def _initial_window_size(environ) -> tuple:
    """Starting window size: DAUNTLESS_WINDOW_SIZE=WxH, else 1280x720.

    A perf baseline must be taken at a known size -- GPU cost scales with the
    pixels drawn (docs/reference/engine/perf-register.md, M-4). A bad value falls back
    to the default rather than stopping the game.
    """
    raw = str(environ.get("DAUNTLESS_WINDOW_SIZE", "")).strip().lower()
    w, sep, h = raw.partition("x")
    if sep and w.isdigit() and h.isdigit() and int(w) > 0 and int(h) > 0:
        return int(w), int(h)
    return 1280, 720


@dataclass
class FrameSimContext:
    """What the frame's sim section (_run_frame_sim) reads from run().

    The fixed fields are run()'s, built once before the frame loop. The
    carried fields are the section's state across frames: read at entry and
    written back at exit."""
    h: Any
    controller: Any
    director: Any
    view_mode: Any
    player_control: Any
    pause: Any
    input_map: Any
    xform_buf: Any
    tick_gameloop: Callable[[], None]
    snap_scene: Callable[[], None]
    close_star_map: Callable[[], None]
    consume_scroll: Optional[Callable[[], float]]
    cef_send_wheel: Optional[Callable[..., Any]]
    crew_menu_panel: Any
    perf_monitor_panel: Any
    # Carried only so Alt+Enter can dispatch the Configuration panel's own
    # toggle:fullscreen branch -- see _poll_fullscreen_chord.
    configuration_panel: Any
    collisions: Any
    verbose: bool
    tick_dt: float
    max_frame_dt: float
    cutscene: Any
    bridge_camera: Any
    char_anim: Any
    walk_ctrl: Any
    watch_ctrl: Any
    idle_gestures: Any
    node_anim: Any
    lip_runtime: Any
    letterbox_anim: Any
    # Carried across frames.
    accumulator: float
    previous_real_time: float
    bridge_left_pick_active: bool = False
    z_held_prev: bool = False
    v_held_prev: bool = False
    prev_interp_player: Any = None
    prev_player_set: tuple = (None, None)
    prev_view_set: Any = None
    prev_drawn_player_pose: Any = None
    # The last running frame's player interpolation flag (the motion
    # trace's; None until a running frame sets it).
    interp_player: Any = None
    # The Ship Property Viewer panel (or _NULL_PICKER): while it is open the
    # previewed player's render feed runs Python (spec §6 call 10).
    spv_panel: Any = None


class FrameSimResult(NamedTuple):
    """The section's locals run() reads after it (_run_frame_sim)."""
    now: Any
    wall_dt: Any
    frame_dt: Any
    player_dt: Any
    frame_game_dt: Any
    interp_alpha: Any
    sim_ticks: Any
    ships_this_tick: Any
    pose_of: Any
    player_interp_pose: Any
    session: Any
    player: Any


def _run_frame_sim(ctx: FrameSimContext, *, mx: float, my: float,
                   cursor_in_panel: bool) -> FrameSimResult:
    """One frame's sim: the fixed-timestep accumulator; at frame start the
    swap drain, the session sync, the keys and input; then each tick whole
    (GameLoop tick, weapons, combat, the tick boundary: native motion phase
    4, ruling 2); a second player-identity sync; the post-step pass and the
    scene reconcile. `ctx` carries the state across frames; the result is
    what run()'s render section reads."""
    import App
    from engine.core.timestep import step_accumulator
    from engine.core.transform_buffer import advance_ticks
    _h = ctx.h
    controller = ctx.controller
    director = ctx.director
    view_mode = ctx.view_mode
    player_control = ctx.player_control
    pause = ctx.pause
    input_map = ctx.input_map
    _xform_buf = ctx.xform_buf
    _tick_gameloop = ctx.tick_gameloop
    _snap_scene = ctx.snap_scene
    _close_star_map = ctx.close_star_map
    _consume_scroll = ctx.consume_scroll
    _cef_send_wheel = ctx.cef_send_wheel
    crew_menu_panel = ctx.crew_menu_panel
    perf_monitor_panel = ctx.perf_monitor_panel
    collisions = ctx.collisions
    verbose = ctx.verbose
    TICK_DT = ctx.tick_dt
    MAX_FRAME_DT = ctx.max_frame_dt
    cutscene = ctx.cutscene
    bridge_camera = ctx.bridge_camera
    char_anim = ctx.char_anim
    walk_ctrl = ctx.walk_ctrl
    watch_ctrl = ctx.watch_ctrl
    idle_gestures = ctx.idle_gestures
    node_anim = ctx.node_anim
    lip_runtime = ctx.lip_runtime
    _letterbox_anim = ctx.letterbox_anim
    _accumulator = ctx.accumulator
    _previous_real_time = ctx.previous_real_time
    _bridge_left_pick_active = ctx.bridge_left_pick_active
    z_held_prev = ctx.z_held_prev
    v_held_prev = ctx.v_held_prev
    _prev_interp_player = ctx.prev_interp_player
    _prev_player_set = ctx.prev_player_set
    _prev_view_set = ctx.prev_view_set
    _prev_drawn_player_pose = ctx.prev_drawn_player_pose
    _interp_player = ctx.interp_player
    _mx, _my, _cursor_in_panel = mx, my, cursor_in_panel
    # Hull hide reasons are per frame (engine/hull_visibility.py).
    hull_visibility.begin_frame()

    # --- frame sim: begin ---
    frame_profiler.mark("sim")
    # --- Sim advance: fixed-timestep accumulator ---
    # frame_dt is the real wall-clock since the previous frame.
    # While frozen we force it to 0 so the accumulator cannot
    # grow and there is no catch-up burst on resume. The cap
    # bounds the inner while-loop after a stalled render frame.
    # Frozen = pause menu OR the DevTools window (which stops the
    # world so the overlay under inspection holds still).
    pause.set_external_freeze(_devtools_frozen(_h))
    _now = _frame_clock()
    # The raw wall delta, kept apart from _frame_dt (which the freeze
    # zeroes): the Bridge Editor's preview clock runs while the
    # (hidden) pause menu freezes the sim (spec 2026-10-08-bridge-emitters §12.2).
    _wall_dt = _now - _previous_real_time
    _frame_dt = _wall_dt
    _previous_real_time = _now
    if perf_monitor_panel is not None:
        perf_monitor_panel.tick(_wall_dt)
    if pause.sim_frozen:
        _frame_dt = 0.0
        # No tick runs, so no tick boundary drains: the mirror's
        # pending frees and off-main pushes are applied here (no
        # kernel session is open between frames).
        _native_combat.drain()
    _accumulator, _sim_ticks_this_frame = step_accumulator(
        _accumulator, _frame_dt, TICK_DT, MAX_FRAME_DT
    )
    frame_profiler.note_sim_ticks(_sim_ticks_this_frame)
    # Per-render-frame delta for the player input integrator.
    # _apply_input runs once per render frame, so its dt must
    # be the wall-clock delta since the last frame — not the
    # fixed sim TICK_DT. Otherwise at 120 Hz monitor refresh
    # the player ship rotates / accelerates 2× too fast (BC
    # Galaxy 360° yaw collapses from 24 s to 12 s). Clamp
    # matches step_accumulator's spiral-of-death cap so a
    # stalled frame doesn't teleport the player.
    _player_dt = 0.0 if pause.sim_frozen else min(max(_frame_dt, 0.0), MAX_FRAME_DT)
    # The GAME time this frame covers: the GameLoop ticks it runs.
    # Everything below that steps game state does so once per tick
    # (inside _whole_tick, or `for _ in range(_sim_ticks_this_frame)`)
    # or by this -- never by one TICK_DT per frame, which ran combat at
    # a third of its speed in a 3-tick frame and double speed at 120
    # fps (tests/host/test_frame_rate_independence.py).
    _frame_game_dt = _sim_ticks_this_frame * TICK_DT
    _interp_alpha = _accumulator / TICK_DT  # in [0, 1) after step_accumulator

    # Only snap the camera when a sim tick actually fired —
    # no tick means no state change to follow.
    if _sim_ticks_this_frame > 0:
        had_pending_swap = controller.pending_swap is not None
        # Clear any stale cutscene from the OUTGOING mission BEFORE the
        # drain — the drain runs the incoming mission's Initialize()/
        # Briefing(), which queues that mission's own camera/door
        # requests. Resetting after the drain would wipe the freshly
        # queued walk-on (the camera then never moves).
        if had_pending_swap:
            cutscene.reset()
            bridge_camera.reset_cutscene_pose()
            char_anim.reset()
            walk_ctrl.reset()
            watch_ctrl.reset()
            idle_gestures.reset()
            node_anim.reset(renderer=r)
            lip_runtime.clear()
            _letterbox_anim.reset()
            _close_star_map()
        controller._drain_pending_swap()
        if had_pending_swap:
            _snap_scene()
            # Same discontinuity: never blend the player in from a
            # pose that belonged to the previous scene.
            host_io.interp_handover_cancel()
            # Nor fly the new mission's player at the old one's throttle
            # (the helm is one object for the whole run; our design). The
            # new session names its player at realize, so no player change
            # fires for it below.
            player_control.reset()
            _prev_interp_player = None
            _prev_drawn_player_pose = None
            # Nor re-base across a swap: the old sets are gone.
            _prev_player_set = (None, None)
            _prev_view_set = None
    else:
        had_pending_swap = False

    session = controller.session
    with frame_profiler.scope("sim.session_sync"):
        # Fire QuickBattle's stored preload-done event (if pending) BEFORE
        # reconciliation. Its handler (StartSimulation2) spawns the player
        # ship; firing first means the reconciliation pass below realizes
        # that ship in the same tick. Fire-once and fully guarded — a no-op
        # for missions that never set a preload-done event.
        _fire_pending_preload_done()
        # Remove SetDeleteMe(1)-flagged objects from their set (QuickBattle
        # "End Combat" clears the battle this way); the reconciliation below
        # then tears down their render instances.
        _process_object_deletions()
        # A load requested a GC freeze: collect + freeze AFTER the sweep, one
        # frame after the request, so a swept battle's ships have left both
        # their set and the scene reconcile (engine/core/gc_freeze.py).
        gc_freeze.service()
        # Mirror the SDK config-dialog flag onto the Quick Battle Setup
        # panel: opens it when the player clicks the XO menu's config
        # button, closes it on Close/Start. Boot leaves it closed.
        _sync_quick_battle_panel(controller)
    # The camera follows session.player; _sync_player_identity (just
    # below, again after the ticks, and in the scene reconcile after
    # the sim) calls this when the player's identity changed
    # (RecreatePlayer's destroy+recreate). Snap so the new player
    # doesn't lerp from the destroyed ship's pose, and re-seed the
    # director's ship-radius distances.
    def _on_player_change(new_player, _d=director, _xb=_xform_buf,
                          _pc=player_control):
        _r = new_player.GetRadius()
        _d.chase.set_ship_radius(_r)
        _d.tracking.set_ship_radius(_r)
        _d.snap()
        _xb.reset_all()
        # The helm belongs to the ship it flew: the new player keeps its
        # own motion, never the old one's throttle (our design).
        _pc.reset(new_player)
    # Sync the player BEFORE the sim reads it: the preload-done event
    # above may have just run RecreatePlayer, and the scene reconcile
    # that would otherwise catch it runs after the sim (Ruling 11).
    if session is not None:
        _sync_player_identity(session, _on_player_change)
    player = session.player if session is not None else None
    if had_pending_swap and player is not None:
        _r = player.GetRadius()
        director.chase.set_ship_radius(_r)
        director.tracking.set_ship_radius(_r)

    # Render-pose interpolation (smooth motion on high-refresh displays).
    # Populated below when the sim is live; left None while paused, in
    # which case the camera reads live poses and every hull keeps the
    # matrix the last compose drew. See _make_render_pose_provider /
    # _sync_instance_transforms.
    _pose_of = None
    _player_interp_pose = None

    # Mouse-wheel routing (runs every frame, paused or not). Scroll
    # delta is consumed once per tick — the single consumer of the
    # accumulator. Over a CEF surface (a pause/config modal is open,
    # or the cursor is over a HUD panel) → scroll that panel; over
    # open space in exterior view → step the ship throttle. Replaces
    # the old camera scroll-zoom. Old bindings without the accumulator
    # return 0.0 via the fallback.
    with frame_profiler.scope("sim.keys"):
        scroll_y = _consume_scroll() if _consume_scroll is not None else 0.0
        _route_scroll_wheel(
            scroll_y,
            route_to_panel=(pause.is_open or _cursor_in_panel),
            mx=_mx, my=_my,
            send_wheel=_cef_send_wheel,
            player_control=player_control,
            can_throttle=(player is not None and view_mode.is_exterior),
        )

        # Alt+Enter: full screen. Outside the `not pause.is_open` block
        # below on purpose -- the pause menu is exactly where a player who
        # just discovered the setting will try the shortcut, and the window
        # is a host concern, not a simulation one.
        _poll_fullscreen_chord(_h, ctx.configuration_panel)

        if not pause.is_open:
            # Dev-mode keybindings (no-op when --developer is not set).
            # register_for_frame re-binds handlers that close over the
            # current player/session each tick; dispatch_dev_key reads
            # _h.key_pressed for every registered key and fires matching
            # handlers. Skipped silently when dev_mode.is_enabled() is False.
            if _h is not None and dev_mode.is_enabled():
                dev_keybindings.register_for_frame(_h, session, player)
                for key, _desc in dev_mode.keybinding_descriptions():
                    if host_io.key_pressed(key):
                        dev_mode.dispatch_dev_key(key)

            # F12: toggle CEF DevTools for the UI overlay.
            if _h is not None and host_io.key_pressed(_h.keys.KEY_F12):
                _h.cef_toggle_devtools()

            # Cmd+R / Ctrl+R: hot-reload the CEF overlay's HTML.
            # Reload only when Cmd (macOS) or Ctrl (Linux/Windows) is held;
            # bare R is reverse-thrust and must not be intercepted.
            if _h is not None and host_io.key_pressed(_h.keys.KEY_R):
                _cmd_held = host_io.key_state(_h.keys.KEY_LEFT_SUPER) if hasattr(_h.keys, "KEY_LEFT_SUPER") else False
                _ctrl_held = host_io.key_state(_h.keys.KEY_LEFT_CONTROL) if hasattr(_h.keys, "KEY_LEFT_CONTROL") else False
                if _cmd_held or _ctrl_held:
                    _h.cef_reload()

    # This frame's ships: each whole tick rebuilds it (_whole_tick), a
    # running frame with no tick builds it once after the ticks; None
    # on a frozen frame (the render section keys the combat feed push
    # off it).
    _ships_this_tick = None
    # The input below is SIMULATION — ship/camera input, firing — so it
    # gates on sim_frozen, not on the menu, as the post-tick pass does.
    # The DevTools keys above deliberately sit in the is_open block
    # instead: DevTools freezes the sim, so gating F12 on sim_frozen
    # would make it impossible to press F12 a second time to close
    # DevTools again.
    if not pause.sim_frozen:
        # Apply keyboard input to the player ship's transform and to the
        # orbit camera (see _apply_input below).

        with frame_profiler.scope("sim.input"):
            if player is not None and _h is not None:
                # Alert keys (Shift+1/2/3) run before the throttle handler;
                # _PlayerControl.apply checks _shift_held() to skip digit
                # throttling on the same press.
                _apply_alert_keys(_h, player)
                # C-key: toggle Chase ↔ Tracking (only enters Tracking if
                # the player has a valid target). key_pressed fires once per
                # key-down event (not while held). Gate on exterior view so
                # the mode cannot flip silently while the bridge is active.
                if view_mode.is_exterior and host_io.key_pressed(input_map.code("camera_cycle")):
                    director.toggle_mode(player=player)
                # Z-key: ZoomTarget framing while held. Held-state (not
                # press-edge) so the camera enters/exits as the key state
                # changes. The `not director.tracking.zoom_target_active`
                # retry guard lets a Z-held-during-target-acquisition
                # succeed on whichever frame the target appears.
                z_held_now = view_mode.is_exterior and host_io.key_state(input_map.code("camera_zoom_target"))
                if z_held_now and not director.tracking.zoom_target_active:
                    director.start_zoom_target(player=player)
                elif z_held_prev and not z_held_now:
                    director.end_zoom_target()
                z_held_prev = z_held_now
                # =/- sticky zoom: press-edge (OS auto-repeat for hold).
                if view_mode.is_exterior and host_io.key_pressed(input_map.code("camera_zoom_in")):
                    director.zoom_in()
                if view_mode.is_exterior and host_io.key_pressed(input_map.code("camera_zoom_out")):
                    director.zoom_out()
                # V-key: Reverse Chase while held. Same hold-state
                # edge detection as Z, with a retry guard so a
                # V-held-during-mode-transition succeeds on the
                # next eligible frame.
                v_held_now = view_mode.is_exterior and host_io.key_state(input_map.code("camera_reverse_chase"))
                if v_held_now and not director.chase.reverse_active:
                    director.start_reverse()
                elif v_held_prev and not v_held_now:
                    director.end_reverse()
                v_held_prev = v_held_now
                # Shift+mouse: orbit yaw/pitch additive on top of
                # arrow keys. Drain the mouse delta unconditionally
                # in exterior view so non-Shift mouse motion doesn't
                # accumulate and snap the camera on the next Shift
                # press.
                mouse_dx_exterior, mouse_dy_exterior = 0.0, 0.0
                if view_mode.is_exterior:
                    mouse_dx_exterior, mouse_dy_exterior = host_io.consume_mouse_delta()
                shift_held = view_mode.is_exterior and (
                    host_io.key_state(_h.keys.KEY_LEFT_SHIFT) or
                    host_io.key_state(_h.keys.KEY_RIGHT_SHIFT)
                )
                if shift_held and director.mode is CameraMode.CHASE:
                    director.chase.apply_mouse_delta(
                        mouse_dx_exterior, mouse_dy_exterior)
                # dt = _player_dt (wall-clock frame delta), not TICK_DT —
                # see comment at the accumulator step. _apply_input fires
                # once per render frame, so its dt is the wall delta.
                _apply_input(view_mode, player_control, director,
                             player=player, dt=_player_dt, h=_h)

            # Bridge crew-menu click. On the bridge the cursor is locked for
            # mouse-look, so the player AIMS by looking: the reticle is
            # screen centre.
            #   - No menu open: centre an officer and left-click → open that
            #     officer's crew menu (else the click falls through to
            #     _poll_mouse_buttons and fires phasers).
            #   - Menu open: the cursor is freed for the CEF menu; a click on
            #     the menu itself is consumed earlier by the CEF panel
            #     forwarding, so any left press we still see here is OFF the
            #     menu → close it.
            # mouse_button_pressed consumes the edge, so we only call it once
            # we've decided to intercept — leaving genuine empty-space clicks
            # to fire phasers.
            if view_mode.is_bridge and _h is not None:
                _bridge_left_pick_active = bridge_officer_picking.handle_click(
                    _h, r, bridge_camera, crew_menu_panel,
                    _bridge_left_pick_active)

            # Forward mouse button edges into the input manager (fire
            # events route via g_kKeyboardBinding → TCW handlers).
            _poll_mouse_buttons(_h)
            _poll_function_keys(_h, input_map)
            _poll_fire_keys(_h, input_map)
            _poll_modifier_chords(_h)
            # General key stream → BC's raw ET_KEYBOARD window event.
            # Runs AFTER the three tables above so their _fn_key_prev
            # entries are already written for this frame (it skips the
            # keys they own, but the ordering keeps that invariant
            # obvious).
            _poll_raw_keyboard(_h, input_map)
            _poll_skip_dialogue(_h, input_map)

            # Manual Aim (H): re-pick the cursor's hull point on the
            # player's target, or revert to the subsystem lock. Sim side
            # on purpose -- it mutates the player's target offset, which
            # the weapon ticks and the phaser ticks in _advance_combat
            # (each whole tick below) all read this same frame. At frame
            # start it picks against last frame's target pose with last
            # frame's camera, which agree.
            manual_aim.update(
                player=player,
                tcw=TacticalControlWindow.GetInstance(),
                ship_instances=(session.ship_instances if session is not None else None),
                is_exterior=view_mode.is_exterior,
            )

    # --- Each tick runs whole (native motion phase 4, ruling 2) ---
    # Everything above ran at FRAME START, before tick 0: the swap
    # drain, the session sync (preload-done spawn, deletions, player
    # identity), the keys and the input stages (the manual player's
    # integrator, fire keys, mouse, chords, Manual Aim). So this
    # frame's first AI tick sees this frame's manual pose and firing
    # state, and a press reaches the frame's first combat tick.
    #
    # One whole tick: GameLoop tick i (timers, the TimeSliceProcess
    # scheduler, the AI tree-walk, collision avoidance, motion and the
    # per-ship shield/power/cloak/repair updates), then weapons and
    # combat tick i on the ships alive after it, then the combat tick
    # boundary (the tick's held effects, GameLoop's included:
    # owns_boundary=False). Combat tick i reads motion tick i's poses,
    # and AI tick i+1 sees combat tick i's hits. Torpedo flight, phaser
    # dwell, weapon charge and every effect clock step by TICK_DT, once
    # per GAME TICK, never once per frame (see _frame_game_dt).
    def _whole_tick():
        nonlocal _ships_this_tick
        _tick_gameloop()
        # The tick may have killed or spawned a ship: the list is
        # materialized once per tick, after its GameLoop tick, and both
        # consumers below share it.
        with frame_profiler.scope("sim.ship_list"):
            _ships_this_tick = list(_all_ships_for_tick())
        # Weapon events and sounds both produce are delivered
        # when this closes (_combat_effect_scope; always on).
        with _combat_effect_scope():
            with frame_profiler.scope("sim.weapons"):
                _advance_weapons(_ships_this_tick, TICK_DT)
            with frame_profiler.scope("sim.combat"):
                _advance_combat(
                    _ships_this_tick, TICK_DT,
                    ship_instances=(session.ship_instances if session is not None else None),
                    ship_emitters=(session.ship_emitters if session is not None else None),
                    player=player,
                    planet_instances=(session.planet_instances if session is not None else None),
                    # Pushed after the camera, once the render origin is
                    # set (_push_combat_render_data below).
                    push_render_data=False,
                )
        _combat_tick_boundary()

    # advance_ticks rolls the interpolation buffer and, on a frame
    # that runs 2+ ticks, re-seats its prev just before the last one
    # (after whole tick n-1's boundary), so the drawn pose always
    # blends across exactly one tick. The tick count was decided at
    # the frame top: a frame frozen mid-frame (a dev key in sim.keys)
    # still runs its whole ticks.
    advance_ticks(_xform_buf, _sim_ticks_this_frame, _whole_tick)
    # The warp tunnel's destination preload: at most one model load
    # per frame, so no tunnel frame pays for the whole destination.
    with frame_profiler.scope("warp.preload"):
        _step_warp_preload()

    # A tick may have changed the game's player (an SDK timer's
    # RecreatePlayer): sync again, so the post-tick pass below
    # (sensor contacts, crew prompts, dash, hand-off) drives the new
    # ship this frame, as the old post-tick session sync did.
    if session is not None:
        _sync_player_identity(session, _on_player_change)
    player = session.player if session is not None else None

    if not pause.sim_frozen:
        # A frame that ran no tick still builds the list once, for the
        # render section's combat feed.
        if _ships_this_tick is None:
            with frame_profiler.scope("sim.ship_list"):
                _ships_this_tick = list(_all_ships_for_tick())

        # Player-only contact manager: bands, proximity events and the
        # identification dwell (engine/appc/sensor_contacts.py). Sim-gated
        # by the enclosing `not pause.sim_frozen`; it runs its own 1 s
        # sweep cadence internally.
        if player is not None:
            import App  # deferred: matches host-loop convention
            from engine.appc import sensor_contacts
            sensor_contacts.tick(player, App.g_kUtopiaModule.GetGameTime())

        # Crew "raise shields" prompts in asteroids / radiation
        # (engine/appc/crew_hazard_prompts.py). Sim-gated like the
        # contact manager above; polls at 1 Hz on game time.
        if player is not None:
            global _crew_hazard_prompts
            if _crew_hazard_prompts is None:
                from engine.appc.crew_hazard_prompts import CrewHazardPrompts
                _crew_hazard_prompts = CrewHazardPrompts()
            _crew_hazard_prompts.update(
                player, App.g_kUtopiaModule.GetGameTime())

        # Nebula membership → enter/exit events, environmental
        # damage, sensor scaling. Sim dt (TICK_DT), once per game tick
        # like combat above; gated by the enclosing
        # `not pause.sim_frozen` (no effects while frozen); no-op for
        # sets without a nebula.
        _neb_set = _resolve_active_set(player)
        if _neb_set is not None:
            global _nebula_tracker
            if _nebula_tracker is None:
                from engine.appc.nebula_runtime import NebulaTracker
                _nebula_tracker = NebulaTracker()
            import App  # deferred: matches host-loop convention

            # Radial-profile radiation (engine/appc/radiation.py):
            # drain + outages via 16 Hz ET_ENVIRONMENT_DAMAGE. Ships
            # inside an armed local nebula ride the tracker's events.
            global _radiation_driver
            if _radiation_driver is None:
                from engine.appc.radiation import RadiationDriver
                from engine.systems import profile as _profile
                _radiation_driver = RadiationDriver(_profile.sample_for_object)
                _nebula_tracker.env_listeners.append(
                    _radiation_driver.on_local_event)
            # Two stages per tick, the nebula's first (native App layer
            # Stage 4d, R2): the nebula step delivers its events at the end
            # of its own effect-queue session (engine/appc/nebula_runtime);
            # the damage kinds a delivery produces are held for the
            # frame-end boundary below. That session's end also delivers
            # any tractor event still pending (an SDK handler run since
            # _combat_tick_boundary -- player sync, contact proximity --
            # may Start/StopFiring a tractor): earlier in the same frame
            # than the frame-end boundary that used to deliver it, ahead
            # of the nebula events (accepted, our design).
            # The radiation stage is native too (engine/appc/radiation,
            # Stage 4d Task 2): its own session, after the nebula's, reading
            # the tracker's armed ships itself.
            for _tick_i in range(_sim_ticks_this_frame):
                _nebula_tracker.update(_neb_set, TICK_DT)
                _radiation_driver.update(_neb_set, TICK_DT)

            # Shared nebula-state locals used by ALL nebula drivers
            # (thunder, hull-discharge, wake).  Computed once here so
            # each per-toggle block can read them without duplication.
            in_neb = (player is not None
                      and _nebula_tracker.inside_any(player))
            _gt = App.g_kUtopiaModule.GetGameTime()

            # The radial profile at the player: hull sparks follow its
            # radiation, the impulse wake its gas (engine/systems/profile_fx).
            from engine.systems import profile as _profile
            from engine.systems import profile_fx as _profile_fx
            from engine.appc import warp_state as _warp_state
            _prof_sample = (_profile.sample_for_object(player)
                            if player is not None else _profile.CLEAR)
            _warping = (player is not None
                        and _warp_state.is_ship_warping(player))

            # Nebula lightning: tick the thunder driver while the player
            # is in a clump or the profile's thick cloud
            # (profile_fx.lightning_active).  Visual/audio only; gated
            # by the toggle.
            # Lazy construct (mirrors _nebula_tracker).
            global _nebula_thunder
            if r.nebula_lightning_enabled():
                if _nebula_thunder is None:
                    from engine.appc.nebula_thunder import NebulaThunderDriver
                    _nebula_thunder = NebulaThunderDriver()
                fwd = player.GetWorldForwardTG() if player is not None else None
                fwd_t = (fwd.x, fwd.y, fwd.z) if fwd is not None else (0.0, 1.0, 0.0)
                _nebula_thunder.update(
                    _profile_fx.lightning_active(
                        in_neb, _prof_sample, _warping),
                    _frame_game_dt, _gt, fwd_t)
                for name in _nebula_thunder.pop_due_audio(_gt):
                    try:
                        from engine.audio.tg_sound import TGSoundManager
                        TGSoundManager.instance().PlaySound(name)
                    except Exception:
                        pass
                # Hull electrical discharges: crackle on the hull while
                # in a nebula, rate ∝ the nebula's damage.  Gated by
                # the Nebula Lightning toggle (shared with the flashes).
                # Lazy construct mirrors _nebula_thunder above.
                global _hull_discharge
                if _hull_discharge is None:
                    from engine.appc.hull_discharge import HullDischargeDriver
                    _hull_discharge = HullDischargeDriver()
                clump_rate = 0.0
                hull_pts = []
                if in_neb and player is not None:
                    pset = player.GetContainingSet()
                    if pset is not None:
                        for obj in pset.GetClassObjectList(App.CT_NEBULA):
                            neb = App.MetaNebula_Cast(obj)
                            if neb is not None and neb.IsObjectInNebula(player):
                                clump_rate = _nebula_clump_rate(neb)
                                break
                sparking, dmg_rate = _profile_fx.discharge_inputs(
                    in_neb, clump_rate, _prof_sample, _warping)
                if sparking and player is not None:
                    pset = player.GetContainingSet()
                    # Anchor sparks across the WHOLE hull (saucer rim,
                    # nacelles, pylons) via the model's surface-point
                    # sample, not just the central subsystem mounts.
                    _piid = (session.ship_instances.get(player)
                             if session is not None else None)
                    # VIEW coordinates, both sources: the discharge
                    # feed is pushed through frames.view_to_render.
                    if _piid is not None:
                        # Drawn pose: sparks are VFX on the hull
                        # the player sees.
                        hull_pts = r.instance_surface_points(
                            _piid, drawn=True)
                    if not hull_pts:
                        # Fallback: subsystem mounts (central, but better
                        # than nothing) when no surface sample is available.
                        from engine.appc.subsystems import subsystem_world_position
                        _hview = _frames.viewing_set()
                        for sub in player.GetSubsystems():
                            wp = subsystem_world_position(sub, player)
                            _hp = _frames.in_view(_hview, pset,
                                                  wp.x, wp.y, wp.z)
                            hull_pts.append(_hp if _hp is not None
                                            else (wp.x, wp.y, wp.z))
                _hull_discharge.update(sparking, dmg_rate, _frame_game_dt, hull_pts, _gt)

            # Nebula ship wake: record the player's path while in a nebula.
            # Gated by Volumetric Nebulae ONLY (spec §7: "no cloud → no
            # wake"), independent of the Nebula Lightning toggle.
            global _nebula_wake
            if r.volumetric_nebulae_enabled():
                if _nebula_wake is None:
                    from engine.appc.nebula_wake import NebulaWakeTracker
                    _nebula_wake = NebulaWakeTracker()
                _emitters = []
                _waking = _profile_fx.wake_active(in_neb, _prof_sample, _warping)
                if _waking and player is not None:
                    from engine.appc.subsystems import active_impulse_emitters
                    _emitters = active_impulse_emitters(player)
                _nebula_wake.update(_waking, _emitters, _gt)

        # Collision detection + response (ships/asteroids/moons/
        # planets). Runs once per render frame after motion + player
        # input, so every body's post-thrust position is current.
        # Reuses combat.apply_hit for impact damage; injects a
        # mass-weighted impulse into each body's decaying
        # _collision_velocity overlay. Spec
        # docs/superpowers/specs/2026-06-11-collision-response-design.md.
        # dt = _player_dt (clamped wall-clock frame delta), matching
        # the player integrator — the collision-velocity overlay is
        # real-time motion, so it advances/decays on real elapsed time,
        # not the fixed sim TICK_DT.
        # BC's warp FSM (dewarp transitions + warp-in slides) advances
        # on game time inside GameLoop.tick (warp_state.tick_warp_states),
        # which runs above, before collisions: a ship in warp is
        # non-collidable (collisions._collisions_enabled), so a dewarp
        # that completes this frame is collidable THIS frame, not next.
        # sync_flythrough is the leak guard — once the warp animator is
        # inactive the flythrough ship cannot still read as warping,
        # however the sequence ended.
        from engine.appc import warp_state as _warp_state
        from engine import warp_vfx as _wv_state
        _warp_state.sync_flythrough(_wv_state.get().is_active())

        with frame_profiler.scope("sim.debris_chunks"):
            from engine.appc import debris_chunk as _debris_chunk
            with frame_profiler.scope("dc.tick"):
                _debris_chunk.tick(_player_dt, r)
            from engine.appc import hull_breakup as _hull_breakup
            with frame_profiler.scope("dc.breakup_drain"):
                _hull_breakup.drain()
            from engine.appc import hull_wear as _hull_wear
            with frame_profiler.scope("dc.wear_drain"):
                _hull_wear.drain()

        with frame_profiler.scope("sim.collisions"):
            collisions.tick_collisions(
                _player_dt,
                ship_instances=(session.ship_instances if session is not None else None),
            )

        # Rock breakup, render side (rock-class spec §2): the death
        # burst (crack flash, dust, light) engine.rocks.death queued
        # -- this frame's collision kills included. Breakup debris is
        # a free minor cloud (engine.rocks.minors), not bodies here.
        with frame_profiler.scope("sim.rock_breakup"):
            from engine.rocks import vfx as rock_vfx
            rock_vfx.pump()
            _pump_minor_contact(player, session=session)
            _pump_scenery_contact(player, session=session)

        with frame_profiler.scope("sim.rock_promotion"):
            _pump_rock_promotion(player, session=session)

        # The frame-end boundary (native damage, ruling R8): what the
        # post-step pass above reported -- radiation, hull breakup,
        # collisions, scenery contact, rock promotion's restores --
        # is delivered now, its deaths included, not a frame later.
        with frame_profiler.scope("sim.effects_frame"):
            _effect_queue.boundary()

        # The player's dash (engine/appc/dash.py): its align, its
        # engage, and the drop-out of a flight that ended this frame
        # -- before the hand-off tick, so a drop-out's own hand-off
        # lands first.
        with frame_profiler.scope("sim.travel"):
            if player is not None:
                from engine.appc import dash
                dash.tick(player, _player_dt)

            # The impulse region hand-off (in-system-warp spec section 3,
            # rule H): the player crosses into another region's sphere
            # under its own power. Runs after collisions (this frame's
            # last mover of the player) and before the scene reconcile,
            # which reads the player's containing set to decide what the
            # render scope shows this frame. A no-op while the player is
            # dashing (handoff._is_dashing) -- Task 4's drop-out calls
            # handoff.hand_off directly once the flight ends.
            if player is not None:
                from engine.systems import handoff
                handoff.tick(player)

        # The scene reconcile (_reconcile_scene): load the player's
        # system, realize / tear down / cull / hide ships for the
        # render scope, and diff the viewed frame's map bodies. It
        # reads frames.viewing_set(), so it runs HERE -- after every
        # part of the frame's sim that can change the view (the timers
        # in loop.tick, input and clicks that engage a warp, combat,
        # the warp FSM, collisions) and immediately before
        # _sync_instance_transforms, the camera and
        # _apply_render_origin, which read the same view. Before the
        # sim, a frame that changed the view drew map bodies in the
        # OLD view's coordinates. INVARIANT: it is the FIRST visibility
        # writer of the frame -- warp hide (in _sync_instance_
        # transforms), SPV, bridge player and cloak all run after it;
        # the scope only records scope_hidden and hull_visibility.flush
        # pushes the combined hide. Order guarded by
        # tests/host/test_scene_reconcile_ordering.py.
        with frame_profiler.scope("sim.reconcile"):
            _reconcile_scene(
                session, controller.renderer, nif_cache=controller,
                on_player_change=_on_player_change, verbose=verbose)
            # It may have retargeted session.player (RecreatePlayer).
            player = session.player if session is not None else None
            # The reconcile above may have just realized a player ship
            # RecreatePlayer created with an unknown (0) radius -- catch
            # up the cameras now that GetRadius() is real.
            _reconcile_camera_radius(director, player)

        # Sync transforms for known instances: every ship is drawn
        # through the native interpolation buffer (phase 3c). The
        # player is drawn live while manually flown (integrated per
        # render frame in _PlayerControl, already smooth) and
        # interpolated otherwise; every other ship is integrated on
        # the 60 Hz tick and drawn at lerp(prev, cur, _interp_alpha).
        # advance_ticks rolled the buffer above; the frame-end
        # capture below records the new current state. This only
        # affects what is drawn — the ship objects keep live
        # transforms, so physics/AI/combat are unaffected.
        with frame_profiler.scope("sim.render_xforms"):
            if session is not None:
                # Render-pose provider: the camera (below) and the
                # renderer must anchor on IDENTICAL per-ship poses: both
                # read the native drawn pose (interp_sample /
                # interp_compose).
                _player_iid_i = (session.ship_instances.get(player)
                                 if player is not None else None)
                # Interpolate the player render when it is NOT being flown
                # per render frame by _PlayerControl: a helm-AI / waypoint
                # order (GetAI) OR an active in-space cutscene (the player
                # is scripted, never manually flown then, and a cutscene
                # camera is commonly locked onto it — so its 60 Hz-stepped
                # motion must be interpolated or the whole shot judders).
                # An in-system dash too: its flight steps the ship on the
                # tick (_player_render_interpolated).
                _interp_player = _player_render_interpolated(
                    player, sim_frozen=pause.sim_frozen,
                    cutscene_active=_active_cutscene_camera() is not None)
                # The SPV's previewed player runs its render feed in
                # Python (spec §6 call 10): here and in the sync below.
                _spv = ctx.spv_panel
                _spv_python = (
                    (_player_iid_i,)
                    if (_player_iid_i is not None and _spv is not None
                        and dev_mode.is_enabled() and _spv.is_open())
                    else ())
                if _player_iid_i is not None:
                    _set_player_interp_mode(session, _xform_buf, player,
                                            _player_iid_i, not _interp_player,
                                            python_iids=_spv_python)
                # The frame-end publish: every tracked ship's current
                # snapshot from the live store, after every per-frame
                # pose writer and before the camera samples it.
                _xform_buf.capture()
                # A hand-off (the same player, another region set): the
                # slot and any handover window hold the old set's
                # coordinates -- re-seed / drop them, and never open a
                # window from last frame's (old-set) drawn pose.
                _pset = (player.GetContainingSet()
                         if player is not None else None)
                if (player is not None
                        and _prev_player_set[0] is player
                        and _prev_player_set[1] is not None
                        and _pset is not _prev_player_set[1]):
                    _rebase_player_render(_xform_buf, _player_iid_i)
                    _prev_drawn_player_pose = None
                _prev_player_set = (player, _pset)
                # The viewed set changed within the frame (a hand-off):
                # re-base the cameras and drop the dust history before
                # the camera is solved below.
                _view_now = _frames.viewing_set()
                _view_off = _view_rebase_offset(_prev_view_set, _view_now)
                if _view_off is not None:
                    _rebase_view(r, director, _view_off)
                _prev_view_set = _view_now
                # Handover easing: the pipeline the player is drawn from
                # flips between live (manual) and interpolated (AI /
                # scripted), and those sit a tick apart. The window is
                # advanced ONCE a frame, here, ahead of both the
                # camera's sample and the sync's compose, so the two
                # see one elapsed time; a flip then opens a window
                # from the pose the compose drew last frame.
                host_io.interp_handover_advance(_player_dt)
                _drive_handover_smoother(
                    _player_iid_i, _prev_interp_player, _interp_player,
                    _prev_drawn_player_pose)
                _pose_of = _make_render_pose_provider(
                    session, _xform_buf, _interp_alpha)
                # The camera's player pose (the same native drawn pose
                # the compose uses); kept as "a drawn pose exists" for
                # the next frame's handover begin, and for telemetry.
                _player_interp_pose = (
                    _pose_of(player) if player is not None else None)
                _prev_interp_player = _interp_player
                _prev_drawn_player_pose = _player_interp_pose
                # Same game clock the decal system ages on
                # (engine.appc.damage_decals). Read once per frame.
                _sync_instance_transforms(
                    r, session, player, _xform_buf, _interp_alpha,
                    App.g_kUtopiaModule.GetGameTime(), BC_MODEL_SCALE,
                    player_control=player_control,
                    player_is_interpolated=_interp_player,
                    python_iids=_spv_python)
    else:
        # Frozen frame (pause, DevTools): no sim ran, so nothing
        # changed the view; reconcile as every frame always has, still
        # ahead of the SPV / bridge-player / cloak visibility writers.
        with frame_profiler.scope("sim.reconcile"):
            _reconcile_scene(
                session, controller.renderer, nif_cache=controller,
                on_player_change=_on_player_change, verbose=verbose)
            player = session.player if session is not None else None
            # No sync ran, so the warp hide is not re-decided: re-record it.
            for _wiid in (session.warp_hidden_iids
                          if session is not None else ()):
                hull_visibility.hide(_wiid, "warp")
            # Same catch-up as the live branch above -- a frozen frame
            # (e.g. the pause menu opened the same tick RecreatePlayer
            # ran) must not leave the cameras on an unknown radius.
            _reconcile_camera_radius(director, player)
    # --- frame sim: end ---

    ctx.accumulator = _accumulator
    ctx.previous_real_time = _previous_real_time
    ctx.bridge_left_pick_active = _bridge_left_pick_active
    ctx.z_held_prev = z_held_prev
    ctx.v_held_prev = v_held_prev
    ctx.prev_interp_player = _prev_interp_player
    ctx.prev_player_set = _prev_player_set
    ctx.prev_view_set = _prev_view_set
    ctx.prev_drawn_player_pose = _prev_drawn_player_pose
    ctx.interp_player = _interp_player
    return FrameSimResult(
        now=_now,
        wall_dt=_wall_dt,
        frame_dt=_frame_dt,
        player_dt=_player_dt,
        frame_game_dt=_frame_game_dt,
        interp_alpha=_interp_alpha,
        sim_ticks=_sim_ticks_this_frame,
        ships_this_tick=_ships_this_tick,
        pose_of=_pose_of,
        player_interp_pose=_player_interp_pose,
        session=session,
        player=player,
    )


def run(mission_name: Optional[str] = None,
        max_ticks: Optional[int] = None) -> int:
    """Boot the renderer, init the named mission, run until the window closes
    or max_ticks is reached. Returns 0 on clean exit.

    Mission resolution: an explicit ``mission_name`` argument loads that single
    mission (byte-for-byte the existing path); with no mission name the host
    boots the REAL SDK QuickBattle entry cascade to an auto-started player-only
    battle. ``SHIP_GATE_MISSION`` is still available to callers that pass it.

    Debug knobs (env vars):
      OPEN_STBC_HOST_HEADLESS=1     — hide the window (used by tests).
      OPEN_STBC_HOST_VERBOSE=1      — print loaded ships, player position,
                                      camera state on the first tick.
      OPEN_STBC_HOST_FIXED_CAMERA=1 — ignore third-person follow; use a
                                      fixed camera at (0, 0, 150) looking
                                      at the world origin.
    """
    import os as _os
    verbose = _os.environ.get("OPEN_STBC_HOST_VERBOSE") == "1"
    fixed_camera = _os.environ.get("OPEN_STBC_HOST_FIXED_CAMERA") == "1"
    # No mission name => boot the REAL SDK QuickBattle entry cascade (auto-start
    # player-only battle). A caller that passes an explicit mission_name (the
    # test harness, dev mission picker, every existing mission) keeps the
    # single-mission path byte-for-byte. SHIP_GATE_MISSION stays available for
    # callers that want it explicitly.
    # DAUNTLESS_MISSION picks the boot mission when the caller passed none.
    # dauntless.exe's main() calls run() with no arguments, so without this
    # there is no way to launch the binary into anything but QuickBattle --
    # and QuickBattle boots with an empty enemy list, which is how a whole
    # round of profiling captures came to measure an idle game. Pairs with
    # DAUNTLESS_PROFILE_FRAMES for an unattended capture of a chosen scene.
    # An explicit mission_name argument still wins.
    if mission_name is None:
        _env_mission = _os.environ.get('DAUNTLESS_MISSION', '').strip()
        if _env_mission:
            mission_name = _env_mission

    boot_quickbattle = mission_name is None

    # Build identity first: whatever happens after this, the log says which
    # build produced it. A bug report against an unidentifiable zip is one
    # nobody can act on, and main moves fast enough that "last week's build"
    # names nothing. Stderr, not stdout -- a packaged build merges the console
    # mirror onto stderr, and anything parsing stdout must not see this
    # (per-user-dirs spec section 9).
    try:
        from engine.version import banner as _build_banner
        sys.stderr.write(_build_banner() + "\n")
        sys.stderr.flush()
    except Exception:
        pass   # a diagnostic line must never cost a launch

    _init_w, _init_h = _initial_window_size(_os.environ)
    r.init(_init_w, _init_h, "BC Dauntless")
    # Verify the native module exposes every binding the renderer façade calls.
    # Catches a stale/incomplete .so at boot (a recurring hazard — host_bindings
    # compiles into both this module and build/dauntless) instead of as a
    # silently-dead feature mid-mission. strict under --developer: a developer
    # wants to be stopped cold; production logs loudly and keeps running.
    r.validate_bindings(strict=dev_mode.is_enabled())
    # Same check for the non-render façade (engine.host_io): host_bindings.cc
    # compiles into both build/dauntless and the _dauntless_host module, so a
    # forgotten `cmake --build` can leave the window/input/VFX/damage surface
    # stale exactly as it can the renderer surface. Validate both façades at the
    # same boot point so a missing REQUIRED host_io binding fails loudly here
    # (strict under --developer; ERROR-logged in production) rather than as a
    # silently-dead feature mid-mission. verify_keys() likewise catches the host
    # `keys` submodule diverging from engine.input_map's table.
    host_io.validate_bindings(strict=dev_mode.is_enabled())
    host_io.verify_keys()
    # Initialise the CEF UI overlay. Resolves index.html relative
    # to the project root (two parents up from this file). _CEF_VIEW_W/H
    # are reused by the pause-menu mouse-forwarding path to scale
    # framebuffer-pixel cursor coords back into the OSR view's logical
    # pixel space on Retina.
    _CEF_VIEW_W, _CEF_VIEW_H = _init_w, _init_h
    _cef_html = _project_root_for_cef() / "native" / "assets" / "ui-cef" / "index.html"
    # Detect the framebuffer's device-pixel ratio so CEF renders at
    # high-DPI density on Retina. Without this, the composite pass
    # bilinear-upscales a 1280x720 bitmap to the 2560x1440 framebuffer
    # and text reads as soft/blurry.
    _cef_dsf = 1.0
    try:
        _fb_w, _fb_h = host_io.framebuffer_size()
        _win_w, _win_h = host_io.window_size()
        if _win_w > 0:
            _cef_dsf = float(_fb_w) / float(_win_w)
    except Exception as _e:
        dev_mode.log_swallowed("CEF device-pixel-ratio probe", _e)
    _cef_ready = r.cef_initialize(_CEF_VIEW_W, _CEF_VIEW_H, str(_cef_html),
                                  device_scale_factor=_cef_dsf)
    if not _cef_ready:
        # Non-fatal in builds where CEF is disabled (the stub returns False).
        # If CEF is enabled and initialize failed, the binary will print the
        # framework-load error to stderr — surface it but keep running so the
        # 3D scene still renders (once the game root below is resolved some
        # other way; see _resolve_paths_or_report's cef_ready gate for the
        # case where it is not).
        import sys as _sys
        print("[host_loop] cef_initialize returned False — overlay disabled",
              file=_sys.stderr)

    # Resolve where BC content lives. This runs AFTER cef_initialize so the
    # first-run screen has a live browser to draw into when the game root
    # is not configured (or its stock scripts fail the boot check) -- and
    # still BEFORE the SDK setup call below, because the stock-script
    # meta-path finder asks paths.stock_scripts(). _cef_ready is threaded
    # through so a build/init with no live browser falls straight to the
    # describe_failure() diagnostic instead of pumping a screen that can
    # never receive a click.
    #
    # Verified safe to boot this far unresolved: CEF's page is project
    # content, not BC content, and window/pipeline init reads no game
    # assets.
    _resolution = _resolve_paths_or_report(_CEF_VIEW_W, _CEF_VIEW_H,
                                           cef_ready=_cef_ready)
    if _resolution is None:
        # CEF and the GL window are both live at this point (cef_initialize
        # and r.init() above), and cef_shutdown()'s own contract is to run
        # before the GL context dies -- so both must come down explicitly
        # on this early exit, not left dangling. The try/finally a few
        # lines down that tears these down for every OTHER exit path does
        # not cover this one: it wraps the SDK/controller/game-loop setup
        # that starts only once resolution has already succeeded.
        r.cef_shutdown()
        r.shutdown()
        return 1

    # The renderer joins its own relative asset paths onto this. Set right
    # after resolution -- set_game_root is in _REQUIRED_BINDINGS, and
    # validate_bindings() (run above, at window init) exists precisely to
    # turn a stale/incomplete .so into a clear diagnostic instead of a bare
    # AttributeError here -- and before any pass constructs: their texture
    # constants are relative now.
    r.set_game_root(str(_paths.game_root()))
    # Project-authored renderer assets (native/assets/): the collision-scuff
    # normal map resolves against this, not the BC install. Bare, like the
    # two pushes around it.
    r.set_project_asset_root(str(_paths.project_asset_root()))
    # Hull structure-part segmentations (.sps) cache through the per-user
    # data dirs. The data dir is fixed for the process (the first-run picker
    # re-roots game/sdk, never the cache), so one push at boot is enough;
    # resolved here, at the push, never captured at import.
    r.structure_parts_set_cache_root(str(_paths.structure_parts_cache_root()))
    # The 12.6 MB scuff normal map resolves against that root; load it now,
    # not in the frame of the session's first collision scuff (~0.6 s in
    # Debug, perf-register P-11).
    r.prewarm_scuff_normal_texture()
    # Pushed alongside set_game_root, not before -- the C++ side resolves a
    # relative asset path onto the game root, so its override map must land
    # no earlier than the root itself. mods.current() is whatever
    # _resolve_paths_or_report installed above (or the empty index its own
    # failure-isolation guard leaves in place).
    from engine import mods as _mods
    r.set_asset_overrides(
        _mods.renderer_overrides_with_replacements(_mods.current()))

    # setup_sdk() makes the native combat mirror live (Stage 7a), so a stale
    # build or a failed self-check raises HERE, ahead of the try/finally
    # below that tears down every later exit. Like the unresolved-paths exit
    # above, CEF and the GL window come down explicitly (no audio yet: its
    # backend starts just below), then the same error propagates unchanged.
    try:
        _setup_sdk()
    except BaseException:
        r.cef_shutdown()
        r.shutdown()
        raise

    # The audio backend must be live BEFORE Foundation plugins run: an
    # Autoload SoundDef goes TGSoundManager.LoadSound -> _audio.load_sound,
    # and the binding returns False (nothing registered, no exception) until
    # _audio.init() has happened. With this call further down, every mod's
    # weapon sounds silently failed to register -- CGSovereign fired mute
    # phasers, quantums and photons. Idempotent, so the later call in
    # init_audio() is a no-op.
    init_audio_backend()

    # Foundation plugins register ships into QuickBattle's tables, so this
    # must run before any QuickBattle pane is built. The SDK finder has to
    # be installed first: Custom/Ships scripts do `import Foundation` and
    # import other SDK modules.
    from engine import foundation as _foundation
    _fnd_report = _foundation.load_plugins()
    _fnd_text = _foundation.describe(_fnd_report)
    if _fnd_text:
        print(_fnd_text, file=sys.stderr)

    # Ship metadata catalog (engine/ship_catalog): built here, after every
    # Foundation plugin has run, so the report names mod ships that still
    # lack metadata. Report only -- nothing is gated until sub-project 3.
    from engine import ship_catalog as _ship_catalog
    _cat_text = _ship_catalog.describe()
    if _cat_text:
        print(_cat_text, file=sys.stderr)

    # Pre-boot Mods screen (sub-project 3): gate mode when mod ships lack
    # metadata, home mode under --mods. Needs a live CEF page; without one
    # the boot line above has already named the incomplete ships and boot
    # proceeds. Quit here must tear CEF and the window down explicitly, like
    # the unresolved-paths exit above -- the try/finally that covers every
    # other exit has not started yet.
    if _cef_ready:
        from engine.ui import mods_screen as _mods_screen
        if _mods_screen.run_mods_screen(
                lambda p: _run_preboot_panel(p, _CEF_VIEW_W, _CEF_VIEW_H)) == "quit":
            r.cef_shutdown()
            r.shutdown()
            return 0

    # Activision's required notice (SDK licence, "New Game Materials"):
    # after the first-run and Mods screens, so it shows on every launch. It
    # fades in here and HOLDS while the SDK and the mission load behind it;
    # _finish_boot_notice fades it out just before run() takes over the CEF
    # handlers, so the bridge follows the fade-out instead of a black hang.
    # _notice_ended_at times the gap from its fade-out to the first game
    # frame (logged once, below r.frame()).
    _boot_notice = None
    _notice_ended_at = None
    if _boot_notice_wanted(_os.environ, max_ticks, _cef_ready):
        _boot_notice = _begin_boot_notice(_CEF_VIEW_W, _CEF_VIEW_H)
        if r.should_close():
            r.cef_shutdown()
            r.shutdown()
            return 0
        if _boot_notice is not None:
            _set_boot_audio_muted(True)

    _prewarm_sdk_modules()

    import App
    from engine.core.loop import GameLoop
    # Hoisted out of the per-tick loop body — imported once per run()
    # rather than every frame. Both are only used inside the loop below.
    from engine.appc import collisions
    from engine.appc import camera_shake

    # Collect + freeze the heap after each mission load (engine/core/
    # gc_freeze.py). Never under pytest: the suite must not run frozen.
    # Armed here, right before the try whose finally disarms, so no early
    # return above leaves the gc.callbacks hook installed.
    if "pytest" not in sys.modules:
        gc_freeze.arm()

    try:
        # Controller owns the renderer, the nif-handle cache, and the
        # current mission session. _MissionLoader.load() runs the
        # mission init + scene build; HostController.swap_mission()
        # queues a deferred swap that drains at the next tick.
        controller = HostController()
        controller.renderer = r
        controller.loader = _MissionLoader(controller, verbose=verbose)
        # Warp-in Ruling 2: the loader's radius seed (the one Quick Battle
        # placement uses) also sizes warp-in slides and flashes, for every
        # mission -- ships report GetRadius() == 0 until realised. Cleared on
        # teardown beside spawn.set_radius_fn(None).
        from engine.appc import warp_state as _warp_state
        _warp_state.set_radius_seeder(controller.loader._seed_quickbattle_ship_radius)
        # Articulated part poses reach the render instance (and the mesh
        # trace) when they change on the sim side, not per frame (phase 3a).
        # Reads the session at call time, so a mission swap needs no reset.
        from engine.appc import pose_sink as _pose_sink
        _pose_sink.set(lambda ship: _push_articulation(controller.session, ship))

        # Warp spine render hooks (Stage 1 hard cut): the warp sequence loads
        # the destination set then calls realize; on arrival it tears down the
        # source set's render instances (the set itself stands). Bound here to
        # the live session+renderer. Unset hooks make those steps headless
        # no-ops, so this wiring is what gives the spine a renderer.
        from engine.appc import warp as _warp
        def _warp_realize(pSet):
            if controller.session is not None:
                realize_set_objects(controller.session, pSet, controller.renderer)
        def _warp_teardown(pSet):
            if controller.session is not None:
                teardown_set_objects(controller.session, pSet, controller.renderer)
        # The destination preload the tunnel waits on (engine/warp_preload):
        # begun at the player's burst, stepped once per frame below.
        _warp.configure_warp_hooks(
            realize=_warp_realize, teardown=_warp_teardown,
            current_player=lambda: (controller.session.player
                                    if controller.session is not None else None),
            **_warp_preload_hooks(controller, r))

        # Warp-VFX flythrough (Stage 2): when the "Warp Flythrough" toggle is on
        # AND the procedural sky is on, WarpSequence_Create builds a timed
        # transit whose length scales with the galaxy-map distance between the
        # source and destination systems. The host supplies: the live-enabled
        # predicate, the start/stop manager hooks (ticked per frame above), and a
        # vantage resolver that maps EITHER a live source SetClass OR a
        # destination module string to a galaxy (x, y, z).
        from engine import warp_vfx as _wv
        from engine.appc import sky_projection as _sp
        from engine.appc import sector_model as _sm
        from engine.appc import warp as _wp

        def _flythrough_enabled():
            # The set-to-set warp cinematic is part of the game, not a setting.
            # With the procedural sky off the transit holds the authored starbox
            # static (_warp_transit_backdrops) rather than being skipped.
            # The predicate itself stays as warp.py's injection seam: contexts
            # that never call configure_warp_vfx (the headless harness, most
            # tests) leave _vfx_enabled None and keep the instant swap.
            return True

        def _vantage_of(key):
            # key is a live SetClass (the source) or a module string (the
            # destination). The destination set is NOT loaded yet at
            # sequence-build time, so for a module string we resolve the system
            # position straight from sector_model by its system id (module ->
            # set name -> system_id_for_set -> system["position"]) — the same
            # id path the Set Course catalog uses, no live set required.
            try:
                model = _sp.load_sector_model()
                if hasattr(key, "GetName"):
                    v = _sp.vantage_for_set(key, model)
                else:
                    set_name = _wp._set_name_from_module(key)
                    if not set_name:
                        return None
                    sysid = _sm.system_id_for_set(set_name)
                    v = None
                    for s in model.get("systems", []):
                        if s.get("id") == sysid:
                            v = s.get("position")
                            break
                return None if v is None else (v[0], v[1], v[2])
            except Exception:
                return None

        def _vfx_start(heading, t_align, t_transit, vantage=None,
                       dst_vantage=None, t_hold=0.0):
            # WarpSequence (Task 3) computes the heading + explicit align/transit
            # times; start the per-frame manager at the current game time. The
            # vantage (source system's galaxy position) anchors the procedural
            # sky; dst_vantage (destination's) lets it fly src->dst and arrive,
            # so the destination nebula envelops on exit instead of streaming past.
            # t_hold: seconds the ship waits ALIGNED after the turn so its
            # articulated parts reach their warp pose before the pre-burst
            # boost starts.
            _wv.get().start(heading, t_align, t_transit,
                            App.g_kUtopiaModule.GetGameTime(), vantage,
                            dst_vantage, t_hold=t_hold)

        _wp.configure_warp_vfx(
            start=_vfx_start, stop=_wv.get().stop,
            enabled=_flythrough_enabled, vantage_of=_vantage_of)

        # Starbase warp gate (Task 4): segment-vs-mesh test against the
        # starbase's loaded NIF via host_io.ray_trace_mesh. Returns True if the
        # segment from->to hits the starbase mesh (occluded). Any missing piece
        # (no bindings / no session / no instance) => False, so the
        # warp_gates._near_starbase check degrades to "don't block".
        from engine.appc import warp_gates as _wg

        def _starbase_ray_collide(starbase, from_pt, to_pt):
            if controller.session is None:
                return False
            iid = controller.session.ship_instances.get(starbase)
            if iid is None:
                return False
            import math
            dx = to_pt[0] - from_pt[0]
            dy = to_pt[1] - from_pt[1]
            dz = to_pt[2] - from_pt[2]
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            if dist <= 1e-6:
                return False
            # from/to are in the starbase's own set coordinates; the trace
            # speaks the renderer's view coordinates.
            _off = _frames.view_offset(_frames.containing_set(starbase))
            if _off is not None:
                from_pt = (from_pt[0] + _off[0], from_pt[1] + _off[1],
                           from_pt[2] + _off[2])
            try:
                hit = host_io.ray_trace_mesh(iid, from_pt, (dx, dy, dz), dist)
            except Exception:
                return False
            return hit is not None

        _wg.configure_gate_hooks(ray_collide=_starbase_ray_collide)

        # CEF Set Course popup: selecting a warp point SETS THE COURSE. Module
        # scope (see record_course_selection) so it is reachable from a test;
        # it captured nothing from here.
        on_course_set = record_course_selection

        # Helm "Warp" button click -> send ET_WARP_BUTTON_PRESSED (spec §1,
        # engine/appc/warp_button.py). Mission handlers registered on the
        # button run newest-first; the engine step at the bottom of the chain
        # replaces SDK WarpPressed and calls warp_button.engage.
        from engine.appc import warp_button
        on_warp_engage = warp_button.press

        # Register the bridge cutscene controller BEFORE the initial mission
        # load so that TGAnimActions created during Initialize()/Briefing()
        # find a live controller and defer correctly (not instant-complete).
        # The controller stays registered for the lifetime of run(); mission
        # swaps reuse it without re-registering.
        from engine.bridge_cutscene import (
            BridgeCutsceneController, set_controller,
        )
        cutscene = BridgeCutsceneController(asset_resolver=_game_asset_path)
        set_controller(cutscene)

        from engine.bridge_character_anim import (
            BridgeCharacterAnimController, set_controller as set_char_anim,
        )
        from engine.bridge_node_anim import BridgeNodeAnimController
        from engine.bridge_idle_gestures import IdleGestureScheduler
        import random as _random
        char_anim = BridgeCharacterAnimController(asset_resolver=_game_asset_path)
        set_char_anim(char_anim)

        from engine.bridge_character_walk import (
            BridgeCharacterWalkController, set_controller as set_walk_ctrl,
        )
        walk_ctrl = BridgeCharacterWalkController(
            realize_fn=lambda ch: _realize_character_instance(
                controller, r, ch, "bridge", True, start_hidden=False),
            asset_resolver=_game_asset_path)
        set_walk_ctrl(walk_ctrl)

        from engine.bridge_camera_watch import (
            BridgeCameraWatchController, set_controller as set_watch_ctrl,
        )
        watch_ctrl = BridgeCameraWatchController()
        set_watch_ctrl(watch_ctrl)
        node_anim = BridgeNodeAnimController(
            bridge_iid_getter=lambda: controller.bridge_instance,
            asset_resolver=_game_asset_path,
        )
        char_anim.set_node_controller(node_anim)
        idle_gestures = IdleGestureScheduler(_random.Random(0xB1D6E))

        # Lip-sync: drives officer mouth visemes from .LIP timing via crew-speech
        # (engine/lip_sync_runtime.py). Resolves the speaking officer by name
        # against the live characters; idle blinks the rest. Uses
        # _live_speech_characters so BOTH player-bridge officers AND comm-set
        # characters (e.g. a hailing Soams on the viewscreen) get driven —
        # otherwise a comm speaker gets subtitles + audio but a frozen mouth.
        from engine.lip_sync_runtime import LipSyncRuntime
        lip_runtime = LipSyncRuntime(
            r, lambda: _live_speech_characters(controller))

        from engine.bridge_hit_reactions import HitReactionHandler
        import App as _App
        # Wire the walk-off lift door's real timing (Task 3, SP: lift door
        # ownership): headless test/harness runs never reach here, so
        # GetAnimationLength stays a safe 0.0 there.
        _App.g_kAnimationManager.set_duration_provider(
            lambda rel_path: _clip_duration(r, rel_path))
        def _get_player():
            g = Game_GetCurrentGame()
            return g.GetPlayer() if g is not None else None
        _hit_reactions = HitReactionHandler(
            char_anim,
            get_player=_get_player,
            get_characters=_live_bridge_characters,
            anim_mgr=_App.g_kAnimationManager,
        )
        _hit_wrapper = _App.TGPythonInstanceWrapper()
        _hit_wrapper.SetPyWrapper(_hit_reactions)
        controller._hit_reaction_wrapper = _hit_wrapper   # keep alive past run() scope

        # Bridge interior is created by the SDK path (LoadBridge.Load ->
        # Bridge.<name>.CreateBridgeModel) during the mission load below, then
        # realized into a render instance by _realize_bridge in
        # _after_mission_loaded. No eager pre-game load — the SDK is the single
        # source of the bridge mesh.

        # The audio backend is already up (brought up before Foundation
        # plugins loaded, above) and it must stay up through the mission
        # load: StartMission runs the real SDK LoadBridge.Load ->
        # LoadSounds(), which loads bridge SFX into the live backend.
        # Listener installs stay in init_audio() below (relocating them
        # would change spawn-event capture).
        # Before load_quickbattle: its RecreatePlayer hook reads
        # controller.bridge_pins.
        from engine import bridge_selection as _bs
        controller.bridge_pins = _bs.load_bridge_pins()
        init_audio_backend()
        # DAUNTLESS_DEV_RENDER_OFF=a,b: perf A/B runs with features switched
        # off (engine/dev_render_off.py). Applied here because the planet
        # flags are read when the boot mission realises its planets, and again
        # after the saved settings below. A bad name stops the boot: a typo
        # must not pass for an A/B of the unchanged scene.
        from engine import dev_render_off as _dev_render_off
        _render_off = _dev_render_off.from_env(_os.environ,
                                               developer=dev_mode.is_enabled())
        if _render_off:
            _dev_render_off.apply(_render_off, r)
            print("[dev-render-off] off: %s" % ", ".join(_render_off),
                  flush=True)
        if boot_quickbattle:
            # Real SDK QuickBattle entry cascade: builds the QuickBattleRegion
            # set, GalaxyBridge, and initial player, injects the player-only
            # defaults. We deliberately do NOT call start_quickbattle() here —
            # auto-posting ET_START_SIMULATION at boot fires
            # DisableSimulationMenus (greying the SDK config button) and drops
            # straight into the fight. Instead boot lands on the Quick Battle
            # Setup panel (opened just below, after the panel is constructed);
            # the player's Start there reconciles the start in a later task.
            # start_quickbattle() itself is kept for that reconciliation.
            controller.session = controller.loader.load_quickbattle()
        else:
            controller.session = controller.loader.load(mission_name)
        # The far tier's catalogue push (every near rock's LOD models) is a
        # once-per-session cost the first frame used to pay: do it now, while
        # the boot notice covers the load.
        _far_tier.prewarm(r)
        # The SDK's CreateAndPopulateBridgeSet plays AmbBridge at load
        # (LoadBridge.py:213); silence it now since the initial view is space.
        # bridge_ambient remains the sole authority on when the hum plays.
        _bridge_ambient_set(False)
        if verbose:
            ss = controller.session
            print(f"[host_loop] mission={mission_name}", flush=True)
            total = len(ss.ship_instances) + len(ss.planet_instances)
            print(f"[host_loop] {total} render instance(s) created "
                  f"({len(ss.ship_instances)} ships, "
                  f"{len(ss.planet_instances)} planets)", flush=True)

        # Per-tick player input → ship-transform integrator.
        # Central action → physical-key map, loaded from Keybindings.cfg (falls
        # back to defaults for missing/unknown entries).  _PlayerControl, the
        # camera handler, the fire/function pollers, and the Configuration →
        # Controls tab all read/edit this single instance.
        from engine.input_map import InputMap
        input_map = InputMap()
        input_map.load()
        player_control = _PlayerControl(input_map)
        from engine.cameras import _CameraDirector
        director       = _CameraDirector()
        z_held_prev = False
        v_held_prev = False
        if controller.session is not None and controller.session.player is not None:
            _r = controller.session.player.GetRadius()
            director.chase.set_ship_radius(_r)
            director.tracking.set_ship_radius(_r)
        view_mode      = _ViewModeController()
        pause          = _PauseMenuController()
        from engine.ui.target_list_view import (
            TargetListView, reconcile_subsystem_lock)
        from engine.ui.sensors_panel import SensorsPanel
        target_list_view = TargetListView()
        sensors_panel = SensorsPanel()

        # Wire (and re-wire on mission swap) the target-menu singleton
        # to the player's spatial set. controller.post_load_hook fires
        # after every successful loader.load() — both the initial load
        # and any pending_swap drain — so this hook keeps the target
        # list pointed at the current mission's ship roster.
        def _after_mission_loaded():
            # The mission's own StartMission calls the real SDK
            # LoadBridge.Load(name) during loader.load(), creating the "bridge"
            # SetClass + crew via the SDK path against loud stubs. Realize the
            # bridge objects below, then print the loud stub summary so any
            # still-unimplemented SDK surface is visible.
            # Step 5a: take the captain's-chair eye + zoom params from the SDK
            # maincamera (config-driven; replaces the hardcoded offsets table).
            import App as _App
            # Bridge sounds, camera eye/zoom harvest, and the bridge set's
            # render instances; re-run per tick on a config change by
            # _reconcile_bridge_config.
            _realize_bridge(controller, r)
            # Comm/remote sets with geometry or characters.
            _realize_comm_sets(controller, r)
            _ensure_target_menu()
            # SDK LoadBridge.ConfigureForShip equivalent: attach each bridge
            # officer's menu-acknowledgement handlers (per-character guarded —
            # one station's unimplemented Appc surface must not silence the
            # rest). Must run per load: reset_sdk_globals recreates the TCW,
            # bridge and menus, dropping every prior registration. The whole
            # block lives in engine/bridge_officers so the host-level tests
            # exercise the exact code the live boot runs.
            from engine.bridge_officers import wire_after_mission_load
            wire_after_mission_load()
            # Run the SDK tactical-control-window layout so the officer-menu
            # window resolves an absolute rect (GetScreenOffset). Must run per
            # load: reset_sdk_globals recreates the TCW + panes each swap, and
            # the dev-picker path builds the menus here (no LoadBridge.Load).
            resolve_officer_menu_layout()
            # Re-register the hit-reaction broadcast handler after every
            # reset_sdk_globals() call (swap or initial load). The handler
            # object (_hit_reactions) is swap-safe — it re-fetches player and
            # characters per event via lambdas. Only the registration entry in
            # g_kEventManager's broadcast handlers are wiped by reset_sdk_globals,
            # so we re-add it here via the persistent wrapper.
            _App.g_kEventManager.AddBroadcastPythonMethodHandler(
                _App.ET_WEAPON_HIT, _hit_wrapper, "on_weapon_hit", None)
        controller.post_load_hook = _after_mission_loaded

        bridge_camera  = _BridgeCamera()
        _last_engaged_char = [None]   # last officer we zoomed to (for disengage)

        # Bridge PBR runtime (engine.bridge_editor.runtime, spec
        # 2026-10-09-bridge-pbr §7, §9): pushes the per-bridge lighting
        # document's material overrides and spot lights to the renderer on
        # every bridge load (realize_set calls attach/detach on it as
        # controller.bridge_instance is set/cleared), and re-pushes spots on
        # an alert change below. Must exist before _after_mission_loaded()
        # runs, since that can realize a bridge on the very first call.
        from engine.bridge_editor.runtime import BridgeRuntime

        def _bridge_alert_level_of(_player):
            # The bridge STATE (spec 2026-10-08-bridge-emitters §13.1): offline
            # while the power plant is down, special via the hook, else the
            # alert level. Guarded inside bridge_state_of.
            return _bridge_lighting.bridge_state_of(_player)

        def _bridge_runtime_alert_level():
            # Zero-arg form for BridgeRuntime itself (attach() can fire from
            # realize_set during mission load, outside the per-frame block
            # below where `player` is already in scope).
            sess = controller.session
            return _bridge_alert_level_of(sess.player if sess is not None else None)

        controller.bridge_runtime = BridgeRuntime(
            eye=lambda: _BRIDGE_CAMERA_EYE, alert=_bridge_runtime_alert_level)
        _bridge_probe_alert_last = [None]   # mutable box: last frame's level
        _bridge_texture_offset = [0.0]      # editor preview time (_bridge_texture_time)

        _after_mission_loaded()
        try:
            import _dauntless_host as _h
        except ImportError:
            _h = None  # bindings module not built; skip input handling.

        # Dev-only mission picker construction. Done BEFORE
        # default_pause_menu(...) so register_dev_pause_menu_entry
        # adds the "Load Mission…" row before the menu is built.
        # PanelRegistry registration happens further down, after
        # PanelRegistry itself exists.
        # See docs/superpowers/specs/2026-06-02-dev-mission-loader-design.md.
        mission_picker = _NULL_PICKER  # noop until we know dev mode is on
        developer_options_panel = _NULL_PICKER  # noop until dev mode confirmed
        ship_property_viewer = _NULL_PICKER  # noop until dev mode confirmed
        # Top-right FPS/resolution overlay (Developer Options -> Diagnostics).
        # None outside --developer, so production never builds or ticks it.
        perf_monitor_panel = None
        if dev_mode.is_enabled():
            # Default stub-observability telemetry ON under --developer so every
            # dev session passively accumulates coverage into stub_hits.jsonl
            # (DAUNTLESS_STUB_TELEMETRY=0 force-disables). See
            # docs/superpowers/specs/2026-07-10-stub-telemetry-accumulation-design.md.
            dev_mode.enable_stub_telemetry()

            # System-scale nebula look-dial tuning keys (Task 7 of
            # docs/superpowers/specs/2026-09-29-system-nebula-render-design.md).
            # Registered once at boot, not per-frame: the dials persist
            # across the session rather than resetting every tick like
            # dev_keybindings.register_for_frame's re-bound handlers.
            if _h is not None:
                dev_nebula_dials.register(_h)
                from engine.rocks import minor_dials as _minor_dials
                _minor_dials.register()
                from engine.rocks import far_dials as _far_dials
                _far_dials.register()
                from engine.appc import sensor_dials as _sensor_dials
                _sensor_dials.register()
                from engine.wings import dials as _wing_dials
                _wing_dials.register()
                from engine.appc import running_light_dials as _rl_dials
                _rl_dials.register()
                from engine.appc import warp_in_dials as _warp_in_dials
                _warp_in_dials.register()
                from engine.appc import plating_dials as _plating_dials
                _plating_dials.register()
                from engine import bridge_ao_dials as _bridge_ao_dials
                _bridge_ao_dials.register(
                    lambda d: r.set_bridge_ao_tuning(**d))
                from engine.planets import atmosphere_dials as _atmo_dials
                _atmo_dials.set_target_fn(
                    lambda: _nearest_live_planet(controller.session)
                    if controller.session is not None else None)
                _atmo_dials.set_push_fn(
                    lambda iid, a: r.set_instance_atmosphere(iid, a))
                _atmo_dials.register()
                from engine.planets import surface as _surface_catalogue
                from engine.planets import surface_dials as _surface_dials
                _surface_dials.set_target_fn(
                    lambda: _nearest_live_surface_planet(controller.session)
                    if controller.session is not None else None)
                _surface_dials.set_push_fn(
                    lambda iid, s: r.set_instance_surface(
                        iid, _surface_catalogue.to_binding(s)))
                _surface_dials.set_target_type_fn(r.planet_detail_target_type)
                _surface_dials.set_type_params_fns(
                    r.get_surface_type_params, r.set_surface_type_params)
                _surface_dials.set_budget_fn(r.set_planet_detail_budget)
                _surface_dials.register()
            _picker_registry_cache: list = [None]
            def _get_mission_registry():
                if _picker_registry_cache[0] is None:
                    reg = _missions.discover()
                    # Dev-only synthetic family: in-repo preview missions that
                    # aren't stock scripts. The single "." episode is collapsed
                    # by the picker so the mission rows sit directly under
                    # "Developer".
                    reg.families.append(_developer_family_entry())
                    _picker_registry_cache[0] = reg
                return _picker_registry_cache[0]

            def _on_pick_mission(module_name: str) -> None:
                controller.swap_mission(module_name)
                pause.close()

            mission_picker = MissionPicker(
                registry_getter=_get_mission_registry,
                on_pick=_on_pick_mission,
            )
            dev_mode.register_dev_pause_menu_entry(
                "Load Mission…", mission_picker.open,
            )

            from engine.ui.developer_options_panel import DeveloperOptionsPanel
            developer_options_panel = DeveloperOptionsPanel()
            dev_mode.register_dev_pause_menu_entry(
                "Developer Options…", developer_options_panel.open,
            )
            from engine.ui.perf_monitor_panel import PerfMonitorPanel
            perf_monitor_panel = PerfMonitorPanel()

            # Ship Property Viewer — dev-only orbiting hologram inspector.
            # ship_getter returns the live player ship (same object the
            # render block maps to a render InstanceId via
            # session.ship_instances), or None between missions.
            from engine.ui.ship_property_viewer_panel import (
                ShipPropertyViewerPanel,
            )
            def _spv_player():
                sess = controller.session
                return sess.player if sess is not None else None
            def _spv_player_iid():
                # Model Parts pane: the player's renderer InstanceId, for
                # host_io.model_nodes(iid). None between missions/headless.
                sess = controller.session
                if sess is None or sess.player is None:
                    return None
                return sess.ship_instances.get(sess.player)
            ship_property_viewer = ShipPropertyViewerPanel(
                ship_getter=_spv_player,
                on_saved=lambda ship, specs: refresh_ship_emitters(
                    controller.session, ship, specs),
                on_regions_saved=lambda ship, regions: refresh_ship_glow(
                    controller.session, ship, regions),
                iid_getter=_spv_player_iid,
                # Decals pane: where the class's Masks/ lives and a Save routes.
                model_rel_getter=declared_model_rel,
                # Running lights: closing gives the SPV's live preview back
                # to the spawn lights (or none, for an unlit ship).
                on_running_lights_closed=lambda ship, iid: (
                    _restore_running_lights(r, controller.session, ship, iid)),
            )
            # The Decals pane's live override is keyed on the player's
            # instance; drop it before a swap destroys that instance.
            controller.pre_swap_hooks.append(ship_property_viewer.on_mission_swap)
            dev_mode.register_dev_pause_menu_entry(
                "Ship Property Viewer", ship_property_viewer.open,
            )

        # AI Inspector — dev-only live AI-tree inspector modal. Registers its
        # pause-menu row + the panel into `registry` (created below). Done via
        # a helper so the registration is unit-testable; a no-op returning
        # _NULL_PICKER in production. Menu entry must be added before
        # default_pause_menu() snapshots dev_pause_menu_entries(), so the
        # registry is constructed (empty) ahead of the pause menu and gets its
        # legacy handler wired afterwards.
        from engine.ui.panel_registry import PanelRegistry
        registry = PanelRegistry()
        ai_inspector = _register_ai_inspector(registry)
        bridge_emitters = _register_bridge_emitters(registry, bridge_camera,
                                                    controller, view_mode,
                                                    controller.bridge_runtime,
                                                    alert_provider=_bridge_runtime_alert_level)

        # Keyboard capture for CEF text fields: while one has focus the native
        # KeyGate makes every key read up. Registered as panel "kbd" so the
        # page's kbd/focus / kbd/blur events route here. Spec:
        # docs/superpowers/specs/2026-10-02-cef-text-input-keyboard-capture-design.md
        from engine.ui.text_capture import TextCaptureController
        text_capture = TextCaptureController(registry)
        registry.register(text_capture)
        # Trigger 4: a mission swap abandons any edit in progress.
        controller.pre_swap_hooks.append(text_capture.release)

        # Configuration panel — production-visible pause-menu modal.
        # Settings persist across launches via engine.settings_store: the
        # store loads, apply_all pushes every STORED value through the same
        # appliers the panel uses (an absent key is never applied, so a
        # missing settings.json leaves boot on the engine's own defaults),
        # and snapshot_for_panel builds the panel's display state. This
        # replaces reconstructing the snapshot from renderer getters —
        # several of those do not exist, so the old snapshot asserted
        # anti-aliasing and dust were on without reading anything.
        from engine.ui.configuration_panel import ConfigurationPanel
        from engine.appc import crew_speech as _crew_speech
        from engine.appc import light_emitters as _light_emitters
        from engine.appc import camera_shake as _camera_shake
        from engine import settings_store as _settings
        _store = _settings.SettingsStore()
        _store.load()
        _settings_ctx = _settings.SettingsContext(
            r=r, director=director, crew_speech=_crew_speech,
            light_emitters=_light_emitters, camera_shake=_camera_shake, App=App,
        )
        _settings.apply_all(_store, _settings_ctx)
        if _render_off:
            _dev_render_off.apply(_render_off, r)
        configuration_panel = ConfigurationPanel(
            tabs=[("graphics", "Graphics"), ("gameplay", "Gameplay"),
                  ("audio", "Audio"),
                  ("controls", "Controls"), ("bridges", "Bridges")],
            initial_settings=_settings.snapshot_for_panel(_store, _settings_ctx),
            on_change=lambda key, value: _settings.set_setting(_store, key, value),
            on_reset=lambda section: _settings.reset_and_apply_section(
                _store, _settings_ctx, section),
            set_dust=r.set_dust_enabled,
            set_fullscreen=r.set_fullscreen,
            set_rim=r.set_rim_enabled,
            # Routed through the settings row, not straight at the renderer:
            # one aa_mode index drives both set_smaa_enabled and
            # set_msaa_samples, and that fan-out lives in the SETTINGS table.
            set_aa_mode=lambda mode: _settings.apply_setting(
                _settings_ctx, "aa_mode", mode),
            set_bridge_quality=lambda q: _settings.apply_setting(
                _settings_ctx, "bridge_quality", q),
            # One level drives HDR, filmic, motion blur, the lens flare (and
            # its strength) and DOF; that fan-out lives in the SETTINGS row.
            set_camera_realism=lambda lv: _settings.apply_setting(
                _settings_ctx, "camera_realism", lv),
            max_msaa_samples=r.max_msaa_samples(),
            set_subtitles=_crew_speech.set_subtitles_enabled,
            set_disable_annoying_dialogue=_crew_speech.set_annoying_dialogue_disabled,
            set_ai_difficulty=App.Game_SetDifficulty,
            set_fov_rad=director.set_fov,
            set_shadows=r.set_shadows_enabled,
            set_procedural_sky=r.set_procedural_sky_enabled,
            set_volumetric_nebulae=r.set_volumetric_nebulae_enabled,
            set_nebula_lightning=r.set_nebula_lightning_enabled,
            set_ship_light_emitters=_light_emitters.set_enabled,
            set_camera_shake=_camera_shake.set_enabled,
            set_ambient_gradient=r.set_ambient_gradient_enabled,
            # Audio tab: through the SETTINGS rows, which hand each level to
            # engine.audio.volume (the one owner of the channel gains).
            set_audio_volume=lambda key, level: _settings.apply_setting(
                _settings_ctx, key, level),
            set_audio_3d=lambda on: _settings.apply_setting(
                _settings_ctx, "audio_3d", on),
            input_map=input_map,
            bridge_pins=controller.bridge_pins,
        )

        # Quick Battle setup screen — a Python-owned state machine over the
        # scenario (engine/quickbattle/scenario.py) and the ship catalog.
        # Production-visible (NOT dev-only); opened from the XO config button
        # via g_bDialogUp (_sync_quick_battle_panel). Constructing it registers
        # it as the spawn provider (spawn.set_provider), so Start, and XO
        # Start/Restart, which bypass the screen, all spawn the current
        # scenario through our GenerateShips hook. The panel's Start drives the
        # proven start path (start_quickbattle posts ET_START_SIMULATION to
        # g_pXO -> StartSimulation -> ...).
        from engine.ui.quick_battle_setup_panel import QuickBattleSetupPanel
        quick_battle_setup_panel = QuickBattleSetupPanel(
            on_start=lambda: controller.loader.start_quickbattle())
        controller.quick_battle_setup_panel = quick_battle_setup_panel
        if boot_quickbattle:
            # Do the screen's first-open work (hull/shield probes, icons)
            # now, while Quick Battle is still loading, instead of as a
            # stall when the player first opens it from the XO menu.
            _prewarm_quick_battle_panel(quick_battle_setup_panel)

        from engine.ui.pause_menu import default_pause_menu
        def _quit_and_manage_mods():
            # host_main re-executes us with --mods after a normal shutdown.
            try:
                host_io.request_relaunch(["--mods"])
            except Exception as _e:
                dev_mode.log_swallowed("request_relaunch", _e)
            pause.request_quit()

        pause_menu = default_pause_menu(
            on_exit=pause.request_quit,
            on_configuration=configuration_panel.open,
            on_resume=pause.close,
            on_quit_manage_mods=_quit_and_manage_mods,
        )
        # `registry` was created earlier (before the pause menu) so dev panels
        # could register their menu rows ahead of the snapshot; wire its legacy
        # handler now that pause_menu exists.
        registry._legacy = pause_menu.dispatch_event
        controller.panel_registry = registry  # expose to _drain_pending_swap
        registry.register(target_list_view)
        # Last (target, subsystem) identity seen by the per-frame
        # target-list invalidation below. A list so the loop body
        # can rebind it without a global.
        _last_target_key = [None]
        _install_weapons_due_hook(registry)
        registry.register(sensors_panel)
        from engine.appc.sdk_mirror_panel import SDKMirrorPanel
        sdk_mirror = SDKMirrorPanel()
        registry.register(sdk_mirror)
        _letterbox_anim = LetterboxAnimator()
        # The 3D star map IS Helm -> Set Course. It satisfies the same
        # on_course_set contract the old list panel did, so the warp button,
        # the crew ack and the warp spine are untouched. That panel
        # (SettingCoursePanel) was kept alongside as a fallback while the map
        # was unproven, and retired once Mark verified it live.
        from engine.ui.star_map_panel import StarMapPanel
        star_map_panel = StarMapPanel(on_course_set=on_course_set,
                                      on_warp_engage=on_warp_engage)

        def _open_star_map(course_menu=None):
            """Helm -> Set Course -> Stellar Cartography click -> open the map
            anchored on the player's current system."""
            # Same player accessor on_warp_engage uses — the player changes
            # per mission, so it must be read at click time, not at boot.
            _player = App.Game_GetCurrentPlayer()
            if _player is None and controller.session is not None:
                _player = controller.session.player
            star_map_panel.open(course_menu=course_menu,
                                set_name=_player_set_name(_player))

        def _close_star_map():
            """A course plotted in the outgoing mission may name a set the
            incoming one never loads, so the map must not survive a dev swap
            or a mission change. invalidate() forces the closed state out to
            CEF on the next render_all()."""
            star_map_panel.close()
            star_map_panel.invalidate()

        from engine.ui.crew_menu_panel import CrewMenuPanel
        # Set Course is BC's drop-down again: region rows set the course
        # through the same on_course_set the map uses, and the permanent
        # "Stellar Cartography" row at its foot opens the map.
        crew_menu_panel = CrewMenuPanel(
            on_set_course=_open_star_map,
            on_warp_engage=on_warp_engage,
            on_course_set=on_course_set)
        registry.register(crew_menu_panel)
        registry.register(star_map_panel)
        try:
            from engine.ui import crew_menu_hotkeys
            crew_menu_hotkeys.wire(
                App.TacticalControlWindow_GetTacticalControlWindow(),
                crew_menu_panel)
        except Exception as _e:
            print(f"[host_loop] WARNING: crew_menu_hotkeys.wire() failed: {_e}",
                  flush=True)
        from engine.ui.info_box_panel import InfoBoxPanel
        info_box_panel = InfoBoxPanel()
        registry.register(info_box_panel)
        registry.register(configuration_panel)
        registry.register(quick_battle_setup_panel)
        # The panel is NOT opened at boot: the player opens it from the XO
        # menu's "Quick Battle Setup" button (ET_OPEN_DIALOG -> g_bDialogUp=1),
        # which _sync_quick_battle_panel mirrors onto the panel each tick. Boot
        # leaves the player on the bridge (in flight/cursor mode as usual).
        if dev_mode.is_enabled():
            registry.register(mission_picker)
            registry.register(developer_options_panel)
            registry.register(perf_monitor_panel)
            registry.register(ship_property_viewer)

        # SDK ShipDisplay factories register against this same registry.
        # In stock BC, Bridge/TacticalMenuHandlers.py:517,714 invokes
        # App.ShipDisplay_Create twice during tactical-UI construction.
        # That path doesn't yet run in our host loop, so we construct
        # the two panels eagerly here. Each panel resolves its bound
        # ship via MissionLib.GetPlayer / player.GetTarget on every
        # render — no SetShipID is needed.
        from engine.sdk_ui.widgets.ship_display import (
            set_panel_registry,
            _reset_for_bridge_teardown,
            ShipDisplay_Create,
        )
        _reset_for_bridge_teardown()  # belt-and-braces: clear any stale state
        set_panel_registry(registry)  # inject the live registry
        ship_display_player = ShipDisplay_Create()  # ROLE_PLAYER, registers
        ship_display_target = ShipDisplay_Create()  # ROLE_TARGET, registers

        # WeaponsDisplay — player-only panel rendering the per-bank
        # phaser arc icons + indicators over a small centred silhouette
        # (SDK's Tactical/Interface/WeaponsDisplay.py reproduction).
        # Its header doubles as BC's speed readout, replacing the
        # standalone SpeedDisplay panel — the original game used the
        # WeaponsDisplay title for the "Speed {imp} : {vel} kph"
        # text (see BridgeHandlers.HelmUpdateToolTip in the SDK).
        from engine.ui.weapons_display_panel import WeaponsDisplayPanel
        weapons_display = WeaponsDisplayPanel(player_control=player_control)
        registry.register(weapons_display)

        # Tactical Orders/Tactics/Maneuvers command panes — projects Felix's
        # bridge menu (Bridge.TacticalMenuHandlers.CreateOrdersStatusDisplay:
        # g_pOrdersStatusUI/g_pTacticsStatusUIMenu/g_pManeuversStatusUIMenu)
        # to CEF. Visibility is a DIFFERENT gate than _tac_visible above —
        # shown whenever the Tactical crew menu is open, in EITHER view (see
        # the per-tick block below), not just bridge-tactical.
        from engine.ui.tactical_orders_panel import TacticalOrdersPanel
        tactical_orders_panel = TacticalOrdersPanel()
        registry.register(tactical_orders_panel)

        # Crew tooltip box — BC's native per-officer status box
        # (Bridge.BridgeMenus.CreateCharacterTooltipBox). Display-only; it
        # just reflects CharacterClass_GetCurrentToolTipOwner, which the
        # SP4 owner-selection tick (below, in the bridge-view frame block)
        # sets each frame.
        from engine.ui.character_tooltip_panel import CharacterTooltipPanel
        character_tooltip_panel = CharacterTooltipPanel()
        registry.register(character_tooltip_panel)

        # Engineering power-grid panel — live power state: sliders, Power Used
        # bar, column gauges, and tractor/cloak siphon lines.  Always registered
        # (production panel, not dev-only); the panel emits {"visible":False}
        # when there is no player or when the Engineering crew menu is not open.
        from engine.ui.engineering_power_panel import EngineeringPowerPanel
        def _engpower_get_player():
            g = Game_GetCurrentGame()
            return g.GetPlayer() if g is not None else None
        # Resolve the Engineering menu label once (TGL: "Engineering" key in
        # Bridge Menus.tgl; headless fallback returns the key itself).
        try:
            _eng_tgl = App.g_kLocalizationManager.Load(
                "data/TGL/Bridge Menus.tgl")
            _eng_label = str(_eng_tgl.GetString("Engineering"))
            App.g_kLocalizationManager.Unload(_eng_tgl)
        except Exception:
            _eng_label = "Engineering"
        def _engpower_is_engineering_open():
            return crew_menu_panel.open_menu_label() == _eng_label
        engineering_power_panel = EngineeringPowerPanel(
            get_player=_engpower_get_player,
            is_engineering_open=_engpower_is_engineering_open)
        registry.register(engineering_power_panel)

        # Gate BC's per-tick power-display auto-rebalance on the SAME signal the
        # CEF panel uses: AdjustPower runs only while Engineering is the open
        # station menu (docs/superpowers/specs/2026-07-17-iscompletelyvisible-faithful-design.md).
        from engine.appc.tg_ui import eng_power as _eng_power
        _eng_power.set_engineering_open_check(_engpower_is_engineering_open)

        # Bindings older than the orbit-camera change won't expose
        # consume_scroll_y; fall back to a zero-delta lambda so host_loop
        # still runs against an old _dauntless_host.so without rebuilding.
        _consume_scroll = getattr(_h, "consume_scroll_y", None) if _h else None
        # Newer bindings expose CEF mouse-forwarding + a JS→Python event
        # channel; older builds fall back to no-ops so the pause menu
        # still navigates by keyboard.
        _cef_send_mouse_move  = getattr(_h, "cef_send_mouse_move",  None) if _h else None
        _cef_send_mouse_click = getattr(_h, "cef_send_mouse_click", None) if _h else None
        _cef_send_wheel       = getattr(_h, "cef_send_mouse_wheel", None) if _h else None
        # Window-resize forwarding: re-lay-out the OSR overlay when the
        # window changes size (older builds lack it -> overlay stays at its
        # init size and stretches, the prior behaviour).
        _cef_resize = getattr(_h, "cef_resize", None) if _h else None
        _cef_set_event_handler = getattr(_h, "cef_set_event_handler", None) if _h else None
        if _cef_set_event_handler is not None:
            _cef_set_event_handler(registry.dispatch)
        _cef_set_load_end = getattr(_h, "cef_set_load_end_handler", None) if _h else None
        if _cef_set_load_end is not None:
            def _on_cef_load_end():
                # Drop snapshot caches so next tick re-emits state. Handles
                # both initial load and Cmd+R reloads.
                registry.invalidate_all()
                # Publish the dev flag to JS/HTML on every document load.
                # When off we leave window.__DAUNTLESS_DEV__ undefined and
                # body[data-dev] unset so CSS hides .dev-only elements by
                # default (fails closed if this push is ever missed).
                if dev_mode.is_enabled() and _h is not None:
                    _h.cef_execute_javascript(
                        "window.__DAUNTLESS_DEV__ = true;"
                        " document.body.dataset.dev = '1';"
                    )
            _cef_set_load_end(_on_cef_load_end)
        TICK_DT = 1.0 / 60.0
        MAX_FRAME_DT = 0.25  # Fiedler spiral-of-death cap

        # The host's tick boundary is the per-tick combat flush below
        # (_combat_tick_boundary), not the end of the GameLoop tick.
        loop = GameLoop(owns_boundary=False)
        ticks = 0
        init_audio()
        _bootstrap_firing_pipeline()

        # Fixed-timestep accumulator state — sim runs at TICK_DT (60 Hz)
        # regardless of render refresh rate. See engine/core/timestep.py.
        _previous_real_time = _frame_clock()
        _accumulator = 0.0
        # True while a bridge-officer left-click is held (press was intercepted
        # for the crew menu); used to swallow the matching release edge so it
        # never leaks to phaser fire. See the officer-pick block below.
        _bridge_left_pick_active = False
        from engine.core.native_transform_buffer import NativeTransformBuffer
        # Render interpolation is native (phase 3c): snapshots, the compose
        # and the player's helm-handover blend (engine/core/handover_smoother
        # is its Python twin) all live behind host_io's interp_* bindings.
        _xform_buf = NativeTransformBuffer()

        def _tick_gameloop():
            with frame_profiler.scope("sim.gameloop"):
                loop.tick()
        _prev_interp_player = None      # None until the first frame completes
        # (player, its containing set) last running frame: a hand-off is the
        # same player in another set (_rebase_player_render).
        _prev_player_set = (None, None)
        _prev_view_set = None           # the viewed set last running frame
        _prev_drawn_player_pose = None  # what was actually on screen last frame

        def _snap_scene():
            """Never ease the camera or a drawn pose in from the previous
            scene: after a dev swap, and after a mission change."""
            director.snap()
            _xform_buf.reset_all()

        from engine.core import mission_change as _mission_change
        _mission_change.configure(
            on_changed=lambda: _after_mission_change(
                controller, _snap_scene, _close_star_map))

        # Ship Property Viewer (dev-only) transition state. _spv_hidden_iid
        # remembers which solid hull was hidden so it can be restored, and
        # _spv_was_open detects the open→closed edge so restore/clear runs
        # exactly once. Both stay None/False when the viewer is never opened,
        # so the render path is byte-identical in production.
        _spv_hidden_iid = None
        _spv_was_open = False

        # Ordered modal blockers (highest priority first). Each is a CEF
        # panel exposing is_open()/handle_key_esc(); the keyboard-input
        # ones (developer options, ship property viewer, configuration)
        # also expose handle_input(). The mission picker and the quick
        # battle setup panel are click-only.
        # In production (no --developer) the first three are _NULL_PICKER
        # whose is_open() is False, so they never fire. One list drives
        # ESC routing, pause-menu visibility, and pause-input routing.
        # Quick Battle Setup belongs here for the same reason Set Course
        # does: it is a centred modal opened from a crew menu, so it must
        # take ESC before the crew menu underneath it can (that ordering
        # bug closed the XO menu under the modal, leaving it un-closable).
        # The star map is in that same bracket, for that same reason.
        # An SDK info box with a Close button (E1M1's tactical-view help)
        # is a centred modal the player dismisses, so it takes ESC too --
        # last, because the star map and Quick Battle Setup draw above it
        # (z-index 50 vs 40). Without it, ESC raised the pause menu UNDER
        # the box. InfoBoxPanel.is_open() is False for a box with no Close
        # (the Picard tutorial box), which stays inert to ESC as before.
        _modal_blockers = [mission_picker, developer_options_panel,
                           ship_property_viewer, ai_inspector,
                           bridge_emitters,
                           configuration_panel, star_map_panel,
                           quick_battle_setup_panel, info_box_panel]

        # --- Unattended profiling capture -------------------------------
        # DAUNTLESS_PROFILE_FRAMES=N runs N frames with both halves of the
        # profiler on and vsync off, then exits.
        #
        # This exists because the interesting capture cannot be taken any
        # other way: CEF only initialises when the process was launched
        # through dauntless.exe (its main() runs dispatch_subprocess before
        # Python starts), so driving run() from a plain python.exe leaves
        # cef.pump/cef.composite reading 0.000 ms -- absent, not free. Pair
        # it with OPEN_STBC_HOST_HEADLESS=1 to capture without a window.
        #
        # Vsync off is not optional for a capture: a capped frame measures
        # the monitor. A hidden window already defaults to interval 0; this
        # sets it explicitly so a visible-window capture is uncapped too.
        # GPU timing is opt-in (DAUNTLESS_PROFILE_GPU=1). Its timer queries
        # make the CPU wait for the GPU, adding about the GPU frame time, so
        # by default every capture below is CPU-only and its frame time real
        # (docs/reference/engine/perf-register.md, M-6).
        host_io.profiler_set_gpu_enabled(
            frame_profiler.gpu_timing_requested_from_env())
        # DAUNTLESS_PROFILE_GPU_FOCUS=a,b: GPU-time these nested scopes too
        # (perf-register.md M-1). Attribution only, like any GPU-timed run.
        host_io.profiler_set_gpu_focus(frame_profiler.gpu_focus_from_env())
        try:
            _profile_frames = int(_os.environ.get('DAUNTLESS_PROFILE_FRAMES', '0'))
        except ValueError:
            _profile_frames = 0
        if _profile_frames > 0:
            frame_profiler.set_enabled(True)
            host_io.set_swap_interval(0)
            if max_ticks is None or max_ticks > _profile_frames:
                max_ticks = _profile_frames
        # DAUNTLESS_PROFILE_SPIKES=<path>: write every frame over the
        # threshold (DAUNTLESS_PROFILE_SPIKE_MS, default 100) to a file, raw.
        # Works without --developer; vsync is left as it is.
        # DAUNTLESS_PROFILE_PY=<path>: a cProfile window over whole frames
        # (engine/core/py_profile.py) for splitting AI / subsystems / combat
        # by class. Read relative splits only: cProfile inflates the frame.
        from engine.core import py_profile as _py_profile_mod
        _py_profile = _py_profile_mod.Window.from_env()
        if frame_profiler.configure_spike_log_from_env():
            print("[host_loop] spike capture -> %s (>= %.0f ms)"
                  % (frame_profiler.spike_log_path(),
                     frame_profiler.spike_threshold_ms()), flush=True)
        # DAUNTLESS_MOTION_TRACE=<path>: one CSV row per render frame of the
        # player's live vs drawn pose and the camera (engine/core/motion_trace).
        from engine.core import motion_trace
        motion_trace.configure_from_env()
        # Record what was captured: the drawn size drives GPU cost, and two
        # captures at different sizes are not comparable
        # (docs/reference/engine/perf-register.md, M-4).
        if frame_profiler.is_enabled():
            try:
                _fbw0, _fbh0 = host_io.framebuffer_size()
                _wnw0, _wnh0 = host_io.window_size()
                _focus0 = frame_profiler.gpu_focus_from_env()
                print("[profile] framebuffer %dx%d, window %dx%d, headless=%s, "
                      "gpu timing=%s%s"
                      % (_fbw0, _fbh0, _wnw0, _wnh0,
                         bool(_os.environ.get("OPEN_STBC_HOST_HEADLESS")),
                         "on" if host_io.profiler_gpu_enabled() else "off",
                         (", gpu focus=%s" % ",".join(_focus0))
                         if _focus0 else ""),
                      flush=True)
            except Exception as _e:  # a profiler must never stop the game
                print("[profile] capture header failed: %s" % _e, flush=True)
        # DAUNTLESS_DEV_DESTROY=<name>: destroy that object once cutscenes are
        # over, optionally quit after (engine/dev_scripted_run.py). Lets a
        # perf baseline that needs one keypress run unattended.
        from engine import dev_scripted_run
        _scripted_run = dev_scripted_run.ScriptedRun.from_env(
            _os.environ, developer=dev_mode.is_enabled())

        def _scripted_destroy(name):
            # Same death path as the `]` dev key (engine/dev_keybindings.py).
            _sess = controller.session
            for _ship in list(getattr(_sess, "ship_instances", {}) or {}):
                if _ship.GetName() == name and hasattr(_ship, "DestroySystem"):
                    _hull = _ship.GetHull()
                    if _hull is not None:
                        _ship.DestroySystem(_hull)
                        return True
            return False

        def _scripted_log(line):
            import sys
            print(line, file=sys.stderr, flush=True)

        def _scripted_view(view):
            # What the player's view toggle does; "exterior" is the only view
            # a baseline needs today.
            if view == "exterior":
                from engine.appc.top_window import TopWindow_GetTopWindow
                TopWindow_GetTopWindow().ForceTacticalVisible()

        # Everything up to here loaded behind the boot notice: fade it out.
        # Its pump loop installs CEF handlers of its own (see
        # _finish_boot_notice), so run()'s are put back after it, and the
        # frame clock restarts so the fade is not replayed as sim time.
        if _boot_notice is not None:
            _finish_boot_notice(_boot_notice, _CEF_VIEW_W, _CEF_VIEW_H)
            _set_boot_audio_muted(False)
            if _cef_set_event_handler is not None:
                _cef_set_event_handler(registry.dispatch)
            if _cef_set_load_end is not None:
                _cef_set_load_end(_on_cef_load_end)
            _previous_real_time = _frame_clock()
            _notice_ended_at = _previous_real_time

        # The frame sim section's inputs, and the state it carries across
        # frames (_run_frame_sim). Built once, after the boot notice's
        # clock restart.
        _frame_ctx = FrameSimContext(
            h=_h,
            controller=controller,
            director=director,
            view_mode=view_mode,
            player_control=player_control,
            pause=pause,
            input_map=input_map,
            xform_buf=_xform_buf,
            tick_gameloop=_tick_gameloop,
            snap_scene=_snap_scene,
            close_star_map=_close_star_map,
            consume_scroll=_consume_scroll,
            cef_send_wheel=_cef_send_wheel,
            crew_menu_panel=crew_menu_panel,
            perf_monitor_panel=perf_monitor_panel,
            configuration_panel=configuration_panel,
            spv_panel=ship_property_viewer,
            collisions=collisions,
            verbose=verbose,
            tick_dt=TICK_DT,
            max_frame_dt=MAX_FRAME_DT,
            cutscene=cutscene,
            bridge_camera=bridge_camera,
            char_anim=char_anim,
            walk_ctrl=walk_ctrl,
            watch_ctrl=watch_ctrl,
            idle_gestures=idle_gestures,
            node_anim=node_anim,
            lip_runtime=lip_runtime,
            letterbox_anim=_letterbox_anim,
            accumulator=_accumulator,
            previous_real_time=_previous_real_time,
            bridge_left_pick_active=_bridge_left_pick_active,
            z_held_prev=z_held_prev,
            v_held_prev=v_held_prev,
            prev_interp_player=_prev_interp_player,
            prev_player_set=_prev_player_set,
            prev_view_set=_prev_view_set,
            prev_drawn_player_pose=_prev_drawn_player_pose,
        )

        # The boot load is done: freeze it once the first frames have swept.
        gc_freeze.request()
        while not r.should_close():
            # Frame profiler: phase timeline for the Python half of the frame.
            # No-op (one global read + branch) unless a developer enabled it
            # with the ` key. See engine/core/frame_profiler.py.
            if _py_profile is not None:
                _py_profile.frame_tick()
            frame_profiler.begin_frame()
            frame_profiler.mark("cef_resize")
            # --- Track window resizes: re-lay-out the CEF overlay at the new
            # size so it reflows instead of being stretched. Guarded so
            # WasResized only fires when the logical size or DPR actually
            # changes; _CEF_VIEW_W/H stay authoritative for mouse-forward
            # scaling and the panel-corner layout math below.
            if _cef_resize is not None and _h is not None:
                try:
                    _fbw, _fbh = host_io.framebuffer_size()
                    _wnw, _wnh = host_io.window_size()
                    _delta = _compute_cef_resize(
                        _fbw, _fbh, _wnw, _wnh,
                        _CEF_VIEW_W, _CEF_VIEW_H, _cef_dsf)
                    if _delta is not None:
                        _CEF_VIEW_W, _CEF_VIEW_H, _cef_dsf = _delta
                        _cef_resize(_CEF_VIEW_W, _CEF_VIEW_H,
                                    device_scale_factor=_cef_dsf)
                except Exception as _e:
                    dev_mode.log_swallowed("CEF window-resize forward", _e)

            frame_profiler.mark("input")
            # --- Input dispatch + modality (ESC always live; SPACE only when unpaused) ---
            # _apply_view_mode_side_effects mirrors the SPACE flag into
            # renderer state (bridge pass enable + cursor lock) and is
            # idempotent — only fires when the mode changed.
            # Per-frame cursor + panel-hit state, defaulted so the scroll
            # router (below) always has them defined — even when _h is None
            # or neither mouse-forward branch runs this frame.
            _mx, _my = 0, 0
            _cursor_in_panel = False
            if _h is not None:
                # Text-field keyboard capture: release triggers 2-3, and the
                # typed-text queue to CEF (drained every frame, forwarded only
                # while a field holds the keyboard). First, so every key read
                # below sees this frame's gate.
                text_capture.tick()
                # ESC priority: mission picker first (dev only), then the
                # developer options panel (dev only), then the ship property
                # viewer (dev only), then the configuration panel, then the
                # crew menu, otherwise the pause menu toggle. All four modal
                # blockers close on ESC and return the user to the pause menu.
                # Controls-tab key capture owns the keyboard (incl. Esc) while
                # active; skip the normal modal-ESC dispatch so Esc cancels the
                # capture instead of closing the Configuration panel.
                if configuration_panel.capturing_action is not None:
                    _handle_controls_capture(configuration_panel, _h)
                else:
                    _dispatch_modal_esc(_modal_blockers, crew_menu_panel, pause, _h)
                _apply_pause_menu_side_effects(
                    pause, view_mode, _h, _modal_blockers,
                )
                # Crew menus (F1-F5) are unpaused CEF overlays — free the
                # cursor while one is open so it can be clicked, then re-lock
                # on close. Runs every frame; idempotent + latched.
                _apply_crew_menu_side_effects(
                    crew_menu_panel, view_mode, pause, _h,
                    controller.quick_battle_setup_panel,
                    star_map_panel)
                if pause.is_open:
                    # When a settings modal is open it consumes keyboard
                    # input — pause-menu navigation would otherwise activate
                    # rows hidden behind the modal.
                    _dispatch_modal_pause_input(_modal_blockers, pause_menu, _h)
                    # Forward mouse to CEF only while paused — keeps
                    # normal-gameplay input out of the overlay. The
                    # event-handler callback installed at startup turns
                    # JS clicks into pause_menu.dispatch_event(name).
                    #
                    # cursor_pos() returns FRAMEBUFFER (physical) pixels —
                    # see renderer/window.cc:173-182 — but the CEF OSR
                    # view was initialised in logical pixels (1280x720).
                    # On Retina the two spaces differ by the device-pixel
                    # ratio, so we scale framebuffer → view-space here.
                    # _CEF_VIEW_W/H mirror the dims passed to
                    # cef_initialize above.
                    if _cef_send_mouse_move is not None:
                        _mx, _my = _forward_mouse_to_cef(
                            _h, _cef_send_mouse_move,
                            _CEF_VIEW_W, _CEF_VIEW_H)
                    if _cef_send_mouse_click is not None:
                        if host_io.mouse_button_pressed(_h.keys.MOUSE_BUTTON_LEFT):
                            _cef_send_mouse_click(_mx, _my, 0, True)
                        if host_io.mouse_button_released(_h.keys.MOUSE_BUTTON_LEFT):
                            _cef_send_mouse_click(_mx, _my, 0, False)
                        # Right button (code 2 -> MBT_RIGHT): forwarded so CEF
                        # overlays under the pause layer can fire `oncontextmenu`
                        # (e.g. the Ship Property Viewer's subsystem right-click
                        # menu). Without this the DOM never sees the right-click.
                        if host_io.mouse_button_pressed(_h.keys.MOUSE_BUTTON_RIGHT):
                            _cef_send_mouse_click(_mx, _my, 2, True)
                        if host_io.mouse_button_released(_h.keys.MOUSE_BUTTON_RIGHT):
                            _cef_send_mouse_click(_mx, _my, 2, False)
                    if pause.quit_requested:
                        break
                else:
                    # Re-emit the menu's row list on the next open so the
                    # DOM picks it up after the visibility flip (the
                    # contents survive across opens, but a hot-reload of
                    # the page resets them — invalidate every close to be
                    # safe).
                    pause_menu.invalidate()
                    view_mode.apply(_h)
                    _apply_view_mode_side_effects(view_mode, _h)

            # Everything from here to the sim advance is UI work, not input:
            # CEF panel render_all, the tactical HUD visibility gates, and
            # _pump_contacts. Kept separate because folding it into "input"
            # hid a multi-millisecond cost behind a name nobody would suspect.
            frame_profiler.mark("ui_panels")
            # Manual Aim pointer: crosshair while the hull pick is possible,
            # arrow otherwise. Unconditional (runs paused too) and idempotent.
            manual_aim.sync_cursor_shape(
                tcw=TacticalControlWindow.GetInstance(),
                is_exterior=view_mode.is_exterior,
                ui_open=pause.is_open)
            # Pump all CEF panels (target list, etc.) every tick. The
            # registry returns only payloads whose state changed since
            # the last call, so this is cheap when nothing's moving.
            #
            # CEF's OnLoadEnd hook (set up at startup via
            # cef_set_load_end_handler) calls registry.invalidate_all
            # once when the page is ready, so the next render_all
            # re-emits even though state hasn't changed since the
            # previous tick. No per-tick retry needed.
            if _h is not None:
                # Target list only renders in the exterior tactical view.
                # SPACE toggles view_mode.is_exterior ↔ view_mode.is_bridge.
                # The setter is idempotent so writing every tick is cheap.
                # The Ship Property Viewer takes over the whole frame, so hide
                # the tactical panels while it's open (as bridge view does).
                # _NULL_PICKER.is_open() is False, so this is a no-op in
                # production / non-dev.
                from engine.appc.top_window import TopWindow_GetTopWindow
                _top_window = TopWindow_GetTopWindow()
                _bridge_tactical_active = (
                    view_mode.is_bridge
                    and crew_menu_panel.open_menu_label() == "Tactical")
                _tac_visible = _tactical_hud_visible(
                    is_exterior=view_mode.is_exterior,
                    spv_open=ship_property_viewer.is_open(),
                    cutscene_active=_top_window.IsCutsceneMode(),
                    bridge_tactical_active=_bridge_tactical_active,
                    cinematic_active=_top_window.is_cinematic_active())
                target_list_view.visible    = _tac_visible
                sensors_panel.visible       = _tac_visible
                ship_display_player.visible = _tac_visible
                ship_display_target.visible = _tac_visible
                weapons_display.visible     = _tac_visible

                # Orders/Tactics/Maneuvers command panes: see
                # _tactical_orders_visible — a broader gate than
                # _tac_visible/_bridge_tactical_active above, which is
                # bridge-view-only.
                _tactical_menu_open = crew_menu_panel.open_menu_label() == "Tactical"
                tactical_orders_panel.visible = _tactical_orders_visible(
                    tactical_menu_open=_tactical_menu_open,
                    spv_open=ship_property_viewer.is_open(),
                    cutscene_active=_top_window.IsCutsceneMode(),
                    cinematic_active=_top_window.is_cinematic_active())

                # Contact membership AND per-row visibility — derived from the
                # player's current system, re-derived on the sensor sweep and
                # on events (engine.appc.contact_refresh), distances every
                # frame. Worst case one sweep stale; it can never be
                # permanently wrong, which is what the old set-subscription
                # was (bound at mission load, never rebound on warp).
                #
                # There is no second visibility pass: _pump_contacts pushes
                # perception.Contact records and the menu's listing is derived
                # from each record's `targetable`. (Row IsVisible is NOT derived
                # from `perceivable` — set_contacts asserts SetVisible() on every
                # listed row; drawability lives in the record, not the flag.) The
                # pass that used to live here (engine.ui.target_list_visibility)
                # applied its own range/cloak rule and ignored death, so it could
                # leave a row Tab-selectable that the target list refused to draw.
                _menu = App.STTargetMenu_GetTargetMenu()
                _game = Game_GetCurrentGame()
                _player = _game.GetPlayer() if _game is not None else None
                if _menu is not None and _player is not None:
                    with frame_profiler.scope("ui.contacts"):
                        _pump_contacts(_menu, _player)
                        # Persistent target (emitter gap #10). Record the
                        # player's current target+subsystem, then try to
                        # restore a remembered one. Order matters: recording
                        # first means a target set and dropped inside one
                        # frame is still captured. Both run AFTER the contact
                        # push, because the restore consults this frame's
                        # `targetable` verdict to decide skip-vs-restore.
                        #
                        # This IS the original's "periodic refresh" hook -- it
                        # is not driven by an object-entered-set event, which
                        # was our own earlier guess and would restore and
                        # clear at the wrong moments.
                        try:
                            with frame_profiler.scope("contacts.persist"):
                                _target_menu_mod.remember_player_target(_player)
                                _target_menu_mod.attempt_persistent_restore(_player)
                        except Exception as _e:
                            dev_mode.log_swallowed("persistent target", _e)

                # Surface 2 of weapons-config: reconcile the equipment-gated
                # weapon/defense command rows on the F2 Tactical menu. Idempotent
                # + raise-safe + early-out when no Tactical menu exists, so it's
                # cheap every tick and self-heals the per-bridge-load rebuild.
                if _player is not None:
                    weapon_tactical_commands.sync(_player)
                    # The Helm entries a dash greys, and its All Stop handler.
                    from engine.appc import dash_helm
                    dash_helm.sync(_player)
                # Drop the player's weapon lock the instant its target stops
                # being detectable — cloaked, out of sensor range, lost in a
                # nebula, or the player's own sensors dead/unpowered. You can't
                # hold a lock on (or fire torpedoes at) a ship you can no longer
                # see. FireWeapons no-ops with no target, so this also silences
                # the player's weapons and clears the reticle. AI ships
                # re-select via SelectTarget; the player has no such
                # preprocessor, so the lock would otherwise persist.
                clear_undetectable_player_lock(_player)

                # Hand the subsystem lock off to a living sibling when the
                # locked one dies (and drop it when the target cloaks).
                #
                # Lives HERE, not in TargetListView.render_payload, even though
                # the target list is what displays it. It is a combat rule --
                # both weapon-aim paths read GetTargetSubsystem() -- and the
                # panel is now polled at 2 Hz, which silently made the player's
                # phasers keep aiming at a destroyed subsystem's world location
                # for up to half a second. Its own docstring says "runs every
                # tick"; that is only true from here, next to the other
                # per-frame lock rule it belongs with.
                reconcile_subsystem_lock()

                # Force the target list to refresh when the ENGINE changes the
                # player's target behind the panel's back. The panel is polled
                # at 2 Hz and only marks itself due on its own events, so a
                # target destroyed (ship_death), lost to sensors
                # (sensor_detection), warped out (warp) or re-picked by the AI
                # would otherwise stay drawn AND highlighted for up to 500 ms.
                # An identity compare is cheaper than an event subscription and
                # cannot miss a fourth mutation site the way a subscription
                # would.
                try:
                    _tgt = _player.GetTarget() if _player is not None else None
                    _tgt_sub = (_player.GetTargetSubsystem()
                                if _player is not None else None)
                except Exception:
                    _tgt = _tgt_sub = None
                _tgt_key = (id(_tgt) if _tgt is not None else None,
                            id(_tgt_sub) if _tgt_sub is not None else None)
                if _tgt_key != _last_target_key[0]:
                    _last_target_key[0] = _tgt_key
                    target_list_view.invalidate()
                    # The contact list too, on the next frame's pump (it
                    # ran above, before this frame's lock rules).
                    contact_refresh.mark_dirty("target")

                # Discrete changes redraw the throttled HUD panels at once.
                _mark_hud_due_on_changes(registry, _player)

                # Re-centre the star map's rect on the LIVE CEF view size
                # (which tracks the window in points — see
                # _compute_cef_resize). Must run before render_all(): the
                # panel projects its labels against this rect, and the GL
                # scissor + click picking read the same one, so all three
                # move together within the frame.
                star_map_panel.set_view_size(_CEF_VIEW_W, _CEF_VIEW_H)

                with frame_profiler.scope("ui.render_all"):
                    _scripts = registry.render_all()
                for _panel_script in _scripts:
                    _h.cef_execute_javascript(_panel_script)

                # Forward mouse to CEF outside the pause overlay so
                # non-pause panels (target list) are clickable. The
                # pause-open branch above already forwards mouse for
                # the pause menu's own clicks; here we cover the
                # unpaused path. cursor_pos returns framebuffer pixels;
                # convert to CEF view space (same scaling as the paused
                # branch).
                #
                # Click forwarding consumes the mouse-button edge state
                # (mouse_button_released advances g_prev_mouse_state in
                # the bindings), so if we forward unconditionally the
                # _poll_mouse_buttons call below never sees the LEFT
                # edge — phasers stop firing. Gate click forwarding on
                # the cursor being inside the target-list panel's
                # bounding box: cursor over panel → CEF gets the click
                # (and firing doesn't); cursor anywhere else → firing
                # gets the click. mouse_move forwarding stays
                # unconditional because it doesn't touch button state
                # and the panel needs it for CSS :hover.
                if not pause.is_open and _cef_send_mouse_move is not None:
                    _mx, _my = _forward_mouse_to_cef(
                        _h, _cef_send_mouse_move,
                        _CEF_VIEW_W, _CEF_VIEW_H)
                    # Panel bboxes in CEF view space. Click forwarding is
                    # gated on these because forwarding consumes the
                    # mouse-button edge state — see the rationale comment
                    # above. Bboxes track the layout zones defined in
                    # global.css; new panels need a bbox here or their
                    # buttons will silently swallow clicks.
                    #
                    # Left column (#tactical-left-column): position:fixed;
                    # top:24px; left:24px; bottom:24px; width:224px.
                    # Hosts target ship-display, target list, and radar
                    # — one bbox covers all three.
                    _LC_X, _LC_Y = 24, 24
                    _LC_W = 224
                    _LC_H = _CEF_VIEW_H - 24 - _LC_Y  # to bottom:24
                    _cursor_in_left_column = (
                        (target_list_view.visible or sensors_panel.visible
                         or ship_display_target.visible
                         or crew_menu_panel.has_open_menu())
                        and _LC_X <= _mx < _LC_X + _LC_W
                        and _LC_Y <= _my < _LC_Y + _LC_H
                    )
                    # Bottom row (#tactical-bottom-row): position:fixed;
                    # right:0; bottom:0; padding:0 12px 12px 0;
                    # justify-content:flex-end. Panels stack right→left;
                    # bbox right-edge = view_w - 12 (padding). Width
                    # covers speed (12vw min 160) + 12px gap + player
                    # ship-display (16vw min 220) + a little slack.
                    # Speed itself isn't clickable but the cursor passing
                    # over it shouldn't fire phasers; widen the bbox to
                    # silently swallow those clicks.
                    _BR_W, _BR_H = 420, 360
                    _BR_X = _CEF_VIEW_W - 12 - _BR_W
                    _BR_Y = _CEF_VIEW_H - 12 - _BR_H
                    _cursor_in_bottom_row = (
                        (ship_display_player.visible
                         or weapons_display.visible)
                        and _BR_X <= _mx < _BR_X + _BR_W
                        and _BR_Y <= _my < _BR_Y + _BR_H
                    )
                    # Top-right corner (#engpower-root): position:fixed;
                    # top:8px; right:8px; width:540px (v28 redesign — wider
                    # grid + battery pillars). The Engineering power-grid panel
                    # lives here; its rows are only clickable if clicks over
                    # this box reach CEF. Gated on is_showing() (player + power
                    # present + Engineering menu open) so the box doesn't
                    # swallow clicks / phaser fire when the panel is hidden.
                    # Height covers sliders (4×~24px) + grid (~55px) + bgroup
                    # (~140px) + padding — 420px is generous but safe.
                    _TR_W, _TR_H = 540 + 16, 420   # +16 for CSS padding/border
                    _TR_X = _CEF_VIEW_W - 8 - _TR_W
                    _TR_Y = 8
                    _cursor_in_top_right = (
                        engineering_power_panel.is_showing()
                        and _TR_X <= _mx < _TR_X + _TR_W
                        and _TR_Y <= _my < _TR_Y + _TR_H
                    )
                    # The Set Course, star map and Quick Battle Setup modals
                    # are full-viewport cp-* backdrops: any click while one is
                    # open belongs to CEF (a button, a star, or the inert
                    # backdrop), never to phaser fire or the bridge view below.
                    _cursor_in_modal = _any_blocker_open((
                        star_map_panel,
                        controller.quick_battle_setup_panel,
                    ))
                    # Orders/Maneuvers/Tactics row (#tactical-orders-host):
                    # position:fixed; top:24px; left:264px; right:24px (see
                    # tactical_orders.css). A top band just right of the
                    # left column, spanning to the right edge. Height is a
                    # fixed, generous box covering all three panels
                    # including an expanded Tactics popup (header + ~7
                    # rows). Gated on the panel actually being visible
                    # (only up while the Tactical crew menu is open) —
                    # tradeoff: while that menu is open, clicks anywhere in
                    # this top band route to CEF rather than the 3D view,
                    # same tradeoff the left column already makes with its
                    # full-height strip.
                    _OR_X, _OR_Y = 264, 24
                    _OR_W = _CEF_VIEW_W - 24 - _OR_X   # to right:24
                    _OR_H = 340
                    _cursor_in_orders = (
                        tactical_orders_panel.visible
                        and _OR_X <= _mx < _OR_X + _OR_W
                        and _OR_Y <= _my < _OR_Y + _OR_H
                    )
                    # SDK info box (#sdk-infobox): a centred modal sized by
                    # its text, so there is no CSS constant to mirror here.
                    # JS reports the laid-out rect ("info-box/bounds") after
                    # each render and on resize; the panel gates it on a
                    # closeable box being up. Without this the Close click
                    # fell through to the 3D view (E1M1 tactical help box).
                    _cursor_in_infobox = info_box_panel.cursor_in_bounds(_mx, _my)
                    _cursor_in_panel = (
                        _cursor_in_left_column or _cursor_in_bottom_row
                        or _cursor_in_top_right
                        or _cursor_in_modal
                        or _cursor_in_orders
                        or _cursor_in_infobox
                    )
                    if _cef_send_mouse_click is not None and _cursor_in_panel:
                        if host_io.mouse_button_pressed(_h.keys.MOUSE_BUTTON_LEFT):
                            _cef_send_mouse_click(_mx, _my, 0, True)
                        if host_io.mouse_button_released(_h.keys.MOUSE_BUTTON_LEFT):
                            _cef_send_mouse_click(_mx, _my, 0, False)
                    elif host_io.mouse_button_pressed(_h.keys.MOUSE_BUTTON_LEFT):
                        # Trigger 5: a click on the game world never reaches
                        # CEF, so the page cannot blur on its own -- release
                        # the keyboard (abandoning the edit) here.
                        text_capture.release()

            # --- frame sim: call ---
            (_now, _wall_dt, _frame_dt, _player_dt, _frame_game_dt,
             _interp_alpha, _sim_ticks_this_frame, _ships_this_tick, _pose_of,
             _player_interp_pose, session, player) = _run_frame_sim(
                _frame_ctx, mx=_mx, my=_my, cursor_in_panel=_cursor_in_panel)
            # --- frame sim: call end ---

            # --- Ship Property Viewer's FORCED articulation pose ---
            # DELIBERATELY OUTSIDE the `if not pause.sim_frozen:` above. The
            # SPV opens the pause menu, which freezes the sim, so everything
            # in that block -- the render sync included -- is skipped on
            # every frame the viewer is open. Leaving the forced pose in there made it dead
            # code: the hologram kept whatever pose was last pushed before
            # the pause, and no forced pose could move a wing.
            # Dev-only and SPV-only inside the helper, so a production paused
            # frame is byte-identical (one False bool, then return).
            with frame_profiler.scope("sim.spv_sync"):
                if session is not None:
                    _sync_spv_articulation(session, ship_property_viewer)

            frame_profiler.mark("render_prep")
            # --- Render (always runs, including while paused) ---
            # Camera: orbit + zoom around the player ship (or origin fallback).
            # In-space cutscene camera on the EXPLICITLY-rendered set: when a
            # live valid mode owns the frame, the bridge render pass turns
            # off and the main scene shows the exterior cutscene — even while
            # the bridge flag is set (the player is on the bridge in state
            # but sees the exterior; get_explicit_rendered_set() is the
            # render-target authority; bridge_flag()/GetRenderedSet() are
            # untouched). Reverts when CutsceneCameraEnd pops the mode.
            _cc = None if pause.sim_frozen else _active_cutscene_camera()
            with frame_profiler.scope("prep.crew"):
                _apply_bridge_pass_state(
                    view_mode.is_bridge and _cc is None, _h, view_mode)
                # AT_MOVE walk completion advances the mission TGSequence (E1M1
                # UndockCutscene -> Inspection enables the crew menus), so it must be
                # pumped every unpaused frame regardless of view — NOT inside the
                # is_bridge render block below (that block is purely visual). See
                # _pump_walk_controller.
                _pump_walk_controller(walk_ctrl, r, _player_dt, paused=pause.sim_frozen)
                # The door half of the bridge cutscene pump is likewise
                # view-independent — see _pump_bridge_doors.
                _pump_bridge_doors(cutscene, r, paused=pause.sim_frozen)
                # ...and so is the character anim controller: it drains the pending
                # turn/glance/default queues and fires the settled actions'
                # on_complete, which advances the mission TGSequence (an AT_SAY_LINE
                # with a turn target defers the LINE ITSELF behind its turn). Gating
                # it on bridge view left every such line unspoken and its sequence
                # hung whenever the player was in tactical view. See _pump_char_anim.
                _pump_char_anim(char_anim, r, _player_dt, paused=pause.sim_frozen)
            with frame_profiler.scope("prep.camera"):
                if fixed_camera:
                    fixed_radius = player.GetRadius() if player is not None else 1.0
                    eye = (0.0, 0.0, CAM_MAX_RADII * fixed_radius)
                    target = (0.0, 0.0, 0.0)
                    up_vec = (0.0, 1.0, 0.0)
                elif player is not None:
                    # The camera is solved in the VIEWED set's coordinates, like
                    # the scene: a subject in another set of the viewed frame (the
                    # player through a sibling-region cutscene) is moved into them
                    # first (_view_pose_of). Same set: _pose_of's own poses.
                    _cam_pose_of = _view_pose_of(_pose_of, _frames.viewing_set())
                    eye, target, up_vec = _compute_camera(
                        view_mode, director,
                        player=player, dt=_player_dt, pose_of=_cam_pose_of)
                    # Cutscene camera (computed above) drives the main-scene pose,
                    # converting the mode's forward DIRECTION to a look-at POINT.
                    if _cc is not None:
                        eye, target, up_vec = _cutscene_pose(
                            _cc[1], _player_dt, _cam_pose_of)
                    # Camera shake — apply to the exterior view. The bridge
                    # first-person camera below gets its own perturb call
                    # against the shared shake state.
                    eye, target, up_vec = camera_shake.perturb(eye, target, up_vec)
                    # If a cutscene camera path is queued or playing, pull the
                    # view back to bridge so the update pump below can reach it.
                    if cutscene.has_pending_camera() and not pause.sim_frozen:
                        view_mode.set_bridge()
                    if view_mode.is_bridge:
                        import App as _App
                        # Bridge cutscene SHOT (PlacementWatch "bridge"): drive the
                        # bridge camera from it -- see _bridge_cutscene_camera.
                        _sync_bridge_mode_pose(bridge_camera, _player_dt,
                                               exterior_active=_cc is not None,
                                               paused=pause.sim_frozen)
                        if not pause.sim_frozen:
                            # CAMERA half only — the door half (_update_doors) is
                            # pumped view-independently above (_pump_bridge_doors).
                            cutscene.update(
                                _player_dt,
                                bridge_camera=bridge_camera,
                                view_mode=view_mode,
                                renderer=r,
                                anim_mgr=_App.g_kAnimationManager,
                            )
                            # Idle fidgets ARE purely visual — they stay view-gated.
                            # They submit into char_anim, which is pumped
                            # view-independently above (_pump_char_anim); do NOT
                            # call char_anim.update() here as well, or every clip
                            # steps twice per frame in bridge view.
                            idle_gestures.update(
                                _player_dt, _live_bridge_characters(),
                                renderer=r, anim_mgr=_App.g_kAnimationManager,
                                controller=char_anim)
                            # walk_ctrl is pumped view-independently above
                            # (_pump_walk_controller) — its completion drives the
                            # mission sequence and must not be gated on bridge view.
                            try:
                                lip_runtime.update()
                            except Exception as _e:
                                dev_mode.log_swallowed("lip-sync update", _e)
                            # node_anim reads node_overrides written by r.frame() above; intentionally one frame behind — do NOT reorder.
                            node_anim.update(r)
                        mouse_dx, mouse_dy = host_io.consume_mouse_delta()
                        # While paused we still drain the accumulated mouse
                        # delta (so it doesn't snap the look on resume) but
                        # skip the yaw/pitch advance so the bridge camera
                        # stays frozen alongside the rest of the world.
                        if not pause.sim_frozen:
                            # Zoom-to-officer still runs while a crew menu is open
                            # (that's what frames the station). But the cursor is
                            # freed to click the menu, so zero the mouse-look delta
                            # — otherwise moving toward a menu row swings the view.
                            # (The maincamera zoom already suspends mouse-look once
                            # an officer resolves; this also covers the case where
                            # no officer resolves and the zoom stays at 0.)
                            # Free-look is also suppressed during a cutscene: the
                            # letterbox pins the view where the mission wants it.
                            from engine.appc.top_window import TopWindow_GetTopWindow
                            _tw = TopWindow_GetTopWindow()
                            if _bridge_freelook_suppressed(
                                    crew_menu_open=crew_menu_panel.has_open_menu(),
                                    cutscene_active=_tw.IsCutsceneMode(),
                                    bridge_cutscene_pending=cutscene.has_pending_camera()):
                                mouse_dx, mouse_dy = 0.0, 0.0
                            # Resolve the single active engagement this frame, in
                            # precedence order: AT_WATCH_ME/LOOK_AT target > open crew
                            # menu > viewscreen hail. The winner supplies a world
                            # look-at + FOV factor; MenuEventHandler reconciles the
                            # maincamera zoom; advance() eases it on _player_dt so it
                            # freezes under pause.
                            _w = (watch_ctrl.resolve_target_world(r)
                                  if watch_ctrl is not None else None)
                            _wc, _zoom_off = _active_zoom_officer(crew_menu_panel, r)
                            _menu_zoom = _officer_zoom_factor(_zoom_off)
                            if _menu_zoom == POSITION_ZOOM_SENTINEL:
                                _menu_zoom = _BRIDGE_ZOOM_MIN
                            _engaged, _look_at, _zoom_factor, _engaged_char = \
                                _pick_bridge_engagement(
                                    watch_world=_w,
                                    watch_holds=(watch_ctrl is not None
                                                 and watch_ctrl.is_holding()),
                                    watch_char=(watch_ctrl.watched_character()
                                                if watch_ctrl is not None else None),
                                    menu_world=_wc, menu_char=_zoom_off,
                                    menu_zoom=_menu_zoom,
                                    hail=_viewscreen_hail_engagement(controller))
                            _drv = _engaged_char or _last_engaged_char[0]
                            if _drv is not None:
                                _drv.MenuEventHandler(_engaged, _look_at, _zoom_factor,
                                                      now=_App.g_kUtopiaModule.GetGameTime())
                            if _engaged_char is not None:
                                _last_engaged_char[0] = _engaged_char
                            if _BRIDGE_ZOOM_CAM is not None:
                                _BRIDGE_ZOOM_CAM.advance(_player_dt)
                            if _BRIDGE_ZOOM_CAM is not None and watch_ctrl is not None \
                                    and watch_ctrl.consume_snap():
                                _BRIDGE_ZOOM_CAM.advance(1e9)   # AT_LOOK_AT_ME_NOW
                            # SP4: tooltip owner = focused officer (open menu wins
                            # over hover), then run the real SDK UpdateToolTip
                            # handler on a throttle so its status rows populate.
                            from engine.appc.characters import (
                                CharacterClass_SetCurrentToolTipOwner)
                            from engine.ui import tooltip_dispatch
                            if tooltip_dispatch.tooltip_suppressed(
                                    cutscene_active=_tw.IsCutsceneMode(),
                                    bridge_cutscene_pending=cutscene.has_pending_camera()):
                                # No tooltip box during a cutscene -- it would float
                                # over the letterbox bars. Drop any owner and skip.
                                CharacterClass_SetCurrentToolTipOwner(None)
                            else:
                                # pick() hands back the CHARACTER, and the open
                                # menu resolves its owner off the menu itself, so
                                # both work for a guest -- who has no station label
                                # for resolve_character to match.
                                _hover = None
                                _aimed = bridge_officer_picking.pick(_h, r, bridge_camera)
                                if _aimed is not None:
                                    _hover = _aimed["officer"]
                                _menu_off = crew_menu_panel.open_officer()
                                _owner = tooltip_dispatch.select_owner(hover=_hover,
                                                                       open_menu=_menu_off)
                                CharacterClass_SetCurrentToolTipOwner(_owner)
                                tooltip_dispatch.run_update_tooltip(
                                    _owner, now=_App.g_kUtopiaModule.GetGameTime(),
                                    state=_tooltip_dispatch_state)
                            bridge_camera.apply(mouse_dx, mouse_dy)
                        # Bridge first-person camera uses separate (eye, target,
                        # up) vectors from the exterior view, so it needs its own
                        # perturb call. The camera_shake module is global state,
                        # so the shake energy / phase is shared with the
                        # exterior perturb above. While the Bridge Editor
                        # editor has a fly pose, it takes over the bridge camera
                        # unshaken -- you are aiming at shapes, not flying the
                        # ship.
                        b_eye, b_target, b_up, b_fov = _bridge_camera_pose(
                            bridge_emitters, bridge_camera, camera_shake.perturb)
                        r.set_bridge_camera(
                            eye=b_eye, target=b_target, up=b_up,
                            fov_y_rad=b_fov,
                            near=_BridgeCamera.NEAR,
                            far=_BridgeCamera.FAR,
                        )
                else:
                    eye = (0.0, 30.0, 200.0)
                    target = (0.0, 0.0, 0.0)
                    up_vec = (0.0, 1.0, 0.0)

            # --- The floating render origin (system-frames spec §5) ---
            # The exterior eye, in the VIEWED set's coordinates, set once per
            # running frame now that the camera is solved and BEFORE any
            # Space-pass feed is built; the combat feeds the sim produced
            # above are built here for that reason. A frame frozen from its
            # top (pause, DevTools) ran no tick: it keeps the last origin and
            # pushes no new combat feeds. A frame frozen mid-frame by a dev
            # key in sim.keys still ran its whole ticks (ruling 2), so it has
            # a ship list and applies the origin and pushes their feeds.
            if _ships_this_tick is not None:
                with frame_profiler.scope("prep.origin"):
                    _apply_render_origin(r, eye)
                _push_combat_render_data(
                    _ships_this_tick,
                    ship_instances=(session.ship_instances if session is not None else None),
                    ship_emitters=(session.ship_emitters if session is not None else None),
                    player=player,
                    planet_instances=(session.planet_instances if session is not None else None))

            frame_profiler.mark("spv")
            # --- Ship Property Viewer override (dev-only) ---
            # When the viewer is open the world is already frozen (the
            # pause menu zeroes frame_dt → no sim ticks), so we just
            # repoint the camera, hide the solid hull, draw the hologram,
            # and place the subsystem pins. On the open→closed edge we
            # restore the hull and clear the passes exactly once. None of
            # this constructs or runs unless --developer opened the panel,
            # so production rendering is untouched.
            _spv_open = (dev_mode.is_enabled()
                         and ship_property_viewer.is_open()
                         and ship_property_viewer.camera is not None)
            if _spv_open:
                _player_iid_spv = (
                    session.ship_instances.get(player)
                    if session is not None else None
                )
                # On the open edge, frame the orbit camera to the ship's real
                # world-space bounding sphere so it fills the view. The
                # subsystem-centroid fit in open() is only a fallback (it
                # underestimates the hull extent and leaves the ship small).
                # The viewer works in the PLAYER's set coordinates (its pins,
                # overlays, orbit camera and picking all read the player's
                # own poses); only what reaches the renderer is converted --
                # into view coordinates, then render space (_spv_render).
                _spv_view = _frames.viewing_set()
                _spv_set = _frames.containing_set(player)

                def _spv_in_view(p, _v=_spv_view, _s=_spv_set):
                    q = _frames.in_view(_v, _s, p[0], p[1], p[2])
                    return q if q is not None else tuple(p)

                def _spv_render(p):
                    return _frames.view_to_render(_spv_in_view(p))

                if not _spv_was_open and _player_iid_spv is not None:
                    _bounds = r.get_instance_bounds(_player_iid_spv)
                    if _bounds is not None:
                        # The bounds come back in VIEW coordinates.
                        _bx, _by, _bz, _br = _bounds
                        _boff = (_frames.offset_between(_spv_set, _spv_view)
                                 if _spv_view is not None else None)
                        _bc = _frames.shifted(TGPoint3(_bx, _by, _bz), _boff)
                        ship_property_viewer.frame_to_bounds(
                            (_bc.x, _bc.y, _bc.z), _br)
                # Take over the frame: solid background, no space scene / bridge.
                r.set_hologram_only_mode(True, (0.0, 0.0, 0.0))
                # Render mode: hologram (default) vs real hull textures.
                r.set_spv_hull_mode(ship_property_viewer.show_hull_texture)
                _cam = ship_property_viewer.camera
                _push_space_camera(r, _spv_in_view(_cam.eye()),
                                   _spv_in_view(_cam.target), _cam.up(),
                                   _cam.fov_y_rad, _cam.near, _cam.far)
                if _player_iid_spv is not None:
                    hull_visibility.hide(_player_iid_spv, "spv")
                    r.set_hologram_ship(_player_iid_spv)
                # Selection-scoped pins: only the selected subsystem's pin
                # renders while one is selected; all render when deselected.
                r.set_subsystem_pins([
                    (_spv_render(_pos), _icon, _hi) for (_pos, _icon, _hi)
                    in ship_property_viewer.subsystem_pins()])
                # Selection-scoped phaser overlay: the SELECTED bank's emitter
                # strip, plus its firing arc only when the Weapon Arcs toggle is
                # on (arc scoped to the selected weapon). Nothing when unselected.
                from engine.ui.phaser_overlay import build_phaser_overlay
                r.set_spv_overlay_beams([
                    dict(_b, emitter=_spv_render(_b["emitter"]),
                         target=_spv_render(_b["target"]))
                    for _b in build_phaser_overlay(
                        player,
                        ship_property_viewer.selected_name(),
                        show_all_arcs=ship_property_viewer.show_weapon_arcs)])
                # Glow regions as orange wireframe cylinders (debug volume
                # pass): the toggle shows every subsystem's; with it off, the
                # selected LIGHT node reveals its own (the subsystem pin's
                # selection drives the damage-radius sphere instead).
                from engine.ui.glow_region_overlay import (
                    build_glow_region_overlay, build_emitter_overlay,
                    build_part_box_overlay,
                )
                _cyls, _boxes = build_glow_region_overlay(
                    player,
                    selected_name=ship_property_viewer.selected_light_name(),
                    show_all=ship_property_viewer.show_glow_regions,
                    pending=ship_property_viewer.pending_light_specs())
                # Selected light EMITTER's wireframe (point/strip/cone),
                # selection-scoped like the glow overlay above — merged
                # additively into the same sphere/cylinder payloads so
                # neither overlay drops the other's wireframes.
                _em_spheres, _em_cyls, _em_cones = build_emitter_overlay(
                    player, ship_property_viewer)
                # Selected MODEL PART's derived box, in magenta — what part
                # severance actually tests against, drawn on the hull so a
                # selection is visible at all. Merged additively into the
                # same boxes payload for the same reason as the emitter
                # wireframes above: a second set_debug_boxes call would
                # replace this one and drop the glow regions.
                #
                # Imported under an alias: the `ship_property_viewer` name in
                # this scope is the PANEL INSTANCE, not the module, and the
                # Model Parts selection is module-level state (the panel
                # reads it the same way, via its own `_spv`).
                from engine.ui import ship_property_viewer as _spv_mod
                _part_boxes = build_part_box_overlay(
                    player,
                    _spv_mod.selected_model_part(),
                    _spv_mod.selected_part_box())
                def _spv_shapes(shapes, key):
                    return [dict(_d, **{key: _spv_render(_d[key])})
                            for _d in shapes]
                r.set_debug_cylinders(_spv_shapes(_cyls + _em_cyls, "center"))
                r.set_debug_boxes(_spv_shapes(_boxes + _part_boxes, "center"))
                r.set_debug_cones(_spv_shapes(_em_cones, "apex"))
                # Selected subsystem's damage-radius volume as a wireframe
                # sphere at its icon (only while a subsystem is selected).
                _sphere = ship_property_viewer.selected_subsystem_sphere()
                r.set_debug_spheres(_spv_shapes(
                    ([_sphere] if _sphere else []) + _em_spheres, "center"))
                # Transform gizmo: three body-frame drag axes at the
                # selected subsystem/light, only while the Transform tool
                # is active and something is selected.
                _gizmo = ship_property_viewer._active_gizmo()
                if _gizmo is not None:
                    ox, oy, oz = _spv_render(_gizmo["origin"])
                    ax, ay, az = _gizmo["axes"]
                    r.set_transform_gizmo((ox, oy, oz), ax, ay, az,
                                          _gizmo["length"], _gizmo["highlight"],
                                          _gizmo.get("handle_kind", 0))
                else:
                    r.clear_transform_gizmo()
                # The gameplay target reticle is hidden while the viewer owns
                # the frame; it returns on close via the else branch below.
                r.clear_target_reticle()
                r.clear_reticle_text()
                _spv_hidden_iid = _player_iid_spv
            else:
                if _spv_was_open:
                    # open → closed: restore + clear once.
                    # (the hull returns through hull_visibility.flush)
                    r.clear_hologram_ship()
                    r.clear_subsystem_pins()
                    r.clear_spv_overlay_beams()
                    r.clear_debug_cylinders()
                    r.clear_debug_boxes()
                    r.clear_debug_spheres()
                    r.clear_debug_cones()
                    r.clear_transform_gizmo()
                    r.set_hologram_only_mode(False, (0.0, 0.0, 0.0))
                    r.set_spv_hull_mode(False)
                    _spv_hidden_iid = None
                _push_space_camera(r, eye, target, up_vec,
                                   director.effective_fov_y_rad,
                                   SCENE_NEAR_GU, SCENE_FAR_GU)
                # Data only -- no mutation here. near/far are positional
                # and NOT interchangeable; see note_camera's docstring.
                manual_aim.note_camera(eye, target, up_vec, director.effective_fov_y_rad,
                                       SCENE_NEAR_GU, SCENE_FAR_GU)
                # Feed the dynamic-light distance gate. Read by next frame's
                # _advance_combat, which runs upstream of this solve.
                _note_camera_eye(eye)
                # Depth of field. The subject is whatever the active
                # cinematic camera names (TorpCameraMode rides a torpedo),
                # else the player's selected target, else nothing — and
                # nothing means blend 0, which makes the host skip the pass
                # entirely. Measured from `eye`, this frame's actual camera
                # position, so a shaken or cutscene camera focuses correctly.
                from engine.cameras import dof as _dof
                _dof_mode = _cc[1] if _cc is not None else None
                # The foreground ramp is sized in PLAYER SHIP RADII, so the
                # hull reads the same on every ship (the chase camera sits at
                # ~1.5x the radius).
                # The foreground ramp spans the player's hull itself, so the
                # whole ship defocuses and the ramp follows the chase camera's
                # zoom. Both inputs come from this frame's real geometry --
                # a guessed camera multiple got the chase distance wrong (1.5x
                # assumed, 2.58x actual) and left the nacelles reading sharp.
                _dof_r = (player.GetRadius()
                          if (player is not None and hasattr(player, "GetRadius"))
                          else None)
                _focus_solver.set_foreground_frame(
                    _dof_r,
                    _dof.subject_distance_gu(eye, player)
                    if player is not None else None)
                _dof_solver_out = _focus_solver.update(
                    _dof.subject_distance_gu(
                        eye, _dof.focus_subject(player, _dof_mode)),
                    _player_dt)
                r.set_dof_params(_dof_solver_out.focus_gu,
                                 _dof_solver_out.blend,
                                 _dof_solver_out.near_strength,
                                 _dof_solver_out.far_strength,
                                 _dof_solver_out.far_ceiling,
                                 _dof_solver_out.max_radius_frac,
                                 _dof_solver_out.near_sharp_gu,
                                 _dof_solver_out.near_full_gu)
                # Reticle is an exterior-view HUD element; in bridge view it
                # would draw over the bridge scene. Also hidden during a
                # cutscene started with bHideReticle (BC's clean cinematic
                # frame) — reticle_hidden() folds in the bHideReticle arg so
                # E1M2's bHideReticle=FALSE cutscenes keep it — and in
                # cinematic mode (F9), which is a clean camera view but NOT
                # a cutscene.
                from engine.appc.top_window import TopWindow_GetTopWindow
                _reticle_top = TopWindow_GetTopWindow()
                if _reticle_visible(
                        is_exterior=view_mode.is_exterior,
                        has_player=player is not None,
                        reticle_hidden=_reticle_top.reticle_hidden(),
                        cinematic_active=_reticle_top.is_cinematic_active()):
                    _push_target_reticle(r, player)
                    # Mirrors the exterior camera set above; the label
                    # projection must use the same frustum as the box.
                    _rcam = _ReticleCam(eye=eye, target=target, up=up_vec,
                                        fov_y_rad=director.effective_fov_y_rad,
                                        near=SCENE_NEAR_GU, far=SCENE_FAR_GU)
                    r.set_reticle_text(build_reticle_text(
                        player, _rcam, (_CEF_VIEW_W, _CEF_VIEW_H)))
                else:
                    r.clear_target_reticle()
                    r.clear_reticle_text()
            _spv_was_open = _spv_open

            frame_profiler.mark("starmap")
            # --- Star map (Helm -> Set Course) ---
            # Runs every frame: the pass is disabled unless the map is open,
            # so a closed map costs one boolean and leaves no scissor rect
            # behind. Drawn into the transparent hole the CEF modal leaves,
            # at the same rect the panel projects its labels and picks into.
            _drive_star_map(star_map_panel, host_io.framebuffer_size(),
                            _CEF_VIEW_H)

            # Everything from here to r.frame() is scene aggregation and the
            # push to the renderer -- lights, backdrops, suns, planets,
            # nebulae, decals, warp VFX, letterbox. It is NOT the star map,
            # and billing it to a phase named "starmap" produced a published
            # claim that a CLOSED modal cost 0.7-1.5 ms. _drive_star_map
            # early-returns when the map is shut; that number was this block.
            frame_profiler.mark("scene_push")

            # Step 5c: drive the viewscreen RTT feed on/off from the realized
            # viewscreen object, and hide the player ship while in bridge view
            # so it doesn't show on its own screen.
            _vs_obj = getattr(controller, "viewscreen_obj", None)
            r.set_viewscreen_enabled(_viewscreen_feed_on(_vs_obj))
            # A runtime bridge swap (QuickBattle RecreatePlayer under a
            # different g_sBridgeType) rebuilds the SDK "bridge" set's objects
            # under a new config name; re-realise it here.
            _reconcile_bridge_config(controller, r)
            # Realize any comm/remote set that appeared after mission load —
            # E6M2's FedOutpostSet_Graff is built lazily at dock time — so its
            # background geometry + characters render on the viewscreen instead
            # of a black void. Idempotent; before the character visibility sync
            # + RTT below.
            with frame_profiler.scope("scene.comm_sets"):
                _realize_comm_sets(controller, r)
            # Reveal/hide comm-set characters per their SDK IsHidden() flag
            # (MissionLib.ViewscreenOn un-hides the hailing one) before the RTT
            # renders the set.
            _sync_comm_character_visibility(controller, r)
            # Before the visibility sync: an SDK teleport into the turbolift
            # (SetLocation("DBL1M") -> SetPosition's SetHidden(1)) must take
            # effect on the same frame it re-poses.
            _sync_bridge_character_station(controller, r)
            _sync_bridge_character_visibility(controller, r)
            # Comm-set feed: if the viewscreen's remote cam belongs to a comm
            # set, render that set into the RTT from its maincamera; otherwise
            # the RTT keeps the forward space view.
            _feed = _active_comm_feed(controller)
            _scene = None
            if _feed is None:
                _scene = _viewscreen_scene_feed(player, director.fov_y_rad,
                                                dt=_player_dt)
            else:
                # Hailing: the scene feed is not called, so drop its smoothed
                # distance; the next target view re-fits from scratch.
                _VS_ZOOM_SMOOTHER.reset()
            _vs_src = _select_viewscreen_source(r, _feed, _scene)
            _push_viewscreen_target(
                r, _scene, session.ship_instances if session is not None else None)
            drive_viewscreen_bars(
                r, player,
                _viewscreen_feed_target(player) if _vs_src == "scene" else None)
            if _vs_src == "comm":
                _set_id, _cam = _feed
                # Frame the comm set by the camera's AUTHORED orientation (the
                # faithful NiCamera shot, or the D/E explicit angle-axis pose).
                # Aim-at-room-centre survives only as a degenerate-orientation
                # fallback inside _comm_feed_view: a 0-arg bounds getter over the
                # set's first comm instance.
                def _comm_bounds(_set_id=_set_id):
                    _set_name = next((n for n, i in controller.comm_set_ids.items()
                                      if i == _set_id), None)
                    _iids = controller.comm_instances_by_set.get(_set_name, [])
                    if not _iids:
                        return None
                    try:
                        return r.get_instance_bounds(_iids[0])
                    except Exception as _e:
                        dev_mode.log_swallowed("comm get_instance_bounds", _e)
                        return None
                _eye, _tgt, _up, _fov, _near, _far = _comm_feed_view(
                    _cam, _comm_bounds)
                r.set_viewscreen_comm_source(_set_id, _eye, _tgt, _up,
                                             _fov, _near, _far)
            # Static overlay + ViewOn/ViewOff brightness fade (SDK-driven).
            _vs_ramp = getattr(controller, "_viewscreen_brightness_ramp", None)
            if _vs_ramp is None:
                _vs_ramp = ViewscreenBrightnessRamp()
                controller._viewscreen_brightness_ramp = _vs_ramp
            drive_viewscreen_static_and_brightness(
                r, controller, _vs_ramp, _player_dt)
            _player_iid_vs = (session.ship_instances.get(player)
                              if session is not None and player is not None else None)
            # Use the EFFECTIVE bridge state (same predicate as the bridge
            # render pass): while an in-space cutscene camera owns the frame the
            # player ship IS the subject of the shot and must render, even though
            # the player is on the bridge in state. Without this the hide-on-
            # bridge (so the ship doesn't show on its own viewscreen) leaves the
            # cutscene exterior empty — the ship you're watching is invisible.
            _apply_bridge_player_visibility(
                r, _player_iid_vs,
                is_bridge=view_mode.is_bridge and _cc is None, spv_open=_spv_open,
                scope_hidden=(session is not None
                              and _player_iid_vs in session.scope_hidden))

            # Audio listener (skipped while paused — silence the rumble).
            if not pause.sim_frozen:
                # Compute audio listener forward from (eye → target).
                _fx0 = target[0] - eye[0]
                _fy0 = target[1] - eye[1]
                _fz0 = target[2] - eye[2]
                _flen = _math.sqrt(_fx0*_fx0 + _fy0*_fy0 + _fz0*_fz0) or 1.0
                tick_audio(
                    camera_position=eye,
                    camera_forward=(_fx0/_flen, _fy0/_flen, _fz0/_flen),
                    camera_up=up_vec,
                    dt=_player_dt,
                    source_dt=_frame_game_dt,
                    player=player,
                )
            else:
                _pump_music_paused(min(max(_wall_dt, 0.0), MAX_FRAME_DT))

            active_set = _resolve_active_set(player)

            if not pause.sim_frozen:
                _update_ui_for_tick(player, view_mode, session, active_set)

            ambient, directionals = _aggregate_lights(active_set, player)
            if _nebula_thunder is not None and r.nebula_lightning_enabled():
                flashes = _nebula_thunder.active_flashes()
                if flashes:
                    thunder = [((f.dir[0], f.dir[1], f.dir[2]),
                                (f.color[0] * f.intensity, f.color[1] * f.intensity,
                                 f.color[2] * f.intensity)) for f in flashes]
                    keep = max(0, 4 - len(thunder))
                    directionals = list(directionals)[:keep] + thunder[:4]
            # Dev-only SPV fill; a no-op (same objects) when it is closed.
            ambient, directionals = _spv_frame_lighting(
                ambient, directionals, _spv_open)
            r.set_lighting(ambient, directionals)

            bridge_ambient, bridge_directionals = _aggregate_bridge_lights()
            # Alert-level bridge brightness (engine.bridge_lighting): sent as a
            # separate scale, not baked into the ambient, so the comm-set
            # viewscreen feed — another ship's room — keeps constant brightness.
            # The Bridge Editor's state tab previews an alert (spec §12.2).
            _bridge_preview = getattr(bridge_emitters, "preview_alert", lambda: None)()
            # The bridge's own room light wins (a bridge with lights defaults
            # to 0, Mark 2026-10-12); else the per-state default.
            _bridge_rt = getattr(controller, "bridge_runtime", None)
            r.set_bridge_ambient_scale(_bridge_lighting.bridge_ambient_scale(
                player, _bridge_preview,
                _bridge_rt.ambient_scale if _bridge_rt is not None else None))
            r.set_bridge_lighting(bridge_ambient, bridge_directionals)
            # Bridge reflection-probe cross-fade (spec 2026-10-17 §4.2): the
            # renderer fades the base weights over 0.5 s, frozen under pause
            # (_bridge_dt derives from the paused-aware _player_dt). The probes
            # are only recaptured on load/edit (BridgeRuntime), never per
            # frame — this just blends between the existing captures.
            _bridge_alert_level = _bridge_effective_alert(
                _bridge_alert_level_of(player), bridge_emitters)
            _bridge_dt = _bridge_clock_dt(
                bridge_emitters, _player_dt, min(max(_wall_dt, 0.0), MAX_FRAME_DT))
            # Emissive sibling maps: the alert-level variant (task 17), every
            # frame, beside the ambient scale (a hard switch, no fade).
            host_io.set_bridge_alert_level(_bridge_alert_level)
            host_io.set_bridge_probe_state(_bridge_alert_level, _bridge_dt)
            if _bridge_alert_level != _bridge_probe_alert_last[0]:
                _bridge_probe_alert_last[0] = _bridge_alert_level
                controller.bridge_runtime.on_alert(_bridge_alert_level)
            # Emitter profiles (spec 2026-10-08-bridge-emitters §11.3): pulses
            # and alert fades on the bridge clock, frozen under pause.
            controller.bridge_runtime.tick(_bridge_dt)
            # BC's NiFlipController observes *game time*, not wall time
            # — controllers advance with g_kTimerManager (which the
            # original engine scaled, instrumentation Q3). Feeding wall
            # time made the LCARS animation play noticeably faster than
            # in stock BC; game time matches the original cadence.
            # The Bridge Editor freezes game time; its preview clock keeps
            # the panels playing while it is open (_bridge_texture_time).
            r.set_bridge_wall_time(_bridge_texture_time(
                _bridge_texture_offset, App.g_kUtopiaModule.GetGameTime(),
                bridge_emitters, _bridge_dt))

            # Age every ship's persistent damage-decal ring on the same game
            # clock used for decal birth_time (engine.appc.damage_decals).
            # damage_decals_tick is a REQUIRED renderer binding (validated at
            # boot), so it is always present — no guard needed.
            r.damage_decals_tick(App.g_kUtopiaModule.GetGameTime())

            # Warp-VFX (Stage 2 — ST dust streak): tick the animator on the GAME
            # clock (App.g_kUtopiaModule.GetGameTime() == g_kTimerManager.get_time(),
            # the SAME clock the WarpSequence's TGSequence delay runs on, so the
            # transit visuals line up with the set swap), then feed the dust pass
            # (streak/flash/travel) and apply the cinematic ship turn. The speed
            # sensation comes from the DUST streaking along travel_dir — the
            # backdrops and local suns/planets aggregate normally (off-parity:
            # non-warp rendering is byte-identical when is_active() is False).
            # The player's in-system-warp DASH (engine/dash_vfx.py, spec §4)
            # ticks on the same game clock, independently of whether the
            # tunnel is running -- the two are mutually exclusive in play,
            # but neither's push may zero the other's channel out from under
            # it, hence _combined_flash_intensity below.
            from engine import dash_vfx as _dvx
            _dv = _dvx.get()
            _dv.tick(App.g_kUtopiaModule.GetGameTime())
            r.set_dash_intensity(_dv.dash_intensity())
            _dash_flash = _dv.flash_intensity()

            from engine import warp_vfx as _wv
            _w = _wv.get()
            if _w.is_active():
                _w.tick(App.g_kUtopiaModule.GetGameTime())
                r.set_warp_streak_intensity(_w.streak_intensity())
                r.set_warp_flash_intensity(
                    _combined_flash_intensity(_w.flash_intensity(), _dash_flash))
                r.set_warp_travel_dir(_w.travel_dir())
                # Cinematic turn onto the warp heading — but NOT during the exit
                # decel: after arrival the placement owns the ship's orientation,
                # so forcing the warp heading would mis-aim the arrived ship.
                if player is not None and _w.phase() != "exit":
                    _warp_apply_turn(player, _w.turn_fraction(), _w.travel_dir())
                # Ship-speed profile (engine/warp_vfx.ship_speed): cruise at
                # impulse-5 while aligning, ramp up to in-system warp in the last
                # 1s before the burst flash, hold ~still (camera-wise) through the
                # blacked-out transit, then glide warp->0 over 2s as the new
                # system appears. Driven via the _PlayerControl override.
                if player is not None:
                    _nom, _wsp = _warp_phase_speeds(player)
                    player_control._warp_speed_override = _w.ship_speed(_nom, _wsp)
            else:
                r.set_warp_streak_intensity(0.0)
                r.set_warp_flash_intensity(
                    _combined_flash_intensity(0.0, _dash_flash))
                _warp_clear_turn()
                player_control._warp_speed_override = None

            # During warp (streak > 0) the LOCAL system is gone (suns + local
            # objects torn down at burst), but the deep-space procedural sky
            # stays — and flies. We re-project it each frame from a vantage that
            # advances along the warp heading (_warp_transit_backdrops), so the
            # distant clusters and nebulae stream past: "moving through the
            # galaxy". During the align beat (active but streak 0) the real
            # system is still shown normally.
            _warp_streaking = _w.is_active() and _w.streak_intensity() > 0.0
            if _warp_streaking:
                backdrops = _warp_transit_backdrops(_w)
            else:
                backdrops = _aggregate_backdrops(active_set)
                # Procedural sky off: `backdrops` IS the authored starbox, so
                # remember it for the next transit to hold static. The source
                # set's render instances are torn down at burst (the set
                # itself stands), so this is the last chance to see it.
                if not r.procedural_sky_enabled():
                    _note_static_backdrops(backdrops)
            r.set_backdrops(backdrops)

            # In-warp lighting: the system's sun is gone (torn down at burst), so
            # replace the earlier set_lighting() with a cool warp-tunnel key from
            # ahead. Overrides this frame's lighting only while streaking.
            if _warp_streaking:
                _wamb, _wdirs = _warp_transit_lighting(
                    _w.travel_dir(), _w.streak_intensity())
                r.set_lighting(_wamb, _wdirs)

            # Suns, dust planets, nebulae, godrays, discharges, the wake and
            # lens flares -- in render space (the origin was set above).
            suns, planets, lens_flares = _push_environment_feeds(
                r, active_set, _warp_streaking, player=player)

            _cloak_fracs = _push_cloak_refraction(r, session, player)
            _push_running_lights(r, session,
                preview_iids=(ship_property_viewer.running_light_preview_iids()
                          if _spv_open else ()),
                cloak_fracs=_cloak_fracs)

            _pump_letterbox(r, _letterbox_anim, _player_dt)

            if verbose and ticks == 0:
                print(f"[host_loop] tick 0 camera eye={eye} target={target}", flush=True)
                print(f"[host_loop] tick 0 lighting ambient={ambient} "
                      f"directionals={directionals}", flush=True)
                print(f"[host_loop] tick 0 backdrops: "
                      f"{len(backdrops)} layer(s)", flush=True)
                print(f"[host_loop] tick 0 suns: {len(suns)} sun(s)", flush=True)
                print(f"[host_loop] tick 0 dust planets: "
                      f"{len(planets)} planet(s)", flush=True)
                print(f"[host_loop] tick 0 lens flares: "
                      f"{len(lens_flares)} flare(s)", flush=True)

            # One decision for every ship-hull hide this frame (spec §7).
            hull_visibility.flush(
                r, session.ship_instances.values() if session is not None else (),
                session.scope_hidden if session is not None else ())
            frame_profiler.mark("r.frame")
            r.frame()
            if _notice_ended_at is not None:
                import time as _time
                print("[boot-notice] first game frame %.2f s after the notice "
                      "ended" % (_time.monotonic() - _notice_ended_at),
                      file=sys.stderr, flush=True)
                _notice_ended_at = None
            if motion_trace.enabled():
                _mt_interp = _frame_ctx.interp_player
                motion_trace.record(
                    t_start=_now, frame_dt=_frame_dt,
                    ticks=_sim_ticks_this_frame, alpha=_interp_alpha,
                    interp=_mt_interp,
                    ai=(player is not None and player.GetAI() is not None),
                    cutscene=_cc is not None,
                    handover=host_io.interp_handover_active(),
                    live=(player.GetWorldLocation()
                          if player is not None else None),
                    drawn=(_player_interp_pose[0]
                           if _player_interp_pose is not None else None),
                    eye=locals().get("eye"), target=locals().get("target"))
            # Close the frame timeline. Deliberately AFTER r.frame(), so the
            # "r.frame" phase carries the whole render call and the loop total
            # is the real wall-clock cost of one iteration.
            frame_profiler.end_frame()
            frame_profiler.maybe_log_spike(
                context=lambda: _spike_context(session, _warp_streaking))
            if frame_profiler.should_report():
                frame_profiler.print_report()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            # A dev mission may ask to end the run (felix_destroy, after the
            # first ship death); see engine/dev_scripted_run.py.
            if dev_mode.is_enabled() and dev_scripted_run.tick_quit_request(
                    _player_dt, log=_scripted_log):
                break
            if _scripted_run is not None:
                from engine.appc.top_window import TopWindow_GetTopWindow
                if _scripted_run.tick(
                        _player_dt,
                        TopWindow_GetTopWindow().IsCutsceneMode(),
                        _scripted_destroy,
                        log=_scripted_log,
                        force_view=_scripted_view,
                        screenshot=r.request_frame_png):
                    break

        # Final report while the window (and therefore the GL context and the
        # swap-interval reading) still exists -- the teardown below destroys
        # it, and a report taken after that would say 'swap interval unknown'
        # about a capture whose whole point was that it ran uncapped.
        if frame_profiler.is_enabled():
            frame_profiler.print_report()

        gc_freeze.thaw()
        if controller.session is not None:
            controller.session.teardown(r)
    finally:
        gc_freeze.thaw()
        # Its gc.callbacks hook must not outlive run(); a later run() arms
        # again.
        gc_freeze.disarm()
        from engine.core import mission_change as _mission_change
        _mission_change.configure(on_changed=None)
        # The warp hooks close over this controller too; left installed they
        # outlive it (a stale starbase line-of-sight hook refused every later
        # warp near Starbase 12). The preload_* hooks default to None, and a
        # preload still running holds this controller and renderer too.
        from engine.appc import warp as _warp_hooks, warp_gates as _gate_hooks
        _warp_hooks.configure_warp_hooks(realize=None, teardown=None)
        from engine import warp_preload as _warp_preload
        _warp_preload.end()
        _warp_hooks.configure_warp_vfx(start=None, stop=None, enabled=None,
                                       vantage_of=None)
        _gate_hooks.configure_gate_hooks(ray_collide=None)
        # The weapons-panel redraw hook closes over the HUD registry and
        # through it the controller and session; clear it with the rest.
        from engine.appc import weapon_config as _weapon_config
        _weapon_config.on_change = None
        # Likewise the bridge controllers registered "for the lifetime of
        # run()": a leaked walk controller makes a later headless MoveTo wait
        # on a renderer that is gone, stalling any sequence behind it.
        from engine import (bridge_camera_watch, bridge_character_anim,
                            bridge_character_walk, bridge_cutscene)
        for _mod in (bridge_cutscene, bridge_character_anim,
                     bridge_character_walk, bridge_camera_watch):
            _mod.clear_controller()
        # The Quick Battle setup panel registers itself as the spawn
        # provider, and the loader registers a radius seeder, for "the
        # lifetime of run()" -- same leaked-hook risk as the warp hooks
        # above: left installed, they close over a dead panel/controller.
        from engine.quickbattle import spawn as _qb_spawn
        _qb_spawn.set_provider(None)
        _qb_spawn.set_radius_fn(None)
        from engine.quickbattle import late_arrivals as _qb_late
        _qb_late.reset()
        from engine.quickbattle import battle_end as _qb_end
        _qb_end.reset()
        from engine.ui import target_markers as _target_markers
        _target_markers.clear()
        from engine.appc import warp_state as _warp_state
        _warp_state.set_radius_seeder(None)
        from engine.appc import pose_sink as _pose_sink
        _pose_sink.reset()
        from engine import bridge_selection as _bs
        _bs.set_player_type_resolver(None)
        shutdown_audio()
        r.cef_shutdown()  # tear down CEF while GL context still alive
        r.shutdown()

    return 0
