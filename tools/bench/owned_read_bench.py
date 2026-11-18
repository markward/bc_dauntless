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

With --torpedo (Stage 7b Task 5 review M1) it also reads the torpedo
table's owned fields of a registered Torpedo (K3 table row), against the
same (d):

  t_p      an OwnedTorpFloat (`_damage`) read by its Python body
           (`_get_slow`, the `__get__` before the M1 fix), set back as the
           `__get__`
  t_c      an OwnedTorpFloat: the C base's torpedo-table read
  t_ref_p  an OwnedTorpRef (`_target_ship`) read by its Python body
  t_ref_c  an OwnedTorpRef: the C base's read

and calls, from Python, GetDamage() / GetTargetID() (C method descriptors
over the C reads) against the cost before the fix: their frozen Python
bodies (tests/helpers/oracle_app_getters.py) over the Python-bodied reads
(the t_p / t_ref_p torpedo). Prints spec §10's bound for each read: <= 2.5
x d, and >= 3 x faster than the Python body.

With --fields (Stage 7b Task 6b; spec §10, §11.3) it also reads REAL 7b
field names on real engine objects (a ship, its hull, subsystems, a shield,
a sensor, a torpedo system and tube, a repair bay, a weapon, a MetaNebula),
one per kind, each from Python and from C against the same (d), plus its
Python body (`_get_slow`, called from a Python loop: the read before the C
base), and prints spec §10's bound for its kind:

  scalar       <= 2.5 x d (py and C), >= 3x faster than its body
  ref          <= 4 x d   (py and C), >= 3x faster than its body
  point        <= 5 x d   from Python, >= 3x faster than its body
  aggregate    <= 8 x d   from Python, >= 3x faster than its body

`--fields a,b` reads only the fields whose attribute name is listed.

Each is read N times (default 10**6), median of R runs (default 7), two
ways: from Python bytecode (`o.f` in a loop) and from C (a PyObject_GetAttr
loop, the test-only `_dauntless_host._bench_getattr`). The Python-loop
figure includes the loop's own cost; `loop` is that cost alone (a loop
reading a local), printed so a net figure can be read off. Prints ns/read
and the build type, then the §3.2 rule's verdict on the raw figures.

    uv run python tools/bench/owned_read_bench.py [--reads N] [--runs R]
        [--torpedo] [--fields [NAME,...]]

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


class _PyTorpFloat(nc.OwnedTorpFloat):
    """(t_p): the Python body as the `__get__` (no C slot)."""
    __get__ = nc._OwnedTorp._get_slow


class _PyTorpRef(nc.OwnedTorpRef):
    """(t_ref_p): the Python body as the `__get__` (no C slot)."""
    __get__ = nc._OwnedTorp._get_slow


def measure_torpedo(n: int, runs: int, d: tuple) -> dict:
    """The torpedo table's reads (t_*) and the two torpedo getters, on
    registered torpedoes (the mirror configured by measure())."""
    from engine.appc import projectiles
    from engine.appc.projectiles import Torpedo
    sys.path.insert(0, str(ROOT))
    from tests.helpers import oracle_app_getters as oracle

    class _PyTorp(Torpedo):
        _damage = _PyTorpFloat()
        _target_ship = _PyTorpRef()

    target = App.ShipClass_Create("BenchTorpTarget")
    tc, tp = Torpedo(), _PyTorp()
    nc.torpedo_table_rebuild(projectiles._active)   # a clean table: rows
    for t in (tc, tp):
        projectiles.register(t)
        assert "_k3_row" in t.__dict__
        t.SetDamage(140.0)
        t._target_ship = target
    assert _h._descr_get_is_c(type(vars(Torpedo)["_damage"]))
    assert not _h._descr_get_is_c(_PyTorpFloat)
    res = {"d": d}
    for key, obj, attr in (("t_p", tp, "_damage"), ("t_c", tc, "_damage"),
                           ("t_ref_p", tp, "_target_ship"),
                           ("t_ref_c", tc, "_target_ship")):
        run = _py_loop(attr)
        run(obj, 1000)                      # warm (arms the C read)
        py = _median_ns(lambda k, run=run, obj=obj: run(obj, k), n, runs)
        c = statistics.median(_h._bench_getattr(obj, attr, n) / n
                              for _ in range(runs))
        res[key] = (py, c)
    calls = {
        "GetDamage()": "o.GetDamage()",
        "py GetDamage": "body_d(o)",
        "GetTargetID()": "o.GetTargetID()",
        "py GetTargetID": "body_t(o)",
    }
    for key, expr in calls.items():
        src = "def run(o, n):\n    for _ in range(n):\n        %s\n" % expr
        ns = {"body_d": oracle.Torpedo_GetDamage,
              "body_t": oracle.Torpedo_GetTargetID}
        exec(src, ns)
        run = ns["run"]
        # Before the fix: the Python bodies over the Python-bodied reads.
        obj = tp if key.startswith("py ") else tc
        run(obj, 1000)
        res[key] = (_median_ns(lambda k, run=run, obj=obj: run(obj, k), n,
                               runs), 0.0)
    for t in (tc, tp):
        projectiles.expire(t)
    return res


