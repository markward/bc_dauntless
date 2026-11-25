"""`_enabled` is the configured flag and is tested as `is True`, like
`_require_live` and the C++ entries: a truthy non-True value is "not
configured" (our design). Non-launch: no mission is booted."""
import _dauntless_host as _h
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import App
from engine.appc import native_combat as nc


class _Truthy:
    def __bool__(self):
        return True


def test_truthy_but_not_true_flag_is_not_configured(monkeypatch):
    monkeypatch.setattr(nc, "_enabled", _Truthy())
    pushes = []

    class _H:
        def __getattr__(self, name):
            if name == "handle_of":
                return handle_of    # a read of the native base, no push
            return lambda *a, **k: pushes.append(name)

    monkeypatch.setattr(nc, "_h", _H())

    # register() defers (no live row): the C registration reads the flag
    # by name and takes nothing but exactly True as live ...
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

    # ... and a mirror-wide push is a no-op.
    nc.push_globals()
    nc.push_player()
    nc.bump_part_gen()
    assert pushes == []
