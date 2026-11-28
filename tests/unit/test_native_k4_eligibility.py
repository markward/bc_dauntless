"""K4: damage eligibility through the native kernel (native combat phase 3,
Task 2; spec docs/superpowers/specs/2026-11-01-native-combat-k3-k4-design.md
§4.1, §4.2, §6).

`damage_eligibility.update` asks the kernel for the eligible ships
(`native_combat.k4_update`), over the per-step ship scan
(`native_combat.step_scan`) and the Set rows' frames (Stage 11+12 Task
A3). The answer must be the SAME id set K4's frozen oracle (tests/helpers/oracle_k4.py, `select_eligible` as it
stood; native App layer Stage 3b, Task 5) returns at the max_count the
kernel reads, for every scene. K4 always decides (Stage 3b spec 2026-11-13 §4.4): what it
cannot decide exactly (a non-finite radius, position or score, a player
with no row) is a counted refusal, `k4_refusals`, whose outcome is NO ship
eligible (hull only); a ship the step scan cannot represent (a duplicate)
is left out of it; a patched function or instance attribute is not
honoured (the Appc contract).

Frames are real: mapped sets get their system frame through
`frames.frame_of` (region_hooks' flag + resolve's anchor/system lookups,
patched here to a table: neither is a function K4 stands in for).

The scan takes no list (native App layer Stage 11+12 Task B2): it reads
the Ships roster, every ShipClass member of every set in the set manager.
So each scene is STAGED (`_stage`): the scene's ships are put in their home
sets (in the scene's order) and every other ship of the test taken out, the
manager holding only this file's sets (`_anchors`), and the oracle is asked
about the list the scan read (`_StepScan.ships`). A ship in no set, or in a
set outside the manager, is never in the roster (as in the host), so a
player "outside the list" is one in such a set.
"""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import math
import random

import pytest

import App

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k4_eligible"),
    reason="native K4 bindings not built")

import engine.host_loop as host_loop  # noqa: E402,F401  (K2's class snapshot)
from engine.appc import damage_eligibility as de  # noqa: E402
from engine.appc import native_combat as nc  # noqa: E402
from engine.appc.sets import SetClass  # noqa: E402
from engine.appc.ships import ShipClass  # noqa: E402
from engine.core import ids  # noqa: E402
from engine.systems import frames, region_hooks, resolve  # noqa: E402
from tests.helpers import beam_vectors as bv  # noqa: E402
from tests.helpers import oracle_k4  # noqa: E402

# set name -> (system, anchor_gu); a set in this table is mapped.
ANCHORS = {
    "K4SysA1": ("K4SysA", (0.0, 0.0, 0.0)),
    "K4SysA2": ("K4SysA", (1000.5, -20.25, 3.0)),
    "K4SysB1": ("K4SysB", (-7.0, 12.5, 0.125)),
}
SET_NAMES = ("K4SysA1", "K4SysA2", "K4SysB1", "K4Plain")


# id(ship) -> (ship, home set, name): every ship _ship() put in a set; and
# the ids of those in their home set now (_stage keeps them in step).
_HOME = {}
_IN = set()


@pytest.fixture(autouse=True)
def _anchors(monkeypatch):
    # The roster is every set in the manager: only this file's sets while
    # a test runs (the others are put back after it).
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    _HOME.clear()
    _IN.clear()
    nc.reset()
    anchors = dict(ANCHORS)
    monkeypatch.setattr(
        resolve, "anchor_of",
        lambda name: anchors[name][1] if name in anchors else None)
    monkeypatch.setattr(
        resolve, "system_of",
        lambda name: anchors[name][0] if name in anchors else None)
    nc.configure({})
    yield anchors
    nc.clear_step()
    for name in SET_NAMES:
        App.g_kSetManager._sets.pop(name, None)
    _HOME.clear()
    _IN.clear()
    nc.reset()
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets.update(others)


def _make_set(name):
    s = SetClass()
    s.SetName(name)
    App.g_kSetManager._sets[name] = s
    if name in ANCHORS:
        region_hooks.mark_mapped(s)
    return s


