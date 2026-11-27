"""THE LIVE FLAG is a C bool (native/src/host/row_register.h; T20 slice
20-Z, decision Z-3): the deleted `native_combat._enabled` was tested as
`is True`, so a truthy stand-in was "not configured" (our design). A C bool
cannot hold a stand-in: its door takes a bool only, and with the flag down
registration defers and the mirror-wide pushes write nothing. Non-launch:
no mission is booted."""
import pytest

import _dauntless_host as _h
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import App
from engine.appc import native_combat as nc
from tests.helpers.live_flag import LIVE


class _Truthy:
    def __bool__(self):
        return True


@pytest.mark.parametrize("stand_in", [_Truthy(), 1, None, "yes"])
def test_the_flag_takes_a_bool_only(stand_in):
    assert _h.combat_live() is True
    with pytest.raises(TypeError, match="a bool"):
        _h.combat_live_write(stand_in)
    assert _h.combat_live() is True     # unchanged


def test_with_the_flag_down_registration_defers(monkeypatch):
    monkeypatch.setattr(LIVE, "live", False)

    def waiting():
        return [k for o, k in _h.test_pending_rows() if o is pset]

    rows = _h.combat_row_objects()
    pset = App.SetClass()
    try:
        assert waiting() == ["Set"]             # its constructor's call
        _h.combat_pending_clear()
        assert waiting() == []
        nc.register(pset, "Set")
        assert waiting() == ["Set"]
        assert handle_of(pset) is None
        assert _h.combat_row_objects() == rows  # no row was made
    finally:
        _h.combat_pending_clear()


def test_with_the_flag_down_every_native_entry_raises(monkeypatch):
    monkeypatch.setattr(LIVE, "live", False)
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        _h.combat_require_live()
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        nc.k0_weapons([], 1.0 / 60.0)
