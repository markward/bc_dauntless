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
    assert rec["duplicates"] == {3: 1}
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
    assert rec["duplicates"] == {3: 1}


def test_added_object_partly_duplicating_a_stock_shape_is_flagged_with_counts(tmp_path):
    # b0292_Normal.001: most triangles redraw a still-drawn stock shape.
    from tools.shape_diff import match
    shapes = {3: _quad(3)}
    index = match.NifIndex([shapes[3]])
    uv = (0.1, 0.1)
    mesh = _mesh([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (5, 5, 5), (6, 5, 5)],
                 [[(0, uv), (1, uv), (2, uv)], [(0, uv), (2, uv), (3, uv)],
                  [(1, uv), (4, uv), (5, uv)]])
    rec = match.diff_added(_added("b0003_x.001", 1, 3), mesh, shapes, index,
                           _dirs(tmp_path, "wall.tga"))
    assert rec["duplicates"] == {3: 2}
    rec = match.diff_added(_added("b0003_x.001", 1, 3), mesh, shapes, index,
                           _dirs(tmp_path, "wall.tga"), gone={3: {1}})
    assert rec["duplicates"] == {3: 1}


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


# ---- write, verify and report added shapes (bridge_shape_diff) ----

def _appended(base, edit, name, positions, uvs, faces, albedo=None, normals=(), material=None):
    """`edit` = the `base` export plus object `name` (OBJ-frame `positions`,
    `uvs`, `normals`; `faces` = corners (v, vt[, vn]), 0-based within the
    object). With `albedo`, its faces use a new material mapping that file,
    in a .mtl beside `edit`; with `material`, that existing one."""
    lines = base.read_text(encoding="utf-8").splitlines()
    nv, nt, nn = (sum(1 for ln in lines if ln.startswith(t)) for t in ("v ", "vt ", "vn "))
    out = lines + [f"o {name}"]
    out += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in positions]
    out += [f"vt {u:.6f} {v:.6f}" for u, v in uvs]
    out += [f"vn {x:.6f} {y:.6f} {z:.6f}" for x, y, z in normals]
    if albedo:
        out[0] = f"mtllib {edit.stem}.mtl"
        edit.with_suffix(".mtl").write_text(
            base.with_suffix(".mtl").read_text(encoding="utf-8")
            + f"newmtl added_mat\nKd 1 1 1\nmap_Kd {albedo}\n", encoding="utf-8")
        out.append("usemtl added_mat")
    if material:
        out.append(f"usemtl {material}")
    for f in faces:
        out.append("f " + " ".join(
            f"{nv + c[0] + 1}/{nt + c[1] + 1}" + (f"/{nn + c[2] + 1}" if len(c) > 2 else "")
            for c in f))
    edit.write_text("\n".join(out) + "\n", encoding="utf-8")
    return edit


def _ebridge_cli(tmp_path):
    host = pytest.importorskip("_dauntless_host")
    if not (paths.game_root() / EBRIDGE).exists():
        pytest.skip("BC content not configured")
    from tools import bridge_shape_diff as cli
    return host, cli, cli.export(EBRIDGE, tmp_path)


def _ebridge_block_count(host):
    return host.nif_block_count(str(paths.game_root() / EBRIDGE))


_QUAD_OBJ = [(80.0, 20.0, -80.0), (81.0, 20.0, -80.0), (81.0, 21.0, -80.0), (80.0, 21.0, -80.0)]
_QUAD_UV = [(0.1, 0.1), (0.4, 0.1), (0.4, 0.4), (0.1, 0.4)]


