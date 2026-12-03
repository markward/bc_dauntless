"""tools/render_ab_compare.py: pure image and contact compare on synthetic
inputs (render-thread plan Task 8). No PNG, git, subprocess or engine."""
from tools.render_ab_compare import (Raster, compare_contacts, compare_image,
                                     compare_scene, exit_code, format_report,
                                     SceneResult)


MARK = (99, 99, 99, 255)


def _raster(w, h, fill=(10, 20, 30, 255), poke=None, uniform=False):
    """A w x h RGBA raster of `fill`, its last pixel MARK unless `uniform`
    (a single-colour frame is a capture failure, not a picture); `poke` =
    {(x, y): rgba} overrides."""
    px = bytearray(bytes(fill) * (w * h))
    pokes = {} if uniform or not w * h else {(w - 1, h - 1): MARK}
    pokes.update(poke or {})
    for (x, y), rgba in pokes.items():
        i = (y * w + x) * 4
        px[i:i + 4] = bytes(rgba)
    return Raster(w, h, bytes(px))


def test_identical_images():
    d = compare_image(120, _raster(4, 3), _raster(4, 3))
    assert d.status == "identical"
    assert d.first is None and d.differing == 0


def test_one_pixel_off_names_the_first_pixel_and_both_rgba():
    head = _raster(4, 3, poke={(2, 1): (10, 21, 30, 255)})
    d = compare_image(120, _raster(4, 3), head)
    assert d.status == "differs"
    assert (d.first.x, d.first.y) == (2, 1)
    assert d.first.base == (10, 20, 30, 255)
    assert d.first.head == (10, 21, 30, 255)
    assert d.differing == 1 and d.max_delta == 1
    assert [(p.x, p.y) for p in d.pixels] == [(2, 1)]


def test_first_pixel_is_in_row_order():
    head = _raster(4, 3, poke={(3, 0): (0, 0, 0, 255), (0, 2): (0, 0, 0, 255)})
    d = compare_image(1, _raster(4, 3), head)
    assert (d.first.x, d.first.y) == (3, 0)
    assert d.differing == 2


def test_size_mismatch():
    d = compare_image(120, _raster(4, 3), _raster(3, 4))
    assert d.status == "size mismatch"
    assert (d.base_size, d.head_size) == ((4, 3), (3, 4))


def test_tolerance_pass_still_reports_every_differing_pixel():
    head = _raster(4, 3, poke={(0, 0): (12, 20, 30, 255),
                               (1, 2): (10, 18, 30, 255)})
    d = compare_image(5, _raster(4, 3), head, tolerance=2)
    assert d.status == "within tolerance"
    assert d.differing == 2 and d.over_tolerance == 0
    assert [(p.x, p.y) for p in d.pixels] == [(0, 0), (1, 2)]


def test_tolerance_fail_names_the_first_pixel_over_it():
    head = _raster(4, 3, poke={(0, 0): (12, 20, 30, 255),
                               (3, 1): (10, 20, 40, 255)})
    d = compare_image(5, _raster(4, 3), head, tolerance=2)
    assert d.status == "differs"
    assert d.over_tolerance == 1 and d.max_delta == 10
    assert (d.first.x, d.first.y) == (0, 0)
    assert (d.first_over.x, d.first_over.y) == (3, 1)


def test_missing_frame_on_either_side():
    assert compare_image(9, None, _raster(2, 2)).status == "missing in base"
    assert compare_image(9, _raster(2, 2), None).status == "missing in HEAD"


def _rec(i):
    return {"point": [float(i), 0.0, 0.0], "radius": 1.5, "rel_speed": 2.0}


def test_identical_contacts():
    s = {3: {"minors": [_rec(1), _rec(2)]}, 7: {"rockfield": [_rec(3)]}}
    d = compare_contacts(s, {3: {"minors": [_rec(1), _rec(2)]},
                             7: {"rockfield": [_rec(3)]}})
    assert d.status == "identical"
    assert d.first is None
    assert (d.base_total, d.head_total) == (3, 3)


def test_an_empty_frame_equals_an_absent_one():
    d = compare_contacts({3: {"minors": []}}, {})
    assert d.status == "identical"


