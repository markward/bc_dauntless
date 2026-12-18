"""One side of a render A/B run (tools/render_ab.py starts it with pytest
inside a source tree: the base tree or HEAD). Skips unless RENDER_AB_OUT is
set.

RENDER_AB_SCENE is a JSON scene spec from tools/render_ab.py: the mission,
how many frames to run, the frames to capture and the actions to take before
given frames. The real host loop runs the mission headless
(`host_loop.run(mission, max_ticks=frames)`); this file only wraps
`engine.renderer`'s module functions, which both trees have:

  - `frame`: before frame N runs any action due at N and, at a capture frame,
    `request_frame_png(<out>/frame_NNNNN.png)`; after it, `wait_for_render()`
    when the tree has it (HEAD; the base draws inside frame());
  - `minors_drain_contacts` / `rockfield_drain_contacts`: what the game's own
    drains returned, recorded under the frame being built. The game still
    gets every contact: the wrapper only records.

Writes contacts.json ({frame: {stream: [record, ...]}}, non-empty only) and
meta.json beside the PNGs. Imports nothing from tests/helpers, so it runs in
an older base tree."""
import json
import os
import random

import pytest

PNG = "frame_%05d.png"

# RENDER_AB_THREADED=1 (tools/render_ab.py --head-threaded, HEAD only): the
# tree's conftest forces DAUNTLESS_RENDER_INLINE=1 for every test not marked
# render_threaded, so the marker is what lets this child draw threaded. Read
# at import, which pytest's collection does in the child's own process. A
# base tree's conftest knows no such marker: harmless, base is never asked.
THREADED = os.environ.get("RENDER_AB_THREADED") == "1"
pytestmark = [pytest.mark.render_threaded] if THREADED else []


def _player():
    import App
    p = App.Game_GetCurrentPlayer()
    if p is None:
        raise RuntimeError("render A/B action: no player ship")
    return p


def _exterior():
    import App
    App.TopWindow_GetTopWindow().ForceTacticalVisible()


def _target_first_other():
    """Target the first other ship, by name, in the player's set: the bridge
    viewscreen then frames it (host_loop._viewscreen_scene_feed)."""
    import App
    player = _player()
    names = sorted(o.GetName()
                   for o in player.GetContainingSet().GetClassObjectList(
                       App.CT_SHIP)
                   if o.GetName() != player.GetName()
                   and type(o).__name__ != "RockClass")
    if not names:
        raise RuntimeError("render A/B action: no other ship to target")
    player.SetTarget(names[0])


def _fly_forward():
    """The SDK's own GoForward AI at full impulse: an AI-flown player is not
    held by the helm's throttle (0 at mission start)."""
    import App
    player = _player()
    ai = App.PlainAI_Create(player, "RenderABFly")
    ai.SetScriptModule("GoForward")
    ai.GetScriptInstance().SetImpulse(1.0)
    player.SetAI(ai)


def _open_spv():
    """The pause menu's own "Ship Property Viewer" row handler (registered
    by host_loop.run under developer mode)."""
    from engine import dev_mode
    for label, handler in dev_mode.dev_pause_menu_entries():
        if label == "Ship Property Viewer":
            handler()
            return
    raise RuntimeError("render A/B action: no Ship Property Viewer entry "
                       "(developer mode off?)")


ACTIONS = {
    "exterior": _exterior,
    "target_first_other": _target_first_other,
    "fly_forward": _fly_forward,
    "open_spv": _open_spv,
}


def _record(contacts, frame, stream, got):
    if got:
        contacts.setdefault(str(frame), {}).setdefault(stream, []).extend(
            json.loads(json.dumps(list(got))))


def test_child(monkeypatch):
    out = os.environ.get("RENDER_AB_OUT")
    if not out:
        pytest.skip("only runs as a render A/B child")
    spec = json.loads(os.environ["RENDER_AB_SCENE"])
    unknown = [a for _f, a in spec["actions"] if a not in ACTIONS]
    if unknown:
        pytest.fail("unknown render A/B action(s): %s" % unknown)

    import _dauntless_host as h
    from engine import host_loop as hl
    from engine import renderer as r

    monkeypatch.setattr(h, "developer_mode", bool(spec["developer"]),
                        raising=False)
    random.seed(0)
    # The SDK AI draws from App.g_kSystemWrapper.GetRandomNumber, which reads
    # the C game stream; unseeded, it seeds itself from std::random_device
    # (game_rng.cc), so every combat run fought a different battle.
    import App
    App.g_kSystemWrapper.SetRandomSeed(0)

    captures = set(spec["captures"])
    due = {}
    for f, a in spec["actions"]:
        due.setdefault(int(f), []).append(a)
    threaded = os.environ.get("RENDER_AB_THREADED") == "1"
    state = {"frame": 0, "captured": [], "acted": []}
    contacts = {}

    real_frame = r.frame
    real_minors = r.minors_drain_contacts
    real_rockfield = r.rockfield_drain_contacts

    def frame():
        n = state["frame"]
        if threaded and n == 0:
            # The render timer, for the proof below that the run drew on
            # the render thread (CPU only: GPU timing would stall it).
            h.profiler_set_gpu_enabled(False)
            h.profiler_set_enabled(True)
        for a in due.get(n, ()):
            ACTIONS[a]()
            state["acted"].append([n, a])
        if n in captures:
            r.request_frame_png(os.path.join(out, PNG % n))
            state["captured"].append(n)
        real_frame()
        wait = getattr(h, "wait_for_render", None)
        if wait is not None:
            wait()
        state["frame"] = n + 1

    def minors():
        got = real_minors()
        _record(contacts, state["frame"], "minors", got)
        return got

    def rockfield():
        got = real_rockfield()
        _record(contacts, state["frame"], "rockfield", got)
        return got

    monkeypatch.setattr(r, "frame", frame)
    monkeypatch.setattr(r, "minors_drain_contacts", minors)
    monkeypatch.setattr(r, "rockfield_drain_contacts", rockfield)

    rc = hl.run(spec["mission"], max_ticks=int(spec["frames"]))
    # Only the render thread's loop enters render.wait_packet; the timer
    # reads itself after run()'s shutdown stopped the thread.
    drew_threaded = None
    if threaded:
        drew_threaded = "render.wait_packet" in {
            s["name"] for s in h.profiler_scopes("render")}
        h.profiler_set_enabled(False)

    with open(os.path.join(out, "contacts.json"), "w") as f:
        json.dump(contacts, f, sort_keys=True)
    with open(os.path.join(out, "meta.json"), "w") as f:
        json.dump({"rc": rc, "frames": state["frame"],
                   "captured": state["captured"], "acted": state["acted"],
                   "threaded": drew_threaded}, f, sort_keys=True)
    assert rc == 0, "host_loop.run returned %r" % rc
    if threaded:
        assert drew_threaded, (
            "asked to draw threaded, but the render timer has no "
            "render.wait_packet row: the run drew inline")
    missed = sorted(captures - set(state["captured"]))
    assert not missed, "the run ended before capture frame(s) %s" % missed
