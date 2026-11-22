"""Python side of the native render feed (native App layer, Stage 2; spec
docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md).

This module holds the scaffolding every per-ship render item shares: the
per-item path counts (the render roster's since Stage 11+12 Task D1,
below). The stage closed 2026-11-13 (SIG-236): there is no
switch, the native items are the only whole-frame path.

NO GETTER GATE (Mark's ruling 2026-11-13, SIG-235). The contract is the
ORIGINAL Appc: in BC the renderer reads the engine's own C++ state, so a
Python override of an Appc method on a ship or subsystem class was never
seen by it, and the native path that ignores such overrides is the
faithful one; nothing in our own Python layer is a surface to protect.
Every ship with a mirror row runs natively. The per-ship Python bodies are
used only for the dev forced glow preview and the SPV's previewed player,
the bindings' own fallbacks, and the routine transients (note_path's
`quiet`). Whether the mirror is live is never asked (native App layer Stage
7a): configure() runs before the first load and requires every render-feed
binding, and an object has a row only once it is pushed.

ROW-LESS SHIPS ARE REFUSED (native App layer Stage 3e Task 6, spec §4; our
design). A ship with no mirror row (only a test's forget_rows or an
unregistered fake since native_combat._drop went) takes no path at all:
nothing is drawn or pushed for it that frame (a running light reads 0.0,
no cloak shell), counted refusals()[item]["no_row"] and logged once per
item. A glow region or emitter whose subsystem (or that subsystem's parent
system) has no row, or a glow region read the binding meets of a ref the
mirror cannot name or a Property MaxCondition its row could not hold
(Stage 3e Task 3's ok flag; the emitter item never reads it), refuses the
ship the same way: ["dropped_ref"]. A refused ship's
recorded path is left as it was.
"""
from __future__ import annotations

from engine.appc import native_combat
import _dauntless_host as _h

ITEMS = ("cloak", "running_lights", "ships", "glow", "emitters")

# THE RENDER ROSTER (native App layer Stage 11+12 Task D1; spec
# docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md §7.2
# D1). The items iterate native/src/host/render_roster.h, kept by the
# session map's doors (engine/core/tracked_instances.py) in the map's
# order: no (ship, iid) pair list is built here per frame. Each item's
# per-ship split (_split_rowed / _glow_split / _emit_split before D1) is
# host_bindings.cc's, and so are note_path's path byte and log-once mark per
# entry and the counts and refusals below (the roster's). An object that
# leaves the map leaves the roster: its paths go with it (forget() before
# D1), and so does its instance's native state.

# R1's observer (tests/helpers/render_half_scenes.observe_feeds): called
# per kernel run as (name, rows, args, out), the deleted row-taking
# bindings' inputs and outputs. None in production.
_feed_record = None


def note_path(ship, item: str, native: bool, quiet: bool = False,
              reason: str = "") -> bool:
    """Record which path `item` took for `ship` this frame. True on a
    change from the last frame's path (the caller resets that item's
    state); the first sighting is not a change. Counts the change; logs
    once per ship when a ship is on the Python path.

    `quiet` (our design): a routine, transient Python frame (a rig whose
    pose table is not in its order yet, a part severed or detached, stale
    part slots). It is not a path change
    in either direction and never logs: it leaves the ship's recorded path
    as it was (so a later real native -> Python change still counts, and
    turning native again counts nothing). Real changes (a binding
    fallback, the forced preview) stay loud (spec §6 call 8); `reason`
    is the short text logged with the first such frame.

    The path is the roster entry's (render_roster.h): a ship that is not a
    key of the session map is counted and keeps no path (False)."""
    return native_combat._h.render_roster_note_path(
        ship, item, bool(native), bool(quiet), reason)


def counts() -> dict:
    return native_combat._h.render_roster_counts()


def refusals() -> dict:
    """The ships refused since the last reset (ROW-LESS SHIPS ARE REFUSED),
    {item: {"no_row" | "dropped_ref": ships}}, every item and reason
    present. 0 in the stock scenes."""
    return native_combat._h.render_roster_refusals()


def reset_counts(keep_paths: bool = False) -> None:
    """Zero the counts and the refusals and (unless `keep_paths`) forget
    every ship's last path and log-once mark."""
    h = native_combat._h
    if h is None:
        return
    h.render_roster_reset_counts(bool(keep_paths))
    if keep_paths:
        return
    # The emitter registrations are mission-scoped too (reset_mission_state
    # calls this): every ship registers afresh on its next native frame.
    _emit_reg.clear()
    h.render_feed_emitters_clear()