def test_reordered_contacts_differ_but_are_named_ordering_only():
    d = compare_contacts({3: {"minors": [_rec(1), _rec(2)]}},
                         {3: {"minors": [_rec(2), _rec(1)]}})
    assert d.status == "ordering only"
    assert d.ordering == [(3, "minors")]
    assert d.first == {"frame": 3, "stream": "minors", "index": 0,
                       "base": _rec(1), "head": _rec(2), "kind": "ordering"}
    assert exit_code([compare_scene("s", {}, {}, {3: {"minors": [_rec(1), _rec(2)]}},
                                    {3: {"minors": [_rec(2), _rec(1)]}})]) != 0


def test_changed_contact_names_frame_index_and_both_records():
    base = {3: {"minors": [_rec(1)]}, 5: {"rockfield": [_rec(1), _rec(2)]}}
    head = {3: {"minors": [_rec(1)]}, 5: {"rockfield": [_rec(1), _rec(9)]}}
    d = compare_contacts(base, head)
    assert d.status == "differs"
    assert d.first == {"frame": 5, "stream": "rockfield", "index": 1,
                       "base": _rec(2), "head": _rec(9), "kind": "content"}


def test_a_contact_only_one_side_drained():
    d = compare_contacts({4: {"minors": [_rec(1)]}}, {})
    assert d.status == "differs"
    assert d.first["index"] == 0
    assert d.first["base"] == _rec(1) and d.first["head"] is None


def test_scene_with_a_missing_frame_differs():
    r = compare_scene("vesuvi", {60: _raster(2, 2), 120: _raster(2, 2)},
                      {60: _raster(2, 2)}, {}, {})
    assert r.status == "differs"
    assert [i.status for i in r.images] == ["identical", "missing in HEAD"]
    assert exit_code([r]) == 1


def test_scene_expected_frames_catch_a_frame_neither_side_wrote():
    r = compare_scene("s", {}, {}, {}, {}, frames=[30])
    assert r.status == "differs"
    assert r.images[0].status == "missing in both"


def test_scene_status_and_exit_codes():
    same = compare_scene("a", {1: _raster(2, 2)}, {1: _raster(2, 2)}, {}, {})
    assert same.status == "identical"
    tol = compare_scene("b", {1: _raster(2, 2)},
                        {1: _raster(2, 2, poke={(0, 0): (11, 20, 30, 255)})},
                        {}, {}, tolerance=1)
    assert tol.status == "within tolerance"
    unsupported = SceneResult("c", "unsupported", reason="no CEF headless")
    error = SceneResult("d", "error", error="Traceback", side="base")
    assert exit_code([same, tol, unsupported]) == 0
    assert exit_code([same, error]) == 2


def test_report_names_first_pixel_first_contact_and_unsupported():
    img = compare_scene(
        "combat", {120: _raster(4, 3)},
        {120: _raster(4, 3, poke={(2, 1): (10, 21, 30, 255)})},
        {7: {"rockfield": [_rec(1)]}}, {7: {"rockfield": [_rec(2)]}})
    text = format_report([img, SceneResult("pause", "unsupported",
                                           reason="CEF needs the binary")])
    assert "combat: differs" in text
    assert "frame 120" in text and "(2, 1)" in text
    assert "(10, 20, 30, 255)" in text and "(10, 21, 30, 255)" in text
    assert "frame 7" in text and "rockfield[0]" in text
    assert "pause: UNSUPPORTED" in text and "CEF needs the binary" in text


def test_report_names_ordering_only_separately():
    r = compare_scene("rocks", {}, {}, {3: {"minors": [_rec(1), _rec(2)]}},
                      {3: {"minors": [_rec(2), _rec(1)]}})
    text = format_report([r])
    assert "rocks: ordering only" in text
    assert "ordering-only" in text and "frame 3 (minors)" in text


# --- tools/render_ab.py's pure helpers (no git, build or launch) -------------

def test_clock_patch_leaves_out_test_files():
    from tools import render_ab
    names = ["engine/host_loop.py", "native/src/renderer/render_clock.cc",
             "native/tests/renderer/render_clock_test.cc",
             "native/tests/renderer/CMakeLists.txt",
             "tests/host/test_fixed_clock_env.py"]
    assert render_ab.clock_patch_paths(names) == [
        "engine/host_loop.py", "native/src/renderer/render_clock.cc"]


