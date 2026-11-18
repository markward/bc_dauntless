import inspect
import engine.host_loop as HL
import engine.bridge_camera_watch as bcw


def test_host_loop_constructs_and_wires_watch_controller():
    src = inspect.getsource(HL)
    # Constructed + registered as the singleton alongside the walk controller.
    assert "BridgeCameraWatchController(" in src
    assert "set_watch_ctrl(" in src or "set_controller" in src
    # Reset on mission swap (next to walk_ctrl.reset()).
    assert "watch_ctrl.reset()" in src
    # Both candidate targets are resolved at the zoom call site and handed to
    # _pick_bridge_engagement, which owns the precedence. Source ORDER no
    # longer encodes it: a lingering AT_LOOK_AT_ME now ranks BELOW an open crew
    # menu (E1M1's crew intros left one standing on Picard and it held the
    # camera on his face through every introduction), so the ordering lives in
    # the resolver and is asserted behaviourally in
    # tests/unit/test_bridge_engagement_precedence.py.
    assert "watch_ctrl.resolve_target_world(r)" in src
    assert "_active_zoom_officer(crew_menu_panel, r)" in src
    assert "_pick_bridge_engagement(" in src


def test_watch_singleton_roundtrip():
    ctrl = bcw.BridgeCameraWatchController()
    bcw.set_controller(ctrl)
    assert bcw.get_controller() is ctrl
    bcw.clear_controller()
    assert bcw.get_controller() is None


def test_host_loop_sets_engaged_char_from_watch_ctrl():
    # Regression (final-review FIX 1): a watch-first engagement (fresh
    # session, _last_engaged_char still [None]) must give the resolver a
    # driver character, or MenuEventHandler is never called and the
    # maincamera never zooms. The watched character must reach
    # _pick_bridge_engagement as its watch_char argument.
    # (test_watch_first_engagement_reaches_camera_engage below is the runtime
    # half of this same regression.)
    src = inspect.getsource(HL)
    assert "watch_char=(watch_ctrl.watched_character()" in src


class _R:
    def __init__(self, center):
        self._c = center

    def get_instance_head_center(self, iid):
        return self._c


def test_watch_first_engagement_reaches_camera_engage(monkeypatch):
    # Regression (final-review FIX 1), runtime version: with
    # _last_engaged_char == [None] (fresh session, no prior officer/hail
    # engagement) and a watch target resolving, the driver character must be
    # the watched character (via the new watched_character() getter), and
    # routing it through MenuEventHandler -> ZoomCameraObjectClass.engage
    # must actually zoom the maincamera in and frame the watched world point.
    import App
    from engine.appc.bridge_set import ZoomCameraObjectClass
    from engine.appc.characters import CharacterClass_Create

    cam = ZoomCameraObjectClass(0, 0, 0, 1, 0, 0, 0, "maincamera")
    cam.SetMinZoom(0.64)
    cam.SetMaxZoom(1.0)
    cam.SetZoomTime(0.375)

    class _Bridge:
        def GetCamera(self, name):
            return cam if name == "maincamera" else None

    from engine.appc.sets import SetManager

    class _SM(SetManager):      # a SetManager: the proximity pass reads its _set_dict
        def GetSet(self, name):
            return _Bridge() if name == "bridge" else None

    monkeypatch.setattr(App, "g_kSetManager", _SM(), raising=False)

    ctrl = bcw.BridgeCameraWatchController()
    watched = CharacterClass_Create("", "")
    watched._render_instance = 7
    ctrl.watch(watched)

    _last_engaged_char = [None]              # fresh session, no prior engagement
    _engaged, _look_at, _engaged_char = False, None, None
    _w = ctrl.resolve_target_world(_R((10.0, 0.0, 0.0)))
    if _w is not None:
        _engaged, _look_at = True, _w
        _engaged_char = ctrl.watched_character()

    _drv = _engaged_char or _last_engaged_char[0]
    assert _drv is watched
    _drv.MenuEventHandler(_engaged, _look_at, 0.64)

    assert cam.IsZoomed() == 1
    assert cam.look_at == (10.0, 0.0, 0.0)
