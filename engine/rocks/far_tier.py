"""What the far tier draws for the viewed set (far-tier plan Task 10).

Python owns the INPUTS; native (renderer.far_*) owns the field. Every frame
`reconcile_with` pushes, each only when it changed:

  far_set_catalogue   once per catalogue root (impostor atlases + view dirs;
                      kind/family/bound and, for the near band's silicate
                      fragments and majors, lod0/lod1 model handles)
  far_set_dials       once, and again on a far_dials NATIVE-key change
  far_set_frame       EVERY frame -- the anchor moves on a region hand-off
  far_set_sources     on a system change, a change in the viewed set's tile
                      sphere sources (set or field list), or a Python-owned
                      far_dials change (population + disc-shape + tile
                      field keys feed density.to_native). Belts (system frame)
                      first, then one view-space sphere per AsteroidField in
                      the viewed set (tile fields, added 2026-10-02).
  far_set_rocks       the flagged mission/breakup rocks, when the list changes

and `reconcile` pushes the near band's own contact player
(rockfield_set_player, every frame) and its shield inflate.

Once the catalogue is pushed and the viewed set has rock content (belt or
field sources, or a flagged catalogue rock), with the far tier on, every
impostor atlas starts decoding on the far pass's worker threads
(far_prefetch_atlases); each reconcile then uploads at most one finished
atlas (far_pump_atlas_uploads(1), whose pending count is the one at the
last frame(): it lags a frame, never early) until none is pending. Without this an
atlas loaded on its rock's first draw, ~120 ms a rock in Debug, mostly PNG
decode + dilate (perf-register P-11). A set with no rocks loads none. The
warp preload does the same for a warp's destination.

A rock is flagged by `note_model` at realise time, with the model path and
scale that were ACTUALLY loaded: a catalogue rock carries its catalogue index
(impostor) and bound radius; a stock asteroid NIF (the catalogue-off or
failed-load fallback) carries index -1 and the stock mesh's radius.

Every native call is wrapped: rendering can never break the frame. Nothing
here reads a path or the catalogue at import.
"""
from __future__ import annotations

import App
from engine import dev_mode
import _dauntless_host as _h
from engine.rocks import catalogue, density, minors, scenery_contact
from engine.rocks import far_dials as fd
from engine.rocks.rock import is_rock
from engine.systems import frames

_ZERO = (0.0, 0.0, 0.0)
_UNSET = object()

# ── Module state (all cleared by reset) ───────────────────────────────────────
_models: dict = {}               # rock -> (catalogue index, radius_mu)
_catalogue_root = None           # root whose catalogue native holds
_near_pushed = 0                 # near-band entries (with LOD handles) in that push
_dials_pushed = False
_dials_dirty = False
_sources_dirty = False
_system = _UNSET                 # system whose sources native holds
_tiles = _UNSET                  # the tile DiscSources native holds
_rocks_pushed = _UNSET           # the last far_set_rocks list
_source_count = 0                # density sources in the last far_set_sources
_prefetch_due = False            # catalogue pushed, atlas prefetch not started
_atlases_pending = 0             # atlases decoding or awaiting upload (0: no pump)

# Finished atlases uploaded per reconcile: each is ~7.6 ms of GL (two 512^2
# atlases with mipmaps), so one a frame keeps every frame clear of a hitch.
_ATLAS_UPLOADS_PER_FRAME = 1


def _swallow(what: str, e: BaseException) -> None:
    dev_mode.log_swallowed("far_tier " + what, e)


# ── Flagging ──────────────────────────────────────────────────────────────────

