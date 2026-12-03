"""The draw reads the frame packet (render-thread spec 6.3, plan Task 6).

frame() builds this frame's packet from the main-side scene, then draws only
from it. In inline mode the build and the draw run in the same call, so a
setting changed before frame() is in the image that frame() finishes, exactly
as when the draw read the globals directly: a setting the packet failed to
carry would show up here as the OLD lighting in the first image.
"""
import os

import pytest

from tests.helpers import bc_assets

pytest.importorskip("_dauntless_host")

GAME = bc_assets.GAME_ROOT
GALAXY_NIF = GAME / "data" / "Models" / "Ships" / "Galaxy" / "Galaxy.nif"
TEX_SEARCH = GAME / "data" / "Models" / "SharedTextures" / "FedShips" / "High"


@pytest.fixture
def host(monkeypatch):
    if not GALAXY_NIF.is_file():
        pytest.skip("BC assets not available")
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "1")
    import _dauntless_host as h
    h.init(320, 180, "test_render_frame_reads_packet")
    try:
        # Grain, vignette and aberration vary frame to frame; off, two frames
        # of an unchanged scene are the same image.
        h.filmic_set_enabled(False)
        h.set_camera(eye=(0.0, -1500.0, 0.0), target=(0.0, 0.0, 0.0),
                     up=(0.0, 0.0, 1.0), fov_y_rad=1.0472, near=1.0,
                     far=100000.0)
        m = h.load_model(str(GALAXY_NIF), str(TEX_SEARCH))
        iid = h.create_instance(m)
        h.set_world_transform(iid, [1, 0, 0, 0, 0, 1, 0, 0,
                                    0, 0, 1, 0, 0, 0, 0, 1])
        yield h
    finally:
        h.shutdown()


def _centre_red(h, path):
    """frame() once with a PNG requested; the red channel of the image's
    centre 5x5 block, summed."""
    from PIL import Image

    h.request_frame_png(str(path))
    h.frame()
    h.wait_for_render()   # the draw writes it (spec 6.6)
    assert path.exists(), "frame() wrote no PNG"
    with Image.open(path) as im:
        im = im.convert("RGB")
        w, hgt = im.size
        cx, cy = w // 2, hgt // 2
        total = sum(im.getpixel((x, y))[0]
                    for x in range(cx - 2, cx + 3) for y in range(cy - 2, cy + 3))
    path.unlink()
    return total


def test_a_lighting_change_is_in_the_frame_that_follows_it(host, tmp_path):
    h = host
    png = tmp_path / "frame.png"
    h.set_lighting((0.0, 0.0, 0.0), [])
    dark = _centre_red(h, png)

    h.set_lighting((1.0, 0.0, 0.0), [])
    first = _centre_red(h, png)
    second = _centre_red(h, png)

    assert first > dark + 25 * 50, (
        f"the frame after set_lighting did not draw the new lighting: "
        f"dark={dark} first={first}")
    assert abs(first - second) <= 25 * 4, (
        f"an unchanged scene drew differently on its next frame: "
        f"first={first} second={second}")
