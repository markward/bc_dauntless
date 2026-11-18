"""Identity and diff between Blender OBJ exports and the original NIF shapes.

Blender does not preserve vertex order across import, so identity goes by
position (POS_TOL), never by index. Between base.obj and edit.obj (both
written by Blender from the same mesh) surviving vertices keep their
relative order and new vertices are appended, so `correspond` finds the
order-preserving matching that best agrees on position and connectivity,
refusing when it is ambiguous.

diff_shape records moves, UV edits, removed faces (every NIF triangle on the
face's welded vertex set, duplicates and reversed twins included), added
triangles and new vertices. A value equal to an original's (a snapped
position, a shared UV) is stored as a reference to it (spec §6.2). A
changed albedo (by map_Kd basename, one per object, file present in the
overlay or stock texture dir) is recorded as the edit's "albedo" key; when
that albedo is frame 0 of a numbered run (<stem>_0 .. <stem>_{N-1}, N >= 2)
the run is recorded too, as "flipbook".

Edit objects with no stock shape behind them are ADDED shapes (added-shapes
spec §4-§6): `classify` sorts them out by exact name and `diff_added` turns
each into a record of whole-shape vertices and triangles, positions as
references to originals (plus an offset), never a coordinate."""
import re
from dataclasses import dataclass
from pathlib import Path

from tools.shape_diff import ShapeDiffError, frames, obj_io, triangulate
from tools.shape_diff.payload import Ref

