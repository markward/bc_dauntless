"""The C runtime phase 2 damage contracts' recorder (phase 2, Task 2: r2 §6
"F", "G", "H", §7 (b) and (c); plan docs/superpowers/plans/2026-11-21-c-
runtime-phase2-native-objects.md). Five fixtures, recorded by
``python -m tests.helpers.p2_damage_scenes --record``:

* ``p2_splash_vectors.json.gz`` (F, :data:`SPLASH_CASES`): a ship's death
  splash, reached the SDK's way (``DestroySystem(GetHull())``, then the
  tick boundary that begins the death and delivers SPLASH), on stock ships
  around it (real hardpoints, radii set as the host sets them at
  realisation): per ship, every subsystem whose condition moved (by
  ``float.hex()``), and every event posted with its payload (the
  ET_WEAPON_HIT damage, point, normal, radius, type). Variants: a ring of
  ships at growing range, a target an ET_OBJECT_EXPLODING handler makes
  invincible, no authored splash, a rock source, a target in another set.
  RNG: the death begin rolls its duration and cascade plan before SPLASH
  (GetRandomNumber), but nothing recorded reads those draws: measured
  seed-independent (the replay is identical seeded 7 instead of SEED).
* ``p2_hull_breakup_vectors.json.gz`` (G, :data:`BREAKUP_CASES`):
  ``hull_breakup.after_wear`` / ``drain`` on a stock Galaxy, with the
  native side faked at ``host_io`` (``hull_split_parts``,
  ``structure_part_at``, ``breach_burst``) and ``renderer.destroy_instance``,
  with scripted controllers (emitting from a subsystem and from the ship)
  registered in the C particle registry: per step its return (chunks by label with their App answers),
  the fake calls in order, the subsystems it destroyed, the emitters it
  stopped, the events posted. Steps: a worker-queued check (None) polled
  by ``drain``, a piece with an instance (chunk) and one without (burst),
  the throttle window (pending, drained after), a part reported again
  (orphan destroyed, no second kill), a rock and a small hull (never asked).
  Each chunk's tumble is recorded (state probe ``_current_angular_velocity``).
  **Depends on the gameplay RNG**: ``debris_chunk.spawn`` draws the tumble
  axis from the C game stream (seeded here; measured: another seed moves
  it). Task 4 moved the draw off module ``random`` onto the C stream; the
  vector did NOT move (both seeded SEED, the C generator is bit-identical
  to ``random.Random`` and nothing else draws before the spawns).
* ``p2_rocks_vectors.json.gz`` (H, :data:`ROCK_CASES`): ``RockClass_Create``
  and ``DamageableObject_Create`` outputs, the stock asteroid scripts as
  rocks (shields zeroed), the rock flags (``SetAI`` ignored and logged,
  ``ClearAI``, ``SetAngularVelocity``'s space), ``breakup.plan`` per name /
  radius / generation, and a rock's death the SDK's way (``DamageSystem``
  of its hull, a ship / a planet / no killer, a second-generation rock):
  events, the pieces (names, App answers), the death VFX specs, then the
  countdown to ET_OBJECT_DESTROYED. RNG: the plan and debris are seeded
  by name (crc32), not the gameplay RNG; measured seed-independent.
* ``p2_chunk_impact_vectors.json.gz`` (``CHUNK_CASES``): a struck debris
  chunk's presentation, the contract only ``combat._apply_hit`` met when it
  was recorded (r2 §7 (b); THE DAMAGE ENTRY's row-less path since C runtime
  phase 2 Task 12, the vector unchanged): HIT_PRESENT (the presentation observer, tests/helpers/
  hit_present_spy) and ET_WEAPON_HIT, for a chunk struck in the collision
  stage (collision_diff's chunk-strike scene, the tick boundary included)
  and for weapon hits on it; the chunk's App answers and tumble after.
  RNG: the collision case is seed-independent (collision_diff.fresh_world
  seeds its own); the weapon case's chunk comes from debris_chunk.spawn, so
  its tumble **depends on the gameplay RNG** (the C game stream since
  Task 4; unmoved by it, as above).
* ``p2_collision_behaviour_vectors.json.gz`` (``COLLISION_CASES``): what
  the retired ASK fake-shield cases (collision_diff ``_v_ask`` /
  ``_v_far_rock``, a planted ``_VDuckShields``) stood for, on REAL stock
  ships with REAL shield generators: a rock meeting a ship whose generator
  is up, lowered by alert, turned off, disabled, destroyed; a rock that
  never reaches; a ship-ship pair with both up. The collision_diff record
  (per frame the emits, posts, damage entries, poses; the counts with
  ``asks``). RNG: seed-independent (fresh_world seeds its own).

SEAMS -- a BINDING constraint on Tasks 11 and 12 (and on whichever task
ports the collision walk): these recorders observe or fake the engine at
the points below, so the native port must keep calling through each of
them, as a MODULE OR CLASS ATTRIBUTE LOOKED UP AT CALL TIME (never a
pointer captured at import or at configure), or the contract can no longer
be replayed and moves:

* hull_breakup: ``engine.host_io.hull_split_parts``,
  ``engine.host_io.structure_part_at``, ``engine.host_io.breach_burst``
  (faked), ``engine.renderer.destroy_instance`` (faked), the C particle
  registry (the scene's controllers registered in it, each holding a real
  ParticleRecord; the silencer reads the registry directly, OVR-1 fix
  round 2 F4e) and each controller's ``stop_emitting()``, with the controller's
  ``_emit_from`` / ``_emit_pos`` read as attributes; ``debris_chunk.live()``
  lists the spawned chunks.
* splash, rocks, chunk impact: ``App.g_kEventManager.AddEvent`` (looked up
  on the manager at each post), SDK broadcast handlers registered by
  module-function name (``AddBroadcastPythonFuncHandler``), and the
  presentation observer (tests/helpers/presentation_observer, via
  hit_present_spy) for HIT_PRESENT; the C swallow log's observer
  (tests/helpers/swallow_observer.py: the rock SetAI log).
* collision behaviour: collision_diff's record (``collisions._emit_*`` by
  name, ``native_collisions._damage_observer``, ``combat.apply_hit``,
  ``AddEvent``), ``collision_diff._v_mesh_world`` (which reads the ship's
  ``__dict__["_xform"]`` for the instance's sim source), and the host's
  realisation helpers ``engine.host_loop._seed_ship_radius``,
  ``_cache_shield_hull_box``, ``_model_extent_from_aabb``,
  ``_model_sphere_radius_from_aabb`` and ``engine.renderer.model_aabb``. A
  task that moves those must repoint this recorder in the same commit,
  with the vectors unmoved.

Labels by creation / first-seen order and ship name; floats by
``float.hex()``. A moved vector is BLOCKED (spec §10): diagnose, then Mark
rules; never re-record it.
"""
from __future__ import annotations

