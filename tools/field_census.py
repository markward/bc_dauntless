"""Field census: who reads, who writes and how often each App object field
changes, per sim tick, in a running game.

Stage 0 of the native App layer programme
(docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md):
it decides which fields C++ should own first. A field that changes every tick
but that Python rarely reads is cheap to move; one that SDK scripts read
constantly is not.

Dev tool, never imported by the engine. It is armed from inside a headless
game run by ``tools/field_census_mission.py`` (a wrapper around
``engine.dev_missions.combat_stress``)::

    OPEN_STBC_HOST_HEADLESS=1 DAUNTLESS_WINDOW_SIZE=1280x720 \\
    DAUNTLESS_MISSION=tools.field_census_mission DAUNTLESS_COMBAT_SHIPS=64 \\
    DAUNTLESS_DEV_VIEW=exterior DAUNTLESS_PROFILE_FRAMES=1500 \\
    DAUNTLESS_FIELD_CENSUS=<out.json> ./build/dauntless --developer

then ``uv run python tools/field_census.py <out.json>`` prints the summary.

What it counts, between frames ``DAUNTLESS_FIELD_CENSUS_FROM`` and
``DAUNTLESS_FIELD_CENSUS_TO`` after the mission's Initialize (defaults 300
and 900):

* **reads**: every attribute fetch on a ``TGObject`` (the root of every App
  object) that finds an entry in the instance ``__dict__``, keyed by class,
  name, the reader's owner (``sdk``: a stock script lifted from the install;
  ``mod``: a file under the mods folder; ``ours``: the project tree;
  ``other``: anything else, e.g. the standard library) and the frame
  profiler's open stage. C++ reading ``__dict__`` directly is not seen.
* **calls**: fetches of everything else (methods, class attributes), keyed by
  class, name and owner: the App surface each owner uses.
* **writes**: every ``setattr`` on a ``TGObject``, keyed like reads but
  without the stage. Native write-back stores into ``__dict__`` from C and is
  not seen here; ``changes`` sees it.
* **changes**: every ``DAUNTLESS_FIELD_CENSUS_EVERY`` frames (default 10) a
  snapshot of every object seen so far, and another one frame later; a field
  whose value differs between the two counts one change. Any writer is seen,
  native included, and in-place changes of a TGPoint3 or a list too (by
  value); a dict counts only when its length changes.

The hooks make the game several times slower, so the run falls into catch-up
(more sim ticks a frame). Everything is reported per sim tick, which the
slowdown does not change; per-frame work (the HUD, feeding the renderer) is
per tick of THIS run and so understated against a normal run.
"""
from __future__ import annotations

import json
import os
import sys
import weakref
from collections import defaultdict

OWNERS = ("sdk", "mod", "ours", "other")  # paths-guard: owner labels, not paths


# ── pure helpers (tested) ────────────────────────────────────────────────────

def classify_owner(filename: str, stock_root: str, mods_root: str,
                   project_root: str) -> str:
    """Whose code a code object's filename belongs to. The stock root is
    checked before the project root because a checkout's game folder may
    live inside the project."""
    if stock_root and filename.startswith(stock_root):
        return "sdk"  # paths-guard: owner label, not a path
    if mods_root and filename.startswith(mods_root):
        return "mod"
    if project_root and filename.startswith(project_root):
        return "ours"
    return "other"


def fingerprint(value):
    """A comparable stand-in for `value` that also changes when a mutable
    point or list changes in place."""
    t = type(value)
    if value is None or t in (int, float, str, bool, bytes):
        return value
    if t.__name__ == "TGPoint3" and hasattr(value, "x"):
        return ("P", value.x, value.y, value.z)
    if t is tuple:
        return ("T",) + tuple(fingerprint(v) for v in value)
    if t is list:
        return ("L",) + tuple(fingerprint(v) for v in value)
    if t is dict:
        return ("D", len(value))
    return ("O", id(value))


