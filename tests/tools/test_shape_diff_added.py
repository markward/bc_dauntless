import base64
import json
import struct

import pytest

from engine import paths

EBRIDGE = "data/Models/Sets/EBridge/EBridge.nif"


@pytest.fixture
def host_and_nif():
    host = pytest.importorskip("_dauntless_host")
    nif = paths.game_asset(EBRIDGE)
    if nif is None or not nif.exists():
        pytest.skip("BC content not configured")
    return host, nif


def _bsa1_one_triangle(block, name=b"t"):
    """One plain added shape: three kind-1 position refs, literal UVs."""
    out = b"BSA1" + struct.pack("<H", 1)
    out += struct.pack("<BIH", 0, 0xFFFFFFFF, len(name)) + name
    out += struct.pack("<HH", 3, 1)
    for v, uv in enumerate([(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]):
        out += struct.pack("<BIH", 1, block, v)
        out += struct.pack("<Bff", 0, *uv)
    out += struct.pack("<HHH", 0, 1, 2)
    return out


def test_nif_block_count_matches_stock_ebridge(host_and_nif):
    host, nif = host_and_nif
    n = host.nif_block_count(str(nif))
    assert isinstance(n, int) and n > 0
    assert n > max(s["block"] for s in host.nif_shapes(str(nif)))
    assert host.nif_block_count(str(nif) + ".missing") is None


def test_nif_shapes_reports_an_added_shape(host_and_nif):
    host, nif = host_and_nif
    stock = host.nif_shapes(str(nif))
    assert all(s["added"] is False for s in stock)
    n = host.nif_block_count(str(nif))
    fix = json.dumps({
        "format": 1,
        "source": EBRIDGE,
        "added_shapes": base64.b64encode(_bsa1_one_triangle(stock[0]["block"])).decode(),
    })
    shapes = host.nif_shapes(str(nif), fix)
    added = [s for s in shapes if s["added"]]
    assert len(added) == 1
    assert added[0]["block"] == n + 1
    assert added[0]["name"] == "t"


# ---- BSA1 encoder (pure Python, no host) ----

_CPP_GOLDEN_BSA1 = (
    "QlNBMQIAAQcAAAALAGIwMDA3X3guMDAxAwABAAEHAAAAAAAAAACAPgAAQD8CBwAAAAEAAAAAPwAAAAAAAAAAAQcAAAABAAEDAAAAAgABAwAAAAIAAAABAAIAAP////8DAG5ldwMAAQACAwAAAAAAAACAPwAAAEAAAEBAAAAAAAAAAAAAAQMAAAABAAAAAIA/AAAAAAEDAAAAAgAAAAAAAAAAgD8AAAEAAgA=")


def _golden_shapes():
    from tools.shape_diff.payload import Ref
    return [
        {"kind": 1, "template": 7, "name": "b0007_x.001",
         "vertices": [(Ref(7, 0), (0.25, 0.75)),
                      (Ref(7, 1, (0.5, 0.0, 0.0)), Ref(7, 1)),
                      (Ref(3, 2), Ref(3, 2))],
         "triangles": [(0, 1, 2)]},
        {"kind": 0, "template": None, "name": "new",
         "vertices": [(Ref(3, 0, (1.0, 2.0, 3.0)), (0.0, 0.0)),
                      (Ref(3, 1), (1.0, 0.0)),
                      (Ref(3, 2), (0.0, 1.0))],
         "triangles": [(0, 1, 2)]},
    ]


def test_added_payload_matches_cpp_golden():
    from tools.shape_diff import payload
    assert payload.encode_added_b64(_golden_shapes()) == _CPP_GOLDEN_BSA1


def test_added_payload_refuses_literal_position():
    from tools.shape_diff import ShapeDiffError, payload
    shapes = _golden_shapes()
    shapes[1]["vertices"][0] = ((1.0, 2.0, 3.0), (0.0, 0.0))
    with pytest.raises(ShapeDiffError, match="literal position"):
        payload.encode_added(shapes)


def test_added_payload_refuses_copy_without_template():
    from tools.shape_diff import ShapeDiffError, payload
    shapes = _golden_shapes()
    shapes[0]["template"] = None
    with pytest.raises(ShapeDiffError, match="template"):
        payload.encode_added(shapes)


def test_added_payload_refuses_name_over_65535_bytes():
    from tools.shape_diff import ShapeDiffError, payload
    shapes = _golden_shapes()
    shapes[1]["name"] = "n" * 65536
    with pytest.raises(ShapeDiffError, match="16 bits"):
        payload.encode_added(shapes)


# ---- classify + diff_added (pure Python, synthetic shapes and meshes) ----

def _quad(block, offset=(0.0, 0.0, 0.0), world_offset=(0.0, 0.0, 0.0),
          uvs=((0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0))):
    """A unit quad shape in MODEL space at `offset`; its world (node frame)
    translates by `world_offset`, so its local frame is model - world_offset."""
    ox, oy, oz = offset
    wx, wy, wz = world_offset
    return {"block": block, "parent": "p", "hidden": False,
            "vertices": [(x + ox, y + oy, oz) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))],
            "uvs": list(uvs), "colors": [], "uvs1": [],
            "triangles": [(0, 1, 2), (0, 2, 3)], "textures": ["Map 1.tga"],
            "world": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, wx, wy, wz, 1]}


