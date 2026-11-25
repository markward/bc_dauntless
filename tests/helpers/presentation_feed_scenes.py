"""The VFX tables and render feeds' recorder (native App layer Stage 9+10,
Task 0, R10; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§7.2 D2 / D3 and §9 R10).

REPLAY ONLY since Stage 9+10 Task D6: the Python this recorded is
deleted, so its ``--record`` entry point went with it (as Stage 8's
end did); the vector file is the contract, never re-recorded.

Track D2 moves the hit-VFX, shockwave, warp-in flash, explosion-light and
camera-shake tables, and D3 the particle controllers' registry, into C,
with their render feeds built natively (deleting host_loop's five
``_build_*`` builders). This records today's tables and feeds over scripted
scenes (:data:`CASES`), tick by tick.

THE WORLD: the player ``P`` and a ship ``A`` in the viewed set ``"V"``, a
ship ``B`` in set ``"W"`` (a region of the same mapped system at another
anchor: its effects reach the feeds SHIFTED) and ``C`` in ``"X"`` (an
unmapped set, another frame: dropped); a non-zero render origin
(:func:`map_sets`); headless render instances for ``P`` and ``A`` in a
``fake_instances`` map. P is
SCRIPTED (``hit_present_corpus.ScriptedP``, the mapping D1's ``script()``
reproduces) and every P draw is an event; particle descriptors' ``seed`` is
masked (a P value).

PER TICK, after the ops of that tick and the advance in the host's order
(``cb.vfx``: ``hit_vfx.update_ages``, ``shockwaves.advance``,
``particles.advance``; ``cb.death``: ``explosion_lights.advance``;
``cb.damage_sys``: ``camera_shake.update``; ``GameLoop.tick``:
``warp_in_flash.advance``): ``["tables", tick, ...]`` (:func:`tables`) and
``["feeds", tick, ...]`` (:func:`feeds`: the five builders' output and the
warp-in dials). Both are the only readers: D2 / D3 change those two.
"""
from __future__ import annotations

from tests.helpers import contract_vectors as cv

FORMAT = 1
DT = 0.1


def _f(x):
    return cv.hexf(x)


def _pt(p):
    if p is None:
        return None
    if hasattr(p, "x"):
        return [_f(p.x), _f(p.y), _f(p.z)]
    return [_f(c) for c in p]


def _set(s):
    return None if s is None else s.GetName()


def tables(w) -> list:
    """The tables, from the native readbacks (Task D2: the hit VFX,
    shockwaves, warp-in flashes, explosion lights and camera shake are C
    tables, vfx_bindings.h) and the particle controllers' registry (Task D3:
    particle_records.h, the controller objects in order with their record's
    age, stop and liveness)."""
    import _dauntless_host as _h
    from engine.appc import warp_in_flash
    hv = [[_pt(e[0]), _pt(e[1]), e[2], _f(e[3]), w.iid(e[4]), _pt(e[5]),
           _pt(e[6]), e[7], e[8], _set(e[9])]
          for e in _h.hit_vfx_rows()]
    sw = [[_pt(e[0]), _set(e[1]), _f(e[2]), _f(e[3]), _f(e[4]), _pt(e[5])]
          for e in _h.shockwaves_rows()]
    wf = [[f[0], _pt(f[2]), _pt(f[3]), _f(f[4]), _f(f[5]), _f(f[6])]
          for f in _h.warp_in_flash_rows()]
    seq_rows, blast_rows = _h.explosion_lights_rows()
    seqs = [[w.labels.get(s[0]), _f(s[1]), s[2], _f(s[3]), _f(s[4]),
             _f(s[5])] for s in seq_rows]
    lights = [[_pt(b[0]), _set(b[1]), _f(b[2]), _f(b[3]), _f(b[4])]
              for b in blast_rows]
    shake = [_f(v) for v in _h.camera_shake_state()]
    parts = [[w.labels.get(c), type(c).__name__, _f(age), _f(stop),
              bool(live)]
             for c, age, stop, live in _h.particles_rows()]
    return [hv, sw, wf, seqs, lights, shake, parts,
            warp_in_flash.spawned_count()]


