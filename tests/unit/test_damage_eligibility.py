"""Per-frame eligibility: player always included; remaining slots filled by a
proximity+size score; capped at max_count. Deterministic for fixed inputs.

The selection is the native K4 kernel's since native App layer Stage 3b
(native_combat.k4_update over the step's ship scan, the Ships roster: every
ShipClass of every managed set). Its rules are pinned here on the kernel
itself, with real ships in sets of their own (the set manager holds only
this test's sets while it runs); K4's frozen Python oracle, which these
tests pinned until hygiene slice 2.6, is recorded
(tests/unit/test_native_k4_eligibility.py,
tests/fixtures/k4_eligibility_vectors.json.gz) and deleted.
"""
import pytest

import App
from engine.appc import damage_eligibility as de
from engine.appc import native_combat as nc
from engine.appc.ships import ShipClass


_DEFAULT_SET = None


def _default_set():
    """This test's one plain set (in the manager), where a ship goes when
    the test names none: distance scoring is then a raw Euclidean distance
    (same set -> offset (0, 0, 0))."""
    global _DEFAULT_SET
    if _DEFAULT_SET is None:
        _DEFAULT_SET = App.SetClass_Create()
        App.g_kSetManager.AddSet(_DEFAULT_SET, "EligibilityDefault")
    return _DEFAULT_SET


_N = [0]


def _Ship(pos=(0.0, 0.0, 0.0), radius=1.0, pSet=None):
    """A real ship at `pos` with `radius`, in `pSet` (or the default set):
    a ship of the roster K4 reads."""
    _N[0] += 1
    name = "Eligible%d" % _N[0]
    s = ShipClass()
    s.SetName(name)
    s.SetTranslateXYZ(*pos)
    s.SetRadius(radius)
    (pSet if pSet is not None else _default_set()).AddObjectToSet(s, name)
    return s


def _select(player, ships, *, max_count):
    """K4's verdict at `max_count` (the cut it reads,
    damage_eligibility.DEFAULT_MAX_ELIGIBLE), the roster being this test's
    ships."""
    stock = de.DEFAULT_MAX_ELIGIBLE
    de.DEFAULT_MAX_ELIGIBLE = max_count
    try:
        nc.clear_step()
        nc.k4_update(player, ships)
    finally:
        de.DEFAULT_MAX_ELIGIBLE = stock
    assert not any(nc.counts()["k4_refusals"].values()), nc.counts()
    return de.current()


@pytest.fixture(autouse=True)
def _clean():
    global _DEFAULT_SET
    others = dict(App.g_kSetManager._sets)
    App.g_kSetManager._sets.clear()
    _DEFAULT_SET = None
    nc.reset()
    nc.configure({})
    de.reset()
    yield
    de.reset()
    nc.clear_step()
    nc.reset()
    _DEFAULT_SET = None
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets.update(others)


def test_player_always_eligible_even_if_far_and_small():
    player = _Ship(pos=(1000.0, 0.0, 0.0), radius=0.1)
    near_big = _Ship(pos=(1.0, 0.0, 0.0), radius=50.0)
    ids = _select(player, [player, near_big], max_count=1)
    assert id(player) in ids
    assert id(near_big) not in ids


def test_cap_respected():
    player = _Ship()
    others = [_Ship(pos=(float(i), 0.0, 0.0), radius=1.0) for i in range(1, 10)]
    ids = _select(player, [player] + others, max_count=4)
    assert len(ids) == 4
    assert id(player) in ids


def test_nearest_preferred_for_equal_size():
    player = _Ship(pos=(0.0, 0.0, 0.0))
    near = _Ship(pos=(2.0, 0.0, 0.0), radius=1.0)
    far = _Ship(pos=(500.0, 0.0, 0.0), radius=1.0)
    ids = _select(player, [player, near, far], max_count=2)
    assert id(near) in ids
    assert id(far) not in ids


def test_largest_preferred_for_equal_distance():
    player = _Ship(pos=(0.0, 0.0, 0.0))
    big = _Ship(pos=(10.0, 0.0, 0.0), radius=80.0)
    small = _Ship(pos=(10.0, 0.0, 0.0), radius=1.0)
    ids = _select(player, [player, big, small], max_count=2)
    assert id(big) in ids
    assert id(small) not in ids


