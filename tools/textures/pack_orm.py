"""Pack a bridge texture's separate _rough / _metal maps into one _orm texture.

ORM = R occlusion, G roughness, B metalness. Occlusion is baked white (255);
a missing roughness map packs 255, a missing metal map packs 0 (the old
loader defaults). Source maps contribute their red channel only.

    python -m tools.textures.pack_orm <folder> [--verify-only]
"""
import argparse
import pathlib
import sys

from PIL import Image

_ROUGH_DEFAULT = 255
_METAL_DEFAULT = 0


def _red(path):
    return Image.open(path).convert("RGBA").split()[0]


def _find(folder, stem, suffix):
    """The `<stem><suffix>.tga` file in `folder`, extension case-insensitive."""
    want = (stem + suffix + ".tga").lower()
    for p in folder.iterdir():
        if p.name.lower() == want:
            return p
    return None


def _stems(folder):
    stems = set()
    for p in folder.iterdir():
        name = p.name
        low = name.lower()
        if not low.endswith(".tga"):
            continue
        base = name[:-4]
        for suffix in ("_rough", "_metal"):
            if base.lower().endswith(suffix):
                stems.add(base[: -len(suffix)])
    return sorted(stems)


def pack_folder(folder):
    """Write `<stem>_orm.tga` for every stem without one. Every stem's sizes
    are checked first: a mismatch raises before any file is written."""
    folder = pathlib.Path(folder)
    todo = []
    for stem in _stems(folder):
        if _find(folder, stem, "_orm") is not None:
            continue
        rough = _find(folder, stem, "_rough")
        metal = _find(folder, stem, "_metal")
        r = _red(rough) if rough else None
        m = _red(metal) if metal else None
        if r is not None and m is not None and r.size != m.size:
            raise ValueError(
                f"{stem}: rough is {r.size} but metal is {m.size}")
        todo.append((stem, r, m))
    written = []
    for stem, r, m in todo:
        size = (r or m).size
        white = Image.new("L", size, 255)
        if r is None:
            r = Image.new("L", size, _ROUGH_DEFAULT)
        if m is None:
            m = Image.new("L", size, _METAL_DEFAULT)
        out = folder / (stem + "_orm.tga")
        Image.merge("RGB", (white, r, m)).save(out, compression="tga_rle")
        written.append(out)
    return sorted(written)


def verify(orm, rough, metal):
    img = Image.open(orm).convert("RGB")
    _, g, b = img.split()
    want_g = _red(rough) if rough else Image.new("L", img.size, _ROUGH_DEFAULT)
    want_b = _red(metal) if metal else Image.new("L", img.size, _METAL_DEFAULT)
    if want_g.size != img.size or want_b.size != img.size:
        return False
    return g.tobytes() == want_g.tobytes() and b.tobytes() == want_b.tobytes()


def _main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=pathlib.Path)
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args(argv)
    folder = args.folder
    bad = 0
    if args.verify_only:
        for stem in _stems(folder):
            orm = _find(folder, stem, "_orm")
            if orm is None:
                print(f"{stem}: no _orm")
                continue
            ok = verify(orm, _find(folder, stem, "_rough"),
                        _find(folder, stem, "_metal"))
            print(f"{stem}: {'ok' if ok else 'MISMATCH'}")
            bad += not ok
        return 1 if bad else 0
    stems = _stems(folder)
    written = {p.name for p in pack_folder(folder)}
    for stem in stems:
        name = stem + "_orm.tga"
        print(f"{stem}: {'wrote ' + name if name in written else 'skipped (has _orm)'}")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