def push_force_python(iids) -> list:
    """The frame's force-python iids for items A and B (the SPV's
    previewed player, spec §6 call 10), pushed once per frame before them;
    returns the [(ship, iid)] entries they force."""
    return native_combat._h.render_roster_force_python(iids)


def forget_dropped(iid) -> None:
    """`iid` left the session map (the session's drop hook): its emitter
    registration goes (the native caches went at the roster's door)."""
    _emit_reg.pop(iid, None)


# ── Items C and D: cloak visibility and running-light levels (Task 4) ───────
#
# Neither item keeps per-ship state across frames (the cloak hide is a
# per-frame bit of the hide mask; a level is a pure read), so a path change
# needs no reset: note_path only counts it (spec §6 call 8). Since native App
# layer Stage 11+12 Task D2 both read the hide mask (native/src/host/
# hide_mask.h): item C skips the render scope's entries, sets the cloak bit,
# keeps each engaged cloak's fraction on its entry and pushes the cloak
# pass's list itself; item D darkens every reason but cloak and spv and
# takes those fractions.


def cloak(player, decide=None):
    """Item C over the roster's entries the render scope does not hide: the
    cloak bit and fraction on every engaged entry, and the cloak pass's list
    pushed to the renderer (all natively). `decide(ship, player)` is the
    per-ship Python body for the entries the kernel hands back
    (host_loop._cloak_decision_python by default)."""
    if decide is None:
        from engine.host_loop import _cloak_decision_python as decide
    native_combat._h.render_feed_cloak(player, decide, _feed_record)


def running_levels(cloak_ran, now, lit=None, preview=(), resend=None):
    """Item D over `lit` ({iid: phase}, session.ship_running_lights) in its
    order. Returns (levels, python): `levels` [(iid, level)] (0.0 for an
    iid with no roster entry or one the hide mask darkens), (iid, None)
    holding the place of each entry in `python`, the [(slot, ship, iid,
    phase)] the caller runs the Python body for and puts at levels[slot].
    `resend(ship, iid, phase)` runs first for each lit, shown entry not in
    `preview` (the SPV's previewed instances, which also run Python, as do
    the spv-hidden ones). EVERY such ship runs Python when `cloak_ran` is
    false (the native item needs this frame's cloak item fractions) or the
    dev-only forced glow preview is on (OUR design: that preview is
    subsystem_glow.glow_state's, read in Python); their paths are noted
    there."""
    from engine import dev_light_preview
    native = (bool(cloak_ran)
              and dev_light_preview.forced_glow_state() is None)
    return native_combat._h.render_feed_running_levels(
        {} if lit is None else lit, preview, native, now, resend,
        _feed_record)


# ── Item A: the ship render feed (Task 5) ───────────────────────────────────
#
# Per ship: the emissive scale, the sim source (scale, view offset) and the
# interpolation mode, each pushed on a change against a "last pushed" cache.
# A Python-path ship keeps its cache in the session (emissive_scales,
# sim_sources, interp_modes); a native one in C++ (render_feed.h
# ShipFeedCache). On a path change the caller's `reset` clears both and
# puts the instance's live flag back to the native default, so the new
# path pushes everything once (spec §6 call 8).

# A record of what the binding applied (a list: R1's observer, tests/
# helpers/render_half_scenes.py), None in production.
_op_log = None
# Nothing here lists what the native cache holds: each render_feed_ships
# call keeps only the instances it served (render_feed.h ShipFeedCache), and
# the roster's drop door and path changes forget the rest.


def _view_handle():
    """(ok, handle): the viewed set's Set handle, -1 for None; ok False
    when a viewed set has no Set row (the table cannot place anything)."""
    from engine.systems import frames
    view = frames.viewing_set()
    if view is None:
        return True, -1
    h = native_combat._slot_of(view)
    if type(h) is not int or (h >> native_combat._KIND_SHIFT) != \
            native_combat._kind("Set"):
        return False, -1
    return True, h


