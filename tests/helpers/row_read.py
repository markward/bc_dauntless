"""Read one int field of a mirror row through the existing binding.

combat_get_scalar(h, fid, PUSH_INT) is the one int-field read (Stage 9+10
cleanup: the duplicate `combat_get_i` is gone)."""
import _dauntless_host as _h

from engine.appc import native_combat as nc


def get_i(handle, fid):
    return _h.combat_get_scalar(handle, fid, nc._push_code("PUSH_INT"))
