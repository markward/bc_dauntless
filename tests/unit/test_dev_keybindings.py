"""Dev keybinding handlers (engine/dev_keybindings.py).

Handlers are pulled straight from the dev_mode registry after
register_for_frame(), bypassing is_enabled() — dispatch gating is covered
by test_dev_mode.py; here we test the handler behaviour itself.
"""
from tests.helpers import sub_members as _sm
import pytest

import engine.dev_mode as dev_mode
from engine.dev_keybindings import register_for_frame
from engine.appc import ship_death


@pytest.fixture(autouse=True)
def _isolate_registries():
    """Snapshot/restore the shared dev-keybinding registry and the death
    registry so register_for_frame() here never leaks into other tests."""
    saved = dict(dev_mode._dev_keybindings)
    ship_death.reset()
    yield
    dev_mode._dev_keybindings.clear()
    dev_mode._dev_keybindings.update(saved)
    ship_death.reset()


class _Keys:
    KEY_F7 = 296
    KEY_F8 = 297
    KEY_F9 = 298
    KEY_F10 = 299
    KEY_F11 = 300
    KEY_LEFT_BRACKET = 91
    KEY_RIGHT_BRACKET = 93
    KEY_GRAVE_ACCENT = 96
    # register_for_frame() unconditionally registers the explosion-light
    # tuning keys too, so this double must supply every KEY_* that function
    # touches -- otherwise the whole registration call raises AttributeError
    # and takes every OTHER binding in this file down with it, which is what
    # these four names being absent did.
    #
    # NOTE: adding a constant HERE proves nothing about the real surface. The
    # exports are guarded against the live module by
    # tests/unit/test_host_key_manifest.py and test_dev_key_collisions.py;
    # keep this double in step with them rather than trusting it.
    KEY_COMMA = 44
    KEY_PERIOD = 46
    KEY_SEMICOLON = 59
    KEY_APOSTROPHE = 39
    KEY_I = 73              # breach interior-shell debug view
    KEY_K = 75              # cycle BoP wing deflection (part articulation)


class _FakeHost:
    keys = _Keys()


class _Hull:
    def __init__(self):
        self._cond = 100.0
        _sm.put(self, _destroyed=False)
    def GetCondition(self):     return self._cond
    def SetCondition(self, v):  self._cond = max(0.0, float(v))
    def IsCritical(self):       return 1
    def SetDestroyed(self, v):  _sm.put(self, _destroyed=bool(v))
    def IsDestroyed(self):      return 1 if _sm.get(self, '_destroyed') else 0


class _Ship:
    def __init__(self, name):
        self._name = name
        self._hull = _Hull()
        self._dying = False
        self._dead = False
        _sm.put(self, _target=None)
    def GetName(self):           return self._name
    def GetRadius(self):         return 1.0
    def GetContainingSet(self):  return None
    def GetHull(self):           return self._hull
    def GetTarget(self):         return _sm.get(self, '_target')
    def IsDying(self):           return 1 if self._dying else 0
    def IsDead(self):            return 1 if self._dead else 0
    def SetDying(self, v):       self._dying = bool(v)
    def SetDead(self, v=True):   self._dead = bool(v) if v is not True else True
    def DestroySystem(self, sub):
        if sub is None:
            return
        sub.SetCondition(0.0)
        sub.SetDestroyed(True)
        if sub.IsCritical() and not self._dying and not self._dead:
            ship_death.begin(self)


def _handler_for(key):
    return dev_mode._dev_keybindings[key][0]


def test_right_bracket_destroys_current_target():
    ship_death.reset()
    player = _Ship("Player")
    target = _Ship("Victim")
    _sm.put(player, _target=target)
    register_for_frame(_FakeHost(), session=None, player=player)
    _handler_for(_Keys.KEY_RIGHT_BRACKET)()
    assert target.GetHull().GetCondition() == 0.0
    assert target.IsDying() == 1          # real death path engaged
    assert player.IsDying() == 0          # player untouched
    ship_death.reset()


def test_right_bracket_noop_without_target_or_on_self():
    ship_death.reset()
    player = _Ship("Player")
    register_for_frame(_FakeHost(), session=None, player=player)
    _handler_for(_Keys.KEY_RIGHT_BRACKET)()   # no target: must not raise
    _sm.put(player, _target=player)                   # self-target: ignored
    _handler_for(_Keys.KEY_RIGHT_BRACKET)()
    assert player.IsDying() == 0
    ship_death.reset()


def test_f9_is_not_bound_to_any_dev_tool():
    """BC binds F9 to ET_INPUT_TOGGLE_CINEMATIC_MODE in every
    Default*KeyboardBinding.py (line 128). Quick-repair used to squat on it and
    now lives on the Developer Options > Combat "Quick Repair Player Ship"
    button — see test_developer_options_panel.py, which carries the repair
    coverage this test used to hold."""
    register_for_frame(_FakeHost(), session=None, player=None)
    with pytest.raises(KeyError):
        _handler_for(_Keys.KEY_F9)


def test_f8_toggles_the_hum_diagnostic_readout():
    from engine.audio import hum_diagnostic
    hum_diagnostic.reset_for_tests()
    try:
        register_for_frame(_FakeHost(), session=None, player=None)
        assert hum_diagnostic.is_enabled() is False
        _handler_for(_Keys.KEY_F8)()
        assert hum_diagnostic.is_enabled() is True
        _handler_for(_Keys.KEY_F8)()
        assert hum_diagnostic.is_enabled() is False
    finally:
        hum_diagnostic.reset_for_tests()
