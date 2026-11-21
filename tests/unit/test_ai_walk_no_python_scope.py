"""The AI walk's Debug guard and its ops-per-tick count (native App layer
Stage 11+12 Task B4, spec docs/superpowers/specs/2026-11-20-native-app-
stage11-12-design.md §5.2 B4, ruling 2).

The walk stays GIL-held (ruling 2: every bridge op calls SDK Python). It is
GUARDED instead: ``enter_core`` (native/src/host/aitree.cc) runs each core
segment under a ``NoPythonScope`` (gil_guard.h), and every ``HostBridge``
op, and every non-op bridge call that touches Python (``verdict_state``,
``focus_capture``, ``capture_has_no_hook``, ``release_capture_quiet``),
under an ``AllowPythonScope``. In the Debug build (``build/``) a Python
touch reached from inside the core outside such a call aborts the process
at a ``DAUNTLESS_REQUIRE_GIL`` chokepoint, naming the site.

* ``test_stock_trees_walk_under_the_guard``: the 33 SDK AI scripts' smoke
  scenes, built by ``test_ai_sdk_scripts_vectors``'s builder, walk under
  the guard with no abort, held to that file's recorded vectors (the guard
  changes nothing).
* ``test_ops_per_tick_counted``: ``aitree_bridge_counts()`` carries
  ``ops_last_tick`` (the bridge ops, i.e. the walk's calls into Python, of
  the last ``aitree_tick_all``) and ``ops_max_tick`` (the most in one tick,
  process lifetime): a Stage T input (spec §15).
* ``test_every_bridge_entry_declares_python``: a source guard, so a new
  bridge method cannot reach Python without its scope.
"""
import re
from pathlib import Path

import pytest

from tests.helpers import ai_walk_vectors as awv
from tests.helpers import sdk_ai_world
from tests.helpers.sdk_ai_world import CASES
# The vectors file's builder and its autouse world fixture (imported, so
# pytest runs it here too).
from tests.unit.test_ai_sdk_scripts_vectors import (  # noqa: F401
    TICKS, _game_and_sets, _scene)

import _dauntless_host as _h

_AITREE_CC = (Path(__file__).resolve().parents[2] / "native" / "src" / "host"
              / "aitree.cc")

#: ``aitree_bridge_counts()`` keys that are not one op's count.
_NOT_OPS = ("walks", "bridge_free_walks", "held_ships", "python_calls",
            "ops_last_tick", "ops_max_tick")


#: The configurations CMake builds with NDEBUG (the guard compiled out).
_NDEBUG_TYPES = ("Release", "RelWithDebInfo", "MinSizeRel")


def _build_type():
    """CMAKE_BUILD_TYPE of the build the host module was loaded from (its
    CMakeCache.txt, as tests/host/test_native_beam_trace.py reads it)."""
    cache = Path(_h.__file__).resolve().parents[1] / "CMakeCache.txt"
    assert cache.is_file(), "no CMakeCache.txt beside %s" % _h.__file__
    for line in cache.read_text(encoding="utf-8").splitlines():
        if line.startswith("CMAKE_BUILD_TYPE:"):
            return line.split("=", 1)[1].strip()
    return ""


@pytest.mark.parametrize("name", sorted(CASES))
def test_stock_trees_walk_under_the_guard(name):
    # The guard is compiled in exactly when the build has no NDEBUG
    # (DAUNTLESS_REQUIRE_GIL is nothing under NDEBUG; Track A+B fix round
    # 1, B-m5): a Debug build/ proves the walk runs clean under it, and a
    # Release build still passes (final review W-8). An empty
    # CMAKE_BUILD_TYPE sets no NDEBUG either.
    build_type = _build_type()
    assert _h.gil_guard_compiled() == (build_type not in _NDEBUG_TYPES), (
        "gil_guard_compiled() %r disagrees with the %r build"
        % (_h.gil_guard_compiled(), build_type))
    # The recorded vector of the same scene in test_ai_sdk_scripts_vectors.
    case = awv.case_base(
        "tests/unit/test_ai_sdk_scripts_vectors.py::"
        "test_sdk_script_walks_identically[%s]" % name)
    walks0 = _h.aitree_bridge_counts()["walks"]
    rec = awv.check(case, _scene(CASES[name]), TICKS, warm_ticks=TICKS)
    assert rec.calls(), "%s: no Python call was ever logged" % name
    # The core ran (its segments are the guarded ones).
    assert _h.aitree_bridge_counts()["walks"] > walks0


def _op_total(counts):
    return sum(v for k, v in counts.items() if k not in _NOT_OPS)


