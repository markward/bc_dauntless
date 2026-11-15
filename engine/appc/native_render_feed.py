"""Python side of the native render feed (native App layer, Stage 2; spec
docs/superpowers/specs/2026-11-12-native-app-stage2-render-feed-design.md).

This module holds the scaffolding every per-ship render item shares: the
per-item path counts. The stage closed 2026-11-13 (SIG-236): there is no
switch, the native items are the only whole-frame path.

NO GETTER GATE (Mark's ruling 2026-11-13, SIG-235). The contract is the
ORIGINAL Appc: in BC the renderer reads the engine's own C++ state, so a
Python override of an Appc method on a ship or subsystem class was never
seen by it, and the native path that ignores such overrides is the
faithful one; nothing in our own Python layer is a surface to protect.
Every ship with a mirror row runs natively. The per-ship Python bodies are
used only while the mirror is not live (native combat off, or stale
bindings: every ship), for the dev forced glow preview and the SPV's
previewed player, the bindings' own fallbacks, and the routine transients
(note_path's `quiet`).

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

import os
import sys

from engine.appc import native_combat

ITEMS = ("cloak", "running_lights", "ships", "glow", "emitters")

_COUNT_KEYS = ("native_ships", "python_ships", "path_changes")
_counts: dict = {i: {k: 0 for k in _COUNT_KEYS} for i in ITEMS}
#: ROW-LESS SHIPS ARE REFUSED (module docstring), per item and reason.
_REFUSAL_KEYS = ("no_row", "dropped_ref")
_refusals: dict = {i: {k: 0 for k in _REFUSAL_KEYS} for i in ITEMS}
_REFUSAL_TEXT = {
    "no_row": "a ship with no mirror row",
    "dropped_ref": "a subsystem or property the mirror cannot name or hold",
}
# (id(ship), item) -> True (last path native), False (Python) or AWAITING.
_path: dict = {}
# Our design: "reset, awaiting native" (item A). The ship was on the Python
# path, its native attempt reset it (counted), and the binding then fell
# back. It is still on the Python path, but its next native attempt needs
# no reset, and neither path flip from here is another change: the reset
# was this transition's one (spec §6 call 8). Never truthy-tested: compare
# by identity.
AWAITING = object()
_logged: set = set()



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
    is the short text logged with the first such frame."""
    key = (id(ship), item)
    prev = _path.get(key)
    if quiet and not native:
        _counts[item]["python_ships"] += 1
        return False
    # AWAITING stays until the ship is served natively (see AWAITING).
    _path[key] = AWAITING if prev is AWAITING and not native else native
    c = _counts[item]
    c["native_ships" if native else "python_ships"] += 1
    if not native and key not in _logged:
        _logged.add(key)
        sys.stderr.write("[native-render-feed] %s: Python path for %r%s\n"
                         % (item, ship, " (%s)" % reason if reason else ""))
    if prev is None or prev is AWAITING or prev == native:
        return False
    c["path_changes"] += 1
    return True


def forget(ship) -> None:
    """`ship` left the render roster: drop its last paths, so an object
    that later reuses its id() starts as a first sighting."""
    k = id(ship)
    for item in ITEMS:
        _path.pop((k, item), None)
        _logged.discard((k, item))


def counts() -> dict:
    return {i: dict(c) for i, c in _counts.items()}


def refusals() -> dict:
    """The ships refused since the last reset (ROW-LESS SHIPS ARE REFUSED),
    {item: {"no_row" | "dropped_ref": ships}}, every item and reason
    present. 0 in the stock scenes."""
    return {i: dict(r) for i, r in _refusals.items()}


def _refuse(ship, item: str, why: str) -> None:
    """Count one refused ship for `item` and say so once per (item, why)."""
    _refusals[item][why] += 1
    native_combat._log_once(
        ("render-feed-refusal", item, why),
        "native render feed: %s refused %r (%s; refusals %s): nothing is "
        "drawn for it" % (item, ship, _REFUSAL_TEXT[why], why))


