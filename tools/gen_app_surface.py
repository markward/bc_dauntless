"""Regenerate engine/appc/app_surface_generated.py from the stbc.exe method dump.

Run:  uv run python tools/gen_app_surface.py          (dry run: prints a summary)
      uv run python tools/gen_app_surface.py --write  (rewrites the module)

Reads ONLY the committed Ghidra/probe exports, never the SDK.
"""
import csv
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXPORT = ROOT / "tools/probes/results/ghidra_export"
METHODS_CSV = EXPORT / "stbc_methods.csv"
CLASSES_CSV = EXPORT / "stbc_classes.csv"
OUT = ROOT / "engine/appc/app_surface_generated.py"

HEADER = '''"""The method surface of every BC class, measured from the ORIGINAL GAME.  GENERATED -- do not edit.

Regenerate with:  uv run python tools/gen_app_surface.py --write
Sources:          tools/probes/results/ghidra_export/stbc_methods.csv
                  tools/probes/results/ghidra_export/stbc_classes.csv

SURFACE maps each non-Ptr BC class to (direct_bases, introduced_names): the
names that class has and none of its direct bases has.  A class's whole
surface (inherited included) is surface_of(cls).  Names keep BC's spelling;
Ptr twins, dunders and scalar rows are excluded.
"""

'''


def load():
    """(surfaces, bases): full per-class name sets and direct-base tuples."""
    classes = {}
    with open(CLASSES_CSV, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["is_ptr"] != "1":
                classes[r["class"]] = tuple(b for b in r["direct_bases"].split("|") if b)
    full = {c: set() for c in classes}
    with open(METHODS_CSV, newline="") as fh:
        for r in csv.DictReader(fh):
            c, m = r["python_class"], r["method"]
            if c in full and m and not m.startswith("__"):
                full[c].add(m)
    return full, classes


def table():
    full, bases = load()
    out = {}
    for c in sorted(bases):
        inherited = set()
        for b in bases[c]:
            if b not in full:
                raise ValueError("%s names direct base %s, which is not a non-Ptr "
                                 "class of %s" % (c, b, CLASSES_CSV.name))
            inherited |= full[b]
        out[c] = (bases[c], tuple(sorted(full[c] - inherited)))
    return out


def render():
    out = [HEADER, "SURFACE: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {\n"]
    for c, (bases, names) in table().items():
        out.append("    %r: (%r, (\n" % (c, bases))
        for n in names:
            out.append("        %r,\n" % n)
        out.append("    )),\n")
    out.append("}\n\n_CACHE: dict[str, frozenset] = {}\n\n\n")
    out.append('''def surface_of(bc_class):
    """Every method name BC's `bc_class` has, inherited included (cached)."""
    got = _CACHE.get(bc_class)
    if got is None:
        bases, names = SURFACE[bc_class]
        got = frozenset(names).union(*(surface_of(b) for b in bases))
        _CACHE[bc_class] = got
    return got
''')
    return "".join(out)


if __name__ == "__main__":
    text = render()
    if "--write" in sys.argv:
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print("wrote %s" % OUT)
    else:
        old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        t = table()
        print("classes=%d introduced=%d; %s" % (
            len(t), sum(len(v[1]) for v in t.values()),
            "up to date" if old == text else "DIFFERS from %s (use --write)" % OUT))
