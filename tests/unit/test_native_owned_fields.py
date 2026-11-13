"""OwnedField (engine/appc/native_combat.py): a scalar the C++ mirror row
owns. Python reads it back from the row (combat_get_scalar) and keeps no
__dict__ copy while the row lives. Tested on a test-only Subsystem-kind class
holding one existing Subsystem float field id."""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

ON = {"DAUNTLESS_NATIVE_COMBAT": "1"}


class _Owned:
    x = nc.OwnedField(float, key="_charge_accum")


@pytest.fixture(autouse=True)
def _live():
    nc.reset()
    nc.configure(ON)
    yield
    nc.reset()


def _row(obj):
    return obj.__dict__["_nslot"]


def _fc():
    return nc._fid("_charge_accum"), nc._push_code("PUSH_FLOAT")


def test_owned_scalar_reads_the_row_not_the_dict():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 2.5
    assert "x" not in o.__dict__
    assert o.x == 2.5
    fid, code = _fc()
    _h.combat_push_scalar(_row(o), fid, code, 7.0)
    assert o.x == 7.0


def test_value_set_before_registration_survives_it():
    o = _Owned()
    o.x = 1.25
    assert o.__dict__["x"] == 1.25
    nc.register(o, "Subsystem")
    assert "x" not in o.__dict__
    assert o.x == 1.25


def test_drop_hands_owned_values_back():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 3.0
    nc._drop(o)
    assert "_nslot" not in o.__dict__
    assert o.__dict__["x"] == 3.0
    assert o.x == 3.0


def test_non_number_write_drops_and_keeps_last_value():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 4.0
    o.x = "bad"
    assert "_nslot" not in o.__dict__
    assert o.x == 4.0


def test_forget_rows_before_clear_keeps_values():
    o = _Owned()
    nc.register(o, "Subsystem")
    o.x = 5.0
    nc.forget_rows()
    _h.combat_clear()
    assert o.x == 5.0


def test_mirror_disabled_is_a_plain_attribute(monkeypatch):
    o = _Owned()
    nc.register(o, "Subsystem")
    monkeypatch.setattr(nc, "_enabled", False)
    o.x = 6.0
    assert o.__dict__["x"] == 6.0
    assert o.x == 6.0


def test_get_scalar_raises_on_a_stale_handle():
    o = _Owned()
    nc.register(o, "Subsystem")
    h = _row(o)
    fid, code = _fc()
    _h.combat_clear()
    with pytest.raises(ValueError):
        _h.combat_get_scalar(h, fid, code)


def test_get_scalar_is_a_required_binding():
    """A .so older than the module must fail configure(), not the first read."""
    assert "combat_get_scalar" in nc._REQUIRED_BINDINGS
