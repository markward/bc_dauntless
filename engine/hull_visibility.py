"""One rule for every ship-hull hide.

A ship hull is visible only when NO hide reason holds. Each writer (warp
transit, bridge view, the Ship Property Viewer, the cloak shell) records a
reason with `hide()` during the frame; `flush()` decides once and pushes
`set_visible` only on a change. The render scope's hide is persistent and is
passed to `flush` from `session.scope_hidden`.

Why: the cloak push used to call `set_visible(iid, frac <= 0)` on every
cloak-capable ship each frame, after the other hides, so a decloaked ship was
re-shown whatever had hidden it (last writer won). The combined rule is OUR
design (Mark's ruling 2026-11-12, Stage 2 spec §7), not BC's.

Ships only. Characters, planets, celestials, debris chunks and detached parts
keep their own `set_visible` calls.
"""
from typing import Dict, FrozenSet, Iterable, Set

REASONS = ("scope", "warp", "bridge", "spv", "cloak")

_reasons: Dict[int, Set[str]] = {}
_pushed: Dict[int, bool] = {}


def begin_frame() -> None:
    """Forget last frame's per-frame reasons. `scope` is not kept here: it
    stays in `session.scope_hidden` and is passed to `flush`."""
    _reasons.clear()


def hide(iid: int, reason: str) -> None:
    if reason not in REASONS:
        raise ValueError("unknown hull hide reason: %r" % (reason,))
    _reasons.setdefault(iid, set()).add(reason)


def hidden_iids(exclude: tuple = ()) -> FrozenSet[int]:
    """Ships with any recorded reason outside `exclude`."""
    return frozenset(iid for iid, rs in _reasons.items()
                     if any(x not in exclude for x in rs))


def hidden_for(reason: str) -> FrozenSet[int]:
    """Ships with `reason` recorded this frame."""
    return frozenset(iid for iid, rs in _reasons.items() if reason in rs)


def flush(r, live_ship_iids: Iterable[int], scope_hidden) -> None:
    """Push each live hull's combined visibility, only when it differs from
    what this module last pushed for it; forget iids no longer live."""
    live = set(live_ship_iids)
    for iid in list(_pushed):
        if iid not in live:
            del _pushed[iid]
    for iid in live:
        visible = not _reasons.get(iid) and iid not in scope_hidden
        if _pushed.get(iid) is not visible:
            _pushed[iid] = visible
            r.set_visible(iid, visible)


def clear() -> None:
    _reasons.clear()
    _pushed.clear()
