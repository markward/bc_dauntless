"""Articulation's inputs reach the native mirror by value (native App layer
Stage 3c, Task 11; spec docs/superpowers/specs/
2026-11-14-native-app-stage3c-motion-design.md §6.2).

Groundwork for the native articulation step (Task 12): everything
`articulation.tick_ship` / `state_for` read is pushed to C++ at the edge
where it changes, never polled per tick (the Python `tick_ship` is gone since
Stage 3e Task 11; the native step reads these pushes); these
tests pin only the pushes:

* the per-leaf RIG (read back through `art_rig_pushed`): part names in rig order, anchor,
  transition seconds, the four state poses precomputed (unset = identity)
  and the full-swing spreads, pushed by every writer of the snapshot store
  AND by every pose-shaping setter of a template the store holds (a setter
  on a snapshotted template changes live behaviour today: like for like);
* the NPC rule's has-target bit (`_target` truthiness) and the player rule's
  alert level, on the ship's row, by every writer;
* the player handle (the `player_handle` global), on SetPlayer, on a game switch and
  when the player's row (re)registers;
* the dev override (the `art_dev_override` global);
* the ship's hardpoint LEAF, resolved at the edge where its script becomes
  known (SetScript), so a ship has it before its first subsystem stage;
* the severed (detached) part names.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import importlib
import sys

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_dump"),
    reason="native combat bindings not built")

from engine.appc import articulated_part, articulation  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc import part_pose  # noqa: E402
from tests.helpers.rowless import forget_row  # noqa: E402
from tests.helpers import art_members
from tests.helpers import beam_vectors as bv  # noqa: E402

LEAF = "birdofprey"
STATES = ("cruise", "yellow", "red", "warp")


def _ship(name, hardpoint, script, at=(0.0, 0.0, 0.0)):
    """loadspacehelper.CreateShip's order (SDK-forced): SetScript, then the
    hardpoint reload (which snapshots the rig), then SetupProperties."""
    ship = App.ShipClass_Create(name)
    ship.SetScript(script)
    mod_name = "ships.Hardpoints." + hardpoint
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()
    ship.SetTranslateXYZ(*at)
    return ship


@pytest.fixture
def scene():
    """A Bird of Prey (rigged) and a Galaxy (no rig) in one set."""
    assert nc._h.combat_live()
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, "art_inputs")
    bop = _ship("BoP1", "birdofprey", "ships.BirdOfPrey")
    galaxy = _ship("Galaxy1", "galaxy", "ships.Galaxy", at=(0.0, 300.0, 0.0))
    for ship in (bop, galaxy):
        pset.AddObjectToSet(ship, ship.GetName())
    try:
        yield bop, galaxy
    finally:
        App.g_kSetManager.DeleteSet("art_inputs")
        App.g_kModelPropertyManager.ClearLocalTemplates()


def _row(ship):
    return _h.combat_dump(handle_of(ship))


def _globals():
    return _h.combat_dump_globals()


def _hx(values):
    return tuple(float(v).hex() for v in values)


def _expected_part(part):
    """What the rig push must carry for `part`, read from the template the
    way tick_ship read it, in float.hex: the frozen Python (C runtime phase
    2 Task 16: the push is C's, tests/helpers/oracle_articulation.py the
    deleted bodies). Called only at record time (_hold_rig)."""
    from tests.helpers import oracle_articulation as oracle
    poses = {}
    for state in STATES:
        R, t = oracle.pose_for(part, state)
        poses[state] = (_hx(R[i][j] for i in range(3) for j in range(3)),
                        _hx(t))
    anchor = part.anchor
    return (part.GetName(),
            None if anchor is None else _hx(anchor),
            float(part.transition_seconds).hex(),
            poses,
            _hx(oracle._swing_spreads(part)))


def _hold_rig(parts):
    """The rig C++ holds for LEAF must be what the frozen Python read from
    `parts`' templates: its answer recorded (tests/fixtures/
    articulation_vectors.json.gz, hygiene slice 2.9), one case per call."""
    bv.answers("articulation", bv.case_name(), [_pushed(LEAF)],
               [[_expected_part(p) for p in parts]]
               if bv.recording("articulation") else None)


def _pushed(leaf):
    """The rig C++ holds for `leaf`, in the same float.hex shape, or None."""
    rig = _h.art_rig_pushed(leaf)
    if rig is None:
        return None
    out = []
    for name, anchor, seconds, poses, spreads in rig:
        out.append((name,
                    None if anchor is None else _hx(anchor),
                    float(seconds).hex(),
                    {s: (_hx(r), _hx(t)) for s, (r, t) in poses.items()},
                    _hx(spreads)))
    return out


# ── The rig, by value ────────────────────────────────────────────────────────

def test_the_bop_rig_reaches_cpp_equal_to_its_templates(scene):
    bop, _galaxy = scene
    parts = articulation.parts_for_ship(bop)
    assert [p.GetName() for p in parts] == ["left wing", "left wing01"]
    _hold_rig(parts)
    # Unset red is the NIF pose: identity, pushed as such.
    red = _pushed(LEAF)[0][3]["red"]
    assert red == (_hx((1, 0, 0, 0, 1, 0, 0, 0, 1)), _hx((0, 0, 0)))


def test_a_template_setter_after_the_snapshot_repushes_the_rig(scene):
    bop, _galaxy = scene
    wing = articulation.parts_for_ship(bop)[0]
    wing.SetTransitionSeconds(5.0)
    assert _pushed(LEAF)[0][2] == (5.0).hex()
    wing.SetStatePose("red", 0.25, 0.0, 0.0, 10.0, 0.0, 0.0)
    wing.SetAnchor(1.0, 2.0, 3.0)
    parts = articulation.parts_for_ship(bop)
    _hold_rig(parts)
    # A legacy hinge setter shapes the pose too.
    wing.SetStateAngle("yellow", 30.0)
    _hold_rig(parts)


def test_every_writer_of_the_snapshot_store_pushes():
    """snapshot_for_leaf / restore / reset, and a direct write (the test
    fixture's seed) all reach C++: the store pushes on write."""
    snap = articulated_part.snapshot()
    articulated_part.reset()
    assert _h.art_rig_pushed(LEAF) is None
    articulated_part.restore(snap)
    _hold_rig(snap[LEAF])
    art_members.drop_rig(LEAF)
    assert _h.art_rig_pushed(LEAF) is None
    art_members.set_rig(LEAF, snap[LEAF])
    _hold_rig(snap[LEAF])


@pytest.mark.parametrize("leaf", [LEAF, "no_such_leaf"],
                         ids=["replace", "new"])
def test_a_write_the_push_refuses_leaves_the_store_unchanged(leaf):
    """A value whose rig cannot be read (not a part: TypeError from the
    store, C runtime phase 2 Task 16) is refused: the write raises and the
    store keeps what it held, so the store and the native rig still agree and the next
    configure's push_all_rigs does not raise on it. (Kept, it failed every
    later test's reset: the full gate's cascade, test_qb_stats' sentinel.)"""
    before = articulated_part.snapshot()
    rig_before = _h.art_rig_pushed(leaf)
    with pytest.raises(TypeError):
        art_members.set_rig(leaf, (object(),))
    assert articulated_part.snapshot() == before
    assert _h.art_rig_pushed(leaf) == rig_before
    nc.reset()
    _h.combat_clear()
    nc.configure({})
    assert _h.art_rig_pushed(leaf) == rig_before


def test_rigs_are_pushed_when_the_mirror_goes_live():
    nc.reset()
    _h.combat_clear()
    assert _h.art_rig_pushed(LEAF) is None
    nc.configure({})
    _hold_rig(articulated_part.parts_for_leaf(LEAF))


# ── State inputs on the row ──────────────────────────────────────────────────

def test_set_target_flips_the_has_target_bit(scene):
    bop, galaxy = scene
    assert _row(bop)["has_target"] == 0
    bop.SetTarget(galaxy)
    assert _row(bop)["has_target"] == 1
    bop.SetTarget(None)
    assert _row(bop)["has_target"] == 0
    bop.SetTarget("Galaxy1")            # by name, through the set
    assert _row(bop)["has_target"] == 1
    bop.SetTarget("NoSuchShip")
    assert _row(bop)["has_target"] == 0
    # A row registered after the write carries it.
    bop.SetTarget(galaxy)
    forget_row(bop)
    nc.register(bop, "Object")
    assert _row(bop)["has_target"] == 1


def test_every_set_target_writes_has_target(scene):
    """Since Stage 7c Task 2 (spec 2026-11-18-native-app-stage7c §6)
    `_target` is an OwnedTargetRef: SetTarget makes ONE write of the
    resolved target, which writes `ship_target` and `has_target` together
    every time (TruthField's push-only-on-a-truth-change is gone; C-605
    measured 0.02 writes/tick): the bit follows every call, the same
    target's, one by name and another included."""
    bop, galaxy = scene
    bop.SetTarget(galaxy)
    assert _row(bop)["has_target"] == 1
    # (The sentinel this test poked into the row between calls went with the
    # generic row writer, T20 slice 20-G5b: no writer left sets has_target
    # apart from ship_target -- SetTarget and the raw ship_members write
    # both write the two in one statement -- so the row can no longer
    # disagree with its target for a call to repair.)
    for again in (galaxy, "Galaxy1", bop):  # the same, by name, another
        bop.SetTarget(again)
        assert _row(bop)["has_target"] == 1, again
    for none in (None, "NoSuchShip"):       # resolves to None
        bop.SetTarget(none)
        assert _row(bop)["has_target"] == 0, none
    bop.SetTarget(galaxy)
    assert _row(bop)["has_target"] == 1


def test_set_alert_level_pushes(scene):
    bop, _galaxy = scene
    assert _row(bop)["alert_level"] == App.ShipClass.RED_ALERT
    bop.SetAlertLevel(App.ShipClass.GREEN_ALERT)
    assert _row(bop)["alert_level"] == App.ShipClass.GREEN_ALERT
    bop.SetAlertLevel(App.ShipClass.YELLOW_ALERT)
    assert _row(bop)["alert_level"] == App.ShipClass.YELLOW_ALERT
    # The alert constants state_for compares against are pushed too.
    g = _globals()
    assert g["RED_ALERT"] == App.ShipClass.RED_ALERT
    assert g["YELLOW_ALERT"] == App.ShipClass.YELLOW_ALERT


def test_set_player_pushes_the_handle(scene):
    from engine.core.game import Game, _set_current_game
    bop, galaxy = scene
    assert _globals()["player_handle"] == -1
    game = Game()
    _set_current_game(game)
    game.SetPlayer(bop)
    assert _globals()["player_handle"] == handle_of(bop)
    game.SetPlayer(None)
    assert _globals()["player_handle"] == -1
    # A game that is not the current one does not move it ...
    other = Game()
    other.SetPlayer(galaxy)
    assert _globals()["player_handle"] == -1
    # ... until it becomes the current one (a mission swap).
    _set_current_game(other)
    assert _globals()["player_handle"] == handle_of(galaxy)
    # The player's row dropped (row-less: -1), then re-registered under a
    # new handle.
    forget_row(galaxy)
    assert _globals()["player_handle"] == -1
    nc.register(galaxy, "Object")
    assert _globals()["player_handle"] == handle_of(galaxy)
    _set_current_game(None)
    assert _globals()["player_handle"] == -1


def test_the_dev_override_is_a_pushed_global():
    assert _globals()["art_dev_override"] == -1
    for code, state in enumerate(STATES):
        articulation.set_dev_override(state)
        assert _globals()["art_dev_override"] == code
    articulation.set_dev_override(None)
    assert _globals()["art_dev_override"] == -1
    articulation.set_dev_override("warp")
    articulation.reset()
    assert _globals()["art_dev_override"] == -1


# ── The leaf, at the edge where the script becomes known ────────────────────

def test_a_bops_leaf_is_resolved_before_its_first_subsystem_stage(
        scene, monkeypatch):
    from engine.appc import native_subsystems
    bop, galaxy = scene
    assert art_members.leaf(bop) == LEAF
    assert _row(bop)["art_leaf"] == LEAF
    assert _row(galaxy)["art_leaf"] == "galaxy"
    seen = []
    real = native_subsystems._step_set

    def spy(handles, dt, **kw):
        if handle_of(bop) in handles:
            seen.append(_row(bop)["art_leaf"])
        return real(handles, dt, **kw)

    monkeypatch.setattr(native_subsystems, "_step_set", spy)
    native_subsystems.step_all(1.0 / 60.0)
    assert seen == [LEAF]


def test_a_scriptless_ship_never_caches_an_empty_leaf():
    """MAP R5: resolving a ship whose script is not set would cache "" for
    good. A ship with no script keeps no leaf; SetScript("") resolves
    nothing; the real script, set later, still resolves."""
    ship = App.ShipClass_Create("Scriptless")
    assert art_members.leaf(ship) is None
    assert _row(ship)["art_leaf"] is None
    ship.SetScript("")
    assert art_members.leaf(ship) is None
    ship.SetScript("ships.BirdOfPrey")
    assert art_members.leaf(ship) == LEAF
    assert _row(ship)["art_leaf"] == LEAF


def test_a_leaf_written_directly_is_pushed():
    ship = App.ShipClass_Create("Direct")
    art_members.set_leaf(ship, "galaxy")
    assert _row(ship)["art_leaf"] == "galaxy"
    art_members.set_leaf(ship, "")
    assert _row(ship)["art_leaf"] == ""
    forget_row(ship)
    nc.register(ship, "Object")
    assert _row(ship)["art_leaf"] == ""


# ── Detached parts ───────────────────────────────────────────────────────────

def test_severed_parts_are_pushed(scene):
    from engine.appc import part_severance
    bop, _galaxy = scene
    assert _row(bop)["art_detached"] == []
    assert part_severance.sever(bop, None, "left wing") == "left wing"
    assert _row(bop)["art_detached"] == ["left wing"]
    # The sever's queued entry is skipped as gone: not what this pins.
    forget_row(bop, pending_ok=True)
    nc.register(bop, "Object")
    assert _row(bop)["art_detached"] == ["left wing"]
    part_severance.reset_ship(bop)
    assert _row(bop)["art_detached"] == []


def test_every_push_lands_together_and_a_dropped_row_unsets_the_player(
        scene):
    """Every input pushed above, made together, lands in the record and
    the globals; the player's row dropped (row-less), the player global
    reads -1 and the dev override stays. (Its oracle was the deleted
    mirror audit, T20 slice 20-A; ruling T20-1 D6: the record read
    instead.)"""
    from engine.core.game import Game, _set_current_game
    bop, galaxy = scene
    bop.SetTarget(galaxy)
    bop.SetAlertLevel(App.ShipClass.YELLOW_ALERT)
    game = Game()
    _set_current_game(game)
    game.SetPlayer(bop)
    articulation.set_dev_override("cruise")
    row = _row(bop)
    assert row["has_target"] == 1
    assert row["alert_level"] == App.ShipClass.YELLOW_ALERT
    assert _globals()["player_handle"] == handle_of(bop)
    assert _globals()["art_dev_override"] == STATES.index("cruise")
    forget_row(bop)
    assert _globals()["player_handle"] == -1
    assert _globals()["art_dev_override"] == STATES.index("cruise")
    assert _row(galaxy)["has_target"] == 0