def feeds(w) -> list:
    """The feeds: the native builders' output in doubles (Task D2:
    _dauntless_host.vfx_feeds_debug, the four builders host_loop deleted)
    and the particle descriptors (Task D3: _dauntless_host.
    particles_feed_debug, host_loop's deleted _build_particle_render_data;
    each emitter's render instance is its row's, which ``w.instances``
    owns), for this frame's view (no ctx: the feeds' own, render_feeds.h)."""
    import _dauntless_host as _h
    parts = _h.particles_feed_debug()
    for d in parts:
        d.pop("seed", None)
        d["instance_id"] = w.iid(d["instance_id"])
    shocks, warps, params, hits, lights = _h.vfx_feeds_debug()
    for d in hits:
        d["instance_id"] = w.iid(d["instance_id"])
    return cv.canon([cv.norm(shocks),
                     cv.norm(warps),
                     cv.norm(params),
                     cv.norm(hits),
                     cv.norm(parts),
                     cv.norm(lights)])


def advance(dt) -> None:
    from engine.appc import (hit_vfx, shockwaves, warp_in_flash,
                             explosion_lights, camera_shake, particles)
    hit_vfx.update_ages(dt)
    shockwaves.advance(dt)
    particles.advance(dt)
    explosion_lights.advance(dt)
    camera_shake.update(dt)
    warp_in_flash.advance(dt)


def reset() -> None:
    from engine.appc import (hit_vfx, shockwaves, warp_in_flash,
                             explosion_lights, camera_shake, particles)
    hit_vfx.reset()
    shockwaves.reset()
    warp_in_flash.reset()
    explosion_lights.reset()
    camera_shake.reset()
    particles.reset()


#: The mapped sets (review I4): V (viewed) and W are regions of one
#: system at real anchors, so W's effects reach the feeds shifted by the
#: anchors' difference; X is an unmapped set, its own frame (dropped).
ANCHORS = {"V": (100.0, -50.0, 2.0), "W": (1100.5, -300.25, 9.0)}
#: The render origin the feeds subtract (non-zero; review I4).
RENDER_ORIGIN = (12.5, -3.25, 0.5)


def map_sets(mp) -> None:
    """V and W as mapped regions of system "Contract" (frames.frame_of reads
    region_hooks.is_mapped, resolve.anchor_of and resolve.system_of), and
    the render origin set, for the run."""
    from engine.systems import frames, region_hooks, resolve
    is_mapped, anchor_of, system_of = (region_hooks.is_mapped,
                                       resolve.anchor_of, resolve.system_of)
    mp.setattr(region_hooks, "is_mapped",
               lambda pSet: pSet.GetName() in ANCHORS or is_mapped(pSet))
    mp.setattr(resolve, "anchor_of",
               lambda name: ANCHORS.get(name) or anchor_of(name))
    mp.setattr(resolve, "system_of",
               lambda name: "Contract" if name in ANCHORS else system_of(
                   name))
    frames.set_render_origin(RENDER_ORIGIN)


class World:
    def __init__(self, mp):
        import App
        import _dauntless_host as _h
        from tests.helpers import fake_instances
        from tests.helpers.sdk_ai_world import _equipped_ship
        self.mp = mp
        self.trace = []
        self.labels = cv.Labels()
        self.ships = {}
        self.sets = {}
        for name in ("V", "W", "X"):
            s = App.SetClass_Create()
            s.SetName(name)
            App.g_kSetManager._sets[name] = s
            self.sets[name] = s
        for n, (label, set_name) in enumerate((("P", "V"), ("A", "V"),
                                               ("B", "W"), ("C", "X"))):
            ship = _equipped_ship(5.0 * n, 2.0 * n)
            ship.SetName(label)
            ship.SetRadius(1.5)
            self.labels._by_id[id(ship)] = label
            self.labels._held.append(ship)
            self.ships[label] = ship
            self.sets[set_name].AddObjectToSet(ship, label)
        # Headless instances (no model): the feeds read them only as a
        # handle.
        self.iids = [_h.create_instance(0), _h.create_instance(0)]
        self.instances = fake_instances.make({self.ships["P"]: self.iids[0],
                                              self.ships["A"]: self.iids[1]})

    def iid(self, iid):
        """An instance by label (I0 = P's, I1 = A's); None as is."""
        if iid is None:
            return None
        for k, mine in enumerate(self.iids):
            if (mine.index, mine.generation) == (iid.index, iid.generation):
                return "I%d" % k
        return "<iid>"

    def close(self):
        import _dauntless_host as _h
        for i in self.iids:
            _h.destroy_instance(i)