import sys

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps

FORMAT = 1
SEED = 20261121
DT = 1.0 / 60.0


def _set(name):
    pSet = App.SetClass_Create()
    App.g_kSetManager.AddSet(pSet, name)
    return pSet


def _ship(pSet, kind, name, at, radius):
    """A stock ship in `pSet` at `at`, its radius set as the host's
    realisation sets it from the model."""
    ship = ps.create_ship(kind, name)
    ship.SetTranslateXYZ(*at)
    ship.SetRadius(radius)
    pSet.AddObjectToSet(ship, name)
    return ship


def _label_world(labels, ships):
    for ship in ships:
        if labels.get(ship, False) is False:
            labels.name(ship, str(ship.GetName()))
        for sub in ps.tree(ship):
            if labels.get(sub, False) is False:
                labels.name(sub, "%s/%s" % (ship.GetName(), sub.GetName()))


def _conditions(ships, labels):
    return [[labels.get(s), ps.enc(s.GetCondition())]
            for ship in ships for s in ps.tree(ship)]


def _moved(before, after):
    return [b2 for b1, b2 in zip(before, after) if b1 != b2]


# ── F: the death splash ─────────────────────────────────────────────────────

_SPLASH = {}


def on_exploding_make_invincible(_dest, evt):
    """E2M2's shape: an ET_OBJECT_EXPLODING handler that makes the partner
    invincible before the splash lands."""
    ship = _SPLASH.get("partner")
    if ship is not None:
        ship.SetInvincible(1)


def _splash(mp, spec):
    from engine.appc import effect_queue
    kind_src, splash, ring, handler, other_set = spec
    _SPLASH.clear()
    labels = cv.Labels()
    s = _set("P2Splash")
    if kind_src == "rock":
        from engine.rocks.rock import RockClass_Create
        src = RockClass_Create(2.0, name="Doomed", hull=100.0)
        s.AddObjectToSet(src, "Doomed")
    else:
        src = _ship(s, kind_src, "Doomed", (0.0, 0.0, 0.0), 3.0)
    if splash is not None:
        src.SetSplashDamage(*splash)
    ships = [src]
    for kind, name, at, r in ring:
        ships.append(_ship(s, kind, name, at, r))
    if other_set:
        s2 = _set("P2Elsewhere")
        ships.append(_ship(s2, "Vorcha", "Elsewhere", (1.0, 0.0, 0.0), 1.5))
    _label_world(labels, ships)
    if handler:
        _SPLASH["partner"] = ships[1]
        App.g_kEventManager.AddBroadcastPythonFuncHandler(
            App.ET_OBJECT_EXPLODING, None,
            __name__ + ".on_exploding_make_invincible")
    events = ps.Events(mp, labels)
    before = _conditions(ships, labels)
    try:
        src.DestroySystem(src.GetHull())
        effect_queue.boundary()
    finally:
        if handler:
            App.g_kEventManager.RemoveBroadcastHandler(
                App.ET_OBJECT_EXPLODING, None,
                __name__ + ".on_exploding_make_invincible")
    after = _conditions(ships, labels)
    # An explosion bypasses shields: every face as it stands after.
    shields = []
    for ship in ships:
        gen = ship.GetShields()
        if gen is not None:
            shields.append([labels.get(ship), [ps.call(gen, "GetCurShields",
                                                       (f,))
                                               for f in ps.FACES]])
    return {"shields_after": shields,
            "splash": [ps.enc(src.GetSplashDamage()),
                       ps.enc(src.GetSplashDamageRadius())],
            "dying": [ps.call(src, "IsDying"), ps.call(src, "IsDead")],
            "moved": _moved(before, after), "events": events.take()}


