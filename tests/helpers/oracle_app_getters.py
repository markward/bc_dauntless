"""THE FROZEN ORACLE of the Stage 4b App getters (native App layer Stage 4b;
spec docs/superpowers/specs/2026-11-15-native-app-stage4b-store-getters-
design.md §2.2-§2.3 and §3).

Copies, as they stood when Stage 4b deleted them, of the Python bodies that
are now C method descriptors (engine/appc/c_getters.py's ``_fixed()``
table), with the module-level imports and helpers they read. For the 4b
differentials only: nothing in the engine reads this file. Each Stage 4b
task appends its own section below; a section is never edited afterwards.
"""
from __future__ import annotations


# ── Task 2: the store getters (engine/appc/objects.py, ObjectClass) ─────────
# The imports and helpers objects.py had for them, verbatim.

from engine.appc.math import TGPoint3, TGMatrix3
from engine.appc.transform_store import (
    NativeTransformStore, StaleHandleError, get_store)

import _dauntless_host as _host_mod

# The raw native point builder; None on a stale build without it (the
# readers raise AttributeError then, _no_transform_point).
_transform_point = getattr(_host_mod, "transform_point", None)


def _no_transform_point():
    """A binary with the native store but without `transform_point` is stale:
    CLAUDE.md's contract is an AttributeError, never a StaleHandleError."""
    raise AttributeError(
        "module '_dauntless_host' has no attribute 'transform_point'")


def ObjectClass_GetTranslate(self) -> TGPoint3:
    store = get_store()
    if type(store) is NativeTransformStore:
        if _transform_point is None:
            _no_transform_point()
        xform = tuple(self._xform)
        try:
            return _transform_point(*xform)
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc
    x, y, z = store.get_position(*self._xform)
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldLocation(self) -> TGPoint3:
    store = get_store()
    if type(store) is NativeTransformStore:
        if _transform_point is None:
            _no_transform_point()
        xform = tuple(self._xform)
        try:
            return _transform_point(*xform)
        except (RuntimeError, TypeError) as exc:
            raise StaleHandleError(str(exc)) from exc
    x, y, z = store.get_position(*self._xform)
    return TGPoint3(x, y, z)


def ObjectClass_GetRotation(self) -> TGMatrix3:
    result = TGMatrix3()
    result.set_from_tuple(get_store().get_rotation(*self._xform))
    return result


def ObjectClass_GetWorldRotation(self) -> TGMatrix3:
    result = TGMatrix3()
    result.set_from_tuple(get_store().get_rotation(*self._xform))
    return result


def ObjectClass_GetWorldForwardTG(self) -> TGPoint3:
    """World-forward = R · model_forward = column 1 of R.

    See CLAUDE.md ↦ "Rotation matrix convention" — column-vector is
    the project-wide convention. Prefer this helper over reading
    `GetWorldRotation().GetCol(1)` at the call site.
    """
    x, y, z = get_store().get_rotation_col(*self._xform, 1)
    return TGPoint3(x, y, z)


# World-direction siblings of GetWorldForwardTG (column-vector convention:
# col0=right, col1=forward, col2=up). Without these, ObjectClass is a
# TGObject so the names fall through __getattr__ to a truthy _Stub —
# QuickBattle.GenerateShips does pShip.AlignToVectors(player.GetWorldBackwardTG(),
# player.GetWorldUpTG()), and stub "vectors" build a degenerate (zero-column)
# rotation that later crashes render interpolation.
def ObjectClass_GetWorldBackwardTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(*self._xform, 1)
    return TGPoint3(-x, -y, -z)


def ObjectClass_GetWorldUpTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(*self._xform, 2)
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldDownTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(*self._xform, 2)
    return TGPoint3(-x, -y, -z)


def ObjectClass_GetWorldRightTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(*self._xform, 0)
    return TGPoint3(x, y, z)


def ObjectClass_GetWorldLeftTG(self) -> TGPoint3:
    x, y, z = get_store().get_rotation_col(*self._xform, 0)
    return TGPoint3(-x, -y, -z)


#: The Task 2 getters: method name -> its frozen ObjectClass body.
STORE_GETTERS = {
    "GetWorldLocation": ObjectClass_GetWorldLocation,
    "GetTranslate": ObjectClass_GetTranslate,
    "GetWorldForwardTG": ObjectClass_GetWorldForwardTG,
    "GetWorldBackwardTG": ObjectClass_GetWorldBackwardTG,
    "GetWorldUpTG": ObjectClass_GetWorldUpTG,
    "GetWorldDownTG": ObjectClass_GetWorldDownTG,
    "GetWorldRightTG": ObjectClass_GetWorldRightTG,
    "GetWorldLeftTG": ObjectClass_GetWorldLeftTG,
    "GetWorldRotation": ObjectClass_GetWorldRotation,
    "GetRotation": ObjectClass_GetRotation,
}
