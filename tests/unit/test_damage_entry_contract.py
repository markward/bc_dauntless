"""The damage kinds' frozen entry contract (native damage fix round after
the Task 1-2 review, ruling I4).

Task 3 reproduced this Python reference natively (its entries are now held
to tests/fixtures/apply_hit_vectors.json.gz kind by kind, in order), so the
entries must encode natively:

* every operand is an object reference (a mirror handle natively), a
  double, an int code or a bool -- with the same Python types once
  delivered, so the comparison is exact without a normalisation layer;
* each kind has ONE layout (tests/helpers/effect_operands.py OPERANDS,
  the C++ effect_kind_operands), and the code operands are named constants
  shared with C++ (combat_effect_codes);
* HIT_PRESENT carries no instances dict (delivery looks the map up), an int
  weapon code and points spelled as xyz, with a flag for the hit point
  standing in for the shield point (DM H14);
* ONE gone-object rule: an entry whose subject (its ship, a subsystem's
  ship) is gone at delivery is skipped.
"""
from tests.helpers import sub_members as _sm
from _dauntless_host import handle_of, native_set_handle  # noqa: E402 (the native base's handle)
import App
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_effect_post_typed"),
    reason="combat effect queue bindings not built")

from engine.appc import effect_queue as eq  # noqa: E402
from engine.appc import hit_feedback  # noqa: E402
from engine.appc import ship_death, subsystem_cascade  # noqa: E402
from engine.appc.combat import apply_hit  # noqa: E402
from engine.appc.events import WeaponHitEvent  # noqa: E402
from engine.appc.math import TGPoint3  # noqa: E402
from engine.appc.ships import ShipClass, ShipClass_Create  # noqa: E402
from engine.appc.subsystems import (HullSubsystem, RepairSubsystem,  # noqa: E402
                                    SensorSubsystem, ShieldSubsystem)
from engine.appc.float_range_watcher import FloatRangeWatcher  # noqa: E402
from tests.helpers import obj_members  # noqa: E402
from tests.helpers import event_posts  # noqa: E402
from tests.helpers import contract_vectors as cv  # noqa: E402
from tests.helpers import fight_vectors as fv  # noqa: E402
from tests.helpers.effect_operands import OPERANDS

_PY_TYPES = {"D": float, "I": int, "B": bool}

# The named code operands shared with C++ (combat_effect_queue.h's enums,
# _dauntless_host.combat_effect_codes()), each an effect_queue constant.
CODE_NAMES = (
    "WATCH_CONDITION", "WATCH_COMBINED",
    "SUBSYS_DESTROYED", "SUBSYS_DISABLED", "SUBSYS_OPERATIONAL",
    "TRANSITION_NONE", "TRANSITION_DISABLED", "TRANSITION_DESTROYED",
    "HIT_WEAPON_NONE", "HIT_WEAPON_PHASER", "HIT_WEAPON_TORPEDO",
    "HIT_WEAPON_TRACTOR", "HIT_WEAPON_COLLISION",
    "WEAPON_HIT_NON_WEAPON", "WEAPON_HIT_PHASER", "WEAPON_HIT_TORPEDO",
    "WEAPON_HIT_TRACTOR_BEAM")
# HIT_PRESENT's operands, in order (tests/helpers/effect_operands.py
# hit_present_operands; the native body's decode, hit_present.h): points
# spelled as xyz behind a presence flag. test_damage_effect_queue.py reads it from here too.
HIT_PRESENT_FIELDS = (
    "ship", "source", "has_instances",
    "point_x", "point_y", "point_z",
    "has_normal", "normal_x", "normal_y", "normal_z",
    "damage", "subsystem",
    "absorbed_shields", "absorbed_subsystem", "absorbed_hull",
    "sub_transition", "weapon_type", "radius",
    "persist_decal", "allow_structural_wear",
    "has_shield_point", "shield_point_is_point",
    "shield_point_x", "shield_point_y", "shield_point_z",
    "has_tangent", "tangent_x", "tangent_y", "tangent_z",
    "has_decal_radius", "decal_radius", "decal_dent", "single_impact",
    "has_shield_radius", "shield_radius")
# WEAPON_HIT's operands, in order: the WeaponHitEvent combat.apply_hit
# posts (tests/helpers/effect_operands.py weapon_hit_operands).
WEAPON_HIT_FIELDS = (
    "ship", "source", "damage", "hit_x", "hit_y", "hit_z",
    "has_normal", "normal_x", "normal_y", "normal_z", "radius",
    "subsystem", "weapon_type", "is_hull_hit")


