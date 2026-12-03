"""Render A/B: draw a fixed set of headless scenes at a base commit and at
HEAD, on a fixed clock, and report the first differing pixel and contact.

Render-thread plan Task 8 (spec docs/superpowers/specs/
2026-12-03-render-thread-design.md section 7, stage 4)."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import golden_ab_build as gbuild  # noqa: E402
from tools import golden_ab_side as gside  # noqa: E402
from tools.render_ab_compare import (Raster, SceneResult,  # noqa: E402
                                     compare_scene, exit_code, format_report)

DESCRIPTION = """\
Run each scene below at a base commit and at HEAD and report the first
differing pixel (scene, frame, x, y, both RGBA) and the first differing
minor/near rock contact (scene, frame, index, both records).

Both sides run on the fixed clock DAUNTLESS_FIXED_CLOCK_STEP=1/60 with
DAUNTLESS_RENDER_INLINE=1, headless, one pytest child per scene and side
(tests/helpers/render_ab_child.py, which drives engine.host_loop.run). The
base is a detached worktree, .claude/worktrees/render-ab-base, carrying
Task 1's render clock as a TEMPORARY, UNCOMMITTED patch
(git diff <base> <clock commit> -- <its non-test files>), built in its own
Debug build/ configured from HEAD's CMakeCache.txt.

This LOADS THE GAME headless: on the shared perf machine, ask first.
Exit 0: every runnable scene identical (or within --tolerance); 1: a
difference (ordering-only contact differences included); 2: an error, or
NO SIGNAL (a frame one colour on both sides, a zero-size image, or no
contact in a scene that expects them); 3: the clock patch does not apply.
"""

DEFAULT_BASE = "1e0a65a2f"     # release/0.4, the render thread's base
CLOCK_COMMIT = "6248d750b"     # Task 1: thread roles, render clock, inline
FIXED_STEP = "0.016666666666666666"
BASE_WORKTREE = "render-ab-base"
CHILD_REL = Path("tests/helpers/render_ab_child.py")
JOBS = "6"                     # never a bare -j (Unix Makefiles: unbounded)
_TEST_PREFIXES = ("tests/", "native/tests/")


@dataclass(frozen=True)
class Scene:
    name: str
    mission: str = ""
    frames: int = 0             # host_loop.run(max_ticks=frames)
    captures: tuple = ()        # frame indices (0-based) written as PNGs
    actions: tuple = ()         # (frame, action) run before that frame
    env: tuple = ()             # (NAME, value) scene switches
    developer: bool = False     # _dauntless_host.developer_mode, as --developer
    unsupported: str = ""       # why this scene cannot run headless
    expect_contacts: bool = False  # no contact on either side = NO SIGNAL


SCENES = (
    # VIEW_AFTER_S (1 s) into the fight, DAUNTLESS_DEV_VIEW turns exterior.
    Scene("combat_exterior", "engine.dev_missions.combat_stress", frames=361,
          captures=(120, 240, 360),
          env=(("DAUNTLESS_COMBAT_SHIPS", "16"),
               ("DAUNTLESS_DEV_VIEW", "exterior"))),
    # E1M1 opens on the bridge (intro cutscenes, officers, bridge lighting).
    Scene("e1m1_bridge", "Maelstrom.Episode1.E1M1.E1M1", frames=481,
          captures=(60, 240, 480)),
    # combat_stress stays on the bridge; at 5 s the player targets a ship,
    # and the viewscreen's scene feed frames it.
    Scene("viewscreen_target", "engine.dev_missions.combat_stress",
          frames=481, captures=(360, 480),
          actions=((300, "target_first_other"),),
          env=(("DAUNTLESS_COMBAT_SHIPS", "4"),)),
    # Planet with atmosphere, system nebula and dust; exterior at SETTLE_S.
    Scene("vesuvi", "engine.dev_missions.vesuvi_dust_cloud", frames=481,
          captures=(360, 480),
          env=(("DAUNTLESS_DEV_VIEW", "exterior"),)),
    # 300 GU inside Beol 4's field, flying at full impulse toward its
    # centre: near rocks, minors, specks, puffs, and the contact streams.
    Scene("rock_field", "engine.dev_missions.rock_fields_inside", frames=601,
          captures=(120, 360, 600),
          actions=((1, "exterior"), (30, "fly_forward")),
          expect_contacts=True),
    # The SPV's hologram + pins over an idle two-ship scene (--developer).
    Scene("spv", "engine.dev_missions.combat_stress", frames=241,
          captures=(180, 240), actions=((120, "open_spv"),),
          env=(("DAUNTLESS_COMBAT_SHIPS", "2"),
               ("DAUNTLESS_COMBAT_IDLE", "1")),
          developer=True),
    Scene("pause_cef", unsupported=(
        "CEF starts only inside build/dauntless (host_main runs "
        "ui_cef::dispatch_subprocess before initialize); in a pytest child "
        "cef_initialize() returns False and the pause menu draws nothing. "
        "The binary has no per-frame capture/contact hook, and no env "
        "switch opens the pause menu, so this scene needs a new hook")),
)


# --- pure helpers -------------------------------------------------------------

def clock_patch_paths(names) -> list:
    """Task 1's files the base needs: everything but test sources."""
    return [n for n in names if n and not n.startswith(_TEST_PREFIXES)]


