"""The damage-system queues on a POSED ship whose part slot is stale (native
App layer Stage 9+10, C3 review I-1; spec
docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §6.2 C3).

`cb::subsystem_world_position` cannot answer a mount on a ship with posed
parts while the mount's part slot is stamped behind the part generation: it
throws PartStale ("part_stale"). Every earlier native caller then lets
Python answer; the queues' `mount()` does the same, calling
`engine.appc.subsystems.subsystem_world_position(sub, ship)` by name -- the
function the deleted Python bodies called, which always answered. So the
breach's detonation, a growing wound's records and an internal blast lay
exactly the records they lay with the slot current (where the native mount
IS the Python's, tests/unit/test_native_part_pose_geometry.py), at the
Python's mount.

The ship: a Bird of Prey (rigged: both wings) swung for cruise, its warp
core and the blasting subsystem moved onto a wing (SetPhysicalParent), so
the pose moves both mounts (not vacuous); a real headless Galaxy instance
carries the records (tests/helpers/damage_queue_rig.py)."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
from tests.helpers import swallow_observer
import importlib
import sys

import pytest

import App
import _dauntless_host as _h
from engine.appc import articulation, internal_blast, part_severance
from engine.appc import physical_parents, warp_core_breach
from engine.appc import native_combat as nc
from engine.appc import subsystems as ss
from engine.appc.math import TGPoint3
from tests.helpers.damage_queue_rig import rig as _rig
from tests.helpers import mount_answers as ma

LEAF = "birdofprey"
WING = "left wing"

# The deleted Python mount's answers, recorded (hygiene slice 2.9): each
# `ma.*` question is the next answer of this test's case of
# tests/fixtures/subsystem_mount_vectors.json.gz
# (tests/helpers/mount_answers.py).
_mount_answers = pytest.fixture(autouse=True)(ma.answers)


@pytest.fixture
def rig(monkeypatch):
    with _rig(monkeypatch) as r:
        yield r


def _bop(rig):
    ship = App.ShipClass_Create("BoP1")
    ship.SetScript("ships.BirdOfPrey")
    mod_name = "ships.Hardpoints.birdofprey"
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetTranslateXYZ(3.0, -2.0, 1.0)
    App.g_kSetManager._sets["Q"].AddObjectToSet(ship, "BoP1")
    assert articulation.leaf_for(ship) == LEAF
    return ship


@pytest.fixture
def bop(rig):
    ship = _bop(rig)
    try:
        yield ship
    finally:
        part_severance.reset_ship(ship)
        physical_parents.clear_preview(LEAF)
        App.g_kModelPropertyManager.ClearLocalTemplates()


def _hx(p):
    if isinstance(p, TGPoint3):
        return (p.x.hex(), p.y.hex(), p.z.hex())
    return tuple(float(c).hex() for c in p)


def _on_wing(sub):
    prop = physical_parents.property_of(sub)
    assert prop is not None
    prop.SetPhysicalParent(WING)


def _stale(ship, sub):
    """Pose the wings (cruise), resolve, then bump the generation: the
    mount's slot is stale, and the native mount refuses it."""
    articulation.force_pose(ship, "cruise")
    assert _h.part_posed_flag(ship) == 1
    nc.resolve_stale_part_slots([ship])
    nc.bump_part_gen()
    with pytest.raises(ValueError, match="part_stale"):
        _h.combat_test_mount_position(handle_of(sub),
                                      handle_of(ship))


def _current(ship):
    nc.resolve_stale_part_slots([ship])


def _unposed(sub, ship):
    p = sub.GetPosition()
    o = TGPoint3(p.x, p.y, p.z)
    o.MultMatrixLeft(ship.GetWorldRotation())
    pos = ship.GetWorldLocation()
    return TGPoint3(pos.x + o.x, pos.y + o.y, pos.z + o.z)


def _python_mount(sub, ship):
    want = ma.world(sub, ship)
    assert _hx(want) != _hx(_unposed(sub, ship))     # the pose moves it
    return want


def _records(rig):
    return [(n, a) for n, a in rig.calls
            if n in ("hull_damage_add", "shockwave", "ray_trace_mesh",
                     "world_to_body", "breach_burst")]


# ── The breach: detonate, then the growing wound ───────────────────────────

