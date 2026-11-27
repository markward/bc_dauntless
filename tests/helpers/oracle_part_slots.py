"""FROZEN ORACLE: the deleted Python pose table and part-slot resolution
(C runtime phase 2 Task 20 slice 20-I3a; Ruling T20-13).

native_combat._pose_table / _ship_subsystem_class / _slot_subsystems /
_part_slot, copied verbatim from engine/appc/native_combat.py at the commit
that deleted them (7b6eb8973's text; only the module-level names they read
-- `art_poses`, `_h`, `TGPoint3` -- are bound here as they were there). The
bodies are C now: native/src/host/part_slots.cc (pose_table,
slot_subsystems, part_slot; their TEST-ONLY readers `_dauntless_host.
test_part_pose_table`, `test_slot_subsystems`, `test_part_slot`). This copy
is the REFERENCE the differential compares the C with (tests/integration/
test_part_slots_oracle_differential.py, over the posed fight). Never edit
it to match the C; the C changes to match this.
"""
import _dauntless_host as _h

from engine.appc.math import TGPoint3

art_poses = _h.art_poses


def _pose_table(ship, names) -> list:
    """One (r9, t3, identity, detached) per name, read exactly as
    `articulation.pose_for_part` and `part_severance.is_detached` read
    them: a name with no entry in the dict is IDENTITY."""
    from engine.appc import part_pose
    poses = art_poses(ship) or {}
    detached = getattr(ship, "_parts_detached", None) or ()
    out = []
    for name in names:
        pose = poses.get(name, part_pose.IDENTITY)
        R, t = pose
        out.append((tuple(float(R[i][j]) for i in range(3) for j in range(3)),
                    (float(t[0]), float(t[1]), float(t[2])),
                    bool(part_pose.is_identity(pose)),
                    name in detached))
    return out


def _ship_subsystem_class():
    from engine.appc.subsystems import ShipSubsystem
    return ShipSubsystem


def _slot_subsystems(ship) -> list:
    """Every subsystem of `ship` a slot may be read for: its top-level
    subsystems (hull included) and their children, depth first."""
    try:
        top = list(ship.GetSubsystems())
    except Exception:  # noqa: BLE001 - not a ship with subsystems
        return []
    out, seen = [], set()
    stack = list(reversed(top))
    while stack:
        sub = stack.pop()
        if sub is None or id(sub) in seen:
            continue
        seen.add(id(sub))
        out.append(sub)
        # A subsystem's children are its native record's (C runtime phase 2
        # Task 9). Anything else (a test's stand-in) by its dict, as before.
        if isinstance(sub, _ship_subsystem_class()):
            children = _h.subsystem_children(sub)
        else:
            children = (
                sub.__dict__.get("_children")  # owned-guard: a stand-in, no ShipSubsystem
                if hasattr(sub, "__dict__") else None)
        if children:
            stack.extend(reversed(list(children)))
    return out


def _part_slot(leaf, names, sub):
    """The index in `names` of the part articulation's live-part rule resolves
    for `sub`'s own mount, by the same calls minus the detached test (the
    table's detached bit carries that); -1 for no posable part; None when
    the resolution raised (the slot is then left stale, and resolved again
    at the next step boundary: resolve_part_slots, M8.4)."""
    from engine.appc import part_severance, physical_parents
    try:
        local = sub.GetPosition() if hasattr(sub, "GetPosition") else None
        if not isinstance(local, TGPoint3):
            return -1
        point = (local.x, local.y, local.z)
        prop = physical_parents.property_of(sub)
        if prop is not None:
            name = physical_parents.part_for_property(leaf, prop, point)
        else:
            name = part_severance.part_for_mount(leaf, point)
    except Exception:  # noqa: BLE001 - a no-fire, retried (M8.4)
        return None
    if name is None or name not in names:
        return -1
    return names.index(name)