def scene_spec(scene: Scene) -> dict:
    return {"mission": scene.mission, "frames": scene.frames,
            "captures": list(scene.captures),
            "actions": [[f, a] for f, a in scene.actions],
            "developer": scene.developer}


def ab_env(scene: Scene, out_dir) -> dict:
    """The variables this tool sets for one child (on top of child_env's
    content roots, temp data dir and empty mods dir)."""
    env = {"OPEN_STBC_HOST_HEADLESS": "1",
           "DAUNTLESS_FIXED_CLOCK_STEP": FIXED_STEP,
           "DAUNTLESS_RENDER_INLINE": "1",
           "PYTHONHASHSEED": "0",
           "RENDER_AB_OUT": str(out_dir),
           "RENDER_AB_SCENE": json.dumps(scene_spec(scene), sort_keys=True)}
    env.update(dict(scene.env))
    return env


# --- git ----------------------------------------------------------------------

def _git(args, cwd=None, check=True):
    proc = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True,
                          text=True)
    if check and proc.returncode != 0:
        raise RuntimeError("git %s failed (%d): %s" % (
            " ".join(args), proc.returncode, proc.stderr.strip()))
    return proc


def resolve_sha(rev):
    return _git(["rev-parse", "--verify", "--end-of-options",
                 rev + "^{commit}"]).stdout.strip()


def clock_patch(base_sha, clock_sha):
    """(paths, patch text): git diff <base> <clock> -- <clock's non-test files>."""
    names = _git(["show", "--name-only", "--format=", clock_sha]).stdout
    paths = clock_patch_paths(names.splitlines())
    if not paths:
        raise RuntimeError("%s changes no non-test file" % clock_sha[:12])
    text = _git(["diff", "--binary", base_sha, clock_sha, "--"] + paths).stdout
    return paths, text


def base_tree_path(main_root) -> Path:
    return Path(main_root) / ".claude" / "worktrees" / BASE_WORKTREE


class PatchError(RuntimeError):
    pass


def _apply_state(tree, patch_file, paths):
    """'clean', 'applied' (exactly our patch on tracked files), or 'other'."""
    changed = _git(["diff", "--name-only"], cwd=tree).stdout.split()
    if not changed:
        return "clean"
    if set(changed) <= set(paths) and _git(
            ["apply", "--reverse", "--check", str(patch_file)], cwd=tree,
            check=False).returncode == 0:
        return "applied"
    return "other"