def _ship(pSet, name, at=(0.0, 0.0, 0.0), radius=1.0):
    s = ShipClass()
    s.SetName(name)
    s.SetTranslateXYZ(*at)
    s.SetRadius(radius)
    if pSet is not None:
        pSet.AddObjectToSet(s, name)
        _HOME[id(s)] = (s, pSet, name)
        _IN.add(id(s))
    return s


def _stage(ships):
    """The tick's list point for a scene: the Ships roster becomes `ships`'
    members that have a home set (each once, in `ships`' order within its
    set; a ship with no home set, or one in a set outside the manager,
    cannot be in it), every other homed ship out of its set; the step is
    cleared so the next scan reads this roster."""
    nc.clear_step()
    for i in list(_IN):
        s, pSet, name = _HOME[i]
        pSet.RemoveObjectFromSet(name)
        _IN.discard(i)
    for s in ships:
        home = _HOME.get(id(s))
        if home is None or id(s) in _IN:
            continue
        home[1].AddObjectToSet(s, home[2])
        _IN.add(id(s))


def _homed(ships):
    """The ids of `ships` the roster can hold (a home set), each once."""
    return {id(s) for s in ships if id(s) in _HOME}


class _Cut:
    """K4's cut as a mapping a test writes (``_kw()["max_count"] = n``):
    damage_eligibility.DEFAULT_MAX_ELIGIBLE, which k4_update reads at each
    call (Stage 3b moved it off the deleted select_eligible's keyword
    default)."""

    def __getitem__(self, key):
        assert key == "max_count", key
        return de.DEFAULT_MAX_ELIGIBLE

    def __setitem__(self, key, value):
        assert key == "max_count", key
        de.DEFAULT_MAX_ELIGIBLE = value


def _kw():
    """The cut K4 reads (_Cut). A test changes the kernel's cut by writing
    it, and restores it."""
    return _Cut()


# ── K4's frozen oracle's verdicts, recorded (hygiene slice 2.6) ───────────
# Each `_want` is the frozen oracle's verdict (tests/helpers/oracle_k4.py,
# select_eligible at the max_count the kernel reads) on the list asked
# about: recorded from it while it lived, the next one this test's case of
# tests/fixtures/k4_eligibility_vectors.json.gz holds
# (tests/helpers/beam_vectors.py Wants). An id() is process history, so a
# verdict is stored by places in the list: "P" the player, an index a ship
# whose score no other listed ship shares, and ("tie", indices, rank) a
# ship of an exact score tie by its rank in id() order inside it (the
# oracle breaks a tie by id(), the lower first, so the ranks a verdict
# holds are the same in every process).

_WANTS = []


@pytest.fixture(autouse=True)
def _oracle_answers(request):
    _WANTS.append(bv.Wants("k4_eligibility"))
    failed = request.session.testsfailed
    try:
        yield
    finally:
        wants = _WANTS.pop()
        # A test that failed already said why (one report, not two).
        if request.session.testsfailed == failed:
            wants.close()


def _oracle_encoded(player, ships):
    """The oracle's verdict on `ships`, stored by places (record time)."""
    import json
    want = oracle_k4.select_eligible(player, ships,
                                     max_count=_kw()["max_count"])
    first = {}
    for i, s in enumerate(ships):
        first.setdefault(id(s), i)
    distinct = [ships[i] for i in sorted(first.values())]
    others = [s for s in distinct if player is None or id(s) != id(player)]
    max_r = max((oracle_k4._radius(s) for s in ships), default=0.0) or 1.0

    def score(s):
        size = oracle_k4._radius(s) / max_r
        if player is None:
            return oracle_k4.SIZE_WEIGHT * size
        prox = 1.0 / (1.0 + frames.system_distance(s, player))
        return oracle_k4.PROX_WEIGHT * prox + oracle_k4.SIZE_WEIGHT * size

    groups = {}
    for s in others:
        groups.setdefault(score(s), []).append(s)
    by_id = {id(s): s for s in others}
    out = []
    for x in want:
        if player is not None and x == id(player):
            out.append("P")
            continue
        s = by_id[x]
        group = groups[score(s)]
        if len(group) == 1:
            out.append(first[x])
        else:
            out.append(["tie", sorted(first[id(m)] for m in group),
                        sorted(group, key=id).index(s)])
    out.sort(key=json.dumps)
    assert _decoded(player, ships, out) == want
    return out