def _mesh(positions, faces, albedos=None):
    from tools.shape_diff.obj_io import ObjMesh
    m = ObjMesh()
    m.positions = [tuple(p) for p in positions]
    m.faces = [list(f) for f in faces]
    m.face_albedos = list(albedos) if albedos is not None else ["wall.tga"] * len(faces)
    return m


def _tri(positions, uvs=((0.1, 0.1), (0.2, 0.1), (0.1, 0.2)), albedo="wall.tga"):
    return _mesh(positions, [list(zip(range(3), uvs))], [albedo])


def _dirs(tmp_path, *names):
    d = tmp_path / "High"
    d.mkdir(exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"tga")
    return [d]


def _resolve(shapes, ref, inv):
    """A position record as the loader resolves it, in the new shape's frame:
    the referenced original carried into that frame, plus the delta."""
    from tools.shape_diff import frames
    o = frames.apply(inv, shapes[ref.block]["vertices"][ref.vertex])
    return tuple(a + b for a, b in zip(o, ref.delta or (0.0, 0.0, 0.0)))


IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def _added(name, kind=0, template=None):
    from tools.shape_diff import match
    return match.AddedObject(name, kind, template)


def test_classify_exact_copy_and_plain_names():
    from tools.shape_diff import match
    base = {"b0007_x": _tri([(0, 0, 0), (1, 0, 0), (0, 1, 0)]),
            "b0008_y": _tri([(5, 0, 0), (6, 0, 0), (5, 1, 0)])}
    edit = dict(base)
    edit["b0007_x.001"] = base["b0007_x"]
    edit["b0008_Box36"] = base["b0008_y"]
    edit["empty"] = _mesh([(9, 9, 9)], [])
    stock, added, skipped = match.classify(base, edit)
    assert stock == {"b0007_x": 7, "b0008_y": 8}
    assert added == [match.AddedObject("b0007_x.001", 1, 7),
                     match.AddedObject("b0008_Box36", 0, None)]
    assert skipped == ["empty"]


def test_copy_of_a_deleted_block_keeps_its_template():
    # spec §9: b0265_walls.001 copies b0265, which is itself --delete'd
    from tools.shape_diff import match
    base = {"b0265_walls": _tri([(0, 0, 0), (1, 0, 0), (0, 1, 0)])}
    edit = {"b0265_walls.001": base["b0265_walls"]}
    stock, added, skipped = match.classify(base, edit, delete=(265,))
    assert stock == {} and skipped == []
    assert added == [match.AddedObject("b0265_walls.001", 1, 265)]