def ensure_base(sha, head_build, patch_paths, patch_text, use_patch, out):
    tree = base_tree_path(gbuild.main_root())
    if tree.exists():
        top = _git(["rev-parse", "--show-toplevel"], cwd=tree,
                   check=False).stdout.strip()
        at = _git(["rev-parse", "HEAD"], cwd=tree, check=False).stdout.strip()
        if not top or Path(top).resolve() != tree.resolve() or at != sha:
            raise RuntimeError(
                "%s exists but is not a worktree at %s; run "
                "`tools/render_ab.py --prune` and rerun" % (tree, sha[:12]))
    else:
        gbuild._checked(["git", "worktree", "add", "--detach", str(tree), sha])
    patch_file = Path(out) / "render_clock.patch"
    patch_file.write_text(patch_text)
    state = _apply_state(tree, patch_file, patch_paths)
    if state == "other" or (state == "applied" and not use_patch):
        raise RuntimeError(
            "%s has tracked edits that are not %s; run `tools/render_ab.py "
            "--prune` and rerun" % (
                tree, "the render-clock patch" if use_patch else "expected "
                "with --no-patch (it carries the patch)"))
    if use_patch and state == "clean":
        check = _git(["apply", "--check", str(patch_file)], cwd=tree,
                     check=False)
        if check.returncode != 0:
            raise PatchError(
                "the render-clock patch (%s) does not apply cleanly to %s:\n"
                "%s\nSpec section 7's fallback: rerun with --no-patch "
                "--tolerance N (base on its own wall clock; every pixel over "
                "N listed and to be explained)." % (
                    patch_file, sha[:12], check.stderr.strip()))
        _git(["apply", str(patch_file)], cwd=tree)
    _install_child(tree)
    head_cache = Path(head_build) / "CMakeCache.txt"
    if drop_failed_configure(tree):
        print("render A/B: removed %s/build, whose last configure never "
              "finished" % tree, file=sys.stderr)
    if not (tree / "build" / "CMakeCache.txt").is_file():
        gbuild._checked(["cmake", "-B", "build", "-S", "."]
                        + gbuild.cache_options(head_cache.read_text(),
                                               Path(head_build)),
                        cwd=str(tree))
    have = gbuild._build_type(tree / "build" / "CMakeCache.txt")
    want = gbuild._build_type(head_cache)
    if have != want:
        raise RuntimeError("%s/build is %s but HEAD is %s; run "
                           "`tools/render_ab.py --prune` and rerun"
                           % (tree, have, want))
    _build(tree)
    return tree


_GENERATED = {"Unix Makefiles": "Makefile", "Ninja": "build.ninja"}


def drop_failed_configure(tree) -> bool:
    """Remove <tree>/build when it has a CMakeCache.txt but no generated
    build file: its last configure failed (e.g. a dependency clone), and
    `cmake --build` would only re-run it with the same cached values.
    True when it was removed. Touches nothing outside <tree>/build: a
    symlinked build/ and a generator outside the table (Xcode, Visual
    Studio, Ninja Multi-Config, none recorded) are always left alone."""
    build = Path(tree) / "build"
    cache = build / "CMakeCache.txt"
    if build.is_symlink() or not cache.is_file():
        return False
    gen = gbuild._entries(cache.read_text()).get("CMAKE_GENERATOR")
    if gen not in _GENERATED or (build / _GENERATED[gen]).is_file():
        return False
    shutil.rmtree(build)
    return True


def _install_child(tree):
    dst = Path(tree) / CHILD_REL
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(gside.PROJECT_ROOT / CHILD_REL, dst)


def _build(tree):
    gbuild._checked(["cmake", "--build", str(Path(tree) / "build"),
                     "--target", "_dauntless_host", "-j", JOBS])


def check_head(tree):
    build = Path(tree) / "build"
    cache = build / "CMakeCache.txt"
    if not cache.is_file():
        raise RuntimeError("no CMakeCache.txt in %s: configure HEAD first"
                           % build)
    home = gbuild._entries(cache.read_text()).get("CMAKE_HOME_DIRECTORY")
    if home and Path(home).resolve() != Path(tree).resolve():
        raise RuntimeError("%s was configured for %s, not %s (symlinked "
                           "build?)" % (build, home, tree))


def prune(main_root):
    tree = base_tree_path(main_root)
    if not tree.exists():
        return None
    gbuild._checked(["git", "worktree", "remove", "--force", str(tree)])
    return tree


# --- one side of one scene ----------------------------------------------------

def run_side(tree, scene, out_dir):
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)   # a stale PNG must never stand in for a new one
    out_dir.mkdir(parents=True)
    log = out_dir / "child.log"
    with tempfile.TemporaryDirectory(prefix="render-ab-data-") as data:
        env = gside.child_env(os.environ, data)
        env.update(ab_env(scene, out_dir))
        with open(log, "w") as f:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest",
                 "%s::test_child" % CHILD_REL.as_posix(), "-q", "-x", "-s",
                 "-p", "no:cacheprovider"],
                cwd=str(tree), env=env, stdout=f, stderr=subprocess.STDOUT)
    if proc.returncode != 0:
        tail = log.read_text(errors="replace").splitlines()[-60:]
        raise gside.ChildError("\n".join(tail))


