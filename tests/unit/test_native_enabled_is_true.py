"""`_enabled` is the configured flag and is tested as `is True`, like
`_require_live` and the C++ entries: a truthy non-True value is "not
configured" (our design). Non-launch: no mission is booted."""
from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import App
from engine.appc import native_combat as nc


class _Truthy:
    def __bool__(self):
        return True


def test_truthy_but_not_true_flag_is_not_configured(monkeypatch):
    pending = []
    monkeypatch.setattr(nc, "_defer",
                        lambda obj, kind: pending.append((obj, kind)))
    monkeypatch.setattr(nc, "_enabled", _Truthy())
    pushes = []

    class _H:
        def __getattr__(self, name):
            if name == "handle_of":
                return handle_of    # a read of the native base, no push
            return lambda *a, **k: pushes.append(name)

    monkeypatch.setattr(nc, "_h", _H())

    # register() defers (no live row) ...
    pset = App.SetClass()
    pending.clear()
    nc.register(pset, "Set")
    assert [k for _, k in pending] == ["Set"]
    assert handle_of(pset) is None

    # ... and a mirror-wide push is a no-op.
    nc.push_globals()
    nc.push_player()
    nc.push_art_dev_override()
    nc.bump_part_gen()
    assert pushes == []
