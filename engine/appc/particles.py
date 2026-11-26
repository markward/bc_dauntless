# engine/appc/particles.py
"""Real particle controllers behind the SDK Effects.py factory names (Spec A1).

A controller stores keyframe curves + emit params; it does NOT simulate
particles. The renderer (ParticlePass) derives every particle analytically
from these fields each frame. See
docs/superpowers/specs/2026-06-11-particle-backend-a1-smoke-design.md.

NATIVE (native App layer Stage 9+10 Task D3; spec docs/superpowers/specs/
2026-11-19-native-app-stage9-10-design.md §7.2 D3; native/src/host/
particle_core.h, particle_records.h). A controller's numbers live in a
non-GC native record, ``self._prec`` (a ParticleRecord: our design, the
timers' TimerRecord precedent), and its SDK setters, key adders and
analytic lifecycle are C method descriptors
(native/src/host/methods/particle.def). A value is converted with float() / int() when it is SET
(the copy at spawn: our design), where this module's deleted Python stored
the object and converted it when the feed read it. The emit-from object and
the attach node stay in ``__dict__`` (``_emit_from`` / ``_attach_node``,
read by part_severance / hull_breakup and the kind:native spawn) and are
classified into the record by row handle when set. The seed is ONE draw of
the presentation generator P, made in C when the record is made (where
``__init__`` drew it), so a controller made or not never shifts a gameplay
roll.

The registry (``register`` / ``deregister`` / ``advance`` / ``reset`` /
``active``) is C: it keeps the controller OBJECTS in order (``active()``
hands them back) with their records. The render feed is
native_combat.vfx_feed's (host_loop's ``_build_particle_render_data`` is
deleted): an emitter attaches through its row's render instance with the
row's velocity, an unattached one is anchored at its object's store
position (the wreck site) and placed through the Set rows' frames (the Appc
contract: no Python GetWorldLocation / GetVelocity is called). The dead
"tickables" (``register_tickable``, never called) are deleted.
"""

import _dauntless_host as _h

from engine import sprites as _sprites
from engine.appc import c_getters as _c_getters
from engine.appc import texture_anim as _texture_anim

# The stock sheets' grid (8x8; B is the greyscale twin of A) and ExplosionA's
# brightness boost now live in native/assets/sprites/manifest.json
# (stock_explosion_a/b); CreateTarget applies them via engine.sprites.
# SetTextureCells can still override.


def _rec(name, doc):
    """A controller field held in its native record (``self._prec``)."""
    return property(lambda self: getattr(self._prec, name),
                    lambda self, v: setattr(self._prec, name, v), doc=doc)


def _rec_point(name, doc):
    """A point field of the record, read as a fresh TGPoint3 (or None): the
    shape part_severance / hull_breakup and the kind:native spawn read."""
    def get(self):
        p = getattr(self._prec, name)
        if p is None:
            return None
        from engine.appc.math import TGPoint3
        return TGPoint3(*p)
    return property(get, lambda self, v: setattr(self._prec, name, v),
                    doc=doc)