def load_side(out_dir):
    from PIL import Image
    out_dir = Path(out_dir)
    images = {}
    for png in sorted(out_dir.glob("frame_*.png")):
        with Image.open(png) as im:
            im = im.convert("RGBA")
            images[int(png.stem[len("frame_"):])] = Raster(
                im.width, im.height, im.tobytes())
    contacts = {}
    cpath = out_dir / "contacts.json"
    if cpath.is_file():
        contacts = {int(k): v for k, v in json.loads(cpath.read_text()).items()}
    return images, contacts


def _write_pixel_lists(result, out):
    for i in result.images:
        if not i.pixels:
            continue
        d = Path(out) / "diffs"
        d.mkdir(exist_ok=True)
        rows = [[p.x, p.y, list(p.base), list(p.head)] for p in i.pixels]
        (d / ("%s_frame_%05d.json" % (result.scene, i.frame))).write_text(
            json.dumps({"scene": result.scene, "frame": i.frame,
                        "pixels": rows}))


def run_scene(scene, base_tree, head_tree, out, tolerance):
    if scene.unsupported:
        return SceneResult(scene.name, "unsupported", reason=scene.unsupported)
    sides = {}
    for side, tree in (("base", base_tree), ("HEAD", head_tree)):
        d = Path(out) / side / scene.name
        try:
            run_side(tree, scene, d)
            sides[side] = load_side(d)
        except gside.ChildError as e:
            return SceneResult(scene.name, "error", error=e.tail, side=side)
        except (OSError, ValueError) as e:
            return SceneResult(scene.name, "error", side=side,
                               error="%s: %s" % (type(e).__name__, e))
    (bi, bc), (hi, hc) = sides["base"], sides["HEAD"]
    result = compare_scene(scene.name, bi, hi, bc, hc, tolerance=tolerance,
                           frames=scene.captures,
                           expect_contacts=scene.expect_contacts)
    _write_pixel_lists(result, out)
    return result


# --- plan / main --------------------------------------------------------------

def _resolved(fn):
    try:
        return str(fn())
    except Exception as e:  # dry-run only: show, never stop
        return "<unresolved: %s>" % e


def plan_lines(base_sha, clock_sha, patch_paths, scenes, out, use_patch,
               tolerance, head_tree, main_root):
    from engine import paths
    from tools import dev_sdk
    tree = base_tree_path(main_root)
    lines = [
        "HEAD tree:  %s (build/ rebuilt: _dauntless_host -j %s)"
        % (head_tree, JOBS),
        "base tree:  %s (%s), detached at %s" % (
            tree, "exists" if tree.exists() else "to be created",
            base_sha),
        "clock patch: %s" % (
            "git diff %s %s -- %s" % (base_sha[:12], clock_sha[:12],
                                      " ".join(patch_paths))
            if use_patch else "NOT applied (--no-patch: spec fallback)"),
        "base build: %s/build, configured from HEAD's CMakeCache.txt, "
        "_dauntless_host -j %s" % (tree, JOBS),
        "tolerance:  %d" % tolerance,
        "out dir:    %s" % (out or "<new temp dir>"),
        "child:      %s -m pytest %s::test_child (cwd = each tree)"
        % (sys.executable, CHILD_REL.as_posix()),
        "content:    game root %s; SDK %s; per-child temp data dir, empty "
        "mods dir" % (_resolved(paths.game_root), _resolved(dev_sdk.sdk_root)),
    ]
    inherited = gside.inherited_dauntless_env(os.environ)
    if inherited:
        lines.append("inherited env: " + " ".join(inherited))
    for s in scenes:
        if s.unsupported:
            lines.append("scene %s: UNSUPPORTED: %s" % (s.name, s.unsupported))
            continue
        env = {k: v for k, v in ab_env(s, "<out>/<side>/%s" % s.name).items()
               if k != "RENDER_AB_SCENE"}
        lines.append("scene %s: %s, %d frames, capture %s, actions %s%s"
                     % (s.name, s.mission, s.frames, list(s.captures),
                        [list(a) for a in s.actions] or "none",
                        (", --developer" if s.developer else "")
                        + (", expects contacts" if s.expect_contacts else "")))
        lines.append("    env " + " ".join(
            "%s=%s" % kv for kv in sorted(env.items())))
    return lines


