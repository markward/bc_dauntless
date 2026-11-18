"""Authoritative storage for every object's position and rotation.

One backend: the C++ contiguous array in _dauntless_host. The pure-Python
store was deleted in Stage 7a (spec 2026-11-17 §2.6); without the host module
get_store() raises. tests/unit/test_transform_store_conformance.py pins the
contract.

Handles are (index, generation). The generation counter exists so a stale
handle from a freed object fails loudly instead of silently reading whatever
object recycled its index.

Rotations are row-major nine-float tuples throughout, matching TGMatrix3's
storage and its mIJ = row I, column J naming. Column-vector convention: column
1 is forward (CLAUDE.md ↦ "Rotation matrix convention").
"""

from array import array


class StaleHandleError(RuntimeError):
    """A handle whose generation no longer matches its slot."""


class NativeTransformStore:
    """C++ backend. Thin translation to StaleHandleError so both backends
    raise the same exception type. A stale (index, generation) can surface
    from pybind11 as either a RuntimeError (the C++ store's own bounds/
    generation check) or a TypeError (a negative index fails the uint32_t
    argument conversion before the C++ check ever runs) — both are caught so
    every caller sees StaleHandleError regardless of which layer rejected it.
    """

    __slots__ = ("_h",)

    def __init__(self, host_module):
        self._h = host_module

    def alloc(self) -> tuple[int, int]:
        return self._h.transform_alloc()

    def free(self, index: int, generation: int) -> None:
        try:
            self._h.transform_free(index, generation)
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def live_count(self) -> int:
        return self._h.transform_live_count()

    def capacity(self) -> int:
        return self._h.transform_capacity()

    def get_position(self, index: int, generation: int) -> tuple:
        try:
            return tuple(self._h.transform_get_position(index, generation))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def set_position(self, index: int, generation: int,
                     x: float, y: float, z: float) -> None:
        try:
            self._h.transform_set_position(index, generation,
                                           float(x), float(y), float(z))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def get_rotation(self, index: int, generation: int) -> tuple:
        try:
            return tuple(self._h.transform_get_rotation(index, generation))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def set_rotation(self, index: int, generation: int, t9) -> None:
        try:
            self._h.transform_set_rotation(index, generation,
                                           [float(v) for v in t9])
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def get_rotation_col(self, index: int, generation: int, col: int) -> tuple:
        if col < 0 or col > 2:
            raise IndexError(col)
        try:
            return tuple(
                self._h.transform_get_rotation_col(index, generation, col))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def get_positions(self, handles) -> list:
        try:
            return [tuple(p) for p in
                    self._h.transform_get_positions(list(handles))]
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def within_radius(self, handles, x: float, y: float, z: float,
                      r2: float) -> bytes:
        """One flag per handle: 1 when its position lies within or on the sphere
        (`dx*dx + dy*dy + dz*dz <= r2`). The handles cross as one
        packed uint32 buffer and the flags come back as bytes."""
        flat = array("I")
        for index, generation in handles:
            flat.append(index)
            flat.append(generation)
        try:
            return self._h.transform_within_radius(
                flat, float(x), float(y), float(z), float(r2))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def near_indices(self, packed, x: float, y: float, z: float,
                     r2: float) -> list:
        """near_indices: `packed` crosses as it is
        (array("I") of index, generation pairs)."""
        try:
            return self._h.transform_near_indices(
                packed, float(x), float(y), float(z), float(r2))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def near_indices_sized(self, packed, radii, x: float, y: float, z: float,
                           r: float) -> list:
        """near_indices_sized: `packed` (array("I"))
        and `radii` (array("d")) cross as they are."""
        try:
            return self._h.transform_near_indices_sized(
                packed, radii, float(x), float(y), float(z), float(r))
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc

    def proximity_report(self, anchors, objects, r2, want, start: int) -> list:
        """proximity_report: The four buffers cross
        as they are (array("I"), array("I"), array("d"), bytearray)."""
        return self._h.transform_proximity_report(anchors, objects, r2, want,
                                                  start)

    def sweep_candidates(self, starts, seg_lens, skips, centres, bounds) -> list:
        """sweep_candidates: Buffers cross as they
        are (array("d") x4 and array("i"))."""
        return self._h.transform_sweep_candidates(starts, seg_lens, skips,
                                                  centres, bounds)


_STORE = None


def get_store():
    """The process-wide (native) transform store, bound on first use; raises
    RuntimeError when the host module is absent.

    Resolved at USE, never at import: a module-level constant would freeze the
    choice before the host has had a chance to load the extension.
    """
    global _STORE
    if _STORE is None:
        try:
            import _dauntless_host as _h
        except ImportError:
            _h = None
        if _h is None or not hasattr(_h, "transform_alloc"):
            raise RuntimeError(
                "the transform store needs the native _dauntless_host module "
                "(build it: cmake --build build -j 6); there is no Python "
                "fallback")
        _STORE = NativeTransformStore(_h)
    return _STORE


def _reset_store_for_tests() -> None:
    """Drop the singleton so a test can start from an empty store."""
    global _STORE
    _STORE = None
