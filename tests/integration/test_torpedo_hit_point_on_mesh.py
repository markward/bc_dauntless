"""Torpedo impact point is the mesh-trace return value when the renderer is
wired, not the torpedo's post-advance position. Task 4: the mesh trace routes
through host_io.ray_trace_mesh, so the test patches that wrapper.

The torpedo step here is the Python one -- K3's frozen oracle
(tests/helpers/oracle_k3.py, installed by the test with the other oracles
and the frozen Python damage path; native App layer Stage 3b): these are
fake ships the native K3 leaves out of its scan, and the native step obeys neither a
patched trace nor a spy on apply_hit (the Appc contract)."""
from tests.helpers import sub_members as _sm
import pytest
from unittest.mock import patch

from engine import host_io
from engine.appc.math import TGPoint3
from engine.appc import projectiles
from engine.appc.projectiles import Torpedo, register
from engine.host_loop import _advance_combat
from tests.helpers import obj_members  # noqa: E402


SURFACE_POINT = (12.5, -3.0, 7.25)


def _fake_ray_trace_mesh(iid, origin, direction, max_dist):
    return (SURFACE_POINT, (0.0, 0.0, -1.0), 1.0)


@pytest.fixture(autouse=True)
def clear_torpedo_registry():
    projectiles._active.clear()
    yield
    projectiles._active.clear()


def test_torpedo_hit_uses_mesh_trace_point(monkeypatch):
    from tests.unit.test_torpedo_advance import _FakeShip
    from tests.helpers.one_set import share_one_set

    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0)
    share_one_set(src, target)   # the torpedo joins src's set on register
    t = Torpedo()
    t.SetTranslateXYZ(0, 0, 0)
    obj_members.put(t, _velocity=TGPoint3(10, 0, 0))
    _sm.put(t, _ttl=30.0)
    _sm.put(t, _age=0.0)
    _sm.put(t, _source_ship=src)
    _sm.put(t, _damage=100.0)
    register(t)

    monkeypatch.setattr(host_io, "ray_trace_mesh", _fake_ray_trace_mesh)
    from tests.helpers import (oracle_apply_hit, oracle_k0, oracle_k2,
                               oracle_k3, oracle_k4)
    for oracle in (oracle_k0, oracle_k2, oracle_k3, oracle_k4,
                   oracle_apply_hit):
        oracle.install(monkeypatch)

    captured = {}
    sentinel = object()

    # Patch apply_hit to capture the hit_point it receives.
    import engine.appc.combat as combat

    def spy(ship, damage, hit_point, source, **kwargs):
        captured["hit_point"] = hit_point

    with patch.object(combat, "apply_hit", spy):
        _advance_combat([src, target], dt=0.1,
                        ship_instances={target: sentinel})

    assert "hit_point" in captured, "apply_hit was never called"
    p = captured["hit_point"]
    assert p.x == pytest.approx(SURFACE_POINT[0])
    assert p.y == pytest.approx(SURFACE_POINT[1])
    assert p.z == pytest.approx(SURFACE_POINT[2])
