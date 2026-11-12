"""The bit-exact differential of the native render feed's cloak and
running-light items (native App layer, Stage 2, Task 4; spec docs/
superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md §4).

``run(scene, frames)`` runs ONE world in lockstep: both items only read the
world (their outputs are renderer calls and hull_visibility reasons), so
per frame the scene's beat moves the world, then

* the REFERENCE arm runs the frozen oracle
  (tests/helpers/render_feed_oracle.push_cloak_refraction, then
  push_running_lights), and
* the NATIVE arm runs ``host_loop._push_cloak_refraction`` and
  ``_push_running_lights`` as the host frame calls them (the cloak item's
  fractions handed to the running lights),

each on a fresh recording renderer and a fresh hull_visibility frame. It
compares, bitwise (floats by ``float.hex``), every renderer call in order
and the hull_visibility reasons each arm left. It returns the first
difference as a string, or None.

Each frame it also checks the native arm actually ran natively: every ship
the native arm sent through an item is counted native
(``native_render_feed.counts()``), unless the scene expects Python ships.
"""
from __future__ import annotations

import contextlib

import App

from engine import host_loop, hull_visibility
from engine.appc import native_render_feed
from tests.helpers import render_feed_oracle as oracle

DT = 1.0 / 60.0


class Scene:
    """`session` is a host-loop-shaped session (ship_instances,
    ship_running_lights, ship_running_light_specs, scope_hidden); `player`
    the player ship or None; `beat(frame)` moves the world before the
    frame; `hides(frame)` records the frame's other hull_visibility reasons
    (warp, bridge, spv), run in both arms after their begin_frame;
    `t0` the game time of frame 0."""

    def __init__(self, session, player=None, beat=None, hides=None,
                 t0=100.0, preview_iids=()):
        self.session = session
        self.player = player
        self.beat = beat
        self.hides = hides
        self.t0 = t0
        self.preview_iids = tuple(preview_iids)


class Recorder:
    """The renderer surface both items call, recorded in order."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("set_"):
            return lambda *a: self.calls.append((name, _enc(a)))
        raise AttributeError(name)


def _enc(v):
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, float):
        return ("f", v.hex())
    if isinstance(v, int):
        return ("i", v)
    if isinstance(v, (list, tuple)):
        return tuple(_enc(x) for x in v)
    if isinstance(v, (set, frozenset)):
        return ("set", tuple(sorted(_enc(x) for x in v)))
    return ("r", repr(v))


@contextlib.contextmanager
def _game_time(t):
    um = App.g_kUtopiaModule
    had = "GetGameTime" in um.__dict__
    old = um.__dict__.get("GetGameTime")
    um.GetGameTime = lambda: t
    try:
        yield
    finally:
        if had:
            um.GetGameTime = old
        else:
            del um.GetGameTime


def _reasons():
    return tuple(sorted((iid, tuple(sorted(rs)))
                        for iid, rs in hull_visibility._reasons.items()))


def _arm(scene, frame, native):
    r = Recorder()
    hull_visibility.begin_frame()
    if scene.hides is not None:
        scene.hides(frame)
    if native:
        fracs = host_loop._push_cloak_refraction(r, scene.session,
                                                 scene.player)
        host_loop._push_running_lights(r, scene.session,
                                       preview_iids=scene.preview_iids,
                                       cloak_fracs=fracs)
    else:
        oracle.push_cloak_refraction(r, scene.session, scene.player)
        oracle.push_running_lights(r, scene.session,
                                   preview_iids=scene.preview_iids)
    return r.calls, _reasons()


def run(scene, frames, expect_python=0):
    """None, or the first difference. `expect_python`: how many (ship,
    item) visits per frame the scene expects on the Python path."""
    for frame in range(frames):
        if scene.beat is not None:
            scene.beat(frame)
        with _game_time(scene.t0 + frame * DT):
            ref = _arm(scene, frame, native=False)
            native_render_feed.reset_counts()
            got = _arm(scene, frame, native=True)
        if ref != got:
            return _first_difference(frame, ref, got)
        c = native_render_feed.counts()
        py = c["cloak"]["python_ships"] + c["running_lights"]["python_ships"]
        nat = c["cloak"]["native_ships"] + c["running_lights"]["native_ships"]
        if py != expect_python:
            return "frame %d: %d Python visits, expected %d (%r)" % (
                frame, py, expect_python, c)
        if nat == 0:
            return "frame %d: no ship ran natively (%r)" % (frame, c)
    return None


def _first_difference(frame, ref, got):
    rc, rr = ref
    gc, gr = got
    if rr != gr:
        return "frame %d: hull reasons differ\n  ref %r\n  got %r" % (
            frame, rr, gr)
    for i, (a, b) in enumerate(zip(rc, gc)):
        if a != b:
            return "frame %d call %d differs\n  ref %r\n  got %r" % (
                frame, i, a, b)
    return "frame %d: call counts differ (%d vs %d)\n  ref %r\n  got %r" % (
        frame, len(rc), len(gc), rc, gc)