@pytest.fixture(autouse=True)
def _clean():
    eq.reset()
    subsystem_cascade.reset()
    yield
    eq.reset()
    subsystem_cascade.reset()
    ship_death.reset()


@pytest.fixture
def scratch_set():
    name = "DamageContractTest"
    pset = App.SetClass_Create()
    App.g_kSetManager.AddSet(pset, name)
    yield pset
    App.g_kSetManager.DeleteSet(name)


@pytest.fixture
def presented(monkeypatch):
    """Every HIT_PRESENT's inputs as its native body decoded them (Stage 9+10
    Task D5; the presentation observer: the deleted hit_feedback.present's
    keywords, points as TGPoint3s, the shield point the hit point itself
    when the entry aliased it, ship_instances whether a map was given), in
    order. Its audio callout is stubbed (the deleted recorder stood in for
    the whole body)."""
    from tests.helpers.hit_present_spy import observe
    monkeypatch.setattr(hit_feedback, "_play_audio", lambda *a, **k: None)
    return observe(monkeypatch).hits


@pytest.fixture
def weapon_hits(monkeypatch):
    """Every ET_WEAPON_HIT the WEAPON_HIT delivery posts (its native body
    since C runtime phase 2 Task 12, the deleted combat.post_weapon_hit's
    keywords read back off the event), in order; not broadcast on."""
    log = []

    def add(evt):
        if evt.GetEventType() != App.ET_WEAPON_HIT:
            return
        log.append(dict(
            ship=evt.GetTarget(), source=evt.GetSource(),
            damage=evt.GetDamage(), hit_point=evt.GetHitPoint(),
            normal=evt.GetNormal(), radius=evt.GetRadius(),
            subsystem=evt.GetSubsystem(), weapon_type=evt.GetWeaponType(),
            is_hull_hit=evt.IsHullHit()))
    event_posts.intercept(monkeypatch, add)
    return log


def _ship(name="Keldon"):
    """A critical hull disabled below 50%, a sensor at the hit point
    (0, 10, 0), a repair bay, shields down."""
    ship = ShipClass_Create(name)
    hull = HullSubsystem("Hull")
    hull.SetMaxCondition(1000.0)
    hull.SetCritical(1)
    hull.SetDisabledPercentage(0.5)
    ship.SetHull(hull)
    sensor = SensorSubsystem("Sensor Array")
    sensor.SetMaxCondition(100.0)
    sensor.SetRadius(1.0)
    _sm.put(sensor, _position=TGPoint3(0.0, 10.0, 0.0))
    ship.SetSensorSubsystem(sensor)
    ship.SetRepairSubsystem(RepairSubsystem("Engineering"))
    ss = ShieldSubsystem("Shield Generator")
    ss.SetMaxCondition(100.0)
    for f in range(ShieldSubsystem.NUM_SHIELDS):
        ss.SetMaxShields(f, 1000.0)
        ss.SetCurrentShields(f, 0.0)
    ship.SetShieldSubsystem(ss)
    obj_members.put(ship, _radius=20.0)
    ship.SetAlertLevel(ShipClass.YELLOW_ALERT)
    return ship


def _taken():
    return [(k, ops) for k, _native, ops in _h.combat_effect_take()]


def _check(watcher):
    evt = App.TGFloatEvent_Create()
    evt.SetEventType(App.ET_AI_SYSTEM_STATUS_WATCHER)
    watcher.AddRangeCheck(0.5, FloatRangeWatcher.FRW_BOTH, evt)


def _assert_fits(kind, ops):
    layout = OPERANDS[kind]
    assert len(ops) == len(layout), (eq.KIND_NAMES[kind], ops)
    for i, (letter, v) in enumerate(zip(layout, ops)):
        want = _PY_TYPES.get(letter)
        where = (eq.KIND_NAMES[kind], i, letter, v)
        if want is None:            # R / H: an object or None
            assert type(v) not in (float, int, bool, str, tuple, dict), where
        else:
            assert type(v) is want, where


def _labelled(ship, kind, ops):
    """An entry with its objects by label (the ship, its sensor, None) and
    every other operand as itself: what a recorded entry holds."""
    sensor = ship.GetSensorSubsystem()

    def label(v):
        if v is None or type(v) in (float, int, bool):
            return v
        if v is ship:
            return {"obj": "ship"}
        if v is sensor:
            return {"obj": "sensor"}
        raise AssertionError("an entry operand with no label: %r" % (v,))
    return [eq.KIND_NAMES[kind], [label(v) for v in ops]]