class AnimTSParticleController:
    def __init__(self):
        # The numbers (the SDK setters' values, the keys, the look, the
        # age): the native record. Making it draws the per-emitter hash seed
        # from P (the renderer derives ALL per-particle randomness from it,
        # NOT from the emitter's world position -- a moving emitter must not
        # re-roll its particles every frame).
        self._prec = _h.particle_record()
        self._emit_from = None     # AV object / ship handle (SetEmitFromObject)
        self._attach_node = None   # AttachEffect target
        # Sprite library (spec 2026-10-16 §7). Defaults reproduce today's
        # behaviour exactly; only a library-resolved path changes them.
        self._library_kind = "sprite"   # "sprite" | "native" | "none"
        self._native = None

    # The SDK setters, the key adders and stop_emitting / is_emitting /
    # has_live_particles / _effective_stop_age are C method descriptors:
    # native/src/host/methods/particle.def.

    def CreateTarget(self, path):
        """Bind the target texture. A path the sprite library knows (spec
        2026-10-16 §7: legacy alias, or a stock sheet) applies its entry; a
        path declared through g_kTextureAnimManager gets its grid; anything
        else is used as-is, as before."""
        self._texture_path = path
        ref = _sprites.resolve(path)
        if ref is None:
            grid = _texture_anim.grid_for(path)
            if grid is not None:
                self._atlas_cols, self._atlas_rows = grid
            self._brightness = 1.0
            return
        self._library_kind = ref.kind
        self._native = ref.native
        if ref.kind != "sprite":
            return
        self._texture_path = ref.texture_path
        self._atlas_cols, self._atlas_rows = ref.cols, ref.rows
        self._brightness = ref.brightness
        self._playback = _sprites.PLAYBACK_CODES.get(ref.playback, 0)
        self._fps = ref.fps
        self._size_scale = ref.scale
        self._pivot = ref.pivot
        self._orient = _sprites.ORIENT_CODES.get(ref.orient, 0)

    def __getattr__(self, name):
        # Tolerate any other SDK Set*/Add* call as a harmless no-op so future
        # Effects.py code never crashes the controller. Real attributes are
        # found before __getattr__ fires.
        if name.startswith("Set") or name.startswith("Add"):
            return lambda *a, **k: None
        raise AttributeError(name)

    # The record's fields, by their old attribute names.
    _color_keys = _rec("color_keys", "[(t, r, g, b)], as added.")
    _alpha_keys = _rec("alpha_keys", "[(t, a)], as added.")
    _size_keys = _rec("size_keys", "[(t, s)], as added.")
    _emit_velocity = _rec("emit_velocity", "SetEmitVelocity's value.")
    _angle_variance = _rec("angle_variance", "SetAngleVariance's value.")
    _emit_life = _rec("emit_life", "SetEmitLife's value.")
    _emit_life_variance = _rec("emit_life_variance",
                               "SetEmitLifeVariance's value.")
    _emit_frequency = _rec("emit_frequency", "SetEmitFrequency's value.")
    _effect_life_time = _rec("effect_life_time", "SetEffectLifeTime's value.")
    _inherit = _rec("inherit", "SetInheritsVelocity: 1.0 or 0.0.")
    _draw_old_to_new = _rec("draw_old_to_new", "SetDrawOldToNew: 1 or 0.")
    _texture_path = _rec("texture_path", "CreateTarget's texture path.")
    _emit_pos = _rec_point("emit_pos", "The emit position (body-frame "
                           "attached, else world), a TGPoint3 or None.")
    _emit_dir = _rec_point("emit_dir", "The emit direction, a TGPoint3 or "
                           "None.")
    _emit_radius = _rec("emit_radius", "SetEmitRadius's value.")
    _rv_cone = _rec("rv_cone", "SetUpRandomVelocity's cone.")
    _rv_speed = _rec("rv_speed", "SetUpRandomVelocity's speed.")
    _blend_mode = _rec("blend_mode", "0 = alpha (A1), 1 = additive.")
    _brightness = _rec("brightness", "Per-texture boost, set by CreateTarget.")
    # Texture-sheet animation grid. 1x1 = whole texture (default; hit VFX,
    # plumes). >1 means the texture is an N-column (frames) x M-row
    # (variants) sprite sheet; the renderer steps a per-particle cell
    # (frame from age, row from a per-particle hash).
    _atlas_cols = _rec("atlas_cols", "The sprite sheet's columns.")
    _atlas_rows = _rec("atlas_rows", "The sprite sheet's rows.")
    _playback = _rec("playback", "The sprite library's playback code.")
    _fps = _rec("fps", "The sprite library's loop rate.")
    _size_scale = _rec("size_scale", "The sprite library's size scale.")
    _pivot = _rec("pivot", "The sprite library's quad anchor.")
    _orient = _rec("orient", "The sprite library's orientation code.")
    _roll_rate = _rec("roll_rate", "Billboard tumble, radians/sec.")
    _seed = _rec("seed", "The per-emitter hash seed, drawn from P.")
    _damping = _rec("damping", "A spark's velocity decay (0.0 elsewhere).")
    _tail_length = _rec("tail_length", "A spark's streak length (0.0 "
                        "elsewhere).")
    _duration = _rec("duration", "A spark's emission window (None "
                     "elsewhere).")
    # runtime, owned by the registry
    _effect_age = _rec("effect_age", "The effect's age.")
    _stop_age = _rec("stop_age", "None => still emitting.")