def note_model(ship, model_path: str, model_scale: float) -> None:
    """Record a realised rock's model. A catalogue rock -> (index, bound
    radius in model units x load scale); a stock asteroid NIF under the
    configured game root -> (-1, STOCK_RADIUS_MU). Anything else (a non-rock,
    a mod's own rock mesh, even one named like a stock NIF) is not recorded,
    and forgets an earlier note for the same ship."""
    if not is_rock(ship):
        return
    idx = catalogue.index_of_path(model_path)
    if idx >= 0:
        rock = catalogue.load()[idx]
        _models[ship] = (idx, rock.bound_radius_m
                         * catalogue.MODEL_UNITS_PER_METRE * float(model_scale))
        return
    # Only a genuine stock NIF under the configured game root has the stock
    # radius; a mod's same-named mesh is its own size (R13's rule).
    stock = catalogue.stock_key(model_path)
    if stock is not None and catalogue._under_game_root(model_path):
        _models[ship] = (-1, catalogue.STOCK_RADIUS_MU[stock])
        return
    _models.pop(ship, None)


def desired_rocks(rock_instances: dict) -> list:
    """[{"instance", "index", "radius_mu"}] for the noted rocks among
    `rock_instances`, in its (insertion) order."""
    out = []
    for rock, iid in rock_instances.items():
        m = _models.get(rock)
        if m is not None:
            out.append({"instance": iid, "index": m[0], "radius_mu": m[1]})
    return out


def frame_for(view_set) -> tuple:
    """(system name, the viewed region's anchor_gu) for a mapped region;
    (None, origin) for the warp set, a one-set frame (Multi*, Starbase 12,
    QuickBattle) and None. There no BELT is pushed; the viewed set's tile
    fields (view-space spheres) and flagged rocks still draw."""
    f = frames.frame_of(view_set)
    if f is None or f.key[0] != "system":
        return None, _ZERO
    return str(f.key[1]), tuple(float(c) for c in f.anchor_gu)


# ── Registry ──────────────────────────────────────────────────────────────────

def on_dials_changed(names) -> None:
    """A native key re-pushes the dials; any other (population / disc
    shape, read by density.to_native) re-pushes the sources. Promotion
    dials (engine.rocks.promotion reads them at use) do neither."""
    global _dials_dirty, _sources_dirty
    names = set(names) - fd.PROMOTION_KEYS
    if names & fd.NATIVE_KEYS:
        _dials_dirty = True
    if names - fd.NATIVE_KEYS:
        _sources_dirty = True


def reset(r=None) -> None:
    """Forget everything (mission swap); r.far_clear() when given."""
    global _catalogue_root, _dials_pushed, _dials_dirty, _sources_dirty
    global _system, _rocks_pushed, _tiles, _near_pushed, _atlases_pending
    global _source_count, _prefetch_due
    _models.clear()
    _belt_cache.clear()
    _catalogue_root = None
    _near_pushed = 0
    _dials_pushed = False
    _dials_dirty = False
    _sources_dirty = False
    _system = _UNSET
    _tiles = _UNSET
    _rocks_pushed = _UNSET
    _source_count = 0
    _prefetch_due = False
    _atlases_pending = 0
    _clear_native_field()
    if fd.on_change() is on_dials_changed:
        fd.set_on_change(None)
    if r is not None:
        try:
            r.far_clear()
        except Exception as e:
            _swallow("clear", e)


# The near band (rock fields) streams these: silicate fragments (small) and
# majors (large). Only they get mesh handles.
_NEAR_FAMILY = "silicate"
_NEAR_KINDS = ("fragment", "major")


def _catalogue_entry(r, rock) -> dict:
    """One far_set_catalogue entry. A near-band rock (silicate fragment or
    major with two LODs) also carries lod0/lod1 model handles, loaded exactly
    as minors._ensure_fragments loads fragments; a failed load omits them
    (the host then leaves that rock out of the near band)."""
    e = {"albedo": rock.impostor_albedo, "normal": rock.impostor_normal,
         "avg_albedo": tuple(rock.avg_albedo), "kind": rock.kind,
         "family": rock.family,
         "bound_radius_mu": rock.bound_radius_m * catalogue.MODEL_UNITS_PER_METRE}
    if (rock.family == _NEAR_FAMILY and rock.kind in _NEAR_KINDS
            and len(rock.lod_paths) >= 2):
        try:
            e["lod0"] = r.load_model(rock.lod_paths[0], [], None, decals=None, scale=1.0)
            e["lod1"] = r.load_model(rock.lod_paths[1], [], None, decals=None, scale=1.0)
        except Exception as ex:
            _swallow("load near rock", ex)
            e.pop("lod0", None)
    return e