def _as_delivered(kind, ops):
    """A native entry's operands as delivery reads them: a reference or a
    held object with no object (-1) is None (_as_native's inverse)."""
    return [None if letter in "RH" and type(v) is int and v == -1 else v
            for letter, v in zip(OPERANDS[kind], ops)]


def _unlabelled(ship, entries):
    """Recorded entries back as (kind, operands), labels to objects."""
    objs = {"ship": ship, "sensor": ship.GetSensorSubsystem()}
    by_name = {v: k for k, v in enumerate(eq.KIND_NAMES)}
    out = []
    for name, ops in entries:
        vals = []
        for v in ops:
            if isinstance(v, dict):
                vals.append(objs[v["obj"]])
            elif isinstance(v, list):
                vals.append(float.fromhex(v[1]))
            else:
                vals.append(v)
        out.append((by_name[name], vals))
    return out


# ── One layout, one set of codes, in both languages ──────────────────────────

def test_the_layouts_are_the_native_ones():
    native = _h.combat_effect_operands()
    assert native == {eq.KIND_NAMES[k]: layout
                      for k, layout in OPERANDS.items()}
    assert len(HIT_PRESENT_FIELDS) == len(OPERANDS[eq.HIT_PRESENT])
    assert len(WEAPON_HIT_FIELDS) == len(OPERANDS[eq.WEAPON_HIT])
    # every kind with a frozen layout: the damage kinds, the subsystem
    # stage's, the nebula tracker's (Stage 4d Task 1), the radiation
    # driver's (Task 2) and the defensive-cloak controller's (Task 3)
    fam = _h.effect_kind_families()
    assert set(OPERANDS) == set(fam["damage"] | fam["stage"]
                                   | fam["nebula"] | fam["radiation"]
                                   | fam["cloak"])


def test_the_code_operands_are_the_native_constants():
    assert _h.combat_effect_codes() == {
        name: getattr(eq, name) for name in CODE_NAMES}
    assert eq.WEAPON_HIT_PHASER == WeaponHitEvent.PHASER
    assert eq.WEAPON_HIT_TORPEDO == WeaponHitEvent.TORPEDO
    assert eq.WEAPON_HIT_TRACTOR_BEAM == WeaponHitEvent.TRACTOR_BEAM
    assert eq.WEAPON_HIT_NON_WEAPON == WeaponHitEvent.NON_WEAPON


# ── Python's entries fit the layout exactly (types included) ─────────────────

def test_a_hits_entries_fit_their_layouts_with_exact_types(scratch_set):
    # The hit's own entries (HIT_PRESENT, WEAPON_HIT) as PYTHON's: the
    # Python damage arm's (the deleted frozen oracle of combat._apply_hit,
    # oracle_apply_hit.py, with the native hit and DamageSystem refusing),
    # recorded (565eebbce, at 21b02c99b: tests/fixtures/
    # apply_hit_vectors.json.gz, this test's case; objects by label). The C
    # hit's entries must equal them, a None reference delivered as None.
    # The condition write has no Python body since C runtime phase 2 Task
    # 9: its entries (COND_WATCH, SUBSYS_EVENT, REPAIR_ADD, ZERO_CROSS) are
    # the native chain's, re-posted as such.
    from tests.helpers import beam_vectors as bv
    from engine.appc import combat

    def hit():
        ship = _ship()
        scratch_set.AddObjectToSet(ship, "Keldon")
        ship.SetSplashDamage(10.0, 1.0)
        _check(ship.GetHull().GetCombinedPercentageWatcher())
        _check(ship.GetSensorSubsystem().GetConditionWatcher())
        # An int damage, int coordinates: the entries still carry doubles.
        combat.apply_hit(ship, 5000, TGPoint3(0, 10, 0), source=None,
                         weapon_type="torpedo", normal=TGPoint3(0, 1, 0))
        return ship, _h.combat_effect_take()

    want = bv.reference("apply_hit", bv.case_name())
    ship, taken = hit()
    kinds = {k for k, _n, _ops in taken}
    assert kinds == {eq.COND_WATCH, eq.SUBSYS_EVENT, eq.REPAIR_ADD,
                     eq.ZERO_CROSS, eq.HIT_PRESENT, eq.WEAPON_HIT}
    assert all(native for _k, native, _ops in taken)
    got = [_labelled(ship, kind, _as_delivered(kind, ops))
           for kind, _native, ops in taken
           if kind in (eq.HIT_PRESENT, eq.WEAPON_HIT)]
    assert cv.dumps(fv.canonical(got)) == cv.dumps(want)   # types too
    for kind, _native, ops in taken:
        if kind in (eq.HIT_PRESENT, eq.WEAPON_HIT):
            continue
        _as_native(kind, ops)
    for kind, ops in _unlabelled(ship, want):     # Python's, as recorded
        _assert_fits(kind, ops)
        _h.combat_effect_post(kind, *ops)
    # SPLASH's delivery is native (C runtime phase 2 Task 12): the drain's
    # TEST-ONLY body records its operands, then runs the delivery.
    taken_splash = []
    _h.effect_drain_set_test_body(
        eq.SPLASH, lambda *ops: (taken_splash.append(ops),
                                 _h.death_deliver_splash(*ops)))
    try:
        eq.boundary()
    finally:
        _h.effect_drain_set_test_body()
    assert taken_splash == [(ship,)]
    _assert_fits(eq.SPLASH, taken_splash[0])


