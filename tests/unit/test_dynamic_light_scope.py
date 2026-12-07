"""Which dynamic lights reach which render, and that they reach it at all.

Both halves guard a seam where a feature dies SILENTLY with every other test
still green:

* `explosion_lights` can be perfect and, if the light feed
  (`native_combat.torpedo_feed`, whose combat_torpedo_feed builds the
  explosion lights from the native table and whose
  `set_dynamic_lights_budgeted` blends them with the torpedo and emitter
  lights) drops them, no fireball ever casts. Since Stage 9+10 Task D2 that
  is reachable headlessly: the feed is called and the pushed light list
  read back (`dynamic_lights_debug`).
* `render_space_geometry` can take a `dyn_lights` parameter and, if a
  viewscreen call site passes the full list anyway, the suppression silently
  does nothing. That needs a GL context and a bridge, so it asserts on the
  source.
"""
import ast
import pathlib
import re

from tests.helpers import host_sources

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_HOST_LOOP = _ROOT / "engine" / "host_loop.py"
_NATIVE_COMBAT = _ROOT / "engine" / "appc" / "native_combat.py"


# ── explosion lights reach the frame ─────────────────────────────────────

def _calls_named(tree, name):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id == name:
                out.append(node)
            elif isinstance(fn, ast.Attribute) and fn.attr == name:
                out.append(node)
    return out


def _light_feed_calls():
    """The `set_dynamic_lights_budgeted` calls one frame of
    native_combat.torpedo_feed makes (the frame's one dynamic-light push),
    each as its arguments. The feed is native (native/src/host/
    render_feeds.h, THE TORPEDO FEED): its push is observed at the feed's
    "torpedo.lights" hook point, the spy calling the binding itself."""
    import pytest
    import _dauntless_host as _h
    from engine.appc import native_combat
    from tests.helpers import driver_hooks
    calls = []

    def spy(*args):
        calls.append(args)
        return _h.set_dynamic_lights_budgeted(*args)
    with pytest.MonkeyPatch.context() as mp:
        driver_hooks.hook(mp, "torpedo.lights", spy)
        assert native_combat.torpedo_feed(None, {}, None) is True
    return calls


def _dying_in_view(x, *, size_gu=11.0, life_s=3.0):
    """A real ship at (x, 0, 0) in the viewed set, its death's one blast
    registered."""
    import App
    from engine.appc import explosion_lights
    from tests.helpers.viewed_set import place_in_viewed_set
    ship = App.ShipClass_Create()
    place_in_viewed_set(ship)
    ship.SetTranslateXYZ(x, 0.0, 0.0)
    explosion_lights.register(ship, size_gu=size_gu, count=1, spacing_s=1.0,
                              life_s=life_s)
    return ship


def _pushed_lights():
    """The frame's dynamic lights as the light feed pushes them."""
    import _dauntless_host as _h
    from engine.appc import native_combat
    assert native_combat.torpedo_feed(None, {}, None) is True
    return _h.dynamic_lights_debug()


def test_the_light_feed_builds_explosion_lights():
    """A registered, borne blast reaches the frame's dynamic-light list
    through torpedo_feed's budgeted blend (no other light in the scene)."""
    from engine.appc import explosion_lights
    from tests.helpers.viewed_set import release_viewed_set
    explosion_lights.reset()
    try:
        _dying_in_view(5.0)
        explosion_lights.advance(0.4)
        (light,) = _pushed_lights()
        assert light[0] == (5.0, 0.0, 0.0) == light[1]   # a point light
        assert light[4] > 0.0
        explosion_lights.reset()
        assert _pushed_lights() == []
    finally:
        explosion_lights.reset()
        release_viewed_set()


def test_explosion_lights_are_concatenated_into_set_dynamic_lights():
    """The explosion group of the blend is the native table's: built by
    combat_torpedo_feed, consumed by set_dynamic_lights_budgeted, which no
    longer takes a Python explosion list."""
    src = host_sources.text()
    assert src.count("vfx::explosion_light_descriptors(") == 1
    assert re.search(r"budget_lights\(\s*g_explosion_lights_pending\.size\(\)",
                     src)
    calls = _light_feed_calls()
    assert len(calls) == 1, calls
    for args in calls:
        # (emitters, caps): the emitter feed's dicts and the four caps, no
        # explosion list (the native table's group is the binding's own).
        assert len(args) == 2, args
        assert type(args[0]) is list and len(args[1]) == 4, args


def test_explosion_lights_are_advanced_and_reset():
    """Without the advance no blast is ever borne; without the reset a ship
    that died in the previous mission keeps lighting the next one."""
    src = _HOST_LOOP.read_text(encoding="utf-8")
    assert "_explosion_lights.advance(" in src, "registry is never ticked"
    assert "_explosion_lights.reset()" in src, "registry survives a mission swap"


# ── the viewscreen suppresses every dynamic light ────────────────────────

def _render_space_geometry_calls(src):
    """Each call's full argument text, brace-matched across line breaks."""
    out = []
    for m in re.finditer(r"render_space_geometry\(", src):
        i = m.end()
        depth = 1
        while depth:
            if src[i] == "(":
                depth += 1
            elif src[i] == ")":
                depth -= 1
            i += 1
        out.append(src[m.end():i - 1])
    return out


def _draw_source():
    """The draw's translation unit (render-thread spec 6.3): the space renders
    live in render_frame.cc, reading the frame packet."""
    return host_sources.read("render_frame.cc")