def summarise(data: dict) -> list:
    """One row per (class, field), per sim tick: reads by owner (and the top
    reading stages), Python writes by owner, observed changes per instance,
    and instances seen. Rows sorted by changes per tick, most first."""
    ticks = max(data.get("ticks", 0), 1)
    rows = {}

    def row(cls, name):
        r = rows.get((cls, name))
        if r is None:
            r = rows[(cls, name)] = {
                "cls": cls, "field": name,
                "reads": dict.fromkeys(OWNERS, 0.0), "read_stages": {},
                "writes": dict.fromkeys(OWNERS, 0.0),
                "changes_per_tick": 0.0, "instances": 0}
        return r

    for cls, name, owner, stage, n in data.get("reads", []):
        r = row(cls, name)
        r["reads"][owner] += n / ticks
        key = "%s:%s" % (owner, stage)
        r["read_stages"][key] = r["read_stages"].get(key, 0.0) + n / ticks
    for cls, name, owner, n in data.get("writes", []):
        row(cls, name)["writes"][owner] += n / ticks
    # A change between two snapshots one frame apart spans that frame's
    # ticks; `pair_ticks` is their sum over all pairs.
    pair_ticks = max(data.get("pair_ticks", 0), 1)
    pairs = max(data.get("pairs", 0), 1)
    changed = {}
    for cls, name, n in data.get("changes", []):
        row(cls, name)["changes_per_tick"] = n / pair_ticks
        changed[(cls, name)] = n
    instances = data.get("instances", {})
    for r in rows.values():
        r["instances"] = instances.get(r["cls"], 0)
        # Share of instances that changed between two frames: the clearer
        # measure for a field that changes every tick, since changes per
        # tick cannot exceed instances / ticks-per-frame.
        r["changed_share"] = (changed.get((r["cls"], r["field"]), 0)
                              / (pairs * r["instances"]) if r["instances"] else 0.0)
    return sorted(rows.values(), key=lambda r: -r["changes_per_tick"])


def calls_per_tick(data: dict, owners=("sdk", "mod")) -> list:
    """(per tick, owner, class, name) for the App surface `owners` fetch,
    most first."""
    ticks = max(data.get("ticks", 0), 1)
    out = [(n / ticks, owner, cls, name)
           for cls, name, owner, n in data.get("calls", []) if owner in owners]
    return sorted(out, reverse=True)


# ── the in-game census ───────────────────────────────────────────────────────

class _Census:
    def __init__(self, out, start, stop, every):
        self.out, self.start, self.stop, self.every = out, start, stop, every
        self.on = False
        self.frame = 0
        self.ticks = 0
        self.pairs = 0
        self.pair_ticks = 0
        self.reads = defaultdict(int)
        self.calls = defaultdict(int)
        self.writes = defaultdict(int)
        self.changes = defaultdict(int)
        self.seen = {}              # id -> weakref
        self.snap = None
        self.owner_cache = {}
        self.roots = ("", "", "")
        self.fp = None

    def owner(self, filename):
        o = self.owner_cache.get(filename)
        if o is None:
            o = self.owner_cache[filename] = classify_owner(filename, *self.roots)
        return o

    def stage(self):
        fp = self.fp
        stack = fp._scope_stack
        return stack[-1] if stack else (fp._open_name or "-")

    def see(self, obj):
        i = id(obj)
        if i not in self.seen:
            try:
                self.seen[i] = weakref.ref(obj)
            except TypeError:
                self.seen[i] = None

    def snapshot(self):
        snap = {}
        for i, ref in list(self.seen.items()):
            obj = ref() if ref is not None else None
            if obj is None:
                continue
            try:
                d = object.__getattribute__(obj, "__dict__")
            except AttributeError:
                continue
            snap[i] = (type(obj).__name__,
                       {k: fingerprint(v) for k, v in list(d.items())})
        return snap

    def compare(self, a, b):
        for i, (cls, fa) in a.items():
            other = b.get(i)
            if other is None:
                continue
            fb = other[1]
            for k, v in fa.items():
                if k in fb:
                    try:
                        same = v == fb[k]
                    except Exception:  # noqa: BLE001 -- odd __eq__: count it as changed
                        same = False
                    if not same:
                        self.changes[(cls, k)] += 1

    def end_frame(self, sim_ticks):
        self.frame += 1
        if self.frame == self.start:
            self.on = True
        if not self.on:
            return
        self.ticks += sim_ticks
        if self.snap is not None:
            self.on = False             # the snapshot itself is not counted
            b = self.snapshot()
            self.compare(self.snap, b)
            self.pairs += 1
            self.pair_ticks += sim_ticks
            self.snap = None
            self.on = True
        elif (self.frame - self.start) % self.every == 0:
            self.on = False
            self.snap = self.snapshot()
            self.on = True
        if self.frame >= self.stop:
            self.on = False
            self.write()

    def write(self):
        instances = defaultdict(int)
        for ref in self.seen.values():
            obj = ref() if ref is not None else None
            if obj is not None:
                instances[type(obj).__name__] += 1
        data = {
            "frames": self.stop - self.start, "ticks": self.ticks,
            "pairs": self.pairs, "pair_ticks": self.pair_ticks,
            "reads": [list(k) + [n] for k, n in self.reads.items()],
            "calls": [list(k) + [n] for k, n in self.calls.items()],
            "writes": [list(k) + [n] for k, n in self.writes.items()],
            "changes": [list(k) + [n] for k, n in self.changes.items()],
            "instances": dict(instances),
        }
        with open(self.out, "w") as fh:
            json.dump(data, fh)
        print("[field-census] wrote %s: %d ticks, %d snapshot pairs"
              % (self.out, self.ticks, self.pairs), file=sys.stderr)


