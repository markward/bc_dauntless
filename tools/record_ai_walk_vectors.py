"""Record the AI walk vectors (native App layer Stage 7c Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10.2-§10.3).

Runs the walk vector tests with ``DAUNTLESS_AI_WALK_VECTORS_RECORD`` set:
each test's walk (``ai_walk_vectors.walk_case`` / ``value_case``) writes its
native record as the case's vector instead of checking it, once the test's
own assertions have passed (``tests/helpers/ai_walk_vectors.py``). Until the
walker oracle was retired at Stage 7c's close (Task 4), the recording ran the
oracle against the native walk and wrote only what the oracle agreed with:
the committed vectors are that verdict. Since then a recording writes the
native walk as it is, with nothing to compare it to.

    uv run python tools/record_ai_walk_vectors.py            # dry run
    uv run python tools/record_ai_walk_vectors.py --write    # record
    uv run python tools/record_ai_walk_vectors.py --write --case <substr>
    uv run python tools/record_ai_walk_vectors.py --write --launch

Without ``--write`` the vectors go to a temporary directory and are
compared with the ones in ``tests/fixtures/ai_walk_vectors/`` (same / differ /
new), nothing in the checkout changes. ``--case`` narrows the run to the
tests whose name contains the substring (pytest ``-k``). ``--launch``
records ONLY the two launch cases (``test_k1_gameloop_ai_trees``,
``test_sdk_dumb_fire_trees``), which boot the k1 fight headless: run it only
with consent for a launch. Without it they are never run. They are stored as
per-tick digests (Mark 2026-11-18: full, they would be 8.2 MB and 4.4 MB;
``ai_walk_vectors.DIGEST_GROUPS``); every other case is a full vector.
Each tick's log is hashed with the fixed R1 filter applied first
(``ai_walk_vectors.tick_digest`` / ``FILTERED_NAMES``; Stage 9+10
controller ruling, 2026-11-19), the filter ``check`` applies to the full
vectors.

A re-record moves a vector: BLOCKED unless Mark has ruled that case a
behaviour change (spec §10.1). The two launch cases are first recorded at
the end of Stage 7c, by the controller (a launch); both had agreed with the
oracle on the controller's consented run before it was retired.
"""
import argparse
import gzip
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.helpers import ai_walk_vectors as awv  # noqa: E402

#: (test file, -k expression) of every non-launch recording.
RUNS = (
    ("tests/unit/test_ai_walk_vectors.py", None),
    ("tests/unit/test_ai_sdk_scripts_vectors.py", None),
    ("tests/unit/test_stage5a_preprocessor_kinds.py",
     "both_kinds_walk_identically"),
    ("tests/unit/test_ai_node_memos.py",
     "both_walkers_keep_the_same_entries or "
     "asks_python_every_visit_in_both_walkers"),
)
LAUNCH_RUNS = (("tests/unit/test_ai_walk_vectors_launch.py", None),)


def _k(base, case):
    parts = [p for p in (base, case) if p]
    if len(parts) == 2:
        return "(%s) and (%s)" % tuple(parts)
    return parts[0] if parts else None


def _run(runs, case, out_dir):
    env = dict(os.environ)
    env[awv.RECORD_ENV] = str(out_dir)
    failed = False
    for path, base_k in runs:
        # The plugin writes a test's vectors only once its call passed.
        cmd = [sys.executable, "-m", "pytest", path, "-p", "no:cacheprovider",
               "-p", awv.RECORD_PLUGIN, "-q"]
        k = _k(base_k, case)
        if k:
            cmd += ["-k", k]
        print("+ " + " ".join(cmd), flush=True)
        rc = subprocess.call(cmd, cwd=ROOT, env=env)
        if rc not in (0, 5):        # 5: nothing selected (a narrow --case)
            failed = True
    return failed


def _files(root):
    return {p.relative_to(root): p for p in root.glob("*/*.json.gz")}


def _same(a, b):
    with gzip.open(a, "rb") as fa, gzip.open(b, "rb") as fb:
        return fa.read() == fb.read()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true",
                    help="write into tests/fixtures/ai_walk_vectors/")
    ap.add_argument("--case", help="only tests whose name contains this")
    ap.add_argument("--launch", action="store_true",
                    help="ONLY the two launch cases (they boot the k1 fight)")
    args = ap.parse_args(argv)
    runs = LAUNCH_RUNS if args.launch else RUNS
    if args.write:
        out = awv.vector_root()
        failed = _run(runs, args.case, out)
        print("wrote %d vectors under %s" % (len(_files(out)), out))
        return 1 if failed else 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        failed = _run(runs, args.case, tmp)
        disk = awv.vector_root()
        for rel, path in sorted(_files(tmp).items()):
            on_disk = disk / rel
            state = ("new" if not on_disk.is_file()
                     else "same" if _same(path, on_disk) else "DIFFERS")
            print("%-8s %s" % (state, rel))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