def test_an_unknown_weapon_type_is_presented_as_none(presented):
    """dispatch compares the weapon type only with "phaser", "torpedo" and
    "collision": any other string acts as None, so it encodes as
    HIT_WEAPON_NONE (WEAPON_HIT's id is NON_WEAPON for it already)."""
    apply_hit(_ship(), 10.0, TGPoint3(0, 10, 0), source=None,
              weapon_type="photonic_death_ray")
    (kind, ops), = [e for e in _taken() if e[0] == eq.HIT_PRESENT]
    fields = dict(zip(HIT_PRESENT_FIELDS, ops))
    assert fields["weapon_type"] == eq.HIT_WEAPON_NONE


# ── HIT_PRESENT: spelled points, the alias, the instances map ────────────────

def test_hit_present_rebuilds_its_points_and_keeps_the_alias(presented):
    ship = _ship()
    instances = {ship: 7}
    point = TGPoint3(0.0, 10.0, 0.0)
    apply_hit(ship, 50.0, point, source=None, weapon_type="collision",
              normal=TGPoint3(0.0, 1.0, 0.0), ship_instances=instances,
              shield_point=point, hit_tangent=TGPoint3(1.0, 0.0, 0.0),
              decal_radius=0.25, decal_dent=1.0, single_impact=True,
              shield_radius=2.0)
    eq.boundary()
    (kw,) = presented
    assert isinstance(kw["point"], TGPoint3)
    assert (kw["point"].x, kw["point"].y, kw["point"].z) == (0.0, 10.0, 0.0)
    assert kw["shield_point"] is kw["point"]           # the alias (DM H14)
    assert (kw["normal"].x, kw["normal"].y, kw["normal"].z) == (0.0, 1.0, 0.0)
    assert (kw["tangent"].x, kw["tangent"].y) == (1.0, 0.0)
    assert kw["ship_instances"] is True                # a map was given
    assert kw["weapon_type"] == "collision"
    assert kw["decal_radius"] == 0.25 and kw["shield_radius"] == 2.0
    assert kw["single_impact"] is True and kw["decal_dent"] == 1.0


def test_hit_present_without_the_optional_inputs_delivers_none(presented):
    ship = _ship()
    apply_hit(ship, 150.0, TGPoint3(0.0, 10.0, 0.0), source=None,
              shield_point=TGPoint3(0.0, 12.0, 0.0))    # the sensor dies
    eq.boundary()
    (kw,) = presented
    assert kw["normal"] is None and kw["tangent"] is None
    assert kw["ship_instances"] is False
    assert kw["weapon_type"] is None and kw["sub_transition"] == "destroyed"
    assert kw["decal_radius"] is None and kw["shield_radius"] is None
    assert kw["shield_point"] is not kw["point"]
    assert kw["shield_point"].y == 12.0


# ── The native arm delivers the same values ──────────────────────────────────

def _as_native(kind, ops):
    """`ops` (Python's entry) posted as a kernel would: subjects by handle."""
    layout = OPERANDS[kind]
    out = []
    for letter, v in zip(layout, ops):
        if letter == "R":
            out.append(-1 if v is None else handle_of(v))
        elif letter == "H":
            out.append(-1 if v is None else v)
        else:
            out.append(v)
    _h.combat_effect_post_typed(kind, layout, *out)