def torpedo_verdict(r: dict) -> list:
    """Spec §10's exit bound for the torpedo reads: [(text, held)]."""
    d_py, d_c = r["d"]
    out = []
    for c_key, p_key in (("t_c", "t_p"), ("t_ref_c", "t_ref_p")):
        c_py, c_c = r[c_key]
        p_py, p_c = r[p_key]
        out += [
            ("%s <= 2.5 x d from Python (%.1f <= %.1f)"
             % (c_key, c_py, 2.5 * d_py), c_py <= 2.5 * d_py),
            ("%s <= 2.5 x d from C (%.1f <= %.1f)"
             % (c_key, c_c, 2.5 * d_c), c_c <= 2.5 * d_c),
            ("%s >= 3x faster than %s from Python (%.1f x)"
             % (c_key, p_key, p_py / c_py), p_py >= 3 * c_py),
            ("%s >= 3x faster than %s from C (%.1f x)"
             % (c_key, p_key, p_c / c_c), p_c >= 3 * c_c),
        ]
    for c_key, p_key in (("GetDamage()", "py GetDamage"),
                         ("GetTargetID()", "py GetTargetID")):
        c_py, p_py = r[c_key][0], r[p_key][0]
        out.append(("%s >= 3x faster than its Python body (%.1f x)"
                    % (c_key, p_py / c_py), p_py >= 3 * c_py))
    return out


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


#: Spec §10's bounds per kind: (x d from Python, x d from C or None).
FIELD_BOUNDS = {"scalar": (2.5, 2.5), "ref": (4.0, 4.0), "point": (5.0, None),
                "aggregate": (8.0, None)}


def _field_kind(descr) -> str:
    if isinstance(descr, (nc.OwnedPoint, nc.OwnedOffset)):
        return "point"
    if isinstance(descr, nc.OwnedRef):
        return "ref"
    if isinstance(descr, nc.OwnedScalar):
        return "scalar"
    return "aggregate"


def _field_cases() -> list:
    """(label, object, attribute) for one real 7b field per kind, on real
    engine objects with values written the way the engine writes them."""
    from engine.appc import subsystems as ss
    from engine.appc import weapon_subsystems as ws
    from engine.appc.math import TGPoint3
    ship = App.ShipClass_Create("BenchFieldsShip")
    hull = ss.ShipSubsystem("BenchHull")
    kid = ss.ShipSubsystem("BenchKid")
    shield = ss.ShieldSubsystem("BenchShield")
    sensor = ss.SensorSubsystem("BenchSensor")
    repair = ss.RepairSubsystem("BenchRepair")
    tsys = ws.TorpedoSystem("BenchTorps")
    tube = ws.TorpedoTube("BenchTube")
    bank = ws.PhaserBank("BenchBank")
    neb = App.MetaNebula_Create()
    ship._radius = 2.0
    ship._hull = hull
    ship._shield_hull_box = ((0.0, 0.0, 0.0), (1.0, 2.0, 3.0))
    hull._position = TGPoint3(1.0, 2.0, 3.0)
    hull._children = [kid]
    hull._outer_shell_color = (1.0, 0.5, 0.25, 1.0)
    kid._parent_subsystem = hull
    shield._max_shields = [1.0] * 6
    shield._ramp_fraction = [0.5] * 6
    sensor._known_objects = {1, 2, 3}
    sensor._probe_ids = [4, 5]
    repair._queue = (kid,)
    bank._target_offset = TGPoint3(0.0, 1.0, 0.0)
    neb.SetupDamage(3, 4)
    neb._spheres = [(0.0, 0.0, 0.0, 1.0)] * 4
    neb._fbm = (1.0, 2.0, 3.0)
    return [
        ("ship._radius", ship, "_radius"),
        ("ship._scale", ship, "_scale"),
        ("subsystem._radius", hull, "_radius"),
        ("shield._is_on", shield, "_is_on"),
        ("shield.POWER_MODE", shield, "POWER_MODE"),
        ("hull._position", hull, "_position"),
        ("bank._target_offset", bank, "_target_offset"),
        ("kid._parent_subsystem", kid, "_parent_subsystem"),
        ("ship._hull", ship, "_hull"),
        ("hull._children", hull, "_children"),
        ("repair._queue", repair, "_queue"),
        ("hull._outer_shell_color", hull, "_outer_shell_color"),
        ("shield._max_shields", shield, "_max_shields"),
        ("shield._ramp_fraction", shield, "_ramp_fraction"),
        ("tube._reload_timers", tube, "_reload_timers"),
        ("sensor._known_objects", sensor, "_known_objects"),
        ("sensor._probe_ids", sensor, "_probe_ids"),
        ("repair._cannot_complete_notified", repair,
         "_cannot_complete_notified"),
        ("tsys._ammo_by_slot", tsys, "_ammo_by_slot"),
        ("ship._shield_hull_box", ship, "_shield_hull_box"),
        ("nebula._damage", neb, "_damage"),
        ("nebula._spheres", neb, "_spheres"),
        ("nebula._fbm", neb, "_fbm"),
    ]