def test_missing_base_object_names_where_it_went():
    from tools.shape_diff import ShapeDiffError, match
    pts = [(float(i), 0.0, 0.0) for i in range(7)]
    base = {"b0005_a": _mesh(pts, []), "b0006_b": _tri([(0, 5, 0), (1, 5, 0), (0, 6, 0)])}
    edit = {"b0006_b": base["b0006_b"],
            "p": _tri(pts[0:3]),
            "q": _tri(pts[3:5] + [(50, 50, 50)]),
            "s": _tri(pts[6:7] + [(60, 60, 60), (61, 60, 60)]),
            "r": _tri(pts[5:6] + [(70, 70, 70), (71, 70, 70)])}
    with pytest.raises(ShapeDiffError, match="objects differ") as exc:
        match.classify(base, edit)
    msg = str(exc.value)
    assert "b0005_a" in msg and "--delete 5" in msg
    assert msg.index("p (3)") < msg.index("q (2)") < msg.index("r (1)")
    assert "s (1)" not in msg                       # up to three, ties by name
    stock, added, _ = match.classify(base, edit, delete=(5,))
    assert stock == {"b0006_b": 6} and [a.name for a in added] == ["p", "q", "r", "s"]


def test_with_deletions_reads_no_block_from_edit_names():
    from tools.shape_diff import match
    base = {"b0005_a": _tri([(0, 0, 0), (1, 0, 0), (0, 1, 0)])}
    full = match.with_deletions(base, {"replicator": base["b0005_a"]}, [5])
    assert set(full) == {"b0005_a", "replicator"} and full["b0005_a"].positions == []


def test_added_positions_are_refs_never_literals(tmp_path):
    from tools.shape_diff import match, payload
    from tools.shape_diff.payload import Ref
    shapes = {3: _quad(3)}
    index = match.NifIndex(list(shapes.values()))
    mesh = _tri([(1, 0, 0), (2.0, 0.1, 0.0), (1.5, 1.5, 0.25)])
    rec = match.diff_added(_added("new"), mesh, shapes, index, _dirs(tmp_path, "wall.tga"))
    assert rec["kind"] == 0 and rec["template"] is None and rec["name"] == "new"
    pos = [p for p, _ in rec["vertices"]]
    assert all(isinstance(p, Ref) for p in pos)
    assert pos[0] == Ref(3, 1)                                  # on an original
    assert pos[1].block == 3 and pos[1].vertex == 1             # nearest: (1, 0, 0)
    assert pos[2].block == 3 and pos[2].vertex == 2             # nearest: (1, 1, 0)
    for p, want in zip(pos, mesh.positions):
        assert _resolve(shapes, p, IDENTITY) == pytest.approx(want)
    assert rec["triangles"] == [(0, 1, 2)]
    assert rec["albedo"] == "wall.tga"
    payload.encode_added([rec])                                 # never a literal


def test_nearest_widens_until_a_hit_and_breaks_ties_low():
    from tools.shape_diff import match
    from tools.shape_diff.payload import Ref
    index = match.NifIndex([_quad(3), _quad(4, offset=(100.0, 0.0, 0.0))])
    assert index.nearest((40.0, 0.3, 0.0)) == Ref(3, 1)
    assert index.nearest((70.0, 0.0, 0.0)) == Ref(4, 0)
    twin = match.NifIndex([_quad(4), _quad(3)])                 # same positions
    assert twin.nearest((-2.0, -2.0, 0.0)) == Ref(3, 0)