POS_TOL = 1e-4
_CELL = 1e-3   # spatial hash cell; > POS_TOL so a 3x3x3 probe suffices
_IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _grid(points, cell=_CELL):
    g = {}
    for i, p in enumerate(points):
        g.setdefault(tuple(int(c // cell) for c in p), []).append(i)
    return g


def _near(grid, points, p):
    cx, cy, cz = (int(c // _CELL) for c in p)
    out = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for i in grid.get((cx + dx, cy + dy, cz + dz), ()):
                    q = points[i]
                    if max(abs(q[0] - p[0]), abs(q[1] - p[1]), abs(q[2] - p[2])) <= POS_TOL:
                        out.append(i)
    return sorted(out)


class _RingGrid:
    """Nearest-point search over `_grid` cells, sized to about one point per
    cell over the points' bounding box (the POS_TOL cells would need
    thousands of empty rings to reach an original a unit away). Rings of
    cells widen around the query until no unvisited cell can hold anything
    nearer than the best found."""

    def __init__(self, points):
        if not points:
            raise ShapeDiffError("the NIF has no original vertex to place an added vertex by")
        lo = [min(p[k] for p in points) for k in range(3)]
        hi = [max(p[k] for p in points) for k in range(3)]
        extent = max(h - l for h, l in zip(hi, lo))
        self.cell = max(extent / len(points) ** (1 / 3), _CELL)
        self.points = points
        self.grid = _grid(points, self.cell)
        self.lo = [min(c[k] for c in self.grid) for k in range(3)]
        self.hi = [max(c[k] for c in self.grid) for k in range(3)]

    def _ring(self, c, r):
        """Cells at Chebyshev distance `r` from cell `c`, clipped to the
        occupied box."""
        def span(k):
            return range(max(c[k] - r, self.lo[k]), min(c[k] + r, self.hi[k]) + 1)
        for x in span(0):
            for y in span(1):
                if abs(x - c[0]) == r or abs(y - c[1]) == r:
                    zs = span(2)
                else:
                    zs = [z for z in {c[2] - r, c[2] + r} if self.lo[2] <= z <= self.hi[2]]
                for z in zs:
                    yield x, y, z

    def nearest(self, p, keys):
        c = [int(x // self.cell) for x in p]
        start = max(max(self.lo[k] - c[k], c[k] - self.hi[k], 0) for k in range(3))
        reach = max(max(c[k] - self.lo[k], self.hi[k] - c[k]) for k in range(3))
        best = None
        for r in range(start, reach + 1):
            for cell in self._ring(c, r):
                for i in self.grid.get(cell, ()):
                    cand = (sum((a - b) ** 2 for a, b in zip(self.points[i], p)), keys[i])
                    if best is None or cand < best:
                        best = cand
            # every unvisited point lies at least r cells (r * cell) away
            if best is not None and best[0] < (r * self.cell) ** 2:
                break
        return best[1]


class NifIndex:
    """Every ORIGINAL vertex of every shape in the NIF, in model space, for
    reference detection (spec §6.2): a value Mark's edit shares with an
    original is stored as an index to it, never as BC's number."""

    def __init__(self, shapes):
        self.shapes = {s["block"]: s for s in shapes}
        self._keys, self._points = [], []
        for s in shapes:
            for v, p in enumerate(s["vertices"]):
                self._keys.append((s["block"], v))
                self._points.append(p)
        self._grid = _grid(self._points)
        self._rings = None          # nearest(): built on first use
        self._uv_cells = None       # uv_ref_any(): built on first use
        self._tris_of = {}          # block -> vertex -> triangles using it

    def _at(self, p):
        return [self._keys[i] for i in _near(self._grid, self._points, p)]

    def _uv_of(self, key):
        uvs = self.shapes[key[0]]["uvs"]
        return uvs[key[1]] if key[1] < len(uvs) else None

    def _own_uv(self, uv, pos_ref):
        """`pos_ref` itself when that original's UV0 is `uv`."""
        if pos_ref is not None and _uv_equal(self._uv_of((pos_ref.block, pos_ref.vertex)), uv):
            return Ref(pos_ref.block, pos_ref.vertex)
        return None

    def nearest(self, p):
        """Ref to the original nearest model-space `p` anywhere in the NIF;
        ties go to the lowest (block, vertex)."""
        if self._rings is None:
            self._rings = _RingGrid(self._points)
        return Ref(*self._rings.nearest(p, self._keys))

    def uv_ref_any(self, uv, pos_ref, p):
        """Ref for UV0 `uv` of an ADDED shape's vertex at model-space `p`
        whose position resolved to `pos_ref` (or None), searching every
        shape: that same original if its UV0 matches; else the lowest
        (block, vertex) AT `p` with that UV0; else the lowest anywhere with
        it; else None (the UV is new, a literal)."""
        if uv is None:
            return None
        own = self._own_uv(uv, pos_ref)
        if own is not None:
            return own
        found = [k for k in self._at(p) if _uv_equal(self._uv_of(k), uv)]
        if not found:
            found = self._uv_owners(uv)
        return Ref(*min(found)) if found else None

    def _uv_owners(self, uv):
        if self._uv_cells is None:
            self._uv_cells = {}
            for key in self._keys:
                t = self._uv_of(key)
                if t is not None:
                    cell = (int(t[0] // _UV_CELL), int(t[1] // _UV_CELL))
                    self._uv_cells.setdefault(cell, []).append(key)
        cu, cv = int(uv[0] // _UV_CELL), int(uv[1] // _UV_CELL)
        return [k for du in (-1, 0, 1) for dv in (-1, 0, 1)
                for k in self._uv_cells.get((cu + du, cv + dv), ())
                if _uv_equal(self._uv_of(k), uv)]

    def coincident_triangles(self, pts):
        """(block, triangle) of every original triangle whose corners sit
        (POS_TOL) one on each of the three model-space `pts`, in any order
        or winding."""
        at = [self._at(q) for q in pts]
        out = set()
        for b in set.intersection(*({blk for blk, _ in a} for a in at)):
            corners = [{v for blk, v in a if blk == b} for a in at]
            tris = self._triangles_of(b)
            for t in {t for v in corners[0] for t in tris.get(v, ())}:
                tri = self.shapes[b]["triangles"][t]
                if _distinct_corners([{c for c in range(3) if tri[c] in s} for s in corners]):
                    out.add((b, t))
        return out

    def _triangles_of(self, block):
        if block not in self._tris_of:
            by_vertex = {}
            for t, tri in enumerate(self.shapes[block]["triangles"]):
                for v in tri:
                    by_vertex.setdefault(v, []).append(t)
            self._tris_of[block] = by_vertex
        return self._tris_of[block]

    def position_ref(self, p, target):
        """Ref to an original within POS_TOL of model-space `p`: the target
        shape's own first, then the lowest block, then the lowest index."""
        found = self._at(p)
        if not found:
            return None
        block, v = min(found, key=lambda k: (k[0] != target, k[0], k[1]))
        return Ref(block, v)

    def uv_ref(self, uv, pos_ref, target, p):
        """Ref for UV0 `uv` of a vertex at model-space `p` whose position
        resolved to `pos_ref` (or None): that same original if its UV0
        matches; else the lowest target-shape original AT `p` with that UV0;
        else the lowest target-shape original anywhere with it (the value is
        identical, and it keeps BC's number out of the payload); else None."""
        if uv is None:
            return None
        own = self._own_uv(uv, pos_ref)
        if own is not None:
            return own
        tuvs = self.shapes[target]["uvs"]
        here = [v for b, v in self._at(p) if b == target and _uv_equal(tuvs[v], uv)]
        if here:
            return Ref(target, min(here))
        anywhere = next((v for v, t in enumerate(tuvs) if _uv_equal(t, uv)), None)
        return None if anywhere is None else Ref(target, anywhere)


def identify(shape: dict, mesh) -> list:
    pts = shape["vertices"]
    grid = _grid(pts)
    ids = []
    for k, p in enumerate(mesh.positions):
        found = _near(grid, pts, p)
        if not found:
            raise ShapeDiffError(
                f"block {shape['block']}: OBJ vertex {k} at {p} matches no original "
                f"vertex (was base.obj exported unaltered with default axes?)")
        ids.append(found)
    return ids


def _face_key(face):
    """Rotation-invariant, winding-preserving key over vertex indices."""
    vs = [v for v, _ in face]
    k = vs.index(min(vs))
    return tuple(vs[k:] + vs[:k])


def _rotate_face(face):
    """Rotate a face's corners the same way `_face_key` rotates its vertex
    indices, so a base/edit pair sharing a key line up corner-for-corner."""
    vs = [v for v, _ in face]
    k = vs.index(min(vs))
    return face[k:] + face[:k]


UV_TOL = 1e-5
_UV_CELL = 1e-4  # UV hash cell; > UV_TOL so a 3x3 probe suffices


def _uv_equal(a, b):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(a[0] - b[0]) <= UV_TOL and abs(a[1] - b[1]) <= UV_TOL


def _paired_faces(base_faces, edit_faces):
    """Pair each base face with its edit counterpart by the same
    rotation-invariant face-key match the topology check above already
    requires, with corners rotation-aligned so the k-th base corner lines up
    with the k-th edit corner."""
    base_sorted = sorted(((_face_key(f), _rotate_face(f)) for f in base_faces),
                         key=lambda x: x[0])
    edit_sorted = sorted(((_face_key(f), _rotate_face(f)) for f in edit_faces),
                         key=lambda x: x[0])
    return [(bf, ef) for (_, bf), (_, ef) in zip(base_sorted, edit_sorted)]


def _source_corners(shape, ids, face):
    """Per corner of a base face, the originals the NIF triangle(s) it was
    exported from place there -- [] per corner when no triangle matches.
    Separates same-UV copies at one position (b0331's side/end/top corner
    copies all carry one UV), which the UV test alone cannot."""
    if len(face) != 3:
        return None
    owner = {o: v for v, origs in enumerate(ids) for o in origs}
    nif_uvs = shape["uvs"]
    want = sorted(v for v, _ in face)
    out = [set() for _ in face]
    for t in shape["triangles"]:
        if sorted(owner.get(o, -1) for o in t) != want:
            continue
        for perm in ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)):
            picks = [t[p] for p in perm]
            if all(owner[o] == v
                   and _uv_equal(nif_uvs[o] if o < len(nif_uvs) else None, uv)
                   for o, (v, uv) in zip(picks, face)):
                for k, o in enumerate(picks):
                    out[k].add(o)
    return out if all(out) else None


def _resolve_uv_edits(block, shape, ids, base_faces, edit_faces):
    """Per-original-vertex UV edits (spec §5.3), plus the faces that need a
    vertex split. obj_io.write_obj welds positions, so a corner's OBJ vertex
    may map to several original vertices at a seam. The NIF triangle the face
    came from names the original at each corner; failing that, the corner's
    UV (written per-corner, never per weld group) picks out which original(s)
    it is, by matching the NIF's own UV0.

    An original whose corners disagree on the new UV (a seam through a vertex
    BC never split) keeps the UV most of its corners show -- a tie goes to
    the lowest face key -- and every face showing another UV there is
    returned in `split` (as its OBJ vertex set): diff_shape removes it (every
    NIF copy) and re-adds it, so that corner becomes an added vertex placed
    by reference to the original. Returns (uvs, split)."""
    nif_uvs = shape["uvs"]
    corners = []                       # (original, new uv, face vertex set)
    for bf, ef in _paired_faces(base_faces, edit_faces):
        vset = frozenset(v for v, _ in bf)
        sources = _source_corners(shape, ids, bf)
        for k, ((bv, buv), (_, euv)) in enumerate(zip(bf, ef)):
            if buv is None:
                continue
            if sources is not None:
                candidates = sorted(sources[k])
            else:
                candidates = [orig for orig in ids[bv] if _uv_equal(nif_uvs[orig], buv)]
            if not candidates:
                raise ShapeDiffError(
                    f"block {block}: OBJ vertex {bv} UV {buv} matches no original "
                    f"vertex's UV (base.obj doesn't match the NIF)")
            if euv is None:
                raise ShapeDiffError(
                    f"block {block}: OBJ vertex {bv} lost its UV in edit.obj")
            for orig in candidates:
                corners.append((orig, euv, vset))
    split = set()
    while True:
        by_orig = {}
        for orig, euv, vset in corners:
            if vset not in split:
                by_orig.setdefault(orig, []).append((euv, vset))
        more = set()
        for vals in by_orig.values():
            groups = []                # [uv, corner count], first seen first
            for euv, _ in vals:
                for g in groups:
                    if _uv_equal(g[0], euv):
                        g[1] += 1
                        break
                else:
                    groups.append([euv, 1])
            if len(groups) > 1:
                keep = max(groups, key=lambda g: g[1])[0]
                more |= {vset for euv, vset in vals if not _uv_equal(euv, keep)}
        if not more:
            break
        split |= more
    uvs = {orig: vals[0][0] for orig, vals in by_orig.items()
           if not _uv_equal(vals[0][0], nif_uvs[orig])}
    return uvs, split


def _same_pos(p, q):
    return max(abs(a - b) for a, b in zip(p, q)) <= POS_TOL


def _neighbours(mesh):
    """Vertex -> set of vertices sharing a face edge with it."""
    out = [set() for _ in mesh.positions]
    for f in mesh.faces:
        vs = [v for v, _ in f]
        for i, v in enumerate(vs):
            for w in (vs[i - 1], vs[(i + 1) % len(vs)]):
                if w != v:
                    out[v].add(w)
    return out


def _corner_uvs(mesh):
    out = [[] for _ in mesh.positions]
    for f in mesh.faces:
        for v, uv in f:
            if uv is not None and not any(_uv_equal(uv, u) for u in out[v]):
                out[v].append(uv)
    return out


def _pair_weights(base, edit):
    """Sparse agreement score per (edit, base) pair (spec §5.2): 4 for the
    same position, plus 2 per edit neighbour that sits where one of the base
    vertex's neighbours sits, plus 1 when the pair already scores and a
    corner UV of one equals a corner UV of the other (a moved survivor keeps
    its UVs; it only breaks ties, never creates a candidate).
    Matching-independent, so it can drive one DP."""
    grid = _grid(base.positions)
    bn, en = _neighbours(base), _neighbours(edit)
    buv, euv = _corner_uvs(base), _corner_uvs(edit)
    weights = {}
    for e, ep in enumerate(edit.positions):
        w = {}
        for b in _near(grid, base.positions, ep):
            w[b] = w.get(b, 0) + 4
        agree = {}
        for e2 in en[e]:
            for b2 in _near(grid, base.positions, edit.positions[e2]):
                for b in bn[b2]:
                    agree.setdefault(b, set()).add(e2)
        for b, es in agree.items():
            w[b] = w.get(b, 0) + 2 * len(es)
        for b in w:
            if any(_uv_equal(u, v) for u in euv[e] for v in buv[b]):
                w[b] += 1
        if w:
            weights[e] = w
    return weights


def _best_monotone_matching(weights, nb):
    """Max-weight order-preserving matching over the positive-weight pairs
    (a heaviest chain strictly increasing in both indices), with the number
    of distinct optimal matchings saturated at 2. Fenwick tree over base
    index holding (score, count, last pair)."""
    size = nb + 1
    t_val = [0] * size
    t_cnt = [0] * size
    t_arg = [None] * size
    pred = {}

    def query(i):                       # best chain ending at base index < i
        best, cnt, arg = 0, 1, None     # the empty chain
        while i > 0:
            v = t_val[i]
            if t_cnt[i]:
                if v > best:
                    best, cnt, arg = v, t_cnt[i], t_arg[i]
                elif v == best:
                    cnt = min(2, cnt + t_cnt[i])
            i -= i & -i
        return best, cnt, arg

    def update(i, v, c, a):
        i += 1
        while i < size:
            if not t_cnt[i] or v > t_val[i]:
                t_val[i], t_cnt[i], t_arg[i] = v, c, a
            elif v == t_val[i]:
                t_cnt[i] = min(2, t_cnt[i] + c)
            i += i & -i

    opt, opt_cnt, opt_arg = 0, 1, None
    for e in sorted(weights):
        row = []
        for b, w in sorted(weights[e].items()):
            v, c, a = query(b)
            row.append((b, v + w, c, a))
        for b, v, c, a in row:
            pred[(e, b)] = a
            update(b, v, c, (e, b))
            if v > opt:
                opt, opt_cnt, opt_arg = v, c, (e, b)
            elif v == opt:
                opt_cnt = min(2, opt_cnt + c)
    chain = []
    while opt_arg is not None:
        chain.append(opt_arg)
        opt_arg = pred[opt_arg]
    return dict(reversed(chain)), opt_cnt


def _window(corr, e, nb, anchors):
    """Open base-index interval an unmatched edit vertex `e` may take
    without breaking the order of the non-anchored matches (anchors are
    position-certain and may sit in any order)."""
    lo = max((b for k, b in enumerate(corr[:e]) if b is not None and k not in anchors),
             default=-1)
    hi = min((b for k, b in enumerate(corr[e + 1:], e + 1)
              if b is not None and k not in anchors), default=nb)
    return lo, hi


def _base_face_keys(base):
    return {frozenset(v for v, _ in f): _face_key(f) for f in base.faces}


def _flips(face_keys, mapped):
    """True if `mapped` (base indices, edit winding) is a base face's vertex
    set wound the other way."""
    key = face_keys.get(frozenset(mapped))
    if key is None or len(set(mapped)) != len(mapped):
        return False
    k = mapped.index(min(mapped))
    return tuple(mapped[k:] + mapped[:k]) != key


def _newell(points):
    n = [0.0, 0.0, 0.0]
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    return n


def _drop_flipping_pairs(base, edit, corr, used, anchors):
    """An edit face that lands, under the pairing, on a base face wound the
    other way is either a genuine flip or not that face at all. Which, the
    geometry says: if the edit face still FACES THE SAME WAY as the base
    face (Newell normals agree), a corner sits on the other side of its
    opposite edge -- the original was deleted and a new vertex took its
    neighbours (b0395: new vertices below a deleted middle row). Those
    pairings are undone (non-anchored corners only), and their faces are
    re-derived as added. If the edit face faces the OTHER way, it is a real
    flip of a surviving face (a normal flipped in Blender): the pairing
    stays and diff_shape refuses it -- never shipped as a back-face."""
    base_faces = {frozenset(v for v, _ in f): [base.positions[v] for v, _ in f]
                  for f in base.faces}
    face_keys = _base_face_keys(base)
    changed = True
    while changed:
        changed = False
        for f in edit.faces:
            vs = [v for v, _ in f]
            mapped = [corr[v] for v in vs]
            if None in mapped or not _flips(face_keys, mapped):
                continue
            ne = _newell([edit.positions[v] for v in vs])
            nb = _newell(base_faces[frozenset(mapped)])
            if sum(a * b for a, b in zip(ne, nb)) <= 0:
                continue                        # a real flip: refused later
            for v in vs:
                if v not in anchors and corr[v] is not None:
                    used.discard(corr[v])
                    corr[v] = None
                    changed = True


def _propagate_by_faces(base, edit, corr, used, anchors):
    """Match an unmatched edit vertex through a face whose other corners are
    matched: if every such face maps onto base faces that add exactly one
    unmatched base vertex inside its order window, and only one, take it."""
    nb = len(base.positions)
    face_keys = _base_face_keys(base)
    base_faces_of = {}
    for f in base.faces:
        fs = frozenset(v for v, _ in f)
        for v in fs:
            base_faces_of.setdefault(v, set()).add(fs)
    changed = True
    while changed:
        changed = False
        for e in range(len(corr)):
            if corr[e] is not None:
                continue
            lo, hi = _window(corr, e, nb, anchors)
            cands = set()
            for f in edit.faces:
                vs = [v for v, _ in f]
                if e not in vs:
                    continue
                others = [corr[v] for v in vs if v != e]
                if None in others or len(set(others)) != len(vs) - 1:
                    continue
                img = frozenset(others)
                for bf in base_faces_of.get(others[0], ()):
                    if len(bf) == len(vs) and img < bf:
                        (b,) = bf - img
                        mapped = [b if v == e else corr[v] for v in vs]
                        if b not in used and lo < b < hi and not _flips(face_keys, mapped):
                            cands.add(b)
            if len(cands) == 1:
                b = cands.pop()
                corr[e] = b
                used.add(b)
                changed = True


def _fill_equal_gaps(base, edit, corr, used, anchors):
    """A run of unmatched edit vertices facing as many unmatched base
    vertices in its order window is taken in order -- but only if every edit
    face touching the run then maps onto a base face (a pure move, e.g. a
    whole island translated). Anything else stays new/deleted."""
    nb = len(base.positions)
    face_keys = _base_face_keys(base)
    e = 0
    while e < len(corr):
        if corr[e] is not None:
            e += 1
            continue
        run = [e]
        while run[-1] + 1 < len(corr) and corr[run[-1] + 1] is None:
            run.append(run[-1] + 1)
        lo, hi = _window(corr, e, nb, anchors)
        free = [b for b in range(lo + 1, hi) if b not in used]
        if len(free) == len(run):
            trial = list(corr)
            for k, b in zip(run, free):
                trial[k] = b
            touched = set(run)
            faces = [f for f in edit.faces if touched.intersection(v for v, _ in f)]
            if faces and all(None not in [trial[v] for v, _ in f]
                             and frozenset(trial[v] for v, _ in f) in face_keys
                             and not _flips(face_keys, [trial[v] for v, _ in f])
                             for f in faces):
                corr[:] = trial
                used.update(free)
        e = run[-1] + 1


def _anchors(base, edit):
    """edit -> base pairs whose positions coincide one-to-one in BOTH
    directions (the only base vertex at the edit vertex's position, and the
    only edit vertex at that base vertex's). Order-free: separate/join can
    return survivors in any order, and position alone settles these."""
    bgrid, egrid = _grid(base.positions), _grid(edit.positions)
    out = {}
    for e, ep in enumerate(edit.positions):
        bs = _near(bgrid, base.positions, ep)
        if len(bs) == 1 and _near(egrid, edit.positions, base.positions[bs[0]]) == [e]:
            out[e] = bs[0]
    return out


def _proximity(base, edit, weights):
    """+4 on a scoring pair when each is the other's strictly nearest
    candidate: a survivor that moved a little beats a new vertex that merely
    shares more neighbours with the original (b0688). Ties earn nothing."""
    def d2(e, b):
        return sum((x - y) ** 2 for x, y in zip(edit.positions[e], base.positions[b]))
    best_b, best_e = {}, {}
    for e, w in weights.items():
        for b in w:
            d = d2(e, b)
            for key, other, table in ((e, b, best_b), (b, e, best_e)):
                cur = table.get(key)
                if cur is None or d < cur[0]:
                    table[key] = (d, other, False)
                elif d == cur[0] and other != cur[1]:
                    table[key] = (d, cur[1], True)          # tied: no nearest
    bonus = set()
    for e, w in weights.items():
        for b in w:
            nb_, ne_ = best_b[e], best_e[b]
            if nb_[1] == b and ne_[1] == e and not nb_[2] and not ne_[2]:
                w[b] += 4
                bonus.add((e, b))
    return bonus


def correspond(block, base, edit):
    """edit vertex index -> base vertex index, or None for a NEW vertex
    (spec §5.2). Pairs whose positions coincide one-to-one are anchored in
    any order (`_anchors`). The rest (moved survivors, new and deleted
    vertices, non-unique position claims) are paired by the order-preserving
    matching that maximises agreement -- Blender keeps survivors in relative
    order and appends new vertices -- then extended through faces and
    equal-size gaps. Refuses ("ambiguous correspondence") when that best
    matching is not unique. Never guesses."""
    nb, ne = len(base.positions), len(edit.positions)
    if ne == nb and all(_same_pos(p, q) for p, q in zip(base.positions, edit.positions)):
        return list(range(nb))
    anchored = _anchors(base, edit)
    taken = set(anchored.values())
    weights = {}
    for e, w in _pair_weights(base, edit).items():
        if e in anchored:
            continue
        w = {b: v for b, v in w.items() if b not in taken}
        if w:
            weights[e] = w
    _proximity(base, edit, weights)
    matched, count = _best_monotone_matching(weights, nb)
    if count > 1:
        matched = _certain_pairs(block, base, edit, weights, matched)
    corr = [anchored.get(e, matched.get(e)) for e in range(ne)]
    used = taken | set(matched.values())
    anchors = set(anchored)
    _drop_flipping_pairs(base, edit, corr, used, anchors)
    _propagate_by_faces(base, edit, corr, used, anchors)
    _fill_equal_gaps(base, edit, corr, used, anchors)
    _refuse_unsettled_originals(block, base, edit, corr, used, anchors)
    return corr


def _ambiguous(block, why):
    return ShapeDiffError(f"block {block}: ambiguous correspondence -- {why}; "
                          "refused rather than guessed")


def _certain_pairs(block, base, edit, weights, matched):
    """The best matching is not unique: keep only the pairs every optimal
    matching shares (dropping one lowers the optimum). The others stay
    unpaired -- new/deleted -- which re-derives their faces exactly; but a
    contested pair that sits on the same position is a claim nothing else
    can settle, so that is refused."""
    def total(m):
        return sum(weights[e][b] for e, b in m.items())
    opt = total(matched)
    keep = {}
    for e, b in matched.items():
        trial = {k: ({c: v for c, v in w.items() if c != b} if k == e else w)
                 for k, w in weights.items()}
        if total(_best_monotone_matching(trial, len(base.positions))[0]) < opt:
            keep[e] = b
        elif _same_pos(edit.positions[e], base.positions[b]):
            raise _ambiguous(block, f"edit vertex {e} at {tuple(edit.positions[e])} "
                                    "sits on more than one original that could have survived")
    return keep


def _refuse_unsettled_originals(block, base, edit, corr, used, anchors):
    """An original left unpaired at the position of a non-anchored pair's
    edit vertex: which of the coincident originals survived is not settled."""
    grid = _grid(base.positions)
    for e, b in enumerate(corr):
        if b is None or e in anchors:
            continue
        loose = [c for c in _near(grid, base.positions, edit.positions[e]) if c not in used]
        if loose:
            raise _ambiguous(block, f"edit vertex {e} at {tuple(edit.positions[e])} could be "
                                    f"original {b} or {loose[0]} (coincident)")


def _by_vertex_set(faces):
    out = {}
    for f in faces:
        out.setdefault(frozenset(v for v, _ in f), []).append(f)
    return out


def _removed_triangles(block, shape, ids, removed_sets):
    """Every NIF triangle whose three vertices lie in three distinct corners'
    weld groups of a removed face. write_obj exports exactly those triangles
    onto that face (Blender then collapses duplicates and reversed twins into
    it), so all of them go -- whatever their winding or UVs."""
    tris_of = {}
    for t, tri in enumerate(shape["triangles"]):
        for v in tri:
            tris_of.setdefault(v, set()).add(t)
    out = set()
    for vset in removed_sets:
        corner_of = {}
        for c, bv in enumerate(sorted(vset)):
            for orig in ids[bv]:
                corner_of.setdefault(orig, set()).add(c)
        found = set()
        for orig in corner_of:
            for t in tris_of.get(orig, ()):
                tri = shape["triangles"][t]
                if all(v in corner_of for v in tri) and _distinct_corners(
                        [corner_of[v] for v in tri]):
                    found.add(t)
        if not found:
            raise ShapeDiffError(
                f"block {block}: removed face on OBJ vertices {sorted(vset)} "
                "matches no NIF triangle (base face doesn't match the NIF)")
        out |= found
    return sorted(out)


def _refuse_overlapping_groups(block, ids, removed_sets, added_faces):
    """Two distinct OBJ vertices within POS_TOL of each other (straddling a
    1/1024 weld boundary) share originals in `identify`, so a removal or an
    added corner on either could hit the other's triangles. Harmless for
    moves/UVs, so refuse only when a topology edit touches one of them."""
    touched = set().union(*removed_sets, *({v for v, _ in f if v >= 0} for f in added_faces))
    owners = {}
    for bv, group in enumerate(ids):
        for orig in group:
            owners.setdefault(orig, []).append(bv)
    for orig, bvs in owners.items():
        if len(bvs) > 1 and touched.intersection(bvs):
            raise ShapeDiffError(
                f"block {block}: OBJ vertices {bvs} lie within POS_TOL of each other "
                f"(both match original {orig}); a face removed or added on them "
                "can't be resolved to NIF triangles unambiguously")


def _distinct_corners(options):
    """True if each triangle vertex can be assigned a different face corner."""
    a, b, c = options
    return any(x != y and y != z and x != z for x in a for y in b for z in c)


class _AddedVertices:
    """Vertices appended to a shape (spec §5.3), one per distinct UV of a
    source vertex: for a stock shape (`records`) a new edit vertex or a
    survivor an added face shows with a UV no original carries (a split);
    for an added shape (`added_records`) every vertex. Values equal to an
    original's become references. `target`: the block whose originals a
    position prefers (None: none), `inv`: model -> the shape's frame."""

    def __init__(self, index, inv, target):
        self.index, self.inv, self.target = index, inv, target
        self.items = []        # (model position, uv)
        self._by_source = {}   # source key -> [(uv, item index)]

    def index_of(self, source, model, uv):
        for u, i in self._by_source.get(source, ()):
            if _uv_equal(u, uv):
                return i
        self.items.append((model, uv))
        self._by_source.setdefault(source, []).append((uv, len(self.items) - 1))
        return len(self.items) - 1

    def local(self, i):
        """Shape-local position the LOADER gives added vertex `i`: records()
        snaps it onto an original within POS_TOL."""
        return _resolved_local(self.index, self.inv, self.target, self.items[i][0])

    def records(self, shape):
        """Stock shape `shape` (block `target`): colour/UV1 come from
        `attr_src`, its original nearest in model space (ties -> lowest
        index), which also anchors a position no original sits on."""
        block, pts = shape["block"], shape["vertices"]
        out = []
        for model, uv in self.items:
            pos_ref = self.index.position_ref(model, block)
            attr = min(range(len(pts)), key=lambda o: (
                sum((a - b) ** 2 for a, b in zip(pts[o], model)), o))
            pos = pos_ref or _delta_ref(block, attr, self.inv, pts[attr], model)
            out.append({"pos": pos,
                        "uv0": self.index.uv_ref(uv, pos_ref, block, model) or uv,
                        "attr_src": attr})
        return out

    def added_records(self):
        """Added shape: [(position, uv0)], a position no original sits on
        anchored on the nearest original anywhere, UV0 by the search across
        every shape (`NifIndex.uv_ref_any`)."""
        out = []
        for model, uv in self.items:
            pos = self.index.position_ref(model, self.target)
            uv0 = self.index.uv_ref_any(uv, pos, model) or uv
            if pos is None:
                n = self.index.nearest(model)
                pos = _delta_ref(n.block, n.vertex, self.inv,
                                 self.index.shapes[n.block]["vertices"][n.vertex], model)
            out.append((pos, uv0))
        return out


def _resolved_local(index, inv, block, model):
    """Shape-local position mesh_fix.cc resolves model-space `model` to: the
    original position_ref snaps it onto (POS_TOL), else `model` itself."""
    ref = index.position_ref(model, block)
    if ref is not None:
        model = index.shapes[ref.block]["vertices"][ref.vertex]
    return frames.apply(inv, model)


def _delta_ref(block, orig, inv, orig_model, model):
    """Kind-2 position (spec §6.1): original `orig` of shape `block` plus
    the offset, in the frame `inv` maps into, that takes it to model-space
    `model`."""
    a, b = frames.apply(inv, orig_model), frames.apply(inv, model)
    return Ref(block, orig, tuple(y - x for x, y in zip(a, b)))


def _ear_clipped(label, faces, pos_of):
    """Each face as triangles of its corners: an n-gon is ear-clipped on the
    edit positions of its corners, keeping its winding. `label` prefixes a
    refusal ("block 11", or an added object's name)."""
    for f in faces:
        try:
            tris = triangulate.ear_clip([pos_of[k] for k, _ in f])
        except ShapeDiffError as exc:
            raise ShapeDiffError(f"{label}: added {exc}") from None
        for a, b, c in tris:
            yield [f[a], f[b], f[c]]


def _has_area(label, tri, pts):
    """mesh_fix.cc's zero-area rule on triangle `tri`'s final shape-local
    corners `pts`: True when it has area; False when two corners coincide
    (welded by POS_TOL snapping, an unwelded duplicate in Blender: it renders
    nothing, so it is dropped, as ear_clip drops a face whose corners
    coincide exactly); any other degenerate triangle is refused."""
    p0, p1, p2 = pts
    u = [p1[k] - p0[k] for k in range(3)]
    w = [p2[k] - p0[k] for k in range(3)]
    n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
    if sum(c * c for c in n) ** 0.5 > 1e-10:
        return True
    if any(all(abs(a - b) <= 1e-9 for a, b in zip(p, q))
           for p, q in ((p0, p1), (p1, p2), (p0, p2))):
        return False
    raise ShapeDiffError(f"{label}: added triangle {tuple(tri)} has zero area")


def _added_triangles(block, shape, ids, edit, added_faces, final_local, uv_edits,
                     moved, added, pos_of):
    """Added faces (corners in base indices, or -1-e for new edit vertex e;
    n-gons ear-clipped) -> triangles in the edit face's winding over final
    vertex indices. A survivor corner is the original at that position whose
    FINAL UV (NIF UV0 with this diff's `uv_edits`) equals the corner's
    (lowest such index); failing that, and for every new vertex, an added
    vertex (`added`)."""
    nif_uvs = shape["uvs"]
    n_orig = len(shape["vertices"])
    out = []
    for f in _ear_clipped(f"block {block}", added_faces, pos_of):
        tri = []
        for k, uv in f:
            where = edit.positions[-1 - k] if k < 0 else None
            if uv is None:
                at = where if k < 0 else shape["vertices"][min(ids[k])]
                raise ShapeDiffError(
                    f"block {block}: added face corner at {tuple(at)} has no UV")
            if k >= 0:
                cands = [o for o in ids[k] if _uv_equal(uv_edits.get(o, nif_uvs[o]), uv)]
                if cands:
                    tri.append(min(cands))
                    continue
                rep = min(ids[k])        # split: the survivor, with this corner's UV
                tri.append(n_orig + added.index_of(
                    ("split", k), moved.get(rep, shape["vertices"][rep]), uv))
            else:
                tri.append(n_orig + added.index_of(("new", k), where, uv))
        if len(set(tri)) < 3:
            raise ShapeDiffError(
                f"block {block}: added triangle {tuple(tri)} repeats a vertex")
        pts = [final_local[i] if i < n_orig else added.local(i - n_orig) for i in tri]
        if _has_area(f"block {block}", tri, pts):
            out.append(tuple(tri))
    return out


# model_build.cc's filename_is_glow / _specular / _normal / _emissive, on the
# extension-less stem, case-insensitive (mesh_fix.cc check_albedo_name mirrors
# the same list). The emissive siblings (default / yellow / red alert) are
# derived maps the loader finds beside an albedo, never an albedo themselves.
_EMISSIVE = "an emissive sibling map (never an albedo)"
_RESERVED_SUFFIXES = (("_glow", "glow"), ("_specular", "specular"), ("_spec", "specular"),
                      ("_normal", "a normal map"), ("_norm", "a normal map"),
                      ("_emissive", _EMISSIVE), ("_emissive_y", _EMISSIVE),
                      ("_emissive_r", _EMISSIVE), ("_emissive_s", _EMISSIVE))


def _object_albedo(mesh):
    """The one map_Kd basename every face of `mesh` uses, or None (no
    texture info, or no map_Kd). A face set split across two albedos -- or a
    texture and none -- is a sentinel tuple of the sorted names."""
    names = set(mesh.face_albedos)
    if len(names) > 1:
        return tuple(sorted(n or "<none>" for n in names))
    return next(iter(names), None)


def _find_texture(name, texture_dirs):
    """The on-disk name of the first file in `texture_dirs` whose name matches
    `name` case-insensitively, or None."""
    want = name.casefold()
    for d in texture_dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.is_file() and p.name.casefold() == want:
                return p.name
    return None


_FRAME_0 = re.compile(r"^(.*)_0(\.[^.]+)$", re.IGNORECASE)
_MAX_FLIPBOOK_FRAMES = 256      # mesh_fix.cc kFlipbookMaxFrames


def _flipbook(albedo, texture_dirs, fps):
    """Spec §5.3: when `albedo` is `<stem>_0.<ext>` and `texture_dirs` hold a
    contiguous run <stem>_1, <stem>_2, ... (stopping at the first gap), the
    flipbook {frames, fps}; None for a run of one. Frame 0 is `albedo` as
    written (the loader requires albedo == frames[0]); later frames are the
    names found on disk."""
    m = _FRAME_0.match(albedo)
    if not m:
        return None
    stem, ext = m.groups()
    frames = [albedo]
    while len(frames) < _MAX_FLIPBOOK_FRAMES:
        found = _find_texture(f"{stem}_{len(frames)}{ext}", texture_dirs)
        if found is None:
            break
        frames.append(found)
    if len(frames) < 2:
        return None
    return {"frames": frames, "fps": fps}


def _albedo_op(block, base, edit, texture_dirs):
    """Spec §5.3: the edit's single albedo, when it differs from the base's
    and the file exists in one of `texture_dirs` (overlay, then stock). None
    when there is nothing to record."""
    new = _object_albedo(edit)
    if isinstance(new, tuple):
        raise ShapeDiffError(
            f"block {block}: faces use {len(new)} different textures {list(new)}; "
            "per-face material split isn't supported -- one texture per object")
    old = _object_albedo(base)
    if isinstance(old, tuple):
        raise ShapeDiffError(
            f"block {block}: base faces use {len(old)} different textures {list(old)}; "
            "base.obj must be the unaltered export (one texture per object)")
    if new is None or (isinstance(old, str) and old.casefold() == new.casefold()):
        return None
    return _checked_albedo(f"block {block}", new, texture_dirs)


def _checked_albedo(label, new, texture_dirs):
    """`new`, once it is a plain diffuse .tga present in one of
    `texture_dirs` (overlay, then stock); refused otherwise."""
    if not new.lower().endswith(".tga"):
        raise ShapeDiffError(
            f"{label}: texture {new!r} is not a .tga (the NIF loader reads TGA only)")
    stem = new[:new.rfind(".")].lower()
    for suffix, slot in _RESERVED_SUFFIXES:
        if stem.endswith(suffix):
            raise ShapeDiffError(
                f"{label}: texture {new!r} would bind as {slot}; an albedo op "
                f"takes a plain diffuse (use {new[:len(stem) - len(suffix)]}"
                f"{new[new.rfind('.'):]})")
    if not _find_texture(new, texture_dirs or ()):
        searched = ", ".join(str(d) for d in texture_dirs or ()) or "(none)"
        raise ShapeDiffError(
            f"{label}: texture {new!r} not found; searched {searched}")
    return new


def _added_albedo(name, mesh, texture_dirs):
    """Added-shapes spec §4: the one albedo an added object's faces carry,
    checked as an albedo op against no base (so always recorded). Faces with
    no material take it, with a printed note; two or more albedos, or none,
    are refused."""
    textured = sorted({a for a in mesh.face_albedos if a})
    if len(textured) > 1:
        raise ShapeDiffError(
            f"{name}: faces use {len(textured)} different textures {textured}; "
            "per-face material split isn't supported -- one texture per object")
    if not textured:
        raise ShapeDiffError(f"{name}: no face has a texture (map_Kd); an added "
                             "shape needs its albedo")
    albedo = _checked_albedo(name, textured[0], texture_dirs)
    bare = len(mesh.faces) - sum(1 for a in mesh.face_albedos if a)
    if bare:
        print(f"{name}: {bare} faces with no material take {albedo}")
    return albedo


def diff_shape(shape: dict, base, edit, texture_dirs=None, index=None,
               flipbook_fps=5.0):
    """Diff one shape's base/edit OBJ pair (spec §5.3): vertex moves, UV0
    edits, removed faces, added triangles and new vertices, with values
    shared with an original stored as references (`index`, all shapes of the
    NIF; this shape alone when omitted). Refuses (all-or-nothing for the
    object) an ambiguous vertex correspondence, an untriangulable or
    degenerate added face, a flipped existing face and a corner without a UV.
    A UV edit that puts a seam through an original vertex splits it
    (`_resolve_uv_edits`)."""
    block = shape["block"]
    index = index or NifIndex([shape])
    corr = correspond(block, base, edit)
    ids = identify(shape, base)
    # base vertex index for a survivor, -1 - e for new edit vertex e
    keys = [b if b is not None else -1 - e for e, b in enumerate(corr)]
    edit_faces = [[(keys[v], uv) for v, uv in f] for f in edit.faces]
    base_sets = _by_vertex_set(base.faces)
    edit_sets = _by_vertex_set(edit_faces)
    common_base, common_edit = [], []
    for vset in base_sets.keys() & edit_sets.keys():
        bfs, efs = base_sets[vset], edit_sets[vset]
        if sorted(map(_face_key, bfs)) != sorted(map(_face_key, efs)):
            raise ShapeDiffError(
                f"block {block}: face on OBJ vertices {sorted(vset)} changed "
                "winding (flipped normal?) -- not supported yet")
        common_base += bfs
        common_edit += efs
    uvs, split = _resolve_uv_edits(block, shape, ids, common_base, common_edit)
    inv = frames.affine_inverse(shape["world"])
    moved = {}          # original -> new MODEL-space position
    for k, ep in enumerate(edit.positions):
        if corr[k] is None:
            continue
        if _same_pos(base.positions[corr[k]], ep):
            continue
        for orig in ids[corr[k]]:
            moved[orig] = ep
    # A split face goes and comes back: its NIF copies are removed and the
    # edit face re-added, the split corner as an added vertex (by reference).
    removed_sets = (base_sets.keys() - edit_sets.keys()) | split
    added_faces = [f for f in edit_faces
                   if frozenset(v for v, _ in f) not in base_sets
                   or frozenset(v for v, _ in f) in split]
    _refuse_overlapping_groups(block, ids, removed_sets, added_faces)
    remove = _removed_triangles(block, shape, ids, removed_sets)
    final_local = [frames.apply(inv, p) for p in shape["vertices"]]
    for orig, p in moved.items():
        final_local[orig] = _resolved_local(index, inv, block, p)
    added = _AddedVertices(index, inv, block)
    pos_of = {keys[e]: p for e, p in enumerate(edit.positions)}
    add = _added_triangles(block, shape, ids, edit, added_faces, final_local, uvs,
                           moved, added, pos_of)
    albedo = _albedo_op(block, base, edit, texture_dirs)
    # A move or UV edit on an original no surviving or added triangle uses
    # renders nothing: a dead record (e.g. a survivor every face of which was
    # re-added with new UVs, as split vertices).
    gone = set(remove)
    live = {v for t, tri in enumerate(shape["triangles"]) if t not in gone for v in tri}
    live |= {i for tri in add for i in tri}
    moved = {o: p for o, p in moved.items() if o in live}
    uvs = {o: uv for o, uv in uvs.items() if o in live}
    if not moved and not uvs and not remove and not add and albedo is None:
        return None
    moves, uv_out = {}, {}
    for orig, p in moved.items():
        moves[orig] = (index.position_ref(p, block)
                       or _delta_ref(block, orig, inv, shape["vertices"][orig], p))
    for orig, uv in uvs.items():
        p = moved.get(orig, shape["vertices"][orig])
        uv_out[orig] = index.uv_ref(uv, index.position_ref(p, block), block, p) or uv
    out = {
        "block": block,
        "orig_vertex_count": len(shape["vertices"]),
        "orig_triangle_count": len(shape["triangles"]),
        "moves": sorted(moves.items()),
        "uvs": sorted(uv_out.items()),
        "remove_triangles": remove,
        "add_triangles": add,
    }
    if added.items:
        out["add_vertices"] = added.records(shape)
    # Survivors whose pairing rests on connectivity, not position, and that
    # produce a move record. An index-identity pair in a block with no
    # deletions is just a move by index -- nothing to warn about.
    deletions = len(set(corr) - {None}) < len(base.positions)
    survivors = [(k, b) for k, b in enumerate(corr)
                 if b is not None and not _same_pos(base.positions[b], edit.positions[k])
                 and any(o in moved for o in ids[b]) and (deletions or k != b)]
    if survivors:
        out["moved_survivors"] = survivors      # for the CLI's warning, never encoded
    if albedo is not None:
        out["albedo"] = albedo
        flipbook = _flipbook(albedo, texture_dirs or (), flipbook_fps)
        if flipbook is not None:
            out["flipbook"] = flipbook
    return out


def with_deletions(base_objs: dict, edit_objs: dict, delete=()) -> dict:
    """`edit_objs` with an EMPTY object standing in for each block in
    `delete`, so diff() removes every triangle of a shape whose object was
    deleted in Blender. Deletion is explicit (--delete) because a missing
    object is indistinguishable from an accidental join by name alone; a
    block in `delete` must have a base object and none in the edit (by exact
    name: an edit object's name never names a block, added-shapes spec §4)."""
    base_names = {obj_io.block_of(n): n for n in base_objs}
    out = dict(edit_objs)
    for block in delete:
        if block not in base_names:
            raise ShapeDiffError(f"--delete {block}: no object for block {block} in the base")
        if base_names[block] in edit_objs:
            raise ShapeDiffError(f"--delete {block}: {base_names[block]} is still in the edit")
        out[base_names[block]] = obj_io.ObjMesh()
    return out


@dataclass(frozen=True)
class AddedObject:
    """An edit object with no stock shape behind it (added-shapes spec §4):
    kind 1 is a Blender `.NNN` copy of stock block `template`, kind 0 a
    plain shape (template None)."""
    name: str
    kind: int
    template: int | None


_COPY = re.compile(r"^(.*)\.\d{3,}$")


def classify(base_objs: dict, edit_objs: dict, delete=()):
    """Added-shapes spec §4: (stock name -> block, added objects sorted by
    name, names of face-less edit objects skipped, sorted). An edit object
    named exactly as a base object is that stock shape; `<base name>.NNN` is
    an added copy of it; anything else is an added plain shape. Every base
    object must be in the edit or its block in `delete`; the refusal names
    where a missing object's vertices went."""
    missing = sorted((n for n in base_objs
                      if n not in edit_objs and obj_io.block_of(n) not in delete),
                     key=obj_io.block_of)
    if missing:
        raise ShapeDiffError(_missing_message(base_objs, edit_objs, missing))
    stock, added, skipped = {}, [], []
    for name in sorted(edit_objs):
        copy = _COPY.match(name)
        if name in base_objs:
            stock[name] = obj_io.block_of(name)
        elif not edit_objs[name].faces:
            skipped.append(name)
        elif copy and copy.group(1) in base_objs:
            added.append(AddedObject(name, 1, obj_io.block_of(copy.group(1))))
        else:
            added.append(AddedObject(name, 0, None))
    return stock, added, skipped


def _missing_message(base_objs, edit_objs, missing):
    """Base objects missing from the edit, each with the up-to-3 edit
    objects holding most of its positions (POS_TOL) -- with joins, the usual
    answer to "where did it go"."""
    pts, owner = [], []
    for name, mesh in edit_objs.items():
        pts += mesh.positions
        owner += [name] * len(mesh.positions)
    grid = _grid(pts)
    parts = []
    for m in missing:
        counts = {}
        for p in base_objs[m].positions:
            for name in {owner[i] for i in _near(grid, pts, p)}:
                counts[name] = counts.get(name, 0) + 1
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        parts.append(f"{m} (vertices now in: "
                     + (", ".join(f"{n} ({c})" for n, c in top) or "none") + ")")
    return ("objects differ between base and edit: missing from the edit: " + "; ".join(parts)
            + "; if you deleted or joined them, pass "
            + " ".join(f"--delete {obj_io.block_of(m)}" for m in missing))


def diff_added(obj: AddedObject, mesh, shapes_by_block: dict, index: NifIndex,
               texture_dirs, flipbook_fps=5.0, gone=None) -> dict:
    """Added-shapes spec §5-§6: edit object `obj` as a whole new shape in
    its own frame (a copy: its template's; plain: model space). One vertex
    per distinct (vertex, UV) corner, positioned by reference to an original
    (the template's first) or the nearest original anywhere plus an offset,
    UV0 by reference when any original carries it; n-gons ear-clipped,
    zero-area triangles as in a stock edit. Refuses a corner with no UV, no
    triangle with area, and an albedo that is missing, refused or not the
    only one. "duplicates": {stock block: how many of this shape's triangles
    coincide with one of its still-drawn triangles (not in `gone`, block ->
    removed triangle indices)} -- for a warning, never encoded."""
    name = obj.name
    for f in mesh.faces:
        for k, uv in f:
            if uv is None:
                raise ShapeDiffError(
                    f"{name}: face corner at {tuple(mesh.positions[k])} has no UV")
    albedo = _added_albedo(name, mesh, texture_dirs)
    inv = (frames.affine_inverse(shapes_by_block[obj.template]["world"])
           if obj.kind == 1 else _IDENTITY)
    added = _AddedVertices(index, inv, obj.template)
    triangles, dup_of = [], []
    for f in _ear_clipped(name, mesh.faces, mesh.positions):
        corners = [mesh.positions[k] for k, _ in f]
        local = [_resolved_local(index, inv, obj.template, p) for p in corners]
        if not _has_area(name, [k for k, _ in f], local):
            continue
        triangles.append(tuple(added.index_of(k, p, uv) for (k, uv), p in zip(f, corners)))
        dup_of.append({b for b, t in index.coincident_triangles(corners)
                       if t not in (gone or {}).get(b, ())})
    if not triangles:
        raise ShapeDiffError(f"{name}: no face with area; nothing to add")
    out = {"kind": obj.kind, "template": obj.template, "name": name,
           "vertices": added.added_records(), "triangles": triangles, "albedo": albedo}
    flipbook = _flipbook(albedo, texture_dirs or (), flipbook_fps)
    if flipbook is not None:
        out["flipbook"] = flipbook
    counts = {b: sum(b in d for d in dup_of) for b in sorted(set().union(*dup_of))}
    if counts:
        out["duplicates"] = counts
    return out


def _refuse_absorbed(name, reason, mesh, base_objs, deleted):
    """Added-shapes spec §4: added object `name` is left out of the fix
    (`reason`). If a --delete'd stock shape whose deletion lands (`deleted`:
    [(name, block)]) has a base vertex on one of `name`'s, `name` absorbed
    it: landing the deletion opens a hole, dropping it draws stock geometry
    Blender doesn't show. Refuse the run."""
    grid = _grid(mesh.positions)
    for other, block in deleted:
        if any(_near(grid, mesh.positions, p) for p in base_objs[other].positions):
            raise ShapeDiffError(
                f"{name} was skipped ({reason}) but absorbed deleted {other} (block {block}): "
                "landing the deletion would leave a hole and dropping it would draw stock "
                f"geometry Blender doesn't show -- fix {name} or restore {other}")


def diff(shapes: list, base_objs: dict, edit_objs: dict, partial: bool = False,
         texture_dirs=None, exclude=(), flipbook_fps=5.0):
    """Diff every object. Stock objects (exact base name, `classify`) give
    edits, added objects give added records (`diff_added`, sorted by name --
    the order the fix numbers their blocks in). With partial=False
    (default), the first object whose diff raises ShapeDiffError aborts the
    whole call, and the return is (edits, added). With partial=True, an
    object-level ShapeDiffError (ambiguous correspondence, flipped face, UV
    vertex-split conflict, untriangulable face, identity failure, refused
    texture, an added object's refusal) is caught and recorded instead of
    raising, so the supported objects still get written; the return becomes
    (edits, added, skipped), skipped being a list of (object_name,
    reason_str): stock objects in block order, then added ones by name, then
    the objects that depend on a left-out one (`_without_orphaned_removals`:
    a removal whose replacement is left out, an added record drawing faces
    a left-out stock shape still draws; without partial, the first one
    raises). A left-out added object that absorbed a deleted block refuses
    the run (`_refuse_absorbed`). Face-less added objects are skipped with a printed
    note. Blocks in `exclude` are left out entirely, before any diffing (so
    even a refused object can be excluded); excluding a block with no object
    is refused. File-level problems (a base object missing from the edit,
    two base objects mapping to one block, a block not in the NIF) always
    raise, in both modes -- they mean the export itself is broken, not that
    one object's edit is unsupported."""
    stock, added_objs, faceless = classify(base_objs, edit_objs)
    block_to_names = {}
    for name in base_objs:
        block_to_names.setdefault(obj_io.block_of(name), []).append(name)
    for block, names in block_to_names.items():
        if len(names) > 1:
            raise ShapeDiffError(
                f"block {block}: two objects map to it ({sorted(names)}); "
                "importing the same OBJ twice duplicates its objects as "
                "'<name>.001' -- delete the duplicate before diffing")
    for block in exclude:
        if block not in block_to_names:
            raise ShapeDiffError(f"--exclude {block}: no object for block {block} in the export")
    by_block = {s["block"]: s for s in shapes}
    for obj in added_objs:
        if obj.kind == 1 and obj.template not in by_block:
            raise ShapeDiffError(
                f"object {obj.name}: block {obj.template} is not a shape in this NIF")
    for name in faceless:
        print(f"{name}: no faces, skipped")
    index = NifIndex(shapes)
    edits = []
    skipped = []
    for name in sorted(base_objs, key=obj_io.block_of):
        block = obj_io.block_of(name)
        if block in exclude:
            continue
        if block not in by_block:
            raise ShapeDiffError(f"object {name}: block {block} is not a shape in this NIF")
        try:
            e = diff_shape(by_block[block], base_objs[name], edit_objs[name],
                           texture_dirs, index, flipbook_fps)
        except ShapeDiffError as exc:
            if not partial:
                raise
            skipped.append((name, str(exc)))
            continue
        if e is not None:
            edits.append(e)
    gone = {e["block"]: set(e["remove_triangles"]) for e in edits}
    added = []
    for obj in added_objs:
        try:
            added.append(diff_added(obj, edit_objs[obj.name], by_block, index, texture_dirs,
                                    flipbook_fps, gone=gone))
        except ShapeDiffError as exc:
            if not partial:
                raise
            skipped.append((obj.name, str(exc)))
    edits, added, dependents = _without_orphaned_removals(
        by_block, base_objs, edit_objs, edits, added,
        [(n, "skipped", why) for n, why in skipped]
        + [(n, "excluded", "excluded") for n in base_objs if obj_io.block_of(n) in exclude])
    if dependents and not partial:
        name, reason = dependents[0]
        tail = "exclude it too" if name in base_objs else "leave it out of the export too"
        raise ShapeDiffError(f"object {name}: {reason}; {tail}")
    skipped += dependents
    if partial:
        return edits, added, skipped
    return edits, added


def _removed_faces(base, edit):
    """Corner positions of each base triangle `edit` no longer draws: no edit
    face holds a distinct corner on each of its corners (POS_TOL; winding
    ignored, so a flipped face still counts as drawn)."""
    cover = _FaceCover(edit)
    out = []
    for f in base.faces:
        pts = [base.positions[v] for v, _ in f]
        if len(pts) == 3 and not cover.covers(pts):
            out.append(pts)
    return out


class _FaceCover:
    """The faces of `mesh`, looked up by position."""

    def __init__(self, mesh):
        self.mesh = mesh
        self.grid = _grid(mesh.positions)
        self.faces_of = {}
        for k, f in enumerate(mesh.faces):
            for v, _ in f:
                self.faces_of.setdefault(v, set()).add(k)

    def covers(self, pts):
        """True if one face has a distinct corner on each of the three
        model-space `pts` (POS_TOL)."""
        at = [set(_near(self.grid, self.mesh.positions, p)) for p in pts]
        for k in {k for v in at[0] for k in self.faces_of.get(v, ())}:
            vs = [v for v, _ in self.mesh.faces[k]]
            if _distinct_corners([{j for j, v in enumerate(vs) if v in s} for s in at]):
                return True
        return False


def _without_orphaned_removals(by_block, base_objs, edit_objs, edits, added, left_out):
    """Objects left out of the fix ((name, how, why): skipped or excluded)
    take what depends on them out too, until nothing changes:
    - a stock edit that REMOVES a triangle with a corner where the left-out
      object puts a vertex its base didn't have (an added object: any of its
      vertices) -- that object was the removal's replacement (b0392's faces,
      re-made by b0395; a stock shape's faces Separated into `S.001`):
      landing the removal alone would open a hole;
    - an added record with a face on a triangle a left-out STOCK object's
      edit no longer draws -- with that stock shape drawn unedited, the
      record would draw those faces a second time;
    - a left-out added object that absorbed a landing --delete refuses the
      run instead (`_refuse_absorbed`): spec §4 wants a refusal, not a drop.
    Returns (kept edits, kept added records, [(name, why)])."""
    name_of = {obj_io.block_of(n): n for n in base_objs}
    landed = {e["block"] for e in edits}
    deleted = [(n, b) for b, n in sorted(name_of.items())
               if b in landed and not edit_objs[n].positions]     # the --delete stand-ins
    covers = {}
    pending = list(left_out)
    out = []
    while pending:
        other, how, why = pending.pop()
        stock = other in base_objs
        if not stock:
            _refuse_absorbed(other, why, edit_objs[other], base_objs, deleted)
        base_pts = base_objs[other].positions if stock else []
        grid = _grid(base_pts)
        touch = [p for p in edit_objs[other].positions if not _near(grid, base_pts, p)]
        if touch:
            tgrid = _grid(touch)
            keep = []
            for e in edits:
                shape = by_block[e["block"]]
                corners = {v for t in e.get("remove_triangles", ()) for v in shape["triangles"][t]}
                if any(_near(tgrid, touch, shape["vertices"][v]) for v in corners):
                    name = name_of[e["block"]]
                    reason = (f"block {e['block']}: depends on {how} {other} -- its "
                              "edit meets triangles this block removes")
                    out.append((name, reason))
                    pending.append((name, "skipped", reason))
                else:
                    keep.append(e)
            edits = keep
        removed = _removed_faces(base_objs[other], edit_objs[other]) if stock else []
        if removed:
            keep = []
            for r in added:
                name = r["name"]
                if name not in covers:
                    covers[name] = _FaceCover(edit_objs[name])
                if any(covers[name].covers(t) for t in removed):
                    reason = (f"{name}: depends on {how} {other} -- it draws faces "
                              f"{other}'s edit gives up, which stay in {other}")
                    out.append((name, reason))
                    pending.append((name, "skipped", reason))
                else:
                    keep.append(r)
            added = keep
    return edits, added, out