def test_every_scene_is_runnable_or_says_why_not():
    from tools import render_ab
    names = [s.name for s in render_ab.SCENES]
    assert len(names) == len(set(names))
    for s in render_ab.SCENES:
        if s.unsupported:
            continue
        assert s.mission and s.captures
        assert max(s.captures) < s.frames, s.name
        assert all(f < s.frames for f, _a in s.actions), s.name


def test_ab_env_pins_the_clock_inline_headless_and_the_scene(tmp_path):
    from tools import render_ab
    s = render_ab.Scene("x", "m", frames=3, captures=(1,),
                        actions=((0, "exterior"),),
                        env=(("DAUNTLESS_COMBAT_SHIPS", "16"),))
    env = render_ab.ab_env(s, tmp_path)
    assert env["DAUNTLESS_FIXED_CLOCK_STEP"] == "0.016666666666666666"
    assert env["DAUNTLESS_RENDER_INLINE"] == "1"
    assert env["OPEN_STBC_HOST_HEADLESS"] == "1"
    assert env["DAUNTLESS_COMBAT_SHIPS"] == "16"
    assert env["RENDER_AB_OUT"] == str(tmp_path)
    import json
    spec = json.loads(env["RENDER_AB_SCENE"])
    assert spec == {"mission": "m", "frames": 3, "captures": [1],
                    "actions": [[0, "exterior"]], "developer": False}


def test_load_side_decodes_pngs_and_int_frame_keys(tmp_path):
    import json
    from PIL import Image
    from tools import render_ab
    Image.new("RGBA", (3, 2), (1, 2, 3, 255)).save(tmp_path / "frame_00120.png")
    (tmp_path / "contacts.json").write_text(json.dumps(
        {"7": {"minors": [_rec(1)]}}))
    images, contacts = render_ab.load_side(tmp_path)
    assert images == {120: _raster(3, 2, fill=(1, 2, 3, 255), uniform=True)}
    assert contacts == {7: {"minors": [_rec(1)]}}


# --- sanity gates: an empty-vs-empty capture is not a pass (review fix 1) ----

def test_every_image_counts_its_distinct_colours():
    d = compare_image(1, _raster(4, 3), _raster(4, 3, poke={(0, 0): (1, 1, 1, 255)}))
    assert (d.distinct_base, d.distinct_head) == (2, 3)


def test_uniform_frames_on_both_sides_are_a_capture_failure():
    d = compare_image(120, _raster(4, 3, uniform=True),
                      _raster(4, 3, uniform=True))
    assert d.status == "uniform"
    assert (d.distinct_base, d.distinct_head) == (1, 1)
    r = compare_scene("vesuvi", {120: _raster(4, 3, uniform=True)},
                      {120: _raster(4, 3, uniform=True)}, {}, {})
    assert r.status == "no signal"
    assert exit_code([r]) == 2
    text = format_report([r])
    assert "vesuvi: NO SIGNAL" in text
    assert "frame 120" in text and "uniform" in text


def test_uniform_on_one_side_only_is_a_difference():
    d = compare_image(1, _raster(4, 3, uniform=True), _raster(4, 3))
    assert d.status == "differs"


def test_zero_size_images_are_rejected():
    d = compare_image(7, Raster(0, 0, b""), Raster(0, 0, b""))
    assert d.status == "empty image"
    r = compare_scene("s", {7: Raster(0, 0, b"")}, {7: Raster(0, 0, b"")},
                      {}, {})
    assert r.status == "no signal"
    assert exit_code([r]) == 2


def test_expect_contacts_makes_empty_vs_empty_an_error():
    plain = compare_scene("rocks", {1: _raster(2, 2)}, {1: _raster(2, 2)},
                          {}, {})
    assert plain.status == "identical"
    r = compare_scene("rocks", {1: _raster(2, 2)}, {1: _raster(2, 2)},
                      {}, {3: {"minors": []}}, expect_contacts=True)
    assert r.status == "no signal"
    assert exit_code([r]) == 2
    text = format_report([r])
    assert "rocks: NO SIGNAL" in text and "no contacts" in text


