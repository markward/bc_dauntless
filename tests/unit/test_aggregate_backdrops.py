"""Tests for engine.appc.backdrops.aggregate_for_renderer."""
import pytest

from tests.helpers import bc_assets

GAME_DATA = bc_assets.GAME_ROOT / "data"


def test_aggregate_returns_empty_for_none():
    from engine.appc.backdrops import aggregate_for_renderer
    assert aggregate_for_renderer(None, bc_assets.GAME_ROOT) == []


def test_aggregate_returns_empty_for_set_with_no_backdrops():
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    assert aggregate_for_renderer(pSet, bc_assets.GAME_ROOT) == []


def test_aggregate_resolves_texture_path_against_game_dir():
    """data/stars.tga must resolve to project_root/game/data/stars.tga."""
    if not (GAME_DATA / "stars.tga").is_file():
        pytest.skip("BC assets not available")
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/stars.tga")
    pSet.AddBackdropToSet(s, "stars")

    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert len(result) == 1
    expected_abs = str((GAME_DATA / "stars.tga").resolve())
    assert result[0]["texture_path"] == expected_abs


def test_aggregate_preserves_draw_order():
    if not (GAME_DATA / "stars.tga").is_file():
        pytest.skip("BC assets not available")
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    star = App.StarSphere_Create();         star.SetTextureFileName("data/stars.tga")
    cloud1 = App.BackdropSphere_Create();   cloud1.SetTextureFileName("data/stars.tga")
    cloud2 = App.BackdropSphere_Create();   cloud2.SetTextureFileName("data/stars.tga")
    pSet.AddBackdropToSet(star, "stars")
    pSet.AddBackdropToSet(cloud1, "n1")
    pSet.AddBackdropToSet(cloud2, "n2")

    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert [r["kind"] for r in result] == ["star", "backdrop", "backdrop"]


def test_aggregate_extracts_world_rotation_from_align_to_vectors():
    if not (GAME_DATA / "stars.tga").is_file():
        pytest.skip("BC assets not available")
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    from engine.appc.math import TGPoint3

    pSet = App.SetClass_Create()
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/stars.tga")
    fwd = TGPoint3(); fwd.SetXYZ(0.185766, 0.947862, -0.258938)
    up  = TGPoint3(); up.SetXYZ(0.049825, 0.254099, 0.965894)
    s.AlignToVectors(fwd, up)
    pSet.AddBackdropToSet(s, "stars")

    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    m9 = result[0]["world_rotation"]
    assert len(m9) == 9
    # Row 1 (forward axis) must equal the AlignToVectors-normalized fwd.
    # AlignToVectors normalises; (0.186, 0.948, -0.259) is already
    # near-unit-length so we can compare directly with tolerance.
    assert m9[3] == pytest.approx(0.185766, abs=1e-4)
    assert m9[4] == pytest.approx(0.947862, abs=1e-4)
    assert m9[5] == pytest.approx(-0.258938, abs=1e-4)


def test_aggregate_drops_backdrops_with_unresolvable_texture(capsys):
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    pSet.SetName("MissingTextureSet")
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/does_not_exist.tga")
    pSet.AddBackdropToSet(s, "stars")

    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert result == []
    out = capsys.readouterr().out
    assert "MissingTextureSet" in out
    assert "data/does_not_exist.tga" in out


def test_aggregate_unresolvable_warning_fires_once_per_set(capsys):
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    pSet.SetName("RepeatSet")
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/missing.tga")
    pSet.AddBackdropToSet(s, "stars")

    aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    capsys.readouterr()  # drain first warning
    aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert capsys.readouterr().out == ""


def test_aggregate_drops_empty_texture_path_silently(capsys):
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    s = App.StarSphere_Create()
    # No SetTextureFileName called.
    pSet.AddBackdropToSet(s, "stars")

    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert result == []
    assert capsys.readouterr().out == ""


def test_aggregate_snaps_target_poly_count_to_minimum():
    if not (GAME_DATA / "stars.tga").is_file():
        pytest.skip("BC assets not available")
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/stars.tga")
    s.SetTargetPolyCount(0)
    pSet.AddBackdropToSet(s, "stars")
    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert result[0]["target_poly_count"] == 64


