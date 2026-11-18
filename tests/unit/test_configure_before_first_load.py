"""Stage 7a Task 1: native_combat.configure() runs before the first mission
load, everywhere (spec 2026-11-17-native-app-stage7a-configure-first §2.1).

Our design: `tools/mission_harness.setup_sdk()` configures, so the host
(`host_loop._setup_sdk`), both harnesses and the bake tools are live before
Foundation plugins, the prewarm and the first load. `GameLoop.__init__` keeps
its (idempotent) call. Nothing here boots a mission: the host order is read
from source, the harness entry is `setup_sdk()` alone, and the bare-process
check imports only `App`.
"""
import ast
import inspect
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from engine import host_loop
from engine.appc import native_combat as nc
from tests.helpers import host_frame_source
import tools.mission_harness as mh

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The names native_combat is imported under where configure() is called.
_NC_NAMES = {"native_combat", "nc", "_nc", "_native_combat"}


def _tree(func):
    return ast.parse(textwrap.dedent(inspect.getsource(func)))


def _calls(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def _is_configure(call):
    f = call.func
    return (isinstance(f, ast.Attribute) and f.attr == "configure"
            and isinstance(f.value, ast.Name) and f.value.id in _NC_NAMES)


# Nodes under which a call may not run every time the function does.
_CONDITIONAL = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While,
                ast.BoolOp, ast.ExceptHandler, ast.comprehension, ast.Match,
                ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef,
                ast.ClassDef)


def _function(root):
    """`root` itself when it is a function def, else the one def in it."""
    if isinstance(root, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return root
    defs = [n for n in root.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    assert len(defs) == 1, defs
    return defs[0]


def _unconditional_calls(root):
    """The calls in the function that run whenever it runs: none sits under
    an if, a loop, a boolean short-circuit, an except handler, a try's else,
    a nested def or a lambda."""
    out = []

    def walk(node):
        for field, value in ast.iter_fields(node):
            if isinstance(node, (ast.Try, ast.TryStar)) and field == "orelse":
                continue
            for child in value if isinstance(value, list) else [value]:
                if not isinstance(child, ast.AST) \
                        or isinstance(child, _CONDITIONAL):
                    continue
                if isinstance(child, ast.Call):
                    out.append(child)
                walk(child)

    walk(_function(root))
    return out


def _configures(tree):
    return any(_is_configure(c) for c in _unconditional_calls(tree))


def _host_setup_configures():
    """host_loop._setup_sdk() reaches native_combat.configure(): itself, or
    through tools.mission_harness.setup_sdk()."""
    tree = _tree(host_loop._setup_sdk)
    if _configures(tree):
        return True
    via_harness = any(
        isinstance(c.func, ast.Attribute) and c.func.attr == "setup_sdk"
        and isinstance(c.func.value, ast.Name)
        and c.func.value.id == "mission_harness"
        for c in _unconditional_calls(tree))
    return via_harness and _configures(_tree(mh.setup_sdk))


def _first_line(tree, pred, calls=_calls):
    lines = [c.lineno for c in calls(tree) if pred(c)]
    assert lines, "no matching call in host_loop.run()"
    return min(lines)


def test_setup_sdk_source_calls_configure():
    """The shared SDK setup is where configure() lives (one place for the
    host, both harnesses and the bake tools)."""
    assert _configures(_tree(mh.setup_sdk))
    assert _host_setup_configures()


def test_setup_sdk_configures_before_its_module_baseline():
    """configure() runs before `_BASELINE_MODULES = ...`, so the engine
    modules its self-check imports join the harness baseline and
    purge_run_modules() never drops them (a purge would leave the
    baseline's native_combat re-importing second copies)."""
    fn = _function(_tree(mh.setup_sdk))
    conf = min(c.lineno for c in _unconditional_calls(fn) if _is_configure(c))
    baseline = [n.lineno for n in fn.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name)
                        and t.id == "_BASELINE_MODULES" for t in n.targets)]
    assert len(baseline) == 1, baseline
    assert conf < baseline[0]


def test_host_run_configures_before_plugins_prewarm_and_first_load():
    """In host_loop.run() the mirror goes live (through _setup_sdk, or a
    direct configure, or at worst GameLoop()) before Foundation plugins,
    the SDK prewarm and the boot mission's load / load_quickbattle."""
    tree = ast.parse(host_frame_source.run_source())
    reaches = _host_setup_configures()

    def configure_reaching(c):
        f = c.func
        if _is_configure(c):
            return True
        if isinstance(f, ast.Name) and f.id == "GameLoop":
            return True
        return reaches and isinstance(f, ast.Name) and f.id == "_setup_sdk"

    def first_load(c):
        f = c.func
        return (isinstance(f, ast.Attribute)
                and f.attr in ("load", "load_quickbattle")
                and isinstance(f.value, ast.Attribute)
                and f.value.attr == "loader")

    def named(name):
        def pred(c):
            f = c.func
            return ((isinstance(f, ast.Name) and f.id == name)
                    or (isinstance(f, ast.Attribute) and f.attr == name))
        return pred

    live_at = _first_line(tree, configure_reaching, _unconditional_calls)
    assert live_at < _first_line(tree, first_load)
    assert live_at < _first_line(tree, named("load_plugins"))
    assert live_at < _first_line(tree, named("_prewarm_sdk_modules"))


def _ancestry(fn, target):
    """[(node, field)] from `fn` down to `target`'s parent."""
    def walk(node, path):
        for field, value in ast.iter_fields(node):
            for child in value if isinstance(value, list) else [value]:
                if child is target:
                    return path + [(node, field)]
                if isinstance(child, ast.AST):
                    found = walk(child, path + [(node, field)])
                    if found is not None:
                        return found
        return None
    found = walk(fn, [])
    assert found is not None
    return found