def reset_counts(keep_paths: bool = False) -> None:
    """Zero the counts and the refusals and (unless `keep_paths`) forget
    every ship's last path and log-once mark."""
    for c in _counts.values():
        for k in _COUNT_KEYS:
            c[k] = 0
    for r in _refusals.values():
        for k in _REFUSAL_KEYS:
            r[k] = 0
    if keep_paths:
        return
    _path.clear()
    _logged.clear()
    # The emitter registrations are mission-scoped too (reset_mission_state
    # calls this): every ship registers afresh on its next native frame.
    _emit_reg.clear()
    h = native_combat._h
    if h is not None and hasattr(h, "render_feed_emitters_clear"):
        h.render_feed_emitters_clear()


# ── Items C and D: cloak visibility and running-light levels (Task 4) ───────
#
# Neither item keeps per-ship state across frames (the cloak hide is a
# per-frame hull_visibility reason; a level is a pure read), so a path
# change needs no reset: note_path only counts it (spec §6 call 8).


def _live() -> bool:
    """The mirror is live (native_combat._enabled: every row pushed) and
    the bindings are current."""
    return (native_combat._enabled and native_combat._h is not None
            and hasattr(native_combat._h, "render_feed_cloak"))


def _split_rowed(pairs, item, force_python=()):
    """`pairs` [(ship, iid)] -> (rowed [(ship, iid, handle)], python
    [(ship, iid)], refused {iid}), each list in `pairs` order. Iids in
    `force_python` are Python; a row-less ship is refused for `item`
    (ROW-LESS SHIPS ARE REFUSED)."""
    slot = native_combat.slot
    python, rowed, refused = [], [], set()
    for ship, iid in pairs:
        if iid in force_python:
            python.append((ship, iid))
            continue
        h = slot(ship)
        if h is None:
            _refuse(ship, item, "no_row")
            refused.add(iid)
        else:
            rowed.append((ship, iid, h))
    return rowed, python, refused


def cloak(pairs, player):
    """Item C over `pairs` [(ship, iid)] (roster order, scope-hidden ships
    already left out). Returns (decided, python): `decided`
    {iid: (frac, pushed)} for every natively answered ship whose cloak is
    engaged (frac > 0), and `python` the [(ship, iid)] the caller must run
    the Python body for."""
    if not _live():
        for ship, _iid in pairs:
            note_path(ship, "cloak", False)
        return {}, list(pairs)
    rowed, python, _refused = _split_rowed(pairs, "cloak")
    ph = native_combat.slot(player) if player is not None else None
    # The binding is keyed by row position, never by iid: production iids
    # are InstanceId objects compared by identity (render_feed.h CloakRow),
    # so every answer maps back to the caller's own object here.
    push, hide, fallback = native_combat._h.render_feed_cloak(
        [(h, k) for k, (_s, _i, h) in enumerate(rowed)],
        -1 if ph is None else ph)
    decided = {}
    for k, frac in push:
        decided[rowed[k][1]] = (frac, True)
    for k in hide:
        iid = rowed[k][1]
        if iid not in decided:
            # Hidden and not pushed: a fully cloaked non-player, whose
            # GetTransitionFraction is exactly 1.0 (CLOAKED).
            decided[iid] = (1.0, False)
    back = set(fallback)
    for k, (ship, iid, _h) in enumerate(rowed):
        if k in back:
            python.append((ship, iid))
        note_path(ship, "cloak", k not in back)
    return decided, python