def _main(argv):
    ap = argparse.ArgumentParser(
        prog="tools/render_ab.py", description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=DEFAULT_BASE,
                    help="base revision (default %s)" % DEFAULT_BASE)
    ap.add_argument("--clock-commit", default=CLOCK_COMMIT,
                    help="the commit whose non-test files are the base's "
                    "render-clock patch (default %s)" % CLOCK_COMMIT)
    ap.add_argument("--scene", action="append", default=[],
                    help="scene name; repeatable (default: all)")
    ap.add_argument("--tolerance", type=int, default=0, metavar="N",
                    help="largest per-channel delta a pixel may have and "
                    "pass; every differing pixel is still listed "
                    "(default 0: pixel-exact)")
    ap.add_argument("--no-patch", action="store_true",
                    help="run the base WITHOUT the render-clock patch (spec "
                    "section 7 fallback; pair with --tolerance)")
    ap.add_argument("--out", help="output directory (default: a new temp "
                    "dir, kept and printed)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan; build and launch nothing")
    ap.add_argument("--prune", action="store_true",
                    help="remove the %s worktree and exit" % BASE_WORKTREE)
    args = ap.parse_args(argv)
    if args.tolerance < 0:
        ap.error("--tolerance must be >= 0")

    if args.prune:
        gone = prune(gbuild.main_root())
        print("removed %s" % gone if gone else "nothing to remove")
        return 0
    known = {s.name: s for s in SCENES}
    unknown = [n for n in args.scene if n not in known]
    if unknown:
        print("error: unknown scene(s): %s (known: %s)"
              % (", ".join(unknown), ", ".join(known)), file=sys.stderr)
        return 2
    scenes = [known[n] for n in args.scene] if args.scene else list(SCENES)
    base_sha = resolve_sha(args.base)
    clock_sha = resolve_sha(args.clock_commit)
    patch_paths, patch_text = clock_patch(base_sha, clock_sha)
    head_tree = gbuild.head_root()
    if args.dry_run:
        print("\n".join(plan_lines(base_sha, clock_sha, patch_paths, scenes,
                                   args.out, not args.no_patch,
                                   args.tolerance, head_tree,
                                   gbuild.main_root())))
        return 0

    if Path(head_tree).resolve() != gside.PROJECT_ROOT.resolve():
        raise RuntimeError("run %s/tools/render_ab.py from its own tree"
                           % head_tree)
    out = Path(args.out) if args.out else Path(
        tempfile.mkdtemp(prefix="render-ab-"))
    out.mkdir(parents=True, exist_ok=True)
    print("render A/B output: %s" % out, file=sys.stderr)
    check_head(head_tree)
    _build(head_tree)
    try:
        base_tree = ensure_base(base_sha, head_tree / "build", patch_paths,
                                patch_text, not args.no_patch, out)
    except PatchError as e:
        print("error: %s" % e, file=sys.stderr)
        return 3
    results = [run_scene(s, base_tree, head_tree, out, args.tolerance)
               for s in scenes]
    notes = ["base %s%s; HEAD %s, DAUNTLESS_RENDER_INLINE=1; fixed step %s"
             % (base_sha[:12],
                " + render-clock patch from %s" % clock_sha[:12]
                if not args.no_patch else " WITHOUT the render-clock patch",
                _git(["rev-parse", "--short=12", "HEAD"]).stdout.strip(),
                FIXED_STEP),
             "output: %s" % out]
    inherited = gside.inherited_dauntless_env(os.environ)
    if inherited:
        notes.append("inherited env: " + " ".join(inherited))
    report = format_report(results, args.tolerance, notes)
    (out / "report.txt").write_text(report)
    sys.stdout.write(report)
    return exit_code(results)


def main(argv=None):
    try:
        return _main(argv)
    except Exception as e:
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