_c_getters.install(AnimTSParticleController)


# ---- EffectController ------------------------------------------------------

class EffectController:
    """Mirror of App.EffectController: quality-level enum + getter.

    BC measured values (q13 dump, CLASS_CONSTANTS["EffectController"] in
    engine/appc/constants_generated.py). LOWEST=0/HIGHEST=4 are not defined
    here -- they are auto-added onto App.EffectController by
    engine.appc.constants_apply.apply_constants, since this class never
    defined them itself."""
    LOW    = 1
    MEDIUM = 2
    HIGH   = 3


def EffectController_GetEffectLevel():
    """Always return HIGH so the SDK takes the high-detail particle path."""
    return EffectController.HIGH


# ---- active registry (native: particle_records.h) --------------------------

#: ``reset()``: drop every controller (mission swap / load).
reset = _h.particles_reset
active_count = _h.particles_active_count
#: ``active()``: the registered controllers, in order, as a new list (the
#: OBJECTS: part_severance / hull_breakup stop the ones on a lost part).
active = _h.particles_active
#: ``register(controller)``: restart it (age 0, emitting) and add it once.
register = _h.particles_register
#: ``deregister(controller)``: remove it (absent: nothing happens).
deregister = _h.particles_deregister
#: ``advance(dt)``: age every controller; prune those past EffectLifeTime
#: whose particles have all expired.
advance = _h.particles_advance
#: ``snapshot_descriptors()``: one render descriptor per controller, each
#: in its own set's coordinates (no view), attached through its row's render
#: instance. The frame's feed (native_combat.vfx_feed) places the
#: world-anchored ones in the viewed frame.
snapshot_descriptors = _h.particles_snapshot


def _vec3(p, default=(0.0, 0.0, 0.0)):
    if p is None:
        return default
    if hasattr(p, "x"):
        return (p.x, p.y, p.z)
    return (p[0], p[1], p[2])


def _controller_set(c):
    """The set a controller's WORLD-space emit position is local to: the
    emit-from object's own set when it is a real object, else the set its
    effect is attached to -- the SDK's pSet.GetEffectRoot() (SetEffectRoot)
    or an object's GetNode() handle (_ObjectNodeRef). None when neither says.
    The feed's own rule, read from the record (particle_records.h)."""
    return _h.particles_set_of(c)


def _mid_colour(c):
    """The colour key nearest t=0.5 (NanoFX puts the caller's tint there)."""
    if not c._color_keys:
        return None
    t, r, g, b = min(c._color_keys, key=lambda k: abs(k[0] - 0.5))
    return (float(r), float(g), float(b))


def _controller_world_pos(c):
    """World position of a controller's emit point, or None."""
    from engine.appc.math import TGPoint3
    from engine.appc.objects import _ObjectNodeRef
    from engine.appc.sets import SetEffectRoot
    x, y, z = _vec3(c._emit_pos)
    src = c._emit_from
    if src is None and isinstance(c._attach_node, _ObjectNodeRef):
        src = c._attach_node._owner()
    if src is None:
        return (x, y, z) if isinstance(c._attach_node, SetEffectRoot) else None
    if hasattr(src, "GetWorldLocation") and hasattr(src, "GetWorldRotation"):
        p = TGPoint3(x, y, z)
        p.MultMatrixLeft(src.GetWorldRotation())
        loc = src.GetWorldLocation()
        return (loc.x + p.x, loc.y + p.y, loc.z + p.z)
    if hasattr(src, "x"):
        return (src.x, src.y, src.z)
    return None