def running_levels(pending, cloak_fracs, now, force_python=()):
    """Item D over `pending` [(ship, iid, phase)]. Returns (levels, python):
    `levels` {iid: level} for
    the natively answered ships, `python` the [(ship, iid, phase)] the
    caller must run the Python body for. Every ship runs Python when
    `cloak_fracs` is None (the native item needs this frame's cloak item
    fractions) or the dev-only forced glow preview is on (OUR design: that
    preview is subsystem_glow.glow_state's, read in Python)."""
    from engine import dev_light_preview
    if (cloak_fracs is None or not _live()
            or dev_light_preview.forced_glow_state() is not None):
        for ship, _iid, _ph in pending:
            note_path(ship, "running_lights", False)
        return {}, list(pending)
    phase_of = {iid: ph for _ship, iid, ph in pending}
    rowed, python, refused = _split_rowed(
        [(ship, iid) for ship, iid, _ph in pending], "running_lights",
        force_python)
    # Keyed by row position, as cloak(): the iids (and cloak_fracs' keys)
    # are the caller's InstanceId objects and never cross the binding.
    fracs = {}
    for k, (_s, iid, _h) in enumerate(rowed):
        f = cloak_fracs.get(iid)
        if f is not None:
            fracs[k] = f
    levels, fallback = native_combat._h.render_feed_running_levels(
        [(h, k, phase_of[iid]) for k, (_s, iid, h) in enumerate(rowed)],
        fracs, now)
    out = {rowed[k][1]: lv for k, lv in levels}
    py = [(ship, iid, phase_of[iid]) for ship, iid in python]
    py.extend((rowed[k][0], rowed[k][1], phase_of[rowed[k][1]])
              for k in fallback)
    for ship, iid, _ph in pending:
        if iid in refused:
            out[iid] = 0.0              # refused: dark
        else:
            note_path(ship, "running_lights", iid in out)
    return out, py


# ── Item A: the ship render feed (Task 5) ───────────────────────────────────
#
# Per ship: the emissive scale, the sim source (scale, view offset) and the
# interpolation mode, each pushed on a change against a "last pushed" cache.
# A Python-path ship keeps its cache in the session (emissive_scales,
# sim_sources, interp_modes); a native one in C++ (render_feed.h
# ShipFeedCache). On a path change the caller's `reset` clears both and
# puts the instance's live flag back to the native default, so the new
# path pushes everything once (spec §6 call 8).

# The differential's record of what the binding applied (a list), None in
# production (tests/helpers/render_feed_diff.py).
_op_log = None
# Nothing here lists what the native cache holds: each render_feed_ships
# call keeps only the instances it served (render_feed.h ShipFeedCache), and
# the removal sites and path changes forget the rest (forget_iid).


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


def ships(pairs, player_iid, player_interpolated, hd_boost, model_scale,
          reset, force_python=()):
    """Item A over `pairs` [(ship, iid)] (roster order). Returns (covered, python): `covered` the iids the binding served
    (applied to the renderer already), `python` the [(ship, iid)] the
    caller must run the Python body for. `reset(ship, iid)` is called for
    every ship whose path changed, before its new path runs. Every ship runs
    Python while the dev-only forced glow preview is on (OUR design, spec
    §6 call 10), and `force_python` iids (the SPV's previewed player)."""
    from engine import dev_light_preview
    rowed = []
    if not _live() or dev_light_preview.forced_glow_state() is not None:
        python = list(pairs)
    else:
        rowed, python, _refused = _split_rowed(pairs, "ships", force_python)
        if rowed:
            ok, view = _view_handle()
            if not ok:
                python.extend((s, i) for s, i, _h in rowed)
                rowed = []
    covered = []
    if rowed:
        # Python -> native: the reset runs before the binding pushes, once
        # and counted. A row the binding then rejects stays AWAITING, so a
        # row it rejects every frame is not reset every frame.
        for ship, iid, _h in rowed:
            key = (id(ship), "ships")
            if _path.get(key) is False:
                reset(ship, iid)
                _path[key] = AWAITING
                _counts["ships"]["path_changes"] += 1
        fallback = native_combat._h.render_feed_ships(
            [(h, iid) for _s, iid, h in rowed], native_combat._beam_frames(),
            player_iid, bool(player_interpolated), hd_boost, model_scale,
            view, _op_log)
        fb = set(fallback)
        for k, (ship, iid, _h) in enumerate(rowed):
            if k in fb:
                python.append((ship, iid))
            else:
                covered.append(iid)
                note_path(ship, "ships", True)
    # Native -> Python (a fallback included): reset before the Python body.
    for ship, iid in python:
        if note_path(ship, "ships", False):
            reset(ship, iid)
    return covered, python