def test_ops_per_tick_counted():
    from engine.appc import ai_driver
    from engine.appc.time_slice import g_kAIManager
    sdk_ai_world.retire_previous_side()
    g_kAIManager.clear()
    (ours,), target = sdk_ai_world.world(30.0, torpedo=True)
    ours.SetAI(CASES["compound/FedAttack"](ours, target))
    per_tick = []
    try:
        for i in range(60):
            c0 = _h.aitree_bridge_counts()
            ai_driver.tick_all_ai((i + 1) / 60.0)
            c1 = _h.aitree_bridge_counts()
            # The tick's count is its ops: each op key's own count moved.
            assert c1["ops_last_tick"] == _op_total(c1) - _op_total(c0), (
                i, c1)
            assert c1["ops_max_tick"] >= c1["ops_last_tick"], (i, c1)
            assert c1["ops_max_tick"] >= c0["ops_max_tick"], (i, c1)
            per_tick.append(c1["ops_last_tick"])
    finally:
        # The tree released here (the scheduler's hold, then the ship's),
        # so this test's world dies with it and the autouse fixture's
        # retire collects the rest: left held, it was collected inside a
        # LATER test, whose conditions' finalisers moved the proximity
        # epoch there (test_proximity_build_vectors' death_advance failed
        # when run after this file; Track A+B fix round 1).
        g_kAIManager.clear()
        ours.ClearAI()
    # The first walk activates the tree and steps its scripts: Python.
    assert per_tick[0] > 0, per_tick
    c = _h.aitree_bridge_counts()
    assert c["ops_max_tick"] >= max(per_tick), (c, per_tick)


# -- the source guard ---------------------------------------------------------

def _code(text):
    """`text` with // comments dropped (string literals kept)."""
    return re.sub(r"//[^\n]*", "", text)


def _body(code, start):
    """The `{ ... }` block opening at or after `start`, braces excluded."""
    lb = code.index("{", start)
    depth = 0
    for j in range(lb, len(code)):
        if code[j] == "{":
            depth += 1
        elif code[j] == "}":
            depth -= 1
            if depth == 0:
                return code[lb + 1:j]
    raise AssertionError("unbalanced block at %d" % start)


#: Bridge methods that read only C++ state (no scope needed).
_PURE_C = {"breakdown", "observing"}


def test_every_bridge_entry_declares_python():
    """Every ``HostBridge`` override of ``aw::Bridge`` either is pure C
    (:data:`_PURE_C`) or opens, as its FIRST statement, an ``OpScope`` (an
    op: it holds an ``AllowPythonScope`` ahead of its GIL check) or an
    ``AllowPythonScope`` (a non-op Python touch); ``enter_core`` runs its
    body under a ``NoPythonScope``."""
    code = _code(_AITREE_CC.read_text())
    m = re.search(r"class HostBridge final : public aw::Bridge\s*\{", code)
    assert m, "no HostBridge"
    cls = _body(code, m.start())
    methods = re.findall(r"\b(\w+)\([^;{]*\)\s*(?:const\s*)?override", cls)
    assert len(methods) >= 25, methods
    for name in methods:
        if name in _PURE_C:
            continue
        inline = re.search(r"\b%s\([^;{]*\)\s*(?:const\s*)?override\s*\{"
                           % name, cls)
        if inline:
            body = _body(cls, inline.start())
        else:
            d = re.search(r"\bHostBridge::%s\([^;{]*\)\s*\{" % name, code)
            assert d, "no definition of HostBridge::%s" % name
            body = _body(code, d.start())
        # (a leading namespace alias is no statement)
        stmts = [s.strip() for s in body.split(";")
                 if not s.strip().startswith("namespace ")]
        first = stmts[0]
        assert re.fullmatch(r"(OpScope|AllowPythonScope) \w+", first), (
            name, first)
    m = re.search(r"\bstruct OpScope\s*\{", code)
    assert m, "no OpScope"
    op = _body(code, m.start())
    allow = re.search(r"\bAllowPythonScope \w+;", op)
    ctor = re.search(r"\bOpScope\(\)", op)
    assert allow and ctor and "DAUNTLESS_REQUIRE_GIL" in op, op
    # a member: constructed before the constructor's body (its GIL check)
    assert not re.search(r"\bAllowPythonScope\b", _body(op, ctor.start())), op
    m = re.search(r"\bint enter_core\(HostBridge& b,[^)]*\)\s*\{", code)
    assert m, "no enter_core"
    ec = _body(code, m.start())
    scope = re.search(r"\bNoPythonScope \w+;", ec)
    call = ec.index("body(b, g, status)")
    assert scope and scope.start() < call, ec
    # The walk state's release (aitree_release_walk_state, and after each
    # aitree_tick_all) is a core segment too: its bridge runs under a
    # NoPythonScope opened before the core's release (Track A+B fix round
    # 1, B-m4).
    m = re.search(r"\bint release_walk_state\(\)\s*\{", code)
    assert m, "no release_walk_state"
    rw = _body(code, m.start())
    scope = re.search(r"\bNoPythonScope \w+;", rw)
    call = rw.index("aw::release_walk_state(b)")
    assert scope and scope.start() < call, rw
