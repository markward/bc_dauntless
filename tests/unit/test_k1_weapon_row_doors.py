"""The SDK fire routes' two weapon-row entries (T20 slice 20-G5b), which
replaced their generic field-id calls in engine/appc/native_combat.py:

* `_h.combat_k1_clear_depleted(h)` -- k1_can_fire's latch clear, the row's
  `_depleted` 0 (was `combat_set_i(h, _fid("_depleted"), 0)`): THE
  MAIN-THREAD RULE first (RuntimeError, nothing written), then a released
  compute's refusal;
* `_h.combat_k1_weapon_target(h)` -- k1_fire's read of the row's stamped
  `_target` handle (was `combat_get_ref(h, _fid("_target"))`): -1 none, -2
  a referent the mirror cannot name. A read.
"""
import threading

import pytest

import App
import _dauntless_host as _h
from _dauntless_host import handle_of

from engine.appc import native_combat as nc
from engine.appc.weapon_subsystems import PhaserBank
from tests.helpers import sub_members as _sm


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure({})
    yield
    nc.reset()


def _depleted(bank):
    return _h.combat_dump(handle_of(bank))["_depleted"]


def test_the_clear_writes_the_rows_latch():
    bank = PhaserBank("Latched")
    _sm.put(bank, _depleted=True)
    assert _depleted(bank) == 1
    _h.combat_k1_clear_depleted(handle_of(bank))
    assert _depleted(bank) == 0
    assert _sm.get(bank, "_depleted") is False


def test_off_the_main_thread_the_clear_writes_nothing():
    bank = PhaserBank("Latched")
    _sm.put(bank, _depleted=True)
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^combat_k1_clear_depleted: off the main thread"):
            _h.combat_k1_clear_depleted(handle_of(bank))
    finally:
        _h.test_set_main_ident(None)
    assert _depleted(bank) == 1


def test_the_clear_checks_the_thread_before_configure():
    nc._unconfigure()
    _h.test_set_main_ident(threading.get_ident() + 1)
    try:
        with pytest.raises(RuntimeError,
                           match="^combat_k1_clear_depleted: off the main thread"):
            _h.combat_k1_clear_depleted(-1)
    finally:
        _h.test_set_main_ident(None)


def test_a_stale_or_foreign_handle_is_value_error():
    ship = App.ShipClass_Create("NotAWeapon")
    for h in (handle_of(ship), -1):
        with pytest.raises(ValueError):
            _h.combat_k1_clear_depleted(h)
        with pytest.raises(ValueError):
            _h.combat_k1_weapon_target(h)


def test_the_target_read_is_the_rows_stamped_handle():
    bank = PhaserBank("Aimed")
    h = handle_of(bank)
    assert _h.combat_k1_weapon_target(h) == nc.REF_NONE
    target = App.ShipClass_Create("Target")
    _sm.put(bank, _target=target)
    assert _h.combat_k1_weapon_target(h) == handle_of(target)
    _sm.put(bank, _target=object())             # no row: unnamed
    assert _h.combat_k1_weapon_target(h) == nc.REF_UNREPRESENTABLE