def player_interp_mode(player, iid, live, xform_buf, force_python=()) -> bool:
    """The frame's pre-sync player mode through the native cache when the
    player's item runs natively (so the sync sends nothing twice); False
    when the caller must run host_loop._set_interp_mode. The path is last
    frame's, or on first sight the one ships() will take (the same split:
    a row, the forced preview; a binding fallback cannot be foreseen and
    costs one repeated push). `force_python` is the sync's. A row-less
    player answers True with nothing pushed: ships() refuses it (ROW-LESS
    SHIPS ARE REFUSED, counted there)."""
    if not _live() or iid in force_python:
        return False
    h = native_combat.slot(player)
    if h is None:
        return True
    if not isinstance(iid, native_combat._h.InstanceId):
        return False
    path = _path.get((id(player), "ships"))
    if path is None:
        from engine import dev_light_preview
        path = dev_light_preview.forced_glow_state() is None
    if path is not True:            # False or AWAITING: the Python cache
        return False
    native_combat._h.render_feed_interp_mode(h, iid, bool(live), _op_log)
    xform_buf.note_tracked((iid,))
    return True


def forget_iid(iid) -> None:
    """The render instance left (or was realized afresh): every native item
    forgets it (item A's "last pushed", item B's glow state, item E's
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
        parent = getattr(sub, "_parent_subsystem", None)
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
                   for c in list(getattr(sub, "_children", ()) or ()))
    return dis is ShipSubsystem.IsDisabled and des is ShipSubsystem.IsDestroyed


#: _glow_regions' / _emit_specs' answer for a subsystem (or its parent
#: system) with no Subsystem row: the ship is refused (dropped_ref).
ROWLESS = object()


def _sub_rowless(sub) -> bool:
    """`sub`, or its parent system, has no Subsystem row (ROW-LESS SHIPS
    ARE REFUSED: the region's or light's ship is refused)."""
    sub_kind = native_combat._kind("Subsystem")
    for obj in (sub, getattr(sub, "_parent_subsystem", None)):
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


def glow(pairs, controllers, player, now, player_throttle, player_warp,
         force_python=()):
    """Item B over `pairs` [(ship, iid)] (roster order) and `controllers`
    {iid: ShipGlowController}. Returns the [(ship, iid, ctrl)]
    whose ShipGlowController.update the caller must run; the rest the
    binding stepped and pushed already. `player_throttle` / `player_warp`
    are the player's notch fraction and warp envelope (spec §6 call 5).
    Every ship runs Python while the dev forced glow preview is on (OUR
    design, spec §6 call 10: glow_state reads it), and `force_python` iids
    (the SPV's previewed player). On a path change the new path starts
    from a fresh state, once (spec §6 call 8)."""
    todo = []
    for ship, iid in pairs:
        ctrl = controllers.get(iid)
        if ctrl is not None:
            todo.append((ship, iid, ctrl))
    if not todo:
        return []
    from engine import dev_light_preview
    rowed = []
    if not _live() or dev_light_preview.forced_glow_state() is not None:
        python = todo
    else:
        rowed, python = _glow_split(todo, force_python)
    if rowed:
        rows = []
        player_row = -1
        for k, (ship, iid, ctrl, h, register) in enumerate(rowed):
            if register:
                # First sight, a new controller or Python -> native: a fresh
                # native state (the renderer may hold a warp gain the
                # Python path pushed: warp_unknown).
                gkey = (id(ship), "glow")
                from_python = _path.get(gkey) is False
                native_combat._h.render_feed_glow_register(
                    h, iid, ctrl._native_regs, from_python)
                ctrl._native_reg = True
                if from_python:
                    # Our design (item A's shape): this was the transition's
                    # reset, counted once. A row the binding then rejects
                    # stays AWAITING, so it is not registered every frame.
                    _path[gkey] = AWAITING
                    _counts["glow"]["path_changes"] += 1
            if ship is player:
                player_row = k
            rows.append((h, iid))
        fallback, refused = native_combat._h.render_feed_glow_update(
            rows, now, player_row, player_throttle, player_warp, _op_log)
        fb, rf = set(fallback), set(refused)
        for k, (ship, iid, ctrl, _h, _r) in enumerate(rowed):
            if k in fb:
                python.append((ship, iid, ctrl))
            elif k in rf:
                _refuse(ship, "glow", "dropped_ref")
            else:
                note_path(ship, "glow", True)
    for ship, iid, ctrl in python:
        if note_path(ship, "glow", False):
            ctrl._reset_state()         # native -> Python: a fresh state
    return python


def _glow_split(todo, force_python):
    """`todo` [(ship, iid, ctrl)] -> (rowed [(ship, iid, ctrl, handle,
    register)], python [(ship, iid, ctrl)]). Python: a controller whose
    regions the mirror cannot step, `force_python`, and an iid that is not
    an InstanceId. Refused, in neither (ROW-LESS SHIPS ARE REFUSED): a
    row-less ship, and one with a region subsystem that has no row (its
    regions are checked again next frame)."""
    slot = native_combat.slot
    instance_id = native_combat._h.InstanceId
    cgen = native_combat._children_gen
    python, rowed = [], []
    for ship, iid, ctrl in todo:
        # The binding steps real render instances only (a test's int iid
        # takes the Python path).
        if iid in force_python or not isinstance(iid, instance_id):
            python.append((ship, iid, ctrl))
            continue
        h = slot(ship)
        if h is None:
            _refuse(ship, "glow", "no_row")
            ctrl._native_reg = None     # registers afresh with a row again
            continue
        if ctrl._native_reg is False:
            python.append((ship, iid, ctrl))
            continue
        register = (ctrl._native_reg is None
                    or _path.get((id(ship), "glow")) is False)
        # A _children list moved since this controller's last check (our
        # design: the cheapest trigger the mirror already has): a child
        # added under a region's weapon aggregate is walked by
        # render_feed.cc with the stock rule, so the regions are checked
        # again (_glow_predicates_native).
        if register or ctrl._native_cgen != cgen:
            got = _glow_regions(ctrl)
            if got is ROWLESS:
                # Checked again next frame (a first sight again).
                ctrl._native_reg = None
                _refuse(ship, "glow", "dropped_ref")
                continue
            if got is None:
                ctrl._native_reg = False
                python.append((ship, iid, ctrl))
                continue
            ctrl._native_regs = got
            ctrl._native_cgen = cgen
        rowed.append((ship, iid, ctrl, h, register))
    return rowed, python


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


def _emit_split(pairs, ship_emitters, transient=None, refused=None):
    """`pairs` [(ship, iid)] -> rowed [(pairs index, ship, iid, handle,
    detached_unseen, registration)]: the ships whose lights the binding
    may build. `refused`, when given, collects the pairs indices refused
    (ROW-LESS SHIPS ARE REFUSED: a row-less ship, a subsystem with no
    row). The rest take the Python path: an iid that is not an InstanceId
    and a list that could not register. `transient`, when given, collects
    the ships sent to Python only because a rig's pose table is not in its
    registration's order yet (routine, quiet)."""
    slot = native_combat.slot
    instance_id = native_combat._h.InstanceId
    gen = native_combat._part_gen
    rowed = []
    for k, (ship, iid) in enumerate(pairs):
        if not isinstance(iid, instance_id):
            continue
        h = slot(ship)
        if h is None:
            _refuse(ship, "emitters", "no_row")
            if refused is not None:
                refused.add(k)
            continue
        entries = ship_emitters[iid]
        rec = _emit_reg.get(iid)
        if (rec is None or rec.entries is not entries or rec.h != h
                or rec.gen != gen):
            rec = _emit_register(ship, iid, h, entries)
            if rec is ROWLESS:
                _emit_reg.pop(iid, None)
                _refuse(ship, "emitters", "dropped_ref")
                if refused is not None:
                    refused.add(k)
                continue
            _emit_reg[iid] = rec
        if not rec.ok:
            continue
        # A rig's slots index posed_part_names; the mirror's pose table is
        # in the order native_combat._slot_names records. Learning the leaf
        # re-pushes it in posed_part_names order at once, but a rig whose
        # order changed (a snapshot, restore or reset) or a class that
        # shadows the leaf descriptor keeps its old table until the next
        # step boundary: the Python path, routine and quiet, until then.
        if rec.rigged and native_combat._slot_names.get(h) != rec.names:
            if transient is not None:
                transient.add(ship)
            continue
        rowed.append((k, ship, iid, h, _detached_unseen(ship, rec), rec))
    return rowed


def emitter_lights(ship_instances, ship_emitters, player, frames=None):
    """Item E: this frame's emitter light dicts, every ship's, in roster
    order -- exactly what host_loop._build_emitter_light_render_data
    returns. The frame-level gates are the Python body's own (no ships, no
    lights, Cinematic Lighting off, nothing viewed). Every ship runs the
    Python body while the dev forced glow preview is on (OUR design, spec
    §6 call 10: glow_state reads it). `frames` is the frame's
    _beam_frames() table when the caller built it."""
    from engine import host_loop as hl
    out = []
    if not ship_instances or not ship_emitters:
        return out
    from engine.appc import light_emitters
    if not light_emitters.enabled():
        return out
    from engine.systems import frames as _frames
    if _frames.viewing_set() is None:
        return out
    pairs = [(s, i) for s, i in ship_instances.items()
             if ship_emitters.get(i)]
    if not pairs:
        return out

    def python(prs):
        return hl._build_emitter_light_render_data(dict(prs), ship_emitters,
                                                   player=player)
    from engine import dev_light_preview
    rowed = []
    view = -1
    transient = set()
    refused = set()
    if _live() and dev_light_preview.forced_glow_state() is None:
        ok, view = _view_handle()
        if ok:
            rowed = _emit_split(pairs, ship_emitters, transient, refused)
    if not rowed:
        served = [p for k, p in enumerate(pairs) if k not in refused]
        for ship, _iid in served:
            note_path(ship, "emitters", False, ship in transient)
        return python(served) if served else out
    import App
    player_row = -1
    rows = []
    for n, (_k, ship, iid, h, detached, _rec) in enumerate(rowed):
        if ship is player:
            player_row = n
        rows.append((h, iid, detached))
    # The player's warp envelope (spec §6 call 5): read as the Python body
    # reads it; falsy is "not warping" there too.
    warp = hl._warp_glow_envelope(player) if player_row != -1 else None
    warp = (float(warp[0]), float(warp[1])) if warp else None
    eye = hl._last_camera_eye
    lights, unregistered, reasons = native_combat._h.render_feed_emitter_lights(
        rows, App.g_kUtopiaModule.GetGameTime(), player_row, warp, view,
        native_combat._beam_frames() if frames is None else frames,
        None if eye is None else tuple(eye),
        hl.DYN_LIGHT_FADE_START_GU, hl.DYN_LIGHT_CULL_GU)
    for n in unregistered:
        # The native store dropped it (a row unregistered, a clear): it
        # registers again next frame.
        _emit_reg.pop(rowed[n][2], None)
    native = {}
    rowed_idx = {}
    for n, r in enumerate(rowed):
        native[r[0]] = lights[n]
        rowed_idx[r[0]] = n
    for k, (ship, iid) in enumerate(pairs):
        if k in refused:
            continue                    # nothing drawn for it
        got = native.get(k)
        if got is not None:
            note_path(ship, "emitters", True)
            out.extend(got)
        else:
            # Our design. Quiet: a rig whose table is not in its order yet,
            # an unregistered row (re-registers next frame) and the
            # binding's routine transients (severed or detached part, stale
            # slots). Any other binding reason is loud, with its text.
            n = rowed_idx.get(k)
            why = reasons.get(n) if n is not None else None
            note_path(ship, "emitters", False,
                      ship in transient
                      or (n is not None and why is None),
                      why or "")
            out.extend(python([(ship, iid)]))
    return out
