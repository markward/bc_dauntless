# engine/ui/glow_region_overlay.py
"""Glow-region debug overlay geometry for the Ship Property Viewer.

Pure Python (no GL/CEF). Produces world-space DebugCylinder dicts consumed by
the renderer's debug volume pass via engine.renderer.set_debug_cylinders.

The geometry comes from the SAME hardpoint-baked GlowRegion* data the glow
controller registers with the shader (engine.appc.subsystem_glow.
baked_region_ops), so the drawn wireframes match the live glow volumes by
construction. Every subsystem is scanned — including ones the controller does
not drive yet — so any authored region is visible.
"""
from __future__ import annotations

import math
from typing import List, Tuple

from engine.appc.subsystem_glow import (
    baked_region_ops, resolve_baked_region, _position_tuple,
)
from engine.ui.ship_property_viewer import _iter_subsystems

Vec3 = Tuple[float, float, float]

# Wireframe colour — distinct from the yellow phaser strips / cyan arcs.
GLOW_COLOR = (1.0, 0.55, 0.1)   # orange

# Selected model part's derived box. Magenta: it shares one debug-box payload
# with the ORANGE glow regions, sits on a BLUE hologram, and must not be read
# as either — nor as the emitter overlay, whose colour is the authored light's
# own and so is almost always a warm white or a blue.
PART_BOX_COLOR = (1.0, 0.25, 0.85)


def _body_to_world(v: Vec3, ship_pos, rot) -> Vec3:
    """ship_pos + R · v (column-vector; mounts/regions are world-scale body
    offsets, so no scale — same math as subsystem_world_position)."""
    from engine.appc.math import TGPoint3
    p = TGPoint3(v[0], v[1], v[2])
    if rot is not None:
        p.MultMatrixLeft(rot)   # R · p
    return (ship_pos.x + p.x, ship_pos.y + p.y, ship_pos.z + p.z)


def _rotate_dir(v: Vec3, rot) -> Vec3:
    """R · v for a direction (no translation)."""
    from engine.appc.math import TGPoint3
    p = TGPoint3(v[0], v[1], v[2])
    if rot is not None:
        p.MultMatrixLeft(rot)
    m = math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z) or 1.0
    return (p.x / m, p.y / m, p.z / m)


def _rotate_vec(v: Vec3, rot) -> Vec3:
    """R · v for a vector, preserving magnitude (no normalize)."""
    from engine.appc.math import TGPoint3
    p = TGPoint3(v[0], v[1], v[2])
    if rot is not None:
        p.MultMatrixLeft(rot)
    return (p.x, p.y, p.z)


def _cylinder(center: Vec3, axis: Vec3, radius: float, length: float) -> dict:
    return {
        "center": center,
        "axis": axis,
        "radius": float(radius),
        "length": float(length),
        "color": GLOW_COLOR,
    }


def _box(center: Vec3, ex: Vec3, ey: Vec3, ez: Vec3, color=GLOW_COLOR) -> dict:
    return {"center": center, "ex": ex, "ey": ey, "ez": ez, "color": color}


def _basis_from(forward: Vec3, up: Vec3) -> Tuple[Vec3, Vec3, Vec3]:
    """Normalized box-local (right, forward, up), right = normalize(forward x up).

    Defensive: forward/up are normalized even though the rotate tool already
    hands back orthonormal vectors, so a malformed authored orientation still
    yields a usable (if degenerate-safe) basis rather than a garbage box.
    """
    def _norm(v: Vec3) -> Vec3:
        m = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return (v[0] / m, v[1] / m, v[2] / m)

    f = _norm(forward)
    u = _norm(up)
    r = (f[1] * u[2] - f[2] * u[1],
         f[2] * u[0] - f[0] * u[2],
         f[0] * u[1] - f[1] * u[0])
    return _norm(r), f, u


def _world_dir(ship, body_axis: Vec3) -> Vec3:
    """R · body_axis (rotation-only, no translation), normalized. Guards a
    zero/degenerate authored axis: DebugCone/DebugCylinder normalize the
    axis in GLM and a zero vector there produces NaN, so a zero-length
    (or unrotatable) input falls back to world R·(0,-1,0) — the same
    default light_emitters gives an emitter spec that never set an axis."""
    from engine.appc.math import TGPoint3
    rot = ship.GetWorldRotation() if hasattr(ship, "GetWorldRotation") else None
    m = math.sqrt(body_axis[0] ** 2 + body_axis[1] ** 2 + body_axis[2] ** 2)
    if m < 1e-9:
        body_axis = (0.0, -1.0, 0.0)
        m = 1.0
    p = TGPoint3(body_axis[0], body_axis[1], body_axis[2])
    if rot is not None:
        p.MultMatrixLeft(rot)
    wm = math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z) or 1.0
    return (p.x / wm, p.y / wm, p.z / wm)