def _tears_down(stmts):
    """`stmts` call r.cef_shutdown() then r.shutdown() (CEF first: it must
    go while the GL context is alive)."""
    lines = {}
    for c in _calls(ast.Module(body=list(stmts), type_ignores=[])):
        f = c.func
        if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                and f.value.id == "r"
                and f.attr in ("cef_shutdown", "shutdown")):
            lines.setdefault(f.attr, c.lineno)
    return ("cef_shutdown" in lines and "shutdown" in lines
            and lines["cef_shutdown"] < lines["shutdown"])


def _covered_by_teardown(fn, call):
    """`call` sits in the body of a try whose finally tears CEF and GL down,
    or whose catch-all handler tears them down and re-raises."""
    for node, field in _ancestry(fn, call):
        if not isinstance(node, ast.Try) or field != "body":
            continue
        if _tears_down(node.finalbody):
            return True
        for h in node.handlers:
            catch_all = h.type is None or (
                isinstance(h.type, ast.Name) and h.type.id == "BaseException")
            reraises = (h.body and isinstance(h.body[-1], ast.Raise)
                        and h.body[-1].exc is None)
            if catch_all and reraises and _tears_down(h.body):
                return True
    return False


def test_host_run_tears_down_when_sdk_setup_raises():
    """A configure() raise at boot (a stale build, a failed self-check) comes
    out of _setup_sdk() now, ahead of run()'s main try/finally: CEF and the
    GL window must still come down before it propagates, as they did when
    it came from GameLoop() inside that try."""
    fn = _function(ast.parse(host_frame_source.run_source()))
    setups = [c for c in _calls(fn)
              if isinstance(c.func, ast.Name) and c.func.id == "_setup_sdk"]
    assert len(setups) == 1, setups
    assert _covered_by_teardown(fn, setups[0])


def test_setup_sdk_leaves_the_mirror_live():
    """A harness or bake tool that calls only setup_sdk() loads its first
    mission with the mirror live (no GameLoop needed)."""
    nc._unconfigure()
    assert not nc._enabled
    mh.setup_sdk()
    assert nc._enabled


def test_configure_works_in_a_bare_process_after_import_app(tmp_path):
    """configure() needs `App` imported and nothing else: no game folder, no
    set, no ship, no SDK setup (recon r-7a §1; platform: the self-check's
    import of engine.appc.nebula needs App whole)."""
    no_game = tmp_path / "no_game"
    no_game.mkdir()
    env = dict(os.environ)
    env["DAUNTLESS_GAME_DIR"] = str(no_game)
    env["DAUNTLESS_DATA_DIR"] = str(tmp_path / "data")
    env.pop("DAUNTLESS_NATIVE_AUDIT", None)
    code = textwrap.dedent("""
        import App
        from engine.appc import native_combat as nc
        assert not nc._enabled
        nc.configure()
        assert nc._enabled
        nc.configure()
        assert nc._enabled
        print("LIVE")
    """)
    out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT,
                         env=env, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "LIVE"


# The golden / A-B helpers copy production: they configure before loading.
# Read from the files' source, never imported or run (running them is a
# launch).

_HELPERS = PROJECT_ROOT / "tests" / "helpers"


def _helper_def(module, path):
    """The FunctionDef at dotted `path` ("Class.method" or "func") in
    tests/helpers/<module>.py."""
    node = ast.parse((_HELPERS / (module + ".py")).read_text())
    for part in path.split("."):
        node = next(n for n in node.body
                    if isinstance(n, (ast.ClassDef, ast.FunctionDef))
                    and n.name == part)
    return node


def _is_load(c):
    f = c.func
    return (isinstance(f, ast.Attribute) and f.attr == "load"
            and isinstance(f.value, ast.Name)
            and f.value.id == "headless_mission")


def _check_configure_first(module, path):
    fn = _helper_def(module, path)
    loads = [c.lineno for c in _calls(fn) if _is_load(c)]
    confs = [c.lineno for c in _unconditional_calls(fn) if _is_configure(c)]
    assert loads, (module, path, "no load")
    assert confs and min(confs) < min(loads), (module, path)


def test_k1_scene_configures_before_load():
    _check_configure_first("k1_fight", "_Scene.__init__")


def test_posed_scene_configures_before_load():
    tree = ast.parse((_HELPERS / "posed_fight.py").read_text())
    scenes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)
              and any(_is_load(c) for c in _calls(n))]
    assert len(scenes) == 1, scenes
    _check_configure_first("posed_fight", scenes[0] + ".__init__")


def test_motion_build_configures_before_load():
    _check_configure_first("motion_fight", "_build")


def test_subsystems_world_configures_before_load():
    _check_configure_first("subsystems_scene", "_World.__init__")


def test_native_ai_ab_child_setup_stays_configured():
    """The A/B child's reset is followed by a configure: every scene it then
    runs loads live, as production does."""
    fn = _helper_def("native_ai_ab", "_child_setup")
    calls = _unconditional_calls(fn)

    def is_reset(c):
        f = c.func
        return (isinstance(f, ast.Attribute) and f.attr == "reset"
                and isinstance(f.value, ast.Name) and f.value.id in _NC_NAMES)

    resets = [c.lineno for c in calls if is_reset(c)]
    confs = [c.lineno for c in calls if _is_configure(c)]
    assert resets and confs and max(confs) > max(resets)