def _decoded(player, ships, places):
    out = set()
    for e in places:
        if e == "P":
            out.add(id(player))
        elif isinstance(e, int):
            out.add(id(ships[e]))
        else:
            _tie, at, rank = e
            out.add(id(sorted((ships[i] for i in at), key=id)[rank]))
    return frozenset(out)


def _want(player, ships):
    """The reference: K4's frozen oracle at the max_count the kernel
    reads, recorded."""
    ships = list(ships)
    places = _WANTS[-1]("select_eligible",
                        lambda: _oracle_encoded(player, ships))
    return _decoded(player, ships, places)


def _scanned():
    """The list the step's scan read (the tick's roster read)."""
    return list(_h.test_step_state()["step"].ships)


def _native(player, ships):
    """Stage `ships` as the roster, run K4 (asserting it decided, with no
    refusal) and return (its id set, the oracle's id set over the list the
    scan read). The scan read exactly the scene's homed ships."""
    _stage(ships)
    before = nc.counts()["k4_runs"]
    refused = _reasons()
    nc.k4_update(player, ships)
    assert nc.counts()["k4_runs"] == before + 1
    assert _reasons() == refused, _reasons()
    scanned = _scanned()
    assert {id(s) for s in scanned} == _homed(ships)
    return de.current(), _want(player, scanned)


class _Game:
    def __init__(self, player):
        self._player = player

    def GetPlayer(self):
        return self._player


def _update_as(monkeypatch, player, ships):
    """damage_eligibility.update with `player` as the game's player; returns
    the stored set (the kernel's)."""
    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: _Game(player),
                        raising=False)
    _stage(ships)
    de.update(ships)
    return de.current()


def _reasons():
    return {k: v for k, v in nc.counts()["k4_refusals"].items() if v}


@pytest.fixture
def pool():
    """Four sets of 70 ships each plus 10 setless ships."""
    sets = {name: _make_set(name) for name in SET_NAMES}
    ships = []
    for name, pSet in sets.items():
        for i in range(70):
            ships.append(_ship(pSet, "%s_%d" % (name, i)))
    for i in range(10):
        ships.append(_ship(None, "Setless_%d" % i))
    return sets, ships


_COORDS = (0.0, -0.0, 1.0, -1.0, 5.0, 10.0, 250.0, -3.5)
_RADII = (0.0, -0.0, 1.0, 1.0, 2.0, 3.5, 0.25)


def _randomise(rng, ship):
    if rng.random() < 0.5:
        at = tuple(rng.choice(_COORDS) for _ in range(3))
    else:
        at = tuple(rng.uniform(-2000.0, 2000.0) for _ in range(3))
    ship.SetTranslateXYZ(*at)
    ship.SetRadius(rng.choice(_RADII) if rng.random() < 0.6
                   else rng.uniform(0.0, 50.0))


def test_k4_matches_select_eligible(pool):
    sets, every = pool
    rng = random.Random(20261101)
    kw = _kw()
    stock = kw["max_count"]
    try:
        for scene in range(2000):
            n = rng.randint(0, 70)
            ships = rng.sample(every, n)
            for s in ships:
                _randomise(rng, s)
            if rng.random() < 0.05:
                for s in ships:
                    s.SetRadius(rng.choice((0.0, -0.0)))
            roll = rng.random()
            if roll < 0.15 or not ships:
                player = None
            elif roll < 0.8:
                player = rng.choice(ships)
            else:
                player = rng.choice(every)
                _randomise(rng, player)
            kw["max_count"] = rng.choice((6, 6, 6, 6, 1, 0, 3, 10, 80))
            got, want = _native(player, ships)
            assert got == want, "scene %d" % scene
    finally:
        kw["max_count"] = stock
    assert _reasons() == {}


def test_k4_matches_select_eligible_with_scaled_ships(pool):
    sets, every = pool
    rng = random.Random(20261103)
    scales = (1.0, 1.0, 2.5, 0.5, 3.0, 8.5, 0.0, -2.0, math.nan, math.inf)
    try:
        for scene in range(500):
            ships = rng.sample(every, rng.randint(0, 70))
            for s in ships:
                _randomise(rng, s)
                s.SetScale(rng.choice(scales))
            player = rng.choice(ships) if ships and rng.random() < 0.7 else None
            got, want = _native(player, ships)
            assert got == want, "scene %d" % scene
    finally:
        for s in every:
            s.SetScale(1.0)
    assert _reasons() == {}