def test_a_native_entry_delivers_what_the_python_one_does(presented,
                                                          weapon_hits):
    ship, shooter = _ship(), _ship("Shooter")
    point = TGPoint3(0.0, 10.0, 0.0)
    apply_hit(ship, 50.0, point, source=shooter, weapon_type="phaser",
              normal=TGPoint3(0.0, 1.0, 0.0), ship_instances={ship: 3},
              shield_point=point)
    entries = [(k, ops) for k, ops in _taken()
               if k in (eq.HIT_PRESENT, eq.WEAPON_HIT)]
    for kind, ops in entries:
        _h.combat_effect_post(kind, *ops)
    eq.boundary()
    for kind, ops in entries:
        _as_native(kind, ops)
    eq.boundary()
    ref_p, nat_p = presented
    ref_w, nat_w = weapon_hits

    def plain(kw):
        return {k: ((v.x, v.y, v.z) if isinstance(v, TGPoint3) else v)
                for k, v in kw.items()}
    assert plain(nat_p) == plain(ref_p)
    assert nat_p["shield_point"] is nat_p["point"]
    assert plain(nat_w) == plain(ref_w)
    assert nat_w["source"] is shooter and nat_w["subsystem"] is not None
    # The same Python types, so the comparison needs no normalisation.
    assert {k: type(v) for k, v in nat_p.items()} == {
        k: type(v) for k, v in ref_p.items()}
    assert {k: type(v) for k, v in nat_w.items()} == {
        k: type(v) for k, v in ref_w.items()}


# ── One gone-object rule ─────────────────────────────────────────────────────

def _held_kill(ship):
    """A script's hull 0 and a hit: every damage kind held for the ship."""
    ship.GetHull().SetCondition(0.0)
    apply_hit(ship, 50.0, TGPoint3(0.0, 10.0, 0.0), source=None)


@pytest.mark.parametrize("native", [False, True])
def test_an_entry_whose_ship_was_deleted_is_skipped_in_both_arms(
        native, scratch_set, presented, weapon_hits):
    ship = _ship()
    scratch_set.AddObjectToSet(ship, "Keldon")
    _held_kill(ship)
    entries = _taken()
    assert {k for k, _ in entries} >= {eq.SUBSYS_EVENT, eq.REPAIR_ADD,
                                        eq.ZERO_CROSS, eq.HIT_PRESENT,
                                        eq.WEAPON_HIT}
    for kind, ops in entries:
        if native:
            _as_native(kind, ops)
        else:
            _h.combat_effect_post(kind, *ops)
    scratch_set.DeleteObjectFromSet("Keldon")    # leaves the world
    eq.boundary()
    assert not ship.IsDying()
    assert presented == [] and weapon_hits == []
    assert _sm.get(ship.GetRepairSubsystem(), "_queue") == ()    # owned: a tuple
    assert eq.counts()["skipped_gone"] == len(entries)
    assert eq.counts()["damage"] == 0


def test_an_entry_whose_ship_still_lives_is_delivered_in_both_arms(
        scratch_set):
    """The rule's other half: a ship merely moved between sets (warp) is
    not gone."""
    ship = _ship()
    scratch_set.AddObjectToSet(ship, "Keldon")
    ship.GetHull().SetCondition(0.0)
    entries = _taken()
    for kind, ops in entries:
        _h.combat_effect_post(kind, *ops)
    for kind, ops in entries:
        _as_native(kind, ops)
    scratch_set.RemoveObjectFromSet("Keldon")
    eq.boundary()
    assert ship.IsDying()
    assert eq.counts()["skipped_gone"] == 0


def test_a_kernel_entry_whose_subjects_row_was_freed_is_skipped(monkeypatch):
    """The native arm's half of the rule: a subject handle naming no live
    row resolves to nothing and the entry is skipped like a gone one. (The
    reference holds its subject, so the native arm must not let one be freed
    before delivery that the reference would deliver: see the contract.)"""
    # SPLASH's body calls the death splash as C: seen through the death
    # bodies' seam (Task 12 fix round 1; a module patch is never called).
    splashed = []
    _h._test_death_spy(lambda kind, *a: splashed.append(a)
                       if kind == "splash" else NotImplemented)
    ship = _ship()
    try:
        # The seam sees a live subject's SPLASH (so the empty list below is
        # the skip, not a seam that never fires).
        _h.combat_effect_post_typed(eq.SPLASH, OPERANDS[eq.SPLASH],
                                    handle_of(ship))
        eq.boundary()
        assert splashed == [(ship,)]
        del splashed[:]
        _h.combat_effect_post_typed(eq.SPLASH, OPERANDS[eq.SPLASH],
                                    handle_of(ship))
        _popped = handle_of(ship)
        native_set_handle(ship, -1)
        _h.combat_unregister_handle(_popped)    # its row freed
        eq.boundary()
    finally:
        _h._test_death_spy(None)
    assert splashed == []
    assert eq.counts()["skipped_gone"] == 1