def test_added_uv_reuses_any_original_uv(tmp_path):
    from tools.shape_diff import match
    from tools.shape_diff.payload import Ref
    shapes = {3: _quad(3),
              4: _quad(4, uvs=((0.9, 0.9), (0.7, 0.7), (0.5, 1.0), (0.6, 0.6)))}
    index = match.NifIndex(list(shapes.values()))
    mesh = _tri([(0, 0, 0), (1, 0, 0), (3.0, 3.0, 0.0)],
                uvs=[(0.9, 0.9),          # at block 3 v0 (the position ref), block 4's UV
                     (0.5, 0.0),          # block 3 v1's own UV
                     (0.5, 1.0)])         # off any original; 3 v2 and 4 v2 carry it
    rec = match.diff_added(_added("new"), mesh, shapes, index, _dirs(tmp_path, "wall.tga"))
    (p0, uv0), (p1, uv1), (p2, uv2) = rec["vertices"]
    assert p0 == Ref(3, 0) and uv0 == Ref(4, 0)                 # AT p, another block
    assert p1 == Ref(3, 1) and uv1 == Ref(3, 1)                 # its own
    assert uv2 == Ref(3, 2)                                     # anywhere, lowest
    lit = _tri([(0, 0, 0), (1, 0, 0), (1, 1, 0)], uvs=[(0.0, 0.0), (0.5, 0.0), (0.123, 0.456)])
    rec = match.diff_added(_added("lit"), lit, shapes, index, _dirs(tmp_path, "wall.tga"))
    assert rec["vertices"][2][1] == pytest.approx((0.123, 0.456))


def test_copy_positions_are_in_the_template_frame(tmp_path):
    from tools.shape_diff import frames, match
    from tools.shape_diff.payload import Ref
    t = _quad(7, offset=(10.0, 0.0, 0.0), world_offset=(10.0, 0.0, 0.0))
    other = _quad(2, offset=(10.0, 0.0, 0.0))                   # coincides with 7
    shapes = {7: t, 2: other}
    index = match.NifIndex([other, t])
    mesh = _tri([(10, 0, 0), (11, 0, 1), (11, 1, 1)])
    rec = match.diff_added(_added("b0007_x.001", 1, 7), mesh, shapes, index,
                           _dirs(tmp_path, "wall.tga"))
    assert rec["kind"] == 1 and rec["template"] == 7
    pos = [p for p, _ in rec["vertices"]]
    assert pos[0] == Ref(7, 0)                                  # the template's own first
    assert pos[1].delta == pytest.approx((0.0, 0.0, 1.0))
    inv = frames.affine_inverse(t["world"])
    for p, want in zip(pos, mesh.positions):
        assert _resolve(shapes, p, inv) == pytest.approx(frames.apply(inv, want))