def test_k4_ties_break_by_id(pool):
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "TiePlayer", at=(0.0, 0.0, 0.0))
    twins = [_ship(pSet, "Twin%d" % i, at=(5.0, 0.0, 0.0), radius=2.0)
             for i in range(10)]
    ships = [player] + twins
    rng = random.Random(7)
    for _ in range(20):
        rng.shuffle(ships)          # the roster's order (_stage)
        got, want = _native(player, ships)
        assert got == want
        assert got == frozenset([id(player)] +
                                sorted(id(t) for t in twins)[:5])


def test_k4_distance_is_math_dist(pool):
    """E3: CPython's math.dist, never sqrt(dx*dx + dy*dy + dz*dz). Two
    equal-radius ships whose positions are a permutation of each other tie
    under math.dist but not under the naive root; the tie goes to the lower
    id, and the naive root would pick the other ship. Radii are zero, so
    the score is the proximity alone and an ulp of distance survives."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "DPlayer", radius=0.0)
    lo, hi = sorted((_ship(pSet, "D1", radius=0.0),
                     _ship(pSet, "D2", radius=0.0)), key=id)
    rng = random.Random(5)

    def naive(v):
        return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])

    found = 0
    while found < 20:
        p = tuple(rng.uniform(-5.0e5, 5.0e5) for _ in range(3))
        q = (p[1], p[2], p[0])
        o = (0.0, 0.0, 0.0)
        if math.dist(p, o) != math.dist(q, o) \
                or 1.0 / (1.0 + naive(p)) == 1.0 / (1.0 + naive(q)):
            continue
        found += 1
        near, far = (p, q) if naive(p) < naive(q) else (q, p)
        hi.SetTranslateXYZ(*near)       # the naive root's pick
        lo.SetTranslateXYZ(*far)
        ships = [player, hi, lo]
        _kw()["max_count"] = 2
        try:
            got, want = _native(player, ships)
            assert got == want
        finally:
            _kw()["max_count"] = 6
        assert got == frozenset({id(player), id(lo)})


def test_k4_player_outside_the_list_in_another_set(pool):
    """The player not in the scan, in a set no scanned ship is in: its frame
    is resolved this step too (same system, other region). Out of the
    roster means a set outside the manager (Task B2: every managed set's
    ships are in it)."""
    sets, _every = pool
    loose = SetClass()
    loose.SetName("K4SysA2")                 # mapped, never in the manager
    region_hooks.mark_mapped(loose)
    player = _ship(None, "OPlayer", at=(-1000.5, 20.25, -3.0))
    loose.AddObjectToSet(player, "OPlayer")
    near = _ship(sets["K4SysA1"], "ONear", at=(1.0, 0.0, 0.0))
    far = _ship(sets["K4SysA1"], "OFar", at=(400.0, 0.0, 0.0))
    other = _ship(sets["K4SysB1"], "OOther", at=(1.0, 0.0, 0.0))
    ships = [far, other, near]
    _kw()["max_count"] = 3
    try:
        got, want = _native(player, ships)
        assert got == want
    finally:
        _kw()["max_count"] = 6
    assert got == frozenset({id(player), id(near), id(far)})


def test_k4_cross_frame_gets_no_proximity(pool):
    sets, _every = pool
    player = _ship(sets["K4SysA1"], "XPlayer", at=(10.0, 0.0, 0.0))
    near_other_frame = _ship(sets["K4SysB1"], "XNear", at=(10.0, 0.0, 0.0))
    far_same_frame = _ship(sets["K4SysA1"], "XFar", at=(900.0, 0.0, 0.0))
    # Same system, other region: its anchor puts it 1000 GU off numerically
    # but this local position cancels that.
    same_system = _ship(sets["K4SysA2"], "XShift",
                        at=(-990.5, 20.25, -3.0))
    setless = _ship(None, "XSetless", at=(10.0, 0.0, 0.0))
    ships = [player, near_other_frame, far_same_frame, same_system, setless]
    _kw()["max_count"] = 3
    try:
        got, want = _native(player, ships)
    finally:
        _kw()["max_count"] = 6
    assert got == want
    assert got == frozenset({id(player), id(same_system), id(far_same_frame)})


def test_k4_no_player_size_only(pool):
    sets, every = pool
    rng = random.Random(11)
    for _ in range(50):
        ships = rng.sample(every, 30)
        for s in ships:
            _randomise(rng, s)
        got, want = _native(None, ships)
        assert got == want
        # Size only: the six largest radii (ties by id) of the ships the
        # roster held (a setless pool ship is in no set: not scanned).
        top = sorted(_scanned(), key=lambda s: (-s.GetRadius(), id(s)))[:6]
        assert got == frozenset(id(s) for s in top)


def test_k4_all_zero_radii_or_one(pool):
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "ZPlayer")
    ships = [player] + [_ship(pSet, "Z%d" % i, at=(float(i), 0.0, 0.0),
                              radius=(0.0 if i % 2 else -0.0))
                        for i in range(9)]
    player.SetRadius(-0.0)
    got, want = _native(player, ships)
    assert got == want
    assert got == frozenset([id(player)] + [id(s) for s in ships[1:6]])


@pytest.mark.parametrize("bad", ["nan radius", "inf radius", "inf position",
                                 "nan player position"])
def test_k4_nan_or_inf_is_refused_hull_only(pool, monkeypatch, bad):
    """A non-finite radius, position or score: K4 refuses (nonfinite) and
    no ship is eligible this step -- the player neither (hull only)."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "NPlayer")
    ships = [player] + [_ship(pSet, "N%d" % i, at=(float(i), 0.0, 0.0))
                        for i in range(8)]
    if bad == "nan radius":
        ships[3].SetRadius(math.nan)
    elif bad == "inf radius":
        ships[3].SetRadius(math.inf)
    elif bad == "inf position":
        ships[3].SetTranslateXYZ(math.inf, 0.0, 0.0)
    else:
        player.SetTranslateXYZ(math.nan, 0.0, 0.0)
    de.set_current({id(player)})
    _stage(ships)
    nc.k4_update(player, ships)
    assert de.current() == frozenset()
    assert _reasons() == {"nonfinite": 1}
    # Through update: the same refusal, counted again.
    assert _update_as(monkeypatch, player, ships) == frozenset()
    assert _reasons() == {"nonfinite": 2}