_RING = (("Vorcha", "Near", (2.0, 0.0, 0.0), 1.5),
         ("BirdOfPrey", "Mid", (0.0, 6.0, 0.0), 0.6),
         ("Shuttle", "Small", (0.0, 0.0, 9.0), 0.15),
         ("Akira", "Edge", (-13.0, 0.0, 0.0), 1.2),
         ("Galaxy", "Far", (0.0, -40.0, 0.0), 3.0),
         ("Asteroid", "Rock", (0.0, 3.0, 3.0), 0.8))

#: name -> ((source kind, SetSplashDamage args or None, ring, invincible
#: handler, a ship in another set), None).
SPLASH_CASES = {
    "ring": (("Galaxy", (1500.0, 12.0), _RING, False, True), None),
    "authored": (("Galaxy", None, _RING[:2], False, False), None),
    "invincible_partner": (("Galaxy", (1500.0, 12.0), _RING[:3], True,
                            False), None),
    "no_splash": (("Galaxy", (0.0, 12.0), _RING[:2], False, False), None),
    "rock_source": (("rock", (500.0, 12.0), _RING[:2], False, False), None),
}


# ── G: hull breakup ─────────────────────────────────────────────────────────

class _Fakes:
    """The native side of the breakup, scripted: each hull_split_parts call
    answers the next queued reply; every call is logged."""

    def __init__(self, mp, labels):
        from engine import host_io, renderer
        self.log = []
        self.replies = []
        self.labels = labels
        self.controllers = []
        mp.setattr(host_io, "hull_split_parts", self._split)
        mp.setattr(host_io, "structure_part_at", self._part_at)
        mp.setattr(host_io, "breach_burst", self._burst)
        mp.setattr(renderer, "destroy_instance", self._destroy)

    def _split(self, iid):
        reply = self.replies.pop(0) if self.replies else []
        self.log.append(["hull_split_parts", iid,
                         None if reply is None else len(reply)])
        return reply

    def _part_at(self, iid, point):
        x = float(point[0])
        label = 1 if x < -0.5 else (2 if x > 0.5 else -1)
        self.log.append(["structure_part_at", iid, ps.enc(list(point)),
                         label])
        return label

    def _burst(self, iid, centroid, scale):
        self.log.append(["breach_burst", iid, ps.enc(list(centroid)),
                         ps.enc(scale)])

    def _destroy(self, iid):
        self.log.append(["destroy_instance", iid])

    def take(self):
        out = self.log
        self.log = []
        return out


class _Controller:
    """A particle controller as hull_breakup reads one: what it emits from
    (a subsystem or the ship, with a body point in model units). It holds
    a real ParticleRecord (``_prec``), so it registers in the C particle
    registry, which the native silencer walks (OVR-1 fix round 2 F4e: no
    ``particles.active`` lookup to fake)."""

    def __init__(self, fakes, name, emit_from, emit_pos):
        import _dauntless_host as _h
        self._prec = _h.particle_record()
        self._emit_from = emit_from
        self._emit_pos = emit_pos
        self.name = name
        self.fakes = fakes

    def stop_emitting(self):
        self.fakes.log.append(["stop_emitting", self.name])


def _piece(part, iid, voxels, lo, hi, total=4000):
    c = tuple(0.5 * (a + b) for a, b in zip(lo, hi))
    return {"parts": [part], "instance_id": iid, "voxels": voxels,
            "total_voxels": total, "centroid": c, "bounds_min": lo,
            "bounds_max": hi, "radius_gu": 0.75}


def _chunk_tumble(chunk):
    """The chunk's tumble (no App getter: through the state probe). Drawn
    by debris_chunk.spawn from the C game stream -- the gameplay RNG."""
    from tests.helpers import state_probe
    return ps.enc(state_probe.read(chunk, "_current_angular_velocity", None))


def _chunk_answers(chunks, labels):
    out = []
    for c in chunks:
        if labels.get(c, False) is False:
            labels.name(c, "CHUNK")
        out.append([labels.get(c), ps.answers(c, labels), _chunk_tumble(c)])
    return out