def test_build_fix_round_trips_an_added_plain_shape(tmp_path, capsys):
    host, cli, base = _ebridge_cli(tmp_path)
    n = _ebridge_block_count(host)
    edit = _appended(base, tmp_path / "edit.obj", "replicator", _QUAD_OBJ, _QUAD_UV,
                     [[(0, 0), (1, 1), (2, 2)], [(0, 0), (2, 2), (3, 3)]], "stationcolor.tga")
    fix, edits = cli.build_fix(EBRIDGE, base, edit)
    assert "added_shapes" in fix and "shape_edits" not in fix
    assert fix["textures"] == [{"block": n + 1, "albedo": "stationcolor.tga"}]
    assert [(e["name"], e["block"]) for e in edits] == [("replicator", n + 1)]
    assert "verified 1 objects" in capsys.readouterr().out
    applied = host.nif_shapes(str(paths.game_root() / EBRIDGE), cli.fix_text(fix))
    assert [(s["block"], s["name"]) for s in applied if s["added"]] == [(n + 1, "replicator")]


def test_build_fix_round_trips_a_copy(tmp_path, capsys):
    host, cli, base = _ebridge_cli(tmp_path)
    n = _ebridge_block_count(host)
    lines = base.read_text(encoding="utf-8").splitlines()
    o = next(i for i, ln in enumerate(lines) if ln.startswith("o b0187_"))
    end = next(k for k in range(o + 1, len(lines)) if lines[k].startswith("o "))
    body = lines[o + 1:end]
    v0, t0 = (sum(1 for ln in lines[:o] if ln.startswith(t)) for t in ("v ", "vt "))
    pos = [tuple(float(c) for c in ln.split()[1:4]) for ln in body if ln.startswith("v ")]
    uvs = [tuple(float(c) for c in ln.split()[1:3]) for ln in body if ln.startswith("vt ")]
    faces = [[(int(a) - 1 - v0, int(b) - 1 - t0) for a, b in (t.split("/") for t in ln.split()[1:])]
             for ln in body if ln.startswith("f ")]
    [material] = [ln.split(None, 1)[1] for ln in body if ln.startswith("usemtl ")]
    edit = _appended(base, tmp_path / "edit.obj", lines[o][2:] + ".001",
                     [(x + 1.0, y, z) for x, y, z in pos], uvs, faces, material=material)
    fix, edits = cli.build_fix(EBRIDGE, base, edit)
    assert fix["textures"] == [{"block": n + 1, "albedo": "chair.tga"}]
    assert [(e["kind"], e["template"], e["block"]) for e in edits] == [(1, 187, n + 1)]
    assert "verified 1 objects" in capsys.readouterr().out
    applied = {s["block"]: s for s in host.nif_shapes(str(paths.game_root() / EBRIDGE),
                                                      cli.fix_text(fix))}
    assert applied[n + 1]["parent"] == applied[187]["parent"]


def test_build_fix_records_smoothing_on_an_added_shape(tmp_path, capsys):
    from tools.shape_diff import payload
    host, cli, base = _ebridge_cli(tmp_path)
    n = _ebridge_block_count(host)
    folded = _QUAD_OBJ[:3] + [(80.0, 21.0, -79.0)]          # a 55 degree fold on edge 0-2
    edit = _appended(base, tmp_path / "edit.obj", "replicator", folded, _QUAD_UV,
                     [[(0, 0, 0), (1, 1, 0), (2, 2, 0)], [(0, 0, 1), (2, 2, 1), (3, 3, 1)]],
                     "stationcolor.tga", normals=[(0.0, 0.0, 1.0), (0.57735, -0.57735, 0.57735)])
    fix, edits = cli.build_fix(EBRIDGE, base, edit)
    [rec] = payload.decode_smoothing_b64(fix["smoothing"])
    assert (rec["block"], rec["vertex_count"], len(rec["hard"]), rec["soft"]) == (n + 1, 4, 1, [])
    assert "verified smoothing on 1 edges" in capsys.readouterr().out


def _added_shape(block, positions, name="new", texture="wall.tga"):
    """An added shape as nif_shapes reports it: one triangle over `positions`."""
    return {"block": block, "name": name, "added": True, "parent": "", "hidden": False,
            "vertices": list(positions), "uvs": [(0.1, 0.1), (0.2, 0.1), (0.1, 0.2)],
            "colors": [], "uvs1": [], "triangles": [(0, 1, 2)], "textures": [texture],
            "world": IDENTITY}


