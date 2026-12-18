"""Native ``subsystems_hidden`` (native App layer Stage 5b, spec B9, plan
Task 6 and P1; controller rulings PF11, PF12).

``_dauntless_host.combat_subsystems_hidden(obj)`` answers
``sensor_media.subsystems_hidden(obj)`` for the AI's target-subsystem sync
without the Python chain: the cloak and the concealment from the mirror, the
rock-field strength from a double port of ``far_tier.field_strength_at``
(native/src/combat field_strength.h) over far_tier's tiles and belt as far_tier
last PUSHED them, and the viewed set read in place. These pin:

* the pushes: after every far_tier writer the native copy is exactly the
  live object (``combat_field_dump``);
* the answer: equal to the frozen Python chain's (``subsystems_hidden`` and
  the field-strength chain it reads, recorded as cases of tests/fixtures/
  fire_glue_vectors.json.gz while the frozen copy still agreed with the C:
  C runtime phase 2 hygiene Task 2 slice 2.1, tests/helpers/
  fire_vectors.py) in each scene the spec lists, and the field strength
  bit for bit (``float.hex``) over a seeded sweep of 128 fixed seeds;
* the fallbacks (B13): each input with no exact native value is counted by
  name and answered by the Python, as Python answers;
* the belt-cache fill (PF12): one Python call, counted ``hidden_belt_fill``,
  not a fallback.

A TEST of our design throughout; the Python bodies' recorded answers are
the reference.
"""
from __future__ import annotations
from tests.helpers import sub_members as _sm

import importlib
import math
import random

import pytest

import App
from engine.appc import native_combat as nc
from engine.appc import sensor_dials, sensor_media
from engine.appc.subsystems import CloakingSubsystem
from engine.core import game
from engine.rocks import density, far_tier
from engine.systems import region_hooks
from tests.helpers import fire_diff, fire_vectors, rowless
from tests.helpers.native_push import setitem_pushed
from tests.helpers import ship_members

_h = importlib.import_module("_dauntless_host")

_ANCHORS = {"Vesuvi4": (0.0, 122000.0, 0.0),
            "Vesuvi5": (229467.962781, -4421.01095815, -7073.61148405),
            "Vesuvi6": (326987.123762, -1265.85853042, -890.260527134)}

#: Vesuvi5's anchor z negated: a Vesuvi5 point at this z is in the belt's plane.
_V5_Z = 7073.61148405

_HIDDEN_KEYS = ("hidden_target_row", "hidden_frame_row", "hidden_view",
                "hidden_belt_miss", "hidden_source_stale")