_warned_native_effects = set()


def _spawn_native(c):
    """kind:native (spec 2026-10-16 §7.5): play a Dauntless procedural effect
    instead of registering a particle emitter."""
    native = c._native or {}
    effect = native.get("effect")
    if effect != "shockwave":
        if effect not in _warned_native_effects:
            _warned_native_effects.add(effect)
            import sys
            sys.stderr.write("[particles] native sprite effect %r is not "
                             "implemented; nothing played\n" % (effect,))
        return
    from engine.appc import shockwaves
    center = _controller_world_pos(c)
    if center is None:
        return
    sizes = [s for (_t, s) in c._size_keys] or [1.0]
    radius = max(sizes) * float(native.get("radius_scale", 1.0))
    shockwaves.spawn(center, radius, max(0.1, float(c._emit_life)),
                     _controller_set(c), tint=_mid_colour(c))


class EffectAction:
    """Mirror of the SDK action wrapper: Start() registers the controller in
    the active set, Stop() deregisters it."""
    def __init__(self, controller):
        self._controller = controller

    def Start(self):
        c = self._controller
        kind = c.__dict__.get("_library_kind", "sprite")
        if kind == "none":
            return
        if kind == "native":
            _spawn_native(c)
            return
        register(c)

    def Play(self):
        self.Start()

    def Stop(self):
        deregister(self._controller)

    def GetController(self):
        return self._controller


def AnimTSParticleController_Create():
    return AnimTSParticleController()


class ExplosionPlumeController(AnimTSParticleController):
    """BC's ExplosionPlumeController: an AnimTSParticleController with
    SetUpRandomVelocity, a C method descriptor (methods/particle.def; T20
    slice 20-L, decision L-4: BC declares it here, not on the base). Its
    other BC methods (SetEmitterVelocity, and SetDetachEmitObject, which
    SDK Effects.CreateExplosionPlumeHigh calls) are the base's tolerant
    Set*/Add* no-op."""


_c_getters.install(ExplosionPlumeController)


def ExplosionPlumeController_Create():
    return ExplosionPlumeController()


class SparkParticleController(AnimTSParticleController):
    """Spark/debris particles: damped ballistic motion + a motion-streak tail.
    SDK ctor is SparkParticleController_Create(total_life, duration, emit_rate).
    SetDamping / SetTailLength are C method descriptors (c_getters)."""
    def __init__(self, total_life=1.0, duration=1.0, emit_rate=0.005):
        super().__init__()
        self._effect_life_time = total_life   # ctor arg 1
        self._emit_frequency = emit_rate      # ctor arg 3
        self._duration = duration             # ctor arg 2 — emission window
        self._damping = 0.0
        self._tail_length = 0.0


_c_getters.install(SparkParticleController)


def SparkParticleController_Create(total_life=1.0, duration=1.0, emit_rate=0.005):
    return SparkParticleController(total_life, duration, emit_rate)


class DebrisParticleController(SparkParticleController):
    """Tumbling debris billboards (spec 2026-10-16 §8.4): a spark controller
    with no tail and a billboard tumble. No stock script creates one, so
    adding it changes no production effect."""
    def __init__(self, total_life=1.0, duration=1.0, emit_rate=0.005):
        super().__init__(total_life, duration, emit_rate)
        self._roll_rate = 2.0


def DebrisParticleController_Create(total_life=1.0, duration=1.0, emit_rate=0.005):
    return DebrisParticleController(total_life, duration, emit_rate)


def EffectAction_Create(controller):
    return EffectAction(controller)
