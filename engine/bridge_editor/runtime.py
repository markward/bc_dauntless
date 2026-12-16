"""Applies a bridge's per-bridge lighting document to the renderer — the
PRODUCTION path (spec 2026-10-08-bridge-emitters §7, §9): at bridge load, on
editor edits, and on alert changes. Never raises into the host loop."""
from typing import Optional

from engine import bridge_lighting, dev_mode, host_io
from engine.bridge_editor import lighting_doc as ld
from engine.bridge_editor import (behaviour, glow, light_shapes, lights, materials,
                                  probe_layers)

_WHITE = (1.0, 1.0, 1.0)
_WHITE_TINTS = (_WHITE,) * 5


class BridgeRuntime:
    def __init__(self, io=host_io, eye=None, alert=None):
        self._io = io
        self._eye = eye
        self._alert = alert
        self._iid = None
        self._doc = None
        self._matched = {}
        self._meshes = []
        self._glow_shapes = []
        self._built = None
        self._plan = probe_layers.EMPTY      # spec 2026-10-17 §4.4
        self._plan_quality = None            # the bridge quality it was planned for
        self._fade = behaviour.StateFade()
        self._t = 0.0          # the bridge clock (spec §11.3): paused-aware dt
        # The probe scales last pushed; the default until a bridge says otherwise.
        self._probe_scales = bridge_lighting.probe_scales()
        # The probe tints last pushed (spec 2026-12-16): white until a bridge
        # sets a room colour.
        self._probe_tints = _WHITE_TINTS
        # The overhead shadow (strength, excluded meshes) last pushed for
        # this attach (spec 2026-12-16-bridge-overhead-shadow §5.4); None
        # until one is.
        self._shadow = None
        self._frames = {}
        # The latest push()'s warnings, whoever made it (an editor edit,
        # attach, or tick's quality re-plan, spec 2026-10-17 §4.4): the
        # editor status line reads them. Replaced by every push, never
        # accumulated; [] once detached.
        self.last_warnings = []

    def attach(self, iid):
        """Neither overrides nor spots are cleared by C++ on a mission swap,
        and probe state persists too — so every bridge load pushes fresh
        state for THIS bridge, an empty push when it has no file or no
        matched emitters, never leaving the previous bridge's state live.

        The probe origin/scales (and a capture request) are pushed BEFORE
        the content-hash check and unconditionally: a bridge with no hash
        (not an interior load) still has an eye and must get a fresh
        capture from it, never keep reflecting from whatever bridge was
        attached last.

        The previous bridge's overrides and spots are cleared FIRST, in their
        own guard: if anything after it raises (model_identity, the doc
        load), the old bridge's lights must not stay live on the new one."""
        self._iid, self._doc, self._matched = iid, None, {}
        self._meshes, self._glow_shapes, self._resolved, self._mapped = [], [], {}, frozenset()
        self._frames = {}
        self._built = None
        self._plan, self._plan_quality = probe_layers.EMPTY, None
        try:
            self._clear_io()
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime attach clear", e)
        try:
            info = self._io.model_identity(iid) or {}
            self._meshes = info.get("meshes", [])
            self._io.set_bridge_probe_origin(tuple(self._eye()))
            self._probe_scales = bridge_lighting.probe_scales()
            self._io.set_bridge_probe_scales(self._probe_scales)
            self._probe_tints = _WHITE_TINTS
            self._io.set_bridge_probe_tints(self._probe_tints)
            h = info.get("content_hash", "")
            if not h:
                self.detach()
                self._io.request_bridge_probe_capture()
                return
            loaded = ld.load(h, info.get("source", ""))
            if loaded.error:
                dev_mode.log_swallowed(
                    "bridge lighting doc load", ld.BridgeLightingError(loaded.error))
            doc = loaded.doc
            matched, warnings = ld.match_shapes(doc, info.get("meshes", []))
            for w in warnings:
                dev_mode.log_swallowed(
                    "bridge lighting doc match_shapes", ld.BridgeLightingError(w))
            # A bridge load shows its alert state settled -- no fade.
            self._fade = behaviour.StateFade(behaviour.state_name(self._alert()))
            self.push(doc, matched)
            # A bridge load always captures (a new room, a new eye), even
            # when the pushed overrides/spots equal the previous bridge's.
            self._io.request_bridge_probe_capture()
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime attach", e)

    def _clear_io(self):
        """Everything a bridge leaves in the renderer that C++ never clears
        itself: overrides, lights, glow, the probe plan's glow captures and
        layers, and the overhead shadow (last: a failure there must not
        leave the old bridge's lights live)."""
        self._io.set_bridge_material_overrides(None, [])
        self._io.set_bridge_spots([])
        self._io.set_bridge_area_lights([])
        self._io.set_bridge_glow(None, [])
        self._io.set_bridge_glow_captures(None, [])
        self._io.set_bridge_probe_layers([], [])
        self._shadow = None
        self._io.set_bridge_shadow(None, ld.DEFAULT_SHADOW, [])

    def push(self, doc, matched=None):
        """Re-push overrides, the static spot and area-light lists (geometry +
        probe-capture colours) and the glow table from an edited doc (the live
        editor, or attach()), then this frame's live values; tick() re-pushes the live
        values every frame. Returns warnings: emitter warnings (cap drops by
        name and glows skipped for a missing _emissive map, from
        lights.build, BEFORE the list ever reaches native), plus a separate
        warning if the renderer itself reports spots dropped as invalid.
        These are two unrelated populations -- lights.build already caps the
        rows at MAX_LIGHTS, so whatever set_bridge_spots reports dropped can
        only be non-finite values among the <=32 actually sent, never a
        restatement of the cap count. Builds tuples from a doc that is
        already schema-validated, but the push to the native side still goes
        through a guard -- a value that slips past validation (or a
        stale/garbage instance id) must not raise into the host loop.

        Requests no probe capture itself: every input pushed here (overrides,
        lights, glow captures, layers, probe scales) is part of the probe
        signatures BridgePass derives, so it queues exactly the probes whose
        inputs changed -- time-sliced, the old content showing until each
        lands -- and an editor action that changed nothing (an empty undo, a
        value set to itself) queues none. attach() requests one explicitly
        (a new room). The warnings are also kept as last_warnings."""
        if self._iid is None:
            self.last_warnings = []
            return []
        self._doc = doc
        if matched is not None:
            self._matched = matched
        warnings = []
        try:
            self._push_probe_scales(doc)
            # Each mesh's material: its object's link, else its texture's.
            self._resolved = ld.resolve(doc, self._meshes, self._matched)
            # Meshes whose texture has an `_emissive` map: an unset emission
            # defaults to the map as painted there (behaviour.output).
            self._mapped = frozenset(m["mesh"] for m in self._meshes
                                     if (m.get("maps") or {}).get("emissive"))
            self._io.set_bridge_material_overrides(
                self._iid, materials.overrides(doc, self._resolved))
            # Spec 2026-10-17 §4.4: animated materials share one reflection
            # layer per identical wave, capped by the bridge quality.
            quality = self._io.bridge_quality()
            light_materials = {self._resolved[self._matched[k]]
                               for k, o in doc["objects"].items()
                               if o.get("lights") and k in self._matched
                               and self._matched[k] in self._resolved}
            plan = probe_layers.plan(doc, self._resolved, light_materials, self._mapped,
                                     probe_layers.layer_cap(quality))
            self._plan, self._plan_quality = plan, quality
            built = lights.build(doc, self._matched, self._resolved,
                                 self._frame_for, self._mapped, plan)
            self._built = built
            spot_list, area_list = built.spot_rows, built.area_rows
            self._glow_shapes, glow_warnings = glow.glow_objects(
                doc, self._resolved, self._meshes)
            self._io.set_bridge_probe_layers(
                [behaviour.state_index(layer.state) for layer in plan.layers],
                [probe_layers.layer_identity(layer) for layer in plan.layers])
            self._io.set_bridge_glow_captures(
                self._iid, glow.captures(self._glow_shapes, plan))
            warnings = (ld.link_mismatches(doc, self._meshes, self._matched)
                        + built.warnings + glow_warnings + plan.warnings)
            for w in warnings:
                dev_mode.log_swallowed(
                    "bridge lighting emitters", ld.BridgeLightingError(w))
            # A projecting spot goes with its projection in ONE call (spec
            # 2026-12-14-bridge-spot-texture-projection): rows are named by
            # their index in spot_list. Nothing projecting: the plain call.
            if built.spot_projections:
                dropped = self._io.set_bridge_spots(
                    spot_list, self._iid, built.spot_projections)
            else:
                dropped = self._io.set_bridge_spots(spot_list)
            if dropped:
                msg = f"{dropped} bridge light(s) dropped as invalid (non-finite values)"
                warnings.append(msg)
                dev_mode.log_swallowed(
                    "bridge lighting spots dropped", ld.BridgeLightingError(msg))
            dropped = self._io.set_bridge_area_lights(area_list)
            if dropped:
                msg = (f"{dropped} bridge area light(s) dropped as invalid "
                       "(zero size or non-finite values)")
                warnings.append(msg)
                dev_mode.log_swallowed(
                    "bridge lighting area lights dropped", ld.BridgeLightingError(msg))
            self._push_live()
            # Last, so a failure here costs only the shadow. The excluded
            # set is part of the shadow maps' signature: the same pair again
            # is not sent.
            shadow = (ld.shadow_strength(doc), ld.shadow_excluded(doc, self._matched))
            if shadow != self._shadow:
                self._shadow = shadow
                self._io.set_bridge_shadow(self._iid, shadow[0], shadow[1])
        except Exception as e:  # noqa: BLE001 - see docstring
            dev_mode.log_swallowed("bridge runtime push", e)
        self.last_warnings = warnings
        return warnings

    def model_reloaded(self):
        """The bridge model was built again from disk under the same instance
        (the editor's Refresh, host_io.reload_bridge_model): which sibling
        maps each mesh has may have changed, and a changed mesh fix may have
        moved geometry. Read the identity again and forget the measured
        frames; the caller pushes its document next. Never raises; a no-op
        when detached."""
        if self._iid is None:
            return
        try:
            info = self._io.model_identity(self._iid) or {}
            self._meshes = info.get("meshes", [])
            self._frames = {}
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime model reloaded", e)

    def _frame_for(self, mesh):
        """The object's light_shapes.Frame (spec §16.2), fetched once per mesh
        per attach: the geometry is static, the eye is the bridge camera's.
        A mesh with no geometry caches as None until the next attach (the
        geometry is static, so a later retry in the same attach would only
        repeat the same failure). Facing uses the eye-oriented normal sum
        (light_shapes.oriented_normal_sum over the raw vertices), never the
        binding's raw winding sum -- DBridge's winding is mixed (spec
        ruling, review item 2)."""
        if mesh not in self._frames:
            got = self._io.bridge_mesh_geometry(self._iid, mesh) if self._iid is not None else None
            if got:
                verts, _raw_normal_sum, area = got
                eye = tuple(self._eye())
                oriented = light_shapes.oriented_normal_sum(verts, eye)
                self._frames[mesh] = light_shapes.frame(verts, oriented, area, eye=eye)
            else:
                self._frames[mesh] = None
        return self._frames[mesh]

    def ambient_scale(self, level) -> Optional[float]:
        """The room light for bridge state `level` (0-4): this bridge's own
        (lighting_doc.room_light -- 0 when it defines lights and sets no
        level), or None for the engine default (bridge_lighting)."""
        if self._doc is None:
            return None
        return ld.room_light(self._doc, behaviour.state_name(level))

    def ambient_tint(self, level) -> Optional[tuple]:
        """The room colour (r, g, b) for bridge state `level` (0-4): this
        bridge's own (lighting_doc.room_colour), or None with no doc or no
        colour for that state (white, bridge_lighting.bridge_ambient_tint)."""
        if self._doc is None:
            return None
        return ld.room_colour(self._doc, behaviour.state_name(level))

    def _push_probe_scales(self, doc):
        """Each state's reflection probe is captured under the room light of
        that state (the bridge's own, else the default) and its room colour.
        The scales are a probe-signature input: a changed one queues only its own state's base,
        so no capture is requested here."""
        default = bridge_lighting.probe_scales()
        scales = tuple(d if v is None else v for v, d in
                       zip((ld.room_light(doc, behaviour.state_name(i))
                            for i in range(len(default))), default))
        if scales != self._probe_scales:
            self._probe_scales = scales
            self._io.set_bridge_probe_scales(scales)
        # The room colour of each state rides beside its level (spec
        # 2026-12-16): white for a state with none; also a signature input.
        tints = tuple(ld.room_colour(doc, behaviour.state_name(i)) or _WHITE
                      for i in range(len(default)))
        if tints != self._probe_tints:
            self._probe_tints = tints
            self._io.set_bridge_probe_tints(tints)

    def on_alert(self, level):
        """Start the cross-fade to a new bridge state (0-4, spec 2026-10-08-
        bridge-emitters §13.1). The spot list is static -- live colours follow
        on the next tick() -- so nothing is re-pushed and the probes never
        recapture."""
        self._fade.set_state(behaviour.state_name(level))

    def tick(self, dt):
        """Every frame: advance the bridge clock by the paused-aware player
        dt (0 under pause, so pulses and fades freeze) and push this frame's
        glow and live spot colours."""
        if self._iid is None or self._doc is None:
            return
        dt = max(float(dt), 0.0)
        self._t += dt
        self._fade.advance(dt)
        try:
            # A quality change re-plans the layers (spec 2026-10-17 §4.4).
            # The quality is recorded BEFORE the push: a push that fails
            # part-way is logged once, not retried every frame.
            quality = self._io.bridge_quality()
            if quality != self._plan_quality:
                self._plan_quality = quality
                self.push(self._doc)
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime quality replan", e)
        self._push_live()

    def _push_live(self):
        try:
            self._io.set_bridge_glow(
                self._iid, glow.live(self._glow_shapes, self._fade, self._t))
            if self._built is None:
                spot_cols, area_cols = [], []
            else:
                spot_cols, area_cols = lights.live(self._built, self._fade, self._t)
            self._io.set_bridge_spot_colours(spot_cols)
            self._io.set_bridge_area_colours(area_cols)
            self._io.set_bridge_layer_values(
                probe_layers.layer_values(self._plan, self._t))
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime live push", e)

    def detach(self):
        """Clear overrides + spots (never cleared by C++ on its own) and drop
        local state, so a push/on_alert arriving after detach (a straggler
        from the panel, a frame in flight) is a no-op rather than acting on
        the instance that just went away."""
        try:
            self._clear_io()
        except Exception as e:  # noqa: BLE001 - never let bridge data kill the frame
            dev_mode.log_swallowed("bridge runtime detach", e)
        finally:
            self._iid, self._doc, self._matched = None, None, {}
            self._meshes, self._glow_shapes, self._resolved, self._mapped = [], [], {}, frozenset()
            self._frames = {}
            self._built = None
            self._plan, self._plan_quality = probe_layers.EMPTY, None
            self.last_warnings = []