def _native_lost_near(r) -> bool:
    """A host re-init (no mission swap) empties the native near catalogue:
    its model handles died with the old session."""
    if not _near_pushed:
        return False
    try:
        return int(r.rockfield_catalogue_size()) == 0
    except Exception as e:
        _swallow("catalogue_size", e)
        return False


def _push_catalogue(r) -> None:
    global _catalogue_root, _near_pushed, _prefetch_due
    root = str(catalogue.catalogue_root())
    if root == _catalogue_root and not _native_lost_near(r):
        return
    try:
        entries = [_catalogue_entry(r, rock) for rock in catalogue.load()]
        r.far_set_catalogue(entries, [tuple(d) for d in catalogue.impostor_view_dirs()])
    except Exception as e:
        _swallow("set_catalogue", e)
        return
    _catalogue_root = root   # pushed: only now, so a failure is retried
    _near_pushed = sum(1 for e in entries if "lod0" in e)
    _prefetch_due = True


def prewarm(r) -> None:
    """Push the catalogue now rather than on the first reconcile: loading
    every near rock's two LOD models was 1.08 s of the first game frame on
    Quick Battle boot. host_loop.run() calls it during the load, behind the
    boot notice. Never raises; a failure leaves the push to the first
    reconcile, as before."""
    try:
        _push_catalogue(r)
    except Exception as e:
        _swallow("prewarm", e)


def _start_atlas_prefetch(r, rocks: list) -> None:
    """Once the viewed set has rock content, start decoding every impostor
    atlas off the main thread (mission load) rather than on each rock's
    first draw. Never while the far tier is off."""
    global _atlases_pending, _prefetch_due
    if not _prefetch_due:
        return
    if _source_count == 0 and not any(d["index"] >= 0 for d in rocks):
        return
    try:
        if not r.far_enabled():
            return
        _prefetch_due = False
        r.far_prefetch_atlases()
        _atlases_pending = 1   # unknown until the first pump
    except Exception as e:
        _swallow("prefetch_atlases", e)
        _atlases_pending = 0   # fail open: atlases load on first draw


def _pump_atlases(r) -> None:
    """Upload at most one finished atlas; stops once none is pending."""
    global _atlases_pending
    if not _atlases_pending:
        return
    try:
        _atlases_pending = int(r.far_pump_atlas_uploads(_ATLAS_UPLOADS_PER_FRAME))
    except Exception as e:
        _swallow("pump_atlas_uploads", e)
        _atlases_pending = 0


def _push_dials(r) -> None:
    global _dials_pushed, _dials_dirty
    if _dials_pushed and not _dials_dirty:
        return
    if not _dials_pushed:
        fd.set_on_change(on_dials_changed)
    _dials_pushed = True
    _dials_dirty = False
    try:
        r.far_set_dials(native_dials())
    except Exception as e:
        _swallow("set_dials", e)


def native_dials() -> dict:
    """The dict far_set_dials takes: far_dials.native()."""
    return fd.native()


def tile_sources(view_set, fields) -> list:
    """One sphere DiscSource per AsteroidField of `fields` that lies in
    `view_set` (a field whose containing set is another set: none), centred
    in view space -- so an unmapped set (Multi7) has its fields too."""
    out = []
    for f in fields:
        if f is None:
            continue
        fset = frames.containing_set(f)
        if fset is not None and fset is not view_set:
            continue
        s = density.tile_field_source(f, view_set, minors._set_name(fset or view_set),
                                      _ZERO)
        if s is not None:
            out.append(s)
    return out


