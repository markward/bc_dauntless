"""Tree guard: the AI walk's core is Python-free by construction (native App
layer Stage 5c Task 9, spec 2026-11-16-native-app-stage5c-node-table-design.md;
our design).

The core (native/src/combat/src/ai_walk.cc and its header) is compiled into
the ``dauntless_combat`` library, which has no Python include path: a Python
call there does not compile, so every arm that needs Python is a ``Bridge``
op, implemented in native/src/host/aitree.cc. This guard keeps that
separation at the build level:

* ``ai_walk.cc`` is one of the library's sources;
* neither the core nor anything it includes (transitively, inside the
  library's and its dependencies' include directories) includes Python or
  names ``PyObject``;
* the library's CMake (and its in-tree dependency, ``dauntless_transforms``)
  names no Python or pybind11 target, include directory or library;
* the configured build compiles ``ai_walk.cc`` with no Python include
  directory (``build/compile_commands.json``), while it compiles the host's
  ``aitree.cc`` with one (the check is not vacuous).

Parses rather than greps where a comment could mislead it (the library's
CMake header says "bit-identical to the Python it replaces").
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMBAT = ROOT / "native" / "src" / "combat"
TRANSFORMS = ROOT / "native" / "src" / "transforms"
CORE = (COMBAT / "src" / "ai_walk.cc",
        COMBAT / "include" / "dauntless" / "combat" / "ai_walk.h")
#: Where the library's quoted includes resolve (its PUBLIC include dirs and
#: its dependency's).
INCLUDE_DIRS = (COMBAT / "include", TRANSFORMS / "include")
#: A Python (or pybind11) dependency in CMake code.
_PY_CMAKE = re.compile(r"python|pybind", re.I)


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _cmake_code(text):
    """CMake `text` with its `#` comments removed (CMake has no `#` inside
    the arguments this guard reads)."""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def combat_sources(text):
    """The paths listed in ``set(DAUNTLESS_COMBAT_SOURCES ...)``."""
    m = re.search(r"set\(\s*DAUNTLESS_COMBAT_SOURCES\s+(.*?)\)",
                  _cmake_code(text), re.S)
    assert m, "DAUNTLESS_COMBAT_SOURCES not found"
    return m.group(1).split()


def _includes(path):
    """`path`'s #include targets: (quoted?, target)."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r'\s*#\s*include\s*([<"])([^>"]+)[>"]', line)
        if m:
            out.append((m.group(1) == '"', m.group(2)))
    return out


def _closure(paths):
    """Every file reached from `paths` through quoted includes that resolve
    inside INCLUDE_DIRS (or beside the includer), with each file's
    angle-bracket includes."""
    seen, todo, angle = set(), list(paths), {}
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        angle[p] = []
        for quoted, target in _includes(p):
            if not quoted:
                angle[p].append(target)
                continue
            for base in (p.parent,) + INCLUDE_DIRS:
                cand = base / target
                if cand.is_file():
                    todo.append(cand)
                    break
            else:
                angle[p].append(target)     # unresolved: judged by name
    return angle


def test_ai_walk_is_a_combat_library_source():
    assert "src/ai_walk.cc" in combat_sources(
        read("native/src/combat/CMakeLists.txt"))


def test_the_core_includes_no_python():
    for f in CORE:
        text = f.read_text(encoding="utf-8")
        assert "Python.h" not in text and "PyObject" not in text, f
    # ... nor does anything it includes.
    closure = _closure(CORE)
    assert COMBAT / "include" / "dauntless" / "combat" / "mirror.h" in closure
    for path, angle in closure.items():
        text = path.read_text(encoding="utf-8")
        assert "Python.h" not in text and "PyObject" not in text, path
        assert not [t for t in angle if _PY_CMAKE.search(t)], (path, angle)


def test_the_combat_library_has_no_python_include_path():
    for cm in ("native/src/combat/CMakeLists.txt",
               "native/src/transforms/CMakeLists.txt"):
        code = _cmake_code(read(cm))
        assert not _PY_CMAKE.search(code), cm
    # The library's link closure in the tree is these two (glm is a header
    # library under native/third_party).
    links = re.findall(r"target_link_libraries\(\s*dauntless_combat\s+([^)]*)\)",
                       _cmake_code(read("native/src/combat/CMakeLists.txt")))
    assert links and set(" ".join(links).split()) <= {
        "PUBLIC", "PRIVATE", "INTERFACE", "dauntless_transforms"}, links


def _compile_commands(rel):
    """Every compile command of `rel` in the configured build (aitree.cc is
    compiled once per host target)."""
    db = json.loads((ROOT / "build" / "compile_commands.json").read_text(
        encoding="utf-8"))
    hits = [e.get("command") or " ".join(e["arguments"]) for e in db
            if Path(e["file"]).resolve() == (ROOT / rel).resolve()]
    assert hits, rel
    return hits


def _python_include_dirs(command):
    return [d for d in re.findall(r"(?:-I|-isystem\s*)(\S+)", command)
            if _PY_CMAKE.search(d)]


def test_the_build_compiles_the_core_with_no_python_include_dir():
    """The configured build (the one the suite runs against: fire control is
    native only, so a build is a prerequisite) compiles ai_walk.cc with no
    Python include directory, and the host's aitree.cc with one."""
    for command in _compile_commands("native/src/combat/src/ai_walk.cc"):
        assert _python_include_dirs(command) == [], command
    for command in _compile_commands("native/src/host/aitree.cc"):
        assert _python_include_dirs(command), "the detector found no Python dir"
