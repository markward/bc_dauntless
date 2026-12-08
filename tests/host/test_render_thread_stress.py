"""The render thread under stress (render-thread spec §7 stage 5).

DAUNTLESS_RENDER_CHECKSUM=1 (read once at init) has build_packet record an
FNV-1a 64 checksum of the packet's draw records on main and render_packet
recompute it on the render thread, over the world it is about to draw,
before it draws (native/src/host/packet_checksum.h). A packet whose records
changed in between -- something main wrote while the render thread held the
packet -- counts in profiler_frame("render")["checksum_mismatch"];
"checksum_checked" counts the packets compared.

The stress run drives the real host loop (engine.host_loop.run) on the
64-ship combat_stress scene, threaded and headless, in a pytest child
process (tests/helpers/render_stress_child.py) so a hang or an abort fails
this test, not the run. Each test sets the environment it needs, so they run
threaded whatever the suite's default.
"""
import json
import os
import subprocess
import sys
import textwrap

import pytest

pytest.importorskip("_dauntless_host")

from engine import paths  # noqa: E402

# Its subject is the render thread: never the suite's inline default.
pytestmark = pytest.mark.render_threaded

ROOT = paths.PROJECT_ROOT
CHILD = "tests/helpers/render_stress_child.py::test_child"

#: The run's size: 10,000 frames of 64 ships, a reload of 16 every 500.
STRESS_FRAMES = 10000
STRESS_SHIPS = 64
RELOAD_EVERY = 500
RELOAD_SHIPS = 16
MAX_SLEEP_MS = 8.0
SEED = 20261203
#: The child's time limit: about 10x the measured ~0.015 s a frame (10,000
#: frames in ~150 s) plus start-up, so 10,000 frames get 1,800 s. A hang then
#: costs the shared machine half an hour, not three.
TIMEOUT_BASE_S = 300
TIMEOUT_PER_FRAME_S = 0.15


def _threaded_env(tmp_path, extra):
    env = dict(os.environ)
    env.update({
        "OPEN_STBC_HOST_HEADLESS": "1",
        "DAUNTLESS_RENDER_INLINE": "0",
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        # An incomplete mod ship opens the pre-boot Mods screen, which
        # never closes headless.
        "DAUNTLESS_MODS_DIR": str(tmp_path / "no_mods"),
        paths.DATA_DIR_ENV: str(tmp_path / "data"),
    })
    for k in ("DAUNTLESS_RENDER_TEST_DELAY_MS", "DAUNTLESS_RENDER_TEST_THROW_AT",
              "DAUNTLESS_RENDER_TEST_THROW_AFTER", "DAUNTLESS_RENDER_TEST_START_FAIL",
              "DAUNTLESS_RENDER_TEST_RESIZE_AT", "DAUNTLESS_RENDER_CHECKSUM"):
        env.pop(k, None)
    (tmp_path / "no_mods").mkdir(exist_ok=True)
    (tmp_path / "data").mkdir(exist_ok=True)
    env.update(extra)
    return env


def _run_host_child(body, env, timeout=120):
    """`body` in a fresh interpreter after a threaded headless init."""
    # `import engine` first: on Windows it registers build/ as a DLL
    # directory, without which the extension's DLLs do not load.
    script = textwrap.dedent("""
        import engine
        import _dauntless_host as h
        h.init(160, 90, "test_render_thread_stress")
        h.set_camera(eye=(0.0, 0.0, 100.0), target=(0.0, 0.0, 0.0),
                     up=(0.0, 1.0, 0.0), fov_y_rad=1.0472, near=1.0,
                     far=200000.0)
    """) + textwrap.dedent(body)
    try:
        return subprocess.run([sys.executable, "-c", script], env=env,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        pytest.fail("child hung past %d s:\nstdout:\n%s\nstderr:\n%s"
                    % (timeout, e.stdout, e.stderr))


_COUNTS_BODY = """
    import json
    for i in range(30):
        iid = h.create_instance(0)
        h.frame()
    h.wait_for_render()
    r = h.profiler_frame("render")
    print("COUNTS=" + json.dumps({"checked": r["checksum_checked"],
                                  "mismatch": r["checksum_mismatch"]}))
    h.shutdown()
"""


def _counts(res):
    assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
    line = [ln for ln in res.stdout.splitlines() if ln.startswith("COUNTS=")]
    assert line, (res.stdout, res.stderr)
    return json.loads(line[0][len("COUNTS="):])


def test_checksum_compares_every_packet(tmp_path):
    res = _run_host_child(_COUNTS_BODY, _threaded_env(
        tmp_path, {"DAUNTLESS_RENDER_CHECKSUM": "1"}))
    counts = _counts(res)
    # Every published packet was compared on the render thread, and matched.
    assert counts == {"checked": 30, "mismatch": 0}, counts


def test_checksum_off_compares_nothing(tmp_path):
    counts = _counts(_run_host_child(_COUNTS_BODY, _threaded_env(tmp_path, {})))
    assert counts == {"checked": 0, "mismatch": 0}, counts


@pytest.mark.slow
def test_render_thread_stress(tmp_path):
    """10,000 threaded frames of the 64-ship combat_stress fight, main
    sleeping a seeded 0-8 ms between frames, a mission swap (the mission
    swap's reset and a reload) and a load_model + instance cycle every 500
    frames: no checksum mismatch, no exception, every frame drawn."""
    from tests.helpers import bc_assets
    galaxy = (bc_assets.GAME_ROOT / "data" / "Models" / "Ships" / "Galaxy"
              / "Galaxy.nif")
    if not galaxy.is_file():
        pytest.skip("BC assets not available")
    frames = int(os.environ.get("DAUNTLESS_RENDER_STRESS_FRAMES", STRESS_FRAMES))
    out = tmp_path / "stress.json"
    env = _threaded_env(tmp_path, {
        "DAUNTLESS_RENDER_CHECKSUM": "1",
        "DAUNTLESS_COMBAT_SHIPS": str(STRESS_SHIPS),
        "DAUNTLESS_DEV_VIEW": "exterior",
        "RENDER_STRESS_OUT": str(out),
        "RENDER_STRESS_SPEC": json.dumps({
            "frames": frames, "seed": SEED, "max_sleep_ms": MAX_SLEEP_MS,
            "reload_every": RELOAD_EVERY, "reload_ships": RELOAD_SHIPS,
            "ships": STRESS_SHIPS}),
    })
    log = tmp_path / "child.log"
    with open(log, "w") as f:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", CHILD, "-q", "-x", "-s",
                 "-p", "no:cacheprovider"],
                cwd=str(ROOT), env=env, stdout=f, stderr=subprocess.STDOUT,
                timeout=TIMEOUT_BASE_S + TIMEOUT_PER_FRAME_S * frames)
        except subprocess.TimeoutExpired:
            pytest.fail("stress child hung:\n" + _tail(log))
    assert proc.returncode == 0, _tail(log)
    result = json.loads(out.read_text())
    print("\n[render-thread stress] %s" % json.dumps(result, sort_keys=True))
    assert result["exception"] is None, result
    assert result["threaded"], result
    assert result["frames"] == frames, result
    # A reload after every RELOAD_EVERY frames but the last.
    assert result["reloads"] == (frames - 1) // RELOAD_EVERY, result
    assert result["model_cycles"] == result["reloads"], result
    # Every packet was compared on the render thread, and none had changed.
    assert result["checksum_checked"] == frames, result
    assert result["checksum_mismatch"] == 0, result


def _tail(log, n=80):
    return "\n".join(log.read_text(errors="replace").splitlines()[-n:])