class _Renderer:
    """far_tier's renderer calls, recorded as nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: 0


@pytest.fixture(autouse=True)
def _clean():
    far_tier.reset()
    yield
    far_tier.reset()


def _push_tiles(tiles):
    """far_tier's own writer: _push_sources (the viewed set's tile fields)."""
    far_tier._push_sources(_Renderer(), None, tiles)


def _sphere(centre, radius, edge=0.2):
    return density.DiscSource(
        id=1, frame="t", centre_gu=tuple(centre), normal=(0.0, 0.0, 1.0),
        table=[], outer_fade_gu=0.0, scale_height_frac=0.0,
        scale_height_min_gu=0.0, families={"silicate": 1.0}, seed=1,
        shape="sphere", procedural=False, view_space=True,
        sphere_radius_gu=radius, sphere_edge_frac=edge)


def _disc(centre, table, fade=50.0, frac=0.1, hmin=20.0, normal=(0.0, 0.0, 1.0)):
    return density.DiscSource(
        id=2, frame="t", centre_gu=tuple(centre), normal=tuple(normal),
        table=list(table), outer_fade_gu=fade, scale_height_frac=frac,
        scale_height_min_gu=hmin, families={"silicate": 1.0}, seed=2,
        shape="disc", procedural=False, view_space=True)


def _fallbacks():
    c = nc.counts()["fire_fallbacks"]
    return {k: c[k] for k in _HIDDEN_KEYS}


def _belt_fills():
    return _h.combat_field_counts()["hidden_belt_fill"]


def _case(name, got):
    """`got` (the C's answers) held to case ``hidden/<name>`` of
    tests/fixtures/fire_glue_vectors.json.gz (recorded from the frozen
    Python chain's answers)."""
    fire_vectors.case(fire_vectors.FIRE_GLUE, "hidden/" + name, lambda: got)


class _Sets:
    """Named sets (a region name maps the set; others stay one-set frames)
    and bare ships in them; every set deleted at teardown."""

    def __init__(self, mp):
        nc.reset()
        nc.configure({})
        self.mp = mp
        self.names = []
        mp.setattr(far_tier, "_belt_cache", {})

    def set(self, name, mapped=False):
        s = App.SetClass_Create()
        App.g_kSetManager.AddSet(s, name)
        self.names.append(name)
        if mapped:
            region_hooks.mark_mapped(s)
        return s

    def ship(self, pset, name, at):
        ship = App.ShipClass_Create(name)
        ship.SetTranslateXYZ(*at)
        pset.AddObjectToSet(ship, name)
        return ship

    def view(self, name):
        self.mp.setattr(App.g_kSetManager, "_rendered_set_name", name)

    def close(self):
        for name in self.names:
            App.g_kSetManager.DeleteSet(name)


@pytest.fixture
def sets(monkeypatch):
    s = _Sets(monkeypatch)
    try:
        yield s
    finally:
        s.close()


# ── The pushes (PF11): the native copy IS far_tier's object ────────────────

def test_pushed_tiles_equal_far_tier_after_every_writer(sets):
    def pushed():
        return _h.combat_field_dump()["tiles"]

    assert far_tier._tiles is far_tier._UNSET and pushed() is None
    a = [_sphere((0.0, 0.0, 0.0), 50.0)]
    _push_tiles(a)
    assert pushed() is far_tier._tiles is a
    b = [_sphere((1.0, 2.0, 3.0), 60.0), _sphere((4.0, 5.0, 6.0), 70.0)]
    _push_tiles(b)
    assert pushed() is far_tier._tiles is b
    # reconcile_with: the viewed set's fields (none here) -> [].
    s = sets.set("pushes")
    far_tier.reconcile_with(_Renderer(), s, {}, ())
    assert far_tier._tiles == [] and pushed() is far_tier._tiles
    far_tier.reset()
    assert far_tier._tiles is far_tier._UNSET and pushed() is None


def test_pushed_belt_equals_the_cache_after_every_fill(sets):
    def dump():
        d = _h.combat_field_dump()
        return d["belt_system"], d["belt_profile"], d["belt"]

    assert dump() == (None, nc.REF_NONE, None)
    v5 = sets.set("Vesuvi5", mapped=True)
    sets.view("Vesuvi5")
    target = sets.ship(v5, "Target", (10.0, 0.0, 0.0))
    # field_strength_at's own fill (no tiles: the early-out branch).
    far_tier.field_strength_at(target)
    system, profile, belt = dump()
    assert system == "Vesuvi" and belt is far_tier._belt_cache["Vesuvi"]
    assert profile == _h.test_profiles()["Vesuvi"] >= 0
    # The fill after the tiles (the main branch).
    far_tier._belt_cache.clear()
    _push_tiles([_sphere((0.0, 0.0, 0.0), 5.0)])
    far_tier.field_strength_at(target)
    assert dump()[2] is far_tier._belt_cache["Vesuvi"]
    # A system with no profile handle yet pushes REF_NONE.
    far_tier._fill_belt("Beol")
    assert dump() == ("Beol", nc.REF_NONE, far_tier._belt_cache["Beol"])
    far_tier.reset()
    assert dump() == (None, nc.REF_NONE, None)


# ── The answer equals the recorded Python answer, scene by scene ───────────

def _scene(name, sets, mp):
    """Build `name`; returns (targets, expected answer for targets[0] or
    None when either occurs)."""
    if name in ("belt", "other_set_with_offset", "other_set_no_offset"):
        v5 = sets.set("Vesuvi5", mapped=True)
        sets.view("Vesuvi5")
        if name == "belt":
            # anchor + p in the belt's 0.5 band (226000..330000 GU), in its
            # plane (z = 0: the vertical falloff is exp(0) = 1), so exactly
            # 0.5: at the threshold, `>=`.
            return [sets.ship(v5, "Target", (0.0, 0.0, _V5_Z)),
                    sets.ship(v5, "Near", (-229000.0, 0.0, _V5_Z))], True
        if name == "other_set_with_offset":
            v4 = sets.set("Vesuvi4", mapped=True)
            v6 = sets.set("Vesuvi6", mapped=True)
            off = tuple(b - a for a, b in zip(_ANCHORS["Vesuvi5"],
                                              _ANCHORS["Vesuvi6"]))
            # A tile sphere in the VIEW's coordinates around where the
            # Vesuvi6 target lands once offset. Vesuvi6 is outside the
            # profile's concealing band, so only the field hides it.
            _push_tiles([_sphere((off[0] + 5.0, off[1], off[2]), 40.0)])
            return [sets.ship(v6, "Target", (5.0, 0.0, 0.0)),
                    sets.ship(v4, "Far", (0.0, 0.0, 0.0)),
                    sets.ship(v5, "Here", (0.0, 0.0, 7000.0))], True
        other = sets.set("Elsewhere")
        _push_tiles([_sphere((0.0, 0.0, 0.0), 1000.0)])
        return [sets.ship(other, "Target", (0.0, 0.0, 0.0))], False
    w = fire_diff.World(mp)
    sets.names.append(w.tag)
    mp.setattr(App.g_kSetManager, "_rendered_set_name", w.tag)
    v = w.vorcha
    at = (0.0, 230.0, 0.0)
    if name == "no_field":
        _push_tiles([])
        return [v, w.galaxy], False
    if name == "sphere_inside":
        _push_tiles([_sphere(at, 100.0, 0.25)])
        return [v, w.galaxy], True
    if name == "sphere_ramp":
        # d = 90 of R 100, inner 75: 10 / 25 = 0.4 < 0.5.
        _push_tiles([_sphere((90.0, 230.0, 0.0), 100.0, 0.25)])
        return [v, w.galaxy], False
    if name == "sphere_outside":
        _push_tiles([_sphere((0.0, 0.0, 0.0), 150.0)])
        return [v, w.galaxy], False
    if name == "cutscene_view":
        # The explicit rendered set is a comm room (a background model):
        # not a space scene, so the view is the player's set.
        room = sets.set("CommRoom")
        room.SetBackgroundModel("data/Models/Sets/room.nif")
        sets.view("CommRoom")
        g = game.Game()
        mp.setattr(game, "_current_game", g)
        g.SetPlayer(w.galaxy)
        _push_tiles([_sphere(at, 100.0, 0.25)])
        return [v, w.galaxy], True
    if name == "cloaked_target":
        cloak = CloakingSubsystem("Cloak")
        _sm.put(cloak, _cloak_state=CloakingSubsystem.CLOAK_CLOAKED)
        ship_members.put(v, _cloaking_subsystem=cloak)
        _push_tiles([])
        return [v, w.galaxy], True
    if name == "dial_min":
        # Both thresholds at their minimum: a 0.06 ramp hides.
        setitem_pushed(mp, sensor_dials._dials, "field_unknown_threshold",
                       sensor_dials._MIN["field_unknown_threshold"])
        setitem_pushed(mp, sensor_dials._dials, "nebula_unknown_threshold",
                       sensor_dials._MIN["nebula_unknown_threshold"])
        # d = 97 of R 100, inner 50: 3 / 50 = 0.06.
        _push_tiles([_sphere((97.0, 230.0, 0.0), 100.0, 0.5)])
        return [v, w.galaxy], True
    if name == "dial_max":
        # Both at their maximum: only a full 1.0 hides.
        setitem_pushed(mp, sensor_dials._dials, "field_unknown_threshold",
                       sensor_dials._MAX["field_unknown_threshold"])
        setitem_pushed(mp, sensor_dials._dials, "nebula_unknown_threshold",
                       sensor_dials._MAX["nebula_unknown_threshold"])
        _push_tiles([_sphere(at, 100.0, 0.25)])
        return [v, w.galaxy], True
    raise AssertionError(name)


_SCENES = ("no_field", "sphere_inside", "sphere_ramp", "sphere_outside", "belt",
           "other_set_with_offset", "other_set_no_offset", "cutscene_view",
           "cloaked_target", "dial_min", "dial_max")


@pytest.mark.parametrize("scene", _SCENES)
def test_native_is_the_recorded_answer(scene, sets, monkeypatch):
    targets, want = _scene(scene, sets, monkeypatch)
    before = _fallbacks()
    answers = []
    for t in targets:
        got = _h.combat_subsystems_hidden_native(t)
        assert got is not None
        answers.append(got)
        assert _h.combat_subsystems_hidden(t) is got
    _case("scene/" + scene, answers)
    assert _h.combat_subsystems_hidden_native(targets[0]) is want
    # Stock inputs: no fallback (B13).
    assert _fallbacks() == before == dict.fromkeys(_HIDDEN_KEYS, 0)


@pytest.mark.parametrize("scene", _SCENES)
def test_native_equals_the_live_python(scene, sets, monkeypatch):
    """The C answer is the LIVE Python's (hygiene 2.1 m-5): the player's
    path still runs engine/appc/sensor_media.py's ``subsystems_hidden``
    (perception's C calls it by name for every known contact), the AI's
    target-subsystem sync runs the native one. They are twins: an edit of
    either (``medium_unknown``, ``far_tier.field_strength_at``, the
    thresholds) must change both. Each scene's targets, Python first (its
    belt fill is far_tier's own), then the C: the ``_native`` probe (None
    where the C would hand back to that same Python, so the compare can
    never be Python against Python), then the sync's entry, with no
    fallback counted."""
    targets, want = _scene(scene, sets, monkeypatch)
    before = _fallbacks()
    answers = []
    for t in targets:
        py = sensor_media.subsystems_hidden(t)
        assert type(py) is bool
        assert _h.combat_subsystems_hidden_native(t) is py, t.GetName()
        assert _h.combat_subsystems_hidden(t) is py, t.GetName()
        answers.append(py)
    assert answers[0] is want                   # the scene is what it says
    assert _fallbacks() == before == dict.fromkeys(_HIDDEN_KEYS, 0)


def test_other_set_offset_reaches_the_tile(sets, monkeypatch):
    """The Vesuvi4 target is hidden ONLY through the frame offset: without
    it its set-local point is 230000 GU from the sphere."""
    targets, _want = _scene("other_set_with_offset", sets, monkeypatch)
    got = _h.combat_field_strength_native(targets[0])
    assert got == 1.0
    _case("other_set_field", got)


def test_the_belt_fill_is_one_python_call_not_a_fallback(sets):
    v5 = sets.set("Vesuvi5", mapped=True)
    sets.view("Vesuvi5")
    target = sets.ship(v5, "Target", (0.0, 0.0, _V5_Z))
    fills = _belt_fills()
    assert "Vesuvi" not in far_tier._belt_cache
    assert _h.combat_subsystems_hidden(target) is True
    assert _belt_fills() == fills + 1
    assert _h.combat_field_dump()["belt"] is far_tier._belt_cache["Vesuvi"]
    assert _h.combat_subsystems_hidden(target) is True
    assert _belt_fills() == fills + 1
    assert _fallbacks() == dict.fromkeys(_HIDDEN_KEYS, 0)


# ── Bit for bit over a seeded sweep ──────────────────────────────────────────

def _num(rng, x):
    """x, or (sometimes) the int nearest it: far_tier takes either."""
    return int(round(x)) if rng.random() < 0.15 else x


def _random_source(rng, around):
    cx, cy, cz = (_num(rng, around[i] + rng.uniform(-80.0, 80.0))
                  for i in range(3))
    if rng.random() < 0.6:
        edge = rng.choice((0.0, 1.0, -0.3, 1.4, rng.uniform(0.0, 1.0)))
        return _sphere((cx, cy, cz), _num(rng, rng.uniform(-5.0, 160.0)), edge)
    rows, r = [], 0.0
    for _ in range(rng.randint(1, 5)):
        r += rng.uniform(0.0, 60.0)
        rows.append((_num(rng, r), rng.choice((rng.uniform(0.0, 1.2), 1))))
    n = (rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))
    k = math.sqrt(sum(c * c for c in n)) or 1.0
    return _disc((cx, cy, cz), rows, fade=rng.choice((0.0, rng.uniform(1.0, 90.0))),
                 frac=rng.uniform(0.0, 0.4), hmin=rng.uniform(0.5, 30.0),
                 normal=tuple(c / k for c in n))


def _edge_point(rng, src):
    """A point ON a sphere's edge or its inner radius, along a random axis."""
    R = float(src.sphere_radius_gu)
    inner = R * (1.0 - min(1.0, max(0.0, float(src.sphere_edge_frac))))
    d = rng.choice((R, inner))
    axis = rng.randrange(3)
    p = list(src.centre_gu)
    p[axis] += d
    return tuple(float(c) for c in p)


def _seeded(seed, sets):
    """Seed `seed`'s scene: its target (a ship in its home set, tiles
    pushed) and the points it is put at, in order."""
    rng = random.Random(seed * 7907 + 11)
    layout = rng.choice(("plain", "vesuvi", "vesuvi_other"))
    if layout == "plain":
        view = sets.set("Plain%d" % seed)
        sets.view("Plain%d" % seed)
        home, anchor = view, (0.0, 0.0, 0.0)
    else:
        view = sets.set("Vesuvi5", mapped=True)
        sets.view("Vesuvi5")
        home, anchor = view, _ANCHORS["Vesuvi5"]
        if layout == "vesuvi_other":
            name = rng.choice(("Vesuvi4", "Vesuvi6", "Unmapped"))
            home = sets.set(name, mapped=name != "Unmapped")
            anchor = _ANCHORS.get(name, anchor)
    base = (rng.uniform(-300.0, 300.0), rng.uniform(-300.0, 300.0),
            rng.uniform(-300.0, 300.0))
    if layout != "plain" and rng.random() < 0.5:
        # Into the belt's 0.5 band, in the home set's local coordinates.
        r = rng.uniform(220000.0, 345000.0)
        a = rng.uniform(0.0, 2.0 * math.pi)
        base = (r * math.cos(a) - anchor[0], r * math.sin(a) - anchor[1],
                rng.uniform(-9000.0, 9000.0) - anchor[2])
    view_off = tuple(h - v for v, h in zip(_ANCHORS["Vesuvi5"], anchor)) \
        if home is not view and layout == "vesuvi_other" else (0.0, 0.0, 0.0)
    around = tuple(b + o for b, o in zip(base, view_off))
    tiles = [_random_source(rng, around) for _ in range(rng.randint(0, 3))]
    _push_tiles(tiles)
    if not tiles and rng.random() < 0.5:
        far_tier.reset()                 # _UNSET: no tile ever pushed
    spheres = [s for s in tiles if s.shape == "sphere"]
    points = [base]
    for _ in range(3):
        points.append(tuple(c + rng.uniform(-120.0, 120.0) for c in base))
    if spheres:
        e = _edge_point(rng, rng.choice(spheres))
        points.append(tuple(c - o for c, o in zip(e, view_off)))
    target = sets.ship(home, "T%d" % seed, base)
    return target, points


@pytest.mark.parametrize("seed", range(128))
def test_seeded_points_match_bit_for_bit(seed, sets):
    target, points = _seeded(seed, sets)
    answers = []
    for p in points:
        target.SetTranslateXYZ(*p)
        got = _h.combat_field_strength_native(target)
        assert got is not None
        answers.append((got, _h.combat_subsystems_hidden_native(target)))
    # Floats by hex: bit for bit.
    _case("seeded/%d" % seed, answers)
    assert _fallbacks() == dict.fromkeys(_HIDDEN_KEYS, 0)


@pytest.mark.parametrize("seed", range(128))
def test_seeded_points_native_equals_the_live_python(seed, sets):
    """The seeded sweep's points, the C answer against the LIVE Python's
    (as test_native_equals_the_live_python; hygiene 2.1 m-5), through the
    ``_native`` probe, with no fallback counted."""
    target, points = _seeded(seed, sets)
    for p in points:
        target.SetTranslateXYZ(*p)
        py = sensor_media.subsystems_hidden(target)
        assert _h.combat_subsystems_hidden_native(target) is py, (seed, p)
        assert _h.combat_subsystems_hidden(target) is py, (seed, p)
    assert _fallbacks() == dict.fromkeys(_HIDDEN_KEYS, 0)


# ── The fallbacks (B13): counted by name, answered by the Python ────────────

def _fallback_scene(why, sets, mp):
    if why in ("hidden_belt_miss",):
        v5 = sets.set("Vesuvi5", mapped=True)
        sets.view("Vesuvi5")
        t = sets.ship(v5, "Target", (0.0, 0.0, _V5_Z))
        # A cache no writer filled (so nothing was pushed): the Python
        # reads it, native cannot.
        mp.setattr(far_tier, "_belt_cache",
                   {"Vesuvi": [_disc((0.0, 0.0, 0.0), [(0.0, 0.9), (1e7, 0.9)],
                                     fade=0.0, frac=0.0, hmin=1e6)]})
        return t
    s = sets.set("Fallback")
    sets.view("Fallback")
    t = sets.ship(s, "Target", (0.0, 0.0, 0.0))
    sets.ship(s, "Other", (0.0, 50.0, 0.0))
    if why == "hidden_source_stale":
        # Assigned, not pushed: the native copy (the pushed []) is not the
        # live object.
        _push_tiles([])
        mp.setattr(far_tier, "_tiles", [_sphere((0.0, 0.0, 0.0), 100.0)])
    elif why == "hidden_view":
        _push_tiles([_sphere((0.0, 0.0, 0.0), 100.0)])
        mp.setattr(App.g_kSetManager, "_rendered_set_name", 5)
        g = game.Game()
        mp.setattr(game, "_current_game", g)
        g.SetPlayer(t)
    elif why == "hidden_frame_row":
        # Mapped by flag, but no map names the set: frames says a one-set
        # frame; the row's profile (-1) cannot tell that from a mapped
        # set without a profile.
        _push_tiles([_sphere((0.0, 0.0, 0.0), 100.0)])
        s._system_map_applied = True
    elif why == "hidden_target_row":
        _push_tiles([_sphere((0.0, 0.0, 0.0), 100.0)])
        rowless.forget_row(t)
    else:
        raise AssertionError(why)
    return t


@pytest.mark.parametrize("why", ["hidden_target_row", "hidden_view",
                                 "hidden_belt_miss", "hidden_source_stale",
                                 "hidden_frame_row"])
def test_each_fallback_is_counted_and_answers_like_python(why, sets,
                                                          monkeypatch):
    t = _fallback_scene(why, sets, monkeypatch)
    before = _fallbacks()
    assert _h.combat_subsystems_hidden_native(t) is None
    assert _fallbacks() == before
    got = _h.combat_subsystems_hidden(t)
    assert got is True           # the field hides it: native's [] would not
    _case("fallback/" + why, got)
    after = _fallbacks()
    assert after[why] == before[why] + 1
    assert {k: after[k] - before[k] for k in _HIDDEN_KEYS if k != why} == \
        dict.fromkeys(set(_HIDDEN_KEYS) - {why}, 0)


def test_a_belt_with_no_scale_height_is_flat_and_never_raises(sets,
                                                              monkeypatch):
    """A belt whose scale height is 0 (both far_tier dials at 0) is a belt
    with no thickness (density.evaluate): its a on the plane, 0 off it. The
    Python fold and the native fold agree and nothing is swallowed. (Before,
    h == 0 raised ZeroDivisionError into far_tier._swallow; the recorded
    case keeps its old name, "belt_raises", and its answer, False.)"""
    from engine.rocks import far_dials
    monkeypatch.setattr(_h, "developer_mode", True, raising=False)
    monkeypatch.setitem(far_dials._dials, "scale_height_frac", 0.0)
    monkeypatch.setitem(far_dials._dials, "scale_height_min_gu", 0.0)
    v5 = sets.set("Vesuvi5", mapped=True)
    sets.view("Vesuvi5")
    above = sets.ship(v5, "Above", (0.0, 0.0, _V5_Z + 10.0))
    on = sets.ship(v5, "On", (0.0, 0.0, _V5_Z))
    _h.dev_reset_swallowed()
    # The Python fold (far_tier's own, which fills the belt).
    assert far_tier.field_strength_at(above) == 0.0
    assert _h.combat_field_dump()["belt_parsed"][0]["scale_height_min_gu"] == 0.0
    assert _h.combat_field_strength_native(above) == 0.0
    got = _h.combat_subsystems_hidden(above)
    _case("belt_raises", got)
    a_on = far_tier.field_strength_at(on)
    assert a_on > 0.0
    assert _h.combat_field_strength_native(on) == a_on
    assert _h.dev_swallowed_counts() == {}
    assert _fallbacks() == dict.fromkeys(_HIDDEN_KEYS, 0)


def test_tiles_replaced_by_the_belt_fill_are_stale(sets, monkeypatch):
    """field_strength_at re-reads far_tier._tiles AFTER its first belt fill.
    The real _fill_belt never touches the tiles; a fill that did (here a
    stand-in that pushes a tile field after the real fill: no state reaches
    this path) must not leave native folding the tiles it checked before
    the call. It is the stale-source fallback, answered by the Python,
    which sees the new tiles (Task 6 review, j8)."""
    v5 = sets.set("Vesuvi5", mapped=True)
    sets.view("Vesuvi5")
    target = sets.ship(v5, "Target", (0.0, 0.0, 0.0))
    _push_tiles([])
    real_fill = far_tier._fill_belt

    def fill_and_push_tiles(system):
        real_fill(system)
        _push_tiles([_sphere((0.0, 0.0, 0.0), 100.0)])

    monkeypatch.setattr(far_tier, "_fill_belt", fill_and_push_tiles)
    before = _fallbacks()
    assert _h.combat_field_strength_native(target) is None
    far_tier._belt_cache.clear()
    _push_tiles([])
    assert _h.combat_subsystems_hidden(target) is True
    after = _fallbacks()
    assert after["hidden_source_stale"] == before["hidden_source_stale"] + 1


@pytest.mark.parametrize("change", ["assigned", "appended", "replaced",
                                    "unset"])
def test_tiles_changed_without_a_push_are_stale(change, sets, monkeypatch):
    s = sets.set("Stale")
    sets.view("Stale")
    t = sets.ship(s, "Target", (0.0, 0.0, 0.0))
    inside = _sphere((0.0, 0.0, 0.0), 100.0)
    pushed = [_sphere((500.0, 0.0, 0.0), 10.0)]
    _push_tiles(pushed)
    if change == "assigned":
        monkeypatch.setattr(far_tier, "_tiles", [inside])
    elif change == "appended":
        pushed.append(inside)
    elif change == "replaced":
        pushed[0] = inside
    else:
        monkeypatch.setattr(far_tier, "_tiles", far_tier._UNSET)
    assert _h.combat_subsystems_hidden_native(t) is None
    before = _fallbacks()["hidden_source_stale"]
    got = _h.combat_subsystems_hidden(t)
    assert got is (change != "unset")
    _case("stale/" + change, got)
    assert _fallbacks()["hidden_source_stale"] == before + 1


def test_a_source_field_that_is_not_a_number_is_stale(sets):
    s = sets.set("Stale")
    sets.view("Stale")
    t = sets.ship(s, "Target", (0.0, 0.0, 0.0))
    bad = _sphere((0.0, 0.0, 0.0), 100.0)
    bad.sphere_radius_gu = True        # bool: not an exact int
    _push_tiles([bad])
    assert _h.combat_field_dump()["tiles_ok"] is False
    before = _fallbacks()["hidden_source_stale"]
    got = _h.combat_subsystems_hidden(t)
    _case("not_a_number", got)
    assert _fallbacks()["hidden_source_stale"] == before + 1


def test_bindings_are_required():
    for name in ("combat_field_push_tiles", "combat_field_push_belt",
                 "combat_field_clear", "combat_subsystems_hidden",
                 "combat_subsystems_hidden_native", "combat_field_counts",
                 "combat_field_reset_counts"):
        assert name in nc._REQUIRED_BINDINGS


def test_the_dials_are_pushed_globals():
    assert "field_unknown_threshold" in _h.test_globals_keys()
    assert "nebula_unknown_threshold" in _h.test_globals_keys()
    got = _h.combat_dump_globals()
    assert got["field_unknown_threshold"] == sensor_dials.get(
        "field_unknown_threshold")
    assert got["nebula_unknown_threshold"] == sensor_dials.get(
        "nebula_unknown_threshold")
