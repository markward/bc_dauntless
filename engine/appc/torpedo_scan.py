"""The in-flight torpedo table behind "which torpedoes are coming at me?".

App.AIScriptAssist_GetIncomingTorpIDsInSet (BC's Appc 0x00473830 -- engine
code in BC too) is asked by every NPC's EvadeTorps every 0.15 s, and the answer
walks every torpedo in flight. A 64-ship fight keeps ~1,500 up (BC's 60 s
default lifetime), and the Python walk over projectiles._active -- frame
lookups, offsets and vector allocations per torpedo -- was over half of all AI
time (perf register, 2026-10-29 cProfile of combat_stress at 64 ships).

So the walk is a table: one row per torpedo (id, transform handle, velocity,
source id, set group), kept in step by engine/appc/projectiles.py (and, for a
velocity the K3 kernel steers, by the kernel itself: native App layer Stage
3c), scanned in one call. Positions are NOT in the row -- it holds the transform handle and
reads the store live, so motion needs no sync. The answer is the walk's, id
for id and in order; tests/unit/test_torpedo_scan_conformance.py runs the
two against each other.

The table is native (C++, native/src/transforms/src/torpedo_scan.cc): rows
hold the native transform store's handles.

`group` is id(set) of the torpedo's set (0 = in no set). `incoming` takes
(group, dx, dy, dz) for each group the observer can see: the offset that
frames.offset_between gives from the observer's set to that group's set. A
row whose group is not listed is in another frame, never incoming.
"""
from engine.appc.transform_store import get_store


class NativeTorpedoScan:
    """C++ backend: the process-wide dauntless::torpedo_scan()."""

    __slots__ = ("_h",)

    def __init__(self, host_module):
        self._h = host_module

    def add(self, tid, xi, xg, vx, vy, vz, has_source, source, group) -> None:
        self._h.torpedo_scan_add(tid, xi, xg, float(vx), float(vy), float(vz),
                                 bool(has_source), int(source), int(group))

    def remove(self, tid) -> bool:
        return self._h.torpedo_scan_remove(tid)

    def set_velocity(self, tid, vx, vy, vz) -> None:
        self._h.torpedo_scan_set_velocity(tid, float(vx), float(vy), float(vz))

    def velocity(self, tid):
        return self._h.torpedo_scan_velocity(tid)

    def set_source(self, tid, has_source, source) -> None:
        self._h.torpedo_scan_set_source(tid, bool(has_source), int(source))

    def set_group(self, tid, group) -> None:
        self._h.torpedo_scan_set_group(tid, int(group))

    def clear(self) -> None:
        self._h.torpedo_scan_clear()

    def size(self) -> int:
        return self._h.torpedo_scan_size()

    def incoming(self, obs, obs_vel, threshold, match_source, firing_id,
                 offsets) -> list:
        return self._h.torpedo_scan_incoming(
            obs, obs_vel, float(threshold), bool(match_source),
            int(firing_id), offsets)


_SCAN = None
_SCAN_STORE = None


def get_scan():
    """The table for the live transform store. Resolved at USE, and again
    whenever the store singleton is replaced (tests reset it), so rows never
    hold handles into a store nobody reads."""
    global _SCAN, _SCAN_STORE
    store = get_store()
    if _SCAN is None or _SCAN_STORE is not store:
        # get_store() raises without the native module (no Python store
        # since Stage 7a), so the table is always the native one.
        _SCAN = NativeTorpedoScan(store._h)
        _SCAN.clear()
        _SCAN_STORE = store
        from engine.appc import projectiles
        projectiles._scan_reset()
    return _SCAN