def ships(player_iid, player_interpolated, hd_boost, model_scale, reset):
    """Item A over the roster (roster order). Returns (covered, python):
    `covered` the iids the binding served (applied to the renderer
    already), `python` the [(ship, iid)] the caller must run the Python
    body for. `reset(ship, iid)` is called for every ship whose path
    changed, before its new path runs. Every ship runs Python while the
    dev-only forced glow preview is on (OUR design, spec §6 call 10), and
    the frame's force-python iids (push_force_python: the SPV's previewed
    player)."""
    from engine import dev_light_preview
    forced = dev_light_preview.forced_glow_state() is not None
    ok, view = (True, -1) if forced else _view_handle()
    return native_combat._h.render_feed_ships(
        player_iid, bool(player_interpolated), hd_boost, model_scale,
        forced, ok, view, reset, _op_log, _feed_record)


def player_interp_mode(player, iid, live, xform_buf, force_python=()) -> bool:
    """The frame's pre-sync player mode through the native cache when the
    player's item runs natively (so the sync sends nothing twice); False
    when the caller must run host_loop._set_interp_mode. The path is last
    frame's, or on first sight the one ships() will take (the same split:
    a row, the forced preview; a binding fallback cannot be foreseen and
    costs one repeated push). `force_python` is the sync's. A row-less
    player answers True with nothing pushed: ships() refuses it (ROW-LESS
    SHIPS ARE REFUSED, counted there)."""
    if iid in force_python:
        return False
    h = native_combat.slot(player)
    if h is None:
        return True
    if not isinstance(iid, native_combat._h.InstanceId):
        return False
    path = native_combat._h.render_roster_path(player, "ships")
    if path == 0:                   # first sight
        from engine import dev_light_preview
        native = dev_light_preview.forced_glow_state() is None
    else:
        native = path == 1
    if not native:                  # Python or AWAITING: the Python cache
        return False
    native_combat._h.render_feed_interp_mode(h, iid, bool(live), _op_log)
    xform_buf.note_tracked((iid,))
    return True


def forget_iid(iid) -> None:
    """The render instance was realized afresh (or left; the roster's drop
    door forgets it natively): every native item forgets it (item A's "last pushed", item B's glow state, item E's
    emitter registration)."""
    forget_ships_iid(iid)
    _emit_reg.pop(iid, None)
    h = native_combat._h
    if h is not None and hasattr(h, "render_feed_glow_forget"):
        h.render_feed_glow_forget(iid)
    if h is not None and hasattr(h, "render_feed_emitters_forget"):
        h.render_feed_emitters_forget(iid)


def forget_ships_iid(iid) -> None:
    """Item A changed path for the instance: its native cache forgets its
    "last pushed" (the glow item's state is its own)."""
    h = native_combat._h
    if h is not None and hasattr(h, "render_feed_forget"):
        h.render_feed_forget(iid)


# ── Item B: the subsystem glow controller (Task 6) ──────────────────────────
#
# ShipGlowController.update stepped natively (render_feed.h GlowCache /
# render_feed_glow_update). Registration stays Python: the controller walks
# the SDK's hardpoint properties at spawn (SDK-forced input), and this
# module hands its regions to C++ the first time the ship's glow runs
# natively, and again after every path change (a fresh state: spec §6 call
# 8). A controller rebuilt by the Ship Property Viewer (host_loop.
# refresh_ship_glow) is a new object, so it registers afresh too. The
# per-region state then lives in C++ only; ShipGlowController.update is the
# per-ship Python path (a region the mirror cannot step, the forced
# preview, the SPV's previewed player).


def _glow_predicates_native(sub, depth=0) -> bool:
    """Our design: the region subsystem's IsDisabled / IsDestroyed /
    GetConditionPercentage / GetMaxCondition are exactly the ones
    render_feed.cc ports (fire_gates.h subsystem_class_is_disabled: the
    WeaponSystem aggregate for weapon_kind 1-7, ShipSubsystem's rule
    otherwise), recursing into an aggregate's children; and the region
    subsystem's parent system has a Subsystem row (subsystem_glow.unpowered
    reads it). Port coverage of our own stock classes, checked once per
    registration."""
    from engine.appc.subsystems import ShipSubsystem
    from engine.appc.weapon_subsystems import WeaponSystem
    cls = type(sub)
    if depth == 0:
        parent = _h.subsystem_parent_subsystem(sub)
        if parent is not None:
            ph = native_combat._slot_of(parent)
            if type(ph) is not int or (ph >> native_combat._KIND_SHIFT) \
                    != native_combat._kind("Subsystem"):
                return False
    if (getattr(cls, "GetConditionPercentage", None)
            is not ShipSubsystem.GetConditionPercentage
            or getattr(cls, "GetMaxCondition", None)
            is not ShipSubsystem.GetMaxCondition):
        return False
    dis = getattr(cls, "IsDisabled", None)
    des = getattr(cls, "IsDestroyed", None)
    if 1 <= native_combat._weapon_kind_of_class(cls) <= 7:
        if dis is not WeaponSystem.IsDisabled or \
                des is not WeaponSystem.IsDestroyed or depth > 32:
            return False
        return all(_glow_predicates_native(c, depth + 1)
                   for c in _h.subsystem_children(sub))
    return dis is ShipSubsystem.IsDisabled and des is ShipSubsystem.IsDestroyed