def build_emitter_overlay(ship, panel) -> Tuple[List[dict], List[dict], List[dict]]:
    """World-space debug-volume dicts for the currently-SELECTED light
    emitter only (selection-scoped, mirroring build_glow_region_overlay).

    Returns `(spheres, cylinders, cones)` — a point emitter becomes a
    DebugSphere dict (`engine.renderer.set_debug_spheres`); a strip becomes
    a DebugCylinder dict (`set_debug_cylinders`); a cone becomes a DebugCone
    dict (`set_debug_cones`, Task 8). Empty lists when nothing is selected
    (no `panel._selected_emitter`) or the selection no longer resolves to a
    live spec (removed since selection)."""
    spheres: List[dict] = []
    cylinders: List[dict] = []
    cones: List[dict] = []
    if ship is None or not hasattr(ship, "GetWorldLocation"):
        return spheres, cylinders, cones
    sel = getattr(panel, "_selected_emitter", None)
    if sel is None:
        return spheres, cylinders, cones
    i, j = sel
    spec = panel._effective_emitter(i, j)
    if not spec:
        return spheres, cylinders, cones
    from engine.ui.ship_property_viewer import world_from_body
    center = world_from_body(ship, spec["position"])
    color = tuple(spec["color"])
    kind = spec["kind"]
    if kind == "point":
        spheres.append({"center": center, "radius": float(spec["radius"]),
                         "color": color})
    elif kind == "strip":
        cylinders.append({"center": center, "axis": _world_dir(ship, spec["axis"]),
                          "radius": float(spec["radius"]),
                          "length": float(spec["length"]), "color": color})
    else:  # cone
        upv = spec.get("up") or (0.0, 0.0, 1.0)
        cones.append({"apex": center, "axis": _world_dir(ship, spec["axis"]),
                      "radius": float(spec["radius"]),
                      "radius_y": float(spec.get("radius_y", spec["radius"])),
                      "up": _world_dir(ship, upv),
                      "length": float(spec["length"]), "color": color})
    return spheres, cylinders, cones


def build_glow_region_overlay(ship, selected_name: str = None,
                              show_all: bool = True,
                              pending: dict = None) -> Tuple[List[dict], List[dict]]:
    """World-space debug-volume dicts for baked glow regions on `ship`.

    Returns `(cylinders, boxes)` — cylinder/sphere regions become
    DebugCylinder dicts (`engine.renderer.set_debug_cylinders`); box regions
    become DebugBox dicts (`engine.renderer.set_debug_boxes`).

    Selection-scoped: `show_all` (the Glow Regions toggle) draws every
    subsystem's regions; otherwise only the subsystem whose GetName() matches
    `selected_name` (the SELECTED light node) contributes — so a light's
    wireframe shows ONLY while that light node is the selected element, never
    for its parent subsystem or a different selection. No selection + toggle
    off → ([], []).

    `pending` maps subsystem NAME → a baked-shaped region spec (a staged but
    unsaved Edit Light edit). It is CONSULTED for the spec of a drawn region
    (so a selected light's live edit previews before Save), but presence in
    `pending` does NOT itself force drawing — a previously-edited light no
    longer persists on screen once you select away. Edit Light selects the
    light node it opens on, so the staged edit still previews live. A `None`
    value (a staged light removal) draws nothing for that subsystem — it
    hides the baked region rather than falling back to it.

    Cylinder regions map directly (baked_region_ops pre-shifts the centre by
    the aft extent). Sphere regions are drawn as their circumscribing cylinder
    (radius r, length 2r, centred on the sphere) along the ship body-up axis —
    a wire cage, not an exact sphere, but enough to see position and size.
    Box regions map directly to a world-space oriented wire box: the centre
    plus three body-axis edge vectors carrying the half-extent magnitudes.
    """
    if ship is None or not hasattr(ship, "GetWorldLocation"):
        return [], []
    if not show_all and not selected_name:
        return [], []

    pending = pending or {}
    ship_pos = ship.GetWorldLocation()
    rot = ship.GetWorldRotation() if hasattr(ship, "GetWorldRotation") else None

    out: List[dict] = []
    boxes: List[dict] = []
    for sub in _iter_subsystems(ship):
        name = sub.GetName() if hasattr(sub, "GetName") else ""
        if not show_all and name != selected_name:
            continue
        pos = _position_tuple(sub)
        if name in pending:
            spec = pending[name]
            op = resolve_baked_region(spec, pos) if spec is not None else None
            ops = [op] if op is not None else []
        else:
            prop = sub.GetProperty() if hasattr(sub, "GetProperty") else None
            ops = baked_region_ops(prop, pos, name)
        for op in ops:
            if op[0] == "cylinder":
                _kind, center, axis, radius, length = op
                out.append(_cylinder(
                    _body_to_world(center, ship_pos, rot),
                    _rotate_dir(axis, rot), radius, length))
            elif op[0] == "box":
                _kind, center, half, forward, up = op
                right, fwd, upv = _basis_from(forward, up)
                boxes.append(_box(
                    _body_to_world(center, ship_pos, rot),
                    _rotate_vec((right[0] * half[0], right[1] * half[0],
                                 right[2] * half[0]), rot),
                    _rotate_vec((fwd[0] * half[1], fwd[1] * half[1],
                                 fwd[2] * half[1]), rot),
                    _rotate_vec((upv[0] * half[2], upv[1] * half[2],
                                 upv[2] * half[2]), rot)))
            else:  # sphere
                _kind, center, radius = op
                up = _rotate_dir((0.0, 0.0, 1.0), rot)   # ship body-up
                world_c = _body_to_world(center, ship_pos, rot)
                base = (world_c[0] - up[0] * radius,
                        world_c[1] - up[1] * radius,
                        world_c[2] - up[2] * radius)
                out.append(_cylinder(base, up, radius, 2.0 * radius))
    return out, boxes


