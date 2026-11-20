"""One rule for every ship-hull hide.

A ship hull is visible only when NO hide reason holds. Each writer (the render
scope, warp transit, bridge view, the Ship Property Viewer, the cloak shell)
records a reason; `flush()` decides once a frame and pushes `set_visible`
only on a change.

Why: the cloak push used to call `set_visible(iid, frac <= 0)` on every
cloak-capable ship each frame, after the other hides, so a decloaked ship was
re-shown whatever had hidden it (last writer won). The combined rule is OUR
design (Mark's ruling 2026-11-12, Stage 2 spec §7), not BC's.

THE HIDE MASK (native App layer Stage 11+12 Task D2; spec
docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2 D2,
ruling 11): the reasons are bits on the native render roster's entries
(native/src/host/hide_mask.h; the session map's owner's entries), so this
module only forwards. The scope bit is persistent (the scene reconcile writes
it on a change; `MissionSession.scope_hidden` reads it); the others are per
frame. The warp bit is the sync's one decision a frame (`_h.hide_warp`), and
a frozen frame's `begin_frame(frozen=True)` puts the last one back. The cloak
item sets the cloak bit and pushes the cloak pass's list natively; the
running lights read the mask natively (every reason but cloak and spv
darkens them), so a new reason is mirrored there by construction. A hide on
an instance no roster entry holds records nothing (the flush only ever
pushes roster entries).

Ships only. Characters, planets, celestials, debris chunks and detached parts
keep their own `set_visible` calls.
"""
from typing import FrozenSet

import _dauntless_host as _h

#: The reasons, in the native mask's bit order (pinned to _h.hide_reasons()).
REASONS = ("scope", "warp", "bridge", "spv", "cloak")


def begin_frame(frozen: bool = False) -> None:
    """Forget last frame's per-frame reasons (`scope` is persistent). With
    `frozen` (a frame that runs no sync: pause, DevTools), the last live
    sync's warp decision is ORed back (nothing is re-cleared)."""
    _h.hide_begin_frame(bool(frozen))


def hide(iid, reason: str) -> None:
    """Record `reason` on `iid`'s hull this frame (ValueError: not a
    reason, or `scope`: that bit is persistent, written by the scene
    reconcile (`_h.render_reconcile`), never by a per-frame hide)."""
    if reason == "scope":
        raise ValueError("'scope' is a persistent bit, not a per-frame hide")
    _h.hide_set(iid, reason, True)


def hidden_iids(exclude: tuple = ()) -> FrozenSet:
    """Ships with any reason outside `exclude` (the scope's included)."""
    return _h.hide_hidden_iids(tuple(exclude))


def hidden_for(reason: str) -> FrozenSet:
    """Ships with `reason` recorded."""
    return _h.hide_hidden_for(reason)


def flush() -> None:
    """Push each roster entry's combined visibility to the renderer, only
    when it differs from what was last pushed for it (an entry that left
    the roster is forgotten with it)."""
    _h.hide_flush()


def clear() -> None:
    """Every per-frame reason and every last-pushed visibility forgotten."""
    _h.hide_clear()
