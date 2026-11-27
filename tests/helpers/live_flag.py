"""THE LIVE FLAG (native/src/host/row_register.h; T20 slice 20-Z, decision
Z-3) as a monkeypatch target: ``monkeypatch.setattr(LIVE, "live", False)``
writes the C flag through its production door (`combat_live_write`, the main
thread first) and the monkeypatch undo writes the value it read back. The
flag replaced the deleted `native_combat._enabled`, which tests patched the
same way. A TEST helper: nothing in the engine imports it.
"""
import _dauntless_host as _h


class _LiveFlag:
    """`live`: the C flag, read and written through its bindings."""

    @property
    def live(self) -> bool:
        return _h.combat_live()

    @live.setter
    def live(self, flag: bool) -> None:
        _h.combat_live_write(flag)


LIVE = _LiveFlag()
