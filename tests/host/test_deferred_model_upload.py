"""Deferred model uploads (render-thread spec 2026-12-03 §6.4, Task 3).

load_model builds the model's CPU side in the call, so model_aabb answers the
same call, but its GL objects are made by a job on the GPU resource queue,
which frame() drains before it draws. The cube is test_load_model_scale's
glTF fixture: half-extent 1.75 m = 1 model unit, centred on the origin.
"""
import os

import pytest

from tests.host.test_load_model_scale import _write_cube_gltf


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setenv("OPEN_STBC_HOST_HEADLESS", "1")
    monkeypatch.setenv("DAUNTLESS_RENDER_INLINE", "1")
    import _dauntless_host
    try:
        _dauntless_host.init(64, 64, "deferred-model-upload")
    except RuntimeError as e:
        pytest.skip(f"no GL context: {e}")
    try:
        yield _dauntless_host
    finally:
        _dauntless_host.shutdown()


def test_model_cpu_data_immediate_gpu_deferred(host, tmp_path):
    p = _write_cube_gltf(tmp_path, half_m=1.75)
    before = host.gpu_queue_pending()["jobs"]
    handle = host.load_model(str(p), [str(tmp_path)])

    # CPU data: the same call, the same box as before deferral.
    centre, half = host.model_aabb(handle)
    assert centre == pytest.approx((0.0, 0.0, 0.0), abs=1e-4)
    assert half == pytest.approx((1.0, 1.0, 1.0), abs=1e-4)

    # GPU data: queued, not made.
    assert host.gpu_queue_pending()["jobs"] > before

    iid = host.create_instance(handle)
    host.set_world_transform(iid, [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ])
    host.set_camera(eye=(0.0, 0.0, 10.0), target=(0.0, 0.0, 0.0),
                    up=(0.0, 1.0, 0.0), fov_y_rad=1.0, near=0.1, far=100.0)
    host.frame()

    assert host.gpu_queue_pending()["jobs"] == 0
    assert host.hull_stats()["opaque_mesh_draws"] > 0
