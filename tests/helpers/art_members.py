"""A ship's articulation members for a test (C runtime phase 2 Task 16;
native/src/host/articulation_native.h).

Before Task 16 a test set a ship's hardpoint leaf and pose state by a
direct attribute write (``ship._articulation_leaf = "birdofprey"``,
``ship._articulation_poses = {...}``), through descriptors that pushed into
the ship's row. They are its native record's members now and no attribute
holds them: these are those writes and reads. An object that is no
ObjectClass (a test double) has no record: the C queries refuse it, and
these fail closed with TypeError (build a real ship:
tests/helpers/art_ship.py). Production code calls
`engine.appc.articulation`; only tests use these.
"""
import _dauntless_host as _h

_UNSET = object()


def _need_object(obj, what) -> None:
    from engine.appc.objects import ObjectClass
    if not isinstance(obj, ObjectClass):
        raise TypeError(
            "art_members.%s: %s is no ObjectClass and has no articulation "
            "record (tests/helpers/art_ship.py builds a real ship)"
            % (what, type(obj).__name__))


def set_leaf(obj, leaf) -> None:
    """The ship's hardpoint leaf (None: not resolved; "" resolved with no
    rig), as the deleted `_articulation_leaf` write: the part-slot
    bookkeeping runs (part_slots.h's leaf-written note, C since T20 slice
    20-I3a; the deleted native_combat._art_leaf_written)."""
    _need_object(obj, "set_leaf")
    _h.art_set_leaf(obj, leaf)


def leaf(obj):
    """The ship's leaf as written, or None (not resolved)."""
    _need_object(obj, "leaf")
    return _h.art_leaf(obj)


def put(obj, poses=_UNSET, transitions=_UNSET) -> None:
    """Whole-value writes of the ship's poses ({name: (R rows, t)}) and
    transitions ({name: (pose0, state, u, duration)}); None is absent. A
    poses write re-derives the flag and the pose table
    (native_combat.push_posed_parts), as the deleted OwnedPoseMap setter
    did. A value the state cannot hold raises TypeError, nothing written."""
    _need_object(obj, "put")
    kw = {}
    if poses is not _UNSET:
        kw["poses"] = poses
    if transitions is not _UNSET:
        kw["transitions"] = transitions
    _h.art_state_put(obj, **kw)
    if poses is not _UNSET:
        from engine.appc import native_combat
        native_combat.push_posed_parts(obj)


def poses(obj):
    """The ship's poses, a fresh dict, or None (absent)."""
    return _h.art_poses(obj)


def transitions(obj):
    """The ship's transitions, a fresh dict, or None (absent)."""
    return _h.art_transitions(obj)


def set_rig(leaf_name, parts) -> None:
    """The rig store's entry for `leaf_name` (the deleted
    ``articulated_part._BY_LEAF[leaf] = parts``): its push, no generation."""
    _h.art_rig_set(leaf_name, tuple(parts))


def set_boxes(leaf_name, boxes) -> None:
    """A leaf's derived part boxes {name: (lo, hi)} (None: forgotten), as the
    deleted ``articulation._derived_boxes[leaf] = boxes``: no bump."""
    _h.art_set_leaf_boxes(leaf_name, boxes)


def set_model(leaf_name, handle) -> None:
    """A leaf's model handle (None: forgotten), as the deleted
    ``articulation._leaf_models[leaf] = handle``: no bump."""
    _h.art_set_leaf_model(leaf_name, handle)


def set_mount_part(leaf_name, point, name) -> None:
    """An authored point's answer, as the model would have given it (the
    attribution table's entry, the deleted ``_mount_parts`` cache)."""
    _h.art_set_mount_part(leaf_name, point, name)


def mount_parts() -> dict:
    """{(leaf, rounded point): part}: the answers the model gave."""
    return _h.art_mount_parts()


def forget(models=True, mounts=True, boxes=False) -> None:
    """The process-lifetime attribution caches forgotten."""
    _h.art_attribution_forget(models=models, mounts=mounts, boxes=boxes)


# ── monkeypatch-scoped writes (undone with the test) ────────────────────────

def _undo(mp, old, write):
    from tests.helpers.state_probe import restore_on_undo
    restore_on_undo(mp, old, write)


def patch_boxes(mp, leaf_name, boxes) -> None:
    """set_boxes for the test: the leaf's boxes as they were come back when
    `mp` is undone (the deleted ``mp.setitem(_derived_boxes, ...)``)."""
    old = _h.art_part_boxes_for(leaf_name) or None
    set_boxes(leaf_name, boxes)
    _undo(mp, old, lambda v: set_boxes(leaf_name, v))


def patch_model(mp, leaf_name, handle) -> None:
    """set_model for the test, undone with `mp`."""
    old = _h.art_leaf_model(leaf_name)
    set_model(leaf_name, handle)
    _undo(mp, old, lambda v: set_model(leaf_name, v))


def patch_rig(mp, leaf_name, parts) -> None:
    """set_rig for the test; the store as it was comes back with `mp`."""
    old = _h.art_rig_store()
    set_rig(leaf_name, parts)
    _undo(mp, old, lambda v: _h.art_rig_restore(v))


def drop_rig(leaf_name) -> None:
    """The store without `leaf_name` (the deleted ``del _BY_LEAF[leaf]``),
    pushed as no rig."""
    store = _h.art_rig_store()
    store.pop(str(leaf_name).lower(), None)
    _h.art_rig_restore(store)


def live_part(ship, name, point, authored=True, prop=None):
    """The posable, not-detached part `name` or the one `point` is on (the
    deleted ``articulation._live_part``)."""
    return _h.art_live_part(ship, name, point, authored, prop)


def patch_forget_leaf(mp, leaf_name) -> None:
    """The leaf's model handle and the model's answers forgotten for the
    test; both come back when `mp` is undone."""
    key = str(leaf_name).lower()
    model = _h.art_leaf_model(key)
    answers = {k[1]: v for k, v in _h.art_mount_parts().items()
               if k[0] == key}
    _h.art_attribution_forget(models=True, mounts=True, leaf=key)

    def back(_v):
        _h.art_attribution_forget(models=True, mounts=True, leaf=key)
        if model is not None:
            set_model(key, model)
        for point, name in answers.items():
            set_mount_part(key, point, name)
    _undo(mp, None, back)
