"""Per-frame world-transform copy for node-attached 3D sounds.

Guide §7: `AttachToNode` is the only positioning mechanism BC scripts use —
they never set a position per frame. BC stores the scene node and copies its
world transform into the emitter every frame.

We have no scene graph. In the deferred-renderer model Python owns object
transforms and `ObjectClass.GetNode()` hands back an `_ObjectNodeRef` — a weak
handle to the owning object exposing `GetWorldLocation()`. So the "node" here
is that ref, and this module is BC's per-frame copy: its table and pump are
native since Stage 11+12 Task E1 (native/src/host/audio_attach.h); the
functions here forward to it, and node_world_position stays for its other
callers (TGSound.Play's launch position, TGSoundAction, the hum allocator).

Weakness matters: a queued torpedo sound must never keep a dead ship alive, and
a GC'd owner must drop out of the pump rather than freeze its emitter in place.
"""
from __future__ import annotations

from typing import Optional

from engine.appc.objects import _ObjectNodeRef
from engine.systems import frames

try:
    import _dauntless_host
    _h = _dauntless_host
    _audio = _dauntless_host.audio
except (ImportError, AttributeError):
    _h = None
    # Without the native module the module can only be IMPORTED (its shape):
    # attach / detach / pump's table calls would raise on `_h.` -- they are
    # not usable (node_world_position makes none).
    _audio = None


# Guide §3: BC's unitsPerMeter = 1.0 means the engine treats one game unit as
# one metre for doppler, regardless of the visual scale of the models (our GU is
# actually 175 m — see engine/units.py). Reproducing BC faithfully means adopting
# its convention rather than "correcting" it: raw GU in, 343.3 GU/s for c.
# alDopplerFactor stays the tuning knob if we ever want to.
#
# This MUST be derived from the C++ binding (native/src/audio/include/audio/
# audio_constants.h:kSpeedOfSoundGU), not re-declared as an independent
# literal — the C++ side already uses the same constant both for
# alSpeedOfSound() and as its own discontinuity threshold, so a second literal
# here would look like a live tuning knob while doing nothing (see the
# stub-heatmap "looks live but isn't" trap). 343.3 is the fallback for the
# no-backend/test case where `_audio` is None.
SPEED_OF_SOUND_GU = _audio.speed_of_sound() if _audio is not None else 343.3


def node_world_position(node) -> Optional[tuple[float, float, float]]:
    """The node's position in the VIEWING set's local coordinates, or None
    when it cannot be resolved.

    Coordinates MUST be real numbers. An unimplemented BC method is an
    explicit stub handing back a chainable `_Stub`; a stub coerces to 0.0,
    which would be indistinguishable from a legitimate world-origin position
    if we let it through. Returning None here is only half the guard: the
    caller (`TGSound.Play`) is what actually turns a None position into a
    genuinely non-positional source (`force_non_positional=True`) rather than
    falling through to a positional source at the backend's (0, 0, 0)
    default. This guard is the same one `TGSoundAction._node_position`
    documents — both call here now.

    Frame translation (system-frames plan 2 task 6): once a real position is
    in hand, it is expressed in `frames.viewing_set()`'s local coordinates
    via the node's own containing set -- `frames.local_in`'s shape, but
    computed against the already-vetted (x, y, z) above rather than a second,
    unguarded `GetWorldLocation()` call inside `frames.py` (which has no
    stub-rejection of its own). Same-frame numbers pass through unchanged
    (byte-identical to before frames existed). When the viewing set or the
    node's containing set can't be determined at all (no game-world context,
    or a node -- a test double, an object never added to any set -- with no
    frame concept), this falls back to the raw coordinates: "no information"
    is not "a different frame". Only a node that resolves to a REAL,
    DIFFERENT frame from the one being viewed returns None, so the source is
    silent/stopped rather than playing at wrong coordinates.
    """
    if node is None:
        return None
    getter = getattr(node, "GetWorldLocation", None)
    if getter is None:
        return None
    try:
        loc = getter()
    except Exception:
        return None
    if loc is None:
        return None
    x = getattr(loc, "x", None)
    y = getattr(loc, "y", None)
    z = getattr(loc, "z", None)
    # isinstance (not `type(c) in (int, float)`) is deliberate: it already
    # rejects the chainable _Stub (not a numeric subclass) while still
    # accepting bool and any real int/float subclass a legitimate object
    # could return.
    if not all(isinstance(c, (int, float)) for c in (x, y, z)):
        return None
    x, y, z = float(x), float(y), float(z)

    view = frames.viewing_set()
    node_set = frames.containing_set(node)
    if view is None or node_set is None:
        return (x, y, z)
    off = frames.offset_between(view, node_set)
    if off is None:
        return None
    return (x + off[0], y + off[1], z + off[2])