def _breakup(mp, _arg):
    from engine.appc import hull_breakup, debris_chunk, damage_geometry
    hull_breakup.reset()
    debris_chunk.clear(True)
    damage_geometry.reset()
    labels = cv.Labels()
    s = _set("P2Breakup")
    ship = _ship(s, "Galaxy", "Galaxy", (0.0, 0.0, 0.0), 3.0)
    small = _ship(s, "Shuttle", "Shuttle", (0.0, 40.0, 0.0), 0.15)
    from engine.rocks.rock import RockClass_Create
    rock = RockClass_Create(3.5, name="Rock")
    s.AddObjectToSet(rock, "Rock")
    _label_world(labels, [ship, small, rock])
    fakes = _Fakes(mp, labels)
    events = ps.Events(mp, labels)
    port = [sub for sub in ps.tree(ship)
            if sub.GetPosition() is not None and sub.GetPosition().x < -0.5]
    starboard = [sub for sub in ps.tree(ship)
                 if sub.GetPosition() is not None
                 and sub.GetPosition().x > 0.5]
    assert port and starboard
    fakes.controllers = [
        _Controller(fakes, "from_port_sub", port[0], None),
        _Controller(fakes, "ship_port_point", ship, (-150.0, 0.0, 0.0)),
        _Controller(fakes, "ship_centre_point", ship, (0.0, 0.0, 0.0)),
        _Controller(fakes, "from_starboard_sub", starboard[0], None)]
    # Registered in the C registry the silencer walks; deregistered at the
    # end (the scene's footprint only).
    from engine.appc import particles
    for c in fakes.controllers:
        particles.register(c)
    IID = 101
    before = _conditions([ship], labels)
    steps = []

    live = []

    def step(what, fn):
        nonlocal before
        try:
            got = fn()
            res = _chunk_answers(got, labels) if isinstance(got, list) \
                else ps.enc(got)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        after = _conditions([ship], labels)
        # Chunks spawned by this step, the call's return or not (drain
        # returns nothing): the live list's new members.
        new = [c for c in debris_chunk.live()
               if not any(c is o for o in live)]
        live.extend(new)
        steps.append([what, res, _chunk_answers(new, labels), fakes.take(),
                      _moved(before, after), events.take()])
        before = after

    lo_port, hi_port = (-4.0, -4.0, -2.0), (-0.5, 4.0, 2.0)
    lo_star, hi_star = (0.5, -4.0, -2.0), (4.0, 4.0, 2.0)
    fakes.replies = [None,
                     [_piece(1, 21, 600, lo_port, hi_port),
                      _piece(4, None, 12, (-0.2, 3.0, -0.1),
                             (0.2, 3.4, 0.1))]]
    step("after_wear queued", lambda: hull_breakup.after_wear(
        ship, IID, now=10.0))
    step("drain polls", lambda: hull_breakup.drain(now=10.05))
    fakes.replies = [[_piece(1, 22, 600, lo_port, hi_port),
                      _piece(2, 23, 500, lo_star, hi_star)]]
    step("after_wear in window", lambda: hull_breakup.after_wear(
        ship, IID, now=10.2))
    step("drain early", lambda: hull_breakup.drain(now=10.3))
    step("drain due", lambda: hull_breakup.drain(now=10.75))
    fakes.replies = [[]]
    step("after_wear nothing", lambda: hull_breakup.after_wear(
        ship, IID, now=20.0))
    step("after_wear rock", lambda: hull_breakup.after_wear(
        rock, 102, now=30.0))
    step("after_wear small", lambda: hull_breakup.after_wear(
        small, 103, now=30.0))
    step("after_wear no iid", lambda: hull_breakup.after_wear(
        ship, None, now=40.0))
    step("severed_mask", lambda: hull_breakup.severed_mask(None))
    for c in fakes.controllers:
        particles.deregister(c)
    return steps


BREAKUP_CASES = {"after_wear": (_breakup, None)}


# ── H: rocks ────────────────────────────────────────────────────────────────