_PTS = [(5.0, 0.0, 0.0), (6.0, 0.0, 0.0), (5.0, 1.0, 0.0)]


def test_verify_refuses_a_wrong_added_triangle():
    from tools.shape_diff import ShapeDiffError, verify
    s = dict(_quad(11), added=False)
    good = _added_shape(21, _PTS)
    objs = {21: ("new", _tri(_PTS))}
    assert verify.check([s], [s, good], {}, {21: "wall.tga"}, added_objects=objs) == 1
    wrong = dict(good, vertices=[_PTS[0], _PTS[1], (5.0, 2.0, 0.0)])
    with pytest.raises(ShapeDiffError, match="new: the applied fix lacks edit triangle"):
        verify.check([s], [s, wrong], {}, {21: "wall.tga"}, added_objects=objs)
    with pytest.raises(ShapeDiffError, match="new: texture wall.tga did not bind"):
        verify.check([s], [s, dict(good, textures=["Map 1.tga"])], {}, {21: "wall.tga"},
                     added_objects=objs)
    # Present but not first: the shape's first own texture is the one drawn.
    with pytest.raises(ShapeDiffError, match="new: texture wall.tga did not bind"):
        verify.check([s], [s, dict(good, textures=["Map 1.tga", "wall.tga"])], {},
                     {21: "wall.tga"}, added_objects=objs)
    with pytest.raises(ShapeDiffError, match="block 21 holds added shape 'other', not 'new'"):
        verify.check([s], [s, dict(good, name="other")], {}, {21: "wall.tga"},
                     added_objects=objs)


def test_verify_refuses_an_undeclared_or_missing_added_shape():
    from tools.shape_diff import ShapeDiffError, verify
    s = dict(_quad(11), added=False)
    good = _added_shape(21, _PTS)
    with pytest.raises(ShapeDiffError, match="adds shapes the fix does not declare: blocks 21"):
        verify.check([s], [s, good], {})
    with pytest.raises(ShapeDiffError, match="lacks the added shapes at blocks 23"):
        verify.check([s], [s, good], {}, {21: "wall.tga"},
                     added_objects={21: ("new", _tri(_PTS)), 23: ("more", _tri(_PTS))})


def test_fix_without_added_objects_is_unchanged(tmp_path):
    pytest.importorskip("_dauntless_host")
    dbridge = "data/Models/Sets/DBridge/Dbridge.NIF"
    if not (paths.game_root() / dbridge).exists():
        pytest.skip("BC content not configured")
    from tools import bridge_shape_diff as cli
    from tools.shape_diff import payload
    base = cli.export(dbridge, tmp_path)
    lines = base.read_text(encoding="utf-8").splitlines()
    i = lines.index("o b0468_Material_D_walls_1") + 1
    x, y, z = map(float, lines[i].split()[1:4])
    lines[i] = f"v {x:.6f} {y + 0.5:.6f} {z:.6f}" + "".join(" " + c for c in lines[i].split()[4:])
    edit = tmp_path / "edit.obj"
    edit.write_text("\n".join(lines) + "\n")
    fix, edits = cli.build_fix(dbridge, base, edit)
    assert list(fix.items()) == [("format", 1), ("source", dbridge),
                                 ("generator", cli.GENERATOR),
                                 ("shape_edits", payload.encode_b64(edits))]


def _synthetic_cli(monkeypatch, tmp_path, block_count=30):
    """bridge_shape_diff over two synthetic quads (blocks 11, 12) without
    the host: `_shapes`, `_block_count` and `_texture_dirs` are stubbed."""
    from tools import bridge_shape_diff as cli
    shapes, _ = _two_shape_export(tmp_path)
    monkeypatch.setattr(cli, "_shapes", lambda rel: shapes)
    monkeypatch.setattr(cli, "_block_count", lambda rel: block_count)
    dirs = _dirs(tmp_path, "wall.tga")
    monkeypatch.setattr(cli, "_texture_dirs", lambda rel: dirs)
    return cli, tmp_path / "x.obj"


