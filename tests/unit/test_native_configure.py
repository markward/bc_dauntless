"""native_combat.configure() and the mirror going live (spec
docs/superpowers/specs/2026-11-03-fire-control-native-only-design.md §4.1,
rulings M2, M9, M10 and R1; born as the switch's tests, whose switch native
App layer Stage 3b deleted: tests/unit/test_switch_deleted.py).

* Every kernel is native whenever the module is available and its
  self-check passed (M2, M9).
* A stale build (a missing binding) or a failed self-check raises at
  ``configure()`` instead of quietly leaving native off (M10).
* The per-test reset in tests/conftest.py leaves the mirror live (R1).
* Configure-first (Stage 7a): `reset()` keeps the mirror live, so a test of
  configure()'s failures goes back to the unconfigured state with the
  test-only `_unconfigure()` (every row forgotten first). A native entry
  before configure() raises (tests/unit/test_native_entries_require_
  configure.py; spec 2026-11-17-native-app-stage7a-configure-first-design.md
  §2.4).

No local reset fixture on purpose: the conftest test needs to see exactly
what the autouse reset left.
"""
import math

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

DT = 1.0 / 60.0


class _Without:
    """The bindings module with `missing` taken out: a stale build."""

    def __init__(self, real, missing):
        self._real = real
        self._missing = missing

    def __getattr__(self, name):
        if name == self._missing:
            raise AttributeError(name)
        return getattr(self._real, name)


def test_missing_binding_raises_at_configure(monkeypatch):
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _Without(_h, "combat_k1_begin_tractor"))
    assert not nc.available()
    with pytest.raises(RuntimeError,
                       match="stale build.*combat_k1_begin_tractor"):
        nc.configure({})
    assert not nc._enabled
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        nc.k0_weapons([], DT)           # no entry makes it live (7a)
    monkeypatch.setattr(nc, "_h", None)
    with pytest.raises(RuntimeError, match="_dauntless_host.*did not import"):
        nc.configure({})


@pytest.mark.parametrize("name", ("combat_subsys_run",
                                  "combat_subsys_roster",
                                  "combat_art_state",
                                  "combat_art_poses",
                                  "combat_art_transitions",
                                  "combat_set_art_poses",
                                  "combat_set_art_transitions",
                                  "combat_subsys_kinds",
                                  "combat_subsys_skips",
                                  "combat_subsys_skip_counts",
                                  "combat_subsys_skip_counts_reset"))
def test_each_subsystem_stage_binding_is_required(monkeypatch, name):
    """A .so from before the walk ran without Python (Stage 3a) lacks
    combat_subsys_run (it has the record protocol instead), and one from
    before the articulation step went native (Stage 3c Task 12) lacks its
    state bindings: configure() names the stale build instead of the first
    stage failing."""
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _Without(_h, name))
    assert name in nc.missing_bindings()
    with pytest.raises(RuntimeError, match="stale build.*" + name):
        nc.configure({})
    assert not nc._enabled


_K1_BINDINGS = ("combat_k1_begin_dumb", "combat_k1_begin_fire",
                "combat_k1_result", "combat_k1_can_fire",
                "combat_k1_walk_manual_offset")


@pytest.mark.parametrize("name", _K1_BINDINGS)
def test_each_k1_binding_is_required(monkeypatch, name):
    """Final review I1: a .so from before fire control went native only
    lacks the SDK-route and walk-offset bindings; configure() names it
    instead of the first shot failing."""
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _Without(_h, name))
    assert name in nc.missing_bindings()
    with pytest.raises(RuntimeError, match="stale build.*" + name):
        nc.configure({})
    assert not nc._enabled


class _Kinds:
    """The bindings module whose kernel reports `kinds`."""

    def __init__(self, real, kinds):
        self._real = real
        self._kinds = kinds

    def __getattr__(self, name):
        if name == "combat_k1_kinds":
            return lambda: dict(self._kinds)
        return getattr(self._real, name)


def test_k1_record_shape_is_checked(monkeypatch):
    """Final review I1: a kernel with record kinds besides DONE (a build
    from before the Python copy was deleted: RUN_PYTHON, ASK, ...) fails
    the self-check, naming the kinds."""
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _Kinds(_h, {"DONE": 0, "RUN_PYTHON": 1}))
    with pytest.raises(RuntimeError, match="self-check.*RUN_PYTHON"):
        nc.configure({})
    assert not nc._enabled
    nc._unconfigure()
    monkeypatch.setattr(nc, "_h", _Kinds(_h, {"DONE": 0}))
    nc.configure({})
    assert nc._enabled


def test_failed_self_check_raises(monkeypatch):
    nc._unconfigure()
    real = math.dist
    monkeypatch.setattr(math, "dist",
                        lambda a, b: math.nextafter(real(a, b), math.inf))
    with pytest.raises(RuntimeError, match="self-check.*dist3"):
        nc.configure({})
    assert not nc._enabled
    assert not nc.audit_enabled()
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        nc.k0_weapons([], DT)           # no entry makes it live (7a)
    with pytest.raises(RuntimeError, match="self-check.*dist3"):
        nc.configure({"DAUNTLESS_NATIVE_AUDIT": "1"})
    assert not nc.audit_enabled()


def test_conftest_reset_keeps_the_mirror_live(monkeypatch):
    """At a test's start (the autouse reset just ran) the mirror is live and
    fire control native."""
    from tests.conftest import _reset_leakable_engine_globals
    monkeypatch.delenv("DAUNTLESS_NATIVE_AUDIT", raising=False)
    _reset_leakable_engine_globals()
    assert nc._enabled
    nc._require_live()
    assert not nc.audit_enabled()


def test_lock_latch_has_one_owner():
    """A pair's broken-lock latch is the native one (one latch exists since
    T20 slice 20k-c: sensor_detection._latched / _set_latched ARE its C
    entries), so a lock _set_latched breaks is the one K1 reads, and the
    other way round."""
    from tests.unit import test_native_can_detect as ncd
    from engine.appc import sensor_detection as sd
    ncd._fresh(ncd.ON)
    s = ncd._set()
    a, b = ncd._ship(s, "A", 0.0), ncd._bare(s, "B", 10.0)
    sd._set_latched(a, b, True)
    assert _h.sensor_kernel_latched(nc.slot(a), nc.slot(b)) is True
    _h.sensor_kernel_set_latched(nc.slot(a), nc.slot(b), False)
    assert sd._latched(a, b) is False


def test_tractors_are_native(monkeypatch):
    """A tractor is fire control (k1_tractor_start, tractor_force_step): the
    Galaxy's StartFiring engages natively, the pump sustains the beam and
    the native force pulls the Vor'cha in."""
    from engine.appc import tractor
    from engine.appc import weapon_subsystems as ws
    from tests.helpers.k0_fight import World
    w = World(monkeypatch, False, "tractor_zero")
    try:
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        v.SetTranslateXYZ(0.0, 30.0, 0.0)
        g.GetTractorBeamSystem().TurnOn()
        nc.configure({})
        tractors = g.GetTractorBeamSystem()
        tractors.SetMode(ws.TractorBeamSystem.TBS_PULL)
        tractors.StartFiring(v)
        assert tractors.IsEngaged() and tractors.IsFiring()
        before = v.GetWorldLocation().y
        for _ in range(5):
            w.tick()
            tractor.advance_tractors(w.order, DT)
        assert tractors.IsFiring()
        assert v.GetWorldLocation().y < before      # pulled toward the Galaxy
        logged = nc.counts()["k1_logged"]
        assert logged["tractor_start"] == 1, logged
        assert logged["tractor_walk"] == 5, logged
    finally:
        w.close()