#: _glow_regions' / _emit_specs' answer for a subsystem (or its parent
#: system) with no Subsystem row: the ship is refused (dropped_ref).
ROWLESS = object()


def _sub_rowless(sub) -> bool:
    """`sub`, or its parent system, has no Subsystem row (ROW-LESS SHIPS
    ARE REFUSED: the region's or light's ship is refused)."""
    sub_kind = native_combat._kind("Subsystem")
    for obj in (sub, _h.subsystem_parent_subsystem(sub)):
        if obj is None:
            continue
        h = native_combat._slot_of(obj)
        if type(h) is not int or (h >> native_combat._KIND_SHIFT) != sub_kind:
            return True
    return False


def _glow_regions(ctrl):
    """[(region idx, Subsystem handle, boost, warp)] for `ctrl`'s
    regions; ROWLESS when a region's subsystem (or its parent system) has
    no Subsystem row (the ship is refused); None when one has predicates
    render_feed.cc does not port: that controller stays on the Python
    path."""
    regs = []
    for reg in ctrl._regions:
        sub = reg["sub"]
        if _sub_rowless(sub):
            return ROWLESS
        h = native_combat._slot_of(sub)
        if not _glow_predicates_native(sub):
            return None
        regs.append((int(reg["idx"]), h, bool(reg["boost"]),
                     bool(reg["warp"])))
    return regs


def _glow_check(ctrl, cgen) -> int:
    """`ctrl`'s regions checked (registration, or native_combat.
    _children_gen moved since its last check): 0 the mirror can step them
    (`_native_regs`, `_native_cgen` set), 1 it cannot (`_native_reg`
    False: the Python path until a new controller), 2 a region's subsystem
    (or its parent system) has no row (`_native_reg` None: checked again
    next frame; the ship is refused, dropped_ref)."""
    got = _glow_regions(ctrl)
    if got is ROWLESS:
        ctrl._native_reg = None
        return 2
    if got is None:
        ctrl._native_reg = False
        return 1
    ctrl._native_regs = got
    ctrl._native_cgen = cgen
    return 0


def glow(controllers, player, now, player_throttle, player_warp):
    """Item B over the roster (roster order) and `controllers`
    {iid: ShipGlowController}. Returns the [(ship, iid, ctrl)]
    whose ShipGlowController.update the caller must run; the rest the
    binding stepped and pushed already. `player_throttle` / `player_warp`
    are the player's notch fraction and warp envelope (spec §6 call 5).
    Every ship runs Python while the dev forced glow preview is on (OUR
    design, spec §6 call 10: glow_state reads it), and the frame's
    force-python iids (push_force_python: the SPV's previewed player). A
    controller whose regions the mirror cannot step, or an iid that is not
    an InstanceId, runs Python; a row-less ship, or one with a region
    subsystem that has no row, is refused. On a path change the new path
    starts from a fresh state, once (spec §6 call 8)."""
    if not controllers:
        return []
    from engine import dev_light_preview
    forced = dev_light_preview.forced_glow_state() is not None
    return native_combat._h.render_feed_glow_update(
        controllers, player, now, player_throttle, player_warp, forced,
        native_combat._children_gen, _glow_check, _op_log, _feed_record)