def _breach_run(rig, ship, stale_ticks):
    """arm + advance(0): the detonation and record 1; two more half-second
    ticks: records 2 and 3 (the wound's growth). The slot is stale for the
    ticks in `stale_ticks`, current for the others."""
    core = ship.GetPowerSubsystem()
    rig.calls.clear()
    del rig.wear[:]
    warp_core_breach.reset()
    ticks = []
    for i, dt in enumerate((0.0, 0.5, 0.5)):
        if i in stale_ticks:
            _stale(ship, core)
        else:
            _current(ship)
        if i == 0:
            warp_core_breach.arm(ship)
        warp_core_breach.advance(dt, rig.instances)
        ticks.append(_records(rig))
        rig.calls.clear()
    return ticks, list(rig.wear), warp_core_breach.breached()


@pytest.fixture
def swallowed(monkeypatch):
    out = []
    from engine import dev_mode
    swallow_observer.intercept(monkeypatch,
                               lambda ctx, e: out.append((ctx, e)))
    return out


def _breach_at_python_mount(rig, bop, swallowed, stale_ticks):
    core = bop.GetPowerSubsystem()
    assert core is not None
    _on_wing(core)
    rig.realise(bop)
    articulation.force_pose(bop, "cruise")
    _current(bop)
    want = _python_mount(core, bop)

    current = _breach_run(rig, bop, ())
    stale = _breach_run(rig, bop, stale_ticks)

    assert swallowed == []
    assert stale == current
    ticks, wear, breached = stale
    assert breached == [bop] and len(wear) == 1
    (shock,) = [a for n, a in ticks[0] if n == "shockwave"]
    assert _hx(shock[0]) == _hx(want)
    # One record a tick: the detonation's, then the wound's two, each at
    # the Python's mount (set "Q" has no view offset).
    assert [sum(n == "hull_damage_add" for n, _a in t) for t in ticks] == [
        1, 1, 1]
    for t in ticks:
        (rec,) = [a for n, a in t if n == "hull_damage_add"]
        assert _hx(rec[1]) == _hx(want)


def test_a_stale_core_slot_detonates_at_the_python_mount(
        rig, bop, swallowed):
    """I-1 call site 1: the mount in `detonate` (outside any swallow: the
    error left advance and the detonation was lost)."""
    _breach_at_python_mount(rig, bop, swallowed, stale_ticks=(0,))


def test_a_stale_core_slot_grows_the_wound_at_the_python_mount(
        rig, bop, swallowed):
    """I-1 call site 2: the mount in a growing wound's `_emit_due` (the
    wound was dropped and logged)."""
    _breach_at_python_mount(rig, bop, swallowed, stale_ticks=(1, 2))


# ── The internal blast ─────────────────────────────────────────────────────

def _blast_run(rig, ship, sub, stale):
    rig.calls.clear()
    internal_blast.reset()
    if stale:
        _stale(ship, sub)
    else:
        _current(ship)
    _h.dq_ib_queue(ship, sub, 1.5)
    internal_blast.advance(0.0, rig.instances)
    out = _records(rig)
    rig.calls.clear()
    return out, list(rig.wear), internal_blast.entries()


def test_a_stale_subsystem_slot_blows_out_at_the_python_mount(
        rig, bop, swallowed):
    """I-1 call site 3: the mount in `_blast` (the blow-out was dropped and
    logged)."""
    sub = bop.GetSensorSubsystem()
    assert sub is not None
    _on_wing(sub)
    rig.realise(bop)
    articulation.force_pose(bop, "cruise")
    _current(bop)
    want = _python_mount(sub, bop)

    current = _blast_run(rig, bop, sub, stale=False)
    del rig.wear[:]
    stale = _blast_run(rig, bop, sub, stale=True)

    assert swallowed == []
    assert stale == current
    records, wear, left = stale
    assert left == [] and len(wear) == 1
    # Every exit ray leaves from the Python's mount: origin = centre +
    # d * span, direction -d, max_dist span (set "Q": no view offset).
    traces = [a for n, a in records if n == "ray_trace_mesh"]
    assert len(traces) == 26
    c = (want.x, want.y, want.z)
    for _iid, origin, direction, span, _rest, *_hit in traces:
        assert _hx(origin) == _hx(tuple(
            c[i] + (-direction[i]) * span for i in range(3)))
    assert any(n == "hull_damage_add" for n, _a in records)