def test_k4_duplicate_ship_is_left_out(pool, monkeypatch):
    """A ship in the roster twice (in its set under two names): the step
    scan keeps its first entry and leaves the repeat out (scan_excluded
    duplicate); K4 decides the same set the oracle does."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "DPlayer")
    a = _ship(pSet, "DA", at=(1.0, 0.0, 0.0))
    b = _ship(pSet, "DB", at=(2.0, 0.0, 0.0))
    ships = [player, a, b]
    _stage(ships)
    pSet.AddObjectToSet(a, "DA2")
    try:
        nc.k4_update(player, ships)
        scanned = _scanned()
        assert [id(s) for s in scanned].count(id(a)) == 2
        assert de.current() == _want(player, scanned)
        assert _reasons() == {}
        assert nc.counts()["scan_excluded"]["duplicate"] == 1
        nc.clear_step()
        monkeypatch.setattr(App, "Game_GetCurrentGame",
                            lambda: _Game(player), raising=False)
        de.update(ships)
        assert de.current() == _want(player, _scanned())
    finally:
        pSet.RemoveObjectFromSet("DA2")


# The engine's select_eligible and _radius were deleted in Stage 3b Task 6
# (the oracle holds them): hasattr leaves them out.
_PATCH_TARGETS = tuple((m, n) for m, n in (
    (de, "select_eligible"), (de, "_radius"), (frames, "system_distance"),
    (frames, "offset_between"), (frames, "frame_of"),
    (frames, "containing_set"), (frames, "local_in"), (frames, "_xyz"),
    (ids, "implements"), (math, "dist"),
) if hasattr(m, n))


@pytest.mark.parametrize("module, name", _PATCH_TARGETS,
                         ids=["%s.%s" % (m.__name__, n)
                              for m, n in _PATCH_TARGETS])
def test_k4_a_patched_function_is_not_honoured(pool, monkeypatch, module,
                                                name):
    """A function K4 stands in for, patched (a pass-through spy): the
    kernel decides as before (the Appc contract), never calling it."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "PPlayer")
    ships = [player] + [_ship(pSet, "P%d" % i, at=(float(i), 0.0, 0.0))
                        for i in range(8)]
    _stage(ships)
    want = _want(player, ships)
    real = getattr(module, name)
    called = []
    monkeypatch.setattr(module, name,
                        lambda *a, **k: called.append(1) or real(*a, **k))
    nc.step_scan()          # frame_of is the doors' (the Set rows)
    del called[:]
    nc.k4_update(player, ships)
    assert de.current() == want
    assert called == []
    assert _reasons() == {}