def rock_behaviour(obj, labels) -> dict:
    """What makes an object a rock, by BEHAVIOUR, never by its class (Task 12
    turns rock-ness into a flag on the ship): a ``SetAI`` of a PlainAI is
    ignored and logged (``GetAI()`` after it), every shield face is zeroed
    (``GetMaxShields`` per face), and ``ShipClass_Cast`` answers the object
    itself. A non-rock ship takes the AI; it is cleared again after the
    probe (``SetAI(None)``)."""
    import pytest
    from tests.helpers import swallow_observer
    logged = []
    m = pytest.MonkeyPatch()
    # Every swallow, Python's and native code's, in place of the log (the C
    # log's TEST-ONLY observer, dev_log.h; OVR-1 slice 4f).
    swallow_observer.intercept(m, lambda what, exc: logged.append(str(what)))
    try:
        try:
            ai = App.PlainAI_Create(obj, "Probe")
            took = ps.call(obj, "SetAI", (ai,), labels)
            after = ps.call(obj, "GetAI", (), labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            took = after = ["raise", type(e).__name__]
        finally:
            ps.call(obj, "SetAI", (None,), labels)
    finally:
        m.undo()
    shields = ps.call(obj, "GetShields", (), labels)
    faces = None
    if shields is not None and shields != ["stub"] and not (
            isinstance(shields, list) and shields[:1] == ["raise"]):
        gen = obj.GetShields()
        faces = [ps.call(gen, "GetMaxShields", (f,)) for f in ps.FACES]
    return {"SetAI": took, "GetAI after SetAI": after, "logged": logged,
            "shield faces max": faces,
            "ShipClass_Cast is it": App.ShipClass_Cast(obj) is obj}


def _rock_answers(rock, labels):
    """The rock's answers, then each subsystem's by its SDK name. The rock
    and its subsystems are labelled first (_label_world: the rock by its
    name, a subsystem "<rock>/<subsystem>"), so an answer naming one of
    them reads as its label."""
    _label_world(labels, [rock])
    return [ps.answers(rock, labels),
            [[str(sub.GetName()), ps.answers(sub, labels)]
             for sub in ps.tree(rock)]]


def _rocks_create(mp, _arg):
    from engine.rocks.rock import RockClass_Create, DamageableObject_Create
    labels = cv.Labels()
    out = []
    for r in (0.3, 1.0, 2.0, 4.0, 9.0):
        for exact in (False, True):
            rock = RockClass_Create(r, name="R%s" % r, exact_radius=exact)
            _label_world(labels, [rock])
            out.append([ps.enc(r), exact, rock_behaviour(rock, labels),
                        _rock_answers(rock, labels)])
    rock = RockClass_Create(1.5, name="Stats", hull=777.0, mass=12.5)
    _label_world(labels, [rock])
    out.append(["hull+mass", rock_behaviour(rock, labels),
                _rock_answers(rock, labels)])
    for name in ("Asteroid", "NoSuchModel"):
        obj = DamageableObject_Create(name)
        labels.name(obj, "DO")
        out.append(["DamageableObject_Create", name,
                    rock_behaviour(obj, labels), ps.answers(obj, labels)])
    return out


_ASTEROIDS = ("Asteroid", "Asteroid1", "Asteroid2", "Asteroid3",
              "Asteroidh1", "Asteroidh2", "Asteroidh3")


def _rocks_stock(mp, _arg):
    labels = cv.Labels()
    out = []
    for kind in ps.stock_ships(_ASTEROIDS):
        rock = ps.create_ship(kind)
        _label_world(labels, [rock])
        out.append([kind, rock_behaviour(rock, labels),
                    _rock_answers(rock, labels)])
    return out


def _rocks_flags(mp, _arg):
    from engine.appc.math import TGPoint3
    from tests.helpers import state_probe, swallow_observer
    logged = []
    swallow_observer.intercept(
        mp, lambda what, exc: logged.append([str(what), type(exc).__name__,
                                             str(exc)]))
    labels = cv.Labels()
    s = _set("P2Rocks")
    rock = ps.create_ship("Asteroid", "Flag")
    s.AddObjectToSet(rock, "Flag")
    _label_world(labels, [rock])
    out = []

    def do(what, fn):
        try:
            res = ps.enc(fn(), labels)
        except Exception as e:  # noqa: BLE001  the failure IS the answer
            res = ["raise", type(e).__name__]
        out.append([what, res, list(logged), ps.call(rock, "GetAI", (),
                                                     labels)])
        del logged[:]
    ai = App.PlainAI_Create(rock, "Rocky")
    do("PlainAI_Create", lambda: ai)
    do("SetAI plain", lambda: rock.SetAI(ai))
    do("SetAI None", lambda: rock.SetAI(None))
    do("ClearAI", lambda: rock.ClearAI())
    v = TGPoint3(0.1, -0.2, 0.3)
    do("SetAngularVelocity default", lambda: rock.SetAngularVelocity(v))
    do("angular", lambda: rock.GetAngularVelocityTG())
    do("space", lambda: state_probe.read(rock, "_angular_space"))
    do("SetAngularVelocity model", lambda: rock.SetAngularVelocity(
        v, App.PhysicsObjectClass.DIRECTION_MODEL_SPACE))
    do("angular", lambda: rock.GetAngularVelocityTG())
    do("space", lambda: state_probe.read(rock, "_angular_space"))
    do("shields", lambda: [rock.GetShields().GetMaxShields(f)
                           for f in range(6)])
    do("cast", lambda: App.ShipClass_Cast(rock) is rock)
    do("SetGenus ship", lambda: rock.SetGenus(App.GENUS_SHIP))
    do("rock behaviour after SetGenus ship",
       lambda: sorted(rock_behaviour(rock, labels).items()))
    ship = ps.create_ship("Shuttle", "NotRock")
    do("ship SetAI", lambda: ship.SetAI(None))
    do("ship behaviour", lambda: sorted(rock_behaviour(ship, labels).items()))
    return out


def _rocks_plan(mp, _arg):
    from engine.rocks import breakup
    out = []
    for name in ("Asteroid 1", "Rock", "Big Rock - Remnant"):
        for r in (0.4, 1.2, 2.5, 6.0):
            for gen in (0, 1, 2):
                plan = breakup.plan(name, r, generation=gen)
                out.append([name, ps.enc(r), gen,
                            [[ps.enc(p.radius_gu), ps.enc(p.offset),
                              ps.enc(p.v_ratio), p.tier, p.rank]
                             for p in plan]])
    return out


def _rock_death(mp, spec):
    """A rock killed the SDK's way (DamageSystem of its hull, the killer
    as the source), then its countdown. `generation` 1: the rock killed
    first, and its remnant killed in turn (a breakup gives the remnant the
    next generation), the remnant's death recorded."""
    from engine.rocks import death
    from engine.appc import effect_queue
    killer_kind, radius, generation = spec
    death.reset()
    labels = cv.Labels()
    s = _set("P2RockDeath")
    from engine.rocks.rock import RockClass_Create
    rock = RockClass_Create(radius, name="Big Rock", hull=200.0)
    s.AddObjectToSet(rock, "Big Rock")
    killer = None
    if killer_kind == "ship":
        killer = _ship(s, "BirdOfPrey", "Rammer", (0.0, radius + 1.0, 0.0),
                       0.6)
    elif killer_kind == "planet":
        from engine.appc.planet import Planet
        killer = Planet(50.0, "")
        killer.SetTranslateXYZ(0.0, radius + 51.0, 0.0)
        s.AddObjectToSet(killer, "Haven")
    if generation:
        rock.DamageSystem(rock.GetHull(), 1.0e6, None)
        effect_queue.boundary()
        rock = s.GetObject("Big Rock - Remnant")
        assert rock is not None
        for _ in range(3):
            death.advance(DT)
            effect_queue.boundary()
    before = [o for o in s.GetClassObjectList(App.CT_SHIP)]
    _label_world(labels, [rock] + ([killer] if killer_kind == "ship"
                                   else []))
    if killer is not None and labels.get(killer, False) is False:
        labels.name(killer, "Killer")
    events = ps.Events(mp, labels)
    rock.DamageSystem(rock.GetHull(), 1.0e6, killer)
    effect_queue.boundary()
    out = {"begin_events": events.take(),
           "dying": [ps.call(rock, "IsDying"), ps.call(rock, "IsDead")]}
    pieces = []
    for obj in s.GetClassObjectList(App.CT_SHIP):
        if any(obj is o for o in before):
            continue
        # By the SDK name the breakup gave it ("Big Rock - Remnant",
        # "Big Rock-1"), and what it does as a rock.
        pieces.append([str(obj.GetName()), ps.answers(obj, labels),
                       rock_behaviour(obj, labels)])
    out["pieces"] = pieces
    out["vfx"] = [[ps.enc(v.loc), ps.enc(v.radius_gu),
                   ps.enc(v.pSet, labels)] for v in death.drain_death_vfx()]
    ticks = []
    for t in range(150):
        death.advance(DT)
        effect_queue.boundary()
        got = events.take()
        if got:
            ticks.append([t, got, ps.call(rock, "IsDead"),
                          ps.enc(rock.GetContainingSet(), labels)])
    out["countdown"] = ticks
    return out


ROCK_CASES = {
    "create": (_rocks_create, None),
    "stock": (_rocks_stock, None),
    "flags": (_rocks_flags, None),
    "plan": (_rocks_plan, None),
    "death_ship_killer": (_rock_death, ("ship", 4.0, 0)),
    "death_planet_killer": (_rock_death, ("planet", 4.0, 0)),
    "death_no_killer": (_rock_death, (None, 2.2, 0)),
    "death_second_generation": (_rock_death, (None, 4.0, 1)),
}


# ── Chunk impact ────────────────────────────────────────────────────────────

def _present_rows(calls, labels):
    return [[k, ps.enc(sorted(v.items()) if isinstance(v, dict) else v,
                       labels)]
            for k, v in zip(calls.order, _present_values(calls))]


def _present_values(calls):
    """Each presentation's payload, in `calls.order`."""
    queues = {"hit_present": list(calls.hits),
              "hit_shield": list(calls.shield_hits),
              "hit_vfx": list(calls.spawns),
              "world_to_body": list(calls.world_to_body),
              "damage_decal_add": list(calls.decals),
              "hull_damage_add": list(calls.wear),
              "hull_damage_add_body": list(calls.body_wear)}
    out = []
    for kind in calls.order:
        q = queues.get(kind)
        out.append(q.pop(0) if q else None)
    return out


def _chunk_collision(mp, _arg):
    import random
    from engine.appc import collisions, effect_queue
    from tests.helpers import collision_diff as cd
    from tests.helpers import hit_present_spy
    cd.fresh_world()
    scene = cd._v_chunk_strike(random.Random(cd.SEED), mp)
    labels = cv.Labels()
    for o in scene.objects:
        labels.name(o, "O")
    from engine.appc import debris_chunk
    for c in debris_chunk.live():
        labels.name(c, "CHUNK")
    events = ps.Events(mp, labels)
    calls = hit_present_spy.observe(mp)
    rows = []
    for f in range(60):
        scene.beat(f)
        collisions.tick_collisions(DT, ship_instances=scene.ship_instances)
        effect_queue.boundary()
        got = events.take()
        pres = _present_rows(calls, labels)
        calls.order.clear()
        for q in (calls.hits, calls.shield_hits, calls.spawns,
                  calls.world_to_body, calls.decals, calls.wear,
                  calls.body_wear):
            del q[:]
        if got or pres:
            rows.append([f, got, pres])
    after = [[labels.get(c), ps.answers(c, labels), _chunk_tumble(c)]
             for c in debris_chunk.live()]
    return {"frames": rows, "chunks": after}


def _chunk_weapon(mp, _arg):
    from engine.appc import combat, debris_chunk, effect_queue
    from engine.appc.math import TGPoint3
    from tests.helpers import hit_present_spy
    debris_chunk.clear(True)
    labels = cv.Labels()
    s = _set("P2Chunk")
    parent = _ship(s, "Galaxy", "Parent", (0.0, 0.0, 0.0), 3.0)
    shooter = _ship(s, "Vorcha", "Shooter", (0.0, 40.0, 0.0), 1.5)
    _label_world(labels, [parent, shooter])
    chunk = debris_chunk.spawn(31, parent, 600, (-2.0, 0.0, 0.0), 0.75,
                               float(parent.GetMass()), 4000)
    labels.name(chunk, "CHUNK")
    events = ps.Events(mp, labels)
    calls = hit_present_spy.observe(mp)
    rows = []
    for weapon_type, dmg in (("phaser", 40.0), ("torpedo", 500.0),
                             ("collision", 5.0), (None, 1.0)):
        loc = chunk.GetWorldLocation()
        point = TGPoint3(loc.x, loc.y + 0.5, loc.z)
        with effect_queue.scope():
            combat.apply_hit(chunk, dmg, point, shooter,
                             normal=TGPoint3(0.0, 1.0, 0.0),
                             weapon_type=weapon_type)
        rows.append([weapon_type, events.take(),
                     _present_rows(calls, labels)])
        calls.order.clear()
        for q in (calls.hits, calls.shield_hits, calls.spawns,
                  calls.world_to_body, calls.decals, calls.wear,
                  calls.body_wear):
            del q[:]
    return {"hits": rows, "chunk": ps.answers(chunk, labels),
            "tumble": _chunk_tumble(chunk),
            "parent": _conditions([parent], labels)}


CHUNK_CASES = {"collision": (_chunk_collision, None),
               "weapon": (_chunk_weapon, None)}


# ── Collision behaviour, real shields ───────────────────────────────────────
#
# The ships are stock ships (CreateShip: real hardpoints, a real shield
# generator) on REAL hulls: the renderer up headless with the stock model
# (collision_diff's mesh world, tests/helpers/headless_models), and the
# host's realisation steps for each (engine/host_loop.py realize: the model
# AABB -> _seed_ship_radius and _cache_shield_hull_box, the bubble's
# geometry), so a rock meets the generator the game would build.

def _realise(place, ship, hull):
    from engine import host_loop, renderer
    iid = place(ship, hull)
    center, half = renderer.model_aabb(_MODELS[0].model(hull))
    host_loop._seed_ship_radius(
        ship, host_loop._model_extent_from_aabb(center, half),
        host_loop._model_sphere_radius_from_aabb(center, half))
    host_loop._cache_shield_hull_box(ship, center, half)
    return iid


_MODELS = [None]


def _real_ship(pSet, place, kind, hull, name, pos, vel, alert):
    from engine.appc.math import TGPoint3
    ship = ps.create_ship(kind, name)
    ship.SetTranslateXYZ(*pos)
    ship.SetVelocity(TGPoint3(*vel))
    ship.SetAlertLevel(alert)
    pSet.AddObjectToSet(ship, name)
    _realise(place, ship, hull)
    return ship


def _mesh_scene(mp, objs_fn):
    from tests.helpers import collision_diff as cd
    models, place, inst = cd._v_mesh_world(mp, ("galaxy", "vorcha"))
    _MODELS[0] = models
    s = cd._v_set()
    objs = objs_fn(s, place)
    scene = cd.Scene(objs, beat=cd._v_drive(objs), ship_instances=inst)
    scene.cleanup = lambda: models.__exit__(None, None, None)
    return scene


def _coll_rock_vs(shield_state):
    def build(rng, mp):
        from tests.helpers import collision_diff as cd

        def objs(s, place):
            alert = (App.ShipClass.GREEN_ALERT if shield_state == "green"
                     else App.ShipClass.YELLOW_ALERT)
            ship = _real_ship(s, place, "Galaxy", "galaxy", "Galaxy",
                              (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), alert)
            gen = ship.GetShields()
            if shield_state == "off":
                gen.TurnOff()
            elif shield_state == "disabled":
                gen.SetConditionPercentage(
                    gen.GetDisabledPercentage() * 0.5)
            elif shield_state == "destroyed":
                gen.SetConditionPercentage(0.0)
            rock = cd._v_rock(s, "Rock", (0.0, 9.0, 0.0), (0.0, -6.0, 0.0))
            return [ship, rock]
        return _mesh_scene(mp, objs)
    return build


def _coll_far_rock(rng, mp):
    from tests.helpers import collision_diff as cd

    def objs(s, place):
        ship = _real_ship(s, place, "Galaxy", "galaxy", "Galaxy",
                          (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
                          App.ShipClass.YELLOW_ALERT)
        rock = cd._v_rock(s, "Rock", (0.0, 40.0, 0.0), (0.0, -1.0, 0.0))
        a = _real_ship(s, place, "Vorcha", "vorcha", "A", (0.0, 80.0, 0.0),
                       (3.0, 0.0, 0.0), App.ShipClass.GREEN_ALERT)
        b = _real_ship(s, place, "Vorcha", "vorcha", "B", (5.0, 80.0, 0.0),
                       (-3.0, 0.0, 0.0), App.ShipClass.GREEN_ALERT)
        return [ship, rock, a, b]
    return _mesh_scene(mp, objs)


def _coll_ships_shielded(rng, mp):
    def objs(s, place):
        a = _real_ship(s, place, "Galaxy", "galaxy", "A", (0.0, 0.0, 0.0),
                       (3.0, 0.0, 0.0), App.ShipClass.RED_ALERT)
        b = _real_ship(s, place, "Vorcha", "vorcha", "B", (6.0, 0.5, 0.0),
                       (-3.0, 0.0, 0.0), App.ShipClass.RED_ALERT)
        return [a, b]
    return _mesh_scene(mp, objs)


def _collision(mp, spec):
    from tests.helpers import collision_diff as cd
    build, frames = spec
    with mp.context() as m2:
        try:
            return cd.record(m2, build, frames)
        finally:
            _MODELS[0] = None


COLLISION_CASES = {
    "rock_vs_shields_up": ((_coll_rock_vs("up"), 90), None),
    "rock_vs_shields_green": ((_coll_rock_vs("green"), 90), None),
    "rock_vs_generator_off": ((_coll_rock_vs("off"), 90), None),
    "rock_vs_generator_disabled": ((_coll_rock_vs("disabled"), 90), None),
    "rock_vs_generator_destroyed": ((_coll_rock_vs("destroyed"), 90), None),
    "far_rock": ((_coll_far_rock, 40), None),
    "ships_both_shielded": ((_coll_ships_shielded, 40), None),
}


FIXTURES = {
    "p2_splash_vectors.json.gz": SPLASH_CASES,
    "p2_hull_breakup_vectors.json.gz": BREAKUP_CASES,
    "p2_rocks_vectors.json.gz": ROCK_CASES,
    "p2_chunk_impact_vectors.json.gz": CHUNK_CASES,
    "p2_collision_behaviour_vectors.json.gz": COLLISION_CASES,
}

def run(mp, case):
    ps.seed(SEED)
    try:
        if case in SPLASH_CASES.values():
            return _splash(mp, case[0])
        if case in COLLISION_CASES.values():
            return _collision(mp, case[0])
        fn, arg = case
        return fn(mp, arg)
    finally:
        from engine.appc import debris_chunk, hull_breakup
        from engine.rocks import death
        hull_breakup.reset()
        death.reset()
        debris_chunk.clear(True)
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()


# ── Completeness ────────────────────────────────────────────────────────────

def check_p2_splash(doc):
    cases = doc["cases"]

    def others(name):
        return [m for m in cases[name]["moved"]
                if not m[0].startswith("Doomed")]
    assert others("ring"), "the ring took no splash"
    assert not others("no_splash")
    assert not others("rock_source")
    hit = App.ET_WEAPON_HIT
    assert any(e[0] == hit for e in cases["ring"]["events"])


def check_p2_hull_breakup(doc):
    steps = {s[0]: s for s in doc["cases"]["after_wear"]}
    assert steps["drain polls"][2], "the polled check spawned nothing"
    assert steps["drain polls"][4], "no subsystem destroyed"
    first = {m[0] for m in steps["drain polls"][4]}
    again = {m[0] for m in steps["drain due"][4]}
    assert again and not first & again, "a severed part killed twice"
    calls = [c[0] for s in steps.values() for c in s[3]]
    for name in ("hull_split_parts", "breach_burst", "destroy_instance",
                 "stop_emitting", "structure_part_at"):
        assert name in calls, name


#: The file and case whose rows are _rocks_flags' (``[what, result,
#: [[label, type, message], ...], GetAI]``).
_FLAGS = ("p2_rocks_vectors.json.gz", "flags")


def _tagged_logs(value):
    """`value` with every rock_behaviour ``logged`` list (a dict entry, or a
    ``["logged", [label, ...]]`` pair once encoded) by each label's tag."""
    from tests.helpers import vector_outcome as vo
    if isinstance(value, dict):
        return {k: ([vo.log_tag(x) for x in v]
                    if k == "logged" and isinstance(v, list)
                    and all(isinstance(x, str) for x in v)
                    else _tagged_logs(v))
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if (len(value) == 2 and value[0] == "logged"
                and isinstance(value[1], list)
                and all(isinstance(x, str) for x in value[1])):
            return [value[0], [vo.log_tag(x) for x in value[1]]]
        return [_tagged_logs(v) for v in value]
    return value


def comparable_logs(fname, case, value):
    """Case `case` of p2 file `fname` as a replay compares it: each swallow
    the rock probes logged (the C log's TEST-ONLY observer) by its site
    label's tag (tests/helpers/vector_outcome.py ``log_tag``, slice 5W): its
    wording is free. The exception type, the rock's name and everything
    else exactly. Both sides, replay only."""
    from tests.helpers import vector_outcome as vo
    value = _tagged_logs(value)
    if (fname, case) == _FLAGS:
        value = [[row[0], row[1],
                  [[vo.log_tag(e[0])] + list(e[1:]) for e in row[2]],
                  row[3]] for row in value]
    return value


def comparable_file(fname, doc):
    """A whole p2 file (``{"format", "cases"}``) by :func:`comparable_logs`
    case by case."""
    return dict(doc, cases={c: comparable_logs(fname, c, v)
                            for c, v in doc["cases"].items()})


def check_p2_rocks(doc):
    cases = doc["cases"]
    assert sorted(cases) == sorted(ROCK_CASES)
    for name in ("death_ship_killer", "death_planet_killer",
                 "death_no_killer"):
        assert cases[name]["pieces"], name
        assert cases[name]["countdown"], name
    flags = {r[0]: r for r in cases["flags"]}
    assert flags["SetAI plain"][2], "SetAI on a rock logged nothing"


def check_p2_chunk_impact(doc):
    cases = doc["cases"]
    hit = App.ET_WEAPON_HIT
    for name in ("collision", "weapon"):
        rows = cases[name]["frames"] if name == "collision" \
            else cases[name]["hits"]
        assert any(e[0] == hit for r in rows for e in r[1]), name
        assert any(p[0] == "hit_present" for r in rows for p in r[2]), name


def check_p2_collision_behaviour(doc):
    cases = doc["cases"]
    for name, case in cases.items():
        assert case[-1]["counts"].get("asks", 0) == 0, name
        assert case[-1]["counts"]["impacts"] + case[-1]["counts"][
            "grinds"] > 0, name

    def calls(name):
        return [r["calls"] for r in cases[name][1:-1]]
    # The bubble decides: shields up meets the rock differently from down.
    assert calls("rock_vs_shields_up") != calls("rock_vs_shields_green")
    assert calls("rock_vs_shields_green") == calls("rock_vs_generator_off")


if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_p2_contracts_a.py",
                             ",".join(FIXTURES), sys.argv[1:]))