def build_part_box_overlay(ship, name, box) -> List[dict]:
    """The selected model part's DERIVED box, as one world-space DebugBox.

    Spec 5.2: selecting a part draws its box on the hull, "so you can see what
    severance will actually test against". `selected_box` reached the CEF
    payload and the JS printed its numbers, but nothing drew it -- so
    selecting a part looked identical to selecting nothing.

    `box` is `((min), (max))` in BODY frame, SHIP units, straight off
    `host_io.model_nodes` (`ship_property_viewer.selected_part_box()`).
    `name` is the NIF node name. Returns `[]` when nothing is selected, so the
    caller can concatenate unconditionally.

    ⚠️ MERGE the result into the ONE `set_debug_boxes` call, never add a
    second: the later call replaces the earlier payload and one overlay
    silently drops the other's boxes.

    IT FOLLOWS THE POSE, and it rotates rather than merely sliding. What
    `part_severance.part_for_live_point` actually tests is this REST box seen
    through the part's own pose, so that is what is drawn: a box
    dragged to a moved centre but left rest-axis-aligned would neither hug a
    45-degree wing nor describe the volume it claims to.

    The rotation is taken by transforming the centre AND the three
    half-extent tips through `part_transform_point(..., part=name)` -- the
    same function every mount uses, reading the same
    the ship's pose state (`articulation.pose_for_part`). Deliberately not a second way of asking what
    pose the part is in: one source of truth is what the wings-down /
    pins-up bug cost. A part with no pose (the head), an unrigged hull, or a
    severed part all fall out as the identity, so the box is simply drawn at
    rest.
    """
    if ship is None or not name or not box:
        return []
    lo, hi = box
    centre = tuple((lo[i] + hi[i]) / 2.0 for i in range(3))
    half = tuple((hi[i] - lo[i]) / 2.0 for i in range(3))

    from engine.appc.articulation import part_transform_point
    posed = part_transform_point(ship, centre, part=name)

    def _edge(axis: int) -> Vec3:
        tip = list(centre)
        tip[axis] += half[axis]
        moved = part_transform_point(ship, tuple(tip), part=name)
        return (moved[0] - posed[0], moved[1] - posed[1], moved[2] - posed[2])

    ship_pos = ship.GetWorldLocation()
    rot = (ship.GetWorldRotation()
           if hasattr(ship, "GetWorldRotation") else None)
    return [_box(_body_to_world(posed, ship_pos, rot),
                 _rotate_vec(_edge(0), rot),
                 _rotate_vec(_edge(1), rot),
                 _rotate_vec(_edge(2), rot),
                 color=PART_BOX_COLOR)]