def test_k4_instance_patch_is_not_honoured(pool):
    """An instance attribute shadowing a stood-in method (GetRadius) is not
    obeyed: K4 reads the row's radius (the Appc contract)."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "IPlayer")
    a = _ship(pSet, "IA", at=(1.0, 0.0, 0.0))
    ships = [player, a]
    want = _want(player, ships)
    a.GetRadius = lambda: 99.0
    assert _native(player, ships)[0] == want
    assert _reasons() == {}


def test_k4_player_without_row_is_refused_hull_only(pool):
    """A player the mirror cannot name: refused (`player`), no ship
    eligible."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    a = _ship(pSet, "RA", at=(1.0, 0.0, 0.0))

    class _Fake:
        def GetRadius(self):
            return 1.0

    de.set_current({id(a)})
    _stage([a])
    nc.k4_update(_Fake(), [a])
    assert de.current() == frozenset()
    assert _reasons() == {"player": 1}


def test_frame_follows_the_reset_cache_door(pool, _anchors):
    """A region's anchor moved under the resolver reaches K4 through the
    door that re-pushes every set's frame (resolve.reset_cache; Stage 11+12
    Task A3, ruling 9): the next step uses it."""
    anchors = _anchors
    sets, _every = pool
    player = _ship(sets["K4SysA1"], "FPlayer", at=(0.0, 0.0, 0.0))
    # In region A2: 1000.5 GU east of the player at the first anchors.
    a2 = _ship(sets["K4SysA2"], "FA2", at=(0.0, 0.0, 0.0))
    local = _ship(sets["K4SysA1"], "FLocal", at=(500.0, 0.0, 0.0))
    ships = [player, a2, local]
    _kw()["max_count"] = 2
    try:
        _stage(ships)
        nc.step_scan()
        assert _native(player, ships)[0] == frozenset({id(player),
                                                       id(local)})
        # Region A2's anchor moves right next to the player: once the
        # resolver's index is dropped, the next step must use it.
        anchors["K4SysA2"] = ("K4SysA", (3.0, 0.0, 0.0))
        resolve.reset_cache()
        _stage(ships)
        nc.step_scan()
        got, want = _native(player, ships)
        assert got == want
        assert got == frozenset({id(player), id(a2)})
        # And A2 leaves the system: no proximity credit at all.
        anchors["K4SysA2"] = ("K4SysOther", (3.0, 0.0, 0.0))
        resolve.reset_cache()
        _stage(ships)
        nc.step_scan()
        got, want = _native(player, ships)
        assert got == want
        assert got == frozenset({id(player), id(local)})
    finally:
        _kw()["max_count"] = 6


def test_k4_frames_a_set_outside_the_set_manager(pool):
    """K3 / K4 do NOT check set-manager membership (Stage 11+12 Task A3 fix
    round 1, like for like): the deleted per-step table framed every set in
    play through frames.frame_of with no manager filter, so a mapped set
    outside the manager is still compared, and proximity across it is
    credited as the oracle gives it. Since Task B2 no ship of such a set is
    in the scan (the roster is the manager's sets): the player is the one
    there."""
    sets, _every = pool
    loose = SetClass()
    loose.SetName("K4SysA2")                 # mapped, never in the manager
    region_hooks.mark_mapped(loose)
    assert all(s is not loose for s in App.g_kSetManager._sets.values())
    player = _ship(None, "LPlayer", at=(-1000.0, 20.25, -3.0))
    loose.AddObjectToSet(player, "LPlayer")
    near = _ship(sets["K4SysA1"], "LNear", at=(0.0, 0.0, 0.0))  # ~0.5 GU
    far = _ship(sets["K4SysA1"], "LFar", at=(500.0, 0.0, 0.0))
    ships = [near, far]
    _kw()["max_count"] = 2
    try:
        got, want = _native(player, ships)
    finally:
        _kw()["max_count"] = 6
    assert got == want
    assert got == frozenset({id(player), id(near)})


