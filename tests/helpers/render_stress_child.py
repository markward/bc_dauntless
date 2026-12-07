"""The render-thread stress run's child (tests/host/test_render_thread_stress.py
starts it with pytest, in a fresh process). Skips unless RENDER_STRESS_OUT is
set.

RENDER_STRESS_SPEC (JSON) sets the run: frames, seed, max_sleep_ms,
reload_every, reload_ships, ships. The real host loop runs combat_stress
headless and threaded (`host_loop.run(mission, max_ticks=frames)`); this file
only wraps `engine.renderer.frame`:

  - before each frame, main sleeps a seeded random 0..max_sleep_ms, so main
    and the render thread meet at every relative phase;
  - every `reload_every` frames (after the frame that reaches it, except
    the run's last, after which nothing would drain it):
      * a mission swap through the game's own path
        (HostController.swap_mission, drained at the next tick): the
        outgoing session's teardown destroys every render instance,
        reset_mission_state(renderer) runs, and combat_stress loads again
        with `reload_ships` ships (DAUNTLESS_COMBAT_SHIPS, read at load);
        the swap after alternates back to `ships`, so the scene keeps
        reloading between the busy and the reload size;
      * one model cycle: load_model of a model the scene has not loaded
        (a different High-LOD base or ship NIF each time), an instance of it
        drawn for the frames until the next one, then destroyed.
    There is no Python binding that evicts a model from the host's model
    table (g_loaded_models is cleared only by init/shutdown), so the cycle's
    "evict" is the instance's destruction: the packets stop holding the
    model and its GPU upload raced the draw that first named it.

The frame clock is stepped 1/60 s per call, so every frame runs about one
sim tick whatever the wall time. Writes RENDER_STRESS_OUT (JSON): frames,
reloads, model cycles, the render side's checksum counts, whether the draw
ran on the render thread (its render.wait_packet row), scene samples, wall
time, and the exception (None when the run finished).
"""
import json
import os
import random
import time
import traceback
from pathlib import Path

import pytest

MISSION = "engine.dev_missions.combat_stress"


def _cycle_models():
    """High-LOD base and ship NIFs, sorted, minus the classes the mission
    flies (combat_stress loads those already)."""
    from engine import paths
    flown = {"sovereign", "akira", "galaxy", "nebula", "birdofprey",
             "vorcha", "galor", "keldon", "warbird"}
    root = paths.game_root() / "data" / "Models"
    out = []
    for sub in ("Bases", "Ships"):
        for nif in sorted((root / sub).glob("*/*")):
            stem = nif.stem.lower()
            if nif.suffix.lower() != ".nif" or nif.parent.name.lower() in flown:
                continue
            if stem.endswith(("med", "low", "_vox")) or stem != nif.parent.name.lower():
                continue
            out.append(nif)
    return out


