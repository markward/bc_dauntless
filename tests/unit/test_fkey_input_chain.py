"""F1-F5 reach the SDK input pipeline: KeyConfig registers WC_F1..F5 with
real codes, DefaultKeyboardBinding binds them to ET_INPUT_TALK_TO_*, and
OnKeyDown(WC_F1) lands an ET_INPUT_TALK_TO_HELM event at the TCW.
Spec: docs/superpowers/specs/2026-06-12-bridge-menu-hotkeys-design.md
"""
import App
from engine.appc.windows import TacticalControlWindow

STOCK_MAP = {
    "WC_F1": "ET_INPUT_TALK_TO_HELM",
    "WC_F2": "ET_INPUT_TALK_TO_TACTICAL",
    "WC_F3": "ET_INPUT_TALK_TO_XO",
    "WC_F4": "ET_INPUT_TALK_TO_SCIENCE",
    "WC_F5": "ET_INPUT_TALK_TO_ENGINEERING",
}


def test_fkey_constants_are_real_distinct_ints():
    wc = [getattr(App, f"WC_F{n}") for n in range(1, 6)]
    ky = [getattr(App, f"KY_F{n}") for n in range(1, 6)]
    assert all(type(v) is int for v in wc + ky)
    assert len(set(wc)) == 5
    # No collision with the mouse-button codes.
    assert not set(wc) & {App.WC_LBUTTON, App.WC_RBUTTON, App.WC_MBUTTON}


_received = []


def _record(dest, event):
    _received.append(event.GetEventType())


def setup_function(_):
    # Integration tests call _fresh_world(), which does
    # App.g_kEventManager.RemoveAllBroadcastHandlers().  That wipes the
    # ET_KEYBOARD_EVENT → KeyboardBinding.OnKeyboardEvent registration that
    # App.py makes at module-load time.  Re-register so OnKeyDown works
    # regardless of test order (same call App.py makes at startup).
    from engine.appc.input import register_input_handlers
    register_input_handlers(App.g_kEventManager)


def teardown_function(_):
    # Drop the TCW carrying this module's _record handler so no other
    # test file inherits it.
    TacticalControlWindow._instance = None
    _received.clear()


def test_f1_keydown_reaches_tcw_through_sdk_pipeline():
    _received.clear()
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    tcw.AddPythonFuncHandlerForInstance(
        App.ET_INPUT_TALK_TO_HELM, __name__ + "._record")

    import KeyConfig
    KeyConfig.MapScancodes()
    import DefaultKeyboardBinding
    DefaultKeyboardBinding.Initialize()

    App.g_kInputManager.OnKeyDown(App.WC_F1)
    assert App.ET_INPUT_TALK_TO_HELM in _received


def test_keyboard_lockout_still_allows_bridge_menu_keys():
    """RemoveControl (AllowKeyboardInput(0)) blocks ship/tactical keys but NOT
    the bridge crew-menu keys (F1-F5). E1M1's character-selection tutorial runs
    the whole beat with ship control removed, and the player opens each
    officer's menu with F1-F5 — so a keyboard lockout must let those through
    while still dropping ship keys (fire)."""
    import KeyConfig, DefaultKeyboardBinding
    KeyConfig.MapScancodes()
    DefaultKeyboardBinding.Initialize()
    _received.clear()
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    tcw.AddPythonFuncHandlerForInstance(
        App.ET_INPUT_TALK_TO_HELM, __name__ + "._record")
    tcw.AddPythonFuncHandlerForInstance(
        App.ET_INPUT_FIRE_PRIMARY, __name__ + "._record")

    from engine.appc.top_window import TopWindow_GetTopWindow
    tw = TopWindow_GetTopWindow()
    tw.AllowKeyboardInput(0)                 # MissionLib.RemoveControl
    try:
        App.g_kInputManager.OnKeyDown(App.WC_F1)   # bridge crew menu -> allowed
        App.g_kInputManager.OnKeyDown(App.WC_F)    # fire (ship control) -> blocked
    finally:
        tw.AllowKeyboardInput(1)

    assert App.ET_INPUT_TALK_TO_HELM in _received, "bridge menu key blocked by lockout"
    assert App.ET_INPUT_FIRE_PRIMARY not in _received, "ship key leaked through lockout"


def test_keyboard_lockout_still_allows_the_guest_key():
    """F6 (the guest) is a bridge menu key like F1-F5, so the same exception
    applies. It matters in exactly the beat the exception was written for:
    E1M1 runs its tutorial under RemoveControl, and the guest there is Picard
    — the character whose menu the tutorial is about."""
    import KeyConfig, DefaultKeyboardBinding
    KeyConfig.MapScancodes()
    DefaultKeyboardBinding.Initialize()
    _received.clear()
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    tcw.AddPythonFuncHandlerForInstance(
        App.ET_INPUT_TALK_TO_GUEST, __name__ + "._record")

    from engine.appc.top_window import TopWindow_GetTopWindow
    tw = TopWindow_GetTopWindow()
    tw.AllowKeyboardInput(0)                 # MissionLib.RemoveControl
    try:
        App.g_kInputManager.OnKeyDown(App.WC_F6)
    finally:
        tw.AllowKeyboardInput(1)

    assert App.ET_INPUT_TALK_TO_GUEST in _received, \
        "guest menu key blocked by lockout"


def test_stock_mapping_bound_for_all_five():
    import KeyConfig, DefaultKeyboardBinding
    KeyConfig.MapScancodes()
    DefaultKeyboardBinding.Initialize()
    from engine.appc.input import KS_KEYDOWN
    for wc_name, et_name in STOCK_MAP.items():
        key = (getattr(App, wc_name), KS_KEYDOWN)
        binding = App.g_kKeyboardBinding._bindings.get(key)
        assert binding is not None, wc_name
        assert binding[0] == getattr(App, et_name), wc_name


def test_cinematic_input_constants_are_defined_and_distinct():
    """CinematicInterfaceHandlers.Initialize registers six F-key handlers
    (F1-F6, CinematicInterfaceHandlers.py:154-159). An undefined App.<NAME>
    hands back a truthy _NamedStub that coerces to int()==0, so all six would
    register on the SAME bogus event type and shadow one another — the
    undefined-constant collapse class documented in docs/stub_heatmap.md."""
    import App
    names = (
        "ET_INPUT_CINEMATIC_DROPANDWATCH",
        "ET_INPUT_CINEMATIC_CHASE",
        "ET_INPUT_CINEMATIC_TARGET",
        "ET_INPUT_CINEMATIC_TORPCAM",
        "ET_INPUT_CINEMATIC_WIDETARGET",
        "ET_INPUT_CINEMATIC_FREEORBIT",
    )
    values = [App.__dict__.get(n) for n in names]
    assert all(isinstance(v, int) for v in values), dict(zip(names, values))
    assert len(set(values)) == len(names)
    assert App.ET_INPUT_TOGGLE_CINEMATIC_MODE not in values

    # ...and must not alias ANY other event constant. 1091 looked like the next
    # free value after ET_INPUT_TOGGLE_PICK_FIRE = 1090, but ET_MOUSE holds it.
    others = {
        App.__dict__[n]: n for n in App.__dict__
        if n.startswith("ET_") and n not in names
        and type(App.__dict__[n]) is int
    }
    clash = set(values) & set(others)
    assert not clash, "cinematic code collides with %r" % (
        {c: others[c] for c in clash},)