def test_step_scan_returns_the_sets_in_play(pool):
    sets, _every = pool
    a = _ship(sets["K4SysA1"], "SA")
    b = _ship(sets["K4SysB1"], "SB")
    c = _ship(None, "SC")
    _stage([a, b, c])
    st = nc.step_scan()
    assert st.ok
    assert [id(s) for s in st.ships] == [id(a), id(b)]
    assert st.sets == [handle_of(sets["K4SysA1"]),
                       handle_of(sets["K4SysB1"])]


def test_update_dispatches_to_k4_and_host_step_scans(pool, monkeypatch):
    sets, _every = pool
    pSet = sets["K4SysA1"]
    ships = [_ship(pSet, "U%d" % i, at=(float(i), 0.0, 0.0))
             for i in range(8)]
    _stage(ships)
    before = nc.counts()["k4_runs"]
    de.update(ships)
    assert nc.counts()["k4_runs"] == before + 1
    assert de.current() == _want(None, ships)
    calls = []
    real = nc.step_scan
    monkeypatch.setattr(nc, "step_scan",
                        lambda: calls.append(1) or real())
    nc.clear_step()
    scans = _h.test_part_resolve_sites()["step_scan"]
    host_loop._advance_combat(ships, 1.0 / 60.0, push_render_data=False)
    assert calls == [1]
    # K4 used the host's scan: the C driver took none of its own (its
    # scans are not the spy's: the driver calls the C scan directly).
    assert _h.test_part_resolve_sites()["step_scan"] == scans + 1
    assert nc.counts()["k4_runs"] == before + 2


# ── THE K4 STEP's order (CC-5; the driver is C since T20 slice 20-I2b) ─────
#
# Each pin is a by-name spy on the real Python callout
# (damage_eligibility.set_current), gated on a C counter, or a C call-site
# counter's delta (test_part_resolve_sites()["step_scan"]: the driver's
# scans).

class _Rowless:
    """A player the mirror cannot name (no row)."""

    def GetRadius(self):
        return 1.0


def _marked_four(pool):
    sets, _every = pool
    pSet = sets["K4SysA1"]
    ships = [_ship(pSet, "M%d" % i, at=(float(i), 0.0, 0.0))
             for i in range(4)]
    _stage(ships)
    nc.k4_update(ships[0], ships)
    marked = _h.test_k4_marked()
    assert len(marked) == 4, marked
    return ships, marked


def test_k4_stores_the_verdict_before_it_marks_the_rows(pool, monkeypatch):
    """set_current (by name) comes BEFORE the rows are marked: inside it the
    marks are still the last verdict's. The spy sees only K4's own call
    (gated on the kernel's run counter)."""
    ships, first = _marked_four(pool)
    seen = []
    real = de.set_current
    runs = _h.combat_k4_counts()["k4_runs"]

    def spy(ids):
        if _h.combat_k4_counts()["k4_runs"] > runs:
            seen.append((_h.test_k4_marked(), frozenset(ids)))
        return real(ids)
    monkeypatch.setattr(de, "set_current", spy)
    _stage(ships[:2])
    nc.k4_update(ships[0], ships[:2])
    assert seen == [(first, frozenset(id(s) for s in ships[:2]))], seen
    assert _h.test_k4_marked() == [nc._h.handle_of(s) for s in ships[:2]]


def test_k4_refusal_stores_the_empty_set_before_it_clears_the_marks(
        pool, monkeypatch):
    """A driver refusal (`player`): the empty set is stored (by name) BEFORE
    the marks are cleared. The spy is gated on the driver's own refusal
    counter."""
    ships, first = _marked_four(pool)
    seen = []
    real = de.set_current
    refused = _h.combat_step_driver_counts()["k4_refusals"]["player"]

    def spy(ids):
        if _h.combat_step_driver_counts()["k4_refusals"]["player"] > refused:
            seen.append((_h.test_k4_marked(), frozenset(ids)))
        return real(ids)
    monkeypatch.setattr(de, "set_current", spy)
    nc.k4_update(_Rowless(), ships)
    assert seen == [(first, frozenset())], seen
    assert _h.test_k4_marked() == []


