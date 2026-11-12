"""Glow-map switches (spec 2026-10-16 §6.2, §6.3).

Two stock Appc surfaces:
- DamageableObject.DisableGlowAlphaMaps(): one object's self-illumination
  (hull emissive + glow map) and running lights go dark. Stock BC has no
  Enable counterpart; enable_object() is Dauntless-internal (the legacy FX
  API's flicker uses it).
- g_kLODModelManager.Set/AreGlowMapsEnabled, Set/AreSpecularMapsEnabled:
  global flags. Glow off darkens every object.

ASSUMPTION (spec §6.3, not recovered from the binary): turning global glow
back ON clears every per-object disable -- NanoFX's TurnOnLights toggles glow
off/on precisely to relight ships. Implemented with an epoch: a disable
records the current epoch; an off->on transition bumps it, so every older
disable lapses without a registry of objects.

NATIVE COPY (native App layer Stage 2; render_feed.h DarkState): every
change is pushed to C++, where the native render feed reads it; `is_dark`
stays the Python reader. The epoch rule stays HERE: a bump pushes "forget
every per-object disable" (render_feed_clear_dark). Our design.
"""
from __future__ import annotations

try:
    import _dauntless_host as _h
except ImportError:
    _h = None   # bindings not built: nothing to push

_glow_enabled = True
_specular_enabled = True
_epoch = 0
_ATTR = "_glow_disabled_epoch"


def _push_object(obj, dark: bool) -> None:
    """The native copy of one object's disable (render_feed.h DarkState),
    keyed by its mirror row. An object with no row has no native copy: the
    render feed runs its Python body, which reads is_dark."""
    if _h is None or not hasattr(_h, "render_feed_set_dark"):
        return
    h = obj.__dict__.get("_nslot")
    if h is not None:
        _h.render_feed_set_dark(h, dark)


def _push_epoch_bump() -> None:
    """Every older disable lapsed: the native copy forgets them all."""
    if _h is not None and hasattr(_h, "render_feed_clear_dark"):
        _h.render_feed_clear_dark()


def _push_global() -> None:
    if _h is not None and hasattr(_h, "render_feed_set_dark_global"):
        _h.render_feed_set_dark_global(not _glow_enabled)


def disable_object(obj) -> None:
    obj.__dict__[_ATTR] = _epoch
    _push_object(obj, True)


def enable_object(obj) -> None:
    obj.__dict__.pop(_ATTR, None)
    _push_object(obj, False)


def is_dark(obj) -> bool:
    if not _glow_enabled:
        return True
    # __dict__, never getattr: TGObject.__getattr__ hands back a truthy stub
    # for a missing attribute.
    return getattr(obj, "__dict__", {}).get(_ATTR) == _epoch


def set_glow_enabled(on) -> None:
    global _glow_enabled, _epoch
    on = bool(on)
    if on and not _glow_enabled:
        _epoch += 1
        _push_epoch_bump()
    _glow_enabled = on
    _push_global()


def glow_enabled() -> bool:
    return _glow_enabled


def set_specular_enabled(on) -> None:
    global _specular_enabled
    _specular_enabled = bool(on)


def specular_enabled() -> bool:
    return _specular_enabled


def reset() -> None:
    global _glow_enabled, _specular_enabled, _epoch
    _glow_enabled = True
    _specular_enabled = True
    _epoch += 1
    _push_epoch_bump()
    _push_global()