def install(w):
    """P scripted and every draw an event (contract_vectors.install_p_log:
    D1 retargets it to native P's draw log). D2 / D3 change only
    :func:`tables`, :func:`feeds` and :func:`advance`."""
    from tests.helpers.hit_present_corpus import ScriptedP
    cv.install_p_log(w.mp, w.trace, ScriptedP())


def do(w, op):
    from engine.appc import (hit_vfx, shockwaves, warp_in_flash,
                             explosion_lights, camera_shake, particles,
                             presentation_rng)
    from engine.appc.hit_feedback import Severity
    from engine.appc.math import TGPoint3
    kind = op[0]
    if kind == "hit":
        _, pos, set_name, sev, sparks, label = op
        iid = w.instances.get(w.ships[label]) if label else None
        hit_vfx.spawn(TGPoint3(*pos), normal=TGPoint3(0.0, 0.0, 1.0),
                      severity=Severity(sev), instance_id=iid,
                      body_point=(0.1, 0.2, 0.3) if iid else None,
                      body_normal=(0.0, 0.0, 1.0) if iid else None,
                      weapon_kind=sev % 3, spark_count=sparks,
                      pSet=w.sets.get(set_name))
    elif kind == "shock":
        _, pos, set_name, radius, life = op[:5]
        shockwaves.spawn(pos, radius, life, w.sets.get(set_name),
                         tint=op[5] if len(op) > 5 else None)
    elif kind == "warp_in":
        warp_in_flash.WarpFlash_Create(w.ships[op[1]], *op[2:])
    elif kind == "warp_in_at":
        _, set_name, pos, radius = op
        from engine.appc.math import TGMatrix3
        rot = TGMatrix3()
        rot.MakeZRotation(0.3)
        warp_in_flash.WarpFlash_CreateWithoutShip(
            w.sets[set_name], TGPoint3(*pos), rot, radius)
    elif kind == "lights":
        _, label, size, count, spacing, life = op
        explosion_lights.register(w.ships[label], size_gu=size, count=count,
                                  spacing_s=spacing, life_s=life)
    elif kind == "light_at":
        _, pos, set_name, size, life = op
        explosion_lights.register_at(pos, w.sets[set_name], size_gu=size,
                                     life_s=life)
    elif kind == "move":
        w.ships[op[1]].SetTranslateXYZ(*op[2])
    elif kind == "kick":
        camera_shake.apply_kick(op[1])
    elif kind == "effect":
        import Effects
        _, recipe, label, attach = op
        ship = w.ships[label]
        root = (ship.GetContainingSet().GetEffectRoot() if attach == "root"
                else ship.GetNode())
        with presentation_rng.scope():
            if recipe == "smoke":
                action = Effects.CreateSmokeHigh(
                    0.2, 2.5, 0.3, ship, TGPoint3(0.1, 0.2, 0.0),
                    TGPoint3(0.0, 0.0, 1.0), ship)
            elif recipe == "debris_smoke":
                action = Effects.CreateDebrisSmoke(1.5, 0.8, ship, 0, root)
            elif recipe == "sparks":
                action = Effects.CreateDebrisSparks(1.0, ship, 0, root)
            else:
                action = Effects.CreateDebrisExplosion(
                    0.6, 1.5, ship.GetWorldLocation(), 1, root)
        w.labels.name(action.GetController(), "C")
        action.Play()
    elif kind == "stop":
        for c in particles.active():
            if w.labels.get(c) == op[1]:
                particles.deregister(c)
    elif kind == "unrealise":
        w.instances.pop(w.ships[op[1]], None)
    elif kind == "tick":
        w.tick_no += 1
        advance(op[1] if len(op) > 1 else DT)
        w.trace.append(["tables", w.tick_no, tables(w)])
        w.trace.append(["feeds", w.tick_no, feeds(w)])
    else:
        raise ValueError(op)