def test_expect_contacts_with_contacts_passes():
    s = {3: {"minors": [_rec(1)]}}
    r = compare_scene("rocks", {1: _raster(2, 2)}, {1: _raster(2, 2)},
                      s, {3: {"minors": [_rec(1)]}}, expect_contacts=True)
    assert r.status == "identical"


def test_report_prints_distinct_colours_for_every_frame():
    r = compare_scene("a", {1: _raster(4, 3)}, {1: _raster(4, 3)}, {}, {})
    assert "image frame 1: identical, distinct colours base 2 HEAD 2" \
        in format_report([r])


def test_the_rock_scene_expects_contacts():
    from tools import render_ab
    by_name = {s.name: s for s in render_ab.SCENES}
    assert by_name["rock_field"].expect_contacts


def test_run_side_clears_a_stale_output_dir(monkeypatch, tmp_path):
    import subprocess
    from tools import render_ab
    out = tmp_path / "base" / "x"
    out.mkdir(parents=True)
    (out / "frame_00001.png").write_bytes(b"stale")

    class _Proc:
        returncode = 0
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Proc())
    monkeypatch.setattr(render_ab.gside, "child_env", lambda env, d: {})
    render_ab.run_side(tmp_path, render_ab.Scene("x", "m", frames=2,
                                                 captures=(1,)), out)
    assert not (out / "frame_00001.png").exists()


def _stale_build(tree, generated):
    b = tree / "build"
    (b / "_deps/pybind11-subbuild").mkdir(parents=True)
    (b / "CMakeCache.txt").write_text(
        "CMAKE_GENERATOR:INTERNAL=Unix Makefiles\n")
    if generated:
        (b / "Makefile").write_text("all:\n")
    return b


def test_a_base_build_whose_configure_never_finished_is_removed(tmp_path):
    from tools import render_ab
    b = _stale_build(tmp_path, generated=False)
    assert render_ab.drop_failed_configure(tmp_path) is True
    assert not b.exists()


def test_a_configured_base_build_is_kept(tmp_path):
    from tools import render_ab
    b = _stale_build(tmp_path, generated=True)
    assert render_ab.drop_failed_configure(tmp_path) is False
    assert (b / "CMakeCache.txt").is_file()


def test_no_base_build_is_nothing_to_drop(tmp_path):
    from tools import render_ab
    assert render_ab.drop_failed_configure(tmp_path) is False


def test_an_unknown_generator_build_is_kept(tmp_path):
    """Xcode (or any generator not in the table) writes neither Makefile nor
    build.ninja: no way to tell, so a good build is never deleted."""
    from tools import render_ab
    b = tmp_path / "build"
    b.mkdir()
    (b / "CMakeCache.txt").write_text("CMAKE_GENERATOR:INTERNAL=Xcode\n")
    assert render_ab.drop_failed_configure(tmp_path) is False
    (b / "CMakeCache.txt").write_text("CMAKE_BUILD_TYPE:STRING=Debug\n")
    assert render_ab.drop_failed_configure(tmp_path) is False
    assert (b / "CMakeCache.txt").is_file()


def test_ninja_build_kept_with_build_ninja_dropped_without(tmp_path):
    from tools import render_ab
    b = tmp_path / "build"
    b.mkdir()
    (b / "CMakeCache.txt").write_text("CMAKE_GENERATOR:INTERNAL=Ninja\n")
    (b / "build.ninja").write_text("")
    assert render_ab.drop_failed_configure(tmp_path) is False
    (b / "build.ninja").unlink()
    assert render_ab.drop_failed_configure(tmp_path) is True
    assert not b.exists()


def test_a_symlinked_build_is_left_alone(tmp_path):
    from tools import render_ab
    real = tmp_path / "elsewhere"
    real.mkdir()
    (real / "CMakeCache.txt").write_text(
        "CMAKE_GENERATOR:INTERNAL=Unix Makefiles\n")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "build").symlink_to(real)
    assert render_ab.drop_failed_configure(tree) is False
    assert (real / "CMakeCache.txt").is_file()
