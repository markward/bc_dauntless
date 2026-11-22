"""Root-cause regression: torpedo hits must emit a persistent damage decal.

Bug: `projectiles.update_all` resolved the mesh surface normal via
`_resolve_hit_point` but DISCARDED it (returned a 3-tuple), and
`host_loop._advance_combat` then passed `normal=None` to `apply_hit`. Since
`hit_feedback.dispatch` only emits a decal when `normal is not None`, NO
torpedo decal ever rendered in the live game — scorch was invisible.

The phaser path (the working reference) forwards its resolved `impact_normal`;
the torpedo path must do the same. These tests pin that contract.
"""
from tests.helpers import sub_members as _sm
import pytest

from tests.helpers.one_set import InSet, one_set_for

from engine import host_io
from engine.appc import effect_queue
from engine.appc.math import TGPoint3
from engine.appc.projectiles import Torpedo, register, _active
from tests.helpers.oracle_k3 import update_all
from tests.helpers import obj_members  # noqa: E402


@pytest.fixture(autouse=True)
def clear_registry():
    _active.clear()
    yield
    _active.clear()


class _FakeShip(InSet):
    """Minimal victim sufficient for update_all collision + apply_hit routing.

    Shields are absent (offline) so post-shield damage reaches the hull and
    `absorbed_hull > 0` — the condition dispatch requires to emit a decal.
    """
    def __init__(self, x, y, z, radius=10.0):
        self._loc = TGPoint3(x, y, z)
        self._r = radius
        self._hull = _Hull()
        self.damaged = []

    def GetWorldLocation(self): return self._loc
    def GetRadius(self): return self._r
    def IsDead(self): return 0
    def GetShields(self): return None              # offline -> full hull damage
    def GetHull(self): return self._hull
    def DamageSystem(self, sub, amt, source=None): self.damaged.append((sub, amt))
    def GetNumChildSubsystems(self): return 0      # no subsystems to iterate


class _Hull:
    def IsDestroyed(self): return 0


class _Host:
    """host_io spy holder: a successful mesh trace, installed onto the
    host_io wrapper by the `make_host` fixture."""
    def __init__(self, normal):
        self._normal = normal          # 3-tuple, as the real binding returns

    def ray_trace_mesh(self, iid, origin, direction, max_dist):
        # (point, normal, t) — same shape the real binding returns.
        return ((5.0, 0.0, 0.0), self._normal, 5.0)


@pytest.fixture
def make_host(monkeypatch):
    """Return a factory that installs an _Host spy onto host_io's
    ray_trace_mesh and returns it."""
    def _factory(normal):
        h = _Host(normal=normal)
        monkeypatch.setattr(host_io, "ray_trace_mesh", h.ray_trace_mesh)
        return h
    return _factory


def _torp(src):
    t = Torpedo()
    t.SetTranslateXYZ(0, 0, 0)
    obj_members.put(t, _velocity=TGPoint3(10, 0, 0))
    _sm.put(t, _ttl=30.0)
    _sm.put(t, _age=0.0)
    _sm.put(t, _source_ship=src)
    _sm.put(t, _damage=100.0)
    register(t)
    return t


def test_update_all_forwards_resolved_hit_normal(make_host):
    """update_all must return the mesh normal, not discard it."""
    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0)
    _torp(src)
    make_host(normal=(0.0, 0.0, 1.0))

    hits = update_all(0.1, [src, target], ship_instances={target: "IID"})

    assert len(hits) == 1
    rec = hits[0]
    assert len(rec) == 4, \
        "update_all must forward the hit normal (got %d-tuple)" % len(rec)
    _t, ship, point, normal = rec
    assert ship is target
    assert normal is not None, "mesh-trace normal was discarded"
    assert abs(normal.z - 1.0) < 1e-6


def test_torpedo_path_emits_decal_end_to_end(make_host, monkeypatch):
    """The full torpedo hit path (update_all -> apply_hit) hands the hit's
    presentation everything its decal needs: the normal, hull damage, an
    instance map, persist_decal, a scorch weapon. The target is a duck-typed
    fake with no mirror row, which combat.apply_hit refuses since native App
    layer Stage 3e Task 6 (damage_refusals no_row): the deleted Python body,
    combat._apply_hit -- frozen as tests/helpers/oracle_apply_hit.py since C
    runtime phase 2 Task 12 -- is the reference pinned here. The decal itself is
    HIT_PRESENT's native body's (Stage 9+10 Task D5), which reads the ship
    ROW's instance -- a row-less fake has none; the decal's own gates are
    pinned on real ships by test_decal_emission."""
    from tests.helpers.oracle_apply_hit import apply_hit
    from engine.appc import hit_feedback
    from tests.helpers.hit_present_spy import observe

    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    calls = observe(monkeypatch)
    src = _FakeShip(-100, 0, 0)
    target = _FakeShip(5, 0, 0, radius=10.0)
    _torp(src)
    make_host(normal=(0.0, 0.0, 1.0))
    ship_instances = {target: "IID"}

    hits = update_all(0.1, [src, target], ship_instances=ship_instances)

    # Replicate host_loop._advance_combat's torpedo loop (the fixed form).
    for torpedo, ship, hit_point, hit_normal in hits:
        apply_hit(ship, _sm.get(torpedo, '_damage'), hit_point,
                  source=_sm.get(torpedo, '_source_ship'),
                  normal=hit_normal, ship_instances=ship_instances,
                  weapon_type="torpedo", hardpoint_weapon=torpedo)
    effect_queue.boundary()             # the tick boundary

    [kw] = calls.hits
    assert kw["ship"] is target
    assert kw["normal"] is not None, "torpedo hull hit lost its normal"
    assert abs(kw["normal"].z - 1.0) < 1e-6
    assert kw["absorbed_hull"] > 0.0
    assert kw["ship_instances"] and kw["persist_decal"]
    assert kw["weapon_type"] == "torpedo"


@pytest.fixture(autouse=True)
def _doubles_share_one_set(monkeypatch):
    """A torpedo only meets ships in its own FRAME (engine.systems.frames);
    the doubles all stand in one set, and a torpedo joins its shooter's."""
    one_set_for(_FakeShip, monkeypatch=monkeypatch)
