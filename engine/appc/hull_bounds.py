"""Per-piece hull bounds — the pieces a hull is actually made of.

The pieces are DERIVED, not authored. `compute_model_bounds`
(native/src/renderer/aabb.cc:141) pools the triangles of the WHOLE model into
one soup — deliberately not one soup per mesh, because "a BC mesh is a material
group, not a spatial one" (three of FedStarbase's five shapes each span the
entire station) — then median-splits it along the longest axis of the centroid
spread into at most `kMaxHullBoundLeaves` (128) leaves, and bounds each leaf
with a sphere about its AABB centre.

So these are NOT "an authored bounding sphere per NiTriShape", which is what
this docstring used to claim. BC models carry no collision mesh, and none of
them authors the optional node-level bounding volume; the decomposition here is
ours, computed from the triangle soup at load. That it is spatial rather than
per-mesh is the whole point — a per-mesh split would leave the void under a
starbase's mushroom cap claimed by geometry nowhere near it, which is exactly
the concavity case below.

Descending pieces is also consistent with the original generating several
contacts per collision and reducing them to the two most separated (a single
sphere pair could only ever produce one).

Why it matters: **concavity**. A starbase's docking bay is a void BETWEEN hull
pieces. Measured against the real geometry, `FinishedUndocking` leaves the ship
~125 GU from the starbase centre while the model-wide bound is ~150 GU — so with
one sphere the ship reads as *inside the station* for the whole flight out, and
the collision test reads it as touching the station. Against the pieces the
bay is simply empty space — no special case required. (Collision is the only
consumer: avoidance uses the single model-wide radius, not these pieces.)

Spheres are cached in world units at ``GetScale() == 1`` (raw NIF units times
BC_MODEL_SCALE, the same flat factor `_ship_world_matrix` applies), matching how
`_cache_shield_hull_box` stores the hull AABB. The ship's live position,
rotation and scale are applied on read.
"""

# Attribute name for the cache. Read via __dict__ everywhere below: a plain
# getattr on a TGObject returns a truthy _Stub for a missing attribute, which
# would sail past every "do we have bounds?" guard here.
_ATTR = "_hull_bound_spheres"

def cache_hull_bound_spheres(ship, spheres, iid=None) -> None:
    """Store `spheres` — an iterable of ``(cx, cy, cz, radius)`` in raw model
    (NIF) units, as returned by the host's ``model_bounds()`` — on `ship`.

    Called once at realize time, alongside the shield hull box. Converted to
    world units at scale 1 here so readers never have to know about NIF units.

    `iid` is the SAME render instance `model_bounds()` was read from --
    passed through to `articulation.part_boxes_for`, which derives its boxes
    from `host_io.model_nodes(iid)`. This is realistically the FIRST time
    this ship's leaf ever supplies a real instance id, so this call is what
    warms that per-leaf box cache for every later attribution query against
    any ship of the same class (including ones that never have an iid to
    offer -- see that function's docstring). None (headless, or a caller
    with no instance) just means no tag can be derived yet.

    Each piece is tagged with the articulated part its CENTRE falls on, or
    None. `part_for_point` returns None wherever the part boxes overlap —
    which is most of the hull by design, since a BoP's wing boxes swallow the
    body box at the roots — so the tag is a minority case, and None keeps the
    piece behaving exactly as it did before parts existed.

    The tag is further restricted to parts that can actually MOVE or DETACH
    (the union of `articulation.rig_for`'s part names and
    `articulation.detachable_for`'s keys) — see the comment at the tagging
    site for why.
    """
    from engine.host_loop import BC_MODEL_SCALE
    from engine.appc import articulation
    from engine.appc.part_severance import part_for_point
    s = BC_MODEL_SCALE
    # Attribution is computed ONCE here, never per tick: the pieces and the
    # part boxes are both rest-pose and neither ever changes after load.
    leaf = articulation.leaf_for(ship)
    # A tag means "this piece can move or come off" -- not merely "nearest
    # some named box". The derived boxes carry boxes (e.g. "head", the body
    # box itself) that are boxed for attribution purposes but neither rigged
    # nor detachable, so tagging them would be a no-op forever in both
    # readers AND in the (later) part-transform call each reader makes for a
    # non-None tag. The narrow phase's per-piece cost that matters
    # (collision_geometry.cc hull_spheres_near) is that
    # transform, done BEFORE its distance reject -- untagging inert boxes
    # here keeps them out of that path on every narrow-phase pair, forever,
    # rather than paying a Python call per body piece for a tag that can
    # never fire.
    movable = {p.GetName() for p in articulation.rig_for(leaf)}
    movable.update(articulation.detachable_for(leaf))
    out = []
    for cx, cy, cz, r in spheres:
        if r <= 0.0:
            continue
        c = (cx * s, cy * s, cz * s)
        # `movable` empty (every unrigged hull -- Galaxy, Sovereign, Akira,
        # ...) means the answer would be thrown away below regardless, but
        # part_for_point still forces the first-ever derivation for this leaf
        # (model_parts: an O(nodes^2 + nodes*vertices) C++ sweep). Skip the
        # call outright rather than pay that spawn hitch for a tag that can
        # never fire.
        part = part_for_point(leaf, c, iid) if (leaf and movable) else None
        if part not in movable:
            part = None
        out.append((c, r * s, part))
    ship.__dict__[_ATTR] = tuple(out)
    push_native_pieces(ship)


_PIECES_STATE = "_native_pieces_state"


def push_native_pieces(ship, table_names=None) -> None:
    """Mirror the cached pieces into the C++ collision store, exactly as
    cached (body frame, GU at scale 1). Pieces of a detached part are not
    pushed. `table_names` is the name tuple of the ship's mirror pose table
    (default: derived from has_posed_parts and the C pose names);
    () means the table is empty and every slot is -1. Otherwise a tagged
    piece's slot is its part's index in `table_names`, else -1. A ship with
    no mirror row pushes nothing; no cached pieces clears, while cached
    pieces that are all severed leave an empty entry (the cache is still
    non-empty)."""
    from engine.appc import native_combat as nc
    from engine.appc import part_severance
    h_mod = nc._h
    h = h_mod.handle_of(ship)
    if h is None or not hasattr(h_mod, "combat_coll_set_pieces"):
        return
    cached = ship.__dict__.get(_ATTR) or ()
    if table_names is None:
        if cached and h_mod.part_posed_flag(ship):
            # The names the mirror's table was last pushed with, once the
            # leaf is known (THE SLOT NAMES, part_slots.h): a rig whose order
            # changed keeps its old table until the next resolution, and
            # the pieces must index THAT table. Before the leaf: what
            # _pose_names gives, which is what was pushed.
            table_names = h_mod.part_slot_names(h)
            if table_names is None:
                table_names = h_mod.part_pose_names(ship)
        else:
            table_names = ()
    rows = []
    for c, r, part in cached:
        if part is not None and part_severance.is_detached(ship, part):
            continue
        slot = table_names.index(part) if part is not None \
            and part in table_names else -1
        rows.append((c[0], c[1], c[2], r, slot))
    ship.__dict__[_PIECES_STATE] = table_names
    # Bounds are the CACHE's: a ship whose every piece is severed
    # still has bounds (a narrow-phase miss), so its entry stays, empty.
    h_mod.combat_coll_set_pieces(h, rows, bool(cached))


def sync_native_pieces(ship, table_names) -> None:
    """push_native_pieces, but only when `table_names` differs from what the
    pieces were last pushed against (pose VALUES moving never re-pushes)."""
    if ship.__dict__.get(_PIECES_STATE) == table_names:
        return
    push_native_pieces(ship, table_names)
