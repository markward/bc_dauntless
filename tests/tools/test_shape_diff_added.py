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