_TRI_UV = [(0.1, 0.1), (0.2, 0.1), (0.1, 0.2)]


def test_added_blocks_follow_the_diff_order_never_re_sorted(monkeypatch, tmp_path):
    from tools.shape_diff import match, payload
    cli, base = _synthetic_cli(monkeypatch, tmp_path)
    edit = _appended(base, tmp_path / "e1.obj", "alpha", [(0, 3, 0), (1, 3, 0), (1, 4, 0)],
                     _TRI_UV, [[(0, 0), (1, 1), (2, 2)]], "wall.tga")
    edit = _appended(edit, tmp_path / "e2.obj", "zeta", [(0, 6, 0), (1, 6, 0), (1, 7, 0)],
                     _TRI_UV, [[(0, 0), (1, 1), (2, 2)]], "wall.tga")
    fix, edits = cli.build_fix(EBRIDGE, base, edit, verify=False)
    assert [(e["name"], e["block"]) for e in edits] == [("alpha", 31), ("zeta", 33)]
    assert [t["block"] for t in fix["textures"]] == [31, 33]
    real = match.diff

    def reversed_added(*a, **k):
        edits, added = real(*a, **k)
        return edits, added[::-1]
    monkeypatch.setattr(match, "diff", reversed_added)
    fix, edits = cli.build_fix(EBRIDGE, base, edit, verify=False)
    assert [(e["name"], e["block"]) for e in edits] == [("zeta", 31), ("alpha", 33)]
    assert fix["added_shapes"] == payload.encode_added_b64(edits)


def test_cli_reports_each_added_shape_and_warns_on_a_duplicate(monkeypatch, tmp_path, capsys):
    from tools.shape_diff import frames, obj_io
    cli, base = _synthetic_cli(monkeypatch, tmp_path)
    objs = obj_io.read_objects(base)
    s = next(n for n in objs if n.startswith("b0011"))
    face = objs[s].faces[0]
    edit = _appended(base, tmp_path / "e.obj", s + ".001",
                     [frames.bc_to_obj(objs[s].positions[v]) for v, _ in face],
                     [(uv[0], 1.0 - uv[1]) for _, uv in face],
                     [[(0, 0), (1, 1), (2, 2)]], "wall.tga")
    fix, edits = cli.build_fix(EBRIDGE, base, edit, verify=False)
    out = capsys.readouterr().out
    assert (f"warning: added {s}.001: 1/1 triangles coincide with block 11 (still "
            "drawn, so they draw twice); kept, as Blender shows it") in out
    [rec] = edits
    assert cli._summary(rec) == (f"added {s}.001: copy of block 11, 3 vertices, 1 triangles, "
                                 "texture wall.tga")
    (tmp_path / "fake.nif").write_bytes(b"fake")
    (tmp_path / "fixes").mkdir()
    monkeypatch.setattr(cli, "_nif_path", lambda rel: tmp_path / "fake.nif")
    monkeypatch.setattr(cli, "_fix_dir", lambda: tmp_path / "fixes")
    monkeypatch.setattr(cli, "build_fix", lambda rel, base, edit: (fix, edits))
    assert cli.main(["diff", "b.obj", "e.obj"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == cli._summary(rec) and out[-1].startswith("dry run;")
    plain = dict(rec, kind=0, template=None, name="replicator",
                 flipbook={"frames": ["a_0.tga", "a_1.tga"], "fps": 5.0})
    assert cli._summary(plain) == ("added replicator: plain, 3 vertices, 1 triangles, "
                                   "texture wall.tga (flipbook 2 frames @ 5 fps)")