_census = None


def arm() -> None:
    """Install the hooks (once). Does nothing without DAUNTLESS_FIELD_CENSUS."""
    global _census
    out = os.environ.get("DAUNTLESS_FIELD_CENSUS")
    if not out or _census is not None:
        return
    from engine import paths
    from engine.core import frame_profiler
    from engine.core.ids import TGObject

    env = os.environ.get
    c = _census = _Census(out, int(env("DAUNTLESS_FIELD_CENSUS_FROM", "300")),
                          int(env("DAUNTLESS_FIELD_CENSUS_TO", "900")),
                          int(env("DAUNTLESS_FIELD_CENSUS_EVERY", "10")))
    c.fp = frame_profiler
    c.roots = (str(paths.stock_scripts()), str(paths.mods_default_dir()),
               str(paths.PROJECT_ROOT))

    obj_ga = object.__getattribute__
    obj_sa = object.__setattr__
    getframe = sys._getframe

    def census_getattribute(self, name):
        value = obj_ga(self, name)
        if c.on and name[:2] != "__":
            owner = c.owner(getframe(1).f_code.co_filename)
            try:
                field = name in obj_ga(self, "__dict__")
            except AttributeError:
                field = False
            cls = type(self).__name__
            if field:
                c.reads[(cls, name, owner, c.stage())] += 1
                c.see(self)
            else:
                c.calls[(cls, name, owner)] += 1
        return value

    def census_setattr(self, name, value):
        obj_sa(self, name, value)
        if c.on:
            owner = c.owner(getframe(1).f_code.co_filename)
            c.writes[(type(self).__name__, name, owner)] += 1
            c.see(self)

    TGObject.__getattribute__ = census_getattribute
    TGObject.__setattr__ = census_setattr

    original_end_frame = frame_profiler.end_frame

    def census_end_frame(*args, **kwargs):
        c.end_frame(frame_profiler._sim_ticks)
        return original_end_frame(*args, **kwargs)

    frame_profiler.end_frame = census_end_frame
    print("[field-census] armed: frames %d-%d, snapshot pair every %d"
          % (c.start, c.stop, c.every), file=sys.stderr)


# ── the report ───────────────────────────────────────────────────────────────

def _fmt_reads(r):
    return " ".join("%s %.1f" % (o, r["reads"][o]) for o in OWNERS if r["reads"][o] >= 0.05)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
    data = json.load(open(argv[0]))
    limit = int(argv[1]) if len(argv) > 1 else 80
    rows = summarise(data)
    ticks = max(data["ticks"], 1)
    print("ticks %d, snapshot pairs %d (%d ticks)" % (
        data["ticks"], data["pairs"], data["pair_ticks"]))
    totals = {o: 0.0 for o in OWNERS}
    fetches = {o: 0.0 for o in OWNERS}
    for _c, _n, owner, _s, n in data["reads"]:
        totals[owner] += n / ticks
    for _c, _n, owner, n in data["calls"]:
        fetches[owner] += n / ticks
    print("field reads per tick by owner:   " + " ".join(
        "%s %.0f" % (o, totals[o]) for o in OWNERS))
    print("method/attr fetches per tick:    " + " ".join(
        "%s %.0f" % (o, fetches[o]) for o in OWNERS))
    print("\n%-20s %-34s %5s %6s %8s  %-22s %-14s %s" % (
        "class", "field", "inst", "chg%", "chg/tick", "reads/tick by owner",
        "py writes/tick", "top read stages"))
    for r in rows[:limit]:
        w = " ".join("%s %.1f" % (o, r["writes"][o]) for o in OWNERS if r["writes"][o] >= 0.05)
        stages = sorted(r["read_stages"].items(), key=lambda kv: -kv[1])[:3]
        s = ", ".join("%s %.1f" % (k.split(":", 1)[1], v) for k, v in stages if v >= 0.05)
        print("%-20s %-34s %5d %5.0f%% %8.2f  %-22s %-14s %s" % (
            r["cls"][:20], r["field"][:34], r["instances"], 100 * r["changed_share"],
            r["changes_per_tick"], _fmt_reads(r), w, s))
    print("\nApp surface fetched by SDK and mod scripts, per tick:")
    for n, owner, cls, name in calls_per_tick(data)[:limit // 2]:
        print("  %7.1f  %-4s %s.%s" % (n, owner, cls, name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
