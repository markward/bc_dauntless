"""A set whose row frame is UNRESOLVED, made through its door (native App
layer Stage 11+12 Task A3; native/src/combat/include/dauntless/combat/
frames_table.h).

``native_combat.push_set_frame`` writes ``frames.frame_of(set)`` onto the
Set row; when ``frame_of`` raises there (a broken map) the row reads
``FRAME_UNRESOLVED`` and every native frames reader refuses the set, as the
per-frame tables it replaced refused a set they could not frame. This is
the one way tests make that state: ``frame_of`` raising for that set only,
for the one push.
"""
from engine.appc import native_combat
from engine.systems import frames


def unresolve_frame(monkeypatch, pSet):
    """Push `pSet`'s frame with ``frames.frame_of`` raising for it: its row
    frame is unresolved (``frame_of`` is restored at once). Returns the
    undo: the door again, with the real ``frame_of``."""
    real = frames.frame_of

    def broken(s):
        if s is pSet:
            raise RuntimeError("frame_of raised (a broken map)")
        return real(s)

    monkeypatch.setattr(frames, "frame_of", broken)
    try:
        native_combat.push_set_frame(pSet)
    finally:
        monkeypatch.setattr(frames, "frame_of", real)

    def undo():
        native_combat.push_set_frame(pSet)
    return undo
