"""Python side of the native collision walk (native App layer, Stage 1).

This task adds only the per-call set-frame table; the driver arrives later.
"""
from __future__ import annotations

from engine.systems import frames


def set_frames(sets) -> dict:
    """{set mirror handle: (system id, ax, ay, az)} for the mapped `sets`.

    A twin input of ``frames.offset_between``: both come from
    ``frames.frame_of``, so the anchor is exactly the one it subtracts. The
    system id is the index of ``frame.key`` in a per-call key list, so two sets
    share an id exactly when their frame keys are equal. An unmapped set (its own
    one-set frame), a set with no mirror handle or no frame is left out (C++ reads that as 'never interacts')."""
    keys: dict = {}
    table: dict = {}
    for s in sets:
        h = s.__dict__.get("_nslot")
        f = frames.frame_of(s)
        if h is None or f is None or f.key[0] != "system":
            continue
        sid = keys.setdefault(f.key, len(keys))
        ax, ay, az = f.anchor_gu
        table[h] = (sid, ax, ay, az)
    return table