# The table and the pump are native (native App layer Stage 11+12 Task E1,
# native/src/host/audio_attach.h): records keyed by the playing id, in
# attach order (a re-attach replaces its record in place). A node that is
# an _ObjectNodeRef of an owner with an Object row is pumped from the row
# (the transform store's position, the Set rows' frames) and runs no
# Python; any other node is read through its GetWorldLocation by the C
# pump, with node_world_position's checks, counted
# (`_dauntless_host.audio_attach_counts()["python_nodes"]`).
# Emptied only by tests/helpers/in_flight.py IN_FLIGHT_RESETS (ruling E1-2);
# it survives a mission swap (reset_mission_state leaves it alone).

# pump()'s "ask frames.viewing_set() now" default (tick_audio passes the
# view it has already computed).
_VIEWING = object()


def attach(handle, node) -> None:
    """Track `handle` against `node` until the handle stops or the node dies."""
    if handle is None or node is None or not handle._pid:
        return
    if type(node) is _ObjectNodeRef:
        owner = node._owner()
        if owner is not None:
            _h.audio_attach(handle._pid, owner, node)
            return
    _h.audio_attach_node(handle._pid, node)


def detach(handle) -> None:
    if handle is not None and handle._pid:
        _h.audio_detach(handle._pid)


def attached_node(handle):
    """The node `handle` is attached to, or None when it is not."""
    if handle is None or not handle._pid:
        return None
    return _h.audio_attached_node(handle._pid)


def owner_frame(handle):
    """The frame key of the set `handle`'s attach owner is in NOW, or None
    when `handle` is not attached or its owner has no resolvable set.

    An attached sound belongs to its owner's CURRENT frame, not the one it
    started in: `scene_scope.set_active_frame` asks this so a sound follows
    its owner across a set change (the player's "Enter Warp" into BC's warp
    set) instead of being stopped with the frame the owner left."""
    node = attached_node(handle)
    if node is None:
        return None
    node_set = frames.containing_set(node)
    frame = frames.frame_of(node_set) if node_set is not None else None
    return frame.key if frame is not None else None


def pump(dt: float, viewed=_VIEWING) -> None:
    """Copy every attached node's world position and velocity into its source.

    Velocity is the per-frame position delta (guide §4/§6), in raw game units
    per second. Called once per tick from host_loop.tick_audio, before the
    listener update so the positional math sees current source positions,
    with the viewed set it computed (`viewed`; default: frames.
    viewing_set() now). Positions are expressed in that set's coordinates
    (node_world_position's rule).

    Also reaps records whose source has finished (see
    `_PlayingSound.is_live`): a one-shot's C++ AudioSystem source is reaped
    (`sources_.erase`) as soon as the backend reports it stopped; without
    this every one-shot ever played (e.g. every phaser "Start" sound) would
    leave a permanent record issuing a dead-pid set_position forever.
    The body is native (audio_attach.h).
    """
    if viewed is _VIEWING:
        viewed = frames.viewing_set()
    _h.audio_pump(dt, viewed)


def reset_for_tests() -> None:
    _h.audio_attach_clear()