# Its own pytest session would otherwise draw inline (tests/conftest.py).
@pytest.mark.render_threaded
def test_child(monkeypatch):
    out = os.environ.get("RENDER_STRESS_OUT")
    if not out:
        pytest.skip("only runs as the render-thread stress child")
    spec = json.loads(os.environ["RENDER_STRESS_SPEC"])

    import _dauntless_host as h
    from engine import host_loop as hl
    from engine import renderer as r

    random.seed(spec["seed"])
    import App
    App.g_kSystemWrapper.SetRandomSeed(spec["seed"])
    rng = random.Random(spec["seed"])

    controllers = []
    real_init = hl.HostController.__init__

    def init(self, *a, **k):
        real_init(self, *a, **k)
        controllers.append(self)
    monkeypatch.setattr(hl.HostController, "__init__", init)

    now = [1000.0]

    def clock():
        now[0] += 1.0 / 60.0
        return now[0]
    monkeypatch.setattr(hl, "_frame_clock", clock)

    models = _cycle_models()
    models_root = models[0].parents[2] if models else None
    state = {"frame": 0, "reloads": 0, "cycles": 0, "cycle_iid": None,
             "exception": None, "reload_s": 0.0}
    real_frame = r.frame

    def model_cycle():
        if state["cycle_iid"] is not None:
            r.destroy_instance(state["cycle_iid"])
            state["cycle_iid"] = None
        if not models:
            return
        nif = models[state["cycles"] % len(models)]
        search = [str(nif.parent / "High"), str(nif.parent),
                  str(models_root / "SharedTextures" / "High"),
                  str(models_root / "SharedTextures")]
        handle = r.load_model(str(nif), search)
        iid = r.create_instance(handle)
        # In front of nothing in particular: the draw names it either way.
        r.set_world_transform(iid, [1.0, 0.0, 0.0, 0.0,
                                    0.0, 1.0, 0.0, 0.0,
                                    0.0, 0.0, 1.0, 0.0,
                                    0.0, 0.0, 0.0, 1.0])
        state["cycle_iid"] = iid
        state["cycles"] += 1

    samples = []

    def sample(n):
        """What the scene was at frame n: live ships, and the hulls the
        draw that retired last submitted (main's mirror, a frame behind)."""
        from engine.appc.ship_iter import iter_ships
        alive = sum(1 for s in iter_ships() if not s.IsDead())
        hs = h.hull_stats()
        samples.append([n, alive, hs["opaque_instances"], hs["opaque_mesh_draws"]])

    def frame():
        if state["frame"] == 0:
            # The render timer, for the proof below that the run was
            # threaded (CPU only: GPU timing would stall the thread).
            h.profiler_set_gpu_enabled(False)
            h.profiler_set_enabled(True)
        time.sleep(rng.uniform(0.0, spec["max_sleep_ms"]) / 1000.0)
        real_frame()
        state["frame"] += 1
        n = state["frame"]
        if n % 250 == 0:
            sample(n)
        if n % spec["reload_every"] == 0 and n < spec["frames"]:
            ships = spec["reload_ships"] if state["reloads"] % 2 == 0 else spec["ships"]
            os.environ["DAUNTLESS_COMBAT_SHIPS"] = str(ships)
            controllers[-1].swap_mission(MISSION)
            state["reloads"] += 1
            model_cycle()
    monkeypatch.setattr(r, "frame", frame)

    t0 = time.perf_counter()
    rc = None
    try:
        rc = hl.run(MISSION, max_ticks=int(spec["frames"]))
    except BaseException as e:  # noqa: BLE001 - reported, then re-raised
        state["exception"] = "%s: %s\n%s" % (type(e).__name__, e,
                                             traceback.format_exc())
    wall = time.perf_counter() - t0
    # host_loop.run's finally shut the host down; the counts outlive it, and
    # the render timer reads itself once the thread has stopped. Only the
    # render thread's loop enters render.wait_packet: a run that drew inline
    # (DAUNTLESS_RENDER_INLINE=1 leaking in) would compare every packet with
    # itself on one thread and prove nothing.
    rf = h.profiler_frame("render")
    threaded = "render.wait_packet" in {s["name"] for s in h.profiler_scopes("render")}
    h.profiler_set_enabled(False)
    result = {
        "rc": rc, "frames": state["frame"], "reloads": state["reloads"],
        "model_cycles": state["cycles"], "wall_s": round(wall, 1),
        "checksum_checked": rf["checksum_checked"],
        "checksum_mismatch": rf["checksum_mismatch"],
        "checksum_mismatch_during_draw": rf["checksum_mismatch_during_draw"],
        "exception": state["exception"],
        "threaded": threaded,
        # [frame, live ships, opaque hull instances, opaque mesh draws]
        "samples": samples,
    }
    Path(out).write_text(json.dumps(result, sort_keys=True))
    assert state["exception"] is None, state["exception"]
    assert rc == 0, "host_loop.run returned %r" % rc
