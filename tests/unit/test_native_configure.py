"""native_combat.configure() and the mirror going live (spec
docs/superpowers/specs/2026-11-03-fire-control-native-only-design.md §4.1,
rulings M2, M9, M10 and R1; born as the switch's tests, whose switch native
App layer Stage 3b deleted: tests/unit/test_switch_deleted.py).

* Every kernel is native whenever the module is available and its
  self-check passed (M2, M9).
* A stale build (a missing binding) or a failed self-check raises at
  ``configure()`` instead of quietly leaving native off (M10).
* The per-test reset in tests/conftest.py leaves the mirror live (R1).
* A fire-control call before configure() makes the mirror live itself.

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
    nc.reset()
    monkeypatch.setattr(nc, "_h", _Without(_h, "combat_k1_begin_tractor"))
    assert not nc.available()
    with pytest.raises(RuntimeError,
                       match="stale build.*combat_k1_begin_tractor"):
        nc.configure({})
    assert not nc._enabled
    with pytest.raises(RuntimeError, match="stale build"):
        nc.fire_control_native()        # nor a fire-control call (M10)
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
    nc.reset()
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
    nc.reset()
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
    nc.reset()
    monkeypatch.setattr(nc, "_h", _Kinds(_h, {"DONE": 0, "RUN_PYTHON": 1}))
    with pytest.raises(RuntimeError, match="self-check.*RUN_PYTHON"):
        nc.configure({})
    assert not nc._enabled
    nc.reset()
    monkeypatch.setattr(nc, "_h", _Kinds(_h, {"DONE": 0}))
    nc.configure({})
    assert nc._enabled


def test_failed_self_check_raises(monkeypatch):
    nc.reset()
    real = math.dist
    monkeypatch.setattr(math, "dist",
                        lambda a, b: math.nextafter(real(a, b), math.inf))
    with pytest.raises(RuntimeError, match="self-check.*dist3"):
        nc.configure({})
    assert not nc._enabled
    assert not nc.audit_enabled()
    with pytest.raises(RuntimeError, match="self-check.*dist3"):
        nc.fire_control_native()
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
    assert nc.fire_control_native()
    assert not nc.audit_enabled()


def test_lock_latch_has_one_owner():
    """A registered pair's broken-lock latch is the native one (ruling R7's
    one owner), so a lock Python's _set_latched breaks is the one K1 reads,
    and the other way round; the Python dict holds nothing for it."""
    from tests.unit import test_native_can_detect as ncd
    from engine.appc import sensor_detection as sd
    ncd._fresh(ncd.ON)
    s = ncd._set()
    a, b = ncd._ship(s, "A", 0.0), ncd._bare(s, "B", 10.0)
    sd._set_latched(a, b, True)
    assert _h.combat_latched(nc.slot(a), nc.slot(b)) is True
    assert not sd._broken
    _h.combat_set_latched(nc.slot(a), nc.slot(b), False)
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
        assert nc.fire_control_native()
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


# ── Fix round 1, I1: native from before the GameLoop exists ─────────────────

def test_fire_control_before_configure_takes_the_native_path(monkeypatch):
    """The host loads the mission (whose Initialize, handlers or mod scripts
    may fire) before it builds the GameLoop that calls configure(). A
    fire-control call in that window is native: it makes the mirror live
    itself."""
    from tests.helpers.k0_fight import World
    w = World(monkeypatch, False, "before_configure")    # nc.reset() only
    try:
        assert not nc._enabled
        g, v = w.ships["Galaxy"], w.ships["Vorcha"]
        tube = g.GetTorpedoSystem().GetWeapon(0)
        assert tube.CanFire() in (0, 1)
        assert nc._enabled, "CanFire ran before the mirror was live"
        logged = nc.counts()["k1_logged"]
        assert logged["sdk_can_fire"] == 1, logged
        nc.reset()
        # StartFiring is one C body (Stage 5b Task 3): its session is seen
        # by the kernel's count, not through a patch of
        # native_combat.k1_system (B3). With the mirror off the prescan
        # falls back (counted), and the old body's session goes live.
        assert not nc._enabled
        g.GetPhaserSystem().StartFiring(v)
        assert nc.counts()["k1_records"] == 1
        assert nc.counts()["fire_fallbacks"]["prescan_disabled"] == 1
        assert nc._enabled and nc.fire_control_native()
    finally:
        w.close()


def test_torpedo_start_firing_before_configure_fires(monkeypatch):
    """Final review I2: StartFiring is itself a fire-control entry. A
    torpedo system's StartFiring(None) before configure() makes the mirror
    live and launches -- not a session over unpushed rows that loses the
    shot (k1_no_fire not_k1_system). No sensor query on the way to make the
    mirror live by a side effect (the phaser case above has can_detect)."""
    from tests.helpers.k0_fight import World
    w = World(monkeypatch, False, "before_configure_torp")
    try:
        assert not nc._enabled
        torps = w.ships["Galaxy"].GetTorpedoSystem()
        torps.StartFiring(None)
        assert nc._enabled, "StartFiring ran before the mirror was live"
        counts = nc.counts()
        assert not any(counts["k1_no_fire"].values()), counts["k1_no_fire"]
        logged = counts["k1_logged"]
        assert logged["dumb_launch"] + logged["tube_launch"] > 0, logged
    finally:
        w.close()


def test_fire_control_before_configure_raises_without_the_module(
        monkeypatch):
    """The same window with a stale build: the first fire-control call
    raises, naming the binding, instead of quietly running Python."""
    from tests.helpers.k0_fight import World
    w = World(monkeypatch, False, "before_configure_stale")
    try:
        tube = w.ships["Galaxy"].GetTorpedoSystem().GetWeapon(0)
        monkeypatch.setattr(nc, "_h", _Without(_h, "combat_k1_begin_tractor"))
        with pytest.raises(RuntimeError,
                           match="stale build.*combat_k1_begin_tractor"):
            tube.CanFire()
        with pytest.raises(RuntimeError, match="stale build"):
            nc.fire_control_native()
    finally:
        monkeypatch.setattr(nc, "_h", _h)
        w.close()