# ── Item E: the subsystem emitter lights (Task 7) ───────────────────────────
#
# host_loop._build_emitter_light_render_data built natively
# (render_feed.h render_feed_emitter_lights), per ship. Registration stays
# Python (our design): host_loop._build_ship_emitter_cache walks the SDK's
# hardpoint properties at spawn (SDK-forced input) into session.
# ship_emitters, and this module hands an instance's list to C++ the first
# time the ship's lights run natively, again whenever session.ship_emitters
# holds another list for it (spawn, the SPV's refresh_ship_emitters, any
# assignment), whenever the part-map generation moved (each light's part
# is re-resolved: Python's rule, part_severance.part_for_mount on the
# light's own position) and whenever the native store dropped it (a row
# unregistered). The item keeps no per-ship state across frames, so a path
# change needs no reset: note_path only counts it (spec §6 call 8).
#
# The lights come back exactly as the Python body builds them, BODY frame,
# tagged with the caller's own InstanceId object; the renderer resolves
# them through the hull's own matrix in frame(). Python appends each
# Python-path ship's lights in roster order, so the blend's budget (which
# keeps a prefix) picks the same lights as before.

_emit_reg: dict = {}        # InstanceId -> _EmitReg (its last registration)


class _EmitReg:
    """What was registered for an instance: the session list (by identity),
    the ship's row, the part generation, whether it registered (`ok`
    False: the list stays on the Python path until something above
    changes), and for an ok one whether its slots resolved against posed
    part names (`rigged`) and which (`names`, posed_part_names: the order
    its slots index), and the part names its lights sit on inside the pose
    table (`listed`) and outside it (`unlisted`)."""

    __slots__ = ("entries", "h", "gen", "ok", "rigged", "names", "listed",
                 "unlisted")

    def __init__(self, entries, h, gen):
        self.entries = entries
        self.h = h
        self.gen = gen
        self.ok = False
        self.rigged = False
        self.names = ()
        self.listed = frozenset()
        self.unlisted = frozenset()


_POINT_KEYS = ("position", "color", "radius", "intensity")
_SHAPES = (
    (_POINT_KEYS, 0),
    (_POINT_KEYS + ("position_b",), 1),
    (_POINT_KEYS + ("direction", "up", "spot_tan_x", "spot_tan_y"), 2),
)
_ZERO3 = (0.0, 0.0, 0.0)


def _vec3(v) -> bool:
    return (type(v) is tuple and len(v) == 3
            and all(type(c) is float for c in v))


def _struct_row(struct):
    """(kind, position, position_b, color, direction, up, radius,
    intensity, spot_tan_x, spot_tan_y) for an emitter_spec_to_struct dict
    of exactly one kind's keys, in its order, every value a float or a
    3-tuple of floats; None for anything else (the Python path: the native
    dict could not be the same)."""
    if type(struct) is not dict:
        return None
    keys = tuple(struct)
    for want, kind in _SHAPES:
        if keys == want:
            break
    else:
        return None
    for k in keys:
        v = struct[k]
        if k in ("radius", "intensity", "spot_tan_x", "spot_tan_y"):
            if type(v) is not float:
                return None
        elif not _vec3(v):
            return None
    g = struct.get
    return (kind, struct["position"], g("position_b", _ZERO3),
            struct["color"], g("direction", _ZERO3), g("up", _ZERO3),
            struct["radius"], struct["intensity"], g("spot_tan_x", 0.0),
            g("spot_tan_y", 0.0))


def _emit_specs(ship, iid, entries):
    """(emitters for render_feed_emitters_set, names, listed, unlisted)
    for the `_build_ship_emitter_cache` list `entries`; ROWLESS when a
    subsystem (or its parent system) has no Subsystem row (the ship is
    refused); None when one cannot be built natively: predicates
    render_feed.cc does not port, a struct of another shape, a non-number
    intensity or phase."""
    from engine.appc import articulation
    from engine.appc.part_severance import part_for_mount
    # host_loop._part_pose_at's resolution, minus its severed structure-part
    # test (the native item reads the mask per frame): no names -> no part;
    # else part_for_mount on the LIGHT's own position (never its parent's
    # SetPhysicalParent), indexed in posed_part_names.
    names = articulation.posed_part_names(ship)
    leaf = articulation.leaf_for(ship) if names else None
    listed, unlisted = set(), set()
    out = []
    for (sub, is_impulse, is_warp, phase, spec, struct) in entries:
        if _sub_rowless(sub):
            return ROWLESS
        sh = native_combat._slot_of(sub)
        if not _glow_predicates_native(sub):
            return None
        row = _struct_row(struct)
        if row is None or type(phase) not in (int, float):
            return None
        base = spec["intensity"]
        if type(base) not in (int, float):
            return None
        if not names:
            slot = -1
        else:
            name = part_for_mount(leaf, tuple(spec["position"]), iid)
            if name is None:
                slot = -1
            elif name in names:
                slot = names.index(name)
                listed.add(name)
            else:
                slot = -2
                unlisted.add(name)
        out.append((sh, bool(is_impulse), bool(is_warp), float(phase),
                    float(base), slot) + row)
    return out, tuple(names), frozenset(listed), frozenset(unlisted)


