"""The stock target-selection keys (T/Y/U/I/J) reach BC's binding table.

Stock DefaultKeyboardBinding.py (:129-133) binds WC_T/Y/U/I/J on KS_KEYDOWN
to ET_INPUT_TARGET_NEXT / _PREV / _NEAREST / _NEXT_ENEMY /
_TARGETS_ATTACKER, which TacticalInterfaceHandlers.Initialize (:55-59)
handles on the TCW. Before the fix no poller fed those WC codes through
g_kInputManager.OnKeyDown: the keys only went down the raw ET_KEYBOARD
stream (_poll_raw_keyboard -> _emit_raw), which skips the binding half, so
target cycling from the keyboard did nothing (issue #47).

Adapted from the patch aktrftm attached to the issue.
"""
import App
import pytest

from engine import host_io, host_loop
from engine.appc.windows import TacticalControlWindow
from engine.input_map import ACTIONS, GLFW_KEYS, InputMap

# action_id -> (stock key, WC code name, SDK event name), from
# DefaultKeyboardBinding.py:129-133.
STOCK = {
    "target_next":       ("T", "WC_T", "ET_INPUT_TARGET_NEXT"),
    "target_prev":       ("Y", "WC_Y", "ET_INPUT_TARGET_PREV"),
    "target_nearest":    ("U", "WC_U", "ET_INPUT_TARGET_NEAREST"),
    "target_next_enemy": ("I", "WC_I", "ET_INPUT_TARGET_NEXT_ENEMY"),
    "target_attacker":   ("J", "WC_J", "ET_INPUT_TARGET_TARGETS_ATTACKER"),
}


class _FakeKeys:
    KEY_LEFT_ALT = 342
    KEY_RIGHT_ALT = 346
    KEY_LEFT_CONTROL = 341
    KEY_RIGHT_CONTROL = 345
    KEY_LEFT_SHIFT = 340
    KEY_RIGHT_SHIFT = 344


class _FakeHost:
    keys = _FakeKeys()

    def __init__(self):
        self.down = set()

    def key_state(self, key):
        return key in self.down


@pytest.fixture
def host(monkeypatch):
    host_loop._fn_key_prev.clear()
    h = _FakeHost()
    # Key reads route through host_io.key_state; point that at the fake host.
    monkeypatch.setattr(host_io, "_h", h)
    yield h
    host_loop._fn_key_prev.clear()


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(App.g_kInputManager, "OnKeyDown",
                        lambda wc: seen.append(("down", wc)))
    monkeypatch.setattr(App.g_kInputManager, "OnKeyUp",
                        lambda wc: seen.append(("up", wc)))
    return seen


def test_target_actions_registered_with_stock_keys():
    rows = {a[0]: a for a in ACTIONS}
    for aid, (key, _wc, _et) in STOCK.items():
        assert aid in rows, aid
        assert rows[aid][2] == "Targeting"
        assert rows[aid][3] == key
        assert InputMap().code(aid) == GLFW_KEYS[key]


def test_each_target_key_sends_its_wc_code_down_then_up(host, calls):
    im = InputMap()
    for aid, (key, wc_name, _et) in STOCK.items():
        calls.clear()
        host.down = {GLFW_KEYS[key]}
        host_loop._poll_target_keys(host, im)
        host_loop._poll_target_keys(host, im)        # held: no repeat
        host.down = set()
        host_loop._poll_target_keys(host, im)
        wc = getattr(App, wc_name)
        assert calls == [("down", wc), ("up", wc)], aid


def test_remapped_target_key_moves_and_old_key_goes_silent(host, calls):
    im = InputMap()
    im.set("target_next", "K")
    host.down = {GLFW_KEYS["T"]}
    host_loop._poll_target_keys(host, im)
    assert calls == []
    host.down = {GLFW_KEYS["K"]}
    host_loop._poll_target_keys(host, im)
    assert calls == [("down", App.WC_T)]