def test_k4_reads_its_constants_only_past_the_player_checks(pool,
                                                            monkeypatch):
    """damage_eligibility's constants are read at each call, by name, and
    only once the player is decided: a refusal never reads them (no
    TypeError for a bad one), a decided step does."""
    sets, _every = pool
    a = _ship(sets["K4SysA1"], "CA", at=(1.0, 0.0, 0.0))
    _stage([a])
    monkeypatch.setattr(de, "PROX_WEIGHT", "not a number")
    nc.k4_update(_Rowless(), [a])
    assert _reasons() == {"player": 1}
    with pytest.raises(TypeError, match="weights plain numbers"):
        nc.k4_update(a, [a])


def test_k4_reuses_a_fresh_scan_once_then_takes_its_own(pool):
    """The scan reuse rule: the host's scan (fresh) is K4's, then marked
    used; the next K4 call takes its own (a scan of the same held read)."""
    sets, _every = pool
    ships = [_ship(sets["K4SysA1"], "Q%d" % i, at=(float(i), 0.0, 0.0))
             for i in range(3)]
    _stage(ships)
    st = nc.step_scan()
    at = _h.test_part_resolve_sites()["step_scan"]
    nc.k4_update(None, ships)
    assert _h.test_part_resolve_sites()["step_scan"] == at
    assert st.k4_fresh is False
    assert _h.test_step_state()["step"] is st
    nc.k4_update(None, ships)
    assert _h.test_part_resolve_sites()["step_scan"] == at + 1
    again = _h.test_step_state()["step"]
    assert again is not st and again.ships is st.ships
    assert again.k4_fresh is False


def _log_then_set(monkeypatch, gate):
    """Observe THE ONCE TABLE (C; its TEST-ONLY observer, at a `k4_refusal`
    line) and spy damage_eligibility.set_current by name, each gated on
    `gate()` having moved: the order they ran in."""
    from tests.helpers import once_log
    order = []
    start = gate()
    real_set = de.set_current

    def log_once(key, message):
        if key[0] == "k4_refusal" and gate() > start:
            order.append(("log", key[1]))

    def set_current(ids):
        if gate() > start:
            order.append(("set", frozenset(ids)))
        return real_set(ids)
    once_log.observe(monkeypatch, log_once)
    monkeypatch.setattr(de, "set_current", set_current)
    return order


def test_k4_driver_refusal_logs_before_it_stores_the_empty_set(
        pool, monkeypatch):
    """CC-5 (THE K4 STEP, fix round 1): a driver refusal (`player`) logs its
    line BEFORE the empty set is stored. Gated on the driver's own refusal
    counter."""
    sets, _every = pool
    a = _ship(sets["K4SysA1"], "LA", at=(1.0, 0.0, 0.0))
    _stage([a])
    order = _log_then_set(
        monkeypatch,
        lambda: _h.combat_step_driver_counts()["k4_refusals"]["player"])
    nc.k4_update(_Rowless(), [a])
    assert order == [("log", "player"), ("set", frozenset())], order


def test_k4_kernel_refusal_logs_before_it_stores_the_empty_set(
        pool, monkeypatch):
    """CC-5 (THE K4 STEP, fix round 1): the kernel's refusal counted for the
    first time (`nonfinite`) logs its line BEFORE the empty set is stored.
    Gated on the kernel's run counter."""
    sets, _every = pool
    pSet = sets["K4SysA1"]
    player = _ship(pSet, "KPlayer")
    ships = [player] + [_ship(pSet, "K%d" % i, at=(float(i), 0.0, 0.0))
                        for i in range(3)]
    ships[2].SetRadius(math.nan)
    _stage(ships)
    order = _log_then_set(monkeypatch,
                          lambda: _h.combat_k4_counts()["k4_runs"])
    nc.k4_update(player, ships)
    assert order == [("log", "nonfinite"), ("set", frozenset())], order