def test_aggregate_passes_through_tile_and_span():
    if not (GAME_DATA / "stars.tga").is_file():
        pytest.skip("BC assets not available")
    import App
    from engine.appc.backdrops import aggregate_for_renderer
    pSet = App.SetClass_Create()
    s = App.StarSphere_Create()
    s.SetTextureFileName("data/stars.tga")
    s.SetTextureHTile(22.0)
    s.SetTextureVTile(11.0)
    s.SetHorizontalSpan(0.3025)
    s.SetVerticalSpan(0.605)
    pSet.AddBackdropToSet(s, "stars")
    result = aggregate_for_renderer(pSet, bc_assets.GAME_ROOT)
    assert result[0]["h_tile"] == 22.0
    assert result[0]["v_tile"] == 11.0
    assert result[0]["h_span"] == 0.3025
    assert result[0]["v_span"] == 0.605


# ---- host_loop._aggregate_backdrops memo (Stage 11+12 Task D4) -----------

class _Sky:
    """Counts the procedural projection and lets a test pick the model."""

    def __init__(self, mp):
        from engine import host_loop
        from engine.appc import sky_projection as sp
        self.host_loop = host_loop
        self.calls = 0
        self.model = {"systems": [], "id": 1}
        self.on = True
        mp.setattr(host_loop.r, "procedural_sky_enabled", lambda: self.on)
        mp.setattr(sp, "load_sector_model", lambda: self.model)
        mp.setattr(sp, "vantage_for_set", lambda s, m: (0.0, 0.0, 0.0))

        def project(vantage, model):
            self.calls += 1
            return [{"kind": "star", "n": self.calls}]
        mp.setattr(sp, "project_sky", project)
        host_loop._backdrop_memo_clear()

    def agg(self, pSet):
        return self.host_loop._aggregate_backdrops(pSet)


@pytest.fixture
def sky(monkeypatch):
    s = _Sky(monkeypatch)
    yield s
    s.host_loop._backdrop_memo_clear()


def _named_set(name):
    import App
    pSet = App.SetClass_Create()
    pSet.SetName(name)
    return pSet


def test_memo_hit_skips_projection(sky):
    pSet = _named_set("Vesuvi6")
    first = sky.agg(pSet)
    assert sky.agg(pSet) is first
    assert sky.calls == 1


def test_toggle_change_misses(sky):
    pSet = _named_set("Vesuvi6")
    on = sky.agg(pSet)
    sky.on = False
    off = sky.agg(pSet)          # stock BC: this set's authored backdrops
    assert off == [] and off is not on
    sky.on = True
    again = sky.agg(pSet)
    assert sky.calls == 2 and again is not on and again == [
        {"kind": "star", "n": 2}]


def test_set_change_misses(sky):
    a, b = _named_set("Vesuvi6"), _named_set("Vesuvi5")
    first = sky.agg(a)
    second = sky.agg(b)
    assert sky.calls == 2 and second is not first
    assert sky.agg(a) is not first      # a single-entry memo: a went stale
    assert sky.calls == 3


def test_model_reload_misses(sky):
    pSet = _named_set("Vesuvi6")
    first = sky.agg(pSet)
    sky.model = {"systems": [], "id": 2}     # load_sector_model reloaded
    second = sky.agg(pSet)
    assert sky.calls == 2 and second is not first


def test_push_skipped_when_same_list_object(sky):
    pSet = _named_set("Vesuvi6")
    pushed = []

    class R:
        set_backdrops = staticmethod(pushed.append)

    hl = sky.host_loop
    lst = sky.agg(pSet)
    hl._push_backdrops(R, lst)
    hl._push_backdrops(R, sky.agg(pSet))
    assert len(pushed) == 1 and pushed[0] is lst
    hl._push_backdrops(R, [{"kind": "star"}])    # a different list: pushed
    assert len(pushed) == 2


def test_authored_backdrop_added_later_is_seen(sky):
    """The memo must give exactly today's backdrops: the authored branch is
    a view of a mutable set."""
    sky.on = False
    pSet = _named_set("Vesuvi6")
    assert sky.agg(pSet) == []
    s = __import__("App").StarSphere_Create()
    s.SetTextureFileName("data/stars.tga")
    pSet.AddBackdropToSet(s, "stars")
    got = sky.agg(pSet)
    expected = sky.host_loop._authored_backdrops(pSet)
    assert got == expected


def test_memo_cleared_by_reset_mission_state(sky):
    pSet = _named_set("Vesuvi6")
    first = sky.agg(pSet)
    sky.host_loop.reset_mission_state()
    assert sky.agg(pSet) is not first