def _push_sources(r, system, tiles) -> None:
    global _system, _sources_dirty, _tiles, _source_count
    if system == _system and tiles == _tiles and not _sources_dirty:
        return
    _system = system
    _tiles = tiles
    _push_native_tiles(tiles)
    _sources_dirty = False
    try:
        belts = density.sources_for_system(system) if system else []
        sources = [density.to_native(s) for s in belts + list(tiles)]
        r.far_set_sources(sources)
        _source_count = len(sources)
    except Exception as e:
        _swallow("set_sources", e)


def reconcile_with(r, view_set, rock_instances: dict, fields=()) -> None:
    """The testable core of `reconcile` (far-tier plan Task 10). `fields`:
    the viewed set's AsteroidFields (tile fields)."""
    global _rocks_pushed
    _push_catalogue(r)
    _push_dials(r)
    system, anchor = frame_for(view_set)
    try:
        r.far_set_frame(system, anchor)
    except Exception as e:
        _swallow("set_frame", e)
    try:
        tiles = tile_sources(view_set, fields)
    except Exception as e:
        _swallow("tile_sources", e)
        tiles = []
    _push_sources(r, system, tiles)
    rocks = desired_rocks(rock_instances)
    if rocks != _rocks_pushed:
        _rocks_pushed = rocks
        try:
            r.far_set_rocks(rocks)
        except Exception as e:
            _swallow("set_rocks", e)
    _start_atlas_prefetch(r, rocks)
    _pump_atlases(r)


def reconcile(session, r) -> None:
    """Per frame, from host_loop._reconcile_scene: the viewed set's rocks
    (realised, not scope-hidden, in the viewed frame) and AsteroidFields --
    gathered exactly as minors.reconcile does. Never raises."""
    try:
        view = frames.viewing_set()
        hidden = getattr(session, "scope_hidden", ())
        instances = getattr(session, "ship_instances", {}) or {}
        rocks = {}
        for ship, iid in list(instances.items()):
            if not is_rock(ship) or iid in hidden:
                continue
            pSet = frames.containing_set(ship)
            if (pSet is not None and pSet is not view
                    and frames.offset_between(view, pSet) is None):
                continue
            rocks[ship] = iid
    except Exception as e:
        _swallow("gather", e)
        return
    # Fields in their own try: a failure costs only the tile fields, never
    # the frame or rock pushes.
    fields = []
    try:
        if view is not None:
            for o in view.GetClassObjectList(App.CT_ASTEROID_FIELD):
                f = App.AsteroidField_Cast(o)
                if f is not None:
                    fields.append(f)
    except Exception as e:
        _swallow("gather fields", e)
        fields = []
    try:
        reconcile_with(r, view, rocks, fields)
    except Exception as e:
        _swallow("reconcile", e)
    # The near band's OWN player, every frame: it streams around it and
    # collides with it whether or not Minor Rocks is on (the minors' player
    # is pushed only by minors.reconcile_with, which returns early when that
    # tier is off). None when scope-hidden (a cutscene in another frame), as
    # minors.reconcile does.
    try:
        player = getattr(session, "player", None)
        iid = instances.get(player) if player is not None else None
        if iid in hidden:
            iid = None
        r.rockfield_set_player(iid)
    except Exception as e:
        _swallow("set_player", e)
    # The near band's player contact box: inflated to the shield bubble while
    # shields are up (rock-fields Task 8, engine/rocks/scenery_contact.py).
    try:
        r.rockfield_set_shield_inflate(
            scenery_contact.shield_inflate(getattr(session, "player", None)))
    except Exception as e:
        _swallow("set_shield_inflate", e)


# ── Space dust inside rock fields (Mark, live 2026-10-03) ─────────────────────

_DUST_MAX_MULT = 10.0   # renderer DustPass::kMaxDensityMult (profile 1 -> x10)


