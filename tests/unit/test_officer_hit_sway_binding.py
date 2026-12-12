"""add_officer_hit_sway: host binding + renderer wrapper."""
import _dauntless_host
from engine import renderer


def test_binding_exists_and_ignores_unknown_id():
    assert _dauntless_host.add_officer_hit_sway(
        _dauntless_host.InstanceId(), 1.0, 0.0, 3.0, 0.0, 0.15, 1.0) is None


def test_renderer_wrapper_forwards(monkeypatch):
    calls = []

    class Stub:
        def add_officer_hit_sway(self, *a):
            calls.append(a)

    monkeypatch.setattr(renderer, "_h", Stub())
    renderer.add_officer_hit_sway(7, 1, 0, 3, 0.1, 0.15, 1.0)
    assert calls == [(7, 1.0, 0.0, 3.0, 0.1, 0.15, 1.0)]
    assert all(isinstance(v, float) for v in calls[0][1:])