def test_every_geometry_call_states_its_light_list():
    """`dyn_lights` is a required parameter precisely so no call site can
    inherit the feed by accident."""
    calls = _render_space_geometry_calls(_draw_source())
    # The lambda's own definition reads `auto render_space_geometry = [&](`,
    # which this pattern deliberately does not match -- so these are the call
    # sites only: the viewscreen feed (one call, its camera chosen on main)
    # and the main view's MSAA and plain paths.
    assert len(calls) == 3, f"expected 3 call sites, got {len(calls)}"
    for args in calls:
        assert "dyn_lights" in args or "pkt.dynamic_lights" in args, (
            f"a render_space_geometry call names no light list: {args!r}"
        )


def test_viewscreen_renders_pass_no_dynamic_lights():
    """Emitter, torpedo and explosion lights are all suppressed on the
    viewscreen feed; only the sun remains (a separate pass plus the
    directionals, neither of which is a dynamic light)."""
    calls = _render_space_geometry_calls(_draw_source())
    viewscreen = [a for a in calls if "viewscreen_hdr" in a]
    assert len(viewscreen) == 1, (
        f"expected 1 viewscreen render call, found {len(viewscreen)}"
    )
    for args in viewscreen:
        assert "nullptr" in args.split(",")[-1], (
            f"a viewscreen render passes a light list: {args!r}"
        )
        assert "dynamic_lights" not in args, (
            f"a viewscreen render passes the frame's light list: {args!r}"
        )


def test_main_view_renders_keep_their_dynamic_lights():
    """The suppression must be scoped to the viewscreen — the exterior view
    still gets every emitter."""
    calls = _render_space_geometry_calls(_draw_source())
    main = [a for a in calls if "viewscreen_hdr" not in a]
    assert len(main) == 2, f"expected 2 main-view render calls, found {len(main)}"
    for args in main:
        assert "&pkt.dynamic_lights" in args, (
            f"a main-view render lost its dynamic lights: {args!r}"
        )


# ── the two bugs that made the fireball lights invisible in-game ─────────

def test_the_light_list_goes_through_the_category_budget():
    """Plain concatenation starves whichever category is last, and the native
    cap truncates rather than prioritising. The budget (native: torpedo_feed.h
    budget_lights) is what stops a busy scene dropping every explosion light,
    so explosion lights reach the frame only through
    set_dynamic_lights_budgeted, never a raw set_dynamic_lights: no Python
    builds them any more (Stage 9+10 Task D2)."""
    assert _light_feed_calls(), "no budgeted light push"
    for path in (_HOST_LOOP, _NATIVE_COMBAT):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _calls_named(tree, "set_dynamic_lights"):
            src = ast.unparse(call)
            assert "explosion" not in src, (
                "explosion lights pushed unbudgeted, so the native "
                "truncation decides what survives:\n  " + src
            )


def test_explosion_light_radius_clears_the_ship_scale_ceiling():
    """Below renderer's kDynLightShipCeilingGU (40 GU) the attenuation
    reference is 1 and the light falls off as 1/(d^2+1) in GAME UNITS -- a
    curve for lights sitting ON a hull. A fireball light under that ceiling
    delivers ~0.01 to a neighbour 20 GU away, i.e. nothing. This shipped at a
    33 GU radius and was invisible even with 50 ships packed together."""
    from engine.appc import explosion_lights as el

    CEILING_GU = 40.0   # renderer::kDynLightShipCeilingGU
    # A small craft is the worst case: the smallest fireball, hence the
    # smallest radius this factor can produce.
    smallest_fireball_gu = 2.0          # a small craft's per-blast fireball
    radius = max(smallest_fireball_gu * el.RADIUS_FACTOR,
                 el.MIN_LIGHT_RADIUS_GU)
    assert radius > CEILING_GU, (
        f"the smallest fireball's light radius is {radius:g} GU, at or under "
        f"the {CEILING_GU:g} GU ship-scale ceiling -- it will not carry to a "
        "neighbouring hull"
    )


def test_explosion_lights_survive_a_camera_far_beyond_the_dyn_light_cull():
    """THE bug that made the feature invisible in game.

    `_camera_distance_fade` returns None -- meaning "do not build this light at
    all" -- past DYN_LIGHT_CULL_GU (~86 GU, 15 km). That is correct for
    hull-local lights like torpedo glows and subsystem emitters. An explosion
    light has a 110+ GU radius and exists to light the ships AROUND it, so the
    camera's distance from it is the wrong question: combat routinely happens
    past 15 km, and every fireball light was discarded before it was built.
    Intensity, radius and list truncation were all irrelevant while this held.
    """
    import engine.host_loop as host_loop
    from engine.appc import explosion_lights
    from tests.helpers.viewed_set import release_viewed_set

    explosion_lights.reset()
    try:
        # A ship dying 4000 GU away -- far outside the cull, ordinary for combat.
        far_gu = host_loop.DYN_LIGHT_CULL_GU * 45.0
        _dying_in_view(far_gu)
        explosion_lights.advance(0.4)
        host_loop._note_camera_eye((0.0, 0.0, 0.0))

        built = _pushed_lights()
        assert built, (
            f"an explosion {far_gu:.0f} GU from the camera produced no light; "
            "the camera-distance cull is being applied to a light whose reach "
            "has nothing to do with camera distance"
        )
        assert built[0][4] > 0.0
    finally:
        explosion_lights.reset()
        host_loop._note_camera_eye(None)
        release_viewed_set()
