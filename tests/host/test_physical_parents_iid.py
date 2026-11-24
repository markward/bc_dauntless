"""physical_parents.part_for_property hands its `iid` to the geometric rule
(checkpoint A sweep 16-6).

The rule is C (native/src/host/articulation_native.cc part_for_property ->
part_for_mount -> part_boxes): with a render instance's id it learns the
leaf's model and part boxes from that instance the first time, and the
model's nearest part answers; without one an unknown leaf has no answer.
Headless there is no instance to learn from, so the forwarding is only
visible with a real one: this boots the headless host and realizes one Bird
of Prey, as tests/host/test_spv_decals_e2e.py does its Ambassador.
"""
import os

import pytest

import _dauntless_host as _h

from engine import host_io
from engine.appc import articulation, physical_parents as pp
from engine.appc.properties import TGModelProperty
from tests.helpers import bc_assets

BOP_DIR = bc_assets.GAME_ROOT / "data" / "Models" / "Ships" / "BirdOfPrey"
BOP_NIF = BOP_DIR / "BirdOfPrey.nif"
_PT = (0.0, 0.0, 0.0)


@pytest.fixture(scope="module")
def iid():
    if not BOP_NIF.is_file():
        pytest.skip(f"BC asset not available at {BOP_NIF}")
    saved = os.environ.get("OPEN_STBC_HOST_HEADLESS")
    os.environ["OPEN_STBC_HOST_HEADLESS"] = "1"
    host = _h
    try:
        try:
            host.init(64, 64, "physical-parents-iid")
        except RuntimeError as e:
            pytest.skip(f"no GL context available: {e}")
        try:
            model = host.load_model(str(BOP_NIF), str(BOP_DIR / "High"))
            yield host.create_instance(model)
        finally:
            host.shutdown()
    finally:
        if saved is None:
            os.environ.pop("OPEN_STBC_HOST_HEADLESS", None)
        else:
            os.environ["OPEN_STBC_HOST_HEADLESS"] = saved


def _prop(parent=None):
    p = TGModelProperty("Port Phaser")
    p.SetPhysicalParent(parent)
    return p


def _forget(leaf, boxes):
    _h.art_attribution_forget(models=True, mounts=True, boxes=boxes,
                              leaf=leaf)


@pytest.fixture
def leaf():
    """A leaf nothing is known about, forgotten again afterwards."""
    name = "ppiidleaf"
    _forget(name, True)
    yield name
    _forget(name, True)


@pytest.mark.parametrize("prop", [None, "unset"])
def test_the_instance_id_reaches_the_geometric_rule(iid, leaf, prop):
    """No property and a property with no parent end in the geometric rule
    WITH the instance id: the leaf's model and boxes are learned from the
    instance and the model answers. The same call without the id learns
    nothing and has no answer."""
    p = None if prop is None else _prop()
    assert pp.part_for_property(leaf, p, _PT) is None
    assert articulation.leaf_model(leaf) is None
    assert not articulation.part_boxes_for(leaf)

    got = pp.part_for_property(leaf, p, _PT, iid)
    assert articulation.leaf_model(leaf) == host_io.instance_model(iid)
    boxes = articulation.part_boxes_for(leaf)
    assert boxes and got in boxes, (got, sorted(boxes or ()))


def test_a_missing_parent_falls_to_the_rule_with_the_instance_id(iid, leaf):
    """A parent the model lacks (the leaf's boxes known, its model not yet)
    falls to the geometric rule with the id too: the model is learned by
    that call and answers."""
    boxes = articulation.part_boxes_for(leaf, iid)
    assert boxes and "no such part" not in boxes
    _forget(leaf, False)
    assert articulation.leaf_model(leaf) is None
    got = pp.part_for_property(leaf, _prop("no such part"), _PT, iid)
    assert articulation.leaf_model(leaf) == host_io.instance_model(iid)
    assert got in boxes