@pytest.mark.parametrize("modifier", [
    _FakeKeys.KEY_LEFT_CONTROL, _FakeKeys.KEY_RIGHT_ALT,
    _FakeKeys.KEY_LEFT_SHIFT])
def test_modifiers_suppress_target_keys(host, calls, modifier):
    """Ctrl+T is BC's ET_INPUT_CLEAR_TARGET and Alt+T the tractor toggle,
    both owned by the chord poller; Shift+T is WC_CAPS_T in BC, not WC_T.
    None of them may also cycle the target."""
    host.down = {modifier, GLFW_KEYS["T"]}
    host_loop._poll_target_keys(host, InputMap())
    assert calls == []


def test_raw_poller_leaves_target_keys_to_the_target_poller():
    """The target poller pushes its keys through _emit (which raw-dispatches
    too) and shares _fn_key_prev with the raw poller, so the raw poller must
    not also claim them."""
    im = InputMap()
    owned = host_loop._owned_glfw_keys(im)
    for key, _wc, _et in STOCK.values():
        assert GLFW_KEYS[key] in owned, key


def test_frame_loop_polls_target_keys_before_the_raw_poller():
    """The poller is only a fix if the frame calls it; ahead of the raw
    poller so the shared _fn_key_prev entries are written first."""
    import inspect
    src = inspect.getsource(host_loop._run_frame_sim)
    i_target = src.index("_poll_target_keys(_h, input_map)")
    assert i_target < src.index("_poll_raw_keyboard(_h, input_map)")


# ── End to end: a T press posts the SDK's own target-cycle event ───────────

_received = []


def _record(dest, event):
    _received.append(event.GetEventType())


@pytest.fixture
def sdk_bindings():
    # Integration tests elsewhere wipe the ET_KEYBOARD_EVENT ->
    # KeyboardBinding registration App.py makes at load; re-arm it only if
    # it is missing (twice would double-deliver every bound key).
    from engine.appc.events import ET_KEYBOARD_EVENT
    from engine.appc.input import register_input_handlers
    live = App.g_kEventManager.GetBroadcastHandlers().get(ET_KEYBOARD_EVENT, [])
    if not any(n.endswith("_OnKeyboardEvent_Dispatch") for _d, n, _t in live):
        register_input_handlers(App.g_kEventManager)
    import KeyConfig
    KeyConfig.MapScancodes()
    import DefaultKeyboardBinding
    DefaultKeyboardBinding.Initialize()
    _received.clear()
    TacticalControlWindow._instance = None
    tcw = TacticalControlWindow.GetInstance()
    App.g_kKeyboardBinding.SetDefaultDestination(tcw)
    for _key, _wc, et_name in STOCK.values():
        tcw.AddPythonFuncHandlerForInstance(
            getattr(App, et_name), __name__ + "._record")
    yield
    TacticalControlWindow._instance = None
    _received.clear()


def test_stock_binding_maps_each_wc_code_to_its_target_event(sdk_bindings):
    from engine.appc.input import KS_KEYDOWN
    for aid, (_key, wc_name, et_name) in STOCK.items():
        binding = App.g_kKeyboardBinding._bindings.get(
            (getattr(App, wc_name), KS_KEYDOWN))
        assert binding is not None, aid
        assert binding[0] == getattr(App, et_name), aid


def test_t_press_posts_et_input_target_next(sdk_bindings, host):
    host.down = {GLFW_KEYS["T"]}
    host_loop._poll_target_keys(host, InputMap())
    assert _received == [App.ET_INPUT_TARGET_NEXT]


def test_each_target_key_posts_its_sdk_event(sdk_bindings, host):
    im = InputMap()
    for aid, (key, _wc, et_name) in STOCK.items():
        _received.clear()
        host.down = {GLFW_KEYS[key]}
        host_loop._poll_target_keys(host, im)
        host.down = set()
        host_loop._poll_target_keys(host, im)        # key-up: binds nothing
        assert _received == [getattr(App, et_name)], aid