def _descriptor(obj, attr):
    for klass in type(obj).__mro__:
        if attr in vars(klass):
            return klass, vars(klass)[attr]
    raise AttributeError(attr)


def measure_fields(n: int, runs: int, d: tuple, only=None) -> list:
    """[(label, kind, py, C, body, verdicts)] for _field_cases(), the mirror
    configured by measure(). `body` is the Python `_get_slow` from a Python
    loop; `verdicts` [(text, held)] by FIELD_BOUNDS."""
    d_py, d_c = d
    out = []
    for label, obj, attr in _field_cases():
        if only and attr not in only:
            continue
        klass, descr = _descriptor(obj, attr)
        kind = _field_kind(descr)
        getattr(obj, attr)                  # arms the C read
        run = _py_loop(attr)
        run(obj, 1000)
        py = _median_ns(lambda k, run=run: run(obj, k), n, runs)
        c = statistics.median(_h._bench_getattr(obj, attr, n) / n
                              for _ in range(runs))
        ns = {"g": descr._get_slow, "cls": klass}
        exec("def body(o, n):\n    for _ in range(n):\n        g(o, cls)\n",
             ns)
        body = ns["body"]
        body(obj, 1000)
        slow = _median_ns(lambda k, body=body: body(obj, k), n, runs)
        bpy, bc = FIELD_BOUNDS[kind]
        verdicts = [("<= %.1f x d from Python" % bpy, py <= bpy * d_py)]
        if bc is not None:
            verdicts.append(("<= %.1f x d from C" % bc, c <= bc * d_c))
        # Against the slow body AS IT IS NOW (over the raw read bindings):
        # stricter than the ruling's "today's Python __get__", which ran
        # over pybind11 bindings (spec §11.3 records those figures).
        verdicts.append((">= 3x faster than its body now (%.1f x)"
                         % (slow / py), slow >= 3 * py))
        out.append((label, kind, py, c, slow, verdicts))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--reads", type=int, default=10 ** 6)
    ap.add_argument("--runs", type=int, default=7)
    ap.add_argument("--torpedo", action="store_true",
                    help="also the torpedo table's reads and getters")
    ap.add_argument("--fields", nargs="?", const="", default=None,
                    help="also real 7b field names per kind (optionally a "
                         "comma list of attribute names)")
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
    if a.torpedo:
        t = measure_torpedo(a.reads, a.runs, r["d"])
        print("torpedo table (Stage 7b Task 5 review M1):")
        for k in ("t_p", "t_c", "t_ref_p", "t_ref_c", "GetDamage()",
                  "py GetDamage", "GetTargetID()", "py GetTargetID"):
            py, c = t[k]
            print("%-15s %12.1f %12.1f %12s" % (
                k, py, py - loop, "%.1f" % c if c else "-"))
        for text, held in torpedo_verdict(t):
            print("%-62s %s" % (text, "yes" if held else "NO"))
    if a.fields is not None:
        only = {x for x in a.fields.split(",") if x}
        d_py, d_c = r["d"]
        print("real fields (spec §10 bounds per kind; d %.1f / %.1f):"
              % (d_py, d_c))
        print("%-34s %-9s %8s %8s %8s %7s %7s  %s" % (
            "field", "kind", "py ns", "C ns", "body ns", "py/d", "C/d",
            "held"))
        for label, kind, py, c, slow, verdicts in measure_fields(
                a.reads, a.runs, r["d"], only):
            print("%-34s %-9s %8.1f %8.1f %8.1f %7.2f %7.2f  %s" % (
                label, kind, py, c, slow, py / d_py, c / d_c,
                "yes" if all(h for _, h in verdicts) else
                "NO (" + "; ".join(t for t, h in verdicts if not h) + ")"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
