"""Box glow regions read + resolve an optional (forward, up) orientation."""
import App
from engine.appc import subsystem_glow as sg


def _box_prop(orientation=None):
    # A real template, authored through the data bag's setters as a mod
    # hardpoint does (C runtime phase 2 Task 7: the bag is the template's
    # C catch-all; read back through read_indexed_setter_args).
    prop = App.HullProperty_Create("Hull")
    prop.SetGlowRegionShape(0, "Box")
    prop.SetGlowRegionPosition(0, 0.0, 0.0, 0.0)
    prop.SetGlowRegionScale(0, 0.2, 0.2, 0.05)
    if orientation is not None:
        (fx, fy, fz), (ux, uy, uz) = orientation
        prop.SetGlowRegionOrientation(0, fx, fy, fz, ux, uy, uz)
    return prop


def test_box_without_orientation_reads_none():
    regions = sg.baked_glow_regions(_box_prop())
    assert regions[0]["shape"] == "Box"
    assert regions[0].get("orientation") is None


def test_box_with_orientation_reads_basis():
    ori = ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0))   # forward=+X, up=+Z
    regions = sg.baked_glow_regions(_box_prop(ori))
    assert regions[0]["orientation"] == ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0))


def test_resolve_box_op_carries_identity_by_default():
    op = sg.resolve_baked_region(
        {"shape": "Box", "position": (0.0, 0.0, 0.0), "scale": (0.2, 0.2, 0.05)},
        (0.0, 0.0, 0.0))
    # ("box", center, half_extents, forward, up)
    assert op[0] == "box"
    assert op[3] == (0.0, 1.0, 0.0) and op[4] == (0.0, 0.0, 1.0)


def test_resolve_box_op_carries_orientation():
    op = sg.resolve_baked_region(
        {"shape": "Box", "position": (0.0, 0.0, 0.0), "scale": (0.2, 0.2, 0.05),
         "orientation": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0))},
        (0.0, 0.0, 0.0))
    assert op[3] == (1.0, 0.0, 0.0) and op[4] == (0.0, 0.0, 1.0)


def test_box_with_malformed_orientation_falls_back_to_none():
    # A hand-authored SetGlowRegionOrientation with wrong arity (5 args) must
    # not raise out of baked_glow_regions — it degrades to no orientation.
    prop = App.HullProperty_Create("Hull")
    prop.SetGlowRegionShape(0, "Box")
    prop.SetGlowRegionScale(0, 0.2, 0.2, 0.05)
    prop.SetGlowRegionOrientation(0, 1.0, 0.0, 0.0, 0.0)   # 4 trailing args
    regions = sg.baked_glow_regions(prop)   # must not raise
    assert regions[0].get("orientation") is None
