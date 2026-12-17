"""Ear clipping for added n-gon faces (spec §5.3). Ported from the parked
spike (spike/bridge-lighting-vfx: tools/bridge_meshgen/obj_import.py), with
one change: where the spike fell back to a fan on a polygon it couldn't clip,
this refuses -- a fan over a self-intersecting or degenerate polygon would
put triangles outside the face Mark drew."""
from tools.shape_diff import ShapeDiffError

_EPS = 1e-12
_NEAR = 1e-6   # of the polygon's extent: how close to an ear's edge blocks it


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _inside(p, a, b, c, near=0.0):
    """p in triangle abc, boundary included. A point within `near` of an edge
    counts as on it: a corner sitting on a straight edge is a float's width
    off the line, and an ear clipped across it leaves three corners in a
    line."""
    neg = pos = False
    for u, v in ((a, b), (b, c), (c, a)):
        d = _cross(u, v, p)
        tol = near * ((v[0] - u[0]) ** 2 + (v[1] - u[1]) ** 2) ** 0.5
        neg = neg or d < -tol
        pos = pos or d > tol
    return not (neg and pos)


def ear_clip(pts):
    """Triangulate a simple planar polygon (3D points, any winding) by ear
    clipping in its dominant projection plane. Returns index triples that
    keep the polygon's winding. Raises ShapeDiffError when the polygon is
    degenerate or not simple (no ear, or ears that don't tile its area).

    Consecutive corners at the SAME position -- an unwelded mirror seam,
    Blender's -0.0 and 0.0 copies of one vertex -- are collapsed first (the
    face's area is unchanged), and a face that collapses below three corners
    yields no triangles: it has no area, so it renders nothing in Blender
    either (spec §11.6)."""
    n = len(pts)
    if n < 3:
        raise ShapeDiffError(f"a {n}-corner face can't be triangulated")
    keep = [i for i in range(n) if tuple(pts[i]) != tuple(pts[i - 1])]
    if len(keep) == n:
        return _clip(pts)
    if len(keep) < 3:
        return []
    return [(keep[a], keep[b], keep[c]) for a, b, c in _clip([pts[i] for i in keep])]


def _clip(pts):
    n = len(pts)
    if n == 3:
        return [(0, 1, 2)]
    # Newell normal -> drop the dominant axis
    nx = ny = nz = 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    normal = (nx, ny, nz)
    ax = max(range(3), key=lambda k: abs(normal[k]))
    if abs(normal[ax]) <= _EPS:
        raise ShapeDiffError("a face with no area (self-intersecting or flat) can't be triangulated")
    keep = [k for k in range(3) if k != ax]
    sign = 1.0 if normal[ax] >= 0 else -1.0
    if ax == 1:
        sign = -sign  # dropping Y flips the handedness of (x, z)
    P = [(p[keep[0]], p[keep[1]]) for p in pts]
    near = _NEAR * max(max(q[k] for q in P) - min(q[k] for q in P) for k in range(2))
    idx = list(range(n))
    out = []
    while len(idx) > 3:
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            if sign * _cross(P[i0], P[i1], P[i2]) <= _EPS:
                continue  # reflex or degenerate corner
            if any(_inside(P[j], P[i0], P[i1], P[i2], near)
                   for j in idx if j not in (i0, i1, i2)):
                continue
            out.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            raise ShapeDiffError(
                f"a {n}-corner face can't be triangulated (no ear: self-intersecting?)")
    if sign * _cross(P[idx[0]], P[idx[1]], P[idx[2]]) <= _EPS:
        raise ShapeDiffError(f"a {n}-corner face can't be triangulated (degenerate last ear)")
    out.append((idx[0], idx[1], idx[2]))
    # The ears of a simple polygon tile it exactly; anything else overlaps.
    area = sum(abs(_cross(P[a], P[b], P[c])) for a, b, c in out) / 2
    if abs(area - abs(normal[ax]) / 2) > 1e-9 * max(1.0, area):
        raise ShapeDiffError(
            f"a {n}-corner face can't be triangulated (it overlaps itself)")
    return out
