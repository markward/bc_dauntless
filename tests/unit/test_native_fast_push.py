"""The one-call scalar push binding, combat_push_scalar (spec 2026-11-02
§4.2): its push codes, its store, and its refusals of a caller's bug.

The binding has no production caller since T20 slice 20-WE (no scalar
descriptor was left) and its Python user, NativeField, is deleted (T20 slice
20-G1, with the tests that compared the C encoding against NativeField's
Python `_encode` and the `fast_pushes` counter). The binding itself is a
generic mirror binding: T20 slice 20-G5 deletes it, and this file with it.
Until then: the codes, the raw entry, and that a .so without a required
binding is unavailable."""
import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_register"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402


@pytest.fixture(autouse=True)
def _switch():
    nc.reset()
    yield
    for h in _ROWS:
        try:
            _h.combat_unregister(h)
        except ValueError:
            pass
    _ROWS.clear()
    nc.reset()


_ROWS: list = []


def _row():
    """A bare Subsystem row with a sentinel in `_condition`."""
    h = _h.combat_register(nc._kind("Subsystem"))
    _ROWS.append(h)
    _h.combat_set_f(h, nc._fid("_condition"), 0.125)
    return h


# ── Tests ────────────────────────────────────────────────────────────────────

def test_push_codes_are_the_bindings():
    codes = _h.combat_push_codes()
    assert set(codes) == {"PUSH_FLOAT", "PUSH_INT", "PUSH_BOOL",
                          "PUSH_IS_TRUE", "PUSH_OPT_INT"}
    assert sorted(codes.values()) == list(range(5))


def test_the_raw_entry_stores_a_scalar():
    h = _row()
    fid = nc._fid("_condition")
    code = _h.combat_push_codes()["PUSH_FLOAT"]
    _h.combat_push_scalar(h, fid, code, 0.5)
    assert _h.combat_dump(h)["_condition"] == 0.5
    _h.combat_unregister(h)             # a stale handle: ValueError
    with pytest.raises(ValueError):
        _h.combat_push_scalar(h, fid, code, 0.75)


def test_raw_entry_rejects_caller_bugs_with_system_error():
    """A wrong argument count, an unknown push code or a field id out of
    range is a bug in the CALLER, not an unencodable value: SystemError,
    never the stale handle's ValueError."""
    h = _row()
    fid = nc._fid("_condition")
    code = _h.combat_push_codes()["PUSH_FLOAT"]
    for args in ((), (h,), (h, fid, code), (h, fid, code, 1.0, 2.0)):
        with pytest.raises(SystemError):
            _h.combat_push_scalar(*args)
    for bad_code in (-1, 5, 99):
        with pytest.raises(SystemError):
            _h.combat_push_scalar(h, fid, bad_code, 1.0)
    for bad_fid in (-1, len(_h.combat_field_names()), 1 << 20):
        with pytest.raises(SystemError):
            _h.combat_push_scalar(h, bad_fid, code, 1.0)
    # None of them stored anything.
    assert _h.combat_dump(h)["_condition"] == 0.125


@pytest.mark.parametrize("name", ["combat_push_scalar",
                                  "combat_applier_install",
                                  "combat_set_floats"])
def test_stale_so_without_a_binding_is_unavailable(monkeypatch, name):
    """A .so older than a binding the module calls unconditionally (reset()
    calls combat_applier_install; every scalar push combat_push_scalar;
    every slot-list push combat_set_floats) is stale: native is
    unavailable, never an AttributeError later -- and configure() says so,
    naming the binding (fire control native only, M10)."""
    assert nc.available()
    nc._unconfigure()
    monkeypatch.delattr(_h, name)
    assert not nc.available()
    with pytest.raises(RuntimeError, match=name):
        nc.configure({})
    assert not nc._enabled
    with pytest.raises(RuntimeError, match=r"configure\(\) has not run"):
        nc.k0_weapons([], 1.0 / 60.0)    # no entry makes it live (7a)
    nc.reset()                                  # no AttributeError