def source_strength(source, point_view: tuple, anchor: tuple) -> float:
    """The source's a(x) at `point_view` (viewed-set coordinates): a sphere
    (BC tile field) is 1 inside R(1 - edge) ramping to 0 at R; a belt is
    density.evaluate at the system point anchor + point_view."""
    if source.shape == "sphere":
        d = sum((p - c) ** 2 for p, c in zip(point_view, source.centre_gu)) ** 0.5
        R = float(source.sphere_radius_gu)
        if R <= 0.0 or d >= R:
            return 0.0
        inner = R * (1.0 - min(1.0, max(0.0, float(source.sphere_edge_frac))))
        return 1.0 if d <= inner else (R - d) / (R - inner)
    sys_pt = tuple(a + p for a, p in zip(anchor, point_view))
    return min(1.0, max(0.0, density.evaluate(source, sys_pt)))


def dust_profile_in_field(profile_dust: float, strength: float) -> float:
    """The dust-profile value to push so the dust density is multiplied by
    field_dust_mult at full field strength (linear in between), capped at
    the dust pass's x10. density_mult = 1 + 9 * profile."""
    mult = float(fd.get("field_dust_mult"))
    if strength <= 0.0 or mult <= 1.0:
        return profile_dust
    base = 1.0 + (_DUST_MAX_MULT - 1.0) * profile_dust
    target = min(1.0, (mult * base - 1.0) / (_DUST_MAX_MULT - 1.0))
    return profile_dust + min(1.0, strength) * (target - profile_dust)


_belt_cache: dict = {}


# ── The native subsystems_hidden's inputs (native App layer Stage 5b, B9) ──
# The tiles and the one-system belt cache are pushed to the combat library at
# every writer (_push_sources, reset, _fill_belt) through the bindings
# combat_field_push_tiles / combat_field_push_belt (the system's Profile row
# read by the binding from THE PROFILE TABLE, set_frames.h) /
# combat_field_clear (T20 slice 20-I3b: the native_combat forwarders went).
# Not mirror state: pushed whether or not the mirror is live. A push never
# raises here (a failure -- off the main thread, the bindings refuse -- is
# swallowed and logged; native then finds its copy stale and asks the
# Python). Our design.

def _push_native_tiles(tiles) -> None:
    try:
        _h.combat_field_push_tiles(None if tiles is _UNSET else tiles)
    except Exception as e:
        _swallow("push native tiles", e)


def _push_belt(system) -> None:
    try:
        _h.combat_field_push_belt(system, _belt_cache[system])
    except Exception as e:
        _swallow("push native belt", e)


def _clear_native_field() -> None:
    try:
        _h.combat_field_clear()
    except Exception as e:
        _swallow("clear native field", e)


def _fill_belt(system) -> None:
    """field_strength_at's belt-cache fill (the cache holds one system), and
    its push. The native subsystems_hidden calls it too, where
    field_strength_at would fill (PF12)."""
    _belt_cache.clear()
    _belt_cache[system] = density.sources_for_system(system)
    _push_belt(system)


def field_strength_at(player) -> float:
    """The strongest rock-field a(x) at the player among the viewed set's
    tile fields (as last pushed) and its system's belt. 0 when unknown.
    Never raises."""
    try:
        view = frames.viewing_set()
        if not (_tiles if _tiles is not _UNSET else []):
            # No tile field: only a belt can contribute. Answer 0.0 before
            # any position work when the system has none either.
            system, _anchor = frame_for(view)
            if not system:
                return 0.0
            if system not in _belt_cache:
                _fill_belt(system)
            if not _belt_cache[system]:
                return 0.0
        pset = frames.containing_set(player)
        loc = player.GetWorldLocation()
        p = (loc.x, loc.y, loc.z)
        if pset is not None and pset is not view:
            off = frames.offset_between(view, pset)
            if off is None:
                return 0.0
            p = tuple(a + b for a, b in zip(p, off))
        system, anchor = frame_for(view)
        best = 0.0
        tiles = _tiles if _tiles is not _UNSET else []
        for s in tiles:
            best = max(best, source_strength(s, p, anchor))
        if system:
            if system not in _belt_cache:
                _fill_belt(system)
            for s in _belt_cache[system]:
                best = max(best, source_strength(s, p, anchor))
        return best
    except Exception as e:
        _swallow("field_strength_at", e)
        return 0.0