def test_faces_without_material_take_the_single_albedo(tmp_path, capsys):
    from tools.shape_diff import match
    shapes = {3: _quad(3)}
    index = match.NifIndex([shapes[3]])
    uv = (0.1, 0.1)
    mesh = _mesh([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
                 [[(0, uv), (1, uv), (2, (0.2, 0.2))], [(0, uv), (2, (0.2, 0.2)), (3, uv)],
                  [(1, uv), (3, uv), (0, (0.3, 0.3))]],
                 ["wall.tga", None, None])
    rec = match.diff_added(_added("walls_and_pillars"), mesh, shapes, index,
                           _dirs(tmp_path, "wall.tga"))
    assert rec["albedo"] == "wall.tga"
    assert "walls_and_pillars: 2 faces with no material take wall.tga" in capsys.readouterr().out


def test_two_albedos_in_an_added_object_are_refused(tmp_path):
    from tools.shape_diff import ShapeDiffError, match
    shapes = {3: _quad(3)}
    uv = (0.1, 0.1)
    mesh = _mesh([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
                 [[(0, uv), (1, uv), (2, (0.2, 0.2))], [(0, uv), (2, (0.2, 0.2)), (3, uv)]],
                 ["a.tga", "b.tga"])
    with pytest.raises(ShapeDiffError, match=r"alcoves: .*a\.tga.*b\.tga"):
        match.diff_added(_added("alcoves"), mesh, shapes, match.NifIndex([shapes[3]]),
                         _dirs(tmp_path, "a.tga", "b.tga"))


def test_added_object_corner_without_uv_is_refused(tmp_path):
    from tools.shape_diff import ShapeDiffError, match
    shapes = {3: _quad(3)}
    mesh = _tri([(0, 0, 0), (1, 0, 0), (1, 1, 0)], uvs=[(0.1, 0.1), None, (0.1, 0.2)])
    with pytest.raises(ShapeDiffError, match="replicator: .*no UV"):
        match.diff_added(_added("replicator"), mesh, shapes, match.NifIndex([shapes[3]]),
                         _dirs(tmp_path, "wall.tga"))


def test_added_object_duplicating_a_stock_shape_is_flagged(tmp_path):
    from tools.shape_diff import match
    shapes = {3: _quad(3)}
    index = match.NifIndex([shapes[3]])
    dup = _tri([(0, 0, 0), (1, 0, 0), (1, 1, 0)])
    rec = match.diff_added(_added("b0003_x.001", 1, 3), dup, shapes, index,
                           _dirs(tmp_path, "wall.tga"))
    assert rec["duplicates"] == [3]
    off = _tri([(0, 0, 0), (1, 0, 0), (1, 1, 0.5)])
    rec = match.diff_added(_added("b0003_x.002", 1, 3), off, shapes, index,
                           _dirs(tmp_path, "wall.tga"))
    assert "duplicates" not in rec
    # A duplicate of triangles that no longer draw (removed, deleted) is no duplicate.
    rec = match.diff_added(_added("b0003_x.001", 1, 3), dup, shapes, index,
                           _dirs(tmp_path, "wall.tga"), gone={3: {0}})
    assert "duplicates" not in rec
    rec = match.diff_added(_added("b0003_x.001", 1, 3), dup, shapes, index,
                           _dirs(tmp_path, "wall.tga"), gone={3: {1}})
    assert rec["duplicates"] == [3]


def _two_shape_export(tmp_path):
    from tools.shape_diff import obj_io
    a, b = _quad(11), _quad(12, offset=(5.0, 0.0, 0.0))
    obj, mtl = tmp_path / "x.obj", tmp_path / "x.mtl"
    obj_io.write_obj([a, b], obj, mtl, lambda n: None)
    return [a, b], obj_io.read_objects(obj)


def test_partial_refuses_run_when_skipped_object_absorbed_a_delete(tmp_path):
    from tools.shape_diff import ShapeDiffError, match, obj_io
    shapes, base = _two_shape_export(tmp_path)
    na, nb = obj_io.object_name(shapes[0]), obj_io.object_name(shapes[1])
    joined = _tri([(5, 0, 0), (6, 0, 0), (6, 1, 0)], uvs=[(0.1, 0.1), None, (0.1, 0.2)])
    edit = match.with_deletions(base, {na: base[na], "joined": joined}, [12])
    dirs = _dirs(tmp_path, "wall.tga")
    with pytest.raises(ShapeDiffError, match="joined: .*no UV"):
        match.diff(shapes, base, edit, texture_dirs=dirs)
    with pytest.raises(ShapeDiffError, match=f"joined.*{nb}|{nb}.*joined"):
        match.diff(shapes, base, edit, partial=True, texture_dirs=dirs)
    # Not absorbed: far from the deleted block, the skip is just a skip.
    far = _tri([(50, 0, 0), (51, 0, 0), (51, 1, 0)], uvs=[(0.1, 0.1), None, (0.1, 0.2)])
    edit = match.with_deletions(base, {na: base[na], "joined": far}, [12])
    edits, added, skipped = match.diff(shapes, base, edit, partial=True, texture_dirs=dirs)
    assert [e["block"] for e in edits] == [12] and added == []
    assert [n for n, _ in skipped] == ["joined"]


def _separated(tmp_path, copy_uv=(0.1, 0.2)):
    """Blender's Separate (P) on stock S (block 11, two triangles): S keeps
    its first face, `S.001` holds the second (same positions, own albedo)."""
    from tools.shape_diff import obj_io
    shapes, base = _two_shape_export(tmp_path)
    s = obj_io.object_name(shapes[0])
    kept, moved = base[s].faces
    edit = dict(base)
    edit[s] = _mesh(base[s].positions, [kept], [None])
    pos = [base[s].positions[v] for v, _ in moved]
    edit[s + ".001"] = _tri(pos, uvs=[(0.1, 0.1), (0.2, 0.1), copy_uv])
    return shapes, base, edit, s


def test_skipped_separated_copy_keeps_its_stock_removal_out(tmp_path):
    from tools.shape_diff import ShapeDiffError, match
    shapes, base, edit, s = _separated(tmp_path, copy_uv=None)      # the copy is refused
    dirs = _dirs(tmp_path, "wall.tga")
    with pytest.raises(ShapeDiffError, match=r"\.001: .*no UV"):
        match.diff(shapes, base, edit, texture_dirs=dirs)
    edits, added, skipped = match.diff(shapes, base, edit, partial=True, texture_dirs=dirs)
    assert edits == [] and added == []                               # no hole lands
    why = dict(skipped)
    assert "no UV" in why[s + ".001"]
    assert f"depends on skipped {s}.001" in why[s]


def test_skipped_stock_keeps_its_separated_copy_out(tmp_path):
    from tools.shape_diff import ShapeDiffError, match
    shapes, base, edit, s = _separated(tmp_path)
    dirs = _dirs(tmp_path, "wall.tga")
    edits, added = match.diff(shapes, base, edit, texture_dirs=dirs)
    assert [e["block"] for e in edits] == [11] and [r["name"] for r in added] == [s + ".001"]
    assert "duplicates" not in added[0]          # the face it copies, S removes
    # S refused (its kept face flipped): S draws stock, so the copy would draw twice
    edit[s] = _mesh(base[s].positions, [list(reversed(edit[s].faces[0]))], [None])
    edits, added, skipped = match.diff(shapes, base, edit, partial=True, texture_dirs=dirs)
    assert edits == [] and added == []
    why = dict(skipped)
    assert "winding" in why[s] and f"skipped {s}" in why[s + ".001"]
    # S excluded: same, and without --partial it is refused naming both
    edit[s] = _mesh(base[s].positions, [base[s].faces[0]], [None])
    edits, added, skipped = match.diff(shapes, base, edit, partial=True, exclude=[11],
                                       texture_dirs=dirs)
    assert added == [] and f"excluded {s}" in dict(skipped)[s + ".001"]
    with pytest.raises(ShapeDiffError, match=rf"{s}\.001: .*excluded {s}"):
        match.diff(shapes, base, edit, exclude=[11], texture_dirs=dirs)


def test_skipped_stock_keeps_a_true_duplicate_copy(tmp_path):
    # S refused but still has every face: a copy duplicating one doubles
    # nothing the export doesn't already show (b0292_Normal.001), so it lands.
    from tools.shape_diff import match
    shapes, base, edit, s = _separated(tmp_path)
    edit[s] = _mesh(base[s].positions, [base[s].faces[0], list(reversed(base[s].faces[1]))],
                    [None, None])
    edits, added, skipped = match.diff(shapes, base, edit, partial=True,
                                       texture_dirs=_dirs(tmp_path, "wall.tga"))
    assert [r["name"] for r in added] == [s + ".001"] and [n for n, _ in skipped] == [s]


def test_added_records_are_sorted_by_name(tmp_path, capsys):
    from tools.shape_diff import match, obj_io
    shapes, base = _two_shape_export(tmp_path)
    na = obj_io.object_name(shapes[0])
    edit = dict(base)
    edit["zeta"] = _tri([(0, 3, 0), (1, 3, 0), (1, 4, 0)])
    edit[na + ".001"] = _tri([(0, 0, 2), (1, 0, 2), (1, 1, 2)])
    edit["alpha"] = _tri([(0, 6, 0), (1, 6, 0), (1, 7, 0)])
    edit["lonely"] = _mesh([(9, 9, 9)], [])
    edits, added = match.diff(shapes, base, edit, texture_dirs=_dirs(tmp_path, "wall.tga"))
    assert edits == []
    assert [r["name"] for r in added] == ["alpha", na + ".001", "zeta"]
    assert [r["kind"] for r in added] == [0, 1, 0] and added[1]["template"] == 11
    assert "lonely: no faces, skipped" in capsys.readouterr().out