def test_select_without_player_uses_size_only():
    big = _Ship(pos=(999.0, 0.0, 0.0), radius=50.0)
    small = _Ship(pos=(0.0, 0.0, 0.0), radius=1.0)
    ids = _select(None, [big, small], max_count=1)
    assert id(big) in ids
    assert id(small) not in ids


def test_is_eligible_reads_current_set():
    s = _Ship()
    assert de.is_eligible(s) is False
    de.set_current(frozenset({id(s)}))
    assert de.is_eligible(s) is True
    de.reset()
    assert de.is_eligible(s) is False


def test_player_always_wins_over_zero_cap():
    # Degenerate max_count=0: player-always (spec §4) overrides the cap.
    player = _Ship()
    other = _Ship(pos=(1.0, 0.0, 0.0))
    ids = _select(player, [player, other], max_count=0)
    assert ids == frozenset({id(player)})


def test_all_zero_radii_no_divide_by_zero():
    player = _Ship(radius=0.0)
    other = _Ship(pos=(1.0, 0.0, 0.0), radius=0.0)
    ids = _select(player, [player, other], max_count=2)
    assert id(player) in ids and id(other) in ids


def test_empty_ship_list_returns_player_only():
    player = _Ship()
    assert _select(player, [], max_count=4) == frozenset({id(player)})


def test_update_falls_back_when_no_game(monkeypatch):
    # update() must be exception/absence safe: no current game ->
    # player=None -> size-only selection, no raise. (No game is a None
    # game: a deleted App.Game_GetCurrentGame is answered by the App
    # module's stub, whose stub player has no mirror row, which K4 refuses,
    # hull only: test_native_k4_eligibility's
    # test_k4_player_without_row_is_refused_hull_only.)
    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: None,
                        raising=False)
    big = _Ship(pos=(0.0, 0.0, 0.0), radius=50.0)
    small = _Ship(pos=(1.0, 0.0, 0.0), radius=1.0)
    de.update([big, small])
    assert id(big) in de.current()


def test_update_resolves_player_and_refreshes(monkeypatch):
    player = _Ship(pos=(0.0, 0.0, 0.0), radius=1.0)
    other = _Ship(pos=(1.0, 0.0, 0.0), radius=1.0)

    class _Game:
        def GetPlayer(self):
            return player

    monkeypatch.setattr(App, "Game_GetCurrentGame", lambda: _Game(), raising=False)
    de.update([player, other])
    assert de.is_eligible(player) is True
    assert id(other) in de.current()


# ── frame-aware proximity (system-frames spec §1) ───────────────────────────
# Two regions of one star system share a frame; an unrelated plain set (e.g.
# QuickBattle) does not. A ship in another frame must score on size alone --
# no proximity credit, however close its raw local numbers look.

def test_a_ship_in_another_frame_gets_no_proximity_credit():
    from engine.appc.sets import SetClass_Create
    from tests.helpers.mapped_regions import load_region

    ona1 = load_region("Ona", "Ona1")
    qb = SetClass_Create()
    App.g_kSetManager.AddSet(qb, "QuickBattle")
    try:
        player = _Ship(pos=(0.0, 0.0, 0.0), pSet=ona1)
        # Equal size (radius=10 on both), so the contest is decided purely by
        # the proximity term. near_other's RAW local numbers put it far
        # closer to the player than near_same -- a raw (frame-blind) distance
        # compare would wrongly prefer it. Frame-aware scoring must instead
        # give it ZERO proximity credit (different frame from the player) and
        # pick near_same, the one actually near in the player's own frame.
        far_in_frame = _Ship(pos=(100.0, 0.0, 0.0), radius=10.0, pSet=ona1)
        near_raw_only = _Ship(pos=(1.0, 0.0, 0.0), radius=10.0, pSet=qb)
        # Player-always claims one slot (spec §4); max_count=2 leaves exactly
        # one contested slot.
        ids = _select(player, [near_raw_only, far_in_frame], max_count=2)
        assert ids == frozenset({id(player), id(far_in_frame)})
    finally:
        # load_region() and AddSet() above register into the shared set
        # manager; this test owns cleaning that up (see
        # tests/conftest.py:_reset_leakable_engine_globals, which deliberately
        # leaves g_kSetManager._sets alone for module-scoped fixtures).
        App.g_kSetManager._sets.clear()
