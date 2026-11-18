"""Owned-field read microbenchmark (native App layer Stage 7b Task 1, spec
docs/superpowers/specs/2026-11-18-native-app-stage7b-config-fields-design.md
§3.2: the Q5 decision, a C descriptor base vs per-getter C replicas).

Boots nothing: no game, no mission. It imports App and calls
native_combat.configure() in this bare process (Stage 7a), registers one
test-only ShipSubsystem with a Subsystem row, and reads five fields of it:

  d      a mirrored NativeField(float): a plain instance-dict read
  p      an OwnedScalar(float) read by its Python body (`_get_slow`, the
         `__get__` before Stage 7b), set back as the `__get__`
  c      an OwnedScalar(float): the C base's read (OwnedDescr, option A)
  p_ref  an OwnedRef read by its Python body (combat_get_ref, then
         combat_row_object through the 7e row object table)
  c_ref  an OwnedRef: the C base's read

Each is read N times (default 10**6), median of R runs (default 7), two
ways: from Python bytecode (`o.f` in a loop) and from C (a PyObject_GetAttr
loop, the test-only `_dauntless_host._bench_getattr`). The Python-loop
figure includes the loop's own cost; `loop` is that cost alone (a loop
reading a local), printed so a net figure can be read off. Prints ns/read
and the build type, then the §3.2 rule's verdict on the raw figures.

    uv run python tools/bench/owned_read_bench.py [--reads N] [--runs R]

It runs on the build in build/ (never reconfigure it).
"""
from __future__ import annotations

import argparse
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "build" / "python"))

import App  # noqa: E402,F401  (the engine's App surface, as a test has it)
import _dauntless_host as _h  # noqa: E402

from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.subsystems import ShipSubsystem  # noqa: E402


class _PyScalar(nc.OwnedScalar):
    """(p): the Python body as the `__get__` (no C slot)."""
    __get__ = nc.OwnedField._get_slow


class _PyRef(nc.OwnedRef):
    """(p_ref): the Python body as the `__get__` (no C slot)."""
    __get__ = nc.OwnedRef._get_slow


class _Bench(ShipSubsystem):
    d = nc.NativeField(float, key="_length")
    p = _PyScalar(float, key="_max_damage_distance")
    c = nc.OwnedScalar(float, key="_max_damage")
    p_ref = _PyRef("Object", key="_held_target")
    c_ref = nc.OwnedRef("Object", key="_target")

    def __init__(self) -> None:     # registered by hand below
        pass


class _Ship:
    def GetObjID(self):
        return 1


def _build_type() -> str:
    cache = ROOT / "build" / "CMakeCache.txt"
    try:
        m = re.search(r"^CMAKE_BUILD_TYPE:STRING=(.*)$", cache.read_text(),
                      re.M)
    except OSError:
        return "unknown"
    return m.group(1) if m else "unknown"


def _py_loop(attr: str):
    if attr == "loop":
        src = "def run(o, n):\n    x = o\n    for _ in range(n):\n        x\n"
    else:
        src = ("def run(o, n):\n    for _ in range(n):\n        o.%s\n"
               % attr)
    ns: dict = {}
    exec(src, ns)
    return ns["run"]


def _median_ns(fn, n: int, runs: int) -> float:
    out = []
    for _ in range(runs):
        t0 = time.perf_counter_ns()
        fn(n)
        out.append((time.perf_counter_ns() - t0) / n)
    return statistics.median(out)


def measure(n: int, runs: int) -> dict:
    nc.configure({})
    o, ship = _Bench(), _Ship()
    nc.register(o, "Subsystem")
    nc.register(ship, "Object")
    o.d, o.p, o.c = 1.5, 2.5, 3.5
    o.p_ref = ship
    o.c_ref = ship
    assert o.p_ref is ship and o.c_ref is ship and o.c == 3.5
    assert _h._descr_get_is_c(type(_Bench.__dict__["c"]))
    assert not _h._descr_get_is_c(type(_Bench.__dict__["p"]))
    res = {}
    for attr in ("loop", "d", "p", "c", "p_ref", "c_ref"):
        run = _py_loop(attr)
        run(o, 1000)                        # warm (arms the C read)
        py = _median_ns(lambda k, run=run: run(o, k), n, runs)
        c = 0.0
        if attr != "loop":
            # The C loop's own time, measured inside the binding.
            c = statistics.median(_h._bench_getattr(o, attr, n) / n
                                  for _ in range(runs))
        res[attr] = (py, c)
    return res


def verdict(r: dict) -> list:
    """Spec §3.2's rule 1-3 on the raw figures: [(text, held)]."""
    d_py, d_c = r["d"]
    p_py, p_c = r["p"]
    c_py, c_c = r["c"]
    cr_py, cr_c = r["c_ref"]
    return [
        ("1. c <= 1.5 x d from Python (%.1f <= %.1f)" % (c_py, 1.5 * d_py),
         c_py <= 1.5 * d_py),
        ("1. c <= 1.5 x d from C (%.1f <= %.1f)" % (c_c, 1.5 * d_c),
         c_c <= 1.5 * d_c),
        ("2. c at least 3x faster than p from Python (%.1f x)"
         % (p_py / c_py), p_py >= 3 * c_py),
        ("2. c at least 3x faster than p from C (%.1f x)" % (p_c / c_c),
         p_c >= 3 * c_c),
        ("3. c_ref <= 2 x d from Python (%.1f <= %.1f)"
         % (cr_py, 2 * d_py), cr_py <= 2 * d_py),
        ("3. c_ref <= 2 x d from C (%.1f <= %.1f)" % (cr_c, 2 * d_c),
         cr_c <= 2 * d_c),
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--reads", type=int, default=10 ** 6)
    ap.add_argument("--runs", type=int, default=7)
    a = ap.parse_args(argv)
    r = measure(a.reads, a.runs)
    print("build type: %s   python %s   reads %d x median of %d"
          % (_build_type(), sys.version.split()[0], a.reads, a.runs))
    loop = r["loop"][0]
    print("%-6s %12s %12s %12s" % ("read", "py ns", "py-loop ns", "C ns"))
    for k in ("loop", "d", "p", "c", "p_ref", "c_ref"):
        py, c = r[k]
        print("%-6s %12.1f %12.1f %12s" % (
            k, py, py - loop if k != "loop" else 0.0,
            "-" if k == "loop" else "%.1f" % c))
    rules = verdict(r)
    for text, held in rules:
        print("%-62s %s" % (text, "yes" if held else "NO"))
    print("rule 1-3: %s" % ("A (the C base)" if all(h for _, h in rules)
                            else "B (per-getter replicas)"))
    print("(ruled A by the controller, 2026-11-18: spec §3.2 Outcome)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