def run(mp, ops) -> list:
    import App
    from engine.core.game import Game, _set_current_game
    from engine.systems import frames
    from tests.helpers import game_clock
    reset()
    App.g_kSetManager._sets.clear()
    map_sets(mp)
    w = World(mp)
    w.tick_no = 0
    install(w)
    game = Game()
    game.SetPlayer(w.ships["P"])
    _set_current_game(game)
    game_clock.pin(mp, 0.0)
    try:
        for op in ops:
            w.trace.append(["op", cv.hexify(list(op))])
            do(w, op)
    finally:
        reset()
        w.close()
        frames.reset_render_origin()
        _set_current_game(None)
        App.g_kSetManager._sets.clear()
    return cv.canon(w.trace)


def _ticks(n, dt=DT):
    return [("tick", dt)] * n


CASES = {
    # Hit VFX: flash-only (0.7 s) and spark-bearing (3.2 s) lifetimes,
    # severities, the viewed set, another frame, no set; shockwaves with
    # and without a tint, in and out of the frame.
    "hits_and_shockwaves": [
        ("hit", (1.0, 2.0, 3.0), "V", 1, 0, None),
        ("hit", (1.5, 2.0, 3.0), "V", 2, 12, "A"),
        ("hit", (9.0, 0.0, 0.0), "W", 1, 6, None),
        ("hit", (4.0, 4.0, 0.0), "X", 2, 0, None),
        ("hit", (0.0, 0.0, 0.0), None, 1, 0, None),
        ("hit", (2.0, 0.0, 0.0), "V", 0, 0, None),
        ("shock", (3.0, 1.0, 0.0), "V", 40.0, 1.4),
        ("shock", (3.0, 1.0, 0.0), "W", 20.0, 0.7, (0.5, 0.8, 1.0)),
        ("shock", (6.0, 1.0, 0.0), "X", 15.0, 0.9),
    ] + _ticks(3) + [("hit", (1.0, 1.0, 1.0), "V", 1, 6, "P"),
                     ("shock", (0.0, 0.0, 1.0), "V", 10.0, 0.25)]
      + _ticks(35),
    # Warp-in flashes (a ship's, a placement's; in and out of the frame)
    # with the 1e-9 slack; camera kicks decaying.
    "warp_in_and_shake": [
        ("warp_in", "A"), ("warp_in", "B", 0.5), ("warp_in", "C", 0.5),
        ("warp_in_at", "V", (4.0, 4.0, 0.0), 0.0),
        ("kick", 120.0), ("kick", 400.0)] + _ticks(4)
        + [("kick", 60.0), ("warp_in", "P", 0.30000000000000004)]
        + _ticks(30),
    # Explosion lights: a sequence on a ship that MOVES between births
    # (each blast at the ship's position at its birth), a sequence on a
    # ship in another frame, a fixed blast; births several per tick.
    "explosion_lights": [
        ("lights", "A", 0.6, 4, 0.15, 1.0),
        ("lights", "B", 0.4, 2, 0.0, 0.5),
        ("lights", "C", 0.5, 1, 0.0, 0.5),
        ("light_at", (7.0, 0.0, 0.0), "V", 0.3, 0.8)] + _ticks(1)
        + [("move", "A", (20.0, 5.0, 0.0))] + _ticks(1)
        + [("move", "A", (30.0, -5.0, 1.0)), ("lights", "P", 1.0, 3, 0.3,
                                              0.6)] + _ticks(20),
    # Stock particle effects (the SDK Effects recipes, in the presentation
    # scope) attached to a realised ship, to an unrealised one (emitted
    # from its wreck site), at the set's effect root; one stopped early;
    # the ship's instance dropped mid-effect.
    "particles": [
        ("effect", "smoke", "P", "node"),
        ("effect", "debris_smoke", "A", "root"),
        ("effect", "sparks", "B", "root"),
        ("effect", "debris_smoke", "C", "root"),
        ("effect", "explosion", "A", "node")] + _ticks(3)
        + [("stop", "C1"), ("unrealise", "A")] + _ticks(3)
        + [("effect", "sparks", "P", "root")] + _ticks(30),
}
