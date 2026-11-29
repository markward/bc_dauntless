"""No frozen Python oracle exists: the recorded vectors are the reference.

C runtime phase 2 hygiene, Task 2 (plan
docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md): every frozen
Python copy of moved engine logic became a recorded vector
(tests/helpers/contract_vectors.py, one format) and was deleted, slice by
slice, the shrink-only list of the ones left emptying at slice 2.13. Slice
2.14 retired that list into this guard: a new frozen copy of moved logic
is a recorded vector from the start, never an oracle file.

An oracle file is a ``tests/`` or ``tools/`` module, test files excepted,
whose name says it is one (``oracle`` in it) or a reference (``reference``
in it, or ending ``_ref``: ``k1_reference.py`` was an oracle). The rule
checks MODULE NAMES only. None may exist but the named exceptions of
:data:`_KEPT`, each with its reason; a helper module's definition that the
review sweep found to be a kept reference is named there too, by file and
definition. Outside the rule, and not listed: a test's own private
reference written inside a test file (tests/unit/test_proximity_table.py
``_reference_pass``, a three-line loop over the live proximity checks the
C pass is held to), and a test-only audit key that is the audit's own
design, not a copy of engine logic (tests/helpers/proximity_pass_diff.py
``_audit_key``; the engine has had no key since 8c.2).
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]

#: The Python references that stay, by ``<path>`` or ``<path>::<name>``
#: (a module-level definition in it), each with its reason.
_KEPT = {
    "tests/helpers/game_rng_ref.py":
        "CPython's own random.Random, the spec the C game generator "
        "matches draw for draw: the standard library, not a frozen copy of "
        "deleted engine code",
    "tests/unit/test_py15_stock_oracle.py":
        "the py15 lifter's stock-corpus oracle (the install's .pyc against "
        "the SDK source): unrelated to the C runtime (a test file, so "
        "outside the name rule; listed for the reader)",
    "tests/helpers/collision_diff.py::iter_collidables":
        "the C collidables roster's reference: it began as the retired "
        "collision oracle's walk and is kept because it reads only live "
        "engine state (the sets in order, a class filter, ObjectClass's own "
        "C GetRadius), so it is the roster's independent definition",
    "tests/helpers/handover_smoother.py::HandoverSmoother":
        "the handover blend's Python twin, its blend the native lerp "
        "(tests/helpers/native_lerp.py), its answers recorded in "
        "tests/fixtures/transform_buffer_vectors.json.gz; no consumer but "
        "its own unit test: the dead-code task's to delete (hygiene 2.12 m5)",
}


def _says_oracle(name: str) -> bool:
    stem = name[:-3] if name.endswith(".py") else name
    return "oracle" in stem or "reference" in stem or stem.endswith("_ref")


def _oracle_files():
    found = set()
    for top in ("tests", "tools"):
        for p in (ROOT / top).rglob("*.py"):
            if p.name.startswith("test_") or "__pycache__" in p.parts:
                continue
            if _says_oracle(p.name):
                found.add(p.relative_to(ROOT).as_posix())
    return found


def test_no_frozen_oracle():
    kept = {k.split("::")[0] for k in _KEPT}
    new = sorted(_oracle_files() - kept)
    assert not new, ("a frozen oracle file (record a vector instead: "
                     "tests/helpers/contract_vectors.py), or a kept "
                     "reference missing from _KEPT with its reason: %s" % new)


def test_every_kept_reference_exists():
    gone = []
    for key, reason in sorted(_KEPT.items()):
        assert reason.strip(), key
        path, _, name = key.partition("::")
        p = ROOT / path
        if not p.is_file():
            gone.append(key)
            continue
        if name:
            tree = ast.parse(p.read_text(encoding="utf-8"), str(p))
            top = {n.name for n in tree.body
                   if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef))}
            if name not in top:
                gone.append(key)
    assert not gone, "_KEPT names what no longer exists (remove it): %s" % gone


#: Python copies of moved logic that left engine/ (slice 2.0: the mount
#: transform, now only C weapon_geometry.cc, its frozen copy recorded and
#: deleted in slice 2.9; the avoid phase, A41, now only aitree.cc): no module
#: under engine/ may define them again.
_ENGINE_COPIES = frozenset({"target_offset_world", "body_point_world",
                            "_is_own_mount", "_phase_key", "_phase_factor"})


def _defined_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            yield node.lineno, node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target])
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        yield node.lineno, n.id
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            # `import x as target_offset_world` binds the name too (hygiene
            # 2.0 m-6).
            for a in node.names:
                yield node.lineno, a.asname or a.name.split(".")[0]


def test_engine_defines_no_moved_python_copy():
    bad = []
    for path in sorted((ROOT / "engine").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for line, name in _defined_names(tree):
            if name in _ENGINE_COPIES:
                bad.append("%s:%d %s" % (path.relative_to(ROOT), line, name))
    assert not bad, "a Python copy of moved logic in engine/:\n" + "\n".join(bad)


def test_the_name_guard_sees_an_import_alias():
    """m-6: an import alias is a definition (the guard can fail)."""
    tree = ast.parse("import math as _phase_key\n"
                     "from os import path as body_point_world\n")
    assert {n for _l, n in _defined_names(tree)} >= {"_phase_key",
                                                     "body_point_world"}