def _emit_register(ship, iid, h, entries):
    """Register `entries` natively for `iid`; returns its _EmitReg, or
    ROWLESS (a subsystem with no row: the ship is refused, and nothing is
    cached, so it is tried again next frame). The resolution may itself
    move the part generation (part_for_mount learns the leaf's model
    through the iid): it is then resolved again, so the stamp names the
    generation the slots were resolved at."""
    for _ in range(3):
        gen = native_combat._part_gen
        rec = _EmitReg(entries, h, gen)
        try:
            got = _emit_specs(ship, iid, entries)
        except Exception as _e:   # noqa: BLE001 - the Python path answers
            from engine import dev_mode
            dev_mode.log_swallowed("native emitter registration", _e)
            return rec
        if got is None or got is ROWLESS:
            return rec if got is None else ROWLESS
        if native_combat._part_gen == gen:
            break
    else:
        return rec
    specs, rec.names, rec.listed, rec.unlisted = got
    rec.rigged = bool(rec.names)
    native_combat._h.render_feed_emitters_set(h, iid, rec.rigged, gen, specs)
    rec.ok = True
    return rec


def _detached_unseen(ship, rec) -> bool:
    """A part one of the ship's lights sits on is detached
    (part_severance.is_detached) where the mirror's pose table cannot show
    it: a part outside the table, or any while the ship is unposed (its
    table is then empty). The binding falls back on it (render_feed.h).
    A ship registered with no part names counts any detached part: names
    can appear since (an SPV-forced pose) with no generation move, and a
    posed one sends it to Python natively anyway. Costs a dict read for a
    ship with no part shot off."""
    det = ship.__dict__.get("_parts_detached")
    if not det:
        return False
    if not rec.rigged:
        return True
    if not rec.unlisted.isdisjoint(det):
        return True
    return (not rec.listed.isdisjoint(det)
            and not native_combat._posed_flag(ship))


def _emit_refresh(ship, iid, h, entries):
    """Register `entries` for `iid` again (the list, the row or the part
    generation moved): its _EmitReg, kept in `_emit_reg`; None when a
    subsystem has no row (the ship is refused, dropped_ref: nothing is
    cached, so it is tried again next frame)."""
    rec = _emit_register(ship, iid, h, entries)
    if rec is ROWLESS:
        _emit_reg.pop(iid, None)
        return None
    _emit_reg[iid] = rec
    return rec


def emitter_lights(ship_emitters, player):
    """Item E: this frame's emitter light dicts, every ship's, in roster
    order -- exactly what host_loop._build_emitter_light_render_data
    returns. The frame-level gates are the Python body's own (no ships, no
    lights, Cinematic Lighting off, nothing viewed). Every ship runs the
    Python body while the dev forced glow preview is on (OUR design, spec
    §6 call 10: glow_state reads it). The frames are the Set rows'
    (frames_table.h)."""
    from engine import host_loop as hl
    if not ship_emitters:
        return []
    from engine.appc import light_emitters
    if not light_emitters.enabled():
        return []
    from engine.systems import frames as _frames
    if _frames.viewing_set() is None:
        return []
    from engine import dev_light_preview
    ok, view = False, -1
    if dev_light_preview.forced_glow_state() is None:
        ok, view = _view_handle()
    import App
    eye = hl._last_camera_eye

    def python(prs):
        return hl._build_emitter_light_render_data(prs, ship_emitters,
                                                   player=player)
    return native_combat._h.render_feed_emitter_lights(
        ship_emitters, player, ok, view, App.g_kUtopiaModule.GetGameTime(),
        None if eye is None else tuple(eye), hl.DYN_LIGHT_FADE_START_GU,
        hl.DYN_LIGHT_CULL_GU, native_combat._part_gen, _emit_reg,
        native_combat._slot_names, _emit_refresh, _detached_unseen, python,
        hl._warp_glow_envelope, _feed_record)
